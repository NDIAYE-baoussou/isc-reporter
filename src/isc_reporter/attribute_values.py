"""The distinct values of identity attributes, and of combinations of them (a job code with its job name),
over every identity or those a search query selects. Changes nothing.

For an HR migration, before the HR data changes: each value the identities have today, how many have it,
in which identity profiles, a few examples, and what to check (one value written in several ways, a code
that comes with several names). CSV templates give a column to write the new values in: ``value-mapping.csv``
(one attribute) is the file ``role-analysis --value-map`` reads.
"""

from __future__ import annotations

import itertools
import logging
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from isc_reporter import dashboard
from isc_reporter.attribute_report import INCLUDES, normal, resolve, value_of, values_of
from isc_reporter.csvio import write_table
from isc_reporter.errors import UsageError

log = logging.getLogger("isc_reporter")

#: The value of an identity that has none, in the tables.
NO_VALUE = "(no value)"
EXAMPLES = 3
#: The values shown in the chart of an attribute.
CHART_TOP = 12
#: The attributes that get a chart.
CHARTS = 4
MAPPING_FILE = "value-mapping.csv"
RESERVED = {"dashboard", "summary", "chart data", "read me"}


def parse(asked: list[str]) -> list[list[str]]:
    """The attributes asked: ``jobCode+jobName`` is the combination of two."""
    specs = []
    for item in asked:
        names = [name.strip() for name in item.split("+") if name.strip()]
        if not names:
            raise UsageError(f"'{item}' names no attribute")
        specs.append(names)
    return specs


@dataclass
class ValuesData:
    specs: list[list[str]]                       # technical names; several for a combination
    labels: dict[str, str]                       # attribute -> display name
    identities: list[dict]                       # search documents
    query: str = "*"
    truncated: bool = False
    notes: list[str] = field(default_factory=list)
    origin: str = ""


def fetch(isc, asked: list[str], query: str = "*", max_identities: int | None = None) -> ValuesData:
    """The attributes asked (technical or display names, checked against the tenant) and the identities
    matching *query*."""
    from isc_reporter.api import call, model_json
    from isc_reporter.search import search_all

    definitions = {a.get("name", ""): a for a in (model_json(x) for x in call(
        isc.identity_attributes.list_identity_attributes_v1, include_system=True) or [])}
    specs = [resolve(names, definitions, set()) for names in parse(asked)]
    labels = {name: str(d.get("displayName") or "") for name, d in definitions.items()}
    log.info("Reading the identities matching %s", query)
    identities = search_all(isc, "identities", query, sort_field=None, include_nested=False,
                            includes=INCLUDES, max_results=max_identities + 1 if max_identities else None,
                            progress=lambda n: n % 5000 == 0 and log.info("%d identities so far", n))
    truncated = bool(max_identities) and len(identities) > max_identities
    identities = identities[:max_identities] if max_identities else identities
    log.info("%d identit(ies) read%s", len(identities), " (limit reached)" if truncated else "")
    notes = [f"Only the first {max_identities} identities matching the query were read."] if truncated else []
    return ValuesData(specs, labels, identities, query, truncated, notes, isc.base_url)


# -- analysis -----------------------------------------------------------------------------


@dataclass
class Found:
    names: list[str]
    rows: list[dict]                 # one per distinct value (or combination), most identities first
    with_value: int = 0              # identities with a value (every part of a combination)
    without: int = 0                 # identities with no value at all
    sheet: str = ""

    @property
    def label(self) -> str:
        return " + ".join(self.names)

    @property
    def distinct(self) -> int:
        return sum(NO_VALUE not in _parts(row, self.names) for row in self.rows)

    @property
    def to_check(self) -> int:
        return sum(bool(row["To check"]) for row in self.rows)


@dataclass
class Result:
    data: ValuesData
    found: list[Found]


def _parts(row: dict, names: list[str]) -> tuple[str, ...]:
    return tuple(row[name] for name in names)


def analyse(data: ValuesData) -> Result:
    found, used = [], set(RESERVED)
    for names in data.specs:
        item = count(data, names)
        item.sheet = _sheet_name(item.label, used)
        found.append(item)
    return Result(data, found)


def count(data: ValuesData, names: list[str]) -> Found:
    """The distinct values of *names* (one attribute, or a combination) over the identities. An identity with
    several values (a multi-valued attribute) counts once for each; a missing part is shown as no value."""
    counts: Counter = Counter()
    profiles: dict[tuple, Counter] = defaultdict(Counter)
    examples: dict[tuple, list[str]] = defaultdict(list)
    item = Found(names, [])
    for doc in data.identities:
        parts = [values_of(value_of(doc, name)) for name in names]
        if not any(parts):
            item.without += 1
        elif all(parts):
            item.with_value += 1
        profile = str((doc.get("identityProfile") or {}).get("name") or "(no profile)")
        for combination in itertools.product(*[part or [NO_VALUE] for part in parts]):
            counts[combination] += 1
            profiles[combination][profile] += 1
            if len(examples[combination]) < EXAMPLES:
                examples[combination].append(str(doc.get("displayName") or doc.get("name") or doc.get("id")))
    total = len(data.identities) or 1
    notes = _notes(list(counts), names)
    for combination in sorted(counts, key=lambda c: (NO_VALUE in c, -counts[c], [v.lower() for v in c])):
        row = dict(zip(names, combination, strict=True))
        row.update({"Identities": counts[combination], "Share": counts[combination] / total,
                    "Identity profiles": ", ".join(f"{name}: {n}"
                                                   for name, n in profiles[combination].most_common()),
                    "Examples": ", ".join(examples[combination]),
                    "To check": "\n".join(notes.get(combination, []))})
        item.rows.append(row)
    return item


def _notes(combinations: list[tuple], names: list[str]) -> dict[tuple, list[str]]:
    """What to check on each value: written in several ways (case, accents, spaces), spaces at an end, and in
    a combination, a value of one attribute that comes with several values of the others."""
    notes: dict[tuple, list[str]] = defaultdict(list)
    real = [c for c in combinations if NO_VALUE not in c]
    for position, name in enumerate(names):
        spellings: dict[str, set] = defaultdict(set)
        for combination in real:
            spellings[normal(combination[position])].add(combination[position])
        for combination in real:
            value = combination[position]
            prefix = f"{name}: " if len(names) > 1 else ""
            if value != value.strip() or "  " in value:
                notes[combination].append(f"{prefix}extra spaces in '{value}'")
            same = sorted(spellings[normal(value)] - {value})
            if same:
                written = ", ".join(f"'{other}'" for other in same)
                notes[combination].append(f"{prefix}'{value}' is also written {written}")
        if len(names) > 1:
            others: dict[str, set] = defaultdict(set)
            for combination in real:
                others[combination[position]].add(combination[:position] + combination[position + 1:])
            rest = " + ".join(other for other in names if other != name)
            for combination in real:
                if len(others[combination[position]]) > 1:
                    notes[combination].append(f"{name} '{combination[position]}' comes with "
                                              f"{len(others[combination[position]])} different {rest} values")
    return notes


def _sheet_name(label: str, used: set[str]) -> str:
    """An Excel sheet name: at most 31 characters, none of []:*?/\\, unique."""
    base = re.sub(r"[\[\]:*?/\\]", " ", label).strip()[:31] or "Values"
    name, number = base, 2
    while name.lower() in used:
        suffix = f" ({number})"
        name, number = base[:31 - len(suffix)] + suffix, number + 1
    used.add(name.lower())
    return name


# -- report -------------------------------------------------------------------------------

READ_ME = [
    ("What is this?", "The values the identities have today for each attribute asked, or each combination of"
                      " attributes (jobCode + jobName): how many identities have each one, in which identity"
                      " profiles, and a few examples. Made to map the values of today to the new ones of an "
                      "HR migration. Nothing was changed in the tenant."),
    ("Summary", "One line per attribute or combination: the identities with a value and without, the "
                "distinct values, the most common one, the values to check."),
    ("One sheet per attribute", "One line per distinct value (per combination of values), most identities "
                                "first; (no value) counts the identities without one. Share: of the "
                                "identities read. An identity with several values (a multi-valued attribute)"
                                " counts once for each of them."),
    ("To check", "A value written in several ways (case, accents, spaces: 'Finance' and 'finance '), spaces "
                 "at an end, and in a combination a value of one attribute that comes with several values of"
                 " the others (a job code with two job names): to clean up or decide before the mapping."),
    ("To give the new values", "value-mapping.csv: one line per value of each single attribute, with a "
                               "column New value to fill (several separated by |, (none) when the value no "
                               "longer exists); it is the file role-analysis --value-map reads. Each "
                               "combination has its own CSV file, with a New column per attribute."),
    ("Privacy", "The examples name real people: protect the file."),
]


def summary_rows(result: Result) -> list[dict]:
    rows = []
    for item in result.found:
        top = next((row for row in item.rows if NO_VALUE not in _parts(row, item.names)), None)
        rows.append({"Attribute": item.label,
                     "Display name": " + ".join(result.data.labels.get(n) or n for n in item.names),
                     "Identities with a value": item.with_value, "Without a value": item.without,
                     "Distinct values": item.distinct,
                     "Most common": _most_common(top, item.names),
                     "Values to check": item.to_check, "Sheet": item.sheet})
    return rows


def _most_common(row: dict | None, names: list[str]) -> str:
    return f"{' / '.join(_parts(row, names))} ({row['Identities']})" if row else ""


def build_dashboard(result: Result, title: str = "") -> dashboard.Dashboard:
    data = result.data
    read = f"{len(data.identities)}" + ("  (limit reached)" if data.truncated else "")
    checks = sum(item.to_check for item in result.found)
    kpis = [("Identities read", read, dashboard.BLUE),
            ("Attributes", str(len(result.found)), dashboard.BLUE),
            ("Distinct values", str(sum(item.distinct for item in result.found)), dashboard.BLUE),
            ("Values to check", str(checks), dashboard.AMBER if checks else dashboard.GREEN)]
    charts = []
    for item in result.found[:CHARTS]:
        top = [row for row in item.rows if NO_VALUE not in _parts(row, item.names)][:CHART_TOP]
        if top:
            charts.append(dashboard.Chart(f"Most common: {item.label}", "bar",
                                          [" / ".join(_parts(row, item.names)) for row in top],
                                          [("Identities", [row["Identities"] for row in top],
                                            dashboard.BLUE)]))
    wide = {"Identity profiles", "Examples", "To check", "Most common"}
    tables = [dashboard.Table("Summary", summary_rows(result), wide=wide)]
    tables += [dashboard.Table(item.sheet, item.rows, percent={"Share"}, wide=wide, bars={"Share"})
               for item in result.found]
    sections = [dashboard.Section("Summary", tables[0].rows, [c for c in (tables[0].rows or [{}])[0]
                                                               if c != "Sheet"])]
    sections += [dashboard.Section(item.label, item.rows, [*item.names, "Identities", "Share", "To check"])
                 for item in result.found]
    return dashboard.Dashboard(
        title or "Attribute values", dashboard.subtitle(data.origin, f"identities: {data.query}"), kpis,
        charts, tables, sections, READ_ME + [("Note", note) for note in data.notes],
        wide_pdf={"To check", "Most common", *(n for item in result.found for n in item.names)},
        alert=lambda row: bool(row.get("To check")))


def mapping_rows(result: Result) -> list[dict]:
    """value-mapping.csv: the values of each single attribute, with a New value to give."""
    return [{"Attribute": item.names[0], "Display name": result.data.labels.get(item.names[0], ""),
             "Value": row[item.names[0]], "Identities": row["Identities"], "New value": ""}
            for item in result.found if len(item.names) == 1
            for row in item.rows if row[item.names[0]] != NO_VALUE]


def write_outputs(result: Result, folder: str, formats=("xlsx", "csv"), title: str = "",
                  max_rows: int = 500) -> list[str]:
    """The workbook, the PDF and the CSV templates asked for, in *folder*; returns the files written."""
    os.makedirs(folder, exist_ok=True)
    written = []
    report = build_dashboard(result, title) if {"xlsx", "pdf"} & set(formats) else None
    for fmt in dict.fromkeys(formats):
        if fmt == "xlsx":
            written.append(dashboard.write_xlsx(report, os.path.join(folder, "attribute-values.xlsx")))
        elif fmt == "pdf":
            written.append(dashboard.write_pdf(report, os.path.join(folder, "attribute-values.pdf"),
                                               max_rows))
        else:
            rows = mapping_rows(result)
            if rows:
                columns = list(rows[0])
                written.append(write_table(os.path.join(folder, MAPPING_FILE), columns,
                                           [[row[c] for c in columns] for row in rows], ";"))
            for item in result.found:
                if len(item.names) < 2:
                    continue
                columns = [*item.names, "Identities", *(f"New {name}" for name in item.names)]
                stem = re.sub(r"[^\w.+-]+", "_", "+".join(item.names))
                written.append(write_table(
                    os.path.join(folder, f"{stem}.csv"), columns,
                    [[*_parts(row, item.names), row["Identities"], *([""] * len(item.names))]
                     for row in item.rows if NO_VALUE not in _parts(row, item.names)], ";"))
    return written

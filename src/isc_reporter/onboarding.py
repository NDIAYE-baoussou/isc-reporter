"""Onboarding, for management: the sources and applications created over a period, per month (or week,
quarter, year), compared with the same period before, and what the new ones bring: how ISC changes the
accounts of each new source and what its connector can do (its features), whether the new applications
are in the Request Center and which access profiles they give.

Counts are of the sources and applications that exist today, by their creation date: those created then
deleted are not seen."""

from __future__ import annotations

import calendar
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta, timezone

from isc_reporter import dashboard, source_status
from isc_reporter.csvio import write_table
from isc_reporter.errors import UsageError
from isc_reporter.source_status import CONNECTOR, ERROR, MANUAL, READ_ONLY, SERVICE_DESK, SourceData

log = logging.getLogger(__name__)

GRAINS = ("week", "month", "quarter", "year")
DEFAULT_MONTHS = 12
APPS_COLOUR = "8E24AA"

#: What the connector of a source does, from its features: (feature, in a list, in a chart).
CAPABILITIES = (
    ("PROVISIONING", "account creation and changes", "Creates and changes accounts"),
    ("ENABLE", "enable / disable", "Enables and disables accounts"),
    ("PASSWORD", "passwords", "Sets passwords"),
    ("UNLOCK", "unlock", "Unlocks accounts"),
    ("GROUP_PROVISIONING", "group creation", "Creates groups"),
)
AUTHENTICATION = "Pass-through authentication"
REQUESTS = "Accounts can be requested"
MODE_WORDS = {SERVICE_DESK: "Service desk: changes become tickets in {desk}.",
              MANUAL: "Manual: changes become work items for its owner.",
              READ_ONLY: "Read only: identities come from it (authoritative)."}

SOURCE_COLUMNS = ["Source", "Created", "Connector", "Connection", "Authoritative", "Provisioning",
                  "Capabilities", "Health", "Owner", "Cluster", "Features", "Description", "Id"]
APP_COLUMNS = ["Application", "Created", "Account source", "Owner", "Enabled", "In the Request Center",
               "Access requests", "Access profiles", "Description", "Id"]
INDICATOR_COLUMNS = ["Indicator", "This period", "Previous period", "Change"]


# -- the period ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Period:
    start: date            # the first day
    end: date              # the last day, included

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def __contains__(self, day: object) -> bool:
        return isinstance(day, date) and self.start <= day <= self.end

    def text(self) -> str:
        return f"{self.start:%Y-%m-%d} to {self.end:%Y-%m-%d}"


def _months_back(day: date, months: int) -> date:
    """*day*, *months* months earlier (the last day of the month when that month is shorter)."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def periods(months: int | None = None, since: date | None = None, until: date | None = None,
            today: date | None = None) -> tuple[Period, Period]:
    """The period of the report and the one it is compared with. By default the last *months* months
    (12), this one included, up to *until* (today), compared with the same days *months* months earlier;
    with *since*, from that day, compared with as many days just before."""
    end = until or today or date.today()
    if since is not None:
        if since > end:
            raise UsageError(f"--since {since} is after the end of the period ({end})")
        current = Period(since, end)
        last = since - timedelta(days=1)
        return current, Period(last - timedelta(days=current.days - 1), last)
    months = DEFAULT_MONTHS if months is None else months
    if months < 1:
        raise UsageError("--months must be 1 or more")
    start = _months_back(end.replace(day=1), months - 1)
    return Period(start, end), Period(_months_back(start, months), _months_back(end, months))


def bucket(day: date, by: str) -> str:
    """The week (2026-W05), month (2026-01), quarter (2026-Q1) or year (2026) of *day*."""
    if by == "week":
        year, week, _ = day.isocalendar()
        return f"{year}-W{week:02d}"
    if by == "quarter":
        return f"{day.year}-Q{(day.month - 1) // 3 + 1}"
    if by == "year":
        return str(day.year)
    return f"{day:%Y-%m}"


def buckets(period: Period, by: str) -> list[tuple[str, date]]:
    """``(label, its last day in the period)`` of each week, month, quarter or year of *period*, in order,
    those without anything created included."""
    found: dict[str, date] = {}
    day = period.start
    while day <= period.end:
        found[bucket(day, by)] = day
        day += timedelta(days=1)
    return list(found.items())


def created(obj: dict) -> date | None:
    """The day (UTC) a source or an application was created."""
    moment = source_status.when(obj.get("created"))
    return moment.astimezone(timezone.utc).date() if moment else None


# -- reading -----------------------------------------------------------------------------------


@dataclass
class OnboardingData:
    sources: SourceData                      # all the sources, with clusters and service desks
    apps: list[dict] | None                  # all the applications; None: not read
    period: Period
    previous: Period
    by: str = "month"
    notes: list[str] = field(default_factory=list)


def fetch(isc, period: Period, previous: Period, by: str = "month", access_profiles: bool = True
          ) -> OnboardingData:
    """The sources (their list, the clusters and the service desk integrations: a few calls), the
    applications, and the access profiles of those created in *period* (one call each), unless not
    *access_profiles*. Applications that cannot be read are noted, and the report goes on without them."""
    from isc_reporter import applications
    from isc_reporter.api import error_message

    sources = source_status.fetch(isc, quick=True)
    notes = list(sources.notes)
    try:
        apps = applications.fetch(isc)
    except Exception as exc:
        apps = None
        notes.append(f"Applications not read ({error_message(exc)}): only the sources are counted.")
    else:
        log.info("%d application(s) read", len(apps))
        new = [app for app in apps if created(app) in period]
        if new and access_profiles:
            log.info("Reading the access profiles of the %d new application(s)", len(new))
            notes += applications.add_access_profiles(isc, new)
    return OnboardingData(sources, apps, period, previous, by, notes)


# -- analysis ----------------------------------------------------------------------------------


def _features(source: dict) -> set[str]:
    return {str(feature).upper() for feature in source.get("features") or []}


def capabilities(source: dict) -> list[str]:
    """What the source brings, as chart labels: what its connector does to accounts (when it provisions
    them), pass-through authentication, account requests."""
    features = _features(source)
    found = [label for feature, _, label in CAPABILITIES if feature in features] \
        if "PROVISIONING" in features else []
    if "AUTHENTICATE" in features:
        found.append(AUTHENTICATION)
    if features & {"ACCOUNT_ONLY_REQUEST", "ADDITIONAL_ACCOUNT_REQUEST"}:
        found.append(REQUESTS)
    return found


def capability_text(source: dict, mode: str, desk: str = "") -> str:
    """How ISC changes the accounts of the source and what it can do, in a sentence or two."""
    features = _features(source)
    if mode == CONNECTOR:
        words = [words for feature, words, _ in CAPABILITIES if feature in features]
        text = f"Automatic, by its connector: {', '.join(words)}."
    else:
        text = MODE_WORDS.get(mode, "").format(desk=desk)
    extras = [label for label in (AUTHENTICATION, REQUESTS) if label in capabilities(source)]
    return " ".join([text, *(f"{label}." for label in extras)]).strip()


def _yes(value) -> str:
    return "yes" if value else "no"


def source_row(data: SourceData, source: dict) -> dict:
    desk = data.service_desks.get(source.get("id", ""), "")
    mode = source_status.provisioning(source, desk)
    day = created(source)
    order = {feature: index for index, feature in enumerate(source_status.FEATURES)}
    features = sorted((str(f) for f in source.get("features") or []), key=lambda f: (order.get(f, 99), f))
    return {"Source": source.get("name", ""), "Created": f"{day:%Y-%m-%d}" if day else "",
            "Connector": source.get("connectorName") or source.get("connector") or source.get("type") or "",
            "Connection": str(source.get("connectionType") or "").capitalize(),
            "Authoritative": _yes(source.get("authoritative")), "Provisioning": mode,
            "Capabilities": capability_text(source, mode, desk), "Health": source_status.health(source)[0],
            "Owner": (source.get("owner") or {}).get("name", ""),
            "Cluster": (source.get("cluster") or {}).get("name", ""), "Features": ", ".join(features),
            "Description": source.get("description") or "", "Id": source.get("id", "")}


def app_row(app: dict) -> dict:
    day = created(app)
    profiles = app.get("accessProfileCount")
    return {"Application": app.get("name", ""), "Created": f"{day:%Y-%m-%d}" if day else "",
            "Account source": (app.get("accountSource") or {}).get("name", ""),
            "Owner": (app.get("owner") or {}).get("name", ""), "Enabled": _yes(app.get("enabled")),
            "In the Request Center": _yes(app.get("appCenterEnabled")),
            "Access requests": _yes(app.get("provisionRequestEnabled")),
            "Access profiles": "" if profiles is None else profiles,
            "Description": app.get("description") or "", "Id": app.get("id", "")}


@dataclass
class Result:
    data: OnboardingData
    sources: list[dict]                    # the sources created in the period (SOURCE_COLUMNS)
    apps: list[dict]                       # the applications created in the period (APP_COLUMNS)
    before: dict[str, int | None]          # the figures of the previous period
    indicators: list[dict]                 # INDICATOR_COLUMNS
    per_period: list[dict]
    new_sources: list[dict] = field(default_factory=list)   # the sources created, as the API gives them
    undated: int = 0                       # sources and applications without a creation date


def _figures(sources: list[dict], apps: list[dict], read: bool) -> dict[str, int | None]:
    """The figures of a period from its rows."""
    modes = Counter(row["Provisioning"] for row in sources)
    return {"Sources created": len(sources),
            "Authoritative sources created": sum(row["Authoritative"] == "yes" for row in sources),
            "New sources provisioned by their connector": modes[CONNECTOR],
            "New sources provisioned by service desk or by hand": modes[SERVICE_DESK] + modes[MANUAL],
            "Applications created": len(apps) if read else None,
            "New applications in the Request Center": (sum(row["In the Request Center"] == "yes"
                                                           for row in apps) if read else None)}


def analyse(data: OnboardingData) -> Result:
    everything = data.sources.sources
    apps = data.apps or []
    read = data.apps is not None
    days = {"sources": [created(s) for s in everything], "apps": [created(a) for a in apps]}

    def rows(period: Period) -> tuple[list[dict], list[dict]]:
        found = sorted((source_row(data.sources, s) for s, d in zip(everything, days["sources"], strict=True)
                        if d in period), key=lambda r: (r["Created"], r["Source"].lower()))
        listed = sorted((app_row(a) for a, d in zip(apps, days["apps"], strict=True) if d in period),
                        key=lambda r: (r["Created"], r["Application"].lower()))
        return found, listed

    def total(kind: str, last: date) -> int:
        return sum(day is not None and day <= last for day in days[kind])

    sources, new_apps = rows(data.period)
    old_sources, old_apps = rows(data.previous)
    now, before = _figures(sources, new_apps, read), _figures(old_sources, old_apps, read)
    now["Sources at the end of the period"] = total("sources", data.period.end)
    before["Sources at the end of the period"] = total("sources", data.previous.end)
    if read:
        now["Applications at the end of the period"] = total("apps", data.period.end)
        before["Applications at the end of the period"] = total("apps", data.previous.end)
    indicators = []
    for name, value in now.items():
        if value is None:
            continue
        change = value - (before[name] or 0)
        indicators.append({"Indicator": name, "This period": value, "Previous period": before[name],
                           "Change": f"{change:+d}" if change else "0"})
    made = {kind: Counter(bucket(day, data.by) for day in found if day in data.period)
            for kind, found in days.items()}
    per_period = []
    for label, last in buckets(data.period, data.by):
        row = {"Period": label, "Sources created": made["sources"][label]}
        if read:
            row["Applications created"] = made["apps"][label]
        row["Sources in total"] = total("sources", last)
        if read:
            row["Applications in total"] = total("apps", last)
        per_period.append(row)
    new_sources = [s for s, d in zip(everything, days["sources"], strict=True) if d in data.period]
    undated = sum(day is None for day in days["sources"] + days["apps"])
    return Result(data, sources, new_apps, before, indicators, per_period, new_sources, undated)


# -- the report --------------------------------------------------------------------------------


COLOURS = {CONNECTOR: dashboard.GREEN, SERVICE_DESK: dashboard.BLUE, MANUAL: dashboard.AMBER,
           READ_ONLY: "546E7A"}
PROVISIONING_ORDER = (CONNECTOR, SERVICE_DESK, MANUAL, READ_ONLY)


def _versus(value: int, before: int | None) -> str:
    if before is None:
        return ""
    change = value - before
    return f"  ({change:+d} vs the period before)" if change else "  (as many as the period before)"


def _kpis(result: Result) -> list[tuple[str, str, str]]:
    figures = {row["Indicator"]: row["This period"] for row in result.indicators}
    new = len(result.sources)
    kpis = [("Sources created", f"{new}{_versus(new, result.before['Sources created'])}", dashboard.BLUE)]
    if result.data.apps is not None:
        made = len(result.apps)
        kpis.append(("Applications created", f"{made}{_versus(made, result.before['Applications created'])}",
                     APPS_COLOUR))
    everything = len(result.data.sources.sources)
    kpis.append(("Sources today", f"{everything}  ({new} new)", dashboard.BLUE))
    if result.data.apps is not None:
        kpis.append(("Applications today", f"{len(result.data.apps)}  ({len(result.apps)} new)", APPS_COLOUR))
    if new:
        automatic = figures["New sources provisioned by their connector"]
        kpis.append(("New sources provisioned automatically",
                     f"{automatic} of {new}  ({automatic / new:.0%})",
                     dashboard.GREEN if automatic == new else dashboard.BLUE))
        failing = sum(row["Health"] == ERROR for row in result.sources)
        kpis.append(("New sources in error", f"{failing} of {new}",
                     dashboard.RED if failing else dashboard.GREEN))
    if result.apps:
        shown = figures["New applications in the Request Center"]
        kpis.append(("New applications in the Request Center", f"{shown} of {len(result.apps)}",
                     dashboard.GREEN if shown == len(result.apps) else dashboard.BLUE))
    return kpis


def _charts(result: Result) -> list[dashboard.Chart]:
    by = result.data.by
    labels = [row["Period"] for row in result.per_period]
    series = [("Sources", [row["Sources created"] for row in result.per_period], dashboard.BLUE)]
    if result.data.apps is not None:
        series.append(("Applications", [row["Applications created"] for row in result.per_period],
                       APPS_COLOUR))
    charts = [dashboard.Chart(f"Created per {by}", "bar", labels, series)]
    modes = Counter(row["Provisioning"] for row in result.sources)
    present = [mode for mode in PROVISIONING_ORDER if modes[mode]]
    if present:
        charts.append(dashboard.Chart("How ISC changes the accounts of the new sources", "doughnut", present,
                                      [("Sources", [modes[mode] for mode in present], "")]))
    able = Counter(label for source in result.new_sources for label in capabilities(source))
    order = [label for _, _, label in CAPABILITIES] + [AUTHENTICATION, REQUESTS]
    found = [label for label in order if able[label]]
    if found:
        charts.append(dashboard.Chart("What the new sources can do", "bar", found,
                                      [("Sources", [able[label] for label in found], dashboard.GREEN)]))
    connectors = Counter(row["Connector"] or "(none)" for row in result.sources).most_common(10)
    if connectors:
        charts.append(dashboard.Chart("New sources by connector", "bar", [c for c, _ in connectors],
                                      [("Sources", [n for _, n in connectors], dashboard.BLUE)]))
    return charts


def read_me(result: Result) -> list[tuple[str, str]]:
    data, by = result.data, result.data.by
    lines = [
        ("Purpose", "For management: the sources and applications created over the period, compared with "
                    "the same period before, and what the new ones bring."),
        ("Period", f"{data.period.text()}, compared with {data.previous.text()}; per {by}."),
        ("Dashboard", "Key figures and charts."),
        ("Indicators", "Each figure for the period and for the one before, and the change. 'At the end of "
                       "the period': the sources or applications created by its last day."),
        (f"Per {by}", f"What was created each {by}, and how many existed at its end ('in total')."),
        ("New sources", "The sources created in the period. 'Provisioning': how ISC changes their "
                        "accounts, Connector (automatically, by its connector), Service desk (tickets), "
                        "Manual work items (by hand, by its owner) or Read only (an authoritative source, "
                        "where identities come from). 'Capabilities': what its connector does (account "
                        "creation and changes, enable / disable, passwords, unlock, group creation), "
                        "pass-through authentication and account requests, from its features ('Features', "
                        "as ISC names them)."),
        ("New applications", "The applications created in the period: the source of their accounts, their "
                             "owner, whether users see them in the Request Center and can request access, "
                             "and how many access profiles they give."),
        ("Counted", "The sources and applications that exist today, by their creation date: those created "
                    "then deleted are not seen."
                    + (f" {result.undated} without a creation date are left out of the periods."
                       if result.undated else "")),
    ]
    if data.apps is None:
        lines.append(("Applications", "Not read: only the sources are counted."))
    lines += [("Note", note) for note in data.notes]
    return lines


def build_dashboard(result: Result, title: str = "") -> dashboard.Dashboard:
    by = result.data.by
    per = f"Per {by}"
    colours = {"Health": {source_status.HEALTHY: "green", ERROR: "red", source_status.UNCHECKED: "grey"}}
    tables = [
        dashboard.Table("Indicators", result.indicators, wide={"Indicator"}),
        dashboard.Table(per, result.per_period),
        dashboard.Table("New sources", result.sources, wide={"Capabilities", "Features", "Description"},
                        text_colours=colours),
    ]
    sections = [
        dashboard.Section("Indicators", result.indicators, INDICATOR_COLUMNS),
        dashboard.Section(per, result.per_period, list(result.per_period[0]) if result.per_period else []),
        dashboard.Section("New sources", result.sources,
                          ["Source", "Created", "Connector", "Provisioning", "Capabilities", "Owner"]),
    ]
    if result.data.apps is not None:
        tables.append(dashboard.Table("New applications", result.apps, wide={"Description"}))
        sections.append(dashboard.Section("New applications", result.apps,
                                          ["Application", "Created", "Account source", "Owner",
                                           "In the Request Center", "Access profiles"]))
    subtitle = dashboard.subtitle(result.data.sources.origin, result.data.period.text())
    return dashboard.Dashboard(
        title or "Onboarding: sources and applications", subtitle, _kpis(result), _charts(result), tables,
        sections, read_me(result), colours=COLOURS, wide_pdf={"Capabilities", "Indicator"},
        alert=lambda row: row.get("Health") == ERROR)


def write_xlsx(path: str, result: Result, title: str = "") -> str:
    return dashboard.write_xlsx(build_dashboard(result, title), path)


def write_pdf(path: str, result: Result, title: str = "", max_rows: int = 500) -> str:
    return dashboard.write_pdf(build_dashboard(result, title), path, max_rows)


def write_csv(base: str, result: Result) -> list[str]:
    """``<base>.csv`` (per week, month...), ``<base>-sources.csv`` and ``<base>-applications.csv``."""
    written = []
    if result.per_period:
        columns = list(result.per_period[0])
        written.append(write_table(base + ".csv", columns,
                                   [[row[c] for c in columns] for row in result.per_period], ";"))
    written.append(write_table(base + "-sources.csv", SOURCE_COLUMNS,
                               [[r[c] for c in SOURCE_COLUMNS] for r in result.sources], ";"))
    if result.data.apps is not None:
        written.append(write_table(base + "-applications.csv", APP_COLUMNS,
                                   [[r[c] for c in APP_COLUMNS] for r in result.apps], ";"))
    return written

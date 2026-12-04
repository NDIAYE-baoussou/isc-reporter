"""All the configuration in one page, for the engineers who build and run the tenant: the sources, the
identity attribute mappings and the named transforms, the lifecycle states and the roles that depend on
them, the workflows.

Each area is the interactive page of its own report (``source-doc``, ``mappings``, ``lifecycle``,
``workflow-doc``), in a tab. The page adds an overview with every point to check, one search across all the
areas, and links from one area to the others: a workflow that names a source opens that source, a lifecycle
state used by a workflow opens the workflow. An area that cannot be read is left out, with the reason, and
the others are still written. Changes nothing.
"""

from __future__ import annotations

import html
import json
import logging
import os
import time
from dataclasses import dataclass, field

from isc_reporter import dashboard, html_page
from isc_reporter.errors import UsageError
from isc_reporter.identity_profiles import WARNING

log = logging.getLogger("isc_reporter")

TEMPLATE = "templates/hub.html"
AREAS = {"sources": "Sources", "mappings": "Mappings and transforms",
         "lifecycle": "Lifecycle states and roles",
         "workflows": "Workflows"}


@dataclass
class Area:
    id: str
    label: str
    html: str = ""                       # the page of the area; empty when it could not be read
    counts: list[tuple[str, int | str]] = field(default_factory=list)
    index: list[dict] = field(default_factory=list)       # what it documents, for the search and the links
    checks: list[dict] = field(default_factory=list)      # its points to check, each with what to open
    note: str = ""                       # why it is missing


@dataclass
class ConfigDoc:
    origin: str
    areas: list[Area]


def entry(kind: str, name: str, detail: str, area: str, target: dict, *keys) -> dict:
    """An object of the index: what the search shows, and what opens it (*area*, *target*). A link of a page
    finds it by its *kind* and one of its *keys* (its name, its id, other names the pages give it)."""
    names = list(dict.fromkeys(str(k).lower() for k in (name, *keys) if k not in (None, "")))
    return {"kind": kind, "name": str(name), "detail": str(detail or ""), "area": area, "target": target,
            "keys": names, "search": " ".join([kind.lower(), *names, str(detail or "").lower()])}


def point(severity: str, area: str, obj: str, check: str, details: str, target: dict) -> dict:
    return {"Severity": severity, "Area": AREAS[area], "Object": obj, "Check": check, "Details": details,
            "area": area, "target": target}


# -- the areas, from what their report read ------------------------------------------------------


def sources_area(result) -> Area:
    """From a :class:`isc_reporter.source_doc.Result`."""
    from isc_reporter import source_doc

    area = Area("sources", AREAS["sources"], source_doc.render(source_doc.page_data(result)))
    ids = {}
    for doc in result.docs:
        ident = source_doc.key(doc.source)
        ids[doc.name] = ident
        connector = dict(doc.card).get("Connector", "")
        area.index.append(entry("Source", doc.name, " · ".join(p for p in (source_doc.ROLES[doc.role][1],
                                                                           connector)
                                                               if p), "sources", {"source": ident}, ident))
    for c in result.checks:
        target = {"source": ids[c["Source"]]} if c["Source"] in ids else {"source": None, "tab": "checks"}
        area.checks.append(point(c["Severity"], "sources", c["Source"] or "(across the sources)", c["Check"],
                                 c["Details"], target))
    roles = [doc.role for doc in result.docs]
    area.counts = [("sources", len(result.docs)), ("create the identities", roles.count("authoritative")),
                   ("changed by ISC", roles.count("provisioned") + roles.count("tickets")),
                   ("flows on the landscape", len(result.flows))]
    return area


def mappings_area(data: dict) -> Area:
    """From :func:`isc_reporter.mappings_html.page_data`."""
    from isc_reporter import mappings_html

    area = Area("mappings", AREAS["mappings"], mappings_html.render(data))
    attributes = 0
    for profile in data["profiles"]:
        for attribute in profile["attributes"]:
            attributes += 1
            target = {"attribute": [profile["name"], attribute["name"]]}
            detail = " · ".join(p for p in (profile["name"], attribute["mapping"],
                                            attribute["displayName"]) if p)
            area.index.append(entry("Identity attribute", attribute["name"], detail, "mappings", target,
                                    f"{profile['name']}/{attribute['name']}"))
            for c in attribute["checks"]:
                area.checks.append(point(c["severity"], "mappings",
                                         f"{profile['name']} / {attribute['name']}",
                                         c["check"], c["details"], target))
    for transform in data["transforms"]:
        area.index.append(entry("Transform", transform["name"], transform["type"] or "not found", "mappings",
                                {"transform": transform["name"]}))
    nodes = [n for n in data["graph"]["nodes"] if n["kind"] != "attribute"]
    area.counts = [("identity profiles", len(data["profiles"])), ("identity attributes", attributes),
                   ("named transforms", len(nodes)),
                   ("not found or not used",
                    sum(1 for n in nodes if n["kind"] == "missing" or not n["usedIn"]))]
    return area


def lifecycle_area(result) -> Area:
    """From a :class:`isc_reporter.lifecycle_report.Result`."""
    from isc_reporter import lifecycle_report as report

    area = Area("lifecycle", AREAS["lifecycle"], report.render(report.page_data(result)))
    places = {doc.name: index for index, doc in enumerate(result.docs)}
    for index, doc in enumerate(result.docs):
        area.index.append(entry("Identity profile", doc.name, f"{len(doc.states)} lifecycle state(s), "
                                f"{len(doc.transitions)} transition(s)", "lifecycle", {"profile": index}))
        for state in doc.states:
            technical = str(state.get("technicalName"))
            name = str(state.get("name") or technical)
            area.index.append(entry("Lifecycle state", f"{name} ({technical})", doc.name, "lifecycle",
                                    {"profile": index, "state": technical}, technical,
                                    f"{technical} ({doc.name})",
                                    f"{doc.name} / {name} ({technical})", f"{doc.name}/{technical}"))
    roles = report.role_rows(result)
    for row in roles:
        first = row["Identity profiles"].split(", ")[0]
        target = {"profile": places.get(first, 0), "tab": "roles"}
        area.index.append(entry("Role", row["Role"], row["Criteria"], "lifecycle", target))
    for c in result.checks:
        index = places.get(c["Identity profile"], 0)
        target = ({"profile": index, "state": c["Where"][len("state "):]} if c["Where"].startswith("state ")
                  else {"profile": index, "tab": "checks"})
        area.checks.append(point(c["Severity"], "lifecycle", c["Identity profile"], c["Check"], c["Details"],
                                 target))
    area.counts = [("identity profiles", len(result.docs)),
                   ("lifecycle states", sum(len(doc.states) for doc in result.docs)),
                   ("transitions", sum(len(doc.transitions) for doc in result.docs)),
                   ("roles on the states", len(roles))]
    return area


def workflows_area(result) -> Area:
    """From a :class:`isc_reporter.workflow_doc.Result`."""
    from isc_reporter import workflow_doc

    area = Area("workflows", AREAS["workflows"], workflow_doc.render(workflow_doc.page_data(result)))
    ids = {}
    for doc in result.docs:
        ident = workflow_doc.key(doc.workflow)
        ids[doc.name] = ident
        area.index.append(entry("Workflow", doc.name, ("disabled · " if not doc.enabled else "") + doc.starts,
                                "workflows", {"workflow": ident}, ident))
    for c in result.checks:
        if c["Workflow"] in ids:
            target = {"workflow": ids[c["Workflow"]]}
            if c["Where"].startswith("step '") and c["Where"].endswith("'"):
                target["step"] = c["Where"][len("step '"):-1]
        else:
            target = {"workflow": None, "tab": "checks"}
        area.checks.append(point(c["Severity"], "workflows", c["Workflow"] or "(across the workflows)",
                                 c["Check"], c["Details"], target))
    runs = [doc.workflow.get("executionCount") for doc in result.docs]
    area.counts = [("workflows", len(result.docs)), ("enabled", sum(1 for doc in result.docs if doc.enabled)),
                   ("steps", sum(len(doc.steps) for doc in result.docs))]
    if any(isinstance(r, int) for r in runs):
        area.counts.append(("runs", sum(r for r in runs if isinstance(r, int))))
    return area


# -- reading ----------------------------------------------------------------------------------------


def _sources(isc, paths: list[str] | None, origin: str) -> Area:
    from isc_reporter import source_doc

    data = source_doc.load_files(paths) if paths else source_doc.fetch(isc)
    return sources_area(source_doc.analyse(data))


def _mappings(isc, paths: list[str] | None, origin: str) -> Area:
    from isc_reporter import identity_profiles, mappings_html

    if paths:
        profiles, transforms = identity_profiles.load_files(paths)
        policies, names = identity_profiles.load_policies(paths), identity_profiles.load_names(paths)
    else:
        profiles, transforms, names = identity_profiles.fetch(isc)
        policies = identity_profiles.fetch_policies(isc)
    if not profiles:
        raise UsageError("no identity profile")
    return mappings_area(mappings_html.page_data(profiles, transforms, names, origin, policies))


def _lifecycle(isc, paths: list[str] | None, origin: str) -> Area:
    from isc_reporter import lifecycle_report

    data = lifecycle_report.load_files(paths) if paths else lifecycle_report.fetch(isc)
    if not data.profiles:
        raise UsageError("no identity profile")
    return lifecycle_area(lifecycle_report.analyse(data))


def _workflows(isc, paths: list[str] | None, origin: str) -> Area:
    from isc_reporter import workflow_doc

    data = workflow_doc.load_files(paths) if paths else workflow_doc.fetch(isc)
    return workflows_area(workflow_doc.analyse(data))


READERS = {"sources": _sources, "mappings": _mappings, "lifecycle": _lifecycle, "workflows": _workflows}


def read(isc=None, paths: list[str] | None = None, only: list[str] | None = None) -> ConfigDoc:
    """Every area of *only* (all by default), from the tenant or from *paths* (exported files or a snapshot).
    An area that cannot be read is kept, empty, with the reason."""
    from isc_reporter.api import error_message

    if paths:
        for path in paths:
            if not os.path.exists(path):
                raise UsageError(f"'{path}' does not exist")
    origin = (", ".join(os.path.basename(os.path.normpath(path)) for path in paths) if paths
              else getattr(isc, "base_url", ""))
    areas = []
    for name, label in AREAS.items():
        if only and name not in only:
            continue
        log.info("%s: reading", label)
        start = time.perf_counter()
        try:
            area = READERS[name](isc, paths, origin)
        except UsageError as exc:
            area = Area(name, label, note=f"Nothing to document: {exc}.")
        except Exception as exc:                     # one area that fails does not stop the others
            log.warning("%s: not read (%s)", label, error_message(exc))
            area = Area(name, label, note=f"Not read: {error_message(exc)}")
        log.info("%s: %s (%.1f s)", label, ", ".join(f"{value} {what}" for what, value in area.counts)
                 or area.note, time.perf_counter() - start)
        areas.append(area)
    return ConfigDoc(origin, areas)


# -- the page ---------------------------------------------------------------------------------------


def known(index: list[dict]) -> dict[str, dict[str, int]]:
    """What the page documents, by kind: the names a link may give (see :func:`entry`)."""
    found: dict[str, dict[str, int]] = {}
    for item in index:
        found.setdefault(item["kind"], {}).update(dict.fromkeys(item["keys"], 1))
    return found


def _told(html: str, names: dict) -> str:
    """The page of an area, told what the other areas document: its links lead only there."""
    script = ("<script>var ISCR_KNOWN = " + json.dumps(names, ensure_ascii=False).replace("<", "\\u003c")
              .replace(">", "\\u003e").replace("&", "\\u0026") + ";</script>")
    return html.replace("</head>", script + "\n</head>", 1)


def page_data(doc: ConfigDoc, title: str = "") -> dict:
    checks = [c for area in doc.areas for c in area.checks]
    checks.sort(key=lambda c: c["Severity"] != WARNING)
    index = [item for area in doc.areas for item in area.index]
    names = known(index)
    return {"title": title or "Configuration", "subtitle": dashboard.subtitle(doc.origin),
            "areas": [{"id": a.id, "label": a.label, "html": _told(a.html, names) if a.html else "",
                       "note": a.note,
                       "counts": [list(pair) for pair in a.counts],
                       "warnings": sum(1 for c in a.checks if c["Severity"] == WARNING),
                       "info": sum(1 for c in a.checks if c["Severity"] != WARNING)} for a in doc.areas],
            "index": index, "checks": checks}


def static_overview(data: dict) -> str:
    """The overview as plain HTML, for the viewers that show the page without running its script (the
    previews of Teams, SharePoint, OneDrive and some mail clients): the summary of each area and the points
    to check. The script replaces it with the interactive overview."""
    def cell(text) -> str:
        return f"<td>{html.escape(str(text))}</td>"

    def number(value) -> str:
        return f"{value:,}" if isinstance(value, int) else str(value)

    out = ['<p class="lead">The summary of each area and the points to check. The areas, the links between '
           "them and the search need the script of the page: open the file in a browser for them.</p>",
           '<div class="cards">']
    for area in data["areas"]:
        out.append(f'<article class="card"><h2>{html.escape(area["label"])}</h2>')
        if area["html"]:
            counts = "".join(f"<dt>{html.escape(number(value))}</dt><dd>{html.escape(str(name))}</dd>"
                             for name, value in area["counts"])
            out.append(f"<dl>{counts}</dl>")
            tone = "warn" if area["warnings"] else "ok"
            pills = [f'<span class="pill {tone}">{area["warnings"]} warning(s)</span>']
            if area["info"]:
                pills.append(f'<span class="pill info">{area["info"]} information</span>')
            out.append(f'<div class="pills">{"".join(pills)}</div>')
        else:
            out.append(f'<p class="missing">{html.escape(area["note"])}</p>')
        out.append("</article>")
    out.append('</div>\n<h2 class="section">Points to check</h2>')
    columns = ["Severity", "Area", "Object", "Check", "Details"]
    if not data["checks"]:
        out.append('<p class="empty">Nothing to check.</p>')
        return "\n".join(out)
    out.append('<div class="table-wrap"><table><thead><tr>' + "".join(f"<th>{c}</th>" for c in columns)
               + "</tr></thead><tbody>")
    for check in data["checks"]:
        tone = "warn" if check["Severity"] == WARNING else "info"
        severity = f'<td><span class="pill {tone}">{html.escape(check["Severity"])}</span></td>'
        out.append("<tr>" + severity + "".join(cell(check[c]) for c in columns[1:]) + "</tr>")
    out.append("</tbody></table></div>")
    return "\n".join(out)


def render(data: dict) -> str:
    """The page with *data* embedded (see :func:`isc_reporter.html_page.render`): each area's page is a text
    of the data, so it cannot end the script element either. Without its script, the page shows
    :func:`static_overview`."""
    return html_page.render(TEMPLATE, data, data.get("title", ""), static=static_overview(data))


def write_html(path: str, doc: ConfigDoc, title: str = "") -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render(page_data(doc, title)))
    return path

"""Applications: the source apps of the Applications page and the Request Center, with the fields chosen.

One line per application, with the columns given (any field of an application, or of its access profiles:
:data:`FIELDS` lists them, and ``--list-fields`` adds those the tenant returns); or, with
``--expand access-profiles``, one line per access profile of each application. The access profiles of an
application are read only when a column, a breakdown or the expansion needs them: it takes one call per
application. Written as a workbook, a PDF and CSV files, as the search reports. Changes nothing.
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from fnmatch import fnmatchcase

from isc_reporter import reporting
from isc_reporter.errors import UsageError
from isc_reporter.reporting import Expand, ReportType, buckets, by, col, get, share

log = logging.getLogger("isc_reporter")

#: The fields of an application, and of its access profiles: the header of their column and what they are.
FIELDS: dict[str, tuple[str, str]] = {
    "name": ("Application", "the name of the application"),
    "description": ("Description", "its description"),
    "enabled": ("Enabled", "whether it is enabled"),
    "appCenterEnabled": ("In the Request Center", "whether users see it in the Request Center"),
    "provisionRequestEnabled": ("Access requests", "whether access can be requested through it"),
    "matchAllAccounts": ("All accounts", "whether it matches all the accounts of its source"),
    "owner.name": ("Owner", "its owner"),
    "owner.id": ("Owner id", "the id of its owner"),
    "accountSource.name": ("Account source", "the source of its accounts"),
    "accountSource.id": ("Account source id", "the id of that source"),
    "accountSource.useForPasswordManagement": ("Password management", "whether that source is used for "
                                                                      "password management"),
    "accountSource.passwordPolicies.name": ("Password policies", "the password policies of that source"),
    "created": ("Created", "when it was created"),
    "modified": ("Modified", "when it was last changed"),
    "id": ("Id", "its id"),
    "cloudAppId": ("Cloud app id", "its id in the former application model"),
    "accessProfileCount": ("Access profiles", "how many access profiles it gives (reads them)"),
    "accessProfiles.name": ("Access profile list", "the names of its access profiles (reads them)"),
    "accessProfiles.sourceName": ("Access profile sources",
                                  "the sources of its access profiles (reads them)"),
    "accessProfiles.entitlementCount": ("Entitlements per access profile",
                                        "the number of entitlements of each access profile (reads them)"),
}
#: The fields of an access profile, for ``--expand access-profiles``.
ACCESS_FIELDS: dict[str, tuple[str, str]] = {
    "name": ("Access profile", "its name"), "sourceName": ("Source", "its source"),
    "requestable": ("Requestable", "whether it can be requested"), "disabled": ("Disabled",
                                                                                "whether disabled"),
    "entitlementCount": ("Entitlements", "how many entitlements it gives"),
    "description": ("Description", "its description"), "id": ("Access profile id", "its id"),
}
DEFAULT = ["name", "enabled", "appCenterEnabled", "provisionRequestEnabled", "owner.name",
           "accountSource.name",
           "accessProfileCount", "accessProfiles.name", "description", "created", "modified", "id"]
NOT_IN_PDF = {"accessProfiles.name", "description", "created", "modified", "id"}
WIDTHS = {"name": 30, "description": 40, "owner.name": 22, "accountSource.name": 22,
          "accessProfiles.name": 45,
          "created": 20, "modified": 20, "id": 34, "enabled": 9}
ACCESS = ("accessProfiles", "accessProfileCount")          # fields that need the access profiles read
EXPANSION = "access-profiles"


def _column(path: str) -> reporting.Col:
    return col(path, FIELDS.get(path, (None,))[0], WIDTHS.get(path, 16), path not in NOT_IN_PDF)


TYPE = ReportType(
    "applications", "source-apps", "Applications with their owner, account source and access profiles",
    default_query="all applications", sort_field=None,
    columns=[_column(path) for path in DEFAULT],
    breakdowns=[by("accountSource.name", "Account source"), by("owner.name", "Owner"),
                by("enabled", "Enabled"),
                by("appCenterEnabled", "In the Request Center"),
                buckets("accessProfileCount", "Access profiles per application", (0, 1, 5, 10, 20))],
    figures=[("Disabled", share(lambda d: d.get("enabled") is False)),
             ("Not in the Request Center", share(lambda d: d.get("appCenterEnabled") is False)),
             ("Without owner", share(lambda d: not get(d, "owner.id")))],
    expands={EXPANSION: Expand("accessProfiles", "Access profiles",
                               [col("name", "Application", 30), col("accountSource.name", "Account source",
                                                                    22)],
                               [col(path, header, 30 if path in ("name", "description") else 14)
                                for path, (header, _) in ACCESS_FIELDS.items()])},
)


# -- reading ----------------------------------------------------------------------------------------


def fetch(isc, filters: str | None = None, names: list[str] | None = None) -> list[dict]:
    """The applications of the tenant, by name; *filters* is given to the API (``name sw "SAP"``), *names*
    keeps those whose name matches one of them (any case, ``*`` and ``?`` as wildcards)."""
    from isc_reporter.api import list_json

    options = {"x_sail_point_experimental": "true", **({"filters": filters} if filters else {})}
    apps = [app for app in list_json(isc.apps.list_all_source_app_v1_without_preload_content, **options)
            if isinstance(app, dict)]
    if names:
        apps = [app for app in apps if any(fnmatchcase(str(app.get("name", "")).lower(), pattern.lower())
                                           for pattern in names)]
    return sorted(apps, key=lambda app: str(app.get("name", "")).lower())


def needs_access_profiles(columns: list[str] | None, group_by: list[str] | None, expand: str | None) -> bool:
    """Whether the columns (the default ones include them), the breakdowns or the expansion use the access
    profiles."""
    paths = (columns or DEFAULT) + (group_by or [])
    return expand == EXPANSION or any(path.split(".")[0] in ACCESS for path in paths)


def add_access_profiles(isc, apps: list[dict]) -> list[str]:
    """Read the access profiles of each application into it (``accessProfiles``, ``accessProfileCount``);
    returns what could not be read. Without the right to read them, none is read."""
    from isc_reporter.api import error_message, list_json

    notes = []
    for number, app in enumerate(apps, start=1):
        try:
            found = list_json(isc.apps.list_access_profiles_for_source_app_v1_without_preload_content,
                              id=str(app.get("id", "")), x_sail_point_experimental="true")
        except Exception as exc:
            if getattr(exc, "status", None) in (401, 403):
                for other in apps:
                    other.pop("accessProfiles", None)
                    other.pop("accessProfileCount", None)
                return [f"Access profiles not read ({error_message(exc)}): reading them needs the scope "
                        "idn:app-roles:manage."]
            notes.append(f"Access profiles of '{app.get('name', '')}' not read ({error_message(exc)}).")
            continue
        app["accessProfiles"] = sorted((p for p in found if isinstance(p, dict)),
                                       key=lambda p: str(p.get("name", "")).lower())
        app["accessProfileCount"] = len(app["accessProfiles"])
        if number % 50 == 0:
            log.info("Access profiles of %d of %d application(s) read", number, len(apps))
    return notes


# -- fields -----------------------------------------------------------------------------------------


def _paths(value, prefix: str = "", depth: int = 0):
    """The dotted paths of the values of *value*; lists of objects give the paths of their items."""
    if depth > 6:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _paths(item, f"{prefix}{key}" if not prefix else f"{prefix}.{key}", depth + 1)
    elif isinstance(value, list) and any(isinstance(item, dict) for item in value):
        for item in value:
            yield from _paths(item, prefix, depth + 1)
    elif prefix and value is not None:
        yield prefix


def found_fields(apps: list[dict]) -> set[str]:
    return {path for app in apps for path in _paths(app)}


def header(path: str) -> str:
    """The header of the column of a field: its own, or its path in words (``accountSource.type`` ->
    "Account source type")."""
    if path in FIELDS:
        return FIELDS[path][0]
    words = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", part).lower() for part in path.split("."))
    return words[:1].upper() + words[1:]


def available_fields(apps: list[dict]) -> list[tuple[str, str, str]]:
    """``(field, header, what it is)``: the known fields, then the other fields the applications read have
    (not those a known field details, such as ``accountSource.passwordPolicies``)."""
    rows = [(path, header, what) for path, (header, what) in FIELDS.items()]
    rows += [(path, header(path), "returned by the tenant") for path in sorted(found_fields(apps))
             if path not in FIELDS and not path.startswith("accessProfiles.")
             and not any(known.startswith(path + ".") for known in FIELDS)]
    return rows


def unknown_fields(paths: list[str], apps: list[dict]) -> list[str]:
    """The fields chosen that are neither known nor in any application read: a typo, probably."""
    found = found_fields(apps)
    return [path for path in paths if path not in FIELDS and path not in found]


# -- the report -------------------------------------------------------------------------------------


def build(apps: list[dict], *, columns: list[str] | None = None, group_by: list[str] | None = None,
          expand: str | None = None, title: str = "", origin: str = "", query: str = "",
          notes: list[str] | None = None) -> reporting.Report:
    if expand and expand != EXPANSION:
        raise UsageError(f"applications can only expand '{EXPANSION}'")
    read = any("accessProfiles" in app for app in apps)
    report_type = TYPE
    if not read:                     # nothing to say about access profiles that were not read
        report_type = replace(TYPE, columns=[_column(p) for p in DEFAULT if p.split(".")[0] not in ACCESS],
                              breakdowns=[b for b in TYPE.breakdowns if "Access profiles" not in b.title])
    return reporting.build(report_type, apps, query=query or TYPE.default_query,
                           title=title or "Applications",
                           columns=columns, group_by=group_by, expand=expand, origin=origin,
                           headers={path: header(path) for path in (columns or []) + (group_by or [])},
                           notes=notes)


def query_text(filters: str | None, names: list[str] | None) -> str:
    parts = [f"filters: {filters}"] if filters else []
    parts += [f"name: {', '.join(names)}"] if names else []
    return "; ".join(parts) or "all applications"

"""Documentation of the sources: for each source, what it is and how it is connected, its account schema,
the identity attributes it feeds, what ISC writes to it, how its accounts are correlated, what the
lifecycle states do to them, the access defined on it and everything that depends on it, with checks.
Read-only.

Two maps go with it:

* **the source landscape**: the sources that create identities or feed their attributes, the identity
  profiles, and the sources ISC provisions, with a numbered arrow for each flow between them;
* **the data flow of each source**: where the values ISC writes to it come from (upstream sources,
  identity attributes), and where the values it feeds go (identity attributes, downstream sources).
"""

from __future__ import annotations

import json
import logging
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from isc_reporter import (
    attribute_usage,
    criteria,
    dashboard,
    diagram,
    html_page,
    lifecycle,
    source_status,
)
from isc_reporter.errors import UsageError
from isc_reporter.identity_profiles import INFO, WARNING, _Walk, explain, logic, mapping_rows

log = logging.getLogger("isc_reporter")

USAGE_ORDER = ("CREATE", "UPDATE", "ENABLE", "DISABLE", "DELETE", "ASSIGN", "UNASSIGN", "CHANGE_PASSWORD",
               "UNLOCK")
PROFILE, TRANSFORM, POLICY, ROLE, ACCESS_PROFILE = ("Identity profile", "Transform", "Provisioning policy",
                                                    criteria.ROLE, "Access profile")
LIFECYCLE, WORKFLOW, RULE, PASSWORD, SOD, DESK = ("Lifecycle state", "Workflow", "Connector rule",
                                                  "Password policy", "SoD policy", "Service desk")
USED_ORDER = (PROFILE, TRANSFORM, POLICY, ROLE, criteria.DIMENSION, ACCESS_PROFILE, SOD, LIFECYCLE, WORKFLOW,
              RULE, PASSWORD, DESK)
#: Identity attributes ISC sets without a mapping.
SET_BY_ISC = {"manager", "identityState"}
#: Fields of provisioning policies the connectors handle themselves, not attributes of the schema.
CONNECTOR_FIELDS = {"password", "currentpassword", "iiqdisabled", "iiqlocked", "ac_newparent", "ac_newname"}
MAX_BOXES = 14                       # identity attributes per column of a data flow map
SOURCE_BOX, ATTRIBUTE_BOX, PROFILE_BOX = (220.0, 74.0), (196.0, 48.0), (214.0, 60.0)
ROLES = {"authoritative": ("43A047", "Authoritative: creates identities"),
         "feeds": ("00897B", "Feeds identity attributes"),
         "provisioned": ("1E88E5", "Provisioned by ISC (connector)"),
         "tickets": ("FB8C00", "Provisioned by tickets or work items"),
         "other": ("90A4AE", "Neither read nor provisioned")}
PROFILE_COLOUR, ATTRIBUTE_COLOUR, FOCUS_FILL = "5E35B1", "78909C", "E0F2F1"
FLOW_COLOURS = {"authoritative": "2E7D32", "feeds": "00897B", "provisions": "1E88E5", "lifecycle": "FB8C00",
                "in": "00897B", "out": "1E88E5", "correlation": "78909C"}


# -- reading --------------------------------------------------------------------------------------


@dataclass
class SourceDocData:
    sources: list[dict]                       # every source; those documented with their schemas, policies...
    chosen: list[str]                         # ids (or names) of the sources documented
    profiles: list[dict]
    transforms: dict[str, dict]
    states: lifecycle.Lifecycle
    objects: criteria.Objects = field(default_factory=criteria.Objects)
    status: source_status.SourceData | None = None      # health, accounts, aggregation: from the tenant only
    display: dict[str, str] = field(default_factory=dict)
    system: set = field(default_factory=set)            # identity attributes ISC sets itself
    origin: str = ""
    notes: list[str] = field(default_factory=list)
    profiles_read: bool = True      # False: exported files without profiles, the checks on them are skipped


def key(source: dict) -> str:
    return str(source.get("id") or source.get("name") or "")


def fetch(isc, patterns: list[str] | None = None) -> SourceDocData:
    """Everything from the tenant. What cannot be read is noted, and the report goes on."""
    from isc_reporter import identity_profiles, snapshot
    from isc_reporter.api import call, call_json, error_message, list_json, model_json

    sources = list_json(isc.sources.list_sources_v1_without_preload_content)
    status = source_status.fetch(isc, patterns, listed=sources)
    if not status.sources:
        raise UsageError("no source matches --source" if patterns else "no source to document")
    for pattern in status.unmatched:
        log.warning("--source %s matches no source", pattern)
    chosen = [key(s) for s in status.sources]
    notes = list(status.notes)
    unread: list[str] = []
    for source in sources:
        if key(source) in chosen:
            detail = status.details.get(source.get("id", ""), {})
            source["provisioningPolicies"] = detail.get(source_status.POLICIES)
            source["correlationConfig"] = detail.get(source_status.CORRELATION)
            try:
                source["schemas"] = call_json(isc.sources.get_source_schemas_v1_without_preload_content,
                                              source_id=source.get("id", "")) or []
            except Exception as exc:
                unread.append(f"schemas of {source.get('name', '')} ({error_message(exc)})")
        else:
            try:            # the other sources: for what they read from the documented ones
                source["provisioningPolicies"] = list_json(
                    isc.sources.list_provisioning_policies_v1_without_preload_content,
                    source_id=source.get("id"))
            except Exception as exc:
                unread.append(f"provisioning policies of {source.get('name', '')} ({error_message(exc)})")
    if unread:
        notes.append(f"Not read: {'; '.join(unread[:10])}{' ...' if len(unread) > 10 else ''}.")
    profiles, transforms, display = identity_profiles.fetch(isc)
    system: set = set()
    try:
        definitions = [model_json(a) for a in call(isc.identity_attributes.list_identity_attributes_v1,
                                                   include_system=True) or []]
        system = {d.get("name", "") for d in definitions if d.get("system")}
    except Exception as exc:
        notes.append(f"Identity attributes not read ({error_message(exc)}).")
    states = lifecycle.fetch(isc, profiles)
    notes += states.notes
    objects = criteria.fetch(isc, sources=False)
    for attribute, kind in (("access_profiles", "access-profiles"), ("sod_policies", "sod-policies"),
                            ("workflows", "workflows"), ("rules", "connector-rules"),
                            ("password_policies", "password-policies")):
        try:
            listed = snapshot._list(isc, snapshot.KINDS[kind])
            setattr(objects, attribute, [o for o in listed if isinstance(o, dict)])
        except Exception as exc:
            objects.notes.append(f"{snapshot.KINDS[kind].label} not read ({error_message(exc)}).")
    return SourceDocData(sources, chosen, profiles, transforms, states, objects, status, display, system,
                         isc.base_url, notes + objects.notes)


def load_files(paths: list[str], patterns: list[str] | None = None) -> SourceDocData:
    """The same from exported files or a snapshot, without the live status (health, accounts,
    aggregations)."""
    from isc_reporter.identity_profiles import is_transform, iter_objects, load_names
    from isc_reporter.source_usage import _kind

    for path in paths:
        if not os.path.exists(path):
            raise UsageError(f"'{path}' does not exist")
    profiles, transforms, sources, system = [], {}, [], set()
    found: dict[str, list[dict]] = defaultdict(list)
    for obj in iter_objects(paths):
        if "identityAttributeConfig" in obj:
            profiles.append(obj)
        elif "connector" in obj or "connectorAttributes" in obj or "connectorName" in obj:
            sources.append(obj)
        elif is_transform(obj):
            transforms[obj["name"]] = obj
        elif obj.get("name") and "standard" in obj and obj.get("system"):
            system.add(obj["name"])
        else:
            kind = _kind(obj)
            if kind:
                found[kind].append(obj)
    chosen, unmatched = source_status.select(sources, patterns)
    for pattern in unmatched:
        log.warning("--source %s matches no source", pattern)
    if not chosen:
        raise UsageError("no source matches --source" if patterns else "no source found in the given files")
    loaded = criteria.load_files(paths)
    objects = criteria.Objects(roles=loaded.roles, segments=loaded.segments)
    for attribute in ("access_profiles", "sod_policies", "workflows", "rules", "password_policies"):
        setattr(objects, attribute, found.get(attribute) or None)
    states = lifecycle.from_files(profiles, paths)
    notes = ["The live status (health, accounts, aggregations, attribute synchronization) is not in exported "
             "files: run on the tenant to see it."]
    for label, value in (("Identity profiles", profiles), ("Roles", objects.roles),
                         ("Access profiles", objects.access_profiles), ("Workflows", objects.workflows),
                         ("Connector rules", objects.rules)):
        if not value:
            notes.append(f"{label} not in the exported files: not analysed.")
    origin = ", ".join(str(path).rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1] for path in paths)
    return SourceDocData(sources, [key(s) for s in chosen], profiles, transforms, states, objects, None,
                         load_names(paths), system, origin, notes, profiles_read=bool(profiles))


# -- what refers to what --------------------------------------------------------------------------


class _Index:
    """Lookups over the whole configuration, computed once."""

    def __init__(self, data: SourceDocData):
        self.data = data
        self.by_key: dict[str, dict] = {}
        for source in data.sources:
            for value in (source.get("id"), source.get("name")):
                if value:
                    self.by_key.setdefault(str(value).lower(), source)
        self.names = {key(s): str(s.get("name") or key(s)) for s in data.sources}
        self.rows: dict[str, list[dict]] = {}
        #: identity attribute -> [(profile, [source names read])]
        self.origins: dict[str, list[tuple[str, list[str]]]] = defaultdict(list)
        for profile in data.profiles:
            rows = mapping_rows(profile, data.transforms, data.display)
            for row in rows:
                row["sources_read"] = list(dict.fromkeys(self.name(s) for s, _ in row["leaves"]))
                self.origins[row["identity_attribute"]].append((profile.get("name", ""), row["sources_read"]))
            self.rows[profile.get("name", "")] = rows
        self.mapped = set(self.origins)
        self.known = self.mapped | set(data.display) | set(data.system) | SET_BY_ISC

    def desk(self, source: dict) -> str:
        status = self.data.status
        return status.service_desks.get(source.get("id", ""), "") if status else ""

    def role(self, source: dict) -> str:
        """What the source is for: authoritative (it creates identities), provisioned (by its connector),
        tickets (a service desk, or work items for the access defined on it), feeds (identity attributes are
        read from it) or other."""
        name = str(source.get("name") or key(source))
        mode = source_status.provisioning(source, self.desk(source))
        if source.get("authoritative") or any(self.authoritative(p, source) for p in self.data.profiles):
            return "authoritative"
        if mode == source_status.CONNECTOR:
            return "provisioned"
        if mode == source_status.SERVICE_DESK:
            return "tickets"
        if any(name in names for found in self.origins.values() for _, names in found):
            return "feeds"
        has_access = any(self.source(ap.get("source") or {}) is source
                         for ap in self.data.objects.access_profiles or [])
        acted = any(_named(state, source) for states in self.data.states.states.values() for state in states)
        return "tickets" if has_access or acted or source.get("provisioningPolicies") else "other"

    def authoritative(self, profile: dict, source: dict) -> bool:
        ref = profile.get("authoritativeSource") or {}
        return bool(ref) and self.source(ref) is source

    def name(self, ref) -> str:
        """The name of the source an id, a name or a reference designates."""
        if isinstance(ref, dict):
            ref = ref.get("id") or ref.get("name") or ""
        source = self.by_key.get(str(ref).lower())
        return str(source.get("name") or ref) if source else str(ref)

    def source(self, ref) -> dict | None:
        if isinstance(ref, dict):
            return self.by_key.get(str(ref.get("id") or "").lower()) or self.by_key.get(
                str(ref.get("name") or "").lower())
        return self.by_key.get(str(ref).lower())

    def fields(self, source: dict):
        """``(usage, field)`` of the provisioning policies of *source*, in the order of the usages."""
        policies = [p for p in source.get("provisioningPolicies") or [] if isinstance(p, dict)]
        policies.sort(key=lambda p: (USAGE_ORDER.index(str(p.get("usageType") or "").upper())
                                     if str(p.get("usageType") or "").upper() in USAGE_ORDER else 99,
                                     str(p.get("name") or "")))
        for policy in policies:
            for item in policy.get("fields") or []:
                if isinstance(item, dict):
                    yield str(policy.get("usageType") or policy.get("name") or "?"), item

    def reads(self, item: dict) -> tuple[list[str], list[tuple[str, str]]]:
        """The identity attributes and the account attributes ``(source, attribute)`` a field reads."""
        parts = [item.get("transform"), item.get("attributes")]
        identity = [name for name, _ in attribute_usage.references(parts, self.data.transforms, self.known)]
        walk = _Walk(self.data.transforms)
        walk.text(item.get("transform") or {})
        return list(dict.fromkeys(identity)), [(self.name(s), a) for s, a in walk.leaves]

    def origin_text(self, attribute: str) -> str:
        found = self.origins.get(attribute)
        if not found:
            return "set by ISC" if attribute in SET_BY_ISC | self.data.system else "no profile computes it"
        return "; ".join(f"{profile}: {', '.join(names) or 'no source'}" for profile, names in found)


def _usage(usages) -> str:
    ordered = sorted(set(usages), key=lambda u: (USAGE_ORDER.index(u) if u in USAGE_ORDER else 99, u))
    return ", ".join(ordered)


def _short(text, size: int = 400) -> str:
    text = str(text or "").strip()
    return text if len(text) <= size else text[:size - 1] + "…"


# -- one source -----------------------------------------------------------------------------------


@dataclass
class SourceDoc:
    source: dict
    row: dict                                  # its line in the Sources sheet (source_status columns)
    role: str                                  # authoritative, feeds, provisioned, tickets, other
    card: list[tuple[str, str]]
    schema: list[dict]
    groups: list[str]                          # entitlement types
    inbound: list[dict]
    outbound: list[dict]
    sync: list[dict]
    correlation: list[dict]
    lifecycle: list[dict]
    access: list[dict]
    used_by: list[dict]
    checks: list[tuple[str, str, str, str]]
    flows: list[dict] = field(default_factory=list)
    flow_map: diagram.Diagram | None = None

    @property
    def name(self) -> str:
        return str(self.source.get("name") or key(self.source))


def _account_schema(source: dict) -> tuple[dict | None, list[str]]:
    schemas = [s for s in source.get("schemas") or [] if isinstance(s, dict)]
    account = next((s for s in schemas if str(s.get("name", "")).lower() == "account"), None)
    if account is None:
        account = next((s for s in schemas if str(s.get("nativeObjectType",
                                                        "")).lower() in ("user", "account")),
                       None)
    return account, [str(s.get("name", "")) for s in schemas if s is not account]


def document(source: dict, index: _Index) -> SourceDoc:
    data = index.data
    status = data.status or source_status.SourceData(
        [source], {source.get("id", ""): {source_status.POLICIES: source.get("provisioningPolicies"),
                                          source_status.CORRELATION: source.get("correlationConfig")}})
    desk = index.desk(source)
    row = source_status.source_row(status, source)
    account, groups = _account_schema(source)
    inbound = _inbound(source, index)
    outbound = _outbound(source, index)
    correlation = _correlation(source)
    lifecycle_rows = _lifecycle(source, index)
    access = _access(source, index)
    doc = SourceDoc(source, row, index.role(source), _card(source, row, account, groups, data.status),
                    _schema(account, inbound, outbound, correlation, status, source), groups, inbound,
                    outbound,
                    _sync(status, source), correlation, lifecycle_rows, access, [], [])
    doc.used_by = _used_by(doc, index, desk)
    doc.checks = _checks(doc, index, status)
    doc.flow_map, doc.flows = flow_map(doc, index)
    return doc


def _card(source: dict, row: dict, account: dict | None, groups: list[str], live) -> list[tuple[str, str]]:
    pairs = [("Description", row["Description"]), ("Connector", row["Connector"] or row["Type"]),
             ("Connection", row["Connection"]), ("Authoritative", row["Authoritative"]),
             ("How ISC changes its accounts", row["Provisioning"] + (f" ({row['Service desk']})"
                                                                    if row["Service desk"] else "")),
             ("Features", row["Features"]), ("Virtual appliance cluster", row["Cluster"]),
             ("Owner", row["Owner"]), ("Management group", row["Management group"]),
             ("Account id attribute", (account or {}).get("identityAttribute", "")),
             ("Account name attribute", (account or {}).get("displayAttribute", "")),
             ("Entitlement types", ", ".join(groups)), ("Provisioning policies",
                                                        row["Provisioning policies"]),
             ("Before provisioning rule", row["Before provisioning rule"]),
             ("Account correlation", row["Account correlation"]), ("Manager correlation",
                                                                   row["Manager correlation"]),
             ("Delete threshold",
              f"{row['Delete threshold']}%" if row["Delete threshold"] is not None else "")]
    if live is not None:
        pairs += [("Health", f"{row['Health']}: {row['Status']}"), ("Accounts", row["Accounts"]),
                  ("Uncorrelated accounts", row["Uncorrelated"]),
                  ("Aggregation schedule", row["Aggregation schedule"]),
                  ("Last aggregation", " ".join(filter(None, (row["Last aggregation"],
                                                              row["Last aggregation result"])))),
                  ("Attribute synchronization", row["Attribute sync"])]
    pairs += [("Created", row["Created"]), ("Modified", row["Modified"]), ("Id", row["Id"])]
    return [(label, "" if value is None else str(value)) for label, value in pairs if value not in (None, "")]


def _inbound(source: dict, index: _Index) -> list[dict]:
    """The identity attributes computed from the account attributes of the source, profile by profile."""
    name = str(source.get("name") or key(source))
    rows = []
    for profile in index.data.profiles:
        authoritative = index.authoritative(profile, source)
        for row in index.rows.get(profile.get("name", ""), []):
            mine = [attribute for s, attribute in row["leaves"] if index.name(s) == name]
            if not mine:
                continue
            others = [s for s in row["sources_read"] if s != name]
            rows.append({"Identity profile": profile.get("name", ""),
                         "Identity attribute": row["identity_attribute"],
                         "Display name": row["display_name"],
                         "Account attributes": ", ".join(dict.fromkeys(mine)),
                         "Also reads": ", ".join(others), "Mapping": row["mapping"],
                         "How": row["explanation"],
                         "Authoritative": "yes" if authoritative else "no"})
    return rows


def _outbound(source: dict, index: _Index) -> list[dict]:
    """What ISC writes to the accounts of the source: the fields of its provisioning policies."""
    rows = []
    transforms = index.data.transforms
    for usage, item in index.fields(source):
        identity, accounts = index.reads(item)
        transform = item.get("transform") if isinstance(item.get("transform"), dict) else None
        if transform:
            walk = _Walk(transforms)
            walk.text(transform)
            value = explain(transform, walk)
        elif str(item.get("type") or "").lower() == "secret":
            value = "A password: generated, or typed when the account is requested."
        elif item.get("attributes"):
            value = "Set with: " + _short(json.dumps(item["attributes"], ensure_ascii=False), 200)
        else:
            value = "No value from ISC (asked when the account is requested, or set by the source)."
        rows.append({"Policy": usage, "Account attribute": str(item.get("name") or "?"), "Value": value,
                     "Identity attributes": ", ".join(identity),
                     "Coming from": "\n".join(f"{a}: {index.origin_text(a)}" for a in identity),
                     "Other sources read": ", ".join(f"{s}.{a}" for s, a in accounts),
                     "Logic": logic(transform, transforms) if transform else "",
                     "Required": "yes" if item.get("isRequired") else "no"})
    return rows


def _correlation(source: dict) -> list[dict]:
    rows = []
    config = source.get("correlationConfig") or {}
    for item in config.get("attributeAssignments") or []:
        rows.append({"Correlation": "Account", "Identity attribute": str(item.get("property") or ""),
                     "Account attribute": str(item.get("value") or ""),
                     "How": f"{str(item.get('operation') or 'EQ').upper()}"
                            + (", any case" if item.get("ignoreCase") else "")})
    rule = (source.get("accountCorrelationRule") or {}).get("name")
    if rule:
        rows.append({"Correlation": "Account", "Identity attribute": "", "Account attribute": "",
                     "How": f"rule '{rule}'"})
    manager = source.get("managerCorrelationMapping") or {}
    if manager.get("accountAttributeName"):
        rows.append({"Correlation": "Manager",
                     "Identity attribute": str(manager.get("identityAttributeName") or ""),
                     "Account attribute": str(manager["accountAttributeName"]),
                     "How": "the manager is the identity whose attribute equals the account's"})
    rule = (source.get("managerCorrelationRule") or {}).get("name")
    if rule:
        rows.append({"Correlation": "Manager", "Identity attribute": "", "Account attribute": "",
                     "How": f"rule '{rule}'"})
    return rows


def _sync(status: source_status.SourceData, source: dict) -> list[dict]:
    attributes = status.details.get(source.get("id", ""), {}).get(source_status.SYNC) or []
    return [{"Identity attribute": str(a.get("name") or ""), "Display name": str(a.get("displayName") or ""),
             "Account attribute": str(a.get("target") or ""),
             "Synchronized": "yes" if a.get("enabled") else "no"}
            for a in attributes]


def _named(state: dict, source: dict) -> bool:
    """Whether an account action of the lifecycle state names the source (not only "all sources")."""
    return any(key(source) in (action.get("sourceIds") or []) for action in state.get("accountActions") or [])


def _lifecycle(source: dict, index: _Index) -> list[dict]:
    """What each lifecycle state does to the accounts of the source. Actions on all sources count for the
    sources that are not authoritative."""
    data = index.data
    name = str(source.get("name") or key(source))
    others = {key(s): str(s.get("name") or key(s)) for s in data.sources if not s.get("authoritative")}
    names = {**others, key(source): name}
    access = {str(ap.get("id")): str(ap.get("name") or ap.get("id"))
              for ap in data.objects.access_profiles or [] if index.source(ap.get("source") or {}) is source}
    rows = []
    for profile in data.profiles:
        for state in lifecycle.states_of(data.states, profile):
            explicit = _named(state, source)
            action = lifecycle.per_source(state, names).get(name, "")
            if source.get("authoritative") and not explicit:
                action = ""                   # "all sources" does not mean the authoritative ones
            granted = [access[i] for i in state.get("accessProfileIds") or [] if i in access]
            if action or granted:
                rows.append({"Identity profile": profile.get("name", ""),
                             "Lifecycle state": f"{state.get('name', '')} ({state.get('technicalName', '')})",
                             "Enabled": "yes" if state.get("enabled") else "no",
                             "Identity state": str(state.get("identityState") or ""), "Accounts": action,
                             "Access profiles granted": ", ".join(granted)})
    return rows


def _holders(role: dict):
    yield criteria.ROLE, str(role.get("name", "")), role
    for dimension in role.get("dimensions") or []:
        yield criteria.DIMENSION, f"{role.get('name', '')} / {dimension.get('name', '')}", dimension


def _access(source: dict, index: _Index) -> list[dict]:
    """The access profiles of the source, with what grants them."""
    data = index.data
    grantors: dict[str, list[str]] = defaultdict(list)
    for role in data.objects.roles or []:
        for kind, name, holder in _holders(role):
            for ref in holder.get("accessProfiles") or []:
                if isinstance(ref, dict) and ref.get("id"):
                    grantors[str(ref["id"])].append(f"{kind.lower()} {name}")
    for profile in data.profiles:
        for state in lifecycle.states_of(data.states, profile):
            for ap_id in state.get("accessProfileIds") or []:
                grantors[str(ap_id)].append(f"lifecycle state {profile.get('name', '')} / "
                                            f"{state.get('name', '')}")
    segments = {s.get("id"): s.get("name", "") for s in data.objects.segments or []}
    rows = []
    for ap in data.objects.access_profiles or []:
        if index.source(ap.get("source") or {}) is not source:
            continue
        entitlements = [str(r.get("name") or r.get("id") or "") for r in ap.get("entitlements") or []
                        if isinstance(r, dict)]
        rows.append({"Access profile": str(ap.get("name", "")), "Enabled": "no" if ap.get("enabled") is False
                     else "yes", "Requestable": "yes" if ap.get("requestable") else "no",
                     "Entitlements": "\n".join(entitlements),
                     "Granted by": "\n".join(grantors.get(str(ap.get("id")), [])),
                     "Segments": ", ".join(segments.get(s, s) for s in ap.get("segments") or [])})
    return sorted(rows, key=lambda r: r["Access profile"].lower())


def _used_by(doc: SourceDoc, index: _Index, desk: str) -> list[dict]:
    """Everything that depends on the source."""
    from isc_reporter.source_usage import _mentions, _places, attached_rules

    data, source = index.data, doc.source
    name, ident = doc.name, str(source.get("id") or "")
    rows = []

    def add(kind, obj, enabled, how, where=""):
        rows.append({"Type": kind, "Object": str(obj or ""), "Enabled": enabled, "How": how,
                     "Where": str(where or "")})

    for profile in data.profiles:
        mine = [r for r in doc.inbound if r["Identity profile"] == profile.get("name", "")]
        if index.authoritative(profile, source):
            add(PROFILE, profile.get("name", ""), "", "its accounts create the identities of the profile",
                f"{len(mine)} identity attribute(s) computed from it")
        elif mine:
            add(PROFILE, profile.get("name", ""), "", f"computes {len(mine)} identity attribute(s) from it",
                ", ".join(r["Identity attribute"] for r in mine))
    for transform_name, definition in sorted(data.transforms.items(), key=lambda kv: kv[0].lower()):
        walk = _Walk(data.transforms)
        walk.text({"type": definition.get("type"), "attributes": definition.get("attributes")})
        read = [a for s, a in walk.leaves if index.name(s) == name]
        if read:
            add(TRANSFORM, transform_name, "", "reads its account attributes", ", ".join(dict.fromkeys(read)))
    for other in data.sources:
        if other is source:
            continue
        for usage, item in index.fields(other):
            _, accounts = index.reads(item)
            read = [a for s, a in accounts if s == name]
            if read:
                add(POLICY, f"{other.get('name', '')} / {usage}", "",
                    f"the field '{item.get('name', '?')}' reads {', '.join(dict.fromkeys(read))}",
                    f"{usage} policy of {other.get('name', '')}")
    for role in data.objects.roles or []:
        enabled = "no" if role.get("enabled") is False else "yes"
        for kind, holder_name, holder in _holders(role):
            node = (_object(holder.get("membership")) or {}).get("criteria")
            leaves = [leaf for leaf in criteria.leaves(node) if index.source(
                (_object(leaf.get("key")) or {}).get("sourceId") or "") is source] if node else []
            if leaves:
                add(kind, holder_name, enabled, "membership criteria read its accounts or entitlements",
                    criteria.criteria_text(node, {ident: name}))
            granted = [r.get("name") or r.get("id") for r in holder.get("accessProfiles") or []
                       if isinstance(r, dict) and r.get("name") in {a["Access profile"] for a in doc.access}]
            if granted:
                add(kind, holder_name, enabled, "grants its access profiles", ", ".join(map(str, granted)))
    for row in doc.access:
        add(ACCESS_PROFILE, row["Access profile"], row["Enabled"], "grants entitlements of the source",
            row["Entitlements"].replace("\n", ", "))
    entitlement_ids = {str(r.get("id")) for ap in data.objects.access_profiles or []
                       if index.source(ap.get("source") or {}) is source
                       for r in ap.get("entitlements") or [] if isinstance(r, dict)}
    for policy in data.objects.sod_policies or []:
        conflict = _object(policy.get("conflictingAccessCriteria")) or {}
        items = [i for side in ("leftCriteria", "rightCriteria")
                 for i in _dicts((_object(conflict.get(side)) or {}).get("criteriaList"))]
        hit = [str(i.get("name") or i.get("id")) for i in items if str(i.get("id")) in entitlement_ids]
        query = policy.get("policyQuery")
        if hit or (isinstance(query, str) and _mentions(query, ident, name)):
            add(SOD, str(policy.get("name", "")), "yes" if str(policy.get("state", "")).upper() == "ENFORCED"
                else "no", "looks for its entitlements", ", ".join(hit) or "named in the query")
    for row in doc.lifecycle:
        if row["Accounts"]:
            add(LIFECYCLE, f"{row['Identity profile']} / {row['Lifecycle state']}", row["Enabled"],
                f"{row['Accounts']} its accounts when an identity enters the state")
    for workflow in data.objects.workflows or []:
        parts = {k: v for k, v in workflow.items() if k in ("trigger", "definition")}
        places = []
        for path in _places(parts, ident, name):
            places.append(f"step '{path[2]}'" if path[:2] == ("definition", "steps") and len(path) > 2
                          else (path[0] if path else "workflow"))
        if places:
            add(WORKFLOW, str(workflow.get("name", "")), "yes" if workflow.get("enabled") else "no",
                "names the source", ", ".join(dict.fromkeys(places)))
    for rule_name, where in attached_rules(source, data.objects.rules):
        add(RULE, rule_name, "", "runs for the source", where)
    for rule in data.objects.rules or []:
        script = (_object(rule.get("sourceCode")) or {}).get("script")
        if isinstance(script, str) and _mentions(script, ident, name):
            add(RULE, str(rule.get("name", "")), "", "its code names the source",
                f"type {rule.get('type') or '?'}")
    for policy in data.objects.password_policies or []:
        if ident and ident in _texts(policy.get("sourceIds")):
            add(PASSWORD, str(policy.get("name", "")), "", "sets the password rules of its accounts")
    if desk:
        add(DESK, desk, "", "provisions its accounts through tickets")
    unique = {tuple(r.values()): r for r in rows}
    return sorted(unique.values(), key=lambda r: (USED_ORDER.index(r["Type"]), r["Object"].lower()))


def _schema(account: dict | None, inbound, outbound, correlation, status, source) -> list[dict]:
    read: dict[str, list[str]] = defaultdict(list)
    for row in inbound:
        for attribute in row["Account attributes"].split(", "):
            read[attribute].append(f"{row['Identity profile']}: {row['Identity attribute']}")
    written: dict[str, list[str]] = defaultdict(list)
    for row in outbound:
        written[row["Account attribute"]].append(row["Policy"])
    for row in _sync(status, source):
        if row["Synchronized"] == "yes":
            written[row["Account attribute"]].append(f"attribute sync from {row['Identity attribute']}")
    matched = {row["Account attribute"]: row for row in correlation if row["Account attribute"]}
    attributes = [a for a in (account or {}).get("attributes") or [] if isinstance(a, dict)]
    names = [str(a.get("name") or "") for a in attributes]
    for special in ("identityAttribute", "displayAttribute"):
        name = str((account or {}).get(special) or "")
        if name and name not in names:
            attributes.insert(0, {"name": name})
            names.insert(0, name)
    rows = []
    for item in attributes:
        name = str(item.get("name") or "")
        flags = [label for flag, label in (("isMulti", "multi-valued"), ("isEntitlement", "entitlement"),
                                           ("isGroup", "group")) if item.get(flag)]
        if name == (account or {}).get("identityAttribute"):
            flags.append("account id")
        if name == (account or {}).get("displayAttribute"):
            flags.append("account name")
        link = matched.get(name)
        rows.append({"Account attribute": name, "Type": str(item.get("type") or ""),
                     "Flags": ", ".join(flags),
                     "Read by": "\n".join(read.get(name, [])),
                     "Written by": _usage_text(written.get(name, [])),
                     "Correlation": f"{link['Correlation'].lower()}: identity.{link['Identity attribute']}"
                     if link else "", "Description": str(item.get("description") or "")})
    for name in sorted(set(read) | set(written) | set(matched)):
        if name not in names:
            link = matched.get(name)
            special = name.lower() in CONNECTOR_FIELDS
            flag = "handled by the connector" if special else "not in the schema" if account else ""
            rows.append({"Account attribute": name, "Type": "", "Flags": flag,
                         "Read by": "\n".join(read.get(name, [])),
                         "Written by": _usage_text(written.get(name, [])),
                         "Correlation": f"{link['Correlation'].lower()}: "
                                        f"identity.{link['Identity attribute']}"
                         if link else "", "Description": ""})
    return rows


def _usage_text(items: list[str]) -> str:
    """``CREATE, UPDATE, attribute sync from ...``: the policies first."""
    usages = [i for i in items if i in USAGE_ORDER]
    others = list(dict.fromkeys(i for i in items if i not in USAGE_ORDER))
    return ", ".join(([_usage(usages)] if usages else []) + others)


def _checks(doc: SourceDoc, index: _Index, status: source_status.SourceData) -> list[tuple[str, str, str,
                                                                                           str]]:
    data, source = index.data, doc.source
    found = []
    for check in source_status.source_checks(status, source, doc.row):
        if data.status is None and check["Check"] in ("Health not known", "Source in error"):
            continue
        found.append((check["Severity"], doc.name, check["Check"],
                      f"{check['Details']} {check['Recommendation']}"))
    account, _ = _account_schema(source)
    in_schema = {str(a.get("name") or "") for a in (account or {}).get("attributes") or []
                 if isinstance(a, dict)}
    in_schema |= {str((account or {}).get(k) or "") for k in ("identityAttribute", "displayAttribute")} - {""}
    for row in doc.schema:
        if account and row["Flags"] == "not in the schema":
            uses = "; ".join(filter(None, (row["Read by"].replace("\n", ", "), row["Written by"],
                                           row["Correlation"])))
            found.append((WARNING, f"account attribute {row['Account attribute']}", "Not in the schema",
                          f"Used ({uses}), but the account schema of the source has no such attribute: the "
                          "value "
                          "is always empty, or it is not sent."))
    # Without the profiles (exported files that have none), what no profile computes is not known.
    read = data.profiles_read
    for row in doc.correlation:
        attribute = row["Identity attribute"]
        if read and attribute and attribute not in index.known:
            found.append((WARNING, f"{row['Correlation'].lower()} correlation",
                          "Identity attribute not computed",
                          f"Correlates on the identity attribute '{attribute}', which no identity profile "
                          "computes: no account matches."))
    for row in doc.outbound:
        for attribute in filter(None, row["Identity attributes"].split(", ")):
            if attribute not in index.mapped and attribute not in SET_BY_ISC | data.system:
                if not read:
                    continue
                found.append((WARNING, f"{row['Policy']} policy, {row['Account attribute']}",
                              "Identity attribute not computed",
                              f"Writes the identity attribute '{attribute}', which no identity profile "
                              "computes: "
                              "the account attribute gets no value."))
            elif any(doc.name in names for _, names in index.origins.get(attribute, [])):
                found.append((INFO, f"{row['Policy']} policy, {row['Account attribute']}",
                              "Writes back what it feeds",
                              f"Writes '{attribute}', which is itself computed from this source: check that "
                              "the two cannot keep changing each other."))
    if (read and doc.role == "authoritative"
            and not any(index.authoritative(p, source) for p in data.profiles)):
        found.append((WARNING, doc.name, "Authoritative source without identity profile",
                      "Marked as authoritative, but no identity profile is built from it: its accounts "
                      "create no "
                      "identity."))
    if (doc.role == "provisioned" and "ENABLE" in (source.get("features") or [])
            and any(str(s.get("identityState") or "").startswith("INACTIVE")
                    for states in data.states.states.values() for s in states)
            and not any(row["Accounts"] in ("Disable", "Delete") for row in doc.lifecycle)):
        found.append((INFO, doc.name, "Accounts kept when identities leave",
                      "No lifecycle state disables or deletes its accounts: leavers keep them until someone "
                      "removes their access (see the leavers command)."))
    unused = [row["Account attribute"] for row in doc.schema
              if row["Account attribute"] in in_schema and not (row["Read by"] or row["Written by"]
                                                                  or row["Correlation"] or row["Flags"])]
    if read and unused and len(unused) < len(in_schema):
        found.append((INFO, doc.name, "Account attributes neither read nor written",
                      f"{len(unused)} of {len(in_schema)}: {', '.join(unused[:12])}"
                      f"{' ...' if len(unused) > 12 else ''}."))
    return sorted(found, key=lambda c: c[0] != WARNING)


# -- the maps -------------------------------------------------------------------------------------


@dataclass
class _Link:
    source: str
    target: str
    style: str
    number: int = 0
    when: str = ""


def _source_box(source: dict, index: _Index, layer: int, focus: bool = False,
                prefix: str = "s") -> diagram.Box:
    status = index.data.status
    accounts = (status.details.get(source.get("id", ""), {}) if status else {}).get(source_status.ACCOUNTS)
    role = index.role(source)
    mode = source_status.provisioning(source, index.desk(source))
    lines = [str(source.get("connectorName") or source.get("type") or source.get("connector") or ""),
             ROLES[role][1] if role in ("authoritative", "feeds", "other") else mode]
    width, height = SOURCE_BOX
    counted = isinstance(accounts, int) and not isinstance(accounts, bool)
    return diagram.Box(f"{prefix}:{key(source)}", str(source.get("name") or key(source)),
                       [line for line in lines if line], band=ROLES[role][0],
                       fill=FOCUS_FILL if focus else "FFFFFF", border="00897B" if focus else diagram.BORDER,
                       corner=f"{accounts:,}" if counted else "", w=width, h=height,
                       group=2 if role == "other" else 1, kind="source", technical=key(source), layer=layer)


def flow_map(doc: SourceDoc, index: _Index) -> tuple[diagram.Diagram, list[dict]]:
    """The data flow of a source: upstream sources -> the identity attributes written to it -> the source
    -> the identity attributes it feeds -> downstream sources."""
    data, source, name = index.data, doc.source, doc.name
    boxes: dict[str, diagram.Box] = {}
    links: list[_Link] = []
    flows: list[dict] = []

    def attribute_box(box_id: str, label: str, line: str, layer: int) -> diagram.Box:
        width, height = ATTRIBUTE_BOX
        return diagram.Box(box_id, label, [line], band=ATTRIBUTE_COLOUR, w=width, h=height, kind="attribute",
                           layer=layer)

    focus = _source_box(source, index, 2, focus=True)
    boxes[focus.id] = focus
    written: dict[str, list[str]] = defaultdict(list)            # identity attribute -> fields of the source
    for row in doc.outbound:
        for attribute in filter(None, row["Identity attributes"].split(", ")):
            written[attribute].append(f"{row['Account attribute']} ({row['Policy']})")
    for attribute in list(written)[:MAX_BOXES]:
        box = attribute_box(f"in:{attribute}", attribute,
                            "→ " + ", ".join(dict.fromkeys(written[attribute])), 1)
        boxes[box.id] = box
        links.append(_Link(box.id, focus.id, "out"))
        flows.append({"From": attribute, "To": name, "What": "written to " + ", ".join(written[attribute])})
        for profile, names in index.origins.get(attribute, []):
            for upstream in names:
                other = index.source(upstream)
                if other is None or other is source:
                    continue
                box_id = f"s:{key(other)}"
                if box_id not in boxes:
                    boxes[box_id] = _source_box(other, index, 0)
                links.append(_Link(box_id, f"in:{attribute}", "in"))
                flows.append({"From": upstream, "To": attribute, "What": f"read for the profile {profile}"})
    if len(written) > MAX_BOXES:
        more = attribute_box("in:+", f"{len(written) - MAX_BOXES} more", "see the table of the fields", 1)
        boxes[more.id] = more
        links.append(_Link(more.id, focus.id, "out"))
    fed: dict[str, list[str]] = defaultdict(list)
    for row in doc.inbound:
        fed[row["Identity attribute"]].append(f"{row['Account attributes']} ({row['Identity profile']})")
    keys = [row["Identity attribute"] for row in doc.correlation if row["Identity attribute"]]
    for attribute in list(dict.fromkeys([*fed, *keys]))[:MAX_BOXES]:
        line = ("← " + ", ".join(dict.fromkeys(fed[attribute]))) if attribute in fed else "correlation key"
        box = attribute_box(f"out:{attribute}", attribute, line, 3)
        boxes[box.id] = box
        if attribute in fed:
            links.append(_Link(focus.id, box.id, "in"))
            flows.append({"From": name, "To": attribute, "What": "read from " + ", ".join(fed[attribute])})
        if attribute in keys:
            links.append(_Link(focus.id, box.id, "correlation"))
            flows.append({"From": name, "To": attribute, "What": "correlation: accounts are matched on it"})
        for other in data.sources:
            if other is source:
                continue
            fields = [f"{item.get('name', '?')} ({usage})" for usage, item in index.fields(other)
                      if attribute in index.reads(item)[0]]
            if fields:
                box_id = f"d:{key(other)}"            # downstream: a box of its own, on the right
                if box_id not in boxes:
                    boxes[box_id] = _source_box(other, index, 4, prefix="d")
                links.append(_Link(box.id, box_id, "out"))
                flows.append({"From": attribute, "To": str(other.get("name", "")),
                              "What": "written to " + ", ".join(fields)})
    if len(set(fed) | set(keys)) > MAX_BOXES:
        more = attribute_box("out:+", f"{len(set(fed) | set(keys)) - MAX_BOXES} more", "see the table", 3)
        boxes[more.id] = more
        links.append(_Link(focus.id, more.id, "in"))
    legend = [("line", FLOW_COLOURS["in"], "Read from a source"), ("line", FLOW_COLOURS["out"],
                                                                   "Written to a source"),
              ("dashed", FLOW_COLOURS["correlation"], "Correlation"),
              ("box", ATTRIBUTE_COLOUR, "Identity attribute")]
    legend += [("box", colour, label) for colour, label in ROLES.values()]
    unique = list({(link.source, link.target, link.style): link for link in links}.values())
    drawn = diagram.arrange(list(boxes.values()), unique, colours=FLOW_COLOURS, dashed={"correlation"},
                            legend=legend)
    return drawn, list({tuple(f.values()): f for f in flows}.values())


def landscape(docs: list[SourceDoc], index: _Index) -> tuple[diagram.Diagram, list[dict]]:
    """Sources -> identity profiles -> sources: who creates and feeds the identities, and where ISC writes."""
    data = index.data
    boxes: dict[str, diagram.Box] = {}
    found: list[_Link] = []
    for profile in data.profiles:
        count = profile.get("identityCount")
        authoritative = index.name(profile.get("authoritativeSource") or "")
        width, height = PROFILE_BOX
        boxes[f"p:{profile.get('name', '')}"] = diagram.Box(
            f"p:{profile.get('name', '')}", str(profile.get("name", "")),
            [f"identity profile, from {authoritative}" if authoritative else "identity profile",
             f"{len(index.rows.get(profile.get('name', ''), []))} identity attributes"],
            band=PROFILE_COLOUR, corner=f"{count:,}" if isinstance(count, int) and not isinstance(count, bool)
            else "", w=width, h=height, kind="profile", technical=str(profile.get("name", "")), layer=1)
    states_names = {key(s): str(s.get("name") or key(s)) for s in data.sources if not s.get("authoritative")}
    for source in data.sources:
        name = str(source.get("name") or key(source))
        inbound, outbound = False, False
        for profile in data.profiles:
            profile_name = profile.get("name", "")
            read = sorted({r["identity_attribute"] for r in index.rows.get(profile_name, [])
                           if name in r["sources_read"]})
            if index.authoritative(profile, source) or read:
                inbound = True
                what = ("creates the identities" if index.authoritative(profile, source) else "")
                if read:
                    what += ("; " if what else "") + f"feeds {len(read)}: {', '.join(read[:8])}" + (
                        " ..." if len(read) > 8 else "")
                found.append(_Link(f"s:{key(source)}", f"p:{profile_name}", "authoritative"
                                   if index.authoritative(profile, source) else "feeds", when=what))
            mapped = {r["identity_attribute"] for r in index.rows.get(profile_name, [])}
            fields = [(usage, item.get("name", "?")) for usage, item in index.fields(source)
                      if set(index.reads(item)[0]) & mapped]
            actions = []
            for state in lifecycle.states_of(data.states, profile):
                verb = lifecycle.per_source(state, {**states_names, key(source): name}).get(name)
                if verb and (not source.get("authoritative") or _named(state, source)):
                    actions.append(f"{verb} ({state.get('technicalName', '')})")
            if (fields or actions) and not index.authoritative(profile, source):
                outbound = True
                parts = []
                if fields:
                    parts.append(f"writes {len({f for _, f in fields})} account attribute(s) "
                                 f"({_usage(u for u, _ in fields)})")
                if actions:
                    parts.append("lifecycle: " + ", ".join(actions))
                found.append(_Link(f"p:{profile_name}", f"s:{key(source)}",
                                   "provisions" if fields else "lifecycle",
                                   when="; ".join(parts)))
        layer = 2 if outbound or not inbound else 0
        boxes[f"s:{key(source)}"] = _source_box(source, index, layer)
    order = {box_id: (box.layer, box.label.lower()) for box_id, box in boxes.items()}
    found.sort(key=lambda link: (order[link.source], order[link.target]))
    flows = []
    for number, link in enumerate(found, start=1):
        link.number = number
        flows.append({"#": number, "From": boxes[link.source].label, "To": boxes[link.target].label,
                      "Flow": {"authoritative": "Creates identities", "feeds": "Feeds identity attributes",
                               "provisions": "Provisioned", "lifecycle": "Lifecycle"}[link.style],
                      "What": link.when})
    legend = [("box", colour, label) for colour, label in ROLES.values()]
    legend += [("box", PROFILE_COLOUR, "Identity profile"),
               ("line", FLOW_COLOURS["authoritative"], "Creates identities"),
               ("line", FLOW_COLOURS["feeds"], "Feeds identity attributes"),
               ("line", FLOW_COLOURS["provisions"], "Writes account attributes"),
               ("dashed", FLOW_COLOURS["lifecycle"], "Lifecycle actions only")]
    drawn = diagram.arrange(list(boxes.values()), found, colours=FLOW_COLOURS, dashed={"lifecycle"},
                            legend=legend)
    return drawn, flows


# -- analysis -------------------------------------------------------------------------------------


@dataclass
class Result:
    data: SourceDocData
    docs: list[SourceDoc]
    landscape: diagram.Diagram
    flows: list[dict]
    checks: list[dict]


def _dicts(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _object(value) -> dict | None:
    return value if isinstance(value, dict) else None


def _texts(value) -> list[str]:
    return [str(item) for item in value if isinstance(item, (str, int))] if isinstance(value, list) else []


#: References of a source to other objects: objects, or nothing.
REFERENCES = ("managerCorrelationMapping", "owner", "cluster", "beforeProvisioningRule",
              "accountCorrelationRule", "managerCorrelationRule", "managementWorkgroup",
              "accountCorrelationConfig")
OBJECT_LISTS = ("roles", "segments", "sources", "access_profiles", "sod_policies", "workflows", "rules",
                "password_policies", "entitlements")


def _source_shape(source: dict) -> dict:
    source = {**source, **{k: _object(source.get(k)) for k in REFERENCES if k in source}}
    source["features"] = _texts(source.get("features"))
    if source.get("provisioningPolicies") is not None:
        source["provisioningPolicies"] = [{**policy, "fields": _dicts(policy.get("fields"))}
                                          for policy in _dicts(source["provisioningPolicies"])]
    if source.get("schemas") is not None:
        source["schemas"] = [{**schema, "attributes": _dicts(schema.get("attributes"))}
                             for schema in _dicts(source["schemas"])]
    config = _object(source.get("correlationConfig"))
    if config is not None:
        config = {**config, "attributeAssignments": _dicts(config.get("attributeAssignments"))}
    source["correlationConfig"] = config
    return source


def _profile_shape(profile: dict) -> dict:
    config = _object(profile.get("identityAttributeConfig")) or {}
    mappings = [{**mapping, "transformDefinition": _object(mapping.get("transformDefinition"))}
                for mapping in _dicts(config.get("attributeTransforms"))
                if isinstance(mapping.get("identityAttributeName"), str) and mapping["identityAttributeName"]]
    return {**profile, "authoritativeSource": _object(profile.get("authoritativeSource")),
            "identityAttributeConfig": {**config, "attributeTransforms": mappings}}


def _state_shape(state: dict) -> dict:
    actions = [{**action, "sourceIds": _texts(action.get("sourceIds")),
                "excludeSourceIds": _texts(action.get("excludeSourceIds"))}
               for action in _dicts(state.get("accountActions"))]
    return {**state, "accountActions": actions, "accessProfileIds": _texts(state.get("accessProfileIds"))}


def _normalise(data: SourceDocData) -> SourceDocData:
    """A copy of the configuration with the shapes the API gives: lists of objects, objects where objects
    are expected, ids as text. An export edited by hand cannot stop the report."""
    objects = criteria.Objects(**{name: None if getattr(data.objects, name) is None
                                  else [dict(item) for item in _dicts(getattr(data.objects, name))]
                                  for name in OBJECT_LISTS})
    for role in objects.roles or []:
        role.update(accessProfiles=_dicts(role.get("accessProfiles")),
                    dimensions=_dicts(role.get("dimensions")), membership=_object(role.get("membership")))
    for profile in objects.access_profiles or []:
        profile.update(entitlements=_dicts(profile.get("entitlements")),
                       source=_object(profile.get("source")), segments=_texts(profile.get("segments")))
    states = {name: [_state_shape(state) for state in _dicts(found)]
              for name, found in (data.states.states or {}).items()}
    return replace(data, sources=[_source_shape(s) for s in _dicts(data.sources)],
                   profiles=[_profile_shape(p) for p in _dicts(data.profiles)],
                   transforms={str(k): v for k, v in (data.transforms or {}).items() if isinstance(v, dict)},
                   objects=objects, chosen=[str(c) for c in data.chosen],
                   states=lifecycle.Lifecycle(states, data.states.sources, data.states.access_profiles,
                                              data.states.notes))


def analyse(data: SourceDocData) -> Result:
    data = _normalise(data)
    index = _Index(data)
    chosen = [s for s in data.sources if key(s) in set(data.chosen)]
    chosen.sort(key=lambda s: str(s.get("name", "")).lower())
    docs = [document(source, index) for source in chosen]
    drawn, flows = landscape(docs, index)
    checks = [{"Severity": severity, "Source": doc.name, "Where": where, "Check": check, "Details": details}
              for doc in docs for severity, where, check, details in doc.checks]
    checks += [{"Severity": INFO, "Source": "", "Where": "", "Check": "Not fully read", "Details": note}
               for note in data.notes]
    checks.sort(key=lambda c: (c["Severity"] != WARNING, c["Source"].lower()))
    return Result(data, docs, drawn, flows, checks)


# -- tables ---------------------------------------------------------------------------------------


def _rows(result: Result, attribute: str) -> list[dict]:
    return [{"Source": doc.name, **row} for doc in result.docs for row in getattr(doc, attribute)]


def source_rows(result: Result) -> list[dict]:
    columns = ["Source", "Connector", "Connection", "Authoritative", "Provisioning", "Service desk", "Health",
               "Accounts", "Uncorrelated", "Account correlation", "Manager correlation",
               "Provisioning policies",
               "Attribute sync", "Aggregation schedule", "Last aggregation", "Owner", "Description", "Id"]
    rows = []
    for doc in result.docs:
        row = {column: doc.row.get(column, "") for column in columns}
        row["Role"] = ROLES[doc.role][1]
        row["Identity attributes fed"] = len(doc.inbound)
        row["Account attributes written"] = len({r["Account attribute"] for r in doc.outbound})
        row["Used by"] = len(doc.used_by)
        row["Warnings"] = sum(1 for c in doc.checks if c[0] == WARNING)
        if result.data.status is None:
            for column in ("Health", "Accounts", "Uncorrelated", "Attribute sync", "Aggregation schedule",
                           "Last aggregation"):
                row.pop(column, None)
        rows.append(row)
    return rows


def matrix_rows(result: Result) -> tuple[list[str], list[list[tuple[str, str]]]]:
    """The source map of the workbook: per source, per identity profile, ``(text, style)`` of the flows."""
    profiles = [p.get("name", "") for p in result.data.profiles]
    by_pair: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for link in result.flows:
        if link["Flow"] in ("Creates identities", "Feeds identity attributes"):
            by_pair[(link["From"], link["To"])].append((f"#{link['#']} → {link['What']}", "in"))
        else:
            by_pair[(link["To"], link["From"])].append((f"#{link['#']} ← {link['What']}", "out"))
    names = [box.label for box in result.landscape.order() if box.kind == "source"]
    matrix = []
    for name in names:
        cells = []
        for profile in profiles:
            items = by_pair.get((name, profile), [])
            styles = {style for _, style in items}
            cells.append(("\n".join(text for text, _ in items), "both" if len(styles) > 1 else
                          next(iter(styles), "")))
        matrix.append([(name, "")] + cells)
    return profiles, matrix


def write_matrix_sheet(book, sheet, result: Result) -> None:
    profiles, matrix = matrix_rows(result)

    def cell(**props):
        return book.add_format({"text_wrap": True, "valign": "top", "border": 1, "border_color": "#CFD8DC",
                                **props})

    grey = book.add_format({"italic": True, "font_color": "#607D8B", "text_wrap": True, "valign": "top"})
    header, name = cell(bold=True, font_color="#FFFFFF", bg_color="#263238"), cell(bold=True)
    fills = {"in": cell(bg_color="#E0F2F1", font_size=9), "out": cell(bg_color="#DDEBF7", font_size=9),
             "both": cell(bg_color="#E8DAF5", font_size=9), "": cell(font_size=9)}
    sheet.hide_gridlines(2)
    sheet.set_column(0, 0, 28)
    sheet.set_column(1, max(len(profiles), 1), 42)
    sheet.merge_range(0, 0, 0, max(len(profiles), 3),
                      "Each source in a line, each identity profile in a column. → the source creates the "
                      "identities or feeds their attributes (green); ← ISC writes to the source or acts on "
                      "its "
                      "accounts (blue); purple: both. The numbers are those of the source landscape.", grey)
    sheet.set_row(0, 32)
    sheet.write(2, 0, "Source \\ identity profile", header)
    for column, profile in enumerate(profiles, start=1):
        sheet.write(2, column, profile, header)
    for row, line in enumerate(matrix, start=3):
        sheet.write(row, 0, line[0][0], name)
        height = 1
        for column, (text, style) in enumerate(line[1:], start=1):
            sheet.write(row, column, text, fills[style])
            height = max(height, sum(1 + len(part) // 48 for part in text.split("\n")) if text else 1)
        sheet.set_row(row, min(15 * max(height, 1), 160))


READ_ME = [
    ("What is this?",
     "The documentation of the sources of the tenant, read from its configuration: what each "
                      "source is, how it is connected, which identity attributes it feeds, what ISC writes "
                      "to it, "
                      "how its accounts are correlated, what the lifecycle states do to them, the access "
                      "defined "
                      "on it and what depends on it. Nothing was changed in the tenant."),
    ("Source map", "Each source in a line and each identity profile in a column: the source creates the "
                   "identities of the profile or feeds their attributes (→), ISC writes to the source from "
                   "the "
                   "attributes of the profile or acts on its accounts in a lifecycle state (←). The PDF, "
                   "the Word "
                   "document and the HTML page draw it as the source landscape."),
    ("Data flow",
     "For each source, in the PDF, the Word document and the HTML page: the identity attributes ISC "
                  "writes to it and the sources they come from, on its left; the identity attributes it "
                  "feeds "
                  "and the sources they are written to, on its right (Flows sheet)."),
    ("Schema", "The account attributes of the source, with what reads them (identity attributes), what "
               "writes "
               "them (provisioning policies, attribute synchronization) and the correlation. 'Not in the "
               "schema': used, but the schema has no such attribute."),
    ("Data in", "The identity attributes computed from the source, profile by profile, in plain words."),
    ("Data out", "The fields of the provisioning policies of the source: the account attribute, its value in "
                 "plain words, the identity attributes it reads and where they come from."),
    ("Lifecycle",
     "What each lifecycle state does to the accounts of the source. An action on all sources counts "
                  "for the sources that are not authoritative."),
    ("Access", "The access profiles of the source, their entitlements and what grants them."),
    ("Used by", "Everything that depends on the source: identity profiles, transforms, provisioning "
                "policies of "
                "other sources, roles, access profiles, SoD policies, lifecycle states, workflows, "
                "connector rules, "
                "password policies, service desk integrations."),
    ("Checks", "Points worth a look: Warning = probably wrong, Info = good to know."),
]
WIDE = {"Value", "Coming from", "How", "Read by", "Written by", "Description", "Details", "What", "Logic",
        "Entitlements", "Granted by", "Where", "Account correlation", "Features", "Identity attributes",
        "Account attributes", "Also reads", "Object"}
SEVERITY_FILLS = {WARNING: "F8CBAD", INFO: "DDEBF7"}


def build_dashboard(result: Result, title: str = "") -> dashboard.Dashboard:
    docs = result.docs
    counts = {role: sum(1 for d in docs if d.role == role) for role in ROLES}
    warnings = sum(1 for c in result.checks if c["Severity"] == WARNING)
    kpis = [("Sources documented", str(len(docs)), dashboard.BLUE),
            ("Authoritative", str(counts["authoritative"]), dashboard.GREEN),
            ("Provisioned by ISC", str(counts["provisioned"] + counts["tickets"]), dashboard.BLUE),
            ("Identity attributes fed", str(sum(len(d.inbound) for d in docs)), dashboard.BLUE),
            ("Account attributes written", str(sum(len(d.outbound) for d in docs)), dashboard.BLUE),
            ("Access profiles", str(sum(len(d.access) for d in docs)), dashboard.BLUE),
            ("Warnings", str(warnings), dashboard.RED if warnings else dashboard.GREEN),
            ("Information", str(len(result.checks) - warnings), dashboard.GREY)]
    labels = [ROLES[r][1] for r in ROLES if counts[r]]
    charts = [dashboard.Chart("Sources by role", "doughnut", labels,
                              [("Sources", [counts[r] for r in ROLES if counts[r]], "")])] if labels else []
    names = [d.name for d in docs]
    if names:
        charts.append(dashboard.Chart("Data in and out, per source", "stacked", names, [
            ("Identity attributes fed", [len(d.inbound) for d in docs], "00897B"),
            ("Account attributes written", [len(d.outbound) for d in docs], dashboard.BLUE)]))
        charts.append(dashboard.Chart("What depends on each source", "bar", names,
                                      [("Objects", [len(d.used_by) for d in docs], "5E35B1")]))
    tables = [dashboard.Table("Sources", source_rows(result), wide=WIDE, red_positive={"Warnings"}),
              dashboard.Table("Schema", _rows(result, "schema"), wide=WIDE,
                              text_colours={"Flags": {"not in the schema": "red"}}),
              dashboard.Table("Data in", _rows(result, "inbound"), wide=WIDE),
              dashboard.Table("Data out", _rows(result, "outbound"), wide=WIDE),
              dashboard.Table("Correlation", _rows(result, "correlation"), wide=WIDE),
              dashboard.Table("Attribute sync", _rows(result, "sync"), wide=WIDE),
              dashboard.Table("Lifecycle", _rows(result, "lifecycle"), wide=WIDE,
                              fills={"Accounts": {"Enable": "E2EFDA", "Disable": "FFE0B2",
                                                  "Delete": "F8CBAD"}}),
              dashboard.Table("Access", _rows(result, "access"), wide=WIDE),
              dashboard.Table("Used by", _rows(result, "used_by"), wide=WIDE),
              dashboard.Table("Flows", [{"Map": "Source landscape", **f} for f in result.flows]
                              + [{"Map": f"Data flow of {d.name}", "#": "", **f, "Flow": ""} for d in docs
                                 for f in d.flows], wide=WIDE),
              dashboard.Table("Checks", result.checks, wide=WIDE, fills={"Severity": SEVERITY_FILLS}),
              dashboard.Table("Settings", settings_rows(result), wide=WIDE)]
    sections = [dashboard.Section("Source landscape", result.flows, ["#", "From", "To", "Flow", "What"],
                                  figure=_figure(result.landscape) if result.landscape.nodes else None,
                                  note="Who creates and feeds the identities, and where ISC writes.")]
    for doc in docs:
        sections.append(dashboard.Section(f"{doc.name}: identity card",
                                          [{"Setting": k, "Value": v} for k, v in essential_card(doc)],
                                          ["Setting", "Value"]))
        sections.append(dashboard.Section(f"{doc.name}: data flow", [], [], figure=_figure(doc.flow_map)))
        sections.append(dashboard.Section(f"{doc.name}: identity attributes it feeds", doc.inbound,
                                          ["Identity profile", "Identity attribute", "Account attributes",
                                           "How"]))
        sections.append(dashboard.Section(f"{doc.name}: what ISC writes to it", doc.outbound,
                                          ["Policy", "Account attribute", "Value", "Coming from"]))
        sections.append(dashboard.Section(f"{doc.name}: what depends on it", dependants(doc),
                                          ["Type", "Count", "Objects"]))
    sections.append(dashboard.Section("Points to check", result.checks,
                                      ["Severity", "Source", "Where", "Check", "Details"]))
    return dashboard.Dashboard(
        title or "Sources", dashboard.subtitle(result.data.origin), kpis, charts, tables, sections, READ_ME,
        colours={ROLES[r][1]: ROLES[r][0] for r in ROLES},
        wide_pdf={"Value", "How", "What", "Coming from", "Details", "Where", "Object"},
        alert=lambda row: row.get("Severity") == WARNING,
        sheets=[dashboard.Sheet("Source map", lambda book, sheet: write_matrix_sheet(book, sheet, result))])


def _figure(drawn: diagram.Diagram):
    def draw(width: float, height: float):
        return diagram.drawing(drawn, width, height)
    return draw


def settings_rows(result: Result) -> list[dict]:
    data = result.data
    objects = data.objects
    rows = [{"Setting": "Read from", "Value": data.origin},
            {"Setting": "Sources documented", "Value": ", ".join(d.name for d in result.docs)},
            {"Setting": "Sources in the tenant", "Value": str(len(data.sources))},
            {"Setting": "Identity profiles", "Value": str(len(data.profiles))}]
    for label, found in (("Roles", objects.roles), ("Access profiles", objects.access_profiles),
                         ("SoD policies", objects.sod_policies), ("Workflows", objects.workflows),
                         ("Connector rules", objects.rules), ("Password policies",
                                                              objects.password_policies)):
        rows.append({"Setting": f"{label} read", "Value": "not read" if found is None else str(len(found))})
    return rows + [{"Setting": "Note", "Value": note} for note in data.notes]


def write_xlsx(path: str, result: Result, title: str = "") -> str:
    return dashboard.write_xlsx(build_dashboard(result, title), path)


def write_pdf(path: str, result: Result, title: str = "", max_rows: int = 500) -> str:
    return dashboard.write_pdf(build_dashboard(result, title), path, max_rows)


# -- Word -----------------------------------------------------------------------------------------

DOCX_READING = [
    ("The source landscape", "the sources that create identities or feed their attributes on the left, the "
                             "identity profiles in the middle, the sources ISC writes to on the right; each "
                             "numbered arrow is a flow, explained in the table below the map."),
    ("The data flow of a source",
     "the identity attributes ISC writes to the source and the sources they come "
                                  "from, on its left; the identity attributes it feeds and the sources they "
                                  "are "
                                  "written to, on its right. Green: creates identities or feeds them; blue: "
                                  "provisioned by its connector; orange: by tickets or work items; grey: "
                                  "neither; "
                                  "dashed: correlation, or lifecycle actions only."),
]
ACTION_FILLS = {"Enable": "E2EFDA", "Disable": "FFE0B2", "Delete": "F8CBAD"}
#: What a source is for, in a sentence.
ROLE_SENTENCES = {"authoritative": "creates the identities of the tenant",
                  "feeds": "feeds attributes of identities created from another source",
                  "provisioned": "is a system ISC changes through its connector",
                  "tickets": "is a system ISC changes through tickets or work items for people",
                  "other": "is neither read for identities nor changed by ISC"}


def _plural(count: int, noun: str, plural: str = "") -> str:
    return f"{count} {noun if count == 1 else plural or noun + 's'}"


def _table(document, rows: list[dict], columns: list[str], widths: list[float], **options) -> None:
    if rows:
        document.table(columns, [[row.get(c, "") for c in columns] for row in rows], widths, **options)
    else:
        document.paragraph("None.", style="Note")


def essential_card(doc: SourceDoc) -> list[tuple[str, str]]:
    """The identity card of the Word document and the PDF: what the source is, how it is connected, who owns
    it and how it is doing. The rest of the card is in the Excel file (Sources sheet)."""
    card = dict(doc.card)
    accounts = card.get("Accounts", "")
    if accounts and card.get("Uncorrelated accounts") not in (None, "", "0"):
        accounts += f" ({card['Uncorrelated accounts']} uncorrelated)"
    connector = " · ".join(part for part in (card.get("Connector", ""), card.get("Connection", "")) if part)
    pairs = [("Role", ROLES[doc.role][1]), ("Connector", connector),
             ("How ISC changes its accounts", card.get("How ISC changes its accounts", "")),
             ("Owner", card.get("Owner", "")), ("Health", card.get("Health", "")), ("Accounts", accounts)]
    return [(label, value) for label, value in pairs if value]


def dependants(doc: SourceDoc) -> list[dict]:
    """What depends on the source, one line per type: how many, and their names."""
    names: dict[str, list[str]] = defaultdict(list)
    for row in doc.used_by:
        if row["Object"] not in names[row["Type"]]:
            names[row["Type"]].append(row["Object"])
    return [{"Type": kind, "Count": len(objects), "Objects": ", ".join(objects)} for kind,
            objects in names.items()]


def write_docx(path: str, result: Result, title: str = "") -> str:
    """The documentation as a Word document: the landscape, then a chapter per source, each fact once. The
    rest of the identity cards, the account schemas, the correlation as configured and the identifiers are in
    the Excel file."""
    from isc_reporter import word

    data = result.data
    document = word.Document(title or "Sources", dashboard.subtitle(data.origin))
    _docx_glance(document, result)
    document.contents()
    document.heading("About this document", 1)
    document.paragraph("The sources of the tenant, as configured when this document was generated: what each "
                       "source is for, the identity attributes it feeds, what ISC writes to it, how its "
                       "accounts "
                       "are linked to identities, what the lifecycle states do to them, the access defined "
                       "on it "
                       "and what depends on it. It was rebuilt from the configuration by isc-reporter; "
                       "nothing "
                       "was changed in the tenant. The full identity card of each source, its account "
                       "schema, "
                       "its correlation as configured and the identifiers are in the Excel file.")
    for term, text in DOCX_READING:
        document.bullet(word.Run(term + ": ", bold=True), text)
    document.heading("Source landscape", 1)
    counts = {role: sum(1 for d in result.docs if d.role == role) for role in ROLES}
    feeds = f" and {counts['feeds']} feed their attributes" if counts["feeds"] else ""
    tickets = f", {counts['tickets']} of them through tickets or work items" if counts["tickets"] else ""
    document.paragraph(word.Run("In short. ", bold=True),
                       f"{_plural(counts['authoritative'], 'source')} create the identities{feeds}; ISC "
                       f"writes to {_plural(counts['provisioned'] + counts['tickets'], 'source')}{tickets}.")
    if result.landscape.nodes:
        width, height = diagram.picture_size(result.landscape)
        document.picture(diagram.picture(result.landscape), "emf", width, height, "Source landscape")
    _table(document, result.flows, ["#", "From", "To", "Flow", "What"], [0.4, 1.8, 1.8, 1.6, 6])
    document.heading("The sources", 2)
    _table(document, source_rows(result), ["Source", "Role", "Connector", "Provisioning",
                                           "Identity attributes fed", "Account attributes written", "Used by",
                                           "Warnings"], [2, 2.2, 1.6, 1.4, 1, 1, 0.8, 0.8],
           alert={"Warnings"})
    for doc in result.docs:
        _docx_source(document, doc)
    shared = [c for c in result.checks if not c["Source"]]
    document.heading("Across the sources", 1)
    if shared:
        document.heading("Notes", 2)
        _table(document, shared, ["Severity", "Check", "Details"], [0.9, 2, 8],
               fills={"Severity": word.SEVERITY})
    document.heading("What was read", 2)
    document.properties([(row["Setting"], row["Value"]) for row in settings_rows(result)])
    return document.save(path)


def _docx_glance(document, result: Result) -> None:
    """The box on the first page: the figures, and how many warnings each source has."""
    docs = result.docs
    counts = {role: sum(1 for d in docs if d.role == role) for role in ROLES}
    figures = (f"{_plural(len(docs), 'source')} documented: {counts['authoritative']} create identities, "
               f"{counts['feeds']} feed their attributes, {counts['provisioned'] + counts['tickets']} are "
               f"changed by ISC ({counts['tickets']} through tickets or work items), {counts['other']} "
               "neither. "
               f"{_plural(sum(len(d.used_by) for d in docs), 'object')} in the configuration depend on them.")
    warnings = Counter(c["Source"] or "across the sources" for c in result.checks if c["Severity"] == WARNING)
    total = sum(warnings.values())
    where = ", ".join(f"{name}: {count}" for name, count in warnings.items())
    document.callout("At a glance: " + (f"{_plural(total, 'warning')} to review" if total
                                        else "nothing needs a review"),
                     [figures] + ([f"Warnings by chapter: {where}."] if total else []),
                     tone="warn" if total else "ok")


def _correlation_words(row: dict) -> str:
    match = "is the same as" if str(row.get("How", "")).upper() in ("EQ", "") else row.get("How", "")
    if row.get("Correlation") == "Manager":
        return (f"The manager is the identity whose {row['Identity attribute']} {match} the account's "
                f"{row['Account attribute']}.")
    return (f"An account belongs to the identity whose {row['Identity attribute']} {match} its "
            f"{row['Account attribute']}.")


def _docx_source(document, doc: SourceDoc) -> None:
    from isc_reporter import word

    document.heading(doc.name, 1)
    card = dict(doc.card)
    connector = card.get("Connector", "")
    written = len({r["Account attribute"] for r in doc.outbound})
    fed = len({r["Identity attribute"] for r in doc.inbound})
    exchanges = []
    if fed:
        exchanges.append(f"it feeds {_plural(fed, 'identity attribute')}")
    if written:
        exchanges.append(f"ISC writes {_plural(written, 'account attribute')} to it")
    sentence = " and ".join(exchanges)
    summary = (f"{doc.name}" + (f" ({connector})" if connector and connector != doc.name else "")
               + f" {ROLE_SENTENCES.get(doc.role, ROLES[doc.role][1].lower())}. "
               + (sentence[:1].upper() + sentence[1:] + ". " if exchanges else "")
               + f"{_plural(len(doc.used_by), 'object')} in the configuration depend on it.")
    document.paragraph(word.Run("In short. ", bold=True), summary)
    document.review([(check, where if where != doc.name else "")
                     for severity, where, check, _ in doc.checks if severity == WARNING],
                    sum(1 for c in doc.checks if c[0] != WARNING))
    health = card.get("Health", "").split(":")[0]
    document.properties(essential_card(doc), tones={"Health": {"Healthy": "ok",
                                                               "Error": "warn"}.get(health, "")})
    document.heading("Data flow", 2)
    width, height = diagram.picture_size(doc.flow_map)
    document.picture(diagram.picture(doc.flow_map), "emf", width, height,
                     f"Data flow of the source {doc.name}")
    if doc.inbound:
        document.heading("Identity attributes it feeds", 2)
        _table(document, doc.inbound, ["Identity profile", "Identity attribute", "How"], [1.5, 1.6, 7.8])
    if doc.outbound or doc.sync:
        document.heading("What ISC writes to it", 2)
        _table(document, doc.outbound, ["Policy", "Account attribute", "Value", "Coming from"], [0.9, 1.8, 5,
                                                                                                 3],
               mono={"Account attribute"})
        if doc.sync:
            _table(document, doc.sync, ["Identity attribute", "Account attribute", "Synchronized"],
                   [3, 3, 1.5],
                   caption="Attribute synchronization", fills={"Synchronized": word.YES_NO})
    document.heading("How its accounts are linked to identities", 2)
    if doc.correlation:
        for row in doc.correlation:
            document.bullet(_correlation_words(row))
    else:
        document.paragraph("No correlation: new accounts are not linked to their identity.", style="Note")
    acting = [row for row in doc.lifecycle if row.get("Accounts") or row.get("Access profiles granted")]
    if acting:
        document.heading("Lifecycle", 2)
        _table(document, acting, ["Identity profile", "Lifecycle state", "Accounts",
                                  "Access profiles granted"],
               [2, 2.6, 1.2, 4], fills={"Accounts": ACTION_FILLS})
    if doc.access:
        document.heading("Access", 2)
        _table(document, doc.access, ["Access profile", "Enabled", "Requestable", "Entitlements",
                                      "Granted by"],
               [2.2, 0.8, 1, 2.5, 3.5], fills={"Enabled": word.YES_NO})
    document.heading("What depends on it", 2)
    rows = dependants(doc)
    if rows:
        for row in rows:
            document.bullet(word.Run(f"{row['Type']} ({row['Count']}): ", bold=True), row["Objects"])
    else:
        document.paragraph("Nothing in the configuration read depends on it.", style="Note")
    document.heading("Points to check", 2)
    if doc.checks:
        document.table(["Severity", "Where", "Check", "Details"],
                       [list(c) for c in sorted(doc.checks, key=lambda c: c[0] != WARNING)],
                       [0.9, 2, 2.2, 6], fills={"Severity": word.SEVERITY})
    else:
        document.paragraph("Nothing to check.", style="Note")


# -- HTML -----------------------------------------------------------------------------------------

TEMPLATE = "templates/sources.html"
TABS = [("flows", "Data flow"), ("schema", "Schema"), ("inbound", "Data in"), ("outbound", "Data out"),
        ("correlation", "Correlation"), ("sync", "Attribute sync"), ("lifecycle", "Lifecycle"),
        ("access", "Access"), ("used_by", "Used by"), ("checks", "Checks")]


def page_data(result: Result, title: str = "") -> dict:
    sources = []
    for doc in result.docs:
        tables = {name: getattr(doc, name) for name, _ in TABS if name != "checks"}
        tables["checks"] = [{"Severity": s, "Where": w, "Check": c, "Details": d} for s, w, c,
                            d in doc.checks]
        sources.append({"id": key(doc.source), "name": doc.name, "role": doc.role,
                        "roleLabel": ROLES[doc.role][1], "colour": ROLES[doc.role][0],
                        "card": [["Role", ROLES[doc.role][1]], *map(list, doc.card)],
                        "map": diagram.svg_data(doc.flow_map), "tables": tables,
                        "warnings": sum(1 for c in doc.checks if c[0] == WARNING)})
    return {"title": title or "Sources", "subtitle": dashboard.subtitle(result.data.origin),
            "landscape": diagram.svg_data(result.landscape), "flows": result.flows,
            "summary": source_rows(result), "checks": result.checks, "tabs": [list(tab) for tab in TABS],
            "sources": sources,
            "roles": [{"role": role, "colour": colour, "label": label} for role,
                      (colour, label) in ROLES.items()]}


def render(data: dict) -> str:
    """The page with *data* embedded (see :func:`isc_reporter.html_page.render`)."""
    return html_page.render(TEMPLATE, data, data.get("title", ""))


def write_html(path: str, result: Result, title: str = "") -> str:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render(page_data(result, title)))
    return path

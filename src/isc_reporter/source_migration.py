"""Impact analysis for replacing a source (the HR source, or any other) by a new one: identity profiles,
their attribute mappings and transforms, the identity attributes computed from the old source, and every
other object that depends on it (see :mod:`isc_reporter.source_usage`): roles, dimensions and segments
by their criteria or the access they grant, access profiles, SoD policies, lifecycle states, account
and manager correlation, provisioning policies, workflows, connector rules and password policies.

It lists what depends on the old source with what to do for each object, matches each old account
attribute to one of the new source, shows every mapping before and after, and writes draft JSON for
the new identity profiles and transforms. The new source may not be chosen yet: the analysis then
lists the impacts without drafts. Nothing is changed in the tenant.
"""

from __future__ import annotations

import copy
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field

from isc_reporter import criteria, dashboard, source_usage
from isc_reporter.csvio import Column, read_rows, write_table
from isc_reporter.identity_profiles import INFO, WARNING, _Walk

TODO = "TODO_"
NEW_SOURCE_ID = "<new source id>"
NOT_CHOSEN = "the new source"          # its name in the actions, when it is not chosen yet
TO_CHOOSE = "to define once the new source is chosen"
# Profile fields that belong to the existing object and must not be copied into a new one.
PROFILE_RUNTIME_FIELDS = ("id", "created", "modified", "identityCount", "identityRefreshRequired",
                          "hasTimeBasedAttr", "identityExceptionReportReference")
# Read with the profile (a snapshot holds them), but created on their own: never in a profile draft.
PROFILE_READ_ONLY = ("lifecycleStates",)
TRANSFORM_RUNTIME_FIELDS = ("id", "internal", "created", "modified")

MAPPING_SCHEMA = {
    "old_attribute": Column(("old", "ancien_attribut", "source_attribute")),
    "new_attribute": Column(("new", "nouvel_attribut", "target_attribute")),
}


@dataclass
class Source:
    name: str
    id: str = ""
    schema: list[str] | None = None   # account attribute names, when known

    def matches(self, attrs: dict) -> bool:
        names = {str(attrs.get(k, "")).lower() for k in ("sourceName", "applicationName")}
        return self.name.lower() in names or bool(self.id and attrs.get("sourceId") == self.id)

    def has(self, attribute: str) -> bool | None:
        if self.schema is None:
            return None
        return attribute.lower() in {a.lower() for a in self.schema}


@dataclass
class Plan:
    old: Source
    new: Source
    in_place: bool
    suffix: str
    profiles: list[dict] = field(default_factory=list)        # impacted, with "action"
    transforms: dict[str, dict] = field(default_factory=dict)  # impacted name -> info
    attributes: dict[str, dict] = field(default_factory=dict)  # old attribute -> info
    mappings: list[dict] = field(default_factory=list)          # before/after per profile attribute
    checks: list[tuple] = field(default_factory=list)          # (severity, object, check, details)
    drafts: dict[str, dict] = field(default_factory=dict)       # relative path -> JSON
    impacted: dict[str, str] = field(default_factory=dict)      # identity attribute -> why it may change
    criteria: list[dict] = field(default_factory=list)          # rows of the Impacts sheet
    roles: list[dict] = field(default_factory=list)             # rows of the Roles sheet (ROLE_COLUMNS)
    role_criteria: list[dict] = field(default_factory=list)     # their single criteria (CRITERIA_COLUMNS)
    criteria_analysed: bool = False                             # some objects besides profiles were read
    criteria_notes: list[str] = field(default_factory=list)     # what could not be read
    chosen: bool = True                                         # False: the new source is not chosen yet
    analysed: dict[str, bool] = field(default_factory=dict)     # Impacts type -> its objects were read
    source: list[dict] = field(default_factory=list)            # rows of the Old source sheet


# -- walking definitions --------------------------------------------------------


def _nodes(node):
    """Every transform node in a definition (not following references)."""
    if isinstance(node, list):
        for item in node:
            yield from _nodes(item)
    elif isinstance(node, dict):
        if "type" in node:
            yield node
        for value in node.values():
            if isinstance(value, (dict, list)):
                yield from _nodes(value)


def old_attributes(node, source: Source) -> list[str]:
    found = []
    for n in _nodes(node):
        attrs = n.get("attributes") or {}
        if n.get("type") == "accountAttribute" and source.matches(attrs):
            name = attrs.get("attributeName", "")
            if name and name not in found:
                found.append(name)
    return found


def references(node) -> list[str]:
    return list(dict.fromkeys((n.get("attributes") or {}).get("id", "") for n in _nodes(node)
                              if n.get("type") == "reference"))


def rules(node) -> list[str]:
    return [(n.get("attributes") or {}).get("name", "?") for n in _nodes(node) if n.get("type") == "rule"]


def rewrite(node, plan: Plan, renames: dict[str, str]):
    """Copy of *node* reading the new source, with mapped attribute names and renamed references."""
    node = copy.deepcopy(node)
    for n in _nodes(node):
        attrs = n.get("attributes")
        if not isinstance(attrs, dict):
            continue
        if n.get("type") == "accountAttribute" and plan.old.matches(attrs):
            old = attrs.get("attributeName", "")
            new = plan.attributes.get(old, {}).get("new_attribute") or f"{TODO}{old}"
            attrs["attributeName"] = new
            if "sourceName" in attrs or "applicationName" not in attrs:
                attrs["sourceName"] = plan.new.name
            if "applicationName" in attrs:
                attrs["applicationName"] = plan.new.name
            attrs["sourceId"] = plan.new.id or NEW_SOURCE_ID
        elif n.get("type") == "reference" and attrs.get("id") in renames:
            attrs["id"] = renames[attrs["id"]]
    return node


# -- analysis -------------------------------------------------------------------


def read_attribute_map(path: str | None) -> dict[str, str]:
    """``old_attribute;new_attribute`` CSV as a case-insensitive dict."""
    if not path:
        return {}
    rows = read_rows(path, MAPPING_SCHEMA).rows
    return {row["old_attribute"].lower(): row.get("new_attribute", "")
            for row in rows if row.get("old_attribute")}


def analyse(profiles: list[dict], transforms: dict[str, dict], old: Source, new: Source | None = None,
            attribute_map: dict[str, str] | None = None, in_place: bool = False,
            suffix: str | None = None, objects: criteria.Objects | None = None) -> Plan:
    """*new*: None when the new source is not chosen yet; everything that depends on the old source is
    then listed, without drafts. *objects*: the other objects that may depend on the old source (roles,
    access profiles, SoD policies...), not checked if None."""
    attribute_map = {old_name.lower(): new_name for old_name, new_name in (attribute_map or {}).items()}
    chosen = new is not None
    new = new or Source(NOT_CHOSEN)
    plan = Plan(old, new, in_place, suffix if suffix is not None else f" - {new.name}", chosen=chosen)
    if objects is not None and not old.id:
        old.id = (source_usage.find_source(objects, old) or {}).get("id", "")
    if chosen and old.name.lower() == new.name.lower():
        plan.checks.append((WARNING, "", "Same source", "The old and new source are the same."))

    # Transforms: direct readers of the old source, then whatever calls them, level by level.
    for name, definition in transforms.items():
        attributes = old_attributes(definition, old)
        if attributes:
            plan.transforms[name] = {"impact": "reads the old source", "attributes": attributes,
                                     "calls": [], "used_by": []}
    changed = True
    while changed:
        changed = False
        for name, definition in transforms.items():
            calls = [r for r in references(definition) if r in plan.transforms and r != name]
            if calls and name not in plan.transforms:
                plan.transforms[name] = {"impact": "calls an impacted transform", "attributes": [],
                                         "calls": calls, "used_by": []}
                changed = True
    renames = {} if in_place else {name: f"{name}{plan.suffix}" for name in plan.transforms}

    # Profiles: authoritative on the old source (new profile needed) or reading it (edit mappings).
    for profile in profiles:
        authoritative = profile.get("authoritativeSource") or {}
        is_authoritative = old.matches({"sourceName": authoritative.get("name"),
                                        "sourceId": authoritative.get("id")})
        if is_authoritative and not old.id:
            old.id = authoritative.get("id", "")
        mappings = (profile.get("identityAttributeConfig") or {}).get("attributeTransforms") or []
        touched = []
        for mapping in mappings:
            definition = mapping.get("transformDefinition") or {}
            direct = old_attributes(definition, old)
            via = [r for r in references(definition) if r in plan.transforms]
            for r in via:
                plan.transforms[r]["used_by"].append(f"{profile.get('name', '')}: "
                                                     f"{mapping.get('identityAttributeName', '')}")
            for attribute in direct:
                _use(plan, attribute,
                     f"{profile.get('name', '')}: {mapping.get('identityAttributeName', '')}")
            if direct or via:
                touched.append(mapping.get("identityAttributeName", ""))
            for rule in rules(definition):
                plan.checks.append((WARNING, profile.get("name", ""), "Rule to review",
                                    f"'{mapping.get('identityAttributeName', '')}' uses the rule "
                                    f"'{rule}', which may read the old source in its code."))
        if not is_authoritative and not touched:
            continue
        action = ("Create a new identity profile for the new source" if is_authoritative
                  else "Edit the mappings that read the old source")
        plan.profiles.append({"profile": profile, "authoritative": is_authoritative,
                              "action": action, "touched": touched})
    for name, info in plan.transforms.items():
        for attribute in info["attributes"]:
            _use(plan, attribute, f"transform: {name}")
    if objects is not None:
        for attribute, where in criteria.old_source_attributes(objects, old):
            _use(plan, attribute, where)
        for read in source_usage.policy_reads(objects, old, new, plan.transforms):
            where = f"provisioning policy: {read['source']}, {read['where']}"
            if read["kind"] == "attribute":
                _use(plan, read["name"], where)
            elif where not in plan.transforms[read["name"]]["used_by"]:
                plan.transforms[read["name"]]["used_by"].append(where)

    # Old -> new attribute names.
    for attribute, info in plan.attributes.items():
        given = attribute_map.get(attribute.lower())
        if given is not None and given:
            info["new_attribute"], info["status"] = given, "from the mapping file"
            if new.has(given) is False:
                info["status"] = "from the mapping file, NOT in the new schema"
        elif not chosen:
            info["new_attribute"], info["status"] = "", TO_CHOOSE
        elif new.has(attribute):
            info["new_attribute"] = _schema_name(new, attribute)
            info["status"] = "same name in the new schema"
        elif new.schema is None and given is None:
            info["new_attribute"], info["status"] = attribute, "same name assumed (new schema unknown)"
        else:
            info["new_attribute"], info["status"] = "", "TO DEFINE"
        if old.has(attribute) is False:
            info["status"] += "; not in the old schema"

    # Before / after for every mapping of the impacted profiles, and the drafts.
    transform_defs = {**transforms, **{renames.get(n, n): rewrite(transforms[n], plan, renames)
                                       for n in plan.transforms}}
    for item in plan.profiles:
        profile = item["profile"]
        draft = copy.deepcopy(profile)
        for mapping in (draft.get("identityAttributeConfig") or {}).get("attributeTransforms") or []:
            definition = mapping.get("transformDefinition") or {}
            before = _Walk(transforms).text(definition) if definition else ""
            if mapping.get("identityAttributeName", "") in item["touched"]:
                mapping["transformDefinition"] = rewrite(definition, plan, renames)
            after = _Walk(transform_defs).text(mapping.get("transformDefinition") or {}) if definition else ""
            plan.mappings.append({
                "profile": profile.get("name", ""),
                "identity_attribute": mapping.get("identityAttributeName", ""),
                "before": before, "after": after,
                "change": "to complete" if TODO in after else "changed" if after != before else "unchanged"})
        for key in PROFILE_READ_ONLY:
            draft.pop(key, None)
        if not chosen:
            continue
        if item["authoritative"]:
            for key in PROFILE_RUNTIME_FIELDS:
                draft.pop(key, None)
            draft["name"] = f"{profile.get('name', '')}{plan.suffix or ' - new'}"
            draft["authoritativeSource"] = {"type": "SOURCE", "id": new.id or NEW_SOURCE_ID, "name": new.name}
            plan.drafts[f"identity-profiles/{_file(draft['name'])}.json"] = draft
        else:
            plan.drafts[f"identity-profiles/{_file(profile.get('name', ''))} (updated).json"] = draft
    for name in plan.transforms if chosen else []:
        draft = rewrite(transforms[name], plan, renames)
        draft["name"] = renames.get(name, name)
        if not in_place:
            for key in TRANSFORM_RUNTIME_FIELDS:
                draft.pop(key, None)
        plan.drafts[f"transforms/{_file(draft['name'])}.json"] = draft

    # Every other object that uses the old source, or an identity attribute computed from it.
    touched: dict[str, list[str]] = {}
    for item in plan.profiles:
        for attribute in item["touched"]:
            touched.setdefault(attribute, []).append(item["profile"].get("name", ""))
    plan.impacted = criteria.impacted_attributes(profiles, transforms, touched)
    if objects is not None:
        created = {item["profile"].get("name") for item in plan.profiles if item["authoritative"]}
        rows = criteria.findings(objects, plan.impacted, old, new, plan.attributes)
        rows += source_usage.findings(objects, profiles, transforms, old, new, plan.attributes, plan.impacted,
                                      set(plan.transforms), created)
        rows.sort(key=lambda r: (r["Severity"] != WARNING, source_usage.TYPE_ORDER.index(r["Type"]),
                                 r["Object"].lower()))
        plan.criteria = rows
        plan.roles = role_rows(rows, objects, old, new, plan.attributes, plan.impacted)
        plan.role_criteria = role_criteria_rows(plan.roles, source_names(objects, old, new), old.id)
        plan.criteria_notes = list(objects.notes)
        plan.analysed = source_usage.analysed(objects, profiles)
        plan.criteria_analysed = any(plan.analysed.values())
        if objects.sources is not None:
            plan.source = source_usage.source_rows(objects, old, new, len(plan.attributes))

    _checks(plan, profiles, objects)
    unknown = {}
    for item in plan.profiles:
        config = item["profile"].get("identityAttributeConfig") or {}
        for mapping in config.get("attributeTransforms") or []:
            for name in references(mapping.get("transformDefinition") or {}):
                if name not in transforms:
                    unknown.setdefault(name, []).append(mapping.get("identityAttributeName", ""))
    for name, attributes in unknown.items():
        plan.checks.append((WARNING, name, "Transform not analysed",
                            f"Used by {', '.join(attributes)} but its definition is not available, so it "
                            "may read the old source. Add the transform exports to --from, or run "
                            "against the tenant."))
    return plan


def _use(plan: Plan, attribute: str, where: str) -> None:
    info = plan.attributes.setdefault(attribute, {"used_by": [], "new_attribute": "", "status": ""})
    if where not in info["used_by"]:
        info["used_by"].append(where)


def _schema_name(source: Source, attribute: str) -> str:
    return next(a for a in source.schema or [] if a.lower() == attribute.lower())


def _file(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip() or "unnamed"


def _checks(plan: Plan, profiles: list[dict], objects: criteria.Objects | None) -> None:
    if not plan.profiles and not plan.transforms and not plan.criteria:
        plan.checks.append((WARNING, "", "Nothing found",
                            f"No identity profile, transform or other object analysed uses "
                            f"'{plan.old.name}'. Check the name."))
    sources = objects.sources if objects is not None else None
    if sources is not None and not source_usage.find_source(objects, plan.old):
        plan.checks.append((WARNING, plan.old.name, "Old source not found",
                            f"None of the {len(sources)} source(s) read is named '{plan.old.name}'. "
                            "Check the name."))
    if not plan.chosen:
        plan.checks.append((INFO, "", "New source not chosen",
                            f"The actions say '{NOT_CHOSEN}' and no draft is written. Once it is chosen, "
                            "run again with --new-source (and --attribute-map) to check the attribute names "
                            "against its schema and get the drafts."))
    for attribute, info in plan.attributes.items() if plan.chosen else []:
        if info["status"].startswith("TO DEFINE") or "NOT in the new schema" in info["status"]:
            plan.checks.append((WARNING, attribute, "New attribute to define",
                                f"'{attribute}' ({info['status']}) is used by {len(info['used_by'])} "
                                "mapping(s)/transform(s). Add it to the attribute mapping file."))
    if plan.chosen and plan.new.schema is None:
        plan.checks.append((INFO, plan.new.name, "New schema unknown",
                            "Attribute names of the new source could not be checked "
                            "(source not found in the tenant, or offline run)."))
    if plan.chosen and not plan.new.id:
        plan.checks.append((INFO, plan.new.name, "New source id unknown",
                            f"Drafts contain '{NEW_SOURCE_ID}': replace it once the source exists."))
    priorities = ", ".join(str(p) for p in sorted({p.get("priority") for p in profiles} - {None}))
    for item in plan.profiles:
        if item["authoritative"]:
            name = item["profile"].get("name", "")
            plan.checks.append((INFO, name, "Priority to choose",
                                f"The new profile copies priority {item['profile'].get('priority')}, "
                                f"already used. Priorities in use: "
                                f"{priorities}."))
    unused = [name for name, info in plan.transforms.items() if not info["used_by"]
              and not any(name in other["calls"] for other in plan.transforms.values())]
    for name in unused:
        plan.checks.append((INFO, name, "Transform not used by a profile",
                            "Reads the old source but no identity profile or provisioning policy uses it "
                            "here; it may be used elsewhere (other transforms not exported)."))
    plan.checks += [(INFO, "", "Not fully analysed", note) for note in plan.criteria_notes]
    if plan.criteria_analysed:
        outside = ("applications (source apps), certification campaigns and their filters, access request "
                   "settings, service desk integrations, saved searches and reports, the code of cloud rules "
                   "(it cannot be read through the API), and an identity refresh after the switch")
    else:
        outside = ("the other objects that depend on the source (roles, access profiles, role and segment "
                   "criteria, SoD policies, lifecycle states, correlation, provisioning policies, workflows, "
                   "rules: run against the tenant or a snapshot to list them), applications, certification "
                   "campaigns, and an identity refresh after the switch")
    plan.checks.append((INFO, "", "Outside this analysis", f"Also plan: {outside}."))


# -- output ---------------------------------------------------------------------


def steps(plan: Plan) -> list[str]:
    """The migration checklist."""
    found = []
    if not plan.chosen:
        found.append("Choose the new source, then run again with --new-source: its account attributes are "
                     "checked and the draft JSON is written.")
    found += [
        "Review the 'Overview' and 'Impacts' sheets: everything that depends on the old source, with what to "
        "do for each object.",
        "Complete attribute-mapping.csv (old_attribute;new_attribute) and run again with --attribute-map "
        "until no attribute is left to define.",
    ]
    if plan.chosen:
        found.append("Review the drafts in transforms/ and identity-profiles/ (search for TODO_ and "
                     f"{NEW_SOURCE_ID}).")
    found += [
        "Configure the new source like the old one where it applies (see 'Old source'): account and manager "
        "correlation, provisioning policies, rules, password policies, delete threshold.",
        "Recreate the access profiles of the old source on the new one, grant them instead of the old ones "
        "in roles and lifecycle states, and replace the entitlements of the old source in roles and SoD "
        "policies.",
        "Create the transforms (copies), then the new identity profile(s), in a sandbox tenant; recreate the "
        "lifecycle states of the new profile and set its priority.",
        "Rewrite the role criteria and the provisioning policy fields that read the old source; check those "
        "that use impacted identity attributes (role membership is recomputed at the next identity refresh). "
        "The Roles sheet (and roles.csv) gives the criteria of each role in JSON, and new criteria to "
        "review and complete; Role criteria (and role-criteria.csv) lists each single criterion.",
        "Point the workflows and connector rules that name the old source to the new one.",
        "Correlate the accounts of the new source to the existing identities, then run an identity refresh.",
        "Compare identity attribute values before and after on a sample of identities.",
    ]
    return found


READ_ME = [
    ("Purpose", "Everything that has to change when the old source is replaced by a new one: identity "
                "profiles, attribute mappings and transforms, and every other object that depends on the old "
                "source. Nothing was changed in the tenant."),
    ("Dashboard", "Key figures and charts."),
    ("Next steps", "The migration checklist."),
    ("Overview", "For each type of object: how many depend on the old source, how many with a warning, and "
                 "what to do. 'not analysed': objects of this type were not read (see Checks)."),
    ("Impacts", "One line per part of an object that depends on the old source: roles and dimensions (their "
                "criteria, or the access of the old source they grant), access profiles of the old source, "
                "SoD policies on its entitlements, lifecycle states, account and manager correlation, "
                "provisioning policies of other sources, segments, workflows and connector rules that name "
                "it, password "
                "policies. 'Where' is the part concerned, 'Definition' the whole of it. Warning: an enabled "
                "object that stops working or changes who gets access; Info: to check."),
    ("Roles", "One line per role or dimension to review: what ties it to the old source (an identity "
              "attribute computed from it, its account attributes or entitlements in the criteria, its "
              "access profiles), the criteria concerned, the impact, what to do, and the whole of its "
              "criteria in plain words and as written. Role membership is recomputed at each identity "
              "refresh: if an identity attribute gets new values (codes, case, format), identities gain or "
              "lose roles and their access; a criterion on an account attribute or entitlement of the old "
              "source stops matching once its accounts are gone. 'Criteria to update': yes (they read the "
              "old source), check (they use identity attributes computed from it: to change only if the new "
              "source gives other values), no (the role is listed for its access). 'Role ID', 'Dimension ID' "
              "and 'Criteria (JSON)' are what PATCH /roles/{id} (and /roles/{id}/dimensions/{id}) needs; "
              "'New criteria (JSON)' proposes criteria met through the old source or the new one, so that "
              "members keep the role during the migration, and 'New criteria note' says what is left to "
              "complete. The JSON is the form the API takes: operation (AND, OR, EQUALS, NOT_EQUALS, "
              "CONTAINS, STARTS_WITH, ENDS_WITH...), key (type IDENTITY, ACCOUNT or ENTITLEMENT, property "
              "attribute.<name>, sourceId for an account attribute or an entitlement), stringValue, "
              "children; three levels at most: an operation, the operations under it, then single "
              "criteria. Criteria longer than a cell holds (32,000 characters) are in "
              "role-criteria/<Role ID>.json (.new.json for the new ones), the cell giving that file. "
              "Also in roles.csv, one line per role (the lines of a cell joined by ' | '): Excel opens it "
              "as it is."),
    ("Role criteria", "One line per single criterion of the roles and dimensions of the Roles sheet: its "
                      "source, attribute, operation and value, whether it is on the old source, and where it "
                      "is ('Within': the operations above it from the top; OR › AND 2 is in the second "
                      "group, an AND, of an OR). The current criteria, and the new ones when they differ "
                      "('Version'), to filter them by source, attribute or value. Also in "
                      "role-criteria.csv. For reading: the new criteria are edited in the Roles sheet or "
                      "roles.csv."),
    ("Profiles", "Impacted identity profiles and what to do with each."),
    ("Identity attributes", "The identity attributes computed from the old source, directly or from another "
                            "impacted attribute, and the objects that use them: their values may change."),
    ("Attribute mapping", "Each old account attribute used, its counterpart in the new source and how it was "
                          "found. Result: OK (confirmed), Assumed (same name, new schema unknown) or To "
                          "define. Fill attribute-mapping.csv and run again with --attribute-map."),
    ("Mappings", "Every identity attribute of the impacted profiles, today and after the migration. "
                 "'to complete' means an attribute is still TODO."),
    ("Transforms", "Transforms reading the old source, and transforms calling them (they must follow, "
                   "since they would still call the old version)."),
    ("Old source", "The configuration of the old source to recreate on the new one: connector, owner, "
                   "correlation, rules, provisioning policies, access profiles, entitlements, password "
                   "policies. Its connection settings are not shown."),
    ("Checks", "Points to review, Warning first."),
    ("Drafts", "identity-profiles/ and transforms/ next to this workbook: JSON ready to review and create, "
               "written once the new source is chosen. Nothing has been changed in the tenant."),
]
RESULT_FILLS = {"OK": "E2F0D9", "Assumed": "FFF2CC", "To define": "F8CBAD"}
CHANGE_FILLS = {"unchanged": "EDEDED", "changed": "E2F0D9", "to complete": "F8CBAD"}
WIDE = {"Used by", "Today", "After the migration", "Details", "Step", "Action", "Attributes to change",
        "Old attributes read", "Calls", "Where", "Uses", "Impact", "Definition", "What to do", "Objects",
        "Why its value may change", "Old source", "On the new source"}
SEVERITY_FILLS = {WARNING: "F8CBAD", INFO: "DDEBF7"}
OVERVIEW_COLUMNS = ["Object type", "To change", "Warnings", "What to do"]


def _result(status: str) -> str:
    if status.upper().startswith("TO DEFINE") or "NOT in the new schema" in status:
        return "To define"
    return "Assumed" if "assumed" in status else "OK"


ROLE_COLUMNS = ["Severity", "Role", "Type", "Enabled", "Criteria to update",
                "Depends on the old source through",
                "Where", "Impact", "Action", "Criteria", "Definition", "Role ID", "Dimension ID",
                "Criteria (JSON)",
                "New criteria note", "New criteria (JSON)"]
#: What "Criteria to update" says: the criteria read the old source, they use identity attributes computed
#: from it, or the role is listed for something else (its access profiles or entitlements).
UPDATE, CHECK, KEEP = "yes", "check", "no"
UPDATE_FILLS = {UPDATE: "F8CBAD", CHECK: "FFE699"}


def role_rows(rows: list[dict], objects, old: Source, new: Source, attributes: dict[str, dict] | None = None,
              impacted: dict[str, str] | None = None) -> list[dict]:
    """One row per role or dimension of the Impacts rows (see :data:`ROLE_COLUMNS`): what ties it to the old
    source, its impacts and actions together, its whole criteria in plain words, as written and in JSON
    (the form ``PATCH /roles/{id}`` takes), whether they have to change, and new criteria to review: met
    through the old source or the new one, so that the role is kept during the migration."""
    names = source_names(objects, old, new)
    holders: dict[tuple[str, str], tuple[dict, str, str]] = {}
    for role in objects.roles or []:
        holders[(criteria.ROLE, role.get("name", ""))] = (role, role.get("id", ""), "")
        for dimension in role.get("dimensions") or []:
            holders[(criteria.DIMENSION, f"{role.get('name', '')} / {dimension.get('name', '')}")] = (
                dimension, role.get("id", ""), dimension.get("id", ""))
    grouped: dict[tuple[str, str], dict] = {}
    for row in rows:
        if row["Type"] not in (criteria.ROLE, criteria.DIMENSION):
            continue
        key = (row["Type"], row["Object"])
        entry = grouped.setdefault(key, {"Severity": INFO, "Role": row["Object"], "Type": row["Type"],
                                         "Enabled": row["Enabled"], "uses": [], "where": [], "impacts": [],
                                         "actions": []})
        if row["Severity"] == WARNING:
            entry["Severity"] = WARNING
        for part, column in (("uses", "Uses"), ("where", "Where"), ("impacts", "Impact"),
                             ("actions", "Action")):
            if row[column] and row[column] not in entry[part]:
                entry[part].append(row[column])
    out = []
    for key, entry in grouped.items():
        holder, role_id, dimension_id = holders.get(key, ({}, "", ""))
        node = (holder.get("membership") or {}).get("criteria")
        update, note, proposal = _new_criteria(node, old, new, attributes or {}, impacted or {})
        out.append({"Severity": entry["Severity"], "Role": entry["Role"], "Type": entry["Type"],
                    "Enabled": entry["Enabled"], "Criteria to update": update,
                    "Depends on the old source through": "\n".join(entry["uses"]),
                    "Where": "\n".join(entry["where"]), "Impact": "\n".join(entry["impacts"]),
                    "Action": "\n".join(entry["actions"]),
                    "Criteria": (criteria.criteria_words(node, names, limit=None) if node
                                 else _no_criteria(holder, key[0])),
                    "Definition": criteria.criteria_text(node, names) if node else "",
                    "Role ID": role_id, "Dimension ID": dimension_id,
                    "Criteria (JSON)": _json(criteria.api_form(node)) if node else "",
                    "New criteria note": note, "New criteria (JSON)": _json(proposal) if proposal else ""})
    return sorted(out, key=lambda r: (r["Severity"] != WARNING, r["Type"] != criteria.ROLE,
                                      r["Role"].lower()))


def source_names(objects, old: Source, new: Source) -> dict[str, str]:
    """Source id -> name, for the criteria: those read, the old source and the new one."""
    names = {s.get("id", ""): s.get("name", "") for s in objects.sources or [] if s.get("id")}
    for source in (old, new):
        if source.id:
            names.setdefault(source.id, source.name)
    if not new.id:
        names[NEW_SOURCE_ID] = new.name                   # in the new criteria, until the source exists
    return names


CRITERIA_COLUMNS = ["Role", "Type", "Criteria to update", "Version", "Within", "Criteria type", "Source",
                    "Attribute", "Operation", "Value", "On the old source", "Role ID", "Dimension ID"]
KEY_WORDS = {"IDENTITY": "Identity attribute", "ACCOUNT": "Account attribute", "ENTITLEMENT": "Entitlement"}


def role_criteria_rows(roles: list[dict], names: dict[str, str], old_id: str) -> list[dict]:
    """One row per single criterion (see :data:`CRITERIA_COLUMNS`) of the current criteria of the Roles rows,
    and of their new criteria when these differ: to filter them by attribute, source or value."""
    out = []
    for role in roles:
        versions = [("current", role["Criteria (JSON)"])]
        if role["New criteria (JSON)"] != role["Criteria (JSON)"]:
            versions.append(("new", role["New criteria (JSON)"]))
        for version, text in versions:
            if not text:
                continue
            for within, leaf in _placed(json.loads(text)):
                key = leaf["key"]
                kind = str(key.get("type", "")).upper()
                source = key.get("sourceId") or ""
                out.append({"Role": role["Role"], "Type": role["Type"],
                            "Criteria to update": role["Criteria to update"], "Version": version,
                            "Within": within, "Criteria type": KEY_WORDS.get(kind, kind.title()),
                            "Source": names.get(source, source), "Attribute": criteria.key_attribute(key),
                            "Operation": str(leaf.get("operation", "")),
                            "Value": str(leaf.get("stringValue", "")),
                            "On the old source": "yes" if criteria.reads_source(leaf, old_id) else "no",
                            "Role ID": role["Role ID"], "Dimension ID": role["Dimension ID"]})
    return out


def _placed(node, within: tuple[str, ...] = (), position: int = 0):
    """``(where, single criterion)``: where is the operations above it from the top, a group with its
    position (``OR › AND 2``: in the second group, an AND, of an OR); empty for a single criterion."""
    children = node.get("children") if isinstance(node, dict) else None
    if isinstance(children, list) and children:
        operation = str(node.get("operation") or "").upper()
        label = f"{operation} {position}" if within else operation
        for index, child in enumerate(children, start=1):
            yield from _placed(child, (*within, label), index)
    elif isinstance(node, dict) and isinstance(node.get("key"), dict):
        yield " › ".join(within), node


def role_tables(plan: Plan) -> list[dashboard.Table]:
    """The Roles and Role criteria sheets."""
    return [
        dashboard.Table("Roles", role_cells(plan.roles)[0],
                        wide=WIDE | {"Depends on the old source through", "Criteria", "New criteria note"},
                        code={"Criteria (JSON)", "New criteria (JSON)"},
                        fills={"Severity": SEVERITY_FILLS, "Criteria to update": UPDATE_FILLS}),
        dashboard.Table("Role criteria", plan.role_criteria,
                        fills={"Criteria to update": UPDATE_FILLS, "On the old source": {"yes": "F8CBAD"},
                               "Version": {"new": "E2EFDA"}}),
    ]


def _json(node) -> str:
    return json.dumps(node, ensure_ascii=False)


def _no_criteria(holder: dict, kind: str) -> str:
    membership = holder.get("membership") or {}
    if str(membership.get("type", "")).upper() == "IDENTITY_LIST":
        count = len(membership.get("identities") or [])
        return f"No criteria: a list of {count} identit{'y' if count == 1 else 'ies'}."
    subject = "role" if kind == criteria.ROLE else "dimension"
    return f"No membership criteria: the {subject} is requested or assigned by hand."


def _new_criteria(node, old: Source, new: Source, attributes: dict[str, dict],
                  impacted: dict[str, str]) -> tuple[str, str, dict | None]:
    """``(Criteria to update, New criteria note, new criteria)`` of a role or dimension. Criteria that read
    the old source get an alternative on the new one (:func:`criteria.with_new_source`); those on impacted
    identity attributes are copied, to add the values the new source gives if they differ."""
    if not node:
        return KEEP, "", None
    current = criteria.api_form(node)
    found = list(criteria.leaves(current))
    on_old = [leaf for leaf in found if criteria.reads_source(leaf, old.id)]
    if not on_old:
        uses_impacted = any(str((leaf.get("key") or {}).get("type", "")).upper() == "IDENTITY"
                            and criteria._lookup(impacted, criteria.key_attribute(leaf["key"])) is not None
                            for leaf in found)
        if not uses_impacted:
            return KEEP, "Copy of the current criteria: they do not depend on the old source.", current
        return CHECK, (f"Copy of the current criteria: add the values {new.name} gives, if they differ from "
                       "those of today."), current
    lowered = {name.lower(): info for name, info in attributes.items()}

    def counterpart(kind: str, attribute: str) -> str | None:
        if kind != "ACCOUNT":
            return None                                    # an entitlement: same attribute, values to check
        info = attributes.get(attribute) or lowered.get(attribute.lower()) or {}
        return info.get("new_attribute") or None

    proposal = criteria.with_new_source(current, old.id, new.id or NEW_SOURCE_ID, counterpart)
    if criteria.levels(proposal) > criteria.MAX_LEVELS:
        return UPDATE, (f"Copy of the current criteria, to rewrite by hand: an alternative on {new.name} "
                        f"would go beyond the {criteria.MAX_LEVELS} levels of criteria ISC accepts."), current
    todo = []
    missing = sorted({criteria.key_attribute(leaf["key"]) for leaf in on_old
                      if str(leaf["key"].get("type", "")).upper() == "ACCOUNT"
                      and not counterpart("ACCOUNT", criteria.key_attribute(leaf["key"]))})
    if missing:
        listed = ", ".join(f"'{name}'" for name in missing)
        todo.append(f"{listed} without counterpart on {new.name} yet (see attribute-mapping.csv): "
                    "the old name is kept")
    if any(str(leaf["key"].get("type", "")).upper() == "ENTITLEMENT" for leaf in on_old):
        todo.append(f"the entitlements are those of {old.name}: put those of {new.name}")
    if not new.id:
        todo.append(f"replace {NEW_SOURCE_ID} with the id of {new.name} once it exists")
    met = f"met through {old.name} or {new.name}"
    if todo:
        return UPDATE, f"Proposed ({met}), to complete: {'; '.join(todo)}.", proposal
    return UPDATE, f"Proposed: {met}.", proposal


#: The most characters written in a cell of Excel (32,767 at most) or of the CSV files.
CELL_LIMIT = 32000
#: The folder, next to the workbook, of the criteria too long for a cell.
CRITERIA_FOLDER = "role-criteria"


def role_cells(rows: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """The Roles rows as the cells of Excel and of the CSV files hold them, and the files of what does not
    fit: criteria in JSON longer than :data:`CELL_LIMIT` go to ``role-criteria/<role id>.json`` (``.new.json``
    for the new ones), the cell giving that file (``file: role-criteria/....json``); another text that long is
    cut, with how long it was."""
    out, files, used = [], {}, set()
    for row in rows:
        cells = dict(row)
        stem = _file_stem(row, used)
        for column, suffix in (("Criteria (JSON)", ".json"), ("New criteria (JSON)", ".new.json")):
            if len(row[column]) > CELL_LIMIT:
                name = f"{CRITERIA_FOLDER}/{stem}{suffix}"
                files[name] = json.dumps(json.loads(row[column]), ensure_ascii=False, indent=2)
                cells[column] = f"file: {name}"
        for column, value in cells.items():
            if isinstance(value, str) and len(value) > CELL_LIMIT:
                cut = f" ... [cut: {len(value)} characters, too long for a cell]"
                cells[column] = value[:CELL_LIMIT - len(cut)] + cut
        out.append(cells)
    return out, files


def _file_stem(row: dict, used: set[str]) -> str:
    """The name of the criteria files of a role or dimension: its ids, or its name, unique."""
    base = "-".join(part for part in (row["Role ID"], row["Dimension ID"]) if part) or row["Role"]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_.") or "role"
    candidate, number = stem, 2
    while candidate.lower() in used:
        candidate, number = f"{stem}-{number}", number + 1
    used.add(candidate.lower())
    return candidate


def _one_line(value):
    """A CSV value on one line: the lines of a cell joined by " | ", for any tool to read the file."""
    return " | ".join(value.splitlines()) if isinstance(value, str) else value


def overview_rows(plan: Plan) -> list[dict]:
    """One row per type of object: how many depend on the old source, and what to do."""
    to_define = sum(_result(i["status"]) == "To define" for i in plan.attributes.values())
    new_profiles = sum(p["authoritative"] for p in plan.profiles)
    rows = [
        ("Identity profile", len(plan.profiles), new_profiles,
         "Create a new profile for the new source (the warnings), or edit the mappings that read the old one "
         "(see Profiles and Mappings)."),
        ("Identity attribute", len(plan.impacted), "",
         "Compare their values before and after on a sample of identities (see Identity attributes)."),
        ("Transform", len(plan.transforms), "",
         "Copy them to read the new source, with the transforms that call them (see Transforms)."),
        ("Account attribute of the old source", len(plan.attributes), to_define,
         "Give each one its counterpart in the new source (see Attribute mapping)."),
    ]
    for kind in source_usage.TYPE_ORDER:
        found = [r for r in plan.criteria if r["Type"] == kind]
        if not plan.analysed.get(kind):
            rows.append((kind, "not analysed", "", source_usage.WHAT_TO_DO[kind]))
            continue
        warned = {r["Object"] for r in found if r["Severity"] == WARNING}
        what = source_usage.WHAT_TO_DO[kind] if found else "Nothing to change."
        if found and kind in (criteria.ROLE, criteria.DIMENSION):
            what += " See the Roles sheet."
        rows.append((kind, len({r["Object"] for r in found}), len(warned), what))
    return [dict(zip(OVERVIEW_COLUMNS, row, strict=True)) for row in rows]


def attribute_rows(plan: Plan) -> list[dict]:
    """The identity attributes whose value may change, with the objects that use them."""
    rows = []
    for name, why in sorted(plan.impacted.items(), key=lambda kv: kv[0].lower()):
        uses = f"identity attribute '{name.lower()}'"
        users = [f"{r['Type']}: {r['Object']}" for r in plan.criteria if r["Uses"].lower() == uses]
        users += [f"Identity attribute: {other}" for other, reason in plan.impacted.items()
                  if reason == f"computed from '{name}'"]
        users = list(dict.fromkeys(users))
        rows.append({"Identity attribute": name, "Why its value may change": why, "Used by": len(users),
                     "Objects": "\n".join(users)})
    return rows


def build_dashboard(plan: Plan, title: str = "") -> dashboard.Dashboard:
    title = title or (f"Source migration: {plan.old.name} → {plan.new.name}" if plan.chosen
                      else f"Source migration: {plan.old.name} (new source not chosen)")
    attributes = [{"Old attribute": a, "New attribute": i["new_attribute"], "Result": _result(i["status"]),
                   "Status": i["status"], "Uses": len(i["used_by"]), "Used by": "\n".join(i["used_by"])}
                  for a, i in sorted(plan.attributes.items(), key=lambda kv: kv[0].lower())]
    mappings = [{"Profile": m["profile"], "Identity attribute": m["identity_attribute"],
                 "Change": m["change"], "Today": m["before"], "After the migration": m["after"]}
                for m in plan.mappings]
    profiles = [{"Profile": p["profile"].get("name", ""),
                 "Authoritative source": (p["profile"].get("authoritativeSource") or {}).get("name", ""),
                 "Action": p["action"], "Attributes to change": ", ".join(p["touched"])}
                for p in plan.profiles]
    transforms = [{"Transform": n, "Impact": i["impact"], "Old attributes read": "\n".join(i["attributes"]),
                   "Calls": "\n".join(i["calls"]), "Used by": "\n".join(i["used_by"]),
                   "Draft name": "" if not plan.chosen else n if plan.in_place else f"{n}{plan.suffix}"}
                  for n, i in sorted(plan.transforms.items())]
    checks = [{"Severity": c[0], "Object": c[1], "Check": c[2], "Details": c[3]}
              for c in sorted(plan.checks, key=lambda c: (c[0] != WARNING, c[1].lower()))]
    overview = overview_rows(plan)

    results = Counter(row["Result"] for row in attributes)
    changes = Counter(row["Change"] for row in mappings)
    reading = sum(i["impact"] == "reads the old source" for i in plan.transforms.values())
    new_profiles = sum(p["authoritative"] for p in plan.profiles)
    severities = [c[0] for c in plan.checks] + [r["Severity"] for r in plan.criteria]
    warnings = severities.count(WARNING)
    to_define = (("New attribute to define", str(results["To define"]),
                  dashboard.RED if results["To define"] else dashboard.GREEN) if plan.chosen
                 else ("New source", "not chosen", dashboard.GREY))
    kpis = [
        ("Identity profiles impacted", f"{len(plan.profiles)}  ({new_profiles} new to create)",
         dashboard.BLUE),
        ("Identity attributes impacted", str(len(plan.impacted)), dashboard.BLUE),
        ("Transforms impacted", f"{len(plan.transforms)}  ({reading} read the old source)", dashboard.BLUE),
        ("Old source attributes used", str(len(attributes)), dashboard.BLUE),
        to_define,
        _objects_tile(plan),
        ("Warnings", str(warnings), dashboard.RED if warnings else dashboard.GREEN),
    ]
    charts = []
    by_type = Counter(r["Type"] for r in plan.criteria)
    labels = [kind for kind in source_usage.TYPE_ORDER if by_type[kind]]
    if labels:
        series = [(severity, [len({r["Object"] for r in plan.criteria
                                   if r["Type"] == kind and r["Severity"] == severity}) for kind in labels],
                   colour) for severity, colour in ((WARNING, dashboard.RED), (INFO, dashboard.BLUE))]
        charts.append(dashboard.Chart("Objects to change by type", "stacked", labels,
                                      [s for s in series if any(s[1])]))
    labels = [r for r in RESULT_FILLS if results[r]]
    if labels:
        charts.append(dashboard.Chart("Old attributes: new counterpart", "doughnut", labels,
                                      [("Attributes", [results[r] for r in labels], "")]))
    labels = [c for c in CHANGE_FILLS if changes[c]]
    if labels:
        charts.append(dashboard.Chart("Mappings of the impacted profiles", "doughnut", labels,
                                      [("Mappings", [changes[c] for c in labels], "")]))
    next_steps = [{"#": i, "Step": s} for i, s in enumerate(steps(plan), start=1)]
    tables = [
        dashboard.Table("Next steps", next_steps, wide=WIDE),
        dashboard.Table("Overview", overview, wide=WIDE, red_positive={"Warnings"}),
        dashboard.Table("Impacts", plan.criteria, wide=WIDE, fills={"Severity": SEVERITY_FILLS}),
        *role_tables(plan),
        dashboard.Table("Profiles", profiles, wide=WIDE),
        dashboard.Table("Identity attributes", attribute_rows(plan), wide=WIDE),
        dashboard.Table("Attribute mapping", attributes, wide=WIDE, fills={"Result": RESULT_FILLS}),
        dashboard.Table("Mappings", mappings, wide=WIDE, fills={"Change": CHANGE_FILLS}),
        dashboard.Table("Transforms", transforms, wide=WIDE),
        dashboard.Table("Old source", plan.source, wide=WIDE),
        dashboard.Table("Checks", checks, wide=WIDE, fills={"Severity": SEVERITY_FILLS}),
    ]
    sections = [
        dashboard.Section("Next steps", next_steps, ["#", "Step"]),
        dashboard.Section("Overview", overview, OVERVIEW_COLUMNS),
        dashboard.Section("Impacted identity profiles", profiles,
                          ["Profile", "Authoritative source", "Action", "Attributes to change"]),
        dashboard.Section("Attribute mapping", attributes,
                          ["Old attribute", "New attribute", "Result", "Uses"]),
        dashboard.Section("Mappings that change", [m for m in mappings if m["Change"] != "unchanged"],
                          ["Profile", "Identity attribute", "Change", "Today", "After the migration"]),
        dashboard.Section("Roles and dimensions to review", plan.roles,
                          ["Severity", "Role", "Criteria to update", "Depends on the old source through",
                           "Criteria", "Action"]),
        dashboard.Section("Objects to change", plan.criteria,
                          ["Severity", "Type", "Object", "Where", "Uses", "Action"]),
        dashboard.Section("Old source", plan.source, ["Setting", "Old source", "On the new source"]),
        dashboard.Section("Points to check", checks, ["Severity", "Object", "Check", "Details"]),
    ]
    if not plan.chosen:
        how = "no drafts: new source not chosen"
    else:
        how = ("transforms updated in place" if plan.in_place
               else f"transforms copied with the suffix '{plan.suffix}'")
    return dashboard.Dashboard(
        title, dashboard.subtitle("everything that depends on the old source", how),
        kpis, charts, tables, sections, READ_ME,
        colours={"OK": dashboard.GREEN, "Assumed": dashboard.AMBER, "To define": dashboard.RED,
                 "unchanged": dashboard.GREY, "changed": dashboard.GREEN, "to complete": dashboard.RED},
        wide_pdf={"Step", "Action", "Attributes to change", "Today", "After the migration", "Details",
                  "Object", "Where", "Uses", "What to do", "Old source", "On the new source",
                  "Depends on the old source through", "Criteria"},
        alert=lambda row: row.get("Severity") == WARNING or row.get("Result") == "To define")


def _objects_tile(plan: Plan) -> tuple[str, str, str]:
    if not plan.criteria_analysed:
        return ("Objects to change", "not analysed", dashboard.GREY)
    objects = {(r["Type"], r["Object"]) for r in plan.criteria}
    types = {r["Type"] for r in plan.criteria}
    warned = any(r["Severity"] == WARNING for r in plan.criteria)
    return ("Objects to change", f"{len(objects)}  ({len(types)} type(s))",
            dashboard.RED if warned else dashboard.GREEN)


def write_outputs(plan: Plan, folder: str, pdf: bool = True) -> str:
    """Workbook (and PDF), attribute mapping template and draft JSON files in *folder*;
    returns the workbook path."""
    os.makedirs(folder, exist_ok=True)
    for relative, data in plan.drafts.items():
        path = os.path.join(folder, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=4)
    write_table(os.path.join(folder, "attribute-mapping.csv"), ["old_attribute", "new_attribute", "status"],
                [[a, i["new_attribute"], i["status"]] for a, i in sorted(plan.attributes.items())],
                delimiter=";")
    if plan.roles:
        cells, files = role_cells(plan.roles)
        for name, content in files.items():
            target = os.path.join(folder, *name.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(content + "\n")
        write_table(os.path.join(folder, "roles.csv"), ROLE_COLUMNS,
                    [[_one_line(row[c]) for c in ROLE_COLUMNS] for row in cells], delimiter=";")
        write_table(os.path.join(folder, "role-criteria.csv"), CRITERIA_COLUMNS,
                    [[row[c] for c in CRITERIA_COLUMNS] for row in plan.role_criteria], delimiter=";")
    report = build_dashboard(plan)
    path = dashboard.write_xlsx(report, os.path.join(folder, "source-migration.xlsx"))
    if pdf:
        dashboard.write_pdf(report, os.path.join(folder, "source-migration.pdf"))
    return path

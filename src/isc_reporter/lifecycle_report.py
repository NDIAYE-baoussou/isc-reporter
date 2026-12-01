"""Retro-documentation of the lifecycle states of each identity profile. Read-only.

For each identity profile:

* **The map**: its lifecycle states, and arrows for the transitions between them, each with its
  condition ("HR.endDate is reached", "HR.status becomes 'LEAVE'"), as found in the ``cloudLifecycleState``
  mapping (see :mod:`isc_reporter.lifecycle_model`), drawn in the PDF and the HTML page, and as a matrix in
  the workbook;
* **How the state is given**: the mapping as an ordered list of rules ("if ... then terminated, otherwise
  if ... then active, otherwise prehire");
* **What each state does**: accounts enabled, disabled or deleted, access profiles granted, all access
  removed, who is notified;
* **Where the states are used**: the workflows they trigger or that set them, role and dimension
  membership criteria, segments, identity attributes computed from them, transforms, provisioning
  policies and connector rules that name them;
* **Checks**: values the mapping gives that are not states, states it never gives, dates compared with
  today without periodic refresh, leaver states that remove nothing, workflows or criteria on a state that
  does not exist...
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from isc_reporter import attribute_usage, criteria, dashboard, html_page, lifecycle, transform_tree
from isc_reporter import lifecycle_map as maps
from isc_reporter import lifecycle_model as model
from isc_reporter.errors import UsageError
from isc_reporter.identity_profiles import INFO, WARNING, mapping_rows

log = logging.getLogger("isc_reporter")

ATTRIBUTE = "cloudLifecycleState"
ALL_PROFILES, ANY_STATE = "(all profiles)", "(any state)"
TEMPLATE = "templates/lifecycle.html"
TRIGGER, STEP, SETS = "Workflow trigger", "Workflow step", "Workflow that sets it"
ROLE, DIMENSION, SEGMENT = criteria.ROLE, criteria.DIMENSION, criteria.SEGMENT
MAPPING, TRANSFORM, POLICY, RULE = "Identity attribute", "Transform", "Provisioning policy", "Connector rule"
USAGE_ORDER = (TRIGGER, SETS, STEP, ROLE, DIMENSION, SEGMENT, MAPPING, TRANSFORM, POLICY, RULE)
USAGE_COLUMNS = ["Identity profile", "Lifecycle state", "Type", "Object", "Enabled", "How", "Where",
                 "Definition"]
#: Text that is about the lifecycle state: the attribute, the API that sets it.
ABOUT = re.compile(r"cloudLifecycleState|lifecycle[-_ ]?state", re.I)
SETTER = re.compile(r"set-lifecycle-state|lifecycleStateId|setLifecycleState", re.I)
FILTER_VALUE = re.compile(r"@\.(newValue|oldValue)\s*(==|!=)\s*['\"]([^'\"]*)['\"]")


# -- reading --------------------------------------------------------------------------------------


@dataclass
class LifecycleData:
    profiles: list[dict]
    transforms: dict[str, dict]
    states: lifecycle.Lifecycle
    policies: list[dict] = field(default_factory=list)
    objects: criteria.Objects = field(default_factory=criteria.Objects)    # roles, segments, workflows, rules
    origin: str = ""
    notes: list[str] = field(default_factory=list)


def select(profiles: list[dict], wanted: list[str] | None) -> list[dict]:
    if not wanted:
        return profiles
    names = {name.lower() for name in wanted}
    chosen = [p for p in profiles if str(p.get("name", "")).lower() in names]
    missing = names - {str(p.get("name", "")).lower() for p in chosen}
    if missing:
        raise UsageError(f"identity profile(s) not found: {', '.join(sorted(missing))}")
    return chosen


def fetch(isc, wanted: list[str] | None = None) -> LifecycleData:
    """Everything from the tenant. What cannot be read is noted, and the report goes on."""
    from isc_reporter import identity_profiles, snapshot
    from isc_reporter.api import error_message

    profiles, transforms, _ = identity_profiles.fetch(isc)
    profiles = select(profiles, wanted)
    if not profiles:
        raise UsageError("no identity profile to document")
    states = lifecycle.fetch(isc, profiles)
    notes = list(states.notes)
    policies: list[dict] = []
    try:
        policies = identity_profiles.fetch_policies(isc)
    except Exception as exc:
        notes.append(f"Provisioning policies not read ({error_message(exc)}).")
    objects = criteria.fetch(isc, sources=False)
    for kind, attribute in (("workflows", "workflows"), ("connector-rules", "rules")):
        try:
            listed = snapshot._list(isc, snapshot.KINDS[kind])
            setattr(objects, attribute, [o for o in listed if isinstance(o, dict)])
        except Exception as exc:
            objects.notes.append(f"{snapshot.KINDS[kind].label} not read ({error_message(exc)}).")
    log.info("Workflows: %s, connector rules: %s read; reading the mappings of %s profile(s)",
             len(objects.workflows or []), len(objects.rules or []), len(profiles))
    return LifecycleData(profiles, transforms, states, policies, objects, isc.base_url, notes + objects.notes)


def load_files(paths: list[str], wanted: list[str] | None = None) -> LifecycleData:
    """The same from exported files or a snapshot: what the files do not hold is not analysed."""
    from isc_reporter import identity_profiles
    from isc_reporter.source_usage import _kind

    profiles, transforms = identity_profiles.load_files(paths)
    profiles = select(profiles, wanted)
    states = lifecycle.from_files(profiles, paths)
    loaded = criteria.load_files(paths)
    objects = criteria.Objects(roles=loaded.roles, segments=loaded.segments)
    workflows, rules = [], []
    for obj in identity_profiles.iter_objects(paths):
        kind = _kind(obj)
        if kind == "workflows":
            workflows.append(obj)
        elif kind == "rules":
            rules.append(obj)
    objects.workflows, objects.rules = workflows or None, rules or None
    notes = list(states.notes)
    for label, found in (("Roles", objects.roles), ("Segments", objects.segments), ("Workflows", workflows),
                         ("Connector rules", rules)):
        if not found:
            notes.append(f"{label} not in the exported files: their uses of the lifecycle states are not "
                         "shown.")
    origin = ", ".join(str(path).rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1] for path in paths)
    policies = identity_profiles.load_policies(paths)
    return LifecycleData(profiles, transforms, states, policies, objects, origin, notes)


# -- where the states are used --------------------------------------------------------------------


@dataclass
class Use:
    """Something that names the lifecycle state: *how* says how, per state (lower-case technical name), or
    for any state (key "")."""

    type: str
    object: str
    enabled: str
    where: str
    definition: str
    how: dict[str, str]
    profile: str = ""                    # only for this profile (an identity attribute mapping)
    enters: list[str] = field(default_factory=list)    # a workflow trigger: states entered...
    leaves: list[str] = field(default_factory=list)    # ... and left (lower-case)
    words: str = ""                      # the definition in plain words (role criteria)
    match: dict[str, str] = field(default_factory=dict)    # a role: state -> ALWAYS, WITH_OTHERS or LEFT_OUT


def _mentioned(text: str, names: list[str]) -> list[str]:
    """The *names* written in *text* as a whole value: between quotes ('active', "active", \\"active\\"), or
    after ':' or '=' (a search query, a comparison), not inside another word or a longer text."""
    found = []
    for name in names:
        for match in re.finditer(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, re.I):
            before = text[:match.start()]
            after = text[match.end():match.end() + 2]
            quote = before[-1:]
            if quote in ("'", '"', "`"):
                if after[:1] == quote or (quote == '"' and before[-2:-1] == "\\" and after[:2] == '\\"'):
                    found.append(name)
                    break
            elif before.rstrip()[-1:] in (":", "="):
                found.append(name)
                break
    return found


def _names(data: LifecycleData) -> dict[str, str]:
    """Lower-case technical name -> technical name, of the states of every profile."""
    found: dict[str, str] = {}
    for states in data.states.states.values():
        for state in states:
            name = str(state.get("technicalName") or "")
            if name:
                found.setdefault(name.lower(), name)
    return found


def _state_ids(data: LifecycleData) -> dict[str, tuple[str, str]]:
    """State id -> (its profile, lower-case technical name)."""
    names = {p.get("id") or p.get("name", ""): p.get("name", "") for p in data.profiles}
    return {str(s["id"]): (names.get(key, key), str(s.get("technicalName") or "").lower())
            for key, states in data.states.states.items() for s in states if s.get("id")}


def _reads_state(definition, transforms: dict[str, dict], seen: frozenset = frozenset()) -> bool:
    return any(attribute.lower() == ATTRIBUTE.lower() for attribute, _ in
               attribute_usage.references(definition, transforms, {ATTRIBUTE}, seen=seen))


def uses(data: LifecycleData) -> list[Use]:
    names = _names(data)
    candidates = sorted(names, key=len, reverse=True)
    found: list[Use] = []
    found += _workflow_uses(data.objects.workflows or [], candidates, _state_ids(data))
    found += _criteria_uses(data.objects.roles or [], data.objects.segments or [], names)
    found += _configuration_uses(data, candidates)
    for rule in data.objects.rules or []:
        script = str((rule.get("sourceCode") or {}).get("script") or "")
        if ABOUT.search(script):
            mentioned = _mentioned(script, candidates)
            how = ({name: "its code names this state" for name in mentioned}
                   or {"": "its code reads the lifecycle state"})
            found.append(Use(RULE, rule.get("name", ""), "", rule.get("type", ""), _excerpt(script), how))
    return found


def _excerpt(text: str, size: int = 400) -> str:
    text = str(text).strip()
    return text if len(text) <= size else text[:size - 1] + "…"


def _workflow_uses(workflows: list[dict], candidates: list[str],
                   ids: dict[str, tuple[str, str]]) -> list[Use]:
    found = []
    for workflow in workflows:
        name = workflow.get("name", "")
        enabled = "yes" if workflow.get("enabled") else "no"
        trigger = workflow.get("trigger") or {}
        attrs = trigger.get("attributes") or {}
        condition = str(attrs.get("filter.$") or attrs.get("filter") or "")
        if "attributes-changed" in str(attrs.get("id", "")) and re.search(ATTRIBUTE, condition, re.I):
            found.append(_trigger_use(name, enabled, condition))
        else:
            text = json.dumps(trigger, ensure_ascii=False)
            if ABOUT.search(text):
                mentioned = _mentioned(text, candidates)
                how = {n: f"its trigger ({attrs.get('id', trigger.get('type', ''))}) names this state"
                       for n in mentioned} or {"": "its trigger reads the lifecycle state"}
                found.append(Use(STEP, name, enabled, "trigger", _excerpt(text), how))
        steps = (workflow.get("definition") or {}).get("steps") or {}
        for step_name, step in steps.items() if isinstance(steps, dict) else []:
            text = json.dumps(step, ensure_ascii=False)
            if SETTER.search(text):
                sets = f"step '{step_name}' sets the lifecycle state"
                by_id = [(profile, state) for state_id, (profile, state) in ids.items() if state_id in text]
                for profile, state in by_id:          # an id belongs to one profile
                    found.append(Use(SETS, name, enabled, f"step '{step_name}'", _excerpt(text),
                                     {state: sets + " to this state (by its id)"}, profile=profile))
                named = [n for n in _mentioned(text, candidates) if n not in {s for _, s in by_id}]
                if named or not by_id:
                    how = {n: sets + " to this state" for n in named} or {"": sets}
                    found.append(Use(SETS, name, enabled, f"step '{step_name}'", _excerpt(text), how))
            elif ABOUT.search(text):
                mentioned = _mentioned(text, candidates)
                how = {n: f"step '{step_name}' names this state" for n in mentioned} or {
                    "": f"step '{step_name}' reads the lifecycle state"}
                found.append(Use(STEP, name, enabled, f"step '{step_name}'", _excerpt(text), how))
    return found


def _trigger_use(name: str, enabled: str, condition: str) -> Use:
    """A workflow triggered when identity attributes change, filtered on the lifecycle state."""
    values: dict[tuple[str, str], list[str]] = defaultdict(list)
    for side, operator, value in FILTER_VALUE.findall(condition):
        values[(side, operator)].append(value)
    enters, leaves = values[("newValue", "==")], values[("oldValue", "==")]
    how: dict[str, str] = {}
    for state in enters:
        origin = f" from {model._quoted(leaves)}" if leaves else ""
        how[state.lower()] = f"runs when an identity enters this state{origin}"
    for state in leaves:
        target = f" for {model._quoted(enters)}" if enters else ""
        how.setdefault(state.lower(), f"runs when an identity leaves this state{target}")
    if not how:
        excluded = values[("newValue", "!=")] + values[("oldValue", "!=")]
        how[""] = ("runs on every change of lifecycle state" +
                   (f", except to or from {model._quoted(excluded)}" if excluded else ""))
    return Use(TRIGGER, name, enabled, "trigger: identity attributes changed", condition, how,
               enters=[v.lower() for v in enters], leaves=[v.lower() for v in leaves])


#: What role criteria do with the identities of a lifecycle state (see :func:`state_match`).
ALWAYS, WITH_OTHERS, LEFT_OUT = "always", "with its other conditions", "left out"


def _on_state(leaf) -> bool:
    key = leaf.get("key") if isinstance(leaf, dict) else None
    return (isinstance(key, dict) and str(key.get("type", "")).upper() == "IDENTITY"
            and criteria.key_attribute(key).lower() == ATTRIBUTE.lower())


def _values(leaf: dict) -> list[str]:
    return [str(v) for v in [leaf.get("stringValue"), *(leaf.get("values") or [])] if v not in (None, "")]


def _holds(node, state: str, others: bool) -> bool:
    """Whether role criteria hold for an identity in lifecycle *state* when every other condition gives
    *others*."""
    from isc_reporter.role_impact import NEGATIONS, SUPPORTED, compare

    if not isinstance(node, dict):
        return False
    children = node.get("children")
    if isinstance(children, list) and children:
        results = [_holds(child, state, others) for child in children]
        return any(results) if str(node.get("operation") or "").upper() == "OR" else all(results)
    if not _on_state(node):
        return others if isinstance(node.get("key"), dict) else False
    operation = str(node.get("operation") or "").upper()
    if operation not in SUPPORTED:
        return others                         # an operation not known: as uncertain as another condition
    positive = NEGATIONS.get(operation, operation)
    found = any(compare(positive, state, value) for value in _values(node))
    return not found if operation in NEGATIONS else found


def state_match(node, names) -> dict[str, str]:
    """For each lifecycle state of *names* (lower case), what role criteria do with its identities:
    :data:`ALWAYS` (they meet the criteria whatever else they are), :data:`WITH_OTHERS` (they meet them
    when they meet the other conditions too) or :data:`LEFT_OUT` (never)."""
    return {name: ALWAYS if _holds(node, name, False) else WITH_OTHERS if _holds(node, name, True)
            else LEFT_OUT for name in names}


def _role_how(noun: str) -> dict[str, str]:
    return {ALWAYS: f"every identity in this state meets the criteria: it gets the {noun} and its access",
            WITH_OTHERS: f"identities in this state get the {noun} when they also meet its other conditions",
            LEFT_OUT: f"the criteria leave this state out: identities in it do not get the {noun}"}


def _criteria_uses(roles: list[dict], segments: list[dict], names: dict[str, str] | None = None) -> list[Use]:
    """Roles, dimensions and segments whose criteria read the lifecycle state. A role is used by every
    state its criteria can select, not only those they name: ``lifecycle state is not 'terminated'``
    selects all the others."""
    found = []
    for role in roles:
        enabled = "no" if role.get("enabled") is False else "yes"
        targets = [(ROLE, role.get("name", ""), (role.get("membership") or {}).get("criteria"))]
        targets += [(DIMENSION, f"{role.get('name', '')} / {d.get('name', '')}",
                     (d.get("membership") or {}).get("criteria")) for d in role.get("dimensions") or []]
        for kind, obj, node in targets:
            named = [value for leaf in (criteria.leaves(node) if node else []) if _on_state(leaf)
                     for value in _values(leaf)]
            if not named:
                continue
            lower = {value.lower() for value in named}
            match = state_match(node, names or lower)
            texts = _role_how("role" if kind == ROLE else "dimension")
            how = {state: texts[outcome] for state, outcome in match.items()
                   if outcome != LEFT_OUT or state in lower}
            for value in named:
                if names and value.lower() not in names:
                    how.setdefault(value.lower(), f"names '{value}', which is not a lifecycle state")
            if how:
                found.append(Use(kind, obj, enabled, "membership criteria", criteria.criteria_text(node, {}),
                                 how, words=criteria.criteria_words(node),
                                 match={state: outcome for state, outcome in match.items() if state in how}))
    for segment in segments:
        expression = (segment.get("visibilityCriteria") or {}).get("expression")
        how = {}
        for leaf in criteria._segment_leaves(expression):
            if str(leaf.get("attribute", "")).lower() != ATTRIBUTE.lower():
                continue
            value = str((leaf.get("value") or {}).get("value", ""))
            if str(leaf.get("operator", "")).upper() == "EQUALS" and value:
                how[value.lower()] = "identities in this state see the access of the segment"
            else:
                how.setdefault("", f"visibility criterion {leaf.get('operator', '')} '{value}'")
        if how:
            active = "no" if segment.get("active") is False else "yes"
            found.append(Use(SEGMENT, segment.get("name", ""), active, "visibility criteria",
                             criteria.segment_text(expression), how))
    return found


def _configuration_uses(data: LifecycleData, candidates: list[str]) -> list[Use]:
    """Identity attributes computed from the lifecycle state, transforms and provisioning policies that
    read it."""
    found = []
    transforms = data.transforms

    def how_of(definition, reads: str) -> dict[str, str]:
        text = json.dumps(definition, ensure_ascii=False)
        mentioned = _mentioned(text, candidates)
        return {n.lower(): f"{reads}, and names this state" for n in mentioned} or {"": reads}

    for profile in data.profiles:
        config = profile.get("identityAttributeConfig") or {}
        for mapping in config.get("attributeTransforms") or []:
            attribute = mapping.get("identityAttributeName", "")
            definition = mapping.get("transformDefinition") or {}
            if attribute == ATTRIBUTE or not _reads_state(definition, transforms):
                continue
            found.append(Use(MAPPING, attribute, "", "identity profile mapping",
                             json.dumps(definition, ensure_ascii=False),
                             how_of(definition, f"the identity attribute '{attribute}' is computed from it"),
                             profile=profile.get("name", "")))
    for name, definition in sorted(transforms.items(), key=lambda kv: kv[0].lower()):
        if _reads_state(definition, transforms, frozenset({name})):
            found.append(Use(TRANSFORM, name, "", f"type {definition.get('type', '?')}",
                             json.dumps(definition.get("attributes", {}), ensure_ascii=False),
                             how_of(definition, "reads the lifecycle state")))
    for policy in data.policies:
        source, usage = policy.get("source", ""), policy.get("usageType", "")
        for item in policy.get("fields") or []:
            parts = [item.get("transform"), item.get("attributes")]
            if _reads_state(parts, transforms):
                found.append(Use(POLICY, f"{source} / {usage}", "", f"field '{item.get('name', '?')}'",
                                 json.dumps(parts, ensure_ascii=False),
                                 how_of(parts, f"writes it, or a value computed from it, to {source}")))
    return found


def usage_rows(data: LifecycleData, found: list[Use]) -> list[dict]:
    """One row per use and per state named (see :data:`USAGE_COLUMNS`), for each profile with that state."""
    by_profile = {p.get("name", ""): {str(s.get("technicalName") or "").lower(): s.get("technicalName")
                                      for s in lifecycle.states_of(data.states, p)} for p in data.profiles}
    rows = []
    for use in found:
        for key, how in use.how.items():
            profiles = [use.profile] if use.profile else list(by_profile)
            for profile in profiles:
                names = by_profile.get(profile, {})
                if key and key not in names:
                    continue
                if use.enters and use.leaves and not (set(use.enters) & set(names)
                                                      and set(use.leaves) & set(names)):
                    continue                  # from one state to another: only where both exist
                state = names[key] if key else ANY_STATE
                shown = profile if (key or use.profile) else ALL_PROFILES
                rows.append({"Identity profile": shown, "Lifecycle state": state, "Type": use.type,
                             "Object": use.object, "Enabled": use.enabled, "How": how, "Where": use.where,
                             "Definition": _excerpt(use.definition)})
    unique = {tuple(r.values()): r for r in rows}
    return sorted(unique.values(), key=lambda r: (
        r["Identity profile"] == ALL_PROFILES, r["Identity profile"].lower(),
        r["Lifecycle state"] == ANY_STATE, r["Lifecycle state"].lower(), USAGE_ORDER.index(r["Type"]),
        r["Object"].lower()))


# -- one profile ----------------------------------------------------------------------------------


@dataclass
class ProfileDoc:
    profile: dict
    states: list[dict]
    mapping: dict | None                     # the cloudLifecycleState mapping, if any
    explanation: str
    tree: str
    transforms_used: str
    built: model.Model | None
    rules: list[model.Rule]
    used: Counter
    transitions: list[model.Transition]
    note: str
    state_map: maps.StateMap
    checks: list[tuple[str, str, str, str]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.profile.get("name", "")

    def label(self, target: str) -> str:
        if target == model.ANY:
            return "Any other state"
        state = next((s for s in self.states if s.get("technicalName") == target), None)
        if state is not None:
            return str(state.get("name") or target)
        return ghost_label(target)


def ghost_label(target: str) -> str:
    if target == model.NO_VALUE:
        return "(no lifecycle state)"
    if target.startswith(model.NOT_STATE):
        return f"'{target[len(model.NOT_STATE):]}'"
    if target.startswith(model.OTHER_VALUE):
        return "(any other value)"
    if target.startswith(model.UNKNOWN):
        return "(not known)"
    return target


def ghost_lines(target: str) -> list[str]:
    if target == model.NO_VALUE:
        return ["the mapping gives no value", "not a state of this profile"]
    if target.startswith(model.NOT_STATE):
        return ["given by the mapping", "not a state of this profile"]
    if target.startswith(model.OTHER_VALUE):
        return [f"of {target[len(model.OTHER_VALUE):]}", "not a state of this profile"]
    return [target[len(model.UNKNOWN):], "cannot be read"]


def identity_state(state: dict) -> str:
    return str(state.get("identityState") or "")


def state_kind(state: dict) -> str:
    """The identity state of a lifecycle state, in words."""
    return maps.IDENTITY_STATES.get(identity_state(state), maps.IDENTITY_STATES[""])[2]


def state_lines(state: dict, data: LifecycleData) -> list[str]:
    status = state_kind(state)
    first = f"{state.get('technicalName', '')} · " + (status if state.get("enabled") else "disabled")
    actions = lifecycle.account_actions(state, data.states.sources)
    accounts = "; ".join(f"{verb} {target}" for verb, target in actions)
    access = []
    granted = state.get("accessProfileIds") or []
    if granted:
        access.append(f"grants {len(granted)} access profile{'s' if len(granted) > 1 else ''}")
    if (state.get("accessActionConfiguration") or {}).get("removeAllAccessEnabled"):
        access.append("removes all access")
    return [first, accounts or "no account action", ", ".join(access) or "no access change"]


def document(profile: dict, data: LifecycleData) -> ProfileDoc:
    states = lifecycle.states_of(data.states, profile)
    config = profile.get("identityAttributeConfig") or {}
    mapping = next((m.get("transformDefinition") for m in config.get("attributeTransforms") or []
                    if m.get("identityAttributeName") == ATTRIBUTE), None) or None
    explanation = "Not mapped: the profile does not compute the lifecycle state."
    tree, used_transforms = "", ""
    built, rules = None, []
    if mapping:
        rows = mapping_rows(profile, data.transforms)
        row = next((r for r in rows if r["identity_attribute"] == ATTRIBUTE), None)
        if row:
            explanation, tree = row["explanation"], transform_tree.draw(row["tree"])
            used_transforms = row["transforms"]
        built = model.build(mapping, data.transforms)
        rules = model.resolve(built.rules, states)
    found, used, note = model.transitions(rules) if rules else ([], Counter(), "")
    live = {rule.target for index, rule in enumerate(rules) if used.get(index)}
    found = model.collapse(found, live)
    nodes = _nodes(states, rules, used, found, data)
    order = {node.id: (node.rank, node.priority, node.label.lower()) for node in nodes}
    found = [t for t in found if t.source in order and t.target in order]
    found.sort(key=lambda t: (order[t.source], order[t.target]))
    for number, transition in enumerate(found, start=1):
        transition.number = number
    return ProfileDoc(profile, states, mapping, explanation, tree, used_transforms, built, rules, used, found,
                      note, maps.layout(nodes, found))


def _nodes(states, rules, used, found, data: LifecycleData) -> list[maps.MapNode]:
    nodes = []
    for state in states:
        count = state.get("identityCount")
        nodes.append(maps.MapNode(
            str(state.get("technicalName") or ""), str(state.get("name") or state.get("technicalName") or ""),
            str(state.get("technicalName") or ""), state_lines(state, data),
            maps.STATE if state.get("enabled") else maps.DISABLED, identity_state(state),
            f"{count:,}" if isinstance(count, int) and not isinstance(count, bool) else "",
            state.get("priority") if isinstance(state.get("priority"), (int, float)) else 999))
    known = {node.id for node in nodes}
    for index, rule in enumerate(rules):
        if rule.target in known or (used and not used.get(index)):
            continue
        known.add(rule.target)
        nodes.append(maps.MapNode(rule.target, ghost_label(rule.target), "", ghost_lines(rule.target),
                                  maps.GHOST))
    if any(t.source == model.ANY for t in found):
        nodes.append(maps.MapNode(model.ANY, "Any other state", "", ["from every state alike"], maps.HUB))
    return nodes


# -- checks ---------------------------------------------------------------------------------------


def profile_checks(doc: ProfileDoc, data: LifecycleData, found: list[Use]) -> list[tuple[str, str, str, str]]:
    """``(severity, where, check, details)`` for one profile."""
    checks = [c for c in lifecycle.checks(doc.profile, data.states, data.transforms) if c[1] != ATTRIBUTE]
    enabled = [s for s in doc.states if s.get("enabled")]
    if not doc.mapping:
        checks.append((WARNING if enabled else INFO, ATTRIBUTE, "Lifecycle state not computed",
                       "The profile does not map cloudLifecycleState: its identities get a lifecycle state "
                       "only when it is set by hand, by the API or by a workflow."))
        return checks
    built = doc.built
    for text in built.notes:
        checks.append((INFO, ATTRIBUTE, "Part of the mapping cannot be read", text))
    if doc.note:
        checks.append((INFO, ATTRIBUTE, "Transitions not drawn", doc.note))
    states = {s.get("technicalName"): s for s in doc.states}
    reached: dict[str, list[int]] = defaultdict(list)
    for index, rule in enumerate(doc.rules):
        if doc.used.get(index) or not doc.used:
            reached[rule.target].append(index + 1)
    for target, numbers in reached.items():
        where = "rule " + ", ".join(map(str, numbers))
        if target == model.NO_VALUE:
            checks.append((WARNING, where, "No lifecycle state",
                           "Identities that match these rules get no lifecycle state: no account action runs "
                           "for them."))
        elif target.startswith(model.NOT_STATE):
            value = target[len(model.NOT_STATE):]
            checks.append((WARNING, where, "Value without lifecycle state",
                           f"The mapping can give '{value}', which is not a lifecycle state of this profile "
                           f"({', '.join(sorted(map(str, states))) or 'none'})."))
        elif target.startswith(model.OTHER_VALUE):
            copied = target[len(model.OTHER_VALUE):]
            checks.append((INFO, where, "Lifecycle state copied from the source",
                           f"Copied from {copied}: any value but the technical names of the states gives no "
                           "lifecycle state."))
        elif target in states and not states[target].get("enabled"):
            checks.append((WARNING, where, "Lifecycle state disabled",
                           f"The mapping can give '{target}', but that lifecycle state is disabled."))
    unknown = any(rule.unknown for rule in doc.rules)
    setters = {u.object for u in found if u.type == SETS}
    for state in enabled:
        name = state.get("technicalName")
        if name not in reached and not unknown:
            how = (f"; the workflow(s) {', '.join(sorted(setters))} set lifecycle states" if setters else "")
            checks.append((INFO, f"state {name}", "Never given by the mapping",
                           "Identities reach it only if it is set by hand, by the API or by a workflow"
                           + how + "."))
        if (identity_state(state).startswith("INACTIVE") and state.get("accessProfileIds")):
            checks.append((INFO, f"state {name}", "Inactive state that grants access",
                           f"Grants {len(state['accessProfileIds'])} access profile(s) to identities that "
                           "are inactive."))
    if built.timed and not built.refreshed:
        checks.append((INFO, ATTRIBUTE, "Dates compared with today, not refreshed",
                       "Transitions happen when a date is reached, but no transform of the mapping sets "
                       "requiresPeriodicRefresh: the state may change only when the identity is recomputed "
                       "for another reason. To verify on the tenant."))
    pairs = {(t.source, t.target) for t in doc.transitions}
    for use in found:
        if use.type != TRIGGER or not (use.enters and use.leaves):
            continue
        lowered = {str(k).lower(): k for k in states}
        for old in use.leaves:
            for new in use.enters:
                a, b = lowered.get(old), lowered.get(new)
                if a and b and (a, b) not in pairs and (model.ANY, b) not in pairs and not unknown:
                    checks.append((INFO, f"workflow {use.object}",
                                   "Workflow on a transition the mapping does not make",
                                   f"It runs when an identity goes from '{a}' to '{b}', which the mapping "
                                   "does not do on its own: only a change of the dates themselves, a state "
                                   "set by hand or another workflow can."))
    return checks


def unknown_state_checks(data: LifecycleData, found: list[Use]) -> list[dict]:
    """Workflows and criteria that name a lifecycle state no profile has."""
    names = _names(data)
    rows = []
    if not names:
        return rows
    for use in found:
        if use.type not in (TRIGGER, ROLE, DIMENSION, SEGMENT):
            continue
        for key in use.how:
            if key and key not in names:
                rows.append({"Severity": WARNING, "Identity profile": ALL_PROFILES,
                             "Where": f"{use.type} {use.object}", "Check": "Unknown lifecycle state",
                             "Details": f"Names the lifecycle state '{key}', which no identity profile has "
                                        f"({', '.join(sorted(names.values()))}): it never applies."})
    return rows


# -- analysis -------------------------------------------------------------------------------------


@dataclass
class Result:
    data: LifecycleData
    docs: list[ProfileDoc]
    usages: list[dict]
    checks: list[dict]
    uses: list[Use]


def _clean(data: LifecycleData) -> LifecycleData:
    """The states with their names as text; those without a technical name are left out, with a note."""
    kept: dict[str, list[dict]] = {}
    dropped = 0
    for key, states in data.states.states.items():
        kept[key] = []
        for state in states or []:
            if not isinstance(state, dict) or not str(state.get("technicalName") or "").strip():
                dropped += 1
                continue
            technical = str(state["technicalName"])
            kept[key].append({**state, "technicalName": technical,
                              "name": str(state.get("name") or technical)})
    notes = list(data.notes)
    if dropped:
        notes.append(f"{dropped} lifecycle state(s) without a technical name left out.")
    states = lifecycle.Lifecycle(kept, data.states.sources, data.states.access_profiles, data.states.notes)
    profiles = [p for p in data.profiles if isinstance(p, dict)]
    return replace(data, profiles=profiles, states=states, notes=notes)


def analyse(data: LifecycleData) -> Result:
    data = _clean(data)
    objects = data.objects
    log.info("Looking for the lifecycle states in %d role(s), %d segment(s), %d workflow(s), %d connector "
             "rule(s), the transforms and the provisioning policies", len(objects.roles or []),
             len(objects.segments or []), len(objects.workflows or []), len(objects.rules or []))
    found = uses(data)
    profiles = sorted(data.profiles, key=lambda p: (p.get("priority") if isinstance(p.get("priority"), int)
                                                    else 0, str(p.get("name", "")).lower()))
    docs = []
    for number, profile in enumerate(profiles, 1):
        name = profile.get("name", "")
        log.info("Profile %d/%d, %s: reading its cloudLifecycleState mapping", number, len(profiles), name)
        start = time.perf_counter()
        doc = document(profile, data)
        log.info("Profile %d/%d, %s: %d rule(s), %d state(s), %d transition(s) (%.1f s)", number,
                 len(profiles), name, len(doc.rules), len(doc.states), len(doc.transitions),
                 time.perf_counter() - start)
        docs.append(doc)
    for doc in docs:
        for transition in doc.transitions:
            transition.workflows = _workflows_on(transition, found)
        doc.checks = profile_checks(doc, data, found)
    checks = [{"Severity": severity, "Identity profile": doc.name, "Where": where, "Check": check,
               "Details": details} for doc in docs for severity, where, check, details in doc.checks]
    checks += unknown_state_checks(data, found)
    checks += [{"Severity": INFO, "Identity profile": ALL_PROFILES, "Where": "", "Check": "Not fully read",
                "Details": note} for note in data.notes]
    checks.sort(key=lambda r: (r["Severity"] != WARNING, r["Identity profile"] == ALL_PROFILES,
                               r["Identity profile"].lower()))
    return Result(data, docs, usage_rows(data, found), checks, found)


def _workflows_on(transition: model.Transition, found: list[Use]) -> list[str]:
    names = []
    for use in found:
        if use.type != TRIGGER:
            continue
        enters = not use.enters or transition.target.lower() in use.enters
        leaves = not use.leaves or (transition.source != model.ANY
                                    and transition.source.lower() in use.leaves)
        if enters and leaves and model.is_state(transition.target):
            names.append(use.object)
    return list(dict.fromkeys(names))


# -- rows -----------------------------------------------------------------------------------------


def state_rows(result: Result) -> list[dict]:
    rows = []
    for doc in result.docs:
        order = {node.id: index for index, node in enumerate(doc.state_map.order(), start=1)}
        given = defaultdict(list)
        for index, rule in enumerate(doc.rules):
            if not doc.used or doc.used.get(index):
                given[rule.target].append(f"rule {index + 1}: {model.condition_text(rule.when) or 'always'}")
        for state in sorted(doc.states, key=lambda s: order.get(s.get("technicalName"), 999)):
            name = state.get("technicalName", "")
            into = [t for t in doc.transitions if t.target == name]
            out = [t for t in doc.transitions if t.source == name]
            workflows = sorted({w for t in into + out for w in t.workflows}, key=str.lower)
            uses_count = sum(1 for u in result.usages if u["Identity profile"] == doc.name
                             and u["Lifecycle state"] == name)
            access = state.get("accessActionConfiguration") or {}
            rows.append({
                "Identity profile": doc.name, "Order": order.get(name),
                "Lifecycle state": state.get("name", ""), "Technical name": name,
                "Enabled": "yes" if state.get("enabled") else "no", "Identity state": state_kind(state),
                "Identities": state.get("identityCount"),
                "Given by the mapping when": "\n".join(given.get(name, [])) or (
                    "never" if doc.mapping else "not computed"),
                "Comes from": "\n".join(f"#{t.number} {doc.label(t.source)}: {t.when}" for t in into),
                "Leads to": "\n".join(f"#{t.number} {doc.label(t.target)}: {t.when}" for t in out),
                "Accounts": "\n".join(f"{verb}: {target}" for verb, target in
                                      lifecycle.account_actions(state, result.data.states.sources)),
                "Access profiles granted": "\n".join(result.data.states.access_profiles.get(i, i)
                                                     for i in state.get("accessProfileIds") or []),
                "Remove all access": "yes" if access.get("removeAllAccessEnabled") else "no",
                "Notified": lifecycle.notified(state), "Workflows": "\n".join(workflows),
                "Used by": uses_count,
                "Description": state.get("description") or ""})
    return rows


def decision_rows(result: Result) -> list[dict]:
    rows = []
    for doc in result.docs:
        for row in model.decision_rows(doc.rules, doc.used or None):
            target = row["Target"]
            rows.append({"Identity profile": doc.name, "#": row["#"], "When": row["When"],
                         "Lifecycle state": doc.label(target) + (f" ({target})" if model.is_state(target)
                                                                and doc.label(target) != target else ""),
                         "Is a state": "yes" if model.is_state(target) and target in {
                             s.get("technicalName") for s in doc.states} else "no",
                         "Applies": row["Applies"], "Note": row["Note"]})
    return rows


def transition_rows(result: Result) -> list[dict]:
    return [{"Identity profile": doc.name, "#": t.number, "From": doc.label(t.source),
             "To": doc.label(t.target), "Driven by": t.driven_by, "When": t.when,
             "Workflows run": "\n".join(t.workflows)}
            for doc in result.docs for t in doc.transitions]


ROLE_COLUMNS = ["Role", "Type", "Enabled", "Identity profiles", "Gets it in", "With its other conditions in",
                "Left out", "Criteria", "Definition"]


def _by_profile(found: list[tuple[str, str]], single: bool) -> str:
    if single:
        return found[0][1] if found else ""
    return "\n".join(f"{profile}: {states}" for profile, states in found)


def role_rows(result: Result, profile: str | None = None) -> list[dict]:
    """One row per role or dimension whose criteria read the lifecycle state (see :data:`ROLE_COLUMNS`):
    the states of each identity profile in which its members get it, those in which they get it when they
    meet its other conditions too, and those its criteria leave out, with its criteria in plain words.
    With *profile*, the states of that profile only."""
    docs = [doc for doc in result.docs if profile is None or doc.name == profile]
    rows = []
    for use in result.uses:
        if use.type not in (ROLE, DIMENSION):
            continue
        found: dict[str, list[tuple[str, str]]] = {ALWAYS: [], WITH_OTHERS: [], LEFT_OUT: []}
        scope = []
        for doc in docs:
            labels = {str(s.get("technicalName")).lower(): str(s.get("name") or s.get("technicalName"))
                      for s in doc.states}
            states = {outcome: [label for key, label in labels.items() if use.match.get(key) == outcome]
                      for outcome in found}
            if states[ALWAYS] or states[WITH_OTHERS]:
                scope.append(doc.name)
            for outcome, chosen in states.items():
                if chosen:
                    every = outcome != LEFT_OUT and len(labels) > 1 and len(chosen) == len(labels)
                    found[outcome].append((doc.name, "every state" if every else ", ".join(chosen)))
        if profile and not any(found.values()):
            continue
        single = len(docs) == 1
        rows.append({"Role": use.object, "Type": use.type, "Enabled": use.enabled,
                     "Identity profiles": ", ".join(scope) or "none: no state meets its criteria",
                     "Gets it in": _by_profile(found[ALWAYS], single),
                     "With its other conditions in": _by_profile(found[WITH_OTHERS], single),
                     "Left out": _by_profile(found[LEFT_OUT], single), "Criteria": use.words,
                     "Definition": use.definition})
    return sorted(rows, key=lambda r: (r["Enabled"] == "no", r["Role"].lower()))


def roles_of_state(result: Result, profile: str, state: str) -> list[str]:
    """The roles and dimensions the identities of a state get, in words: "Staff (always)"."""
    out = []
    for use in result.uses:
        outcome = use.match.get(state.lower()) if use.type in (ROLE, DIMENSION) else None
        if outcome in (ALWAYS, WITH_OTHERS):
            kind = "" if use.type == ROLE else "dimension "
            off = ", disabled" if use.enabled == "no" else ""
            out.append(f"{kind}{use.object} ({'always' if outcome == ALWAYS else 'with its other conditions'}"
                       f"{off})")
    return sorted(out, key=str.lower)


def mapping_table(result: Result) -> list[dict]:
    return [{"Identity profile": doc.name,
             "Authoritative source": (doc.profile.get("authoritativeSource") or {}).get("name", ""),
             "States": len(doc.states), "Transitions": len(doc.transitions),
             "Explanation": doc.explanation, "Transforms used": doc.transforms_used,
             "Periodic refresh": ("yes" if doc.built and doc.built.refreshed else "no")
             if doc.mapping else "",
             "Tree": doc.tree,
             "Definition (JSON)": json.dumps(doc.mapping, ensure_ascii=False, indent=1)
             if doc.mapping else ""}
            for doc in result.docs]


def settings_rows(result: Result) -> list[dict]:
    data = result.data
    rows = [{"Setting": "Read from", "Value": data.origin},
            {"Setting": "Identity profiles", "Value": ", ".join(doc.name for doc in result.docs)},
            {"Setting": "Workflows read", "Value": _count(data.objects.workflows)},
            {"Setting": "Roles read", "Value": _count(data.objects.roles)},
            {"Setting": "Segments read", "Value": _count(data.objects.segments)},
            {"Setting": "Connector rules read", "Value": _count(data.objects.rules)},
            {"Setting": "Provisioning policies read", "Value": str(len(data.policies))}]
    return rows + [{"Setting": "Note", "Value": note} for note in data.notes]


def _count(found) -> str:
    return "not read" if found is None else str(len(found))


# -- workbook and PDF -----------------------------------------------------------------------------

READ_ME = [
    ("What is this?", "The documentation of the lifecycle states of each identity profile, read from its "
                      "configuration: how an identity goes from one state to another, what each state does, "
                      "and what else uses the states. Nothing was changed in the tenant."),
    ("Lifecycle map", "For each identity profile, its states in lines (from) and columns (to): each cell is "
                      "the transition from one state to the other, with its number and condition. The PDF "
                      "and the HTML page draw the same map."),
    ("How a state is given", "The cloudLifecycleState mapping of the profile computes the state of each "
                             "identity, at each identity refresh. 'How it is given' lists it as rules read "
                             "in order: the first rule whose conditions hold gives the state."),
    ("Transition", "An identity moves from one state to another when a condition of the rules changes: a "
                   "date is reached (Time), or the data read from the source changes (Data). The transitions "
                   "are found by trying every combination of the conditions."),
    ("Any other state", "A state entered from every other state under the same condition (typically when "
                        "the state is copied from the source) is drawn once, from 'Any other state'."),
    ("Not drawn", "A change of the dates themselves (an end date removed for a rehire), a state set by hand "
                  "or with the API, and the decisions of rules (code) are not drawn: they can move an "
                  "identity to any state."),
    ("States", "Each state: when the mapping gives it, the transitions in and out, what it does when an "
               "identity enters it (accounts enabled, disabled or deleted, access profiles granted, all "
               "access removed, who is notified), the workflows that run on it, and how many objects use "
               "it."),
    ("Used by", "What names the lifecycle states: workflows triggered when the lifecycle state changes (with "
                "the states entered or left), workflow steps that set or name a state, role and dimension "
                "criteria, segments, identity attributes computed from it, transforms, provisioning policies "
                "and connector rules. A state is recognised when written as a whole value (between quotes, "
                "or after ':' or '=')."),
    ("Roles", "Each role or dimension whose membership criteria read the lifecycle state, with every state "
              "in which its members get it, profile by profile: always (whatever else they are), or when "
              "they "
              "also meet its other conditions; and the states its criteria leave out. Criteria such as "
              "'lifecycle state is not terminated' select every other state."),
    ("By source", "One line per source, one column per state: what the state does to the accounts of the "
                  "source."),
    ("Mappings", "The cloudLifecycleState mapping of each profile: a plain explanation, the transforms used, "
                 "whether it is refreshed every night (needed for transitions on a date), its tree and its "
                 "definition."),
    ("Checks", "Points worth a look: Warning = probably wrong, Info = good to know."),
    ("Identity state", "Each lifecycle state says whether its identities are active, inactive for a short "
                       "time or inactive for a long time; the map places the states in that order, from left "
                       "to right."),
]
WIDE = {"When", "How", "Definition", "Details", "Explanation", "Given by the mapping when", "Comes from",
        "Leads to", "Accounts", "Access profiles granted", "Description", "Workflows run", "Workflows",
        "Note", "Transforms used", "Value", "Object", "Where"}
SEVERITY_FILLS = {WARNING: "F8CBAD", INFO: "DDEBF7"}
DRIVEN_FILLS = {"Time": "DDEBF7", "Data": "ECEFF1", "Time or data": "E8DAF5"}
ACTION_FILLS = {"Enable": "E2EFDA", "Disable": "FFE0B2", "Delete": "F8CBAD"}


def matrices(result: Result) -> list[maps.Matrix]:
    out = []
    for doc in result.docs:
        notes = [doc.note] if doc.note else []
        if doc.mapping and not doc.transitions and not doc.note:
            notes.append("No transition: the mapping always gives the same value.")
        out.append(maps.Matrix(doc.name, "How the state is given: " + doc.explanation, doc.state_map.order(),
                               doc.transitions, notes))
    return out


def build_dashboard(result: Result, title: str = "") -> dashboard.Dashboard:
    docs = result.docs
    states = [s for doc in docs for s in doc.states]
    enabled = sum(1 for s in states if s.get("enabled"))
    transitions = [t for doc in docs for t in doc.transitions]
    timed = sum(1 for t in transitions if model.TIME in t.kinds)
    warnings = sum(1 for c in result.checks if c["Severity"] == WARNING)
    workflows = {u.object for u in result.uses if u.type in (TRIGGER, SETS, STEP)}
    others = {(u.type, u.object) for u in result.uses if u.type not in (TRIGGER, SETS, STEP)}
    counted = [s.get("identityCount") for s in states if isinstance(s.get("identityCount"), int)]
    kpis = [("Identity profiles", str(len(docs)), dashboard.BLUE),
            ("Lifecycle states", f"{enabled} enabled, {len(states) - enabled} disabled", dashboard.BLUE),
            ("Identities in a state", f"{sum(counted):,}" if counted else "-", dashboard.BLUE),
            ("Transitions", f"{len(transitions)}  ({timed} on a date)", dashboard.BLUE),
            ("Workflows on the states", str(len(workflows)), dashboard.BLUE),
            ("Other objects using them", str(len(others)), dashboard.BLUE),
            ("Warnings", str(warnings), dashboard.RED if warnings else dashboard.GREEN),
            ("Information", str(len(result.checks) - warnings), dashboard.GREY)]
    charts = []
    counts = sorted(((f"{doc.name}: {s.get('technicalName', '')}", s.get("identityCount"))
                     for doc in docs for s in doc.states if isinstance(s.get("identityCount"), int)),
                    key=lambda kv: -kv[1])[:15]
    if counts:
        charts.append(dashboard.Chart("Identities by lifecycle state", "bar", [k for k, _ in counts],
                                      [("Identities", [v for _, v in counts], dashboard.BLUE)]))
    categories = Counter("Disabled" if not s.get("enabled") else state_kind(s) for s in states)
    labels = [label for label in [v[2] for v in maps.IDENTITY_STATES.values()] + ["Disabled"]
              if categories[label]]
    if labels:
        charts.append(dashboard.Chart("Lifecycle states by identity state", "doughnut", labels,
                                      [("States", [categories[x] for x in labels], "")]))
    if transitions:
        names = [doc.name for doc in docs]
        charts.append(dashboard.Chart("Transitions per profile", "stacked", names, [
            (driven, [sum(1 for t in doc.transitions if t.driven_by == driven) for doc in docs], colour)
            for driven, colour in (("Time", dashboard.BLUE), ("Data", "546E7A"),
                                   ("Time or data", "8E24AA"))]))
    by_type = Counter(u.type for u in result.uses)
    if by_type:
        kinds = [k for k in USAGE_ORDER if by_type[k]]
        charts.append(dashboard.Chart("What uses the lifecycle states", "bar", kinds,
                                      [("Objects", [by_type[k] for k in kinds], "00897B")]))
    states_table, decisions, roles = state_rows(result), decision_rows(result), role_rows(result)
    by_source = lifecycle.source_rows([doc.profile for doc in docs], result.data.states)
    transition_table = transition_rows(result)
    tables = [dashboard.Table("States", states_table, wide=WIDE, red_yes={"Remove all access"}),
              dashboard.Table("How it is given", decisions, wide=WIDE,
                              text_colours={"Applies": {"never": "grey"}, "Is a state": {"no": "red"}}),
              dashboard.Table("Transitions", transition_table, wide=WIDE, fills={"Driven by": DRIVEN_FILLS}),
              dashboard.Table("Used by", result.usages, wide=WIDE),
              dashboard.Table("Roles", roles, wide=WIDE | {"Gets it in", "With its other conditions in",
                                                           "Left out",
                                                           "Criteria", "Identity profiles"},
                              fills={"Enabled": {"no": "ECEFF1"}}),
              dashboard.Table("By source", by_source, fills={column: ACTION_FILLS for column in
                                                             (by_source or [{}])[0]}),
              dashboard.Table("Mappings", mapping_table(result), wide=WIDE | {"Definition (JSON)"},
                              mono={"Tree"}),
              dashboard.Table("Checks", result.checks, wide=WIDE, fills={"Severity": SEVERITY_FILLS}),
              dashboard.Table("Settings", settings_rows(result), wide=WIDE)]
    sections = []
    for doc in docs:
        rows = [r for r in transition_table if r["Identity profile"] == doc.name]
        sections.append(dashboard.Section(
            f"{doc.name}: lifecycle map", rows, ["#", "From", "To", "Driven by", "When", "Workflows run"],
            figure=_figure(doc) if doc.state_map.nodes else None,
            note="How the state is given: " + doc.explanation + (f" {doc.note}" if doc.note else "")))
        sections.append(dashboard.Section(
            f"{doc.name}: how the lifecycle state is given",
            [r for r in decisions if r["Identity profile"] == doc.name],
            ["#", "When", "Lifecycle state", "Applies"]))
        sections.append(dashboard.Section(
            f"{doc.name}: what each state does",
            [r for r in states_table if r["Identity profile"] == doc.name],
            ["Lifecycle state", "Identity state", "Identities", "Accounts", "Access profiles granted",
             "Remove all access", "Notified"]))
    sections.append(dashboard.Section("Where the lifecycle states are used", result.usages,
                                      ["Identity profile", "Lifecycle state", "Type", "Object", "How"]))
    if roles:
        sections.append(dashboard.Section("Roles and the lifecycle states", roles, ROLE_TABLE,
                                          note="Every state in which the members of each role get it: "
                                               "always, "
                                               "or when they also meet its other conditions."))
    sections.append(dashboard.Section("Points to check", result.checks,
                                      ["Severity", "Identity profile", "Where", "Check", "Details"]))
    return dashboard.Dashboard(
        title or "Lifecycle states", dashboard.subtitle(result.data.origin), kpis, charts, tables, sections,
        READ_ME, colours={"Active": maps.IDENTITY_STATES["ACTIVE"][1],
                          "Inactive, short term": maps.IDENTITY_STATES["INACTIVE_SHORT_TERM"][1],
                          "Inactive, long term": maps.IDENTITY_STATES["INACTIVE_LONG_TERM"][1],
                          "No identity state": maps.IDENTITY_STATES[""][1], "Disabled": dashboard.GREY},
        wide_pdf={"When", "How", "Details", "Accounts", "Access profiles granted", "Object", "Workflows run",
                  "Gets it in", "With its other conditions in", "Left out", "Criteria"},
        alert=lambda row: row.get("Severity") == WARNING,
        sheets=[dashboard.Sheet("Lifecycle map", lambda book, sheet: maps.write_matrix_sheet(
            book, sheet, matrices(result)))])


def _figure(doc: ProfileDoc):
    def draw(width: float, height: float):
        return maps.drawing(doc.state_map, width, height)
    return draw


def write_xlsx(path: str, result: Result, title: str = "") -> str:
    return dashboard.write_xlsx(build_dashboard(result, title), path)


def write_pdf(path: str, result: Result, title: str = "", max_rows: int = 500) -> str:
    return dashboard.write_pdf(build_dashboard(result, title), path, max_rows)


# -- Word -----------------------------------------------------------------------------------------

DOCX_INTRODUCTION = (
    "This document describes the lifecycle states of each identity profile, as configured in the tenant "
    "when it was generated: how an identity moves from one state to another, what each state does to its "
    "accounts and access, which roles its identities get, and what else in the configuration depends on the "
    "states. It was rebuilt from the configuration by isc-reporter; nothing was changed in the tenant. Each "
    "chapter starts in plain words, with what needs a review; the technical details (transforms, "
    "definitions) "
    "come last.")
DOCX_READING = [
    ("The lifecycle map", "one box per state, from left to right in the order of the identity states (none, "
                          "active, inactive for a short time, inactive for a long time), and one numbered "
                          "arrow per transition. The table below the map gives the condition of each "
                          "number."),
    ("Time and data", "a transition on a date happens at the first identity refresh after the date (the "
                      "mapping must be refreshed every night); a transition on data happens when the value "
                      "read from the source changes, at the next aggregation."),
    ("How the state is given", "the cloudLifecycleState mapping of the profile, as rules read in order: the "
                               "first whose conditions hold gives the state."),
    ("Roles", "a role whose criteria read the lifecycle state is given in some states and not in others, "
              "often several: 'lifecycle state is not terminated' selects every other state. Always: every "
              "identity in the state gets the role. With its other conditions: only those that also meet the "
              "rest of its criteria (a department, for example)."),
    ("Not drawn", "a change of the dates themselves (an end date removed for a rehire), a state set by hand "
                  "or with the API, and the decisions of rules (code): they can move an identity to any "
                  "state."),
    ("Colours", "red: a warning, probably wrong; blue: information; green: good news or enabled; grey: "
                "disabled or not set."),
]
ROLE_TABLE = ["Role", "Enabled", "Gets it in", "With its other conditions in", "Left out", "Criteria"]
ROLE_WIDTHS = [2, 0.8, 2.4, 2.4, 2, 3.4]


def _plural(count: int, noun: str, plural: str = "") -> str:
    return f"{count} {noun if count == 1 else plural or noun + 's'}"


def write_docx(path: str, result: Result, title: str = "") -> str:
    """The documentation as a Word document: what needs a review first, then a chapter per identity
    profile (its map, how the state is given, each state with the roles its identities get, what uses the
    states, the points to check, then its technical details), the roles that depend on the states, and what
    is shared by the profiles."""
    from isc_reporter import word

    data = result.data
    document = word.Document(title or "Lifecycle states", dashboard.subtitle(data.origin))
    _docx_glance(document, result)
    document.contents()
    document.heading("About this document", 1)
    document.paragraph(DOCX_INTRODUCTION)
    for term, text in DOCX_READING:
        document.bullet(word.Run(term + ": ", bold=True), text)
    document.heading("Identity profiles", 2)
    document.table(["Identity profile", "Authoritative source", "Identities", "States", "Transitions",
                    "How the state is given", "Warnings"],
                   [[doc.name, (doc.profile.get("authoritativeSource") or {}).get("name", ""),
                     _count_text(doc.profile.get("identityCount")),
                     len(doc.states), f"{len(doc.transitions)} ({_timed(doc)} on a date)", doc.explanation,
                     sum(1 for c in doc.checks if c[0] == WARNING)] for doc in result.docs],
                   [2, 1.6, 1, 0.8, 1.2, 4, 0.9], alert={"Warnings"})
    states_table, decisions = state_rows(result), decision_rows(result)
    for doc in result.docs:
        _docx_profile(document, doc, result, states_table, decisions)
    roles = role_rows(result)
    if roles:
        _docx_roles(document, result, roles)
    shared = [c for c in result.checks if c["Identity profile"] == ALL_PROFILES]
    document.heading("Across the profiles", 1)
    if shared:
        document.heading("Points to check", 2)
        document.table(["Severity", "Where", "Check", "Details"],
                       [[c["Severity"], c["Where"], c["Check"], c["Details"]] for c in shared],
                       [0.9, 2.2, 2.2, 6], fills={"Severity": word.SEVERITY})
    document.heading("What was read", 2)
    document.properties([(row["Setting"], row["Value"]) for row in settings_rows(result)])
    return document.save(path)


def _docx_glance(document, result: Result) -> None:
    """The box on the first page: the figures, and the warnings."""
    from isc_reporter import word

    docs = result.docs
    states = [s for doc in docs for s in doc.states]
    enabled = sum(1 for s in states if s.get("enabled"))
    transitions = [t for doc in docs for t in doc.transitions]
    timed = sum(1 for t in transitions if model.TIME in t.kinds)
    roles = {(u.type, u.object) for u in result.uses if u.type in (ROLE, DIMENSION)}
    others = {(u.type, u.object) for u in result.uses if u.type not in (ROLE, DIMENSION)}
    warnings = [c for c in result.checks if c["Severity"] == WARNING]
    figures = (f"{_plural(len(docs), 'identity profile')} with {_plural(len(states), 'lifecycle state')} "
               f"({enabled} enabled), and {_plural(len(transitions), 'transition')} between them "
               f"({timed} when a date is reached, {len(transitions) - timed} when source data changes). "
               f"{_plural(len(roles), 'role')} and {_plural(len(others), 'other object')} depend on the "
               "states.")
    bullets = [[word.Run(c["Check"] + ". ", bold=True), c["Details"],
                word.Run(f" ({', '.join(p for p in (c['Identity profile'], c['Where']) if p)})",
                         colour=word.MUTED)]
               for c in warnings[:6]]
    notes = [f"And {len(warnings) - 6} more warning(s)."] if len(warnings) > 6 else []
    notes.append("Each chapter starts with what needs a review in that identity profile.")
    document.callout("At a glance: " + (_plural(len(warnings), "warning") + " to review" if warnings
                                        else "nothing needs a review"),
                     [figures], bullets, tone="warn" if warnings else "ok", notes=notes)


def _timed(doc: ProfileDoc) -> int:
    return sum(model.TIME in t.kinds for t in doc.transitions)


def _count_text(value) -> str:
    return f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else ""


def _docx_profile(document, doc: ProfileDoc, result: Result, states_table: list[dict],
                  decisions: list[dict]) -> None:
    from isc_reporter import word

    document.heading(doc.name, 1)
    source = (doc.profile.get("authoritativeSource") or {}).get("name", "")
    roles = role_rows(result, doc.name)
    timed = _timed(doc)
    if doc.states:
        summary = (f"The identities of this profile{f', created from {source},' if source else ''} go "
                   f"through {_plural(len(doc.states), 'lifecycle state')}: "
                   f"{', '.join(str(s.get('name')) for s in doc.states)}. ")
    else:
        summary = "This profile has no lifecycle state. "
    if doc.transitions:
        summary += (f"{_plural(len(doc.transitions), 'transition')} move them from one to another: {timed} "
                    f"when a date is reached, {len(doc.transitions) - timed} when data from the source "
                    "changes. ")
    if roles:
        summary += f"{_plural(len(roles), 'role')} depend on these states."
    document.paragraph(word.Run("In short. ", bold=True), summary.strip())
    document.paragraph(word.Run("How the state is given. ", bold=True), doc.explanation)
    document.review([(check, f"{details} ({where})" if where else details)
                     for severity, where, check, details in doc.checks if severity == WARNING],
                    sum(1 for c in doc.checks if c[0] != WARNING))
    refreshed = ""
    if doc.built:
        refreshed = ("yes" if doc.built.refreshed else
                     "no: dates are compared with today only when the identity changes")
    document.properties([
        ("Authoritative source", source), ("Identities", _count_text(doc.profile.get("identityCount"))),
        ("Lifecycle states", ", ".join(f"{s.get('name')} ({s.get('technicalName')})" for s in doc.states)),
        ("Refreshed every night", refreshed), ("Note", doc.note)],
        tones={"Refreshed every night": "ok" if refreshed == "yes" else "amber"} if refreshed else None)
    document.heading("Lifecycle map", 2)
    if doc.state_map.nodes:
        width, height = maps.picture_size(doc.state_map)
        document.picture(maps.picture(doc.state_map), "emf", width, height,
                         f"Lifecycle map of the identity profile {doc.name}")
    if doc.transitions:
        document.table(["#", "From", "To", "Driven by", "When", "Workflows run"],
                       [[t.number, doc.label(t.source), doc.label(t.target), t.driven_by, t.when,
                         "\n".join(t.workflows)] for t in doc.transitions],
                       [0.4, 1.6, 1.6, 1.1, 5, 2], fills={"Driven by": DRIVEN_FILLS})
    else:
        document.paragraph("No transition: " + ("the mapping always gives the same state." if doc.mapping
                                                 else "the profile does not compute the lifecycle state."),
                           style="Note")
    document.heading("How the lifecycle state is given", 2)
    rules = [r for r in decisions if r["Identity profile"] == doc.name]
    if rules:
        document.paragraph("The rules are read in order: the first whose conditions hold gives the state.",
                           keep_next=True)
        document.table(["#", "When", "Lifecycle state", "Applies"],
                       [[r["#"], r["When"], r["Lifecycle state"], r["Applies"]] for r in rules],
                       [0.4, 6, 2.4, 2])
    else:
        document.paragraph(doc.explanation, style="Note")
    document.heading("The lifecycle states", 2)
    uses_of = defaultdict(list)
    for use in result.usages:
        if use["Identity profile"] == doc.name and use["Type"] not in (ROLE, DIMENSION):
            uses_of[use["Lifecycle state"]].append(use)
    for row in (r for r in states_table if r["Identity profile"] == doc.name):
        document.heading(f"{row['Lifecycle state']} ({row['Technical name']})", 3)
        document.properties([
            ("Enabled", row["Enabled"]), ("Identity state", row["Identity state"]),
            ("Identities", _count_text(row["Identities"])), ("Description", row["Description"]),
            ("Given by the mapping when", row["Given by the mapping when"]),
            ("Comes from", row["Comes from"]), ("Leads to", row["Leads to"]),
            ("Accounts when an identity enters it", row["Accounts"] or "no account action"),
            ("Access profiles granted", row["Access profiles granted"]),
            ("Removes all access", row["Remove all access"]), ("Notified", row["Notified"]),
            ("Roles its identities get", "\n".join(roles_of_state(result, doc.name, row["Technical name"]))),
            ("Workflows on its transitions", row["Workflows"]),
            ("Other objects that use it", "\n".join(f"{u['Type']} {u['Object']}: {u['How']}"
                                                    for u in uses_of.get(row["Technical name"], [])))],
            tones={"Enabled": word.YES_NO.get(row["Enabled"], ""),
                   "Removes all access": "amber" if row["Remove all access"] == "yes" else ""})
    if roles:
        document.heading("Roles that depend on these states", 2)
        document.table(ROLE_TABLE, [[r[c] for c in ROLE_TABLE] for r in roles], ROLE_WIDTHS,
                       fills={"Enabled": word.YES_NO})
    document.heading("Where the states are used", 2)
    used = [u for u in result.usages if u["Identity profile"] in (doc.name, ALL_PROFILES)]
    if used:
        document.table(["Lifecycle state", "Type", "Object", "How", "Where"],
                       [[u["Lifecycle state"], u["Type"], u["Object"] + (" (disabled)" if u["Enabled"] == "no"
                                                                          else ""), u["How"], u["Where"]]
                        for u in used], [1.4, 1.5, 2.2, 4, 2], mono={"Lifecycle state"})
    else:
        document.paragraph("Nothing else in the configuration read names these lifecycle states.",
                           style="Note")
    document.heading("Points to check", 2)
    if doc.checks:
        document.table(["Severity", "Where", "Check", "Details"],
                       [list(check) for check in sorted(doc.checks, key=lambda c: c[0] != WARNING)],
                       [0.9, 1.8, 2.4, 6], fills={"Severity": word.SEVERITY})
    else:
        document.paragraph("Nothing to check.", style="Note")
    if doc.tree or doc.mapping or doc.transforms_used:
        document.heading("Technical details", 2)
        document.properties([("Transforms used", doc.transforms_used)])
        if doc.tree:
            document.code(doc.tree, "How the mapping computes the state (transform tree)")
        if doc.mapping:
            document.code(json.dumps(doc.mapping, ensure_ascii=False, indent=2),
                          "The cloudLifecycleState mapping, as defined in the identity profile (JSON)")


def _docx_roles(document, result: Result, roles: list[dict]) -> None:
    from isc_reporter import word

    document.heading("Roles and the lifecycle states", 1)
    selected = [{state for state, outcome in use.match.items() if outcome in (ALWAYS, WITH_OTHERS)}
                for use in result.uses if use.type in (ROLE, DIMENSION)]
    several = sum(1 for states in selected if len(states) > 1)
    dimensions = sum(1 for r in roles if r["Type"] == DIMENSION)
    counted = _plural(len(roles) - dimensions, "role") + (
        f" and {_plural(dimensions, 'dimension')}" if dimensions else "")
    document.paragraph(word.Run("In short. ", bold=True),
                       f"{counted} read the lifecycle state in their membership criteria; {several} of them "
                       "are given in more than one state. A role is given automatically to the identities "
                       "that meet its criteria, and taken back from those that no longer do: when an "
                       "identity changes state, it can gain or lose these roles and their access.")
    document.table(["Role", "Type", "Enabled", "Identity profiles", "Gets it in",
                    "With its other conditions in",
                    "Left out", "Criteria"],
                   [[r["Role"], r["Type"], r["Enabled"], r["Identity profiles"], r["Gets it in"],
                     r["With its other conditions in"], r["Left out"], r["Criteria"]] for r in roles],
                   [1.8, 0.9, 0.8, 1.4, 2.2, 2.2, 1.8, 3], fills={"Enabled": word.YES_NO})
    document.heading("Technical details", 2)
    document.table(["Role", "Criteria as written in the tenant"],
                   [[r["Role"], r["Definition"]] for r in roles],
                   [2.2, 8], mono={"Criteria as written in the tenant"})


# -- HTML -----------------------------------------------------------------------------------------


def page_data(result: Result, title: str = "") -> dict:
    states_table = state_rows(result)
    decisions = decision_rows(result)
    profiles = []
    for doc in result.docs:
        state_map = doc.state_map
        nodes = [{"id": n.id, "label": n.label, "technical": n.technical, "lines": n.lines, "kind": n.kind,
                  "band": n.band, "corner": n.corner, "x": n.x, "y": n.y, "w": n.w, "h": n.h}
                 for n in state_map.nodes]
        edges = [{"n": e.number, "from": e.source, "to": e.target, "style": e.style, "when": e.when,
                  "d": maps.path_data(e), "arrow": " ".join(f"{x:g},{y:g}" for x, y in e.arrow),
                  "lx": e.label[0], "ly": e.label[1]} for e in state_map.edges]
        transitions = [{"n": t.number, "from": t.source, "to": t.target, "fromLabel": doc.label(t.source),
                        "toLabel": doc.label(t.target), "driven": t.driven_by, "when": t.when,
                        "workflows": t.workflows} for t in doc.transitions]
        states = {}
        by_name = {s.get("technicalName"): s for s in doc.states}
        for row in (r for r in states_table if r["Identity profile"] == doc.name):
            state = by_name.get(row["Technical name"], {})
            states[row["Technical name"]] = {
                "name": row["Lifecycle state"], "technical": row["Technical name"], "enabled": row["Enabled"],
                "identityState": row["Identity state"], "identities": row["Identities"],
                "description": row["Description"], "given": row["Given by the mapping when"],
                "accounts": row["Accounts"], "access": row["Access profiles granted"],
                "removeAll": row["Remove all access"], "notified": row["Notified"],
                "roles": roles_of_state(result, doc.name, row["Technical name"]),
                "bySource": [f"{source}: {verb}" for source, verb in
                             lifecycle.per_source(state, result.data.states.sources).items()]}
        profiles.append({
            "name": doc.name, "priority": doc.profile.get("priority"),
            "source": (doc.profile.get("authoritativeSource") or {}).get("name", ""),
            "identities": doc.profile.get("identityCount"),
            "mapping": {"explanation": doc.explanation, "transforms": doc.transforms_used, "tree": doc.tree,
                        "refresh": (doc.built.refreshed if doc.built else None), "note": doc.note,
                        "definition": json.dumps(doc.mapping, ensure_ascii=False, indent=2)
                        if doc.mapping else ""},
            "rules": [{"n": r["#"], "when": r["When"], "label": r["Lifecycle state"],
                       "isState": r["Is a state"], "applies": r["Applies"], "note": r["Note"]}
                      for r in decisions if r["Identity profile"] == doc.name],
            "map": {"width": state_map.width, "height": state_map.height, "nodes": nodes, "edges": edges},
            "states": states, "transitions": transitions,
            "usages": [{"state": u["Lifecycle state"], "type": u["Type"], "object": u["Object"],
                        "enabled": u["Enabled"], "how": u["How"], "where": u["Where"],
                        "profile": u["Identity profile"]}
                       for u in result.usages if u["Identity profile"] in (doc.name, ALL_PROFILES)],
            "roles": [{"role": r["Role"], "type": r["Type"], "enabled": r["Enabled"],
                       "always": r["Gets it in"],
                       "withOthers": r["With its other conditions in"], "leftOut": r["Left out"],
                       "criteria": r["Criteria"], "definition": r["Definition"]}
                      for r in role_rows(result, doc.name)],
            "checks": [{"severity": c["Severity"], "where": c["Where"], "check": c["Check"],
                        "details": c["Details"]}
                       for c in result.checks if c["Identity profile"] in (doc.name, ALL_PROFILES)]})
    return {"title": title or "Lifecycle states", "subtitle": dashboard.subtitle(result.data.origin),
            "profiles": profiles,
            "identityStates": [{"label": label, "colour": colour} for _, colour, label in
                               sorted(maps.IDENTITY_STATES.values())] +
                              [{"label": "Not a state of the profile", "colour": maps.GHOST_COLOUR}],
            "edgeStyles": {"time": ["When a date is reached", maps.EDGE_COLOURS["time"]],
                           "data": ["When source data changes", maps.EDGE_COLOURS["data"]],
                           "both": ["Either", maps.EDGE_COLOURS["both"]],
                           "ghost": ["To a value that is not a state", maps.EDGE_COLOURS["ghost"]]}}


def render(data: dict) -> str:
    """The page with *data* embedded (see :func:`isc_reporter.html_page.render`)."""
    return html_page.render(TEMPLATE, data, data.get("title", ""))


def write_html(path: str, result: Result, title: str = "") -> str:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render(page_data(result, title)))
    return path

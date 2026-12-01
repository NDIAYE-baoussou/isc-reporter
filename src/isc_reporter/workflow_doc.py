"""Documentation of the workflows, rebuilt from their configuration.

For each workflow: what starts it (its trigger in plain words, with its filter or schedule), its steps in
order as a flow map from the trigger to the end, each step in plain words with its inputs (a reference
such as ``$.getIdentity.attributes.department`` reads "attributes.department of step 'Get Identity'"),
the data it reads, what it changes or sends (accounts, access, emails, calls to other systems, forms),
the objects it names (sources, roles, access profiles, lifecycle states, forms, governance groups...)
and whether they exist, its recent runs, and checks: steps that are missing or never reached,
conditions without a default branch, a trigger that runs on every change of every identity, calls in
clear text, secrets in URLs, missing objects, failures. A map of all the workflows shows what starts them
and what they act on.

Secrets (passwords, tokens, client secrets, authorization headers, keys in URLs) are hidden before
anything is analysed: no output shows them. Changes nothing.
"""

from __future__ import annotations

import copy
import html
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from isc_reporter import dashboard, diagram, html_page, source_status
from isc_reporter.errors import UsageError
from isc_reporter.identity_profiles import INFO, WARNING

log = logging.getLogger("isc_reporter")

# How a workflow starts.
EVENT, SCHEDULED, EXTERNAL, OTHER = "event", "scheduled", "external", "other"
STARTS = {EVENT: ("1E88E5", "Started by an event"), SCHEDULED: ("8E24AA", "Scheduled"),
          EXTERNAL: ("6D4C41", "Started from outside (API)"), OTHER: ("90A4AE", "No trigger, or another one")}

# What a step does.
TRIGGER, READ, CHANGE, NOTIFY, CALL, HUMAN = "trigger", "read", "change", "notify", "call", "human"
CONDITION, LOOP, CONTROL, SUCCESS, FAILURE, MISSING = "condition", "loop", "control", "success", "failure", \
    "missing"
KINDS = {TRIGGER: ("263238", "Trigger"), READ: ("00897B", "Reads data"),
         CHANGE: ("1E88E5", "Changes the tenant"),
         NOTIFY: ("8E24AA", "Sends a message"), CALL: ("6D4C41", "Calls another system"),
         HUMAN: ("F9A825", "Asks someone"), CONDITION: ("546E7A", "Condition"), LOOP: ("5E35B1", "Loop"),
         CONTROL: ("90A4AE", "Variable, wait..."), SUCCESS: ("43A047", "Ends: success"),
         FAILURE: ("E53935", "Ends: failure"), MISSING: ("D81B60", "Step not found")}
ACTS = (CHANGE, NOTIFY, CALL, HUMAN)                 # the steps that act on something
END_FILLS = {SUCCESS: "E8F5E9", FAILURE: "FFEBEE", MISSING: "FCE4EC"}
EDGE_COLOURS = {"start": "263238", "next": "78909C", "branch": "1E88E5", "otherwise": "90A4AE",
                "loop": "5E35B1", "trigger": "263238", CHANGE: "1E88E5", NOTIFY: "8E24AA", CALL: "6D4C41",
                HUMAN: "F9A825"}
STEP_BOX, END_BOX, WORKFLOW_BOX, TARGET_BOX = (232.0, 58.0), (232.0, 44.0), (214.0, 60.0), (200.0, 52.0)

# The objects a workflow can name.
SOURCE, ROLE, ACCESS_PROFILE, GROUP, FORM = "Source", "Role", "Access profile", "Governance group", "Form"
PROFILE, STATE, WORKFLOW, RULE = "Identity profile", "Lifecycle state", "Workflow", "Connector rule"
ATTRIBUTE, IDENTITY = "Identity attribute", "Identity"
TYPE_ORDER = (SOURCE, ATTRIBUTE, PROFILE, STATE, ROLE, ACCESS_PROFILE, GROUP, FORM, WORKFLOW, RULE, IDENTITY)
#: Keys whose value is the id of an object (in lower case, without ``.$``).
ID_KEYS = {"sourceid": SOURCE, "sourceids": SOURCE, "accessprofileid": ACCESS_PROFILE,
           "accessprofileids": ACCESS_PROFILE, "roleid": ROLE, "roleids": ROLE, "formdefinitionid": FORM,
           "formid": FORM, "governancegroupid": GROUP, "workgroupid": GROUP, "lifecyclestateid": STATE,
           "identityprofileid": PROFILE, "workflowid": WORKFLOW, "recipientid": IDENTITY,
           "recipientids": IDENTITY, "identityid": IDENTITY, "ownerid": IDENTITY, "approverid": IDENTITY,
           "approverids": IDENTITY, "requestedfor": IDENTITY, "requestforid": IDENTITY}

#: Names of the actions whose id reads badly; the others are named from their id (or the workflow library).
ACTIONS = {"sp:http": "HTTP request", "sp:access:manage": "Manage access", "sp:send-email": "Send email",
           "sp:manage-account": "Manage accounts", "sp:interactive-form": "Form", "sp:sleep": "Wait",
           "sp:create-campaign": "Create certification campaign"}
COMPARATORS = {"StringEquals": "is", "StringNotEquals": "is not", "StringContains": "contains",
               "StringStartsWith": "starts with", "StringEndsWith": "ends with", "NumericEquals": "=",
               "NumericNotEquals": "≠", "NumericGreaterThan": ">", "NumericGreaterThanEquals": "≥",
               "NumericLessThan": "<", "NumericLessThanEquals": "≤", "BooleanEquals": "is",
               "TimestampEquals": "is", "TimestampGreaterThan": "is after",
               "TimestampGreaterThanEquals": "is on or after", "TimestampLessThan": "is before",
               "TimestampLessThanEquals": "is on or before", "IsNull": "is empty",
               "IsNotNull": "is not empty",
               "IsPresent": "is present", "IsNotPresent": "is not present"}
RUNS = 20                                      # recent runs read per workflow
SECRET_PARAM = re.compile(r"token|key|secret|pass|pwd|sig|signature|code|auth|session", re.I)
EXTRA_SECRET = re.compile(r"api[-_ ]?key|cookie|signature|bearer", re.I)
JSONPATH = re.compile(r"\$\.([A-Za-z_]\w*)((?:\.[\w-]+|\[[^\]\[]*\])*)")
FILTER_NAME = re.compile(r"@\.attribute\s*==\s*['\"]([^'\"]+)['\"]")
FILTER_SOURCE = re.compile(r"source\.name\s*==\s*['\"]([^'\"]+)['\"]")
FILTER_STATE = re.compile(r"@\.(?:newValue|oldValue)\s*==\s*['\"]([^'\"]+)['\"]")


# -- reading --------------------------------------------------------------------------------------


@dataclass
class WorkflowDocData:
    workflows: list[dict]                       # every workflow read; those documented are chosen
    chosen: list[str]                           # ids (or names) of the workflows documented
    names: dict[str, tuple[str, str]] = field(default_factory=dict)    # id -> (type, name)
    named: dict[str, set] = field(default_factory=dict)                # type -> names (lower case)
    read: set = field(default_factory=set)      # the types read: a reference to another type is not checked
    library: dict[str, tuple[str, str]] = field(default_factory=dict)  # action/trigger id -> (name, text)
    executions: dict[str, list[dict]] | None = None                     # workflow id -> runs; None: not read
    origin: str = ""
    notes: list[str] = field(default_factory=list)


def key(workflow: dict) -> str:
    return str(workflow.get("id") or workflow.get("name") or "")


def catalogue(sources=None, roles=None, access_profiles=None, groups=None, forms=None, profiles=None,
              states=None, workflows=None, rules=None, attributes=None):
    """``(names, named, read)`` of :class:`WorkflowDocData` from the objects read (None: not read).
    *states* is identity profile id -> its lifecycle states."""
    names: dict[str, tuple[str, str]] = {}
    named: dict[str, set] = defaultdict(set)
    read: set = set()
    profile_names = {str(p.get("id") or ""): str(p.get("name") or "") for p in _dicts(profiles)}
    for kind, found in ((SOURCE, sources), (ROLE, roles), (ACCESS_PROFILE, access_profiles), (GROUP, groups),
                        (FORM, forms), (PROFILE, profiles), (WORKFLOW, workflows), (RULE, rules),
                        (ATTRIBUTE, attributes)):
        if found is None:
            continue
        read.add(kind)
        for obj in _dicts(found):
            name = str(obj.get("name") or obj.get("displayName") or "")
            if obj.get("id") not in (None, ""):
                names[str(obj["id"])] = (kind, name)
            if name:
                named[kind].add(name.lower())
    if states is not None:
        read.add(STATE)
        for profile, found in states.items():
            for state in _dicts(found):
                technical = str(state.get("technicalName") or state.get("name") or "")
                if state.get("id"):
                    names[str(state["id"])] = (STATE, f"{technical} ({profile_names.get(profile, profile)})")
                named[STATE].add(technical.lower())
    return names, dict(named), read


def fetch(isc, patterns: list[str] | None = None) -> WorkflowDocData:
    """Everything from the tenant. What cannot be read is noted, and the report goes on."""
    from isc_reporter import lifecycle, snapshot
    from isc_reporter.api import call_json, error_message, list_json

    workflows = [w for w in snapshot._list(isc, snapshot.KINDS["workflows"]) if isinstance(w, dict)]
    chosen, unmatched = source_status.select(workflows, patterns)
    for pattern in unmatched:
        log.warning("--workflow %s matches no workflow", pattern)
    if not chosen:
        raise UsageError("no workflow matches --workflow" if patterns else "no workflow to document")
    log.info("Workflows: %d read, %d to document", len(workflows), len(chosen))
    notes: list[str] = []
    library: dict[str, tuple[str, str]] = {}
    for method, what in (("list_workflow_library_actions_v1", "actions"),
                         ("list_workflow_library_triggers_v1", "triggers"),
                         ("list_workflow_library_operators_v1", "operators")):
        try:
            call = getattr(isc.workflows, method + "_without_preload_content")
            items = (call_json(call) if what == "operators" else list_json(call)) or []
            library.update({str(i["id"]): (str(i.get("name") or ""), str(i.get("description") or ""))
                            for i in items if isinstance(i, dict) and i.get("id")})
        except Exception as exc:
            notes.append(f"Workflow library ({what}) not read ({error_message(exc)}): they are named from "
                         "their ids.")

    def objects(kind: str):
        try:
            return [o for o in snapshot._list(isc, snapshot.KINDS[kind]) if isinstance(o, dict)]
        except Exception as exc:
            notes.append(f"{snapshot.KINDS[kind].label} not read ({error_message(exc)}): the workflows that "
                         "name them are not checked.")
            return None

    found = {kind: objects(kind) for kind in ("sources", "roles", "access-profiles", "governance-groups",
                                              "connector-rules", "identity-attributes", "identity-profiles")}
    forms = None
    try:
        forms = _forms(isc)
    except Exception as exc:
        notes.append(f"Forms not read ({error_message(exc)}): the workflows that name them are not checked.")
    states = None
    if found["identity-profiles"] is not None:
        every = lifecycle.fetch(isc, found["identity-profiles"])
        states, notes = every.states, notes + every.notes
    names, named, read = catalogue(found["sources"], found["roles"], found["access-profiles"],
                                   found["governance-groups"], forms, found["identity-profiles"], states,
                                   workflows, found["connector-rules"], found["identity-attributes"])
    executions: dict[str, list[dict]] | None = {}
    for workflow in chosen:
        try:
            runs = call_json(isc.workflows.get_workflow_executions_v1_without_preload_content,
                             id=str(workflow.get("id", "")), limit=RUNS) or []
            executions[key(workflow)] = [r for r in runs if isinstance(r, dict)]
        except Exception as exc:
            notes.append(f"Runs not read ({error_message(exc)}).")
            if getattr(exc, "status", None) in (401, 403):
                executions = None
                break
    log.info("Workflow library: %d action(s) and trigger(s); %d object(s) named", len(library), len(names))
    return WorkflowDocData(workflows, [key(w) for w in chosen], names, named, read, library, executions,
                           isc.base_url, notes)


def _forms(isc) -> list[dict]:
    from isc_reporter.api import call_json

    out, offset = [], 0
    while True:
        page = call_json(isc.custom_forms.search_form_definitions_by_tenant_v1_without_preload_content,
                         limit=100, offset=offset) or {}
        results = page.get("results") if isinstance(page, dict) else page
        results = [r for r in results or [] if isinstance(r, dict)]
        out += results
        if len(results) < 100:
            return out
        offset += 100


def load_files(paths: list[str], patterns: list[str] | None = None) -> WorkflowDocData:
    """The same from exported files or a snapshot, without the runs and the workflow library."""
    import os

    from isc_reporter import criteria, lifecycle
    from isc_reporter.identity_profiles import iter_objects
    from isc_reporter.source_usage import _kind

    for path in paths:
        if not os.path.exists(path):
            raise UsageError(f"'{path}' does not exist")
    found: dict[str, list[dict]] = defaultdict(list)
    for obj in iter_objects(paths):
        if "identityAttributeConfig" in obj:
            found["profiles"].append(obj)
        elif "connector" in obj or "connectorAttributes" in obj or "connectorName" in obj:
            found["sources"].append(obj)
        elif obj.get("name") and "standard" in obj and "system" in obj:
            found["attributes"].append(obj)
        else:
            kind = _kind(obj)
            if kind:
                found[kind].append(obj)
    workflows = found["workflows"]
    chosen, unmatched = source_status.select(workflows, patterns)
    for pattern in unmatched:
        log.warning("--workflow %s matches no workflow", pattern)
    if not chosen:
        raise UsageError("no workflow matches --workflow" if patterns else "no workflow found in the given "
                                                                           "files")
    loaded = criteria.load_files(paths)
    states = lifecycle.from_files(found["profiles"], paths).states if found["profiles"] else None

    def given(kind: str):
        return found[kind] or None

    names, named, read = catalogue(given("sources"), loaded.roles, given("access_profiles"), None, None,
                                   given("profiles"), states, workflows, given("rules"), given("attributes"))
    notes = ["The runs and the workflow library are not in exported files: run on the tenant to see the "
             "runs, and the names the tenant gives to actions and triggers."]
    for label, kind in (("Sources", SOURCE), ("Roles", ROLE), ("Access profiles", ACCESS_PROFILE),
                        ("Identity profiles and lifecycle states", PROFILE)):
        if kind not in read:
            notes.append(f"{label} not in the exported files: the workflows that name them are not checked.")
    origin = ", ".join(str(path).rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1] for path in paths)
    return WorkflowDocData(workflows, [key(w) for w in chosen], names, named, read, {}, None, origin, notes)


# -- words ----------------------------------------------------------------------------------------


def humanize(identifier) -> str:
    """``sp:send-email`` -> "Send email", ``idn:identity-attributes-changed`` -> "Identity attributes
    changed"."""
    text = re.sub(r"^[a-z]+:", "", str(identifier or ""))
    words = [w for w in re.split(r"[-_:.\s]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)) if w]
    if not words:
        return str(identifier or "")
    sentence = " ".join(words).lower()
    sentence = re.sub(r"\b(http|api|url|id|sod|va|oauth)\b", lambda m: m.group(1).upper(), sentence)
    return sentence[:1].upper() + sentence[1:]


def step_key(name: str) -> str:
    """How the steps after it read the output of a step: ``Get Identity`` -> ``getIdentity``."""
    words = re.findall(r"[A-Za-z0-9]+", str(name))
    if not words:
        return str(name)
    return words[0][:1].lower() + words[0][1:] + "".join(w[:1].upper() + w[1:] for w in words[1:])


def path_text(text: str, keys: dict[str, str]) -> str:
    """The JSONPath references of *text* in words: ``$.trigger.identity.id`` -> "identity.id of the
    trigger", ``$.getIdentity.manager`` -> "manager of step 'Get Identity'"."""
    def words(match) -> str:
        head, rest = match.group(1), match.group(2).lstrip(".")
        if head == "trigger":
            owner = "the trigger"
        elif head == "loop":
            if rest in ("loopInput", "loopInput.value"):
                return "the current item of the loop"
            owner = "the loop"
        elif head in keys or head.lower() in keys:
            owner = f"step '{keys.get(head) or keys[head.lower()]}'"
        else:
            return match.group(0)
        return f"{rest} of {owner}" if rest else owner
    return JSONPATH.sub(words, str(text))


def _short(text, size: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[:size - 1] + "…"


def _plain(text: str, keys: dict[str, str], names: dict[str, tuple[str, str]]) -> str:
    """A value as text: HTML as its words, references in words, ids of known objects by their name."""
    text = str(text)
    if text in names:
        kind, name = names[text]
        return f"{name} ({kind.lower()})"
    if "<" in text and ">" in text:
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return _short(path_text(text, keys))


def _value(value, keys: dict[str, str], names: dict[str, tuple[str, str]]) -> str:
    if isinstance(value, str):
        return _plain(value, keys, names)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return ", ".join(_plain(v, keys, names) for v in value)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _short(path_text(json.dumps(value, ensure_ascii=False), keys))


FILTER_PART = re.compile(r"""@\.([\w.]+)\s*(===|!==|==|!=)\s*['"]([^'"]*)['"]""")


def filter_text(text: str) -> str:
    """A trigger filter in words: ``$.changes[?(@.attribute == 'department' && @.newValue == 'Sales')]`` ->
    "only when department changes to 'Sales'", ``$[?(@.source.name == 'HR' && @.status != 'OK')]`` -> "only
    when the source name is 'HR' and the status is not 'OK'". Filters of another shape are kept as they are,
    their operators in words."""
    from isc_reporter.criteria import attribute_words

    match = re.fullmatch(r"\s*\$(\.[\w.]+)?\[\?\((.*)\)\]\s*", str(text), re.S)
    if not match:
        return str(text)
    within, body = match.groups()
    parts = [part.strip() for part in body.split("&&")]
    found = [FILTER_PART.fullmatch(part) for part in parts]
    if "||" not in body and all(found):
        changed, old, new, others = "", "", "", []
        for field, operator, value in (m.groups() for m in found):
            negative = operator.startswith("!")
            if field == "attribute" and not negative:
                changed = value
            elif field in ("newValue", "oldValue") and not negative:
                new, old = (value, old) if field == "newValue" else (new, value)
            else:
                others.append(f"the {field.replace('.', ' ')} {'is not' if negative else 'is'} '{value}'")
        if changed:
            sentence = f"only when {attribute_words(changed)} changes" + (f" from '{old}'" if old else "") + (
                f" to '{new}'" if new else "")
            return sentence + "".join(f" and {other}" for other in others)
        if not (old or new):
            return "only when " + " and ".join(others)
    body = body.replace("@.", "").replace("&&", " and ").replace("||", " or ")
    for operator, word in (("===", "is"), ("!==", "is not"), ("==", "is"), ("!=", "is not"), (">=", "≥"),
                           ("<=", "≤")):
        body = body.replace(operator, f" {word} ")
    body = " ".join(body.replace('"', "'").split())
    return "only if " + (f"in {within[1:]}, " if within else "") + body


def schedule_text(attrs: dict) -> str:
    parts = []
    if attrs.get("frequency"):
        parts.append(str(attrs["frequency"]).lower())
    for name, label in (("weeklyDays", "on"), ("monthlyDays", "on day(s)"), ("yearlyDays", "on"),
                        ("dailyTimes", "at"), ("weeklyTimes", "at"), ("times", "at"), ("time", "at")):
        value = attrs.get(name)
        if value:
            parts.append(f"{label} {', '.join(map(str, value)) if isinstance(value, list) else value}")
    if attrs.get("cronString"):
        parts.append(f"(cron {attrs['cronString']})")
    if attrs.get("timeZone"):
        parts.append(f"({attrs['timeZone']})")
    return " ".join(parts) or _short(json.dumps(attrs, ensure_ascii=False), 120)


def condition_text(choice: dict, keys: dict[str, str], names: dict) -> str:
    """A branch of a condition in words: ``attributes.department of step 'Get Identity' is 'Sales'``."""
    for joiner in ("and", "or"):
        parts = choice.get(joiner) or choice.get(joiner.title())
        if isinstance(parts, list) and parts:
            return f" {joiner} ".join(f"({condition_text(p, keys, names)})" for p in parts
                                      if isinstance(p, dict))
    if isinstance(choice.get("not"), dict):
        return f"not ({condition_text(choice['not'], keys, names)})"
    comparator = str(choice.get("comparator") or "")
    word = COMPARATORS.get(comparator) or humanize(comparator).lower()

    def side(*bases) -> str:
        for base in bases:
            if f"{base}.$" in choice:
                return path_text(str(choice[f"{base}.$"]), keys)
            if base in choice:
                value = choice[base]
                return f"'{value}'" if isinstance(value, str) else _value(value, keys, names)
        return ""
    return " ".join(p for p in (side("variableA", "valueA"), word, side("valueB", "variableB")) if p) or \
        _short(json.dumps(choice, ensure_ascii=False), 120)


def _category(action_id: str, name: str) -> str:
    """What an action does, from its id and name (whole words: "account" is not "count")."""
    text = " " + re.sub(r"[^a-z0-9]+", " ", f"{action_id} {name}".lower()) + " "

    def has(pattern: str) -> bool:
        return bool(re.search(rf"\s(?:{pattern})\s", text))
    if has(r"loop|for each"):
        return LOOP
    if has(r"http|https|webhook|external|rest"):
        return CALL
    if has(r"e?mail|email|slack|teams|notify|notification|message|sms"):
        return NOTIFY
    if has(r"forms?|approval|approve|interactive|attestation|tasks?"):
        return HUMAN
    if has(r"wait|sleep|delay|define|variables?|compare|verify|generate|random|format|convert|split|join|"
           r"calculate|count|end|stop|success|failure"):
        return CONTROL
    if has(r"get|list|search|find|read|lookup|retrieve|query"):
        return READ
    return CHANGE


def _date(text) -> str:
    """``2026-10-15T12:00:00.000Z`` -> ``2026-10-15 12:00``."""
    text = str(text or "")
    return text[:16].replace("T", " ") if re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d", text) else text


# -- the steps of a workflow ----------------------------------------------------------------------


@dataclass
class Step:
    id: str                       # the step name; in a loop, "loop name › step name"
    name: str
    raw: dict
    kind: str
    action: str                   # what it is, in words: the action, the condition, the end
    description: str
    inputs: list[str]
    next: list[tuple[str, str, str]] = field(default_factory=list)    # (step id, style, when)
    loop: str = ""                # the loop it belongs to
    order: int = 0

    @property
    def attributes(self) -> dict:
        return _object(self.raw.get("attributes")) or {}

    @property
    def action_id(self) -> str:
        return str(self.raw.get("actionId") or "")


def _step_names(definition: dict, depth: int = 0) -> list[str]:
    """The names of the steps of a definition and of its loops."""
    names = []
    for name, raw in (_object(definition.get("steps")) or {}).items():
        names.append(str(name))
        body = _object(raw.get("attributes")) if isinstance(raw, dict) else None
        if body and isinstance(body.get("steps"), dict) and depth < 8:
            names += _step_names(body, depth + 1)
    return names


def parse_steps(definition: dict, library: dict, keys: dict[str, str], names: dict, prefix: str = "",
                loop: str = "", depth: int = 0) -> tuple[str, dict[str, Step]]:
    """The first step and the steps of a definition, those of its loops included."""
    out: dict[str, Step] = {}
    for name, raw in (_object(definition.get("steps")) or {}).items():
        if not isinstance(raw, dict):
            continue
        step = _step(prefix + str(name), str(name), raw, library, keys, names, prefix)
        step.loop, step.order = loop, len(out)
        out[step.id] = step
        body = step.attributes
        if step.kind == LOOP and isinstance(body.get("steps"), dict) and depth < 8:
            first, inner = parse_steps(body, library, keys, names, f"{step.id} › ", step.id, depth + 1)
            for index, inner_step in enumerate(inner.values()):
                inner_step.order = len(out) + index
            out.update(inner)
            if first:
                step.next.insert(0, (first, "loop", "for each item"))
    start = definition.get("start")
    return (prefix + str(start) if start not in (None, "") else ""), out


def _step(step_id: str, name: str, raw: dict, library: dict, keys: dict[str, str], names: dict,
          prefix: str) -> Step:
    kind_of = str(raw.get("type") or "").lower()
    attrs = _object(raw.get("attributes")) or {}
    action_id = str(raw.get("actionId") or "")
    known = library.get(action_id) or ("", "")
    title = str(known[0] or "") or ACTIONS.get(action_id) or humanize(action_id)
    description = str(known[1] or "")
    following: list[tuple[str, str, str]] = []
    extra: dict = {}
    if kind_of in ("success", "failure"):
        kind, title = (SUCCESS, "End: success") if kind_of == "success" else (FAILURE, "End: failure")
        extra = {k: v for k, v in raw.items() if k not in ("type", "description", "displayName",
                                                           "attributes")}
    elif kind_of == "choice" or isinstance(raw.get("choiceList"), list):
        kind, title = CONDITION, title if action_id else "Condition"
        for choice in _dicts(raw.get("choiceList")):
            if choice.get("nextStep") not in (None, ""):
                following.append((prefix + str(choice["nextStep"]), "branch", condition_text(choice, keys,
                                                                                             names)))
        if raw.get("defaultStep") not in (None, ""):
            following.append((prefix + str(raw["defaultStep"]), "otherwise", "otherwise"))
    elif isinstance(attrs.get("steps"), dict) and attrs.get("start") not in (None, ""):
        kind, title = LOOP, title or "Loop"
    elif action_id:
        kind = _category(action_id, title)
    else:
        kind, title = CONTROL, humanize(kind_of) or "Step"
    if raw.get("nextStep") not in (None, ""):
        following.append((prefix + str(raw["nextStep"]), "next", ""))
    inputs = [f"{label}: {text}" for label, text in _inputs({**extra, **attrs}, keys, names) if text]
    return Step(step_id, name, raw, kind, title, str(raw.get("description") or description), inputs,
                following)


def _inputs(attrs: dict, keys: dict[str, str], names: dict) -> list[tuple[str, str]]:
    out = []
    for name, value in attrs.items():
        if name in ("steps", "start") or value in (None, "", [], {}):
            continue
        label = name[:-2] if name.endswith(".$") else name
        dynamic = name.endswith(".$") and isinstance(value, str)
        out.append((label, path_text(value, keys) if dynamic else _value(value, keys, names)))
    return out


def flow_order(steps: dict[str, Step], start: str) -> list[Step]:
    """The steps in the order of the flow from *start*, then those nothing leads to."""
    seen: set[str] = set()
    order: list[Step] = []
    queue = [start]
    while queue:
        step_id = queue.pop(0)
        if step_id in seen or step_id not in steps:
            continue
        seen.add(step_id)
        order.append(steps[step_id])
        queue += [target for target, _, _ in steps[step_id].next]
    return order + [step for step_id, step in steps.items() if step_id not in seen]


# -- a workflow -----------------------------------------------------------------------------------


@dataclass
class WorkflowDoc:
    workflow: dict
    start: str
    steps: dict[str, Step]
    keys: dict[str, str]                       # how steps are referred to (getIdentity) -> step name
    kind: str                                  # how it starts: EVENT, SCHEDULED, EXTERNAL, OTHER
    starts: str                                # when, in a few words
    event: str                                 # the id of its trigger
    trigger: list[tuple[str, str]]
    secrets: int = 0                           # secret values hidden
    secret_urls: list[str] = field(default_factory=list)    # where a URL carried a secret
    card: list[tuple[str, str]] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)          # the steps, in the order of the flow
    branches: list[dict] = field(default_factory=list)      # the numbered arrows of the map
    reads: list[dict] = field(default_factory=list)
    acts: list[tuple[str, str, str, str]] = field(default_factory=list)   # (step, kind, what, on what)
    depends: list[dict] = field(default_factory=list)
    runs: list[dict] = field(default_factory=list)
    flow_map: diagram.Diagram | None = None
    checks: list[tuple[str, str, str, str]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return str(self.workflow.get("name") or key(self.workflow))

    @property
    def enabled(self) -> bool:
        return self.workflow.get("enabled") is True

    @property
    def effects(self) -> list[dict]:
        return [{"Step": step, "Does": KINDS[kind][1], "What": what, "On": target}
                for step, kind, what, target in self.acts]


def document(workflow: dict, data: WorkflowDocData, hidden: tuple[int, list[str]] = (0, [])) -> WorkflowDoc:
    definition = _object(workflow.get("definition")) or {}
    keys: dict[str, str] = {}
    for name in _step_names(definition):
        keys.setdefault(step_key(name), name)
        keys.setdefault(step_key(name).lower(), name)
    start, steps = parse_steps(definition, data.library, keys, data.names)
    kind, starts, event, trigger = _trigger(workflow, data.library)
    doc = WorkflowDoc(workflow, start, steps, keys, kind, starts, event, trigger, hidden[0], hidden[1])
    doc.rows = _rows(doc)
    doc.flow_map, doc.branches = flow_map(doc)
    doc.reads = _reads(doc)
    doc.acts = [(step.name, step.kind, *_effect(step, doc, data)) for step in flow_order(steps, start)
                if step.kind in ACTS]
    doc.depends = _depends(doc, data)
    doc.runs = _runs(workflow, data)
    doc.card = _card(doc)
    doc.checks = _checks(doc, data)
    return doc


def _trigger(workflow: dict, library: dict) -> tuple[str, str, str, list[tuple[str, str]]]:
    """``(how it starts, when in a few words, event id, details)``."""
    trigger = _object(workflow.get("trigger")) or {}
    attrs = _object(trigger.get("attributes")) or {}
    kind = {"EVENT": EVENT, "SCHEDULED": SCHEDULED, "EXTERNAL": EXTERNAL}.get(
        str(trigger.get("type") or "").upper(), OTHER)
    event = str(attrs.get("id") or "")
    known = library.get(event) or ("", "")
    title, description = str(known[0] or "") or humanize(event), str(known[1] or "")
    condition = attrs.get("filter.$") or attrs.get("filter")
    pairs = [("Starts", STARTS[kind][1])]
    if event:
        pairs += [("Event", f"{title} ({event})"), ("Event description", description)]
    if condition:
        pairs += [("Only when", filter_text(str(condition))), ("Filter", str(condition))]
    if kind == SCHEDULED:
        pairs.append(("Schedule", schedule_text(attrs)))
    if kind == EXTERNAL:
        pairs += [("OAuth client", str(attrs.get("clientId") or "")), ("URL", str(attrs.get("url") or ""))]
    pairs += [("Trigger name", str(trigger.get("displayName") or "")),
              ("Trigger description", str(attrs.get("description") or ""))]
    starts = {EVENT: (title or "an event") + (" (filtered)" if condition else ""),
              SCHEDULED: schedule_text(attrs), EXTERNAL: "a call to its API",
              OTHER: humanize(trigger.get("type")) if trigger else "nothing (no trigger)"}[kind]
    return kind, starts, event, [(k, v) for k, v in pairs if v]


def _next_text(target: str, style: str, when: str, steps: dict[str, Step]) -> str:
    name = steps[target].name if target in steps else f"{target} (not found)"
    return {"branch": f"{name}, if {when}", "otherwise": f"{name}, otherwise",
            "loop": f"for each item: {name}"}.get(style, name)


def _rows(doc: WorkflowDoc) -> list[dict]:
    rows = []
    for number, step in enumerate(flow_order(doc.steps, doc.start), start=1):
        rows.append({"#": number, "Step": step.id, "Does": KINDS[step.kind][1], "Action": step.action,
                     "Inputs": "\n".join(step.inputs),
                     "Next": "\n".join(_next_text(t, s, w, doc.steps) for t, s, w in step.next)
                     or ("—" if step.kind in (SUCCESS, FAILURE) else "(none)"),
                     "Description": step.description})
    return rows


def _reads(doc: WorkflowDoc) -> list[dict]:
    """The data the workflow reads: its trigger's, and that of the steps before."""
    found: dict[str, list[str]] = defaultdict(list)
    condition = dict(doc.trigger).get("Filter", "")
    for name in FILTER_NAME.findall(condition):
        found[f"identity attribute '{name}' (trigger filter)"].append("the trigger")
    for step in flow_order(doc.steps, doc.start):
        attrs = {k: v for k, v in step.attributes.items() if k not in ("steps", "start")}
        text = json.dumps({**{k: v for k, v in step.raw.items() if k not in ("attributes", "nextStep")},
                           "attributes": attrs}, ensure_ascii=False)
        for match in JSONPATH.finditer(text):
            found[path_text(match.group(0), doc.keys)].append(step.name)
    return [{"Data": data, "Read by": ", ".join(dict.fromkeys(steps))} for data, steps in found.items()]


def _effect(step: Step, doc: WorkflowDoc, data: WorkflowDocData) -> tuple[str, str]:
    """What an acting step does, in words, and what it acts on (a box of the workflow landscape)."""
    attrs = step.attributes

    def get(*names) -> str:
        for name in names:
            if attrs.get(name + ".$") not in (None, ""):
                return path_text(str(attrs[name + ".$"]), doc.keys)
            if attrs.get(name) not in (None, "", [], {}):
                return _value(attrs[name], doc.keys, data.names)
        return ""
    text = f"{step.action_id} {step.action}".lower()
    if step.kind == NOTIFY:
        to = get("recipientEmailList", "recipientEmails", "recipientId", "recipientIds", "recipients", "to",
                 "recipientEmail")
        subject = get("subject", "title")
        what = step.action + (f" '{subject}'" if subject else "") + (f" to {to}" if to else "")
        return what, "Emails" if "mail" in text else step.action
    if step.kind == CALL:
        url = str(attrs.get("url") or attrs.get("url.$") or "")
        auth = get("authenticationType")
        what = " ".join(p for p in (get("method").upper(), _short(path_text(url, doc.keys), 140)) if p)
        host = urlsplit(url).hostname if "://" in url else ""
        return what + (f" (authentication: {auth})" if auth else ""), host or "Other systems"
    if step.kind == HUMAN:
        form = get("formDefinitionId", "formId", "form", "formName")
        who = get("recipients", "recipientId", "recipientIds", "assignee", "approvers", "ownerId", "owner")
        what = step.action + (f" '{form}'" if form else "") + (f" for {who}" if who else "")
        return what, "Forms and approvals"
    operation = get("operation", "accountOperation", "requestType", "action")
    refs = [(kind, name) for kind, name, _ in _references(step.raw, data)]
    source = next((name for kind, name in refs if kind == SOURCE), "") or get("sourceName", "source")
    if "account" in text:
        target = f"Accounts: {source}" if source else "Accounts"
    elif re.search(r"access|entitlement|role", text):
        target = "Access"
    elif re.search(r"campaign|certification", text):
        target = "Certification campaigns"
    elif "lifecycle" in text:
        target = "Lifecycle states"
    elif re.search(r"identit|attribute", text):
        target = "Identities"
    else:
        target = step.action
    named = [f"{kind.lower()} '{name}'" for kind, name in refs if kind != SOURCE or not target.endswith(name)]
    return step.action + (f" ({operation})" if operation else "") + (
        ": " + ", ".join(named[:5]) if named else ""), target


def _looks_like_id(text: str) -> bool:
    return 3 <= len(text) <= 64 and not re.search(r"\s|\$\.|\{\{|[<>]", text)


def _references(value, data: WorkflowDocData, parent: str = "", depth: int = 0):
    """``(type, name, exists)`` of the objects *value* names: by their id, or a literal id under a key
    that holds one (exists: yes, no, or "not checked" when that type was not read)."""
    if depth > 30:
        return
    if isinstance(value, dict):
        for name, item in value.items():
            if name not in ("steps", "start", "nextStep", "defaultStep"):
                yield from _references(item, data, str(name), depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from _references(item, data, parent, depth + 1)
    elif isinstance(value, str) and not parent.endswith(".$"):
        if value in data.names:
            kind, name = data.names[value]
            yield kind, name, "yes"
        elif parent.lower() in ID_KEYS and _looks_like_id(value):
            kind = ID_KEYS[parent.lower()]
            yield kind, value, "no" if kind in data.read and kind != IDENTITY else "not checked"


def _depends(doc: WorkflowDoc, data: WorkflowDocData) -> list[dict]:
    found: dict[tuple[str, str], dict] = {}

    def add(kind: str, name: str, where: str, exists: str) -> None:
        row = found.setdefault((kind, name), {"Type": kind, "Object": name, "Where": [], "Exists": exists})
        row["Where"].append(where)

    def exists(kind: str, name: str) -> str:
        if name.lower() in data.named.get(kind, set()):
            return "yes"
        return "no" if kind in data.read else "not checked"
    for kind, name, state in _references(doc.workflow.get("trigger"), data):
        add(kind, name, "trigger", state)
    condition = dict(doc.trigger).get("Filter", "")
    for name in FILTER_NAME.findall(condition):
        add(ATTRIBUTE, name, "trigger filter", exists(ATTRIBUTE, name))
    for name in FILTER_SOURCE.findall(condition):
        add(SOURCE, name, "trigger filter", exists(SOURCE, name))
    if "cloudLifecycleState" in condition:
        for name in FILTER_STATE.findall(condition):
            add(STATE, name, "trigger filter", exists(STATE, name))
    for step in flow_order(doc.steps, doc.start):
        for kind, name, state in _references(step.raw, data):
            add(kind, name, f"step '{step.id}'", state)
    rows = sorted(found.values(), key=lambda r: (TYPE_ORDER.index(r["Type"]) if r["Type"] in TYPE_ORDER
                                                 else len(TYPE_ORDER), r["Object"].lower()))
    return [{**row, "Where": ", ".join(dict.fromkeys(row["Where"]))} for row in rows]


def _runs(workflow: dict, data: WorkflowDocData) -> list[dict]:
    if data.executions is None:
        return []
    runs = sorted(_dicts(data.executions.get(key(workflow))), key=lambda r: str(r.get("startTime") or ""),
                  reverse=True)
    return [{"Started": _date(r.get("startTime")), "Ended": _date(r.get("closeTime")),
             "Status": str(r.get("status") or "")} for r in runs]


def _card(doc: WorkflowDoc) -> list[tuple[str, str]]:
    workflow = doc.workflow
    owner = _object(workflow.get("owner")) or {}
    by = _object(workflow.get("modifiedBy")) or {}
    count, failures = workflow.get("executionCount"), workflow.get("failureCount")
    last = doc.runs[0] if doc.runs else None
    modified = _date(workflow.get("modified")) + (f" by {by.get('name')}" if by.get("name") else "")
    pairs = [("Enabled", "yes" if doc.enabled else "no"), ("Description",
                                                           str(workflow.get("description") or "")),
             ("Owner", str(owner.get("name") or owner.get("id") or "")), ("Starts", STARTS[doc.kind][1]),
             ("Starts when", doc.starts), ("Steps", str(len(doc.steps))),
             ("Runs", str(count) if isinstance(count, int) else ""),
             ("Failures", str(failures) if isinstance(failures, int) else ""),
             ("Last run", f"{last['Started']} ({last['Status']})" if last else ""),
             ("Created", _date(workflow.get("created"))), ("Modified", modified.strip()),
             ("Secrets", f"{doc.secrets}, not shown" if doc.secrets else ""),
             ("Id", str(workflow.get("id") or ""))]
    return [(k, v) for k, v in pairs if v]


def _checks(doc: WorkflowDoc, data: WorkflowDocData) -> list[tuple[str, str, str, str]]:
    workflow, steps = doc.workflow, doc.steps
    found: list[tuple[str, str, str, str]] = []
    count, failures = workflow.get("executionCount"), workflow.get("failureCount")
    if not doc.enabled:
        found.append((INFO, "workflow", "Disabled", "It does not run."))
    elif count == 0:
        found.append((INFO, "workflow", "Never ran", "Enabled, but it has never run: check that its trigger "
                                                     "can happen."))
    if isinstance(count, int) and isinstance(failures, int) and count >= 5 and failures / count >= 0.1:
        found.append((WARNING, "workflow", "Fails often", f"{failures} of its {count} runs failed."))
    if doc.runs and doc.runs[0]["Status"].lower() == "failed":
        found.append((WARNING, "workflow", "Last run failed", f"Its last run, {doc.runs[0]['Started']}, "
                                                               "failed."))
    if not (_object(workflow.get("owner")) or {}).get("id"):
        found.append((INFO, "workflow", "No owner", "Nobody is named as its owner."))
    if not doc.start:
        found.append((WARNING, "definition", "No first step", "Its definition names no first step: it does "
                                                              "nothing."))
    elif doc.start not in steps:
        found.append((WARNING, "definition", "First step not found",
                      f"Its first step, '{doc.start}', does not exist: it fails at once."))
    reached = _reachable(steps, doc.start)
    for step in steps.values():
        for target, _, _ in step.next:
            if target not in steps:
                found.append((WARNING, f"step '{step.id}'", "Step not found",
                              f"It goes to '{target}', which does not exist: the workflow fails there."))
        if step.id not in reached and doc.start in steps:
            found.append((WARNING, f"step '{step.id}'", "Step never reached", "Nothing leads to it."))
        if step.kind == CONDITION and not any(style == "otherwise" for _, style, _ in step.next):
            found.append((WARNING, f"step '{step.id}'", "No default branch",
                          "When none of its conditions holds, there is no next step."))
        if step.kind not in (SUCCESS, FAILURE, CONDITION, MISSING) and not step.next:
            found.append((INFO, f"step '{step.id}'", "No next step",
                          "Nothing follows it: the workflow ends there, without a success or failure step."))
        if step.kind == CALL:
            url = str(step.attributes.get("url") or "")
            if url.lower().startswith("http://"):
                found.append((WARNING, f"step '{step.id}'", "Call in clear text",
                              f"It calls {_short(url, 100)} without encryption (http://)."))
            if str(step.attributes.get("authenticationType") or "").lower() in ("noauth", "none", "no_auth"):
                found.append((INFO, f"step '{step.id}'", "Call without authentication",
                              f"It calls {_short(url, 100)} without authentication."))
    for where in doc.secret_urls:
        found.append((WARNING, where, "Secret in a URL",
                      "Its URL carries a secret in its query string, where servers and proxies log it: send "
                      "it in a header. It is hidden here."))
    if doc.secrets:
        found.append((INFO, "workflow", "Holds secrets",
                      f"It holds {doc.secrets} secret value(s) (password, token, client secret, key...): "
                      "they are not shown in this report."))
    condition = dict(doc.trigger).get("Filter", "")
    if doc.event.endswith("identity-attributes-changed") and not condition:
        found.append((WARNING, "trigger", "Runs on every change",
                      "It starts on every change of any attribute of any identity, without a filter: it runs "
                      "very often. Filter it on the attributes it needs."))
    for row in doc.depends:
        if row["Exists"] == "no":
            found.append((WARNING, row["Where"], f"{row['Type']} not found",
                          f"It names the {row['Type'].lower()} '{row['Object']}', which does not exist."))
    return sorted(found, key=lambda c: c[0] != WARNING)


def _reachable(steps: dict[str, Step], start: str) -> set[str]:
    seen: set[str] = set()
    queue = [start]
    while queue:
        current = queue.pop()
        if current in seen or current not in steps:
            continue
        seen.add(current)
        queue += [target for target, _, _ in steps[current].next]
    return seen


# -- the maps -------------------------------------------------------------------------------------


@dataclass
class _Link:
    source: str
    target: str
    style: str
    number: int = 0
    when: str = ""


def _detail(step: Step) -> str:
    """The second line of a step's box."""
    if step.kind == CONDITION:
        branches = sum(1 for _, style, _ in step.next if style == "branch")
        otherwise = any(style == "otherwise" for _, style, _ in step.next)
        return f"{branches} condition(s)" + (", otherwise" if otherwise else "")
    if step.kind == CALL:
        url = str(step.attributes.get("url") or "")
        return " ".join(p for p in (str(step.attributes.get("method") or "").upper(),
                                    urlsplit(url).hostname if "://" in url else url) if p)
    return step.inputs[0] if step.inputs else ""


def _step_box(step: Step) -> diagram.Box:
    width, height = END_BOX if step.kind in (SUCCESS, FAILURE) else STEP_BOX
    lines = [line for line in ([step.action] if step.action.lower() != step.name.lower() else []) + [
        _detail(step)] if line]
    return diagram.Box(step.id, step.name, lines, band=KINDS[step.kind][0],
                       fill=END_FILLS.get(step.kind, "FFFFFF"),
                       w=width, h=height, priority=step.order, kind=step.kind, technical=step.action_id)


def _layers(root: str, links: list[_Link], ids: list[str]) -> dict[str, int]:
    """The row of each box: the longest way to it from *root*, arrows going back left out. The boxes
    nothing leads to stand in the first row of steps."""
    children: dict[str, list[str]] = defaultdict(list)
    for link in links:
        children[link.source].append(link.target)
    post: list[str] = []
    state: dict[str, int] = {}
    back: set[tuple[str, str]] = set()
    for top in [root, *ids]:
        if top in state:
            continue
        state[top] = 1
        stack = [(top, iter(children.get(top, [])))]
        while stack:
            node, rest = stack[-1]
            child = next(rest, None)
            if child is None:
                state[node] = 2
                post.append(node)
                stack.pop()
            elif state.get(child) == 1:
                back.add((node, child))
            elif child not in state:
                state[child] = 1
                stack.append((child, iter(children.get(child, []))))
    layer = {node: 0 if node == root else 1 for node in post}
    for node in reversed(post):
        for child in children.get(node, []):
            if (node, child) not in back:
                layer[child] = max(layer.get(child, 1), layer[node] + 1)
    return layer


def flow_map(doc: WorkflowDoc) -> tuple[diagram.Diagram, list[dict]]:
    """The trigger and the steps from top to bottom; the branches of the conditions are numbered."""
    width, height = STEP_BOX
    title = dict(doc.trigger).get("Event", "").rsplit(" (", 1)[0] or STARTS[doc.kind][1]
    only = dict(doc.trigger).get("Only when") or dict(doc.trigger).get("Schedule") or ""
    boxes = {"trigger": diagram.Box("trigger", title, [line for line in (STARTS[doc.kind][1], only) if line],
                                    band=KINDS[TRIGGER][0], fill="ECEFF1", w=width, h=height, kind=TRIGGER,
                                    technical=doc.event, priority=0)}
    reached = _reachable(doc.steps, doc.start)
    for step in doc.steps.values():
        boxes[step.id] = box = _step_box(step)
        if step.id not in reached:                      # drawn apart: dashed, and said so
            box.dashed, box.lines = True, ["never reached", *box.lines][:2]
    merged: dict[tuple[str, str], _Link] = {}
    links: list[_Link] = []
    if doc.start:
        links.append(_Link("trigger", doc.start, "start"))
    for step in doc.steps.values():
        for target, style, when in step.next:
            branchy = style in ("branch", "otherwise")
            if branchy and (step.id, target) in merged:
                merged[(step.id, target)].when += f"; or {when}"
                continue
            link = _Link(step.id, target, "branch" if style == "branch" else style, when=when)
            if branchy:
                merged[(step.id, target)] = link
            links.append(link)
    for link in links:
        if link.target not in boxes:
            name = link.target.rsplit(" › ", 1)[-1]
            boxes[link.target] = diagram.Box(link.target, name, ["step not found"], band=KINDS[MISSING][0],
                                             fill=END_FILLS[MISSING], border=KINDS[MISSING][0], dashed=True,
                                             w=END_BOX[0], h=END_BOX[1], kind=MISSING, priority=999)
    for box_id, layer in _layers("trigger", links, list(boxes)).items():
        boxes[box_id].layer = layer
    rows = []
    for link in links:
        if link.style in ("branch", "otherwise"):
            link.number = len(rows) + 1
            rows.append({"#": link.number, "From": boxes[link.source].label, "To": boxes[link.target].label,
                         "When": link.when})
    kinds = list(dict.fromkeys(box.kind for box in boxes.values()))
    legend = [("box", KINDS[kind][0], KINDS[kind][1]) for kind in KINDS if kind in kinds]
    styles = {link.style for link in links}
    legend += [(shape, EDGE_COLOURS[style], label) for style, shape, label in (
        ("branch", "line", "Branch of a condition"), ("otherwise", "dashed", "Otherwise"),
        ("loop", "dashed", "For each item")) if style in styles]
    drawn = diagram.arrange(list(boxes.values()), links, colours=EDGE_COLOURS, dashed={"otherwise", "loop"},
                            legend=legend, vertical=True, gaps=(48.0, 34.0))
    return drawn, rows


def _starter(doc: WorkflowDoc) -> tuple[str, str]:
    """The box of the landscape for what starts the workflow: ``(id, label)``."""
    if doc.kind == EVENT:
        return f"e:{doc.event}", dict(doc.trigger).get("Event", "").rsplit(" (", 1)[0] or "An event"
    return {SCHEDULED: ("e:scheduled", "On a schedule"), EXTERNAL: ("e:external", "A call to its API"),
            OTHER: ("e:none", "No trigger")}[doc.kind]


def landscape(docs: list[WorkflowDoc]) -> tuple[diagram.Diagram, list[dict]]:
    """What starts the workflows -> the workflows -> what they act on."""
    boxes: dict[str, diagram.Box] = {}
    starters: dict[str, list[WorkflowDoc]] = defaultdict(list)
    for doc in docs:
        starters[_starter(doc)[0]].append(doc)
    links: list[_Link] = []
    acted: dict[str, tuple[str, list[str]]] = {}
    for doc in docs:
        starter, label = _starter(doc)
        count = len(starters[starter])
        boxes[starter] = diagram.Box(starter, label, [STARTS[doc.kind][1], f"{count} workflow(s)"],
                                     band=STARTS[doc.kind][0], w=WORKFLOW_BOX[0], h=WORKFLOW_BOX[1],
                                     kind="start",
                                     technical=doc.event, layer=0)
        runs = doc.workflow.get("executionCount")
        box_id = f"w:{key(doc.workflow)}"
        boxes[box_id] = diagram.Box(box_id, doc.name, [f"{len(doc.steps)} step(s)" + (
            "" if doc.enabled else ", disabled"), doc.starts], band=STARTS[doc.kind][0],
            dashed=not doc.enabled, corner=f"{runs:,} runs" if isinstance(runs, int) and runs else "",
            w=WORKFLOW_BOX[0], h=WORKFLOW_BOX[1], kind="workflow", technical=key(doc.workflow), layer=1)
        links.append(_Link(starter, box_id, "trigger", when=dict(doc.trigger).get("Only when", "")))
        by_target: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for _, kind, what, target in doc.acts:
            by_target[target].append((kind, what))
        for target, items in by_target.items():
            target_id = f"t:{target}"
            kind = items[0][0]
            users = acted.setdefault(target_id, (kind, []))[1]
            users.append(doc.name)
            links.append(_Link(box_id, target_id, kind, when="; ".join(dict.fromkeys(w for _, w in items))))
    for target_id, (kind, users) in acted.items():
        boxes[target_id] = diagram.Box(target_id, target_id[2:], [KINDS[kind][1],
                                                                  f"{len(set(users))} workflow(s)"],
                                       band=KINDS[kind][0], w=TARGET_BOX[0], h=TARGET_BOX[1], kind="target",
                                       layer=2)
    order = {box_id: (box.layer, box.label.lower()) for box_id, box in boxes.items()}
    flows = []
    for link in sorted((link for link in links if link.style != "trigger"),
                       key=lambda link: (order[link.source], order[link.target])):
        link.number = len(flows) + 1
        flows.append({"#": link.number, "Workflow": boxes[link.source].label,
                      "Acts on": boxes[link.target].label,
                      "Does": KINDS[link.style][1], "What": link.when})
    legend = [("box", colour, label) for kind, (colour, label) in STARTS.items()
              if any(doc.kind == kind for doc in docs)]
    legend += [("line", EDGE_COLOURS[kind], KINDS[kind][1]) for kind in ACTS
               if any(link.style == kind for link in links)]
    drawn = diagram.arrange(list(boxes.values()), links, colours=EDGE_COLOURS, legend=legend)
    return drawn, flows


# -- analysis -------------------------------------------------------------------------------------


@dataclass
class Result:
    data: WorkflowDocData
    docs: list[WorkflowDoc]
    landscape: diagram.Diagram
    flows: list[dict]
    checks: list[dict]


def _dicts(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _object(value) -> dict | None:
    return value if isinstance(value, dict) else None


def _secret_name(name) -> bool:
    from isc_reporter.snapshot import NOT_SECRET_KEY, _secret_key

    return isinstance(name, str) and (_secret_key(name) or (bool(EXTRA_SECRET.search(name))
                                                            and not NOT_SECRET_KEY.search(name)))


def _mask_url(url: str) -> str:
    """The URL with the secrets of its query string and its password hidden."""
    from isc_reporter.snapshot import REDACTED

    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    hide = [bool(SECRET_PARAM.search(k) and v and not re.search(r"\$\.|\{\{", v)) for k, v in pairs]
    netloc = parts.netloc
    if parts.password:
        netloc = netloc.replace(f":{parts.password}@", f":{REDACTED}@")
    if not any(hide) and netloc == parts.netloc:
        return url
    query = "&".join(f"{k}={REDACTED}" if secret else urlencode([(k, v)]) for (k, v), secret in zip(
        pairs, hide, strict=True))
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def _hide(workflow: dict) -> tuple[int, list[str]]:
    """Hide the secrets of *workflow* (in place): how many, and where a URL carried one."""
    from isc_reporter.snapshot import REDACTED, redact

    count = redact(workflow)
    urls: list[str] = []

    def walk(value, where: str, depth: int = 0) -> None:
        nonlocal count
        if depth > 40:
            return
        if isinstance(value, list):
            for item in value:
                walk(item, where, depth + 1)
            return
        if not isinstance(value, dict):
            return
        label = value.get("key") if isinstance(value.get("key"), str) else value.get("name")
        if _secret_name(label) and isinstance(value.get("value"),
                                              str) and value["value"] not in ("", REDACTED):
            value["value"] = REDACTED           # a header given as {"key": "Authorization", "value": ...}
            count += 1
        for name, item in value.items():
            if isinstance(item, str) and item not in ("", REDACTED) and _secret_name(name):
                value[name] = REDACTED
                count += 1
            elif isinstance(item, str) and str(name).lower().removesuffix(".$") in ("url", "uri", "endpoint"):
                masked = _mask_url(item)
                if masked != item:
                    value[name] = masked
                    count += 1
                    urls.append(where)
            elif name == "steps" and isinstance(item, dict):
                for step_name, step in item.items():
                    walk(step, f"step '{step_name}'", depth + 1)
            else:
                walk(item, where, depth + 1)
    walk(workflow, "workflow")
    return count, list(dict.fromkeys(urls))


def analyse(data: WorkflowDocData) -> Result:
    workflows = [copy.deepcopy(w) for w in _dicts(data.workflows)]
    hidden = {key(w): _hide(w) for w in workflows}
    data = WorkflowDocData(workflows, [str(c) for c in data.chosen], dict(data.names), dict(data.named),
                           set(data.read), dict(data.library), data.executions, data.origin, list(data.notes))
    wanted = set(data.chosen)
    chosen = sorted((w for w in workflows if key(w) in wanted),
                    key=lambda w: str(w.get("name") or "").lower())
    docs = []
    for number, workflow in enumerate(chosen, start=1):
        log.debug("Workflow %d/%d: %s", number, len(chosen), workflow.get("name"))
        docs.append(document(workflow, data, hidden[key(workflow)]))
    drawn, flows = landscape(docs)
    checks = [{"Severity": severity, "Workflow": doc.name, "Where": where, "Check": check, "Details": details}
              for doc in docs for severity, where, check, details in doc.checks]
    checks += [{"Severity": INFO, "Workflow": "", "Where": "", "Check": "Not fully read", "Details": note}
               for note in data.notes]
    checks.sort(key=lambda c: (c["Severity"] != WARNING, c["Workflow"].lower()))
    return Result(data, docs, drawn, flows, checks)


# -- workbook and PDF -----------------------------------------------------------------------------


def workflow_rows(result: Result) -> list[dict]:
    rows = []
    for doc in result.docs:
        workflow, card = doc.workflow, dict(doc.card)
        count, failures = workflow.get("executionCount"), workflow.get("failureCount")
        rows.append({"Workflow": doc.name, "Enabled": "yes" if doc.enabled else "no",
                     "Starts": STARTS[doc.kind][1], "Starts when": doc.starts, "Steps": len(doc.steps),
                     "Acts on": ", ".join(dict.fromkeys(target for _, _, _, target in doc.acts)),
                     "Runs": count if isinstance(count, int) else "",
                     "Failures": failures if isinstance(failures, int) else "",
                     "Last run": card.get("Last run", ""), "Owner": card.get("Owner", ""),
                     "Modified": card.get("Modified", ""), "Description": card.get("Description", ""),
                     "Warnings": sum(1 for c in doc.checks if c[0] == WARNING)})
    return rows


def _rows_of(result: Result, attribute: str) -> list[dict]:
    return [{"Workflow": doc.name, **row} for doc in result.docs for row in getattr(doc, attribute)]


READ_ME = [
    ("What is this?",
     "The documentation of the workflows of the tenant, read from their configuration: what starts each "
     "workflow, its steps in order, what each step does, the data it reads, what it changes or sends, the "
     "objects it names, its recent runs, and points to check. Nothing was changed in the tenant. Secrets "
     "(passwords, tokens, client secrets, keys in URLs) are never shown."),
    ("Workflow landscape", "What starts the workflows (events, schedules, calls to their API), the "
                           "workflows, and what they act on (accounts, access, emails, other systems, "
                           "forms). "
                           "The PDF, the Word document and the HTML page draw it; the Flows sheet lists its "
                           "numbered arrows."),
    ("Flow map", "For each workflow, in the PDF, the Word document and the HTML page: its trigger and its "
                 "steps from top to bottom; the branches of its conditions are numbered (Branches sheet)."),
    ("Steps", "Each step in the order of the flow: what it does, its inputs in words (a reference such as "
              "$.getIdentity.attributes.department reads 'attributes.department of step Get Identity'), "
              "and what comes next."),
    ("Reads", "The data each workflow reads: its trigger's, and the output of its steps."),
    ("Acts on", "What each workflow changes or sends: accounts, access, emails, calls to other systems, "
                "forms."),
    ("Depends on", "The objects each workflow names (sources, identity attributes, lifecycle states, roles, "
                   "access profiles, forms, governance groups...) and whether they exist."),
    ("Runs", "Its most recent runs, read from the tenant."),
    ("Checks", "Points worth a look: Warning = probably wrong, Info = good to know."),
]
WIDE = {"Inputs", "Next", "What", "Details", "Where", "When", "Data", "Read by", "Description", "Starts when",
        "Acts on", "Value", "Object", "Action"}
SEVERITY_FILLS = {WARNING: "F8CBAD", INFO: "DDEBF7"}
EXISTS_FILLS = {"no": "F8CBAD", "yes": "E2EFDA"}
STATUS_FILLS = {"Failed": "F8CBAD", "Completed": "E2EFDA"}


def build_dashboard(result: Result, title: str = "") -> dashboard.Dashboard:
    docs = result.docs
    warnings = sum(1 for c in result.checks if c["Severity"] == WARNING)
    runs = [d.workflow.get("executionCount") for d in docs]
    failures = [d.workflow.get("failureCount") for d in docs]
    kpis = [("Workflows documented", str(len(docs)), dashboard.BLUE),
            ("Enabled", str(sum(1 for d in docs if d.enabled)), dashboard.GREEN),
            ("Steps", str(sum(len(d.steps) for d in docs)), dashboard.BLUE),
            ("Runs", str(sum(r for r in runs if isinstance(r, int))), dashboard.BLUE),
            ("Failures", str(sum(f for f in failures if isinstance(f, int))),
             dashboard.RED if any(isinstance(f, int) and f for f in failures) else dashboard.GREEN),
            ("Warnings", str(warnings), dashboard.RED if warnings else dashboard.GREEN),
            ("Information", str(len(result.checks) - warnings), dashboard.GREY)]
    counts = {kind: sum(1 for d in docs if d.kind == kind) for kind in STARTS}
    charts = []
    if docs:
        charts.append(dashboard.Chart("Workflows by trigger", "doughnut",
                                      [STARTS[k][1] for k in STARTS if counts[k]],
                                      [("Workflows", [counts[k] for k in STARTS if counts[k]], "")]))
        steps = {kind: sum(1 for d in docs for s in d.steps.values() if s.kind == kind) for kind in KINDS}
        shown = [kind for kind in KINDS if steps[kind]]
        charts.append(dashboard.Chart("Steps by what they do", "bar", [KINDS[k][1] for k in shown],
                                      [("Steps", [steps[k] for k in shown], dashboard.BLUE)]))
        if any(isinstance(r, int) for r in runs):
            charts.append(dashboard.Chart("Runs and failures", "stacked", [d.name for d in docs], [
                ("Succeeded or other",
                 [max((r if isinstance(r, int) else 0) - (f if isinstance(f, int) else 0), 0)
                                        for r, f in zip(runs, failures, strict=True)], dashboard.GREEN),
                ("Failed", [f if isinstance(f, int) else 0 for f in failures], dashboard.RED)]))
    tables = [dashboard.Table("Workflows", workflow_rows(result), wide=WIDE, red_positive={"Warnings",
                                                                                           "Failures"}),
              dashboard.Table("Steps", _rows_of(result, "rows"), wide=WIDE),
              dashboard.Table("Branches", _rows_of(result, "branches"), wide=WIDE),
              dashboard.Table("Reads", _rows_of(result, "reads"), wide=WIDE),
              dashboard.Table("Acts on", _rows_of(result, "effects"), wide=WIDE),
              dashboard.Table("Depends on", _rows_of(result, "depends"), wide=WIDE,
                              fills={"Exists": EXISTS_FILLS}),
              dashboard.Table("Runs", _rows_of(result, "runs"), wide=WIDE, fills={"Status": STATUS_FILLS}),
              dashboard.Table("Flows", result.flows, wide=WIDE),
              dashboard.Table("Checks", result.checks, wide=WIDE, fills={"Severity": SEVERITY_FILLS}),
              dashboard.Table("Settings", settings_rows(result), wide=WIDE)]
    sections = [dashboard.Section("Workflow landscape", result.flows, ["#", "Workflow", "Acts on", "Does",
                                                                       "What"],
                                  figure=_figure(result.landscape) if result.landscape.nodes else None,
                                  note="What starts the workflows, and what they act on.")]
    for doc in docs:
        sections.append(dashboard.Section(f"{doc.name}", [{"Setting": k, "Value": v} for k, v in
                                                          doc.card + doc.trigger], ["Setting", "Value"]))
        sections.append(dashboard.Section(f"{doc.name}: flow", doc.branches, ["#", "From", "To", "When"] if
                                          doc.branches else [], figure=_figure(doc.flow_map)))
        sections.append(dashboard.Section(f"{doc.name}: steps", doc.rows, ["#", "Step", "Action", "Inputs",
                                                                           "Next"]))
        sections.append(dashboard.Section(f"{doc.name}: what it acts on", doc.effects, ["Step", "What",
                                                                                        "On"]))
        sections.append(dashboard.Section(f"{doc.name}: what it names", doc.depends,
                                          ["Type", "Object", "Where", "Exists"]))
    sections.append(dashboard.Section("Points to check", result.checks,
                                      ["Severity", "Workflow", "Where", "Check", "Details"]))
    return dashboard.Dashboard(
        title or "Workflows", dashboard.subtitle(result.data.origin), kpis, charts, tables, sections, READ_ME,
        colours={**{STARTS[k][1]: STARTS[k][0] for k in STARTS}, **{KINDS[k][1]: KINDS[k][0] for k in KINDS}},
        wide_pdf={"Value", "Inputs", "Next", "What", "When", "Details", "Where", "Object"},
        alert=lambda row: row.get("Severity") == WARNING or row.get("Exists") == "no")


def _figure(drawn: diagram.Diagram):
    def draw(width: float, height: float):
        return diagram.drawing(drawn, width, height)
    return draw


def settings_rows(result: Result) -> list[dict]:
    data = result.data
    rows = [{"Setting": "Read from", "Value": data.origin},
            {"Setting": "Workflows documented", "Value": ", ".join(d.name for d in result.docs)},
            {"Setting": "Workflows in the tenant", "Value": str(len(data.workflows))},
            {"Setting": "Objects that workflows can name, read",
             "Value": ", ".join(t for t in TYPE_ORDER if t in data.read) or "none"},
            {"Setting": "Workflow library",
             "Value": f"{len(data.library)} action(s), trigger(s) and operator(s)"
             if data.library else "not read: actions and triggers are named from their ids"},
            {"Setting": "Runs", "Value": "not read" if data.executions is None else
             f"the {RUNS} most recent per workflow"}]
    return rows + [{"Setting": "Note", "Value": note} for note in data.notes]


def write_xlsx(path: str, result: Result, title: str = "") -> str:
    return dashboard.write_xlsx(build_dashboard(result, title), path)


def write_pdf(path: str, result: Result, title: str = "", max_rows: int = 500) -> str:
    return dashboard.write_pdf(build_dashboard(result, title), path, max_rows)


# -- Word -----------------------------------------------------------------------------------------

DOCX_READING = [
    ("The workflow landscape", "what starts the workflows on the left, the workflows in the middle, what "
                               "they act on on the right; each numbered arrow is explained in the table "
                               "below the map."),
    ("The flow of a workflow", "its trigger at the top, then its steps in order; the branches of its "
                               "conditions are numbered and explained below the map."),
    ("Technical details", "the inputs of each step, the trigger's filter as written, and the identifiers "
                          "come last in each chapter: a step reads the trigger and the output of the steps "
                          "before it, so $.getIdentity.attributes.department reads 'attributes.department of "
                          "step Get Identity'."),
    ("Secrets", "passwords, tokens, client secrets and keys are hidden: (redacted)."),
    ("Colours", "red: a warning, probably wrong, or a failure; blue: information; green: good news or "
                "enabled; grey: disabled or not set."),
]
STATUS_TONES = {"Failed": "warn", "Completed": "ok"}
#: The trigger, for a reader; the other details of the trigger are technical.
PLAIN_TRIGGER = ("Starts", "Event", "Event description", "Only when", "Schedule", "Trigger name",
                 "Trigger description")


def _plural(count: int, noun: str, plural: str = "") -> str:
    return f"{count} {noun if count == 1 else plural or noun + 's'}"


def _table(document, rows: list[dict], columns: list[str], widths: list[float], **options) -> None:
    if rows:
        document.table(columns, [[row.get(c, "") for c in columns] for row in rows], widths, **options)
    else:
        document.paragraph("None.", style="Note")


#: What a workflow changes, by what it acts on (see :func:`_effect`).
CHANGES = {"Access": "changes access", "Accounts": "changes accounts", "Identities": "changes identities",
           "Lifecycle states": "sets lifecycle states",
           "Certification campaigns": "creates certification campaigns"}


def _acts_in_words(doc: WorkflowDoc) -> str:
    """What a workflow does to other things, in a sentence: "it changes accounts on Active Directory and
    calls servicenow.example.com"."""
    phrases = []
    for _, kind, _, target in doc.acts:
        if kind == NOTIFY:
            phrase = "sends emails" if target == "Emails" else f"sends messages ({target})"
        elif kind == CALL:
            phrase = f"calls {target}"
        elif kind == HUMAN:
            phrase = "asks someone to fill in a form or to approve"
        elif target.startswith("Accounts: "):
            phrase = f"changes accounts on {target[len('Accounts: '):]}"
        else:
            phrase = CHANGES.get(target, f"runs '{target}'")
        phrases.append(phrase)
    phrases = list(dict.fromkeys(phrases))
    if not phrases:
        return "It only reads data and changes nothing."
    return "It " + (", ".join(phrases[:-1]) + " and " + phrases[-1] if len(phrases) > 1 else phrases[0]) + "."


def _starts_in_words(doc: WorkflowDoc) -> str:
    trigger = dict(doc.trigger)
    if doc.kind == EVENT:
        event = trigger.get("Event", "").rsplit(" (", 1)[0] or "an event"
        only = f", {trigger['Only when']}" if trigger.get("Only when") else ""
        return f"when this happens: {event}{only}"
    if doc.kind == SCHEDULED:
        return f"on a schedule: {trigger.get('Schedule', doc.starts)}"
    if doc.kind == EXTERNAL:
        return "when another system calls its API"
    return "only when started by hand: it has no trigger"


def write_docx(path: str, result: Result, title: str = "") -> str:
    """The documentation as a Word document: what needs a review first, the landscape, then a chapter per
    workflow, in plain words with its technical details last."""
    from isc_reporter import word

    document = word.Document(title or "Workflows", dashboard.subtitle(result.data.origin))
    _docx_glance(document, result)
    document.contents()
    document.heading("About this document", 1)
    document.paragraph("This document describes the workflows of the tenant, as configured when it was "
                       "generated: what starts each one, its steps in order, what each step does, the data "
                       "it "
                       "reads, what it changes or sends, the objects it names and its recent runs. It was "
                       "rebuilt from the configuration by isc-reporter; nothing was changed in the tenant. "
                       "Each chapter starts in plain words, with what needs a review; the technical details "
                       "(inputs of the steps, filters, identifiers) come last.")
    for term, text in DOCX_READING:
        document.bullet(word.Run(term + ": ", bold=True), text)
    document.heading("Workflow landscape", 1)
    enabled = sum(1 for d in result.docs if d.enabled)
    document.paragraph(word.Run("In short. ", bold=True),
                       f"{_plural(len(result.docs), 'workflow')}, {enabled} of them enabled. The map shows "
                       "what "
                       f"starts them and what they act on, in {_plural(len(result.flows), 'flow')}.")
    if result.landscape.nodes:
        width, height = diagram.picture_size(result.landscape)
        document.picture(diagram.picture(result.landscape), "emf", width, height, "Workflow landscape",
                         max_height=440)
    _table(document, result.flows, ["#", "Workflow", "Acts on", "Does", "What"], [0.4, 2.2, 1.8, 1.6, 5])
    document.heading("The workflows", 2)
    _table(document, workflow_rows(result), ["Workflow", "Enabled", "Starts when", "Steps", "Acts on", "Runs",
                                             "Failures", "Warnings"], [2.4, 0.8, 2.6, 0.6, 2.6, 0.7, 0.8,
                                                                       0.8],
           fills={"Enabled": word.YES_NO}, alert={"Failures", "Warnings"})
    for doc in result.docs:
        _docx_workflow(document, doc)
    shared = [c for c in result.checks if not c["Workflow"]]
    document.heading("Across the workflows", 1)
    if shared:
        document.heading("Notes", 2)
        _table(document, shared, ["Severity", "Check", "Details"], [0.9, 2, 8],
               fills={"Severity": word.SEVERITY})
    document.heading("What was read", 2)
    document.properties([(row["Setting"], row["Value"]) for row in settings_rows(result)])
    return document.save(path)


def _docx_glance(document, result: Result) -> None:
    """The box on the first page: the figures, and the warnings."""
    from isc_reporter import word

    docs = result.docs
    warnings = [c for c in result.checks if c["Severity"] == WARNING]
    kinds = {kind: sum(1 for d in docs if d.kind == kind) for kind in STARTS}
    figures = (f"{_plural(len(docs), 'workflow')} documented, {sum(1 for d in docs if d.enabled)} of them "
               f"enabled: {kinds[EVENT]} start on an event, {kinds[SCHEDULED]} on a schedule, "
               f"{kinds[EXTERNAL]} "
               "when another system calls them.")
    runs = [d.workflow.get("executionCount") for d in docs]
    failures = [d.workflow.get("failureCount") for d in docs]
    if any(isinstance(r, int) for r in runs):
        figures += (f" Together they ran {sum(r for r in runs if isinstance(r, int)):,} times, and "
                    f"{sum(f for f in failures if isinstance(f, int)):,} runs failed.")
    bullets = [[word.Run(c["Check"] + ". ", bold=True), c["Details"],
                word.Run(f" ({', '.join(p for p in (c['Workflow'], c['Where']) if p)})", colour=word.MUTED)]
               for c in warnings[:6]]
    notes = [f"And {len(warnings) - 6} more warning(s)."] if len(warnings) > 6 else []
    notes.append("Each chapter starts with what needs a review in that workflow.")
    document.callout("At a glance: " + (_plural(len(warnings), "warning") + " to review" if warnings
                                        else "nothing needs a review"),
                     [figures], bullets, tone="warn" if warnings else "ok", notes=notes)


def _docx_workflow(document, doc: WorkflowDoc) -> None:
    from isc_reporter import word

    document.heading(doc.name, 1)
    card = dict(doc.card)
    summary = (f"This workflow {'runs' if doc.enabled else 'is disabled. When enabled, it runs'} "
               f"{_starts_in_words(doc)}. It has {_plural(len(doc.steps), 'step')}"
               + (f", with {_plural(len(doc.branches), 'branch', 'branches')}" if doc.branches else "")
               + f". {_acts_in_words(doc)}")
    if card.get("Runs"):
        failed = card.get("Failures") not in (None, "", "0")
        summary += f" It ran {card['Runs']} times" + (f"; {card['Failures']} runs failed." if failed
                                                       else ", without failure.")
    document.paragraph(word.Run("In short. ", bold=True), summary)
    if card.get("Description"):
        document.paragraph(word.Run("Its description. ", bold=True), card["Description"])
    document.review([(check, f"{details} ({where})" if where and where != "workflow" else details)
                     for severity, where, check, details in doc.checks if severity == WARNING],
                    sum(1 for c in doc.checks if c[0] != WARNING))
    failures = card.get("Failures", "")
    document.properties([pair for pair in doc.card if pair[0] not in ("Id", "Description")],
                        tones={"Enabled": word.YES_NO.get(card.get("Enabled", ""), ""),
                               "Failures": "warn" if failures not in ("", "0") else "",
                               "Last run": "warn" if card.get("Last run", "").endswith("(Failed)") else ""})
    document.heading("What starts it", 2)
    document.properties([(label, value.rsplit(" (", 1)[0] if label == "Event" else value)
                         for label, value in doc.trigger if label in PLAIN_TRIGGER])
    document.heading("Flow", 2)
    width, height = diagram.picture_size(doc.flow_map)
    document.picture(diagram.picture(doc.flow_map), "emf", width, height, f"Flow of the workflow {doc.name}",
                     max_height=440)
    if doc.branches:
        _table(document, doc.branches, ["#", "From", "To", "When"], [0.4, 2.2, 2.2, 6])
    document.heading("Steps", 2)
    _table(document, [{"#": row["#"], "Step": row["Step"],
                       "What it does": f"{row['Does']}: {row['Action']}" + (
                           f"\n{row['Description']}" if row["Description"] else ""),
                       "Next": row["Next"]} for row in doc.rows],
           ["#", "Step", "What it does", "Next"], [0.4, 2.4, 5.2, 3])
    document.heading("What it acts on", 2)
    _table(document, doc.effects, ["Step", "Does", "What", "On"], [2, 1.6, 5, 2])
    document.heading("What it reads", 2)
    _table(document, doc.reads, ["Data", "Read by"], [6, 4])
    document.heading("What it names", 2)
    _table(document, doc.depends, ["Type", "Object", "Where", "Exists"], [1.6, 3, 4, 1],
           fills={"Exists": word.EXISTS})
    if doc.runs:
        document.heading("Recent runs", 2)
        _table(document, doc.runs, ["Started", "Ended", "Status"], [3, 3, 2], fills={"Status": STATUS_TONES})
    document.heading("Points to check", 2)
    if doc.checks:
        document.table(["Severity", "Where", "Check", "Details"], [list(c) for c in doc.checks],
                       [0.9, 2, 2.2, 6], fills={"Severity": word.SEVERITY})
    else:
        document.paragraph("Nothing to check.", style="Note")
    document.heading("Technical details", 2)
    trigger = dict(doc.trigger)
    document.properties([("Id", card.get("Id", "")), ("Event", doc.event),
                         ("OAuth client", trigger.get("OAuth client", "")), ("URL", trigger.get("URL", ""))])
    if trigger.get("Filter"):
        document.code(trigger["Filter"], "The filter of the trigger, as written (JSONPath)")
    inputs = [{"Step": row["Step"], "Inputs": row["Inputs"]} for row in doc.rows if row["Inputs"]]
    _table(document, inputs, ["Step", "Inputs"], [2.4, 8.2], mono={"Inputs"}, caption="Inputs of the steps")


# -- HTML -----------------------------------------------------------------------------------------

TEMPLATE = "templates/workflows.html"
TABS = [("rows", "Steps"), ("branches", "Branches"), ("reads", "Reads"), ("effects", "Acts on"),
        ("depends", "Names"), ("runs", "Runs"), ("checks", "Checks"), ("definition", "Definition")]


def page_data(result: Result, title: str = "") -> dict:
    from isc_reporter.snapshot import to_json

    workflows = []
    for doc in result.docs:
        tables = {name: getattr(doc, name) for name, _ in TABS if name not in ("checks", "definition")}
        tables["checks"] = [{"Severity": s, "Where": w, "Check": c, "Details": d} for s, w, c,
                            d in doc.checks]
        steps = {step.id: {"name": step.name, "action": step.action, "does": KINDS[step.kind][1],
                           "description": step.description, "inputs": step.inputs,
                           "next": [_next_text(t, s, w, doc.steps) for t, s, w in step.next]}
                 for step in doc.steps.values()}
        workflows.append({"id": key(doc.workflow), "name": doc.name, "kind": doc.kind,
                          "kindLabel": STARTS[doc.kind][1], "colour": STARTS[doc.kind][0],
                          "enabled": doc.enabled,
                          "starts": doc.starts, "card": [list(p) for p in doc.card],
                          "trigger": [list(p) for p in doc.trigger], "map": diagram.svg_data(doc.flow_map),
                          "tables": tables, "steps": steps, "definition": to_json(doc.workflow),
                          "warnings": sum(1 for c in doc.checks if c[0] == WARNING)})
    return {"title": title or "Workflows", "subtitle": dashboard.subtitle(result.data.origin),
            "landscape": diagram.svg_data(result.landscape), "flows": result.flows,
            "summary": workflow_rows(result), "checks": result.checks, "tabs": [list(tab) for tab in TABS],
            "workflows": workflows,
            "starts": [{"kind": kind, "colour": colour, "label": label} for kind,
                       (colour, label) in STARTS.items()]}


def render(data: dict) -> str:
    """The page with *data* embedded (see :func:`isc_reporter.html_page.render`)."""
    return html_page.render(TEMPLATE, data, data.get("title", ""))


def write_html(path: str, result: Result, title: str = "") -> str:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render(page_data(result, title)))
    return path

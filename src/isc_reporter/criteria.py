"""Criteria that select identities or match accounts on identity attributes, or that read a source
directly: role and dimension membership, segment visibility, account and manager correlation.

The source migration analysis uses them. When identity attributes are computed from the old
source, whatever selects or matches on those attributes may behave differently after the switch
(identities gaining or losing a role and its access, accounts no longer correlated), and criteria
that read the old source itself must be rewritten for the new one.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from isc_reporter import attribute_usage
from isc_reporter.identity_profiles import INFO, WARNING

log = logging.getLogger("isc_reporter")

ROLE, DIMENSION, SEGMENT = "Role", "Role dimension", "Segment"
CORRELATION, MANAGER = "Account correlation", "Manager correlation"
TYPE_ORDER = (ROLE, DIMENSION, CORRELATION, MANAGER, SEGMENT)
ROLE_PAGE = 50                 # the roles and dimensions APIs return 50 items per call at most
PREFIX = "attribute."          # role criteria keys look like "attribute.department"
#: Columns of a finding: "Where" is the part of the object concerned (a criterion, a field...), "Definition"
#: the whole of it (all the criteria of the object...).
COLUMNS = ["Severity", "Type", "Object", "Enabled", "Where", "Uses", "Impact", "Action", "Definition"]


@dataclass
class Objects:
    """Configuration objects that may depend on a source. None means "not read"; *notes* says why.
    The criteria read here; :mod:`isc_reporter.source_usage` reads the others."""

    roles: list[dict] | None = None          # dynamic roles carry their "dimensions"
    segments: list[dict] | None = None
    sources: list[dict] | None = None        # with "correlationConfig" and "provisioningPolicies" when read
    notes: list[str] = field(default_factory=list)
    access_profiles: list[dict] | None = None
    sod_policies: list[dict] | None = None
    workflows: list[dict] | None = None
    rules: list[dict] | None = None          # connector rules, with their code
    password_policies: list[dict] | None = None
    entitlements: list[dict] | None = None   # of the old source (search documents)


# -- reading ----------------------------------------------------------------------------------


def fetch(isc, sources: bool = True) -> Objects:
    """Roles (with the dimensions of dynamic roles), segments and, with *sources*, sources (with their
    account correlation) from the tenant. A type that cannot be read is noted, and the analysis goes on.

    Roles and dimensions are read as the API sends them: the SDK models drop the ``values`` of a
    criterion (``jobCode EQUALS ["000200", "000017"]``), and the criteria would lose them."""
    from isc_reporter.api import call_or_none, error_message, list_all, model_json

    objects = Objects()
    objects.roles = fetch_roles(isc, objects.notes)
    try:
        objects.segments = [model_json(s) for s in list_all(isc.segments.list_segments_v1)]
    except Exception as exc:
        objects.notes.append(f"Segments not read ({error_message(exc)}).")
    if not sources:
        counts = ["not" if found is None else str(len(found)) for found in (objects.roles, objects.segments)]
        log.info("Criteria: %s role(s), %s segment(s) read", *counts)
        return objects
    try:
        listed = [model_json(s) for s in list_all(isc.sources.list_sources_v1)]
    except Exception as exc:
        objects.notes.append(f"Sources not read ({error_message(exc)}): correlation not analysed.")
    else:
        unread = []
        for source in listed:
            try:
                config = call_or_none(isc.sources.get_correlation_config_v1, id=source.get("id", ""))
            except Exception:
                unread.append(source.get("name", ""))
                continue
            if config is not None:
                source["correlationConfig"] = model_json(config)
        if unread:
            objects.notes.append(f"Account correlation not read for {len(unread)} source(s): "
                                 f"{', '.join(unread[:10])}{' ...' if len(unread) > 10 else ''}.")
        objects.sources = listed
    counts = ["not" if found is None else str(len(found))
              for found in (objects.roles, objects.segments, objects.sources)]
    log.info("Criteria: %s role(s), %s segment(s), %s source(s) read", *counts)
    return objects


def fetch_roles(isc, notes: list[str]) -> list[dict] | None:
    """The roles of the tenant, dynamic roles with their ``dimensions``, as the API sends them (see
    :func:`fetch`); None, with a note, when they cannot be read."""
    from isc_reporter.api import compact, error_message, list_json

    try:
        roles = compact(list_json(isc.roles.list_roles_v1_without_preload_content, page_size=ROLE_PAGE))
    except Exception as exc:
        notes.append(f"Roles not read ({error_message(exc)}).")
        return None
    for role in roles:
        if not role.get("dimensional"):
            continue
        try:
            role["dimensions"] = compact(list_json(
                isc.dimensions.list_dimensions_v1_without_preload_content, page_size=ROLE_PAGE,
                role_id=role.get("id", "")))
        except Exception as exc:
            notes.append(f"Dimensions of the role '{role.get('name', '')}' not read ({error_message(exc)}).")
    return roles


def load_files(paths: list[str]) -> Objects:
    """Roles, dimensions, segments and sources found in exported JSON files (a configuration export
    holds them as ROLE, SEGMENT and SOURCE objects). A type absent from the files is not analysed."""
    from isc_reporter.identity_profiles import iter_objects

    roles, dimensions, segments, sources = [], [], [], []
    for obj in iter_objects(paths):
        if "membership" in obj and obj.get("parentId"):
            dimensions.append(obj)
        elif "membership" in obj:
            roles.append(obj)
        elif "visibilityCriteria" in obj:
            segments.append(obj)
        elif "connector" in obj or "connectorAttributes" in obj:
            sources.append(obj)
    by_id = {role.get("id"): role for role in roles}
    for dimension in dimensions:
        if dimension["parentId"] in by_id:
            by_id[dimension["parentId"]].setdefault("dimensions", []).append(dimension)
    objects = Objects(roles or None, segments or None, sources or None)
    for kind, found in (("role", roles), ("segment", segments), ("source", sources)):
        if not found:
            objects.notes.append(f"No {kind} in the exported files: {kind} criteria not analysed.")
    return objects


# -- analysis ---------------------------------------------------------------------------------


def impacted_attributes(profiles: list[dict], transforms: dict[str, dict],
                        touched: dict[str, list[str]]) -> dict[str, str]:
    """Identity attributes whose values may change, with why: those computed from the old source
    (*touched*: attribute -> profiles), then those computed from them, until nothing is added."""
    impacted = {name: f"computed from the old source ({', '.join(where)})"
                for name, where in touched.items()}
    definitions = []
    for profile in profiles:
        config = profile.get("identityAttributeConfig") or {}
        definitions += [(m.get("identityAttributeName", ""), m.get("transformDefinition") or {})
                        for m in config.get("attributeTransforms") or []]
    known = {name for name, _ in definitions if name}
    changed = True
    while changed:
        changed = False
        lowered = {name.lower() for name in impacted}
        for name, definition in definitions:
            if not name or name.lower() in lowered:
                continue
            read = [attribute for attribute, _ in attribute_usage.references(definition, transforms, known)
                    if attribute.lower() in lowered]
            if read:
                impacted[name] = f"computed from '{read[0]}'"
                lowered.add(name.lower())
                changed = True
    return impacted


def old_source_attributes(objects: Objects, old) -> list[tuple[str, str]]:
    """``(account attribute of the old source, where)`` read by role criteria and by the manager
    correlation of the old source; they need a counterpart in the new source too."""
    found = []
    for role in objects.roles or []:
        for leaf in leaves((role.get("membership") or {}).get("criteria")):
            key = leaf.get("key") or {}
            if str(key.get("type", "")).upper() == "ACCOUNT" and old.id and key.get("sourceId") == old.id:
                found.append((key_attribute(key), f"role criteria: {role.get('name', '')}"))
    for source in objects.sources or []:
        account = (source.get("managerCorrelationMapping") or {}).get("accountAttributeName")
        if account and _is(source, old):
            found.append((account, "manager correlation"))
    return found


def findings(objects: Objects, impacted: dict[str, str], old, new, attributes: dict[str, dict]) -> list[dict]:
    """One row per criterion to review (see :data:`COLUMNS`), worst first."""
    names = {s.get("id", ""): s.get("name", "") for s in objects.sources or [] if s.get("id")}
    for source in (old, new):
        if source.id:
            names.setdefault(source.id, source.name)
    rows = []
    for role in objects.roles or []:
        enabled = role.get("enabled") is not False
        membership = role.get("membership") or {}
        if membership.get("criteria"):
            rows += _criteria_rows(ROLE, role.get("name", ""), enabled, membership["criteria"], impacted,
                                   old, new, attributes, names)
        for dimension in role.get("dimensions") or []:
            criteria = (dimension.get("membership") or {}).get("criteria")
            if criteria:
                rows += _criteria_rows(DIMENSION, f"{role.get('name', '')} / {dimension.get('name', '')}",
                                       enabled, criteria, impacted, old, new, attributes, names)
    for segment in objects.segments or []:
        rows += _segment_rows(segment, impacted)
    for source in objects.sources or []:
        if not _is(source, new):
            rows += _correlation_rows(source, impacted, old, new, attributes)
    rows.sort(key=lambda r: (r["Severity"] != WARNING, TYPE_ORDER.index(r["Type"]), r["Object"].lower()))
    return rows


def _criteria_rows(kind, name, enabled, criteria, impacted, old, new, attributes, names) -> list[dict]:
    full = criteria_text(criteria, names)
    rows = []
    for leaf in leaves(criteria):
        key = leaf.get("key") or {}
        key_type = str(key.get("type", "")).upper()
        attribute = key_attribute(key)
        if key_type == "IDENTITY":
            reason = _lookup(impacted, attribute)
            if reason is None:
                continue
            uses = f"identity attribute '{attribute}'"
            subject = "role" if kind == ROLE else "dimension"
            impact = (f"Identity attribute {reason}: if its values change, identities gain or lose the "
                      f"{subject} (and its access) at the next identity refresh.")
            found = leaf_values(leaf) or [""]
            said = (f'the value "{found[0]}"' if len(found) == 1
                    else "the values " + ", ".join(f'"{value}"' for value in found))
            action = f"Check that the new source gives {said} to the same identities."
        elif old.id and key.get("sourceId") == old.id and key_type in ("ACCOUNT", "ENTITLEMENT"):
            if key_type == "ACCOUNT":
                uses = f"{old.name} account attribute '{attribute}'"
                target = (attributes.get(attribute) or {}).get("new_attribute")
                action = (f"Rewrite on {new.name}: {new.name}.{target}" if target
                          else _pending("Rewrite", new, attribute))
            else:
                uses = f"{old.name} entitlement '{attribute}'"
                action = f"Rewrite with the matching entitlement of {new.name}."
            impact = ("Reads the old source: once its accounts are gone the criterion no longer matches, "
                      "and the members lose the role and its access.")
        else:
            continue
        rows.append(_row(WARNING if enabled else INFO, kind, name, "yes" if enabled else "no",
                         _leaf_text(leaf, names), uses, impact, action, full))
    return rows


def _segment_rows(segment: dict, impacted: dict[str, str]) -> list[dict]:
    expression = (segment.get("visibilityCriteria") or {}).get("expression")
    full = segment_text(expression)
    rows = []
    for leaf in _segment_leaves(expression):
        attribute = leaf.get("attribute", "")
        reason = _lookup(impacted, attribute)
        if reason is not None:
            active = "no" if segment.get("active") is False else "yes"
            rows.append(_row(INFO, SEGMENT, segment.get("name", ""), active,
                             segment_text(leaf), f"identity attribute '{attribute}'",
                             f"Identity attribute {reason}: who can see and request the access of this "
                             "segment depends on it.",
                             "Check that the new values still match the segment.", full))
    return rows


def _correlation_rows(source, impacted, old, new, attributes) -> list[dict]:
    name = source.get("name", "")
    assignments = (source.get("correlationConfig") or {}).get("attributeAssignments") or []
    pairs = [f"{a.get('property', '')} = {a.get('value', '')}" for a in assignments]
    full = " AND ".join(pairs)
    manager = source.get("managerCorrelationMapping") or {}
    account, identity = manager.get("accountAttributeName", ""), manager.get("identityAttributeName", "")
    manager_text = f"{name}.{account} = identity.{identity}"
    rows = []
    if _is(source, old):
        for pair in pairs:
            rows.append(_row(INFO, CORRELATION, name, "", pair, f"the correlation of {old.name}",
                             f"Joins the accounts of {old.name} to identities.",
                             f"Recreate it on {new.name} (with its attribute names) before the first "
                             "aggregation, so that its accounts join the existing identities.", full))
        if account and identity:
            target = (attributes.get(account) or {}).get("new_attribute")
            action = (f"Recreate on {new.name}: {new.name}.{target} = identity.{identity}" if target
                      else _pending("Recreate", new, account))
            rows.append(_row(INFO, MANAGER, name, "", manager_text,
                             f"{old.name} account attribute '{account}'",
                             "Finds the manager of each identity.", action, manager_text))
        return rows
    for pair, assignment in zip(pairs, assignments, strict=True):
        # The API does not say which side is the identity attribute: both are checked.
        sides = [side for side in (assignment.get("property"), assignment.get("value")) if side]
        hit = next((side for side in sides if _lookup(impacted, side)), None)
        if hit:
            rows.append(_row(WARNING, CORRELATION, name, "", pair, f"identity attribute '{hit}'",
                             f"Identity attribute {_lookup(impacted, hit)}: if its values change, accounts "
                             f"of {name} may stop correlating (orphan accounts) or match another identity.",
                             "Compare its values before and after on a sample, then check the uncorrelated "
                             "accounts of this source after the switch.", full))
    reason = _lookup(impacted, identity) if identity else None
    if account and reason:
        rows.append(_row(WARNING, MANAGER, name, "", manager_text, f"identity attribute '{identity}'",
                         f"Identity attribute {reason}: the managers found through it may change.",
                         "Check the managers of a sample of identities after the switch.", manager_text))
    return rows


def _pending(verb: str, new, attribute: str) -> str:
    return f"{verb} on {new.name} once '{attribute}' has a counterpart in attribute-mapping.csv."


def _row(*values) -> dict:
    """A Criteria sheet row from its values, in the order of :data:`COLUMNS`."""
    return dict(zip(COLUMNS, values, strict=True))


def _is(source: dict, ref) -> bool:
    same_id = bool(ref.id) and source.get("id") == ref.id
    return same_id or str(source.get("name", "")).lower() == ref.name.lower()


def _lookup(impacted: dict[str, str], attribute: str) -> str | None:
    lowered = attribute.lower()
    return next((why for name, why in impacted.items() if name.lower() == lowered), None)


# -- readable criteria ------------------------------------------------------------------------


def key_attribute(key: dict) -> str:
    prop = str(key.get("property") or "")
    return prop[len(PREFIX):] if prop.startswith(PREFIX) else prop


def leaf_values(leaf: dict) -> list[str]:
    """The values of a single criterion: its ``stringValue``, or the list of its ``values`` (``jobCode
    EQUALS ["000200", "000017"]``: one of them; ``NOT_EQUALS``: none of them). Empty values are left out."""
    found = [leaf.get("stringValue")]
    if isinstance(leaf.get("values"), list):
        found += leaf["values"]
    out = []
    for value in found:
        if value not in (None, "") and str(value) not in out:
            out.append(str(value))
    return out


def leaves(node):
    """The single criteria (one attribute, one operation, one value or a list of them) of a role or
    dimension."""
    if not isinstance(node, dict):
        return
    if isinstance(node.get("children"), list) and node["children"]:
        for child in node["children"]:
            yield from leaves(child)
    elif isinstance(node.get("key"), dict):
        yield node


def _leaf_text(leaf: dict, names: dict[str, str]) -> str:
    key = leaf.get("key") if isinstance(leaf.get("key"), dict) else {}
    key_type = str(key.get("type", "")).upper()
    if key_type in ("ACCOUNT", "ENTITLEMENT"):
        source = names.get(key.get("sourceId") or "", key.get("sourceId") or "?")
        subject = f"{'entitlement ' if key_type == 'ENTITLEMENT' else ''}{source}.{key_attribute(key)}"
    else:
        subject = f"identity.{key_attribute(key)}"
    found = leaf_values(leaf)
    value = (f'"{found[0]}"' if len(found) == 1 else "[" + ", ".join(f'"{v}"' for v in found) + "]" if found
             else '""')
    return f'{subject} {str(leaf.get("operation", "")).upper()} {value}'


def criteria_text(node, names: dict[str, str], depth: int = 0) -> str:
    """Readable form of role or dimension criteria, e.g. ``identity.department EQUALS "Finance"``; a list of
    values between square brackets: ``identity.jobCode EQUALS ["000200", "000017"]``."""
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("children"), list) and node["children"]:
        operation = str(node.get("operation") or "AND").upper()
        parts = [part for part in (criteria_text(c, names, depth + 1) for c in node["children"]) if part]
        joined = f" {operation} ".join(parts)
        return f"({joined})" if depth and len(parts) > 1 else joined
    return _leaf_text(node, names) if isinstance(node.get("key"), dict) else ""


#: The operations of role criteria, in words.
OPERATION_WORDS = {"EQUALS": "is", "NOT_EQUALS": "is not", "CONTAINS": "contains",
                   "DOES_NOT_CONTAIN": "does not contain", "STARTS_WITH": "starts with",
                   "ENDS_WITH": "ends with", "GREATER_THAN": "is greater than", "LESS_THAN": "is less than",
                   "GREATER_THAN_EQUALS": "is at least", "LESS_THAN_EQUALS": "is at most"}


def attribute_words(name: str) -> str:
    """An identity attribute for a reader: ``cloudLifecycleState`` -> "lifecycle state", ``jobCode`` ->
    "job code"."""
    if name.lower() == "cloudlifecyclestate":
        return "lifecycle state"
    if not re.fullmatch(r"[A-Za-z0-9]+", name):
        return name
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower()


#: The values of a list said in full; beyond, the first ones and how many more.
LIST_LIMIT = 8


def _subject(leaf: dict, names: dict[str, str]) -> str:
    key = leaf.get("key") if isinstance(leaf.get("key"), dict) else {}
    key_type = str(key.get("type", "")).upper()
    if key_type in ("ACCOUNT", "ENTITLEMENT"):
        source = names.get(key.get("sourceId") or "", key.get("sourceId") or "?")
        kind = "entitlement" if key_type == "ENTITLEMENT" else "account attribute"
        return f"the {kind} {key_attribute(key)} on {source}"
    return attribute_words(key_attribute(key))


#: The operations negating another: with a list of values, none of them must match.
NEGATIONS = {"NOT_EQUALS": "EQUALS", "DOES_NOT_CONTAIN": "CONTAINS"}


def _leaf_words(leaf: dict, names: dict[str, str], limit: int | None = LIST_LIMIT) -> str:
    """One criterion for a reader; with a list of values, ``job code is '000200', '000017' or '000120'``
    (``is neither 'a' nor 'b'``, ``does not contain 'a', 'b' or 'c'`` for a negation)."""
    operation = str(leaf.get("operation", "")).upper()
    verb = OPERATION_WORDS.get(operation, operation.lower().replace("_", " "))
    found = leaf_values(leaf) or [""]
    subject = _subject(leaf, names)
    if len(found) == 1:
        return f"{subject} {verb} '{found[0]}'"
    return f"{subject} {_several(operation, found, limit)}"


def _several(operation: str, values: list[str], limit: int | None) -> str:
    """An operation on several values, without its subject: ``is 'a' or 'b'``, ``is none of 'a', 'b' and
    'c'``."""
    positive = NEGATIONS.get(operation, operation)
    verb = OPERATION_WORDS.get(positive, positive.lower().replace("_", " "))
    counted = "one of " if limit is not None and len(values) > limit else ""
    if operation not in NEGATIONS:
        return f"{verb} {counted}{_listed(values, 'or', limit)}"
    if operation == "NOT_EQUALS" and len(values) == 2:
        return f"is neither '{values[0]}' nor '{values[1]}'"
    if operation == "NOT_EQUALS":
        return f"is none of {_listed(values, 'and', limit)}"
    negative = OPERATION_WORDS.get(operation, operation.lower().replace("_", " "))
    return f"{negative} {'any of ' if counted else ''}{_listed(values, 'or', limit)}"


def _listed(values: list[str], last: str, limit: int | None = LIST_LIMIT) -> str:
    """``'a', 'b' or 'c'``; beyond *limit* values (:data:`LIST_LIMIT`; None: no limit), how many, and the
    first ones between brackets: ``400 values ('a', 'b'... and 392 more)``."""
    quoted = [f"'{value}'" for value in values]
    if limit is not None and len(quoted) > limit:
        return f"{len(quoted)} values ({', '.join(quoted[:limit])} and {len(quoted) - limit} more)"
    return ", ".join(quoted[:-1]) + f" {last} {quoted[-1]}" if len(quoted) > 1 else quoted[0]


def _same(leaf, operation: str) -> str | None:
    """The key of a leaf, as text, when it has *operation*: leaves on the same key are said together."""
    if not isinstance(leaf, dict) or leaf.get("children") or not isinstance(leaf.get("key"), dict):
        return None
    if str(leaf.get("operation", "")).upper() != operation:
        return None
    return repr(sorted((str(k), str(v)) for k, v in leaf["key"].items()))


def criteria_words(node, names: dict[str, str] | None = None, depth: int = 0,
                   limit: int | None = LIST_LIMIT) -> str:
    """Role or dimension criteria for a reader: ``department is 'Finance' and lifecycle state is 'active'``.
    Alternatives on one attribute are said once (``department is 'Sales' or 'Finance'``, ``lifecycle state is
    neither 'inactive' nor 'terminated'``), and a long list of them in short (``department is one of 400
    values ('A', 'B'... and 392 more)``; every value with *limit* None)."""
    names = names or {}
    if not isinstance(node, dict):
        return ""
    children = node.get("children")
    if not (isinstance(children, list) and children):
        return _leaf_words(node, names, limit) if isinstance(node.get("key"), dict) else ""
    either = str(node.get("operation") or "AND").upper() == "OR"
    operation = "EQUALS" if either else "NOT_EQUALS"
    groups: dict[str, list[dict]] = {}
    order: list = []
    for child in children:
        same = _same(child, operation)
        if same is None:
            order.append(child)
        elif same in groups:
            groups[same].append(child)
        else:
            groups[same] = [child]
            order.append(same)
    parts = []
    for item in order:
        if not isinstance(item, str):
            parts.append(criteria_words(item, names, depth + 1, limit))
            continue
        leaves = groups[item]
        if len(leaves) == 1:
            parts.append(_leaf_words(leaves[0], names, limit))
            continue
        values = []
        for leaf in leaves:
            values += [value for value in leaf_values(leaf) or [""] if value not in values]
        parts.append(f"{_subject(leaves[0], names)} {_several(operation, values, limit)}"
                     if len(values) > 1 else _leaf_words(leaves[0], names, limit))
    parts = [part for part in parts if part]
    joined = (" or " if either else " and ").join(parts)
    return f"({joined})" if depth and len(parts) > 1 else joined


# -- criteria to write back -------------------------------------------------------------------

#: The levels of role criteria the API accepts: an operation, the operations under it, then single criteria.
MAX_LEVELS = 3
ACCOUNT_TYPES = ("ACCOUNT", "ENTITLEMENT")


def api_form(node):
    """Role or dimension criteria as the API takes them back (``PATCH /roles/{id}``, path
    ``/membership/criteria``): ``operation``, ``key``, ``values`` (a list of values) or ``stringValue`` (one
    value) and ``children``, without empty fields."""
    if not isinstance(node, dict):
        return node
    out = {}
    for name in ("operation", "key", "values", "stringValue", "children"):
        value = node.get(name)
        if name == "key" and isinstance(value, dict):
            value = {k: v for k, v in value.items() if v is not None} or None
        elif name == "values" and isinstance(value, list):
            value = value or None
        elif name == "children" and isinstance(value, list):
            value = [api_form(child) for child in value] or None
        if value is not None:
            out[name] = value
    return out


def _single(node) -> bool:
    """True for one criterion (an attribute, an operation, a value), False for an operation on others."""
    return not (isinstance(node.get("children"), list) and node["children"])


def _operation(node) -> str:
    return str(node.get("operation") or "").upper()


def reads_source(leaf: dict, source_id: str) -> bool:
    """True when *leaf* is on an account attribute or an entitlement of the source *source_id*."""
    key = leaf.get("key") if isinstance(leaf.get("key"), dict) else {}
    return (bool(source_id) and key.get("sourceId") == source_id
            and str(key.get("type", "")).upper() in ACCOUNT_TYPES)


def levels(node) -> int:
    """How many levels *node* has: 1 for a single criterion."""
    if not isinstance(node, dict) or _single(node):
        return 1
    return 1 + max(levels(child) for child in node["children"])


def _flat(node: dict) -> dict:
    """*node* with an operation under the same operation merged into it: ``a AND (b AND c)`` ->
    ``a AND b AND c``."""
    if _single(node):
        return node
    merged = []
    for child in map(_flat, node["children"]):
        if not _single(child) and _operation(child) == _operation(node):
            merged += child["children"]
        else:
            merged.append(child)
    return {**node, "children": merged}


def with_new_source(node: dict, old_id: str, new_id: str, counterpart) -> dict:
    """Criteria met through the old source or through the new one: each criterion on an account
    attribute or an entitlement of the old source gets its alternative on the new one, and the result
    stays within the :data:`MAX_LEVELS` levels the API accepts. *node* is in :func:`api_form`;
    ``counterpart(key type, attribute)`` gives the attribute on the new source, or None to keep its name.

    ``a AND old.x`` -> ``a AND (old.x OR new.y)``; ``(a AND old.x) OR b`` -> ``(a AND old.x) OR (a AND
    new.y) OR b``; an alternative already there is not added twice."""

    def swap(leaf: dict) -> dict:
        key = leaf["key"]
        attribute = key_attribute(key)
        target = counterpart(str(key.get("type", "")).upper(), attribute) or attribute
        prefix = PREFIX if str(key.get("property") or "").startswith(PREFIX) else ""
        return {**leaf, "key": {**key, "property": prefix + target, "sourceId": new_id}}

    def swapped(item: dict) -> dict:
        if _single(item):
            return swap(item) if reads_source(item, old_id) else item
        return {**item, "children": [swapped(child) for child in item["children"]]}

    def expand(item: dict) -> dict:
        if _single(item):
            if not reads_source(item, old_id):
                return item
            return {"operation": "OR", "children": [item, swap(item)]}
        if _operation(item) == "OR":
            children = []
            for child in item["children"]:
                children.append(child)
                other = swapped(child)
                if other != child and other not in item["children"] and other not in children:
                    children.append(other)               # right after the criterion it stands for
            return {**item, "children": children}
        return {**item, "children": [expand(child) for child in item["children"]]}

    return expand(_flat(node))


def _segment_leaves(expression):
    if not isinstance(expression, dict):
        return
    children = expression.get("children")
    if isinstance(children, list) and children:
        for child in children:
            yield from _segment_leaves(child)
    elif expression.get("attribute"):
        yield expression


def segment_text(expression) -> str:
    """Readable form of segment visibility criteria."""
    if not isinstance(expression, dict):
        return ""
    children = expression.get("children")
    if isinstance(children, list) and children:
        parts = [part for part in (segment_text(c) for c in children) if part]
        return f" {expression.get('operator') or 'AND'} ".join(parts)
    value = (expression.get("value") or {}).get("value", "")
    return f'identity.{expression.get("attribute", "")} {expression.get("operator", "")} "{value}"'

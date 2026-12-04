"""Role analysis: what the criteria of the roles select on, for an HR source migration, and how to have
fewer roles. Changes nothing.

* **Attributes and values**: each identity attribute (or account attribute, or entitlement) that the criteria
  of the roles and dimensions read, each value they compare it with, how many roles use that value and which
  ones, how many identities have it today, and the values no identity has: an old value, or one whose format
  changed (the close values the identities have are given).
* **Migration**: with the source being replaced (``--old-source``), the identity attributes computed from it,
  whose values may change. ``value-mapping.csv`` lists every value the criteria use, for the HR team to give
  its new value; given back (``--value-map``), the criteria with the new values, in the JSON the API takes.
* **Optimization**: roles to merge (same criteria, same access, same identities) or to delete (disabled,
  granting nothing, selecting nobody, covered by another role), and how many roles fewer that makes.

Identities are selected as :mod:`isc_reporter.role_impact` evaluates criteria (case ignored; a list of
values: one of them), with the set of identities of each value: thousands of roles over tens of thousands of
identities take seconds.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from isc_reporter import criteria, dashboard
from isc_reporter.attribute_report import normal
from isc_reporter.criteria import (
    DIMENSION,
    NEGATIONS,
    OPERATION_WORDS,
    ROLE,
    key_attribute,
    leaf_values,
    leaves,
)
from isc_reporter.csvio import Column, read_rows, write_table
from isc_reporter.errors import UsageError
from isc_reporter.query import quote
from isc_reporter.role_impact import SUPPORTED, compare
from isc_reporter.role_impact import values as held_values

log = logging.getLogger("isc_reporter")

#: The key of a criterion: (IDENTITY, ACCOUNT or ENTITLEMENT, source id, attribute in lower case).
Key = tuple[str, str, str]
KINDS = {"IDENTITY": "Identity attribute", "ACCOUNT": "Account attribute", "ENTITLEMENT": "Entitlement"}
POSITIVE = ("EQUALS", "CONTAINS", "STARTS_WITH", "ENDS_WITH")
#: In value-mapping.csv, the new value that removes a value from the criteria.
REMOVED = "(none)"
#: Values the identities have that no role uses are listed for the attributes with at most this many values.
UNUSED_LIMIT = 1000
#: Close values are looked for among at most this many values of an attribute; nearly the same values (a
#: letter apart) among at most :data:`FUZZY_LIMIT`.
CLOSE_LIMIT, FUZZY_LIMIT = 20000, 5000

HELD, NOT_HELD, NOT_CHECKED = "Held by identities", "No identity has it", "Not checked"
CHECK_FILLS = {HELD: "E2EFDA", NOT_HELD: "F8CBAD", NOT_CHECKED: "EDEDED"}

# Suggestions, in the order they are counted: a role deleted is not merged, a role merged is not covered.
NOTHING, DISABLED, NOBODY = "Grants nothing", "Disabled", "Selects no identity"
DUPLICATE, SAME_CRITERIA, SAME_ACCESS = "Duplicate roles", "Same criteria", "Same access"
NEW_SAME, SAME_IDENTITIES = "Same criteria with the new values", "Same identities"
COVERED = "Covered by another role"
SIMILAR, ONE, ALWAYS = "Similar roles", "Selects one identity", "Condition always met"
SUGGESTIONS = (NOTHING, DISABLED, NOBODY, DUPLICATE, SAME_CRITERIA, SAME_ACCESS, NEW_SAME, SAME_IDENTITIES,
               COVERED, SIMILAR, ONE, ALWAYS)
CONFIGURATION, TODAY, MAPPING = "Configuration", "Today's identities", "Value mapping"
BASIS_FILLS = {CONFIGURATION: "E2EFDA", TODAY: "FFF2CC", MAPPING: "DDEBF7"}

# The status of the criteria of a role with the new values.
UNCHANGED, TO_UPDATE, TO_COMPLETE, BY_HAND = "unchanged", "to update", "to complete", "to rewrite by hand"
STATUS_FILLS = {UNCHANGED: "EDEDED", TO_UPDATE: "E2EFDA", TO_COMPLETE: "F8CBAD", BY_HAND: "F8CBAD"}
DRAFTS = "new-criteria"
MAPPING_FILE = "value-mapping.csv"

VALUE_MAP_SCHEMA = {
    "attribute": Column(("attribut", "identity attribute", "identity_attribute", "attribute name")),
    "value": Column(("old value", "old_value", "current value", "valeur", "ancienne valeur")),
    "new_value": Column(("new value", "new_value", "nouvelle valeur", "nouvelle_valeur")),
    # written in the file for its readers, ignored when it is read back
    "display": Column(("display name",)), "change": Column(("changes with the migration",)),
    "roles": Column(()), "identities": Column(()),
}


# -- reading ------------------------------------------------------------------------------


@dataclass
class RoleData:
    roles: list[dict]                             # as the roles API sends them, with their "dimensions"
    identities: list[dict] | None = None          # search documents; None: not read
    # source id -> identity id -> attributes of its accounts, for the sources the criteria read
    accounts: dict[str, dict[str, list[dict]]] = field(default_factory=dict)
    access_read: bool = False                     # the identities were read with their access
    sources: dict[str, str] = field(default_factory=dict)       # source id -> name
    profiles: list[dict] = field(default_factory=list)
    transforms: dict[str, dict] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)        # identity attribute -> display name
    old_source: str = ""                          # the name of the source being replaced, when given
    # (attribute, value) in lower case -> the new values ([]: removed; None: to define); None: no map given
    value_map: dict[tuple[str, str], list[str] | None] | None = None
    query: str = "*"
    notes: list[str] = field(default_factory=list)
    origin: str = ""


def used_keys(roles: list[dict]) -> dict[Key, str]:
    """The keys the criteria of the roles and dimensions read, with the attribute as first written."""
    found: dict[Key, str] = {}
    for unit in units(roles):
        for leaf in leaves(unit.node):
            found.setdefault(key_of(leaf), key_attribute(leaf["key"]))
    return found


def fetch(isc, query: str = "*", identities: bool = True, old_source: str = "") -> RoleData:
    """The roles, the sources (their names), the identity profiles and transforms (where each attribute comes
    from) and, with *identities*, the identities matching *query* with the accounts and the access the
    criteria read."""
    from isc_reporter.api import error_message, list_all, model_json
    from isc_reporter.identity_profiles import fetch as fetch_profiles
    from isc_reporter.search import search_all

    notes: list[str] = []
    roles = criteria.fetch_roles(isc, notes)
    if roles is None:
        raise UsageError(" ".join(notes))
    log.info("%d role(s) read, %d with dimensions", len(roles), sum(bool(r.get("dimensions")) for r in roles))
    data = RoleData(roles, query=query, notes=notes, origin=isc.base_url, old_source=old_source)
    try:
        data.sources = {s.id: s.name for s in list_all(isc.sources.list_sources_v1)}
    except Exception as exc:
        notes.append(f"Sources not read ({error_message(exc)}): account criteria show the id of their "
                     "source.")
    try:
        data.profiles, data.transforms, data.labels = fetch_profiles(isc)
    except Exception as exc:
        notes.append(f"Identity profiles not read ({error_message(exc)}): where the attributes come from is "
                     "not shown.")
    if not identities:
        return data
    keys = used_keys(roles)
    data.access_read = any(key[0] == "ENTITLEMENT" for key in keys)
    includes = ["id", "name", "displayName", "attributes", "identityProfile"]
    log.info("Reading the identities matching %s", query)
    data.identities = search_all(isc, "identities", query, sort_field=None, include_nested=data.access_read,
                                 includes=includes + (["access"] if data.access_read else []),
                                 progress=lambda n: n % 5000 == 0 and log.info("%d identities so far", n))
    log.info("%d identit(ies) read", len(data.identities))
    for source in sorted({key[1] for key in keys if key[0] == "ACCOUNT" and key[1]}):
        name = data.sources.get(source, source)
        try:
            by_identity: dict[str, list[dict]] = defaultdict(list)
            for account in list_all(isc.accounts.list_accounts_v1, filters=f"sourceId eq {quote(source)}"):
                account = model_json(account)
                if account.get("identityId"):
                    by_identity[account["identityId"]].append(account.get("attributes") or {})
        except Exception as exc:
            notes.append(f"Accounts of {name} not read ({error_message(exc)}): the roles whose criteria read "
                         "them are not evaluated.")
            continue
        data.accounts[source] = dict(by_identity)
        log.info("%s: %d identit(ies) with an account", name, len(by_identity))
    return data


def load_files(paths: list[str], old_source: str = "") -> RoleData:
    """The roles, sources, identity profiles and transforms of exported JSON files (a snapshot); the
    identities are not in them."""
    from isc_reporter.identity_profiles import is_transform, iter_objects, load_names

    objects = criteria.load_files(paths)
    if not objects.roles:
        raise UsageError("no role in the given files")
    profiles, transforms = [], {}
    for obj in iter_objects(paths):
        if "identityAttributeConfig" in obj:
            profiles.append(obj)
        elif is_transform(obj):
            transforms[obj["name"]] = obj
    notes = ["Identities not read (exported files): how many identities have each value, and the roles that "
             "select nobody, are not shown."]
    if not profiles:
        notes.append("No identity profile in the files: where the attributes come from is not shown.")
    sources = {s.get("id", ""): s.get("name", "") for s in objects.sources or []}
    origin = ", ".join(os.path.basename(os.path.normpath(path)) for path in paths)
    return RoleData(objects.roles, sources=sources, profiles=profiles, transforms=transforms,
                    labels=load_names(paths), old_source=old_source, notes=notes, origin=origin)


def read_value_map(path: str) -> dict[tuple[str, str], list[str] | None]:
    """``value-mapping.csv`` with the new values: (attribute, value) in lower case -> the new values (several
    separated by ``|``; ``(none)``: removed from the criteria; empty: still to define)."""
    found = read_rows(path, VALUE_MAP_SCHEMA)
    missing = [column for column in ("attribute", "value", "new_value") if column not in found.columns]
    if missing:
        raise UsageError(f"{path}: column(s) {', '.join(missing)} missing (Attribute;Value;New value)")
    out: dict[tuple[str, str], list[str] | None] = {}
    for row in found.rows:
        if not row.get("attribute") or not row.get("value"):
            continue
        new = row.get("new_value", "")
        if not new:
            out[(row["attribute"].lower(), row["value"].lower())] = None
        elif new.strip().lower() == REMOVED:
            out[(row["attribute"].lower(), row["value"].lower())] = []
        else:
            out[(row["attribute"].lower(), row["value"].lower())] = [v.strip() for v in new.split("|")
                                                                     if v.strip()]
    return out


# -- roles and their criteria -------------------------------------------------------------


def key_of(leaf: dict) -> Key:
    key = leaf.get("key") if isinstance(leaf.get("key"), dict) else {}
    kind = str(key.get("type") or "IDENTITY").upper()
    return kind, "" if kind == "IDENTITY" else str(key.get("sourceId") or ""), key_attribute(key).lower()


@dataclass
class Unit:
    """A role, or a dimension of a role: what has membership criteria."""

    kind: str                                   # ROLE or DIMENSION
    name: str
    role: dict
    holder: dict                                # the role, or the dimension
    members: frozenset[str] | None = None       # the identities its criteria select; None: not evaluated
    not_evaluated: str = ""
    new_node: dict | None = None                # the criteria with the new values
    to_define: list[tuple[str, str]] = field(default_factory=list)
    status: str = ""                            # with the new values (UNCHANGED...)
    draft: str = ""

    @property
    def node(self) -> dict | None:
        found = (self.holder.get("membership") or {}).get("criteria")
        return found if isinstance(found, dict) and (found.get("children") or found.get("key")) else None

    @property
    def enabled(self) -> bool:
        return self.role.get("enabled") is not False

    @property
    def access(self) -> frozenset:
        return access_of(self.holder)


def access_of(holder: dict) -> frozenset:
    return frozenset([("ACCESS_PROFILE", ref["id"]) for ref in holder.get("accessProfiles") or []
                      if isinstance(ref, dict) and ref.get("id")]
                     + [("ENTITLEMENT", ref["id"]) for ref in holder.get("entitlements") or []
                        if isinstance(ref, dict) and ref.get("id")])


def units(roles: list[dict]) -> list[Unit]:
    out = []
    for role in sorted(roles, key=lambda r: str(r.get("name", "")).lower()):
        out.append(Unit(ROLE, str(role.get("name", "")), role, role))
        for dimension in role.get("dimensions") or []:
            name = f"{role.get('name', '')} / {dimension.get('name', '')}"
            out.append(Unit(DIMENSION, name, role, dimension))
    return out


def canonical(node):
    """Criteria in a form where the order does not count: two criteria that differ only in how they are
    written (the order of their parts, an operation inside the same operation, one value per criterion or a
    list of them, the case of the values) have the same form."""
    if not isinstance(node, dict):
        return None
    children = node.get("children")
    if not (isinstance(children, list) and children):
        if not isinstance(node.get("key"), dict):
            return None
        values = tuple(sorted({value.lower() for value in leaf_values(node)} or {""}))
        return "leaf", key_of(node), str(node.get("operation") or "").upper(), values
    operation = str(node.get("operation") or "AND").upper()
    flat = []
    for child in (canonical(c) for c in children):
        if child is not None and child[0] == operation:
            flat += child[1]
        elif child is not None:
            flat.append(child)
    # "a or b" on one attribute is one criterion with the list of values; so is "neither a nor b"
    joined = POSITIVE if operation == "OR" else tuple(NEGATIONS)
    lists: dict[tuple, set] = {}
    rest = []
    for child in flat:
        if child[0] == "leaf" and child[2] in joined:
            lists.setdefault((child[1], child[2]), set()).update(child[3])
        else:
            rest.append(child)
    rest += [("leaf", key, op, tuple(sorted(values))) for (key, op), values in lists.items()]
    found = frozenset(rest)
    if len(found) == 1:
        return next(iter(found))
    return (operation, found) if found else None


def shape(form):
    """A :func:`canonical` form without its values: the attributes and operations of the criteria."""
    if form is None:
        return None
    if form[0] == "leaf":
        return "leaf", form[1], form[2]
    return form[0], frozenset(shape(child) for child in form[1])


def _conjunction(node: dict) -> list[dict] | None:
    """The single criteria of *node* when it is one, or an AND of single criteria; otherwise None."""
    flat = criteria._flat(criteria.api_form(node))
    if not flat.get("children"):
        return [flat] if flat.get("key") else None
    if str(flat.get("operation") or "AND").upper() != "AND":
        return None
    if any(child.get("children") for child in flat["children"]):
        return None
    return list(flat["children"])


def merged(nodes: list[dict]) -> dict | None:
    """Criteria met when one of *nodes* is (in the form the API takes). Criteria alike but for the values of
    one criterion give that criterion with all of their values (``department is 'A' or 'B' and ...``); others
    an OR of them, or None when that would go beyond the levels ISC accepts."""
    forms = [_conjunction(node) for node in nodes]
    if all(form is not None for form in forms):
        by_key = [{(key_of(leaf), str(leaf.get("operation") or "").upper()): leaf for leaf in form}
                  for form in forms]
        same_keys = all(len(found) == len(form) for found, form in zip(by_key, forms, strict=True))
        if same_keys and all(found.keys() == by_key[0].keys() for found in by_key):
            differ = [k for k in by_key[0] if len({_values(found[k]) for found in by_key}) > 1]
            if not differ:
                return criteria.api_form(nodes[0])
            if len(differ) == 1 and differ[0][1] in POSITIVE:
                values: list[str] = []
                for found in by_key:
                    values += [v for v in leaf_values(found[differ[0]]) if v.lower() not in
                               {seen.lower() for seen in values}]
                first = by_key[0][differ[0]]
                one = {"operation": first.get("operation"), "key": first.get("key"), "values": values}
                children = [one if k == differ[0] else leaf for k, leaf in by_key[0].items()]
                return children[0] if len(children) == 1 else {"operation": "AND", "children": children}
    either = criteria._flat({"operation": "OR", "children": [criteria.api_form(node) for node in nodes]})
    return either if criteria.levels(either) <= criteria.MAX_LEVELS else None


def _values(leaf: dict) -> tuple[str, ...]:
    return tuple(sorted(value.lower() for value in leaf_values(leaf)))


def remap(node: dict, value_map: dict[tuple[str, str], list[str] | None]):
    """``(criteria with the new values, values to define, emptied)``: each value of a criterion on an identity
    attribute replaced with its new values (kept when still to define). A criterion whose values are all
    removed is left out where that keeps the meaning (``is not`` under AND: it excludes nobody any more;
    ``is`` under OR: it selects nobody any more); elsewhere the criteria are *emptied*: to rewrite by hand."""
    to_define: list[tuple[str, str]] = []
    emptied = False

    def walk(item: dict, above: str) -> dict | None:
        nonlocal emptied
        if item.get("children"):
            operation = str(item.get("operation") or "AND").upper()
            kept = [found for found in (walk(child, operation) for child in item["children"]) if found]
            if not kept:
                emptied = True
                return item
            return kept[0] if len(kept) == 1 else {**item, "children": kept}
        key = item.get("key") or {}
        if str(key.get("type", "")).upper() != "IDENTITY":
            return item
        attribute = key_attribute(key)
        out: list[str] = []
        for value in leaf_values(item):
            new = value_map.get((attribute.lower(), value.lower()))
            if new is None:
                to_define.append((attribute, value))
                new = [value]
            out += [v for v in new if v.lower() not in {o.lower() for o in out}]
        if not out:
            negated = str(item.get("operation") or "").upper() in NEGATIONS
            if (negated and above == "AND") or (not negated and above == "OR"):
                return None
            emptied = True
            return item
        leaf = {k: v for k, v in item.items() if k not in ("values", "stringValue")}
        if len(out) == 1 and not isinstance(item.get("values"), list):
            leaf["stringValue"] = out[0]
        else:
            leaf["values"] = out
        return leaf

    return criteria.api_form(walk(criteria.api_form(node), "")), to_define, emptied


# -- identities ---------------------------------------------------------------------------


class Index:
    """The values the identities have for the keys of the criteria, each with the identities that have it:
    criteria select identities as sets."""

    def __init__(self, data: RoleData, keys: dict[Key, str]):
        identities = data.identities or []
        self.all = frozenset(str(doc.get("id", "")) for doc in identities)
        self.readable = {key for key in keys if key[0] == "IDENTITY"
                         or (key[0] == "ENTITLEMENT" and data.access_read)
                         or (key[0] == "ACCOUNT" and key[1] in data.accounts)}
        self.held: dict[Key, dict[str, set[str]]] = {key: defaultdict(set) for key in self.readable}
        self.spelling: dict[Key, dict[str, str]] = {key: {} for key in self.readable}
        self.filled: Counter = Counter()
        self._plain: dict[Key, dict[str, list[str]]] = {}
        for doc in identities:
            ident = str(doc.get("id", ""))
            for key in self.readable:
                api_key = {"type": key[0], "property": keys[key], "sourceId": key[1]}
                found = {value for value in held_values(api_key, doc, data.accounts) if value.strip()}
                self.filled[key] += bool(found)
                for value in found:
                    self.held[key][value.lower()].add(ident)
                    self.spelling[key].setdefault(value.lower(), value)
        self._found: dict[tuple, frozenset[str]] = {}

    def matching(self, key: Key, operation: str, value: str) -> frozenset[str]:
        """The identities with a value for which *operation* (not a negation) holds against *value*."""
        cached = (key, operation, value.lower())
        if cached not in self._found:
            held = self.held.get(key, {})
            if operation == "EQUALS":
                found = held.get(value.lower(), set())
            else:
                found = set()
                for candidate, identities in held.items():
                    if compare(operation, candidate, value):
                        found |= identities
            self._found[cached] = frozenset(found)
        return self._found[cached]

    def select(self, node: dict) -> frozenset[str]:
        """The identities that meet the criteria *node*."""
        children = node.get("children")
        if isinstance(children, list) and children:
            parts = [self.select(child) for child in children if isinstance(child, dict)]
            if str(node.get("operation") or "AND").upper() == "OR":
                return frozenset().union(*parts)
            return frozenset.intersection(*parts) if parts else frozenset()
        if not isinstance(node.get("key"), dict):
            return frozenset()
        operation = str(node.get("operation") or "").upper()
        positive = NEGATIONS.get(operation, operation)
        found = frozenset().union(*(self.matching(key_of(node), positive, value)
                                    for value in leaf_values(node) or [""]))
        return self.all - found if operation in NEGATIONS else found

    def close(self, key: Key, value: str) -> list[str]:
        """Values of the identities close to *value*: the same once case, accents, spaces, separators and
        leading zeros are left out (``'000200'`` and ``'200'``), or nearly the same."""
        spelling = self.spelling.get(key, {})
        if not spelling or len(spelling) > CLOSE_LIMIT:
            return []
        if key not in self._plain:
            plain: dict[str, list[str]] = defaultdict(list)
            for lower in spelling:
                plain[_plain(lower)].append(lower)
            self._plain[key] = plain
        found = list(self._plain[key].get(_plain(value), []))
        if not found and len(spelling) <= FUZZY_LIMIT:
            found = difflib.get_close_matches(value.lower(), list(spelling), n=3, cutoff=0.8)
        found.sort(key=lambda lower: (-len(self.held[key][lower]), lower))
        return [f"'{spelling[lower]}' ({len(self.held[key][lower])})" for lower in found[:3]]


def _plain(value: str) -> str:
    text = re.sub(r"[\s_.\-/]+", "", normal(value))
    return re.sub(r"(?<!\d)0+(?=\d)", "", text)


def _why_not(unit: Unit, data: RoleData, index: Index | None) -> str:
    """Why the identities a unit selects are not evaluated, or ""."""
    if index is None:
        return "identities not read"
    found = list(leaves(unit.node))
    unknown = sorted({str(leaf.get("operation") or "").upper() for leaf in found}
                     - SUPPORTED)
    if unknown:
        return f"operation(s) not evaluated: {', '.join(unknown)}"
    unread = [key for key in dict.fromkeys(map(key_of, found)) if key not in index.readable]
    reasons = [f"accounts of {data.sources.get(key[1], key[1])} not read" if key[0] == "ACCOUNT"
               else "identities read without their access" for key in unread]
    return "; ".join(dict.fromkeys(reasons))


# -- analysis -----------------------------------------------------------------------------


@dataclass
class Result:
    data: RoleData
    units: list[Unit]
    attributes: list[dict]
    values: list[dict]
    unused: list[dict]                # values the identities have that no role uses
    roles: list[dict]
    suggestions: list[dict]
    new_criteria: list[dict]          # with a value map
    mapping: list[dict]               # the rows of value-mapping.csv
    drafts: dict[str, list]           # file -> JSON Patch body
    identities: int | None            # identities read
    selected: int | None              # identities selected by an enabled role whose criteria are evaluated
    # the value map, with the values of attributes not computed from the old source kept when it has not them
    value_map: dict[tuple[str, str], list[str] | None] | None = None
    changes: dict[Key, str] = field(default_factory=dict)       # key -> why its values may change
    unsupported: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)              # found by the analysis

    @property
    def saved(self) -> int:
        return sum(row["Roles fewer"] for row in self.suggestions)

    @property
    def not_held(self) -> list[dict]:
        return [row for row in self.values if row["Check"] == NOT_HELD]

    @property
    def to_define(self) -> list[dict]:
        if self.value_map is None:
            return []
        return [row for row in self.mapping
                if self.value_map.get((row["Attribute"].lower(), row["Value"].lower())) is None]

    @property
    def changing(self) -> list[Unit]:
        """The roles and dimensions whose criteria read an attribute whose values may change."""
        return [unit for unit in self.units
                if any(self.changes.get(key_of(leaf)) for leaf in leaves(unit.node))]


def analyse(data: RoleData) -> Result:
    found = units(data.roles)
    keys = used_keys(data.roles)
    index = Index(data, keys) if data.identities is not None else None
    for unit in found:
        if unit.node is None:
            continue
        unit.not_evaluated = _why_not(unit, data, index)
        if not unit.not_evaluated and index is not None:
            unit.members = index.select(unit.node)
    impacted, old_id = _impacted(data)
    changes = {key: _change(key, impacted, old_id, data.old_source) for key in keys}
    value_map = _effective(data.value_map, found, impacted, data.old_source)
    if value_map is not None:
        _new_criteria(found, value_map)
    labels = {key: _label(key, attribute, data.sources) for key, attribute in keys.items()}
    values = _value_rows(found, keys, labels, index, data, changes, value_map)
    not_held = {(row["_key"], row["_operation"], row["Value"].lower()) for row in values
                if row["Check"] == NOT_HELD}
    reformatted = {(row["_key"], row["_operation"], row["Value"].lower()) for row in values
                   if row["Close values held"]}
    suggestions, by_role = _suggestions(found, index, data, reformatted)
    selected = None
    if index is not None:
        chosen = [unit.members for unit in found if unit.enabled and unit.members is not None]
        selected = len(frozenset().union(*chosen)) if chosen else 0
    mapping = _mapping_rows(values, data, impacted, value_map)
    notes = []
    if data.old_source and not impacted and data.profiles:
        notes.append(f"No identity attribute is computed from '{data.old_source}': check its name.")
    if data.value_map is not None:
        used = {(row["Attribute"].lower(), row["Value"].lower()) for row in mapping}
        extra = sum(pair not in used for pair in data.value_map)
        if extra:
            notes.append(f"{extra} line(s) of the value map match no value of the criteria.")
    return Result(
        data, found, _attribute_rows(found, keys, labels, index, data, changes, values), values,
        _unused_rows(keys, index, data, changes, found), _role_rows(found, data, labels, changes, by_role,
                                                                    not_held),
        suggestions, _new_rows(found, data), mapping,
        {unit.draft: _patch(unit) for unit in found if unit.draft},
        None if index is None else len(index.all), selected, value_map, changes,
        sorted({str(leaf.get("operation") or "").upper() for unit in found for leaf in leaves(unit.node)}
               - SUPPORTED), notes)


def _effective(value_map, found: list[Unit], impacted: dict[str, str], old_source: str):
    """The value map, with the values of the identity attributes not computed from the old source kept as they
    are when it does not give them: only those that may change are to define."""
    if value_map is None:
        return None
    out = dict(value_map)
    if old_source:
        for unit in found:
            for leaf in leaves(unit.node):
                key = key_of(leaf)
                if key[0] == "IDENTITY" and key[2] not in impacted:
                    for value in leaf_values(leaf):
                        out.setdefault((key[2], value.lower()), [value])
    return out


def _label(key: Key, attribute: str, sources: dict[str, str]) -> str:
    if key[0] == "IDENTITY":
        return attribute
    kind = "account" if key[0] == "ACCOUNT" else "entitlement"
    return f"{sources.get(key[1], key[1] or '?')}: {attribute} ({kind})"


def _impacted(data: RoleData) -> tuple[dict[str, str], str]:
    """``(identity attribute in lower case -> why its values may change, id of the old source)``."""
    if not data.old_source:
        return {}, ""
    from isc_reporter.source_migration import Source
    from isc_reporter.source_migration import analyse as migration

    old_id = next((ident for ident, name in data.sources.items()
                   if name.lower() == data.old_source.lower()), "")
    if not data.profiles:
        return {}, old_id
    plan = migration(data.profiles, data.transforms, Source(data.old_source, old_id))
    return {name.lower(): why.replace("the old source", data.old_source)
            for name, why in plan.impacted.items()}, old_id


def _change(key: Key, impacted: dict[str, str], old_id: str, old_name: str) -> str:
    if key[0] == "IDENTITY":
        return impacted.get(key[2], "")
    return f"read from {old_name} directly" if old_id and key[1] == old_id else ""


def _origins(data: RoleData) -> dict[str, list[str]]:
    """Identity attribute in lower case -> the account attributes its mappings read: ``HR System: dept``."""
    from isc_reporter.identity_profiles import _Walk

    found: dict[str, list[str]] = defaultdict(list)
    for profile in data.profiles:
        for mapping in (profile.get("identityAttributeConfig") or {}).get("attributeTransforms") or []:
            walk = _Walk(data.transforms)
            walk.text(mapping.get("transformDefinition") or {})
            name = str(mapping.get("identityAttributeName") or "").lower()
            for source, attribute in walk.leaves:
                if f"{source}: {attribute}" not in found[name]:
                    found[name].append(f"{source}: {attribute}")
    return found


def _new_criteria(found: list[Unit], value_map) -> None:
    """The criteria of each unit with the new values, and what is left to do."""
    used = set()
    for unit in found:
        if unit.node is None or not any(key_of(leaf)[0] == "IDENTITY" for leaf in leaves(unit.node)):
            continue
        unit.new_node, unit.to_define, emptied = remap(unit.node, value_map)
        if emptied:
            unit.status = BY_HAND
        elif unit.to_define:
            unit.status = TO_COMPLETE
        elif unit.new_node == criteria.api_form(unit.node):
            unit.status = UNCHANGED
        else:
            unit.status = TO_UPDATE
            parts = (unit.role.get("id"), unit.holder.get("id") if unit.kind == DIMENSION else "")
            ids = "-".join(part for part in parts if part) or unit.name
            stem = re.sub(r"[^A-Za-z0-9._-]+", "_", ids).strip("_.") or "role"
            candidate, number = stem, 2
            while candidate.lower() in used:
                candidate, number = f"{stem}-{number}", number + 1
            used.add(candidate.lower())
            unit.draft = f"{DRAFTS}/{candidate}.json"


def _patch(unit: Unit) -> list[dict]:
    return [{"op": "replace", "path": "/membership/criteria", "value": unit.new_node}]


def _value_rows(found, keys, labels, index, data, changes, value_map) -> list[dict]:
    """One row per value of a criterion (with its operation): the roles that use it, the identities that have
    it. The keys starting with "_" are not shown."""
    usage: dict[tuple[Key, str, str], dict] = {}
    for unit in found:
        for leaf in leaves(unit.node):
            key, operation = key_of(leaf), str(leaf.get("operation") or "").upper()
            for value in leaf_values(leaf) or [""]:
                entry = usage.setdefault((key, operation, value.lower()), {"value": value, "units": {}})
                entry["units"][unit.name] = unit.enabled
    rows = []
    for (key, operation, _), entry in usage.items():
        value, named = entry["value"], entry["units"]
        positive = NEGATIONS.get(operation, operation)
        readable = index is not None and key in index.readable and positive in SUPPORTED
        count = len(index.matching(key, positive, value)) if readable else None
        check = NOT_CHECKED if count is None else HELD if count else NOT_HELD
        close = index.close(key, value) if check == NOT_HELD and positive == "EQUALS" else []
        row = {"Attribute": keys[key], "Display name": _display(key, keys, data),
               "Kind": KINDS.get(key[0], key[0]), "Source": _source(key, data),
               "Operation": _words(operation), "Value": value, "Roles": len(named),
               "Enabled roles": sum(named.values()),
               "Role names": "\n".join(sorted(named, key=str.lower)),
               "Identities": "" if count is None else count, "Check": check,
               "Close values held": ", ".join(close)}
        if data.old_source:
            row["Changes with the migration"] = changes.get(key, "")
        if value_map is not None:
            row["New value"] = (_new_text(value_map, keys[key], value) if key[0] == "IDENTITY"
                                else "n/a: account attribute")
        row.update({"_key": key, "_operation": operation, "_label": labels[key]})
        rows.append(row)
    rows.sort(key=lambda r: (r["Kind"] != KINDS["IDENTITY"], r["_label"].lower(), -r["Roles"],
                             r["Value"].lower()))
    return rows


def _display(key: Key, keys: dict[Key, str], data: RoleData) -> str:
    return data.labels.get(keys[key], "") if key[0] == "IDENTITY" else ""


def _source(key: Key, data: RoleData) -> str:
    return data.sources.get(key[1], key[1]) if key[1] else ""


def _words(operation: str) -> str:
    return OPERATION_WORDS.get(operation, operation.lower().replace("_", " "))


def _new_text(value_map, attribute: str, value: str) -> str:
    new = value_map.get((attribute.lower(), value.lower()))
    if new is None:
        return "to define"
    return " | ".join(new) if new else REMOVED


def _attribute_rows(found, keys, labels, index, data, changes, values) -> list[dict]:
    origins = _origins(data)
    reading: dict[Key, dict[str, bool]] = defaultdict(dict)        # key -> the units reading it, enabled
    for unit in found:
        for leaf in leaves(unit.node):
            reading[key_of(leaf)][unit.name] = unit.enabled
    rows = []
    for key, attribute in keys.items():
        mine = [row for row in values if row["_key"] == key]
        readable = index is not None and key in index.readable
        compared = {row["Value"].lower() for row in mine if row["_operation"] in ("EQUALS", "NOT_EQUALS")}
        held = index.held.get(key, {}) if readable else {}
        missing = {row["Value"].lower() for row in mine if row["Check"] == NOT_HELD}
        row = {"Attribute": attribute, "Display name": _display(key, keys, data),
               "Kind": KINDS.get(key[0], key[0]), "Source": _source(key, data),
               "Computed from": "\n".join(origins.get(key[2], [])) if key[0] == "IDENTITY" else "",
               "Roles": len(reading[key]), "Enabled roles": sum(reading[key].values()),
               "Values in criteria": len({row["Value"].lower() for row in mine}),
               "Values no identity has": len(missing) if readable else "",
               "Identities with a value": index.filled[key] if readable else "",
               "Distinct values held": len(held) if readable else "",
               "Held values used by no role": len(set(held) - compared) if readable and compared else "",
               "Operations": ", ".join(sorted({row["Operation"] for row in mine}))}
        if data.old_source:
            row["Changes with the migration"] = changes.get(key, "")
        row["_label"] = labels[key]
        rows.append(row)
    rows.sort(key=lambda r: (r["Kind"] != KINDS["IDENTITY"], -r["Roles"], r["_label"].lower()))
    return rows


def _unused_rows(keys, index, data, changes, found) -> list[dict]:
    """The values the identities have that no criterion compares with (``is``, ``is not``), for the identity
    attributes the criteria compare that way and that have at most :data:`UNUSED_LIMIT` values."""
    if index is None:
        return []
    rows = []
    for key, attribute in keys.items():
        if key[0] != "IDENTITY" or key not in index.readable:
            continue
        used = {value.lower() for unit in found for leaf in leaves(unit.node) if key_of(leaf) == key
                and str(leaf.get("operation") or "").upper() in ("EQUALS", "NOT_EQUALS")
                for value in leaf_values(leaf)}
        held = index.held[key]
        if not used or len(held) > UNUSED_LIMIT:
            continue
        for lower in sorted(set(held) - used, key=lambda v: (-len(held[v]), v)):
            row = {"Attribute": attribute, "Display name": _display(key, keys, data),
                   "Value": index.spelling[key][lower], "Identities": len(held[lower])}
            if data.old_source:
                row["Changes with the migration"] = changes.get(key, "")
            rows.append(row)
    return rows


def _membership(unit: Unit) -> str:
    if unit.kind == ROLE and unit.role.get("dimensions"):
        return f"dimensions ({len(unit.role['dimensions'])})" + (" and criteria" if unit.node else "")
    if unit.node is not None:
        return "criteria"
    membership = unit.holder.get("membership") or {}
    if str(membership.get("type") or "").upper() == "IDENTITY_LIST":
        return f"identity list ({len(membership.get('identities') or [])})"
    return "none: requested or assigned by hand"


def _role_rows(found, data, labels, changes, by_role, not_held) -> list[dict]:
    rows = []
    for unit in found:
        node = unit.node
        used = list(dict.fromkeys(key_of(leaf) for leaf in leaves(node)))
        missing = [f"{labels[key_of(leaf)]} {_words(str(leaf.get('operation') or '').upper())} '{value}'"
                   for leaf in leaves(node) for value in leaf_values(leaf) or [""]
                   if (key_of(leaf), str(leaf.get("operation") or "").upper(), value.lower()) in not_held]
        row = {"Role": unit.name, "Type": unit.kind, "Enabled": "yes" if unit.enabled else "no",
               "Requestable": "yes" if unit.holder.get("requestable") else "no",
               "Membership": _membership(unit),
               "Criteria": criteria.criteria_words(node, data.sources, limit=None) if node else "",
               "Conditions": len(list(leaves(node))), "Attributes": "\n".join(labels[key] for key in used),
               "Access profiles": _names(unit.holder.get("accessProfiles")),
               "Entitlements": _names(unit.holder.get("entitlements")),
               "Identities": len(unit.members) if unit.members is not None else "",
               "Values no identity has": "\n".join(dict.fromkeys(missing))}
        if data.old_source:
            row["Changes with the migration"] = "\n".join(
                dict.fromkeys(f"{labels[key]}: {changes[key]}" for key in used if changes.get(key)))
        row["Suggestions"] = "\n".join(dict.fromkeys(by_role.get(unit.name, [])))
        row["Notes"] = f"Identities not evaluated: {unit.not_evaluated}." if unit.not_evaluated else ""
        row.update({"Role ID": unit.role.get("id", ""),
                    "Dimension ID": unit.holder.get("id", "") if unit.kind == DIMENSION else "",
                    "Criteria (text)": criteria.criteria_text(node, data.sources) if node else "",
                    "Criteria (JSON)": _json(criteria.api_form(node)) if node else ""})
        rows.append(row)
    return rows


def _names(refs) -> str:
    """The names of the access profiles or entitlements a role or dimension grants, one per line."""
    return "\n".join(str(ref.get("name") or ref.get("id") or "") for ref in refs or []
                     if isinstance(ref, dict))


def _new_rows(found, data) -> list[dict]:
    rows = []
    for unit in found:
        if not unit.status:
            continue
        api = f"PATCH /roles/{unit.role.get('id', '')}" + (
            f"/dimensions/{unit.holder.get('id', '')}" if unit.kind == DIMENSION else "")
        rows.append({"Role": unit.name, "Type": unit.kind, "Enabled": "yes" if unit.enabled else "no",
                     "Status": unit.status,
                     "Values to define": "\n".join(dict.fromkeys(f"{a} '{v}'" for a, v in unit.to_define)),
                     "Criteria": criteria.criteria_words(unit.node, data.sources, limit=None),
                     "New criteria": (criteria.criteria_words(unit.new_node, data.sources, limit=None)
                                      if unit.status != BY_HAND else
                                      "Every value of a criterion is removed: rewrite the criteria by hand."),
                     "Draft": unit.draft, "API": f"{api}, path /membership/criteria" if unit.draft else "",
                     "Role ID": unit.role.get("id", ""),
                     "Dimension ID": unit.holder.get("id", "") if unit.kind == DIMENSION else "",
                     "Criteria (text)": criteria.criteria_text(unit.node, data.sources),
                     "New criteria (text)": criteria.criteria_text(unit.new_node, data.sources),
                     "New criteria (JSON)": _json(unit.new_node)})
    order = (TO_COMPLETE, BY_HAND, TO_UPDATE, UNCHANGED)
    return sorted(rows, key=lambda r: (order.index(r["Status"]), r["Role"].lower()))


def _mapping_rows(values, data, impacted, value_map) -> list[dict]:
    """value-mapping.csv: one row per value of an identity attribute in the criteria, whatever the operation,
    with its new value when known. Without a value map, the values of the attributes not computed from the old
    source are given as they are: only those that may change are to define."""
    rows: dict[tuple[str, str], dict] = {}
    for row in values:
        if row["_key"][0] != "IDENTITY" or not row["Value"]:
            continue
        entry = rows.setdefault((row["Attribute"].lower(), row["Value"].lower()), {
            "Attribute": row["Attribute"], "Display name": row["Display name"], "Value": row["Value"],
            "roles": set(), "Identities": ""})
        entry["roles"].update(row["Role names"].split("\n"))
        if entry["Identities"] == "" and row["_operation"] in ("EQUALS", "NOT_EQUALS"):
            entry["Identities"] = row["Identities"]
    out = []
    for (attribute, value), entry in rows.items():
        change = impacted.get(attribute, "")
        if value_map is not None:
            new = "" if value_map.get((attribute, value)) is None else _new_text(value_map, attribute, value)
        else:
            new = entry["Value"] if data.old_source and not change else ""
        row = {"Attribute": entry["Attribute"], "Display name": entry["Display name"]}
        if data.old_source:
            row["Changes with the migration"] = change
        row.update({"Value": entry["Value"], "Roles": len(entry["roles"]), "Identities": entry["Identities"],
                    "New value": new})
        out.append(row)
    return sorted(out, key=lambda r: (not r.get("Changes with the migration"), r["Attribute"].lower(),
                                      -r["Roles"], r["Value"].lower()))


# -- suggestions --------------------------------------------------------------------------


class _Groups:
    """Roles merged so far (union-find): a merge counts once, whatever the suggestions that propose it."""

    def __init__(self):
        self.parent: dict[str, str] = {}

    def find(self, name: str) -> str:
        while self.parent.get(name, name) != name:
            name = self.parent[name]
        return name

    def union(self, first: str, other: str) -> bool:
        a, b = self.find(first), self.find(other)
        if a == b:
            return False
        self.parent[b] = a
        return True

    def size(self, name: str, names) -> int:
        return sum(self.find(other) == self.find(name) for other in names)


def _suggestion(kind, roles: list[Unit], fewer, basis, why, proposal, node=None, names=None) -> dict:
    return {"Suggestion": kind, "Role names": "\n".join(unit.name for unit in roles), "Count": len(roles),
            "Roles fewer": fewer, "Basis": basis, "Why": why, "Proposal": proposal,
            "Proposed criteria": criteria.criteria_words(node, names or {}, limit=None) if node else "",
            "Proposed criteria (JSON)": _json(node) if node else ""}


def _grants_nothing(unit: Unit) -> bool:
    return not unit.access and not any(access_of(d) for d in unit.role.get("dimensions") or [])


def _suggestions(found: list[Unit], index: Index | None, data: RoleData, reformatted: set):
    """The rows of the Optimization sheet, and per role what they say of it. *reformatted*: the values of
    criteria the identities have in another format ``(key, operation, value in lower case)``."""
    names = data.sources
    roles = [unit for unit in found if unit.kind == ROLE]
    rows: list[dict] = []
    gone: set[str] = set()

    def delete(kind, unit, basis, why, proposal):
        gone.add(unit.name)
        rows.append(_suggestion(kind, [unit], 1, basis, why, proposal))

    for unit in roles:
        if _grants_nothing(unit):
            delete(NOTHING, unit, CONFIGURATION, "It grants no access profile and no entitlement.",
                   "Delete it, unless it is kept for reports or certifications.")
    for unit in roles:
        if not unit.enabled and unit.name not in gone:
            delete(DISABLED, unit, CONFIGURATION, "It is disabled: it assigns nothing.",
                   "Delete it if it is no longer needed; if it is kept, its criteria have to follow the "
                   "migration too.")
    for unit in roles:
        if unit.name in gone or not unit.enabled or unit.members is None or unit.members:
            continue
        found = [f"'{value}'" for leaf in leaves(unit.node) for value in leaf_values(leaf)
                 if (key_of(leaf), str(leaf.get("operation") or "").upper(), value.lower()) in reformatted]
        if found:                   # the identities have its values in another format: a role to correct
            close = ", ".join(dict.fromkeys(found))
            rows.append(_suggestion(NOBODY, [unit], 0, TODAY, "Its criteria select no identity today, but "
                                    f"the identities have values close to {close} (see Values): another "
                                    "format.", "Correct its values; it is not counted as a role to delete."))
        else:
            delete(NOBODY, unit, TODAY, "Its criteria select no identity today.",
                   "Check its values (see 'Values no identity has' in Roles: an old value?) and correct "
                   "them, or delete the role if it is no longer needed.")

    eligible = [unit for unit in roles if unit.name not in gone and unit.enabled and unit.node is not None
                and not (unit.role.get("dimensional") or unit.role.get("dimensions"))]
    forms = {unit.name: canonical(unit.node) for unit in eligible}
    groups = _Groups()

    def merge(kind, members, basis, why, proposal, node):
        fewer = sum(groups.union(members[0].name, other.name) for other in members[1:])
        if fewer:
            rows.append(_suggestion(kind, members, fewer, basis, why, proposal, node, names))

    def ways(members) -> int:
        return len({forms[unit.name] for unit in members})

    for members in _grouped(eligible, lambda u: forms[u.name]):
        if len({unit.access for unit in members}) == 1:
            merge(DUPLICATE, members, CONFIGURATION, "Same criteria and same access.",
                  "Keep one of them and delete the others.", criteria.api_form(members[0].node))
        else:
            count = len(frozenset().union(*(unit.access for unit in members)))
            merge(SAME_CRITERIA, members, CONFIGURATION, "Same criteria (they select the same identities), "
                  "different access.", f"Merge them into one role with all of their access "
                  f"({_items(count)}).", criteria.api_form(members[0].node))
    for members in _grouped([unit for unit in eligible if unit.access], lambda u: u.access):
        if ways(members) > 1:
            node = merged([unit.node for unit in members])
            proposal = "Merge them into one role that selects whoever one of them selects."
            if node is None:
                proposal += " Their criteria together go beyond the 3 levels ISC accepts: write them by hand."
            merge(SAME_ACCESS, members, CONFIGURATION, f"Same access ({_items(len(members[0].access))}), "
                  "different criteria.", proposal, node)
    if data.value_map is not None:
        complete = [unit for unit in eligible if unit.status in (UNCHANGED, TO_UPDATE)]
        for members in _grouped(complete, lambda u: canonical(u.new_node)):
            if ways(members) > 1:
                same = len({unit.access for unit in members}) == 1
                proposal = "Merge them into one role when the new criteria are applied" + (
                    ": same access, keep one of them." if same else ", with all of their access.")
                merge(NEW_SAME, members, MAPPING, "Different criteria today, the same with the new values "
                      "(values the new source merges).", proposal, members[0].new_node)
    evaluated = [unit for unit in eligible if unit.members]
    for members in _grouped(evaluated, lambda u: u.members):
        if ways(members) > 1:
            simplest = min(members, key=lambda u: (len(list(leaves(u.node))), u.name.lower()))
            merge(SAME_IDENTITIES, members, TODAY, f"Different criteria that select the same "
                  f"{len(members[0].members)} identities today.", "Merge them into one role with the "
                  "simplest criteria, once sure it is not by chance: would a new identity be selected by all "
                  "of them?", criteria.api_form(simplest.node))
    by_access: dict[tuple, set[str]] = defaultdict(set)
    for unit in evaluated:
        for item in unit.access:
            by_access[item].add(unit.name)
    named = {unit.name: unit for unit in evaluated}
    merged_names = [unit.name for unit in eligible]
    covers: dict[str, str] = {}
    for unit in evaluated:
        if not unit.access or groups.size(unit.name, merged_names) > 1:
            continue
        candidates = set.intersection(*(by_access[item] for item in unit.access)) - {unit.name} - gone
        cover = sorted((named[name] for name in candidates if unit.members <= named[name].members),
                       key=lambda u: u.name.lower())
        if cover:
            gone.add(unit.name)
            covers[unit.name] = cover[0].name
            other = cover[0].name
            rows.append(_suggestion(COVERED, [unit, cover[0]], 1, TODAY, "Every identity it selects today is "
                                    f"also selected by '{other}', which grants all of its access.",
                                    f"Delete '{unit.name}', once sure it is not by chance: would a new "
                                    f"identity it selects be selected by '{other}' too?"))
    shapes: dict = defaultdict(list)
    for unit in eligible:
        shapes[shape(forms[unit.name])].append(unit)
    for members in shapes.values():
        if ways(members) >= 3 and len({unit.access for unit in members}) > 1:
            varying = ", ".join(_varying(members))
            rows.append(_suggestion(SIMILAR, members, 0, CONFIGURATION,
                                    f"Built the same way, with other values of {varying}: one role per "
                                    "value.", "Kept: each one grants its own access. Check whether values "
                                    "share the same access (one role for them), or use the dimensions of one "
                                    "role."))
    for unit in evaluated:
        if len(unit.members) == 1:
            rows.append(_suggestion(ONE, [unit], 0, TODAY, "Its criteria select one identity today.",
                                    "An access request, or an identity list, may be simpler than criteria."))
    if index is not None and data.query.strip() in ("", "*"):
        for unit in evaluated:
            node = unit.node
            if str(node.get("operation") or "AND").upper() != "AND" or not node.get("children"):
                continue
            for child in node["children"]:
                if isinstance(child, dict) and index.select(child) == index.all:
                    words = criteria.criteria_words(child, names, limit=None)
                    rows.append(_suggestion(ALWAYS, [unit], 0, TODAY, "Every identity meets this part of "
                                            f"the criteria: {words}.", "Remove it from the criteria, unless "
                                            "it is there for identities to come.", _without(node, child),
                                            names))
    rows.sort(key=lambda r: (SUGGESTIONS.index(r["Suggestion"]), -r["Roles fewer"], r["Role names"].lower()))
    by_role: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        listed = row["Role names"].split("\n")
        if row["Suggestion"] == COVERED:
            by_role[listed[0]].append(f"{COVERED}: '{listed[1]}'")
            by_role[listed[1]].append(f"Covers '{listed[0]}'")
            continue
        for name in listed:
            others = [f"'{other}'" for other in listed if other != name]
            by_role[name].append(row["Suggestion"] + (f" (with {', '.join(others)})" if others else ""))
    return rows, by_role


def _items(count: int) -> str:
    return "1 access profile or entitlement" if count == 1 else f"{count} access profiles and entitlements"


def _varying(members: list[Unit]) -> list[str]:
    """The attributes whose values differ between the criteria of *members*."""
    values: dict[str, list[frozenset]] = defaultdict(list)
    for unit in members:
        mine: dict[str, set] = defaultdict(set)
        for leaf in leaves(unit.node):
            mine[key_attribute(leaf["key"])].update(value.lower() for value in leaf_values(leaf))
        for attribute, found in mine.items():
            values[attribute].append(frozenset(found))
    return sorted(attribute for attribute, found in values.items() if len(set(found)) > 1) or ["their values"]


def _grouped(found: list[Unit], key) -> list[list[Unit]]:
    groups: dict = defaultdict(list)
    for unit in found:
        groups[key(unit)].append(unit)
    return [members for members in groups.values() if len(members) > 1]


def _without(node: dict, child: dict) -> dict:
    rest = [c for c in node["children"] if c is not child]
    return criteria.api_form(rest[0] if len(rest) == 1 else {**node, "children": rest})


def _json(node) -> str:
    return json.dumps(node, ensure_ascii=False)


# -- report -------------------------------------------------------------------------------

READ_ME = [
    ("What is this?", "What the roles select identities on, for the migration of an HR source: every "
                      "attribute and value the criteria of the roles and dimensions use, how many identities"
                      " have each value today, the values to give again after the migration, and the roles "
                      "that could be merged or deleted. Nothing was changed in the tenant."),
    ("For the HR team", "Values: one line per value the criteria use, e.g. department 'Finance' used by 12 "
                        "roles and held by 85 identities. If the new HR source gives another value (another "
                        "code, case or format), the roles that use it no longer select these identities, and"
                        " they lose the role and its access at the next identity refresh. Give the new value"
                        " of each one in value-mapping.csv (column 'New value'; several new values separated"
                        " by |; (none) when the value no longer exists)."),
    ("For the migration team", "Attributes: where each attribute comes from and how many roles use it. "
                               "Roles: every role and dimension with its criteria in plain words, the "
                               "identities they select today and the values no identity has. With "
                               "--value-map, New criteria: the criteria with the new values, as JSON to "
                               "apply."),
    ("Dashboard", "The key figures and charts, then, under the charts: What to do, step by step, with who "
                  "does it (HR team, Migration team, Role owners) and the sheet with the details; the values"
                  " for the HR team to give, held by the most identities first (with --value-map: the new "
                  "values); with --old-source, the roles most affected by the migration, selecting the most "
                  "identities first; Fewer roles, one line per kind of suggestion with the total; and one "
                  "line per attribute. The PDF has the same tables after its charts, but the one per "
                  "attribute."),
    ("Attributes", "One line per identity attribute (or account attribute, or entitlement) read by the "
                   "criteria: the roles that use it, its values in the criteria, those no identity has, how "
                   "many identities have a value, and the values they have that no role uses. 'Changes with "
                   "the migration': computed from the source being replaced (--old-source), so its values "
                   "may change."),
    ("Values", "One line per value of a criterion: the operation (is, is not, contains, starts with...), the"
               " roles that use it, and how many identities have it today (for 'contains' or 'starts with': "
               "whose value contains it, or starts with it). 'No identity has it': the criterion never "
               "matches through this value, an old value or one in another format; 'Close values held' gives"
               " those the identities have, e.g. '200' for '000200'. Dimensions count as roles."),
    ("Values without role", "The values the identities have that no criterion compares with (is, is not), "
                            "for attributes with at most 1,000 values: new values, or identities no role "
                            "selects on purpose."),
    ("Roles", "Every role and dimension: its criteria in plain words, the attributes they read, the access "
              "profiles and entitlements it grants (one per line), the identities they select today, the "
              "values no identity has, and the suggestions that name it. 'Criteria (JSON)' is the form PATCH"
              " /roles/{id} takes, with 'Role ID' and 'Dimension ID'."),
    ("Optimization", "Ways to have fewer roles, one line per suggestion, with 'Roles fewer' if it is "
                     "applied: Grants nothing, Disabled, Selects no identity (delete), Duplicate roles, Same"
                     " criteria, Same access, Same criteria with the new values, Same identities (merge), "
                     "Covered by another role (delete: every identity it selects gets all of its access from"
                     " another role). A role that selects nobody because the identities have its values in "
                     "another format is to correct, not counted. Information only, no role fewer: Similar "
                     "roles, Selects one identity, Condition always met. A role deleted is not counted again"
                     " in a merge, a merge not twice. Basis 'Configuration': true whatever the identities; "
                     "'Today's identities': true for the identities read, to check it is not by chance; "
                     "'Value mapping': with the new values. Before merging, check the owners, who can "
                     "request the roles, their segments and certifications. Only roles are compared, not "
                     "dimensions; roles with dimensions are not merged."),
    ("New criteria", "With --value-map: each role or dimension whose criteria use an identity attribute, "
                     "with the new values. Status: to update (JSON Patch in new-criteria/<Role ID>.json, for"
                     " the API named), to complete (values still to define), to rewrite by hand (every value"
                     " of a criterion removed), unchanged."),
    ("How identities are selected", "As ISC does: values compared ignoring case, a list of values in a "
                                    "criterion matches when one of them does, 'is not' when none does. "
                                    "Criteria on accounts or entitlements are evaluated with the accounts "
                                    "and access read; roles whose criteria use operations not known here are"
                                    " not evaluated."),
    ("Privacy", "The counts are of real identities, and the values may be personal: protect the file."),
]
WIDE = {"Role names", "Criteria", "Attributes", "Values no identity has",
        "Changes with the migration", "Suggestions", "Why", "Proposal", "Proposed criteria", "Computed from",
        "Close values held", "Notes", "New criteria", "Values to define", "Access profiles", "Entitlements"}
CODE = {"Criteria (text)", "Criteria (JSON)", "New criteria (text)", "New criteria (JSON)",
        "Proposed criteria (JSON)"}


def _public(rows: list[dict]) -> list[dict]:
    return [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows]


def _cut(rows: list[dict]) -> list[dict]:
    """Texts too long for a cell of Excel cut, with how long they were."""
    from isc_reporter.source_migration import CELL_LIMIT

    out = []
    for row in rows:
        cells = dict(row)
        for column, value in cells.items():
            if isinstance(value, str) and len(value) > CELL_LIMIT:
                note = f" ... [cut: {len(value)} characters, too long for a cell]"
                cells[column] = value[:CELL_LIMIT - len(note)] + note
        out.append(cells)
    return out


def tables(result: Result) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """The rows of each sheet (and CSV file) as their cells hold them, and the files of the criteria too long
    for a cell (``role-criteria/<Role ID>.json``)."""
    from isc_reporter.source_migration import role_cells

    roles, files = role_cells(result.roles)
    found = {"Attributes": _public(result.attributes), "Values": _public(result.values), "Roles": roles,
             "Optimization": result.suggestions, "Values without role": result.unused}
    if result.data.value_map is not None:
        news, more = role_cells(result.new_criteria)
        found["New criteria"] = news
        files.update(more)
    return {name: _cut(rows) for name, rows in found.items()}, files


def _present(rows: list[dict], *columns: str) -> list[str]:
    """The *columns* the rows have."""
    return [column for column in columns if column in (rows or [{}])[0]]


#: What to do for each kind of suggestion, in the summary of the Dashboard.
ACTIONS = {NOTHING: "Delete them, unless kept for reports or certifications.",
           DISABLED: "Delete them if no longer needed; if kept, their criteria follow the migration too.",
           NOBODY: "Delete them, or correct their values (those in another format are not counted).",
           DUPLICATE: "Keep one role of each group, delete the others.",
           SAME_CRITERIA: "Merge each group into one role with all of their access.",
           SAME_ACCESS: "Merge each group into one role selecting whoever one of them selects.",
           NEW_SAME: "Merge each group when the new criteria are applied.",
           SAME_IDENTITIES: "Merge each group, once sure it is not by chance.",
           COVERED: "Delete them: their members get all of their access from another role.",
           SIMILAR: "Information: one role per value; check whether values share the same access.",
           ONE: "Information: an access request or an identity list may be simpler.",
           ALWAYS: "Simplify their criteria: a part every identity meets."}
WHO_FILLS = {"HR team": "DDEBF7", "Migration team": "FFF2CC", "Role owners": "E2EFDA"}
#: The rows of the summary tables of the Dashboard; the sheets have them all.
TOP = 15


def _mapping_state(row: dict) -> str:
    if not row["New value"]:
        return "To define"
    if row["New value"] == REMOVED:
        return REMOVED
    return "Unchanged" if row["New value"].lower() == row["Value"].lower() else "New value"


def _to_give(result: Result) -> list[dict]:
    """The values of value-mapping.csv the HR team still has to give."""
    return [row for row in result.mapping if not row["New value"]]


def _users(result: Result) -> dict[tuple[str, str], list[str]]:
    """(identity attribute, value) in lower case -> the roles whose criteria use the value."""
    found: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in result.values:
        if row["_key"][0] == "IDENTITY":
            pair = (row["Attribute"].lower(), row["Value"].lower())
            found[pair] += [name for name in row["Role names"].split("\n") if name not in found[pair]]
    return found


def _listed(names: list[str], limit: int = 6) -> str:
    shown = ", ".join(names[:limit])
    return shown + (f" and {len(names) - limit} more" if len(names) > limit else "")


def _first(count: int, what: str, which: str) -> str:
    """The note of a summary table: ``The 15 held by the most identities, of 40 values``, or ``4 values, held
    by the most identities first`` when it has them all."""
    if count > TOP:
        return f"The {TOP} {which}, of {count} {what}"
    return f"{count} {what}, {which} first"


def _count(value) -> int:
    return value if isinstance(value, int) else 0


def _kpis(result: Result) -> list[tuple[str, str, str]]:
    data = result.data
    roles = [unit for unit in result.units if unit.kind == ROLE]
    with_criteria = sum(unit.kind == ROLE and unit.node is not None for unit in result.units)
    pairs = {(row["_key"], row["Value"].lower()) for row in result.values}
    not_held = {(row["_key"], row["Value"].lower()) for row in result.not_held}
    other_format = {(row["_key"], row["Value"].lower()) for row in result.not_held
                    if row["Close values held"]}
    checked = any(row["Check"] != NOT_CHECKED for row in result.values)
    held_text = str(len(not_held)) + (f"  ({len(other_format)} in another format)" if other_format else "")
    kpis = [("Roles", f"{len(roles)}  ({with_criteria} with criteria)", dashboard.BLUE),
            ("Used by the criteria", f"{len(result.attributes)} attributes, {len(pairs)} values",
             dashboard.BLUE),
            ("Values no identity has", held_text if checked else "not checked",
             dashboard.GREY if not checked else dashboard.RED if not_held else dashboard.GREEN)]
    if data.old_source:
        kpis.append((f"Roles depending on {data.old_source}", str(len(result.changing)),
                     dashboard.AMBER if result.changing else dashboard.GREEN))
    else:
        nobody = [unit for unit in result.units if unit.node is not None and unit.enabled
                  and unit.members is not None and not unit.members]
        kpis.append(("Enabled roles selecting nobody", str(len(nobody)) if checked else "not checked",
                     dashboard.GREY if not checked else dashboard.RED if nobody else dashboard.GREEN))
    if result.identities is not None:
        left = result.identities - (result.selected or 0)
        kpis.append(("Identities selected by no role", f"{left} of {result.identities}",
                     dashboard.AMBER if left else dashboard.GREEN))
    else:
        kpis.append(("Identities selected by no role", "not read", dashboard.GREY))
    kpis.append(("Roles after the suggestions", f"{len(roles) - result.saved}  (-{result.saved})",
                 dashboard.AMBER if result.saved else dashboard.GREEN))
    to_give = len(_to_give(result))
    if data.value_map is not None:
        kpis.append(("Values to define", str(to_give), dashboard.RED if to_give else dashboard.GREEN))
        updates = sum(row["Status"] == TO_UPDATE for row in result.new_criteria)
        kpis.append(("Criteria to update", str(updates), dashboard.AMBER if updates else dashboard.GREEN))
    else:
        kpis.append(("Values for the HR team to give", str(to_give),
                     dashboard.AMBER if to_give else dashboard.GREEN))
        concerned = {name for row in result.suggestions if row["Roles fewer"]
                     for name in row["Role names"].split("\n")[:1 if row["Suggestion"] == COVERED else None]}
        kpis.append(("Roles to merge or delete", str(len(concerned)),
                     dashboard.AMBER if concerned else dashboard.GREEN))
    return kpis


def _charts(result: Result) -> list[dashboard.Chart]:
    data = result.data
    charts = []
    top = result.attributes[:12]
    if top:
        charts.append(dashboard.Chart("Roles per attribute", "bar", [row["_label"] for row in top],
                                      [("Roles", [row["Roles"] for row in top], dashboard.BLUE)]))
    most = sorted(result.values, key=lambda r: (-r["Roles"], r["_label"].lower(), r["Value"].lower()))[:12]
    if most:
        charts.append(dashboard.Chart("Values used by the most roles", "bar",
                                      [f"{r['_label']} {r['Operation']} '{r['Value']}'" for r in most],
                                      [("Roles", [row["Roles"] for row in most], dashboard.BLUE)]))
    held: dict[tuple, dict] = {}
    for row in result.values:
        if row["_key"][0] != "IDENTITY" or row["_operation"] not in ("EQUALS", "NOT_EQUALS"):
            continue
        if row["Identities"] and (not data.old_source or result.changes.get(row["_key"])):
            held.setdefault((row["_key"], row["Value"].lower()), row)
    biggest = sorted(held.values(), key=lambda r: (-r["Identities"], r["_label"].lower(), r["Value"].lower()))
    if biggest:
        title = ("Identities with the values that may change" if data.old_source
                 else "Identities with the values the roles use")
        charts.append(dashboard.Chart(title, "bar", [f"{r['_label']} '{r['Value']}'" for r in biggest[:12]],
                                      [("Identities", [r["Identities"] for r in biggest[:12]],
                                        dashboard.AMBER if data.old_source else dashboard.BLUE)]))
    if data.value_map is not None and result.mapping:
        states = ("New value", "Unchanged", REMOVED, "To define")
        counts: dict[str, Counter] = defaultdict(Counter)
        for row in result.mapping:
            counts[row["Attribute"]][_mapping_state(row)] += 1
        attributes = sorted(counts, key=lambda a: (-sum(counts[a].values()), a.lower()))[:12]
        charts.append(dashboard.Chart("New values, by attribute", "stacked", attributes,
                                      [(state, [counts[a][state] for a in attributes], colour)
                                       for state, colour in zip(states, (dashboard.BLUE, dashboard.GREY,
                                                                         dashboard.AMBER, dashboard.RED),
                                                                strict=True)
                                       if any(counts[a][state] for a in attributes)]))
    elif any(row["Check"] != NOT_CHECKED for row in result.values):
        states = {"Held by identities": dashboard.GREEN, "Another format": dashboard.AMBER,
                  NOT_HELD: dashboard.RED}
        counts = defaultdict(Counter)
        seen = set()
        for row in result.values:
            if row["Check"] == NOT_CHECKED or (row["_key"], row["Value"].lower()) in seen:
                continue
            seen.add((row["_key"], row["Value"].lower()))
            if row["Check"] != NOT_HELD:
                counts[row["_label"]]["Held by identities"] += 1
            else:
                counts[row["_label"]]["Another format" if row["Close values held"] else NOT_HELD] += 1
        attributes = sorted(counts, key=lambda a: (-sum(counts[a].values()), a.lower()))[:12]
        charts.append(dashboard.Chart("Values in the criteria, by attribute", "stacked", attributes,
                                      [(state, [counts[a][state] for a in attributes], colour)
                                       for state, colour in states.items()
                                       if any(counts[a][state] for a in attributes)]))
    kinds = Counter()
    for unit in result.units:
        if unit.kind != ROLE:
            continue
        membership = _membership(unit)
        kind = ("With dimensions" if membership.startswith("dimensions") else "Identity list"
                if membership.startswith("identity list") else "Requested or by hand"
                if membership.startswith("none") else "Criteria")
        kinds[kind + (", disabled" if not unit.enabled else "")] += 1
    labels = sorted(kinds, key=lambda k: (-kinds[k], k))
    if labels:
        charts.append(dashboard.Chart("Roles, by membership", "doughnut", labels,
                                      [("Roles", [kinds[label] for label in labels], "")]))
    if result.new_criteria:
        statuses = Counter(row["Status"] for row in result.new_criteria)
        labels = [status for status in (TO_UPDATE, TO_COMPLETE, BY_HAND, UNCHANGED) if statuses[status]]
        charts.append(dashboard.Chart("Criteria with the new values", "doughnut", labels,
                                      [("Roles and dimensions", [statuses[s] for s in labels], "")]))
    fewer = Counter()
    for row in result.suggestions:
        fewer[row["Suggestion"]] += row["Roles fewer"]
    kinds_found = [kind for kind in SUGGESTIONS if fewer[kind]]
    if kinds_found:
        charts.append(dashboard.Chart("Roles fewer, by suggestion", "bar", kinds_found,
                                      [("Roles fewer", [fewer[kind] for kind in kinds_found],
                                        dashboard.GREEN)]))
    return charts


def _steps(result: Result) -> list[dict]:
    """What to do, who does it, and where the details are: the first table of the Dashboard."""
    data, steps = result.data, []

    def add(who: str, what: str, where: str) -> None:
        steps.append({"#": len(steps) + 1, "Who": who, "What to do": what, "Where": where})

    to_give = _to_give(result)
    if to_give:
        attributes = Counter(row["Attribute"] for row in to_give)
        listed = ", ".join(f"{name}: {count}" for name, count in attributes.most_common())
        add("HR team", f"Give the new value of {len(to_give)} value(s) the roles use ({listed}), in the "
            "column New value of value-mapping.csv: the same value when it does not change, several "
            f"separated by |, {REMOVED} when it no longer exists. Then run again with --value-map.",
            "value-mapping.csv; sheet Values")
    other, gone = {}, {}
    for row in result.not_held:
        target = other if row["Close values held"] else gone
        target.setdefault((row["_key"], row["Value"].lower()), row)
    if other:
        examples = [f"{r['_label']} '{r['Value']}' (held as {r['Close values held'].split(', ')[0]})"
                    for r in other.values()]
        names = sorted({name for r in other.values() for name in r["Role names"].split("\n")}, key=str.lower)
        add("Migration team", f"Correct {len(other)} value(s) the identities have in another format: "
            f"{_listed(examples, 3)}; in {len(names)} role(s): {_listed(names)}.",
            "Values: Close values held")
    if gone:
        examples = [f"{r['_label']} {r['Operation']} '{r['Value']}'" for r in gone.values()]
        add("Migration team", f"Check {len(gone)} value(s) no identity has: {_listed(examples, 4)}. An old "
            "value to remove from the criteria, or one still to come?", "Values: Check")
    statuses = defaultdict(list)
    for row in result.new_criteria:
        statuses[row["Status"]].append(row["Role"])
    if statuses[TO_UPDATE]:
        add("Migration team", f"Apply the new criteria of {len(statuses[TO_UPDATE])} role(s) and "
            "dimension(s) when the new source gives the new values: one JSON Patch each in new-criteria/ "
            "(PATCH /roles/{id}, path /membership/criteria).", "New criteria; new-criteria/")
    if statuses[TO_COMPLETE]:
        add("Migration team", f"Complete the criteria of {len(statuses[TO_COMPLETE])} role(s) and "
            f"dimension(s) once their values are given: {_listed(statuses[TO_COMPLETE])}.", "New criteria")
    if statuses[BY_HAND]:
        add("Migration team", f"Rewrite by hand the criteria of {len(statuses[BY_HAND])} role(s): every "
            f"value of one of their criteria is removed: {_listed(statuses[BY_HAND])}.", "New criteria")
    direct = [unit.name for unit in result.units if any(
        result.changes.get(key_of(leaf), "").startswith("read from") for leaf in leaves(unit.node))]
    if direct:
        add("Migration team", f"Rewrite on the new source the criteria of {len(direct)} role(s) that read "
            f"{data.old_source} directly (account attributes or entitlements): {_listed(direct)}. The "
            "migration command proposes them.", "Roles: Changes with the migration")
    unread = [unit for unit in result.units if unit.node is not None and unit.not_evaluated
              and result.identities is not None]
    if unread:
        reasons = ", ".join(dict.fromkeys(unit.not_evaluated for unit in unread))
        add("Migration team", f"Check {len(unread)} role(s) whose identities were not counted ({reasons}): "
            f"{_listed([unit.name for unit in unread])}.", "Roles: Notes")
    if result.identities:
        left = result.identities - (result.selected or 0)
        if left:
            add("Migration team", f"{left} of {result.identities} identities are selected by no enabled "
                "role: check that they need none, or that a role misses their value.", "Values without role")
    if result.suggestions:
        removed = sum(row["Roles fewer"] for row in result.suggestions
                      if row["Suggestion"] in (NOTHING, DISABLED, NOBODY, COVERED))
        roles = sum(unit.kind == ROLE for unit in result.units)
        info = sum(not row["Roles fewer"] for row in result.suggestions)
        add("Role owners", f"Review the {len(result.suggestions)} suggestion(s) to have fewer roles: "
            f"{result.saved} roles fewer ({removed} deleted, {result.saved - removed} merged), from {roles} "
            f"to {roles - result.saved}" + (f"; {info} for information only" if info else "") + ". Check "
            "the owners, who can request the roles, their segments and certifications first.",
            "Optimization")
    if not steps:
        add("Migration team", "Nothing to do: every value the roles use is held by identities, and no "
            "suggestion.", "")
    return steps


def _blocks(result: Result) -> list[dashboard.Block]:
    data = result.data
    blocks = [dashboard.Block("What to do", _steps(result), {"#": 1, "Who": 2, "What to do": 9, "Where": 4},
                              fills={"Who": WHO_FILLS})]
    users = _users(result)
    to_give = sorted(_to_give(result), key=lambda r: (-_count(r["Identities"]), r["Attribute"].lower(),
                                                      r["Value"].lower()))
    changed = sorted((row for row in result.mapping if _mapping_state(row) in ("New value", REMOVED)),
                     key=lambda r: (-_count(r["Identities"]), r["Attribute"].lower(), r["Value"].lower()))
    def used_by(row: dict) -> str:
        return _listed(users[(row["Attribute"].lower(), row["Value"].lower())])

    if to_give:
        rows = [{"Attribute": r["Attribute"], "Value": r["Value"], "Roles": r["Roles"],
                 "Identities": r["Identities"], "Used by": used_by(r)} for r in to_give[:TOP]]
        blocks.append(dashboard.Block(
            "Values for the HR team to give", rows,
            {"Attribute": 3, "Value": 3, "Roles": 1, "Identities": 2, "Used by": 7},
            note=_first(len(to_give), "values", "held by the most identities") + ": value-mapping.csv has "
                 "them all, with the column to fill."))
    elif changed:
        rows = [{"Attribute": r["Attribute"], "Value": r["Value"], "New value": r["New value"],
                 "Roles": r["Roles"], "Identities": r["Identities"], "Used by": used_by(r)}
                for r in changed[:TOP]]
        blocks.append(dashboard.Block(
            "New values", rows, {"Attribute": 3, "Value": 2, "New value": 2, "Roles": 1, "Identities": 2,
                                 "Used by": 6},
            note=_first(len(changed), "values that change", "held by the most identities") + "."))
    if data.old_source and result.changing:
        labels = {row["_key"]: row["_label"] for row in result.values}
        suggested = {row["Role"]: row["Suggestions"] for row in result.roles}
        status = {row["Role"]: row["Status"] for row in result.new_criteria}
        affected = sorted(result.changing, key=lambda u: (-len(u.members) if u.members is not None else 1,
                                                          u.name.lower()))
        rows = []
        for unit in affected[:TOP]:
            keys = dict.fromkeys(key for key in map(key_of, leaves(unit.node)) if result.changes.get(key))
            row = {"Role": unit.name, "Identities": len(unit.members) if unit.members is not None else "",
                   "Depends on": "\n".join(labels.get(key, key[2]) for key in keys)}
            if data.value_map is not None:
                row["New criteria"] = status.get(unit.name, "")
            # the kind of each suggestion only: the Roles and Optimization sheets name the other roles
            row["Suggestions"] = "\n".join(dict.fromkeys(
                line.split(" (with ")[0] for line in suggested.get(unit.name, "").split("\n") if line))
            rows.append(row)
        spans = {"Role": 4, "Identities": 2, "Depends on": 4, "New criteria": 2,
                 "Suggestions": 4 if data.value_map is not None else 6}
        blocks.append(dashboard.Block(
            f"Roles most affected by the migration of {data.old_source}", rows, spans,
            note=_first(len(result.changing), "roles and dimensions whose criteria read attributes whose "
                        "values may change", "selecting the most identities") + ".",
            fills={"New criteria": STATUS_FILLS}))
    if result.suggestions:
        rows = []
        for kind in SUGGESTIONS:
            found = [row for row in result.suggestions if row["Suggestion"] == kind]
            if not found:
                continue
            names = {name for row in found
                     for name in row["Role names"].split("\n")[:1 if kind == COVERED else None]}
            rows.append({"Suggestion": kind, "Roles concerned": len(names),
                         "Roles fewer": sum(row["Roles fewer"] for row in found), "What to do": ACTIONS[kind],
                         "Basis": found[0]["Basis"]})
        roles = sum(unit.kind == ROLE for unit in result.units)
        rows.append({"Suggestion": "Total", "Roles concerned": "", "Roles fewer": result.saved,
                     "What to do": f"{roles} roles today, {roles - result.saved} if every suggestion is "
                                   "applied.", "Basis": ""})
        blocks.append(dashboard.Block(
            "Fewer roles", rows, {"Suggestion": 3, "Roles concerned": 2, "Roles fewer": 2, "What to do": 7,
                                  "Basis": 2},
            note="One line per kind of suggestion: the Optimization sheet has each one, with the roles and "
                 "the proposed criteria.", fills={"Basis": BASIS_FILLS}))
    if result.attributes:
        giving = Counter(row["Attribute"].lower() for row in _to_give(result))
        origin = "Changes with the migration" if data.old_source else "Comes from"
        rows = [{"Attribute": row["_label"],
                 origin: (row.get("Changes with the migration") or "no") if data.old_source
                 else row["Computed from"] or row["Source"],
                 "Roles": row["Roles"], "Values": row["Values in criteria"],
                 "No identity has": row["Values no identity has"],
                 "To give": giving[row["Attribute"].lower()] if row["Kind"] == KINDS["IDENTITY"] else "",
                 "Identities with a value": row["Identities with a value"]} for row in result.attributes]
        blocks.append(dashboard.Block(
            "By attribute", rows, {"Attribute": 3, origin: 4, "Roles": 1, "Values": 2, "No identity has": 2,
                                   "To give": 2, "Identities with a value": 2},
            note="Values: the values the criteria compare it with; to give: those the HR team has still to "
                 "give.", pdf=False))
    return blocks


def build_dashboard(result: Result, title: str = "") -> dashboard.Dashboard:
    data = result.data
    roles = sum(unit.kind == ROLE for unit in result.units)
    sheets, _ = tables(result)
    fills = {"Check": CHECK_FILLS, "Basis": BASIS_FILLS, "Status": STATUS_FILLS}
    found = [dashboard.Table(name, rows, wide=WIDE, code=CODE, fills=fills,
                             red_positive={"Values no identity has"} if name == "Attributes" else set())
             for name, rows in sheets.items()]
    sections = [
        dashboard.Section("Attributes", sheets["Attributes"],
                          _present(sheets["Attributes"], "Attribute", "Kind", "Computed from", "Roles",
                                   "Values in criteria", "Values no identity has", "Identities with a value",
                                   "Changes with the migration")),
        dashboard.Section("Optimization", sheets["Optimization"],
                          ["Suggestion", "Role names", "Roles fewer", "Basis", "Why", "Proposal"],
                          note=f"{roles} roles today; {roles - result.saved} if every suggestion with roles "
                               "fewer is applied."),
        dashboard.Section("Values", sheets["Values"],
                          _present(sheets["Values"], "Attribute", "Operation", "Value", "Roles", "Role names",
                                   "Identities", "Check", "Close values held", "New value")),
    ]
    if "New criteria" in sheets:
        sections.append(dashboard.Section("New criteria", sheets["New criteria"],
                                          ["Role", "Status", "Values to define", "New criteria"]))
    sections.append(dashboard.Section("Roles", sheets["Roles"],
                                      ["Role", "Enabled", "Criteria", "Identities", "Suggestions"]))
    read = f"identities: {data.query}" if result.identities is not None else "identities not read"
    return dashboard.Dashboard(
        title or "Role analysis", dashboard.subtitle(data.origin, read), _kpis(result), _charts(result),
        found, sections, READ_ME + [("Note", note) for note in [*data.notes, *result.notes]],
        colours={HELD: dashboard.GREEN, NOT_HELD: dashboard.RED, NOT_CHECKED: dashboard.GREY,
                 TO_UPDATE: dashboard.BLUE, TO_COMPLETE: dashboard.RED, BY_HAND: dashboard.AMBER,
                 UNCHANGED: dashboard.GREY},
        wide_pdf={"Role names", "Why", "Proposal", "Criteria", "Suggestions", "New criteria", "Computed from",
                  "Close values held", "Values to define"},
        alert=lambda row: row.get("Check") == NOT_HELD or row.get("Status") in (TO_COMPLETE, BY_HAND),
        blocks=_blocks(result))


def write_outputs(result: Result, folder: str, formats=("xlsx", "pdf"), title: str = "",
                  max_rows: int = 500) -> list[str]:
    """The workbook, PDF and CSV files asked for, value-mapping.csv and, with a value map, the JSON Patch of
    the criteria to update, in *folder*; returns the files written."""
    os.makedirs(folder, exist_ok=True)
    written = []
    sheets, files = tables(result)
    for name, content in [*files.items(), *((n, json.dumps(p, ensure_ascii=False, indent=2))
                                             for n, p in result.drafts.items())]:
        target = os.path.join(folder, *name.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(content + "\n")
        written.append(target)
    if result.mapping:
        columns = list(result.mapping[0])
        written.append(write_table(os.path.join(folder, MAPPING_FILE), columns,
                                   [[row[c] for c in columns] for row in result.mapping], ";"))
    report = build_dashboard(result, title) if {"xlsx", "pdf"} & set(formats) else None
    for fmt in dict.fromkeys(formats):
        if fmt == "xlsx":
            written.append(dashboard.write_xlsx(report, os.path.join(folder, "role-analysis.xlsx")))
        elif fmt == "pdf":
            written.append(dashboard.write_pdf(report, os.path.join(folder, "role-analysis.pdf"), max_rows))
        else:
            for name, rows in sheets.items():
                if rows:
                    columns = list(rows[0])
                    stem = name.lower().replace(" ", "-")
                    written.append(write_table(os.path.join(folder, f"{stem}.csv"), columns,
                                               [[_one_line(row[c]) for c in columns] for row in rows], ";"))
    return written


def _one_line(value):
    return " | ".join(value.splitlines()) if isinstance(value, str) else value

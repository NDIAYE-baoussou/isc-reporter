"""How the lifecycle state of an identity is decided, read from the ``cloudLifecycleState`` mapping of its
identity profile, and which changes move an identity from one state to another.

The mapping is turned into a *decision list*: ordered rules, each with the conditions under which it
applies and the value it gives. The first rule whose conditions hold decides, as in "if the end date is
reached: terminated; otherwise, if the hire date is reached: active; otherwise: prehire". A condition is
one of:

* **time**: a date compared with today (``dateCompare`` with ``now``, ``dateMath`` on ``now``). Once a date
  is reached it stays reached: these conditions change one way only, as time goes by;
* **value**: a value read from a source or from the identity compared with fixed values (``lookup``,
  ``conditional``, Velocity ``#if``, or a value copied as is, which must equal the technical name of a
  state);
* **opaque**: any other test (two attributes compared with each other, a Velocity test that cannot be
  read): it can be true or false.

The transitions are found by trying every combination of the conditions: an identity moves from state A
to state B when one condition changes (a date is reached, a value changes) and the decision goes from A to
B. Rules (code) cannot be read, so what they decide is unknown.
"""

from __future__ import annotations

import itertools
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from isc_reporter.transform_tree import attributes_of, reference_name

TIME, VALUE, OPAQUE = "time", "value", "opaque"
OTHER = "\x00other"                 # in the values of a condition: any value no condition names
MAX_DEPTH = 14
MAX_CASES = 256                     # a condition with more cases than this is not split up
MAX_COMBINATIONS = 20_000           # transitions are not searched beyond this many combinations
MAX_RULES = 1_000                   # a mapping with more rules than this is not read as rules

#: Targets that are not lifecycle states (see :func:`resolve`).
NO_VALUE, NOT_STATE, OTHER_VALUE, UNKNOWN = "?none", "?value:", "?other:", "?unknown:"

UNITS = {"y": (365.0, "year"), "M": (30.0, "month"), "w": (7.0, "week"), "d": (1.0, "day"),
         "h": (1 / 24, "hour"), "m": (1 / 1440, "minute"), "s": (1 / 86400, "second")}
NOW_MATH = re.compile(r"\s*now((?:\s*[+-]\s*\d+\s*[yMwdhms])*)\s*(?:/\s*[yMwdhms])?\s*")
SHIFT_MATH = re.compile(r"((?:\s*[+-]\s*\d+\s*[yMwdhms])+)\s*(?:/\s*[yMwdhms])?\s*")
SHIFT = re.compile(r"([+-])\s*(\d+)\s*([yMwdhms])")
#: Transforms that only convert the value they are given, for the description of what is compared.
CONVERSIONS = {"dateFormat", "reference", "trim", "lower", "upper", "decomposeDiacriticalMarks", "firstValid",
               "dateMath", "static"}
VALUE_FUNCTIONS = {"lower": ("in lower case", str.lower), "upper": ("in upper case", str.upper),
                   "trim": ("without surrounding spaces", str.strip),
                   "decomposeDiacriticalMarks": ("without accents", lambda text: "".join(
                       c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)))}
#: Velocity methods that convert a value.
VELOCITY_FUNCTIONS = {"trim": "trim", "toLowerCase": "lower", "toUpperCase": "upper"}
IGNORED = {"requiresPeriodicRefresh", "input"}


class TooComplex(Exception):
    """A condition with too many cases to be split up."""


# -- conditions -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Atom:
    """One condition. *text* says it when it holds, *negation* when it does not."""

    kind: str
    subject: str                        # what is tested: HR.status, HR.endDate...
    values: frozenset = frozenset()     # VALUE: holds when the subject is one of them ("" = no value)
    offset: float = 0.0                 # TIME: holds once today >= the date + offset (days)
    text: str = ""
    negation: str = ""

    @property
    def variable(self) -> tuple:
        return (OPAQUE, self.text) if self.kind == OPAQUE else (self.kind, self.subject)


Literal = tuple  # (Atom, bool)


def _quoted(values, conjunction: str = "or") -> str:
    items = ["empty" if v == "" else f"'{v}'" for v in values]
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {conjunction} {items[-1]}"


def value_atom(subject: str, values) -> Atom:
    values = frozenset(values)
    shown = sorted(values, key=lambda v: (v != "", v))
    if values == {""}:
        return Atom(VALUE, subject, values, text=f"{subject} is empty", negation=f"{subject} has a value")
    if len(values) == 1:
        return Atom(VALUE, subject, values, text=f"{subject} is {_quoted(shown)}",
                    negation=f"{subject} is not {_quoted(shown)}")
    return Atom(VALUE, subject, values, text=f"{subject} is {_quoted(shown)}",
                negation=f"{subject} is neither {_quoted(shown, 'nor')}")


def _span(days: float, text: str = "") -> str:
    if text:
        return text
    days = abs(days)
    return f"{days:g} day" + ("" if days == 1 else "s")


def time_atom(subject: str, offset: float, strict: bool = False, span: str = "") -> Atom:
    """The date *subject* + *offset* days is reached (``strict``: passed, the day after)."""
    key = offset + (0.001 if strict else 0.0)
    reached, passed = ("has passed", "has not passed yet") if strict else ("is reached", "is not reached yet")
    if not offset:
        text, negation = f"{subject} {reached}", f"{subject} {passed}"
    elif offset > 0:
        words = _span(offset, span)
        text = f"{words} {'has' if words.startswith('1 ') else 'have'} passed since {subject}"
        negation = f"less than {words} since {subject}"
    else:
        text = f"{subject} is {_span(offset, span)} away or less"
        negation = f"{subject} is more than {_span(offset, span)} away"
    return Atom(TIME, subject, offset=key, text=text, negation=negation)


def opaque_atom(text: str, negation: str = "") -> Atom:
    return Atom(OPAQUE, text, text=text, negation=negation or f"not: {text}")


def literal_text(literal: Literal) -> str:
    atom, positive = literal
    return atom.text if positive else atom.negation


def condition_text(when) -> str:
    return " and ".join(literal_text(literal) for literal in when)


def _satisfiable(literals) -> bool:
    polarity: dict[Atom, bool] = {}
    values: dict[str, tuple[set | None, set]] = {}
    times: dict[str, tuple[float, float]] = {}
    for atom, positive in literals:
        if polarity.setdefault(atom, positive) != positive:
            return False
        if atom.kind == VALUE:
            allowed, excluded = values.get(atom.subject, (None, set()))
            if positive:
                allowed = set(atom.values) if allowed is None else allowed & atom.values
            else:
                excluded = excluded | atom.values
            values[atom.subject] = (allowed, excluded)
        elif atom.kind == TIME:
            low, high = times.get(atom.subject, (-math.inf, math.inf))
            times[atom.subject] = (max(low, atom.offset), high) if positive else (low, min(high, atom.offset))
    if any(allowed is not None and not allowed - excluded for allowed, excluded in values.values()):
        return False
    return all(low < high for low, high in times.values())


def _tidy(literals) -> tuple:
    """Without the conditions others imply: a value that is not 'L' when it is 'A', a date not reached
    when a later one is not reached either..."""
    literals = list(dict.fromkeys(literals))
    kept = []
    for atom, positive in literals:
        if atom.kind == VALUE and not positive and any(
                other.kind == VALUE and other.subject == atom.subject and good
                and not other.values & atom.values for other, good in literals):
            continue
        if atom.kind == TIME and any(
                other.kind == TIME and other.subject == atom.subject and good == positive and other != atom
                and (other.offset > atom.offset if positive else other.offset < atom.offset)
                for other, good in literals):
            continue
        kept.append((atom, positive))
    return tuple(kept)


def _merge(first, second) -> tuple | None:
    """Both lists of conditions, or None when they cannot hold together."""
    merged = (*first, *second)
    return _tidy(merged) if _satisfiable(merged) else None


# -- rules ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """One line of the decision list."""

    when: tuple = ()                    # conditions (literals), all of them hold
    value: str | None = None            # the value given ("" = none), or None when it is computed
    dynamic: str = ""                   # what computes it, when it is not a fixed value
    subject: str = ""                   # the data copied, when the value is a copy (see resolve)
    unknown: bool = False               # computed by code or by a missing transform: cannot be known
    note: str = ""
    target: str = ""                    # after resolve: the state, or a NO_VALUE/NOT_STATE... placeholder


@dataclass
class Model:
    rules: list[Rule]
    notes: list[str] = field(default_factory=list)
    refreshed: bool = False             # requiresPeriodicRefresh is set somewhere in the mapping

    @property
    def timed(self) -> bool:
        return any(atom.kind == TIME for rule in self.rules for atom, _ in rule.when)


@dataclass
class _Context:
    transforms: dict
    variables: dict = field(default_factory=dict)
    input: object = None
    seen: frozenset = frozenset()
    depth: int = 0
    notes: list = field(default_factory=list)


def _prefix(when, rules: list[Rule]) -> list[Rule]:
    out = []
    for rule in rules:
        merged = _merge(when, rule.when)
        if merged is not None:
            out.append(replace(rule, when=merged))
    return out


def _cut(rules: list[Rule]) -> list[Rule]:
    """The rules up to the first one without conditions: those after it never apply."""
    for index, rule in enumerate(rules):
        if not rule.when:
            return rules[:index + 1]
    return rules


def build(definition, transforms: dict[str, dict] | None = None) -> Model:
    """The decision list of a ``cloudLifecycleState`` mapping."""
    context = _Context(transforms or {})
    try:
        rules = _join(_cut(_rules(definition, context)))
    except TooComplex:
        rules = [Rule(dynamic="the mapping, which has too many cases to be listed", unknown=True)]
        context.notes.append(f"The mapping has more than {MAX_RULES} cases: it is not read as rules, and "
                             "the transitions are not drawn.")
    return Model(rules, list(dict.fromkeys(context.notes)), _refreshed(definition, transforms or {}))


def _refreshed(node, transforms: dict, seen: frozenset = frozenset(), depth: int = 0) -> bool:
    if depth > MAX_DEPTH:
        return False
    if isinstance(node, list):
        return any(_refreshed(item, transforms, seen, depth + 1) for item in node)
    if not isinstance(node, dict):
        return False
    attrs = attributes_of(node)
    if node.get("requiresPeriodicRefresh") in (True, "true") or attrs.get("requiresPeriodicRefresh") in (
            True, "true"):
        return True
    if node.get("type") == "reference":
        name = reference_name(attrs)
        if name in transforms and name not in seen and _refreshed(transforms[name], transforms, seen | {name},
                                                                  depth + 1):
            return True
    return any(_refreshed(value, transforms, seen, depth + 1) for value in node.values())


def _join(rules: list[Rule]) -> list[Rule]:
    """Next rules that give the same thing and differ only by the values of one subject, as one rule."""
    out: list[Rule] = []
    for rule in rules:
        last = out[-1] if out else None
        if last and (last.value, last.dynamic, last.subject, last.unknown) == (
                rule.value, rule.dynamic, rule.subject, rule.unknown) and len(last.when) == len(rule.when):
            differ = [(a, b) for a, b in zip(last.when, rule.when, strict=True) if a != b]
            if len(differ) == 1:
                (one, good), (two, fine) = differ[0]
                if good and fine and one.kind == two.kind == VALUE and one.subject == two.subject:
                    joined = value_atom(one.subject, one.values | two.values)
                    out[-1] = replace(last, when=tuple(
                        (joined, True) if literal == (one, True) else literal for literal in last.when))
                    continue
        out.append(rule)
    return out


def _rules(node, context: _Context) -> list[Rule]:
    if context.depth > MAX_DEPTH:
        return [Rule(dynamic="transforms nested too deeply to be read", unknown=True)]
    if isinstance(node, str):
        return _text(node, context)
    if isinstance(node, bool):
        return [Rule(value=str(node).lower())]
    if node is None or isinstance(node, (int, float)):
        return [Rule(value="" if node is None else f"{node:g}" if isinstance(node, float) else str(node))]
    if not isinstance(node, dict) or "type" not in node:
        text = json.dumps(node, ensure_ascii=False)[:80]
        return [Rule(dynamic=text, subject=text)]
    kind, attrs = node.get("type"), attributes_of(node)
    inner = replace(context, depth=context.depth + 1)
    implicit = _implicit_input(attrs)
    if implicit is not None and kind != "accountAttribute":
        inner = replace(inner, input=implicit)
    handler = HANDLERS.get(kind)
    if handler:
        return handler(attrs, inner)
    subject = describe(node, context.transforms)
    return [Rule(dynamic=subject, subject=subject)]


def _implicit_input(attrs: dict):
    """The input a mapping gives with ``sourceName`` and ``attributeName`` next to the transform."""
    if "input" not in attrs and attrs.get("attributeName") and any(
            attrs.get(key) for key in ("sourceName", "applicationName", "sourceId", "applicationId")):
        return {"type": "accountAttribute", "attributes": {key: attrs[key] for key in (
            "sourceName", "applicationName", "sourceId", "applicationId", "attributeName") if key in attrs}}
    return None


def _input(attrs: dict, context: _Context):
    return attrs["input"] if "input" in attrs else context.input


def _text(text: str, context: _Context) -> list[Rule]:
    if "#" in text and DIRECTIVE.search(text):
        try:
            return _evaluate(_parse(_tokens(text)), context)
        except (ValueError, TooComplex):
            context.notes.append(f'Velocity template not read: "{_short(text)}".')
            return [Rule(dynamic=f'the Velocity template "{_short(text)}"', unknown=True)]
    single = SINGLE_VARIABLE.fullmatch(text.strip())
    if single:
        return _variable(single.group(1), context)
    if "$" in text:
        shown = _substitute(text, context)
        return [Rule(dynamic=f'the Velocity expression "{shown}"', subject=shown)]
    return [Rule(value=text.strip())]


def _short(text: str, size: int = 90) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= size else text[:size - 1] + "…"


def _variable(name: str, context: _Context) -> list[Rule]:
    if name in context.variables:
        value = context.variables[name]
        if isinstance(value, str) and SINGLE_VARIABLE.fullmatch(value.strip()):
            return [Rule(dynamic=f"${name}", subject=f"${name}")]          # a variable naming another one
        return _rules(value, replace(context, depth=context.depth + 1))
    return [Rule(dynamic=f"${name}", subject=f"${name}")]


def _substitute(text: str, context: _Context) -> str:
    """The text with each Velocity variable replaced by what it reads, when it is one thing."""
    def name(match):
        rules = _variable(match.group(1), context) if match.group(1) in context.variables else []
        if len(rules) == 1 and rules[0].subject and not rules[0].unknown:
            return rules[0].subject
        return match.group(0)
    return VARIABLE.sub(name, text)


# -- transform types ------------------------------------------------------------------------------


def _static(attrs: dict, context: _Context) -> list[Rule]:
    variables = {k: v for k, v in attrs.items() if k not in IGNORED and k != "value"}
    context = replace(context, variables={**context.variables, **variables})
    return _rules(attrs.get("value", ""), context)


def _branch(cases, yes: list[Rule], no: list[Rule]) -> list[Rule]:
    out: list[Rule] = []
    for when, truth in _ordered(cases):
        out += _prefix(when, yes if truth else no)
        _bounded(out)
    return _cut(out)


def _date_compare(attrs: dict, context: _Context) -> list[Rule]:
    atom, reached = _date_atom(attrs.get("firstDate"), attrs.get("secondDate"),
                               str(attrs.get("operator", "")).upper(), context)
    yes = _rules(attrs.get("positiveCondition", ""), context)
    no = _rules(attrs.get("negativeCondition", ""), context)
    return _branch([(((atom, True),), reached), ((), not reached)], yes, no)


def _date_side(node, context: _Context, depth: int = 0) -> tuple[bool, float, str, str]:
    """``(today?, offset in days, offset in words, what is read)`` of one side of a date comparison."""
    if isinstance(node, str):
        match = NOW_MATH.fullmatch(node)
        if match:
            days, words = _shift(match.group(1))
            return True, days, words, "today"
        return False, 0.0, "", f'"{node}"'
    if isinstance(node, dict) and depth < 6:
        kind, attrs = node.get("type"), attributes_of(node)
        if kind == "dateMath":
            expression = str(attrs.get("expression", ""))
            now, shifted = NOW_MATH.fullmatch(expression), SHIFT_MATH.fullmatch(expression)
            if now and "input" not in attrs:
                days, words = _shift(now.group(1))
                return True, days, words, "today"
            if shifted and "input" in attrs:
                today, base, base_words, text = _date_side(attrs["input"], context, depth + 1)
                days, words = _shift(shifted.group(1))
                return today, base + days, words if not base else "", text
        if kind == "reference":
            target = context.transforms.get(reference_name(attrs))
            if isinstance(target, dict) and target.get("type") == "dateMath":
                return _date_side({"type": "dateMath", "attributes": {**attributes_of(target), **(
                    {"input": attrs["input"]} if "input" in attrs else {})}}, context, depth + 1)
    return False, 0.0, "", describe(node, context.transforms)


def _shift(text: str) -> tuple[float, str]:
    """Days and words of ``-30d``, ``+1M-2d``..."""
    days, words = 0.0, []
    for sign, count, unit in SHIFT.findall(text or ""):
        size, name = UNITS[unit]
        days += (1 if sign == "+" else -1) * int(count) * size
        words.append(f"{count} {name}{'' if count == '1' else 's'}")
    return days, words[0] if len(words) == 1 else ""


def _date_atom(first, second, operator: str, context: _Context) -> tuple[Atom, bool]:
    """The condition of a date comparison, and whether the comparison holds when it does."""
    a, b = _date_side(first, context), _date_side(second, context)
    if a[0] != b[0]:
        date, today = (a, b) if b[0] else (b, a)
        offset = date[1] - today[1]
        span = date[2] or today[2] if not (date[1] and today[1]) else ""
        # date < today and today > date: the date has passed (the day after it is reached); date >= today
        # and today <= date: it has not passed. The other operators compare with "reached".
        strict = operator in (("LT", "GTE") if b[0] else ("GT", "LTE"))
        atom = time_atom(date[3], offset, strict, span)
        # date OP today: LT/LTE hold once the date is reached; today OP date: GT/GTE do.
        reached = operator in ("LT", "LTE") if b[0] else operator in ("GT", "GTE")
        return atom, reached
    words = {"LT": "is before", "LTE": "is on or before", "GT": "is after", "GTE": "is on or after"}
    left = a[3] + (f" + {a[2] or _span(a[1])}" if a[1] > 0 else f" - {a[2] or _span(a[1])}" if a[1] else "")
    right = b[3] + (f" + {b[2] or _span(b[1])}" if b[1] > 0 else f" - {b[2] or _span(b[1])}" if b[1] else "")
    return opaque_atom(f"{left} {words.get(operator, operator)} {right}"), True


def _conditional(attrs: dict, context: _Context) -> list[Rule]:
    variables = {k: v for k, v in attrs.items()
                 if k not in IGNORED and k not in ("expression", "positiveCondition", "negativeCondition")}
    context = replace(context, variables={**context.variables, **variables})
    expression = str(attrs.get("expression", ""))
    match = re.fullmatch(r"\s*(.+?)\s+eq\s+(.+?)\s*", expression)
    try:
        if match:
            cases = _equality(_side(match.group(1), context), _side(match.group(2), context))
        else:
            raise TooComplex
    except TooComplex:
        cases = _atom_cases(opaque_atom(f'the condition "{_substitute(expression, context)}" is true',
                                        f'the condition "{_substitute(expression, context)}" is false'))
    yes = _rules(attrs.get("positiveCondition", ""), context)
    no = _rules(attrs.get("negativeCondition", ""), context)
    return _branch(cases, yes, no)


def _side(text: str, context: _Context):
    text = text.strip()
    single = SINGLE_VARIABLE.fullmatch(text)
    if single:
        return ("rules", _variable(single.group(1), context), f"${single.group(1)}")
    return ("const", text.strip("'\""), text)


def _lookup(attrs: dict, context: _Context) -> list[Rule]:
    table = attrs.get("table") if isinstance(attrs.get("table"), dict) else {}
    source = _input(attrs, context)
    given = _rules(source, context) if source is not None else [
        Rule(dynamic="the input of the lookup", subject="the input of the lookup")]
    keys = [k for k in table if k != "default"]
    out: list[Rule] = []

    def result(value):
        return _rules(value, context) if value is not None else [
            Rule(value="", note="the lookup table has no default: no value")]

    for rule in given:
        if rule.value is not None:
            out += _prefix(rule.when, result(table.get(rule.value, table.get("default"))))
            continue
        if rule.unknown:
            out += _prefix(rule.when, [Rule(dynamic=f"a lookup of {rule.dynamic}", unknown=True)])
            continue
        groups: dict[str, list[str]] = defaultdict(list)
        for key in keys:
            groups[json.dumps(table[key], sort_keys=True)].append(str(key))
        for encoded, matching in groups.items():
            when = _merge(rule.when, ((value_atom(rule.subject, matching), True),))
            if when is not None:
                out += _prefix(when, result(json.loads(encoded)))
                _bounded(out)
        out += _prefix(rule.when, result(table.get("default")))
        _bounded(out)
    return _cut(out)


def _first_valid(attrs: dict, context: _Context) -> list[Rule]:
    values = attrs.get("values") if isinstance(attrs.get("values"), list) else []
    out: list[Rule] = []
    for index, item in enumerate(values):
        last = index == len(values) - 1
        for rule in _rules(item, context):
            if rule.value is not None:
                if rule.value or last:
                    out.append(rule)
            elif last or rule.unknown or not rule.subject:
                out.append(rule)
            else:
                merged = _merge(rule.when, ((value_atom(rule.subject, {""}), False),))
                if merged is not None:
                    out.append(replace(rule, when=merged))
    out.append(Rule(value="", note="every choice of firstValid is empty: no value"))
    return _cut(_bounded(out))


def _reference(attrs: dict, context: _Context) -> list[Rule]:
    name = reference_name(attrs)
    target = context.transforms.get(name)
    if name in context.seen:
        context.notes.append(f"The transform '{name}' calls itself.")
        return [Rule(dynamic=f"the transform '{name}', which calls itself", unknown=True)]
    if not isinstance(target, dict):
        context.notes.append(f"The transform '{name}' was not found.")
        return [Rule(dynamic=f"the transform '{name}', which was not found", unknown=True)]
    inner = replace(context, seen=context.seen | {name}, variables={}, input=_input(attrs, context))
    return _rules({"type": target.get("type"), "attributes": attributes_of(target)}, inner)


def _converted(kind: str):
    words, function = VALUE_FUNCTIONS[kind]

    def handler(attrs: dict, context: _Context) -> list[Rule]:
        source = _input(attrs, context)
        if source is None:
            return [Rule(dynamic=f"its input {words}", subject=f"its input {words}")]
        return [_convert(rule, words, function) for rule in _rules(source, context)]
    return handler


def _convert(rule: Rule, words: str, function) -> Rule:
    if rule.value is not None:
        return replace(rule, value=function(rule.value))
    if rule.subject and not rule.unknown:
        return replace(rule, subject=f"{rule.subject} {words}", dynamic=f"{rule.dynamic} {words}")
    return rule


def _account(attrs: dict, context: _Context) -> list[Rule]:
    source = attrs.get("sourceName") or attrs.get("applicationName") or attrs.get("sourceId") or "?"
    subject = f"{source}.{attrs.get('attributeName', '?')}"
    return [Rule(dynamic=subject, subject=subject)]


def _identity(attrs: dict, context: _Context) -> list[Rule]:
    subject = f"identity.{attrs.get('name', '?')}"
    return [Rule(dynamic=subject, subject=subject)]


def _rule(attrs: dict, context: _Context) -> list[Rule]:
    name = attrs.get("name", "?")
    context.notes.append(f"The rule '{name}' computes part of it: its code cannot be read.")
    return [Rule(dynamic=f"the rule '{name}' (code that cannot be read)", unknown=True)]


HANDLERS = {"static": _static, "dateCompare": _date_compare, "conditional": _conditional, "lookup": _lookup,
            "firstValid": _first_valid, "reference": _reference, "accountAttribute": _account,
            "identityAttribute": _identity, "rule": _rule,
            **{kind: _converted(kind) for kind in VALUE_FUNCTIONS}}


def describe(node, transforms: dict[str, dict]) -> str:
    """What a value is made of, shortly: the account or identity attribute it reads when there is one
    (the conversions around it left out), otherwise its short form."""
    from isc_reporter.identity_profiles import logic

    if isinstance(node, str):
        return "today" if node.strip().lower() == "now" else f'"{node}"'
    if not isinstance(node, dict):
        return json.dumps(node, ensure_ascii=False)
    kind, attrs = node.get("type"), attributes_of(node)
    if kind == "accountAttribute":
        source = attrs.get("sourceName") or attrs.get("applicationName") or attrs.get("sourceId") or "?"
        return f"{source}.{attrs.get('attributeName', '?')}"
    if kind == "identityAttribute":
        return f"identity.{attrs.get('name', '?')}"
    read = data_read(node, transforms)
    if len(read) == 1 and kind in CONVERSIONS:
        return read[0]
    return logic(node, transforms) or kind or "?"


def data_read(node, transforms: dict[str, dict], seen: frozenset = frozenset(), depth: int = 0) -> list[str]:
    """The account and identity attributes a definition reads, following named transforms."""
    found: list[str] = []
    if depth > MAX_DEPTH:
        return found
    if isinstance(node, list):
        for item in node:
            found += data_read(item, transforms, seen, depth + 1)
    elif isinstance(node, dict):
        kind, attrs = node.get("type"), attributes_of(node)
        if kind in ("accountAttribute", "identityAttribute"):
            found.append(describe(node, transforms))
        elif kind == "reference":
            name = reference_name(attrs)
            if "input" in attrs:
                found += data_read(attrs["input"], transforms, seen, depth + 1)
            if name in transforms and name not in seen:
                found += data_read(transforms[name], transforms, seen | {name}, depth + 1)
        else:
            implicit = _implicit_input(attrs)
            if implicit:
                found.append(describe(implicit, transforms))
            for value in (attrs if kind else node).values():
                found += data_read(value, transforms, seen, depth + 1)
    return list(dict.fromkeys(found))


# -- conditions as cases --------------------------------------------------------------------------
#
# A condition is a list of cases ``(conditions, true or false)``, read in order like the rules: the first
# case whose conditions hold says whether the condition holds.


def _atom_cases(atom: Atom) -> list:
    return [(((atom, True),), True), ((), False)]


def _single(cases) -> Atom | None:
    """The condition, when the cases are those of one condition."""
    if len(cases) == 2 and cases[1] == ((), False) and cases[0][1] and len(cases[0][0]) == 1:
        atom, positive = cases[0][0][0]
        return atom if positive else None
    return None


def _check(cases: list) -> list:
    cases = _ordered(cases)
    if len(cases) > MAX_CASES:
        raise TooComplex
    return cases


def _ordered(cases: list) -> list:
    """The cases, read in order (the first that holds decides), with the last ones that give the same
    result as the final unconditional one replaced by it: ``a && b && c`` is false in three ways, and what
    follows the condition would otherwise be repeated for each, so a chain of ``#elseif`` would grow
    exponentially. The result is the same."""
    if not cases or cases[-1][0]:
        return cases
    truth = cases[-1][1]
    end = len(cases) - 1
    while end > 0 and cases[end - 1][1] == truth:
        end -= 1
    return [*cases[:end], ((), truth)]


def _bounded(rules: list[Rule]) -> list[Rule]:
    if len(rules) > MAX_RULES:
        raise TooComplex
    return rules


def _not(cases: list) -> list:
    return [(when, not truth) for when, truth in cases]


def _combine(first: list, second: list, keep: bool) -> list:
    """``first and second`` (*keep* False) or ``first or second`` (*keep* True)."""
    one, two = _single(first), _single(second)
    if keep and one and two and one.kind == two.kind == VALUE and one.subject == two.subject:
        return _atom_cases(value_atom(one.subject, one.values | two.values))
    out = []
    for when, truth in first:
        if truth == keep:
            out.append((when, truth))
            continue
        for more, result in second:
            merged = _merge(when, more)
            if merged is not None:
                out.append((merged, result))
    return _check(out)


def _equality(left, right, ignore_case: bool = False) -> list:
    """Cases of ``left == right``; each side is ``("const", value, text)`` or ``("rules", rules, text)``."""
    if left[0] == "const" and right[0] == "const":
        return [((), _same(left[1], right[1], ignore_case))]
    if left[0] == "const":
        left, right = right, left
    if right[0] == "const":
        return _compare(left[1], right[1], ignore_case)
    one, two = _subject(left), _subject(right)
    atom = opaque_atom(f"{one} equals {two}", f"{one} differs from {two}")
    return _atom_cases(atom)


def _same(a: str, b: str, ignore_case: bool) -> bool:
    return a.casefold() == b.casefold() if ignore_case else a == b


def _subject(side) -> str:
    rules = side[1]
    if len(rules) == 1 and rules[0].subject:
        return rules[0].subject
    return side[2]


def _compare(rules: list[Rule], constant: str, ignore_case: bool) -> list:
    out = []
    for rule in rules:
        if rule.value is not None:
            out.append((rule.when, _same(rule.value, constant, ignore_case)))
            continue
        if rule.subject and not rule.unknown:
            atom = value_atom(rule.subject + (" (any case)" if ignore_case else ""), {constant})
        else:
            atom = opaque_atom(f"{rule.dynamic} is '{constant}'", f"{rule.dynamic} is not '{constant}'")
        merged = _merge(rule.when, ((atom, True),))
        if merged is not None:
            out.append((merged, True))
        out.append((rule.when, False))
    return _check(out)


def _truthy(rules: list[Rule]) -> list:
    """Cases of ``#if($value)``: the value is set and not false."""
    out = []
    for rule in rules:
        if rule.value is not None:
            out.append((rule.when, rule.value.strip().lower() not in ("", "false", "null")))
            continue
        if rule.subject and not rule.unknown:
            atom = value_atom(rule.subject, {""})
            merged = _merge(rule.when, ((atom, False),))
        else:
            atom = opaque_atom(f"{rule.dynamic} has a value", f"{rule.dynamic} has no value")
            merged = _merge(rule.when, ((atom, True),))
        if merged is not None:
            out.append((merged, True))
        out.append((rule.when, False))
    return _check(out)


# -- Velocity -------------------------------------------------------------------------------------

DIRECTIVE = re.compile(r"#(?:\{(elseif|if|else|end|set|foreach|macro|define|break|stop|parse|include|"
                       r"evaluate)\}|(elseif|if|else|end|set|foreach|macro|define|break|stop|parse|include|"
                       r"evaluate)(?![A-Za-z]))")
SINGLE_VARIABLE = re.compile(r"\$!?\{?([A-Za-z_][\w-]*)\}?")
VARIABLE = re.compile(r"\$!?\{?([A-Za-z_][\w-]*)\}?")
CONDITION_TOKEN = re.compile(r"""\s*(?:
    (?P<string>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")
  | (?P<variable>\$!?\{?[A-Za-z_][\w-]*\}?(?:\.[A-Za-z_]\w*(?:\((?:[^()'"]|'[^']*'|"[^"]*")*\))?)*)
  | (?P<operator>==|!=|>=|<=|&&|\|\||[()!<>])
  | (?P<number>-?\d+(?:\.\d+)?)
  | (?P<word>[A-Za-z_]\w*)
)""", re.X)
METHOD = re.compile(r"\.([A-Za-z_]\w*)(?:\(((?:[^()'\"]|'[^']*'|\"[^\"]*\")*)\))?")


def _tokens(text: str) -> list[tuple[str, str]]:
    text = re.sub(r"#\*.*?\*#", "", text, flags=re.S)
    text = re.sub(r"##[^\n]*", "", text)
    out: list[tuple[str, str]] = []
    buffer: list[str] = []
    index = 0
    while index < len(text):
        match = DIRECTIVE.match(text, index) if text[index] == "#" else None
        if not match:
            buffer.append(text[index])
            index += 1
            continue
        if buffer:
            out.append(("text", "".join(buffer)))
            buffer = []
        name = (match.group(1) or match.group(2)).lower()
        index = match.end()
        if name in ("if", "elseif"):
            while index < len(text) and text[index] in " \t":
                index += 1
            if index >= len(text) or text[index] != "(":
                raise ValueError(f"#{name} without a condition")
            end = _closing(text, index)
            out.append((name, text[index + 1:end]))
            index = end + 1
        elif name in ("else", "end"):
            out.append((name, ""))
        else:
            raise ValueError(f"#{name} is not read")
    if buffer:
        out.append(("text", "".join(buffer)))
    return out


def _closing(text: str, start: int) -> int:
    depth, quote = 0, ""
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if not depth:
                return index
    raise ValueError("unbalanced parentheses")


def _parse(tokens: list[tuple[str, str]]) -> list:
    """Parts: ``("text", text)`` and ``("if", [(condition, parts)...], else parts or None)``."""
    parts, index = _parts(tokens, 0)
    if index != len(tokens):
        raise ValueError(f"unexpected #{tokens[index][0]}")
    return parts


def _parts(tokens, index: int) -> tuple[list, int]:
    parts: list = []
    while index < len(tokens):
        kind, value = tokens[index]
        if kind == "text":
            parts.append(("text", value))
            index += 1
        elif kind == "if":
            branches, otherwise = [], None
            body, index = _parts(tokens, index + 1)
            branches.append((value, body))
            while index < len(tokens) and tokens[index][0] == "elseif":
                condition = tokens[index][1]
                body, index = _parts(tokens, index + 1)
                branches.append((condition, body))
            if index < len(tokens) and tokens[index][0] == "else":
                otherwise, index = _parts(tokens, index + 1)
            if index >= len(tokens) or tokens[index][0] != "end":
                raise ValueError("#if without #end")
            parts.append(("if", branches, otherwise))
            index += 1
        else:
            break
    return parts, index


def _evaluate(parts: list, context: _Context) -> list[Rule]:
    meaningful = [part for part in parts if not (part[0] == "text" and not part[1].strip())]
    if not meaningful:
        return [Rule(value="", note="the template gives nothing: no value")]
    if len(meaningful) > 1:
        raise TooComplex
    part = meaningful[0]
    if part[0] == "text":
        return _text(part[1], context)
    return _chain(part[1], part[2], context)


def _chain(branches: list, otherwise, context: _Context) -> list[Rule]:
    if not branches:
        if otherwise is None:
            return [Rule(value="", note="no #else: no value")]
        return _evaluate(otherwise, context)
    condition, body = branches[0]
    cases = _condition(condition, context)
    yes = _evaluate(body, context)
    rest = None
    out: list[Rule] = []
    for when, truth in _ordered(cases):
        if truth:
            out += _prefix(when, yes)
        else:
            rest = rest if rest is not None else _chain(branches[1:], otherwise, context)
            out += _prefix(when, rest)
        _bounded(out)
    return _cut(out)


def _condition(text: str, context: _Context) -> list:
    try:
        tokens = _condition_tokens(text)
        parser = _ConditionParser(tokens, context)
        cases = parser.expression()
        if parser.index != len(tokens):
            raise ValueError("unexpected text")
        return cases
    except (ValueError, TooComplex):
        shown = _substitute(text.strip(), context)
        return _atom_cases(opaque_atom(f'the test "{shown}" is true', f'the test "{shown}" is false'))


def _condition_tokens(text: str) -> list[tuple[str, str]]:
    tokens, index = [], 0
    while index < len(text):
        if text[index:].strip() == "":
            break
        match = CONDITION_TOKEN.match(text, index)
        if not match or match.end() == index:
            raise ValueError(f"cannot read {text[index:]!r}")
        kind = match.lastgroup
        tokens.append((kind, match.group(kind)))
        index = match.end()
    return tokens


class _ConditionParser:
    """``||``/``or``, ``&&``/``and``, ``!``/``not``, ``==``/``eq``, ``!=``/``ne``, ``.equals()``,
    ``.equalsIgnoreCase()``, ``.isEmpty()``, parentheses; other comparisons are kept as they are."""

    def __init__(self, tokens: list[tuple[str, str]], context: _Context):
        self.tokens, self.index, self.context = tokens, 0, context

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.index] if self.index < len(self.tokens) else ("end", "")

    def take(self) -> tuple[str, str]:
        token = self.peek()
        self.index += 1
        return token

    def expression(self) -> list:
        cases = self.conjunction()
        while self.peek()[1] in ("||", "or"):
            self.take()
            cases = _combine(cases, self.conjunction(), True)
        return cases

    def conjunction(self) -> list:
        cases = self.negation()
        while self.peek()[1] in ("&&", "and"):
            self.take()
            cases = _combine(cases, self.negation(), False)
        return cases

    def negation(self) -> list:
        if self.peek()[1] in ("!", "not"):
            self.take()
            return _not(self.negation())
        return self.comparison()

    def comparison(self) -> list:
        start = self.index
        left = self.operand()
        kind, value = self.peek()
        if value in ("==", "eq", "!=", "ne"):
            self.take()
            right = self.operand()
            cases = self.equal(left, right)
            return _not(cases) if value in ("!=", "ne") else cases
        if value in (">", "<", ">=", "<=", "gt", "lt", "ge", "le"):
            self.take()
            self.operand()
            raw = " ".join(token for _, token in self.tokens[start:self.index])
            shown = _substitute(raw, self.context)
            return _atom_cases(opaque_atom(f'the test "{shown}" is true', f'the test "{shown}" is false'))
        return self.boolean(left)

    def operand(self):
        kind, value = self.take()
        if value == "(":
            cases = self.expression()
            if self.take()[1] != ")":
                raise ValueError("missing )")
            return ("cases", cases, "")
        if kind == "string":
            return ("const", value[1:-1], value)
        if kind == "number":
            return ("const", value, value)
        if kind == "word" and value in ("true", "false"):
            return ("bool", value == "true", value)
        if kind == "word" and value == "null":
            return ("null", None, value)
        if kind == "variable":
            return self.variable(value)
        raise ValueError(f"unexpected {value!r}")

    def variable(self, token: str):
        name = SINGLE_VARIABLE.match(token).group(1)
        methods = METHOD.findall(token[SINGLE_VARIABLE.match(token).end():])
        rules = _variable(name, self.context)
        for index, (method, argument) in enumerate(methods):
            if method in VELOCITY_FUNCTIONS:
                words, function = VALUE_FUNCTIONS[VELOCITY_FUNCTIONS[method]]
                rules = [_convert(rule, words, function) for rule in rules]
            elif method in ("equals", "equalsIgnoreCase", "isEmpty") and index == len(methods) - 1:
                return ("test", (method, argument.strip().strip("'\""), rules), token)
            else:
                raise ValueError(f".{method}() is not read")
        return ("rules", rules, token)

    def equal(self, left, right) -> list:
        sides = []
        for side in (left, right):
            if side[0] in ("cases", "test"):
                raise ValueError("comparison of a test")
            if side[0] == "bool":
                side = ("const", "true" if side[1] else "false", side[2])
            sides.append(side)
        if any(side[0] == "null" for side in sides):
            other = next((side for side in sides if side[0] != "null"), None)
            return _not(_truthy(other[1])) if other and other[0] == "rules" else [((), True)]
        return _equality(*sides)

    def boolean(self, side) -> list:
        kind = side[0]
        if kind == "cases":
            return side[1]
        if kind == "bool":
            return [((), side[1])]
        if kind == "rules":
            return _truthy(side[1])
        if kind == "test":
            method, argument, rules = side[1]
            if method == "isEmpty":
                return _not(_truthy(rules))
            return _compare(rules, argument, method == "equalsIgnoreCase")
        raise ValueError("not a test")


# -- states and transitions -------------------------------------------------------------------------


def resolve(rules: list[Rule], states: list[dict]) -> list[Rule]:
    """The rules with their *target*: the technical name of the state they give (matched without
    case), or a placeholder. A copied value gives the state of the same technical name: one rule per
    state, then one for any other value."""
    names: dict[str, str] = {}
    for state in states:
        name = str(state.get("technicalName") or "")
        if name:
            names.setdefault(name.lower(), name)
    out = []
    for rule in rules:
        if rule.value is not None:
            missing = NO_VALUE if rule.value == "" else NOT_STATE + rule.value
            out.append(replace(rule, target=names.get(rule.value.lower()) or missing))
        elif rule.subject and not rule.unknown:
            for name in names.values():
                merged = _merge(rule.when, ((value_atom(rule.subject, {name}), True),))
                if merged is not None:
                    out.append(replace(rule, when=merged, value=name, target=name,
                                       note=f"copied from {rule.subject}"))
            out.append(replace(rule, target=OTHER_VALUE + rule.subject))
        else:
            out.append(replace(rule, target=UNKNOWN + rule.dynamic))
    return out


def is_state(target: str) -> bool:
    return bool(target) and not target.startswith("?")


@dataclass
class Transition:
    source: str
    target: str
    kinds: set = field(default_factory=set)                     # TIME and/or VALUE (data)
    triggers: list[str] = field(default_factory=list)
    number: int = 0
    workflows: list[str] = field(default_factory=list)

    @property
    def driven_by(self) -> str:
        if self.kinds == {TIME}:
            return "Time"
        return "Time or data" if TIME in self.kinds else "Data"

    @property
    def when(self) -> str:
        return "; or ".join(self.triggers)


@dataclass
class _Variable:
    kind: str
    subject: str
    domain: list
    atoms: list = field(default_factory=list)


def _variables(rules: list[Rule]) -> dict[tuple, _Variable]:
    found: dict[tuple, _Variable] = {}
    for rule in rules:
        for atom, _ in rule.when:
            variable = found.setdefault(atom.variable, _Variable(atom.kind, atom.subject, []))
            if atom not in variable.atoms:
                variable.atoms.append(atom)
    for variable in found.values():
        if variable.kind == VALUE:
            values = set().union(*(atom.values for atom in variable.atoms))
            variable.domain = [*sorted(values, key=lambda v: (v != "", v)), OTHER]
        elif variable.kind == TIME:
            variable.domain = sorted({atom.offset for atom in variable.atoms})     # thresholds, in order
        else:
            variable.domain = [False, True]
    return found


def transitions(rules: list[Rule]) -> tuple[list[Transition], Counter, str]:
    """The transitions between the targets of *rules* (see :func:`resolve`), how many combinations of the
    conditions select each rule (by index), and a note when there are too many combinations to try."""
    variables = _variables(rules)
    keys = list(variables)
    sizes = [len(variables[k].domain) + 1 if variables[k].kind == TIME else len(variables[k].domain)
             for k in keys]
    if math.prod(sizes) > MAX_COMBINATIONS:
        return [], Counter(), (f"The mapping combines too many conditions ({math.prod(sizes)} combinations): "
                               "the transitions are not drawn.")
    position = {key: index for index, key in enumerate(keys)}
    checks = []
    for rule in rules:
        tests = []
        for atom, positive in rule.when:
            variable = variables[atom.variable]
            if atom.kind == VALUE:
                good = {i for i, v in enumerate(variable.domain) if v in atom.values}
            elif atom.kind == TIME:          # phase p: the p first thresholds are reached
                rank = variable.domain.index(atom.offset)
                good = set(range(rank + 1, len(variable.domain) + 1))
            else:
                good = {1}
            tests.append((position[atom.variable], good, positive))
        checks.append(tests)

    def decide(combination) -> int:
        for index, tests in enumerate(checks):
            if all((combination[k] in good) == positive for k, good, positive in tests):
                return index
        return -1

    chosen = {combination: decide(combination) for combination in itertools.product(*map(range, sizes))}
    used = Counter(index for index in chosen.values() if index >= 0)
    targets = [rule.target for rule in rules]
    found: dict[tuple[str, str], dict] = {}
    for combination, index in chosen.items():
        source = targets[index] if index >= 0 else NO_VALUE
        for k, key in enumerate(keys):
            variable = variables[key]
            current = combination[k]
            options = [current + 1] if variable.kind == TIME else range(sizes[k])
            for option in options:
                if option == current or option >= sizes[k]:
                    continue
                changed = (*combination[:k], option, *combination[k + 1:])
                other = chosen[changed]
                target = targets[other] if other >= 0 else NO_VALUE
                if target != source:
                    found.setdefault((source, target), {}).setdefault(key, set()).add(
                        (current, option) if variable.kind == TIME else option)
    out = []
    for (source, target), changes in found.items():
        transition = Transition(source, target)
        for key in sorted(changes, key=lambda k: ({TIME: 0, VALUE: 1}.get(k[0], 2), str(k[1]))):
            variable = variables[key]
            transition.kinds.add(TIME if variable.kind == TIME else VALUE)
            transition.triggers += _triggers(variable, changes[key])
        out.append(transition)
    return out, used, ""


ANY = "*"                       # the source of a transition made from every other state alike


def collapse(found: list[Transition], live: set[str]) -> list[Transition]:
    """The transitions into a state from every other state of *live* (the targets the mapping can give)
    under the same conditions, as one transition from :data:`ANY`: a copied value leads from any state to
    the state of the same name, and would otherwise draw every pair."""
    by_target: dict[str, list[Transition]] = defaultdict(list)
    for transition in found:
        by_target[transition.target].append(transition)
    out = []
    for target, into in by_target.items():
        others = live - {target}
        same = {(t.when, frozenset(t.kinds)) for t in into}
        if len(others) >= 2 and {t.source for t in into} == others and len(same) == 1:
            out.append(Transition(ANY, target, set(into[0].kinds), list(into[0].triggers)))
        else:
            out += into
    return out


def _triggers(variable: _Variable, changes: set) -> list[str]:
    if variable.kind == TIME:
        texts = []
        for _, phase in sorted(changes):
            offset = variable.domain[phase - 1]
            atom = next(a for a in variable.atoms if a.offset == offset)
            texts.append(atom.text)
        return list(dict.fromkeys(texts))
    if variable.kind == VALUE:
        values = [variable.domain[i] for i in sorted(changes)]
        subject = variable.subject
        if OTHER in values:
            named = [v for v in variable.domain if v not in values and v != OTHER]
            return [f"{subject} changes to any value but {_quoted(named)}" if named else f"{subject} changes"]
        if values == [""]:
            return [f"{subject} is emptied"]
        return [f"{subject} becomes {_quoted(values)}"]
    atom = variable.atoms[0]
    return [atom.text if True in {variable.domain[i] for i in changes} else atom.negation]


def decision_rows(rules: list[Rule], used: Counter | None = None) -> list[dict]:
    """The decision list in words: ``{"#", "When", "Target", "Applies"}``."""
    rows = []
    for index, rule in enumerate(rules):
        text = condition_text(rule.when)
        if index == 0:
            when = f"If {text}" if text else "Always"
        else:
            when = f"Otherwise, if {text}" if text else "Otherwise"
        applies = "yes" if used is None or used.get(index) else "never: earlier rules always apply first"
        rows.append({"#": index + 1, "When": when, "Target": rule.target, "Applies": applies,
                     "Note": rule.note})
    return rows

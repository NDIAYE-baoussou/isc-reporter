"""How the lifecycle state is decided, read from the cloudLifecycleState mapping, and its transitions."""

from isc_reporter import lifecycle_model as model


def account(attribute, source="HR"):
    return {"type": "accountAttribute", "attributes": {"sourceName": source, "attributeName": attribute}}


def iso(attribute):
    return {"type": "reference", "attributes": {"id": "ISO date", "input": account(attribute)}}


def flag(attribute, today="now", operator="LTE"):
    return {"type": "dateCompare", "attributes": {"firstDate": iso(attribute), "secondDate": today,
                                                  "operator": operator, "positiveCondition": "yes",
                                                  "negativeCondition": "no"}}


TRANSFORMS = {"ISO date": {"name": "ISO date", "type": "dateFormat",
                           "attributes": {"inputFormat": "dd/MM/yyyy", "outputFormat": "ISO8601"}}}
STATES = [{"technicalName": name} for name in ("prehire", "active", "leave", "inactive", "terminated")]
VELOCITY = {"type": "static", "attributes": {
    "requiresPeriodicRefresh": "true",
    "gone": flag("endDate", {"type": "dateMath", "attributes": {"expression": "now-30d"}}),
    "ended": flag("endDate"), "started": flag("hireDate"), "status": account("status"),
    "value": "#if($gone == 'yes')terminated#elseif($ended == 'yes')inactive"
             "#elseif($status == 'L' || $status.equals('S'))leave"
             "#elseif($started == 'yes')active#{else}prehire#end"}}


def decide(definition, states=STATES, transforms=TRANSFORMS):
    built = model.build(definition, transforms)
    rules = model.resolve(built.rules, states)
    found, used, note = model.transitions(rules)
    return built, rules, {(t.source, t.target): t for t in found}, used, note


def test_dates_and_a_status_in_a_velocity_template():
    built, rules, found, used, note = decide(VELOCITY)
    rows = model.decision_rows(rules, used)
    assert [(r["When"], r["Target"]) for r in rows] == [
        ("If 30 days have passed since HR.endDate", "terminated"),
        ("Otherwise, if HR.endDate is reached", "inactive"),
        ("Otherwise, if HR.status is 'L' or 'S'", "leave"),
        ("Otherwise, if HR.hireDate is reached", "active"),
        ("Otherwise", "prehire")]
    assert all(r["Applies"] == "yes" for r in rows) and built.refreshed and built.timed and not note
    assert found[("prehire", "active")].when == "HR.hireDate is reached"
    assert found[("prehire", "active")].driven_by == "Time"
    assert found[("active", "inactive")].when == "HR.endDate is reached"
    assert found[("inactive", "terminated")].when == "30 days have passed since HR.endDate"
    assert found[("active", "leave")].when == "HR.status becomes 'L' or 'S'"
    assert found[("leave", "active")].when == "HR.status changes to any value but 'L' or 'S'"
    assert found[("leave", "active")].driven_by == "Data"
    # the end date + 30 days is never reached before the end date: no shortcut from active to terminated
    assert ("active", "terminated") not in found and ("inactive", "active") not in found
    assert not [key for key in found if key[0] == "terminated"]                     # time only goes forward


def test_date_comparisons_in_every_direction():
    def first(definition):
        rules = model.resolve(model.build(definition, TRANSFORMS).rules, STATES)
        return model.decision_rows(rules)[0]["When"]

    def compare(first_date, second_date, operator):
        return {"type": "dateCompare", "attributes": {"firstDate": first_date, "secondDate": second_date,
                                                      "operator": operator, "positiveCondition": "active",
                                                      "negativeCondition": "prehire"}}

    assert first(compare(iso("hireDate"), "now", "LTE")) == "If HR.hireDate is reached"
    assert first(compare(iso("hireDate"), "now", "LT")) == "If HR.hireDate has passed"
    assert first(compare("now", iso("hireDate"), "GTE")) == "If HR.hireDate is reached"
    gt = model.build(compare(iso("hireDate"), "now", "GT"), TRANSFORMS).rules        # in the future: prehire
    assert (model.condition_text(gt[0].when), gt[0].value) == ("HR.hireDate is reached", "prehire")
    soon = {"type": "dateMath", "attributes": {"expression": "now+7d"}}
    assert first(compare(iso("hireDate"), soon, "LTE")) == "If HR.hireDate is 7 days away or less"
    later = {"type": "dateMath", "attributes": {"expression": "+1M", "input": iso("endDate")}}
    assert first(compare(later, "now", "LTE")) == "If 1 month has passed since HR.endDate"
    both = first(compare(iso("endDate"), iso("hireDate"), "LT"))
    assert both == "If HR.endDate is before HR.hireDate"


def test_lookups_with_and_without_default():
    lowered = {"type": "lower", "attributes": {"input": account("st")}}
    lookup = {"type": "lookup", "attributes": {"input": lowered,
                                               "table": {"a": "active", "e": "active", "t": "terminated"}}}
    _, rules, found, _, _ = decide(lookup)
    assert [(model.condition_text(r.when), r.target) for r in rules] == [
        ("HR.st in lower case is 'a' or 'e'", "active"), ("HR.st in lower case is 't'", "terminated"),
        ("", model.NO_VALUE)]
    assert rules[-1].note.startswith("the lookup table has no default")
    assert found[("active", model.NO_VALUE)].when == \
        "HR.st in lower case changes to any value but 'a', 'e' or 't'"
    lookup["attributes"]["table"]["default"] = "Inactive"                            # matched without case
    _, rules, _, _, _ = decide(lookup)
    assert rules[-1].target == "inactive"


def test_a_copied_value_gives_the_state_of_the_same_name_from_any_state():
    _, rules, found, used, _ = decide(account("status"), STATES[:3])
    assert [r.target for r in rules] == ["prehire", "active", "leave", model.OTHER_VALUE + "HR.status"]
    assert rules[0].note == "copied from HR.status"
    live = {rule.target for index, rule in enumerate(rules) if used.get(index)}
    collapsed = model.collapse(list(found.values()), live)
    assert {(t.source, t.target) for t in collapsed} == {(model.ANY, t.target) for t in collapsed}
    assert {t.target: t.when for t in collapsed}["leave"] == "HR.status becomes 'leave'"


def test_conditional_and_first_valid():
    conditional = {"type": "conditional", "attributes": {
        "expression": "$s eq T", "s": account("status"), "positiveCondition": "terminated",
        "negativeCondition": "$started",
        "started": {"type": "dateCompare", "attributes": {"firstDate": "now", "secondDate": iso("hireDate"),
                                                          "operator": "GTE", "positiveCondition": "active",
                                                          "negativeCondition": "prehire"}}}}
    _, rules, found, _, _ = decide(conditional)
    assert [r.target for r in rules] == ["terminated", "active", "prehire"]
    assert found[("active", "terminated")].when == "HR.status becomes 'T'"
    first_valid = {"type": "firstValid", "attributes": {"values": [
        {"type": "lookup", "attributes": {"input": account("status"),
                                          "table": {"T": "terminated", "default": ""}}},
        account("override"), "active"]}}
    _, rules, _, _, _ = decide(first_valid, STATES[:2] + STATES[-1:])
    texts = [(model.condition_text(r.when), r.target) for r in rules]
    assert texts[0] == ("HR.status is 'T'", "terminated")
    assert ("HR.override has a value", model.OTHER_VALUE + "HR.override") in texts
    assert texts[-1] == ("", "active")


def test_the_input_given_next_to_a_named_transform():
    transforms = {"Status": {"name": "Status", "type": "lookup", "attributes": {"table": {
        "A": "active", "default": "inactive"}}}}
    mapping = {"type": "reference",
               "attributes": {"id": "Status", "sourceName": "HR", "attributeName": "code"}}
    rules = model.build(mapping, transforms).rules
    assert [(model.condition_text(r.when), r.value) for r in rules] == [("HR.code is 'A'", "active"),
                                                                       ("", "inactive")]


def test_what_cannot_be_read():
    built = model.build({"type": "rule", "attributes": {"name": "Lifecycle Rule"}})
    assert built.rules[0].unknown and "cannot be read" in built.notes[0]
    assert model.resolve(built.rules, STATES)[0].target.startswith(model.UNKNOWN)
    missing = model.build({"type": "reference", "attributes": {"id": "Nowhere"}}, {})
    assert missing.rules[0].unknown and missing.notes == ["The transform 'Nowhere' was not found."]
    loop = model.build({"type": "reference", "attributes": {"id": "A"}},
                       {"A": {"name": "A", "type": "reference", "attributes": {"id": "A"}}})
    assert "calls itself" in loop.notes[0]
    for template in ("#set($x = 1)active", "#if($a)x#end#if($b)y#end", "#if($a"):
        built = model.build({"type": "static", "attributes": {"value": template}})
        assert built.rules[0].unknown and built.notes[0].startswith("Velocity template not read")
    unread = model.build({"type": "static", "attributes": {"value": "#if($a > $b)active#{else}inactive#end"}})
    assert model.condition_text(unread.rules[0].when) == 'the test "$a > $b" is true'
    assert not model.build("active").rules[0].when and model.build(None).rules[0].value == ""


def test_conditions_that_cannot_hold_together_are_dropped():
    reached = model.time_atom("HR.endDate", 0)
    later = model.time_atom("HR.endDate", 30)
    status = model.value_atom("HR.status", {"A"})
    other = model.value_atom("HR.status", {"T"})
    assert model._merge(((later, True),), ((reached, False),)) is None           # +30 days without the day
    assert model._merge(((status, True),), ((other, True),)) is None
    assert model._merge(((status, True),), ((other, False),)) == ((status, True),)   # implied: left out
    assert model._merge(((later, True),), ((reached, True),)) == ((later, True),)


def test_too_many_combinations(monkeypatch):
    monkeypatch.setattr(model, "MAX_COMBINATIONS", 4)
    _, rules, found, _, note = decide(VELOCITY)
    assert not found and note.startswith("The mapping combines too many conditions")


def long_chain(branches: int, tests: int = 3) -> dict:
    """``#if($a0 == 'Y' && $b0 == 'Y' && $c0 == 'Y')... #elseif(...)``, each branch on its own attributes."""
    attrs, parts = {}, []
    for i in range(branches):
        names = [f"{letter}{i}" for letter in "abc"[:tests]]
        attrs.update({name: account(name) for name in names})
        test = " && ".join(f"${name} == 'Y'" for name in names)
        parts.append(f"{'#if' if i == 0 else '#elseif'}({test}){('leave', 'inactive')[i % 2]}")
    return {"type": "static", "attributes": {**attrs, "value": "".join(parts) + "#{else}active#end"}}


def test_a_long_elseif_chain_stays_small():
    # A condition with three tests is false in three ways: what follows it was repeated for each, and
    # twelve branches gave 797,161 rules (the report seemed blocked). The first false case decides alone.
    built = model.build(long_chain(12), {})
    assert len(built.rules) == 13 and not built.notes
    assert model.condition_text(built.rules[1].when) == "HR.a1 is 'Y' and HR.b1 is 'Y' and HR.c1 is 'Y'"
    assert built.rules[-1] == model.Rule(value="active")
    _, rules, found, used, _ = decide(long_chain(2), STATES, {})
    assert set(found) == {("leave", "inactive"), ("inactive", "leave"), ("leave", "active"),
                          ("active", "leave"), ("inactive", "active"), ("active", "inactive")}


def test_a_mapping_with_too_many_rules(monkeypatch):
    monkeypatch.setattr(model, "MAX_RULES", 5)
    lookup = {"type": "lookup", "attributes": {"input": account("code"), "table": {
        **{f"C{i}": f"state{i}" for i in range(8)}, "default": "active"}}}
    built = model.build({"type": "firstValid", "attributes": {"values": [lookup, "active"]}}, {})
    assert [rule.unknown for rule in built.rules] == [True]
    assert built.notes == ["The mapping has more than 5 cases: it is not read as rules, and the transitions "
                           "are not drawn."]

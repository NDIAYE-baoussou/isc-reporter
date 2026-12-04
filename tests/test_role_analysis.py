"""Role analysis: the attributes and values the roles select on, value mapping, and fewer roles."""

import csv
import json
from types import SimpleNamespace

from openpyxl import load_workbook

from conftest import FakeApi, FakeIsc, Raw
from isc_reporter import cli
from isc_reporter import role_analysis as ra

HR = "h" * 32


def leaf(attribute, value, operation="EQUALS", kind="IDENTITY", source=None):
    key = {"type": kind, "property": f"attribute.{attribute}", **({"sourceId": source} if source else {})}
    return {"operation": operation, "key": key, **({"values": value} if isinstance(value, list)
                                                   else {"stringValue": value})}


def group(operation, *children):
    return {"operation": operation, "children": list(children)}


def role(name, criteria, *profiles, enabled=True, **extra):
    return {"id": name.lower().replace(" ", "-"), "name": name, "enabled": enabled,
            "accessProfiles": [{"type": "ACCESS_PROFILE", "id": p, "name": p} for p in profiles],
            "membership": {"type": "STANDARD", "criteria": criteria} if criteria else None, **extra}


def person(ident, department, state, job=""):
    return {"id": ident, "name": ident, "attributes": {"department": department, "cloudLifecycleState": state,
                                                       **({"jobCode": job} if job else {})}}


IDENTITIES = [person("a", "Finance", "active", "200"), person("b", "finance", "joiner", "17"),
              person("c", "IT", "active", "200"), person("d", "Sales", "inactive"),
              person("e", "Legal", "active"), person("f", "Legal", "inactive")]
ROLES = [
    role("Finance A", group("AND", leaf("department", "Finance"),
                            leaf("cloudLifecycleState", ["active", "joiner"])), "fin-read"),
    # the same criteria, written another way: in another order, an OR of single values, another case
    role("Finance B", group("AND", group("OR", leaf("cloudLifecycleState", "joiner"),
                                         leaf("cloudLifecycleState", "active")),
                            leaf("department", "FINANCE")), "fin-reports"),
    role("IT", leaf("department", "IT"), "tickets"),
    role("Sales Desk", leaf("department", "Sales"), "tickets"),
    role("Old", leaf("department", "Legal"), "legal", enabled=False),
    role("Nothing", leaf("department", "Legal")),
    role("Payroll", leaf("jobCode", ["000200"]), "payroll"),
    role("Active staff", leaf("cloudLifecycleState", "active"), "mail"),
    role("Working", leaf("cloudLifecycleState", ["inactive", "joiner"], "NOT_EQUALS"), "intranet"),
    role("Staff", group("AND", leaf("department", "Interns", "NOT_EQUALS"),
                        leaf("cloudLifecycleState", "active")), "staff"),
    role("Legal Reader", group("AND", leaf("department", "Legal"), leaf("cloudLifecycleState", "active")),
         "wiki"),
    role("Legal Team", leaf("department", "Legal"), "wiki", "legal-2"),
]


def data(**changes):
    return ra.RoleData(**{"roles": ROLES, "identities": IDENTITIES, "origin": "test", **changes})


def suggestions(result) -> dict[str, list[tuple[str, int]]]:
    found: dict[str, list[tuple[str, int]]] = {}
    for row in result.suggestions:
        found.setdefault(row["Suggestion"], []).append((row["Role names"].replace("\n", ", "),
                                                        row["Roles fewer"]))
    return found


def test_criteria_written_differently_have_the_same_form():
    first, second = (ra.canonical(r["membership"]["criteria"]) for r in ROLES[:2])
    assert first == second
    assert ra.canonical(leaf("department", ["IT", "Sales"])) == ra.canonical(
        group("OR", leaf("department", "sales"), leaf("department", "it")))
    assert ra.canonical(leaf("department", ["IT", "Sales"], "NOT_EQUALS")) == ra.canonical(
        group("AND", leaf("department", "Sales", "NOT_EQUALS"), leaf("department", "IT", "NOT_EQUALS")))
    assert ra.canonical(leaf("department", "IT")) != ra.canonical(leaf("department", "IT", "NOT_EQUALS"))
    it, hr = (ra.shape(ra.canonical(leaf("department", value))) for value in ("IT", "HR"))
    assert it == hr


def test_merged_criteria_take_every_value_of_the_criterion_that_differs():
    state = leaf("cloudLifecycleState", "active")
    found = ra.merged([group("AND", leaf("department", "IT"), state),
                       group("AND", state, leaf("department", ["Sales", "it"]))])
    assert found == {"operation": "AND", "children": [
        {"operation": "EQUALS", "key": leaf("department", "")["key"], "values": ["IT", "Sales"]}, state]}
    assert ra.merged([leaf("department", "IT"), leaf("location", "Paris")]) == {
        "operation": "OR", "children": [leaf("department", "IT"), leaf("location", "Paris")]}
    deep = group("AND", group("OR", leaf("department", "IT"), group("AND", state, leaf("location", "Paris"))),
                 leaf("jobCode", "1"))
    assert ra.merged([deep, leaf("department", "HR")]) is None          # beyond the 3 levels ISC accepts


def test_the_values_the_roles_use_and_the_identities_that_have_them():
    result = ra.analyse(data())
    rows = {(row["Attribute"], row["Operation"], row["Value"]): row for row in result.values}
    finance = rows[("department", "is", "Finance")]
    assert (finance["Roles"], finance["Identities"], finance["Check"]) == (2, 2, ra.HELD)    # case ignored
    assert finance["Role names"] == "Finance A\nFinance B"
    assert ("department", "is", "FINANCE") not in rows
    legal = rows[("department", "is", "Legal")]
    assert (legal["Roles"], legal["Enabled roles"], legal["Identities"]) == (4, 3, 2)
    payroll = rows[("jobCode", "is", "000200")]
    assert (payroll["Identities"], payroll["Check"]) == (0, ra.NOT_HELD)
    assert payroll["Close values held"] == "'200' (2)"                  # the same code, another format
    assert rows[("department", "is not", "Interns")]["Check"] == ra.NOT_HELD
    attributes = {row["Attribute"]: row for row in result.attributes}
    assert attributes["department"]["Roles"] == 9
    assert attributes["jobCode"]["Values no identity has"] == 1
    assert attributes["department"]["Held values used by no role"] == 0
    roles = {row["Role"]: row for row in result.roles}
    assert roles["Payroll"]["Values no identity has"] == "jobCode is '000200'"
    assert (roles["Legal Team"]["Identities"], roles["Working"]["Identities"]) == (2, 3)
    assert roles["Legal Team"]["Access profiles"] == "wiki\nlegal-2"           # one name per line
    assert roles["Legal Team"]["Entitlements"] == ""
    assert roles["Nothing"]["Access profiles"] == ""
    assert (result.identities, result.selected) == (6, 6)


def test_suggestions_to_have_fewer_roles():
    result = ra.analyse(data())
    found = suggestions(result)
    assert found[ra.NOTHING] == [("Nothing", 1)]
    assert found[ra.DISABLED] == [("Old", 1)]
    assert found[ra.NOBODY] == [("Payroll", 0)]           # its value is held in another format: to correct
    assert found[ra.SAME_CRITERIA] == [("Finance A, Finance B", 1)]
    assert found[ra.SAME_ACCESS] == [("IT, Sales Desk", 1)]
    assert found[ra.SAME_IDENTITIES] == [("Active staff, Staff, Working", 2)]
    assert found[ra.COVERED] == [("Legal Reader, Legal Team", 1)]
    assert found[ra.SIMILAR] == [("IT, Legal Team, Sales Desk", 0)]
    assert ("Legal Reader", 0) in found[ra.ONE]
    assert found[ra.ALWAYS] == [("Staff", 0)]
    assert result.saved == 7
    same_access = next(row for row in result.suggestions if row["Suggestion"] == ra.SAME_ACCESS)
    assert same_access["Proposed criteria"] == "department is 'IT' or 'Sales'"
    assert json.loads(same_access["Proposed criteria (JSON)"])["values"] == ["IT", "Sales"]
    roles = {row["Role"]: row["Suggestions"] for row in result.roles}
    assert roles["Legal Reader"].startswith("Covered by another role: 'Legal Team'")
    assert "Covers 'Legal Reader'" in roles["Legal Team"]
    assert roles["IT"].startswith("Same access (with 'Sales Desk')")
    dashboard = ra.build_dashboard(result)
    assert ("Roles after the suggestions", "5  (-7)") == dashboard.kpis[5][:2]
    remote = ra.analyse(data(roles=[role("Remote", leaf("location", "Remote"), "vpn")]))
    assert suggestions(remote)[ra.NOBODY] == [("Remote", 1)]          # no close value: to delete


def test_without_identities_only_the_configuration_counts():
    result = ra.analyse(data(identities=None))
    assert {row["Check"] for row in result.values} == {ra.NOT_CHECKED}
    found = suggestions(result)
    assert ra.NOBODY not in found and ra.SAME_IDENTITIES not in found and ra.COVERED not in found
    assert result.saved == 4                                            # nothing, old, finance, same access
    assert result.roles[0]["Notes"] == "Identities not evaluated: identities not read."


def test_criteria_on_accounts_need_the_accounts():
    hr_role = role("HR Partner", group("OR", leaf("department", "HR"),
                                       leaf("jobCode", "HRBP", kind="ACCOUNT", source=HR)), "hr")
    without = ra.analyse(data(roles=[hr_role], sources={HR: "HR System"}))
    assert without.units[0].members is None
    assert without.roles[0]["Notes"] == "Identities not evaluated: accounts of HR System not read."
    accounts = {HR: {"e": [{"jobCode": "hrbp"}], "f": [{"jobCode": "DEV"}]}}
    found = ra.analyse(data(roles=[hr_role], sources={HR: "HR System"}, accounts=accounts))
    assert found.units[0].members == {"e"}
    attribute = next(row for row in found.attributes if row["Kind"] == ra.KINDS["ACCOUNT"])
    assert (attribute["Source"], attribute["Identities with a value"]) == ("HR System", 2)


def test_new_values_rewrite_the_criteria():
    value_map = {("department", "it"): ["DSI"], ("department", "sales"): ["DSI"],
                 ("department", "legal"): ["JUR", "LEGAL"], ("department", "interns"): [],
                 ("cloudlifecyclestate", "active"): ["active"]}
    node, to_define, emptied = ra.remap(ROLES[9]["membership"]["criteria"], value_map)
    assert node == leaf("cloudLifecycleState", "active")                 # 'is not' with no value: dropped
    assert not to_define and not emptied
    node, to_define, emptied = ra.remap(ROLES[10]["membership"]["criteria"], value_map)
    assert node["children"][0] == {"operation": "EQUALS", "key": leaf("department", "")["key"],
                                   "values": ["JUR", "LEGAL"]}
    node, to_define, emptied = ra.remap(ROLES[0]["membership"]["criteria"], value_map)
    assert to_define == [("department", "Finance"), ("cloudLifecycleState", "joiner")] and not emptied
    assert ra.remap(group("AND", leaf("department", "Interns"), leaf("location", "Paris")), value_map)[2]

    result = ra.analyse(data(value_map=value_map))
    rows = {row["Role"]: row for row in result.new_criteria}
    assert rows["IT"]["Status"] == ra.TO_UPDATE and rows["IT"]["Draft"] == "new-criteria/it.json"
    assert result.drafts["new-criteria/it.json"] == [
        {"op": "replace", "path": "/membership/criteria", "value": leaf("department", "DSI")}]
    assert rows["Finance A"]["Status"] == ra.TO_COMPLETE
    assert rows["Finance A"]["Values to define"] == "department 'Finance'\ncloudLifecycleState 'joiner'"
    assert rows["Active staff"]["Status"] == ra.UNCHANGED and not rows["Active staff"]["Draft"]
    assert "Payroll" not in rows or rows["Payroll"]["Status"] == ra.TO_COMPLETE
    mapping = {(row["Attribute"], row["Value"]): row["New value"] for row in result.mapping}
    assert mapping[("department", "Legal")] == "JUR | LEGAL"
    assert mapping[("department", "Interns")] == ra.REMOVED
    assert mapping[("department", "Finance")] == ""                      # still to define
    assert {(row["Attribute"], row["Value"]) for row in result.to_define} >= {("department", "Finance")}


def test_roles_the_new_values_make_the_same():
    roles = [role("Sales", leaf("department", "Sales"), "crm"),
             role("Marketing", leaf("department", "Marketing"), "crm-campaigns")]
    value_map = {("department", "sales"): ["COM"], ("department", "marketing"): ["COM"]}
    result = ra.analyse(data(roles=roles, value_map=value_map, identities=None))
    assert suggestions(result)[ra.NEW_SAME] == [("Marketing, Sales", 1)]


def test_only_the_values_from_the_old_source_are_to_define():
    profile = {"id": "employees", "name": "Employees", "authoritativeSource": {"id": HR, "name": "HR System"},
               "identityAttributeConfig": {"attributeTransforms": [
                   {"identityAttributeName": "department", "transformDefinition": {
                       "type": "accountAttribute", "attributes": {"sourceName": "HR System",
                                                                  "attributeName": "dept"}}}]}}
    result = ra.analyse(data(profiles=[profile], old_source="HR System", sources={HR: "HR System"}))
    attributes = {row["Attribute"]: row for row in result.attributes}
    assert attributes["department"]["Changes with the migration"] == "computed from HR System (Employees)"
    assert attributes["department"]["Computed from"] == "HR System: dept"
    assert attributes["cloudLifecycleState"]["Changes with the migration"] == ""
    mapping = {(row["Attribute"], row["Value"]): row["New value"] for row in result.mapping}
    assert mapping[("department", "IT")] == ""                           # to give by the HR team
    assert mapping[("cloudLifecycleState", "active")] == "active"        # not from the HR source: kept
    assert list(result.mapping[0]) == ["Attribute", "Display name", "Changes with the migration", "Value",
                                       "Roles", "Identities", "New value"]
    assert len(result.changing) == 9
    with_map = ra.analyse(data(profiles=[profile], old_source="HR System", sources={HR: "HR System"},
                               value_map={("department", "it"): ["DSI"]}))
    assert {row["Attribute"] for row in with_map.to_define} == {"department"}


def test_the_dashboard_says_what_to_do_and_sums_up(tmp_path):
    from isc_reporter import dashboard

    report = ra.build_dashboard(ra.analyse(data(value_map={("department", "it"): ["DSI"]})))
    assert ("Values no identity has", "2  (1 in another format)") == report.kpis[2][:2]
    blocks = {block.title: block for block in report.blocks}
    assert list(blocks) == ["What to do", "Values for the HR team to give", "Fewer roles", "By attribute"]
    steps = blocks["What to do"].rows
    assert [step["Who"] for step in steps] == ["HR team"] + ["Migration team"] * 4 + ["Role owners"]
    assert steps[0]["What to do"].startswith("Give the new value of 8 value(s) the roles use (department: 4, "
                                             "cloudLifecycleState: 3, jobCode: 1)")
    assert steps[1]["What to do"] == ("Correct 1 value(s) the identities have in another format: jobCode "
                                      "'000200' (held as '200' (2)); in 1 role(s): Payroll.")
    assert steps[-1]["What to do"].startswith("Review the 12 suggestion(s) to have fewer roles: 7 roles "
                                              "fewer (3 deleted, 4 merged), from 12 to 5")
    give = blocks["Values for the HR team to give"].rows
    assert give[0] == {"Attribute": "cloudLifecycleState", "Value": "active", "Roles": 5, "Identities": 3,
                       "Used by": "Active staff, Finance A, Finance B, Legal Reader, Staff"}
    assert ("department", "IT") not in {(row["Attribute"], row["Value"]) for row in give}     # given: DSI
    fewer = blocks["Fewer roles"].rows
    assert fewer[-1]["What to do"] == "12 roles today, 5 if every suggestion is applied."
    assert sum(row["Roles fewer"] for row in fewer[:-1]) == fewer[-1]["Roles fewer"] == 7
    assert not blocks["By attribute"].pdf and all(block.pdf for block in report.blocks[:-1])
    assert [chart.title for chart in report.charts][2:6] == [
        "Identities with the values the roles use", "New values, by attribute", "Roles, by membership",
        "Criteria with the new values"]

    sheet = load_workbook(dashboard.write_xlsx(report, str(tmp_path / "r.xlsx")))["Dashboard"]
    cells: dict = {}
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value is not None:
                cells.setdefault(cell.value, cell)                         # the first one
    title = cells["What to do"]                                            # under the charts
    assert title.row > 4 + 2 * 3 + 4 * 18 and title.column == 2
    assert cells["HR team"].fill.fgColor.rgb.endswith(ra.WHO_FILLS["HR team"])
    assert sheet.row_dimensions[cells["HR team"].row].height >= 3 * 15        # the long step on 3 lines
    assert {"Values for the HR team to give", "Fewer roles", "By attribute"} <= set(cells)


def test_the_roles_most_affected_by_the_migration():
    profile = {"id": "employees", "name": "Employees", "authoritativeSource": {"id": HR, "name": "HR System"},
               "identityAttributeConfig": {"attributeTransforms": [{"identityAttributeName": "department",
                                                                    "transformDefinition": {
                                                                        "type": "accountAttribute",
                                                                        "attributes": {
                                                                            "sourceName": "HR System",
                                                                            "attributeName": "dept"}}}]}}
    report = ra.build_dashboard(ra.analyse(data(profiles=[profile], old_source="HR System",
                                                sources={HR: "HR System"})))
    block = next(b for b in report.blocks if b.title == "Roles most affected by the migration of HR System")
    assert block.rows[0] == {"Role": "Staff", "Identities": 3, "Depends on": "department",
                             "Suggestions": "Same identities\nCondition always met"}
    assert report.kpis[3][:2] == ("Roles depending on HR System", "9")
    assert report.charts[2].title == "Identities with the values that may change"
    assert set(report.charts[2].categories) == {"department 'Finance'", "department 'Legal'",
                                                 "department 'IT'", "department 'Sales'"}


def test_read_value_map(tmp_path):
    path = tmp_path / "map.csv"
    path.write_text("Attribute;Display name;Value;Roles;Identities;New value\n"
                    "department;Department;Finance;2;10;FIN\n"
                    "department;Department;IT;1;5; DSI | INFRA \n"
                    "department;Department;Interns;1;0;(none)\n"
                    "department;Department;Legal;1;3;\n", encoding="utf-8")
    assert ra.read_value_map(str(path)) == {("department", "finance"): ["FIN"],
                                            ("department", "it"): ["DSI", "INFRA"],
                                            ("department", "interns"): [], ("department", "legal"): None}


def test_write_outputs(tmp_path):
    result = ra.analyse(data(value_map={("department", "it"): ["DSI"]}))
    written = ra.write_outputs(result, str(tmp_path), ("xlsx", "pdf", "csv"))
    names = {path.replace(str(tmp_path), "").replace("\\", "/").lstrip("/") for path in written}
    assert {"role-analysis.xlsx", "role-analysis.pdf", "value-mapping.csv", "values.csv", "roles.csv",
            "optimization.csv", "attributes.csv", "new-criteria.csv", "new-criteria/it.json"} <= names
    book = load_workbook(tmp_path / "role-analysis.xlsx")
    assert book.sheetnames[:7] == ["Dashboard", "Attributes", "Values", "Roles", "Optimization",
                                   "Values without role", "New criteria"]
    headers = [cell.value for cell in book["Values"][1]]
    assert "_key" not in headers and "New value" in headers
    with open(tmp_path / "value-mapping.csv", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    assert {"Attribute": "department", "Value": "IT", "New value": "DSI"}.items() <= rows[
        [r["Value"] for r in rows].index("IT")].items()
    assert ra.read_value_map(str(tmp_path / "value-mapping.csv"))[("department", "it")] == ["DSI"]


def test_cli(tmp_path, monkeypatch, capsys):
    def first_page(items):
        return lambda **kw: items if not kw.get("offset") else []

    accounts = [{"id": "x", "identityId": "e", "attributes": {"jobCode": "HRBP"}}]
    roles = [*ROLES, role("HR Partner", leaf("jobCode", "HRBP", kind="ACCOUNT", source=HR), "hr")]
    isc = FakeIsc(
        roles=FakeApi(list_roles_v1_without_preload_content=lambda limit, offset: Raw(
            roles if not offset else [])),
        sources=FakeApi(list_sources_v1=first_page([SimpleNamespace(id=HR, name="HR System")])),
        identity_profiles=FakeApi(list_identity_profiles_v1=first_page([])),
        transforms=FakeApi(list_transforms_v1=first_page([])),
        identity_attributes=FakeApi(list_identity_attributes_v1=lambda **kw: [
            SimpleNamespace(name="department", display_name="Department")]),
        search=FakeApi(search_post_v1=lambda search, limit: IDENTITIES),
        accounts=FakeApi(list_accounts_v1=first_page(accounts)))
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "analysis"
    assert cli.main(["roles", "-o", str(out), "--format", "xlsx", "--log-dir", ""]) == 0
    assert isc.accounts.called("list_accounts_v1")[0]["filters"] == f'sourceId eq "{HR}"'
    search = isc.search.called("search_post_v1")[0]["search"]
    assert search.query_result_filter.includes[:2] == ["id", "name"] and not search.include_nested
    err = capsys.readouterr().err
    assert "13 role(s), 0 dimension(s)" in err and "13 role(s) today, 6 if every suggestion is applied" in err
    values = list(load_workbook(out / "role-analysis.xlsx")["Values"].iter_rows(values_only=True))
    assert values[-1][:10] == ("jobCode", None, "Account attribute", "HR System", "is", "HRBP", 1, 1,
                               "HR Partner", 1)
    assert (out / "value-mapping.csv").exists()
    (out / "value-mapping.csv").write_text("Attribute;Value;New value\ndepartment;IT;DSI\n", encoding="utf-8")
    again = tmp_path / "again"
    assert cli.main(["roles", "--no-identities", "-o", str(again), "--format", "csv", "--log-dir", "",
                     "--value-map", str(out / "value-mapping.csv")]) == 0
    assert not isc.search.called("search_post_v1")[1:]
    assert json.loads((again / "new-criteria" / "it.json").read_text(encoding="utf-8"))[0]["value"] == leaf(
        "department", "DSI")


def test_from_files(tmp_path, capsys):
    (tmp_path / "roles.json").write_text(json.dumps(ROLES), encoding="utf-8")
    out = tmp_path / "out"
    assert cli.main(["role-analysis", "--from", str(tmp_path / "roles.json"), "-o", str(out),
                     "--format", "csv", "--log-dir", ""]) == 0
    assert "Identities not read (exported files)" in capsys.readouterr().err
    with open(out / "optimization.csv", encoding="utf-8-sig", newline="") as fh:
        assert {row["Suggestion"] for row in csv.DictReader(fh, delimiter=";")} == {
            ra.NOTHING, ra.DISABLED, ra.SAME_CRITERIA, ra.SAME_ACCESS, ra.SIMILAR}

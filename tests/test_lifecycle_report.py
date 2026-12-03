"""Documentation of the lifecycle states: what uses them, the checks, the workbook, the PDF and the page."""

import json
import re
import types
import zipfile
from xml.etree import ElementTree

from openpyxl import load_workbook

from conftest import FakeApi, FakeIsc, Raw
from isc_reporter import cli, criteria, lifecycle, lifecycle_model
from isc_reporter import lifecycle_report as report

AD, HR = "a" * 32, "h" * 32


def account(attribute, source="HR"):
    return {"type": "accountAttribute", "attributes": {"sourceName": source, "attributeName": attribute}}


def state(name, identity_state="ACTIVE", *actions, enabled=True, priority=10, **extra):
    return {"id": f"id-{name}", "name": name.title(), "technicalName": name, "enabled": enabled,
            "identityState": identity_state, "priority": priority, "accountActions": list(actions),
            "accessProfileIds": [], "accessActionConfiguration": {"removeAllAccessEnabled": False}, **extra}


LIFECYCLE = {"type": "dateCompare", "attributes": {
    "firstDate": account("endDate"), "secondDate": "now", "operator": "LTE",
    "positiveCondition": "inactive", "negativeCondition": "active"}}
PROFILE = {"id": "p1", "name": "Employees", "priority": 10, "authoritativeSource": {"name": "HR"},
           "identityAttributeConfig": {"attributeTransforms": [
               {"identityAttributeName": "cloudLifecycleState", "transformDefinition": LIFECYCLE},
               {"identityAttributeName": "isLeaver", "transformDefinition": {"type": "lookup", "attributes": {
                   "input": {"type": "identityAttribute", "attributes": {"name": "cloudLifecycleState"}},
                   "table": {"inactive": "yes", "default": "no"}}}}]}}
CONTRACTORS = {"id": "p2", "name": "Contractors", "priority": 20, "identityAttributeConfig": {}}
STATES = {"p1": [state("active", priority=1, accountActions=[{"action": "ENABLE", "allSources": True}]),
                 state("inactive", "INACTIVE_SHORT_TERM", priority=2,
                       accountActions=[{"action": "DISABLE", "sourceIds": [AD]}]),
                 state("leave", "INACTIVE_SHORT_TERM", priority=3)],
          "p2": [state("active")]}


def on_change(name, condition):
    return {"name": name, "enabled": True, "trigger": {"type": "EVENT", "attributes": {
        "id": "idn:identity-attributes-changed",
        "filter.$": f"$.changes[?(@.attribute == 'cloudLifecycleState' && {condition})]"}},
        "definition": {"steps": {}}}


WORKFLOWS = [
    on_change("Leaver email", "@.newValue == 'inactive'"),
    on_change("Back from leave", "@.oldValue == 'leave' && @.newValue == 'active'"),
    on_change("Typo", "@.newValue == 'retird'"),
    on_change("Every change", "@.newValue != @.oldValue"),
    {"name": "Suspend", "enabled": False, "trigger": {"type": "EXTERNAL", "attributes": {}}, "definition": {
        "steps": {"Set it": {"actionId": "sp:http", "attributes": {
            "url": "https://x/v2025/identities/{{id}}/set-lifecycle-state",
            "jsonRequestBody": {"lifecycleStateId": "id-leave"}}}}}},
    {"name": "Unrelated", "enabled": True, "trigger": {"type": "EVENT", "attributes": {"id": "idn:x"}},
     "definition": {"steps": {"Mail": {"attributes": {"subject": "Active Directory is down"}}}}},
    {"name": "Search", "enabled": True, "trigger": {"type": "SCHEDULED", "attributes": {
        "query": "attributes.cloudLifecycleState:leave"}}, "definition": {"steps": {}}},
]
KEY = {"type": "IDENTITY", "property": "attribute.cloudLifecycleState"}
ROLES = [{"name": "Staff", "enabled": True, "membership": {"criteria": {"operation": "AND", "children": [
    {"operation": "EQUALS", "stringValue": "active", "key": KEY},
    {"operation": "NOT_EQUALS", "stringValue": "leave", "key": KEY}]}}},
         {"name": "Ghost", "enabled": False, "membership": {"criteria": {
             "operation": "EQUALS", "stringValue": "retired", "key": KEY}}}]
SEGMENTS = [{"name": "Leavers", "visibilityCriteria": {"expression": {
    "operator": "EQUALS", "attribute": "cloudLifecycleState",
    "value": {"type": "STRING", "value": "inactive"}}}}]
TRANSFORMS = {"AD status": {"name": "AD status", "type": "lookup", "attributes": {
    "input": {"type": "identityAttribute", "attributes": {"name": "cloudLifecycleState"}},
    "table": {"active": "512", "default": "514"}}},
              "Email": {"name": "Email", "type": "identityAttribute", "attributes": {"name": "email"}}}
POLICIES = [{"source": "AD", "usageType": "UPDATE", "fields": [
    {"name": "userAccountControl", "transform": {"type": "reference", "attributes": {"id": "AD status"}}},
    {"name": "mail", "transform": {"type": "reference", "attributes": {"id": "Email"}}}]}]
RULES = [{"name": "AD Before", "type": "BeforeProvisioning", "sourceCode": {
    "script": 'if ("leave".equals(identity.getAttribute("cloudLifecycleState"))) { }'}},
         {"name": "Other", "type": "BuildMap", "sourceCode": {"script": "return 'active';"}}]


def data(**changes):
    values = {"profiles": [PROFILE, CONTRACTORS], "transforms": TRANSFORMS,
              "states": lifecycle.Lifecycle(STATES, {AD: "AD", HR: "HR"}),
              "policies": POLICIES,
              "objects": criteria.Objects(ROLES, SEGMENTS, workflows=WORKFLOWS, rules=RULES),
              "origin": "test"}
    return report.LifecycleData(**{**values, **changes})


def test_a_state_is_named_as_a_whole_value():
    names = ["active", "inactive", "leave"]
    assert report._mentioned("""{"value": "active"}""", names) == ["active"]
    assert report._mentioned("@.newValue == 'inactive'", names) == ["inactive"]
    assert report._mentioned("attributes.cloudLifecycleState:leave", names) == ["leave"]
    assert report._mentioned(json.dumps({"code": 'x.equals("leave")'}), names) == ["leave"]   # \"leave\"
    assert report._mentioned('"Active Directory"', names) == []
    assert report._mentioned("send to the active managers", names) == []
    assert report._mentioned("'inactive'", ["active"]) == []


def test_what_uses_the_states():
    result = report.analyse(data())
    rows = {(r["Identity profile"], r["Lifecycle state"], r["Type"], r["Object"]): r for r in result.usages}
    assert rows[("Employees", "inactive", report.TRIGGER, "Leaver email")]["How"] == \
        "runs when an identity enters this state"
    assert rows[("Employees", "leave", report.TRIGGER, "Back from leave")]["How"] == \
        "runs when an identity leaves this state for 'active'"
    assert ("Contractors", "active", report.TRIGGER, "Back from leave") not in rows    # it has no 'leave'
    assert rows[(report.ALL_PROFILES, report.ANY_STATE, report.TRIGGER, "Every change")]["How"].startswith(
        "runs on every change of lifecycle state")
    sets = rows[("Employees", "leave", report.SETS, "Suspend")]
    assert sets["How"].endswith("(by its id)") and sets["Enabled"] == "no"
    assert not [key for key in rows if key[3] == "Unrelated"]                        # "Active Directory"
    assert ("Employees", "leave", report.STEP, "Search") in rows
    assert "gets the role" in rows[("Employees", "active", report.ROLE, "Staff")]["How"]
    assert rows[("Employees", "leave", report.ROLE, "Staff")]["How"] == \
        "the criteria leave this state out: identities in it do not get the role"
    assert ("Employees", "inactive", report.ROLE, "Staff") not in rows               # neither given nor named
    assert ("Contractors", "active", report.ROLE, "Staff") in rows
    assert ("Employees", "inactive", report.SEGMENT, "Leavers") in rows
    assert ("Employees", "inactive", report.MAPPING, "isLeaver") in rows
    assert ("Employees", "active", report.TRANSFORM, "AD status") in rows
    assert not [key for key in rows if key[3] == "Email"]                            # reads another attribute
    policy = rows[(report.ALL_PROFILES, report.ANY_STATE, report.POLICY, "AD / UPDATE")]
    assert policy["Where"] == "field 'userAccountControl'"
    assert ("Employees", "leave", report.RULE, "AD Before") in rows
    assert not [key for key in rows if key[3] == "Other"]                            # not about the state


def test_a_role_on_several_lifecycle_states():
    def on(operation, value):
        return {"operation": operation, "stringValue": value, "key": KEY}

    department = {"type": "IDENTITY", "property": "attribute.department"}
    roles = [{"name": "Desk", "enabled": True, "membership": {"criteria": {"operation": "OR", "children": [
                 on("EQUALS", "active"), on("EQUALS", "leave")]}}},
             {"name": "Not gone", "enabled": True, "membership": {"criteria": on("NOT_EQUALS", "inactive")}},
             {"name": "Finance", "enabled": False, "membership": {"criteria": {"operation": "AND",
                                                                               "children": [
                 {"operation": "EQUALS", "stringValue": "Finance", "key": department},
                 on("STARTS_WITH", "act")]}}}]
    result = report.analyse(data(objects=criteria.Objects(roles, [])))
    rows = {row["Role"]: row for row in report.role_rows(result)}
    assert rows["Desk"]["Gets it in"] == "Employees: Active, Leave\nContractors: Active"
    assert rows["Desk"]["Identity profiles"] == "Employees, Contractors"
    assert rows["Desk"]["Criteria"] == "lifecycle state is 'active' or 'leave'"
    assert rows["Not gone"]["Gets it in"] == "Employees: Active, Leave\nContractors: Active"  # all but one
    assert rows["Not gone"]["Left out"] == "Employees: Inactive"
    finance = rows["Finance"]
    assert finance["Gets it in"] == "" and finance["Enabled"] == "no"
    assert finance["With its other conditions in"] == "Employees: Active\nContractors: Active"
    assert finance["Criteria"] == "department is 'Finance' and lifecycle state starts with 'act'"
    assert list(rows) == ["Desk", "Not gone", "Finance"]                         # disabled last
    usages = {(u["Identity profile"], u["Lifecycle state"], u["Object"]) for u in result.usages}
    assert {("Employees", "active", "Desk"), ("Employees", "leave", "Desk"), ("Contractors", "active",
                                                                              "Desk"),
            ("Employees", "leave", "Not gone"), ("Employees", "inactive", "Not gone")} <= usages
    assert ("Employees", "inactive", "Desk") not in usages
    assert report.roles_of_state(result, "Employees", "leave") == ["Desk (always)", "Not gone (always)"]
    contractors = {row["Role"]: row for row in report.role_rows(result, "Contractors")}
    assert contractors["Desk"]["Gets it in"] == "Active" and contractors["Not gone"]["Left out"] == ""


def test_criteria_in_words():
    ad = {"type": "ENTITLEMENT", "sourceId": "ad", "property": "attribute.memberOf"}
    node = {"operation": "AND", "children": [
        {"operation": "NOT_EQUALS", "stringValue": "x", "key": {"type": "IDENTITY",
                                                                "property": "attribute.jobCode"}},
        {"operation": "OR", "children": [
            {"operation": "CONTAINS", "stringValue": "Admins", "key": ad},
            {"operation": "EQUALS", "stringValue": "1", "key": {**ad, "type": "ACCOUNT",
                                                                "property": "attribute.flag"}}]}]}
    assert criteria.criteria_words(node, {"ad": "AD"}) == (
        "job code is not 'x' and (the entitlement memberOf on AD contains 'Admins' or the account attribute "
        "flag on AD is '1')")


def test_the_map_and_its_checks():
    result = report.analyse(data())
    employees, contractors = result.docs
    assert [(t.number, t.source, t.target, t.driven_by, t.when) for t in employees.transitions] == [
        (1, "active", "inactive", "Time", "HR.endDate is reached")]
    assert employees.transitions[0].workflows == ["Leaver email", "Every change"]
    assert [n.id for n in employees.state_map.order()] == ["active", "inactive", "leave"]
    checks = {(c["Identity profile"], c["Check"]): c for c in result.checks}
    assert checks[("Employees", "Never given by the mapping")]["Where"] == "state leave"
    assert "Suspend" in checks[("Employees", "Never given by the mapping")]["Details"]
    assert checks[("Employees", "Dates compared with today, not refreshed")]["Severity"] == "Info"
    assert ("Employees", "Leaver state that removes nothing") in checks
    assert checks[("Contractors", "Lifecycle state not computed")]["Severity"] == "Warning"
    assert "removes nothing" not in contractors.explanation and not contractors.transitions
    unknown = [c for c in result.checks if c["Check"] == "Unknown lifecycle state"]
    assert {c["Where"] for c in unknown} == {"Workflow trigger Typo", "Role Ghost"}
    assert checks[("Employees", "Workflow on a transition the mapping does not make")]["Where"] == \
        "workflow Back from leave"
    rows = {r["Technical name"]: r for r in report.state_rows(result) if r["Identity profile"] == "Employees"}
    assert rows["inactive"]["Given by the mapping when"] == "rule 1: HR.endDate is reached"
    assert rows["active"]["Leads to"] == "#1 Inactive: HR.endDate is reached"
    assert rows["leave"]["Given by the mapping when"] == "never"


def test_a_value_that_is_not_a_state_and_a_disabled_state():
    states = {"p1": [state("active"), state("inactive", "INACTIVE_SHORT_TERM", enabled=False)]}
    profile = {**PROFILE, "identityAttributeConfig": {"attributeTransforms": [{
        "identityAttributeName": "cloudLifecycleState", "transformDefinition": {
            "type": "lookup", "attributes": {"input": account("status"), "table": {
                "A": "active", "I": "inactive", "P": "prehire"}}}}]}}
    result = report.analyse(data(profiles=[profile], states=lifecycle.Lifecycle(states, {})))
    checks = {c["Check"]: c for c in result.checks}
    assert checks["Value without lifecycle state"]["Details"].startswith("The mapping can give 'prehire'")
    assert checks["Lifecycle state disabled"]["Severity"] == "Warning"
    assert checks["No lifecycle state"]["Where"] == "rule 4"                         # no default
    doc = result.docs[0]
    assert {n.id for n in doc.state_map.nodes if n.kind == "ghost"} == {
        lifecycle_model.NOT_STATE + "prehire", lifecycle_model.NO_VALUE}
    assert {n.kind for n in doc.state_map.nodes if n.id == "inactive"} == {"disabled"}


def test_workbook_pdf_and_page(tmp_path):
    hostile = {**PROFILE, "name": "</script><script>alert(1)</script>"}
    result = report.analyse(data(profiles=[hostile, CONTRACTORS],
                                 states=lifecycle.Lifecycle({"p1": STATES["p1"]}, {AD: "AD"})))
    book_path = report.write_xlsx(str(tmp_path / "l.xlsx"), result)
    book = load_workbook(book_path)
    assert book.sheetnames[:3] == ["Dashboard", "Lifecycle map", "States"]
    expected = {"How it is given", "Transitions", "Used by", "By source", "Mappings", "Checks"}
    assert expected <= set(book.sheetnames)
    cells = [c for row in book["Lifecycle map"].iter_rows(values_only=True) for c in row if c]
    assert "#1  Time: HR.endDate is reached" in cells and "From \\ to" in cells
    report.write_pdf(str(tmp_path / "l.pdf"), result)
    assert (tmp_path / "l.pdf").read_bytes()[:4] == b"%PDF"
    page = (tmp_path / "l.html")
    report.write_html(str(page), result, title="<b>States</b>")
    text = page.read_text(encoding="utf-8")
    assert "<script>alert(1)" not in text and "<title>&lt;b&gt;States&lt;/b&gt;</title>" in text
    assert text.count("<script") == 2 and not re.search(r'(src|href)="https?:|@import|url\(https?:', text)
    embedded = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text,
                                    re.S).group(1))
    first = embedded["profiles"][0]
    assert first["name"] == hostile["name"] and first["transitions"][0]["when"] == "HR.endDate is reached"
    assert {n["id"] for n in first["map"]["nodes"]} == {"active", "inactive", "leave"}
    assert first["map"]["edges"][0]["d"].startswith("M")
    assert len(re.findall(r'id="data"', text)) == 1                     # nothing else has its id


def test_cli_from_a_snapshot_of_the_demo(tmp_path):
    from isc_reporter import demo, snapshot

    folder, out = tmp_path / "snapshot", tmp_path / "lifecycle"
    snapshot.write(demo.sample_snapshot(), str(folder))
    assert cli.main(["lifecycle", "--from", str(folder), "-o", str(out), "--log-dir", ""]) == 0
    assert all((tmp_path / f"lifecycle.{ext}").exists() for ext in ("xlsx", "pdf", "docx", "html"))
    sheet = load_workbook(str(out) + ".xlsx")["Checks"]
    checks = {r[3] for r in sheet.iter_rows(min_row=2, values_only=True)}
    assert {"Lifecycle state disabled", "Lifecycle state copied from the source"} <= checks
    with zipfile.ZipFile(str(out) + ".docx") as package:
        media = [name for name in package.namelist() if name.startswith("word/media/")]
        body = ElementTree.fromstring(package.read("word/document.xml"))
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    headings = {}
    for paragraph in body.iter(f"{w}p"):
        style = paragraph.find(f"{w}pPr/{w}pStyle")
        if style is not None and style.get(f"{w}val").startswith("Heading"):
            text = "".join(t.text for t in paragraph.iter(f"{w}t"))
            headings.setdefault(style.get(f"{w}val"), []).append(text)
    assert headings["Heading1"] == ["About this document", "Employees", "Contractors", "Across the profiles"]
    assert headings["Heading2"].count("Lifecycle map") == 2 and len(media) == 2         # a map per profile
    assert "Heading3" not in headings                                  # the states in one table
    cells = {"".join(t.text or "" for t in cell.iter(f"{w}t")) for cell in body.iter(f"{w}tc")}
    assert any(cell.startswith("Prehire (prehire)") for cell in cells)
    styles = {p.find(f"{w}pPr/{w}pStyle").get(f"{w}val") for p in body.iter(f"{w}p")
              if p.find(f"{w}pPr/{w}pStyle") is not None}
    assert "Code" not in styles                                        # trees and JSON: in the Excel file
    assert all(name.endswith(".emf") for name in media)
    assert cli.main(["lifecycle", "--from", str(folder), "--profile", "Nobody", "-o", str(out),
                     "--log-dir", ""]) == 2


def test_cli_from_the_tenant(tmp_path, monkeypatch):
    class Obj(dict):
        def __getattr__(self, name):
            return self[name]

    def one_page(items):
        return lambda limit, offset, **kwargs: [] if offset else items

    states = {"p1": STATES["p1"]}
    isc = FakeIsc(
        identity_profiles=FakeApi(list_identity_profiles_v1=one_page([PROFILE])),
        transforms=FakeApi(list_transforms_v1=one_page(list(TRANSFORMS.values()))),
        identity_attributes=FakeApi(list_identity_attributes_v1=lambda include_system: [
            types.SimpleNamespace(name="cloudLifecycleState", display_name="Lifecycle State")]),
        lifecycle_states=FakeApi(get_lifecycle_states_v1=lambda identity_profile_id, limit, offset:
                                 [] if offset else states.get(identity_profile_id, [])),
        sources=FakeApi(list_sources_v1=one_page([Obj(id=AD, name="AD")]),
                        list_provisioning_policies_v1=one_page([p for p in POLICIES])),
        roles=FakeApi(list_roles_v1_without_preload_content=lambda limit, offset, **kwargs: Raw(
            [] if offset else ROLES)),
        segments=FakeApi(list_segments_v1=one_page(SEGMENTS)),
        workflows=FakeApi(list_workflows_v1_without_preload_content=lambda **kwargs: Raw(WORKFLOWS)),
        connector_rules=FakeApi(get_connector_rule_list_v1_without_preload_content=(
            lambda limit=None, offset=0, **kwargs: Raw(RULES if not offset else []))))
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "tenant"
    assert cli.main(["lifecycle", "--format", "xlsx", "html", "-o", str(out), "--log-dir", ""]) == 0
    assert not isc.sources.called("get_correlation_config_v1")                     # not needed here
    book = load_workbook(str(out) + ".xlsx")
    used = {(r[2], r[3]) for r in book["Used by"].iter_rows(min_row=2, values_only=True)}
    assert {(report.TRIGGER, "Leaver email"), (report.ROLE, "Staff"), (report.RULE, "AD Before")} <= used
    transitions = [r for r in book["Transitions"].iter_rows(min_row=2, values_only=True)]
    assert [(r[2], r[3], r[4]) for r in transitions] == [("Active", "Inactive", "Time")]
    assert (tmp_path / "tenant.html").exists() and not (tmp_path / "tenant.pdf").exists()


def test_criteria_in_words_group_the_values_of_one_attribute():
    def on(operation, value, attribute="cloudLifecycleState"):
        return {"operation": operation, "stringValue": value,
                "key": {"type": "IDENTITY", "property": f"attribute.{attribute}"}}

    assert criteria.criteria_words({"operation": "AND", "children": [
        on("NOT_EQUALS", "inactive"), on("NOT_EQUALS", "terminated")]}) == \
        "lifecycle state is neither 'inactive' nor 'terminated'"
    assert criteria.criteria_words({"operation": "AND", "children": [
        on("NOT_EQUALS", "a"), on("EQUALS", "Sales", "department"), on("NOT_EQUALS", "b"), on("NOT_EQUALS",
                                                                                              "c")]}) \
        == "lifecycle state is none of 'a', 'b' and 'c' and department is 'Sales'"
    many = {"operation": "AND", "children": [
        {"operation": "OR", "children": [on("EQUALS", f"D{i}", "department") for i in range(400)]},
        on("EQUALS", "active")]}
    assert criteria.criteria_words(many) == (
        "department is one of 400 values ('D0', 'D1', 'D2', 'D3', 'D4', 'D5', 'D6', 'D7' and 392 more) and "
        "lifecycle state is 'active'")
    assert criteria.criteria_words({"operation": "OR", "children": [          # other operations stay apart
        on("EQUALS", "x", "jobCode"), on("CONTAINS", "y",
                                         "jobCode")]}) == "job code is 'x' or job code contains 'y'"


def test_a_role_with_very_long_criteria_in_every_file(tmp_path):
    from isc_reporter import demo

    lifecycle_data = demo.sample_lifecycle_report()
    department = {"type": "IDENTITY", "property": "attribute.department"}
    names = [{"operation": "CONTAINS", "stringValue": f"Department number {i} of the company " * 3,
              "key": department}
             for i in range(400)]
    lifecycle_data.objects.roles.append({"name": "Huge", "enabled": True, "membership": {"criteria": {
        "operation": "AND", "children": [{"operation": "OR", "children": names}, {
            "operation": "EQUALS", "stringValue": "active", "key": KEY}]}}})
    result = report.analyse(lifecycle_data)
    row = next(r for r in report.role_rows(result) if r["Role"] == "Huge")
    assert len(row["Criteria"]) > 20000                        # "contains" is not grouped: too long
    for extension, writer in ((".pdf", report.write_pdf), (".docx", report.write_docx),
                              (".xlsx", report.write_xlsx),
                              (".html", report.write_html)):
        writer(str(tmp_path / f"huge{extension}"),
               result)                  # a row taller than a page once stopped the PDF


def test_a_pdf_cell_is_cut_to_fit_on_a_page():
    from reportlab.lib.styles import ParagraphStyle

    from isc_reporter import dashboard

    style = ParagraphStyle("cell", fontName="Helvetica", fontSize=7, leading=8.5)
    short = dashboard._pdf_cell("a few words\nand a second line", style, 100, 280)
    assert short.wrap(100, 1e9)[1] < 280 and "cut here" not in short.text
    long = dashboard._pdf_cell("word " * 5000, style, 100, 280)
    assert 250 < long.wrap(100, 1e9)[1] <= 280                              # as much as fits, no more
    assert long.text.endswith("[cut here: the Excel file has the whole text]")


def test_the_word_document_says_each_fact_once(tmp_path):
    from isc_reporter import demo

    result = report.analyse(demo.sample_lifecycle_report())
    with zipfile.ZipFile(report.write_docx(str(tmp_path / "l.docx"), result)) as package:
        body = ElementTree.fromstring(package.read("word/document.xml"))
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    text = "".join(t.text or "" for t in body.iter(f"{w}t"))
    # a role: once in each state it applies to (Employees: 3, Contractors: 1), once in each profile's table
    assert text.count("Expense tool") == 6
    # a warning: its name in the review box and in the table of the points to check, its details once
    assert text.count("Leaver state that removes nothing") == 2
    assert text.count("Configured as inactive, but it disables no account") == 1
    assert "Roles and the lifecycle states" not in text and "Transform tree" not in text
    sheets = load_workbook(report.write_xlsx(str(tmp_path / "l.xlsx"), result))
    states = list(sheets["States"].iter_rows(values_only=True))
    roles = {row[2]: row[states[0].index("Roles")] for row in states[1:] if row[0] == "Employees"}
    assert roles["Garden leave"] == "Building access (always)\nExpense tool (always)"
    assert any("cloudLifecycleState" in str(row) for row in sheets["Mappings"].iter_rows(values_only=True))

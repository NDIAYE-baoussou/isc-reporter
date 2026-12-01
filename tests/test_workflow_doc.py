"""Documentation of the workflows: steps in words, maps, what they act on and name, checks, secrets."""

import json
import re
import zipfile
from xml.etree import ElementTree

from openpyxl import load_workbook

from conftest import FakeApi, FakeIsc, Raw
from isc_reporter import cli, demo, diagram
from isc_reporter import workflow_doc as report

SECRETS = ("demo-token-not-a-secret", "demo-key-1", "demo-key-2")


def docs(result):
    return {doc.workflow["id"]: doc for doc in result.docs}


def checks_of(doc):
    return {(check[1], check[2]) for check in doc.checks}


def test_words():
    assert report.humanize("sp:send-email") == "Send email"
    assert report.humanize("idn:identity-attributes-changed") == "Identity attributes changed"
    assert report.humanize("sp:http") == "HTTP"
    assert report.step_key("Get Identity 2") == "getIdentity2"
    keys = {"getIdentity": "Get Identity"}
    assert report.path_text("$.getIdentity.attributes.department", keys) == \
        "attributes.department of step 'Get Identity'"
    assert report.path_text("$.trigger.identity.id", keys) == "identity.id of the trigger"
    assert report.path_text("$.loop.loopInput", keys) == "the current item of the loop"
    assert report.path_text("https://x/{{$.trigger.identityId}}/y", keys) == \
        "https://x/{{identityId of the trigger}}/y"
    assert report.path_text("$.unknown.thing", keys) == "$.unknown.thing"
    assert report.filter_text("$.changes[?(@.attribute == 'department')]") == "only when department changes"
    assert report.filter_text("$.changes[?(@.attribute == 'cloudLifecycleState' && @.oldValue == 'a' && "
                              "@.newValue == 'b')]") == "only when lifecycle state changes from 'a' to 'b'"
    assert report.filter_text("$[?(@.source.name == 'HR' && @.status != 'OK')]") == \
        "only when the source name is 'HR' and the status is not 'OK'"
    assert report.filter_text("$[?(@.a == 'x' || @.b == 'y')]") == "only if a is 'x' or b is 'y'"
    choice = {"comparator": "StringEquals", "variableA.$": "$.getIdentity.attributes.department",
              "valueB": "Sales"}
    assert report.condition_text(choice, keys,
                                 {}) == "attributes.department of step 'Get Identity' is 'Sales'"
    assert report.condition_text({"and": [choice, {"comparator": "IsNull", "variableA.$": "$.trigger.x"}]},
                                 keys, {}) == ("(attributes.department of step 'Get Identity' is 'Sales') "
                                               "and "
                                               "(x of the trigger is empty)")
    assert report.schedule_text({"frequency": "daily", "dailyTimes": ["07:30"], "timeZone": "UTC"}) == \
        "daily at 07:30 (UTC)"


def test_what_a_step_does_is_read_from_whole_words():
    assert report._category("sp:manage-account", "Manage Accounts") == report.CHANGE      # not "count"
    assert report._category("sp:send-email", "Send Email") == report.NOTIFY               # not "end"
    assert report._category("sp:http", "HTTP Request") == report.CALL
    assert report._category("sp:get-identity", "Get Identity") == report.READ
    assert report._category("sp:define-variable", "Define Variable") == report.CONTROL
    assert report._category("sp:interactive-form", "Form") == report.HUMAN
    assert report._category("sp:transform-value", "Transform") == report.CHANGE          # not "form"


def test_steps_in_the_order_of_the_flow():
    result = report.analyse(demo.sample_workflow_doc())
    mover = docs(result)["mover"]
    assert [row["Step"] for row in mover.rows] == ["Get Identity", "Joins Finance?", "Request SAP access",
                                                   "Notify the manager", "End"]
    first = mover.rows[0]
    assert (first["Does"], first["Action"], first["Inputs"]) == ("Reads data", "Get Identity",
                                                                 "id: identity.id of the trigger")
    assert "Gets the attributes of an identity." == first["Description"]          # from the library
    assert mover.rows[1]["Next"] == ("Request SAP access, if attributes.department of step 'Get Identity' is "
                                     "'Finance'\nNotify the manager, otherwise")
    assert "accessProfileIds: SAP - Finance user (access profile)" in mover.rows[2]["Inputs"]
    assert mover.branches == [
        {"#": 1, "From": "Joins Finance?", "To": "Request SAP access",
         "When": "attributes.department of step 'Get Identity' is 'Finance'"},
        {"#": 2, "From": "Joins Finance?", "To": "Notify the manager", "When": "otherwise"}]
    assert mover.effects[0] == {"Step": "Request SAP access", "Does": "Changes the tenant",
                                "What": "Manage Access (GRANT_ACCESS): access profile 'SAP - Finance user'",
                                "On": "Access"}
    assert mover.effects[1]["What"] == ("Send Email 'Your team member changed department' to managerRef.id "
                                        "of "
                                        "step 'Get Identity'")
    assert {r["Data"] for r in mover.reads} >= {"identity attribute 'department' (trigger filter)",
                                                "attributes.department of step 'Get Identity'"}
    weekly = docs(result)["weekly-report"]
    assert [row["Step"] for row in weekly.rows] == [
        "Get active identities", "Each identity", "Each identity › Get Access", "Upload the report",
        "Each identity › Next identity", "End"]
    assert weekly.steps["Each identity"].next[0] == ("Each identity › Get Access", "loop", "for each item")
    assert weekly.steps["Each identity › Get Access"].inputs == ["identityId: loopInput.id of the loop"]
    assert dict(weekly.trigger)["Schedule"] == "weekly on Monday at 08:00 (Europe/Paris)"


def test_what_the_workflows_name():
    found = docs(report.analyse(demo.sample_workflow_doc()))
    leaver = {(r["Type"], r["Object"]): r for r in found["leaver"].depends}
    assert leaver[(report.SOURCE, "Active Directory")]["Exists"] == "yes"
    assert leaver[(report.STATE, "terminated")] == {"Type": report.STATE, "Object": "terminated",
                                                    "Where": "trigger filter", "Exists": "yes"}
    badge = {(r["Type"], r["Object"]): r["Exists"] for r in found["badge-request"].depends}
    assert badge[(report.SOURCE, "badge-legacy")] == "no"
    approval = {(r["Type"], r["Object"]): r["Exists"] for r in found["on-demand-access"].depends}
    assert approval == {(report.FORM, "Access justification"): "yes", (report.ROLE, "HR Partner"): "yes"}
    archive = found["archive-the-mailbox-of-retired-staff"]
    retired = {(r["Type"], r["Object"]): r["Exists"] for r in archive.depends}
    assert retired[(report.STATE, "retired")] == "no"


def test_checks():
    found = docs(report.analyse(demo.sample_workflow_doc()))
    assert not found["mover"].checks
    assert {("workflow", "Fails often"), ("workflow", "Last run failed"),
            ("step 'Open a ServiceNow ticket'", "Call in clear text"),
            ("workflow", "Holds secrets")} <= checks_of(found["leaver"])
    assert ("step 'Upload the report'", "Secret in a URL") in checks_of(found["weekly-report"])
    assert ("step 'Approved?'", "No default branch") in checks_of(found["on-demand-access"])
    assert ("trigger", "Runs on every change") in checks_of(found["warehouse-sync"])
    assert ("trigger", "Runs on every change") not in checks_of(found["mover"])
    assert {("step 'Create the badge'", "Step not found"), ("step 'Clean up'", "Step never reached"),
            ("step 'Create the badge'", "Source not found"), ("workflow", "Disabled")} <= checks_of(
        found["badge-request"])
    assert ("trigger filter", "Lifecycle state not found") in checks_of(
        found["archive-the-mailbox-of-retired-staff"])
    assert found["leaver"].checks[0][0] == report.WARNING                       # warnings first


def test_secrets_are_never_shown(tmp_path):
    data = demo.sample_workflow_doc()
    result = report.analyse(data)
    assert "demo-token-not-a-secret" in json.dumps(data.workflows)             # the data read is not changed
    assert not any(secret in json.dumps(result.data.workflows) for secret in SECRETS)
    assert docs(result)["weekly-report"].steps["Upload the report"].attributes["url"] == \
        "https://reports.example.com/upload?format=csv&apikey=(redacted)"
    assert report._mask_url("https://u:pw@h.example.com/a?token={{$.trigger.t}}&x=1") == \
        "https://u:(redacted)@h.example.com/a?token=%7B%7B%24.trigger.t%7D%7D&x=1"
    assert report._mask_url("https://h.example.com/a?x=1") == "https://h.example.com/a?x=1"
    texts = {}
    report.write_html(str(tmp_path / "w.html"), result)
    texts["html"] = (tmp_path / "w.html").read_text(encoding="utf-8")
    for extension, writer in ((".xlsx", report.write_xlsx), (".docx", report.write_docx)):
        with zipfile.ZipFile(writer(str(tmp_path / f"w{extension}"), result)) as package:
            texts[extension] = "".join(package.read(n).decode("utf-8", "ignore") for n in package.namelist()
                                       if n.endswith(".xml"))
    for name, text in texts.items():
        assert not any(secret in text for secret in SECRETS), name
        assert "(redacted)" in text, name


def test_the_maps():
    result = report.analyse(demo.sample_workflow_doc())
    mover = docs(result)["mover"].flow_map
    rows = {box.id: box.y for box in mover.nodes}
    assert rows["trigger"] < rows["Get Identity"] < rows["Joins Finance?"] < rows["Request SAP access"] \
        < rows["Notify the manager"] < rows["End"]                                 # from top to bottom
    assert mover.height > mover.width
    numbered = {(e.source, e.target): e.number for e in mover.edges if e.number}
    assert numbered == {("Joins Finance?", "Request SAP access"): 1, ("Joins Finance?",
                                                                      "Notify the manager"): 2}
    badge = {box.id: box for box in docs(result)["badge-request"].flow_map.nodes}
    assert badge["Notify security"].kind == report.MISSING and badge["Notify security"].dashed
    assert badge["Clean up"].dashed and badge["Clean up"].lines[0] == "never reached"
    landscape = {box.id: box for box in result.landscape.nodes}
    assert landscape["e:idn:identity-attributes-changed"].layer == 0
    assert landscape["w:mover"].layer == 1 and landscape["t:Access"].layer == 2
    assert landscape["w:badge-request"].dashed                                     # disabled
    flows = {(f["Workflow"], f["Acts on"]) for f in result.flows}
    assert {("Leaver: disable accounts and open a ticket", "Accounts: Active Directory"),
            ("Leaver: disable accounts and open a ticket", "servicenow.example.com"),
            ("Mover: department change", "Emails")} <= flows


def test_a_vertical_diagram_has_its_layers_in_rows():
    boxes = [diagram.Box("a", "A", layer=0), diagram.Box("b", "B", layer=1), diagram.Box("c", "C", layer=1)]

    class Link:
        def __init__(self, source, target):
            self.source, self.target, self.style, self.number, self.when = source, target, "s", 1, ""

    drawn = diagram.arrange(boxes, [Link("a", "b"), Link("a", "c")], vertical=True, gaps=(50.0, 30.0))
    by_id = {box.id: box for box in drawn.nodes}
    assert all((box.w, box.h) == (214.0, 74.0) for box in drawn.nodes)            # boxes keep their shape
    assert by_id["a"].y + 74 + 50 == by_id["b"].y == by_id["c"].y               # b and c side by side below
    assert abs(by_id["c"].x - by_id["b"].x) == 214 + 30
    assert (drawn.width, drawn.height) == (2 * 214 + 30 + 2 * diagram.MARGIN,
                                           2 * 74 + 50 + 2 * diagram.MARGIN)
    for edge in drawn.edges:                        # from the bottom of a to the top of b or c
        assert edge.points[0][1] == by_id["a"].y + by_id["a"].h and edge.points[-1][1] == by_id["b"].y


def test_the_four_outputs(tmp_path):
    data = demo.sample_workflow_doc()
    hostile = next(w for w in data.workflows if w["id"] == "warehouse-sync")
    hostile["name"] = "</script><script>alert(1)</script>"
    result = report.analyse(data)
    book = load_workbook(report.write_xlsx(str(tmp_path / "w.xlsx"), result))
    assert {"Dashboard", "Workflows", "Steps", "Branches", "Reads", "Acts on", "Depends on", "Runs", "Flows",
            "Checks", "Settings"} <= set(book.sheetnames)
    report.write_pdf(str(tmp_path / "w.pdf"), result)
    assert (tmp_path / "w.pdf").read_bytes()[:4] == b"%PDF"
    with zipfile.ZipFile(report.write_docx(str(tmp_path / "w.docx"), result)) as package:
        media = [name for name in package.namelist() if name.startswith("word/media/")]
        body = ElementTree.fromstring(package.read("word/document.xml"))
    assert len(media) == 1 + len(result.docs)                       # the landscape and a flow per workflow
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    texts = {"".join(t.text or "" for t in p.iter(f"{w}t")) for p in body.iter(f"{w}p")}
    assert {"Workflow landscape", "Mover: department change", "What starts it", "Steps",
            "What it names"} <= texts
    page = tmp_path / "w.html"
    report.write_html(str(page), result, title="<b>Workflows</b>")
    text = page.read_text(encoding="utf-8")
    assert "<script>alert(1)" not in text and "<title>&lt;b&gt;Workflows&lt;/b&gt;</title>" in text
    assert text.count("<script") == 2 and not re.search(r'(src|href)="https?:|@import|url\(https?:', text)
    embedded = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text,
                                    re.S).group(1))
    assert len(embedded["workflows"]) == len(result.docs)
    weekly = next(w for w in embedded["workflows"] if w["id"] == "weekly-report")
    assert weekly["steps"]["Each identity › Get Access"]["inputs"] == ["identityId: loopInput.id of the loop"]
    assert '"apikey=(redacted)' not in weekly["definition"] and "(redacted)" in weekly["definition"]


def test_a_very_long_word_in_a_pdf_table(tmp_path):
    from isc_reporter import dashboard

    rows = [{"#": 1, "Workflow": "a" * 300, "Acts on": "Emails", "What": "x"}]
    widths = dashboard._pdf_widths(["#", "Workflow", "Acts on", "What"], rows, 770.0, {"What"}, set())
    assert min(widths) >= 20 and abs(sum(widths) - 770) < 0.01
    data = demo.sample_workflow_doc()
    data.workflows[0]["name"] = "a" * 300
    report.write_pdf(str(tmp_path / "w.pdf"), report.analyse(data))           # used to fail in reportlab


def test_odd_definitions_do_not_stop_the_report():
    odd = [{"id": "a", "name": "A", "definition": "not an object", "trigger": None},
           {"id": "b", "name": "B", "trigger": {"type": "EVENT", "attributes": ["x"]},
            "definition": {"start": 3, "steps": {"3": {"type": "choice", "choiceList": "x", "nextStep": 3},
                                                 "x": "not a step"}}},
           {"id": "c", "name": "C", "definition": {"start": "S", "steps": {     # a cycle
               "S": {"actionId": "sp:http", "type": "action", "attributes": {"url": 5}, "nextStep": "T"},
               "T": {"actionId": "sp:loop", "type": "action", "nextStep": "S",
                     "attributes": {"start": "U", "steps": {"U": {"type": "success"}}}}}}},
           {"id": "d", "name": "D", "enabled": True, "executionCount": "many", "definition": {"steps": []}}]
    result = report.analyse(report.WorkflowDocData(odd, ["a", "b", "c", "d"]))
    found = docs(result)
    assert checks_of(found["a"]) >= {("definition", "No first step")}
    assert ("step '3'", "No default branch") in checks_of(found["b"])
    assert {box.id for box in found["c"].flow_map.nodes} == {"trigger", "S", "T", "T › U"}
    report.page_data(result)
    report.build_dashboard(result)


def test_cli_from_a_snapshot_of_the_demo(tmp_path):
    from isc_reporter import snapshot

    folder = tmp_path / "snapshot"
    snapshot.write(demo.sample_snapshot(), str(folder))
    out = tmp_path / "workflows"
    assert cli.main(["workflow-doc", "--from", str(folder), "-o", str(out), "--log-dir", ""]) == 0
    assert all((tmp_path / f"workflows.{ext}").exists() for ext in ("xlsx", "pdf", "docx", "html"))
    rows = list(load_workbook(str(out) + ".xlsx")["Workflows"].iter_rows(min_row=2, values_only=True))
    assert {r[0] for r in rows} == {"Alert when the HR aggregation fails", "Welcome new joiners"}
    assert cli.main(["workflows", "--from", str(folder), "--workflow", "Welcome*", "--format", "xlsx", "-o",
                     str(tmp_path / "one"), "--log-dir", ""]) == 0
    rows = list(load_workbook(str(tmp_path / "one.xlsx"))["Workflows"].iter_rows(min_row=2, values_only=True))
    assert [r[0] for r in rows] == ["Welcome new joiners"]
    assert cli.main(["workflow-doc", "--from", str(folder), "--workflow", "Nothing", "-o", str(out),
                     "--log-dir", ""]) == 2
    assert cli.main(["workflow-doc", "--from", str(tmp_path / "nowhere"), "-o", str(out), "--log-dir",
                     ""]) == 2


def test_cli_from_the_tenant(tmp_path, monkeypatch):
    data = demo.sample_workflow_doc()
    workflows = [w for w in data.workflows if w["id"] in ("mover", "leaver")]
    library = [{"id": k, "name": v[0], "description": v[1]} for k, v in data.library.items()]
    sources = [{"id": "Active Directory", "name": "Active Directory", "connectorName": "Active Directory"}]

    def pages(items):
        return lambda limit=None, offset=0, **kw: Raw([] if offset else items)

    isc = FakeIsc(
        workflows=FakeApi(
            list_workflows_v1_without_preload_content=lambda **kw: Raw(workflows),
            list_workflow_library_actions_v1_without_preload_content=pages(library),
            list_workflow_library_triggers_v1_without_preload_content=pages([]),
            list_workflow_library_operators_v1_without_preload_content=lambda **kw: Raw([]),
            get_workflow_executions_v1_without_preload_content=lambda id, limit: Raw(
                data.executions.get(id, []))),
        sources=FakeApi(list_sources_v1_without_preload_content=pages(sources),
                        list_sources_v1=lambda **kw: []),
        roles=FakeApi(list_roles_v1_without_preload_content=pages([])),
        access_profiles=FakeApi(list_access_profiles_v1_without_preload_content=pages(
            [{"id": "sap-finance", "name": "SAP - Finance user"}])),
        governance_groups=FakeApi(list_workgroups_v1_without_preload_content=pages([])),
        connector_rules=FakeApi(get_connector_rule_list_v1_without_preload_content=pages([])),
        identity_attributes=FakeApi(list_identity_attributes_v1_without_preload_content=lambda **kw: Raw(
            [{"name": "department"}, {"name": "cloudLifecycleState"}])),
        identity_profiles=FakeApi(list_identity_profiles_v1_without_preload_content=pages([])),
        custom_forms=FakeApi(search_form_definitions_by_tenant_v1_without_preload_content=lambda **kw: Raw(
            {"results": [], "count": 0})))
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "tenant"
    assert cli.main(["workflow-doc", "--format", "xlsx", "docx", "-o", str(out), "--log-dir", ""]) == 0
    asked = isc.workflows.called("get_workflow_executions_v1_without_preload_content")
    assert sorted(c["id"] for c in asked) == ["leaver", "mover"]
    book = load_workbook(str(out) + ".xlsx")
    runs = list(book["Runs"].iter_rows(min_row=2, values_only=True))
    assert ("Leaver: disable accounts and open a ticket", "2026-10-14 09:00", "2026-10-14 09:00",
            "Failed") in runs
    steps = {r[2]: r for r in book["Steps"].iter_rows(min_row=2, values_only=True)}     # Workflow, #, Step...
    assert steps["Request SAP access"][4] == "Manage Access"                   # named by the tenant's library
    names = {(r[1], r[2]): r[4] for r in book["Depends on"].iter_rows(min_row=2, values_only=True)}
    assert names[(report.SOURCE, "Active Directory")] == "yes"
    assert names[(report.STATE, "terminated")] == "no"                         # no profile, so no such state
    assert (tmp_path / "tenant.docx").exists() and not (tmp_path / "tenant.pdf").exists()

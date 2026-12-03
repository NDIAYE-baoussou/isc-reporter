"""Documentation of the sources: data in and out, schema, correlation, lifecycle, access, what depends on
each source, the maps, and the four outputs."""

import json
import math
import re
import types
import zipfile
from xml.etree import ElementTree

from openpyxl import load_workbook

from conftest import FakeApi, FakeIsc, Raw
from isc_reporter import cli, criteria, diagram, lifecycle
from isc_reporter import source_doc as report

AD, HR, SAP, CRM = "ad-id", "hr-id", "sap-id", "crm-id"


def account(attribute, source="HR"):
    return {"type": "accountAttribute", "attributes": {"sourceName": source, "attributeName": attribute}}


def read(name):
    return {"type": "identityAttribute", "attributes": {"name": name}}


def schema(account_id, *attributes, entitlements=()):
    items = [{"name": a, "type": "STRING"} for a in (account_id, *attributes)]
    items += [{"name": e, "type": "STRING", "isMulti": True, "isEntitlement": True} for e in entitlements]
    return [{"name": "account", "identityAttribute": account_id, "displayAttribute": account_id,
             "attributes": items}, {"name": "group", "attributes": []}]


def source(source_id, name, *features, authoritative=False, **extra):
    return {"id": source_id, "name": name, "connectorName": "Delimited File" if authoritative else name,
            "connector": "delimited-file", "features": list(features), "authoritative": authoritative,
            **extra}


SOURCES = [
    source(HR, "HR", authoritative=True, schemas=schema("employeeId", "firstName", "lastName", "dept"),
           correlationConfig={"attributeAssignments": [{"property": "uid", "value": "employeeId"}]},
           provisioningPolicies=[]),
    source(AD, "Active Directory", "PROVISIONING", "ENABLE",
           schemas=schema("sAMAccountName", "mail", "department", "telephoneNumber",
                          entitlements=["memberOf"]),
           correlationConfig={"attributeAssignments": [{"property": "uid", "value": "employeeID"}]},
           managerCorrelationMapping={"accountAttributeName": "manager", "identityAttributeName": "uid"},
           beforeProvisioningRule={"type": "RULE", "id": "r1", "name": "AD Before Provisioning"},
           provisioningPolicies=[
               {"usageType": "CREATE", "fields": [
                   {"name": "sAMAccountName", "transform": {"type": "rule", "attributes": {
                       "name": "Unique name", "template": "{firstname}.{lastname}"}}},
                   {"name": "mail", "transform": read("email")},
                   {"name": "department", "transform": read("department")},
                   {"name": "password", "type": "secret"}]},
               {"usageType": "UPDATE", "fields": [{"name": "title", "transform": read("title")}]}]),
    source(SAP, "SAP", "PROVISIONING", schemas=schema("USERNAME", "EMAIL", "ALTMAIL"), provisioningPolicies=[
        {"usageType": "CREATE", "fields": [{"name": "EMAIL", "transform": read("email")},
                                           {"name": "ALTMAIL",
                                            "transform": account("mail", "Active Directory")}]}]),
    source(CRM, "CRM", schemas=schema("login"), provisioningPolicies=[]),
]
PROFILE = {"id": "p1", "name": "Employees", "authoritativeSource": {"type": "SOURCE", "id": HR, "name": "HR"},
           "identityCount": 120, "identityAttributeConfig": {"attributeTransforms": [
               {"identityAttributeName": name, "transformDefinition": definition} for name, definition in (
                   ("uid", account("employeeId")), ("firstname", account("firstName")),
                   ("lastname", account("lastName")), ("department", account("dept")),
                   ("email", {"type": "firstValid", "attributes": {"values": [
                       account("mail", "Active Directory"), "none"]}}))]}}
STATES = {"p1": [
    {"name": "Active", "technicalName": "active", "enabled": True, "identityState": "ACTIVE",
     "accountActions": [{"action": "ENABLE", "allSources": True}], "accessProfileIds": ["ap1"]},
    {"name": "Leaver", "technicalName": "leaver", "enabled": True, "identityState": "INACTIVE_LONG_TERM",
     "accountActions": [{"action": "DISABLE", "sourceIds": [AD]}]}]}
TRANSFORMS = {"AD mail": {"name": "AD mail", "type": "lower", "attributes": {
    "input": account("mail", "Active Directory")}}}
OBJECTS = criteria.Objects(
    roles=[{"name": "IT staff", "enabled": True, "accessProfiles": [{"id": "ap1", "name": "AD - Staff"}],
            "membership": {"criteria": {"operation": "EQUALS", "stringValue": "IT", "key": {
                "type": "ACCOUNT", "property": "attribute.department", "sourceId": AD}}}}],
    segments=[],
    access_profiles=[{"id": "ap1", "name": "AD - Staff", "enabled": True, "requestable": True,
                      "source": {"id": AD, "name": "Active Directory"},
                      "entitlements": [{"id": "e1", "name": "Domain Users"}]}],
    sod_policies=[{"name": "No admin", "state": "ENFORCED", "conflictingAccessCriteria": {
        "leftCriteria": {"criteriaList": [{"id": "e1", "name": "Domain Users"}]}, "rightCriteria": {}}}],
    workflows=[{"name": "AD aggregation alert", "enabled": True, "trigger": {"type": "EVENT", "attributes": {
        "filter.$": "$[?(@.source.name == 'Active Directory')]"}}, "definition": {"steps": {}}}],
    rules=[{"name": "AD Before Provisioning", "type": "BeforeProvisioning", "sourceCode": {"script": "x"}},
           {"name": "Moves", "type": "Generic", "sourceCode": {"script": 'getLink("Active Directory")'}}],
    password_policies=[{"name": "Default", "sourceIds": [AD]}])


def data(**changes):
    values = {"sources": json.loads(json.dumps(SOURCES)), "chosen": [HR, AD, SAP, CRM], "profiles": [PROFILE],
              "transforms": TRANSFORMS, "states": lifecycle.Lifecycle(STATES, {}), "objects": OBJECTS,
              "origin": "test"}
    return report.SourceDocData(**{**values, **changes})


def docs(result):
    return {doc.name: doc for doc in result.docs}


def test_what_each_source_is_and_what_goes_in_and_out():
    result = report.analyse(data())
    found = docs(result)
    assert {name: doc.role for name, doc in found.items()} == {
        "HR": "authoritative", "Active Directory": "provisioned", "SAP": "provisioned", "CRM": "other"}
    ad = found["Active Directory"]
    assert [(r["Identity profile"], r["Identity attribute"],
             r["Account attributes"]) for r in ad.inbound] == [
        ("Employees", "email", "mail")]
    outbound = {r["Account attribute"]: r for r in ad.outbound}
    assert outbound["sAMAccountName"]["Identity attributes"] == "firstname, lastname"         # the template
    assert outbound["mail"]["Coming from"] == "email: Employees: Active Directory"
    assert outbound["password"]["Value"].startswith("A password")
    assert outbound["title"]["Policy"] == "UPDATE"
    schema = {r["Account attribute"]: r for r in ad.schema}
    assert schema["sAMAccountName"]["Flags"] == "account id, account name"
    assert schema["mail"]["Read by"] == "Employees: email" and schema["mail"]["Written by"] == "CREATE"
    assert schema["employeeID"]["Flags"] == "not in the schema"
    assert schema["password"]["Flags"] == "handled by the connector"
    assert schema["memberOf"]["Flags"] == "multi-valued, entitlement"
    assert [(r["Correlation"], r["Identity attribute"], r["Account attribute"]) for r in ad.correlation] == [
        ("Account", "uid", "employeeID"), ("Manager", "uid", "manager")]
    assert [(r["Lifecycle state"], r["Accounts"], r["Access profiles granted"]) for r in ad.lifecycle] == [
        ("Active (active)", "Enable", "AD - Staff"), ("Leaver (leaver)", "Disable", "")]
    assert not found["HR"].lifecycle                    # "all sources" does not touch the authoritative one
    assert ad.access[0]["Granted by"] == "role IT staff\nlifecycle state Employees / Active"
    hr = found["HR"]
    assert {r["Identity attribute"] for r in hr.inbound} == {"uid", "firstname", "lastname", "department"}
    assert hr.inbound[0]["Authoritative"] == "yes"


def test_what_depends_on_a_source():
    used = {(r["Type"], r["Object"]): r for r in docs(report.analyse(data()))["Active Directory"].used_by}
    assert used[(report.PROFILE, "Employees")]["How"] == "computes 1 identity attribute(s) from it"
    assert used[(report.TRANSFORM, "AD mail")]["Where"] == "mail"
    assert used[(report.POLICY, "SAP / CREATE")]["How"] == "the field 'ALTMAIL' reads mail"
    assert used[(report.ROLE, "IT staff")]["How"] in ("membership criteria read its accounts or entitlements",
                                                       "grants its access profiles")
    assert {(t, o) for t, o in used if o == "IT staff"} == {(report.ROLE, "IT staff")}
    assert (report.ACCESS_PROFILE, "AD - Staff") in used and (report.SOD, "No admin") in used
    assert (report.LIFECYCLE, "Employees / Leaver (leaver)") in used
    assert used[(report.WORKFLOW, "AD aggregation alert")]["Where"] == "trigger"
    assert used[(report.RULE, "AD Before Provisioning")]["How"] == "runs for the source"
    assert used[(report.RULE, "Moves")]["How"] == "its code names the source"
    assert (report.PASSWORD, "Default") in used


def test_checks():
    result = report.analyse(data())
    checks = {(c["Source"], c["Check"]): c for c in result.checks}
    missing = {c["Where"] for c in result.checks if c["Check"] == "Not in the schema"}
    assert missing == {"account attribute employeeID", "account attribute manager",       # correlations
                       "account attribute title"}                                          # UPDATE policy
    assert checks[("Active Directory", "Identity attribute not computed")]["Details"].startswith(
        "Writes the identity attribute 'title'")
    assert checks[("Active Directory", "Writes back what it feeds")]["Where"] == "CREATE policy, mail"
    assert ("Active Directory", "No account correlation") not in checks
    assert ("Active Directory", "Account attributes neither read nor written") in checks
    assert "telephoneNumber" in checks[("Active Directory",
                                        "Account attributes neither read nor written")]["Details"]
    assert ("HR", "Not in the schema") not in checks
    unmapped = report.analyse(data(sources=[{**s, "correlationConfig": {"attributeAssignments": [
        {"property": "badge",
         "value": "login"}]}} if s["id"] == CRM else s for s in json.loads(json.dumps(SOURCES))]))
    found = {(c["Source"], c["Check"]) for c in unmapped.checks}
    assert ("CRM", "Identity attribute not computed") in found


def test_the_maps():
    result = report.analyse(data())
    flows = {(f["From"], f["To"]): f for f in result.flows}
    assert flows[("HR", "Employees")]["Flow"] == "Creates identities"
    assert flows[("Active Directory", "Employees")]["What"] == "feeds 1: email"
    # sAMAccountName, mail, department: title is computed by no profile
    assert flows[("Employees",
                  "Active Directory")]["What"].startswith("writes 3 account attribute(s) (CREATE)")
    assert "lifecycle: Enable (active), Disable (leaver)" in flows[("Employees", "Active Directory")]["What"]
    assert ("Employees",
            "HR") not in flows                     # "enable all sources": not the authoritative one
    layers = {box.label: box.layer for box in result.landscape.nodes}
    assert layers["HR"] == 0 and layers["Employees"] == 1 and layers["Active Directory"] == 2
    from isc_reporter import demo
    demo_map = report.analyse(demo.sample_source_doc()).landscape      # 13 flows: numbers would overlap
    numbers = [e.label for e in demo_map.edges if e.number]
    assert min(math.dist(a, b) for i, a in enumerate(numbers) for b in numbers[i + 1:]) >= 20
    ad = docs(result)["Active Directory"]
    boxes = {box.id: box for box in ad.flow_map.nodes}
    assert {"s:hr-id", "in:firstname", "in:email", "s:ad-id", "out:email", "out:uid",
            "d:sap-id"} <= set(boxes)
    assert boxes["s:ad-id"].layer == 2 and boxes["d:sap-id"].layer == 4
    styles = {(e.source, e.target): e.style for e in ad.flow_map.edges}
    assert styles[("s:ad-id", "out:uid")] == "correlation" and styles[("out:email", "d:sap-id")] == "out"
    profiles, matrix = report.matrix_rows(result)
    cells = {row[0][0]: dict(zip(profiles, row[1:], strict=True)) for row in matrix}
    assert cells["Active Directory"]["Employees"][1] == "both"
    assert cells["HR"]["Employees"][1] == "in"


def test_the_four_outputs(tmp_path):
    hostile = [{**s, "name": "</script><script>alert(1)</script>"} if s["id"] == CRM else s
               for s in json.loads(json.dumps(SOURCES))]
    result = report.analyse(data(sources=hostile))
    book = load_workbook(report.write_xlsx(str(tmp_path / "s.xlsx"), result))
    assert book.sheetnames[:3] == ["Dashboard", "Source map", "Sources"]
    assert {"Schema", "Data in", "Data out", "Correlation", "Lifecycle", "Access", "Used by", "Flows",
            "Checks"} <= set(book.sheetnames)
    cells = [c for row in book["Source map"].iter_rows(values_only=True) for c in row if c]
    assert any(str(c).startswith("#") and "feeds 1: email" in str(c) for c in cells)
    report.write_pdf(str(tmp_path / "s.pdf"), result)
    assert (tmp_path / "s.pdf").read_bytes()[:4] == b"%PDF"
    with zipfile.ZipFile(report.write_docx(str(tmp_path / "s.docx"), result)) as package:
        media = [name for name in package.namelist() if name.startswith("word/media/")]
        body = ElementTree.fromstring(package.read("word/document.xml"))
    assert len(media) == 5                                        # the landscape and a data flow per source
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    texts = {"".join(t.text or "" for t in p.iter(f"{w}t")) for p in body.iter(f"{w}p")}
    assert {"Source landscape", "Active Directory", "What ISC writes to it", "What depends on it"} <= texts
    page = (tmp_path / "s.html")
    report.write_html(str(page), result, title="<b>Sources</b>")
    text = page.read_text(encoding="utf-8")
    assert "<script>alert(1)" not in text and "<title>&lt;b&gt;Sources&lt;/b&gt;</title>" in text
    assert text.count("<script") == 2 and not re.search(r'(src|href)="https?:|@import|url\(https?:', text)
    assert len(re.findall(r'id="data"', text)) == 1
    embedded = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text,
                                    re.S).group(1))
    assert {s["name"] for s in embedded["sources"]} >= {"Active Directory", hostile[3]["name"]}
    assert embedded["landscape"]["edges"][0]["d"].startswith("M")


def test_a_diagram_without_boxes():
    empty = diagram.arrange([], [])
    assert (empty.width, empty.height, empty.edges) == (0.0, 0.0, [])
    assert diagram.picture_size(empty) == (300.0, 0.0)


def test_cli_from_a_snapshot_of_the_demo(tmp_path):
    from isc_reporter import demo, snapshot

    folder, out = tmp_path / "snapshot", tmp_path / "sources"
    snapshot.write(demo.sample_snapshot(), str(folder))
    assert cli.main(["source-doc", "--from", str(folder), "-o", str(out), "--log-dir", ""]) == 0
    assert all((tmp_path / f"sources.{ext}").exists() for ext in ("xlsx", "pdf", "docx", "html"))
    book = load_workbook(str(out) + ".xlsx")
    assert {r[0] for r in book["Sources"].iter_rows(min_row=2, values_only=True)} == {"Active Directory",
                                                                                     "HR System"}
    used = {(r[0], r[1], r[2]) for r in book["Used by"].iter_rows(min_row=2, values_only=True)}
    assert ("HR System", report.PROFILE, "Employees") in used
    assert ("HR System", report.WORKFLOW, "Alert when the HR aggregation fails") in used
    assert cli.main(["source-doc", "--from", str(folder), "--source", "Active*", "--format", "xlsx",
                     "-o", str(tmp_path / "ad"), "--log-dir", ""]) == 0
    rows = list(load_workbook(str(tmp_path / "ad.xlsx"))["Sources"].iter_rows(min_row=2, values_only=True))
    assert [r[0] for r in rows] == ["Active Directory"]
    assert cli.main(["source-doc", "--from", str(folder), "--source", "Nothing", "-o", str(out),
                     "--log-dir", ""]) == 2
    assert cli.main(["source-doc", "--from", str(tmp_path / "nowhere"), "-o", str(out), "--log-dir", ""]) == 2
    # Only the sources: what no profile computes is not known, so it is not reported.
    assert cli.main(["source-doc", "--from", str(folder / "sources"), "--format", "xlsx",
                     "-o", str(tmp_path / "alone"), "--log-dir", ""]) == 0
    book = load_workbook(str(tmp_path / "alone.xlsx"))
    checks = list(book["Checks"].iter_rows(min_row=2, values_only=True))
    assert not {"Identity attribute not computed", "Authoritative source without identity profile",
                "Account attributes neither read nor written"} & {c[3] for c in checks}
    assert "Identity profiles not in the exported files: not analysed." in {c[4] for c in checks}


def test_cli_from_the_tenant(tmp_path, monkeypatch):
    class Obj(dict):
        def __getattr__(self, name):
            return self[name]

    def one_page(items):
        return lambda limit, offset, **kwargs: [] if offset else items

    listed = [{k: v for k, v in s.items() if k not in ("schemas", "provisioningPolicies",
                                                       "correlationConfig")}
              for s in SOURCES]
    for item in listed:
        item["accountCorrelationConfig"] = {"id": "c"}
    by_id = {s["id"]: s for s in SOURCES}

    def accounts(filters, **kwargs):
        return Raw([], headers={"X-Total-Count": "3" if "uncorrelated" in filters else "40"})

    sources = FakeApi(
        list_sources_v1_without_preload_content=Raw(listed),
        list_sources_v1=one_page([Obj(id=s["id"], name=s["name"]) for s in SOURCES]),
        list_provisioning_policies_v1_without_preload_content=lambda source_id, **kw: Raw(
            by_id[source_id]["provisioningPolicies"]),
        get_source_schedules_v1_without_preload_content=Raw([]),
        get_correlation_config_v1_without_preload_content=lambda id,
        **kw: Raw(by_id[id]["correlationConfig"]),
        get_source_attr_sync_config_v1_without_preload_content=Raw({"attributes": [
            {"name": "department", "displayName": "Department", "enabled": True, "target": "department"}]}),
        get_source_schemas_v1_without_preload_content=lambda source_id,
        **kw: Raw(by_id[source_id]["schemas"]))
    isc = FakeIsc(
        sources=sources, accounts=FakeApi(list_accounts_v1_without_preload_content=accounts),
        task_management=FakeApi(get_task_status_list_v1_without_preload_content=Raw([])),
        managed_clusters=FakeApi(get_managed_clusters_v1_without_preload_content=Raw([])),
        service_desk_integrations=FakeApi(get_service_desk_integrations_v1_without_preload_content=Raw([])),
        identity_profiles=FakeApi(list_identity_profiles_v1=one_page([PROFILE])),
        transforms=FakeApi(list_transforms_v1=one_page(list(TRANSFORMS.values()))),
        identity_attributes=FakeApi(list_identity_attributes_v1=lambda include_system: [
            types.SimpleNamespace(name="uid", display_name="Username")]),
        lifecycle_states=FakeApi(get_lifecycle_states_v1=lambda identity_profile_id, limit, offset:
                                 [] if offset else STATES.get(identity_profile_id, [])),
        roles=FakeApi(list_roles_v1_without_preload_content=lambda limit, offset, **kwargs: Raw(
            [] if offset else OBJECTS.roles)),
        segments=FakeApi(list_segments_v1=one_page([])),
        search=FakeApi(search_post_v1=lambda search, limit: [{"id": "ap1", "name": "AD - Staff"}]),
        access_profiles=FakeApi(list_access_profiles_v1_without_preload_content=lambda limit=None, offset=0,
                                **kw:
                                Raw(OBJECTS.access_profiles if not offset else [])),
        sod_policies=FakeApi(list_sod_policies_v1_without_preload_content=lambda limit=None, offset=0, **kw:
                             Raw([] if offset else OBJECTS.sod_policies)),
        workflows=FakeApi(list_workflows_v1_without_preload_content=lambda **kw: Raw(OBJECTS.workflows)),
        connector_rules=FakeApi(get_connector_rule_list_v1_without_preload_content=lambda limit=None,
                                offset=0,
                                **kw: Raw([] if offset else OBJECTS.rules)),
        password_policies=FakeApi(list_password_policies_v1_without_preload_content=lambda limit=None,
                                  offset=0,
                                  **kw: Raw([] if offset else OBJECTS.password_policies)))
    monkeypatch.setattr("isc_reporter.client.connect", lambda *args, **kwargs: isc)
    out = tmp_path / "tenant"
    assert cli.main(["source-doc", "--source", "Active Directory", "--format", "xlsx", "docx", "-o", str(out),
                     "--log-dir", ""]) == 0
    assert isc.sources.called("get_source_schemas_v1_without_preload_content") == [{"source_id": AD}]
    book = load_workbook(str(out) + ".xlsx")
    row = dict(zip([c.value for c in book["Sources"][1]],
                   [c.value for c in book["Sources"][2]], strict=True))
    assert (row["Source"], row["Accounts"], row["Uncorrelated"]) == ("Active Directory", 40, 3)
    sync = list(book["Attribute sync"].iter_rows(min_row=2, values_only=True))
    assert sync == [("Active Directory", "department", "Department", "department", "yes")]
    used = {(r[1], r[2]) for r in book["Used by"].iter_rows(min_row=2, values_only=True)}
    assert {(report.POLICY, "SAP / CREATE"), (report.WORKFLOW, "AD aggregation alert"),
            (report.PASSWORD, "Default")} <= used
    assert (tmp_path / "tenant.docx").exists() and not (tmp_path / "tenant.pdf").exists()


def test_the_word_document_keeps_what_an_engineer_needs(tmp_path):
    from isc_reporter import demo

    result = report.analyse(demo.sample_source_doc())
    with zipfile.ZipFile(report.write_docx(str(tmp_path / "s.docx"), result)) as package:
        body = ElementTree.fromstring(package.read("word/document.xml")).find(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}body")
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    texts = ["".join(t.text or "" for t in p.iter(f"{w}t")) for p in body.iter(f"{w}p")]
    sap = report.essential_card(next(d for d in result.docs if d.name == "SAP"))
    assert [label for label, _ in sap] == ["Role", "Connector", "How ISC changes its accounts", "Owner",
                                           "Health",
                                           "Accounts"]
    assert dict(sap)["Accounts"] == "640 (12 uncorrelated)"
    assert "Account schema" not in texts and "Technical details" not in texts       # in the Excel file
    assert "Role (1): Finance Analyst" in texts                                 # what depends on it, by type
    book = load_workbook(report.write_xlsx(str(tmp_path / "s.xlsx"), result))
    assert "Id" in [cell.value for cell in book["Sources"][1]]
    report.write_pdf(str(tmp_path / "s.pdf"), result)

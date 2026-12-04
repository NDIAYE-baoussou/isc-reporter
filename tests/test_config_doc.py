"""All the configuration in one page: the four areas, the search, the links between them."""

import json
import re
import shutil
import subprocess

import pytest

from isc_reporter import cli, config_doc, demo, lifecycle_report, source_doc, workflow_doc


def embedded(text: str) -> dict:
    return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text,
                                re.S).group(1))


def test_the_page_of_all_the_configuration(tmp_path):
    doc = demo.sample_config_doc()
    path = config_doc.write_html(str(tmp_path / "c.html"), doc, title="<b>Tenant</b>")
    text = (tmp_path / "c.html").read_text(encoding="utf-8")
    assert path.endswith("c.html") and "<title>&lt;b&gt;Tenant&lt;/b&gt;</title>" in text
    assert text.count("<script") == 2 and not re.search(r'(src|href)="https?:|@import|url\(https?:', text)
    data = embedded(text)
    assert [area["id"] for area in data["areas"]] == ["sources", "mappings", "lifecycle", "workflows"]
    for area in data["areas"]:
        page = area["html"]
        assert page.startswith("<!doctype html>") and "var UI = (function" in page and "UI.onOpen(" in page
        assert "var ISCR_KNOWN = " in page                              # what the links may lead to
        assert area["counts"] and area["warnings"] == sum(1 for c in data["checks"] if c["area"] == area["id"]
                                                          and c["Severity"] == "Warning")
    kinds = {item["kind"] for item in data["index"]}
    assert {"Source", "Identity attribute", "Transform", "Identity profile", "Lifecycle state", "Role",
            "Workflow"} <= kinds
    assert all(item["area"] in {a["id"] for a in data["areas"]} and item["target"] for item in data["index"])
    severities = [c["Severity"] for c in data["checks"]]
    assert severities == sorted(severities, key=lambda s: s != "Warning")       # warnings first
    leaver = next(c for c in data["checks"] if c["Check"] == "Call in clear text")
    assert leaver["target"] == {"workflow": "leaver", "step": "Open a ServiceNow ticket"}
    garden = next(c for c in data["checks"] if c["Check"] == "Leaver state that removes nothing")
    assert garden["target"] == {"profile": 0, "state": "gardenLeave"}


def test_without_its_script_the_page_shows_the_summary_and_the_points_to_check(tmp_path):
    """The previews of Teams, SharePoint and OneDrive do not run the script of the page: they show the summary
    of each area and every point to check, written in the page, and no search (it would not work)."""
    from isc_reporter import html_page

    doc = demo.sample_config_doc()
    doc.areas[0].checks.append(config_doc.point("Warning", "sources", "<b>HR</b>", "Odd & rare", "a\nb", {}))
    text = config_doc.render(config_doc.page_data(doc))
    shown = text[:text.index('<script id="data"')]                           # what shows without the script
    overview = shown[shown.index('<section id="overview"'):shown.index("</section>")]
    assert html_page.NO_SCRIPT in shown and '<div class="finder" id="finder" hidden>' in shown
    data = embedded(text)
    for area in data["areas"]:
        assert f"<h2>{area['label']}</h2>" in overview
        assert f'<span class="pill warn">{area["warnings"]} warning(s)</span>' in overview
    assert "<dt>12,900</dt><dd>runs</dd>" in overview
    rows = re.findall(r"<tr>(.*?)</tr>", overview[overview.index("<tbody>"):], re.S)
    assert len(rows) == len(data["checks"]) and len(rows) > 20
    assert ('<td><span class="pill warn">Warning</span></td><td>Sources</td><td>&lt;b&gt;HR&lt;/b&gt;</td>'
            "<td>Odd &amp; rare</td><td>a\nb</td>") in overview                 # escaped
    assert '$("finder").hidden = false;' in text                             # the script shows the search


def test_every_link_of_the_pages_leads_somewhere():
    """The names the pages give to what they link (see their LINKS) are those the index knows."""
    doc = demo.sample_config_doc()
    names = config_doc.known([item for area in doc.areas for item in area.index])

    def found(kind, name):
        return name.lower() in names.get(kind, {})

    sources = source_doc.analyse(demo.sample_source_doc())
    links = {"Workflow", "Transform", "Identity profile", "Lifecycle state"}
    for doc_ in sources.docs:
        for row in doc_.used_by:
            if row["Type"] in links:
                assert found(row["Type"], row["Object"]), row
            if row["Type"] == "Provisioning policy":
                assert found("Source", row["Object"].split(" / ")[0]), row
        for row in doc_.inbound:
            assert found("Identity attribute", f"{row['Identity profile']}/{row['Identity attribute']}"), row
    workflows = workflow_doc.analyse(demo.sample_workflow_doc())
    for doc_ in workflows.docs:
        for row in doc_.depends:
            if row["Exists"] == "yes" and row["Type"] in ("Source", "Lifecycle state", "Workflow"):
                assert found(row["Type"], row["Object"]), row
    lifecycle = lifecycle_report.analyse(demo.sample_lifecycle_report())
    for row in lifecycle.usages:
        if row["Type"].startswith("Workflow"):
            assert found("Workflow", row["Object"]), row
    assert found("Role", "Expense tool") and not found("Role", "HR Partner")       # nothing to open: no link


def test_an_area_that_cannot_be_read_does_not_stop_the_others(monkeypatch):
    def broken(isc, paths, origin):
        raise RuntimeError("HTTP 403: forbidden")

    def sources(isc, paths, origin):
        return config_doc.sources_area(source_doc.analyse(demo.sample_source_doc()))

    monkeypatch.setitem(config_doc.READERS, "workflows", broken)
    monkeypatch.setitem(config_doc.READERS, "sources", sources)
    doc = config_doc.read(object(), None, ["sources", "workflows"])
    assert [(a.id, bool(a.html)) for a in doc.areas] == [("sources", True), ("workflows", False)]
    assert doc.areas[1].note.startswith("Not read") and "403" in doc.areas[1].note
    data = config_doc.page_data(doc)
    assert data["areas"][1]["html"] == "" and all(item["area"] == "sources" for item in data["index"])


def test_cli_from_a_snapshot(tmp_path):
    from isc_reporter import snapshot

    folder = tmp_path / "snapshot"
    snapshot.write(demo.sample_snapshot(), str(folder))
    out = tmp_path / "all.html"
    assert cli.main(["doc", "--from", str(folder), "-o", str(out), "--log-dir", ""]) == 0
    data = embedded(out.read_text(encoding="utf-8"))
    assert all(area["html"] for area in data["areas"]), [a["note"] for a in data["areas"]]
    assert cli.main(["config-doc", "--from", str(folder), "--only", "sources", "workflows", "-o",
                     str(tmp_path / "two"), "--log-dir", ""]) == 0
    two = embedded((tmp_path / "two.html").read_text(encoding="utf-8"))
    assert [area["id"] for area in two["areas"]] == ["sources", "workflows"]
    assert cli.main(["doc", "--from", str(tmp_path / "nowhere"), "-o", str(out), "--log-dir", ""]) == 2


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
def test_the_scripts_parse(tmp_path):
    text = (tmp_path / "c.html")
    config_doc.write_html(str(text), demo.sample_config_doc())
    page = text.read_text(encoding="utf-8")
    scripts = [re.search(r"<script>(.*?)</script>", page, re.S).group(1)]
    for area in embedded(page)["areas"]:
        scripts += re.findall(r"<script>(.*?)</script>", area["html"], re.S)
    for number, script in enumerate(scripts):
        path = tmp_path / f"script{number}.js"
        path.write_text(script, encoding="utf-8")
        checked = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert checked.returncode == 0, (number, checked.stderr)

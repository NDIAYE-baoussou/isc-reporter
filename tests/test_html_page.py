"""The interactive pages share their styles and script: each page gets them once, and nothing else."""

import json
import re
import shutil
import subprocess
from importlib import resources

import pytest

from isc_reporter import demo, html_page, lifecycle_report, mappings_html, source_doc, workflow_doc


def pages(folder) -> dict[str, str]:
    profiles, transforms = demo.sample_profiles()
    writers = {
        "sources": lambda p: source_doc.write_html(p, source_doc.analyse(demo.sample_source_doc())),
        "workflows": lambda p: workflow_doc.write_html(p, workflow_doc.analyse(demo.sample_workflow_doc())),
        "lifecycle": lambda p: lifecycle_report.write_html(p, lifecycle_report.analyse(
            demo.sample_lifecycle_report())),
        "mappings": lambda p: mappings_html.write_html(p, profiles, transforms, origin="demo",
                                                       policies=demo.sample_policies(),
                                                       states=demo.sample_lifecycle()),
    }
    out = {}
    for name, write in writers.items():
        path = folder / f"{name}.html"
        write(str(path))
        out[name] = path.read_text(encoding="utf-8")
    return out


def test_the_shared_files_are_in_the_package():
    for name in (html_page.SHARED_CSS, html_page.SHARED_JS):
        assert resources.files("isc_reporter").joinpath(name).is_file(), name


def test_each_page_gets_the_shared_styles_and_script_once(tmp_path):
    styles = "/* Shared by the interactive reports, injected after each page's own styles"
    for name, text in pages(tmp_path).items():
        assert html_page.CSS_MARKER not in text and html_page.JS_MARKER not in text, name
        assert text.count("var UI = (function ()") == 1, name                    # the shared script
        assert text.count(styles) == 1, name                                     # the shared styles,
        start, end = text.index("<style>"), text.index("</style>")
        assert text.index("@media", start) < text.index(styles) < end, name     # after the page's own
        assert text.count("<script") == 2, name                                  # data and code only
        assert not re.search(r'(src|href)="https?:|@import|url\(https?:', text), name
        script = re.search(r"<script>(.*?)</script>", text, re.S).group(1)
        assert script.index("var UI") < script.index("(function () {\n  \"use strict\";\n  var DATA"), name
        for element in ('id="summary"', 'class="tool-group'):
            assert element in text, (name, element)


def test_each_page_says_why_it_is_empty_when_its_script_does_not_run(tmp_path):
    """Teams, SharePoint and OneDrive previews show an HTML file without running its script: each page starts
    with a note saying so, which the shared script removes as soon as it runs."""
    for name, text in pages(tmp_path).items():
        assert text.count(html_page.NO_SCRIPT) == 1, name
        assert text.index("<body>\n" + html_page.NO_SCRIPT) < text.index(html_page.DATA_MARKER[:30]), name
        assert html_page.STATIC_MARKER not in text, name
        script = re.search(r"<script>(.*?)</script>", text, re.S).group(1)
        assert 'getElementById("no-script")' in script.split("function el(")[0], name     # first of all


def test_render_escapes_the_title_and_the_data():
    page = html_page.render(workflow_doc.TEMPLATE, {"title": "x", "workflows": [], "name": "</script>&"},
                            "<b>Flows</b>")
    assert "<title>&lt;b&gt;Flows&lt;/b&gt;</title>" in page and "</script>&" not in page
    data = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S).group(1)
    assert json.loads(data)["name"] == "</script>&"


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
def test_the_scripts_of_the_pages_parse(tmp_path):
    for name, text in pages(tmp_path).items():
        script = tmp_path / f"{name}.js"
        script.write_text(re.search(r"<script>(.*?)</script>", text, re.S).group(1), encoding="utf-8")
        checked = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True)
        assert checked.returncode == 0, (name, checked.stderr)

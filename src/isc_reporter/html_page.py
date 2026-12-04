"""The interactive HTML pages: a template of the package with the data embedded, and the styles and the
script the pages share (status pills, the summary bar, tables, the details panel, code blocks).

A template marks where they go with :data:`CSS_MARKER`, at the end of its styles, and :data:`JS_MARKER`,
before its own script.
"""

from __future__ import annotations

import html
import json
from importlib import resources

DATA_MARKER = '<script id="data" type="application/json">__DATA__</script>'
CSS_MARKER, JS_MARKER = "/*__REPORT_CSS__*/", "/*__REPORT_JS__*/"
SHARED_CSS, SHARED_JS = "templates/report.css", "templates/report.js"
#: Where a template takes what it shows without its script (see :func:`render`).
STATIC_MARKER = "<!--__STATIC__-->"
#: The first thing of each page, removed by the shared script as soon as it runs. The previews of Teams,
#: SharePoint and OneDrive (and of some mail clients) show an HTML file without running its script: the page
#: would stay empty, with no word of why.
NO_SCRIPT = ('<div class="no-script" id="no-script" role="note"><strong>This page is interactive: its script '
             "does not run in this viewer.</strong> Previews in Teams, SharePoint, OneDrive and some mail "
             "clients do not run the scripts of an HTML file. Download the file and open it in Edge, Chrome "
             "or Firefox to browse it.</div>")


def _read(name: str) -> str:
    return resources.files("isc_reporter").joinpath(name).read_text(encoding="utf-8")


def render(template: str, data: dict, title: str, static: str = "") -> str:
    """The page of *template* with *data* embedded and *title* escaped. ``<``, ``>`` and ``&`` are escaped
    in the JSON, so that no value can end the script element.

    The page starts with :data:`NO_SCRIPT`, and *static* (HTML) goes where the template has
    :data:`STATIC_MARKER`: what a viewer that does not run the script shows. The script replaces it."""
    text = _read(template).replace(CSS_MARKER, _read(SHARED_CSS)).replace(JS_MARKER, _read(SHARED_JS))
    payload = (json.dumps(data, ensure_ascii=False)
               .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    page, marker, script = text.partition(DATA_MARKER)
    page = (page.replace("__TITLE__", html.escape(title)).replace("<body>", "<body>\n" + NO_SCRIPT, 1)
            .replace(STATIC_MARKER, static, 1))
    return page + marker.replace("__DATA__", payload) + script

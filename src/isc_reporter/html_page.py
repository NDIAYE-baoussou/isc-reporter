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


def _read(name: str) -> str:
    return resources.files("isc_reporter").joinpath(name).read_text(encoding="utf-8")


def render(template: str, data: dict, title: str) -> str:
    """The page of *template* with *data* embedded and *title* escaped. ``<``, ``>`` and ``&`` are escaped
    in the JSON, so that no value can end the script element."""
    text = _read(template).replace(CSS_MARKER, _read(SHARED_CSS)).replace(JS_MARKER, _read(SHARED_JS))
    payload = (json.dumps(data, ensure_ascii=False)
               .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    page, marker, script = text.partition(DATA_MARKER)
    return page.replace("__TITLE__", html.escape(title)) + marker.replace("__DATA__", payload) + script

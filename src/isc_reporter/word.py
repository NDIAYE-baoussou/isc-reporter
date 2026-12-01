"""Word documents (.docx), written without any library: headings, paragraphs, bullets, tables, pictures,
callout boxes, boxes of technical details, a table of contents and numbered pages.

Headings stay with what follows them and each Heading 1 starts a page; the header row of a table repeats
on each page and no row is split; cells, values and boxes take a tone (:data:`TONES`) that says what they
mean: a warning, information, good news, a missing object, something switched off.

A .docx file is a ZIP of XML parts (Office Open XML, ISO/IEC 29500). :class:`Document` keeps the body as
XML and writes the parts Word needs around it: the styles (so that the headings feed the table of
contents and the navigation pane), the bullet numbering, the footer with the page numbers, the pictures
and the document properties. Text from the tenant is escaped, and characters XML cannot hold are left
out.
"""

from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from xml.sax.saxutils import escape, quoteattr

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NAMESPACES = (f'xmlns:w="{W}" xmlns:r="{R}" '
              'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
              'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
              'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
RELATIONSHIP = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
CONTENT_TYPES = {"emf": "image/x-emf", "png": "image/png", "jpeg": "image/jpeg", "svg": "image/svg+xml"}
INVALID = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
PAGE_WIDTH, PAGE_HEIGHT, MARGIN = 16838, 11906, 1134       # A4 landscape, 2 cm margins (twips)
TEXT_WIDTH = PAGE_WIDTH - 2 * MARGIN                       # twips
EMU_PER_POINT, TWIPS_PER_POINT = 12700, 20
DARK, MUTED, BAND, LINE = "263238", "607D8B", "F5F7FA", "CFD8DC"
FONT, MONO = "Calibri", "Consolas"
#: The meaning of a cell or a box, by its colours: (background, text). A table's *fills* and a callout's
#: *tone* take these names; a fill can still be a plain background colour.
TONES = {"warn": ("FDECEA", "B3261E"), "info": ("E8F0FE", "0B57D0"), "ok": ("E6F4EA", "146C2E"),
         "amber": ("FFF3E0", "8C4A00"), "off": ("EEF1F4", "5F6B76")}
#: Usual fills: the severity of a check, a yes that is good news, a missing object.
SEVERITY = {"Warning": "warn", "Info": "info"}
YES_NO = {"yes": "ok", "no": "off"}
EXISTS = {"yes": "ok", "no": "warn", "not checked": "off"}


def clean(text) -> str:
    return INVALID.sub("", "" if text is None else str(text))


def text_width_points() -> float:
    return TEXT_WIDTH / TWIPS_PER_POINT


@dataclass
class Run:
    """A piece of text with its look."""

    text: str
    bold: bool = False
    italic: bool = False
    colour: str = ""
    size: float = 0            # points; 0 = the size of the style
    font: str = ""

    def xml(self) -> str:
        props = []
        if self.font:
            props.append(f'<w:rFonts w:ascii="{self.font}" w:hAnsi="{self.font}" w:cs="{self.font}"/>')
        if self.bold:
            props.append("<w:b/>")
        if self.italic:
            props.append("<w:i/>")
        if self.colour:
            props.append(f'<w:color w:val="{self.colour}"/>')
        if self.size:
            props.append(f'<w:sz w:val="{round(self.size * 2)}"/><w:szCs w:val="{round(self.size * 2)}"/>')
        style = f"<w:rPr>{''.join(props)}</w:rPr>" if props else ""
        text = clean(self.text)
        space = ' xml:space="preserve"' if text != text.strip() or "  " in text else ""
        return f"<w:r>{style}<w:t{space}>{escape(text)}</w:t></w:r>"


def _runs(parts) -> str:
    return "".join((part if isinstance(part, Run) else Run(str(part))).xml() for part in parts if part != "")


class Document:
    """A Word document in A4 landscape, with *title* on the first page and in the footer."""

    def __init__(self, title: str, subtitle: str = ""):
        self.title = clean(title)
        self.body: list[str] = []
        self.media: list[tuple[str, str, bytes]] = []        # (relationship id, file name, bytes)
        self.pictures = 0
        self.paragraph(Run(self.title), style="Title")
        if subtitle:
            self.paragraph(Run(subtitle), style="Subtitle")

    # -- content --

    def paragraph(self, *parts, style: str = "", keep_next: bool = False) -> None:
        """A paragraph of text (strings or :class:`Run`); a line break in a string starts a new one."""
        lines: list[list] = [[]]
        for part in parts:
            text = part.text if isinstance(part, Run) else str(part)
            pieces = text.split("\n")
            for index, piece in enumerate(pieces):
                if index:
                    lines.append([])
                lines[-1].append(Run(piece, part.bold, part.italic, part.colour, part.size, part.font)
                                 if isinstance(part, Run) else piece)
        for line in lines:
            props = (f'<w:pStyle w:val="{style}"/>' if style else "") + ("<w:keepNext/>" if keep_next else "")
            self.body.append(f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{_runs(line)}</w:p>")

    def heading(self, text: str, level: int = 1) -> None:
        self.paragraph(Run(text), style=f"Heading{level}")

    def bullet(self, *parts) -> None:
        self.body.append(f'<w:p><w:pPr><w:pStyle w:val="ListBullet"/><w:numPr><w:ilvl w:val="0"/>'
                         f'<w:numId w:val="1"/></w:numPr></w:pPr>{_runs(parts)}</w:p>')

    def code(self, text: str, label: str = "") -> None:
        """Technical details (a drawn tree, a JSON definition, an expression) in a bordered monospaced box,
        after *label*. The box may run over a page: a long definition does."""
        if label:
            self.paragraph(Run(label, bold=True, colour=MUTED, size=9), style="BoxLabel", keep_next=True)
        lines = "".join(f'<w:p><w:pPr><w:pStyle w:val="Code"/></w:pPr>{Run(line).xml()}</w:p>'
                        for line in clean(text).split("\n"))
        self._box(lines, BAND, {side: (LINE, 4) for side in ("top", "left", "bottom", "right")}, split=True)
        self.paragraph("", style="Spacer")

    def callout(self, title: str, paragraphs=(), bullets=(), tone: str = "info", notes=()) -> None:
        """A box that stands out, kept on one page: a bar of the colour of *tone* on its left, a light
        background, *title* in bold, then *paragraphs*, *bullets* and *notes* in grey (each a text, a
        :class:`Run` or a list of them)."""
        background, ink = TONES[tone]
        spacing = '<w:spacing w:before="20" w:after="40"/>'

        def line(parts, bullet: bool = False, note: bool = False) -> str:
            parts = list(parts) if isinstance(parts, (list, tuple)) else [parts]
            if note:
                parts = [Run(p.text if isinstance(p, Run) else str(p), italic=True,
                             colour=MUTED) for p in parts]
            indent = '<w:ind w:left="260" w:hanging="200"/>' if bullet else ""
            mark = Run("• ", bold=True, colour=ink).xml() if bullet else ""
            return (f'<w:p><w:pPr><w:pStyle w:val="TableText"/><w:keepNext/>{spacing}{indent}</w:pPr>'
                    f"{mark}{_runs(parts)}</w:p>")

        heading = (f'<w:p><w:pPr><w:pStyle w:val="TableText"/><w:keepNext/>{spacing}</w:pPr>'
                   f"{Run(title, bold=True, colour=ink, size=11).xml()}</w:p>")
        body = (heading + "".join(line(p) for p in paragraphs) + "".join(line(b, True) for b in bullets)
                + "".join(line(n, note=True) for n in notes))
        self._box(body, background, {"left": (ink, 24)}, margin=140)
        self.paragraph("", style="Spacer")

    def review(self, warnings: list[tuple[str, str]], information: int = 0, limit: int = 8) -> None:
        """What needs a review, in a callout: the name of each warning and where it is, as *(what, where)*,
        at most *limit* of them. Their details are in the table of the points to check, not repeated here.
        Or that nothing does."""
        info = f" and {information} point(s) of information" if information else ""
        if not warnings:
            self.callout("Nothing needs a review",
                         [f"No warning{info}: see the points to check." if info else "No warning."],
                         tone="ok")
            return
        more = len(warnings) - limit
        self.callout(f"To review: {len(warnings)} warning(s)",
                     bullets=[[Run(what, bold=True), Run(f" ({where})" if where else "", colour=MUTED)]
                              for what, where in warnings[:limit]],
                     tone="warn", notes=([f"And {more} more."] if more > 0 else [])
                     + [f"Their details{info} are in the points to check, at the end of this chapter."])

    def _box(self, content: str, fill: str, borders: dict[str, tuple[str, int]], margin: int = 100,
             split: bool = False) -> None:
        """A table of one cell across the page, holding *content* (paragraphs)."""
        lines = "".join(f'<w:{side} w:val="{"single" if side in borders else "nil"}" '
                        f'w:sz="{borders.get(side, ("", 0))[1]}" w:space="0" '
                        f'w:color="{borders.get(side, ("auto", 0))[0] or "auto"}"/>'
                        for side in ("top", "left", "bottom", "right"))
        row = "" if split else "<w:trPr><w:cantSplit/></w:trPr>"
        self.body.append(
            f'<w:tbl><w:tblPr><w:tblW w:w="{TEXT_WIDTH}" w:type="dxa"/><w:tblBorders>{lines}</w:tblBorders>'
            f'<w:tblLayout w:type="fixed"/><w:tblCellMar><w:top w:w="{margin // 2}" w:type="dxa"/>'
            f'<w:left w:w="{margin}" w:type="dxa"/><w:bottom w:w="{margin // 2}" w:type="dxa"/>'
            f'<w:right w:w="{margin}" w:type="dxa"/></w:tblCellMar><w:tblLook w:val="0000"/></w:tblPr>'
            f'<w:tblGrid><w:gridCol w:w="{TEXT_WIDTH}"/></w:tblGrid><w:tr>{row}<w:tc><w:tcPr>'
            f'<w:tcW w:w="{TEXT_WIDTH}" w:type="dxa"/><w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>'
            f"</w:tcPr>{content}</w:tc></w:tr></w:tbl>")

    def page_break(self) -> None:
        self.body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    def contents(self, levels: str = "1-2") -> None:
        """A table of contents, which Word builds when the document is opened."""
        self.paragraph(Run("Contents"), style="TOCHeading")
        self.body.append(
            '<w:p><w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> TOC \\o "{levels}" \\h \\z \\u </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            '<w:r><w:t>Right-click here and choose Update Field to build the table of contents.</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')

    def table(self, headers: list[str], rows: list[list], widths: list[float] | None = None,
              fills: dict[str, dict[str, str]] | None = None, keys: bool = False, mono: set | None = None,
              caption: str = "", tones: dict[str, str] | None = None, alert: set | None = None) -> None:
        """A table across the page; its header row repeats on each page and a row is not split, unless it is
        too tall for a page: Word would hide what does not fit. *widths* are
        relative; *fills* gives, per column, the look of a cell by its value: a name of :data:`TONES` (a
        coloured background and bold text of the same hue) or a background colour; *mono* names the
        columns of technical values, shown in a monospaced font; in the columns of *alert* (counts of
        warnings, failures), a number above zero is a warning. With *keys*, the first column is a column
        of labels (no header row), and *tones* gives the tone of a value by its label. *caption*, in bold
        above the table, stays on its page."""
        if caption:
            self.paragraph(Run(caption, bold=True, colour=DARK), keep_next=True)
        count = len(headers) if headers else len(rows[0]) if rows else 1
        widths = widths or [1.0] * count
        total = sum(widths)
        grid = [int(TEXT_WIDTH * w / total) for w in widths]
        grid[-1] += TEXT_WIDTH - sum(grid)
        borders = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="{LINE}"/>'
                          for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
        out = [f'<w:tbl><w:tblPr><w:tblW w:w="{TEXT_WIDTH}" w:type="dxa"/>'
               f'<w:tblBorders>{borders}</w:tblBorders>'
               '<w:tblLayout w:type="fixed"/><w:tblCellMar><w:top w:w="40" w:type="dxa"/>'
               '<w:left w:w="80" w:type="dxa"/><w:bottom w:w="40" w:type="dxa"/>'
               '<w:right w:w="80" w:type="dxa"/></w:tblCellMar>'
               '<w:tblLook w:val="04A0" w:firstRow="1" w:lastRow="0" w:firstColumn="1" w:lastColumn="0" '
               'w:noHBand="0" w:noVBand="1"/></w:tblPr>',
               "<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in grid) + "</w:tblGrid>"]
        if headers and not keys:
            cells = "".join(self._cell(header, width, DARK, Run(header, bold=True, colour="FFFFFF"))
                            for header, width in zip(headers, grid, strict=True))
            out.append(f"<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>{cells}</w:tr>")
        for index, row in enumerate(rows):
            cells = []
            row = list(row)[:count] + [""] * (count - len(row))
            for column, (value, width) in enumerate(zip(row, grid, strict=True)):
                text = "" if value is None else str(value)
                name = headers[column] if headers else ""
                fill = (fills or {}).get(name, {}).get(text, "")
                if alert and name in alert and text.isdigit() and int(text) > 0:
                    fill = "warn"
                if keys and column == 0:
                    cells.append(self._cell(text, width, BAND, Run(text, bold=True, colour=DARK)))
                elif keys and (tones or {}).get(str(row[0])):
                    cells.append(self._cell(text, width, tones[str(row[0])]))
                else:
                    font = MONO if mono and name in mono else ""
                    cells.append(self._cell(text, width, fill or ("" if keys or index % 2 == 0 else BAND),
                                            Run("", font=font) if font else None))
            whole = "" if _taller_than_a_page(row, grid) else "<w:trPr><w:cantSplit/></w:trPr>"
            out.append(f"<w:tr>{whole}{''.join(cells)}</w:tr>")
        out.append("</w:tbl>")
        self.body.append("".join(out))
        self.paragraph("", style="Spacer")

    def properties(self, pairs: list[tuple[str, object]], tones: dict[str, str] | None = None,
                   caption: str = "") -> None:
        """A two-column table of labels and values; empty values are left out. *tones* gives the tone
        (:data:`TONES`) of a value by its label."""
        rows = [[label, value] for label, value in pairs if value not in (None, "", [])]
        if rows:
            self.table(["", ""], rows, [1, 3.2], keys=True, tones=tones, caption=caption)

    @staticmethod
    def _cell(text: str, width: int, fill: str = "", run: Run | None = None) -> str:
        """A cell; *fill* is a name of :data:`TONES` or a background colour."""
        if fill in TONES:
            fill, ink = TONES[fill]
            run = Run("", True, False, ink, 0, run.font if run else "")
        shading = f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>' if fill else ""
        lines = clean(text).split("\n") or [""]
        paragraphs = "".join(
            '<w:p><w:pPr><w:pStyle w:val="TableText"/></w:pPr>'
            + (Run(line, run.bold, run.italic, run.colour, run.size or (8.5 if run.font == MONO else 0),
                   run.font).xml() if run else Run(line).xml()) + "</w:p>"
            for line in lines)
        return f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shading}</w:tcPr>{paragraphs}</w:tc>'

    def picture(self, data: bytes, extension: str, width: float, height: float, description: str = "",
                max_height: float = 400.0) -> None:
        """A picture of *width* x *height* points, made smaller to fit the page."""
        scale = min(1.0, text_width_points() / width, max_height / height) if width and height else 1.0
        cx, cy = round(width * scale * EMU_PER_POINT), round(height * scale * EMU_PER_POINT)
        self.pictures += 1
        number = self.pictures
        rid = f"rIdMedia{number}"
        name = f"image{number}.{extension}"
        self.media.append((rid, name, data))
        label = quoteattr(clean(description) or f"Picture {number}")
        self.body.append(
            '<w:p><w:pPr><w:pStyle w:val="Figure"/></w:pPr><w:r><w:drawing>'
            '<wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr id="{number}" name="Picture {number}" descr={label}/>'
            '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{number}" name="{name}" descr={label}/><pic:cNvPicPr/>'
            f'</pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch>'
            f'</pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
            '</wp:inline></w:drawing></w:r></w:p>')

    # -- the file --

    def save(self, path: str) -> str:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        extensions = sorted({name.rsplit(".", 1)[1] for _, name, _ in self.media})
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
            package.writestr("[Content_Types].xml", _content_types(extensions))
            package.writestr("_rels/.rels", _relationships([
                ("rId1", RELATIONSHIP + "officeDocument", "word/document.xml"),
                ("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
                 "docProps/core.xml"),
                ("rId3", RELATIONSHIP + "extended-properties", "docProps/app.xml")]))
            package.writestr("docProps/core.xml", _core(self.title))
            package.writestr("docProps/app.xml", _APP)
            package.writestr("word/document.xml", self._document())
            package.writestr("word/styles.xml", _STYLES)
            package.writestr("word/settings.xml", _SETTINGS)
            package.writestr("word/numbering.xml", _NUMBERING)
            package.writestr("word/footer1.xml", _footer(self.title))
            package.writestr("word/_rels/document.xml.rels", _relationships(
                [("rId1", RELATIONSHIP + "styles", "styles.xml"),
                 ("rId2", RELATIONSHIP + "settings", "settings.xml"),
                 ("rId3", RELATIONSHIP + "numbering", "numbering.xml"),
                 ("rId4", RELATIONSHIP + "footer", "footer1.xml")]
                + [(rid, RELATIONSHIP + "image", f"media/{name}") for rid, name, _ in self.media]))
            for _, name, data in self.media:
                package.writestr(f"word/media/{name}", data)
        return path

    def _document(self) -> str:
        section = (f'<w:sectPr><w:footerReference w:type="default" r:id="rId4"/>'
                   f'<w:pgSz w:w="{PAGE_WIDTH}" w:h="{PAGE_HEIGHT}" w:orient="landscape"/>'
                   f'<w:pgMar w:top="{MARGIN}" w:right="{MARGIN}" w:bottom="{MARGIN}" w:left="{MARGIN}" '
                   'w:header="567" w:footer="567" w:gutter="0"/><w:cols w:space="708"/>'
                   '<w:docGrid w:linePitch="360"/></w:sectPr>')
        return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document {NAMESPACES}>'
                f'<w:body>{"".join(self.body)}{section}</w:body></w:document>')


def _taller_than_a_page(row: list, grid: list[int]) -> bool:
    """Whether a row of a table may be taller than most of a page: its longest cell, in lines of 9 points
    of about 4 points a character (an estimate on the high side)."""
    room = (PAGE_HEIGHT - 2 * MARGIN) * 0.8
    for value, width in zip(row, grid, strict=True):
        per_line = max(1, (width - 160) // 80)
        lines = sum(max(1, -(-len(part) // per_line)) for part in clean(value).split("\n"))
        if lines * 230 + 80 > room:
            return True
    return False


def _content_types(extensions: list[str]) -> str:
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    overrides = [("/word/document.xml", f"{main}.document.main+xml"),
                 ("/word/styles.xml", f"{main}.styles+xml"), ("/word/settings.xml", f"{main}.settings+xml"),
                 ("/word/numbering.xml", f"{main}.numbering+xml"),
                 ("/word/footer1.xml", f"{main}.footer+xml"),
                 ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml"),
                 ("/docProps/app.xml",
                  "application/vnd.openxmlformats-officedocument.extended-properties+xml")]
    defaults = [("rels", "application/vnd.openxmlformats-package.relationships+xml"),
                ("xml", "application/xml")]
    defaults += [(ext, CONTENT_TYPES[ext]) for ext in extensions]
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            + "".join(f'<Default Extension="{ext}" ContentType="{kind}"/>' for ext, kind in defaults)
            + "".join(f'<Override PartName="{part}" ContentType="{kind}"/>' for part, kind in overrides)
            + "</Types>")


def _relationships(items: list[tuple[str, str, str]]) -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="{rid}" Type="{kind}" Target="{target}"/>'
                      for rid, kind, target in items)
            + "</Relationships>")


def _core(title: str) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{escape(title)}</dc:title><dc:creator>isc-reporter</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')


def _footer(title: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:ftr {NAMESPACES}>'
            f'<w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr>{Run(title).xml()}'
            '<w:r><w:tab/></w:r><w:r><w:t xml:space="preserve">Page </w:t></w:r>'
            '<w:fldSimple w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple>'
            '<w:r><w:t xml:space="preserve"> of </w:t></w:r>'
            '<w:fldSimple w:instr=" NUMPAGES "><w:r><w:t>1</w:t></w:r></w:fldSimple></w:p></w:ftr>')


_APP = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        "<Application>isc-reporter</Application></Properties>")

_SETTINGS = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings xmlns:w="{W}">'
             '<w:defaultTabStop w:val="708"/><w:updateFields w:val="true"/>'
             '<w:compat><w:compatSetting w:name="compatibilityMode" '
             'w:uri="http://schemas.microsoft.com/office/word" '
             'w:val="15"/></w:compat></w:settings>')

_NUMBERING = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:numbering xmlns:w="{W}">'
              '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/>'
              '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/>'
              '<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="360" w:hanging="360"/></w:pPr></w:lvl>'
              '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')


def _style(style_id: str, name: str, paragraph: str = "", run: str = "", based: str = "Normal",
           kind: str = "paragraph", extra: str = "", default: bool = False) -> str:
    base = f'<w:basedOn w:val="{based}"/>' if based else ""
    flag = ' w:default="1"' if default else ""
    return (f'<w:style w:type="{kind}"{flag} w:styleId="{style_id}"><w:name w:val="{name}"/>{base}{extra}'
            f'{f"<w:pPr>{paragraph}</w:pPr>" if paragraph else ""}{f"<w:rPr>{run}</w:rPr>" if run else ""}'
            "</w:style>")


def _font(name: str, size: float, colour: str = "", bold: bool = False, italic: bool = False) -> str:
    return (f'<w:rFonts w:ascii="{name}" w:hAnsi="{name}" w:cs="{name}"/>' + ("<w:b/>" if bold else "")
            + ("<w:i/>" if italic else "") + (f'<w:color w:val="{colour}"/>' if colour else "")
            + f'<w:sz w:val="{round(size * 2)}"/><w:szCs w:val="{round(size * 2)}"/>')


def _heading(level: int, size: float, before: int, after: int, colour: str, page: bool = False) -> str:
    return _style(f"Heading{level}", f"heading {level}",
                  "<w:keepNext/><w:keepLines/>" + ("<w:pageBreakBefore/>" if page else "")
                  + f'<w:spacing w:before="{before}" w:after="{after}"/><w:outlineLvl w:val="{level - 1}"/>',
                  _font(FONT, size, colour, bold=True), extra='<w:next w:val="Normal"/><w:qFormat/>')


_STYLES = (
    f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles xmlns:w="{W}">'
    f'<w:docDefaults><w:rPrDefault><w:rPr>{_font(FONT, 10.5)}<w:lang w:val="en-GB"/></w:rPr></w:rPrDefault>'
    '<w:pPrDefault><w:pPr><w:spacing w:after="100" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
    "</w:docDefaults>"
    + _style("Normal", "Normal", based="", extra="<w:qFormat/>", default=True)
    + _style("Title", "Title", '<w:spacing w:before="1800" w:after="120"/>', _font(FONT, 28, DARK, bold=True),
             extra="<w:qFormat/>")
    + _style("Subtitle", "Subtitle", '<w:spacing w:after="480"/>', _font(FONT, 11, MUTED),
             extra="<w:qFormat/>")
    + _heading(1, 18, 0, 160, DARK, page=True)
    + _heading(2, 13.5, 280, 100, "37474F")
    + _heading(3, 11.5, 200, 60, "455A64")
    + _style("TOCHeading", "TOC Heading", '<w:keepNext/><w:pageBreakBefore/><w:spacing w:after="160"/>',
             _font(FONT, 18, DARK, bold=True))
    + _style("TableText", "Table Text",
             '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>',
             _font(FONT, 9))
    + _style("Spacer", "Spacer", '<w:spacing w:before="0" w:after="60" w:line="120" w:lineRule="exact"/>',
             _font(FONT, 4))
    + _style("Note", "Note", "", _font(FONT, 9.5, MUTED, italic=True))
    + _style("Figure", "Figure", '<w:keepNext/><w:spacing w:before="60" w:after="120"/>')
    + _style("Code", "Code", '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>',
             _font(MONO, 8.5, DARK))
    + _style("BoxLabel", "Box Label", '<w:keepNext/><w:spacing w:before="120" w:after="40"/>',
             _font(FONT, 9, MUTED, bold=True))
    + _style("ListBullet", "List Bullet", '<w:spacing w:after="60"/><w:ind w:left="360" w:hanging="360"/>')
    + _style("Footer", "footer", f'<w:tabs><w:tab w:val="right" w:pos="{TEXT_WIDTH}"/></w:tabs>'
             '<w:spacing w:after="0"/>', _font(FONT, 8.5, MUTED))
    + "</w:styles>")

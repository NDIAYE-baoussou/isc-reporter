"""Word documents and EMF pictures, written without any library."""

import struct
import zipfile
from xml.etree import ElementTree

from isc_reporter import emf, word

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def records(data: bytes) -> list[tuple[int, bytes]]:
    found, offset = [], 0
    while offset < len(data):
        kind, size = struct.unpack_from("<II", data, offset)
        assert size >= 8 and size % 4 == 0
        found.append((kind, data[offset:offset + size]))
        offset += size
    assert offset == len(data)
    return found


def test_an_emf_picture():
    canvas = emf.Canvas(200, 100)
    canvas.rect(10, 10, 80, 40, "FFFFFF", "B0BEC5", 0.8, (4, 3), radius=6)
    canvas.curve([(0, 0), (50, 0), (50, 100), (100, 100)], "1E88E5", 1.3)
    canvas.polygon([(0, 0), (10, 5), (0, 10)], "1E88E5")
    canvas.circle(50, 50, 8, "FFFFFF", "455A64")
    canvas.text(20, 30, "Garden leave · 4", 9.5, "263238", bold=True)
    data = canvas.to_bytes()
    found = records(data)
    header = found[0][1]
    assert found[0][0] == emf.EMR_HEADER and header[40:44] == b" EMF"
    assert struct.unpack_from("<II", header, 48) == (len(data), len(found))         # bytes, records
    assert struct.unpack_from("<iiii", header, 8) == (0, 0, 200 * emf.SCALE - 1, 100 * emf.SCALE - 1)
    assert found[-1][0] == emf.EMR_EOF
    kinds = [kind for kind, _ in found]
    shapes = (emf.EMR_ROUNDRECT, emf.EMR_POLYBEZIER, emf.EMR_POLYGON, emf.EMR_ELLIPSE, emf.EMR_EXTTEXTOUTW)
    assert set(shapes) <= set(kinds)
    text = next(record for kind, record in found if kind == emf.EMR_EXTTEXTOUTW)
    units, offset = struct.unpack_from("<II", text, 44)
    assert text[offset:offset + 2 * units].decode("utf-16-le") == "Garden leave · 4"
    # every object created is deleted, and the slots stay within the handle count of the header
    makers = (emf.EMR_EXTCREATEPEN, emf.EMR_CREATEBRUSHINDIRECT, emf.EMR_EXTCREATEFONTINDIRECTW)
    created = [struct.unpack_from("<I", record, 8)[0] for kind, record in found if kind in makers]
    deleted = [struct.unpack_from("<I", record, 8)[0] for kind, record in found
               if kind == emf.EMR_DELETEOBJECT]
    assert sorted(created) == sorted(deleted) and max(created) < struct.unpack_from("<H", header, 56)[0]


def test_a_word_document(tmp_path):
    document = word.Document("Lifecycle </w:t> & co", "Generated today")
    document.contents()
    document.heading("Employees", 1)
    document.paragraph("Line one\nLine two", word.Run(" bold", bold=True))
    document.bullet(word.Run("Term: ", bold=True), "text\x01 with a control character")
    document.table(["#", "When"], [[1, "If HR.endDate is reached\nor later"], [2]], [1, 4],
                   fills={"When": {"If HR.endDate is reached\nor later": "DDEBF7"}})
    document.properties([("Enabled", "yes"), ("Empty", ""), ("Notified", "managers")])
    document.picture(emf.Canvas(100, 50).to_bytes(), "emf", 2000, 500, "A <map>")
    document.code("tree\n└─ leaf")
    path = document.save(str(tmp_path / "out.docx"))
    with zipfile.ZipFile(path) as package:
        names = set(package.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml",
                "word/settings.xml", "word/numbering.xml", "word/footer1.xml", "word/_rels/document.xml.rels",
                "docProps/core.xml", "word/media/image1.emf"} <= names
        assert not [name for name in names if name.endswith("/")]                    # no folder entries
        assert 'Extension="emf" ContentType="image/x-emf"' in package.read("[Content_Types].xml").decode()
        relations = package.read("word/_rels/document.xml.rels").decode()
        assert 'Id="rIdMedia1"' in relations and 'Target="media/image1.emf"' in relations
        for name in names - {"word/media/image1.emf"}:
            ElementTree.fromstring(package.read(name))                                 # all well formed
        body = ElementTree.fromstring(package.read("word/document.xml")).find(f"{W}body")
    texts = ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in body.iter(f"{W}p")]
    assert texts[0] == "Lifecycle </w:t> & co"                                        # escaped, intact
    assert "Line one" in texts and "Line two bold" in texts
    assert "Term: text with a control character" in texts
    styles = [p.find(f"{W}pPr/{W}pStyle").get(f"{W}val") for p in body.iter(f"{W}p")
              if p.find(f"{W}pPr/{W}pStyle") is not None]
    expected = {"Title", "Subtitle", "TOCHeading", "Heading1", "ListBullet", "TableText", "Figure", "Code"}
    assert expected <= set(styles)
    tables = body.findall(f"{W}tbl")
    rows = tables[0].findall(f"{W}tr")
    assert rows[0].find(f"{W}trPr/{W}tblHeader") is not None
    assert all(len(row.findall(f"{W}tc")) == 2 for row in rows)                        # short row padded
    assert rows[1].find(f"{W}tc[2]/{W}tcPr/{W}shd").get(f"{W}fill") == "DDEBF7"
    assert len(rows[1].findall(f"{W}tc[2]/{W}p")) == 2                                 # a line, a paragraph
    labels = ["".join(t.text for t in row.iter(f"{W}t")) for row in tables[1].findall(f"{W}tr")]
    assert labels == ["Enabledyes", "Notifiedmanagers"]                               # empty left out
    extent = next(body.iter("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent"))
    assert int(extent.get("cx")) <= word.TEXT_WIDTH / word.TWIPS_PER_POINT * word.EMU_PER_POINT + 1
    section = body.find(f"{W}sectPr/{W}pgSz")
    assert section.get(f"{W}orient") == "landscape"


def test_boxes_and_tones(tmp_path):
    document = word.Document("Report")
    document.callout("At a glance", ["3 profiles."], [[word.Run("Check. ", bold=True), "details"]],
                     tone="warn",
                     notes=["And 2 more."])
    document.review([], 2)
    document.table(["Severity", "Count", "Id"], [["Warning", "3", "a-1"], ["Info", "0", "b-2"]],
                   fills={"Severity": word.SEVERITY}, mono={"Id"}, alert={"Count"}, caption="Checks")
    document.properties([("Enabled", "no"), ("Note", "x")], tones={"Enabled": "off"})
    document.code('{"a": 1}', "Definition (JSON)")
    with zipfile.ZipFile(document.save(str(tmp_path / "boxes.docx"))) as package:
        body = ElementTree.fromstring(package.read("word/document.xml")).find(f"{W}body")

    def text(node):
        return "".join(t.text or "" for t in node.iter(f"{W}t"))

    def left(table):
        return table.find(f"{W}tblPr/{W}tblBorders/{W}left")

    children = list(body)
    tables = body.findall(f"{W}tbl")
    callout, review, checks, properties, box = tables
    assert (left(callout).get(f"{W}sz"), left(callout).get(f"{W}color")) == ("24", word.TONES["warn"][1])
    assert callout.find(f"{W}tr/{W}trPr/{W}cantSplit") is not None                    # kept on one page
    assert text(callout) == "At a glance3 profiles.• Check. detailsAnd 2 more."
    assert text(review).startswith("Nothing needs a review") and "2 point(s) of information" in text(review)
    assert left(review).get(f"{W}color") == word.TONES["ok"][1]
    caption = children[children.index(checks) - 1]                                   # kept with its table
    assert text(caption) == "Checks" and caption.find(f"{W}pPr/{W}keepNext") is not None
    header, first, second = checks.findall(f"{W}tr")
    assert header.find(f"{W}trPr/{W}tblHeader") is not None
    assert all(row.find(f"{W}trPr/{W}cantSplit") is not None for row in (header, first, second))

    def look(row, column):
        cell = row.findall(f"{W}tc")[column]
        shading, run = cell.find(f"{W}tcPr/{W}shd"), cell.find(f".//{W}rPr")
        return (shading.get(f"{W}fill") if shading is not None else "",
                run.find(f"{W}color").get(f"{W}val") if run is not None and run.find(f"{W}color") is not None
                else "", run.find(f"{W}rFonts").get(f"{W}ascii") if run is not None and
                run.find(f"{W}rFonts") is not None else "")
    assert look(first, 0)[:2] == word.TONES["warn"] and look(second, 0)[:2] == word.TONES["info"]
    assert look(first, 1)[:2] == word.TONES["warn"] and look(second, 1)[0] != word.TONES["warn"][0]
    assert look(first, 2)[2] == word.MONO                                                # a technical value
    assert look(properties.findall(f"{W}tr")[0], 1)[:2] == word.TONES["off"]
    label = children[children.index(box) - 1]
    assert text(label) == "Definition (JSON)" and label.find(f"{W}pPr/{W}keepNext") is not None
    assert box.find(f"{W}tr/{W}trPr/{W}cantSplit") is None                             # a long one may break
    assert {p.find(f"{W}pPr/{W}pStyle").get(f"{W}val") for p in box.iter(f"{W}p")} == {"Code"}


def test_the_word_reports_put_plain_words_first(tmp_path):
    from isc_reporter import demo, lifecycle_report, source_doc, workflow_doc

    reports = {"lifecycle": (lifecycle_report, demo.sample_lifecycle_report()),
               "sources": (source_doc, demo.sample_source_doc()),
               "workflows": (workflow_doc, demo.sample_workflow_doc())}
    for name, (module, data) in reports.items():
        path = module.write_docx(str(tmp_path / f"{name}.docx"), module.analyse(data))
        with zipfile.ZipFile(path) as package:
            body = ElementTree.fromstring(package.read("word/document.xml")).find(f"{W}body")
        heading, technical, chapters, opened = "", False, 0, []
        for index, node in enumerate(body):
            style = node.find(f"{W}pPr/{W}pStyle") if node.tag == f"{W}p" else None
            style = style.get(f"{W}val") if style is not None else ""
            text = "".join(t.text or "" for t in node.iter(f"{W}t"))
            if style == "TOCHeading":                                          # the summary box first
                tables = [n for n in body[:index] if n.tag == f"{W}tbl"]
                assert len(tables) == 1, name
                assert tables[0].find(f"{W}tblPr/{W}tblBorders/{W}left").get(f"{W}sz") == "24", name
            if style.startswith("Heading"):
                heading, technical = text, text == "Technical details" or (technical and style == "Heading3")
                if style == "Heading1":
                    chapters += 1
                    following = ("".join(t.text or "" for t in n.iter(f"{W}t")) for n in body[index + 1:]
                                 if n.tag == f"{W}p")
                    opened.append(next((line for line in following if line), ""))
            if node.tag == f"{W}tbl":
                styles = {p.find(f"{W}pPr/{W}pStyle").get(f"{W}val") for p in node.iter(f"{W}p")
                          if p.find(f"{W}pPr/{W}pStyle") is not None}
                if "Code" in styles:
                    assert technical, (name, heading)                              # code only at the end
                elif node.find(f"{W}tr/{W}trPr/{W}tblHeader") is not None:
                    assert all(r.find(f"{W}trPr/{W}cantSplit") is not None for r in node.findall(f"{W}tr"))
        in_short = [text for text in opened if text.startswith("In short.")]
        assert len(in_short) >= chapters - 2, (name, opened)                        # but "About" and "Across"


def test_a_row_taller_than_a_page_may_break(tmp_path):
    document = word.Document("Report")
    document.table(["Role", "Criteria"], [["Short", "department is 'Sales'"],
                                          ["Long", "department is 'x' or " * 2000]],
                   [1, 4])
    with zipfile.ZipFile(document.save(str(tmp_path / "tall.docx"))) as package:
        body = ElementTree.fromstring(package.read("word/document.xml")).find(f"{W}body")
    header, short, long = body.find(f"{W}tbl").findall(f"{W}tr")
    assert short.find(f"{W}trPr/{W}cantSplit") is not None
    assert long.find(f"{W}trPr/{W}cantSplit") is None              # Word would hide what does not fit

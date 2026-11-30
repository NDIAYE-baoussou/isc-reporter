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

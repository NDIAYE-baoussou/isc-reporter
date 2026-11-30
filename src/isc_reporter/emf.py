"""Enhanced Metafile (EMF) pictures, written without any library: vector drawings that Word, PowerPoint
and LibreOffice show and print sharply at any size.

A :class:`Canvas` takes shapes in points, the y axis pointing down, and gives the bytes of the picture.
Only what the reports draw is supported: rectangles (rounded or not), cubic curves, polygons, circles and
one line of text. Records and structures follow [MS-EMF].
"""

from __future__ import annotations

import struct

SCALE = 20                          # logical units per point: 1440 per inch
EMR_HEADER, EMR_POLYBEZIER, EMR_POLYGON, EMR_EOF = 1, 2, 3, 14
EMR_SETMAPMODE, EMR_SETBKMODE, EMR_SETTEXTALIGN, EMR_SETTEXTCOLOR = 17, 18, 22, 24
EMR_SELECTOBJECT, EMR_CREATEBRUSHINDIRECT, EMR_DELETEOBJECT = 37, 39, 40
EMR_ELLIPSE, EMR_RECTANGLE, EMR_ROUNDRECT = 42, 43, 44
EMR_EXTCREATEFONTINDIRECTW, EMR_EXTTEXTOUTW, EMR_EXTCREATEPEN = 82, 84, 95
NULL_BRUSH, NULL_PEN, SYSTEM_FONT = 0x80000005, 0x80000008, 0x8000000D      # stock objects
PS_GEOMETRIC, PS_USERSTYLE, PS_ENDCAP_FLAT = 0x00010000, 7, 0x00000200
MM_TEXT, TRANSPARENT, TA_BASELINE = 1, 1, 24
ALIGN = {"start": 0, "end": 2, "middle": 6}
PEN, BRUSH, FONT = 1, 2, 3          # slots of the object table (0 is reserved)
HEADER_SIZE, EOF_SIZE = 108, 20
UNITS_PER_INCH = 72 * SCALE
CENTIMILLIMETRES = 2540 / UNITS_PER_INCH  # .01 mm per logical unit


def colour_ref(value: str) -> int:
    """``0x00BBGGRR`` of an ``RRGGBB`` colour."""
    value = value.lstrip("#")
    red, green, blue = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return red | green << 8 | blue << 16


def advance(text: str, size: float, bold: bool = False) -> list[float]:
    """The width of each UTF-16 unit of *text* in points, with the metrics of Helvetica, which Arial
    shares."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    font = "Helvetica-Bold" if bold else "Helvetica"
    widths = []
    for char in text:
        try:
            width = stringWidth(char, font, size)
        except Exception:
            width = 0.0
        widths.append(width or size * 0.55)
        if ord(char) > 0xFFFF:
            widths.append(0.0)              # the second half of a surrogate pair
    return widths


class Canvas:
    """A picture of *width* x *height* points."""

    def __init__(self, width: float, height: float):
        self.width, self.height = width, height
        self.records: list[bytes] = []
        self._record(EMR_SETMAPMODE, struct.pack("<I", MM_TEXT))
        self._record(EMR_SETBKMODE, struct.pack("<I", TRANSPARENT))

    # -- records --

    def _record(self, kind: int, payload: bytes = b"") -> None:
        size = 8 + len(payload)
        padding = -size % 4
        self.records.append(struct.pack("<II", kind, size + padding) + payload + b"\0" * padding)

    @staticmethod
    def _u(value: float) -> int:
        return round(value * SCALE)

    def _select(self, handle: int) -> None:
        self._record(EMR_SELECTOBJECT, struct.pack("<I", handle))

    def _style(self, fill: str | None, line: str | None, width: float, dash) -> list[int]:
        """Select a brush and a pen; the slots created, to delete once the shape is drawn."""
        created = []
        if fill:
            self._record(EMR_CREATEBRUSHINDIRECT, struct.pack("<IIII", BRUSH, 0, colour_ref(fill), 0))
            self._select(BRUSH)
            created.append(BRUSH)
        else:
            self._select(NULL_BRUSH)
        if line:
            entries = [max(1, self._u(d)) for d in dash or ()]
            style = PS_GEOMETRIC | PS_ENDCAP_FLAT | (PS_USERSTYLE if entries else 0)
            self._record(EMR_EXTCREATEPEN, struct.pack("<IIIII", PEN, 0, 0, 0, 0)
                         + struct.pack("<IIIIII", style, max(1, self._u(width)), 0, colour_ref(line), 0,
                                       len(entries))
                         + b"".join(struct.pack("<I", entry) for entry in entries))
            self._select(PEN)
            created.append(PEN)
        else:
            self._select(NULL_PEN)
        return created

    def _done(self, created: list[int]) -> None:
        self._select(NULL_BRUSH)
        self._select(NULL_PEN)
        for handle in created:
            self._record(EMR_DELETEOBJECT, struct.pack("<I", handle))

    def _points(self, points) -> tuple[bytes, bytes]:
        xs, ys = [self._u(x) for x, _ in points], [self._u(y) for _, y in points]
        bounds = struct.pack("<iiii", min(xs), min(ys), max(xs), max(ys))
        return bounds, b"".join(struct.pack("<ii", x, y) for x, y in zip(xs, ys, strict=True))

    # -- shapes --

    def rect(self, x: float, y: float, w: float, h: float, fill: str | None = None, line: str | None = None,
             width: float = 1.0, dash=(), radius: float = 0.0) -> None:
        created = self._style(fill, line, width, dash)
        box = struct.pack("<iiii", self._u(x), self._u(y), self._u(x + w), self._u(y + h))
        if radius:
            self._record(EMR_ROUNDRECT, box + struct.pack("<ii", self._u(2 * radius), self._u(2 * radius)))
        else:
            self._record(EMR_RECTANGLE, box)
        self._done(created)

    def curve(self, points, line: str, width: float = 1.0, dash=()) -> None:
        """A cubic curve: start, control, control, end (and three more points for each next part)."""
        created = self._style(None, line, width, dash)
        bounds, data = self._points(points)
        self._record(EMR_POLYBEZIER, bounds + struct.pack("<I", len(points)) + data)
        self._done(created)

    def polygon(self, points, fill: str) -> None:
        created = self._style(fill, None, 0, ())
        bounds, data = self._points(points)
        self._record(EMR_POLYGON, bounds + struct.pack("<I", len(points)) + data)
        self._done(created)

    def circle(self, x: float, y: float, radius: float, fill: str | None = None, line: str | None = None,
               width: float = 1.0) -> None:
        created = self._style(fill, line, width, ())
        self._record(EMR_ELLIPSE, struct.pack("<iiii", self._u(x - radius), self._u(y - radius),
                                              self._u(x + radius), self._u(y + radius)))
        self._done(created)

    def text(self, x: float, y: float, text: str, size: float, colour: str, bold: bool = False,
             anchor: str = "start", font: str = "Arial") -> None:
        """One line of text whose baseline starts (or ends, or is centred) at *x*, *y*."""
        if not text:
            return
        face = font.encode("utf-16-le")[:62].ljust(64, b"\0")
        logfont = struct.pack("<iiiiiBBBBBBBB", -self._u(size), 0, 0, 0, 700 if bold else 400,
                              0, 0, 0, 1, 0, 0, 4, 0) + face
        self._record(EMR_EXTCREATEFONTINDIRECTW, struct.pack("<I", FONT) + logfont)
        self._select(FONT)
        self._record(EMR_SETTEXTCOLOR, struct.pack("<I", colour_ref(colour)))
        self._record(EMR_SETTEXTALIGN, struct.pack("<I", TA_BASELINE | ALIGN[anchor]))
        encoded = text.encode("utf-16-le", "replace")
        units = len(encoded) // 2
        string = encoded + b"\0" * (-len(encoded) % 4)
        steps = [self._u(w) for w in advance(text, size, bold)][:units]
        steps += [0] * (units - len(steps))
        total = sum(steps)
        left = self._u(x) - {"start": 0, "end": total, "middle": total // 2}[anchor]
        bounds = struct.pack("<iiii", left, self._u(y - size), left + total, self._u(y + size * 0.3))
        offset = 76
        payload = (bounds + struct.pack("<Iff", 1, CENTIMILLIMETRES, CENTIMILLIMETRES)
                   + struct.pack("<iiIII", self._u(x), self._u(y), units, offset, 0)
                   + struct.pack("<iiii", 0, 0, -1, -1) + struct.pack("<I", offset + len(string))
                   + string + b"".join(struct.pack("<i", step) for step in steps))
        self._record(EMR_EXTTEXTOUTW, payload)
        self._select(SYSTEM_FONT)
        self._record(EMR_DELETEOBJECT, struct.pack("<I", FONT))

    # -- the file --

    def to_bytes(self) -> bytes:
        width, height = max(1, self._u(self.width)), max(1, self._u(self.height))
        body = b"".join(self.records)
        size = HEADER_SIZE + len(body) + EOF_SIZE
        frame = (0, 0, round(width * CENTIMILLIMETRES), round(height * CENTIMILLIMETRES))
        header = (struct.pack("<II", EMR_HEADER, HEADER_SIZE)
                  + struct.pack("<iiii", 0, 0, width - 1, height - 1) + struct.pack("<iiii", *frame)
                  + struct.pack("<IIII", 0x464D4520, 0x00010000, size, len(self.records) + 2)
                  + struct.pack("<HH", 4, 0) + struct.pack("<III", 0, 0, 0)
                  + struct.pack("<ii", UNITS_PER_INCH * 10, UNITS_PER_INCH * 10)   # a 10-inch device...
                  + struct.pack("<ii", 254, 254)                                   # ... of 254 mm
                  + struct.pack("<III", 0, 0, 0) + struct.pack("<ii", 254000, 254000))
        eof = struct.pack("<IIIII", EMR_EOF, EOF_SIZE, 0, 16, EOF_SIZE)
        return header + body + eof

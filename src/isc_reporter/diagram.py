"""Box-and-arrow diagrams, laid out once and drawn the same way in the PDF (vector graphics), in Word (an
EMF picture) and in the HTML pages (SVG, from the same coordinates).

Boxes stand in columns (their ``layer``), ordered so that arrows cross little. An arrow between
neighbouring columns goes straight; one that skips columns goes over the boxes, one that goes back goes
under them, and one within a column goes round its side. A numbered arrow carries a small circle with its
number, which a table beside the diagram explains; the arrows of number 0 have none. A legend is drawn
below the diagram.

The functions read the boxes by their attributes (:class:`Box` lists them), so a report can give its own
kind of box as long as it has them.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

GAP_X, GAP_Y, MARGIN = 118.0, 30.0, 18.0
LEGEND_SIZE, LEGEND_ROW = 7.5, 15.0
INK, MUTED, BORDER = "263238", "546E7A", "B0BEC5"


@dataclass
class Box:
    id: str
    label: str
    lines: list[str] = field(default_factory=list)      # below the label
    band: str = "90A4AE"                                 # the colour of the band on its left
    fill: str = "FFFFFF"
    border: str = BORDER
    dashed: bool = False
    ink: str = INK
    corner: str = ""                                     # top right, e.g. a count
    w: float = 214.0
    h: float = 74.0
    group: int = 1                                       # order within a column: lower first
    priority: float = 999
    kind: str = ""                                       # what it stands for, for the reports
    technical: str = ""
    layer: int = 0
    x: float = 0.0
    y: float = 0.0


@dataclass
class Edge:
    number: int                                 # 0: no circle with a number
    source: str
    target: str
    style: str
    when: str
    points: list[tuple[float, float]]           # start, control, control, end (a cubic curve)
    arrow: list[tuple[float, float]]
    label: tuple[float, float]


@dataclass
class Diagram:
    nodes: list
    edges: list[Edge]
    width: float
    height: float
    colours: dict[str, str] = field(default_factory=dict)     # edge style -> colour
    dashed: set = field(default_factory=set)                  # edge styles drawn dashed
    legend: list[tuple[str, str, str]] = field(default_factory=list)   # (box or line, colour, label)

    def node(self, node_id: str):
        return next(n for n in self.nodes if n.id == node_id)

    def order(self) -> list:
        """The boxes from left to right, then from top to bottom."""
        return sorted(self.nodes, key=lambda n: (n.layer, n.y))


# -- layout ---------------------------------------------------------------------------------------


def arrange(nodes: list, links, style: Callable | None = None, colours: dict | None = None,
            dashed: set | None = None, legend: list | None = None, vertical: bool = False,
            gaps: tuple[float, float] | None = None) -> Diagram:
    """Place *nodes*, whose ``layer`` is set, and route the *links* between them (each with ``source``,
    ``target``, ``number`` and ``when``). *style* gives the style of a link from the link and its target
    box (by default its ``style``). *vertical*: the layers are rows, from top to bottom, instead of
    columns. *gaps*: between two layers, and between two boxes of a layer."""
    extras = {"colours": colours or {}, "dashed": dashed or set(), "legend": legend or []}
    if not nodes:
        return Diagram([], [], 0.0, 0.0, **extras)
    by_id = {node.id: node for node in nodes}
    links = [link for link in links if link.source in by_id and link.target in by_id]
    if vertical:                 # laid out as columns, then turned: rows of the same boxes
        for node in nodes:
            node.w, node.h = node.h, node.w
    _place(nodes, links, by_id, *(gaps or (GAP_X, GAP_Y)))
    edges = _route(links, by_id, nodes, style or (lambda link, target: link.style))
    diagram = _frame(nodes, edges)
    if vertical:
        _transpose(diagram)
    diagram.colours, diagram.dashed, diagram.legend = extras["colours"], extras["dashed"], extras["legend"]
    return diagram


def _transpose(diagram: Diagram) -> None:
    """The diagram mirrored on its diagonal: columns become rows."""
    for node in diagram.nodes:
        node.x, node.y, node.w, node.h = node.y, node.x, node.h, node.w
    for edge in diagram.edges:
        edge.points = [(y, x) for x, y in edge.points]
        edge.arrow = [(y, x) for x, y in edge.arrow]
        edge.label = (edge.label[1], edge.label[0])
    diagram.width, diagram.height = diagram.height, diagram.width


def _place(nodes: list, links, by_id: dict, gap_x: float = GAP_X, gap_y: float = GAP_Y) -> None:
    layers: dict[int, list] = {}
    for node in nodes:
        layers.setdefault(node.layer, []).append(node)
    for group in layers.values():
        group.sort(key=lambda n: (n.group, n.priority, n.label.lower()))
    place = {n.id: i for group in layers.values() for i, n in enumerate(group)}
    neighbours: dict[str, list[str]] = {}
    for link in links:
        neighbours.setdefault(link.target, []).append(link.source)
        neighbours.setdefault(link.source, []).append(link.target)
    for _ in range(2):           # fewer crossings: each box near the average place of its neighbours
        for index in sorted(layers):
            group = layers[index]
            if len(group) < 2:
                continue

            def centre(node, group=group) -> tuple:
                near = [place[n] for n in neighbours.get(node.id, []) if by_id[n].layer != node.layer]
                score = sum(near) / len(near) if near else place[node.id]
                return (node.group, score, node.priority)

            group.sort(key=centre)
            for i, node in enumerate(group):
                place[node.id] = i
    tallest = max(sum(n.h for n in group) + gap_y * (len(group) - 1) for group in layers.values())
    x = 0.0
    for index in sorted(layers):
        group = layers[index]
        height = sum(n.h for n in group) + gap_y * (len(group) - 1)
        y = (tallest - height) / 2
        width = max(n.w for n in group)
        for node in group:
            node.x, node.y = x + (width - node.w) / 2, y
            y += node.h + gap_y
        x += width + gap_x


def bezier(points, t: float) -> tuple[float, float]:
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
    u = 1 - t
    return (u ** 3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * x3,
            u ** 3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y3)


def _arrow(points) -> list[tuple[float, float]]:
    (x2, y2), (x3, y3) = points[2], points[3]
    if (x2, y2) == (x3, y3):
        x2, y2 = points[1]
    length = math.hypot(x3 - x2, y3 - y2) or 1.0
    ux, uy = (x3 - x2) / length, (y3 - y2) / length
    size, half = 9.0, 4.2
    bx, by = x3 - ux * size, y3 - uy * size
    return [(x3, y3), (bx - uy * half, by + ux * half), (bx + uy * half, by - ux * half)]


def _route(links, by_id: dict, nodes: list, style: Callable) -> list[Edge]:
    pairs = {(t.source, t.target) for t in links}
    over = sorted((t for t in links if by_id[t.target].layer > by_id[t.source].layer + 1),
                  key=lambda t: by_id[t.target].layer - by_id[t.source].layer)
    under = sorted((t for t in links if by_id[t.target].layer < by_id[t.source].layer - 1),
                   key=lambda t: by_id[t.source].layer - by_id[t.target].layer)
    slots = {id(t): i for i, t in enumerate(over)} | {id(t): i for i, t in enumerate(under)}
    over_ids, under_ids = {id(t) for t in over}, {id(t) for t in under}
    side: dict[int, int] = {}
    edges = []
    for t in links:
        a, b = by_id[t.source], by_id[t.target]
        both = (t.target, t.source) in pairs
        span = b.layer - a.layer
        if id(t) in over_ids:
            points = _over(a, b, nodes, slots[id(t)])
        elif id(t) in under_ids:
            points = _under(a, b, nodes, slots[id(t)])
        elif span == 1:              # with an arrow back between the same boxes, the two run side by side
            shift = -10 if both else 0
            start, end = (a.x + a.w, a.y + a.h / 2 + shift), (b.x, b.y + b.h / 2 + shift)
            middle = (end[0] - start[0]) / 2
            points = [start, (start[0] + middle, start[1]), (end[0] - middle, end[1]), end]
        elif span == -1:
            shift = 10 if both else 0
            start, end = (a.x, a.y + a.h / 2 + shift), (b.x + b.w, b.y + b.h / 2 + shift)
            middle = (start[0] - end[0]) / 2
            points = [start, (start[0] - middle, start[1]), (end[0] + middle, end[1]), end]
        else:                    # same column: around the right side, or the left one for the way back
            left = both and a.y > b.y
            count = side.setdefault(a.layer * 2 + left, 0)
            side[a.layer * 2 + left] = count + 1
            bulge = (46 + 14 * count) * (-1 if left else 1)
            x0 = a.x if left else a.x + a.w
            x1 = b.x if left else b.x + b.w
            start, end = (x0, a.y + a.h * 0.62), (x1, b.y + b.h * 0.38)
            points = [start, (x0 + bulge, start[1]), (x1 + bulge, end[1]), end]
        edges.append(Edge(t.number, t.source, t.target, style(t, b), t.when, points, _arrow(points),
                          bezier(points, 0.5)))
    # Arrows leaving the same box start together: their numbers are spread along them, so as not to overlap.
    fans: dict[str, list[Edge]] = {}
    for edge in edges:
        if edge.number:
            fans.setdefault(edge.source, []).append(edge)
    for fan in fans.values():
        if len(fan) > 1:
            fan.sort(key=lambda e: by_id[e.target].y)
            for rank, edge in enumerate(fan):
                edge.label = bezier(edge.points, 0.3 + 0.4 * rank / (len(fan) - 1))
    _spread_labels(edges, nodes)
    return edges


LABEL_GAP = 23.0            # between the centres of two numbers: circles of radius 10 at most do not touch
LABEL_TRIES = (0.5, 0.4, 0.6, 0.3, 0.7, 0.45, 0.55, 0.35, 0.65, 0.25, 0.75, 0.2, 0.8)


def _spread_labels(edges: list[Edge], nodes: list) -> None:
    """A number on top of another one moves along its arrow to the first free place, off the boxes; where
    there is none, to the place farthest from the others."""
    placed: list[tuple[float, float]] = []

    def room(point) -> float:
        return min((math.dist(point, other) for other in placed), default=math.inf)

    def on_a_box(point) -> bool:
        x, y = point
        return any(n.x - 10 < x < n.x + n.w + 10 and n.y - 10 < y < n.y + n.h + 10 for n in nodes)

    for edge in sorted((e for e in edges if e.number), key=lambda e: e.number):
        if room(edge.label) < LABEL_GAP:
            tries = [p for p in (bezier(edge.points, t) for t in LABEL_TRIES) if not on_a_box(p)]
            free = [p for p in tries if room(p) >= LABEL_GAP]
            if free or tries:
                edge.label = free[0] if free else max(tries, key=room)
        placed.append(edge.label)


def _apex_control(apex: float, y0: float, y3: float) -> float:
    """The y of both control points of a cubic curve whose middle is at *apex*."""
    return (apex - (y0 + y3) / 8) / 0.75


def _outermost(node, nodes: list, top: bool) -> bool:
    """No other box above (*top*) or below the node in its column."""
    return not any(n.layer == node.layer and n is not node and (n.y < node.y if top else n.y > node.y)
                   for n in nodes)


def _arc(a, b, nodes: list, height: float, top: bool) -> list:
    """A curve from *a* to *b* over (*top*) or under the boxes, at *height*. It leaves and enters a box by
    its top (or bottom) when no other box of its column is in the way, otherwise by its side."""
    forward = b.layer > a.layer
    edge_y = (lambda n: n.y) if top else (lambda n: n.y + n.h)
    if _outermost(a, nodes, top):
        start = (a.x + a.w * (0.72 if forward else 0.3), edge_y(a))
        first = start[0]
    else:
        start = (a.x + a.w if forward else a.x, a.y + a.h / 2)
        first = start[0] + (40 if forward else -40)
    if _outermost(b, nodes, top):
        end = (b.x + b.w * (0.28 if forward else 0.7), edge_y(b))
        last = end[0]
    else:
        end = (b.x if forward else b.x + b.w, b.y + b.h / 2)
        last = end[0] + (-40 if forward else 40)
    control = _apex_control(height, start[1], end[1])
    return [start, (first, control), (last, control), end]


def _over(a, b, nodes: list, slot: int) -> list:
    low, high = sorted((a.layer, b.layer))
    top = min(n.y for n in nodes if low <= n.layer <= high) - 26 - 18 * slot
    return _arc(a, b, nodes, top, True)


def _under(a, b, nodes: list, slot: int) -> list:
    low, high = sorted((a.layer, b.layer))
    bottom = max(n.y + n.h for n in nodes if low <= n.layer <= high) + 26 + 18 * slot
    return _arc(a, b, nodes, bottom, False)


def _frame(nodes: list, edges: list[Edge]) -> Diagram:
    """Everything moved so that the drawing starts at the margin; the size of the drawing."""
    xs = [n.x for n in nodes] + [n.x + n.w for n in nodes]
    ys = [n.y for n in nodes] + [n.y + n.h for n in nodes]
    for edge in edges:
        curve = [bezier(edge.points, i / 16) for i in range(17)]
        xs += [x for x, _ in curve] + [edge.label[0] - 10, edge.label[0] + 10]
        ys += [y for _, y in curve] + [edge.label[1] - 10, edge.label[1] + 10]
    dx, dy = MARGIN - min(xs), MARGIN - min(ys)
    for node in nodes:
        node.x, node.y = round(node.x + dx, 1), round(node.y + dy, 1)
    for edge in edges:
        edge.points = [(round(x + dx, 1), round(y + dy, 1)) for x, y in edge.points]
        edge.arrow = [(round(x + dx, 1), round(y + dy, 1)) for x, y in edge.arrow]
        edge.label = (round(edge.label[0] + dx, 1), round(edge.label[1] + dy, 1))
    return Diagram(nodes, sorted(edges, key=lambda e: e.number), round(max(xs) - min(xs) + 2 * MARGIN, 1),
                   round(max(ys) - min(ys) + 2 * MARGIN, 1))


def path_data(edge: Edge) -> str:
    """The SVG ``d`` of an edge."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = edge.points
    return f"M{x0:g},{y0:g} C{x1:g},{y1:g} {x2:g},{y2:g} {x3:g},{y3:g}"


def svg_points(points) -> str:
    return " ".join(f"{x:g},{y:g}" for x, y in points)


# -- painting -------------------------------------------------------------------------------------


def fit(text: str, font: str, size: float, width: float) -> str:
    """*text*, cut with an ellipsis to fit *width* points."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    if stringWidth(text, font, size) <= width:
        return text
    while text and stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text + "…"


def _legend_rows(legend: list, width: float) -> list[list[tuple[float, str, str, str]]]:
    """The legend in rows that fit *width*: ``(x, shape, colour, label)``."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    rows: list[list] = [[]]
    x = 0.0
    for shape, colour, label in legend:
        size = 15 + stringWidth(label, "Helvetica", LEGEND_SIZE) + 16
        if rows[-1] and x + size > width:
            rows.append([])
            x = 0.0
        rows[-1].append((x, shape, colour, label))
        x += size
    return rows if legend else []


def picture_size(diagram: Diagram) -> tuple[float, float]:
    """The size of the diagram with its legend below it."""
    width = max(diagram.width, 300.0)
    rows = _legend_rows(diagram.legend, width - 2 * MARGIN)
    return width, diagram.height + len(rows) * LEGEND_ROW + (6 if rows else 0)


def paint(diagram: Diagram, painter) -> None:
    """Draw the diagram and its legend with *painter*: ``rect``, ``curve``, ``polygon``, ``circle`` and
    ``text``, in points, the y axis pointing down (see :class:`isc_reporter.emf.Canvas`)."""
    for edge in diagram.edges:
        line = diagram.colours.get(edge.style, MUTED)
        painter.curve(edge.points, line, 1.3, (4, 3) if edge.style in diagram.dashed else ())
        painter.polygon(edge.arrow, line)
    for node in diagram.nodes:
        dash = (4, 3) if node.dashed else ()
        painter.rect(node.x, node.y, node.w, node.h, node.fill, node.border, 0.8, dash, radius=6)
        painter.rect(node.x, node.y, 5, node.h, node.band)
        room = node.w - 20 - (46 if node.corner else 0)
        painter.text(node.x + 12, node.y + 16, fit(node.label, "Helvetica-Bold", 9.5, room), 9.5, node.ink,
                     True)
        if node.corner:
            painter.text(node.x + node.w - 8, node.y + 15, node.corner, 7.5, "607D8B", anchor="end")
        for index, text in enumerate(node.lines):
            if 30 + 13 * index > node.h - 5:
                break
            painter.text(node.x + 12, node.y + 30 + 13 * index, fit(text, "Helvetica", 7.5, node.w - 20), 7.5,
                         MUTED)
    for edge in diagram.edges:
        if not edge.number:
            continue
        x, y = edge.label
        line = diagram.colours.get(edge.style, MUTED)
        painter.circle(x, y, 8, "FFFFFF", line, 1.2)
        painter.text(x, y + 2.6, str(edge.number), 7.5, line, True, "middle")
    width, _ = picture_size(diagram)
    for row, items in enumerate(_legend_rows(diagram.legend, width - 2 * MARGIN)):
        y = diagram.height + row * LEGEND_ROW
        for x, shape, colour, label in items:
            if shape == "box":
                painter.rect(MARGIN + x, y, 9, 9, colour)
            else:
                painter.curve([(MARGIN + x - 2, y + 4.5)] * 2 + [(MARGIN + x + 12, y + 4.5)] * 2, colour, 1.6,
                              (3, 2) if shape == "dashed" else ())
            painter.text(MARGIN + x + 15, y + 8, label, LEGEND_SIZE, MUTED)


class _PdfPainter:
    """Paints into a reportlab group, whose y axis points up."""

    def __init__(self, group, top: float):
        self.group, self.top = group, top

    @staticmethod
    def _colour(value: str | None):
        from reportlab.lib import colors

        return colors.HexColor("#" + value) if value else None

    def rect(self, x, y, w, h, fill=None, line=None, width=1.0, dash=(), radius=0.0):
        from reportlab.graphics.shapes import Rect

        shape = Rect(x, self.top - y - h, w, h, rx=radius, ry=radius, fillColor=self._colour(fill),
                     strokeColor=self._colour(line), strokeWidth=width)
        if dash:
            shape.strokeDashArray = list(dash)
        self.group.add(shape)

    def curve(self, points, line, width=1.0, dash=()):
        from reportlab.graphics.shapes import Path

        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
        path = Path(strokeColor=self._colour(line), strokeWidth=width, fillColor=None)
        if dash:
            path.strokeDashArray = list(dash)
        path.moveTo(x0, self.top - y0)
        path.curveTo(x1, self.top - y1, x2, self.top - y2, x3, self.top - y3)
        self.group.add(path)

    def polygon(self, points, fill):
        from reportlab.graphics.shapes import Polygon

        flat = [v for x, y in points for v in (x, self.top - y)]
        self.group.add(Polygon(flat, fillColor=self._colour(fill), strokeColor=None))

    def circle(self, x, y, radius, fill=None, line=None, width=1.0):
        from reportlab.graphics.shapes import Circle

        self.group.add(Circle(x, self.top - y, radius, fillColor=self._colour(fill),
                              strokeColor=self._colour(line), strokeWidth=width))

    def text(self, x, y, text, size, colour, bold=False, anchor="start"):
        from reportlab.graphics.shapes import String

        self.group.add(String(x, self.top - y, text, fontName="Helvetica-Bold" if bold else "Helvetica",
                              fontSize=size, fillColor=self._colour(colour), textAnchor=anchor))


def drawing(diagram: Diagram, width: float, max_height: float):
    """The diagram and its legend as a reportlab drawing, at most *width* x *max_height* points."""
    from reportlab.graphics.shapes import Drawing, Group

    full_width, full_height = picture_size(diagram)
    scale = min(1.0, width / full_width, max_height / full_height)
    out = Drawing(full_width * scale, full_height * scale)
    group = Group()
    group.scale(scale, scale)
    paint(diagram, _PdfPainter(group, full_height))
    out.add(group)
    return out


def picture(diagram: Diagram) -> bytes:
    """The diagram and its legend as an EMF picture (a vector image for Word)."""
    from isc_reporter.emf import Canvas

    width, height = picture_size(diagram)
    canvas = Canvas(width, height)
    canvas.rect(0, 0, width, height, "FFFFFF")
    paint(diagram, canvas)
    return canvas.to_bytes()


def svg_data(diagram: Diagram) -> dict:
    """The diagram as plain data for the HTML pages, which draw it as SVG."""
    return {"width": diagram.width, "height": diagram.height,
            "nodes": [{"id": n.id, "label": n.label, "technical": n.technical, "lines": n.lines,
                       "kind": n.kind, "band": n.band, "fill": n.fill, "border": n.border,
                       "dashed": n.dashed, "ink": n.ink, "corner": n.corner, "x": n.x, "y": n.y, "w": n.w,
                       "h": n.h} for n in diagram.nodes],
            "edges": [{"n": e.number, "from": e.source, "to": e.target, "style": e.style, "when": e.when,
                       "colour": diagram.colours.get(e.style, MUTED), "dashed": e.style in diagram.dashed,
                       "d": path_data(e), "arrow": svg_points(e.arrow), "lx": e.label[0], "ly": e.label[1]}
                      for e in diagram.edges],
            "legend": [{"shape": shape, "colour": colour, "label": label}
                       for shape, colour, label in diagram.legend]}

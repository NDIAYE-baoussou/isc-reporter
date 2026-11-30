"""The map of the lifecycle states of an identity profile: one box per state, one arrow per transition,
numbered, with the condition of each transition in the table beside it.

The layout is computed once (see :mod:`isc_reporter.diagram`) and drawn in the PDF, in Word and in the
HTML page; in the workbook, the map is a matrix of the states, each cell holding the transition from the
state of its line to the state of its column.

States are placed from left to right by the identity state they give (none, active, inactive for a short
time, inactive for a long time), then what the mapping gives that is not a state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from isc_reporter.diagram import Diagram, Edge, arrange, drawing, path_data, picture, picture_size  # noqa: F401
from isc_reporter.lifecycle_model import TIME

StateMap, MapEdge = Diagram, Edge
W, H = 214.0, 74.0                         # a state box
HUB_W, HUB_H = 130.0, 40.0                 # the "any state" box
STATE, DISABLED, GHOST, HUB = "state", "disabled", "ghost", "hub"
#: Rank (column order) and colour of each identity state.
IDENTITY_STATES = {"": (0, "90A4AE", "No identity state"), "ACTIVE": (1, "43A047", "Active"),
                   "INACTIVE_SHORT_TERM": (2, "FB8C00", "Inactive, short term"),
                   "INACTIVE_LONG_TERM": (3, "E53935", "Inactive, long term")}
GHOST_COLOUR, HUB_COLOUR = "D81B60", "546E7A"
EDGE_COLOURS = {"time": "1E88E5", "data": "455A64", "both": "6A1B9A", "ghost": GHOST_COLOUR}
GROUPS = {HUB: 0, STATE: 1, DISABLED: 2, GHOST: 3}


@dataclass
class MapNode:
    """A box of the map: a lifecycle state, a value that is not one, or "any other state"."""

    id: str
    label: str
    technical: str = ""
    lines: list[str] = field(default_factory=list)      # below the label
    kind: str = STATE
    identity_state: str = ""
    corner: str = ""                                     # top right: the number of identities
    priority: float = 999
    x: float = 0.0
    y: float = 0.0
    layer: int = 0

    @property
    def w(self) -> float:
        return HUB_W if self.kind == HUB else W

    @property
    def h(self) -> float:
        return HUB_H if self.kind == HUB else H

    @property
    def band(self) -> str:
        if self.kind == GHOST:
            return GHOST_COLOUR
        if self.kind == HUB:
            return HUB_COLOUR
        return IDENTITY_STATES.get(self.identity_state, IDENTITY_STATES[""])[1]

    @property
    def rank(self) -> int:
        if self.kind == HUB:
            return -1
        if self.kind == GHOST:
            return 9
        return IDENTITY_STATES.get(self.identity_state, IDENTITY_STATES[""])[0]

    @property
    def group(self) -> int:
        return GROUPS[self.kind]

    @property
    def fill(self) -> str:
        return "FCE4EC" if self.kind == GHOST else "F5F7FA" if self.kind == DISABLED else "FFFFFF"

    @property
    def border(self) -> str:
        return GHOST_COLOUR if self.kind == GHOST else "B0BEC5"

    @property
    def dashed(self) -> bool:
        return self.kind in (DISABLED, GHOST)

    @property
    def ink(self) -> str:
        return "78909C" if self.kind == DISABLED else "263238"


def edge_style(kinds: set, target: MapNode) -> str:
    if target.kind == GHOST:
        return "ghost"
    if kinds == {TIME}:
        return "time"
    return "both" if TIME in kinds else "data"


def legend() -> list[tuple[str, str, str]]:
    """``(shape, colour, label)`` of what the colours of the map mean."""
    items = [("box", colour, label) for _, colour, label in sorted(IDENTITY_STATES.values())]
    items.append(("box", GHOST_COLOUR, "Not a state of the profile"))
    items += [("line", EDGE_COLOURS[style], label) for style, label in (
        ("time", "When a date is reached"), ("data", "When source data changes"), ("both", "Either"))]
    return items


# -- layout ---------------------------------------------------------------------------------------


def layout(nodes: list[MapNode], transitions) -> StateMap:
    """Place *nodes* and route the *transitions* (each with ``source``, ``target``, ``kinds``, ``number``
    and ``when``) between them."""
    by_id = {node.id: node for node in nodes}
    links = [t for t in transitions if t.source in by_id and t.target in by_id]
    if nodes:
        _layers(nodes, links, by_id)
    return arrange(nodes, links, lambda t, target: edge_style(t.kinds, target), EDGE_COLOURS, {"ghost"},
                   legend())


def _layers(nodes: list[MapNode], links, by_id: dict[str, MapNode]) -> None:
    ranks = sorted({node.rank for node in nodes})
    live = {node.rank for node in nodes if node.kind in (STATE, DISABLED)}
    if len(live) > 1:
        for node in nodes:
            node.layer = ranks.index(node.rank)
        return
    # One identity state for all: follow the transitions instead, time first, then by priority.
    forward = [(t.source, t.target) for t in links if TIME in t.kinds]
    forward += [(t.source, t.target) for t in links if TIME not in t.kinds
                and (by_id[t.source].rank, by_id[t.source].priority) < (by_id[t.target].rank,
                                                                         by_id[t.target].priority)]
    order = sorted(nodes, key=lambda n: (n.rank, n.priority, n.label.lower()))
    position = {node.id: index for index, node in enumerate(order)}
    acyclic = [(a, b) for a, b in dict.fromkeys(forward) if a != b and (
        position[a] < position[b] or by_id[a].kind == HUB)]
    layer = {node.id: (0 if node.kind != GHOST else 1) for node in nodes}
    for _ in range(len(nodes)):
        changed = False
        for a, b in acyclic:
            if layer[b] < layer[a] + 1:
                layer[b], changed = layer[a] + 1, True
        if not changed:
            break
    ghosts = [node for node in nodes if node.kind == GHOST]
    last = max([layer[n.id] for n in nodes if n.kind != GHOST], default=0)
    for node in ghosts:
        layer[node.id] = max(layer[node.id], last + 1)
    used = sorted(set(layer.values()))
    for node in nodes:
        node.layer = used.index(layer[node.id])


# -- Excel ----------------------------------------------------------------------------------------

MATRIX_FILLS = {"time": "DDEBF7", "data": "ECEFF1", "both": "E8DAF5", "ghost": "FCE4EC"}


@dataclass
class Matrix:
    """What the workbook map of one profile shows."""

    title: str
    explanation: str
    nodes: list[MapNode]                      # in the order of the map
    transitions: list                         # numbered, with source, target, kinds, when
    notes: list[str] = field(default_factory=list)


def write_matrix_sheet(book, sheet, matrices: list[Matrix]) -> None:
    """One block per profile: the states in lines (from) and columns (to), each cell the transition from
    the state of its line to the state of its column, coloured by what makes it."""
    def cell(**props):
        return book.add_format({"text_wrap": True, "valign": "top", "border": 1, "border_color": "#CFD8DC",
                                **props})

    bold = book.add_format({"bold": True, "font_size": 14, "font_color": "#263238"})
    grey = book.add_format({"italic": True, "font_color": "#607D8B", "text_wrap": True, "valign": "top"})
    header = cell(bold=True, font_color="#FFFFFF", bg_color="#263238")
    corner = cell(italic=True, font_color="#FFFFFF", bg_color="#455A64")
    diagonal = cell(bg_color="#F5F7FA", font_color="#B0BEC5", align="center", valign="vcenter")
    empty = book.add_format({"border": 1, "border_color": "#ECEFF1"})
    cells = {style: cell(bg_color="#" + fill, font_size=9) for style, fill in MATRIX_FILLS.items()}
    names = {code: cell(bold=True, left=5, left_color="#" + fill)
             for code, (_, fill, _) in IDENTITY_STATES.items()}
    names[GHOST] = cell(bold=True, italic=True, left=5, left_color="#" + GHOST_COLOUR, font_color="#AD1457")
    names[HUB] = cell(bold=True, italic=True, left=5, left_color="#" + HUB_COLOUR)
    widest = max([len([n for n in m.nodes if n.kind != HUB]) for m in matrices] + [1])
    sheet.set_column(0, 0, 26)
    sheet.set_column(1, widest, 30)
    sheet.hide_gridlines(2)
    row = 0
    legend = ("Each cell: the transition from the state of the line to the state of the column, with its "
              "number on the map. Blue: when a date is reached. Grey: when source data changes. Purple: "
              "either. Red: the mapping gives a value that is not a state of the profile.")
    sheet.merge_range(row, 0, row, max(widest, 3), legend, grey)
    sheet.set_row(row, 32)
    row += 2
    for matrix in matrices:
        targets = [n for n in matrix.nodes if n.kind != HUB]
        sources = matrix.nodes
        sheet.write(row, 0, matrix.title, bold)
        row += 1
        if matrix.explanation:
            sheet.merge_range(row, 0, row, max(len(targets), 3), matrix.explanation, grey)
            sheet.set_row(row, 30)
            row += 1
        for note in matrix.notes:
            sheet.merge_range(row, 0, row, max(len(targets), 3), note, grey)
            row += 1
        if not targets:
            row += 2
            continue
        sheet.write(row, 0, "From \\ to", corner)
        for column, node in enumerate(targets, start=1):
            sheet.write(row, column, _name(node), header)
        sheet.set_row(row, 30)
        row += 1
        found = {(t.source, t.target): t for t in matrix.transitions}
        for source in sources:
            if source.kind == HUB and not any(t.source == source.id for t in matrix.transitions):
                continue
            kind = source.kind if source.kind in (GHOST, HUB) else source.identity_state
            style = names.get(kind, names[""])
            sheet.write(row, 0, _name(source), style)
            lines = 1
            for column, target in enumerate(targets, start=1):
                transition = found.get((source.id, target.id))
                if source.id == target.id:
                    sheet.write(row, column, "—", diagonal)
                elif transition is None:
                    sheet.write_blank(row, column, None, empty)
                else:
                    text = f"#{transition.number}  {transition.driven_by}: {transition.when}"
                    sheet.write(row, column, text, cells[edge_style(transition.kinds, target)])
                    lines = max(lines, math.ceil(len(text) / 34))
            sheet.set_row(row, min(15 * max(lines, 2), 150))
            row += 1
        row += 2


def _name(node: MapNode) -> str:
    if node.kind == HUB or not node.technical or node.technical == node.label:
        return node.label
    return f"{node.label}\n{node.technical}"

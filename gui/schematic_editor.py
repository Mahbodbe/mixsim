"""MixSim Schematic Editor with workspace and project management.

Matches the C++ SchematicDocument JSON schema (`src/core/model/schematic_document.hpp`)
and runs `mixsim-cli` asynchronously to compile, simulate, and refresh the Waveform Analyzer.
"""

from __future__ import annotations

import copy
import heapq
import json
import math
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PyQt6 import sip
from PyQt6.QtCore import (
    QEasingCurve,
    QLineF,
    QPointF,
    QProcess,
    QProcessEnvironment,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QPolygonF,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTransform,
    QUndoCommand,
    QUndoGroup,
    QUndoStack,
)
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStatusBar,
    QStyle,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

_GUI_DIR = Path(__file__).resolve().parent
if str(_GUI_DIR) not in sys.path:
    sys.path.insert(0, str(_GUI_DIR))

from generic_library import CATEGORY_ORDER, load_builtin_catalog  # noqa: E402
from preferences import MixSimPreferences, PreferencesDialog, load_preferences  # noqa: E402
from symbol_editor import draw_symbol_primitives, symbol_primitives_bounds  # noqa: E402
from waveform_viewer import DARK_STYLESHEET  # noqa: E402
from workspace import (  # noqa: E402
    WORKSPACE_FILE,
    WORKSPACE_FILE_V2,
    Workspace,
    create_workspace,
    init_workspace,
    open_workspace,
    set_window_app_id,
)

ROOT = _GUI_DIR.parent
_CLI_NAME = "mixsim-cli.exe" if sys.platform == "win32" else "mixsim-cli"
CLI_EXE = next(
    (p for p in (ROOT / "bin" / _CLI_NAME, ROOT / "build" / _CLI_NAME) if p.exists()),
    ROOT / "build" / _CLI_NAME,
)

GRID = 10
BG_CANVAS = QColor("#0e1116")
GRID_MINOR = QColor("#18202c")
GRID_MAJOR = QColor("#253042")
WIRE_COLOR = QColor("#56cfe1")
WIRE_SELECTED = QColor("#ffd166")
WIRE_PREVIEW = QColor("#ffd166")
JUNCTION_COLOR = QColor("#56cfe1")
SYM_COLOR = QColor("#d9e1ec")
SYM_SELECTED = QColor("#ffd166")
SYM_ERROR = QColor("#ff4d6d")
SYM_GHOST = QColor(255, 209, 102, 175)
PIN_COLORS = {
    "analog": QColor("#4cc9f0"),
    "digital": QColor("#70e000"),
    "power": QColor("#f77f00"),
    "ground": QColor("#ffd166"),
}
MAX_RECENT_WORKSPACES = 8


# ---------------------------------------------------------------------------
# Geometry & Data Model (matches src/core/model/schematic_document.hpp)
# ---------------------------------------------------------------------------

def snap_pt(x: float, y: float) -> tuple[int, int]:
    return (int(round(x / GRID)) * GRID, int(round(y / GRID)) * GRID)


def point_on_segment(p: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> bool:
    dx1, dy1 = b[0] - a[0], b[1] - a[1]
    dx2, dy2 = p[0] - a[0], p[1] - a[1]
    if dx1 * dy2 != dy1 * dx2:
        return False
    return (
        min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
        and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])
    )


def point_strictly_inside(p: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> bool:
    return p != a and p != b and point_on_segment(p, a, b)


def manhattan_segments(
    start: tuple[int, int],
    end: tuple[int, int],
    horizontal_first: bool = True,
) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    if start == end:
        return []
    if start[0] == end[0] or start[1] == end[1]:
        return [(start, end)]
    elbow = (end[0], start[1]) if horizontal_first else (start[0], end[1])
    return [(start, elbow), (elbow, end)]


def _segment_hits_rect(a: tuple[int, int], b: tuple[int, int], rect: QRectF) -> bool:
    """Return True if an orthogonal segment strictly passes through a component body rect."""
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    # Strict interior overlap so wires starting/ending at border pins remain valid.
    return x1 > rect.left() and x0 < rect.right() and y1 > rect.top() and y0 < rect.bottom()


def _path_clear(
    segs: list[tuple[tuple[int, int], tuple[int, int]]],
    obstacles: list[QRectF],
) -> bool:
    return all(not _segment_hits_rect(a, b, r) for a, b in segs for r in obstacles)


def route_wire_avoiding_components(
    start: tuple[int, int],
    end: tuple[int, int],
    obstacles: list[QRectF],
    horizontal_first: bool = True,
) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Route an orthogonal wire between start and end while avoiding component body rects."""
    if start == end:
        return []
    direct = manhattan_segments(start, end, horizontal_first)
    if not obstacles or _path_clear(direct, obstacles):
        return direct
    alt = manhattan_segments(start, end, not horizontal_first)
    if _path_clear(alt, obstacles):
        return alt

    # Sparse Hanan-grid A* with bend penalty for clean minimal-bend detours.
    pad = GRID
    xs_set = {start[0], end[0]}
    ys_set = {start[1], end[1]}
    for r in obstacles:
        lx = int(math.floor((r.left() - pad) / GRID)) * GRID
        rx = int(math.ceil((r.right() + pad) / GRID)) * GRID
        ty = int(math.floor((r.top() - pad) / GRID)) * GRID
        by = int(math.ceil((r.bottom() + pad) / GRID)) * GRID
        xs_set.update((lx, rx))
        ys_set.update((ty, by))
    xs = sorted(xs_set)
    ys = sorted(ys_set)
    xi = {v: i for i, v in enumerate(xs)}
    yi = {v: i for i, v in enumerate(ys)}
    sx, sy = xi[start[0]], yi[start[1]]
    ex, ey = xi[end[0]], yi[end[1]]

    # State: (ix, iy, dir) where dir is 0=H, 1=V
    bend_cost = GRID * 3
    pq: list[tuple[float, float, int, int, int]] = []
    start_dir = 0 if horizontal_first else 1
    best: dict[tuple[int, int, int], float] = {}
    for d in (0, 1):
        h = abs(end[0] - start[0]) + abs(end[1] - start[1])
        init_g = 0.0 if d == start_dir else 1.0
        best[(sx, sy, d)] = init_g
        heapq.heappush(pq, (init_g + h, init_g, sx, sy, d))
    prev: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    goal_state: Optional[tuple[int, int, int]] = None

    while pq:
        _f, g, cx, cy, cd = heapq.heappop(pq)
        st = (cx, cy, cd)
        if g > best.get(st, float("inf")):
            continue
        if cx == ex and cy == ey:
            goal_state = st
            break
        cur_pt = (xs[cx], ys[cy])
        for ndx, ndy, nd in ((1, 0, 0), (-1, 0, 0), (0, 1, 1), (0, -1, 1)):
            nx, ny = cx + ndx, cy + ndy
            if not (0 <= nx < len(xs) and 0 <= ny < len(ys)):
                continue
            nxt_pt = (xs[nx], ys[ny])
            if any(_segment_hits_rect(cur_pt, nxt_pt, r) for r in obstacles):
                continue
            step = abs(nxt_pt[0] - cur_pt[0]) + abs(nxt_pt[1] - cur_pt[1])
            ng = g + step + (bend_cost if nd != cd else 0.0)
            nst = (nx, ny, nd)
            if ng < best.get(nst, float("inf")):
                best[nst] = ng
                prev[nst] = st
                h = abs(end[0] - nxt_pt[0]) + abs(end[1] - nxt_pt[1])
                heapq.heappush(pq, (ng + h, ng, nx, ny, nd))

    if goal_state is None:
        return direct

    pts: list[tuple[int, int]] = []
    cur: Optional[tuple[int, int, int]] = goal_state
    while cur is not None:
        pts.append((xs[cur[0]], ys[cur[1]]))
        cur = prev.get(cur)
    pts.reverse()

    # Merge collinear consecutive segments.
    segs: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        if a == b:
            continue
        if segs and (
            (segs[-1][0][0] == segs[-1][1][0] == b[0])
            or (segs[-1][0][1] == segs[-1][1][1] == b[1])
        ):
            segs[-1] = (segs[-1][0], b)
        else:
            segs.append((a, b))
    return segs


def compute_wire_crossings(
    wires: list[WireDef],
    junction_set: set[tuple[int, int]],
) -> dict[str, list[float]]:
    """Return map {horiz_wire_id: [cross_x, ...]} for non-connected H x V wire crossings."""
    horiz = [w for w in wires if w.start[1] == w.end[1] and w.start[0] != w.end[0]]
    vert = [w for w in wires if w.start[0] == w.end[0] and w.start[1] != w.end[1]]
    result: dict[str, list[float]] = {}
    for wh in horiz:
        hy = wh.start[1]
        hx0, hx1 = min(wh.start[0], wh.end[0]), max(wh.start[0], wh.end[0])
        for wv in vert:
            vx = wv.start[0]
            vy0, vy1 = min(wv.start[1], wv.end[1]), max(wv.start[1], wv.end[1])
            if hx0 < vx < hx1 and vy0 < hy < vy1 and (vx, hy) not in junction_set:
                result.setdefault(wh.id, []).append(float(vx))
    return result


_SCHEMATIC_CLIPBOARD: Optional[dict] = None


def transform_local_pt(
    lx: float, ly: float, rotation_deg: int = 0, mirrored: bool = False
) -> tuple[float, float]:
    if mirrored:
        lx = -lx
    rot = ((rotation_deg % 360) + 360) % 360
    if rot == 90:
        return (-ly, lx)
    if rot == 180:
        return (-lx, -ly)
    if rot == 270:
        return (ly, -lx)
    return (lx, ly)


@dataclass
class PinDef:
    id: str
    name: str
    local_pos: tuple[int, int] = (0, 0)
    domain: str = "analog"
    direction: str = "passive"
    bit_width: int = 1

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "local_pos": {"x": self.local_pos[0], "y": self.local_pos[1]},
            "domain": self.domain,
            "direction": self.direction,
            "bit_width": self.bit_width,
        }

    @staticmethod
    def from_dict(d: dict) -> PinDef:
        lp = d.get("local_pos", {})
        return PinDef(
            id=d.get("id", ""),
            name=d.get("name", ""),
            local_pos=(int(lp.get("x", 0)), int(lp.get("y", 0))),
            domain=d.get("domain", "analog"),
            direction=d.get("direction", "passive"),
            bit_width=int(d.get("bit_width", 1)),
        )


@dataclass
class SymbolDef:
    id: str
    name: str
    spice_prefix: str
    pins: list[PinDef] = field(default_factory=list)
    custom_def: Optional[dict] = None

    def to_dict(self) -> dict:
        d = {
            "id": self.id,
            "name": self.name,
            "spice_prefix": self.spice_prefix,
            "pins": [p.to_dict() for p in self.pins],
        }
        if self.custom_def is not None:
            d["custom_def"] = {k: v for k, v in self.custom_def.items() if not str(k).startswith("_")}
        return d

    @staticmethod
    def from_dict(d: dict) -> SymbolDef:
        cdef = d.get("custom_def")
        return SymbolDef(
            id=d.get("id", ""),
            name=d.get("name", ""),
            spice_prefix=d.get("spice_prefix", ""),
            pins=[PinDef.from_dict(p) for p in d.get("pins", [])],
            custom_def=dict(cdef) if isinstance(cdef, dict) else None,
        )


def symbol_def_from_custom_json(raw: dict) -> SymbolDef:
    """Convert a v1 symbol.schema.json dictionary into a schematic SymbolDef."""
    pins: list[PinDef] = []
    for p in raw.get("pins", []):
        dom = str(p.get("domain", "analog"))
        direction = str(p.get("direction", "passive"))
        if direction == "power":
            dom = "power"
            direction = "passive"
        pins.append(PinDef(
            id=str(p.get("id", "")),
            name=str(p.get("name", p.get("id", ""))),
            local_pos=(int(p.get("x", 0)), int(p.get("y", 0))),
            domain=dom,
            direction=direction,
            bit_width=max(1, int(p.get("width", 1))),
        ))
    prefix = str(raw.get("ref_prefix", "U"))
    backend = str(raw.get("backend", "ngspice_primitive"))
    if backend == "ngspice_subckt":
        prefix = "X"
    elif backend == "verilator_dcosim":
        prefix = "VERILOG"
    clean = {k: v for k, v in raw.items() if not str(k).startswith("_")}
    return SymbolDef(
        id=str(raw["id"]),
        name=str(raw.get("name", raw["id"])),
        spice_prefix=prefix,
        pins=pins,
        custom_def=clean,
    )


@dataclass
class ComponentDef:
    id: str
    symbol_id: str
    value: str = ""
    position: tuple[int, int] = (0, 0)
    rotation_deg: int = 0
    mirrored: bool = False
    model_name: str = ""
    model_card: str = ""
    verilog_path: str = ""
    params: dict[str, str] = field(default_factory=dict)
    pins: list[PinDef] = field(default_factory=list)
    label_offset: Optional[tuple[int, int]] = None

    def transform_local(self, lx: int, ly: int) -> tuple[int, int]:
        rx, ry = transform_local_pt(lx, ly, self.rotation_deg, self.mirrored)
        return (int(rx), int(ry))

    def pin_world_pos(self, pin: PinDef) -> tuple[int, int]:
        rx, ry = self.transform_local(pin.local_pos[0], pin.local_pos[1])
        return (self.position[0] + rx, self.position[1] + ry)

    def to_dict(self) -> dict:
        d = {
            "id": self.id,
            "symbol_id": self.symbol_id,
            "value": self.value,
            "position": {"x": self.position[0], "y": self.position[1]},
            "rotation_deg": int(self.rotation_deg),
            "mirrored": bool(self.mirrored),
            "model_name": self.model_name,
            "model_card": self.model_card,
            "verilog_path": self.verilog_path,
            "params": {k: self.params[k] for k in sorted(self.params)},
            "pins": [p.to_dict() for p in self.pins],
        }
        if self.label_offset and self.label_offset != (0, 0):
            d["label_offset"] = {"x": int(self.label_offset[0]), "y": int(self.label_offset[1])}
        return d

    @staticmethod
    def from_dict(d: dict) -> ComponentDef:
        pos = d.get("position", {})
        lo = d.get("label_offset")
        label_offset = (
            (int(lo.get("x", 0)), int(lo.get("y", 0)))
            if isinstance(lo, dict) and (int(lo.get("x", 0)), int(lo.get("y", 0))) != (0, 0)
            else None
        )
        return ComponentDef(
            id=d.get("id", ""),
            symbol_id=d.get("symbol_id", ""),
            value=d.get("value", ""),
            position=(int(pos.get("x", 0)), int(pos.get("y", 0))),
            rotation_deg=int(d.get("rotation_deg", 0)),
            mirrored=bool(d.get("mirrored", False)),
            model_name=d.get("model_name", ""),
            model_card=d.get("model_card", ""),
            verilog_path=d.get("verilog_path", ""),
            params={str(k): str(v) for k, v in d.get("params", {}).items()},
            pins=[PinDef.from_dict(p) for p in d.get("pins", [])],
            label_offset=label_offset,
        )


@dataclass
class WireDef:
    id: str
    start: tuple[int, int]
    end: tuple[int, int]
    label: str = ""
    label_offset: Optional[tuple[int, int]] = None

    def to_dict(self) -> dict:
        d = {
            "id": self.id,
            "start": {"x": self.start[0], "y": self.start[1]},
            "end": {"x": self.end[0], "y": self.end[1]},
            "label": self.label,
        }
        if self.label_offset and self.label_offset != (0, 0):
            d["label_offset"] = {"x": int(self.label_offset[0]), "y": int(self.label_offset[1])}
        return d

    @staticmethod
    def from_dict(d: dict) -> WireDef:
        s = d.get("start", {})
        e = d.get("end", {})
        lo = d.get("label_offset")
        label_offset = (
            (int(lo.get("x", 0)), int(lo.get("y", 0)))
            if isinstance(lo, dict) and (int(lo.get("x", 0)), int(lo.get("y", 0))) != (0, 0)
            else None
        )
        return WireDef(
            id=d.get("id", ""),
            start=(int(s.get("x", 0)), int(s.get("y", 0))),
            end=(int(e.get("x", 0)), int(e.get("y", 0))),
            label=d.get("label", ""),
            label_offset=label_offset,
        )


@dataclass
class DirectiveDef:
    type: str = "raw"
    tstep: float = 0.0
    tstop: float = 0.0
    tstart: float = 0.0
    tmax: float = 0.0
    sweep_type: str = ""
    points: int = 0
    fstart: float = 0.0
    fstop: float = 0.0
    dc_source: str = ""
    dc_start: float = 0.0
    dc_stop: float = 0.0
    dc_step: float = 0.0
    var_name: str = ""
    var_value: float = 0.0
    var_expr: str = ""
    raw_text: str = ""

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "tstep": self.tstep,
            "tstop": self.tstop,
            "tstart": self.tstart,
            "tmax": self.tmax,
            "sweep_type": self.sweep_type,
            "points": self.points,
            "fstart": self.fstart,
            "fstop": self.fstop,
            "dc_source": self.dc_source,
            "dc_start": self.dc_start,
            "dc_stop": self.dc_stop,
            "dc_step": self.dc_step,
            "var_name": self.var_name,
            "var_value": self.var_value,
            "var_expr": self.var_expr,
            "raw_text": self.raw_text,
        }

    @staticmethod
    def from_dict(d: dict) -> DirectiveDef:
        return DirectiveDef(
            type=d.get("type", "raw"),
            tstep=float(d.get("tstep", 0.0)),
            tstop=float(d.get("tstop", 0.0)),
            tstart=float(d.get("tstart", 0.0)),
            tmax=float(d.get("tmax", 0.0)),
            sweep_type=d.get("sweep_type", ""),
            points=int(d.get("points", 0)),
            fstart=float(d.get("fstart", 0.0)),
            fstop=float(d.get("fstop", 0.0)),
            dc_source=d.get("dc_source", ""),
            dc_start=float(d.get("dc_start", 0.0)),
            dc_stop=float(d.get("dc_stop", 0.0)),
            dc_step=float(d.get("dc_step", 0.0)),
            var_name=d.get("var_name", ""),
            var_value=float(d.get("var_value", 0.0)),
            var_expr=d.get("var_expr", ""),
            raw_text=d.get("raw_text", ""),
        )


def default_bridge_dict() -> dict:
    return {
        "vil": 0.8,
        "vih": 2.0,
        "vol": 0.0,
        "voh": 3.3,
        "t_rise": 1e-9,
        "t_fall": 1e-9,
        "r_out": 50.0,
        "rise_delay": 1e-9,
        "fall_delay": 1e-9,
    }


def builtin_symbols() -> list[SymbolDef]:
    return [
        SymbolDef("R", "Resistor", "R", [
            PinDef("1", "a", (0, 0), "analog", "passive"),
            PinDef("2", "b", (40, 0), "analog", "passive"),
        ]),
        SymbolDef("C", "Capacitor", "C", [
            PinDef("1", "a", (0, 0), "analog", "passive"),
            PinDef("2", "b", (0, 40), "analog", "passive"),
        ]),
        SymbolDef("L", "Inductor", "L", [
            PinDef("1", "a", (0, 0), "analog", "passive"),
            PinDef("2", "b", (40, 0), "analog", "passive"),
        ]),
        SymbolDef("V", "Voltage Source", "V", [
            PinDef("p", "+", (0, 0), "analog", "passive"),
            PinDef("n", "-", (0, 40), "analog", "passive"),
        ]),
        SymbolDef("I", "Current Source", "I", [
            PinDef("p", "+", (0, 0), "analog", "passive"),
            PinDef("n", "-", (0, 40), "analog", "passive"),
        ]),
        SymbolDef("D", "Diode", "D", [
            PinDef("a", "A", (0, 0), "analog", "passive"),
            PinDef("k", "K", (40, 0), "analog", "passive"),
        ]),
        SymbolDef("Q", "NPN BJT", "Q", [
            PinDef("c", "C", (30, 0), "analog", "passive"),
            PinDef("b", "B", (0, 20), "analog", "passive"),
            PinDef("e", "E", (30, 40), "analog", "passive"),
        ]),
        SymbolDef("M", "NMOS FET", "M", [
            PinDef("d", "D", (30, 0), "analog", "passive"),
            PinDef("g", "G", (0, 20), "analog", "passive"),
            PinDef("s", "S", (30, 40), "analog", "passive"),
            PinDef("b", "B", (40, 20), "analog", "passive"),
        ]),
        SymbolDef("S", "VC Switch", "S", [
            PinDef("np", "N+", (0, 10), "analog", "passive"),
            PinDef("nn", "N-", (40, 10), "analog", "passive"),
            PinDef("cp", "C+", (0, 30), "analog", "passive"),
            PinDef("cn", "C-", (40, 30), "analog", "passive"),
        ]),
        SymbolDef("E", "VCVS / Op-Amp", "E", [
            PinDef("op", "O+", (50, 20), "analog", "passive"),
            PinDef("on", "O-", (30, 40), "analog", "passive"),
            PinDef("ip", "I+", (0, 10), "analog", "passive"),
            PinDef("in", "I-", (0, 30), "analog", "passive"),
        ]),
        SymbolDef("GND", "Ground (0)", "GND", [
            PinDef("1", "gnd", (0, 0), "ground", "passive"),
        ]),
        SymbolDef("CLK", "Digital Clock", "CLK", [
            PinDef("out", "out", (0, 0), "digital", "output"),
        ]),
        SymbolDef("VERILOG", "Verilog Block", "VERILOG", [
            PinDef("in1", "clk", (0, 20), "digital", "input"),
            PinDef("out1", "q", (60, 20), "digital", "output"),
        ]),
    ]


@dataclass
class SchematicDoc:
    schema_version: int = 1
    revision: int = 0
    title: str = "Untitled Schematic"
    symbols: list[SymbolDef] = field(default_factory=builtin_symbols)
    components: list[ComponentDef] = field(default_factory=list)
    wires: list[WireDef] = field(default_factory=list)
    directives: list[DirectiveDef] = field(default_factory=lambda: [
        DirectiveDef(type="tran", tstep=5e-6, tstop=5e-3, tstart=0.0, tmax=5e-6)
    ])
    default_bridge: dict = field(default_factory=default_bridge_dict)
    digital_clock_hz: float = 0.0

    def find_symbol(self, symbol_id: str) -> Optional[SymbolDef]:
        for s in self.symbols:
            if s.id == symbol_id:
                return s
        if symbol_id.startswith("builtin:"):
            bare = symbol_id.rsplit(":", 1)[-1]
            return next((s for s in self.symbols if s.id == bare), None)
        return None

    def effective_pins(self, comp: ComponentDef) -> list[PinDef]:
        if comp.pins:
            return comp.pins
        sym = self.find_symbol(comp.symbol_id)
        return sym.pins if sym else []

    def next_comp_id(self, symbol_id: str) -> str:
        sym = self.find_symbol(symbol_id)
        if sym and sym.custom_def and sym.custom_def.get("ref_prefix"):
            prefix = str(sym.custom_def["ref_prefix"])
        else:
            prefix = "U" if symbol_id == "VERILOG" else ("G" if symbol_id == "GND" else symbol_id)
        used = {c.id for c in self.components}
        n = 1
        while f"{prefix}{n}" in used:
            n += 1
        return f"{prefix}{n}"

    def next_wire_id(self) -> str:
        used = {w.id for w in self.wires}
        n = 1
        while f"w{n}" in used:
            n += 1
        return f"w{n}"

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "revision": self.revision,
            "title": self.title,
            "symbols": [s.to_dict() for s in self.symbols],
            "components": [c.to_dict() for c in self.components],
            "wires": [w.to_dict() for w in self.wires],
            "directives": [d.to_dict() for d in self.directives],
            "default_bridge": dict(self.default_bridge),
            "digital_clock_hz": self.digital_clock_hz,
        }

    def to_json_string(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @staticmethod
    def from_json_string(text: str) -> SchematicDoc:
        raw = json.loads(text)
        syms = [SymbolDef.from_dict(s) for s in raw.get("symbols", [])] or builtin_symbols()
        br = default_bridge_dict()
        br.update(raw.get("default_bridge", {}))
        return SchematicDoc(
            schema_version=int(raw.get("schema_version", 1)),
            revision=int(raw.get("revision", 0)),
            title=raw.get("title", ""),
            symbols=syms,
            components=[ComponentDef.from_dict(c) for c in raw.get("components", [])],
            wires=[WireDef.from_dict(w) for w in raw.get("wires", [])],
            directives=[DirectiveDef.from_dict(d) for d in raw.get("directives", [])],
            default_bridge=br,
            digital_clock_hz=float(raw.get("digital_clock_hz", 0.0)),
        )


def make_rc_example() -> SchematicDoc:
    doc = SchematicDoc(title="RC Step Response (ANA-01)")
    doc.components = [
        ComponentDef(id="V1", symbol_id="V", value="PULSE(0 5 0 1n 1n 10m 20m)", position=(0, 40)),
        ComponentDef(id="R1", symbol_id="R", value="1k", position=(60, 0)),
        ComponentDef(id="C1", symbol_id="C", value="1u", position=(140, 40)),
        ComponentDef(id="G1", symbol_id="GND", value="", position=(60, 120)),
    ]
    doc.wires = [
        WireDef("w1", (0, 40), (0, 0)),
        WireDef("w2", (0, 0), (60, 0)),
        WireDef("w3", (100, 0), (140, 0), label="vout"),
        WireDef("w4", (140, 0), (140, 40)),
        WireDef("w5", (0, 80), (0, 120)),
        WireDef("w6", (0, 120), (140, 120), label="GND"),
        WireDef("w7", (140, 80), (140, 120)),
    ]
    doc.directives = [DirectiveDef(type="tran", tstep=5e-6, tstop=5e-3, tstart=0.0, tmax=5e-6)]
    return doc


def make_mixed_signal_example() -> SchematicDoc:
    doc = SchematicDoc(title="Mixed-Signal Clock + RC Filter")
    doc.components = [
        ComponentDef(id="CLK1", symbol_id="CLK", value="1Meg", position=(0, 0)),
        ComponentDef(id="R1", symbol_id="R", value="1k", position=(60, 0)),
        ComponentDef(id="C1", symbol_id="C", value="10n", position=(160, 0)),
        ComponentDef(id="G1", symbol_id="GND", value="", position=(160, 60)),
    ]
    doc.wires = [
        WireDef("w0", (0, 0), (60, 0), label="clk"),
        WireDef("w1", (100, 0), (160, 0), label="rc_out"),
        WireDef("w2", (160, 40), (160, 60), label="GND"),
    ]
    doc.directives = [DirectiveDef(type="tran", tstep=100e-9, tstop=30e-6, tstart=0.0, tmax=0.0)]
    return doc


def _junction_points_from(
    segments: list[tuple[tuple[int, int], tuple[int, int]]],
    pin_points: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    counts: dict[tuple[int, int], int] = {}
    pin_counts: dict[tuple[int, int], int] = {}
    for a, b in segments:
        counts[a] = counts.get(a, 0) + 1
        counts[b] = counts.get(b, 0) + 1
    for pt in pin_points:
        counts[pt] = counts.get(pt, 0) + 1
        pin_counts[pt] = pin_counts.get(pt, 0) + 1
    pts = list(counts.keys())
    t_junctions = {pt for a, b in segments for pt in pts if point_strictly_inside(pt, a, b)}
    return sorted(p for p, cnt in counts.items() if cnt >= 3 or p in t_junctions or pin_counts.get(p, 0) >= 2)


def find_junction_points(doc: SchematicDoc) -> list[tuple[int, int]]:
    """Return grid points needing a visual junction dot (never bare crossings)."""
    segments = [(w.start, w.end) for w in doc.wires]
    pin_points = [c.pin_world_pos(p) for c in doc.components for p in doc.effective_pins(c)]
    return _junction_points_from(segments, pin_points)


def compute_wire_net_groups(wires: list[WireDef]) -> dict[str, int]:
    """Group electrically connected wires (shared endpoints or T-junctions; never bare crossings)."""
    n = len(wires)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    by_endpoint: dict[tuple[int, int], int] = {}
    for i, w in enumerate(wires):
        for pt in (w.start, w.end):
            prev = by_endpoint.get(pt)
            if prev is not None:
                union(prev, i)
            else:
                by_endpoint[pt] = i

    for i, wi in enumerate(wires):
        for pt in (wi.start, wi.end):
            for j, wj in enumerate(wires):
                if i != j and point_strictly_inside(pt, wj.start, wj.end):
                    union(i, j)

    return {w.id: find(i) for i, w in enumerate(wires)}


def canonical_wire_labels(wires: list[WireDef]) -> dict[str, str]:
    """Return at most one visible label per connected wire net."""
    groups = compute_wire_net_groups(wires)
    seen_groups: set[int] = set()
    result: dict[str, str] = {}
    for w in wires:
        if not w.label:
            result[w.id] = ""
            continue
        gid = groups.get(w.id)
        if gid is not None and gid not in seen_groups:
            seen_groups.add(gid)
            result[w.id] = w.label
        else:
            result[w.id] = ""
    return result


def split_wires_at_point(wires: list[WireDef], pt: tuple[int, int]) -> list[WireDef]:
    """Split any horizontal/vertical wire strictly containing pt into two segments ending at pt."""
    used = {w.id for w in wires}
    idx = 1
    out: list[WireDef] = []
    for w in wires:
        if point_strictly_inside(pt, w.start, w.end):
            while f"w{idx}" in used:
                idx += 1
            new_id = f"w{idx}"
            used.add(new_id)
            d1 = abs(pt[0] - w.start[0]) + abs(pt[1] - w.start[1])
            d2 = abs(w.end[0] - pt[0]) + abs(w.end[1] - pt[1])
            if d1 >= d2:
                out.append(WireDef(w.id, w.start, pt, label=w.label, label_offset=w.label_offset))
                out.append(WireDef(new_id, pt, w.end))
            else:
                out.append(WireDef(w.id, w.start, pt))
                out.append(WireDef(new_id, pt, w.end, label=w.label, label_offset=w.label_offset))
        else:
            out.append(copy.deepcopy(w))
    return out


def normalize_wires(
    wires: list[WireDef],
    pin_points: set[tuple[int, int]],
) -> list[WireDef]:
    """Deduplicate, merge overlapping/collinear segments, and keep at most one label per net.

    Collinear straight segments touching at a plain pass-through vertex are merged into
    a single WireDef. Explicit 3+/4-way perpendicular junction vertices (shared by both
    horizontal and vertical wire endpoints) are preserved so junctions never collapse.
    """
    other: list[WireDef] = []
    horiz: dict[int, list[WireDef]] = {}
    vert: dict[int, list[WireDef]] = {}
    zero_labeled: list[WireDef] = []
    ep_counts: dict[tuple[int, int], int] = {}
    h_eps: set[tuple[int, int]] = set()
    v_eps: set[tuple[int, int]] = set()

    for w in wires:
        if w.start == w.end:
            if w.label:
                zero_labeled.append(copy.deepcopy(w))
            continue
        if w.start[1] == w.end[1]:
            horiz.setdefault(w.start[1], []).append(copy.deepcopy(w))
            h_eps.add(w.start)
            h_eps.add(w.end)
        elif w.start[0] == w.end[0]:
            vert.setdefault(w.start[0], []).append(copy.deepcopy(w))
            v_eps.add(w.start)
            v_eps.add(w.end)
        else:
            other.append(copy.deepcopy(w))
        ep_counts[w.start] = ep_counts.get(w.start, 0) + 1
        ep_counts[w.end] = ep_counts.get(w.end, 0) + 1

    split_pts = {pt for pt, cnt in ep_counts.items() if cnt >= 3 and pt in h_eps and pt in v_eps}
    # Also preserve vertices where a perpendicular wire endpoint lands strictly inside another
    # wire (so drawing R1 down to a horizontal wire and then R2 up to the same point forms a
    # true 4-way junction instead of merging R1+R2 into an unconnected crossing).
    h_segs_all = [w for w in wires if w.start != w.end and w.start[1] == w.end[1]]
    v_segs_all = [w for w in wires if w.start != w.end and w.start[0] == w.end[0]]
    for pt in v_eps:
        if any(point_strictly_inside(pt, hw.start, hw.end) for hw in h_segs_all):
            split_pts.add(pt)
    for pt in h_eps:
        if any(point_strictly_inside(pt, vw.start, vw.end) for vw in v_segs_all):
            split_pts.add(pt)

    def _merge_axis(
        groups: dict[int, list[WireDef]],
        is_horiz: bool,
    ) -> list[WireDef]:
        out: list[WireDef] = []
        for coord in sorted(groups):
            intervals: list[tuple[int, int, WireDef]] = []
            for w in groups[coord]:
                a, b = (w.start[0], w.end[0]) if is_horiz else (w.start[1], w.end[1])
                lo, hi = (a, b) if a <= b else (b, a)
                intervals.append((lo, hi, w))
            intervals.sort(key=lambda t: (t[0], -(t[1] - t[0])))

            runs: list[tuple[int, int, list[WireDef]]] = []
            for lo, hi, w in intervals:
                if runs:
                    join_pt = (lo, coord) if is_horiz else (coord, lo)
                    if lo < runs[-1][1] or (lo == runs[-1][1] and join_pt not in split_pts):
                        rlo, rhi, members = runs[-1]
                        members.append(w)
                        runs[-1] = (rlo, max(rhi, hi), members)
                        continue
                runs.append((lo, hi, [w]))

            # If an explicit junction vertex falls strictly inside a merged run, split there.
            axis_splits = sorted(
                (p[0] if is_horiz else p[1])
                for p in split_pts
                if (p[1] if is_horiz else p[0]) == coord
            )
            for rlo, rhi, members in runs:
                cuts = [rlo] + [c for c in axis_splits if rlo < c < rhi] + [rhi]
                best_m = max(
                    members,
                    key=lambda m: abs(m.end[0] - m.start[0]) + abs(m.end[1] - m.start[1]),
                )
                lbl_src = next((m for m in members if m.label), None)
                longest_i = max(range(len(cuts) - 1), key=lambda i: cuts[i + 1] - cuts[i])
                for i in range(len(cuts) - 1):
                    c0, c1 = cuts[i], cuts[i + 1]
                    s_pt = (c0, coord) if is_horiz else (coord, c0)
                    e_pt = (c1, coord) if is_horiz else (coord, c1)
                    wid = best_m.id if i == 0 else f"{best_m.id}_s{i}"
                    out.append(
                        WireDef(
                            wid,
                            s_pt,
                            e_pt,
                            label=(lbl_src.label if (lbl_src is not None and i == longest_i) else ""),
                            label_offset=(lbl_src.label_offset if (lbl_src is not None and i == longest_i) else None),
                        )
                    )
        return out

    merged = _merge_axis(horiz, True) + _merge_axis(vert, False) + other + zero_labeled

    # Deduplicate IDs globally in case a split id collides with another wire.
    all_ids: set[str] = set()
    idx = 1
    for w in merged:
        if w.id in all_ids:
            while f"w{idx}" in all_ids:
                idx += 1
            w.id = f"w{idx}"
        all_ids.add(w.id)

    # Enforce at most one label per connected wire net.
    canon = canonical_wire_labels(merged)
    for w in merged:
        if w.label and not canon.get(w.id):
            w.label = ""
            w.label_offset = None
    return merged


def _default_value(symbol_id: str) -> str:
    return {
        "R": "1k", "C": "1u", "L": "1m", "V": "5", "I": "1m", "E": "1e6", "CLK": "1Meg"
    }.get(symbol_id, "")


def _default_model_name(symbol_id: str) -> str:
    return {
        "D": "1N4148", "Q": "2N2222", "M": "2N7000", "S": "SW_IDEAL"
    }.get(symbol_id, "")


_SOURCE_PULSE_KEYS = ("v1", "v2", "td", "tr", "tf", "pw", "per")
_SOURCE_SINE_KEYS = ("vo", "va", "freq", "td", "theta")
_PARAM_SYMBOLS = {
    "R": ("Resistance", "e.g. 1k, 470, 10k"),
    "C": ("Capacitance", "e.g. 1u, 10n, 100p"),
    "L": ("Inductance", "e.g. 1m, 10u, 100n"),
    "E": ("Voltage Gain", "e.g. 1e6, 10"),
    "CLK": ("Frequency", "e.g. 1Meg, 10kHz"),
}
_MODEL_PLACEHOLDERS = {
    "D": "e.g. 1N4148",
    "Q": "e.g. 2N2222",
    "M": "e.g. 2N7000",
    "S": "e.g. SW_IDEAL",
}
_CLK_IO_FIELDS = (
    ("vol", "Low Output (V)", "default: 0"),
    ("voh", "High Output (V)", "default: 3.3"),
    ("t_rise", "Rise Time", "default: 1n"),
    ("t_fall", "Fall Time", "default: 1n"),
    ("r_out", "Output Res. (Ω)", "default: 50"),
)
_VERILOG_IO_FIELDS = (
    ("clk_hz", "Clock Frequency", "optional, e.g. 1Meg"),
    ("vil", "Low Threshold (V)", "default: 0.8"),
    ("vih", "High Threshold (V)", "default: 2.0"),
    ("vol", "Low Output (V)", "default: 0"),
    ("voh", "High Output (V)", "default: 3.3"),
    ("r_out", "Output Res. (Ω)", "default: 50"),
)


def parse_source_value(value: str) -> tuple[str, dict[str, str]]:
    s = value.strip()
    if not s:
        return "DC", {"dc": ""}
    m = re.fullmatch(r"(pulse|sin)\s*\(([^)]*)\)", s, flags=re.IGNORECASE)
    if m:
        kind = "Pulse" if m.group(1).lower() == "pulse" else "Sine"
        keys = _SOURCE_PULSE_KEYS if kind == "Pulse" else _SOURCE_SINE_KEYS
        tokens = [t for t in re.split(r"[\s,]+", m.group(2).strip()) if t]
        return kind, {k: (tokens[i] if i < len(tokens) else "") for i, k in enumerate(keys)}
    dc_m = re.fullmatch(r"(?:dc\s+)?([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?[a-zA-Z]*|\{[^}]+\})", s, flags=re.IGNORECASE)
    if dc_m:
        return "DC", {"dc": dc_m.group(1)}
    return "Custom", {"custom": s}


def format_source_value(mode: str, fields: dict[str, str]) -> str:
    if mode == "DC":
        return fields.get("dc", "").strip()
    if mode in ("Pulse", "Sine"):
        keys = _SOURCE_PULSE_KEYS if mode == "Pulse" else _SOURCE_SINE_KEYS
        keyword = "PULSE" if mode == "Pulse" else "SIN"
        vals = [fields.get(k, "").strip() for k in keys]
        while vals and not vals[-1]:
            vals.pop()
        if not vals:
            return ""
        vals = [v if v else "0" for v in vals]
        return f"{keyword}({' '.join(vals)})"
    return fields.get("custom", "").strip()


def _wire_is_h(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[1] == b[1] and a[0] != b[0]


def _wire_is_v(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] == b[0] and a[1] != b[1]


def compute_connected_wire_updates(
    doc: SchematicDoc,
    comp_deltas: dict[str, tuple[int, int]],
    wire_deltas: dict[str, tuple[int, int]],
) -> tuple[dict[str, tuple[tuple[int, int], tuple[int, int]]], list[tuple[tuple[int, int], tuple[int, int]]]]:
    """Compute updated wire endpoints and optional orthogonal stub segments for a drag.

    Dragging a wire behaves like dragging a component: connected wire endpoints follow
    and stay orthogonal, and any connection to a fixed pin or T-junction gets a stub.
    """
    fixed_pin_pts: set[tuple[int, int]] = set()
    moving_pin_pts: dict[tuple[int, int], tuple[int, int]] = {}
    for c in doc.components:
        delta = comp_deltas.get(c.id)
        for pin in doc.effective_pins(c):
            pt = c.pin_world_pos(pin)
            if delta is None:
                fixed_pin_pts.add(pt)
            elif delta != (0, 0):
                moving_pin_pts[pt] = delta

    wire_by_id = {w.id: w for w in doc.wires}
    dragged_pts: dict[tuple[int, int], tuple[int, int]] = {}
    start_d: dict[str, tuple[int, int]] = {}
    end_d: dict[str, tuple[int, int]] = {}
    for wid, (dx, dy) in wire_deltas.items():
        w = wire_by_id.get(wid)
        if w is None or (dx == 0 and dy == 0):
            continue
        start_d[wid] = (dx, dy)
        end_d[wid] = (dx, dy)
        dragged_pts[w.start] = (dx, dy)
        dragged_pts[w.end] = (dx, dy)

    # Dragged wire endpoints pull attached wires just like moving component pins do.
    moving_pts: dict[tuple[int, int], tuple[int, int]] = dict(dragged_pts)
    moving_pts.update(moving_pin_pts)

    attached_pin_pts: set[tuple[int, int]] = set()
    touches: dict[tuple[int, int], list[tuple[WireDef, bool]]] = {}
    for w in doc.wires:
        touches.setdefault(w.start, []).append((w, True))
        touches.setdefault(w.end, []).append((w, False))
        if w.id in wire_deltas:
            if w.start in moving_pin_pts:
                attached_pin_pts.add(w.start)
            if w.end in moving_pin_pts:
                attached_pin_pts.add(w.end)
            continue
        if w.start in moving_pts:
            start_d[w.id] = moving_pts[w.start]
            if w.start in moving_pin_pts:
                attached_pin_pts.add(w.start)
        if w.end in moving_pts:
            end_d[w.id] = moving_pts[w.end]
            if w.end in moving_pin_pts:
                attached_pin_pts.add(w.end)

    # Propagate perpendicular shifts one hop to free right-angle corners so wires stay orthogonal.
    def _is_free_corner(pt: tuple[int, int]) -> bool:
        if pt in moving_pin_pts or pt in fixed_pin_pts or pt in dragged_pts:
            return False
        return not any(point_strictly_inside(pt, w.start, w.end) for w in doc.wires)

    stub_segs: list[tuple[tuple[int, int], tuple[int, int]]] = []
    seen_segs: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    def _add_stub(a: tuple[int, int], b: tuple[int, int], horizontal_first: bool = False) -> None:
        for sa, sb in manhattan_segments(a, b, horizontal_first=horizontal_first):
            key = (min(sa, sb), max(sa, sb))
            if key not in seen_segs:
                seen_segs.add(key)
                stub_segs.append((sa, sb))

    corner_req_x: dict[tuple[int, int], set[int]] = {}
    corner_req_y: dict[tuple[int, int], set[int]] = {}
    for w in doc.wires:
        if w.id in wire_deltas:
            continue
        sd = start_d.get(w.id)
        ed = end_d.get(w.id)
        if sd is not None and ed is None:
            if _is_free_corner(w.end):
                if _wire_is_h(w.start, w.end) and sd[1] != 0:
                    corner_req_y.setdefault(w.end, set()).add(sd[1])
                elif _wire_is_v(w.start, w.end) and sd[0] != 0:
                    corner_req_x.setdefault(w.end, set()).add(sd[0])
            elif w.end in fixed_pin_pts:
                # Keep attached wire orthogonal by sliding its pin end and bridging back to the fixed pin.
                if _wire_is_h(w.start, w.end) and sd[1] != 0:
                    end_d[w.id] = (0, sd[1])
                    _add_stub(w.end, (w.end[0], w.end[1] + sd[1]))
                elif _wire_is_v(w.start, w.end) and sd[0] != 0:
                    end_d[w.id] = (sd[0], 0)
                    _add_stub(w.end, (w.end[0] + sd[0], w.end[1]))
        elif ed is not None and sd is None:
            if _is_free_corner(w.start):
                if _wire_is_h(w.start, w.end) and ed[1] != 0:
                    corner_req_y.setdefault(w.start, set()).add(ed[1])
                elif _wire_is_v(w.start, w.end) and ed[0] != 0:
                    corner_req_x.setdefault(w.start, set()).add(ed[0])
            elif w.start in fixed_pin_pts:
                if _wire_is_h(w.start, w.end) and ed[1] != 0:
                    start_d[w.id] = (0, ed[1])
                    _add_stub(w.start, (w.start[0], w.start[1] + ed[1]))
                elif _wire_is_v(w.start, w.end) and ed[0] != 0:
                    start_d[w.id] = (ed[0], 0)
                    _add_stub(w.start, (w.start[0] + ed[0], w.start[1]))

    for pt, ys in corner_req_y.items():
        if len(ys) != 1:
            continue
        dy = next(iter(ys))
        adj = touches.get(pt, [])
        if any(
            not (
                _wire_is_v(w.start, w.end)
                or (
                    _wire_is_h(w.start, w.end)
                    and (far := (end_d if is_start else start_d).get(w.id)) is not None
                    and far[1] == dy
                )
            )
            for w, is_start in adj
        ):
            continue
        for w, is_start in adj:
            dmap = start_d if is_start else end_d
            cur = dmap.get(w.id, (0, 0))
            dmap[w.id] = (cur[0], dy)

    for pt, xs in corner_req_x.items():
        if len(xs) != 1:
            continue
        dx = next(iter(xs))
        adj = touches.get(pt, [])
        if any(
            not (
                _wire_is_h(w.start, w.end)
                or (
                    _wire_is_v(w.start, w.end)
                    and (far := (end_d if is_start else start_d).get(w.id)) is not None
                    and far[0] == dx
                )
            )
            for w, is_start in adj
        ):
            continue
        for w, is_start in adj:
            dmap = start_d if is_start else end_d
            cur = dmap.get(w.id, (0, 0))
            dmap[w.id] = (dx, cur[1])

    # Keep any wire that started orthogonal from turning diagonal (e.g. T-junction or blocked corner).
    for w in doc.wires:
        if w.id in wire_deltas:
            continue
        is_h = _wire_is_h(w.start, w.end)
        is_v = _wire_is_v(w.start, w.end)
        if not (is_h or is_v):
            continue
        sd = start_d.get(w.id, (0, 0))
        ed = end_d.get(w.id, (0, 0))
        ns = (w.start[0] + sd[0], w.start[1] + sd[1])
        ne = (w.end[0] + ed[0], w.end[1] + ed[1])
        if ns[0] == ne[0] or ns[1] == ne[1]:
            continue
        slide_start = sd == (0, 0) and ed != (0, 0)
        old_orig = w.start if slide_start else w.end
        old_pt = ns if slide_start else ne
        if is_h:
            new_pt = (old_pt[0], ne[1] if slide_start else ns[1])
            dmap = start_d if slide_start else end_d
            cur = dmap.get(w.id, (0, 0))
            dmap[w.id] = (cur[0], cur[1] + new_pt[1] - old_pt[1])
        else:
            new_pt = (ne[0] if slide_start else ns[0], old_pt[1])
            dmap = start_d if slide_start else end_d
            cur = dmap.get(w.id, (0, 0))
            dmap[w.id] = (cur[0] + new_pt[0] - old_pt[0], cur[1])

        has_other_end = old_orig in fixed_pin_pts or any(
            ow.id != w.id and (ow.start == old_orig or ow.end == old_orig)
            for ow in doc.wires
        )
        rail_anchor = old_pt
        on_rail = False
        if not has_other_end:
            for rw in doc.wires:
                if rw.id == w.id or not point_strictly_inside(old_orig, rw.start, rw.end):
                    continue
                rs = (rw.start[0] + start_d.get(rw.id, (0, 0))[0], rw.start[1] + start_d.get(rw.id, (0, 0))[1])
                re_ = (rw.end[0] + end_d.get(rw.id, (0, 0))[0], rw.end[1] + end_d.get(rw.id, (0, 0))[1])
                if point_on_segment(new_pt, rs, re_):
                    on_rail = True
                    break
                if _wire_is_h(rs, re_):
                    rail_anchor = (min(max(new_pt[0], min(rs[0], re_[0])), max(rs[0], re_[0])), rs[1])
                elif _wire_is_v(rs, re_):
                    rail_anchor = (rs[0], min(max(new_pt[1], min(rs[1], re_[1])), max(rs[1], re_[1])))
        if not on_rail:
            _add_stub(rail_anchor, new_pt, horizontal_first=False)

    updates: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {}
    for w in doc.wires:
        sd = start_d.get(w.id, (0, 0))
        ed = end_d.get(w.id, (0, 0))
        ns = (w.start[0] + sd[0], w.start[1] + sd[1])
        ne = (w.end[0] + ed[0], w.end[1] + ed[1])
        if ns != w.start or ne != w.end:
            updates[w.id] = (ns, ne)

    # Enforce strict Manhattan orthogonality so dragging near junctions never creates diagonal wires.
    for wid, (ns, ne) in list(updates.items()):
        if ns[0] == ne[0] or ns[1] == ne[1]:
            continue
        w = wire_by_id[wid]
        sd = start_d.get(wid)
        ed = end_d.get(wid)
        if _wire_is_h(w.start, w.end):
            if sd is not None and ed is None:
                elbow = (ns[0], ne[1])
                updates[wid] = (elbow, ne)
                _add_stub(ns, elbow)
            else:
                elbow = (ne[0], ns[1])
                updates[wid] = (ns, elbow)
                _add_stub(elbow, ne)
        elif _wire_is_v(w.start, w.end):
            if sd is not None and ed is None:
                elbow = (ne[0], ns[1])
                updates[wid] = (elbow, ne)
                _add_stub(ns, elbow)
            else:
                elbow = (ns[0], ne[1])
                updates[wid] = (ns, elbow)
                _add_stub(elbow, ne)
        else:
            elbow = (ne[0], ns[1])
            updates[wid] = (ns, elbow)
            _add_stub(elbow, ne)

    # Keep directly dragged wires connected to fixed component pins via orthogonal stubs.
    for wid, (dx, dy) in wire_deltas.items():
        w = wire_by_id.get(wid)
        if w is None or (dx == 0 and dy == 0):
            continue
        ns, ne = updates.get(wid, (w.start, w.end))
        for old_pt, new_pt in ((w.start, ns), (w.end, ne)):
            if old_pt in fixed_pin_pts and not point_on_segment(old_pt, ns, ne):
                _add_stub(old_pt, new_pt, horizontal_first=False)

    # Zero-length labeled wire sitting on both a fixed and moving pin stretches orthogonally between them.
    for w in doc.wires:
        if w.id in wire_deltas or w.start != w.end:
            continue
        if w.start in moving_pin_pts and w.start in fixed_pin_pts:
            dx, dy = moving_pin_pts[w.start]
            end_pt = (w.start[0] + dx, w.start[1] + dy)
            mid = (end_pt[0], w.start[1]) if dx else end_pt
            updates[w.id] = (w.start, mid)
            if mid != end_pt:
                _add_stub(mid, end_pt, horizontal_first=False)

    # Keep fixed pins and T-junction wire endpoints sitting strictly inside a moved wire connected.
    t_wire_pts: dict[tuple[int, int], list[tuple[WireDef, bool]]] = {}
    for ow in doc.wires:
        if ow.id in wire_deltas:
            continue
        if ow.id not in start_d:
            t_wire_pts.setdefault(ow.start, []).append((ow, True))
        if ow.id not in end_d:
            t_wire_pts.setdefault(ow.end, []).append((ow, False))

    for wid in list(updates):
        w = wire_by_id[wid]
        ns, ne = updates[wid]
        for pt in fixed_pin_pts | set(t_wire_pts):
            if not point_strictly_inside(pt, w.start, w.end):
                continue
            if point_on_segment(pt, ns, ne):
                continue
            if _wire_is_h(ns, ne):
                anchor = (min(max(pt[0], min(ns[0], ne[0])), max(ns[0], ne[0])), ns[1])
            elif _wire_is_v(ns, ne):
                anchor = (ns[0], min(max(pt[1], min(ns[1], ne[1])), max(ns[1], ne[1])))
            else:
                anchor = pt
            need_stub = pt in fixed_pin_pts
            for ow, is_start in t_wire_pts.get(pt, []):
                if ow.id == wid:
                    continue
                if (_wire_is_h(ns, ne) and _wire_is_v(ow.start, ow.end) and anchor[0] == pt[0]) or (
                    _wire_is_v(ns, ne) and _wire_is_h(ow.start, ow.end) and anchor[1] == pt[1]
                ):
                    dmap = start_d if is_start else end_d
                    dmap[ow.id] = (anchor[0] - pt[0], anchor[1] - pt[1])
                    os_, oe_ = (
                        (ow.start[0] + start_d.get(ow.id, (0, 0))[0], ow.start[1] + start_d.get(ow.id, (0, 0))[1]),
                        (ow.end[0] + end_d.get(ow.id, (0, 0))[0], ow.end[1] + end_d.get(ow.id, (0, 0))[1]),
                    )
                    updates[ow.id] = (os_, oe_)
                else:
                    need_stub = True
            if need_stub:
                _add_stub(pt, anchor, horizontal_first=False)

    # Moving pins sitting strictly inside a wire (T-junction) OR overlapping a fixed pin
    # get an orthogonal stub back so dragging behaves identically to wired components.
    for old_pt, delta in moving_pin_pts.items():
        if old_pt in attached_pin_pts:
            continue
        new_pt = (old_pt[0] + delta[0], old_pt[1] + delta[1])
        if old_pt in fixed_pin_pts and new_pt != old_pt:
            _add_stub(old_pt, new_pt, horizontal_first=True)
            continue
        for w in doc.wires:
            if not point_strictly_inside(old_pt, w.start, w.end):
                continue
            ns, ne = updates.get(w.id, (w.start, w.end))
            if point_on_segment(new_pt, ns, ne):
                break
            if _wire_is_h(ns, ne):
                anchor = (min(max(new_pt[0], min(ns[0], ne[0])), max(ns[0], ne[0])), ns[1])
            elif _wire_is_v(ns, ne):
                anchor = (ns[0], min(max(new_pt[1], min(ns[1], ne[1])), max(ns[1], ne[1])))
            else:
                anchor = old_pt
            _add_stub(anchor, new_pt, horizontal_first=False)
            break

    return updates, stub_segs


# ---------------------------------------------------------------------------
# Undo Commands (byte-for-byte deterministic)
# ---------------------------------------------------------------------------

class AddComponentCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, comp: ComponentDef, on_change) -> None:
        super().__init__(f"Add {comp.id}")
        self.doc, self.comp, self.on_change = doc, copy.deepcopy(comp), on_change

    def redo(self) -> None:
        self.doc.components.append(copy.deepcopy(self.comp))
        self.on_change()

    def undo(self) -> None:
        self.doc.components.pop()
        self.on_change()


class MoveComponentsCommand(QUndoCommand):
    def __init__(
        self,
        doc: SchematicDoc,
        moves: list[tuple[str, tuple[int, int], tuple[int, int]]],
        on_change,
        wire_updates: Optional[
            list[tuple[str, tuple[int, int], tuple[int, int], tuple[int, int], tuple[int, int]]]
        ] = None,
        added_wires: Optional[list[WireDef]] = None,
        removed_wires: Optional[list[tuple[int, WireDef]]] = None,
    ) -> None:
        super().__init__("Move component(s)" if moves else "Move wire(s)")
        self.doc, self.moves, self.on_change = doc, list(moves), on_change
        self.wire_updates = list(wire_updates or [])
        self.added_wires = [copy.deepcopy(w) for w in (added_wires or [])]
        self.removed_wires = [(i, copy.deepcopy(w)) for i, w in (removed_wires or [])]

    def _apply(self, use_new: bool) -> None:
        by_id = {c.id: c for c in self.doc.components}
        for cid, old_pos, new_pos in self.moves:
            if cid in by_id:
                by_id[cid].position = new_pos if use_new else old_pos
        w_by_id = {w.id: w for w in self.doc.wires}
        for wid, os_, oe, ns, ne in self.wire_updates:
            if wid in w_by_id:
                w_by_id[wid].start = ns if use_new else os_
                w_by_id[wid].end = ne if use_new else oe

    def redo(self) -> None:
        self._apply(True)
        for i, _ in reversed(self.removed_wires):
            self.doc.wires.pop(i)
        for w in self.added_wires:
            self.doc.wires.append(copy.deepcopy(w))
        self.on_change()

    def undo(self) -> None:
        for _ in self.added_wires:
            self.doc.wires.pop()
        for i, w in self.removed_wires:
            self.doc.wires.insert(i, copy.deepcopy(w))
        self._apply(False)
        self.on_change()


class RotateComponentCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, comp_ids: list[str], delta_deg: int, on_change) -> None:
        super().__init__("Rotate component(s)")
        self.doc, self.delta, self.on_change = doc, delta_deg, on_change
        self.old_rots = {c.id: c.rotation_deg for c in doc.components if c.id in comp_ids}

    def redo(self) -> None:
        for c in self.doc.components:
            if c.id in self.old_rots:
                c.rotation_deg = (self.old_rots[c.id] + self.delta) % 360
        self.on_change()

    def undo(self) -> None:
        for c in self.doc.components:
            if c.id in self.old_rots:
                c.rotation_deg = self.old_rots[c.id]
        self.on_change()


class MirrorComponentCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, comp_ids: list[str], on_change) -> None:
        super().__init__("Mirror component(s)")
        self.doc, self.on_change = doc, on_change
        self.old_states = {c.id: c.mirrored for c in doc.components if c.id in comp_ids}

    def redo(self) -> None:
        for c in self.doc.components:
            if c.id in self.old_states:
                c.mirrored = not self.old_states[c.id]
        self.on_change()

    def undo(self) -> None:
        for c in self.doc.components:
            if c.id in self.old_states:
                c.mirrored = self.old_states[c.id]
        self.on_change()


class AddWiresCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, wires: list[WireDef], on_change) -> None:
        super().__init__("Add wire")
        self.doc, self.wires, self.on_change = doc, [copy.deepcopy(w) for w in wires], on_change

    def redo(self) -> None:
        for w in self.wires:
            self.doc.wires.append(copy.deepcopy(w))
        self.on_change()

    def undo(self) -> None:
        for _ in self.wires:
            self.doc.wires.pop()
        self.on_change()


class ReplaceWiresCommand(QUndoCommand):
    """Deterministic undo/redo for wire edits that merge, split, or deduplicate labels."""

    def __init__(
        self,
        doc: SchematicDoc,
        old_wires: list[WireDef],
        new_wires: list[WireDef],
        on_change,
        text: str = "Add wire",
    ) -> None:
        super().__init__(text)
        self.doc = doc
        self.old_wires = [copy.deepcopy(w) for w in old_wires]
        self.new_wires = [copy.deepcopy(w) for w in new_wires]
        self.on_change = on_change

    def redo(self) -> None:
        self.doc.wires[:] = [copy.deepcopy(w) for w in self.new_wires]
        self.on_change()

    def undo(self) -> None:
        self.doc.wires[:] = [copy.deepcopy(w) for w in self.old_wires]
        self.on_change()


class MoveLabelCommand(QUndoCommand):
    """Undo/redo moving a component or wire net label relative to its owner."""

    def __init__(
        self,
        doc: SchematicDoc,
        kind: str,
        item_id: str,
        old_offset: Optional[tuple[int, int]],
        new_offset: Optional[tuple[int, int]],
        on_change,
    ) -> None:
        super().__init__("Move label")
        self.doc = doc
        self.kind = kind
        self.item_id = item_id
        self.old_offset = old_offset if old_offset != (0, 0) else None
        self.new_offset = new_offset if new_offset != (0, 0) else None
        self.on_change = on_change

    def _apply(self, offset: Optional[tuple[int, int]]) -> None:
        items = self.doc.components if self.kind == "comp" else self.doc.wires
        for it in items:
            if it.id == self.item_id:
                it.label_offset = offset
                break
        self.on_change()

    def redo(self) -> None:
        self._apply(self.new_offset)

    def undo(self) -> None:
        self._apply(self.old_offset)


class DeleteItemsCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, comp_ids: set[str], wire_ids: set[str], on_change) -> None:
        super().__init__("Delete item(s)")
        self.doc, self.on_change = doc, on_change
        self.saved_comps = [(i, copy.deepcopy(c)) for i, c in enumerate(doc.components) if c.id in comp_ids]
        self.saved_wires = [(i, copy.deepcopy(w)) for i, w in enumerate(doc.wires) if w.id in wire_ids]

    def redo(self) -> None:
        for i, _ in reversed(self.saved_comps):
            self.doc.components.pop(i)
        for i, _ in reversed(self.saved_wires):
            self.doc.wires.pop(i)
        self.on_change()

    def undo(self) -> None:
        for i, c in self.saved_comps:
            self.doc.components.insert(i, copy.deepcopy(c))
        for i, w in self.saved_wires:
            self.doc.wires.insert(i, copy.deepcopy(w))
        self.on_change()


class EditComponentCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, comp_id: str, new_state: ComponentDef, on_change) -> None:
        super().__init__(f"Edit {comp_id}")
        self.doc, self.on_change = doc, on_change
        self.index = next(i for i, c in enumerate(doc.components) if c.id == comp_id)
        self.old_state = copy.deepcopy(doc.components[self.index])
        self.new_state = copy.deepcopy(new_state)

    def redo(self) -> None:
        self.doc.components[self.index] = copy.deepcopy(self.new_state)
        self.on_change()

    def undo(self) -> None:
        self.doc.components[self.index] = copy.deepcopy(self.old_state)
        self.on_change()


class EditWireLabelCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, wire_id: str, new_label: str, on_change) -> None:
        super().__init__("Edit wire label")
        self.doc, self.new_label, self.on_change = doc, new_label, on_change
        self.index = next(i for i, w in enumerate(doc.wires) if w.id == wire_id)
        self.old_label = doc.wires[self.index].label
        # Enforce a single label per connected net: clear any other label on the same net.
        self.cleared: list[tuple[int, str, Optional[tuple[int, int]]]] = []
        if new_label:
            groups = compute_wire_net_groups(doc.wires)
            target_group = groups.get(wire_id)
            for i, w in enumerate(doc.wires):
                if i != self.index and w.label and groups.get(w.id) == target_group:
                    self.cleared.append((i, w.label, w.label_offset))

    def redo(self) -> None:
        for i, _, _ in self.cleared:
            self.doc.wires[i].label = ""
            self.doc.wires[i].label_offset = None
        self.doc.wires[self.index].label = self.new_label
        self.on_change()

    def undo(self) -> None:
        self.doc.wires[self.index].label = self.old_label
        for i, old_lbl, old_off in self.cleared:
            self.doc.wires[i].label = old_lbl
            self.doc.wires[i].label_offset = old_off
        self.on_change()


class EditDocSettingsCommand(QUndoCommand):
    def __init__(
        self,
        doc: SchematicDoc,
        new_title: str,
        new_directives: list[DirectiveDef],
        on_change,
        new_bridge: Optional[dict] = None,
    ) -> None:
        super().__init__("Edit simulation setup")
        self.doc, self.on_change = doc, on_change
        self.old_title, self.new_title = doc.title, new_title
        self.old_dirs = [copy.deepcopy(d) for d in doc.directives]
        self.new_dirs = [copy.deepcopy(d) for d in new_directives]
        self.old_bridge = copy.deepcopy(doc.default_bridge)
        self.new_bridge = copy.deepcopy(new_bridge) if new_bridge is not None else copy.deepcopy(doc.default_bridge)

    def redo(self) -> None:
        self.doc.title = self.new_title
        self.doc.directives = [copy.deepcopy(d) for d in self.new_dirs]
        self.doc.default_bridge = copy.deepcopy(self.new_bridge)
        self.on_change()

    def undo(self) -> None:
        self.doc.title = self.old_title
        self.doc.directives = [copy.deepcopy(d) for d in self.old_dirs]
        self.doc.default_bridge = copy.deepcopy(self.old_bridge)
        self.on_change()


# ---------------------------------------------------------------------------
# Shared symbol drawing (used for both placed items and live place preview)
# ---------------------------------------------------------------------------

class PasteItemsCommand(QUndoCommand):
    def __init__(
        self,
        doc: SchematicDoc,
        comps: list[ComponentDef],
        wires: list[WireDef],
        on_change,
    ) -> None:
        super().__init__(f"Paste {len(comps) + len(wires)} item(s)")
        self.doc = doc
        self.comps = [copy.deepcopy(c) for c in comps]
        self.wires = [copy.deepcopy(w) for w in wires]
        self.on_change = on_change
        self.comp_ids = {c.id for c in self.comps}
        self.wire_ids = {w.id for w in self.wires}

    def redo(self) -> None:
        for c in self.comps:
            self.doc.components.append(copy.deepcopy(c))
        for w in self.wires:
            self.doc.wires.append(copy.deepcopy(w))
        self.on_change(select_comps=self.comp_ids, select_wires=self.wire_ids)

    def undo(self) -> None:
        self.doc.components = [c for c in self.doc.components if c.id not in self.comp_ids]
        self.doc.wires = [w for w in self.doc.wires if w.id not in self.wire_ids]
        self.on_change()


def _draw_symbol(
    p: QPainter,
    sid: str,
    pins: list[PinDef],
    pt_fn,
    color: QColor,
    fill_verilog: bool = True,
    draw_pins: bool = True,
    sym_def: Optional[SymbolDef] = None,
    tokens: Optional[dict[str, str]] = None,
    show_pin_numbers: bool = False,
) -> None:
    if sym_def is not None and sym_def.custom_def and sym_def.custom_def.get("primitives"):
        draw_symbol_primitives(
            p,
            sym_def.custom_def["primitives"],
            pt_fn,
            base_color=color if color != SYM_COLOR else None,
            tokens=tokens,
        )
        raw_pins = sym_def.custom_def.get("pins", [])
        binding = sym_def.custom_def.get("binding", {})
        pin_order = binding.get("pin_order") if isinstance(binding, dict) else None
        if draw_pins:
            for idx, pin in enumerate(pins):
                pos = pt_fn(pin.local_pos[0], pin.local_pos[1])
                p.setPen(QPen(BG_CANVAS, 0.8))
                p.setBrush(QBrush(PIN_COLORS.get(pin.domain, PIN_COLORS["analog"])))
                p.drawEllipse(pos, 2.5, 2.5)
                if show_pin_numbers and len(pins) > 1:
                    rp = raw_pins[idx] if idx < len(raw_pins) else {}
                    if rp.get("show_pin_number", False) or sym_def.id.startswith("builtin:"):
                        if isinstance(pin_order, list) and pin.id in pin_order:
                            num_txt = str(pin_order.index(pin.id) + 1)
                        else:
                            num_txt = str(idx + 1)
                        orient = str(rp.get("orientation", "left"))
                        p.setFont(QFont("Consolas", 6))
                        p.setPen(QColor("#8ea0b8"))
                        if orient == "left":
                            nr = QRectF(pos.x() + 3, pos.y() - 9, 10, 9)
                        elif orient == "right":
                            nr = QRectF(pos.x() - 12, pos.y() - 9, 10, 9)
                        elif orient == "top":
                            nr = QRectF(pos.x() + 3, pos.y() + 1, 10, 9)
                        else:
                            nr = QRectF(pos.x() + 3, pos.y() - 10, 10, 9)
                        p.drawText(nr, Qt.AlignmentFlag.AlignCenter, num_txt)
        return

    pen = QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if sid == "R":
        pts = [(0, 0), (8, 0), (11, -6), (15, 6), (19, -6), (23, 6), (27, -6), (31, 6), (33, 0), (40, 0)]
        p.drawPolyline(QPolygonF([pt_fn(x, y) for x, y in pts]))
    elif sid == "C":
        p.drawLine(pt_fn(0, 0), pt_fn(0, 17))
        p.drawLine(pt_fn(-10, 17), pt_fn(10, 17))
        p.drawLine(pt_fn(-10, 23), pt_fn(10, 23))
        p.drawLine(pt_fn(0, 23), pt_fn(0, 40))
    elif sid == "L":
        p.drawLine(pt_fn(0, 0), pt_fn(6, 0))
        path = QPainterPath(pt_fn(6, 0))
        for i in range(4):
            x0 = 6 + i * 7
            path.quadTo(pt_fn(x0 + 3.5, -10), pt_fn(x0 + 7, 0))
        path.lineTo(pt_fn(40, 0))
        p.drawPath(path)
    elif sid == "V":
        p.drawLine(pt_fn(0, 0), pt_fn(0, 8))
        p.drawLine(pt_fn(0, 32), pt_fn(0, 40))
        p.drawEllipse(pt_fn(0, 20), 12, 12)
        p.drawLine(pt_fn(-3, 15), pt_fn(3, 15))
        p.drawLine(pt_fn(0, 12), pt_fn(0, 18))
        p.drawLine(pt_fn(-3, 25), pt_fn(3, 25))
    elif sid == "I":
        p.drawLine(pt_fn(0, 0), pt_fn(0, 8))
        p.drawLine(pt_fn(0, 32), pt_fn(0, 40))
        p.drawEllipse(pt_fn(0, 20), 12, 12)
        p.drawLine(pt_fn(0, 27), pt_fn(0, 13))
        p.drawLine(pt_fn(0, 13), pt_fn(-4, 18))
        p.drawLine(pt_fn(0, 13), pt_fn(4, 18))
    elif sid == "D":
        p.drawLine(pt_fn(0, 0), pt_fn(14, 0))
        p.drawPolygon(QPolygonF([pt_fn(14, -8), pt_fn(14, 8), pt_fn(26, 0)]))
        p.drawLine(pt_fn(26, -8), pt_fn(26, 8))
        p.drawLine(pt_fn(26, 0), pt_fn(40, 0))
    elif sid == "Q":
        p.drawLine(pt_fn(0, 20), pt_fn(16, 20))
        p.drawLine(pt_fn(16, 8), pt_fn(16, 32))
        p.drawLine(pt_fn(16, 14), pt_fn(30, 0))
        p.drawLine(pt_fn(16, 26), pt_fn(30, 40))
        p.drawPolygon(QPolygonF([pt_fn(30, 40), pt_fn(22, 36), pt_fn(26, 32)]))
    elif sid == "M":
        p.drawLine(pt_fn(0, 20), pt_fn(14, 20))
        p.drawLine(pt_fn(14, 8), pt_fn(14, 32))
        p.drawLine(pt_fn(18, 8), pt_fn(18, 32))
        p.drawLine(pt_fn(18, 12), pt_fn(30, 12))
        p.drawLine(pt_fn(30, 12), pt_fn(30, 0))
        p.drawLine(pt_fn(18, 28), pt_fn(30, 28))
        p.drawLine(pt_fn(30, 28), pt_fn(30, 40))
        p.drawLine(pt_fn(18, 20), pt_fn(40, 20))
    elif sid == "S":
        p.drawLine(pt_fn(0, 10), pt_fn(12, 10))
        p.drawLine(pt_fn(12, 10), pt_fn(28, 2))
        p.drawLine(pt_fn(28, 10), pt_fn(40, 10))
        p.setPen(QPen(color, 1.2, Qt.PenStyle.DashLine))
        p.drawLine(pt_fn(0, 30), pt_fn(40, 30))
        p.drawLine(pt_fn(20, 30), pt_fn(20, 8))
        p.setPen(pen)
    elif sid == "E":
        p.drawPolygon(QPolygonF([pt_fn(10, 2), pt_fn(10, 38), pt_fn(44, 20)]))
        p.drawLine(pt_fn(0, 10), pt_fn(10, 10))
        p.drawLine(pt_fn(0, 30), pt_fn(10, 30))
        p.drawLine(pt_fn(44, 20), pt_fn(50, 20))
        p.drawLine(pt_fn(30, 28), pt_fn(30, 40))
        p.drawLine(pt_fn(14, 12), pt_fn(20, 12))
        p.drawLine(pt_fn(17, 9), pt_fn(17, 15))
        p.drawLine(pt_fn(14, 28), pt_fn(20, 28))
    elif sid == "GND":
        p.drawLine(pt_fn(0, 0), pt_fn(0, 10))
        p.drawLine(pt_fn(-10, 10), pt_fn(10, 10))
        p.drawLine(pt_fn(-6, 15), pt_fn(6, 15))
        p.drawLine(pt_fn(-3, 20), pt_fn(3, 20))
    elif sid == "CLK":
        p.drawPolygon(QPolygonF([
            pt_fn(-28, -10), pt_fn(-8, -10), pt_fn(0, 0), pt_fn(-8, 10), pt_fn(-28, 10)
        ]))
        sq = [(-24, 4), (-20, 4), (-20, -4), (-15, -4), (-15, 4), (-11, 4)]
        p.drawPolyline(QPolygonF([pt_fn(x, y) for x, y in sq]))
    elif sid == "VERILOG":
        y_max = max([40] + [pin.local_pos[1] + 10 for pin in pins])
        if fill_verilog:
            p.setBrush(QBrush(QColor("#1a2433")))
        p.drawPolygon(QPolygonF([pt_fn(8, 0), pt_fn(52, 0), pt_fn(52, y_max), pt_fn(8, y_max)]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for pin in pins:
            lx, ly = pin.local_pos
            p.drawLine(pt_fn(lx, ly), pt_fn(8 if lx < 30 else 52, ly))
    else:
        p.drawPolygon(QPolygonF([pt_fn(-12, -12), pt_fn(12, -12), pt_fn(12, 12), pt_fn(-12, 12)]))

    if draw_pins:
        for pin in pins:
            pos = pt_fn(pin.local_pos[0], pin.local_pos[1])
            p.setPen(QPen(BG_CANVAS, 0.8))
            p.setBrush(QBrush(PIN_COLORS.get(pin.domain, PIN_COLORS["analog"])))
            p.drawEllipse(pos, 2.5, 2.5)


def _measure_text_rect(text: str, font: QFont, pad_x: float = 4.0, pad_y: float = 2.0) -> tuple[float, float]:
    fm = QFontMetricsF(font)
    lines = text.split("\n")
    w = max((fm.horizontalAdvance(ln) for ln in lines), default=0.0) + pad_x * 2.0
    h = fm.lineSpacing() * len(lines) + pad_y * 2.0
    return max(20.0, w), max(14.0, h)


def _render_symbol_icon(sym: SymbolDef, size: int = 44) -> QIcon:
    """Render a crisp anti-aliased schematic symbol icon using the shared _draw_symbol routine."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    sid = sym.id
    if sym.custom_def and sym.custom_def.get("primitives"):
        bmin_x, bmin_y, bmax_x, bmax_y = symbol_primitives_bounds(
            sym.custom_def["primitives"], sym.custom_def.get("pins", [])
        )
        pts = [(bmin_x, bmin_y), (bmax_x, bmax_y)]
    else:
        pts = [(0.0, 0.0)] + [(float(pin.local_pos[0]), float(pin.local_pos[1])) for pin in sym.pins]
        if sid in ("V", "I"):
            pts.extend([(-12.0, 8.0), (12.0, 32.0)])
        elif sid == "C":
            pts.extend([(-10.0, 17.0), (10.0, 23.0)])
        elif sid == "CLK":
            pts.extend([(-28.0, -10.0), (0.0, 10.0)])
        elif sid == "GND":
            pts.extend([(-10.0, 0.0), (10.0, 20.0)])
        elif sid == "VERILOG":
            pts.extend([(0.0, 0.0), (60.0, 40.0)])
        elif sid == "E":
            pts.extend([(0.0, 2.0), (50.0, 40.0)])
        elif sid in ("R", "L", "D"):
            pts.extend([(0.0, -10.0), (40.0, 10.0)])
        else:
            pts.extend([(0.0, 0.0), (40.0, 40.0)])

    xs = [q[0] for q in pts]
    ys = [q[1] for q in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span = max(max_x - min_x, max_y - min_y, 1.0)
    scale = (size - 12.0) / span
    cx, cy = (min_x + max_x) * 0.5, (min_y + max_y) * 0.5

    def pt_fn(x: float, y: float) -> QPointF:
        return QPointF(size * 0.5 + (x - cx) * scale, size * 0.5 + (y - cy) * scale)

    p.translate(0, 0)
    _draw_symbol(p, sid, sym.pins, pt_fn, SYM_COLOR, fill_verilog=True, draw_pins=False, sym_def=sym)
    p.end()
    return QIcon(pm)


_SPICE_WAVEFORM_RE = re.compile(
    r"(?:^|\s)(?:pulse|sin|pwl|exp|sffm|am)\s*(?:\(|\s+[-+.\d]|\s*$)",
    re.IGNORECASE,
)


class ComponentItem(QGraphicsItem):
    _LABEL_FONT = QFont("Consolas", 8)

    def __init__(self, doc: SchematicDoc, comp: ComponentDef, highlighted: bool = False) -> None:
        super().__init__()
        self.doc = doc
        self.comp = comp
        self.highlighted = highlighted
        self._sym_def = doc.find_symbol(comp.symbol_id)
        self._pins = doc.effective_pins(comp)
        self._label_text = self._make_label()
        self._label_hovered = False
        self._body_rect, self._default_label_rect, self._label_rect, self._bounds = self._compute_geometry()
        self.setPos(comp.position[0], comp.position[1])
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(2)

    def _tokens(self) -> dict[str, str]:
        raw_val = self.comp.value or self.comp.params.get("value", "")
        val = "" if _SPICE_WAVEFORM_RE.search(raw_val) else raw_val
        return {
            "REF": self.comp.id,
            "VALUE": val,
            "MODEL": self.comp.model_name or (
                str(self._sym_def.custom_def.get("binding", {}).get("subckt_name", ""))
                if (self._sym_def and self._sym_def.custom_def) else ""
            ),
        }

    def _make_label(self) -> str:
        if self.comp.symbol_id == "GND":
            return ""
        if self._sym_def and self._sym_def.custom_def:
            prims = self._sym_def.custom_def.get("primitives", [])
            if any(pr.get("type") == "text" and "{REF}" in str(pr.get("text", "")) for pr in prims):
                return ""
            return f"{self.comp.id}\n{self._sym_def.name}" if self._sym_def.name else self.comp.id
        if self.comp.value:
            if _SPICE_WAVEFORM_RE.search(self.comp.value):
                return self.comp.id
            val = self.comp.value if len(self.comp.value) <= 18 else self.comp.value[:16] + "…"
            return f"{self.comp.id}\n{val}"
        if self.comp.model_name:
            return f"{self.comp.id}\n{self.comp.model_name}"
        if self.comp.verilog_path:
            return f"{self.comp.id}\n{Path(self.comp.verilog_path).name}"
        return self.comp.id

    def _pt(self, x: float, y: float) -> QPointF:
        rx, ry = transform_local_pt(x, y, self.comp.rotation_deg, self.comp.mirrored)
        return QPointF(rx, ry)

    def _compute_geometry(self) -> tuple[QRectF, QRectF, QRectF, QRectF]:
        pts = [self._pt(p.local_pos[0], p.local_pos[1]) for p in self._pins] or [self._pt(0, 0)]
        sid = self.comp.symbol_id
        if self._sym_def and self._sym_def.custom_def and self._sym_def.custom_def.get("primitives"):
            bmin_x, bmin_y, bmax_x, bmax_y = symbol_primitives_bounds(
                self._sym_def.custom_def["primitives"],
                self._sym_def.custom_def.get("pins", []),
            )
            pts.extend([self._pt(bmin_x, bmin_y), self._pt(bmax_x, bmax_y)])
        elif sid in ("V", "I"):
            pts.extend([self._pt(-12, 8), self._pt(12, 32)])
        elif sid == "C":
            pts.extend([self._pt(-10, 17), self._pt(10, 23)])
        elif sid == "CLK":
            pts.extend([self._pt(-28, -10), self._pt(0, 10)])
        elif sid == "GND":
            pts.extend([self._pt(-10, 0), self._pt(10, 20)])
        elif sid == "VERILOG":
            y_max = max([40] + [p.local_pos[1] + 10 for p in self._pins])
            pts.extend([self._pt(0, 0), self._pt(60, y_max)])
        elif sid == "E":
            pts.extend([self._pt(0, 2), self._pt(50, 40)])
        elif sid in ("R", "L", "D"):
            pts.extend([self._pt(0, -10), self._pt(0, 10)])
        elif sid == "S":
            pts.extend([self._pt(0, 2), self._pt(40, 30)])
        elif sid in ("Q", "M"):
            pass
        else:
            pts.extend([self._pt(0, -10), self._pt(0, 10)])

        xs = [q.x() for q in pts]
        ys = [q.y() for q in pts]
        body = QRectF(min(xs) - 8, min(ys) - 8, (max(xs) - min(xs)) + 16, (max(ys) - min(ys)) + 16)

        if not self._label_text:
            return body, QRectF(), QRectF(), body.adjusted(-4, -4, 4, 4)

        w, h = _measure_text_rect(self._label_text, self._LABEL_FONT, pad_x=3.0, pad_y=1.5)
        # Put source labels outside on the left, horizontal parts above, other vertical parts on the right.
        if body.width() >= body.height():
            default_lbl = QRectF(body.center().x() - w / 2, body.top() - h - 1, w, h)
        elif sid in ("V", "I"):
            default_lbl = QRectF(body.left() - w - 3, body.center().y() - h / 2, w, h)
        else:
            default_lbl = QRectF(body.right() + 3, body.center().y() - h / 2, w, h)
        off = self.comp.label_offset
        lbl = default_lbl.translated(off[0], off[1]) if off else QRectF(default_lbl)
        return body, default_lbl, lbl, body.united(lbl).adjusted(-4, -4, 4, 4)

    def label_hit_rect(self) -> QRectF:
        return self._label_rect.adjusted(-2, -2, 2, 2) if self._label_text else QRectF()

    def set_label_rect(self, rect: QRectF) -> None:
        self.prepareGeometryChange()
        self._label_rect = QRectF(rect)
        self._bounds = self._body_rect.united(self._label_rect).adjusted(-4, -4, 4, 4)
        self.update()

    def set_label_offset(self, offset: Optional[tuple[int, int]]) -> None:
        if not self._label_text:
            return
        ox, oy = offset if offset else (0, 0)
        self.set_label_rect(self._default_label_rect.translated(ox, oy))

    def set_label_hovered(self, hovered: bool) -> None:
        if self._label_hovered != hovered:
            self._label_hovered = hovered
            self.update()

    def set_crossings(self, xs: list[float]) -> None:
        if self._crossings != xs:
            self._crossings = list(xs)
            self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._bounds

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self._body_rect)
        if self._label_text:
            path.addRect(self._label_rect.adjusted(-2, -2, 2, 2))
        return path

    def paint(self, p: QPainter, opt, _widget=None) -> None:  # noqa: N802
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = SYM_ERROR if self.highlighted else (SYM_SELECTED if self.isSelected() else SYM_COLOR)
        sc = self.scene()
        hovered = (
            bool(opt.state & QStyle.StateFlag.State_MouseOver)
            and isinstance(sc, SchematicScene)
            and sc.mode == "select"
        )

        if self.highlighted:
            p.setPen(QPen(SYM_ERROR, 1.2, Qt.PenStyle.DashLine))
            p.setBrush(QBrush(QColor(255, 77, 109, 36)))
            p.drawRoundedRect(self._body_rect.adjusted(2, 2, -2, -2), 5, 5)
        elif self.isSelected():
            p.setPen(QPen(QColor(255, 209, 102, 110), 1.0, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self._body_rect.adjusted(2, 2, -2, -2))
        elif hovered and not self._label_hovered:
            p.setPen(QPen(QColor(86, 207, 225, 110), 1.0, Qt.PenStyle.DotLine))
            p.setBrush(QBrush(QColor(86, 207, 225, 18)))
            p.drawRoundedRect(self._body_rect.adjusted(2, 2, -2, -2), 4, 4)

        show_labels = sc.show_labels if isinstance(sc, SchematicScene) else True
        show_pin_nums = (sc.show_pin_numbers and show_labels) if isinstance(sc, SchematicScene) else False
        _draw_symbol(
            p,
            self.comp.symbol_id,
            self._pins,
            self._pt,
            color,
            sym_def=self._sym_def,
            tokens=self._tokens(),
            show_pin_numbers=show_pin_nums,
        )

        if self._label_text and show_labels:
            if self._label_hovered:
                p.setPen(QPen(QColor(255, 209, 102, 170), 1.0, Qt.PenStyle.DashLine))
                p.setBrush(QBrush(QColor(255, 209, 102, 22)))
                p.drawRoundedRect(self._label_rect.adjusted(-1, -1, 1, 1), 3, 3)
            p.setFont(self._LABEL_FONT)
            p.setPen(color)
            p.drawText(self._label_rect, Qt.AlignmentFlag.AlignCenter, self._label_text)

    def itemChange(self, change, value):  # noqa: N802
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and isinstance(value, QPointF):
            sx, sy = snap_pt(value.x(), value.y())
            return QPointF(sx, sy)
        return super().itemChange(change, value)


class WireItem(QGraphicsLineItem):
    _LABEL_FONT = QFont("Consolas", 8, QFont.Weight.Bold)

    def __init__(self, wire: WireDef, display_label: Optional[str] = None) -> None:
        super().__init__(QLineF(wire.start[0], wire.start[1], wire.end[0], wire.end[1]))
        self.wire = wire
        self._display_label = wire.label if display_label is None else display_label
        self._label_hovered = False
        self._crossings: list[float] = []
        self._default_label_rect = self._compute_default_label_rect()
        off = wire.label_offset
        self._label_rect = (
            self._default_label_rect.translated(off[0], off[1])
            if (self._display_label and off)
            else QRectF(self._default_label_rect)
        )
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(1)

    def setLine(self, *args) -> None:  # noqa: N802
        super().setLine(*args)
        self._default_label_rect = self._compute_default_label_rect()
        if self._display_label:
            off = self.wire.label_offset
            self._label_rect = (
                self._default_label_rect.translated(off[0], off[1])
                if off
                else QRectF(self._default_label_rect)
            )
        else:
            self._label_rect = QRectF()

    def _compute_default_label_rect(self) -> QRectF:
        if not self._display_label:
            return QRectF()
        ln = self.line()
        mid = ln.center()
        w, h = _measure_text_rect(self._display_label, self._LABEL_FONT, pad_x=4.0, pad_y=1.5)
        if abs(ln.dx()) >= abs(ln.dy()):
            return QRectF(mid.x() - w / 2.0, mid.y() - h - 4.0, w, h)
        return QRectF(mid.x() + 5.0, mid.y() - h / 2.0, w, h)

    def set_display_label(self, text: str) -> None:
        self.prepareGeometryChange()
        self._display_label = text
        self._default_label_rect = self._compute_default_label_rect()
        off = self.wire.label_offset
        self._label_rect = (
            self._default_label_rect.translated(off[0], off[1])
            if (text and off)
            else QRectF(self._default_label_rect)
        )
        self.update()

    def label_hit_rect(self) -> QRectF:
        return self._label_rect.adjusted(-2, -2, 2, 2) if self._display_label else QRectF()

    def set_label_rect(self, rect: QRectF) -> None:
        self.prepareGeometryChange()
        self._label_rect = QRectF(rect)
        self.update()

    def set_label_offset(self, offset: Optional[tuple[int, int]]) -> None:
        if not self._display_label:
            return
        ox, oy = offset if offset else (0, 0)
        self.set_label_rect(self._default_label_rect.translated(ox, oy))

    def set_label_hovered(self, hovered: bool) -> None:
        if self._label_hovered != hovered:
            self._label_hovered = hovered
            self.update()

    def set_crossings(self, xs: list[float]) -> None:
        if self._crossings != xs:
            self._crossings = list(xs)
            self.update()

    def itemChange(self, change, value):  # noqa: N802
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and isinstance(value, QPointF):
            sx, sy = snap_pt(value.x(), value.y())
            return QPointF(sx, sy)
        return super().itemChange(change, value)

    def boundingRect(self) -> QRectF:  # noqa: N802
        base = super().boundingRect().adjusted(-5, -5, 5, 5)
        return base.united(self._label_rect.adjusted(-2, -2, 2, 2)) if self._display_label else base

    def shape(self) -> QPainterPath:
        sp = QPainterPath()
        sp.moveTo(self.line().p1())
        sp.lineTo(self.line().p2())
        stroker = QPainterPathStroker()
        stroker.setWidth(10.0)
        path = stroker.createStroke(sp)
        if self._display_label:
            path.addRect(self._label_rect.adjusted(-2, -2, 2, 2))
        return path

    def paint(self, p: QPainter, opt, _widget=None) -> None:  # noqa: N802
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        sc = self.scene()
        hovered = (
            bool(opt.state & QStyle.StateFlag.State_MouseOver)
            and isinstance(sc, SchematicScene)
            and sc.mode == "select"
        )
        selected = self.isSelected()
        base_w = sc.prefs.wire_width if isinstance(sc, SchematicScene) else 1.2
        show_labels = sc.show_labels if isinstance(sc, SchematicScene) else True
        cross_fade = sc.prefs.cross_fade_wires if isinstance(sc, SchematicScene) else True
        col = WIRE_SELECTED if selected else (QColor("#9be7f5") if (hovered and not self._label_hovered) else WIRE_COLOR)
        width = (base_w + 0.6) if (selected or (hovered and not self._label_hovered)) else base_w
        p.setPen(QPen(col, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(self.line())
        # Fade the crossing segment where a horizontal wire passes over/under a vertical wire.
        if cross_fade and self._crossings and abs(self.line().dy()) < 0.01:
            hy = self.line().y1()
            half = 8.0
            for cx in self._crossings:
                grad = QLinearGradient(cx - half, hy, cx + half, hy)
                c_clear = QColor(BG_CANVAS.red(), BG_CANVAS.green(), BG_CANVAS.blue(), 0)
                c_fade = QColor(BG_CANVAS.red(), BG_CANVAS.green(), BG_CANVAS.blue(), 225)
                grad.setColorAt(0.0, c_clear)
                grad.setColorAt(0.35, c_fade)
                grad.setColorAt(0.65, c_fade)
                grad.setColorAt(1.0, c_clear)
                p.setPen(QPen(QBrush(grad), width + 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                p.drawLine(QPointF(cx - half, hy), QPointF(cx + half, hy))
        if selected:
            p.setBrush(QBrush(WIRE_SELECTED))
            p.setPen(QPen(BG_CANVAS, 0.8))
            for pt in (self.line().p1(), self.line().p2()):
                p.drawRect(QRectF(pt.x() - 2.0, pt.y() - 2.0, 4.0, 4.0))
        if self._display_label and show_labels:
            border_pen = (
                QPen(QColor(255, 209, 102, 190), 1.0, Qt.PenStyle.DashLine)
                if self._label_hovered
                else Qt.PenStyle.NoPen
            )
            p.setPen(border_pen)
            p.setBrush(QBrush(QColor(14, 17, 22, 225)))
            p.drawRoundedRect(self._label_rect, 3, 3)
            p.setFont(self._LABEL_FONT)
            p.setPen(QColor("#ffd166"))
            p.drawText(self._label_rect, Qt.AlignmentFlag.AlignCenter, self._display_label)


class _GhostSymbolItem(QGraphicsItem):
    """Live rotated/mirrored symbol preview shown under cursor in Place mode."""

    def __init__(
        self,
        symbol_id: str,
        pins: list[PinDef],
        rotation: int,
        mirrored: bool,
        sym_def: Optional[SymbolDef] = None,
    ) -> None:
        super().__init__()
        self.symbol_id = symbol_id
        self.pins = pins
        self.rotation_deg = rotation
        self.mirrored = mirrored
        self.sym_def = sym_def
        self.setZValue(20)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def _pt(self, x: float, y: float) -> QPointF:
        rx, ry = transform_local_pt(x, y, self.rotation_deg, self.mirrored)
        return QPointF(rx, ry)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-120, -120, 240, 240)

    def paint(self, p: QPainter, _opt, _widget=None) -> None:  # noqa: N802
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _draw_symbol(p, self.symbol_id, self.pins, self._pt, SYM_GHOST, fill_verilog=False, draw_pins=True, sym_def=self.sym_def)


# ---------------------------------------------------------------------------
# Interactive QGraphicsScene & QGraphicsView
# ---------------------------------------------------------------------------

class SchematicScene(QGraphicsScene):
    selection_changed_info = pyqtSignal()
    status_hint = pyqtSignal(str)
    mode_changed = pyqtSignal(str, str)
    double_clicked_item = pyqtSignal(object)

    def __init__(self, doc: SchematicDoc, undo_stack: QUndoStack, parent=None) -> None:
        super().__init__(parent)
        self.doc = doc
        self.undo_stack = undo_stack
        self.prefs: MixSimPreferences = load_preferences()
        self.show_labels: bool = self.prefs.show_labels
        self.show_pin_numbers: bool = self.prefs.show_pin_numbers
        self.show_grid: bool = self.prefs.show_grid
        self._paste_count = 0
        self.setSceneRect(-50000, -50000, 100000, 100000)
        self.mode = "select"  # "select" | "wire" | "place"
        self.place_symbol_id: Optional[str] = None
        self.place_rotation = 0
        self.place_mirrored = False
        self.wire_start: Optional[tuple[int, int]] = None
        self.wire_horizontal_first = True
        self._wire_orient_locked = False
        self.error_comp_ids: set[str] = set()
        self._comp_items: dict[str, ComponentItem] = {}
        self._wire_items: dict[str, WireItem] = {}
        self._junctions: list[tuple[int, int]] = []
        self._preview_path = QGraphicsPathItem()
        self._preview_path.setPen(QPen(WIRE_PREVIEW, max(1.0, self.prefs.wire_width + 0.3), Qt.PenStyle.DashLine))
        self._preview_path.setZValue(10)
        self._ghost_item: Optional[_GhostSymbolItem] = None
        self._last_cursor_pt: tuple[int, int] = (0, 0)
        self._snap_target: Optional[tuple[tuple[int, int], str]] = None
        self._drag_snap_targets: list[tuple[tuple[int, int], str]] = []
        self._drag_starts: dict[str, tuple[int, int]] = {}
        self._wire_drag_starts: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {}
        self._drag_press_pos: Optional[tuple[float, float]] = None
        self._last_drag_delta: Optional[tuple[int, int]] = None
        self._active_wire_lines: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {}
        self._saved_junctions: Optional[list[tuple[int, int]]] = None
        self._label_drag: Optional[tuple[str, str, Optional[tuple[int, int]], QRectF, QPointF]] = None
        self._label_drag_last_offset: Optional[tuple[int, int]] = None
        self._hovered_label_item: Optional[QGraphicsItem] = None
        self._stub_preview = QGraphicsPathItem()
        self._stub_preview.setPen(QPen(WIRE_COLOR, self.prefs.wire_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        self._stub_preview.setZValue(1)
        self.rebuild()

    def apply_preferences(self, prefs: MixSimPreferences) -> None:
        self.prefs = prefs
        self.show_labels = prefs.show_labels
        self.show_pin_numbers = prefs.show_pin_numbers
        self.show_grid = prefs.show_grid
        self._preview_path.setPen(QPen(WIRE_PREVIEW, max(1.0, prefs.wire_width + 0.3), Qt.PenStyle.DashLine))
        self._stub_preview.setPen(QPen(WIRE_COLOR, prefs.wire_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.BackgroundLayer | QGraphicsScene.SceneLayer.ForegroundLayer)
        self.update()

    def set_show_labels(self, visible: bool) -> None:
        self.show_labels = bool(visible)
        if not visible:
            self._clear_hovered_label()
        self.update()

    def _component_obstacles(self, exclude_pts: Optional[set[tuple[int, int]]] = None) -> list[QRectF]:
        """Return slightly inset component body rects (in scene coords) for wire routing."""
        obs: list[QRectF] = []
        for it in self._comp_items.values():
            r = it.mapRectToScene(it._body_rect).adjusted(6, 6, -6, -6)
            if r.width() <= 2 or r.height() <= 2:
                continue
            if exclude_pts and any(r.contains(QPointF(px, py)) for px, py in exclude_pts):
                continue
            obs.append(r)
        return obs

    def _wire_route_segments(self, start: tuple[int, int], end: tuple[int, int]) -> list[tuple[tuple[int, int], tuple[int, int]]]:
        if self.prefs.avoid_components_on_route:
            return route_wire_avoiding_components(
                start, end, self._component_obstacles({start, end}), self.wire_horizontal_first
            )
        return manhattan_segments(start, end, self.wire_horizontal_first)

    def set_error_components(self, comp_ids: set[str]) -> None:
        self.error_comp_ids = set(comp_ids)
        for cid, item in self._comp_items.items():
            item.highlighted = cid in self.error_comp_ids
            item.update()

    def _clear_stub_preview(self) -> None:
        self._stub_preview.setPath(QPainterPath())
        if self._stub_preview.scene() is self:
            self.removeItem(self._stub_preview)

    def _set_view_cursor(self, shape: Qt.CursorShape) -> None:
        for v in self.views():
            v.viewport().setCursor(shape)

    def _restore_drag_wires(self) -> None:
        for wid in list(self._active_wire_lines):
            it = self._wire_items.get(wid)
            w = next((w for w in self.doc.wires if w.id == wid), None)
            if it is not None and w is not None:
                it.setLine(QLineF(w.start[0], w.start[1], w.end[0], w.end[1]))
        self._active_wire_lines.clear()
        if self._saved_junctions is not None:
            self._junctions = self._saved_junctions
            self._saved_junctions = None
            self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.ForegroundLayer)
        self._clear_stub_preview()

    def _clear_hovered_label(self) -> None:
        if self._hovered_label_item is not None:
            if self._hovered_label_item.scene() is self:
                self._hovered_label_item.set_label_hovered(False)  # type: ignore[attr-defined]
            self._hovered_label_item = None

    def _hit_label_item(self, scene_pos: QPointF) -> Optional[tuple[str, str, QGraphicsItem]]:
        if not self.show_labels:
            return None
        # Check wires first (net labels draw on top of short wires), then components.
        for it in self._wire_items.values():
            if it._display_label and it.label_hit_rect().contains(it.mapFromScene(scene_pos)):
                return ("wire", it.wire.id, it)
        for it in self._comp_items.values():
            if it._label_text and it.label_hit_rect().contains(it.mapFromScene(scene_pos)):
                return ("comp", it.comp.id, it)
        return None

    def _reset_drag_state(self) -> None:
        self._drag_starts.clear()
        self._wire_drag_starts.clear()
        self._drag_press_pos = None
        self._last_drag_delta = None
        self._active_wire_lines.clear()
        self._saved_junctions = None
        self._label_drag = None
        self._label_drag_last_offset = None
        self._drag_snap_targets.clear()

    def cancel_active_drag(self) -> None:
        if self._label_drag is not None:
            kind, item_id, old_off, old_rect, _ = self._label_drag
            it = self._comp_items.get(item_id) if kind == "comp" else self._wire_items.get(item_id)
            if it is not None:
                it.set_label_rect(old_rect)
            self._reset_drag_state()
            if self.mode == "select":
                self._set_view_cursor(Qt.CursorShape.ArrowCursor)
            return
        if not self._drag_starts and not self._wire_drag_starts:
            return
        for cid, old_pos in self._drag_starts.items():
            it = self._comp_items.get(cid)
            if it is not None:
                it.setPos(old_pos[0], old_pos[1])
        for wid in self._wire_drag_starts:
            it = self._wire_items.get(wid)
            if it is not None:
                it.setPos(0, 0)
        self._restore_drag_wires()
        self._reset_drag_state()
        if self.mode == "select":
            self._set_view_cursor(Qt.CursorShape.ArrowCursor)

    def set_mode(self, mode: str, symbol_id: Optional[str] = None) -> None:
        self.cancel_active_drag()
        self.mode = mode
        self.place_symbol_id = symbol_id if mode == "place" else None
        self.place_rotation = 0
        self.place_mirrored = False
        self.wire_start = None
        self._wire_orient_locked = False
        self._clear_hovered_label()
        self._reset_drag_state()
        self._clear_preview()
        if mode == "wire":
            self.status_hint.emit("Wire mode: click pin/grid to route | Tab/Space: flip bend | Double-click/Right-click/Esc: done")
        elif mode == "place" and symbol_id:
            self._update_place_preview(self._last_cursor_pt)
            self.status_hint.emit(f"Place {symbol_id}: click to drop | R: rotate | M: mirror | Right-click/Esc: cancel")
        else:
            self.status_hint.emit("Select mode: drag parts | W: wire | R: rotate | M: mirror | Del: delete | F7: simulate")
        self.mode_changed.emit(self.mode, self.place_symbol_id or "")

    def _clear_preview(self) -> None:
        self._clear_stub_preview()
        if self._snap_target is not None:
            self._snap_target = None
            self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.ForegroundLayer)
        self._preview_path.setPath(QPainterPath())
        if self._preview_path.scene() is self:
            self.removeItem(self._preview_path)
        if self._ghost_item is not None and self._ghost_item.scene() is self:
            self.removeItem(self._ghost_item)
        self._ghost_item = None

    def _show_wire_preview(self, path: QPainterPath) -> None:
        self._preview_path.setPath(path)
        if self._preview_path.scene() is not self:
            self.addItem(self._preview_path)

    def _update_place_preview(self, pt: tuple[int, int]) -> None:
        if self.mode != "place" or not self.place_symbol_id:
            return
        sym = self.doc.find_symbol(self.place_symbol_id)
        pins = sym.pins if sym else []
        if self._ghost_item is None or self._ghost_item.symbol_id != self.place_symbol_id:
            if self._ghost_item is not None and self._ghost_item.scene() is self:
                self.removeItem(self._ghost_item)
            self._ghost_item = _GhostSymbolItem(
                self.place_symbol_id, pins, self.place_rotation, self.place_mirrored, sym_def=sym
            )
            self.addItem(self._ghost_item)
        else:
            self._ghost_item.rotation_deg = self.place_rotation
            self._ghost_item.mirrored = self.place_mirrored
            self._ghost_item.update()
        self._ghost_item.setPos(pt[0], pt[1])

    def _update_wire_preview(self, cur_pt: tuple[int, int]) -> None:
        if self.wire_start is None:
            self._preview_path.setPath(QPainterPath())
            if self._preview_path.scene() is self:
                self.removeItem(self._preview_path)
            return
        if not self._wire_orient_locked:
            dx = abs(cur_pt[0] - self.wire_start[0])
            dy = abs(cur_pt[1] - self.wire_start[1])
            if dx != dy:
                self.wire_horizontal_first = dx >= dy
        path = QPainterPath()
        for a, b in self._wire_route_segments(self.wire_start, cur_pt):
            path.moveTo(a[0], a[1])
            path.lineTo(b[0], b[1])
        self._show_wire_preview(path)

    def _layout_labels(self) -> None:
        """Auto-place component and wire net labels without overlapping symbols or each other."""
        obstacles: list[QRectF] = [
            it.mapRectToScene(it._body_rect)
            for it in self._comp_items.values()
        ]
        placed: list[QRectF] = []

        def _overlap_area(r: QRectF, rects: list[QRectF]) -> float:
            total = 0.0
            for o in rects:
                ix = r.intersected(o)
                if not ix.isEmpty():
                    total += ix.width() * ix.height()
            return total

        def _pick_best(candidates: list[QRectF]) -> QRectF:
            best_r = candidates[0]
            best_cost = float("inf")
            for idx, cand in enumerate(candidates):
                cp = cand.adjusted(-1.0, -1.0, 1.0, 1.0)
                obs_ov = _overlap_area(cp, obstacles)
                lbl_ov = _overlap_area(cp, placed)
                if obs_ov == 0.0 and lbl_ov == 0.0:
                    return cand
                # Strongly penalize label-on-label and label-on-symbol overlaps; prefer earlier candidates.
                cost = lbl_ov * 4.0 + obs_ov * 2.0 + idx * 0.5
                if cost < best_cost:
                    best_cost = cost
                    best_r = cand
            return best_r

        # 1. Respect user-dragged labels first so auto-placed neighbors dodge them.
        for it in self._comp_items.values():
            if it._label_text and it.comp.label_offset:
                placed.append(it.mapRectToScene(it._label_rect))
        for it in self._wire_items.values():
            if it._display_label and it.wire.label_offset:
                placed.append(it.mapRectToScene(it._label_rect))

        # 2. Auto-place component labels.
        for it in self._comp_items.values():
            if not it._label_text or it.comp.label_offset:
                continue
            body_s = it.mapRectToScene(it._body_rect)
            base_s = it.mapRectToScene(it._default_label_rect)
            w, h = base_s.width(), base_s.height()
            candidates = [
                base_s,
                QRectF(body_s.center().x() - w / 2, body_s.top() - h - 2, w, h),
                QRectF(body_s.center().x() - w / 2, body_s.bottom() + 2, w, h),
                QRectF(body_s.right() + 3, body_s.center().y() - h / 2, w, h),
                QRectF(body_s.left() - w - 3, body_s.center().y() - h / 2, w, h),
                QRectF(body_s.center().x() - w / 2, body_s.top() - h * 2 - 4, w, h),
                QRectF(body_s.center().x() - w / 2, body_s.bottom() + h + 4, w, h),
            ]
            chosen = _pick_best(candidates)
            it.set_label_rect(it.mapRectFromScene(chosen))
            placed.append(chosen)

        # 3. Auto-place canonical wire net labels (deduplicated per connected net).
        for it in self._wire_items.values():
            if not it._display_label or it.wire.label_offset:
                continue
            ln = it.line()
            p1, p2 = it.mapToScene(ln.p1()), it.mapToScene(ln.p2())
            mid = QPointF((p1.x() + p2.x()) * 0.5, (p1.y() + p2.y()) * 0.5)
            base_s = it.mapRectToScene(it._default_label_rect)
            w, h = base_s.width(), base_s.height()
            is_h = abs(ln.dx()) >= abs(ln.dy())
            if is_h:
                span = max(0.0, abs(p2.x() - p1.x()) - w)
                dx_off = min(20.0, span * 0.35)
                candidates = [
                    QRectF(mid.x() - w / 2, mid.y() - h - 4, w, h),
                    QRectF(mid.x() - w / 2, mid.y() + 4, w, h),
                    QRectF(mid.x() - w / 2, mid.y() - h - 18, w, h),
                    QRectF(mid.x() - w / 2, mid.y() + 18, w, h),
                    QRectF(mid.x() - w / 2 - dx_off, mid.y() - h - 4, w, h),
                    QRectF(mid.x() - w / 2 + dx_off, mid.y() - h - 4, w, h),
                    QRectF(mid.x() - w / 2 - dx_off, mid.y() + 4, w, h),
                    QRectF(mid.x() - w / 2 + dx_off, mid.y() + 4, w, h),
                    QRectF(mid.x() - w / 2, mid.y() - h - 32, w, h),
                    QRectF(mid.x() - w / 2, mid.y() + 32, w, h),
                    QRectF(mid.x() - w / 2, mid.y() - h - 50, w, h),
                    QRectF(mid.x() - w / 2, mid.y() + 50, w, h),
                ]
            else:
                candidates = [
                    QRectF(mid.x() + 5, mid.y() - h / 2, w, h),
                    QRectF(mid.x() - w - 5, mid.y() - h / 2, w, h),
                    QRectF(mid.x() + 5, mid.y() - h - 6, w, h),
                    QRectF(mid.x() - w - 5, mid.y() - h - 6, w, h),
                    QRectF(mid.x() + 5, mid.y() + 6, w, h),
                    QRectF(mid.x() - w - 5, mid.y() + 6, w, h),
                    QRectF(mid.x() + 18, mid.y() - h / 2, w, h),
                    QRectF(mid.x() - w - 18, mid.y() - h / 2, w, h),
                ]
            chosen = _pick_best(candidates)
            it.set_label_rect(it.mapRectFromScene(chosen))
            placed.append(chosen)

    def rebuild(
        self,
        select_comps: Optional[set[str]] = None,
        select_wires: Optional[set[str]] = None,
    ) -> None:
        sel_comps = (
            set(select_comps) if select_comps is not None
            else {it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)}
        )
        sel_wires = (
            set(select_wires) if select_wires is not None
            else {it.wire.id for it in self.selectedItems() if isinstance(it, WireItem)}
        )
        self._clear_hovered_label()
        self._reset_drag_state()
        self._clear_preview()
        self.blockSignals(True)
        self.clear()
        self._comp_items.clear()
        self._wire_items.clear()

        canon_labels = canonical_wire_labels(self.doc.wires)
        for w in self.doc.wires:
            item = WireItem(w, display_label=canon_labels.get(w.id, ""))
            self.addItem(item)
            self._wire_items[w.id] = item
            if w.id in sel_wires:
                item.setSelected(True)

        for c in self.doc.components:
            item = ComponentItem(self.doc, c, highlighted=(c.id in self.error_comp_ids))
            self.addItem(item)
            self._comp_items[c.id] = item
            if c.id in sel_comps:
                item.setSelected(True)

        self._layout_labels()
        self._junctions = find_junction_points(self.doc)
        crossings = compute_wire_crossings(self.doc.wires, set(self._junctions))
        for wid, it in self._wire_items.items():
            it.set_crossings(crossings.get(wid, []))
        if self.mode == "place" and self.place_symbol_id:
            self._update_place_preview(self._last_cursor_pt)
        elif self.mode == "wire" and self.wire_start is not None:
            self._update_wire_preview(self._last_cursor_pt)

        self.blockSignals(False)
        self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.ForegroundLayer)
        self.selection_changed_info.emit()

    def drawBackground(self, p: QPainter, rect: QRectF) -> None:  # noqa: N802
        p.fillRect(rect, BG_CANVAS)
        if not self.show_grid:
            return
        scale = p.worldTransform().m11()
        major = GRID * 5
        if scale >= 0.65:
            p.setPen(QPen(GRID_MINOR, 0))
            x = math.floor(rect.left() / GRID) * GRID
            while x <= rect.right():
                if x % major != 0:
                    p.drawLine(QLineF(x, rect.top(), x, rect.bottom()))
                x += GRID
            y = math.floor(rect.top() / GRID) * GRID
            while y <= rect.bottom():
                if y % major != 0:
                    p.drawLine(QLineF(rect.left(), y, rect.right(), y))
                y += GRID

        step = major if scale >= 0.25 else major * 4
        p.setPen(QPen(GRID_MAJOR, 0))
        x = math.floor(rect.left() / step) * step
        while x <= rect.right():
            p.drawLine(QLineF(x, rect.top(), x, rect.bottom()))
            x += step
        y = math.floor(rect.top() / step) * step
        while y <= rect.bottom():
            p.drawLine(QLineF(rect.left(), y, rect.right(), y))
            y += step

    def drawForeground(self, p: QPainter, _rect: QRectF) -> None:  # noqa: N802
        if not self._junctions and self._snap_target is None and not self._drag_snap_targets:
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._junctions:
            r = self.prefs.junction_radius
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(JUNCTION_COLOR))
            for pt in self._junctions:
                p.drawEllipse(QPointF(pt[0], pt[1]), r, r)
        for pt, kind in self._drag_snap_targets:
            col = QColor("#70e000") if kind == "pin" else WIRE_PREVIEW
            p.setPen(QPen(col, 1.5))
            p.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 42)))
            p.drawEllipse(QPointF(pt[0], pt[1]), 5.5, 5.5)
        if self._snap_target is not None:
            pt, kind = self._snap_target
            col = QColor("#70e000") if kind == "pin" else WIRE_PREVIEW
            p.setPen(QPen(col, 1.6))
            p.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 45)))
            p.drawEllipse(QPointF(pt[0], pt[1]), 6.0, 6.0)

    def _pin_hit_tolerance(self) -> float:
        if self.views():
            scale = max(0.25, float(self.views()[0].transform().m11()))
            return max(10.0, 14.0 / scale)
        return 10.0

    def _hit_pin(self, scene_pos: QPointF, tol: Optional[float] = None) -> Optional[tuple[int, int]]:
        best = None
        best_d = self._pin_hit_tolerance() if tol is None else tol
        for c in self.doc.components:
            for pin in self.doc.effective_pins(c):
                wx, wy = c.pin_world_pos(pin)
                d = math.hypot(scene_pos.x() - wx, scene_pos.y() - wy)
                if d <= best_d:
                    best_d = d
                    best = (wx, wy)
        return best

    def _hit_wire_point(self, pt: tuple[int, int]) -> bool:
        return any(point_on_segment(pt, w.start, w.end) for w in self.doc.wires)

    def _bare_crossing_at(self, pt: tuple[int, int]) -> Optional[tuple[int, int]]:
        """Return crossing grid point if a non-connected H x V wire crossing is at/near pt."""
        if pt in set(self._junctions):
            return None
        has_h = any(
            w.start[1] == w.end[1] and point_strictly_inside(pt, w.start, w.end)
            for w in self.doc.wires
        )
        has_v = any(
            w.start[0] == w.end[0] and point_strictly_inside(pt, w.start, w.end)
            for w in self.doc.wires
        )
        return pt if (has_h and has_v) else None

    def _nearest_bare_crossing(self, scene_pos: QPointF, tol: Optional[float] = None) -> Optional[tuple[int, int]]:
        """Return the closest bare H x V crossing within tolerance of scene_pos."""
        max_d = self._pin_hit_tolerance() if tol is None else tol
        jset = set(self._junctions)
        best_pt: Optional[tuple[int, int]] = None
        best_d = max_d
        horiz = [w for w in self.doc.wires if w.start[1] == w.end[1] and w.start[0] != w.end[0]]
        vert = [w for w in self.doc.wires if w.start[0] == w.end[0] and w.start[1] != w.end[1]]
        for hw in horiz:
            hy = hw.start[1]
            hx0, hx1 = min(hw.start[0], hw.end[0]), max(hw.start[0], hw.end[0])
            for vw in vert:
                vx = vw.start[0]
                vy0, vy1 = min(vw.start[1], vw.end[1]), max(vw.start[1], vw.end[1])
                if hx0 < vx < hx1 and vy0 < hy < vy1 and (vx, hy) not in jset:
                    d = math.hypot(scene_pos.x() - vx, scene_pos.y() - hy)
                    if d <= best_d:
                        best_d = d
                        best_pt = (vx, hy)
        return best_pt

    def _wire_junction_at(self, pt: tuple[int, int]) -> bool:
        """Return True if pt is a 4-way (or H+V endpoint) wire junction that can be split."""
        if pt in self._pin_point_set():
            return False
        h_cnt = sum(
            1 for w in self.doc.wires
            if w.start[1] == w.end[1] and pt in (w.start, w.end)
        )
        v_cnt = sum(
            1 for w in self.doc.wires
            if w.start[0] == w.end[0] and pt in (w.start, w.end)
        )
        return h_cnt >= 2 and v_cnt >= 2

    def join_crossing_at(self, pt: tuple[int, int]) -> bool:
        """Convert a bare H x V wire crossing at pt into a connected 4-way junction."""
        if self._bare_crossing_at(pt) is None:
            return False
        old_wires = [copy.deepcopy(w) for w in self.doc.wires]
        split = split_wires_at_point(old_wires, pt)
        new_wires = normalize_wires(split, self._pin_point_set())
        if new_wires != old_wires:
            self.undo_stack.push(
                ReplaceWiresCommand(self.doc, old_wires, new_wires, self.rebuild, text="Make 4-way junction")
            )
            self.status_hint.emit(f"Created 4-way junction at ({pt[0]}, {pt[1]})")
            return True
        return False

    def split_junction_at(self, pt: tuple[int, int]) -> bool:
        """Separate a 4-way wire junction at pt back into two non-connected crossing wires."""
        if not self._wire_junction_at(pt):
            return False
        old_wires = [copy.deepcopy(w) for w in self.doc.wires]
        used = {w.id for w in old_wires}
        h_segs = [w for w in old_wires if w.start[1] == w.end[1] and pt in (w.start, w.end)]
        v_segs = [w for w in old_wires if w.start[0] == w.end[0] and pt in (w.start, w.end)]
        remove_ids = {w.id for w in (*h_segs, *v_segs)}
        kept = [copy.deepcopy(w) for w in old_wires if w.id not in remove_ids]

        def _merge_pair(segs: list[WireDef], is_horiz: bool) -> WireDef:
            coord = pt[1] if is_horiz else pt[0]
            coords = [p[0] if is_horiz else p[1] for w in segs for p in (w.start, w.end)]
            lo, hi = min(coords), max(coords)
            s_pt = (lo, coord) if is_horiz else (coord, lo)
            e_pt = (hi, coord) if is_horiz else (coord, hi)
            lbl_src = next((w for w in segs if w.label), None)
            wid = segs[0].id
            if wid in {k.id for k in kept}:
                n = 1
                while f"w{n}" in used:
                    n += 1
                wid = f"w{n}"
                used.add(wid)
            return WireDef(
                wid, s_pt, e_pt,
                label=lbl_src.label if lbl_src else "",
                label_offset=lbl_src.label_offset if lbl_src else None,
            )

        kept.append(_merge_pair(h_segs, True))
        kept.append(_merge_pair(v_segs, False))
        new_wires = normalize_wires(kept, self._pin_point_set())
        if new_wires != old_wires:
            self.undo_stack.push(
                ReplaceWiresCommand(self.doc, old_wires, new_wires, self.rebuild, text="Split junction")
            )
            self.status_hint.emit(f"Separated crossing wires at ({pt[0]}, {pt[1]})")
            return True
        return False

    def _pin_point_set(self) -> set[tuple[int, int]]:
        return {c.pin_world_pos(p) for c in self.doc.components for p in self.doc.effective_pins(c)}

    def _is_segment_covered(self, a: tuple[int, int], b: tuple[int, int]) -> bool:
        return any(
            point_on_segment(a, w.start, w.end) and point_on_segment(b, w.start, w.end)
            for w in self.doc.wires
        )

    def _commit_wire_to(self, end_pt: tuple[int, int], terminate: bool) -> None:
        if self.wire_start is None:
            return
        segs = [
            (a, b)
            for a, b in self._wire_route_segments(self.wire_start, end_pt)
            if not self._is_segment_covered(a, b)
        ]
        if segs:
            old_wires = [copy.deepcopy(w) for w in self.doc.wires]
            used = {w.id for w in old_wires}
            added: list[WireDef] = []
            idx = 1
            for a, b in segs:
                while f"w{idx}" in used:
                    idx += 1
                used.add(f"w{idx}")
                added.append(WireDef(f"w{idx}", a, b))
            # If the new wire starts or ends on a bare crossing, split that crossing into a 4-way junction.
            base_wires = list(old_wires)
            for jpt in (self.wire_start, end_pt):
                if jpt is not None and self._bare_crossing_at(jpt) is not None:
                    base_wires = split_wires_at_point(base_wires, jpt)
            new_wires = normalize_wires([*base_wires, *added], self._pin_point_set())
            if new_wires != old_wires:
                self.undo_stack.push(
                    ReplaceWiresCommand(self.doc, old_wires, new_wires, self.rebuild, text="Add wire")
                )
        self._wire_orient_locked = False
        if terminate:
            self.wire_start = None
            self._update_wire_preview(end_pt)
        else:
            self.wire_start = end_pt
            self._update_wire_preview(end_pt)

    def cancel_right_click(self) -> None:
        if self.mode == "wire" and self.wire_start is not None:
            self.wire_start = None
            self._wire_orient_locked = False
            self._update_wire_preview(self._last_cursor_pt)
        elif self.mode != "select":
            self.set_mode("select")

    def _pick_wire_near(self, pos: QPointF, scale: float) -> Optional[WireItem]:
        if scale >= 1.0:
            return None
        tol = min(20.0, 8.0 / max(scale, 0.2))
        best: Optional[WireItem] = None
        best_d = tol
        px, py = pos.x(), pos.y()
        for it in self._wire_items.values():
            ln = it.line()
            ax, ay, bx, by = ln.x1(), ln.y1(), ln.x2(), ln.y2()
            dx, dy = bx - ax, by - ay
            len_sq = dx * dx + dy * dy
            t = 0.0 if len_sq == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
            d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d <= best_d:
                best_d = d
                best = it
        return best

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.scenePos()
        if event.button() == Qt.MouseButton.RightButton:
            self.cancel_right_click()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            if self.mode == "place" and self.place_symbol_id:
                pin_pt = self._hit_pin(pos)
                gpt = pin_pt if pin_pt is not None else snap_pt(pos.x(), pos.y())
                self._last_cursor_pt = gpt
                sym = self.doc.find_symbol(self.place_symbol_id)
                init_params: dict[str, str] = {}
                if sym and sym.custom_def:
                    for pr in sym.custom_def.get("params", []):
                        pname = str(pr.get("name", ""))
                        if pname and pr.get("default") is not None:
                            init_params[pname] = str(pr.get("default", ""))
                comp = ComponentDef(
                    id=self.doc.next_comp_id(self.place_symbol_id),
                    symbol_id=self.place_symbol_id,
                    value=_default_value(self.place_symbol_id),
                    position=gpt,
                    rotation_deg=self.place_rotation,
                    mirrored=self.place_mirrored,
                    model_name=_default_model_name(self.place_symbol_id),
                    params=init_params,
                )
                self.undo_stack.push(AddComponentCommand(self.doc, comp, self.rebuild))
                self.set_error_components(set())
                event.accept()
                return

            if self.mode == "wire":
                pin_pt = self._hit_pin(pos)
                cross_pt = self._nearest_bare_crossing(pos)
                gpt = pin_pt if pin_pt is not None else snap_pt(pos.x(), pos.y())
                # If clicking a bare crossing with no wire started, prefer the crossing when closer than any pin.
                if self.wire_start is None and cross_pt is not None:
                    d_cross = math.hypot(pos.x() - cross_pt[0], pos.y() - cross_pt[1])
                    d_pin = math.hypot(pos.x() - pin_pt[0], pos.y() - pin_pt[1]) if pin_pt is not None else float("inf")
                    if d_cross <= d_pin:
                        self._last_cursor_pt = cross_pt
                        self.join_crossing_at(cross_pt)
                        event.accept()
                        return
                self._last_cursor_pt = gpt
                if self.wire_start is None:
                    if pin_pt is None and self._bare_crossing_at(gpt) is not None:
                        self.join_crossing_at(gpt)
                        event.accept()
                        return
                    self.wire_start = gpt
                    self._update_wire_preview(gpt)
                else:
                    hit_target = (pin_pt is not None) or self._hit_wire_point(gpt)
                    self._commit_wire_to(gpt, terminate=hit_target)
                event.accept()
                return

            # Select mode: allow dragging labels independently from their component/wire.
            label_hit = self._hit_label_item(pos)
            if label_hit is not None:
                kind, item_id, it = label_hit
                self.clearSelection()
                it.setSelected(True)
                owner = (
                    next((c for c in self.doc.components if c.id == item_id), None)
                    if kind == "comp"
                    else next((w for w in self.doc.wires if w.id == item_id), None)
                )
                old_off = owner.label_offset if owner is not None else None
                old_rect = QRectF(it._label_rect)  # type: ignore[attr-defined]
                self._label_drag = (kind, item_id, old_off, old_rect, pos)
                self._label_drag_last_offset = old_off
                self._set_view_cursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return

            # Select mode: predictable selection & scene-driven grid-snapped dragging.
            transform = self.views()[0].transform() if self.views() else QTransform()
            hit = self.itemAt(pos, transform)
            used_near_wire = False
            if hit is None:
                near_wire = self._pick_wire_near(pos, transform.m11())
                if near_wire is not None:
                    used_near_wire = True
                    mods = event.modifiers()
                    if mods & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
                        near_wire.setSelected(not near_wire.isSelected())
                    elif not near_wire.isSelected():
                        self.clearSelection()
                        near_wire.setSelected(True)
                    hit = near_wire
            was_selected = isinstance(hit, (ComponentItem, WireItem)) and hit.isSelected()
            if not used_near_wire:
                super().mousePressEvent(event)
            else:
                event.accept()
            toggling_off = was_selected and bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if isinstance(hit, (ComponentItem, WireItem)) and hit.isSelected() and not toggling_off:
                self._drag_starts = {
                    it.comp.id: it.comp.position
                    for it in self.selectedItems()
                    if isinstance(it, ComponentItem)
                }
                self._wire_drag_starts = {
                    it.wire.id: (it.wire.start, it.wire.end)
                    for it in self.selectedItems()
                    if isinstance(it, WireItem)
                }
                self._drag_press_pos = (pos.x(), pos.y())
                self._last_drag_delta = (0, 0)
                self._active_wire_lines = {}
                self._saved_junctions = list(self._junctions)
                self._set_view_cursor(Qt.CursorShape.ClosedHandCursor)
            else:
                self._reset_drag_state()
            return

        super().mousePressEvent(event)

    def _constrain_drag_delta(self, dx: int, dy: int) -> tuple[int, int]:
        if self._drag_starts or len(self._wire_drag_starts) != 1:
            return dx, dy
        wid, (a, b) = next(iter(self._wire_drag_starts.items()))
        if not (_wire_is_h(a, b) or _wire_is_v(a, b)):
            return dx, dy
        attached = any(
            c.pin_world_pos(p) in (a, b)
            for c in self.doc.components
            for p in self.doc.effective_pins(c)
        ) or any(
            ow.id != wid and (
                point_on_segment(a, ow.start, ow.end) or point_on_segment(b, ow.start, ow.end)
            )
            for ow in self.doc.wires
        )
        if not attached:
            return dx, dy
        return (0, dy) if _wire_is_h(a, b) else (dx, 0)

    def _apply_drag_preview(self, dx: int, dy: int) -> None:
        for cid, old_pos in self._drag_starts.items():
            it = self._comp_items.get(cid)
            if it is not None:
                it.setPos(old_pos[0] + dx, old_pos[1] + dy)
        for wid in self._wire_drag_starts:
            it = self._wire_items.get(wid)
            if it is not None:
                it.setPos(dx, dy)

        comp_deltas = {cid: (dx, dy) for cid in self._drag_starts} if (dx or dy) else {}
        wire_deltas = {wid: (dx, dy) for wid in self._wire_drag_starts} if (dx or dy) else {}
        updates, stubs = compute_connected_wire_updates(self.doc, comp_deltas, wire_deltas)

        new_wire_lines: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {}
        for wid, (ns, ne) in updates.items():
            if wid in self._wire_drag_starts:
                continue
            new_wire_lines[wid] = (ns, ne)
            if self._active_wire_lines.get(wid) != (ns, ne):
                it = self._wire_items.get(wid)
                if it is not None:
                    it.setLine(QLineF(ns[0], ns[1], ne[0], ne[1]))
        wire_by_id = {w.id: w for w in self.doc.wires}
        for wid in self._active_wire_lines:
            if wid not in new_wire_lines and wid not in self._wire_drag_starts:
                it = self._wire_items.get(wid)
                w = wire_by_id.get(wid)
                if it is not None and w is not None:
                    it.setLine(QLineF(w.start[0], w.start[1], w.end[0], w.end[1]))
        self._active_wire_lines = new_wire_lines

        if stubs:
            path = QPainterPath()
            for a, b in stubs:
                path.moveTo(a[0], a[1])
                path.lineTo(b[0], b[1])
            self._stub_preview.setPath(path)
            if self._stub_preview.scene() is not self:
                self.addItem(self._stub_preview)
        else:
            self._clear_stub_preview()

        if dx or dy:
            segs = [
                (ns, ne)
                for w in self.doc.wires
                for ns, ne in (updates.get(w.id, (w.start, w.end)),)
                if ns != ne
            ]
            segs.extend(stubs)
            pin_pts = [
                (wx + comp_deltas.get(c.id, (0, 0))[0], wy + comp_deltas.get(c.id, (0, 0))[1])
                for c in self.doc.components
                for p in self.doc.effective_pins(c)
                for wx, wy in (c.pin_world_pos(p),)
            ]
            self._junctions = _junction_points_from(segs, pin_pts)
            # Highlight live junction snaps where moving pins touch fixed pins or wires.
            self._drag_snap_targets.clear()
            if self.prefs.auto_junction_snap and self._drag_starts:
                fixed_pins = {
                    c.pin_world_pos(p)
                    for c in self.doc.components
                    if c.id not in self._drag_starts
                    for p in self.doc.effective_pins(c)
                }
                for c in self.doc.components:
                    if c.id not in self._drag_starts:
                        continue
                    for p in self.doc.effective_pins(c):
                        wx, wy = c.pin_world_pos(p)
                        mp = (wx + dx, wy + dy)
                        if mp in fixed_pins:
                            self._drag_snap_targets.append((mp, "pin"))
                        elif any(point_on_segment(mp, s0, s1) for s0, s1 in segs if s0 != s1):
                            # Check if this wire wasn't already solely attached to this moving component
                            if any(
                                w.id not in self._wire_drag_starts and point_on_segment(mp, updates.get(w.id, (w.start, w.end))[0], updates.get(w.id, (w.start, w.end))[1])
                                for w in self.doc.wires
                            ):
                                self._drag_snap_targets.append((mp, "wire"))
        elif self._saved_junctions is not None:
            self._junctions = self._saved_junctions
            self._drag_snap_targets.clear()
        self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.ForegroundLayer)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.scenePos()
        if self.mode in ("wire", "place"):
            pin_pt = self._hit_pin(pos)
            gpt = pin_pt if pin_pt is not None else snap_pt(pos.x(), pos.y())
            self._last_cursor_pt = gpt
            if self.mode == "wire":
                new_snap: Optional[tuple[tuple[int, int], str]] = None
                if pin_pt is not None:
                    new_snap = (pin_pt, "pin")
                elif self._hit_wire_point(gpt):
                    new_snap = (gpt, "wire")
                if new_snap != self._snap_target:
                    self._snap_target = new_snap
                    self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.ForegroundLayer)
                if self.wire_start is not None:
                    self._update_wire_preview(gpt)
                event.accept()
                return
            if self.mode == "place":
                self._update_place_preview(gpt)
                event.accept()
                return
        if self._label_drag is not None:
            kind, item_id, _old_off, old_rect, press_pos = self._label_drag
            it = self._comp_items.get(item_id) if kind == "comp" else self._wire_items.get(item_id)
            if it is not None:
                # Snap label offset to a half-grid (5 units) for smooth, clean placement.
                step = max(1, GRID // 2)
                dx = int(round((pos.x() - press_pos.x()) / step)) * step
                dy = int(round((pos.y() - press_pos.y()) / step)) * step
                new_rect = old_rect.translated(dx, dy)
                it.set_label_rect(new_rect)  # type: ignore[attr-defined]
                base_rect = it._default_label_rect  # type: ignore[attr-defined]
                new_off = (int(round(new_rect.x() - base_rect.x())), int(round(new_rect.y() - base_rect.y())))
                self._label_drag_last_offset = new_off if new_off != (0, 0) else None
            event.accept()
            return
        if self._drag_press_pos is not None and (self._drag_starts or self._wire_drag_starts):
            dx, dy = snap_pt(pos.x() - self._drag_press_pos[0], pos.y() - self._drag_press_pos[1])
            dx, dy = self._constrain_drag_delta(dx, dy)
            if (dx, dy) != self._last_drag_delta:
                self._last_drag_delta = (dx, dy)
                self._apply_drag_preview(dx, dy)
            event.accept()
            return
        super().mouseMoveEvent(event)
        if self.mode == "select" and event.buttons() == Qt.MouseButton.NoButton:
            label_hit = self._hit_label_item(pos)
            if label_hit is not None:
                it = label_hit[2]
                if self._hovered_label_item is not it:
                    self._clear_hovered_label()
                    self._hovered_label_item = it
                    it.set_label_hovered(True)  # type: ignore[attr-defined]
                self._set_view_cursor(Qt.CursorShape.SizeAllCursor)
                return
            self._clear_hovered_label()
            transform = self.views()[0].transform() if self.views() else QTransform()
            hit = self.itemAt(pos, transform)
            if hit is None:
                hit = self._pick_wire_near(pos, transform.m11())
            self._set_view_cursor(
                Qt.CursorShape.OpenHandCursor
                if isinstance(hit, (ComponentItem, WireItem))
                else Qt.CursorShape.ArrowCursor
            )

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._label_drag is not None:
            kind, item_id, old_off, _old_rect, _press_pos = self._label_drag
            new_off = self._label_drag_last_offset
            self._reset_drag_state()
            if self.mode == "select":
                label_hit = self._hit_label_item(event.scenePos())
                self._set_view_cursor(
                    Qt.CursorShape.SizeAllCursor if label_hit is not None else Qt.CursorShape.ArrowCursor
                )
            if new_off != old_off:
                self.undo_stack.push(
                    MoveLabelCommand(self.doc, kind, item_id, old_off, new_off, self.rebuild)
                )
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and (self._drag_starts or self._wire_drag_starts):
            dx, dy = self._last_drag_delta or (0, 0)
            comp_deltas = {cid: (dx, dy) for cid in self._drag_starts} if (dx or dy) else {}
            wire_deltas = {wid: (dx, dy) for wid in self._wire_drag_starts} if (dx or dy) else {}
            moves = [
                (cid, self._drag_starts[cid], (self._drag_starts[cid][0] + dx, self._drag_starts[cid][1] + dy))
                for cid in comp_deltas
            ]
            updates, stubs = compute_connected_wire_updates(self.doc, comp_deltas, wire_deltas)
            self._clear_stub_preview()
            self._reset_drag_state()
            if self.mode == "select":
                transform = self.views()[0].transform() if self.views() else QTransform()
                hit = self.itemAt(event.scenePos(), transform)
                if hit is None:
                    hit = self._pick_wire_near(event.scenePos(), transform.m11())
                self._set_view_cursor(
                    Qt.CursorShape.OpenHandCursor
                    if isinstance(hit, (ComponentItem, WireItem))
                    else Qt.CursorShape.ArrowCursor
                )
            if not (moves or updates or stubs):
                return
            wire_by_id = {w.id: w for w in self.doc.wires}
            wire_updates = [
                (wid, wire_by_id[wid].start, wire_by_id[wid].end, ns, ne)
                for wid, (ns, ne) in updates.items()
            ]
            removed_wires = [
                (i, w)
                for i, w in enumerate(self.doc.wires)
                if w.id in updates and updates[w.id][0] == updates[w.id][1] and not w.label
            ]
            removed_ids = {w.id for _, w in removed_wires}
            seen_final: set[tuple[tuple[int, int], tuple[int, int]]] = set()
            for i, w in enumerate(self.doc.wires):
                if w.id in removed_ids:
                    continue
                ns, ne = updates.get(w.id, (w.start, w.end))
                if ns == ne:
                    continue
                key = (min(ns, ne), max(ns, ne))
                if key in seen_final and not w.label:
                    removed_wires.append((i, w))
                    removed_ids.add(w.id)
                else:
                    seen_final.add(key)
            removed_wires.sort(key=lambda pair: pair[0])
            existing_segs = set(seen_final)
            added_wires: list[WireDef] = []
            if stubs:
                used = {w.id for w in self.doc.wires}
                idx = 1
                for a, b in stubs:
                    key = (min(a, b), max(a, b))
                    if a == b or key in existing_segs:
                        continue
                    existing_segs.add(key)
                    while f"w{idx}" in used:
                        idx += 1
                    used.add(f"w{idx}")
                    added_wires.append(WireDef(f"w{idx}", a, b))
            if moves or wire_updates or added_wires or removed_wires:
                self.undo_stack.push(
                    MoveComponentsCommand(
                        self.doc,
                        moves,
                        self.rebuild,
                        wire_updates=wire_updates,
                        added_wires=added_wires,
                        removed_wires=removed_wires,
                    )
                )

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if self.mode == "wire":
            self.wire_start = None
            self._wire_orient_locked = False
            self._update_wire_preview(self._last_cursor_pt)
            event.accept()
            return
        transform = self.views()[0].transform() if self.views() else QTransform()
        item = self.itemAt(event.scenePos(), transform)
        if item is not None:
            self.double_clicked_item.emit(item)
        super().mouseDoubleClickEvent(event)

    def flip_wire_bend(self) -> None:
        self.wire_horizontal_first = not self.wire_horizontal_first
        self._wire_orient_locked = True
        if self.mode == "wire" and self.wire_start is not None:
            self._update_wire_preview(self._last_cursor_pt)

    def reset_label_position(self, item) -> None:
        if isinstance(item, ComponentItem) and item.comp.label_offset:
            self.undo_stack.push(
                MoveLabelCommand(self.doc, "comp", item.comp.id, item.comp.label_offset, None, self.rebuild)
            )
        elif isinstance(item, WireItem) and item.wire.label_offset:
            self.undo_stack.push(
                MoveLabelCommand(self.doc, "wire", item.wire.id, item.wire.label_offset, None, self.rebuild)
            )

    def rotate_selection_or_preview(self, delta: int = 90) -> None:
        if self.mode == "place":
            self.place_rotation = (self.place_rotation + delta) % 360
            self._update_place_preview(self._last_cursor_pt)
            return
        ids = [it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)]
        if ids:
            self.undo_stack.push(RotateComponentCommand(self.doc, ids, delta, self.rebuild))

    def mirror_selection_or_preview(self) -> None:
        if self.mode == "place":
            self.place_mirrored = not self.place_mirrored
            self._update_place_preview(self._last_cursor_pt)
            return
        ids = [it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)]
        if ids:
            self.undo_stack.push(MirrorComponentCommand(self.doc, ids, self.rebuild))

    def delete_selection(self) -> None:
        comp_ids = {it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)}
        wire_ids = {it.wire.id for it in self.selectedItems() if isinstance(it, WireItem)}
        if comp_ids or wire_ids:
            self.undo_stack.push(DeleteItemsCommand(self.doc, comp_ids, wire_ids, self.rebuild))

    def copy_selection(self) -> int:
        global _SCHEMATIC_CLIPBOARD
        comps = [copy.deepcopy(it.comp) for it in self.selectedItems() if isinstance(it, ComponentItem)]
        wires = [copy.deepcopy(it.wire) for it in self.selectedItems() if isinstance(it, WireItem)]
        if not comps and not wires:
            return 0
        payload = {
            "mixsim_schematic_clipboard": 1,
            "components": [c.to_dict() for c in comps],
            "wires": [w.to_dict() for w in wires],
        }
        _SCHEMATIC_CLIPBOARD = payload
        self._paste_count = 0
        try:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(json.dumps(payload))
        except Exception:
            pass
        self.status_hint.emit(f"Copied {len(comps)} component(s) and {len(wires)} wire(s)")
        return len(comps) + len(wires)

    def paste_clipboard(self) -> int:
        global _SCHEMATIC_CLIPBOARD
        payload = _SCHEMATIC_CLIPBOARD
        if payload is None:
            try:
                cb = QApplication.clipboard()
                raw = cb.text() if cb is not None else ""
                if raw and "mixsim_schematic_clipboard" in raw:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict) and parsed.get("mixsim_schematic_clipboard"):
                        payload = parsed
            except Exception:
                payload = None
        if not payload:
            return 0
        self._paste_count += 1
        step = max(GRID, int(round(self.prefs.paste_offset / GRID)) * GRID)
        dx = step * self._paste_count
        dy = step * self._paste_count

        used_comp_ids = {c.id for c in self.doc.components}
        new_comps: list[ComponentDef] = []
        for raw_c in payload.get("components", []):
            c = ComponentDef.from_dict(raw_c)
            sym = self.doc.find_symbol(c.symbol_id)
            if sym and sym.custom_def and sym.custom_def.get("ref_prefix"):
                prefix = str(sym.custom_def["ref_prefix"])
            else:
                prefix = "U" if c.symbol_id == "VERILOG" else ("G" if c.symbol_id == "GND" else c.symbol_id)
            n = 1
            while f"{prefix}{n}" in used_comp_ids:
                n += 1
            c.id = f"{prefix}{n}"
            used_comp_ids.add(c.id)
            c.position = (c.position[0] + dx, c.position[1] + dy)
            new_comps.append(c)

        used_wire_ids = {w.id for w in self.doc.wires}
        new_wires: list[WireDef] = []
        wn = 1
        for raw_w in payload.get("wires", []):
            w = WireDef.from_dict(raw_w)
            while f"w{wn}" in used_wire_ids:
                wn += 1
            w.id = f"w{wn}"
            used_wire_ids.add(w.id)
            w.start = (w.start[0] + dx, w.start[1] + dy)
            w.end = (w.end[0] + dx, w.end[1] + dy)
            new_wires.append(w)

        if not new_comps and not new_wires:
            return 0
        self.undo_stack.push(PasteItemsCommand(self.doc, new_comps, new_wires, self.rebuild))
        self.status_hint.emit(f"Pasted {len(new_comps)} component(s) and {len(new_wires)} wire(s)")
        return len(new_comps) + len(new_wires)

    def duplicate_selection(self) -> int:
        if self.copy_selection() == 0:
            return 0
        return self.paste_clipboard()


_VK_SHORTCUTS = {
    0x52: "R",  # Windows VK_R
    0x4D: "M",  # Windows VK_M
    0x57: "W",  # Windows VK_W
    0x46: "F",  # Windows VK_F
}
_KEY_SHORTCUTS = {
    Qt.Key.Key_R: "R",
    Qt.Key.Key_M: "M",
    Qt.Key.Key_W: "W",
    Qt.Key.Key_F: "F",
}
# Cross-platform fallback for Persian / Arabic QWERTY physical key positions.
_TEXT_SHORTCUTS = {
    "r": "R", "R": "R", "ق": "R",
    "m": "M", "M": "M", "پ": "M", "ئ": "M", "ة": "M",
    "w": "W", "W": "W", "ص": "W",
    "f": "F", "F": "F", "ب": "F",
}


def resolve_canvas_shortcut(event) -> Optional[str]:
    """Resolve physical canvas shortcuts (R/M/W/F) independent of keyboard layout."""
    mods = event.modifiers()
    if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
        return None
    hit = _KEY_SHORTCUTS.get(event.key())
    if hit is not None:
        return hit
    vk = int(event.nativeVirtualKey()) if hasattr(event, "nativeVirtualKey") else 0
    if vk in _VK_SHORTCUTS:
        return _VK_SHORTCUTS[vk]
    txt = event.text() if hasattr(event, "text") else ""
    if txt:
        return _TEXT_SHORTCUTS.get(txt)
    return None


class SchematicView(QGraphicsView):
    def __init__(self, scene: SchematicScene, parent=None) -> None:
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setMouseTracking(True)
        self._pan_pending = False
        self._panning = False
        self._pan_origin = QPointF()
        self._pan_start = QPointF()
        self._zoom_target_scale = 1.6
        self._zoom_start_scale = 1.6
        self._zoom_start_center = QPointF(80, 60)
        self._zoom_target_center: Optional[QPointF] = None
        self._zoom_anchor_view: Optional[QPointF] = None
        self._zoom_anchor_scene: Optional[QPointF] = None
        self._zoom_anim = QVariantAnimation(self)
        self._zoom_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._zoom_anim.valueChanged.connect(self._on_zoom_anim_step)
        self.centerOn(80, 60)
        self.scale(1.6, 1.6)
        scene.mode_changed.connect(self._sync_mode_cursor)

    def stop_zoom_animation(self) -> None:
        if self._zoom_anim.state() == QVariantAnimation.State.Running:
            self._zoom_anim.stop()
        self._zoom_target_scale = float(self.transform().m11())
        self._zoom_target_center = None
        self._zoom_anchor_view = None
        self._zoom_anchor_scene = None

    def resetTransform(self) -> None:  # noqa: N802
        self.stop_zoom_animation()
        super().resetTransform()

    def _on_zoom_anim_step(self, value) -> None:
        t = float(value)
        s = self._zoom_start_scale + (self._zoom_target_scale - self._zoom_start_scale) * t
        s = max(0.2, min(10.0, s))
        prev_anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setTransform(QTransform.fromScale(s, s))
        if self._zoom_target_center is not None:
            cx = self._zoom_start_center.x() + (self._zoom_target_center.x() - self._zoom_start_center.x()) * t
            cy = self._zoom_start_center.y() + (self._zoom_target_center.y() - self._zoom_start_center.y()) * t
            self.centerOn(cx, cy)
        elif self._zoom_anchor_view is not None and self._zoom_anchor_scene is not None:
            cur_scene_pt = self.mapToScene(self._zoom_anchor_view.toPoint())
            delta = cur_scene_pt - self._zoom_anchor_scene
            cur_center = self.mapToScene(self.viewport().rect().center())
            self.centerOn(cur_center - delta)
        self.setTransformationAnchor(prev_anchor)

    def _animate_zoom_to(
        self,
        target_scale: float,
        view_anchor: Optional[QPointF] = None,
        target_center: Optional[QPointF] = None,
        duration_ms: int = 140,
    ) -> None:
        cur_scale = float(self.transform().m11())
        target_scale = max(0.2, min(10.0, target_scale))
        if abs(target_scale - cur_scale) < 1e-4 and target_center is None:
            return
        self._zoom_anim.stop()
        self._zoom_start_scale = cur_scale
        self._zoom_target_scale = target_scale
        self._zoom_start_center = self.mapToScene(self.viewport().rect().center())
        self._zoom_target_center = target_center
        if target_center is None and view_anchor is not None:
            self._zoom_anchor_view = QPointF(view_anchor)
            self._zoom_anchor_scene = self.mapToScene(view_anchor.toPoint())
        else:
            self._zoom_anchor_view = None
            self._zoom_anchor_scene = None
        self._zoom_anim.setDuration(duration_ms)
        self._zoom_anim.setStartValue(0.0)
        self._zoom_anim.setEndValue(1.0)
        self._zoom_anim.start()

    def _sync_mode_cursor(self, mode: str, _symbol_id: str) -> None:
        if mode in ("wire", "place"):
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def focusNextPrevChild(self, next_child: bool) -> bool:  # noqa: N802
        sc: SchematicScene = self.scene()  # type: ignore[assignment]
        if sc.mode == "wire":
            return False
        return super().focusNextPrevChild(next_child)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        sc: SchematicScene = self.scene()  # type: ignore[assignment]
        if self._pan_pending or self._panning:
            self._pan_pending = False
            self._panning = False
            self._sync_mode_cursor(sc.mode, sc.place_symbol_id or "")
        sc.cancel_active_drag()
        super().focusOutEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta_y = event.angleDelta().y()
        if delta_y == 0:
            return
        step = 1.18 if delta_y > 0 else 1.0 / 1.18
        base = (
            self._zoom_target_scale
            if self._zoom_anim.state() == QVariantAnimation.State.Running
            else float(self.transform().m11())
        )
        target = max(0.2, min(10.0, base * step))
        self._animate_zoom_to(target, view_anchor=event.position(), duration_ms=130)

    def zoom_step(self, factor: float) -> None:
        base = (
            self._zoom_target_scale
            if self._zoom_anim.state() == QVariantAnimation.State.Running
            else float(self.transform().m11())
        )
        target = max(0.2, min(10.0, base * factor))
        center_v = QPointF(self.viewport().rect().center())
        self._animate_zoom_to(target, view_anchor=center_v, duration_ms=150)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self.stop_zoom_animation()
            self._pan_pending = True
            self._panning = False
            self._pan_origin = event.position()
            self._pan_start = event.position()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._pan_pending:
            if not self._panning and (event.position() - self._pan_origin).manhattanLength() >= 4:
                self._panning = True
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._panning:
                delta = event.position() - self._pan_start
                self._pan_start = event.position()
                self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - delta.x()))
                self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton and self._pan_pending:
            was_panning = self._panning
            self._pan_pending = False
            self._panning = False
            sc: SchematicScene = self.scene()  # type: ignore[assignment]
            if was_panning:
                self._sync_mode_cursor(sc.mode, sc.place_symbol_id or "")
            elif sc.mode != "select":
                sc.cancel_right_click()
            else:
                self._show_item_context_menu(event.position(), event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _show_item_context_menu(self, view_pos: QPointF, global_pos) -> None:
        sc: SchematicScene = self.scene()  # type: ignore[assignment]
        scene_pos = self.mapToScene(view_pos.toPoint())
        item = sc.itemAt(scene_pos, self.transform())
        if not isinstance(item, (ComponentItem, WireItem)):
            return
        if not item.isSelected():
            sc.clearSelection()
            item.setSelected(True)
        menu = QMenu(self)
        if isinstance(item, ComponentItem):
            menu.addAction("Rotate 90° CW (R)", lambda: sc.rotate_selection_or_preview(90))
            menu.addAction("Rotate 90° CCW (Shift+R)", lambda: sc.rotate_selection_or_preview(-90))
            menu.addAction("Mirror (M)", sc.mirror_selection_or_preview)
            if item.comp.label_offset:
                menu.addAction("Reset Label Position", lambda: sc.reset_label_position(item))
            menu.addAction("Properties...", lambda: sc.double_clicked_item.emit(item))
            menu.addSeparator()
            menu.addAction("Copy (Ctrl+C)", sc.copy_selection)
            menu.addAction("Duplicate (Ctrl+D)", sc.duplicate_selection)
            menu.addAction("Delete (Del)", sc.delete_selection)
        else:
            cross_pt = sc._nearest_bare_crossing(scene_pos)
            gpt = cross_pt if cross_pt is not None else snap_pt(scene_pos.x(), scene_pos.y())
            if cross_pt is not None:
                menu.addAction("Join Crossing (Make Junction)", lambda p=cross_pt: sc.join_crossing_at(p))
                menu.addSeparator()
            elif sc._wire_junction_at(gpt):
                menu.addAction("Split Junction (Separate Wires)", lambda p=gpt: sc.split_junction_at(p))
                menu.addSeparator()
            menu.addAction("Edit Net Label...", lambda: sc.double_clicked_item.emit(item))
            if item.wire.label_offset:
                menu.addAction("Reset Label Position", lambda: sc.reset_label_position(item))
            menu.addSeparator()
            menu.addAction("Copy (Ctrl+C)", sc.copy_selection)
            menu.addAction("Delete (Del)", sc.delete_selection)
        menu.exec(global_pos)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        sc: SchematicScene = self.scene()  # type: ignore[assignment]
        key = event.key()
        if key == Qt.Key.Key_Escape:
            sc.set_mode("select")
            return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Space) and sc.mode == "wire":
            sc.flip_wire_bend()
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            sc.delete_selection()
            return

        shortcut = resolve_canvas_shortcut(event)
        if shortcut == "R":
            delta = -90 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 90
            sc.rotate_selection_or_preview(delta)
        elif shortcut == "M":
            sc.mirror_selection_or_preview()
        elif shortcut == "W":
            sc.set_mode("wire")
        elif shortcut == "F":
            self.fit_all()
        else:
            super().keyPressEvent(event)

    def fit_all(self, animate: bool = True) -> None:
        br = self.scene().itemsBoundingRect()
        if br.isNull():
            self.stop_zoom_animation()
            self.centerOn(0, 0)
            return
        padded = br.adjusted(-50, -50, 50, 50)
        if not animate or not self.isVisible():
            self.stop_zoom_animation()
            self.fitInView(padded, Qt.AspectRatioMode.KeepAspectRatio)
            self._zoom_target_scale = float(self.transform().m11())
            return
        vr = self.viewport().rect()
        if vr.width() <= 0 or vr.height() <= 0:
            self.fitInView(padded, Qt.AspectRatioMode.KeepAspectRatio)
            return
        sx = vr.width() / max(1.0, padded.width())
        sy = vr.height() / max(1.0, padded.height())
        target_scale = max(0.2, min(10.0, min(sx, sy)))
        self._animate_zoom_to(target_scale, target_center=padded.center(), duration_ms=220)


# ---------------------------------------------------------------------------
# Diagnostics Parsing
# ---------------------------------------------------------------------------

def _hint_for_error(text: str) -> str:
    low = text.lower()
    if "missing_symbol" in low:
        return "Add or restore the referenced symbol definition in your workspace 'symbols/' folder."
    if "missing_model_file" in low:
        return "Import the referenced SPICE or Verilog model file into your workspace and re-run."
    if "subckt_pin_mismatch" in low:
        return "Open the symbol in Symbol Editor and match pin_order to the exact .subckt header port list."
    if "verilog_port_mismatch" in low:
        return "Open the symbol in Symbol Editor and click 'Auto-Detect Verilog Ports (Verilator)'."
    if "bus_width_mismatch" in low:
        return "Check that connected bus pins share the same bit width [MSB:LSB]."
    if "digital_driver_conflict" in low:
        return "Only one digital output may drive a net. Disconnect the extra driver."
    if "unpowered_subckt" in low:
        return "Connect the subcircuit power pins (e.g. VCC+/VCC-) to supply rails."
    if "duplicate_ref" in low or "duplicate_component_id" in low:
        return "Rename one of the components in the Inspector so every reference ID is unique."
    if "path_traversal" in low:
        return "Keep all model and symbol paths relative inside the active workspace directory."
    if "invalid_schema" in low:
        return "Validate the schematic or symbol JSON against the schema in schemas/."
    if "timestep too small" in low:
        return "The circuit changed too fast for the solver. Try switching Solver to 'High Stability (Gear)' and click Retry Sim, or add a small resistor in series with switches/capacitors."
    if "singular matrix" in low:
        return "Part of the circuit isn't grounded or two voltage sources fight each other. Check for missing Ground (GND), unconnected pins, or shorted supplies."
    if "no convergence" in low or "gmin stepping" in low or "source stepping" in low:
        return "The solver couldn't find a starting voltage. Switch Solver to 'Convergence Assist (Gmin)' and click Retry Sim."
    if "missing_model" in low or "requires a spice model" in low:
        return "Set a Model name in the Inspector (e.g. 1N4148, 1N4007, 2N2222, 2N7000, SW_IDEAL)."
    if "error on line" in low or "circuit not parsed" in low or "too few parameters" in low:
        return "Check the highlighted component's value or SPICE model name in the Inspector."
    if "unable to find definition of model" in low or "unknown model" in low:
        return "The selected part model name wasn't found. Try a standard name like 1N4148, 1N4007, 2N2222, 2N7000, or SW_IDEAL."
    if "floating pin" in low or "floating_pin" in low:
        return "A component pin isn't wired to anything. Connect the highlighted pin with the Wire tool (W)."
    if "missing_ground" in low or "missing a ground" in low:
        return "Every circuit needs a 0 V reference. Place a GND symbol from the Parts list and wire it to your negative rail."
    if "short_circuit" in low:
        return "Two outputs or a voltage source are shorted together. Remove the extra wire or add a series resistor."
    if "verilator" in low and ("not found" in low or "error" in low):
        return "Check that Verilator is installed and fix any syntax error shown in the Verilog file."
    if "syntax error" in low or "%error" in low:
        return "There is a syntax mistake in your Verilog file. Click 'Edit' on the Verilog block to fix it."
    if "port" in low and ("mismatch" in low or "not found" in low):
        return "The schematic pins don't match the Verilog module ports. Select the Verilog block and click 'Sync Pins from Verilog'."
    return ""


@dataclass
class ConsoleIssue:
    severity: str
    code: str
    message: str
    comp_ids: list[str] = field(default_factory=list)
    pin_id: str = ""
    net_name: str = ""
    hint: str = ""


def parse_console_diagnostics(output_text: str, doc: Optional[SchematicDoc] = None) -> list[ConsoleIssue]:
    issues: list[ConsoleIssue] = []
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    diag_re = re.compile(r"^\[(ERROR|WARN|INFO)\]\s+\[([A-Z0-9_]+)\](?:\s+(.*))?$")
    comp_by_lower = {c.id.lower(): c.id for c in doc.components} if doc else {}
    model_to_comps: dict[str, list[str]] = {}
    if doc:
        for c in doc.components:
            if c.model_name:
                model_to_comps.setdefault(c.model_name.lower(), []).append(c.id)

    for raw_line in output_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = diag_re.match(line)
        if m:
            sev, code, rest = m.group(1), m.group(2), m.group(3) or ""
            comp_m = re.search(r"\bcomp=([A-Za-z0-9_.:-]+)", rest)
            pin_m = re.search(r"\bpin=([A-Za-z0-9_.\[\]+-]+)", rest)
            net_m = re.search(r"\bnet=([A-Za-z0-9_.\[\]]+)", rest)
            msg_m = re.search(r"\bmsg=(.*?)(?:\s+sug=|$)", rest)
            sug_m = re.search(r"\bsug=(.*)$", rest)
            cids = [comp_m.group(1)] if comp_m else []
            msg = msg_m.group(1).strip() if msg_m else rest.strip()
            sug = sug_m.group(1).strip() if sug_m else ""
            key = (code, msg, tuple(cids))
            if key not in seen:
                seen.add(key)
                issues.append(ConsoleIssue(
                    severity=sev,
                    code=code,
                    message=msg,
                    comp_ids=cids,
                    pin_id=pin_m.group(1) if pin_m else "",
                    net_name=net_m.group(1) if net_m else "",
                    hint=sug or _hint_for_error(f"{code} {msg}"),
                ))
            continue

        low = line.lower()
        if line.startswith("[convergence]"):
            issues.append(ConsoleIssue("INFO", "CONVERGENCE", line))
        elif line.startswith("Error:") or any(
            k in low for k in (
                "timestep too small", "singular matrix", "no convergence",
                "unable to find definition of model", "error on line", "circuit not parsed",
            )
        ):
            clean_msg = re.sub(r"^(?:Error:\s*)+", "", line, flags=re.IGNORECASE).strip() or line
            cids = []
            for tok in re.findall(
                r'(?:trouble with (?:node )?|check node |definition of model |error on line \d+(?: or its substitute)?\s*:\s*)"?([A-Za-z0-9_.\[\]-]+)"?',
                line,
                flags=re.IGNORECASE,
            ):
                clean = re.sub(r"-instance$", "", tok, flags=re.IGNORECASE).lower()
                if clean in comp_by_lower and comp_by_lower[clean] not in cids:
                    cids.append(comp_by_lower[clean])
                for cid in model_to_comps.get(clean, []):
                    if cid not in cids:
                        cids.append(cid)
            key = ("SIM_ERROR", clean_msg, tuple(cids))
            if key not in seen:
                seen.add(key)
                issues.append(ConsoleIssue(
                    severity="ERROR",
                    code="SIM_ERROR",
                    message=clean_msg,
                    comp_ids=cids,
                    hint=_hint_for_error(clean_msg),
                ))
    return issues


# ---------------------------------------------------------------------------
# Dialogs, Verilog Window & Multi-Tab State
# ---------------------------------------------------------------------------

def starter_doc_for_template(template_name: str) -> SchematicDoc:
    if "Mixed-Signal" in template_name or "Clock" in template_name:
        return make_mixed_signal_example()
    if "Blank" in template_name or "Empty" in template_name:
        return SchematicDoc(title="Main Schematic")
    return make_rc_example()


def parse_verilog_ports(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Parse module name and ANSI input/output/inout ports from Verilog/SystemVerilog."""
    cleaned = re.sub(r"//.*", "", text)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
    m = re.search(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:#\s*\([^;]*?\)\s*)?\((.*?)\)\s*;", cleaned, flags=re.DOTALL)
    if not m:
        nm = re.search(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_]*)", cleaned)
        return (nm.group(1) if nm else ""), []
    mod_name = m.group(1)
    ports: list[tuple[str, str]] = []
    cur_dir = "input"
    for raw_item in m.group(2).split(","):
        tok = raw_item.strip()
        if not tok:
            continue
        tok = re.sub(r"=.*$", "", tok).strip()
        dm = re.match(r"^(input|output|inout)\b", tok)
        if dm:
            cur_dir = dm.group(1)
        ident_m = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*$", tok)
        if ident_m:
            ports.append((cur_dir, ident_m.group(1)))
    return mod_name, ports


class _VerilogHighlighter(QSyntaxHighlighter):
    """Lightweight syntax highlighter for Verilog / SystemVerilog editor windows."""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self._rules: list[tuple[re.Pattern[str], QTextCharFormat]] = []

        def fmt(color: str, bold: bool = False) -> QTextCharFormat:
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.Weight.Bold)
            return f

        kw = r"\b(?:module|endmodule|input|output|inout|logic|wire|reg|always_ff|always_comb|always|begin|end|if|else|case|endcase|assign|parameter|localparam|posedge|negedge|default|for|integer)\b"
        self._rules.append((re.compile(kw), fmt("#4cc9f0", True)))
        self._rules.append((re.compile(r"\b\d+'[bBhHdDoO][0-9a-fA-F_xXzZ]+\b|\b\d+\b"), fmt("#ffd166")))
        self._rules.append((re.compile(r"//.*"), fmt("#6f829c")))

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        for regex, fmt in self._rules:
            for m in regex.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)


class VerilogEditorWindow(QMainWindow):
    """Non-modal Verilog/SystemVerilog code editor with live port preview."""

    file_saved = pyqtSignal(Path)

    def __init__(self, path: Path, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.path = path.resolve()
        self.setWindowTitle(f"MixSim HDL Editor — {self.path.name}")
        if _APP_ICON.exists():
            self.setWindowIcon(QIcon(str(_APP_ICON)))
        set_window_app_id(
            self,
            "mixsim.hdl",
            _APP_ICON if _APP_ICON.exists() else None,
            "MixSim HDL Editor",
        )
        self.resize(740, 520)
        self.setStyleSheet(DARK_STYLESHEET)

        tb = QToolBar("HDL")
        tb.setMovable(False)
        save_act = QAction("Save", self)
        save_act.setShortcut("Ctrl+S")
        save_act.triggered.connect(self.save_file)
        tmpl_act = QAction("Insert Template", self)
        tmpl_act.triggered.connect(self._insert_template)
        tb.addActions([save_act, tmpl_act])
        self.addToolBar(tb)

        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        self.editor = QPlainTextEdit()
        self.editor.setFont(QFont("Consolas", 10))
        self.editor.setPlainText(self.path.read_text(encoding="utf-8") if self.path.is_file() else "")
        self._highlighter = _VerilogHighlighter(self.editor.document())
        self.editor.textChanged.connect(self._update_port_summary)
        lay.addWidget(self.editor, stretch=1)

        self.port_lbl = QLabel("")
        self.port_lbl.setStyleSheet("color: #9fb0c7; padding: 2px 4px;")
        lay.addWidget(self.port_lbl)
        self.setCentralWidget(wrap)
        self.setStatusBar(QStatusBar())
        self._update_port_summary()

    def _update_port_summary(self) -> None:
        mod_name, ports = parse_verilog_ports(self.editor.toPlainText())
        if not mod_name:
            self.port_lbl.setText("Tip: define a module like `module my_block(input logic clk, output logic q);`")
            return
        ins = [n for d, n in ports if d == "input"]
        outs = [n for d, n in ports if d in ("output", "inout")]
        self.port_lbl.setText(
            f"Module: {mod_name}   |   Inputs: {', '.join(ins) or 'none'}   |   Outputs: {', '.join(outs) or 'none'}"
        )

    def _insert_template(self) -> None:
        stem = re.sub(r"[^A-Za-z0-9_]", "_", self.path.stem) or "my_block"
        if stem[0].isdigit():
            stem = "mod_" + stem
        self.editor.setPlainText(
            f"module {stem}(\n"
            f"    input logic clk,\n"
            f"    output logic q\n"
            f");\n"
            f"    always_ff @(posedge clk) q <= ~q;\n"
            f"endmodule\n"
        )

    def save_file(self) -> bool:
        try:
            self.path.write_text(self.editor.toPlainText(), encoding="utf-8")
        except Exception as exc:
            QMessageBox.critical(self, "Save Error", str(exc))
            return False
        self.statusBar().showMessage(f"Saved {self.path.name}")
        self.file_saved.emit(self.path)
        return True


@dataclass
class SchematicTab:
    doc: SchematicDoc
    path: Optional[Path]
    undo_stack: QUndoStack
    scene: SchematicScene
    view: SchematicView
    error_comp_ids: set[str] = field(default_factory=set)


class _NewWorkspaceDialog(QDialog):
    def __init__(self, default_parent: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Workspace")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        intro = QLabel("A workspace keeps all your schematics, Verilog modules, and simulation waveforms together.")
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #9fb0c7;")
        lay.addWidget(intro)

        form = QFormLayout()
        self.name_edit = QLineEdit("my_project")
        self.dir_edit = QLineEdit(str(default_parent))
        browse_btn = QPushButton("...")
        browse_btn.setFixedWidth(30)
        browse_btn.clicked.connect(self._browse)
        drow = QHBoxLayout()
        drow.addWidget(self.dir_edit)
        drow.addWidget(browse_btn)

        self.template_combo = QComboBox()
        self.template_combo.addItems(["RC Low-Pass Filter", "Mixed-Signal Clock + RC", "Blank Schematic"])

        form.addRow("Workspace Name", self.name_edit)
        form.addRow("Folder Location", drow)
        form.addRow("First Schematic", self.template_combo)
        lay.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Workspace Parent Folder", self.dir_edit.text())
        if chosen:
            self.dir_edit.setText(chosen)

    def values(self) -> tuple[Path, str, str]:
        return Path(self.dir_edit.text().strip()), self.name_edit.text().strip(), self.template_combo.currentText()


class _NewSchematicDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Schematic")
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit("sheet2")
        self.template_combo = QComboBox()
        self.template_combo.addItems(["Blank Schematic", "RC Low-Pass Filter", "Mixed-Signal Clock + RC"])
        form.addRow("Schematic Name", self.name_edit)
        form.addRow("Template", self.template_combo)
        lay.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self.name_edit.text().strip(), self.template_combo.currentText()


class _WelcomeDialog(QDialog):
    """Workspace-first startup prompt when Schematic Editor launches without a workspace path."""

    def __init__(self, settings: QSettings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("MixSim — Open or Create Workspace")
        self.setMinimumSize(560, 380)
        self.setStyleSheet(DARK_STYLESHEET)
        self.settings = settings
        self.chosen_workspace: Optional[Workspace] = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        hdr = QLabel("Welcome to MixSim")
        hdr.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        hdr.setStyleSheet("color: #4cc9f0;")
        sub = QLabel("Start by creating a workspace or opening an existing one. You can add multiple schematics inside each workspace.")
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #9fb0c7;")
        lay.addWidget(hdr)
        lay.addWidget(sub)

        btns = QHBoxLayout()
        new_btn = QPushButton("Create New Workspace…")
        new_btn.setMinimumHeight(34)
        new_btn.clicked.connect(self._create_ws)
        open_btn = QPushButton("Open Existing Workspace…")
        open_btn.setMinimumHeight(34)
        open_btn.clicked.connect(self._open_ws)
        btns.addWidget(new_btn)
        btns.addWidget(open_btn)
        lay.addLayout(btns)

        lay.addWidget(QLabel("Recent Workspaces:"))
        self.rec_list = QListWidget()
        raw = self.settings.value("recent_workspaces", [])
        if isinstance(raw, str):
            raw = [raw] if raw else []
        for p_str in [p for p in raw if Path(p).is_dir()][:MAX_RECENT_WORKSPACES]:
            it = QListWidgetItem(f"{Path(p_str).name}\n{p_str}")
            it.setData(Qt.ItemDataRole.UserRole, p_str)
            self.rec_list.addItem(it)
        self.rec_list.itemDoubleClicked.connect(self._open_recent)
        lay.addWidget(self.rec_list, stretch=1)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        cancel_btn = QPushButton("Exit")
        cancel_btn.clicked.connect(self.reject)
        close_row.addWidget(cancel_btn)
        lay.addLayout(close_row)

    def _create_ws(self) -> None:
        default_parent = Path(str(self.settings.value("last_ws_parent", str(Path.home() / "MixSimWorkspaces"))))
        dlg = _NewWorkspaceDialog(default_parent, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        parent_dir, name, template = dlg.values()
        try:
            ws = create_workspace(parent_dir, name, starter_doc_for_template(template).to_json_string())
        except Exception as exc:
            QMessageBox.critical(self, "Workspace Error", str(exc))
            return
        self.settings.setValue("last_ws_parent", str(parent_dir))
        self.chosen_workspace = ws
        self.accept()

    def _open_ws(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Open MixSim Workspace Folder")
        if not folder:
            return
        p = Path(folder)
        try:
            ws = open_workspace(p) if (p / WORKSPACE_FILE).is_file() else init_workspace(p)
        except Exception as exc:
            QMessageBox.critical(self, "Workspace Error", str(exc))
            return
        self.chosen_workspace = ws
        self.accept()

    def _open_recent(self, item: QListWidgetItem) -> None:
        p = Path(str(item.data(Qt.ItemDataRole.UserRole)))
        try:
            self.chosen_workspace = open_workspace(p) if (p / WORKSPACE_FILE).is_file() else init_workspace(p)
        except Exception as exc:
            QMessageBox.critical(self, "Workspace Error", str(exc))
            return
        self.accept()


# ---------------------------------------------------------------------------
# Main Window
# ---------------------------------------------------------------------------

class SchematicEditorWindow(QMainWindow):
    file_saved = pyqtSignal(Path)
    simulation_finished = pyqtSignal(Path)

    def __init__(
        self,
        initial_path: Optional[str | Path] = None,
        workspace: Optional[Workspace] = None,
    ) -> None:
        super().__init__()
        if _APP_ICON.exists():
            self.setWindowIcon(QIcon(str(_APP_ICON)))
        set_window_app_id(
            self,
            "mixsim.schematic",
            _APP_ICON if _APP_ICON.exists() else None,
            "MixSim Schematic Editor",
        )
        self.resize(1340, 840)
        self.setStyleSheet(DARK_STYLESHEET)

        self.settings = QSettings("MixSim", "SchematicEditor")
        self.workspace: Optional[Workspace] = workspace
        self.undo_group = QUndoGroup(self)
        self._tabs: list[SchematicTab] = []
        self._proc: Optional[QProcess] = None
        self._sim_tmpdir: Optional[tempfile.TemporaryDirectory[str]] = None
        self._sim_out_bin: Optional[Path] = None
        self._waveform_win = None
        self._extra_wf_wins: list[QMainWindow] = []
        self._child_windows: list[QMainWindow] = []
        self._verilog_wins: dict[Path, VerilogEditorWindow] = {}
        self._hub_win = None
        self._inspected_comp_id: Optional[str] = None
        self._inspected_wire_id: Optional[str] = None

        self.sch_tabs = QTabWidget()
        self.sch_tabs.setTabsClosable(True)
        self.sch_tabs.setMovable(False)
        self.sch_tabs.setDocumentMode(True)
        self.sch_tabs.currentChanged.connect(self._on_tab_changed)
        self.sch_tabs.tabCloseRequested.connect(self._close_tab_at)
        self.sch_tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sch_tabs.tabBar().customContextMenuRequested.connect(self._on_tab_context_menu)
        self.setCentralWidget(self.sch_tabs)

        self._custom_symbols: dict[str, SymbolDef] = {}
        self._custom_param_widgets: dict[str, tuple[str, QWidget]] = {}
        self._symbol_editor_wins: list[QMainWindow] = []
        self._build_actions_and_menus()
        self._build_docks()

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready — press F7 to simulate")
        self._refresh_project_tree()
        self.refresh_symbol_library()

        if initial_path:
            p = Path(initial_path)
            if p.is_dir() or p.name in (WORKSPACE_FILE_V2, WORKSPACE_FILE):
                self.open_workspace_path(p)
            else:
                self.load_file(p, check_dirty=False)
                if self.workspace is not None:
                    self._refresh_project_tree()
                    self.refresh_symbol_library()
        else:
            self._open_tab(make_rc_example(), None, fit=True)

    # ---- Active tab properties (preserve single-sheet API compatibility) ----

    def _active_tab(self) -> Optional[SchematicTab]:
        if sip.isdeleted(self) or sip.isdeleted(self.sch_tabs):
            return None
        idx = self.sch_tabs.currentIndex()
        if 0 <= idx < len(self._tabs):
            return self._tabs[idx]
        return self._tabs[0] if self._tabs else None

    @property
    def doc(self) -> SchematicDoc:
        tab = self._active_tab()
        assert tab is not None
        return tab.doc

    @doc.setter
    def doc(self, value: SchematicDoc) -> None:
        tab = self._active_tab()
        if tab is not None:
            tab.doc = value
            tab.scene.doc = value

    @property
    def current_path(self) -> Optional[Path]:
        tab = self._active_tab()
        return tab.path if tab is not None else None

    @current_path.setter
    def current_path(self, value: Optional[Path]) -> None:
        tab = self._active_tab()
        if tab is not None:
            tab.path = value
            self._update_tab_label(tab)

    @property
    def undo_stack(self) -> QUndoStack:
        tab = self._active_tab()
        assert tab is not None
        return tab.undo_stack

    @property
    def scene(self) -> SchematicScene:
        tab = self._active_tab()
        assert tab is not None
        return tab.scene

    @property
    def view(self) -> SchematicView:
        tab = self._active_tab()
        assert tab is not None
        return tab.view

    # ---- Tab Management ----

    def _tab_display_name(self, tab: SchematicTab) -> str:
        name = tab.path.name if tab.path else (tab.doc.title or "Untitled")
        dirty = not sip.isdeleted(tab.undo_stack) and not tab.undo_stack.isClean()
        return f"{name}*" if dirty else name

    def _update_tab_label(self, tab: SchematicTab) -> None:
        if sip.isdeleted(self) or sip.isdeleted(self.sch_tabs):
            return
        idx = self.sch_tabs.indexOf(tab.view)
        if idx >= 0:
            self.sch_tabs.setTabText(idx, self._tab_display_name(tab))
            if tab.path:
                self.sch_tabs.setTabToolTip(idx, str(tab.path))

    def _open_tab(
        self,
        doc: SchematicDoc,
        path: Optional[Path],
        fit: bool = True,
        make_active: bool = True,
    ) -> SchematicTab:
        stack = QUndoStack(self)
        self.undo_group.addStack(stack)
        scene = SchematicScene(doc, stack, self)
        view = SchematicView(scene)
        tab = SchematicTab(doc=doc, path=path, undo_stack=stack, scene=scene, view=view)
        self._tabs.append(tab)

        stack.cleanChanged.connect(lambda _c, t=tab: (self._update_tab_label(t), self._update_title()))
        scene.selectionChanged.connect(lambda t=tab: self._refresh_inspector() if t is self._active_tab() else None)
        scene.selection_changed_info.connect(lambda t=tab: self._refresh_inspector() if t is self._active_tab() else None)
        scene.status_hint.connect(lambda s, t=tab: self.statusBar().showMessage(s) if t is self._active_tab() else None)
        scene.mode_changed.connect(lambda m, sid, t=tab: self._on_mode_changed(m, sid) if t is self._active_tab() else None)
        scene.double_clicked_item.connect(lambda item, t=tab: self._on_double_click(item) if t is self._active_tab() else None)

        idx = self.sch_tabs.addTab(view, self._tab_display_name(tab))
        if path:
            self.sch_tabs.setTabToolTip(idx, str(path))
        if make_active:
            self.sch_tabs.setCurrentIndex(idx)
            self.undo_group.setActiveStack(stack)
            self._update_title()
            self._refresh_inspector()
        if fit:
            view.fit_all()
        self._persist_open_tabs()
        return tab

    def _on_tab_changed(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._tabs):
            return
        tab = self._tabs[idx]
        if not sip.isdeleted(tab.undo_stack):
            self.undo_group.setActiveStack(tab.undo_stack)
        self._on_mode_changed(tab.scene.mode, tab.scene.place_symbol_id or "")
        self._update_title()
        self._refresh_inspector()
        if self.workspace and tab.path is not None:
            self.workspace.set_active_schematic(tab.path)
            self._refresh_project_tree()

    def _persist_open_tabs(self) -> None:
        if not self.workspace:
            return
        paths = [t.path for t in self._tabs if t.path is not None]
        if paths:
            self.workspace.set_open_schematics(paths)

    def _close_tab_at(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._tabs):
            return
        tab = self._tabs[idx]
        if not self._confirm_discard_tab(tab):
            return
        self.sch_tabs.removeTab(idx)
        self._tabs.pop(idx)
        if not sip.isdeleted(tab.undo_stack):
            self.undo_group.removeStack(tab.undo_stack)
        tab.view.deleteLater()
        if not self._tabs:
            self._open_tab(SchematicDoc(title="Untitled Schematic"), None, fit=True)
        self._persist_open_tabs()
        self._refresh_project_tree()
        self._update_title()

    def _on_tab_context_menu(self, pos) -> None:
        idx = self.sch_tabs.tabBar().tabAt(pos)
        if idx < 0 or idx >= len(self._tabs):
            return
        tab = self._tabs[idx]
        menu = QMenu(self)
        if tab.path is not None:
            menu.addAction("Open in New Window", lambda p=tab.path: self._open_schematic_in_new_window(p))
        menu.addAction("Save", lambda t=tab: self._save_tab(t))
        menu.addSeparator()
        menu.addAction("Close Tab", lambda i=idx: self._close_tab_at(i))
        menu.exec(self.sch_tabs.tabBar().mapToGlobal(pos))

    def _open_schematic_in_new_window(self, path: Path) -> None:
        win = SchematicEditorWindow(path, workspace=self.workspace)
        self._child_windows.append(win)
        win.show()
        win.raise_()

    # ---- Title & dirty state ----

    def _update_title(self) -> None:
        tab = self._active_tab()
        if tab is None or sip.isdeleted(self) or sip.isdeleted(tab.undo_stack):
            return
        parts = ["MixSim"]
        if self.workspace:
            parts.append(f"[{self.workspace.name}]")
        name = tab.path.name if tab.path else tab.doc.title
        mark = "*" if not tab.undo_stack.isClean() else ""
        parts.append(f"{name}{mark}")
        self.setWindowTitle(" — ".join(parts))

    def _confirm_discard_tab(self, tab: SchematicTab) -> bool:
        if sip.isdeleted(tab.undo_stack) or tab.undo_stack.isClean():
            return True
        name = tab.path.name if tab.path else tab.doc.title
        res = QMessageBox.question(
            self,
            "Unsaved Changes",
            f"Save changes to '{name}'?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if res == QMessageBox.StandardButton.Cancel:
            return False
        if res == QMessageBox.StandardButton.Save:
            return self._save_tab(tab)
        return True

    def _confirm_discard(self) -> bool:
        tab = self._active_tab()
        return True if tab is None else self._confirm_discard_tab(tab)

    def _confirm_discard_all(self) -> bool:
        for tab in list(self._tabs):
            if not self._confirm_discard_tab(tab):
                return False
        return True

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._confirm_discard_all():
            event.ignore()
            return
        self.stop_simulation()
        super().closeEvent(event)

    # ---- Menus & Toolbar ----

    def _build_actions_and_menus(self) -> None:
        hub_act = QAction("Project Hub...", self)
        hub_act.triggered.connect(self._open_project_hub)

        new_ws_act = QAction("New Workspace...", self)
        new_ws_act.setShortcut("Ctrl+Shift+N")
        new_ws_act.triggered.connect(self._new_workspace_dialog)

        open_ws_act = QAction("Open Workspace...", self)
        open_ws_act.setShortcut("Ctrl+Shift+O")
        open_ws_act.triggered.connect(self._open_workspace_dialog)

        close_ws_act = QAction("Close Workspace", self)
        close_ws_act.triggered.connect(self._close_workspace)

        new_act = QAction("New Schematic", self)
        new_act.setShortcut("Ctrl+N")
        new_act.triggered.connect(self._new_schematic_action)

        open_act = QAction("Open Schematic...", self)
        open_act.setShortcut("Ctrl+O")
        open_act.triggered.connect(self._open_dialog)

        save_act = QAction("Save", self)
        save_act.setShortcut("Ctrl+S")
        save_act.triggered.connect(self._save)

        save_all_act = QAction("Save All", self)
        save_all_act.setShortcut("Ctrl+Alt+S")
        save_all_act.triggered.connect(self._save_all)

        save_as_act = QAction("Save As...", self)
        save_as_act.setShortcut("Ctrl+Shift+S")
        save_as_act.triggered.connect(self._save_as)

        ex_rc_act = QAction("Example: RC Low-Pass Filter", self)
        ex_rc_act.triggered.connect(self._load_rc_example)

        ex_mix_act = QAction("Example: Digital Clock + RC Filter", self)
        ex_mix_act.triggered.connect(self._load_mixed_example)

        open_wf_act = QAction("Open Waveform Viewer", self)
        open_wf_act.triggered.connect(self._open_blank_waveform_window)

        exit_act = QAction("Exit", self)
        exit_act.triggered.connect(self.close)

        undo_act = self.undo_group.createUndoAction(self, "Undo")
        undo_act.setShortcut("Ctrl+Z")
        redo_act = self.undo_group.createRedoAction(self, "Redo")
        redo_act.setShortcut("Ctrl+Y")

        copy_act = QAction("Copy", self)
        copy_act.setShortcut("Ctrl+C")
        copy_act.triggered.connect(lambda: self.scene.copy_selection())

        paste_act = QAction("Paste", self)
        paste_act.setShortcut("Ctrl+V")
        paste_act.triggered.connect(lambda: self.scene.paste_clipboard())

        dup_act = QAction("Duplicate", self)
        dup_act.setShortcut("Ctrl+D")
        dup_act.triggered.connect(lambda: self.scene.duplicate_selection())

        prefs_act = QAction("Preferences...", self)
        prefs_act.setShortcut("Ctrl+,")
        prefs_act.triggered.connect(self._open_preferences)

        self.select_act = QAction("Select", self)
        self.select_act.setCheckable(True)
        self.select_act.setChecked(True)
        self.select_act.triggered.connect(lambda: self.scene.set_mode("select"))

        self.wire_act = QAction("Wire (W)", self)
        self.wire_act.setCheckable(True)
        self.wire_act.triggered.connect(lambda: self.scene.set_mode("wire"))

        rot_act = QAction("Rotate (R)", self)
        rot_act.triggered.connect(lambda: self.scene.rotate_selection_or_preview(90))

        mir_act = QAction("Mirror (M)", self)
        mir_act.triggered.connect(lambda: self.scene.mirror_selection_or_preview())

        del_act = QAction("Delete", self)
        del_act.triggered.connect(lambda: self.scene.delete_selection())

        zoom_in_act = QAction("Zoom In", self)
        zoom_in_act.triggered.connect(lambda: self.view.zoom_step(1.2))
        zoom_out_act = QAction("Zoom Out", self)
        zoom_out_act.triggered.connect(lambda: self.view.zoom_step(1.0 / 1.2))
        fit_act = QAction("Fit (F)", self)
        fit_act.triggered.connect(lambda: self.view.fit_all())

        self.show_labels_act = QAction("Show Labels", self)
        self.show_labels_act.setCheckable(True)
        self.show_labels_act.setChecked(load_preferences().show_labels)
        self.show_labels_act.setShortcut("L")
        self.show_labels_act.setToolTip("Show or hide component and net labels (L)")
        self.show_labels_act.toggled.connect(self._toggle_show_labels)

        self.sim_act = QAction("Simulate (F7)", self)
        self.sim_act.setShortcut("F7")
        self.sim_act.triggered.connect(lambda: self.run_simulation())

        self.stop_act = QAction("Stop", self)
        self.stop_act.setEnabled(False)
        self.stop_act.triggered.connect(self.stop_simulation)

        fm = self.menuBar().addMenu("&File")
        fm.addActions([hub_act, new_ws_act, open_ws_act])
        self.recent_menu = fm.addMenu("Recent Workspaces")
        self._rebuild_recent_menu()
        fm.addAction(close_ws_act)
        fm.addSeparator()
        fm.addActions([new_act, open_act, save_act, save_all_act, save_as_act])
        fm.addSeparator()
        fm.addActions([ex_rc_act, ex_mix_act])
        fm.addSeparator()
        fm.addAction(exit_act)

        em = self.menuBar().addMenu("&Edit")
        em.addActions([undo_act, redo_act])
        em.addSeparator()
        em.addActions([copy_act, paste_act, dup_act])
        em.addSeparator()
        em.addActions([self.select_act, self.wire_act, rot_act, mir_act, del_act])
        em.addSeparator()
        em.addAction(prefs_act)

        vm = self.menuBar().addMenu("&View")
        vm.addActions([zoom_in_act, zoom_out_act, fit_act])
        vm.addSeparator()
        vm.addAction(self.show_labels_act)

        self.window_menu = self.menuBar().addMenu("&Window")
        self.window_menu.addAction("New Schematic Window", lambda: self._open_schematic_in_new_window(self.current_path) if self.current_path else None)
        self.window_menu.addAction(open_wf_act)
        self.window_menu.addAction(hub_act)

        sm = self.menuBar().addMenu("&Simulate")
        sm.addActions([self.sim_act, self.stop_act])

        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.addActions([new_act, open_act, save_act, save_all_act])
        tb.addSeparator()
        tb.addActions([undo_act, redo_act])
        tb.addSeparator()
        tb.addActions([self.select_act, self.wire_act, rot_act, mir_act, del_act, fit_act, self.show_labels_act])
        tb.addSeparator()
        tb.addActions([self.sim_act, self.stop_act])
        self.addToolBar(tb)

    def _toggle_show_labels(self, visible: bool) -> None:
        for t in self._tabs:
            if not sip.isdeleted(t.scene):
                t.scene.set_show_labels(visible)

    def _open_preferences(self) -> None:
        dlg = PreferencesDialog(self, on_apply=self.apply_preferences)
        dlg.exec()

    def apply_preferences(self, prefs: MixSimPreferences) -> None:
        if hasattr(self, "show_labels_act"):
            self.show_labels_act.blockSignals(True)
            self.show_labels_act.setChecked(prefs.show_labels)
            self.show_labels_act.blockSignals(False)
        for t in self._tabs:
            if not sip.isdeleted(t.scene):
                t.scene.apply_preferences(prefs)

    def _open_project_hub(self) -> None:
        from app import MixSimWindow

        if self._hub_win is None:
            self._hub_win = MixSimWindow()
        self._hub_win.show()
        self._hub_win.raise_()

    def _open_blank_waveform_window(self) -> None:
        from waveform_viewer import WaveformAnalyzerWindow

        win = WaveformAnalyzerWindow()
        self._extra_wf_wins.append(win)
        win.show()

    def _on_mode_changed(self, mode: str, symbol_id: str) -> None:
        self.select_act.setChecked(mode == "select")
        self.wire_act.setChecked(mode == "wire")
        if hasattr(self, "parts_group"):
            if mode != "place":
                self.parts_group.setExclusive(False)
                btn = self.parts_group.checkedButton()
                if btn is not None:
                    btn.setChecked(False)
                self.parts_group.setExclusive(True)
            elif symbol_id:
                btn = self._part_buttons.get(symbol_id)
                if btn is not None:
                    btn.setChecked(True)
        if mode in ("place", "wire"):
            self.view.setFocus()

    def _filter_parts(self, query: str) -> None:
        q = query.strip().lower()
        for _cat_lbl, cat_grid, items in self._part_categories:
            any_visible = False
            for sym_id, sym_name, btn in items:
                show = (not q) or (q in sym_id.lower()) or (q in sym_name.lower())
                btn.setVisible(show)
                if show:
                    any_visible = True
            _cat_lbl.setVisible(any_visible)
            cat_grid.setVisible(any_visible)
        if hasattr(self, "_custom_sym_items"):
            any_custom = False
            for sym_id, sym_name, btn in self._custom_sym_items:
                show = (not q) or (q in sym_id.lower()) or (q in sym_name.lower())
                btn.setVisible(show)
                if show:
                    any_custom = True
            self._custom_sym_lbl.setVisible(any_custom)
            self._custom_sym_wrap.setVisible(any_custom)

    def _open_new_symbol_editor(self) -> None:
        from symbol_editor import SymbolEditorWindow

        win = SymbolEditorWindow(workspace=self.workspace)
        win.symbol_saved.connect(lambda _p, _id: self.refresh_symbol_library())
        self._symbol_editor_wins.append(win)
        win.show()
        win.raise_()
        win.activateWindow()

    def _select_custom_symbol_for_place(self, sym: SymbolDef) -> None:
        # Ensure custom symbol geometry/pins are registered in active schematic doc.
        replaced = False
        for i, existing in enumerate(self.doc.symbols):
            if existing.id == sym.id:
                self.doc.symbols[i] = copy.deepcopy(sym)
                replaced = True
                break
        if not replaced:
            self.doc.symbols.append(copy.deepcopy(sym))
        self.scene.set_mode("place", sym.id)

    def refresh_symbol_library(self) -> None:
        """Reload workspace *.symbol.json assets into the Parts dock and active tabs."""
        self._custom_symbols.clear()
        if not hasattr(self, "_custom_sym_grid"):
            return
        for _sid, _sname, old_btn in self._custom_sym_items:
            self.parts_group.removeButton(old_btn)
            self._part_buttons.pop(_sid, None)
            old_btn.deleteLater()
        self._custom_sym_items.clear()
        while self._custom_sym_grid.count():
            item = self._custom_sym_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        if self.workspace is None:
            self._custom_sym_lbl.setVisible(False)
            self._custom_sym_wrap.setVisible(False)
            return

        defs = self.workspace.load_symbol_definitions()
        for idx, raw in enumerate(defs):
            try:
                sym = symbol_def_from_custom_json(raw)
            except Exception:
                continue
            self._custom_symbols[sym.id] = sym
            # Update any matching symbol definitions already embedded in open tabs.
            for tab in self._tabs:
                for si, existing in enumerate(tab.doc.symbols):
                    if existing.id == sym.id:
                        tab.doc.symbols[si] = copy.deepcopy(sym)
                        break

            btn = QToolButton()
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(_render_symbol_icon(sym, 38))
            btn.setIconSize(QSize(38, 38))
            short = sym.name if len(sym.name) <= 14 else sym.name[:13] + "…"
            btn.setText(f"{short}\n({sym.id.split(':')[-1]})")
            btn.setToolTip(f"{sym.name}\nID: {sym.id}\nBackend: {raw.get('backend', '')}")
            btn.setMinimumSize(0, 84)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setStyleSheet(self._part_tile_style)
            btn.clicked.connect(lambda _checked, s=sym: self._select_custom_symbol_for_place(s))
            self.parts_group.addButton(btn)
            self._part_buttons[sym.id] = btn
            self._custom_sym_grid.addWidget(btn, idx // 2, idx % 2)
            self._custom_sym_items.append((sym.id, sym.name, btn))

        self._custom_sym_grid.setColumnStretch(0, 1)
        self._custom_sym_grid.setColumnStretch(1, 1)
        has_any = bool(self._custom_sym_items)
        self._custom_sym_lbl.setVisible(has_any)
        self._custom_sym_wrap.setVisible(has_any)
        if hasattr(self, "parts_search") and self.parts_search.text().strip():
            self._filter_parts(self.parts_search.text())

    def _card_frame(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("mixsimCard")
        card.setStyleSheet(
            "QFrame#mixsimCard {"
            "  background-color: #161c25;"
            "  border: 1px solid #263142;"
            "  border-radius: 6px;"
            "}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        return card, lay

    def _build_docks(self) -> None:
        # Left dock: Beautiful categorized Parts Library (no embedded workspace explorer).
        parts_root = QWidget()
        ptl = QVBoxLayout(parts_root)
        ptl.setContentsMargins(8, 8, 8, 8)
        ptl.setSpacing(8)

        self.parts_search = QLineEdit()
        self.parts_search.setPlaceholderText("Search parts (e.g. R, diode, clk)…")
        self.parts_search.setClearButtonEnabled(True)
        self.parts_search.setStyleSheet(
            "QLineEdit {"
            "  background-color: #161c25; border: 1px solid #293548; border-radius: 5px;"
            "  padding: 5px 8px; color: #e2e8f0;"
            "}"
            "QLineEdit:focus { border-color: #4cc9f0; }"
        )
        self.parts_search.textChanged.connect(self._filter_parts)
        ptl.addWidget(self.parts_search)

        parts_scroll = QScrollArea()
        parts_scroll.setWidgetResizable(True)
        parts_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        parts_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        parts_body = QWidget()
        parts_body_lay = QVBoxLayout(parts_body)
        parts_body_lay.setContentsMargins(0, 0, 2, 0)
        parts_body_lay.setSpacing(10)

        sym_by_id = {s.id: s for s in builtin_symbols()}
        part_tips = {
            "R": "Resistor — limits current (e.g. 1k = 1000 Ω)",
            "C": "Capacitor — stores charge (e.g. 1u = 1 µF, 10n, 100p)",
            "L": "Inductor — stores magnetic energy (e.g. 1m = 1 mH)",
            "V": "Voltage Source — DC, Pulse, or Sine supply",
            "I": "Current Source — DC, Pulse, or Sine current source",
            "D": "Diode — one-way semiconductor (e.g. 1N4148)",
            "Q": "NPN Transistor — general-purpose amplifier/switch (e.g. 2N2222)",
            "M": "N-MOSFET — voltage-driven switch (e.g. 2N7000)",
            "S": "Controlled Switch — ideal voltage-controlled switch",
            "E": "Op-Amp / Voltage Amplifier — differential gain block",
            "GND": "Ground (0 V reference) — required in every circuit",
            "CLK": "Digital Clock — square-wave logic clock generator",
            "VERILOG": "Digital Logic Block — custom Verilog (.v / .sv) circuit",
        }
        part_short = {
            "R": "Resistor",
            "C": "Capacitor",
            "L": "Inductor",
            "V": "Voltage Src",
            "I": "Current Src",
            "D": "Diode",
            "Q": "NPN BJT",
            "M": "NMOS FET",
            "S": "VC Switch",
            "E": "Op-Amp",
            "GND": "Ground",
            "CLK": "Clock",
            "VERILOG": "Verilog",
        }
        categories = (
            ("PASSIVES", ("R", "C", "L")),
            ("SOURCES & POWER", ("V", "I", "GND", "CLK")),
            ("SEMICONDUCTORS", ("D", "Q", "M")),
            ("BLOCKS & SWITCHES", ("S", "E", "VERILOG")),
        )
        tile_style = (
            "QToolButton {"
            "  background-color: #171e28;"
            "  border: 1px solid #263244;"
            "  border-radius: 6px;"
            "  padding: 5px 2px 4px 2px;"
            "  color: #d9e1ec;"
            "  font-size: 10px;"
            "}"
            "QToolButton:hover {"
            "  background-color: #1f2a3a;"
            "  border-color: #4cc9f0;"
            "}"
            "QToolButton:checked {"
            "  background-color: #1b3b55;"
            "  border: 1.5px solid #4cc9f0;"
            "  color: #ffffff;"
            "  font-weight: 600;"
            "}"
        )

        self.parts_group = QButtonGroup(self)
        self.parts_group.setExclusive(True)
        self._part_buttons: dict[str, QToolButton] = {}
        self._part_categories: list[tuple[QLabel, QWidget, list[tuple[str, str, QToolButton]]]] = []

        # Collect extended generic built-in symbols from C++ core catalog.
        legacy_ids = set(sym_by_id.keys())
        ext_by_cat: dict[str, list[dict]] = {}
        for raw in load_builtin_catalog():
            rid = str(raw.get("id", ""))
            short_id = rid.rsplit(":", 1)[-1]
            if short_id in legacy_ids:
                continue
            ext_by_cat.setdefault(str(raw.get("category", "passive")), []).append(raw)

        cat_map = {
            "PASSIVES": "passive",
            "SOURCES & POWER": "source",
            "SEMICONDUCTORS": "semiconductor",
            "BLOCKS & SWITCHES": "switch",
        }
        rendered_ext_cats: set[str] = set()

        def _make_tile(sym_obj: SymbolDef, display: str, tip: str, on_click) -> QToolButton:
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(_render_symbol_icon(sym_obj, 38))
            btn.setIconSize(QSize(38, 38))
            short_lbl = display if len(display) <= 15 else display[:14] + "…"
            badge = sym_obj.id.rsplit(":", 1)[-1]
            btn.setText(f"{short_lbl}\n({badge})")
            btn.setToolTip(tip)
            btn.setMinimumSize(0, 84)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setStyleSheet(tile_style)
            btn.clicked.connect(on_click)
            self.parts_group.addButton(btn)
            self._part_buttons[sym_obj.id] = btn
            return btn

        for cat_name, ids in categories:
            cat_lbl = QLabel(cat_name)
            cat_lbl.setStyleSheet(
                "color: #7c90ad; font-size: 10px; font-weight: bold; letter-spacing: 0.8px; padding-left: 2px;"
            )
            parts_body_lay.addWidget(cat_lbl)

            grid_wrap = QWidget()
            grid = QGridLayout(grid_wrap)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(6)
            cat_items: list[tuple[str, str, QToolButton]] = []
            idx = 0
            for sid in ids:
                sym = sym_by_id.get(sid)
                if sym is None:
                    continue
                display = part_short.get(sid, sym.name)
                btn = _make_tile(
                    sym, display, part_tips.get(sid, sym.name),
                    lambda _checked, s=sid: self.scene.set_mode("place", s),
                )
                grid.addWidget(btn, idx // 2, idx % 2)
                cat_items.append((sid, f"{sym.name} {display}", btn))
                idx += 1

            ext_key = cat_map.get(cat_name, "")
            if ext_key and ext_key in ext_by_cat:
                rendered_ext_cats.add(ext_key)
                for raw in ext_by_cat[ext_key]:
                    gsym = symbol_def_from_custom_json(raw)
                    tip = f"{gsym.name}\n{raw.get('description', '')}\nBackend: {raw.get('backend', '')}"
                    btn = _make_tile(
                        gsym, gsym.name, tip,
                        lambda _checked, s=gsym: self._select_custom_symbol_for_place(s),
                    )
                    tags_txt = " ".join(str(t) for t in raw.get("tags", []))
                    grid.addWidget(btn, idx // 2, idx % 2)
                    cat_items.append((gsym.id, f"{gsym.name} {tags_txt}", btn))
                    idx += 1

            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            parts_body_lay.addWidget(grid_wrap)
            self._part_categories.append((cat_lbl, grid_wrap, cat_items))

        # Additional generic categories (Analog ICs & Magnetics, Digital Logic, etc.)
        for ckey, clabel in CATEGORY_ORDER:
            if ckey in rendered_ext_cats or ckey not in ext_by_cat:
                continue
            cat_lbl = QLabel(clabel)
            cat_lbl.setStyleSheet(
                "color: #7c90ad; font-size: 10px; font-weight: bold; letter-spacing: 0.8px; padding-left: 2px;"
            )
            parts_body_lay.addWidget(cat_lbl)
            grid_wrap = QWidget()
            grid = QGridLayout(grid_wrap)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(6)
            cat_items = []
            for idx, raw in enumerate(ext_by_cat[ckey]):
                gsym = symbol_def_from_custom_json(raw)
                tip = f"{gsym.name}\n{raw.get('description', '')}\nBackend: {raw.get('backend', '')}"
                btn = _make_tile(
                    gsym, gsym.name, tip,
                    lambda _checked, s=gsym: self._select_custom_symbol_for_place(s),
                )
                tags_txt = " ".join(str(t) for t in raw.get("tags", []))
                grid.addWidget(btn, idx // 2, idx % 2)
                cat_items.append((gsym.id, f"{gsym.name} {tags_txt}", btn))
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            parts_body_lay.addWidget(grid_wrap)
            self._part_categories.append((cat_lbl, grid_wrap, cat_items))

        self._parts_body_lay = parts_body_lay
        self._custom_sym_lbl = QLabel("CUSTOM SYMBOLS")
        self._custom_sym_lbl.setStyleSheet(
            "color: #4cc9f0; font-size: 10px; font-weight: bold; letter-spacing: 0.8px; padding-left: 2px;"
        )
        self._custom_sym_wrap = QWidget()
        self._custom_sym_grid = QGridLayout(self._custom_sym_wrap)
        self._custom_sym_grid.setContentsMargins(0, 0, 0, 0)
        self._custom_sym_grid.setSpacing(6)
        self._custom_sym_lbl.setVisible(False)
        self._custom_sym_wrap.setVisible(False)
        self._custom_sym_items: list[tuple[str, str, QToolButton]] = []
        self._part_tile_style = tile_style
        parts_body_lay.addWidget(self._custom_sym_lbl)
        parts_body_lay.addWidget(self._custom_sym_wrap)

        parts_body_lay.addStretch(1)
        parts_scroll.setWidget(parts_body)
        ptl.addWidget(parts_scroll, stretch=1)

        lib_bar = QHBoxLayout()
        lib_bar.setSpacing(4)
        new_sym_btn = QPushButton("New Symbol…")
        new_sym_btn.clicked.connect(self._open_new_symbol_editor)
        ref_sym_btn = QPushButton("Refresh")
        ref_sym_btn.clicked.connect(self.refresh_symbol_library)
        lib_bar.addWidget(new_sym_btn, stretch=1)
        lib_bar.addWidget(ref_sym_btn)
        ptl.addLayout(lib_bar)

        parts_hint = QLabel("Tip: Press R to rotate · M to mirror · Esc to cancel")
        parts_hint.setWordWrap(True)
        parts_hint.setStyleSheet("color: #6e819b; font-size: 10px; padding: 2px;")
        ptl.addWidget(parts_hint)

        self.left_dock = QDockWidget("Parts", self)
        self.left_dock.setWidget(parts_root)
        self.left_dock.setMinimumWidth(250)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.left_dock)
        self.resizeDocks([self.left_dock], [260], Qt.Orientation.Horizontal)

        # Right dock: Scrollable Property Inspector
        insp = QWidget()
        iv = QVBoxLayout(insp)
        iv.setContentsMargins(8, 8, 8, 8)
        self.insp_header = QLabel("Simulation Setup")
        self.insp_header.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        iv.addWidget(self.insp_header)

        # Component form (context-sensitive per symbol; no raw ngspice syntax)
        self.comp_box = QWidget()
        cf = QFormLayout(self.comp_box)
        cf.setContentsMargins(0, 4, 0, 0)
        self.c_id_edit = QLineEdit()
        self.c_val_lbl = QLabel("Value")
        self.c_val_edit = QLineEdit()
        self.c_model_lbl = QLabel("Part Model")
        self.c_model_edit = QLineEdit()
        self.c_model_edit.setToolTip("Built-in model name, e.g. 1N4148, 2N2222, 2N7000, SW_IDEAL")
        self.c_verilog_lbl = QLabel("Verilog File")
        self.c_verilog_edit = QLineEdit()
        vrow = QWidget()
        vlay = QHBoxLayout(vrow)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(3)
        browse_btn = QPushButton("...")
        browse_btn.setFixedWidth(28)
        browse_btn.setToolTip("Browse for an existing .v / .sv file")
        browse_btn.clicked.connect(self._browse_verilog)
        edit_v_btn = QPushButton("Edit")
        edit_v_btn.setToolTip("Open Verilog code in a separate editor window")
        edit_v_btn.clicked.connect(self._edit_selected_verilog)
        new_v_btn = QPushButton("New")
        new_v_btn.setToolTip("Create a new starter Verilog module in this workspace")
        new_v_btn.clicked.connect(self._new_verilog_for_selected)
        vlay.addWidget(self.c_verilog_edit, stretch=1)
        vlay.addWidget(browse_btn)
        vlay.addWidget(edit_v_btn)
        vlay.addWidget(new_v_btn)
        self.c_verilog_row = vrow

        self.c_sync_pins_btn = QPushButton("Sync Pins from Verilog")
        self.c_sync_pins_btn.setToolTip("Automatically match this block's schematic pins to the module's input/output ports")
        self.c_sync_pins_btn.clicked.connect(self._sync_selected_verilog_pins)

        # Friendly Voltage/Current source fields
        self.c_src_type_lbl = QLabel("Waveform")
        self.c_src_type_combo = QComboBox()
        self.c_src_type_combo.addItems(["DC", "Pulse", "Sine"])
        self.c_src_type_combo.currentTextChanged.connect(self._on_source_type_changed)
        self.c_src_dc_lbl, self.c_src_dc_edit = QLabel("DC Level"), QLineEdit()
        self.c_src_pulse_rows: dict[str, tuple[QLabel, QLineEdit]] = {
            "v1": (QLabel("Low Level"), QLineEdit()),
            "v2": (QLabel("High Level"), QLineEdit()),
            "td": (QLabel("Delay"), QLineEdit()),
            "tr": (QLabel("Rise Time"), QLineEdit()),
            "tf": (QLabel("Fall Time"), QLineEdit()),
            "pw": (QLabel("Pulse Width"), QLineEdit()),
            "per": (QLabel("Period"), QLineEdit()),
        }
        self.c_src_sine_rows: dict[str, tuple[QLabel, QLineEdit]] = {
            "vo": (QLabel("Offset"), QLineEdit()),
            "va": (QLabel("Amplitude"), QLineEdit()),
            "freq": (QLabel("Frequency"), QLineEdit()),
            "td": (QLabel("Delay"), QLineEdit()),
            "theta": (QLabel("Damping"), QLineEdit()),
        }
        self.c_src_custom_lbl, self.c_src_custom_edit = QLabel("Expression"), QLineEdit()

        # Optional digital I/O override fields (CLK / VERILOG)
        self.c_io_rows: dict[str, tuple[QLabel, QLineEdit]] = {
            key: (QLabel(label), QLineEdit())
            for key, label, _ph in (
                ("clk_hz", "Clock Frequency", ""),
                ("vil", "Low Threshold (V)", ""),
                ("vih", "High Threshold (V)", ""),
                ("vol", "Low Output (V)", ""),
                ("voh", "High Output (V)", ""),
                ("t_rise", "Rise Time", ""),
                ("t_fall", "Fall Time", ""),
                ("r_out", "Output Res. (Ω)", ""),
            )
        }

        for ed in (
            self.c_id_edit,
            self.c_val_edit,
            self.c_model_edit,
            self.c_verilog_edit,
            self.c_src_dc_edit,
            self.c_src_custom_edit,
            *(ed for _, ed in self.c_src_pulse_rows.values()),
            *(ed for _, ed in self.c_src_sine_rows.values()),
            *(ed for _, ed in self.c_io_rows.values()),
        ):
            ed.returnPressed.connect(self._apply_component)

        self.c_rot_combo = QComboBox()
        self.c_rot_combo.addItems(["0", "90", "180", "270"])
        self.c_mirror_chk = QCheckBox("Mirrored")
        apply_c = QPushButton("Apply")
        apply_c.clicked.connect(self._apply_component)

        self.c_io_adv_btn = QPushButton("▸ Advanced Signal Levels (optional)")
        self.c_io_adv_btn.setCheckable(True)
        self.c_io_adv_btn.setStyleSheet("text-align: left; color: #9fb0c7;")
        self.c_io_adv_box = QWidget()
        self.c_io_adv_form = QFormLayout(self.c_io_adv_box)
        self.c_io_adv_form.setContentsMargins(0, 2, 0, 2)
        self.c_io_adv_box.setVisible(False)
        self.c_io_adv_btn.toggled.connect(self._toggle_io_adv)

        cf.addRow("ID", self.c_id_edit)
        cf.addRow(self.c_val_lbl, self.c_val_edit)
        cf.addRow(self.c_src_type_lbl, self.c_src_type_combo)
        cf.addRow(self.c_src_dc_lbl, self.c_src_dc_edit)
        for lbl, ed in self.c_src_pulse_rows.values():
            cf.addRow(lbl, ed)
        for lbl, ed in self.c_src_sine_rows.values():
            cf.addRow(lbl, ed)
        cf.addRow(self.c_src_custom_lbl, self.c_src_custom_edit)
        cf.addRow(self.c_model_lbl, self.c_model_edit)
        cf.addRow(self.c_verilog_lbl, self.c_verilog_row)
        cf.addRow(self.c_sync_pins_btn)
        cf.addRow(self.c_io_rows["clk_hz"][0], self.c_io_rows["clk_hz"][1])
        for key, (lbl, ed) in self.c_io_rows.items():
            if key != "clk_hz":
                self.c_io_adv_form.addRow(lbl, ed)
        self.c_custom_params_box = QWidget()
        self.c_custom_params_form = QFormLayout(self.c_custom_params_box)
        self.c_custom_params_form.setContentsMargins(0, 2, 0, 2)
        self.c_custom_params_box.setVisible(False)

        self.c_pin_order_lbl = QLabel("")
        self.c_pin_order_lbl.setWordWrap(True)
        self.c_pin_order_lbl.setStyleSheet(
            "color: #8ea0b8; font-size: 10px; background: #121821; "
            "border: 1px solid #243041; border-radius: 4px; padding: 3px 6px;"
        )
        self.c_pin_order_lbl.setVisible(False)
        self.c_pin_order_title = QLabel("Pin Order")
        self.c_pin_order_title.setVisible(False)

        cf.addRow(self.c_io_adv_btn)
        cf.addRow(self.c_io_adv_box)
        cf.addRow(self.c_custom_params_box)
        cf.addRow(self.c_pin_order_title, self.c_pin_order_lbl)
        cf.addRow("Rotation", self.c_rot_combo)
        cf.addRow("", self.c_mirror_chk)
        unit_hint = QLabel("Units: k=10³, Meg=10⁶, m=10⁻³, u=10⁻⁶, n=10⁻⁹, p=10⁻¹²")
        unit_hint.setWordWrap(True)
        unit_hint.setStyleSheet("color: #7c8da6; font-size: 10px;")
        cf.addRow(unit_hint)
        cf.addRow(apply_c)
        iv.addWidget(self.comp_box)

        # Wire form
        self.wire_box = QWidget()
        wf = QFormLayout(self.wire_box)
        wf.setContentsMargins(0, 4, 0, 0)
        self.w_id_lbl = QLabel("")
        self.w_label_edit = QLineEdit()
        self.w_label_edit.setPlaceholderText("e.g. vout, clk, GND")
        self.w_label_edit.returnPressed.connect(self._apply_wire)
        apply_w = QPushButton("Apply")
        apply_w.clicked.connect(self._apply_wire)
        wf.addRow("Wire ID", self.w_id_lbl)
        wf.addRow("Net Label", self.w_label_edit)
        wf.addRow(apply_w)
        iv.addWidget(self.wire_box)

        # Simulation setup panel (modern card-based layout; keeps all field names intact)
        self.sim_box = QWidget()
        sv = QVBoxLayout(self.sim_box)
        sv.setContentsMargins(0, 2, 0, 0)
        sv.setSpacing(10)

        sim_tip = QLabel("Configure analysis settings, then press F7 to run.")
        sim_tip.setWordWrap(True)
        sim_tip.setStyleSheet("color: #7f93ad; font-size: 11px;")
        sv.addWidget(sim_tip)

        # Card 1: Sheet info
        sheet_card, sheet_lay = self._card_frame()
        sheet_hdr = QLabel("SHEET")
        sheet_hdr.setStyleSheet("color: #7c90ad; font-size: 10px; font-weight: bold; letter-spacing: 0.8px;")
        self.s_title_edit = QLineEdit()
        self.s_title_edit.setPlaceholderText("Untitled Schematic")
        sheet_lay.addWidget(sheet_hdr)
        sheet_lay.addWidget(self.s_title_edit)
        sv.addWidget(sheet_card)

        # Card 2: Analysis mode & parameters
        an_card, an_lay = self._card_frame()
        an_hdr = QLabel("ANALYSIS MODE")
        an_hdr.setStyleSheet("color: #7c90ad; font-size: 10px; font-weight: bold; letter-spacing: 0.8px;")
        an_lay.addWidget(an_hdr)

        self.s_analysis_combo = QComboBox()
        for label, key in (
            ("Time Domain (Transient)", "tran"),
            ("AC Sweep (Frequency)", "ac"),
            ("DC Sweep", "dc"),
            ("DC Operating Point", "op"),
        ):
            self.s_analysis_combo.addItem(label, key)
        self.s_analysis_combo.setVisible(False)

        seg_row = QHBoxLayout()
        seg_row.setSpacing(4)
        self.s_mode_group = QButtonGroup(self)
        self.s_mode_group.setExclusive(True)
        self._s_mode_btns: dict[str, QPushButton] = {}
        seg_style = (
            "QPushButton {"
            "  background-color: #11161d; border: 1px solid #283446; border-radius: 4px;"
            "  padding: 5px 2px; color: #9fb0c7; font-size: 11px; min-width: 0px;"
            "}"
            "QPushButton:hover { background-color: #1d2735; color: #e2e8f0; }"
            "QPushButton:checked {"
            "  background-color: #1d4665; border-color: #4cc9f0; color: #ffffff; font-weight: 600;"
            "}"
        )
        for short_lbl, key in (("Tran", "tran"), ("AC", "ac"), ("DC", "dc"), ("OP", "op")):
            b = QPushButton(short_lbl)
            b.setCheckable(True)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setStyleSheet(seg_style)
            b.clicked.connect(lambda _c, k=key: self.s_analysis_combo.setCurrentIndex(self.s_analysis_combo.findData(k)))
            self.s_mode_group.addButton(b)
            self._s_mode_btns[key] = b
            seg_row.addWidget(b, stretch=1)
        an_lay.addLayout(seg_row)

        self.s_mode_desc = QLabel("Time-domain waveform simulation")
        self.s_mode_desc.setStyleSheet("color: #7e92ad; font-size: 10px;")
        an_lay.addWidget(self.s_mode_desc)

        self.s_analysis_combo.currentIndexChanged.connect(
            lambda _i: self._update_analysis_fields(self._current_analysis_kind())
        )

        self.s_tstep_edit, self.s_tstop_edit, self.s_tmax_edit = QLineEdit(), QLineEdit(), QLineEdit()
        self.s_tstep_edit.setPlaceholderText("e.g. 5u")
        self.s_tstop_edit.setPlaceholderText("e.g. 5m")
        self.s_tmax_edit.setPlaceholderText("0 = auto")
        for ed in (self.s_tstep_edit, self.s_tstop_edit, self.s_tmax_edit):
            ed.setMinimumWidth(0)
        self.s_ac_sweep = QComboBox()
        for label, key in (("Decade", "dec"), ("Octave", "oct"), ("Linear", "lin")):
            self.s_ac_sweep.addItem(label, key)
        self.s_ac_pts, self.s_ac_fstart, self.s_ac_fstop = QLineEdit(), QLineEdit(), QLineEdit()
        self.s_dc_src, self.s_dc_start, self.s_dc_stop, self.s_dc_step = (
            QLineEdit(), QLineEdit(), QLineEdit(), QLineEdit()
        )
        for ed in (self.s_ac_pts, self.s_ac_fstart, self.s_ac_fstop, self.s_dc_src, self.s_dc_start, self.s_dc_stop, self.s_dc_step):
            ed.setMinimumWidth(0)

        an_form = QFormLayout()
        an_form.setContentsMargins(0, 2, 0, 0)
        an_form.setSpacing(6)
        an_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.s_tran_lbls = (QLabel("Time Step (s)"), QLabel("Stop Time (s)"), QLabel("Max Step (s)"))
        for lbl, ed in zip(self.s_tran_lbls, (self.s_tstep_edit, self.s_tstop_edit, self.s_tmax_edit)):
            an_form.addRow(lbl, ed)
        self.s_ac_lbls = (QLabel("Sweep Scale"), QLabel("Points"), QLabel("Start Freq (Hz)"), QLabel("Stop Freq (Hz)"))
        for lbl, ed in zip(self.s_ac_lbls, (self.s_ac_sweep, self.s_ac_pts, self.s_ac_fstart, self.s_ac_fstop)):
            an_form.addRow(lbl, ed)
        self.s_dc_lbls = (QLabel("Source Name"), QLabel("Start Value"), QLabel("Stop Value"), QLabel("Step Size"))
        for lbl, ed in zip(self.s_dc_lbls, (self.s_dc_src, self.s_dc_start, self.s_dc_stop, self.s_dc_step)):
            an_form.addRow(lbl, ed)
        an_lay.addLayout(an_form)

        self.s_op_note = QLabel("Solves the steady-state DC node voltages with no time sweep.")
        self.s_op_note.setWordWrap(True)
        self.s_op_note.setStyleSheet("color: #9fb0c7; font-size: 11px; padding: 4px 0;")
        an_lay.addWidget(self.s_op_note)

        self.s_summary_lbl = QLabel("")
        self.s_summary_lbl.setStyleSheet(
            "color: #4cc9f0; font-size: 10px; background: #10202e; "
            "border: 1px solid #1e425d; border-radius: 4px; padding: 3px 6px;"
        )
        an_lay.addWidget(self.s_summary_lbl)
        for ed in (
            self.s_tstep_edit, self.s_tstop_edit, self.s_ac_pts,
            self.s_ac_fstart, self.s_ac_fstop, self.s_dc_start, self.s_dc_stop, self.s_dc_step,
        ):
            ed.textChanged.connect(self._update_sim_summary)
        self.s_ac_sweep.currentIndexChanged.connect(lambda _i: self._update_sim_summary())
        sv.addWidget(an_card)

        # Card 3: Design Parameters
        var_card, var_lay = self._card_frame()
        vhdr_row = QHBoxLayout()
        vhdr = QLabel("DESIGN PARAMETERS")
        vhdr.setStyleSheet("color: #7c90ad; font-size: 10px; font-weight: bold; letter-spacing: 0.8px;")
        vhdr_row.addWidget(vhdr, stretch=1)
        add_v = QPushButton("+")
        add_v.setFixedSize(26, 22)
        add_v.setStyleSheet("QPushButton { padding: 0px; font-weight: bold; font-size: 13px; }")
        add_v.setToolTip("Add parameter")
        add_v.clicked.connect(lambda: self.s_vars_tbl.insertRow(self.s_vars_tbl.rowCount()))
        del_v = QPushButton("−")
        del_v.setFixedSize(26, 22)
        del_v.setStyleSheet("QPushButton { padding: 0px; font-weight: bold; font-size: 13px; }")
        del_v.setToolTip("Remove selected parameter")
        del_v.clicked.connect(
            lambda: self.s_vars_tbl.removeRow(self.s_vars_tbl.currentRow())
            if self.s_vars_tbl.currentRow() >= 0 else None
        )
        vhdr_row.addWidget(add_v)
        vhdr_row.addWidget(del_v)
        var_lay.addLayout(vhdr_row)

        self.s_vars_tbl = QTableWidget(0, 2)
        self.s_vars_tbl.setHorizontalHeaderLabels(["Name", "Value"])
        self.s_vars_tbl.verticalHeader().setVisible(False)
        self.s_vars_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.s_vars_tbl.setMinimumWidth(80)
        self.s_vars_tbl.setMaximumHeight(110)
        self.s_vars_tbl.setStyleSheet(
            "QTableWidget { background-color: #11161d; border: 1px solid #243041; border-radius: 4px; }"
        )
        self.s_vars_tbl.setToolTip("Reusable values usable inside part values (e.g. Rload = 10k)")
        var_lay.addWidget(self.s_vars_tbl)
        sv.addWidget(var_card)

        # Card 4: Collapsible Logic–Analog Bridge Levels
        brg_card, brg_lay = self._card_frame()
        self.s_brg_adv_btn = QPushButton("▸ Logic–Analog Levels")
        self.s_brg_adv_btn.setCheckable(True)
        self.s_brg_adv_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; text-align: left; "
            "color: #9fb0c7; font-size: 11px; font-weight: bold; padding: 1px 0; }"
            "QPushButton:hover { color: #e2e8f0; }"
        )
        self.s_brg_summary_lbl = QLabel("0.8/2.0 V  →  0/3.3 V  ·  50 Ω")
        self.s_brg_summary_lbl.setStyleSheet("color: #6d829d; font-size: 10px;")
        brg_lay.addWidget(self.s_brg_adv_btn)
        brg_lay.addWidget(self.s_brg_summary_lbl)

        self.s_brg_adv_box = QWidget()
        self.s_brg_adv_box.setObjectName("transparentContainer")
        brg_form = QFormLayout(self.s_brg_adv_box)
        brg_form.setContentsMargins(0, 4, 0, 0)
        brg_form.setSpacing(6)
        self.s_brg_vil, self.s_brg_vih = QLineEdit(), QLineEdit()
        self.s_brg_vol, self.s_brg_voh = QLineEdit(), QLineEdit()
        self.s_brg_rout = QLineEdit()
        for ed in (self.s_brg_vil, self.s_brg_vih, self.s_brg_vol, self.s_brg_voh, self.s_brg_rout):
            ed.setMinimumWidth(0)
        self.s_brg_vil.setPlaceholderText("Vil")
        self.s_brg_vih.setPlaceholderText("Vih")
        self.s_brg_vol.setPlaceholderText("Vol")
        self.s_brg_voh.setPlaceholderText("Voh")
        brg_form.addRow("Input Low / High (V)", self._pair_row(self.s_brg_vil, self.s_brg_vih))
        brg_form.addRow("Output Low / High (V)", self._pair_row(self.s_brg_vol, self.s_brg_voh))
        brg_form.addRow("Output Res. (Ω)", self.s_brg_rout)
        for ed in (self.s_brg_vil, self.s_brg_vih, self.s_brg_vol, self.s_brg_voh, self.s_brg_rout):
            ed.textChanged.connect(self._update_brg_summary)
        self.s_brg_adv_box.setVisible(False)
        self.s_brg_adv_btn.toggled.connect(self._toggle_brg_adv)
        brg_lay.addWidget(self.s_brg_adv_box)
        sv.addWidget(brg_card)

        # Action footer
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        apply_s = QPushButton("Apply Setup")
        apply_s.setMinimumHeight(32)
        apply_s.setStyleSheet(
            "QPushButton { background-color: #1f5f8b; border: 1px solid #4cc9f0; "
            "border-radius: 5px; color: #ffffff; font-weight: bold; }"
            "QPushButton:hover { background-color: #2874a6; }"
            "QPushButton:pressed { background-color: #184b6e; }"
        )
        apply_s.clicked.connect(self._apply_sim_setup)
        run_s = QPushButton("Run (F7)")
        run_s.setMinimumHeight(32)
        run_s.clicked.connect(lambda: self.run_simulation())
        btn_row.addWidget(apply_s, stretch=2)
        btn_row.addWidget(run_s, stretch=1)
        sv.addLayout(btn_row)

        iv.addWidget(self.sim_box)
        iv.addStretch(1)

        insp_scroll = QScrollArea()
        insp_scroll.setWidgetResizable(True)
        insp_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        insp_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        insp_scroll.setWidget(insp)
        self.insp_dock = QDockWidget("Inspector", self)
        self.insp_dock.setWidget(insp_scroll)
        self.insp_dock.setMinimumWidth(310)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.insp_dock)
        self.resizeDocks([self.insp_dock], [330], Qt.Orientation.Horizontal)

        # Bottom dock: compact Console
        con_wrap = QWidget()
        con_layout = QVBoxLayout(con_wrap)
        con_layout.setContentsMargins(4, 4, 4, 4)
        con_layout.setSpacing(4)

        action_row = QHBoxLayout()
        action_row.addWidget(QLabel("Solver:"))
        self.retry_preset_combo = QComboBox()
        for label, preset_key in (
            ("High Stability (Gear)", "gear"),
            ("Convergence Assist (Gmin)", "gmin-step"),
            ("Relaxed Accuracy (Fallback)", "gear-relaxed"),
        ):
            self.retry_preset_combo.addItem(label, preset_key)
        self.retry_preset_combo.setToolTip("Alternative solver mode if the default simulation fails to converge")
        self.retry_btn = QPushButton("Retry Sim")
        self.retry_btn.clicked.connect(
            lambda: self.run_simulation(preset=str(self.retry_preset_combo.currentData() or "gear"))
        )
        clear_err_btn = QPushButton("Clear")
        clear_err_btn.clicked.connect(self._clear_error_highlights)
        action_row.addWidget(self.retry_preset_combo)
        action_row.addWidget(self.retry_btn)
        action_row.addWidget(clear_err_btn)
        action_row.addStretch(1)
        self.console_status_lbl = QLabel("Ready")
        self.console_status_lbl.setStyleSheet("color: #9fb0c7;")
        action_row.addWidget(self.console_status_lbl)
        con_layout.addLayout(action_row)

        self.console_tabs = QTabWidget()
        self.error_list = QListWidget()
        self.error_list.setFont(QFont("Consolas", 9))
        self.error_list.itemClicked.connect(self._on_issue_clicked)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setFont(QFont("Consolas", 9))
        self.console_tabs.addTab(self.error_list, "Issues (0)")
        self.console_tabs.addTab(self.console, "Raw Log")
        con_layout.addWidget(self.console_tabs)

        self.con_dock = QDockWidget("Console", self)
        self.con_dock.setWidget(con_wrap)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.con_dock)
        self.resizeDocks([self.con_dock], [140], Qt.Orientation.Vertical)

        self.window_menu.addSeparator()
        self.window_menu.addAction(self.left_dock.toggleViewAction())
        self.window_menu.addAction(self.insp_dock.toggleViewAction())
        self.window_menu.addAction(self.con_dock.toggleViewAction())
        self.window_menu.addSeparator()
        self.window_menu.addAction("Show All Panels", self._show_all_panels)

    def _show_all_panels(self) -> None:
        for dock in (self.left_dock, self.insp_dock, self.con_dock):
            dock.setVisible(True)
            dock.raise_()

    def _pair_row(self, a: QWidget, b: QWidget) -> QWidget:
        w = QWidget()
        w.setObjectName("transparentContainer")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(a)
        lay.addWidget(b)
        return w

    def _current_analysis_kind(self) -> str:
        return str(self.s_analysis_combo.currentData() or "tran")

    def _toggle_io_adv(self, checked: bool) -> None:
        self.c_io_adv_box.setVisible(checked)
        self.c_io_adv_btn.setText(("▾ " if checked else "▸ ") + "Advanced Signal Levels (optional)")

    def _toggle_brg_adv(self, checked: bool) -> None:
        self.s_brg_adv_box.setVisible(checked)
        self.s_brg_adv_btn.setText(("▾ " if checked else "▸ ") + "Logic–Analog Levels")

    def _update_brg_summary(self) -> None:
        vil = self.s_brg_vil.text().strip() or "0.8"
        vih = self.s_brg_vih.text().strip() or "2.0"
        vol = self.s_brg_vol.text().strip() or "0"
        voh = self.s_brg_voh.text().strip() or "3.3"
        rout = self.s_brg_rout.text().strip() or "50"
        self.s_brg_summary_lbl.setText(f"{vil}/{vih} V  →  {vol}/{voh} V  ·  {rout} Ω")

    def _update_sim_summary(self) -> None:
        kind = self._current_analysis_kind()
        txt = ""
        try:
            if kind == "tran":
                ts = float(self.s_tstep_edit.text().strip() or "0")
                tp = float(self.s_tstop_edit.text().strip() or "0")
                if ts > 0 and tp > 0:
                    txt = f"≈ {int(round(tp / ts)):,} samples  ({tp:g} s)"
            elif kind == "ac":
                pts = int(float(self.s_ac_pts.text().strip() or "0"))
                f0 = float(self.s_ac_fstart.text().strip() or "0")
                f1 = float(self.s_ac_fstop.text().strip() or "0")
                if pts > 0 and f0 > 0 and f1 > f0:
                    txt = f"{pts} pts/{self.s_ac_sweep.currentText().lower()}  ({f0:g} – {f1:g} Hz)"
            elif kind == "dc":
                d0 = float(self.s_dc_start.text().strip() or "0")
                d1 = float(self.s_dc_stop.text().strip() or "0")
                ds = float(self.s_dc_step.text().strip() or "0")
                if ds > 0 and d1 >= d0:
                    txt = f"{int(round((d1 - d0) / ds)) + 1:,} steps  ({d0:g} → {d1:g})"
        except ValueError:
            txt = ""
        self.s_summary_lbl.setText(txt)
        self.s_summary_lbl.setVisible(bool(txt))

    def _update_analysis_fields(self, kind: str) -> None:
        btn = self._s_mode_btns.get(kind)
        if btn is not None:
            btn.setChecked(True)
        descs = {
            "tran": "Time-domain waveform simulation (voltage/current vs time)",
            "ac": "Small-signal frequency response — needs an AC source (e.g. V_AC)",
            "dc": "Sweeps a named DC source (e.g. V1) across start → stop",
            "op": "Steady-state DC bias point — computes node voltages & currents table",
        }
        self.s_mode_desc.setText(descs.get(kind, ""))
        for w in (*self.s_tran_lbls, self.s_tstep_edit, self.s_tstop_edit, self.s_tmax_edit):
            w.setVisible(kind == "tran")
        for w in (*self.s_ac_lbls, self.s_ac_sweep, self.s_ac_pts, self.s_ac_fstart, self.s_ac_fstop):
            w.setVisible(kind == "ac")
        for w in (*self.s_dc_lbls, self.s_dc_src, self.s_dc_start, self.s_dc_stop, self.s_dc_step):
            w.setVisible(kind == "dc")
        self.s_op_note.setVisible(kind == "op")
        self._update_sim_summary()

    # ---- Workspace & Project Management ----

    def _recent_workspaces(self) -> list[str]:
        raw = self.settings.value("recent_workspaces", [])
        if isinstance(raw, str):
            raw = [raw] if raw else []
        return [p for p in raw if Path(p).is_dir()][:MAX_RECENT_WORKSPACES]

    def _add_recent_workspace(self, root: Path) -> None:
        resolved = str(root.resolve())
        items = [resolved] + [p for p in self._recent_workspaces() if p != resolved]
        self.settings.setValue("recent_workspaces", items[:MAX_RECENT_WORKSPACES])
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self) -> None:
        self.recent_menu.clear()
        recents = self._recent_workspaces()
        if not recents:
            empty = self.recent_menu.addAction("(None)")
            empty.setEnabled(False)
            return
        for p in recents:
            act = self.recent_menu.addAction(p)
            act.triggered.connect(lambda _=False, path=p: self.open_workspace_path(Path(path)))

    def _starter_doc(self, template_name: str) -> SchematicDoc:
        return starter_doc_for_template(template_name)

    def _new_workspace_dialog(self) -> None:
        if not self._confirm_discard_all():
            return
        default_parent = Path(str(self.settings.value("last_ws_parent", str(Path.home() / "MixSimWorkspaces"))))
        dlg = _NewWorkspaceDialog(default_parent, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        parent_dir, name, template = dlg.values()
        try:
            ws = create_workspace(parent_dir, name, self._starter_doc(template).to_json_string())
        except Exception as exc:
            QMessageBox.critical(self, "Workspace Error", str(exc))
            return
        self.settings.setValue("last_ws_parent", str(parent_dir))
        self._activate_workspace(ws)

    def _open_workspace_dialog(self) -> None:
        if not self._confirm_discard_all():
            return
        folder = QFileDialog.getExistingDirectory(self, "Open MixSim Workspace Folder")
        if folder:
            self.open_workspace_path(Path(folder))

    def open_workspace_path(self, path: Path) -> None:
        try:
            if (path.is_file() and path.name in (WORKSPACE_FILE_V2, WORKSPACE_FILE)) or (
                (path / WORKSPACE_FILE_V2).is_file() or (path / WORKSPACE_FILE).is_file()
            ):
                ws = open_workspace(path)
            else:
                ans = QMessageBox.question(
                    self,
                    "Initialize Workspace",
                    f"No {WORKSPACE_FILE_V2} found in:\n{path}\n\nInitialize it as a MixSim workspace?",
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
                ws = init_workspace(path)
        except Exception as exc:
            QMessageBox.critical(self, "Workspace Error", str(exc))
            return
        self._activate_workspace(ws)

    def _activate_workspace(self, ws: Workspace) -> None:
        self.workspace = ws
        self._add_recent_workspace(ws.root)
        # Clear existing tabs before loading workspace tabs.
        while self._tabs:
            tab = self._tabs.pop()
            self.sch_tabs.removeTab(0)
            if not sip.isdeleted(tab.undo_stack):
                self.undo_group.removeStack(tab.undo_stack)
            tab.view.deleteLater()

        open_paths = ws.open_schematic_paths()
        active = ws.active_schematic_path()
        if active is not None and all(p.resolve() != active.resolve() for p in open_paths):
            open_paths.append(active)
        if not open_paths and active is not None:
            open_paths = [active]

        target_tab = None
        for p in open_paths:
            try:
                doc = SchematicDoc.from_json_string(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            is_act = active is not None and p.resolve() == active.resolve()
            t = self._open_tab(doc, p, fit=True, make_active=is_act)
            if is_act:
                target_tab = t
        if not self._tabs:
            self._open_tab(SchematicDoc(title="Untitled Schematic"), None, fit=True)
        elif target_tab is not None:
            self.sch_tabs.setCurrentWidget(target_tab.view)
        self._refresh_project_tree()
        self.refresh_symbol_library()
        self.statusBar().showMessage(f"Workspace opened: {ws.name}")

    def _close_workspace(self) -> None:
        if not self.workspace or not self._confirm_discard_all():
            return
        self.workspace = None
        self._refresh_project_tree()
        self._update_title()

    def _refresh_project_tree(self) -> None:
        # Workspace explorer lives in WorkspaceWindow; schematic editor shows only the Parts dock.
        return

    def _open_verilog_window(self, path: Path) -> VerilogEditorWindow:
        resolved = path.resolve()
        win = self._verilog_wins.get(resolved)
        if win is None or sip.isdeleted(win):
            win = VerilogEditorWindow(resolved)
            win.file_saved.connect(lambda _p: self.statusBar().showMessage(f"Saved {_p.name}"))
            self._verilog_wins[resolved] = win
        win.show()
        win.raise_()
        win.activateWindow()
        return win

    def _open_project_file(self, path: Path) -> None:
        ext = path.suffix.lower()
        if path.name.lower().endswith(".gtkw.json"):
            self._open_waveform_session(path)
        elif ext == ".json":
            self.load_file(path, check_dirty=False, in_new_tab=True)
        elif ext in (".v", ".sv"):
            self._open_verilog_window(path)
        elif ext in (".bin", ".mxsw"):
            self._show_waveform_file(path)

    def _open_waveform_session(self, session_path: Path) -> None:
        from waveform_viewer import WaveformAnalyzerWindow

        if self._waveform_win is None or sip.isdeleted(self._waveform_win):
            self._waveform_win = WaveformAnalyzerWindow()
        try:
            data = json.loads(session_path.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "Session Error", str(exc))
            return
        src = data.get("source_file", "")
        if src and Path(src).is_file():
            self._waveform_win.load_file(src)
        self._waveform_win.apply_session_dict(data)
        self._waveform_win.show()
        self._waveform_win.raise_()

    def _on_project_item_activated(self, item: QTreeWidgetItem, _col: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data and data[0] == "file":
            self._open_project_file(Path(data[1]))

    def _on_project_context_menu(self, pos) -> None:
        if not self.workspace:
            return
        item = self.proj_tree.itemAt(pos)
        menu = QMenu(self)
        data = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if data and data[0] == "file":
            fpath = Path(data[1])
            low = fpath.name.lower()
            if low.endswith(".json") and not low.endswith(".gtkw.json"):
                menu.addAction("Open in Tab", lambda: self._open_project_file(fpath))
                menu.addAction("Open in New Window", lambda: self._open_schematic_in_new_window(fpath))
                menu.addAction("Duplicate Schematic...", lambda: self._project_duplicate_schematic(fpath))
            elif low.endswith((".v", ".sv")):
                menu.addAction("Edit in HDL Window", lambda: self._open_verilog_window(fpath))
            elif low.endswith((".bin", ".mxsw")):
                menu.addAction("Open Waveforms", lambda: self._show_waveform_file(fpath))
                menu.addAction("Open in New Waveform Window", lambda: self._show_waveform_file(fpath, new_window=True))
            else:
                menu.addAction("Open", lambda: self._open_project_file(fpath))
            menu.addSeparator()
            menu.addAction("Rename...", lambda: self._project_rename_file(fpath))
            menu.addAction("Delete", lambda: self._project_delete_file(fpath))
        else:
            menu.addAction("New Schematic...", self._project_new_schematic)
            menu.addAction("New Verilog...", self._project_new_verilog)
            menu.addAction("Import File...", self._project_import_file)
        menu.exec(self.proj_tree.viewport().mapToGlobal(pos))

    def _project_duplicate_schematic(self, path: Path) -> None:
        if not self.workspace:
            return
        name, ok = QInputDialog.getText(self, "Duplicate Schematic", "New schematic name:", text=f"{path.stem}_copy")
        if not ok or not name.strip():
            return
        try:
            dst = self.workspace.create_schematic(name.strip(), path.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.warning(self, "Duplicate Failed", str(exc))
            return
        self.load_file(dst, check_dirty=False, in_new_tab=True)

    def _new_schematic_action(self) -> None:
        if self.workspace is not None:
            self._project_new_schematic()
            return
        ans = QMessageBox.question(
            self,
            "Workspace Recommended",
            "Create a workspace first to keep multiple schematics, Verilog files, and results organized?\n\n"
            "Click Yes to create a workspace, or No to add an untitled schematic tab.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._new_workspace_dialog()
        elif ans == QMessageBox.StandardButton.No:
            self._open_tab(SchematicDoc(title="Untitled Schematic"), None, fit=True)

    def _project_new_schematic(self) -> None:
        if not self.workspace:
            return
        dlg = _NewSchematicDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name, template = dlg.values()
        if not name:
            return
        try:
            doc = self._starter_doc(template)
            doc.title = name
            path = self.workspace.create_schematic(name, doc.to_json_string())
        except Exception as exc:
            QMessageBox.warning(self, "Create Failed", str(exc))
            return
        self._open_tab(doc, path, fit=True, make_active=True)
        self._refresh_project_tree()

    def _project_new_verilog(self) -> None:
        if not self.workspace:
            return
        name, ok = QInputDialog.getText(self, "New Verilog Module", "Module / file name:")
        if not ok or not name.strip():
            return
        try:
            path = self.workspace.create_verilog(name.strip())
        except Exception as exc:
            QMessageBox.warning(self, "Create Failed", str(exc))
            return
        self._refresh_project_tree()
        self._open_verilog_window(path)

    def _project_import_file(self) -> None:
        if not self.workspace:
            return
        src, _ = QFileDialog.getOpenFileName(
            self, "Import into Workspace", "", "Project Files (*.json *.v *.sv);;All Files (*)"
        )
        if not src:
            return
        try:
            dst = self.workspace.import_file(Path(src))
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))
            return
        self._refresh_project_tree()
        self.statusBar().showMessage(f"Imported {dst.name}")

    def _project_rename_file(self, path: Path) -> None:
        if not self.workspace:
            return
        new_name, ok = QInputDialog.getText(self, "Rename", "New name:", text=path.stem)
        if not ok or not new_name.strip():
            return
        try:
            dst = self.workspace.rename_file(path, new_name.strip())
        except Exception as exc:
            QMessageBox.warning(self, "Rename Failed", str(exc))
            return
        for t in self._tabs:
            if t.path and t.path.resolve() == path.resolve():
                t.path = dst
                self._update_tab_label(t)
        self._update_title()
        self._refresh_project_tree()

    def _project_delete_file(self, path: Path) -> None:
        if not self.workspace:
            return
        ans = QMessageBox.question(self, "Delete File", f"Delete '{path.name}' from disk?")
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.workspace.delete_file(path)
        except Exception as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))
            return
        for i in range(len(self._tabs) - 1, -1, -1):
            t = self._tabs[i]
            if t.path and t.path.resolve() == path.resolve():
                self.sch_tabs.removeTab(i)
                self._tabs.pop(i)
                if not sip.isdeleted(t.undo_stack):
                    self.undo_group.removeStack(t.undo_stack)
                t.view.deleteLater()
        if not self._tabs:
            nxt = self.workspace.active_schematic_path()
            if nxt is not None:
                self.load_file(nxt, check_dirty=False, in_new_tab=True)
            else:
                self._open_tab(SchematicDoc(title="Untitled Schematic"), None, fit=True)
        self._refresh_project_tree()

    # ---- Inspector ----

    def _on_double_click(self, item) -> None:
        self._refresh_inspector()
        if isinstance(item, ComponentItem):
            sid = item.comp.symbol_id
            if sid in ("V", "I"):
                mode = self.c_src_type_combo.currentText()
                target = {
                    "DC": self.c_src_dc_edit,
                    "Pulse": self.c_src_pulse_rows["v2"][1],
                    "Sine": self.c_src_sine_rows["va"][1],
                }.get(mode, self.c_src_custom_edit)
            elif sid in _MODEL_PLACEHOLDERS:
                target = self.c_model_edit
            elif sid == "VERILOG":
                target = self.c_verilog_edit
            elif sid == "GND":
                target = self.c_id_edit
            else:
                target = self.c_val_edit
            target.setFocus()
            target.selectAll()
        elif isinstance(item, WireItem):
            self.w_label_edit.setFocus()
            self.w_label_edit.selectAll()

    def _set_pair_visible(self, lbl: QWidget, field_w: QWidget, visible: bool) -> None:
        lbl.setVisible(visible)
        field_w.setVisible(visible)

    def _on_source_type_changed(self, mode: str) -> None:
        if not self._inspected_comp_id:
            return
        comp = next((c for c in self.doc.components if c.id == self._inspected_comp_id), None)
        if not comp or comp.symbol_id not in ("V", "I"):
            return
        high_default = "5" if comp.symbol_id == "V" else "1m"
        if mode == "Pulse" and not any(ed.text().strip() for _, ed in self.c_src_pulse_rows.values()):
            dc_val = self.c_src_dc_edit.text().strip() or high_default
            for k, v in (("v1", "0"), ("v2", dc_val), ("td", "0"), ("tr", "1n"), ("tf", "1n"), ("pw", "10m"), ("per", "20m")):
                self.c_src_pulse_rows[k][1].setText(v)
        elif mode == "Sine" and not any(ed.text().strip() for _, ed in self.c_src_sine_rows.values()):
            amp = self.c_src_dc_edit.text().strip() or ("1" if comp.symbol_id == "V" else "1m")
            for k, v in (("vo", "0"), ("va", amp), ("freq", "1k"), ("td", "0"), ("theta", "0")):
                self.c_src_sine_rows[k][1].setText(v)
        self._sync_source_rows(comp.symbol_id, mode)

    def _sync_source_rows(self, sid: str, mode: str) -> None:
        is_src = sid in ("V", "I")
        unit = "V" if sid == "V" else "A"
        self._set_pair_visible(self.c_src_type_lbl, self.c_src_type_combo, is_src)
        self.c_src_dc_lbl.setText(f"DC Level ({unit})")
        self._set_pair_visible(self.c_src_dc_lbl, self.c_src_dc_edit, is_src and mode == "DC")
        pulse_labels = {
            "v1": f"Low Level ({unit})", "v2": f"High Level ({unit})",
            "td": "Delay", "tr": "Rise Time", "tf": "Fall Time",
            "pw": "Pulse Width", "per": "Period",
        }
        for k, (lbl, ed) in self.c_src_pulse_rows.items():
            lbl.setText(pulse_labels[k])
            self._set_pair_visible(lbl, ed, is_src and mode == "Pulse")
        sine_labels = {
            "vo": f"Offset ({unit})", "va": f"Amplitude ({unit})",
            "freq": "Frequency", "td": "Delay", "theta": "Damping",
        }
        for k, (lbl, ed) in self.c_src_sine_rows.items():
            lbl.setText(sine_labels[k])
            self._set_pair_visible(lbl, ed, is_src and mode == "Sine")
        self._set_pair_visible(self.c_src_custom_lbl, self.c_src_custom_edit, is_src and mode == "Custom")

    def _rebuild_custom_param_fields(self, c: ComponentDef) -> None:
        while self.c_custom_params_form.rowCount():
            self.c_custom_params_form.removeRow(0)
        self._custom_param_widgets.clear()
        sym = self.doc.find_symbol(c.symbol_id)
        if not sym or not sym.custom_def:
            self.c_custom_params_box.setVisible(False)
            return
        params_spec = sym.custom_def.get("params", [])
        if not params_spec:
            self.c_custom_params_box.setVisible(False)
            return
        for pr in params_spec:
            pname = str(pr.get("name", ""))
            if not pname:
                continue
            ptype = str(pr.get("type", "string"))
            unit = str(pr.get("unit", ""))
            label = f"{pname} ({unit})" if unit else pname
            cur_val = str(c.params.get(pname, pr.get("default", "")))
            if ptype == "bool":
                w: QWidget = QCheckBox()
                w.setChecked(cur_val.lower() in ("1", "true", "yes"))
            elif ptype == "enum" and pr.get("options"):
                w = QComboBox()
                w.addItems([str(o) for o in pr["options"]])
                w.setCurrentText(cur_val)
            else:
                w = QLineEdit(cur_val)
                w.returnPressed.connect(self._apply_component)
            if pr.get("description"):
                w.setToolTip(str(pr["description"]))
            self.c_custom_params_form.addRow(label, w)
            self._custom_param_widgets[pname] = (ptype, w)
        self.c_custom_params_box.setVisible(bool(self._custom_param_widgets))

    def _configure_comp_fields(self, c: ComponentDef) -> None:
        sid = c.symbol_id
        sym = self.doc.find_symbol(sid)
        is_custom = bool(sym and sym.custom_def)
        is_src = sid in ("V", "I")
        is_model = sid in _MODEL_PLACEHOLDERS
        is_verilog = sid == "VERILOG"
        is_val = (not is_custom) and (sid in _PARAM_SYMBOLS or (not is_src and not is_model and not is_verilog and sid != "GND"))

        if is_val:
            label, ph = _PARAM_SYMBOLS.get(sid, ("Value", ""))
            self.c_val_lbl.setText(label)
            self.c_val_edit.setPlaceholderText(ph)
            if sid == "CLK":
                self.c_val_edit.setText(c.params.get("freq") or c.params.get("freq_hz") or c.value)
            else:
                self.c_val_edit.setText(c.value)
        self._set_pair_visible(self.c_val_lbl, self.c_val_edit, is_val)

        # Configure source waveform editor without exposing SPICE syntax.
        self.c_src_type_combo.blockSignals(True)
        custom_idx = self.c_src_type_combo.findText("Custom")
        if is_src:
            mode, fields = parse_source_value(c.value)
            if mode == "Custom" and custom_idx < 0:
                self.c_src_type_combo.addItem("Custom")
            elif mode != "Custom" and custom_idx >= 0:
                self.c_src_type_combo.removeItem(custom_idx)
            self.c_src_dc_edit.setText(fields.get("dc", ""))
            for k, (_, ed) in self.c_src_pulse_rows.items():
                ed.setText(fields.get(k, ""))
            for k, (_, ed) in self.c_src_sine_rows.items():
                ed.setText(fields.get(k, ""))
            self.c_src_custom_edit.setText(fields.get("custom", ""))
            self.c_src_type_combo.setCurrentText(mode)
            self._sync_source_rows(sid, mode)
        else:
            if custom_idx >= 0:
                self.c_src_type_combo.removeItem(custom_idx)
            self._sync_source_rows(sid, "")
        self.c_src_type_combo.blockSignals(False)

        self.c_model_edit.setPlaceholderText(_MODEL_PLACEHOLDERS.get(sid, ""))
        self.c_model_edit.setText(c.model_name)
        self._set_pair_visible(self.c_model_lbl, self.c_model_edit, is_model)

        self.c_verilog_edit.setText(c.verilog_path)
        self._set_pair_visible(self.c_verilog_lbl, self.c_verilog_row, is_verilog)
        self.c_sync_pins_btn.setVisible(is_verilog)

        active_io = {k: (lbl, ph) for k, lbl, ph in (_CLK_IO_FIELDS if sid == "CLK" else _VERILOG_IO_FIELDS if is_verilog else ())}
        for key, (lbl, ed) in self.c_io_rows.items():
            spec = active_io.get(key)
            if spec is not None:
                lbl.setText(spec[0])
                ed.setPlaceholderText(spec[1])
                if key == "clk_hz":
                    ed.setText(c.params.get("clk_hz") or c.params.get("clock_hz") or c.params.get("freq") or "")
                else:
                    ed.setText(c.params.get(key, ""))
            self._set_pair_visible(lbl, ed, spec is not None)
        has_adv_io = any(k != "clk_hz" for k in active_io)
        self.c_io_adv_btn.setVisible(has_adv_io)
        if not has_adv_io:
            self.c_io_adv_box.setVisible(False)
            self.c_io_adv_btn.setChecked(False)
        else:
            self.c_io_adv_box.setVisible(self.c_io_adv_btn.isChecked())
        self._set_pair_visible(self.c_pin_order_title, self.c_pin_order_lbl, False)
        self._rebuild_custom_param_fields(c)
        if sym and sym.custom_def and len(self.doc.effective_pins(c)) > 1:
            pins = self.doc.effective_pins(c)
            binding = sym.custom_def.get("binding", {})
            order = binding.get("pin_order") if isinstance(binding, dict) else None
            if isinstance(order, list) and order:
                by_id = {p.id: p for p in pins}
                parts = [f"{i + 1}: {by_id[pid].name if pid in by_id else pid}" for i, pid in enumerate(order)]
            else:
                parts = [f"{i + 1}: {p.name or p.id}" for i, p in enumerate(pins)]
            self.c_pin_order_lbl.setText("  ·  ".join(parts))
            self._set_pair_visible(self.c_pin_order_title, self.c_pin_order_lbl, True)

    def _refresh_inspector(self) -> None:
        if sip.isdeleted(self.scene) or sip.isdeleted(self.comp_box):
            return
        selected = self.scene.selectedItems()
        comps = [it for it in selected if isinstance(it, ComponentItem)]
        wires = [it for it in selected if isinstance(it, WireItem)]
        self.comp_box.setVisible(False)
        self.wire_box.setVisible(False)
        self.sim_box.setVisible(False)
        self._inspected_comp_id = None
        self._inspected_wire_id = None

        if len(comps) == 1 and not wires:
            c = comps[0].comp
            self._inspected_comp_id = c.id
            sym = self.doc.find_symbol(c.symbol_id)
            sym_label = sym.name if sym else c.symbol_id
            self.insp_header.setText(f"{sym_label}: {c.id}")
            self.c_id_edit.setText(c.id)
            self._configure_comp_fields(c)
            self.c_rot_combo.setCurrentText(str(c.rotation_deg % 360))
            self.c_mirror_chk.setChecked(c.mirrored)
            self.comp_box.setVisible(True)
        elif len(wires) == 1 and not comps:
            w = wires[0].wire
            self._inspected_wire_id = w.id
            self.insp_header.setText(f"Wire: {w.id}")
            self.w_id_lbl.setText(w.id)
            self.w_label_edit.setText(w.label)
            self.wire_box.setVisible(True)
        else:
            self.insp_header.setText("Simulation Setup")
            self.s_title_edit.setText(self.doc.title)
            analysis = next((d for d in self.doc.directives if d.type in ("tran", "ac", "dc", "op")), None)
            kind = analysis.type if analysis else "tran"
            idx_a = self.s_analysis_combo.findData(kind)
            self.s_analysis_combo.setCurrentIndex(idx_a if idx_a >= 0 else 0)
            tran = analysis if analysis and analysis.type == "tran" else None
            ac = analysis if analysis and analysis.type == "ac" else None
            dc = analysis if analysis and analysis.type == "dc" else None
            self.s_tstep_edit.setText(f"{tran.tstep:g}" if tran else "5e-6")
            self.s_tstop_edit.setText(f"{tran.tstop:g}" if tran else "5e-3")
            self.s_tmax_edit.setText(f"{tran.tmax:g}" if tran else "0")
            sw_val = ac.sweep_type if ac and ac.sweep_type else "dec"
            sw_idx = self.s_ac_sweep.findData(sw_val)
            self.s_ac_sweep.setCurrentIndex(sw_idx if sw_idx >= 0 else 0)
            self.s_ac_pts.setText(str(ac.points) if ac and ac.points else "50")
            self.s_ac_fstart.setText(f"{ac.fstart:g}" if ac else "10")
            self.s_ac_fstop.setText(f"{ac.fstop:g}" if ac else "1e6")
            self.s_dc_src.setText(dc.dc_source if dc else "V1")
            self.s_dc_start.setText(f"{dc.dc_start:g}" if dc else "0")
            self.s_dc_stop.setText(f"{dc.dc_stop:g}" if dc else "5")
            self.s_dc_step.setText(f"{dc.dc_step:g}" if dc else "0.1")
            self._update_analysis_fields(kind)
            self.s_vars_tbl.setRowCount(0)
            for d in self.doc.directives:
                if d.type != "var":
                    continue
                r = self.s_vars_tbl.rowCount()
                self.s_vars_tbl.insertRow(r)
                self.s_vars_tbl.setItem(r, 0, QTableWidgetItem(d.var_name))
                self.s_vars_tbl.setItem(r, 1, QTableWidgetItem(d.var_expr if d.var_expr else f"{d.var_value:g}"))
            br = self.doc.default_bridge
            self.s_brg_vil.setText(f"{br.get('vil', 0.8):g}")
            self.s_brg_vih.setText(f"{br.get('vih', 2.0):g}")
            self.s_brg_vol.setText(f"{br.get('vol', 0.0):g}")
            self.s_brg_voh.setText(f"{br.get('voh', 3.3):g}")
            self.s_brg_rout.setText(f"{br.get('r_out', 50.0):g}")
            self.sim_box.setVisible(True)

    def _resolve_verilog_path(self, raw: str) -> Optional[Path]:
        if not raw.strip():
            return None
        p = Path(raw.strip())
        if p.is_absolute():
            return p
        if self.current_path is not None:
            cand = (self.current_path.parent / p).resolve()
            if cand.exists():
                return cand
        if self.workspace is not None:
            cand = (self.workspace.rtl_dir / p).resolve()
            if cand.exists():
                return cand
        return p.resolve()

    def _edit_selected_verilog(self) -> None:
        resolved = self._resolve_verilog_path(self.c_verilog_edit.text())
        if resolved is None or not resolved.is_file():
            QMessageBox.information(self, "No Verilog File", "Pick or create a Verilog (.v / .sv) file first.")
            return
        self._open_verilog_window(resolved)

    def _new_verilog_for_selected(self) -> None:
        name, ok = QInputDialog.getText(self, "New Verilog Block", "Module name:", text="my_logic")
        if not ok or not name.strip():
            return
        try:
            if self.workspace is not None:
                p = self.workspace.create_verilog(name.strip())
                self._refresh_project_tree()
            else:
                target, _ = QFileDialog.getSaveFileName(self, "Save Verilog Module", f"{name.strip()}.v", "Verilog (*.v *.sv)")
                if not target:
                    return
                p = Path(target)
                mod = re.sub(r"[^A-Za-z0-9_]", "_", p.stem) or "my_logic"
                p.write_text(
                    f"module {mod}(\n    input logic clk,\n    output logic q\n);\n"
                    f"    always_ff @(posedge clk) q <= ~q;\nendmodule\n",
                    encoding="utf-8",
                )
        except Exception as exc:
            QMessageBox.warning(self, "Create Failed", str(exc))
            return
        if self.workspace and self.current_path:
            self.c_verilog_edit.setText(self.workspace.portable_path(p, self.current_path.parent))
        else:
            self.c_verilog_edit.setText(p.as_posix())
        self._apply_component()
        self._open_verilog_window(p)

    def _sync_selected_verilog_pins(self) -> None:
        if not self._inspected_comp_id:
            return
        old = next((c for c in self.doc.components if c.id == self._inspected_comp_id), None)
        if not old or old.symbol_id != "VERILOG":
            return
        resolved = self._resolve_verilog_path(self.c_verilog_edit.text() or old.verilog_path)
        if resolved is None or not resolved.is_file():
            QMessageBox.warning(self, "Verilog File Not Found", "Select an existing .v / .sv file first.")
            return
        mod_name, ports = parse_verilog_ports(resolved.read_text(encoding="utf-8", errors="replace"))
        if not ports:
            QMessageBox.warning(self, "No Ports Found", f"Could not detect input/output ports in '{resolved.name}'.")
            return
        inputs = [n for d, n in ports if d == "input"]
        outputs = [n for d, n in ports if d in ("output", "inout")]
        pins: list[PinDef] = []
        for i, pname in enumerate(inputs):
            pins.append(PinDef(f"in{i + 1}", pname, (0, 20 * (i + 1)), "digital", "input"))
        for i, pname in enumerate(outputs):
            pins.append(PinDef(f"out{i + 1}", pname, (60, 20 * (i + 1)), "digital", "output"))
        updated = copy.deepcopy(old)
        updated.pins = pins
        self.undo_stack.push(EditComponentCommand(self.doc, old.id, updated, self.scene.rebuild))
        self.statusBar().showMessage(
            f"Synced {len(pins)} pin(s) from module '{mod_name}' ({resolved.name})"
        )

    def _browse_verilog(self) -> None:
        start_dir = str(self.workspace.rtl_dir) if self.workspace else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Verilog Module", start_dir, "Verilog (*.v *.sv);;All Files (*)"
        )
        if not path:
            return
        p = Path(path)
        if self.workspace and self.current_path:
            self.c_verilog_edit.setText(self.workspace.portable_path(p, self.current_path.parent))
        else:
            self.c_verilog_edit.setText(p.as_posix())

    def _apply_component(self) -> None:
        if not self._inspected_comp_id:
            return
        old = next((c for c in self.doc.components if c.id == self._inspected_comp_id), None)
        if not old:
            return
        new_id = self.c_id_edit.text().strip() or old.id
        if new_id != old.id and any(c.id == new_id for c in self.doc.components):
            QMessageBox.warning(self, "Duplicate ID", f"Component '{new_id}' already exists.")
            return

        sid = old.symbol_id
        params = dict(old.params)
        value = old.value
        model_name = old.model_name
        verilog_path = old.verilog_path

        if sid in ("V", "I"):
            mode = self.c_src_type_combo.currentText()
            if mode == "DC":
                value = format_source_value("DC", {"dc": self.c_src_dc_edit.text()})
            elif mode == "Pulse":
                value = format_source_value("Pulse", {k: ed.text() for k, (_, ed) in self.c_src_pulse_rows.items()})
            elif mode == "Sine":
                value = format_source_value("Sine", {k: ed.text() for k, (_, ed) in self.c_src_sine_rows.items()})
            else:
                value = format_source_value("Custom", {"custom": self.c_src_custom_edit.text()})
        elif sid in _MODEL_PLACEHOLDERS:
            model_name = self.c_model_edit.text().strip()
        elif sid == "VERILOG":
            verilog_path = self.c_verilog_edit.text().strip()
            for key, _, _ in _VERILOG_IO_FIELDS:
                raw = self.c_io_rows[key][1].text().strip()
                if key == "clk_hz":
                    params.pop("clock_hz", None)
                    params.pop("freq", None)
                if raw:
                    params[key] = raw
                else:
                    params.pop(key, None)
        elif sid == "CLK":
            value = self.c_val_edit.text().strip()
            params.pop("freq", None)
            params.pop("freq_hz", None)
            for key, _, _ in _CLK_IO_FIELDS:
                raw = self.c_io_rows[key][1].text().strip()
                if raw:
                    params[key] = raw
                else:
                    params.pop(key, None)
        elif sid != "GND" and not self._custom_param_widgets:
            value = self.c_val_edit.text().strip()

        for pname, (ptype, w) in self._custom_param_widgets.items():
            if isinstance(w, QCheckBox):
                params[pname] = "true" if w.isChecked() else "false"
            elif isinstance(w, QComboBox):
                params[pname] = w.currentText()
            elif isinstance(w, QLineEdit):
                params[pname] = w.text().strip()

        updated = ComponentDef(
            id=new_id,
            symbol_id=old.symbol_id,
            value=value,
            position=old.position,
            rotation_deg=int(self.c_rot_combo.currentText()),
            mirrored=self.c_mirror_chk.isChecked(),
            model_name=model_name,
            model_card=old.model_card,
            verilog_path=verilog_path,
            params=params,
            pins=copy.deepcopy(old.pins),
        )
        idx = next(i for i, c in enumerate(self.doc.components) if c.id == old.id)

        def _rebuild_renamed() -> None:
            sel = {self.doc.components[idx].id} if idx < len(self.doc.components) else set()
            self.scene.rebuild(select_comps=sel, select_wires=set())

        self.undo_stack.push(EditComponentCommand(self.doc, old.id, updated, _rebuild_renamed))

    def _apply_wire(self) -> None:
        if not self._inspected_wire_id:
            return
        new_lbl = self.w_label_edit.text().strip()
        cmd = EditWireLabelCommand(self.doc, self._inspected_wire_id, new_lbl, self.scene.rebuild)
        self.undo_stack.push(cmd)
        if cmd.cleared:
            self.statusBar().showMessage(
                f"Moved net label '{new_lbl}' (removed duplicate label on the same connected net)"
            )

    def _apply_sim_setup(self) -> None:
        kind = self._current_analysis_kind()
        try:
            if kind == "tran":
                ad = DirectiveDef(
                    type="tran",
                    tstep=float(self.s_tstep_edit.text().strip() or "0"),
                    tstop=float(self.s_tstop_edit.text().strip() or "0"),
                    tstart=0.0,
                    tmax=float(self.s_tmax_edit.text().strip() or "0"),
                )
            elif kind == "ac":
                ad = DirectiveDef(
                    type="ac",
                    sweep_type=str(self.s_ac_sweep.currentData() or "dec"),
                    points=int(float(self.s_ac_pts.text().strip() or "50")),
                    fstart=float(self.s_ac_fstart.text().strip() or "10"),
                    fstop=float(self.s_ac_fstop.text().strip() or "1e6"),
                )
            elif kind == "dc":
                ad = DirectiveDef(
                    type="dc",
                    dc_source=self.s_dc_src.text().strip() or "V1",
                    dc_start=float(self.s_dc_start.text().strip() or "0"),
                    dc_stop=float(self.s_dc_stop.text().strip() or "5"),
                    dc_step=float(self.s_dc_step.text().strip() or "0.1"),
                )
            else:
                ad = DirectiveDef(type="op")

            new_bridge = copy.deepcopy(self.doc.default_bridge)
            new_bridge["vil"] = float(self.s_brg_vil.text().strip() or "0.8")
            new_bridge["vih"] = float(self.s_brg_vih.text().strip() or "2.0")
            new_bridge["vol"] = float(self.s_brg_vol.text().strip() or "0.0")
            new_bridge["voh"] = float(self.s_brg_voh.text().strip() or "3.3")
            new_bridge["r_out"] = float(self.s_brg_rout.text().strip() or "50")
        except ValueError:
            QMessageBox.warning(self, "Invalid Number", "Enter numeric values for analysis and bridge parameters.")
            return

        new_vars: list[DirectiveDef] = []
        for r in range(self.s_vars_tbl.rowCount()):
            ni, vi = self.s_vars_tbl.item(r, 0), self.s_vars_tbl.item(r, 1)
            name = ni.text().strip() if ni else ""
            raw_val = vi.text().strip() if vi else ""
            if not name:
                continue
            try:
                new_vars.append(DirectiveDef(type="var", var_name=name, var_value=float(raw_val), var_expr=""))
            except ValueError:
                new_vars.append(DirectiveDef(type="var", var_name=name, var_value=0.0, var_expr=raw_val))

        preserved = [copy.deepcopy(d) for d in self.doc.directives if d.type not in ("tran", "ac", "dc", "op", "var")]
        self.undo_stack.push(
            EditDocSettingsCommand(
                self.doc,
                self.s_title_edit.text().strip(),
                [*new_vars, ad, *preserved],
                self.scene.rebuild,
                new_bridge=new_bridge,
            )
        )
        self._update_title()

    # ---- Schematic File I/O ----

    def _replace_doc(self, new_doc: SchematicDoc, path: Optional[Path]) -> None:
        tab = self._active_tab()
        if tab is None:
            self._open_tab(new_doc, path, fit=True)
            return
        tab.doc = new_doc
        tab.path = path
        tab.undo_stack.clear()
        tab.undo_stack.setClean()
        tab.scene.doc = new_doc
        tab.scene.set_mode("select")
        tab.scene.set_error_components(set())
        tab.scene.rebuild(select_comps=set(), select_wires=set())
        tab.view.fit_all()
        self._update_tab_label(tab)
        if self.workspace and path is not None:
            self.workspace.set_active_schematic(path)
        self._persist_open_tabs()
        self._refresh_project_tree()
        self._update_title()

    def _new_doc(self) -> None:
        self._new_schematic_action()

    def _load_rc_example(self) -> None:
        if not self._confirm_discard():
            return
        self._replace_doc(make_rc_example(), None)

    def _load_mixed_example(self) -> None:
        if not self._confirm_discard():
            return
        self._replace_doc(make_mixed_signal_example(), None)

    def _open_dialog(self) -> None:
        start_dir = str(self.workspace.schematics_dir) if self.workspace else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Schematic", start_dir, "MixSim Schematic (*.json);;All Files (*)"
        )
        if path:
            self.load_file(path, check_dirty=False, in_new_tab=True)

    def load_file(self, path: str | Path, check_dirty: bool = True, in_new_tab: bool = False) -> None:
        p = Path(path).resolve()
        if in_new_tab:
            for i, t in enumerate(self._tabs):
                if t.path is not None and t.path.resolve() == p:
                    self.sch_tabs.setCurrentIndex(i)
                    return
        if not in_new_tab and check_dirty and not self._confirm_discard():
            return
        try:
            doc = SchematicDoc.from_json_string(p.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "Open Error", str(exc))
            return
        if in_new_tab:
            self._open_tab(doc, p, fit=True, make_active=True)
            if self.workspace:
                self.workspace.set_active_schematic(p)
            self._refresh_project_tree()
        else:
            self._replace_doc(doc, p)

    def _save_tab(self, tab: SchematicTab) -> bool:
        if tab.path is None:
            idx = self.sch_tabs.indexOf(tab.view)
            if idx >= 0:
                self.sch_tabs.setCurrentIndex(idx)
            return self._save_as()
        try:
            tab.path.write_text(tab.doc.to_json_string(), encoding="utf-8")
        except Exception as exc:
            QMessageBox.critical(self, "Save Error", str(exc))
            return False
        tab.undo_stack.setClean()
        self._update_tab_label(tab)
        self._update_title()
        self._refresh_project_tree()
        self.statusBar().showMessage(f"Saved {tab.path.name}")
        self.file_saved.emit(tab.path)
        return True

    def _save(self) -> bool:
        tab = self._active_tab()
        return False if tab is None else self._save_tab(tab)

    def _save_all(self) -> bool:
        ok = True
        for tab in list(self._tabs):
            if not sip.isdeleted(tab.undo_stack) and not tab.undo_stack.isClean():
                if not self._save_tab(tab):
                    ok = False
        return ok

    def _save_as(self) -> bool:
        tab = self._active_tab()
        if tab is None:
            return False
        default_dir = self.workspace.schematics_dir if self.workspace else Path.cwd()
        safe_title = re.sub(r'[<>:"/\\|?*]+', "_", tab.doc.title).strip() or "schematic"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Schematic", str(default_dir / f"{safe_title}.json"), "MixSim Schematic (*.json)"
        )
        if not path:
            return False
        target = Path(path)
        try:
            target.write_text(tab.doc.to_json_string(), encoding="utf-8")
        except Exception as exc:
            QMessageBox.critical(self, "Save Error", str(exc))
            return False
        tab.path = target
        tab.undo_stack.setClean()
        self._update_tab_label(tab)
        if self.workspace:
            self.workspace.set_active_schematic(target)
        self._persist_open_tabs()
        self._update_title()
        self._refresh_project_tree()
        self.statusBar().showMessage(f"Saved {target.name}")
        self.file_saved.emit(target)
        return True

    # ---- Simulation & Console ----

    def _clear_error_highlights(self) -> None:
        self.scene.set_error_components(set())
        self.error_list.clear()
        self.console_tabs.setTabText(0, "Issues (0)")
        self.console_status_lbl.setText("Cleared")

    def _populate_issues(self, issues: list[ConsoleIssue]) -> None:
        self.error_list.clear()
        sev_colors = {
            "ERROR": QColor("#ff4d6d"),
            "WARN": QColor("#ffd166"),
            "INFO": QColor("#4cc9f0"),
        }
        err_count = 0
        for issue in issues:
            if issue.severity == "ERROR":
                err_count += 1
            where = []
            if issue.comp_ids:
                where.append(f"comp={','.join(issue.comp_ids)}")
            if issue.pin_id:
                where.append(f"pin={issue.pin_id}")
            if issue.net_name:
                where.append(f"net={issue.net_name}")
            prefix = f"[{issue.severity}] [{issue.code}]" + (" " + " ".join(where) if where else "")
            text = f"{prefix} — {issue.message}" + (f"\n    Hint: {issue.hint}" if issue.hint else "")
            item = QListWidgetItem(text)
            item.setForeground(sev_colors.get(issue.severity, SYM_COLOR))
            item.setData(Qt.ItemDataRole.UserRole, issue.comp_ids)
            self.error_list.addItem(item)
        self.console_tabs.setTabText(0, f"Issues ({len(issues)})")
        if err_count:
            self.console_tabs.setCurrentIndex(0)
            self.console_status_lbl.setText(f"{err_count} error(s) — click an issue to highlight")

    def _on_issue_clicked(self, item: QListWidgetItem) -> None:
        comp_ids = item.data(Qt.ItemDataRole.UserRole) or []
        if not comp_ids:
            return
        self.scene.set_error_components(set(comp_ids))
        self.scene.clearSelection()
        first_item = None
        for cid in comp_ids:
            gitem = self.scene._comp_items.get(cid)
            if gitem is not None:
                gitem.setSelected(True)
                if first_item is None:
                    first_item = gitem
        if first_item is not None:
            self.view.centerOn(first_item)
        self.statusBar().showMessage(f"Highlighted: {', '.join(comp_ids)}")

    def _set_sim_busy(self, busy: bool) -> None:
        self.sim_act.setEnabled(not busy)
        self.retry_btn.setEnabled(not busy)
        self.stop_act.setEnabled(busy)

    def stop_simulation(self) -> None:
        if self._proc is None or self._proc.state() == QProcess.ProcessState.NotRunning:
            return
        self._proc.terminate()
        if not self._proc.waitForFinished(1000):
            self._proc.kill()
            self._proc.waitForFinished(1000)
        self._set_sim_busy(False)
        self.console_status_lbl.setText("Stopped")

    def _show_waveform_file(self, bin_path: Path, new_window: bool = False) -> None:
        from waveform_viewer import WaveformAnalyzerWindow

        if new_window:
            win = WaveformAnalyzerWindow(bin_path)
            self._extra_wf_wins.append(win)
            win.show()
            win.raise_()
            return
        if self._waveform_win is None or sip.isdeleted(self._waveform_win):
            self._waveform_win = WaveformAnalyzerWindow()
        self._waveform_win.load_file(bin_path)
        self._waveform_win.show()
        self._waveform_win.raise_()

    def _prepare_sim_paths(self) -> Optional[tuple[Path, Path, Path]]:
        """Return (schematic_json, work_dir, out_bin) isolated per schematic."""
        if self.workspace is not None:
            out_bin = self.workspace.sim_output_for(self.current_path, self.doc.title)
            if self.current_path is not None:
                if not self._save():
                    return None
                sch_path = self.current_path
                work_dir = self.workspace.sim_dir / f".work_{out_bin.stem}"
                work_dir.mkdir(parents=True, exist_ok=True)
            else:
                work_dir = self.workspace.sim_dir / f".work_{out_bin.stem}_{id(self)}"
                work_dir.mkdir(parents=True, exist_ok=True)
                sch_path = work_dir / "schematic.json"
                sch_path.write_text(self.doc.to_json_string(), encoding="utf-8")
            return sch_path, work_dir, out_bin

        if self._sim_tmpdir is None:
            self._sim_tmpdir = tempfile.TemporaryDirectory(prefix="mixsim_sim_")
        work_dir = Path(self._sim_tmpdir.name)
        if self.current_path is not None:
            if not self._save():
                return None
            sch_path = self.current_path
        else:
            sch_path = work_dir / "schematic.json"
            sch_path.write_text(self.doc.to_json_string(), encoding="utf-8")
        return sch_path, work_dir, work_dir / "result.bin"

    def run_simulation(self, preset: Optional[str] = None) -> None:
        if self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning:
            self.statusBar().showMessage("Simulation already running…")
            return
        if not CLI_EXE.exists():
            self.console.setPlainText(f"mixsim-cli not found at {CLI_EXE}. Build with cmake first.")
            return

        # Automatically apply pending Simulation Setup edits (e.g. switching Tran/AC/DC/OP)
        # so pressing F7 always runs the analysis mode currently visible in the Inspector.
        if hasattr(self, "sim_box") and self.sim_box.isVisible():
            try:
                cur_kind = self._current_analysis_kind()
                existing_ad = next((d for d in self.doc.directives if d.type in ("tran", "ac", "dc", "op")), None)
                if existing_ad is None or existing_ad.type != cur_kind:
                    self._apply_sim_setup()
            except Exception:
                pass

        self.scene.set_error_components(set())
        self.error_list.clear()
        self.console_tabs.setTabText(0, "Issues (0)")
        label = f" (preset={preset})" if preset else ""
        self.console.setPlainText(f"Compiling & simulating '{self.doc.title}'{label}...\n")
        self.console_status_lbl.setText(f"Running{label}...")
        self._set_sim_busy(True)

        paths = self._prepare_sim_paths()
        if paths is None:
            self._set_sim_busy(False)
            return
        sch_path, work_dir, self._sim_out_bin = paths

        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        if sys.platform == "win32":
            cur_path = env.value("PATH", "")
            for extra in (
                str(ROOT / "bin"),
                str(ROOT / "verilator" / "bin"),
                "C:/msys64/ucrt64/bin",
                "D:/msys64/ucrt64/bin",
                "C:/msys64/mingw64/bin",
                "D:/msys64/mingw64/bin",
                "C:/tools/msys64/mingw64/bin",
                "D:/Program-Files/verilator/oss-cad-suite/bin",
            ):
                if Path(extra).is_dir() and extra not in cur_path:
                    cur_path = f"{extra};{cur_path}"
            env.insert("PATH", cur_path)
            for scripts in (
                ROOT / "share" / "ngspice" / "scripts",
                Path("C:/msys64/ucrt64/share/ngspice/scripts"),
                Path("D:/msys64/ucrt64/share/ngspice/scripts"),
                Path("C:/msys64/mingw64/share/ngspice/scripts"),
                Path("D:/msys64/mingw64/share/ngspice/scripts"),
                Path("C:/tools/msys64/mingw64/share/ngspice/scripts"),
            ):
                if scripts.is_dir() and not env.contains("SPICE_SCRIPTS"):
                    env.insert("SPICE_SCRIPTS", str(scripts))
                    break
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(self._on_sim_output)
        proc.finished.connect(self._on_sim_finished)
        proc.errorOccurred.connect(self._on_sim_error)
        self._proc = proc
        args = ["--schematic", str(sch_path), "--work-dir", str(work_dir), "--out", str(self._sim_out_bin)]
        if self.workspace is not None:
            args.extend(["--workspace", str(self.workspace.root)])
        if preset:
            args.extend(["--preset", preset])
        proc.start(str(CLI_EXE), args)

    def _on_sim_output(self) -> None:
        if self._proc is None:
            return
        chunk = bytes(self._proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if not chunk:
            return
        cursor = self.console.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(chunk)
        self.console.setTextCursor(cursor)

    def _on_sim_error(self, _err) -> None:
        if self._proc is None:
            return
        if self._proc.error() == QProcess.ProcessError.FailedToStart:
            self._set_sim_busy(False)
            msg = f"Failed to start {CLI_EXE}: {self._proc.errorString()}"
            self.console.appendPlainText(msg)
            self.console_status_lbl.setText("Launch failed")
            self.statusBar().showMessage(msg)

    def _on_sim_finished(self, exit_code: int, _status) -> None:
        self._set_sim_busy(False)
        out_text = self.console.toPlainText()
        issues = parse_console_diagnostics(out_text, self.doc)
        self._populate_issues(issues)
        if exit_code != 0:
            bad = {cid for issue in issues if issue.severity == "ERROR" for cid in issue.comp_ids}
            if bad:
                self.scene.set_error_components(bad)
            self.statusBar().showMessage(f"Simulation failed (exit {exit_code})")
            return

        preset_m = re.search(r"\bpreset=([A-Za-z0-9_-]+)", out_text)
        attempts_m = re.search(r"\battempts=(\d+)", out_text)
        info = "Simulation OK"
        if preset_m and attempts_m:
            info += f" (preset={preset_m.group(1)}, attempts={attempts_m.group(1)})"
        self.console_status_lbl.setText(info)
        self.statusBar().showMessage(f"{info} — refreshing Data Display")
        if self.workspace:
            self._refresh_project_tree()
        if self._sim_out_bin and self._sim_out_bin.exists():
            self.simulation_finished.emit(self._sim_out_bin)
            self._show_waveform_file(self._sim_out_bin)


_APP_ICON = Path(__file__).resolve().parent.parent / "img" / ("schematic.ico" if sys.platform == "win32" else "schematic.png")


def main() -> int:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("mixsim.app")
    app = QApplication(sys.argv)
    if _APP_ICON.exists():
        app.setWindowIcon(QIcon(str(_APP_ICON)))
    init_path = sys.argv[1] if len(sys.argv) > 1 else None
    if init_path is None:
        from app import MixSimWindow

        win = MixSimWindow()
        win.show()
        return app.exec()
    p = Path(init_path)
    if p.is_dir() or p.name in (WORKSPACE_FILE_V2, WORKSPACE_FILE):
        from app import WorkspaceWindow

        has_ws = (p.is_file() and p.name in (WORKSPACE_FILE_V2, WORKSPACE_FILE)) or (
            (p / WORKSPACE_FILE_V2).is_file() or (p / WORKSPACE_FILE).is_file()
        )
        ws = open_workspace(p) if has_ws else init_workspace(p)
        win = WorkspaceWindow(ws)
    else:
        win = SchematicEditorWindow(p)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

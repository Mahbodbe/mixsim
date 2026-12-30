"""MixSim Phase 4: ADS-Grade Schematic Editor.

Connected directly to the Phase 2 SchematicDocument JSON schema and Phase 1/2
mixsim-cli compiler/simulation runner, auto-refreshing the Phase 3 Data Display.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QLineF, QPointF, QProcess, QProcessEnvironment, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QUndoCommand,
    QUndoStack,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

# Reuse Phase 3 dark-mode theme for visual consistency across the IDE.
_GUI_DIR = Path(__file__).resolve().parent
if str(_GUI_DIR) not in sys.path:
    sys.path.insert(0, str(_GUI_DIR))

from waveform_viewer import DARK_STYLESHEET  # noqa: E402

ROOT = _GUI_DIR.parent
_CLI_NAME = "mixsim-cli.exe" if sys.platform == "win32" else "mixsim-cli"
CLI_EXE = next(
    (p for p in (ROOT / "bin" / _CLI_NAME, ROOT / "build" / _CLI_NAME) if p.exists()),
    ROOT / "build" / _CLI_NAME,
)

GRID = 10  # 10px / 100mil logical integer grid
BG_CANVAS = QColor("#0e1116")
GRID_MINOR = QColor("#1a202b")
GRID_MAJOR = QColor("#252e3d")
WIRE_COLOR = QColor("#56cfe1")
WIRE_SELECTED = QColor("#ffd166")
WIRE_PREVIEW = QColor("#ffd166")
JUNCTION_COLOR = QColor("#56cfe1")
SYM_COLOR = QColor("#d9e1ec")
SYM_SELECTED = QColor("#ffd166")
SYM_ERROR = QColor("#ff4d6d")
PIN_COLORS = {
    "analog": QColor("#4cc9f0"),
    "digital": QColor("#70e000"),
    "power": QColor("#f77f00"),
    "ground": QColor("#ffd166"),
}


# ---------------------------------------------------------------------------
# Data model matching src/core/model/schematic_document.hpp exactly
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

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "spice_prefix": self.spice_prefix,
            "pins": [p.to_dict() for p in self.pins],
        }

    @staticmethod
    def from_dict(d: dict) -> SymbolDef:
        return SymbolDef(
            id=d.get("id", ""),
            name=d.get("name", ""),
            spice_prefix=d.get("spice_prefix", ""),
            pins=[PinDef.from_dict(p) for p in d.get("pins", [])],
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

    def transform_local(self, lx: int, ly: int) -> tuple[int, int]:
        if self.mirrored:
            lx = -lx
        rot = ((self.rotation_deg % 360) + 360) % 360
        if rot == 90:
            return (-ly, lx)
        if rot == 180:
            return (-lx, -ly)
        if rot == 270:
            return (ly, -lx)
        return (lx, ly)

    def pin_world_pos(self, pin: PinDef) -> tuple[int, int]:
        rx, ry = self.transform_local(pin.local_pos[0], pin.local_pos[1])
        return (self.position[0] + rx, self.position[1] + ry)

    def to_dict(self) -> dict:
        return {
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

    @staticmethod
    def from_dict(d: dict) -> ComponentDef:
        pos = d.get("position", {})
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
        )


@dataclass
class WireDef:
    id: str
    start: tuple[int, int]
    end: tuple[int, int]
    label: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "start": {"x": self.start[0], "y": self.start[1]},
            "end": {"x": self.end[0], "y": self.end[1]},
            "label": self.label,
        }

    @staticmethod
    def from_dict(d: dict) -> WireDef:
        s = d.get("start", {})
        e = d.get("end", {})
        return WireDef(
            id=d.get("id", ""),
            start=(int(s.get("x", 0)), int(s.get("y", 0))),
            end=(int(e.get("x", 0)), int(e.get("y", 0))),
            label=d.get("label", ""),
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
        SymbolDef("CLK", "Digital Clock (d_osc)", "CLK", [
            PinDef("out", "out", (0, 0), "digital", "output"),
        ]),
        SymbolDef("VERILOG", "Verilog Module (d_cosim)", "VERILOG", [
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
        return None

    def effective_pins(self, comp: ComponentDef) -> list[PinDef]:
        if comp.pins:
            return comp.pins
        sym = self.find_symbol(comp.symbol_id)
        return sym.pins if sym else []

    def next_comp_id(self, symbol_id: str) -> str:
        prefix = symbol_id if symbol_id not in ("VERILOG",) else "U"
        if symbol_id == "GND":
            prefix = "G"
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
        syms = [SymbolDef.from_dict(s) for s in raw.get("symbols", [])]
        if not syms:
            syms = builtin_symbols()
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
    """ANA-01 RC step response example ready to simulate with F7."""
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
    """Mixed-signal 1 MHz digital clock driving an analog RC filter (auto D2A bridge)."""
    doc = SchematicDoc(title="Mixed-Signal Clock + RC Filter")
    doc.components = [
        ComponentDef(id="CLK1", symbol_id="CLK", value="1Meg", position=(0, 0)),
        ComponentDef(id="R1", symbol_id="R", value="1k", position=(0, 0)),
        ComponentDef(id="C1", symbol_id="C", value="10n", position=(80, 0)),
        ComponentDef(id="G1", symbol_id="GND", value="", position=(80, 60)),
    ]
    doc.wires = [
        WireDef("w1", (40, 0), (80, 0), label="rc_out"),
        WireDef("w2", (80, 40), (80, 60), label="GND"),
    ]
    doc.directives = [DirectiveDef(type="tran", tstep=100e-9, tstop=30e-6, tstart=0.0, tmax=0.0)]
    return doc


def find_junction_points(doc: SchematicDoc) -> list[tuple[int, int]]:
    """Return grid points needing a visual junction dot (never bare crossings)."""
    counts: dict[tuple[int, int], int] = {}
    t_junctions: set[tuple[int, int]] = set()

    for w in doc.wires:
        counts[w.start] = counts.get(w.start, 0) + 1
        counts[w.end] = counts.get(w.end, 0) + 1

    pin_pts: list[tuple[int, int]] = []
    for c in doc.components:
        for p in doc.effective_pins(c):
            pt = c.pin_world_pos(p)
            pin_pts.append(pt)
            counts[pt] = counts.get(pt, 0) + 1

    for w in doc.wires:
        for pt in list(counts.keys()):
            if point_strictly_inside(pt, w.start, w.end):
                t_junctions.add(pt)

    return sorted(p for p, cnt in counts.items() if cnt >= 3 or p in t_junctions)


# ---------------------------------------------------------------------------
# Command Pattern (QUndoStack) — deterministic & byte-for-byte reversible
# ---------------------------------------------------------------------------

class AddComponentCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, comp: ComponentDef, on_change) -> None:
        super().__init__(f"Add {comp.id}")
        self.doc = doc
        self.comp = copy.deepcopy(comp)
        self.on_change = on_change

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
    ) -> None:
        super().__init__("Move component(s)")
        self.doc = doc
        self.moves = list(moves)
        self.on_change = on_change

    def _apply(self, use_new: bool) -> None:
        by_id = {c.id: c for c in self.doc.components}
        for cid, old_pos, new_pos in self.moves:
            if cid in by_id:
                by_id[cid].position = new_pos if use_new else old_pos
        self.on_change()

    def redo(self) -> None:
        self._apply(True)

    def undo(self) -> None:
        self._apply(False)


class RotateComponentCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, comp_ids: list[str], delta_deg: int, on_change) -> None:
        super().__init__("Rotate component(s)")
        self.doc = doc
        self.delta = delta_deg
        self.old_rots = {c.id: c.rotation_deg for c in doc.components if c.id in comp_ids}
        self.on_change = on_change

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
        self.doc = doc
        self.old_states = {c.id: c.mirrored for c in doc.components if c.id in comp_ids}
        self.on_change = on_change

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
        self.doc = doc
        self.wires = [copy.deepcopy(w) for w in wires]
        self.on_change = on_change

    def redo(self) -> None:
        for w in self.wires:
            self.doc.wires.append(copy.deepcopy(w))
        self.on_change()

    def undo(self) -> None:
        for _ in self.wires:
            self.doc.wires.pop()
        self.on_change()


class DeleteItemsCommand(QUndoCommand):
    """Stores exact indices so undo restores byte-for-byte identical ordering."""

    def __init__(
        self,
        doc: SchematicDoc,
        comp_ids: set[str],
        wire_ids: set[str],
        on_change,
    ) -> None:
        super().__init__("Delete item(s)")
        self.doc = doc
        self.saved_comps = [
            (i, copy.deepcopy(c))
            for i, c in enumerate(doc.components)
            if c.id in comp_ids
        ]
        self.saved_wires = [
            (i, copy.deepcopy(w))
            for i, w in enumerate(doc.wires)
            if w.id in wire_ids
        ]
        self.on_change = on_change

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
    def __init__(
        self,
        doc: SchematicDoc,
        comp_id: str,
        new_state: ComponentDef,
        on_change,
    ) -> None:
        super().__init__(f"Edit {comp_id}")
        self.doc = doc
        self.index = next(i for i, c in enumerate(doc.components) if c.id == comp_id)
        self.old_state = copy.deepcopy(doc.components[self.index])
        self.new_state = copy.deepcopy(new_state)
        self.on_change = on_change

    def redo(self) -> None:
        self.doc.components[self.index] = copy.deepcopy(self.new_state)
        self.on_change()

    def undo(self) -> None:
        self.doc.components[self.index] = copy.deepcopy(self.old_state)
        self.on_change()


class EditWireLabelCommand(QUndoCommand):
    def __init__(self, doc: SchematicDoc, wire_id: str, new_label: str, on_change) -> None:
        super().__init__("Edit wire label")
        self.doc = doc
        self.index = next(i for i, w in enumerate(doc.wires) if w.id == wire_id)
        self.old_label = doc.wires[self.index].label
        self.new_label = new_label
        self.on_change = on_change

    def redo(self) -> None:
        self.doc.wires[self.index].label = self.new_label
        self.on_change()

    def undo(self) -> None:
        self.doc.wires[self.index].label = self.old_label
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
        self.doc = doc
        self.old_title = doc.title
        self.new_title = new_title
        self.old_dirs = [copy.deepcopy(d) for d in doc.directives]
        self.new_dirs = [copy.deepcopy(d) for d in new_directives]
        self.old_bridge = copy.deepcopy(doc.default_bridge)
        self.new_bridge = copy.deepcopy(new_bridge) if new_bridge is not None else copy.deepcopy(doc.default_bridge)
        self.on_change = on_change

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
# Graphics items (upright labels, crisp symbols, exact pin positions)
# ---------------------------------------------------------------------------

def _default_value(symbol_id: str) -> str:
    return {
        "R": "1k",
        "C": "1u",
        "L": "1m",
        "V": "5",
        "I": "1m",
        "D": "",
        "Q": "",
        "M": "",
        "S": "",
        "E": "1e6",
        "CLK": "1Meg",
        "VERILOG": "",
        "GND": "",
    }.get(symbol_id, "")


class ComponentItem(QGraphicsItem):
    def __init__(self, doc: SchematicDoc, comp: ComponentDef, highlighted: bool = False) -> None:
        super().__init__()
        self.doc = doc
        self.comp = comp
        self.highlighted = highlighted
        self.setPos(comp.position[0], comp.position[1])
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setZValue(2)
        self._bounds = self._compute_bounds()

    def _compute_bounds(self) -> QRectF:
        pts = [(0, 0)]
        for p in self.doc.effective_pins(self.comp):
            pts.append(self.comp.transform_local(p.local_pos[0], p.local_pos[1]))
        if self.comp.symbol_id == "VERILOG":
            pts.extend([self.comp.transform_local(0, 0), self.comp.transform_local(60, 40)])
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return QRectF(min(xs) - 22, min(ys) - 22, (max(xs) - min(xs)) + 44, (max(ys) - min(ys)) + 44)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._bounds

    def _pt(self, x: float, y: float) -> QPointF:
        rx, ry = self.comp.transform_local(x, y)
        return QPointF(rx, ry)

    def paint(self, p: QPainter, _opt, _widget=None) -> None:  # noqa: N802
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        sid = self.comp.symbol_id
        color = SYM_ERROR if self.highlighted else (SYM_SELECTED if self.isSelected() else SYM_COLOR)
        pen = QPen(color, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)

        if self.highlighted:
            p.setBrush(QBrush(QColor(255, 77, 109, 40)))
            p.drawRoundedRect(self._bounds.adjusted(4, 4, -4, -4), 6, 6)
            p.setBrush(Qt.BrushStyle.NoBrush)

        if sid == "R":
            pts = [
                (0, 0), (8, 0), (11, -6), (15, 6), (19, -6),
                (23, 6), (27, -6), (31, 6), (33, 0), (40, 0),
            ]
            p.drawPolyline(QPolygonF([self._pt(x, y) for x, y in pts]))
        elif sid == "C":
            p.drawLine(self._pt(0, 0), self._pt(0, 17))
            p.drawLine(self._pt(-10, 17), self._pt(10, 17))
            p.drawLine(self._pt(-10, 23), self._pt(10, 23))
            p.drawLine(self._pt(0, 23), self._pt(0, 40))
        elif sid == "L":
            p.drawLine(self._pt(0, 0), self._pt(6, 0))
            path = QPainterPath(self._pt(6, 0))
            for i in range(4):
                x0 = 6 + i * 7
                path.quadTo(self._pt(x0 + 3.5, -10), self._pt(x0 + 7, 0))
            path.lineTo(self._pt(40, 0))
            p.drawPath(path)
        elif sid == "V":
            p.drawLine(self._pt(0, 0), self._pt(0, 8))
            p.drawLine(self._pt(0, 32), self._pt(0, 40))
            p.drawEllipse(self._pt(0, 20), 12, 12)
            # + and - marks
            p.drawLine(self._pt(-3, 15), self._pt(3, 15))
            p.drawLine(self._pt(0, 12), self._pt(0, 18))
            p.drawLine(self._pt(-3, 25), self._pt(3, 25))
        elif sid == "I":
            p.drawLine(self._pt(0, 0), self._pt(0, 8))
            p.drawLine(self._pt(0, 32), self._pt(0, 40))
            p.drawEllipse(self._pt(0, 20), 12, 12)
            p.drawLine(self._pt(0, 27), self._pt(0, 13))
            p.drawLine(self._pt(0, 13), self._pt(-4, 18))
            p.drawLine(self._pt(0, 13), self._pt(4, 18))
        elif sid == "D":
            p.drawLine(self._pt(0, 0), self._pt(14, 0))
            p.drawPolygon(QPolygonF([self._pt(14, -8), self._pt(14, 8), self._pt(26, 0)]))
            p.drawLine(self._pt(26, -8), self._pt(26, 8))
            p.drawLine(self._pt(26, 0), self._pt(40, 0))
        elif sid == "Q":
            p.drawLine(self._pt(0, 20), self._pt(16, 20))
            p.drawLine(self._pt(16, 8), self._pt(16, 32))
            p.drawLine(self._pt(16, 14), self._pt(30, 0))
            p.drawLine(self._pt(16, 26), self._pt(30, 40))
            p.drawPolygon(QPolygonF([self._pt(30, 40), self._pt(22, 36), self._pt(26, 32)]))
        elif sid == "M":
            p.drawLine(self._pt(0, 20), self._pt(14, 20))
            p.drawLine(self._pt(14, 8), self._pt(14, 32))
            p.drawLine(self._pt(18, 8), self._pt(18, 32))
            p.drawLine(self._pt(18, 12), self._pt(30, 12))
            p.drawLine(self._pt(30, 12), self._pt(30, 0))
            p.drawLine(self._pt(18, 28), self._pt(30, 28))
            p.drawLine(self._pt(30, 28), self._pt(30, 40))
            p.drawLine(self._pt(18, 20), self._pt(40, 20))
        elif sid == "S":
            p.drawLine(self._pt(0, 10), self._pt(12, 10))
            p.drawLine(self._pt(12, 10), self._pt(28, 2))
            p.drawLine(self._pt(28, 10), self._pt(40, 10))
            p.setPen(QPen(color, 1.2, Qt.PenStyle.DashLine))
            p.drawLine(self._pt(0, 30), self._pt(40, 30))
            p.drawLine(self._pt(20, 30), self._pt(20, 8))
            p.setPen(pen)
        elif sid == "E":
            p.drawPolygon(QPolygonF([self._pt(10, 2), self._pt(10, 38), self._pt(44, 20)]))
            p.drawLine(self._pt(0, 10), self._pt(10, 10))
            p.drawLine(self._pt(0, 30), self._pt(10, 30))
            p.drawLine(self._pt(44, 20), self._pt(50, 20))
            p.drawLine(self._pt(30, 28), self._pt(30, 40))
        elif sid == "GND":
            p.drawLine(self._pt(0, 0), self._pt(0, 10))
            p.drawLine(self._pt(-10, 10), self._pt(10, 10))
            p.drawLine(self._pt(-6, 15), self._pt(6, 15))
            p.drawLine(self._pt(-3, 20), self._pt(3, 20))
        elif sid == "CLK":
            p.drawPolygon(QPolygonF([
                self._pt(-28, -10), self._pt(-8, -10), self._pt(0, 0),
                self._pt(-8, 10), self._pt(-28, 10),
            ]))
            sq = [(-24, 4), (-20, 4), (-20, -4), (-15, -4), (-15, 4), (-11, 4)]
            p.drawPolyline(QPolygonF([self._pt(x, y) for x, y in sq]))
        elif sid == "VERILOG":
            p.setBrush(QBrush(QColor("#1a2433")))
            p.drawPolygon(QPolygonF([
                self._pt(8, 0), self._pt(52, 0), self._pt(52, 40), self._pt(8, 40),
            ]))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for pin in self.doc.effective_pins(self.comp):
                lx, ly = pin.local_pos
                edge_x = 8 if lx < 30 else 52
                p.drawLine(self._pt(lx, ly), self._pt(edge_x, ly))
        else:
            p.drawPolygon(QPolygonF([
                self._pt(-12, -12), self._pt(12, -12), self._pt(12, 12), self._pt(-12, 12),
            ]))

        # Pin terminal dots colored by domain
        for pin in self.doc.effective_pins(self.comp):
            pos = self._pt(pin.local_pos[0], pin.local_pos[1])
            p.setPen(QPen(QColor("#0e1116"), 0.8))
            p.setBrush(QBrush(PIN_COLORS.get(pin.domain, PIN_COLORS["analog"])))
            p.drawEllipse(pos, 3.0, 3.0)

        # Upright readable reference & value label
        if sid != "GND":
            p.setFont(QFont("Consolas", 8))
            p.setPen(color)
            lbl = self.comp.id
            if self.comp.value:
                short_val = self.comp.value if len(self.comp.value) <= 18 else self.comp.value[:16] + "…"
                lbl = f"{lbl}\n{short_val}"
            elif self.comp.verilog_path:
                lbl = f"{lbl}\n{Path(self.comp.verilog_path).name}"
            br = self._bounds.adjusted(10, 0, -10, 0)
            p.drawText(QRectF(br.center().x() - 45, br.top() - 4, 90, 26), Qt.AlignmentFlag.AlignCenter, lbl)

    def itemChange(self, change, value):  # noqa: N802
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and isinstance(value, QPointF):
            sx, sy = snap_pt(value.x(), value.y())
            return QPointF(sx, sy)
        return super().itemChange(change, value)


class WireItem(QGraphicsLineItem):
    def __init__(self, wire: WireDef) -> None:
        super().__init__(QLineF(wire.start[0], wire.start[1], wire.end[0], wire.end[1]))
        self.wire = wire
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(1)

    def shape(self) -> QPainterPath:
        stroker_path = QPainterPath()
        stroker_path.moveTo(self.line().p1())
        stroker_path.lineTo(self.line().p2())
        from PyQt6.QtGui import QPainterPathStroker
        stroker = QPainterPathStroker()
        stroker.setWidth(8.0)
        return stroker.createStroke(stroker_path)

    def paint(self, p: QPainter, _opt, _widget=None) -> None:  # noqa: N802
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = WIRE_SELECTED if self.isSelected() else WIRE_COLOR
        p.setPen(QPen(col, 2.2 if self.isSelected() else 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(self.line())
        if self.wire.label:
            mid = self.line().center()
            p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
            p.setPen(QColor("#ffd166"))
            p.drawText(QPointF(mid.x() + 4, mid.y() - 4), self.wire.label)


# ---------------------------------------------------------------------------
# Interactive QGraphicsScene & QGraphicsView
# ---------------------------------------------------------------------------

class SchematicScene(QGraphicsScene):
    selection_changed_info = pyqtSignal()
    status_hint = pyqtSignal(str)
    double_clicked_item = pyqtSignal(object)

    def __init__(self, doc: SchematicDoc, undo_stack: QUndoStack, parent=None) -> None:
        super().__init__(parent)
        self.doc = doc
        self.undo_stack = undo_stack
        self.setSceneRect(-50000, -50000, 100000, 100000)
        self.mode = "select"  # "select", "wire", "place"
        self.place_symbol_id: Optional[str] = None
        self.place_rotation = 0
        self.wire_start: Optional[tuple[int, int]] = None
        self.wire_horizontal_first = True
        self.error_comp_ids: set[str] = set()
        self._comp_items: dict[str, ComponentItem] = {}
        self._wire_items: dict[str, WireItem] = {}
        self._preview_path = QGraphicsPathItem()
        self._preview_path.setPen(QPen(WIRE_PREVIEW, 1.8, Qt.PenStyle.DashLine))
        self._preview_path.setZValue(10)
        self._drag_starts: dict[str, tuple[int, int]] = {}
        self.rebuild()

    def set_error_components(self, comp_ids: set[str]) -> None:
        self.error_comp_ids = set(comp_ids)
        for cid, item in self._comp_items.items():
            item.highlighted = cid in self.error_comp_ids
            item.update()

    def set_mode(self, mode: str, symbol_id: Optional[str] = None) -> None:
        self.mode = mode
        self.place_symbol_id = symbol_id
        self.place_rotation = 0
        self.wire_start = None
        self._clear_preview()
        if mode == "wire":
            self.status_hint.emit("Wire mode: click pin/grid to route | Tab: flip bend | Esc: cancel")
        elif mode == "place" and symbol_id:
            self.status_hint.emit(f"Place {symbol_id}: click to drop | R: rotate | Esc: cancel")
        else:
            self.status_hint.emit("Select mode: drag parts | click pin to wire | W: wire | F7: simulate")

    def _clear_preview(self) -> None:
        self._preview_path.setPath(QPainterPath())
        if self._preview_path.scene() is self:
            self.removeItem(self._preview_path)

    def _show_preview(self, path: QPainterPath) -> None:
        self._preview_path.setPath(path)
        if self._preview_path.scene() is not self:
            self.addItem(self._preview_path)

    def rebuild(self) -> None:
        sel_comps = {it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)}
        sel_wires = {it.wire.id for it in self.selectedItems() if isinstance(it, WireItem)}
        if self._preview_path.scene() is self:
            self.removeItem(self._preview_path)
        self.blockSignals(True)
        self.clear()
        self._comp_items.clear()
        self._wire_items.clear()

        for w in self.doc.wires:
            item = WireItem(w)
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

        self.blockSignals(False)
        self.invalidate(self.sceneRect(), QGraphicsScene.SceneLayer.ForegroundLayer)
        self.selection_changed_info.emit()

    def drawBackground(self, p: QPainter, rect: QRectF) -> None:  # noqa: N802
        p.fillRect(rect, BG_CANVAS)
        left = int(rect.left()) - (int(rect.left()) % GRID)
        top = int(rect.top()) - (int(rect.top()) % GRID)

        p.setPen(QPen(GRID_MINOR, 1.0))
        major = GRID * 5
        cols = int(rect.width() / GRID) + 2
        rows = int(rect.height() / GRID) + 2
        if cols * rows < 25000:
            points = []
            x = left
            while x < rect.right():
                y = top
                while y < rect.bottom():
                    if x % major != 0 or y % major != 0:
                        points.append(QPointF(x, y))
                    y += GRID
                x += GRID
            p.drawPoints(QPolygonF(points))

        p.setPen(QPen(GRID_MAJOR, 1.0))
        lx = int(rect.left()) - (int(rect.left()) % major)
        ly = int(rect.top()) - (int(rect.top()) % major)
        x = lx
        while x < rect.right():
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            x += major
        y = ly
        while y < rect.bottom():
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += major

    def drawForeground(self, p: QPainter, _rect: QRectF) -> None:  # noqa: N802
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(JUNCTION_COLOR))
        for pt in find_junction_points(self.doc):
            p.drawEllipse(QPointF(pt[0], pt[1]), 3.5, 3.5)

    def _hit_pin(self, scene_pos: QPointF, tol: float = 8.0) -> Optional[tuple[int, int]]:
        best = None
        best_d = tol
        for c in self.doc.components:
            for pin in self.doc.effective_pins(c):
                wx, wy = c.pin_world_pos(pin)
                d = ((scene_pos.x() - wx) ** 2 + (scene_pos.y() - wy) ** 2) ** 0.5
                if d <= best_d:
                    best_d = d
                    best = (wx, wy)
        return best

    def _hit_wire_point(self, pt: tuple[int, int]) -> bool:
        return any(point_on_segment(pt, w.start, w.end) for w in self.doc.wires)

    def _commit_wire_to(self, end_pt: tuple[int, int], terminate: bool) -> None:
        if self.wire_start is None:
            return
        segs = manhattan_segments(self.wire_start, end_pt, self.wire_horizontal_first)
        if segs:
            used = {w.id for w in self.doc.wires}
            new_wires: list[WireDef] = []
            idx = 1
            for a, b in segs:
                while f"w{idx}" in used:
                    idx += 1
                wid = f"w{idx}"
                used.add(wid)
                new_wires.append(WireDef(wid, a, b))
            self.undo_stack.push(AddWiresCommand(self.doc, new_wires, self.rebuild))
        if terminate:
            self.wire_start = None
            self._clear_preview()
        else:
            self.wire_start = end_pt

    def _update_wire_preview(self, cur_pt: tuple[int, int]) -> None:
        if self.wire_start is None:
            self._clear_preview()
            return
        path = QPainterPath()
        for a, b in manhattan_segments(self.wire_start, cur_pt, self.wire_horizontal_first):
            path.moveTo(a[0], a[1])
            path.lineTo(b[0], b[1])
        self._show_preview(path)

    def _update_place_preview(self, cur_pt: tuple[int, int]) -> None:
        path = QPainterPath()
        path.addRect(QRectF(cur_pt[0] - 12, cur_pt[1] - 12, 24, 24))
        self._show_preview(path)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.scenePos()
        if event.button() == Qt.MouseButton.RightButton:
            if self.wire_start is not None or self.mode != "select":
                self.set_mode("select")
                event.accept()
                return

        if event.button() == Qt.MouseButton.LeftButton:
            pin_pt = self._hit_pin(pos)
            gpt = pin_pt if pin_pt is not None else snap_pt(pos.x(), pos.y())

            if self.mode == "place" and self.place_symbol_id:
                comp = ComponentDef(
                    id=self.doc.next_comp_id(self.place_symbol_id),
                    symbol_id=self.place_symbol_id,
                    value=_default_value(self.place_symbol_id),
                    position=gpt,
                    rotation_deg=self.place_rotation,
                )
                self.undo_stack.push(AddComponentCommand(self.doc, comp, self.rebuild))
                self.set_error_components(set())
                event.accept()
                return

            if self.mode == "wire":
                if self.wire_start is None:
                    self.wire_start = gpt
                    self._update_wire_preview(gpt)
                else:
                    hit_target = (pin_pt is not None) or self._hit_wire_point(gpt)
                    self._commit_wire_to(gpt, terminate=hit_target)
                event.accept()
                return

            # In Select mode, clicking directly on a pin starts orthogonal smart wiring!
            if pin_pt is not None and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self.mode = "wire"
                self.wire_start = pin_pt
                self._update_wire_preview(pin_pt)
                self.status_hint.emit("Wire mode: click pin/wire to terminate | Tab: flip bend | Esc: cancel")
                event.accept()
                return

            # Track drag start positions for MoveComponentsCommand
            super().mousePressEvent(event)
            self._drag_starts = {
                it.comp.id: it.comp.position
                for it in self.selectedItems()
                if isinstance(it, ComponentItem)
            }
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.scenePos()
        pin_pt = self._hit_pin(pos)
        gpt = pin_pt if pin_pt is not None else snap_pt(pos.x(), pos.y())
        if self.mode == "wire" and self.wire_start is not None:
            self._update_wire_preview(gpt)
            event.accept()
            return
        if self.mode == "place":
            self._update_place_preview(gpt)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self._drag_starts:
            moves = []
            for cid, old_pos in self._drag_starts.items():
                it = self._comp_items.get(cid)
                if it is None:
                    continue
                new_pos = snap_pt(it.pos().x(), it.pos().y())
                if new_pos != old_pos:
                    moves.append((cid, old_pos, new_pos))
            self._drag_starts.clear()
            if moves:
                self.undo_stack.push(MoveComponentsCommand(self.doc, moves, self.rebuild))

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        item = self.itemAt(event.scenePos(), self.views()[0].transform() if self.views() else QPainter().transform())
        if item is not None:
            self.double_clicked_item.emit(item)
        super().mouseDoubleClickEvent(event)

    def flip_wire_bend(self) -> None:
        self.wire_horizontal_first = not self.wire_horizontal_first

    def rotate_selection_or_preview(self, delta: int = 90) -> None:
        if self.mode == "place":
            self.place_rotation = (self.place_rotation + delta) % 360
            return
        ids = [it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)]
        if ids:
            self.undo_stack.push(RotateComponentCommand(self.doc, ids, delta, self.rebuild))

    def mirror_selection(self) -> None:
        ids = [it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)]
        if ids:
            self.undo_stack.push(MirrorComponentCommand(self.doc, ids, self.rebuild))

    def delete_selection(self) -> None:
        comp_ids = {it.comp.id for it in self.selectedItems() if isinstance(it, ComponentItem)}
        wire_ids = {it.wire.id for it in self.selectedItems() if isinstance(it, WireItem)}
        if comp_ids or wire_ids:
            self.undo_stack.push(DeleteItemsCommand(self.doc, comp_ids, wire_ids, self.rebuild))


class SchematicView(QGraphicsView):
    def __init__(self, scene: SchematicScene, parent=None) -> None:
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self._panning = False
        self._pan_start = QPointF()
        self.centerOn(80, 60)
        self.scale(1.6, 1.6)

    def wheelEvent(self, event) -> None:  # noqa: N802
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        cur = self.transform().m11()
        if 0.15 <= cur * factor <= 12.0:
            self.scale(factor, factor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = True
            self._pan_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._panning:
            delta = event.position() - self._pan_start
            self._pan_start = event.position()
            self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - delta.x()))
            self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton and self._panning:
            self._panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        sc: SchematicScene = self.scene()  # type: ignore[assignment]
        key = event.key()
        if key == Qt.Key.Key_Escape:
            sc.set_mode("select")
        elif key == Qt.Key.Key_Tab and sc.mode == "wire":
            sc.flip_wire_bend()
        elif key == Qt.Key.Key_R:
            sc.rotate_selection_or_preview(90)
        elif key == Qt.Key.Key_M:
            sc.mirror_selection()
        elif key == Qt.Key.Key_W:
            sc.set_mode("wire")
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            sc.delete_selection()
        elif key == Qt.Key.Key_F:
            self.fit_all()
        else:
            super().keyPressEvent(event)

    def fit_all(self) -> None:
        br = self.scene().itemsBoundingRect()
        if br.isNull():
            self.centerOn(0, 0)
            return
        self.fitInView(br.adjusted(-50, -50, 50, 50), Qt.AspectRatioMode.KeepAspectRatio)


# ---------------------------------------------------------------------------
# Main ADS-style Schematic Editor Window
# ---------------------------------------------------------------------------

def _hint_for_error(text: str) -> str:
    low = text.lower()
    if "timestep too small" in low:
        return "Try Retry: Gear, relax reltol, or add snubber/series resistance."
    if "singular matrix" in low:
        return "Check for floating nodes, missing GND (0), or shorted voltage sources."
    if "no convergence" in low or "gmin stepping" in low or "source stepping" in low:
        return "Try Retry: Gmin Step or verify initial conditions."
    if "unable to find definition of model" in low or "unknown model" in low:
        return "Verify the component's .model card matches its model name."
    if "floating pin" in low or "floating_pin" in low:
        return "Connect the highlighted pin to a wire or net."
    if "missing_ground" in low or "missing a ground" in low:
        return "Place a GND symbol on the reference node."
    if "short_circuit" in low:
        return "Remove the shorted voltage source or conflicting driver."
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
    """Parse structured CLI diagnostics and fallback raw ngspice errors."""
    issues: list[ConsoleIssue] = []
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    diag_re = re.compile(
        r"^\[(ERROR|WARN|INFO)\]\s+\[([A-Z0-9_]+)\](?:\s+(.*))?$"
    )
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
            comp_m = re.search(r"\bcomp=([A-Za-z0-9_]+)", rest)
            pin_m = re.search(r"\bpin=([A-Za-z0-9_]+)", rest)
            net_m = re.search(r"\bnet=([A-Za-z0-9_.\[\]]+)", rest)
            msg_m = re.search(r"\bmsg=(.*)$", rest)
            cids = [comp_m.group(1)] if comp_m else []
            msg = msg_m.group(1).strip() if msg_m else rest.strip()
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
                    hint=_hint_for_error(code + " " + msg),
                ))
            continue

        low = line.lower()
        if line.startswith("[convergence]"):
            issues.append(ConsoleIssue("INFO", "CONVERGENCE", line))
        elif line.startswith("Error:") or any(
            k in low for k in ("timestep too small", "singular matrix", "no convergence",
                               "unable to find definition of model")
        ):
            cids: list[str] = []
            for tok in re.findall(
                r'(?:trouble with (?:node )?|check node |definition of model )"?([A-Za-z0-9_.\[\]-]+)"?',
                line,
                flags=re.IGNORECASE,
            ):
                clean = re.sub(r"-instance$", "", tok, flags=re.IGNORECASE).lower()
                if clean in comp_by_lower and comp_by_lower[clean] not in cids:
                    cids.append(comp_by_lower[clean])
                for cid in model_to_comps.get(clean, []):
                    if cid not in cids:
                        cids.append(cid)
            key = ("SIM_ERROR", line, tuple(cids))
            if key not in seen:
                seen.add(key)
                issues.append(ConsoleIssue(
                    severity="ERROR",
                    code="SIM_ERROR",
                    message=line,
                    comp_ids=cids,
                    hint=_hint_for_error(line),
                ))
    return issues


class SchematicEditorWindow(QMainWindow):
    def __init__(self, initial_file: Optional[str | Path] = None) -> None:
        super().__init__()
        self.setWindowTitle("MixSim Schematic Editor")
        self.resize(1340, 820)
        self.setStyleSheet(DARK_STYLESHEET)

        self.doc = make_rc_example()
        self.current_path: Optional[Path] = None
        self.undo_stack = QUndoStack(self)
        self._proc: Optional[QProcess] = None
        self._sim_tmpdir: Optional[tempfile.TemporaryDirectory[str]] = None
        self._sim_out_bin: Optional[Path] = None
        self._waveform_win = None
        self._inspected_comp_id: Optional[str] = None
        self._inspected_wire_id: Optional[str] = None

        self.scene = SchematicScene(self.doc, self.undo_stack)
        self.view = SchematicView(self.scene)
        self.setCentralWidget(self.view)

        self._build_actions_and_menus()
        self._build_docks()

        self.scene.selectionChanged.connect(self._refresh_inspector)
        self.scene.selection_changed_info.connect(self._refresh_inspector)
        self.scene.status_hint.connect(lambda s: self.statusBar().showMessage(s))
        self.scene.double_clicked_item.connect(self._on_double_click)
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready — press F7 to compile & simulate")

        if initial_file:
            self.load_file(initial_file)
        else:
            self._refresh_inspector()
            self.view.fit_all()

    def _build_actions_and_menus(self) -> None:
        new_act = QAction("New", self)
        new_act.setShortcut("Ctrl+N")
        new_act.triggered.connect(self._new_doc)

        open_act = QAction("Open (.json)...", self)
        open_act.setShortcut("Ctrl+O")
        open_act.triggered.connect(self._open_dialog)

        save_act = QAction("Save", self)
        save_act.setShortcut("Ctrl+S")
        save_act.triggered.connect(self._save)

        save_as_act = QAction("Save As...", self)
        save_as_act.setShortcut("Ctrl+Shift+S")
        save_as_act.triggered.connect(self._save_as)

        ex_act = QAction("Load RC Example", self)
        ex_act.triggered.connect(self._load_rc_example)

        mix_act = QAction("Load Mixed-Signal Example", self)
        mix_act.triggered.connect(self._load_mixed_example)

        undo_act = self.undo_stack.createUndoAction(self, "Undo")
        undo_act.setShortcut("Ctrl+Z")
        redo_act = self.undo_stack.createRedoAction(self, "Redo")
        redo_act.setShortcut("Ctrl+Y")

        select_act = QAction("Select", self)
        select_act.setShortcut("Esc")
        select_act.triggered.connect(lambda: self.scene.set_mode("select"))

        wire_act = QAction("Wire (W)", self)
        wire_act.triggered.connect(lambda: self.scene.set_mode("wire"))

        rot_act = QAction("Rotate (R)", self)
        rot_act.triggered.connect(lambda: self.scene.rotate_selection_or_preview(90))

        mir_act = QAction("Mirror (M)", self)
        mir_act.triggered.connect(self.scene.mirror_selection)

        del_act = QAction("Delete", self)
        del_act.triggered.connect(self.scene.delete_selection)

        fit_act = QAction("Fit (F)", self)
        fit_act.triggered.connect(self.view.fit_all)

        self.sim_act = QAction("Simulate (F7)", self)
        self.sim_act.setShortcut("F7")
        self.sim_act.triggered.connect(self.run_simulation)

        fm = self.menuBar().addMenu("&File")
        fm.addActions([new_act, open_act, save_act, save_as_act, ex_act, mix_act])
        em = self.menuBar().addMenu("&Edit")
        em.addActions([undo_act, redo_act, rot_act, mir_act, del_act])
        sm = self.menuBar().addMenu("&Simulate")
        sm.addAction(self.sim_act)

        tb = QToolBar("Main")
        tb.addActions([new_act, open_act, save_act])
        tb.addSeparator()
        tb.addActions([undo_act, redo_act])
        tb.addSeparator()
        tb.addActions([select_act, wire_act, rot_act, mir_act, del_act, fit_act])
        tb.addSeparator()
        tb.addAction(self.sim_act)
        self.addToolBar(tb)

    def _build_docks(self) -> None:
        # Left dock: Symbol Library
        self.sym_list = QListWidget()
        for sym in self.doc.symbols:
            it = QListWidgetItem(f"{sym.id} — {sym.name}")
            it.setData(Qt.ItemDataRole.UserRole, sym.id)
            self.sym_list.addItem(it)
        self.sym_list.itemClicked.connect(
            lambda item: self.scene.set_mode("place", item.data(Qt.ItemDataRole.UserRole))
        )
        sym_dock = QDockWidget("Symbol Library", self)
        sym_dock.setWidget(self.sym_list)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, sym_dock)

        # Right dock: Property Inspector (Component / Wire / Simulation Setup)
        insp = QWidget()
        iv = QVBoxLayout(insp)
        self.insp_header = QLabel("Simulation Setup")
        self.insp_header.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        iv.addWidget(self.insp_header)

        # Component form
        self.comp_box = QWidget()
        cf = QFormLayout(self.comp_box)
        self.c_id_edit = QLineEdit()
        self.c_val_edit = QLineEdit()
        self.c_model_edit = QLineEdit()
        self.c_card_edit = QLineEdit()
        vrow = QHBoxLayout()
        self.c_verilog_edit = QLineEdit()
        browse_btn = QPushButton("...")
        browse_btn.setFixedWidth(28)
        browse_btn.clicked.connect(self._browse_verilog)
        vrow.addWidget(self.c_verilog_edit)
        vrow.addWidget(browse_btn)
        self.c_rot_combo = QComboBox()
        self.c_rot_combo.addItems(["0", "90", "180", "270"])
        self.c_mirror_chk = QCheckBox("Mirrored")
        self.c_params_tbl = QTableWidget(0, 2)
        self.c_params_tbl.setHorizontalHeaderLabels(["Param", "Value"])
        self.c_params_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        pbtns = QHBoxLayout()
        add_p = QPushButton("+ Param")
        add_p.clicked.connect(lambda: self.c_params_tbl.insertRow(self.c_params_tbl.rowCount()))
        del_p = QPushButton("- Param")
        del_p.clicked.connect(
            lambda: self.c_params_tbl.removeRow(self.c_params_tbl.currentRow())
            if self.c_params_tbl.currentRow() >= 0 else None
        )
        pbtns.addWidget(add_p)
        pbtns.addWidget(del_p)
        apply_c = QPushButton("Apply Component")
        apply_c.clicked.connect(self._apply_component)
        cf.addRow("ID", self.c_id_edit)
        cf.addRow("Value", self.c_val_edit)
        cf.addRow("Model", self.c_model_edit)
        cf.addRow(".model Card", self.c_card_edit)
        cf.addRow("Verilog Path", vrow)
        cf.addRow("Rotation", self.c_rot_combo)
        cf.addRow("", self.c_mirror_chk)
        cf.addRow(self.c_params_tbl)
        cf.addRow(pbtns)
        cf.addRow(apply_c)
        iv.addWidget(self.comp_box)

        # Wire form
        self.wire_box = QWidget()
        wf = QFormLayout(self.wire_box)
        self.w_id_lbl = QLabel("")
        self.w_label_edit = QLineEdit()
        self.w_label_edit.setPlaceholderText("e.g. vout, clk, GND")
        apply_w = QPushButton("Apply Wire Label")
        apply_w.clicked.connect(self._apply_wire)
        wf.addRow("Wire ID", self.w_id_lbl)
        wf.addRow("Net Label", self.w_label_edit)
        wf.addRow(apply_w)
        iv.addWidget(self.wire_box)

        # Simulation setup form (shown when nothing selected)
        self.sim_box = QWidget()
        sf = QFormLayout(self.sim_box)
        self.s_title_edit = QLineEdit()
        self.s_analysis_combo = QComboBox()
        self.s_analysis_combo.addItems(["tran", "ac", "dc", "op"])
        self.s_analysis_combo.currentTextChanged.connect(self._update_analysis_fields)
        self.s_tstep_edit = QLineEdit()
        self.s_tstop_edit = QLineEdit()
        self.s_tmax_edit = QLineEdit()
        self.s_ac_sweep = QComboBox()
        self.s_ac_sweep.addItems(["dec", "oct", "lin"])
        self.s_ac_pts = QLineEdit()
        self.s_ac_fstart = QLineEdit()
        self.s_ac_fstop = QLineEdit()
        self.s_dc_src = QLineEdit()
        self.s_dc_start = QLineEdit()
        self.s_dc_stop = QLineEdit()
        self.s_dc_step = QLineEdit()
        self.s_vars_tbl = QTableWidget(0, 2)
        self.s_vars_tbl.setHorizontalHeaderLabels(["VAR Name", "Value / Expr"])
        self.s_vars_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.s_vars_tbl.setMaximumHeight(96)
        vbtns = QHBoxLayout()
        add_v = QPushButton("+ VAR")
        add_v.clicked.connect(lambda: self.s_vars_tbl.insertRow(self.s_vars_tbl.rowCount()))
        del_v = QPushButton("- VAR")
        del_v.clicked.connect(
            lambda: self.s_vars_tbl.removeRow(self.s_vars_tbl.currentRow())
            if self.s_vars_tbl.currentRow() >= 0 else None
        )
        vbtns.addWidget(add_v)
        vbtns.addWidget(del_v)
        self.s_brg_vil = QLineEdit()
        self.s_brg_vih = QLineEdit()
        self.s_brg_vol = QLineEdit()
        self.s_brg_voh = QLineEdit()
        self.s_brg_rout = QLineEdit()
        apply_s = QPushButton("Apply Simulation Setup")
        apply_s.clicked.connect(self._apply_sim_setup)
        sf.addRow("Title", self.s_title_edit)
        sf.addRow("Analysis", self.s_analysis_combo)
        self.s_tran_lbl1, self.s_tran_lbl2, self.s_tran_lbl3 = QLabel("tstep"), QLabel("tstop"), QLabel("tmax")
        sf.addRow(self.s_tran_lbl1, self.s_tstep_edit)
        sf.addRow(self.s_tran_lbl2, self.s_tstop_edit)
        sf.addRow(self.s_tran_lbl3, self.s_tmax_edit)
        self.s_ac_lbls = (QLabel("sweep"), QLabel("points"), QLabel("fstart"), QLabel("fstop"))
        sf.addRow(self.s_ac_lbls[0], self.s_ac_sweep)
        sf.addRow(self.s_ac_lbls[1], self.s_ac_pts)
        sf.addRow(self.s_ac_lbls[2], self.s_ac_fstart)
        sf.addRow(self.s_ac_lbls[3], self.s_ac_fstop)
        self.s_dc_lbls = (QLabel("source"), QLabel("start"), QLabel("stop"), QLabel("step"))
        sf.addRow(self.s_dc_lbls[0], self.s_dc_src)
        sf.addRow(self.s_dc_lbls[1], self.s_dc_start)
        sf.addRow(self.s_dc_lbls[2], self.s_dc_stop)
        sf.addRow(self.s_dc_lbls[3], self.s_dc_step)
        sf.addRow(self.s_vars_tbl)
        sf.addRow(vbtns)
        sf.addRow("Bridge VIL / VIH", self._pair_row(self.s_brg_vil, self.s_brg_vih))
        sf.addRow("Bridge VOL / VOH", self._pair_row(self.s_brg_vol, self.s_brg_voh))
        sf.addRow("Bridge R_out (Ω)", self.s_brg_rout)
        sf.addRow(apply_s)
        iv.addWidget(self.sim_box)
        iv.addStretch(1)

        insp_dock = QDockWidget("Property Inspector", self)
        insp_dock.setWidget(insp)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, insp_dock)

        # Bottom dock: Smart Error Console (clickable issues + raw log + quick retry)
        con_wrap = QWidget()
        con_layout = QVBoxLayout(con_wrap)
        con_layout.setContentsMargins(4, 4, 4, 4)
        con_layout.setSpacing(4)

        action_row = QHBoxLayout()
        self.retry_gear_btn = QPushButton("Retry: Gear")
        self.retry_gear_btn.setToolTip("Re-run simulation with Gear(2) integration preset")
        self.retry_gear_btn.clicked.connect(lambda: self.run_simulation(preset="gear"))
        self.retry_gmin_btn = QPushButton("Retry: Gmin Step")
        self.retry_gmin_btn.setToolTip("Re-run simulation with Gmin/source stepping preset")
        self.retry_gmin_btn.clicked.connect(lambda: self.run_simulation(preset="gmin-step"))
        self.retry_relaxed_btn = QPushButton("Retry: Relaxed")
        self.retry_relaxed_btn.setToolTip("Re-run simulation with last-resort relaxed tolerances")
        self.retry_relaxed_btn.clicked.connect(lambda: self.run_simulation(preset="gear-relaxed"))
        clear_err_btn = QPushButton("Clear Highlights")
        clear_err_btn.clicked.connect(self._clear_error_highlights)
        action_row.addWidget(self.retry_gear_btn)
        action_row.addWidget(self.retry_gmin_btn)
        action_row.addWidget(self.retry_relaxed_btn)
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

        con_dock = QDockWidget("Smart Error Console", self)
        con_dock.setWidget(con_wrap)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, con_dock)

    def _pair_row(self, a: QWidget, b: QWidget) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(a)
        lay.addWidget(b)
        return w

    def _update_analysis_fields(self, kind: str) -> None:
        is_tran, is_ac, is_dc = kind == "tran", kind == "ac", kind == "dc"
        for w in (self.s_tran_lbl1, self.s_tstep_edit, self.s_tran_lbl2, self.s_tstop_edit,
                  self.s_tran_lbl3, self.s_tmax_edit):
            w.setVisible(is_tran)
        for w in (*self.s_ac_lbls, self.s_ac_sweep, self.s_ac_pts, self.s_ac_fstart, self.s_ac_fstop):
            w.setVisible(is_ac)
        for w in (*self.s_dc_lbls, self.s_dc_src, self.s_dc_start, self.s_dc_stop, self.s_dc_step):
            w.setVisible(is_dc)

    def _on_double_click(self, item) -> None:
        self._refresh_inspector()
        if isinstance(item, ComponentItem):
            self.c_val_edit.setFocus()
            self.c_val_edit.selectAll()
        elif isinstance(item, WireItem):
            self.w_label_edit.setFocus()
            self.w_label_edit.selectAll()

    def _refresh_inspector(self) -> None:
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
            self.insp_header.setText(f"Component: {c.id} ({c.symbol_id})")
            self.c_id_edit.setText(c.id)
            self.c_val_edit.setText(c.value)
            self.c_model_edit.setText(c.model_name)
            self.c_card_edit.setText(c.model_card)
            self.c_verilog_edit.setText(c.verilog_path)
            self.c_rot_combo.setCurrentText(str(c.rotation_deg % 360))
            self.c_mirror_chk.setChecked(c.mirrored)
            self.c_params_tbl.setRowCount(0)
            for k, v in sorted(c.params.items()):
                r = self.c_params_tbl.rowCount()
                self.c_params_tbl.insertRow(r)
                self.c_params_tbl.setItem(r, 0, QTableWidgetItem(k))
                self.c_params_tbl.setItem(r, 1, QTableWidgetItem(v))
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
            self.s_analysis_combo.setCurrentText(kind)
            tran = analysis if analysis and analysis.type == "tran" else None
            ac = analysis if analysis and analysis.type == "ac" else None
            dc = analysis if analysis and analysis.type == "dc" else None
            self.s_tstep_edit.setText(f"{tran.tstep:g}" if tran else "5e-6")
            self.s_tstop_edit.setText(f"{tran.tstop:g}" if tran else "5e-3")
            self.s_tmax_edit.setText(f"{tran.tmax:g}" if tran else "0")
            self.s_ac_sweep.setCurrentText(ac.sweep_type if ac and ac.sweep_type else "dec")
            self.s_ac_pts.setText(str(ac.points) if ac and ac.points else "50")
            self.s_ac_fstart.setText(f"{ac.fstart:g}" if ac and ac.fstart else "10")
            self.s_ac_fstop.setText(f"{ac.fstop:g}" if ac and ac.fstop else "1e6")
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

    def _browse_verilog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Verilog Module", "", "Verilog (*.v *.sv);;All Files (*)"
        )
        if path:
            self.c_verilog_edit.setText(path)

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
        params: dict[str, str] = {}
        for r in range(self.c_params_tbl.rowCount()):
            ki = self.c_params_tbl.item(r, 0)
            vi = self.c_params_tbl.item(r, 1)
            k = ki.text().strip() if ki else ""
            if k:
                params[k] = vi.text().strip() if vi else ""
        updated = ComponentDef(
            id=new_id,
            symbol_id=old.symbol_id,
            value=self.c_val_edit.text().strip(),
            position=old.position,
            rotation_deg=int(self.c_rot_combo.currentText()),
            mirrored=self.c_mirror_chk.isChecked(),
            model_name=self.c_model_edit.text().strip(),
            model_card=self.c_card_edit.text().strip(),
            verilog_path=self.c_verilog_edit.text().strip(),
            params=params,
            pins=copy.deepcopy(old.pins),
        )
        self.undo_stack.push(EditComponentCommand(self.doc, old.id, updated, self.scene.rebuild))

    def _apply_wire(self) -> None:
        if not self._inspected_wire_id:
            return
        self.undo_stack.push(
            EditWireLabelCommand(
                self.doc, self._inspected_wire_id, self.w_label_edit.text().strip(), self.scene.rebuild
            )
        )

    def _apply_sim_setup(self) -> None:
        kind = self.s_analysis_combo.currentText()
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
                    sweep_type=self.s_ac_sweep.currentText(),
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
            ni = self.s_vars_tbl.item(r, 0)
            vi = self.s_vars_tbl.item(r, 1)
            name = ni.text().strip() if ni else ""
            raw_val = vi.text().strip() if vi else ""
            if not name:
                continue
            try:
                num = float(raw_val)
                new_vars.append(DirectiveDef(type="var", var_name=name, var_value=num, var_expr=""))
            except ValueError:
                new_vars.append(DirectiveDef(type="var", var_name=name, var_value=0.0, var_expr=raw_val))

        preserved = [copy.deepcopy(d) for d in self.doc.directives if d.type not in ("tran", "ac", "dc", "op", "var")]
        new_dirs = [*new_vars, ad, *preserved]
        self.undo_stack.push(
            EditDocSettingsCommand(
                self.doc, self.s_title_edit.text().strip(), new_dirs, self.scene.rebuild, new_bridge=new_bridge
            )
        )

    # ---- File I/O ----

    def _replace_doc(self, new_doc: SchematicDoc, path: Optional[Path]) -> None:
        self.doc = new_doc
        self.current_path = path
        self.undo_stack.clear()
        self.scene.doc = new_doc
        self.scene.set_error_components(set())
        self.scene.rebuild()
        self.view.fit_all()
        self.setWindowTitle(f"MixSim Schematic Editor — {path.name if path else new_doc.title}")

    def _new_doc(self) -> None:
        self._replace_doc(SchematicDoc(title="Untitled Schematic"), None)

    def _load_rc_example(self) -> None:
        self._replace_doc(make_rc_example(), None)

    def _load_mixed_example(self) -> None:
        self._replace_doc(make_mixed_signal_example(), None)

    def _open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Schematic", "", "MixSim Schematic (*.json);;All Files (*)"
        )
        if path:
            self.load_file(path)

    def load_file(self, path: str | Path) -> None:
        p = Path(path)
        try:
            doc = SchematicDoc.from_json_string(p.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "Open Error", str(exc))
            return
        self._replace_doc(doc, p)

    def _save(self) -> None:
        if self.current_path is None:
            self._save_as()
            return
        self.current_path.write_text(self.doc.to_json_string(), encoding="utf-8")
        self.statusBar().showMessage(f"Saved {self.current_path.name}")

    def _save_as(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Schematic", f"{self.doc.title}.json", "MixSim Schematic (*.json)"
        )
        if path:
            self.current_path = Path(path)
            self._save()
            self.setWindowTitle(f"MixSim Schematic Editor — {self.current_path.name}")

    # ---- Step 4.5 / 5.2: Async Compile + Simulate (F7) + Smart Error Console ----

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
            prefix = f"[{issue.severity}] [{issue.code}]"
            if where:
                prefix += " " + " ".join(where)
            text = f"{prefix} — {issue.message}"
            if issue.hint:
                text += f"\n    Hint: {issue.hint}"
            item = QListWidgetItem(text)
            item.setForeground(sev_colors.get(issue.severity, SYM_COLOR))
            item.setData(Qt.ItemDataRole.UserRole, issue.comp_ids)
            self.error_list.addItem(item)
        self.console_tabs.setTabText(0, f"Issues ({len(issues)})")
        if err_count:
            self.console_tabs.setCurrentIndex(0)
            self.console_status_lbl.setText(f"{err_count} error(s) — click an issue to highlight component")

    def _on_issue_clicked(self, item: QListWidgetItem) -> None:
        comp_ids = item.data(Qt.ItemDataRole.UserRole) or []
        if not comp_ids:
            return
        id_set = set(comp_ids)
        self.scene.set_error_components(id_set)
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

    def run_simulation(self, preset: Optional[str] = None) -> None:
        if self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning:
            self.statusBar().showMessage("Simulation already running…")
            return
        if not CLI_EXE.exists():
            self.console.setPlainText(f"mixsim-cli not found at {CLI_EXE}. Build with cmake first.")
            return

        self.scene.set_error_components(set())
        self.error_list.clear()
        self.console_tabs.setTabText(0, "Issues (0)")
        self.console.clear()
        label = f" (preset={preset})" if preset else ""
        self.console.appendPlainText(f"Compiling & simulating '{self.doc.title}'{label}...")
        self.console_status_lbl.setText(f"Running{label}...")
        self.sim_act.setEnabled(False)
        self.retry_gear_btn.setEnabled(False)
        self.retry_gmin_btn.setEnabled(False)
        self.retry_relaxed_btn.setEnabled(False)

        self._sim_tmpdir = tempfile.TemporaryDirectory(prefix="mixsim_sim_")
        work_dir = Path(self._sim_tmpdir.name)
        sch_path = work_dir / "schematic.json"
        if self.current_path is not None:
            sch_path = self.current_path
            self.current_path.write_text(self.doc.to_json_string(), encoding="utf-8")
        else:
            sch_path.write_text(self.doc.to_json_string(), encoding="utf-8")
        self._sim_out_bin = work_dir / "result.bin"

        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        if sys.platform == "win32":
            cur_path = env.value("PATH", "")
            for extra in (
                str(ROOT / "bin"),
                str(ROOT / "verilator" / "bin"),
                "C:/tools/msys64/mingw64/bin",
                "D:/Program-Files/verilator/oss-cad-suite/bin",
            ):
                if Path(extra).is_dir() and extra not in cur_path:
                    cur_path = f"{extra};{cur_path}"
            env.insert("PATH", cur_path)
            for scripts in (
                ROOT / "share" / "ngspice" / "scripts",
                Path("C:/tools/msys64/mingw64/share/ngspice/scripts"),
            ):
                if scripts.is_dir() and not env.contains("SPICE_SCRIPTS"):
                    env.insert("SPICE_SCRIPTS", str(scripts))
                    break
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(self._on_sim_output)
        proc.finished.connect(self._on_sim_finished)
        self._proc = proc
        args = [
            "--schematic", str(sch_path),
            "--work-dir", str(work_dir),
            "--out", str(self._sim_out_bin),
        ]
        if preset:
            args.extend(["--preset", preset])
        proc.start(str(CLI_EXE), args)

    def _on_sim_output(self) -> None:
        if self._proc is None:
            return
        text = bytes(self._proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if text:
            self.console.appendPlainText(text.rstrip())

    def _on_sim_finished(self, exit_code: int, _status) -> None:
        self.sim_act.setEnabled(True)
        self.retry_gear_btn.setEnabled(True)
        self.retry_gmin_btn.setEnabled(True)
        self.retry_relaxed_btn.setEnabled(True)
        out_text = self.console.toPlainText()
        issues = parse_console_diagnostics(out_text, self.doc)
        self._populate_issues(issues)
        if exit_code != 0:
            bad: set[str] = set()
            for issue in issues:
                if issue.severity == "ERROR":
                    bad.update(issue.comp_ids)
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
        if self._sim_out_bin and self._sim_out_bin.exists():
            from waveform_viewer import WaveformAnalyzerWindow

            if self._waveform_win is None:
                self._waveform_win = WaveformAnalyzerWindow()
            self._waveform_win.load_file(self._sim_out_bin)
            self._waveform_win.show()
            self._waveform_win.raise_()


def main() -> int:
    app = QApplication(sys.argv)
    init_file = sys.argv[1] if len(sys.argv) > 1 else None
    win = SchematicEditorWindow(init_file)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

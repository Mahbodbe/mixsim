"""MixSim Phase 3: High-Speed Waveform Analyzer (Data Display)."""

from __future__ import annotations

import ast
import math
import operator
import os
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

# Use hardware-accelerated QOpenGLWidget when running on a GL-capable platform;
# fall back cleanly to QWidget under headless/offscreen test runs.
_USE_OPENGL = os.environ.get("QT_QPA_PLATFORM", "").lower() not in ("offscreen", "minimal")
_USE_OPENGL = _USE_OPENGL and os.environ.get("MIXSIM_DISABLE_OPENGL", "") != "1"
_PlotBase: type[QWidget] = QOpenGLWidget if _USE_OPENGL else QWidget


# Dark-mode palette
BG_DARK = QColor("#12151a")
BG_PANEL = QColor("#1a1f27")
BG_PLOT = QColor("#0e1116")
GRID_COLOR = QColor("#252c38")
AXIS_COLOR = QColor("#6e7b8f")
TEXT_COLOR = QColor("#d9e1ec")
ACCENT_COLORS = [
    QColor("#4cc9f0"),
    QColor("#f77f00"),
    QColor("#80ed99"),
    QColor("#f72585"),
    QColor("#ffd166"),
    QColor("#b892ff"),
    QColor("#06d6a0"),
    QColor("#ef476f"),
]
LOGIC_COLORS = {
    0: QColor("#4ea8de"),  # Low
    1: QColor("#70e000"),  # High
    2: QColor("#ff595e"),  # X
    3: QColor("#ffca3a"),  # Z
}
CURSOR_A_COLOR = QColor("#ffd166")
CURSOR_B_COLOR = QColor("#ff6b6b")

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #12151a;
    color: #d9e1ec;
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 12px;
}
QDockWidget::title {
    background: #1d232d;
    padding: 5px 8px;
    font-weight: bold;
    border-bottom: 1px solid #2b3444;
}
QTreeWidget, QTableWidget, QLineEdit, QComboBox {
    background-color: #171c23;
    border: 1px solid #2b3444;
    border-radius: 3px;
    padding: 3px;
    color: #d9e1ec;
}
QHeaderView::section {
    background-color: #1d232d;
    color: #9fb0c7;
    padding: 4px;
    border: 1px solid #2b3444;
}
QPushButton {
    background-color: #243042;
    border: 1px solid #354761;
    border-radius: 3px;
    padding: 4px 10px;
    color: #e6edf7;
}
QPushButton:hover { background-color: #2f4059; }
QPushButton:pressed { background-color: #1b2533; }
QTabBar::tab {
    background: #1a1f27;
    padding: 6px 14px;
    border: 1px solid #2b3444;
}
QTabBar::tab:selected {
    background: #243042;
    color: #4cc9f0;
    border-bottom: 2px solid #4cc9f0;
}
"""


@dataclass
class AnalogTraceData:
    name: str
    is_scale: bool
    is_complex: bool
    real: np.ndarray
    imag: Optional[np.ndarray] = None
    color: QColor = field(default_factory=lambda: QColor("#4cc9f0"))
    visible: bool = True


@dataclass
class DigitalTrackData:
    name: str
    times: np.ndarray
    states: np.ndarray  # uint8: 0=L, 1=H, 2=X, 3=Z
    visible: bool = True


@dataclass
class WaveformData:
    plot_name: str = ""
    analog: list[AnalogTraceData] = field(default_factory=list)
    digital: list[DigitalTrackData] = field(default_factory=list)

    @property
    def scale(self) -> Optional[AnalogTraceData]:
        for t in self.analog:
            if t.is_scale:
                return t
        return self.analog[0] if self.analog else None

    def find_analog(self, name: str) -> Optional[AnalogTraceData]:
        low = name.lower()
        for t in self.analog:
            if t.name.lower() == low:
                return t
        m = re.fullmatch(r"v\((.+)\)", low)
        if m:
            bare = m.group(1).strip()
            for t in self.analog:
                if t.name.lower() == bare:
                    return t
        return None


def load_mxsw(path: str | Path) -> WaveformData:
    """Load binary MXSW WaveformStore file into contiguous numpy arrays."""
    data = Path(path).read_bytes()
    off = 0

    def read_fmt(fmt: str):
        nonlocal off
        sz = struct.calcsize(fmt)
        if off + sz > len(data):
            raise ValueError(f"Truncated MXSW file: {path}")
        vals = struct.unpack_from(fmt, data, off)
        off += sz
        return vals

    def read_str() -> str:
        nonlocal off
        (length,) = read_fmt("<I")
        if off + length > len(data):
            raise ValueError(f"Truncated MXSW string: {path}")
        s = data[off : off + length].decode("utf-8", errors="replace")
        off += length
        return s

    magic = data[off : off + 4]
    off += 4
    if magic != b"MXSW":
        raise ValueError(f"Invalid MXSW magic in {path}")
    (version,) = read_fmt("<I")
    if version != 1:
        raise ValueError(f"Unsupported MXSW version {version}")

    wf = WaveformData(plot_name=read_str())
    n_analog, n_digital = read_fmt("<II")

    color_idx = 0
    for _ in range(n_analog):
        name = read_str()
        (flags,) = read_fmt("<B")
        (count,) = read_fmt("<Q")
        is_scale = bool(flags & 1)
        is_complex = bool(flags & 2)
        nbytes = count * 8
        if off + nbytes > len(data):
            raise ValueError(f"Truncated analog real data for {name}")
        real = np.frombuffer(data, dtype="<f8", count=count, offset=off).copy()
        off += nbytes
        imag = None
        if is_complex:
            if off + nbytes > len(data):
                raise ValueError(f"Truncated analog imag data for {name}")
            imag = np.frombuffer(data, dtype="<f8", count=count, offset=off).copy()
            off += nbytes
        color = ACCENT_COLORS[color_idx % len(ACCENT_COLORS)]
        if not is_scale:
            color_idx += 1
        wf.analog.append(
            AnalogTraceData(
                name=name,
                is_scale=is_scale,
                is_complex=is_complex,
                real=real,
                imag=imag,
                color=color,
                visible=not is_scale,
            )
        )

    event_dtype = np.dtype([("time", "<f8"), ("state", "u1"), ("_pad", "7u1")])
    for _ in range(n_digital):
        name = read_str()
        (count,) = read_fmt("<Q")
        nbytes = count * event_dtype.itemsize
        if off + nbytes > len(data):
            raise ValueError(f"Truncated digital event data for {name}")
        ev = np.frombuffer(data, dtype=event_dtype, count=count, offset=off)
        off += nbytes
        wf.digital.append(
            DigitalTrackData(
                name=name,
                times=ev["time"].copy(),
                states=ev["state"].copy(),
                visible=True,
            )
        )

    return wf


def format_bus_value(val: int, width: int, radix: str = "hex") -> str:
    """Format an integer bus value in hex, decimal, or binary."""
    if radix == "dec":
        return str(val)
    if radix == "bin":
        return f"0b{val:0{width}b}"
    hex_digits = max(1, (width + 3) // 4)
    return f"0x{val:0{hex_digits}X}"


def group_digital_buses(tracks: list[DigitalTrackData]) -> list[tuple[str, list[tuple[int, DigitalTrackData]]]]:
    """Group multi-bit digital tracks matching <name>[<bit>] or <name>_<bit> into buses.

    Returns (bus_name, [(bit_index, track), ...]) sorted MSB-first, only for buses
    with >= 2 member bits.
    """
    bus_re = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*?)(?:\[(\d+)\]|_(\d+))$")
    groups: dict[str, list[tuple[int, DigitalTrackData]]] = {}
    for tr in tracks:
        if not tr.visible:
            continue
        m = bus_re.match(tr.name)
        if not m:
            continue
        bname = m.group(1)
        bit = int(m.group(2) if m.group(2) is not None else m.group(3))
        groups.setdefault(bname, []).append((bit, tr))
    buses: list[tuple[str, list[tuple[int, DigitalTrackData]]]] = []
    for bname, members in sorted(groups.items()):
        if len(members) >= 2:
            members.sort(key=lambda pair: pair[0], reverse=True)
            buses.append((bname, members))
    return buses


def digital_state_at(tr: DigitalTrackData, t: float) -> int:
    """Return logic state (0=L, 1=H, 2=X, 3=Z) of a digital track at time t."""
    if len(tr.times) == 0 or t < float(tr.times[0]):
        return 2
    idx = int(np.searchsorted(tr.times, t, side="right")) - 1
    return int(tr.states[max(0, idx)])


def bus_value_at(members: list[tuple[int, DigitalTrackData]], t: float, radix: str = "hex") -> str:
    """Decode grouped bus value at time t (returns 'X'/'Z' if any bit is unknown/hi-Z)."""
    val = 0
    has_x = False
    has_z = False
    for bit, tr in members:
        st = digital_state_at(tr, t)
        if st == 2:
            has_x = True
        elif st == 3:
            has_z = True
        elif st == 1:
            val |= 1 << bit
    if has_x:
        return "X"
    if has_z:
        return "Z"
    max_bit = max(b for b, _ in members)
    return format_bus_value(val, max_bit + 1, radix)


def _bus_segments(
    members: list[tuple[int, DigitalTrackData]],
    x_min: float,
    x_max: float,
    radix: str,
) -> list[tuple[float, float, str]]:
    """Compute (t0, t1, formatted_label) intervals for a bus over [x_min, x_max]."""
    if not members or x_max <= x_min:
        return []
    ts = np.unique(np.concatenate([tr.times for _, tr in members if len(tr.times) > 0]))
    if len(ts) == 0:
        return []
    edges = ts[(ts > x_min) & (ts < x_max)]
    bounds = [x_min, *[float(e) for e in edges], x_max]
    segs: list[tuple[float, float, str]] = []
    for i in range(len(bounds) - 1):
        t0, t1 = bounds[i], bounds[i + 1]
        if t1 <= t0:
            continue
        lbl = bus_value_at(members, t0 + 1e-18 * (t1 - t0) if i == 0 else t0, radix)
        if segs and segs[-1][2] == lbl:
            segs[-1] = (segs[-1][0], t1, lbl)
        else:
            segs.append((t0, t1, lbl))
    return segs


def _decimate_spectrum_max(
    freqs: np.ndarray,
    vals: np.ndarray,
    max_buckets: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Peak-preserving max decimation so narrow harmonic spikes are never lost."""
    n = min(len(freqs), len(vals))
    if n <= max_buckets or max_buckets <= 0:
        return freqs[:n], vals[:n]
    edges = np.linspace(0, n, max_buckets + 1, dtype=np.int64)
    starts = edges[:-1]
    ends = np.maximum(starts + 1, edges[1:])
    out_f = np.empty(max_buckets, dtype=np.float64)
    out_v = np.empty(max_buckets, dtype=np.float64)
    for i in range(max_buckets):
        sl = vals[starts[i] : ends[i]]
        k = int(np.argmax(sl))
        out_f[i] = freqs[starts[i] + k]
        out_v[i] = sl[k]
    return out_f, out_v


def decimate_minmax_np(
    x: np.ndarray,
    y: np.ndarray,
    x_start: float,
    x_end: float,
    max_buckets: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized min-max envelope decimation for smooth 60 FPS pan/zoom."""
    n = min(len(x), len(y))
    if n == 0 or max_buckets <= 0 or x_end <= x_start:
        return np.empty(0), np.empty(0)

    i0 = max(0, int(np.searchsorted(x[:n], x_start, side="left")) - 1)
    i1 = min(n, int(np.searchsorted(x[:n], x_end, side="right")) + 1)
    xs = x[i0:i1]
    ys = y[i0:i1]
    count = len(xs)
    if count <= max_buckets * 2:
        return xs, ys

    # Fast O(N) C-level block min/max when sample spacing is nearly uniform (~2-3 ms for 2M pts).
    stride = (count + max_buckets - 1) // max_buckets
    if stride >= 2 and count >= 64:
        # Cheap sampled check (every ~count/64 point) avoids scanning 2M diffs.
        step = max(1, count // 64)
        idx = np.arange(0, count, step)
        if len(idx) >= 3:
            frac_x = (xs[idx] - xs[0]) / max(1e-30, float(xs[-1] - xs[0]))
            expected = idx / float(count - 1)
            if float(np.max(np.abs(frac_x - expected))) < 0.02:
                n_blocks = count // stride
                usable = n_blocks * stride
                y_blocks = ys[:usable].reshape(n_blocks, stride)
                min_vals = y_blocks.min(axis=1)
                max_vals = y_blocks.max(axis=1)
                x_rep = 0.5 * (xs[0:usable:stride] + xs[stride - 1 : usable : stride])
                has_rem = usable < count
                total_blocks = n_blocks + (1 if has_rem and n_blocks < max_buckets else 0)
                out_x = np.empty(total_blocks * 2, dtype=np.float64)
                out_y = np.empty(total_blocks * 2, dtype=np.float64)
                out_x[0 : n_blocks * 2 : 2] = x_rep
                out_x[1 : n_blocks * 2 : 2] = x_rep
                out_y[0 : n_blocks * 2 : 2] = min_vals
                out_y[1 : n_blocks * 2 : 2] = max_vals
                if has_rem:
                    ry = ys[usable:]
                    rx_mid = 0.5 * (float(xs[usable]) + float(xs[-1]))
                    if total_blocks > n_blocks:
                        out_x[-2] = out_x[-1] = rx_mid
                        out_y[-2] = float(ry.min())
                        out_y[-1] = float(ry.max())
                    else:
                        out_y[-2] = min(float(out_y[-2]), float(ry.min()))
                        out_y[-1] = max(float(out_y[-1]), float(ry.max()))
                        out_x[-2] = out_x[-1] = 0.5 * (float(xs[usable - stride]) + float(xs[-1]))
                return out_x, out_y

    # General monotonic non-uniform bucket reduction (exact x-axis buckets).
    span = x_end - x_start
    buckets = np.clip(
        ((xs - x_start) * (max_buckets / span)).astype(np.int64),
        0,
        max_buckets - 1,
    )
    # Fast grouped min/max using sorted bucket boundaries
    # (x is monotonic, so buckets is already non-decreasing).
    change = np.empty(count, dtype=bool)
    change[0] = True
    change[1:] = buckets[1:] != buckets[:-1]
    starts = np.flatnonzero(change)
    ends = np.empty_like(starts)
    ends[:-1] = starts[1:]
    ends[-1] = count

    # Reduce each bucket in C via np.minimum/maximum.reduceat
    min_vals = np.minimum.reduceat(ys, starts)
    max_vals = np.maximum.reduceat(ys, starts)
    x_mid_lo = xs[starts]
    x_mid_hi = xs[np.maximum(starts, ends - 1)]
    x_rep = 0.5 * (x_mid_lo + x_mid_hi)

    out_x = np.empty(len(starts) * 2, dtype=np.float64)
    out_y = np.empty(len(starts) * 2, dtype=np.float64)
    out_x[0::2] = x_rep
    out_x[1::2] = x_rep
    out_y[0::2] = min_vals
    out_y[1::2] = max_vals
    return out_x, out_y


def format_eng(val: float, unit: str = "") -> str:
    if not math.isfinite(val):
        return str(val)
    if val == 0.0:
        return f"0{unit}"
    prefixes = [
        (1e9, "G"),
        (1e6, "M"),
        (1e3, "k"),
        (1.0, ""),
        (1e-3, "m"),
        (1e-6, "u"),
        (1e-9, "n"),
        (1e-12, "p"),
        (1e-15, "f"),
    ]
    av = abs(val)
    for scale, p in prefixes:
        if av >= scale:
            return f"{val / scale:.4g}{p}{unit}"
    return f"{val:.4e}{unit}"


def compute_fft_np(
    time: np.ndarray,
    signal: np.ndarray,
    hann: bool = True,
    max_harmonic: int = 10,
) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Compute magnitude spectrum, fundamental peak (Hz), and THD (%) via numpy FFT."""
    if len(time) < 8 or len(signal) != len(time):
        return np.empty(0), np.empty(0), 0.0, 0.0
    span = float(time[-1] - time[0])
    if span <= 0.0:
        return np.empty(0), np.empty(0), 0.0, 0.0

    n = 1 << int(math.floor(math.log2(len(signal))))
    n = max(8, min(n, 1 << 18))
    dt = np.diff(time)
    uniform = len(dt) > 0 and np.all(np.abs(dt - dt[0]) <= abs(dt[0]) * 1e-6)
    if uniform and len(signal) >= n:
        y = signal[:n].astype(np.float64)
        fs = 1.0 / float(dt[0])
    else:
        tg = np.linspace(float(time[0]), float(time[-1]), n, endpoint=False)
        y = np.interp(tg, time, signal)
        fs = n / span

    w = np.hanning(n) if hann else np.ones(n)
    win_sum = float(np.sum(w))
    spec = np.fft.rfft(y * w)
    mag = np.abs(spec) * (2.0 / win_sum)
    mag[0] *= 0.5
    if n % 2 == 0:
        mag[-1] *= 0.5
    freqs = np.fft.rfftfreq(n, d=1.0 / fs)
    if len(mag) < 4:
        return freqs, mag, 0.0, 0.0

    k1 = int(np.argmax(mag[1:-1])) + 1
    df = fs / n
    f0 = float(freqs[k1])
    if 1 < k1 < len(mag) - 2:
        yl = math.log(max(float(mag[k1 - 1]), 1e-30))
        yc = math.log(max(float(mag[k1]), 1e-30))
        yr = math.log(max(float(mag[k1 + 1]), 1e-30))
        denom = yl - 2.0 * yc + yr
        if abs(denom) > 1e-18:
            delta = max(-0.5, min(0.5, 0.5 * (yl - yr) / denom))
            f0 = (k1 + delta) * df

    radius = 2 if hann else 0
    corr = (2.0 / 3.0) if hann else 1.0

    def band_pwr(freq_hz: float) -> float:
        c = int(round(freq_hz / df))
        if c <= 0 or c >= len(mag) - 1:
            return 0.0
        lo = max(1, c - radius)
        hi = min(len(mag) - 1, c + radius + 1)
        return float(np.sum(mag[lo:hi] ** 2)) * corr

    p1 = band_pwr(f0)
    ph = 0.0
    for h in range(2, max_harmonic + 1):
        fh = f0 * h
        if fh >= fs * 0.5:
            break
        ph += band_pwr(fh)
    thd = 100.0 * math.sqrt(ph / p1) if p1 > 0.0 else 0.0
    return freqs, mag, f0, thd


def _trapezoid(y: np.ndarray, x: np.ndarray) -> float:
    return float(np.trapezoid(y, x)) if hasattr(np, "trapezoid") else float(np.trapz(y, x))


_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_SAFE_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _safe_eval_ast(node: ast.AST, env: dict[str, object]):
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, complex)):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env or callable(env[node.id]):
            raise ValueError(f"Unknown identifier: {node.id}")
        return env[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARYOPS:
        return _SAFE_UNARYOPS[type(node.op)](_safe_eval_ast(node.operand, env))
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
        return _SAFE_BINOPS[type(node.op)](
            _safe_eval_ast(node.left, env), _safe_eval_ast(node.right, env)
        )
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.keywords:
            raise ValueError("Keyword arguments are not supported in expressions")
        fn = env.get(node.func.id)
        if not callable(fn):
            raise ValueError(f"Unknown function: {node.func.id}")
        args = [_safe_eval_ast(a, env) for a in node.args]
        return fn(*args)
    raise ValueError(f"Unsupported expression syntax: {type(node).__name__}")


def eval_math_expr(expr: str, wf: WaveformData) -> tuple[bool, float | np.ndarray]:
    """Evaluate waveform math expression against loaded WaveformData safely via AST.

    Preserves complex values (real + 1j*imag) for .ac sweeps so expressions like
    ``dB20(abs(V(out)))`` and ``phase(V(out))`` produce exact Bode curves.
    """
    scale = wf.scale
    if scale is None:
        raise ValueError("No scale vector loaded")
    t = scale.real

    def _trapezoid_any(v: np.ndarray) -> float:
        return _trapezoid(v, t)

    env: dict[str, object] = {
        "pi": math.pi,
        "abs": np.abs,
        "mag": np.abs,
        "real": np.real,
        "imag": np.imag,
        "phase": lambda v: np.degrees(np.angle(v)),
        "arg": lambda v: np.degrees(np.angle(v)),
        "sqrt": np.sqrt,
        "log10": np.log10,
        "ln": np.log,
        "log": np.log,
        "sin": np.sin,
        "cos": np.cos,
        "tan": np.tan,
        "dB20": lambda v: 20.0 * np.log10(np.maximum(np.abs(v), 1e-15)),
        "db20": lambda v: 20.0 * np.log10(np.maximum(np.abs(v), 1e-15)),
        "rms": lambda v: (
            math.sqrt(max(0.0, _trapezoid_any(np.abs(v) ** 2) / (t[-1] - t[0])))
            if isinstance(v, np.ndarray) and len(v) > 1 and t[-1] > t[0]
            else abs(float(np.abs(v)))
        ),
        "avg": lambda v: (
            _trapezoid_any(np.real(v)) / (t[-1] - t[0])
            if isinstance(v, np.ndarray) and len(v) > 1 and t[-1] > t[0]
            else float(np.real(v))
        ),
        "mean": lambda v: float(np.mean(np.real(v))),
        "min": lambda v: float(np.min(np.real(v))),
        "max": lambda v: float(np.max(np.real(v))),
        "thd": lambda v: compute_fft_np(t, np.real(v))[3] if isinstance(v, np.ndarray) else 0.0,
        "freq": lambda v: compute_fft_np(t, np.real(v))[2] if isinstance(v, np.ndarray) else 0.0,
    }

    # Replace V(node) / I(elem) references with synthetic variable names
    refs: dict[str, str] = {}

    def sub_ref(m: re.Match[str]) -> str:
        key = m.group(0)
        tr = wf.find_analog(key)
        if tr is None:
            raise ValueError(f"Unknown trace: {key}")
        var = f"__tr_{len(refs)}"
        env[var] = (tr.real + 1j * tr.imag) if (tr.is_complex and tr.imag is not None) else tr.real
        refs[key] = var
        return var

    # Support SPICE SI numeric suffixes (e.g. 2k, 10Meg, 4.7u) outside identifiers.
    _si_scales = {
        "meg": "1e6", "g": "1e9", "k": "1e3", "m": "1e-3",
        "u": "1e-6", "n": "1e-9", "p": "1e-12", "f": "1e-15",
    }

    def sub_si(m: re.Match[str]) -> str:
        num, suf = m.group(1), m.group(2)
        sc = _si_scales.get(suf.lower())
        return f"({num}*{sc})" if sc else m.group(0)

    py_expr = re.sub(r"\b[VvIi]\([^)]+\)", sub_ref, expr)
    py_expr = re.sub(r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?)(meg|[gkmunpf])(?![A-Za-z0-9_])", sub_si, py_expr, flags=re.IGNORECASE)
    py_expr = py_expr.replace("^", "**")
    try:
        tree = ast.parse(py_expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid expression syntax: {exc.msg}") from None
    res = _safe_eval_ast(tree, env)
    if isinstance(res, np.ndarray):
        return False, np.asarray(res)
    return True, float(np.real(res))


class WaveformCanvas(_PlotBase):
    """High-speed stacked Analog + Digital waveform canvas (QOpenGLWidget when available)."""

    cursors_changed = pyqtSignal(float, float)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 320)
        self.setMouseTracking(True)
        self.wf: Optional[WaveformData] = None
        self.x_min = 0.0
        self.x_max = 1.0
        self.y_min = -1.0
        self.y_max = 1.0
        self.cursor_a = 0.25
        self.cursor_b = 0.75
        self.show_cursors = True
        self.bus_radix = "hex"  # "hex", "dec", or "bin"
        self.group_buses = True
        self.log_x = False
        self.ac_mode = "mag_db"  # "mag_db", "phase", or "real"
        self.x_unit = "s"
        self._dragging: Optional[str] = None  # "pan", "a", "b"
        self._last_pos = QPointF()

    def set_waveform(self, wf: WaveformData) -> None:
        self.wf = wf
        is_freq = bool(wf.scale and "freq" in wf.scale.name.lower())
        self.x_unit = "Hz" if is_freq else "s"
        self.log_x = is_freq
        self.fit_all()

    def _trace_y(self, t: AnalogTraceData) -> np.ndarray:
        if t.is_complex and t.imag is not None:
            if self.ac_mode == "mag_db":
                return 20.0 * np.log10(np.maximum(np.hypot(t.real, t.imag), 1e-15))
            if self.ac_mode == "phase":
                return np.degrees(np.arctan2(t.imag, t.real))
        return t.real

    def _scale_x_arr(self, arr: np.ndarray) -> np.ndarray:
        if self.log_x:
            return np.log10(np.maximum(arr, 1e-30))
        return arr

    def _tx(self, x: float) -> float:
        return math.log10(max(x, 1e-30)) if self.log_x else x

    def _inv_tx(self, tx: float) -> float:
        return 10.0 ** tx if self.log_x else tx

    def fit_all(self) -> None:
        if not self.wf or not self.wf.scale or len(self.wf.scale.real) == 0:
            self.update()
            return
        sx = self.wf.scale.real
        if self.log_x:
            pos = sx[sx > 0]
            self.x_min = float(pos[0]) if len(pos) else 1.0
        else:
            self.x_min = float(sx[0])
        self.x_max = float(sx[-1])
        if self.x_max <= self.x_min:
            self.x_max = self.x_min * 10.0 if self.log_x else self.x_min + 1.0
        if self.log_x:
            t0, t1 = self._tx(self.x_min), self._tx(self.x_max)
            self.cursor_a = self._inv_tx(t0 + 0.25 * (t1 - t0))
            self.cursor_b = self._inv_tx(t0 + 0.75 * (t1 - t0))
        else:
            self.cursor_a = self.x_min + 0.25 * (self.x_max - self.x_min)
            self.cursor_b = self.x_min + 0.75 * (self.x_max - self.x_min)
        self._fit_y()
        self.cursors_changed.emit(self.cursor_a, self.cursor_b)
        self.update()

    def _fit_y(self) -> None:
        if not self.wf:
            return
        lo, hi = math.inf, -math.inf
        for t in self.wf.analog:
            if not t.visible or t.is_scale or len(t.real) == 0:
                continue
            ys = self._trace_y(t)
            lo = min(lo, float(np.nanmin(ys)))
            hi = max(hi, float(np.nanmax(ys)))
        if not math.isfinite(lo) or not math.isfinite(hi):
            lo, hi = -1.0, 1.0
        if hi <= lo:
            lo -= 0.5
            hi += 0.5
        pad = 0.08 * (hi - lo)
        self.y_min = lo - pad
        self.y_max = hi + pad

    def _digital_rows(self) -> list[tuple[str, object]]:
        if not self.wf:
            return []
        rows: list[tuple[str, object]] = []
        used: set[int] = set()
        if self.group_buses:
            for bname, members in group_digital_buses(self.wf.digital):
                rows.append(("bus", (bname, members)))
                for _, tr in members:
                    used.add(id(tr))
        for tr in self.wf.digital:
            if tr.visible and id(tr) not in used:
                rows.append(("bit", tr))
        return rows

    def _layout_rects(self) -> tuple[QRectF, QRectF]:
        left, right, top, bottom = 74.0, 18.0, 18.0, 32.0
        w = max(10.0, self.width() - left - right)
        h = max(10.0, self.height() - top - bottom)
        n_dig = len(self._digital_rows())
        dig_h = min(h * 0.45, n_dig * 34.0) if n_dig > 0 else 0.0
        analog_h = max(40.0, h - dig_h - (8.0 if dig_h > 0 else 0.0))
        analog_rect = QRectF(left, top, w, analog_h)
        dig_rect = QRectF(left, top + analog_h + (8.0 if dig_h > 0 else 0.0), w, dig_h)
        return analog_rect, dig_rect

    def _x_to_px(self, x: float, rect: QRectF) -> float:
        tx0, tx1 = self._tx(self.x_min), self._tx(self.x_max)
        return rect.left() + (self._tx(x) - tx0) / max(1e-30, tx1 - tx0) * rect.width()

    def _px_to_x(self, px: float, rect: QRectF) -> float:
        tx0, tx1 = self._tx(self.x_min), self._tx(self.x_max)
        tx = tx0 + (px - rect.left()) / max(1.0, rect.width()) * (tx1 - tx0)
        return self._inv_tx(tx)

    def _y_to_px(self, y: float, rect: QRectF) -> float:
        return rect.bottom() - (y - self.y_min) / max(1e-30, self.y_max - self.y_min) * rect.height()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), BG_DARK)

        a_rect, d_rect = self._layout_rects()
        p.fillRect(a_rect, BG_PLOT)
        if d_rect.height() > 0:
            p.fillRect(d_rect, BG_PLOT)

        self._draw_grid(p, a_rect, d_rect)

        if self.wf and self.wf.scale is not None:
            sx = self.wf.scale.real
            buckets = max(64, int(a_rect.width()))
            tx0, tx1 = self._tx(self.x_min), self._tx(self.x_max)
            p.save()
            p.setClipRect(a_rect)
            for t in self.wf.analog:
                if not t.visible or t.is_scale or len(t.real) == 0:
                    continue
                ys = self._trace_y(t)
                dx, dy = decimate_minmax_np(sx, ys, self.x_min, self.x_max, buckets)
                if len(dx) == 0:
                    continue
                tdx = self._scale_x_arr(dx)
                px = a_rect.left() + (tdx - tx0) / max(1e-30, tx1 - tx0) * a_rect.width()
                py = a_rect.bottom() - (dy - self.y_min) / max(1e-30, self.y_max - self.y_min) * a_rect.height()
                pts = [QPointF(float(px[i]), float(py[i])) for i in range(len(px))]
                p.setPen(QPen(t.color, 1.4))
                p.drawPolyline(QPolygonF(pts))
            p.restore()

            if d_rect.height() > 0:
                self._draw_digital(p, d_rect)

            if self.show_cursors:
                self._draw_cursors(p, a_rect, d_rect)

        # Borders
        p.setPen(QPen(AXIS_COLOR, 1.0))
        p.drawRect(a_rect)
        if d_rect.height() > 0:
            p.drawRect(d_rect)

    def _draw_grid(self, p: QPainter, a_rect: QRectF, d_rect: QRectF) -> None:
        p.setFont(QFont("Consolas", 8))
        n_x = 8
        n_y = 6
        axis_bottom = d_rect.bottom() if d_rect.height() > 0 else a_rect.bottom()
        tx0, tx1 = self._tx(self.x_min), self._tx(self.x_max)

        for i in range(n_x + 1):
            frac = i / n_x
            x = self._inv_tx(tx0 + frac * (tx1 - tx0))
            px = a_rect.left() + frac * a_rect.width()
            p.setPen(QPen(GRID_COLOR, 1.0, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(px, a_rect.top()), QPointF(px, axis_bottom))
            p.setPen(TEXT_COLOR)
            p.drawText(
                QRectF(px - 36, axis_bottom + 4, 72, 18),
                Qt.AlignmentFlag.AlignCenter,
                format_eng(x, self.x_unit),
            )

        y_unit = ""
        if self.wf and any(t.visible and t.is_complex for t in self.wf.analog):
            y_unit = "dB" if self.ac_mode == "mag_db" else ("°" if self.ac_mode == "phase" else "")
        for j in range(n_y + 1):
            frac = j / n_y
            y = self.y_min + frac * (self.y_max - self.y_min)
            py = a_rect.bottom() - frac * a_rect.height()
            p.setPen(QPen(GRID_COLOR, 1.0, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(a_rect.left(), py), QPointF(a_rect.right(), py))
            p.setPen(TEXT_COLOR)
            p.drawText(
                QRectF(2, py - 9, a_rect.left() - 6, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                format_eng(y, y_unit),
            )

    def _draw_digital(self, p: QPainter, d_rect: QRectF) -> None:
        rows = self._digital_rows()
        if not rows:
            return
        row_h = d_rect.height() / len(rows)
        p.save()
        p.setClipRect(QRectF(0, d_rect.top(), self.width(), d_rect.height()))
        p.setFont(QFont("Consolas", 8))

        for idx, (kind, payload) in enumerate(rows):
            top = d_rect.top() + idx * row_h
            bot = top + row_h
            y_hi = top + 6
            y_lo = bot - 6
            y_mid = 0.5 * (y_hi + y_lo)

            p.setPen(QPen(GRID_COLOR, 1.0))
            p.drawLine(QPointF(d_rect.left(), bot), QPointF(d_rect.right(), bot))

            if kind == "bus":
                bname, members = payload
                label = f"{bname}[{members[0][0]}:{members[-1][0]}]"
                p.setPen(TEXT_COLOR)
                p.drawText(
                    QRectF(4, top, d_rect.left() - 8, row_h),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    label,
                )
                segs = _bus_segments(members, self.x_min, self.x_max, self.bus_radix)
                for t0, t1, txt in segs:
                    x0 = self._x_to_px(t0, d_rect)
                    x1 = self._x_to_px(t1, d_rect)
                    w = x1 - x0
                    if w < 1.5:
                        p.fillRect(QRectF(x0, y_hi, max(1.0, w), y_lo - y_hi), QColor("#2a4d69"))
                        continue
                    bevel = min(4.0, w * 0.25)
                    col = QColor("#ff595e") if txt == "X" else (QColor("#ffca3a") if txt == "Z" else QColor("#70e000"))
                    poly = QPolygonF([
                        QPointF(x0, y_mid),
                        QPointF(x0 + bevel, y_hi),
                        QPointF(x1 - bevel, y_hi),
                        QPointF(x1, y_mid),
                        QPointF(x1 - bevel, y_lo),
                        QPointF(x0 + bevel, y_lo),
                    ])
                    p.setPen(QPen(col, 1.3))
                    p.setBrush(QColor(col.red(), col.green(), col.blue(), 35))
                    p.drawPolygon(poly)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    if w > 24:
                        p.setPen(TEXT_COLOR)
                        p.drawText(
                            QRectF(x0 + bevel, top + 2, w - 2 * bevel, row_h - 4),
                            Qt.AlignmentFlag.AlignCenter,
                            txt,
                        )
                continue

            tr = payload
            p.setPen(TEXT_COLOR)
            p.drawText(
                QRectF(4, top, d_rect.left() - 8, row_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                tr.name,
            )
            if len(tr.times) == 0:
                continue
            i0 = max(0, int(np.searchsorted(tr.times, self.x_min, side="right")) - 1)
            i1 = min(len(tr.times), int(np.searchsorted(tr.times, self.x_max, side="right")) + 1)
            # If transitions exceed 1 per pixel, draw a solid activity band instead of stalls.
            if (i1 - i0) > max(64, int(d_rect.width() * 1.5)):
                x0 = self._x_to_px(max(self.x_min, float(tr.times[i0])), d_rect)
                x1 = self._x_to_px(min(self.x_max, float(tr.times[min(i1 - 1, len(tr.times) - 1)])), d_rect)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(112, 224, 0, 110))
                p.drawRect(QRectF(x0, y_hi, max(1.0, x1 - x0), y_lo - y_hi))
                p.setPen(QPen(QColor("#70e000"), 1.0))
                p.drawLine(QPointF(x0, y_hi), QPointF(x1, y_hi))
                p.drawLine(QPointF(x0, y_lo), QPointF(x1, y_lo))
                p.setBrush(Qt.BrushStyle.NoBrush)
                continue
            for i in range(i0, i1):
                t0 = max(self.x_min, float(tr.times[i]))
                t1 = float(tr.times[i + 1]) if i + 1 < len(tr.times) else self.x_max
                if t0 > self.x_max:
                    break
                t1 = min(self.x_max, t1)
                x0 = self._x_to_px(t0, d_rect)
                x1 = self._x_to_px(t1, d_rect)
                st = int(tr.states[i])
                col = LOGIC_COLORS.get(st, QColor("#aaaaaa"))
                p.setPen(QPen(col, 1.5))
                if st == 0:
                    p.drawLine(QPointF(x0, y_lo), QPointF(x1, y_lo))
                elif st == 1:
                    p.drawLine(QPointF(x0, y_hi), QPointF(x1, y_hi))
                else:
                    p.drawLine(QPointF(x0, y_mid), QPointF(x1, y_mid))
                if i + 1 < len(tr.times) and float(tr.times[i + 1]) <= self.x_max:
                    ns = int(tr.states[i + 1])
                    y_next = y_lo if ns == 0 else (y_hi if ns == 1 else y_mid)
                    y_cur = y_lo if st == 0 else (y_hi if st == 1 else y_mid)
                    p.drawLine(QPointF(x1, y_cur), QPointF(x1, y_next))
                if (x1 - x0) > 22:
                    lbl = "0" if st == 0 else ("1" if st == 1 else ("X" if st == 2 else "Z"))
                    p.drawText(
                        QRectF(x0, top + 2, x1 - x0, row_h - 4),
                        Qt.AlignmentFlag.AlignCenter,
                        lbl,
                    )
        p.restore()

    def _draw_cursors(self, p: QPainter, a_rect: QRectF, d_rect: QRectF) -> None:
        bottom = d_rect.bottom() if d_rect.height() > 0 else a_rect.bottom()
        for label, val, col in (("A", self.cursor_a, CURSOR_A_COLOR), ("B", self.cursor_b, CURSOR_B_COLOR)):
            px = self._x_to_px(val, a_rect)
            if a_rect.left() <= px <= a_rect.right():
                p.setPen(QPen(col, 1.2, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(px, a_rect.top()), QPointF(px, bottom))
                p.fillRect(QRectF(px - 8, a_rect.top() - 16, 16, 15), col)
                p.setPen(QColor("#111111"))
                p.drawText(QRectF(px - 8, a_rect.top() - 16, 16, 15), Qt.AlignmentFlag.AlignCenter, label)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        a_rect, _ = self._layout_rects()
        pos = event.position()
        self._last_pos = pos
        if self.show_cursors and event.button() == Qt.MouseButton.LeftButton:
            px_a = self._x_to_px(self.cursor_a, a_rect)
            px_b = self._x_to_px(self.cursor_b, a_rect)
            if abs(pos.x() - px_a) < 8:
                self._dragging = "a"
                return
            if abs(pos.x() - px_b) < 8:
                self._dragging = "b"
                return
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._dragging = "pan"

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._dragging:
            return
        a_rect, _ = self._layout_rects()
        pos = event.position()
        if self._dragging == "a":
            self.cursor_a = max(self.x_min, min(self.x_max, self._px_to_x(pos.x(), a_rect)))
            self.cursors_changed.emit(self.cursor_a, self.cursor_b)
            self.update()
        elif self._dragging == "b":
            self.cursor_b = max(self.x_min, min(self.x_max, self._px_to_x(pos.x(), a_rect)))
            self.cursors_changed.emit(self.cursor_a, self.cursor_b)
            self.update()
        elif self._dragging == "pan":
            tx0, tx1 = self._tx(self.x_min), self._tx(self.x_max)
            dtx = (pos.x() - self._last_pos.x()) / max(1.0, a_rect.width()) * (tx1 - tx0)
            dy = (pos.y() - self._last_pos.y()) / max(1.0, a_rect.height()) * (self.y_max - self.y_min)
            self.x_min = self._inv_tx(tx0 - dtx)
            self.x_max = self._inv_tx(tx1 - dtx)
            self.y_min += dy
            self.y_max += dy
            self._last_pos = pos
            self.update()

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        self._dragging = None

    def wheelEvent(self, event) -> None:  # noqa: N802
        a_rect, _ = self._layout_rects()
        pos = event.position()
        factor = 0.8 if event.angleDelta().y() > 0 else 1.25
        tx0, tx1 = self._tx(self.x_min), self._tx(self.x_max)
        tcx = self._tx(self._px_to_x(pos.x(), a_rect))
        new_tspan = (tx1 - tx0) * factor
        frac = (tcx - tx0) / max(1e-30, tx1 - tx0)
        self.x_min = self._inv_tx(tcx - frac * new_tspan)
        self.x_max = self._inv_tx(tcx + (1.0 - frac) * new_tspan)
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            cy = self.y_min + (a_rect.bottom() - pos.y()) / max(1.0, a_rect.height()) * (self.y_max - self.y_min)
            new_yspan = (self.y_max - self.y_min) * factor
            yfrac = (cy - self.y_min) / max(1e-30, self.y_max - self.y_min)
            self.y_min = cy - yfrac * new_yspan
            self.y_max = cy + (1.0 - yfrac) * new_yspan
        self.update()


class SpectrumCanvas(_PlotBase):
    """Peak-preserving FFT magnitude spectrum viewer (QOpenGLWidget when available)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.freqs = np.empty(0)
        self.mag = np.empty(0)
        self.f0 = 0.0
        self.thd = 0.0
        self.title = ""

    def set_spectrum(self, title: str, freqs: np.ndarray, mag: np.ndarray, f0: float, thd: float) -> None:
        self.title = title
        self.freqs = freqs
        self.mag = mag
        self.f0 = f0
        self.thd = thd
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), BG_DARK)
        rect = QRectF(68, 28, max(10, self.width() - 86), max(10, self.height() - 60))
        p.fillRect(rect, BG_PLOT)
        p.setPen(TEXT_COLOR)
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        info = f"{self.title}   |   f0 = {format_eng(self.f0, 'Hz')}   |   THD = {self.thd:.3f}%"
        p.drawText(QRectF(68, 4, rect.width(), 20), Qt.AlignmentFlag.AlignLeft, info)

        if len(self.freqs) > 1:
            db = 20.0 * np.log10(np.maximum(self.mag, 1e-12))
            y_lo = max(-140.0, float(np.min(db)))
            y_hi = max(y_lo + 10.0, float(np.max(db)) + 6.0)
            f_max = float(self.freqs[-1])
            fs, ds = _decimate_spectrum_max(self.freqs, db, max(64, int(rect.width())))
            pts = [
                QPointF(
                    rect.left() + float(fs[i]) / max(1e-30, f_max) * rect.width(),
                    rect.bottom() - (float(ds[i]) - y_lo) / (y_hi - y_lo) * rect.height(),
                )
                for i in range(len(fs))
            ]
            p.setPen(QPen(QColor("#4cc9f0"), 1.3))
            p.drawPolyline(QPolygonF(pts))

            p.setFont(QFont("Consolas", 8))
            p.setPen(TEXT_COLOR)
            for j in range(5):
                frac = j / 4
                p.drawText(
                    QRectF(2, rect.bottom() - frac * rect.height() - 8, 60, 16),
                    Qt.AlignmentFlag.AlignRight,
                    f"{y_lo + frac * (y_hi - y_lo):.0f} dB",
                )
                p.drawText(
                    QRectF(rect.left() + frac * rect.width() - 32, rect.bottom() + 4, 64, 16),
                    Qt.AlignmentFlag.AlignCenter,
                    format_eng(frac * f_max, "Hz"),
                )

        p.setPen(QPen(AXIS_COLOR, 1.0))
        p.drawRect(rect)


class WaveformAnalyzerWindow(QMainWindow):
    """ADS-style dark-mode docking Data Display window."""

    def __init__(self, initial_file: Optional[str | Path] = None) -> None:
        super().__init__()
        self.setWindowTitle("MixSim Data Display — Waveform Analyzer")
        if _APP_ICON.exists():
            self.setWindowIcon(QIcon(str(_APP_ICON)))
        self.resize(1280, 780)
        self.setStyleSheet(DARK_STYLESHEET)
        self.wf: Optional[WaveformData] = None

        self._build_ui()
        if initial_file:
            self.load_file(initial_file)

    def _build_ui(self) -> None:
        # Menu & toolbar
        open_act = QAction("Open Waveform (.bin)...", self)
        open_act.setShortcut("Ctrl+O")
        open_act.triggered.connect(self._open_dialog)

        fit_act = QAction("Fit All", self)
        fit_act.setShortcut("F")
        fit_act.triggered.connect(lambda: self.canvas.fit_all())

        cur_act = QAction("Toggle Cursors", self)
        cur_act.setCheckable(True)
        cur_act.setChecked(True)
        cur_act.triggered.connect(self._toggle_cursors)

        self.log_x_act = QAction("Log X-Axis", self)
        self.log_x_act.setCheckable(True)
        self.log_x_act.setChecked(False)
        self.log_x_act.triggered.connect(self._toggle_log_x)

        menu = self.menuBar().addMenu("&File")
        menu.addAction(open_act)
        vmenu = self.menuBar().addMenu("&View")
        vmenu.addAction(fit_act)
        vmenu.addAction(cur_act)
        vmenu.addAction(self.log_x_act)

        tb = self.addToolBar("Main")
        tb.addAction(open_act)
        tb.addAction(fit_act)
        tb.addAction(cur_act)
        tb.addAction(self.log_x_act)
        tb.addSeparator()
        tb.addWidget(QLabel(" Bus:"))
        self.radix_combo = QComboBox()
        self.radix_combo.addItems(["hex", "dec", "bin"])
        self.radix_combo.currentTextChanged.connect(self._set_bus_radix)
        tb.addWidget(self.radix_combo)
        tb.addWidget(QLabel(" AC:"))
        self.ac_combo = QComboBox()
        self.ac_combo.addItems(["mag_db", "phase", "real"])
        self.ac_combo.currentTextChanged.connect(self._set_ac_mode)
        tb.addWidget(self.ac_combo)

        # Central tabbed display (Time-Domain + FFT Spectrum)
        self.tabs = QTabWidget()
        self.canvas = WaveformCanvas()
        self.canvas.cursors_changed.connect(self._update_cursor_table)
        self.spectrum = SpectrumCanvas()
        self.tabs.addTab(self.canvas, "Time / AC Traces")
        self.tabs.addTab(self.spectrum, "FFT Spectrum")
        self.setCentralWidget(self.tabs)

        # Left Dock: Signal Tree
        self.trace_tree = QTreeWidget()
        self.trace_tree.setHeaderLabels(["Signal", "Type"])
        self.trace_tree.itemChanged.connect(self._on_trace_toggle)
        sig_dock = QDockWidget("Signals", self)
        sig_dock.setWidget(self.trace_tree)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, sig_dock)

        # Right Dock: Cursors & Math Measurements
        right_panel = QWidget()
        rv = QVBoxLayout(right_panel)

        self.cursor_lbl = QLabel("A: —  |  B: —\nΔ: —  |  1/Δ: —")
        self.cursor_lbl.setFont(QFont("Consolas", 9))
        self.cursor_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        rv.addWidget(self.cursor_lbl)

        self.cursor_table = QTableWidget(0, 4)
        self.cursor_table.setHorizontalHeaderLabels(["Trace", "V(A)", "V(B)", "ΔV"])
        self.cursor_table.horizontalHeader().setStretchLastSection(True)
        rv.addWidget(self.cursor_table, stretch=1)

        rv.addWidget(QLabel("FFT Trace:"))
        fft_row = QHBoxLayout()
        self.fft_combo = QComboBox()
        fft_btn = QPushButton("Compute FFT")
        fft_btn.clicked.connect(self._run_fft)
        fft_row.addWidget(self.fft_combo, stretch=1)
        fft_row.addWidget(fft_btn)
        rv.addLayout(fft_row)

        meas_dock = QDockWidget("Cursors & Analysis", self)
        meas_dock.setWidget(right_panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, meas_dock)

        # Bottom Dock: Math Expression Bar
        math_panel = QWidget()
        mh = QHBoxLayout(math_panel)
        self.math_edit = QLineEdit()
        self.math_edit.setPlaceholderText("e.g.  V(out) - V(in)   or   rms(V(out))   or   dB20(abs(V(out)))")
        self.math_edit.returnPressed.connect(self._eval_math)
        eval_btn = QPushButton("Evaluate / Add Trace")
        eval_btn.clicked.connect(self._eval_math)
        self.math_result = QLabel("")
        self.math_result.setFont(QFont("Consolas", 9))
        mh.addWidget(QLabel("f(x):"))
        mh.addWidget(self.math_edit, stretch=1)
        mh.addWidget(eval_btn)
        mh.addWidget(self.math_result)

        math_dock = QDockWidget("Math Expression", self)
        math_dock.setWidget(math_panel)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, math_dock)

        self.setStatusBar(QStatusBar())

    def _open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open MixSim Waveform", "", "MixSim Waveform (*.bin);;All Files (*)"
        )
        if path:
            self.load_file(path)

    def load_file(self, path: str | Path) -> None:
        try:
            wf = load_mxsw(path)
        except Exception as exc:
            QMessageBox.critical(self, "Load Error", str(exc))
            return
        self.wf = wf
        self._populate_tree()
        self.canvas.set_waveform(wf)
        self.log_x_act.setChecked(self.canvas.log_x)
        n_pts = len(wf.scale.real) if wf.scale else 0
        gl_tag = "OpenGL" if _USE_OPENGL else "SW"
        self.statusBar().showMessage(
            f"Loaded {Path(path).name} [{gl_tag}] | plot={wf.plot_name} | {n_pts:,} analog pts | "
            f"{len(wf.analog)} analog, {len(wf.digital)} digital"
        )

    def _populate_tree(self) -> None:
        self.trace_tree.blockSignals(True)
        self.trace_tree.clear()
        self.fft_combo.clear()
        if not self.wf:
            self.trace_tree.blockSignals(False)
            return
        for t in self.wf.analog:
            if t.is_scale:
                continue
            item = QTreeWidgetItem([t.name, "Analog"])
            item.setCheckState(0, Qt.CheckState.Checked if t.visible else Qt.CheckState.Unchecked)
            item.setForeground(0, t.color)
            item.setData(0, Qt.ItemDataRole.UserRole, ("a", t.name))
            self.trace_tree.addTopLevelItem(item)
            self.fft_combo.addItem(t.name)
        for d in self.wf.digital:
            item = QTreeWidgetItem([d.name, "Digital"])
            item.setCheckState(0, Qt.CheckState.Checked if d.visible else Qt.CheckState.Unchecked)
            item.setData(0, Qt.ItemDataRole.UserRole, ("d", d.name))
            self.trace_tree.addTopLevelItem(item)
        self.trace_tree.blockSignals(False)

    def _on_trace_toggle(self, item: QTreeWidgetItem, _col: int) -> None:
        if not self.wf:
            return
        kind, name = item.data(0, Qt.ItemDataRole.UserRole)
        checked = item.checkState(0) == Qt.CheckState.Checked
        if kind == "a":
            for t in self.wf.analog:
                if t.name == name:
                    t.visible = checked
        else:
            for d in self.wf.digital:
                if d.name == name:
                    d.visible = checked
        self.canvas.update()
        self._update_cursor_table(self.canvas.cursor_a, self.canvas.cursor_b)

    def _toggle_cursors(self, checked: bool) -> None:
        self.canvas.show_cursors = checked
        self.canvas.update()

    def _toggle_log_x(self, checked: bool) -> None:
        self.canvas.log_x = checked
        self.canvas.fit_all()

    def _set_bus_radix(self, radix: str) -> None:
        self.canvas.bus_radix = radix
        self.canvas.update()
        self._update_cursor_table(self.canvas.cursor_a, self.canvas.cursor_b)

    def _set_ac_mode(self, mode: str) -> None:
        self.canvas.ac_mode = mode
        self.canvas._fit_y()
        self.canvas.update()
        self._update_cursor_table(self.canvas.cursor_a, self.canvas.cursor_b)

    def _update_cursor_table(self, t_a: float, t_b: float) -> None:
        dt = t_b - t_a
        inv = format_eng(1.0 / abs(dt), "Hz") if dt != 0.0 else "∞"
        u = self.canvas.x_unit
        self.cursor_lbl.setText(
            f"A: {format_eng(t_a, u)}  |  B: {format_eng(t_b, u)}\n"
            f"Δ: {format_eng(dt, u)}  |  1/Δ: {inv}"
        )
        if not self.wf or not self.wf.scale:
            self.cursor_table.setRowCount(0)
            return
        sx = self.wf.scale.real
        vis = [t for t in self.wf.analog if t.visible and not t.is_scale and len(t.real) == len(sx)]
        dig_rows = self.canvas._digital_rows()
        self.cursor_table.setRowCount(len(vis) + len(dig_rows))
        for r, t in enumerate(vis):
            ys = self.canvas._trace_y(t)
            va = float(np.interp(t_a, sx, ys))
            vb = float(np.interp(t_b, sx, ys))
            self.cursor_table.setItem(r, 0, QTableWidgetItem(t.name))
            self.cursor_table.setItem(r, 1, QTableWidgetItem(format_eng(va)))
            self.cursor_table.setItem(r, 2, QTableWidgetItem(format_eng(vb)))
            self.cursor_table.setItem(r, 3, QTableWidgetItem(format_eng(vb - va)))
        _state_lbl = {0: "0", 1: "1", 2: "X", 3: "Z"}
        base = len(vis)
        for idx, (kind, payload) in enumerate(dig_rows):
            r = base + idx
            if kind == "bus":
                bname, members = payload
                sa = bus_value_at(members, t_a, self.canvas.bus_radix)
                sb = bus_value_at(members, t_b, self.canvas.bus_radix)
                name = f"{bname}[{members[0][0]}:{members[-1][0]}]"
            else:
                tr = payload
                sa = _state_lbl.get(digital_state_at(tr, t_a), "X")
                sb = _state_lbl.get(digital_state_at(tr, t_b), "X")
                name = tr.name
            self.cursor_table.setItem(r, 0, QTableWidgetItem(name))
            self.cursor_table.setItem(r, 1, QTableWidgetItem(sa))
            self.cursor_table.setItem(r, 2, QTableWidgetItem(sb))
            self.cursor_table.setItem(r, 3, QTableWidgetItem("—" if sa == sb else f"{sa}->{sb}"))

    def _run_fft(self) -> None:
        if not self.wf or not self.wf.scale:
            return
        name = self.fft_combo.currentText()
        tr = self.wf.find_analog(name)
        if not tr:
            return
        freqs, mag, f0, thd = compute_fft_np(self.wf.scale.real, tr.real)
        self.spectrum.set_spectrum(tr.name, freqs, mag, f0, thd)
        self.tabs.setCurrentWidget(self.spectrum)

    def _eval_math(self) -> None:
        if not self.wf:
            return
        expr = self.math_edit.text().strip()
        if not expr:
            return
        try:
            is_scalar, val = eval_math_expr(expr, self.wf)
        except Exception as exc:
            self.math_result.setText(f"Error: {exc}")
            return
        if is_scalar:
            self.math_result.setText(f"= {val:.6g}")
            return
        # Add derived trace to plot (preserve complex arrays for Bode plots)
        arr = np.asarray(val)
        is_c = bool(np.iscomplexobj(arr))
        color = ACCENT_COLORS[len(self.wf.analog) % len(ACCENT_COLORS)]
        self.wf.analog.append(
            AnalogTraceData(
                name=expr,
                is_scale=False,
                is_complex=is_c,
                real=np.real(arr).astype(np.float64),
                imag=np.imag(arr).astype(np.float64) if is_c else None,
                color=color,
                visible=True,
            )
        )
        self.math_result.setText(f"Added trace: {expr}")
        self._populate_tree()
        self.canvas._fit_y()
        self.canvas.update()


_APP_ICON = Path(__file__).resolve().parent.parent / "img" / ("mixsim.ico" if sys.platform == "win32" else "mixsim.png")


def main() -> int:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("mixsim.app")
    app = QApplication(sys.argv)
    if _APP_ICON.exists():
        app.setWindowIcon(QIcon(str(_APP_ICON)))
    init_file = sys.argv[1] if len(sys.argv) > 1 else None
    win = WaveformAnalyzerWindow(init_file)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

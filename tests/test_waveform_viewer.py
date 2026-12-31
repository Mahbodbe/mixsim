"""Automated verification for Phase 3 Waveform Analyzer (MIX-04, ANA-04, buses, AC Bode)."""

from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

from PyQt6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent, QWheelEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QComboBox, QPushButton  # noqa: E402

import waveform_viewer as wv  # noqa: E402


def test_decimate_minmax_mix04() -> None:
    n = 2_000_000
    x = np.linspace(0.0, 0.01, n, dtype=np.float64)
    y = np.sin(np.arange(n, dtype=np.float64) * 0.001)
    y[777777] = 42.0
    y[1234567] = -39.0

    t0 = time.perf_counter()
    dx, dy = wv.decimate_minmax_np(x, y, float(x[0]), float(x[-1]), 1920)
    ms = (time.perf_counter() - t0) * 1000.0
    assert len(dx) <= 1920 * 2
    assert float(np.max(dy)) == 42.0
    assert float(np.min(dy)) == -39.0
    print(f"OK: MIX-04 Python decimation 2M pts in {ms:.2f} ms (max={np.max(dy)}, min={np.min(dy)})")
    assert ms < 16.6, f"MIX-04 Python decimation exceeded 16.6 ms budget: {ms:.2f} ms"

    # Regression: count just under 3*max_buckets must not collapse ~1/3 of samples into one tail bucket.
    x2 = np.linspace(0.0, 1.0, 2999, dtype=np.float64)
    y2 = np.sin(2.0 * math.pi * 50.0 * x2)
    dx2, dy2 = wv.decimate_minmax_np(x2, y2, 0.0, 1.0, 1000)
    assert len(dx2) == 2000
    max_gap = float(np.max(np.diff(dx2)))
    assert max_gap < 0.002, f"unexpected horizontal gap in decimated waveform: {max_gap}"
    assert float(np.min(dy2)) < -0.99 and float(np.max(dy2)) > 0.99

    # Regression: non-multiple count/max_buckets must never collapse tail samples into a flat shelf.
    for count, buckets in ((5066, 850), (2999, 1000)):
        xt = np.linspace(0.0, 25e-3, count, dtype=np.float64)
        yt = 5.0 * (1.0 - np.exp(-xt / 1e-3))
        dxt, dyt = wv.decimate_minmax_np(xt, yt, 0.0, 25e-3, buckets)
        assert len(dxt) <= buckets * 2
        # Tail bucket must sit within 1 bucket width of tstop, never ~16-33% behind.
        assert abs(float(dxt[-1]) - 25e-3) < (25e-3 / buckets) * 1.5
        assert abs(float(dyt[-1]) - float(yt[-1])) < 0.05


def test_fft_thd_ana04() -> None:
    n = 16384
    fs = 65536.0
    t = np.arange(n, dtype=np.float64) / fs
    y = np.sin(2.0 * math.pi * 1000.0 * t) + 0.05 * np.sin(2.0 * math.pi * 3000.0 * t)
    freqs, mag, f0, thd = wv.compute_fft_np(t, y, hann=True, max_harmonic=10)
    assert len(freqs) == len(mag)
    assert abs(f0 - 1000.0) <= 0.1, f"f0={f0}"
    assert abs(thd - 5.0) <= 0.05, f"thd={thd}"
    print(f"OK: ANA-04 Python FFT f0={f0:.4f} Hz, THD={thd:.4f}%")


def test_spectrum_max_decimation() -> None:
    freqs = np.linspace(0.0, 1000.0, 10000)
    vals = np.full(10000, -100.0)
    vals[5432] = -3.0
    df, dv = wv._decimate_spectrum_max(freqs, vals, 200)
    assert len(df) == 200
    assert float(np.max(dv)) == -3.0
    print("OK: peak-preserving spectrum decimation retains narrow spike")


def test_complex_ac_math_and_si_suffixes() -> None:
    f = np.logspace(1, 5, 50)
    h = 1.0 / (1.0 + 1j * (f / 1000.0))
    wf = wv.WaveformData(
        plot_name="ac",
        analog=[
            wv.AnalogTraceData("frequency", True, False, f),
            wv.AnalogTraceData("v(out)", False, True, np.real(h), np.imag(h)),
        ],
    )
    is_sc, mag_db = wv.eval_math_expr("dB20(abs(V(out)))", wf)
    assert not is_sc
    idx_1k = int(np.argmin(np.abs(f - 1000.0)))
    expected_db = 20.0 * math.log10(abs(h[idx_1k]))
    assert abs(float(mag_db[idx_1k]) - expected_db) < 1e-6

    is_sc, ph = wv.eval_math_expr("phase(V(out))", wf)
    assert not is_sc
    expected_ph = math.degrees(math.atan2(h[idx_1k].imag, h[idx_1k].real))
    assert abs(float(ph[idx_1k]) - expected_ph) < 1e-6

    is_sc, val = wv.eval_math_expr("2k + 500", wf)
    assert is_sc and abs(val - 2500.0) < 1e-9

    # Unsafe / non-math Python constructs must be rejected by the AST evaluator.
    for bad in ("().__class__.__base__.__subclasses__()", "__import__('os').system('echo hi')", "[x for x in (1,2)]"):
        try:
            wv.eval_math_expr(bad, wf)
            raise AssertionError(f"Unsafe expression should have been rejected: {bad}")
        except ValueError:
            pass
    print("OK: complex AC Bode expressions (dB20, phase), SI suffixes, and safe AST sandbox")


def test_digital_bus_grouping_and_radix() -> None:
    times = np.array([0.0, 1e-6, 2e-6], dtype=np.float64)
    # data = 0x5 -> 0xA -> 0xF (bits 0..3)
    tracks = [
        wv.DigitalTrackData("data[0]", times, np.array([1, 0, 1], dtype=np.uint8)),
        wv.DigitalTrackData("data[1]", times, np.array([0, 1, 1], dtype=np.uint8)),
        wv.DigitalTrackData("data[2]", times, np.array([1, 0, 1], dtype=np.uint8)),
        wv.DigitalTrackData("data[3]", times, np.array([0, 1, 1], dtype=np.uint8)),
        wv.DigitalTrackData("clk", times, np.array([0, 1, 0], dtype=np.uint8)),
    ]
    buses = wv.group_digital_buses(tracks)
    assert len(buses) == 1
    bname, members = buses[0]
    assert bname == "data"
    assert [b for b, _ in members] == [3, 2, 1, 0]
    assert wv.bus_value_at(members, 0.5e-6, "hex") == "0x5"
    assert wv.bus_value_at(members, 1.5e-6, "dec") == "10"
    assert wv.bus_value_at(members, 2.5e-6, "bin") == "0b1111"
    assert wv.bus_value_at(members, -1e-6, "hex") == "X"
    segs = wv._bus_segments(members, 0.0, 3e-6, "hex")
    assert [s[2] for s in segs] == ["0x5", "0xA", "0xF"]
    print("OK: digital bus grouping & hex/dec/bin radix decoding")


def test_gui_smoke() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    win = wv.WaveformAnalyzerWindow()
    t = np.linspace(0.0, 4e-6, 100)
    dt = np.array([0.0, 1e-6, 2e-6, 3e-6], dtype=np.float64)
    wf = wv.WaveformData(
        plot_name="tran",
        analog=[
            wv.AnalogTraceData("time", True, False, t),
            wv.AnalogTraceData("v(out)", False, False, np.sin(2 * math.pi * 250e3 * t)),
        ],
        digital=[
            wv.DigitalTrackData("bus_0", dt, np.array([1, 0, 1, 0], dtype=np.uint8)),
            wv.DigitalTrackData("bus_1", dt, np.array([0, 1, 1, 0], dtype=np.uint8)),
            wv.DigitalTrackData("clk", dt, np.array([0, 1, 0, 1], dtype=np.uint8)),
        ],
    )
    win.wf = wf
    win._populate_tree()
    win.canvas.set_waveform(wf)
    win._apply_mode_ui()
    assert win.prop_table.rowCount() >= 4  # transient analog stats
    assert not win.ac_tb_act_cb.isVisible()  # AC Plot hidden in Tran mode
    assert win.bus_tb_act_cb.isVisible()  # Bus Format shown when buses exist
    win.radix_combo.setCurrentText("bin")
    assert win.canvas.bus_radix == "bin"
    win.show()
    app.processEvents()
    stable_size = win.canvas.size()
    win._refresh_properties_panel()
    app.processEvents()
    assert win.canvas.size() == stable_size, f"canvas resized: {stable_size} -> {win.canvas.size()}"
    # Window menu restores closed dock panels
    win.math_dock.close()
    assert win.math_dock.isHidden()
    win._show_all_panels()
    app.processEvents()
    assert not win.math_dock.isHidden()

    win.close()
    app.processEvents()
    print("OK: WaveformAnalyzerWindow smoke test (Signal Properties, mode-adaptive UI, buses, radix)")


def test_moving_grid_ticks() -> None:
    # Linear nice ticks stay anchored in world coordinates as the window pans.
    t0 = wv._nice_ticks(0.0, 0.004, target=8)
    t1 = wv._nice_ticks(0.0002, 0.0042, target=8)
    assert 0.001 in t0 and 0.001 in t1
    app = QApplication.instance() or QApplication(sys.argv)
    canvas = wv.WaveformCanvas()
    canvas.resize(800, 400)
    canvas.x_min, canvas.x_max = 0.0, 0.004
    a_rect, _ = canvas._layout_rects()
    px0 = canvas._x_to_px(0.001, a_rect)
    canvas.x_min, canvas.x_max = 0.0002, 0.0042
    px1 = canvas._x_to_px(0.001, a_rect)
    assert px1 < px0, f"expected grid tick to move left on pan right: {px0} -> {px1}"
    maj, mn = wv._log_ticks(10.0, 1e4)
    assert 10.0 in maj and 100.0 in maj and 1000.0 in maj and 10000.0 in maj and len(mn) > 0
    print("OK: moving world-space grid ticks (linear & log)")


def test_search_snap_filter_formats_and_vectors() -> None:
    # Per-signal radix formats including signed and ASCII.
    assert wv.format_bus_value(0xFF, 8, "signed") == "-1"
    assert wv.format_bus_value(0x7F, 8, "signed") == "127"
    assert wv.format_bus_value(0x41, 8, "ascii") == "'A'"
    assert wv.format_bus_value(0x3F, 8, "hex") == "0x3F"
    assert wv.format_bus_value(0x0A, 4, "bin") == "0b1010"

    # Wildcard & regex signal filtering.
    assert wv.match_signal_filter("u_div.clk", "clk*", use_regex=False) is False
    assert wv.match_signal_filter("clk_out", "clk*", use_regex=False) is True
    assert wv.match_signal_filter("u_div.clk", "u_div.*", use_regex=False) is True
    assert wv.match_signal_filter("u_div_clk", "u_div.*", use_regex=False) is False
    assert wv.match_signal_filter("u_div_clk", "u_div.*", use_regex=True) is True
    assert wv.match_signal_filter("clk", "[invalid", use_regex=True) is False

    # Edge search, bus value search, bit reversal & cursor snapping.
    ts = np.array([0.0, 1e-6, 2e-6, 3e-6, 4e-6], dtype=np.float64)
    wf = wv.WaveformData(
        plot_name="tran",
        analog=[wv.AnalogTraceData("time", True, False, np.linspace(0.0, 5e-6, 51)),
                wv.AnalogTraceData("v(sig)", False, False, np.sin(2 * math.pi * 250e3 * np.linspace(0.0, 5e-6, 51)))],
        digital=[
            wv.DigitalTrackData("u_div.clk", ts, np.array([0, 1, 0, 1, 0], dtype=np.uint8)),
            wv.DigitalTrackData("u_div.b[0]", ts, np.array([1, 0, 1, 0, 1], dtype=np.uint8)),
            wv.DigitalTrackData("u_div.b[1]", ts, np.array([0, 1, 1, 0, 0], dtype=np.uint8)),
            wv.DigitalTrackData("u_div.b[2]", ts, np.array([0, 0, 1, 1, 0], dtype=np.uint8)),
            wv.DigitalTrackData("u_div.b[3]", ts, np.array([0, 0, 0, 1, 1], dtype=np.uint8)),
        ],
    )
    entries = wv._build_default_entries(wf)
    assert len(entries) == 2 and entries[1].kind == "group" and entries[1].name == "u_div"
    clk_e = next(e for e in entries[1].children if e.name == "u_div.clk")
    bus_e = next(e for e in entries[1].children if e.kind == "bus")
    assert wv.find_edge_time(clk_e, wf, 0.0, "next", "rising") == 1e-6
    assert wv.find_edge_time(clk_e, wf, 1.5e-6, "next", "falling") == 2e-6
    assert wv.find_edge_time(clk_e, wf, 3.5e-6, "prev", "rising") == 3e-6

    # At t=0: b=0b0001=0x1, t=1u: 0x2, t=2u: 0x7, t=3u: 0xC, t=4u: 0x9
    assert wv.find_bus_value_time(bus_e, wf, "0xC", 0.0, "next") == 3e-6
    assert wv.find_bus_value_time(bus_e, wf, "7", 4.5e-6, "prev") == 2e-6
    # Reverse MSB<->LSB: 0b0001 -> 0b1000 (0x8)
    pairs_n = wv.bus_member_pairs(bus_e, wf)
    assert wv.bus_value_at(pairs_n, 0.5e-6, "hex") == "0x1"
    bus_e.members = list(reversed(bus_e.members))
    bus_e.reversed = True
    pairs_r = wv.bus_member_pairs(bus_e, wf)
    assert wv.bus_value_at(pairs_r, 0.5e-6, "hex") == "0x8"

    snapped = wv.snap_time_to_edge(1.03e-6, wf.digital, 0.0, 5e-6, 500.0, px_tol=12.0)
    assert snapped == 1e-6
    unsnapped = wv.snap_time_to_edge(1.5e-6, wf.digital, 0.0, 5e-6, 500.0, px_tol=12.0)
    assert unsnapped == 1.5e-6
    print("OK: edge/value search, radix formats, filter, hierarchy, reverse, cursor snap")


def test_sessions_markers_zoom_history() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    win = wv.WaveformAnalyzerWindow()
    t = np.linspace(0.0, 4e-6, 100)
    dt = np.array([0.0, 1e-6, 2e-6, 3e-6], dtype=np.float64)
    wf = wv.WaveformData(
        plot_name="tran",
        analog=[wv.AnalogTraceData("time", True, False, t),
                wv.AnalogTraceData("v(out)", False, False, np.sin(2 * math.pi * 250e3 * t))],
        digital=[
            wv.DigitalTrackData("data[0]", dt, np.array([1, 0, 1, 0], dtype=np.uint8)),
            wv.DigitalTrackData("data[1]", dt, np.array([0, 1, 1, 0], dtype=np.uint8)),
            wv.DigitalTrackData("clk", dt, np.array([0, 1, 0, 1], dtype=np.uint8)),
        ],
    )
    win.wf = wf
    win._populate_tree()
    win.canvas.set_waveform(wf)

    # Zoom history undo/redo.
    x0_orig, x1_orig = win.canvas.x_min, win.canvas.x_max
    win.canvas._push_zoom_state()
    win.canvas.x_min, win.canvas.x_max = 1e-6, 2e-6
    win.canvas.zoom_undo()
    assert abs(win.canvas.x_min - x0_orig) < 1e-12 and abs(win.canvas.x_max - x1_orig) < 1e-12
    win.canvas.zoom_redo()
    assert abs(win.canvas.x_min - 1e-6) < 1e-12 and abs(win.canvas.x_max - 2e-6) < 1e-12

    # Dividers, groups, point & line markers, custom bus, and per-signal radix persist through JSON session.
    win.entries.append(wv.WaveEntry(kind="divider", name="Timing"))
    win.entries.append(wv.WaveEntry(kind="bus", name="custom_b", members=["clk", "data[0]"], custom=True, radix="bin"))
    win.canvas.add_point_marker(1e-6, 0.5, trace="v(out)", note="Peak")
    win.canvas.add_line_marker("v", 2e-6, note="Start")
    win.canvas.add_line_marker("h", 0.25, note="Thresh")
    win._refresh_marker_ui()
    assert win.marker_list.count() == 3
    sess = win.export_session_dict()

    win2 = wv.WaveformAnalyzerWindow()
    win2.wf = wf
    win2.apply_session_dict(sess)
    assert abs(win2.canvas.x_min - 1e-6) < 1e-12 and abs(win2.canvas.x_max - 2e-6) < 1e-12
    assert len(win2.canvas.point_markers) == 1 and win2.canvas.point_markers[0]["note"] == "Peak"
    assert len(win2.canvas.line_markers) == 2
    assert any(e.kind == "divider" and e.name == "Timing" for e in win2.entries)
    assert any(e.kind == "bus" and e.custom and e.name == "custom_b" and e.radix == "bin" for e in win2.entries)

    # User-labeled signals appear first; unlabeled signals grouped under 'Others'.
    wf_lbl = wv.WaveformData(
        plot_name="tran",
        analog=[
            wv.AnalogTraceData("time", True, False, t),
            wv.AnalogTraceData("v(n1)", False, False, t),
            wv.AnalogTraceData("v(vout)", False, False, t),
        ],
        user_labels={"vout"},
    )
    entries_lbl = wv._build_default_entries(wf_lbl)
    assert entries_lbl[0].name == "v(vout)"
    assert entries_lbl[-1].kind == "group" and entries_lbl[-1].name == "Others"
    assert entries_lbl[-1].children[0].name == "v(n1)"

    # OP mode switches to DC Operating Point table tab and hides AC Plot dropdown.
    wf_op = wv.WaveformData(
        plot_name="Operating Point",
        analog=[wv.AnalogTraceData("v(vout)", False, False, np.array([2.5]))],
        analysis_mode="op",
    )
    win2.wf = wf_op
    win2.entries = wv._build_default_entries(wf_op)
    win2.canvas.set_waveform(wf_op, keep_view=False)
    win2._apply_mode_ui()
    assert win2.tabs.currentWidget() is win2.op_tab
    assert win2.op_table.rowCount() == 1
    assert not win2.ac_tb_act_cb.isVisible()

    # Window menu restores closed dock panels
    win.math_dock.close()
    assert win.math_dock.isHidden()
    win._show_all_panels()
    app.processEvents()
    assert not win.math_dock.isHidden()

    win.close()
    win2.close()
    app.processEvents()
    print("OK: zoom history, point/line markers, labeled-first/Others, OP table, dividers, custom buses & session round-trip")


def test_wheel_navigation_and_scrollbars() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    win = wv.WaveformAnalyzerWindow()
    win.resize(1280, 760)
    t = np.linspace(-1e-3, 3e-3, 400)
    dt = np.array([-1e-3, 0.0, 1e-3, 2e-3], dtype=np.float64)
    wf = wv.WaveformData(
        plot_name="tran",
        analog=[
            wv.AnalogTraceData("time", True, False, t),
            wv.AnalogTraceData("v(out)", False, False, 2.0 * np.sin(2 * math.pi * 500.0 * t)),
        ],
        digital=[
            wv.DigitalTrackData("data[0]", dt, np.array([0, 1, 0, 1], dtype=np.uint8)),
            wv.DigitalTrackData("data[1]", dt, np.array([0, 0, 1, 1], dtype=np.uint8)),
            wv.DigitalTrackData("clk", dt, np.array([0, 1, 0, 1], dtype=np.uint8)),
        ],
    )
    win.wf = wf
    win._populate_tree()
    win.canvas.set_waveform(wf)
    win.show()
    app.processEvents()

    def make_wheel(dx: int, dy: int, mods: Qt.KeyboardModifier) -> QWheelEvent:
        a_rect, _ = win.canvas._layout_rects()
        pos = QPointF(a_rect.center())
        return QWheelEvent(
            pos,
            pos,
            QPoint(0, 0),
            QPoint(dx, dy),
            Qt.MouseButton.NoButton,
            mods,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )

    x0, x1 = win.canvas.x_min, win.canvas.x_max
    y0, y1 = win.canvas.y_min, win.canvas.y_max
    assert not win.h_scroll.isEnabled() and not win.v_scroll.isEnabled()

    # Plain scroll zooms X only
    win.canvas.wheelEvent(make_wheel(0, 120, Qt.KeyboardModifier.NoModifier))
    assert (win.canvas.x_max - win.canvas.x_min) < (x1 - x0)
    assert abs((win.canvas.y_max - win.canvas.y_min) - (y1 - y0)) < 1e-12
    assert win.h_scroll.isEnabled()

    # Alt + scroll changes vertical grid size (zooms Y), including Qt X-axis swap
    cur_xspan = win.canvas.x_max - win.canvas.x_min
    cur_yspan = win.canvas.y_max - win.canvas.y_min
    win.canvas.wheelEvent(make_wheel(0, 120, Qt.KeyboardModifier.AltModifier))
    assert abs((win.canvas.x_max - win.canvas.x_min) - cur_xspan) < 1e-12
    assert (win.canvas.y_max - win.canvas.y_min) < cur_yspan
    assert win.v_scroll.isEnabled()

    yspan_after_y = win.canvas.y_max - win.canvas.y_min
    win.canvas.wheelEvent(make_wheel(-120, 0, Qt.KeyboardModifier.AltModifier))
    assert (win.canvas.y_max - win.canvas.y_min) > yspan_after_y

    # Shift + scroll pans horizontally without changing span
    cur_x0, cur_x1 = win.canvas.x_min, win.canvas.x_max
    cur_xspan = cur_x1 - cur_x0
    win.canvas.wheelEvent(make_wheel(0, -120, Qt.KeyboardModifier.ShiftModifier))
    assert win.canvas.x_min > cur_x0
    assert abs((win.canvas.x_max - win.canvas.x_min) - cur_xspan) < 1e-12
    cur_x0 = win.canvas.x_min
    win.canvas.wheelEvent(make_wheel(120, 0, Qt.KeyboardModifier.ShiftModifier))
    assert win.canvas.x_min < cur_x0

    # Ctrl + scroll pans vertically without changing span
    cur_y0, cur_y1 = win.canvas.y_min, win.canvas.y_max
    cur_yspan = cur_y1 - cur_y0
    win.canvas.wheelEvent(make_wheel(0, 120, Qt.KeyboardModifier.ControlModifier))
    assert win.canvas.y_min > cur_y0
    assert abs((win.canvas.y_max - win.canvas.y_min) - cur_yspan) < 1e-12

    # Horizontal & vertical scrollbars move view smoothly
    win.h_scroll.setValue(win.h_scroll.maximum())
    assert abs(win.canvas.x_max - float(t[-1])) < 1e-5
    win.v_scroll.setValue(0)
    _, _, fy0, fy1 = win.canvas.full_bounds()
    assert abs(win.canvas.y_max - max(fy1, win.canvas.y_max)) < 1e-5

    # Signals tab inline style combo & color swatch controls
    assert win.trace_tree.columnCount() == 3
    analog_item = win.trace_tree.topLevelItem(0)
    style_cb = win.trace_tree.itemWidget(analog_item, 1)
    assert isinstance(style_cb, QComboBox)
    idx_step = style_cb.findData("step")
    assert idx_step >= 0
    style_cb.setCurrentIndex(idx_step)
    assert win.entries[0].radix == "step"
    swatch_wrap = win.trace_tree.itemWidget(analog_item, 2)
    assert swatch_wrap is not None and swatch_wrap.findChild(QPushButton) is not None

    # All / None quick visibility toggle
    win._set_all_visible(False)
    assert all(not e.visible for e in wv._iter_leaves(win.entries))
    win._set_all_visible(True)
    assert all(e.visible for e in wv._iter_leaves(win.entries))

    # Trace highlighting via Signals tab selection and clickable legend chips
    win.grab()  # populate _legend_hits via paintEvent
    assert len(win.canvas._legend_hits) == 1
    chip_rect, chip_entry = win.canvas._legend_hits[0]
    click_ev = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        chip_rect.center(),
        chip_rect.center(),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win.canvas.mousePressEvent(click_ev)
    assert win.canvas.highlighted_entry is chip_entry
    assert len(win.trace_tree.selectedItems()) == 1
    assert win._entry_for_item(win.trace_tree.selectedItems()[0]) is chip_entry
    # Clicking same legend chip again clears highlight & tree selection
    win.canvas.mousePressEvent(click_ev)
    assert win.canvas.highlighted_entry is None
    assert len(win.trace_tree.selectedItems()) == 0
    # Clicking a row in Signals tab highlights that trace on canvas
    win.trace_tree.clearSelection()
    bus_item = win.trace_tree.topLevelItem(1)
    bus_item.setSelected(True)
    assert win.canvas.highlighted_entry is win._entry_for_item(bus_item)

    # Window menu restores closed dock panels
    win.math_dock.close()
    assert win.math_dock.isHidden()
    win._show_all_panels()
    app.processEvents()
    assert not win.math_dock.isHidden()

    win.close()
    app.processEvents()
    print("OK: wheel zoom/pan (Alt/Shift/Ctrl), scrollbars, and Signals tab controls")


if __name__ == "__main__":
    test_decimate_minmax_mix04()
    test_fft_thd_ana04()
    test_spectrum_max_decimation()
    test_complex_ac_math_and_si_suffixes()
    test_digital_bus_grouping_and_radix()
    test_gui_smoke()
    test_moving_grid_ticks()
    test_search_snap_filter_formats_and_vectors()
    test_sessions_markers_zoom_history()
    test_wheel_navigation_and_scrollbars()
    print("ALL PHASE 3 CHECKS PASSED")

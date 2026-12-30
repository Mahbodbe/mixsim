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

from PyQt6.QtWidgets import QApplication  # noqa: E402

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
    assert win.cursor_table.rowCount() == 3  # 1 analog + 1 bus + 1 clk
    win.radix_combo.setCurrentText("bin")
    assert win.canvas.bus_radix == "bin"
    win.show()
    app.processEvents()
    stable_size = win.canvas.size()
    stable_lbl_h = win.cursor_lbl.height()
    for ta, tb in ((0.0, 4e-6), (1.2345e-6, 1.2345e-6), (1.1e-6, 3.9876e-6)):
        win._update_cursor_table(ta, tb)
        app.processEvents()
        assert win.canvas.size() == stable_size, f"canvas resized: {stable_size} -> {win.canvas.size()}"
        assert win.cursor_lbl.height() == stable_lbl_h, f"cursor_lbl height changed: {stable_lbl_h} -> {win.cursor_lbl.height()}"
    win.close()
    app.processEvents()
    print("OK: WaveformAnalyzerWindow smoke test (buses, radix, cursor table)")


if __name__ == "__main__":
    test_decimate_minmax_mix04()
    test_fft_thd_ana04()
    test_spectrum_max_decimation()
    test_complex_ac_math_and_si_suffixes()
    test_digital_bus_grouping_and_radix()
    test_gui_smoke()
    print("ALL PHASE 3 CHECKS PASSED")

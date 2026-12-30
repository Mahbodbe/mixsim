"""Automated verification for Phase 4 Schematic Editor (NET-02, routing, E2E F7 pipeline)."""

from __future__ import annotations

import copy
import math
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

from PyQt6.QtGui import QUndoStack  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import schematic_editor as se  # noqa: E402
from waveform_viewer import load_mxsw  # noqa: E402

CLI = ROOT / "build" / ("mixsim-cli.exe" if sys.platform == "win32" else "mixsim-cli")


def _cli_env() -> dict[str, str]:
    env = dict(os.environ)
    if sys.platform == "win32":
        parts = [
            p for p in ("C:/tools/msys64/mingw64/bin", "D:/Program-Files/verilator/oss-cad-suite/bin")
            if Path(p).is_dir()
        ]
        if parts:
            env["PATH"] = ";".join(parts) + ";" + env.get("PATH", "")
        scripts = Path("C:/tools/msys64/mingw64/share/ngspice/scripts")
        if scripts.is_dir() and "SPICE_SCRIPTS" not in env:
            env["SPICE_SCRIPTS"] = str(scripts)
    return env


def test_geometry_and_junctions() -> None:
    p = se.PinDef("2", "b", (40, 0))
    for rot, expected in [(0, (140, 50)), (90, (100, 90)), (180, (60, 50)), (270, (100, 10))]:
        c = se.ComponentDef("R1", "R", "1k", position=(100, 50), rotation_deg=rot)
        assert c.pin_world_pos(p) == expected, f"rot={rot}: {c.pin_world_pos(p)} != {expected}"
    cm = se.ComponentDef("R1", "R", "1k", position=(100, 50), rotation_deg=90, mirrored=True)
    assert cm.pin_world_pos(p) == (100, 10)

    # Manhattan routing
    assert se.manhattan_segments((0, 0), (0, 0)) == []
    assert se.manhattan_segments((0, 0), (40, 0)) == [((0, 0), (40, 0))]
    assert se.manhattan_segments((0, 0), (40, 30), True) == [((0, 0), (40, 0)), ((40, 0), (40, 30))]
    assert se.manhattan_segments((0, 0), (40, 30), False) == [((0, 0), (0, 30)), ((0, 30), (40, 30))]

    # Bare crossing has NO junction dot; T-junction DOES.
    doc = se.SchematicDoc(components=[], wires=[
        se.WireDef("w1", (0, 50), (100, 50)),
        se.WireDef("w2", (50, 0), (50, 100)),
    ])
    assert se.find_junction_points(doc) == []

    doc.wires.append(se.WireDef("w3", (20, 50), (20, 90)))
    assert (20, 50) in se.find_junction_points(doc)
    print("OK: geometry, pin transforms, Manhattan routing, junction dots")


def test_net02_undo_redo_determinism() -> None:
    rng = random.Random(42)
    doc = se.make_rc_example()
    initial_json = doc.to_json_string()
    stack = QUndoStack()
    noop = lambda: None  # noqa: E731

    mutations = 0
    for _ in range(100):
        choice = rng.choice(["add_comp", "move", "rotate", "add_wire", "edit_comp", "edit_wire", "delete"])
        if choice == "add_comp":
            sym = rng.choice(["R", "C", "L", "D"])
            c = se.ComponentDef(
                id=doc.next_comp_id(sym),
                symbol_id=sym,
                value=str(rng.randint(1, 999)) + "k",
                position=(rng.randint(0, 20) * 10, rng.randint(0, 20) * 10),
                rotation_deg=rng.choice([0, 90, 180, 270]),
            )
            stack.push(se.AddComponentCommand(doc, c, noop))
            mutations += 1
        elif choice == "move" and doc.components:
            c = rng.choice(doc.components)
            new_pos = (rng.randint(-10, 30) * 10, rng.randint(-10, 30) * 10)
            stack.push(se.MoveComponentsCommand(doc, [(c.id, c.position, new_pos)], noop))
            mutations += 1
        elif choice == "rotate" and doc.components:
            c = rng.choice(doc.components)
            stack.push(se.RotateComponentCommand(doc, [c.id], rng.choice([90, 180, 270]), noop))
            mutations += 1
        elif choice == "add_wire":
            a = (rng.randint(0, 20) * 10, rng.randint(0, 20) * 10)
            b = (rng.randint(0, 20) * 10, rng.randint(0, 20) * 10)
            segs = se.manhattan_segments(a, b, rng.choice([True, False]))
            if not segs:
                segs = [((0, 0), (10, 0))]
            ws = [se.WireDef(f"wr{mutations}_{i}", s[0], s[1]) for i, s in enumerate(segs)]
            stack.push(se.AddWiresCommand(doc, ws, noop))
            mutations += 1
        elif choice == "edit_comp" and doc.components:
            c = rng.choice(doc.components)
            nc = copy.deepcopy(c)
            nc.value = f"{rng.randint(1, 500)}u"
            nc.params["k"] = str(rng.randint(0, 9))
            stack.push(se.EditComponentCommand(doc, c.id, nc, noop))
            mutations += 1
        elif choice == "edit_wire" and doc.wires:
            w = rng.choice(doc.wires)
            stack.push(se.EditWireLabelCommand(doc, w.id, f"n{rng.randint(1, 9)}", noop))
            mutations += 1
        elif choice == "delete" and (doc.components or doc.wires):
            cids = {rng.choice(doc.components).id} if doc.components and rng.random() < 0.5 else set()
            wids = {rng.choice(doc.wires).id} if doc.wires and not cids else set()
            stack.push(se.DeleteItemsCommand(doc, cids, wids, noop))
            mutations += 1

    assert mutations == 100
    mutated_json = doc.to_json_string()

    for _ in range(100):
        stack.undo()
    assert doc.to_json_string() == initial_json, "NET-02 FAILED: undo did not restore byte-for-byte initial JSON"

    for _ in range(100):
        stack.redo()
    assert doc.to_json_string() == mutated_json, "NET-02 FAILED: redo did not restore byte-for-byte mutated JSON"
    print("OK: NET-02 (100 random mutations -> 100 undos -> 100 redos byte-for-byte identical)")


def test_e2e_schematic_cli_and_error_reporting() -> None:
    assert CLI.exists(), f"Missing {CLI}"
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        # 1. Valid RC example -> ANA-01 precision check
        rc_doc = se.make_rc_example()
        sch_path = td_path / "rc.json"
        out_bin = td_path / "rc.bin"
        sch_path.write_text(rc_doc.to_json_string(), encoding="utf-8")

        proc = subprocess.run(
            [str(CLI), "--schematic", str(sch_path), "--work-dir", str(td_path), "--out", str(out_bin)],
            capture_output=True, text=True, env=_cli_env(), timeout=60,
        )
        assert proc.returncode == 0, f"CLI failed:\n{proc.stdout}\n{proc.stderr}"
        assert out_bin.exists()
        wf = load_mxsw(out_bin)
        vout = wf.find_analog("v(vout)")
        assert wf.scale is not None and vout is not None
        v_tau = float(np.interp(1e-3, wf.scale.real, vout.real))
        expected = 5.0 * (1.0 - math.exp(-1.0))
        rel_err = abs(v_tau - expected) / expected
        assert rel_err < 0.001, f"ANA-01 err={rel_err:.5f} (v_tau={v_tau}, exp={expected})"
        print(f"OK: E2E F7 RC schematic ANA-01 v_tau={v_tau:.5f}V (err={rel_err*100:.4f}%)")

        # 2. Floating pin (NET-01) -> structured diagnostic pointing to component
        bad_doc = se.make_rc_example()
        bad_doc.wires = [w for w in bad_doc.wires if w.id != "w4"]
        bad_path = td_path / "bad.json"
        bad_path.write_text(bad_doc.to_json_string(), encoding="utf-8")
        proc2 = subprocess.run(
            [str(CLI), "--schematic", str(bad_path), "--compile-only"],
            capture_output=True, text=True, env=_cli_env(), timeout=30,
        )
        assert proc2.returncode != 0
        assert "FLOATING_PIN" in proc2.stderr and "comp=" in proc2.stderr, proc2.stderr
        print("OK: NET-01 floating pin reports structured comp= diagnostic")


def test_gui_smoke() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    win = se.SchematicEditorWindow()
    assert len(win.doc.components) == 4
    assert len(win.doc.wires) == 7
    assert (60, 120) in se.find_junction_points(win.doc)
    win.scene.set_error_components({"R1"})
    win.scene.set_mode("wire")
    win.scene.set_mode("select")

    # Phase 5.2: Smart Error Console parsing + click-to-highlight
    sample_log = (
        "[ERROR] [FLOATING_PIN] comp=R1 pin=2 net=n1 msg=Floating pin '2' on component 'R1'\n"
        "[convergence] Retrying with preset 'gear'\n"
        "doAnalyses: TRAN: Timestep too small; trouble with C1-instance\n"
    )
    issues = se.parse_console_diagnostics(sample_log, win.doc)
    assert len(issues) == 3, f"expected 3 issues, got {len(issues)}: {issues}"
    assert issues[0].comp_ids == ["R1"] and issues[0].hint
    assert issues[1].code == "CONVERGENCE"
    assert issues[2].comp_ids == ["C1"] and "Gear" in issues[2].hint
    win._populate_issues(issues)
    assert win.error_list.count() == 3
    win._on_issue_clicked(win.error_list.item(2))
    assert win.scene.error_comp_ids == {"C1"}
    win._clear_error_highlights()
    assert win.scene.error_comp_ids == set()
    win.close()
    app.processEvents()
    print("OK: SchematicEditorWindow & Smart Error Console smoke test")


def test_phase5_cli_presets() -> None:
    assert CLI.exists(), f"Missing {CLI}"
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        rc_doc = se.make_rc_example()
        sch_path = td_path / "rc.json"
        sch_path.write_text(rc_doc.to_json_string(), encoding="utf-8")

        proc = subprocess.run(
            [str(CLI), "--schematic", str(sch_path), "--preset", "gear", "--work-dir", str(td_path)],
            capture_output=True, text=True, env=_cli_env(), timeout=60,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "preset=gear" in proc.stdout and "attempts=1" in proc.stdout, proc.stdout

        proc_bad = subprocess.run(
            [str(CLI), "--schematic", str(sch_path), "--preset", "invalid_preset", "--work-dir", str(td_path)],
            capture_output=True, text=True, env=_cli_env(), timeout=30,
        )
        assert proc_bad.returncode != 0
        assert "Unknown convergence preset" in proc_bad.stderr, proc_bad.stderr
        print("OK: Phase 5.1 CLI --preset gear / invalid preset handling")


def test_phase4_symbols_mirror_setup_and_mixed_example() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    win = se.SchematicEditorWindow()
    sym_ids = {s.id for s in win.doc.symbols}
    for req in ("R", "C", "L", "V", "I", "D", "Q", "M", "S", "E", "GND", "CLK", "VERILOG"):
        assert req in sym_ids, f"Missing symbol {req}"

    # MirrorComponentCommand determinism
    before = win.doc.to_json_string()
    win.undo_stack.push(se.MirrorComponentCommand(win.doc, ["R1"], win.scene.rebuild))
    assert next(c for c in win.doc.components if c.id == "R1").mirrored is True
    win.undo_stack.undo()
    assert win.doc.to_json_string() == before

    # EditDocSettingsCommand handles analysis, VAR, and default_bridge byte-for-byte
    before2 = win.doc.to_json_string()
    win.s_analysis_combo.setCurrentText("ac")
    win.s_ac_pts.setText("100")
    win.s_ac_fstart.setText("10")
    win.s_ac_fstop.setText("1e6")
    win.s_vars_tbl.insertRow(0)
    from PyQt6.QtWidgets import QTableWidgetItem
    win.s_vars_tbl.setItem(0, 0, QTableWidgetItem("R_load"))
    win.s_vars_tbl.setItem(0, 1, QTableWidgetItem("1000"))
    win.s_brg_vil.setText("1.2")
    win.s_brg_rout.setText("75")
    win._apply_sim_setup()
    assert any(d.type == "ac" and d.points == 100 for d in win.doc.directives)
    assert any(d.type == "var" and d.var_name == "R_load" and d.var_value == 1000.0 for d in win.doc.directives)
    assert win.doc.default_bridge["vil"] == 1.2 and win.doc.default_bridge["r_out"] == 75.0
    win.undo_stack.undo()
    assert win.doc.to_json_string() == before2
    win.close()
    app.processEvents()

    # Mixed-signal example compiles & simulates end-to-end with auto-injected D2A bridge
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        mix_doc = se.make_mixed_signal_example()
        sch_path = td_path / "mix.json"
        out_bin = td_path / "mix.bin"
        sch_path.write_text(mix_doc.to_json_string(), encoding="utf-8")
        proc = subprocess.run(
            [str(CLI), "--schematic", str(sch_path), "--work-dir", str(td_path), "--out", str(out_bin)],
            capture_output=True, text=True, env=_cli_env(), timeout=60,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "1 bridges" in proc.stdout, proc.stdout
        assert out_bin.exists()
    print("OK: Phase 4 symbols (Q/M/S/E), mirror, setup/VAR/bridge undo, mixed-signal E2E")


if __name__ == "__main__":
    test_geometry_and_junctions()
    test_net02_undo_redo_determinism()
    test_e2e_schematic_cli_and_error_reporting()
    test_phase5_cli_presets()
    test_gui_smoke()
    test_phase4_symbols_mirror_setup_and_mixed_example()
    print("ALL PHASE 4 & 5 CHECKS PASSED")

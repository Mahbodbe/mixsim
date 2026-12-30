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


def test_editor_bug_fixes() -> None:
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    app = QApplication.instance() or QApplication(sys.argv)

    # Mixed-signal example components must not overlap at identical positions.
    mix = se.make_mixed_signal_example()
    positions = [c.position for c in mix.components]
    assert len(positions) == len(set(positions)), f"overlapping components: {positions}"

    win = se.SchematicEditorWindow()
    # Select mode clicking directly on a pin must NOT hijack into wire mode.
    r1 = next(c for c in win.doc.components if c.id == "R1")
    pin_pos = r1.pin_world_pos(win.doc.effective_pins(r1)[0])
    view_pt = QPointF(win.view.mapFromScene(QPointF(*pin_pos)))
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress, view_pt, view_pt, Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease, view_pt, view_pt, Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(win.view.viewport(), press)
    QApplication.sendEvent(win.view.viewport(), release)
    assert win.scene.mode == "select", f"pin click hijacked mode to {win.scene.mode}"

    # Duplicate / reversed wire segments must be skipped.
    wire_count = len(win.doc.wires)
    win.scene.set_mode("wire")
    win.scene.wire_start = (140, 0)
    win.scene._commit_wire_to((100, 0), terminate=True)  # reverses existing w3
    assert len(win.doc.wires) == wire_count, "duplicate reversed wire was added"

    # Place mode shows real ghost preview, rotates/mirrors, clears on select mode.
    win.scene.set_mode("place", "R")
    assert win.scene._ghost_item is not None and win.scene._ghost_item.symbol_id == "R"
    win.scene.rotate_selection_or_preview(90)
    win.scene.mirror_selection_or_preview()
    assert win.scene._ghost_item.rotation_deg == 90 and win.scene._ghost_item.mirrored is True
    win.scene.set_mode("select")
    assert win.scene._ghost_item is None and not win.sym_list.selectedItems()

    # Bounds contain labels for both ComponentItem and WireItem.
    comp_it = win.scene._comp_items["R1"]
    assert comp_it.boundingRect().contains(comp_it._label_rect)
    wire_it = win.scene._wire_items["w3"]
    assert wire_it.boundingRect().contains(wire_it._label_rect)

    # Renaming component preserves selection on both redo and undo, and toggles dirty marker.
    assert win.undo_stack.isClean() and not win.windowTitle().endswith("*")
    win.scene.clearSelection()
    comp_it.setSelected(True)
    win.c_id_edit.setText("R_load")
    win._apply_component()
    assert not win.undo_stack.isClean() and win.windowTitle().endswith("*")
    sel_after_rename = [it.comp.id for it in win.scene.selectedItems() if isinstance(it, se.ComponentItem)]
    assert sel_after_rename == ["R_load"], sel_after_rename
    win.undo_stack.undo()
    sel_after_undo = [it.comp.id for it in win.scene.selectedItems() if isinstance(it, se.ComponentItem)]
    assert sel_after_undo == ["R1"], sel_after_undo
    assert win.undo_stack.isClean() and not win.windowTitle().endswith("*")

    # Right-drag pans without cancelling wire mode; short right-click cancels; middle-drag does not pan.
    win.scene.set_mode("wire")
    sx0 = win.view.horizontalScrollBar().value()
    sy0 = win.view.verticalScrollBar().value()
    p0, p1 = QPointF(100, 100), QPointF(140, 125)
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, p1, p1, Qt.MouseButton.NoButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, p1, p1, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert win.view.horizontalScrollBar().value() < sx0 and win.view.verticalScrollBar().value() < sy0
    assert win.scene.mode == "wire"

    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p1, p1, Qt.MouseButton.RightButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, p1, p1, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert win.scene.mode == "select"

    sx1, sy1 = win.view.horizontalScrollBar().value(), win.view.verticalScrollBar().value()
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.MiddleButton, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, p1, p1, Qt.MouseButton.NoButton, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, p1, p1, Qt.MouseButton.MiddleButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert win.view.horizontalScrollBar().value() == sx1 and win.view.verticalScrollBar().value() == sy1

    win.close()
    app.processEvents()
    print("OK: schematic editor bug-fix regressions")


def test_workspace_and_project_management() -> None:
    import workspace as ws_mod
    app = QApplication.instance() or QApplication(sys.argv)

    with tempfile.TemporaryDirectory() as td:
        parent = Path(td)
        rc_json = se.make_rc_example().to_json_string()
        ws = ws_mod.create_workspace(parent, "demo_proj", rc_json)
        assert ws.manifest_path.is_file()
        assert (ws.schematics_dir / "main.json").is_file()
        assert ws.rtl_dir.is_dir() and ws.sim_dir.is_dir()

        # Invalid / traversal names must fail.
        for bad_name in ("", "..", "a/b", "a:b"):
            try:
                ws.create_schematic(bad_name, rc_json)
                raise AssertionError(f"Expected ValueError for {bad_name!r}")
            except ValueError:
                pass

        # Create/import/rename/delete + portable path.
        v_path = ws.create_verilog("clk_div")
        assert v_path.is_file() and "module clk_div" in v_path.read_text(encoding="utf-8")
        assert ws.portable_path(v_path, ws.schematics_dir) == "../rtl/clk_div.v"

        ext_v = parent / "helper.sv"
        ext_v.write_text("module helper; endmodule\n", encoding="utf-8")
        imp_v = ws.import_file(ext_v)
        assert imp_v == ws.rtl_dir / "helper.sv" and imp_v.is_file()

        sub = ws.create_schematic("filter", rc_json)
        assert ws.active_schematic == "schematics/filter.json"
        renamed = ws.rename_file(sub, "lpf")
        assert renamed.name == "lpf.json" and ws.active_schematic == "schematics/lpf.json"

        # Open workspace inside SchematicEditorWindow & verify tree + persistence.
        win = se.SchematicEditorWindow(ws.root)
        assert win.workspace is not None and win.workspace.name == "demo_proj"
        assert win.current_path is not None and win.current_path.name == "lpf.json"
        assert "[demo_proj]" in win.windowTitle()
        assert win.proj_tree.topLevelItemCount() == 3
        assert win.proj_tree.topLevelItem(0).childCount() == 2  # main.json, lpf.json
        assert win.proj_tree.topLevelItem(1).childCount() == 2  # clk_div.v, helper.sv

        # Delete active schematic -> falls back cleanly to remaining main.json.
        ws.delete_file(renamed)
        assert ws.active_schematic == "schematics/main.json"
        win._refresh_project_tree()
        assert win.proj_tree.topLevelItem(0).childCount() == 1

        # Re-open from manifest path directly.
        ws2 = ws_mod.open_workspace(ws.manifest_path)
        assert ws2.name == "demo_proj" and ws2.active_schematic == "schematics/main.json"

        # Init existing plain folder as workspace without losing files.
        plain = parent / "plain_dir"
        plain.mkdir()
        (plain / "schematics").mkdir()
        (plain / "schematics" / "existing.json").write_text(rc_json, encoding="utf-8")
        ws3 = ws_mod.init_workspace(plain)
        assert ws3.active_schematic == "schematics/existing.json"

        win.close()
        app.processEvents()
    print("OK: workspace creation, project CRUD, tree UI, portable paths")


def test_inspector_wire_drag_and_quit_guard() -> None:
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    app = QApplication.instance() or QApplication(sys.argv)

    # 1. Source value parse/format round-trip without exposing raw ngspice syntax.
    mode, fields = se.parse_source_value("PULSE(0 5 0 1n 1n 10m 20m)")
    assert mode == "Pulse" and fields["v2"] == "5" and fields["per"] == "20m"
    assert se.format_source_value(mode, fields) == "PULSE(0 5 0 1n 1n 10m 20m)"
    assert se.parse_source_value("sin(0, 2.5, 1k)") == (
        "Sine", {"vo": "0", "va": "2.5", "freq": "1k", "td": "", "theta": ""}
    )
    assert se.format_source_value("Sine", {"vo": "0", "va": "2.5", "freq": "1k", "td": "", "theta": ""}) == "SIN(0 2.5 1k)"
    assert se.parse_source_value("DC 3.3") == ("DC", {"dc": "3.3"})
    assert se.format_source_value("DC", {"dc": "3.3"}) == "3.3"
    assert se.parse_source_value("PWL(0 0 1m 5)")[0] == "Custom"

    win = se.SchematicEditorWindow()
    assert not hasattr(win, "c_card_edit") and not hasattr(win, "c_params_tbl")

    # V1 shows Pulse fields only (no Value/Model/Verilog).
    win.scene.clearSelection()
    win.scene._comp_items["V1"].setSelected(True)
    assert not win.c_src_type_combo.isHidden() and win.c_src_type_combo.currentText() == "Pulse"
    assert not win.c_src_pulse_rows["v2"][1].isHidden() and win.c_src_pulse_rows["v2"][1].text() == "5"
    assert win.c_val_edit.isHidden() and win.c_model_edit.isHidden() and win.c_verilog_row.isHidden()
    win.c_src_pulse_rows["v2"][1].setText("3.3")
    win._apply_component()
    v1 = next(c for c in win.doc.components if c.id == "V1")
    assert v1.value == "PULSE(0 3.3 0 1n 1n 10m 20m)"
    win.c_src_type_combo.setCurrentText("DC")
    win.c_src_dc_edit.setText("9")
    win._apply_component()
    assert next(c for c in win.doc.components if c.id == "V1").value == "9"
    win.undo_stack.undo()
    win.undo_stack.undo()

    # R1 shows Resistance only.
    win.scene.clearSelection()
    win.scene._comp_items["R1"].setSelected(True)
    assert not win.c_val_edit.isHidden() and win.c_val_lbl.text() == "Resistance"
    assert win.c_src_type_combo.isHidden() and win.c_model_edit.isHidden() and win.c_verilog_row.isHidden()

    # G1 shows no value/model/source/verilog fields.
    win.scene.clearSelection()
    win.scene._comp_items["G1"].setSelected(True)
    assert win.c_val_edit.isHidden() and win.c_src_type_combo.isHidden()
    assert win.c_model_edit.isHidden() and win.c_verilog_row.isHidden()

    # D1 preserves hidden model_card while editing Model name; CLK/VERILOG manage I/O fields.
    win.doc.components.append(
        se.ComponentDef("D1", "D", "", (220, 0), model_name="1N4148", model_card=".model 1N4148 D")
    )
    win.doc.components.append(
        se.ComponentDef("CLK1", "CLK", "1Meg", (260, 0), params={"note": "keep"})
    )
    win.doc.components.append(
        se.ComponentDef("U1", "VERILOG", "", (320, 0), verilog_path="a.v", params={"custom_tag": "x"})
    )
    win.scene.rebuild()

    win.scene.clearSelection()
    win.scene._comp_items["D1"].setSelected(True)
    assert not win.c_model_edit.isHidden() and win.c_val_edit.isHidden() and win.c_verilog_row.isHidden()
    win.c_model_edit.setText("1N4007")
    win._apply_component()
    d1 = next(c for c in win.doc.components if c.id == "D1")
    assert d1.model_name == "1N4007" and d1.model_card == ".model 1N4148 D"

    win.scene.clearSelection()
    win.scene._comp_items["CLK1"].setSelected(True)
    assert not win.c_val_edit.isHidden() and win.c_val_lbl.text() == "Frequency"
    assert not win.c_io_rows["voh"][1].isHidden() and win.c_io_rows["vil"][1].isHidden()
    win.c_val_edit.setText("2Meg")
    win.c_io_rows["voh"][1].setText("5")
    win._apply_component()
    clk1 = next(c for c in win.doc.components if c.id == "CLK1")
    assert clk1.value == "2Meg" and clk1.params == {"note": "keep", "voh": "5"}

    win.scene.clearSelection()
    win.scene._comp_items["U1"].setSelected(True)
    assert not win.c_verilog_row.isHidden() and win.c_val_edit.isHidden()
    assert not win.c_io_rows["vil"][1].isHidden() and win.c_io_rows["t_rise"][1].isHidden()
    win.c_io_rows["clk_hz"][1].setText("10Meg")
    win._apply_component()
    u1 = next(c for c in win.doc.components if c.id == "U1")
    assert u1.params == {"custom_tag": "x", "clk_hz": "10Meg"}
    win.undo_stack.setClean()
    win.close()
    app.processEvents()

    # 2. Moving components moves connected wires orthogonally (including T-junction stub on G1).
    rc = se.make_rc_example()
    upd_h, stubs_h = se.compute_connected_wire_updates(rc, {"R1": (20, 0)}, {})
    assert upd_h == {"w2": ((0, 0), (80, 0)), "w3": ((120, 0), (140, 0))} and stubs_h == []

    upd_d, stubs_d = se.compute_connected_wire_updates(rc, {"R1": (20, -20)}, {})
    assert upd_d == {
        "w1": ((0, 40), (0, -20)),
        "w2": ((0, -20), (80, -20)),
        "w3": ((120, -20), (140, -20)),
        "w4": ((140, -20), (140, 40)),
    } and stubs_d == []

    upd_g, stubs_g = se.compute_connected_wire_updates(rc, {"G1": (0, 20)}, {})
    assert upd_g == {} and stubs_g == [((60, 120), (60, 140))]

    # 3. Live component drag & left-click wire drag with undo/redo determinism.
    win2 = se.SchematicEditorWindow()
    before_json = win2.doc.to_json_string()
    r1_pos = next(c for c in win2.doc.components if c.id == "R1").position
    p0 = QPointF(win2.view.mapFromScene(QPointF(r1_pos[0] + 20, r1_pos[1])))
    p1 = QPointF(win2.view.mapFromScene(QPointF(r1_pos[0] + 20, r1_pos[1] - 20)))
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, p1, p1, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win2.view.viewport(), ev)
    # Wires follow live during drag before release.
    assert win2.scene._wire_items["w2"].line().y1() == -20
    assert win2.scene._wire_items["w1"].line().y2() == -20
    QApplication.sendEvent(
        win2.view.viewport(),
        QMouseEvent(QEvent.Type.MouseButtonRelease, p1, p1, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    )
    assert next(c for c in win2.doc.components if c.id == "R1").position == (60, -20)
    assert next(w for w in win2.doc.wires if w.id == "w2").end == (60, -20)
    assert next(w for w in win2.doc.wires if w.id == "w1").end == (0, -20)
    win2.undo_stack.undo()
    assert win2.doc.to_json_string() == before_json

    # Dragging wire w2 up-left keeps w1 vertical and bridges fixed pins V1.p / R1.1.
    upd_w2, stubs_w2 = se.compute_connected_wire_updates(rc, {}, {"w2": (-10, -20)})
    assert upd_w2 == {
        "w1": ((-10, 40), (-10, -20)),
        "w2": ((-10, -20), (50, -20)),
    }, upd_w2
    assert set(stubs_w2) == {((0, 40), (-10, 40)), ((60, 0), (60, -20)), ((60, -20), (50, -20))}, stubs_w2

    # Dragging ground rail w6 down stretches w5/w7 and adds a vertical stub for G1.
    upd_w6, stubs_w6 = se.compute_connected_wire_updates(rc, {}, {"w6": (0, 20)})
    assert upd_w6 == {
        "w5": ((0, 80), (0, 140)),
        "w6": ((0, 140), (140, 140)),
        "w7": ((140, 80), (140, 140)),
    }, upd_w6
    assert stubs_w6 == [((60, 120), (60, 140))], stubs_w6

    # Dragging wire w3 with left click pulls w4 live, bridges R1.2, and undoes cleanly.
    w3_item = win2.scene._wire_items["w3"]
    assert bool(w3_item.flags() & w3_item.GraphicsItemFlag.ItemIsMovable)
    wp0 = QPointF(win2.view.mapFromScene(QPointF(120, 0)))
    wp1 = QPointF(win2.view.mapFromScene(QPointF(120, 30)))
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, wp0, wp0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, wp1, wp1, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win2.view.viewport(), ev)
    # w4 shrinks live while dragging w3.
    assert win2.scene._wire_items["w4"].line().y1() == 30
    QApplication.sendEvent(
        win2.view.viewport(),
        QMouseEvent(QEvent.Type.MouseButtonRelease, wp1, wp1, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    )
    w3 = next(w for w in win2.doc.wires if w.id == "w3")
    w4 = next(w for w in win2.doc.wires if w.id == "w4")
    assert (w3.start, w3.end) == ((100, 30), (140, 30)), (w3.start, w3.end)
    assert (w4.start, w4.end) == ((140, 30), (140, 40)), (w4.start, w4.end)
    assert any((w.start, w.end) == ((100, 0), (100, 30)) for w in win2.doc.wires), win2.doc.wires
    win2.undo_stack.undo()
    assert win2.doc.to_json_string() == before_json

    # 4. Deleting QUndoStack during teardown does not crash _update_title() or close().
    sip.delete(win2.undo_stack)
    win2._update_title()
    win2.close()
    app.processEvents()
    print("OK: context-sensitive inspector, wire rubber-banding, wire left-drag, quit guard")


def test_pr_ux_and_diagnostics_fixes() -> None:
    from PyQt6.QtCore import QEvent, Qt
    from PyQt6.QtGui import QKeyEvent
    app = QApplication.instance() or QApplication(sys.argv)

    win = se.SchematicEditorWindow()
    win.scene.clearSelection()
    win.scene._comp_items["R1"].setSelected(True)

    # 1. Persian keyboard layout shortcuts ('ق' -> R, 'پ' -> M, 'ص' -> W) and Shift+R CCW rotate.
    ev_fa_r = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier, "ق")
    win.view.keyPressEvent(ev_fa_r)
    assert next(c for c in win.doc.components if c.id == "R1").rotation_deg == 90

    ev_shift_r = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_R, Qt.KeyboardModifier.ShiftModifier, "R")
    win.view.keyPressEvent(ev_shift_r)
    assert next(c for c in win.doc.components if c.id == "R1").rotation_deg == 0

    ev_fa_m = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier, "پ")
    win.view.keyPressEvent(ev_fa_m)
    assert next(c for c in win.doc.components if c.id == "R1").mirrored is True

    ev_fa_w = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier, "ص")
    win.view.keyPressEvent(ev_fa_w)
    assert win.scene.mode == "wire"
    win.scene.set_mode("select")

    # 2. Dragging a component connected to a T-junction keeps all wires strictly orthogonal (no diagonals).
    t_doc = se.make_rc_example()
    t_doc.components.append(se.ComponentDef("D1", "D", "", (100, 40), rotation_deg=90, model_name="1N4148"))
    t_doc.wires.append(se.WireDef("w_t", (100, 0), (100, 40)))
    upd, stubs = se.compute_connected_wire_updates(t_doc, {"D1": (-20, 10)}, {})
    for ns, ne in upd.values():
        assert ns[0] == ne[0] or ns[1] == ne[1], f"Diagonal updated wire: {ns} -> {ne}"
    for a, b in stubs:
        assert a[0] == b[0] or a[1] == b[1], f"Diagonal stub wire: {a} -> {b}"

    # 3. Default diode model simulates cleanly via CLI, and missing model gives structured MISSING_MODEL.
    assert se._default_model_name("D") == "1N4148"
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        d_doc = se.make_rc_example()
        d_doc.components.append(se.ComponentDef("D1", "D", "", (100, 40), rotation_deg=90, model_name="1N4148"))
        d_doc.wires.append(se.WireDef("wd1", (100, 0), (100, 40)))
        d_doc.wires.append(se.WireDef("wd2", (100, 80), (100, 120)))
        sch_ok = td_path / "diode_ok.json"
        sch_ok.write_text(d_doc.to_json_string(), encoding="utf-8")
        proc = subprocess.run(
            [str(CLI), "--schematic", str(sch_ok), "--work-dir", str(td_path)],
            capture_output=True, text=True, env=_cli_env(), timeout=60,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

        d_doc.components[-1].model_name = ""
        sch_bad = td_path / "diode_bad.json"
        sch_bad.write_text(d_doc.to_json_string(), encoding="utf-8")
        proc_bad = subprocess.run(
            [str(CLI), "--schematic", str(sch_bad), "--compile-only"],
            capture_output=True, text=True, env=_cli_env(), timeout=30,
        )
        assert proc_bad.returncode != 0
        assert "MISSING_MODEL" in proc_bad.stderr and "comp=D1" in proc_bad.stderr, proc_bad.stderr

    # 4. Double "Error: Error:" prefix is stripped and circuit-not-parsed has an actionable hint.
    issues = se.parse_console_diagnostics("Error: Error: circuit not parsed.\n", win.doc)
    assert len(issues) == 1
    assert issues[0].message == "circuit not parsed."
    assert issues[0].hint

    win.undo_stack.setClean()
    win.close()
    app.processEvents()
    print("OK: layout-independent shortcuts, orthogonal T-junction drag, diode default models & diagnostics")


if __name__ == "__main__":
    test_geometry_and_junctions()
    test_net02_undo_redo_determinism()
    test_e2e_schematic_cli_and_error_reporting()
    test_phase5_cli_presets()
    test_gui_smoke()
    test_phase4_symbols_mirror_setup_and_mixed_example()
    test_editor_bug_fixes()
    test_inspector_wire_drag_and_quit_guard()
    test_workspace_and_project_management()
    test_pr_ux_and_diagnostics_fixes()
    print("ALL PHASE 4 & 5 CHECKS PASSED")

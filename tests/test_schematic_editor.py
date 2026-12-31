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
    win.s_analysis_combo.setCurrentIndex(win.s_analysis_combo.findData("ac"))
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
    assert win.scene._ghost_item is None and win.parts_group.checkedButton() is None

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

        # Open workspace inside SchematicEditorWindow (no embedded workspace tree; Parts dock only).
        win = se.SchematicEditorWindow(ws.root)
        assert win.workspace is not None and win.workspace.name == "demo_proj"
        assert win.current_path is not None and win.current_path.name == "lpf.json"
        assert "[demo_proj]" in win.windowTitle()
        assert not hasattr(win, "proj_tree") and win.left_dock.windowTitle() == "Parts"

        # Delete active schematic -> falls back cleanly to remaining main.json.
        ws.delete_file(renamed)
        assert ws.active_schematic == "schematics/main.json"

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


def test_drag_optimizations_and_edge_cases() -> None:
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    app = QApplication.instance() or QApplication(sys.argv)

    # 1. T-junction perpendicular drag slides smoothly along rail without diagonal wires or redundant stubs.
    t_doc = se.SchematicDoc(
        components=[se.ComponentDef("C1", "C", "1u", (50, 40))],
        wires=[
            se.WireDef("rail", (0, 0), (100, 0)),
            se.WireDef("drop", (50, 0), (50, 40)),
        ],
    )
    upd_slide, stubs_slide = se.compute_connected_wire_updates(t_doc, {"C1": (20, 0)}, {})
    assert upd_slide == {"drop": ((70, 0), (70, 40))}, upd_slide
    assert stubs_slide == [], stubs_slide

    # Dragging past the end of the rail extends orthogonally from the rail endpoint.
    upd_past, stubs_past = se.compute_connected_wire_updates(t_doc, {"C1": (70, 0)}, {})
    assert upd_past == {"drop": ((120, 0), (120, 40))}, upd_past
    assert stubs_past == [((100, 0), (120, 0))], stubs_past

    # 2. Blocked corner still stays orthogonal via stub instead of turning diagonal.
    blk_doc = se.SchematicDoc(
        components=[
            se.ComponentDef("R1", "R", "1k", (10, -40)),
            se.ComponentDef("C1", "C", "1u", (50, 40)),
        ],
        wires=[
            se.WireDef("top", (50, -40), (50, 0)),
            se.WireDef("left", (0, 0), (50, 0)),
            se.WireDef("drop", (50, 0), (50, 40)),
        ],
    )
    upd_blk, stubs_blk = se.compute_connected_wire_updates(blk_doc, {"C1": (20, 0)}, {})
    assert upd_blk == {"drop": ((70, 0), (70, 40))}, upd_blk
    assert stubs_blk == [((50, 0), (70, 0))], stubs_blk

    # 3. Collapsing an unlabeled wire to zero length removes it cleanly and undo/redo restores byte-for-byte.
    win = se.SchematicEditorWindow()
    before_json = win.doc.to_json_string()
    r1_pos = next(c for c in win.doc.components if c.id == "R1").position
    p0 = QPointF(win.view.mapFromScene(QPointF(r1_pos[0] + 20, r1_pos[1])))
    p_collapse = QPointF(win.view.mapFromScene(QPointF(r1_pos[0] - 40, r1_pos[1])))  # R1 left by -60 collapses w2
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, p_collapse, p_collapse, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, p_collapse, p_collapse, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert all(w.id != "w2" for w in win.doc.wires), [w.id for w in win.doc.wires]
    after_json = win.doc.to_json_string()
    win.undo_stack.undo()
    assert win.doc.to_json_string() == before_json
    win.undo_stack.redo()
    assert win.doc.to_json_string() == after_json
    win.undo_stack.undo()

    # 4. Dragging out and back to origin pushes no undo command; cancel restores live junctions.
    orig_junc = list(win.scene._junctions)
    p_out = QPointF(win.view.mapFromScene(QPointF(r1_pos[0] + 20, r1_pos[1] - 20)))
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, p_out, p_out, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    win.scene.cancel_active_drag()
    assert win.scene._junctions == orig_junc
    assert win.undo_stack.isClean()

    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, p_out, p_out, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, p0, p0, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, p0, p0, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert win.undo_stack.isClean()

    # 5. Live junction moves with dragged ground rail w6.
    g_p0 = QPointF(win.view.mapFromScene(QPointF(20, 120)))
    g_p1 = QPointF(win.view.mapFromScene(QPointF(20, 140)))
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, g_p0, g_p0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, g_p1, g_p1, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert (60, 140) in win.scene._junctions and (60, 120) not in win.scene._junctions, win.scene._junctions
    win.scene.cancel_active_drag()
    assert (60, 120) in win.scene._junctions

    # 6. Ctrl-click deselect on one item must not drag another selected item.
    win.scene.clearSelection()
    win.scene._comp_items["R1"].setSelected(True)
    win.scene._comp_items["C1"].setSelected(True)
    c1_pos = next(c for c in win.doc.components if c.id == "C1").position
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier),
        QMouseEvent(QEvent.Type.MouseMove, p_out, p_out, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, p_out, p_out, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert next(c for c in win.doc.components if c.id == "C1").position == c1_pos
    assert win.undo_stack.isClean()

    # 7. Zoomed-out wire drag (scale < 1.0) grabs a nearby wire cleanly.
    win.view.resetTransform()
    win.view.scale(0.5, 0.5)
    win.view.centerOn(80, 60)
    app.processEvents()
    zw0 = QPointF(win.view.mapFromScene(QPointF(120, 12)))  # 12 scene units off w3 (outside 5u stroke, inside zoomed-out pick tol)
    zw1 = QPointF(win.view.mapFromScene(QPointF(120, 32)))
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, zw0, zw0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, zw1, zw1, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, zw1, zw1, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    w3 = next(w for w in win.doc.wires if w.id == "w3")
    assert w3.start[1] == 20 and w3.end[1] == 20, (w3.start, w3.end)

    # 8. String-wire behavior: dragging rc_out diagonally locks perpendicular to its axis,
    #    leaves no overlapping stubs or double junction dots, and collapses cleanly when dragged back.
    win.doc = se.make_mixed_signal_example()
    win.scene.doc = win.doc
    win.scene.rebuild()
    win.view.resetTransform()
    win.view.scale(1.6, 1.6)
    win.view.centerOn(100, 0)
    app.processEvents()
    wp0 = QPointF(win.view.mapFromScene(QPointF(130, 0)))
    wp_diag = QPointF(win.view.mapFromScene(QPointF(180, -60)))  # diagonal (+50, -60)
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, wp0, wp0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, wp_diag, wp_diag, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, wp_diag, wp_diag, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    w1 = next(w for w in win.doc.wires if w.id == "w1")
    assert (w1.start, w1.end) == ((100, -60), (160, -60)), (w1.start, w1.end)
    assert se.find_junction_points(win.doc) == [], se.find_junction_points(win.doc)
    # Dragging w1 back down collapses both vertical legs back to a single clean wire.
    wb0 = QPointF(win.view.mapFromScene(QPointF(130, -60)))
    wb1 = QPointF(win.view.mapFromScene(QPointF(130, 0)))
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, wb0, wb0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, wb1, wb1, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, wb1, wb1, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert len(win.doc.wires) == 3, win.doc.wires

    # 9. Multi-step diagonal wire drags and T-junction wire drags never break connectivity.
    d_t = se.make_mixed_signal_example()
    for delta in [(-30, 10), (-10, 30)]:
        u, s = se.compute_connected_wire_updates(d_t, {}, {"w1": delta})
        for wid, (ns, ne) in u.items():
            w = next(x for x in d_t.wires if x.id == wid)
            w.start, w.end = ns, ne
        used = {w.id for w in d_t.wires}
        for i, (a, b) in enumerate(s, 1):
            while f"wx{i}" in used:
                i += 1
            used.add(f"wx{i}")
            d_t.wires.append(se.WireDef(f"wx{i}", a, b))
    # Verify R1.2 (100,0) still reaches C1.1 (160,0).
    pts = {(100, 0), (160, 0)}
    for w in d_t.wires:
        pts.add(w.start)
        pts.add(w.end)
    vis, q = {(100, 0)}, [(100, 0)]
    while q:
        cur = q.pop()
        for op in pts:
            if op not in vis and any(
                se.point_on_segment(cur, w.start, w.end) and se.point_on_segment(op, w.start, w.end)
                for w in d_t.wires
            ):
                vis.add(op)
                q.append(op)
    assert (160, 0) in vis, d_t.wires

    # T-junction vertical wire follows horizontal rail stretched vertically (no gap).
    d_tj = se.SchematicDoc(
        components=[],
        wires=[se.WireDef("rail", (0, 0), (100, 0)), se.WireDef("tap", (50, 0), (50, 40))],
    )
    u_tj, s_tj = se.compute_connected_wire_updates(d_tj, {}, {"rail": (0, -20)})
    assert u_tj["rail"] == ((0, -20), (100, -20)) and u_tj["tap"] == ((50, -20), (50, 40)), (u_tj, s_tj)
    assert s_tj == [], s_tj
    win.undo_stack.setClean()
    win.close()
    app.processEvents()
    print("OK: drag optimizations, T-junction sliding, zero-length cleanup, live junctions, zoomed-out pick")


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


def test_multitab_verilog_sync_and_hub_ui() -> None:
    import app as app_mod
    import workspace as ws_mod
    app = QApplication.instance() or QApplication(sys.argv)

    # Verilog port parser handles ANSI ports and comments.
    mod, ports = se.parse_verilog_ports(
        "// header\nmodule counter #(parameter W=4) (\n"
        "    input logic clk, input logic rst_n, /* comment */\n"
        "    output logic [3:0] q, output logic done\n"
        ");\nendmodule\n"
    )
    assert mod == "counter"
    assert ports == [("input", "clk"), ("input", "rst_n"), ("output", "q"), ("output", "done")], ports

    with tempfile.TemporaryDirectory() as td:
        parent = Path(td)
        ws = ws_mod.create_workspace(parent, "multi_proj", se.make_rc_example().to_json_string())
        s2 = ws.create_schematic("stage2", se.make_mixed_signal_example().to_json_string())
        vfile = ws.create_verilog("alu_ctrl")
        vfile.write_text(
            "module alu_ctrl(input logic clk, input logic en, output logic ready);\n"
            "  always_ff @(posedge clk) ready <= en;\n"
            "endmodule\n",
            encoding="utf-8",
        )

        # Workspace tracks multiple open schematics and restores them in tabs.
        ws.set_open_schematics([ws.schematics_dir / "main.json", s2])
        win = se.SchematicEditorWindow(ws.root)
        assert win.sch_tabs.count() == 2, f"expected 2 tabs, got {win.sch_tabs.count()}"
        assert win.current_path is not None and win.current_path.name == "stage2.json"

        # Switching tabs switches doc/undo_stack without discarding changes.
        win.sch_tabs.setCurrentIndex(0)
        assert win.current_path is not None and win.current_path.name == "main.json"
        assert len(win.doc.components) == 4
        win.sch_tabs.setCurrentIndex(1)
        assert win.current_path is not None and win.current_path.name == "stage2.json"

        # Plain-language labels and collapsed Advanced panels by default.
        assert win.s_analysis_combo.currentData() == "tran"
        assert "Time Domain" in win.s_analysis_combo.currentText()
        assert win.s_brg_adv_box.isHidden()
        win.s_brg_adv_btn.setChecked(True)
        assert not win.s_brg_adv_box.isHidden()

        # Sync Verilog pins from parsed module ports.
        win.doc.components.append(se.ComponentDef("U1", "VERILOG", "", (260, 0), verilog_path="../rtl/alu_ctrl.v"))
        win.scene.rebuild()
        win.scene.clearSelection()
        win.scene._comp_items["U1"].setSelected(True)
        assert win.c_io_adv_box.isHidden()
        win._sync_selected_verilog_pins()
        u1 = next(c for c in win.doc.components if c.id == "U1")
        assert [p.name for p in u1.pins] == ["clk", "en", "ready"], u1.pins

        # Non-modal VerilogEditorWindow opens cleanly without blocking.
        vw = win._open_verilog_window(vfile)
        assert "alu_ctrl" in vw.port_lbl.text() and "ready" in vw.port_lbl.text()
        vw.close()

        # Project Hub window opens cleanly and lists tools.
        hub = app_mod.MixSimWindow()
        assert "Project Hub" in hub.windowTitle()
        hub.close()

        # Save all dirty tabs cleanly before closing.
        assert not win.undo_stack.isClean()
        assert win._save_all()
        assert win.undo_stack.isClean()
        win.close()
        app.processEvents()
    print("OK: multi-schematic tabs, Verilog port sync, HDL window, Project Hub & simplified UI")


def test_launcher_workspace_view_and_independent_simulations() -> None:
    import app as app_mod
    import workspace as ws_mod
    app = QApplication.instance() or QApplication(sys.argv)

    with tempfile.TemporaryDirectory() as td:
        parent = Path(td)
        ws = ws_mod.create_workspace(parent, "hub_ws", se.make_rc_example().to_json_string())
        s1 = ws.schematics_dir / "main.json"
        s2 = ws.create_schematic("stage2", se.make_mixed_signal_example().to_json_string())
        wf = ws.sim_dir / "main.bin"
        wf.write_bytes(b"")  # placeholder entry for tree listing

        hub = app_mod.MixSimWindow()
        orig_recents = hub.settings.value("recent_workspaces", [])
        try:
            # 1. Banner loaded cleanly when img/banner.png is present.
            if app_mod.BANNER_IMAGE.exists():
                assert not hub._banner_pixmap.isNull(), "banner.png failed to load"
                assert hub.banner_lbl.pixmap() is not None and not hub.banner_lbl.pixmap().isNull()

            # 2. Selecting/opening workspace opens WorkspaceWindow and records it in recents.
            ws_win = hub._launch_workspace(ws)
            ws_win.show()
            assert ws_win.isVisible()
            assert ws.name in ws_win.windowTitle()
            assert str(ws.root.resolve()) in hub._recent_workspaces()
            # Re-launching the same workspace reuses the open window.
            assert hub._launch_workspace(ws.root) is ws_win

            # Tree lists Symbols, SPICE Models, Verilog Models, Schematics, and Runs & Waveforms.
            def _section(prefix: str):
                for i in range(ws_win.tree.topLevelItemCount()):
                    it = ws_win.tree.topLevelItem(i)
                    if it.text(0).startswith(prefix):
                        return it
                raise AssertionError(f"Missing tree section {prefix!r}")

            assert ws_win.tree.topLevelItemCount() == 5
            assert _section("Schematics").childCount() == 2
            assert _section("Runs & Waveforms").childCount() == 1

            # 3. Opening multiple schematics keeps WorkspaceWindow open and adds new tabs in the open editor window.
            w1 = ws_win.open_schematic(s1)
            w2 = ws_win.open_schematic(s2)
            assert w1 is w2, "Opening another schematic from workspace must open a new tab in the existing editor window"
            assert w1.sch_tabs.count() >= 2
            assert ws_win.isVisible(), "WorkspaceWindow must stay open when viewing schematics"
            assert ws_win.open_schematic(s1) is w1  # activates existing tab
            assert w1.current_path is not None and w1.current_path.resolve() == s1.resolve()

            # Independent simulation work directories & outputs (no clobbering on concurrent runs).
            p1_sch, p1_work, p1_out = w1._prepare_sim_paths()
            assert ws_win.open_schematic(s2) is w1
            p2_sch, p2_work, p2_out = w1._prepare_sim_paths()
            assert p1_sch == s1 and p2_sch == s2
            assert p1_work != p2_work
            assert p1_out != p2_out
            assert p1_work.is_dir() and p2_work.is_dir()
            # Hidden .work_* dirs do not pollute waveform results list.
            assert all(not f.name.startswith(".work_") for f in ws.list_sim_results())

            # Unsaved schematic windows also get distinct work directories.
            u1 = se.SchematicEditorWindow(workspace=ws)
            u2 = se.SchematicEditorWindow(workspace=ws)
            _, u1_work, _ = u1._prepare_sim_paths()
            _, u2_work, _ = u2._prepare_sim_paths()
            assert u1_work != u2_work

            # Simulation finished signal refreshes WorkspaceWindow automatically.
            extra_wf = ws.sim_dir / "stage2.bin"
            extra_wf.write_bytes(b"")
            w2.simulation_finished.emit(extra_wf)
            assert w1.sch_tabs.count() >= 2
            # Verify copy/paste, label hiding, obstacle-avoiding routing, crossing detection, and pin-to-pin drag stub!
            doc_cp = se.SchematicDoc(title="CopyPaste")
            doc_cp.components = [
                se.ComponentDef(id="R1", symbol_id="R", value="1k", position=(0, 0)),
                se.ComponentDef(id="R2", symbol_id="R", value="2k", position=(40, 0)),  # pin overlaps R1 right pin at (40,0)
            ]
            # Pin-to-pin overlap creates a junction dot automatically.
            jpts = se.find_junction_points(doc_cp)
            assert (40, 0) in jpts, f"Expected pin-to-pin junction at (40, 0), got {jpts}"
            # Dragging R2 right pulls an orthogonal stub wire back to R1's pin at (40, 0).
            _, stubs = se.compute_connected_wire_updates(doc_cp, {"R2": (20, 0)}, {})
            assert ((40, 0), (60, 0)) in stubs or ((60, 0), (40, 0)) in stubs, f"Expected pin-to-pin stub, got {stubs}"
            # Obstacle-avoiding wire routing dodges a component rect between (0, 0) and (120, 0).
            obs = [se.QRectF(40, -20, 40, 40)]
            segs = se.route_wire_avoiding_components((0, 0), (120, 0), obs, True)
            assert se._path_clear(segs, obs), f"Route hit obstacle: {segs}"
            # Non-connected crossing detection marks horizontal wire at crossing X.
            cw = [se.WireDef("wh", (0, 20), (100, 20)), se.WireDef("wv", (50, 0), (50, 40))]
            cx = se.compute_wire_crossings(cw, set())
            assert cx == {"wh": [50.0]}, f"Expected crossing at 50.0, got {cx}"
            # 4-way junction: joining a bare crossing splits into 4 segments, keeps junction across
            # normalize_wires(), connects all 4 segments into one net, and removes the fade gap.
            jdoc = se.SchematicDoc(wires=list(cw))
            jstack = se.QUndoStack()
            jscene = se.SchematicScene(jdoc, jstack)
            assert jscene._bare_crossing_at((50, 20)) == (50, 20)
            assert jscene.join_crossing_at((50, 20))
            assert len(jdoc.wires) == 4, f"Expected 4 segments at 4-way junction, got {jdoc.wires}"
            assert (50, 20) in se.find_junction_points(jdoc)
            assert se.compute_wire_crossings(jdoc.wires, set(se.find_junction_points(jdoc))) == {}
            assert len(set(se.compute_wire_net_groups(jdoc.wires).values())) == 1
            assert len(se.normalize_wires(jdoc.wires, set())) == 4
            assert jscene.split_junction_at((50, 20))
            assert len(jdoc.wires) == 2
            assert (50, 20) not in se.find_junction_points(jdoc)
            jstack.undo()
            assert len(jdoc.wires) == 4 and (50, 20) in se.find_junction_points(jdoc)
            # Copy/Paste creates new unique IDs with undo support.
            st_cp = se.QUndoStack()
            sc_cp = se.SchematicScene(doc_cp, st_cp)
            sc_cp._comp_items["R1"].setSelected(True)
            assert sc_cp.copy_selection() == 1
            assert sc_cp.paste_clipboard() == 1
            assert len(doc_cp.components) == 3
            st_cp.undo()
            assert len(doc_cp.components) == 2
            # Label hiding toggle works.
            sc_cp.set_show_labels(False)
            assert sc_cp._hit_label_item(se.QPointF(20, -20)) is None
            sc_cp.set_show_labels(True)
            print("OK: tabbed workspace open, copy/paste, pin-to-pin snap/drag, obstacle routing, crossings, label toggle")

            # Distinct per-window Windows taskbar AppUserModelIDs (banner, workspace, schematic, waveform).
            if sys.platform == "win32" and app.platformName() != "offscreen":
                import ctypes
                from ctypes import POINTER, Structure, byref, c_ubyte, c_uint16, c_uint32, c_uint64, c_void_p, c_wchar_p, cast, windll
                from ctypes.wintypes import HWND
                import waveform_viewer as wv_mod

                class _GUID(Structure):
                    _fields_ = [("Data1", c_uint32), ("Data2", c_uint16), ("Data3", c_uint16), ("Data4", c_ubyte * 8)]

                class _PK(Structure):
                    _fields_ = [("fmtid", _GUID), ("pid", c_uint32)]

                class _PV(Structure):
                    _fields_ = [("vt", c_uint16), ("r1", c_uint16), ("r2", c_uint16), ("r3", c_uint16), ("pwszVal", c_wchar_p), ("pad", c_uint64)]

                iid = _GUID(0x886D8EEB, 0x8CF2, 0x4446, (c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))
                pk = _PK(_GUID(0x9F4C2855, 0x9F79, 0x4B39, (c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3)), 5)

                def _read_aumid(widget) -> str:
                    store = c_void_p()
                    sh_get = windll.shell32.SHGetPropertyStoreForWindow
                    sh_get.argtypes = [HWND, c_void_p, POINTER(c_void_p)]
                    sh_get.restype = ctypes.c_long
                    assert sh_get(HWND(int(widget.winId())), byref(iid), byref(store)) == 0
                    vt = cast(store, POINTER(POINTER(c_void_p))).contents
                    get_v = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(_PK), POINTER(_PV))(vt[5])
                    rel = ctypes.WINFUNCTYPE(c_uint32, c_void_p)(vt[2])
                    pv = _PV()
                    try:
                        assert get_v(store, byref(pk), byref(pv)) == 0
                        return pv.pwszVal or ""
                    finally:
                        rel(store)

                wf_win = wv_mod.WaveformAnalyzerWindow()
                try:
                    ids = [_read_aumid(w) for w in (hub, ws_win, w1, wf_win)]
                    assert ids == ["mixsim.launcher", "mixsim.workspace", "mixsim.schematic", "mixsim.waveform"], ids
                finally:
                    wf_win.close()

            # Clean up windows.
            for w in (w1, w2, u1, u2, ws_win):
                w.close()
        finally:
            hub.settings.setValue("recent_workspaces", orig_recents)
            hub.close()
            app.processEvents()
    print("OK: banner launcher, persistent workspace view, multi-window independent sim")


def test_ux_labels_wires_parts_zoom_and_sim_setup() -> None:
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    app = QApplication.instance() or QApplication(sys.argv)

    # 1. Wire normalization merges collinear straight segments & removes overlaps/duplicate net labels.
    w_collinear = [
        se.WireDef("w1", (0, 0), (40, 0), label="2V5"),
        se.WireDef("w2", (40, 0), (100, 0), label="2V5"),
    ]
    norm = se.normalize_wires(w_collinear, {(0, 0), (100, 0)})
    assert len(norm) == 1 and (norm[0].start, norm[0].end) == ((0, 0), (100, 0)) and norm[0].label == "2V5", norm

    # Overlapping reversed segment deduplicates cleanly.
    w_ov = [se.WireDef("w1", (0, 0), (80, 0), label="sig"), se.WireDef("w2", (60, 0), (20, 0))]
    norm_ov = se.normalize_wires(w_ov, {(0, 0), (80, 0)})
    assert len(norm_ov) == 1 and (norm_ov[0].start, norm_ov[0].end) == ((0, 0), (80, 0)) and norm_ov[0].label == "sig", norm_ov

    # T-junction preserves branch split while suppressing duplicate labels on the same connected net.
    w_tj = [
        se.WireDef("w1", (0, 0), (50, 0), label="2V5"),
        se.WireDef("w2", (50, 0), (100, 0), label="2V5"),
        se.WireDef("w3", (50, 0), (50, 40)),
    ]
    norm_tj = se.normalize_wires(w_tj, {(0, 0), (100, 0), (50, 40)})
    assert sum(1 for w in norm_tj if w.label == "2V5") == 1, norm_tj
    canon = se.canonical_wire_labels(w_tj)
    assert list(canon.values()).count("2V5") == 1, canon

    # 2. EditWireLabelCommand enforces single label per net & undo restores cleanly.
    dup_doc = se.SchematicDoc(
        components=[se.ComponentDef("R1", "R", "1k", (0, 0)), se.ComponentDef("R2", "R", "1k", (120, 0))],
        wires=[
            se.WireDef("wa", (40, 0), (80, 0), label="2V5"),
            se.WireDef("wb", (80, 0), (120, 0), label="2V5"),
        ],
    )
    before_dup = dup_doc.to_json_string()
    stack = QUndoStack()
    cmd = se.EditWireLabelCommand(dup_doc, "wb", "2V5", lambda: None)
    stack.push(cmd)
    assert dup_doc.wires[0].label == "" and dup_doc.wires[1].label == "2V5"
    stack.undo()
    assert dup_doc.to_json_string() == before_dup

    # 3. Auto-layout prevents dense label overlaps (dac_out / rec_n1 / R22 / R23 scenario).
    dense = se.SchematicDoc(
        components=[
            se.ComponentDef("R21", "R", "20k", (0, 0), rotation_deg=90),
            se.ComponentDef("R22", "R", "10k", (40, 0)),
            se.ComponentDef("R23", "R", "10k", (120, 0)),
        ],
        wires=[
            se.WireDef("wdac", (0, 0), (40, 0), label="dac_out"),
            se.WireDef("wmid", (80, 0), (100, 0)),
            se.WireDef("wrec", (100, 0), (120, 0), label="rec_n1"),
            se.WireDef("wup", (100, 0), (100, -40)),
        ],
    )
    win = se.SchematicEditorWindow()
    win._replace_doc(dense, None)
    lbl_rects = [
        it.mapRectToScene(it._label_rect)
        for it in (*win.scene._comp_items.values(), *win.scene._wire_items.values())
        if not it._label_rect.isEmpty()
    ]
    for i in range(len(lbl_rects)):
        for j in range(i + 1, len(lbl_rects)):
            assert not lbl_rects[i].intersects(lbl_rects[j]), f"Label overlap: {lbl_rects[i]} vs {lbl_rects[j]}"
    body_rects = [it.mapRectToScene(it._body_rect) for it in win.scene._comp_items.values()]
    for wid in ("wdac", "wrec"):
        wr = win.scene._wire_items[wid].mapRectToScene(win.scene._wire_items[wid]._label_rect)
        for br in body_rects:
            assert not wr.intersects(br), f"Wire label {wid} overlaps component body: {wr} vs {br}"

    # 4. Dragging a component label moves ONLY label_offset, undoes cleanly, and persists in JSON.
    r22 = win.scene._comp_items["R22"]
    r22_pos_before = r22.comp.position
    lp_scene = r22.mapToScene(r22._label_rect.center())
    lp0 = QPointF(win.view.mapFromScene(lp_scene))
    lp1 = QPointF(win.view.mapFromScene(lp_scene + QPointF(20, -15)))
    for ev in (
        QMouseEvent(QEvent.Type.MouseButtonPress, lp0, lp0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseMove, lp1, lp1, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
        QMouseEvent(QEvent.Type.MouseButtonRelease, lp1, lp1, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    ):
        QApplication.sendEvent(win.view.viewport(), ev)
    assert r22.comp.position == r22_pos_before
    assert r22.comp.label_offset is not None and r22.comp.label_offset != (0, 0)
    reloaded = se.SchematicDoc.from_json_string(win.doc.to_json_string())
    assert next(c for c in reloaded.components if c.id == "R22").label_offset == r22.comp.label_offset
    win.undo_stack.undo()
    assert next(c for c in win.doc.components if c.id == "R22").label_offset is None
    assert "label_offset" not in win.doc.to_json_string()

    # 5. Parts search filter, zoom animation, and redesigned simulation setup mode pills.
    assert len(win._part_buttons) >= len(se.builtin_symbols())
    assert {s.id for s in se.builtin_symbols()} <= set(win._part_buttons.keys())
    win.parts_search.setText("diode")
    assert not win._part_buttons["D"].isHidden() and win._part_buttons["R"].isHidden()
    win.parts_search.setText("")

    win.view.zoom_step(1.25)
    assert win.view._zoom_anim.state() == win.view._zoom_anim.State.Running
    win.view.stop_zoom_animation()

    win._s_mode_btns["ac"].click()
    assert win.s_analysis_combo.currentData() == "ac"
    assert not win.s_ac_pts.isHidden() and win.s_tstep_edit.isHidden()
    win.undo_stack.setClean()
    win.close()
    app.processEvents()
    print("OK: wire normalization, single net label, label drag/layout, Parts UI, zoom anim, sim setup")


if __name__ == "__main__":
    test_geometry_and_junctions()
    test_net02_undo_redo_determinism()
    test_e2e_schematic_cli_and_error_reporting()
    test_phase5_cli_presets()
    test_gui_smoke()
    test_phase4_symbols_mirror_setup_and_mixed_example()
    test_editor_bug_fixes()
    test_inspector_wire_drag_and_quit_guard()
    test_drag_optimizations_and_edge_cases()
    test_workspace_and_project_management()
    test_multitab_verilog_sync_and_hub_ui()
    test_launcher_workspace_view_and_independent_simulations()
    test_pr_ux_and_diagnostics_fixes()
    test_ux_labels_wires_parts_zoom_and_sim_setup()
    print("ALL PHASE 4 & 5 CHECKS PASSED")

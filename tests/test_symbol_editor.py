"""Automated verification for Phase 3: Workspace v2, Symbol Editor, declarative rendering & ERC."""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtGui import QImage, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import app as app_mod  # noqa: E402
import schematic_editor as se  # noqa: E402
import symbol_editor as sye  # noqa: E402
import workspace as ws_mod  # noqa: E402

MIXED_DEMO = ROOT / "examples" / "workspaces" / "mixed_demo"


def test_workspace_v2_and_legacy_v1() -> None:
    with tempfile.TemporaryDirectory() as td:
        parent = Path(td)
        rc_json = se.make_rc_example().to_json_string()
        ws = ws_mod.create_workspace(parent, "ws_v2_test", rc_json)
        assert not ws.is_legacy
        assert ws.manifest_path.name == ws_mod.WORKSPACE_FILE_V2
        raw = json.loads(ws.manifest_path.read_text(encoding="utf-8"))
        assert raw["schema_version"] == 2
        assert ws.symbols_dir.is_dir()
        assert ws.spice_models_dir.is_dir()
        assert ws.verilog_models_dir.is_dir()
        assert ws.runs_path.is_dir()

        # Path traversal must be rejected.
        try:
            ws.resolve_confined_path("../outside.lib")
            raise AssertionError("Expected ValueError for path traversal")
        except ValueError:
            pass

        # Legacy v1 workspace loads transparently with rtl/ and sim/.
        leg = parent / "legacy_proj"
        (leg / "schematics").mkdir(parents=True)
        (leg / "rtl").mkdir()
        (leg / "sim").mkdir()
        (leg / "rtl" / "div.v").write_text("module div(input clk, output q); endmodule\n", encoding="utf-8")
        (leg / ws_mod.WORKSPACE_FILE).write_text(
            json.dumps({"version": 1, "name": "legacy_proj", "active_schematic": ""}),
            encoding="utf-8",
        )
        lws = ws_mod.open_workspace(leg)
        assert lws.is_legacy
        assert any(p.name == "div.v" for p in lws.list_verilog_models())
        assert lws.runs_dir == "sim"
    print("OK: workspace v2 CRUD, path confinement, and legacy v1 loading")


def test_workspace_window_asset_tree() -> None:
    assert MIXED_DEMO.is_dir(), f"Missing {MIXED_DEMO}"
    app = QApplication.instance() or QApplication(sys.argv)
    ws = ws_mod.open_workspace(MIXED_DEMO)
    win = app_mod.WorkspaceWindow(ws)
    labels = [win.tree.topLevelItem(i).text(0) for i in range(win.tree.topLevelItemCount())]
    for expected in ("Symbols", "SPICE Models", "Verilog Models", "Schematics", "Runs & Waveforms"):
        assert any(lbl.startswith(expected) for lbl in labels), f"Missing section {expected} in {labels}"

    # Verify demo assets appear in tree.
    sym_group = win.tree.topLevelItem(0)
    sym_names = [sym_group.child(i).text(0) for i in range(sym_group.childCount())]
    assert "ws_opamp_tl072.symbol.json" in sym_names
    assert "ws_rtl_bus_counter.symbol.json" in sym_names

    sp_group = win.tree.topLevelItem(1)
    assert any(sp_group.child(i).text(0) == "tl072.lib" for i in range(sp_group.childCount()))
    v_group = win.tree.topLevelItem(2)
    assert any(v_group.child(i).text(0) == "bus_counter.sv" for i in range(v_group.childCount()))
    win.close()
    app.processEvents()
    print("OK: WorkspaceWindow displays full v2 asset tree for mixed_demo")


def test_symbol_editor_templates_undo_autodetect_and_save() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    with tempfile.TemporaryDirectory() as td:
        demo_copy = Path(td) / "mixed_demo"
        shutil.copytree(MIXED_DEMO, demo_copy)
        ws = ws_mod.open_workspace(demo_copy)

        win = sye.SymbolEditorWindow(workspace=ws)
        try:
            # All quick templates validate cleanly via real C++ mixsim-cli.
            for kind in ("blank_ic", "opamp", "logic_block", "passive_2pin"):
                win.apply_template(kind)
                env = win.validate_symbol()
                assert env.get("ok"), f"Template {kind} failed C++ validation: {env}"

            # Undo/redo determinism on shape & pin additions.
            snap0 = json.dumps(win.sym, sort_keys=True)
            win.add_primitive({
                "type": "rect", "x": -10, "y": -10, "w": 20, "h": 20,
                "stroke_width": 1.5, "stroke_style": "solid", "color_role": "accent", "fill": "none",
            })
            win.add_pin(sye._pin_dict("AUX", "AUX", 0, -20, "top", "passive", "analog"))
            assert len(win.sym["pins"]) == 3
            win.undo_stack.undo()
            win.undo_stack.undo()
            assert json.dumps(win.sym, sort_keys=True) == snap0

            # Auto-detect SPICE .subckt ports via real C++ backend.
            win.apply_template("opamp")
            win.b_subckt_file_edit.setText("models/spice/tl072.lib")
            win._commit_binding_from_ui()
            assert win.auto_detect_subckt_ports()
            assert win.sym["binding"]["subckt_name"].upper() == "TL072"
            assert len(win.sym["binding"]["pin_order"]) == 5

            # Auto-detect Verilog ports (including [3:0] bus width!) via real C++ backend.
            win.apply_template("logic_block")
            win.b_v_files_edit.setText("models/verilog/bus_counter.sv")
            win._commit_binding_from_ui()
            assert win.auto_detect_verilog_ports()
            assert win.sym["binding"]["top_module"] == "bus_counter"
            q_pin = next(p for p in win.sym["pins"] if p["id"] == "q")
            assert q_pin["width"] == 4 and q_pin["msb"] == 3 and q_pin["lsb"] == 0

            # Live pin-mapping check detects missing pin reference.
            ok_map, _ = sye._check_pin_mapping(win.sym)
            assert ok_map
            bad = copy.deepcopy(win.sym)
            bad["binding"]["port_map"].append({"pin_id": "NO_SUCH_PIN", "port_name": "x", "msb": 0, "lsb": 0})
            ok_bad, msg_bad = sye._check_pin_mapping(bad)
            assert not ok_bad and "NO_SUCH_PIN" in msg_bad

            # Save new symbol via real C++ validator & verify signal emitted.
            saved_events: list[tuple[Path, str]] = []
            win.symbol_saved.connect(lambda p, sid: saved_events.append((p, sid)))
            win.id_edit.setText("ws:rtl:test_counter")
            win.name_edit.setText("Test Counter")
            win._commit_identity_from_ui()
            assert win.save_symbol(), f"save_symbol failed: {[win.diag_list.item(i).text() for i in range(win.diag_list.count())]}"
            assert len(saved_events) == 1 and saved_events[0][1] == "ws:rtl:test_counter"
            assert saved_events[0][0].is_file()
        finally:
            win.close()
            app.processEvents()
    print("OK: SymbolEditorWindow templates, undo/redo, C++ .subckt & Verilator auto-detect, validate & save")


def test_schematic_editor_custom_symbols_params_and_erc() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    with tempfile.TemporaryDirectory() as td:
        demo_copy = Path(td) / "mixed_demo"
        shutil.copytree(MIXED_DEMO, demo_copy)
        ws = ws_mod.open_workspace(demo_copy)
        win = se.SchematicEditorWindow(workspace=ws)

        # Custom symbols loaded into Parts dock library.
        assert "ws:opamp:tl072" in win._custom_symbols
        assert "ws:rtl:bus_counter" in win._custom_symbols
        assert not win._custom_sym_lbl.isHidden()

        # Search filters custom symbols.
        win.parts_search.setText("tl072")
        vis = [sid for sid, _name, btn in win._custom_sym_items if not btn.isHidden()]
        assert vis == ["ws:opamp:tl072"], vis
        win.parts_search.setText("")

        # Place TL072 and bus_counter and render declaratively to QImage.
        tl_sym = win._custom_symbols["ws:opamp:tl072"]
        bc_sym = win._custom_symbols["ws:rtl:bus_counter"]
        win._select_custom_symbol_for_place(tl_sym)
        win._select_custom_symbol_for_place(bc_sym)
        u1 = se.ComponentDef(id="U1", symbol_id=tl_sym.id, position=(100, 100))
        u2 = se.ComponentDef(id="U2", symbol_id=bc_sym.id, position=(260, 100), params={"WIDTH": "4"})
        win.undo_stack.push(se.AddComponentCommand(win.doc, u1, win.scene.rebuild))
        win.undo_stack.push(se.AddComponentCommand(win.doc, u2, win.scene.rebuild))

        img = QImage(420, 240, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        win.scene.render(painter)
        painter.end()
        assert not img.isNull()

        # Dynamic custom-parameter Property Inspector edits WIDTH and undoes cleanly.
        win.scene.clearSelection()
        win.scene._comp_items["U2"].setSelected(True)
        assert not win.c_custom_params_box.isHidden()
        assert "WIDTH" in win._custom_param_widgets
        _ptype, w = win._custom_param_widgets["WIDTH"]
        w.setText("8")
        win._apply_component()
        assert next(c for c in win.doc.components if c.id == "U2").params["WIDTH"] == "8"
        win.undo_stack.undo()
        assert next(c for c in win.doc.components if c.id == "U2").params["WIDTH"] == "4"

        # Live library refresh picks up newly written workspace symbol.
        new_sym = sye.make_symbol_template("passive_2pin", sym_id="ws:custom:new_part", name="New Part")
        ws.save_symbol_dict(new_sym)
        win.refresh_symbol_library()
        assert "ws:custom:new_part" in win._custom_symbols

        # Structured ERC parsing covers Phase 2 codes and sug= hints.
        erc_log = (
            "[ERROR] [SUBCKT_PIN_MISMATCH] comp=U1 pin=OUT msg=Expected 5 ports got 4 sug=Check pin_order in Symbol Editor\n"
            "[ERROR] [BUS_WIDTH_MISMATCH] comp=U2 net=bus0 msg=Width 4 != 1\n"
            "[ERROR] [DIGITAL_DRIVER_CONFLICT] comp=U2 msg=Multiple drivers on net q\n"
            "[ERROR] [UNPOWERED_SUBCKT] comp=U1 pin=VCC+ msg=Power pin floating\n"
            "[ERROR] [VERILOG_PORT_MISMATCH] comp=U2 msg=Missing port en\n"
        )
        issues = se.parse_console_diagnostics(erc_log, win.doc)
        assert len(issues) == 5, issues
        assert issues[0].code == "SUBCKT_PIN_MISMATCH" and issues[0].hint == "Check pin_order in Symbol Editor"
        assert issues[1].code == "BUS_WIDTH_MISMATCH" and "bit width" in issues[1].hint.lower()
        assert issues[2].code == "DIGITAL_DRIVER_CONFLICT"
        assert issues[3].code == "UNPOWERED_SUBCKT"
        assert issues[4].code == "VERILOG_PORT_MISMATCH"
        win._populate_issues(issues)
        win._on_issue_clicked(win.error_list.item(0))
        assert win.scene.error_comp_ids == {"U1"}

        win.undo_stack.setClean()
        win.close()
        app.processEvents()
    print("OK: SchematicEditorWindow declarative rendering, live symbol library, custom params, structured ERC")


def test_redesigned_designer_and_generic_library() -> None:
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QMouseEvent
    import generic_library as gl

    app = QApplication.instance() or QApplication(sys.argv)

    # 1. Generic catalog is rich and every symbol has valid primitives/pins.
    cat = gl.load_builtin_catalog(force_refresh=True)
    assert len(cat) >= 50, f"Expected >= 50 generic symbols, got {len(cat)}"
    ids = {s["id"] for s in cat}
    for req in (
        "builtin:passive:POT",
        "builtin:passive:C_POL",
        "builtin:passive:XTAL",
        "builtin:source:VDD",
        "builtin:source:V_PULSE",
        "builtin:source:G_VCCS",
        "builtin:source:B_V",
        "builtin:semiconductor:D_ZENER",
        "builtin:semiconductor:D_SCHOTTKY",
        "builtin:semiconductor:D_LED",
        "builtin:semiconductor:Q_PNP",
        "builtin:semiconductor:M_PMOS",
        "builtin:semiconductor:J_NJF",
        "builtin:analog_ic:OPAMP",
        "builtin:analog_ic:COMP",
        "builtin:analog_ic:VREG",
        "builtin:analog_ic:XFMR",
        "builtin:switch:W_CSW",
        "builtin:switch:SPDT",
        "builtin:digital:DIG_AND2",
        "builtin:digital:DIG_DFF",
        "builtin:digital:DIG_MUX2",
        "builtin:digital:DIG_CNT4",
    ):
        assert req in ids, f"Missing built-in generic symbol {req}"

    # 2. Engine parameter presets & .model card parser/formatter.
    zener = gl.find_builtin_by_id("builtin:semiconductor:D_ZENER")
    assert zener is not None
    zparams = {p["name"] for p in gl.get_engine_params_for_symbol(zener)}
    assert {"BV", "IBV", "RS", "IS", "N", "CJO"} <= zparams
    mname, mtype, kvs = gl.parse_spice_model_card(zener["binding"]["inline_model"])
    assert mname == "BZX55C5V1" and mtype == "D" and kvs["Bv"] == "5.1"
    rebuilt = gl.format_spice_model_card("MY_ZENER", "D", {"Is": "1e-12", "Bv": "6.2"})
    assert rebuilt == ".model MY_ZENER D(Is=1e-12 Bv=6.2)"

    # 3. Designer manipulation: move rect/text/pin, resize handle, duplicate, nudge, rotate, flip, z-order, undo/redo.
    win = sye.SymbolEditorWindow()
    try:
        win.apply_template("passive_2pin")
        base_snap = json.dumps(win.sym, sort_keys=True)

        # Drag rect primitive directly on canvas via mouse events.
        win.scene.selected_prim_indices = {1}  # rect at x=-15, y=-8, w=30, h=16
        rect_x0 = win.sym["primitives"][1]["x"]
        p0 = QPointF(win.view.mapFromScene(QPointF(0, 0)))
        p1 = QPointF(win.view.mapFromScene(QPointF(20, 10)))
        for ev in (
            QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
            QMouseEvent(QEvent.Type.MouseMove, p1, p1, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
            QMouseEvent(QEvent.Type.MouseButtonRelease, p1, p1, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
        ):
            QApplication.sendEvent(win.view.viewport(), ev)
        assert win.sym["primitives"][1]["x"] == rect_x0 + 20, win.sym["primitives"][1]
        win.undo_stack.undo()
        assert json.dumps(win.sym, sort_keys=True) == base_snap

        # Move text primitive via nudge.
        text_idx = next(i for i, pr in enumerate(win.sym["primitives"]) if pr["type"] == "text")
        ty0 = win.sym["primitives"][text_idx]["y"]
        win.scene.selected_prim_indices = {text_idx}
        win.scene.selected_pin_indices.clear()
        win.nudge_selected(10, -20)
        assert win.sym["primitives"][text_idx]["y"] == ty0 - 20
        win.undo_stack.undo()
        assert json.dumps(win.sym, sort_keys=True) == base_snap

        # Duplicate, rotate, flip (no-op on symmetric rect), reorder -> 3 undo commands.
        n0 = len(win.sym["primitives"])
        win.scene.selected_prim_indices = {1}
        undo_before = win.undo_stack.index()
        win.duplicate_selected()
        assert len(win.sym["primitives"]) == n0 + 1
        win.transform_selected("rot90")
        win.transform_selected("flip_h")
        win.reorder_selected("back")
        steps = win.undo_stack.index() - undo_before
        assert steps == 3, f"expected 3 undo steps (flip_h on symmetric rect is no-op), got {steps}"
        for _ in range(steps):
            win.undo_stack.undo()
        assert json.dumps(win.sym, sort_keys=True) == base_snap

        # Resize rect via SE corner handle.
        rect_idx = next(i for i, pr in enumerate(win.sym["primitives"]) if pr["type"] == "rect")
        r = win.sym["primitives"][rect_idx]
        win.scene.selected_prim_indices = {rect_idx}
        se_pt = QPointF(win.view.mapFromScene(QPointF(r["x"] + r["w"], r["y"] + r["h"])))
        new_se = QPointF(win.view.mapFromScene(QPointF(r["x"] + r["w"] + 20, r["y"] + r["h"] + 10)))
        for ev in (
            QMouseEvent(QEvent.Type.MouseButtonPress, se_pt, se_pt, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
            QMouseEvent(QEvent.Type.MouseMove, new_se, new_se, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
            QMouseEvent(QEvent.Type.MouseButtonRelease, new_se, new_se, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
        ):
            QApplication.sendEvent(win.view.viewport(), ev)
        assert win.sym["primitives"][rect_idx]["w"] > 30
        win.undo_stack.undo()
        assert json.dumps(win.sym, sort_keys=True) == base_snap

        # Derived custom symbol with base_symbol_id validates via C++.
        derived = copy.deepcopy(zener)
        derived["id"] = "ws:diode:custom_zener_6v2"
        derived["name"] = "Custom Zener 6.2V"
        derived["base_symbol_id"] = "builtin:semiconductor:D_ZENER"
        for pr in derived["params"]:
            if pr["name"] == "BV":
                pr["default"] = "6.2"
        win._apply_sym_snapshot(derived)
        win._sync_model_card_from_params_dict(win.sym)
        assert "Bv=6.2" in win.sym["binding"]["inline_model"]
        assert win.validate_symbol().get("ok")

        # 4. Schematic editor loads the full generic palette.
        sw = se.SchematicEditorWindow()
        try:
            assert "builtin:analog_ic:OPAMP" in sw._part_buttons
            assert "builtin:digital:DIG_DFF" in sw._part_buttons
            assert "builtin:passive:POT" in sw._part_buttons
            sw.parts_search.setText("zener")
            assert not sw._part_buttons["builtin:semiconductor:D_ZENER"].isHidden()
        finally:
            sw.undo_stack.setClean()
            sw.close()

        # 5. Exit crash regression: deleting QUndoStack before _update_title / close must NOT raise.
        sip.delete(win.undo_stack)
        win._update_title()
        win.close()
        app.processEvents()
    finally:
        if not sip.isdeleted(win):
            win.close()
            app.processEvents()
    print("OK: redesigned Symbol Designer, 50+ generic components, engine params, and exit-crash guard")


def main() -> int:
    test_workspace_v2_and_legacy_v1()
    test_workspace_window_asset_tree()
    test_symbol_editor_templates_undo_autodetect_and_save()
    test_schematic_editor_custom_symbols_params_and_erc()
    test_redesigned_designer_and_generic_library()
    print("ALL PHASE 3 SYMBOL & WORKSPACE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

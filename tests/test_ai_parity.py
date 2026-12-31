"""Phase 4 end-to-end verification: AI tool layer parity, MCP server, and live GUI sync."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

from workspace import cli_env, find_cli_exe, open_workspace, run_mixsim_tool  # noqa: E402

CLI = find_cli_exe()
DEMO_WS = ROOT / "examples" / "workspaces" / "mixed_demo"


def _must_tool(cmd: str, args: dict, ws: Path | None = None, dry_run: bool = False) -> dict:
    if dry_run:
        args = dict(args, dry_run=True)
    env = run_mixsim_tool(cmd, args, workspace_dir=ws, timeout=60)
    assert env.get("ok"), f"{cmd} failed: {json.dumps(env, indent=2)}"
    return env["data"]


def _test_tools_manifest() -> None:
    manifest_path = ROOT / "schemas" / "tools_manifest.json"
    assert manifest_path.is_file(), "schemas/tools_manifest.json missing"
    file_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    live = _must_tool("tools.list", {})
    file_names = {t["name"] for t in file_manifest["tools"]}
    live_names = {t["name"] for t in live["tools"]}
    assert file_names == live_names, f"Manifest mismatch: {file_names ^ live_names}"
    for required in (
        "schematic.create",
        "schematic.place_instance",
        "schematic.connect_pins",
        "schematic.apply_batch",
        "schematic.run_erc",
        "schematic.export_netlist",
        "sim.compile",
        "sim.run",
        "sim.status",
        "sim.cancel",
        "waveform.list_signals",
        "waveform.query",
        "waveform.measure",
        "diagnostics.explain_error",
        "ui.get_state",
        "ui.open_view",
        "ui.highlight_items",
        "ui.plot_signals",
        "ui.zoom_time_range",
    ):
        assert required in live_names, f"Missing tool: {required}"
    print(f"[PASS] tools.list & schemas/tools_manifest.json ({len(live_names)} tools)")


def _test_schematic_sim_parity(tmp_dir: Path) -> Path:
    ws_dir = tmp_dir / "parity_ws"
    _must_tool("workspace.create", {"path": str(ws_dir), "name": "parity_ws"})

    # Import TL072 and Verilog assets from demo workspace
    _must_tool("model.import_spice", {"src": str(DEMO_WS / "models" / "spice" / "tl072.lib")}, ws_dir)
    sc_info = _must_tool("model.inspect_spice_subckt", {"file": "models/spice/tl072.lib"}, ws_dir)
    assert any(s["name"].upper() == "TL072" for s in sc_info["subckts"])
    sym_json = json.loads((DEMO_WS / "symbols" / "ws_opamp_tl072.symbol.json").read_text(encoding="utf-8"))
    _must_tool("symbol.create", {"symbol": sym_json}, ws_dir)

    _must_tool("model.import_verilog", {"src": str(DEMO_WS / "models" / "verilog" / "bit_inv.sv")}, ws_dir)
    inv_sym = json.loads((DEMO_WS / "symbols" / "ws_rtl_bit_inv.symbol.json").read_text(encoding="utf-8"))
    _must_tool("symbol.create", {"symbol": inv_sym}, ws_dir)

    # Create schematic and test dry-run + atomic rollback + real apply_batch with auto Manhattan routing
    _must_tool(
        "schematic.create",
        {
            "path": "schematics/rc_parity.json",
            "title": "RC Parity",
            "directives": [{"type": "tran", "tstep": 1e-6, "tstop": 2e-3, "tstart": 0.0, "tmax": 1e-5}],
        },
        ws_dir,
    )

    # Dry run must not mutate file
    _must_tool(
        "schematic.place_instance",
        {"path": "schematics/rc_parity.json", "id": "R_DRY", "symbol_id": "R", "value": "10k", "position": {"x": 0, "y": 0}},
        ws_dir,
        dry_run=True,
    )
    doc_after_dry = _must_tool("schematic.get", {"path": "schematics/rc_parity.json"}, ws_dir)["schematic"]
    assert len(doc_after_dry["components"]) == 0, "dry_run unexpectedly modified schematic"

    # Atomic rollback test: valid op followed by invalid symbol must leave schematic unchanged
    bad_env = run_mixsim_tool(
        "schematic.apply_batch",
        {
            "path": "schematics/rc_parity.json",
            "ops": [
                {"op": "place_instance", "id": "R_ROLLBACK", "symbol_id": "R", "value": "1k", "position": {"x": 0, "y": 0}},
                {"op": "place_instance", "id": "BAD1", "symbol_id": "ws:does_not_exist", "position": {"x": 40, "y": 0}},
            ],
        },
        workspace_dir=ws_dir,
    )
    assert not bad_env["ok"] and bad_env["data"].get("rolled_back") is True
    doc_after_rb = _must_tool("schematic.get", {"path": "schematics/rc_parity.json"}, ws_dir)["schematic"]
    assert len(doc_after_rb["components"]) == 0, "apply_batch did not roll back atomically"

    # Real RC schematic assembled strictly via apply_batch + connect_pins
    batch = _must_tool(
        "schematic.apply_batch",
        {
            "path": "schematics/rc_parity.json",
            "run_erc": True,
            "ops": [
                {"op": "place_instance", "id": "V1", "symbol_id": "V", "value": "PULSE(0 5 0 1n 1n 0.5m 1m)", "position": {"x": 0, "y": 40}, "rotation_deg": 90},
                {"op": "place_instance", "id": "R1", "symbol_id": "R", "value": "1k", "position": {"x": 80, "y": 0}},
                {"op": "place_instance", "id": "C1", "symbol_id": "C", "value": "100n", "position": {"x": 160, "y": 40}, "rotation_deg": 90},
                {"op": "place_instance", "id": "G1", "symbol_id": "GND", "position": {"x": 80, "y": 120}},
                {"op": "connect_pins", "from_id": "V1", "from_pin": "1", "to_id": "R1", "to_pin": "1", "label": "vin", "route_style": "vh"},
                {"op": "connect_pins", "from_id": "R1", "from_pin": "2", "to_id": "C1", "to_pin": "1", "label": "vout", "route_style": "hv"},
                {"op": "connect_pins", "from_id": "V1", "from_pin": "2", "to_id": "G1", "to_pin": "1", "route_style": "hv"},
                {"op": "connect_pins", "from_id": "C1", "from_pin": "2", "to_id": "G1", "to_pin": "1", "route_style": "hv"},
            ],
        },
        ws_dir,
    )
    assert batch["erc_ok"], f"Batch ERC failed: {batch}"
    assert batch["applied_count"] == 8

    erc = _must_tool("schematic.run_erc", {"path": "schematics/rc_parity.json"}, ws_dir)
    assert erc["ok"] and erc["net_count"] >= 3

    exp = _must_tool("schematic.export_netlist", {"path": "schematics/rc_parity.json"}, ws_dir)
    assert "R1" in exp["spice_text"] and "C1" in exp["spice_text"]

    comp = _must_tool("sim.compile", {"schematic": "schematics/rc_parity.json"}, ws_dir)
    assert comp["net_count"] == erc["net_count"]

    # Run via tool layer
    tool_sim = _must_tool(
        "sim.run",
        {"schematic": "schematics/rc_parity.json", "out": "runs/tool_out.bin"},
        ws_dir,
    )
    assert tool_sim["ok"] and tool_sim["analog_pts"] > 20

    # Compare directly against mixsim-cli --schematic ... --json
    sch_path = ws_dir / "schematics" / "rc_parity.json"
    direct_out = ws_dir / "runs" / "direct_out.bin"
    proc = subprocess.run(
        [str(CLI), "--schematic", str(sch_path), "--workspace", str(ws_dir), "--out", str(direct_out), "--json"],
        capture_output=True,
        text=True,
        env=cli_env(),
        timeout=60,
    )
    assert proc.returncode == 0, f"Direct CLI failed: {proc.stderr}\n{proc.stdout}"
    # Extract trailing JSON object from CLI stdout (preceded by compile summary line).
    raw_out = proc.stdout
    json_start = raw_out.find("{")
    assert json_start >= 0, f"No JSON in CLI output: {raw_out}"
    direct_sim, _ = json.JSONDecoder().raw_decode(raw_out[json_start:])
    for key in ("ok", "analog_pts", "traces", "digital_tracks", "digital_events"):
        assert tool_sim[key] == direct_sim[key], f"Parity mismatch for {key}: tool={tool_sim[key]} direct={direct_sim[key]}"

    # Waveform inspection, query, measure, expression, and diagnostics
    sigs = _must_tool("waveform.list_signals", {"file": "runs/tool_out.bin"}, ws_dir)
    assert any(a["name"].lower() == "vout" for a in sigs["analog"])

    qry = _must_tool(
        "waveform.query",
        {"file": "runs/tool_out.bin", "signals": ["vin", "vout"], "t_start": 0.0, "t_end": 1e-3, "max_points": 64},
        ws_dir,
    )
    assert len(qry["analog"]["vout"]["x"]) > 0

    meas = _must_tool("waveform.measure", {"file": "runs/tool_out.bin", "signal": "vout"}, ws_dir)
    assert meas["max"] > 3.0 and meas["min"] < 1.0 and meas["rms"] > 1.0

    expr = _must_tool("waveform.measure", {"file": "runs/tool_out.bin", "expression": "V(vin) - V(vout)"}, ws_dir)
    assert expr["max"] > 1.0

    expl = _must_tool("diagnostics.explain_error", {"code": "SUBCKT_PIN_MISMATCH"}, ws_dir)
    assert "pin_order" in expl["explanation"]

    # Check sim.status and sim.cancel
    st = _must_tool("sim.status", {}, ws_dir)
    assert st["state"] == "idle" or st["state"] == "completed"
    cn = _must_tool("sim.cancel", {}, ws_dir)
    assert "cancelled" in cn

    print("[PASS] schematic.*, apply_batch rollback/dry-run, sim.run parity, waveform.*, diagnostics.*")
    return ws_dir


def _test_serve_stdio(ws_dir: Path) -> None:
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools.list", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "workspace.inspect", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "schematic.run_erc", "params": {"path": "schematics/rc_parity.json"}},
    ]
    payload = "\n".join(json.dumps(r) for r in reqs) + "\n"
    proc = subprocess.run(
        [str(CLI), "serve-stdio", "--workspace", str(ws_dir)],
        input=payload,
        capture_output=True,
        text=True,
        env=cli_env(),
        timeout=30,
    )
    assert proc.returncode == 0, f"serve-stdio failed: {proc.stderr}"
    lines = [json.loads(l) for l in proc.stdout.strip().splitlines() if l.strip()]
    assert len(lines) == 3
    assert all(r["result"]["ok"] for r in lines), f"serve-stdio error: {lines}"
    print("[PASS] mixsim-cli serve-stdio JSON-RPC batch")


def _test_mcp_server(ws_dir: Path) -> None:
    mcp_script = ROOT / "tools" / "mixsim_mcp_server.py"
    assert mcp_script.is_file()
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "schematic_run_erc", "arguments": {"path": "schematics/rc_parity.json"}},
        },
    ]
    payload = "\n".join(json.dumps(r) for r in reqs) + "\n"
    proc = subprocess.run(
        [sys.executable, str(mcp_script), "--workspace", str(ws_dir)],
        input=payload,
        capture_output=True,
        text=True,
        env=cli_env(),
        timeout=30,
    )
    assert proc.returncode == 0, f"MCP server failed: {proc.stderr}"
    lines = [json.loads(l) for l in proc.stdout.strip().splitlines() if l.strip()]
    assert len(lines) == 3, f"Expected 3 MCP responses (notification skipped), got {len(lines)}"
    assert lines[0]["result"]["serverInfo"]["name"] == "mixsim-mcp"
    tool_names = {t["name"] for t in lines[1]["result"]["tools"]}
    assert "schematic_apply_batch" in tool_names and "sim_run" in tool_names
    call_res = json.loads(lines[2]["result"]["content"][0]["text"])
    assert not lines[2]["result"]["isError"] and call_res["ok"] is True
    print(f"[PASS] tools/mixsim_mcp_server.py ({len(tool_names)} MCP tools)")


def _test_live_gui_sync(ws_dir: Path) -> None:
    from PyQt6.QtWidgets import QApplication
    from app import WorkspaceWindow

    app = QApplication.instance() or QApplication([])
    ws = open_workspace(ws_dir)
    ws_win = WorkspaceWindow(ws)
    assert ws_win.gui_sync is not None, "GuiSyncBridge not attached to WorkspaceWindow"

    # ui.get_state sees attached GUI
    st = _must_tool("ui.get_state", {}, ws_dir)
    assert st["attached"] is True

    sch_path = ws_dir / "schematics" / "rc_parity.json"
    wf_path = ws_dir / "runs" / "tool_out.bin"

    # Open schematic & waveform via CLI ui.* tools -> poll_once()
    _must_tool("ui.open_view", {"view": "schematic", "path": "schematics/rc_parity.json"}, ws_dir)
    _must_tool("ui.plot_signals", {"file": "runs/tool_out.bin", "signals": ["vout"], "replace": True}, ws_dir)
    _must_tool("ui.zoom_time_range", {"t_start": 0.0, "t_end": 0.5e-3}, ws_dir)
    _must_tool("ui.highlight_items", {"components": ["R1"], "nets": ["vout"]}, ws_dir)
    n_proc = ws_win.gui_sync.poll_once()
    assert n_proc == 4, f"Expected 4 IPC commands processed, got {n_proc}"

    sch_win = ws_win._schematic_wins[sch_path.resolve()]
    tab = sch_win._active_tab()
    assert tab is not None
    assert "R1" in tab.scene.error_comp_ids
    wf_win = ws_win.gui_sync._active_waveform_window()
    assert wf_win is not None
    assert abs(wf_win.canvas.x_max - 0.5e-3) < 1e-6

    # Verify remote schematic edits go onto QUndoStack and can be undone/redone
    orig_count = len(tab.doc.components)
    _must_tool(
        "schematic.place_instance",
        {"path": "schematics/rc_parity.json", "id": "R_AI", "symbol_id": "R", "value": "2.2k", "position": {"x": 240, "y": 40}},
        ws_dir,
    )
    ws_win.gui_sync.poll_once()
    assert len(tab.doc.components) == orig_count + 1
    assert any(c.id == "R_AI" for c in tab.doc.components)
    tab.undo_stack.undo()
    assert len(tab.doc.components) == orig_count
    tab.undo_stack.redo()
    assert len(tab.doc.components) == orig_count + 1

    # Verify atomic batch macro undo
    _must_tool(
        "schematic.apply_batch",
        {
            "path": "schematics/rc_parity.json",
            "ops": [
                {"op": "place_instance", "id": "C_AI", "symbol_id": "C", "value": "10n", "position": {"x": 300, "y": 40}},
                {"op": "connect_pins", "from_id": "R_AI", "from_pin": "2", "to_id": "C_AI", "to_pin": "1"},
            ],
        },
        ws_dir,
    )
    ws_win.gui_sync.poll_once()
    assert any(c.id == "C_AI" for c in tab.doc.components)
    tab.undo_stack.undo()
    assert not any(c.id == "C_AI" for c in tab.doc.components)

    # Confirm state.json reflects live highlight & waveform zoom
    st2 = _must_tool("ui.get_state", {}, ws_dir)
    assert st2["highlighted_components"] == ["R1"]
    assert abs(st2["waveform"]["x_max"] - 0.5e-3) < 1e-6

    ws_win.gui_sync.stop()
    for w in list(ws_win._schematic_wins.values()):
        for t in getattr(w, "_tabs", []):
            t.undo_stack.setClean()
        w.close()
    for w in list(ws_win._wf_wins):
        w.close()
    ws_win.close()
    app.processEvents()
    print("[PASS] live GUI sync (QUndoStack undo/redo + highlight + plot + zoom)")


def main() -> int:
    _test_tools_manifest()
    with tempfile.TemporaryDirectory(prefix="mixsim_p4_") as td:
        tmp = Path(td)
        ws_dir = _test_schematic_sim_parity(tmp)
        _test_serve_stdio(ws_dir)
        _test_mcp_server(ws_dir)
        _test_live_gui_sync(ws_dir)
    print("ALL PHASE 4 AI PARITY CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

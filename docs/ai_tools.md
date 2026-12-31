# MixSim AI Tool Layer & MCP Guide

MixSim exposes its full workspace, symbol, schematic, simulation, waveform-analysis, and live GUI-sync capabilities through a single deterministic C++20 tool dispatcher (`mixsim-cli tool`), a newline-delimited JSON-RPC stdio server (`mixsim-cli serve-stdio`), and a thin stdlib-only MCP server (`tools/mixsim_mcp_server.py`).

## Entry Points

| Mode | Command | Notes |
|------|---------|-------|
| Discover tools | `mixsim-cli tools-list` | Returns full JSON manifest matching `schemas/tools_manifest.json` |
| Single call | `mixsim-cli tool --name <cmd> [--workspace <dir>] [--args <json> \| --args-file <path>] [--dry-run]` | Emits `schemas/tool_envelope.schema.json` JSON (`ok`, `command`, `data`, `warnings`, `errors`) |
| Batch stdio JSON-RPC | `mixsim-cli serve-stdio [--workspace <dir>]` | One JSON request/response per line |
| MCP stdio server | `python tools/mixsim_mcp_server.py [--workspace <dir>]` | Exposes dot-names as `workspace_create`, etc. (accepts both forms) |

Mutating commands honor `--dry-run` (or `"dry_run": true` in args) to validate without modifying files. All workspace file paths are confined inside the workspace root (`PATH_TRAVERSAL` is rejected).

## Tool Surface

- **Workspace:** `workspace.create`, `workspace.open`, `workspace.inspect`, `workspace.list_assets`, `workspace.update_settings`, `workspace.validate`
- **Symbols & Models:** `symbol.list`, `symbol.get`, `symbol.create`, `symbol.update`, `symbol.delete`, `symbol.validate`, `model.import_spice`, `model.import_verilog`, `model.inspect_spice_subckt`, `model.inspect_verilog_ports`
- **Schematics:** `schematic.create`, `schematic.get`, `schematic.place_instance`, `schematic.move_instance`, `schematic.delete_instance`, `schematic.update_properties`, `schematic.connect_pins` (auto Manhattan HV/VH router), `schematic.add_wire`, `schematic.delete_wire`, `schematic.label_net`, `schematic.run_erc`, `schematic.export_netlist`, `schematic.apply_batch` (atomic transaction — rolls back on any error)
- **Simulation & Analysis:** `sim.compile`, `sim.run`, `sim.status`, `sim.cancel`, `waveform.list_signals`, `waveform.query` (time window + min-max decimation), `waveform.measure` (RMS, mean, min/max, rise/fall, freq, duty, delay, THD, FFT peaks, Bode, math expressions), `diagnostics.explain_error`
- **Live GUI Bridge:** `ui.get_state`, `ui.open_view`, `ui.highlight_items`, `ui.plot_signals`, `ui.zoom_time_range` (via `<workspace>/.mixsim_ipc/`, undoable on `QUndoStack`)

---

## Worked Example 1: Create Workspace & Custom `TL072` Op-Amp Symbol

```bash
# 1. Create a v2 workspace
mixsim-cli tool --name workspace.create \
  --args '{"path": "./my_ws", "name": "amp_demo"}'

# 2. Import SPICE subcircuit model into models/spice/
mixsim-cli tool --name model.import_spice --workspace ./my_ws \
  --args '{"src": "examples/workspaces/mixed_demo/models/spice/tl072.lib"}'

# 3. Inspect .subckt header ports
mixsim-cli tool --name model.inspect_spice_subckt --workspace ./my_ws \
  --args '{"file": "models/spice/tl072.lib"}'

# 4. Validate and save a custom symbol mapped to exact positional pin order
mixsim-cli tool --name symbol.create --workspace ./my_ws \
  --args-file examples/workspaces/mixed_demo/symbols/ws_opamp_tl072.symbol.json
```

Verify with `symbol.get`:

```bash
mixsim-cli tool --name symbol.get --workspace ./my_ws \
  --args '{"id": "ws:opamp:tl072"}'
```

---

## Worked Example 2: Assemble Mixed-Signal Schematic, Simulate & Measure

```bash
# 1. Import Verilog module and inspect ports via Verilator --json-only
mixsim-cli tool --name model.import_verilog --workspace ./my_ws \
  --args '{"src": "examples/workspaces/mixed_demo/models/verilog/bit_inv.sv"}'
mixsim-cli tool --name model.inspect_verilog_ports --workspace ./my_ws \
  --args '{"file": "models/verilog/bit_inv.sv"}'

# 2. Create schematic
mixsim-cli tool --name schematic.create --workspace ./my_ws \
  --args '{"path": "schematics/demo.json", "title": "RC + Inverter Demo",
           "directives": [{"type": "tran", "tstep": 1e-6, "tstop": 2e-3}]}'

# 3. Atomically place components and auto-route Manhattan wires
mixsim-cli tool --name schematic.apply_batch --workspace ./my_ws --args '{
  "path": "schematics/demo.json",
  "run_erc": true,
  "ops": [
    {"op": "place_instance", "id": "V1", "symbol_id": "V", "value": "PULSE(0 5 0 1n 1n 0.5m 1m)", "position": {"x": 0, "y": 40}, "rotation_deg": 90},
    {"op": "place_instance", "id": "R1", "symbol_id": "R", "value": "1k", "position": {"x": 80, "y": 0}},
    {"op": "place_instance", "id": "C1", "symbol_id": "C", "value": "100n", "position": {"x": 160, "y": 40}, "rotation_deg": 90},
    {"op": "place_instance", "id": "G1", "symbol_id": "GND", "position": {"x": 80, "y": 120}},
    {"op": "connect_pins", "from_id": "V1", "from_pin": "1", "to_id": "R1", "to_pin": "1", "label": "vin", "route_style": "vh"},
    {"op": "connect_pins", "from_id": "R1", "from_pin": "2", "to_id": "C1", "to_pin": "1", "label": "vout", "route_style": "hv"},
    {"op": "connect_pins", "from_id": "V1", "from_pin": "2", "to_id": "G1", "to_pin": "1", "route_style": "hv"},
    {"op": "connect_pins", "from_id": "C1", "from_pin": "2", "to_id": "G1", "to_pin": "1", "route_style": "hv"}
  ]
}'

# 4. Run simulation and inspect/measure waveforms
mixsim-cli tool --name sim.run --workspace ./my_ws \
  --args '{"schematic": "schematics/demo.json", "out": "runs/demo.bin"}'

mixsim-cli tool --name waveform.list_signals --workspace ./my_ws \
  --args '{"file": "runs/demo.bin"}'

mixsim-cli tool --name waveform.measure --workspace ./my_ws \
  --args '{"file": "runs/demo.bin", "signal": "vout"}'

mixsim-cli tool --name waveform.query --workspace ./my_ws \
  --args '{"file": "runs/demo.bin", "signals": ["vin", "vout"], "max_points": 200}'
```

When the MixSim GUI is open on the same workspace, `GuiSyncBridge` automatically receives `schematic.sync`, `schematic.apply_batch`, and `ui.*` commands via `<workspace>/.mixsim_ipc/queue.jsonl`. Remote edits are pushed onto the active tab's `QUndoStack` so they remain fully undoable.

# MixSim Phase 2 Development Specification

**Scope:** Workspace-Scoped Custom Symbol & Model Library (Analog & Digital), Unified Mixed-Signal Schematics (`ngspice` + `Verilator`), and Full AI-Operable Command & Tool Layer (100% App Parity).

---

## 1. Phase 0 Audit & Empirical Findings

### 1.1 Verified Repository Anchors
| Path | Role |
|------|------|
| `CMakeLists.txt` | C++20 build, FetchContent `Catch2 v3.7.1` and `nlohmann/json v3.11.3`, targets: `mixsim_core`, `mixsim_sim`, `mixsim-cli`, `mixsim`, `core_test`, `mixsim_unit_tests`, `mixsim_integration_tests` |
| `src/core/model/schematic_document.hpp` | Pure C++20 `SchematicDocument`, `Symbol`, `Component`, `Wire`, `Pin`, `Net`, `BridgeParams`, `SimulationDirective` (`schema_version: 1`) |
| `src/core/netlist/connectivity.{hpp,cpp}` | Disjoint-Set (Union-Find) net extractor, GND/`0` normalization, T-junction & collinear overlap handling, perpendicular crossing separation |
| `src/core/netlist/netlist_compiler.{hpp,cpp}` | SPICE netlist compiler, `parse_spice_number`, auto `adc_bridge`/`dac_bridge` injection, auto `tmax`, built-in model cards (`1N4148`, `1N4007`, `2N2222`, `2N7000`, `SW_IDEAL`) |
| `src/core/math/waveform_math.{hpp,cpp}` | Min-max decimation, cursor measurements, RMS, avg, FFT/THD, waveform expression evaluator |
| `src/sim/data_store/waveform_store.hpp` | Chunked column storage (`MXSW` v1 binary format `.bin`/`.mxsw`), analog real/complex traces, 16-byte `DigitalEvent` tracks |
| `src/sim/ngspice_driver/ngspice_driver.{hpp,cpp}` | `libngspice` wrapper with XSPICE event capture, convergence fallback presets (`default`, `gear`, `gear-reltol`, `gmin-step`, `gear-relaxed`), error translation & target extraction |
| `src/sim/verilator_driver/verilator_driver.{hpp,cpp}` | Compiles Verilog/SystemVerilog into `d_cosim` shared library (`.dll`/`.so`) via Verilator + `g++`/`clang++` |
| `src/cli/main.cpp` | Headless CLI (`--netlist`, `--verilog`, `--schematic`, `--work-dir`, `--out`, `--timing`, `--max-dt`, `--clk-hz`, `--preset`, `--no-fallback`, `--dump-netlist`, `--compile-only`) |
| `src/main.cpp` | Legacy minimal CLI kept intact for `gui/app.py` raw tools window |
| `gui/workspace.py` | Existing lightweight folder workspace (`mixsim_workspace.json`, `version: 1`, subdirs `schematics/`, `rtl/`, `sim/`) |
| `gui/app.py` | `MixSimWindow` (banner launcher), `WorkspaceWindow` (persistent asset tree), `RawToolsWindow` |
| `gui/schematic_editor.py` | PyQt6 `QGraphicsView` schematic editor (`_draw_symbol` hardcoded shapes, `QUndoStack`, property inspector, F7 simulation, inline error highlighting, multi-tab) |
| `gui/waveform_viewer.py` | PyQt6 OpenGL waveform viewer (min-max decimation, digital `0/1/X/Z`/bus tracks, dual cursors, FFT/THD/math, AC Bode, `.gtkw.json` sessions) |
| `examples/` | `rc_clk.cir`, `clk_div.v` |
| `packaging/` | Windows (`build_windows.ps1`, `mixsim.iss`, `mixsim.rc`) and Linux (`build_linux.sh`, `org.mixsim.MixSim.yml`) |
| `tests/` | `core_test.cpp`, `tests/unit/*`, `tests/integration/*`, `tests/test_waveform_viewer.py`, `tests/test_schematic_editor.py` |

### 1.2 Installed Toolchain Versions
- **CMake / Generator:** `4.3.2` / Ninja
- **C++ Compiler:** `g++ 16.1.0` (MinGW-w64 `x86_64-msvcrt-posix-seh`)
- **ngspice:** **`ngspice-45.2`** (KLU Direct Linear Solver, `libngspice-0.dll`, XSPICE scripts at `C:\tools\msys64\mingw64\share\ngspice\scripts`)
- **Verilator:** **`5.055 devel rev v5.054-720-gcc0cb5ce7 (mod)`** (`D:\Program-Files\verilator\oss-cad-suite\bin\verilator_bin.exe`)
- **Python:** `3.14.3` with `PyQt6` and `numpy`

### 1.3 Baseline Test Results (Pre-Change)
- `ctest --test-dir build --output-on-failure`: **3/3 passed**
  - `core_test`: Passed (`0.22s`)
  - `mixsim_unit_tests`: Passed (`34.66s`)
  - `mixsim_integration_tests`: Passed (`74.70s`)
- `python tests/test_waveform_viewer.py`: **ALL PHASE 3 CHECKS PASSED**
- `python tests/test_schematic_editor.py`: **ALL PHASE 4 & 5 CHECKS PASSED**

### 1.4 Critical Empirical Probes

#### Verilator Port Extraction (`--xml-only` vs `--json-only`)
- `verilator_bin.exe --xml-only` fails in Verilator 5.055:
  `%Error: Invalid option: --xml-only`
- `verilator_bin.exe --json-only -Mdir <dir> <file.v>` succeeds in **~27 ms** and writes `V<top>.tree.json` and `V<top>.tree.meta.json`, containing:
  - `modulesp[]`: module `name`, `origName`, `stmtsp[]`
  - `VAR` with `"varType": "GPARAM"`: module parameters `#(...)` with `name`, `dtypeName`, default `valuep`
  - `VAR` with `"varType": "PORT"`, `"isPrimaryIO": true`: `name`, `direction` (`INPUT`/`OUTPUT`/`INOUT`), `dtypep`, `dtypeName`
  - `miscsp[] → TYPETABLE → typesp[] → BASICDTYPE`: `addr` and bit `range` (e.g. `"3:0"` for `[3:0]`)

#### Multi-Instance `d_cosim` in `ngspice-45.2`
Empirical tests run through `mixsim-cli.exe` using `VerilatorDriver`-compiled DLLs (`div2.dll`, `inv1.dll`):

| Scenario | Result | Notes |
|----------|--------|-------|
| Single `d_cosim` (`div2.dll`) | **EXIT 0** | `analog_pts=208, traces=2, digital_tracks=2, digital_events=31, elapsed=0.0065s` |
| Single `d_cosim` + `dac_bridge` (`div2.dll → adac`) | **EXIT 0** | `analog_pts=208, traces=3, digital_tracks=2, digital_events=2` — *investigate event capture with DAC in Phase 2* |
| Two distinct DLLs chained (`div2.dll → inv1.dll`) | **CRASH `-1073741819` (`0xC0000005`)** | Access violation in `ngspice-45.2` |
| Two instances of same DLL chained (`div2.dll → div2.dll`) | **CRASH `-1073741819` (`0xC0000005`)** | Access violation in `ngspice-45.2` |
| Two distinct DLLs unchained in parallel (same `clk`, no DAC) | **CRASH `-1073741819` (`0xC0000005`)** | Access violation in `ngspice-45.2` |

### 1.5 Security & Robustness Notes Found in Audit
- `src/sim/verilator_driver/verilator_driver.cpp` invokes shell commands via `_popen`/`popen` (`exec_capture`). All identifiers passed to codegen/CLI must be strictly validated against `^[A-Za-z_][A-Za-z0-9_]*$`, and all model/source paths must be resolved and confined inside the active workspace or explicitly whitelisted library roots.
- Atomic file writes (write temp file in target directory, flush, rename/replace) should be used for all workspace, symbol, schematic, and model mutations.

---

## 2. Core Architectural Decisions

1. **Strict Decoupling:** `src/core/` (`mixsim_core`) remains pure C++20 with zero Qt/GUI/Python dependencies (only stdlib + `nlohmann/json`). Parsing, validation, connectivity, ERC, and compilation live in C++20 so CLI, GUI, tests, and AI tools share one deterministic source of truth.
2. **No Hardcoded Part Hacks:** Never hardcode `TL072` or any specific part in compiler or renderer code. All geometry, parameter substitution, SPICE binding, and Verilog binding are purely data-driven. `TL072` and custom Verilog blocks live strictly as workspace/example library assets.
3. **Single Merged Top-Level SystemVerilog Wrapper for Multi-Block Digital:**
   Because `ngspice-45.2` crashes with ≥ 2 `d_cosim` instances in one netlist:
   - Combine all `verilator_dcosim` instances in a schematic (`N ≥ 1`) into one generated `mixsim_digital_top.sv` wrapper.
   - Instantiate each block with sanitized unique names (`u_<inst_id>`) and `#(...)` parameter overrides.
   - Wire **pure digital-to-digital nets directly inside the wrapper** (no XSPICE round-trip overhead, deterministic synchronous delta cycles).
   - Expose boundary ports `<inst_id>__<port>` for every pin connecting to an analog net, clock source, or probeable boundary (preserving bus widths `[MSB:LSB]`), and record alias metadata (`<inst_id>.<port>[i]`) for waveforms.
   - Compile all unique source files + wrapper once into a single `d_cosim` shared library, cached by content hash (wrapper text + source contents + timing flag + Verilator version).
   - Keep the existing single-module compile path intact for standalone `mixsim-cli --verilog`.
4. **Backward Compatibility:**
   - Support canonical `workspace.json` (`schema_version: 2`) with `symbols/`, `models/spice/`, `models/verilog/`, `schematics/`, `runs/`.
   - Transparently load legacy `mixsim_workspace.json` (`version: 1`) workspaces, mapping `rtl/` and `sim/` subdirectories without breaking existing projects.
   - Existing `SchematicDocument` JSON (`schema_version: 1`) and bare symbol IDs (`R`, `C`, `L`, `V`, `I`, `D`, `Q`, `M`, `S`, `E`, `GND`, `CLK`, `VERILOG`) resolve cleanly to `builtin:<category>:<id>`.
   - Existing `mixsim-cli` flags, `src/main.cpp` (`mixsim`), `examples/rc_clk.cir`, `examples/clk_div.v`, and `packaging/*` remain intact.

---

## 3. Canonical JSON Schemas (`schemas/`)

### 3.1 `schemas/workspace.schema.json` (`workspace.json`, v2)
```json
{
  "schema_version": 2,
  "name": "my_project",
  "active_schematic": "schematics/main.json",
  "open_schematics": ["schematics/main.json"],
  "library_paths": ["symbols"],
  "model_paths": {
    "spice": ["models/spice"],
    "verilog": ["models/verilog"]
  },
  "default_sim": {
    "preset": "default",
    "auto_fallback": true,
    "clk_hz": 0.0,
    "max_dt": 0.0
  },
  "default_bridge": {
    "vil": 0.8,
    "vih": 2.0,
    "vol": 0.0,
    "voh": 3.3,
    "t_rise": 1e-9,
    "t_fall": 1e-9,
    "r_out": 50.0,
    "rise_delay": 1e-9,
    "fall_delay": 1e-9
  },
  "runs_dir": "runs"
}
```

### 3.2 `schemas/symbol.schema.json` (`*.symbol.json`, v1)
- **Identity & Metadata:** `schema_version`, `id` (namespaced, e.g., `ws:opamp:tl072` or `builtin:passive:R`), `name`, `category`, `description`, `tags[]`, `ref_prefix`, `domain` (`analog|digital|mixed`), `backend` (`ngspice_primitive|ngspice_model|ngspice_subckt|verilator_dcosim`)
- **Vector Shape Geometry (grid-aligned):**
  - `origin: {x, y}`, `bbox: {x, y, w, h}`, `allow_rotate`, `allow_mirror`
  - `primitives[]`: each has `type` (`line|polyline|rect|circle|ellipse|arc|polygon|text`), coordinates, `stroke_width`, `stroke_style` (`solid|dash|dot`), `color_role` (`body|accent|muted|pin`), `fill` (`none|body|accent`), optional `text` supporting dynamic tokens `{REF}`, `{VALUE}`, `{MODEL}`
- **Pins:**
  - `pins[]`: `id`, `name`, `x`, `y`, `orientation` (`left|right|top|bottom`), `direction` (`input|output|inout|power|passive`), `domain` (`analog|digital`), `width` (default 1), `msb`, `lsb`, `show_name`, `show_pin_number`, optional per-pin `bridge` override
- **Editable Instance Parameters:**
  - `params[]`: `name`, `type` (`string|float|int|bool|enum`), `default`, `unit`, `min`, `max`, `options[]`, `description`, `show_on_schematic`
- **Backend Binding (`binding`, discriminated union on `kind`):**
  - `ngspice_primitive` / `ngspice_model`: `card_template` (e.g., `{REF} {PIN:1} {PIN:2} {MODEL} {PARAMS}`), `model_name`, `inline_model` or workspace-relative `model_file`
  - `ngspice_subckt`: `subckt_name`, `inline_subckt` or workspace-relative `subckt_file`, `pin_order[]` (exact positional symbol pin IDs), `default_params {}`
  - `verilator_dcosim`: `top_module`, `inline_source` or workspace-relative `source_files[]`, `port_map[]` (`{pin_id, port_name, msb, lsb}`), `module_params {}`, `clk_hint_hz`, `bridge {}` (overrides workspace default)

### 3.3 `schemas/schematic.schema.json` (v2, superset of v1)
Retains all v1 fields (`schema_version`, `revision`, `title`, `symbols`, `components`, `wires`, `directives`, `default_bridge`, `digital_clock_hz`) and optionally supports:
- Namespaced `symbol_id` on components (bare legacy IDs resolved via built-in alias table)
- Per-component / per-pin `bridge` parameter overrides
- Optional `waveform_aliases` mapping internal node/bridge names to human-readable instance/pin/bus names

### 3.4 `schemas/tool_envelope.schema.json`
```json
{
  "ok": true,
  "command": "symbol.create",
  "data": {},
  "warnings": [],
  "errors": [
    {
      "code": "...",
      "message": "...",
      "location": { "instance_id": "", "pin_id": "", "net_name": "" },
      "suggestion": "..."
    }
  ]
}
```

### 3.5 Structured ERC Diagnostic Codes
| Code | Meaning |
|------|---------|
| `MISSING_SYMBOL` | Referenced `symbol_id` not found in workspace or built-in library |
| `MISSING_MODEL_FILE` | Referenced SPICE or Verilog file does not exist |
| `SUBCKT_PIN_MISMATCH` | `.subckt` port count or `pin_order` mapping mismatch |
| `VERILOG_PORT_MISMATCH` | Verilog port name, direction, or bit-width mismatch |
| `FLOATING_PIN` | Unconnected required pin |
| `DUPLICATE_REF` | Duplicate component reference designator |
| `MISSING_GROUND` | No ground (`0` / `GND`) reference in circuit |
| `BUS_WIDTH_MISMATCH` | Connected bus pins have incompatible widths |
| `DIGITAL_DRIVER_CONFLICT` | Multiple digital outputs driving the same net |
| `SHORT_CIRCUIT` | Shorted or parallel ideal voltage sources |
| `INVALID_BRIDGE_CONFIG` | Invalid A2D/D2A thresholds/delays/resistance |
| `UNPOWERED_SUBCKT` | Subcircuit power pin unconnected or unpowered |
| `PATH_TRAVERSAL` | File path escapes active workspace or allowed roots |
| `INVALID_SCHEMA` | JSON validation failure against versioned schema |
| `SIM_ERROR` | Runtime `ngspice`/`Verilator` failure |

---

## 4. Exact File Map

### New Files
| File | Phase | Responsibility |
|------|-------|----------------|
| `schemas/workspace.schema.json` | 1 | JSON Schema v2 for `workspace.json` |
| `schemas/symbol.schema.json` | 1 | JSON Schema v1 for custom symbol definitions |
| `schemas/schematic.schema.json` | 1 | JSON Schema v2 (superset of v1) for schematics |
| `schemas/tool_envelope.schema.json` | 1 | Unified CLI/MCP tool request/response envelope |
| `schemas/tools_manifest.json` | 4 | Exported schema manifest for all AI tools |
| `src/core/model/symbol_definition.{hpp,cpp}` | 1 | Universal symbol data model, declarative vector primitives, pins, typed params, backend bindings, validators, built-in symbol registry |
| `src/core/workspace/workspace.{hpp,cpp}` | 1 | Workspace lifecycle (`workspace.json` + legacy `mixsim_workspace.json`), path-confinement guard, atomic file writes, asset enumeration |
| `src/core/netlist/spice_model_parser.{hpp,cpp}` | 1 | `.subckt`/`.model` parser, header port extraction, nested `.subckt`/`.include` resolution, pin-order validator |
| `src/sim/verilator_driver/verilog_inspector.{hpp,cpp}` | 1 | Verilator `--json-only` AST parser for module name, `GPARAM` params, scalar/bus `PORT` extraction (with `Vlng.h` fallback) |
| `src/sim/verilator_driver/multi_block_wrapper.{hpp,cpp}` | 2 | Generates merged `mixsim_digital_top.sv` + hash-cached single `d_cosim` build |
| `src/cli/tool_dispatch.{hpp,cpp}` | 1/4 | Headless JSON tool registry (`mixsim-cli tool`, `tools-list`, stdio JSON-RPC batch mode) |
| `gui/symbol_editor.py` | 3 | Interactive PyQt6 Symbol Editor (grid-snapped vector canvas, `QUndoStack`, pin tool, quick templates, binding inspector, port/pin auto-detect, live C++ validate & save) |
| `gui/gui_sync.py` | 4 | Local IPC/command-queue bridge applying AI edits as undoable `QUndoStack` commands, auto-refreshing library/canvas/waveform views |
| `tools/mixsim_mcp_server.py` | 4 | Thin Python MCP stdio server wrapping `mixsim-cli tool` + JSON Schemas |
| `docs/ai_tools.md` | 4 | Concise agent guide with 2 worked examples (`TL072` symbol + mixed-signal assembly/sim) |
| `examples/workspaces/mixed_demo/` | 2/3 | Sample workspace assets including `TL072` `.subckt` + symbol JSON and custom Verilog counter/divider symbol |
| `tests/unit/test_workspace_and_symbols.cpp` | 1 | Catch2 tests: workspace CRUD, path traversal rejection, symbol validators, `.subckt` parser, Verilator `--json-only` inspector |
| `tests/integration/test_custom_mixed_signal.cpp` | 2 | Catch2 tests: `TL072` op-amp (DC/AC/tran), custom Verilator bus block, unified mixed-signal (A2D + D2A + 2 digital instances), negative ERC tests |
| `tests/test_symbol_editor.py` | 3 | PyQt6 offscreen checks for Workspace Manager, Symbol Editor, declarative rendering, library refresh |
| `tests/test_ai_parity.py` | 4 | End-to-end headless AI parity + MCP server + live GUI sync (`QUndoStack`) test |

### Modified Files
| File | Phase | Changes |
|------|-------|---------|
| `CMakeLists.txt` | 1–4 | Add new `.cpp` sources to `mixsim_core`, `mixsim_sim`, `mixsim-cli`, and test executables; install `schemas/` |
| `src/core/model/schematic_document.hpp` | 2 | Namespaced `symbol_id` resolution, optional pin/component bridge overrides, `waveform_aliases` metadata |
| `src/core/netlist/connectivity.{hpp,cpp}` | 2 | Endpoint classification (`analog`, `digital_in`, `digital_out`, `digital_inout`, `power`, `ground`), bus widths, structured ERC codes/suggestions |
| `src/core/netlist/netlist_compiler.{hpp,cpp}` | 2 | Workspace symbol resolution, deduplicated `.include`/`.lib`/inline `.subckt`/`.model` emission, positional `pin_order` `X...` emission, multi-block Verilog wrapper handoff, bus-width A2D/D2A bridging, full ERC |
| `src/sim/verilator_driver/verilator_driver.{hpp,cpp}` | 1–2 | Content-hash build cache, safe argument/path validation, multi-block wrapper compilation, improved bus bit handling in `cosim_shim.cpp` |
| `src/sim/data_store/waveform_store.hpp` | 2 | Optional signal alias/bus metadata (backward-compatible MXSW v1 reader; optional sidecar JSON or trailer) |
| `src/cli/main.cpp` | 1/4 | Add `--workspace <dir>`, `--json`, `tool`, `tools-list`, `serve-stdio` while preserving all existing flags |
| `gui/workspace.py` | 3 | Support `workspace.json` (v2) + legacy `mixsim_workspace.json`, `symbols/`, `models/spice/`, `models/verilog/`, `runs/` |
| `gui/app.py` | 3–4 | Upgrade `WorkspaceWindow` tree (Symbols, SPICE Models, Verilog Models, Schematics, Runs/Waveforms), add Symbol Editor actions, attach live GUI sync listener |
| `gui/schematic_editor.py` | 3–4 | Declarative vector shape renderer, workspace Symbol Library browser with live reload, dynamic custom-parameter Property Inspector, structured ERC highlighting with suggestions, `QUndoStack` remote edit adapter |
| `gui/waveform_viewer.py` | 4 | Display alias/bus metadata cleanly and expose programmatic plot/zoom hooks for GUI sync |

---

## 5. AI-Parity Tool Matrix

| Domain | Commands (`mixsim-cli tool --name <cmd>` & MCP) | Phase |
|--------|------------------------------------------------|-------|
| **Workspace** | `workspace.create`, `workspace.open`, `workspace.inspect`, `workspace.list_assets`, `workspace.update_settings`, `workspace.validate` | 1 |
| **Symbols & Models** | `symbol.list`, `symbol.get`, `symbol.create`, `symbol.update`, `symbol.delete`, `symbol.validate`, `model.import_spice`, `model.import_verilog`, `model.inspect_spice_subckt`, `model.inspect_verilog_ports` | 1 |
| **Schematics** | `schematic.create`, `schematic.get`, `schematic.place_instance`, `schematic.move_instance`, `schematic.delete_instance`, `schematic.update_properties`, `schematic.connect_pins` (auto Manhattan router), `schematic.add_wire`, `schematic.delete_wire`, `schematic.label_net`, `schematic.run_erc`, `schematic.export_netlist`, `schematic.apply_batch` (atomic transaction) | 4 (core ERC/export in 2) |
| **Simulation & Analysis** | `sim.compile`, `sim.run` (preset, fallback, timing, `max_dt`, `clk_hz`), `sim.status`, `sim.cancel`, `waveform.list_signals`, `waveform.query` (time window + decimation), `waveform.measure` (RMS, mean, min/max, rise/fall, freq, duty, delay, THD, FFT peaks, Bode gain/phase/cutoff, math expressions), `diagnostics.explain_error` | 4 |
| **GUI Bridge** | `ui.get_state`, `ui.open_view`, `ui.highlight_items`, `ui.plot_signals`, `ui.zoom_time_range` | 4 |
| **Discovery** | `tools.list` (exports full JSON Schema manifest) | 1/4 |

---

## 6. Phased Execution Plan

### Phase 1 — Workspace Model & Universal Symbol/Model Core (`mixsim_core` + `mixsim_sim` + CLI)
- Add central JSON Schemas in `schemas/`.
- Implement `Workspace` (`workspace.json` v2 + legacy `mixsim_workspace.json`), atomic writes, and path-confinement guard.
- Implement universal `SymbolDefinition` (metadata, grid-aligned vector primitives, pins, typed params, discriminated backend binding) and validators + built-in symbol registry.
- Implement `spice_model_parser` (`.subckt`/`.model` parsing, port extraction, pin-order validation, nested `.include`/`.subckt` detection).
- Implement `verilog_inspector` (Verilator `--json-only` AST parsing with `Vlng.h` fallback).
- Wire `workspace.*`, `symbol.*`, `model.*`, and `tools.list` into `mixsim-cli tool`.
- **Gate:** Build + Catch2 `test_workspace_and_symbols.cpp` + full CTest regression pass.

### Phase 2 — Mixed-Signal Compiler, Multi-Block `Verilator`/`d_cosim`, A2D/D2A Auto-Bridging & ERC
- Upgrade `SchematicDocument`, `connectivity`, and `netlist_compiler` for namespaced symbol resolution, deduplicated `.include`/`.lib`/inline `.subckt`/`.model` emission, and exact positional `X...` pin ordering.
- Implement `multi_block_wrapper` generating merged `mixsim_digital_top.sv` with hash-cached single `d_cosim` compilation and boundary port alias metadata.
- Investigate and verify the `d_cosim` + `dac_bridge` event capture behavior observed in Phase 0.
- Upgrade A2D/D2A auto-bridging for per-pin/per-symbol/workspace thresholds, bus-width matching, and clock-aware `max_dt`.
- Implement full structured ERC diagnostics (`severity`, `code`, `message`, `instance_id`, `pin_id`, `net_name`, `suggestion`).
- Preserve human-readable signal/bus aliases in `.bin`/`.mxsw` metadata.
- **Gate:** `TL072` op-amp (DC/AC/tran), custom Verilator bus block, unified mixed-signal schematic (A2D + D2A + ≥2 digital instances), negative ERC tests, and full CTest pass.

### Phase 3 — PyQt6 Workspace Window, Symbol Editor & Mixed-Signal Schematic Editor Updates
- Update `gui/workspace.py` and `gui/app.py` for v2 workspaces and full asset tree (Symbols, SPICE Models, Verilog Models, Schematics, Runs/Waveforms).
- Build `gui/symbol_editor.py`: grid-snapped vector shape canvas (`QUndoStack`), pin tool, quick templates (blank IC, op-amp triangle, logic block, passive), backend binding inspector, auto-detect `.subckt`/Verilog ports, live pin-mapping checks, real C++ Validate & Save.
- Update `gui/schematic_editor.py`: declarative vector shape renderer, live-refreshing Symbol Library browser, dynamic custom-parameter Property Inspector, inline ERC highlighting with suggestions.
- **Gate:** `tests/test_symbol_editor.py`, `tests/test_schematic_editor.py`, `tests/test_waveform_viewer.py` all pass.

### Phase 4 — AI-Operable Command Layer, MCP Server & Live GUI Sync
- Complete full tool surface in `src/cli/tool_dispatch.{hpp,cpp}` (`schematic.*` including atomic `schematic.apply_batch` with auto Manhattan routing, `sim.*`, `waveform.*`, `diagnostics.explain_error`, `ui.*`, `--dry-run`, `serve-stdio`).
- Export `schemas/tools_manifest.json`.
- Build thin `tools/mixsim_mcp_server.py` (Python stdio transport wrapping `mixsim-cli tool` + JSON Schemas).
- Build `gui/gui_sync.py` applying remote AI edits as undoable `QUndoStack` commands and auto-refreshing Symbol Library, Schematic Canvas, and Waveform Viewer.
- Write `docs/ai_tools.md` with 2 worked examples (`TL072` symbol creation + mixed-signal assembly/simulation).
- **Gate:** End-to-end `tests/test_ai_parity.py` (full pipeline via tool layer matching direct CLI metrics + live GUI `QUndoStack` sync verification) and full regression suite pass.

### Phase 5 — Overall Stability, Hardening & Release Readiness
- **Stress & Soak Testing:** Run repeated back-to-back mixed-signal simulations (in-process `ngspice` reloads, multi-block Verilator cache hits/invalidations, large waveforms) to catch memory leaks, dangling handles, state bleed between runs, or crashes.
- **Fault Injection & Error Recovery:** Exercise malformed JSON, truncated `.bin`/`.mxsw` files, missing/corrupted `.subckt`/`.v` sources, path traversal attempts, shell metacharacters in names/paths, simulation timeouts/cancellation, and non-convergent circuits — confirm clean recovery and actionable diagnostics with zero hangs or crashes.
- **Cross-Platform & Packaging Audit:** Verify path separators, `.dll`/`.so` resolution, `schemas/` and `tools/` install rules in `CMakeLists.txt`, and compatibility with `packaging/build_windows.ps1` and `packaging/build_linux.sh`.
- **Full Regression & Clean-Build Pass:** Rebuild cleanly from scratch (no stale cache), run full CTest suite, all Python test suites (`test_waveform_viewer.py`, `test_schematic_editor.py`, `test_symbol_editor.py`, `test_ai_parity.py`), and verify `examples/rc_clk.cir`, `examples/clk_div.v`, and `examples/workspaces/mixed_demo/` end to end.
- **Bug Fix Sweep:** Resolve any remaining warnings, UI rough edges, flaky tests, or edge-case regressions surfaced during hardening.
- **Gate:** Zero crashes/hangs across stress and fault-injection tests, clean full rebuild, 100% pass across all C++ and Python test suites, and documented known limitations.

---

## 7. Acceptance Criteria Checklist
1. **Regression & Backward Compatibility:** All pre-existing CTest suites, `tests/test_waveform_viewer.py`, `tests/test_schematic_editor.py`, `examples/rc_clk.cir`, and `examples/clk_div.v` pass unchanged.
2. **Custom Analog Symbol (`TL072`):** Workspace `.subckt TL072` + custom op-amp triangle symbol with mapped pins (`IN+`, `IN-`, `VCC+`, `VCC-`, `OUT`) simulates accurately in DC/AC/transient analyses.
3. **Custom Digital Symbol (`Verilator`):** Imported Verilog module with scalar + bus ports, auto-extracted via `--json-only`, compiles to `d_cosim` with exact expected logic transitions and bus values.
4. **Unified Mixed-Signal Schematic:** Single schematic combining analog stage (`TL072`/RC) driving Verilator block via auto-injected A2D, Verilator output driving analog load via auto-injected D2A, and ≥2 digital instances with zero collisions and synchronized analog + digital `0/1/X/Z`/bus traces.
5. **ERC & Negative Tests:** Structured errors (no crash, no silent corruption) for wrong `.subckt` pin count/order, missing model file, Verilog port/width mismatch, floating required pins, duplicate refs, missing ground, and path traversal attempts.
6. **End-to-End AI Parity:** Full pipeline executed strictly through `mixsim-cli tool` / MCP server matches direct CLI results, and attached GUI applies edits as undoable `QUndoStack` commands.
7. **Overall Stability & Clean Rebuild:** Clean rebuild, repeated soak/stress runs, fault-injection recovery tests, and all C++/Python test suites pass with zero crashes, hangs, or silent corruption.

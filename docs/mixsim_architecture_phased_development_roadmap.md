# MixSim: Advanced Architecture & Phased Development Roadmap

**Goal:** Build a rock-solid, ADS-grade smooth Mixed-Signal Electronic Design Automation (EDA) desktop application using a decoupled Wrapper Architecture around `ngspice` (Analog) and `Verilator` (Digital).

---

## 1. Core Architectural Philosophy (Anti-Spaghetti Design)

To achieve the responsiveness and usability of **Keysight ADS**—and to prevent architectural collapse during rapid AI-assisted development—the codebase must enforce **strict separation of concerns**. The UI must *never* directly invoke simulation APIs, and the simulation engine must *never* depend on Qt or GUI headers.

### Architectural Pattern: Decoupled Data-Driven IDE
1. **Single Source of Truth (`SchematicDocument`):** Every circuit exists as a clean, serializable in-memory graph (JSON-backed). Both the Schematic Editor and the Netlist Compiler read/write to this model.
2. **Asynchronous Worker Pool:** `libngspice` and `Verilator` compilation run exclusively on background worker threads. The GUI thread runs at a locked 60+ FPS, receiving throttled telemetry updates via lock-free ring buffers.
3. **Zero-Copy Waveform Streaming:** Instead of passing millions of `std::vector` copies between threads, simulation data is written to a memory-mapped binary store or chunked column-oriented buffer (`WaveformStore`).

### Directory Structure

```text
mixsim/
├── CMakeLists.txt
├── src/
│   ├── core/                  # Pure C++20 (Zero GUI dependencies)
│   │   ├── model/             # Circuit graph, Components, Pins, Nets, Params
│   │   ├── netlist/           # Graph-to-SPICE & A2D/D2A Bridge Compiler
│   │   ├── project/           # JSON serialization, workspace management
│   │   └── math/              # FFT, RMS, THD, interpolation, expression parser
│   ├── sim/                   # Simulation Engine Layer (Pure C++20)
│   │   ├── engine_interface.hpp
│   │   ├── ngspice_driver/    # libngspice callbacks, d_cosim, convergence manager
│   │   ├── verilator_driver/  # Background Verilog-to-SO compiler & runner
│   │   └── data_store/        # High-speed chunked waveform storage (Analog + Digital)
│   └── ui/                    # Qt 6 / OpenGL Presentation Layer
│       ├── main_window/       # Docking layout (ADS-style workspaces)
│       ├── schematic/         # QGraphicsView canvas, Grid, Smart Orthogonal Router
│       ├── waveform/          # Hardware-accelerated plotter (ImPlot / QCustomPlot + OpenGL)
│       └── console/           # Smart error translator & simulation progress bar
└── tests/                     # Rigorous CTest / Catch2 Automated Verification Suite
    ├── unit/                  # Netlist, A2D/D2A math, FFT accuracy
    ├── integration/           # Headless co-simulation & convergence stress tests
    └── golden_waveforms/      # Reference datasets for regression testing
```

---

## 2. Achieving "Keysight ADS-Level" Smoothness

What makes Keysight ADS feel effortless compared to raw open-source tools is **workflow ergonomics and visual performance**. Build these principles in from Day 1:

* **Non-Blocking Everything:** Compiling a Verilog module or running a 10-second transient sweep must never freeze the canvas.
* **Parameter Sweeps & Tuning Variables:** Support `VAR` blocks natively in the `SchematicDocument` so users can define variables like `R_load = 1k` and sweep them cleanly.
* **Hardware-Accelerated Waveform Rendering:** Use **Level-of-Detail (LoD) / Min-Max Decimation** on waveform arrays. If there are 5,000,000 points on a 1,920-pixel screen, draw only the `(min, max)` envelope per horizontal pixel bucket. This guarantees instant zooming and panning.
* **Smart Error Translator:** Intercept `ngspice` stderr strings (e.g., `doAnalyses: TRAN: Timestep too small`) and map them to actionable UI cards with one-click fixes (e.g., *"Switch integration method to Gear"* or *"Enable Gmin stepping"*).

---

## 3. Phased Execution Roadmap

### Phase 1: The Headless Co-Simulation Core (CLI & Data Store)
**Objective:** Prove that analog and digital engines can synchronize reliably with zero GUI.

* **Step 1.1:** Set up CMake with C++20, fetching `Catch2` (testing) and `nlohmann/json`. Link against `libngspice` (`sharedspice.h`).
* **Step 1.2:** Implement `NgspiceDriver` implementing the required C callbacks (`SendChar`, `SendStat`, `ControlledExit`, `SendData`, `SendInitData`).
* **Step 1.3:** Implement `VerilatorDriver` that takes a `.v` file, invokes `verilator --cc --build` in a subprocess to produce a shared library (`.so`/`.dll`), and wraps it for `ngspice`'s XSPICE `d_cosim` or external step callbacks.
* **Step 1.4:** Build the `WaveformStore` (column-oriented, chunked memory buffer supporting both continuous `double` analog traces and timestamped `(time, logic_state)` digital event arrays).
* **Step 1.5:** Build a minimal CLI runner: `mixsim-cli --netlist test.cir --verilog ctrl.v --out result.bin`.

### Phase 2: The Circuit Data Model & Netlist Compiler
**Objective:** Create the deterministic bridge between any visual schematic and the simulation engines.

* **Step 2.1:** Define immutable/versioned data structures in `src/core/model/`: `Component`, `Symbol`, `Pin`, `Wire`, `Net`, and `SimulationDirective` (`.tran`, `.ac`, `.dc`, `VAR`).
* **Step 2.2:** Implement Union-Find (Disjoint Set Union) connectivity extraction to convert overlapping wires and pin coordinates into electrically unique `Net` IDs (resolving `GND` / `0` strictly).
* **Step 2.3:** Implement the **Smart Bridge Injector** in the Netlist Compiler: whenever a digital pin connects to an analog net, automatically insert an A2D or D2A bridge model with configurable $V_{IL}, V_{IH}, V_{OL}, V_{OH}, t_{rise}, t_{fall}$, and $R_{out}$.
* **Step 2.4:** Implement automatic `tmax` calculation for `.tran` directives based on the highest-frequency digital clock/event in the design.

### Phase 3: The High-Speed Waveform Analyzer (Data Display)
**Objective:** Build an ADS-style "Data Display" window that handles millions of points effortlessly.

* **Step 3.1:** Create a Qt 6 application with a modern dark-mode docking layout (`QDockWidget` or `Qt-Advanced-Docking-System`).
* **Step 3.2:** Integrate an OpenGL-backed plotting widget (e.g., `ImPlot` via QOpenGLWidget, or `QCustomPlot` with OpenGL acceleration).
* **Step 3.3:** Implement **Min-Max Decimation** in the plot renderer so panning/zooming 10M+ points stays locked at 60 FPS.
* **Step 3.4:** Add stacked **Digital Logic Tracks** (`0/1/X/Z` and hex/dec buses) synchronized strictly to the analog X-axis (Time).
* **Step 3.5:** Implement Dual Cursors ($\Delta t, \Delta V, 1/\Delta t$) and a Math Expression Evaluator (`src/core/math/`) supporting `FFT`, `THD`, `RMS`, `dB20()`, and cross-trace arithmetic (`V(out) - V(in)`).

### Phase 4: The ADS-Grade Schematic Editor
**Objective:** Deliver a fluid, bug-free drawing experience connected directly to the `SchematicDocument`.

* **Step 4.1:** Build a `QGraphicsView` canvas with infinite panning, smooth cursor-centered zoom, and strict grid snapping (e.g., 10px / 100mil logical grid).
* **Step 4.2:** Implement a **Command Pattern (Undo/Redo stack)** (`QUndoStack`) for *every* mutation (move, rotate, wire, delete, edit property).
* **Step 4.3:** Implement **Orthogonal (Manhattan) Smart Wiring**: clicking a pin starts a wire preview that automatically bends cleanly at $90^\circ$ angles and auto-terminates upon touching another pin or wire (creating a junction dot).
* **Step 4.4:** Implement a live **Property Inspector** sidebar (double-click or click any part to edit resistance, SPICE model, or Verilog file path) and a Symbol Library panel.
* **Step 4.5:** Wire the "Simulate (F7)" button to compile the `SchematicDocument` via Phase 2, execute asynchronously via Phase 1, and auto-refresh Phase 3's Data Display.

### Phase 5: Hardening, Convergence Manager & Packaging
**Objective:** Make the tool reliable for real-world industrial circuits.

* **Step 5.1:** Implement automatic convergence fallback presets (e.g., retry with `method=gear`, adjusted `reltol=1e-3`, or `gmin` stepping) when `ngspice` fails.
* **Step 5.2:** Add a **Smart Error Console** that highlights offending components on the schematic when netlist or convergence errors reference a specific node/element.
* **Step 5.3:** Package cross-platform builds (AppImage/Flatpak for Linux; self-contained installer bundling `ngspice.dll`, `verilator`, and lightweight MinGW-w64 toolchain for Windows).

---

## 4. Rigorous High-Precision Verification Test Suite

To prevent silent inaccuracies or regressions during rapid development, every phase must pass these **strict quantitative tests** automatically in `ctest`.

### A. Analog Precision & Engine Verification
| Test ID | Test Circuit / Scenario | Pass Criteria (Strict Tolerance) |
| :--- | :--- | :--- |
| **ANA-01** | **RC Step Response** ($R=1\,\text{k}\Omega, C=1\,\mu\text{F}, V_{in}=5\,\text{V}$) | Transient voltage at $t = \tau = 1\,\text{ms}$ must equal $5(1 - e^{-1}) \approx 3.1606\,\text{V}$ within **$< 0.1\%$ error**. |
| **ANA-02** | **2nd-Order Sallen-Key Low-Pass Filter (AC Sweep)** | $-3\,\text{dB}$ cutoff frequency $f_c$ and phase shift ($-90^\circ$) must match analytical transfer function within **$< 0.5\%$**. |
| **ANA-03** | **Diode Bridge Rectifier + Filter Cap (Nonlinear)** | Peak ripple voltage and steady-state DC average must match golden `ngspice` reference within **$< 0.5\%$** with zero convergence failures. |
| **ANA-04** | **FFT & THD Accuracy** (Pure $1\,\text{kHz}$ sine + $5\%$ 3rd harmonic) | Computed `THD` must equal **$5.00\% \pm 0.05\%$** and fundamental peak must sit at $1000\,\text{Hz} \pm 0.1\,\text{Hz}$. |

### B. Mixed-Signal Synchronization & Co-Simulation Tests
| Test ID | Test Circuit / Scenario | Pass Criteria (Strict Tolerance) |
| :--- | :--- | :--- |
| **MIX-01** | **Clock Edge Integrity (Anti-Skip Test)** | Digital clock at $10\,\text{MHz}$ feeding an analog RC load with a slow analog transient time-constant. **0 missed edges** over $1,000$ consecutive cycles. |
| **MIX-02** | **A2D Threshold Hysteresis & Delay** | Slow triangle wave ($0 \to 5\,\text{V}$) driving a digital Schmitt/Buffer bridge with $V_{IL}=1.5\,\text{V}, V_{IH}=3.0\,\text{V}$. Logic transitions must occur within **$\pm 1\,\text{ns}$** of exact threshold crossings. |
| **MIX-03** | **Closed-Loop Digital PWM Buck Converter** | Analog buck stage ($L, C, \text{MOSFET}$, diode) controlled by a Verilog PWM feedback loop via ADC comparator. Output must regulate to target $3.30\,\text{V} \pm 2\%$ without `Timestep too small` crash. |
| **MIX-04** | **Memory & Performance Stress Test** | Run a $10\,\text{ms}$ transient yielding $> 2,000,000$ analog points. Total memory footprint must remain bounded and UI frame-time during pan/zoom must stay **$< 16.6\,\text{ms}$ (60 FPS)**. |

### C. Netlist Compiler & Schematic Integrity Tests
| Test ID | Test Scenario | Pass Criteria |
| :--- | :--- | :--- |
| **NET-01** | **Floating Node Detection** | Circuit with an unconnected resistor pin must **fail gracefully** with a structured error pointing to the exact `ComponentID` and `PinID`, never crashing `ngspice`. |
| **NET-02** | **Undo/Redo Determinism** | Perform 100 random schematic mutations (wire, move, rotate, delete), then undo 100 times. Serialized JSON must be **byte-for-byte identical** to the initial state. |
| **NET-03** | **Short-Circuit & Ground Validation** | Circuit missing a `GND` reference must be caught by the Netlist Compiler prior to spawning the simulation thread. |

---

## 5. Golden Rules for Vibe Coding This Project

1. **Never ask the AI to "build the whole phase at once."** Prompt step-by-step (e.g., *"Implement Step 1.2: write `NgspiceDriver` matching `engine_interface.hpp` with thread-safe callbacks"*).
2. **Test Before UI:** Do not start Phase 3 or 4 until tests `ANA-01` through `MIX-03` pass cleanly in the CLI.
3. **Lock Interfaces Early:** Once `src/core/model/` headers and `engine_interface.hpp` are written, explicitly instruct your AI coding assistant: *"Do not modify these interface headers; only implement against them."*
#pragma once

#include "core/model/schematic_document.hpp"
#include "core/netlist/connectivity.hpp"

#include <map>
#include <optional>
#include <string>
#include <vector>

namespace mixsim::core {

class Workspace;

struct InjectedBridge {
    enum class Kind : uint8_t { A2D, D2A };

    Kind kind = Kind::A2D;
    std::string instance_name;
    std::string model_name;
    std::string analog_net;
    std::string digital_net;
    std::string internal_node; // non-empty when D2A inserts series R_out resistor
    std::string resistor_name; // non-empty when D2A inserts series R_out resistor
    std::string component_id;
    std::string pin_id;
    BridgeParams params{};
};

struct DigitalPortConnection {
    std::string pin_id;
    std::string port_name;
    PinDirection direction = PinDirection::Input;
    int msb = 0;
    int lsb = 0;
    std::string net_name;          // resolved schematic net name
    std::string spice_node;        // emitted SPICE node for boundary ports
    bool is_internal_only = false; // true when net only connects digital-to-digital inside wrapper

    [[nodiscard]] int width() const noexcept {
        return (msb >= lsb ? (msb - lsb) : (lsb - msb)) + 1;
    }
};

struct DigitalInstanceSpec {
    std::string instance_id;
    std::string symbol_id;
    std::string top_module;
    std::vector<std::string> source_files; // resolved absolute paths
    std::string inline_source;
    std::map<std::string, std::string> module_params;
    double clk_hint_hz = 0.0;
    std::vector<DigitalPortConnection> ports;
};

struct CompileOptions {
    // When set, overrides doc.default_bridge as the base bridge configuration.
    std::optional<BridgeParams> default_bridge;
    bool allow_missing_ground = false;
    bool strict_floating_pins = true;
    bool auto_tmax = true;
    int tmax_samples_per_period = 10;
    // Optional active workspace for resolving ws:... symbols and confined model/source files.
    const Workspace* workspace = nullptr;
    // Optional base directory for resolving relative verilog_path when workspace is null.
    std::string base_dir;
    // Optional map: component_id (or verilog_path) -> compiled .dll/.so path for single d_cosim.
    std::map<std::string, std::string> compiled_verilog_paths;
    // Optional pre-compiled single merged d_cosim library path for all digital_instances.
    std::string merged_verilog_dcosim_path;
    // When true, emit merged multi-block d_cosim device even for 1 Verilog instance.
    bool force_merged_verilog = false;
};

struct CompiledNetlist {
    bool ok = false;
    std::string spice_text;
    std::vector<Net> nets;
    std::vector<InjectedBridge> bridges;
    std::vector<CompileDiagnostic> diagnostics;
    std::vector<DigitalInstanceSpec> digital_instances;
    std::vector<std::string> digital_wrapper_in_nodes;
    std::vector<std::string> digital_wrapper_out_nodes;
    bool uses_merged_verilog = false;
    std::map<std::string, std::string> waveform_aliases;
    std::map<std::string, std::vector<std::string>> bus_metadata;
    double computed_tmax = 0.0;
    double max_digital_clock_hz = 0.0;
};

// Parse SPICE engineering numbers (e.g. "10k", "1Meg", "47u", "5n", "3.3V", "10MHz").
// Careful: SPICE "m"/"M" means milli (1e-3), "meg"/"Meg" means mega (1e6).
std::optional<double> parse_spice_number(const std::string& text) noexcept;

// Format a floating-point value in locale-independent compact SPICE notation.
std::string format_spice_number(double value);

// Compile a SchematicDocument into a validated ngspice/XSPICE netlist:
//   1. Resolve workspace/builtin symbols and validate model files & bindings.
//   2. Extract nets via Union-Find (resolving GND / 0 strictly).
//   3. Validate ERC rules (floating pins, ground, short circuits, bus widths, subckt/verilog bindings).
//   4. Inject A2D (adc_bridge) and D2A (dac_bridge + optional series R_out) bridges.
//   5. Compute automatic tmax for .tran directives from highest digital clock/event rate.
CompiledNetlist compile_netlist(const SchematicDocument& doc,
                                const CompileOptions& opts = {});

} // namespace mixsim::core

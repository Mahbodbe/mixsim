#pragma once

#include "core/model/schematic_document.hpp"
#include "core/netlist/connectivity.hpp"

#include <map>
#include <optional>
#include <string>
#include <vector>

namespace mixsim::core {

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

struct CompileOptions {
    // When set, overrides doc.default_bridge as the base bridge configuration.
    std::optional<BridgeParams> default_bridge;
    bool allow_missing_ground = false;
    bool strict_floating_pins = true;
    bool auto_tmax = true;
    int tmax_samples_per_period = 10;
    // Optional map: component_id (or verilog_path) -> compiled .dll/.so path for d_cosim.
    std::map<std::string, std::string> compiled_verilog_paths;
};

struct CompiledNetlist {
    bool ok = false;
    std::string spice_text;
    std::vector<Net> nets;
    std::vector<InjectedBridge> bridges;
    std::vector<CompileDiagnostic> diagnostics;
    double computed_tmax = 0.0;
    double max_digital_clock_hz = 0.0;
};

// Parse SPICE engineering numbers (e.g. "10k", "1Meg", "47u", "5n", "3.3V", "10MHz").
// Careful: SPICE "m"/"M" means milli (1e-3), "meg"/"Meg" means mega (1e6).
std::optional<double> parse_spice_number(const std::string& text) noexcept;

// Format a floating-point value in locale-independent compact SPICE notation.
std::string format_spice_number(double value);

// Compile a SchematicDocument into a validated ngspice/XSPICE netlist:
//   1. Extract nets via Union-Find (resolving GND / 0 strictly).
//   2. Validate floating pins (NET-01), ground reference, and short circuits (NET-03).
//   3. Inject A2D (adc_bridge) and D2A (dac_bridge + optional series R_out) bridges.
//   4. Compute automatic tmax for .tran directives from highest digital clock/event rate.
CompiledNetlist compile_netlist(const SchematicDocument& doc,
                                const CompileOptions& opts = {});

} // namespace mixsim::core

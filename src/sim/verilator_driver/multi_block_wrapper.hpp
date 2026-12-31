#pragma once

#include "core/netlist/netlist_compiler.hpp"

#include <map>
#include <string>
#include <vector>

namespace mixsim::sim {

struct MultiBlockCompileOptions {
    std::string cache_dir;          // directory for content-hash cached builds
    bool enable_timing = false;
    std::vector<std::string> include_dirs;
};

struct MultiBlockCompileResult {
    bool ok = false;
    std::string wrapper_sv_text;
    std::string wrapper_sv_path;
    std::string library_path;       // forward-slash path suitable for ngspice d_cosim
    std::string content_hash;
    bool cache_hit = false;
    // Exact MSB-first SPICE node lists matching Verilator's compiled Vlng.h port order.
    std::vector<std::string> input_spice_nodes;
    std::vector<std::string> output_spice_nodes;
    std::map<std::string, std::string> signal_aliases;
    std::map<std::string, std::vector<std::string>> bus_metadata;
    std::string error_message;
};

// Generate and hash-cache-compile a single merged SystemVerilog wrapper (`mixsim_digital_top.sv`)
// containing all `verilator_dcosim` instances in a schematic.
// Workaround for ngspice-45.2 crashing when >= 2 d_cosim instances coexist in one netlist.
[[nodiscard]] MultiBlockCompileResult compile_multi_block_digital(
    const std::vector<mixsim::core::DigitalInstanceSpec>& instances,
    const MultiBlockCompileOptions& opts = {});

// Replace the `adigital_top ... digital_top_mod` device line and d_cosim path in a compiled netlist
// using the exact Vlng.h-ordered input/output node lists from `compile_multi_block_digital`.
[[nodiscard]] std::string bind_multi_block_d_cosim(const std::string& netlist_text,
                                                   const MultiBlockCompileResult& mod);

} // namespace mixsim::sim

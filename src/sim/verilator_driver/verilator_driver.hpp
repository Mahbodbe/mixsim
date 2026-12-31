#pragma once

#include "sim/engine_interface.hpp"

#include <string>
#include <utility>
#include <vector>

namespace mixsim::sim {

namespace detail {
std::string quote_arg(const std::string& arg);
std::pair<int, std::string> exec_capture(const std::string& cmd);
std::string find_verilator_exe();
std::string find_verilator_root(const std::string& verilator_exe);
} // namespace detail

struct VerilatorCompileOptions {
    std::string out_dir;            // directory for generated C++ and compiled .dll/.so
    std::string module_name;        // optional override for output library stem
    bool enable_timing = false;     // pass --timing to verilator
    std::vector<std::string> extra_verilog_files;
    std::vector<std::string> include_dirs;
};

class VerilatorDriver {
public:
    // Compile a Verilog/SystemVerilog file into a d_cosim-compatible shared library (.dll/.so).
    // Throws std::runtime_error on toolchain or compilation failure.
    CompiledVerilogModule compile(const std::string& verilog_path,
                                  const VerilatorCompileOptions& opts = {}) const;

    // Parse VL_IN*/VL_OUT*/VL_INOUT* port declarations from a Verilator-generated header.
    static std::vector<VerilogPort> parse_ports(const std::string& header_text);

    // Replace simulation="__VERILOG__" (or matching stem) in netlist text with d_cosim_path.
    static std::string bind_d_cosim_path(const std::string& netlist_text,
                                         const CompiledVerilogModule& mod);

    static bool is_available();
};

} // namespace mixsim::sim

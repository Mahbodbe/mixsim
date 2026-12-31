#pragma once

#include "core/model/symbol_definition.hpp"
#include "sim/engine_interface.hpp"

#include <nlohmann/json.hpp>

#include <string>
#include <vector>

namespace mixsim::sim {

struct VerilogParamInfo {
    std::string name;
    std::string dtype_name;
    std::string default_expr;

    bool operator==(const VerilogParamInfo&) const = default;
};

struct VerilogInspectResult {
    bool ok = false;
    std::string top_module;
    std::vector<VerilogPort> ports;
    std::vector<VerilogParamInfo> params;
    bool used_fallback = false;
    std::string error_message;
    std::string raw_log;

    [[nodiscard]] nlohmann::ordered_json to_json() const;
};

// Parse a Verilator --json-only *.tree.json document directly (pure in-memory, testable).
[[nodiscard]] VerilogInspectResult parse_verilator_tree_json(const std::string& json_text,
                                                             const std::string& top_module_hint = {});

// Inspect Verilog/SystemVerilog file(s) using `verilator --json-only` with `Vlng.h` fallback.
[[nodiscard]] VerilogInspectResult inspect_verilog_module(
    const std::vector<std::string>& verilog_paths,
    const std::string& top_module = {},
    const std::vector<std::string>& include_dirs = {});

// Validate a symbol's pins & port_map against an inspected Verilog module.
[[nodiscard]] std::vector<mixsim::core::ToolDiagnostic> validate_verilog_binding(
    const VerilogInspectResult& inspected,
    const std::vector<mixsim::core::SymbolPin>& symbol_pins,
    const std::vector<mixsim::core::PortMapEntry>& port_map,
    const std::string& symbol_id = {});

} // namespace mixsim::sim

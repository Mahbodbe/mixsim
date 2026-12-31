#pragma once

#include "core/model/symbol_definition.hpp"

#include <map>
#include <string>
#include <vector>

namespace mixsim::core {

struct SpiceSubcktInfo {
    std::string name;
    std::vector<std::string> ports;
    std::map<std::string, std::string> default_params;
    int line_number = 0;
    bool has_nested_subckt = false;
    std::vector<std::string> includes;
    std::vector<std::string> libs;
    std::string raw_text;
};

struct SpiceModelInfo {
    std::string name;
    std::string type;
    int line_number = 0;
    std::string raw_text;
};

struct SpiceLibraryInfo {
    std::vector<SpiceSubcktInfo> subckts;
    std::vector<SpiceModelInfo> models;
    std::vector<std::string> includes;
    std::vector<std::string> libs;
    std::vector<std::string> warnings;
};

// Parse SPICE text (.subckt, .ends, .model, .include, .lib) handling '+' continuations and '*' comments.
[[nodiscard]] SpiceLibraryInfo parse_spice_library(const std::string& spice_text);

// Validate a symbol's pins & positional pin_order against a parsed .subckt definition.
[[nodiscard]] std::vector<ToolDiagnostic> validate_subckt_binding(
    const SpiceSubcktInfo& subckt,
    const std::vector<SymbolPin>& symbol_pins,
    const std::vector<std::string>& pin_order,
    const std::string& symbol_id = {});

} // namespace mixsim::core

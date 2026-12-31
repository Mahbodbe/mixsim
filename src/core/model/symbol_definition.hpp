#pragma once

#include "core/model/schematic_document.hpp"

#include <nlohmann/json.hpp>

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace mixsim::core {

struct ToolDiagnostic {
    std::string severity = "error"; // "info", "warning", "error"
    std::string code;
    std::string message;
    std::string instance_id;
    std::string pin_id;
    std::string net_name;
    std::string suggestion;

    [[nodiscard]] nlohmann::ordered_json to_json() const {
        nlohmann::ordered_json loc = nlohmann::ordered_json::object();
        if (!instance_id.empty()) loc["instance_id"] = instance_id;
        if (!pin_id.empty()) loc["pin_id"] = pin_id;
        if (!net_name.empty()) loc["net_name"] = net_name;
        nlohmann::ordered_json j = {
            {"code", code},
            {"message", message},
        };
        if (!loc.empty()) j["location"] = std::move(loc);
        if (!suggestion.empty()) j["suggestion"] = suggestion;
        return j;
    }
};

// Strict identifier guard for Verilator/SPICE/CLI codegen: ^[A-Za-z_][A-Za-z0-9_]*$
[[nodiscard]] bool is_safe_identifier(const std::string& s) noexcept;

// True if a path string is strictly relative and contains no ".." traversal segments.
[[nodiscard]] bool is_safe_relative_path(const std::string& p) noexcept;

struct PointF {
    double x = 0.0;
    double y = 0.0;
    bool operator==(const PointF&) const = default;
};

struct RectF {
    double x = 0.0;
    double y = 0.0;
    double w = 0.0;
    double h = 0.0;
    bool operator==(const RectF&) const = default;
};

struct SymbolPrimitive {
    std::string type = "line"; // line|polyline|rect|circle|ellipse|arc|polygon|text
    std::optional<double> x, y, x1, y1, x2, y2, w, h, r, rx, ry, start_deg, span_deg;
    std::vector<PointF> points;
    double stroke_width = 1.5;
    std::string stroke_style = "solid"; // solid|dash|dot
    std::string color_role = "body";    // body|accent|muted|pin
    std::string fill = "none";          // none|body|accent
    std::string text;
    std::optional<double> font_size;

    bool operator==(const SymbolPrimitive&) const = default;
};

struct SymbolPin {
    std::string id;
    std::string name;
    int x = 0;
    int y = 0;
    std::string orientation = "left"; // left|right|top|bottom
    std::string direction = "passive"; // input|output|inout|power|passive
    std::string domain = "analog";     // analog|digital
    int width = 1;
    int msb = 0;
    int lsb = 0;
    bool show_name = true;
    bool show_pin_number = false;
    std::optional<BridgeParams> bridge;

    bool operator==(const SymbolPin&) const = default;
};

struct SymbolParam {
    std::string name;
    std::string type = "string"; // string|float|int|bool|enum
    std::string default_value;
    std::string unit;
    std::optional<double> min_val;
    std::optional<double> max_val;
    std::vector<std::string> options;
    std::string description;
    bool show_on_schematic = true;

    bool operator==(const SymbolParam&) const = default;
};

struct PortMapEntry {
    std::string pin_id;
    std::string port_name;
    int msb = 0;
    int lsb = 0;

    bool operator==(const PortMapEntry&) const = default;
};

struct SymbolBinding {
    std::string kind; // ngspice_primitive|ngspice_model|ngspice_subckt|verilator_dcosim

    // ngspice_primitive / ngspice_model
    std::string card_template;
    std::string model_name;
    std::string inline_model;
    std::string model_file;

    // ngspice_subckt
    std::string subckt_name;
    std::string inline_subckt;
    std::string subckt_file;
    std::vector<std::string> pin_order;
    std::map<std::string, std::string> default_params;

    // verilator_dcosim
    std::string top_module;
    std::string inline_source;
    std::vector<std::string> source_files;
    std::vector<PortMapEntry> port_map;
    std::map<std::string, std::string> module_params;
    double clk_hint_hz = 0.0;
    std::optional<BridgeParams> bridge;

    bool operator==(const SymbolBinding&) const = default;
};

struct SymbolDefinition {
    static constexpr uint64_t kCurrentSchemaVersion = 1;

    uint64_t schema_version = kCurrentSchemaVersion;
    std::string id;          // e.g. "ws:opamp:tl072" or "builtin:passive:R"
    std::string name;
    std::string base_symbol_id; // optional generic built-in symbol this custom symbol derives from
    std::string category;
    std::string description;
    std::vector<std::string> tags;
    std::string ref_prefix;  // e.g. "R", "U", "D"
    std::string domain = "analog";          // analog|digital|mixed
    std::string backend = "ngspice_primitive"; // ngspice_primitive|ngspice_model|ngspice_subckt|verilator_dcosim

    Point origin{};
    RectF bbox{};
    bool allow_rotate = true;
    bool allow_mirror = true;
    std::vector<SymbolPrimitive> primitives;
    std::vector<SymbolPin> pins;
    std::vector<SymbolParam> params;
    SymbolBinding binding{};

    bool operator==(const SymbolDefinition&) const = default;

    // Convert to legacy Symbol struct used by SchematicDocument/connectivity.
    [[nodiscard]] Symbol to_legacy_symbol() const;

    [[nodiscard]] nlohmann::ordered_json to_json() const;
    [[nodiscard]] std::string to_json_string(int indent = 2) const { return to_json().dump(indent); }
    static SymbolDefinition from_json(const nlohmann::ordered_json& j);
    static SymbolDefinition from_json_string(const std::string& text) {
        return from_json(nlohmann::ordered_json::parse(text));
    }
};

// Validate a SymbolDefinition structure, identifiers, pins, params, and binding rules.
[[nodiscard]] std::vector<ToolDiagnostic> validate_symbol(const SymbolDefinition& sym);

// Validate BridgeParams for sensible thresholds, delays, and resistance.
[[nodiscard]] std::vector<ToolDiagnostic> validate_bridge_params(const BridgeParams& b,
                                                                 const std::string& instance_id = {},
                                                                 const std::string& pin_id = {});

// Built-in symbol registry (legacy 13 primitives + extended generic electrical/electronic catalog).
[[nodiscard]] const std::vector<SymbolDefinition>& builtin_symbols();

// Internal helper implemented in builtin_catalog.cpp.
void append_extended_builtin_symbols(std::vector<SymbolDefinition>& out);

// Resolve legacy bare IDs (e.g. "R", "GND") to namespaced IDs (e.g. "builtin:passive:R").
[[nodiscard]] std::string resolve_builtin_alias(const std::string& symbol_id);

// Find a built-in symbol by either namespaced ID or legacy bare ID.
[[nodiscard]] const SymbolDefinition* find_builtin_symbol(const std::string& symbol_id) noexcept;

} // namespace mixsim::core

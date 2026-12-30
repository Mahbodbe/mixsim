#pragma once

#include "core/model/schematic_document.hpp"

#include <map>
#include <string>
#include <utility>
#include <vector>

namespace mixsim::core {

enum class DiagnosticSeverity : uint8_t {
    Info = 0,
    Warning = 1,
    Error = 2,
};

enum class DiagnosticCode : uint8_t {
    FloatingPin,
    MissingGround,
    ShortCircuit,
    DuplicateComponentId,
    UnknownSymbol,
    InvalidDirective,
    InvalidBridgeConfig,
    MissingVerilogPath,
    MissingModel,
};

struct CompileDiagnostic {
    DiagnosticSeverity severity = DiagnosticSeverity::Error;
    DiagnosticCode code = DiagnosticCode::FloatingPin;
    std::string message;
    std::string component_id;
    std::string pin_id;
    std::string net_name;
};

struct ConnectivityResult {
    std::vector<Net> nets;
    // Key: {component_id, pin_id} -> resolved Net name ("0" for ground).
    std::map<std::pair<std::string, std::string>, std::string> pin_to_net;
    std::vector<CompileDiagnostic> diagnostics;
    bool has_ground = false;
};

// Disjoint-Set Union (Union-Find) connectivity extractor.
// Unifies overlapping/touching wires, pin coordinates, mid-segment T-junctions,
// matching net labels, and resolves GND / 0 strictly to net name "0".
// Perpendicular crossing wires without a shared endpoint/pin remain separate.
ConnectivityResult extract_connectivity(const SchematicDocument& doc);

// True if label designates reference ground ("0" or case-insensitive "GND").
bool is_ground_label(const std::string& label) noexcept;

} // namespace mixsim::core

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
    MissingModelFile,
    SubcktPinMismatch,
    VerilogPortMismatch,
    BusWidthMismatch,
    DigitalDriverConflict,
    UnpoweredSubckt,
    PathTraversal,
    InvalidSchema,
    SimError,
};

struct CompileDiagnostic {
    DiagnosticSeverity severity = DiagnosticSeverity::Error;
    DiagnosticCode code = DiagnosticCode::FloatingPin;
    std::string message;
    std::string component_id;
    std::string pin_id;
    std::string net_name;
    std::string suggestion;
    std::string erc_code; // optional canonical override (e.g. "DIGITAL_DRIVER_CONFLICT")

    [[nodiscard]] std::string code_string() const {
        if (!erc_code.empty()) return erc_code;
        switch (code) {
            case DiagnosticCode::FloatingPin:          return "FLOATING_PIN";
            case DiagnosticCode::MissingGround:        return "MISSING_GROUND";
            case DiagnosticCode::ShortCircuit:         return "SHORT_CIRCUIT";
            case DiagnosticCode::DuplicateComponentId: return "DUPLICATE_REF";
            case DiagnosticCode::UnknownSymbol:        return "MISSING_SYMBOL";
            case DiagnosticCode::InvalidDirective:     return "INVALID_SCHEMA";
            case DiagnosticCode::InvalidBridgeConfig:  return "INVALID_BRIDGE_CONFIG";
            case DiagnosticCode::MissingVerilogPath:   return "MISSING_MODEL_FILE";
            case DiagnosticCode::MissingModel:         return "MISSING_MODEL";
            case DiagnosticCode::MissingModelFile:     return "MISSING_MODEL_FILE";
            case DiagnosticCode::SubcktPinMismatch:    return "SUBCKT_PIN_MISMATCH";
            case DiagnosticCode::VerilogPortMismatch:  return "VERILOG_PORT_MISMATCH";
            case DiagnosticCode::BusWidthMismatch:     return "BUS_WIDTH_MISMATCH";
            case DiagnosticCode::DigitalDriverConflict:return "DIGITAL_DRIVER_CONFLICT";
            case DiagnosticCode::UnpoweredSubckt:      return "UNPOWERED_SUBCKT";
            case DiagnosticCode::PathTraversal:        return "PATH_TRAVERSAL";
            case DiagnosticCode::InvalidSchema:        return "INVALID_SCHEMA";
            case DiagnosticCode::SimError:             return "SIM_ERROR";
        }
        return "UNKNOWN";
    }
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

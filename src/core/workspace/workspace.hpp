#pragma once

#include "core/model/symbol_definition.hpp"

#include <nlohmann/json.hpp>

#include <filesystem>
#include <optional>
#include <string>
#include <vector>

namespace mixsim::core {

// Atomic write: writes temp file in target's parent directory, flushes, and renames/replaces.
void atomic_write_text(const std::filesystem::path& target, const std::string& content);

struct WorkspaceSimDefaults {
    std::string preset = "default";
    bool auto_fallback = true;
    double clk_hz = 0.0;
    double max_dt = 0.0;

    bool operator==(const WorkspaceSimDefaults&) const = default;
};

struct WorkspaceConfig {
    static constexpr uint64_t kCurrentSchemaVersion = 2;

    uint64_t schema_version = kCurrentSchemaVersion;
    std::string name;
    std::string active_schematic;
    std::vector<std::string> open_schematics;
    std::vector<std::string> library_paths = {"symbols"};
    std::vector<std::string> spice_model_paths = {"models/spice"};
    std::vector<std::string> verilog_model_paths = {"models/verilog"};
    WorkspaceSimDefaults default_sim{};
    BridgeParams default_bridge{};
    std::string runs_dir = "runs";

    [[nodiscard]] nlohmann::ordered_json to_json() const;
    static WorkspaceConfig from_json(const nlohmann::ordered_json& j);
};

struct WorkspaceAssets {
    std::vector<std::string> symbols;
    std::vector<std::string> spice_models;
    std::vector<std::string> verilog_models;
    std::vector<std::string> schematics;
    std::vector<std::string> runs;

    [[nodiscard]] nlohmann::ordered_json to_json() const;
};

class Workspace {
public:
    static constexpr const char* kManifestV2 = "workspace.json";
    static constexpr const char* kLegacyManifestV1 = "mixsim_workspace.json";

    Workspace() = default;

    // Create a new v2 workspace at `root` (fails if manifest already exists).
    static Workspace create(const std::filesystem::path& root,
                            const std::string& name,
                            const WorkspaceConfig* initial_cfg = nullptr);

    // Open an existing workspace (v2 workspace.json or legacy v1 mixsim_workspace.json).
    static Workspace open(const std::filesystem::path& path);

    void save() const;
    void ensure_directories() const;

    [[nodiscard]] const std::filesystem::path& root() const noexcept { return root_; }
    [[nodiscard]] const WorkspaceConfig& config() const noexcept { return config_; }
    [[nodiscard]] WorkspaceConfig& config_mut() noexcept { return config_; }
    [[nodiscard]] bool is_legacy() const noexcept { return is_legacy_; }
    [[nodiscard]] std::filesystem::path manifest_path() const;

    // Resolve a relative (or inside-workspace absolute) path safely.
    // Throws std::runtime_error with "PATH_TRAVERSAL:" prefix if it escapes workspace root.
    [[nodiscard]] std::filesystem::path resolve_confined_path(const std::string& rel_or_abs) const;
    [[nodiscard]] bool is_path_confined(const std::filesystem::path& p) const noexcept;
    [[nodiscard]] std::string to_relative_posix(const std::filesystem::path& p) const;

    [[nodiscard]] WorkspaceAssets list_assets() const;

    // Symbol CRUD (validates before writing; uses atomic writes under symbols/).
    [[nodiscard]] std::vector<SymbolDefinition> list_symbols(bool include_builtins = true) const;
    [[nodiscard]] std::optional<SymbolDefinition> get_symbol(const std::string& id) const;
    [[nodiscard]] std::filesystem::path save_symbol(const SymbolDefinition& sym, bool overwrite = true);
    bool delete_symbol(const std::string& id);

    // Model import: copies a SPICE or Verilog file safely into models/spice/ or models/verilog/.
    // kind must be "spice" or "verilog".
    [[nodiscard]] std::filesystem::path import_model_file(const std::filesystem::path& src,
                                                          const std::string& kind,
                                                          const std::string& dest_filename = {});

    // Validate workspace manifest, directories, symbols, and referenced model files.
    [[nodiscard]] std::vector<ToolDiagnostic> validate() const;

private:
    std::filesystem::path root_;
    WorkspaceConfig config_;
    bool is_legacy_ = false;
    std::filesystem::path manifest_file_;

    [[nodiscard]] std::filesystem::path symbol_path_for(const std::string& id) const;
    [[nodiscard]] std::optional<std::filesystem::path> find_symbol_file(const std::string& id) const;
};

} // namespace mixsim::core

#include "core/workspace/workspace.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <fstream>
#include <sstream>
#include <stdexcept>

namespace mixsim::core {

namespace {

namespace fs = std::filesystem;

std::string read_file_text(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    if (!in) throw std::runtime_error("Cannot open file: " + p.string());
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

std::string sanitize_symbol_filename(const std::string& id) {
    std::string out;
    out.reserve(id.size());
    for (unsigned char c : id) {
        if (std::isalnum(c) || c == '_' || c == '-') out.push_back(static_cast<char>(c));
        else out.push_back('_');
    }
    return out + ".symbol.json";
}

bool is_safe_filename(const std::string& name) {
    if (name.empty() || name == "." || name == "..") return false;
    return name.find('/') == std::string::npos &&
           name.find('\\') == std::string::npos &&
           name.find(':') == std::string::npos &&
           name.find('\0') == std::string::npos;
}

std::string lower_ext(const fs::path& p) {
    std::string e = p.extension().string();
    std::transform(e.begin(), e.end(), e.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return e;
}

fs::path normalize_lexical(const fs::path& p) {
    std::error_code ec;
    auto c = fs::weakly_canonical(p, ec);
    return ec ? p.lexically_normal() : c;
}

} // namespace

void atomic_write_text(const fs::path& target, const std::string& content) {
    if (target.has_parent_path()) {
        fs::create_directories(target.parent_path());
    }
    static std::atomic<uint64_t> counter{0};
    const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    const fs::path tmp = target.parent_path() /
        (target.filename().string() + ".tmp." + std::to_string(now) + "." + std::to_string(++counter));
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) throw std::runtime_error("Cannot open temp file for atomic write: " + tmp.string());
        out.write(content.data(), static_cast<std::streamsize>(content.size()));
        out.flush();
        if (!out) {
            out.close();
            std::error_code ec;
            fs::remove(tmp, ec);
            throw std::runtime_error("Failed writing temp file: " + tmp.string());
        }
    }
    std::error_code ec;
    fs::rename(tmp, target, ec);
    if (ec) {
        // On Windows, rename can fail if target exists across filesystems or transient locks; remove+rename.
        fs::remove(target, ec);
        ec.clear();
        fs::rename(tmp, target, ec);
        if (ec) {
            std::error_code rm_ec;
            fs::remove(tmp, rm_ec);
            throw std::runtime_error("Atomic rename failed for " + target.string() + ": " + ec.message());
        }
    }
}

nlohmann::ordered_json WorkspaceConfig::to_json() const {
    return {
        {"schema_version", schema_version},
        {"name", name},
        {"active_schematic", active_schematic},
        {"open_schematics", open_schematics},
        {"library_paths", library_paths},
        {"model_paths", {
            {"spice", spice_model_paths},
            {"verilog", verilog_model_paths},
        }},
        {"default_sim", {
            {"preset", default_sim.preset},
            {"auto_fallback", default_sim.auto_fallback},
            {"clk_hz", default_sim.clk_hz},
            {"max_dt", default_sim.max_dt},
        }},
        {"default_bridge", detail::bridge_to_json(default_bridge)},
        {"runs_dir", runs_dir},
    };
}

WorkspaceConfig WorkspaceConfig::from_json(const nlohmann::ordered_json& j) {
    if (!j.is_object()) {
        throw std::runtime_error("INVALID_SCHEMA: Workspace config JSON must be an object.");
    }
    WorkspaceConfig cfg;
    cfg.schema_version = j.value("schema_version", kCurrentSchemaVersion);
    cfg.name = j.value("name", "");
    cfg.active_schematic = j.value("active_schematic", "");
    if (j.contains("open_schematics") && j.at("open_schematics").is_array()) {
        for (const auto& s : j.at("open_schematics")) {
            if (s.is_string()) cfg.open_schematics.push_back(s.get<std::string>());
        }
    }
    if (j.contains("library_paths") && j.at("library_paths").is_array()) {
        cfg.library_paths.clear();
        for (const auto& s : j.at("library_paths")) {
            if (s.is_string()) cfg.library_paths.push_back(s.get<std::string>());
        }
    }
    if (j.contains("model_paths") && j.at("model_paths").is_object()) {
        const auto& mp = j.at("model_paths");
        if (mp.contains("spice") && mp.at("spice").is_array()) {
            cfg.spice_model_paths.clear();
            for (const auto& s : mp.at("spice")) {
                if (s.is_string()) cfg.spice_model_paths.push_back(s.get<std::string>());
            }
        }
        if (mp.contains("verilog") && mp.at("verilog").is_array()) {
            cfg.verilog_model_paths.clear();
            for (const auto& s : mp.at("verilog")) {
                if (s.is_string()) cfg.verilog_model_paths.push_back(s.get<std::string>());
            }
        }
    }
    if (j.contains("default_sim") && j.at("default_sim").is_object()) {
        const auto& ds = j.at("default_sim");
        cfg.default_sim.preset = ds.value("preset", "default");
        cfg.default_sim.auto_fallback = ds.value("auto_fallback", true);
        cfg.default_sim.clk_hz = ds.value("clk_hz", 0.0);
        cfg.default_sim.max_dt = ds.value("max_dt", 0.0);
    }
    if (j.contains("default_bridge") && j.at("default_bridge").is_object()) {
        cfg.default_bridge = detail::bridge_from_json(j.at("default_bridge"));
    }
    cfg.runs_dir = j.value("runs_dir", "runs");
    return cfg;
}

nlohmann::ordered_json WorkspaceAssets::to_json() const {
    return {
        {"symbols", symbols},
        {"spice_models", spice_models},
        {"verilog_models", verilog_models},
        {"schematics", schematics},
        {"runs", runs},
    };
}

Workspace Workspace::create(const fs::path& root,
                            const std::string& name,
                            const WorkspaceConfig* initial_cfg) {
    if (name.empty()) throw std::runtime_error("Workspace name cannot be empty.");
    Workspace ws;
    ws.root_ = normalize_lexical(root);
    ws.manifest_file_ = ws.root_ / kManifestV2;
    if (fs::exists(ws.manifest_file_) || fs::exists(ws.root_ / kLegacyManifestV1)) {
        throw std::runtime_error("Workspace already exists at: " + ws.root_.string());
    }
    ws.config_ = initial_cfg ? *initial_cfg : WorkspaceConfig{};
    ws.config_.schema_version = WorkspaceConfig::kCurrentSchemaVersion;
    ws.config_.name = name;
    ws.is_legacy_ = false;
    ws.ensure_directories();
    ws.save();
    return ws;
}

Workspace Workspace::open(const fs::path& path) {
    fs::path p = normalize_lexical(path);
    fs::path manifest;
    bool legacy = false;
    if (fs::is_regular_file(p)) {
        manifest = p;
        legacy = (p.filename() == kLegacyManifestV1);
        p = p.parent_path();
    } else if (fs::is_regular_file(p / kManifestV2)) {
        manifest = p / kManifestV2;
    } else if (fs::is_regular_file(p / kLegacyManifestV1)) {
        manifest = p / kLegacyManifestV1;
        legacy = true;
    } else {
        throw std::runtime_error("No workspace.json or mixsim_workspace.json found in: " + p.string());
    }

    auto j = nlohmann::ordered_json::parse(read_file_text(manifest));
    if (!j.is_object()) {
        throw std::runtime_error("INVALID_SCHEMA: Workspace manifest must be a JSON object.");
    }
    Workspace ws;
    ws.root_ = normalize_lexical(p);
    ws.manifest_file_ = manifest;
    ws.is_legacy_ = legacy;

    if (legacy) {
        ws.config_ = WorkspaceConfig{};
        ws.config_.schema_version = WorkspaceConfig::kCurrentSchemaVersion;
        ws.config_.name = j.value("name", ws.root_.filename().string());
        ws.config_.active_schematic = j.value("active_schematic", "");
        if (j.contains("open_schematics") && j.at("open_schematics").is_array()) {
            for (const auto& s : j.at("open_schematics")) {
                if (s.is_string()) ws.config_.open_schematics.push_back(s.get<std::string>());
            }
        }
        ws.config_.library_paths = {"symbols"};
        ws.config_.spice_model_paths = {"models/spice"};
        ws.config_.verilog_model_paths = {"models/verilog", "rtl"};
        ws.config_.runs_dir = fs::is_directory(ws.root_ / "sim") ? "sim" : "runs";
    } else {
        ws.config_ = WorkspaceConfig::from_json(j);
        if (ws.config_.name.empty()) ws.config_.name = ws.root_.filename().string();
    }
    return ws;
}

std::filesystem::path Workspace::manifest_path() const {
    return manifest_file_.empty() ? (root_ / kManifestV2) : manifest_file_;
}

void Workspace::ensure_directories() const {
    fs::create_directories(root_);
    fs::create_directories(root_ / "schematics");
    for (const auto& d : config_.library_paths) {
        fs::create_directories(resolve_confined_path(d));
    }
    for (const auto& d : config_.spice_model_paths) {
        fs::create_directories(resolve_confined_path(d));
    }
    for (const auto& d : config_.verilog_model_paths) {
        fs::create_directories(resolve_confined_path(d));
    }
    fs::create_directories(resolve_confined_path(config_.runs_dir));
}

void Workspace::save() const {
    ensure_directories();
    if (is_legacy_) {
        // Preserve legacy manifest format if opened as v1, or write v2 workspace.json when upgraded.
        nlohmann::ordered_json j = {
            {"version", 1},
            {"name", config_.name},
            {"active_schematic", config_.active_schematic},
            {"open_schematics", config_.open_schematics},
        };
        atomic_write_text(manifest_path(), j.dump(2) + "\n");
    } else {
        atomic_write_text(manifest_path(), config_.to_json().dump(2) + "\n");
    }
}

bool Workspace::is_path_confined(const fs::path& p) const noexcept {
    const fs::path canon_root = normalize_lexical(root_);
    const fs::path canon_p = normalize_lexical(p);
    auto r_it = canon_root.begin();
    auto p_it = canon_p.begin();
    for (; r_it != canon_root.end(); ++r_it, ++p_it) {
        if (p_it == canon_p.end()) return false;
#ifdef _WIN32
        std::string rs = r_it->string();
        std::string ps = p_it->string();
        std::transform(rs.begin(), rs.end(), rs.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        std::transform(ps.begin(), ps.end(), ps.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        if (rs != ps) return false;
#else
        if (*r_it != *p_it) return false;
#endif
    }
    return true;
}

fs::path Workspace::resolve_confined_path(const std::string& rel_or_abs) const {
    if (rel_or_abs.empty()) {
        throw std::runtime_error("PATH_TRAVERSAL: Empty path.");
    }
    if (rel_or_abs.find('\0') != std::string::npos) {
        throw std::runtime_error("PATH_TRAVERSAL: Embedded NUL byte in path.");
    }
    fs::path input(rel_or_abs);
    fs::path candidate = input.is_absolute() ? input : (root_ / input);
    fs::path resolved = normalize_lexical(candidate);
    if (!is_path_confined(resolved)) {
        throw std::runtime_error("PATH_TRAVERSAL: Path escapes workspace root: " + rel_or_abs);
    }
    return resolved;
}

std::string Workspace::to_relative_posix(const fs::path& p) const {
    const fs::path canon_root = normalize_lexical(root_);
    const fs::path canon_p = normalize_lexical(p);
    std::error_code ec;
    auto rel = fs::relative(canon_p, canon_root, ec);
    return ec ? canon_p.generic_string() : rel.generic_string();
}

WorkspaceAssets Workspace::list_assets() const {
    WorkspaceAssets assets;
    auto collect_dir = [&](const std::string& rel_dir,
                           const std::vector<std::string>& exts,
                           std::vector<std::string>& out) {
        fs::path dir;
        try {
            dir = resolve_confined_path(rel_dir);
        } catch (...) {
            return;
        }
        if (!fs::is_directory(dir)) return;
        std::error_code ec;
        for (fs::recursive_directory_iterator it(dir, fs::directory_options::skip_permission_denied, ec), end;
             it != end; it.increment(ec)) {
            if (ec) { ec.clear(); continue; }
            const auto& entry = *it;
            if (!entry.is_regular_file(ec) || ec) { ec.clear(); continue; }
            const std::string name = entry.path().filename().string();
            const std::string ext = lower_ext(entry.path());
            bool match = exts.empty();
            for (const auto& want : exts) {
                if (want == ".symbol.json" && name.size() >= 12 &&
                    name.compare(name.size() - 12, 12, ".symbol.json") == 0) {
                    match = true;
                    break;
                }
                if (want == ".gtkw.json" && name.size() >= 10 &&
                    name.compare(name.size() - 10, 10, ".gtkw.json") == 0) {
                    match = true;
                    break;
                }
                if (ext == want) {
                    match = true;
                    break;
                }
            }
            if (match) out.push_back(to_relative_posix(entry.path()));
        }
    };

    for (const auto& d : config_.library_paths) collect_dir(d, {".symbol.json"}, assets.symbols);
    for (const auto& d : config_.spice_model_paths) collect_dir(d, {".lib", ".sub", ".cir", ".sp", ".mod", ".inc"}, assets.spice_models);
    for (const auto& d : config_.verilog_model_paths) collect_dir(d, {".v", ".sv"}, assets.verilog_models);
    collect_dir("schematics", {".json"}, assets.schematics);
    collect_dir(config_.runs_dir, {".bin", ".mxsw", ".gtkw.json"}, assets.runs);
    if (config_.runs_dir != "sim") collect_dir("sim", {".bin", ".mxsw", ".gtkw.json"}, assets.runs);

    auto dedup_sort = [](std::vector<std::string>& v) {
        std::sort(v.begin(), v.end());
        v.erase(std::unique(v.begin(), v.end()), v.end());
    };
    dedup_sort(assets.symbols);
    dedup_sort(assets.spice_models);
    dedup_sort(assets.verilog_models);
    dedup_sort(assets.schematics);
    dedup_sort(assets.runs);
    return assets;
}

fs::path Workspace::symbol_path_for(const std::string& id) const {
    const std::string lib_dir = config_.library_paths.empty() ? "symbols" : config_.library_paths.front();
    return resolve_confined_path(lib_dir) / sanitize_symbol_filename(id);
}

std::optional<fs::path> Workspace::find_symbol_file(const std::string& id) const {
    const std::string target_name = sanitize_symbol_filename(id);
    for (const auto& d : config_.library_paths) {
        fs::path dir;
        try {
            dir = resolve_confined_path(d);
        } catch (...) {
            continue;
        }
        if (!fs::is_directory(dir)) continue;
        fs::path direct = dir / target_name;
        if (fs::is_regular_file(direct)) {
            try {
                auto j = nlohmann::ordered_json::parse(read_file_text(direct));
                if (j.is_object() && j.value("id", "") == id) return direct;
            } catch (...) {
                // Fall through to full scan if file is unreadable or belongs to a different colliding id.
            }
        }
        std::error_code ec;
        for (fs::recursive_directory_iterator it(dir, fs::directory_options::skip_permission_denied, ec), end;
             it != end; it.increment(ec)) {
            if (ec) { ec.clear(); continue; }
            const auto& entry = *it;
            if (!entry.is_regular_file(ec) || ec) { ec.clear(); continue; }
            const std::string fname = entry.path().filename().string();
            if (fname.size() < 12 || fname.compare(fname.size() - 12, 12, ".symbol.json") != 0) continue;
            try {
                auto j = nlohmann::ordered_json::parse(read_file_text(entry.path()));
                if (j.is_object() && j.value("id", "") == id) return entry.path();
            } catch (...) {
                continue;
            }
        }
    }
    return std::nullopt;
}

std::vector<SymbolDefinition> Workspace::list_symbols(bool include_builtins) const {
    std::vector<SymbolDefinition> out;
    if (include_builtins) {
        const auto& bi = builtin_symbols();
        out.insert(out.end(), bi.begin(), bi.end());
    }
    for (const auto& d : config_.library_paths) {
        fs::path dir;
        try {
            dir = resolve_confined_path(d);
        } catch (...) {
            continue;
        }
        if (!fs::is_directory(dir)) continue;
        std::vector<fs::path> files;
        for (const auto& entry : fs::recursive_directory_iterator(dir)) {
            if (!entry.is_regular_file()) continue;
            const std::string fname = entry.path().filename().string();
            if (fname.size() >= 12 && fname.compare(fname.size() - 12, 12, ".symbol.json") == 0) {
                files.push_back(entry.path());
            }
        }
        std::sort(files.begin(), files.end());
        for (const auto& f : files) {
            try {
                out.push_back(SymbolDefinition::from_json_string(read_file_text(f)));
            } catch (...) {
                // Broken symbols are surfaced via validate().
            }
        }
    }
    return out;
}

std::optional<SymbolDefinition> Workspace::get_symbol(const std::string& id) const {
    if (auto fp = find_symbol_file(id)) {
        return SymbolDefinition::from_json_string(read_file_text(*fp));
    }
    if (const auto* bi = find_builtin_symbol(id)) {
        return *bi;
    }
    return std::nullopt;
}

fs::path Workspace::save_symbol(const SymbolDefinition& sym, bool overwrite) {
    auto diags = validate_symbol(sym);
    for (const auto& d : diags) {
        if (d.severity == "error") {
            throw std::runtime_error(d.code + ": " + d.message);
        }
    }
    auto existing = find_symbol_file(sym.id);
    fs::path dst = existing.value_or(symbol_path_for(sym.id));
    if (!overwrite && fs::exists(dst)) {
        throw std::runtime_error("Symbol already exists: " + sym.id);
    }
    atomic_write_text(dst, sym.to_json_string(2) + "\n");
    return dst;
}

bool Workspace::delete_symbol(const std::string& id) {
    auto existing = find_symbol_file(id);
    if (!existing) return false;
    return fs::remove(*existing);
}

fs::path Workspace::import_model_file(const fs::path& src,
                                      const std::string& kind,
                                      const std::string& dest_filename) {
    if (!fs::is_regular_file(src)) {
        throw std::runtime_error("MISSING_MODEL_FILE: Source file not found: " + src.string());
    }
    std::string target_dir_rel;
    if (kind == "spice") {
        target_dir_rel = config_.spice_model_paths.empty() ? "models/spice" : config_.spice_model_paths.front();
    } else if (kind == "verilog") {
        target_dir_rel = config_.verilog_model_paths.empty() ? "models/verilog" : config_.verilog_model_paths.front();
    } else {
        throw std::runtime_error("INVALID_SCHEMA: Model kind must be 'spice' or 'verilog'.");
    }
    const std::string fname = dest_filename.empty() ? src.filename().string() : dest_filename;
    if (!is_safe_filename(fname)) {
        throw std::runtime_error("PATH_TRAVERSAL: Invalid destination filename: " + fname);
    }
    fs::path dst_dir = resolve_confined_path(target_dir_rel);
    fs::path dst = resolve_confined_path((fs::path(target_dir_rel) / fname).generic_string());
    fs::create_directories(dst_dir);
    atomic_write_text(dst, read_file_text(src));
    return dst;
}

std::vector<ToolDiagnostic> Workspace::validate() const {
    std::vector<ToolDiagnostic> diags;
    if (config_.name.empty()) {
        diags.push_back({"error", "INVALID_SCHEMA", "Workspace name is empty.", "", "", "", "Set a non-empty name in workspace.json."});
    }
    auto bd = validate_bridge_params(config_.default_bridge);
    diags.insert(diags.end(), bd.begin(), bd.end());

    // Check library & model paths stay inside workspace.
    auto check_dir = [&](const std::string& d) {
        try {
            (void)resolve_confined_path(d);
        } catch (const std::exception& ex) {
            diags.push_back({"error", "PATH_TRAVERSAL", ex.what(), "", "", "", "Use workspace-relative directory paths."});
        }
    };
    for (const auto& d : config_.library_paths) check_dir(d);
    for (const auto& d : config_.spice_model_paths) check_dir(d);
    for (const auto& d : config_.verilog_model_paths) check_dir(d);
    check_dir(config_.runs_dir);

    // Validate every workspace symbol file and check referenced model files exist.
    for (const auto& rel : list_assets().symbols) {
        fs::path fp;
        try {
            fp = resolve_confined_path(rel);
            auto sym = SymbolDefinition::from_json_string(read_file_text(fp));
            auto sdiags = validate_symbol(sym);
            diags.insert(diags.end(), sdiags.begin(), sdiags.end());

            auto check_model_file = [&](const std::string& mf) {
                if (mf.empty()) return;
                try {
                    auto mp = resolve_confined_path(mf);
                    if (!fs::is_regular_file(mp)) {
                        diags.push_back({"error", "MISSING_MODEL_FILE",
                                         "Referenced model file not found: " + mf, sym.id, "", "",
                                         "Import the file or update binding path."});
                    }
                } catch (const std::exception& ex) {
                    diags.push_back({"error", "PATH_TRAVERSAL", ex.what(), sym.id, "", "", ""});
                }
            };
            check_model_file(sym.binding.model_file);
            check_model_file(sym.binding.subckt_file);
            for (const auto& sf : sym.binding.source_files) check_model_file(sf);
        } catch (const std::exception& ex) {
            diags.push_back({"error", "INVALID_SCHEMA", "Failed parsing symbol " + rel + ": " + ex.what(), "", "", "", ""});
        }
    }
    return diags;
}

} // namespace mixsim::core

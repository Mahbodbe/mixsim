#include "sim/verilator_driver/verilog_inspector.hpp"
#include "sim/verilator_driver/verilator_driver.hpp"

#include <atomic>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <map>
#include <sstream>

namespace mixsim::sim {

namespace {

namespace fs = std::filesystem;

std::string read_text_file(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    if (!in) return {};
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

std::string dir_to_string(VerilogPort::Direction d) {
    switch (d) {
        case VerilogPort::Direction::Input:  return "input";
        case VerilogPort::Direction::Output: return "output";
        case VerilogPort::Direction::Inout:  return "inout";
    }
    return "input";
}

void parse_range(const std::string& range, int& msb, int& lsb) {
    msb = 0;
    lsb = 0;
    auto colon = range.find(':');
    if (colon == std::string::npos) return;
    try {
        msb = std::stoi(range.substr(0, colon));
        lsb = std::stoi(range.substr(colon + 1));
    } catch (...) {
        msb = 0;
        lsb = 0;
    }
}

struct ScopedTempDir {
    fs::path path;
    explicit ScopedTempDir(const std::string& prefix) {
        static std::atomic<uint64_t> counter{0};
        const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
        path = fs::temp_directory_path() /
            (prefix + "_" + std::to_string(now) + "_" + std::to_string(++counter));
        fs::create_directories(path);
    }
    ~ScopedTempDir() {
        std::error_code ec;
        fs::remove_all(path, ec);
    }
};

} // namespace

nlohmann::ordered_json VerilogInspectResult::to_json() const {
    using nlohmann::ordered_json;
    ordered_json jports = ordered_json::array();
    for (const auto& p : ports) {
        jports.push_back({
            {"name", p.name},
            {"direction", dir_to_string(p.direction)},
            {"msb", p.msb},
            {"lsb", p.lsb},
            {"width", p.bit_count()},
        });
    }
    ordered_json jparams = ordered_json::array();
    for (const auto& pr : params) {
        jparams.push_back({
            {"name", pr.name},
            {"dtype_name", pr.dtype_name},
            {"default", pr.default_expr},
        });
    }
    return {
        {"ok", ok},
        {"top_module", top_module},
        {"ports", std::move(jports)},
        {"params", std::move(jparams)},
        {"used_fallback", used_fallback},
        {"error_message", error_message},
    };
}

VerilogInspectResult parse_verilator_tree_json(const std::string& json_text,
                                               const std::string& top_module_hint) {
    VerilogInspectResult res;
    nlohmann::json root;
    try {
        root = nlohmann::json::parse(json_text);
    } catch (const std::exception& ex) {
        res.error_message = std::string("Failed to parse Verilator tree JSON: ") + ex.what();
        return res;
    }

    if (!root.is_object()) {
        res.error_message = "Verilator tree JSON root must be an object.";
        return res;
    }

    // Build addr -> range map from miscsp[] -> TYPETABLE -> typesp[] -> BASICDTYPE.
    std::map<std::string, std::string> dtype_ranges;
    if (root.contains("miscsp") && root.at("miscsp").is_array()) {
        for (const auto& m : root.at("miscsp")) {
            if (!m.is_object() || m.value("type", "") != "TYPETABLE") continue;
            if (!m.contains("typesp") || !m.at("typesp").is_array()) continue;
            for (const auto& t : m.at("typesp")) {
                if (!t.is_object()) continue;
                if (t.contains("addr") && t.at("addr").is_string() &&
                    t.contains("range") && t.at("range").is_string()) {
                    dtype_ranges[t.at("addr").get<std::string>()] = t.at("range").get<std::string>();
                }
            }
        }
    }

    if (!root.contains("modulesp") || !root.at("modulesp").is_array()) {
        res.error_message = "Verilator tree JSON has no modulesp array.";
        return res;
    }

    const nlohmann::json* chosen = nullptr;
    for (const auto& mod : root.at("modulesp")) {
        if (!mod.is_object() || mod.value("type", "") != "MODULE") continue;
        if (!chosen) chosen = &mod;
        if (!top_module_hint.empty() &&
            (mod.value("origName", "") == top_module_hint || mod.value("name", "") == top_module_hint)) {
            chosen = &mod;
            break;
        }
    }
    if (!chosen) {
        res.error_message = "No MODULE node found in Verilator tree JSON.";
        return res;
    }

    res.top_module = chosen->value("origName", chosen->value("name", ""));
    if (chosen->contains("stmtsp") && chosen->at("stmtsp").is_array()) {
        for (const auto& st : chosen->at("stmtsp")) {
            if (!st.is_object() || st.value("type", "") != "VAR") continue;
            const std::string var_type = st.value("varType", "");
            if (var_type == "GPARAM") {
                VerilogParamInfo pr;
                pr.name = st.value("origName", st.value("name", ""));
                pr.dtype_name = st.value("dtypeName", "");
                if (st.contains("valuep") && st.at("valuep").is_array() && !st.at("valuep").empty()) {
                    pr.default_expr = st.at("valuep")[0].value("name", "");
                }
                res.params.push_back(std::move(pr));
                continue;
            }
            const bool is_io = st.value("isPrimaryIO", false) || var_type == "PORT";
            if (!is_io) continue;
            const std::string dir = st.value("direction", "");
            VerilogPort vp;
            if (dir == "INPUT") vp.direction = VerilogPort::Direction::Input;
            else if (dir == "OUTPUT") vp.direction = VerilogPort::Direction::Output;
            else if (dir == "INOUT") vp.direction = VerilogPort::Direction::Inout;
            else continue;

            vp.name = st.value("origName", st.value("name", ""));
            const std::string dtypep = st.value("dtypep", "");
            if (auto it = dtype_ranges.find(dtypep); it != dtype_ranges.end()) {
                parse_range(it->second, vp.msb, vp.lsb);
            }
            vp.width_bits = vp.bit_count();
            res.ports.push_back(std::move(vp));
        }
    }

    res.ok = true;
    return res;
}

VerilogInspectResult inspect_verilog_module(
    const std::vector<std::string>& verilog_paths,
    const std::string& top_module,
    const std::vector<std::string>& include_dirs) {
    VerilogInspectResult res;
    if (verilog_paths.empty()) {
        res.error_message = "No Verilog source files provided.";
        return res;
    }
    for (const auto& vp : verilog_paths) {
        if (!fs::is_regular_file(vp)) {
            res.error_message = "MISSING_MODEL_FILE: Verilog file not found: " + vp;
            return res;
        }
    }
    if (!top_module.empty() && !mixsim::core::is_safe_identifier(top_module)) {
        res.error_message = "INVALID_SCHEMA: Unsafe top_module identifier: " + top_module;
        return res;
    }

    const std::string verilator_exe = detail::find_verilator_exe();
    if (verilator_exe.empty()) {
        res.error_message = "verilator executable not found on PATH.";
        return res;
    }
    const std::string vroot = detail::find_verilator_root(verilator_exe);
    if (vroot.empty()) {
        res.error_message = "VERILATOR_ROOT could not be located.";
        return res;
    }
#ifdef _WIN32
    _putenv_s("VERILATOR_ROOT", vroot.c_str());
#else
    setenv("VERILATOR_ROOT", vroot.c_str(), 1);
#endif

    try {
        ScopedTempDir tmp("mixsim_inspect");
        std::ostringstream cmd;
        cmd << detail::quote_arg(verilator_exe)
            << " --json-only -Mdir " << detail::quote_arg(tmp.path.string());
        if (!top_module.empty()) cmd << " --top-module " << top_module;
        for (const auto& inc : include_dirs) cmd << " -I" << detail::quote_arg(inc);
        for (const auto& vp : verilog_paths) cmd << " " << detail::quote_arg(fs::absolute(vp).string());

        auto [rc, out] = detail::exec_capture(cmd.str());
        res.raw_log = out;
        if (rc == 0) {
            fs::path tree_file;
            for (const auto& entry : fs::directory_iterator(tmp.path)) {
                const std::string name = entry.path().filename().string();
                const std::string suffix = ".tree.json";
                const std::string meta = ".tree.meta.json";
                if (name.size() >= suffix.size() &&
                    name.compare(name.size() - suffix.size(), suffix.size(), suffix) == 0 &&
                    !(name.size() >= meta.size() && name.compare(name.size() - meta.size(), meta.size(), meta) == 0)) {
                    tree_file = entry.path();
                    break;
                }
            }
            if (!tree_file.empty()) {
                auto parsed = parse_verilator_tree_json(read_text_file(tree_file), top_module);
                parsed.raw_log = out;
                if (parsed.ok) return parsed;
            }
        }

        // Fallback: run --cc and parse VL_IN*/VL_OUT*/VL_INOUT* from Vlng.h.
        ScopedTempDir tmp_cc("mixsim_inspect_cc");
        std::ostringstream ccmd;
        ccmd << detail::quote_arg(verilator_exe)
             << " --cc --no-timing --prefix Vlng -Mdir " << detail::quote_arg(tmp_cc.path.string());
        if (!top_module.empty()) ccmd << " --top-module " << top_module;
        for (const auto& inc : include_dirs) ccmd << " -I" << detail::quote_arg(inc);
        for (const auto& vp : verilog_paths) ccmd << " " << detail::quote_arg(fs::absolute(vp).string());

        auto [crc, cout] = detail::exec_capture(ccmd.str());
        res.raw_log += "\n" + cout;
        if (crc != 0) {
            res.error_message = "Verilator inspection failed:\n" + cout;
            return res;
        }
        const std::string hdr = read_text_file(tmp_cc.path / "Vlng.h");
        if (hdr.empty()) {
            res.error_message = "Verilator fallback did not emit Vlng.h.";
            return res;
        }
        res.ports = VerilatorDriver::parse_ports(hdr);
        res.top_module = top_module.empty() ? fs::path(verilog_paths.front()).stem().string() : top_module;
        res.used_fallback = true;
        res.ok = true;
        return res;
    } catch (const std::exception& ex) {
        res.error_message = ex.what();
        return res;
    }
}

std::vector<mixsim::core::ToolDiagnostic> validate_verilog_binding(
    const VerilogInspectResult& inspected,
    const std::vector<mixsim::core::SymbolPin>& symbol_pins,
    const std::vector<mixsim::core::PortMapEntry>& port_map,
    const std::string& symbol_id) {
    using mixsim::core::ToolDiagnostic;
    std::vector<ToolDiagnostic> diags;
    auto err = [&](const std::string& msg, const std::string& pin_id = {}, const std::string& sug = {}) {
        diags.push_back({"error", "VERILOG_PORT_MISMATCH", msg, symbol_id, pin_id, "", sug});
    };

    if (!inspected.ok) {
        err("Verilog inspection failed: " + inspected.error_message);
        return diags;
    }

    std::map<std::string, const VerilogPort*> vports;
    for (const auto& vp : inspected.ports) vports[vp.name] = &vp;
    std::map<std::string, const mixsim::core::SymbolPin*> spins;
    for (const auto& sp : symbol_pins) spins[sp.id] = &sp;

    std::map<std::string, int> mapped_ports;
    for (const auto& pm : port_map) {
        auto sit = spins.find(pm.pin_id);
        if (sit == spins.end()) {
            err("port_map references unknown symbol pin '" + pm.pin_id + "'.", pm.pin_id);
            continue;
        }
        auto vit = vports.find(pm.port_name);
        if (vit == vports.end()) {
            err("Verilog module '" + inspected.top_module + "' has no port '" + pm.port_name + "'.",
                pm.pin_id, "Re-inspect Verilog ports and update binding.port_map.");
            continue;
        }
        ++mapped_ports[pm.port_name];
        const auto* vp = vit->second;
        const auto* sp = sit->second;
        const int vwidth = std::abs(vp->msb - vp->lsb) + 1;
        if (sp->width != vwidth) {
            err("Bit-width mismatch on port '" + pm.port_name + "': Verilog is " +
                std::to_string(vwidth) + " bit(s), symbol pin is " + std::to_string(sp->width) + ".",
                pm.pin_id);
        }
        const std::string vdir = dir_to_string(vp->direction);
        if (sp->direction != "passive" && sp->direction != vdir) {
            err("Direction mismatch on port '" + pm.port_name + "': Verilog is '" + vdir +
                "', symbol pin is '" + sp->direction + "'.", pm.pin_id);
        }
    }

    for (const auto& vp : inspected.ports) {
        if (mapped_ports.find(vp.name) == mapped_ports.end()) {
            err("Verilog port '" + vp.name + "' is not mapped in binding.port_map.",
                "", "Add a port_map entry for '" + vp.name + "'.");
        }
    }
    return diags;
}

} // namespace mixsim::sim

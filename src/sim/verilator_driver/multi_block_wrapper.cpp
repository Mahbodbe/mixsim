#include "sim/verilator_driver/multi_block_wrapper.hpp"
#include "core/model/symbol_definition.hpp"
#include "core/workspace/workspace.hpp"
#include "sim/verilator_driver/verilator_driver.hpp"

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <set>
#include <sstream>

namespace mixsim::sim {

namespace {

namespace fs = std::filesystem;

std::string to_lower_copy(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

std::string sanitize_ident(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 2);
    for (unsigned char c : s) {
        char ch = (std::isalnum(c) || c == '_') ? static_cast<char>(c) : '_';
        // Avoid "__" which Verilator reserves and mangles in generated C++ headers.
        if (ch == '_' && !out.empty() && out.back() == '_') continue;
        out.push_back(ch);
    }
    if (out.empty() || std::isdigit(static_cast<unsigned char>(out[0]))) {
        out.insert(out.begin(), '_');
    }
    return out;
}

std::string read_file_bytes(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    if (!in) return {};
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

// Dual 64-bit FNV-1a hash (32 hex chars, zero external dependencies).
std::string compute_hash_hex(const std::string& data) {
    uint64_t h1 = 14695981039346656037ULL;
    uint64_t h2 = 1099511628211ULL ^ 0x9e3779b97f4a7c15ULL;
    for (unsigned char c : data) {
        h1 ^= c;
        h1 *= 1099511628211ULL;
        h2 ^= c;
        h2 = (h2 * 14029467366897019727ULL) + 0x517cc1b727220a95ULL;
    }
    std::ostringstream oss;
    oss << std::hex << std::setfill('0') << std::setw(16) << h1 << std::setw(16) << h2;
    return oss.str();
}

std::string sv_range(int msb, int lsb) {
    if (msb == 0 && lsb == 0) return {};
    return "[" + std::to_string(msb) + ":" + std::to_string(lsb) + "] ";
}

std::vector<std::string> expand_nodes(const std::string& spice_node, int msb, int lsb) {
    std::vector<std::string> nodes;
    const int width = (msb >= lsb ? (msb - lsb) : (lsb - msb)) + 1;
    if (width <= 1) {
        nodes.push_back(spice_node);
        return nodes;
    }
    const int step = (msb >= lsb) ? -1 : 1;
    for (int b = msb; ; b += step) {
        nodes.push_back(spice_node + "_b" + std::to_string(b));
        if (b == lsb) break;
    }
    return nodes;
}

std::string verilator_version_banner() {
    const std::string exe = detail::find_verilator_exe();
    if (exe.empty()) return "unavailable";
    static std::string cached_exe;
    static std::string cached_ver;
    if (exe == cached_exe && !cached_ver.empty()) return cached_ver;
    try {
        auto [rc, out] = detail::exec_capture(detail::quote_arg(exe) + " --version");
        if (rc == 0 && !out.empty()) {
            cached_exe = exe;
            cached_ver = out;
            return cached_ver;
        }
        return "unknown";
    } catch (...) {
        return "unknown";
    }
}

std::string unique_sanitized_name(const std::string& raw,
                                  std::set<std::string>& used,
                                  const std::string& prefix = {}) {
    std::string base = prefix + sanitize_ident(raw);
    if (used.insert(base).second) return base;
    for (std::size_t n = 2; ; ++n) {
        std::string cand = base + "_" + std::to_string(n);
        if (used.insert(cand).second) return cand;
    }
}

struct WrapperPlan {
    std::string sv_text;
    // Maps Verilator top-level port name -> exact MSB-first SPICE nodes.
    std::map<std::string, std::vector<std::string>> in_port_nodes;
    std::map<std::string, std::vector<std::string>> out_port_nodes;
    std::map<std::string, std::string> signal_aliases;
    std::map<std::string, std::vector<std::string>> bus_metadata;
};

WrapperPlan generate_wrapper_sv(const std::vector<mixsim::core::DigitalInstanceSpec>& instances,
                                std::string& err_out) {
    WrapperPlan plan;
    struct NetWireInfo {
        int msb = 0;
        int lsb = 0;
        bool has_driver = false;
        bool has_consumer = false;
        bool needs_wire = false;
        std::string sv_wire;
    };

    std::map<std::string, NetWireInfo> nets;
    std::set<std::string> used_wire_names;
    for (const auto& inst : instances) {
        if (!mixsim::core::is_safe_identifier(inst.top_module)) {
            err_out = "INVALID_SCHEMA: Unsafe Verilog top_module identifier: " + inst.top_module;
            return plan;
        }
        for (const auto& [pk, pv] : inst.module_params) {
            (void)pv;
            if (!mixsim::core::is_safe_identifier(pk)) {
                err_out = "INVALID_SCHEMA: Unsafe Verilog parameter identifier: " + pk;
                return plan;
            }
        }
        for (const auto& p : inst.ports) {
            if (!mixsim::core::is_safe_identifier(p.port_name)) {
                err_out = "INVALID_SCHEMA: Unsafe Verilog port identifier: " + p.port_name;
                return plan;
            }
            auto& nw = nets[p.net_name];
            if (p.width() > (nw.msb >= nw.lsb ? (nw.msb - nw.lsb) : (nw.lsb - nw.msb)) + 1) {
                nw.msb = p.msb;
                nw.lsb = p.lsb;
            }
            if (p.direction == mixsim::core::PinDirection::Output ||
                p.direction == mixsim::core::PinDirection::Inout) {
                nw.has_driver = true;
            } else {
                nw.has_consumer = true;
            }
            if (nw.sv_wire.empty()) {
                nw.sv_wire = unique_sanitized_name(p.net_name, used_wire_names, "w_");
            }
        }
    }

    for (auto& [nname, nw] : nets) {
        (void)nname;
        if (nw.has_driver && nw.has_consumer) nw.needs_wire = true;
    }

    // Top-level ports:
    //   - Boundary inputs not driven by another digital instance inside wrapper (deduplicated by spice_node).
    //   - Boundary outputs (and inouts) per driving instance port.
    std::vector<std::string> port_decls;
    std::vector<std::string> wire_decls;
    std::vector<std::string> assigns;
    std::vector<std::string> inst_blocks;

    std::map<std::string, std::string> spice_in_to_sv_port;
    std::set<std::string> declared_wires;

    for (const auto& [nname, nw] : nets) {
        (void)nname;
        if (nw.needs_wire && declared_wires.insert(nw.sv_wire).second) {
            wire_decls.push_back("    logic " + sv_range(nw.msb, nw.lsb) + nw.sv_wire + ";");
        }
    }

    std::set<std::string> used_inst_names;
    std::set<std::string> used_port_names;
    for (const auto& inst : instances) {
        const std::string safe_inst = unique_sanitized_name(inst.instance_id, used_inst_names);
        std::vector<std::string> port_conns;

        for (const auto& p : inst.ports) {
            const auto& nw = nets[p.net_name];
            std::string expr;

            if (p.is_internal_only) {
                if (nw.needs_wire) {
                    expr = nw.sv_wire;
                } else {
                    const std::string local_w = nw.sv_wire;
                    if (declared_wires.insert(local_w).second) {
                        wire_decls.push_back("    logic " + sv_range(p.msb, p.lsb) + local_w + ";");
                    }
                    expr = local_w;
                }
            } else if (p.direction == mixsim::core::PinDirection::Input) {
                if (nw.has_driver) {
                    // Driven by another digital instance inside this wrapper (zero-latency internal edge).
                    expr = nw.sv_wire;
                } else {
                    auto it = spice_in_to_sv_port.find(p.spice_node);
                    if (it == spice_in_to_sv_port.end()) {
                        std::string sv_port = unique_sanitized_name(p.spice_node, used_port_names, "in_");
                        spice_in_to_sv_port[p.spice_node] = sv_port;
                        port_decls.push_back("    input  logic " + sv_range(p.msb, p.lsb) + sv_port);
                        auto nodes = expand_nodes(p.spice_node, p.msb, p.lsb);
                        plan.in_port_nodes[sv_port] = nodes;
                        if (p.width() > 1) {
                            plan.bus_metadata[inst.instance_id + "." + p.port_name] = nodes;
                            const int step = (p.msb >= p.lsb) ? -1 : 1;
                            int b = p.msb;
                            for (const auto& n : nodes) {
                                plan.signal_aliases[to_lower_copy(n)] =
                                    inst.instance_id + "." + p.port_name + "[" + std::to_string(b) + "]";
                                b += step;
                            }
                        } else {
                            plan.signal_aliases[to_lower_copy(nodes.front())] =
                                inst.instance_id + "." + p.port_name;
                        }
                        expr = sv_port;
                    } else {
                        expr = it->second;
                    }
                }
            } else {
                // Boundary Output / Inout port (avoid "__" which Verilator mangles in Vlng.h).
                std::string sv_port = unique_sanitized_name(safe_inst + "_p_" + p.port_name, used_port_names, "out_");
                port_decls.push_back("    output logic " + sv_range(p.msb, p.lsb) + sv_port);
                auto nodes = expand_nodes(p.spice_node, p.msb, p.lsb);
                plan.out_port_nodes[sv_port] = nodes;
                if (p.width() > 1) {
                    plan.bus_metadata[inst.instance_id + "." + p.port_name] = nodes;
                    const int step = (p.msb >= p.lsb) ? -1 : 1;
                    int b = p.msb;
                    for (const auto& n : nodes) {
                        plan.signal_aliases[to_lower_copy(n)] =
                            inst.instance_id + "." + p.port_name + "[" + std::to_string(b) + "]";
                        b += step;
                    }
                } else {
                    plan.signal_aliases[to_lower_copy(nodes.front())] =
                        inst.instance_id + "." + p.port_name;
                }
                if (nw.needs_wire) {
                    expr = nw.sv_wire;
                    assigns.push_back("    assign " + sv_port + " = " + nw.sv_wire + ";");
                } else {
                    expr = sv_port;
                }
            }

            port_conns.push_back("        ." + p.port_name + "(" + expr + ")");
        }

        std::ostringstream ib;
        ib << "    " << inst.top_module;
        if (!inst.module_params.empty()) {
            ib << " #(";
            bool first = true;
            for (const auto& [k, v] : inst.module_params) {
                if (!first) ib << ", ";
                first = false;
                ib << "." << k << "(" << v << ")";
            }
            ib << ")";
        }
        ib << " u_" << safe_inst << " (\n";
        for (std::size_t i = 0; i < port_conns.size(); ++i) {
            ib << port_conns[i] << (i + 1 < port_conns.size() ? "," : "") << "\n";
        }
        ib << "    );";
        inst_blocks.push_back(ib.str());
    }

    std::ostringstream sv;
    sv << "// Auto-generated by MixSim multi_block_wrapper\n";
    sv << "module mixsim_digital_top";
    if (!port_decls.empty()) {
        sv << " (\n";
        for (std::size_t i = 0; i < port_decls.size(); ++i) {
            sv << port_decls[i] << (i + 1 < port_decls.size() ? "," : "") << "\n";
        }
        sv << ");\n";
    } else {
        sv << ";\n";
    }
    for (const auto& w : wire_decls) sv << w << "\n";
    if (!wire_decls.empty()) sv << "\n";
    for (const auto& ib : inst_blocks) sv << ib << "\n\n";
    for (const auto& a : assigns) sv << a << "\n";
    sv << "endmodule\n";
    plan.sv_text = sv.str();
    return plan;
}

bool map_ordered_spice_nodes(const CompiledVerilogModule& mod,
                             const WrapperPlan& plan,
                             MultiBlockCompileResult& res) {
    res.input_spice_nodes.clear();
    res.output_spice_nodes.clear();
    for (const auto& p : mod.inputs) {
        auto it = plan.in_port_nodes.find(p.name);
        if (it == plan.in_port_nodes.end()) {
            res.error_message = "Compiled wrapper input port '" + p.name + "' does not match generated port map.";
            return false;
        }
        for (const auto& n : it->second) res.input_spice_nodes.push_back(n);
    }
    for (const auto& p : mod.outputs) {
        auto it = plan.out_port_nodes.find(p.name);
        if (it == plan.out_port_nodes.end()) {
            res.error_message = "Compiled wrapper output port '" + p.name + "' does not match generated port map.";
            return false;
        }
        for (const auto& n : it->second) res.output_spice_nodes.push_back(n);
    }
    // Handle case where Verilator emitted unique sanitized inout port names.
    for (const auto& p : mod.inouts) {
        auto it = plan.out_port_nodes.find(p.name);
        if (it == plan.out_port_nodes.end()) {
            res.error_message = "Compiled wrapper inout port '" + p.name + "' does not match generated port map.";
            return false;
        }
        for (const auto& n : it->second) res.output_spice_nodes.push_back(n);
    }
    return true;
}

} // namespace

MultiBlockCompileResult compile_multi_block_digital(
    const std::vector<mixsim::core::DigitalInstanceSpec>& instances,
    const MultiBlockCompileOptions& opts) {
    MultiBlockCompileResult res;
    if (instances.empty()) {
        res.error_message = "No digital instances provided.";
        return res;
    }

    std::string err;
    WrapperPlan plan = generate_wrapper_sv(instances, err);
    if (!err.empty()) {
        res.error_message = err;
        return res;
    }
    res.wrapper_sv_text = plan.sv_text;
    res.signal_aliases = plan.signal_aliases;
    res.bus_metadata = plan.bus_metadata;

    // Gather unique source files & inline sources for compilation and hashing.
    std::vector<std::string> unique_files;
    std::set<std::string> seen_files;
    std::vector<std::pair<std::string, std::string>> inline_sources;
    std::set<std::string> seen_inline_keys;
    std::ostringstream hash_input;
    hash_input << plan.sv_text << "\n--timing=" << (opts.enable_timing ? "1" : "0") << "\n";
    hash_input << "--ver=" << verilator_version_banner() << "\n";

    for (const auto& inst : instances) {
        for (const auto& f : inst.source_files) {
            if (!fs::is_regular_file(f)) {
                res.error_message = "MISSING_MODEL_FILE: Verilog source not found: " + f;
                return res;
            }
            const std::string canon = fs::weakly_canonical(f).generic_string();
            if (seen_files.insert(canon).second) {
                unique_files.push_back(canon);
                hash_input << "--file=" << canon << "\n" << read_file_bytes(canon) << "\n";
            }
        }
        if (!inst.inline_source.empty()) {
            const std::string key = sanitize_ident(inst.top_module) + ".sv";
            if (seen_inline_keys.insert(key).second) {
                inline_sources.push_back({key, inst.inline_source});
                hash_input << "--inline=" << key << "\n" << inst.inline_source << "\n";
            }
        }
    }

    res.content_hash = compute_hash_hex(hash_input.str());

    const fs::path cache_root = opts.cache_dir.empty()
        ? (fs::temp_directory_path() / "mixsim_dcosim_cache")
        : fs::absolute(opts.cache_dir);
    const fs::path build_dir = cache_root / res.content_hash;
    const fs::path wrapper_path = build_dir / "mixsim_digital_top.sv";
    const fs::path meta_path = build_dir / "meta.json";
#ifdef _WIN32
    const fs::path expected_lib = build_dir / "mixsim_digital_top.dll";
#else
    const fs::path expected_lib = build_dir / "mixsim_digital_top.so";
#endif

    res.wrapper_sv_path = wrapper_path.generic_string();

    // Fast path: content-hash cache hit.
    if (fs::is_regular_file(expected_lib) && fs::is_regular_file(meta_path)) {
        try {
            auto meta = nlohmann::ordered_json::parse(read_file_bytes(meta_path));
            res.library_path = expected_lib.generic_string();
            res.input_spice_nodes = meta.value("input_spice_nodes", std::vector<std::string>{});
            res.output_spice_nodes = meta.value("output_spice_nodes", std::vector<std::string>{});
            res.cache_hit = true;
            res.ok = true;
            return res;
        } catch (...) {
            // Rebuild if cached metadata is unreadable.
        }
    }

    try {
        fs::create_directories(build_dir);
        mixsim::core::atomic_write_text(wrapper_path, plan.sv_text);

        std::vector<std::string> extras = unique_files;
        for (const auto& [fname, src] : inline_sources) {
            const fs::path ip = build_dir / fname;
            mixsim::core::atomic_write_text(ip, src);
            extras.push_back(ip.generic_string());
        }

        VerilatorDriver vdrv;
        VerilatorCompileOptions vopts;
        vopts.out_dir = build_dir.string();
        vopts.module_name = "mixsim_digital_top";
        vopts.enable_timing = opts.enable_timing;
        vopts.extra_verilog_files = std::move(extras);
        vopts.include_dirs = opts.include_dirs;

        auto compiled = vdrv.compile(wrapper_path.string(), vopts);
        res.library_path = compiled.d_cosim_path;
        if (!map_ordered_spice_nodes(compiled, plan, res)) {
            return res;
        }

        nlohmann::ordered_json meta = {
            {"content_hash", res.content_hash},
            {"library_path", res.library_path},
            {"input_spice_nodes", res.input_spice_nodes},
            {"output_spice_nodes", res.output_spice_nodes},
            {"aliases", res.signal_aliases},
            {"buses", res.bus_metadata},
        };
        mixsim::core::atomic_write_text(meta_path, meta.dump(2) + "\n");
        res.ok = true;
        return res;
    } catch (const std::exception& ex) {
        res.error_message = ex.what();
        return res;
    }
}

std::string bind_multi_block_d_cosim(const std::string& netlist_text,
                                     const MultiBlockCompileResult& mod) {
    std::ostringstream dev_line;
    dev_line << "adigital_top";
    if (!mod.input_spice_nodes.empty()) {
        dev_line << " [";
        for (std::size_t i = 0; i < mod.input_spice_nodes.size(); ++i) {
            if (i) dev_line << " ";
            dev_line << mod.input_spice_nodes[i];
        }
        dev_line << "]";
    }
    if (!mod.output_spice_nodes.empty()) {
        dev_line << " [";
        for (std::size_t i = 0; i < mod.output_spice_nodes.size(); ++i) {
            if (i) dev_line << " ";
            dev_line << mod.output_spice_nodes[i];
        }
        dev_line << "]";
    }
    dev_line << " digital_top_mod";

    std::istringstream iss(netlist_text);
    std::ostringstream out;
    std::string line;
    while (std::getline(iss, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.rfind("adigital_top ", 0) == 0 || line == "adigital_top") {
            out << dev_line.str() << "\n";
        } else if (line.rfind(".model digital_top_mod d_cosim", 0) == 0) {
            out << ".model digital_top_mod d_cosim simulation=\"" << mod.library_path << "\"\n";
        } else {
            out << line << "\n";
        }
    }
    return out.str();
}

} // namespace mixsim::sim

#include "core/netlist/netlist_compiler.hpp"
#include "core/model/symbol_definition.hpp"
#include "core/netlist/spice_model_parser.hpp"
#include "core/workspace/workspace.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <locale>
#include <set>
#include <sstream>

namespace mixsim::core {

namespace {

namespace fs = std::filesystem;

std::string to_lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
    return s;
}

std::string to_upper(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char ch) { return static_cast<char>(std::toupper(ch)); });
    return s;
}

std::string trim(const std::string& s) {
    auto b = s.find_first_not_of(" \t\r\n");
    if (b == std::string::npos) return {};
    auto e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

std::string sanitize_id(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (char ch : s) {
        if (std::isalnum(static_cast<unsigned char>(ch)) || ch == '_') out.push_back(ch);
        else out.push_back('_');
    }
    return out;
}

std::string read_file_text(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    if (!in) return {};
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

DiagnosticCode map_tool_diag_code(const std::string& code) {
    if (code == "MISSING_SYMBOL") return DiagnosticCode::UnknownSymbol;
    if (code == "MISSING_MODEL_FILE") return DiagnosticCode::MissingModelFile;
    if (code == "SUBCKT_PIN_MISMATCH") return DiagnosticCode::SubcktPinMismatch;
    if (code == "VERILOG_PORT_MISMATCH") return DiagnosticCode::VerilogPortMismatch;
    if (code == "FLOATING_PIN") return DiagnosticCode::FloatingPin;
    if (code == "DUPLICATE_REF") return DiagnosticCode::DuplicateComponentId;
    if (code == "MISSING_GROUND") return DiagnosticCode::MissingGround;
    if (code == "BUS_WIDTH_MISMATCH") return DiagnosticCode::BusWidthMismatch;
    if (code == "DIGITAL_DRIVER_CONFLICT") return DiagnosticCode::DigitalDriverConflict;
    if (code == "SHORT_CIRCUIT") return DiagnosticCode::ShortCircuit;
    if (code == "INVALID_BRIDGE_CONFIG") return DiagnosticCode::InvalidBridgeConfig;
    if (code == "UNPOWERED_SUBCKT") return DiagnosticCode::UnpoweredSubckt;
    if (code == "PATH_TRAVERSAL") return DiagnosticCode::PathTraversal;
    if (code == "INVALID_SCHEMA") return DiagnosticCode::InvalidSchema;
    if (code == "SIM_ERROR") return DiagnosticCode::SimError;
    return DiagnosticCode::InvalidSchema;
}

CompileDiagnostic from_tool_diag(const ToolDiagnostic& td,
                                 const std::string& comp_id_override = {}) {
    CompileDiagnostic cd;
    if (td.severity == "info") cd.severity = DiagnosticSeverity::Info;
    else if (td.severity == "warning") cd.severity = DiagnosticSeverity::Warning;
    else cd.severity = DiagnosticSeverity::Error;
    cd.code = map_tool_diag_code(td.code);
    cd.erc_code = td.code;
    cd.message = td.message;
    cd.component_id = comp_id_override.empty() ? td.instance_id : comp_id_override;
    cd.pin_id = td.pin_id;
    cd.net_name = td.net_name;
    cd.suggestion = td.suggestion;
    return cd;
}

bool is_meta_or_bridge_key(const std::string& k) {
    static const std::set<std::string> kSkip = {
        "vil", "vih", "vol", "voh", "t_rise", "t_fall", "r_out",
        "rise_delay", "fall_delay", "clk_hz", "clock_hz", "freq", "freq_hz", "note"
    };
    return kSkip.count(to_lower(k)) > 0;
}

std::string resolve_prefix(const Component& comp, const Symbol* sym) {
    if (sym && !sym->spice_prefix.empty()) return to_upper(sym->spice_prefix);
    const std::string sid = to_upper(comp.symbol_id);
    if (sid == "GND" || sid == "CLK" || sid == "VERILOG" || sid == "D_COSIM" || sid == "D_OSC") {
        return sid;
    }
    if (sid.rfind("BUILTIN:POWER:GND", 0) == 0) return "GND";
    if (sid.rfind("BUILTIN:DIGITAL:CLK", 0) == 0) return "CLK";
    if (sid.rfind("BUILTIN:DIGITAL:VERILOG", 0) == 0) return "VERILOG";
    if (!comp.id.empty()) return std::string(1, static_cast<char>(std::toupper(static_cast<unsigned char>(comp.id[0]))));
    return sid;
}

bool is_ground_comp(const Component& comp, const Symbol* sym) {
    return resolve_prefix(comp, sym) == "GND";
}

bool is_clock_comp(const Component& comp, const Symbol* sym) {
    const std::string p = resolve_prefix(comp, sym);
    return p == "CLK" || p == "D_OSC";
}

bool is_verilog_comp(const Component& comp, const Symbol* sym, const SymbolDefinition* symdef) {
    if (symdef && symdef->backend == "verilator_dcosim") return true;
    const std::string p = resolve_prefix(comp, sym);
    return p == "VERILOG" || p == "D_COSIM";
}

std::optional<double> parse_pulse_freq_hz(const std::string& value) {
    const std::string lower = to_lower(value);
    const auto pos = lower.find("pulse");
    if (pos == std::string::npos) return std::nullopt;
    const auto lp = value.find('(', pos);
    const auto rp = value.find(')', lp == std::string::npos ? pos : lp);
    if (lp == std::string::npos || rp == std::string::npos || rp <= lp + 1) return std::nullopt;

    std::string inner = value.substr(lp + 1, rp - lp - 1);
    std::replace(inner.begin(), inner.end(), ',', ' ');
    std::istringstream iss(inner);
    std::vector<std::string> tokens;
    std::string tok;
    while (iss >> tok) tokens.push_back(tok);
    if (tokens.size() < 7) return std::nullopt;
    auto per = parse_spice_number(tokens[6]);
    if (!per || *per <= 0.0) return std::nullopt;
    return 1.0 / *per;
}

double detect_max_digital_clock_hz(const SchematicDocument& doc,
                                     const std::map<std::string, SymbolDefinition>& symdefs) {
    double max_hz = doc.digital_clock_hz > 0.0 ? doc.digital_clock_hz : 0.0;
    for (const auto& comp : doc.components) {
        const Symbol* sym = doc.find_symbol(comp.symbol_id);
        const SymbolDefinition* sd = symdefs.count(comp.id) ? &symdefs.at(comp.id) : nullptr;
        if (sd && sd->binding.clk_hint_hz > max_hz) {
            max_hz = sd->binding.clk_hint_hz;
        }
        if (is_clock_comp(comp, sym)) {
            std::string fstr;
            if (auto it = comp.params.find("freq"); it != comp.params.end()) fstr = it->second;
            else if (auto it2 = comp.params.find("freq_hz"); it2 != comp.params.end()) fstr = it2->second;
            else fstr = comp.value;
            if (auto f = parse_spice_number(fstr); f && *f > max_hz) {
                max_hz = *f;
            }
        }
        if (is_verilog_comp(comp, sym, sd)) {
            for (const char* key : {"clk_hz", "clock_hz", "freq"}) {
                if (auto it = comp.params.find(key); it != comp.params.end()) {
                    if (auto f = parse_spice_number(it->second); f && *f > max_hz) {
                        max_hz = *f;
                    }
                }
            }
        }
        if (auto pf = parse_pulse_freq_hz(comp.value); pf && *pf > max_hz) {
            max_hz = *pf;
        }
    }
    return max_hz;
}

// Precedence: base (workspace/doc default) -> symbol binding -> component bridge -> component params -> pin bridge.
BridgeParams resolve_bridge_params(const BridgeParams& base,
                                   const SymbolDefinition* symdef,
                                   const Component* comp,
                                   const Pin* pin) {
    BridgeParams b = base;
    if (symdef && symdef->binding.bridge) b = *symdef->binding.bridge;
    if (comp && comp->bridge) b = *comp->bridge;
    if (comp) {
        auto apply = [&](const char* key, double& target) {
            if (auto it = comp->params.find(key); it != comp->params.end()) {
                if (auto v = parse_spice_number(it->second)) target = *v;
            }
        };
        apply("vil", b.vil);
        apply("vih", b.vih);
        apply("vol", b.vol);
        apply("voh", b.voh);
        apply("t_rise", b.t_rise);
        apply("t_fall", b.t_fall);
        apply("r_out", b.r_out);
        apply("rise_delay", b.rise_delay);
        apply("fall_delay", b.fall_delay);
    }
    if (pin && pin->bridge) b = *pin->bridge;
    return b;
}

bool validate_bridge_params_compile(const BridgeParams& b,
                                    const std::string& comp_id,
                                    const std::string& pin_id,
                                    const std::string& net_name,
                                    std::vector<CompileDiagnostic>& diags) {
    bool ok = true;
    auto fail = [&](const std::string& msg, const std::string& sug) {
        ok = false;
        diags.push_back({DiagnosticSeverity::Error, DiagnosticCode::InvalidBridgeConfig,
                         msg, comp_id, pin_id, net_name, sug, "INVALID_BRIDGE_CONFIG"});
    };
    if (!(b.vil < b.vih)) fail("Bridge requires VIL < VIH on net '" + net_name + "'", "Set vil < vih.");
    if (!(b.vol < b.voh)) fail("Bridge requires VOL < VOH on net '" + net_name + "'", "Set vol < voh.");
    if (b.t_rise < 0.0 || b.t_fall < 0.0) fail("Bridge rise/fall times must be >= 0 on net '" + net_name + "'", "Use non-negative transition times.");
    if (b.rise_delay < 0.0 || b.fall_delay < 0.0) fail("Bridge delays must be >= 0 on net '" + net_name + "'", "Use non-negative delay values.");
    if (b.r_out < 0.0) fail("Bridge r_out must be >= 0 on net '" + net_name + "'", "Set r_out >= 0.");
    return ok;
}

std::string ensure_spice_prefix(const std::string& prefix, const std::string& id) {
    if (id.empty()) return prefix + "1";
    if (std::toupper(static_cast<unsigned char>(id[0])) == std::toupper(static_cast<unsigned char>(prefix[0]))) {
        return id;
    }
    return prefix + id;
}

bool requires_spice_model(const std::string& prefix) {
    return prefix == "D" || prefix == "Q" || prefix == "M" || prefix == "S";
}

std::optional<std::string> builtin_model_card(const std::string& model_name) {
    const std::string upper = to_upper(trim(model_name));
    if (upper == "1N4148" || upper == "D_DEFAULT") {
        return ".model " + model_name + " D(Is=2.52e-9 Rs=0.568 N=1.752 Cjo=4p M=0.4 tt=20n)";
    }
    if (upper == "1N4007") {
        return ".model " + model_name + " D(Is=7.02e-9 Rs=0.034 N=1.808 Cjo=26p M=0.333 tt=5u)";
    }
    if (upper == "2N2222") {
        return ".model " + model_name + " NPN(Is=14.34f Bf=255.9 Vaf=74.03 Ikf=0.2847 Cje=22.01p Cjc=7.306p)";
    }
    if (upper == "2N7000") {
        return ".model " + model_name + " NMOS(Level=1 Vto=2.0 Kp=0.12 Rd=0.5 Rs=0.5)";
    }
    if (upper == "SW_IDEAL") {
        return ".model " + model_name + " SW(Vt=2.5 Vh=0.1 Ron=0.1 Roff=1e9)";
    }
    return std::nullopt;
}

bool has_explicit_model_directive(const SchematicDocument& doc, const std::string& model_name) {
    const std::string target = to_lower(trim(model_name));
    if (target.empty()) return false;
    for (const auto& d : doc.directives) {
        if (d.type != SimulationDirective::Type::Model && d.type != SimulationDirective::Type::Raw) continue;
        std::istringstream iss(d.raw_text);
        std::string kw, name;
        if (iss >> kw >> name && to_lower(kw) == ".model" && to_lower(name) == target) {
            return true;
        }
    }
    return false;
}

std::string resolve_model_file(const std::string& rel_path,
                               const CompileOptions& opts,
                               const std::string& comp_id,
                               std::vector<CompileDiagnostic>& diags) {
    if (rel_path.empty()) return {};
    try {
        fs::path resolved;
        if (opts.workspace) {
            resolved = opts.workspace->resolve_confined_path(rel_path);
        } else {
            if (!is_safe_relative_path(rel_path)) {
                diags.push_back({DiagnosticSeverity::Error, DiagnosticCode::PathTraversal,
                                 "Model path escapes allowed directory: " + rel_path,
                                 comp_id, "", "", "Use a workspace-relative path without '..'.", "PATH_TRAVERSAL"});
                return {};
            }
            resolved = opts.base_dir.empty() ? fs::path(rel_path) : (fs::path(opts.base_dir) / rel_path);
            resolved = fs::weakly_canonical(resolved);
        }
        if (!fs::is_regular_file(resolved)) {
            diags.push_back({DiagnosticSeverity::Error, DiagnosticCode::MissingModelFile,
                             "Model or source file not found: " + rel_path,
                             comp_id, "", "", "Import the file into the workspace or fix the symbol binding path.", "MISSING_MODEL_FILE"});
            return {};
        }
        return resolved.generic_string();
    } catch (const std::exception& ex) {
        diags.push_back({DiagnosticSeverity::Error, DiagnosticCode::PathTraversal,
                         ex.what(), comp_id, "", "", "Keep all model paths inside the workspace root.", "PATH_TRAVERSAL"});
        return {};
    }
}

bool is_legacy_builtin_symbol(const SymbolDefinition* sd) {
    if (!sd || sd->id.rfind("builtin:", 0) != 0) return true;
    static const std::set<std::string> kLegacy = {
        "builtin:passive:R", "builtin:passive:C", "builtin:passive:L",
        "builtin:source:V", "builtin:source:I", "builtin:source:E",
        "builtin:semiconductor:D", "builtin:semiconductor:Q", "builtin:semiconductor:M",
        "builtin:switch:S", "builtin:power:GND", "builtin:digital:CLK",
        "builtin:digital:VERILOG",
    };
    return kLegacy.count(sd->id) > 0;
}

std::string lookup_param_value(const Component& comp,
                               const SymbolDefinition* sd,
                               const std::string& key) {
    if (auto it = comp.params.find(key); it != comp.params.end() && !it->second.empty()) {
        return it->second;
    }
    const std::string low = to_lower(key);
    for (const auto& [k, v] : comp.params) {
        if (to_lower(k) == low && !v.empty()) return v;
    }
    if (key == "value" && !comp.value.empty()) return comp.value;
    if (sd) {
        for (const auto& pr : sd->params) {
            if (to_lower(pr.name) == low) return pr.default_value;
        }
    }
    return {};
}

// Parse ".model NAME TYPE(k1=v1 k2=v2 ...)" and apply case-insensitive parameter overrides.
std::string build_overridden_model_card(const std::string& base_card,
                                        const std::string& new_model_name,
                                        const std::map<std::string, std::string>& overrides) {
    const std::string text = trim(base_card);
    if (text.empty()) return {};
    auto lp = text.find('(');
    auto rp = text.rfind(')');
    std::string header = (lp != std::string::npos) ? trim(text.substr(0, lp)) : text;
    std::string body = (lp != std::string::npos && rp != std::string::npos && rp > lp)
        ? text.substr(lp + 1, rp - lp - 1)
        : "";

    std::istringstream hiss(header);
    std::string kw, old_name, mtype;
    if (!(hiss >> kw >> old_name >> mtype)) return text;

    // Preserve parameter insertion order with case-insensitive replacement.
    std::vector<std::pair<std::string, std::string>> kvs;
    std::map<std::string, std::size_t> key_idx;
    std::istringstream biss(body);
    std::string tok;
    while (biss >> tok) {
        auto eq = tok.find('=');
        if (eq == std::string::npos || eq == 0) continue;
        std::string k = tok.substr(0, eq);
        std::string v = tok.substr(eq + 1);
        key_idx[to_lower(k)] = kvs.size();
        kvs.push_back({k, v});
    }
    for (const auto& [k, v] : overrides) {
        if (v.empty()) continue;
        const std::string kl = to_lower(k);
        if (auto it = key_idx.find(kl); it != key_idx.end()) {
            kvs[it->second].second = v;
        } else {
            key_idx[kl] = kvs.size();
            kvs.push_back({k, v});
        }
    }

    std::ostringstream oss;
    oss << ".model " << new_model_name << " " << mtype << "(";
    for (std::size_t i = 0; i < kvs.size(); ++i) {
        if (i) oss << " ";
        oss << kvs[i].first << "=" << kvs[i].second;
    }
    oss << ")";
    return oss.str();
}

std::string expand_card_template(const std::string& tpl,
                                 const Component& comp,
                                 const SymbolDefinition* sd,
                                 const std::string& model_name,
                                 const std::map<std::pair<std::string, std::string>, std::string>& emitted_pin_node) {
    std::string out;
    std::size_t pos = 0;
    const std::string eff_ref = (sd && sd->ref_prefix.size() == 1)
        ? ensure_spice_prefix(sd->ref_prefix, sanitize_id(comp.id))
        : sanitize_id(comp.id);
    const std::string eff_val = !comp.value.empty() ? comp.value : lookup_param_value(comp, sd, "value");
    while (pos < tpl.size()) {
        auto lb = tpl.find('{', pos);
        if (lb == std::string::npos) {
            out += tpl.substr(pos);
            break;
        }
        out += tpl.substr(pos, lb - pos);
        auto rb = tpl.find('}', lb + 1);
        if (rb == std::string::npos) {
            out += tpl.substr(lb);
            break;
        }
        std::string token = tpl.substr(lb + 1, rb - lb - 1);
        if (token == "REF") {
            out += eff_ref;
        } else if (token == "MODEL") {
            out += model_name;
        } else if (token == "VALUE") {
            out += eff_val;
        } else if (token == "PARAMS") {
            std::string ps;
            for (const auto& [k, v] : comp.params) {
                if (is_meta_or_bridge_key(k) || to_lower(k) == "value" || v.empty()) continue;
                if (!ps.empty()) ps += " ";
                ps += k + "=" + v;
            }
            if (ps.empty() && sd) {
                for (const auto& pr : sd->params) {
                    if (is_meta_or_bridge_key(pr.name) || to_lower(pr.name) == "value" || pr.default_value.empty()) continue;
                    if (!ps.empty()) ps += " ";
                    ps += pr.name + "=" + pr.default_value;
                }
            }
            out += ps;
        } else if (token.rfind("PARAM:", 0) == 0) {
            out += lookup_param_value(comp, sd, token.substr(6));
        } else if (token.rfind("PIN:", 0) == 0) {
            std::string pid = token.substr(4);
            if (auto it = emitted_pin_node.find({comp.id, pid}); it != emitted_pin_node.end()) {
                out += it->second;
            } else {
                out += "0";
            }
        } else {
            out += "{" + token + "}";
        }
        pos = rb + 1;
    }
    return trim(out);
}

const Pin* find_pin(const std::vector<Pin>& pins, const std::string& pin_id) {
    for (const auto& p : pins) {
        if (p.id == pin_id) return &p;
    }
    return nullptr;
}

std::vector<std::string> expand_port_nodes(const DigitalPortConnection& p) {
    std::vector<std::string> nodes;
    const int w = p.width();
    if (w <= 1) {
        nodes.push_back(p.spice_node);
        return nodes;
    }
    const int step = (p.msb >= p.lsb) ? -1 : 1;
    for (int b = p.msb; ; b += step) {
        nodes.push_back(p.spice_node + "_b" + std::to_string(b));
        if (b == p.lsb) break;
    }
    return nodes;
}

} // namespace

std::optional<double> parse_spice_number(const std::string& text) noexcept {
    std::string s = trim(text);
    if (s.empty()) return std::nullopt;

    const char* start = s.c_str();
    char* end = nullptr;
    double value = std::strtod(start, &end);
    if (end == start || !std::isfinite(value)) return std::nullopt;

    std::string raw_suffix = trim(std::string(end));
    if (raw_suffix.empty()) return value;
    std::string suffix = to_lower(raw_suffix);

    auto starts_with = [&](const char* p) {
        std::size_t n = std::char_traits<char>::length(p);
        return suffix.size() >= n && suffix.compare(0, n, p) == 0;
    };

    double scale = 1.0;
    if (raw_suffix.size() >= 3 && raw_suffix[0] == 'M' &&
        (raw_suffix[1] == 'H' || raw_suffix[1] == 'h') &&
        (raw_suffix[2] == 'z' || raw_suffix[2] == 'Z')) {
        scale = 1e6;
    } else if (starts_with("meg")) scale = 1e6;
    else if (starts_with("mil")) scale = 25.4e-6;
    else if (starts_with("t")) scale = 1e12;
    else if (starts_with("g")) scale = 1e9;
    else if (starts_with("k")) scale = 1e3;
    else if (starts_with("farad")) scale = 1.0;
    else if (starts_with("hz") || starts_with("v") || starts_with("a") ||
             starts_with("ohm") || starts_with("s")) {
        scale = 1.0;
    } else if (starts_with("m")) scale = 1e-3;
    else if (starts_with("u")) scale = 1e-6;
    else if (starts_with("n")) scale = 1e-9;
    else if (starts_with("p")) scale = 1e-12;
    else if (starts_with("f")) scale = 1e-15;
    else return std::nullopt;

    return value * scale;
}

std::string format_spice_number(double value) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << std::setprecision(12) << value;
    return oss.str();
}

CompiledNetlist compile_netlist(const SchematicDocument& raw_doc,
                                const CompileOptions& opts) {
    CompiledNetlist out;
    out.waveform_aliases = raw_doc.waveform_aliases;

    // 0. Resolve workspace & built-in symbols into a working SchematicDocument copy.
    SchematicDocument doc = raw_doc;
    std::map<std::string, SymbolDefinition> comp_symdefs;
    std::set<std::string> added_legacy_sym_ids;

    for (const auto& comp : doc.components) {
        std::optional<SymbolDefinition> found;
        if (opts.workspace) {
            found = opts.workspace->get_symbol(comp.symbol_id);
        } else if (comp.symbol_id.rfind("builtin:", 0) == 0 ||
                   raw_doc.find_symbol(comp.symbol_id) == nullptr) {
            if (const auto* bi = find_builtin_symbol(comp.symbol_id)) {
                found = *bi;
            }
        }
        if (found) {
            comp_symdefs.emplace(comp.id, *found);
            if (doc.find_symbol(comp.symbol_id) == nullptr &&
                added_legacy_sym_ids.insert(comp.symbol_id).second) {
                Symbol legacy = found->to_legacy_symbol();
                legacy.id = comp.symbol_id;
                doc.symbols.push_back(std::move(legacy));
            }
        }
    }

    // 1. Connectivity extraction (Union-Find).
    ConnectivityResult conn = extract_connectivity(doc);
    out.nets = conn.nets;
    out.diagnostics = conn.diagnostics;

    std::map<std::string, const Component*> comp_map;
    std::set<std::string> verilog_comp_ids;
    std::set<std::string> subckt_comp_ids;
    bool any_ws_verilator_symbol = false;

    for (const auto& c : doc.components) {
        comp_map.emplace(c.id, &c);
        const Symbol* sym = doc.find_symbol(c.symbol_id);
        const SymbolDefinition* sd = comp_symdefs.count(c.id) ? &comp_symdefs.at(c.id) : nullptr;
        if (is_verilog_comp(c, sym, sd)) {
            verilog_comp_ids.insert(c.id);
            if (sd && sd->backend == "verilator_dcosim" &&
                (sd->id.rfind("ws:", 0) == 0 || !sd->binding.port_map.empty())) {
                any_ws_verilator_symbol = true;
            }
        }
        if (sd && sd->backend == "ngspice_subckt") {
            subckt_comp_ids.insert(c.id);
        }
    }

    // 2. Validation: Missing Ground.
    if (!conn.has_ground && !opts.allow_missing_ground) {
        out.diagnostics.push_back({
            DiagnosticSeverity::Error,
            DiagnosticCode::MissingGround,
            "Circuit is missing a ground (GND / 0) reference",
            "", "", "0",
            "Place a GND symbol or label the reference net '0' or 'GND'."
        });
    }

    // 2b. Validation: Floating Pins & Unpowered Subcircuit Power Pins.
    std::set<std::pair<std::string, std::string>> reported_unpowered;
    for (const auto& net : conn.nets) {
        if (net.is_ground) continue;
        if (net.pins.size() == 1) {
            const auto& pref = net.pins.front();
            if (pref.domain == SignalDomain::Power && subckt_comp_ids.count(pref.component_id) > 0) {
                reported_unpowered.insert({pref.component_id, pref.pin_id});
                out.diagnostics.push_back({
                    DiagnosticSeverity::Error,
                    DiagnosticCode::UnpoweredSubckt,
                    "Power pin '" + pref.pin_id + "' on subcircuit '" + pref.component_id +
                        "' is unconnected (net '" + net.name + "')",
                    pref.component_id, pref.pin_id, net.name,
                    "Connect power pin to a supply voltage rail or ground.",
                    "UNPOWERED_SUBCKT"
                });
            } else if (opts.strict_floating_pins) {
                out.diagnostics.push_back({
                    DiagnosticSeverity::Error,
                    DiagnosticCode::FloatingPin,
                    "Floating pin '" + pref.pin_id + "' on component '" + pref.component_id +
                        "' (net '" + net.name + "' has only one connection)",
                    pref.component_id, pref.pin_id, net.name,
                    "Connect this pin to another component or net label."
                });
            }
        }
    }

    // 2c. Validation: Short Circuits & Digital Driver Conflicts.
    std::map<std::pair<std::string, std::string>, std::string> vsrc_pairs;
    for (const auto& comp : doc.components) {
        const Symbol* sym = doc.find_symbol(comp.symbol_id);
        const std::string prefix = resolve_prefix(comp, sym);
        const auto& pins = doc.effective_pins(comp);
        if (prefix == "V" && pins.size() == 2) {
            auto it0 = conn.pin_to_net.find({comp.id, pins[0].id});
            auto it1 = conn.pin_to_net.find({comp.id, pins[1].id});
            if (it0 != conn.pin_to_net.end() && it1 != conn.pin_to_net.end()) {
                if (it0->second == it1->second) {
                    out.diagnostics.push_back({
                        DiagnosticSeverity::Error,
                        DiagnosticCode::ShortCircuit,
                        "Voltage source '" + comp.id + "' is shorted across net '" + it0->second + "'",
                        comp.id, pins[0].id, it0->second,
                        "Connect the two terminals of the voltage source to distinct nets."
                    });
                } else {
                    auto key = std::minmax(it0->second, it1->second);
                    std::pair<std::string, std::string> norm{key.first, key.second};
                    auto [it, inserted] = vsrc_pairs.emplace(norm, comp.id);
                    if (!inserted) {
                        out.diagnostics.push_back({
                            DiagnosticSeverity::Error,
                            DiagnosticCode::ShortCircuit,
                            "Parallel ideal voltage sources '" + it->second + "' and '" + comp.id +
                                "' short nets '" + norm.first + "' and '" + norm.second + "'",
                            comp.id, "", norm.first,
                            "Add series resistance or remove one parallel ideal voltage source."
                        });
                    }
                }
            }
        }
    }

    for (const auto& net : conn.nets) {
        std::vector<PinRef> dig_outputs;
        for (const auto& pref : net.pins) {
            if (pref.domain == SignalDomain::Digital && pref.direction == PinDirection::Output) {
                dig_outputs.push_back(pref);
            }
        }
        if (dig_outputs.size() > 1) {
            out.diagnostics.push_back({
                DiagnosticSeverity::Error,
                DiagnosticCode::ShortCircuit,
                "Multiple digital outputs driving net '" + net.name + "'",
                dig_outputs[1].component_id, dig_outputs[1].pin_id, net.name,
                "Ensure each digital net has a single driving output.",
                "DIGITAL_DRIVER_CONFLICT"
            });
        }
    }

    // 2d. Validation: Semiconductor / switch primitives and custom symbol bindings.
    std::vector<std::string> include_files;
    std::set<std::string> seen_includes;
    std::vector<std::string> inline_blocks;
    std::set<std::string> seen_inlines;
    std::map<std::string, std::vector<std::string>> resolved_verilog_sources;

    for (const auto& comp : doc.components) {
        const Symbol* sym = doc.find_symbol(comp.symbol_id);
        const SymbolDefinition* sd = comp_symdefs.count(comp.id) ? &comp_symdefs.at(comp.id) : nullptr;
        const std::string prefix = resolve_prefix(comp, sym);

        if (is_legacy_builtin_symbol(sd)) {
            if (requires_spice_model(prefix) && trim(comp.model_name).empty() && trim(comp.value).empty()) {
                out.diagnostics.push_back({
                    DiagnosticSeverity::Error,
                    DiagnosticCode::MissingModel,
                    "Component '" + comp.id + "' (" + prefix + ") requires a SPICE model name (e.g. 1N4148, 2N2222, 2N7000, SW_IDEAL)",
                    comp.id, "", "",
                    "Specify a valid SPICE model name on the component."
                });
            }
            continue;
        }

        // Custom SymbolDefinition binding validation & deduplicated library inclusion.
        if (sd->binding.kind == "ngspice_subckt") {
            std::string subckt_text;
            if (!sd->binding.subckt_file.empty()) {
                const std::string abs_path = resolve_model_file(sd->binding.subckt_file, opts, comp.id, out.diagnostics);
                if (!abs_path.empty()) {
                    subckt_text = read_file_text(abs_path);
                    if (seen_includes.insert(abs_path).second) {
                        include_files.push_back(abs_path);
                    }
                }
            } else if (!sd->binding.inline_subckt.empty()) {
                subckt_text = sd->binding.inline_subckt;
                if (seen_inlines.insert(subckt_text).second) {
                    inline_blocks.push_back(subckt_text);
                }
            } else {
                out.diagnostics.push_back({
                    DiagnosticSeverity::Error, DiagnosticCode::MissingModelFile,
                    "Subcircuit symbol '" + sd->id + "' has neither subckt_file nor inline_subckt.",
                    comp.id, "", "", "Set binding.subckt_file or binding.inline_subckt.", "MISSING_MODEL_FILE"
                });
            }

            if (!subckt_text.empty()) {
                auto lib = parse_spice_library(subckt_text);
                const SpiceSubcktInfo* match = nullptr;
                const std::string target_name = to_lower(sd->binding.subckt_name);
                for (const auto& sc : lib.subckts) {
                    if (to_lower(sc.name) == target_name) {
                        match = &sc;
                        break;
                    }
                }
                if (!match) {
                    out.diagnostics.push_back({
                        DiagnosticSeverity::Error, DiagnosticCode::SubcktPinMismatch,
                        "Subcircuit '.subckt " + sd->binding.subckt_name + "' not found in model source for '" + comp.id + "'.",
                        comp.id, "", "", "Verify binding.subckt_name matches the .subckt declaration.", "SUBCKT_PIN_MISMATCH"
                    });
                } else {
                    auto pdiags = validate_subckt_binding(*match, sd->pins, sd->binding.pin_order, comp.id);
                    for (const auto& td : pdiags) out.diagnostics.push_back(from_tool_diag(td, comp.id));
                }
            }
        } else if (sd->binding.kind == "ngspice_primitive" || sd->binding.kind == "ngspice_model") {
            if (!sd->binding.model_file.empty()) {
                const std::string abs_path = resolve_model_file(sd->binding.model_file, opts, comp.id, out.diagnostics);
                if (!abs_path.empty() && seen_includes.insert(abs_path).second) {
                    include_files.push_back(abs_path);
                }
            } else if (!sd->binding.inline_model.empty()) {
                if (seen_inlines.insert(sd->binding.inline_model).second) {
                    inline_blocks.push_back(sd->binding.inline_model);
                }
            }
        } else if (sd->binding.kind == "verilator_dcosim") {
            std::vector<std::string> resolved_files;
            for (const auto& sf : sd->binding.source_files) {
                const std::string abs_path = resolve_model_file(sf, opts, comp.id, out.diagnostics);
                if (!abs_path.empty()) resolved_files.push_back(abs_path);
            }
            if (resolved_files.empty() && sd->binding.inline_source.empty() && !comp.verilog_path.empty()) {
                const std::string abs_path = resolve_model_file(comp.verilog_path, opts, comp.id, out.diagnostics);
                if (!abs_path.empty()) resolved_files.push_back(abs_path);
            }
            resolved_verilog_sources[comp.id] = std::move(resolved_files);

            // Validate port_map references valid symbol pins.
            std::set<std::string> pin_ids;
            for (const auto& p : sd->pins) pin_ids.insert(p.id);
            for (const auto& pm : sd->binding.port_map) {
                if (pin_ids.find(pm.pin_id) == pin_ids.end()) {
                    out.diagnostics.push_back({
                        DiagnosticSeverity::Error, DiagnosticCode::VerilogPortMismatch,
                        "binding.port_map references unknown pin '" + pm.pin_id + "' on '" + comp.id + "'.",
                        comp.id, pm.pin_id, "", "Fix binding.port_map in the symbol definition.", "VERILOG_PORT_MISMATCH"
                    });
                }
            }
        }
    }

    // 3. Smart Bridge Injection for mixed analog/digital nets.
    const BridgeParams base_bridge = opts.default_bridge.value_or(doc.default_bridge);
    std::map<std::pair<std::string, std::string>, std::string> emitted_pin_node;
    for (const auto& [k, net_name] : conn.pin_to_net) {
        emitted_pin_node.emplace(k, net_name);
    }

    std::size_t a2d_count = 0;
    std::size_t d2a_count = 0;

    for (const auto& net : conn.nets) {
        if (!(net.is_analog && net.is_digital)) continue;

        // Disallow silently bridging a multi-bit bus directly to a scalar analog net.
        for (const auto& pref : net.pins) {
            if (pref.domain == SignalDomain::Digital && pref.bit_width > 1) {
                out.diagnostics.push_back({
                    DiagnosticSeverity::Error, DiagnosticCode::BusWidthMismatch,
                    "Multi-bit digital bus pin '" + pref.pin_id + "' (" + std::to_string(pref.bit_width) +
                        " bits) on '" + pref.component_id + "' cannot connect directly to scalar analog net '" + net.name + "'.",
                    pref.component_id, pref.pin_id, net.name,
                    "Connect multi-bit bus pins only to digital nets of matching width.",
                    "BUS_WIDTH_MISMATCH"
                });
            }
        }

        std::vector<PinRef> dig_outputs;
        std::vector<PinRef> dig_inputs;
        for (const auto& pref : net.pins) {
            if (pref.domain != SignalDomain::Digital) continue;
            if (pref.direction == PinDirection::Output) dig_outputs.push_back(pref);
            else dig_inputs.push_back(pref);
        }

        const std::string net_tag = sanitize_id(net.name);

        if (!dig_outputs.empty()) {
            const auto& driver = dig_outputs.front();
            const Component* comp = comp_map.count(driver.component_id) ? comp_map.at(driver.component_id) : nullptr;
            const SymbolDefinition* sd = comp_symdefs.count(driver.component_id) ? &comp_symdefs.at(driver.component_id) : nullptr;
            const Pin* pin = comp ? find_pin(doc.effective_pins(*comp), driver.pin_id) : nullptr;
            BridgeParams bp = resolve_bridge_params(base_bridge, sd, comp, pin);
            if (!validate_bridge_params_compile(bp, driver.component_id, driver.pin_id, net.name, out.diagnostics)) {
                continue;
            }
            ++d2a_count;
            std::string dig_net = "d_" + net_tag + "_out" + std::to_string(d2a_count);
            InjectedBridge br;
            br.kind = InjectedBridge::Kind::D2A;
            br.instance_name = "abrg_d2a_" + std::to_string(d2a_count);
            br.model_name = "dac_brg_" + std::to_string(d2a_count);
            br.analog_net = net.name;
            br.digital_net = dig_net;
            br.component_id = driver.component_id;
            br.pin_id = driver.pin_id;
            br.params = bp;
            if (bp.r_out > 0.0) {
                br.internal_node = "a_" + net_tag + "_d2a" + std::to_string(d2a_count);
                br.resistor_name = "Rbrg_d2a_" + std::to_string(d2a_count);
            }
            emitted_pin_node[{driver.component_id, driver.pin_id}] = dig_net;
            for (const auto& inp : dig_inputs) {
                emitted_pin_node[{inp.component_id, inp.pin_id}] = dig_net;
            }
            out.bridges.push_back(std::move(br));
        } else if (!dig_inputs.empty()) {
            std::vector<std::pair<BridgeParams, std::vector<PinRef>>> groups;
            for (const auto& inp : dig_inputs) {
                const Component* comp = comp_map.count(inp.component_id) ? comp_map.at(inp.component_id) : nullptr;
                const SymbolDefinition* sd = comp_symdefs.count(inp.component_id) ? &comp_symdefs.at(inp.component_id) : nullptr;
                const Pin* pin = comp ? find_pin(doc.effective_pins(*comp), inp.pin_id) : nullptr;
                BridgeParams bp = resolve_bridge_params(base_bridge, sd, comp, pin);
                if (!validate_bridge_params_compile(bp, inp.component_id, inp.pin_id, net.name, out.diagnostics)) {
                    continue;
                }
                bool placed = false;
                for (auto& g : groups) {
                    if (g.first == bp) {
                        g.second.push_back(inp);
                        placed = true;
                        break;
                    }
                }
                if (!placed) groups.push_back({bp, {inp}});
            }

            for (const auto& [bp, pins] : groups) {
                ++a2d_count;
                std::string dig_net = "d_" + net_tag + "_in" + std::to_string(a2d_count);
                InjectedBridge br;
                br.kind = InjectedBridge::Kind::A2D;
                br.instance_name = "abrg_a2d_" + std::to_string(a2d_count);
                br.model_name = "adc_brg_" + std::to_string(a2d_count);
                br.analog_net = net.name;
                br.digital_net = dig_net;
                br.component_id = pins.front().component_id;
                br.pin_id = pins.front().pin_id;
                br.params = bp;
                for (const auto& inp : pins) {
                    emitted_pin_node[{inp.component_id, inp.pin_id}] = dig_net;
                }
                out.bridges.push_back(std::move(br));
            }
        }
    }

    // Check for any fatal errors before emitting SPICE text.
    const bool has_error = std::any_of(out.diagnostics.begin(), out.diagnostics.end(),
        [](const CompileDiagnostic& d) { return d.severity == DiagnosticSeverity::Error; });
    if (has_error) {
        out.ok = false;
        return out;
    }

    // 3b. Build DigitalInstanceSpec list for merged multi-block wrapper when applicable.
    out.uses_merged_verilog = !verilog_comp_ids.empty() && (
        opts.force_merged_verilog ||
        !opts.merged_verilog_dcosim_path.empty() ||
        verilog_comp_ids.size() >= 2 ||
        any_ws_verilator_symbol
    );

    if (out.uses_merged_verilog) {
        std::map<std::string, bool> net_is_internal_only;
        for (const auto& net : conn.nets) {
            bool internal = !net.is_ground && !net.is_analog && net.pins.size() >= 2;
            for (const auto& pref : net.pins) {
                if (verilog_comp_ids.count(pref.component_id) == 0) {
                    internal = false;
                    break;
                }
            }
            net_is_internal_only[net.name] = internal;
        }

        std::set<std::string> seen_in_nodes;
        for (const auto& comp : doc.components) {
            if (verilog_comp_ids.count(comp.id) == 0) continue;
            const SymbolDefinition* sd = comp_symdefs.count(comp.id) ? &comp_symdefs.at(comp.id) : nullptr;

            DigitalInstanceSpec spec;
            spec.instance_id = comp.id;
            spec.symbol_id = comp.symbol_id;
            if (sd && !sd->binding.top_module.empty()) {
                spec.top_module = sd->binding.top_module;
            } else if (!comp.model_name.empty()) {
                spec.top_module = comp.model_name;
            } else if (!comp.verilog_path.empty()) {
                spec.top_module = fs::path(comp.verilog_path).stem().string();
            } else {
                spec.top_module = sanitize_id(comp.id);
            }

            if (auto it = resolved_verilog_sources.find(comp.id); it != resolved_verilog_sources.end()) {
                spec.source_files = it->second;
            } else if (!comp.verilog_path.empty()) {
                fs::path vp(comp.verilog_path);
                if (vp.is_relative() && !opts.base_dir.empty()) vp = fs::path(opts.base_dir) / vp;
                spec.source_files.push_back(vp.generic_string());
            }
            if (sd) {
                spec.inline_source = sd->binding.inline_source;
                spec.module_params = sd->binding.module_params;
                spec.clk_hint_hz = sd->binding.clk_hint_hz;
            }
            for (const auto& [k, v] : comp.params) {
                if (!is_meta_or_bridge_key(k)) spec.module_params[k] = v;
            }

            std::map<std::string, PortMapEntry> pm_by_pin;
            if (sd) {
                for (const auto& pm : sd->binding.port_map) pm_by_pin[pm.pin_id] = pm;
            }

            for (const auto& p : doc.effective_pins(comp)) {
                DigitalPortConnection pc;
                pc.pin_id = p.id;
                pc.direction = p.direction;
                if (auto it = pm_by_pin.find(p.id); it != pm_by_pin.end()) {
                    pc.port_name = it->second.port_name;
                    pc.msb = it->second.msb;
                    pc.lsb = it->second.lsb;
                } else {
                    pc.port_name = p.name.empty() ? p.id : p.name;
                    pc.msb = std::max(0, p.bit_width - 1);
                    pc.lsb = 0;
                }
                pc.net_name = conn.pin_to_net.at({comp.id, p.id});
                pc.spice_node = emitted_pin_node.at({comp.id, p.id});
                pc.is_internal_only = net_is_internal_only[pc.net_name];

                if (!pc.is_internal_only) {
                    auto nodes = expand_port_nodes(pc);
                    if (pc.width() > 1) {
                        out.bus_metadata[comp.id + "." + pc.port_name] = nodes;
                        const int step = (pc.msb >= pc.lsb) ? -1 : 1;
                        int b = pc.msb;
                        for (const auto& n : nodes) {
                            out.waveform_aliases[to_lower(n)] =
                                comp.id + "." + pc.port_name + "[" + std::to_string(b) + "]";
                            b += step;
                        }
                    } else {
                        out.waveform_aliases[to_lower(nodes.front())] =
                            comp.id + "." + pc.port_name;
                    }

                    if (pc.direction == PinDirection::Input) {
                        for (const auto& n : nodes) {
                            if (seen_in_nodes.insert(n).second) {
                                out.digital_wrapper_in_nodes.push_back(n);
                            }
                        }
                    } else {
                        for (const auto& n : nodes) {
                            out.digital_wrapper_out_nodes.push_back(n);
                        }
                    }
                }
                spec.ports.push_back(std::move(pc));
            }
            out.digital_instances.push_back(std::move(spec));
        }
    }

    // 4. Automatic tmax calculation for .tran directives.
    out.max_digital_clock_hz = detect_max_digital_clock_hz(doc, comp_symdefs);
    const int samples_per_period = std::max(1, opts.tmax_samples_per_period);
    const double clk_tmax = (opts.auto_tmax && out.max_digital_clock_hz > 0.0)
        ? 1.0 / (out.max_digital_clock_hz * static_cast<double>(samples_per_period))
        : 0.0;

    // 5. Emit deterministic ngspice/XSPICE netlist.
    std::ostringstream sp;
    sp.imbue(std::locale::classic());
    sp << "* " << (doc.title.empty() ? "MixSim Compiled Netlist" : doc.title) << "\n";

    // Parameters (VAR directives)
    for (const auto& d : doc.directives) {
        if (d.type != SimulationDirective::Type::Var) continue;
        if (!d.var_expr.empty()) {
            sp << ".param " << d.var_name << "=" << d.var_expr << "\n";
        } else {
            sp << ".param " << d.var_name << "=" << format_spice_number(d.var_value) << "\n";
        }
    }

    // Deduplicated .include files and inline .subckt/.model blocks.
    for (const auto& inc : include_files) {
        sp << ".include \"" << inc << "\"\n";
    }
    for (const auto& blk : inline_blocks) {
        sp << blk;
        if (!blk.empty() && blk.back() != '\n') sp << "\n";
    }

    // Inline model directives
    std::set<std::string> emitted_models;
    for (const auto& d : doc.directives) {
        if (d.type == SimulationDirective::Type::Model && !d.raw_text.empty()) {
            sp << d.raw_text << "\n";
        }
    }

    // Components
    std::size_t clk_idx = 0;
    for (const auto& comp : doc.components) {
        const Symbol* sym = doc.find_symbol(comp.symbol_id);
        const SymbolDefinition* sd = comp_symdefs.count(comp.id) ? &comp_symdefs.at(comp.id) : nullptr;
        if (is_ground_comp(comp, sym)) continue;
        const auto& pins = doc.effective_pins(comp);

        if (is_clock_comp(comp, sym)) {
            if (pins.empty()) continue;
            const std::string out_node = emitted_pin_node.at({comp.id, pins[0].id});
            ++clk_idx;
            std::string mod_name = comp.model_name.empty()
                ? ("clk_mod_" + std::to_string(clk_idx))
                : comp.model_name;
            std::string fstr;
            if (auto it = comp.params.find("freq"); it != comp.params.end()) fstr = it->second;
            else if (auto it2 = comp.params.find("freq_hz"); it2 != comp.params.end()) fstr = it2->second;
            else fstr = comp.value;
            auto f_hz = parse_spice_number(fstr);
            std::string freq_token = f_hz ? format_spice_number(*f_hz) : fstr;
            sp << ensure_spice_prefix("a", comp.id) << " 0 " << out_node << " " << mod_name << "\n";
            sp << ".model " << mod_name << " d_osc cntl_array=[-1 1] freq_array=["
               << freq_token << " " << freq_token << "]\n";
            continue;
        }

        if (is_verilog_comp(comp, sym, sd)) {
            if (out.uses_merged_verilog) continue; // emitted once below as adigital_top
            std::vector<std::string> in_nodes;
            std::vector<std::string> out_nodes;
            for (const auto& p : pins) {
                const std::string& node = emitted_pin_node.at({comp.id, p.id});
                if (p.direction == PinDirection::Output) out_nodes.push_back(node);
                else in_nodes.push_back(node);
            }
            std::string mod_name = comp.model_name.empty()
                ? ("cosim_" + sanitize_id(comp.id))
                : comp.model_name;
            std::string sim_path = "__VERILOG__";
            if (auto it = opts.compiled_verilog_paths.find(comp.id); it != opts.compiled_verilog_paths.end()) {
                sim_path = it->second;
            } else if (!comp.verilog_path.empty()) {
                if (auto it2 = opts.compiled_verilog_paths.find(comp.verilog_path); it2 != opts.compiled_verilog_paths.end()) {
                    sim_path = it2->second;
                }
            }
            sp << ensure_spice_prefix("a", comp.id);
            if (!in_nodes.empty()) {
                sp << " [";
                for (std::size_t i = 0; i < in_nodes.size(); ++i) {
                    if (i) sp << " ";
                    sp << in_nodes[i];
                }
                sp << "]";
            }
            if (!out_nodes.empty()) {
                sp << " [";
                for (std::size_t i = 0; i < out_nodes.size(); ++i) {
                    if (i) sp << " ";
                    sp << out_nodes[i];
                }
                sp << "]";
            }
            sp << " " << mod_name << "\n";
            sp << ".model " << mod_name << " d_cosim simulation=\"" << sim_path << "\"\n";
            continue;
        }

        // Custom ngspice_subckt emission with exact positional pin_order.
        if (sd && sd->binding.kind == "ngspice_subckt") {
            sp << ensure_spice_prefix("X", sanitize_id(comp.id));
            for (const auto& pid : sd->binding.pin_order) {
                sp << " " << emitted_pin_node.at({comp.id, pid});
            }
            sp << " " << sd->binding.subckt_name;
            std::map<std::string, std::string> merged_params = sd->binding.default_params;
            for (const auto& [k, v] : comp.params) {
                if (!is_meta_or_bridge_key(k)) merged_params[k] = v;
            }
            for (const auto& [k, v] : merged_params) {
                sp << " " << k << "=" << v;
            }
            sp << "\n";
            continue;
        }

        // Custom / extended built-in ngspice_primitive / ngspice_model template emission.
        if (sd && !is_legacy_builtin_symbol(sd) && !sd->binding.card_template.empty()) {
            std::string eff_model = !comp.model_name.empty() ? comp.model_name : sd->binding.model_name;
            if (!sd->binding.inline_model.empty()) {
                std::map<std::string, std::string> overrides;
                const bool is_xspice_gate = sd->ref_prefix == "A" ||
                    sd->binding.inline_model.find(" d_") != std::string::npos;
                for (const auto& [k, v] : comp.params) {
                    const bool skip = is_xspice_gate
                        ? (to_lower(k) == "note" || to_lower(k) == "value")
                        : (is_meta_or_bridge_key(k) || to_lower(k) == "value");
                    if (!skip && !v.empty()) {
                        overrides[k] = v;
                    }
                }
                if (!overrides.empty() && !eff_model.empty()) {
                    const std::string inst_model = sanitize_id(eff_model + "_" + comp.id);
                    const std::string card = build_overridden_model_card(sd->binding.inline_model, inst_model, overrides);
                    eff_model = inst_model;
                    sp << expand_card_template(sd->binding.card_template, comp, sd, eff_model, emitted_pin_node) << "\n";
                    if (emitted_models.insert(card).second) sp << card << "\n";
                    continue;
                }
            }
            sp << expand_card_template(sd->binding.card_template, comp, sd, eff_model, emitted_pin_node) << "\n";
            continue;
        }

        // Standard SPICE primitive / built-in model.
        sp << comp.id;
        for (const auto& p : pins) {
            sp << " " << emitted_pin_node.at({comp.id, p.id});
        }
        if (!comp.model_name.empty()) sp << " " << comp.model_name;
        if (!comp.value.empty()) sp << " " << comp.value;
        sp << "\n";

        if (!comp.model_card.empty() && emitted_models.insert(comp.model_card).second) {
            sp << comp.model_card << "\n";
        } else if (comp.model_card.empty() && !comp.model_name.empty() &&
                   !has_explicit_model_directive(doc, comp.model_name)) {
            if (auto card = builtin_model_card(comp.model_name)) {
                if (emitted_models.insert(*card).second) {
                    sp << *card << "\n";
                }
            }
        }
    }

    // Single merged multi-block d_cosim instance (avoids ngspice-45.2 multi-d_cosim crash).
    if (out.uses_merged_verilog) {
        sp << "* Merged multi-block Verilator d_cosim wrapper\n";
        sp << "adigital_top";
        if (!out.digital_wrapper_in_nodes.empty()) {
            sp << " [";
            for (std::size_t i = 0; i < out.digital_wrapper_in_nodes.size(); ++i) {
                if (i) sp << " ";
                sp << out.digital_wrapper_in_nodes[i];
            }
            sp << "]";
        }
        if (!out.digital_wrapper_out_nodes.empty()) {
            sp << " [";
            for (std::size_t i = 0; i < out.digital_wrapper_out_nodes.size(); ++i) {
                if (i) sp << " ";
                sp << out.digital_wrapper_out_nodes[i];
            }
            sp << "]";
        }
        sp << " digital_top_mod\n";
        const std::string sim_path = opts.merged_verilog_dcosim_path.empty()
            ? "__VERILOG__"
            : opts.merged_verilog_dcosim_path;
        sp << ".model digital_top_mod d_cosim simulation=\"" << sim_path << "\"\n";
    }

    // Injected A2D / D2A bridges
    if (!out.bridges.empty()) {
        sp << "* Auto-injected A2D/D2A bridges\n";
    }
    for (const auto& br : out.bridges) {
        if (br.kind == InjectedBridge::Kind::A2D) {
            sp << br.instance_name << " [" << br.analog_net << "] [" << br.digital_net << "] "
               << br.model_name << "\n";
            sp << ".model " << br.model_name << " adc_bridge("
               << "in_low=" << format_spice_number(br.params.vil)
               << " in_high=" << format_spice_number(br.params.vih)
               << " rise_delay=" << format_spice_number(br.params.rise_delay)
               << " fall_delay=" << format_spice_number(br.params.fall_delay)
               << ")\n";
        } else {
            const std::string& target = br.internal_node.empty() ? br.analog_net : br.internal_node;
            sp << br.instance_name << " [" << br.digital_net << "] [" << target << "] "
               << br.model_name << "\n";
            sp << ".model " << br.model_name << " dac_bridge("
               << "out_low=" << format_spice_number(br.params.vol)
               << " out_high=" << format_spice_number(br.params.voh)
               << " t_rise=" << format_spice_number(br.params.t_rise)
               << " t_fall=" << format_spice_number(br.params.t_fall)
               << ")\n";
            if (!br.resistor_name.empty()) {
                sp << br.resistor_name << " " << br.internal_node << " " << br.analog_net
                   << " " << format_spice_number(br.params.r_out) << "\n";
            }
        }
    }

    // Analysis & raw directives
    for (const auto& d : doc.directives) {
        switch (d.type) {
            case SimulationDirective::Type::Tran: {
                double eff_tmax = d.tmax;
                if (clk_tmax > 0.0) {
                    eff_tmax = (eff_tmax > 0.0) ? std::min(eff_tmax, clk_tmax) : clk_tmax;
                }
                if (eff_tmax > 0.0) {
                    out.computed_tmax = (out.computed_tmax > 0.0)
                        ? std::min(out.computed_tmax, eff_tmax)
                        : eff_tmax;
                }
                sp << ".tran " << format_spice_number(d.tstep)
                   << " " << format_spice_number(d.tstop);
                if (eff_tmax > 0.0) {
                    sp << " " << format_spice_number(d.tstart)
                       << " " << format_spice_number(eff_tmax);
                } else if (d.tstart > 0.0) {
                    sp << " " << format_spice_number(d.tstart);
                }
                sp << "\n";
                break;
            }
            case SimulationDirective::Type::Ac:
                sp << ".ac " << d.sweep_type << " " << d.points
                   << " " << format_spice_number(d.fstart)
                   << " " << format_spice_number(d.fstop) << "\n";
                break;
            case SimulationDirective::Type::Dc:
                sp << ".dc " << d.dc_source
                   << " " << format_spice_number(d.dc_start)
                   << " " << format_spice_number(d.dc_stop)
                   << " " << format_spice_number(d.dc_step) << "\n";
                break;
            case SimulationDirective::Type::Op:
                sp << ".op\n";
                break;
            case SimulationDirective::Type::Raw:
                if (!d.raw_text.empty()) sp << d.raw_text << "\n";
                break;
            case SimulationDirective::Type::Var:
            case SimulationDirective::Type::Model:
                break;
        }
    }

    sp << ".end\n";
    out.spice_text = sp.str();
    out.ok = true;
    return out;
}

} // namespace mixsim::core

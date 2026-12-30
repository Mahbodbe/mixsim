#include "core/netlist/netlist_compiler.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <iomanip>
#include <locale>
#include <set>
#include <sstream>

namespace mixsim::core {

namespace {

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

std::string resolve_prefix(const Component& comp, const Symbol* sym) {
    if (sym && !sym->spice_prefix.empty()) return to_upper(sym->spice_prefix);
    const std::string sid = to_upper(comp.symbol_id);
    if (sid == "GND" || sid == "CLK" || sid == "VERILOG" || sid == "D_COSIM" || sid == "D_OSC") {
        return sid;
    }
    if (!comp.id.empty()) return std::string(1, static_cast<char>(std::toupper(static_cast<unsigned char>(comp.id[0]))));
    return sid;
}

bool is_ground_comp(const Component& comp, const Symbol* sym) {
    const std::string p = resolve_prefix(comp, sym);
    return p == "GND";
}

bool is_clock_comp(const Component& comp, const Symbol* sym) {
    const std::string p = resolve_prefix(comp, sym);
    return p == "CLK" || p == "D_OSC";
}

bool is_verilog_comp(const Component& comp, const Symbol* sym) {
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
    // PULSE(v1 v2 td tr tf pw per)
    if (tokens.size() < 7) return std::nullopt;
    auto per = parse_spice_number(tokens[6]);
    if (!per || *per <= 0.0) return std::nullopt;
    return 1.0 / *per;
}

double detect_max_digital_clock_hz(const SchematicDocument& doc) {
    double max_hz = doc.digital_clock_hz > 0.0 ? doc.digital_clock_hz : 0.0;
    for (const auto& comp : doc.components) {
        const Symbol* sym = doc.find_symbol(comp.symbol_id);
        if (is_clock_comp(comp, sym)) {
            std::string fstr;
            if (auto it = comp.params.find("freq"); it != comp.params.end()) fstr = it->second;
            else if (auto it2 = comp.params.find("freq_hz"); it2 != comp.params.end()) fstr = it2->second;
            else fstr = comp.value;
            if (auto f = parse_spice_number(fstr); f && *f > max_hz) {
                max_hz = *f;
            }
        }
        if (is_verilog_comp(comp, sym)) {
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

BridgeParams resolve_bridge_params(const BridgeParams& base, const Component* comp) {
    BridgeParams b = base;
    if (!comp) return b;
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
    return b;
}

bool validate_bridge_params(const BridgeParams& b,
                            const std::string& comp_id,
                            const std::string& pin_id,
                            const std::string& net_name,
                            std::vector<CompileDiagnostic>& diags) {
    bool ok = true;
    auto fail = [&](const std::string& msg) {
        ok = false;
        diags.push_back({DiagnosticSeverity::Error, DiagnosticCode::InvalidBridgeConfig,
                         msg, comp_id, pin_id, net_name});
    };
    if (!(b.vil < b.vih)) fail("Bridge requires VIL < VIH on net '" + net_name + "'");
    if (!(b.vol < b.voh)) fail("Bridge requires VOL < VOH on net '" + net_name + "'");
    if (b.t_rise < 0.0 || b.t_fall < 0.0) fail("Bridge rise/fall times must be >= 0 on net '" + net_name + "'");
    if (b.rise_delay < 0.0 || b.fall_delay < 0.0) fail("Bridge delays must be >= 0 on net '" + net_name + "'");
    if (b.r_out < 0.0) fail("Bridge r_out must be >= 0 on net '" + net_name + "'");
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

// Built-in standard SPICE .model cards used when a component references a common model
// without an explicit inline model_card or .model directive.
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

    // Strip common trailing unit words (e.g. "10MHz" -> 10e6, "10mHz" -> 10e-3, "1kOhm" -> 1e3, "3.3V" -> 3.3).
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

CompiledNetlist compile_netlist(const SchematicDocument& doc,
                                const CompileOptions& opts) {
    CompiledNetlist out;

    // 1. Connectivity extraction (Union-Find).
    ConnectivityResult conn = extract_connectivity(doc);
    out.nets = conn.nets;
    out.diagnostics = conn.diagnostics;

    // Map component id -> Component* for quick lookup.
    std::map<std::string, const Component*> comp_map;
    for (const auto& c : doc.components) {
        comp_map.emplace(c.id, &c);
    }

    // 2. Validation: NET-03 Missing Ground.
    if (!conn.has_ground && !opts.allow_missing_ground) {
        out.diagnostics.push_back({
            DiagnosticSeverity::Error,
            DiagnosticCode::MissingGround,
            "Circuit is missing a ground (GND / 0) reference",
            "", "", "0"
        });
    }

    // 2b. Validation: NET-01 Floating Pins.
    if (opts.strict_floating_pins) {
        for (const auto& net : conn.nets) {
            if (net.is_ground) continue;
            if (net.pins.size() == 1) {
                const auto& pref = net.pins.front();
                out.diagnostics.push_back({
                    DiagnosticSeverity::Error,
                    DiagnosticCode::FloatingPin,
                    "Floating pin '" + pref.pin_id + "' on component '" + pref.component_id +
                        "' (net '" + net.name + "' has only one connection)",
                    pref.component_id, pref.pin_id, net.name
                });
            }
        }
    }

    // 2c. Validation: NET-03 Short Circuits.
    //     - Voltage source shorted across identical net.
    //     - Parallel ideal voltage sources across the same net pair.
    //     - Multiple digital outputs driving the same net.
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
                        comp.id, pins[0].id, it0->second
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
                            comp.id, "", norm.first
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
                dig_outputs[1].component_id, dig_outputs[1].pin_id, net.name
            });
        }
    }

    // 2d. Validation: Semiconductor / switch primitives require a model name.
    for (const auto& comp : doc.components) {
        const Symbol* sym = doc.find_symbol(comp.symbol_id);
        const std::string prefix = resolve_prefix(comp, sym);
        if (requires_spice_model(prefix) && trim(comp.model_name).empty() && trim(comp.value).empty()) {
            out.diagnostics.push_back({
                DiagnosticSeverity::Error,
                DiagnosticCode::MissingModel,
                "Component '" + comp.id + "' (" + prefix + ") requires a SPICE model name (e.g. 1N4148, 2N2222, 2N7000, SW_IDEAL)",
                comp.id, "", ""
            });
        }
    }

    // 3. Smart Bridge Injection for mixed analog/digital nets.
    const BridgeParams base_bridge = opts.default_bridge.value_or(doc.default_bridge);
    // Maps {component_id, pin_id} -> resolved node name emitted in SPICE (digital side for bridged pins).
    std::map<std::pair<std::string, std::string>, std::string> emitted_pin_node;
    for (const auto& [k, net_name] : conn.pin_to_net) {
        emitted_pin_node.emplace(k, net_name);
    }

    std::size_t a2d_count = 0;
    std::size_t d2a_count = 0;

    for (const auto& net : conn.nets) {
        if (!(net.is_analog && net.is_digital)) continue;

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
            BridgeParams bp = resolve_bridge_params(base_bridge, comp);
            if (!validate_bridge_params(bp, driver.component_id, driver.pin_id, net.name, out.diagnostics)) {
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
            // Co-located digital inputs on the same driven net read the digital node directly.
            for (const auto& inp : dig_inputs) {
                emitted_pin_node[{inp.component_id, inp.pin_id}] = dig_net;
            }
            out.bridges.push_back(std::move(br));
        } else if (!dig_inputs.empty()) {
            // Group digital inputs that share identical bridge parameters into one adc_bridge.
            std::vector<std::pair<BridgeParams, std::vector<PinRef>>> groups;
            for (const auto& inp : dig_inputs) {
                const Component* comp = comp_map.count(inp.component_id) ? comp_map.at(inp.component_id) : nullptr;
                BridgeParams bp = resolve_bridge_params(base_bridge, comp);
                if (!validate_bridge_params(bp, inp.component_id, inp.pin_id, net.name, out.diagnostics)) {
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

    // 4. Automatic tmax calculation for .tran directives.
    out.max_digital_clock_hz = detect_max_digital_clock_hz(doc);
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
        if (is_ground_comp(comp, sym)) continue;
        const auto& pins = doc.effective_pins(comp);
        const std::string prefix = resolve_prefix(comp, sym);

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

        if (is_verilog_comp(comp, sym)) {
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

        // Standard SPICE primitive / subcircuit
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

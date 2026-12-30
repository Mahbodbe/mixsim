#include "core/model/schematic_document.hpp"
#include "core/netlist/netlist_compiler.hpp"
#include "sim/data_store/waveform_store.hpp"
#include "sim/ngspice_driver/ngspice_driver.hpp"
#include "sim/verilator_driver/verilator_driver.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <set>
#include <sstream>
#include <string>

namespace {

void print_usage(const char* argv0) {
    std::cerr << "Usage: " << argv0
              << " (--netlist <file.cir> | --schematic <file.json>) [--verilog <ctrl.v>] [--timing]"
              << " [--max-dt <sec>] [--clk-hz <hz>] [--work-dir <dir>]"
              << " [--preset <name>] [--no-fallback]"
              << " [--dump-netlist <out.cir>] [--compile-only] [--out <result.bin>]\n";
}

std::string to_lower_ascii(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

void emit_sim_error_diagnostics(const std::string& error_text,
                                const mixsim::core::SchematicDocument* doc,
                                const mixsim::core::CompiledNetlist* net) {
    if (!doc && !net) return;
    const auto targets = mixsim::sim::NgspiceDriver::extract_error_targets(error_text);
    std::set<std::pair<std::string, std::string>> emitted;
    for (const auto& tok : targets) {
        const std::string low = to_lower_ascii(tok);
        if (doc) {
            for (const auto& comp : doc->components) {
                if (to_lower_ascii(comp.id) == low ||
                    (!comp.model_name.empty() && to_lower_ascii(comp.model_name) == low)) {
                    if (emitted.insert({comp.id, ""}).second) {
                        std::cerr << "[ERROR] [SIM_ERROR] comp=" << comp.id
                                  << " msg=" << error_text << "\n";
                    }
                }
            }
        }
        if (net) {
            for (const auto& n : net->nets) {
                if (to_lower_ascii(n.name) != low) continue;
                for (const auto& p : n.pins) {
                    if (emitted.insert({p.component_id, n.name}).second) {
                        std::cerr << "[ERROR] [SIM_ERROR] comp=" << p.component_id
                                  << " net=" << n.name
                                  << " msg=" << error_text << "\n";
                    }
                }
            }
        }
    }
}

std::string read_text(const std::string& path) {
    std::ifstream in(path);
    if (!in) throw std::runtime_error("Cannot open file: " + path);
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

void write_text(const std::string& path, const std::string& text) {
    std::ofstream out(path, std::ios::binary);
    if (!out) throw std::runtime_error("Cannot write file: " + path);
    out << text;
}

const char* diag_severity_str(mixsim::core::DiagnosticSeverity s) {
    switch (s) {
        case mixsim::core::DiagnosticSeverity::Info: return "INFO";
        case mixsim::core::DiagnosticSeverity::Warning: return "WARN";
        case mixsim::core::DiagnosticSeverity::Error: return "ERROR";
    }
    return "ERROR";
}

const char* diag_code_str(mixsim::core::DiagnosticCode c) {
    switch (c) {
        case mixsim::core::DiagnosticCode::FloatingPin: return "FLOATING_PIN";
        case mixsim::core::DiagnosticCode::MissingGround: return "MISSING_GROUND";
        case mixsim::core::DiagnosticCode::ShortCircuit: return "SHORT_CIRCUIT";
        case mixsim::core::DiagnosticCode::DuplicateComponentId: return "DUPLICATE_COMPONENT_ID";
        case mixsim::core::DiagnosticCode::UnknownSymbol: return "UNKNOWN_SYMBOL";
        case mixsim::core::DiagnosticCode::InvalidDirective: return "INVALID_DIRECTIVE";
        case mixsim::core::DiagnosticCode::InvalidBridgeConfig: return "INVALID_BRIDGE_CONFIG";
        case mixsim::core::DiagnosticCode::MissingVerilogPath: return "MISSING_VERILOG_PATH";
        case mixsim::core::DiagnosticCode::MissingModel: return "MISSING_MODEL";
    }
    return "UNKNOWN";
}

} // namespace

int main(int argc, char** argv) {
    std::string netlist_path;
    std::string schematic_path;
    std::string verilog_path;
    std::string out_path;
    std::string dump_netlist_path;
    std::string work_dir;
    std::string preset_name;
    bool enable_timing = false;
    bool compile_only = false;
    bool no_fallback = false;
    double max_dt = 0.0;
    double clk_hz = 0.0;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto need_val = [&](const char* flag) -> std::string {
            if (i + 1 >= argc) throw std::runtime_error(std::string("Missing value for ") + flag);
            return argv[++i];
        };
        if (arg == "--netlist") netlist_path = need_val("--netlist");
        else if (arg == "--schematic") schematic_path = need_val("--schematic");
        else if (arg == "--verilog") verilog_path = need_val("--verilog");
        else if (arg == "--out") out_path = need_val("--out");
        else if (arg == "--dump-netlist") dump_netlist_path = need_val("--dump-netlist");
        else if (arg == "--work-dir") work_dir = need_val("--work-dir");
        else if (arg == "--preset") preset_name = need_val("--preset");
        else if (arg == "--no-fallback") no_fallback = true;
        else if (arg == "--timing") enable_timing = true;
        else if (arg == "--compile-only") compile_only = true;
        else if (arg == "--max-dt") max_dt = std::stod(need_val("--max-dt"));
        else if (arg == "--clk-hz") clk_hz = std::stod(need_val("--clk-hz"));
        else if (arg == "--help" || arg == "-h") {
            print_usage(argv[0]);
            return 0;
        } else {
            std::cerr << "Unknown argument: " << arg << "\n";
            print_usage(argv[0]);
            return 2;
        }
    }

    if (netlist_path.empty() == schematic_path.empty()) {
        std::cerr << "Specify exactly one of --netlist or --schematic.\n";
        print_usage(argv[0]);
        return 2;
    }

    try {
        const std::string input_path = !schematic_path.empty() ? schematic_path : netlist_path;
        const std::filesystem::path input_dir = std::filesystem::path(input_path).parent_path();
        const std::string effective_work_dir = work_dir.empty() ? input_dir.string() : work_dir;

        mixsim::sim::SimOptions opts;
        opts.max_timestep = max_dt;
        opts.digital_clock_hz = clk_hz;
        opts.working_dir = effective_work_dir;

        std::string netlist_text;
        mixsim::core::SchematicDocument loaded_doc;
        mixsim::core::CompiledNetlist compiled_net;
        bool have_schematic = false;

        if (!schematic_path.empty()) {
            loaded_doc = mixsim::core::SchematicDocument::from_json_string(read_text(schematic_path));
            auto& doc = loaded_doc;
            mixsim::core::CompileOptions copts;

            // Pre-compile any Verilog/d_cosim components referenced in the schematic.
            mixsim::sim::VerilatorDriver vdrv;
            for (const auto& comp : doc.components) {
                if (comp.verilog_path.empty()) continue;
                std::filesystem::path vp(comp.verilog_path);
                if (vp.is_relative() && !input_dir.empty()) vp = input_dir / vp;
                if (!std::filesystem::exists(vp)) {
                    std::cerr << "[ERROR] [MISSING_VERILOG_PATH] comp=" << comp.id
                              << " msg=Verilog file not found: " << vp.string() << "\n";
                    return 1;
                }
                mixsim::sim::VerilatorCompileOptions vopts;
                vopts.enable_timing = enable_timing;
                vopts.out_dir = (std::filesystem::path(effective_work_dir) / ("verilator_" + comp.id)).string();
                auto compiled = vdrv.compile(vp.string(), vopts);
                copts.compiled_verilog_paths[comp.id] = compiled.d_cosim_path;
                copts.compiled_verilog_paths[comp.verilog_path] = compiled.d_cosim_path;
                std::cout << "Compiled Verilog [" << comp.id << "]: " << compiled.module_name
                          << " -> " << compiled.library_path << "\n";
            }

            compiled_net = mixsim::core::compile_netlist(doc, copts);
            auto& net = compiled_net;
            have_schematic = true;
            for (const auto& d : net.diagnostics) {
                std::cerr << "[" << diag_severity_str(d.severity) << "] [" << diag_code_str(d.code) << "]";
                if (!d.component_id.empty()) std::cerr << " comp=" << d.component_id;
                if (!d.pin_id.empty()) std::cerr << " pin=" << d.pin_id;
                if (!d.net_name.empty()) std::cerr << " net=" << d.net_name;
                std::cerr << " msg=" << d.message << "\n";
            }
            if (!net.ok) {
                std::cerr << "Netlist compilation failed.\n";
                return 1;
            }
            netlist_text = net.spice_text;
            std::cout << "Compiled schematic: " << net.nets.size() << " nets, "
                      << net.bridges.size() << " bridges";
            if (net.computed_tmax > 0.0) std::cout << ", tmax=" << net.computed_tmax;
            std::cout << "\n";
            if (opts.max_timestep <= 0.0 && net.computed_tmax > 0.0) {
                opts.max_timestep = net.computed_tmax;
            }
        } else {
            netlist_text = read_text(netlist_path);
        }

        if (!verilog_path.empty()) {
            mixsim::sim::VerilatorDriver vdrv;
            mixsim::sim::VerilatorCompileOptions vopts;
            vopts.enable_timing = enable_timing;
            if (!work_dir.empty()) {
                vopts.out_dir = (std::filesystem::path(work_dir) / "verilator_build").string();
            }
            auto compiled = vdrv.compile(verilog_path, vopts);
            std::cout << "Compiled Verilog: " << compiled.module_name
                      << " (" << compiled.inputs.size() << " in, "
                      << compiled.outputs.size() << " out, "
                      << compiled.inouts.size() << " inout, "
                      << (compiled.has_timing ? "timing" : "no-timing") << ")\n"
                      << "  library: " << compiled.library_path << "\n";
            netlist_text = mixsim::sim::VerilatorDriver::bind_d_cosim_path(netlist_text, compiled);
        }

        if (!dump_netlist_path.empty()) {
            write_text(dump_netlist_path, netlist_text);
            std::cout << "Dumped netlist: " << dump_netlist_path << "\n";
        }
        if (compile_only) {
            return 0;
        }

        mixsim::sim::WaveformStore store;
        mixsim::sim::NgspiceDriver ndrv;
        ndrv.set_auto_converge(!no_fallback);
        if (!preset_name.empty()) ndrv.set_preset(preset_name);
        opts.on_log = [](const std::string& line) {
            if (line.rfind("[convergence]", 0) == 0) std::cout << line << "\n";
        };
        auto res = ndrv.run_netlist_text(netlist_text, store, opts);

        std::cout << "Simulation " << (res.ok ? "OK" : "FAILED")
                  << " | plot=" << (res.plot_name.empty() ? "-" : res.plot_name)
                  << " | preset=" << (ndrv.last_preset_used().empty() ? "-" : ndrv.last_preset_used())
                  << " | attempts=" << ndrv.convergence_attempts()
                  << " | analog_pts=" << res.analog_points
                  << " | traces=" << store.analog_traces().size()
                  << " | digital_tracks=" << store.digital_tracks().size()
                  << " | digital_events=" << res.digital_events
                  << " | elapsed=" << res.elapsed_seconds << "s\n";

        if (!res.ok) {
            if (have_schematic) {
                std::string combined = res.error_message;
                for (const auto& l : res.logs) combined += "\n" + l;
                emit_sim_error_diagnostics(combined, &loaded_doc, &compiled_net);
            }
            std::cerr << "Error: " << res.error_message << "\n";
            return res.exit_code != 0 ? res.exit_code : 1;
        }

        if (!out_path.empty()) {
            store.save_binary(out_path);
            std::cout << "Saved waveform store: " << out_path << "\n";
        }
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "Fatal: " << ex.what() << "\n";
        return 1;
    }
}

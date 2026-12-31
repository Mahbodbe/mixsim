#include "sim/ngspice_driver/ngspice_driver.hpp"

#include "sim/data_store/waveform_store.hpp"

#include <ngspice/sharedspice.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <regex>
#include <sstream>
#include <thread>

#ifdef _WIN32
#include <stdlib.h>
#endif

namespace mixsim::sim {

namespace {

// ngspice allows only one active callback context per shared library instance.
std::mutex g_ngspice_global_mutex;

void ensure_spinit_env() {
#ifdef MIXSIM_NGSPICE_SCRIPTS_DIR
    const char* existing = std::getenv("SPICE_SCRIPTS");
    if (!existing || !*existing) {
        if (std::filesystem::exists(MIXSIM_NGSPICE_SCRIPTS_DIR)) {
#ifdef _WIN32
            _putenv_s("SPICE_SCRIPTS", MIXSIM_NGSPICE_SCRIPTS_DIR);
#else
            setenv("SPICE_SCRIPTS", MIXSIM_NGSPICE_SCRIPTS_DIR, 0);
#endif
        }
    }
#endif
}

std::string strip_prefix(const std::string& line) {
    if (line.rfind("stdout ", 0) == 0) return line.substr(7);
    if (line.rfind("stderr ", 0) == 0) return line.substr(7);
    return line;
}

std::string to_lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

bool is_error_line(const std::string& lower) {
    return lower.find("error on line") != std::string::npos ||
           lower.find("unable to find definition of model") != std::string::npos ||
           lower.find("unknown model") != std::string::npos ||
           lower.find("too few parameters") != std::string::npos ||
           lower.find("timestep too small") != std::string::npos ||
           lower.find("fatal error") != std::string::npos ||
           lower.find("no such device") != std::string::npos ||
           lower.find("cannot find") != std::string::npos ||
           lower.find("simulation aborted") != std::string::npos ||
           lower.find("error:") != std::string::npos ||
           lower.find("doanalyses:") != std::string::npos ||
           lower.find("run simulation(s) aborted") != std::string::npos;
}

double parse_percent(const std::string& s) {
    auto pos = s.find('%');
    if (pos == std::string::npos) return -1.0;
    auto start = pos;
    while (start > 0 && (std::isdigit(static_cast<unsigned char>(s[start - 1])) ||
                         s[start - 1] == '.')) {
        --start;
    }
    if (start == pos) return -1.0;
    try {
        return std::stod(s.substr(start, pos - start));
    } catch (...) {
        return -1.0;
    }
}

std::vector<std::string> split_lines(const std::string& text) {
    std::vector<std::string> lines;
    std::istringstream iss(text);
    std::string line;
    while (std::getline(iss, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        lines.push_back(std::move(line));
    }
    return lines;
}

bool has_end_card(const std::vector<std::string>& lines) {
    for (auto it = lines.rbegin(); it != lines.rend(); ++it) {
        auto first = it->find_first_not_of(" \t");
        if (first == std::string::npos) continue;
        std::string trimmed = to_lower(it->substr(first));
        if (trimmed == ".end" || trimmed.rfind(".end ", 0) == 0 || trimmed.rfind(".end\t", 0) == 0) {
            return true;
        }
        return false;
    }
    return false;
}

bool has_control_block(const std::vector<std::string>& lines) {
    for (const auto& l : lines) {
        auto first = l.find_first_not_of(" \t");
        if (first == std::string::npos) continue;
        if (to_lower(l.substr(first)).rfind(".control", 0) == 0) return true;
    }
    return false;
}

double parse_spice_value(const std::string& tok) {
    std::string s = to_lower(tok);
    std::size_t idx = 0;
    double val = std::stod(s, &idx);
    std::string suf = s.substr(idx);
    if (suf.rfind("meg", 0) == 0) return val * 1e6;
    if (suf.rfind("f", 0) == 0) return val * 1e-15;
    if (suf.rfind("p", 0) == 0) return val * 1e-12;
    if (suf.rfind("n", 0) == 0) return val * 1e-9;
    if (suf.rfind("u", 0) == 0) return val * 1e-6;
    if (suf.rfind("m", 0) == 0) return val * 1e-3;
    if (suf.rfind("k", 0) == 0) return val * 1e3;
    if (suf.rfind("g", 0) == 0) return val * 1e9;
    if (suf.rfind("t", 0) == 0) return val * 1e12;
    return val;
}

// Clamp the .tran tmax parameter to max_dt so ngspice respects the digital clock ceiling
// without tripping ngspice-45.2's GetSyncData breakpoint bug at t == tstop.
void apply_tmax_to_tran(std::vector<std::string>& lines, double max_dt) {
    if (max_dt <= 0.0) return;
    for (auto& line : lines) {
        auto first = line.find_first_not_of(" \t");
        if (first == std::string::npos) continue;
        std::istringstream iss(line.substr(first));
        std::vector<std::string> tok;
        std::string t;
        while (iss >> t) tok.push_back(t);
        if (tok.size() < 3) continue;
        if (to_lower(tok[0]) != ".tran") continue;
        // .tran tstep tstop [tstart [tmax]] [uic]
        bool has_uic = to_lower(tok.back()) == "uic";
        std::size_t n_num = tok.size() - 1 - (has_uic ? 1 : 0);
        if (n_num < 2) continue;
        std::ostringstream out;
        out << tok[0] << " " << tok[1] << " " << tok[2];
        if (n_num == 2) {
            out << " 0 " << max_dt;
        } else if (n_num == 3) {
            out << " " << tok[3] << " " << max_dt;
        } else {
            double cur = max_dt;
            try { cur = parse_spice_value(tok[4]); } catch (...) {}
            out << " " << tok[3] << " " << std::min(cur, max_dt);
            for (std::size_t k = 5; k < 1 + n_num; ++k) out << " " << tok[k];
        }
        if (has_uic) out << " uic";
        line = out.str();
    }
}

} // namespace

NgspiceDriver::NgspiceDriver() = default;
NgspiceDriver::~NgspiceDriver() = default;

double NgspiceDriver::effective_tmax(double requested_tmax, double digital_clk_hz) noexcept {
    if (digital_clk_hz <= 0.0) return requested_tmax;
    const double clk_limit = 1.0 / (digital_clk_hz * 10.0);
    return (requested_tmax > 0.0) ? std::min(requested_tmax, clk_limit) : clk_limit;
}

const std::vector<ConvergencePreset>& NgspiceDriver::default_convergence_presets() {
    static const std::vector<ConvergencePreset> kPresets = {
        {"default", "", "Exact netlist settings"},
        {"gear", ".options method=gear maxord=2", "Gear(2) integration for stiff switching"},
        {"gear-reltol", ".options method=gear maxord=2 reltol=1e-3 trtol=7 itl4=40",
         "Gear(2) with relaxed reltol=1e-3 and trtol=7"},
        {"gmin-step",
         ".options method=gear maxord=2 reltol=1e-3 trtol=7 itl1=300 itl4=100 gmin=1e-10 gminsteps=20 srcsteps=20 rshunt=1e12",
         "Gmin/source stepping with rshunt=1e12"},
        {"gear-relaxed",
         ".options method=gear maxord=2 reltol=3e-3 abstol=1e-10 vntol=1e-4 trtol=7 itl1=500 itl4=100 gmin=1e-9 gminsteps=30 srcsteps=30 rshunt=1e9",
         "Last-resort relaxed tolerances with rshunt=1e9"},
    };
    return kPresets;
}

bool NgspiceDriver::is_convergence_error(const std::string& text) {
    const std::string lower = to_lower(text);
    if (lower.find("unable to find definition of model") != std::string::npos ||
        lower.find("unknown model") != std::string::npos ||
        lower.find("no such device") != std::string::npos ||
        lower.find("d_cosim") != std::string::npos) {
        return false;
    }
    return lower.find("timestep too small") != std::string::npos ||
           lower.find("no convergence") != std::string::npos ||
           lower.find("convergence fail") != std::string::npos ||
           lower.find("gmin stepping failed") != std::string::npos ||
           lower.find("source stepping failed") != std::string::npos ||
           lower.find("singular matrix") != std::string::npos ||
           lower.find("internal timestep") != std::string::npos;
}

std::string NgspiceDriver::inject_options_card(const std::string& netlist,
                                               const std::string& options_line) {
    if (options_line.empty()) return netlist;
    auto lines = split_lines(netlist);
    std::size_t insert_at = lines.size();
    for (std::size_t i = lines.size(); i > 0; --i) {
        auto first = lines[i - 1].find_first_not_of(" \t");
        if (first == std::string::npos) continue;
        std::string trimmed = to_lower(lines[i - 1].substr(first));
        if (trimmed == ".end" || trimmed.rfind(".end ", 0) == 0 || trimmed.rfind(".end\t", 0) == 0) {
            insert_at = i - 1;
        }
        break;
    }
    lines.insert(lines.begin() + static_cast<std::ptrdiff_t>(insert_at), options_line);
    std::ostringstream out;
    for (std::size_t i = 0; i < lines.size(); ++i) {
        out << lines[i];
        if (i + 1 < lines.size() || (!netlist.empty() && netlist.back() == '\n')) out << "\n";
    }
    return out.str();
}

std::vector<std::string> NgspiceDriver::extract_error_targets(const std::string& raw_log) {
    static const std::regex kPatterns[] = {
        std::regex(R"(trouble\s+with\s+(?:node\s+)?\"?([A-Za-z0-9_.\[\]-]+)\"?)", std::regex::icase),
        std::regex(R"(check\s+node\s+\"?([A-Za-z0-9_.\[\]]+)\"?)", std::regex::icase),
        std::regex(R"(error\s+on\s+line\s+\d+\s*:\s*([A-Za-z][A-Za-z0-9_]*))", std::regex::icase),
        std::regex(R"(unable\s+to\s+find\s+definition\s+of\s+model\s+\"?([A-Za-z0-9_]+)\"?)", std::regex::icase),
        std::regex(R"(node\s+\"?([A-Za-z0-9_.\[\]]+)\"?\s+(?:is\s+)?(?:floating|singular|unconnected))", std::regex::icase),
    };
    std::vector<std::string> targets;
    auto push_unique = [&](std::string tok) {
        constexpr std::string_view kInstSuffix = "-instance";
        if (tok.size() > kInstSuffix.size() &&
            to_lower(tok.substr(tok.size() - kInstSuffix.size())) == kInstSuffix) {
            tok.resize(tok.size() - kInstSuffix.size());
        }
        if (tok.empty() || tok == "0" || to_lower(tok) == "gnd") return;
        const std::string low = to_lower(tok);
        for (const auto& existing : targets) {
            if (to_lower(existing) == low) return;
        }
        targets.push_back(std::move(tok));
    };
    for (const auto& pat : kPatterns) {
        for (std::sregex_iterator it(raw_log.begin(), raw_log.end(), pat), end; it != end; ++it) {
            if (it->size() >= 2) push_unique((*it)[1].str());
        }
    }
    return targets;
}

std::string NgspiceDriver::translate_error(const std::string& raw_log) {
    const std::string lower = to_lower(raw_log);
    if (lower.find("timestep too small") != std::string::npos) {
        return raw_log + " [hint: try method=gear, relax reltol=1e-3, or add small series/snubber resistance]";
    }
    if (lower.find("singular matrix") != std::string::npos) {
        return raw_log + " [hint: check for floating nodes, missing GND (node 0), or shorted voltage sources]";
    }
    if (lower.find("no convergence") != std::string::npos ||
        lower.find("gmin stepping failed") != std::string::npos ||
        lower.find("source stepping failed") != std::string::npos) {
        return raw_log + " [hint: try gmin-step preset, add rshunt=1e12, or check initial conditions (uic)]";
    }
    if (lower.find("unable to find definition of model") != std::string::npos ||
        lower.find("unknown model") != std::string::npos) {
        return raw_log + " [hint: verify the component's .model card is defined and matches model name]";
    }
    if (lower.find("error on line") != std::string::npos ||
        lower.find("circuit not parsed") != std::string::npos ||
        lower.find("too few parameters") != std::string::npos) {
        return raw_log + " [hint: check component values and model names (e.g. diodes/transistors require a Model name like 1N4148)]";
    }
    if (lower.find("d_cosim") != std::string::npos && lower.find("not found") != std::string::npos) {
        return raw_log + " [hint: ensure XSPICE digital.cm is loaded via SPICE_SCRIPTS/spinit]";
    }
    return raw_log;
}

bool NgspiceDriver::ensure_initialized() {
    ensure_spinit_env();
    int rc = ngSpice_Init(
        &NgspiceDriver::cb_send_char,
        &NgspiceDriver::cb_send_stat,
        &NgspiceDriver::cb_controlled_exit,
        reinterpret_cast<SendData*>(&NgspiceDriver::cb_send_data),
        reinterpret_cast<SendInitData*>(&NgspiceDriver::cb_send_init_data),
        &NgspiceDriver::cb_bg_running,
        this);
    if (rc != 0) return false;

#ifdef XSPICE
    ngSpice_Init_Evt(
        &NgspiceDriver::cb_send_evt_data,
        &NgspiceDriver::cb_send_init_evt_data,
        this);
#endif
    ngSpice_Command(const_cast<char*>("set noaskquit"));
    ngSpice_Command(const_cast<char*>("set nomoremode"));
    initialized_ = true;
    return true;
}

void NgspiceDriver::reset_state_for_run(WaveformStore& store, const SimOptions& opts) {
    store.clear();
    active_store_ = &store;
    active_opts_ = &opts;
    effective_max_dt_ = effective_tmax(opts.max_timestep, opts.digital_clock_hz);
    analog_map_.clear();
    digital_map_.clear();
    logs_.clear();
    fatal_error_.clear();
    exit_requested_.store(false);
    exit_status_ = 0;
}

SimResult NgspiceDriver::finish_run(int rc, double elapsed_s) {
    SimResult res;
    res.elapsed_seconds = elapsed_s;
    res.exit_code = exit_requested_.load() ? exit_status_ : rc;
    res.logs = logs_;
    if (active_store_) {
        res.plot_name = active_store_->plot_name();
        res.analog_points = active_store_->analog_point_count();
        res.digital_events = active_store_->digital_event_count();
    }
    const bool failed = (rc != 0) || (exit_requested_.load() && exit_status_ != 0) || !fatal_error_.empty();
    res.ok = !failed;
    if (failed) {
        if (!fatal_error_.empty()) {
            res.error_message = translate_error(fatal_error_);
        } else {
            res.error_message = "ngspice failed with exit code " + std::to_string(res.exit_code);
        }
    }
    active_store_ = nullptr;
    active_opts_ = nullptr;
    return res;
}

int NgspiceDriver::command(const std::string& cmd) {
    std::lock_guard<std::mutex> global_lock(g_ngspice_global_mutex);
    std::lock_guard<std::mutex> lock(mutex_);
    if (!initialized_ && !ensure_initialized()) return -1;
    std::string mutable_cmd = cmd;
    return ngSpice_Command(mutable_cmd.data());
}

SimResult NgspiceDriver::run_single_attempt(const std::string& netlist,
                                             WaveformStore& store,
                                             const SimOptions& opts) {
    auto t0 = std::chrono::steady_clock::now();
    if (!ensure_initialized()) {
        SimResult res;
        res.ok = false;
        res.exit_code = -1;
        res.error_message = "ngSpice_Init failed.";
        return res;
    }

    // Clear previous circuit & plots between runs in the same process.
    ngSpice_Command(const_cast<char*>("remcirc"));
    ngSpice_Command(const_cast<char*>("destroy all"));

    reset_state_for_run(store, opts);
    ngSpice_Init_Sync(nullptr, nullptr, nullptr, nullptr, this);

#ifdef XSPICE
    if (!opts.working_dir.empty()) {
        ngCM_Input_Path(opts.working_dir.c_str());
    }
#endif

    auto lines = split_lines(netlist);
    if (lines.empty()) {
        return finish_run(-1, 0.0);
    }
    apply_tmax_to_tran(lines, effective_max_dt_);
    if (!has_end_card(lines)) {
        lines.push_back(".end");
    }

    const bool auto_control = has_control_block(lines);
    std::vector<char*> c_lines;
    c_lines.reserve(lines.size() + 1);
    for (auto& l : lines) c_lines.push_back(l.data());
    c_lines.push_back(nullptr);

    int rc = ngSpice_Circ(c_lines.data());
    if (rc == 0 && !auto_control && !exit_requested_.load()) {
        const bool use_watchdog = (opts.timeout_seconds > 0.0 && std::isfinite(opts.timeout_seconds)) ||
                                  (opts.cancel_flag != nullptr);
        if (!use_watchdog) {
            rc = ngSpice_Command(const_cast<char*>("run"));
        } else if (opts.cancel_flag && opts.cancel_flag->load()) {
            fatal_error_ = "Simulation cancelled.";
            rc = -1;
        } else {
            // In libngspice, cb_bg_running(bool) is historically inverted:
            // false = thread started/running, true = thread finished/stopped.
            bg_done_.store(false);
            bg_running_.store(false);
            rc = ngSpice_Command(const_cast<char*>("bg_run"));
            if (rc == 0) {
                const auto start = std::chrono::steady_clock::now();
                const auto deadline = (opts.timeout_seconds > 0.0 && std::isfinite(opts.timeout_seconds))
                    ? start + std::chrono::duration<double>(opts.timeout_seconds)
                    : std::chrono::steady_clock::time_point::max();
                bool halted = false;
                while (!bg_done_.load()) {
                    if (opts.cancel_flag && opts.cancel_flag->load()) {
                        ngSpice_Command(const_cast<char*>("bg_halt"));
                        fatal_error_ = "Simulation cancelled.";
                        rc = -1;
                        halted = true;
                        break;
                    }
                    if (std::chrono::steady_clock::now() >= deadline) {
                        ngSpice_Command(const_cast<char*>("bg_halt"));
                        fatal_error_ = "Simulation timed out after " +
                                       std::to_string(opts.timeout_seconds) + "s.";
                        rc = -1;
                        halted = true;
                        break;
                    }
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
                }
                if (halted) {
                    const auto settle_deadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
                    while (!bg_done_.load() && std::chrono::steady_clock::now() < settle_deadline) {
                        std::this_thread::sleep_for(std::chrono::milliseconds(1));
                    }
                }
            } else {
                bg_done_.store(true);
            }
        }
    }

    // ngspice-45.2 emits an extra leading DC operating point with v-sweep/i-sweep = 0.0
    // before the actual sweep start value. Drop it when it breaks sweep monotonicity.
    if (rc == 0 && active_store_) {
        if (const auto* s = active_store_->scale_trace();
            s && (s->name == "v-sweep" || s->name == "i-sweep") && s->size() >= 3 && s->real[0] == 0.0) {
            const bool asc_broken = (s->real[1] < s->real[2]) && (s->real[0] > s->real[1]);
            const bool desc_broken = (s->real[1] > s->real[2]) && (s->real[0] < s->real[1]);
            if (asc_broken || desc_broken) {
                active_store_->drop_first_analog_sample();
            }
        }
    }

#ifdef XSPICE
    // libngspice may skip SendInitEvtData on subsequent runs in the same process
    // after remcirc/destroy all; fall back to ngSpice_AllEvtNodes/ngGet_Evt_NodeInfo.
    // On pure-analog circuits ngSpice_AllEvtNodes logs "Error: no event nodes found."
    // which is non-fatal, so preserve fatal_error_ across the probe.
    if (rc == 0 && opts.capture_events && store.digital_tracks().empty()) {
        const std::string prev_error = fatal_error_;
        if (char** nodes = ngSpice_AllEvtNodes()) {
            for (int i = 0; nodes[i]; ++i) {
                std::string name = to_lower(nodes[i]);
                pevt_shared_data evt = ngGet_Evt_NodeInfo(nodes[i]);
                if (!evt || !evt->evt_dect || evt->num_steps <= 0) continue;
                auto& track = store.ensure_digital(name);
                for (int s = 0; s < evt->num_steps; ++s) {
                    if (!evt->evt_dect[s] || !evt->evt_dect[s]->node_value) continue;
                    track.append(evt->evt_dect[s]->step,
                                 WaveformStore::parse_xspice_state(evt->evt_dect[s]->node_value));
                }
            }
        }
        fatal_error_ = prev_error;
    }
#endif

    double elapsed = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    return finish_run(rc, elapsed);
}

SimResult NgspiceDriver::run_netlist_text(const std::string& netlist,
                                          WaveformStore& store,
                                          const SimOptions& opts) {
    std::lock_guard<std::mutex> global_lock(g_ngspice_global_mutex);
    std::lock_guard<std::mutex> lock(mutex_);

    const auto& presets = default_convergence_presets();
    std::vector<ConvergencePreset> plan;
    if (!forced_preset_.empty()) {
        bool found = false;
        for (const auto& p : presets) {
            if (to_lower(p.name) == to_lower(forced_preset_)) {
                plan.push_back(p);
                found = true;
                break;
            }
        }
        if (!found) {
            SimResult res;
            res.ok = false;
            res.exit_code = -1;
            res.error_message = "Unknown convergence preset: " + forced_preset_;
            return res;
        }
    } else if (auto_converge_) {
        plan = presets;
    } else {
        plan.push_back(presets.front());
    }

    convergence_attempts_ = 0;
    last_preset_used_.clear();
    double total_elapsed = 0.0;
    std::vector<std::string> history_logs;
    SimResult res;

    for (std::size_t i = 0; i < plan.size(); ++i) {
        const auto& preset = plan[i];
        ++convergence_attempts_;
        last_preset_used_ = preset.name;
        if (i > 0) {
            const std::string msg = "[convergence] Retrying with preset '" + preset.name +
                                    "' (" + preset.description + ")";
            history_logs.push_back(msg);
            if (opts.on_log) opts.on_log(msg);
        }

        const std::string attempt_netlist = inject_options_card(netlist, preset.options_line);
        res = run_single_attempt(attempt_netlist, store, opts);
        total_elapsed += res.elapsed_seconds;

        if (res.ok) {
            if (!history_logs.empty()) {
                history_logs.insert(history_logs.end(), res.logs.begin(), res.logs.end());
                res.logs = std::move(history_logs);
            }
            res.elapsed_seconds = total_elapsed;
            return res;
        }

        std::string combined = res.error_message;
        for (const auto& line : res.logs) {
            combined += '\n';
            combined += line;
        }
        if (i + 1 < plan.size() && is_convergence_error(combined)) {
            history_logs.push_back("[convergence] Preset '" + preset.name + "' failed: " + res.error_message);
            continue;
        }
        break;
    }

    if (!history_logs.empty()) {
        history_logs.insert(history_logs.end(), res.logs.begin(), res.logs.end());
        res.logs = std::move(history_logs);
    }
    res.elapsed_seconds = total_elapsed;
    return res;
}

SimResult NgspiceDriver::run_netlist_file(const std::string& path,
                                          WaveformStore& store,
                                          const SimOptions& opts) {
    std::ifstream in(path);
    if (!in) {
        SimResult res;
        res.ok = false;
        res.exit_code = -1;
        res.error_message = "Cannot open netlist file: " + path;
        return res;
    }
    std::ostringstream ss;
    ss << in.rdbuf();

    SimOptions effective_opts = opts;
    if (effective_opts.working_dir.empty()) {
        auto parent = std::filesystem::path(path).parent_path();
        if (!parent.empty()) effective_opts.working_dir = parent.string();
    }
    return run_netlist_text(ss.str(), store, effective_opts);
}

int NgspiceDriver::cb_send_char(char* msg, int /*ident*/, void* user) {
    if (!user || !msg) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    std::string line = strip_prefix(msg);
    self->logs_.push_back(line);
    const std::string lower = to_lower(line);
    if (self->fatal_error_.empty() && is_error_line(lower)) {
        self->fatal_error_ = line;
    }
    if (self->active_opts_ && self->active_opts_->on_log) {
        self->active_opts_->on_log(line);
    }
    return 0;
}

int NgspiceDriver::cb_send_stat(char* msg, int /*ident*/, void* user) {
    if (!user || !msg) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    if (self->active_opts_ && self->active_opts_->on_status) {
        std::string s = msg;
        self->active_opts_->on_status(s, parse_percent(s));
    }
    return 0;
}

int NgspiceDriver::cb_controlled_exit(int status, bool /*immediate*/, bool exit_upon_quit,
                                      int /*ident*/, void* user) {
    if (!user) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    self->exit_requested_.store(true);
    self->exit_status_ = exit_upon_quit ? 0 : (status != 0 ? status : -1);
    if (!exit_upon_quit && self->fatal_error_.empty()) {
        self->fatal_error_ = "ngspice requested controlled exit with status " + std::to_string(status);
    }
    return 0;
}

int NgspiceDriver::cb_send_init_data(void* info_ptr, int /*ident*/, void* user) {
    if (!user || !info_ptr) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    if (!self->active_store_) return 0;

    auto* info = static_cast<pvecinfoall>(info_ptr);
    std::string plot = info->type ? info->type : "";
    self->active_store_->set_plot_name(plot);

    // Build vec index mapping against WaveformStore.
    self->analog_map_.assign(static_cast<std::size_t>(info->veccount), static_cast<std::size_t>(-1));
    for (int i = 0; i < info->veccount; ++i) {
        pvecinfo v = info->vecs[i];
        if (!v || !v->vecname) continue;
        std::string name = to_lower(v->vecname);
        const bool is_scale = (name == "time" || name == "frequency" ||
                               name == "v-sweep" || name == "i-sweep");
        const bool is_complex = !v->is_real;
        self->active_store_->ensure_analog(name, is_scale, is_complex);
        // Look up its index.
        const auto& traces = self->active_store_->analog_traces();
        for (std::size_t k = 0; k < traces.size(); ++k) {
            if (traces[k].name == name) {
                self->analog_map_[static_cast<std::size_t>(i)] = k;
                break;
            }
        }
    }
    return 0;
}

int NgspiceDriver::cb_send_data(void* vecs_ptr, int num, int /*ident*/, void* user) {
    if (!user || !vecs_ptr) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    if (!self->active_store_) return 0;

    auto* data = static_cast<pvecvaluesall>(vecs_ptr);
    const int count = std::min(num, data->veccount);
    for (int i = 0; i < count; ++i) {
        pvecvalues v = data->vecsa[i];
        if (!v || static_cast<std::size_t>(i) >= self->analog_map_.size()) continue;
        const std::size_t trace_idx = self->analog_map_[static_cast<std::size_t>(i)];
        if (trace_idx == static_cast<std::size_t>(-1)) continue;
        if (v->is_complex) {
            self->active_store_->promote_analog_to_complex(trace_idx);
            self->active_store_->add_analog_sample(trace_idx, v->creal, v->cimag);
        } else {
            self->active_store_->add_analog_sample(trace_idx, v->creal, 0.0);
        }
    }
    return 0;
}

int NgspiceDriver::cb_bg_running(bool not_running, int /*ident*/, void* user) {
    if (!user) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    self->bg_running_.store(!not_running);
    if (not_running) self->bg_done_.store(true);
    return 0;
}

int NgspiceDriver::cb_send_init_evt_data(int node_idx, int max_nodes, char* name,
                                         char* udn_name, int /*ident*/, void* user) {
    if (!user || !name) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    if (!self->active_store_ || !self->active_opts_ || !self->active_opts_->capture_events) return 0;

    if (max_nodes > 0 && static_cast<std::size_t>(max_nodes) > self->digital_map_.size()) {
        self->digital_map_.resize(static_cast<std::size_t>(max_nodes), static_cast<std::size_t>(-1));
    }
    if (node_idx < 0 || static_cast<std::size_t>(node_idx) >= self->digital_map_.size()) {
        self->digital_map_.resize(static_cast<std::size_t>(node_idx) + 1, static_cast<std::size_t>(-1));
    }

    // Track XSPICE digital event nodes (ngspice reports udn_name as "d" or "digital").
    std::string udn = udn_name ? to_lower(udn_name) : "digital";
    if (udn != "d" && udn.find("digital") == std::string::npos) return 0;

    std::string dname = to_lower(name);
    self->active_store_->ensure_digital(dname);
    const auto& tracks = self->active_store_->digital_tracks();
    for (std::size_t k = 0; k < tracks.size(); ++k) {
        if (tracks[k].name == dname) {
            self->digital_map_[static_cast<std::size_t>(node_idx)] = k;
            break;
        }
    }
    return 0;
}

int NgspiceDriver::cb_send_evt_data(int node_idx, double step, double /*dvalue*/, char* svalue,
                                    void* /*pvalue*/, int /*plen*/, int /*mode*/,
                                    int /*ident*/, void* user) {
    if (!user || !svalue) return 0;
    auto* self = static_cast<NgspiceDriver*>(user);
    if (!self->active_store_ || !self->active_opts_ || !self->active_opts_->capture_events) return 0;
    if (node_idx < 0 || static_cast<std::size_t>(node_idx) >= self->digital_map_.size()) return 0;

    const std::size_t track_idx = self->digital_map_[static_cast<std::size_t>(node_idx)];
    if (track_idx == static_cast<std::size_t>(-1)) return 0;

    self->active_store_->add_digital_event(track_idx, step, WaveformStore::parse_xspice_state(svalue));
    return 0;
}

} // namespace mixsim::sim

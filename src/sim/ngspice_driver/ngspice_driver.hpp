#pragma once

#include "sim/engine_interface.hpp"

#include <atomic>
#include <mutex>
#include <string>
#include <vector>

namespace mixsim::sim {

struct ConvergencePreset {
    std::string name;
    std::string options_line; // e.g. ".options method=gear maxord=2" (empty = default)
    std::string description;
};

class NgspiceDriver final : public IAnalogEngine {
public:
    NgspiceDriver();
    ~NgspiceDriver() override;

    NgspiceDriver(const NgspiceDriver&) = delete;
    NgspiceDriver& operator=(const NgspiceDriver&) = delete;

    SimResult run_netlist_text(const std::string& netlist,
                               WaveformStore& store,
                               const SimOptions& opts = {}) override;

    SimResult run_netlist_file(const std::string& path,
                               WaveformStore& store,
                               const SimOptions& opts = {}) override;

    // Issue a raw ngspice command (e.g. for interactive/diagnostic use).
    int command(const std::string& cmd);

    // Phase 5.1: Convergence fallback controls.
    void set_auto_converge(bool enable) noexcept { auto_converge_ = enable; }
    [[nodiscard]] bool auto_converge() const noexcept { return auto_converge_; }
    void set_preset(std::string preset_name) { forced_preset_ = std::move(preset_name); }
    [[nodiscard]] const std::string& last_preset_used() const noexcept { return last_preset_used_; }
    [[nodiscard]] int convergence_attempts() const noexcept { return convergence_attempts_; }

    // Ordered convergence fallback presets (default first, progressively relaxed).
    static const std::vector<ConvergencePreset>& default_convergence_presets();
    static bool is_convergence_error(const std::string& text);
    static std::string inject_options_card(const std::string& netlist, const std::string& options_line);
    // Extract likely offending node/element names from ngspice error logs.
    static std::vector<std::string> extract_error_targets(const std::string& raw_log);

    // Ensure tmax <= Tclk / 10 when digital_clk_hz > 0.
    static double effective_tmax(double requested_tmax, double digital_clk_hz) noexcept;

    // Friendly hint for common ngspice convergence/syntax errors.
    static std::string translate_error(const std::string& raw_log);

private:
    SimResult run_single_attempt(const std::string& netlist,
                                 WaveformStore& store,
                                 const SimOptions& opts);
    bool ensure_initialized();
    void reset_state_for_run(WaveformStore& store, const SimOptions& opts);
    SimResult finish_run(int rc, double elapsed_s);

    // libngspice C callback trampolines
    static int cb_send_char(char* msg, int ident, void* user);
    static int cb_send_stat(char* msg, int ident, void* user);
    static int cb_controlled_exit(int status, bool immediate, bool exit_upon_quit, int ident, void* user);
    static int cb_send_data(void* vecs, int num, int ident, void* user);
    static int cb_send_init_data(void* info, int ident, void* user);
    static int cb_bg_running(bool running, int ident, void* user);
    static int cb_send_evt_data(int node_idx, double step, double dvalue, char* svalue,
                                void* pvalue, int plen, int mode, int ident, void* user);
    static int cb_send_init_evt_data(int node_idx, int max_nodes, char* name, char* udn_name,
                                     int ident, void* user);
    static int cb_get_sync_data(double actualtime, double* delta, double olddelta,
                                int redostep, int ident, int location, void* user);

    std::mutex mutex_;
    bool initialized_ = false;
    bool auto_converge_ = true;
    std::string forced_preset_;
    std::string last_preset_used_;
    int convergence_attempts_ = 0;
    std::atomic<bool> bg_running_{false};
    std::atomic<bool> exit_requested_{false};
    int exit_status_ = 0;

    WaveformStore* active_store_ = nullptr;
    const SimOptions* active_opts_ = nullptr;
    double effective_max_dt_ = 0.0;
    std::vector<std::size_t> analog_map_;   // ngspice vec index -> WaveformStore trace index
    std::vector<std::size_t> digital_map_;  // ngspice evt node index -> WaveformStore track index
    std::vector<std::string> logs_;
    std::string fatal_error_;
};

} // namespace mixsim::sim

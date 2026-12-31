#pragma once

#include <atomic>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <string>
#include <vector>

namespace mixsim::sim {

class WaveformStore;

enum class LogicState : uint8_t {
    Low = 0,
    High = 1,
    X = 2,
    Z = 3,
};

struct VerilogPort {
    enum class Direction : uint8_t { Input, Output, Inout };
    Direction direction = Direction::Input;
    std::string name;
    int width_bits = 0; // storage type width from VL_IN8/16/32/64
    int msb = 0;
    int lsb = 0;

    [[nodiscard]] int bit_count() const noexcept { return std::abs(msb - lsb) + 1; }
};

struct CompiledVerilogModule {
    std::string module_name;
    std::string library_path;   // full path to compiled .dll / .so
    std::string d_cosim_path;   // path suitable for ngspice d_cosim simulation="..."
    std::string obj_dir;
    bool has_timing = false;
    std::vector<VerilogPort> inputs;
    std::vector<VerilogPort> outputs;
    std::vector<VerilogPort> inouts;
    std::string build_log;
};

struct SimOptions {
    double max_timestep = 0.0;        // >0 enforces CKTdelta <= max_timestep via GetSyncData
    double digital_clock_hz = 0.0;    // >0 enforces tmax <= 1 / (10 * f_clk)
    double timeout_seconds = 0.0;     // >0 aborts run via bg_halt after wall-clock deadline
    std::atomic<bool>* cancel_flag = nullptr; // optional external cancellation flag
    bool capture_events = true;       // capture XSPICE digital event nodes
    std::string working_dir;          // passed to ngCM_Input_Path when non-empty
    std::function<void(const std::string&)> on_log;
    std::function<void(const std::string&, double)> on_status;
};

struct SimResult {
    bool ok = false;
    int exit_code = 0;
    double elapsed_seconds = 0.0;
    std::size_t analog_points = 0;
    std::size_t digital_events = 0;
    std::string plot_name;
    std::string error_message;
    std::vector<std::string> logs;
};

class IAnalogEngine {
public:
    virtual ~IAnalogEngine() = default;
    virtual SimResult run_netlist_text(const std::string& netlist,
                                       WaveformStore& store,
                                       const SimOptions& opts = {}) = 0;
    virtual SimResult run_netlist_file(const std::string& path,
                                       WaveformStore& store,
                                       const SimOptions& opts = {}) = 0;
};

} // namespace mixsim::sim

#include "sim/data_store/waveform_store.hpp"
#include "sim/ngspice_driver/ngspice_driver.hpp"
#include "sim/verilator_driver/verilator_driver.hpp"

#include <catch2/catch_test_macros.hpp>

#include <cmath>
#include <filesystem>
#include <fstream>
#include <sstream>

using namespace mixsim::sim;

namespace {

int count_rising_edges(const DigitalTrack& track, double t_start = 0.0) {
    int edges = 0;
    bool prev_high = false;
    bool have_prev = false;
    for (std::size_t i = 0; i < track.size(); ++i) {
        const auto& ev = track.events[i];
        const bool is_high = (ev.state == LogicState::High);
        const bool is_known = (ev.state == LogicState::Low || ev.state == LogicState::High);
        if (!is_known) continue;
        if (have_prev && !prev_high && is_high && ev.time >= t_start) {
            ++edges;
        }
        prev_high = is_high;
        have_prev = true;
    }
    return edges;
}

} // namespace

// MIX-01: 10 MHz digital clock feeding slow analog RC load (tau = 100 us).
// Zero missed edges over 1,000 consecutive cycles (100 us).
TEST_CASE("MIX-01: 10MHz clock edge integrity with slow analog RC load", "[integration][MIX-01]") {
    const char* netlist = R"(
* MIX-01 Clock Edge Integrity Test
aclk 0 dclk clock
.model clock d_osc cntl_array=[-1 1] freq_array=[10Meg 10Meg]
adac [dclk] [aclkin] dac1
.model dac1 dac_bridge(out_low=0.0 out_high=3.3 t_rise=1n t_fall=1n)
R1 aclkin rc_out 1k
C1 rc_out 0 100n
.tran 100n 100u
.end
)";

    NgspiceDriver drv;
    WaveformStore store;
    SimOptions opts;
    opts.digital_clock_hz = 10e6; // enforces tmax <= 10 ns via GetSyncData
    auto res = drv.run_netlist_text(netlist, store, opts);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    const auto* dclk = store.find_digital("dclk");
    REQUIRE(dclk != nullptr);
    const int rising = count_rising_edges(*dclk);
    INFO("dclk events=" << dclk->size() << " rising_edges=" << rising);
    // 100 us * 10 MHz = 1000 cycles; allow +/-1 boundary edge at t=0 / t=100us.
    CHECK(rising >= 999);
    CHECK(rising <= 1001);

    const auto* rc = store.find_analog("v(rc_out)");
    REQUIRE(rc != nullptr);
    CHECK(rc->real[rc->size() - 1] > 0.5);
}

// MIX-02: A2D Threshold Hysteresis & Delay.
// Triangle wave 0->5V in 5us (1 V/us), then 5->0V in 5us driving adc_bridge (VIL=1.5V, VIH=3.0V).
// Rising crossing at 3.0V => t = 3.000 us; falling crossing at 1.5V => t = 8.500 us.
// Transitions must occur within +/-1 ns of exact threshold crossings.
TEST_CASE("MIX-02: A2D threshold crossings occur within +/-1ns", "[integration][MIX-02]") {
    const char* netlist = R"(
* MIX-02 A2D Threshold Hysteresis Test
Vtri vin 0 PWL(0 0 5u 5 10u 0)
aadc [vin] [dout] adc1
.model adc1 adc_bridge(in_low=1.5 in_high=3.0 rise_delay=1p fall_delay=1p)
.tran 1n 10u 0 1n
.end
)";

    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    const auto* dout = store.find_digital("dout");
    REQUIRE(dout != nullptr);

    double t_rise = -1.0;
    double t_fall = -1.0;
    for (std::size_t i = 0; i < dout->size(); ++i) {
        if (dout->events[i].state == LogicState::High && t_rise < 0.0) {
            t_rise = dout->events[i].time;
        }
        if (t_rise >= 0.0 && dout->events[i].state == LogicState::Low && t_fall < 0.0) {
            t_fall = dout->events[i].time;
        }
    }

    INFO("t_rise=" << t_rise << " t_fall=" << t_fall);
    REQUIRE(t_rise >= 0.0);
    REQUIRE(t_fall >= 0.0);
    CHECK(std::fabs(t_rise - 3.0e-6) <= 1.0e-9);
    CHECK(std::fabs(t_fall - 8.5e-6) <= 1.0e-9);
}

// MIX-03a: Verilator clk_div.v coupled into ngspice via d_cosim.
TEST_CASE("MIX-03a: Verilator clk_div runs inside ngspice via d_cosim", "[integration][MIX-03]") {
    REQUIRE(VerilatorDriver::is_available());
    const auto verilog = std::filesystem::path(MIXSIM_SOURCE_DIR) / "examples" / "clk_div.v";
    const auto out_dir = std::filesystem::temp_directory_path() / "mixsim_int_clk_div";
    std::filesystem::remove_all(out_dir);

    VerilatorDriver vdrv;
    VerilatorCompileOptions vopts;
    vopts.out_dir = out_dir.string();
    auto mod = vdrv.compile(verilog.string(), vopts);

    std::string netlist = R"(
* MIX-03a Verilator clk_div via d_cosim
aclk 0 clk clock
.model clock d_osc cntl_array=[-1 1] freq_array=[1Meg 1Meg]
adut [clk] [q] dut
.model dut d_cosim simulation="__VERILOG__"
adac [q] [q_ana] dac1
.model dac1 dac_bridge(out_low=0.0 out_high=3.3 t_rise=5n t_fall=5n)
Rload q_ana 0 10k
.tran 50n 20u 0 50n
.end
)";
    netlist = VerilatorDriver::bind_d_cosim_path(netlist, mod);

    NgspiceDriver ndrv;
    WaveformStore store;
    auto res = ndrv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    const auto* clk = store.find_digital("clk");
    const auto* q = store.find_digital("q");
    REQUIRE(clk != nullptr);
    REQUIRE(q != nullptr);

    const int clk_edges = count_rising_edges(*clk);
    const int q_edges = count_rising_edges(*q);
    INFO("clk_edges=" << clk_edges << " q_edges=" << q_edges);
    CHECK(clk_edges >= 19);
    CHECK(q_edges >= 9);
    CHECK(q_edges <= 11);
}

// MIX-03b: Closed-loop digital PWM buck converter controlled by Verilator Verilog logic.
// Target output: 3.30 V +/- 2% (3.234 V .. 3.366 V) with zero convergence crashes.
TEST_CASE("MIX-03b: Closed-loop Verilator digital PWM buck regulates to 3.30V +/- 2%", "[integration][MIX-03]") {
    REQUIRE(VerilatorDriver::is_available());
    const auto out_dir = std::filesystem::temp_directory_path() / "mixsim_int_buck";
    std::filesystem::remove_all(out_dir);
    std::filesystem::create_directories(out_dir);

    const auto verilog_file = out_dir / "buck_ctrl.v";
    {
        std::ofstream vf(verilog_file);
        vf << R"(
module buck_ctrl(input logic clk, input logic fb_high, output logic gate);
    always_ff @(posedge clk) begin
        gate <= ~fb_high;
    end
endmodule
)";
    }

    VerilatorDriver vdrv;
    VerilatorCompileOptions vopts;
    vopts.out_dir = out_dir.string();
    auto mod = vdrv.compile(verilog_file.string(), vopts);

    std::string netlist = R"(
* MIX-03b Closed-loop Verilator digital PWM buck converter
Vin vin 0 6.0
aclk 0 clk clock
.model clock d_osc cntl_array=[-1 1] freq_array=[1Meg 1Meg]

* Analog comparator: fb_high=1 when V(vout) > 3.30V
acmp [vout] [fb_high] cmp_mod
.model cmp_mod adc_bridge(in_low=3.29 in_high=3.31 rise_delay=10n fall_delay=10n)

* Digital controller compiled with Verilator
actrl [clk fb_high] [gate] ctrl_mod
.model ctrl_mod d_cosim simulation="__VERILOG__"

* Gate driver DAC -> high-side switch
adac [gate] [vg] dac_mod
.model dac_mod dac_bridge(out_low=0.0 out_high=5.0 t_rise=5n t_fall=5n)
S1 vin sw vg 0 sw_mod
.model sw_mod sw(vt=2.5 vh=0.2 ron=0.05 roff=1e6)

* Buck LC filter + freewheeling diode + load
D1 0 sw d_mod
.model d_mod D(Is=1e-12 Rs=0.05)
L1 sw vout 47u
Cout vout 0 47u
Rload vout 0 10
.tran 20n 500u 0 50n
.end
)";
    netlist = VerilatorDriver::bind_d_cosim_path(netlist, mod);

    NgspiceDriver ndrv;
    WaveformStore store;
    auto res = ndrv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    const auto* t = store.find_analog("time");
    const auto* vout = store.find_analog("v(vout)");
    REQUIRE(t != nullptr);
    REQUIRE(vout != nullptr);

    // Average output over steady-state window (350 us .. 500 us).
    double sum = 0.0;
    std::size_t count = 0;
    for (std::size_t i = 0; i < t->size(); ++i) {
        if (t->real[i] >= 350e-6) {
            sum += vout->real[i];
            ++count;
        }
    }
    REQUIRE(count > 50);
    const double v_avg = sum / static_cast<double>(count);
    INFO("buck v_avg=" << v_avg << " (target 3.30V +/- 2%)");
    CHECK(v_avg >= 3.30 * 0.98);
    CHECK(v_avg <= 3.30 * 1.02);
}

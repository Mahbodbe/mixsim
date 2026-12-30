#include "sim/data_store/waveform_store.hpp"
#include "sim/ngspice_driver/ngspice_driver.hpp"

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include <algorithm>
#include <cmath>
#include <numbers>

using namespace mixsim::sim;

// ANA-01: RC Step Response (R=1k, C=1u, Vin=5V).
// At t = tau = 1ms, V(out) must equal 5*(1 - e^-1) ~= 3.1606028V within < 0.1%.
TEST_CASE("ANA-01: RC step response matches analytical solution within 0.1%", "[integration][ANA-01]") {
    const char* netlist = R"(
* ANA-01 RC Step Response
V1 in 0 PULSE(0 5 0 1n 1n 10m 20m)
R1 in out 1k
C1 out 0 1u
.tran 1u 5m 0 1u
.end
)";

    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);
    REQUIRE(res.analog_points > 1000);

    const double tau = 1e-3;
    const double expected = 5.0 * (1.0 - std::exp(-1.0));
    const double actual = store.interpolate_real("v(out)", tau);
    const double rel_err = std::fabs(actual - expected) / expected;

    INFO("expected=" << expected << " actual=" << actual << " rel_err=" << rel_err);
    CHECK(rel_err < 0.001);
}

// ANA-02: 2nd-Order Butterworth Sallen-Key Low-Pass Filter (AC Sweep).
// R1=R2=10k, C1=2n, C2=1n => fc = 1 / (2*pi*R*sqrt(C1*C2)) ~= 11253.954 Hz.
// At fc: magnitude = -3.0103 dB (1/sqrt(2)), phase = -90 deg within < 0.5%.
TEST_CASE("ANA-02: Sallen-Key LPF AC sweep matches -3dB fc and -90deg phase within 0.5%", "[integration][ANA-02]") {
    const char* netlist = R"(
* ANA-02 2nd-Order Butterworth Sallen-Key LPF
Vin in 0 AC 1
R1 in n1 10k
R2 n1 np 10k
C1 n1 out 2n
C2 np 0 1n
Eop out 0 np out 1e6
.ac dec 200 100 1Meg
.end
)";

    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    const auto* freq = store.find_analog("frequency");
    const auto* vout = store.find_analog("v(out)");
    REQUIRE(freq != nullptr);
    REQUIRE(vout != nullptr);
    REQUIRE(vout->is_complex);
    REQUIRE(freq->size() == vout->size());

    const double fc_exact = 1.0 / (2.0 * std::numbers::pi * 10e3 * std::sqrt(2e-9 * 1e-9));
    const double target_mag = 1.0 / std::sqrt(2.0);

    // Find -3 dB crossing by linear interpolation.
    double fc_meas = 0.0;
    double phase_at_fc = 0.0;
    bool found = false;
    for (std::size_t i = 1; i < freq->size(); ++i) {
        const double m0 = vout->magnitude(i - 1);
        const double m1 = vout->magnitude(i);
        if (m0 >= target_mag && m1 <= target_mag) {
            const double t = (target_mag - m0) / (m1 - m0);
            fc_meas = freq->real[i - 1] + t * (freq->real[i] - freq->real[i - 1]);
            phase_at_fc = vout->phase_deg(i - 1) + t * (vout->phase_deg(i) - vout->phase_deg(i - 1));
            found = true;
            break;
        }
    }

    REQUIRE(found);
    const double fc_err = std::fabs(fc_meas - fc_exact) / fc_exact;
    const double phase_err = std::fabs(phase_at_fc - (-90.0)) / 90.0;
    INFO("fc_exact=" << fc_exact << " fc_meas=" << fc_meas << " phase=" << phase_at_fc);
    CHECK(fc_err < 0.005);
    CHECK(phase_err < 0.005);
}

// ANA-03: Diode Bridge Rectifier + Filter Cap (Nonlinear).
// Zero convergence failures; steady-state DC average & ripple match physics.
TEST_CASE("ANA-03: Diode bridge rectifier converges and produces accurate ripple/DC", "[integration][ANA-03]") {
    const char* netlist = R"(
* ANA-03 Full-Wave Diode Bridge Rectifier
Vac a b SIN(0 10 60)
D1 a out Dmod
D2 b out Dmod
D3 0 a Dmod
D4 0 b Dmod
Cfilt out 0 1000u
Rload out 0 100
.model Dmod D(Is=1e-14 N=1 Rs=0.05 Cjo=20p)
.tran 50u 200m 0 50u
.end
)";

    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    const auto* t = store.find_analog("time");
    const auto* vout = store.find_analog("v(out)");
    REQUIRE(t != nullptr);
    REQUIRE(vout != nullptr);

    // Measure over last full AC cycle (183.333ms .. 200ms).
    const double t_start = 0.2 - (1.0 / 60.0);
    double v_min = 1e9, v_max = -1e9, v_sum = 0.0;
    std::size_t n = 0;
    for (std::size_t i = 0; i < t->size(); ++i) {
        if (t->real[i] >= t_start) {
            const double v = vout->real[i];
            v_min = std::min(v_min, v);
            v_max = std::max(v_max, v);
            v_sum += v;
            ++n;
        }
    }
    REQUIRE(n > 100);
    const double v_avg = v_sum / static_cast<double>(n);
    const double ripple = v_max - v_min;

    INFO("v_avg=" << v_avg << " v_min=" << v_min << " v_max=" << v_max << " ripple=" << ripple);
    // Peak ~ 10 - 2*0.7V = 8.6V, ripple ~ I/(2fC) ~= 0.6V..0.75V
    CHECK(v_max > 8.1);
    CHECK(v_max < 8.8);
    CHECK(v_avg > 7.7);
    CHECK(v_avg < 8.5);
    CHECK(ripple > 0.35);
    CHECK(ripple < 0.85);
}

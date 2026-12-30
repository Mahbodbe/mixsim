#include "core/math/waveform_math.hpp"
#include "sim/data_store/waveform_store.hpp"

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include <chrono>
#include <cmath>
#include <numbers>
#include <unordered_map>
#include <vector>

using namespace mixsim::core;

// ANA-04: Pure 1 kHz sine + 5% 3rd harmonic.
// Computed THD must equal 5.00% +- 0.05%, fundamental peak at 1000 Hz +- 0.1 Hz.
TEST_CASE("ANA-04: FFT and THD accuracy on 1 kHz sine with 5% 3rd harmonic", "[math][ANA-04]") {
    constexpr std::size_t kN = 16384;
    constexpr double kFs = 65536.0; // 4 Hz bin width, 250 exact cycles of 1 kHz
    std::vector<double> t(kN), y(kN);
    for (std::size_t i = 0; i < kN; ++i) {
        const double ti = static_cast<double>(i) / kFs;
        t[i] = ti;
        y[i] = std::sin(2.0 * std::numbers::pi * 1000.0 * ti)
             + 0.05 * std::sin(2.0 * std::numbers::pi * 3000.0 * ti);
    }

    auto spec = compute_fft(t, y, kN, true, 10);
    INFO("fundamental_hz=" << spec.fundamental_hz << " thd_percent=" << spec.thd_percent);
    CHECK(std::fabs(spec.fundamental_hz - 1000.0) <= 0.1);
    CHECK(std::fabs(spec.thd_percent - 5.0) <= 0.05);
}

TEST_CASE("ANA-04: FFT handles off-bin frequency and non-uniform timestamps", "[math][ANA-04]") {
    constexpr std::size_t kN = 16384;
    constexpr double kSpan = 0.25; // ~250 cycles
    std::vector<double> t(kN), y(kN);
    for (std::size_t i = 0; i < kN; ++i) {
        const double frac = static_cast<double>(i) / static_cast<double>(kN);
        const double ti = frac * kSpan + 1e-7 * std::sin(static_cast<double>(i));
        t[i] = ti;
        y[i] = 2.0 * std::sin(2.0 * std::numbers::pi * 1000.0 * ti)
             + 0.10 * std::sin(2.0 * std::numbers::pi * 3000.0 * ti);
    }

    auto spec = compute_fft(t, y, kN, true, 10);
    INFO("fundamental_hz=" << spec.fundamental_hz << " thd_percent=" << spec.thd_percent);
    CHECK(std::fabs(spec.fundamental_hz - 1000.0) <= 0.1);
    CHECK(std::fabs(spec.thd_percent - 5.0) <= 0.05);
}

TEST_CASE("MIX-04: Min-max decimation preserves spikes and stays under 16.6 ms for 2M points", "[math][MIX-04]") {
    constexpr std::size_t kPoints = 2'000'000;
    std::vector<double> x(kPoints), y(kPoints);
    for (std::size_t i = 0; i < kPoints; ++i) {
        x[i] = static_cast<double>(i) * 5e-9; // 10 ms total
        y[i] = std::sin(static_cast<double>(i) * 0.001);
    }
    // Inject narrow positive and negative glitches.
    y[777777] = 42.0;
    y[1234567] = -39.0;

    auto t0 = std::chrono::steady_clock::now();
    auto pts = decimate_minmax(x, y, x.front(), x.back(), 1920);
    auto t1 = std::chrono::steady_clock::now();
    const double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    INFO("decimation_ms=" << ms << " output_pts=" << pts.size());
    REQUIRE(pts.size() <= 1920 * 2);
    CHECK(ms < 16.6);

    double lo = 1e9, hi = -1e9;
    for (const auto& p : pts) {
        lo = std::min(lo, p.y);
        hi = std::max(hi, p.y);
    }
    CHECK(hi == Catch::Approx(42.0));
    CHECK(lo == Catch::Approx(-39.0));
}

TEST_CASE("Min-max decimation works directly on ChunkedColumn without copies", "[math]") {
    mixsim::sim::ChunkedColumn<double> x, y;
    for (std::size_t i = 0; i < 10000; ++i) {
        x.push_back(static_cast<double>(i) * 1e-6);
        y.push_back((i == 5000) ? 9.5 : 1.0);
    }
    auto pts = decimate_minmax(x, y, 0.0, 0.01, 200);
    REQUIRE(!pts.empty());
    REQUIRE(pts.size() <= 400);
    bool saw_spike = false;
    for (const auto& p : pts) {
        if (p.y == 9.5) saw_spike = true;
    }
    CHECK(saw_spike);
}

TEST_CASE("Dual cursors, RMS, AVG, and dB20 calculations", "[math]") {
    auto c = measure_cursors(1e-3, 1.5e-3, 1.0, 3.5);
    CHECK(c.dt == Catch::Approx(0.5e-3));
    CHECK(c.freq_hz == Catch::Approx(2000.0));
    CHECK(c.dy == Catch::Approx(2.5));

    CHECK(compute_db20(1.0) == Catch::Approx(0.0));
    CHECK(compute_db20(10.0) == Catch::Approx(20.0));
    CHECK(compute_db20(0.1) == Catch::Approx(-20.0));
    CHECK(compute_db20(0.0) == Catch::Approx(-300.0));

    // RMS of a unit sine over exact integer cycles is 1/sqrt(2).
    std::vector<double> t(4001), y(4001);
    for (std::size_t i = 0; i < t.size(); ++i) {
        t[i] = static_cast<double>(i) / 4000.0;
        y[i] = std::sin(2.0 * std::numbers::pi * 4.0 * t[i]);
    }
    CHECK(compute_rms(t, y) == Catch::Approx(1.0 / std::sqrt(2.0)).margin(1e-4));
    CHECK(compute_avg(t, y) == Catch::Approx(0.0).margin(1e-6));
}

TEST_CASE("Expression evaluator supports cross-trace arithmetic, dB20, RMS, THD, and errors", "[math]") {
    constexpr std::size_t kN = 1024;
    std::vector<double> t(kN), vin(kN), vout(kN);
    for (std::size_t i = 0; i < kN; ++i) {
        t[i] = static_cast<double>(i) / 16384.0;
        vin[i] = 2.0 * std::sin(2.0 * std::numbers::pi * 1000.0 * t[i]);
        vout[i] = 0.5 * vin[i];
    }
    std::unordered_map<std::string, std::vector<double>> traces{
        {"v(in)", vin},
        {"v(out)", vout},
    };
    TraceLookup lookup = [&](const std::string& name) -> std::optional<std::vector<double>> {
        auto it = traces.find(name);
        if (it == traces.end()) return std::nullopt;
        return it->second;
    };

    auto diff = evaluate_expression("V(out) - V(in)", t, lookup);
    REQUIRE(!diff.is_scalar);
    REQUIRE(diff.samples.size() == kN);
    CHECK(diff.samples[10] == Catch::Approx(vout[10] - vin[10]));

    auto db = evaluate_expression("dB20(10)", t, lookup);
    REQUIRE(db.is_scalar);
    CHECK(db.scalar == Catch::Approx(20.0));

    auto r = evaluate_expression("rms(V(out))", t, lookup);
    REQUIRE(r.is_scalar);
    CHECK(r.scalar == Catch::Approx(compute_rms(t, vout)));

    auto f = evaluate_expression("freq(V(in))", t, lookup);
    REQUIRE(f.is_scalar);
    CHECK(std::fabs(f.scalar - 1000.0) <= 1.0);

    auto si = evaluate_expression("2k + 500", t, lookup);
    REQUIRE(si.is_scalar);
    CHECK(si.scalar == Catch::Approx(2500.0));

    CHECK_THROWS(evaluate_expression("V(missing)", t, lookup));
    CHECK_THROWS(evaluate_expression("1 + (", t, lookup));
}

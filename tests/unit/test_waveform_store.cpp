#include "sim/data_store/waveform_store.hpp"

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include <filesystem>

using namespace mixsim::sim;

TEST_CASE("ChunkedColumn grows across multiple chunks with stable indexing", "[waveform]") {
    ChunkedColumn<double, 16> col;
    constexpr std::size_t kCount = 100;
    for (std::size_t i = 0; i < kCount; ++i) {
        col.push_back(static_cast<double>(i) * 0.5);
    }
    REQUIRE(col.size() == kCount);
    REQUIRE(col.chunk_count() == 7);
    REQUIRE(col.chunk_used(6) == 4);
    for (std::size_t i = 0; i < kCount; ++i) {
        CHECK(col[i] == Catch::Approx(static_cast<double>(i) * 0.5));
    }
}

TEST_CASE("WaveformStore analog interpolation and digital state lookup", "[waveform]") {
    WaveformStore store;
    store.set_plot_name("tran");
    auto& t = store.ensure_analog("time", true, false);
    auto& v = store.ensure_analog("v(out)", false, false);
    t.append(0.0);
    v.append(0.0);
    t.append(1e-3);
    v.append(2.0);
    t.append(3e-3);
    v.append(6.0);

    CHECK(store.interpolate_real("v(out)", 0.5e-3) == Catch::Approx(1.0));
    CHECK(store.interpolate_real("v(out)", 2.0e-3) == Catch::Approx(4.0));
    CHECK(store.interpolate_real("v(out)", -1.0) == Catch::Approx(0.0));
    CHECK(store.interpolate_real("v(out)", 1.0) == Catch::Approx(6.0));

    auto& d = store.ensure_digital("clk");
    d.append(0.0, LogicState::Low);
    d.append(10e-9, LogicState::High);
    d.append(10e-9, LogicState::High); // duplicate at same time/state ignored
    d.append(20e-9, LogicState::Low);
    REQUIRE(d.size() == 3);
    CHECK(d.state_at(-1e-9) == LogicState::X);
    CHECK(d.state_at(0.0) == LogicState::Low);
    CHECK(d.state_at(15e-9) == LogicState::High);
    CHECK(d.state_at(25e-9) == LogicState::Low);
}

TEST_CASE("WaveformStore binary save/load round-trip preserves real, complex, and digital data", "[waveform]") {
    WaveformStore src;
    src.set_plot_name("ac");
    auto& f = src.ensure_analog("frequency", true, true);
    auto& h = src.ensure_analog("v(out)", false, true);
    f.append(100.0, 0.0);
    h.append(0.707, -0.707);
    f.append(1000.0, 0.0);
    h.append(0.0, -1.0);

    auto& clk = src.ensure_digital("clk");
    clk.append(0.0, LogicState::Low);
    clk.append(5e-7, LogicState::High);
    clk.append(1e-6, LogicState::Z);

    const auto tmp = std::filesystem::temp_directory_path() / "mixsim_test_roundtrip.bin";
    src.save_binary(tmp.string());

    WaveformStore dst;
    dst.load_binary(tmp.string());
    std::filesystem::remove(tmp);

    CHECK(dst.plot_name() == "ac");
    REQUIRE(dst.analog_traces().size() == 2);
    REQUIRE(dst.digital_tracks().size() == 1);
    const auto* dh = dst.find_analog("v(out)");
    REQUIRE(dh != nullptr);
    CHECK(dh->is_complex);
    REQUIRE(dh->size() == 2);
    CHECK(dh->real[0] == Catch::Approx(0.707));
    CHECK(dh->imag[0] == Catch::Approx(-0.707));
    CHECK(dh->phase_deg(1) == Catch::Approx(-90.0));

    const auto* dc = dst.find_digital("clk");
    REQUIRE(dc != nullptr);
    REQUIRE(dc->size() == 3);
    CHECK(dc->events[1].state == LogicState::High);
    CHECK(dc->events[2].state == LogicState::Z);
}

TEST_CASE("WaveformStore parses XSPICE digital state strings", "[waveform]") {
    CHECK(WaveformStore::parse_xspice_state("0s") == LogicState::Low);
    CHECK(WaveformStore::parse_xspice_state("1r") == LogicState::High);
    CHECK(WaveformStore::parse_xspice_state("Us") == LogicState::X);
    CHECK(WaveformStore::parse_xspice_state("0z") == LogicState::Z);
    CHECK(WaveformStore::parse_xspice_state("Uz") == LogicState::Z);
    CHECK(WaveformStore::parse_xspice_state("") == LogicState::X);
}

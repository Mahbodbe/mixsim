#include "core/model/schematic_document.hpp"
#include "core/netlist/netlist_compiler.hpp"
#include "sim/data_store/waveform_store.hpp"
#include "sim/ngspice_driver/ngspice_driver.hpp"

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include <cmath>

using namespace mixsim::core;
using namespace mixsim::sim;
using Catch::Approx;

// End-to-end Phase 2 -> Phase 1 test: build an RC circuit as a SchematicDocument,
// compile via NetlistCompiler (Union-Find + validation), simulate via NgspiceDriver,
// and confirm ANA-01 accuracy (V(out) at t = tau = 1 ms equals 5*(1-e^-1) within <0.1%).
TEST_CASE("Compiled RC SchematicDocument simulates accurately in NgspiceDriver", "[integration][phase2]") {
    Symbol v_sym{"V", "Voltage Source", "V", {
        {"p", "plus",  {0, 0},  SignalDomain::Analog, PinDirection::Passive, 1},
        {"n", "minus", {0, 40}, SignalDomain::Analog, PinDirection::Passive, 1},
    }};
    Symbol r_sym{"R", "Resistor", "R", {
        {"1", "a", {0, 0},  SignalDomain::Analog, PinDirection::Passive, 1},
        {"2", "b", {40, 0}, SignalDomain::Analog, PinDirection::Passive, 1},
    }};
    Symbol c_sym{"C", "Capacitor", "C", {
        {"1", "a", {0, 0},  SignalDomain::Analog, PinDirection::Passive, 1},
        {"2", "b", {0, 40}, SignalDomain::Analog, PinDirection::Passive, 1},
    }};
    Symbol g_sym{"GND", "Ground", "GND", {
        {"1", "gnd", {0, 0}, SignalDomain::Ground, PinDirection::Passive, 1},
    }};

    SchematicDocument doc;
    doc.title = "Phase 2 RC Step";
    doc.symbols = {v_sym, r_sym, c_sym, g_sym};
    doc.components = {
        {"V1", "V", "PULSE(0 5 0 1n 1n 10m 20m)", {0, 0}, 0, false, "", "", "", {}, {}},
        {"R1", "R", "1k", {0, 0}, 0, false, "", "", "", {}, {}},
        {"C1", "C", "1u", {40, 0}, 0, false, "", "", "", {}, {}},
        {"G1", "GND", "", {0, 40}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"w_out", {40, 0}, {40, 0}, "vout"},
        {"w_gnd", {0, 40}, {40, 40}, "GND"},
    };
    doc.directives = {
        SimulationDirective::make_tran(5e-6, 5e-3, 0.0, 5e-6),
    };

    auto compiled = compile_netlist(doc);
    INFO("spice:\n" << compiled.spice_text);
    REQUIRE(compiled.ok);

    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(compiled.spice_text, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    const double v_at_tau = store.interpolate_real("v(vout)", 1e-3);
    const double expected = 5.0 * (1.0 - std::exp(-1.0));
    const double rel_err = std::fabs(v_at_tau - expected) / expected;
    INFO("v_at_tau=" << v_at_tau << " expected=" << expected << " rel_err=" << rel_err);
    CHECK(rel_err < 0.001);
}

// End-to-end mixed-signal schematic with automatic D2A bridge + R_out + auto tmax.
TEST_CASE("Compiled mixed-signal clock+RC SchematicDocument auto-injects D2A bridge and runs in ngspice", "[integration][phase2]") {
    Symbol clk_sym{"CLK", "Clock", "CLK", {
        {"out", "out", {0, 0}, SignalDomain::Digital, PinDirection::Output, 1},
    }};
    Symbol r_sym{"R", "Resistor", "R", {
        {"1", "a", {0, 0},  SignalDomain::Analog, PinDirection::Passive, 1},
        {"2", "b", {40, 0}, SignalDomain::Analog, PinDirection::Passive, 1},
    }};
    Symbol c_sym{"C", "Capacitor", "C", {
        {"1", "a", {0, 0},  SignalDomain::Analog, PinDirection::Passive, 1},
        {"2", "b", {0, 40}, SignalDomain::Analog, PinDirection::Passive, 1},
    }};
    Symbol g_sym{"GND", "Ground", "GND", {
        {"1", "gnd", {0, 0}, SignalDomain::Ground, PinDirection::Passive, 1},
    }};

    SchematicDocument doc;
    doc.title = "Phase 2 Auto D2A Clock RC";
    doc.symbols = {clk_sym, r_sym, c_sym, g_sym};
    doc.default_bridge.vol = 0.0;
    doc.default_bridge.voh = 3.3;
    doc.default_bridge.r_out = 50.0;
    doc.components = {
        {"CLK1", "CLK", "1Meg", {0, 0}, 0, false, "", "", "", {}, {}},
        {"R1", "R", "1k", {0, 0}, 0, false, "", "", "", {}, {}},
        {"C1", "C", "10n", {40, 0}, 0, false, "", "", "", {}, {}},
        {"G1", "GND", "", {40, 40}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"w_out", {40, 0}, {40, 0}, "rc_out"},
    };
    doc.directives = {
        SimulationDirective::make_tran(100e-9, 30e-6),
    };

    auto compiled = compile_netlist(doc);
    INFO("spice:\n" << compiled.spice_text);
    REQUIRE(compiled.ok);
    REQUIRE(compiled.bridges.size() == 1);
    CHECK(compiled.bridges[0].kind == InjectedBridge::Kind::D2A);
    CHECK(compiled.computed_tmax == Approx(100e-9));

    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(compiled.spice_text, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    // 50% duty-cycle 0..3.3V square wave averaged by RC (tau = 10.5 us) settles near 1.65V.
    const double v_end = store.interpolate_real("v(rc_out)", 30e-6);
    INFO("v_end=" << v_end);
    CHECK(v_end > 1.2);
    CHECK(v_end < 2.1);
}

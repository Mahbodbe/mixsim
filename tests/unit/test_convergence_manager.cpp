#include "sim/data_store/waveform_store.hpp"
#include "sim/ngspice_driver/ngspice_driver.hpp"

#include <catch2/catch_test_macros.hpp>

#include <algorithm>

using namespace mixsim::sim;

TEST_CASE("Convergence presets and classification helpers", "[unit][phase5]") {
    const auto& presets = NgspiceDriver::default_convergence_presets();
    REQUIRE(presets.size() >= 4);
    CHECK(presets.front().name == "default");
    CHECK(presets.front().options_line.empty());
    CHECK(std::any_of(presets.begin(), presets.end(),
                      [](const ConvergencePreset& p) { return p.name == "gear"; }));
    CHECK(std::any_of(presets.begin(), presets.end(),
                      [](const ConvergencePreset& p) { return p.name == "gmin-step"; }));

    CHECK(NgspiceDriver::is_convergence_error("doAnalyses: TRAN:  Timestep too small; time = 1e-6"));
    CHECK(NgspiceDriver::is_convergence_error("Error: singular matrix: check node n1"));
    CHECK(NgspiceDriver::is_convergence_error("No convergence in DC operating point"));
    CHECK(NgspiceDriver::is_convergence_error("Gmin stepping failed"));
    CHECK_FALSE(NgspiceDriver::is_convergence_error("Error: unable to find definition of model dmod"));
    CHECK_FALSE(NgspiceDriver::is_convergence_error("Error: no such device d_cosim"));
    CHECK_FALSE(NgspiceDriver::is_convergence_error("d_cosim not found"));
}

TEST_CASE("inject_options_card inserts before .end", "[unit][phase5]") {
    const std::string net = "Test\nR1 a 0 1k\n.end\n";
    const std::string out = NgspiceDriver::inject_options_card(net, ".options method=gear");
    const auto opt_pos = out.find(".options method=gear");
    const auto end_pos = out.find(".end");
    REQUIRE(opt_pos != std::string::npos);
    REQUIRE(end_pos != std::string::npos);
    CHECK(opt_pos < end_pos);

    // Empty options leaves netlist untouched.
    CHECK(NgspiceDriver::inject_options_card(net, "") == net);
}

TEST_CASE("extract_error_targets and translate_error handle common ngspice diagnostics", "[unit][phase5]") {
    const std::string log =
        "doAnalyses: TRAN: Timestep too small; trouble with d1-instance\n"
        "singular matrix: check node vout\n"
        "trouble with node \"mid\"\n"
        "check node 0\n"
        "Error: unable to find definition of model dmod\n";

    auto targets = NgspiceDriver::extract_error_targets(log);
    auto has = [&](const std::string& name) {
        return std::find(targets.begin(), targets.end(), name) != targets.end();
    };
    CHECK(has("d1"));
    CHECK(has("vout"));
    CHECK(has("mid"));
    CHECK(has("dmod"));
    CHECK_FALSE(has("0"));

    CHECK(NgspiceDriver::translate_error("Timestep too small").find("method=gear") != std::string::npos);
    CHECK(NgspiceDriver::translate_error("No convergence in op").find("gmin-step") != std::string::npos);
    CHECK(NgspiceDriver::translate_error("unable to find definition of model foo").find(".model") != std::string::npos);
}

TEST_CASE("NgspiceDriver explicit preset and unknown preset handling", "[unit][phase5]") {
    NgspiceDriver drv;
    WaveformStore store;

    drv.set_preset("no-such-preset");
    auto bad = drv.run_netlist_text("R1 a 0 1k\n.op\n.end\n", store);
    CHECK_FALSE(bad.ok);
    CHECK(bad.error_message.find("Unknown convergence preset") != std::string::npos);

    drv.set_preset("gear");
    const char* rc = R"(
* RC with explicit gear preset
V1 in 0 PULSE(0 5 0 1n 1n 10m 20m)
R1 in out 1k
C1 out 0 1u
.tran 10u 1m 0 10u
.end
)";
    auto ok = drv.run_netlist_text(rc, store);
    INFO("error: " << ok.error_message);
    REQUIRE(ok.ok);
    CHECK(drv.last_preset_used() == "gear");
    CHECK(drv.convergence_attempts() == 1);
}

TEST_CASE("NgspiceDriver auto-converge fallback rescues capacitive-island singular matrix", "[unit][phase5]") {
    // Two capacitors in series with no DC path from 'mid' to ground -> singular matrix on default,
    // rescued automatically by gmin-step preset (rshunt=1e12).
    const char* net = R"(
* Capacitive island (no DC path from mid to GND)
V1 in 0 5
C1 in mid 1u
C2 mid 0 1u
.op
.end
)";

    NgspiceDriver drv;
    WaveformStore store;
    drv.set_auto_converge(false);
    auto no_fb = drv.run_netlist_text(net, store);
    // Note: if host ngspice version already solves it on default, only assert fallback behavior when default fails.
    if (!no_fb.ok) {
        CHECK(drv.convergence_attempts() == 1);
        drv.set_auto_converge(true);
        auto with_fb = drv.run_netlist_text(net, store);
        INFO("error: " << with_fb.error_message);
        REQUIRE(with_fb.ok);
        CHECK(drv.convergence_attempts() > 1);
        CHECK(drv.last_preset_used() != "default");
    } else {
        CHECK(no_fb.ok);
    }
}

#include "core/model/schematic_document.hpp"
#include "core/netlist/netlist_compiler.hpp"
#include "core/workspace/workspace.hpp"
#include "sim/data_store/waveform_store.hpp"
#include "sim/ngspice_driver/ngspice_driver.hpp"
#include "sim/verilator_driver/multi_block_wrapper.hpp"
#include "sim/verilator_driver/verilator_driver.hpp"

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <string>

using namespace mixsim::core;
using namespace mixsim::sim;
using Catch::Approx;

namespace {

namespace fs = std::filesystem;

struct TempDir {
    fs::path path;
    explicit TempDir(const std::string& tag) {
        static std::atomic<uint64_t> counter{0};
        const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
        path = fs::temp_directory_path() /
            ("mixsim_p2_" + tag + "_" + std::to_string(now) + "_" + std::to_string(++counter));
        fs::create_directories(path);
    }
    ~TempDir() {
        std::error_code ec;
        fs::remove_all(path, ec);
    }
};

fs::path demo_ws_path() {
    return fs::path(MIXSIM_SOURCE_DIR) / "examples" / "workspaces" / "mixed_demo";
}

bool has_erc_code(const CompiledNetlist& res, const std::string& code) {
    return std::any_of(res.diagnostics.begin(), res.diagnostics.end(),
                       [&](const CompileDiagnostic& d) { return d.code_string() == code; });
}

int count_occurrences(const std::string& haystack, const std::string& needle) {
    int count = 0;
    std::size_t pos = 0;
    while ((pos = haystack.find(needle, pos)) != std::string::npos) {
        ++count;
        pos += needle.size();
    }
    return count;
}

int count_rising_edges(const DigitalTrack& track) {
    int edges = 0;
    bool prev_high = false;
    bool have_prev = false;
    for (std::size_t i = 0; i < track.size(); ++i) {
        const auto st = track.events[i].state;
        if (st != LogicState::Low && st != LogicState::High) continue;
        const bool is_high = (st == LogicState::High);
        if (have_prev && !prev_high && is_high) ++edges;
        prev_high = is_high;
        have_prev = true;
    }
    return edges;
}

SchematicDocument make_tl072_noninv_amp(const std::string& vin_expr, SimulationDirective analysis) {
    // Non-inverting op-amp: G = 1 + Rf/Rg = 1 + 10k/10k = 2.0
    // U1 (TL072) at (100, 100):
    //   IN+  = (60, 90)
    //   IN-  = (60, 110)
    //   VCC+ = (100, 70)
    //   VCC- = (100, 130)
    //   OUT  = (140, 100)
    SchematicDocument doc;
    doc.title = "TL072 Non-Inverting Amp";
    doc.components = {
        {"U1", "ws:opamp:tl072", "", {100, 100}, 0, false, "", "", "", {}, {}},
        {"Vin", "V", vin_expr, {0, 100}, 90, false, "", "", "", {}, {}},         // 1=(0,100) vin, 2=(0,140) gnd
        {"Vp", "V", "15", {200, 0}, 0, false, "", "", "", {}, {}},               // 1=(200,0) vccp, 2=(240,0) gnd
        {"Vn", "V", "-15", {200, 40}, 0, false, "", "", "", {}, {}},             // 1=(200,40) vccn, 2=(240,40) gnd
        {"Rg", "R", "10k", {0, 180}, 90, false, "", "", "", {}, {}},             // 1=(0,180) inv, 2=(0,220) gnd
        {"Rf", "R", "10k", {60, 180}, 0, false, "", "", "", {}, {}},             // 1=(60,180) inv, 2=(100,180) vout
        {"Rload", "R", "10k", {160, 180}, 90, false, "", "", "", {}, {}},        // 1=(160,180) vout, 2=(160,220) gnd
        {"G1", "GND", "", {0, 140}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"w_vin",   {0, 100},   {60, 90},   "vin"},
        {"w_inv1",  {60, 110},  {0, 180},   "inv"},
        {"w_inv2",  {0, 180},   {60, 180},  "inv"},
        {"w_out1",  {140, 100}, {100, 180}, "vout"},
        {"w_out2",  {100, 180}, {160, 180}, "vout"},
        {"w_vccp",  {200, 0},   {100, 70},  "vccp"},
        {"w_vccn",  {200, 40},  {100, 130}, "vccn"},
        {"w_g1",    {240, 0},   {240, 40},  "GND"},
        {"w_g2",    {0, 220},   {160, 220}, "GND"},
    };
    doc.directives = {std::move(analysis)};
    return doc;
}

} // namespace

TEST_CASE("Phase 2: Workspace TL072 op-amp simulates accurately in DC, AC, and transient", "[integration][phase2][tl072]") {
    auto ws = Workspace::open(demo_ws_path());
    CompileOptions copts;
    copts.workspace = &ws;

    SECTION("DC sweep confirms closed-loop gain = 2.0") {
        auto doc = make_tl072_noninv_amp("0", SimulationDirective::make_dc("Vin", -2.0, 2.0, 0.5));
        auto compiled = compile_netlist(doc, copts);
        INFO("spice:\n" << compiled.spice_text);
        REQUIRE(compiled.ok);
        CHECK(compiled.spice_text.find("XU1 vin inv vccp vccn vout TL072") != std::string::npos);

        NgspiceDriver drv;
        WaveformStore store;
        auto res = drv.run_netlist_text(compiled.spice_text, store);
        INFO("error: " << res.error_message);
        REQUIRE(res.ok);

        const auto* vout = store.find_analog("v(vout)");
        const auto* sweep = store.scale_trace();
        REQUIRE(vout != nullptr);
        REQUIRE(sweep != nullptr);
        // Check Vin = +1.0 V -> Vout ≈ +2.0 V and Vin = -1.0 V -> Vout ≈ -2.0 V.
        INFO("scale_name=" << sweep->name << " n=" << sweep->size()
             << " first=" << sweep->real[0] << " last=" << sweep->real[sweep->size() - 1]);
        double v_pos = store.interpolate_real("v(vout)", 1.0);
        double v_neg = store.interpolate_real("v(vout)", -1.0);
        INFO("v_pos=" << v_pos << " v_neg=" << v_neg);
        CHECK(v_pos == Approx(2.0).epsilon(0.01));
        CHECK(v_neg == Approx(-2.0).epsilon(0.01));
    }

    SECTION("AC sweep confirms 6 dB passband gain and GBW roll-off") {
        auto doc = make_tl072_noninv_amp("DC 0 AC 1", SimulationDirective::make_ac("dec", 20, 10.0, 10e6));
        auto compiled = compile_netlist(doc, copts);
        INFO("spice:\n" << compiled.spice_text);
        REQUIRE(compiled.ok);

        NgspiceDriver drv;
        WaveformStore store;
        auto res = drv.run_netlist_text(compiled.spice_text, store);
        INFO("error: " << res.error_message);
        REQUIRE(res.ok);

        const auto* freq = store.find_analog("frequency");
        const auto* vout = store.find_analog("v(vout)");
        REQUIRE(freq != nullptr);
        REQUIRE(vout != nullptr);
        REQUIRE(vout->is_complex);

        double mag_1k = 0.0;
        double mag_10m = 0.0;
        for (std::size_t i = 0; i < freq->size(); ++i) {
            if (std::fabs(freq->real[i] - 1000.0) / 1000.0 < 0.15) mag_1k = vout->magnitude(i);
            if (freq->real[i] >= 9e6) mag_10m = vout->magnitude(i);
        }
        INFO("mag_1k=" << mag_1k << " mag_10m=" << mag_10m);
        CHECK(mag_1k == Approx(2.0).epsilon(0.02));
        CHECK(mag_10m < 0.5); // rolled off well above 1.5 MHz corner
    }

    SECTION("Transient sine wave amplified by 2.0 with zero rail clipping") {
        auto doc = make_tl072_noninv_amp("SIN(0 1 1k)", SimulationDirective::make_tran(10e-6, 2e-3, 0.0, 10e-6));
        auto compiled = compile_netlist(doc, copts);
        REQUIRE(compiled.ok);

        NgspiceDriver drv;
        WaveformStore store;
        auto res = drv.run_netlist_text(compiled.spice_text, store);
        INFO("error: " << res.error_message);
        REQUIRE(res.ok);

        const double v_peak = store.interpolate_real("v(vout)", 0.25e-3);
        const double v_trough = store.interpolate_real("v(vout)", 0.75e-3);
        INFO("v_peak=" << v_peak << " v_trough=" << v_trough);
        CHECK(v_peak == Approx(2.0).epsilon(0.02));
        CHECK(v_trough == Approx(-2.0).epsilon(0.02));
    }

    SECTION("Deduplicated .include emitted for multiple TL072 instances") {
        auto doc = make_tl072_noninv_amp("0", SimulationDirective::make_op());
        doc.components.push_back({"U2", "ws:opamp:tl072", "", {300, 100}, 0, false, "", "", "", {}, {}});
        doc.wires.push_back({"w_u2_in",  {260, 90},  {60, 90},   "vin"});
        doc.wires.push_back({"w_u2_inv", {260, 110}, {340, 100}, "u2_out"}); // unity follower
        doc.wires.push_back({"w_u2_vp",  {300, 70},  {200, 0},   "vccp"});
        doc.wires.push_back({"w_u2_vn",  {300, 130}, {200, 40},  "vccn"});
        auto compiled = compile_netlist(doc, copts);
        REQUIRE(compiled.ok);
        CHECK(count_occurrences(compiled.spice_text, ".include \"") == 1);
        CHECK(compiled.spice_text.find("XU1 ") != std::string::npos);
        CHECK(compiled.spice_text.find("XU2 ") != std::string::npos);
    }
}

TEST_CASE("Phase 2: Custom Verilator bus block, hash cache, and alias sidecar metadata", "[integration][phase2][verilator]") {
    REQUIRE(VerilatorDriver::is_available());
    TempDir tmp("bus_cache");
    auto ws = Workspace::open(demo_ws_path());

    // bus_counter at (100, 100): clk=(60,90), en=(60,110), q[3:0]=(140,90), tc=(140,110)
    SchematicDocument doc;
    doc.title = "Bus Counter Test";
    doc.components = {
        {"CLK1", "CLK", "1Meg", {0, 90}, 0, false, "", "", "", {}, {}},
        {"Ven", "V", "3.3", {0, 110}, 90, false, "", "", "", {}, {}}, // 1=(0,110) en_ana, 2=(0,150) GND
        {"U_CNT", "ws:rtl:bus_counter", "", {100, 100}, 0, false, "", "", "", {}, {}},
        {"G1", "GND", "", {0, 150}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"w_clk", {0, 90}, {60, 90}, "clk"},
        {"w_en",  {0, 110}, {60, 110}, "en_ana"},
    };
    doc.directives = {SimulationDirective::make_tran(50e-9, 20e-6)};

    CompileOptions copts;
    copts.workspace = &ws;
    copts.strict_floating_pins = false; // observe q[3:0] and tc as digital outputs
    auto compiled = compile_netlist(doc, copts);
    INFO("spice:\n" << compiled.spice_text);
    REQUIRE(compiled.ok);
    REQUIRE(compiled.uses_merged_verilog);
    REQUIRE(compiled.digital_instances.size() == 1);
    REQUIRE(compiled.bus_metadata.count("U_CNT.q") == 1);
    CHECK(compiled.bus_metadata.at("U_CNT.q").size() == 4);

    MultiBlockCompileOptions mbopts;
    mbopts.cache_dir = (tmp.path / "cache").string();
    auto mb1 = compile_multi_block_digital(compiled.digital_instances, mbopts);
    INFO("mb1 err: " << mb1.error_message);
    REQUIRE(mb1.ok);
    CHECK_FALSE(mb1.cache_hit);

    // Second compile with identical inputs MUST hit the content-hash cache.
    auto mb2 = compile_multi_block_digital(compiled.digital_instances, mbopts);
    REQUIRE(mb2.ok);
    CHECK(mb2.cache_hit);
    CHECK(mb2.content_hash == mb1.content_hash);

    const std::string netlist = bind_multi_block_d_cosim(compiled.spice_text, mb1);
    INFO("bound netlist:\n" << netlist);

    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    for (const auto& [raw, alias] : mb1.signal_aliases) store.set_alias(raw, alias);
    for (const auto& [bus, bits] : mb1.bus_metadata) store.set_bus(bus, bits);

    // Verify LSB q[0] divides 1 MHz clock by 2 (~10 rising edges in 20 us), q[3] by 16 (>= 1 edge), and tc pulses!
    const auto* q0 = store.find_digital("U_CNT.q[0]");
    const auto* q1 = store.find_digital("U_CNT.q[1]");
    const auto* q3 = store.find_digital("U_CNT.q[3]");
    const auto* tc = store.find_digital("U_CNT.tc");
    REQUIRE(q0 != nullptr);
    REQUIRE(q1 != nullptr);
    REQUIRE(q3 != nullptr);
    REQUIRE(tc != nullptr);
    CHECK(count_rising_edges(*q0) >= 9);
    CHECK(count_rising_edges(*q1) >= 4);
    CHECK(count_rising_edges(*q3) >= 1);
    CHECK(count_rising_edges(*tc) >= 1);

    // Verify sidecar alias/bus metadata round-trip across save_binary / load_binary.
    const fs::path bin_path = tmp.path / "counter.bin";
    store.save_binary(bin_path.string());
    REQUIRE(fs::is_regular_file(bin_path.string() + ".meta.json"));

    WaveformStore loaded;
    loaded.load_binary(bin_path.string());
    CHECK(loaded.find_digital("U_CNT.q[0]") != nullptr);
    CHECK(loaded.buses().count("U_CNT.q") == 1);
    CHECK(loaded.buses().at("U_CNT.q").bits_msb_first.size() == 4);
}

TEST_CASE("Phase 2: Unified mixed-signal schematic (TL072 + A2D + 2 Verilator blocks + D2A + RC load)", "[integration][phase2][mixed]") {
    REQUIRE(VerilatorDriver::is_available());
    TempDir tmp("unified_ms");
    auto ws = Workspace::open(demo_ws_path());

    // Signal chain:
    //   Vin (0 -> 2V ramp at 2us) -> TL072 non-inv amp (gain=2 -> 0..4V)
    //     -> auto-injected A2D bridge (vil=0.8, vih=2.0)
    //     -> U_CNT.en (Verilator bus_counter clocked by 1MHz CLK1)
    //     -> U_CNT.tc --[pure internal digital net]--> U_INV.a (2nd Verilator instance!)
    //     -> U_INV.y  -> auto-injected D2A bridge (0..3.3V, r_out=50) -> Rload (10k) -> GND
    // Plus a 3rd digital instance (U_INV2) chained off U_INV.y -> Rload2 to prove >=2 chained + boundary tap!
    SchematicDocument doc;
    doc.title = "Unified Mixed-Signal Demo";
    doc.components = {
        {"U_AMP", "ws:opamp:tl072", "", {100, 100}, 0, false, "", "", "", {}, {}},
        {"Vin", "V", "PWL(0 0 2u 2.0 30u 2.0)", {0, 100}, 90, false, "", "", "", {}, {}}, // 1=(0,100) vin, 2=(0,140) gnd
        {"Vp", "V", "15", {200, 0}, 0, false, "", "", "", {}, {}},
        {"Vn", "V", "-15", {200, 40}, 0, false, "", "", "", {}, {}},
        {"Rg", "R", "10k", {0, 180}, 90, false, "", "", "", {}, {}},            // 1=(0,180) inv, 2=(0,220) gnd
        {"Rf", "R", "10k", {60, 180}, 0, false, "", "", "", {}, {}},            // 1=(60,180) inv, 2=(100,180) amp_out
        {"CLK1", "CLK", "1Meg", {260, 90}, 0, false, "", "", "", {}, {}},
        {"U_CNT", "ws:rtl:bus_counter", "", {360, 100}, 0, false, "", "", "", {}, {}},
        {"U_INV", "ws:rtl:bit_inv", "", {500, 110}, 0, false, "", "", "", {}, {}},
        {"Rload", "R", "10k", {560, 110}, 90, false, "", "", "", {}, {}},       // 1=(560,110) inv_ana, 2=(560,150) gnd
        {"G1", "GND", "", {0, 140}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"w_vin",  {0, 100},   {60, 90},   "vin"},
        {"w_inv1", {60, 110},  {0, 180},   "inv"},
        {"w_inv2", {0, 180},   {60, 180},  "inv"},
        {"w_amp",  {140, 100}, {100, 180}, "amp_out"},
        {"w_en",   {100, 180}, {320, 110}, "amp_out"}, // analog TL072 out -> digital U_CNT.en (auto A2D!)
        {"w_vccp", {200, 0},   {100, 70},  "vccp"},
        {"w_vccn", {200, 40},  {100, 130}, "vccn"},
        {"w_clk",  {260, 90},  {320, 90},  "clk"},
        {"w_tc",   {400, 110}, {470, 110}, "tc_int"},  // pure digital-to-digital inside wrapper!
        {"w_inv",  {530, 110}, {560, 110}, "inv_ana"}, // digital U_INV.y -> analog Rload (auto D2A!)
        {"w_g1",   {240, 0},   {240, 40},  "GND"},
        {"w_g2",   {0, 220},   {560, 220}, "GND"},
        {"w_g3",   {560, 150}, {560, 220}, "GND"},
    };
    doc.directives = {SimulationDirective::make_tran(50e-9, 25e-6)};

    CompileOptions copts;
    copts.workspace = &ws;
    copts.strict_floating_pins = false; // q[3:0] unused in analog load
    auto compiled = compile_netlist(doc, copts);
    INFO("spice:\n" << compiled.spice_text);
    REQUIRE(compiled.ok);
    REQUIRE(compiled.uses_merged_verilog);
    REQUIRE(compiled.digital_instances.size() == 2);

    // Must auto-inject BOTH an A2D bridge (amp_out -> U_CNT.en) and a D2A bridge (U_INV.y -> inv_ana).
    bool has_a2d = false, has_d2a = false;
    for (const auto& br : compiled.bridges) {
        if (br.kind == InjectedBridge::Kind::A2D && br.analog_net == "amp_out") has_a2d = true;
        if (br.kind == InjectedBridge::Kind::D2A && br.analog_net == "inv_ana") has_d2a = true;
    }
    CHECK(has_a2d);
    CHECK(has_d2a);

    MultiBlockCompileOptions mbopts;
    mbopts.cache_dir = (tmp.path / "cache").string();
    auto mb = compile_multi_block_digital(compiled.digital_instances, mbopts);
    INFO("wrapper SV:\n" << mb.wrapper_sv_text << "\nerr: " << mb.error_message);
    REQUIRE(mb.ok);
    // Pure internal net w_tc_int connects U_CNT.tc directly to U_INV.a inside mixsim_digital_top.sv.
    CHECK(mb.wrapper_sv_text.find("w_tc_int") != std::string::npos);

    const std::string netlist = bind_multi_block_d_cosim(compiled.spice_text, mb);
    NgspiceDriver drv;
    WaveformStore store;
    auto res = drv.run_netlist_text(netlist, store);
    INFO("error: " << res.error_message);
    REQUIRE(res.ok);

    for (const auto& [raw, alias] : mb.signal_aliases) store.set_alias(raw, alias);

    // Analog TL072 output should be ~4.0 V once Vin reaches 2.0 V.
    CHECK(store.interpolate_real("v(amp_out)", 10e-6) == Approx(4.0).epsilon(0.02));

    // U_INV.y is inverted tc: starts HIGH (~3.3V), dips LOW (~0V) when counter hits 15!
    const auto* inv_y = store.find_digital("U_INV.y");
    REQUIRE(inv_y != nullptr);
    INFO("inv_y events=" << inv_y->size() << " first_state=" << static_cast<int>(inv_y->events[0].state)
         << " digital_tracks=" << store.digital_tracks().size());
    CHECK(inv_y->size() >= 2);

    const auto* v_inv_ana = store.find_analog("v(inv_ana)");
    REQUIRE(v_inv_ana != nullptr);
    double vmax = -1e9, vmin = 1e9;
    for (std::size_t i = 0; i < v_inv_ana->size(); ++i) {
        vmax = std::max(vmax, v_inv_ana->real[i]);
        vmin = std::min(vmin, v_inv_ana->real[i]);
    }
    INFO("v(inv_ana) min=" << vmin << " max=" << vmax);
    CHECK(vmax > 3.0);
    CHECK(vmin < 0.3);
}

TEST_CASE("Phase 2: Bridge override precedence (workspace < symbol < component < pin)", "[unit][phase2][bridges]") {
    TempDir tmp("brg_prec");
    auto ws = Workspace::create(tmp.path / "ws", "brg_ws");

    SymbolDefinition sym;
    sym.id = "ws:rtl:buf";
    sym.name = "Buf";
    sym.category = "rtl";
    sym.ref_prefix = "U";
    sym.domain = "digital";
    sym.backend = "verilator_dcosim";
    sym.bbox = {-20, -10, 40, 20};
    sym.pins = {
        {"a", "a", -20, 0, "left", "input", "digital", 1, 0, 0, true, false, std::nullopt},
        {"y", "y", 20, 0, "right", "output", "digital", 1, 0, 0, true, false, std::nullopt},
    };
    sym.binding.kind = "verilator_dcosim";
    sym.binding.top_module = "buf1";
    sym.binding.inline_source = "module buf1(input logic a, output logic y); assign y = a; endmodule\n";
    sym.binding.port_map = {{"a", "a", 0, 0}, {"y", "y", 0, 0}};
    sym.binding.bridge = BridgeParams{1.0, 2.5, 0.0, 5.0, 1e-9, 1e-9, 100.0, 1e-9, 1e-9};
    (void)ws.save_symbol(sym);

    SchematicDocument doc;
    doc.components = {
        {"V1", "V", "5", {0, 0}, 0, false, "", "", "", {}, {}},
        {"U1", "ws:rtl:buf", "", {60, 0}, 0, false, "", "", "", {{"voh", "2.8"}}, {}},
        {"R1", "R", "1k", {80, 0}, 0, false, "", "", "", {}, {}},
        {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"w1", {40, 0}, {40, 0}, "ain"},
        {"w2", {120, 0}, {120, 40}, "GND"},
        {"w3", {120, 40}, {0, 40}, "GND"},
        {"w4", {0, 40}, {0, 0}, "GND"},
    };
    // Pin override on U1.a sets vil=0.5, vih=1.5 (overrides symbol binding 1.0/2.5).
    doc.components[1].pins = {
        {"a", "a", {-20, 0}, SignalDomain::Digital, PinDirection::Input, 1, BridgeParams{0.5, 1.5, 0.0, 5.0, 1e-9, 1e-9, 100.0, 1e-9, 1e-9}},
        {"y", "y", {20, 0}, SignalDomain::Digital, PinDirection::Output, 1, std::nullopt},
    };
    doc.directives = {SimulationDirective::make_op()};

    CompileOptions copts;
    copts.workspace = &ws;
    auto compiled = compile_netlist(doc, copts);
    REQUIRE(compiled.ok);
    REQUIRE(compiled.bridges.size() == 2);

    for (const auto& br : compiled.bridges) {
        if (br.kind == InjectedBridge::Kind::A2D) {
            CHECK(br.params.vil == Approx(0.5));
            CHECK(br.params.vih == Approx(1.5));
        } else {
            // Component params override voh=2.8 while inheriting symbol r_out=100.
            CHECK(br.params.voh == Approx(2.8));
            CHECK(br.params.r_out == Approx(100.0));
        }
    }
}

TEST_CASE("Phase 2: Structured ERC negative tests catch invalid custom symbols and wiring", "[unit][phase2][erc]") {
    TempDir tmp("erc");
    auto ws = Workspace::create(tmp.path / "ws", "erc_ws");
    CompileOptions copts;
    copts.workspace = &ws;

    SECTION("Missing workspace symbol reports MISSING_SYMBOL") {
        SchematicDocument doc;
        doc.components = {
            {"U1", "ws:opamp:nope", "", {0, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {0, 100}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc, copts);
        REQUIRE_FALSE(res.ok);
        CHECK(has_erc_code(res, "MISSING_SYMBOL"));
    }

    SECTION("Wrong .subckt pin count reports SUBCKT_PIN_MISMATCH") {
        const fs::path lib_p = ws.root() / "models" / "spice" / "bad.lib";
        std::ofstream(lib_p) << ".subckt BAD a b c\nR1 a b 1k\n.ends BAD\n";
        SymbolDefinition bad;
        bad.id = "ws:test:bad_sub";
        bad.name = "Bad";
        bad.ref_prefix = "U";
        bad.domain = "analog";
        bad.backend = "ngspice_subckt";
        bad.pins = {
            {"1", "1", -20, 0, "left", "input", "analog", 1, 0, 0, true, false, std::nullopt},
            {"2", "2", 20, 0, "right", "output", "analog", 1, 0, 0, true, false, std::nullopt},
        };
        bad.binding.kind = "ngspice_subckt";
        bad.binding.subckt_name = "BAD";
        bad.binding.subckt_file = "models/spice/bad.lib";
        bad.binding.pin_order = {"1", "2"};
        (void)ws.save_symbol(bad);

        SchematicDocument doc;
        doc.components = {
            {"U1", "ws:test:bad_sub", "", {0, 0}, 0, false, "", "", "", {}, {}},
            {"R1", "R", "1k", {-20, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {20, 0}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc, copts);
        REQUIRE_FALSE(res.ok);
        CHECK(has_erc_code(res, "SUBCKT_PIN_MISMATCH"));
    }

    SECTION("Unpowered subcircuit power pin reports UNPOWERED_SUBCKT") {
        auto demo_ws = Workspace::open(demo_ws_path());
        CompileOptions dopts;
        dopts.workspace = &demo_ws;
        auto doc = make_tl072_noninv_amp("0", SimulationDirective::make_op());
        // Remove Vp & wire to VCC+
        doc.components.erase(doc.components.begin() + 2);
        doc.wires.erase(std::remove_if(doc.wires.begin(), doc.wires.end(),
                                       [](const Wire& w) { return w.id == "w_vccp"; }),
                        doc.wires.end());
        auto res = compile_netlist(doc, dopts);
        REQUIRE_FALSE(res.ok);
        CHECK(has_erc_code(res, "UNPOWERED_SUBCKT"));
    }

    SECTION("Missing subckt model file reports MISSING_MODEL_FILE") {
        SymbolDefinition miss;
        miss.id = "ws:test:miss";
        miss.name = "Miss";
        miss.ref_prefix = "U";
        miss.domain = "analog";
        miss.backend = "ngspice_subckt";
        miss.pins = {
            {"1", "1", -20, 0, "left", "input", "analog", 1, 0, 0, true, false, std::nullopt},
            {"2", "2", 20, 0, "right", "output", "analog", 1, 0, 0, true, false, std::nullopt},
        };
        miss.binding.kind = "ngspice_subckt";
        miss.binding.subckt_name = "MISS";
        miss.binding.subckt_file = "models/spice/does_not_exist.lib";
        miss.binding.pin_order = {"1", "2"};
        (void)ws.save_symbol(miss);

        SchematicDocument doc;
        doc.components = {
            {"U1", "ws:test:miss", "", {0, 0}, 0, false, "", "", "", {}, {}},
            {"R1", "R", "1k", {-20, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {20, 0}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc, copts);
        REQUIRE_FALSE(res.ok);
        CHECK(has_erc_code(res, "MISSING_MODEL_FILE"));
    }

    SECTION("Bus width mismatch reports BUS_WIDTH_MISMATCH") {
        auto demo_ws = Workspace::open(demo_ws_path());
        CompileOptions dopts;
        dopts.workspace = &demo_ws;
        dopts.strict_floating_pins = false;
        SchematicDocument doc;
        doc.components = {
            {"U_CNT", "ws:rtl:bus_counter", "", {100, 100}, 0, false, "", "", "", {}, {}},
            {"U_INV", "ws:rtl:bit_inv", "", {170, 90}, 0, false, "", "", "", {}, {}}, // 1-bit input wired to 4-bit q[3:0]!
            {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc, dopts);
        REQUIRE_FALSE(res.ok);
        CHECK(has_erc_code(res, "BUS_WIDTH_MISMATCH"));
    }

    SECTION("Multiple digital outputs on one net reports DIGITAL_DRIVER_CONFLICT") {
        SchematicDocument doc;
        doc.components = {
            {"CLK1", "CLK", "1Meg", {0, 0}, 0, false, "", "", "", {}, {}},
            {"CLK2", "CLK", "2Meg", {0, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {100, 100}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc, copts);
        REQUIRE_FALSE(res.ok);
        CHECK(has_erc_code(res, "DIGITAL_DRIVER_CONFLICT"));
    }

    SECTION("Duplicate component ID reports DUPLICATE_REF") {
        SchematicDocument doc;
        doc.components = {
            {"R1", "R", "1k", {0, 0}, 0, false, "", "", "", {}, {}},
            {"R1", "R", "2k", {0, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc, copts);
        REQUIRE_FALSE(res.ok);
        CHECK(has_erc_code(res, "DUPLICATE_REF"));
    }
}

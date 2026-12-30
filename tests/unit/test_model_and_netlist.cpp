#include "core/model/schematic_document.hpp"
#include "core/netlist/connectivity.hpp"
#include "core/netlist/netlist_compiler.hpp"

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include <algorithm>

using namespace mixsim::core;
using Catch::Approx;

namespace {

Symbol make_two_pin_symbol(const std::string& id, const std::string& prefix,
                           SignalDomain domain = SignalDomain::Analog) {
    Symbol s;
    s.id = id;
    s.name = id;
    s.spice_prefix = prefix;
    s.pins = {
        {"1", "p1", {0, 0}, domain, PinDirection::Passive, 1},
        {"2", "p2", {40, 0}, domain, PinDirection::Passive, 1},
    };
    return s;
}

Symbol make_gnd_symbol() {
    Symbol s;
    s.id = "GND";
    s.name = "Ground";
    s.spice_prefix = "GND";
    s.pins = {{"1", "gnd", {0, 0}, SignalDomain::Ground, PinDirection::Passive, 1}};
    return s;
}

Symbol make_clk_symbol() {
    Symbol s;
    s.id = "CLK";
    s.name = "Digital Clock";
    s.spice_prefix = "CLK";
    s.pins = {{"out", "out", {0, 0}, SignalDomain::Digital, PinDirection::Output, 1}};
    return s;
}

bool has_diag(const CompiledNetlist& res, DiagnosticCode code,
              DiagnosticSeverity sev = DiagnosticSeverity::Error) {
    return std::any_of(res.diagnostics.begin(), res.diagnostics.end(),
        [&](const CompileDiagnostic& d) { return d.code == code && d.severity == sev; });
}

} // namespace

TEST_CASE("Step 2.1: SchematicDocument JSON serialization is byte-for-byte deterministic", "[unit][core][model]") {
    SchematicDocument doc;
    doc.title = "RC Filter";
    doc.revision = 3;
    doc.symbols = {
        make_two_pin_symbol("V", "V"),
        make_two_pin_symbol("R", "R"),
        make_two_pin_symbol("C", "C"),
        make_gnd_symbol(),
    };
    doc.components = {
        {"V1", "V", "5", {0, 0}, 90, false, "", "", "", {{"note", "supply"}}, {}},
        {"R1", "R", "1k", {0, 40}, 0, false, "", "", "", {}, {}},
        {"C1", "C", "1u", {40, 40}, 90, false, "", "", "", {}, {}},
        {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"w1", {0, 40}, {40, 40}, "out"},
    };
    doc.directives = {
        SimulationDirective::make_var("R_load", 1000.0),
        SimulationDirective::make_tran(1e-6, 5e-3),
    };
    doc.default_bridge.vil = 1.2;
    doc.default_bridge.vih = 2.8;
    doc.default_bridge.r_out = 75.0;

    const std::string json1 = doc.to_json_string();
    SchematicDocument roundtrip = SchematicDocument::from_json_string(json1);
    const std::string json2 = roundtrip.to_json_string();

    CHECK(roundtrip == doc);
    CHECK(json1 == json2);
    CHECK(roundtrip.revision == 3);
    CHECK(roundtrip.default_bridge.vil == Approx(1.2));
    CHECK(roundtrip.default_bridge.r_out == Approx(75.0));
}

TEST_CASE("Component pin_world_pos handles rotation and mirroring exactly", "[unit][core][model]") {
    Component c;
    c.position = {100, 200};
    Pin p{"1", "a", {10, 20}, SignalDomain::Analog, PinDirection::Passive, 1};

    c.rotation_deg = 0;   CHECK(c.pin_world_pos(p) == Point{110, 220});
    c.rotation_deg = 90;  CHECK(c.pin_world_pos(p) == Point{80, 210});
    c.rotation_deg = 180; CHECK(c.pin_world_pos(p) == Point{90, 180});
    c.rotation_deg = 270; CHECK(c.pin_world_pos(p) == Point{120, 190});
    c.rotation_deg = 0;
    c.mirrored = true;    CHECK(c.pin_world_pos(p) == Point{90, 220});
}

TEST_CASE("Step 2.2: Union-Find extracts nets with T-junctions, overlaps, crossings, and strict GND", "[unit][core][connectivity]") {
    SchematicDocument doc;
    doc.symbols = {make_two_pin_symbol("R", "R"), make_gnd_symbol()};
    doc.components = {
        {"R1", "R", "1k", {0, 0}, 0, false, "", "", "", {}, {}},   // p1=(0,0), p2=(40,0)
        {"R2", "R", "1k", {60, 0}, 0, false, "", "", "", {}, {}},  // p1=(60,0), p2=(100,0)
        {"R3", "R", "1k", {40, 20}, 90, false, "", "", "", {}, {}},// p1=(40,20), p2=(40,60)
        {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        // Horizontal wire connecting R1.p2 (40,0) to R2.p1 (60,0), collinearly overlapping w2
        {"w1", {40, 0}, {55, 0}, ""},
        {"w2", {50, 0}, {60, 0}, "mid"},
        // Perpendicular crossing wire through (50, 0) — wait, (50,0) IS an endpoint of w2 so make it cross at (45,0)!
        // Vertical wire from (45, -10) to (45, 20) crosses w1 at (45,0) with NO shared endpoint -> separate net!
        {"w_cross", {45, -10}, {45, 20}, ""},
        // Mid-segment T-junction: horizontal wire hits w_cross? No, connect R3.p1=(40,20) to w_gnd label "GND"
        {"w_t1", {40, 20}, {40, 20}, "gnd"},
        // Second ground wire using label "0" connects R2.p2 (100,0) strictly to net "0"
        {"w_gnd2", {100, 0}, {100, 40}, "0"},
        // T-junction tying R3.p2 (40,60) to midpoint of a vertical ground bus at (40, 60)
        {"w_bus", {40, 40}, {40, 80}, "0"},
    };

    auto conn = extract_connectivity(doc);
    REQUIRE(conn.has_ground);
    CHECK(conn.pin_to_net.at({"R1", "1"}) == "0");
    CHECK(conn.pin_to_net.at({"R2", "2"}) == "0");
    CHECK(conn.pin_to_net.at({"R3", "1"}) == "0");
    CHECK(conn.pin_to_net.at({"R3", "2"}) == "0");
    CHECK(conn.pin_to_net.at({"R1", "2"}) == "mid");
    CHECK(conn.pin_to_net.at({"R2", "1"}) == "mid");

    // Verify w_cross stayed strictly separate from "mid".
    bool saw_separate_cross_net = false;
    for (const auto& n : conn.nets) {
        if (n.name != "0" && n.name != "mid") saw_separate_cross_net = true;
    }
    CHECK(saw_separate_cross_net);
}

TEST_CASE("parse_spice_number handles SPICE suffixes and MHz vs mHz", "[unit][core][netlist]") {
    CHECK(*parse_spice_number("1k") == Approx(1e3));
    CHECK(*parse_spice_number("47u") == Approx(47e-6));
    CHECK(*parse_spice_number("10n") == Approx(10e-9));
    CHECK(*parse_spice_number("100p") == Approx(100e-12));
    CHECK(*parse_spice_number("10f") == Approx(10e-15));
    CHECK(*parse_spice_number("10fF") == Approx(10e-15));
    CHECK(*parse_spice_number("2farad") == Approx(2.0));
    CHECK(*parse_spice_number("1Meg") == Approx(1e6));
    CHECK(*parse_spice_number("10MHz") == Approx(10e6));
    CHECK(*parse_spice_number("10mHz") == Approx(10e-3));
    CHECK(*parse_spice_number("2m") == Approx(2e-3));
    CHECK(*parse_spice_number("3.3V") == Approx(3.3));
    CHECK_FALSE(parse_spice_number("not_a_num").has_value());
}

TEST_CASE("NET-01: Floating pin detection reports exact ComponentID and PinID", "[unit][core][NET-01]") {
    SchematicDocument doc;
    doc.symbols = {make_two_pin_symbol("V", "V"), make_two_pin_symbol("R", "R"), make_gnd_symbol()};
    doc.components = {
        {"V1", "V", "5", {0, 0}, 0, false, "", "", "", {}, {}},   // p1=(0,0) GND, p2=(40,0)
        {"R1", "R", "1k", {40, 0}, 0, false, "", "", "", {}, {}}, // p1=(40,0), p2=(80,0) FLOATING!
        {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
    };
    doc.directives = {SimulationDirective::make_op()};

    auto res = compile_netlist(doc);
    REQUIRE_FALSE(res.ok);
    CHECK(res.spice_text.empty());
    REQUIRE(has_diag(res, DiagnosticCode::FloatingPin));

    auto it = std::find_if(res.diagnostics.begin(), res.diagnostics.end(),
        [](const CompileDiagnostic& d) { return d.code == DiagnosticCode::FloatingPin; });
    REQUIRE(it != res.diagnostics.end());
    CHECK(it->component_id == "R1");
    CHECK(it->pin_id == "2");
}

TEST_CASE("NET-03: Missing ground and short-circuit validation fail before simulation", "[unit][core][NET-03]") {
    SECTION("Missing GND reference") {
        SchematicDocument doc;
        doc.symbols = {make_two_pin_symbol("V", "V"), make_two_pin_symbol("R", "R")};
        doc.components = {
            {"V1", "V", "5", {0, 0}, 0, false, "", "", "", {}, {}},
            {"R1", "R", "1k", {0, 0}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc);
        REQUIRE_FALSE(res.ok);
        CHECK(has_diag(res, DiagnosticCode::MissingGround));
    }

    SECTION("Voltage source shorted across same net") {
        SchematicDocument doc;
        doc.symbols = {make_two_pin_symbol("V", "V"), make_gnd_symbol()};
        doc.components = {
            {"V1", "V", "5", {0, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
        };
        doc.wires = {{"w_short", {0, 0}, {40, 0}, ""}};
        auto res = compile_netlist(doc);
        REQUIRE_FALSE(res.ok);
        CHECK(has_diag(res, DiagnosticCode::ShortCircuit));
    }

    SECTION("Parallel ideal voltage sources") {
        SchematicDocument doc;
        doc.symbols = {make_two_pin_symbol("V", "V"), make_gnd_symbol()};
        doc.components = {
            {"V1", "V", "5", {0, 0}, 0, false, "", "", "", {}, {}},
            {"V2", "V", "3.3", {0, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc);
        REQUIRE_FALSE(res.ok);
        CHECK(has_diag(res, DiagnosticCode::ShortCircuit));
    }

    SECTION("Two digital outputs driving same net") {
        SchematicDocument doc;
        doc.symbols = {make_clk_symbol(), make_gnd_symbol()};
        doc.components = {
            {"CLK1", "CLK", "1Meg", {0, 0}, 0, false, "", "", "", {}, {}},
            {"CLK2", "CLK", "2Meg", {0, 0}, 0, false, "", "", "", {}, {}},
            {"G1", "GND", "", {100, 100}, 0, false, "", "", "", {}, {}},
        };
        auto res = compile_netlist(doc);
        REQUIRE_FALSE(res.ok);
        CHECK(has_diag(res, DiagnosticCode::ShortCircuit));
    }
}

TEST_CASE("Step 2.3 & 2.4: Smart Bridge Injector and automatic tmax calculation", "[unit][core][bridges]") {
    SchematicDocument doc;
    doc.title = "Mixed Signal Auto Bridge";
    Symbol cmp_sym;
    cmp_sym.id = "CMP";
    cmp_sym.spice_prefix = "VERILOG";
    cmp_sym.pins = {
        {"in", "in", {0, 0}, SignalDomain::Digital, PinDirection::Input, 1},
        {"out", "out", {40, 0}, SignalDomain::Digital, PinDirection::Output, 1},
    };
    doc.symbols = {
        make_two_pin_symbol("V", "V"),
        make_two_pin_symbol("R", "R"),
        make_clk_symbol(),
        cmp_sym,
        make_gnd_symbol(),
    };
    doc.default_bridge = {1.5, 3.0, 0.1, 3.3, 2e-9, 3e-9, 50.0, 1e-9, 2e-9};

    doc.components = {
        {"V1", "V", "5", {0, 0}, 0, false, "", "", "", {}, {}},             // (0,0)=GND, (40,0)=analog_in
        {"U1", "CMP", "", {40, 0}, 0, false, "", "", "ctrl.v", {}, {}},    // in=(40,0) A2D, out=(80,0) D2A
        {"R1", "R", "1k", {80, 0}, 0, false, "", "", "", {}, {}},          // (80,0)=analog_out, (120,0)=GND
        {"CLK1", "CLK", "10Meg", {200, 0}, 0, false, "", "", "", {}, {}},  // standalone clock? tie to R2 for non-floating
        {"R2", "R", "10k", {200, 0}, 0, false, "", "", "", {}, {}},        // (200,0)=clk_net, (240,0)=GND
        {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {
        {"wg1", {120, 0}, {240, 0}, "GND"},
        {"wa1", {40, 0}, {40, 0}, "ain"},
        {"wa2", {80, 0}, {80, 0}, "aout"},
    };
    doc.directives = {
        SimulationDirective::make_tran(100e-9, 10e-6),
    };

    auto res = compile_netlist(doc);
    REQUIRE(res.ok);

    // 10 MHz clock -> tmax <= 1 / (10 * 10e6) = 10 ns.
    CHECK(res.max_digital_clock_hz == Approx(10e6));
    CHECK(res.computed_tmax == Approx(10e-9));
    CHECK(res.spice_text.find(".tran 1e-07 1e-05 0 1e-08") != std::string::npos);

    // Expect 1 A2D bridge (ain -> U1.in) and 2 D2A bridges (U1.out -> aout, CLK1.out -> R2.1).
    int n_a2d = 0, n_d2a = 0;
    for (const auto& br : res.bridges) {
        if (br.kind == InjectedBridge::Kind::A2D) ++n_a2d;
        else ++n_d2a;
    }
    CHECK(n_a2d == 1);
    CHECK(n_d2a == 2);
    CHECK(res.spice_text.find("adc_bridge(in_low=1.5 in_high=3 rise_delay=1e-09 fall_delay=2e-09)") != std::string::npos);
    CHECK(res.spice_text.find("dac_bridge(out_low=0.1 out_high=3.3 t_rise=2e-09 t_fall=3e-09)") != std::string::npos);
    CHECK(res.spice_text.find("Rbrg_d2a_") != std::string::npos);
}

TEST_CASE("Semiconductor missing model validation and built-in default model cards", "[unit][core][netlist]") {
    SchematicDocument doc;
    doc.title = "Diode Model Check";
    doc.symbols = {
        make_two_pin_symbol("V", "V"),
        make_two_pin_symbol("D", "D"),
        make_two_pin_symbol("R", "R"),
        make_gnd_symbol(),
    };
    doc.components = {
        {"V1", "V", "5", {0, 0}, 0, false, "", "", "", {}, {}},
        {"D1", "D", "", {40, 0}, 0, false, "", "", "", {}, {}},
        {"R1", "R", "1k", {80, 0}, 0, false, "", "", "", {}, {}},
        {"G1", "GND", "", {0, 0}, 0, false, "", "", "", {}, {}},
    };
    doc.wires = {{"wg", {120, 0}, {120, 40}, "GND"}};
    doc.directives = {SimulationDirective::make_op()};

    auto missing = compile_netlist(doc);
    REQUIRE_FALSE(missing.ok);
    REQUIRE(has_diag(missing, DiagnosticCode::MissingModel));
    auto it = std::find_if(missing.diagnostics.begin(), missing.diagnostics.end(),
        [](const CompileDiagnostic& d) { return d.code == DiagnosticCode::MissingModel; });
    REQUIRE(it != missing.diagnostics.end());
    CHECK(it->component_id == "D1");

    // Setting a built-in model name auto-emits the standard .model card.
    doc.components[1].model_name = "1N4148";
    auto ok_res = compile_netlist(doc);
    REQUIRE(ok_res.ok);
    CHECK(ok_res.spice_text.find(".model 1N4148 D(") != std::string::npos);
}

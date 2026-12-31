#include "cli/tool_dispatch.hpp"
#include "core/model/symbol_definition.hpp"
#include "core/netlist/spice_model_parser.hpp"
#include "core/workspace/workspace.hpp"
#include "sim/verilator_driver/verilator_driver.hpp"
#include "sim/verilator_driver/verilog_inspector.hpp"

#include <catch2/catch_test_macros.hpp>
#include <catch2/matchers/catch_matchers_string.hpp>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <filesystem>
#include <fstream>

using namespace mixsim::core;
using namespace mixsim::sim;
using namespace mixsim::cli;

namespace {

namespace fs = std::filesystem;

struct TempDir {
    fs::path path;
    explicit TempDir(const std::string& tag) {
        static std::atomic<uint64_t> counter{0};
        const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
        path = fs::temp_directory_path() /
            ("mixsim_p1_" + tag + "_" + std::to_string(now) + "_" + std::to_string(++counter));
        fs::create_directories(path);
    }
    ~TempDir() {
        std::error_code ec;
        fs::remove_all(path, ec);
    }
};

SymbolDefinition make_tl072_symbol(const std::string& subckt_file = "models/spice/tl072.lib") {
    SymbolDefinition s;
    s.id = "ws:opamp:tl072";
    s.name = "TL072 Op-Amp";
    s.category = "opamp";
    s.ref_prefix = "U";
    s.domain = "analog";
    s.backend = "ngspice_subckt";
    s.bbox = {-40, -30, 80, 60};
    SymbolPrimitive tri;
    tri.type = "polygon";
    tri.points = {{-30, -30}, {-30, 30}, {30, 0}};
    tri.stroke_width = 2.0;
    s.primitives = {tri};
    auto pin = [](const std::string& id, const std::string& name, int x, int y,
                  const std::string& orient, const std::string& dir) {
        SymbolPin p;
        p.id = id; p.name = name; p.x = x; p.y = y;
        p.orientation = orient; p.direction = dir; p.domain = "analog";
        return p;
    };
    s.pins = {
        pin("IN+", "+", -40, -10, "left", "input"),
        pin("IN-", "-", -40, 10, "left", "input"),
        pin("VCC+", "V+", 0, -30, "top", "power"),
        pin("VCC-", "V-", 0, 30, "bottom", "power"),
        pin("OUT", "OUT", 40, 0, "right", "output"),
    };
    s.binding.kind = "ngspice_subckt";
    s.binding.subckt_name = "TL072";
    s.binding.subckt_file = subckt_file;
    s.binding.pin_order = {"IN+", "IN-", "VCC+", "VCC-", "OUT"};
    return s;
}

bool has_code(const std::vector<ToolDiagnostic>& diags, const std::string& code) {
    return std::any_of(diags.begin(), diags.end(), [&](const auto& d) { return d.code == code; });
}

void write_file(const fs::path& p, const std::string& content) {
    fs::create_directories(p.parent_path());
    std::ofstream out(p, std::ios::binary);
    out << content;
}

} // namespace

TEST_CASE("Workspace v2 create, open, update, atomic write, and validate", "[phase1][workspace]") {
    TempDir tmp("ws_v2");
    const fs::path root = tmp.path / "proj";

    auto ws = Workspace::create(root, "demo_proj");
    CHECK(fs::is_regular_file(root / "workspace.json"));
    CHECK_FALSE(ws.is_legacy());
    CHECK(fs::is_directory(root / "symbols"));
    CHECK(fs::is_directory(root / "models" / "spice"));
    CHECK(fs::is_directory(root / "models" / "verilog"));
    CHECK(fs::is_directory(root / "schematics"));
    CHECK(fs::is_directory(root / "runs"));

    ws.config_mut().default_sim.preset = "gear";
    ws.config_mut().default_bridge.voh = 5.0;
    ws.save();

    auto reopened = Workspace::open(root);
    CHECK(reopened.config().schema_version == 2);
    CHECK(reopened.config().name == "demo_proj");
    CHECK(reopened.config().default_sim.preset == "gear");
    CHECK(reopened.config().default_bridge.voh == 5.0);
    CHECK(reopened.validate().empty());

    // Saving a symbol whose model file is missing flags MISSING_MODEL_FILE in validate().
    auto sym = make_tl072_symbol();
    const auto saved_sym = reopened.save_symbol(sym);
    CHECK(fs::is_regular_file(saved_sym));
    CHECK(has_code(reopened.validate(), "MISSING_MODEL_FILE"));

    // Importing the SPICE file resolves the validation error.
    const fs::path src_lib = tmp.path / "tl072.lib";
    write_file(src_lib, ".subckt TL072 inp inn vcc vee out\nR1 inp inn 1e12\n.ends TL072\n");
    auto imported = reopened.import_model_file(src_lib, "spice");
    CHECK(reopened.to_relative_posix(imported) == "models/spice/tl072.lib");
    CHECK(reopened.validate().empty());

    auto loaded = reopened.get_symbol("ws:opamp:tl072");
    REQUIRE(loaded.has_value());
    CHECK(*loaded == sym);

    CHECK(reopened.delete_symbol("ws:opamp:tl072"));
    CHECK_FALSE(reopened.get_symbol("ws:opamp:tl072").has_value());
}

TEST_CASE("Workspace loads legacy mixsim_workspace.json v1 transparently", "[phase1][workspace]") {
    TempDir tmp("ws_v1");
    write_file(tmp.path / "mixsim_workspace.json", R"({
        "version": 1,
        "name": "legacy_proj",
        "active_schematic": "schematics/main.json",
        "open_schematics": ["schematics/main.json"]
    })");
    write_file(tmp.path / "rtl" / "cnt.v", "module cnt(input logic clk, output logic q); endmodule\n");
    write_file(tmp.path / "sim" / "main.bin", "data");

    auto ws = Workspace::open(tmp.path);
    CHECK(ws.is_legacy());
    CHECK(ws.config().name == "legacy_proj");
    auto assets = ws.list_assets();
    CHECK(std::find(assets.verilog_models.begin(), assets.verilog_models.end(), "rtl/cnt.v") != assets.verilog_models.end());
    CHECK(std::find(assets.runs.begin(), assets.runs.end(), "sim/main.bin") != assets.runs.end());
}

TEST_CASE("Workspace rejects path traversal attempts", "[phase1][security]") {
    TempDir tmp("ws_sec");
    auto ws = Workspace::create(tmp.path / "ws", "sec");
    REQUIRE_THROWS_WITH(ws.resolve_confined_path("../escape.lib"), Catch::Matchers::ContainsSubstring("PATH_TRAVERSAL"));
    REQUIRE_THROWS_WITH(ws.resolve_confined_path("models/../../escape.lib"), Catch::Matchers::ContainsSubstring("PATH_TRAVERSAL"));
    REQUIRE_THROWS_WITH(ws.resolve_confined_path(tmp.path.string() + "/outside.lib"), Catch::Matchers::ContainsSubstring("PATH_TRAVERSAL"));

    const fs::path src = tmp.path / "ok.lib";
    write_file(src, ".model D1 D\n");
    REQUIRE_THROWS_WITH(ws.import_model_file(src, "spice", "../evil.lib"), Catch::Matchers::ContainsSubstring("PATH_TRAVERSAL"));
}

TEST_CASE("SymbolDefinition JSON round-trip, validation, and built-in alias resolution", "[phase1][symbol]") {
    auto sym = make_tl072_symbol();
    CHECK(validate_symbol(sym).empty());
    const std::string j1 = sym.to_json_string();
    auto rt = SymbolDefinition::from_json_string(j1);
    CHECK(rt == sym);
    CHECK(rt.to_json_string() == j1);

    // Built-in registry and legacy alias resolution.
    CHECK(resolve_builtin_alias("R") == "builtin:passive:R");
    CHECK(resolve_builtin_alias("GND") == "builtin:power:GND");
    CHECK(resolve_builtin_alias("VERILOG") == "builtin:digital:VERILOG");
    CHECK(resolve_builtin_alias("ws:opamp:tl072") == "ws:opamp:tl072");
    REQUIRE(find_builtin_symbol("CLK") != nullptr);
    CHECK(find_builtin_symbol("CLK")->domain == "digital");

    // Validation catches pin mismatch, path traversal, bad identifier, invalid bridge.
    SymbolDefinition bad = sym;
    bad.binding.pin_order.pop_back();
    bad.binding.subckt_file = "../evil.lib";
    bad.ref_prefix = "1bad;";
    bad.pins[0].bridge = BridgeParams{2.5, 1.0, 3.3, 0.0, -1.0, 1e-9, -5.0, 0.0, 0.0};
    auto diags = validate_symbol(bad);
    CHECK(has_code(diags, "SUBCKT_PIN_MISMATCH"));
    CHECK(has_code(diags, "PATH_TRAVERSAL"));
    CHECK(has_code(diags, "INVALID_SCHEMA"));
    CHECK(has_code(diags, "INVALID_BRIDGE_CONFIG"));
}

TEST_CASE("SPICE parser handles continuations, params, nested subckt, and validates pin order", "[phase1][spice]") {
    const std::string lib_text = R"(
* Example SPICE library
.include "common.inc"
.lib "corner.lib" tt
.model DMOD D(IS=1e-14 N=1.0)
.subckt TL072 INP INN VCC
+ VEE OUT params: GAIN=200k GBW=3Meg ; inline comment
  .subckt INNER a b
    Rint a b 1k
  .ends INNER
  Xin INP INN INNER
  Eout OUT 0 INP INN {GAIN}
.ends TL072
)";
    auto info = parse_spice_library(lib_text);
    REQUIRE(info.includes.size() == 1);
    CHECK(info.includes[0] == "common.inc");
    REQUIRE(info.libs.size() == 1);
    REQUIRE(info.models.size() == 1);
    CHECK(info.models[0].name == "DMOD");
    CHECK(info.models[0].type == "D");

    auto it = std::find_if(info.subckts.begin(), info.subckts.end(),
                           [](const auto& s) { return s.name == "TL072"; });
    REQUIRE(it != info.subckts.end());
    CHECK(it->has_nested_subckt);
    REQUIRE(it->ports == std::vector<std::string>{"INP", "INN", "VCC", "VEE", "OUT"});
    CHECK(it->default_params.at("GAIN") == "200k");
    CHECK(it->default_params.at("GBW") == "3Meg");

    auto sym = make_tl072_symbol();
    CHECK(validate_subckt_binding(*it, sym.pins, sym.binding.pin_order, sym.id).empty());

    auto mismatch = validate_subckt_binding(*it, sym.pins, {"IN+", "IN-", "IN+", "VCC-"}, sym.id);
    CHECK(has_code(mismatch, "SUBCKT_PIN_MISMATCH"));
}

TEST_CASE("Verilog inspector extracts ports, bus widths, inout, and GPARAM via --json-only", "[phase1][verilator]") {
    REQUIRE(VerilatorDriver::is_available());
    TempDir tmp("vl_insp");
    const fs::path sv = tmp.path / "bus_cnt.sv";
    write_file(sv, R"(
module bus_cnt #(parameter int WIDTH = 4, parameter int MAX_VAL = 9) (
    input  logic clk,
    input  logic [WIDTH-1:0] load_val,
    output logic [3:0] q,
    inout  wire  [1:0] io_bus
);
    always_ff @(posedge clk) begin
        if (q == MAX_VAL[3:0]) q <= '0;
        else q <= q + 1'b1;
    end
endmodule
)");
    auto res = inspect_verilog_module({sv.string()});
    REQUIRE(res.ok);
    CHECK_FALSE(res.used_fallback);
    CHECK(res.top_module == "bus_cnt");
    REQUIRE(res.params.size() == 2);
    CHECK(res.params[0].name == "WIDTH");
    CHECK(res.params[1].name == "MAX_VAL");
    REQUIRE(res.ports.size() == 4);

    auto find_port = [&](const std::string& name) -> const VerilogPort* {
        for (const auto& p : res.ports) if (p.name == name) return &p;
        return nullptr;
    };
    REQUIRE(find_port("clk") != nullptr);
    CHECK(find_port("clk")->bit_count() == 1);
    REQUIRE(find_port("q") != nullptr);
    CHECK(find_port("q")->msb == 3);
    CHECK(find_port("q")->lsb == 0);
    CHECK(find_port("q")->direction == VerilogPort::Direction::Output);
    REQUIRE(find_port("io_bus") != nullptr);
    CHECK(find_port("io_bus")->bit_count() == 2);
    CHECK(find_port("io_bus")->direction == VerilogPort::Direction::Inout);

    // Validate binding detects bit-width and missing port mismatches.
    SymbolPin bad_q{"q", "q", 40, 0, "right", "output", "digital", 2, 1, 0, true, false, std::nullopt};
    auto vdiags = validate_verilog_binding(res, {bad_q}, {{"q", "q", 1, 0}}, "ws:rtl:bus_cnt");
    CHECK(has_code(vdiags, "VERILOG_PORT_MISMATCH"));

    // Also inspect examples/clk_div.v
    const fs::path clk_div = fs::path(MIXSIM_SOURCE_DIR) / "examples" / "clk_div.v";
    auto cd = inspect_verilog_module({clk_div.string()});
    REQUIRE(cd.ok);
    CHECK(cd.top_module == "clk_div");
    CHECK(cd.ports.size() == 2);

    // VerilatorDriver rejects unsafe module names.
    VerilatorDriver drv;
    VerilatorCompileOptions opts;
    opts.module_name = "bad;name";
    REQUIRE_THROWS(drv.compile(clk_div.string(), opts));
}

TEST_CASE("Tool dispatcher covers Phase 1 tools with standard envelope", "[phase1][cli]") {
    TempDir tmp("tools");
    const fs::path ws_root = tmp.path / "ws";

    auto list_env = dispatch_tool("tools.list");
    CHECK(list_env["ok"] == true);
    CHECK(list_env["data"]["tools"].size() >= 15);

    auto c_env = dispatch_tool("workspace.create", {{"path", ws_root.string()}, {"name", "ai_ws"}});
    REQUIRE(c_env["ok"] == true);

    auto s_env = dispatch_tool("symbol.create", {{"symbol", make_tl072_symbol().to_json()}}, ws_root.string());
    REQUIRE(s_env["ok"] == true);

    auto v_fail = dispatch_tool("workspace.validate", {}, ws_root.string());
    CHECK(v_fail["ok"] == false);
    CHECK(v_fail["errors"].size() >= 1);

    const fs::path lib_src = tmp.path / "tl072.lib";
    write_file(lib_src, ".subckt TL072 inp inn vcc vee out\n.ends TL072\n");
    auto imp = dispatch_tool("model.import_spice", {{"src", lib_src.string()}}, ws_root.string());
    REQUIRE(imp["ok"] == true);

    auto insp = dispatch_tool("model.inspect_spice_subckt", {{"file", "models/spice/tl072.lib"}}, ws_root.string());
    REQUIRE(insp["ok"] == true);
    CHECK(insp["data"]["subckts"][0]["name"] == "TL072");

    auto v_ok = dispatch_tool("workspace.validate", {}, ws_root.string());
    CHECK(v_ok["ok"] == true);

    auto trav = dispatch_tool("model.inspect_spice_subckt", {{"file", "../outside.lib"}}, ws_root.string());
    CHECK(trav["ok"] == false);
    CHECK(trav["errors"][0]["code"] == "PATH_TRAVERSAL");

    auto unk = dispatch_tool("does.not.exist");
    CHECK(unk["ok"] == false);
    CHECK(unk["errors"][0]["code"] == "UNKNOWN_COMMAND");
}

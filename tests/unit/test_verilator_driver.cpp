#include "sim/ngspice_driver/ngspice_driver.hpp"
#include "sim/verilator_driver/verilator_driver.hpp"

#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>

#include <filesystem>

using namespace mixsim::sim;

TEST_CASE("VerilatorDriver parses scalar, bus, and inout ports", "[verilator]") {
    const std::string header = R"(
        VL_IN8(&clk,0,0);
        VL_IN16(&data_in,11,0);
        VL_OUT8(&q,0,0);
        VL_OUT(&bus_out,31,0);
        VL_INOUT8(&io_pin,0,0);
    )";

    auto ports = VerilatorDriver::parse_ports(header);
    REQUIRE(ports.size() == 5);

    CHECK(ports[0].direction == VerilogPort::Direction::Input);
    CHECK(ports[0].name == "clk");
    CHECK(ports[0].bit_count() == 1);

    CHECK(ports[1].direction == VerilogPort::Direction::Input);
    CHECK(ports[1].name == "data_in");
    CHECK(ports[1].width_bits == 16);
    CHECK(ports[1].bit_count() == 12);

    CHECK(ports[2].direction == VerilogPort::Direction::Output);
    CHECK(ports[2].name == "q");

    CHECK(ports[3].direction == VerilogPort::Direction::Output);
    CHECK(ports[3].name == "bus_out");
    CHECK(ports[3].width_bits == 32);
    CHECK(ports[3].bit_count() == 32);

    CHECK(ports[4].direction == VerilogPort::Direction::Inout);
    CHECK(ports[4].name == "io_pin");
}

TEST_CASE("VerilatorDriver binds d_cosim path placeholder", "[verilator]") {
    CompiledVerilogModule mod;
    mod.module_name = "clk_div";
    mod.d_cosim_path = "D:/tmp/clk_div.dll";

    const std::string net = ".model dut d_cosim simulation=\"__VERILOG__\"\n";
    CHECK(VerilatorDriver::bind_d_cosim_path(net, mod) ==
          ".model dut d_cosim simulation=\"D:/tmp/clk_div.dll\"\n");

    const std::string net2 = ".model dut d_cosim simulation=\"./clk_div\"\n";
    CHECK(VerilatorDriver::bind_d_cosim_path(net2, mod) ==
          ".model dut d_cosim simulation=\"D:/tmp/clk_div.dll\"\n");
}

TEST_CASE("NgspiceDriver effective_tmax enforces Tclk/10 ceiling", "[ngspice]") {
    CHECK(NgspiceDriver::effective_tmax(1e-6, 1e6) == Catch::Approx(1e-7));
    CHECK(NgspiceDriver::effective_tmax(1e-8, 1e6) == Catch::Approx(1e-8));
    CHECK(NgspiceDriver::effective_tmax(0.0, 10e6) == Catch::Approx(1e-8));
    CHECK(NgspiceDriver::effective_tmax(1e-6, 0.0) == Catch::Approx(1e-6));
}

TEST_CASE("NgspiceDriver translates common errors into actionable hints", "[ngspice]") {
    auto msg = NgspiceDriver::translate_error("doAnalyses: TRAN:  Timestep too small");
    CHECK(msg.find("gear") != std::string::npos);

    auto sing = NgspiceDriver::translate_error("Warning: singular matrix: check node n1");
    CHECK(sing.find("floating") != std::string::npos);
}

TEST_CASE("VerilatorDriver compiles examples/clk_div.v to a shared library", "[verilator]") {
    REQUIRE(VerilatorDriver::is_available());
    const auto verilog = std::filesystem::path(MIXSIM_SOURCE_DIR) / "examples" / "clk_div.v";
    const auto out_dir = std::filesystem::temp_directory_path() / "mixsim_unit_clk_div";
    std::filesystem::remove_all(out_dir);

    VerilatorDriver drv;
    VerilatorCompileOptions opts;
    opts.out_dir = out_dir.string();
    auto mod = drv.compile(verilog.string(), opts);

    CHECK(mod.module_name == "clk_div");
    CHECK(std::filesystem::exists(mod.library_path));
    REQUIRE(mod.inputs.size() == 1);
    CHECK(mod.inputs[0].name == "clk");
    REQUIRE(mod.outputs.size() == 1);
    CHECK(mod.outputs[0].name == "q");
    CHECK_FALSE(mod.has_timing);
}

#include "core.hpp"
#include "engines.hpp"

#include <cassert>
#include <cmath>

int main() {
    using namespace mixsim;

    BridgeConfig cfg;
    assert(a2d(0.2, cfg) == Logic::Low);
    assert(a2d(1.4, cfg) == Logic::X);
    assert(a2d(2.8, cfg) == Logic::High);

    assert(std::fabs(d2a(Logic::Low, cfg) - cfg.vol) < 1e-9);
    assert(std::fabs(d2a(Logic::High, cfg) - cfg.voh) < 1e-9);

    auto net = parse_netlist(
        "* comment line\n"
        "\n"
        "R1 in out 1k\n"
        "C1 out 0 10n\n"
        ".tran 1n 100u\n"
    );
    assert(net.components.size() == 2);
    assert(net.components[0].name == "R1");
    assert(net.components[0].nodes.size() == 2);
    assert(net.components[0].value == "1k");
    assert(net.directives.size() == 1);

    assert(std::fabs(effective_tmax(1e-6, 1e6) - 1e-7) < 1e-12);
    assert(std::fabs(effective_tmax(1e-8, 1e6) - 1e-8) < 1e-12);
    assert(std::fabs(effective_tmax(1e-6, 0.0) - 1e-6) < 1e-12);

    auto ng = find_ngspice_exe();
    auto vl = find_verilator_exe();
    assert(build_ngspice_command("a.cir") == ng + " -b \"a.cir\"");
    assert(build_ngspice_command("a.cir", "a.raw") == ng + " -b \"a.cir\" -r \"a.raw\"");
    assert(build_verilator_command("top.v", "obj") ==
           vl + " --cc -Mdir \"obj\" \"top.v\"");
    return 0;
}

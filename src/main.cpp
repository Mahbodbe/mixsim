#include "core.hpp"
#include "engines.hpp"

#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

int main(int argc, char** argv) {
    if (argc >= 3 && std::string(argv[1]) == "--ngspice") {
        std::string raw_out = (argc >= 4) ? argv[3] : "";
        auto res = mixsim::run_ngspice(argv[2], raw_out);
        std::cout << "$ " << res.command << "\n" << res.output;
        if (res.output.empty() || res.output.back() != '\n') std::cout << "\n";
        return res.exit_code;
    }

    if (argc >= 3 && std::string(argv[1]) == "--verilator") {
        std::string out_dir = (argc >= 4) ? argv[3] : "obj_dir";
        auto res = mixsim::run_verilator(argv[2], out_dir);
        std::cout << "$ " << res.command << "\n" << res.output;
        if (res.output.empty() || res.output.back() != '\n') std::cout << "\n";
        return res.exit_code;
    }

    std::string input;
    if (argc >= 2) {
        std::ifstream f(argv[1]);
        if (!f) {
            std::cerr << "Error: cannot open " << argv[1] << "\n";
            return 1;
        }
        std::ostringstream ss;
        ss << f.rdbuf();
        input = ss.str();
    } else {
        input = "* demo\nR1 n1 out 1k\nC1 out 0 10n\n.tran 1u 1m\n";
    }

    auto net = mixsim::parse_netlist(input);
    std::cout << "mixsim CLI core\n"
              << "  components: " << net.components.size() << "\n"
              << "  directives: " << net.directives.size() << "\n"
              << "  ngspice:    " << (mixsim::tool_on_path("ngspice") ? "found" : "missing") << "\n"
              << "  verilator:  " << (mixsim::tool_on_path("verilator") ? "found" : "missing") << "\n"
              << "  tmax(1MHz): " << mixsim::effective_tmax(1e-6, 1e6) << " s\n";
    return 0;
}

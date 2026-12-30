#pragma once

#include <array>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <string>

namespace mixsim {

struct RunResult {
    int exit_code = -1;
    std::string command;
    std::string output;
};

inline bool tool_on_path(const char* name) {
#ifdef _WIN32
    std::string cmd = std::string("where ") + name + " >NUL 2>&1";
#else
    std::string cmd = std::string("command -v ") + name + " >/dev/null 2>&1";
#endif
    return std::system(cmd.c_str()) == 0;
}

inline std::string quote_arg(const std::string& arg) {
    return "\"" + arg + "\"";
}

inline std::string find_ngspice_exe() {
#ifdef _WIN32
    if (tool_on_path("ngspice_con")) return "ngspice_con";
#endif
    return "ngspice";
}

inline std::string find_verilator_exe() {
#ifdef _WIN32
    if (tool_on_path("verilator_bin")) return "verilator_bin";
#endif
    return "verilator";
}

inline std::string build_ngspice_command(const std::string& netlist_path,
                                         const std::string& raw_out = "") {
    std::string cmd = find_ngspice_exe() + " -b " + quote_arg(netlist_path);
    if (!raw_out.empty()) cmd += " -r " + quote_arg(raw_out);
    return cmd;
}

inline std::string build_verilator_command(const std::string& verilog_path,
                                           const std::string& out_dir = "obj_dir") {
    return find_verilator_exe() + " --cc -Mdir " + quote_arg(out_dir) + " " + quote_arg(verilog_path);
}

inline RunResult exec_command(const std::string& cmd) {
    RunResult res;
    res.command = cmd;
    std::string full = cmd + " 2>&1";
#ifdef _WIN32
    FILE* pipe = _popen(full.c_str(), "r");
#else
    FILE* pipe = popen(full.c_str(), "r");
#endif
    if (!pipe) {
        res.output = "Failed to spawn process.";
        return res;
    }
    std::array<char, 4096> buf{};
    while (std::fgets(buf.data(), static_cast<int>(buf.size()), pipe)) {
        res.output += buf.data();
    }
#ifdef _WIN32
    res.exit_code = _pclose(pipe);
#else
    res.exit_code = pclose(pipe);
#endif
    return res;
}

inline RunResult run_ngspice(const std::string& netlist_path,
                             const std::string& raw_out = "") {
    auto exe = find_ngspice_exe();
    if (!tool_on_path(exe.c_str())) {
        return {127, build_ngspice_command(netlist_path, raw_out),
                "ngspice not found on PATH. Install ngspice and retry."};
    }
    return exec_command(build_ngspice_command(netlist_path, raw_out));
}

inline std::string find_verilator_root() {
    if (const char* env = std::getenv("VERILATOR_ROOT"); env && *env) return env;
#ifdef _WIN32
    auto res = exec_command("where verilator_bin");
    auto nl = res.output.find_first_of("\r\n");
    std::string line = (nl == std::string::npos) ? res.output : res.output.substr(0, nl);
    if (res.exit_code == 0 && !line.empty()) {
        std::filesystem::path p(line);
        auto candidate = p.parent_path().parent_path() / "share" / "verilator";
        if (std::filesystem::exists(candidate)) return candidate.string();
    }
#endif
    return "";
}

inline RunResult run_verilator(const std::string& verilog_path,
                               const std::string& out_dir = "obj_dir") {
    auto exe = find_verilator_exe();
    if (!tool_on_path(exe.c_str())) {
        return {127, build_verilator_command(verilog_path, out_dir),
                "verilator not found on PATH. Install verilator and retry."};
    }
#ifdef _WIN32
    auto vroot = find_verilator_root();
    if (!vroot.empty()) _putenv_s("VERILATOR_ROOT", vroot.c_str());
#endif
    return exec_command(build_verilator_command(verilog_path, out_dir));
}

} // namespace mixsim

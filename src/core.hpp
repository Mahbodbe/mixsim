#pragma once

#include <algorithm>
#include <cctype>
#include <sstream>
#include <string>
#include <vector>

namespace mixsim {

enum class Logic { Low, High, X, Z };

struct BridgeConfig {
    double vil = 0.8;
    double vih = 2.0;
    double vol = 0.1;
    double voh = 3.2;
};

inline Logic a2d(double voltage, const BridgeConfig& cfg = {}) {
    if (voltage <= cfg.vil) return Logic::Low;
    if (voltage >= cfg.vih) return Logic::High;
    return Logic::X;
}

inline double d2a(Logic state, const BridgeConfig& cfg = {}) {
    switch (state) {
        case Logic::Low:  return cfg.vol;
        case Logic::High: return cfg.voh;
        case Logic::X:    return 0.5 * (cfg.vol + cfg.voh);
        case Logic::Z:    return 0.0; // ponytail: high-Z needs conductance switch once ngspice bridge runs
    }
    return 0.0;
}

struct Component {
    std::string name;
    std::vector<std::string> nodes;
    std::string value;
};

struct Netlist {
    std::vector<Component> components;
    std::vector<std::string> directives;
};

inline Netlist parse_netlist(const std::string& text) {
    Netlist net;
    std::istringstream iss(text);
    std::string line;
    while (std::getline(iss, line)) {
        auto start = line.find_first_not_of(" \t\r");
        if (start == std::string::npos || line[start] == '*') continue;
        line = line.substr(start);
        if (line[0] == '.') {
            net.directives.push_back(line);
            continue;
        }
        std::istringstream ls(line);
        std::vector<std::string> tok;
        std::string t;
        while (ls >> t) tok.push_back(t);
        if (tok.size() < 3) continue;
        Component c;
        c.name = tok[0];
        c.value = tok.back();
        c.nodes.assign(tok.begin() + 1, tok.end() - 1);
        net.components.push_back(std::move(c));
    }
    return net;
}

// Enforce tmax <= Tclk / 10 so transient stepping does not skip digital edges.
inline double effective_tmax(double requested_tmax, double digital_clk_hz) {
    if (digital_clk_hz <= 0.0) return requested_tmax;
    double clk_limit = 1.0 / (digital_clk_hz * 10.0);
    return (requested_tmax > 0.0) ? std::min(requested_tmax, clk_limit) : clk_limit;
}

} // namespace mixsim

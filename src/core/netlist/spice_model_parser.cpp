#include "core/netlist/spice_model_parser.hpp"

#include <algorithm>
#include <cctype>
#include <set>
#include <sstream>

namespace mixsim::core {

namespace {

std::string trim_copy(const std::string& s) {
    auto b = s.find_first_not_of(" \t\r\n");
    if (b == std::string::npos) return {};
    auto e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

std::string to_lower_copy(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

std::string strip_inline_comment(const std::string& s) {
    bool in_quote = false;
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '"' || s[i] == '\'') in_quote = !in_quote;
        if (!in_quote && s[i] == ';') return s.substr(0, i);
    }
    return s;
}

std::string unquote_copy(const std::string& s) {
    if (s.size() >= 2 && ((s.front() == '"' && s.back() == '"') ||
                          (s.front() == '\'' && s.back() == '\''))) {
        return s.substr(1, s.size() - 2);
    }
    return s;
}

std::vector<std::string> tokenize_ws(const std::string& line) {
    std::vector<std::string> tokens;
    std::istringstream iss(line);
    std::string tok;
    while (iss >> tok) tokens.push_back(tok);
    return tokens;
}

struct LogicalLine {
    int line_number = 0;
    std::string text;
};

std::vector<LogicalLine> unfold_spice_lines(const std::string& spice_text) {
    std::vector<LogicalLine> lines;
    std::istringstream iss(spice_text);
    std::string raw;
    int lineno = 0;
    while (std::getline(iss, raw)) {
        ++lineno;
        std::string trimmed = trim_copy(raw);
        if (trimmed.empty() || trimmed[0] == '*' || trimmed[0] == ';') continue;
        trimmed = trim_copy(strip_inline_comment(trimmed));
        if (trimmed.empty()) continue;
        if (trimmed[0] == '+') {
            if (!lines.empty()) {
                lines.back().text += " " + trim_copy(trimmed.substr(1));
            }
        } else {
            lines.push_back({lineno, trimmed});
        }
    }
    return lines;
}

void parse_param_assignment(const std::string& tok, std::map<std::string, std::string>& params) {
    auto eq = tok.find('=');
    if (eq != std::string::npos && eq > 0) {
        params[tok.substr(0, eq)] = tok.substr(eq + 1);
    }
}

} // namespace

SpiceLibraryInfo parse_spice_library(const std::string& spice_text) {
    SpiceLibraryInfo info;
    const auto lines = unfold_spice_lines(spice_text);
    std::vector<SpiceSubcktInfo> stack;

    for (const auto& ll : lines) {
        const auto toks = tokenize_ws(ll.text);
        if (toks.empty()) continue;
        const std::string head = to_lower_copy(toks[0]);

        if (head == ".include" || head == ".inc") {
            if (toks.size() >= 2) {
                std::string path = unquote_copy(toks[1]);
                info.includes.push_back(path);
                if (!stack.empty()) stack.back().includes.push_back(path);
            }
            if (!stack.empty()) stack.back().raw_text += ll.text + "\n";
            continue;
        }
        if (head == ".lib") {
            if (toks.size() >= 2) {
                std::string path = unquote_copy(toks[1]);
                info.libs.push_back(path);
                if (!stack.empty()) stack.back().libs.push_back(path);
            }
            if (!stack.empty()) stack.back().raw_text += ll.text + "\n";
            continue;
        }
        if (head == ".model") {
            if (toks.size() >= 3) {
                SpiceModelInfo m;
                m.name = toks[1];
                std::string type = toks[2];
                auto lp = type.find('(');
                if (lp != std::string::npos) type = type.substr(0, lp);
                m.type = type;
                m.line_number = ll.line_number;
                m.raw_text = ll.text;
                info.models.push_back(std::move(m));
            }
            if (!stack.empty()) stack.back().raw_text += ll.text + "\n";
            continue;
        }
        if (head == ".subckt") {
            if (toks.size() < 2) {
                info.warnings.push_back("Malformed .subckt at line " + std::to_string(ll.line_number));
                continue;
            }
            SpiceSubcktInfo sc;
            sc.name = toks[1];
            sc.line_number = ll.line_number;
            sc.raw_text = ll.text + "\n";

            bool in_params = false;
            for (size_t i = 2; i < toks.size(); ++i) {
                const std::string& t = toks[i];
                const std::string tl = to_lower_copy(t);
                if (tl == "params:" || tl == "param:") {
                    in_params = true;
                    continue;
                }
                if (tl.rfind("params:", 0) == 0) {
                    in_params = true;
                    parse_param_assignment(t.substr(7), sc.default_params);
                    continue;
                }
                if (in_params || t.find('=') != std::string::npos) {
                    in_params = true;
                    parse_param_assignment(t, sc.default_params);
                } else {
                    sc.ports.push_back(t);
                }
            }
            if (!stack.empty()) {
                stack.back().has_nested_subckt = true;
            }
            stack.push_back(std::move(sc));
            continue;
        }
        if (head == ".ends") {
            if (stack.empty()) {
                info.warnings.push_back("Unmatched .ends at line " + std::to_string(ll.line_number));
                continue;
            }
            stack.back().raw_text += ll.text + "\n";
            SpiceSubcktInfo finished = std::move(stack.back());
            stack.pop_back();
            if (!stack.empty()) {
                stack.back().raw_text += finished.raw_text;
            }
            info.subckts.push_back(std::move(finished));
            continue;
        }

        if (!stack.empty()) {
            stack.back().raw_text += ll.text + "\n";
        }
    }

    while (!stack.empty()) {
        info.warnings.push_back("Unterminated .subckt '" + stack.back().name + "'");
        info.subckts.push_back(std::move(stack.back()));
        stack.pop_back();
    }
    return info;
}

std::vector<ToolDiagnostic> validate_subckt_binding(
    const SpiceSubcktInfo& subckt,
    const std::vector<SymbolPin>& symbol_pins,
    const std::vector<std::string>& pin_order,
    const std::string& symbol_id) {
    std::vector<ToolDiagnostic> diags;
    auto err = [&](const std::string& msg, const std::string& pin_id = {}, const std::string& sug = {}) {
        diags.push_back({"error", "SUBCKT_PIN_MISMATCH", msg, symbol_id, pin_id, "", sug});
    };

    if (subckt.ports.size() != pin_order.size()) {
        err(".subckt '" + subckt.name + "' expects " + std::to_string(subckt.ports.size()) +
            " port(s), but pin_order has " + std::to_string(pin_order.size()) + ".",
            "",
            "Map every .subckt port positionally in binding.pin_order.");
    }
    if (symbol_pins.size() != subckt.ports.size()) {
        err(".subckt '" + subckt.name + "' expects " + std::to_string(subckt.ports.size()) +
            " port(s), but symbol defines " + std::to_string(symbol_pins.size()) + " pin(s).");
    }

    std::set<std::string> known_pins;
    for (const auto& p : symbol_pins) known_pins.insert(p.id);
    std::set<std::string> used;
    for (const auto& pid : pin_order) {
        if (known_pins.find(pid) == known_pins.end()) {
            err("pin_order references unknown symbol pin '" + pid + "'.", pid);
        }
        if (!used.insert(pid).second) {
            err("pin_order maps symbol pin '" + pid + "' more than once.", pid);
        }
    }
    return diags;
}

} // namespace mixsim::core

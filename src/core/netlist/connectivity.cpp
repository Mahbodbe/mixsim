#include "core/netlist/connectivity.hpp"

#include <algorithm>
#include <cctype>
#include <iomanip>
#include <numeric>
#include <set>
#include <sstream>

namespace mixsim::core {

namespace {

class DisjointSet {
public:
    explicit DisjointSet(std::size_t n) : parent_(n), rank_(n, 0) {
        std::iota(parent_.begin(), parent_.end(), 0);
    }

    std::size_t find(std::size_t x) noexcept {
        while (parent_[x] != x) {
            parent_[x] = parent_[parent_[x]];
            x = parent_[x];
        }
        return x;
    }

    void unite(std::size_t a, std::size_t b) noexcept {
        a = find(a);
        b = find(b);
        if (a == b) return;
        if (rank_[a] < rank_[b]) std::swap(a, b);
        parent_[b] = a;
        if (rank_[a] == rank_[b]) ++rank_[a];
    }

private:
    std::vector<std::size_t> parent_;
    std::vector<uint8_t> rank_;
};

std::string to_upper(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char ch) { return static_cast<char>(std::toupper(ch)); });
    return s;
}

std::string trim(const std::string& s) {
    auto b = s.find_first_not_of(" \t\r\n");
    if (b == std::string::npos) return {};
    auto e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

// Exact integer point-on-segment test (collinear via 64-bit cross product + bounding box).
bool point_on_segment(const Point& p, const Point& a, const Point& b) noexcept {
    const int64_t dx1 = static_cast<int64_t>(b.x) - a.x;
    const int64_t dy1 = static_cast<int64_t>(b.y) - a.y;
    const int64_t dx2 = static_cast<int64_t>(p.x) - a.x;
    const int64_t dy2 = static_cast<int64_t>(p.y) - a.y;
    if (dx1 * dy2 != dy1 * dx2) return false;
    return p.x >= std::min(a.x, b.x) && p.x <= std::max(a.x, b.x) &&
           p.y >= std::min(a.y, b.y) && p.y <= std::max(a.y, b.y);
}

bool segments_overlap_collinear(const Point& a, const Point& b,
                                const Point& c, const Point& d) noexcept {
    const int64_t dx1 = static_cast<int64_t>(b.x) - a.x;
    const int64_t dy1 = static_cast<int64_t>(b.y) - a.y;
    const int64_t dx2 = static_cast<int64_t>(d.x) - c.x;
    const int64_t dy2 = static_cast<int64_t>(d.y) - c.y;
    // Must be parallel (zero cross product) and collinear.
    if (dx1 * dy2 != dy1 * dx2) return false;
    return point_on_segment(c, a, b) || point_on_segment(d, a, b) ||
           point_on_segment(a, c, d) || point_on_segment(b, c, d);
}

bool is_ground_component(const Component& comp, const Symbol* sym) noexcept {
    if (to_upper(comp.symbol_id) == "GND") return true;
    if (sym && to_upper(sym->spice_prefix) == "GND") return true;
    return false;
}

std::string format_net_id(std::size_t index) {
    std::ostringstream oss;
    oss << "N" << std::setw(3) << std::setfill('0') << index;
    return oss.str();
}

} // namespace

bool is_ground_label(const std::string& label) noexcept {
    const std::string t = to_upper(trim(label));
    return t == "0" || t == "GND";
}

ConnectivityResult extract_connectivity(const SchematicDocument& doc) {
    ConnectivityResult result;

    // Nodes in DSU:
    //   [0 .. wires.size()-1]          -> wire segments
    //   [wires.size() .. total-1]      -> component pins
    struct PlacedPin {
        Point pos;
        PinRef ref;
        bool is_ground_pin = false;
    };

    std::vector<PlacedPin> placed_pins;
    std::set<std::string> seen_comp_ids;
    for (const auto& comp : doc.components) {
        if (!comp.id.empty() && !seen_comp_ids.insert(comp.id).second) {
            result.diagnostics.push_back({
                DiagnosticSeverity::Error,
                DiagnosticCode::DuplicateComponentId,
                "Duplicate component ID: " + comp.id,
                comp.id, "", "",
                "Rename one of the duplicate instances so every reference designator is unique."
            });
        }
        const Symbol* sym = doc.find_symbol(comp.symbol_id);
        const auto& pins = doc.effective_pins(comp);
        if (pins.empty() && !is_ground_component(comp, sym)) {
            result.diagnostics.push_back({
                DiagnosticSeverity::Error,
                DiagnosticCode::UnknownSymbol,
                "Component '" + comp.id + "' references unknown or pinless symbol '" + comp.symbol_id + "'",
                comp.id, "", "",
                "Create or import the symbol in the workspace library or fix symbol_id."
            });
            continue;
        }
        const bool gnd_comp = is_ground_component(comp, sym);
        for (const auto& p : pins) {
            PlacedPin pp;
            pp.pos = comp.pin_world_pos(p);
            pp.ref = {comp.id, p.id, p.domain, p.direction, std::max(1, p.bit_width)};
            pp.is_ground_pin = gnd_comp || p.domain == SignalDomain::Ground;
            if (pp.is_ground_pin) pp.ref.domain = SignalDomain::Ground;
            placed_pins.push_back(std::move(pp));
        }
    }

    const std::size_t n_wires = doc.wires.size();
    const std::size_t n_pins = placed_pins.size();
    const std::size_t total = n_wires + n_pins;
    if (total == 0) return result;

    DisjointSet dsu(total);

    // 1. Unify touching or collinearly overlapping wires.
    //    Perpendicular crossings without a shared endpoint/pin stay separate.
    for (std::size_t i = 0; i < n_wires; ++i) {
        for (std::size_t j = i + 1; j < n_wires; ++j) {
            const auto& wi = doc.wires[i];
            const auto& wj = doc.wires[j];
            if (wi.start == wj.start || wi.start == wj.end ||
                wi.end == wj.start || wi.end == wj.end ||
                point_on_segment(wj.start, wi.start, wi.end) ||
                point_on_segment(wj.end, wi.start, wi.end) ||
                point_on_segment(wi.start, wj.start, wj.end) ||
                point_on_segment(wi.end, wj.start, wj.end) ||
                segments_overlap_collinear(wi.start, wi.end, wj.start, wj.end)) {
                dsu.unite(i, j);
            }
        }
    }

    // 2. Unify pins that lie directly on a wire segment (including endpoints and T-junctions).
    for (std::size_t pi = 0; pi < n_pins; ++pi) {
        const Point& pos = placed_pins[pi].pos;
        const std::size_t p_node = n_wires + pi;
        for (std::size_t wi = 0; wi < n_wires; ++wi) {
            if (point_on_segment(pos, doc.wires[wi].start, doc.wires[wi].end)) {
                dsu.unite(wi, p_node);
            }
        }
    }

    // 3. Unify pins sharing identical coordinates (pin-to-pin abutment).
    std::map<Point, std::size_t> pos_rep;
    for (std::size_t pi = 0; pi < n_pins; ++pi) {
        const std::size_t p_node = n_wires + pi;
        auto [it, inserted] = pos_rep.emplace(placed_pins[pi].pos, p_node);
        if (!inserted) {
            dsu.unite(it->second, p_node);
        }
    }

    // 4. Unify wires with matching global net labels (strict GND/0 equivalence).
    std::map<std::string, std::size_t> label_rep;
    std::optional<std::size_t> ground_rep;
    for (std::size_t wi = 0; wi < n_wires; ++wi) {
        const std::string lbl = trim(doc.wires[wi].label);
        if (lbl.empty()) continue;
        if (is_ground_label(lbl)) {
            if (!ground_rep) ground_rep = wi;
            else dsu.unite(*ground_rep, wi);
        } else {
            auto [it, inserted] = label_rep.emplace(lbl, wi);
            if (!inserted) dsu.unite(it->second, wi);
        }
    }

    // 5. Unify all ground pins strictly into the single ground net.
    for (std::size_t pi = 0; pi < n_pins; ++pi) {
        if (placed_pins[pi].is_ground_pin) {
            const std::size_t p_node = n_wires + pi;
            if (!ground_rep) ground_rep = p_node;
            else dsu.unite(*ground_rep, p_node);
        }
    }

    // Gather components by DSU root (ordered by root index for determinism).
    struct Group {
        bool is_ground = false;
        std::set<std::string> labels;
        std::vector<PinRef> pins;
    };
    std::map<std::size_t, Group> groups;

    for (std::size_t wi = 0; wi < n_wires; ++wi) {
        auto& g = groups[dsu.find(wi)];
        const std::string lbl = trim(doc.wires[wi].label);
        if (!lbl.empty()) {
            if (is_ground_label(lbl)) g.is_ground = true;
            else g.labels.insert(lbl);
        }
    }
    for (std::size_t pi = 0; pi < n_pins; ++pi) {
        auto& g = groups[dsu.find(n_wires + pi)];
        if (placed_pins[pi].is_ground_pin) g.is_ground = true;
        g.pins.push_back(placed_pins[pi].ref);
    }

    // Collect explicit user labels so auto-generated net names (N001...) never collide.
    std::set<std::string> used_names{"0"};
    for (const auto& [root, g] : groups) {
        if (!g.is_ground && !g.labels.empty()) {
            used_names.insert(*g.labels.begin());
        }
    }

    // Assign deterministic names ("0" strictly for ground, label if present, else N001...).
    std::size_t auto_idx = 1;
    for (auto& [root, g] : groups) {
        Net net;
        net.is_ground = g.is_ground;
        if (g.is_ground) {
            net.name = "0";
            net.id = "0";
            net.is_analog = true;
            result.has_ground = true;
            if (!g.labels.empty()) {
                for (const auto& lbl : g.labels) {
                    result.diagnostics.push_back({
                        DiagnosticSeverity::Warning,
                        DiagnosticCode::ShortCircuit,
                        "Net label '" + lbl + "' is connected directly to ground (0)",
                        "", "", "0"
                    });
                }
            }
        } else if (!g.labels.empty()) {
            net.name = *g.labels.begin();
            net.id = net.name;
            if (g.labels.size() > 1) {
                std::string joined;
                for (const auto& l : g.labels) {
                    if (!joined.empty()) joined += ", ";
                    joined += l;
                }
                result.diagnostics.push_back({
                    DiagnosticSeverity::Warning,
                    DiagnosticCode::ShortCircuit,
                    "Multiple distinct net labels shorted together: " + joined,
                    "", "", net.name
                });
            }
        } else {
            std::string candidate;
            do {
                candidate = format_net_id(auto_idx++);
            } while (!used_names.insert(candidate).second);
            net.name = std::move(candidate);
            net.id = net.name;
        }

        net.pins = std::move(g.pins);
        std::set<int> bus_widths;
        for (const auto& pref : net.pins) {
            if (pref.domain == SignalDomain::Digital) net.is_digital = true;
            else if (pref.domain == SignalDomain::Power) { net.is_power = true; net.is_analog = true; }
            else net.is_analog = true;
            bus_widths.insert(std::max(1, pref.bit_width));
            result.pin_to_net[{pref.component_id, pref.pin_id}] = net.name;
        }
        if (bus_widths.size() > 1 && *bus_widths.rbegin() > 1) {
            const auto& first = net.pins.front();
            result.diagnostics.push_back({
                DiagnosticSeverity::Error,
                DiagnosticCode::BusWidthMismatch,
                "Incompatible bus widths connected on net '" + net.name + "'",
                first.component_id, first.pin_id, net.name,
                "Ensure all connected pins on a bus net share the same bit width."
            });
        }

        result.nets.push_back(std::move(net));
    }

    // Sort nets deterministically: "0" first, then lexicographical by name.
    std::sort(result.nets.begin(), result.nets.end(), [](const Net& a, const Net& b) {
        if (a.is_ground != b.is_ground) return a.is_ground;
        return a.name < b.name;
    });

    return result;
}

} // namespace mixsim::core

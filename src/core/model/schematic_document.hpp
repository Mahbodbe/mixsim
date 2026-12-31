#pragma once

#include <nlohmann/json.hpp>

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace mixsim::core {

// Integer logical grid coordinate: avoids floating-point equality issues in connectivity extraction.
struct Point {
    int x = 0;
    int y = 0;

    auto operator<=>(const Point&) const = default;
};

enum class SignalDomain : uint8_t {
    Analog = 0,
    Digital = 1,
    Power = 2,
    Ground = 3,
};

enum class PinDirection : uint8_t {
    Passive = 0,
    Input = 1,
    Output = 2,
    Inout = 3,
};

struct BridgeParams {
    double vil = 0.8;
    double vih = 2.0;
    double vol = 0.0;
    double voh = 3.3;
    double t_rise = 1e-9;
    double t_fall = 1e-9;
    double r_out = 50.0;      // series output resistance (Ohms); 0 disables series resistor
    double rise_delay = 1e-9; // A2D rise delay (s)
    double fall_delay = 1e-9; // A2D fall delay (s)

    bool operator==(const BridgeParams&) const = default;
};

struct Pin {
    std::string id;
    std::string name;
    Point local_pos{};
    SignalDomain domain = SignalDomain::Analog;
    PinDirection direction = PinDirection::Passive;
    int bit_width = 1;
    std::optional<BridgeParams> bridge; // optional per-pin A2D/D2A override

    bool operator==(const Pin&) const = default;
};

struct Symbol {
    std::string id;
    std::string name;
    std::string spice_prefix; // R, C, L, V, I, D, Q, M, S, X, GND, CLK, VERILOG
    std::vector<Pin> pins;

    bool operator==(const Symbol&) const = default;
};

struct Component {
    std::string id;
    std::string symbol_id;
    std::string value;
    Point position{};
    int rotation_deg = 0; // 0, 90, 180, 270
    bool mirrored = false;
    std::string model_name;
    std::string model_card;   // optional inline .model card emitted with netlist
    std::string verilog_path; // for VERILOG / d_cosim symbols
    std::map<std::string, std::string> params; // ordered for deterministic serialization
    std::vector<Pin> pins;
    std::optional<BridgeParams> bridge; // optional per-component A2D/D2A override

    bool operator==(const Component&) const = default;

    [[nodiscard]] Point pin_world_pos(const Pin& pin) const noexcept {
        int lx = mirrored ? -pin.local_pos.x : pin.local_pos.x;
        int ly = pin.local_pos.y;
        int rot = ((rotation_deg % 360) + 360) % 360;
        int rx = lx;
        int ry = ly;
        switch (rot) {
            case 90:  rx = -ly; ry = lx;  break;
            case 180: rx = -lx; ry = -ly; break;
            case 270: rx = ly;  ry = -lx; break;
            default:  break;
        }
        return {position.x + rx, position.y + ry};
    }
};

struct Wire {
    std::string id;
    Point start{};
    Point end{};
    std::string label;

    bool operator==(const Wire&) const = default;
};

struct PinRef {
    std::string component_id;
    std::string pin_id;
    SignalDomain domain = SignalDomain::Analog;
    PinDirection direction = PinDirection::Passive;
    int bit_width = 1;

    bool operator==(const PinRef&) const = default;
};

struct Net {
    std::string id;
    std::string name;
    bool is_ground = false;
    bool is_power = false;
    bool is_analog = false;
    bool is_digital = false;
    std::vector<PinRef> pins;

    bool operator==(const Net&) const = default;
};

struct SimulationDirective {
    enum class Type : uint8_t { Tran, Ac, Dc, Op, Var, Model, Raw };

    Type type = Type::Raw;
    // .tran tstep tstop [tstart [tmax]]
    double tstep = 0.0;
    double tstop = 0.0;
    double tstart = 0.0;
    double tmax = 0.0;
    // .ac sweep points fstart fstop
    std::string sweep_type;
    int points = 0;
    double fstart = 0.0;
    double fstop = 0.0;
    // .dc source start stop step
    std::string dc_source;
    double dc_start = 0.0;
    double dc_stop = 0.0;
    double dc_step = 0.0;
    // VAR name = value (or expression)
    std::string var_name;
    double var_value = 0.0;
    std::string var_expr;
    // .model / raw SPICE directive text
    std::string raw_text;

    bool operator==(const SimulationDirective&) const = default;

    static SimulationDirective make_tran(double tstep, double tstop,
                                         double tstart = 0.0, double tmax = 0.0) {
        SimulationDirective d;
        d.type = Type::Tran;
        d.tstep = tstep;
        d.tstop = tstop;
        d.tstart = tstart;
        d.tmax = tmax;
        return d;
    }

    static SimulationDirective make_ac(std::string sweep, int points,
                                       double fstart, double fstop) {
        SimulationDirective d;
        d.type = Type::Ac;
        d.sweep_type = std::move(sweep);
        d.points = points;
        d.fstart = fstart;
        d.fstop = fstop;
        return d;
    }

    static SimulationDirective make_dc(std::string source, double start,
                                       double stop, double step) {
        SimulationDirective d;
        d.type = Type::Dc;
        d.dc_source = std::move(source);
        d.dc_start = start;
        d.dc_stop = stop;
        d.dc_step = step;
        return d;
    }

    static SimulationDirective make_op() {
        SimulationDirective d;
        d.type = Type::Op;
        return d;
    }

    static SimulationDirective make_var(std::string name, double value, std::string expr = {}) {
        SimulationDirective d;
        d.type = Type::Var;
        d.var_name = std::move(name);
        d.var_value = value;
        d.var_expr = std::move(expr);
        return d;
    }

    static SimulationDirective make_model(std::string text) {
        SimulationDirective d;
        d.type = Type::Model;
        d.raw_text = std::move(text);
        return d;
    }

    static SimulationDirective make_raw(std::string text) {
        SimulationDirective d;
        d.type = Type::Raw;
        d.raw_text = std::move(text);
        return d;
    }
};

struct SchematicDocument {
    static constexpr uint64_t kCurrentSchemaVersion = 1;

    uint64_t schema_version = kCurrentSchemaVersion;
    uint64_t revision = 0;
    std::string title;
    std::vector<Symbol> symbols;
    std::vector<Component> components;
    std::vector<Wire> wires;
    std::vector<SimulationDirective> directives;
    BridgeParams default_bridge{};
    double digital_clock_hz = 0.0; // optional explicit clock rate override
    std::map<std::string, std::string> waveform_aliases; // optional human-readable node/bus aliases

    bool operator==(const SchematicDocument&) const = default;

    [[nodiscard]] const Symbol* find_symbol(const std::string& symbol_id) const noexcept {
        for (const auto& s : symbols) {
            if (s.id == symbol_id) return &s;
        }
        return nullptr;
    }

    // Returns effective pins for a component (explicit pins override symbol template).
    [[nodiscard]] const std::vector<Pin>& effective_pins(const Component& comp) const noexcept {
        if (!comp.pins.empty()) return comp.pins;
        if (const auto* sym = find_symbol(comp.symbol_id)) return sym->pins;
        return comp.pins;
    }

    [[nodiscard]] nlohmann::ordered_json to_json() const;
    [[nodiscard]] std::string to_json_string(int indent = 2) const { return to_json().dump(indent); }
    static SchematicDocument from_json(const nlohmann::ordered_json& j);
    static SchematicDocument from_json_string(const std::string& text) {
        return from_json(nlohmann::ordered_json::parse(text));
    }
};

// Deterministic JSON conversion helpers (fixed key order via ordered_json).
namespace detail {

inline std::string to_string(SignalDomain d) {
    switch (d) {
        case SignalDomain::Analog:  return "analog";
        case SignalDomain::Digital: return "digital";
        case SignalDomain::Power:   return "power";
        case SignalDomain::Ground:  return "ground";
    }
    return "analog";
}

inline SignalDomain domain_from_string(const std::string& s) {
    if (s == "digital") return SignalDomain::Digital;
    if (s == "power")   return SignalDomain::Power;
    if (s == "ground")  return SignalDomain::Ground;
    return SignalDomain::Analog;
}

inline std::string to_string(PinDirection d) {
    switch (d) {
        case PinDirection::Passive: return "passive";
        case PinDirection::Input:   return "input";
        case PinDirection::Output:  return "output";
        case PinDirection::Inout:   return "inout";
    }
    return "passive";
}

inline PinDirection direction_from_string(const std::string& s) {
    if (s == "input")  return PinDirection::Input;
    if (s == "output") return PinDirection::Output;
    if (s == "inout")  return PinDirection::Inout;
    return PinDirection::Passive;
}

inline std::string to_string(SimulationDirective::Type t) {
    switch (t) {
        case SimulationDirective::Type::Tran:  return "tran";
        case SimulationDirective::Type::Ac:    return "ac";
        case SimulationDirective::Type::Dc:    return "dc";
        case SimulationDirective::Type::Op:    return "op";
        case SimulationDirective::Type::Var:   return "var";
        case SimulationDirective::Type::Model: return "model";
        case SimulationDirective::Type::Raw:   return "raw";
    }
    return "raw";
}

inline SimulationDirective::Type directive_type_from_string(const std::string& s) {
    if (s == "tran")  return SimulationDirective::Type::Tran;
    if (s == "ac")    return SimulationDirective::Type::Ac;
    if (s == "dc")    return SimulationDirective::Type::Dc;
    if (s == "op")    return SimulationDirective::Type::Op;
    if (s == "var")   return SimulationDirective::Type::Var;
    if (s == "model") return SimulationDirective::Type::Model;
    return SimulationDirective::Type::Raw;
}

inline nlohmann::ordered_json point_to_json(const Point& p) {
    return {{"x", p.x}, {"y", p.y}};
}

inline Point point_from_json(const nlohmann::ordered_json& j) {
    return {j.value("x", 0), j.value("y", 0)};
}

inline nlohmann::ordered_json bridge_to_json(const BridgeParams& b) {
    return {
        {"vil", b.vil},
        {"vih", b.vih},
        {"vol", b.vol},
        {"voh", b.voh},
        {"t_rise", b.t_rise},
        {"t_fall", b.t_fall},
        {"r_out", b.r_out},
        {"rise_delay", b.rise_delay},
        {"fall_delay", b.fall_delay},
    };
}

inline BridgeParams bridge_from_json(const nlohmann::ordered_json& j) {
    BridgeParams b;
    b.vil = j.value("vil", b.vil);
    b.vih = j.value("vih", b.vih);
    b.vol = j.value("vol", b.vol);
    b.voh = j.value("voh", b.voh);
    b.t_rise = j.value("t_rise", b.t_rise);
    b.t_fall = j.value("t_fall", b.t_fall);
    b.r_out = j.value("r_out", b.r_out);
    b.rise_delay = j.value("rise_delay", b.rise_delay);
    b.fall_delay = j.value("fall_delay", b.fall_delay);
    return b;
}

inline nlohmann::ordered_json pin_to_json(const Pin& p) {
    nlohmann::ordered_json j = {
        {"id", p.id},
        {"name", p.name},
        {"local_pos", point_to_json(p.local_pos)},
        {"domain", to_string(p.domain)},
        {"direction", to_string(p.direction)},
        {"bit_width", p.bit_width},
    };
    if (p.bridge) j["bridge"] = bridge_to_json(*p.bridge);
    return j;
}

inline Pin pin_from_json(const nlohmann::ordered_json& j) {
    Pin p;
    p.id = j.value("id", "");
    p.name = j.value("name", "");
    if (j.contains("local_pos")) p.local_pos = point_from_json(j.at("local_pos"));
    p.domain = domain_from_string(j.value("domain", "analog"));
    p.direction = direction_from_string(j.value("direction", "passive"));
    p.bit_width = j.value("bit_width", 1);
    if (j.contains("bridge") && j.at("bridge").is_object()) {
        p.bridge = bridge_from_json(j.at("bridge"));
    }
    return p;
}

} // namespace detail

inline nlohmann::ordered_json SchematicDocument::to_json() const {
    using nlohmann::ordered_json;
    ordered_json syms = ordered_json::array();
    for (const auto& s : symbols) {
        ordered_json jpins = ordered_json::array();
        for (const auto& p : s.pins) jpins.push_back(detail::pin_to_json(p));
        syms.push_back({
            {"id", s.id},
            {"name", s.name},
            {"spice_prefix", s.spice_prefix},
            {"pins", std::move(jpins)},
        });
    }

    ordered_json comps = ordered_json::array();
    for (const auto& c : components) {
        ordered_json jpins = ordered_json::array();
        for (const auto& p : c.pins) jpins.push_back(detail::pin_to_json(p));
        ordered_json jparams = ordered_json::object();
        for (const auto& [k, v] : c.params) jparams[k] = v;
        ordered_json jcomp = {
            {"id", c.id},
            {"symbol_id", c.symbol_id},
            {"value", c.value},
            {"position", detail::point_to_json(c.position)},
            {"rotation_deg", c.rotation_deg},
            {"mirrored", c.mirrored},
            {"model_name", c.model_name},
            {"model_card", c.model_card},
            {"verilog_path", c.verilog_path},
            {"params", std::move(jparams)},
            {"pins", std::move(jpins)},
        };
        if (c.bridge) jcomp["bridge"] = detail::bridge_to_json(*c.bridge);
        comps.push_back(std::move(jcomp));
    }

    ordered_json jwires = ordered_json::array();
    for (const auto& w : wires) {
        jwires.push_back({
            {"id", w.id},
            {"start", detail::point_to_json(w.start)},
            {"end", detail::point_to_json(w.end)},
            {"label", w.label},
        });
    }

    ordered_json jdirs = ordered_json::array();
    for (const auto& d : directives) {
        jdirs.push_back({
            {"type", detail::to_string(d.type)},
            {"tstep", d.tstep},
            {"tstop", d.tstop},
            {"tstart", d.tstart},
            {"tmax", d.tmax},
            {"sweep_type", d.sweep_type},
            {"points", d.points},
            {"fstart", d.fstart},
            {"fstop", d.fstop},
            {"dc_source", d.dc_source},
            {"dc_start", d.dc_start},
            {"dc_stop", d.dc_stop},
            {"dc_step", d.dc_step},
            {"var_name", d.var_name},
            {"var_value", d.var_value},
            {"var_expr", d.var_expr},
            {"raw_text", d.raw_text},
        });
    }

    ordered_json doc_json = {
        {"schema_version", schema_version},
        {"revision", revision},
        {"title", title},
        {"symbols", std::move(syms)},
        {"components", std::move(comps)},
        {"wires", std::move(jwires)},
        {"directives", std::move(jdirs)},
        {"default_bridge", detail::bridge_to_json(default_bridge)},
        {"digital_clock_hz", digital_clock_hz},
    };
    if (!waveform_aliases.empty()) {
        ordered_json jwa = ordered_json::object();
        for (const auto& [k, v] : waveform_aliases) jwa[k] = v;
        doc_json["waveform_aliases"] = std::move(jwa);
    }
    return doc_json;
}

inline SchematicDocument SchematicDocument::from_json(const nlohmann::ordered_json& j) {
    if (!j.is_object()) {
        throw std::runtime_error("INVALID_SCHEMA: Schematic JSON root must be an object.");
    }
    SchematicDocument doc;
    doc.schema_version = j.value("schema_version", kCurrentSchemaVersion);
    doc.revision = j.value("revision", uint64_t{0});
    doc.title = j.value("title", "");
    doc.digital_clock_hz = j.value("digital_clock_hz", 0.0);
    if (j.contains("default_bridge") && j.at("default_bridge").is_object()) {
        doc.default_bridge = detail::bridge_from_json(j.at("default_bridge"));
    }

    if (j.contains("symbols") && j.at("symbols").is_array()) {
        for (const auto& js : j.at("symbols")) {
            if (!js.is_object()) continue;
            Symbol s;
            s.id = js.value("id", "");
            s.name = js.value("name", "");
            s.spice_prefix = js.value("spice_prefix", "");
            if (js.contains("pins") && js.at("pins").is_array()) {
                for (const auto& jp : js.at("pins")) {
                    if (jp.is_object()) s.pins.push_back(detail::pin_from_json(jp));
                }
            }
            doc.symbols.push_back(std::move(s));
        }
    }

    if (j.contains("components") && j.at("components").is_array()) {
        for (const auto& jc : j.at("components")) {
            if (!jc.is_object()) continue;
            Component c;
            c.id = jc.value("id", "");
            c.symbol_id = jc.value("symbol_id", "");
            c.value = jc.value("value", "");
            if (jc.contains("position") && jc.at("position").is_object()) c.position = detail::point_from_json(jc.at("position"));
            c.rotation_deg = jc.value("rotation_deg", 0);
            c.mirrored = jc.value("mirrored", false);
            c.model_name = jc.value("model_name", "");
            c.model_card = jc.value("model_card", "");
            c.verilog_path = jc.value("verilog_path", "");
            if (jc.contains("params") && jc.at("params").is_object()) {
                for (auto it = jc.at("params").begin(); it != jc.at("params").end(); ++it) {
                    c.params[it.key()] = it.value().is_string() ? it.value().get<std::string>() : it.value().dump();
                }
            }
            if (jc.contains("pins") && jc.at("pins").is_array()) {
                for (const auto& jp : jc.at("pins")) {
                    if (jp.is_object()) c.pins.push_back(detail::pin_from_json(jp));
                }
            }
            if (jc.contains("bridge") && jc.at("bridge").is_object()) {
                c.bridge = detail::bridge_from_json(jc.at("bridge"));
            }
            doc.components.push_back(std::move(c));
        }
    }

    if (j.contains("wires") && j.at("wires").is_array()) {
        for (const auto& jw : j.at("wires")) {
            if (!jw.is_object()) continue;
            Wire w;
            w.id = jw.value("id", "");
            if (jw.contains("start") && jw.at("start").is_object()) w.start = detail::point_from_json(jw.at("start"));
            if (jw.contains("end") && jw.at("end").is_object()) w.end = detail::point_from_json(jw.at("end"));
            w.label = jw.value("label", "");
            doc.wires.push_back(std::move(w));
        }
    }

    if (j.contains("directives") && j.at("directives").is_array()) {
        for (const auto& jd : j.at("directives")) {
            if (!jd.is_object()) continue;
            SimulationDirective d;
            d.type = detail::directive_type_from_string(jd.value("type", "raw"));
            d.tstep = jd.value("tstep", 0.0);
            d.tstop = jd.value("tstop", 0.0);
            d.tstart = jd.value("tstart", 0.0);
            d.tmax = jd.value("tmax", 0.0);
            d.sweep_type = jd.value("sweep_type", "");
            d.points = jd.value("points", 0);
            d.fstart = jd.value("fstart", 0.0);
            d.fstop = jd.value("fstop", 0.0);
            d.dc_source = jd.value("dc_source", "");
            d.dc_start = jd.value("dc_start", 0.0);
            d.dc_stop = jd.value("dc_stop", 0.0);
            d.dc_step = jd.value("dc_step", 0.0);
            d.var_name = jd.value("var_name", "");
            d.var_value = jd.value("var_value", 0.0);
            d.var_expr = jd.value("var_expr", "");
            d.raw_text = jd.value("raw_text", "");
            doc.directives.push_back(std::move(d));
        }
    }

    if (j.contains("waveform_aliases") && j.at("waveform_aliases").is_object()) {
        for (auto it = j.at("waveform_aliases").begin(); it != j.at("waveform_aliases").end(); ++it) {
            if (it.value().is_string()) doc.waveform_aliases[it.key()] = it.value().get<std::string>();
        }
    }

    return doc;
}

} // namespace mixsim::core

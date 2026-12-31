#include "core/model/symbol_definition.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <filesystem>
#include <set>
#include <stdexcept>

namespace mixsim::core {

namespace {

bool is_ident_start(unsigned char c) noexcept {
    return std::isalpha(c) || c == '_';
}

bool is_ident_char(unsigned char c) noexcept {
    return std::isalnum(c) || c == '_';
}

bool is_valid_symbol_id(const std::string& id) noexcept {
    if (id.empty() || !is_ident_start(static_cast<unsigned char>(id[0]))) return false;
    for (unsigned char c : id) {
        if (!(std::isalnum(c) || c == '_' || c == '.' || c == ':' || c == '-')) return false;
    }
    return true;
}

bool is_one_of(const std::string& s, std::initializer_list<const char*> choices) noexcept {
    for (const char* c : choices) {
        if (s == c) return true;
    }
    return false;
}

nlohmann::ordered_json primitive_to_json(const SymbolPrimitive& p) {
    nlohmann::ordered_json j;
    j["type"] = p.type;
    if (p.x) j["x"] = *p.x;
    if (p.y) j["y"] = *p.y;
    if (p.x1) j["x1"] = *p.x1;
    if (p.y1) j["y1"] = *p.y1;
    if (p.x2) j["x2"] = *p.x2;
    if (p.y2) j["y2"] = *p.y2;
    if (p.w) j["w"] = *p.w;
    if (p.h) j["h"] = *p.h;
    if (p.r) j["r"] = *p.r;
    if (p.rx) j["rx"] = *p.rx;
    if (p.ry) j["ry"] = *p.ry;
    if (p.start_deg) j["start_deg"] = *p.start_deg;
    if (p.span_deg) j["span_deg"] = *p.span_deg;
    if (!p.points.empty()) {
        nlohmann::ordered_json pts = nlohmann::ordered_json::array();
        for (const auto& pt : p.points) pts.push_back({{"x", pt.x}, {"y", pt.y}});
        j["points"] = std::move(pts);
    }
    j["stroke_width"] = p.stroke_width;
    j["stroke_style"] = p.stroke_style;
    j["color_role"] = p.color_role;
    j["fill"] = p.fill;
    if (!p.text.empty()) j["text"] = p.text;
    if (p.font_size) j["font_size"] = *p.font_size;
    return j;
}

SymbolPrimitive primitive_from_json(const nlohmann::ordered_json& j) {
    SymbolPrimitive p;
    p.type = j.value("type", "line");
    auto opt_d = [&](const char* key) -> std::optional<double> {
        if (j.contains(key) && j.at(key).is_number()) return j.at(key).get<double>();
        return std::nullopt;
    };
    p.x = opt_d("x"); p.y = opt_d("y");
    p.x1 = opt_d("x1"); p.y1 = opt_d("y1");
    p.x2 = opt_d("x2"); p.y2 = opt_d("y2");
    p.w = opt_d("w"); p.h = opt_d("h");
    p.r = opt_d("r"); p.rx = opt_d("rx"); p.ry = opt_d("ry");
    p.start_deg = opt_d("start_deg"); p.span_deg = opt_d("span_deg");
    if (j.contains("points") && j.at("points").is_array()) {
        for (const auto& pt : j.at("points")) {
            p.points.push_back({pt.value("x", 0.0), pt.value("y", 0.0)});
        }
    }
    p.stroke_width = j.value("stroke_width", 1.5);
    p.stroke_style = j.value("stroke_style", "solid");
    p.color_role = j.value("color_role", "body");
    p.fill = j.value("fill", "none");
    p.text = j.value("text", "");
    p.font_size = opt_d("font_size");
    return p;
}

SymbolPin make_pin(const std::string& id, const std::string& name, int x, int y,
                   const std::string& orient, const std::string& dir,
                   const std::string& domain = "analog") {
    SymbolPin p;
    p.id = id; p.name = name; p.x = x; p.y = y;
    p.orientation = orient; p.direction = dir; p.domain = domain;
    return p;
}

SymbolDefinition make_builtin_two_pin(const std::string& id, const std::string& category,
                                      const std::string& name, const std::string& prefix,
                                      const std::string& card_template,
                                      const std::string& default_val) {
    SymbolDefinition s;
    s.id = "builtin:" + category + ":" + id;
    s.name = name;
    s.category = category;
    s.ref_prefix = prefix;
    s.domain = "analog";
    s.backend = "ngspice_primitive";
    s.bbox = {0, -15, 40, 30};
    s.pins = {
        make_pin("1", "1", 0, 0, "left", "passive"),
        make_pin("2", "2", 40, 0, "right", "passive"),
    };
    SymbolParam vp;
    vp.name = "value";
    vp.type = "string";
    vp.default_value = default_val;
    s.params.push_back(vp);
    s.binding.kind = "ngspice_primitive";
    s.binding.card_template = card_template;
    return s;
}

std::vector<SymbolDefinition> build_builtin_registry() {
    std::vector<SymbolDefinition> list;

    list.push_back(make_builtin_two_pin("R", "passive", "Resistor", "R", "{REF} {PIN:1} {PIN:2} {VALUE}", "1k"));
    list.push_back(make_builtin_two_pin("C", "passive", "Capacitor", "C", "{REF} {PIN:1} {PIN:2} {VALUE}", "1u"));
    list.push_back(make_builtin_two_pin("L", "passive", "Inductor", "L", "{REF} {PIN:1} {PIN:2} {VALUE}", "1m"));
    list.push_back(make_builtin_two_pin("V", "source", "Voltage Source", "V", "{REF} {PIN:1} {PIN:2} {VALUE}", "5"));
    list.push_back(make_builtin_two_pin("I", "source", "Current Source", "I", "{REF} {PIN:1} {PIN:2} {VALUE}", "1m"));

    {
        auto d = make_builtin_two_pin("D", "semiconductor", "Diode", "D",
                                      "{REF} {PIN:1} {PIN:2} {MODEL}", "1N4148");
        d.backend = "ngspice_model";
        d.binding.kind = "ngspice_model";
        d.binding.model_name = "1N4148";
        list.push_back(std::move(d));
    }
    {
        SymbolDefinition q;
        q.id = "builtin:semiconductor:Q";
        q.name = "BJT Transistor";
        q.category = "semiconductor";
        q.ref_prefix = "Q";
        q.domain = "analog";
        q.backend = "ngspice_model";
        q.bbox = {-20, -20, 40, 40};
        q.pins = {
            make_pin("C", "C", 20, -20, "top", "passive"),
            make_pin("B", "B", -20, 0, "left", "passive"),
            make_pin("E", "E", 20, 20, "bottom", "passive"),
        };
        q.binding.kind = "ngspice_model";
        q.binding.card_template = "{REF} {PIN:C} {PIN:B} {PIN:E} {MODEL}";
        q.binding.model_name = "2N2222";
        list.push_back(std::move(q));
    }
    {
        SymbolDefinition m;
        m.id = "builtin:semiconductor:M";
        m.name = "MOSFET";
        m.category = "semiconductor";
        m.ref_prefix = "M";
        m.domain = "analog";
        m.backend = "ngspice_model";
        m.bbox = {-20, -20, 40, 40};
        m.pins = {
            make_pin("D", "D", 20, -20, "top", "passive"),
            make_pin("G", "G", -20, 0, "left", "passive"),
            make_pin("S", "S", 20, 20, "bottom", "passive"),
            make_pin("B", "B", 20, 0, "right", "passive"),
        };
        m.binding.kind = "ngspice_model";
        m.binding.card_template = "{REF} {PIN:D} {PIN:G} {PIN:S} {PIN:B} {MODEL}";
        m.binding.model_name = "2N7000";
        list.push_back(std::move(m));
    }
    {
        SymbolDefinition sw;
        sw.id = "builtin:switch:S";
        sw.name = "Voltage-Controlled Switch";
        sw.category = "switch";
        sw.ref_prefix = "S";
        sw.domain = "analog";
        sw.backend = "ngspice_model";
        sw.bbox = {-20, -20, 40, 40};
        sw.pins = {
            make_pin("1", "1", 0, -20, "top", "passive"),
            make_pin("2", "2", 0, 20, "bottom", "passive"),
            make_pin("C+", "C+", -20, -10, "left", "input"),
            make_pin("C-", "C-", -20, 10, "left", "input"),
        };
        sw.binding.kind = "ngspice_model";
        sw.binding.card_template = "{REF} {PIN:1} {PIN:2} {PIN:C+} {PIN:C-} {MODEL}";
        sw.binding.model_name = "SW_IDEAL";
        list.push_back(std::move(sw));
    }
    {
        SymbolDefinition e;
        e.id = "builtin:source:E";
        e.name = "Voltage-Controlled Voltage Source";
        e.category = "source";
        e.ref_prefix = "E";
        e.domain = "analog";
        e.backend = "ngspice_primitive";
        e.bbox = {-20, -20, 40, 40};
        e.pins = {
            make_pin("OUT+", "OUT+", 20, -10, "right", "output"),
            make_pin("OUT-", "OUT-", 20, 10, "right", "output"),
            make_pin("IN+", "IN+", -20, -10, "left", "input"),
            make_pin("IN-", "IN-", -20, 10, "left", "input"),
        };
        e.binding.kind = "ngspice_primitive";
        e.binding.card_template = "{REF} {PIN:OUT+} {PIN:OUT-} {PIN:IN+} {PIN:IN-} {VALUE}";
        list.push_back(std::move(e));
    }
    {
        SymbolDefinition gnd;
        gnd.id = "builtin:power:GND";
        gnd.name = "Ground";
        gnd.category = "power";
        gnd.ref_prefix = "GND";
        gnd.domain = "analog";
        gnd.backend = "ngspice_primitive";
        gnd.bbox = {-10, 0, 20, 15};
        gnd.pins = {make_pin("1", "gnd", 0, 0, "top", "power", "analog")};
        gnd.binding.kind = "ngspice_primitive";
        gnd.binding.card_template = "";
        list.push_back(std::move(gnd));
    }
    {
        SymbolDefinition clk;
        clk.id = "builtin:digital:CLK";
        clk.name = "Digital Clock";
        clk.category = "digital";
        clk.ref_prefix = "CLK";
        clk.domain = "digital";
        clk.backend = "ngspice_primitive";
        clk.bbox = {-20, -15, 20, 30};
        clk.pins = {make_pin("out", "out", 0, 0, "right", "output", "digital")};
        clk.binding.kind = "ngspice_primitive";
        clk.binding.card_template = "{REF} {PIN:out} {VALUE}";
        list.push_back(std::move(clk));
    }
    {
        SymbolDefinition vl;
        vl.id = "builtin:digital:VERILOG";
        vl.name = "Verilog Block";
        vl.category = "digital";
        vl.ref_prefix = "U";
        vl.domain = "digital";
        vl.backend = "verilator_dcosim";
        vl.bbox = {-40, -30, 80, 60};
        vl.binding.kind = "verilator_dcosim";
        vl.binding.top_module = "module";
        list.push_back(std::move(vl));
    }

    append_extended_builtin_symbols(list);
    return list;
}

} // namespace

bool is_safe_identifier(const std::string& s) noexcept {
    if (s.empty() || !is_ident_start(static_cast<unsigned char>(s[0]))) return false;
    for (unsigned char c : s) {
        if (!is_ident_char(c)) return false;
    }
    return true;
}

bool is_safe_relative_path(const std::string& p) noexcept {
    if (p.empty()) return false;
    std::filesystem::path fp(p);
    if (fp.is_absolute() || fp.has_root_name() || fp.has_root_directory()) return false;
    for (const auto& part : fp) {
        if (part == "..") return false;
    }
    return true;
}

Symbol SymbolDefinition::to_legacy_symbol() const {
    Symbol sym;
    sym.id = id;
    sym.name = name;
    sym.spice_prefix = ref_prefix;
    for (const auto& p : pins) {
        Pin lp;
        lp.id = p.id;
        lp.name = p.name;
        lp.local_pos = {p.x, p.y};
        if (p.domain == "digital") lp.domain = SignalDomain::Digital;
        else if (p.direction == "power" && id == "builtin:power:GND") lp.domain = SignalDomain::Ground;
        else if (p.direction == "power") lp.domain = SignalDomain::Power;
        else lp.domain = SignalDomain::Analog;

        if (p.direction == "input") lp.direction = PinDirection::Input;
        else if (p.direction == "output") lp.direction = PinDirection::Output;
        else if (p.direction == "inout") lp.direction = PinDirection::Inout;
        else lp.direction = PinDirection::Passive;

        lp.bit_width = p.width;
        lp.bridge = p.bridge;
        sym.pins.push_back(std::move(lp));
    }
    return sym;
}

nlohmann::ordered_json SymbolDefinition::to_json() const {
    using nlohmann::ordered_json;
    ordered_json j;
    j["schema_version"] = schema_version;
    j["id"] = id;
    j["name"] = name;
    if (!base_symbol_id.empty()) j["base_symbol_id"] = base_symbol_id;
    j["category"] = category;
    j["description"] = description;
    j["tags"] = tags;
    j["ref_prefix"] = ref_prefix;
    j["domain"] = domain;
    j["backend"] = backend;
    j["origin"] = {{"x", origin.x}, {"y", origin.y}};
    j["bbox"] = {{"x", bbox.x}, {"y", bbox.y}, {"w", bbox.w}, {"h", bbox.h}};
    j["allow_rotate"] = allow_rotate;
    j["allow_mirror"] = allow_mirror;

    ordered_json jprims = ordered_json::array();
    for (const auto& pr : primitives) jprims.push_back(primitive_to_json(pr));
    j["primitives"] = std::move(jprims);

    ordered_json jpins = ordered_json::array();
    for (const auto& p : pins) {
        ordered_json jp = {
            {"id", p.id},
            {"name", p.name},
            {"x", p.x},
            {"y", p.y},
            {"orientation", p.orientation},
            {"direction", p.direction},
            {"domain", p.domain},
            {"width", p.width},
            {"msb", p.msb},
            {"lsb", p.lsb},
            {"show_name", p.show_name},
            {"show_pin_number", p.show_pin_number},
        };
        if (p.bridge) jp["bridge"] = detail::bridge_to_json(*p.bridge);
        jpins.push_back(std::move(jp));
    }
    j["pins"] = std::move(jpins);

    ordered_json jparams = ordered_json::array();
    for (const auto& pr : params) {
        ordered_json jp = {
            {"name", pr.name},
            {"type", pr.type},
            {"default", pr.default_value},
            {"unit", pr.unit},
        };
        if (pr.min_val) jp["min"] = *pr.min_val;
        if (pr.max_val) jp["max"] = *pr.max_val;
        if (!pr.options.empty()) jp["options"] = pr.options;
        if (!pr.description.empty()) jp["description"] = pr.description;
        jp["show_on_schematic"] = pr.show_on_schematic;
        jparams.push_back(std::move(jp));
    }
    j["params"] = std::move(jparams);

    ordered_json jb;
    jb["kind"] = binding.kind;
    if (binding.kind == "ngspice_primitive" || binding.kind == "ngspice_model") {
        jb["card_template"] = binding.card_template;
        if (!binding.model_name.empty()) jb["model_name"] = binding.model_name;
        if (!binding.inline_model.empty()) jb["inline_model"] = binding.inline_model;
        if (!binding.model_file.empty()) jb["model_file"] = binding.model_file;
    } else if (binding.kind == "ngspice_subckt") {
        jb["subckt_name"] = binding.subckt_name;
        if (!binding.inline_subckt.empty()) jb["inline_subckt"] = binding.inline_subckt;
        if (!binding.subckt_file.empty()) jb["subckt_file"] = binding.subckt_file;
        jb["pin_order"] = binding.pin_order;
        ordered_json dp = ordered_json::object();
        for (const auto& [k, v] : binding.default_params) dp[k] = v;
        jb["default_params"] = std::move(dp);
    } else if (binding.kind == "verilator_dcosim") {
        jb["top_module"] = binding.top_module;
        if (!binding.inline_source.empty()) jb["inline_source"] = binding.inline_source;
        if (!binding.source_files.empty()) jb["source_files"] = binding.source_files;
        ordered_json jpm = ordered_json::array();
        for (const auto& m : binding.port_map) {
            jpm.push_back({
                {"pin_id", m.pin_id},
                {"port_name", m.port_name},
                {"msb", m.msb},
                {"lsb", m.lsb},
            });
        }
        jb["port_map"] = std::move(jpm);
        ordered_json mp = ordered_json::object();
        for (const auto& [k, v] : binding.module_params) mp[k] = v;
        jb["module_params"] = std::move(mp);
        jb["clk_hint_hz"] = binding.clk_hint_hz;
        if (binding.bridge) jb["bridge"] = detail::bridge_to_json(*binding.bridge);
    }
    j["binding"] = std::move(jb);
    return j;
}

SymbolDefinition SymbolDefinition::from_json(const nlohmann::ordered_json& j) {
    if (!j.is_object()) {
        throw std::runtime_error("Symbol definition JSON must be an object");
    }
    SymbolDefinition s;
    s.schema_version = j.value("schema_version", kCurrentSchemaVersion);
    s.id = j.value("id", "");
    s.name = j.value("name", "");
    s.base_symbol_id = j.value("base_symbol_id", "");
    s.category = j.value("category", "");
    s.description = j.value("description", "");
    if (j.contains("tags") && j.at("tags").is_array()) {
        for (const auto& t : j.at("tags")) s.tags.push_back(t.get<std::string>());
    }
    s.ref_prefix = j.value("ref_prefix", "");
    s.domain = j.value("domain", "analog");
    s.backend = j.value("backend", "ngspice_primitive");
    if (j.contains("origin")) s.origin = detail::point_from_json(j.at("origin"));
    if (j.contains("bbox")) {
        const auto& b = j.at("bbox");
        s.bbox = {b.value("x", 0.0), b.value("y", 0.0), b.value("w", 0.0), b.value("h", 0.0)};
    }
    s.allow_rotate = j.value("allow_rotate", true);
    s.allow_mirror = j.value("allow_mirror", true);

    if (j.contains("primitives") && j.at("primitives").is_array()) {
        for (const auto& jp : j.at("primitives")) s.primitives.push_back(primitive_from_json(jp));
    }
    if (j.contains("pins") && j.at("pins").is_array()) {
        for (const auto& jp : j.at("pins")) {
            SymbolPin p;
            p.id = jp.value("id", "");
            p.name = jp.value("name", "");
            p.x = jp.value("x", 0);
            p.y = jp.value("y", 0);
            p.orientation = jp.value("orientation", "left");
            p.direction = jp.value("direction", "passive");
            p.domain = jp.value("domain", "analog");
            p.width = jp.value("width", 1);
            p.msb = jp.value("msb", 0);
            p.lsb = jp.value("lsb", 0);
            p.show_name = jp.value("show_name", true);
            p.show_pin_number = jp.value("show_pin_number", false);
            if (jp.contains("bridge") && jp.at("bridge").is_object()) {
                p.bridge = detail::bridge_from_json(jp.at("bridge"));
            }
            s.pins.push_back(std::move(p));
        }
    }
    if (j.contains("params") && j.at("params").is_array()) {
        for (const auto& jp : j.at("params")) {
            SymbolParam pr;
            pr.name = jp.value("name", "");
            pr.type = jp.value("type", "string");
            if (jp.contains("default")) {
                pr.default_value = jp.at("default").is_string()
                    ? jp.at("default").get<std::string>()
                    : jp.at("default").dump();
            }
            pr.unit = jp.value("unit", "");
            if (jp.contains("min") && jp.at("min").is_number()) pr.min_val = jp.at("min").get<double>();
            if (jp.contains("max") && jp.at("max").is_number()) pr.max_val = jp.at("max").get<double>();
            if (jp.contains("options") && jp.at("options").is_array()) {
                for (const auto& o : jp.at("options")) pr.options.push_back(o.get<std::string>());
            }
            pr.description = jp.value("description", "");
            pr.show_on_schematic = jp.value("show_on_schematic", true);
            s.params.push_back(std::move(pr));
        }
    }
    if (j.contains("binding") && j.at("binding").is_object()) {
        const auto& jb = j.at("binding");
        s.binding.kind = jb.value("kind", s.backend);
        s.binding.card_template = jb.value("card_template", "");
        s.binding.model_name = jb.value("model_name", "");
        s.binding.inline_model = jb.value("inline_model", "");
        s.binding.model_file = jb.value("model_file", "");
        s.binding.subckt_name = jb.value("subckt_name", "");
        s.binding.inline_subckt = jb.value("inline_subckt", "");
        s.binding.subckt_file = jb.value("subckt_file", "");
        if (jb.contains("pin_order") && jb.at("pin_order").is_array()) {
            for (const auto& po : jb.at("pin_order")) s.binding.pin_order.push_back(po.get<std::string>());
        }
        if (jb.contains("default_params") && jb.at("default_params").is_object()) {
            for (auto it = jb.at("default_params").begin(); it != jb.at("default_params").end(); ++it) {
                s.binding.default_params[it.key()] = it.value().is_string()
                    ? it.value().get<std::string>() : it.value().dump();
            }
        }
        s.binding.top_module = jb.value("top_module", "");
        s.binding.inline_source = jb.value("inline_source", "");
        if (jb.contains("source_files") && jb.at("source_files").is_array()) {
            for (const auto& sf : jb.at("source_files")) s.binding.source_files.push_back(sf.get<std::string>());
        }
        if (jb.contains("port_map") && jb.at("port_map").is_array()) {
            for (const auto& pm : jb.at("port_map")) {
                PortMapEntry e;
                e.pin_id = pm.value("pin_id", "");
                e.port_name = pm.value("port_name", "");
                e.msb = pm.value("msb", 0);
                e.lsb = pm.value("lsb", 0);
                s.binding.port_map.push_back(std::move(e));
            }
        }
        if (jb.contains("module_params") && jb.at("module_params").is_object()) {
            for (auto it = jb.at("module_params").begin(); it != jb.at("module_params").end(); ++it) {
                s.binding.module_params[it.key()] = it.value().is_string()
                    ? it.value().get<std::string>() : it.value().dump();
            }
        }
        s.binding.clk_hint_hz = jb.value("clk_hint_hz", 0.0);
        if (jb.contains("bridge") && jb.at("bridge").is_object()) {
            s.binding.bridge = detail::bridge_from_json(jb.at("bridge"));
        }
    }
    return s;
}

std::vector<ToolDiagnostic> validate_bridge_params(const BridgeParams& b,
                                                   const std::string& instance_id,
                                                   const std::string& pin_id) {
    std::vector<ToolDiagnostic> diags;
    auto err = [&](const std::string& msg, const std::string& sug) {
        diags.push_back({"error", "INVALID_BRIDGE_CONFIG", msg, instance_id, pin_id, "", sug});
    };
    if (!std::isfinite(b.vil) || !std::isfinite(b.vih) || !(b.vil < b.vih)) {
        err("Bridge thresholds vil/vih must be finite with vil < vih.", "Set vil < vih (e.g. 0.8 and 2.0).");
    }
    if (!std::isfinite(b.vol) || !std::isfinite(b.voh) || !(b.vol < b.voh)) {
        err("Bridge outputs vol/voh must be finite with vol < voh.", "Set vol < voh (e.g. 0.0 and 3.3).");
    }
    if (!std::isfinite(b.t_rise) || !std::isfinite(b.t_fall) || b.t_rise <= 0.0 || b.t_fall <= 0.0) {
        err("Bridge t_rise and t_fall must be finite and > 0.", "Use positive transition times (e.g. 1e-9).");
    }
    if (!std::isfinite(b.r_out) || b.r_out < 0.0) {
        err("Bridge r_out must be finite and >= 0.", "Set r_out >= 0 (50 Ohm typical, 0 disables series resistor).");
    }
    if (!std::isfinite(b.rise_delay) || !std::isfinite(b.fall_delay) || b.rise_delay < 0.0 || b.fall_delay < 0.0) {
        err("Bridge delays must be finite and >= 0.", "Use non-negative delay values.");
    }
    return diags;
}

std::vector<ToolDiagnostic> validate_symbol(const SymbolDefinition& sym) {
    std::vector<ToolDiagnostic> diags;
    auto err = [&](const std::string& code, const std::string& msg,
                   const std::string& pin_id = {}, const std::string& sug = {}) {
        diags.push_back({"error", code, msg, sym.id, pin_id, "", sug});
    };

    if (sym.schema_version != SymbolDefinition::kCurrentSchemaVersion) {
        err("INVALID_SCHEMA", "Unsupported symbol schema_version; expected 1.");
    }
    if (!is_valid_symbol_id(sym.id)) {
        err("INVALID_SCHEMA", "Invalid symbol id: '" + sym.id + "'.", "",
            "Use ASCII identifier characters with optional '.', ':', '-' (e.g. 'ws:opamp:tl072').");
    }
    if (!sym.base_symbol_id.empty() && !is_valid_symbol_id(sym.base_symbol_id)) {
        err("INVALID_SCHEMA", "Invalid base_symbol_id: '" + sym.base_symbol_id + "'.");
    }
    if (sym.name.empty()) {
        err("INVALID_SCHEMA", "Symbol name cannot be empty.");
    }
    if (!is_safe_identifier(sym.ref_prefix)) {
        err("INVALID_SCHEMA", "Invalid ref_prefix: '" + sym.ref_prefix + "'.", "",
            "Use ^[A-Za-z_][A-Za-z0-9_]*$ (e.g. 'U', 'R', 'X').");
    }
    if (!is_one_of(sym.domain, {"analog", "digital", "mixed"})) {
        err("INVALID_SCHEMA", "Invalid domain: '" + sym.domain + "'. Expected analog|digital|mixed.");
    }
    if (!is_one_of(sym.backend, {"ngspice_primitive", "ngspice_model", "ngspice_subckt", "verilator_dcosim"})) {
        err("INVALID_SCHEMA", "Invalid backend: '" + sym.backend + "'.");
    }
    if (sym.binding.kind != sym.backend) {
        err("INVALID_SCHEMA", "binding.kind ('" + sym.binding.kind + "') must match backend ('" + sym.backend + "').");
    }
    if (sym.bbox.w < 0.0 || sym.bbox.h < 0.0) {
        err("INVALID_SCHEMA", "bbox width and height must be non-negative.");
    }

    for (const auto& pr : sym.primitives) {
        if (!is_one_of(pr.type, {"line", "polyline", "rect", "circle", "ellipse", "arc", "polygon", "text"})) {
            err("INVALID_SCHEMA", "Invalid primitive type: '" + pr.type + "'.");
        }
        if (!is_one_of(pr.stroke_style, {"solid", "dash", "dot"})) {
            err("INVALID_SCHEMA", "Invalid primitive stroke_style: '" + pr.stroke_style + "'.");
        }
        if (!is_one_of(pr.color_role, {"body", "accent", "muted", "pin"})) {
            err("INVALID_SCHEMA", "Invalid primitive color_role: '" + pr.color_role + "'.");
        }
        if (!is_one_of(pr.fill, {"none", "body", "accent"})) {
            err("INVALID_SCHEMA", "Invalid primitive fill: '" + pr.fill + "'.");
        }
        if (pr.stroke_width < 0.0) {
            err("INVALID_SCHEMA", "Primitive stroke_width must be >= 0.");
        }
    }

    std::set<std::string> pin_ids;
    for (const auto& p : sym.pins) {
        if (p.id.empty()) {
            err("INVALID_SCHEMA", "Pin id cannot be empty.");
        } else if (!pin_ids.insert(p.id).second) {
            err("INVALID_SCHEMA", "Duplicate pin id: '" + p.id + "'.", p.id);
        }
        if (p.name.empty()) {
            err("INVALID_SCHEMA", "Pin name cannot be empty.", p.id);
        }
        if (!is_one_of(p.orientation, {"left", "right", "top", "bottom"})) {
            err("INVALID_SCHEMA", "Invalid pin orientation: '" + p.orientation + "'.", p.id);
        }
        if (!is_one_of(p.direction, {"input", "output", "inout", "power", "passive"})) {
            err("INVALID_SCHEMA", "Invalid pin direction: '" + p.direction + "'.", p.id);
        }
        if (!is_one_of(p.domain, {"analog", "digital"})) {
            err("INVALID_SCHEMA", "Invalid pin domain: '" + p.domain + "'.", p.id);
        }
        if (p.width < 1) {
            err("INVALID_SCHEMA", "Pin width must be >= 1.", p.id);
        }
        if (p.width > 1 && std::abs(p.msb - p.lsb) + 1 != p.width) {
            err("INVALID_SCHEMA", "Pin width does not match |msb - lsb| + 1.", p.id);
        }
        if (p.bridge) {
            auto bd = validate_bridge_params(*p.bridge, sym.id, p.id);
            diags.insert(diags.end(), bd.begin(), bd.end());
        }
    }

    std::set<std::string> param_names;
    for (const auto& pr : sym.params) {
        if (!is_safe_identifier(pr.name)) {
            err("INVALID_SCHEMA", "Invalid parameter name: '" + pr.name + "'.");
        } else if (!param_names.insert(pr.name).second) {
            err("INVALID_SCHEMA", "Duplicate parameter name: '" + pr.name + "'.");
        }
        if (!is_one_of(pr.type, {"string", "float", "int", "bool", "enum"})) {
            err("INVALID_SCHEMA", "Invalid parameter type: '" + pr.type + "'.");
        }
        if (pr.min_val && pr.max_val && *pr.min_val > *pr.max_val) {
            err("INVALID_SCHEMA", "Parameter min exceeds max for '" + pr.name + "'.");
        }
    }

    if (sym.binding.kind == "ngspice_primitive" || sym.binding.kind == "ngspice_model") {
        if (!sym.binding.model_file.empty() && !is_safe_relative_path(sym.binding.model_file)) {
            err("PATH_TRAVERSAL", "binding.model_file must be a workspace-relative path without '..'.");
        }
    } else if (sym.binding.kind == "ngspice_subckt") {
        if (!is_safe_identifier(sym.binding.subckt_name)) {
            err("INVALID_SCHEMA", "binding.subckt_name must be a valid identifier: '" + sym.binding.subckt_name + "'.");
        }
        if (!sym.binding.subckt_file.empty() && !is_safe_relative_path(sym.binding.subckt_file)) {
            err("PATH_TRAVERSAL", "binding.subckt_file must be a workspace-relative path without '..'.");
        }
        if (sym.binding.inline_subckt.empty() && sym.binding.subckt_file.empty()) {
            err("MISSING_MODEL_FILE", "ngspice_subckt requires either subckt_file or inline_subckt.");
        }
        if (sym.binding.pin_order.size() != sym.pins.size()) {
            err("SUBCKT_PIN_MISMATCH", "binding.pin_order length must match symbol pin count.");
        }
        std::set<std::string> used_po;
        for (const auto& pid : sym.binding.pin_order) {
            if (pin_ids.find(pid) == pin_ids.end()) {
                err("SUBCKT_PIN_MISMATCH", "binding.pin_order references unknown pin '" + pid + "'.", pid);
            }
            if (!used_po.insert(pid).second) {
                err("SUBCKT_PIN_MISMATCH", "binding.pin_order maps pin '" + pid + "' more than once.", pid);
            }
        }
    } else if (sym.binding.kind == "verilator_dcosim") {
        if (!is_safe_identifier(sym.binding.top_module)) {
            err("INVALID_SCHEMA", "binding.top_module must be a valid identifier: '" + sym.binding.top_module + "'.");
        }
        for (const auto& sf : sym.binding.source_files) {
            if (!is_safe_relative_path(sf)) {
                err("PATH_TRAVERSAL", "binding.source_files entry must be workspace-relative without '..': " + sf);
            }
        }
        for (const auto& pm : sym.binding.port_map) {
            if (pin_ids.find(pm.pin_id) == pin_ids.end()) {
                err("VERILOG_PORT_MISMATCH", "binding.port_map references unknown pin '" + pm.pin_id + "'.", pm.pin_id);
            }
            if (!is_safe_identifier(pm.port_name)) {
                err("INVALID_SCHEMA", "Invalid Verilog port_name: '" + pm.port_name + "'.", pm.pin_id);
            }
        }
        if (sym.binding.clk_hint_hz < 0.0) {
            err("INVALID_SCHEMA", "binding.clk_hint_hz must be >= 0.");
        }
        if (sym.binding.bridge) {
            auto bd = validate_bridge_params(*sym.binding.bridge, sym.id);
            diags.insert(diags.end(), bd.begin(), bd.end());
        }
    }

    return diags;
}

const std::vector<SymbolDefinition>& builtin_symbols() {
    static const std::vector<SymbolDefinition> kBuiltins = build_builtin_registry();
    return kBuiltins;
}

std::string resolve_builtin_alias(const std::string& symbol_id) {
    if (symbol_id.rfind("builtin:", 0) == 0 || symbol_id.rfind("ws:", 0) == 0) {
        return symbol_id;
    }
    for (const auto& b : builtin_symbols()) {
        auto pos = b.id.rfind(':');
        if (pos != std::string::npos && b.id.substr(pos + 1) == symbol_id) {
            return b.id;
        }
    }
    return symbol_id;
}

const SymbolDefinition* find_builtin_symbol(const std::string& symbol_id) noexcept {
    const std::string resolved = resolve_builtin_alias(symbol_id);
    for (const auto& b : builtin_symbols()) {
        if (b.id == resolved) return &b;
    }
    return nullptr;
}

} // namespace mixsim::core

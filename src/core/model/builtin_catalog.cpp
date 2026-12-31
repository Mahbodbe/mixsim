#include "core/model/symbol_definition.hpp"

#include <algorithm>
#include <cmath>
#include <string>
#include <utility>
#include <vector>

namespace mixsim::core {

namespace {

SymbolPin mk_pin(const std::string& id, const std::string& name, int x, int y,
                 const std::string& orient, const std::string& dir,
                 const std::string& domain = "analog", bool show_name = true,
                 int width = 1, int msb = 0, int lsb = 0,
                 bool show_pin_number = true) {
    SymbolPin p;
    p.id = id;
    p.name = name;
    p.x = x;
    p.y = y;
    p.orientation = orient;
    p.direction = dir;
    p.domain = domain;
    p.width = width;
    p.msb = msb;
    p.lsb = lsb;
    p.show_name = show_name;
    p.show_pin_number = show_pin_number;
    return p;
}

SymbolParam mk_param(const std::string& name, const std::string& type,
                     const std::string& def, const std::string& unit = "",
                     const std::string& desc = "", bool show = false) {
    SymbolParam pr;
    pr.name = name;
    pr.type = type;
    pr.default_value = def;
    pr.unit = unit;
    pr.description = desc;
    pr.show_on_schematic = show;
    return pr;
}

SymbolPrimitive mk_line(double x1, double y1, double x2, double y2,
                        const std::string& role = "body", double width = 1.6,
                        const std::string& style = "solid") {
    SymbolPrimitive pr;
    pr.type = "line";
    pr.x1 = x1; pr.y1 = y1; pr.x2 = x2; pr.y2 = y2;
    pr.color_role = role;
    pr.stroke_width = width;
    pr.stroke_style = style;
    return pr;
}

SymbolPrimitive mk_poly(std::vector<PointF> pts, bool closed = false,
                        const std::string& fill = "none",
                        const std::string& role = "body", double width = 1.6,
                        const std::string& style = "solid") {
    SymbolPrimitive pr;
    pr.type = closed ? "polygon" : "polyline";
    pr.points = std::move(pts);
    pr.fill = fill;
    pr.color_role = role;
    pr.stroke_width = width;
    pr.stroke_style = style;
    return pr;
}

SymbolPrimitive mk_rect(double x, double y, double w, double h,
                        const std::string& fill = "body",
                        const std::string& role = "body", double width = 1.6,
                        const std::string& style = "solid") {
    SymbolPrimitive pr;
    pr.type = "rect";
    pr.x = x; pr.y = y; pr.w = w; pr.h = h;
    pr.fill = fill;
    pr.color_role = role;
    pr.stroke_width = width;
    pr.stroke_style = style;
    return pr;
}

SymbolPrimitive mk_circle(double x, double y, double r,
                          const std::string& fill = "none",
                          const std::string& role = "body", double width = 1.6,
                          const std::string& style = "solid") {
    SymbolPrimitive pr;
    pr.type = "circle";
    pr.x = x; pr.y = y; pr.r = r;
    pr.fill = fill;
    pr.color_role = role;
    pr.stroke_width = width;
    pr.stroke_style = style;
    return pr;
}

SymbolPrimitive mk_arc(double x, double y, double r, double start_deg, double span_deg,
                       const std::string& role = "body", double width = 1.6) {
    SymbolPrimitive pr;
    pr.type = "arc";
    pr.x = x; pr.y = y; pr.r = r;
    pr.start_deg = start_deg;
    pr.span_deg = span_deg;
    pr.color_role = role;
    pr.stroke_width = width;
    return pr;
}

SymbolPrimitive mk_text(double x, double y, const std::string& txt, double size = 7.5,
                        const std::string& role = "body") {
    SymbolPrimitive pr;
    pr.type = "text";
    pr.x = x; pr.y = y;
    pr.text = txt;
    pr.font_size = size;
    pr.color_role = role;
    pr.stroke_width = 1.0;
    return pr;
}

// Helper to sample a quadratic Bezier curve into polyline points (for ANSI OR/XOR gates).
std::vector<PointF> quad_pts(PointF p0, PointF p1, PointF p2, int steps = 10) {
    std::vector<PointF> pts;
    pts.reserve(static_cast<std::size_t>(steps + 1));
    for (int i = 0; i <= steps; ++i) {
        const double t = static_cast<double>(i) / steps;
        const double mt = 1.0 - t;
        pts.push_back({
            mt * mt * p0.x + 2.0 * mt * t * p1.x + t * t * p2.x,
            mt * mt * p0.y + 2.0 * mt * t * p1.y + t * t * p2.y,
        });
    }
    return pts;
}

void compute_bbox(SymbolDefinition& s) {
    bool has = false;
    double x0 = 0, y0 = 0, x1 = 0, y1 = 0;
    auto add = [&](double x, double y) {
        if (!has) { x0 = x1 = x; y0 = y1 = y; has = true; }
        else {
            x0 = std::min(x0, x); y0 = std::min(y0, y);
            x1 = std::max(x1, x); y1 = std::max(y1, y);
        }
    };
    for (const auto& p : s.pins) add(p.x, p.y);
    for (const auto& pr : s.primitives) {
        if (pr.type == "line") {
            add(pr.x1.value_or(0), pr.y1.value_or(0));
            add(pr.x2.value_or(0), pr.y2.value_or(0));
        } else if (pr.type == "rect") {
            const double x = pr.x.value_or(0), y = pr.y.value_or(0);
            add(x, y); add(x + pr.w.value_or(0), y + pr.h.value_or(0));
        } else if (pr.type == "circle" || pr.type == "ellipse" || pr.type == "arc") {
            const double x = pr.x.value_or(0), y = pr.y.value_or(0);
            const double rx = pr.r.value_or(pr.rx.value_or(8));
            const double ry = pr.r.value_or(pr.ry.value_or(rx));
            add(x - rx, y - ry); add(x + rx, y + ry);
        } else if (pr.type == "polyline" || pr.type == "polygon") {
            for (const auto& pt : pr.points) add(pt.x, pt.y);
        }
    }
    if (!has) s.bbox = {-20, -20, 40, 40};
    else s.bbox = {x0, y0, std::max(10.0, x1 - x0), std::max(10.0, y1 - y0)};
}

SymbolDefinition base_sym(const std::string& id, const std::string& category,
                          const std::string& name, const std::string& prefix,
                          const std::string& domain, const std::string& backend,
                          const std::string& desc, std::vector<std::string> tags) {
    SymbolDefinition s;
    s.id = "builtin:" + category + ":" + id;
    s.name = name;
    s.category = category;
    s.ref_prefix = prefix;
    s.domain = domain;
    s.backend = backend;
    s.description = desc;
    s.tags = std::move(tags);
    s.binding.kind = backend;
    return s;
}

SymbolDefinition make_diode_variant(
    const std::string& id, const std::string& name, const std::string& desc,
    std::vector<std::string> tags, const std::string& model_name,
    const std::string& inline_model, const std::vector<SymbolPrimitive>& extra_prims,
    const std::vector<SymbolParam>& params) {
    auto s = base_sym(id, "semiconductor", name, "D", "analog", "ngspice_model", desc, std::move(tags));
    // Pin order: 1=A (anode), 2=K (cathode)
    s.pins = {
        mk_pin("a", "A", 0, 0, "left", "passive", "analog", false, 1, 0, 0, true),
        mk_pin("k", "K", 40, 0, "right", "passive", "analog", false, 1, 0, 0, true),
    };
    s.primitives = {
        mk_line(0, 0, 14, 0, "body", 1.6),
        mk_poly({{14, -8}, {14, 8}, {26, 0}}, true, "none", "body", 1.6),
        mk_line(26, -8, 26, 8, "body", 1.6),
        mk_line(26, 0, 40, 0, "body", 1.6),
    };
    for (const auto& ep : extra_prims) s.primitives.push_back(ep);
    s.params = params;
    s.binding.card_template = "{REF} {PIN:a} {PIN:k} {MODEL}";
    s.binding.model_name = model_name;
    s.binding.inline_model = inline_model;
    compute_bbox(s);
    return s;
}

// ANSI/IEEE distinctive-shape 2-input logic gates (AND, OR, NAND, NOR, XOR, XNOR).
SymbolDefinition make_gate_2in(const std::string& id, const std::string& name,
                              const std::string& spice_mod, const std::string& shape,
                              const std::string& desc, bool inverted,
                              std::vector<std::string> tags) {
    auto s = base_sym(id, "digital", name, "A", "digital", "ngspice_primitive", desc, std::move(tags));
    // Pin order: 1=A, 2=B, 3=Y
    s.pins = {
        mk_pin("a", "A", -30, -10, "left", "input", "digital", false, 1, 0, 0, true),
        mk_pin("b", "B", -30, 10, "left", "input", "digital", false, 1, 0, 0, true),
        mk_pin("y", "Y", 30, 0, "right", "output", "digital", false, 1, 0, 0, true),
    };

    const double out_x = inverted ? 16.0 : 16.0;
    if (shape == "and") {
        // Flat back at x=-18, semicircular front centered at (0,0) with r=16.
        constexpr double kPi = 3.14159265358979323846;
        std::vector<PointF> body = {{-18, -16}, {0, -16}};
        for (int i = 1; i < 16; ++i) {
            const double ang = kPi * 0.5 - kPi * i / 16.0;
            body.push_back({16.0 * std::cos(ang), -16.0 * std::sin(ang)});
        }
        body.push_back({0, 16});
        body.push_back({-18, 16});
        s.primitives = {
            mk_line(-30, -10, -18, -10, "pin", 1.3),
            mk_line(-30, 10, -18, 10, "pin", 1.3),
            mk_poly(std::move(body), true, "body", "body", 1.6),
        };
    } else {
        // OR / XOR curved shield shape.
        const bool is_xor = (shape == "xor");
        std::vector<PointF> body;
        auto top_c = quad_pts({-18, -16}, {4, -16}, {out_x, 0}, 10);
        auto bot_c = quad_pts({out_x, 0}, {4, 16}, {-18, 16}, 10);
        auto back_c = quad_pts({-18, 16}, {-10, 0}, {-18, -16}, 10);
        body.insert(body.end(), top_c.begin(), top_c.end());
        body.insert(body.end(), bot_c.begin() + 1, bot_c.end());
        body.insert(body.end(), back_c.begin() + 1, back_c.end() - 1);

        const double lead_end = is_xor ? -18.5 : -14.5;
        s.primitives = {
            mk_line(-30, -10, lead_end, -10, "pin", 1.3),
            mk_line(-30, 10, lead_end, 10, "pin", 1.3),
            mk_poly(std::move(body), true, "body", "body", 1.6),
        };
        if (is_xor) {
            auto xor_arc = quad_pts({-23, 16}, {-15, 0}, {-23, -16}, 10);
            s.primitives.push_back(mk_poly(std::move(xor_arc), false, "none", "body", 1.6));
        }
    }

    if (inverted) {
        s.primitives.push_back(mk_circle(20, 0, 4, "none", "body", 1.6));
        s.primitives.push_back(mk_line(24, 0, 30, 0, "pin", 1.3));
    } else {
        s.primitives.push_back(mk_line(16, 0, 30, 0, "pin", 1.3));
    }
    s.params = {
        mk_param("rise_delay", "string", "1n", "s", "Output rising propagation delay"),
        mk_param("fall_delay", "string", "1n", "s", "Output falling propagation delay"),
        mk_param("input_load", "string", "1p", "F", "Equivalent input capacitance"),
    };
    s.binding.card_template = "{REF} [{PIN:a} {PIN:b}] {PIN:y} {MODEL}";
    s.binding.model_name = spice_mod + "_mod";
    s.binding.inline_model = ".model " + spice_mod + "_mod " + spice_mod + "(rise_delay=1n fall_delay=1n input_load=1p)";
    compute_bbox(s);
    return s;
}

SymbolDefinition make_gate_1in(const std::string& id, const std::string& name,
                              const std::string& spice_mod, const std::string& desc,
                              bool inverted, std::vector<std::string> tags) {
    auto s = base_sym(id, "digital", name, "A", "digital", "ngspice_primitive", desc, std::move(tags));
    // Pin order: 1=A, 2=Y
    s.pins = {
        mk_pin("a", "A", -30, 0, "left", "input", "digital", false, 1, 0, 0, true),
        mk_pin("y", "Y", 30, 0, "right", "output", "digital", false, 1, 0, 0, true),
    };
    s.primitives = {
        mk_line(-30, 0, -14, 0, "pin", 1.3),
        mk_poly({{-14, -14}, {-14, 14}, {14, 0}}, true, "body", "body", 1.6),
    };
    if (inverted) {
        s.primitives.push_back(mk_circle(18, 0, 4, "none", "body", 1.6));
        s.primitives.push_back(mk_line(22, 0, 30, 0, "pin", 1.3));
    } else {
        s.primitives.push_back(mk_line(14, 0, 30, 0, "pin", 1.3));
    }
    s.params = {
        mk_param("rise_delay", "string", "1n", "s", "Output rising propagation delay"),
        mk_param("fall_delay", "string", "1n", "s", "Output falling propagation delay"),
        mk_param("input_load", "string", "1p", "F", "Equivalent input capacitance"),
    };
    s.binding.card_template = "{REF} {PIN:a} {PIN:y} {MODEL}";
    s.binding.model_name = spice_mod + "_mod";
    s.binding.inline_model = ".model " + spice_mod + "_mod " + spice_mod + "(rise_delay=1n fall_delay=1n input_load=1p)";
    compute_bbox(s);
    return s;
}

} // namespace

void append_extended_builtin_symbols(std::vector<SymbolDefinition>& out) {
    // =========================================================================
    // PASSIVES
    // =========================================================================
    {
        auto s = base_sym("C_POL", "passive", "Polarized Capacitor", "C", "analog", "ngspice_primitive",
                          "Electrolytic or tantalum polarized capacitor with optional initial voltage.",
                          {"capacitor", "electrolytic", "polarized", "passive"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard polarized capacitor: flat positive plate + convex-up curved negative plate.
        s.primitives = {
            mk_line(0, 0, 0, 16),
            mk_line(-11, 16, 11, 16),
            mk_arc(0, 42, 20, 56.6, 66.8),
            mk_line(0, 22, 0, 40),
            mk_line(-8, 9, -4, 9, "accent", 1.3),
            mk_line(-6, 7, -6, 11, "accent", 1.3),
        };
        s.params = {
            mk_param("value", "string", "10u", "F", "Capacitance", true),
            mk_param("ic", "string", "", "V", "Initial capacitor voltage for transient analysis"),
            mk_param("m", "float", "1", "", "Parallel multiplier"),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} {VALUE} {PARAMS}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("POT", "passive", "Potentiometer", "X", "analog", "ngspice_subckt",
                          "3-terminal resistive potentiometer with adjustable wiper position (0.001..0.999).",
                          {"potentiometer", "variable", "resistor", "wiper", "passive"});
        // Pin order: 1, W (wiper), 2
        s.pins = {
            mk_pin("1", "1", 0, -30, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("W", "W", 20, 0, "right", "passive", "analog", true, 1, 0, 0, true),
            mk_pin("2", "2", 0, 30, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, -30, 0, -18),
            mk_poly({{0, -18}, {-6, -15}, {6, -9}, {-6, -3}, {6, 3}, {-6, 9}, {6, 15}, {0, 18}}),
            mk_line(0, 18, 0, 30),
            mk_line(20, 0, 10, 0, "accent", 1.5),
            mk_poly({{6, 0}, {12, -3.5}, {12, 3.5}}, true, "accent", "accent", 1.2),
        };
        s.params = {
            mk_param("R_TOTAL", "string", "10k", "Ohm", "End-to-end total resistance", true),
            mk_param("POS", "float", "0.5", "", "Wiper position from pin 2 (0.0 to 1.0)", true),
        };
        s.binding.subckt_name = "GEN_POT";
        s.binding.inline_subckt =
            ".subckt GEN_POT 1 W 2 PARAMS: R_TOTAL=10k POS=0.5\n"
            "Rtop 1 W {R_TOTAL*(1-POS)+1m}\n"
            "Rbot W 2 {R_TOTAL*POS+1m}\n"
            ".ends GEN_POT";
        s.binding.pin_order = {"1", "W", "2"};
        s.binding.default_params = {{"R_TOTAL", "10k"}, {"POS", "0.5"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("R_THERM", "passive", "Thermistor (NTC)", "R", "analog", "ngspice_primitive",
                          "Temperature-sensitive resistor with linear and quadratic temperature coefficients.",
                          {"thermistor", "ntc", "ptc", "temperature", "resistor"});
        s.pins = {
            mk_pin("1", "1", 0, 0, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "2", 40, 0, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard IEEE/IEC thermistor: resistor body with diagonal hockey-stick bar.
        s.primitives = {
            mk_line(0, 0, 8, 0),
            mk_rect(8, -6, 24, 12, "none"),
            mk_line(32, 0, 40, 0),
            mk_poly({{10, 10}, {28, -10}, {34, -10}}, false, "none", "accent", 1.3),
            mk_text(30, 11, "-t°", 6.0, "accent"),
        };
        s.params = {
            mk_param("value", "string", "10k", "Ohm", "Nominal resistance at 27 C", true),
            mk_param("tc1", "string", "-0.04", "1/C", "First-order temperature coefficient"),
            mk_param("tc2", "string", "0.0005", "1/C^2", "Second-order temperature coefficient"),
            mk_param("temp", "string", "27", "C", "Instance operating temperature"),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} {VALUE} {PARAMS}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("FERRITE", "passive", "Ferrite Bead", "X", "analog", "ngspice_subckt",
                          "EMI suppression ferrite bead modeled as DC resistance with parallel L and AC loss.",
                          {"ferrite", "bead", "emi", "filter", "passive"});
        s.pins = {
            mk_pin("1", "1", 0, 0, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "2", 40, 0, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard ferrite bead parallelogram core threaded by conductor.
        s.primitives = {
            mk_line(0, 0, 12, 0),
            mk_poly({{10, 5}, {16, -8}, {30, -5}, {24, 8}}, true, "body", "body", 1.6),
            mk_line(28, 0, 40, 0),
        };
        s.params = {
            mk_param("L_BEAD", "string", "1u", "H", "Effective bead inductance", true),
            mk_param("R_DC", "string", "0.1", "Ohm", "DC winding resistance"),
            mk_param("R_AC", "string", "600", "Ohm", "AC loss resistance at target frequency"),
        };
        s.binding.subckt_name = "GEN_FERRITE";
        s.binding.inline_subckt =
            ".subckt GEN_FERRITE 1 2 PARAMS: L_BEAD=1u R_DC=0.1 R_AC=600\n"
            "Rdc 1 n1 {R_DC}\n"
            "L1 n1 2 {L_BEAD}\n"
            "Rac n1 2 {R_AC}\n"
            ".ends GEN_FERRITE";
        s.binding.pin_order = {"1", "2"};
        s.binding.default_params = {{"L_BEAD", "1u"}, {"R_DC", "0.1"}, {"R_AC", "600"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("XTAL", "passive", "Quartz Crystal", "X", "analog", "ngspice_subckt",
                          "Butterworth-Van Dyke (BVD) equivalent quartz crystal resonator.",
                          {"crystal", "xtal", "oscillator", "resonator", "passive"});
        s.pins = {
            mk_pin("1", "1", 0, 0, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "2", 40, 0, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 0, 12, 0),
            mk_line(12, -9, 12, 9),
            mk_rect(16, -9, 8, 18, "none"),
            mk_line(28, -9, 28, 9),
            mk_line(28, 0, 40, 0),
        };
        s.params = {
            mk_param("LM", "string", "10m", "H", "Motional inductance", true),
            mk_param("CM", "string", "20f", "F", "Motional capacitance"),
            mk_param("RM", "string", "30", "Ohm", "Motional ESR"),
            mk_param("C0", "string", "5p", "F", "Shunt package capacitance"),
        };
        s.binding.subckt_name = "GEN_XTAL";
        s.binding.inline_subckt =
            ".subckt GEN_XTAL 1 2 PARAMS: LM=10m CM=20f RM=30 C0=5p\n"
            "Lm 1 n1 {LM}\n"
            "Cm n1 n2 {CM}\n"
            "Rm n2 2 {RM}\n"
            "C0 1 2 {C0}\n"
            ".ends GEN_XTAL";
        s.binding.pin_order = {"1", "2"};
        s.binding.default_params = {{"LM", "10m"}, {"CM", "20f"}, {"RM", "30"}, {"C0", "5p"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("FUSE", "passive", "Fuse", "R", "analog", "ngspice_primitive",
                          "Ideal series fuse element modeled with low cold resistance.",
                          {"fuse", "protection", "passive"});
        s.pins = {
            mk_pin("1", "1", 0, 0, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "2", 40, 0, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard IEEE/ANSI S-curve fuse with terminal circles.
        s.primitives = {
            mk_line(0, 0, 8, 0),
            mk_circle(10, 0, 2, "none", "body", 1.4),
            mk_arc(15, 0, 5, 0, 180),
            mk_arc(25, 0, 5, 180, 180),
            mk_circle(30, 0, 2, "none", "body", 1.4),
            mk_line(32, 0, 40, 0),
        };
        s.params = {
            mk_param("value", "string", "0.05", "Ohm", "On-state fuse resistance", true),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} {VALUE}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("TLINE", "passive", "Transmission Line", "T", "analog", "ngspice_primitive",
                          "Lossless 4-terminal transmission line with characteristic impedance Z0 and delay TD.",
                          {"tline", "transmission", "coax", "rf", "delay"});
        // Pin order: 1+, 1-, 2+, 2-
        s.pins = {
            mk_pin("1+", "1+", -30, -10, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("1-", "1-", -30, 10, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2+", "2+", 30, -10, "right", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2-", "2-", 30, 10, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard twin-line / coaxial transmission line symbol.
        s.primitives = {
            mk_line(-30, -10, 30, -10),
            mk_line(-30, 10, 30, 10),
            mk_line(-14, -4, 14, -4, "accent", 1.3),
            mk_line(-14, 4, 14, 4, "accent", 1.3),
            mk_arc(-14, 0, 4, 90, 180, "accent", 1.3),
            mk_arc(14, 0, 4, -90, 180, "accent", 1.3),
            mk_text(0, 0, "Z0", 6.5, "accent"),
        };
        s.params = {
            mk_param("z0", "string", "50", "Ohm", "Characteristic impedance", true),
            mk_param("td", "string", "5n", "s", "One-way propagation delay", true),
        };
        s.binding.card_template = "{REF} {PIN:1+} {PIN:1-} {PIN:2+} {PIN:2-} z0={PARAM:z0} td={PARAM:td}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("SNUBBER", "passive", "RC Snubber", "X", "analog", "ngspice_subckt",
                          "Series resistor-capacitor snubber network for transient damping.",
                          {"snubber", "rc", "damping", "passive"});
        s.pins = {
            mk_pin("1", "1", -40, 0, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "2", 40, 0, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Drawn series R + C inside a dashed subcircuit frame.
        s.primitives = {
            mk_rect(-30, -14, 60, 28, "none", "muted", 1.0, "dash"),
            mk_line(-40, 0, -24, 0),
            mk_poly({{-24, 0}, {-21, -5}, {-17, 5}, {-13, -5}, {-9, 5}, {-6, 0}}),
            mk_line(-6, 0, 10, 0),
            mk_line(10, -8, 10, 8),
            mk_line(16, -8, 16, 8),
            mk_line(16, 0, 40, 0),
        };
        s.params = {
            mk_param("R", "string", "100", "Ohm", "Damping resistance", true),
            mk_param("C", "string", "10n", "F", "Snubber capacitance", true),
        };
        s.binding.subckt_name = "GEN_SNUBBER";
        s.binding.inline_subckt =
            ".subckt GEN_SNUBBER 1 2 PARAMS: R=100 C=10n\n"
            "R1 1 n1 {R}\n"
            "C1 n1 2 {C}\n"
            ".ends GEN_SNUBBER";
        s.binding.pin_order = {"1", "2"};
        s.binding.default_params = {{"R", "100"}, {"C", "10n"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("RC_LPF", "passive", "RC Low-Pass Filter", "X", "analog", "ngspice_subckt",
                          "First-order RC low-pass filter subcircuit (IN -> R -> OUT, C to GND).",
                          {"filter", "lowpass", "rc", "analog"});
        s.pins = {
            mk_pin("IN", "IN", -40, 0, "left", "input", "analog", true, 1, 0, 0, true),
            mk_pin("OUT", "OUT", 40, 0, "right", "output", "analog", true, 1, 0, 0, true),
            mk_pin("GND", "GND", 0, 30, "bottom", "power", "analog", true, 1, 0, 0, true),
        };
        // Standard RC low-pass schematic diagram inside dashed outline.
        s.primitives = {
            mk_rect(-28, -16, 56, 38, "none", "muted", 1.0, "dash"),
            mk_line(-40, 0, -22, 0),
            mk_poly({{-22, 0}, {-19, -5}, {-15, 5}, {-11, -5}, {-7, 5}, {-4, 0}}),
            mk_line(-4, 0, 40, 0),
            mk_circle(0, 0, 1.8, "body", "body", 1.0),
            mk_line(0, 0, 0, 8),
            mk_line(-8, 8, 8, 8),
            mk_line(-8, 13, 8, 13),
            mk_line(0, 13, 0, 30),
        };
        s.params = {
            mk_param("R", "string", "1k", "Ohm", "Series resistance", true),
            mk_param("C", "string", "1u", "F", "Shunt capacitance", true),
        };
        s.binding.subckt_name = "GEN_RC_LPF";
        s.binding.inline_subckt =
            ".subckt GEN_RC_LPF IN OUT GND PARAMS: R=1k C=1u\n"
            "R1 IN OUT {R}\n"
            "C1 OUT GND {C}\n"
            ".ends GEN_RC_LPF";
        s.binding.pin_order = {"IN", "OUT", "GND"};
        s.binding.default_params = {{"R", "1k"}, {"C", "1u"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }

    // =========================================================================
    // SOURCES & POWER RAILS
    // =========================================================================
    {
        auto s = base_sym("V_PULSE", "source", "Pulse Voltage Source", "V", "analog", "ngspice_primitive",
                          "Independent periodic pulse voltage source.",
                          {"voltage", "pulse", "square", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 0, 0, 8), mk_circle(0, 20, 12), mk_line(0, 32, 0, 40),
            mk_poly({{-7, 23}, {-4, 23}, {-4, 17}, {4, 17}, {4, 23}, {7, 23}}, false, "none", "accent", 1.4),
            mk_line(-2.5, 11, 2.5, 11, "body", 1.2), mk_line(0, 8.5, 0, 13.5, "body", 1.2),
            mk_line(-2.5, 29, 2.5, 29, "body", 1.2),
        };
        s.params = {
            mk_param("v1", "string", "0", "V", "Initial (low) voltage"),
            mk_param("v2", "string", "5", "V", "Pulsed (high) voltage", true),
            mk_param("td", "string", "0", "s", "Initial delay time"),
            mk_param("tr", "string", "1n", "s", "Rise time"),
            mk_param("tf", "string", "1n", "s", "Fall time"),
            mk_param("pw", "string", "500u", "s", "Pulse width"),
            mk_param("per", "string", "1m", "s", "Period", true),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} PULSE({PARAM:v1} {PARAM:v2} {PARAM:td} {PARAM:tr} {PARAM:tf} {PARAM:pw} {PARAM:per})";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("V_SIN", "source", "Sine Voltage Source", "V", "analog", "ngspice_primitive",
                          "Independent sinusoidal voltage source.",
                          {"voltage", "sine", "ac", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 0, 0, 8), mk_circle(0, 20, 12), mk_line(0, 32, 0, 40),
            mk_arc(-4, 20, 4, 0, 180, "accent", 1.4),
            mk_arc(4, 20, 4, 180, 180, "accent", 1.4),
            mk_line(-2.5, 11, 2.5, 11, "body", 1.2), mk_line(0, 8.5, 0, 13.5, "body", 1.2),
            mk_line(-2.5, 29, 2.5, 29, "body", 1.2),
        };
        s.params = {
            mk_param("vo", "string", "0", "V", "DC offset voltage"),
            mk_param("va", "string", "5", "V", "Peak amplitude", true),
            mk_param("freq", "string", "1k", "Hz", "Sine frequency", true),
            mk_param("td", "string", "0", "s", "Time delay"),
            mk_param("theta", "string", "0", "1/s", "Damping factor"),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} SIN({PARAM:vo} {PARAM:va} {PARAM:freq} {PARAM:td} {PARAM:theta})";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("V_AC", "source", "AC Sweep Source", "V", "analog", "ngspice_primitive",
                          "Voltage source with DC bias and small-signal AC magnitude/phase for .ac analysis.",
                          {"voltage", "ac", "bode", "sweep", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 0, 0, 8), mk_circle(0, 20, 12), mk_line(0, 32, 0, 40),
            mk_arc(-3.5, 20, 3.5, 0, 180, "accent", 1.4),
            mk_arc(3.5, 20, 3.5, 180, 180, "accent", 1.4),
            mk_line(-2.5, 11, 2.5, 11, "body", 1.2), mk_line(0, 8.5, 0, 13.5, "body", 1.2),
            mk_line(-2.5, 29, 2.5, 29, "body", 1.2),
        };
        s.params = {
            mk_param("dc", "string", "0", "V", "DC operating point voltage"),
            mk_param("ac_mag", "string", "1", "V", "AC sweep magnitude", true),
            mk_param("ac_phase", "string", "0", "deg", "AC sweep phase"),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} DC {PARAM:dc} AC {PARAM:ac_mag} {PARAM:ac_phase}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("V_EXP", "source", "Exponential Voltage", "V", "analog", "ngspice_primitive",
                          "Independent exponential rise/fall voltage source.",
                          {"voltage", "exponential", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 0, 0, 8), mk_circle(0, 20, 12), mk_line(0, 32, 0, 40),
            mk_poly(quad_pts({-7, 24}, {-4, 16}, {7, 16}, 8), false, "none", "accent", 1.4),
            mk_line(-2.5, 11, 2.5, 11, "body", 1.2), mk_line(0, 8.5, 0, 13.5, "body", 1.2),
            mk_line(-2.5, 29, 2.5, 29, "body", 1.2),
        };
        s.params = {
            mk_param("v1", "string", "0", "V", "Initial voltage"),
            mk_param("v2", "string", "5", "V", "Peak voltage", true),
            mk_param("td1", "string", "0", "s", "Rise delay"),
            mk_param("tau1", "string", "100u", "s", "Rise time constant"),
            mk_param("td2", "string", "1m", "s", "Fall delay"),
            mk_param("tau2", "string", "200u", "s", "Fall time constant"),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} EXP({PARAM:v1} {PARAM:v2} {PARAM:td1} {PARAM:tau1} {PARAM:td2} {PARAM:tau2})";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("I_PULSE", "source", "Pulse Current Source", "I", "analog", "ngspice_primitive",
                          "Independent periodic pulse current source.",
                          {"current", "pulse", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 0, 0, 8), mk_circle(0, 20, 12), mk_line(0, 32, 0, 40),
            mk_line(0, 27, 0, 13, "accent", 1.4),
            mk_poly({{-3.5, 18}, {0, 13}, {3.5, 18}}, false, "none", "accent", 1.4),
        };
        s.params = {
            mk_param("i1", "string", "0", "A", "Initial current"),
            mk_param("i2", "string", "10m", "A", "Pulsed current", true),
            mk_param("td", "string", "0", "s", "Delay time"),
            mk_param("tr", "string", "1n", "s", "Rise time"),
            mk_param("tf", "string", "1n", "s", "Fall time"),
            mk_param("pw", "string", "500u", "s", "Pulse width"),
            mk_param("per", "string", "1m", "s", "Period", true),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} PULSE({PARAM:i1} {PARAM:i2} {PARAM:td} {PARAM:tr} {PARAM:tf} {PARAM:pw} {PARAM:per})";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("I_SIN", "source", "Sine Current Source", "I", "analog", "ngspice_primitive",
                          "Independent sinusoidal current source.",
                          {"current", "sine", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 0, 0, 8), mk_circle(0, 20, 12), mk_line(0, 32, 0, 40),
            mk_arc(-3.5, 22, 3.5, 0, 180, "accent", 1.3),
            mk_arc(3.5, 22, 3.5, 180, 180, "accent", 1.3),
            mk_line(0, 16, 0, 10, "accent", 1.3),
            mk_poly({{-3, 13.5}, {0, 10}, {3, 13.5}}, false, "none", "accent", 1.3),
        };
        s.params = {
            mk_param("io", "string", "0", "A", "DC offset current"),
            mk_param("ia", "string", "1m", "A", "Peak amplitude", true),
            mk_param("freq", "string", "1k", "Hz", "Sine frequency", true),
            mk_param("td", "string", "0", "s", "Time delay"),
            mk_param("theta", "string", "0", "1/s", "Damping factor"),
        };
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} SIN({PARAM:io} {PARAM:ia} {PARAM:freq} {PARAM:td} {PARAM:theta})";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    auto make_rail = [](const std::string& id, const std::string& name, const std::string& default_v,
                        const std::string& desc, bool up) {
        auto s = base_sym(id, "source", name, "V", "analog", "ngspice_primitive",
                          desc, {"power", "rail", "supply", id});
        s.pins = {mk_pin("out", "out", 0, 0, up ? "bottom" : "top", "power", "analog", false, 1, 0, 0, false)};
        if (up) {
            s.primitives = {
                mk_line(0, 0, 0, -12, "accent", 1.6),
                mk_line(-8, -12, 8, -12, "accent", 2.0),
                mk_text(0, -20, id, 6.8, "accent"),
            };
        } else {
            s.primitives = {
                mk_line(0, 0, 0, 12, "accent", 1.6),
                mk_line(-8, 12, 8, 12, "accent", 2.0),
                mk_text(0, 21, id, 6.8, "accent"),
            };
        }
        s.params = {mk_param("voltage", "string", default_v, "V", "DC rail voltage referenced to GND", true)};
        s.binding.card_template = "V_{REF} {PIN:out} 0 {PARAM:voltage}";
        compute_bbox(s);
        return s;
    };
    out.push_back(make_rail("VDD", "VDD Rail (+5V)", "5", "Positive DC power rail referenced to ground (0 V).", true));
    out.push_back(make_rail("VCC3V3", "VCC 3.3V Rail", "3.3", "3.3 V DC logic power rail referenced to ground (0 V).", true));
    out.push_back(make_rail("VSS", "VSS Rail (-5V)", "-5", "Negative DC power rail referenced to ground (0 V).", false));

    // =========================================================================
    // DEPENDENT & BEHAVIORAL SOURCES (Standard IEEE Diamond Symbols)
    // =========================================================================
    {
        auto s = base_sym("G_VCCS", "source", "VCCS (G)", "G", "analog", "ngspice_primitive",
                          "Voltage-controlled current source: Iout = gm * (Vin+ - Vin-).",
                          {"vccs", "dependent", "transconductance", "source"});
        // SPICE pin order: 1=OUT+, 2=OUT-, 3=IN+, 4=IN-
        s.pins = {
            mk_pin("OUT+", "O+", 30, -10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("OUT-", "O-", 30, 10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("IN+", "+", -30, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("IN-", "-", -30, 10, "left", "input", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_poly({{14, -14}, {28, 0}, {14, 14}, {0, 0}}, true, "body", "body", 1.6),
            mk_line(14, 8, 14, -8, "accent", 1.4),
            mk_poly({{10.5, -3.5}, {14, -8}, {17.5, -3.5}}, false, "none", "accent", 1.4),
            mk_line(14, -14, 30, -14, "pin", 1.2), mk_line(30, -14, 30, -10, "pin", 1.2),
            mk_line(14, 14, 30, 14, "pin", 1.2), mk_line(30, 14, 30, 10, "pin", 1.2),
            mk_line(-30, -10, -12, -10, "pin", 1.2),
            mk_line(-30, 10, -12, 10, "pin", 1.2),
            mk_line(-14, -6, -10, -6, "accent", 1.2), mk_line(-12, -8, -12, -4, "accent", 1.2),
            mk_line(-14, 6, -10, 6, "accent", 1.2),
        };
        s.params = {mk_param("value", "string", "1m", "S", "Transconductance gain (A/V)", true)};
        s.binding.card_template = "{REF} {PIN:OUT+} {PIN:OUT-} {PIN:IN+} {PIN:IN-} {VALUE}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("F_CCCS", "source", "CCCS (F)", "X", "analog", "ngspice_subckt",
                          "Current-controlled current source with built-in 0 V sense input.",
                          {"cccs", "dependent", "current", "source"});
        // Subckt pin order: 1=OUT+, 2=OUT-, 3=SENSE+, 4=SENSE-
        s.pins = {
            mk_pin("OUT+", "O+", 30, -10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("OUT-", "O-", 30, 10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("SENSE+", "S+", -30, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("SENSE-", "S-", -30, 10, "left", "input", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_poly({{14, -14}, {28, 0}, {14, 14}, {0, 0}}, true, "body", "body", 1.6),
            mk_line(14, 8, 14, -8, "accent", 1.4),
            mk_poly({{10.5, -3.5}, {14, -8}, {17.5, -3.5}}, false, "none", "accent", 1.4),
            mk_line(14, -14, 30, -14, "pin", 1.2), mk_line(30, -14, 30, -10, "pin", 1.2),
            mk_line(14, 14, 30, 14, "pin", 1.2), mk_line(30, 14, 30, 10, "pin", 1.2),
            // Current sense loop on left
            mk_line(-30, -10, -12, -10, "pin", 1.2),
            mk_line(-12, -10, -12, 10, "accent", 1.4),
            mk_line(-30, 10, -12, 10, "pin", 1.2),
            mk_poly({{-15, -2}, {-12, 3}, {-9, -2}}, false, "none", "accent", 1.2),
        };
        s.params = {mk_param("GAIN", "string", "1", "A/A", "Current gain factor", true)};
        s.binding.subckt_name = "GEN_CCCS";
        s.binding.inline_subckt =
            ".subckt GEN_CCCS OUTP OUTN SENP SENN PARAMS: GAIN=1\n"
            "Vsens SENP SENN 0\n"
            "Fout OUTP OUTN Vsens {GAIN}\n"
            ".ends GEN_CCCS";
        s.binding.pin_order = {"OUT+", "OUT-", "SENSE+", "SENSE-"};
        s.binding.default_params = {{"GAIN", "1"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("H_CCVS", "source", "CCVS (H)", "X", "analog", "ngspice_subckt",
                          "Current-controlled voltage source (transresistance) with built-in 0 V sense input.",
                          {"ccvs", "dependent", "transresistance", "source"});
        // Subckt pin order: 1=OUT+, 2=OUT-, 3=SENSE+, 4=SENSE-
        s.pins = {
            mk_pin("OUT+", "O+", 30, -10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("OUT-", "O-", 30, 10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("SENSE+", "S+", -30, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("SENSE-", "S-", -30, 10, "left", "input", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_poly({{14, -14}, {28, 0}, {14, 14}, {0, 0}}, true, "body", "body", 1.6),
            mk_line(11.5, -5, 16.5, -5, "accent", 1.3), mk_line(14, -7.5, 14, -2.5, "accent", 1.3),
            mk_line(11.5, 5, 16.5, 5, "accent", 1.3),
            mk_line(14, -14, 30, -14, "pin", 1.2), mk_line(30, -14, 30, -10, "pin", 1.2),
            mk_line(14, 14, 30, 14, "pin", 1.2), mk_line(30, 14, 30, 10, "pin", 1.2),
            // Current sense loop on left
            mk_line(-30, -10, -12, -10, "pin", 1.2),
            mk_line(-12, -10, -12, 10, "accent", 1.4),
            mk_line(-30, 10, -12, 10, "pin", 1.2),
            mk_poly({{-15, -2}, {-12, 3}, {-9, -2}}, false, "none", "accent", 1.2),
        };
        s.params = {mk_param("RM", "string", "1k", "Ohm", "Transresistance gain (V/A)", true)};
        s.binding.subckt_name = "GEN_CCVS";
        s.binding.inline_subckt =
            ".subckt GEN_CCVS OUTP OUTN SENP SENN PARAMS: RM=1k\n"
            "Vsens SENP SENN 0\n"
            "Hout OUTP OUTN Vsens {RM}\n"
            ".ends GEN_CCVS";
        s.binding.pin_order = {"OUT+", "OUT-", "SENSE+", "SENSE-"};
        s.binding.default_params = {{"RM", "1k"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("B_V", "source", "Behavioral V-Source", "B", "analog", "ngspice_primitive",
                          "Arbitrary behavioral voltage source V = expr (supports v(node), i(vsrc), time, sin, tanh).",
                          {"behavioral", "bsource", "voltage", "formula", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "output", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard controlled/behavioral voltage source diamond with +/-
        s.primitives = {
            mk_line(0, 0, 0, 6),
            mk_poly({{0, 6}, {14, 20}, {0, 34}, {-14, 20}}, true, "body", "body", 1.6),
            mk_line(0, 34, 0, 40),
            mk_line(-2.5, 15, 2.5, 15, "accent", 1.3), mk_line(0, 12.5, 0, 17.5, "accent", 1.3),
            mk_line(-2.5, 25, 2.5, 25, "accent", 1.3),
        };
        s.params = {mk_param("expr", "string", "0", "V", "SPICE behavioral voltage expression", true)};
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} V={PARAM:expr}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("B_I", "source", "Behavioral I-Source", "B", "analog", "ngspice_primitive",
                          "Arbitrary behavioral current source I = expr.",
                          {"behavioral", "bsource", "current", "formula", "source"});
        s.pins = {
            mk_pin("1", "+", 0, 0, "top", "output", "analog", false, 1, 0, 0, true),
            mk_pin("2", "-", 0, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard controlled/behavioral current source diamond with arrow
        s.primitives = {
            mk_line(0, 0, 0, 6),
            mk_poly({{0, 6}, {14, 20}, {0, 34}, {-14, 20}}, true, "body", "body", 1.6),
            mk_line(0, 34, 0, 40),
            mk_line(0, 27, 0, 13, "accent", 1.4),
            mk_poly({{-3.5, 17.5}, {0, 13}, {3.5, 17.5}}, false, "none", "accent", 1.4),
        };
        s.params = {mk_param("expr", "string", "0", "A", "SPICE behavioral current expression", true)};
        s.binding.card_template = "{REF} {PIN:1} {PIN:2} I={PARAM:expr}";
        compute_bbox(s);
        out.push_back(std::move(s));
    }

    // =========================================================================
    // DIODES & OPTOELECTRONICS
    // =========================================================================
    out.push_back(make_diode_variant(
        "D_RECT", "Rectifier Diode", "Power silicon rectifier diode (default 1N4007).",
        {"diode", "rectifier", "1N4007", "power"}, "1N4007",
        ".model 1N4007 D(Is=7.02e-9 Rs=0.034 N=1.808 Cjo=26p M=0.333 tt=5u Bv=1000 Ibv=5e-6)",
        {},
        {mk_param("IS", "string", "7.02e-9", "A", "Saturation current"),
         mk_param("N", "string", "1.808", "", "Emission coefficient"),
         mk_param("RS", "string", "0.034", "Ohm", "Series resistance"),
         mk_param("BV", "string", "1000", "V", "Reverse breakdown voltage"),
         mk_param("TT", "string", "5u", "s", "Transit time")}));
    out.push_back(make_diode_variant(
        "D_SCHOTTKY", "Schottky Diode", "Low forward-drop Schottky barrier diode (default 1N5819).",
        {"diode", "schottky", "1N5819", "fast"}, "1N5819",
        ".model 1N5819 D(Is=3.17e-5 Rs=0.051 N=1.373 Cjo=110p M=0.35 Bv=40 Ibv=1e-3)",
        {mk_line(26, -8, 29, -8), mk_line(29, -8, 29, -5), mk_line(26, 8, 23, 8), mk_line(23, 8, 23, 5)},
        {mk_param("IS", "string", "3.17e-5", "A", "Saturation current"),
         mk_param("N", "string", "1.373", "", "Emission coefficient"),
         mk_param("RS", "string", "0.051", "Ohm", "Series resistance"),
         mk_param("BV", "string", "40", "V", "Reverse breakdown voltage"),
         mk_param("CJO", "string", "110p", "F", "Zero-bias junction capacitance")}));
    out.push_back(make_diode_variant(
        "D_ZENER", "Zener Diode", "Voltage-regulator Zener diode (default 5.1 V BZX55C5V1).",
        {"diode", "zener", "clamp", "reference", "regulator"}, "BZX55C5V1",
        ".model BZX55C5V1 D(Is=1e-12 Rs=0.8 N=1.5 Cjo=20p Bv=5.1 Ibv=5e-3)",
        {mk_line(23, -10, 26, -8), mk_line(26, 8, 29, 10)},
        {mk_param("BV", "string", "5.1", "V", "Zener breakdown voltage", true),
         mk_param("IBV", "string", "5m", "A", "Current at breakdown voltage"),
         mk_param("RS", "string", "0.8", "Ohm", "Dynamic series resistance"),
         mk_param("IS", "string", "1e-12", "A", "Saturation current")}));
    out.push_back(make_diode_variant(
        "D_LED", "LED", "Light-emitting diode (default red ~1.9 V forward drop).",
        {"diode", "led", "light", "opto"}, "LED_RED",
        ".model LED_RED D(Is=1e-22 Rs=1.5 N=2.0 Cjo=15p Eg=1.9 Bv=5 Ibv=1e-5)",
        {mk_line(20, -11, 25, -17, "accent", 1.2), mk_line(25, -17, 22, -17, "accent", 1.2), mk_line(25, -17, 25, -14, "accent", 1.2),
         mk_line(25, -9, 30, -15, "accent", 1.2), mk_line(30, -15, 27, -15, "accent", 1.2), mk_line(30, -15, 30, -12, "accent", 1.2)},
        {mk_param("IS", "string", "1e-22", "A", "Saturation current (sets forward drop)"),
         mk_param("N", "string", "2.0", "", "Emission coefficient"),
         mk_param("RS", "string", "1.5", "Ohm", "Series resistance"),
         mk_param("EG", "string", "1.9", "eV", "Bandgap energy (~1.9 red, 2.2 green, 3.0 blue)")}));
    out.push_back(make_diode_variant(
        "D_VARACTOR", "Varactor Diode", "Voltage-variable capacitance tuning diode (default MV209).",
        {"diode", "varactor", "varicap", "rf", "tuning"}, "MV209",
        ".model MV209 D(Is=1e-14 Rs=1.0 N=1.0 Cjo=30p Vj=0.75 M=0.5 Bv=30)",
        {mk_line(29, -8, 29, 8)},
        {mk_param("CJO", "string", "30p", "F", "Zero-bias junction capacitance", true),
         mk_param("VJ", "string", "0.75", "V", "Junction potential"),
         mk_param("M", "string", "0.5", "", "Grading coefficient"),
         mk_param("BV", "string", "30", "V", "Reverse breakdown voltage")}));
    {
        auto s = base_sym("D_TVS", "semiconductor", "TVS Diode (Bidir)", "X", "analog", "ngspice_subckt",
                          "Bidirectional transient voltage suppression (TVS) diode clamp.",
                          {"diode", "tvs", "esd", "clamp", "protection"});
        s.pins = {
            mk_pin("1", "1", -30, 0, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "2", 30, 0, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard bidirectional TVS: two opposing triangles sharing Zener-winged cathode bar.
        s.primitives = {
            mk_line(-30, 0, -12, 0),
            mk_poly({{-12, -7}, {-12, 7}, {0, 0}}, true, "none", "body", 1.6),
            mk_poly({{12, -7}, {12, 7}, {0, 0}}, true, "none", "body", 1.6),
            mk_poly({{-3, -9}, {0, -7}, {0, 7}, {3, 9}}, false, "none", "body", 1.6),
            mk_line(12, 0, 30, 0),
        };
        s.params = {
            mk_param("VBR", "string", "12", "V", "Clamp breakdown voltage", true),
            mk_param("RS", "string", "0.5", "Ohm", "Clamp dynamic resistance"),
        };
        s.binding.subckt_name = "GEN_TVS";
        s.binding.inline_subckt =
            ".subckt GEN_TVS 1 2 PARAMS: VBR=12 RS=0.5\n"
            "D1 1 mid TVS_MOD\n"
            "D2 2 mid TVS_MOD\n"
            ".model TVS_MOD D(Is=1e-12 Rs={RS} N=1.5 Bv={VBR} Ibv=1e-3 Cjo=50p)\n"
            ".ends GEN_TVS";
        s.binding.pin_order = {"1", "2"};
        s.binding.default_params = {{"VBR", "12"}, {"RS", "0.5"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("BRIDGE_RECT", "semiconductor", "Bridge Rectifier", "X", "analog", "ngspice_subckt",
                          "Full-wave 4-diode bridge rectifier.",
                          {"rectifier", "bridge", "acdc", "diode", "power"});
        // Pin order: 1=AC1, 2=AC2, 3=DC+, 4=DC-
        s.pins = {
            mk_pin("AC1", "~", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("AC2", "~", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("DC+", "+", 40, -10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("DC-", "-", 40, 10, "right", "output", "analog", false, 1, 0, 0, true),
        };
        // Classic diamond bridge outline with 4 diagonal diode glyphs.
        s.primitives = {
            mk_poly({{0, -24}, {24, 0}, {0, 24}, {-24, 0}}, true, "body", "body", 1.6),
            // Top-left diode (AC1 -> DC+)
            mk_poly({{-14, -7}, {-9, -12}, {-8, -8}}, true, "body", "body", 1.2),
            mk_line(-11, -15, -5, -9, "body", 1.3),
            // Top-right diode
            mk_poly({{14, -7}, {9, -12}, {8, -8}}, true, "body", "body", 1.2),
            mk_line(11, -15, 5, -9, "body", 1.3),
            // Bottom-left diode
            mk_poly({{-14, 7}, {-9, 12}, {-8, 8}}, true, "body", "body", 1.2),
            mk_line(-11, 15, -5, 9, "body", 1.3),
            // Bottom-right diode
            mk_poly({{14, 7}, {9, 12}, {8, 8}}, true, "body", "body", 1.2),
            mk_line(11, 15, 5, 9, "body", 1.3),
            // Leads
            mk_line(-40, -10, -24, -10, "pin", 1.3), mk_line(-24, -10, -24, 0, "pin", 1.3),
            mk_line(-40, 10, -24, 10, "pin", 1.3), mk_line(-24, 10, -24, 0, "pin", 1.3),
            mk_line(24, -10, 40, -10, "pin", 1.3), mk_line(24, -10, 24, 0, "pin", 1.3),
            mk_line(24, 10, 40, 10, "pin", 1.3), mk_line(24, 10, 24, 0, "pin", 1.3),
            mk_text(-16, 0, "~", 7.0, "accent"),
            mk_text(16, -2, "+", 7.0, "accent"),
            mk_text(16, 7, "-", 7.0, "accent"),
        };
        s.binding.subckt_name = "GEN_BRIDGE";
        s.binding.inline_subckt =
            ".subckt GEN_BRIDGE AC1 AC2 DCP DCN\n"
            "D1 AC1 DCP BRG_D\n"
            "D2 AC2 DCP BRG_D\n"
            "D3 DCN AC1 BRG_D\n"
            "D4 DCN AC2 BRG_D\n"
            ".model BRG_D D(Is=7.02e-9 Rs=0.04 N=1.8 Cjo=26p Bv=1000)\n"
            ".ends GEN_BRIDGE";
        s.binding.pin_order = {"AC1", "AC2", "DC+", "DC-"};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("OPTO", "semiconductor", "Optocoupler", "X", "analog", "ngspice_subckt",
                          "Isolated LED-to-phototransistor optocoupler with configurable current transfer ratio (CTR).",
                          {"optocoupler", "opto", "isolation", "led", "transistor"});
        // Pin order: 1=A, 2=K, 3=C, 4=E
        s.pins = {
            mk_pin("A", "A", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("K", "K", -40, 10, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("C", "C", 40, -10, "right", "output", "analog", false, 1, 0, 0, true),
            mk_pin("E", "E", 40, 10, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard optocoupler: LED on left -> light arrows -> NPN phototransistor on right inside outline.
        s.primitives = {
            mk_rect(-28, -20, 56, 40, "none", "muted", 1.1, "dash"),
            // LED (vertical, anode top, cathode bottom)
            mk_line(-40, -10, -16, -10),
            mk_line(-16, -10, -16, -5),
            mk_poly({{-22, -5}, {-10, -5}, {-16, 5}}, true, "none", "body", 1.5),
            mk_line(-22, 5, -10, 5),
            mk_line(-16, 5, -16, 10),
            mk_line(-40, 10, -16, 10),
            // Optical arrows
            mk_line(-5, -3, 5, -3, "accent", 1.2), mk_poly({{2, -5.5}, {5, -3}, {2, -0.5}}, false, "none", "accent", 1.1),
            mk_line(-5, 3, 5, 3, "accent", 1.2), mk_poly({{2, 0.5}, {5, 3}, {2, 5.5}}, false, "none", "accent", 1.1),
            // Phototransistor (NPN)
            mk_line(14, -10, 14, 10, "body", 1.8),
            mk_line(14, -5, 24, -10), mk_line(24, -10, 40, -10),
            mk_line(14, 5, 24, 10), mk_line(24, 10, 40, 10),
            mk_poly({{24, 10}, {18.5, 9.5}, {21, 5.5}}, true, "body", "body", 1.0),
        };
        s.params = {mk_param("CTR", "float", "0.5", "", "Current transfer ratio (Ic / If)", true)};
        s.binding.subckt_name = "GEN_OPTO";
        s.binding.inline_subckt =
            ".subckt GEN_OPTO A K C E PARAMS: CTR=0.5\n"
            "Vsens A a1 0\n"
            "Dled a1 K OPTO_LED\n"
            "Fpt C E Vsens {CTR}\n"
            "Riso A E 1e12\n"
            "Rce C E 1e7\n"
            ".model OPTO_LED D(Is=1e-18 Rs=2 N=1.9)\n"
            ".ends GEN_OPTO";
        s.binding.pin_order = {"A", "K", "C", "E"};
        s.binding.default_params = {{"CTR", "0.5"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }

    // =========================================================================
    // TRANSISTORS (BJT, MOSFET, JFET)
    // =========================================================================
    {
        auto s = base_sym("Q_PNP", "semiconductor", "PNP BJT", "Q", "analog", "ngspice_model",
                          "General-purpose PNP bipolar junction transistor (default 2N2907).",
                          {"bjt", "pnp", "transistor", "2N2907"});
        // SPICE pin order: 1=C, 2=B, 3=E
        s.pins = {
            mk_pin("C", "C", 30, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("B", "B", 0, 20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("E", "E", 30, 0, "top", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 20, 16, 20),
            mk_line(16, 8, 16, 32, "body", 2.0),
            mk_line(16, 14, 30, 0),
            mk_line(16, 26, 30, 40),
            // Inward emitter arrow pointing from E(30,0) toward base bar(16,14).
            mk_poly({{17, 13}, {24.2, 10.6}, {19.4, 5.8}}, true, "body", "body", 1.1),
        };
        s.params = {
            mk_param("BF", "string", "231.7", "", "Forward current gain (beta)", true),
            mk_param("IS", "string", "650.6e-18", "A", "Transport saturation current"),
            mk_param("VAF", "string", "115.7", "V", "Forward Early voltage"),
            mk_param("BR", "string", "1", "", "Reverse current gain"),
            mk_param("CJE", "string", "19.82p", "F", "B-E zero-bias depletion capacitance"),
            mk_param("CJC", "string", "14.76p", "F", "B-C zero-bias depletion capacitance"),
        };
        s.binding.card_template = "{REF} {PIN:C} {PIN:B} {PIN:E} {MODEL}";
        s.binding.model_name = "2N2907";
        s.binding.inline_model = ".model 2N2907 PNP(Is=650.6e-18 Bf=231.7 Vaf=115.7 Ikf=1.079 Cje=19.82p Cjc=14.76p)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("Q_DARL_NPN", "semiconductor", "NPN Darlington", "X", "analog", "ngspice_subckt",
                          "High-gain NPN Darlington transistor pair (default TIP120-like parameters).",
                          {"bjt", "darlington", "npn", "power", "transistor"});
        // Pin order: 1=C, 2=B, 3=E
        s.pins = {
            mk_pin("C", "C", 20, -30, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("B", "B", -30, 0, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("E", "E", 20, 30, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        // Classic two-transistor Darlington pair inside package circle.
        s.primitives = {
            mk_circle(4, 0, 24, "none", "muted", 1.1, "dash"),
            // Q1
            mk_line(-30, 0, -10, 0),
            mk_line(-10, -10, -10, 10, "body", 1.8),
            mk_line(-10, -5, 2, -14),
            mk_line(-10, 5, 4, 12),
            // Q2
            mk_line(4, 2, 4, 20, "body", 1.8),
            mk_line(4, 6, 20, -6),
            mk_line(4, 16, 20, 26),
            mk_poly({{20, 26}, {13.5, 25}, {16.5, 20.5}}, true, "body", "body", 1.0),
            // Common collector rail & emitter exit
            mk_line(2, -14, 20, -14),
            mk_line(20, -30, 20, -6),
            mk_line(20, 26, 20, 30),
            mk_circle(20, -14, 1.6, "body", "body", 1.0),
        };
        s.binding.subckt_name = "GEN_DARL_NPN";
        s.binding.inline_subckt =
            ".subckt GEN_DARL_NPN C B E\n"
            "Q1 C B nb DNPN\n"
            "Q2 C nb E DNPN\n"
            "R1 nb E 8k\n"
            "R2 B nb 120\n"
            ".model DNPN NPN(Is=1e-13 Bf=100 Vaf=100)\n"
            ".ends GEN_DARL_NPN";
        s.binding.pin_order = {"C", "B", "E"};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("M_NMOS3", "semiconductor", "Power NMOS (3-Pin)", "X", "analog", "ngspice_subckt",
                          "3-terminal N-channel power MOSFET with body tied to source.",
                          {"mosfet", "nmos", "power", "switch", "transistor"});
        // Pin order: 1=D, 2=G, 3=S
        s.pins = {
            mk_pin("D", "D", 30, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("G", "G", 0, 20, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("S", "S", 30, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard enhancement NMOS with broken channel & body tied to source.
        s.primitives = {
            mk_line(0, 20, 14, 20),
            mk_line(14, 8, 14, 32, "body", 1.6),
            // 3 broken channel bars
            mk_line(18, 8, 18, 14, "body", 1.8),
            mk_line(18, 17, 18, 23, "body", 1.8),
            mk_line(18, 26, 18, 32, "body", 1.8),
            // Drain, Source, Body->Source
            mk_line(18, 11, 30, 11), mk_line(30, 11, 30, 0),
            mk_line(18, 29, 30, 29), mk_line(30, 29, 30, 40),
            mk_line(18, 20, 30, 20), mk_line(30, 20, 30, 29),
            // Inward substrate arrow (N-channel)
            mk_poly({{19, 20}, {24.5, 17}, {24.5, 23}}, true, "body", "body", 1.0),
            mk_circle(30, 29, 1.5, "body", "body", 1.0),
        };
        s.params = {
            mk_param("VTO", "string", "2.0", "V", "Gate threshold voltage", true),
            mk_param("KP", "string", "10", "A/V^2", "Transconductance parameter"),
            mk_param("RD", "string", "0.05", "Ohm", "Drain resistance"),
            mk_param("RS", "string", "0.02", "Ohm", "Source resistance"),
        };
        s.binding.subckt_name = "GEN_NMOS3";
        s.binding.inline_subckt =
            ".subckt GEN_NMOS3 D G S PARAMS: VTO=2.0 KP=10 RD=0.05 RS=0.02\n"
            "M1 D G S S PMOS_N\n"
            ".model PMOS_N NMOS(Level=1 Vto={VTO} Kp={KP} Rd={RD} Rs={RS})\n"
            ".ends GEN_NMOS3";
        s.binding.pin_order = {"D", "G", "S"};
        s.binding.default_params = {{"VTO", "2.0"}, {"KP", "10"}, {"RD", "0.05"}, {"RS", "0.02"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("M_PMOS", "semiconductor", "PMOS FET (4-Pin)", "M", "analog", "ngspice_model",
                          "4-terminal P-channel enhancement MOSFET (default BS250P).",
                          {"mosfet", "pmos", "fet", "transistor", "BS250P"});
        // SPICE pin order: 1=D, 2=G, 3=S, 4=B
        s.pins = {
            mk_pin("D", "D", 30, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("G", "G", 0, 20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("S", "S", 30, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("B", "B", 40, 20, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 20, 10, 20),
            mk_circle(12, 20, 2.2, "none", "body", 1.4),
            mk_line(14.5, 8, 14.5, 32, "body", 1.6),
            // 3 broken channel bars
            mk_line(18, 8, 18, 14, "body", 1.8),
            mk_line(18, 17, 18, 23, "body", 1.8),
            mk_line(18, 26, 18, 32, "body", 1.8),
            mk_line(18, 11, 30, 11), mk_line(30, 11, 30, 0),
            mk_line(18, 29, 30, 29), mk_line(30, 29, 30, 40),
            mk_line(18, 20, 40, 20),
            // Outward substrate arrow (P-channel)
            mk_poly({{25.5, 20}, {20, 17}, {20, 23}}, true, "body", "body", 1.0),
        };
        s.params = {
            mk_param("VTO", "string", "-2.0", "V", "Gate threshold voltage", true),
            mk_param("KP", "string", "0.15", "A/V^2", "Transconductance parameter"),
            mk_param("LAMBDA", "string", "0", "1/V", "Channel-length modulation"),
            mk_param("RD", "string", "0.8", "Ohm", "Drain resistance"),
            mk_param("RS", "string", "0.8", "Ohm", "Source resistance"),
        };
        s.binding.card_template = "{REF} {PIN:D} {PIN:G} {PIN:S} {PIN:B} {MODEL}";
        s.binding.model_name = "BS250P";
        s.binding.inline_model = ".model BS250P PMOS(Level=1 Vto=-2.0 Kp=0.15 Rd=0.8 Rs=0.8)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("M_PMOS3", "semiconductor", "Power PMOS (3-Pin)", "X", "analog", "ngspice_subckt",
                          "3-terminal P-channel power MOSFET with body tied to source.",
                          {"mosfet", "pmos", "power", "switch", "transistor"});
        // Pin order: 1=D, 2=G, 3=S
        s.pins = {
            mk_pin("D", "D", 30, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("G", "G", 0, 20, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("S", "S", 30, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 20, 10, 20),
            mk_circle(12, 20, 2.2, "none", "body", 1.4),
            mk_line(14.5, 8, 14.5, 32, "body", 1.6),
            // 3 broken channel bars
            mk_line(18, 8, 18, 14, "body", 1.8),
            mk_line(18, 17, 18, 23, "body", 1.8),
            mk_line(18, 26, 18, 32, "body", 1.8),
            mk_line(18, 11, 30, 11), mk_line(30, 11, 30, 0),
            mk_line(18, 29, 30, 29), mk_line(30, 29, 30, 40),
            mk_line(18, 20, 30, 20), mk_line(30, 20, 30, 29),
            // Outward substrate arrow (P-channel)
            mk_poly({{25.5, 20}, {20, 17}, {20, 23}}, true, "body", "body", 1.0),
            mk_circle(30, 29, 1.5, "body", "body", 1.0),
        };
        s.params = {
            mk_param("VTO", "string", "-2.5", "V", "Gate threshold voltage", true),
            mk_param("KP", "string", "8", "A/V^2", "Transconductance parameter"),
            mk_param("RD", "string", "0.08", "Ohm", "Drain resistance"),
            mk_param("RS", "string", "0.03", "Ohm", "Source resistance"),
        };
        s.binding.subckt_name = "GEN_PMOS3";
        s.binding.inline_subckt =
            ".subckt GEN_PMOS3 D G S PARAMS: VTO=-2.5 KP=8 RD=0.08 RS=0.03\n"
            "M1 D G S S PMOS_P\n"
            ".model PMOS_P PMOS(Level=1 Vto={VTO} Kp={KP} Rd={RD} Rs={RS})\n"
            ".ends GEN_PMOS3";
        s.binding.pin_order = {"D", "G", "S"};
        s.binding.default_params = {{"VTO", "-2.5"}, {"KP", "8"}, {"RD", "0.08"}, {"RS", "0.03"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("J_NJF", "semiconductor", "N-Channel JFET", "J", "analog", "ngspice_model",
                          "N-channel junction field-effect transistor (default 2N5457).",
                          {"jfet", "njf", "fet", "transistor", "2N5457"});
        // SPICE pin order: 1=D, 2=G, 3=S
        s.pins = {
            mk_pin("D", "D", 30, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("G", "G", 0, 20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("S", "S", 30, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 20, 16, 20), mk_line(16, 8, 16, 32, "body", 1.9),
            mk_line(16, 12, 30, 12), mk_line(30, 12, 30, 0),
            mk_line(16, 28, 30, 28), mk_line(30, 28, 30, 40),
            mk_poly({{15.5, 20}, {9.5, 16.5}, {9.5, 23.5}}, true, "body", "body", 1.0),
        };
        s.params = {
            mk_param("VTO", "string", "-1.5", "V", "Pinch-off voltage", true),
            mk_param("BETA", "string", "1.125m", "A/V^2", "Transconductance parameter"),
            mk_param("LAMBDA", "string", "2.3m", "1/V", "Channel-length modulation"),
            mk_param("RD", "string", "1", "Ohm", "Drain resistance"),
            mk_param("RS", "string", "1", "Ohm", "Source resistance"),
        };
        s.binding.card_template = "{REF} {PIN:D} {PIN:G} {PIN:S} {MODEL}";
        s.binding.model_name = "2N5457";
        s.binding.inline_model = ".model 2N5457 NJF(Beta=1.125m Vto=-1.5 Lambda=2.3m Rd=1 Rs=1 Cgs=4p Cgd=4p Pb=1)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("J_PJF", "semiconductor", "P-Channel JFET", "J", "analog", "ngspice_model",
                          "P-channel junction field-effect transistor (default 2N5460).",
                          {"jfet", "pjf", "fet", "transistor", "2N5460"});
        // SPICE pin order: 1=D, 2=G, 3=S
        s.pins = {
            mk_pin("D", "D", 30, 0, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("G", "G", 0, 20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("S", "S", 30, 40, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(0, 20, 16, 20), mk_line(16, 8, 16, 32, "body", 1.9),
            mk_line(16, 12, 30, 12), mk_line(30, 12, 30, 0),
            mk_line(16, 28, 30, 28), mk_line(30, 28, 30, 40),
            mk_poly({{6, 20}, {12, 16.5}, {12, 23.5}}, true, "body", "body", 1.0),
        };
        s.params = {
            mk_param("VTO", "string", "-2.0", "V", "Pinch-off voltage", true),
            mk_param("BETA", "string", "1.0m", "A/V^2", "Transconductance parameter"),
            mk_param("LAMBDA", "string", "2.0m", "1/V", "Channel-length modulation"),
            mk_param("RD", "string", "1", "Ohm", "Drain resistance"),
            mk_param("RS", "string", "1", "Ohm", "Source resistance"),
        };
        s.binding.card_template = "{REF} {PIN:D} {PIN:G} {PIN:S} {MODEL}";
        s.binding.model_name = "2N5460";
        s.binding.inline_model = ".model 2N5460 PJF(Beta=1.0m Vto=-2.0 Lambda=2.0m Rd=1 Rs=1 Cgs=4p Cgd=4p Pb=1)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }

    // =========================================================================
    // ANALOG ICs & MAGNETICS
    // =========================================================================
    {
        auto s = base_sym("OPAMP", "analog_ic", "Op-Amp (5-Pin)", "X", "analog", "ngspice_subckt",
                          "Rail-limited operational amplifier behavioral model with smooth tanh saturation.",
                          {"opamp", "amplifier", "analog", "ic"});
        // Pin order: 1=IN+, 2=IN-, 3=VCC+, 4=VCC-, 5=OUT
        s.pins = {
            mk_pin("IN+", "+", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("IN-", "-", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("VCC+", "V+", 0, -30, "top", "power", "analog", true, 1, 0, 0, true),
            mk_pin("VCC-", "V-", 0, 30, "bottom", "power", "analog", true, 1, 0, 0, true),
            mk_pin("OUT", "OUT", 40, 0, "right", "output", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_poly({{-30, -28}, {-30, 28}, {30, 0}}, true, "body", "body", 1.7),
            mk_line(-40, -10, -30, -10, "pin", 1.3),
            mk_line(-40, 10, -30, 10, "pin", 1.3),
            mk_line(30, 0, 40, 0, "pin", 1.3),
            mk_line(0, -30, 0, -14, "pin", 1.3),
            mk_line(0, 14, 0, 30, "pin", 1.3),
            mk_line(-25, -10, -19, -10, "accent", 1.3), mk_line(-22, -13, -22, -7, "accent", 1.3),
            mk_line(-25, 10, -19, 10, "accent", 1.3),
        };
        s.params = {
            mk_param("AOL", "string", "1e5", "V/V", "Open-loop DC gain", true),
            mk_param("RIN", "string", "10Meg", "Ohm", "Differential input resistance"),
            mk_param("ROUT", "string", "50", "Ohm", "Output resistance"),
            mk_param("VOS", "string", "0", "V", "Input offset voltage"),
        };
        s.binding.subckt_name = "GEN_OPAMP5";
        s.binding.inline_subckt =
            ".subckt GEN_OPAMP5 INP INN VCC VEE OUT PARAMS: AOL=1e5 RIN=10Meg ROUT=50 VOS=0\n"
            "Rin INP INN {RIN}\n"
            "Bint nint 0 V = 0.5*(v(VCC)+v(VEE)) + 0.5*(v(VCC)-v(VEE))*tanh((2*{AOL}*(v(INP)-v(INN)-{VOS}))/(abs(v(VCC)-v(VEE))+0.1))\n"
            "Rout nint OUT {ROUT}\n"
            ".ends GEN_OPAMP5";
        s.binding.pin_order = {"IN+", "IN-", "VCC+", "VCC-", "OUT"};
        s.binding.default_params = {{"AOL", "1e5"}, {"RIN", "10Meg"}, {"ROUT", "50"}, {"VOS", "0"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("OPAMP3", "analog_ic", "Op-Amp (3-Pin)", "X", "analog", "ngspice_subckt",
                          "Simple 3-terminal ideal operational amplifier (no supply rails needed).",
                          {"opamp", "ideal", "amplifier", "analog"});
        // Pin order: 1=IN+, 2=IN-, 3=OUT
        s.pins = {
            mk_pin("IN+", "+", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("IN-", "-", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("OUT", "OUT", 40, 0, "right", "output", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_poly({{-30, -24}, {-30, 24}, {30, 0}}, true, "body", "body", 1.7),
            mk_line(-40, -10, -30, -10, "pin", 1.3),
            mk_line(-40, 10, -30, 10, "pin", 1.3),
            mk_line(30, 0, 40, 0, "pin", 1.3),
            mk_line(-25, -10, -19, -10, "accent", 1.3), mk_line(-22, -13, -22, -7, "accent", 1.3),
            mk_line(-25, 10, -19, 10, "accent", 1.3),
        };
        s.params = {
            mk_param("GAIN", "string", "1e5", "V/V", "Open-loop voltage gain", true),
            mk_param("RIN", "string", "10Meg", "Ohm", "Input resistance"),
            mk_param("ROUT", "string", "10", "Ohm", "Output resistance"),
        };
        s.binding.subckt_name = "GEN_OPAMP3";
        s.binding.inline_subckt =
            ".subckt GEN_OPAMP3 INP INN OUT PARAMS: GAIN=1e5 RIN=10Meg ROUT=10\n"
            "Rin INP INN {RIN}\n"
            "E1 nint 0 INP INN {GAIN}\n"
            "Rout nint OUT {ROUT}\n"
            ".ends GEN_OPAMP3";
        s.binding.pin_order = {"IN+", "IN-", "OUT"};
        s.binding.default_params = {{"GAIN", "1e5"}, {"RIN", "10Meg"}, {"ROUT", "10"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("COMP", "analog_ic", "Comparator (5-Pin)", "X", "analog", "ngspice_subckt",
                          "High-gain rail-to-rail analog voltage comparator.",
                          {"comparator", "opamp", "schmitt", "analog", "ic"});
        // Pin order: 1=IN+, 2=IN-, 3=VCC+, 4=VCC-, 5=OUT
        s.pins = {
            mk_pin("IN+", "+", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("IN-", "-", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("VCC+", "V+", 0, -30, "top", "power", "analog", true, 1, 0, 0, true),
            mk_pin("VCC-", "V-", 0, 30, "bottom", "power", "analog", true, 1, 0, 0, true),
            mk_pin("OUT", "OUT", 40, 0, "right", "output", "analog", false, 1, 0, 0, true),
        };
        // Standard comparator triangle with step/threshold glyph.
        s.primitives = {
            mk_poly({{-30, -28}, {-30, 28}, {30, 0}}, true, "body", "body", 1.7),
            mk_line(-40, -10, -30, -10, "pin", 1.3),
            mk_line(-40, 10, -30, 10, "pin", 1.3),
            mk_line(30, 0, 40, 0, "pin", 1.3),
            mk_line(0, -30, 0, -14, "pin", 1.3),
            mk_line(0, 14, 0, 30, "pin", 1.3),
            mk_line(-25, -10, -19, -10, "accent", 1.3), mk_line(-22, -13, -22, -7, "accent", 1.3),
            mk_line(-25, 10, -19, 10, "accent", 1.3),
            mk_poly({{-11, 5}, {-5, 5}, {-5, -5}, {1, -5}}, false, "none", "accent", 1.3),
        };
        s.params = {
            mk_param("AOL", "string", "1e6", "V/V", "Transition gain"),
            mk_param("VOS", "string", "0", "V", "Input offset voltage", true),
            mk_param("ROUT", "string", "20", "Ohm", "Output resistance"),
        };
        s.binding.subckt_name = "GEN_COMP5";
        s.binding.inline_subckt =
            ".subckt GEN_COMP5 INP INN VCC VEE OUT PARAMS: AOL=1e6 VOS=0 ROUT=20\n"
            "Rin INP INN 10Meg\n"
            "Bint nint 0 V = 0.5*(v(VCC)+v(VEE)) + 0.5*(v(VCC)-v(VEE))*tanh((2*{AOL}*(v(INP)-v(INN)-{VOS}))/(abs(v(VCC)-v(VEE))+0.1))\n"
            "Rout nint OUT {ROUT}\n"
            ".ends GEN_COMP5";
        s.binding.pin_order = {"IN+", "IN-", "VCC+", "VCC-", "OUT"};
        s.binding.default_params = {{"AOL", "1e6"}, {"VOS", "0"}, {"ROUT", "20"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("DIFF_AMP", "analog_ic", "Instrumentation Amp", "X", "analog", "ngspice_subckt",
                          "High-impedance differential / instrumentation amplifier with reference pin.",
                          {"ina", "differential", "opamp", "instrumentation", "analog"});
        // Pin order: 1=IN+, 2=IN-, 3=REF, 4=OUT
        s.pins = {
            mk_pin("IN+", "+", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("IN-", "-", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("REF", "REF", 0, 30, "bottom", "input", "analog", true, 1, 0, 0, true),
            mk_pin("OUT", "OUT", 40, 0, "right", "output", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_poly({{-30, -26}, {-30, 26}, {30, 0}}, true, "body", "body", 1.7),
            mk_line(-40, -10, -30, -10, "pin", 1.3),
            mk_line(-40, 10, -30, 10, "pin", 1.3),
            mk_line(0, 13, 0, 30, "pin", 1.3),
            mk_line(30, 0, 40, 0, "pin", 1.3),
            mk_line(-25, -10, -19, -10, "accent", 1.3), mk_line(-22, -13, -22, -7, "accent", 1.3),
            mk_line(-25, 10, -19, 10, "accent", 1.3),
            mk_text(-4, 0, "INA", 6.5, "accent"),
        };
        s.params = {
            mk_param("GAIN", "string", "10", "V/V", "Differential voltage gain", true),
            mk_param("RIN", "string", "100Meg", "Ohm", "Input impedance"),
            mk_param("ROUT", "string", "10", "Ohm", "Output resistance"),
        };
        s.binding.subckt_name = "GEN_DIFF_AMP";
        s.binding.inline_subckt =
            ".subckt GEN_DIFF_AMP INP INN REF OUT PARAMS: GAIN=10 RIN=100Meg ROUT=10\n"
            "Rin INP INN {RIN}\n"
            "B1 nint 0 V = v(REF) + {GAIN}*(v(INP)-v(INN))\n"
            "Rout nint OUT {ROUT}\n"
            ".ends GEN_DIFF_AMP";
        s.binding.pin_order = {"IN+", "IN-", "REF", "OUT"};
        s.binding.default_params = {{"GAIN", "10"}, {"RIN", "100Meg"}, {"ROUT", "10"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("VREG", "analog_ic", "Linear Regulator", "X", "analog", "ngspice_subckt",
                          "3-terminal behavioral linear voltage regulator (e.g. 7805 / AMS1117).",
                          {"ldo", "regulator", "7805", "power", "vreg"});
        // Pin order: 1=IN, 2=GND, 3=OUT
        s.pins = {
            mk_pin("IN", "IN", -40, 0, "left", "input", "analog", true, 1, 0, 0, true),
            mk_pin("GND", "GND", 0, 30, "bottom", "power", "analog", true, 1, 0, 0, true),
            mk_pin("OUT", "OUT", 40, 0, "right", "output", "analog", true, 1, 0, 0, true),
        };
        s.primitives = {
            mk_rect(-26, -16, 52, 32, "body", "body", 1.6),
            mk_line(-40, 0, -26, 0, "pin", 1.3),
            mk_line(26, 0, 40, 0, "pin", 1.3),
            mk_line(0, 16, 0, 30, "pin", 1.3),
            mk_text(0, 0, "VREG", 7.0, "accent"),
        };
        s.params = {
            mk_param("VOUT", "string", "5", "V", "Regulated output voltage", true),
            mk_param("VDROP", "string", "0.5", "V", "Dropout voltage"),
            mk_param("ROUT", "string", "0.1", "Ohm", "Output series resistance"),
        };
        s.binding.subckt_name = "GEN_VREG";
        s.binding.inline_subckt =
            ".subckt GEN_VREG IN GND OUT PARAMS: VOUT=5 VDROP=0.5 ROUT=0.1\n"
            "Breg nint GND V = min(max(0, v(IN)-v(GND)-{VDROP}), {VOUT})\n"
            "Rout nint OUT {ROUT}\n"
            ".ends GEN_VREG";
        s.binding.pin_order = {"IN", "GND", "OUT"};
        s.binding.default_params = {{"VOUT", "5"}, {"VDROP", "0.5"}, {"ROUT", "0.1"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("VREF", "analog_ic", "Voltage Reference", "X", "analog", "ngspice_subckt",
                          "Precision shunt voltage reference (e.g. TL431 / LM4040).",
                          {"vref", "tl431", "reference", "analog"});
        // Pin order: 1=K (cathode), 2=A (anode)
        s.pins = {
            mk_pin("K", "K", 0, -30, "top", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("A", "A", 0, 30, "bottom", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard shunt regulator / Zener-reference symbol (vertical, K top, A bottom).
        s.primitives = {
            mk_line(0, -30, 0, -6),
            mk_poly({{-8, 8}, {8, 8}, {0, -6}}, true, "none", "body", 1.6),
            mk_poly({{-10, -9}, {-8, -6}, {8, -6}, {10, -3}}, false, "none", "body", 1.6),
            mk_line(0, 8, 0, 30),
        };
        s.params = {
            mk_param("VREF", "string", "2.5", "V", "Reference voltage", true),
            mk_param("RS", "string", "0.5", "Ohm", "Dynamic impedance"),
        };
        s.binding.subckt_name = "GEN_VREF";
        s.binding.inline_subckt =
            ".subckt GEN_VREF K A PARAMS: VREF=2.5 RS=0.5\n"
            "V1 K n1 {VREF}\n"
            "R1 n1 A {RS}\n"
            ".ends GEN_VREF";
        s.binding.pin_order = {"K", "A"};
        s.binding.default_params = {{"VREF", "2.5"}, {"RS", "0.5"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("SUM_AMP", "analog_ic", "Analog Summer", "X", "analog", "ngspice_subckt",
                          "Weighted 2-input analog summing block: OUT = KA*A + KB*B.",
                          {"summer", "adder", "mixer", "analog"});
        // Pin order: 1=A, 2=B, 3=OUT
        s.pins = {
            mk_pin("A", "A", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("B", "B", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("OUT", "OUT", 40, 0, "right", "output", "analog", false, 1, 0, 0, true),
        };
        // Standard summing junction circle with Sigma.
        s.primitives = {
            mk_circle(0, 0, 16, "body", "body", 1.6),
            mk_line(-40, -10, -12.5, -10, "pin", 1.3),
            mk_line(-40, 10, -12.5, 10, "pin", 1.3),
            mk_line(16, 0, 40, 0, "pin", 1.3),
            mk_text(0, 0, "Σ", 12.0, "accent"),
        };
        s.params = {
            mk_param("KA", "string", "1", "V/V", "Gain for input A", true),
            mk_param("KB", "string", "1", "V/V", "Gain for input B", true),
        };
        s.binding.subckt_name = "GEN_SUM";
        s.binding.inline_subckt =
            ".subckt GEN_SUM A B OUT PARAMS: KA=1 KB=1\n"
            "Bsum OUT 0 V = {KA}*v(A) + {KB}*v(B)\n"
            ".ends GEN_SUM";
        s.binding.pin_order = {"A", "B", "OUT"};
        s.binding.default_params = {{"KA", "1"}, {"KB", "1"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("XFMR", "analog_ic", "Transformer", "X", "analog", "ngspice_subckt",
                          "4-terminal coupled-inductor power/signal transformer.",
                          {"transformer", "xfmr", "magnetics", "inductor", "isolation"});
        // Pin order: 1=P1, 2=P2, 3=S1, 4=S2
        s.pins = {
            mk_pin("P1", "P1", -30, -20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("P2", "P2", -30, 20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("S1", "S1", 30, -20, "right", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("S2", "S2", 30, 20, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Standard iron-core transformer with 4 even coils per side and polarity dots.
        s.primitives = {
            mk_line(-30, -20, -12, -20), mk_line(-30, 20, -12, 20),
            mk_arc(-12, -15, 5, -90, 180), mk_arc(-12, -5, 5, -90, 180),
            mk_arc(-12, 5, 5, -90, 180), mk_arc(-12, 15, 5, -90, 180),
            mk_line(-2, -22, -2, 22, "muted", 1.5),
            mk_line(2, -22, 2, 22, "muted", 1.5),
            mk_arc(12, -15, 5, 90, 180), mk_arc(12, -5, 5, 90, 180),
            mk_arc(12, 5, 5, 90, 180), mk_arc(12, 15, 5, 90, 180),
            mk_line(12, -20, 30, -20), mk_line(12, 20, 30, 20),
            mk_circle(-16, -15, 1.6, "accent", "accent", 1.0),
            mk_circle(16, -15, 1.6, "accent", "accent", 1.0),
        };
        s.params = {
            mk_param("LP", "string", "10m", "H", "Primary inductance", true),
            mk_param("LS", "string", "10m", "H", "Secondary inductance", true),
            mk_param("K", "string", "0.999", "", "Coupling coefficient (0..1)"),
            mk_param("RP", "string", "0.5", "Ohm", "Primary winding resistance"),
            mk_param("RS", "string", "0.5", "Ohm", "Secondary winding resistance"),
        };
        s.binding.subckt_name = "GEN_XFMR";
        s.binding.inline_subckt =
            ".subckt GEN_XFMR P1 P2 S1 S2 PARAMS: LP=10m LS=10m K=0.999 RP=0.5 RS=0.5\n"
            "Rp P1 np {RP}\n"
            "Lp np P2 {LP}\n"
            "Rs S1 ns {RS}\n"
            "Ls ns S2 {LS}\n"
            "K1 Lp Ls {K}\n"
            ".ends GEN_XFMR";
        s.binding.pin_order = {"P1", "P2", "S1", "S2"};
        s.binding.default_params = {{"LP", "10m"}, {"LS", "10m"}, {"K", "0.999"}, {"RP", "0.5"}, {"RS", "0.5"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("XFMR_CT", "analog_ic", "Center-Tap Transformer", "X", "analog", "ngspice_subckt",
                          "5-terminal center-tapped secondary transformer.",
                          {"transformer", "center-tap", "magnetics", "power"});
        // Pin order: 1=P1, 2=P2, 3=S1, 4=CT, 5=S2
        s.pins = {
            mk_pin("P1", "P1", -30, -20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("P2", "P2", -30, 20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("S1", "S1", 30, -20, "right", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("CT", "CT", 30, 0, "right", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("S2", "S2", 30, 20, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        s.primitives = {
            mk_line(-30, -20, -12, -20), mk_line(-30, 20, -12, 20),
            mk_arc(-12, -15, 5, -90, 180), mk_arc(-12, -5, 5, -90, 180),
            mk_arc(-12, 5, 5, -90, 180), mk_arc(-12, 15, 5, -90, 180),
            mk_line(-2, -22, -2, 22, "muted", 1.5),
            mk_line(2, -22, 2, 22, "muted", 1.5),
            mk_arc(12, -15, 5, 90, 180), mk_arc(12, -5, 5, 90, 180),
            mk_arc(12, 5, 5, 90, 180), mk_arc(12, 15, 5, 90, 180),
            mk_line(12, -20, 30, -20),
            mk_line(12, 0, 30, 0),
            mk_line(12, 20, 30, 20),
            mk_circle(-16, -15, 1.6, "accent", "accent", 1.0),
            mk_circle(16, -15, 1.6, "accent", "accent", 1.0),
        };
        s.params = {
            mk_param("LP", "string", "10m", "H", "Primary inductance", true),
            mk_param("LS", "string", "5m", "H", "Each half-secondary inductance", true),
            mk_param("K", "string", "0.999", "", "Coupling coefficient"),
        };
        s.binding.subckt_name = "GEN_XFMR_CT";
        s.binding.inline_subckt =
            ".subckt GEN_XFMR_CT P1 P2 S1 CT S2 PARAMS: LP=10m LS=5m K=0.999\n"
            "Lp P1 P2 {LP}\n"
            "Ls1 S1 CT {LS}\n"
            "Ls2 CT S2 {LS}\n"
            "K1 Lp Ls1 {K}\n"
            "K2 Lp Ls2 {K}\n"
            "K3 Ls1 Ls2 {K}\n"
            ".ends GEN_XFMR_CT";
        s.binding.pin_order = {"P1", "P2", "S1", "CT", "S2"};
        s.binding.default_params = {{"LP", "10m"}, {"LS", "5m"}, {"K", "0.999"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("COUPLED_IND", "analog_ic", "Coupled Inductors", "X", "analog", "ngspice_subckt",
                          "Pair of magnetically coupled inductors (mutual inductance).",
                          {"coupled", "inductor", "mutual", "magnetics"});
        // Pin order: 1=L1+, 2=L1-, 3=L2+, 4=L2-
        s.pins = {
            mk_pin("L1+", "L1+", -30, -20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("L1-", "L1-", -30, 20, "left", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("L2+", "L2+", 30, -20, "right", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("L2-", "L2-", 30, 20, "right", "passive", "analog", false, 1, 0, 0, true),
        };
        // Air-core / dashed coupling symbol with mutual coupling arc and dots.
        s.primitives = {
            mk_line(-30, -20, -12, -20), mk_line(-30, 20, -12, 20),
            mk_arc(-12, -15, 5, -90, 180), mk_arc(-12, -5, 5, -90, 180),
            mk_arc(-12, 5, 5, -90, 180), mk_arc(-12, 15, 5, -90, 180),
            mk_line(0, -20, 0, 20, "muted", 1.2, "dash"),
            mk_arc(12, -15, 5, 90, 180), mk_arc(12, -5, 5, 90, 180),
            mk_arc(12, 5, 5, 90, 180), mk_arc(12, 15, 5, 90, 180),
            mk_line(12, -20, 30, -20), mk_line(12, 20, 30, 20),
            mk_circle(-16, -15, 1.6, "accent", "accent", 1.0),
            mk_circle(16, -15, 1.6, "accent", "accent", 1.0),
        };
        s.params = {
            mk_param("L1", "string", "1m", "H", "First inductance", true),
            mk_param("L2", "string", "1m", "H", "Second inductance", true),
            mk_param("K", "string", "0.95", "", "Magnetic coupling coefficient"),
        };
        s.binding.subckt_name = "GEN_COUPLED_IND";
        s.binding.inline_subckt =
            ".subckt GEN_COUPLED_IND L1P L1N L2P L2N PARAMS: L1=1m L2=1m K=0.95\n"
            "La L1P L1N {L1}\n"
            "Lb L2P L2N {L2}\n"
            "K1 La Lb {K}\n"
            ".ends GEN_COUPLED_IND";
        s.binding.pin_order = {"L1+", "L1-", "L2+", "L2-"};
        s.binding.default_params = {{"L1", "1m"}, {"L2", "1m"}, {"K", "0.95"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }

    // =========================================================================
    // SWITCHES & RELAYS
    // =========================================================================
    {
        auto s = base_sym("W_CSW", "switch", "Current-Controlled Switch", "X", "analog", "ngspice_subckt",
                          "4-terminal current-controlled switch with embedded 0 V current sense input.",
                          {"switch", "csw", "current"});
        // Subckt pin order: 1=1, 2=2, 3=C+, 4=C-
        s.pins = {
            mk_pin("1", "1", 40, -10, "right", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("2", "2", 40, 10, "right", "passive", "analog", false, 1, 0, 0, true),
            mk_pin("C+", "C+", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("C-", "C-", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
        };
        // Standard current-sense loop + dashed actuator + SPST switch contact.
        s.primitives = {
            mk_line(-40, -10, -20, -10),
            mk_line(-20, -10, -20, 10, "accent", 1.5),
            mk_line(-40, 10, -20, 10),
            mk_poly({{-23, -2}, {-20, 3}, {-17, -2}}, false, "none", "accent", 1.2),
            mk_line(-20, 0, 10, 0, "muted", 1.1, "dash"),
            mk_line(14, -10, 40, -10),
            mk_circle(14, -10, 2.0, "none", "body", 1.4),
            mk_line(14, -10, 4, 8, "body", 1.6),
            mk_circle(14, 10, 2.0, "none", "body", 1.4),
            mk_line(14, 10, 40, 10),
        };
        s.params = {
            mk_param("IT", "string", "10m", "A", "Threshold current", true),
            mk_param("IH", "string", "1m", "A", "Hysteresis current"),
            mk_param("RON", "string", "0.1", "Ohm", "Closed resistance"),
            mk_param("ROFF", "string", "1e9", "Ohm", "Open resistance"),
        };
        s.binding.subckt_name = "GEN_CSW";
        s.binding.inline_subckt =
            ".subckt GEN_CSW 1 2 CP CN PARAMS: IT=10m IH=1m RON=0.1 ROFF=1e9\n"
            "Vsens CP CN 0\n"
            "W1 1 2 Vsens CSW_MOD\n"
            ".model CSW_MOD CSW(It={IT} Ih={IH} Ron={RON} Roff={ROFF})\n"
            ".ends GEN_CSW";
        s.binding.pin_order = {"1", "2", "C+", "C-"};
        s.binding.default_params = {{"IT", "10m"}, {"IH", "1m"}, {"RON", "0.1"}, {"ROFF", "1e9"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("SPDT", "switch", "SPDT Relay / Switch", "X", "analog", "ngspice_subckt",
                          "Voltage-controlled single-pole double-throw relay with COM, NC, and NO contacts.",
                          {"relay", "spdt", "switch", "electromechanical"});
        // Subckt pin order: 1=C+, 2=C-, 3=COM, 4=NC, 5=NO
        s.pins = {
            mk_pin("C+", "C+", -40, -10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("C-", "C-", -40, 10, "left", "input", "analog", false, 1, 0, 0, true),
            mk_pin("COM", "COM", 40, 0, "right", "passive", "analog", true, 1, 0, 0, true),
            mk_pin("NC", "NC", 40, -20, "right", "passive", "analog", true, 1, 0, 0, true),
            mk_pin("NO", "NO", 40, 20, "right", "passive", "analog", true, 1, 0, 0, true),
        };
        // Standard relay coil on left + dashed linkage + SPDT hinged contacts on right.
        s.primitives = {
            mk_line(-40, -10, -22, -10),
            mk_rect(-28, -10, 12, 20, "none", "body", 1.5),
            mk_line(-28, 10, -16, -10, "muted", 1.1),
            mk_line(-40, 10, -22, 10),
            mk_line(-16, 0, 8, 0, "muted", 1.1, "dash"),
            // Contacts on right
            mk_line(18, -20, 40, -20),
            mk_circle(18, -20, 2.0, "none", "body", 1.4),
            mk_line(18, 20, 40, 20),
            mk_circle(18, 20, 2.0, "none", "body", 1.4),
            mk_line(2, 0, 40, 0),
            mk_circle(2, 0, 2.0, "none", "body", 1.4),
            // Hinged arm resting on NC
            mk_line(4, -1, 18, -18, "body", 1.7),
        };
        s.params = {
            mk_param("VT", "string", "2.5", "V", "Coil pull-in threshold voltage", true),
            mk_param("VH", "string", "0.2", "V", "Hysteresis voltage"),
            mk_param("RON", "string", "0.1", "Ohm", "Closed contact resistance"),
            mk_param("ROFF", "string", "1e9", "Ohm", "Open contact resistance"),
        };
        s.binding.subckt_name = "GEN_SPDT";
        s.binding.inline_subckt =
            ".subckt GEN_SPDT CP CN COM NC NO PARAMS: VT=2.5 VH=0.2 RON=0.1 ROFF=1e9\n"
            "Sno COM NO CP CN SW_NO\n"
            "Snc COM NC CP CN SW_NC\n"
            ".model SW_NO SW(Vt={VT} Vh={VH} Ron={RON} Roff={ROFF})\n"
            ".model SW_NC SW(Vt={VT} Vh={VH} Ron={ROFF} Roff={RON})\n"
            ".ends GEN_SPDT";
        s.binding.pin_order = {"C+", "C-", "COM", "NC", "NO"};
        s.binding.default_params = {{"VT", "2.5"}, {"VH", "0.2"}, {"RON", "0.1"}, {"ROFF", "1e9"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }

    // =========================================================================
    // DIGITAL LOGIC (Standard ANSI/IEEE Distinctive-Shape Gates + Sequential)
    // =========================================================================
    out.push_back(make_gate_1in("DIG_NOT", "NOT Gate", "d_inverter", "Digital logic inverter (Y = ~A).", true, {"digital", "gate", "not", "inverter"}));
    out.push_back(make_gate_1in("DIG_BUF", "Buffer Gate", "d_buffer", "Digital logic buffer (Y = A).", false, {"digital", "gate", "buffer"}));
    out.push_back(make_gate_2in("DIG_AND2", "AND Gate (2-In)", "d_and", "and", "2-input digital AND gate.", false, {"digital", "gate", "and"}));
    out.push_back(make_gate_2in("DIG_OR2", "OR Gate (2-In)", "d_or", "or", "2-input digital OR gate.", false, {"digital", "gate", "or"}));
    out.push_back(make_gate_2in("DIG_NAND2", "NAND Gate (2-In)", "d_nand", "and", "2-input digital NAND gate.", true, {"digital", "gate", "nand"}));
    out.push_back(make_gate_2in("DIG_NOR2", "NOR Gate (2-In)", "d_nor", "or", "2-input digital NOR gate.", true, {"digital", "gate", "nor"}));
    out.push_back(make_gate_2in("DIG_XOR2", "XOR Gate (2-In)", "d_xor", "xor", "2-input digital XOR gate.", false, {"digital", "gate", "xor"}));
    out.push_back(make_gate_2in("DIG_XNOR2", "XNOR Gate (2-In)", "d_xnor", "xor", "2-input digital XNOR gate.", true, {"digital", "gate", "xnor"}));
    {
        auto s = base_sym("DIG_DFF", "digital", "D Flip-Flop", "A", "digital", "ngspice_primitive",
                          "Edge-triggered D flip-flop with async reset (XSPICE d_dff).",
                          {"digital", "flipflop", "dff", "register", "sequential"});
        // Pin order matching template: 1=D, 2=CLK, 3=RST, 4=Q, 5=QN
        s.pins = {
            mk_pin("D", "D", -40, -10, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("CLK", "CLK", -40, 10, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("RST", "RST", 0, 30, "bottom", "input", "digital", true, 1, 0, 0, true),
            mk_pin("Q", "Q", 40, -10, "right", "output", "digital", true, 1, 0, 0, true),
            mk_pin("QN", "Q!", 40, 10, "right", "output", "digital", true, 1, 0, 0, true),
        };
        s.primitives = {
            mk_rect(-26, -24, 52, 48, "body"),
            mk_line(-40, -10, -26, -10, "pin", 1.3),
            mk_line(-40, 10, -26, 10, "pin", 1.3),
            mk_poly({{-26, 5}, {-18, 10}, {-26, 15}}, false, "none", "accent", 1.3),
            mk_line(0, 24, 0, 30, "pin", 1.3),
            mk_line(26, -10, 40, -10, "pin", 1.3),
            mk_line(26, 10, 40, 10, "pin", 1.3),
            mk_text(0, -10, "DFF", 7.0, "accent"),
        };
        s.params = {
            mk_param("clk_delay", "string", "1n", "s", "Clock-to-Q delay"),
            mk_param("rise_delay", "string", "1n", "s", "Output rise delay"),
            mk_param("fall_delay", "string", "1n", "s", "Output fall delay"),
        };
        s.binding.card_template = "{REF} {PIN:D} {PIN:CLK} NULL {PIN:RST} {PIN:Q} {PIN:QN} {MODEL}";
        s.binding.model_name = "gen_dff_mod";
        s.binding.inline_model = ".model gen_dff_mod d_dff(clk_delay=1n rise_delay=1n fall_delay=1n ic=0)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("DIG_TFF", "digital", "T Flip-Flop", "A", "digital", "ngspice_primitive",
                          "Edge-triggered toggle (T) flip-flop with async reset (XSPICE d_tff).",
                          {"digital", "flipflop", "tff", "divider", "sequential"});
        // Pin order matching template: 1=T, 2=CLK, 3=RST, 4=Q, 5=QN
        s.pins = {
            mk_pin("T", "T", -40, -10, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("CLK", "CLK", -40, 10, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("RST", "RST", 0, 30, "bottom", "input", "digital", true, 1, 0, 0, true),
            mk_pin("Q", "Q", 40, -10, "right", "output", "digital", true, 1, 0, 0, true),
            mk_pin("QN", "Q!", 40, 10, "right", "output", "digital", true, 1, 0, 0, true),
        };
        s.primitives = {
            mk_rect(-26, -24, 52, 48, "body"),
            mk_line(-40, -10, -26, -10, "pin", 1.3),
            mk_line(-40, 10, -26, 10, "pin", 1.3),
            mk_poly({{-26, 5}, {-18, 10}, {-26, 15}}, false, "none", "accent", 1.3),
            mk_line(0, 24, 0, 30, "pin", 1.3),
            mk_line(26, -10, 40, -10, "pin", 1.3),
            mk_line(26, 10, 40, 10, "pin", 1.3),
            mk_text(0, -10, "TFF", 7.0, "accent"),
        };
        s.params = {
            mk_param("clk_delay", "string", "1n", "s", "Clock-to-Q delay"),
            mk_param("rise_delay", "string", "1n", "s", "Output rise delay"),
            mk_param("fall_delay", "string", "1n", "s", "Output fall delay"),
        };
        s.binding.card_template = "{REF} {PIN:T} {PIN:CLK} NULL {PIN:RST} {PIN:Q} {PIN:QN} {MODEL}";
        s.binding.model_name = "gen_tff_mod";
        s.binding.inline_model = ".model gen_tff_mod d_tff(clk_delay=1n rise_delay=1n fall_delay=1n ic=0)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("DIG_JKFF", "digital", "JK Flip-Flop", "A", "digital", "ngspice_primitive",
                          "Edge-triggered JK flip-flop with async reset (XSPICE d_jkff).",
                          {"digital", "flipflop", "jkff", "sequential"});
        // Pin order matching template: 1=J, 2=K, 3=CLK, 4=RST, 5=Q, 6=QN
        s.pins = {
            mk_pin("J", "J", -40, -20, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("K", "K", -40, 20, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("CLK", "CLK", -40, 0, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("RST", "RST", 0, 30, "bottom", "input", "digital", true, 1, 0, 0, true),
            mk_pin("Q", "Q", 40, -10, "right", "output", "digital", true, 1, 0, 0, true),
            mk_pin("QN", "Q!", 40, 10, "right", "output", "digital", true, 1, 0, 0, true),
        };
        s.primitives = {
            mk_rect(-26, -28, 52, 56, "body"),
            mk_line(-40, -20, -26, -20, "pin", 1.3),
            mk_line(-40, 0, -26, 0, "pin", 1.3),
            mk_line(-40, 20, -26, 20, "pin", 1.3),
            mk_poly({{-26, -5}, {-18, 0}, {-26, 5}}, false, "none", "accent", 1.3),
            mk_line(0, 28, 0, 30, "pin", 1.3),
            mk_line(26, -10, 40, -10, "pin", 1.3),
            mk_line(26, 10, 40, 10, "pin", 1.3),
            mk_text(0, -10, "JK", 7.5, "accent"),
        };
        s.params = {
            mk_param("clk_delay", "string", "1n", "s", "Clock-to-Q delay"),
            mk_param("rise_delay", "string", "1n", "s", "Output rise delay"),
            mk_param("fall_delay", "string", "1n", "s", "Output fall delay"),
        };
        s.binding.card_template = "{REF} {PIN:J} {PIN:K} {PIN:CLK} NULL {PIN:RST} {PIN:Q} {PIN:QN} {MODEL}";
        s.binding.model_name = "gen_jkff_mod";
        s.binding.inline_model = ".model gen_jkff_mod d_jkff(clk_delay=1n rise_delay=1n fall_delay=1n ic=0)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("DIG_SRFF", "digital", "SR Flip-Flop", "A", "digital", "ngspice_primitive",
                          "Edge-triggered SR flip-flop (XSPICE d_srff).",
                          {"digital", "flipflop", "srff", "latch", "sequential"});
        // Pin order matching template: 1=S, 2=R, 3=CLK, 4=Q, 5=QN
        s.pins = {
            mk_pin("S", "S", -40, -20, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("R", "R", -40, 20, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("CLK", "CLK", -40, 0, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("Q", "Q", 40, -10, "right", "output", "digital", true, 1, 0, 0, true),
            mk_pin("QN", "Q!", 40, 10, "right", "output", "digital", true, 1, 0, 0, true),
        };
        s.primitives = {
            mk_rect(-26, -28, 52, 56, "body"),
            mk_line(-40, -20, -26, -20, "pin", 1.3),
            mk_line(-40, 0, -26, 0, "pin", 1.3),
            mk_line(-40, 20, -26, 20, "pin", 1.3),
            mk_poly({{-26, -5}, {-18, 0}, {-26, 5}}, false, "none", "accent", 1.3),
            mk_line(26, -10, 40, -10, "pin", 1.3),
            mk_line(26, 10, 40, 10, "pin", 1.3),
            mk_text(0, -10, "SR", 7.5, "accent"),
        };
        s.params = {
            mk_param("clk_delay", "string", "1n", "s", "Clock-to-Q delay"),
            mk_param("rise_delay", "string", "1n", "s", "Output rise delay"),
            mk_param("fall_delay", "string", "1n", "s", "Output fall delay"),
        };
        s.binding.card_template = "{REF} {PIN:S} {PIN:R} {PIN:CLK} NULL NULL {PIN:Q} {PIN:QN} {MODEL}";
        s.binding.model_name = "gen_srff_mod";
        s.binding.inline_model = ".model gen_srff_mod d_srff(clk_delay=1n rise_delay=1n fall_delay=1n ic=0)";
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("DIG_MUX2", "digital", "2:1 MUX (Verilator)", "U", "digital", "verilator_dcosim",
                          "2-to-1 digital multiplexer implemented in SystemVerilog for Verilator co-simulation.",
                          {"digital", "mux", "verilog", "verilator", "combinational"});
        // Pin order: 1=A, 2=B, 3=SEL, 4=Y
        s.pins = {
            mk_pin("a", "A", -40, -20, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("b", "B", -40, 0, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("sel", "SEL", -40, 20, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("y", "Y", 40, 0, "right", "output", "digital", true, 1, 0, 0, true),
        };
        s.primitives = {
            mk_poly({{-26, -28}, {26, -16}, {26, 16}, {-26, 28}}, true, "body", "body", 1.6),
            mk_line(-40, -20, -26, -20, "pin", 1.3),
            mk_line(-40, 0, -26, 0, "pin", 1.3),
            mk_line(-40, 20, -26, 20, "pin", 1.3),
            mk_line(26, 0, 40, 0, "pin", 1.3),
            mk_text(2, 0, "MUX", 7.0, "accent"),
        };
        s.binding.top_module = "gen_mux2";
        s.binding.inline_source =
            "module gen_mux2(input logic a, input logic b, input logic sel, output logic y);\n"
            "  assign y = sel ? b : a;\n"
            "endmodule\n";
        s.binding.port_map = {
            {"a", "a", 0, 0}, {"b", "b", 0, 0}, {"sel", "sel", 0, 0}, {"y", "y", 0, 0},
        };
        compute_bbox(s);
        out.push_back(std::move(s));
    }
    {
        auto s = base_sym("DIG_CNT4", "digital", "4-Bit Counter (Verilator)", "U", "digital", "verilator_dcosim",
                          "Synchronous 4-bit binary up-counter with active-high reset (Verilator co-simulation).",
                          {"digital", "counter", "verilog", "verilator", "bus", "sequential"});
        // Pin order: 1=CLK, 2=RST, 3=Q[3:0]
        s.pins = {
            mk_pin("clk", "CLK", -40, -10, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("rst", "RST", -40, 10, "left", "input", "digital", true, 1, 0, 0, true),
            mk_pin("q", "Q[3:0]", 40, 0, "right", "output", "digital", true, 4, 3, 0, true),
        };
        s.primitives = {
            mk_rect(-26, -24, 52, 48, "body"),
            mk_line(-40, -10, -26, -10, "pin", 1.3),
            mk_poly({{-26, -15}, {-18, -10}, {-26, -5}}, false, "none", "accent", 1.3),
            mk_line(-40, 10, -26, 10, "pin", 1.3),
            mk_line(26, 0, 40, 0, "pin", 2.0),
            mk_text(0, -10, "CNT4", 7.0, "accent"),
        };
        s.params = {
            mk_param("MAX_VAL", "int", "15", "", "Terminal count wrap value", true),
        };
        s.binding.top_module = "gen_cnt4";
        s.binding.inline_source =
            "module gen_cnt4 #(parameter int MAX_VAL = 15) (\n"
            "  input  logic clk,\n"
            "  input  logic rst,\n"
            "  output logic [3:0] q\n"
            ");\n"
            "  always_ff @(posedge clk or posedge rst) begin\n"
            "    if (rst) q <= 4'd0;\n"
            "    else if (q == MAX_VAL[3:0]) q <= 4'd0;\n"
            "    else q <= q + 4'd1;\n"
            "  end\n"
            "endmodule\n";
        s.binding.port_map = {
            {"clk", "clk", 0, 0}, {"rst", "rst", 0, 0}, {"q", "q", 3, 0},
        };
        s.binding.module_params = {{"MAX_VAL", "15"}};
        compute_bbox(s);
        out.push_back(std::move(s));
    }
}

} // namespace mixsim::core

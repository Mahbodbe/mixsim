"""Shared generic built-in symbol catalog & ngspice/Verilator parameter presets."""

from __future__ import annotations

import copy
import re
from typing import Any, Optional

from workspace import run_mixsim_tool

CATEGORY_ORDER: tuple[tuple[str, str], ...] = (
    ("passive", "PASSIVES"),
    ("source", "SOURCES & POWER"),
    ("semiconductor", "SEMICONDUCTORS"),
    ("analog_ic", "ANALOG ICs & MAGNETICS"),
    ("switch", "SWITCHES & RELAYS"),
    ("digital", "DIGITAL LOGIC"),
)

CATEGORY_LABELS: dict[str, str] = {k: v for k, v in CATEGORY_ORDER}

SPICE_MODEL_TYPES: tuple[str, ...] = (
    "D", "NPN", "PNP", "NMOS", "PMOS", "NJF", "PJF", "SW", "CSW",
    "d_inverter", "d_buffer", "d_and", "d_or", "d_nand", "d_nor",
    "d_xor", "d_xnor", "d_dff", "d_tff", "d_jkff", "d_srff",
)

BRIDGE_PRESETS: dict[str, dict[str, float]] = {
    "3.3V CMOS": {"vil": 0.8, "vih": 2.0, "vol": 0.0, "voh": 3.3, "t_rise": 1e-9, "t_fall": 1e-9, "r_out": 50.0, "rise_delay": 1e-9, "fall_delay": 1e-9},
    "5.0V TTL": {"vil": 0.8, "vih": 2.0, "vol": 0.2, "voh": 4.5, "t_rise": 2e-9, "t_fall": 2e-9, "r_out": 50.0, "rise_delay": 2e-9, "fall_delay": 2e-9},
    "2.5V CMOS": {"vil": 0.7, "vih": 1.7, "vol": 0.0, "voh": 2.5, "t_rise": 1e-9, "t_fall": 1e-9, "r_out": 40.0, "rise_delay": 1e-9, "fall_delay": 1e-9},
    "1.8V LVCMOS": {"vil": 0.54, "vih": 1.26, "vol": 0.0, "voh": 1.8, "t_rise": 0.5e-9, "t_fall": 0.5e-9, "r_out": 33.0, "rise_delay": 0.5e-9, "fall_delay": 0.5e-9},
}


def _p(
    name: str,
    ptype: str,
    default: str,
    unit: str,
    description: str,
    show: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "type": ptype,
        "default": default,
        "unit": unit,
        "description": description,
        "show_on_schematic": show,
    }


ENGINE_PARAM_PRESETS: dict[str, list[dict[str, Any]]] = {
    "R": [
        _p("value", "string", "1k", "Ohm", "Nominal resistance", True),
        _p("tc1", "string", "0", "1/C", "First-order temperature coefficient"),
        _p("tc2", "string", "0", "1/C^2", "Second-order temperature coefficient"),
        _p("temp", "string", "27", "C", "Instance operating temperature"),
        _p("m", "float", "1", "", "Parallel device multiplier"),
        _p("ac", "string", "", "Ohm", "AC-analysis resistance override"),
    ],
    "C": [
        _p("value", "string", "1u", "F", "Capacitance", True),
        _p("ic", "string", "", "V", "Initial capacitor voltage (.tran UIC)"),
        _p("m", "float", "1", "", "Parallel device multiplier"),
        _p("temp", "string", "27", "C", "Instance operating temperature"),
    ],
    "L": [
        _p("value", "string", "1m", "H", "Inductance", True),
        _p("ic", "string", "", "A", "Initial inductor current (.tran UIC)"),
        _p("m", "float", "1", "", "Parallel device multiplier"),
        _p("temp", "string", "27", "C", "Instance operating temperature"),
    ],
    "D": [
        _p("IS", "string", "2.52e-9", "A", "Saturation current"),
        _p("N", "string", "1.752", "", "Emission coefficient (ideality factor)"),
        _p("RS", "string", "0.568", "Ohm", "Ohmic series resistance"),
        _p("BV", "string", "100", "V", "Reverse breakdown voltage", True),
        _p("IBV", "string", "1e-3", "A", "Current at reverse breakdown voltage"),
        _p("CJO", "string", "4p", "F", "Zero-bias junction capacitance"),
        _p("VJ", "string", "0.75", "V", "Junction potential"),
        _p("M", "string", "0.4", "", "Junction grading coefficient"),
        _p("TT", "string", "20n", "s", "Transit time"),
        _p("EG", "string", "1.11", "eV", "Activation energy (1.11 Si, 0.69 Schottky, 1.9 Red LED)"),
        _p("XTI", "string", "3.0", "", "Saturation current temperature exponent"),
    ],
    "BJT": [
        _p("BF", "string", "250", "", "Ideal maximum forward beta (current gain)", True),
        _p("BR", "string", "1", "", "Ideal maximum reverse beta"),
        _p("IS", "string", "14.34f", "A", "Transport saturation current"),
        _p("VAF", "string", "74", "V", "Forward Early voltage"),
        _p("VAR", "string", "0", "V", "Reverse Early voltage"),
        _p("IKF", "string", "0.28", "A", "Corner for forward beta high-current roll-off"),
        _p("ISE", "string", "0", "A", "B-E leakage saturation current"),
        _p("NF", "string", "1.0", "", "Forward current emission coefficient"),
        _p("RB", "string", "0", "Ohm", "Zero-bias base resistance"),
        _p("RC", "string", "0", "Ohm", "Collector ohmic resistance"),
        _p("RE", "string", "0", "Ohm", "Emitter ohmic resistance"),
        _p("CJE", "string", "22p", "F", "B-E zero-bias depletion capacitance"),
        _p("CJC", "string", "7.3p", "F", "B-C zero-bias depletion capacitance"),
        _p("TF", "string", "0", "s", "Ideal forward transit time"),
        _p("TR", "string", "0", "s", "Ideal reverse transit time"),
    ],
    "MOS": [
        _p("VTO", "string", "2.0", "V", "Zero-bias threshold voltage", True),
        _p("KP", "string", "0.12", "A/V^2", "Transconductance parameter"),
        _p("LAMBDA", "string", "0", "1/V", "Channel-length modulation"),
        _p("GAMMA", "string", "0", "V^0.5", "Bulk threshold parameter"),
        _p("PHI", "string", "0.6", "V", "Surface inversion potential"),
        _p("RD", "string", "0.5", "Ohm", "Drain ohmic resistance"),
        _p("RS", "string", "0.5", "Ohm", "Source ohmic resistance"),
        _p("CBD", "string", "0", "F", "Zero-bias B-D junction capacitance"),
        _p("CBS", "string", "0", "F", "Zero-bias B-S junction capacitance"),
        _p("CGSO", "string", "0", "F/m", "Gate-source overlap capacitance per meter"),
        _p("CGDO", "string", "0", "F/m", "Gate-drain overlap capacitance per meter"),
    ],
    "JFET": [
        _p("VTO", "string", "-1.5", "V", "Pinch-off threshold voltage", True),
        _p("BETA", "string", "1.125m", "A/V^2", "Transconductance parameter"),
        _p("LAMBDA", "string", "2.3m", "1/V", "Channel-length modulation"),
        _p("RD", "string", "1", "Ohm", "Drain resistance"),
        _p("RS", "string", "1", "Ohm", "Source resistance"),
        _p("CGS", "string", "4p", "F", "Zero-bias G-S junction capacitance"),
        _p("CGD", "string", "4p", "F", "Zero-bias G-D junction capacitance"),
        _p("PB", "string", "1", "V", "Gate junction potential"),
    ],
    "SW": [
        _p("VT", "string", "2.5", "V", "Threshold control voltage", True),
        _p("VH", "string", "0.1", "V", "Hysteresis voltage"),
        _p("RON", "string", "0.1", "Ohm", "Closed (ON) resistance"),
        _p("ROFF", "string", "1e9", "Ohm", "Open (OFF) resistance"),
    ],
    "CSW": [
        _p("IT", "string", "10m", "A", "Threshold control current", True),
        _p("IH", "string", "1m", "A", "Hysteresis current"),
        _p("RON", "string", "0.1", "Ohm", "Closed (ON) resistance"),
        _p("ROFF", "string", "1e9", "Ohm", "Open (OFF) resistance"),
    ],
    "V": [
        _p("dc", "string", "5", "V", "DC voltage level", True),
        _p("ac_mag", "string", "1", "V", "Small-signal AC magnitude"),
        _p("ac_phase", "string", "0", "deg", "Small-signal AC phase"),
    ],
    "B": [
        _p("expr", "string", "0", "", "Arbitrary SPICE behavioral expression", True),
        _p("tc1", "string", "0", "1/C", "Linear temperature coefficient"),
    ],
    "T": [
        _p("z0", "string", "50", "Ohm", "Characteristic impedance", True),
        _p("td", "string", "5n", "s", "One-way propagation delay", True),
    ],
    "DIG": [
        _p("rise_delay", "string", "1n", "s", "Output rising propagation delay"),
        _p("fall_delay", "string", "1n", "s", "Output falling propagation delay"),
        _p("clk_delay", "string", "1n", "s", "Clock-to-output delay (flip-flops)"),
        _p("input_load", "string", "1p", "F", "Equivalent input load capacitance"),
        _p("ic", "int", "0", "", "Initial logic state (0 or 1)"),
    ],
    "VERILATOR": [
        _p("clk_hz", "string", "", "Hz", "Clock frequency hint for transient timestep sizing"),
        _p("vil", "float", "0.8", "V", "A2D logic-LOW input threshold"),
        _p("vih", "float", "2.0", "V", "A2D logic-HIGH input threshold"),
        _p("vol", "float", "0.0", "V", "D2A logic-LOW output voltage"),
        _p("voh", "float", "3.3", "V", "D2A logic-HIGH output voltage"),
        _p("t_rise", "string", "1n", "s", "D2A output rise time"),
        _p("t_fall", "string", "1n", "s", "D2A output fall time"),
        _p("r_out", "float", "50", "Ohm", "D2A output series resistance"),
        _p("rise_delay", "string", "1n", "s", "A2D rising delay"),
        _p("fall_delay", "string", "1n", "s", "A2D falling delay"),
    ],
}

_BUILTIN_CACHE: Optional[list[dict[str, Any]]] = None


def load_builtin_catalog(force_refresh: bool = False) -> list[dict[str, Any]]:
    """Fetch all built-in generic symbols from the C++ core registry (cached)."""
    global _BUILTIN_CACHE
    if _BUILTIN_CACHE is not None and not force_refresh:
        return copy.deepcopy(_BUILTIN_CACHE)
    env = run_mixsim_tool("symbol.list", {"include_builtins": True})
    if env.get("ok"):
        items = env.get("data", {}).get("symbols", [])
        if isinstance(items, list) and items:
            _BUILTIN_CACHE = items
            return copy.deepcopy(items)
    return []


def find_builtin_by_id(symbol_id: str) -> Optional[dict[str, Any]]:
    if not symbol_id:
        return None
    for s in load_builtin_catalog():
        if s.get("id") == symbol_id:
            return s
        short = str(s.get("id", "")).rsplit(":", 1)[-1]
        if short == symbol_id:
            return s
    return None


def parse_spice_model_card(inline_model: str) -> tuple[str, str, dict[str, str]]:
    """Parse '.model NAME TYPE(k=v ...)' into (name, type, params_dict)."""
    text = (inline_model or "").strip()
    if not text:
        return ("", "", {})
    m = re.match(r"^\s*\.model\s+(\S+)\s+([A-Za-z0-9_]+)\s*(?:\((.*)\))?\s*$", text, re.IGNORECASE | re.DOTALL)
    if not m:
        return ("", "", {})
    name, mtype, body = m.group(1), m.group(2), m.group(3) or ""
    params: dict[str, str] = {}
    for tok in body.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k.strip():
                params[k.strip()] = v.strip()
    return (name, mtype, params)


def format_spice_model_card(model_name: str, model_type: str, params: dict[str, str]) -> str:
    mname = (model_name or "CUSTOM_MOD").strip()
    mtype = (model_type or "D").strip()
    pairs = " ".join(f"{k}={v}" for k, v in params.items() if k.strip() and str(v).strip() != "")
    return f".model {mname} {mtype}({pairs})" if pairs else f".model {mname} {mtype}"


def _preset_key_for_symbol(sym: dict[str, Any]) -> str:
    backend = str(sym.get("backend", ""))
    if backend == "verilator_dcosim":
        return "VERILATOR"
    b = sym.get("binding", {})
    inline_model = str(b.get("inline_model", ""))
    _, mtype, _ = parse_spice_model_card(inline_model)
    mup = mtype.upper()
    if mup == "D":
        return "D"
    if mup in ("NPN", "PNP"):
        return "BJT"
    if mup in ("NMOS", "PMOS"):
        return "MOS"
    if mup in ("NJF", "PJF"):
        return "JFET"
    if mup == "SW":
        return "SW"
    if mup == "CSW":
        return "CSW"
    if mtype.lower().startswith("d_"):
        return "DIG"

    ref = str(sym.get("ref_prefix", "")).upper()
    if ref == "R":
        return "R"
    if ref == "C":
        return "C"
    if ref == "L":
        return "L"
    if ref == "D":
        return "D"
    if ref == "Q":
        return "BJT"
    if ref == "M":
        return "MOS"
    if ref == "J":
        return "JFET"
    if ref == "S":
        return "SW"
    if ref == "W":
        return "CSW"
    if ref == "B":
        return "B"
    if ref == "T":
        return "T"
    if ref in ("V", "I"):
        return "V"
    if ref == "A":
        return "DIG"
    return ""


def get_engine_params_for_symbol(sym: dict[str, Any]) -> list[dict[str, Any]]:
    """Return curated ngspice/Verilator parameters supported by `sym` and its base generic component."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []

    def add_list(items: list[dict[str, Any]]) -> None:
        for pr in items:
            name = str(pr.get("name", "")).strip()
            if name and name.lower() not in seen:
                seen.add(name.lower())
                out.append(copy.deepcopy(pr))

    base_id = str(sym.get("base_symbol_id", ""))
    base_sym = find_builtin_by_id(base_id) if base_id else None
    if base_sym:
        add_list(base_sym.get("params", []))

    key = _preset_key_for_symbol(sym) or (_preset_key_for_symbol(base_sym) if base_sym else "")
    if key and key in ENGINE_PARAM_PRESETS:
        add_list(ENGINE_PARAM_PRESETS[key])

    if str(sym.get("backend", "")) == "ngspice_subckt":
        for k, v in (sym.get("binding", {}).get("default_params") or {}).items():
            if str(k).lower() not in seen:
                seen.add(str(k).lower())
                out.append(_p(str(k), "string", str(v), "", "Subcircuit parameter", False))

    if str(sym.get("backend", "")) == "verilator_dcosim":
        for k, v in (sym.get("binding", {}).get("module_params") or {}).items():
            if str(k).lower() not in seen:
                seen.add(str(k).lower())
                out.append(_p(str(k), "string", str(v), "", "Verilog module parameter", False))
        add_list(ENGINE_PARAM_PRESETS["VERILATOR"])

    return out


def generate_netlist_preview(sym: dict[str, Any]) -> str:
    """Produce a realistic ngspice or Verilator d_cosim preview for the symbol."""
    ref = f"{sym.get('ref_prefix') or 'U'}1"
    backend = str(sym.get("backend", "ngspice_primitive"))
    binding = sym.get("binding", {})
    pins = sym.get("pins", [])
    pin_nodes = {str(p.get("id", "")): f"net_{str(p.get('id', 'n')).lower()}" for p in pins}
    params = sym.get("params", [])

    if backend in ("ngspice_primitive", "ngspice_model"):
        tpl = str(binding.get("card_template", "")) or f"{ref} " + " ".join(pin_nodes.values())
        mname = str(binding.get("model_name", "MOD"))
        val = "1k"
        for pr in params:
            if str(pr.get("name", "")).lower() == "value" and pr.get("default"):
                val = str(pr["default"])
                break
        kv_pairs = [
            f"{pr['name']}={pr['default']}"
            for pr in params
            if pr.get("name") and str(pr.get("name")).lower() != "value" and str(pr.get("default", "")) != ""
        ]
        line = tpl.replace("{REF}", ref).replace("{MODEL}", mname).replace("{VALUE}", val).replace("{PARAMS}", " ".join(kv_pairs))
        for pid, node in pin_nodes.items():
            line = line.replace("{PIN:" + pid + "}", node)
        for pr in params:
            line = line.replace("{PARAM:" + str(pr.get("name", "")) + "}", str(pr.get("default", "")))
        lines = [line.strip()]
        inline_m = str(binding.get("inline_model", "")).strip()
        if inline_m:
            lines.append(inline_m)
        elif binding.get("model_file"):
            lines.insert(0, f'.include "{binding["model_file"]}"')
        return "\n".join(lines)

    if backend == "ngspice_subckt":
        sub_name = str(binding.get("subckt_name", "SUBCKT"))
        order = [str(x) for x in (binding.get("pin_order") or [p.get("id", "") for p in pins])]
        nodes = " ".join(pin_nodes.get(pid, "0") for pid in order)
        defaults = dict(binding.get("default_params") or {})
        for pr in params:
            if pr.get("name") and str(pr.get("default", "")) != "":
                defaults[str(pr["name"])] = str(pr["default"])
        pstr = " ".join(f"{k}={v}" for k, v in defaults.items())
        xref = ref if ref.upper().startswith("X") else f"X_{ref}"
        lines = []
        if binding.get("subckt_file"):
            lines.append(f'.include "{binding["subckt_file"]}"')
        lines.append(f"{xref} {nodes} {sub_name}" + (f" {pstr}" if pstr else ""))
        if binding.get("inline_subckt"):
            lines.append("")
            lines.append(str(binding["inline_subckt"]).strip())
        return "\n".join(lines)

    if backend == "verilator_dcosim":
        top = str(binding.get("top_module", "block"))
        pmap = binding.get("port_map", [])
        ins, outs = [], []
        pin_dir = {str(p.get("id", "")): str(p.get("direction", "input")) for p in pins}
        for m in pmap:
            pid = str(m.get("pin_id", ""))
            msb, lsb = int(m.get("msb", 0)), int(m.get("lsb", 0))
            node = pin_nodes.get(pid, pid)
            if msb != lsb:
                node = f"{node}[{msb}:{lsb}]"
            if pin_dir.get(pid) == "output":
                outs.append(node)
            else:
                ins.append(node)
        lines = [
            f"// Verilator top module: {top}",
            f"a_{ref} [{' '.join(ins)}] [{' '.join(outs)}] {top}_mod",
            f'.model {top}_mod d_cosim simulation="<compiled_{top}.dll>"',
        ]
        if binding.get("module_params"):
            mp = ", ".join(f"{k}={v}" for k, v in binding["module_params"].items())
            lines.append(f"// Parameters: {mp}")
        if binding.get("clk_hint_hz"):
            lines.append(f"// Clock hint: {binding['clk_hint_hz']:g} Hz")
        if binding.get("bridge"):
            b = binding["bridge"]
            lines.append(
                f"// Bridge: VIL={b.get('vil', 0.8)}V VIH={b.get('vih', 2.0)}V "
                f"VOL={b.get('vol', 0.0)}V VOH={b.get('voh', 3.3)}V Rout={b.get('r_out', 50)}Ohm"
            )
        if binding.get("source_files"):
            lines.append("// Sources: " + ", ".join(binding["source_files"]))
        return "\n".join(lines)

    return ""

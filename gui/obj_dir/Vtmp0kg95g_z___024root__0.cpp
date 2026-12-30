// Verilated -*- C++ -*-
// DESCRIPTION: Verilator output: Design implementation internals
// See Vtmp0kg95g_z.h for the primary calling header

#include "Vtmp0kg95g_z__pch.h"

void Vtmp0kg95g_z___024root___eval_sample(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_sample\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
}

#ifdef VL_DEBUG
VL_ATTR_COLD void Vtmp0kg95g_z___024root___dump_triggers__ico(const ::VlUnpacked<::QData/*63:0*/, 2> &triggers, const ::std::string &tag);
#endif  // VL_DEBUG

bool Vtmp0kg95g_z___024root___eval_ico(Vtmp0kg95g_z___024root* vlSelf, ::CData/*0:0*/ firstIteration) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_ico\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
    // Body
    vlSelfRef.__VicoTriggered[1U] = ((0xfffffffffffffffeULL 
                                      & vlSelfRef.__VicoTriggered[1U]) 
                                     | (::IData)((::IData)(firstIteration)));
    {
        // Body
        // Inlined CFunc: _eval_triggers_vec__ico
        vlSelfRef.__VicoTriggered[0U] = (::QData)((::IData)(
                                                            ((::IData)(vlSelfRef.__VprimaryPorts.clk) 
                                                             != (::IData)(vlSelfRef.__Vtrigprevexpr___TOP__clk__0))));
        vlSelfRef.__Vtrigprevexpr___TOP__clk__0 = vlSelfRef.__VprimaryPorts.clk;
    }
#ifdef VL_DEBUG
    if (VL_UNLIKELY(vlSymsp->_vm_contextp__->debug())) {
        Vtmp0kg95g_z___024root___dump_triggers__ico(vlSelfRef.__VicoTriggered, "ico"s);
    }
#endif
    return (0U);
}

#ifdef VL_DEBUG
VL_ATTR_COLD void Vtmp0kg95g_z___024root___dump_triggers__act(const ::VlUnpacked<::QData/*63:0*/, 1> &triggers, const ::std::string &tag);
#endif  // VL_DEBUG
void Vtmp0kg95g_z___024root___trigger_orInto__act_vec_vec(::VlUnpacked<::QData/*63:0*/, 1> &out, const ::VlUnpacked<::QData/*63:0*/, 1> &in);

bool Vtmp0kg95g_z___024root___eval_act(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_act\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
    // Body
    {
        // Body
        // Inlined CFunc: _eval_triggers_vec__act
        vlSelfRef.__VactTriggered[0U] = (::QData)((::IData)(
                                                            ((::IData)(vlSelfRef.__VprimaryPorts.clk) 
                                                             & (~ (::IData)(vlSelfRef.__Vtrigprevexpr___TOP__clk__1)))));
        vlSelfRef.__Vtrigprevexpr___TOP__clk__1 = vlSelfRef.__VprimaryPorts.clk;
    }
#ifdef VL_DEBUG
    if (VL_UNLIKELY(vlSymsp->_vm_contextp__->debug())) {
        Vtmp0kg95g_z___024root___dump_triggers__act(vlSelfRef.__VactTriggered, "act"s);
    }
#endif
    Vtmp0kg95g_z___024root___trigger_orInto__act_vec_vec(vlSelfRef.__VnbaTriggered, vlSelfRef.__VactTriggered);
    return (0U);
}

bool Vtmp0kg95g_z___024root___eval_inact(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_inact\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
    // Body
    return (0U);
}

bool Vtmp0kg95g_z___024root___trigger_anySet__act(const ::VlUnpacked<::QData/*63:0*/, 1> &in);
void Vtmp0kg95g_z___024root___trigger_clear__act(::VlUnpacked<::QData/*63:0*/, 1> &out);

bool Vtmp0kg95g_z___024root___eval_nba(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_nba\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
    // Locals
    ::CData/*0:0*/ __VnbaExecute;
    // Body
    __VnbaExecute = Vtmp0kg95g_z___024root___trigger_anySet__act(vlSelfRef.__VnbaTriggered);
    if (__VnbaExecute) {
        {
            // Body
            // Inlined CFunc: _eval_body__nba
            if ((((1ULL & vlSelfRef.__VnbaTriggered[0U])) != 0ULL)) {
                {
                    // Body
                    // Inlined CFunc: _nba_sequent__TOP__0
                    vlSelfRef.__VprimaryPorts.q = (1U 
                                                   & (~ (::IData)(vlSelfRef.__VprimaryPorts.q)));
                }
            }
        }
        Vtmp0kg95g_z___024root___trigger_clear__act(vlSelfRef.__VnbaTriggered);
    }
    return (__VnbaExecute);
}

bool Vtmp0kg95g_z___024root___eval_obs(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_obs\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
    // Body
    return (0U);
}

bool Vtmp0kg95g_z___024root___eval_react(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_react\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
    // Body
    return (0U);
}

void Vtmp0kg95g_z___024root___eval_postponed(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_postponed\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
}

void Vtmp0kg95g_z___024root___eval_rtmdcomb(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_rtmdcomb\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
}

bool Vtmp0kg95g_z___024root___trigger_anySet__ico(const ::VlUnpacked<::QData/*63:0*/, 2> &in) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___trigger_anySet__ico\n"); );
    // Locals
    ::IData/*31:0*/ n;
    // Body
    n = 0U;
    do {
        if (in[n]) {
            return (1U);
        }
        n = ((::IData)(1U) + n);
    } while ((2U > n));
    return (0U);
}

bool Vtmp0kg95g_z___024root___trigger_anySet__act(const ::VlUnpacked<::QData/*63:0*/, 1> &in) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___trigger_anySet__act\n"); );
    // Locals
    ::IData/*31:0*/ n;
    // Body
    n = 0U;
    do {
        if (in[n]) {
            return (1U);
        }
        n = ((::IData)(1U) + n);
    } while ((1U > n));
    return (0U);
}

void Vtmp0kg95g_z___024root___trigger_orInto__act_vec_vec(::VlUnpacked<::QData/*63:0*/, 1> &out, const ::VlUnpacked<::QData/*63:0*/, 1> &in) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___trigger_orInto__act_vec_vec\n"); );
    // Locals
    ::IData/*31:0*/ n;
    // Body
    n = 0U;
    do {
        out[n] = (out[n] | in[n]);
        n = ((::IData)(1U) + n);
    } while ((0U >= n));
}

void Vtmp0kg95g_z___024root___trigger_clear__act(::VlUnpacked<::QData/*63:0*/, 1> &out) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___trigger_clear__act\n"); );
    // Locals
    ::IData/*31:0*/ n;
    // Body
    n = 0U;
    do {
        out[n] = 0ULL;
        n = ((::IData)(1U) + n);
    } while ((1U > n));
}

#ifdef VL_DEBUG
void Vtmp0kg95g_z___024root___eval_debug_assertions(Vtmp0kg95g_z___024root* vlSelf) {
    VL_DEBUG_IF(VL_DBG_MSGF("+    Vtmp0kg95g_z___024root___eval_debug_assertions\n"); );
    Vtmp0kg95g_z__Syms* const __restrict vlSymsp VL_ATTR_UNUSED = vlSelf->vlSymsp;
    auto& vlSelfRef = std::ref(*vlSelf).get();
    // Body
    if (VL_UNLIKELY(((vlSelfRef.__VprimaryPorts.clk 
                      & 0xfeU)))) {
        Verilated::overWidthError("clk");
    }
}
#endif  // VL_DEBUG

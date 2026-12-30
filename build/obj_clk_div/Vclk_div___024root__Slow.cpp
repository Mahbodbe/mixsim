// Verilated -*- C++ -*-
// DESCRIPTION: Verilator output: Design implementation internals
// See Vclk_div.h for the primary calling header

#include "Vclk_div__pch.h"

void Vclk_div___024root___ctor_var_reset(Vclk_div___024root* vlSelf);

void Vclk_div___024root__ctor(Vclk_div___024root* vlSelf, Vclk_div__Syms* symsp, const char* namep) {
    vlSelf->vlSymsp = symsp;
    vlSelf->vlNamep = strdup(namep);
    // Construct members
    // Reset structure values
    Vclk_div___024root___ctor_var_reset(vlSelf);
}

Vclk_div___024root::Vclk_div___024root(Vclk_div__Syms* symsp, const char* namep) {
    Vclk_div___024root__ctor(this, symsp, namep);
}

void Vclk_div___024root__dtor(Vclk_div___024root* vlSelf) {
    // Destroy members
    VL_DO_DANGLING(std::free(const_cast<char*>(vlSelf->vlNamep)), vlSelf->vlNamep);
}

Vclk_div___024root::~Vclk_div___024root() {
    Vclk_div___024root__dtor(this);
}

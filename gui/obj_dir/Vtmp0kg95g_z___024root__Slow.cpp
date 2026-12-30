// Verilated -*- C++ -*-
// DESCRIPTION: Verilator output: Design implementation internals
// See Vtmp0kg95g_z.h for the primary calling header

#include "Vtmp0kg95g_z__pch.h"

void Vtmp0kg95g_z___024root___ctor_var_reset(Vtmp0kg95g_z___024root* vlSelf);

void Vtmp0kg95g_z___024root__ctor(Vtmp0kg95g_z___024root* vlSelf, Vtmp0kg95g_z__Syms* symsp, const char* namep) {
    vlSelf->vlSymsp = symsp;
    vlSelf->vlNamep = strdup(namep);
    // Construct members
    // Reset structure values
    Vtmp0kg95g_z___024root___ctor_var_reset(vlSelf);
}

Vtmp0kg95g_z___024root::Vtmp0kg95g_z___024root(Vtmp0kg95g_z__Syms* symsp, const char* namep) {
    Vtmp0kg95g_z___024root__ctor(this, symsp, namep);
}

void Vtmp0kg95g_z___024root__dtor(Vtmp0kg95g_z___024root* vlSelf) {
    // Destroy members
    VL_DO_DANGLING(std::free(const_cast<char*>(vlSelf->vlNamep)), vlSelf->vlNamep);
}

Vtmp0kg95g_z___024root::~Vtmp0kg95g_z___024root() {
    Vtmp0kg95g_z___024root__dtor(this);
}

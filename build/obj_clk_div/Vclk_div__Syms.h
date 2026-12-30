// Verilated -*- C++ -*-
// DESCRIPTION: Verilator output: Symbol table internal header
//
// Internal details; most calling programs do not need this header,
// unless using verilator public meta comments.

#ifndef VERILATED_VCLK_DIV__SYMS_H_
#define VERILATED_VCLK_DIV__SYMS_H_  // guard

#include "verilated.h"

// INCLUDE MODEL CLASS

#include "Vclk_div.h"

// INCLUDE MODULE CLASSES
#include "Vclk_div___024root.h"

// SYMS CLASS (contains all model state)
class alignas(VL_CACHE_LINE_BYTES) Vclk_div__Syms final : public VerilatedSyms {
  public:
    // INTERNAL STATE
    Vclk_div* const __Vm_modelp;
    const bool __Vm_isRoot;
    std::string __Vm_topNames[2];
    VlDeleter __Vm_deleter;
    bool& __Vm_didInit;

    // MODULE INSTANCE STATE
    union {
        struct {
            Vclk_div___024root             TOP;
        } vlInst;
    };

    // CONSTRUCTORS
    Vclk_div__Syms(VerilatedContext* contextp, Vclk_div* modelp, const char* namep, bool isRoot);
    ~Vclk_div__Syms();

    // METHODS
    const char* name() const { return vlInst.TOP.vlNamep; }
};

#endif  // guard

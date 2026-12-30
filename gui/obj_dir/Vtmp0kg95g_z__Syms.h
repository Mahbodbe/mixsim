// Verilated -*- C++ -*-
// DESCRIPTION: Verilator output: Symbol table internal header
//
// Internal details; most calling programs do not need this header,
// unless using verilator public meta comments.

#ifndef VERILATED_VTMP0KG95G_Z__SYMS_H_
#define VERILATED_VTMP0KG95G_Z__SYMS_H_  // guard

#include "verilated.h"

// INCLUDE MODEL CLASS

#include "Vtmp0kg95g_z.h"

// INCLUDE MODULE CLASSES
#include "Vtmp0kg95g_z___024root.h"

// SYMS CLASS (contains all model state)
class alignas(VL_CACHE_LINE_BYTES) Vtmp0kg95g_z__Syms final : public VerilatedSyms {
  public:
    // INTERNAL STATE
    Vtmp0kg95g_z* const __Vm_modelp;
    const bool __Vm_isRoot;
    std::string __Vm_topNames[2];
    VlDeleter __Vm_deleter;
    bool& __Vm_didInit;

    // MODULE INSTANCE STATE
    union {
        struct {
            Vtmp0kg95g_z___024root         TOP;
        } vlInst;
    };

    // CONSTRUCTORS
    Vtmp0kg95g_z__Syms(VerilatedContext* contextp, Vtmp0kg95g_z* modelp, const char* namep, bool isRoot);
    ~Vtmp0kg95g_z__Syms();

    // METHODS
    const char* name() const { return vlInst.TOP.vlNamep; }
};

#endif  // guard

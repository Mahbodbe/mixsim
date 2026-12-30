// Verilated -*- C++ -*-
// DESCRIPTION: Verilator output: Model implementation (design independent parts)

#include "Vtmp0kg95g_z__pch.h"

//============================================================
// Constructors

Vtmp0kg95g_z::Vtmp0kg95g_z(VerilatedContext* _vcontextp__, const char* _vcname__)
    : Vtmp0kg95g_z{_vcontextp__, _vcname__, true} {}

Vtmp0kg95g_z::Vtmp0kg95g_z(VerilatedContext* _vcontextp__, const char* _vcname__, bool _vcisRoot__)
    : VerilatedModel{*_vcontextp__}
    , vlSymsp{new Vtmp0kg95g_z__Syms(contextp(), this, _vcname__, _vcisRoot__)}
    , m_evalLoop{*this, /*convergeLimit:*/ 10000}
    , clk{vlSymsp->vlInst.TOP.__VprimaryPorts.clk}
    , q{vlSymsp->vlInst.TOP.__VprimaryPorts.q}
    , rootp{&(vlSymsp->vlInst.TOP)}
{
    // Register model with the context
    contextp()->addModel(this);
}

Vtmp0kg95g_z::Vtmp0kg95g_z(const char* _vcname__)
    : Vtmp0kg95g_z(Verilated::threadContextp(), _vcname__)
{
}

//============================================================
// Destructor

Vtmp0kg95g_z::~Vtmp0kg95g_z() {
    delete vlSymsp;
}

//============================================================
// Evaluation function

#ifdef VL_DEBUG
void Vtmp0kg95g_z___024root___eval_debug_assertions(Vtmp0kg95g_z___024root* vlSelf);
#endif  // VL_DEBUG
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_static(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_initial(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD bool Vtmp0kg95g_z___024root___eval_stl(Vtmp0kg95g_z___024root* vlSelf, ::CData/*0:0*/ firstIteration);
void Vtmp0kg95g_z___024root___eval_sample(Vtmp0kg95g_z___024root* vlSelf);
bool Vtmp0kg95g_z___024root___eval_ico(Vtmp0kg95g_z___024root* vlSelf, ::CData/*0:0*/ firstIteration);
bool Vtmp0kg95g_z___024root___eval_act(Vtmp0kg95g_z___024root* vlSelf);
bool Vtmp0kg95g_z___024root___eval_inact(Vtmp0kg95g_z___024root* vlSelf);
bool Vtmp0kg95g_z___024root___eval_nba(Vtmp0kg95g_z___024root* vlSelf);
bool Vtmp0kg95g_z___024root___eval_obs(Vtmp0kg95g_z___024root* vlSelf);
bool Vtmp0kg95g_z___024root___eval_react(Vtmp0kg95g_z___024root* vlSelf);
void Vtmp0kg95g_z___024root___eval_postponed(Vtmp0kg95g_z___024root* vlSelf);
void Vtmp0kg95g_z___024root___eval_rtmdcomb(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_final(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_dump_triggers__stl(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_dump_triggers__ico(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_dump_triggers__act(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_dump_triggers__nba(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_dump_triggers__obs(Vtmp0kg95g_z___024root* vlSelf);
VL_ATTR_COLD void Vtmp0kg95g_z___024root___eval_dump_triggers__react(Vtmp0kg95g_z___024root* vlSelf);

void Vtmp0kg95g_z::eval_step() {
    VL_DEBUG_IF(VL_DBG_MSGF("+++++TOP Evaluate Vtmp0kg95g_z::eval_step\n"); );
    m_evalLoop.eval();
}

void Vtmp0kg95g_z::evalBegin() {
#ifdef VL_DEBUG
    // Debug assertions
    Vtmp0kg95g_z___024root___eval_debug_assertions(&(vlSymsp->vlInst.TOP));
#endif  // VL_DEBUG
    vlSymsp->__Vm_deleter.deleteAll();
}

void Vtmp0kg95g_z::evalEnd() {
    // Evaluate cleanup
    Verilated::endOfEval(vlSymsp->__Vm_evalMsgQp);
}

void Vtmp0kg95g_z::evalStatic() {
    Vtmp0kg95g_z___024root___eval_static(&(vlSymsp->vlInst.TOP));
}

void Vtmp0kg95g_z::evalInitial() {
    Vtmp0kg95g_z___024root___eval_initial(&(vlSymsp->vlInst.TOP));
}

bool Vtmp0kg95g_z::evalStl(bool firstIteration) {
    return Vtmp0kg95g_z___024root___eval_stl(&(vlSymsp->vlInst.TOP), firstIteration);
}

void Vtmp0kg95g_z::evalSample() {
    Vtmp0kg95g_z___024root___eval_sample(&(vlSymsp->vlInst.TOP));
}

bool Vtmp0kg95g_z::evalIco(bool firstIteration) {
    return Vtmp0kg95g_z___024root___eval_ico(&(vlSymsp->vlInst.TOP), firstIteration);
}

bool Vtmp0kg95g_z::evalAct() {
    return Vtmp0kg95g_z___024root___eval_act(&(vlSymsp->vlInst.TOP));
}

bool Vtmp0kg95g_z::evalInact() {
    return Vtmp0kg95g_z___024root___eval_inact(&(vlSymsp->vlInst.TOP));
}

bool Vtmp0kg95g_z::evalNba() {
    return Vtmp0kg95g_z___024root___eval_nba(&(vlSymsp->vlInst.TOP));
}

bool Vtmp0kg95g_z::evalObs() {
    return Vtmp0kg95g_z___024root___eval_obs(&(vlSymsp->vlInst.TOP));
}

bool Vtmp0kg95g_z::evalReact() {
    return Vtmp0kg95g_z___024root___eval_react(&(vlSymsp->vlInst.TOP));
}

void Vtmp0kg95g_z::evalPostponed() {
    Vtmp0kg95g_z___024root___eval_postponed(&(vlSymsp->vlInst.TOP));
}

void Vtmp0kg95g_z::evalRtmdcomb() {
    Vtmp0kg95g_z___024root___eval_rtmdcomb(&(vlSymsp->vlInst.TOP));
}

void Vtmp0kg95g_z::evalFinal() {
    Vtmp0kg95g_z___024root___eval_final(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vtmp0kg95g_z::dumpTriggersStl() {
    Vtmp0kg95g_z___024root___eval_dump_triggers__stl(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vtmp0kg95g_z::dumpTriggersIco() {
    Vtmp0kg95g_z___024root___eval_dump_triggers__ico(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vtmp0kg95g_z::dumpTriggersAct() {
    Vtmp0kg95g_z___024root___eval_dump_triggers__act(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vtmp0kg95g_z::dumpTriggersNba() {
    Vtmp0kg95g_z___024root___eval_dump_triggers__nba(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vtmp0kg95g_z::dumpTriggersObs() {
    Vtmp0kg95g_z___024root___eval_dump_triggers__obs(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vtmp0kg95g_z::dumpTriggersReact() {
    Vtmp0kg95g_z___024root___eval_dump_triggers__react(&(vlSymsp->vlInst.TOP));
}

//============================================================
// Events and timing

bool Vtmp0kg95g_z::eventsPending() { return false; }

uint64_t Vtmp0kg95g_z::nextTimeSlot() {
    VL_FATAL_MT(__FILE__, __LINE__, "", "No delays in the design");
    return 0;
}

//============================================================
// Utilities

const char* Vtmp0kg95g_z::name() const {
    return vlSymsp->name();
}

//============================================================
// Invoke final blocks

VL_ATTR_COLD void Vtmp0kg95g_z::final() {
    contextp()->executingFinal(true);
    evalFinal();
    contextp()->executingFinal(false);
}

//============================================================
// Implementations of abstract methods from VerilatedModel


const char* Vtmp0kg95g_z::hierName() const { return vlSymsp->name(); }
const char* Vtmp0kg95g_z::modelName() const { return "Vtmp0kg95g_z"; }
unsigned Vtmp0kg95g_z::threads() const { return 1; }
void Vtmp0kg95g_z::prepareClone() const { contextp()->prepareClone(); }
void Vtmp0kg95g_z::atClone() const {
    contextp()->threadPoolpOnClone();
}

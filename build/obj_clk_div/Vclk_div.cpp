// Verilated -*- C++ -*-
// DESCRIPTION: Verilator output: Model implementation (design independent parts)

#include "Vclk_div__pch.h"

//============================================================
// Constructors

Vclk_div::Vclk_div(VerilatedContext* _vcontextp__, const char* _vcname__)
    : Vclk_div{_vcontextp__, _vcname__, true} {}

Vclk_div::Vclk_div(VerilatedContext* _vcontextp__, const char* _vcname__, bool _vcisRoot__)
    : VerilatedModel{*_vcontextp__}
    , vlSymsp{new Vclk_div__Syms(contextp(), this, _vcname__, _vcisRoot__)}
    , m_evalLoop{*this, /*convergeLimit:*/ 10000}
    , clk{vlSymsp->vlInst.TOP.__VprimaryPorts.clk}
    , q{vlSymsp->vlInst.TOP.__VprimaryPorts.q}
    , rootp{&(vlSymsp->vlInst.TOP)}
{
    // Register model with the context
    contextp()->addModel(this);
}

Vclk_div::Vclk_div(const char* _vcname__)
    : Vclk_div(Verilated::threadContextp(), _vcname__)
{
}

//============================================================
// Destructor

Vclk_div::~Vclk_div() {
    delete vlSymsp;
}

//============================================================
// Evaluation function

#ifdef VL_DEBUG
void Vclk_div___024root___eval_debug_assertions(Vclk_div___024root* vlSelf);
#endif  // VL_DEBUG
VL_ATTR_COLD void Vclk_div___024root___eval_static(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_initial(Vclk_div___024root* vlSelf);
VL_ATTR_COLD bool Vclk_div___024root___eval_stl(Vclk_div___024root* vlSelf, ::CData/*0:0*/ firstIteration);
void Vclk_div___024root___eval_sample(Vclk_div___024root* vlSelf);
bool Vclk_div___024root___eval_ico(Vclk_div___024root* vlSelf, ::CData/*0:0*/ firstIteration);
bool Vclk_div___024root___eval_act(Vclk_div___024root* vlSelf);
bool Vclk_div___024root___eval_inact(Vclk_div___024root* vlSelf);
bool Vclk_div___024root___eval_nba(Vclk_div___024root* vlSelf);
bool Vclk_div___024root___eval_obs(Vclk_div___024root* vlSelf);
bool Vclk_div___024root___eval_react(Vclk_div___024root* vlSelf);
void Vclk_div___024root___eval_postponed(Vclk_div___024root* vlSelf);
void Vclk_div___024root___eval_rtmdcomb(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_final(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_dump_triggers__stl(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_dump_triggers__ico(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_dump_triggers__act(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_dump_triggers__nba(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_dump_triggers__obs(Vclk_div___024root* vlSelf);
VL_ATTR_COLD void Vclk_div___024root___eval_dump_triggers__react(Vclk_div___024root* vlSelf);

void Vclk_div::eval_step() {
    VL_DEBUG_IF(VL_DBG_MSGF("+++++TOP Evaluate Vclk_div::eval_step\n"); );
    m_evalLoop.eval();
}

void Vclk_div::evalBegin() {
#ifdef VL_DEBUG
    // Debug assertions
    Vclk_div___024root___eval_debug_assertions(&(vlSymsp->vlInst.TOP));
#endif  // VL_DEBUG
    vlSymsp->__Vm_deleter.deleteAll();
}

void Vclk_div::evalEnd() {
    // Evaluate cleanup
    Verilated::endOfEval(vlSymsp->__Vm_evalMsgQp);
}

void Vclk_div::evalStatic() {
    Vclk_div___024root___eval_static(&(vlSymsp->vlInst.TOP));
}

void Vclk_div::evalInitial() {
    Vclk_div___024root___eval_initial(&(vlSymsp->vlInst.TOP));
}

bool Vclk_div::evalStl(bool firstIteration) {
    return Vclk_div___024root___eval_stl(&(vlSymsp->vlInst.TOP), firstIteration);
}

void Vclk_div::evalSample() {
    Vclk_div___024root___eval_sample(&(vlSymsp->vlInst.TOP));
}

bool Vclk_div::evalIco(bool firstIteration) {
    return Vclk_div___024root___eval_ico(&(vlSymsp->vlInst.TOP), firstIteration);
}

bool Vclk_div::evalAct() {
    return Vclk_div___024root___eval_act(&(vlSymsp->vlInst.TOP));
}

bool Vclk_div::evalInact() {
    return Vclk_div___024root___eval_inact(&(vlSymsp->vlInst.TOP));
}

bool Vclk_div::evalNba() {
    return Vclk_div___024root___eval_nba(&(vlSymsp->vlInst.TOP));
}

bool Vclk_div::evalObs() {
    return Vclk_div___024root___eval_obs(&(vlSymsp->vlInst.TOP));
}

bool Vclk_div::evalReact() {
    return Vclk_div___024root___eval_react(&(vlSymsp->vlInst.TOP));
}

void Vclk_div::evalPostponed() {
    Vclk_div___024root___eval_postponed(&(vlSymsp->vlInst.TOP));
}

void Vclk_div::evalRtmdcomb() {
    Vclk_div___024root___eval_rtmdcomb(&(vlSymsp->vlInst.TOP));
}

void Vclk_div::evalFinal() {
    Vclk_div___024root___eval_final(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vclk_div::dumpTriggersStl() {
    Vclk_div___024root___eval_dump_triggers__stl(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vclk_div::dumpTriggersIco() {
    Vclk_div___024root___eval_dump_triggers__ico(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vclk_div::dumpTriggersAct() {
    Vclk_div___024root___eval_dump_triggers__act(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vclk_div::dumpTriggersNba() {
    Vclk_div___024root___eval_dump_triggers__nba(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vclk_div::dumpTriggersObs() {
    Vclk_div___024root___eval_dump_triggers__obs(&(vlSymsp->vlInst.TOP));
}

VL_ATTR_COLD void Vclk_div::dumpTriggersReact() {
    Vclk_div___024root___eval_dump_triggers__react(&(vlSymsp->vlInst.TOP));
}

//============================================================
// Events and timing

bool Vclk_div::eventsPending() { return false; }

uint64_t Vclk_div::nextTimeSlot() {
    VL_FATAL_MT(__FILE__, __LINE__, "", "No delays in the design");
    return 0;
}

//============================================================
// Utilities

const char* Vclk_div::name() const {
    return vlSymsp->name();
}

//============================================================
// Invoke final blocks

VL_ATTR_COLD void Vclk_div::final() {
    contextp()->executingFinal(true);
    evalFinal();
    contextp()->executingFinal(false);
}

//============================================================
// Implementations of abstract methods from VerilatedModel


const char* Vclk_div::hierName() const { return vlSymsp->name(); }
const char* Vclk_div::modelName() const { return "Vclk_div"; }
unsigned Vclk_div::threads() const { return 1; }
void Vclk_div::prepareClone() const { contextp()->prepareClone(); }
void Vclk_div::atClone() const {
    contextp()->threadPoolpOnClone();
}

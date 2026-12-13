# -*- coding: utf-8 -*-
"""Capability gates for the solidification & melting model (plan s6), as pure functions.

The tables come from the v13 source reading in ``planning/pcm/01_V13_CONTRACT.md`` s9: the
gates read what a solver module *assembles*, never its name as an allow-list. ``RegionFacts``
is filled by ``foamflow.coredb.solidification_db.region_facts`` (and by tests).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .entry import (MaterialFacts, Resolved, SolidificationEntry, resolve)

# --- 01 s9 -----------------------------------------------------------------------------------
#: modules with a momentum equation that takes fvModels sources
MOMENTUM_MODULES = frozenset({
    'incompressibleFluid', 'isothermalFluid', 'fluid', 'multicomponentFluid', 'XiFluid',
    'shockFluid', 'compressibleMultiphaseVoF'})
#: modules that solve a thermo energy field (h or e) and call fvModels().source(rho, he)
THERMO_ENERGY_MODULES = frozenset({'fluid', 'multicomponentFluid', 'XiFluid', 'shockFluid'})
#: modules whose energy equation is written for T itself
T_EQUATION_MODULES = frozenset({'compressibleMultiphaseVoF'})
#: modules with the buoyancy object (g registered when p_rgh is read)
GRAVITY_MODULES = frozenset({'fluid', 'multicomponentFluid', 'XiFluid'})
#: modules with no energy equation at all: the latent heat would be silently dropped
NO_ENERGY_MODULES = frozenset({'incompressibleFluid', 'isothermalFluid'})
#: density depends on T for these material density specifications (01 s9, last paragraph)
T_DEPENDENT_DENSITY = frozenset({
    'boussinesq', 'polynomial', 'rPolynomial', 'perfectGas', 'perfectFluid', 'table',
    'incompressiblePerfectGas', 'PengRobinsonGas'})


@dataclass
class RegionFacts:
    """The case facts the gates read for one region."""
    region: str = ''
    is_fluid: bool = True
    solver_module: str = 'fluid'
    energy_on: bool = True
    uses_prgh: bool = False
    gravity: tuple = (0.0, 0.0, 0.0)
    T_initial: Optional[float] = None
    #: lowest / highest temperature of the case (initial and boundary), K; None when not known
    T_window: Optional[tuple] = None
    material: Optional[MaterialFacts] = None
    #: probes that failed while the facts were read (the check then used default facts)
    probe_failures: list = field(default_factory=list)
    #: the other region type information: a laminar/turbulent flag is not a gate

    @property
    def gravity_nonzero(self) -> bool:
        return any(abs(float(c)) > 1e-30 for c in self.gravity)

    @property
    def solver_has_gravity(self) -> bool:
        """The buoyancy object exists (``g`` is registered): module with it, and p_rgh read (01 s6)."""
        return self.solver_module in GRAVITY_MODULES and self.uses_prgh


@dataclass
class GateResult:
    gate: int
    name: str
    ok: bool
    reason: str = ''
    warnings: list = field(default_factory=list)


@dataclass
class BuoyancyDecision:
    """Plan s6 gate 5: exactly one carrier of thermal buoyancy."""
    ok: bool = True
    carrier: str = 'none'            # 'solver' | 'model' | 'none'
    row: int = 0                     # which row of the plan table (1..4); 0 when refused earlier
    beta: float = 0.0                # the value written to the model
    needs_g: bool = False            # the model must carry g itself (no registered g)
    g: tuple = (0.0, 0.0, 0.0)
    reason: str = ''
    warnings: list = field(default_factory=list)

    @property
    def text(self) -> str:
        return {'solver': 'solver (T-dependent density)',
                'model': 'this model (Boussinesq term)',
                'none': 'nothing (thermal buoyancy off)'}[self.carrier]


def buoyancy_decision(entry: SolidificationEntry, facts: RegionFacts, res: Optional[Resolved] = None
                      ) -> BuoyancyDecision:
    """The buoyancy table of plan s6 gate 5, written once and used by the gate, the writer and the page."""
    mat = facts.material or MaterialFacts()
    res = res or resolve(entry, mat)
    d = BuoyancyDecision(needs_g=not facts.solver_has_gravity,
                         g=tuple(float(c) for c in facts.gravity))
    t_dependent = mat.density_is_T_dependent
    if entry.useBuoyancy:
        if not facts.gravity_nonzero:
            d.carrier, d.row, d.beta = 'none', 3 if not facts.solver_has_gravity else 2, 0.0
            d.warnings.append('Thermal buoyancy is on, but gravity is zero (Setup > General): the model '
                              'is written with beta 0.')
            return d
        if facts.solver_has_gravity and t_dependent:
            d.carrier, d.row, d.beta = 'solver', 1, 0.0
            return d
        if res.beta is None or res.rhoRef is None:
            d.ok = False
            d.reason = ('Thermal buoyancy is carried by this model and needs beta and rhoRef: the '
                        'region material gives no thermal expansion coefficient. Enter beta on the page '
                        '(or switch buoyancy off).')
            return d
        d.carrier = 'model'
        d.beta = float(res.beta)
        d.row = 2 if facts.solver_has_gravity else 3
        return d
    # useBuoyancy = False: nothing carries it, beta 0, the solver must not either (row 4)
    d.carrier, d.row, d.beta = 'none', 4, 0.0
    if facts.solver_has_gravity and facts.gravity_nonzero and t_dependent:
        d.ok = False
        d.reason = ('Thermal buoyancy is off, but solver buoyancy is still active: the solver has gravity '
                    f'and the region density ({mat.density_spec}) depends on temperature. Use a constant '
                    'density, switch gravity off, or include thermal buoyancy.')
    return d


def _check_window(mat: MaterialFacts, window: Optional[tuple]) -> tuple:
    """(failures, warnings) of the operating-window rule (plan s5.4)."""
    failures, warnings = [], []
    if window is None:
        return failures, warnings
    lo, hi = window
    for prop, spec, tlo, thi in mat.model_ranges:
        if tlo is None or thi is None:
            warnings.append(f'The range of the {prop} model ({spec}) is not recorded: cannot check it '
                            f'against the case temperatures {lo:g}..{hi:g} K.')
        elif lo < tlo - 1e-9 or hi > thi + 1e-9:
            failures.append(f'The {prop} model ({spec}) is valid for {tlo:g}..{thi:g} K, the case uses '
                            f'{lo:g}..{hi:g} K. Frozen cells are evaluated below the liquid range; use the '
                            'constant form or a table that covers the window.')
    return failures, warnings


def evaluate_gates(entry: SolidificationEntry, facts: RegionFacts, res: Optional[Resolved] = None) -> list:
    """The five gates of plan s6 for one entry, in order. ``GateResult.ok`` per gate; never raises."""
    mat = facts.material
    res = res or resolve(entry, mat)
    out = []
    mod = facts.solver_module

    # 1. momentum equation active in the region (rules out solid regions and conduction-only solvers)
    if not facts.is_fluid:
        r1 = GateResult(1, 'momentum', False,
                        f'Region "{facts.region}" is a solid region: it has no momentum equation, so '
                        'melting convection and the mushy-zone damping cannot act. Make it a fluid region; '
                        'frozen state is produced by the initial temperature and Cu, not by a solid region.')
    elif mod not in MOMENTUM_MODULES:
        r1 = GateResult(1, 'momentum', False,
                        f'Solver module "{mod}" has no momentum equation that takes fvModels sources.')
    else:
        r1 = GateResult(1, 'momentum', True)
    out.append(r1)

    # 2. an energy equation is assembled in the region
    if not facts.energy_on:
        r2 = GateResult(2, 'energy', False, 'The Energy model is off (Setup > Models > Energy): '
                        'the latent heat has no equation to enter.')
    elif mod in NO_ENERGY_MODULES:
        r2 = GateResult(2, 'energy', False,
                        f'Solver module "{mod}" assembles no energy equation (v13 thermophysicalPredictor is empty): '
                        'the latent-heat source would be silently dropped. Use a compressible solver (fluid).')
    elif mod in THERMO_ENERGY_MODULES or mod in T_EQUATION_MODULES:
        r2 = GateResult(2, 'energy', True)
    else:
        r2 = GateResult(2, 'energy', False, f'Solver module "{mod}" has not been verified to assemble an energy '
                        'equation that takes fvModels sources.')
    out.append(r2)

    # 3. thermoMode matches the equation actually assembled
    if entry.thermoMode == 'thermo':
        if mod in THERMO_ENERGY_MODULES and facts.energy_on:
            r3 = GateResult(3, 'thermoMode', True)
        else:
            r3 = GateResult(3, 'thermoMode', False,
                            'thermoMode thermo registers the latent heat on the thermo energy field (h or e), '
                            f'which solver module "{mod}" does not solve here.')
    else:
        warn = []
        if mod in T_EQUATION_MODULES and facts.energy_on:
            ok, reason = True, ''
        elif mod in THERMO_ENERGY_MODULES:
            ok, reason = False, (f'thermoMode lookup registers the latent heat on T, but solver module "{mod}" '
                                 'solves an enthalpy / internal-energy equation and none for T: the source would '
                                 'be silently inactive. Use thermoMode thermo.')
        else:
            ok, reason = False, (f'thermoMode lookup needs an equation for T, which solver module "{mod}" '
                                 'does not assemble.')
        if ok and res.CpRef is None:
            ok, reason = False, 'thermoMode lookup needs CpRef (specific heat), and none is set or derivable.'
        r3 = GateResult(3, 'thermoMode', ok, reason, warn)
    out.append(r3)

    # 4. the region's material carries a complete phaseChange block; its models cover the window
    if mat is None:
        r4 = GateResult(4, 'material', False, f'Region "{facts.region}" has no material assigned.')
    elif not mat.has_phase_change:
        r4 = GateResult(4, 'material', False,
                        f'The material "{mat.name}" of region "{facts.region}" has no complete solid-liquid '
                        f'phase-change block (missing: {", ".join(mat.missing_phase_change)}). Edit the material, '
                        'or assign a PCM material from the library.')
    else:
        fails, warns = _check_window(mat, facts.T_window)
        r4 = GateResult(4, 'material', not fails, ' '.join(fails), warns)
    out.append(r4)

    # 5. buoyancy: exactly one mechanism
    d = buoyancy_decision(entry, facts, res)
    out.append(GateResult(5, 'buoyancy', d.ok, d.reason, list(d.warnings)))
    return out


def first_failure(results: list) -> Optional[GateResult]:
    return next((r for r in results if not r.ok), None)


def refusal_text(entry: SolidificationEntry, results: list) -> str:
    """One line per failed gate, for ``GenerationReport.error`` and the page."""
    return '; '.join(f'gate {r.gate} ({r.name}): {r.reason}' for r in results if not r.ok)

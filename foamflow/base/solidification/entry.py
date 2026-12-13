# -*- coding: utf-8 -*-
"""One dedicated solidification / melting entry (plan s4) and the values derived from it.

No Qt and no CoreDB here: everything takes plain data so the rules are testable on
their own. ``foamflow.coredb.solidification_db`` reads and writes the entries and
builds the ``MaterialFacts`` / ``RegionFacts`` from the stored case.

Unit and meaning of every field is in ``planning/pcm/01_V13_CONTRACT.md``. The fields
``Cu``, ``q``, ``relax`` and ``alpha1e`` are *optional*: ``None`` means "not written, the
OpenFOAM default applies" (that is what lets a hand-written YAML entry be promoted
without changing the dictionary). A value set on the page is stored and written.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Optional

SCHEMA_VERSION = 1
MODEL_KIND = 'solidificationMelting'
DEFAULT_NAME = 'solidificationMelting'

NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

INITIAL_STATES = ('fromTemperature', 'liquid', 'solid', 'fraction')
THERMO_MODES = ('thermo', 'lookup')
SCOPES = ('all', 'zones')

# v13 defaults (SM.H:95-112) and the plan's bounds (s4).
OF_DEFAULTS = {'Cu': 1.0e5, 'q': 1.0e-3, 'relax': 0.9, 'alpha1e': 0.0}
# ``BOUNDS['Cu']`` is the rho-form range (kg/(m3 s)); the page and the gates use ``cu_bounds(module)``,
# because in incompressibleFluid Cu is kinematic (1/s, divided by rho; 01_V13_CONTRACT s7).
BOUNDS = {
    'Cu': (1.0e3, 1.0e8),
    'q': (1.0e-6, 1.0e-1),
    'relax': (0.1, 1.0),
}

# The single value the contract verified for "every cell of the region" (01 s2: only the
# lowercase word was run; other capitalisations are not assumed to work).
CELLZONE_ALL = 'all'


@dataclass
class SolidificationEntry:
    region: str = ''
    name: str = DEFAULT_NAME
    enabled: bool = False
    cellZoneScope: str = 'all'
    cellZones: list = field(default_factory=list)
    initialState: str = 'fromTemperature'
    initialFraction: Optional[float] = None
    # per-entry overrides of the region material's phaseChange block (None = take the material's)
    Tsol: Optional[float] = None
    Tliq: Optional[float] = None
    L: Optional[float] = None
    numericalMushyHalfWidth: float = 0.0
    Cu: Optional[float] = None
    q: Optional[float] = None
    relax: Optional[float] = None
    alpha1e: Optional[float] = None
    thermoMode: str = 'thermo'
    CpRef: Optional[float] = None
    rhoRef: Optional[float] = None
    beta: Optional[float] = None
    useBuoyancy: bool = True
    promotedFromAdditional: bool = False
    promotedFromYamlIndex: Optional[int] = None
    promotedFromYaml: str = ''
    schemaVersion: int = SCHEMA_VERSION

    @property
    def key(self) -> tuple:
        return (self.region, self.name)

    @property
    def label(self) -> str:
        return f'{self.name}' + (f' (region {self.region})' if self.region else '')

    @property
    def alpha1_field(self) -> str:
        """The stored melt-fraction field of the stock model (SM.C:283-284)."""
        return alpha1_field_name(self.name)

    def copy(self, **changes) -> 'SolidificationEntry':
        return replace(self, **changes)


def alpha1_field_name(model_name: str) -> str:
    return f'{model_name}:alpha1'


def alpha1_file_name(model_name: str, *, windows: Optional[bool] = None) -> str:
    """File name of the stored fraction in a time directory.

    A colon in a Windows file name is an NTFS alternate data stream, so the writer cannot
    create ``name:alpha1`` from a Windows process. The WSL drive mapping stores a colon as
    U+F03A and gives it back as ``:`` inside WSL (measured, scratch_pcm/gui_tmp); on a POSIX
    host the plain colon is right.
    """
    import os
    if windows is None:
        windows = os.name == 'nt'
    return f'{model_name}{chr(0xF03A) if windows else ":"}alpha1'


# --------------------------------------------------------------------------- material facts
@dataclass
class MaterialFacts:
    """What the entry needs from the region's assigned material (plan s5.3-5.4)."""
    mid: str = ''
    name: str = ''
    phase: str = 'liquid'
    Tsolidus: Optional[float] = None
    Tliquidus: Optional[float] = None
    latentHeatFusion: Optional[float] = None
    density_spec: str = 'constant'          # CoreDB density/specification
    specific_heat_spec: str = 'constant'
    transport_spec: str = 'constant'
    rho_const: Optional[float] = None
    boussinesq: Optional[tuple] = None      # (rho0, T0, beta)
    cp_const: Optional[float] = None
    beta_material: Optional[float] = None   # thermal/thermalExpansionCoeff when present
    rho_of_T: object = None                 # callable T -> rho, or None
    cp_of_T: object = None                  # callable T -> cp, or None
    # (property, spec, Tlo, Thi) for every T-dependent model whose valid range is known;
    # Tlo/Thi None when the range is not recorded
    model_ranges: list = field(default_factory=list)
    library_id: str = ''
    library_grade: str = ''
    library_modified: bool = False
    library_window: Optional[tuple] = None

    @property
    def has_phase_change(self) -> bool:
        return (self.Tsolidus is not None and self.Tliquidus is not None
                and self.latentHeatFusion is not None)

    @property
    def missing_phase_change(self) -> list:
        out = []
        if self.Tsolidus is None:
            out.append('Tsolidus')
        if self.Tliquidus is None:
            out.append('Tliquidus')
        if self.latentHeatFusion is None:
            out.append('latentHeatFusion')
        return out

    @property
    def density_is_T_dependent(self) -> bool:
        return self.density_spec != 'constant'

    @property
    def isothermal(self) -> bool:
        return (self.Tsolidus is not None and self.Tliquidus is not None
                and abs(self.Tliquidus - self.Tsolidus) < 1e-12)


@dataclass
class Resolved:
    """Entry values after the material defaults are applied; ``source`` says where each came from."""
    Tsol: Optional[float] = None
    Tliq: Optional[float] = None
    L: Optional[float] = None
    CpRef: Optional[float] = None
    rhoRef: Optional[float] = None
    beta: Optional[float] = None
    Tref: Optional[float] = None
    source: dict = field(default_factory=dict)
    material_value: dict = field(default_factory=dict)

    def differs_from_material(self, key: str) -> bool:
        if self.source.get(key) != 'override':
            return False
        default = self.material_value.get(key)
        return default is None or float(getattr(self, key)) != float(default)


def reference_temperature(entry: SolidificationEntry, mat: MaterialFacts) -> Optional[float]:
    """Tref of plan s5.4: T0 of a Boussinesq model, else Tliquidus."""
    if mat.boussinesq is not None:
        return float(mat.boussinesq[1])
    tliq = entry.Tliq if entry.Tliq is not None else mat.Tliquidus
    return tliq


def resolve(entry: SolidificationEntry, mat: Optional[MaterialFacts]) -> Resolved:
    """Apply plan s4/s5.4 defaults: the entry stores only what the user overrode."""
    mat = mat or MaterialFacts()
    out = Resolved()

    def pick(key, override, default):
        out.material_value[key] = default
        if override is not None:
            out.source[key] = 'override'
            return float(override)
        if default is not None:
            out.source[key] = 'material'
            return float(default)
        out.source[key] = 'missing'
        return None

    out.Tsol = pick('Tsol', entry.Tsol, mat.Tsolidus)
    out.Tliq = pick('Tliq', entry.Tliq, mat.Tliquidus)
    out.L = pick('L', entry.L, mat.latentHeatFusion)
    out.Tref = reference_temperature(entry, mat)

    # rhoRef: Boussinesq rho0; else the density at Tref
    rho_default = None
    if mat.boussinesq is not None:
        rho_default = mat.boussinesq[0]
    elif mat.density_spec == 'constant':
        rho_default = mat.rho_const
    elif mat.rho_of_T is not None and out.Tref is not None:
        try:
            rho_default = float(mat.rho_of_T(out.Tref))
        except (ValueError, TypeError, ArithmeticError):
            rho_default = None
    out.rhoRef = pick('rhoRef', entry.rhoRef, rho_default)

    beta_default = mat.boussinesq[2] if mat.boussinesq is not None else mat.beta_material
    out.beta = pick('beta', entry.beta, beta_default)

    cp_default = None
    if mat.cp_const is not None and mat.specific_heat_spec == 'constant':
        cp_default = mat.cp_const
    elif mat.cp_of_T is not None and out.Tliq is not None:
        try:
            cp_default = float(mat.cp_of_T(out.Tliq))
        except (ValueError, TypeError, ArithmeticError):
            cp_default = None
    out.CpRef = pick('CpRef', entry.CpRef, cp_default)
    return out


# --------------------------------------------------------------------------- validation
def validate_entry_values(entry: SolidificationEntry, mat: Optional[MaterialFacts] = None,
                          solver_module: Optional[str] = None) -> list:
    """Field-level problems (bounds and enums of plan s4); ``[]`` when fine. Never raises.

    ``solver_module`` selects the Cu range (kinematic or rho-form); unknown: the union of both."""
    problems = []
    if not NAME_RE.match(entry.name or ''):
        problems.append('Name must be a word: letters, digits and underscore, not starting with a digit.')
    if entry.cellZoneScope not in SCOPES:
        problems.append(f'Cell zone scope must be one of {", ".join(SCOPES)}.')
    if entry.cellZoneScope == 'zones' and not entry.cellZones:
        problems.append('Select at least one cell zone, or use all cells.')
    if entry.initialState not in INITIAL_STATES:
        problems.append(f'Initial state must be one of {", ".join(INITIAL_STATES)}.')
    if entry.thermoMode not in THERMO_MODES:
        problems.append('Thermo coupling must be thermo or lookup.')
    if entry.initialState == 'fraction':
        f = entry.initialFraction
        if f is None or not (0.0 <= f <= 1.0):
            problems.append('Initial fraction must be between 0 and 1.')
    for key, (lo, hi) in BOUNDS.items():
        if key == 'Cu':
            lo, hi = cu_bounds(solver_module)
        v = getattr(entry, key)
        if v is not None and not (lo <= v <= hi):
            unit = f' {cu_units(solver_module)}' if key == 'Cu' and solver_module else ''
            problems.append(f'{key} must be between {lo:g} and {hi:g}{unit}.')
    if entry.alpha1e is not None and not (0.0 <= entry.alpha1e < 1.0):
        problems.append('alpha1e (eutectic melt fraction) must be at least 0 and below 1.')
    if entry.numericalMushyHalfWidth is None or entry.numericalMushyHalfWidth < 0:
        problems.append('Numerical mushy half-width must not be negative.')
    res = resolve(entry, mat)
    if res.Tsol is not None and not res.Tsol > 0:
        problems.append('Solidus temperature must be positive (K).')
    if res.Tsol is not None and res.Tliq is not None and res.Tliq < res.Tsol:
        problems.append('Liquidus temperature must not be below the solidus.')
    if res.L is not None and not res.L > 0:
        problems.append('Latent heat must be positive (J/kg).')
    if entry.CpRef is not None and not entry.CpRef > 0:
        problems.append('CpRef must be positive.')
    if entry.rhoRef is not None and not entry.rhoRef > 0:
        problems.append('rhoRef must be positive.')
    if entry.beta is not None and entry.beta < 0:
        problems.append('beta must not be negative.')
    for key in ('Tsol', 'Tliq', 'L', 'Cu', 'q', 'relax', 'alpha1e', 'CpRef', 'rhoRef', 'beta',
                'initialFraction', 'numericalMushyHalfWidth'):
        v = getattr(entry, key)
        if v is not None and not math.isfinite(v):
            problems.append(f'{key} must be a finite number.')
    return problems


# --------------------------------------------------------------------------- the model's own relation
def equilibrium_fraction(T0: float, Tsol: float, Tliq: float, alpha1e: float = 0.0) -> float:
    """The melt fraction at which ``T0`` is the model's fixed point (01 s8).

    ``Teq(a) = max(Tsol, Tsol + (Tliq - Tsol)(a - alpha1e)/(1 - alpha1e))`` inverted:
    1 at or above the liquidus, 0 at or below the solidus, between them the straight line
    from (Tsol, alpha1e) to (Tliq, 1). ``Tsol == Tliq == T0`` has no unique answer (the
    plateau): a ValueError, the caller must be given an explicit state.
    """
    if not 0.0 <= alpha1e < 1.0:
        raise ValueError('alpha1e must be at least 0 and below 1')
    if Tliq < Tsol:
        raise ValueError('Tliq below Tsol')
    if Tliq == Tsol:
        if T0 > Tsol:
            return 1.0
        if T0 < Tsol:
            return 0.0
        raise ValueError('initial temperature equals the melting temperature of an isothermal '
                         'material: choose Liquid, Solid or an explicit Fraction')
    if T0 >= Tliq:
        return 1.0
    if T0 <= Tsol:
        return 0.0
    return alpha1e + (1.0 - alpha1e) * (T0 - Tsol) / (Tliq - Tsol)


def initial_fraction(entry: SolidificationEntry, res: Resolved, T0: Optional[float]) -> float:
    """The uniform ``<name>:alpha1`` written at t = 0 for the entry's ``initialState``."""
    state = entry.initialState
    if state == 'liquid':
        return 1.0
    if state == 'solid':
        return 0.0
    if state == 'fraction':
        if entry.initialFraction is None or not 0.0 <= entry.initialFraction <= 1.0:
            raise ValueError('initial fraction must be between 0 and 1')
        return float(entry.initialFraction)
    if T0 is None:
        raise ValueError('the initial temperature of the region is not set')
    if res.Tsol is None or res.Tliq is None:
        raise ValueError('Tsol / Tliq are not defined')
    w = entry.numericalMushyHalfWidth or 0.0
    return equilibrium_fraction(T0, res.Tsol - w, res.Tliq + w, entry.alpha1e or 0.0)


def from_temperature_refusal(entry: SolidificationEntry, res: Resolved, T0: Optional[float],
                             tol: float = 1e-9) -> Optional[str]:
    """Why ``fromTemperature`` is not allowed (plan s2), or ``None``."""
    if entry.initialState != 'fromTemperature':
        return None
    if T0 is None:
        return 'The initial temperature of the region is not set.'
    if res.Tsol is None or res.Tliq is None:
        return 'Solidus and liquidus temperatures are not defined.'
    w = entry.numericalMushyHalfWidth or 0.0
    if abs((res.Tliq + w) - (res.Tsol - w)) < tol and abs(T0 - res.Tsol) < tol:
        return ('"From temperature" is ambiguous: the material is isothermal and the initial '
                f'temperature ({T0:g} K) equals its melting temperature. Choose Liquid, Solid or Fraction.')
    return None


# --------------------------------------------------------------------------- Cu
def cu_family(solver_module: str) -> str:
    """'kinematic' (Cu in 1/s, per unit mass) or 'rho' (Cu in kg/(m3 s), per unit volume), 01 s7."""
    return 'kinematic' if solver_module == 'incompressibleFluid' else 'rho'


def cu_units(solver_module: str) -> str:
    return '1/s' if cu_family(solver_module) == 'kinematic' else 'kg/(m3 s)'


def cu_from_damping_time(tau: float, rho: float, solver_module: str) -> float:
    """Cu that damps a frozen cell's velocity with time constant ``tau`` [s] (01 s7)."""
    if not tau > 0 or not rho > 0:
        raise ValueError('tau and rho must be positive')
    return 1.0 / tau if cu_family(solver_module) == 'kinematic' else rho / tau


def cu_from_fluent_amush(amush: float, rho: float, solver_module: str) -> float:
    """01 s7: Amush = rho * Cu (kinematic) or Amush = Cu (rho-form)."""
    if not amush > 0 or not rho > 0:
        raise ValueError('Amush and rho must be positive')
    return amush / rho if cu_family(solver_module) == 'kinematic' else amush


# Cu range per solver family (01 s7): rho-form Cu is per unit volume (kg/(m3 s)); kinematic Cu is
# that divided by rho (1/s), so the same physical stiffness is ~1e3 times smaller.
CU_BOUNDS = {'rho': (1.0e3, 1.0e8), 'kinematic': (1.0, 1.0e5)}
# Suggested start values (equal freezing strength for a ~1000 kg/m3 liquid). v13's own default when
# Cu is omitted is OF_DEFAULTS['Cu'] = 1e5 in BOTH families, i.e. 1000x stiffer in incompressibleFluid.
CU_SUGGESTED = {'rho': 1.0e5, 'kinematic': 1.0e2}


def cu_bounds(solver_module: Optional[str] = None) -> tuple:
    """Allowed Cu range for the solver module; ``None`` (unknown) gives the union of both families."""
    if not solver_module:
        return (CU_BOUNDS['kinematic'][0], CU_BOUNDS['rho'][1])
    return CU_BOUNDS[cu_family(solver_module)]


def cu_suggested(solver_module: str) -> float:
    return CU_SUGGESTED[cu_family(solver_module)]


def cu_tooltip(solver_module: str) -> str:
    lo, hi = cu_bounds(solver_module)
    if cu_family(solver_module) == 'kinematic':
        what = ('Kinematic damping rate in 1/s (momentum is per unit mass in incompressibleFluid); '
                'Amush = rho * Cu.')
    else:
        what = ('Damping coefficient in kg/(m3 s) (momentum is per unit volume); the mushy-zone constant Amush; '
                'effective rate is Cu/rho.')
    return (f'{what} Allowed {lo:g} to {hi:g} {cu_units(solver_module)}. Suggested {cu_suggested(solver_module):g}; '
            f'when left empty OpenFOAM uses {OF_DEFAULTS["Cu"]:g} {cu_units(solver_module)}.')

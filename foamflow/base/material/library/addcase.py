# -*- coding: utf-8 -*-
"""Add a library entry to a case: the pure part (06_INTEGRATION_PLAN.md section 3).

No Qt and no CoreDB. ``build_spec(entry, window, ...)`` returns a ``CaseMaterialSpec``: the
library data over the operating window is fitted into the forms the case writer can write, and
``foamflow.coredb.material_library_add.addLibraryMaterial`` stores it.

Decisions implemented here:
- D3: per property the library models of an allowed form that cover the window are ranked as
  ``entry.best_model`` does (meets tolerance, precompiled, lowest error); the fit of the best
  form that meets the tolerance over the window is used, ``const`` and ``polynomial`` are the
  fallbacks. A model that needs a compiler produces a warning.
- D5: humid air has no models. One material is built at a chosen relative humidity (constant
  humidity ratio over the window) and fitted at add time.
- Solutions need a concentration; refrigerant blends (fluid/mixture, fluid/pseudo-pure) are
  one pseudo-pure nonmixture; NASA gas species keep their janaf coefficients (a ``specie``).
- Combinations are checked with ``materialsBase.validateThermos`` (thermos.csv is the authority).

Forms the case dialog cannot write yet (not offered here): PengRobinsonGas, Boussinesq and
perfectFluid densities for library fluids, tabulated sets, Andrade/logPolynomial/WLF variants,
adiabaticPerfectFluid, saturation and surface-tension models.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import numpy as np

from foamflow.base.material import fitting
from foamflow.base.material.library import phase_change as PC

log = logging.getLogger(__name__)

DEFAULT_TOL = 0.005
R_UNIVERSAL = 8314.462618          # J/(kmol K)
M_DRY, M_WATER = 28.9647, 18.01528

#: library eos / thermo / transport form -> fit form (what the case writer can write)
EOS_FORMS = {'rhoConst': 'const', 'icoPolynomial': 'polynomial', 'perfectGas': 'perfectGas'}
THERMO_FORMS = {'hConst': 'const', 'eConst': 'const', 'hPolynomial': 'polynomial',
                'ePolynomial': 'polynomial'}
TRANSPORT_FORMS = {'const': 'const', 'polynomial': 'polynomial', 'sutherland': 'sutherland',
                   'constIsoSolid': 'const', 'polynomialSolid': 'polynomial'}
NOT_OFFERED = ('PengRobinsonGas', 'Boussinesq', 'perfectFluid', 'rhoTabulated/hTabulated/tabulated sets',
               'icoTabulated sets', 'Andrade/logPolynomial/WLF', 'adiabaticPerfectFluid',
               'saturation models', 'surface tension models')


class LibraryAddError(ValueError):
    """A user-facing refusal (window outside the data, missing density, ...)."""


@dataclass
class OperatingWindow:
    Tmin: float
    Tmax: float
    p: float = 101325.0

    def __post_init__(self):
        self.Tmin, self.Tmax, self.p = float(self.Tmin), float(self.Tmax), float(self.p)
        if not (np.isfinite(self.Tmin) and np.isfinite(self.Tmax) and self.Tmin > 0 and self.Tmax >= self.Tmin):
            raise LibraryAddError('The temperature window must satisfy 0 < Tmin <= Tmax.')
        if not (np.isfinite(self.p) and self.p > 0):
            raise LibraryAddError('The reference pressure must be positive.')
        if self.Tmax - self.Tmin < 1.0:
            mid = 0.5 * (self.Tmin + self.Tmax)
            self.Tmin, self.Tmax = max(mid - 0.5, 1e-3), mid + 0.5

    @property
    def text(self):
        return f'{self.Tmin:g}..{self.Tmax:g} K, p {self.p:g} Pa'


@dataclass
class CaseContext:
    """What the case needs of the material: ``constantOnly`` when the energy equation is off or the
    flow is incompressible (rhoConst / const / constant specific heat only)."""
    constantOnly: bool = False


@dataclass
class PropertyChoice:
    form: str                       # 'const' | 'polynomial' | 'perfectGas' | 'sutherland' | 'janaf'
    result: object = None           # fitting.FitResult (None for perfectGas)
    max_rel_err: float = 0.0
    meets: bool = True
    model: str | None = None        # library model key it follows, or None (fitted from data)


@dataclass
class CaseMaterialSpec:
    name: str
    phase: str
    mtype: str = 'nonmixture'                       # or 'specie'
    W: float | None = None                          # kg/kmol
    density: PropertyChoice | None = None
    Cp: PropertyChoice | None = None
    mu: PropertyChoice | None = None
    kappa: PropertyChoice | None = None
    Pr: float | None = None
    base: dict = field(default_factory=dict)        # scalar fields of the CoreDB material
    origin: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    elements: str = ''                              # species: 'C 1 H 4'
    liquid: object = None                           # (raw liquidProperties model, table loader) or None
    tables: object = None                           # base.material.tabulated.TabulatedThermo (Table set) or None
    phase_change: object = None                     # phase_change.SolidLiquid copied from the entry (PCM plan 5.3) or None

    @property
    def models(self):
        return [c.model for c in (self.density, self.Cp, self.mu, self.kappa) if c and c.model]


# ------------------------------------------------------------------------------------ helpers

def safe_name(text: str) -> str:
    out = re.sub(r'[^A-Za-z0-9_]', '_', str(text)).strip('_') or 'material'
    return ('m_' + out) if out[0].isdigit() else out


def _const(entry, key):
    try:
        v = entry.constants.get(key)
        v = float(v)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def default_window(entry) -> OperatingWindow:
    lo, hi = _const(entry, 'Tmin'), _const(entry, 'Tmax')
    mdl = [m.T_range for m in entry.models() if m.T_range]
    if lo is None and mdl:
        lo = min(a for a, _ in mdl)
    if hi is None and mdl:
        hi = max(b for _, b in mdl)
    if lo is None or hi is None:
        return OperatingWindow(280.0, 350.0)
    lo, hi = max(lo, 1.0), max(hi, lo + 1.0)
    if lo <= 293.15 <= hi:
        a, b = max(lo, 280.0), min(hi, 350.0)
        return OperatingWindow(a, max(b, a + 1.0))
    span = min(hi - lo, 100.0)
    return OperatingWindow(lo + 0.02 * (hi - lo), lo + 0.02 * (hi - lo) + span * 0.9)


def phases_for_window(entry, window: OperatingWindow) -> list[str]:
    """Phases whose isobar at the window pressure covers the whole window (fluids with isobars)."""
    out = []
    for ph in entry.phases:
        try:
            if ph == 'supercritical':
                continue
            if ph == 'solid' or not entry.isobars:
                out.append(ph)
                continue
            if _isobar_for(entry, ph, window, strict=False) is not None:
                out.append(ph)
        except Exception:                                  # noqa: BLE001
            # The phase is left out of the offer; say why instead of dropping it silently.
            log.warning('Could not check phase %r of %s against the operating window',
                        ph, getattr(entry, 'id', entry), exc_info=True)
    return out


def _isobar_for(entry, phase, window, strict=True):
    best = None
    for info in entry.isobars:
        if info.phase != phase:
            continue
        lo, hi = info.T_range
        if lo > window.Tmin + 1e-9 or hi < window.Tmax - 1e-9:
            continue
        d = abs(np.log(info.p / window.p))
        if best is None or d < best[0]:
            best = (d, info)
    if best is None:
        return None
    return entry.isobar(best[1].p, phase), best[1].p


def _resample(T, arrays, window, n=25):
    """Interpolate every array onto n points of the window; NaN points of an array are dropped."""
    Tn = np.linspace(window.Tmin, window.Tmax, n)
    out = {}
    for k, y in arrays.items():
        if y is None:
            out[k] = None
            continue
        y = np.asarray(y, float)
        ok = np.isfinite(y) & np.isfinite(T)
        if ok.sum() < 2:
            out[k] = None
            continue
        order = np.argsort(T[ok])
        out[k] = np.interp(Tn, T[ok][order], y[ok][order])
    return Tn, out


@dataclass
class Series:
    T: np.ndarray
    rho: object = None
    cp: object = None
    mu: object = None
    kappa: object = None
    W: float | None = None
    phase: str = 'gas'
    p_used: float | None = None
    notes: list = field(default_factory=list)
    clamp: tuple | None = None                      # PCM: (data low, data high) where the window ran past the data


def _fluid_series(entry, phase, window, fraction, clamp=False):
    cat = entry.category
    if cat in ('fluid/pure', 'fluid/pseudo-pure', 'fluid/mixture'):
        if not entry.isobars and getattr(entry, 'source', None) == 'user':
            return _user_model_series(entry, phase, window)  # FA-A30-2
        got = _isobar_for(entry, phase, window) or (_isobar_clamped(entry, phase, window) if clamp else None)
        if got is None:
            raise LibraryAddError(
                f'{entry.name} is not {phase} over {window.text} (no {phase} isobar covers the window). '
                f'Choose another phase, pressure or temperature range.')
        iso, p_used = got
        T, arr = _resample(np.asarray(iso['T'], float),
                           {k: iso.get(k) for k in ('rho', 'cp', 'mu', 'kappa')}, window)
        s = Series(T, arr['rho'], arr['cp'], arr['mu'], arr['kappa'], _const(entry, 'molWeight'), phase, p_used)
        if clamp:
            _note_clamp(s, np.asarray(iso['T'], float), {k: iso.get(k) for k in ('rho', 'cp', 'mu', 'kappa')}, window)
        if abs(np.log(p_used / window.p)) > 0.1:
            s.notes.append(f'Property data are taken at the library pressure {p_used:g} Pa (window p {window.p:g} Pa).')
        return s
    grid = entry.grid()
    Tg = np.asarray(grid['T'], float)
    if cat == 'fluid/incompressible':
        sl = None
    elif cat == 'fluid/solution':
        xs = np.asarray(grid['x'], float)
        if fraction is None:
            raise LibraryAddError(f'{entry.name} is a solution: choose the concentration first.')
        sl = int(np.argmin(abs(xs - float(fraction))))
        if abs(xs[sl] - float(fraction)) > 1e-6:
            raise LibraryAddError(f'Concentration {fraction:g} is not tabulated; nearest is {xs[sl]:g}.')
    else:
        raise LibraryAddError(f'Unsupported category {cat}.')
    if (Tg.min() > window.Tmin + 1e-9 or Tg.max() < window.Tmax - 1e-9) and not clamp:
        raise LibraryAddError(f'The window {window.text} is outside the data range '
                              f'{Tg.min():g}..{Tg.max():g} K of {entry.name}.')
    def pick(k):
        a = grid.get(k)
        return None if a is None else (np.asarray(a, float) if sl is None else np.asarray(a, float)[sl])
    T, arr = _resample(Tg, {k: pick(k) for k in ('rho', 'cp', 'mu', 'kappa')}, window)
    s = Series(T, arr['rho'], arr['cp'], arr['mu'], arr['kappa'], _const(entry, 'molWeight'), 'liquid')
    if clamp:
        _note_clamp(s, Tg, {k: pick(k) for k in ('rho', 'cp', 'mu', 'kappa')}, window)
    return s


def _user_model_series(entry, phase, window):
    """FA-A30-2: a Save to My Library entry holds the case material's models and
    constants but no isobars; its properties over the window come from those."""
    from foamflow.base.material.library.evaluate import model_curves
    T = np.linspace(window.Tmin, window.Tmax, 25)
    c = entry.constants
    got = {}
    for m in entry.models():
        if m.phase not in (None, phase):
            continue
        for key, cur in model_curves(m, T, window.p, c).items():
            if (key in ('rho', 'cp', 'mu', 'kappa') and key not in got
                    and np.all(np.isfinite(cur)) and np.all(cur > 0)):
                got[key] = cur
    for key in ('rho', 'cp', 'mu', 'kappa'):
        if key not in got and _const(entry, key) is not None:
            got[key] = np.full_like(T, float(_const(entry, key)))
    if 'rho' not in got or 'cp' not in got:
        raise LibraryAddError(f'{entry.name} lacks density or specific heat over {window.text}.')
    return Series(T, got['rho'], got['cp'], got.get('mu'), got.get('kappa'),
                  _const(entry, 'molWeight'), phase, window.p)


def _logPressureBracket(P, p):
    """FA-A40-4: (i0, i1, w) so a value at pressure p is (1-w)*A[i0] + w*A[i1],
    linear in log(p); p outside the grid is held at its nearest end."""
    order = np.argsort(P)
    if len(order) == 1:
        return int(order[0]), int(order[0]), 0.0
    lP = np.log(P[order])
    lp = float(np.clip(np.log(p), lP[0], lP[-1]))
    j = int(min(max(np.searchsorted(lP, lp), 1), len(lP) - 1))
    w = (lp - lP[j - 1]) / (lP[j] - lP[j - 1]) if lP[j] > lP[j - 1] else 0.0
    return int(order[j - 1]), int(order[j]), float(w)


def _atPressure(a, i0, i1, w):
    a = np.asarray(a, float)
    return (1.0 - w) * a[i0] + w * a[i1]


def humid_air_series(entry, window, humidity):
    """D5: one material at constant humidity ratio W, with the relative humidity ``humidity`` (0..1)
    stated at the window's mid temperature. Temperatures below the dew point are dropped."""
    g = entry.grid()
    P, Tg, R = (np.asarray(g[k], float) for k in ('p', 'T', 'R'))
    # FA-A40-4: interpolate in log(p) between the bracketing grid points; the
    # nearest point gave a 2 bar case the 1 bar density, and the density is
    # the constant the case keeps (rhoConst.C:35).
    i0, i1, wp = _logPressureBracket(P, window.p)
    p_used = float(np.clip(window.p, P.min(), P.max()))
    notes = []
    if abs(np.log(p_used / window.p)) > 1e-9:
        notes.append(f'Humid-air data are taken at {p_used:g} Pa (window p {window.p:g} Pa).')
    if Tg.min() > window.Tmin + 1e-9 or Tg.max() < window.Tmax - 1e-9:
        raise LibraryAddError(f'The window {window.text} is outside the humid-air range {Tg.min():g}..{Tg.max():g} K.')
    phi = float(np.clip(humidity, 0.0, 1.0))
    Wf = _atPressure(g['W'], i0, i1, wp)               # (T, R)
    Tref = 0.5 * (window.Tmin + window.Tmax)
    Wref = float(np.interp(phi, R, [np.interp(Tref, Tg, Wf[:, j]) for j in range(len(R))]))
    Tn = np.linspace(window.Tmin, window.Tmax, 25)
    fields = {k: _atPressure(g[k], i0, i1, wp) for k in ('rho', 'cp_ha', 'mu', 'kappa')}
    out = {k: [] for k in fields}
    keep = []
    for T in Tn:
        Wt = np.array([np.interp(T, Tg, Wf[:, j]) for j in range(len(R))])
        if Wref > Wt[-1] * (1 + 1e-9):
            continue                                   # below the dew point: air is saturated
        r = float(np.interp(Wref, Wt, R)) if Wt[-1] > Wt[0] else float(R[0])
        keep.append(T)
        for k, f in fields.items():
            out[k].append(float(np.interp(r, R, [np.interp(T, Tg, f[:, j]) for j in range(len(R))])))
    if len(keep) < 3:
        raise LibraryAddError('At this humidity the air is below its dew point over nearly the whole window; '
                              'lower the humidity or raise the temperatures.')
    if len(keep) < len(Tn):
        notes.append(f'Temperatures below {keep[0]:.1f} K are below the dew point at this humidity and are not covered.')
    wm = Wref / (1.0 + Wref)
    Wmol = 1.0 / ((1 - wm) / M_DRY + wm / M_WATER)
    s = Series(np.array(keep), np.array(out['rho']), np.array(out['cp_ha']), np.array(out['mu']),
               np.array(out['kappa']), Wmol, 'gas', p_used, notes)
    s.humidity_ratio = Wref
    return s


def _solid_series(entry, window, density):
    T = np.linspace(window.Tmin, window.Tmax, 25)
    c = entry.constants
    rho = density if density else _const(entry, 'rho')
    if rho is None:
        raise LibraryAddError(f'{entry.name} has no density in the library: enter one '
                              f'(the "Density" field) to add it as a solid.')
    cp = kap = None
    notes = []
    from foamflow.base.material.library.evaluate import model_curves
    for cat, key, store in (('thermo', 'cv', 'cp'), ('transport', 'kappa', 'kappa')):
        ranked = _rank(entry, cat, 'solid', None, window, THERMO_FORMS if cat == 'thermo' else TRANSPORT_FORMS)
        for m in ranked:
            cur = model_curves(m, T, window.p, c).get(key)
            if cur is not None and np.all(np.isfinite(cur)) and np.all(cur > 0):
                if cat == 'thermo':
                    cp = cur
                else:
                    kap = cur
                break
    if cp is None and _const(entry, 'cp') is not None:
        cp = np.full_like(T, _const(entry, 'cp'))
    if kap is None and _const(entry, 'kappa') is not None:
        kap = np.full_like(T, _const(entry, 'kappa'))
    if cp is None or kap is None:
        raise LibraryAddError(f'{entry.name} lacks specific heat or thermal conductivity data for a solid.')
    return Series(T, np.full_like(T, float(rho)), cp, None, kap, None, 'solid', None, notes)


def _generic_series(entry, window, phase):
    T = np.linspace(window.Tmin, window.Tmax, 25)
    rho, cp, kap = _const(entry, 'rho'), _const(entry, 'cp'), _const(entry, 'kappa')
    if rho is None or cp is None or kap is None:
        raise LibraryAddError(f'{entry.name} lacks rho, cp or kappa.')
    return Series(T, np.full_like(T, rho), np.full_like(T, cp), None, np.full_like(T, kap), None, phase)


# ----------------------------------------------------------------------------------- choosing

def _rank(entry, category, phase, fraction, window, forms):
    """Usable models of the allowed forms that cover the window, best first (D3 ordering)."""
    try:
        cands = entry.models(phase=phase, category=category, fraction=fraction)
    except TypeError:
        cands = entry.models(phase=phase, category=category)
    out = []
    for m in cands:
        if m.form not in forms or not m.usable:
            continue
        if m.T_range is not None and not m.covers(window.Tmin, window.Tmax):
            continue
        err = m.max_rel_err if m.max_rel_err is not None else 1.0
        out.append(((m.meets_tolerance is not True), bool(getattr(m, 'needs_compiler', False)), err, m))
    out.sort(key=lambda t: t[:3])
    return [t[3] for t in out]


def _fit(form, T, y, tol, **kw):
    try:
        r = fitting.fit(form, T, y, tol, **kw)
    except fitting.FitError:
        return None
    return r


def _candidates(prop, series, forms_ranked, tol, constant_only, allow_perfect=False, p=None, W=None):
    """[(PropertyChoice)] ordered by preference, meeting-tolerance ones first (stable)."""
    T, y = series.T, getattr(series, prop)
    order, seen = [], set()
    for m in forms_ranked:
        ff = {**EOS_FORMS, **THERMO_FORMS, **TRANSPORT_FORMS}[m.form]
        if ff not in seen:
            seen.add(ff)
            order.append((ff, m))
    for ff in ('const', 'polynomial'):
        if ff not in seen:
            seen.add(ff)
            order.append((ff, None))
    out = []
    for ff, m in order:
        if constant_only and ff != 'const':
            continue
        if ff == 'perfectGas':
            if not allow_perfect or p is None or W is None:
                continue
            ideal = p * W / (R_UNIVERSAL * T)
            err = float(np.max(np.abs(ideal - y) / np.abs(y)))
            out.append(PropertyChoice('perfectGas', None, err, err <= tol, m.key if m else None))
            continue
        if ff == 'sutherland':
            continue                          # handled in the transport unit
        r = _fit(ff, T, y, tol)
        if r is None:
            continue
        out.append(PropertyChoice(ff, r, float(r.max_rel_err), bool(r.meets_tolerance), m.key if m else None))
    out.sort(key=lambda c: (not c.meets,))     # stable: keeps D3 order among equals
    return out


def _transport_units(series, ranked_t, tol, constant_only, cp_for_pr):
    """Transport is one specification for mu and kappa: ('const'|'polynomial'|'sutherland', mu, kappa, Pr)."""
    T = series.T
    units = []
    forms = []
    for m in ranked_t:
        f = TRANSPORT_FORMS[m.form]
        if f not in [x[0] for x in forms]:
            forms.append((f, m))
    for f in ('const', 'polynomial'):
        if f not in [x[0] for x in forms]:
            forms.append((f, None))
    for f, m in forms:
        key = m.key if m else None
        if constant_only and f != 'const':
            continue
        if f in ('const', 'polynomial'):
            rm, rk = _fit(f, T, series.mu, tol), _fit(f, T, series.kappa, tol)
            if rm is None or rk is None:
                continue
            units.append((f, PropertyChoice(f, rm, float(rm.max_rel_err), bool(rm.meets_tolerance), key),
                          PropertyChoice(f, rk, float(rk.max_rel_err), bool(rk.meets_tolerance), key), None))
        elif f == 'sutherland' and series.phase == 'gas':
            rm = _fit('sutherland', T, series.mu, tol)
            if rm is None:
                continue
            Pr = series.cp * series.mu / series.kappa
            Prm = float(np.mean(Pr))
            As, Ts = float(rm.coeffs['As']), float(rm.coeffs['Ts'])
            mufit = As * np.sqrt(T) / (1.0 + Ts / T)
            kerr = float(np.max(np.abs(series.cp * mufit / Prm - series.kappa) / series.kappa))
            units.append((f, PropertyChoice(f, rm, float(rm.max_rel_err), bool(rm.meets_tolerance), key),
                          PropertyChoice('derived', None, kerr, kerr <= tol, key), Prm))
    units.sort(key=lambda u: (not (u[1].meets and u[2].meets),))
    return units


def _valid(phase, density, cp, transport):
    from foamflow.base.material.database import materialsBase
    from foamflow.base.material.material import (
        DensitySpecification as D, MaterialType, Phase, SpecificHeatSpecification as C,
        TransportSpecification as T)
    dmap = {'const': D.CONSTANT, 'polynomial': D.POLYNOMIAL, 'perfectGas': D.PERFECT_GAS}
    cmap = {'const': C.CONSTANT, 'polynomial': C.POLYNOMIAL, 'janaf': C.JANAF}
    tmap = {'const': T.CONSTANT, 'polynomial': T.POLYNOMIAL, 'sutherland': T.SUTHERLAND}
    try:
        return bool(materialsBase.validateThermos(MaterialType.NONMIXTURE, Phase(phase),
                                                  dmap[density], cmap[cp], tmap[transport]))
    except Exception:                                      # noqa: BLE001 - table not loaded: do not block
        return True


def _origin(entry, catalog_version, window, fraction, extra=None):
    return {'id': entry.id, 'source': entry.source, 'version': catalog_version or '',
            'sha256': entry.sha256 or '', 'grade': entry.grade or '', 'window': window.text,
            'fraction': '' if fraction is None else f'{fraction:g}',
            'references': ', '.join(r.key for r in entry.references if r.key)[:600], **(extra or {})}


def build_spec(entry, window: OperatingWindow, *, phase: str | None = None, fraction: float | None = None,
               humidity: float | None = None, density: float | None = None, context: CaseContext | None = None,
               catalog_version: str | None = None, tolerance: float = DEFAULT_TOL, name: str | None = None,
               prefer: dict | None = None, for_pcm: bool = False) -> CaseMaterialSpec:
    """The material ``entry`` becomes in a case over ``window``. Raises LibraryAddError.

    ``for_pcm`` (PCM plan 5.4): the material goes into a solidification / melting fluid region. It must hold a
    melting temperature and a heat of fusion, it is used in its liquid phase, and the window is the case's lowest
    to highest temperature: where it runs past the liquid data the properties are clamped and the clamp is
    reported in the warnings and in ``origin['window']``, never extrapolated."""
    ctx = context or CaseContext()
    cat = entry.category
    if for_pcm:
        pcm_phase = _pcm_requirements(entry, phase)
        phase = pcm_phase
    if cat == 'classic':
        raise LibraryAddError('FoamFlow classic materials are added through the classic list.')
    if cat == 'species/gas':
        return species_spec(entry, catalog_version, window, name)
    warnings = []
    chosen = _table_choice(entry, prefer, phase)
    if chosen is not None:
        return _table_spec(entry, window, chosen, ctx, catalog_version, name)
    for m in (prefer or {}).values():
        if m is not None and form_use(m.form) == NOT_OFFERED_USE:
            warnings.append(f'{m.form} is not offered for a case; the library data over the window are '
                            f'fitted into the forms the case writer writes.')
    if cat == 'fluid/humid-air':
        phase = 'gas'
        series = humid_air_series(entry, window, 0.5 if humidity is None else humidity)
    elif cat in ('solid', 'solid/layer'):
        phase = 'solid'
        series = _solid_series(entry, window, density)
        if cat == 'solid/layer':
            warnings.append('Layer: the conductivity is layer-effective (thickness / R-value); use it for the '
                            'stated layer thickness only.')
    elif cat == 'fluid/generic':
        phase = phase or entry.phases[0]
        series = _generic_series(entry, window, phase)
        warnings.append('Generic handbook values: constant properties.')
    else:
        if phase is None:
            ok = phases_for_window(entry, window) if entry.isobars else list(entry.phases)
            ok = [p for p in ok if p in ('gas', 'liquid')]
            if not ok:
                raise LibraryAddError(f'{entry.name} has no phase covering {window.text}.')
            phase = ok[0]
        series = _fluid_series(entry, phase, window, fraction, clamp=for_pcm)
        if series.rho is None or series.cp is None:
            raise LibraryAddError(f'{entry.name} lacks density or specific heat over {window.text}.')
    warnings.extend(series.notes)
    if phase != 'solid':
        for prop, label, default in (('mu', 'viscosity', 1.8e-5 if phase == 'gas' else 1.0e-3),
                                     ('kappa', 'thermal conductivity', 0.026 if phase == 'gas' else 0.15)):
            if getattr(series, prop) is None:
                setattr(series, prop, np.full_like(series.T, default))
                warnings.append(f'The library has no {label} for {entry.name}: a placeholder of {default:g} '
                                f'is stored. Edit it in the Materials dialog before running.')
    tol = tolerance
    co = ctx.constantOnly
    fr = fraction if cat == 'fluid/solution' else None
    modelphase = phase
    comp = cat not in ('fluid/generic', 'solid/layer', 'fluid/humid-air')

    # candidate lists (library models ranked as D3)
    if comp:
        eos_r = _rank(entry, 'eos', modelphase, fr, window, EOS_FORMS) if phase != 'solid' else []
        th_r = _rank(entry, 'thermo', modelphase, fr, window, THERMO_FORMS)
        tr_r = _rank(entry, 'transport', modelphase, fr, window, TRANSPORT_FORMS)
    else:
        eos_r = th_r = tr_r = []
    for lst, key in ((eos_r, 'eos'), (th_r, 'thermo'), (tr_r, 'transport')):
        m = (prefer or {}).get(key)             # the model the user picked in the browser goes first
        if m is not None and m.usable and m.form in {**EOS_FORMS, **THERMO_FORMS, **TRANSPORT_FORMS}:
            if m in lst:
                lst.remove(m)
            lst.insert(0, m)
    dens_c = _candidates('rho', series, eos_r, tol, co, allow_perfect=(phase == 'gas' and not co),
                         p=window.p, W=series.W)
    if cat in ('fluid/incompressible',):
        dens_c = [c for c in dens_c if c.form in ('const', 'polynomial')]
    cp_c = _candidates('cp', series, th_r, tol, co)
    if phase == 'solid':
        units = [(f, c, None, None) for f, c in
                 ((c.form, c) for c in _candidates('kappa', series, tr_r, tol, co))]
    else:
        units = _transport_units(series, tr_r, tol, co, series.cp)
    if not (dens_c and cp_c and units):
        raise LibraryAddError(f'{entry.name}: the data over {window.text} could not be fitted.')

    pick = None
    for d in dens_c[:4]:
        for c in cp_c[:3]:
            for u in units[:4]:
                if _valid(phase, d.form, c.form, u[0]):
                    pick = (d, c, u)
                    break
            if pick:
                break
        if pick:
            break
    if pick is None:
        d, c, u = dens_c[0], cp_c[0], units[0]
        warnings.append('This combination of density, specific-heat and transport specifications is not in '
                        'thermos.csv; check the Materials dialog before running.')
    else:
        d, c, u = pick
    spec = CaseMaterialSpec(name or safe_name(entry.name + (f'_x{fraction:g}'.replace('.', 'p')
                                                           if cat == 'fluid/solution' else '')),
                            phase, 'nonmixture', series.W, d, c, u[1], u[2], u[3])
    if phase == 'solid':
        spec.mu, spec.kappa = None, u[1]
    for label, ch in (('density', d), ('specific heat', c), ('viscosity', spec.mu), ('conductivity', spec.kappa)):
        if ch is not None and not ch.meets:
            warnings.append(f'{label.capitalize()} fit error over the window is {ch.max_rel_err * 100:.2f} % '
                            f'(target {tol * 100:.1f} %).')
    if d.form == 'perfectGas' and phase == 'gas':
        warnings.append(f'Ideal-gas density deviates up to {d.max_rel_err * 100:.2f} % from the library over the window.')
    warnings.extend(compiler_warnings(spec))
    spec.warnings = warnings
    spec.liquid = _liquid_properties(entry, phase, fr)
    spec.origin = _origin(entry, catalog_version, window, fr,
                          {'models': '; '.join(f'{k}' for k in spec.models) or 'fitted'})
    if for_pcm or phase == 'liquid':
        spec.phase_change = PC.solid_liquid(entry)
    if getattr(series, 'clamp', None):
        lo, hi = series.clamp
        spec.origin['window'] += ' (clamped' + (f' below {lo:g} K' if lo else '') + (f' above {hi:g} K' if hi else '') + ')'
    spec.base = _scalar_base(entry, series, phase, window)
    return spec


def _scalar_base(entry, series, phase, window):
    b = {'phase': phase, 'referenceTemperature': 298.15, 'standardStateEnthalpy': 0}
    _w = series.W or (_const(entry, 'molWeight') if phase == 'solid' else None)   # FA-A30-3
    if _w:
        b['molecularWeight'] = round(float(_w), 6)
    for src, dst in (('Tc', 'criticalTemperature'), ('pc', 'criticalPressure'), ('Tb', 'normalBoilingTemperature'),
                     ('Ttriple', 'tripleTemperature'), ('ptriple', 'triplePressure'),  # FA-A45-1: liquidProperties.C:79 Pt
                     ('omega', 'acentricFactor')):
        v = _const(entry, src)
        if v is not None and v > 0:
            b[dst] = v
    Vc, W = _const(entry, 'Vc'), series.W
    if Vc and W and phase == 'liquid':
        b['criticalSpecificVolume'] = Vc / W          # m3/kg for liquids (ml-wliq)
    elif Vc:
        b['criticalSpecificVolume'] = Vc
    if phase == 'solid':
        for src, dst in (('E', 'youngsModulus'), ('nu', 'poissonsRatio'), ('alphav', 'thermalExpansionCoeff'),
                         ('emissivity', 'emissivity')):
            v = _const(entry, src)
            if v is not None:
                b[dst] = v
    return b


def species_spec(entry, catalog_version, window, name=None) -> CaseMaterialSpec:
    """A NASA gas species: janaf coefficients, molWeight, elements and hf298."""
    ms = entry.models(phase='gas', category='thermo', form='janaf')
    if not ms:
        raise LibraryAddError(f'{entry.name} has no usable janaf model.')
    m = ms[0]
    par = m.parameters()
    W = _const(entry, 'molWeight')
    if not W:
        raise LibraryAddError(f'{entry.name} has no molecular weight.')
    coeffs = {'Tlow': float(par['Tlow']), 'Tcommon': float(par['Tcommon']), 'Thigh': float(par['Thigh']),
              'lowCpCoeffs': [float(x) for x in par['lowCpCoeffs']],
              'highCpCoeffs': [float(x) for x in par['highCpCoeffs']]}
    res = fitting.FitResult(form='janaf', coeffs=coeffs, max_rel_err=float(m.max_rel_err or 0.0),
                            rms_rel_err=0.0, meets_tolerance=bool(m.meets_tolerance))
    hf = _const(entry, 'hf298_J_per_kmol')
    els = entry.constants.get('elements') or {}
    spec = CaseMaterialSpec(name or safe_name(entry.name), 'gas', 'specie', W,
                            density=PropertyChoice('perfectGas'),
                            Cp=PropertyChoice('janaf', res, res.max_rel_err, res.meets_tolerance, m.key))
    spec.base = {'phase': 'gas', 'molecularWeight': W, 'standardStateEnthalpy': (hf / W) if hf else 0,
                 'referenceTemperature': 298.15}
    spec.elements = ' '.join(f'{k} {int(v)}' for k, v in els.items())
    spec.origin = _origin(entry, catalog_version, window, None, {'models': m.key})
    spec.warnings = ['Species transport (mu, kappa) is inherited from the mixture; set it there.']
    return spec


def _liquid_properties(entry, phase, fraction):
    """The library's generic v13 ``type liquid`` model (NSRDS Function1s), stored as an optional
    <liquidProperties> element for the primary/film liquidThermo opt-in. None when absent."""
    if phase != 'liquid':
        return None
    try:
        models = entry.models(phase='liquid', category='liquid', fraction=fraction)
    except TypeError:
        models = []
    for m in models:
        if not m.usable:
            continue
        raw = m.raw
        npz = next((v.get('npz') for v in raw.values() if isinstance(v, dict) and v.get('npz')), None)

        def load(key, _npz=npz):
            return entry.array(_npz, key + '.T'), entry.array(_npz, key + '.y')
        return raw, load
    return None


# ------------------------------------------------------------------ ml-forms: what a case may use

#: Library forms Add to case can store as a Table set (rhoTabulated + hTabulated + tabulated transport,
#: one v13 combination, forTabulated.H:47-65): only on the user's explicit choice of one of these models.
TABLE_FORMS = ('rhoTabulated', 'hTabulated', 'tabulated')

FITTED_USE = 'fitted'            # the library data over the window are fitted into a form the writer writes
TABLE_USE = 'table set'          # the library 2-D tables are stored as they are
NOT_OFFERED_USE = 'not offered'  # no route into a case (the library keeps it for reading and plotting)

#: Why each form the library has but Add to case does not use is not offered.
NOT_OFFERED_WHY = {
    'PengRobinsonGas': 'no heRhoThermo row in thermos.csv (XiFluid only)',
    'Boussinesq': 'the case gets the density from the polynomial / perfectGas fit',
    'perfectFluid': 'needs the on-demand compiler and constant thermo only; the polynomial fit is used instead',
    'incompressiblePerfectGas': 'needs the on-demand compiler; the perfectGas / polynomial fit is used',
    'rPolynomial': 'the fitted polynomial is used (rPolynomial is available in the Fit dialog)',
    'adiabaticPerfectFluid': 'variant path with pure const thermo only',
    'icoTabulated': 'variant set (icoTabulated EOS + h/eIcoTabulated + icoTabulated transport), no case route',
    'hIcoTabulated': 'part of the icoTabulated variant set',
    'eIcoTabulated': 'part of the icoTabulated variant set',
    'icoTabulatedTransport': 'part of the icoTabulated variant set',
    'Andrade': 'variant transport compiled on demand, pure fluids only; the polynomial fit is used',
    'logPolynomial': 'variant transport compiled on demand, pure fluids only; the polynomial fit is used',
    'exponentialSolid': 'variant solid transport; the constant/polynomial fit is used',
    'tabulatedSolid': 'solid kappa table with no library cp table',
    'Antoine': 'saturation models are chosen in the phase-change / Euler dialogs, not in the material',
    'AntoineExtended': 'not compiled in v13 (saturationModels/Make/files comments it out)',
    'function1Temperature': 'saturation models are chosen in the phase-change / Euler dialogs',
    'constant': 'surface tension is set in the surface-tension dialog',
    'temperatureDependent': 'surface tension is set in the surface-tension dialog',
    'constAnisoSolid': 'the library has no anisotropic data; kappa is isotropic',
    'WLF': 'the library has no WLF data',
    'ePower': 'the library has no ePower data',
    'solidDisplacement': 'mechanical data are entered in the Materials dialog',
}


def form_use(form: str) -> str:
    """How Add to case treats a library form: FITTED_USE, TABLE_USE or NOT_OFFERED_USE."""
    if form in TABLE_FORMS:
        return TABLE_USE
    if form in EOS_FORMS or form in THERMO_FORMS or form in TRANSPORT_FORMS or form in ('liquidProperties', 'janaf'):
        return FITTED_USE
    return NOT_OFFERED_USE


def compiler_warnings(spec) -> list:
    """Warnings for the choices of ``spec`` that v13 builds with the on-demand compiler (dynamicCode):
    icoPolynomial density, hPolynomial/ePolynomial specific heat and polynomial transport are not in the
    shipped v13 libraries, so the solver compiles the thermophysical combination when it starts."""
    out = []
    if spec.mtype != 'nonmixture' or spec.phase == 'solid' or spec.tables is not None:
        return out
    used = []
    if spec.density is not None and spec.density.form == 'polynomial':
        used.append('icoPolynomial density')
    if spec.Cp is not None and spec.Cp.form == 'polynomial':
        used.append('hPolynomial specific heat')
    if spec.mu is not None and spec.mu.form == 'polynomial':
        used.append('polynomial transport')
    if used:
        out.append('Needs the OpenFOAM run-time compiler: ' + ', '.join(used) + ' is not in the shipped v13 '
                   'libraries, so the solver compiles this thermophysical combination when it starts '
                   '(foamCompile / dynamicCode).')
    return out


def _table_choice(entry, prefer, phase):
    """The Table-set model (rhoTabulated / hTabulated / tabulated) the user chose, or None."""
    for m in (prefer or {}).values():
        if m is not None and m.usable and m.form in TABLE_FORMS and (
                phase is None or m.phase == phase or m.phase == 'supercritical'):
            return m
    return None


def _table2d(t):
    """A library Table2D as a base.material.tabulated.Table2D (value tokens, ten significant digits)."""
    from foamflow.base.material import tabulated
    vals = np.asarray(t.values, float)
    if not np.all(np.isfinite(vals)):
        raise LibraryAddError('The library table holds non-finite values.')
    return tabulated.Table2D(float(t.low[0]), float(t.high[0]), float(t.low[1]), float(t.high[1]),
                             [[format(float(v), '.10g') for v in row] for row in vals])


def _table_value(t, p, T):
    """Bilinear value of a library Table2D at (p, T)."""
    v = np.asarray(t.values, float)
    pa, Ta = np.linspace(t.low[0], t.high[0], v.shape[0]), np.linspace(t.low[1], t.high[1], v.shape[1])
    at_p = np.array([np.interp(T, Ta, row) for row in v])
    return float(np.interp(p, pa, at_p))


def table_set(entry, phase: str, window: OperatingWindow):
    """(TabulatedThermo, [rho, h, transport models], {'rho','Cp','mu','kappa'} at the window) for the
    Table set of ``entry`` in ``phase``. Refuses with a message when the set is incomplete or does not
    contain the window: v13 stops at or over a table's high end (UniformTable2.C checkRange)."""
    from foamflow.base.material import tabulated
    got = {}
    for form in TABLE_FORMS:
        ms = [m for m in entry.models(phase=phase, form=form) if m.usable]
        if not ms:
            raise LibraryAddError(
                f'{entry.name} has no complete {phase} Table set: v13 builds rhoTabulated, hTabulated and '
                f'tabulated transport only together, and {form} is missing.')
        got[form] = ms[0]
    pr = got['rhoTabulated'].parameters()
    ph = got['hTabulated'].parameters()
    pt = got['tabulated'].parameters()
    tables = {'rho': pr['rho'], 'hs': ph['hs'], 'Cp': ph['Cp'], 'Cv': ph['Cv'], 'mu': pt['mu'], 'kappa': pt['kappa']}
    for key, t in tables.items():
        if not (t.low[0] <= window.p < t.high[0] and t.low[1] <= window.Tmin and window.Tmax < t.high[1]):
            raise LibraryAddError(
                f'The window {window.text} is outside the {key} table of {entry.name} '
                f'({t.low[1]:g} <= T < {t.high[1]:g} K, {t.low[0]:g} <= p < {t.high[0]:g} Pa; v13 stops at or '
                f'over the upper end). Choose another window or another model.')
    data = tabulated.TabulatedThermo(enabled=False, hf=format(float(ph['hf']), '.10g'),
                                     sf=format(float(ph['sf']), '.10g'),
                                     tables={k: _table2d(t) for k, t in tables.items()})
    Tm = 0.5 * (window.Tmin + window.Tmax)
    at = {k: _table_value(tables[k], window.p, Tm) for k in ('rho', 'Cp', 'mu', 'kappa')}
    return data, [got['rhoTabulated'], got['hTabulated'], got['tabulated']], at


def _table_spec(entry, window, chosen, ctx, catalog_version, name):
    if entry.category not in ('fluid/pure', 'fluid/pseudo-pure', 'fluid/mixture'):
        raise LibraryAddError(f'{entry.name}: Table sets exist only for pure fluids and blends.')
    if ctx.constantOnly:
        raise LibraryAddError('Tables need the energy equation and a compressible solver; this case is '
                              'incompressible or has the energy equation off.')
    phase = chosen.phase
    data, models, at = table_set(entry, phase, window)
    cpphase = 'liquid' if phase == 'liquid' else 'gas'          # supercritical fluid: gas side of the case
    W = _const(entry, 'molWeight')
    spec = CaseMaterialSpec(name or safe_name(entry.name), cpphase, 'nonmixture', W)
    err = max([m.max_rel_err for m in models if m.max_rel_err is not None] or [0.0])
    spec.density = PropertyChoice('table', None, float(err), True, models[0].key)
    spec.Cp = PropertyChoice('table', None, float(err), True, models[1].key)
    spec.mu = PropertyChoice('table', None, float(err), True, models[2].key)
    spec.kappa = PropertyChoice('table', None, float(err), True, models[2].key)
    spec.tables = data
    series = Series(np.array([window.Tmin, window.Tmax]), rho=np.full(2, at['rho']), cp=np.full(2, at['Cp']),
                    mu=np.full(2, at['mu']), kappa=np.full(2, at['kappa']), W=W, phase=cpphase)
    spec.base = _scalar_base(entry, series, cpphase, window)
    spec.base.update({'density': at['rho'], 'specificHeat': at['Cp'], 'viscosity': at['mu'],
                      'thermalConductivity': at['kappa']})
    spec.origin = _origin(entry, catalog_version, window, None, {'models': '; '.join(m.key for m in models)})
    spec.warnings = [f'Table set ({phase}): the 2-D library tables are stored as they are. The temperature and '
                     f'pressure in the case must stay inside the table limits (v13 stops at or over the upper end).']
    return spec


# ------------------------------------------------------------------------- PCM (plan SOLIDIFICATION_MELTING 5.3 / 5.4)

def _isobar_clamped(entry, phase, window):
    """The isobar of ``phase`` nearest in pressure that overlaps the window (a PCM window reaches below the
    liquid range: the frozen cells), or None."""
    best = None
    for info in entry.isobars:
        if info.phase != phase:
            continue
        lo, hi = info.T_range
        if hi < window.Tmin or lo > window.Tmax:
            continue
        d = abs(np.log(info.p / window.p))
        if best is None or d < best[0]:
            best = (d, info)
    if best is None:
        return None
    return entry.isobar(best[1].p, phase), best[1].p


def _note_clamp(series, T, raw, window):
    """Record where the library data end inside the window: below / above them the series holds the edge value
    (np.interp), which is the clamped table of plan 5.4. Never a silent extrapolation: it is said in the notes
    and in ``series.clamp = (Tlow_data, Thigh_data)``."""
    T = np.asarray(T, float)
    ok = np.ones_like(T, dtype=bool)
    for k in ('rho', 'cp'):
        y = raw.get(k)
        if y is not None:
            ok &= np.isfinite(np.asarray(y, float))
    if not ok.any():
        return
    lo, hi = float(T[ok].min()), float(T[ok].max())
    below, above = window.Tmin < lo - 1e-9, window.Tmax > hi + 1e-9
    if not (below or above):
        return
    series.clamp = (lo if below else None, hi if above else None)
    if below:
        series.notes.append(f'The case reaches {window.Tmin:g} K, below the liquid data ({lo:g} K): the properties are '
                            f'held at their {lo:g} K values below it (clamped table, not extrapolated).')
    if above:
        series.notes.append(f'The case reaches {window.Tmax:g} K, above the liquid data ({hi:g} K): the properties are '
                            f'held at their {hi:g} K values above it (clamped table, not extrapolated).')


def _pcm_requirements(entry, phase):
    """The checks of ``build_spec(for_pcm=True)``; returns the phase to use (always liquid)."""
    if entry.category not in ('fluid/pure', 'fluid/pseudo-pure', 'fluid/mixture', 'fluid/incompressible',
                              'fluid/solution', 'fluid/generic'):
        raise LibraryAddError(f'{entry.name} is not a fluid: a solidification / melting region is a fluid '
                              f'region (a solid cannot melt in it).')
    sl = PC.solid_liquid(entry)
    if sl is None or not sl.complete:
        raise LibraryAddError(f'{entry.name} has no solid-liquid phase-change data (melting temperature and heat of '
                              f'fusion): choose a phase-change material, or add the block to a custom material.')
    if phase not in (None, 'liquid'):
        raise LibraryAddError('A solidification / melting region uses the material in its liquid phase.')
    if 'liquid' not in entry.phases:
        raise LibraryAddError(f'{entry.name} has no liquid phase in the library.')
    return 'liquid'

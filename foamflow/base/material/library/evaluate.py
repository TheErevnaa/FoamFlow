#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Evaluate a library model as OpenFOAM v13 would, for plots (numpy only, no Qt).

Plan: planning/material_library/06_INTEGRATION_PLAN.md section 2 (plot tab: property vs T
from the shipped isobars, with the selected model overlaid and its error).

    curves = model_curves(model, T, p=101325.0, constants=entry.constants)
    # -> {'rho': ndarray, 'cp': ..., 'mu': ..., 'kappa': ..., 'cv': ...}
    err = curve_error(model, 'rho', T_data, y_data, p=..., constants=...)
    # -> (max_rel_err, rms_rel_err, n_points) inside the model's T range, or None

The keys are the isobar field names of ``MaterialEntry.isobar`` (``rho``, ``cp``, ``cv``,
``mu``, ``kappa``) plus ``psat`` and ``sigma`` for saturation, surface tension and
liquidProperties. A model that does not give a property leaves it out. Tables evaluate to NaN
outside their range (v13 1-D and 2-D tables do not extrapolate). ``const`` with only ``Pr``
gives no kappa (it needs cp).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from foamflow.base.material.fitting import (UNIVERSAL_R, bilinear, eval_janaf, eval_nsrds,
                                            eval_rpoly, polyval, rel_err)
from foamflow.base.material.library.entry import LibraryModel, Table1D, Table2D

# Property names shown in the browser, keyed by curve name.
PROPERTY_LABELS = {
    'rho': ('Density', 'kg/m³'),
    'cp': ('Specific heat cp', 'J/(kg K)'),
    'cv': ('Specific heat cv', 'J/(kg K)'),
    'mu': ('Dynamic viscosity', 'Pa s'),
    'kappa': ('Thermal conductivity', 'W/(m K)'),
    'psat': ('Saturation pressure', 'Pa'),
    'sigma': ('Surface tension', 'N/m'),
}

# Curve names each model category can give (used to list the models of a property).
CATEGORY_PROPERTIES = {
    'eos': ('rho',),
    'thermo': ('cp', 'cv'),
    'transport': ('mu', 'kappa'),
    'liquid': ('rho', 'cp', 'mu', 'kappa', 'psat', 'sigma'),
    'saturation': ('psat',),
    'surfaceTension': ('sigma',),
    'mechanical': (),
}

# liquidProperties function name -> curve name.
_LIQUID_FUNCTIONS = {'rho': 'rho', 'Cp': 'cp', 'mu': 'mu', 'kappa': 'kappa', 'pv': 'psat',
                     'sigma': 'sigma'}


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _table1(t: Table1D, T: np.ndarray) -> np.ndarray:
    return np.interp(T, t.x, t.y, left=np.nan, right=np.nan)


def _table2(t: Table2D, T: np.ndarray, p: float | None) -> np.ndarray | None:
    if p is None:
        return None
    return np.asarray(bilinear(t.p_axis, t.T_axis, t.values)(np.full_like(T, float(p)), T), float)


def _gas_R(constants: dict | None) -> float | None:
    W = _num((constants or {}).get('molWeight'))
    return UNIVERSAL_R / W if W else None


def _liquid_function(f, T: np.ndarray) -> np.ndarray | None:
    if not isinstance(f, dict):
        v = _num(f)
        return None if v is None else np.full_like(T, v)
    kind = f.get('type')
    if kind == 'table' and isinstance(f.get('values'), Table1D):
        return _table1(f['values'], T)
    if isinstance(kind, str) and kind.startswith('NSRDS') and isinstance(f.get('coeffs'), dict):
        try:
            return np.asarray(eval_nsrds(int(kind[5:]), f['coeffs'], T), float)
        except (KeyError, ValueError, ZeroDivisionError):
            return None
    return None


def model_curves(model: LibraryModel, T, p: float | None = None,
                 constants: dict | None = None) -> dict[str, np.ndarray]:
    """The properties ``model`` gives at temperatures ``T`` (and pressure ``p``).

    Invalid (or missing) models return ``{}`` (they are never offered, so never plotted).
    """
    if model is None or not model.usable:
        return {}
    T = np.atleast_1d(np.asarray(T, float))
    try:
        par = model.parameters()
    except Exception:                                   # noqa: BLE001 - a broken table plots nothing
        return {}
    f = model.form
    out: dict[str, np.ndarray] = {}
    with np.errstate(all='ignore'):
        # -- equations of state
        if f == 'rhoConst' and _num(par.get('rho')) is not None:
            out['rho'] = np.full_like(T, float(par['rho']))
        elif f == 'icoPolynomial' and par.get('rhoCoeffs'):
            out['rho'] = polyval(par['rhoCoeffs'], T)
        elif f == 'icoTabulated' and isinstance(par.get('rho'), Table1D):
            out['rho'] = _table1(par['rho'], T)
        elif f == 'rhoTabulated' and isinstance(par.get('rho'), Table2D):
            v = _table2(par['rho'], T, p)
            if v is not None:
                out['rho'] = v
        elif f == 'Boussinesq' and all(_num(par.get(k)) is not None for k in ('rho0', 'T0', 'beta')):
            out['rho'] = par['rho0'] * (1 - par['beta'] * (T - par['T0']))
        elif f == 'perfectFluid' and p is not None and _num(par.get('R')) and _num(par.get('rho0')) is not None:
            out['rho'] = par['rho0'] + float(p) / (par['R'] * T)
        elif f == 'rPolynomial' and p is not None and par.get('C'):
            out['rho'] = eval_rpoly(par['C'], float(p), T)
        elif f in ('perfectGas', 'incompressiblePerfectGas'):
            R = _gas_R(constants)
            pp = _num(par.get('pRef')) if f == 'incompressiblePerfectGas' else p
            if R and pp:
                out['rho'] = float(pp) / (R * T)
        elif f == 'adiabaticPerfectFluid' and p is not None and all(
                _num(par.get(k)) is not None for k in ('p0', 'rho0', 'gamma', 'B')):
            out['rho'] = np.full_like(T, par['rho0'] * ((float(p) + par['B']) / (par['p0'] + par['B']))
                                      ** (1.0 / par['gamma']))
        # -- thermo
        elif f == 'hConst' and _num(par.get('Cp')) is not None:
            out['cp'] = np.full_like(T, float(par['Cp']))
        elif f == 'eConst' and _num(par.get('Cv')) is not None:
            out['cv'] = np.full_like(T, float(par['Cv']))
        elif f == 'hPolynomial' and par.get('CpCoeffs'):
            out['cp'] = polyval(par['CpCoeffs'], T)
        elif f == 'ePolynomial' and par.get('CvCoeffs'):
            out['cv'] = polyval(par['CvCoeffs'], T)
        elif f == 'hIcoTabulated' and isinstance(par.get('Cp'), Table1D):
            out['cp'] = _table1(par['Cp'], T)
        elif f == 'eIcoTabulated' and isinstance(par.get('Cv'), Table1D):
            out['cv'] = _table1(par['Cv'], T)
        elif f == 'hTabulated':
            for key, name in (('Cp', 'cp'), ('Cv', 'cv')):
                if isinstance(par.get(key), Table2D):
                    v = _table2(par[key], T, p)
                    if v is not None:
                        out[name] = v
        elif f == 'janaf' and par.get('lowCpCoeffs') and par.get('highCpCoeffs'):
            R = _gas_R(constants)
            if R:
                cp = eval_janaf(par, T) * R
                lo, hi = _num(par.get('Tlow')), _num(par.get('Thigh'))
                if lo is not None and hi is not None:
                    cp = np.where((T >= lo) & (T <= hi), cp, np.nan)
                out['cp'] = cp
        # -- transport
        elif f == 'const':
            if _num(par.get('mu')) is not None:
                out['mu'] = np.full_like(T, float(par['mu']))
            if _num(par.get('kappa')) is not None:
                out['kappa'] = np.full_like(T, float(par['kappa']))
        elif f == 'sutherland' and _num(par.get('As')) is not None and _num(par.get('Ts')) is not None:
            out['mu'] = par['As'] * np.sqrt(T) / (1 + par['Ts'] / T)
        elif f == 'polynomial':
            if par.get('muCoeffs'):
                out['mu'] = polyval(par['muCoeffs'], T)
            if par.get('kappaCoeffs'):
                out['kappa'] = polyval(par['kappaCoeffs'], T)
        elif f == 'logPolynomial':
            if par.get('muLogCoeffs'):
                out['mu'] = np.exp(polyval(par['muLogCoeffs'], np.log(T)))
            if par.get('kappaLogCoeffs'):
                out['kappa'] = np.exp(polyval(par['kappaLogCoeffs'], np.log(T)))
        elif f == 'Andrade':
            for key, name in (('muCoeffs', 'mu'), ('kappaCoeffs', 'kappa')):
                c = par.get(key)
                if c and len(c) >= 5:
                    out[name] = np.exp(c[0] + c[1] * T + c[2] * T ** 2 + c[3] / (c[4] + T))
        elif f == 'icoTabulatedTransport':
            for key in ('mu', 'kappa'):
                if isinstance(par.get(key), Table1D):
                    out[key] = _table1(par[key], T)
        elif f == 'tabulated':
            for key in ('mu', 'kappa'):
                if isinstance(par.get(key), Table2D):
                    v = _table2(par[key], T, p)
                    if v is not None:
                        out[key] = v
        # -- solids
        elif f in ('constIsoSolid', 'constAnisoSolid'):
            k = par.get('kappa')
            if isinstance(k, (list, tuple)) and k:
                k = k[0]                                 # anisotropic: the x component
            if _num(k) is not None:
                out['kappa'] = np.full_like(T, float(k))
        elif f == 'exponentialSolid' and all(_num(par.get(k)) is not None for k in ('kappa0', 'n0', 'Tref')):
            out['kappa'] = par['kappa0'] * (T / par['Tref']) ** par['n0']
        elif f == 'polynomialSolid' and par.get('kappaCoeffs'):
            out['kappa'] = polyval(par['kappaCoeffs'], T)
        elif f == 'tabulatedSolid' and isinstance(par.get('kappa'), Table1D):
            out['kappa'] = _table1(par['kappa'], T)
        # -- liquidProperties, saturation, surface tension
        elif f == 'liquidProperties':
            for key, name in _LIQUID_FUNCTIONS.items():
                v = _liquid_function(par.get(key), T)
                if v is not None:
                    out[name] = v
        elif f == 'Antoine' and all(_num(par.get(k)) is not None for k in 'ABC'):
            out['psat'] = np.exp(par['A'] + par['B'] / (par['C'] + T))
        elif f == 'AntoineExtended' and all(_num(par.get(k)) is not None for k in 'ABCDEF'):
            out['psat'] = np.exp(par['A'] + par['B'] / (par['C'] + T) + par['D'] * np.log(T)
                                 + par['E'] * T ** par['F'])
        elif f == 'function1Temperature' and isinstance(par.get('values'), Table1D):
            out['psat'] = _table1(par['values'], T)
        elif f == 'constant' and _num(par.get('sigma')) is not None:
            out['sigma'] = np.full_like(T, float(par['sigma']))
        elif f == 'temperatureDependent' and isinstance(par.get('values'), Table1D):
            out['sigma'] = _table1(par['values'], T)
    return {k: np.asarray(v, float) for k, v in out.items()}


def model_properties(model: LibraryModel) -> tuple[str, ...]:
    """The curve names a model's category can give (for listing; cheap, no evaluation)."""
    if model.form == 'eConst' or model.form in ('ePolynomial', 'eIcoTabulated'):
        return ('cv',)
    if model.form in ('hConst', 'hPolynomial', 'hIcoTabulated', 'janaf'):
        return ('cp',)
    if model.form == 'sutherland':
        return ('mu',)
    if model.phase == 'solid' and model.category == 'transport':
        return ('kappa',)
    return CATEGORY_PROPERTIES.get(model.category or '', ())


def curve_error(model: LibraryModel, prop: str, T, y, p: float | None = None,
                constants: dict | None = None) -> tuple[float, float, int] | None:
    """(max, rms relative error, points) of the model against reference data, measured only
    inside the model's T range and where both are finite; None if nothing overlaps."""
    T = np.asarray(T, float)
    y = np.asarray(y, float)
    mask = np.isfinite(T) & np.isfinite(y)
    if model.T_range:
        lo, hi = model.T_range
        if not hi > lo:
            return None                 # a single-temperature model (adiabaticPerfectFluid at T0)
        mask &= (T >= lo) & (T <= hi)
    if not mask.any():
        return None
    fit = model_curves(model, T[mask], p=p, constants=constants).get(prop)
    if fit is None:
        return None
    ok = np.isfinite(fit)
    if not ok.any():
        return None
    mx, rms = rel_err(fit[ok], y[mask][ok])
    return mx, rms, int(ok.sum())


# ----------------------------------------------------------------------------- reference data
@dataclass(frozen=True)
class ReferenceData:
    """One reference curve set of an entry: property arrays along T at fixed p (and x / RH)."""
    label: str
    phase: str | None
    p: float | None
    T: np.ndarray
    fields: dict = field(default_factory=dict)       # curve name -> ndarray (same length as T)
    fraction: float | None = None
    humidity: float | None = None


_ISOBAR_FIELDS = ('rho', 'cp', 'cv', 'mu', 'kappa')
_HUMID_FIELDS = {'rho': 'rho', 'cp_ha': 'cp', 'mu': 'mu', 'kappa': 'kappa'}


def _fmt_p(p: float) -> str:
    return f'{p / 1e5:g} bar'


def reference_datasets(entry, max_humidity_rows: int = 3) -> list[ReferenceData]:
    """The shipped reference curves of an entry, best source first.

    - fluids with isobars: one set per (p, phase) isobar;
    - incompressibles (1-D grid at a single p): one set;
    - solutions ((x, T) grid): one set per concentration x;
    - humid air ((p, T, RH) grid): one set per p for RH = 0, 0.5, 1 (at most
      ``max_humidity_rows`` RH values);
    - solids and gas species: none (the plot then shows the models alone).
    Missing or unreadable data gives an empty list, never an exception.
    """
    out: list[ReferenceData] = []
    try:
        for info in entry.isobars:
            iso = entry.isobar(info.p, info.phase)
            T = iso.get('T')
            if T is None:
                continue
            fields = {k: iso[k] for k in _ISOBAR_FIELDS if k in iso and np.isfinite(iso[k]).any()}
            out.append(ReferenceData(label=f'{_fmt_p(info.p)}, {info.phase}', phase=info.phase,
                                     p=info.p, T=T, fields=fields))
        if out:
            return out
        g = entry.grid() if entry.grid_info else None
    except Exception:                                   # noqa: BLE001 - LFS pointer, corrupt npz
        return out
    if not g or 'T' not in g:
        return out
    info = entry.grid_info or {}
    T = np.asarray(g['T'], float)
    pinfo = info.get('p') or {}
    p_single = _num(pinfo.get('value'))
    if 'x' in g:                                         # solution: (x, T)
        basis = (info.get('x') or {}).get('basis') or entry.fraction_basis or ''
        for i, x in enumerate(np.asarray(g['x'], float)):
            fields = {k: np.asarray(g[k][i], float) for k in _ISOBAR_FIELDS
                      if k in g and np.ndim(g[k]) == 2 and np.isfinite(g[k][i]).any()}
            out.append(ReferenceData(label=f'x = {x:g} ({basis})'.replace(' ()', ''), phase='liquid',
                                     p=p_single, T=T, fields=fields, fraction=float(x)))
    elif 'R' in g and 'p' in g:                          # humid air: (p, T, R)
        R = np.asarray(g['R'], float)
        picks = sorted({int(round(f * (len(R) - 1))) for f in np.linspace(0, 1, max_humidity_rows)})
        for i, p in enumerate(np.asarray(g['p'], float)):
            for j in picks:
                fields = {}
                for key, name in _HUMID_FIELDS.items():
                    a = g.get(key)
                    if a is not None and np.ndim(a) == 3 and np.isfinite(a[i, :, j]).any():
                        fields[name] = np.asarray(a[i, :, j], float)
                out.append(ReferenceData(label=f'{_fmt_p(p)}, RH {R[j] * 100:g} %', phase='gas', p=float(p),
                                         T=T, fields=fields, humidity=float(R[j])))
    elif all(np.ndim(g.get(k, T)) == 1 for k in _ISOBAR_FIELDS if k in g):   # incompressible
        fields = {k: np.asarray(g[k], float) for k in _ISOBAR_FIELDS if k in g and np.isfinite(g[k]).any()}
        label = f'{_fmt_p(p_single)}, liquid' if p_single else 'liquid'
        out.append(ReferenceData(label=label, phase='liquid', p=p_single, T=T, fields=fields))
    return out

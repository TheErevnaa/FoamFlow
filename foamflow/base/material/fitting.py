#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Curve fitting of material properties for OpenFOAM v13 forms (numpy only).

Plan: planning/material_library/06_INTEGRATION_PLAN.md section 5. This is the in-app port of the
offline generator kernels in tools/material_library/fit.py. The app never imports tools/, scipy or
CoolProp; the scipy optimisers of fit.py are replaced here by small numpy routines (a bounded
Levenberg-Marquardt, a golden-section search and a Lawson minimax refinement). Linear forms give
the same coefficients as fit.py; nonlinear forms reach errors of the same size (pinned by
tests/test_material_fitting.py against numbers frozen from fit.py).

Rules (the same as the library):
- fit in a scaled variable, convert to absolute-T coefficients, round them to 9 significant digits
  (what is written to the dictionary), and only then measure the error;
- error = |fit - y| / max(|y|, floor * max|y|) on a dense check grid (the data refined 5x);
  max and rms are reported;
- polynomial forms: the lowest order that meets the tolerance (default 0.5 %, user-settable);
  if none meets it, the order with the smallest error, with ``meets_tolerance`` False.

API note (for the "Fit..." dialog, wave B)
------------------------------------------
Data in::

    T, y = xy_from_text(text)                         # CSV / pasted table (tab, ';', ',', spaces,
                                                      # header row, '#' comments, OpenFOAM '(T v)')
    T, y = xy_from_rows([[T0, v0], [T1, v1], ...])    # an existing 1-D table in the case
    T, y = xy_from_table2d(table2d, p)                # an existing tabulated (p, T) table, at p
    T, y = library_isobar(models_npz, p, phase, field)    # shipped isobar of a library entry
    library_isobars(models_npz)                       # -> [(p, phase, [fields])]
    T, ys = library_saturation(grid_npz, ['psat', 'rhoL'])  # saturation line (NSRDS, Antoine)

Fit::

    r = fit('polynomial', T, y, tol=0.005, nco=8)     # -> FitResult (raises FitError on bad input)
    r.coeffs            # v13 order: list (polynomial 8, logPolynomial 8, Andrade 5, rPolynomial 5,
                        #   const 1) or dict (sutherland As/Ts, NSRDS a.., Antoine A.., janaf
                        #   Tlow/Thigh/Tcommon/lowCpCoeffs/highCpCoeffs, Boussinesq, perfectFluid)
    r.values            # tables: [[T, v], ...] (table), [[p, Tsat], ...] (TsatTable)
    r.max_rel_err, r.rms_rel_err, r.meets_tolerance, r.order, r.T_range
    r.evaluate(T[, p])  # the fitted curve, as OpenFOAM evaluates it (for the plot)
    r.to_dict()         # plain dict (same keys as fit.py results + form, tolerance, T_range)

    fit_grid('rPolynomial' | 'perfectFluid' | 'table2', P, T, Z, tol)   # (p, T) data, Z[i_p, j_T]

Forms (``FORMS``): polynomial (icoPolynomial rhoCoeffs, hPolynomial CpCoeffs, polynomial transport
mu/kappaCoeffs; up to 8 coefficients), logPolynomial, Andrade, sutherland, const, Boussinesq,
NSRDS0..NSRDS7 and NSRDS14 (liquidProperties Function1s), Antoine, AntoineExtended (saturation
pressure), TsatTable (Tsat(p) Function1 table), janaf (7+7, from cp and optionally h, s), table
(1-D resample), rPolynomial, perfectFluid, table2 (UniformTable2 resample). ``PROPERTY_FORMS``
lists the forms that make sense per property.

Tables and the v13 range rule: v13 tables do not clamp. A 1-D table is fatal below its first or
above its last T (NonUniformTable1); a UniformTable2 is fatal at or above ``high``
(UniformTable2.C:73-91). Pass ``operating=(Tlo, Thi)`` (1-D) or ``operating=(plo, phi, Tlo, Thi)``
(2-D) and the fit is refused unless the data reach at least ``margin_cells`` table cells beyond the
operating window on both sides.
"""

from __future__ import annotations

import csv
import io
import math
import re
import warnings
from dataclasses import dataclass, field

import numpy as np
from numpy.polynomial import Polynomial

DEFAULT_TOL = 0.005
DENSE = 5          # refinement factor of the check grid
FLOOR = 1e-3       # default denominator floor (fraction of max|y|)
UNIVERSAL_R = 8314.46261815324   # J/kmol/K
MAX_POLY_COEFFS = 8
TSTD = 298.15


class FitError(ValueError):
    """Input the fitter refuses, with a message fit for the user."""


# ----------------------------------------------------------------------------- utilities
def r9(x):
    """Round to 9 significant digits (the precision written to the library)."""
    a = np.asarray(x, dtype=float)
    out = np.array([float(f"{v:.9g}") for v in a.ravel()]).reshape(a.shape)
    return out if a.ndim else float(out)


def rel_err(yfit, y, floor=FLOOR):
    y = np.asarray(y, float)
    yfit = np.asarray(yfit, float)
    den = np.maximum(np.abs(y), floor * np.max(np.abs(y)))
    den = np.where(den > 0, den, 1.0)
    with np.errstate(all='ignore'):
        e = np.abs(yfit - y) / den
    e = np.where(np.isfinite(e), e, np.inf)
    with np.errstate(over='ignore', invalid='ignore'):
        return float(np.max(e)), float(np.sqrt(np.mean(e ** 2)))


def dense_grid(x, factor=DENSE):
    x = np.asarray(x, float)
    if len(x) < 2:
        return x
    parts = [np.linspace(x[i], x[i + 1], factor, endpoint=False) for i in range(len(x) - 1)]
    return np.concatenate(parts + [x[-1:]])


def dense_xy(x, y, factor=DENSE):
    xd = dense_grid(x, factor)
    return xd, np.interp(xd, x, y)


def result(coeffs, mx, rms, tol, **extra):
    d = {"coeffs": [float(c) for c in np.atleast_1d(coeffs)] if not isinstance(coeffs, dict) else coeffs,
         "max_rel_err": float(mx), "rms_rel_err": float(rms), "meets_tolerance": bool(mx <= tol)}
    d.update(extra)
    return d


def polyval(c, x):
    """Horner, ascending coefficients (same as OpenFOAM Polynomial)."""
    x = np.asarray(x, float)
    out = np.zeros_like(x)
    for a in c[::-1]:
        out = out * x + a
    return out


# ----------------------------------------------------------------------------- numpy optimisers
def _finite(v):
    return v is not None and np.all(np.isfinite(v))


def _lsq(fun, x0, lo=None, hi=None, x_scale=None, max_nfev=300):
    """Bounded Levenberg-Marquardt (forward-difference Jacobian, scaled variables, projection on
    the bounds). Stand-in for scipy.optimize.least_squares. Returns x, or None on failure."""
    x0 = np.asarray(x0, float).copy()
    n = x0.size
    lo = np.full(n, -np.inf) if lo is None else np.asarray(lo, float)
    hi = np.full(n, np.inf) if hi is None else np.asarray(hi, float)
    s = np.maximum(np.abs(x0), 1e-12) if x_scale is None else np.asarray(x_scale, float)
    s = np.where(s > 0, s, 1.0)
    with np.errstate(all='ignore'), warnings.catch_warnings():
        warnings.simplefilter('ignore')
        x = np.clip(x0, lo, hi)
        r = fun(x)
        if not _finite(r):
            return None
        cost = float(r @ r)
        lam = 1e-3
        nfev = 1
        while nfev < max_nfev:
            z = x / s
            J = np.empty((r.size, n))
            for j in range(n):
                # step in x as scipy's '2-point' rule, Jacobian then scaled to z
                h = 1.49e-8 * max(abs(x[j]), 1.0)
                xj = x.copy()
                xj[j] += h
                if xj[j] > hi[j]:
                    xj[j] = x[j] - h
                    h = -h
                rj = fun(xj)
                nfev += 1
                J[:, j] = (rj - r) / h * s[j]
            if not np.all(np.isfinite(J)):
                break
            A = J.T @ J
            g = J.T @ r
            d = np.diag(A).copy()
            d = np.where(d > 0, d, 1e-30)
            improved = False
            for _ in range(12):
                try:
                    dz = np.linalg.solve(A + lam * np.diag(d), -g)
                except np.linalg.LinAlgError:
                    dz = np.linalg.lstsq(A + lam * np.diag(d), -g, rcond=None)[0]
                xn = np.clip((z + dz) * s, lo, hi)
                rn = fun(xn)
                nfev += 1
                if _finite(rn):
                    cn = float(rn @ rn)
                    if cn < cost:
                        step = np.max(np.abs(xn - x) / s)
                        rel = (cost - cn) / max(cost, 1e-300)
                        x, r, cost = xn, rn, cn
                        lam = max(lam / 3.0, 1e-12)
                        improved = True
                        break
                lam *= 4.0
                if nfev >= max_nfev:
                    break
            if not improved or (rel < 1e-14 and step < 1e-12):
                break
        return x


def _golden(f, a, b, xatol=1e-5, maxit=200):
    """Golden-section minimum of f on [a, b]. Returns (x, f(x))."""
    g = (math.sqrt(5.0) - 1.0) / 2.0
    c = b - g * (b - a)
    d = a + g * (b - a)
    fc, fd = f(c), f(d)
    for _ in range(maxit):
        if abs(b - a) < xatol:
            break
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = f(d)
    return (c, fc) if fc < fd else (d, fd)


def _minimax(fun, x0, iters=30, **kw):
    """Refine x towards min max|fun(x)| (Lawson iteratively reweighted least squares)."""
    if x0 is None:
        return None
    with np.errstate(all='ignore'), warnings.catch_warnings():
        warnings.simplefilter('ignore')
        x = np.asarray(x0, float)
        r = fun(x)
        if not _finite(r):
            return None
        m = r.size
        w = np.full(m, 1.0 / m)
        best, best_e = x, float(np.max(np.abs(r)))
        for _ in range(iters):
            sw = np.sqrt(w)
            xs = _lsq(lambda q: sw * fun(q), x, max_nfev=80, **kw)
            if xs is None:
                break
            r = fun(xs)
            if not _finite(r):
                break
            e = float(np.max(np.abs(r)))
            if e < best_e:
                best, best_e = xs, e
            x = xs
            w = w * np.abs(r)
            tot = w.sum()
            if not tot > 0:
                break
            w = np.maximum(w / tot, 1e-12 / m)
        return best


def _polish(fun, x0, T, **kw):
    try:
        return _lsq(fun, x0, x_scale=np.maximum(np.abs(x0), 1e-9), max_nfev=300, **kw)
    except Exception:  # noqa: BLE001
        return None


def _maxabs(fun, p):
    with np.errstate(all='ignore'):
        r = fun(p)
    return float(np.max(np.abs(r))) if _finite(r) else np.inf


def _refine(fun, vecs, T, **kw):
    out = list(vecs)
    pol = [_polish(fun, x, T, **kw) for x in vecs]
    out += pol
    good = [p for p in pol if p is not None]
    if good:
        best = min(good, key=lambda p: _maxabs(fun, p))
        out.append(_minimax(fun, best, **kw))
    return out


# ----------------------------------------------------------------------------- polynomials
def _xform(T, xform):
    T = np.asarray(T, float)
    return np.log(T) if xform == "log" else T


def fit_poly(T, y, tol=DEFAULT_TOL, nco=8, xform="id", yform="id", floor=FLOOR, min_order=0):
    """Polynomial (<= nco coefficients) in T (xform='id') or ln T (xform='log').

    yform='log' fits ln(y) (used for logPolynomial); the error is always measured on y.
    Lowest order meeting ``tol``; otherwise the order with the smallest error is returned with
    meets_tolerance False.
    """
    T = np.asarray(T, float)
    y = np.asarray(y, float)
    xd_T, yd = dense_xy(T, y)
    x = _xform(T, xform)
    xd = _xform(xd_T, xform)
    if yform == "log":
        if np.any(y <= 0):
            raise FitError("a logarithmic fit needs every value > 0")
        t = np.log(y)
        w = np.ones_like(y)
    else:
        t = y
        w = 1.0 / np.maximum(np.abs(y), floor * np.max(np.abs(y)))
    best = None
    for n in range(min_order, nco):
        if n >= len(T) or (n > 2 and n > (len(T) - 1) // 2):
            break
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            P = Polynomial.fit(x, t, n, w=w)
            c = P.convert().coef
        c = r9(np.pad(c, (0, nco - len(c))))
        val = polyval(c, xd)
        with np.errstate(all='ignore'):
            yfit = np.exp(val) if yform == "log" else val
        mx, rms = rel_err(yfit, yd, floor)
        cur = result(c, mx, rms, tol, order=n)
        if best is None or mx < best["max_rel_err"]:
            best = cur
        if mx <= tol:
            return cur
    return best


def fit_sutherland(T, mu, tol=DEFAULT_TOL):
    """mu = As sqrt(T) / (1 + Ts/T)."""
    T = np.asarray(T, float)
    mu = np.asarray(mu, float)
    Td, mud = dense_xy(T, mu)
    yy = T ** 1.5 / mu           # = (T + Ts) / As
    A = np.vstack([np.ones_like(T), T]).T
    coef, *_ = np.linalg.lstsq(A, yy, rcond=None)
    b0, b1 = coef
    As0 = 1.0 / b1 if b1 > 0 else mu.mean() / math.sqrt(T.mean())
    Ts0 = max(b0 * As0, 1.0)

    def res(q):
        return (q[0] * np.sqrt(T) / (1 + q[1] / T) - mu) / mu
    x = _lsq(res, [As0, Ts0], lo=[0.0, 0.0], hi=[np.inf, 1e5], x_scale=[As0, Ts0])
    if x is None:
        x = np.array([As0, Ts0])
    As, Ts = r9(x)
    fit_ = As * np.sqrt(Td) / (1 + Ts / Td)
    mx, rms = rel_err(fit_, mud)
    return result({"As": float(As), "Ts": float(Ts)}, mx, rms, tol)


def _lin_cols_solve(cols, t, w):
    """Weighted linear LS with column scaling."""
    A = np.vstack(cols).T * w[:, None]
    s = np.linalg.norm(A, axis=0)
    s = np.where(s > 0, s, 1.0)
    c, *_ = np.linalg.lstsq(A / s, t * w, rcond=1e-14)
    return c / s


def fit_andrade(T, y, tol=DEFAULT_TOL):
    """ln y = a0 + a1 T + a2 T^2 + a3/(a4 + T)  (OpenFOAM AndradeTransport mu and kappa)."""
    T = np.asarray(T, float)
    y = np.asarray(y, float)
    if np.any(y <= 0):
        raise FitError("Andrade needs every value > 0")
    Td, yd = dense_xy(T, y)
    t = np.log(y)
    Tmin, span = T.min(), max(T.max() - T.min(), 1.0)
    best = None
    for a4 in -Tmin + 1.0 + span * np.geomspace(1e-3, 60.0, 90):
        c = _lin_cols_solve([np.ones_like(T), T, T ** 2, 1.0 / (a4 + T)], t, np.ones_like(T))
        r = np.max(np.abs(c[0] + c[1] * T + c[2] * T ** 2 + c[3] / (a4 + T) - t))
        if best is None or r < best[0]:
            best = (r, np.append(c, a4))
    x0 = best[1]

    def res(q):
        return q[0] + q[1] * T + q[2] * T ** 2 + q[3] / (q[4] + T) - t
    lo = np.full(5, -np.inf)
    hi = np.full(5, np.inf)
    lo[4] = -Tmin + 0.5
    x0[4] = max(x0[4], lo[4] + 1e-3)
    sc = np.maximum(np.abs(x0), 1e-12)
    cand = [x0]
    sol = _lsq(res, x0, lo=lo, hi=hi, x_scale=sc, max_nfev=400)
    if sol is not None:
        cand.append(sol)
        mm = _minimax(res, sol, lo=lo, hi=hi, x_scale=sc)
        if mm is not None:
            cand.append(mm)
    out = None
    for q in cand:
        q = r9(q)
        if q[4] + T.min() <= 0:
            continue
        with np.errstate(all='ignore'):
            fit_ = np.exp(q[0] + q[1] * Td + q[2] * Td ** 2 + q[3] / (q[4] + Td))
        mx, rms = rel_err(fit_, yd)
        if out is None or mx < out["max_rel_err"]:
            out = result(q, mx, rms, tol)
    return out


# ----------------------------------------------------------------------------- NSRDS family
def eval_nsrds(form, c, T):
    T = np.asarray(T, float)
    g = lambda k: float(c[k])                                      # noqa: E731
    if form == 0:
        return polyval([g("a"), g("b"), g("c"), g("d"), g("e"), g("f")], T)
    if form == 1:
        return np.exp(g("a") + g("b") / T + g("c") * np.log(T) + g("d") * T ** g("e"))
    if form == 2:
        return g("a") * T ** g("b") / (1 + g("c") / T + g("d") / T ** 2)
    if form == 3:
        return g("a") + g("b") * np.exp(-g("c") / T ** g("d"))
    if form == 4:
        return g("a") + g("b") / T + g("c") / T ** 3 + g("d") / T ** 8 + g("e") / T ** 9
    if form == 5:
        return g("a") / g("b") ** (1 + (1 - T / g("c")) ** g("d"))
    if form == 6:
        Tr = T / g("Tc")
        return g("a") * (1 - Tr) ** (((g("e") * Tr + g("d")) * Tr + g("c")) * Tr + g("b"))
    if form == 7:
        x1, x2 = g("c") / T, g("e") / T
        return g("a") + g("b") * (x1 / np.sinh(x1)) ** 2 + g("d") * (x2 / np.cosh(x2)) ** 2
    if form == 14:
        Td = np.minimum(T, g("Tc") - 1e-150)
        t = 1.0 - Td / g("Tc")
        a, b, cc, d = g("a"), g("b"), g("c"), g("d")
        return a * a / (t + 1e-150) + b - t * (2 * a * cc + t * (a * d + t * (cc * cc / 3 + t * (0.5 * cc * d + 0.2 * d * d * t))))
    raise FitError(f"unknown NSRDS form {form}")


NSRDS_KEYS = {0: "abcdef", 1: "abcde", 2: "abcd", 3: "abcd", 4: "abcde", 5: "abcd",
              6: ["Tc", "a", "b", "c", "d", "e"], 7: "abcde", 14: ["Tc", "a", "b", "c", "d"]}
NSRDS_FORMS = tuple(NSRDS_KEYS)


def _nsrds_pack(form, vec, Tc=None):
    keys = list(NSRDS_KEYS[form])
    d = {}
    if "Tc" in keys:
        d["Tc"] = float(Tc)
        keys.remove("Tc")
    for k, v in zip(keys, vec):
        d[k] = float(v)
    return d


def _nsrds_result(form, vecs, T, y, tol, Tc=None, floor=FLOOR):
    """Round candidate parameter vectors, evaluate dense error, return the best."""
    Td, yd = dense_xy(T, y)
    best = None
    for v in vecs:
        if v is None or not np.all(np.isfinite(v)):
            continue
        d = _nsrds_pack(form, r9(np.asarray(v, float)), Tc)
        with np.errstate(all="ignore"):
            f = eval_nsrds(form, d, Td)
        mx, rms = rel_err(f, yd, floor)
        if not np.isfinite(mx):
            continue
        cur = result(d, mx, rms, tol)
        if best is None or mx < best["max_rel_err"]:
            best = cur
    return best


def fit_nsrds(form, T, y, tol=DEFAULT_TOL, Tc=None, floor=FLOOR):
    """Fit NSRDS<form> to (T, y). Returns {"type": "NSRDS<form>", "coeffs": {...}, errors...}
    or None if no sensible fit could be produced (e.g. form 6 / 14 without Tc, or data at Tc)."""
    T = np.asarray(T, float)
    y = np.asarray(y, float)
    w = 1.0 / np.maximum(np.abs(y), floor * np.max(np.abs(y)))
    out = None
    with np.errstate(all='ignore'), warnings.catch_warnings():
        warnings.simplefilter('ignore')
        if form == 0:
            r = fit_poly(T, y, tol, nco=6, floor=floor)
            c = r["coeffs"]
            out = result(dict(zip("abcdef", c)), r["max_rel_err"], r["rms_rel_err"], tol)
        elif form == 1:
            if np.any(y <= 0):
                return None
            t = np.log(y)
            cands = []
            for e in np.arange(-2.0, 6.01, 0.25):
                if e == 0:
                    continue
                c = _lin_cols_solve([np.ones_like(T), 1 / T, np.log(T), T ** e], t, np.ones_like(T))
                r = np.max(np.abs(c[0] + c[1] / T + c[2] * np.log(T) + c[3] * T ** e - t))
                cands.append((r, np.append(c, e)))
            cands.sort(key=lambda z: z[0])
            vecs = [x for _, x in cands[:3]]
            fun = lambda q: q[0] + q[1] / T + q[2] * np.log(T) + q[3] * T ** q[4] - t     # noqa: E731
            vecs = _refine(fun, vecs, T)
            out = _nsrds_result(1, vecs, T, y, tol, floor=floor)
        elif form == 2:
            cands = []
            for b in np.arange(-1.0, 3.01, 0.1):
                A = [T ** b, -y / T, -y / T ** 2]
                c = _lin_cols_solve(A, y, w)
                q = np.array([c[0], b, c[1], c[2]])
                f = q[0] * T ** q[1] / (1 + q[2] / T + q[3] / T ** 2)
                r = np.max(np.abs(f / y - 1)) if np.all(np.isfinite(f)) else np.inf
                cands.append((r, q))
            cands.sort(key=lambda z: z[0])
            vecs = [x for _, x in cands[:3]]
            fun = lambda q: (q[0] * T ** q[1] / (1 + q[2] / T + q[3] / T ** 2) - y) * w    # noqa: E731
            vecs = _refine(fun, vecs, T)
            out = _nsrds_result(2, vecs, T, y, tol, floor=floor)
        elif form == 3:
            cands = []
            for d in (0.25, 0.5, 1.0, 1.5, 2.0, 3.0):
                for cc in np.geomspace(1e-3, 1e5, 60) * (T.mean() ** d / 100.0):
                    c = _lin_cols_solve([np.ones_like(T), np.exp(-cc / T ** d)], y, w)
                    f = c[0] + c[1] * np.exp(-cc / T ** d)
                    cands.append((np.max(np.abs(f - y) * w), np.array([c[0], c[1], cc, d])))
            cands.sort(key=lambda z: z[0])
            vecs = [x for _, x in cands[:3]]
            fun = lambda q: (q[0] + q[1] * np.exp(-q[2] / T ** q[3]) - y) * w              # noqa: E731
            vecs = _refine(fun, vecs, T)
            out = _nsrds_result(3, vecs, T, y, tol, floor=floor)
        elif form == 4:
            c = _lin_cols_solve([np.ones_like(T), 1 / T, 1 / T ** 3, 1 / T ** 8, 1 / T ** 9], y, w)
            out = _nsrds_result(4, [c], T, y, tol, floor=floor)
        elif form == 5:
            if Tc is None:
                Tc = T.max() * 1.02
            if np.any(y <= 0) or T.max() >= Tc:
                return None
            t = np.log(y)
            s = 1 - T / Tc
            cands = []
            for d in np.geomspace(0.003, 3.0, 90):
                c = _lin_cols_solve([np.ones_like(T), s ** d], t, np.ones_like(T))
                r = np.max(np.abs(c[0] + c[1] * s ** d - t))
                # c0 = ln a - ln b ; c1 = -ln b
                lnb = -c[1]
                try:
                    a = math.exp(c[0] + lnb)
                    b = math.exp(lnb)
                except OverflowError:
                    continue
                cands.append((r, np.array([a, b, Tc, d])))
            cands.sort(key=lambda z: z[0])
            vecs = [x for _, x in cands[:3]]
            fun = lambda q: (np.log(q[0]) - (1 + np.maximum(1 - T / q[2], 1e-12) ** q[3]) * np.log(q[1])) - t   # noqa: E731
            vecs = _refine(fun, vecs, T, lo=[1e-30, 1e-30, T.max() * 1.0000001, 0.001],
                           hi=[np.inf, np.inf, np.inf, 10.0])
            out = _nsrds_result(5, vecs, T, y, tol, floor=floor)
        elif form == 6:
            if Tc is None or np.any(y <= 0) or T.max() >= Tc:
                return None
            Tr = T / Tc
            lg = np.log(1 - Tr)
            t = np.log(y)
            c = _lin_cols_solve([np.ones_like(T), lg, lg * Tr, lg * Tr ** 2, lg * Tr ** 3], t, np.ones_like(T))
            v = [math.exp(c[0]), c[1], c[2], c[3], c[4]]
            fun = lambda q: np.log(q[0]) + (((q[4] * Tr + q[3]) * Tr + q[2]) * Tr + q[1]) * lg - t   # noqa: E731
            vecs = _refine(fun, [np.array(v)], T)
            out = _nsrds_result(6, vecs, T, y, tol, Tc=Tc, floor=floor)
        elif form == 7:
            cands = []
            Tm = T.mean()
            for cc in np.geomspace(0.2 * Tm, 20 * Tm, 24):
                for ee in np.geomspace(0.2 * Tm, 20 * Tm, 24):
                    x1, x2 = cc / T, ee / T
                    c = _lin_cols_solve([np.ones_like(T), (x1 / np.sinh(x1)) ** 2, (x2 / np.cosh(x2)) ** 2], y, w)
                    f = c[0] + c[1] * (x1 / np.sinh(x1)) ** 2 + c[2] * (x2 / np.cosh(x2)) ** 2
                    cands.append((np.max(np.abs(f - y) * w), np.array([c[0], c[1], cc, c[2], ee])))
            cands.sort(key=lambda z: z[0])
            vecs = [x for _, x in cands[:3]]
            fun = lambda q: (eval_nsrds(7, _nsrds_pack(7, q), T) - y) * w                  # noqa: E731
            vecs = _refine(fun, vecs, T)
            out = _nsrds_result(7, vecs, T, y, tol, floor=floor)
        elif form == 14:
            if Tc is None or T.max() >= Tc:
                return None
            cands = []
            t = 1 - T / Tc
            fun = lambda q: (eval_nsrds(14, _nsrds_pack(14, q, Tc), T) - y) * w         # noqa: E731
            for a0 in np.geomspace(1e-3, 1e3, 7) * math.sqrt(abs(y).mean() * t.mean()):
                for b0 in (y.mean(), 0.0):
                    x0 = np.array([a0, b0, 0.0, 0.0])
                    cands += _refine(fun, [x0], T)
            out = _nsrds_result(14, cands, T, y, tol, Tc=Tc, floor=floor)
        else:
            raise FitError(f"unknown NSRDS form {form}; known: {', '.join(map(str, NSRDS_FORMS))}")
    if out is None:
        return None
    out = dict(out)
    out["type"] = f"NSRDS{form}"
    return out


# ----------------------------------------------------------------------------- Antoine
def _antoine_eval(c, T):
    return np.exp(c[0] + c[1] / (c[2] + T))


def _antoine_ext_eval(c, T):
    return np.exp(c[0] + c[1] / (c[2] + T) + c[3] * np.log(T) + c[4] * T ** c[5])


def _fit_antoine_window(T, p):
    t = np.log(p)
    Tmin = T.min()

    def lin(C):
        c = _lin_cols_solve([np.ones_like(T), 1.0 / (C + T)], t, np.ones_like(T))
        return c, np.max(np.abs(c[0] + c[1] / (C + T) - t))
    lo = -Tmin + 0.5
    grid = np.concatenate([lo + np.geomspace(1e-2, 400, 120), np.linspace(-100, 0, 40)])
    grid = grid[grid > lo]
    vals = [lin(C)[1] for C in grid]
    C0 = grid[int(np.argmin(vals))]
    i = int(np.argmin(vals))
    a, b = grid[max(i - 1, 0)], grid[min(i + 1, len(grid) - 1)]
    a = max(a, lo)
    if b > a:
        Cx, fx = _golden(lambda C: lin(C)[1], a, b)
        C = Cx if fx < min(vals) else C0
    else:
        C = C0
    c, _ = lin(C)
    return np.array([c[0], c[1], C])


def _fit_antoine_ext_window(T, p):
    t = np.log(p)
    Tmin = T.min()
    base = _fit_antoine_window(T, p)
    best = None
    with np.errstate(all='ignore'):
        for F in (1.0, 2.0, 3.0, 4.0, 6.0):
            for C in (base[2], base[2] + 20, -30.0, -5.0):
                if C + Tmin <= 0:
                    continue
                c = _lin_cols_solve([np.ones_like(T), 1 / (C + T), np.log(T), T ** F], t, np.ones_like(T))
                x = np.array([c[0], c[1], C, c[2], c[3], F])
                r = np.max(np.abs(np.log(_antoine_ext_eval(x, T)) - t))
                if best is None or r < best[0]:
                    best = (r, x)

    def fun(q):
        return q[0] + q[1] / (q[2] + T) + q[3] * np.log(T) + q[4] * T ** q[5] - t
    x0 = best[1]
    sc = np.maximum(np.abs(x0), 1e-12)
    lo = np.full(6, -np.inf)
    hi = np.full(6, np.inf)
    lo[2] = -Tmin + 0.5
    lo[5], hi[5] = -3.0, 12.0
    x0 = np.clip(x0, lo + 1e-6, hi - 1e-6)
    out = [best[1]]
    s = _lsq(fun, x0, lo=lo, hi=hi, x_scale=sc, max_nfev=400)
    if s is not None:
        out.append(s)
        mm = _minimax(fun, s, lo=lo, hi=hi, x_scale=sc)
        if mm is not None:
            out.append(mm)
    return out


def fit_antoine(T, p, tol=DEFAULT_TOL, extended=False, Tcenter=None, min_width=20.0):
    """Widest T window (centred on Tcenter, default mid-range) whose Antoine / AntoineExtended
    fit of the saturation pressure meets tol (relative error of p).
    ln p [Pa] = A + B/(C+T) [+ D ln T + E T^F]. Returns dict with coeffs {A..}, T_range, errors.
    If no window meets tol the narrowest is returned."""
    T = np.asarray(T, float)
    p = np.asarray(p, float)
    m = np.isfinite(T) & np.isfinite(p) & (p > 0)
    T, p = T[m], p[m]
    if len(T) < 8:
        raise FitError("Antoine needs at least 8 points with p > 0")
    full = T.max() - T.min()
    if Tcenter is None or not (T.min() < Tcenter < T.max()):
        Tcenter = 0.5 * (T.min() + T.max())
    widths = [full] + [full * f for f in (0.8, 0.65, 0.5, 0.4, 0.3, 0.22, 0.16, 0.11, 0.08, 0.05)]
    widths = [w for w in widths if w >= min_width] or [full]
    best = None
    for wdt in widths:
        lo, hi = Tcenter - wdt / 2, Tcenter + wdt / 2
        if lo < T.min():
            hi += T.min() - lo
            lo = T.min()
        if hi > T.max():
            lo -= hi - T.max()
            hi = T.max()
        lo = max(lo, T.min())
        sel = (T >= lo) & (T <= hi)
        if sel.sum() < 8:
            continue
        Tw, pw = T[sel], p[sel]
        Td, pd = dense_xy(Tw, np.log(pw))
        pd = np.exp(pd)
        if extended:
            vecs = _fit_antoine_ext_window(Tw, pw)
            cur = None
            for x in vecs:
                x = r9(x)
                if x[2] + Tw.min() <= 0:
                    continue
                with np.errstate(all="ignore"):
                    f = _antoine_ext_eval(x, Td)
                mx, rms = rel_err(f, pd, 1e-9)
                if np.isfinite(mx) and (cur is None or mx < cur[0]):
                    cur = (mx, rms, x)
            if cur is None:
                continue
            mx, rms, x = cur
            co = dict(zip("ABCDEF", map(float, x)))
        else:
            x = r9(_fit_antoine_window(Tw, pw))
            with np.errstate(all="ignore"):
                f = _antoine_eval(x, Td)
            mx, rms = rel_err(f, pd, 1e-9)
            co = dict(zip("ABC", map(float, x)))
        cur = result(co, mx, rms, tol, T_range=[float(Tw.min()), float(Tw.max())])
        best = cur
        if mx <= tol:
            return cur
    return best


def tsat_table(p, T, tol=1e-3, nmax=400):
    """Function1 table [[p, Tsat]] with geometric p spacing, linear interpolation error <= tol on T."""
    p = np.asarray(p, float)
    T = np.asarray(T, float)
    m = np.isfinite(p) & np.isfinite(T) & (p > 0)
    p, T = p[m], T[m]
    if len(p) < 2:
        raise FitError("a Tsat(p) table needs at least 2 points with p > 0")
    o = np.argsort(p)
    p, T = p[o], T[o]
    lp = np.log(p)
    pd = np.exp(np.linspace(lp[0], lp[-1], 4000))
    Td = np.interp(np.log(pd), lp, T)
    for n in (24, 48, 96, 192, nmax):
        pn = np.exp(np.linspace(lp[0], lp[-1], n))
        Tn = np.interp(np.log(pn), lp, T)
        fit_ = np.interp(pd, pn, Tn)
        mx, rms = rel_err(fit_, Td, 1e-3)
        if mx <= tol:
            break
    return {"values": [[float(r9(a)), float(r9(b))] for a, b in zip(pn, Tn)],
            "max_rel_err": float(mx), "rms_rel_err": float(rms), "meets_tolerance": bool(mx <= tol)}


# ----------------------------------------------------------------------------- 1-D tables
def _check_window(lo, hi, op_lo, op_hi, cell, margin_cells, what, fatal_at_high):
    """v13 tables do not clamp. Refuse a table that does not reach margin_cells cells beyond the
    operating window on both sides."""
    if op_lo is None or op_hi is None:
        return
    if op_lo > op_hi:
        raise FitError(f"{what}: the operating window {op_lo:g} .. {op_hi:g} is reversed")
    need_lo = op_lo - margin_cells * cell
    need_hi = op_hi + margin_cells * cell
    rule = ("OpenFOAM v13 stops with a fatal error at or above the table's high value"
            if fatal_at_high else "OpenFOAM v13 stops with a fatal error outside the table")
    if lo > need_lo + 1e-12 * max(abs(need_lo), 1.0) or hi < need_hi - 1e-12 * max(abs(need_hi), 1.0) \
            or (fatal_at_high and hi <= op_hi):
        raise FitError(
            f"{what}: the data cover {lo:g} .. {hi:g} but the operating window {op_lo:g} .. {op_hi:g} "
            f"needs {need_lo:g} .. {need_hi:g} ({margin_cells} table cell margin); {rule} "
            f"(it does not clamp). Supply data over a wider range or narrow the operating window.")


def resample_table1(T, y, tol=DEFAULT_TOL, nmin=16, nmax=512, strict=0.2, floor=FLOOR,
                    operating=None, margin_cells=1):
    """[[T, v], ...] uniform T; n doubled until linear interpolation error <= strict*tol.

    operating=(Tlo, Thi): refuse unless the table reaches margin_cells cells beyond it."""
    T = np.asarray(T, float)
    y = np.asarray(y, float)
    Td, yd = dense_xy(T, y, 8)
    n = nmin
    while True:
        Tn = np.linspace(T[0], T[-1], n)
        yn = np.interp(Tn, T, y)
        mx, rms = rel_err(np.interp(Td, Tn, yn), yd, floor)
        if mx <= strict * tol or n >= nmax or n >= 2 * len(T):
            break
        n *= 2
    if operating is not None:
        cell = (T[-1] - T[0]) / (n - 1)
        _check_window(float(T[0]), float(T[-1]), operating[0], operating[1], cell, margin_cells,
                      "table", False)
    return {"values": [[float(r9(a)), float(f"{b:.7g}")] for a, b in zip(Tn, yn)],
            "max_rel_err": float(mx), "rms_rel_err": float(rms), "meets_tolerance": bool(mx <= tol)}


# ----------------------------------------------------------------------------- 2-D tables
def bilinear(P_axis, T_axis, Z):
    """Bilinear interpolant f(p, T) on a rectilinear grid, NaN outside (numpy stand-in for
    scipy RegularGridInterpolator). A single-point axis is held constant."""
    P = np.asarray(P_axis, float)
    Ta = np.asarray(T_axis, float)
    Z = np.asarray(Z, float).reshape(len(P), len(Ta))

    def _idx(ax, x):
        if len(ax) == 1:
            return np.zeros(x.shape, int), np.zeros(x.shape), np.abs(x - ax[0]) > 1e-9 * max(abs(ax[0]), 1.0)
        i = np.clip(np.searchsorted(ax, x, side='right') - 1, 0, len(ax) - 2)
        u = (x - ax[i]) / (ax[i + 1] - ax[i])
        return i, u, (x < ax[0]) | (x > ax[-1])

    def f(p, T):
        p, T = np.broadcast_arrays(np.asarray(p, float), np.asarray(T, float))
        i, u, op = _idx(P, p)
        j, v, ot = _idx(Ta, T)
        i1 = np.minimum(i + 1, len(P) - 1)
        j1 = np.minimum(j + 1, len(Ta) - 1)
        with np.errstate(invalid='ignore'):
            z = ((1 - u) * (1 - v) * Z[i, j] + u * (1 - v) * Z[i1, j]
                 + (1 - u) * v * Z[i, j1] + u * v * Z[i1, j1])
        return np.where(op | ot, np.nan, z)
    return f


def resample_table2(f2, box, tol=DEFAULT_TOL, strict=0.4, start=(9, 33), cap=(33, 129), floor=FLOOR,
                    force=None, operating=None, margin_cells=1):
    """UniformTable2 values on a uniform linear p x T grid from callable f2(P, T) -> array.

    box = (plo, phi, Tlo, Thi). Rows m = n_p along p, columns n = n_T along T. n_p, n_T are doubled
    until the bilinear table reproduces a 4x finer check grid within strict*tol (or cap). Returns
    None if any table node is not finite. operating=(plo, phi, Tlo, Thi): refuse unless the table
    reaches margin_cells cells beyond it on both axes (v13 is fatal at or above ``high``)."""
    plo, phi, Tlo, Thi = box
    if not (phi > plo and Thi > Tlo):
        raise FitError("table2: the (p, T) box needs high > low on both axes")
    npn, ntn = start
    pc = np.linspace(plo, phi, 4 * (cap[0] - 1) + 1)
    Tc = np.linspace(Tlo, Thi, 4 * (cap[1] - 1) + 1)
    PC, TC = np.meshgrid(pc, Tc, indexing="ij")
    truth = f2(PC, TC)
    if not np.all(np.isfinite(truth)):
        return None
    prev = None
    if force is not None:
        npn, ntn = force
    while True:
        pn = np.linspace(plo, phi, npn)
        Tn = np.linspace(Tlo, Thi, ntn)
        PN, TN = np.meshgrid(pn, Tn, indexing="ij")
        vals = f2(PN, TN)
        if not np.all(np.isfinite(vals)):
            return None
        fit_ = bilinear(pn, Tn, vals)(PC, TC)
        mx, rms = rel_err(fit_, truth, floor)
        if force is not None or mx <= strict * tol or (npn >= cap[0] and ntn >= cap[1]):
            break
        if prev is not None and mx > 0.75 * prev:        # plateau: the stored grid itself limits the error
            break
        prev = mx
        npn = min(2 * npn - 1, cap[0])
        ntn = min(2 * ntn - 1, cap[1])
    if operating is not None:
        _check_window(plo, phi, operating[0], operating[1], (phi - plo) / (npn - 1), margin_cells,
                      "table2 pressure axis", True)
        _check_window(Tlo, Thi, operating[2], operating[3], (Thi - Tlo) / (ntn - 1), margin_cells,
                      "table2 temperature axis", True)
    return {"low": [float(r9(plo)), float(r9(Tlo))], "high": [float(r9(phi)), float(r9(Thi))],
            "m": int(npn), "n": int(ntn),
            "values": [[float(f"{v:.7g}") for v in row] for row in vals],
            "max_rel_err": float(mx), "rms_rel_err": float(rms), "meets_tolerance": bool(mx <= tol)}


# ----------------------------------------------------------------------------- EoS forms
def fit_rpolynomial(P, T, rho, tol=DEFAULT_TOL):
    """1/rho = C0 + C1 T + C2 T^2 - C3 p - C4 p T over a (p, T) box. P, T are axes, rho (np, nT).
    A single pressure gives C3 = C4 = 0."""
    P = np.atleast_1d(np.asarray(P, float))
    T = np.asarray(T, float)
    PP, TT = np.meshgrid(P, T, indexing="ij")
    v = 1.0 / np.asarray(rho, float).reshape(PP.shape)
    cols = [np.ones(PP.size), TT.ravel(), TT.ravel() ** 2, -PP.ravel(), -(PP * TT).ravel()]
    if len(P) < 2 or np.ptp(P) == 0:
        cols = cols[:3]
    c = _lin_cols_solve(cols, v.ravel(), 1.0 / v.ravel())
    c = np.pad(c, (0, 5 - len(c)))
    return _eval_rpoly_result(c, P, T, np.asarray(rho, float).reshape(PP.shape), tol)


def eval_rpoly(c, p, T):
    return 1.0 / (c[0] + c[1] * T + c[2] * T ** 2 - c[3] * p - c[4] * p * T)


def _eval_rpoly_result(c, P, T, rho, tol):
    c = r9(c)
    Pd, Td = dense_grid(P, 3), dense_grid(T, 3)
    f = bilinear(P, T, rho)
    PP, TT = np.meshgrid(Pd, Td, indexing="ij")
    truth = f(PP, TT)
    fit_ = eval_rpoly(c, PP, TT)
    mx, rms = rel_err(fit_, truth)
    return result(c, mx, rms, tol)


def fit_perfectfluid(P, T, rho, tol=DEFAULT_TOL):
    """rho = rho0 + p/(R T). Returns None if the fitted slope is not positive."""
    P = np.asarray(P, float)
    T = np.asarray(T, float)
    PP, TT = np.meshgrid(P, T, indexing="ij")
    r = np.asarray(rho, float).ravel()
    c = _lin_cols_solve([np.ones(PP.size), (PP / TT).ravel()], r, 1.0 / r)
    if c[1] <= 0:
        return None
    rho0, R = c[0], 1.0 / c[1]
    rho0, R = r9([rho0, R])
    Pd, Td = dense_grid(P, 3), dense_grid(T, 3)
    PD, TD = np.meshgrid(Pd, Td, indexing="ij")
    truth = bilinear(P, T, rho)(PD, TD)
    fit_ = rho0 + PD / (R * TD)
    mx, rms = rel_err(fit_, truth)
    return result({"R": float(R), "rho0": float(rho0)}, mx, rms, tol)


def fit_adiabatic(P, rho_p, p0, rho0, tol=DEFAULT_TOL):
    """rho = rho0 ((p + B)/(p0 + B))^(1/gamma) on one isotherm."""
    P = np.asarray(P, float)
    rho_p = np.asarray(rho_p, float)
    Pd, rd = dense_xy(P, rho_p, 8)
    lr = np.log(rho_p / rho0)

    def res(q):
        g, B = q
        return np.log((P + B) / (p0 + B)) / g - lr
    best, best_cost = None, np.inf
    for g0 in (1.1, 1.4, 3.0, 7.0, 12.0):
        for B0 in (0.0, 1e5, 1e7, 1e8, 3e8, 1e9):
            x = _lsq(res, [g0, B0], lo=[1.0, 0.0], hi=[60.0, 1e12], x_scale=[1.0, max(B0, 1e5)], max_nfev=200)
            if x is None:
                continue
            with np.errstate(all='ignore'):
                rr = res(x)
            cost = float(rr @ rr) if _finite(rr) else np.inf
            if cost < best_cost:
                best, best_cost = x, cost
    if best is None:
        raise FitError("adiabaticPerfectFluid: no fit found for these data")
    g, B = r9(best)
    with np.errstate(all="ignore"):
        fit_ = rho0 * ((Pd + B) / (p0 + B)) ** (1.0 / g)
    mx, rms = rel_err(fit_, rd)
    return result({"p0": float(p0), "rho0": float(rho0), "gamma": float(g), "B": float(B)}, mx, rms, tol)


def fit_boussinesq(T, rho, T0, rho0, tol=DEFAULT_TOL):
    T = np.asarray(T, float)
    Td, rd = dense_xy(T, rho)
    d = T - T0
    r = np.asarray(rho) / rho0 - 1.0
    beta = -np.sum(d * r) / np.sum(d * d) if np.sum(d * d) > 0 else 0.0
    beta = float(r9(beta))
    fit_ = rho0 * (1 - beta * (Td - T0))
    mx, rms = rel_err(fit_, rd)
    return result({"rho0": float(rho0), "T0": float(T0), "beta": beta}, mx, rms, tol)


def fit_const(T, y, tol=DEFAULT_TOL, floor=FLOOR):
    """Constant minimising the maximum relative error (positive data)."""
    y = np.asarray(y, float)
    lo, hi = float(np.min(y)), float(np.max(y))
    c = 2 * lo * hi / (lo + hi) if lo > 0 and hi > 0 else 0.5 * (lo + hi)
    c = float(r9(c))
    Td, yd = dense_xy(T, y)
    mx, rms = rel_err(np.full_like(yd, c), yd, floor)
    return result([c], mx, rms, tol)


# ----------------------------------------------------------------------------- janaf
def fit_janaf(Tlow, Thigh, R, cp0f, h0f, s0f, tol=DEFAULT_TOL, Tcommon=None, n=120):
    """NASA 7-coefficient janaf from ideal-gas functions cp0f(T), h0f(T), s0f(T) [J/kg/K, J/kg, J/kg/K].
    R = specific gas constant J/kg/K. Continuity of cp, h, s at Tcommon is built in.
    Returns coefficient lists lowCpCoeffs / highCpCoeffs (7 each) and errors."""
    if not Thigh > Tlow:
        raise FitError("janaf needs Thigh > Tlow")
    if Tcommon is None:
        Tcommon = 1000.0 if (Tlow < 1000.0 < Thigh) else 0.5 * (Tlow + Thigh)
    if not (Tlow < Tcommon <= Thigh):
        raise FitError("janaf needs Tlow < Tcommon <= Thigh (OpenFOAM v13 janafThermo refuses it otherwise)")
    # ----- high range
    Th = np.linspace(Tcommon, Thigh, n)
    cph = cp0f(Th) / R
    Ph = Polynomial.fit(Th, cph, 4, w=1.0 / np.abs(cph))
    ch = Ph.convert().coef
    cH = np.pad(ch, (0, 5 - len(ch)))
    # ----- low range, cp continuous at Tcommon: p_low = c0 + (T - Tc) q(T), q cubic
    Tl = np.linspace(Tlow, Tcommon, n)
    cpl = cp0f(Tl) / R
    c0 = float(polyval(cH, np.array([Tcommon]))[0])
    d = Tl - Tcommon
    m = np.abs(d) > 1e-9
    q = Polynomial.fit(Tl[m], ((cpl - c0)[m]) / d[m], 3, w=np.abs(d[m]) / cpl[m]).convert().coef
    q = np.pad(q, (0, 4 - len(q)))
    pl = Polynomial([-Tcommon, 1.0]) * Polynomial(q) + Polynomial([c0])
    cL = np.pad(pl.coef, (0, 5 - len(pl.coef)))

    def int_cp(c, T):          # ha/R without constant
        return sum(c[i] * T ** (i + 1) / (i + 1) for i in range(5))

    def int_cp_T(c, T):        # s/R without constant
        return c[0] * np.log(T) + sum(c[i] * T ** i / i for i in range(1, 5))
    a5H = float(np.mean(h0f(Th) / R - int_cp(cH, Th)))
    a6H = float(np.mean(s0f(Th) / R - int_cp_T(cH, Th)))
    a5L = float(a5H + int_cp(cH, Tcommon) - int_cp(cL, Tcommon))
    a6L = float(a6H + int_cp_T(cH, Tcommon) - int_cp_T(cL, Tcommon))
    low = r9(np.append(cL, [a5L, a6L]))
    high = r9(np.append(cH, [a5H, a6H]))

    def ev(c, T):
        cp = polyval(c[:5], T)
        h = int_cp(c, T) + c[5]
        s = int_cp_T(c, T) + c[6]
        return cp, h, s
    cpmax = 0.0
    cprms = []
    hmax = smax = 0.0
    span_h = abs(h0f(np.array([Thigh]))[0] - h0f(np.array([Tlow]))[0]) / R
    for c, a, b in ((low, Tlow, Tcommon), (high, Tcommon, Thigh)):
        T = np.linspace(a, b, DENSE * n)
        cp, h, s = ev(c, T)
        e, r = rel_err(cp, cp0f(T) / R, 1e-9)
        cpmax = max(cpmax, e)
        cprms.append(r)
        hmax = max(hmax, float(np.max(np.abs(h - h0f(T) / R))) / max(span_h, 1e-30))
        smax = max(smax, float(np.max(np.abs(s - s0f(T) / R))) / max(np.max(np.abs(s0f(T) / R)), 1e-30))
    Tc_ = np.array([Tcommon])
    cl, hl, sl = ev(low, Tc_)
    chh, hh, sh = ev(high, Tc_)
    cont = {"cp": float(abs(cl[0] - chh[0]) / abs(chh[0])), "h_K": float(abs(hl[0] - hh[0])),
            "s": float(abs(sl[0] - sh[0]))}
    return result({"Tlow": float(Tlow), "Thigh": float(Thigh), "Tcommon": float(Tcommon),
                   "lowCpCoeffs": [float(x) for x in low], "highCpCoeffs": [float(x) for x in high]},
                  cpmax, float(np.sqrt(np.mean(np.square(cprms)))), tol,
                  h_err_vs_span=float(hmax), s_err_vs_max=float(smax), continuity=cont)


def eval_janaf(co, T):
    """cp [J/kg/K] / R from janaf coefficients (multiply by R for J/kg/K)."""
    T = np.asarray(T, float)
    c = np.where(T < co["Tcommon"], 0, 1)
    out = np.empty_like(T)
    for i, ccf in enumerate((co["lowCpCoeffs"], co["highCpCoeffs"])):
        m = c == i
        out[m] = polyval(ccf[:5], T[m])
    return out


def _cumtrapz(y, x):
    out = np.zeros_like(x)
    out[1:] = np.cumsum(0.5 * (y[1:] + y[:-1]) * np.diff(x))
    return out


def fit_janaf_data(T, cp, W=None, R=None, h=None, s=None, tol=DEFAULT_TOL, Tlow=None, Thigh=None,
                   Tcommon=None, hf=0.0, sf=0.0):
    """janaf from data arrays: cp(T) [J/kg/K] and, when known, h(T) [J/kg] and s(T) [J/kg/K].

    W = molar mass kg/kmol (or R = specific gas constant J/kg/K). Without h / s they are integrated
    from cp with h(Tstd) = hf and s(Tstd) = sf (Tstd = 298.15 K, or the first T when outside)."""
    T = np.asarray(T, float)
    cp = np.asarray(cp, float)
    if R is None:
        if not W or W <= 0:
            raise FitError("janaf needs the molar mass W (kg/kmol) or the gas constant R (J/kg/K)")
        R = UNIVERSAL_R / W
    Tref = TSTD if T[0] <= TSTD <= T[-1] else T[0]
    if h is None:
        hh = _cumtrapz(cp, T)
        h = hh - np.interp(Tref, T, hh) + hf
    if s is None:
        ss = _cumtrapz(cp / T, T)
        s = ss - np.interp(Tref, T, ss) + sf
    h = np.asarray(h, float)
    s = np.asarray(s, float)
    lo = float(T[0]) if Tlow is None else float(Tlow)
    hi = float(T[-1]) if Thigh is None else float(Thigh)
    if lo < T[0] or hi > T[-1]:
        raise FitError(f"janaf: Tlow..Thigh {lo:g} .. {hi:g} lies outside the data {T[0]:g} .. {T[-1]:g}")
    r = fit_janaf(lo, hi, R, lambda t: np.interp(t, T, cp), lambda t: np.interp(t, T, h),
                  lambda t: np.interp(t, T, s), tol, Tcommon=Tcommon)
    r["R"] = float(R)
    return r


# ----------------------------------------------------------------------------- front end
FORMS = ('polynomial', 'logPolynomial', 'Andrade', 'sutherland', 'const', 'Boussinesq',
         *(f'NSRDS{k}' for k in NSRDS_FORMS), 'Antoine', 'AntoineExtended', 'TsatTable',
         'janaf', 'table', 'rPolynomial', 'perfectFluid', 'table2')

GRID_FORMS = ('rPolynomial', 'perfectFluid', 'table2')

#: Forms that make sense for a property (the dialog's choices).
PROPERTY_FORMS = {
    'rho': ('polynomial', 'rPolynomial', 'Boussinesq', 'const', 'table', 'perfectFluid', 'table2', 'NSRDS5'),
    'Cp': ('polynomial', 'janaf', 'table', 'const', 'table2', 'NSRDS0', 'NSRDS7', 'NSRDS14'),
    'Cv': ('polynomial', 'table', 'const', 'table2'),
    'mu': ('polynomial', 'logPolynomial', 'Andrade', 'sutherland', 'table', 'const', 'table2',
           'NSRDS1', 'NSRDS2'),
    'kappa': ('polynomial', 'logPolynomial', 'Andrade', 'table', 'const', 'table2', 'NSRDS0', 'NSRDS2'),
    'pSat': ('Antoine', 'AntoineExtended', 'NSRDS1', 'table'),
    'TSat': ('TsatTable',),
    'hl': ('NSRDS6', 'table'),
    'sigma': ('NSRDS6', 'table', 'const'),
    'B': ('NSRDS4', 'table'),
}

#: Minimum number of points per form (fewer is refused).
_MIN_POINTS = {'polynomial': 2, 'logPolynomial': 2, 'Andrade': 6, 'sutherland': 3, 'const': 1,
               'Boussinesq': 2, 'Antoine': 8, 'AntoineExtended': 8, 'TsatTable': 2, 'janaf': 6,
               'table': 2, 'rPolynomial': 3, 'NSRDS0': 2, 'NSRDS1': 6, 'NSRDS2': 5, 'NSRDS3': 5,
               'NSRDS4': 6, 'NSRDS5': 5, 'NSRDS6': 6, 'NSRDS7': 6, 'NSRDS14': 5}

_POSITIVE = {'logPolynomial', 'Andrade', 'sutherland', 'Antoine', 'AntoineExtended', 'NSRDS1',
             'NSRDS5', 'NSRDS6', 'rPolynomial', 'TsatTable', 'janaf'}


@dataclass
class FitResult:
    """One fit. ``coeffs`` / ``values`` are in the order the v13 dictionary takes them."""
    form: str
    coeffs: object = None
    values: list | None = None
    max_rel_err: float = math.inf
    rms_rel_err: float = math.inf
    meets_tolerance: bool = False
    tolerance: float = DEFAULT_TOL
    T_range: tuple = (math.nan, math.nan)
    order: int | None = None
    extra: dict = field(default_factory=dict)

    def evaluate(self, T, p=None):
        """The fitted property at T (and p for rPolynomial / perfectFluid / table2), as OpenFOAM
        evaluates it. For TsatTable the argument is the pressure and the result Tsat."""
        T = np.asarray(T, float)
        f, c = self.form, self.coeffs
        with np.errstate(all='ignore'):
            if f == 'polynomial':
                return polyval(c, T)
            if f == 'logPolynomial':
                return np.exp(polyval(c, np.log(T)))
            if f == 'Andrade':
                return np.exp(c[0] + c[1] * T + c[2] * T ** 2 + c[3] / (c[4] + T))
            if f == 'sutherland':
                return c['As'] * np.sqrt(T) / (1 + c['Ts'] / T)
            if f == 'const':
                return np.full_like(T, c[0])
            if f == 'Boussinesq':
                return c['rho0'] * (1 - c['beta'] * (T - c['T0']))
            if f.startswith('NSRDS'):
                return eval_nsrds(int(f[5:]), c, T)
            if f == 'Antoine':
                return _antoine_eval([c['A'], c['B'], c['C']], T)
            if f == 'AntoineExtended':
                return _antoine_ext_eval([c[k] for k in 'ABCDEF'], T)
            if f == 'janaf':
                return eval_janaf(c, T) * self.extra['R']
            if f == 'table':
                v = np.asarray(self.values, float)
                return np.interp(T, v[:, 0], v[:, 1], left=np.nan, right=np.nan)
            if f == 'TsatTable':
                v = np.asarray(self.values, float)
                return np.interp(T, v[:, 0], v[:, 1], left=np.nan, right=np.nan)
            if p is None:
                raise FitError(f"{f} needs the pressure to evaluate")
            if f == 'rPolynomial':
                return eval_rpoly(c, p, T)
            if f == 'perfectFluid':
                return c['rho0'] + np.asarray(p, float) / (c['R'] * T)
            if f == 'table2':
                lo, hi = self.extra['low'], self.extra['high']
                v = np.asarray(self.values, float)
                return bilinear(np.linspace(lo[0], hi[0], v.shape[0]), np.linspace(lo[1], hi[1], v.shape[1]),
                                v)(p, T)
        raise FitError(f"unknown form {f}")

    def to_dict(self) -> dict:
        d = {'form': self.form, 'max_rel_err': self.max_rel_err, 'rms_rel_err': self.rms_rel_err,
             'meets_tolerance': self.meets_tolerance, 'tolerance': self.tolerance,
             'T_range': [float(x) for x in self.T_range]}
        if self.coeffs is not None:
            d['coeffs'] = self.coeffs
        if self.values is not None:
            d['values'] = self.values
        if self.order is not None:
            d['order'] = self.order
        d.update(self.extra)
        return d


def _wrap(form, r, tol, T_range):
    if r is None:
        raise FitError(f"{form}: no sensible fit for these data (check the range, the sign of the "
                       f"values and, for NSRDS5/6/14, that every T is below Tc)")
    r = dict(r)
    extra = {k: v for k, v in r.items()
             if k not in ('coeffs', 'values', 'max_rel_err', 'rms_rel_err', 'meets_tolerance', 'order',
                          'T_range', 'type')}
    return FitResult(form=form, coeffs=r.get('coeffs'), values=r.get('values'),
                     max_rel_err=r['max_rel_err'], rms_rel_err=r['rms_rel_err'],
                     meets_tolerance=r['meets_tolerance'], tolerance=tol,
                     T_range=tuple(r.get('T_range', T_range)), order=r.get('order'), extra=extra)


def _check_tol(tol):
    try:
        tol = float(tol)
    except (TypeError, ValueError):
        raise FitError(f"tolerance {tol!r} is not a number") from None
    if not (0.0 < tol < 1.0):
        raise FitError(f"tolerance {tol:g} must lie between 0 and 1 (0.005 = 0.5 %)")
    return tol


def _prepare(form, T, y):
    """Validate and sort (T, y); raise FitError with a user message."""
    try:
        T = np.asarray(T, dtype=float)
        y = np.asarray(y, dtype=float)
    except (TypeError, ValueError):
        raise FitError("the data must be numbers") from None
    if T.ndim != 1 or y.ndim != 1:
        raise FitError("T and the values must be one-dimensional lists")
    if T.size != y.size:
        raise FitError(f"T has {T.size} points but the values have {y.size}")
    bad = ~(np.isfinite(T) & np.isfinite(y))
    if bad.any():
        raise FitError(f"{int(bad.sum())} point(s) are not finite numbers (NaN or inf); remove them")
    need = _MIN_POINTS.get(form, 2)
    if T.size < need:
        raise FitError(f"{form} needs at least {need} points; got {T.size}")
    o = np.argsort(T, kind='stable')
    T, y = T[o], y[o]
    if T.size > 1 and np.any(np.diff(T) == 0):
        dup = T[1:][np.diff(T) == 0][0]
        raise FitError(f"T = {dup:g} appears more than once; each temperature may appear only once")
    x_is_p = form == 'TsatTable'
    if np.any(T <= 0):
        raise FitError("pressures must be > 0 Pa" if x_is_p else "temperatures must be > 0 K (absolute)")
    if form in _POSITIVE and np.any(y <= 0):
        raise FitError(f"{form} needs every value > 0")
    if T.size > 1 and np.ptp(T) <= 0:
        raise FitError("the data need a range of T")
    return T, y


TSAT_TOL = 1e-3   # Tsat(p) table: tolerance on T (the library's)


def fit(form, T, y, tol=None, *, nco=MAX_POLY_COEFFS, min_order=0, floor=FLOOR, Tc=None,
        Tcenter=None, T0=None, rho0=None, W=None, R=None, h=None, s=None, Tcommon=None, hf=0.0, sf=0.0,
        p=None, operating=None, margin_cells=1) -> FitResult:
    """Fit one form to (T, y). See the module docstring. Raises FitError on bad input.

    Options by form: polynomial / logPolynomial nco (<= 8), min_order; NSRDS* Tc (required for 5's
    upper bound, 6 and 14), floor; Antoine* Tcenter; Boussinesq T0 (default mid-range), rho0
    (default y at T0); janaf W or R, optional h, s arrays, Tcommon, hf, sf; table operating,
    margin_cells; rPolynomial p (the single pressure of the data); TsatTable: T = pressure, y = Tsat.
    tol defaults to DEFAULT_TOL (0.5 %), TSAT_TOL (0.1 % on T) for TsatTable.
    """
    if form not in FORMS:
        raise FitError(f"unknown form {form!r}; known: {', '.join(FORMS)}")
    if tol is None:
        tol = TSAT_TOL if form == 'TsatTable' else DEFAULT_TOL
    tol = _check_tol(tol)
    if form in ('table2', 'perfectFluid'):
        raise FitError(f"{form} needs (p, T) data: use fit_grid")
    T, y = _prepare(form, T, y)
    Tr = (float(T[0]), float(T[-1]))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        if form == 'polynomial':
            if not (1 <= int(nco) <= MAX_POLY_COEFFS):
                raise FitError(f"polynomial: 1 to {MAX_POLY_COEFFS} coefficients; got {nco}")
            if not (0 <= int(min_order) < int(nco)):
                raise FitError(f"polynomial: min_order must be 0 .. {int(nco) - 1}")
            r = fit_poly(T, y, tol, nco=int(nco), floor=floor, min_order=int(min_order))
        elif form == 'logPolynomial':
            if not (1 <= int(nco) <= MAX_POLY_COEFFS):
                raise FitError(f"logPolynomial: 1 to {MAX_POLY_COEFFS} coefficients; got {nco}")
            r = fit_poly(T, y, tol, nco=int(nco), xform='log', yform='log', min_order=int(min_order))
        elif form == 'Andrade':
            r = fit_andrade(T, y, tol)
        elif form == 'sutherland':
            r = fit_sutherland(T, y, tol)
        elif form == 'const':
            r = fit_const(T, y, tol, floor)
        elif form == 'Boussinesq':
            T0 = 0.5 * (T[0] + T[-1]) if T0 is None else float(T0)
            rho0 = float(np.interp(T0, T, y)) if rho0 is None else float(rho0)
            if rho0 <= 0:
                raise FitError("Boussinesq needs rho0 > 0")
            r = fit_boussinesq(T, y, T0, rho0, tol)
        elif form.startswith('NSRDS'):
            k = int(form[5:])
            if k in (6, 14) and Tc is None:
                raise FitError(f"{form} needs the critical temperature Tc")
            if Tc is not None and k in (5, 6, 14) and T[-1] >= Tc:
                raise FitError(f"{form}: every T must be below Tc = {Tc:g} K; the data reach {T[-1]:g} K")
            r = fit_nsrds(k, T, y, tol, Tc=Tc, floor=floor)
        elif form in ('Antoine', 'AntoineExtended'):
            r = fit_antoine(T, y, tol, extended=form == 'AntoineExtended', Tcenter=Tcenter)
        elif form == 'TsatTable':
            r = tsat_table(T, y, tol)
            Tr = (float(np.min(y)), float(np.max(y)))
        elif form == 'janaf':
            r = fit_janaf_data(T, y, W=W, R=R, h=h, s=s, tol=tol, Tcommon=Tcommon, hf=hf, sf=sf)
        elif form == 'table':
            r = resample_table1(T, y, tol, floor=floor, operating=operating, margin_cells=margin_cells)
        elif form == 'rPolynomial':
            if p is None:
                raise FitError("rPolynomial from one isobar needs its pressure p; for (p, T) data use fit_grid")
            r = fit_rpolynomial([float(p)], T, y[None, :], tol)
    return _wrap(form, r, tol, Tr)


def fit_grid(form, P, T, Z, tol=DEFAULT_TOL, *, operating=None, margin_cells=1, floor=FLOOR) -> FitResult:
    """Fit a (p, T) form to grid data Z[i_p, j_T] on axes P (Pa) and T (K): rPolynomial,
    perfectFluid or table2 (UniformTable2 resample over the full axes)."""
    if form not in GRID_FORMS:
        raise FitError(f"fit_grid takes {', '.join(GRID_FORMS)}; got {form!r}")
    tol = _check_tol(tol)
    try:
        P = np.atleast_1d(np.asarray(P, float))
        T = np.asarray(T, float)
        Z = np.asarray(Z, float)
    except (TypeError, ValueError):
        raise FitError("the data must be numbers") from None
    if T.ndim != 1 or P.ndim != 1 or Z.shape != (P.size, T.size):
        raise FitError(f"Z must have shape (len(P), len(T)) = ({P.size}, {T.size}); got {Z.shape}")
    if not (np.all(np.isfinite(P)) and np.all(np.isfinite(T)) and np.all(np.isfinite(Z))):
        raise FitError("the (p, T) data contain non-finite values (NaN / inf): a two-phase or missing "
                       "region lies inside the box; choose a single-phase box")
    for ax, nm in ((P, 'p'), (T, 'T')):
        if ax.size > 1 and np.any(np.diff(ax) <= 0):
            raise FitError(f"the {nm} axis must be strictly increasing")
    if np.any(T <= 0) or np.any(P < 0):
        raise FitError("T must be > 0 K and p >= 0 Pa")
    need_p = 1 if form == 'rPolynomial' else 2
    if P.size < need_p or T.size < 3:
        raise FitError(f"{form} needs at least {need_p} pressure(s) and 3 temperatures")
    if form in ('rPolynomial', 'perfectFluid') and np.any(Z <= 0):
        raise FitError(f"{form} needs every density > 0")
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        if form == 'rPolynomial':
            r = fit_rpolynomial(P, T, Z, tol)
        elif form == 'perfectFluid':
            r = fit_perfectfluid(P, T, Z, tol)
        else:
            r = resample_table2(bilinear(P, T, Z), (P[0], P[-1], T[0], T[-1]), tol, floor=floor,
                                operating=operating, margin_cells=margin_cells)
    res = _wrap(form, r, tol, (float(T[0]), float(T[-1])))
    res.extra['p_range'] = [float(P[0]), float(P[-1])]
    return res


# ----------------------------------------------------------------------------- data sources
@dataclass
class ParsedTable:
    header: list[str] | None
    columns: list[np.ndarray]

    def column(self, key) -> np.ndarray:
        if isinstance(key, int):
            if not (-len(self.columns) <= key < len(self.columns)):
                raise FitError(f"column {key} does not exist; the table has {len(self.columns)}")
            return self.columns[key]
        if self.header is None or key not in self.header:
            raise FitError(f"no column named {key!r}" + (f"; columns: {', '.join(self.header)}"
                                                       if self.header else " (the table has no header row)"))
        return self.columns[self.header.index(key)]


_NUM = re.compile(r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$')


def _split(line: str):
    if '\t' in line:
        return [c.strip() for c in line.split('\t')]
    if ';' in line:
        # semicolon CSV, decimal comma allowed
        return [c.strip().replace(',', '.') for c in line.split(';')]
    if ',' in line:
        return [c.strip() for c in next(csv.reader(io.StringIO(line)))]
    return line.split()


def parse_table_text(text: str, min_columns: int = 2) -> ParsedTable:
    """Parse a CSV or pasted table: tab, ';' (decimal comma allowed), ',' or space separated;
    optional header row; '#' and '//' comments; OpenFOAM rows '(300 1.2)' accepted."""
    if not isinstance(text, str) or not text.strip():
        raise FitError("the table is empty")
    header = None
    rows = []
    for ln, raw in enumerate(text.splitlines(), 1):
        line = raw.split('#', 1)[0].split('//', 1)[0].strip()
        if not line:
            continue
        line = line.strip('();').replace('(', ' ').replace(')', ' ').strip()
        if not line:
            continue
        cells = [c for c in _split(line) if c != '']
        if not all(_NUM.match(c) for c in cells):
            if not rows and header is None:
                header = [c.strip().strip('"\'') for c in cells]
                continue
            bad = next(c for c in cells if not _NUM.match(c))
            raise FitError(f"line {ln}: {bad!r} is not a number")
        if rows and len(cells) != len(rows[0]):
            raise FitError(f"line {ln}: {len(cells)} columns, but the first data row has {len(rows[0])}")
        rows.append([float(c) for c in cells])
    if not rows:
        raise FitError("the table has no numeric rows")
    if len(rows[0]) < min_columns:
        raise FitError(f"the table needs at least {min_columns} columns (T and the value); got {len(rows[0])}")
    if header is not None and len(header) != len(rows[0]):
        header = None if len(header) < len(rows[0]) else header[:len(rows[0])]
    arr = np.array(rows, float)
    return ParsedTable(header, [arr[:, k] for k in range(arr.shape[1])])


def xy_from_text(text: str, x=0, y=1):
    """(T, values) from a CSV / pasted table; x, y are column indices or header names."""
    t = parse_table_text(text)
    return t.column(x), t.column(y)


def xy_from_rows(rows):
    """(T, values) from [[T, v], ...] (an existing 1-D table in the case, e.g. icoTabulated)."""
    try:
        a = np.asarray([[float(r[0]), float(r[1])] for r in rows], float)
    except (TypeError, ValueError, IndexError):
        raise FitError("each row must be a pair [T, value] of numbers") from None
    if a.size == 0:
        raise FitError("the table is empty")
    return a[:, 0], a[:, 1]


def xy_from_table2d(table, p):
    """(T, values) at pressure p from a 2-D (p, T) table: a tabulated.Table2D (pAxis(), TAxis(),
    floats()) or a dict {low:[p,T], high:[p,T], values}. Linear in p between rows; p outside the
    table is refused."""
    if isinstance(table, dict):
        v = np.asarray(table['values'], float)
        P = np.linspace(table['low'][0], table['high'][0], v.shape[0])
        T = np.linspace(table['low'][1], table['high'][1], v.shape[1])
    else:
        v = np.asarray(table.floats(), float)
        P = np.asarray(table.pAxis(), float)
        T = np.asarray(table.TAxis(), float)
    p = float(p)
    if not (P[0] <= p <= P[-1]):
        raise FitError(f"p = {p:g} Pa lies outside the table's pressure range {P[0]:g} .. {P[-1]:g}")
    return T, bilinear(P, T, v)(np.full(T.shape, p), T)


def library_isobars(models_npz):
    """[(p, phase, [fields])] of the dense isobars stored in a library entry's <id>.models.npz."""
    with np.load(models_npz) as z:
        found = {}
        for k in z.files:
            parts = k.split('/')
            if len(parts) == 4 and parts[0] == 'isobar' and parts[3] != 'T':
                found.setdefault((float(parts[1]), parts[2]), []).append(parts[3])
    return [(p, ph, sorted(f)) for (p, ph), f in sorted(found.items())]


def _isobar_key(z, p, phase):
    for k in z.files:
        parts = k.split('/')
        if len(parts) == 4 and parts[0] == 'isobar' and parts[2] == phase and parts[3] == 'T' \
                and abs(float(parts[1]) - float(p)) <= 1e-9 * max(abs(float(p)), 1.0):
            return f'isobar/{parts[1]}/{phase}/'
    return None


def library_isobar(models_npz, p, phase, field_):
    """(T, values) of one shipped isobar (NaN points dropped)."""
    with np.load(models_npz) as z:
        key = _isobar_key(z, p, phase)
        if key is None or key + field_ not in z.files:
            raise FitError(f"the library entry has no {phase} isobar of {field_} at p = {float(p):g} Pa")
        T = np.asarray(z[key + 'T'], float)
        y = np.asarray(z[key + field_], float)
    m = np.isfinite(T) & np.isfinite(y)
    if m.sum() < 2:
        raise FitError(f"the {phase} isobar of {field_} at p = {float(p):g} Pa has no usable points")
    return T[m], y[m]


def library_saturation(grid_npz, fields):
    """(T, {field: values}) along the saturation line from <id>.npz (sat_* arrays); 'hlat' gives
    hV - hL. Points where any requested field is NaN are dropped."""
    with np.load(grid_npz) as z:
        if 'sat_T' not in z.files:
            raise FitError("the library entry has no saturation line")
        T = np.asarray(z['sat_T'], float)
        ys = {}
        for f in fields:
            if f == 'hlat':
                if 'sat_hV' not in z.files or 'sat_hL' not in z.files:
                    raise FitError("the library entry has no saturation enthalpies")
                ys[f] = np.asarray(z['sat_hV'], float) - np.asarray(z['sat_hL'], float)
            elif 'sat_' + f in z.files:
                ys[f] = np.asarray(z['sat_' + f], float)
            else:
                raise FitError(f"the library entry has no saturation field {f!r}")
    m = np.isfinite(T)
    for v in ys.values():
        m &= np.isfinite(v)
    return T[m], {f: v[m] for f, v in ys.items()}

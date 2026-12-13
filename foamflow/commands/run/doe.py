# -*- coding: utf-8 -*-
"""Rules of the Generate Samples (design of experiments) dialog
(``view/solution/run/doe_dialog.py``), as plain functions.

A variable row is ``{'name', 'vmin', 'vmax', 'levels', 'scale'}`` (scale
``linear`` or ``log``). A method is ``lhs`` (Latin hypercube, maximin over 20
restarts), ``sobol`` (scrambled Sobol' sequence) or ``fullFactorial``. One seed
(42) for both random methods, so the same inputs give the same design: the
preview and the import share it (P1-08). A full factorial is counted before it
is built and refused above 10000 rows (P2-06).
"""
from __future__ import annotations

import math
from itertools import product
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

METHODS = ('lhs', 'sobol', 'fullFactorial')
SCALES = ('linear', 'log')
DOE_SEED = 42
LHS_MAXIMIN_RESTARTS = 20
# Each row becomes one batch case; above this the design is refused. At the
# limit the design is built in milliseconds, so no worker thread is needed.
FULL_FACTORIAL_MAX_ROWS = 10000
# Equal to the samples spin box maximum, so LHS and Sobol previews are whole.
PREVIEW_MAX_ROWS = 1000
DEFAULT_LEVELS = 3


def _tr(text):
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.translate('DoEDialog', text)


# --------------------------------------------------------------------------- variables
def default_rows(user_params: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows the dialog opens with: min = max = the parameter's value, 3
    levels, linear scale (the boxes hold the value's text)."""
    rows = []
    for name in user_params:
        v = user_params.get(name, {}).get('value', 0.0)
        rows.append({'name': name, 'min': str(v), 'max': str(v), 'levels': str(DEFAULT_LEVELS), 'scale': 'linear'})
    return rows


def read_rows(cells: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows from the texts of the table (name, min, max, levels, scale), read
    as the dialog reads them: ``float`` / ``int`` of the text (a ValueError
    with Python's own message when a text is not a number)."""
    rows = []
    for c in cells:
        levels = c.get('levels')
        rows.append(dict(name=str(c['name']), vmin=float(str(c['min'])), vmax=float(str(c['max'])),
                         levels=int(str(levels)) if levels is not None else DEFAULT_LEVELS,
                         scale=str(c.get('scale') or 'linear')))
    return rows


# --------------------------------------------------------------------------- generators
def latin_simple(n: int, d: int, rng: np.random.Generator) -> np.ndarray:
    X = np.empty((n, d))
    for j in range(d):
        perm = rng.permutation(n)
        X[:, j] = (perm + rng.random(n)) / n
    return X


def pairwise_min_dist(X: np.ndarray) -> float:
    md = math.inf
    for i in range(X.shape[0] - 1):
        di = np.linalg.norm(X[i + 1:] - X[i], axis=1).min()
        if di < md:
            md = di
    return md


def scale_columns_from_unit(U: np.ndarray, rows) -> dict:
    cols = {}
    for i, r in enumerate(rows):
        a, b = r['vmin'], r['vmax']
        if r['scale'] == 'log':
            a, b = math.log(a), math.log(b)
            vals = np.exp(a + (b - a) * U[:, i])
        else:
            vals = a + (b - a) * U[:, i]
        cols[r['name']] = vals
    return cols


def gen_lhs(rows: List[Dict[str, Any]], n: int, maximin_restarts=LHS_MAXIMIN_RESTARTS) -> pd.DataFrame:
    rng = np.random.default_rng(DOE_SEED)
    bestX, bestScore = None, -1.0
    for _ in range(max(1, maximin_restarts)):
        X = latin_simple(n, len(rows), rng)
        score = pairwise_min_dist(X)
        if score > bestScore:
            bestScore, bestX = score, X
    return pd.DataFrame(scale_columns_from_unit(bestX, rows))


def sobol(n: int, d: int) -> np.ndarray:
    import warnings
    from scipy.stats import qmc

    engine = qmc.Sobol(d=d, scramble=True, rng=DOE_SEED)
    with warnings.catch_warnings():
        # n need not be a power of two; the balance warning is not an error.
        warnings.simplefilter('ignore', UserWarning)
        return engine.random(n)


def gen_sobol(rows: List[Dict[str, Any]], n: int) -> pd.DataFrame:
    return pd.DataFrame(scale_columns_from_unit(sobol(n, len(rows)), rows))   # P1-08: a real Sobol' sequence


def vdcorput(n: int, base: int) -> np.ndarray:
    seq = np.zeros(n)
    for i in range(n):
        x, denom, idx = 0.0, 1.0, i + 1
        while idx > 0:
            idx, rem = divmod(idx, base)
            denom *= base
            x += rem / denom
        seq[i] = x
    return seq


def halton(n: int, d: int) -> np.ndarray:
    primes = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47]
    assert d <= len(primes)
    return np.stack([vdcorput(n, primes[j]) for j in range(d)], axis=1)


def gen_full_factorial(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    grids: List[List[Any]] = []
    names: List[str] = []
    for r in rows:
        names.append(r['name'])
        L = max(1, r['levels'])
        if r['scale'] == 'log':
            a, b = math.log(r['vmin']), math.log(r['vmax'])
            vals = np.exp(np.linspace(a, b, L))
        else:
            vals = np.linspace(r['vmin'], r['vmax'], L)
        grids.append(list(vals))
    return pd.DataFrame(list(product(*grids)), columns=names)


# --------------------------------------------------------------------------- one design
def full_factorial_count(rows: List[Dict[str, Any]]) -> int:
    return math.prod(max(1, int(r['levels'])) for r in rows)


def over_limit_text(count: int) -> str:
    return _tr('The full factorial has {0} rows, more than the limit of {1} cases. '
               'Reduce the number of levels.').format(count, FULL_FACTORIAL_MAX_ROWS)


def check_full_factorial_limit(rows: List[Dict[str, Any]]) -> None:
    count = full_factorial_count(rows)
    if count > FULL_FACTORIAL_MAX_ROWS:
        raise RuntimeError(over_limit_text(count))


def design_key(method: str, samples: int, rows: List[Dict[str, Any]]):
    n = None if method == 'fullFactorial' else int(samples)
    return (method, n, tuple((r['name'], r['vmin'], r['vmax'], r['levels'], r['scale']) for r in rows))


def design_info(method: str, samples: int, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    info: Dict[str, Any] = {'method': method}
    if method == 'lhs':
        info.update(samples=int(samples), seed=DOE_SEED, maximinRestarts=LHS_MAXIMIN_RESTARTS)
    elif method == 'sobol':
        info.update(samples=int(samples), seed=DOE_SEED, scramble=True, generator='scipy.stats.qmc.Sobol')
    info['parameters'] = [dict(r) for r in rows]
    return info


def generate_design(method: str, samples: int, rows: List[Dict[str, Any]]) -> pd.DataFrame:
    if method == 'fullFactorial':
        check_full_factorial_limit(rows)   # P2-06: count before allocating
        df = gen_full_factorial(rows)
    elif method == 'sobol':
        df = gen_sobol(rows, int(samples))
    else:
        df = gen_lhs(rows, int(samples), maximin_restarts=LHS_MAXIMIN_RESTARTS)
    df.attrs['doe'] = design_info(method, samples, rows)
    return df


class DesignCache:
    """The design last built, by its inputs: the preview and the import take
    the same frame (P1-08)."""

    def __init__(self):
        self.key = None
        self.df: Optional[pd.DataFrame] = None

    def design(self, method: str, samples: int, rows: List[Dict[str, Any]]) -> pd.DataFrame:
        key = design_key(method, samples, rows)
        if self.key != key:
            self.df = generate_design(method, samples, rows)
            self.key = key
        df = self.df.copy()
        df.attrs['doe'] = dict(self.df.attrs.get('doe', {}))
        return df


def preview_text(method: str, samples: int, rows: List[Dict[str, Any]], cache: Optional[DesignCache] = None) -> str:
    """The preview box: the design as text (at most 1000 rows shown), or the
    over-limit text of a full factorial (counted, never built)."""
    if method == 'fullFactorial':
        count = full_factorial_count(rows)
        if count > FULL_FACTORIAL_MAX_ROWS:
            return over_limit_text(count)
    df = (cache or DesignCache()).design(method, samples, rows)
    if len(df) <= PREVIEW_MAX_ROWS:
        return df.to_string(index=False)
    shown = df.head(PREVIEW_MAX_ROWS).to_string(index=False)
    return shown + '\n' + _tr('... first {0} of {1} rows shown').format(PREVIEW_MAX_ROWS, len(df))


def named_table(df: pd.DataFrame, clear: bool, max_doe_index: int) -> pd.DataFrame:
    """The table OK imports: case names ``case_<n>`` (after the largest
    existing ``case_<n>`` unless the old cases are cleared), every value as
    text, indexed by ``Case Name``."""
    if 'Case Name' not in df.columns:
        start = 0
        if not clear and max_doe_index >= 0:
            start = max_doe_index + 1
        df.insert(0, 'Case Name', [f'case_{i + start:04d}' for i in range(len(df))])
    df = df.set_index('Case Name')
    return df.astype(str)

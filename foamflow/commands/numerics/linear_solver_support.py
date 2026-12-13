# -*- coding: utf-8 -*-
"""The OpenFOAM-13 matrix-kind facts of the linear solvers, read from the v13
support table (``foamflow/openfoam/v13_support.yaml``, kind
``linear_solver_pair``) - T9-W1.

The table holds one row per pair the product can write, named
``preconditioner:<kind>:<solver>/<preconditioner>`` or
``smoother:<kind>:<solver>/<smoother>`` (kind ``symmetric`` or ``asymmetric``),
each cited to the lduMatrix run-time selection table that registers (or does
not register) the names for that matrix kind. ``linear_solver_rules`` (the one
code path of the Linear Solvers dialog and ``numerics.linear_solvers.*``) reads
these facts here instead of keeping its own lists.

The coupled (LduMatrix) solve of the momentum group is read from the table's
coupled pair rows (``coupled_registered``, T9-W3): every PBiCCCG / PBiCICG /
coupled SmoothSolver pair the product can write has a row under both kinds.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

MATRIX_KINDS = ('symmetric', 'asymmetric')
ROLES = ('solver', 'preconditioner', 'smoother')
#: the solvers that read a preconditioner / a smoother in a segregated solve
#: (PCG.C:122, PBiCG.C:135, PBiCGStab.C:142; GAMGSolver.C, smoothSolver.C)
_READS = {'preconditioner': ('PCG', 'PBiCG', 'PBiCGStab'), 'smoother': ('GAMG', 'smoothSolver')}
#: the coupled solve's names (not segregated lduMatrix solvers)
_COUPLED = ('PBiCCCG', 'PBiCICG', 'Coupled smooth solver (SmoothSolver, GaussSeidel)', 'SmoothSolver')
#: where FoamFlow moves a name v13 runs for one matrix kind only when the case
#: solves the other kind (a FoamFlow choice of counterpart, not a v13 fact)
COUNTERPART = {'DIC': 'DILU', 'FDIC': 'DILU', 'DICGaussSeidel': 'DILUGaussSeidel', 'PCG': 'PBiCGStab',
               'DILU': 'DIC', 'DILUGaussSeidel': 'DICGaussSeidel', 'PBiCG': 'PBiCGStab'}


def _support():
    from foamflow.openfoam import v13_support
    return v13_support


@lru_cache(maxsize=1)
def _pairs() -> tuple:
    """(category, kind, solver, component, supported) per table row, in table order."""
    out = []
    for r in _support().rows():
        if r.kind != 'linear_solver_pair' or r.module != '*' or r.category not in ('preconditioner', 'smoother'):
            continue
        _cat, kind, pair = r.name.split(':', 2)
        solver, comp = pair.split('/', 1)
        out.append((r.category, kind, solver, comp, not r.refuses))
    return tuple(out)


def _ordered(names) -> tuple:
    """Unique names: the ones with a counterpart in its order, then the table's order."""
    seen = []
    for n in names:
        if n not in seen:
            seen.append(n)
    keys = list(COUNTERPART)
    return tuple(sorted(seen, key=lambda n: (keys.index(n) if n in keys else len(keys), seen.index(n))))


@lru_cache(maxsize=None)
def registered(role: str, kind: str) -> frozenset:
    """The names v13 registers in a segregated solve for a ``kind`` matrix in ``role``
    (solver, preconditioner or smoother), as the table's supported pairs show them."""
    out = set()
    for cat, k, solver, comp, ok in _pairs():
        if k != kind or not ok or solver in _COUPLED:
            continue
        if role == 'solver':
            out.add(solver)
        elif cat == role and solver in _READS[role]:
            out.add(comp)
    return frozenset(out)


@lru_cache(maxsize=None)
def only_for(kind: str, roles: tuple) -> tuple:
    """The names registered for ``kind`` matrices only in one of ``roles`` (table order)."""
    other = MATRIX_KINDS[1 - MATRIX_KINDS.index(kind)]
    names = []
    for cat, _k, solver, comp, _ok in _pairs():
        names.extend((solver, comp))
    return tuple(n for n in _ordered(names)
                 if any(n in registered(r, kind) and n not in registered(r, other) for r in roles))


def moves(kind: str) -> dict:
    """{name registered for ``kind`` matrices only: its counterpart}, every role."""
    return {n: COUNTERPART[n] for n in only_for(kind, ROLES) if n in COUNTERPART}


def pair_supported(kind: str, solver: str, precond: str) -> Optional[bool]:
    """The table's verdict on a segregated solver / preconditioner pair for a ``kind``
    matrix; None when the table has no row for it."""
    row = _support().lookup('linear_solver_pair', '*', f'preconditioner:{kind}:{solver}/{precond}')
    return None if row is None else not row.refuses


def accepts(kind: str, solver: str, precond) -> bool:
    """v13 builds ``solver`` (and ``precond`` when not None) for a ``kind`` matrix."""
    if solver not in registered('solver', kind):
        return False
    if precond is None:
        return True
    got = pair_supported(kind, solver, precond)
    return precond in registered('preconditioner', kind) if got is None else got


def refusal_reason(kind: str, solver: str, comp: str, category: str = 'preconditioner') -> str:
    """The table's reason (with its citation) for a refused solver / ``category``
    (preconditioner or smoother) pair on a ``kind`` matrix, else ''."""
    return _support().refusal_reason('linear_solver_pair', '*', f'{category}:{kind}:{solver}/{comp}')


# ------------------------------------------------------------- T9-W3: the coupled (LduMatrix) solve
# The table now holds a row for every coupled pair the product can write, under both matrix kinds
# (tools/v13_support/build_table.py linear_universe_rows), each carrying what the LduMatrix tables
# register for its kind (src/OpenFOAM/matrices/LduMatrix/Solvers/lduSolvers.C:35-49,
# Preconditioners/lduPreconditioners.C:34-42, Smoothers/lduSmoothers.C:32-33). linear_solver_rules
# takes V13_COUPLED_SOLVERS / V13_COUPLED_PRECONDITIONERS from here instead of keeping literals.
_COUPLED_NAME = {'Coupled smooth solver (SmoothSolver, GaussSeidel)': 'SmoothSolver'}


@lru_cache(maxsize=None)
def coupled_registered(role: str, kind: str) -> frozenset:
    """The names the LduMatrix tables register for a ``kind`` matrix in ``role`` (solver or
    preconditioner), as the table's coupled pair rows record them."""
    out = set()
    for r in _support().rows():
        if r.kind != 'linear_solver_pair' or r.module != '*' or r.category not in ('preconditioner', 'smoother'):
            continue
        if 'coupled_solver_registered' not in r.extra:
            continue
        _cat, k, pair = r.name.split(':', 2)
        if k != kind:
            continue
        solver, comp = pair.split('/', 1)
        if role == 'solver' and r.extra['coupled_solver_registered']:
            out.add(_COUPLED_NAME.get(solver, solver))
        elif role == r.category and r.extra.get('coupled_component_registered'):
            out.add(comp)
    return frozenset(out)

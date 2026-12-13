# -*- coding: utf-8 -*-
"""The lambda2 vortex field for the Results vortex graphic (W4-GFX-D9).

Convention: OpenFOAM 13's ``Lambda2`` function object writes the field
``Lambda2 = -lambda2`` (``src/functionObjects/field/Lambda2/Lambda2.C``:
``-eigenValues(symm(gradU) & symm(gradU) + skew(gradU) & skew(gradU)).y()``),
so vortex cores are where the field is POSITIVE.  The vortex iso-value is
therefore positive; the old default (-1000) selected the non-vortical region.

``ensure_lambda2`` makes the field exist at a time.  It runs the v13 command
``foamPostProcess -funcs '(Lambda2 "grad(U)")' -time <t>`` (``FOAM_ARGS``) and
writes ``Lambda2 = -eigvalsh(S.S + W.W)[1]`` from the ``grad(U)`` v13 wrote,
with S, W the symmetric / skew parts (the same formula as v13, solved with
the symmetric eigen-solver ``numpy.linalg.eigvalsh``):

* v13's own eigen-solver (``eigenValues(tensor)``: the general cubic, with
  ``real=false``) is not reliable for this field.  For solid-body rotation the
  two smallest eigenvalues coincide (S.S + W.W = diag(-w^2, -w^2, 0)) and v13
  logs "Complex eigenvalues detected" and returns 0 in some cells and w^2 in
  others -- a noise surface.  On the lid-driven cavity (CAVITY-MT, t = 5) v13's
  value differs from the eigen-solution of its own grad(U) in 267 of 400
  cells.  The v13 values are therefore only compared (``v13_disagreeing_cells``
  in the result: the cells where they differ by more than ``AGREE_RTOL`` of the
  field scale) and the eigvalsh values are written.
* A cell is *degenerate* when ``lambda2 - lambda1 <= DEGENERACY_RTOL *
  max|lambda|`` (``DEGENERACY_RTOL = 1e-6``): a repeated root, which eigvalsh
  resolves exactly; the count is reported.
* A ``Lambda2`` that FoamFlow did not write is not overwritten: only
  ``grad(U)`` is computed (``GRAD_ARGS``) and the existing field is kept when it
  agrees with the eigen-solution; when it does not, ``Lambda2Error`` names the
  number of disagreeing cells (remove the file to let FoamFlow write it).
* ``grad(U)`` is a helper here and is removed after the run.

``check_iso`` refuses an iso-surface that cannot draw, rather than drawing
nothing.  It raises ``Lambda2Uniform`` when the field's range is at most
``UNIFORM_RTOL = 1e-6`` of its magnitude (uniform rotation, where every cell is
equally vortical and has no core boundary).  It raises ``Lambda2NoSurface``
when the value is outside the open range (min, max).  ``default_iso`` is
``DEFAULT_FRACTION = 0.1`` of the largest positive value.

No Qt import.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

import numpy as np

FIELD = 'Lambda2'
SOURCE = 'foamPostProcess Lambda2/grad(U) (OpenFOAM 13) + FoamFlow -lambda2'
FOAM_ARGS_FUNCS = '(Lambda2 "grad(U)")'
DEGENERACY_RTOL = 1e-6
AGREE_RTOL = 1e-6
UNIFORM_RTOL = 1e-6
DEFAULT_FRACTION = 0.1
MARKER = '// FoamFlow Lambda2 (-lambda2 from the v13 grad(U), symmetric eigen-solution)'


def FOAM_ARGS(time: str) -> tuple:
    return ('foamPostProcess', '-funcs', FOAM_ARGS_FUNCS, '-time', str(time))


def GRAD_ARGS(time: str) -> tuple:
    """grad(U) only: used when a Lambda2 FoamFlow did not write is already there."""
    return ('foamPostProcess', '-func', 'grad(U)', '-time', str(time))


class Lambda2Error(RuntimeError):
    """The lambda2 field could not be produced."""


class Lambda2Uniform(Lambda2Error):
    """The field is uniform: no vortex-core boundary to draw (solid-body rotation)."""


class Lambda2NoSurface(Lambda2Error):
    """The iso-value lies outside the field's range: the surface would be empty."""


def minus_lambda2(gradU: np.ndarray):
    """(-lambda2, degenerate mask) per cell from grad(U) rows (n, 9), v13 order
    xx xy xz yx yy yz zx zy zz."""
    G = np.asarray(gradU, float).reshape(-1, 3, 3)
    S = 0.5 * (G + G.transpose(0, 2, 1))
    W = 0.5 * (G - G.transpose(0, 2, 1))
    M = S @ S + W @ W
    M = 0.5 * (M + M.transpose(0, 2, 1))
    ev = np.linalg.eigvalsh(M)                       # ascending
    scale = np.max(np.abs(ev), axis=1)
    degenerate = (ev[:, 1] - ev[:, 0]) <= DEGENERACY_RTOL * scale
    return -ev[:, 1], degenerate


def _read(path: Path, ncomp: int, expected=None) -> np.ndarray:
    # expected: the cell count, needed when v13 wrote ``internalField uniform v``
    from foamflow.base.render.particle_io import readFoamList
    return readFoamList(path, ncomp, expected=expected)


def _write(case_root: Path, time: str, values: np.ndarray):
    """Write ``values`` as an ascii ``Lambda2`` (whatever v13's writeFormat was)."""
    from foamflow.base.render.particle_io import PolyMesh, meshFiles
    from foamflow.services.results.mesh_quality_fields import field_text
    files = meshFiles(Path(case_root), str(time))
    mesh = PolyMesh(files, label=str(files['points'].parent))
    if mesh.nCells != len(values):
        raise Lambda2Error(f'Lambda2 has {len(values)} cells, the mesh {mesh.nCells}')
    path = Path(case_root) / str(time) / FIELD
    from foamflow.core_utils.atomic_io import atomic_write_text
    atomic_write_text(path, field_text(FIELD, str(time), values, mesh, marker=MARKER,
                                       dimensions='[0 0 -2 0 0 0 0]'))


def compute(case_root: Path, time: str, log_text: str = '', foreign: bool = False) -> Dict[str, object]:
    """Write ``Lambda2`` at ``time`` from the v13 ``grad(U)`` there and remove
    ``grad(U)``.  ``foreign``: the ``Lambda2`` on disk was not written by FoamFlow
    (keep it if it agrees, refuse if it does not)."""
    tdir = Path(case_root) / str(time)
    l2f, gf = tdir / FIELD, tdir / 'grad(U)'
    if not gf.is_file():
        tail = ' | '.join((log_text or '').strip().splitlines()[-3:])
        raise Lambda2Error(f'v13 wrote no grad(U) at time {time}: {tail}')
    try:
        mine, degenerate = minus_lambda2(_read(gf, 9))
    finally:
        gf.unlink()
    if not np.all(np.isfinite(mine)):
        raise Lambda2Error('grad(U) gives non-finite lambda2 values')
    scale = max(float(np.max(np.abs(mine))), 1e-300)
    result = {'cells': len(mine), 'degenerate': int(degenerate.sum()),
              'v13_complex_eigen_warnings': (log_text or '').count('Complex eigenvalues detected'),
              'v13_disagreeing_cells': None, 'v13_max_abs_diff': None}
    if l2f.is_file():
        v13 = _read(l2f, 1, expected=len(mine))
        if len(v13) == len(mine):
            diff = np.abs(v13 - mine)
            result['v13_disagreeing_cells'] = int(np.sum(diff > AGREE_RTOL * scale))
            result['v13_max_abs_diff'] = float(diff.max()) if len(diff) else 0.0
        elif foreign:
            raise Lambda2Error(f'the existing Lambda2 has {len(v13)} cells, grad(U) {len(mine)}')
    if foreign:
        if result['v13_disagreeing_cells']:
            raise Lambda2Error(
                f'the existing Lambda2 at time {time} (not written by FoamFlow) differs from '
                f'-lambda2 of grad(U) in {result["v13_disagreeing_cells"]} of {len(mine)} cells '
                f'(max {result["v13_max_abs_diff"]:.3g}, field scale {scale:.3g}); remove it '
                'and FoamFlow will write the field')
        out = v13
        result['written'] = False
    else:
        _write(case_root, time, mine)
        out = mine
        result['written'] = True
    result.update(min=float(out.min()), max=float(out.max()))
    return result


def is_ready(case_root: Path, time: str) -> bool:
    f = Path(case_root) / str(time) / FIELD
    return f.is_file() and MARKER in f.read_text(encoding='utf-8', errors='replace')[:4096]


async def ensure_lambda2(case_root: Path, time: str, run_utility=None) -> Dict[str, object]:
    """``Lambda2`` at ``time``; runs ``FOAM_ARGS(time)`` (OpenFOAM 13) unless this
    module already wrote it (``GRAD_ARGS`` when a Lambda2 it did not write exists)."""
    import asyncio
    if is_ready(case_root, time):
        lo, hi = field_range(case_root, time)
        return {'min': lo, 'max': hi, 'ran': False}
    tdir = Path(case_root) / str(time)
    if not (tdir / 'U').is_file():
        if any(Path(case_root).glob(f'processor[0-9]*/{time}/U')):
            raise Lambda2Error(f'time {time} exists only in the processor folders: '
                               'reconstruct the case first (lambda2 needs U)')
        raise Lambda2Error(f'no velocity field U at time {time}: lambda2 needs U')
    foreign = (tdir / FIELD).is_file()
    args = GRAD_ARGS(time) if foreign else FOAM_ARGS(time)
    from foamflow.base.render.vortex_measures import restore_grad, set_aside_grad
    keep = set_aside_grad(tdir)   # FA-A61-4: a grad(U) the run wrote is kept
    try:
        if run_utility is None:
            from foamflow_core.run import runUtility as run_utility
        proc = await run_utility(*args, cwd=case_root,
                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        raw, _ = await proc.communicate()
        text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else (raw or '')
        if proc.returncode not in (0, None):
            tail = ' | '.join(text.strip().splitlines()[-3:])
            raise Lambda2Error(f'foamPostProcess exited with code {proc.returncode}: {tail}')
        result = compute(case_root, time, text, foreign=foreign)
    finally:
        restore_grad(tdir, keep)
    result['ran'] = True
    result['args'] = args
    return result


def field_range(case_root: Path, time: str):
    f = _read(Path(case_root) / str(time) / FIELD, 1)
    return float(f.min()), float(f.max())


def q_default_iso(case_root: Path, time: str) -> Optional[str]:
    """FA-RR3-4: ``DEFAULT_FRACTION`` of the largest Q in the case's ``Q`` field, as text;
    None when the field cannot be read (the caller keeps its fixed default)."""
    try:
        q = _read(Path(case_root) / str(time) / 'Q', 1)
        return repr(default_iso(float(q.min()), float(q.max())))
    except Lambda2NoSurface:
        raise
    except Exception:
        return None


def check_iso(lo: float, hi: float, value: float) -> None:
    """Raise unless an iso-surface at ``value`` exists in a field spanning [lo, hi]."""
    if not (np.isfinite(lo) and np.isfinite(hi) and np.isfinite(value)):
        raise Lambda2Error('non-finite lambda2 range or iso-value')
    if hi - lo <= UNIFORM_RTOL * max(abs(lo), abs(hi), 1e-300):
        raise Lambda2Uniform(
            f'lambda2 is uniform ({lo:.6g}..{hi:.6g}): every cell is equally vortical '
            '(solid-body rotation) and there is no vortex-core boundary to draw')
    if not lo < value < hi:
        raise Lambda2NoSurface(f'iso-value {value:.6g} is outside the Lambda2 range '
                               f'({lo:.6g}, {hi:.6g}); vortex cores are Lambda2 > 0')


def default_iso(lo: float, hi: float) -> float:
    """``DEFAULT_FRACTION`` of the largest positive -lambda2 (v13 convention)."""
    if hi <= 0:
        raise Lambda2NoSurface(f'Lambda2 has no positive value (max {hi:.6g}): no vortex core')
    return DEFAULT_FRACTION * hi

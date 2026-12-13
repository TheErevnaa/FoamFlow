#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Swirling strength and helicity for the Results vortex graphic (P4 GFX-22).

From the cell velocity gradient (OpenFOAM's ``grad(U)``, G[i][j] = dU_j/dx_i,
rows ``xx xy xz yx yy yz zx zy zz``) and the cell velocity U:

``swirlingStrength``    lambda_ci, the imaginary part of the complex-conjugate
                        eigenvalue pair of the velocity-gradient tensor (Zhou et
                        al. 1999); 0 where all three eigenvalues are real.  The
                        local swirl frequency [1/s]: solid-body rotation at
                        angular speed W gives lambda_ci = W.
``helicity``            U . omega, omega = curl U  [m/s^2]
``normalisedHelicity``  U . omega / (|U| |omega|), the cosine between velocity
                        and vorticity in [-1, 1]; its sign gives the rotation
                        sense of a vortex core; 0 where |U| or |omega| is 0.

``ensure_measures(case_root, time)`` runs the OpenFOAM 13 command
``foamPostProcess -func grad(U) -time <t>`` (``GRAD_ARGS``), reads ``grad(U)``
and ``U``, writes the three fields as ascii volScalarFields (with ``MARKER``)
and removes ``grad(U)``; fields this module already wrote are reused.

``check_iso`` / ``default_iso`` refuse a swirl iso-surface that cannot draw
(``VortexMeasureError`` subclasses ``vortex_fields.Lambda2Error`` so the vortex
graphic's refusal path shows it).

Multi-region cases (FA-RW2-12): every function takes ``region`` ('' = the
single-region layout).  For a region the run is ``foamPostProcess -region <r>``
(OpenFOAM 13 foamPostProcess.C:211,288-305), which writes ``<t>/<r>/grad(U)``;
compute reads ``<t>/<r>/U`` and the mesh of ``<t>/<r>/polyMesh`` or
``constant/<r>/polyMesh`` and writes the fields into ``<t>/<r>/``.
``velocity_regions`` names the regions of a case that have U at a time.

No Qt import.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict

import numpy as np

SWIRL = 'swirlingStrength'
HELICITY = 'helicity'
NORMALISED_HELICITY = 'normalisedHelicity'
FIELDS = (SWIRL, HELICITY, NORMALISED_HELICITY)
DIMENSIONS = {SWIRL: '[0 0 -1 0 0 0 0]', HELICITY: '[0 1 -2 0 0 0 0]',
              NORMALISED_HELICITY: '[0 0 0 0 0 0 0]'}
SOURCE = 'foamPostProcess grad(U) (OpenFOAM 13) + FoamFlow swirl/helicity'
MARKER = '// FoamFlow vortex measure (from the v13 grad(U))'
DEFAULT_FRACTION = 0.1
UNIFORM_RTOL = 1e-6
TINY = 1e-12


def GRAD_ARGS(time: str, region: str = '') -> tuple:
    args = ('foamPostProcess', '-func', 'grad(U)', '-time', str(time))
    return args + ('-region', str(region)) if region else args   # foamPostProcess.C:288-305


def _tdir(case_root, time: str, region: str = '') -> Path:
    tdir = Path(case_root) / str(time)
    return tdir / region if region else tdir


def _meshFiles(case_root, time: str, region: str = ''):
    """polyMesh files of ``region``: ``<t>/<r>/polyMesh`` wins over ``constant/<r>/polyMesh``."""
    from foamflow.base.render.particle_io import _MESH_FILES, findFoamFile, meshFiles
    if not region:
        return meshFiles(Path(case_root), str(time))
    dirs = (Path(case_root) / str(time) / region / 'polyMesh', Path(case_root) / 'constant' / region / 'polyMesh')
    out = {}
    for name in _MESH_FILES:
        for d in dirs:
            f = findFoamFile(d, name)
            if f is not None:
                out[name] = f
                break
    if not all(k in out for k in ('points', 'faces', 'owner', 'neighbour')):
        return None
    return out


def velocity_regions(case_root, time: str) -> list:
    """[''] for a single-region case; else the regions with ``constant/<r>/polyMesh`` and ``<t>/<r>/U``."""
    root = Path(case_root)
    if (root / 'constant' / 'polyMesh').is_dir():
        return ['']
    const = root / 'constant'
    names = sorted(d.name for d in const.iterdir() if (d / 'polyMesh').is_dir()) if const.is_dir() else []
    return [r for r in names if (root / str(time) / r / 'U').is_file()]


def _base_error():
    from foamflow.services.results.vortex_fields import Lambda2Error
    return Lambda2Error


class VortexMeasureError(_base_error()):
    """A swirl / helicity field could not be produced or has no surface."""


# --------------------------------------------------------------------------- #
# math
# --------------------------------------------------------------------------- #
def _tensors(gradU) -> np.ndarray:
    return np.asarray(gradU, float).reshape(-1, 3, 3)


def swirling_strength(gradU) -> np.ndarray:
    """lambda_ci per cell (>= 0)."""
    ev = np.linalg.eigvals(_tensors(gradU))
    return np.max(np.abs(ev.imag), axis=1)


def vorticity(gradU) -> np.ndarray:
    G = _tensors(gradU)
    return np.stack([G[:, 1, 2] - G[:, 2, 1],
                     G[:, 2, 0] - G[:, 0, 2],
                     G[:, 0, 1] - G[:, 1, 0]], axis=1)


def helicity(U, gradU):
    """(U . omega, normalised U . omega) per cell."""
    U = np.asarray(U, float).reshape(-1, 3)
    w = vorticity(gradU)
    h = np.einsum('ij,ij->i', U, w)
    denom = np.linalg.norm(U, axis=1) * np.linalg.norm(w, axis=1)
    scale = max(float(denom.max()) if len(denom) else 0.0, 1e-300)
    safe = denom > TINY * scale
    hn = np.zeros_like(h)
    hn[safe] = h[safe] / denom[safe]
    return h, np.clip(hn, -1.0, 1.0)


def measures(U, gradU) -> Dict[str, np.ndarray]:
    h, hn = helicity(U, gradU)
    return {SWIRL: swirling_strength(gradU), HELICITY: h, NORMALISED_HELICITY: hn}


# --------------------------------------------------------------------------- #
# files
# --------------------------------------------------------------------------- #
def _read(path: Path, ncomp: int, expected=None) -> np.ndarray:
    from foamflow.base.render.particle_io import readFoamList
    return readFoamList(path, ncomp, expected=expected)


def is_ready(case_root, time: str, name: str = SWIRL, region: str = '') -> bool:
    f = _tdir(case_root, time, region) / name
    try:
        return f.is_file() and MARKER in f.read_text(encoding='utf-8', errors='replace')[:4096]
    except OSError:
        return False


def compute(case_root, time: str, log_text: str = '', region: str = '') -> Dict[str, object]:
    """Write the three fields at ``time`` (of ``region``) from the ``grad(U)`` and ``U`` there;
    removes ``grad(U)``."""
    from foamflow.base.render.particle_io import PolyMesh
    from foamflow.services.results.mesh_quality_fields import field_text
    tdir = _tdir(case_root, time, region)
    gf = tdir / 'grad(U)'
    if not gf.is_file():
        tail = ' | '.join((log_text or '').strip().splitlines()[-3:])
        raise VortexMeasureError(f'v13 wrote no grad(U) at time {time}: {tail}')
    try:
        foreign = [n for n in FIELDS if (tdir / n).is_file() and not is_ready(case_root, time, n)]
        if foreign:                                   # FA-A61-4: never overwrite a field we did not write
            raise VortexMeasureError(f'{", ".join(foreign)} at time {time} was not written by FoamFlow; '
                                     'remove it and FoamFlow will write the field')
        G = _read(gf, 9)
    finally:
        gf.unlink()
    U = _read(tdir / 'U', 3, expected=len(G))
    if len(U) != len(G):
        raise VortexMeasureError(f'U has {len(U)} cells, grad(U) {len(G)}')
    files = _meshFiles(case_root, str(time), region)
    if files is None:
        raise VortexMeasureError(f'no polyMesh for region {region or "(default)"} at time {time}')
    mesh = PolyMesh(files, label=str(files['points'].parent))
    if mesh.nCells != len(G):
        raise VortexMeasureError(f'grad(U) has {len(G)} cells, the mesh {mesh.nCells}')
    out = measures(U, G)
    from foamflow.core_utils.atomic_io import atomic_write_text
    result: Dict[str, object] = {'cells': len(G)}
    for name, values in out.items():
        if not np.all(np.isfinite(values)):
            raise VortexMeasureError(f'{name}: non-finite values from grad(U)')
        atomic_write_text(tdir / name, field_text(name, str(time), values, mesh, marker=MARKER,
                                                  dimensions=DIMENSIONS[name]))
        result[name] = (float(values.min()), float(values.max()))
    return result


async def ensure_measures(case_root, time: str, run_utility=None, region: str = '') -> Dict[str, object]:
    """The three fields at ``time`` (of ``region``); runs ``GRAD_ARGS(time, region)`` unless they are there."""
    import asyncio
    if all(is_ready(case_root, time, n, region) for n in FIELDS):
        return {'ran': False, 'written': False}
    tdir = _tdir(case_root, time, region)
    if not (tdir / 'U').is_file():
        sub = f'{region}/' if region else ''
        if any(Path(case_root).glob(f'processor[0-9]*/{time}/{sub}U')):
            raise VortexMeasureError(f'time {time} exists only in the processor folders: '
                                     'reconstruct the case first (swirl/helicity need U)')
        where = f' in region {region}' if region else ''
        raise VortexMeasureError(f'no velocity field U at time {time}{where}: swirl/helicity need U')
    args = GRAD_ARGS(time, region)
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
            raise VortexMeasureError(f'foamPostProcess exited with code {proc.returncode}: {tail}')
        result = compute(case_root, time, text, region)
    finally:
        restore_grad(tdir, keep)
    result.update(ran=True, written=True, args=args)
    return result


_KEPT_GRAD = '.grad(U).foamflow-kept'


def set_aside_grad(tdir) -> bool:
    """FA-A61-4: move a ``grad(U)`` already at ``tdir`` (a v13 grad function
    object writes one, grad.C:68) out of the way of FoamFlow's helper run;
    True when one was moved."""
    import os
    gf = Path(tdir) / 'grad(U)'
    if not gf.is_file():
        return False
    os.replace(gf, Path(tdir) / _KEPT_GRAD)
    return True


def restore_grad(tdir, kept: bool) -> None:
    """FA-A61-4: put the user's ``grad(U)`` back (over any helper output)."""
    import os
    if kept and (Path(tdir) / _KEPT_GRAD).is_file():
        os.replace(Path(tdir) / _KEPT_GRAD, Path(tdir) / 'grad(U)')


def field_range(case_root, time: str, name: str = SWIRL, region: str = ''):
    f = _read(_tdir(case_root, time, region) / name, 1)
    return float(f.min()), float(f.max())


def default_iso(lo: float, hi: float) -> float:
    """``DEFAULT_FRACTION`` of the largest swirling strength."""
    if not hi > 0:
        raise VortexMeasureError(f'swirling strength is 0 everywhere (max {hi:.6g}): no swirl')
    return DEFAULT_FRACTION * hi


def check_iso(lo: float, hi: float, value: float) -> None:
    if not (np.isfinite(lo) and np.isfinite(hi) and np.isfinite(value)):
        raise VortexMeasureError('non-finite swirling-strength range or iso-value')
    if hi - lo <= UNIFORM_RTOL * max(abs(lo), abs(hi), 1e-300):
        raise VortexMeasureError(f'swirling strength is uniform ({lo:.6g}..{hi:.6g}): '
                                 'no core boundary to draw')
    if not lo < value < hi:
        raise VortexMeasureError(f'iso-value {value:.6g} is outside the swirling-strength '
                                 f'range ({lo:.6g}..{hi:.6g}): the surface would be empty')

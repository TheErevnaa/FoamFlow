# -*- coding: utf-8 -*-
"""Mesh-quality cell fields for the Results "Mesh-quality fields" graphic (W4-GFX-D10).

OpenFOAM 13 has no way to write mesh-quality *fields*: ``checkMesh`` has no
``-writeFields`` option (``Invalid option: -writeFields``) and no function
object writes non-orthogonality, skewness, aspect ratio, determinant or
interpolation weight per cell.  The old GUI command therefore failed on every
v13 case.

The route used here:

1. run the v13 command ``checkMesh -allGeometry -time <t>`` (``CHECKMESH_ARGS``).
   It checks the mesh at that time and prints v13's own reductions of every
   quantity (max non-orthogonality, max skewness, max aspect ratio, min/max/
   total volume, min/average determinant, min interpolation weight);
2. compute the per-cell fields from the polyMesh at that time with the v13
   ``meshCheck`` formulas (``src/meshCheck/primitiveMeshCheck``,
   ``polyMeshCheck``), using the v13 face/cell centre algorithms of
   ``particle_io.PolyMesh``;
3. cross-check every reduction printed by v13 against the same reduction of
   the computed fields, and refuse (``MeshQualityMismatch``) on any
   disagreement beyond print precision -- a field that does not reproduce
   v13's own numbers is never written;
4. write each chosen field as an ascii ``volScalarField`` into ``<t>/``.

Cell field definitions (v13 face quantities reduced per cell):

* ``nonOrthoAngle`` -- max over the cell's internal and coupled faces of
  ``acos(d.S/(|d||S|))`` in degrees (v13 sets uncoupled boundary faces to
  orthogonal, so they contribute 0);
* ``skewness`` -- max over all the cell's faces of v13 ``faceSkewness``
  (``boundaryFaceSkewness`` on uncoupled boundary faces);
* ``aspectRatio`` -- v13 ``cellClosedness`` aspect ratio (geometric
  directions only);
* ``cellVolume`` -- the cell volume;
* ``cellDeterminant`` -- v13 ``cellDeterminant`` (internal and coupled faces);
* ``faceWeight`` -- min over the cell's internal and coupled faces of the v13
  face interpolation weight ``min(dOwn, dNei)/(dOwn + dNei)``; 1 for a cell
  with none.

Coupled patches: translational ``cyclic`` patches are handled (the neighbour
cell centre is shifted by the face-centre separation). Rotational cyclics,
processor and non-conformal coupled patches raise ``MeshQualityUnsupported``.
Multi-region and decomposed-only cases are refused the same way.

No Qt import: this module is used by the results API and the GUI alike.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np

FIELDS = ('nonOrthoAngle', 'skewness', 'aspectRatio', 'cellVolume',
          'cellDeterminant', 'faceWeight')

#: the command the GUI runs (OpenFOAM 13 accepts every argument).
def CHECKMESH_ARGS(time: str) -> tuple:
    return ('checkMesh', '-allGeometry', '-time', str(time))


SOURCE = 'checkMesh -allGeometry + FoamFlow mesh-quality fields'
MARKER = '// FoamFlow mesh-quality field (v13 meshCheck formulas)'

_ROOT_VSMALL = 1.0e-150
_VSMALL = 1.0e-300
_DIMS = {'cellVolume': '[0 3 0 0 0 0 0]'}
_COUPLED_UNSUPPORTED = ('processor', 'processorCyclic', 'cyclicAMI', 'cyclicACMI',
                        'nonConformalCyclic', 'nonConformalProcessorCyclic',
                        'nonConformalMapped', 'cyclicSlip')
_CONSTRAINED = {'empty', 'wedge', 'symmetryPlane', 'symmetry', 'cyclic'}


class MeshQualityError(RuntimeError):
    """Mesh-quality fields could not be produced."""


class MeshQualityUnsupported(MeshQualityError):
    """The mesh has a feature these fields do not reproduce (refused, not guessed)."""


class MeshQualityMismatch(MeshQualityError):
    """A computed reduction disagrees with v13 checkMesh's printed value."""


# --------------------------------------------------------------------- #
# v13 checkMesh log
# --------------------------------------------------------------------- #
_N = r'([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)'
_LOG = {
    'nonOrthoMax': re.compile(r'Mesh non-orthogonality Max:\s*' + _N),
    'skewnessMax': re.compile(r'Max skewness\s*=\s*' + _N),
    'aspectRatioMax': re.compile(r'Max aspect ratio\s*[=:]\s*' + _N),
    'volumeMin': re.compile(r'Min volume\s*=\s*' + _N + r'\.?\s'),
    'volumeMax': re.compile(r'Max volume\s*=\s*' + _N + r'\.?\s'),
    'volumeTotal': re.compile(r'Total volume\s*=\s*' + _N + r'\.?\s'),
    'determinantMin': re.compile(r'Cell determinant \(wellposedness\) : minimum:\s*' + _N),
    'determinantAvg': re.compile(r'Cell determinant \(wellposedness\) : minimum:\s*\S+\s+average:\s*' + _N),
    'weightMin': re.compile(r'Face interpolation weight : minimum:\s*' + _N),
}


def parse_checkmesh_log(text: str) -> Dict[str, float]:
    """v13 checkMesh reductions present in ``text`` (keys of ``_LOG``)."""
    out = {}
    for key, rx in _LOG.items():
        m = rx.search(text or '')
        if m:
            out[key] = float(m.group(1).rstrip('.'))
    return out


# --------------------------------------------------------------------- #
# geometry
# --------------------------------------------------------------------- #
def _geometric_dirs(mesh) -> np.ndarray:
    """v13 ``polyMesh::calcDirections`` geometricD (True = geometric direction).

    Empty patches (with faces) knock out the directions of
    ``sum(cmptMag(faceAreas))``; when there are wedge patches the result is
    *replaced* by knocking out the directions of the wedges'
    ``cmptMag(centreNormal)`` (as v13 does)."""
    geo = np.ones(3, bool)
    empty = np.zeros(3)
    wedge = np.zeros(3)
    nEmpty = nWedge = 0
    for p in mesh.boundary:
        if p['nFaces'] == 0:
            continue
        s, n = p['startFace'], p['nFaces']
        if p.get('type') == 'empty':
            nEmpty += 1
            empty += np.abs(mesh.fA[s:s + n]).sum(0)
        elif p.get('type') == 'wedge':
            nWedge += 1
            a = mesh.fA[s:s + n]
            pn = (a / np.linalg.norm(a, axis=1)[:, None]).mean(0)     # gAverage(nf)
            # wedgePolyPatch::calcGeometry centreNormal
            cn = np.sign(pn) * (np.maximum(np.abs(pn), 0.5) - 0.5)
            cn = cn / np.linalg.norm(cn)
            wedge += np.abs(cn)
    if nEmpty:
        empty /= np.linalg.norm(empty)
        geo = empty <= 1e-6
    if nWedge:
        wedge /= np.linalg.norm(wedge)
        geo = wedge <= 1e-6
    return geo


def _coupled_neighbour_centres(mesh) -> Dict[int, np.ndarray]:
    """{boundary face index: neighbour cell centre in this face's frame}."""
    out = {}
    by_name = {p['name']: p for p in mesh.boundary}
    for p in mesh.boundary:
        t = p.get('type', '')
        if p['nFaces'] == 0:
            continue
        if t in _COUPLED_UNSUPPORTED or t.startswith('nonConformal') or t.startswith('processor'):
            raise MeshQualityUnsupported(
                f'patch {p["name"]!r} is {t}: mesh-quality fields support serial meshes '
                'with translational cyclic coupling only')
        if t != 'cyclic':
            continue
        nb = by_name.get(p.get('neighbourPatch', ''))
        if nb is None or nb['nFaces'] != p['nFaces']:
            raise MeshQualityUnsupported(f'cyclic patch {p["name"]!r}: neighbour patch not found')
        me = np.arange(p['startFace'], p['startFace'] + p['nFaces'])
        other = np.arange(nb['startFace'], nb['startFace'] + nb['nFaces'])
        n1 = mesh.fA[me] / np.linalg.norm(mesh.fA[me], axis=1)[:, None]
        n2 = mesh.fA[other] / np.linalg.norm(mesh.fA[other], axis=1)[:, None]
        if np.max(np.linalg.norm(n1 + n2, axis=1)) > 1e-6:
            raise MeshQualityUnsupported(
                f'cyclic patch {p["name"]!r} is rotational: only translational cyclics '
                'are supported')
        centres = mesh.cC[mesh.owner[other]] + (mesh.fC[me] - mesh.fC[other])
        for f, c in zip(me, centres):
            out[int(f)] = c
    return out


def _face_skewness(p, fC, fA, faces_pts, ownC, neiC, factor):
    """v13 meshCheck::faceSkewness (factor 0.2) vectorised over faces."""
    Cpf = fC - ownC
    d = neiC - ownC
    sv = Cpf - (np.einsum('ij,ij->i', fA, Cpf)
                / (np.einsum('ij,ij->i', fA, d) + _ROOT_VSMALL))[:, None] * d
    svHat = sv / (np.linalg.norm(sv, axis=1) + _ROOT_VSMALL)[:, None]
    fd = factor * np.linalg.norm(d, axis=1) + _ROOT_VSMALL
    for i, pts in enumerate(faces_pts):
        fd[i] = max(fd[i], float(np.max(np.abs((p[pts] - fC[i]) @ svHat[i]))))
    return np.linalg.norm(sv, axis=1) / fd


def compute(mesh) -> Dict[str, np.ndarray]:
    """All six cell fields of ``mesh`` (a ``particle_io.PolyMesh``)."""
    nC, nI, nF = mesh.nCells, mesh.nInternal, mesh.nFaces
    own, nei = mesh.owner, mesh.neighbour
    fC, fA, cC = mesh.fC, mesh.fA, mesh.cC
    P = mesh.points
    coupled = _coupled_neighbour_centres(mesh)
    cf = np.array(sorted(coupled), dtype=np.int64)
    cfC = np.array([coupled[int(f)] for f in cf]).reshape(-1, 3)

    def faces_pts(idx):
        return [mesh.faceData[mesh.faceOffsets[f]:mesh.faceOffsets[f + 1]] for f in idx]

    # face partners: internal + coupled
    pf = np.concatenate([np.arange(nI), cf])
    pOwn = cC[own[pf]]
    pNei = np.concatenate([cC[nei], cfC]) if len(pf) else np.zeros((0, 3))
    S = fA[pf]
    d = pNei - pOwn
    ortho = np.einsum('ij,ij->i', d, S) / (np.linalg.norm(d, axis=1)
                                           * np.linalg.norm(S, axis=1) + _ROOT_VSMALL)
    angle = np.degrees(np.arccos(np.clip(ortho, -1.0, 1.0)))
    dOwn = np.abs(np.einsum('ij,ij->i', S, fC[pf] - pOwn))
    dNei = np.abs(np.einsum('ij,ij->i', S, pNei - fC[pf]))
    weight = np.minimum(dNei, dOwn) / (dNei + dOwn + _VSMALL)

    nonOrtho = np.zeros(nC)
    fw = np.ones(nC)
    np.maximum.at(nonOrtho, own[pf], angle)
    np.minimum.at(fw, own[pf], weight)
    np.maximum.at(nonOrtho, nei, angle[:nI])
    np.minimum.at(fw, nei, weight[:nI])

    skew_f = np.zeros(nF)
    skew_f[pf] = _face_skewness(P, fC[pf], fA[pf], faces_pts(pf), pOwn, pNei, 0.2)
    bnd = np.setdiff1d(np.arange(nI, nF), cf)
    if len(bnd):
        n = fA[bnd] / (np.linalg.norm(fA[bnd], axis=1) + _ROOT_VSMALL)[:, None]
        Cpf = fC[bnd] - cC[own[bnd]]
        dB = n * np.einsum('ij,ij->i', n, Cpf)[:, None]
        skew_f[bnd] = _face_skewness(P, fC[bnd], fA[bnd], faces_pts(bnd),
                                     cC[own[bnd]], cC[own[bnd]] + dB, 0.4)
    skew = np.zeros(nC)
    np.maximum.at(skew, own, skew_f)
    np.maximum.at(skew, nei, skew_f[:nI])

    geo = _geometric_dirs(mesh)
    nDims = int(geo.sum())
    sumMag = np.zeros((nC, 3))
    np.add.at(sumMag, own, np.abs(fA))
    np.add.at(sumMag, nei, np.abs(fA[:nI]))
    g = sumMag[:, geo]
    aspect = g.max(1) / (g.min(1) + _ROOT_VSMALL)
    if nDims == 3:
        v = np.maximum(_ROOT_VSMALL, mesh.cellVolumes)
        aspect = np.maximum(aspect, sumMag.sum(1) / 6.0 / v ** (2.0 / 3.0))

    det = np.zeros(nC)
    if nDims == 1:
        det[:] = 1.0
    else:
        avg = np.zeros(nC)
        cnt = np.zeros(nC)
        mag = np.linalg.norm(fA[pf], axis=1)
        np.add.at(avg, own[pf], mag)
        np.add.at(cnt, own[pf], 1)
        np.add.at(avg, nei, mag[:nI])
        np.add.at(cnt, nei, 1)
        has = cnt > 0
        avg = np.where(has, avg / np.where(has, cnt, 1), 1.0)
        T = np.zeros((nC, 3, 3))
        a_o = fA[pf] / avg[own[pf]][:, None]
        np.add.at(T, own[pf], np.einsum('ij,ik->ijk', a_o, a_o))
        a_n = fA[:nI] / avg[nei][:, None]
        np.add.at(T, nei, np.einsum('ij,ik->ijk', a_n, a_n))
        if nDims == 2:
            k = int(np.nonzero(~geo)[0][0])
            T[:, k, k] = 1.0
        det = np.where(has, np.abs(np.linalg.det(T)), 0.0)

    return {'nonOrthoAngle': nonOrtho, 'skewness': skew, 'aspectRatio': aspect,
            'cellVolume': mesh.cellVolumes.copy(), 'cellDeterminant': det,
            'faceWeight': fw}


# reduction of the computed fields -> v13 log key, (rtol, atol).  v13 prints 12
# significant digits; the four carriers agree to <= 2.2e-11 relative.
_CROSS = {
    'nonOrthoMax': ('nonOrthoAngle', np.max, (1e-8, 1e-4)),
    'skewnessMax': ('skewness', np.max, (1e-8, 1e-12)),
    'aspectRatioMax': ('aspectRatio', np.max, (1e-8, 1e-12)),
    'volumeMin': ('cellVolume', np.min, (1e-8, 0.0)),
    'volumeMax': ('cellVolume', np.max, (1e-8, 0.0)),
    'volumeTotal': ('cellVolume', np.sum, (1e-8, 0.0)),
    'determinantMin': ('cellDeterminant', np.min, (1e-8, 1e-12)),
    'determinantAvg': ('cellDeterminant', np.mean, (1e-8, 1e-12)),
    'weightMin': ('faceWeight', np.min, (1e-8, 1e-12)),
}


def crosscheck(fields: Dict[str, np.ndarray], v13: Dict[str, float],
               required: Iterable[str] = ()) -> Dict[str, tuple]:
    """``{log key: (computed, v13)}``; raises ``MeshQualityMismatch`` on any
    disagreement, or when a reduction for a ``required`` field is missing."""
    out = {}
    bad = []
    for key, (name, red, (rtol, atol)) in _CROSS.items():
        if key not in v13:
            if name in required:
                bad.append(f'{key}: v13 checkMesh printed no value')
            continue
        mine = float(red(fields[name]))
        ref = v13[key]
        out[key] = (mine, ref)
        if not math.isclose(mine, ref, rel_tol=rtol, abs_tol=atol):
            bad.append(f'{key}: computed {mine:.6g} vs v13 {ref:.6g}')
    if bad:
        raise MeshQualityMismatch('mesh-quality fields disagree with v13 checkMesh: '
                                  + '; '.join(bad))
    return out


# --------------------------------------------------------------------- #
# writing
# --------------------------------------------------------------------- #
def _format(values: np.ndarray) -> str:
    return '\n'.join(repr(float(v)) for v in values)


def field_text(name: str, time: str, values: np.ndarray, mesh, marker: str = MARKER,
               dimensions: Optional[str] = None) -> str:
    """An ascii volScalarField: ``values`` inside, the owner-cell value on every
    non-constraint patch."""
    lines = ['FoamFile', '{', '    format      ascii;', '    class       volScalarField;',
             f'    location    "{time}";', f'    object      {name};', '}', marker, '',
             f'dimensions      {dimensions or _DIMS.get(name, "[0 0 0 0 0 0 0]")};', '',
             f'internalField   nonuniform List<scalar>\n{len(values)}\n(\n{_format(values)}\n)\n;',
             '', 'boundaryField', '{']
    for p in mesh.boundary:
        t = p.get('type', 'patch')
        lines.append(f'    {p["name"]}')
        lines.append('    {')
        if t == 'empty':
            lines.append('        type            empty;')
        else:
            bc = t if t in _CONSTRAINED else 'calculated'
            lines.append(f'        type            {bc};')
            s, n = p['startFace'], p['nFaces']
            if t not in ('cyclic', 'symmetry', 'symmetryPlane', 'wedge'):
                v = values[mesh.owner[s:s + n]]
                lines.append(f'        value           nonuniform List<scalar>\n{n}\n(\n'
                             f'{_format(v)}\n)\n;' if n else '        value           uniform 0;')
        lines.append('    }')
    lines.append('}')
    return '\n'.join(lines) + '\n'


def _check_case(case_root: Path, time: str):
    case_root = Path(case_root)
    if not (case_root / 'constant' / 'polyMesh').is_dir():
        regions = [d.name for d in (case_root / 'constant').glob('*/polyMesh')] \
            if (case_root / 'constant').is_dir() else []
        if regions:
            raise MeshQualityUnsupported(f'multi-region case (regions {sorted(regions)}): '
                                         'mesh-quality fields need a single-region mesh')
        if list(case_root.glob('processor*')):
            raise MeshQualityUnsupported('decomposed-only case: reconstruct the mesh first')
        raise MeshQualityError(f'no polyMesh under {case_root / "constant"}')
    if not (case_root / str(time)).is_dir():
        raise MeshQualityError(f'time directory {time} does not exist')


def write_fields(case_root: Path, time: str, names: Sequence[str], checkmesh_log: str,
                 ) -> Dict[str, object]:
    """Compute, cross-check against the v13 log, then write ``names`` into ``<t>/``.

    Returns ``{'written': [paths], 'crosscheck': {...}, 'nCells': n}``.
    Nothing is written when any check fails."""
    from foamflow.base.render.particle_io import PolyMesh, meshFiles
    names = list(dict.fromkeys(names))
    unknown = [n for n in names if n not in FIELDS]
    if not names or unknown:
        raise MeshQualityError(f'choose fields from {FIELDS} (got {names})')
    case_root = Path(case_root)
    _check_case(case_root, time)
    out_dir = case_root / str(time)
    for n in names:
        f = out_dir / n
        if f.exists() and MARKER not in f.read_text(encoding='utf-8', errors='replace')[:2048]:
            raise MeshQualityError(f'{f} exists and was not written by FoamFlow: not overwritten')
    v13 = parse_checkmesh_log(checkmesh_log)
    if not v13:
        raise MeshQualityError('the checkMesh output has no mesh-quality summary')
    files = meshFiles(case_root, str(time))
    mesh = PolyMesh(files, label=str(files['points'].parent))
    fields = compute(mesh)
    cross = crosscheck(fields, v13, required=names)
    from foamflow.core_utils.atomic_io import atomic_write_text
    written = []
    for n in names:
        path = out_dir / n
        atomic_write_text(path, field_text(n, str(time), fields[n], mesh))
        written.append(path)
    return {'written': written, 'crosscheck': cross, 'nCells': mesh.nCells}


async def generate(case_root: Path, time: str, names: Sequence[str], run_utility=None
                   ) -> Dict[str, object]:
    """Run ``CHECKMESH_ARGS(time)`` with OpenFOAM 13, then ``write_fields``."""
    import asyncio
    if run_utility is None:
        from foamflow_core.run import runUtility as run_utility
    _check_case(Path(case_root), time)
    proc = await run_utility(*CHECKMESH_ARGS(time), cwd=case_root,
                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    raw, _ = await proc.communicate()
    rc = proc.returncode
    text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else (raw or '')
    if rc not in (0, None):
        tail = ' | '.join(text.strip().splitlines()[-3:])
        raise MeshQualityError(f'checkMesh exited with code {rc}: {tail}')
    result = write_fields(case_root, time, names, text)
    result['args'] = CHECKMESH_ARGS(time)
    return result

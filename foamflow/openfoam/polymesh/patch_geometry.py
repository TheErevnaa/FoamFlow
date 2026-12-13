#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Patch geometry read straight from an OpenFOAM polyMesh.

The GUI needs the direction of a boundary patch in a few places where
OpenFOAM itself only takes a vector -- the ABL inlet's "Surface-Normal" flow
direction is one: v13 ``atmBoundaryLayer`` reads a single ``flowDir`` vector
and aborts in ``init()`` when its magnitude is zero
(atmBoundaryLayer.C:39-44), so the writer must compute the normal itself.

Only what that needs is implemented: the ``points``/``faces``/``boundary``
files in ascii or binary, optionally gzipped, from the reconstructed mesh or,
when there is none, from every ``processor*`` mesh (the patch's faces are
partitioned between processors, so the area vectors add).

OpenFOAM orients every boundary face OUTWARD from the domain; the inward normal
is therefore the negated, normalised sum of the patch's face-area vectors.
"""

import gzip
import re
import struct
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np


class PatchGeometryError(ValueError):
    """The patch geometry could not be computed; the message says why."""


_NUMBER = rb'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'


def _readRaw(path: Path) -> bytes:
    if path.is_file():
        return path.read_bytes()
    gz = path.with_name(path.name + '.gz')
    if gz.is_file():
        return gzip.decompress(gz.read_bytes())
    raise PatchGeometryError(f'mesh file {path} does not exist')


def _splitHeader(data: bytes) -> Tuple[dict, bytes]:
    """Return ({format, class, arch}, body) for an OpenFOAM file."""
    m = re.search(rb'FoamFile\s*\{(.*?)\}', data, re.DOTALL)
    if m is None:
        raise PatchGeometryError('mesh file has no FoamFile header')
    header = {}
    for key in (b'format', b'class', b'arch'):
        km = re.search(key + rb'\s+"?([^";]*)"?\s*;', m.group(1))
        if km:
            header[key.decode()] = km.group(1).decode().strip()
    body = data[m.end():]
    return header, body


def _stripComments(body: bytes) -> bytes:
    body = re.sub(rb'/\*.*?\*/', b' ', body, flags=re.DOTALL)
    return re.sub(rb'//[^\n]*', b' ', body)


def _sizes(header: dict) -> Tuple[str, str]:
    arch = header.get('arch', '')
    label = 'q' if 'label=64' in arch else 'i'
    scalar = 'f' if 'scalar=32' in arch else 'd'
    return label, scalar


def _binaryList(body: bytes, pos: int, code: str) -> Tuple[np.ndarray, int]:
    """Read ``N(<raw bytes>)`` starting at or after ``pos``."""
    m = re.compile(rb'\s*(\d+)\s*\(').match(body, pos)
    if m is None:
        # Skip leading comment / whitespace residue up to the first size.
        m = re.compile(rb'(\d+)\s*\(').search(body, pos)
        if m is None:
            raise PatchGeometryError('binary list size not found')
    n = int(m.group(1))
    start = m.end()
    width = struct.calcsize(code)
    end = start + n * width
    if len(body) < end:
        raise PatchGeometryError('binary list is truncated')
    arr = np.frombuffer(body[start:end], dtype='<' + code, count=n)
    return arr, end + 1  # skip ')'


def _readPoints(path: Path) -> np.ndarray:
    header, body = _splitHeader(_readRaw(path))
    label, scalar = _sizes(header)
    if header.get('format', 'ascii') == 'binary':
        # A binary vectorField is N then N*3 scalars between the parentheses.
        m = re.compile(rb'(\d+)\s*\(').search(body)
        if m is None:
            raise PatchGeometryError(f'{path}: point count not found')
        n = int(m.group(1))
        start = m.end()
        width = struct.calcsize(scalar)
        raw = body[start:start + 3 * n * width]
        if len(raw) != 3 * n * width:
            raise PatchGeometryError(f'{path}: binary points are truncated')
        return np.frombuffer(raw, dtype='<' + scalar).reshape(n, 3).astype(float)
    body = _stripComments(body)
    triples = re.findall(rb'\(\s*(' + _NUMBER + rb')\s+(' + _NUMBER + rb')\s+(' + _NUMBER + rb')\s*\)', body)
    return np.array([[float(a), float(b), float(c)] for a, b, c in triples], dtype=float).reshape(-1, 3)


def _readFaces(path: Path, start: int, count: int) -> List[np.ndarray]:
    """Faces ``start .. start+count-1`` as arrays of point labels."""
    header, body = _splitHeader(_readRaw(path))
    label, _ = _sizes(header)
    if header.get('format', 'ascii') == 'binary' and header.get('class') == 'faceCompactList':
        offsets, pos = _binaryList(body, 0, label)
        flat, _ = _binaryList(body, pos, label)
        return [flat[offsets[i]:offsets[i + 1]] for i in range(start, start + count)]
    if header.get('format', 'ascii') == 'binary':
        raise PatchGeometryError(f'{path}: binary {header.get("class")} is not supported')
    body = _stripComments(body)
    # An ascii faceList: N ( k(a b c ...) ... ). Skip the outer list size.
    outer = re.compile(rb'(\d+)\s*\(').search(body)
    if outer is None:
        raise PatchGeometryError(f'{path}: face count not found')
    result = []
    for i, fm in enumerate(re.compile(rb'(\d+)\s*\(([\d\s]*)\)').finditer(body, outer.end())):
        if i < start:
            continue
        if i >= start + count:
            break
        result.append(np.array([int(t) for t in fm.group(2).split()], dtype=int))
    if len(result) != count:
        raise PatchGeometryError(f'{path}: fewer faces than the boundary file declares')
    return result


def _patchRange(path: Path, patchName: str) -> Optional[Tuple[int, int]]:
    _, body = _splitHeader(_readRaw(path))
    body = _stripComments(body).decode('utf-8', errors='replace')
    m = re.search(r'(?:^|\s)' + re.escape(patchName) + r'\s*\{([^{}]*)\}', body)
    if m is None:
        return None
    entry = m.group(1)
    nf = re.search(r'\bnFaces\s+(\d+)\s*;', entry)
    sf = re.search(r'\bstartFace\s+(\d+)\s*;', entry)
    if nf is None or sf is None:
        raise PatchGeometryError(f'patch {patchName} has no nFaces/startFace in {path}')
    return int(sf.group(1)), int(nf.group(1))


def _faceAreaVectors(points: np.ndarray, faces: List[np.ndarray]) -> np.ndarray:
    """Newell area vectors, 0.5 * sum(p_i x p_(i+1)), one row per face."""
    out = np.zeros((len(faces), 3))
    for i, f in enumerate(faces):
        p = points[f]
        out[i] = 0.5 * np.cross(p, np.roll(p, -1, axis=0)).sum(axis=0)
    return out


def _polyMeshDirs(caseRoot: Path, rname: str) -> List[Path]:
    sub = Path('constant') / rname / 'polyMesh' if rname else Path('constant') / 'polyMesh'
    reconstructed = Path(caseRoot) / sub
    if (reconstructed / 'boundary').is_file():
        return [reconstructed]
    procs = sorted(p / sub for p in Path(caseRoot).glob('processor*') if (p / sub / 'boundary').is_file())
    return procs


def patchAreaVectors(caseRoot, rname: str, patchName: str) -> np.ndarray:
    """Face-area vectors (outward, OpenFOAM convention) of every face of a patch."""
    dirs = _polyMeshDirs(Path(caseRoot), rname)
    if not dirs:
        raise PatchGeometryError('no mesh has been loaded (constant/polyMesh/boundary is missing)')
    found = False
    chunks = []
    for d in dirs:
        rng = _patchRange(d / 'boundary', patchName)
        if rng is None:
            continue
        found = True
        start, count = rng
        if count == 0:
            continue
        points = _readPoints(d / 'points')
        faces = _readFaces(d / 'faces', start, count)
        chunks.append(_faceAreaVectors(points, faces))
    if not found:
        raise PatchGeometryError(f'patch {patchName} is not in the mesh')
    if not chunks:
        raise PatchGeometryError(f'patch {patchName} has no faces')
    return np.vstack(chunks)


def patchPoints(caseRoot, rname: str, patchName: str) -> np.ndarray:
    """The distinct points of every face of a patch (R2-fix5 NCC: sector angle)."""
    dirs = _polyMeshDirs(Path(caseRoot), rname)
    if not dirs:
        raise PatchGeometryError('no mesh has been loaded (constant/polyMesh/boundary is missing)')
    found = False
    chunks = []
    for d in dirs:
        rng = _patchRange(d / 'boundary', patchName)
        if rng is None:
            continue
        found = True
        start, count = rng
        if count == 0:
            continue
        points = _readPoints(d / 'points')
        labels = np.unique(np.concatenate(_readFaces(d / 'faces', start, count)))
        chunks.append(points[labels])
    if not found:
        raise PatchGeometryError(f'patch {patchName} is not in the mesh')
    if not chunks:
        raise PatchGeometryError(f'patch {patchName} has no faces')
    return np.vstack(chunks)


def inwardPatchNormal(caseRoot, rname: str, patchName: str) -> List[float]:
    """Unit normal of the patch pointing INTO the domain.

    Raises PatchGeometryError when the mesh or patch is missing, or when the
    face-area vectors cancel (a closed or folded patch has no single normal).
    """
    sf = patchAreaVectors(caseRoot, rname, patchName)
    total = sf.sum(axis=0)
    magSum = float(np.linalg.norm(sf, axis=1).sum())
    magTotal = float(np.linalg.norm(total))
    if magSum <= 0.0 or magTotal <= 1e-6 * magSum:
        raise PatchGeometryError(
            f'patch {patchName} has no single surface normal (its face normals cancel out)')
    n = -total / magTotal
    return [float(f'{c:.12g}') + 0.0 for c in n]


def patchAreaAndCentre(caseRoot, rname: str, patchName: str) -> Tuple[np.ndarray, np.ndarray]:
    """Summed outward area vector and area-weighted centre of a patch.

    Each face's centre is the mean of its points. That is exact for the
    parallelograms blockMesh writes and only approximate for other polygons,
    but the two patches of a periodic pair are images of each other, so the
    error is the same on both sides and cancels in their difference, which is
    the only thing the callers use.
    """
    dirs = _polyMeshDirs(Path(caseRoot), rname)
    if not dirs:
        raise PatchGeometryError('no mesh has been loaded (constant/polyMesh/boundary is missing)')
    found = False
    areas, centres = [], []
    for d in dirs:
        rng = _patchRange(d / 'boundary', patchName)
        if rng is None:
            continue
        found = True
        start, count = rng
        if count == 0:
            continue
        points = _readPoints(d / 'points')
        faces = _readFaces(d / 'faces', start, count)
        areas.append(_faceAreaVectors(points, faces))
        centres.append(np.array([points[f].mean(axis=0) for f in faces]))
    if not found:
        raise PatchGeometryError(f'patch {patchName} is not in the mesh')
    if not areas:
        raise PatchGeometryError(f'patch {patchName} has no faces')
    sf = np.vstack(areas)
    cf = np.vstack(centres)
    mag = np.linalg.norm(sf, axis=1)
    if mag.sum() <= 0.0:
        raise PatchGeometryError(f'patch {patchName} has zero area')
    return sf.sum(axis=0), (cf * mag[:, None]).sum(axis=0) / mag.sum()


def cyclicRotationAngle(area, nbrArea, axis) -> float:
    """The rotationAngle, in degrees, that v13 computes for a rotational pair.

    A transcription of cyclicTransform::cyclicTransform(name, areas, ...) in
    OpenFOAM-13 src/OpenFOAM/meshes/polyMesh/polyPatches/constraint/cyclic/
    cyclicTransform.C (the `transformType_ == ROTATIONAL` branch, axis given):
    the angle carries the NEIGHBOUR patch onto THIS one, and OpenFOAM's
    sign(0) is +1. A conformal `cyclic` computes this itself; a
    createNonConformalCouples couple does not (its patches have no faces when
    the transform is read) and aborts with "The transformation has not been
    fully specified or calculated" unless the angle is given, while the
    opposite angle couples nothing at all -- every face falls onto the
    nonConformalError patch and the run carries on.
    """
    def unit(v):
        v = np.asarray(v, dtype=float)
        n = float(np.linalg.norm(v))
        if n <= 0.0:
            raise PatchGeometryError('a zero vector has no direction')
        return v / n

    a = unit(axis)
    normal = unit(area)
    negNbrNormal = -unit(nbrArea)
    perp = np.eye(3) - np.outer(a, a)
    nP = unit(perp @ normal)
    nnP = unit(perp @ negNbrNormal)
    theta = float(np.arccos(min(max(float(nP @ nnP), -1.0), 1.0)))
    s = float(np.cross(nP, nnP) @ a)
    angle = -(1.0 if s >= 0.0 else -1.0) * theta
    return float(f'{np.degrees(angle):.10g}') + 0.0


# R5 (2026-10-24): per-face centres of one patch, for a spatial profile written
# as a nonuniform boundary list (boundary_conditions/nonuniform_profile.py).
# Fields are generated on the RECONSTRUCTED mesh (BoundaryCondition.fullPath:
# "no need to handle the data under processors folders"), so only that mesh is
# read; a list sized for one processor's share would be the wrong length.
def patchFaceCentres(caseRoot, rname: str, patchName: str) -> np.ndarray:
    """Face centres of `patchName`, in face order, as OpenFOAM computes them:
    the area-weighted centroid of the triangle fan about the point average
    (face::centre); a triangle is its own centroid."""
    sub = Path('constant') / rname / 'polyMesh' if rname else Path('constant') / 'polyMesh'
    d = Path(caseRoot) / sub
    if not (d / 'boundary').is_file():
        raise PatchGeometryError(f'no reconstructed mesh at {sub} (constant/polyMesh/boundary is missing)')
    rng = _patchRange(d / 'boundary', patchName)
    if rng is None:
        raise PatchGeometryError(f'patch {patchName} is not in the mesh')
    start, count = rng
    if count == 0:
        raise PatchGeometryError(f'patch {patchName} has no faces')
    points = _readPoints(d / 'points')
    out = np.zeros((count, 3))
    for i, f in enumerate(_readFaces(d / 'faces', start, count)):
        p = points[f]
        if len(p) == 3:
            out[i] = p.mean(axis=0)
            continue
        centre = p.mean(axis=0)
        q = np.roll(p, -1, axis=0)
        mags = np.linalg.norm(np.cross(q - p, centre - p), axis=1)
        tc = (p + q + centre) / 3.0
        out[i] = (tc * mags[:, None]).sum(axis=0) / mags.sum() if mags.sum() > 0 else centre
    return out


# ------------------------------------------------- HO3 G5 (plan part 3; module tail)
# A patch's normal, area and centre that FoamMesh measured at export (manifest version 2, patch
# ``geometry``) are used instead of reading the mesh again, while the case's mesh is still the one
# FoamMesh measured and no failed check touches the patch (openfoam/polymesh/handoff_mesh_details.py).
# A null value, a changed mesh or no hand-off file: today's computation, unchanged. Rebound at the
# tail so no cited line moves (FF-H712); callers that import the names at call time get these.
_inwardPatchNormal_from_mesh = inwardPatchNormal
_patchAreaAndCentre_from_mesh = patchAreaAndCentre


def _inwardPatchNormal_carried(caseRoot, rname: str, patchName: str) -> List[float]:
    """Unit normal of the patch pointing INTO the domain: the hand-off file's when it has one."""
    from foamflow.openfoam.polymesh import handoff_mesh_details
    carried = handoff_mesh_details.carriedInwardNormal(caseRoot, rname, patchName)
    if carried is not None:
        return carried
    return _inwardPatchNormal_from_mesh(caseRoot, rname, patchName)


def _patchAreaAndCentre_carried(caseRoot, rname: str, patchName: str) -> Tuple[np.ndarray, np.ndarray]:
    """Summed outward area vector and centre of a patch: the hand-off file's for a planar patch."""
    from foamflow.openfoam.polymesh import handoff_mesh_details
    carried = handoff_mesh_details.carriedAreaAndCentre(caseRoot, rname, patchName)
    if carried is not None:
        return carried
    return _patchAreaAndCentre_from_mesh(caseRoot, rname, patchName)


_inwardPatchNormal_carried.__wrapped__ = _inwardPatchNormal_from_mesh
_patchAreaAndCentre_carried.__wrapped__ = _patchAreaAndCentre_from_mesh
inwardPatchNormal = _inwardPatchNormal_carried
patchAreaAndCentre = _patchAreaAndCentre_carried

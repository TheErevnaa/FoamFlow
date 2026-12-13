#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The mesh details of a FoamMesh hand-off, as FoamFlow uses them (plan part 3, G5).

FoamMesh measures the exported mesh and writes the result into manifest version 2
(``meshDetails``, each region's and zone's volume and bounding box, each patch's
``geometry``, and ``export``: 3D, 2D with its thickness, or a wedge with its axis
and angle). This module answers, for the open case, "what did the file measure?"
so that FoamFlow can use the value instead of reading the mesh again:

* :func:`carriedPatchGeometry` -- a patch's area, outward unit normal and centre,
  used where FoamFlow computes them itself today (``patch_geometry``: the ABL
  inlet's surface-normal direction, the non-conformal rotation angle, the
  translation-vector check);
* :func:`carriedRegionExtent` / :func:`carriedZoneExtent` -- volume, centre and
  bounding box, shown by the zone pickers and offered for initial-field boxes;
* :func:`carriedDimensionality` -- 2D (thickness, normal, the front and back
  patches) or wedge (axis, angle, the wedge patches): an offer, never a setting.

A carried value is used only while it still describes the mesh in the case:

* the region's ``points`` file must still be the file FoamMesh wrote (its sha256
  in ``mesh.files``). Mesh > Scale, Translate or Rotate rewrites it, and then
  every value falls back to today's computation;
* a value of an item whose FoamMesh check failed fills nothing: a patch that is a
  side of a relation FoamMesh's verification failed, and a patch, region or zone
  entry whose own ``check`` failed;
* a null value is "not measured": the caller computes it as today.

No Qt, no FoamMesh import. Nothing here writes a setting.
"""

from __future__ import annotations

import hashlib
import logging
import math
import threading
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from foamflow.openfoam.polymesh import foammesh_handoff as fh

logger = logging.getLogger(__name__)

#: The record's field names of the mesh details (base/boundary/handoff_values.py records them).
FIELD_PATCH_GEOMETRY = 'patchGeometry'
FIELD_REGION_EXTENT = 'regionExtent'
FIELD_ZONE_EXTENT = 'zoneExtent'
FIELD_DIMENSIONALITY = 'dimensionality'

_shaCache: Dict[Tuple[str, int, int], str] = {}
_shaLock = threading.Lock()


# ---------------------------------------------------------------------------------------------- the file
def handoffOf(caseRoot) -> Optional[fh.Handoff]:
    """The accepted hand-off file of the case folder ``caseRoot``, or None."""
    if caseRoot is None:
        return None
    try:
        return fh.load(Path(caseRoot) / 'constant')
    except Exception:  # noqa: BLE001 - an unreadable file is no file
        logger.warning('hand-off file of %s unreadable', caseRoot, exc_info=True)
        return None


def _fileSha(path: Path) -> Optional[str]:
    try:
        st = path.stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _shaLock:
        if key in _shaCache:
            return _shaCache[key]
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
    except OSError:
        return None
    digest = h.hexdigest()
    with _shaLock:
        _shaCache[key] = digest
    return digest


def _pointsEntry(handoff: fh.Handoff, rname: str) -> Optional[Tuple[str, str]]:
    """(relative path, sha256) of the region's points file in ``mesh.files``, or None."""
    files = ((handoff.data.get('mesh') or {}).get('files') or {})
    sub = f'constant/{rname}/polyMesh/' if rname else 'constant/polyMesh/'
    for name in ('points', 'points.gz'):
        info = files.get(sub + name)
        if isinstance(info, dict) and info.get('sha256'):
            return sub + name, str(info['sha256']).lower()
    return None


def meshUnchanged(caseRoot, handoff: fh.Handoff, rname: str) -> bool:
    """Whether the region's ``points`` file in the case is still the one FoamMesh measured.
    False when the file lists no checksum for it, or the case has no such file."""
    entry = _pointsEntry(handoff, rname)
    if entry is None:
        return False
    rel, want = entry
    return _fileSha(Path(caseRoot) / rel) == want


def _checkFailed(entry) -> bool:
    """An entry whose own FoamMesh ``check`` failed (a string, or ``{status, ...}``)."""
    if not isinstance(entry, dict):
        return False
    check = entry.get('check')
    status = check.get('status') if isinstance(check, dict) else check
    return status == fh.FAILED


def failedPatches(handoff: fh.Handoff) -> Set[Tuple[str, str]]:
    """(region, patch) of every patch a failed check touches: the sides of a relation whose
    verification failed, and a patch entry whose own check failed."""
    out: Set[Tuple[str, str]] = set()
    for rel in handoff.relations():
        if rel.get('verification') != fh.FAILED:
            continue
        sides = list(rel.get('exportedPatches') or [])
        owner, neighbour = handoff.relationSides(str(rel.get('id')))
        sides += owner + neighbour
        for side in sides:
            if isinstance(side, dict) and side.get('patch'):
                out.add((fh.toFoamFlowRegion(str(side.get('region', fh.SINGLE_REGION_NAME))), str(side['patch'])))
    for p in handoff.patches():
        if _checkFailed(p):
            out.add((fh.toFoamFlowRegion(str(p.get('region', fh.SINGLE_REGION_NAME))), str(p.get('name'))))
    return out


# ---------------------------------------------------------------------------------------------- patches
def patchGeometryOf(handoff: fh.Handoff, rname: str, patch: str) -> Optional[dict]:
    """``{area, normal, centre, planar}`` the file measured for a patch (each None when not
    measured), or None when it measured none or a failed check touches the patch. No mesh check."""
    if (rname, patch) in failedPatches(handoff):
        return None
    geometry = handoff.patchGeometry(rname, patch)
    if geometry is None:
        return None
    out = {key: geometry.get(key) for key in ('area', 'normal', 'centre', 'planar')}
    if out['normal'] is not None:
        mag = math.sqrt(sum(c * c for c in out['normal']))
        if mag <= 0.0:
            out['normal'] = None
        else:
            out['normal'] = [c / mag for c in out['normal']]
    if out['area'] is not None and out['area'] <= 0.0:
        out['area'] = None
    if all(out[key] is None for key in ('area', 'normal', 'centre')):
        return None
    return out


def carriedPatchGeometry(caseRoot, rname: str, patch: str) -> Optional[dict]:
    """The patch's carried geometry, when the case has an accepted hand-off file, the mesh is
    unchanged since FoamMesh measured it and no failed check touches the patch; else None."""
    handoff = handoffOf(caseRoot)
    if handoff is None or handoff.patch(rname, patch) is None:
        return None
    geometry = patchGeometryOf(handoff, rname, patch)
    if geometry is None or not meshUnchanged(caseRoot, handoff, rname):
        return None
    return geometry


def carriedInwardNormal(caseRoot, rname: str, patch: str) -> Optional[List[float]]:
    """The patch's unit normal pointing INTO the domain (the carried outward normal negated), or None."""
    geometry = carriedPatchGeometry(caseRoot, rname, patch)
    if geometry is None or geometry['normal'] is None:
        return None
    return [float(f'{-c:.12g}') + 0.0 for c in geometry['normal']]


def carriedAreaAndCentre(caseRoot, rname: str, patch: str):
    """(summed outward area vector, centre) of a PLANAR patch, from the file; None otherwise.
    For a planar patch the summed area vector is the area along the normal; a patch that is not
    planar is left to today's computation (its summed vector is shorter than its area)."""
    geometry = carriedPatchGeometry(caseRoot, rname, patch)
    if (geometry is None or geometry['planar'] is not True or geometry['normal'] is None
            or geometry['area'] is None or geometry['centre'] is None):
        return None
    import numpy as np
    return np.asarray(geometry['normal'], dtype=float) * geometry['area'], np.asarray(geometry['centre'], dtype=float)


# ---------------------------------------------------------------------------------------------- regions, zones
def _extent(volume, centre, box) -> Optional[dict]:
    if volume is None and centre is None and box is None:
        return None
    return {'volume': volume, 'centre': centre, 'boundingBox': box}


def regionExtentOf(handoff: fh.Handoff, rname: str) -> Optional[dict]:
    """``{volume, centre, boundingBox}`` the file measured for a region, or None. No mesh check."""
    entry = handoff.region(rname)
    if entry is None or _checkFailed(entry):
        return None
    return _extent(handoff.regionVolume(rname), handoff.regionCentre(rname), handoff.regionBoundingBox(rname))


def zoneExtentOf(handoff: fh.Handoff, rname: str, zname: str, kind: str = 'cellZone') -> Optional[dict]:
    """``{volume, centre, boundingBox}`` the file measured for a cell zone, or None. No mesh check."""
    entry = handoff.zone(rname, zname, kind)
    if entry is None or _checkFailed(entry):
        return None
    volume = handoff.zoneVolume(rname, zname) if kind == 'cellZone' else None
    return _extent(volume, handoff.zoneCentre(rname, zname, kind), handoff.zoneBoundingBox(rname, zname, kind))


def carriedRegionExtent(caseRoot, rname: str) -> Optional[dict]:
    handoff = handoffOf(caseRoot)
    if handoff is None:
        return None
    extent = regionExtentOf(handoff, rname)
    return extent if extent is not None and meshUnchanged(caseRoot, handoff, rname) else None


def carriedZoneExtent(caseRoot, rname: str, zname: str) -> Optional[dict]:
    handoff = handoffOf(caseRoot)
    if handoff is None:
        return None
    extent = zoneExtentOf(handoff, rname, zname)
    return extent if extent is not None and meshUnchanged(caseRoot, handoff, rname) else None


def carriedBoxes(caseRoot, rname: str) -> List[Tuple[str, str, dict]]:
    """[(kind, name, box)] the file measured for a region and its cell zones, mesh unchanged:
    kind 'region' (name = region) or 'cellZone'. The initial-field box offers."""
    handoff = handoffOf(caseRoot)
    if handoff is None or not meshUnchanged(caseRoot, handoff, rname):
        return []
    out = []
    region = regionExtentOf(handoff, rname)
    if region and region['boundingBox']:
        out.append(('region', rname, region['boundingBox']))
    for z in handoff.zones(rname, 'cellZone'):
        extent = zoneExtentOf(handoff, rname, str(z['name']))
        if extent and extent['boundingBox']:
            out.append(('cellZone', str(z['name']), extent['boundingBox']))
    return out


def _fmt(value: float) -> str:
    return f'{value:.6g}'


def describeExtent(extent: Optional[dict]) -> str:
    """One line for a picker's tooltip: 'Volume 0.12 m³; box (0 0 0) to (1 1 1) m (FoamMesh file)'."""
    if not extent:
        return ''
    parts = []
    if extent.get('volume') is not None:
        parts.append(f'Volume {_fmt(extent["volume"])} m³')
    box = extent.get('boundingBox')
    if box:
        lo = ' '.join(_fmt(c) for c in box['min'])
        hi = ' '.join(_fmt(c) for c in box['max'])
        parts.append(f'box ({lo}) to ({hi}) m')
    return ('; '.join(parts) + ' (FoamMesh file)') if parts else ''


# ---------------------------------------------------------------------------------------------- dimensionality
def dimensionalityOf(handoff: fh.Handoff) -> Optional[dict]:
    """``{dimensionality, thickness, normal, axis, angleDegrees, patches}`` for a 2D or wedge mesh,
    else None (3D, or the file does not say). No mesh check."""
    kind = handoff.dimensionality()
    if kind not in ('2D', 'wedge'):
        return None
    return {'dimensionality': kind, 'thickness': handoff.exportThickness(), 'normal': handoff.exportNormal(),
            'axis': handoff.exportAxis(), 'angleDegrees': handoff.exportAngleDegrees(),
            'patches': [list(p) for p in handoff.exportPatches() if p[1]]}


def carriedDimensionality(caseRoot) -> Optional[dict]:
    """The 2D or wedge description of the case's mesh, while every region's mesh is unchanged; else None."""
    handoff = handoffOf(caseRoot)
    if handoff is None:
        return None
    dims = dimensionalityOf(handoff)
    if dims is None:
        return None
    if not all(meshUnchanged(caseRoot, handoff, r) for r in handoff.regionNames()):
        return None
    return dims


# ---------------------------------------------------------------------------------------------- the record
def recordMeshDetails(record, handoff: fh.Handoff) -> int:
    """Record every mesh detail FoamFlow takes from the file (the import summary counts them by
    page): each patch's geometry, each region's and cell zone's extent, and a 2D or wedge
    dimensionality. Items a failed check touches are left out. Returns the count recorded."""
    from foamflow.base.boundary import handoff_values as hv
    count = 0
    for p in handoff.patches():
        rname = fh.toFoamFlowRegion(str(p.get('region', fh.SINGLE_REGION_NAME)))
        name = str(p.get('name'))
        geometry = patchGeometryOf(handoff, rname, name)
        if geometry is None:
            continue
        record.set_filled(handoff.patchStableId(rname, name), FIELD_PATCH_GEOMETRY,
                          {k: geometry[k] for k in ('area', 'normal', 'centre')},
                          target=hv.patch_target(rname, name), page=hv.PAGE_BOUNDARY_CONDITIONS)
        count += 1
    for rname in handoff.regionNames():
        extent = regionExtentOf(handoff, rname)
        if extent is not None:
            entry = handoff.region(rname) or {}
            sid = str(entry['id']) if entry.get('id') else f'region:{rname or fh.SINGLE_REGION_NAME}'
            record.set_filled(sid, FIELD_REGION_EXTENT, extent,
                              target={'kind': 'region', 'region': rname, 'name': rname}, page=hv.PAGE_CELL_ZONES)
            count += 1
        for z in handoff.zones(rname, 'cellZone'):
            zname = str(z['name'])
            extent = zoneExtentOf(handoff, rname, zname)
            if extent is None:
                continue
            record.set_filled(handoff.zoneStableId(rname, zname, 'cellZone'), FIELD_ZONE_EXTENT, extent,
                              target={'kind': hv.TARGET_ZONE, 'region': rname, 'name': zname},
                              page=hv.PAGE_CELL_ZONES)
            count += 1
    dims = dimensionalityOf(handoff)
    if dims is not None:
        page = hv.PAGE_REFERENCE_VALUES if dims['dimensionality'] == '2D' else hv.PAGE_BOUNDARY_CONDITIONS
        record.set_filled(EXPORT_STABLE_ID, FIELD_DIMENSIONALITY, dims,
                          target={'kind': 'export', 'region': '', 'name': 'export'}, page=page)
        count += 1
    return count


#: The record's stable id of the file's ``export`` block (one per file).
EXPORT_STABLE_ID = 'export'

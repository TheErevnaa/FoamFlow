#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offers built from a FoamMesh file's mesh details (plan part 3, G5).

What the file measured becomes an offer the person applies, never a setting the
import makes:

* :func:`dimensionality_offer` -- a 2D mesh: set its front and back patches to
  ``empty``; a wedge: set its two wedge patches to ``wedge`` (the axisymmetric
  set-up). Only the patches not already of that type are listed; the page applies
  them through ``boundary.type.set``;
* :func:`reference_depth` -- a 2D mesh's thickness, the reference depth: the
  Reference Values page offers Area = Length x depth;
* :func:`box_offers` -- the bounding boxes of a region and its cell zones, for an
  initial-field box;
* :func:`zone_tooltip` / :func:`region_tooltip` -- the volume and box a zone
  picker shows.

Every value comes through ``openfoam/polymesh/handoff_mesh_details``: used only
while the mesh is the one FoamMesh measured and no failed check touches it. No Qt.
"""

from __future__ import annotations

from typing import List, Optional

from foamflow.openfoam.polymesh import handoff_mesh_details as hmd

TYPE_FOR_DIMENSIONALITY = {'2D': 'empty', 'wedge': 'wedge'}


def _caseRoot():
    from foamflow.base.selection.derived_op import caseRoot
    return caseRoot()


def dimensionality_offer(caseRoot=None, db=None) -> Optional[dict]:
    """``{dimensionality, type, patches: [{bcid, region, name, type}], pending: [bcid], text}`` for a
    2D or wedge mesh, or None (3D, no file, a changed mesh). ``pending`` are the patches whose type is
    not yet ``type``; an offer with none pending has nothing left to apply."""
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    root = caseRoot if caseRoot is not None else _caseRoot()
    dims = hmd.carriedDimensionality(root)
    if dims is None:
        return None
    target = TYPE_FOR_DIMENSIONALITY[dims['dimensionality']]
    db = db or coredb.CoreDB()
    patches, pending = [], []
    for rname, name in dims['patches']:
        bcid = _bcidOf(db, rname, name)
        if bcid is None:
            continue
        current = BoundaryDB.getBoundaryType(bcid).value
        patches.append({'bcid': int(bcid), 'region': rname, 'name': name, 'type': current})
        if current != target:
            pending.append(int(bcid))
    if not patches:
        return None
    if dims['dimensionality'] == '2D':
        depth = f' {dims["thickness"]:.6g} m deep' if dims.get('thickness') is not None else ''
        text = f'The FoamMesh file says this mesh is 2D{depth}. Its front and back patches take the type Empty.'
    else:
        angle = f' of {dims["angleDegrees"]:.6g}°' if dims.get('angleDegrees') is not None else ''
        text = (f'The FoamMesh file says this mesh is a wedge{angle} (axisymmetric). Its two wedge patches take '
                f'the type Wedge.')
    return {'dimensionality': dims['dimensionality'], 'type': target, 'patches': patches, 'pending': pending,
            'text': text}


def _bcidOf(db, rname: str, name: str):
    for bcid, bcname, _ in db.getBoundaryConditions(rname):
        if bcname == name:
            return bcid
    return None


def reference_depth(caseRoot=None) -> Optional[float]:
    """The 2D mesh's thickness (the reference depth), or None."""
    dims = hmd.carriedDimensionality(caseRoot if caseRoot is not None else _caseRoot())
    if dims is None or dims['dimensionality'] != '2D':
        return None
    return dims.get('thickness')


def reference_area_from_depth(length_text: str, depth: float) -> Optional[str]:
    """Area = Length x depth as text, or None when the length is not a positive number."""
    try:
        length = float(length_text)
    except (TypeError, ValueError):
        return None
    if length <= 0.0 or depth is None or depth <= 0.0:
        return None
    return f'{length * depth:.10g}'


def box_offers(rname: str, caseRoot=None) -> List[dict]:
    """``[{kind, name, label, min: [3 texts], max: [3 texts]}]``: the region's and its cell zones' boxes."""
    out = []
    for kind, name, box in hmd.carriedBoxes(caseRoot if caseRoot is not None else _caseRoot(), rname):
        label = (f'Region {name}' if name else 'The whole region') if kind == 'region' else f'Cell zone {name}'
        out.append({'kind': kind, 'name': name, 'label': label,
                    'min': [f'{c:.10g}' for c in box['min']], 'max': [f'{c:.10g}' for c in box['max']]})
    return out


def zone_tooltip(rname: str, zname: str, caseRoot=None) -> str:
    return hmd.describeExtent(hmd.carriedZoneExtent(caseRoot if caseRoot is not None else _caseRoot(), rname, zname))


def region_tooltip(rname: str, caseRoot=None) -> str:
    return hmd.describeExtent(hmd.carriedRegionExtent(caseRoot if caseRoot is not None else _caseRoot(), rname))


def picker_tooltips(caseRoot=None) -> dict:
    """``{(region, zone name or None): text}`` for every region and cell zone the file measured (the
    file is read once): what the zone pickers show. Empty with no file or a changed mesh."""
    root = caseRoot if caseRoot is not None else _caseRoot()
    handoff = hmd.handoffOf(root)
    if handoff is None:
        return {}
    out = {}
    for rname in handoff.regionNames():
        if not hmd.meshUnchanged(root, handoff, rname):
            continue
        text = hmd.describeExtent(hmd.regionExtentOf(handoff, rname))
        if text:
            out[(rname, None)] = text
        for z in handoff.zones(rname, 'cellZone'):
            text = hmd.describeExtent(hmd.zoneExtentOf(handoff, rname, str(z['name'])))
            if text:
                out[(rname, str(z['name']))] = text
    return out


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# The .foammesh's domain bounds (setup.domain.bounds) are offered for an initial-field box too, after
# the region's and its cell zones' boxes (base/boundary/handoff_setup.py boundsOffer; Q-F5: a .foammesh
# only). Appended so no cited line moves (FF-H712).
_box_offers_noDomain = box_offers


def _box_offers_with_domain(rname: str, caseRoot=None) -> List[dict]:
    out = _box_offers_noDomain(rname, caseRoot)
    try:
        from foamflow.base.boundary import handoff_setup
        bounds = handoff_setup.boundsOffer(caseRoot)
    except Exception:  # noqa: BLE001 - the domain box is optional
        bounds = None
    if bounds is not None:
        out.append({'kind': 'domain', 'name': 'domain', 'label': 'Domain bounds (FoamMesh file)',
                    'min': list(bounds['min']), 'max': list(bounds['max'])})
    return out


_box_offers_with_domain.__wrapped__ = _box_offers_noDomain
box_offers = _box_offers_with_domain

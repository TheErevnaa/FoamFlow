#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Links inside FoamFlow once a rotating zone is known (plan part 3, G6).

FoamFlow knows a rotating zone in two places: a cell zone whose type is MRF
(Cell Zone Conditions: speed in rpm, axis origin and direction) and a moving
cell zone of the dynamic mesh whose motion is a rotation (solid-body
``rotation``: origin, axis, rpm; ``axisRotation``: origin and an omega vector
in rad/s). From them this module offers, never applies:

* :func:`wallZoneOffers` -- for a rotating wall, "use the zone's axis and speed"
  from each rotating zone the wall touches (a face of the wall belongs to a cell
  of the zone);
* :func:`forceZoneOffers` -- for a force monitor, each rotating zone's centre
  and axis (centre of rotation and pitch axis).

An offer is the zone's stored values, as text, exactly as the zone shows them.
A speed is offered only when the zone has one constant speed; a time-varying
speed is not copied (the person enters it). Nothing here writes the store: the
dialog fills its fields and the person saves them through the dialog's own
operation. No Qt.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import List, Optional, Set

logger = logging.getLogger(__name__)

KIND_MRF = 'mrf'
KIND_MOTION = 'motion'


@dataclass(frozen=True)
class RotatingZone:
    czid: str
    region: str
    name: str
    kind: str                      # KIND_MRF or KIND_MOTION
    origin: tuple                  # three texts
    axis: tuple                    # three texts
    rpm: Optional[str] = None      # a constant speed in rpm, or None (time-varying / not stored)
    motion: str = ''               # the motion definition's name (KIND_MOTION)

    @property
    def label(self) -> str:
        where = f'{self.region}:' if self.region else ''
        what = 'MRF' if self.kind == KIND_MRF else (f'motion "{self.motion}"' if self.motion else 'motion')
        return f'{where}{self.name} ({what})'


def _vectorTexts(db, xpath: str) -> tuple:
    return tuple(db.getValue(f'{xpath}/{c}') for c in 'xyz')


def _mrfZones(db, rname: str) -> List[RotatingZone]:
    from foamflow.coredb.cell_zone_db import CellZoneDB, ZoneType
    out = []
    for czid in db.getCellZonesByType(rname, ZoneType.MRF.value):
        x = CellZoneDB.getXPath(czid) + '/mrf'
        rpm = db.getValue(x + '/rotatingSpeed')
        if db.exists(x + '/rotatingSpeedFunction'):
            rpm = None      # the speed is a Function1 of time: not one value to copy
        out.append(RotatingZone(czid=str(czid), region=rname, name=CellZoneDB.getCellZoneName(czid), kind=KIND_MRF,
                                origin=_vectorTexts(db, x + '/rotationAxisOrigin'),
                                axis=_vectorTexts(db, x + '/rotationAxisDirection'), rpm=rpm))
    return out


def _fmt(value: float) -> str:
    return f'{value:.10g}'


def _motionZones(db, rname: str) -> List[RotatingZone]:
    from foamflow.base.dynamic_mesh.dynamic_mesh import DYNAMIC_MESH_PATH, DynamicMesh
    from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
    from foamflow.coredb.cell_zone_db import CellZoneDB
    try:
        element = db.getElement(DYNAMIC_MESH_PATH)
    except Exception:  # noqa: BLE001 - no dynamic mesh block: no moving zone
        return []
    if element is None:
        return []
    try:
        model = DynamicMesh.fromElement(element)
    except Exception:  # noqa: BLE001 - an unreadable block offers nothing
        logger.warning('dynamic mesh not read for the rotating-zone offers', exc_info=True)
        return []
    definitions = model.motionDefinitions
    for rm in model.regionMotions:
        if rm.region == rname:
            definitions = rm.motionDefinitions if rm.enabled else []
            break
    else:
        if model.regionMotions:
            definitions = []
    out = []
    regionZones = {str(czid) for czid, _ in db.getCellZones(rname)}
    for md in definitions:
        for fn in md.motionFunctions:
            if fn.functionType == MotionFunctionType.ROTATION:
                origin = (str(fn.origin.x), str(fn.origin.y), str(fn.origin.z))
                axis = (str(fn.axis.x), str(fn.axis.y), str(fn.axis.z))
                rpm = None if fn.omegaFunction.enabled() else str(fn.rpm)
            elif fn.functionType == MotionFunctionType.AXIS_ROTATION:
                omega = fn.axisOmega.toFloatList()
                mag = math.sqrt(sum(c * c for c in omega))
                if mag <= 0.0:
                    continue
                origin = (str(fn.origin.x), str(fn.origin.y), str(fn.origin.z))
                axis = tuple(_fmt(c / mag) for c in omega)
                rpm = _fmt(mag * 60.0 / (2.0 * math.pi))
            else:
                continue
            for czid in md.cellZones:
                if str(czid) not in regionZones:
                    continue
                out.append(RotatingZone(czid=str(czid), region=rname, name=CellZoneDB.getCellZoneName(czid),
                                        kind=KIND_MOTION, origin=origin, axis=axis, rpm=rpm, motion=md.name))
            break       # the first rotation of a definition is its rotation
    return out


def rotatingZones(rname: Optional[str] = None, db=None) -> List[RotatingZone]:
    """Every MRF zone and every rotating moving zone, of one region or of all."""
    from foamflow.coredb import coredb
    db = db or coredb.CoreDB()
    regions = [rname] if rname is not None else db.getRegions()
    out = []
    for r in regions:
        out += _mrfZones(db, r) + _motionZones(db, r)
    return out


# ---------------------------------------------------------------------------------------------- touching
def zonesTouchingPatch(caseRoot, rname: str, patch: str) -> Optional[Set[str]]:
    """Names of the cell zones a face of the patch belongs to (through the face's owner cell), or
    None when the mesh cannot be read (no case, binary files, a missing file)."""
    if caseRoot is None:
        return None
    from foamflow.services.dynamic_mesh.remesh import polymesh_io as pio
    import numpy as np
    d = pio.mesh_dir(caseRoot, rname)
    try:
        patches = {p.name: p for p in pio._read_boundary(d)}
        p = patches.get(patch)
        if p is None:
            return None
        owner = pio._read_label_file(d, 'owner')
        zones = pio._read_zone_file(d, 'cellZones', 'cellLabels', False)
    except (OSError, ValueError):
        return None
    cells = owner[p.startFace:p.startFace + p.nFaces]
    return {name for name, labels in zones.items() if np.intersect1d(cells, np.asarray(labels)).size}


def _caseRoot():
    from foamflow.base.selection.derived_op import caseRoot
    return caseRoot()


def wallZoneOffers(bcid, db=None, caseRoot=None) -> List[dict]:
    """The rotating-wall offers of a boundary: one per rotating zone of its region that it touches,
    ``{czid, zone, kind, label, origin, axis, speed, touch}``; ``speed`` (rpm text) is None when the
    zone has no constant speed. ``touch`` is True, or None when the mesh could not be read (then every
    rotating zone of the region is offered, labelled so). The region's own zone ('All') touches all."""
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
    db = db or coredb.CoreDB()
    rname = BoundaryDB.getBoundaryRegion(bcid)
    bcname = BoundaryDB.getBoundaryName(bcid)
    zones = rotatingZones(rname, db)
    if not zones:
        return []
    touching = zonesTouchingPatch(caseRoot if caseRoot is not None else _caseRoot(), rname, bcname)
    out = []
    for z in zones:
        if touching is not None and z.name != CELL_ZONE_NAME_FOR_REGION and z.name not in touching:
            continue
        out.append({'czid': z.czid, 'zone': z.name, 'kind': z.kind, 'label': z.label, 'origin': list(z.origin),
                    'axis': list(z.axis), 'speed': z.rpm, 'touch': True if touching is not None else None})
    return out


def forceZoneOffers(region: Optional[str] = None, db=None) -> List[dict]:
    """The force-monitor offers: each rotating zone's centre and axis,
    ``{czid, zone, kind, label, centre, axis}``; of one region when given."""
    return [{'czid': z.czid, 'zone': z.name, 'kind': z.kind, 'label': z.label, 'centre': list(z.origin),
             'axis': list(z.axis)} for z in rotatingZones(region or None, db)]

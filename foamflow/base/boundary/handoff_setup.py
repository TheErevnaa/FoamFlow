#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The set-up block of a .foammesh, as FoamFlow fills and offers it (plan part 3, G5; HO3 W3A).

FoamMesh carries the ``setup`` block of part 1, 9.3 (ids resolved to mesh names by
part 2, R15): rotating parts, the domain and its frame, and the surfaces. This
module answers, for the open case, what each item gives a FoamFlow field:

* **rotating parts** (``setup.rotatingParts``): the cell zone, the centre and the
  axis. Nothing is switched on: the origin and axis fill the MRF fields when the
  person makes the zone an MRF zone (:func:`partForZone`), and are offered to a
  solid-body rotation and to a force monitor. Speed, direction of rotation and MRF
  or sliding mesh are never carried; the person enters them;
* **the domain and frame** (``setup.domain``, ``setup.frame``): the body's extent
  along the flow and projected area fill the reference length and area at import
  (:func:`fillReferenceValues`); the flow axis and the up axis give a force
  monitor's drag and lift directions and pitch axis, the body's centre its centre
  of rotation (:func:`forceOffers`); the bounds are offered as an initial-field
  box; gravity is worked out here when the person asks for it (:func:`gravityOffer`):
  into the ground surface when the file names one, else opposite to the up axis;
* **surfaces** (``setup.surfaces``, patch ``geometry``): an opening's area, normal
  and hydraulic diameter (:func:`openingOffer`: inflow direction and flow rate to
  velocity), a cylindrical surface's axis (:func:`cylinderAxisOffer`: a rotating
  wall's origin and axis), a periodic pair's transform (:func:`periodicOffer`:
  rotation origin, axis and sector copies of the interface).

Owner decision Q-F5 (2026-12-06): the set-up block is read ONLY from a .foammesh.
The .foammesh import marks the case's ``constant/`` (:func:`markSetupSource`); the
plain folder import replaces ``constant/`` and so drops the mark, and then nothing
here gives a value. A carried value is used only while the mesh is still the one
FoamMesh measured (the points checksum, as the mesh details) and only from an item
whose FoamMesh check did not fail. Every vector is in the global frame and every
length in metres (FoamMesh writes the exported mesh's frame).

v13 is the truth for every value written: the MRF zone's ``origin``/``axis``
(MRFZone.C), the forceCoeffs ``CofR``/``liftDir``/``dragDir``/``pitchAxis``
(forceCoeffs.C:161-170), the reference ``lRef``/``Aref`` and the gravity vector
``g``. Nothing here writes a boundary-condition value. No Qt.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import List, Optional, Tuple

from foamflow.openfoam.polymesh import foammesh_handoff as fh

logger = logging.getLogger(__name__)

#: In ``case/constant/``: written by the .foammesh import only (Q-F5). The folder import
#: replaces ``constant/`` and so removes it.
MARKER_FILE_NAME = 'foamflow_setup_source.json'

#: Stable ids of the one-per-file items (a rotating part follows its own ``id``).
DOMAIN_STABLE_ID = 'setup.domain'
FRAME_STABLE_ID = 'setup.frame'

#: Record fields (base/boundary/handoff_values.py).
FIELD_ORIGIN = 'origin'
FIELD_AXIS = 'axis'
FIELD_REFERENCE_LENGTH = 'referenceLength'
FIELD_REFERENCE_AREA = 'referenceArea'      # the same name as handoff_values.FIELD_REFERENCE_AREA
FIELD_FORCE_DIRECTIONS = 'forceDirections'
FIELD_BOUNDS = 'bounds'
FIELD_UP = 'up'
FIELD_OPENING = 'opening'

#: Gravity's magnitude when the field holds a zero vector (standard gravity, as the v13 tutorials).
STANDARD_GRAVITY = 9.81


# ---------------------------------------------------------------------------------------------- text
def fmt(value: float) -> str:
    """A number as the fields show it (the record keeps the same text); -0 shows as 0."""
    value = float(value)
    return f'{value if value != 0.0 else 0.0:.10g}'


def texts(vector) -> List[str]:
    return [fmt(c) for c in vector]


def normalText(text) -> str:
    """A field's text as the record compares it: a number in :func:`fmt`, else unchanged."""
    try:
        return fmt(float(str(text).strip()))
    except (TypeError, ValueError):
        return str(text)


def normalTexts(values) -> List[str]:
    return [normalText(v) for v in values]


def _unit(vector) -> Optional[List[float]]:
    if vector is None:
        return None
    mag = math.sqrt(sum(c * c for c in vector))
    return [c / mag for c in vector] if mag > 0.0 else None


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b) -> List[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _positive(value) -> Optional[float]:
    value = fh._num(value)
    return value if value is not None and value > 0.0 else None


def _refs(value, key: str) -> List[Tuple[str, str]]:
    """``[(FoamFlow region, name)]`` of a resolved reference: ``{region, <key>}`` or a list of them
    (part 2, R15). An unresolved FoamCAD id (a plain string) gives []."""
    items = value if isinstance(value, list) else [value]
    out = []
    for item in items:
        if isinstance(item, dict) and item.get(key):
            out.append((fh.toFoamFlowRegion(str(item.get('region') or fh.SINGLE_REGION_NAME)), str(item[key])))
    return out


# ---------------------------------------------------------------------------------------------- the gate
def markSetupSource(constantPath, sourceName: str = '') -> Path:
    """The .foammesh import marks the case's ``constant/``: its set-up block may be read (Q-F5)."""
    path = Path(constantPath) / MARKER_FILE_NAME
    path.write_text(json.dumps({'source': 'foammesh', 'file': str(sourceName)}, indent=2), encoding='utf-8')
    return path


def setupReadable(caseRoot) -> bool:
    """Whether the case's mesh came from a .foammesh (Q-F5: only then is ``setup`` read)."""
    return caseRoot is not None and (Path(caseRoot) / 'constant' / MARKER_FILE_NAME).is_file()


def _caseRoot():
    from foamflow.base.selection.derived_op import caseRoot
    return caseRoot()


def setupHandoff(caseRoot=None) -> Optional[fh.Handoff]:
    """The hand-off of the open case (or ``caseRoot``) when its ``setup`` may fill fields: the mesh came
    from a .foammesh, the file carries a set-up block, and every region's mesh is still the one FoamMesh
    measured. Else None."""
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    root = caseRoot if caseRoot is not None else _caseRoot()
    if not setupReadable(root):
        return None
    handoff = hmd.handoffOf(root)
    if handoff is None or not handoff.hasSetup():
        return None
    if not all(hmd.meshUnchanged(root, handoff, r) for r in handoff.regionNames()):
        return None
    return handoff


# ---------------------------------------------------------------------------------------------- rotating parts
def partStableId(item: fh.CarriedItem) -> str:
    return item.id or f'rotatingPart:{item.name or "?"}'


def rotatingPartOf(item: fh.CarriedItem) -> Optional[dict]:
    """A usable rotating part as FoamFlow shows it, or None (a failed check, or no zone/centre/axis)."""
    if item.failed:
        return None
    zone = _refs(item.data.get('zone'), 'cellZone')
    origin, axis = item.vector('origin'), _unit(item.vector('axis'))
    if not zone or origin is None or axis is None:
        return None
    rname, zname = zone[0]
    numbers = {key: item.number(key) for key in ('diameter', 'tipRadius', 'hubRadius', 'zoneRadius', 'zoneHeight')}
    blades = item.data.get('bladeCount')
    blades = blades if isinstance(blades, int) and not isinstance(blades, bool) and blades > 0 else None
    hand = item.data.get('bladeHand') if item.data.get('bladeHand') in ('left', 'right') else None
    name = item.name or zname
    return {'sid': partStableId(item), 'id': item.id, 'name': name, 'region': rname, 'zone': zname,
            'origin': texts(origin), 'axis': texts(axis), 'bladeCount': blades, 'bladeHand': hand,
            'walls': _refs(item.data.get('walls'), 'patch'),
            'interface': str(item.data['interface']) if item.data.get('interface') else None,
            **numbers,
            'label': f'{name} ({rname + ":" if rname else ""}{zname})'}


def rotatingParts(caseRoot=None, handoff=None) -> List[dict]:
    """Every usable rotating part of the open case's .foammesh."""
    handoff = handoff if handoff is not None else setupHandoff(caseRoot)
    if handoff is None:
        return []
    return [p for p in (rotatingPartOf(i) for i in handoff.rotatingParts()) if p is not None]


def partForZone(rname: str, zname: str, caseRoot=None) -> Optional[dict]:
    """The rotating part whose cell zone is (rname, zname), or None."""
    for part in rotatingParts(caseRoot):
        if part['region'] == rname and part['zone'] == zname:
            return part
    return None


def describePart(part: dict) -> str:
    """One line: what the file says of the part (shown on the part; nothing of it is a setting)."""
    bits = [f'centre ({" ".join(part["origin"])})', f'axis ({" ".join(part["axis"])})']
    if part.get('bladeCount'):
        bits.append(f'{part["bladeCount"]} blades' + (f', {part["bladeHand"]}-handed' if part.get('bladeHand') else ''))
    for key, label in (('diameter', 'diameter'), ('tipRadius', 'tip radius'), ('hubRadius', 'hub radius')):
        if part.get(key) is not None:
            bits.append(f'{label} {fmt(part[key])} m')
    return f'Rotating part "{part["name"]}" from the FoamMesh file: ' + ', '.join(bits) + '.'


# ---------------------------------------------------------------------------------------------- domain and frame
def _domainItem(handoff) -> Optional[fh.CarriedItem]:
    item = handoff.setupDomain() if handoff is not None else None
    return item if item is not None and item.usable else None


def _up(handoff) -> Optional[List[float]]:
    item = handoff.setupFrame() if handoff is not None else None
    if item is None or item.failed:
        return None
    return _unit(item.vector('up'))


def domainValues(caseRoot=None, handoff=None) -> Optional[dict]:
    """``{flowAxis, up, referenceLength, referenceArea, centre, blockageRatio, bounds, ground}`` the
    domain and frame give (each None when not carried), or None with no usable domain and frame."""
    handoff = handoff if handoff is not None else setupHandoff(caseRoot)
    if handoff is None:
        return None
    item, up = _domainItem(handoff), _up(handoff)
    if item is None and up is None:
        return None
    data = item.data if item is not None else {}
    body = data.get('body') if isinstance(data.get('body'), dict) else {}
    length, area = _positive(body.get('extentAlongFlow')), _positive(body.get('projectedArea'))
    centre = fh._vector(body.get('centre'))
    blockage = fh._num(body.get('blockageRatio'))
    bounds = fh._box(data.get('bounds'))
    return {'flowAxis': _unit(fh._vector(data.get('flowAxis'))), 'up': up,
            'referenceLength': fmt(length) if length is not None else None,
            'referenceArea': fmt(area) if area is not None else None,
            'centre': texts(centre) if centre is not None else None,
            'blockageRatio': blockage,
            'bounds': {'min': texts(bounds['min']), 'max': texts(bounds['max'])} if bounds else None,
            'ground': _refs(data.get('ground'), 'patch')}


def forceDirections(flowAxis, up) -> Optional[dict]:
    """``{drag, lift, pitch}`` unit vectors: drag along the flow axis, lift the up axis made normal to
    it, pitch = lift x drag (motorBike: drag x, lift z, pitch y). None when either is missing or they
    are parallel."""
    drag = _unit(flowAxis)
    if drag is None or up is None:
        return None
    lift = _unit([u - _dot(up, drag) * d for u, d in zip(up, drag)])
    if lift is None:
        return None
    return {'drag': drag, 'lift': lift, 'pitch': _unit(_cross(lift, drag))}


def forceOffers(caseRoot=None) -> List[dict]:
    """What the file offers a force monitor: ``[{label, drag, lift, pitch, centre}]`` (texts; a key is
    None when not carried). The domain (flow axis, up, body centre) first, then each rotating part
    (centre of rotation = its centre, pitch axis = its axis)."""
    handoff = setupHandoff(caseRoot)
    if handoff is None:
        return []
    out = []
    dom = domainValues(handoff=handoff)
    if dom is not None:
        dirs = forceDirections(dom['flowAxis'], dom['up'])
        drag = texts(dirs['drag']) if dirs else (texts(dom['flowAxis']) if dom['flowAxis'] else None)
        offer = {'label': 'Domain: flow axis, up and body centre', 'drag': drag,
                 'lift': texts(dirs['lift']) if dirs else None, 'pitch': texts(dirs['pitch']) if dirs else None,
                 'centre': dom['centre']}
        if any(offer[k] is not None for k in ('drag', 'lift', 'pitch', 'centre')):
            out.append(offer)
    for part in rotatingParts(handoff=handoff):
        out.append({'label': f'Rotating part {part["label"]}: centre and axis', 'drag': None, 'lift': None,
                    'pitch': part['axis'], 'centre': part['origin']})
    return out


def referenceLengthOffers(caseRoot=None) -> List[dict]:
    """``[{label, length}]``: each rotating part's diameter, offered as the reference length when the
    part is the body of interest."""
    return [{'label': f'{p["name"]}: diameter {fmt(p["diameter"])} m', 'length': fmt(p['diameter'])}
            for p in rotatingParts(caseRoot) if p.get('diameter')]


def gravityOffer(current=None, caseRoot=None) -> Optional[dict]:
    """``{vector: [3 texts], basis: 'ground'|'up', text}``: gravity worked out in FoamFlow (plan G5).
    Into the ground surface when the file names one (its outward normal points into the ground),
    else opposite to the up axis; None with neither. The magnitude of ``current`` (three texts) is
    kept; a zero or unreadable vector takes standard gravity."""
    handoff = setupHandoff(caseRoot)
    if handoff is None:
        return None
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    direction, basis = None, None
    dom = domainValues(handoff=handoff)
    for rname, patch in (dom or {}).get('ground') or []:
        geometry = hmd.patchGeometryOf(handoff, rname, patch)
        if geometry and geometry.get('normal') and geometry.get('planar') is not False:
            direction, basis = geometry['normal'], 'ground'
            break
    if direction is None and dom is not None and dom['up'] is not None:
        direction, basis = [-c for c in dom['up']], 'up'
    if direction is None:
        return None
    try:
        mag = math.sqrt(sum(float(c) ** 2 for c in current)) if current else 0.0
    except (TypeError, ValueError):
        mag = 0.0
    mag = mag if mag > 0.0 else STANDARD_GRAVITY
    vector = texts([c * mag for c in direction])
    where = 'into the ground surface' if basis == 'ground' else 'opposite to the up axis'
    return {'vector': vector, 'basis': basis,
            'text': f'From the FoamMesh file: gravity {where}, ({" ".join(vector)}) m/s².'}


def boundsOffer(caseRoot=None) -> Optional[dict]:
    """The domain's bounds as an initial-field box, ``{min, max}`` (texts), or None."""
    dom = domainValues(caseRoot)
    return dom['bounds'] if dom is not None else None


# ---------------------------------------------------------------------------------------------- surfaces
def _surfaceItem(handoff, rname: str, patch: str) -> Optional[fh.CarriedItem]:
    for item in handoff.setupSurfaces():
        if (rname, patch) in _refs(item.data.get('surface'), 'patch'):
            return item
    return None


def openingOffer(rname: str, patch: str, caseRoot=None) -> Optional[dict]:
    """``{area, normal, inward, hydraulicDiameter, text}`` of an opening: the surface item's values,
    and the measured patch geometry for what it does not carry (FoamMesh writes the mesh's values
    over CAD values, part 2 R13). None when neither is usable."""
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    handoff = setupHandoff(caseRoot)
    if handoff is None:
        return None
    item = _surfaceItem(handoff, rname, patch)
    if item is not None and item.failed:
        return None
    geometry = hmd.patchGeometryOf(handoff, rname, patch) or {}
    area = (item.number('area') if item is not None else None) or geometry.get('area')
    normal = _unit(item.vector('normal')) if item is not None else None
    normal = normal or geometry.get('normal')
    dh = item.number('hydraulicDiameter') if item is not None else None
    area = area if area is not None and area > 0.0 else None
    dh = dh if dh is not None and dh > 0.0 else None
    if area is None and normal is None:
        return None
    bits = []
    if area is not None:
        bits.append(f'area {fmt(area)} m²')
    if normal is not None:
        bits.append(f'inward normal ({" ".join(texts([-c for c in normal]))})')
    if dh is not None:
        bits.append(f'hydraulic diameter {fmt(dh)} m')
    return {'area': area, 'normal': texts(normal) if normal else None,
            'inward': texts([-c for c in normal]) if normal else None, 'hydraulicDiameter': dh,
            'text': 'Opening (FoamMesh file): ' + ', '.join(bits) + '.'}


def velocityFromFlowRate(flowRate, area) -> Optional[float]:
    """Mean velocity = volumetric flow rate / area, or None when either is not a positive number."""
    try:
        q = float(flowRate)
    except (TypeError, ValueError):
        return None
    if area is None or area <= 0.0 or q <= 0.0:
        return None
    return q / area


def cylinderAxisOffer(rname: str, patch: str, caseRoot=None) -> Optional[dict]:
    """``{origin, axis}`` (texts) of a cylindrical (non-planar) surface whose axis FoamMesh measured:
    a rotating wall's origin and axis. The origin is the surface's centre, which lies on the axis."""
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    handoff = setupHandoff(caseRoot)
    if handoff is None or (rname, patch) in hmd.failedPatches(handoff):
        return None
    geometry = handoff.patchGeometry(rname, patch) or {}
    axis, centre = _unit(geometry.get('axis')), geometry.get('centre')
    if axis is None or centre is None or geometry.get('planar') is not False:
        return None
    return {'origin': texts(centre), 'axis': texts(axis)}


def periodicOffer(rname: str, patch: str, caseRoot=None) -> Optional[dict]:
    """``{origin, axis, copies}`` (texts) of the rotational periodic transform of the patch's relation:
    the interface dialog's rotation origin, axis and sector copies (360 / angle, only when whole).
    None for no relation, a failed verification, or a transform that is not rotational."""
    handoff = setupHandoff(caseRoot)
    if handoff is None:
        return None
    rel = handoff.relationFor(rname, patch)
    if not rel or rel.get('verification') == fh.FAILED:
        return None
    t = handoff.relationTransform(str(rel.get('id'))) or {}
    if t.get('transform') not in ('rotation', 'rotational'):
        return None
    origin, axis = fh._vector(t.get('rotationCentre')), _unit(fh._vector(t.get('rotationAxis')))
    if origin is None or axis is None:
        return None
    angle = _positive(t.get('rotationAngleDegrees'))
    copies = None
    if angle is not None:
        n = 360.0 / angle
        if abs(n - round(n)) < 1e-6 and round(n) >= 1:
            copies = str(int(round(n)))
    return {'origin': texts(origin), 'axis': texts(axis), 'copies': copies}


# ---------------------------------------------------------------------------------------------- the record
def recordSetup(record, handoff) -> int:
    """Record every set-up value FoamFlow takes from the file, by the item's stable id and the page that
    uses it (the import summary counts them). A failed check records nothing. Returns the count."""
    from foamflow.base.boundary import handoff_values as hv
    count = 0
    for part in rotatingParts(handoff=handoff):
        target = {'kind': hv.TARGET_ROTATING_PART, 'region': part['region'], 'name': part['zone']}
        record.set_filled(part['sid'], FIELD_ORIGIN, part['origin'], target=target, page=hv.PAGE_CELL_ZONES)
        record.set_filled(part['sid'], FIELD_AXIS, part['axis'], target=target, page=hv.PAGE_CELL_ZONES)
        count += 2
    dom = domainValues(handoff=handoff)
    if dom is not None:
        target = {'kind': 'domain', 'region': '', 'name': 'domain'}
        for field, key in ((FIELD_REFERENCE_LENGTH, 'referenceLength'), (FIELD_REFERENCE_AREA, 'referenceArea')):
            if dom[key] is not None:
                record.set_filled(DOMAIN_STABLE_ID, field, dom[key], target=target, page=hv.PAGE_REFERENCE_VALUES)
                count += 1
        dirs = forceDirections(dom['flowAxis'], dom['up'])
        if dirs is not None or dom['centre'] is not None:
            value = {k: texts(v) for k, v in (dirs or {}).items()}
            value['centre'] = dom['centre']
            record.set_filled(DOMAIN_STABLE_ID, FIELD_FORCE_DIRECTIONS, value, target=target, page=hv.PAGE_MONITORS)
            count += 1
        if dom['bounds'] is not None:
            record.set_filled(DOMAIN_STABLE_ID, FIELD_BOUNDS, dom['bounds'], target=target,
                              page=hv.PAGE_INITIALIZATION)
            count += 1
        if dom['up'] is not None:
            record.set_filled(FRAME_STABLE_ID, FIELD_UP, texts(dom['up']),
                              target={'kind': 'frame', 'region': '', 'name': 'frame'}, page=PAGE_GENERAL)
            count += 1
    for item in handoff.setupSurfaces():
        if item.failed:
            continue
        for rname, patch in _refs(item.data.get('surface'), 'patch')[:1]:
            area, normal = _positive(item.data.get('area')), _unit(item.vector('normal'))
            dh = _positive(item.data.get('hydraulicDiameter'))
            if area is None and normal is None and dh is None:
                continue
            record.set_filled(handoff.patchStableId(rname, patch), FIELD_OPENING,
                              {'area': area, 'normal': normal, 'hydraulicDiameter': dh},
                              target=hv.patch_target(rname, patch), page=hv.PAGE_BOUNDARY_CONDITIONS)
            count += 1
    return count


#: The page gravity is offered on.
PAGE_GENERAL = 'General'


def fillReferenceValues(record, db=None) -> List[str]:
    """Fill the reference length and area from the record's domain values (the import fills every
    field that has a carried value, G4). Returns the xpaths written. The caller holds no transaction."""
    from foamflow.coredb import coredb
    from foamflow.coredb.reference_values_db import ReferenceValuesDB
    xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH
    pairs = [(xpath + '/length', record.file_value(DOMAIN_STABLE_ID, FIELD_REFERENCE_LENGTH)),
             (xpath + '/area', record.file_value(DOMAIN_STABLE_ID, FIELD_REFERENCE_AREA))]
    pairs = [(p, v) for p, v in pairs if v is not None]
    if not pairs:
        return []
    db = db or coredb.CoreDB()
    with db:
        for p, v in pairs:
            db.setValue(p, v)
    return [p for p, _ in pairs]


def summaryOf(manifest: dict) -> Optional[dict]:
    """The set-up part of the import summary (G9), from the manifest alone (the summary is built only by
    the .foammesh import, so Q-F5 holds): rotating parts, the domain, the surfaces. None when empty."""
    handoff = fh.Handoff(manifest or {})
    if not handoff.hasSetup():
        return None
    parts = [{k: p[k] for k in ('name', 'region', 'zone', 'origin', 'axis', 'bladeCount', 'diameter')}
             for p in rotatingParts(handoff=handoff)]
    dom = domainValues(handoff=handoff)
    domain = None
    if dom is not None:
        domain = {k: dom[k] for k in ('flowAxis', 'up', 'referenceLength', 'referenceArea', 'centre',
                                      'blockageRatio')}
        domain['flowAxis'] = texts(dom['flowAxis']) if dom['flowAxis'] else None
        domain['up'] = texts(dom['up']) if dom['up'] else None
    surfaces = [f'{r + "/" if r else ""}{p}' for item in handoff.setupSurfaces() if item.usable
                for r, p in _refs(item.data.get('surface'), 'patch')[:1]]
    if not (parts or domain or surfaces):
        return None
    return {'rotatingParts': parts, 'domain': domain, 'surfaces': surfaces}


def summaryLines(setup: Optional[dict]) -> List[str]:
    """The set-up part of the summary as plain lines."""
    if not setup:
        return []
    lines = []
    for p in setup.get('rotatingParts') or []:
        where = f'{p["region"]}:{p["zone"]}' if p.get('region') else p['zone']
        extra = f', {p["bladeCount"]} blades' if p.get('bladeCount') else ''
        lines.append(f'Rotating part "{p["name"]}": cell zone {where}, centre ({" ".join(p["origin"])}), '
                     f'axis ({" ".join(p["axis"])}){extra}. Not switched on: choose MRF or sliding mesh '
                     f'and enter the speed')
    d = setup.get('domain')
    if d:
        if d.get('referenceLength') or d.get('referenceArea'):
            lines.append(f'Reference values: length {d.get("referenceLength") or "-"} m, '
                         f'area {d.get("referenceArea") or "-"} m² (body of the domain)')
        if d.get('flowAxis'):
            lines.append(f'Flow axis ({" ".join(d["flowAxis"])}); offered as a force monitor\'s drag direction')
        if d.get('up'):
            lines.append(f'Up axis ({" ".join(d["up"])}); gravity is offered opposite to it')
        if d.get('blockageRatio') is not None:
            lines.append(f'Blockage ratio of the body: {fmt(d["blockageRatio"])}')
    if setup.get('surfaces'):
        lines.append('Surfaces measured: ' + ', '.join(setup['surfaces']))
    return lines


# ------------------------------------------------- HO3 wave 4 lane W4B (Q-F5 gate for the W3B fills; module tail)
# Lane W3B's setup fills (porous jump lengths, region materials, imported datums, bodies) read the same
# ``setup`` block, so they follow the same gate (owner decision Q-F5): a hand-off read from a case
# folder (``Handoff.path`` set: the loader's file, the dialogs' and the read operations' file) gives its
# setup block only while :func:`setupHandoff` accepts that case (the .foammesh marker is in its
# ``constant/`` and every region's mesh is the one FoamMesh measured); otherwise the same file is used
# without its setup block and without the regions' carried material names. A hand-off built from a
# manifest in memory (the .foammesh import's own summary and the re-import's old file) is the import's
# own, so it is used as it is. Appended so no cited line moves (FF-H712).
def _caseRootOfHandoff(handoff) -> Optional[Path]:
    path = getattr(handoff, 'path', None)
    if path is None:
        return None
    path = Path(path)
    constant = path.parent
    return constant.parent if constant.name == 'constant' else None


def setupGated(handoff: Optional[fh.Handoff]) -> Optional[fh.Handoff]:
    """``handoff`` when its setup block may be read (Q-F5), else the same file without it (and without
    the regions' carried materials); None stays None. A hand-off with no case path is returned as it is."""
    if handoff is None or not handoff.hasSetup() and not _carriesRegionMaterial(handoff):
        return handoff
    root = _caseRootOfHandoff(handoff)
    if root is None:
        return handoff
    try:
        if setupHandoff(root) is not None:
            return handoff
    except Exception:  # noqa: BLE001 - an unreadable case gives no setup
        logger.debug('setup gate could not read the case', exc_info=True)
    return withoutSetup(handoff)


def _carriesRegionMaterial(handoff) -> bool:
    return any(isinstance(r, dict) and r.get('material') for r in handoff.data.get('regions') or [])


def withoutSetup(handoff: fh.Handoff) -> fh.Handoff:
    """The same hand-off without its setup block and without the regions' carried material names."""
    data = dict(handoff.data)
    data['setup'] = {'version': (handoff.data.get('setup') or {}).get('version', 1)} \
        if isinstance(handoff.data.get('setup'), dict) else {'version': 1}
    data['regions'] = [{k: v for k, v in r.items() if k != 'material'} if isinstance(r, dict) else r
                       for r in handoff.data.get('regions') or []]
    out = fh.Handoff(data, None)
    out.gatedFrom = getattr(handoff, 'path', None)
    return out

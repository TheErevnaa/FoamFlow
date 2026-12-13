#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The rotor of a .foammesh rotating part: its interface and its walls (plan part 3, G5; HO3 W4A).

A rotating part (``setup.rotatingParts[]``) names its cell zone, its ``walls`` (the rotor's own
surfaces, resolved by FoamMesh to ``[{region, patch}]``) and its ``interface`` (the relation id of
the sliding interface between the zone and the stationary mesh, part 1 3.1: exported as a
``nonConformalCyclic`` pair with a coincident transform).

Owner decision 2026-12-06 (DECISIONS.md, HO3):

* **The rotor interface is coupled non-conformally whenever the file carries both sides**, whatever
  the person later chooses (MRF or sliding mesh). A pair FoamMesh already coupled (its exported
  patches are ``nonConformalCyclic``) arrives paired by the loader; its type is recorded as filled
  from the relation (reset arrow, G7). A pair whose two sides arrive as ordinary patches is made an
  Interface pair here (internal interface, transform none) and is always written as a v13
  non-conformal couple (``createNonConformalCouples``, non_conformal_interface.py), even when the
  two sides match face for face, because a cyclic cannot slide (:func:`forcedPairs`).
* **The rotor walls follow the person's choice.** Nothing is switched on by the import. When the
  person makes the part's zone an MRF zone (``cell_zones.condition.set``), each rotor wall is set
  stationary in the rotating frame: v13 ``MRFnoSlip`` (MRFnoSlipFvPatchVectorField; MRFZone.C:157
  "Walls rotating in the MRF region should have the MRFnoSlip boundary condition"). v13 MRFZone
  reads no static-boundaries list (``nonRotatingPatches`` is gone, MRFZone.C:176-177 reads only
  origin and axis besides the zone and omega): a wall that stays still in the zone keeps its plain
  no-slip, so the static-boundaries list of older OpenFOAM is the set of walls NOT given MRFnoSlip.
  When the person moves the zone as a sliding mesh (a solid-body motion of the zone on the
  Dynamic Mesh page, any ``dynamic_mesh.*`` write), each rotor wall moves with the mesh:
  ``movingWallVelocity`` (v13 incompressibleFluid/propeller/0/U, "propeller.*"). When the choice
  goes away, a wall still holding the value FoamFlow set returns to a stationary wall.

Every applied value is recorded (handoff_values.set_filled, field ``rotorWallMotion`` on the patch's
stable id, page Boundary Conditions): the wall dialog shows a reset arrow, the import summary lists
the walls, and a re-import keeps the person's own choice (mesh/foammesh_reimport.py, W4A block). A
wall the person set otherwise is left alone (its record is flagged changed).

No Qt.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Set, Tuple

from foamflow.openfoam.polymesh import foammesh_handoff as fh

logger = logging.getLogger(__name__)

#: The record's field of a rotor wall's motion (value: one of the motions below).
FIELD_ROTOR_WALL = 'rotorWallMotion'

STATIONARY = 'stationaryWall'
MRF_NO_SLIP = 'mrfNoSlip'          # commands/boundary/wall.py MRF; u.py _constructMRFnoSlip
MESH_MOTION = 'meshMotion'         # commands/boundary/wall.py MESH; u.py _constructMovingWallVelocity

CHOICE_MRF = 'mrf'
CHOICE_SLIDING = 'sliding'

_MOTION_OF_CHOICE = {CHOICE_MRF: MRF_NO_SLIP, CHOICE_SLIDING: MESH_MOTION}
_VELOCITY = '/wall/velocity/wallMotion'

Side = Tuple[str, str]


# ---------------------------------------------------------------------------------------------- the interface
def _sides(handoff: fh.Handoff, rel: dict) -> List[Side]:
    from foamflow.base.boundary.handoff_jumps import relationSides
    return relationSides(handoff, rel)


def rotorInterfaces(handoff: Optional[fh.Handoff]) -> List[dict]:
    """Each rotating part's interface that the file carries on both sides:
    ``[{part, relation, sides: [(rname, patch), (rname, patch)], coupled}]``. ``coupled`` when both
    exported sides are ``nonConformalCyclic`` (FoamMesh made the couple). A relation whose FoamMesh
    verification failed gives nothing (it pairs nothing, as every relation)."""
    if handoff is None:
        return []
    from foamflow.base.boundary import handoff_setup
    out = []
    for part in handoff_setup.rotatingParts(handoff=handoff):
        rid = part.get('interface')
        rel = handoff.relation(str(rid)) if rid else None
        if not rel or rel.get('verification') == fh.FAILED:
            continue
        sides = _sides(handoff, rel)
        if len(sides) != 2 or any(handoff.patch(r, p) is None for r, p in sides):
            continue
        coupled = all(handoff.meshType(r, p) == 'nonConformalCyclic' for r, p in sides)
        out.append({'part': part, 'relation': str(rid), 'sides': sides, 'coupled': coupled})
    return out


def applyRotorInterfaces(boundaries: Dict[str, Dict[str, dict]], handoff: Optional[fh.Handoff]) -> Tuple[list, list]:
    """The loader, before the regions are written: every rotor interface on both sides is coupled.

    A pair FoamMesh coupled (``nonConformalCyclic``) and the loader paired keeps its type and is
    marked filled from the relation (recorded, reset arrow). Two ordinary patches become an
    Interface pair (internal interface, coupled to each other), written as a non-conformal couple
    (:func:`forcedPairs`). Returns (typed [(rname, name, type)], notices)."""
    from foamflow.base.boundary.handoff_values import BASIS_RELATION
    from foamflow.coredb.boundary_db import BoundaryType
    typed, notices = [], []
    for item in rotorInterfaces(handoff):
        pair = []
        for rname, name in item['sides']:
            b = (boundaries.get(rname) or {}).get(name)
            if b is None:
                break
            pair.append((rname, name, b))
        if len(pair) != 2:
            continue
        (ra, na, a), (rb, nb, b) = pair
        kinds = {getattr(x.get('bctype'), 'value', x.get('bctype')) for x in (a, b)}
        if item['coupled']:
            if kinds == {BoundaryType.NON_CONFORMAL_CYCLIC.value} and a.get('couple') is b:
                for rname, name, x in pair:
                    x['hintBasis'] = BASIS_RELATION
                    typed.append((rname, name, BoundaryType.NON_CONFORMAL_CYCLIC.value))
            else:
                notices.append(f'Rotor interface of "{item["part"]["name"]}": the two non-conformal sides '
                               f'{na} and {nb} are not paired in the mesh; they are left as they are.')
            continue
        if ra != rb:
            notices.append(f'Rotor interface of "{item["part"]["name"]}": {na} and {nb} lie in two regions; '
                           'FoamFlow couples a rotor interface within one region only, so it is left as it is.')
            continue
        if handoff.meshType(ra, na) not in ('patch', 'wall') or handoff.meshType(rb, nb) not in ('patch', 'wall'):
            continue
        for rname, name, x in pair:
            x['bctype'] = BoundaryType.INTERFACE
            x['hintBasis'] = BASIS_RELATION
            typed.append((rname, name, BoundaryType.INTERFACE.value))
        a['couple'], b['couple'] = b, a
    return typed, notices


def forcedPairs(caseRoot=None) -> Set[frozenset]:
    """The rotor interfaces of the open case whose two sides arrived as ordinary patches: always
    written as a non-conformal couple (a sliding interface cannot be a cyclic, and the decision makes
    the MRF case the same). Each as frozenset({patch, patch}) (one region per pair)."""
    from foamflow.base.boundary import handoff_setup
    try:
        root = caseRoot if caseRoot is not None else handoff_setup._caseRoot()
        key = _stamp(root)
        if key is not None and _FORCED_CACHE.get('key') == key:
            return set(_FORCED_CACHE['value'])
        handoff = handoff_setup.setupHandoff(root)
    except Exception:  # noqa: BLE001 - no readable hand-off: nothing forced
        return set()
    value = {frozenset(p for _r, p in item['sides']) for item in rotorInterfaces(handoff) if not item['coupled']}
    _FORCED_CACHE.update(key=key, value=value)
    return set(value)


_FORCED_CACHE: dict = {}


def _stamp(root) -> Optional[tuple]:
    """What forcedPairs depends on, by modification time (the marker, the hand-off file, the points):
    the field writers ask once per patch pair and field, and the check hashes the points."""
    if root is None:
        return None
    from pathlib import Path
    constant = Path(root) / 'constant'
    files = [constant / handoff_setupMarker(), constant / fh.HANDOFF_FILE_NAME]
    files += sorted(constant.glob('polyMesh/points*')) + sorted(constant.glob('*/polyMesh/points*'))
    out = [str(root)]
    for f in files:
        try:
            out.append((str(f), f.stat().st_mtime_ns))
        except OSError:
            out.append((str(f), None))
    return tuple(out)


def handoff_setupMarker() -> str:
    from foamflow.base.boundary.handoff_setup import MARKER_FILE_NAME
    return MARKER_FILE_NAME


# ---------------------------------------------------------------------------------------------- the choice
def _czid(db, rname: str, zname: str) -> Optional[str]:
    for czid, name in db.getCellZones(rname):
        if name == zname:
            return str(czid)
    return None


def _slidingZones(rname: str) -> Set[str]:
    """czids moved by a solid-body motion on the region's Dynamic Mesh settings (a sliding mesh)."""
    try:
        from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType
        from foamflow.commands.dynamic_mesh import model, rules
        root = model.shared()
    except Exception:  # noqa: BLE001 - no dynamic-mesh model: no sliding mesh
        return set()
    motion = root
    if len(rules.region_names()) > 1:
        motion = root.motionForRegion(rname) if hasattr(root, 'motionForRegion') else None
    if motion is None or getattr(motion, 'motionType', None) != MotionType.MOVING_CELL_ZONE:
        return set()
    return {str(cz) for md in motion.motionDefinitions for cz in md.cellZones}


def choiceOf(db, part: dict) -> Optional[str]:
    """``'mrf'`` when the part's zone is an MRF zone, ``'sliding'`` when a solid-body motion moves it,
    else None (the person has chosen nothing)."""
    from foamflow.coredb.cell_zone_db import CellZoneDB, ZoneType
    czid = _czid(db, part['region'], part['zone'])
    if czid is None:
        return None
    if db.getValue(CellZoneDB.getXPath(czid) + '/zoneType') == ZoneType.MRF.value:
        return CHOICE_MRF
    if czid in _slidingZones(part['region']):
        return CHOICE_SLIDING
    return None


# ---------------------------------------------------------------------------------------------- the walls
def wallMotion(db, xpath: str) -> Optional[str]:
    """The motion a wall boundary holds: 'stationaryWall', or the moving-wall motion; None for a
    boundary that is not a wall."""
    from foamflow.coredb.boundary_db import BoundaryType
    if not db.exists(xpath) or db.getValue(xpath + '/physicalType') != BoundaryType.WALL.value:
        return None
    if db.getValue(xpath + _VELOCITY + '/type') != 'movingWall':
        return STATIONARY
    return db.getValue(xpath + _VELOCITY + '/movingWall/motion')


def writeWallMotion(db, xpath: str, motion: str, zone: str = '') -> None:
    """Set a wall's motion (the leaves commands/boundary/wall.py writes). The MRF zone is written only
    where its leaf exists and the region has more than one MRF zone (v13 MRFZoneName)."""
    if motion == STATIONARY:
        db.setValue(xpath + _VELOCITY + '/type', STATIONARY)
        return
    db.setValue(xpath + _VELOCITY + '/type', 'movingWall')
    db.setValue(xpath + _VELOCITY + '/movingWall/motion', motion)
    if motion == MRF_NO_SLIP and zone and db.exists(xpath + _VELOCITY + '/movingWall/mrfZone'):
        db.setValue(xpath + _VELOCITY + '/movingWall/mrfZone', zone)


def forget(record, stable_id: str, field: str) -> bool:
    """Drop one recorded field (the value no longer comes from the file's part). True when it did."""
    entry = getattr(record, '_entries', {}).get(stable_id)
    if not entry or field not in entry['fields']:
        return False
    del entry['fields'][field]
    if not entry['fields']:
        del record._entries[stable_id]
    return True


def syncRotorWalls(db=None, record=None, caseRoot=None) -> List[dict]:
    """Make every rotor wall follow the person's choice for its part (inside the caller's transaction).

    For each wall of each rotating part: the person's own setting is kept (a recorded wall whose
    motion differs from the recorded value is flagged changed and never touched again until reset);
    otherwise the wall takes MRFnoSlip (MRF), the mesh motion (sliding mesh) or, when there is no
    choice and the wall still holds the value FoamFlow set, a stationary wall again. Returns the walls
    written ``[{region, patch, motion}]``. Saves the record when it changed."""
    from foamflow.base.boundary import handoff_setup, handoff_values as hv
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    handoff = handoff_setup.setupHandoff(caseRoot)
    if handoff is None:
        return []
    record = record if record is not None else hv.for_case()
    if record is None:
        return []
    db = db or coredb.CoreDB()
    written, dirty = [], False
    for part in handoff_setup.rotatingParts(handoff=handoff):
        choice = choiceOf(db, part)
        want = _MOTION_OF_CHOICE.get(choice)
        for rname, patch in part.get('walls') or []:
            xpath = BoundaryDB.getXPathByName(rname, patch)
            current = wallMotion(db, xpath)
            if current is None:
                continue
            sid = handoff.patchStableId(rname, patch)
            filled = record.file_value(sid, FIELD_ROTOR_WALL)
            if filled is not None:
                if record.is_changed(sid, FIELD_ROTOR_WALL):
                    if current == filled:           # set back by hand: unchanged again
                        record.mark_changed(sid, FIELD_ROTOR_WALL, False)
                        dirty = True
                    else:
                        continue
                elif current != filled:             # the person set the wall otherwise
                    record.mark_changed(sid, FIELD_ROTOR_WALL, True)
                    dirty = True
                    continue
            if want is None:
                if filled is not None:
                    if current != STATIONARY:
                        writeWallMotion(db, xpath, STATIONARY)
                        written.append({'region': rname, 'patch': patch, 'motion': STATIONARY})
                    forget(record, sid, FIELD_ROTOR_WALL)
                    dirty = True
                continue
            if current != want:
                writeWallMotion(db, xpath, want, part['zone'])
                written.append({'region': rname, 'patch': patch, 'motion': want})
            if filled != want:
                record.set_filled(sid, FIELD_ROTOR_WALL, want, target=hv.patch_target(rname, patch),
                                  page=hv.PAGE_BOUNDARY_CONDITIONS)
                dirty = True
    if dirty:
        record.save()
    return written


def safeSync(db=None) -> List[dict]:
    """:func:`syncRotorWalls` for an operation's hook: never fails the person's own save."""
    try:
        return syncRotorWalls(db)
    except Exception:  # noqa: BLE001 - the zone/motion is saved; only the walls did not follow
        logger.warning('rotor walls did not follow the rotating part choice', exc_info=True)
        return []


def rotorWallOf(rname: str, patch: str, caseRoot=None) -> Optional[dict]:
    """The rotating part whose wall (rname, patch) is, with the motion the record holds for it:
    ``{part, motion, changed}``; None for a wall of no part."""
    from foamflow.base.boundary import handoff_setup, handoff_values as hv
    handoff = handoff_setup.setupHandoff(caseRoot)
    if handoff is None:
        return None
    for part in handoff_setup.rotatingParts(handoff=handoff):
        if (rname, patch) in (part.get('walls') or []):
            record = hv.for_case()
            sid = handoff.patchStableId(rname, patch)
            return {'part': part, 'sid': sid,
                    'motion': record.file_value(sid, FIELD_ROTOR_WALL) if record is not None else None,
                    'changed': bool(record is not None and record.is_changed(sid, FIELD_ROTOR_WALL))}
    return None


# ---------------------------------------------------------------------------------------------- the summary
def summaryOf(manifest: dict) -> Optional[dict]:
    """The rotor part of the import summary (G9), from the manifest alone: each part's interface and
    walls. None when no part names either."""
    handoff = fh.Handoff(manifest or {})
    from foamflow.base.boundary import handoff_setup
    parts = handoff_setup.rotatingParts(handoff=handoff)
    interfaces = {i['part']['sid']: i for i in rotorInterfaces(handoff)}
    out = []
    for part in parts:
        item = interfaces.get(part['sid'])
        walls = [f'{r + "/" if r else ""}{p}' for r, p in part.get('walls') or []]
        if item is None and not walls:
            continue
        out.append({'name': part['name'],
                    'interface': [f'{r + "/" if r else ""}{p}' for r, p in item['sides']] if item else None,
                    'walls': walls})
    return {'rotors': out} if out else None


def summaryLines(rotor: Optional[dict]) -> List[str]:
    lines = []
    for r in (rotor or {}).get('rotors') or []:
        if r.get('interface'):
            lines.append(f'Rotor "{r["name"]}": interface {" and ".join(r["interface"])} coupled non-conformally '
                         '(for MRF and sliding mesh alike)')
        if r.get('walls'):
            lines.append(f'Rotor "{r["name"]}": walls {", ".join(r["walls"])} follow the choice: MRF gives MRFnoSlip, '
                         'a sliding mesh gives movingWallVelocity; nothing is switched on until you choose')
    return lines

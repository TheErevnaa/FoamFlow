#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fan and porous-jump surfaces of a FoamMesh hand-off (plan part 3, G5; HO3 wave 3 lane W3B).

A fan or a porous jump is a named internal surface. FoamMesh splits it at export into a coupled
pair of patches (Q15, decided by the user 2026-12-06: FoamFlow never splits the mesh), writes a
relation of kind ``jump`` with its ``jumpKind`` (``fan`` or ``porous``) and the surface's entry in
``setup.jumpSurfaces`` (area, centre, normal measured from the mesh, the thickness FoamCAD sent).

What FoamFlow fills from it:

* the pair arrives coupled (the loader pairs it by identity, as every relation);
* ``fan`` -> the Fan boundary type on both patches; ``porous`` -> the Porous Jump type on both
  (:func:`applyJumpTypes`, run by the loader before the regions are written). These are boundary
  types filled from the file: recorded with the patch's stable id (``boundaryType``), so the reset
  arrow (``boundary.type.reset``) and the re-import rule of the boundary type apply to them;
* the ``thickness``, when FoamCAD knew it -> the porous jump's length (v13
  ``porousBafflePressure`` keyword ``length``, porousBafflePressureFvPatchField.C:68, stored as
  ``porousJump/porousMediaThickness``) on both patches (:func:`fillLengths`), recorded as
  ``porousJumpLength``;
* the ``normal`` -> shown in the fan dialog (the direction the fan blows along); its sign is the
  person's choice (``fan/reverseDirection``), nothing is filled from it.

No pressure rise, fan curve or loss coefficient is carried: the person enters them, and FoamFlow's
existing checks for a missing value apply. A relation whose FoamMesh verification failed pairs
nothing (``Handoff.partner``), and a jump surface whose own check failed fills nothing.

FoamFlow writes ``fanPressureJump`` and ``porousBafflePressure`` with ``patchType cyclic``
(openfoam/boundary_conditions/p.py). A pair FoamMesh exported in the non-conformal form
(``nonConformalCyclic``, R19) is therefore left as a Non-Conformal Cyclic pair and named in the
loader's notices; it is not typed.

No Qt, no FoamMesh import.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from foamflow.openfoam.polymesh import foammesh_handoff as fh

logger = logging.getLogger(__name__)

#: The record's field of the porous jump length filled from the carried thickness.
FIELD_POROUS_LENGTH = 'porousJumpLength'
#: FoamFlow's boundary type of each jump kind.
JUMP_TYPES = {'fan': 'fan', 'porous': 'porousJump'}
LENGTH_XPATH = '/porousJump/porousMediaThickness'

Side = Tuple[str, str]


def _side(value) -> Optional[Side]:
    if isinstance(value, dict) and value.get('patch'):
        return fh.toFoamFlowRegion(str(value.get('region', fh.SINGLE_REGION_NAME))), str(value['patch'])
    return None


def relationSides(handoff: fh.Handoff, rel: dict) -> List[Side]:
    """The patches of a relation: its ``exportedPatches``, else the owner and neighbour sides' patches."""
    sides = [s for s in (_side(e) for e in rel.get('exportedPatches') or []) if s]
    if not sides:
        owner, neighbour = handoff.relationSides(str(rel.get('id')))
        sides = [s for s in (_side(e) for e in owner + neighbour) if s]
    out = []
    for s in sides:
        if s not in out:
            out.append(s)
    return out


def itemSides(item: fh.CarriedItem) -> List[Side]:
    """The patches a ``setup.jumpSurfaces`` item names: ``surface`` resolved by FoamMesh to
    ``[{region, patch}]`` (a single dict accepted), and ``patches`` when given. An unresolved
    FoamCAD surface id (a plain string) names no patch."""
    out = []
    for key in ('surface', 'patches'):
        value = item.data.get(key)
        for v in (value if isinstance(value, list) else [value]):
            s = _side(v)
            if s and s not in out:
                out.append(s)
    return out


def _fmt(value: float) -> str:
    return format(float(value), '.12g')


def jumpSurfaces(handoff: Optional[fh.Handoff]) -> List[dict]:
    """Every jump surface of the file, one entry each:

    ``{relation, kind, sides, name, normal, area, centre, thickness, failed, reason, paired}``

    ``relation`` is the jump relation's id (None for a ``setup.jumpSurfaces`` item that names no
    relation of the file); ``kind`` 'fan' / 'porous' (the relation's ``jumpKind``, else the item's
    ``kind``); ``sides`` the two patches; ``failed`` when the relation's verification or the item's
    own check failed (``reason`` FoamMesh's); ``paired`` when the loader pairs the two sides."""
    if handoff is None:
        return []
    items = [i for i in handoff.jumpSurfaces()]
    used = set()
    out = []
    for rel in handoff.relationsOfKind(fh.RELATION_JUMP):
        rid = str(rel.get('id') or '')
        sides = relationSides(handoff, rel)
        item = None
        for n, it in enumerate(items):
            if n in used:
                continue
            if str(it.data.get('relation') or '') == rid or (sides and set(itemSides(it)) & set(sides)):
                item = it
                used.add(n)
                break
        out.append(_entry(handoff, rid, rel, sides, item))
    for n, it in enumerate(items):
        if n not in used:
            out.append(_entry(handoff, None, None, itemSides(it), it))
    return out


def _entry(handoff, rid, rel, sides, item) -> dict:
    kind = handoff.jumpKind(rid) if rid else None
    if kind is None and item is not None and item.get('kind') in fh.JUMP_KINDS:
        kind = str(item.get('kind'))
    failed, reason = False, ''
    if rel is not None and rel.get('verification') == fh.FAILED:
        failed, reason = True, str(rel.get('verificationReason') or '')
    if item is not None and item.failed:
        failed, reason = True, reason or item.reason
    paired = bool(len(sides) == 2 and not failed and handoff.partner(*sides[0]) == sides[1])
    thickness = item.number('thickness') if item is not None else None
    name = (item.name if item is not None else None) or (str(rel.get('name')) if rel and rel.get('name') else None) \
        or (sides[0][1] if sides else (rid or '?'))
    return {'relation': rid, 'kind': kind, 'sides': list(sides), 'name': name,
            'normal': item.vector('normal') if item is not None else None,
            'area': item.number('area') if item is not None else None,
            'centre': item.vector('centre') if item is not None else None,
            'thickness': thickness if thickness is not None and thickness > 0 else None,
            'failed': failed, 'reason': reason, 'paired': paired}


# ------------------------------------------------------------------------------------- the loader
def applyJumpTypes(boundaries: Dict[str, Dict[str, dict]], handoff: Optional[fh.Handoff]) -> Tuple[list, list]:
    """Before the regions are written: each paired jump surface's two boundaries take the Fan or
    Porous Jump type (``boundaries`` is the loader's {region: {patch: boundary dict}}; each pair was
    already made a coupled Cyclic pair from the file's relation). Returns (typed [(rname, name, type)],
    notices) -- a non-conformal pair is named in the notices and left as it is."""
    from foamflow.base.boundary.handoff_values import BASIS_RELATION
    from foamflow.coredb.boundary_db import BoundaryType
    typed, notices = [], []
    for j in jumpSurfaces(handoff):
        if j['failed'] or not j['paired'] or j['kind'] not in JUMP_TYPES:
            continue
        pair = []
        for rname, name in j['sides']:
            b = (boundaries.get(rname) or {}).get(name)
            if b is None:
                break
            pair.append((rname, name, b))
        if len(pair) != 2:
            continue
        kinds = {getattr(b.get('bctype'), 'value', b.get('bctype')) for _, _, b in pair}
        if kinds == {BoundaryType.NON_CONFORMAL_CYCLIC.value}:
            notices.append(f'{"Fan" if j["kind"] == "fan" else "Porous jump"} "{j["name"]}": the pair is '
                           'non-conformal (nonConformalCyclic); FoamFlow writes the fan and porous-jump conditions '
                           'on a cyclic pair only, so it is left as a Non-Conformal Cyclic pair.')
            continue
        if kinds != {BoundaryType.CYCLIC.value}:
            continue
        bctype = BoundaryType(JUMP_TYPES[j['kind']])
        for rname, name, b in pair:
            b['bctype'] = bctype
            b['hintBasis'] = BASIS_RELATION     # filled from the file's relation: recorded, reset arrow
            typed.append((rname, name, bctype.value))
    return typed, notices


def fillLengths(record, handoff: Optional[fh.Handoff], db=None) -> int:
    """After the regions are written: each porous jump with a carried thickness gets it as the
    length of both its patches (when they hold the Porous Jump type), recorded as
    ``porousJumpLength`` by the patch's stable id. Returns the count of patches filled."""
    from foamflow.base.boundary import handoff_values as hv
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB
    if handoff is None:
        return 0
    db = db or coredb.CoreDB()
    count = 0
    for j in jumpSurfaces(handoff):
        if j['failed'] or not j['paired'] or j['kind'] != 'porous' or j['thickness'] is None:
            continue
        value = _fmt(j['thickness'])
        for rname, name in j['sides']:
            xpath = BoundaryDB.getXPathByName(rname, name)
            if not db.exists(xpath) or db.getValue(xpath + '/physicalType') != JUMP_TYPES['porous']:
                continue
            db.setValue(xpath + LENGTH_XPATH, value)
            record.set_filled(handoff.patchStableId(rname, name), FIELD_POROUS_LENGTH, value,
                              target=hv.patch_target(rname, name), page=hv.PAGE_BOUNDARY_CONDITIONS)
            count += 1
    return count


# ------------------------------------------------------------------------------------- the dialogs
def jumpOf(rname: str, name: str, handoff: Optional[fh.Handoff] = None) -> Optional[dict]:
    """The jump surface the boundary (rname, name) is a side of, in the open case's file, or None."""
    if handoff is None:
        handoff = fh.current()
    for j in jumpSurfaces(handoff):
        if (rname, name) in j['sides']:
            return j
    return None


def fileLength(rname: str, name: str) -> Optional[str]:
    """The porous jump length the file gave the boundary (rname, name), or None."""
    from foamflow.base.boundary import handoff_values as hv
    record = hv.for_case()
    if record is None:
        return None
    sid = record.find(hv.TARGET_PATCH, rname, name)
    return record.file_value(sid, FIELD_POROUS_LENGTH) if sid is not None else None


def normalText(j: Optional[dict]) -> Optional[str]:
    """The carried normal of a jump surface as text, or None."""
    n = (j or {}).get('normal')
    return None if n is None else '(' + ', '.join(_fmt(v) for v in n) + ')'


# ------------------------------------------------- HO3 wave 4 lane W4B (Q-F5 gate; module tail)
# The jump surfaces' setup values (thickness, normal, area, centre of ``setup.jumpSurfaces``) are read
# only when the case's setup block may be read (owner decision Q-F5, base/boundary/handoff_setup.py
# setupGated): a case whose mesh did not come from a .foammesh still pairs and types a jump relation
# (the relation is mesh data), but no length is filled from it. Appended so no cited line moves (FF-H712).
_jumpSurfaces_ungated = jumpSurfaces


def _jumpSurfaces_gated(handoff: Optional[fh.Handoff]) -> List[dict]:
    from foamflow.base.boundary import handoff_setup
    return _jumpSurfaces_ungated(handoff_setup.setupGated(handoff))


_jumpSurfaces_gated.__wrapped__ = _jumpSurfaces_ungated
jumpSurfaces = _jumpSurfaces_gated
# ------------------------------------------------- HO3 wave 4 lane W4A (non-conformal jumps; module tail)
# Owner decision 2026-12-06 (night, W3B question 1): BUILD the writer for fan and porous-jump pairs on
# non-conformal interfaces; v13 supports them. v13 incompressibleFluid/TJunctionFan (Allrun-NCC,
# system/createNonConformalCouplesDict): the two nonConformalCyclic patches the utility makes carry
#     p { type fanPressureJump; patchType nonConformalCyclic; jump uniform 0; value uniform 0; ... }
# (fanPressureJump and porousBafflePressure are jumpCyclic fields; nonConformalCyclicFvPatch derives
# from cyclicFvPatch, nonConformalCyclicFvPatch.H:58-61), every other field the constraint type
# nonConformalCyclic, and the original surfaces (fan0/fan1, type wall) wall conditions.
# So a jump pair FoamMesh exported non-conformally (both exported sides nonConformalCyclic, paired by
# the loader) now takes the Fan / Porous Jump type like a cyclic pair; the field writer follows the
# mesh patch type (openfoam/boundary_conditions/boundary_condition.py, W4A block) and the polyMesh
# boundary keeps FoamMesh's nonConformalCyclic (Boundary.build keeps every hand-off patch's type).
# The notice is gone. Appended so no cited line moves (FF-H712).
def _applyJumpTypes_W4A(boundaries: Dict[str, Dict[str, dict]], handoff: Optional[fh.Handoff]) -> Tuple[list, list]:
    from foamflow.base.boundary.handoff_values import BASIS_RELATION
    from foamflow.coredb.boundary_db import BoundaryType
    typed, notices = [], []
    coupledKinds = ({BoundaryType.CYCLIC.value}, {BoundaryType.NON_CONFORMAL_CYCLIC.value})
    for j in jumpSurfaces(handoff):
        if j['failed'] or not j['paired'] or j['kind'] not in JUMP_TYPES:
            continue
        pair = []
        for rname, name in j['sides']:
            b = (boundaries.get(rname) or {}).get(name)
            if b is None:
                break
            pair.append((rname, name, b))
        if len(pair) != 2:
            continue
        kinds = {getattr(b.get('bctype'), 'value', b.get('bctype')) for _, _, b in pair}
        if kinds not in coupledKinds:
            continue
        bctype = BoundaryType(JUMP_TYPES[j['kind']])
        for rname, name, b in pair:
            b['bctype'] = bctype
            b['hintBasis'] = BASIS_RELATION     # filled from the file's relation: recorded, reset arrow
            typed.append((rname, name, bctype.value))
    return typed, notices


def nonConformalJumpSides(handoff: Optional[fh.Handoff]) -> List[Side]:
    """The sides of every jump surface FoamMesh exported non-conformally (both nonConformalCyclic)."""
    out = []
    for j in jumpSurfaces(handoff):
        if not j['failed'] and j['paired'] and len(j['sides']) == 2 \
                and all(handoff.meshType(r, p) == 'nonConformalCyclic' for r, p in j['sides']):
            out.extend(j['sides'])
    return out


_applyJumpTypes_W4A.__wrapped__ = applyJumpTypes
applyJumpTypes = _applyJumpTypes_W4A

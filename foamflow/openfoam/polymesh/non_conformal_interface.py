#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Interface pairs that OpenFOAM v13 must couple non-conformally.

An Interface pair (internal / rotational / translational periodic) is written
as a v13 ``cyclic`` when its two patches match face for face. When they do not
-- different face counts -- v13 has one way to couple them: a non-conformal
cyclic made by ``createNonConformalCouples`` (OpenFOAM-13
applications/utilities/mesh/manipulation/createNonConformalCouples). That
utility leaves both original patches in place, as ordinary patches, and adds

  * ``<couple>_on_<A>`` / ``<couple>_on_<B>``  type nonConformalCyclic
  * ``nonConformalError_on_<A>`` / ``..._<B>`` type nonConformalError

with zero faces; the solver's mesh stitcher fills them every time the mesh is
read. With ``fields yes`` it also adds the constraint entries for those four
patches to every field it finds.

So the GUI's share is:

  * polyMesh/boundary: A and B stay type ``patch`` (no neighbourPatch /
    transform) -- ``Boundary._generateInterfaceCyclic``;
  * the fields: A and B take ordinary non-coupled conditions (the part of each
    patch the other side does not cover is a wall), and the four added patches
    take their constraint type -- ``nonConformalFieldEntries``;
  * system[/<region>]/createNonConformalCouplesDict, and running the utility
    once, before the first run -- ``CaseGenerator._createNonConformalCouples``.

A pair is non-conformal when its face counts differ on the serial mesh, or when
the mesh already carries a nonConformalCyclic whose originalPatch is one of the
pair (the utility has run; the counts of the ORIGINAL patches never change).
"""

import re
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.coredb.region_db import RegionDB

COUPLE_PREFIX = 'nonConformalCouple_'
NON_CONFORMAL_PATCH_TYPES = ('nonConformalCyclic', 'nonConformalError', 'nonConformalProcessorCyclic')
# createNonConformalCouples.C:166-175: a couple whose two regions differ gets this patch type by default.
REGION_COUPLE_PATCH_TYPE = 'nonConformalMappedWall'
_CYCLIC_MODES = {
    InterfaceMode.INTERNAL_INTERFACE.value: 'none',
    InterfaceMode.ROTATIONAL_PERIODIC.value: 'rotational',
    InterfaceMode.TRANSLATIONAL_PERIODIC.value: 'translational',
}


class MoveUpdate(Enum):
    """nonConformalCyclicPolyPatch::moveUpdate (nonConformalCyclicPolyPatch.C:50-54, 92-105)."""
    ALWAYS = 'always'
    DETECT = 'detect'
    NEVER = 'never'


def optionalLeaf(db, xpath: str, default: str) -> str:
    """A minOccurs=0 leaf, or its default when a project saved before it existed lacks it."""
    return db.getValue(xpath) if db.exists(xpath) else default


def boundaryFile(caseRoot, rname: str) -> Path:
    sub = Path('constant') / rname / 'polyMesh' if rname else Path('constant') / 'polyMesh'
    return Path(caseRoot) / sub / 'boundary'


def readBoundaryEntries(path) -> Dict[str, Dict[str, str]]:
    """{patch: {keyword: raw value}} from a polyMesh/boundary file (flat entries only)."""
    try:
        text = Path(path).read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return {}
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.DOTALL)
    text = re.sub(r'//[^\n]*', '', text)
    entries = {}
    for m in re.finditer(r'(?:^|\s)([A-Za-z_][\w.\-:]*)\s*\{([^{}]*)\}', text):
        if m.group(1) == 'FoamFile':
            continue
        entries[m.group(1)] = {k: v.strip() for k, v in re.findall(r'(\w+)\s+([^;]*);', m.group(2))}
    return entries


def coupleName(a: str, b: str) -> str:
    return f'{COUPLE_PREFIX}{a}_{b}'


def isNonConformal(entries: Dict[str, Dict[str, str]], a: str, b: str) -> bool:
    for e in entries.values():
        if e.get('type') == 'nonConformalCyclic' and e.get('originalPatch') in (a, b):
            return True
    try:
        return int(entries[a]['nFaces']) != int(entries[b]['nFaces'])
    except (KeyError, TypeError, ValueError):
        return False


def interfacePairs(db, rname: str) -> List[dict]:
    """Every periodic/internal Interface pair of the region, each pair once."""
    pairs, seen = [], set()
    for bcid, name in BoundaryDB.getBoundaryConditionsByType(BoundaryType.INTERFACE, rname):
        xpath = BoundaryDB.getXPath(bcid)
        mode = db.getValue(xpath + '/interface/mode')
        if mode not in _CYCLIC_MODES:
            continue
        cpid = db.getValue(xpath + '/coupledBoundary')
        if not cpid or cpid == '0':
            continue
        nbr = BoundaryDB.getBoundaryName(cpid)
        if name in seen or nbr in seen:
            continue
        seen.update((name, nbr))
        pairs.append({'patches': (name, nbr), 'xpath': xpath, 'transform': _CYCLIC_MODES[mode]})
    return pairs


def nonConformalPairs(db, rname: str, caseRoot) -> List[dict]:
    entries = readBoundaryEntries(boundaryFile(caseRoot, rname))
    return [p for p in interfacePairs(db, rname) if isNonConformal(entries, *p['patches'])]


def nonConformalOriginals(db, rname: str, caseRoot) -> set:
    out = {n for p in nonConformalPairs(db, rname, caseRoot) for n in p['patches']}
    for p in nonConformalRegionPairs(db, caseRoot):
        out.update(s['patch'] for s in (p['owner'], p['neighbour']) if s['region'] == rname)
    return out


def regionInterfacePairs(db) -> List[dict]:
    """Every Region Interface pair that joins two DIFFERENT regions, each pair once.

    The first side met is the owner (createNonConformalCouples.C:203 "owner" /
    "neighbour" sub-dictionaries); the regions are walked in project order, so
    the owner of a pair never changes between two generations.
    """
    pairs, seen = [], set()
    for rname in db.getRegions():
        for bcid, name in BoundaryDB.getBoundaryConditionsByType(BoundaryType.INTERFACE, rname):
            xpath = BoundaryDB.getXPath(bcid)
            if db.getValue(xpath + '/interface/mode') != InterfaceMode.REGION_INTERFACE.value:
                continue
            cpid = db.getValue(xpath + '/coupledBoundary')
            if not cpid or cpid == '0':
                continue
            nbrRegion, nbr = BoundaryDB.getBoundaryRegion(cpid), BoundaryDB.getBoundaryName(cpid)
            if nbrRegion == rname or (rname, name) in seen or (nbrRegion, nbr) in seen:
                continue
            seen.update(((rname, name), (nbrRegion, nbr)))
            pairs.append({'owner': {'region': rname, 'patch': name},
                          'neighbour': {'region': nbrRegion, 'patch': nbr}, 'xpath': xpath})
    return pairs


def _regionPairNonConformal(caseRoot, pair: dict) -> bool:
    o, n = pair['owner'], pair['neighbour']
    eo = readBoundaryEntries(boundaryFile(caseRoot, o['region']))
    en = readBoundaryEntries(boundaryFile(caseRoot, n['region']))
    for entries, side in ((eo, o), (en, n)):
        for e in entries.values():
            if e.get('type') in NON_CONFORMAL_PATCH_TYPES + (REGION_COUPLE_PATCH_TYPE,) \
                    and e.get('originalPatch') == side['patch']:
                return True
    try:
        return int(eo[o['patch']]['nFaces']) != int(en[n['patch']]['nFaces'])
    except (KeyError, TypeError, ValueError):
        return False


def nonConformalRegionPairs(db, caseRoot) -> List[dict]:
    return [p for p in regionInterfacePairs(db) if _regionPairNonConformal(caseRoot, p)]


def regionCoupleName(pair: dict) -> str:
    o, n = pair['owner'], pair['neighbour']
    return coupleName(f"{o['region']}_{o['patch']}", f"{n['region']}_{n['patch']}")


def regionCoupleSpec(db, pair: dict) -> dict:
    """One owner / neighbour entry of the multi-region createNonConformalCouplesDict.

    patchFields are read by the utility for the fields it finds in each region
    (createNonConformalCouples.C:260): a field a region does not have is skipped.
    The cross-region patch is a nonConformalMappedWall, which has no constraint
    patch field of its own, so each field is given the condition its Region
    Interface wall carries elsewhere -- coupledTemperature on T, valued with the owning region's initial temperature (as in the v13
    misalignedDuct tutorial), no-slip U, fixedFluxPressure p and p_rgh.
    """
    moveUpdate = optionalLeaf(db, pair['xpath'] + '/interface/moveUpdate', MoveUpdate.ALWAYS.value)
    spec = {}
    for side in ('owner', 'neighbour'):
        s = {'region': pair[side]['region'], 'patch': pair[side]['patch']}
        if moveUpdate != MoveUpdate.ALWAYS.value:
            s['moveUpdate'] = moveUpdate
        s['patchFields'] = {
            'T': {'type': 'coupledTemperature',
                  'value': f"uniform {RegionDB.getRegionProperties(pair[side]['region']).initialTemperature:.10g}"},
            'U': {'type': 'noSlip'},
            'p': {'type': 'fixedFluxPressure'},
            'p_rgh': {'type': 'fixedFluxPressure'},
        }
        spec[side] = s
    spec['transform'] = 'none'; _mrmpCouplePatchFields(pair, spec)  # noqa: E702
    return spec


def regionCouplesDictText(couples: Dict[str, dict]) -> str:
    def write(d, ind):
        out = ''
        for k, v in d.items():
            if isinstance(v, dict):
                out += f'{ind}{k}\n{ind}{{\n{write(v, ind + "    ")}{ind}}}\n'
            else:
                out += f'{ind}{k:<16}{v};\n'
        return out

    return ('FoamFile\n{\n    format      ascii;\n    class       dictionary;\n'
            '    object      createNonConformalCouplesDict;\n}\n\n'
            'fields          yes;\n\n'
            f'nonConformalCouples\n{{\n{write(couples, "    ")}}}\n')


def regionDictPath(caseRoot) -> Path:
    return Path(caseRoot) / 'system' / 'createNonConformalCouplesDict'


def pendingRegionCouples(db, caseRoot) -> Optional[Dict[str, dict]]:
    """The cross-region couples still to be created, or None when there are none."""
    out = {}
    for pair in nonConformalRegionPairs(db, caseRoot):
        o = pair['owner']
        name = regionCoupleName(pair)
        if f"{name}_on_{o['patch']}" not in readBoundaryEntries(boundaryFile(caseRoot, o['region'])):
            out[name] = regionCoupleSpec(db, pair)
    return out or None


def coupleSpec(db, rname: str, caseRoot, pair: dict) -> dict:
    """One `nonConformalCouples` entry of createNonConformalCouplesDict.

    rotational: the angle is computed from the mesh (see
    patch_geometry.cyclicRotationAngle -- the utility needs it and the wrong
    sign couples nothing). translational: the vector entered for the pair's
    first patch, which is v13's `separation` of that patch (centre of this
    patch minus centre of the neighbour; cyclicTransform.C sets
    separation_ = ctr - nbrCtr).
    """
    a, b = pair['patches']
    spec = {'patches': [a, b], 'transform': pair['transform']}
    xpath = pair['xpath']
    if pair['transform'] == 'rotational':
        from foamflow.openfoam.polymesh.patch_geometry import patchAreaAndCentre, cyclicRotationAngle
        axis = db.getVector(xpath + '/interface/rotationAxisDirection')
        spec['rotationAxis'] = axis
        spec['rotationCentre'] = db.getVector(xpath + '/interface/rotationAxisOrigin')
        areaA, _ = patchAreaAndCentre(caseRoot, rname, a)
        areaB, _ = patchAreaAndCentre(caseRoot, rname, b)
        unitAxis = np.asarray(axis, dtype=float) / float(np.linalg.norm(axis))
        if all(float(np.linalg.norm(v - (v @ unitAxis) * unitAxis)) <= 1e-9 * float(np.linalg.norm(v))
               for v in (areaA, areaB)):
            # Both faces face along the axis, like impeller's sliding annuli: no
            # sideways component to measure an angle from, and none is needed --
            # they are coplanar images of each other.
            spec['rotationAngle'] = 0.0
        else:
            spec['rotationAngle'] = cyclicRotationAngle(areaA, areaB, axis)
    elif pair['transform'] == 'translational':
        spec['separation'] = db.getVector(xpath + '/interface/translationVector')
    moveUpdate = optionalLeaf(db, xpath + '/interface/moveUpdate', MoveUpdate.ALWAYS.value)
    if moveUpdate != MoveUpdate.ALWAYS.value:
        # v13's default is always; leaving it out keeps today's dictionary byte for byte.
        spec['moveUpdate'] = moveUpdate
    return spec


def patchAngularSpan(caseRoot, rname: str, patch: str, axis, centre) -> float:
    """Degrees of arc the patch covers about the axis through `centre` (0 when it is a line).

    The smallest arc that holds every point: 360 minus the largest empty gap
    between the points' azimuths. Face centres would understate it by a face.
    """
    from foamflow.openfoam.polymesh.patch_geometry import patchPoints
    a = np.asarray(axis, dtype=float)
    a = a / float(np.linalg.norm(a))
    pts = patchPoints(caseRoot, rname, patch) - np.asarray(centre, dtype=float)
    pts = pts - np.outer(pts @ a, a)
    radius = np.linalg.norm(pts, axis=1)
    pts = pts[radius > 1e-9 * max(float(radius.max()), 1e-300)]
    if len(pts) < 2:
        return 0.0
    e1 = pts[0] / np.linalg.norm(pts[0])
    e2 = np.cross(a, e1)
    ang = np.sort(np.degrees(np.arctan2(pts @ e2, pts @ e1)))
    gaps = np.append(np.diff(ang), 360.0 - (ang[-1] - ang[0]))
    return float(360.0 - gaps.max())


def rotationalCopies(db, rname: str, caseRoot, pair: dict, spec: dict) -> int:
    """How many couples a rotational pair needs (GG-231 b).

    v13 incompressibleFluid/impeller couples the 30 degree sector's sliding
    annuli with 360/30 = 12 couples: In0 (none) and In30 .. In330. The rotor
    face passes every sector position as it turns, and a position without a
    couple leaves its faces on nonConformalError. The two annuli lie in one
    plane, so the angle cyclicRotationAngle returns for them is 0 -- the
    sector angle is the arc the patch covers about the axis. A pair whose
    own angle is not 0 (the two sides of a sector) keeps its single couple.
    The user's count (Interface dialog) wins over the derived one.
    """
    if pair['transform'] != 'rotational' or abs(spec.get('rotationAngle', 0.0)) > 1e-6:
        return 1
    try:
        override = int(optionalLeaf(db, pair['xpath'] + '/interface/rotationalCopies', '0'))
    except ValueError:
        override = 0
    if override > 0:
        return override
    from foamflow.openfoam.polymesh.patch_geometry import PatchGeometryError
    try:
        span = patchAngularSpan(caseRoot, rname, pair['patches'][0], spec['rotationAxis'], spec['rotationCentre'])
    except PatchGeometryError:
        return 1
    if span <= 0.0:
        return 1
    ratio = 360.0 / span
    n = int(round(ratio))
    return n if n >= 2 and abs(ratio - n) <= 0.05 * n else 1


def _angleTag(angle: float) -> str:
    return f'{angle:.10g}'.replace('-', 'm').replace('.', 'p')


def coupleSpecs(db, rname: str, caseRoot, pair: dict) -> Dict[str, dict]:
    """Every couple of one pair, keyed by its createNonConformalCouplesDict name.

    One couple, named nonConformalCouple_<A>_<B>, unless the pair is a
    rotational sector (rotationalCopies). Then that name is the unrotated
    couple (transform none, like impeller's In0) and each other copy is
    named by its angle -- nonConformalCouple_<A>_<B>_rot30 -- so a copy is
    the same couple whatever the count was when it was made, and
    pendingCouples finds it in the mesh by name instead of adding it again.
    """
    a, b = pair['patches']
    spec = coupleSpec(db, rname, caseRoot, pair)
    n = rotationalCopies(db, rname, caseRoot, pair, spec)
    if n <= 1:
        return {coupleName(a, b): spec}
    out = {}
    for k in range(n):
        angle = float(f'{360.0 * k / n:.10g}')
        copy = {'patches': [a, b]}
        if k == 0:
            copy['transform'] = 'none'
        else:
            copy.update(transform='rotational', rotationAxis=spec['rotationAxis'],
                        rotationCentre=spec['rotationCentre'], rotationAngle=angle)
        if 'moveUpdate' in spec:
            copy['moveUpdate'] = spec['moveUpdate']
        out[coupleName(a, b) if k == 0 else f'{coupleName(a, b)}_rot{_angleTag(angle)}'] = copy
    return out


def couplesDictText(couples: Dict[str, dict]) -> str:
    def fmt(v):
        if isinstance(v, (list, tuple)):
            return '(' + ' '.join(fmt(x) for x in v) + ')'
        if isinstance(v, float):
            return f'{v:.10g}'
        return str(v)

    body = ''
    for name, spec in couples.items():
        body += f'    {name}\n    {{\n'
        for k, v in spec.items():
            body += f'        {k:<16}{fmt(v)};\n'
        body += '    }\n'
    return ('FoamFile\n{\n    format      ascii;\n    class       dictionary;\n'
            '    object      createNonConformalCouplesDict;\n}\n\n'
            'fields          yes;\n\n'
            f'nonConformalCouples\n{{\n{body}}}\n')


def dictPath(caseRoot, rname: str) -> Path:
    return Path(caseRoot) / 'system' / rname / 'createNonConformalCouplesDict' if rname \
        else Path(caseRoot) / 'system' / 'createNonConformalCouplesDict'


def pendingCouples(db, rname: str, caseRoot) -> Optional[Dict[str, dict]]:
    """The couples still to be created in this region, or None when there are none."""
    entries = readBoundaryEntries(boundaryFile(caseRoot, rname))
    out = {}
    for pair in interfacePairs(db, rname):
        a, b = pair['patches']
        if not isNonConformal(entries, a, b):
            continue
        for name, spec in coupleSpecs(db, rname, caseRoot, pair).items():
            if f'{name}_on_{a}' not in entries:
                out[name] = spec
    return out or None


def nonConformalFieldEntries(boundaryPath, field: Optional[str] = None, pointField: bool = False, rname=None) -> Dict[str, dict]:
    """Entries every field needs for the patches the utility added.

    A cross-region couple's patch (nonConformalMappedWall) has no constraint
    patch field, so with ``field`` named it takes the condition regionCoupleSpec
    asks the utility for; without, it is left to the caller.
    """
    out = {}
    for name, e in readBoundaryEntries(boundaryPath).items():
        if e.get('type') in NON_CONFORMAL_PATCH_TYPES:
            out[name] = {'type': e['type']}
        elif e.get('type') == REGION_COUPLE_PATCH_TYPE and field:
            if field.split('.')[0] == 'T' and not pointField:
                out[name] = _mrmpCoupledTEntry(field, e, rname)
            else:
                out[name] = originalPatchEntry(field, pointField)
    return out


def originalPatchEntry(field: str, pointField: bool) -> dict:
    """A non-coupled condition for an original patch of a non-conformal pair.

    Where the two sides overlap the stitcher moves the faces onto the
    nonConformalCyclic patches; what is left of the original patch is the
    part the other side does not cover, i.e. a wall. So: no-slip velocity,
    fixed zero displacement for point fields, a computed turbulent viscosity/
    diffusivity, fixedFluxPressure for p_rgh (as in the v13 misalignedDuct
    tutorial's createNonConformalCouplesDict) and zero gradient elsewhere.
    """
    base = field.split('.')[0]
    if pointField:
        return {'type': 'fixedValue', 'value': 'uniform (0 0 0)'} if base.startswith('point') \
            else {'type': 'zeroGradient'}
    if base == 'U':
        return {'type': 'noSlip'}
    if base in ('nut', 'alphat', 'mut', 'kappat'):
        return {'type': 'calculated', 'value': '$internalField'}
    if base == 'p_rgh':
        return {'type': 'fixedFluxPressure'}
    return {'type': 'zeroGradient'}


# --------------------------------------------------------------------------- #
# MRMP (FF-0841): a cross-region couple follows the interface-temperature rule of
# v13/euler_bc_policy.interface_temperature. A multiphaseEuler side has no T and no U,
# only T.<phase> / U.<phase>: each T.<phase> is multiphaseCoupledTemperature and each
# U.<phase> no-slip (wallBoiling 0/fluid). A side facing a multiphaseEuler region
# names T.<its primary phase> in Tnbr (wallBoiling 0/solid/T:25). A compressibleVoF
# side keeps the mixture T coupled and its T.<phase> calculated (VoFcoolingCylinder2D).
# --------------------------------------------------------------------------- #
def _regionPhaseNames(rname) -> List[str]:
    from foamflow.coredb.material_db import MaterialDB
    mids = [RegionDB.getMaterial(rname)] + list(RegionDB.getSecondaryMaterials(rname))
    return [MaterialDB.getOpenfoamName(m) for m in mids if m]


def _mrmpCouplePatchFields(pair: dict, spec: dict) -> None:
    from foamflow.openfoam.v13.euler_bc_policy import interface_temperature, is_multiphase_euler
    for side, other in (('owner', 'neighbour'), ('neighbour', 'owner')):
        rname, nbr = pair[side]['region'], pair[other]['region']
        fields = spec[side]['patchFields']
        tType, tNbr = interface_temperature(rname, nbr)
        if tNbr != 'T':
            fields['T']['Tnbr'] = tNbr
        if is_multiphase_euler(rname=rname):
            for ph in _regionPhaseNames(rname):
                fields[f'T.{ph}'] = {'type': tType, 'Tnbr': tNbr, 'value': fields['T']['value']}
                fields[f'U.{ph}'] = {'type': 'noSlip'}
        elif RegionDB.isCompressibleVoFRegion(rname):
            for ph in _regionPhaseNames(rname):
                fields[f'T.{ph}'] = {'type': 'calculated', 'value': fields['T']['value']}


def _mrmpCoupledTEntry(field: str, entry: dict, rname) -> dict:
    """The T / T.<phase> condition of a cross-region couple patch of region ``rname``."""
    if rname is None:
        return {'type': 'coupledTemperature', 'value': '$internalField'}
    from foamflow.openfoam.v13.euler_bc_policy import interface_temperature, is_multiphase_euler
    if '.' in field and not is_multiphase_euler(rname=rname):
        return {'type': 'calculated', 'value': '$internalField'}   # a VoF phase temperature
    tType, tNbr = interface_temperature(rname, entry.get('neighbourRegion'))
    out = {'type': tType, 'value': '$internalField'}
    if tNbr != 'T':
        out['Tnbr'] = tNbr
    return out


# ------------------------------------------------- HO3 wave 4 lane W4A (rotor interface; module tail)
# Owner decision 2026-12-06: the rotor interface of a .foammesh rotating part is coupled
# non-conformally whenever the file carries both sides, whatever the person chooses (MRF or sliding
# mesh). A pair whose two sides arrived as ordinary patches is an Interface pair the loader made
# (base/boundary/handoff_rotor.py applyRotorInterfaces); it is non-conformal even when the two sides
# match face for face (a cyclic cannot slide), so every caller of isNonConformal (the couples dict,
# the field entries, the interface dialog) treats it as one. Appended so no cited line moves (FF-H712).
_isNonConformal_noW4A = isNonConformal


def _isNonConformal_W4A(entries: Dict[str, Dict[str, str]], a: str, b: str) -> bool:
    if _isNonConformal_noW4A(entries, a, b):
        return True
    if a == b:
        return False
    try:
        from foamflow.base.boundary.handoff_rotor import forcedPairs
        return frozenset((a, b)) in forcedPairs()
    except Exception:  # noqa: BLE001 - no readable hand-off: the face counts decide, as before
        return False


_isNonConformal_W4A.__wrapped__ = _isNonConformal_noW4A
isNonConformal = _isNonConformal_W4A

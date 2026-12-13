# -*- coding: utf-8 -*-
"""Re-import of a newer .foammesh into the same project keeps the person's work (HO3 G7).

The person chooses re-import (G8: the file has no case id yet, so FoamFlow does not
offer it by itself). It runs through the .foammesh import operations, the same path
for the person and the API (``mesh.import.run`` with format ``foammesh`` and
``reimport``; the window asks). The ordinary folder import keeps today's rule
(``RegionService.matches``: settings survive only when every name is unchanged).

What follows what, by stable id, never by name:

* a boundary follows its patch's ``patchUuid`` (``Handoff.patchStableId``); a patch
  with none that is a side of a relation follows the relation id and its side;
  otherwise its region and name;
* a cell zone follows the zone's id, and until FoamMesh writes one, its region,
  kind and name (``Handoff.zoneStableId``);
* a region follows its name.

A matched object keeps everything the person set (boundary values, the cell zone's
MRF or porous settings, the region's material and initial values) and its id, so
monitors and other references to it stay valid. A field the file filled
(``foamflow.base.boundary.handoff_values``):

* the person changed it: the person's value stays; where the new file gives a
  different value, the difference is listed ("Kept your value") and the record
  takes the new file's value, so the reset arrow restores it;
* it still holds the old file's value: it takes the new file's value (listed under
  "Changed in the new file");
* it was never filled from a file: it is the person's (or the default); it stays,
  and a value the new file now gives is listed like a changed field.

A new patch, zone or region is filled as on a first import; a removed one is listed.
Nothing is overwritten silently. When everything the old mesh had is still there,
monitors, user-defined scalars and particle tracking are kept; when anything was
removed, they are reset as on any new mesh (they may name what was removed), and the
summary says so.

This module has no Qt. The window and the API arm it (``arm``) between the staging of
the new file and the mesh load; the mesh loader asks ``plan`` while it rebuilds the
regions, and the report it leaves (``takeReport``) goes into the import summary.
"""
from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

REGIONS_XPATH = '/regions'

# Children of a region element that the new mesh decides (the rest is the person's).
_REGION_TOPOLOGY = ('name', 'cellZones', 'boundaryConditions')
# Children of a boundary element that the new mesh decides.
_BOUNDARY_TOPOLOGY = ('name', 'geometricalType', 'coupledBoundary')
# Children of a cell zone element that the new mesh decides.
_ZONE_TOPOLOGY = ('name',)

KIND_BOUNDARY = 'boundary'
KIND_ZONE = 'cellZone'
KIND_REGION = 'region'

_armed: Optional['Prior'] = None
_report: Optional[dict] = None


# --------------------------------------------------------------------------- the old state
@dataclass
class Prior:
    """What the project held before the re-import: the old manifest, the old record of
    filled values and the old regions (boundaries, zones, settings) of the store."""
    manifest: dict
    record: object                       # handoff_values.HandoffValues
    regions: object                      # a deep copy of the store's /regions element
    notes: List[str] = field(default_factory=list)

    @property
    def handoff(self):
        from foamflow.openfoam.polymesh.foammesh_handoff import Handoff
        return Handoff(self.manifest)


def previousImport(caseRoot) -> Optional[dict]:
    """The open case's mesh came with an accepted FoamMesh manifest: ``{producer, route}``,
    else None (a re-import has nothing to follow)."""
    from foamflow.openfoam.polymesh import foammesh_handoff
    path = Path(caseRoot) / 'constant' / foammesh_handoff.HANDOFF_FILE_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or foammesh_handoff.checkShape(data):
        return None
    try:
        from foamflow.coredb.coredb import CoreDB
        if not CoreDB().getRegions():
            return None
    except Exception:  # noqa: BLE001 - no store: nothing to keep
        return None
    h = foammesh_handoff.Handoff(data)
    return {'producer': h.producerVersion, 'route': h.route}


def capture(caseRoot) -> Optional[Prior]:
    """The state a re-import keeps, read before the old case is set aside; None when the
    open case's mesh did not come with a FoamMesh manifest."""
    if previousImport(caseRoot) is None:
        return None
    from foamflow.base.boundary import handoff_values
    from foamflow.coredb.coredb import CoreDB
    from foamflow.openfoam.polymesh import foammesh_handoff
    manifest = json.loads((Path(caseRoot) / 'constant' / foammesh_handoff.HANDOFF_FILE_NAME)
                          .read_text(encoding='utf-8'))
    record = handoff_values.load_record(caseRoot)
    regions = copy.deepcopy(CoreDB().getElement(REGIONS_XPATH))
    return Prior(manifest=manifest, record=record, regions=regions)


def arm(prior: Optional[Prior]):
    """The next mesh load is a re-import keeping ``prior`` (None: an ordinary load)."""
    global _armed, _report
    _armed = prior
    _report = None


def disarm():
    global _armed
    _armed = None


def armed() -> Optional[Prior]:
    return _armed


def peekReport() -> Optional[dict]:
    """The report of the last re-import, left in place."""
    return _report


def takeReport() -> Optional[dict]:
    """The report of the last re-import (once)."""
    global _report
    out, _report = _report, None
    return out


# --------------------------------------------------------------------------- stable keys
def patchKey(handoff, rname: str, name: str) -> str:
    """The key a boundary is followed by: its patchUuid(s); a patch with none that is a side
    of a relation, the relation id and side; otherwise its region and name."""
    from foamflow.openfoam.polymesh.foammesh_handoff import SINGLE_REGION_NAME, toFoamFlowRegion
    if handoff is None:
        return f'name:{rname or SINGLE_REGION_NAME}/{name}'
    sid = handoff.patchStableId(rname, name)
    if not sid.startswith('name:'):
        return 'patch:' + sid
    p = handoff.patch(rname, name) or {}
    for rid in p.get('relationIds') or []:
        rel = handoff.relation(str(rid))
        if not rel:
            continue
        exported = [(toFoamFlowRegion(str(e.get('region', SINGLE_REGION_NAME))), str(e.get('patch', '')))
                    for e in rel.get('exportedPatches') or [] if isinstance(e, dict)]
        if (rname, name) in exported:
            return f'relation:{rid}/{exported.index((rname, name))}'
    return sid


def zoneKey(handoff, rname: str, name: str) -> str:
    """The key a cell zone is followed by: the zone's id, or its region, kind and name (G7)."""
    from foamflow.openfoam.polymesh.foammesh_handoff import SINGLE_REGION_NAME
    if handoff is None:
        return f'zone:{rname or SINGLE_REGION_NAME}/cellZone/{name}'
    return handoff.zoneStableId(rname, name, 'cellZone')


# --------------------------------------------------------------------------- the old regions, read
def _ns():
    from foamflow.coredb.libdb import nsmap
    return nsmap


def _text(element, tag) -> Optional[str]:
    e = element.find(tag, namespaces=_ns())
    return None if e is None else (e.text or '')


def _regionName(element) -> str:
    return _text(element, 'name') or ''


def _boundaries(regions) -> List[Tuple[str, object]]:
    return [(_regionName(r), b) for r in regions.findall('region', namespaces=_ns())
            for b in r.findall('boundaryConditions/boundaryCondition', namespaces=_ns())]


def _zones(regions) -> List[Tuple[str, object]]:
    return [(_regionName(r), z) for r in regions.findall('region', namespaces=_ns())
            for z in r.findall('cellZones/cellZone', namespaces=_ns())]


# --------------------------------------------------------------------------- the plan
class ReimportPlan:
    """Which new boundary, zone and region follows which old one, decided from the names
    of the new mesh (before the store is touched)."""

    def __init__(self, prior: Prior, newRegions: list, handoff):
        from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
        self.prior = prior
        self.handoff = handoff
        oldH = prior.handoff
        self.oldHandoff = oldH

        self.oldBoundaries: Dict[str, Tuple[str, object]] = {}
        for rname, b in _boundaries(prior.regions):
            self.oldBoundaries.setdefault(patchKey(oldH, rname, _text(b, 'name')), (rname, b))
        self.oldZones: Dict[str, Tuple[str, object]] = {}
        for rname, z in _zones(prior.regions):
            self.oldZones.setdefault(zoneKey(oldH, rname, _text(z, 'name')), (rname, z))
        self.oldRegionNames = [_regionName(r) for r in prior.regions.findall('region', namespaces=_ns())]

        newB, newZ = set(), set()
        self.newRegionNames = []
        for r in newRegions:
            self.newRegionNames.append(r.rname)
            for name in r.boundaries:
                newB.add(patchKey(handoff, r.rname, name))
            for name in list(r.cellZones) + [CELL_ZONE_NAME_FOR_REGION]:
                newZ.add(zoneKey(handoff, r.rname, name))
        self.removedBoundaries = [k for k in self.oldBoundaries if k not in newB]
        self.removedZones = [k for k in self.oldZones if k not in newZ]
        self.removedRegions = [n for n in self.oldRegionNames if n not in self.newRegionNames]

    @property
    def keepsReferences(self) -> bool:
        """Everything the old mesh had is still there: what names a boundary, zone or region
        (monitors, user-defined scalars, particle tracking) stays valid and is kept."""
        return not (self.removedBoundaries or self.removedZones or self.removedRegions)

    # -- apply ----------------------------------------------------------------
    def apply(self) -> dict:
        """After the new regions and the new record were written: carry the person's work
        over, renumber matched objects to their old ids, apply the field rules. Returns the
        report (also kept for ``takeReport``)."""
        global _report
        from foamflow.coredb.coredb import CoreDB
        from foamflow.base.boundary import handoff_values

        report = _emptyReport(self.keepsReferences)
        db = CoreDB()
        new = copy.deepcopy(db.getElement(REGIONS_XPATH))
        newRecord = handoff_values.for_case()

        oldRegions = {_regionName(r): r for r in self.prior.regions.findall('region', namespaces=_ns())}
        for region in new.findall('region', namespaces=_ns()):
            rname = _regionName(region)
            old = oldRegions.get(rname)
            if old is None:
                report['added'].append({'kind': KIND_REGION, 'region': rname, 'name': rname})
                continue
            _transplant(old, region, _REGION_TOPOLOGY)
        for rname in self.removedRegions:
            report['removed'].append({'kind': KIND_REGION, 'region': rname, 'name': rname})

        bmap = self._boundaries(new, newRecord, report)
        zmap = self._zones(new, report)
        _renumber(new, bmap, zmap)

        with db:
            db.replaceElement(REGIONS_XPATH, new)
        _reloadCache()
        if newRecord is not None:
            try:
                newRecord.save()
            except OSError:
                logger.warning('The record of filled values could not be saved after the re-import',
                               exc_info=True)
        _report = report
        return report

    def _boundaries(self, new, newRecord, report) -> Dict[str, str]:
        oldIds = [int(b.get('bcid')) for _, b in _boundaries(self.prior.regions) if (b.get('bcid') or '').isdigit()]
        used, pending, bmap, couples = set(), [], {}, []
        for rname, b in _boundaries(new):
            name = _text(b, 'name')
            builtCouple = _text(b, 'coupledBoundary')
            key = patchKey(self.handoff, rname, name)
            match = self.oldBoundaries.get(key)
            if match is None or key in used:
                pending.append(b)
                couples.append((b, builtCouple, None))
                report['added'].append({'kind': KIND_BOUNDARY, 'region': rname, 'name': name})
                continue
            used.add(key)
            oldRname, old = match
            oldName = _text(old, 'name')
            if (oldRname, oldName) != (rname, name):
                report['renamed'].append({'kind': KIND_BOUNDARY, 'region': rname, 'old': oldName, 'name': name,
                                          'oldRegion': oldRname})
            built = _text(b, 'physicalType')
            _transplant(old, b, _BOUNDARY_TOPOLOGY)
            couples.append((b, builtCouple, _text(old, 'coupledBoundary')))
            value = self._boundaryType(oldRname, oldName, old, rname, name, b, built, newRecord, report)
            b.find('physicalType', namespaces=_ns()).text = value
            bmap[b.get('bcid')] = old.get('bcid')
        kept = set(bmap.values())
        nextId = max(oldIds + [0]) + 1
        for b in pending:
            bmap[b.get('bcid')] = str(nextId)
            nextId += 1
        # The coupling the new mesh made (new numbering, mapped); else the person's coupling
        # of a partner that is still there (its old id is kept); else none.
        for b, builtCouple, oldCouple in couples:
            element = b.find('coupledBoundary', namespaces=_ns())
            if element is None:
                continue
            if builtCouple not in (None, '', '0'):
                element.text = bmap.get(builtCouple, '0')
            elif oldCouple not in (None, '', '0') and oldCouple in kept:
                element.text = oldCouple
            else:
                element.text = '0'
        for key in self.removedBoundaries:
            rname, old = self.oldBoundaries[key]
            report['removed'].append({'kind': KIND_BOUNDARY, 'region': rname, 'name': _text(old, 'name')})
        return bmap

    def _boundaryType(self, oldRname, oldName, old, rname, name, b, built, newRecord, report) -> str:
        """The field rule for the boundary type (the field the file fills today)."""
        from foamflow.base.boundary.handoff_values import FIELD_BOUNDARY_TYPE as F
        oldRecord = self.prior.record
        oldSid = self.oldHandoff.patchStableId(oldRname, oldName)
        newSid = self.handoff.patchStableId(rname, name) if self.handoff is not None else None
        current = _text(old, 'physicalType')
        oldFile = oldRecord.file_value(oldSid, F) if oldRecord is not None and oldRecord.has(oldSid, F) else None
        newHas = newRecord is not None and newSid is not None and newRecord.has(newSid, F)
        newFile = newRecord.file_value(newSid, F) if newHas else None
        oldGeo, newGeo = _text(old, 'geometricalType'), _text(b, 'geometricalType')
        entry = {'kind': KIND_BOUNDARY, 'region': rname, 'name': name, 'field': F}

        if oldGeo != newGeo:
            # the mesh type changed: the type follows the new mesh, as on a first import
            if built != current:
                report['updated'].append(dict(entry, old=current, new=built,
                                              reason=f'the mesh type changed from {oldGeo} to {newGeo}'))
            return built
        untouched = oldFile is not None and current == oldFile and not oldRecord.is_changed(oldSid, F)
        if untouched:
            if built != current:
                report['updated'].append(dict(entry, old=current, new=built,
                                              reason='the field still held the old file\'s value'
                                              if newFile is not None else
                                              'the field still held the old file\'s value; the new file gives none'))
            return built
        # the person's value (changed, or never filled from a file): it stays
        if newHas:
            newRecord.note_value(newSid, F, current)
            if current != newFile:
                report['kept'].append(dict(entry, yours=current, file=newFile,
                                           fileChanged=oldFile is not None and newFile != oldFile))
        return current

    def _zones(self, new, report) -> Dict[str, str]:
        oldIds = [int(z.get('czid')) for _, z in _zones(self.prior.regions) if (z.get('czid') or '').isdigit()]
        used, pending, zmap = set(), [], {}
        from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
        for rname, z in _zones(new):
            name = _text(z, 'name')
            key = zoneKey(self.handoff, rname, name)
            match = self.oldZones.get(key)
            if match is None or key in used:
                pending.append(z)
                if name != CELL_ZONE_NAME_FOR_REGION:
                    report['added'].append({'kind': KIND_ZONE, 'region': rname, 'name': name})
                continue
            used.add(key)
            _transplant(match[1], z, _ZONE_TOPOLOGY)
            zmap[z.get('czid')] = match[1].get('czid')
        nextId = max(oldIds + [0]) + 1
        for z in pending:
            zmap[z.get('czid')] = str(nextId)
            nextId += 1
        for key in self.removedZones:
            rname, old = self.oldZones[key]
            if _text(old, 'name') != CELL_ZONE_NAME_FOR_REGION:
                report['removed'].append({'kind': KIND_ZONE, 'region': rname, 'name': _text(old, 'name')})
        return zmap


def active(handoff) -> bool:
    """The mesh being loaded is a re-import (armed, and the new mesh came with a manifest)."""
    return _armed is not None and handoff is not None


def plan(newRegions: list, handoff) -> Optional[ReimportPlan]:
    """The re-import plan of the mesh being loaded, or None (not armed, or the new mesh
    came without a manifest: an ordinary load)."""
    prior = _armed
    if prior is None or handoff is None:
        return None
    return ReimportPlan(prior, newRegions, handoff)


# --------------------------------------------------------------------------- helpers
def _emptyReport(keepsReferences: bool) -> dict:
    return {'reimport': True, 'kept': [], 'updated': [], 'added': [], 'removed': [], 'renamed': [],
            'referencesKept': bool(keepsReferences)}


def _transplant(old, new, topology):
    """``new`` takes every child of ``old`` except the ones the new mesh decides (by tag, in
    ``new``'s order: both come from the same schema)."""
    keep = {f'{{{_namespace()}}}{t}' for t in topology}
    olds = {c.tag: c for c in old}
    for child in list(new):
        if child.tag in keep or child.tag not in olds:
            continue
        new.replace(child, copy.deepcopy(olds[child.tag]))
    # An optional child a freshly loaded element does not have (a region's own numerics and linear solvers, its
    # structural settings) is the person's too: it goes after the sibling it followed. (GW.7 n1, 2026-12-10)
    has = {c.tag for c in new}
    previous = None
    for child in old:
        if not isinstance(child.tag, str):
            continue
        if child.tag not in has and child.tag not in keep:
            at = new.find(previous) if previous is not None else None
            new.insert(0 if at is None else new.index(at) + 1, copy.deepcopy(child))
            has.add(child.tag)
        if child.tag in has:
            previous = child.tag


def _renumber(regions, bmap: Dict[str, str], zmap: Dict[str, str]):
    """Matched objects take their old ids, new ones ids above every old id."""
    for _, b in _boundaries(regions):
        if b.get('bcid') in bmap:
            b.set('bcid', bmap[b.get('bcid')])
    for _, z in _zones(regions):
        if z.get('czid') in zmap:
            z.set('czid', zmap[z.get('czid')])


def _namespace() -> str:
    from foamflow.coredb.libdb import ns
    return ns


def _reloadCache():
    """The region cache from the store's new /regions, keeping each boundary's start face."""
    from foamflow.base.region.region_data import RegionModel
    from foamflow.base.region.regions_cache import regionCache
    from foamflow.coredb.coredb import CoreDB
    starts = {(m.rname, m.name): m.startFace for m in regionCache.boundaries.values()}
    regionCache.clear()
    multiphase = {}
    for r in CoreDB().getElements(REGIONS_XPATH + '/region'):
        region = RegionModel.fromElement(r)
        regionCache.regions[region.name] = region
        for model in region.boundaries:
            model.startFace = starts.get((region.name, model.name), 0)
            regionCache.boundaries[model.bcid] = model
        region.sortBoundaries()
        for model in region.cellZones:
            regionCache.cellZones[model.czid] = model
        e = r.find('multiphase', namespaces=_ns())
        if e is not None:
            multiphase[region.name] = copy.deepcopy(e)
    regionCache._multiphaseElements = multiphase


# --------------------------------------------------------------------------- the summary's text
def reportLines(report: Optional[dict]) -> list:
    """The re-import part of the summary as plain lines (the API's messages)."""
    if not report:
        return []
    lines = []

    def where(e):
        r = e.get('region')
        return f'{r}/{e["name"]}' if r else e['name']

    for e in report.get('kept') or []:
        lines.append(f'Kept your value: {e["kind"]} {where(e)} {e["field"]} = {e["yours"]} '
                     f'(the file gives {e["file"]}; the reset arrow takes it)')
    for e in report.get('updated') or []:
        lines.append(f'Changed in the new file: {e["kind"]} {where(e)} {e["field"]} {e["old"]} -> {e["new"]} '
                     f'({e.get("reason", "")})')
    for e in report.get('renamed') or []:
        lines.append(f'Renamed in the new file: {e["kind"]} {e["old"]} -> {where(e)} (your settings kept)')
    for e in report.get('added') or []:
        lines.append(f'New in the file: {e["kind"]} {where(e)} (filled as on a first import)')
    for e in report.get('removed') or []:
        lines.append(f'Removed from the file: {e["kind"]} {where(e)}')
    if not report.get('referencesKept', True):
        lines.append('Monitors, user-defined scalars and particle tracking were reset, as on any new mesh: '
                     'something they may name was removed.')
    return lines


# ------------------------------------------------- HO3 wave 2 lane W2A (G5 fields; module tail)
# The fields W2A fills from the file follow the same rule as the boundary type:
#
# * the measured mesh details (patch geometry, region and cell-zone extent, dimensionality) are
#   never a person's value: the new import has recorded the new file's values already, so they are
#   taken as they are; a dimensionality the new file changes is listed under "Changed in the new file";
# * the reference area filled from the 2D depth offer (Reference Values, stable id ``export``):
#   still the old file's value -> it takes the new file's (Length x the new depth; listed); the
#   person changed it -> it stays, the record takes the new file's value (the reset arrow restores
#   it) and the difference is listed under "Kept your value". A new file that is no longer 2D gives
#   no value: the area stays and is no longer recorded (listed).
KIND_REFERENCE_VALUES = 'reference values'
_ReimportPlan_boundaries_noW2A = ReimportPlan._boundaries


def _ReimportPlan_boundaries(self, new, newRecord, report):
    bmap = _ReimportPlan_boundaries_noW2A(self, new, newRecord, report)
    try:
        _carryW2AFields(self, newRecord, report)
    except Exception:  # noqa: BLE001 - the boundaries are carried; only these fields failed
        logger.warning('mesh-detail fields not carried over in the re-import', exc_info=True)
    return bmap


def _carryW2AFields(plan, newRecord, report):
    from foamflow.base.boundary import handoff_values as hv
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    oldRecord = plan.prior.record
    if oldRecord is None:
        return
    sid = hmd.EXPORT_STABLE_ID
    # the dimensionality: measured; taken from the new file (already in the new record)
    if oldRecord.has(sid, hmd.FIELD_DIMENSIONALITY):
        old = (oldRecord.file_value(sid, hmd.FIELD_DIMENSIONALITY) or {}).get('dimensionality')
        newHas = newRecord is not None and newRecord.has(sid, hmd.FIELD_DIMENSIONALITY)
        now = (newRecord.file_value(sid, hmd.FIELD_DIMENSIONALITY) or {}).get('dimensionality') if newHas else '3D'
        if old != now:
            report['updated'].append({'kind': 'mesh', 'region': '', 'name': 'export',
                                      'field': hmd.FIELD_DIMENSIONALITY, 'old': old, 'new': now,
                                      'reason': 'measured by FoamMesh'})
    _carryReferenceArea(plan, oldRecord, newRecord, report)


def _carryReferenceArea(plan, oldRecord, newRecord, report):
    from foamflow.base.boundary import handoff_offers, handoff_values as hv
    from foamflow.coredb.coredb import CoreDB
    from foamflow.coredb.reference_values_db import ReferenceValuesDB
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    sid, F = hmd.EXPORT_STABLE_ID, hv.FIELD_REFERENCE_AREA
    if not oldRecord.has(sid, F) or newRecord is None:
        return
    db = CoreDB()
    xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH
    current = db.getValue(xpath + '/area')
    oldFile = oldRecord.file_value(sid, F)
    dims = hmd.dimensionalityOf(plan.handoff) if plan.handoff is not None else None
    depth = dims.get('thickness') if dims is not None and dims['dimensionality'] == '2D' else None
    newFile = handoff_offers.reference_area_from_depth(db.getValue(xpath + '/length'), depth)
    entry = {'kind': KIND_REFERENCE_VALUES, 'region': '', 'name': 'area', 'field': F}
    target = {'kind': 'export', 'region': '', 'name': 'export'}
    untouched = current == oldFile and not oldRecord.is_changed(sid, F)
    if newFile is None:
        report['updated'].append(dict(entry, old=current, new=current,
                                      reason='the new file gives no 2D depth; the area stays and is no '
                                             'longer from the file'))
        return
    newRecord.set_filled(sid, F, newFile, target=target, page=hv.PAGE_REFERENCE_VALUES)
    if untouched:
        if newFile != current:
            with db:
                db.setValue(xpath + '/area', newFile)
            report['updated'].append(dict(entry, old=current, new=newFile,
                                          reason="the field still held the old file's value"))
        return
    newRecord.note_value(sid, F, current)
    if current != newFile:
        report['kept'].append(dict(entry, yours=current, file=newFile, fileChanged=newFile != oldFile))


_ReimportPlan_boundaries.__wrapped__ = _ReimportPlan_boundaries_noW2A
ReimportPlan._boundaries = _ReimportPlan_boundaries


# ------------------------------------------------- HO3 wave 3 lane W3A (G5 set-up fills; module tail)
# The set-up fields W3A fills follow the same rule (base/boundary/handoff_setup.py):
#
# * the reference length and area filled from the domain's body (Reference Values, stable id
#   ``setup.domain``), and each rotating part's MRF origin and axis (Cell Zones, the part's id; only
#   while the zone is an MRF zone: otherwise nothing is filled until the person chooses MRF):
#   - still the old file's value -> it takes the new file's (listed under "Changed in the new file");
#   - changed by the person -> it stays, the record takes the new file's value (the reset arrow
#     restores it) and a difference is listed under "Kept your value";
#   - never filled from a file -> it is the person's; a value the new file now gives is listed;
#   - the new file no longer gives it -> it stays and is no longer from the file (listed);
# * the offers (force directions, bounds, up axis, openings) are measurements, never a person's value:
#   the new import has recorded the new file's values already.
# Runs after the plan's own apply (the store holds the carried zones by then).
KIND_ROTATING_PART = 'rotating part'
_ReimportPlan_apply_noW3A = ReimportPlan.apply


def _ReimportPlan_apply_w3a(self) -> dict:
    report = _ReimportPlan_apply_noW3A(self)
    try:
        _carryW3AFields(self, report)
    except Exception:  # noqa: BLE001 - the mesh is carried; only these fields failed
        logger.warning('set-up fields not carried over in the re-import', exc_info=True)
    return report


def _carryW3AFields(plan, report):
    from foamflow.base.boundary import handoff_setup as hs, handoff_values as hv
    from foamflow.coredb.cell_zone_db import CellZoneDB, ZoneType
    from foamflow.coredb.coredb import CoreDB
    from foamflow.coredb.reference_values_db import ReferenceValuesDB
    oldRecord, newRecord = plan.prior.record, hv.for_case()
    if oldRecord is None or newRecord is None:
        return
    db = CoreDB()
    writes = []
    xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH
    for field, leaf in ((hs.FIELD_REFERENCE_LENGTH, 'length'), (hs.FIELD_REFERENCE_AREA, 'area')):
        entry = {'kind': KIND_REFERENCE_VALUES, 'region': '', 'name': leaf, 'field': field}
        path = xpath + '/' + leaf
        current = hs.normalText(db.getValue(path))
        new = _w3aFieldRule(oldRecord, newRecord, hs.DOMAIN_STABLE_ID, field, current, entry, report)
        if new is not None:
            writes.append((path, new))
    parts = {sid for sid in set(oldRecord.stableIds()) | set(newRecord.stableIds())
             if ((newRecord.target(sid) or oldRecord.target(sid) or {}).get('kind') == hv.TARGET_ROTATING_PART)}
    for sid in sorted(parts):
        target = newRecord.target(sid) or oldRecord.target(sid) or {}
        czid = _w3aCellZone(db, target.get('region', ''), target.get('name'))
        mrf = czid is not None and db.getValue(CellZoneDB.getXPath(czid) + '/zoneType') == ZoneType.MRF.value
        for field, leaf in ((hs.FIELD_ORIGIN, 'rotationAxisOrigin'), (hs.FIELD_AXIS, 'rotationAxisDirection')):
            if not mrf:      # nothing filled yet: the person's earlier change is remembered
                if oldRecord.is_changed(sid, field):
                    newRecord.mark_changed(sid, field, True)
                continue
            base = f'{CellZoneDB.getXPath(czid)}/mrf/{leaf}'
            current = [hs.normalText(db.getValue(f'{base}/{c}')) for c in 'xyz']
            entry = {'kind': KIND_ROTATING_PART, 'region': target.get('region', ''), 'name': target.get('name'),
                     'field': field}
            new = _w3aFieldRule(oldRecord, newRecord, sid, field, current, entry, report)
            if new is not None:
                writes.extend((f'{base}/{c}', v) for c, v in zip('xyz', new))
    if writes:
        with db:
            for path, value in writes:
                db.setValue(path, value)
    newRecord.save()


def _w3aCellZone(db, rname: str, zname) -> Optional[str]:
    if not zname:
        return None
    for czid, name in db.getCellZones(rname):
        if name == zname:
            return str(czid)
    return None


def _w3aFieldRule(oldRecord, newRecord, sid, field, current, entry, report):
    """The G7 rule for one field. Returns the value to write, or None (the field keeps ``current``)."""
    oldHas, newHas = oldRecord.has(sid, field), newRecord.has(sid, field)
    oldFile = oldRecord.file_value(sid, field) if oldHas else None
    newFile = newRecord.file_value(sid, field) if newHas else None
    if not newHas:
        if oldHas:
            report['updated'].append(dict(entry, old=current, new=current,
                                          reason='the new file gives no value; the field stays and is no '
                                                 'longer from the file'))
        return None
    untouched = oldHas and current == oldFile and not oldRecord.is_changed(sid, field)
    if untouched:
        if newFile != current:
            report['updated'].append(dict(entry, old=current, new=newFile,
                                          reason="the field still held the old file's value"))
            return newFile
        return None
    newRecord.note_value(sid, field, current)
    if current != newFile:
        report['kept'].append(dict(entry, yours=current, file=newFile, fileChanged=newFile != oldFile))
    return None


_ReimportPlan_apply_w3a.__wrapped__ = _ReimportPlan_apply_noW3A
ReimportPlan.apply = _ReimportPlan_apply_w3a


# ------------------------------------------------- HO3 wave 3 lane W3B (G5 setup fills; module tail)
# The fields W3B fills from the setup block follow the same rule as the boundary type:
#
# * the Fan / Porous Jump types of a jump surface's two patches are boundary types (the rule above);
# * the porous jump length (``porousJumpLength``, by the patch's stable id) and the region material
#   selected by name (``material``, by the region's stable id): still the old file's value -> it takes
#   the new file's value (listed under "Changed in the new file"); the new file gives none -> the field
#   stays and is no longer from the file (listed); changed by the person, or never filled from a file
#   -> it stays, the record takes the new file's value so the reset arrow restores it, and a difference
#   is listed under "Kept your value";
# * imported datums are re-read from the new file; one added or removed (by id) is listed.
KIND_DATUM = 'datum'
_ReimportPlan_apply_noW3B = ReimportPlan.apply


def _ReimportPlan_apply_W3B(self):
    report = _ReimportPlan_apply_noW3B(self)
    try:
        _carryW3BFields(self, report)
    except Exception:  # noqa: BLE001 - the regions are carried; only these fields failed
        logger.warning('W3B set-up fields not carried over in the re-import', exc_info=True)
    return report


def _w3bRule(report, entry, oldRecord, oldSid, newRecord, newSid, field_, current, write, reasonNone):
    """The G7 field rule for one recorded W3B field. ``write(value)`` stores a value."""
    oldHas = oldRecord is not None and oldSid is not None and oldRecord.has(oldSid, field_)
    oldFile = oldRecord.file_value(oldSid, field_) if oldHas else None
    newHas = newRecord is not None and newSid is not None and newRecord.has(newSid, field_)
    newFile = newRecord.file_value(newSid, field_) if newHas else None
    untouched = oldHas and current == oldFile and not oldRecord.is_changed(oldSid, field_)
    if untouched:
        if not newHas:
            report['updated'].append(dict(entry, old=current, new=current, reason=reasonNone))
            return
        if newFile != current:
            write(newFile)
            report['updated'].append(dict(entry, old=current, new=newFile,
                                          reason="the field still held the old file's value"))
        return
    if newHas:
        newRecord.note_value(newSid, field_, current)
        if current != newFile:
            report['kept'].append(dict(entry, yours=current, file=newFile,
                                       fileChanged=oldHas and newFile != oldFile))


def _carryW3BFields(plan, report):
    from foamflow.base.boundary import handoff_datums, handoff_jumps, handoff_regions, handoff_values as hv
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.coredb import CoreDB
    from foamflow.coredb.region_db import RegionDB
    oldRecord, oldH, newH = plan.prior.record, plan.oldHandoff, plan.handoff
    if newH is None:
        return
    newRecord = hv.for_case()
    db = CoreDB()

    # the porous jump length of each matched boundary that is a Porous Jump now
    F = handoff_jumps.FIELD_POROUS_LENGTH
    for rname in db.getRegions():
        for _bcid, name, ptype in db.getBoundaryConditions(rname):
            if ptype != handoff_jumps.JUMP_TYPES['porous']:
                continue
            match = plan.oldBoundaries.get(patchKey(newH, rname, name))
            if match is None:
                continue        # a new boundary: filled as on a first import
            oldRname, old = match
            xpath = BoundaryDB.getXPathByName(rname, name) + handoff_jumps.LENGTH_XPATH

            def write(value, xpath=xpath):
                with db:
                    db.setValue(xpath, value)
            _w3bRule(report, {'kind': KIND_BOUNDARY, 'region': rname, 'name': name, 'field': F},
                     oldRecord, oldH.patchStableId(oldRname, _text(old, 'name')),
                     newRecord, newH.patchStableId(rname, name), F, db.getValue(xpath), write,
                     'the new file gives no thickness; the length stays and is no longer from the file')

    # the region material selected by name
    F = handoff_regions.FIELD_MATERIAL
    for rname in db.getRegions():
        if rname not in plan.oldRegionNames:
            continue            # a new region: filled as on a first import

        def write(mid, rname=rname):
            with db:
                RegionDB.updateMaterials(rname, mid, RegionDB.getSecondaryMaterials(rname))
        _w3bRule(report, {'kind': KIND_REGION, 'region': rname, 'name': rname or 'region0', 'field': F},
                 oldRecord, handoff_regions.regionStableId(oldH, rname),
                 newRecord, handoff_regions.regionStableId(newH, rname), F, RegionDB.getMaterial(rname), write,
                 "the new file names no material FoamFlow has; the material stays and is no longer from the file")

    # imported datums: re-read from the new file; added or removed ones listed
    old = {d.id: d for d in handoff_datums.datumsOf(oldH)}
    new = {d.id: d for d in handoff_datums.datumsOf(newH)}
    for did in new:
        if did not in old:
            report['added'].append({'kind': KIND_DATUM, 'region': '', 'name': new[did].label})
    for did in old:
        if did not in new:
            report['removed'].append({'kind': KIND_DATUM, 'region': '', 'name': old[did].label})

    if newRecord is not None:
        try:
            newRecord.save()
        except OSError:
            logger.warning('The record of filled values could not be saved after the re-import', exc_info=True)


_ReimportPlan_apply_W3B.__wrapped__ = _ReimportPlan_apply_noW3B
ReimportPlan.apply = _ReimportPlan_apply_W3B


# ------------------------------------------------- HO3 wave 4 lane W4B (module tail)
# 1. Removed items (owner, wave 4): a re-import that removes a patch, cell zone or region no longer resets
#    every monitor, user-defined scalar and particle-tracking setting (the loader keeps them, polymesh_loader
#    W4B block); after the plan's apply, only the entries that name a removed item by its stable id (bcid,
#    czid, region) are reset, and listed under ``referencesReset``. Expressions are the person's text: one
#    that still names a removed patch or zone is listed under ``referencesListed`` and the Save check
#    (mesh/reimport_references.py, rule U-HO3-MISSING-REFERENCE) refuses a save that leaves it so. The
#    removed names are kept in constant/foamflow_reimport_removed.json for that check.
# 2. Geometry changes (owner, wave 4): listed only where a value the person applied depended on them. An
#    inlet velocity filled from a flow rate x the opening's area (base/boundary/handoff_dependent.py) whose
#    area changed is listed under ``dependent`` with the velocity the same flow rate gives; the value is
#    kept. The dimensionality change W2A listed is listed only when an applied value depends on it (the
#    reference area from the 2D depth, or front/back types applied from the 2D / wedge banner).
# 3. Types applied from the 2D / wedge banner (target basis ``dimensionality``) are carried into the new
#    record for patches that are still there, so the reset arrow keeps working after a re-import.
# Appended so no cited line moves (FF-H712).
KIND_INLET = 'velocity inlet'
_ReimportPlan_apply_noW4B = ReimportPlan.apply


def _ReimportPlan_apply_W4B(self):
    report = _ReimportPlan_apply_noW4B(self)
    for step in (_w4bCarryBannerTypes, _w4bDependent, _w4bReferences):
        try:
            step(self, report)
        except Exception:  # noqa: BLE001 - the mesh is carried; only this step failed
            logger.warning('re-import step %s failed', step.__name__, exc_info=True)
    return report


def _w4bRemovedNames(plan) -> list:
    names = []
    for key in plan.removedBoundaries:
        _rname, b = plan.oldBoundaries[key]
        names.append(_text(b, 'name'))
    for key in plan.removedZones:
        _rname, z = plan.oldZones[key]
        names.append(_text(z, 'name'))
    return [n for n in names if n]


def _w4bReferences(plan, report):
    from foamflow.mesh import reimport_references as rr
    report.setdefault('referencesReset', [])
    report.setdefault('referencesListed', [])
    if plan.keepsReferences:
        return
    names = rr.rememberRemoved(_w4bRemovedNames(plan))
    found = rr.scan(None, names)
    report['referencesReset'] = rr.reset([f for f in found if f['remove']])
    report['referencesListed'] = [rr.describe(f) for f in found if not f['remove']]


def _w4bNewBoundaries(db):
    for rname in db.getRegions():
        for bcid, name, _ptype in db.getBoundaryConditions(rname):
            yield int(bcid), rname, name


def _w4bOldSid(plan, rname, name):
    match = plan.oldBoundaries.get(patchKey(plan.handoff, rname, name))
    if match is None:
        return None
    oldRname, old = match
    return plan.oldHandoff.patchStableId(oldRname, _text(old, 'name'))


def _w4bCarryBannerTypes(plan, report):
    from foamflow.base.boundary import handoff_values as hv
    from foamflow.coredb.coredb import CoreDB
    oldRecord, newRecord = plan.prior.record, hv.for_case()
    if oldRecord is None or newRecord is None or plan.handoff is None:
        return
    db, F, carried = CoreDB(), hv.FIELD_BOUNDARY_TYPE, False
    for _bcid, rname, name in _w4bNewBoundaries(db):
        oldSid = _w4bOldSid(plan, rname, name)
        target = oldRecord.target(oldSid) if oldSid is not None else None
        if not target or target.get('basis') != 'dimensionality' or not oldRecord.has(oldSid, F):
            continue
        newSid = plan.handoff.patchStableId(rname, name)
        if newRecord.has(newSid, F):
            continue                     # the new file fills this type itself
        newRecord.set_filled(newSid, F, oldRecord.file_value(oldSid, F),
                             target=dict(hv.patch_target(rname, name), basis='dimensionality'),
                             page=hv.PAGE_BOUNDARY_CONDITIONS)
        newRecord.mark_changed(newSid, F, oldRecord.is_changed(oldSid, F))
        carried = True
    if carried:
        newRecord.save()


def _w4bDependent(plan, report):
    from foamflow.base.boundary import handoff_dependent as hd, handoff_setup, handoff_values as hv
    from foamflow.coredb.coredb import CoreDB
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    report.setdefault('dependent', [])
    oldRecord, newRecord = plan.prior.record, hv.for_case()
    if oldRecord is None or plan.handoff is None:
        return
    db, F, changed = CoreDB(), hd.FIELD_OPENING_FLOW_RATE, False
    for bcid, rname, name in _w4bNewBoundaries(db):
        oldSid = _w4bOldSid(plan, rname, name)
        if oldSid is None or not oldRecord.has(oldSid, F):
            continue
        entry = oldRecord.file_value(oldSid, F) or {}
        now = hd.velocityOf(db, bcid)
        if now is None or now['specification'] != entry.get('specification') \
                or not hd._same(now['velocity'], entry.get('velocity')):
            continue                     # the person changed it: no longer from the flow rate
        offer = handoff_setup.openingOffer(rname, name)
        area = offer.get('area') if offer else None
        if newRecord is not None:
            newRecord.set_filled(plan.handoff.patchStableId(rname, name), F, entry,
                                 target=hv.patch_target(rname, name), page=hv.PAGE_BOUNDARY_CONDITIONS)
            changed = True
        try:
            same = area is not None and abs(float(area) - float(entry.get('area'))) <= 1e-9 * max(1.0, abs(area))
        except (TypeError, ValueError):
            same = False
        if same:
            continue
        report['dependent'].append({
            'kind': KIND_INLET, 'region': rname, 'name': name, 'field': 'velocity', 'value': now['velocity'],
            'flowRate': entry.get('flowRate'), 'oldArea': entry.get('area'), 'newArea': area,
            'newValue': hd.newVelocity(entry, area),
            'reason': 'the velocity was filled from the flow rate and the opening area, which changed'
                      if area is not None else 'the velocity was filled from the opening area, which the new '
                                               'file no longer gives'})
    if changed:
        newRecord.save()
    # the dimensionality change is listed only where an applied value depends on it
    dependsOnDims = oldRecord.has(hmd.EXPORT_STABLE_ID, hv.FIELD_REFERENCE_AREA) or any(
        (oldRecord.target(s) or {}).get('basis') == 'dimensionality' for s in oldRecord.stableIds())
    if not dependsOnDims:
        report['updated'] = [e for e in report.get('updated') or []
                             if e.get('field') != hmd.FIELD_DIMENSIONALITY]


_ReimportPlan_apply_W4B.__wrapped__ = _ReimportPlan_apply_noW4B
ReimportPlan.apply = _ReimportPlan_apply_W4B

_reportLines_noW4B = reportLines


def _reportLines_W4B(report: Optional[dict]) -> list:
    """As before; a W4B report lists the dependent values and what was reset or still names a removed item
    instead of the old "everything was reset" line."""
    if not report or 'referencesReset' not in report:
        return _reportLines_noW4B(report)
    lines = _reportLines_noW4B(dict(report, referencesKept=True))

    def where(e):
        r = e.get('region')
        return f'{r}/{e["name"]}' if r else e['name']

    def text(v):
        return f'({" ".join(str(c) for c in v)})' if isinstance(v, list) else str(v)

    for e in report.get('dependent') or []:
        if e.get('newValue') is not None:
            lines.append(f'Depends on a changed geometry: {e["kind"]} {where(e)} velocity {text(e["value"])} came '
                         f'from flow rate {e["flowRate"]} m³/s over {e["oldArea"]} m²; the opening is now '
                         f'{e["newArea"]} m², the same flow rate gives {text(e["newValue"])} (your value is kept)')
        else:
            lines.append(f'Depends on a changed geometry: {e["kind"]} {where(e)} velocity {text(e["value"])}: '
                         f'{e["reason"]} (your value is kept)')
    for e in report.get('referencesReset') or []:
        lines.append(f'Reset: {e["kind"]} "{e["name"]}" ({e["reason"]})')
    for e in report.get('referencesListed') or []:
        lines.append(f'Still names a removed item: {e["kind"]} "{e["name"]}" ({e["reason"]}); a save is refused '
                     f'until it names an existing patch or zone')
    return lines


_reportLines_W4B.__wrapped__ = _reportLines_noW4B
reportLines = _reportLines_W4B
# ------------------------------------------------- HO3 wave 4 lane W4A (rotor walls; module tail)
# A rotor wall's motion (``rotorWallMotion``, base/boundary/handoff_rotor.py) is set from the person's choice
# for the rotating part (MRF or sliding mesh), not from a file value, so the re-import keeps what the choice
# gave and what the person set:
#
# * a matched wall FoamFlow set and the person left alone stays under FoamFlow's care while the new file still
#   names it a rotor wall (it follows the choice from then on); a wall the new file no longer names keeps
#   its motion, which is no longer FoamFlow's (listed under "Changed in the new file");
# * a wall the person set otherwise keeps the person's motion (listed under "Kept your value"; the reset
#   arrow restores the choice's motion);
# * a wall the new file names a rotor wall for the first time follows the part's current choice (listed).
FIELD_ROTOR_WALL_W4A = 'rotorWallMotion'
_ReimportPlan_apply_noW4A = ReimportPlan.apply


def _ReimportPlan_apply_W4A(self):
    report = _ReimportPlan_apply_noW4A(self)
    try:
        _carryW4ARotorWalls(self, report)
    except Exception:  # noqa: BLE001 - the regions are carried; only the rotor walls failed
        logger.warning('W4A rotor walls not carried over in the re-import', exc_info=True)
    return report


def _w4aRotorWalls(handoff) -> set:
    from foamflow.base.boundary import handoff_setup
    return {tuple(w) for part in handoff_setup.rotatingParts(handoff=handoff) for w in part.get('walls') or []}


def _carryW4ARotorWalls(plan, report):
    from foamflow.base.boundary import handoff_rotor as hr, handoff_values as hv
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.coredb import CoreDB
    oldRecord, oldH, newH = plan.prior.record, plan.oldHandoff, plan.handoff
    newRecord = hv.for_case()
    if newH is None or newRecord is None:
        return
    db = CoreDB()
    F = hr.FIELD_ROTOR_WALL
    walls = _w4aRotorWalls(newH)
    for rname in db.getRegions():
        for _bcid, name, _ptype in db.getBoundaryConditions(rname):
            match = plan.oldBoundaries.get(patchKey(newH, rname, name))
            if match is None or oldRecord is None or oldH is None:
                continue
            oldRname, old = match
            oldSid = oldH.patchStableId(oldRname, _text(old, 'name'))
            if not oldRecord.has(oldSid, F):
                continue
            current = hr.wallMotion(db, BoundaryDB.getXPathByName(rname, name))
            oldFile = oldRecord.file_value(oldSid, F)
            changed = oldRecord.is_changed(oldSid, F) or current != oldFile
            entry = {'kind': KIND_BOUNDARY, 'region': rname, 'name': name, 'field': F}
            if (rname, name) not in walls:
                if not changed:
                    report['updated'].append(dict(entry, old=current, new=current,
                                                  reason='the new file no longer names it a rotor wall; the motion '
                                                         'stays and is no longer set by the rotating part'))
                continue
            newSid = newH.patchStableId(rname, name)
            newRecord.set_filled(newSid, F, oldFile, target=hv.patch_target(rname, name),
                                 page=hv.PAGE_BOUNDARY_CONDITIONS)
            if changed:
                newRecord.mark_changed(newSid, F, True)
                report['kept'].append(dict(entry, yours=current, file=oldFile, fileChanged=False))
    written = []
    if db.getRegions():
        with db:
            written = hr.syncRotorWalls(db=db, record=newRecord)
    for w in written:
        report['updated'].append({'kind': KIND_BOUNDARY, 'region': w['region'], 'name': w['patch'], 'field': F,
                                  'old': None, 'new': w['motion'],
                                  'reason': "a rotor wall in the new file follows the rotating part's choice"})
    try:
        newRecord.save()
    except OSError:
        logger.warning('The record of filled values could not be saved after the re-import', exc_info=True)


_ReimportPlan_apply_W4A.__wrapped__ = _ReimportPlan_apply_noW4A
ReimportPlan.apply = _ReimportPlan_apply_W4A
# ------------------------------------------------- HO3 lane W5 (owner decisions 2026-12-07, items 3 and 4; module tail)
# Item 4: what still names a removed patch or zone is matched only where the syntax refers to one
# (mesh/reimport_references.py, W5 block). A real broken reference stays under ``referencesListed`` (a save is
# refused until it is fixed); a text the check could not read but that mentions a removed name goes under
# ``referencesReview`` (listed for review, never refused).
# Item 3: where a velocity filled from a flow rate depends on a changed opening, the note points to the Flow
# Rate Inlet (v13 flowRateInletVelocity, volumetricFlowRate / massFlowRate) for a flow rate held constant;
# nothing is switched. Appended so no cited line moves (FF-H712).
_w4bReferences_noW5 = _w4bReferences


def _w4bReferences_W5(plan, report):
    _w4bReferences_noW5(plan, report)
    listed = report.get('referencesListed') or []
    report['referencesListed'] = [e for e in listed if not e.get('review')]
    report['referencesReview'] = [e for e in listed if e.get('review')]


_w4bReferences_W5.__wrapped__ = _w4bReferences_noW5
_w4bReferences = _w4bReferences_W5
_reportLines_noW5 = reportLines


def _reportLines_W5(report: Optional[dict]) -> list:
    lines = _reportLines_noW5(report)
    if not report or 'referencesReset' not in report:
        return lines
    from foamflow.base.boundary import handoff_dependent as hd
    if report.get('dependent'):
        at = max(i for i, line in enumerate(lines) if line.startswith('Depends on a changed geometry')) + 1
        lines.insert(at, hd.NATIVE_INLET_NOTE)
    for e in report.get('referencesReview') or []:
        lines.append(f'Check (not refused): {e["kind"]} "{e["name"]}" {e["reason"]}')
    return lines


_reportLines_W5.__wrapped__ = _reportLines_noW5
reportLines = _reportLines_W5


# ------------------------------------------------- FF-0958 (2026-12-11; module tail)
# A boundary that is new in the file was left as the loader built it, for a region without phases, while its
# region keeps the person's phases, species and user scalars: no wall adhesion (its wall dialog raised LookupError
# and never opened) and no volume fraction. It gets the entries every boundary of the region has
# (boundary_db.completeRegionBoundaries: angles blank, fractions 0); what is stored is kept.
_ReimportPlan_apply_noPhaseEntries = ReimportPlan.apply


def _ReimportPlan_apply_phaseEntries(self):
    from foamflow.coredb.boundary_db import completeRegionBoundaries
    from foamflow.coredb.coredb import CoreDB
    report = _ReimportPlan_apply_noPhaseEntries(self)
    with CoreDB() as db:
        for rname in db.getRegions():
            completeRegionBoundaries(db, rname)
    return report


_ReimportPlan_apply_phaseEntries.__wrapped__ = _ReimportPlan_apply_noPhaseEntries
ReimportPlan.apply = _ReimportPlan_apply_phaseEntries

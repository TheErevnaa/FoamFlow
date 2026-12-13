#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Bring the cell zones FoamFlow writes for moving-body remeshing into CoreDB
without rebuilding regions.

``case_zones`` writes ``protected_<body>`` and ``buffer`` cell zones into
constant/polyMesh. A normal mesh load would see a different zone set, fail
``RegionService.matches`` and rebuild every region, which resets boundary
conditions and per-zone settings. This module narrows that decision.

Rule for "zones-only change" (``zones_only_change``), all of:
  1. the region names are the same;
  2. in every region the boundary names are the same, each boundary has the same
     start face and the same geometrical type as the cache holds (a topology
     change moves start faces; renamed/added/removed patches change the names);
  3. in every region the cell zones that are NOT remesh-owned are the same set.
Only remesh-owned zone names (``is_remesh_zone``) may differ.

``sync_remesh_zones`` then adds the missing remesh zones (``CoreDB.addCellZone``,
i.e. the defaults a newly loaded cell zone gets) and removes remesh-owned zones
that are no longer on disk. Nothing else in CoreDB is written; existing zone ids
are kept.
"""

from foamflow.base.cell_zone.cell_zone import CellZoneData
from foamflow.base.region.regions_cache import regionCache
from foamflow.base.region.region_data import CellZoneModel
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import GeometricalType
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.services.dynamic_mesh.remesh.contracts import ZoneSet

# 'protected_{body}' -> 'protected_'
_PROTECTED_PREFIX = ZoneSet.PROTECTED_CELLZONE.split('{body}')[0]
_BUFFER_NAME = ZoneSet.BUFFER_CELLZONE


def is_remesh_zone(name: str) -> bool:
    """True for a cell zone name that FoamFlow's remesh zone construction creates."""
    return name == _BUFFER_NAME or (name.startswith(_PROTECTED_PREFIX) and len(name) > len(_PROTECTED_PREFIX))


def _disk_cell_zones(vtkMesh, rname) -> set:
    zones = vtkMesh[rname].get('zones', {}) if rname in vtkMesh else {}
    return set(zones.get('cellZones', {}).keys())


def _geometrical_type(boundaries, rname, bcname):
    b_type = boundaries[rname][bcname]['type']
    if b_type == 'symmetryPlane':
        b_type = 'symmetry'
    elif b_type == 'mappedExtrudedWall':
        b_type = 'mappedWall'
    try:
        return GeometricalType(b_type)
    except ValueError:
        return GeometricalType.PATCH


def zones_only_change(vtkMesh: dict, boundaries: dict) -> bool:
    """True when the only difference between the cache and the mesh on disk is in
    remesh-owned cell zones. See the module docstring for the rule."""
    regions = regionCache.regions
    if set(regions) != set(r for r in vtkMesh if 'boundary' in vtkMesh[r]):
        return False

    for rname, region in regions.items():
        if rname not in boundaries:
            return False
        if set(region.getBoundaryNames()) != set(vtkMesh[rname]['boundary'].keys()):
            return False
        for model in region.boundaries:
            if model.name not in boundaries[rname]:
                return False
            if int(boundaries[rname][model.name]['startFace']) != int(model.startFace):
                return False
            if _geometrical_type(boundaries, rname, model.name) != model.boundary.geometricalType:
                return False

        cached = {n for n in region.getCellZoneNames(includeEntireZone=False) if not is_remesh_zone(n)}
        disk = {n for n in _disk_cell_zones(vtkMesh, rname) if not is_remesh_zone(n)}
        if cached != disk:
            return False

    return True


def sync_remesh_zones(vtkMesh: dict) -> bool:
    """Add remesh zones found on disk, remove remesh zones that are gone.
    Returns True when CoreDB changed. Call only when ``zones_only_change`` or
    ``RegionService.matches`` holds."""
    plan = []   # (rname, [names to add], [(czid, name) to remove])
    for rname, region in regionCache.regions.items():
        disk = {n for n in _disk_cell_zones(vtkMesh, rname) if is_remesh_zone(n)}
        cached = {m.name: m for m in region.cellZones if is_remesh_zone(m.name)}
        add = sorted(disk - set(cached))
        remove = [(m.czid, n) for n, m in cached.items() if n not in disk]
        if add or remove:
            plan.append((rname, add, remove))

    if not plan:
        return False

    added = []   # (rname, czid, name); the cache is touched only after the transaction committed
    with coredb.CoreDB() as db:
        for rname, add, remove in plan:
            for czid, name in remove:
                db.removeElement(CellZoneDB.getXPath(czid))
            for name in add:
                added.append((rname, str(db.addCellZone(rname, name)), name)); _seedZoneConditions(db, rname, added[-1][1])  # FA-A04-10
            if remove:
                db.increaseConfigCount()

    for rname, add, remove in plan:
        region = regionCache.regions[rname]
        gone = {czid for czid, _ in remove}
        region.cellZones[:] = [m for m in region.cellZones if m.czid not in gone]
        for czid in gone:
            regionCache.cellZones.pop(czid, None)
    for rname, czid, name in added:
        model = CellZoneModel(cellZone=CellZoneData(czid=czid, name=name, rname=rname), rname=rname)
        regionCache.cellZones[czid] = model
        regionCache.regions[rname].addCellZone(model)
    return True


def _seedZoneConditions(db, rname: str, czid: str) -> None:
    """FA-A04-10: give a zone added here the entries the material and scalar observers
    give every other zone (cell_zone_db.RegionMaterialObserver / ScalarObserver):
    a materialSource per secondary material and specie, the species fixed values of
    a mixture, and a scalarSource / fixed value per user-defined scalar. Existing
    entries are kept, so a second call changes nothing."""
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb import cell_zone_db
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    import foamflow.coredb.libdb as xml
    zone = db.getElement(CellZoneDB.getXPath(czid))
    primary = RegionDB.getMaterial(rname)
    species = []
    try:
        if primary and MaterialDB.getType(primary) == MaterialType.MIXTURE:
            species = list(MaterialDB.getSpecies(primary))
    except (LookupError, ValueError, TypeError):
        species = []
    materials = xml.getElement(zone, 'sourceTerms/materials')
    for mid in list(RegionDB.getSecondaryMaterials(rname)) + species:
        cell_zone_db._addMaterialSourceTerm(materials, mid)
    fixedSpecies = xml.getElement(zone, 'fixedValues/species')
    if species and fixedSpecies is not None and not len(fixedSpecies):
        fixedSpecies.append(xml.createElement(
            f'<mixture xmlns="https://foamflow.org"><mid>{primary}</mid>'
            + ''.join(f'<specie><mid>{mid}</mid><value disabled="true">0</value></specie>' for mid in species)
            + '</mixture>'))
    sources = xml.getElement(zone, 'sourceTerms/userDefinedScalars')
    fixed = xml.getElement(zone, 'fixedValues/userDefinedScalars')
    for scalarID, _name in db.getUserDefinedScalars():
        if xml.getElement(sources, f'scalarSource[scalarID="{scalarID}"]') is None:
            sources.append(xml.createElement(
                f'<scalarSource disabled="true" xmlns="https://foamflow.org"><scalarID>{scalarID}</scalarID>'
                '<unit>valueForEntireCellZone</unit><specification>constant</specification><constant>0</constant>'
                '<piecewiseLinear><t>0</t><v>0</v></piecewiseLinear><polynomial></polynomial></scalarSource>'))
        if xml.getElement(fixed, f'scalar[scalarID="{scalarID}"]') is None:
            fixed.append(xml.createElement(
                f'<scalar xmlns="https://foamflow.org"><scalarID>{scalarID}</scalarID>'
                '<value disabled="true">0</value></scalar>'))

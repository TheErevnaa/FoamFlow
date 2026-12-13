#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.boundary.boundary_data import BoundaryData
from foamflow.base.cell_zone.cell_zone import CellZoneData
from foamflow.base.region.poly_mesh import PolyMeshRegion
from foamflow.base.region.region_patch import RegionInitializationPatch
from foamflow.base.region.regions_cache import regionCache, _RegionsCache
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.coredb_writer import CoreDBWriter

REGIONS_XPATH = '/regions'


class RegionService:
    @staticmethod
    def getBoundary(bcid: str):
        return regionCache.boundaries[bcid]

    @staticmethod
    def getBoundaries():
        return regionCache.boundaries.values()

    @staticmethod
    def getBoundariesIn(rname):
        try:
            return regionCache.regions[rname].boundaries
        except KeyError:
            from foamflow.base.region.region_data import BoundaryModel
            from foamflow.base.boundary.boundary_data import BoundaryData
            from foamflow.coredb.boundary_db import GeometricalType, BoundaryType
            db = CoreDB()
            boundaries = []
            for bcid, name, _ in db.getBoundaryConditions(rname):
                xpath = BoundaryDB.getXPath(bcid)
                gtype_val = db.getValue(xpath + '/geometricalType')
                ptype_val = db.getValue(xpath + '/physicalType')
                gtype = GeometricalType(gtype_val) if gtype_val else GeometricalType.WALL
                bctype = BoundaryType(ptype_val) if ptype_val else BoundaryType.WALL
                boundary = BoundaryData(name=name, geometricalType=gtype, bctype=bctype)
                model = BoundaryModel(boundary=boundary, startFace=0, rname=rname)
                model.setID(str(bcid))
                boundaries.append(model)
            return boundaries

    @staticmethod
    def getCellZone(czid: str):
        return regionCache.cellZones[czid]

    @staticmethod
    def getCellZones():
        return regionCache.cellZones.values()

    @staticmethod
    def isMultiRegion():
        return len(regionCache.regions) > 1

    @staticmethod
    def reloadBoundary(bcid: str):
        new = BoundaryData.fromElement(CoreDB().getElement(BoundaryDB.getXPath(bcid)))
        regionCache.boundaries[bcid].boundary = new

    @staticmethod
    def reloadCellZone(czid: str):
        new = CellZoneData.fromElement(CoreDB().getElement(CellZoneDB.getXPath(czid)))
        regionCache.cellZones[czid].cellZone = new

    @staticmethod
    def matches(vtkMesh: dict):
        if regionCache is None:
            return False

        regions = regionCache.regions
        if set(regions) != set(rname for rname in vtkMesh if 'boundary' in vtkMesh[rname]):
            return False

        for rname, region in regions.items():
            if set(region.getBoundaryNames()) != set(vtkMesh[rname]['boundary'].keys()):
                return False

            if 'zones' in vtkMesh[rname] and 'cellZones' in vtkMesh[rname]['zones']:
                newCellZones = set(vtkMesh[rname]['zones']['cellZones'].keys())
            else:
                newCellZones = {}

            if set(region.getCellZoneNames(includeEntireZone=False)) != newCellZones:
                return False

        return True

    @staticmethod
    def clear():
        regionCache.clear()

    @staticmethod
    def replace(data: list[PolyMeshRegion]):
        regionCache.replace(data)

        element = regionCache.toElement()
        with CoreDB() as db:
            # replaceElement validates the document and counts the change; a second
            # whole-document validation (increaseConfigCount) doubled the GUI-thread
            # time of a mesh load (GH WB2).
            db.replaceElement(REGIONS_XPATH, element)

    @staticmethod
    async def buildAsync(data: list[PolyMeshRegion]):
        """``replace`` in two halves (GH WB2): the regions and their CoreDB element are
        built here in short steps, changing nothing; ``commit`` then puts them in
        place in one step, so no reader sees the old CoreDB with the new cache."""
        cache = _RegionsCache()
        cache.replace(data)
        element = await cache.toElementAsync()
        return cache, element

    @staticmethod
    def commit(built):
        """Put a ``buildAsync`` result in place, in the caller's CoreDB transaction."""
        cache, element = built
        CoreDB().replaceElement(REGIONS_XPATH, element)
        regionCache.adopt(cache)

    @staticmethod
    def updatePolyMeshData(polyMeshBoundaries: dict):
        regionCache.updatePolyMeshData(polyMeshBoundaries)

    @staticmethod
    def updateInitialization(patches: list[RegionInitializationPatch], writer: CoreDBWriter = None):
        with CoreDB() as db:
            for p in patches:
                p.applyToDB(db)

            if writer is not None:
                writer.updateInDB(db)

            # db.increaseConfigCount()

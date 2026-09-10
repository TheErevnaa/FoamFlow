#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import re
from typing import Optional

from PyFoam.RunDictionary.ParsedParameterFile import ParsedBoundaryDict
from PySide6.QtCore import QObject, Signal
from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
from vtkmodules.vtkCommonCore import VTK_MULTIBLOCK_DATA_SET, VTK_UNSTRUCTURED_GRID, VTK_POLY_DATA

from foamflow_core.openfoam.constants import Directory

from foamflow.app import app
from foamflow.base.event_bus import EventBus, RegionComponents
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.base.monitor.monitor import MonitorManager
from foamflow.base.region.poly_mesh import PolyMeshRegion
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryType, GeometricalType, BoundaryDB
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.region_db import DEFAULT_REGION_NAME
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.constant.region_properties import RegionProperties
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.mesh.mesh_model import ActorInfo, MeshModel
from foamflow.services.region.region_service import RegionService


logger = logging.getLogger(__name__)


def build(mBlock):
    vtkMesh = {}
    n = mBlock.GetNumberOfBlocks()
    for i in range(0, n):
        if mBlock.HasMetaData(i):
            name = mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME())
        else:
            name = ''
        ds = mBlock.GetBlock(i)
        dsType = ds.GetDataObjectType()
        if dsType == VTK_MULTIBLOCK_DATA_SET:
            vtkMesh[name] = build(ds)
        elif dsType == VTK_UNSTRUCTURED_GRID:
            if ds.GetNumberOfCells() > 0:
                vtkMesh[name] = ActorInfo(ds)
        elif dsType == VTK_POLY_DATA:
            vtkMesh[name] = ActorInfo(ds)
        else:
            vtkMesh[name] = f'Type {dsType}'  # ds

    return vtkMesh


inMatchPattern = re.compile('in([^a-zA-Z]|$)', re.IGNORECASE)
inletSearchPattern = re.compile('([^a-zA-Z]|^)inlet', re.IGNORECASE)
outMatchPattern = re.compile('out([^a-zA-Z]|$)', re.IGNORECASE)
outletSearchPattern = re.compile('([^a-zA-Z]|^)outlet', re.IGNORECASE)

emptyBoundaryName ='frontAndBackPlanes'

typesByName = {
    'symmetry':             BoundaryType.SYMMETRY,
    'empty':                BoundaryType.EMPTY,
    'wedge':                BoundaryType.WEDGE
}


def defaultBoundaryType(name, geometricalType: GeometricalType)->BoundaryType:
    if name == emptyBoundaryName:
        return BoundaryType.EMPTY

    if geometricalType == GeometricalType.PATCH or geometricalType == GeometricalType.WALL:
        if type_ := typesByName.get(name):
            return type_

        if inMatchPattern.match(name) or inletSearchPattern.search(name):
            return BoundaryType.VELOCITY_INLET

        if outMatchPattern.match(name) or outletSearchPattern.search(name):
            return BoundaryType.PRESSURE_OUTLET

        return BoundaryType.WALL

    if geometricalType == GeometricalType.CYCLIC:
        return BoundaryType.CYCLIC

    if geometricalType == GeometricalType.CYCLIC_AMI:
        return BoundaryType.INTERFACE

    if geometricalType == GeometricalType.CYCLIC_ACMI:
        return BoundaryType.CYCLIC_ACMI

    if geometricalType == GeometricalType.NON_CONFORMAL_CYCLIC:
        return BoundaryType.NON_CONFORMAL_CYCLIC

    if geometricalType == GeometricalType.NON_CONFORMAL_ERROR:
        return BoundaryType.NON_CONFORMAL_ERROR

    if geometricalType == GeometricalType.MAPPED_WALL:
        return BoundaryType.THERMO_COUPLED_WALL

    if geometricalType == GeometricalType.SYMMETRY:
        return BoundaryType.SYMMETRY

    if geometricalType == GeometricalType.EMPTY:
        return BoundaryType.EMPTY

    if geometricalType == GeometricalType.WEDGE:
        return BoundaryType.WEDGE

    if geometricalType == GeometricalType.INTERNAL:
        # UI-side stand-in only; the field writers force the 'internal'
        # constraint patchField for this geometry regardless of the BC type.
        return BoundaryType.WALL

    return BoundaryType.WALL


class PolyMeshLoader(QObject):
    progress = Signal(str)

    @classmethod
    def loadBoundaryDict(cls, path, listLengthUnparsed=None, longListOutputThreshold=None):
        return ParsedBoundaryDict(path, listLengthUnparsed=listLengthUnparsed, treatBinaryAsASCII=True, longListOutputThreshold=longListOutputThreshold)

    def buildMeshTopology(self):
        mesh: dict[str, RegionComponents] = {}

        db = coredb.CoreDB()
        for rname in db.getRegions():
            cellZones: dict[str, str] = {}
            boundaries: dict[str, str] = {}

            for czid, czname in db.getCellZones(rname):
                cellZones[czname] = str(czid)

            for bcid, bcname, _ in db.getBoundaryConditions(rname):
                boundaries[bcname] = str(bcid)

            mesh[rname] = {
                'cellZones': cellZones,
                'boundaries': boundaries
            }

        return mesh

    async def loadMesh(self):
        self.progress.emit(self.tr("Loading Mesh..."))
        boundaries = self._loadBoundaries()

        async with OpenFOAMReader() as reader:
            await reader.setupReader()

        vtkMesh = await self._getVtkMesh()

        oldMesh = self.buildMeshTopology()
        updated = self._updateDB(vtkMesh, boundaries)
        newMesh = self.buildMeshTopology()

        await EventBus().onMeshLoading.emit(oldMesh, newMesh)

        await self._updateMeshModel(vtkMesh)
        if updated:
            app.updateMesh()

    async def loadVtk(self):
        self.progress.emit(self.tr("Loading Mesh..."))
        vtkMesh = await self._getVtkMesh()
        await self._updateMeshModel(vtkMesh)

    def _loadBoundaries(self):
        def toTypedBoundaryConditions(dictBoundaries):
            for name, boundary in dictBoundaries.items():
                b_type = boundary['type']
                if b_type == 'symmetryPlane':
                    b_type = 'symmetry'
                elif b_type == 'mappedExtrudedWall':
                    b_type = 'mappedWall'
                try:
                    geo_type = GeometricalType(b_type)
                except ValueError:
                    geo_type = GeometricalType.PATCH
                    b_type = 'patch'
                boundary['type'] = b_type
                boundary['bctype'] = defaultBoundaryType(name, geo_type)

            return dictBoundaries

        def normalizeSymmetryPlaneOnDisk(boundaryFilePath):
            """
            FoamFlow canonicalizes 'symmetryPlane' to 'symmetry' in the DB and
            in all generated 0/ field files. If the mesh file itself still says
            'symmetryPlane', OpenFOAM fails at runtime because a 'symmetry'
            fvPatchField is not valid on a 'symmetryPlane' patch. Normalize the
            on-disk polyMesh/boundary once at load so mesh and generated
            fields agree (geometrically equivalent constraint; a backup is
            written alongside as 'boundary.orig').
            """
            try:
                from pathlib import Path
                bp = Path(boundaryFilePath)
                if not bp.is_file():
                    return
                txt = bp.read_text(encoding='utf-8', errors='ignore')
                if 'symmetryPlane' not in txt:
                    return
                backup = bp.with_name('boundary.orig')
                if not backup.exists():
                    backup.write_text(txt, encoding='utf-8')
                bp.write_text(txt.replace('symmetryPlane', 'symmetry'),
                              encoding='utf-8')
                logger.info('polyMesh/boundary: normalized symmetryPlane -> '
                            'symmetry (backup: boundary.orig)')
            except Exception:
                logger.exception('Failed to normalize symmetryPlane in %s',
                                 boundaryFilePath)

        boundaries = {}

        path = FileSystem.constantPath()
        regions = RegionProperties.loadRegions(path)
        if len(regions) > 1 or (regions and regions[0] != ''):
            for rname in regions:
                bfile = path / rname / Directory.POLY_MESH_DIRECTORY_NAME / 'boundary'
                if not bfile.is_file() and bfile.with_name('boundary.gz').is_file():
                    bfile = bfile.with_name('boundary.gz')
                normalizeSymmetryPlaneOnDisk(bfile)
                boundaryDict = self.loadBoundaryDict(bfile)
                boundaries[rname] = toTypedBoundaryConditions(boundaryDict.content)
        else:
            bfile = path / 'polyMesh' / 'boundary'
            if not bfile.is_file() and bfile.with_name('boundary.gz').is_file():
                bfile = bfile.with_name('boundary.gz')
            normalizeSymmetryPlaneOnDisk(bfile)
            boundaryDict = self.loadBoundaryDict(bfile)
            boundaries[''] = toTypedBoundaryConditions(boundaryDict.content)

        return boundaries

    async def _getVtkMesh(self):
        """
        VtkMesh dict
        {
            <region> : {
                "boundary" : {
                    <boundary> : <ActorInfo>
                    ...
                },
                "internalMesh" : <ActorInfo>,
                "zones" : {
                    "cellZones" : {
                        <cellZone> : <ActorInfo>,
                        ...
                    }
                }
            },
            ...
        }
        """
        def readerProgressEvent(progress: int):
            self.progress.emit(self.tr('Loading Mesh : ') + str(progress) +'%')

        async with OpenFOAMReader() as reader:
            await reader.refresh()
            reader.setTimeValue(0)
            reader.readerProgressEvent.connect(readerProgressEvent)
            await reader.update()
            reader.readerProgressEvent.disconnect(readerProgressEvent)  # This has side effect of clearing all calls that have not been called yet.
            output = reader.getOutput()

        vtkMesh = build(output)
        if 'boundary' in vtkMesh:  # single region mesh
            vtkMesh = {'': vtkMesh}

        return vtkMesh

    def _updateDB(self, vtkMesh, boundaries):
        def typedGeometry(rname, bcname):
            try:
                return GeometricalType(boundaries[rname][bcname]['type'])
            except ValueError:
                return GeometricalType.PATCH

        def getSamplePatch(rname, bcname):
            region = None
            patch = None

            if rname == DEFAULT_REGION_NAME:
                rname = ''

            if rname in boundaries and bcname in boundaries[rname]:
                b = boundaries[rname][bcname]
                if 'samplePatch' in b:
                    patch = b['samplePatch']
                    region = b['sampleRegion'] if 'sampleRegion' in b else rname

            if region == DEFAULT_REGION_NAME:
                region = ''

            return region, patch

        def findRegionForPatch(patch_name):
            for r in boundaries:
                if patch_name in boundaries[r]:
                    return r
            return None

        def getNeighbourPatchInfo(rname, bcname):
            if rname not in boundaries or bcname not in boundaries[rname]:
                return None, None
            b = boundaries[rname][bcname]
            if 'neighbourPatch' in b:
                npatch = b['neighbourPatch']
                nregion = b.get('neighbourRegion') or b.get('region')
                if not nregion:
                    nregion = findRegionForPatch(npatch) or rname
                return nregion, npatch
            return None, None

        def getCouplePatchByName(bcname: str):
            masterName = bcname[:-6] if bcname.endswith('_slave') else None
            slaveName = bcname + '_slave'
            slave2Name = slaveName + '_slave'

            hasSlave = False
            notMaster = False
            slave = None
            master = None
            for region in boundaries:
                for name, b in boundaries[region].items():
                    if b['bctype'] == BoundaryType.WALL:
                        if name == slaveName:
                            hasSlave = True
                            slave = region, name
                        elif name == slave2Name:
                            notMaster = True
                        elif name == masterName:
                            master = region, name

            if hasSlave:            # {bcname} is a master boundary when {bcname}_slave exists
                if not notMaster:   # {bcname} cannot be a master when {bcname}_slave has slave {bcname}_slave_slave.
                    return slave
            elif masterName is not None:    # {bcname} is slave when {bcname} is {master}_slave and has no slave.
                return master

            return None

        def classifyCoupledBoundaryType(rname, bcname, coupleRegion, coupleName):
            boundary = boundaries[rname][bcname]
            coupledBoundary = boundaries[coupleRegion][coupleName]
            bctype = boundary['bctype']
            coupleBctype = coupledBoundary['bctype']

            if bctype == coupleBctype and BoundaryDB.needsCoupledBoundary(bctype):
                return bctype

            if rname != coupleRegion:
                return BoundaryType.THERMO_COUPLED_WALL

            if (bctype == BoundaryType.THERMO_COUPLED_WALL
                    or coupleBctype == BoundaryType.THERMO_COUPLED_WALL):
                return BoundaryType.THERMO_COUPLED_WALL

            return BoundaryType.INTERFACE

        def promoteCoupledPair(rname, bcname, coupleRegion, coupleName):
            if coupleRegion is None or not coupleName:
                return
            if coupleRegion not in boundaries or coupleName not in boundaries[coupleRegion]:
                return
            if rname not in boundaries or bcname not in boundaries[rname]:
                return

            boundary = boundaries[rname][bcname]
            coupledBoundary = boundaries[coupleRegion][coupleName]
            bctype = classifyCoupledBoundaryType(rname, bcname, coupleRegion, coupleName)

            boundary['bctype'] = bctype
            coupledBoundary['bctype'] = bctype
            boundary['couple'] = coupledBoundary
            coupledBoundary['couple'] = boundary

        def promoteMappedWallPairs():
            for rname, regionBoundaries in boundaries.items():
                for bcname, boundary in regionBoundaries.items():
                    if typedGeometry(rname, bcname) != GeometricalType.MAPPED_WALL:
                        continue
                    sampleRegion, samplePatch = getSamplePatch(rname, bcname)
                    if not samplePatch:
                        continue
                    if getSamplePatch(sampleRegion, samplePatch) == (rname, bcname):
                        promoteCoupledPair(rname, bcname, sampleRegion, samplePatch)

        def promoteNeighbourPatchPairs():
            pairTypes = {
                BoundaryType.WALL,
                BoundaryType.INTERFACE,
                BoundaryType.THERMO_COUPLED_WALL,
            }
            for rname, regionBoundaries in boundaries.items():
                for bcname, boundary in regionBoundaries.items():
                    if boundary['bctype'] not in pairTypes:
                        continue
                    nregion, npatch = getNeighbourPatchInfo(rname, bcname)
                    if nregion is None or not npatch:
                        continue
                    if nregion not in boundaries or npatch not in boundaries[nregion]:
                        continue

                    nregionRecip, npatchRecip = getNeighbourPatchInfo(nregion, npatch)
                    if (nregionRecip, npatchRecip) not in [(rname, bcname), (None, None)]:
                        continue

                    promoteCoupledPair(rname, bcname, nregion, npatch)

        def promoteSlaveNamePairs():
            for rname, regionBoundaries in boundaries.items():
                for bcname, boundary in regionBoundaries.items():
                    if bcname.endswith('_slave') or boundary['bctype'] != BoundaryType.WALL:
                        continue

                    slaveName = bcname + '_slave'
                    slave2Name = slaveName + '_slave'
                    if slave2Name in regionBoundaries:
                        continue

                    if slaveName in regionBoundaries:
                        slaveBoundary = regionBoundaries[slaveName]
                        if slaveBoundary['bctype'] == BoundaryType.WALL:
                            promoteCoupledPair(rname, bcname, rname, slaveName)
                        continue

                    couple = getCouplePatchByName(bcname)
                    if couple:
                        coupleRegion, coupleName = couple
                        promoteCoupledPair(rname, bcname, coupleRegion, coupleName)

        db = coredb.CoreDB()
        if RegionService.matches(vtkMesh):
            RegionService.updatePolyMeshData(boundaries)
            return False

        UserDefinedScalarsDB.clearUserDefinedScalars(db)
        RegionService.clear()
        MonitorManager.clearMonitors()
        DPMModelManager.turnOff(meshUpdated=True)

        promoteMappedWallPairs()
        promoteNeighbourPatchPairs()
        promoteSlaveNamePairs()

        regions = []
        for rname in boundaries:
            for bcname in vtkMesh[rname]['boundary']:
                boundary = boundaries[rname][bcname]
                b_type = boundary['type']
                if b_type == 'symmetryPlane':
                    b_type = 'symmetry'
                try:
                    geometricalType = GeometricalType(b_type)
                except ValueError:
                    geometricalType = GeometricalType.PATCH

                coupledBoundary: Optional[dict] = None
                if BoundaryDB.needsCoupledBoundary(boundary['bctype']):
                    if geometricalType == GeometricalType.MAPPED_WALL and 'samplePatch' in boundary:
                        sampleRegion, samplePatch = getSamplePatch(rname, bcname)
                        if samplePatch and getSamplePatch(sampleRegion, samplePatch) == (rname, bcname):
                            coupledBoundary = boundaries[sampleRegion][samplePatch]
                    elif 'neighbourPatch' in boundary:
                        nregion, npatch = getNeighbourPatchInfo(rname, bcname)
                        # NOTE: nregion is '' (falsy) for single-region meshes — do not truthiness-test it.
                        if npatch and nregion is not None and nregion in boundaries and npatch in boundaries[nregion]:
                            nregion_recip, npatch_recip = getNeighbourPatchInfo(nregion, npatch)
                            if npatch_recip == bcname and nregion_recip == rname:
                                coupledBoundary = boundaries[nregion][npatch]
                elif boundary['bctype'] == BoundaryType.WALL:     # Geometrica type is patch or wall.
                    if couple := getCouplePatchByName(bcname):
                        coupleRegion, coupleName = couple
                        coupledBoundary = boundaries[coupleRegion][coupleName]
                        if coupleRegion == rname:
                            boundary['bctype'] = BoundaryType.INTERFACE
                        else:
                            boundary['bctype'] = BoundaryType.THERMO_COUPLED_WALL

                if coupledBoundary and ('bctype' in coupledBoundary) and (coupledBoundary['bctype'] == boundary['bctype']):
                    boundary['couple'] = coupledBoundary
                    coupledBoundary['couple'] = boundary

            regions.append(
                PolyMeshRegion(rname=rname,
                               boundaries=boundaries[rname],
                               cellZones=(vtkMesh[rname]['zones']['cellZones'].keys()
                                          if 'zones' in vtkMesh[rname] and 'cellZones' in vtkMesh[rname]['zones']
                                          else [])))

        RegionService.replace(regions)

        return True

    async def _updateMeshModel(self, vtkMesh):
        db = coredb.CoreDB()

        # Publish view-neutral datasets before either renderer builds actors.
        # Setup MeshModel and the permanent Results canvas intentionally create
        # separate actor/mapper instances from this one immutable generation.
        from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
        MeshDatasetProvider().replace(vtkMesh)

        meshModel = MeshModel()
        cellZones = {}
        internalMeshes = {}
        for rname in db.getRegions():
            for bcid, bcname, _ in db.getBoundaryConditions(rname):
                meshModel.setActorInfo(bcid, vtkMesh[rname]['boundary'][bcname])

            for czid, czname in db.getCellZones(rname):
                if not CellZoneDB.isRegion(czname):
                    cellZones[czid] = vtkMesh[rname]['zones']['cellZones'][czname]

            internalMeshes[rname] = vtkMesh[rname]['internalMesh']

        app.updateMeshModel(meshModel, cellZones, internalMeshes)

        ScaffoldsDB().rematchBoundaries()

        await GraphicsDB().updatePolyMeshAll()

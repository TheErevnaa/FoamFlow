#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio; from foamflow.openfoam.generation_report import writer_fault
import concurrent.futures
import gzip
import logging
import re
import threading
from pathlib import Path
from typing import Optional

from PyFoam.RunDictionary.ParsedParameterFile import ParsedBoundaryDict
from PySide6.QtCore import QObject, Signal
from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
from vtkmodules.vtkCommonCore import VTK_MULTIBLOCK_DATA_SET, VTK_UNSTRUCTURED_GRID, VTK_POLY_DATA
from vtkmodules.vtkIOParallel import vtkPOpenFOAMReader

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
from foamflow.core_utils import tasks
from foamflow.openfoam.openfoam_reader import DECOMPOSED, OpenFOAMReader
from foamflow_core.vtk_threads import vtk_run_in_thread
from foamflow.mesh.mesh_model import ActorInfo, DeferredVolumeInfo, DisplayMode, MeshModel, featureEdgesOf
from foamflow.mesh.preview import STATUS_OK, Unsupported, build_boundary_preview, read_counts
from foamflow.services.region.region_service import RegionService


logger = logging.getLogger(__name__)


def _surfaceBlocks(mBlock, out):
    for i in range(mBlock.GetNumberOfBlocks()):
        ds = mBlock.GetBlock(i)
        if ds is None:
            continue
        dsType = ds.GetDataObjectType()
        if dsType == VTK_MULTIBLOCK_DATA_SET:
            _surfaceBlocks(ds, out)
        elif dsType == VTK_POLY_DATA:
            out.append(ds)
    return out


def prepareMeshBlocks(mBlock, withFeatures: bool) -> dict:
    """VTK worker job of the mesh load (FRZ-01): everything a filter computes before
    ``build`` wraps the blocks on the GUI thread.  Patches are reader polydata and
    need no geometry filter; their feature edges are computed here only when the
    display mode needs them at load.  Returns {patch address (__this__): edges}."""
    if not withFeatures:
        return {}
    patches = _surfaceBlocks(mBlock, [])
    return {p.__this__: featureEdgesOf(p) for p in patches}  # id() of a wrapper is not stable


def build(mBlock, prepared: Optional[dict] = None):
    """Wrap the reader blocks in ActorInfos.  Cheap, runs on the GUI thread: patches
    get a mapper/actor over the reader polydata; internal mesh and cell zones keep the
    dataset only (their surface is built off-thread on first request)."""
    prepared = prepared or {}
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
            vtkMesh[name] = build(ds, prepared)
        elif dsType == VTK_UNSTRUCTURED_GRID:
            if ds.GetNumberOfCells() > 0:
                vtkMesh[name] = ActorInfo(ds, lazy=True)
        elif dsType == VTK_POLY_DATA:
            vtkMesh[name] = ActorInfo(ds, featureEdges=prepared.get(ds.__this__), lazy=True)
        else:
            vtkMesh[name] = f'Type {dsType}'  # ds

    return vtkMesh


#: GH WB (S10b): meshes with at least this many cells show their patches from the
#: bounded boundary reader and read the cells after the load.  Smaller meshes keep
#: the reader load: it is fast there and draws exactly what it drew before.
PREVIEW_MIN_CELLS = 1_000_000
#: The Setup patches are never decimated: they stay the mesh faces (boundary
#: conditions, face counts and face centres are taken from them).
_NO_DECIMATION = 1 << 62

_COMMENTS = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)
_HEADER = re.compile(r'FoamFile\s*\{.*?\}', re.S)
_LIST_SIZE = re.compile(r'\s*(\d+)\s*\(')


def zoneCount(meshDir: Path, name: str = 'cellZones') -> int:
    """Zones in ``meshDir/<name>`` from the head of the file: 0 without the file,
    -1 when the head does not say (the caller then treats zones as present)."""
    for fileName in (name, name + '.gz'):
        path = Path(meshDir) / fileName
        if not path.is_file():
            continue
        try:
            opener = gzip.open if fileName.endswith('.gz') else open
            with opener(path, 'rb') as f:
                head = f.read(65536).decode('latin-1')
        except OSError:
            logger.info('zone count not read: %s', path, exc_info=True)
            return -1
        head = _COMMENTS.sub('', head)
        header = _HEADER.search(head)
        size = _LIST_SIZE.match(head[header.end():] if header else head)
        return int(size.group(1)) if size else -1
    return 0


def _meshDirs(caseRoot, rname: str, layout: str) -> list:
    sub = Path('constant') / rname / 'polyMesh' if rname else Path('constant/polyMesh')
    dirs = [Path(caseRoot) / sub]
    if layout == 'decomposed':
        dirs.append(Path(caseRoot) / 'processor0' / sub)
    return dirs


def previewMeshJob(caseRoot, regions, layout, withFeatures, cancelled=None):
    """VTK worker job of a large mesh load (GH WB, S10b): the patches of every region
    from the bounded boundary reader, without reading the cells.

    Returns ``({region: {patch: (surface, featureEdges)}}, None)``, or ``(None,
    reason)`` when the reader load is used instead: a small mesh, cell zones (the
    reader reads them with the cells), a mesh in a time directory, a format the
    bounded reader does not take, or a boundary that does not fit in memory."""
    cells = 0
    for rname in regions:
        counts = read_counts(caseRoot, rname or None, layout=layout)
        if isinstance(counts, Unsupported):
            return None, f'unsupported: {counts.reason}'
        if counts.cells is None:
            return None, 'no cell count in the owner header'
        cells += counts.cells
    if cells < PREVIEW_MIN_CELLS:
        return None, f'{cells} cells'
    for rname in regions:
        if any(zoneCount(d) != 0 for d in _meshDirs(caseRoot, rname, layout)):
            return None, f'cell zones in region "{rname}"'
    patches = {}
    for rname in regions:
        result = build_boundary_preview(caseRoot, rname or None, layout=layout,
                                        triangle_budget=_NO_DECIMATION, max_bytes=_NO_DECIMATION,
                                        with_feature_edges=False, cancelled=cancelled)
        if result.status != STATUS_OK:
            reason = result.unsupported.reason if result.unsupported is not None else result.status
            return None, f'{reason} in region "{rname}"'
        if result.mesh_in_time_dirs:
            return None, f'a time directory holds a mesh of region "{rname}"'
        patches[rname] = {p.name: (p.surface, featureEdgesOf(p.surface) if withFeatures else None)
                          for p in result.patches}
    return patches, None


def internalMeshesOf(mBlock) -> dict:
    """{region: internal mesh} of a reader output, keyed as ``build`` keys it
    ('' for a single-region mesh)."""
    found = {}
    for i in range(mBlock.GetNumberOfBlocks()):
        ds = mBlock.GetBlock(i)
        if ds is None:
            continue
        name = mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME()) if mBlock.HasMetaData(i) else ''
        dsType = ds.GetDataObjectType()
        if dsType == VTK_UNSTRUCTURED_GRID and name == 'internalMesh':
            if ds.GetNumberOfCells() > 0:
                found[''] = ds
        elif dsType == VTK_MULTIBLOCK_DATA_SET and name not in ('boundary', 'zones'):
            inner = internalMeshesOf(ds)
            if '' in inner:
                found[name] = inner['']
    return found


def readInternalMeshesNow(caseRoot, foamFile, source) -> dict:
    """{region: internal mesh}, read on the calling thread by a reader of its own;
    mesh only, at time 0.  The cell read of a preview load (on its own thread) and the
    fallback of DeferredVolumeInfo.dataSet."""
    reader = vtkPOpenFOAMReader()
    reader.SetCaseType(vtkPOpenFOAMReader.DECOMPOSED_CASE if source == DECOMPOSED
                       else vtkPOpenFOAMReader.RECONSTRUCTED_CASE)
    reader.SetFileName(str(foamFile))
    reader.CreateCellToPointOff()
    reader.SkipZeroTimeOff()
    reader.ReadZonesOff()
    reader.UpdateInformation()
    reader.DisableAllCellArrays()
    reader.DisableAllPointArrays()
    reader.DisableAllLagrangianArrays()
    for i in range(reader.GetNumberOfPatchArrays()):
        name = reader.GetPatchArrayName(i)
        reader.SetPatchArrayStatus(name, 1 if name.endswith('internalMesh') else 0)
    reader.SetTimeValue(0)
    reader.Update()
    logger.info('internal mesh read: %s', caseRoot)
    return internalMeshesOf(reader.GetOutput())


#: GH WB2: the cell reads of preview loads run here, one at a time, each with a reader
#: of its own.  The reader cannot be stopped (it ignores AbortExecute), so a read that
#: is no longer wanted runs to its end on this thread and is dropped: it holds neither
#: the shared reader nor the VTK worker, so the next load does not wait for it.  A
#: newer read waits behind it, which bounds the memory to two meshes.
_cellReads = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix='foamflow-cells')


class VolumeRead:
    """The cells of a preview load: one read fills the internal mesh of every region."""

    def __init__(self, caseRoot, foamFile, source, regions):
        self._caseRoot = caseRoot
        self._foamFile = foamFile
        self._source = source
        self.infos = {rname: DeferredVolumeInfo(lambda r=rname: self.readNow(r)) for rname in regions}
        self.task = None
        self._future: Optional[concurrent.futures.Future] = None

    def schedule(self):
        """From now on the cells are on their way: an early reader waits for them
        (``dataSetAsync``) instead of reading them itself."""
        for info in self.infos.values():
            info.startReading()

    def pending(self) -> bool:
        return any(not info.isRead() for info in self.infos.values())

    def fill(self, found: dict):
        for rname, info in self.infos.items():
            info.fill(found.get(rname))

    def abandon(self):
        """The load was replaced or the project closed: nobody waits for these cells."""
        if self._future is not None:
            self._future.cancel()       # not started: never runs; running: dropped at its end
        for info in self.infos.values():
            info.abandon()

    def readNow(self, rname):
        """GUI-thread fallback for a consumer that cannot wait (DeferredVolumeInfo.dataSet):
        the rest of the background read when it runs, else a read of its own."""
        future = self._future
        found = None
        if future is not None and not future.cancelled():
            try:
                found = future.result()
            except Exception:
                logger.warning('The background read of the internal mesh failed.', exc_info=True)
        if found is None:
            found = readInternalMeshesNow(self._caseRoot, self._foamFile, self._source)
        for name, info in self.infos.items():
            if name != rname and not info.isRead():
                info.fill(found.get(name))
        return found.get(rname)

    async def read(self, onDone=None):
        """Read the cells on the cell-read thread with a reader of its own (GH WB2)."""
        self.schedule()
        found = {}
        self._future = _cellReads.submit(readInternalMeshesNow, self._caseRoot, self._foamFile, self._source)
        try:
            found = await asyncio.wrap_future(self._future)
        except asyncio.CancelledError:
            self.abandon()
            raise
        except Exception:
            logger.warning('The internal mesh was not read after the load.', exc_info=True)
            found = {}
        self.fill(found)
        if found and onDone is not None:
            onDone()


_volumeRead: Optional[VolumeRead] = None


def cancelVolumeRead():
    """Stop the cell read of the previous preview load (a new load replaces it)."""
    global _volumeRead
    current, _volumeRead = _volumeRead, None
    if current is None:
        return
    if current.task is not None and not current.task.done():
        current.task.cancel()
    else:
        current.abandon()


def publishableMesh(vtkMesh: dict) -> dict:
    """``vtkMesh`` without the internal meshes not read yet: the dataset provider
    takes every dataset it is given at once, which would read them here."""
    out = {}
    for rname, region in vtkMesh.items():
        internal = region.get('internalMesh') if isinstance(region, dict) else None
        if isinstance(internal, DeferredVolumeInfo) and not internal.isRead():
            region = {k: v for k, v in region.items() if k != 'internalMesh'}
        out[rname] = region
    return out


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

    if geometricalType in (GeometricalType.CYCLIC, GeometricalType.CYCLIC_SLIP):
        return BoundaryType.CYCLIC

    if geometricalType == GeometricalType.CYCLIC_AMI:
        return BoundaryType.INTERFACE




    if geometricalType == GeometricalType.NON_CONFORMAL_CYCLIC:
        return BoundaryType.NON_CONFORMAL_CYCLIC

    if geometricalType == GeometricalType.NON_CONFORMAL_ERROR:
        return BoundaryType.NON_CONFORMAL_ERROR

    if geometricalType == GeometricalType.MAPPED_WALL:
        return BoundaryType.THERMO_COUPLED_WALL

    if geometricalType in (GeometricalType.SYMMETRY, GeometricalType.SYMMETRY_PLANE):
        return BoundaryType.SYMMETRY

    if geometricalType == GeometricalType.NON_CONFORMAL_MAPPED_WALL:
        return BoundaryType.THERMO_COUPLED_WALL

    if geometricalType == GeometricalType.EMPTY:
        return BoundaryType.EMPTY

    if geometricalType == GeometricalType.WEDGE:
        return BoundaryType.WEDGE

    if geometricalType == GeometricalType.INTERNAL:
        # UI-side stand-in only; the field writers force the 'internal'
        # constraint patchField for this geometry regardless of the BC type.
        return BoundaryType.WALL

    return BoundaryType.WALL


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
        # Rewrite only the patch TYPE token: the blanket replace also
        # renamed patches and groups called symmetryPlane (LWB-012).
        bp.write_text(re.sub(r'(\btype\s+)symmetryPlane(\s*;)', r'\g<1>symmetry\g<2>', txt),
                      encoding='utf-8')
        logger.info('polyMesh/boundary: normalized symmetryPlane -> '
                    'symmetry (backup: boundary.orig)')
    except Exception as exc:
        writer_fault('polymesh_loader.normalizeSymmetryPlaneOnDisk', exc); logger.exception('Failed to normalize symmetryPlane in %s',
                         boundaryFilePath)


# FoamMesh purpose -> the boundary-condition family filled for it (HANDOVER
# 1.1.6 §4.5); an ordinary editable type (Q-F6). The user gives every value.
BOUNDARY_TYPE_BY_PURPOSE = {
    'inlet':    BoundaryType.VELOCITY_INLET,
    'outlet':   BoundaryType.PRESSURE_OUTLET,
    'wall':     BoundaryType.WALL,
    'symmetry': BoundaryType.SYMMETRY,
    'empty':    BoundaryType.EMPTY,
    'wedge':    BoundaryType.WEDGE,
}


def handoffBoundaryType(handoff, rname, name, geometricalType: GeometricalType):
    """(bctype, basis) for a patch of a mesh with a hand-off file.

    Constraint and coupled types decide by type; an ordinary patch takes its
    purpose; one with no purpose keeps a placeholder the user must replace.
    """
    from foamflow.base.boundary.handoff_values import BASIS_NONE, BASIS_PURPOSE
    if geometricalType not in (GeometricalType.PATCH, GeometricalType.WALL):
        return defaultBoundaryType(name, geometricalType), None
    purpose = handoff.purpose(rname, name)
    bctype = BOUNDARY_TYPE_BY_PURPOSE.get(purpose)
    if bctype in (BoundaryType.VELOCITY_INLET, BoundaryType.PRESSURE_OUTLET) \
            and handoff.fluidSolid(rname) == 'solid':
        # A solid region has no flow: an inlet/outlet purpose proposes nothing
        # there (the 1.1.6 two-region sample marks the solid's 'right' outlet).
        return BoundaryType.WALL, BASIS_NONE
    if bctype is not None:
        return bctype, BASIS_PURPOSE
    # far_field / unclassified / none: nothing is proposed. A boundary needs
    # some type, so it gets a wall placeholder, marked for the user to pick.
    return BoundaryType.WALL, BASIS_NONE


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
        # The boundary file parse is pure Python (70 ms on a 300-patch mesh): off the GUI thread.
        boundaries = await asyncio.to_thread(self._loadBoundaries)
        from foamflow.services.results.results_service import ResultsService
        await ResultsService.instance().ainvalidate('mesh loaded', 'MESH')  # W1-B
        async with OpenFOAMReader() as reader:
            await reader.setupReader()
        cancelVolumeRead()
        # GH WB (S10b): a large mesh without cell zones shows its patches from the bounded
        # boundary reader; its cells are read after the load (_updateMeshModel).
        vtkMesh = await self._previewVtkMesh(self._featuresNeededAtLoad())
        if vtkMesh is None:
            vtkMesh = await self._getVtkMesh()
        oldMesh = self.buildMeshTopology()
        updated = await self._updateDBAsync(vtkMesh, boundaries)
        newMesh = self.buildMeshTopology()
        # GH WB: let the event loop run between the long GUI-thread steps (the region
        # write, the model, the project save): one stall each instead of one for all.
        await asyncio.sleep(0.005)  # a timer, so Qt paints and takes input in between

        await EventBus().onMeshLoading.emit(oldMesh, newMesh)
        await self._updateMeshModel(vtkMesh)
        await asyncio.sleep(0.005)
        if updated:
            app.updateMesh()

    async def loadVtk(self):
        self.progress.emit(self.tr("Loading Mesh..."))
        # FF-1114b: read once; the time cache stays when the mesh on disk is unchanged.
        vtkMesh, keepCache = await self._meshFromCacheOrInvalidate()
        vtkMesh = vtkMesh if vtkMesh is not None else await self._getVtkMesh(refresh=not keepCache)
        await self._updateMeshModel(vtkMesh)

    def _loadBoundaries(self):
        from foamflow.openfoam.polymesh import foammesh_handoff
        handoff = foammesh_handoff.current()
        self._handoff = handoff
        self._handoffNotices = []

        def toTypedBoundaryConditions(dictBoundaries, rname=''):
            for name, boundary in dictBoundaries.items():
                b_type = boundary['type']
                if handoff is not None:
                    # The mesh type is FoamMesh's: keep it (symmetryPlane too).
                    # An unknown type is flagged, and the DB records it as a
                    # 'patch' only because the DB cannot hold it; the mesh file
                    # keeps the real type (Boundary.build).
                    boundary['meshType'] = b_type
                    lookup = 'mappedWall' if b_type == 'mappedExtrudedWall' else b_type
                    try:
                        geo_type = GeometricalType(lookup)
                    except ValueError:
                        geo_type = GeometricalType.PATCH
                        boundary['unknownType'] = True
                        self._handoffNotices.append(
                            f'Patch "{name}"{f" (region {rname})" if rname else ""} has mesh type '
                            f'"{b_type}", which FoamFlow does not know. It is kept as written in the mesh; '
                            f'choose its boundary condition yourself.')
                    boundary['type'] = geo_type.value
                    bctype, basis = handoffBoundaryType(handoff, rname, name, geo_type)
                    boundary['bctype'] = bctype
                    boundary['hintBasis'] = basis
                    boundary['purpose'] = handoff.purpose(rname, name)
                    continue

                if b_type == 'symmetryPlane':
                    b_type = 'symmetry'
                elif b_type == 'mappedExtrudedWall':
                    b_type = 'mappedWall'
                try:
                    geo_type = GeometricalType(b_type)
                except ValueError:
                    geo_type = GeometricalType.PATCH
                    if isUnknownMeshType(b_type):
                        # FA-A73-5: the mesh file keeps the type (Boundary.build);
                        # the DB records 'patch' because it cannot hold it.
                        boundary['unknownType'] = True
                        boundary['meshType'] = b_type
                        self._handoffNotices.append(
                            f'Patch "{name}"{f" (region {rname})" if rname else ""} has mesh type '
                            f'"{b_type}", which FoamFlow does not know. It is kept as written in the mesh; '
                            f'choose its boundary condition yourself.')
                    b_type = 'patch'
                boundary['type'] = b_type
                boundary['bctype'] = defaultBoundaryType(name, geo_type)
                if geo_type in (GeometricalType.PATCH, GeometricalType.WALL):
                    from foamflow.base.boundary.handoff_values import BASIS_NAME
                    boundary['hintBasis'] = BASIS_NAME

            return dictBoundaries

        boundaries = {}

        path = FileSystem.constantPath()
        regions = RegionProperties.loadRegions(path)
        if len(regions) > 1 or (regions and regions[0] != ''):
            for rname in regions:
                bfile = path / rname / Directory.POLY_MESH_DIRECTORY_NAME / 'boundary'
                if not bfile.is_file() and bfile.with_name('boundary.gz').is_file():
                    bfile = bfile.with_name('boundary.gz')
                if handoff is None:
                    normalizeSymmetryPlaneOnDisk(bfile)
                boundaryDict = self.loadBoundaryDict(bfile)
                boundaries[rname] = toTypedBoundaryConditions(boundaryDict.content, rname)
        else:
            bfile = path / 'polyMesh' / 'boundary'
            if not bfile.is_file() and bfile.with_name('boundary.gz').is_file():
                bfile = bfile.with_name('boundary.gz')
            if handoff is None:
                normalizeSymmetryPlaneOnDisk(bfile)
            boundaryDict = self.loadBoundaryDict(bfile)
            boundaries[''] = toTypedBoundaryConditions(boundaryDict.content, '')

        return boundaries

    async def _getVtkMesh(self, refresh=True):
        """``refresh`` False (FF-1114b): the mesh on disk is the one the time cache was read
        against, so the reader is not rescanned and the cache is not emptied.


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

        withFeatures = self._featuresNeededAtLoad()
        cancelVolumeRead()
        if dataServerClient() is not None:     # FF-1115a: the read runs in the data server
            return await self._getVtkMeshFromServer(refresh, withFeatures)
        async with OpenFOAMReader() as reader:
            if refresh:
                await reader.refresh()
            reader.setTimeValue(0)
            reader.readerProgressEvent.connect(readerProgressEvent)
            # FRZ-02: the Setup read is mesh only (no fields, no cell-to-point).
            await reader.updateMeshOnly()
            reader.readerProgressEvent.disconnect(readerProgressEvent)  # This has side effect of clearing all calls that have not been called yet.
            output = reader.getOutput()
            # FRZ-01: filter work in the VTK worker, still under reader ownership so no
            # other read replaces the output meanwhile.
            prepared = await vtk_run_in_thread(prepareMeshBlocks, output, withFeatures)

        vtkMesh = build(output, prepared)
        if 'boundary' in vtkMesh:  # single region mesh
            vtkMesh = {'': vtkMesh}

        return vtkMesh

    @staticmethod
    def _regionNames() -> list:
        """Region names as ``_loadBoundaries`` reads them ('' for a single-region mesh)."""
        regions = RegionProperties.loadRegions(FileSystem.constantPath())
        if len(regions) > 1 or (regions and regions[0] != ''):
            return list(regions)
        return ['']

    async def _previewVtkMesh(self, withFeatures):
        """The vtkMesh of a large mesh from the bounded boundary reader (GH WB, S10b), or
        None when the reader load must be used.

        Patches only: each region's internal mesh is a DeferredVolumeInfo that the
        reader fills after the load (``_updateMeshModel`` starts that read)."""
        global _volumeRead
        caseRoot = FileSystem.caseRoot()
        if caseRoot is None:
            return None
        regions = self._regionNames()
        source = OpenFOAMReader._defaultSource(caseRoot)
        layout = 'decomposed' if source == DECOMPOSED else 'reconstructed'
        stop = threading.Event()
        try:
            if dataServerClient() is not None:     # FF-1115a: the boundary files are parsed in the data server
                patches, reason = await previewMeshInServer(str(caseRoot), regions, layout, withFeatures)
            else:
                patches, reason = await vtk_run_in_thread(
                    previewMeshJob, str(caseRoot), regions, layout, withFeatures, stop.is_set)
        except asyncio.CancelledError:
            stop.set()      # the worker job stops at its next piece
            raise
        except Exception:
            logger.warning('Boundary preview failed; the reader reads the mesh.', exc_info=True)
            return None
        if patches is None:
            logger.info('Mesh load by the reader: %s', reason)
            return None

        volumes = VolumeRead(caseRoot, FileSystem.foamFilePath(), source, regions)
        volumes.schedule()
        vtkMesh = {}
        for rname in regions:
            vtkMesh[rname] = {
                'boundary': {name: ActorInfo(surface, featureEdges=edges, lazy=True)
                             for name, (surface, edges) in patches[rname].items()},
                'internalMesh': volumes.infos[rname],
            }
        _volumeRead = volumes
        logger.info('Mesh load from the boundary files; the cells are read after the load.')
        return vtkMesh

    def _startVolumeRead(self, vtkMesh):
        """Read the cells of a preview load in the background (VolumeRead.read: a reader
        of its own on the cell-read thread); the dataset provider gets the internal
        meshes when they are in."""
        volumes = _volumeRead
        if volumes is None or not volumes.pending() or volumes.task is not None:
            return
        if not any(region.get('internalMesh') in volumes.infos.values()
                   for region in vtkMesh.values() if isinstance(region, dict)):
            return

        def publish():
            from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
            if _volumeRead is volumes:
                MeshDatasetProvider().replace(publishableMesh(vtkMesh))

        async def run():
            global _volumeRead
            try:
                await volumes.read(publish)
            finally:
                if _volumeRead is volumes:      # the mesh model holds the cells from now on
                    _volumeRead = None

        volumes.task = tasks.spawn(run(), owner=tasks.PROJECT, name='internal mesh read')

    @staticmethod
    def _featuresNeededAtLoad() -> bool:
        """Feature edges are computed during the load only when the view shows them now."""
        view = app.renderingView
        try:
            return view is not None and view.renderingMode() == DisplayMode.DISPLAY_MODE_FEATURE
        except Exception:
            logger.debug('rendering mode not known at load', exc_info=True)
            return False

    def _updateDB(self, vtkMesh, boundaries):
        regions, unchanged = self._planDB(vtkMesh, boundaries)
        if regions is None:
            return unchanged

        reimport = self._reimportPlan(regions)
        self._clearForNewMesh(keepReferences=reimport is not None and reimport.keepsReferences)
        RegionService.replace(regions)
        self._writeHandoffValues(boundaries, getattr(self, '_handoff', None))
        if reimport is not None:
            reimport.apply()     # HO3 G7: the person's work follows the stable ids

        return True

    async def _updateDBAsync(self, vtkMesh, boundaries):
        """``_updateDB`` for the load (GH WB2): the region element of a mesh with hundreds
        of patches is built in short steps; the clears and the write then happen in one."""
        regions, unchanged = self._planDB(vtkMesh, boundaries)
        if regions is None:
            return unchanged

        built = await RegionService.buildAsync(regions)
        reimport = self._reimportPlan(regions)
        self._clearForNewMesh(keepReferences=reimport is not None and reimport.keepsReferences)
        RegionService.commit(built)
        await asyncio.sleep(0.005)
        self._writeHandoffValues(boundaries, getattr(self, '_handoff', None))
        if reimport is not None:
            reimport.apply()     # HO3 G7: the person's work follows the stable ids

        return True

    @staticmethod
    def _clearForNewMesh(keepReferences=False):
        """``keepReferences``: a .foammesh re-import that kept every boundary, zone and region
        (HO3 G7): what names them (monitors, user-defined scalars, particle tracking) stays."""
        if not keepReferences:
            UserDefinedScalarsDB.clearUserDefinedScalars(coredb.CoreDB())
        RegionService.clear()
        if not keepReferences:
            MonitorManager.clearMonitors()
            DPMModelManager.turnOff(meshUpdated=True)

    def _reimportPlan(self, regions):
        """The .foammesh re-import plan (foamflow/mesh/foammesh_reimport.py), or None: an ordinary load."""
        from foamflow.mesh import foammesh_reimport
        return foammesh_reimport.plan(regions, getattr(self, '_handoff', None))

    def _planDB(self, vtkMesh, boundaries):
        """(regions to write, None), or (None, result of ``_updateDB``) when the mesh has
        the regions and patches of CoreDB and only its zones or face data were updated."""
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
            # Looked up by name in each region (a scan of every patch per patch was
            # quadratic: 0.6 s on the GUI thread for 300 patches).
            for region in boundaries:
                regionBoundaries = boundaries[region]
                for name in (slaveName, slave2Name, masterName):
                    if name is None or name not in regionBoundaries:
                        continue
                    if regionBoundaries[name]['bctype'] == BoundaryType.WALL:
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

        from foamflow.services.region import remesh_zone_sync
        from foamflow.mesh import foammesh_reimport
        # HO3 G7: a .foammesh re-import always rebuilds and carries the person's work by stable id
        # (a field the new file changed is updated even when every name is unchanged).
        if (not foammesh_reimport.active(getattr(self, '_handoff', None))
                and (RegionService.matches(vtkMesh) or remesh_zone_sync.zones_only_change(vtkMesh, boundaries))):
            RegionService.updatePolyMeshData(boundaries)
            return None, remesh_zone_sync.sync_remesh_zones(vtkMesh)

        handoff = getattr(self, '_handoff', None)

        def promoteHandoffPairs():
            """Pair only what the hand-off file pairs by identity (relations[]
            plus each side's own neighbourRegion/neighbourPatch, both ways).
            No name pattern pairs anything: a blocking baffle's <n>/<n>_slave
            stay two walls."""
            from foamflow.base.boundary.handoff_values import BASIS_RELATION
            for rname, regionBoundaries in boundaries.items():
                for bcname, boundary in regionBoundaries.items():
                    partner = handoff.partner(rname, bcname)
                    if partner is None:
                        continue
                    prname, pname = partner
                    if prname not in boundaries or pname not in boundaries[prname]:
                        continue
                    other = boundaries[prname][pname]
                    geometry = typedGeometry(rname, bcname)
                    if geometry in (GeometricalType.CYCLIC, GeometricalType.CYCLIC_SLIP):
                        bctype = BoundaryType.CYCLIC
                    elif geometry == GeometricalType.NON_CONFORMAL_CYCLIC:
                        bctype = BoundaryType.NON_CONFORMAL_CYCLIC
                    elif geometry in (GeometricalType.MAPPED_WALL, GeometricalType.NON_CONFORMAL_MAPPED_WALL):
                        phases = {handoff.fluidSolid(rname), handoff.fluidSolid(prname)}
                        if phases == {'fluid'}:
                            # Two fluids: a wall on each side, no thermal coupling
                            # unless the user asks for it (HANDOVER 1.1.6 §4.3).
                            bctype = BoundaryType.WALL
                        else:
                            bctype = BoundaryType.THERMO_COUPLED_WALL
                        for b in (boundary, other):
                            b['hintBasis'] = BASIS_RELATION   # filled from the file (handoff_values)
                    else:
                        continue
                    boundary['bctype'] = bctype
                    other['bctype'] = bctype
                    boundary['handoffPartner'] = other
                    other['handoffPartner'] = boundary

        if handoff is not None:
            promoteHandoffPairs()
        else:
            promoteMappedWallPairs()
            promoteNeighbourPatchPairs()
            promoteSlaveNamePairs()

        regions = []
        for rname in boundaries:
            for bcname in vtkMesh[rname]['boundary']:
                boundary = boundaries[rname][bcname]
                if handoff is not None:
                    partner = boundary.get('handoffPartner')
                    if partner is not None and BoundaryDB.needsCoupledBoundary(boundary['bctype']) \
                            and partner.get('bctype') == boundary['bctype']:
                        boundary['couple'] = partner
                        partner['couple'] = boundary
                    continue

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

        for rname in boundaries:
            regions.append(
                PolyMeshRegion(rname=rname,
                               boundaries=boundaries[rname],
                               cellZones=(vtkMesh[rname]['zones']['cellZones'].keys()
                                          if 'zones' in vtkMesh[rname] and 'cellZones' in vtkMesh[rname]['zones']
                                          else [])))

        return regions, None

    @staticmethod
    def _writeHandoffValues(boundaries, handoff):
        """Record every boundary type the hand-off file filled (base/boundary/handoff_values.py)."""
        from foamflow.base.boundary import handoff_values
        try:
            handoff_values.record_loaded_boundaries(boundaries, handoff)
        except Exception as exc:
            writer_fault('polymesh_loader._writeHandoffValues', exc); logger.warning('Hand-off values not recorded.', exc_info=True)

    def handoffNotices(self) -> list:
        """Messages for the user about the hand-off file of the mesh just loaded."""
        return list(getattr(self, '_handoffNotices', []))

    async def _updateMeshModel(self, vtkMesh, startCells=True):
        """``startCells`` False (FF-1114b, boundary first at open): the cells of a boundary
        preview are not read yet; ``_cellsAfterBoundary`` takes them from the open's read."""
        db = coredb.CoreDB()

        # Publish view-neutral datasets before either renderer builds actors.
        # Setup MeshModel and the permanent Results canvas intentionally create
        # separate actor/mapper instances from this one immutable generation.
        from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
        MeshDatasetProvider().replace(publishableMesh(vtkMesh))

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

        # Zone / internal-mesh ActorInfos carry no actor yet; the model hands their
        # surfaces out on request and releases them when it is replaced.
        meshModel.setVolumeInfos(cellZones, internalMeshes)
        app.updateMeshModel(meshModel, cellZones, internalMeshes)

        ScaffoldsDB().rematchBoundaries()

        await GraphicsDB().updatePolyMeshAll()
        if startCells:
            self._startVolumeRead(vtkMesh)

    # ------------------------------------------------------------------ FF-1114b
    async def loadAtOpen(self, loadGraphics, runCancelable) -> bool:
        """Project open (FF-1114b): the result time is read at most once.

        ``loadGraphics`` is GraphicsDB.load (it reads the time its graphics show);
        ``runCancelable(coro)`` runs a mesh step as the open's cancellable load and
        returns False when it was cancelled or failed.

        - A mesh of PREVIEW_MIN_CELLS or more shows its boundary from FoamFlow's own
          boundary reader first; the graphics then read their time once, and the cells
          of the Setup view are taken from that read (one mesh read when there is none).
        - Smaller meshes (or a boundary-reader refusal): the graphics read first, then
          the Setup mesh is built from the cached block (``loadVtk``); one mesh read when
          nothing is cached.
        Graphics load even when the mesh step was cancelled, as before."""
        caseRoot = FileSystem.caseRoot()
        stamped = GLOBAL_TIME_CACHE.meshStampOf(caseRoot) if caseRoot is not None else None
        if stamped is not None and stamped != meshStamp(caseRoot):
            from foamflow.services.results.results_service import ResultsService
            await ResultsService.instance().ainvalidate('mesh changed on disk since the cached read', 'MESH')
        self._openMesh = None
        if not await runCancelable(self._showBoundaryFirst()):
            await loadGraphics()
            return False
        await loadGraphics()
        if self._openMesh is not None:
            return await runCancelable(self._cellsAfterBoundary())
        return await runCancelable(self.loadVtk())

    async def _showBoundaryFirst(self):
        """The boundary preview of a large mesh into the mesh model (cells not read yet)."""
        self.progress.emit(self.tr("Loading Mesh..."))
        cancelVolumeRead()
        vtkMesh = await self._previewVtkMesh(self._featuresNeededAtLoad())
        if vtkMesh is None:
            return
        await self._updateMeshModel(vtkMesh, startCells=False)
        self._openMesh = vtkMesh
        logger.info('Project open: the boundary is shown first (boundary reader).')

    async def _cellsAfterBoundary(self):
        vtkMesh, self._openMesh = self._openMesh, None
        if not self._fillCellsFromCache(vtkMesh):
            self._startVolumeRead(vtkMesh)

    def _fillCellsFromCache(self, vtkMesh) -> bool:
        """The cells of a boundary-first open from the block the open read (no reader
        pass of their own), when that block is of this mesh."""
        global _volumeRead
        volumes = _volumeRead
        if volumes is None or not volumes.pending():
            return False
        cached = _usableCachedBlock(FileSystem.caseRoot(), self._regionNames())
        if cached is None:
            return False
        found = internalMeshesOf(meshOnlyCopy(cached))
        if set(found) != set(volumes.infos):
            logger.info('The cached block lacks a region; the cells are read.')
            return False
        volumes.fill(found)
        _volumeRead = None
        from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
        MeshDatasetProvider().replace(publishableMesh(vtkMesh))
        logger.info('Project open: the cells come from the cached result read.')
        return True

    async def _meshFromCacheOrInvalidate(self):
        """``(vtkMesh or None, keepCache)``.  When the mesh on disk is the one the time cache
        was read against, nothing is invalidated and the Setup mesh is built from the cached
        block (None when no usable block: the reader then reads the mesh without a rescan).
        Otherwise the cache is emptied as before (a re-mesh, import, transform or refine)."""
        caseRoot = FileSystem.caseRoot()
        stamped = GLOBAL_TIME_CACHE.meshStampOf(caseRoot) if caseRoot is not None else None
        if stamped is None or stamped != meshStamp(caseRoot):
            from foamflow.services.results.results_service import ResultsService
            await ResultsService.instance().ainvalidate('mesh reloaded (vtk)', 'MESH')  # W1-B
            return None, False
        logger.info('The mesh on disk is unchanged since the cached read: the time cache is kept.')
        cached = _usableCachedBlock(caseRoot, self._regionNames())
        if cached is None:
            return None, True
        cancelVolumeRead()
        mesh, prepared = await vtk_run_in_thread(cachedMeshJob, cached, self._featuresNeededAtLoad())
        vtkMesh = build(mesh, prepared)
        if 'boundary' in vtkMesh:  # single region mesh
            vtkMesh = {'': vtkMesh}
        logger.info('Setup mesh from the cached result read (no reader pass).')
        return vtkMesh, True

    async def reloadZones(self) -> bool:
        """Refresh the mesh view and CoreDB cell zones after remesh zones were
        written, without rebuilding regions. Returns False (and changes nothing)
        when anything other than remesh-owned cell zones differs from CoreDB;
        the caller then needs a full mesh reload."""
        from foamflow.services.region import remesh_zone_sync
        self.progress.emit(self.tr("Loading Mesh..."))
        boundaries = self._loadBoundaries()
        async with OpenFOAMReader() as reader:
            await reader.setupReader()
        vtkMesh = await self._getVtkMesh()
        if not (RegionService.matches(vtkMesh) or remesh_zone_sync.zones_only_change(vtkMesh, boundaries)):
            return False
        from foamflow.services.results.results_service import ResultsService
        await ResultsService.instance().ainvalidate('remesh zones refreshed', 'MESH')
        oldMesh = self.buildMeshTopology()
        changed = remesh_zone_sync.sync_remesh_zones(vtkMesh)
        RegionService.updatePolyMeshData(boundaries)
        newMesh = self.buildMeshTopology()
        await EventBus().onMeshLoading.emit(oldMesh, newMesh)
        await self._updateMeshModel(vtkMesh)
        if changed:
            app.updateMesh()
        return True


# FA-A73-5. Mesh patch types FoamFlow has no GeometricalType for but handles by
# name (Boundary.build keeps or maps them); any other unknown type, such as
# cyclicSlip (cyclicSlipPolyPatch.H:58) or mergedCyclic
# (mergedCyclicPolyPatch.H:61), is kept as written in the mesh with a notice.
_NAMED_MESH_TYPES = ('mapped', 'mappedInternal', 'mappedExtrudedWall',
                     'filmWall', 'mappedFilmWall', 'filmSurface', 'mappedFilmSurface')


def isUnknownMeshType(meshType) -> bool:
    if not meshType or meshType in _NAMED_MESH_TYPES:
        return False
    try:
        GeometricalType(meshType)
    except ValueError:
        return True
    return False


# ------------------------------------------------- HO3 wave 3 lane W3B (G5 jump surfaces; module tail)
# A fan or porous-jump surface arrives as a coupled pair of patches with a ``jump`` relation (Q15:
# FoamMesh makes the pair; FoamFlow never splits the mesh). Once the pair is coupled from the relation,
# both sides take the Fan or Porous Jump type (base/boundary/handoff_jumps.py), before the regions are
# written, so the types are recorded as filled from the file like every relation's type. A
# non-conformal pair is left as it is and named in the hand-off notices.
_PolyMeshLoader_planDB_noW3B = PolyMeshLoader._planDB


def _PolyMeshLoader_planDB_W3B(self, vtkMesh, boundaries):
    regions, unchanged = _PolyMeshLoader_planDB_noW3B(self, vtkMesh, boundaries)
    handoff = getattr(self, '_handoff', None)
    if regions is None or handoff is None:
        return regions, unchanged
    try:
        from foamflow.base.boundary import handoff_jumps
        _typed, notices = handoff_jumps.applyJumpTypes(boundaries, handoff)
        if notices:
            if not isinstance(getattr(self, '_handoffNotices', None), list):
                self._handoffNotices = []
            self._handoffNotices.extend(notices)
    except Exception:  # noqa: BLE001 - the pairs stay Cyclic; the mesh loads
        logger.warning('jump surfaces not typed', exc_info=True)
    return regions, unchanged


_PolyMeshLoader_planDB_W3B.__wrapped__ = _PolyMeshLoader_planDB_noW3B
PolyMeshLoader._planDB = _PolyMeshLoader_planDB_W3B


# ------------------------------------------------- HO3 wave 4 lane W4B (removed items; module tail)
# A .foammesh re-import keeps the monitors, user-defined scalars and particle-tracking settings even when
# it removes a patch, cell zone or region: the re-import plan then resets only the entries that name a
# removed item, by its stable id, and lists them (mesh/foammesh_reimport.py W4B block). An ordinary load
# (no re-import plan) clears them as before.
_PolyMeshLoader_reimportPlan_noW4B = PolyMeshLoader._reimportPlan
_PolyMeshLoader_clearForNewMesh_noW4B = PolyMeshLoader._clearForNewMesh


def _PolyMeshLoader_reimportPlan_W4B(self, regions):
    plan = _PolyMeshLoader_reimportPlan_noW4B(self, regions)
    self._w4bReimportPlan = plan
    return plan


def _PolyMeshLoader_clearForNewMesh_W4B(self=None, keepReferences=False):
    if self is not None and getattr(self, '_w4bReimportPlan', None) is not None:
        keepReferences = True
    return _PolyMeshLoader_clearForNewMesh_noW4B(keepReferences=keepReferences)


_PolyMeshLoader_reimportPlan_W4B.__wrapped__ = _PolyMeshLoader_reimportPlan_noW4B
_PolyMeshLoader_clearForNewMesh_W4B.__wrapped__ = _PolyMeshLoader_clearForNewMesh_noW4B
PolyMeshLoader._reimportPlan = _PolyMeshLoader_reimportPlan_W4B
PolyMeshLoader._clearForNewMesh = _PolyMeshLoader_clearForNewMesh_W4B
# ------------------------------------------------- HO3 wave 4 lane W4A (rotor interface; module tail)
# The rotor interface of a .foammesh rotating part is coupled non-conformally whenever the file
# carries both sides (owner, 2026-12-06): a nonConformalCyclic pair FoamMesh made is recorded as filled
# from its relation, two ordinary sides become an Interface pair written as a non-conformal couple
# (base/boundary/handoff_rotor.py). Runs after the jump typing, before the regions are written.
_PolyMeshLoader_planDB_noW4A = PolyMeshLoader._planDB


def _PolyMeshLoader_planDB_W4A(self, vtkMesh, boundaries):
    regions, unchanged = _PolyMeshLoader_planDB_noW4A(self, vtkMesh, boundaries)
    handoff = getattr(self, '_handoff', None)
    if regions is None or handoff is None:
        return regions, unchanged
    try:
        from foamflow.base.boundary import handoff_rotor, handoff_setup
        from foamflow.openfoam.file_system import FileSystem
        setupHandoff = handoff_setup.setupHandoff(FileSystem.caseRoot())    # Q-F5: only from a .foammesh
        _typed, notices = handoff_rotor.applyRotorInterfaces(boundaries, setupHandoff)
        if notices:
            if not isinstance(getattr(self, '_handoffNotices', None), list):
                self._handoffNotices = []
            self._handoffNotices.extend(notices)
    except Exception:  # noqa: BLE001 - the sides stay as the file gave them; the mesh loads
        logger.warning('rotor interface not coupled', exc_info=True)
    return regions, unchanged


_PolyMeshLoader_planDB_W4A.__wrapped__ = _PolyMeshLoader_planDB_noW4A
PolyMeshLoader._planDB = _PolyMeshLoader_planDB_W4A


# FF-1114b (R11.14 A2.1), at the tail so no cited line moves (FF-H712): read once at open.
from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE, meshStamp  # noqa: E402


def meshOnlyCopy(mBlock):
    """The mesh of a reader output without its fields: every dataset a shallow copy with
    no point or cell arrays (the reader's arrays are shared, never changed), Lagrangian
    blocks left out.  What ``updateMeshOnly`` would have read, from a block already read."""
    out = vtkMultiBlockDataSet()
    j = 0
    for i in range(mBlock.GetNumberOfBlocks()):
        name = mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME()) if mBlock.HasMetaData(i) else None
        if name == 'lagrangian':
            continue
        ds = mBlock.GetBlock(i)
        if ds is None:
            copy = None
        elif ds.GetDataObjectType() == VTK_MULTIBLOCK_DATA_SET:
            copy = meshOnlyCopy(ds)
        else:
            copy = ds.NewInstance()
            copy.ShallowCopy(ds)
            copy.GetPointData().Initialize()
            copy.GetCellData().Initialize()
        out.SetBlock(j, copy)
        if name is not None:
            out.GetMetaData(j).Set(vtkCompositeDataSet.NAME(), name)
        j += 1
    return out


def cachedMeshJob(mBlock, withFeatures):
    """VTK worker job: the Setup mesh blocks from a cached time block, and their feature edges."""
    mesh = meshOnlyCopy(mBlock)
    return mesh, prepareMeshBlocks(mesh, withFeatures)


def _meshInTimeDirs(caseRoot, regions, layout) -> bool:
    bases = [Path(caseRoot)] + ([Path(caseRoot) / 'processor0'] if layout == 'decomposed' else [])
    for base in bases:
        for rname in regions:
            sub = f'{rname}/polyMesh' if rname else 'polyMesh'
            if any(p.is_dir() for p in base.glob(f'[0-9]*/{sub}')):
                return True
    return False


def _usableCachedBlock(caseRoot, regions):
    """The latest cached time block of the case when it holds the mesh the Setup view shows:
    read against the mesh on disk now, from the source the Setup read would use, and no
    time directory holds a mesh of its own (a moving mesh: time 0 differs).  Else None."""
    if caseRoot is None:
        return None
    stamped = GLOBAL_TIME_CACHE.meshStampOf(caseRoot)
    if stamped is None or stamped != meshStamp(caseRoot):
        return None
    source = OpenFOAMReader._defaultSource(caseRoot)
    cached = GLOBAL_TIME_CACHE.latestBlock(caseRoot, source)
    if cached is None:
        return None
    layout = 'decomposed' if source == DECOMPOSED else 'reconstructed'
    if _meshInTimeDirs(caseRoot, regions, layout):
        logger.info('A time directory holds a mesh: the Setup mesh is read at time 0.')
        return None
    return cached[1]


# FF-1115a (R11.14 A2.3), at the tail so no cited line moves (FF-H712): the Setup mesh reads of the open run in
# the data server when the window started it (services/data_server/README.md).  The window gets copies of the
# blocks; no VTK reader Update() and no boundary-file parse holds the window's GIL.  Without a started server
# (unit tests, headless tools) everything reads in the process as before.
def dataServerClient():
    from foamflow.services.data_server.client import DataServerClient
    return DataServerClient.active()


def _previewChecks(caseRoot, regions, layout):
    """The header checks of ``previewMeshJob`` (no faces, no points read): None when the boundary reader may
    draw this mesh, else the reason the reader load is used."""
    cells = 0
    for rname in regions:
        counts = read_counts(caseRoot, rname or None, layout=layout)
        if isinstance(counts, Unsupported):
            return f'unsupported: {counts.reason}'
        if counts.cells is None:
            return 'no cell count in the owner header'
        cells += counts.cells
    if cells < PREVIEW_MIN_CELLS:
        return f'{cells} cells'
    for rname in regions:
        if any(zoneCount(d) != 0 for d in _meshDirs(caseRoot, rname, layout)):
            return f'cell zones in region "{rname}"'
    return None


async def previewMeshInServer(caseRoot, regions, layout, withFeatures):
    """``previewMeshJob`` with the boundary files parsed in the data server: same answer shape."""
    from foamflow.services.data_server.client import DataServerError
    reason = await asyncio.to_thread(_previewChecks, caseRoot, regions, layout)
    if reason is not None:
        return None, reason
    client = dataServerClient()
    try:
        surfaces, inTimeDirs = await client.readBoundary(caseRoot, regions, layout)
    except DataServerError as error:
        return None, str(error)
    if inTimeDirs:
        return None, 'a time directory holds a mesh'
    patches = {}
    for rname in regions:
        region = surfaces.get(rname, {})
        edges = {}
        if withFeatures:
            edges = await vtk_run_in_thread(lambda r=region: {n: featureEdgesOf(s) for n, s in r.items()})
        patches[rname] = {name: (surface, edges.get(name)) for name, surface in region.items()}
    return patches, None


def _warningSummary(lines) -> str:
    more = len(lines) - 1
    return lines[-1][:240] + (f' (and {more} more)' if more > 0 else '')


async def _PolyMeshLoader_getVtkMeshFromServer(self, refresh, withFeatures):
    """``_getVtkMesh`` with the mesh-only read in the data server (``updateMeshOnly`` there)."""
    client = dataServerClient()
    caseRoot = FileSystem.caseRoot()
    source = OpenFOAMReader._defaultSource(caseRoot)
    if refresh:
        # as OpenFOAMReader.refresh: "the disk changed", no cached block may be served afterwards
        from foamflow.services.results.results_service import notify_invalidate
        notify_invalidate('reader refresh')

    def onProgress(_rid, _phase, fraction, _elapsed, _cpu):
        self.progress.emit(self.tr('Loading Mesh : ') + str(int(100 * fraction)) + '%')

    client.addProgressListener(onProgress)
    try:
        output, warnings = await client.readMesh(caseRoot, FileSystem.foamFilePath(), source, refresh=refresh)
    finally:
        client.removeProgressListener(onProgress)
    if warnings:
        OpenFOAMReader().readerError.emit(_warningSummary(warnings))
    prepared = await vtk_run_in_thread(prepareMeshBlocks, output, withFeatures)
    vtkMesh = build(output, prepared)
    if 'boundary' in vtkMesh:  # single region mesh
        vtkMesh = {'': vtkMesh}
    return vtkMesh


PolyMeshLoader._getVtkMeshFromServer = _PolyMeshLoader_getVtkMeshFromServer

_VolumeRead_read_inProcess = VolumeRead.read


async def _VolumeRead_read_server(self, onDone=None):
    """``VolumeRead.read`` with the cells read in the data server.  Cancelling it is a soft cancel: the read
    finishes there and its answer is dropped."""
    client = dataServerClient()
    if client is None:
        return await _VolumeRead_read_inProcess(self, onDone)
    self.schedule()
    found = {}
    try:
        output, _warnings = await client.readMesh(self._caseRoot, self._foamFile, self._source, internalOnly=True)
        found = internalMeshesOf(output)
    except asyncio.CancelledError:
        self.abandon()
        raise
    except Exception:
        logger.warning('The internal mesh was not read after the load.', exc_info=True)
        found = {}
    self.fill(found)
    if found and onDone is not None:
        onDone()


_VolumeRead_read_server.__wrapped__ = _VolumeRead_read_inProcess
VolumeRead.read = _VolumeRead_read_server


# FF-1116o (R11.14 A2 server switch, lane a23x), at the tail so no cited line moves (FF-H712): with the data server
# running, the cells are never read in the window.  ``DeferredVolumeInfo.dataSet`` asked for before the server's
# cell read has landed used to read them on the calling (GUI) thread (``readNow``: 9-13 s at 3.8 M cells, the GIL
# held throughout).  Now the infos of a server-mode load carry no ``readNow``: ``dataSet`` answers None until the
# read lands, ``await dataSetAsync()`` waits on the server, and a synchronous consumer that needs the cells asks
# ``cellsStillReading`` and tells the user to try again (``CellsStillReading``).  Local mode
# (FOAMFLOW_DATA_SERVER=0, tests, headless tools) keeps the window fallback as before.
class CellsStillReading(RuntimeError):
    """The cells are being read in the data server; the window does not read them itself."""


_VolumeRead_init_inProcess = VolumeRead.__init__


def _VolumeRead_init(self, caseRoot, foamFile, source, regions):
    _VolumeRead_init_inProcess(self, caseRoot, foamFile, source, regions)
    if dataServerClient() is not None:
        self.infos = {rname: DeferredVolumeInfo(None) for rname in regions}


_VolumeRead_readNow_inProcess = VolumeRead.readNow


def _VolumeRead_readNow(self, rname):
    if dataServerClient() is not None:
        raise CellsStillReading(f'The cells of region "{rname or "(default)"}" are still being read by the data '
                                f'server; the window does not read them itself.')
    return _VolumeRead_readNow_inProcess(self, rname)


_VolumeRead_init.__wrapped__ = _VolumeRead_init_inProcess
_VolumeRead_readNow.__wrapped__ = _VolumeRead_readNow_inProcess
VolumeRead.__init__ = _VolumeRead_init
VolumeRead.readNow = _VolumeRead_readNow


def cellsStillReading(info) -> bool:
    """True when ``info`` (an internal-mesh actor info) has no cells yet because the data server is still
    reading them: a synchronous consumer must not read them in the window, it says "try again" instead."""
    return (dataServerClient() is not None and isinstance(info, DeferredVolumeInfo)
            and not info.isRead() and info.isReading())


# r1114-enf (R11.14 A2 step f, volume_ops.client.ENFORCE), at the tail so no cited line moves (FF-H712).
# With the data server and ENFORCE the time read the open makes crosses as its boundary only (time_cache):
# the Setup mesh then takes its patches from that block and its cells from the read the server holds
# (mesh/held_volume.py): every internal mesh is a HeldVolumeInfo (one holder of the region's VolumeRef) and
# every cell zone a HeldVolumeInfo whose surface is the zone.surface request.  No second read, no cells in
# the window.  Local mode and ENFORCE off take the paths above unchanged.
def heldReadOf(block):
    """The ``VolumeRef`` of the data-server read ``block`` is the boundary of (ENFORCE), or None."""
    if block is None:
        return None
    from foamflow.volume_ops import client
    if not client.ENFORCE or not client.serverActive():
        return None
    ref = client.refOf(block)
    if ref is None or not client.isRemote(ref) or internalMeshesOf(block):
        return None
    return ref


async def _heldRegionRefs(ref, regions) -> dict:
    """``{region: VolumeRef}``, one holder each, of the held read ``ref`` (no new read)."""
    from foamflow.volume_ops import client
    refs = {}
    value = (client._rehold.get(ref.key) or {}).get('value', float(ref.time))     # the time the read was kept at
    try:
        for rname in regions:
            refs[rname] = await client.holdTime(ref.case, value, rname, ref.source, ref.generation,
                                                timeName=ref.time)
    except BaseException:
        for got in refs.values():
            client.release(got)
        raise
    return refs


async def _heldVolumeMesh(loader, cached, ref):
    """The Setup ``vtkMesh`` of a boundary-only cached block whose cells the data server holds."""
    from foamflow.mesh.held_volume import HeldVolumeInfo
    mesh, prepared = await vtk_run_in_thread(cachedMeshJob, cached, loader._featuresNeededAtLoad())
    vtkMesh = build(mesh, prepared)
    if 'boundary' in vtkMesh:  # single region mesh
        vtkMesh = {'': vtkMesh}
    regions = [rname for rname, region in vtkMesh.items() if isinstance(region, dict)]
    refs = await _heldRegionRefs(ref, regions)
    db = coredb.CoreDB()
    for rname in regions:
        region = vtkMesh[rname]
        region['internalMesh'] = HeldVolumeInfo(refs[rname])
        cellZones = region.setdefault('zones', {}).setdefault('cellZones', {})
        try:
            names = [czname for _czid, czname in db.getCellZones(rname) if not CellZoneDB.isRegion(czname)]
        except Exception:       # noqa: BLE001 - region not in the DB (yet): no zones to show
            names = []
        for czname in names:
            if not isinstance(cellZones.get(czname), ActorInfo):
                cellZones[czname] = HeldVolumeInfo(refs[rname], zone=czname)
    return vtkMesh


_PolyMeshLoader_meshFromCache_noEnf = PolyMeshLoader._meshFromCacheOrInvalidate


async def _PolyMeshLoader_meshFromCache_enf(self):
    cached = _usableCachedBlock(FileSystem.caseRoot(), self._regionNames())  # None unless the mesh is unchanged
    ref = heldReadOf(cached)
    if ref is None:
        return await _PolyMeshLoader_meshFromCache_noEnf(self)
    logger.info('The mesh on disk is unchanged since the cached read: the time cache is kept.')
    cancelVolumeRead()
    vtkMesh = await _heldVolumeMesh(self, cached, ref)
    logger.info('Setup mesh: patches from the cached result read, cells held in the data server.')
    return vtkMesh, True


_PolyMeshLoader_cellsAfterBoundary_noEnf = PolyMeshLoader._cellsAfterBoundary


async def _PolyMeshLoader_cellsAfterBoundary_enf(self):
    global _volumeRead
    volumes, vtkMesh = _volumeRead, self._openMesh
    ref = None
    if volumes is not None and volumes.pending() and vtkMesh is not None:
        ref = heldReadOf(_usableCachedBlock(FileSystem.caseRoot(), self._regionNames()))
    if ref is None:
        return await _PolyMeshLoader_cellsAfterBoundary_noEnf(self)
    from foamflow.mesh.held_volume import releaseWithOwner
    self._openMesh = None
    refs = await _heldRegionRefs(ref, list(volumes.infos))
    for rname, info in volumes.infos.items():
        info.fill(refs[rname])
        releaseWithOwner(info, refs[rname])
    _volumeRead = None
    from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
    MeshDatasetProvider().replace(publishableMesh(vtkMesh))
    logger.info('Project open: the cells stay in the data server read (ENFORCE).')


_PolyMeshLoader_meshFromCache_enf.__wrapped__ = _PolyMeshLoader_meshFromCache_noEnf
_PolyMeshLoader_cellsAfterBoundary_enf.__wrapped__ = _PolyMeshLoader_cellsAfterBoundary_noEnf
PolyMeshLoader._meshFromCacheOrInvalidate = _PolyMeshLoader_meshFromCache_enf
PolyMeshLoader._cellsAfterBoundary = _PolyMeshLoader_cellsAfterBoundary_enf

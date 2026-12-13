#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
import shutil

from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from foamflow_core import utils
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME, Directory
from foamflow_core.openfoam.polymesh import isPolyMesh
from foamflow_core.run import RunUtility

from foamflow.coredb.project import Project
from foamflow.mesh.flument_to_foam_control import FLUENT_CONVERTER, FluentMeshConverter
from foamflow.openfoam.constant.region_properties import RegionProperties
from foamflow.openfoam.file_system import FileSystem, FileLoadingError


logger = logging.getLogger(__name__)


# MeshType and OPENFOAM_MESH_CONVERTERS live in the pure module foamflow/mesh/mesh_types.py (T6-B, 2026-11-21):
# the command layer builds the choices of mesh.import.convert from it without importing this module, whose
# Project import pulls PySide6.QtGui (tests/test_app_cmd_guard.py). Re-exported here for every caller.
from foamflow.mesh.mesh_types import MeshType, OPENFOAM_MESH_CONVERTERS  # noqa: E402,F401
#
#
#
#
#
#
#
#
#
#
#
#



class MeshManager(QObject):
    progress = Signal(str)

    def __init__(self):
        super().__init__()

        self._process = None

    async def importMeshFiles(self, srcPath):
        """Copy an OpenFOAM mesh into the case.

        Returns the HandoffCheck of FoamMesh's hand-off file
        (constant/foammesh_handoff.json): it is read here, before the copy,
        because its checksums describe the SOURCE files (the copy's boundary is
        rewritten later). An accepted file is copied into the case so that it
        survives save and reopen; without one the import is unchanged.
        """
        from foamflow.openfoam.polymesh import foammesh_handoff

        path = self._checkAndCorrectMeshFolderSelection(srcPath)
        check = await asyncio.to_thread(foammesh_handoff.checkSource, path)
        if check.accepted:
            regions = set(RegionProperties.loadRegions(path))
            if set(check.handoff.regionNames()) != regions:
                check.messages.append(
                    'The FoamMesh hand-off file lists other regions than the mesh '
                    f'({sorted(check.handoff.regionNames())} vs {sorted(regions)}). It is ignored and '
                    'the mesh is imported as an ordinary mesh.')
                check.handoff = None
        await self._copyMeshFrom(path)
        await self._preserveScriptDictionaries(path, check)
        if check.accepted:
            target = Project.instance().path / CASE_DIRECTORY_NAME / Directory.CONSTANT_DIRECTORY_NAME
            await asyncio.to_thread(shutil.copyfile, path / foammesh_handoff.HANDOFF_FILE_NAME,
                                    target / foammesh_handoff.HANDOFF_FILE_NAME)
        return check

    async def importPolyMeshes(self, polyMeshInfos):
        fluids = []
        solids = []

        for rname, path in polyMeshInfos:
            await asyncio.to_thread(
                shutil.copytree,
                path, FileSystem.constantPath(rname) / Directory.POLY_MESH_DIRECTORY_NAME, copy_function=shutil.copyfile)
            # if phase == Phase.SOLID:
            #     solids.append(rname)
            # else:
            #     fluids.append(rname)
            fluids.append(rname)

        RegionProperties().setRegions(fluids, solids).write()

    async def convertMesh(self, path, meshType):
        fileName = 'meshToConvert' + path.suffix
        await FileSystem.copyFileToCase(path, fileName)

        self._process = RunUtility(*OPENFOAM_MESH_CONVERTERS[meshType], fileName, cwd=FileSystem.caseRoot())
        await self._process.start()

        if await self._process.wait():
            await FileSystem.removeFile(fileName)
            raise RuntimeError(self.tr('File conversion failed.'))

        await FileSystem.removeFile(fileName)
        await asyncio.to_thread(self._recordImportProvenance, meshType)

    @staticmethod
    def _recordImportProvenance(meshType):
        """Note which converter made constant/polyMesh (remesh provenance).

        Never raises: a missing record only makes the mesh 'unknown' later.
        Gmsh files imported here are not FoamMesh-published, so the generator
        is recorded as unknown.
        """
        try:
            from foamflow.base.dynamic_mesh.mesh_provenance import write_foamflow_record
            from foamflow.services.dynamic_mesh.remesh.contracts import Generator
            from foamflow.services.dynamic_mesh.remesh.polymesh_io import read_polymesh

            caseRoot = FileSystem.caseRoot()
            mesh = read_polymesh(str(caseRoot))
            utility = OPENFOAM_MESH_CONVERTERS[meshType][0]
            write_foamflow_record(caseRoot, mesh, Generator.UNKNOWN, f'{utility} import')
        except Exception:
            logger.warning('Mesh provenance record not written.', exc_info=True)

    async def waitCellZonesInfo(self, path):
        fileName = 'meshToConvert' + path.suffix
        await FileSystem.copyFileToCase(path, fileName)

        self._process = FluentMeshConverter(fileName)

        return await self._process.waitCellZonesInfo()

    async def fulentCellZonesToRegions(self):
        return await self._process.cellZonesToRegions()

    def cancel(self):
        if self._process:
            self._process.cancel()

    @classmethod
    def convertUtility(cls, meshType):
        return OPENFOAM_MESH_CONVERTERS[meshType][0]

    @staticmethod
    async def _preserveScriptDictionaries(constantPath, check=None):
        # FF-0208: the source case's mesh scripts and the system/ dictionaries they read.
        if constantPath.name != Directory.CONSTANT_DIRECTORY_NAME:
            return
        from foamflow.mesh.case_script_preservation import preserveScriptDictionaries, skippedMessage
        result = await asyncio.to_thread(
            preserveScriptDictionaries, constantPath.parent, Project.instance().path / CASE_DIRECTORY_NAME)
        if check is not None and skippedMessage(result):
            check.messages.append(skippedMessage(result))

    async def _copyMeshFrom(self, source):
        await asyncio.to_thread(self._copyMeshFromInternal, source)

    def _copyMeshFromInternal(self, source):
        target = Project.instance().path / CASE_DIRECTORY_NAME / Directory.CONSTANT_DIRECTORY_NAME  # Constant Path for Live Case
        if target.exists():
            utils.rmtree(target)

        target.mkdir(exist_ok=True)

        regionPropFile = source / Directory.REGION_PROPERTIES_FILE_NAME
        if regionPropFile.is_file():
            shutil.copyfile(regionPropFile, target / Directory.REGION_PROPERTIES_FILE_NAME)
            regions = RegionProperties.loadRegions(source)
            for rname in regions:
                s = source / rname / Directory.POLY_MESH_DIRECTORY_NAME
                t = target / rname / Directory.POLY_MESH_DIRECTORY_NAME
                shutil.copytree(s, t, copy_function=shutil.copyfile)
        else:
            s = source / Directory.POLY_MESH_DIRECTORY_NAME
            t = target / Directory.POLY_MESH_DIRECTORY_NAME
            shutil.copytree(s, t, copy_function=shutil.copyfile)

    def _checkAndCorrectMeshFolderSelection(self, path: Path) -> Path:
        """Check if "path" has correct polyMesh

        Check if "path" has correct polyMesh
        "path" can point "polyMesh" or "constant" for single region mesh
        "path" should point "constant" for multi-region mesh

        Args:
            path: path for "constant" or "polyMesh"

        Returns:
            path for "constant" folder

        Raises:
            FileLoadingError: "path" does not have correct polyMesh
        """
        if isPolyMesh(path):
            return path.parent

        if isPolyMesh(path / 'polyMesh'):
            return path

        regionPropFile = path / Directory.REGION_PROPERTIES_FILE_NAME
        if not regionPropFile.is_file():
            if (path / Directory.CONSTANT_DIRECTORY_NAME).is_dir():
                raise FileLoadingError(
                    'PolyMesh not found. This looks like a case folder: select its "constant" folder.')
            raise FileLoadingError('PolyMesh not found. Select the "constant" folder (or a "polyMesh" folder).')

        regions = RegionProperties.loadRegions(path)
        for rname in regions:
            if not isPolyMesh(path / rname / 'polyMesh'):
                raise FileLoadingError('Corrupted Multi-Region PolyMesh')

        return path

    # HO3 G2 (appended so no cited line moves, FF-H712): a FoamMesh file (.foammesh). The file was
    # checked and its mesh unpacked into a staging folder outside the project
    # (foamflow.mesh.foammesh_import.stage); the staged constant/ holds the file's manifest as
    # foammesh_handoff.json, so the folder import copies mesh and manifest exactly as it copies a
    # FoamMesh folder export. The unchanged .foammesh is then kept in the case.
    async def importFoamMesh(self, staged):
        """Copy a staged .foammesh into the case. Returns the HandoffCheck, as importMeshFiles."""
        from foamflow.mesh import foammesh_import

        check = await self.importMeshFiles(staged.constantPath)
        caseRoot = Project.instance().path / CASE_DIRECTORY_NAME
        await asyncio.to_thread(foammesh_import.keepSource, staged.source, caseRoot)
        return check


# HO3 W3A (owner Q-F5, 2026-12-06; appended so no cited line moves, FF-H712): the set-up block is
# read ONLY from a .foammesh. After the copy the case's constant/ is marked as the .foammesh's
# (base/boundary/handoff_setup.py markSetupSource); the folder import replaces constant/ and so the
# mark goes with it. The mesh is loaded after this step, so the load sees the mark.
_importFoamMesh_noSetupMark = MeshManager.importFoamMesh


async def _importFoamMesh_markingSetup(self, staged):
    check = await _importFoamMesh_noSetupMark(self, staged)
    from foamflow.base.boundary import handoff_setup
    constant = Project.instance().path / CASE_DIRECTORY_NAME / Directory.CONSTANT_DIRECTORY_NAME
    await asyncio.to_thread(handoff_setup.markSetupSource, constant, getattr(staged.source, 'name', ''))
    return check


_importFoamMesh_markingSetup.__wrapped__ = _importFoamMesh_noSetupMark
MeshManager.importFoamMesh = _importFoamMesh_markingSetup


# R11.8 F1 (2026-12-13; appended so no cited line moves, FF-H712): a case folder is read as its constant
# folder, as mesh.import.* normalise it (commands.mesh.importing.case_constant_folder): one polyMesh or the
# regions of constant/regionProperties. A case whose constant/ holds no mesh keeps the refusal above.
_checkMeshFolder_constantOnly = MeshManager._checkAndCorrectMeshFolderSelection


def _checkMeshFolder_caseToo(self, path: Path) -> Path:
    from foamflow.commands.mesh import importing
    try:
        path = importing.case_constant_folder(path)
    except importing.ImportInputError:
        pass                                   # the constant-only check below gives its refusal
    return _checkMeshFolder_constantOnly(self, path)


_checkMeshFolder_caseToo.__wrapped__ = _checkMeshFolder_constantOnly
MeshManager._checkAndCorrectMeshFolderSelection = _checkMeshFolder_caseToo

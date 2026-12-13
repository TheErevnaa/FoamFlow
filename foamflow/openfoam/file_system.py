#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import shutil
from typing import Optional
from pathlib import Path
import re

import asyncio

from foamflow_core import utils
from foamflow_core.openfoam.constants import Directory, CASE_DIRECTORY_NAME, FOAM_FILE_NAME
from foamflow_core.openfoam.polymesh import isPolyMesh

from resources import resource


class FileLoadingError(Exception):
    pass


def clearDirectory(directory, filesToKeep, fileToKeep=None):
    for file in directory.glob('*'):
        if file.name not in filesToKeep and file.name != fileToKeep:
            remove(file)


def remove(file):
    if file.is_dir():
        utils.rmtree(file)
    else:
        file.unlink()


class FileSystem:
    CASE_DIRECTORY_NAME = CASE_DIRECTORY_NAME
    CONSTANT_DIRECTORY_NAME = Directory.CONSTANT_DIRECTORY_NAME
    SYSTEM_DIRECTORY_NAME = Directory.SYSTEM_DIRECTORY_NAME
    BOUNDARY_CONDITIONS_DIRECTORY_NAME = Directory.BOUNDARY_CONDITIONS_DIRECTORY_NAME
    _casePath = _NO_CASE = Path('.')  # sentinel: see hasCase() (FF-H650)
    _constantPath = Path('.') / Directory.CONSTANT_DIRECTORY_NAME
    _boundaryConditionsPath = Path('.') / Directory.BOUNDARY_CONDITIONS_DIRECTORY_NAME
    _systemPath = Path('.') / Directory.SYSTEM_DIRECTORY_NAME
    _postProcessingPath = Path('.') / Directory.POST_PROCESSING_DIRECTORY_NAME

    _caseFilesToKeep = [
        Directory.CONSTANT_DIRECTORY_NAME,
        Directory.SYSTEM_DIRECTORY_NAME,
        FOAM_FILE_NAME,
        # Directory.BOUNDARY_CONDITIONS_DIRECTORY_NAME
    ]
    _constantFilesToKeep = [Directory.POLY_MESH_DIRECTORY_NAME, Directory.REGION_PROPERTIES_FILE_NAME]

    @classmethod
    def createCase(cls, path):
        if path.exists():
            utils.rmtree(path)

        shutil.copytree(resource.file('openfoam/case'), path)

        cls.makeDir(path, Directory.BOUNDARY_CONDITIONS_DIRECTORY_NAME)
        cls.makeDir(path, Directory.CONSTANT_DIRECTORY_NAME)

    @classmethod
    def linkLivePolyMeshTo(cls, livePath, targetPath, regions, processorOnly = False):
        # To check folders is better than to get "NP" from the configuration
        # to avoid possible mismatch between number of folders and "NP" configuration in the future
        np = len(list(livePath.glob('processor[0-9]*')))
        processorFolders = [f'processor{i}' for i in range(0, np)]
        if not processorOnly:
            processorFolders.insert(0, '')  # Reconstructed folder

        for processor in processorFolders:
            liveConstant = livePath / processor / Directory.CONSTANT_DIRECTORY_NAME
            liveSystem   = livePath / processor / Directory.SYSTEM_DIRECTORY_NAME  # noqa: E221

            if not liveConstant.is_dir():
                continue

            batchConstant = targetPath / processor / Directory.CONSTANT_DIRECTORY_NAME
            batchSystem   = targetPath / processor / Directory.SYSTEM_DIRECTORY_NAME  # noqa: E221

            if len(regions) > 1:
                if processor == '':  # RegionProperties file is not copied for processor folders
                    source = liveConstant  / Directory.REGION_PROPERTIES_FILE_NAME  # noqa: E221
                    target = batchConstant / Directory.REGION_PROPERTIES_FILE_NAME
                    shutil.copyfile(source, target)

                for rname in regions:
                    target = liveConstant  / rname / Directory.POLY_MESH_DIRECTORY_NAME  # noqa: E221
                    source = batchConstant / rname / Directory.POLY_MESH_DIRECTORY_NAME
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.symlink_to(os.path.relpath(target, source.parent), target_is_directory=True)  # "walk_up" option for pathlib.Path.relative_to() is not available in python 3.9
                    if processor == '':  # decomposePar file should not be copied for processor folders
                        target = liveSystem  / rname / 'decomposeParDict'  # noqa: E221
                        source = batchSystem / rname / 'decomposeParDict'
                        source.parent.mkdir(parents=True, exist_ok=True)
                        source.symlink_to(os.path.relpath(target, source.parent), target_is_directory=False)  # "walk_up" option for pathlib.Path.relative_to() is not available in python 3.9
            else:
                target = liveConstant  / Directory.POLY_MESH_DIRECTORY_NAME  # noqa: E221
                source = batchConstant / Directory.POLY_MESH_DIRECTORY_NAME
                source.parent.mkdir(parents=True, exist_ok=True)
                source.symlink_to(os.path.relpath(target, source.parent), target_is_directory=True)  # "walk_up" option for pathlib.Path.relative_to() is not available in python 3.9
                if processor == '':  # decomposePar file should not be copied for processor folders
                    target = liveSystem  / 'decomposeParDict'  # noqa: E221
                    source = batchSystem / 'decomposeParDict'
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.symlink_to(os.path.relpath(target, source.parent), target_is_directory=False)  # "walk_up" option for pathlib.Path.relative_to() is not available in python 3.9

    @classmethod
    def createBatchCase(cls, livePath, path, regions):
        cls.createCase(path)

        cls.linkLivePolyMeshTo(livePath, path, regions)

        with open(path / FOAM_FILE_NAME, 'a'):
            pass

    @classmethod
    def initRegionDirs(cls, rname):
        cls.makeDir(cls._boundaryConditionsPath, rname)
        cls.makeDir(cls._constantPath, rname)
        cls.makeDir(cls._systemPath, rname)

    @classmethod
    def caseRoot(cls):
        return cls._casePath

    @classmethod
    def setCaseRoot(cls, path):
        cls._casePath = path
        cls._constantPath = cls._casePath / Directory.CONSTANT_DIRECTORY_NAME
        cls._boundaryConditionsPath = cls._casePath / Directory.BOUNDARY_CONDITIONS_DIRECTORY_NAME
        cls._systemPath = cls._casePath / Directory.SYSTEM_DIRECTORY_NAME
        cls._postProcessingPath = cls._casePath / Directory.POST_PROCESSING_DIRECTORY_NAME
        _invalidateOnRootSwitch(cls._casePath)   # W1-B: case switch -> LAYOUT

    @classmethod
    def constantPath(cls, rname=''):
        return cls._constantPath / rname

    @classmethod
    def boundaryConditionsPath(cls, rname=''):
        return cls._boundaryConditionsPath / rname

    @classmethod
    def systemPath(cls, rname=''):
        return cls._systemPath / rname

    @classmethod
    def latestTime(cls, parent: Optional[Path] = None) -> str:
        times = cls.times(parent)
        if len(times) == 0:
            return '0'
        return times[-1]

    @classmethod
    def times(cls, parent: Optional[Path] = None) -> list[str]:
        if parent is None and cls.hasCase():   # W1-B: a results lister -> the one ResultsContext
            return _contextTimes(cls)
        if parent is None:
            parent = cls.processorPath(0)
            if parent is None:
                parent = cls._casePath
        times = []
        for f in parent.iterdir():
            if not f.is_dir():
                continue
            if re.fullmatch(r'^[-+]?[0-9]*\.?[0-9]+([eE][-+]?[0-9]+)?$', f.name):
                times.append(f.name)

        return sorted(times, key=lambda x: float(x))

    @classmethod
    def polyMeshPath(cls, rname=''):
        return cls.constantPath(rname) / Directory.POLY_MESH_DIRECTORY_NAME

    @classmethod
    def boundaryFilePath(cls, rname):
        return cls.polyMeshPath(rname) / 'boundary'

    @classmethod
    def cellZonesFilePath(cls, rname):
        return cls.polyMeshPath(rname) / 'cellZones'

    @classmethod
    def postProcessingPath(cls, rname=''):
        return cls._postProcessingPath / rname

    @classmethod
    def foamFilePath(cls):
        return cls._casePath / FOAM_FILE_NAME

    @classmethod
    def processorPath(cls, no):
        path = (cls._casePath / f'processor{no}')

        return path if path.is_dir() else None

    @classmethod
    def makeDir(cls, parent: Path, directory) -> Path:
        path = parent / directory
        path.mkdir(parents=True, exist_ok=True)
        return path

    @classmethod
    def hasPolyMesh(cls):
        return (isPolyMesh(cls.polyMeshPath())
                or cls.constantPath().joinpath(Directory.REGION_PROPERTIES_FILE_NAME).is_file())

    @classmethod
    def processorFolders(cls, parent: Optional[Path] = None):
        base = parent if parent is not None else cls._casePath
        return list(base.glob('processor[0-9]*'))

    @classmethod
    def numberOfProcessorFolders(cls):
        return len(cls.processorFolders())

    @classmethod
    def hasCalculationResults(cls):
        return cls._postProcessingPath.exists()

    @classmethod
    async def copyFileToCase(cls, file, name):
        await asyncio.to_thread(shutil.copyfile, file, cls._casePath / name)

    @classmethod
    async def removeFile(cls, file):
        path = cls._casePath / file
        path.unlink()

    # T3-09: case-root files that hold settings the configuration does not:
    # the custom boundary-condition sidecar (CustomBCModel.STORE_FILENAME).
    _SAVE_AS_CASE_FILES = ('custom_boundary_conditions.json',)

    @classmethod
    def saveAs(cls, sourcePath, projectPath, regions):
        """Copy the case of *sourcePath* (mesh, decomposition, preserved mesh
        scripts, settings sidecars; no results) into *projectPath*.

        T3-01: a target inside or equal to the source is refused. A1-07: a
        failed copy removes what it created, so the same name can be used again.
        """
        sourcePath, projectPath = Path(sourcePath), Path(projectPath)
        if projectPath.resolve() == sourcePath.resolve() or sourcePath.resolve() in projectPath.resolve().parents:
            raise ValueError(f'{projectPath} is inside the project being saved ({sourcePath}).')
        targetExisted = projectPath.exists()
        targetCaseRoot = projectPath / CASE_DIRECTORY_NAME
        try:
            cls._copyCaseForSaveAs(sourcePath, projectPath, regions)
        except Exception:
            # Only what this call created: the case folder, and the project
            # folder when it did not exist before and is empty now.
            if targetCaseRoot.is_dir() and not targetCaseRoot.is_symlink():
                shutil.rmtree(targetCaseRoot, ignore_errors=True)
            if not targetExisted and projectPath.is_dir() and not any(projectPath.iterdir()):
                projectPath.rmdir()
            raise

    @classmethod
    def _copyCaseForSaveAs(cls, sourcePath, projectPath, regions):
        def copyDirectory(srcPath, destPath, directory):
            shutil.copytree(srcPath / directory, destPath / directory, copy_function=shutil.copyfile)

        def copyFile(srcPath, destPath, file):
            shutil.copyfile(srcPath / file, destPath / file)

        sourceCaseRoot = sourcePath / CASE_DIRECTORY_NAME
        sourceConstantPath = sourceCaseRoot / Directory.CONSTANT_DIRECTORY_NAME
        sourceSystemPath = sourceCaseRoot / Directory.SYSTEM_DIRECTORY_NAME

        targetCaseRoot = projectPath / CASE_DIRECTORY_NAME
        targetConstantPath = targetCaseRoot / Directory.CONSTANT_DIRECTORY_NAME
        targetSystemPath = targetCaseRoot / Directory.SYSTEM_DIRECTORY_NAME

        cls.createCase(targetCaseRoot)
        if sourceConstantPath.is_dir():
            processorFolders = cls.processorFolders(sourceCaseRoot)   # FF-0911: the source's, not the open case's

            if len(regions) > 1:
                copyFile(sourceConstantPath, targetConstantPath, Directory.REGION_PROPERTIES_FILE_NAME)

                for rname in regions:
                    copyDirectory(sourceConstantPath, targetConstantPath, rname)
                    if len(processorFolders):
                        copyFile(sourceSystemPath / rname, cls.makeDir(targetSystemPath, rname), 'decomposeParDict')

                    for processorPath in processorFolders:
                        destProcessorPath = cls.makeDir(targetCaseRoot, processorPath.name)
                        copyDirectory(processorPath / Directory.CONSTANT_DIRECTORY_NAME,
                                      cls.makeDir(destProcessorPath, Directory.CONSTANT_DIRECTORY_NAME),
                                      rname)
            elif isPolyMesh(sourceConstantPath / Directory.POLY_MESH_DIRECTORY_NAME):   # A1-07: no mesh yet
                copyDirectory(sourceConstantPath, targetConstantPath, Directory.POLY_MESH_DIRECTORY_NAME)
                for processorPath in processorFolders:
                    destProcessorPath = cls.makeDir(targetCaseRoot, processorPath.name)
                    copyDirectory(processorPath / Directory.CONSTANT_DIRECTORY_NAME,
                                  cls.makeDir(destProcessorPath, Directory.CONSTANT_DIRECTORY_NAME),
                                  Directory.POLY_MESH_DIRECTORY_NAME)

            if len(processorFolders):
                copyFile(sourceSystemPath, targetCaseRoot / Directory.SYSTEM_DIRECTORY_NAME, 'decomposeParDict')

            with open(targetCaseRoot / FOAM_FILE_NAME, 'a'):
                pass

            # FF-0208: the imported case's mesh scripts and the dictionaries they read.
            from foamflow.mesh.case_script_preservation import carryPreservedFiles
            carryPreservedFiles(sourceCaseRoot, targetCaseRoot)

        for name in cls._SAVE_AS_CASE_FILES:   # T3-09
            if (sourceCaseRoot / name).is_file(): copyFile(sourceCaseRoot, targetCaseRoot, name)
        _carryAttachments(sourcePath, projectPath)   # AJ AT P1-03: project copies of external data files

    @classmethod
    def deleteCalculationResults(cls, time: str = None):
        folders = [cls._postProcessingPath]
        for parent in [cls._casePath, *cls.processorFolders()]:
            times = [t for t in cls.times(parent=parent) if t != time]
            folders.extend([parent/t for t in times])
        for path in folders:
            utils.rmtree(path)
        _invalidateResults('calculation results deleted')

    @classmethod
    def deleteMesh(cls):
        utils.rmtree(cls.polyMeshPath())
        _invalidateResults('mesh deleted', 'MESH')

    @classmethod
    def steadyHistoryRoot(cls) -> Path:
        """Folder that keeps steady histories moved aside by latestTimeToZero (T3-06).

        It sits in the project folder, next to the case, so nothing in it is
        read as a time or a result of the case.
        """
        return cls._casePath.resolve().parent / 'history'

    @classmethod
    def _newSteadyHistoryPath(cls) -> Path:
        from datetime import datetime

        root = cls.steadyHistoryRoot()
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        path = root / f'steady_{stamp}'
        n = 1
        while path.exists():
            n += 1
            path = root / f'steady_{stamp}_{n}'
        return path

    @classmethod
    def latestTimeToZero(cls) -> Optional[Path]:
        """Make the latest time the new time 0 and keep the steady history (T3-06).

        In the case folder and in every processor folder, the latest time
        becomes time 0. The other time folders (the old 0 included) and
        postProcessing are moved, not deleted, into
        <project>/history/steady_<date-time>/, keeping the processor layout.
        Nothing is deleted.

        Returns the history folder, or None when there was nothing to move.
        """
        caseRoot = cls._casePath.resolve()
        history = cls._newSteadyHistoryPath()
        if history.resolve() == caseRoot or caseRoot in history.resolve().parents:
            raise RuntimeError(f'The history folder {history} is inside the case {caseRoot}.')

        moved = False
        for parent in [cls._casePath, *cls.processorFolders()]:
            latestTime = cls.latestTime(parent)
            if latestTime == '0':
                continue

            latestPath = parent / latestTime
            if not latestPath.is_dir():
                continue

            target = history / parent.resolve().relative_to(caseRoot)
            target.mkdir(parents=True, exist_ok=True)

            # Every other time, the old 0 included, goes to the history first;
            # only then does the latest time take the name 0. Each step is a
            # move, so an error part-way leaves every folder somewhere intact.
            for t in cls.times(parent=parent):
                if t != latestTime:
                    shutil.move(str(parent / t), str(target / t))
            latestPath.rename(parent / '0')
            moved = True

        if cls._postProcessingPath.exists():
            history.mkdir(parents=True, exist_ok=True)
            shutil.move(str(cls._postProcessingPath), str(history / cls._postProcessingPath.name))
            moved = True

        _invalidateResults('steady history moved to ' + str(history))
        return history if moved else None

    @classmethod
    def addConstantFileToKeep(cls, fileName):
        cls._constantFilesToKeep.append(fileName)

    @classmethod
    def hasCase(cls) -> bool:
        """True once a case root has been set (FF-H650).

        caseRoot() is Path('.') until then, so comparing it to None never
        says "no case": the process working directory stands in for one.
        """
        return cls._casePath is not cls._NO_CASE


# --------------------------------------------------------------------------- #
# W1-B hooks (module level so FileSystem keeps its line numbers)
# --------------------------------------------------------------------------- #
_boundRoot: Optional[Path] = None


def _invalidateResults(reason: str, scope: str = 'ALL', onlyIfStarted: bool = False):
    """Results on disk changed under the reader (lazy import: the results
    service imports FileSystem).  ``onlyIfStarted``: skip when no
    ResultsService exists yet (nothing can be bound to the old root)."""
    try:
        from foamflow.services.results.results_service import ResultsService, notify_invalidate
    except ImportError:
        return
    if onlyIfStarted and ResultsService._instance is None:
        return
    notify_invalidate(reason, scope)


def _invalidateOnRootSwitch(root) -> None:
    """setCaseRoot to a DIFFERENT root (Case.load, case switch): LAYOUT.  The
    first root set in a process switches nothing."""
    global _boundRoot
    previous, _boundRoot = _boundRoot, Path(root)
    if previous is not None and previous != _boundRoot:
        _invalidateResults('case root switched', 'LAYOUT', onlyIfStarted=True)


def _contextTimes(fs) -> list[str]:
    """The parentless FileSystem.times(): the ResultsContext list (serial +
    processor0 merged).  An explicit parent stays the raw directory listing."""
    try:
        from foamflow.services.results.results_service import ResultsService
    except ImportError:
        return fs.times(fs.processorPath(0) or fs.caseRoot())
    return ResultsService.instance().context(fs.caseRoot()).times()


def _carryAttachments(sourcePath, projectPath) -> None:
    """AJ AT P1-03: Save As copies <project>/attachments, the project copies
    of the external data files, so the new project generates without the
    original source files."""
    from foamflow.openfoam.constant.external_attachments import STORE_DIRECTORY_NAME
    source = Path(sourcePath) / STORE_DIRECTORY_NAME
    if source.is_dir():
        shutil.copytree(source, Path(projectPath) / STORE_DIRECTORY_NAME, dirs_exist_ok=True)

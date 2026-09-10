#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from foamflow.app import app
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.project import Project
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.openfoam.system.topo_set_dict import TopoSetDict
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME
from foamflow_core.run import RunUtility
from foamflow_core.openfoam.dictionary.decomposePar_dict import DecomposeParDict

from foamflow.coredb import coredb
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam import parallel
from foamflow.openfoam.polymesh.polymesh_loader import PolyMeshLoader

logger = logging.getLogger(__name__)


class RedistributionTask(QObject):
    progress = Signal(str)

    def __init__(self, case_root: Path, regions=None):
        super().__init__()
        self._case_root = Path(case_root).resolve()
        self._regions = tuple(regions) if regions is not None else None
        self._caseName = ''
        self._latestTime = '0'
        self.reconstructed_times: tuple[str, ...] = ()
        self._backups: dict[Path, Path] = {}

    @staticmethod
    def _processor_folders(case_root: Path) -> list[Path]:
        return sorted(
            (path for path in case_root.iterdir()
             if path.is_dir() and path.name.startswith('processor')
             and path.name[len('processor'):].isdigit()),
            key=lambda path: int(path.name[len('processor'):]),
        ) if case_root.is_dir() else []

    @classmethod
    def _recover_interrupted_backup(cls, case_root: Path):
        """Restore a staged workspace left behind by an interrupted refresh."""
        backup_root = case_root / '.foamflow_parallel_backup'
        if not backup_root.is_dir():
            return
        logger.warning('Recovering interrupted parallel workspace backup: %s', backup_root)
        for folder in cls._processor_folders(case_root):
            shutil.rmtree(folder)
        for folder in sorted(backup_root.iterdir(), key=lambda path: path.name):
            suffix = folder.name[len('processor'):] if folder.name.startswith('processor') else ''
            if not folder.is_dir() or not suffix.isdigit():
                raise RuntimeError(f'Unexpected file in parallel backup: {folder}')
            folder.replace(case_root / folder.name)
        backup_root.rmdir()

    def _stage_processor_folders(self, case_root: Path):
        """Move derived processor data aside until the replacement is verified."""
        folders = self._processor_folders(case_root)
        if not folders:
            return
        backup_root = case_root / '.foamflow_parallel_backup'
        if backup_root.exists():
            raise RuntimeError(
                f'An uncommitted parallel backup already exists: {backup_root}. '
                'Restore or remove it before preparing a new workspace.'
            )
        backup_root.mkdir()
        for folder in folders:
            folder.replace(backup_root / folder.name)
        self._backups[case_root] = backup_root

    def rollback(self):
        """Restore the last verified processor workspace after any failure."""
        for case_root, backup_root in reversed(list(self._backups.items())):
            for folder in self._processor_folders(case_root):
                shutil.rmtree(folder)
            if backup_root.is_dir():
                for folder in sorted(backup_root.iterdir(), key=lambda path: path.name):
                    folder.replace(case_root / folder.name)
                backup_root.rmdir()
        self._backups.clear()

    def commit(self):
        """Discard staged processor backups after post-decomposition verification."""
        for backup_root in self._backups.values():
            if backup_root.exists():
                shutil.rmtree(backup_root)
        self._backups.clear()

    async def redistribute(self):
        """Transactionally refresh exactly the supplied case root."""
        from foamflow.services.existing_case_service import ExistingCaseService

        case_root = self._case_root
        if not case_root.is_dir():
            raise RuntimeError(f"Case root does not exist: {case_root}")
        regions = self._regions or ExistingCaseService._regions(case_root)
        num_cores = parallel.getNP()
        if num_cores <= 1:
            return
        self._recover_interrupted_backup(case_root)
        try:
            processors = self._processor_folders(case_root)
            processor_times = FileSystem.times(processors[0]) if processors else []
            result_times = []
            for value in processor_times:
                try:
                    if float(value) > 0:
                        result_times.append(value)
                except (TypeError, ValueError):
                    continue
            if result_times:
                self.reconstructed_times = tuple(sorted(result_times, key=float))
                self._latestTime = max(result_times, key=float)
                self.progress.emit(self.tr("Reconstructing valid processor results."))
                if len(regions) > 1:
                    args = ("-allRegions", "-latestTime", "-case", case_root)
                else:
                    region = regions[0] if regions else ""
                    args = (("-region", region) if region else ()) + (
                        "-latestTime", "-case", case_root)
                utility = RunUtility("reconstructPar", *args, cwd=case_root)
                utility.output.connect(self._reportTimeProgress)
                await utility.start()
                if await utility.wait() != 0:
                    raise RuntimeError(self.tr("Reconstruction failed; processor results were preserved."))

            self._stage_processor_folders(case_root)
            self.progress.emit(self.tr("Decomposing the case."))
            console = app.window.consoleView() if app.window is not None else None
            if app.window is not None:
                app.window.showConsoleDock()

            if len(regions) > 1:
                DecomposeParDict(case_root, "", num_cores).build().write()
            for region in regions:
                face_sets = []
                try:
                    cycling = BoundaryDB.cyclingBoundaries(region)
                except Exception:
                    cycling = []
                if cycling:
                    couple_sets = {f"{a}_{b}": (a, b) for a, b in cycling}
                    # TopoSetDict is rooted through FileSystem and is therefore
                    # only safe when this is the active root (the live case).
                    if FileSystem.caseRoot().resolve() == case_root:
                        TopoSetDict(region).setupCoupleSets(couple_sets).build().write()
                        topo_args = ("-region", region) if len(regions) > 1 else ()
                        utility = RunUtility("topoSet", *topo_args, cwd=case_root)
                        if console is not None:
                            utility.output.connect(console.append)
                            utility.errorOutput.connect(console.append)
                        await utility.start()
                        if await utility.wait() != 0:
                            raise RuntimeError(self.tr("topoSet failed before decomposition."))
                        face_sets = list(couple_sets)
                DecomposeParDict(case_root, region, num_cores, face_sets).build().write()

            if len(regions) > 1:
                args = ("-allRegions", "-time", "0:", "-case", case_root)
            else:
                region = regions[0] if regions else ""
                args = (("-region", region) if region else ()) + (
                    "-time", "0:", "-case", case_root)
            utility = RunUtility("decomposePar", *args, cwd=case_root)
            if console is not None:
                utility.output.connect(console.append)
                utility.errorOutput.connect(console.append)
            await utility.start()
            if await utility.wait() != 0:
                raise RuntimeError(self.tr("Decomposition failed."))
            self.progress.emit(self.tr("Decomposition done."))
        except Exception:
            logger.exception("Per-case parallel refresh failed for %s", case_root)
            self.rollback()
            raise

    def _reportTimeProgress(self, msg):
        if msg.startswith('Time = '):
            self.progress.emit(self.tr(f'Reconstructing the case. {self._caseName} ({msg.strip()}/{self._latestTime})'))

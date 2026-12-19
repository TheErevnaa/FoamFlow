#!/usr/bin/env python
# -*- coding: utf-8 -*-

import json; from foamflow.openfoam.generation_report import writer_fault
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

    BACKUP_NAME = '.foamflow_parallel_backup'
    MANIFEST_NAME = 'manifest.json'
    _SKIPPED_TIME_ENTRIES = frozenset({'uniform', 'polyMesh', 'fvMesh', 'lagrangian'})

    @staticmethod
    def _is_time_name(name: str) -> bool:
        try:
            float(name)
        except ValueError:
            return False
        return True

    @classmethod
    def _field_files(cls, time_dir: Path) -> set[str]:
        """Field files of one time directory: its own files and those of its region folders."""
        found = set()
        for entry in time_dir.iterdir():
            if entry.is_file():
                found.add(entry.name)
            elif entry.is_dir() and entry.name not in cls._SKIPPED_TIME_ENTRIES:
                found.update(f'{entry.name}/{child.name}' for child in entry.iterdir() if child.is_file())
        return found

    @classmethod
    def _times_missing_from_serial(cls, case_root: Path, processor_folders) -> list[str]:
        """Processor times (or fields of them) that the serial case does not hold.

        Deleting a processor folder is safe only when every time it holds, with
        every field, is also present in the serial case root.
        """
        serial = {}
        for entry in case_root.iterdir():
            if entry.is_dir() and cls._is_time_name(entry.name):
                serial.setdefault(float(entry.name), entry)
        missing = []
        for folder in processor_folders:
            if not folder.is_dir():
                continue
            for entry in folder.iterdir():
                if not entry.is_dir() or not cls._is_time_name(entry.name):
                    continue
                serial_dir = serial.get(float(entry.name))
                if serial_dir is None:
                    missing.append(f'{folder.name}/{entry.name}')
                    continue
                lost = cls._field_files(entry) - cls._field_files(serial_dir)
                missing.extend(f'{folder.name}/{entry.name}/{name}' for name in sorted(lost))
        return missing

    @classmethod
    def _restore_backup(cls, case_root: Path, backup_root: Path):
        """Put the backed-up processor folders back.

        A live processor folder is deleted only when it is a replacement: its
        name is in the backup (the original was moved there) or, when the
        manifest lists the original folders, it was not one of them. A live
        folder that was never backed up is left alone.
        """
        if not backup_root.is_dir():
            return
        manifest_path = backup_root / cls.MANIFEST_NAME
        original = None
        if manifest_path.is_file():
            try:
                original = set(json.loads(manifest_path.read_text(encoding='utf-8')))
            except (OSError, ValueError, TypeError):
                logger.warning('Unreadable parallel backup manifest: %s', manifest_path, exc_info=True)
        backed_up = []
        for folder in sorted(backup_root.iterdir(), key=lambda path: path.name):
            if folder.name == cls.MANIFEST_NAME:
                continue
            suffix = folder.name[len('processor'):] if folder.name.startswith('processor') else ''
            if not folder.is_dir() or not suffix.isdigit():
                raise RuntimeError(f'Unexpected file in parallel backup: {folder}')
            backed_up.append(folder)
        backed_up_names = {folder.name for folder in backed_up}
        for folder in cls._processor_folders(case_root):
            replacement = folder.name in backed_up_names or (
                original is not None and folder.name not in original)
            if replacement:
                shutil.rmtree(folder)
            else:
                logger.warning('Keeping processor folder that was never backed up: %s', folder)
        for folder in backed_up:
            folder.replace(case_root / folder.name)
        if manifest_path.is_file():
            manifest_path.unlink()
        backup_root.rmdir()

    @classmethod
    def _recover_interrupted_backup(cls, case_root: Path):
        """Restore a staged workspace left behind by an interrupted refresh."""
        backup_root = case_root / cls.BACKUP_NAME
        if not backup_root.is_dir():
            return
        logger.warning('Recovering interrupted parallel workspace backup: %s', backup_root)
        cls._restore_backup(case_root, backup_root)

    def _stage_processor_folders(self, case_root: Path):
        """Move derived processor data aside until the replacement is verified."""
        # R11.20 F3: an empty manifest is staged too, so a failed first apply (no processor folders before it)
        # removes the processor0..N it created instead of leaving them behind (test_31, test_4 on 2026-12-17).
        folders = self._processor_folders(case_root)
        backup_root = case_root / self.BACKUP_NAME
        if backup_root.exists():
            raise RuntimeError(
                f'An uncommitted parallel backup already exists: {backup_root}. '
                'Restore or remove it before preparing a new workspace.'
            )
        backup_root.mkdir()
        # The manifest is written before anything moves, so a recovery after an
        # interruption knows which live folders are originals.
        (backup_root / self.MANIFEST_NAME).write_text(
            json.dumps([folder.name for folder in folders]), encoding='utf-8')
        self._backups[case_root] = backup_root
        for folder in folders:
            folder.replace(backup_root / folder.name)

    def rollback(self):
        """Restore the last verified processor workspace after any failure."""
        for case_root, backup_root in reversed(list(self._backups.items())):
            self._restore_backup(case_root, backup_root)
        self._backups.clear()

    def commit(self):
        """Discard staged processor backups after post-decomposition verification.

        Refuses, keeping every backup, when a backed-up processor folder holds a
        time or field that the serial case does not.
        """
        for case_root, backup_root in self._backups.items():
            if not backup_root.is_dir():
                continue
            folders = [folder for folder in backup_root.iterdir() if folder.name != self.MANIFEST_NAME]
            missing = self._times_missing_from_serial(case_root, folders)
            if missing:
                raise RuntimeError(
                    self.tr('The previous processor results were kept because the serial case '
                            'does not hold them: ') + ', '.join(missing[:10]))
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
                # Every result time is reconstructed: the processor folders are
                # replaced below, so a time left only there would be lost.
                if len(regions) > 1:
                    args = ("-allRegions", "-case", case_root)
                else:
                    region = regions[0] if regions else ""
                    args = (("-region", region) if region else ()) + ("-case", case_root)
                utility = RunUtility("reconstructPar", *args, cwd=case_root)
                utility.output.connect(self._reportTimeProgress)
                await utility.start()
                if await utility.wait() != 0:
                    raise RuntimeError(self.tr("Reconstruction failed; processor results were preserved."))
                missing = self._times_missing_from_serial(case_root, processors)
                if missing:
                    raise RuntimeError(
                        self.tr("Reconstruction is incomplete; processor results were preserved. Missing: ")
                        + ', '.join(missing[:10]))

            self._stage_processor_folders(case_root)
            self.progress.emit(self.tr("Decomposing the case."))
            console = app.window.consoleView() if app.window is not None else None
            if app.window is not None:
                app.window.showConsoleDock()

            # R11.20 F2 (D-LIBCLOUD on disk): a controlDict written before the fix may still load the v13 cloud
            # library at case level; decomposePar would load it and abort on the carrier source.
            from foamflow.openfoam.system.function_object_libraries import fixCaseLevelCloudLibrariesOnDisk
            if fixCaseLevelCloudLibrariesOnDisk(case_root):
                logger.info("moved the cloud libraries of %s/system/controlDict into their function objects", case_root)
            decomposition = _withLoadBalancer(parallel.decomposeParDictArguments(), case_root)  # FF-1117k
            if len(regions) > 1:
                DecomposeParDict(case_root, "", num_cores, **decomposition).build().write()
            region_face_sets = {}
            for region in regions:
                face_sets = []
                try:
                    cycling = BoundaryDB.cyclingBoundaries(region)
                except Exception as exc:
                    writer_fault('redistribution_task.redistribute', exc); cycling = []
                if cycling:
                    couple_sets = {f"{a}_{b}": (a, b) for a, b in cycling}
                    # TopoSetDict is rooted through FileSystem and is therefore
                    # only safe when this is the active root (the live case).
                    if FileSystem.caseRoot().resolve() == case_root:
                        TopoSetDict(region).setupCoupleSets(couple_sets).build().write()
                        topo_args = ("-region", region) if region else ()   # FA-RW2-6: a named single region too
                        utility = RunUtility("topoSet", *topo_args, cwd=case_root)
                        if console is not None:
                            utility.output.connect(console.append)
                            utility.errorOutput.connect(console.append)
                        await utility.start()
                        if await utility.wait() != 0:
                            raise RuntimeError(self.tr("topoSet failed before decomposition."))
                        face_sets = list(couple_sets)
                DecomposeParDict(case_root, region, num_cores, face_sets, **decomposition).build().write()
                region_face_sets[region] = face_sets

            # FA-RW2-6: decomposePar reads only system/decomposeParDict
            # (decompositionMethod.C:242-255, decomposePar.C:384-385), never
            # system/<region>/decomposeParDict.  A region with couple
            # constraints is therefore decomposed on its own (-region), with
            # its constraints in system/decomposeParDict for that run.
            runs = []   # (system/decomposeParDict face sets, decomposePar args)
            if len(regions) > 1 and not any(region_face_sets.values()):
                runs.append(([], ("-allRegions", "-time", "0:", "-case", case_root)))
            elif len(regions) > 1:
                runs.extend((region_face_sets[region], ("-region", region, "-time", "0:", "-case", case_root))
                            for region in regions)
            else:
                region = regions[0] if regions else ""
                runs.append((region_face_sets.get(region, []), (("-region", region) if region else ()) + (
                    "-time", "0:", "-case", case_root)))
            for face_sets, args in runs:
                DecomposeParDict(case_root, "", num_cores, face_sets, **decomposition).build().write()
                utility = RunUtility("decomposePar", *args, *_constantFieldsOption(case_root), cwd=case_root)  # FF-1117j
                if console is not None:
                    utility.output.connect(console.append)
                    utility.errorOutput.connect(console.append)
                await utility.start()
                if await utility.wait() != 0:
                    raise RuntimeError(self.tr("Decomposition failed."))
            if len(regions) > 1 and any(region_face_sets.values()):
                DecomposeParDict(case_root, "", num_cores, **decomposition).build().write()
            await self._decomposeMeshSequence(   # D-M2MPAR; D-M2MDEC: the base run's face sets, put back after
                case_root, console, num_cores, decomposition,
                [] if len(regions) > 1 else region_face_sets.get(regions[0] if regions else "", []))
            self.progress.emit(self.tr("Decomposition done."))
        except Exception:
            logger.exception("Per-case parallel refresh failed for %s", case_root)
            self.rollback()
            raise
        finally:
            # W1-B: processor*/ and reconstructed times were rewritten (or
            # rolled back) -- the results layout changed either way.
            from foamflow.services.results.results_service import notify_invalidate
            notify_invalidate('case redistributed', 'LAYOUT')

    async def _decomposeMeshSequence(self, case_root: Path, console, num_cores: int = 0,
                                     decomposition: dict = None, face_sets=()):
        """D-M2MPAR (R11.19 r1119-d): decompose every mesh of constant/meshes/<t>/[<region>/]polyMesh, as the v13
        tutorials do for a parallel meshToMesh run (incompressibleFluid/movingCone/Allrun-parallel,
        multiRegion/CHT/engine2Valve2D/Allrun: `decomposePar -mesh <t> [-region <region>]` after the base mesh).
        The topoChanger reads each one at its time from processorN/constant/meshes/<t> (parallel_workspace.
        mesh_sequence_locations). It uses the case's own system/decomposeParDict, the only one decomposePar reads
        (decompositionMethod.C:242-255; the tutorial links system/meshes/<t>/decomposeParDict there, whose
        numberOfSubdomains would not match the chosen cores), and only the geometry (-noFields): the fields at a
        mesh time are mapped by the solver, a mesh folder holds none.

        D-M2MDEC (R11.19 r1119-g): when the base run kept coupled patches on one processor, system/
        decomposeParDict holds singleProcessorFaceSets naming faceSets that topoSet wrote only into
        constant/polyMesh/sets. `decomposePar -mesh <t>` reads that dict for the mesh at constant/meshes/<t>,
        which has no sets, and stopped 'Cannot find directory "meshes/<t>/polyMesh/sets"' (engine2Valve2D,
        nonConformalCyclic couples, 6 cores). Each mesh of the sequence is therefore decomposed with the same
        method, cores and constraints but without the face sets -- the plain dict the v13 tutorials use for
        `decomposePar -mesh` -- and the base run's dict is written back afterwards."""
        from foamflow.openfoam.parallel_workspace import mesh_sequence_locations
        locations = mesh_sequence_locations(case_root)
        plain = bool(locations and face_sets and num_cores)
        if plain:
            DecomposeParDict(case_root, "", num_cores, **(decomposition or {})).build().write()
        try:
            await self._decomposeMeshes(case_root, console, locations)
        finally:
            if plain:
                DecomposeParDict(case_root, "", num_cores, list(face_sets), **(decomposition or {})).build().write()

    async def _decomposeMeshes(self, case_root: Path, console, locations):
        for name, region, _location in locations:
            self.progress.emit(self.tr("Decomposing mesh ") + f"meshes/{name}" + (f"/{region}" if region else ""))
            args = ("-mesh", name) + (("-region", region) if region else ()) + ("-noFields", "-case", case_root)
            utility = RunUtility("decomposePar", *args, cwd=case_root)
            if console is not None:
                utility.output.connect(console.append)
                utility.errorOutput.connect(console.append)
            await utility.start()
            if await utility.wait() != 0:
                raise RuntimeError(self.tr("Decomposition of mesh ") + f"constant/meshes/{name}"
                                   + (f"/{region}" if region else "") + self.tr(" failed."))

    def _reportTimeProgress(self, msg):
        if msg.startswith('Time = '):
            self.progress.emit(self.tr(f'Reconstructing the case. {self._caseName} ({msg.strip()}/{self._latestTime})'))


def _constantFieldsOption(case_root) -> tuple:
    """FF-1117j (R11.15 D-DECOMP): `-constant` when constant/ holds a field file. v13 decomposePar selects the
    constant directory only on request (decomposePar.C:52-53, timeSelector::addOptions(true, false) at :268), so
    constant/alpha.volume (blockedChannel, foamPostProcess -func generateAlphas) was never decomposed and the parallel
    solver stopped "cannot find processorN/constant/alpha.volume". The mesh (polyMesh) is not a field and is skipped."""
    import re
    fieldClass = re.compile(r'^\s*class\s+(vol|surface|point)\w*Field\s*;', re.M)
    constant = Path(case_root) / 'constant'
    if not constant.is_dir():
        return ()
    for path in constant.rglob('*'):
        if not path.is_file() or 'polyMesh' in path.parts or path.stat().st_size > 512 * 1024 * 1024:
            continue
        try:
            with open(path, 'rb') as stream:
                head = stream.read(2048).decode('latin-1')
        except OSError:
            continue
        if 'FoamFile' in head and fieldClass.search(head):
            return ('-constant',)
    return ()


def _withLoadBalancer(arguments: dict, case_root) -> dict:
    """FF-1117k (R11.15 D-DIST): a case whose constant/[region/]dynamicMeshDict selects the loadBalancer distributor
    (loadBalancer_fvMeshDistributor.C) gets `distributor zoltan` with lb_method rcb, as the v13 loadBalancer tutorials
    (cyclone, aachenBomb, counterFlowFlame2D_GRI). Without it the scotch method also redistributes and stops
    "decompositionMethod scotch does not support multiple constraints" (decompositionMethod.C:85-91)."""
    import re
    pattern = re.compile(r'\bdistributor\s*\{[^}]*?\btype\s+loadBalancer\s*;', re.S)
    constant = Path(case_root) / 'constant'
    candidates = [constant / 'dynamicMeshDict'] + sorted(constant.glob('*/dynamicMeshDict'))
    for path in candidates:
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        if pattern.search(re.sub(r'//[^\n]*', '', text)):
            return {**arguments, 'distributor': 'zoltan'}
    return arguments


# Hosted-window handover item 6: decomposePar (and the reconstructPar before it) runs in WSL; a WSL that has
# idled out since the preflight is started first (foamflow_core.environment_manager.ensure_wsl_running), with
# "WSL is starting" in this task's progress and the console. A failed or timed-out start stops the task with
# the reason before anything is moved.
_redistributeOnWarmWsl = RedistributionTask.redistribute


async def _redistributeStartingWsl(self):
    from foamflow_core.environment_manager import EnvironmentManager, ensureWslRunningFor, _defaultStatus
    try:
        executor = EnvironmentManager.instance().get_executor()
    except Exception:  # noqa: BLE001 - the utilities report an unconfigured executor themselves
        executor = None
    if executor is not None and parallel.getNP() > 1:
        def status(message):
            self.progress.emit(message)
            _defaultStatus(message)
        ok, reason = await ensureWslRunningFor(executor, status=status)
        if not ok:
            raise RuntimeError(f'WSL is not ready for decomposePar: {reason}')
    return await _redistributeOnWarmWsl(self)


_redistributeStartingWsl.__doc__ = _redistributeOnWarmWsl.__doc__
_redistributeStartingWsl.__wrapped__ = _redistributeOnWarmWsl
RedistributionTask.redistribute = _redistributeStartingWsl

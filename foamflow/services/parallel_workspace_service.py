# -*- coding: utf-8 -*-
"""Preparation, verification, reconstruction, and cleanup of local MPI cases."""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
from enum import Enum
from pathlib import Path
from typing import Dict, Optional

from foamflow.coredb.app_settings import AppSettings
from foamflow.coredb.project import Project
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.parallel_workspace import (
    compute_decomposition_fingerprint,
    reconstruct_start_time,
    processor_directories,
    verify_decomposed_workspace,
    verify_reconstructed_results,
)
from foamflow.openfoam.redistribution_task import RedistributionTask
from foamflow.services.local_parallel_service import LocalParallelService
from foamflow.services.workflow_state_service import WorkflowStateService, ParallelWorkspaceState
from foamflow_core.run import RunUtility

logger = logging.getLogger(__name__)


class ParallelResultState(Enum):
    NONE = 'NONE'
    PROCESSOR_ONLY = 'PROCESSOR_ONLY'
    RECONSTRUCTING = 'RECONSTRUCTING'
    RECONSTRUCTED = 'RECONSTRUCTED'
    RECONSTRUCTION_FAILED = 'RECONSTRUCTION_FAILED'


class ParallelRefreshResult:
    def __init__(self, success: bool, message: str = "", logs: Optional[Dict[str, str]] = None):
        self.success = success
        self.message = message
        self.logs = logs or {}


class ParallelWorkspaceVerification:
    def __init__(self, verified: bool, message: str = "", processor_count: int = 0,
                 fingerprint: str = '', result_times: tuple[str, ...] = ()):
        self.verified = verified
        self.message = message
        self.processor_count = processor_count
        self.fingerprint = fingerprint
        self.result_times = result_times


class ClearResult:
    def __init__(self, success: bool, removed_count: int = 0, message: str = ""):
        self.success = success
        self.removed_count = removed_count
        self.message = message


class ParallelWorkspaceService:
    FINGERPRINT_SCHEMA = 2

    @staticmethod
    def _root() -> Optional[Path]:
        root = FileSystem.caseRoot()
        return Path(root).resolve() if root else None

    @staticmethod
    def _method_token() -> str:
        # 'scotch' stays the bare word so workspaces verified before the
        # method selector existed keep their fingerprint.
        decomposition = Project.instance().decomposition
        if decomposition.get('method') not in ('simple', 'hierarchical'):
            token = decomposition.get('method') if decomposition.get('method') in ('none', 'random', 'multiLevel', 'structured') else 'scotch'  # GAP-V01-84, -85, -83, -86; no metis (FF-H1357)
        else:
            token = f"{decomposition['method']}({decomposition['n']}){decomposition['order']}"
        extra = decomposition.get('extra')
        if extra:  # the seed and the constraints change the decomposition (GAP-V01-85, -91..94)
            token += '+' + json.dumps(extra, sort_keys=True, separators=(',', ':'))
        return token

    @staticmethod
    def current_fingerprint() -> str:
        root = ParallelWorkspaceService._root()
        if root is None:
            return ''
        return compute_decomposition_fingerprint(
            root,
            Project.instance().np,
            method=ParallelWorkspaceService._method_token(),
            backend=AppSettings.getSolverBackend(),
        )

    @staticmethod
    def invalidate(reason: str = 'Parallel configuration changed.') -> None:
        metadata = WorkflowStateService.load_metadata()
        if Project.instance().np <= 1:
            state = ParallelWorkspaceState.PARALLEL_OFF
        else:
            state = ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH
        metadata['parallel_workspace_state'] = state.value
        metadata['parallel_stale_reason'] = reason
        metadata.pop('parallel_workspace_fingerprint', None)
        WorkflowStateService.save_metadata(metadata)
        WorkflowStateService.write_state_trace()

    @staticmethod
    def needs_refresh() -> bool:
        state = WorkflowStateService.get_parallel_workspace_state()
        return state in (
            ParallelWorkspaceState.PARALLEL_NEEDS_PREPARATION,
            ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH,
            ParallelWorkspaceState.PARALLEL_FAILED,
        )

    @staticmethod
    async def refresh() -> ParallelRefreshResult:
        np = Project.instance().np
        if np <= 1:
            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_workspace_state'] = ParallelWorkspaceState.PARALLEL_OFF.value
            metadata['parallel_result_state'] = ParallelResultState.NONE.value
            WorkflowStateService.save_metadata(metadata)
            return ParallelRefreshResult(True, 'Serial mode does not require decomposition.')
        if not ParallelWorkspaceService.needs_refresh():
            verification = ParallelWorkspaceService.verify_workspace()
            if verification.verified:
                return ParallelRefreshResult(True, 'Parallel workspace is already verified.')
            ParallelWorkspaceService.invalidate(verification.message)

        root = ParallelWorkspaceService._root()
        if root is None:
            return ParallelRefreshResult(False, 'No case root loaded.')

        preflight = await LocalParallelService.preflight(
            np, root, required_tools=('decomposePar', 'reconstructPar')
        )
        if not preflight.valid:
            return ParallelRefreshResult(False, f'Local MPI preflight failed: {preflight.summary}')

        await WorkflowStateService.acquire_lock('parallel_refresh')
        task: Optional[RedistributionTask] = None
        try:
            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_workspace_state'] = ParallelWorkspaceState.PARALLEL_PREPARING.value
            metadata['parallel_preflight_environment'] = preflight.environment
            metadata['parallel_preflight_cpus'] = preflight.available_cpus
            metadata['parallel_command_preview'] = preflight.command_preview
            WorkflowStateService.save_metadata(metadata)
            WorkflowStateService.write_state_trace()

            log_dir = root / 'workflow_certification' / 'logs'
            log_dir.mkdir(parents=True, exist_ok=True)
            redist_log = log_dir / 'redistribution_task.log'

            task = RedistributionTask(root)

            def on_progress(message):
                with redist_log.open('a', encoding='utf-8') as stream:
                    stream.write(f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {message}\n')

            task.progress.connect(on_progress)
            await task.redistribute()

            verification = ParallelWorkspaceService.verify_workspace(compare_saved=False)
            if not verification.verified:
                raise RuntimeError(f'Decomposition verification failed: {verification.message}')

            task.commit()
            task = None

            fingerprint = ParallelWorkspaceService.current_fingerprint()
            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_workspace_state'] = ParallelWorkspaceState.PARALLEL_READY.value
            metadata['parallel_result_state'] = ParallelResultState.PROCESSOR_ONLY.value
            metadata['parallel_np'] = np
            metadata['parallel_workspace_fingerprint'] = fingerprint
            metadata['parallel_fingerprint_schema'] = ParallelWorkspaceService.FINGERPRINT_SCHEMA
            metadata['parallel_result_times'] = list(verification.result_times)
            metadata.pop('parallel_stale_reason', None)
            WorkflowStateService.save_metadata(metadata)
            from foamflow.services.manual_edit_tracker import ManualEditTracker
            ManualEditTracker.commit_managed_baseline()
            WorkflowStateService.write_state_trace()
            return ParallelRefreshResult(
                True,
                f'Parallel workspace verified for {np} local MPI processes.',
                {'redistribution': str(redist_log)},
            )
        except Exception as exc:
            if task is not None:
                try:
                    task.rollback()
                except Exception:
                    logger.exception('Parallel workspace rollback failed'); exc = _rollbackFailure(exc, task)  # noqa: E702 FA-A64-3
            logger.exception('Failed to refresh local parallel workspace')
            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_workspace_state'] = ParallelWorkspaceState.PARALLEL_FAILED.value
            metadata['parallel_failure'] = str(exc)
            if task is not None and task.reconstructed_times:
                metadata['parallel_reconstructed_before_failure'] = list(task.reconstructed_times)
                metadata['parallel_failure'] = (
                    f"{exc} Results {', '.join(task.reconstructed_times)} were reconstructed "
                    "to the serial root before decomposition rolled back.")
            WorkflowStateService.save_metadata(metadata)
            WorkflowStateService.write_state_trace()
            return ParallelRefreshResult(False, message=str(exc))
        finally:
            WorkflowStateService.release_lock()

    @staticmethod
    def verify_workspace(compare_saved: bool = True) -> ParallelWorkspaceVerification:
        root = ParallelWorkspaceService._root()
        if root is None:
            return ParallelWorkspaceVerification(False, 'No case root loaded.')
        try:
            np = Project.instance().np
            current_fingerprint = ParallelWorkspaceService.current_fingerprint()
            if compare_saved and np > 1:
                metadata = WorkflowStateService.load_metadata()
                if metadata.get('parallel_fingerprint_schema') != ParallelWorkspaceService.FINGERPRINT_SCHEMA:
                    return ParallelWorkspaceVerification(
                        False, 'The decomposition fingerprint schema changed and requires one refresh.')
                saved = metadata.get('parallel_workspace_fingerprint', '')
                if not saved:
                    return ParallelWorkspaceVerification(
                        False, 'The decomposed workspace has no verification fingerprint.'
                    )
                if saved != current_fingerprint:
                    return ParallelWorkspaceVerification(
                        False, 'The mesh, configuration, rank count, or OpenFOAM backend changed.'
                    )
            evidence = verify_decomposed_workspace(root, np, current_fingerprint)
            return ParallelWorkspaceVerification(
                evidence.valid,
                evidence.message,
                evidence.processor_count,
                current_fingerprint,
                evidence.result_times,
            )
        except Exception as exc:
            return ParallelWorkspaceVerification(False, f'Verification failed: {exc}')

    @staticmethod
    def result_state() -> ParallelResultState:
        value = WorkflowStateService.load_metadata().get(
            'parallel_result_state', ParallelResultState.NONE.value
        )
        try:
            return ParallelResultState(value)
        except ValueError:
            return ParallelResultState.NONE

    @staticmethod
    async def reconstruct(mode: str = 'latest', include_zero: bool = False) -> ParallelRefreshResult:
        if mode not in {'latest', 'all'}:
            return ParallelRefreshResult(False, "Reconstruction mode must be 'latest' or 'all'.")
        root = ParallelWorkspaceService._root()
        if root is None:
            return ParallelRefreshResult(False, 'No case root loaded.')
        verification = ParallelWorkspaceService.verify_workspace()
        if not verification.verified:
            return ParallelRefreshResult(False, f'Cannot reconstruct: {verification.message}')

        await WorkflowStateService.acquire_lock('parallel_reconstruction')
        set_format_here = False
        log_path = root / 'workflow_certification' / 'logs' / 'reconstructPar.log'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_result_state'] = ParallelResultState.RECONSTRUCTING.value
            WorkflowStateService.save_metadata(metadata)
            WorkflowStateService.write_state_trace()

            from foamflow.coredb import coredb
            regions = coredb.CoreDB().getRegions()
            base_args: tuple = ('-allRegions',) if len(regions) > 1 else ()
            if len(regions) == 1 and regions[0]:
                base_args = ('-region', regions[0])
            time_args: tuple = ('-latestTime',) if mode == 'latest' else ()
            if mode == 'latest' and verification.result_times:
                # D-M2MPAR: after a topology change (meshToMesh mesh time, refiner) v13 reconstructs only from the
                # time that holds the new mesh (domainDecomposition.C:700-708); start there.
                latest = max(verification.result_times, key=float)
                start = reconstruct_start_time(root / 'processor0', latest)
                if start:
                    time_args = ('-time', f'{start}:{latest}')
            zero_args: tuple = ('-withZero',) if include_zero else ()
            args = base_args + time_args + zero_args + ('-case', root)

            # FF-1114q (R11.14 A2.2): reconstructed result times are written in the stored
            # /dataWriteFormat like the solver's own; controlDict is set back to ascii afterwards
            from foamflow.openfoam import solver_write_format
            if not solver_write_format.pending_reset(root):   # a solver run's own value is left alone
                solver_write_format.apply_for_solver(root)
                set_format_here = True
            command = RunUtility('reconstructPar', *args, cwd=root)

            def append_log(message):
                with log_path.open('a', encoding='utf-8') as stream:
                    stream.write(str(message).rstrip() + '\n')

            command.output.connect(append_log)
            command.errorOutput.connect(append_log)
            await command.start()
            returncode = await command.wait()
            if returncode != 0:
                raise RuntimeError(f'reconstructPar failed with exit code {returncode}.')

            expected_times = verification.result_times
            if mode == 'latest' and expected_times:
                expected_times = (max(expected_times, key=float),)
            if not include_zero:
                expected_times = tuple(value for value in expected_times if float(value) != 0.0)
            verified, message = verify_reconstructed_results(root, expected_times)
            if not verified:
                raise RuntimeError(message)

            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_result_state'] = ParallelResultState.RECONSTRUCTED.value
            metadata['parallel_reconstruction_mode'] = mode
            metadata['parallel_reconstructed_at'] = time.time()
            WorkflowStateService.save_metadata(metadata)
            WorkflowStateService.write_state_trace()
            return ParallelRefreshResult(True, message, {'reconstruction': str(log_path)})
        except Exception as exc:
            logger.exception('Parallel reconstruction failed')
            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_result_state'] = ParallelResultState.RECONSTRUCTION_FAILED.value
            metadata['parallel_reconstruction_failure'] = str(exc)
            WorkflowStateService.save_metadata(metadata)
            WorkflowStateService.write_state_trace()
            return ParallelRefreshResult(False, str(exc), {'reconstruction': str(log_path)})
        finally:
            if set_format_here:
                from foamflow.openfoam import solver_write_format
                solver_write_format.reset_after_solver(root, 'reconstructPar ended')
            WorkflowStateService.release_lock()
            # W1-B: reconstructed time dirs appeared -> serial/decomposed layout changed
            from foamflow.services.results.results_service import notify_invalidate
            notify_invalidate('results reconstructed (%s)' % mode, 'LAYOUT')

    @staticmethod
    def clear_derived_workspace() -> ClearResult:
        root = ParallelWorkspaceService._root()
        if root is None:
            return ClearResult(False, 0, 'No case root loaded.')

        log_dir = root / 'workflow_certification' / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        cleanup_log = log_dir / 'parallel_workspace_cleanup.log'
        removed = 0
        try:
            for folder in processor_directories(root):
                resolved = folder.resolve()
                if root not in resolved.parents:
                    raise PermissionError(f'Path violation: {resolved} is outside {root}.')
                if not re.fullmatch(r'processor[0-9]+', folder.name):
                    raise NameError(f'Unexpected derived directory: {folder.name}')
                shutil.rmtree(folder)
                removed += 1
            with cleanup_log.open('a', encoding='utf-8') as stream:
                stream.write(f'Removed {removed} processor directories at {time.ctime()}\n')
            metadata = WorkflowStateService.load_metadata()
            metadata['parallel_workspace_state'] = (
                ParallelWorkspaceState.PARALLEL_OFF.value if Project.instance().np <= 1
                else ParallelWorkspaceState.PARALLEL_NEEDS_PREPARATION.value
            )
            metadata['parallel_result_state'] = ParallelResultState.NONE.value
            metadata.pop('parallel_np', None)
            metadata.pop('parallel_workspace_fingerprint', None)
            metadata.pop('parallel_result_times', None)
            WorkflowStateService.save_metadata(metadata)
            WorkflowStateService.write_state_trace()
            return ClearResult(True, removed, 'Derived processor directories were removed.')
        except Exception as exc:
            logger.exception('Failed to clear parallel workspace')
            with cleanup_log.open('a', encoding='utf-8') as stream:
                stream.write(f'Cleanup failed at {time.ctime()}: {exc}\n')
            return ClearResult(False, removed, str(exc))


def _rollbackFailure(exc, task):
    """FA-A64-3: the refresh failed and so did the rollback; say so, with the backups."""
    kept = ', '.join(str(p) for p in getattr(task, '_backups', {}).values()) or 'the case folder'
    return RuntimeError(f'{exc} The rollback also failed: the processor folders may mix old and '
                        f'new files. The backups are kept in {kept}.')

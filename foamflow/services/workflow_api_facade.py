"""
WorkflowAPIFacade — controlled gateway to the entire project setup state.

Architectural rules:
1. GUI code NEVER imports service classes — only this facade.
2. GUI code NEVER mutates project/workflow state directly.
3. CaseManager NEVER calls the facade (no circular dependency).
4. CoreDB/Project is the source of truth; OpenFOAM files are derived.
5. All mutation paths: facade -> CoreDB -> CanonicalConfigService -> files.

Locking model (R6.0 / C-8 adopted rule):
1. The facade lock (`self._workflow_lock`, asyncio.Lock) owns all
   user/workflow operations: run_solver, run_batch, generate_config,
   validate_config.
2. Service locks (WorkflowStateService._lock) protect only internal
   file/state mutation on the self-driven path.
3. When the facade drives a service it uses the *_unlocked entry points so a
   facade method never waits on a service lock while holding _workflow_lock.
4. Services never wait on the facade lock.
5. A gate is busy if EITHER lock is active.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import qasync
from PySide6.QtCore import QObject, Signal

from foamflow.services.workflow_state_service import (
    WorkflowStateService,
    MeshState,
    SetupState,
    CanonicalConfigState,
    ParallelWorkspaceState,
    RunState,
    EvidenceState,
)
from foamflow.services.run_modes import RunMode

logger = logging.getLogger(__name__)


@dataclass
class WorkflowResult:
    success: bool
    message: str = ""
    errors: list = field(default_factory=list)
    blocking: bool = False
    data: dict = field(default_factory=dict)


class WorkflowAPIFacade(QObject):

    # --- Signals (GUI subscribes to these) ---
    project_opened = Signal()
    project_saved = Signal()
    project_closed = Signal()
    mesh_state_changed = Signal(str)
    setup_state_changed = Signal(str)
    config_state_changed = Signal(str)
    run_state_changed = Signal(str)
    solver_status_changed = Signal(int)
    progress = Signal(str)
    workflow_error = Signal(str)
    # Lifecycle signals forwarded from CaseManager (Stage 0 / T1)
    case_loaded = Signal(str)      # str = case name (None for live)
    case_cleared = Signal()
    result_cleared = Signal()
    batch_cleared = Signal()

    _instance = None

    @classmethod
    def instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        super().__init__()
        # Workflow lock — prevents overlapping async workflows.
        # asyncio.Lock is correct because qasync runs coroutines on Qt's event loop.
        # This guards: run_solver, run_batch, generate_config, validate_config.
        self._workflow_lock = asyncio.Lock()

        # Import downstream components — facade owns these
        from foamflow.case_manager import CaseManager
        from foamflow.coredb.project import Project
        self._case_manager = CaseManager()
        self._project = Project.instance()

        # Completion handling (C-3): CaseManager owns process lifecycle ONLY.
        # Its monitor detects process-end and EMITS process_ended(exit_ok); the
        # facade performs the resulting state transition + evidence generation so
        # the "CaseManager calls no services" rule holds for completion too.
        try:
            self._case_manager.process_ended.connect(self._on_process_ended)
        except Exception as e:
            logger.error(f"Failed to connect process_ended signal: {e}")

        # Forward CaseManager lifecycle signals (Stage 0 / T1)
        try:
            self._case_manager.caseLoaded.connect(self.case_loaded)
            self._case_manager.caseCleared.connect(self.case_cleared)
            self._case_manager.resultCleared.connect(self.result_cleared)
            self._case_manager.batchCleared.connect(self.batch_cleared)
        except Exception as e:
            logger.error(f"Failed to connect lifecycle signals: {e}")

    # ------------------------------------------------------------------ #
    #  Busy / lock state
    # ------------------------------------------------------------------ #
    @property
    def is_workflow_busy(self) -> bool:
        """True if a workflow operation is in progress (either lock active)."""
        return self._workflow_lock.locked() or WorkflowStateService.is_locked()

    # ================================================================== #
    #  Domain 1: Project Lifecycle
    # ================================================================== #
    @property
    def is_project_open(self) -> bool:
        try:
            from foamflow.coredb import coredb
            return coredb.loaded()
        except Exception:
            return False

    @property
    def is_temp_project(self) -> bool:
        try:
            return bool(self._project.isTempProject)
        except Exception:
            return False

    @property
    def project_path(self) -> Optional[Path]:
        try:
            return self._project.path
        except Exception:
            return None

    # ================================================================== #
    #  Domain 2: State Queries (synchronous, read-only)
    # ================================================================== #
    def get_mesh_state(self) -> MeshState:
        return WorkflowStateService.get_mesh_state()

    def get_setup_state(self) -> SetupState:
        return WorkflowStateService.get_setup_state()

    def get_config_state(self) -> CanonicalConfigState:
        return WorkflowStateService.get_canonical_config_state()

    def get_run_state(self) -> RunState:
        return WorkflowStateService.get_run_state()

    def get_parallel_state(self) -> ParallelWorkspaceState:
        return WorkflowStateService.get_parallel_workspace_state()

    def get_evidence_state(self) -> EvidenceState:
        return WorkflowStateService.get_evidence_state()

    def get_status_rows(self) -> list:
        return WorkflowStateService.status_rows()

    def get_snapshot(self):
        return WorkflowStateService.snapshot()

    def has_manual_edits(self) -> bool:
        return self.get_config_state() in (
            CanonicalConfigState.MANUAL_EDIT_DETECTED,
            CanonicalConfigState.MANUAL_EDIT_APPROVED,
        )

    def detect_manual_edits(self):
        """Classify current disk changes through the sole public GUI gateway."""
        from foamflow.services.manual_edit_tracker import ManualEditTracker
        return ManualEditTracker.detect_changes()

    def has_existing_case_files(self) -> bool:
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.services.existing_case_service import ExistingCaseService
        return ExistingCaseService.has_minimum_disk_evidence(FileSystem.caseRoot())

    def existing_result_times(self) -> list[str]:
        from foamflow.openfoam.file_system import FileSystem
        return [name for name in FileSystem.times() if name != "0"]

    def generated_start_time(self) -> str:
        try:
            from foamflow.coredb.run_calculation_db import RunCalculationDB
            from foamflow.coredb.coredb import CoreDB
            return str(RunCalculationDB.getStartTime(CoreDB()))
        except Exception:
            return "0"

    # --- Gate checks (Decision -> WorkflowResult) ---
    @staticmethod
    def _decision_to_result(decision) -> WorkflowResult:
        return WorkflowResult(bool(decision.allowed), decision.reason,
                              blocking=not decision.allowed)

    def can_generate_config(self) -> WorkflowResult:
        return self._decision_to_result(WorkflowStateService.can_generate_config())

    def can_validate_config(self) -> WorkflowResult:
        return self._decision_to_result(WorkflowStateService.can_validate_config())

    def can_run(self) -> WorkflowResult:
        return self._decision_to_result(WorkflowStateService.can_run())

    def can_open_base_config(self) -> WorkflowResult:
        return self._decision_to_result(WorkflowStateService.can_open_base_config())

    # --- Mesh notifications ---
    def notify_mesh_loaded(self):
        self.mesh_state_changed.emit(self.get_mesh_state().value)

    def notify_mesh_cleared(self):
        self.mesh_state_changed.emit(self.get_mesh_state().value)

    # ================================================================== #
    #  Domain 3: Config Generation & Validation
    # ================================================================== #
    async def generate_config(self, force: bool = False) -> WorkflowResult:
        """Generate canonical OpenFOAM config from GUI state.
        Flow: CoreDB (source) -> CanonicalConfigService -> files (derived).
        Guarded by workflow lock."""
        if self._workflow_lock.locked():
            return WorkflowResult(False, "Another workflow operation is in progress.", blocking=True)
        async with self._workflow_lock:
            return await self._generate_config_unlocked(force=force)

    async def validate_config(self, level: int = 2) -> WorkflowResult:
        """Validate config to specified level (L0-L2 for button, L3 for run).
        Guarded by workflow lock."""
        if self._workflow_lock.locked():
            return WorkflowResult(False, "Another workflow operation is in progress.", blocking=True)
        async with self._workflow_lock:
            return await self._validate_config_unlocked(level=level)

    def open_base_config_folder(self) -> WorkflowResult:
        gate = self.can_open_base_config()
        if not gate.success:
            return gate
        try:
            from foamflow.services.manual_edit_tracker import ManualEditTracker
            ManualEditTracker.open_base_config_folder()
            return WorkflowResult(True, "Opened base config folder.")
        except Exception as e:
            return WorkflowResult(False, str(e))

    # ================================================================== #
    #  Domain 4: Run Orchestration
    # ================================================================== #
    async def run_solver(self, mode: RunMode) -> WorkflowResult:
        """Run the explicit user-selected workflow through one orchestrator."""
        if self._workflow_lock.locked():
            return WorkflowResult(False, "A workflow operation is already in progress.", blocking=True)

        async with self._workflow_lock:
            from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
            from foamflow.openfoam.solver import findSolver
            from foamflow_core.run import launchSolver
            from foamflow.openfoam import parallel
            from foamflow.openfoam.file_system import FileSystem

            try:
                if not isinstance(mode, RunMode):
                    return WorkflowResult(False, "A valid RunMode is required.", blocking=True)
                root = FileSystem.caseRoot()
                if root is None:
                    return WorkflowResult(False, "No case is open.", blocking=True)
                metadata = WorkflowStateService.load_metadata()
                metadata["last_run_mode"] = mode.value
                WorkflowStateService.save_metadata(metadata)

                if mode == RunMode.GENERATE_AND_RUN:
                    if self.get_mesh_state() == MeshState.NO_MESH:
                        return WorkflowResult(False, "No mesh loaded.", blocking=True)
                    if self.get_setup_state() == SetupState.GUI_INCOMPLETE:
                        return WorkflowResult(False, "Setup incomplete.", blocking=True)
                    generated = await self._generate_config_unlocked(force=False)
                    if not generated.success:
                        return generated
                    solver_cmd = findSolver()
                    self._patch_runtime_controls(
                        start_from="startTime", start_time=self.generated_start_time())
                else:
                    from foamflow.services.existing_case_service import ExistingCaseService
                    from foamflow.services.manual_edit_tracker import ManualEditTracker
                    validation = ExistingCaseService.validate_existing_case(root, findSolver)
                    if not validation.valid:
                        return WorkflowResult(
                            False, "Existing case validation failed:\n" + validation.summary,
                            errors=list(validation.errors), blocking=True)
                    solver_cmd = validation.solver
                    edits = ManualEditTracker.detect_changes()
                    if edits.changed:
                        self.progress.emit(f"Manual edits: {edits.summary}")
                    for warning in validation.warnings:
                        self.progress.emit(f"Warning: {warning}")
                    try:
                        gui_solver = findSolver()
                        if (gui_solver.executable, gui_solver.solver_module) != (
                                solver_cmd.executable, solver_cmd.solver_module):
                            warning = ("Case solver differs from FoamFlow setup; "
                                       "the case controlDict takes precedence.")
                            self.progress.emit(f"Warning: {warning}")
                            metadata = WorkflowStateService.load_metadata()
                            metadata["last_solver_warning"] = warning
                            WorkflowStateService.save_metadata(metadata)
                    except Exception:
                        logger.debug("GUI/case solver comparison unavailable", exc_info=True)

                if mode == RunMode.CONTINUE_LATEST:
                    raw_latest = FileSystem.latestTime()
                    latest = self._latest_restart_time()
                    if latest == '0':
                        return WorkflowResult(False, "No restartable latest time exists.", blocking=True)
                    if latest != raw_latest:
                        self.progress.emit(
                            f"Latest time {raw_latest} contains GUI-generated field data; "
                            f"continuing from solver time {latest}...")
                    else:
                        self.progress.emit(f"Continuing from latest time {latest}...")
                    self._patch_runtime_controls(start_from="startTime", start_time=latest)
                elif mode == RunMode.RUN_EXISTING_CASE:
                    self._patch_runtime_controls()

                np = self._project.np
                solver_args = [solver_cmd.executable, *solver_cmd.command_args()]
                from foamflow.services.local_parallel_service import LocalParallelService
                known = {"foamRun", "foamMultiRun"}
                try:
                    from foamflow.openfoam.capability_registry import CapabilityRegistry
                    known.update(item.executable for item in
                                 CapabilityRegistry.instance()._families.values())
                except Exception:
                    logger.debug("Solver catalog probe unavailable", exc_info=True)
                if solver_cmd.executable not in known:
                    if not await LocalParallelService.executable_exists(
                            solver_cmd.executable, root):
                        return WorkflowResult(
                            False, f"Solver executable is not installed: {solver_cmd.executable}",
                            blocking=True)
                    self.progress.emit(
                        f"Unrecognized solver executable is installed and will be used: "
                        f"{solver_cmd.executable}")
                preflight = await LocalParallelService.preflight(
                    np,
                    root,
                    required_tools=(solver_cmd.executable,),
                    solver_args=solver_args,
                )
                if not preflight.valid:
                    return WorkflowResult(
                        False, f'Local execution preflight failed: {preflight.summary}', blocking=True)

                decomposition = "serial"
                if np > 1:
                    if ParallelWorkspaceService.needs_refresh():
                        decomposition = "rebuilt"
                        self.progress.emit("Refreshing parallel workspace...")
                        res = await ParallelWorkspaceService.refresh()
                        if not res.success:
                            return WorkflowResult(False, f"Parallel prep failed: {res.message}")
                    else:
                        decomposition = "reused"
                    verification = ParallelWorkspaceService.verify_workspace()
                    if not verification.verified:
                        return WorkflowResult(
                            False, f'Parallel workspace verification failed: {verification.message}',
                            blocking=True,
                        )
                    WorkflowStateService.set_run_state(RunState.PARALLEL_RUNNING)
                else:
                    WorkflowStateService.set_run_state(RunState.SERIAL_RUNNING)
                metadata = WorkflowStateService.load_metadata()
                metadata["parallel_workspace_reused"] = decomposition == "reused"
                metadata["last_decomposition_action"] = decomposition
                WorkflowStateService.save_metadata(metadata)
                self.run_state_changed.emit(self.get_run_state().value)

                launch_header = (
                    f"mode={mode.value} ranks={np} env={preflight.environment} "
                    f"decomposition={decomposition}")
                self.progress.emit(launch_header)
                self.progress.emit("Launching solver...")
                case_path = root
                # Pass the SolverCommand OBJECT, not solver_cmd.executable (see C-5).
                process = launchSolver(solver_cmd, case_path,
                                       self._project.uuid, parallel.getEnvironment(),
                                       log_header=launch_header)
                if not process:
                    WorkflowStateService.set_run_state(RunState.RUN_FAILED)
                    self.run_state_changed.emit(RunState.RUN_FAILED.value)
                    return WorkflowResult(False, "Failed to launch solver.")

                # Hand off process to CaseManager for monitoring only. The
                # factory returns a WSLSolverProcess (tracking the inner WSL PID)
                # when running under WSL, else a plain SolverProcess (R6.2 WSL PID).
                from foamflow.solver_status import makeSolverProcess
                self._case_manager.setProcess(
                    makeSolverProcess(process[0], process[1], case_path))
                return WorkflowResult(True, "Solver launched.", data={"pid": process[0]})

            except Exception as e:
                logger.error(f"run_solver failed: {e}")
                WorkflowStateService.set_run_state(RunState.RUN_FAILED)
                self.run_state_changed.emit(RunState.RUN_FAILED.value)
                return WorkflowResult(False, str(e))

    def _patch_runtime_controls(self, start_from: str | None = None,
                                start_time: str | None = None,
                                stop_at: str = "endTime"):
        from foamflow.openfoam.control_dict_runtime import patch_control_dict
        from foamflow.openfoam.file_system import FileSystem
        path = FileSystem.caseRoot() / "system" / "controlDict"
        updates = {"stopAt": stop_at}
        if start_from is not None:
            updates["startFrom"] = start_from
        if start_time is not None:
            updates["startTime"] = start_time
        changed = patch_control_dict(path, updates)
        if changed:
            details = {key: str(updates[key]) for key in changed}
            metadata = WorkflowStateService.load_metadata()
            metadata["last_control_dict_changes"] = details
            WorkflowStateService.save_metadata(metadata)
            self.progress.emit("controlDict launch keys: " + ", ".join(
                f"{key}={value}" for key, value in details.items()))
        return changed

    @staticmethod
    def _is_gui_generated_result_time(root: Path, time_name: str) -> bool:
        """Detect result folders overwritten with GUI-generated initial fields."""
        if time_name == '0':
            return False
        time_dir = root / time_name
        if not time_dir.is_dir():
            return False
        for path in time_dir.iterdir():
            if not path.is_file():
                continue
            try:
                head = path.read_bytes()[:2048]
            except OSError:
                continue
            if b'File generated by PyFoam' in head:
                return True
        return False

    @classmethod
    def _latest_restart_time(cls) -> str:
        from foamflow.openfoam.file_system import FileSystem

        root = FileSystem.caseRoot()
        for time_name in reversed(FileSystem.times()):
            if time_name == '0':
                continue
            if not cls._is_gui_generated_result_time(root, time_name):
                return time_name
        return '0'

    # ----- Internal unlocked methods (called within an already-held lock) -----
    async def _generate_config_unlocked(self, force: bool = False) -> WorkflowResult:
        """Config generation without acquiring the facade lock."""
        self.progress.emit("Generating configuration...")
        try:
            from foamflow.services.canonical_config_service import CanonicalConfigService
            res = await CanonicalConfigService.generate_from_gui_state(force=force)
            self.config_state_changed.emit(self.get_config_state().value)
            if res.success:
                warnings = list(getattr(res, 'warnings', []) or [])
                message = "Configuration generated."
                if warnings:
                    message += "\n\nWarnings:\n" + "\n".join(warnings)
                return WorkflowResult(
                    True, message, data={"warnings": warnings})
            return WorkflowResult(False, str(res.errors))
        except Exception as e:
            logger.exception("Config generation failed")
            return WorkflowResult(False, str(e))

    async def _validate_config_unlocked(self, level: int = 2) -> WorkflowResult:
        """Validation without acquiring the facade lock."""
        self.progress.emit(f"Validating (L0-L{level})...")
        try:
            from foamflow.services.config_validation_service import ConfigValidationService
            from foamflow.services.manual_edit_tracker import ManualEditTracker
            # File-tree hashing in a worker thread to keep the UI responsive
            await asyncio.to_thread(ManualEditTracker.detect_changes)
            results = await ConfigValidationService.run_validation(level)
            failed = [r for r in results if not r.success]
            if not failed:
                if self.get_config_state() == CanonicalConfigState.MANUAL_EDIT_DETECTED:
                    ManualEditTracker.approve()
                self.config_state_changed.emit(self.get_config_state().value)
                return WorkflowResult(True, f"Validation passed (L0-L{level}).")
            return WorkflowResult(False, "Validation failed.",
                                  errors=[f"L{r.level}: {r.message}" for r in failed],
                                  blocking=True)
        except Exception as e:
            logger.exception("Config validation failed")
            return WorkflowResult(False, str(e))

    async def stop_solver(self, write_now: bool = False):
        """Graceful stop via controlDict stopAt."""
        WorkflowStateService.set_run_state(RunState.STOPPING)
        self.run_state_changed.emit(RunState.STOPPING.value)
        stop_value = "writeNow" if write_now else "noWriteNow"
        self._patch_runtime_controls(stop_at=stop_value)

    def force_kill_solver(self):
        """Force-kill the solver process."""
        self._case_manager.kill()
        WorkflowStateService.set_run_state(RunState.STOPPED)
        self.run_state_changed.emit(RunState.STOPPED.value)

    async def run_batch(self, cases: list) -> WorkflowResult:
        """Batch run workflow (relocates BatchCase.run). Same lock + completion
        model as run_solver — see C-4."""
        if not cases:
            return WorkflowResult(False, "No cases scheduled.", blocking=True)
        if self._workflow_lock.locked():
            return WorkflowResult(False, "A workflow operation is already in progress.", blocking=True)

        async with self._workflow_lock:
            try:
                results = []
                for case in cases:
                    self.progress.emit(f"Preparing batch case: {case.name}")
                    # Load this batch case (creates dirs / sets case root + params)
                    self._case_manager.loadBatchCase(case)

                    # Same gates as run_solver (unlocked variants — lock already held)
                    if self.get_mesh_state() == MeshState.NO_MESH:
                        return WorkflowResult(False, "No mesh loaded.", blocking=True)
                    if self.get_setup_state() == SetupState.GUI_INCOMPLETE:
                        return WorkflowResult(False, "Setup incomplete.", blocking=True)

                    gen = await self._generate_config_unlocked(force=True)
                    if not gen.success:
                        return gen
                    gate = self.can_run()
                    if not gate.success:
                        return gate

                    # Prepare and verify this scheduled case independently;
                    # no live or sibling batch root is touched by the task.
                    from foamflow.openfoam.file_system import FileSystem
                    from foamflow.openfoam.solver import findSolver
                    from foamflow.services.local_parallel_service import LocalParallelService
                    from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
                    batch_root = FileSystem.caseRoot()
                    solver_cmd = findSolver()
                    preflight = await LocalParallelService.preflight(
                        self._project.np, batch_root,
                        required_tools=(solver_cmd.executable,),
                        solver_args=[solver_cmd.executable, *solver_cmd.command_args()])
                    if not preflight.valid:
                        return WorkflowResult(False, preflight.summary, blocking=True)
                    if self._project.np > 1:
                        if ParallelWorkspaceService.needs_refresh():
                            prepared = await ParallelWorkspaceService.refresh()
                            if not prepared.success:
                                return WorkflowResult(False, prepared.message, blocking=True)
                        verification = ParallelWorkspaceService.verify_workspace()
                        if not verification.verified:
                            return WorkflowResult(False, verification.message, blocking=True)

                    # Each batch case runs to completion through CaseManager's
                    # batch runner; completion state + evidence flow through the
                    # same path as live (BatchCase.run).
                    await self._case_manager.batchRunOne(case)
                    results.append(case.name)

                return WorkflowResult(True, f"Batch completed: {len(results)} case(s).",
                                      data={"cases": results})
            except Exception as e:
                logger.error(f"run_batch failed: {e}")
                WorkflowStateService.set_run_state(RunState.RUN_FAILED)
                self.run_state_changed.emit(RunState.RUN_FAILED.value)
                return WorkflowResult(False, str(e))

    # ----- Completion handling (see C-3) -----
    @qasync.asyncSlot(bool)
    async def _on_process_ended(self, exit_ok: bool):
        """Handle solver process completion emitted by CaseManager.process_ended."""
        current = self.get_run_state()
        if current in (RunState.STOPPING, RunState.STOPPED):
            state = RunState.STOPPED
        else:
            state = RunState.RUN_COMPLETED if exit_ok else RunState.RUN_FAILED
        WorkflowStateService.set_run_state(state)        # also writes the state trace
        self.run_state_changed.emit(state.value)

        # Parallel solver output remains valuable processor data until the user
        # explicitly reconstructs it.  Record that state without deleting or
        # silently reconstructing anything, including after a stopped/failed run.
        try:
            if self._project.np > 1:
                verification = ParallelWorkspaceService.verify_workspace()
                metadata = WorkflowStateService.load_metadata()
                metadata['parallel_result_state'] = 'PROCESSOR_ONLY'
                if verification.result_times:
                    metadata['parallel_result_times'] = list(verification.result_times)
                WorkflowStateService.save_metadata(metadata)
                WorkflowStateService.write_state_trace()
        except Exception:
            logger.debug('Unable to refresh parallel result metadata', exc_info=True)

        # Clean up WSL PID sidecar files now the process has ended (R6.2 4.4).
        try:
            from foamflow_core.run import cleanup_solver_pid_files
            from foamflow.openfoam.file_system import FileSystem
            root = FileSystem.caseRoot()
            if root:
                cleanup_solver_pid_files(root)
        except Exception:
            logger.debug("Failed to clean up solver PID sidecar files", exc_info=True)

    # ================================================================== #
    #  Domain 5: Evidence & Reporting
    # ================================================================== #
    async def generate_evidence_report(self) -> WorkflowResult:
        from foamflow.services.workflow_evidence_service import WorkflowEvidenceService
        try:
            path = await WorkflowEvidenceService.generate_report()
            return WorkflowResult(True, "Evidence report generated.", data={"path": str(path)})
        except Exception as e:
            return WorkflowResult(False, str(e))

    # ================================================================== #
    #  Domain 6: Solver/Case Queries (for dock widgets)
    # ================================================================== #
    def is_solver_running(self) -> bool:
        try:
            return self._case_manager.isRunning()
        except Exception:
            return False

    def is_solver_ended(self) -> bool:
        try:
            return self._case_manager.isEnded()
        except Exception:
            return False

    def is_solver_active(self) -> bool:
        try:
            return self._case_manager.isActive()
        except Exception:
            return False

    def is_batch_running(self) -> bool:
        try:
            return self._case_manager.isBatchRunning()
        except Exception:
            return False

    def get_case_root(self) -> Optional[Path]:
        return self.caseRoot()

    @classmethod
    def caseRoot(cls) -> Optional[Path]:
        from foamflow.openfoam.file_system import FileSystem
        return FileSystem.caseRoot()

    # ================================================================== #
    #  Domain 6a: FileSystem Queries (narrow wrappers — R6 boundary)
    # ================================================================== #
    def has_poly_mesh(self) -> bool:
        """Check if a polyMesh exists in the current case."""
        try:
            from foamflow.openfoam.file_system import FileSystem
            return FileSystem.hasPolyMesh()
        except Exception:
            return False

    def has_calculation_results(self) -> bool:
        """Check if calculation results exist in the current case."""
        try:
            from foamflow.openfoam.file_system import FileSystem
            return FileSystem.hasCalculationResults()
        except Exception:
            return False

    def get_times(self) -> list:
        """Return list of time directories in the current case."""
        try:
            from foamflow.openfoam.file_system import FileSystem
            from foamflow.services.results.time_directory_service import (
                TimeDirectoryService)
            root = FileSystem.caseRoot()
            return [
                time_name for time_name in TimeDirectoryService.names(root)
                if not WorkflowAPIFacade._is_gui_generated_result_time(root, time_name)
            ]
        except Exception:
            return []

    def get_latest_time(self) -> str:
        """Return the latest time directory name."""
        try:
            times = self.get_times()
            return times[-1] if times else "0"
        except Exception:
            return "0"

    def get_foam_file_path(self) -> Optional[Path]:
        """Return the path to the OpenFOAM case file."""
        try:
            from foamflow.openfoam.file_system import FileSystem
            return FileSystem.foamFilePath()
        except Exception:
            return None

    def get_post_processing_path(self, rname: str) -> Optional[Path]:
        """Return the postProcessing path for a given region."""
        try:
            from foamflow.openfoam.file_system import FileSystem
            return FileSystem.postProcessingPath(rname)
        except Exception:
            return None

    def delete_mesh(self):
        """Delete the mesh from the current case."""
        from foamflow.openfoam.file_system import FileSystem
        FileSystem.deleteMesh()

    async def save_as(self, src: Path, dst: Path, regions: list):
        """Save the current case to a new location (async wrapper)."""
        import asyncio
        from foamflow.openfoam.file_system import FileSystem
        await asyncio.to_thread(FileSystem.saveAs, src, dst, regions)

    @classmethod
    def getFileSystem(cls):
        """Deprecated: Use narrow facade methods instead (has_poly_mesh, get_times, etc.)."""
        import warnings
        warnings.warn(
            "WorkflowAPIFacade.getFileSystem() is deprecated. "
            "Use narrow facade methods (has_poly_mesh, get_times, etc.) instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        from foamflow.openfoam.file_system import FileSystem
        return FileSystem

    def get_regions(self) -> list:
        try:
            from foamflow.coredb import coredb
            return coredb.CoreDB().getRegions()
        except Exception:
            return []

    def get_solver_process(self):
        try:
            return self._case_manager.liveProcess()
        except Exception:
            return None

    def has_restart_time(self) -> bool:
        try:
            return self._latest_restart_time() != '0'
        except Exception:
            return False

    async def load_live_case(self):
        return await self._case_manager.loadLiveCase()

    def delete_calculation_results(self):
        self._case_manager.deleteCalculationResults()

    def clear_cases(self):
        self._case_manager.clearCases()

    # ================================================================== #
    #  Domain 6b: Case Name/Status Queries (Stage 0 / T2)
    # ================================================================== #
    def get_current_case_name(self) -> Optional[str]:
        """Name of the currently loaded case (None for the live case)."""
        try:
            return self._case_manager.currentCaseName()
        except Exception:
            return None

    def get_case_status(self):
        """Current SolverStatus of the active case."""
        try:
            return self._case_manager.status()
        except Exception:
            return None

    def latest_time_to_zero(self):
        """Clear calculation results and notify via result_cleared signal."""
        try:
            self._case_manager.latestTimeToZero()
        except Exception as e:
            logger.error(f"latest_time_to_zero failed: {e}")

    # ================================================================== #
    #  Domain 6c: Lifecycle Mutations (Stage 0 / T3)
    # ================================================================== #
    def cancel_operation(self):
        """Cancel the current case operation (e.g. generation)."""
        try:
            self._case_manager.cancel()
        except Exception as e:
            logger.error(f"cancel_operation failed: {e}")

    def stop_batch_run(self):
        """Stop the current batch run after the current case completes."""
        try:
            self._case_manager.stopBatchRun()
        except Exception as e:
            logger.error(f"stop_batch_run failed: {e}")

    def load_batch_case(self, case):
        """Load a batch case for viewing."""
        try:
            return self._case_manager.loadBatchCase(case)
        except Exception as e:
            logger.error(f"load_batch_case failed: {e}")
            return None

    def remove_case(self, name):
        """Remove a batch case by name."""
        try:
            self._case_manager.removeCase(name)
        except Exception as e:
            logger.error(f"remove_case failed: {e}")

    def remove_invalid_cases(self, valid_cases):
        """Remove batch cases not in valid_cases list."""
        try:
            self._case_manager.removeInvalidCases(valid_cases)
        except Exception as e:
            logger.error(f"remove_invalid_cases failed: {e}")

    async def initialize_case(self):
        """Initialize the live case (setFields etc.)."""
        try:
            await self._case_manager.initialize()
        except Exception as e:
            logger.error(f"initialize_case failed: {e}")
            raise

    async def reload_dynamic_mesh(self):
        """Reload the DynamicMeshService in-memory state from coredb.

        The service caches the dynamicMesh element at project open; callers
        that modify the element directly in coredb (e.g. the tutorial-test
        runner driving SDA motion via add/replace_element) must call this so
        the dynamicMeshDict writer sees the new state. (G-04, 2026-06-12)"""
        try:
            from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
            await DynamicMeshService().load()
        except Exception as e:
            logger.error(f"reload_dynamic_mesh failed: {e}")
            raise

    # Expose the underlying CaseManager for code paths not yet migrated
    # (R6.3/R6.4 — POD-ROM only). They share the same singleton instance.
    @property
    def case_manager(self):
        return self._case_manager

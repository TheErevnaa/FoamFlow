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
    mesh_state_changed = Signal(str)
    config_state_changed = Signal(str)
    run_state_changed = Signal(str)
    progress = Signal(str)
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
        # WB-077/WB-111: Cancel on the progress dialog while run_solver is still
        # preparing the launch (preflight, parallel workspace) used to be lost.
        self._run_cancel_requested = False

        # Import downstream components — facade owns these
        from foamflow.case_manager import CaseManager
        # FF-0252: no Project is needed to build the facade (see _project at the module tail)
        self._case_manager = CaseManager()
        self._project_set = None   # FF-0252: a project handed in (tests); otherwise read live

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
        state = WorkflowStateService.get_run_state()
        if state == RunState.IDLE and self.is_solver_running() is True:
            # A3-05: a project reopened while its solver still runs has no
            # run state in this process; the reconnected live case has.
            return RunState.PARALLEL_RUNNING if self._project.np > 1 else RunState.SERIAL_RUNNING
        return state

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
        from foamflow.services.results.results_service import ResultsService  # W1-B: one list
        return [name for name in ResultsService.instance().times() if name != "0"]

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
    async def run_solver(self, mode: RunMode, force: bool = False) -> WorkflowResult:
        """Run the explicit user-selected workflow through one orchestrator."""
        if self._workflow_lock.locked():
            return WorkflowResult(False, "A workflow operation is already in progress.", blocking=True)

        async with self._workflow_lock:
            self._run_cancel_requested = False
            from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
            from foamflow.openfoam.solver import findSolver
            from foamflow.services.staged_run import launchSolver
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

                # Moving-body remeshing (WP0a.6): when it is on, Run starts the remesh driver, not a solver.
                remesh_on, remesh_resume = self._remesh_dispatch(mode, root)
                if (refused := _control_restore_refusal(mode, root, remesh_on)) is not None: return refused  # noqa: E701 FA-A64-5
                if mode == RunMode.GENERATE_AND_RUN and not remesh_resume:
                    if self.get_mesh_state() == MeshState.NO_MESH:
                        return WorkflowResult(False, "No mesh loaded.", blocking=True)
                    if self.get_setup_state() == SetupState.GUI_INCOMPLETE:
                        return WorkflowResult(False, "Setup incomplete.", blocking=True)
                    generated = await self._generate_config_unlocked(force=force)  # P-A5D-2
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
                    # FRZ-04: the file-tree pass runs in a worker; the state
                    # trace it defers reads CoreDB, so it is written here.
                    edits = await asyncio.to_thread(ManualEditTracker.detect_changes, root)
                    ManualEditTracker.flush_owed_trace()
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
                    raw_latest = FileSystem.latestTime(_restart_parent())
                    latest = self._latest_restart_time()
                    if latest == '0':
                        return WorkflowResult(False, "No restartable latest time exists.", blocking=True)
                    if latest != raw_latest:
                        self.progress.emit(
                            f"Latest time {raw_latest} is incomplete or contains GUI-generated field data; "
                            f"continuing from solver time {latest}...")
                    else:
                        self.progress.emit(f"Continuing from latest time {latest}...")
                    self._patch_runtime_controls(start_from="startTime", start_time=latest)
                elif mode == RunMode.RUN_EXISTING_CASE:
                    self._patch_runtime_controls()

                if remesh_on:
                    return await self._start_remesh_run(mode, root, remesh_resume)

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

                if self._run_cancel_requested:  # WB-077/WB-111
                    return WorkflowResult(False, "Calculation cancelled.")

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
                if self._run_cancel_requested:  # WB-077/WB-111: before launchSolver
                    WorkflowStateService.set_run_state(RunState.STOPPED)
                    self.run_state_changed.emit(RunState.STOPPED.value)
                    return WorkflowResult(False, "Calculation cancelled.")
                # FF-1114q (R11.14 A2.2): the solver writes in the stored format; set here, after
                # decomposition, so processor*/0 and the processor meshes stay ASCII; put back on exit.
                if mode in (RunMode.GENERATE_AND_RUN, RunMode.CONTINUE_LATEST):
                    self._apply_solver_write_format(root)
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
                # STB-16: launchSolver reaps an orphan (wsl.exe, up to 5 s), polls
                # a PID file and starts wsl.exe; run it off the event loop.  Its
                # inputs are read here first: the parallel environment (CoreDB)
                # and the executor (AppSettings, built lazily on first use).
                from foamflow_core.environment_manager import EnvironmentManager
                EnvironmentManager.instance().get_executor()
                parallel_env = parallel.getEnvironment()
                process = await asyncio.to_thread(
                    launchSolver, solver_cmd, case_path, self._project.uuid, parallel_env,
                    log_header=launch_header)
                if not process:
                    _reset_solver_write_format(root, 'launch failed')
                    WorkflowStateService.set_run_state(RunState.RUN_FAILED)
                    self.run_state_changed.emit(RunState.RUN_FAILED.value)
                    return WorkflowResult(False, "Failed to launch solver.")

                # Hand off process to CaseManager for monitoring only. The
                # factory returns a WSLSolverProcess (tracking the inner WSL PID)
                # when running under WSL, else a plain SolverProcess (R6.2 WSL PID).
                from foamflow.solver_status import makeSolverProcessAsync  # P-A5C-4: no GUI-thread sleep
                self._case_manager.setProcess(
                    await makeSolverProcessAsync(process[0], process[1], case_path))
                if self._run_cancel_requested:
                    # WB-077/WB-111: Cancel arrived while the process was starting.
                    # SolverProcess.kill() takes down the whole process tree / group.
                    self._case_manager.kill()
                    WorkflowStateService.set_run_state(RunState.STOPPED)
                    self.run_state_changed.emit(RunState.STOPPED.value)
                    return WorkflowResult(False, "Calculation cancelled.")
                return WorkflowResult(True, "Solver launched.", data={"pid": process[0]})

            except Exception as e:
                logger.error(f"run_solver failed: {e}")
                if not self.is_solver_active():
                    _reset_solver_write_format(_case_root_or_none(), 'launch failed')
                WorkflowStateService.set_run_state(RunState.RUN_FAILED)
                self.run_state_changed.emit(RunState.RUN_FAILED.value)
                return WorkflowResult(False, str(e))

    # ----- Moving-body remeshing run (hooks into run_solver / stop_solver; logic in remesh/run_controller) -----
    @staticmethod
    def _remesh_dispatch(mode: RunMode, root: Path) -> tuple:
        """(remeshing is on for this run, this Run continues an earlier remesh run).

        A fresh Generate & Run reads the project (the case is about to be rewritten); the other modes read the
        case on disk, which is authoritative there. A remesh run that was stopped or interrupted is continued
        by the next Run without regenerating the case, so the remeshed mesh and the written times survive."""
        try:
            from foamflow.services.dynamic_mesh.remesh import run_controller as rc
            on = rc.enabled_in_coredb() if mode == RunMode.GENERATE_AND_RUN else rc.enabled_in_case(root)
            return on, bool(on and rc.can_resume(root))
        except Exception:
            logger.debug("Remesh dispatch check failed", exc_info=True)
            return False, False

    async def _start_remesh_run(self, mode: RunMode, root: Path, resume: bool) -> WorkflowResult:
        """Gate, then start the remesh driver in its own process (not the GUI thread); refuse with named reasons."""
        from foamflow.services.dynamic_mesh.remesh import run_controller as rc, run_gate
        from foamflow.solver_status import SolverProcess
        np = self._project.np
        gate = await asyncio.to_thread(run_gate.check_run, root, np)
        if not gate.ok:
            self.progress.emit(gate.message())
            return WorkflowResult(False, gate.message(), errors=[str(r) for r in gate.refusals], blocking=True)
        if self._run_cancel_requested:  # T3-17: Cancel during the gate; nothing is set aside or launched
            return WorkflowResult(False, "Calculation cancelled.")
        if resume:
            self.progress.emit("Continuing the moving-body remeshing run from its latest time...")
        else:
            moved = rc.set_aside_previous_run(
                root, keep_times=(self.generated_start_time(),) if mode == RunMode.GENERATE_AND_RUN else None)
            if moved:
                self.progress.emit(f"Earlier remesh run set aside in {Path(moved).name}")
        if mode != RunMode.RUN_EXISTING_CASE:
            # FF-1114q: the remesh chunks write in the stored format too; polymesh_io and the field
            # transfer read binary meshes and fields (R11.14 A2.2)
            self._apply_solver_write_format(root)
        WorkflowStateService.set_run_state(RunState.SERIAL_RUNNING)
        self.run_state_changed.emit(self.get_run_state().value)
        self.progress.emit("Launching moving-body remeshing run...")
        try:
            pid, started = await asyncio.to_thread(rc.launch, root, 1)
        except Exception as e:
            _reset_solver_write_format(root, 'remesh launch failed')
            WorkflowStateService.set_run_state(RunState.RUN_FAILED)
            self.run_state_changed.emit(RunState.RUN_FAILED.value)
            return WorkflowResult(False, f"Failed to launch the remesh run: {e}")
        self._case_manager.setProcess(SolverProcess(pid, started))
        if self._run_cancel_requested:
            # T3-17: Cancel arrived while the remesh driver was starting.
            self._case_manager.kill()
            WorkflowStateService.set_run_state(RunState.STOPPED)
            self.run_state_changed.emit(RunState.STOPPED.value)
            return WorkflowResult(False, "Calculation cancelled.")
        return WorkflowResult(True, "Remeshing run launched.", data={"pid": pid, "remesh": True, "resumed": resume})

    def _named_stop_state(self, state: RunState) -> RunState:
        """NAMED_STOP (with the reason and the setting to change published) when the remesh run that just ended
        stopped at a contact / boundary / disk / budget stop; ``state`` unchanged otherwise."""
        try:
            from foamflow.openfoam.file_system import FileSystem
            from foamflow.services.dynamic_mesh.remesh import named_stops, run_controller as rc
            root = FileSystem.caseRoot()
            expl = (named_stops.explain_status(rc.read_status(root))
                    if root and rc.enabled_in_case(root) else None)
            if expl is None:
                return state
            metadata = WorkflowStateService.load_metadata()
            metadata['remesh_named_stop'] = expl.short()
            WorkflowStateService.save_metadata(metadata)
            self.progress.emit(expl.text())
            return RunState.NAMED_STOP
        except Exception:
            logger.debug("Named-stop check failed", exc_info=True)
            return state

    def _remesh_run_active(self) -> bool:
        try:
            from foamflow.openfoam.file_system import FileSystem
            from foamflow.services.dynamic_mesh.remesh import run_controller as rc
            root = FileSystem.caseRoot()
            return bool(root and self.is_solver_active() and rc.read_status(root).get('state') == 'running')
        except Exception:
            return False

    def _apply_solver_write_format(self, root: Path) -> dict:
        """FF-1114q: write the stored /dataWriteFormat into controlDict for the solver run (recorded)."""
        from foamflow.openfoam import solver_write_format
        changed = solver_write_format.apply_for_solver(root)
        if changed:
            metadata = WorkflowStateService.load_metadata()
            metadata["last_control_dict_changes"] = {**metadata.get("last_control_dict_changes", {}), **changed}
            metadata["solver_write_format"] = changed.get("writeFormat")
            WorkflowStateService.save_metadata(metadata)
            self.progress.emit("controlDict launch keys: " + ", ".join(
                f"{key}={value}" for key, value in changed.items()))
        return changed

    def _patch_runtime_controls(self, start_from: str | None = None,
                                start_time: str | None = None,
                                stop_at: str = "endTime"):
        from foamflow.openfoam.control_dict_runtime import patch_control_dict
        from foamflow.openfoam.file_system import FileSystem
        path = FileSystem.caseRoot() / "system" / "controlDict"
        updates = {"stopAt": stop_at, "runTimeModifiable": "yes"}  # FA-A79-16: stopAt is only re-read when it is on (TimeIO.C:194-202)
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
        """Detect result folders overwritten with GUI-generated initial fields.

        `root` is the folder that holds the time directories (the case root,
        or processor0 for a decomposed run).  T3-12: the fields of a
        multi-region case sit in region subfolders of the time directory, so
        those are read too."""
        if time_name == '0':
            return False
        time_dir = root / time_name
        if not time_dir.is_dir():
            return False
        files = []
        for path in time_dir.iterdir():
            if path.is_file():
                files.append(path)
            elif path.is_dir() and path.name not in ('uniform', 'polyMesh'):
                files.extend(p for p in path.iterdir() if p.is_file())
        for path in files:
            try:
                head = _read_header(path)   # GFX-016: bounded, never the whole field file
            except OSError:
                continue
            if b'File generated by PyFoam' in head:
                return True
        return False

    @classmethod
    def _latest_restart_time(cls) -> str:
        from foamflow.openfoam.file_system import FileSystem

        # T3-12: look for the time in the folder the times were listed from
        # (processor0 for a decomposed run), not always the serial root.
        parent = _restart_parent()
        for time_name in reversed(FileSystem.times(parent)):
            if time_name == '0':
                continue
            if not _is_incomplete_restart_time(parent, time_name) and not cls._is_gui_generated_result_time(parent, time_name):  # FA-A78-8
                return time_name
        return '0'

    # ----- Internal unlocked methods (called within an already-held lock) -----
    async def _generate_config_unlocked(self, force: bool = False) -> WorkflowResult:
        """Config generation without acquiring the facade lock."""
        self.progress.emit("Generating configuration...")
        try:
            from foamflow.services.canonical_config_service import CanonicalConfigService
            from foamflow.openfoam.solver import clearFallbackDiagnostics
            clearFallbackDiagnostics()   # STB-10: report only this generate's fallbacks
            res = await CanonicalConfigService.generate_from_gui_state(force=force)
            self.config_state_changed.emit(self.get_config_state().value)
            if res.success:
                warnings = list(getattr(res, 'warnings', []) or [])
                warnings.extend(_solver_fallback_warnings())
                message = "Configuration generated."
                if warnings:
                    message += "\n\nWarnings:\n" + "\n".join(warnings)
                return WorkflowResult(
                    True, message, data={"warnings": warnings})
            return WorkflowResult(False, str(res.errors) + _generation_rollback_note())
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
            ManualEditTracker.flush_owed_trace()   # FRZ-04: trace reads CoreDB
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
        if self._remesh_run_active():
            # the remesh process owns controlDict while it runs: stop at the next chunk boundary via its STOP file
            from foamflow.openfoam.file_system import FileSystem
            from foamflow.services.dynamic_mesh.remesh import run_controller as rc
            rc.request_stop(FileSystem.caseRoot())
            WorkflowStateService.set_run_state(RunState.STOPPING)
            self.run_state_changed.emit(RunState.STOPPING.value)
            self.progress.emit("Stopping at the end of the current chunk...")
            return
        previous = self.get_run_state()
        WorkflowStateService.set_run_state(RunState.STOPPING)
        self.run_state_changed.emit(RunState.STOPPING.value)
        stop_value = "writeNow" if write_now else "noWriteNow"
        try:
            self._patch_runtime_controls(stop_at=stop_value)
        except Exception:
            # A3 P3: the stop request never reached the solver; do not leave
            # the run shown as "Stopping" while it runs on.
            logger.exception("Could not write the stop request to controlDict")
            WorkflowStateService.set_run_state(previous)
            self.run_state_changed.emit(previous.value)
            raise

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
            # A3-04: Cancel (progress dialog) and Stop (page) end the batch.
            self._run_cancel_requested = False
            self._case_manager.resetBatchStop()
            try:
                results = []
                for case in cases:
                    if self._batch_stop_requested():
                        break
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
                    if self._batch_stop_requested():
                        break
                    self._apply_solver_write_format(batch_root)   # FF-1114q
                    try:
                        await self._case_manager.batchRunOne(case)
                    finally:
                        _reset_solver_write_format(batch_root, 'batch case ended')
                    results.append(case.name)

                if self._batch_stop_requested():
                    return WorkflowResult(False, f"Batch stopped after {len(results)} case(s).",
                                          data={"cases": results})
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
        stopped = current in (RunState.STOPPING, RunState.STOPPED)
        state = RunState.STOPPED if stopped else (RunState.RUN_COMPLETED if exit_ok else RunState.RUN_FAILED)
        if state == RunState.RUN_FAILED:
            state = self._named_stop_state(state)          # a remesh run's named stop is not a failure (WP8.4)
        # FF-1114q: the solver has exited (end, stop, crash, kill): the setup tools write ASCII again
        _reset_solver_write_format(_case_root_or_none(), 'solver ended (%s)' % state.value)
        # W1-B (GFX-015): time directories were rewritten; invalidate before the state is published
        _invalidate_results('solver ended (%s)' % state.value)
        WorkflowStateService.set_run_state(state)        # also writes the state trace
        self.run_state_changed.emit(state.value)

        # Parallel solver output remains valuable processor data until the user
        # explicitly reconstructs it.  Record that state without deleting or
        # silently reconstructing anything, including after a stopped/failed run.
        try:
            if self._project.np > 1:
                from foamflow.services.parallel_workspace_service import ParallelWorkspaceService  # T3-18
                verification = ParallelWorkspaceService.verify_workspace()
                metadata = WorkflowStateService.load_metadata()
                metadata['parallel_result_state'] = 'PROCESSOR_ONLY'
                if verification.result_times:
                    metadata['parallel_result_times'] = list(verification.result_times)
                WorkflowStateService.save_metadata(metadata)
                WorkflowStateService.write_state_trace()
        except Exception:
            logger.warning('Unable to refresh parallel result metadata', exc_info=True)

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
            from foamflow.services.results.results_service import ResultsService
            return ResultsService.instance().context().has_solved_result()   # E-25
        except Exception:
            return False

    def get_times(self) -> list:
        """Return list of time directories in the current case."""
        try:
            # W1-B / E-20: the ResultsContext list -- serial root AND
            # processor0, one source of truth for every lister.  GUI-generated
            # times are excluded by ResultsContext through the same bounded
            # header read as _is_gui_generated_result_time (GFX-016), cached
            # per directory mtime so a rescan does not re-read every field.
            from foamflow.services.results.results_service import ResultsService
            return ResultsService.instance().times(include_generated=False)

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
        """Make the latest time 0, move the steady history aside (T3-06); return its folder."""
        try:
            return self._case_manager.latestTimeToZero()
        except Exception as e:
            logger.error(f"latest_time_to_zero failed: {e}", exc_info=True)
            raise   # FF-0253: the failure raises (the operation answers an error); None: nothing moved

    # ================================================================== #
    #  Domain 6c: Lifecycle Mutations (Stage 0 / T3)
    # ================================================================== #
    def cancel_operation(self):
        """Cancel the current case operation (e.g. generation)."""
        self._run_cancel_requested = True
        try:
            self._case_manager.cancel()
            if self._case_manager.isBatchRunning():
                # A3-04: Cancel during a batch stops the case that is running
                # and the cases after it.
                self._case_manager.stopBatchRun()
                self._case_manager.kill()
        except Exception as e:
            logger.error(f"cancel_operation failed: {e}")

    def _batch_stop_requested(self) -> bool:
        return self._run_cancel_requested or self._case_manager.isBatchStopRequested()

    def stop_batch_run(self):
        """Stop the current batch run after the current case completes.
        FA-A64-7: returns the failure text ('' on success) for the caller to show."""
        try:
            self._case_manager.stopBatchRun()
        except Exception as e:
            logger.error(f"stop_batch_run failed: {e}")
            return f"The batch run could not be stopped: {e}"
        return ''

    def load_batch_case(self, case):
        """Load a batch case for viewing."""
        try:
            return self._case_manager.loadBatchCase(case)
        except Exception as e:
            logger.error(f"load_batch_case failed: {e}")
            return None

    def remove_case(self, name):
        """Remove a batch case by name; the failure text ('' on success), FA-A64-7."""
        try:
            self._case_manager.removeCase(name)
        except Exception as e:
            logger.error(f"remove_case failed: {e}")
            return f"The folder of batch case '{name}' could not be removed: {e}"
        return ''

    def remove_invalid_cases(self, valid_cases):
        """Remove batch cases not in valid_cases list; the failure text ('' on success), FA-A64-7.
        FF-0270: an empty list deletes nothing and answers the refusal."""
        if not valid_cases:
            return "No batch case to keep was named: no case folder was removed."
        try:
            self._case_manager.removeInvalidCases(valid_cases)
        except Exception as e:
            logger.error(f"remove_invalid_cases failed: {e}")
            return f"The folders of removed batch cases could not be deleted: {e}"
        return ''

    def remove_invalid_cases_plan(self, valid_cases: list) -> dict:
        """FF-0270: what remove_invalid_cases would do for *valid_cases*: the batch
        case folders it keeps and the ones it deletes (none for an empty list)."""
        names = [str(n) for n in (valid_cases or [])]
        if getattr(self._case_manager, '_project', None) is None:
            _require_project(self)   # FF-0252: no project open -> no_case
        remove = self._case_manager.invalidCaseNames(names)
        return {'keep': sorted(names), 'remove': list(remove), 'refused': not names}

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

    # ================================================================== #
    #  Domain 7: Wave 4 options APIs (API_CONTRACTS §1-§13)
    # ================================================================== #
    def results(self):
        """The Results options API bound to the case open now.

        ``results().context/.reports/.scaffolds/.graphics/.media/.monitors/
        .expressions/.plots``; each sub-API is registered by its owner package
        (foamflow/services/results_api/_base.py).  Qt-widget-free."""
        from foamflow.services.results_api import ResultsOptionsAPI
        return ResultsOptionsAPI.bind()

    def setup_options(self):
        """The Setup options API (``.fields``, ``.boundary_expressions``)."""
        from foamflow.services.setup_api import SetupOptionsAPI
        return SetupOptionsAPI.bind()

    # Expose the underlying CaseManager for code paths not yet migrated
    # (R6.3/R6.4 — POD-ROM only). They share the same singleton instance.
    @property
    def case_manager(self):
        return self._case_manager


# --------------------------------------------------------------------------- #
# W1-B helpers (module level so the class keeps its line numbers)
# --------------------------------------------------------------------------- #
def _read_header(path):
    """GFX-016: at most the first 2 KiB of a field file."""
    from foamflow.services.results.results_context import read_header
    return read_header(path)


def _restart_parent():
    """Where a restart reads its start time: processor0 when it exists, else
    the case root (the solver's own rule; explicit since W1-B made the
    parentless FileSystem.times() the merged ResultsContext list)."""
    from foamflow.openfoam.file_system import FileSystem
    return FileSystem.processorPath(0) or FileSystem.caseRoot()


def _invalidate_results(reason):
    """A run ended: time directories were rewritten -- drop cached blocks and
    the time list (ResultsService.invalidate, scope ALL) before anyone reacts."""
    from foamflow.services.results.results_service import notify_invalidate
    notify_invalidate(reason)


def _solver_fallback_warnings():
    """STB-10: the solver settings that could not be read during this generate
    and fell back to a default, as warnings (they do not block the run)."""
    from foamflow.openfoam.solver import fallbackDiagnostics
    warnings = []
    for d in fallbackDiagnostics():
        warnings.append(
            f"Pre-launch check: {d['what']} could not be read, so the default "
            f"{d['default']!r} was used for the {d['affects']} ({d['error']}).")
    return warnings


# ---- fx4 (P-FX4-1): Generate & Run honours the user's "Overwrite Manual Edits?" answer.
# The Run page asks that question before a fresh run, but run_solver(GENERATE_AND_RUN) regenerated with force=False,
# so after a Yes the generation still refused with REGEN_WARNING and the run never started.  The page now records
# the approval on the facade (ProcessInformationPage._confirmFreshRunRisks seam); the next regeneration inside
# run_solver consumes it, and run_solver always clears it so it never outlives that one call.
_fx4_generate_config_unlocked = WorkflowAPIFacade._generate_config_unlocked
_fx4_run_solver = WorkflowAPIFacade.run_solver


async def _fx4_generate_config_unlocked_approved(self, force: bool = False):
    if getattr(self, '_fx4_regen_approved', False):
        self._fx4_regen_approved = False
        force = True
    return await _fx4_generate_config_unlocked(self, force=force)


async def _fx4_run_solver_scoped(self, mode, force=False):
    try:
        return await _fx4_run_solver(self, mode, force=force)  # keep fx2's force (P-A5D-2)
    finally:
        self._fx4_regen_approved = False


def approve_regeneration_once(self):
    """The user confirmed that regeneration may overwrite the detected manual edits."""
    self._fx4_regen_approved = True


_fx4_generate_config_unlocked_approved.__wrapped__ = _fx4_generate_config_unlocked
_fx4_run_solver_scoped.__wrapped__ = _fx4_run_solver
WorkflowAPIFacade._generate_config_unlocked = _fx4_generate_config_unlocked_approved
WorkflowAPIFacade.run_solver = _fx4_run_solver_scoped
WorkflowAPIFacade.approve_regeneration_once = approve_regeneration_once


def _is_incomplete_restart_time(root: Path, time_name: str) -> bool:
    """FA-A78-8: a time folder the solver cannot start from.

    OpenFOAM 13 starts from controlDict startTime (Time.C:108-110) and
    reads its fields from <case>/<startTime>, and from processorN/<startTime>
    in a parallel run, so the time must hold field files in every
    processor folder and in every region folder the earliest time has.
    An empty folder left by an interrupted write is skipped."""
    import re

    def _has_fields(folder: Path) -> bool:
        return folder.is_dir() and any(p.is_file() for p in folder.iterdir())

    def _regions(folder: Path) -> list:
        return [d.name for d in folder.iterdir()
                if d.is_dir() and d.name not in ('uniform', 'polyMesh')]

    roots = [root]
    if re.fullmatch(r'processor[0-9]+', root.name):
        roots = [p for p in root.parent.iterdir()
                 if p.is_dir() and re.fullmatch(r'processor[0-9]+', p.name)]
    for folder in roots:
        time_dir = folder / time_name
        if not time_dir.is_dir():
            return True
        times = sorted((d.name for d in folder.iterdir() if d.is_dir()
                        and re.fullmatch(r'[-+]?[0-9]*\.?[0-9]+([eE][-+]?[0-9]+)?', d.name)),
                       key=float)
        regions = _regions(folder / times[0]) if times and times[0] != time_name else []
        if regions:
            if not all(_has_fields(time_dir / r) for r in regions):
                return True
        elif not (_has_fields(time_dir)
                  or any(_has_fields(time_dir / r) for r in _regions(time_dir))):
            return True
    return False


def _case_root_or_none():
    try:
        from foamflow.openfoam.file_system import FileSystem
        return FileSystem.caseRoot()
    except Exception:   # noqa: BLE001
        return None


def _reset_solver_write_format(root, source: str) -> None:
    """FF-1114q: put writeFormat ascii back after a solver run FoamFlow set binary for (never raises)."""
    if root is None:
        return
    from foamflow.openfoam import solver_write_format
    solver_write_format.reset_after_solver(root, source)


def _control_restore_refusal(mode, root, remesh_on):
    """FA-A64-5: refuse a plain Run on a controlDict whose temporary entries could not be put back.

    Generate & Run rewrites controlDict, and a remesh run sets its own chunk entries, so neither is refused."""
    if remesh_on or mode == RunMode.GENERATE_AND_RUN:
        return None
    from foamflow.openfoam.control_dict_runtime import restore_failure_message
    message = restore_failure_message(root)
    return None if message is None else WorkflowResult(False, message, blocking=True)


def _generation_rollback_note() -> str:
    """FA-A64-3: name a failed rollback of the previous generated files, with their copy."""
    from foamflow.openfoam.generation_publish import GenerationPublish
    kept = getattr(GenerationPublish, 'lastRollbackFailure', None)
    if not kept:
        return ''
    return (f'\n\nThe previous generated case files could not be restored: the case folder may '
            f'mix old and new files. Their copy is kept in {kept}.')


# --------------------------------------------------------------------------- FF-0252
# The facade used to take Project.instance() in its constructor, which asserts a
# project: every facade operation answered internal_error without a window or
# project. The project is now read when it is used; with none open, a method that
# needs it refuses with NoCaseError (the command layer answers no_case).
def _require_project(self):
    project = getattr(self, '_project_set', None)
    if project is not None:
        return project
    from foamflow.coredb.project import Project
    project = Project._instance
    if project is None:
        from foamflow.services.results_api.errors import NoCaseError
        raise NoCaseError('no project is open')
    return project


def _set_project(self, project):
    self._project_set = project


WorkflowAPIFacade._project = property(_require_project, _set_project)


# --------------------------------------------------------------------------- staged runs
# services/staged_run.py copies the case into the machine and the results back. The facade shows what it says
# and starts no run while the results of an earlier staged run are still missing in the case: they are copied
# back first, and when that fails the run is refused with the place they are in.
async def _resultsOfEarlierRun(self, root) -> WorkflowResult | None:
    from foamflow.services import staged_run
    held = staged_run.record(root)
    if held is None or self.is_solver_active():     # a running solver: run_solver itself answers that
        return None
    self.progress.emit('Copying back the results of the earlier run...')
    if await asyncio.to_thread(staged_run.finish, root):
        return WorkflowResult(False, staged_run.pendingText(staged_run.record(root) or held), blocking=True)
    return None


_runSolverInPlace = WorkflowAPIFacade.run_solver
_runBatchInPlace = WorkflowAPIFacade.run_batch


async def _runSolver(self, mode: RunMode, force: bool = False) -> WorkflowResult:
    from foamflow.openfoam.file_system import FileSystem
    if not self._workflow_lock.locked():
        refused = await _resultsOfEarlierRun(self, FileSystem.caseRoot())
        if refused is not None:
            return refused
    return await _runSolverInPlace(self, mode, force=force)


async def _runBatch(self, cases: list) -> WorkflowResult:
    if cases and not self._workflow_lock.locked():
        for case in cases:
            refused = await _resultsOfEarlierRun(self, getattr(case, 'path', None))
            if refused is not None:
                return refused
    return await _runBatchInPlace(self, cases)


for _staged, _inPlace in ((_runSolver, _runSolverInPlace), (_runBatch, _runBatchInPlace)):
    _staged.__doc__, _staged.__name__, _staged.__wrapped__ = _inPlace.__doc__, _inPlace.__name__, _inPlace
WorkflowAPIFacade.run_solver = _runSolver
WorkflowAPIFacade.run_batch = _runBatch

_initBeforeStaged = WorkflowAPIFacade.__init__


def _initWithStaged(self):
    _initBeforeStaged(self)
    from foamflow.services.staged_run import StagedRuns
    StagedRuns.instance().message.connect(self.progress)


_initWithStaged.__wrapped__ = _initBeforeStaged
WorkflowAPIFacade.__init__ = _initWithStaged


_startRemeshRunInPlace = WorkflowAPIFacade._start_remesh_run


async def _startRemeshRun(self, mode: RunMode, root: Path, resume: bool) -> WorkflowResult:
    from foamflow.services import staged_run
    if staged_run.wanted():
        self.progress.emit('Moving-body remeshing runs in the case folder: it keeps its own working copies in the '
                           'machine, and the staging folder is not used for it.')
    return await _startRemeshRunInPlace(self, mode, root, resume)


_startRemeshRun.__doc__, _startRemeshRun.__wrapped__ = _startRemeshRunInPlace.__doc__, _startRemeshRunInPlace
WorkflowAPIFacade._start_remesh_run = _startRemeshRun


# R11.8 F4 (2026-12-13; appended so no cited line moves, FF-H712): each run records whether a command
# (a job of the command session: local API, MCP) or the window started it (services/run_starter.py); the
# main window keeps the modal end message for a person's run only.
from foamflow.services import run_starter as _runStarter  # noqa: E402

_runStarter.install(WorkflowAPIFacade)


# D-JOBLOST (R11.19 r1119-a; appended so no cited line moves, FF-H712): run_solver answered WorkflowResult(False, ...)
# from a dozen places (preflight, verification, parallel prep, cancel, launch) without a log line, so a refusal that
# nobody read back (nc7h16: the MCP start call timed out, the job ended unread) left no reason anywhere. Every
# refusal or failure is now logged with its reason and kept in the workflow metadata (last_run_refusal), which
# monitoring.failure.get reports as the failure text of a run that never wrote a solver log.
LAST_RUN_REFUSAL_KEY = 'last_run_refusal'
_runSolverUnlogged = WorkflowAPIFacade.run_solver


def _recordRunRefusal(mode, message: str, blocking: bool = False) -> None:
    import time as _time
    try:
        metadata = WorkflowStateService.load_metadata()
        metadata[LAST_RUN_REFUSAL_KEY] = {'mode': getattr(mode, 'value', str(mode)), 'message': str(message),
                                          'blocking': bool(blocking), 'at': _time.strftime('%Y-%m-%d %H:%M:%S')}
        WorkflowStateService.save_metadata(metadata)
    except Exception:   # noqa: BLE001 - the log line above stays the record
        logger.debug('could not keep the run refusal in the workflow metadata', exc_info=True)


def _forgetRunRefusal() -> None:
    try:
        metadata = WorkflowStateService.load_metadata()
        if metadata.pop(LAST_RUN_REFUSAL_KEY, None) is not None:
            WorkflowStateService.save_metadata(metadata)
    except Exception:   # noqa: BLE001
        logger.debug('could not clear the run refusal in the workflow metadata', exc_info=True)


async def _runSolverLogged(self, mode, force: bool = False) -> WorkflowResult:
    try:
        result = await _runSolverUnlogged(self, mode, force)
    except BaseException as exc:
        logger.warning('run_solver(%s) raised: %r', getattr(mode, 'value', mode), exc)
        _recordRunRefusal(mode, f'{type(exc).__name__}: {exc}')
        raise
    if getattr(result, 'success', True):
        _forgetRunRefusal()
    else:
        logger.warning('run_solver(%s) did not launch the solver: %s', getattr(mode, 'value', mode),
                       getattr(result, 'message', ''))
        _recordRunRefusal(mode, getattr(result, 'message', ''), getattr(result, 'blocking', False))
    return result


__import__("functools").update_wrapper(_runSolverLogged, _runSolverUnlogged)
_runSolverLogged.__wrapped__ = _runSolverUnlogged
WorkflowAPIFacade.run_solver = _runSolverLogged


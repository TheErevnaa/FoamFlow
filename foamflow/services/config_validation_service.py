# -*- coding: utf-8 -*-
import asyncio
import logging
import re
import time
from typing import List, Dict, Any, Optional

from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile

from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.solver import findSolver
from foamflow_core.run import launchSolver
from foamflow.services.workflow_state_service import WorkflowStateService, CanonicalConfigState

logger = logging.getLogger(__name__)

SOLVER_FAILURE_RE = re.compile(
    r"FOAM FATAL(?: IO)? ERROR|Floating point exception\s*\(|Segmentation fault|"
    r"core dumped|sigFpe::sigHandler",
    re.IGNORECASE,
)

class ValidationResult:
    def __init__(self, level: int, success: bool, message: str = "", details: Optional[Dict[str, Any]] = None):
        self.level = level
        self.success = success
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "level": self.level,
            "success": self.success,
            "message": self.message,
            "details": self.details
        }

class ConfigValidationService:
    @staticmethod
    def output_has_solver_failure(output: str) -> bool:
        return bool(SOLVER_FAILURE_RE.search(output or ""))

    @staticmethod
    def first_solver_failure(output: str) -> Optional[str]:
        match = SOLVER_FAILURE_RE.search(output or "")
        if not match:
            return None
        start = max(0, match.start() - 200)
        end = min(len(output), match.end() + 500)
        return output[start:end].strip()

    @staticmethod
    def get_mesh_patches() -> List[str]:
        root = FileSystem.caseRoot()
        if not root:
            return []
        
        boundary_path = root / "constant" / "polyMesh" / "boundary"
        constant_dir = root / "constant"
        if not boundary_path.is_file() and constant_dir.is_dir():
            # Check regions
            for d in constant_dir.iterdir():
                if d.is_dir() and (d / "polyMesh" / "boundary").is_file():
                    boundary_path = d / "polyMesh" / "boundary"
                    break

        if not boundary_path.is_file():
            return []

        try:
            with open(boundary_path, "r", encoding="utf-8") as f:
                content = f.read()
            content = re.sub(r"//.*", "", content)
            content = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
            matches = re.findall(r"([a-zA-Z0-9_\-\.]+)\s*\{\s*type", content)
            return matches
        except Exception as e:
            logger.error(f"Failed to parse boundary file: {e}")
            return []

    @classmethod
    async def validate_l0(cls) -> ValidationResult:
        """L0: Check file presence of required OpenFOAM dictionaries and boundary fields."""
        root = FileSystem.caseRoot()
        if not root:
            return ValidationResult(0, False, "No case root loaded.")

        required_system = ["controlDict", "fvSchemes", "fvSolution"]
        missing = []
        for f in required_system:
            if not (root / "system" / f).is_file():
                missing.append(f"system/{f}")

        # Check boundary file
        boundary_path = root / "constant" / "polyMesh" / "boundary"
        has_boundary = boundary_path.is_file()
        constant_dir = root / "constant"
        if not has_boundary and constant_dir.is_dir():
            for d in constant_dir.iterdir():
                if d.is_dir() and (d / "polyMesh" / "boundary").is_file():
                    has_boundary = True
                    break
        if not has_boundary:
            missing.append("constant/polyMesh/boundary")

        # Check initial field presence in 0/
        zero_dir = root / "0"
        if not zero_dir.is_dir():
            missing.append("0/ directory")
        else:
            required_fields = ["U", "p"]
            for rf in required_fields:
                if not (zero_dir / rf).is_file():
                    missing.append(f"0/{rf}")

        if missing:
            return ValidationResult(0, False, f"Missing files/directories: {', '.join(missing)}")
        return ValidationResult(0, True, "All required files are present.")

    @classmethod
    async def validate_l1(cls) -> ValidationResult:
        """L1: Dictionary syntax validation."""
        root = FileSystem.caseRoot()
        if not root:
            return ValidationResult(1, False, "No case root loaded.")

        errors = []
        for f in ("controlDict", "fvSchemes", "fvSolution"):
            path = root / "system" / f
            if path.is_file():
                try:
                    ParsedParameterFile(str(path))
                except Exception as e:
                    errors.append(f"Syntax error in system/{f}: {e}")

        # Check fields in 0
        zero_dir = root / "0"
        if zero_dir.is_dir():
            for f in zero_dir.iterdir():
                if f.is_file() and f.name in ("U", "p", "p_rgh", "T", "k", "epsilon", "omega", "nut"):
                    try:
                        ParsedParameterFile(str(f))
                    except Exception as e:
                        errors.append(f"Syntax error in 0/{f.name}: {e}")

        # L1 expression validation (EXP-D1)
        try:
            from foamflow.base.expression.expression import ExpressionManager
            from foamflow.base.expressions.validation import make_field_resolver, validate
            from foamflow.base.monitor.monitor import MonitorManager
            from foamflow.base.report.report import ReportManager
            
            all_exprs = {str(e.uuid): e for e in ExpressionManager.getExpressions()}
            referenced_ids = set()
            
            # Check monitors
            for monitor in (MonitorManager.getForceMonitors() +
                            MonitorManager.getPointMonitors() +
                            MonitorManager.getSurfaceMonitors() +
                            MonitorManager.getVolumeMonitors() +
                            MonitorManager.getFunctionObjectMonitors()):
                if hasattr(monitor, 'expressionRefs') and monitor.expressionRefs:
                    region = getattr(monitor, 'region', '')
                    for ref in monitor.expressionRefs:
                        if ref in all_exprs:
                            referenced_ids.add(ref)
                            expr = all_exprs[ref]
                            resolver = make_field_resolver(region)
                            v_res = validate(expr.expressionText, resolver, expr.dimensions, expr_id=expr.uuid, name=expr.name)
                            if not v_res.ok:
                                errors.append(f"{monitor.monitorBase.name} uses expression {expr.name}: {v_res.errors[0]} (region {region})")
                                
            # Check reports
            for report in ReportManager.getFunctionObjectReports():
                if report.expressionRefs:
                    region = report.region
                    for ref in report.expressionRefs:
                        if ref in all_exprs:
                            referenced_ids.add(ref)
                            expr = all_exprs[ref]
                            resolver = make_field_resolver(region)
                            v_res = validate(expr.expressionText, resolver, expr.dimensions, expr_id=expr.uuid, name=expr.name)
                            if not v_res.ok:
                                errors.append(f"{report.name} uses expression {expr.name}: {v_res.errors[0]} (region {region})")
                                
            # Warn about unreferenced invalid expressions
            for uuid_str, expr in all_exprs.items():
                if uuid_str not in referenced_ids:
                    resolver = make_field_resolver(getattr(expr, 'region', ''))
                    v_res = validate(expr.expressionText, resolver, expr.dimensions, expr_id=expr.uuid, name=expr.name)
                    if not v_res.ok:
                        logger.warning(f"Unreferenced expression '{expr.name}' is invalid: {v_res.errors[0]}")
                        
        except Exception as e:
            logger.error(f"Error validating expressions in validate_l1: {e}")

        try:
            from foamflow.openfoam.validation.cell_zone_conditions_validator import CellZoneConditionsValidator
            errors.extend(CellZoneConditionsValidator.validate_config())
        except Exception as e:
            logger.error(f"Error validating cell-zone conditions in validate_l1: {e}")

        if errors:
            return ValidationResult(1, False, "; ".join(errors))
        return ValidationResult(1, True, "All dictionaries parsed successfully.")

    @classmethod
    async def validate_l2(cls) -> ValidationResult:
        """L2: Patch/field consistency validation."""
        patches = cls.get_mesh_patches()
        if not patches:
            return ValidationResult(2, False, "No boundary patches found in the mesh.")

        root = FileSystem.caseRoot()
        if not root:
            return ValidationResult(2, False, "No case root loaded.")
        zero_dir = root / "0"
        errors = []

        if zero_dir.is_dir():
            for f in zero_dir.iterdir():
                if f.is_file() and f.name in ("U", "p", "p_rgh", "T", "k", "epsilon", "omega", "nut"):
                    try:
                        pf = ParsedParameterFile(str(f))
                        boundary_field = pf.content.get("boundaryField")
                        if not boundary_field:
                            errors.append(f"Field file 0/{f.name} lacks boundaryField.")
                            continue
                        for p in patches:
                            if p not in boundary_field:
                                errors.append(f"Patch '{p}' missing in boundaryField of 0/{f.name}.")
                    except Exception as e:
                        errors.append(f"Failed to check 0/{f.name}: {e}")

        if errors:
            return ValidationResult(2, False, "; ".join(errors))
        return ValidationResult(2, True, "Patch and field consistency verified.")

    @classmethod
    async def validate_l3_l5(cls, target_level: int) -> ValidationResult:
        """L3-L5 checks involve running solver logic.
        L3: startup check. L4: short run (10 iterations). L5: full Plan 0 budget (200 iterations).
        """
        root = FileSystem.caseRoot()
        if not root:
            return ValidationResult(target_level, False, "No case root loaded.")

        # Resolve command
        try:
            solver_cmd = findSolver()
        except Exception as e:
            return ValidationResult(target_level, False, f"Failed to resolve solver: {e}")

        try:
            from foamflow_core.environment_manager import EnvironmentManager
            env_result = await EnvironmentManager.instance().get_executor().validate()
            if not env_result.valid:
                return ValidationResult(
                    target_level,
                    False,
                    f"OpenFOAM environment validation failed: {env_result.error_message}"
                )
        except Exception as e:
            return ValidationResult(
                target_level,
                False,
                f"OpenFOAM environment validation failed: {e}"
            )

        # Temporarily adjust controlDict to run for minimal steps
        control_dict_path = root / "system" / "controlDict"
        if not control_dict_path.is_file():
            return ValidationResult(target_level, False, "controlDict missing.")

        orig_endTime = None
        orig_stopAt = None
        stop_at_present = False
        try:
            # Load controlDict and backup original values
            cd = ParsedParameterFile(str(control_dict_path))

            # EXP-C3: If any function object has 'type': 'coded', run wmake and WM_PROJECT_DIR checks
            functions = cd.content.get("functions") or {}
            has_coded = False
            for fo_name, fo_dict in functions.items():
                if isinstance(fo_dict, dict) and fo_dict.get('type') == 'coded':
                    has_coded = True
                    break
            
            if has_coded:
                from foamflow_core.environment_manager import EnvironmentManager
                executor = EnvironmentManager.instance().get_executor()
                check_cmd = executor.build_utility_command(
                    'bash',
                    ['-c', 'which wmake && echo "WM_PROJECT_DIR=$WM_PROJECT_DIR"'],
                    root
                )
                try:
                    proc_check = await asyncio.create_subprocess_exec(
                        *check_cmd,
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
                    )
                    stdout_check, stderr_check = await asyncio.wait_for(proc_check.communicate(), timeout=15)
                    if proc_check.returncode != 0:
                        return ValidationResult(
                            target_level,
                            False,
                            "Dynamic compilation via 'coded' function objects is required, but 'wmake' is not found in the OpenFOAM environment. Please ensure dynamic compilation tools are installed inside your OpenFOAM WSL distribution."
                        )
                    
                    stdout_str = stdout_check.decode('utf-8', errors='replace')
                    if "WM_PROJECT_DIR=" not in stdout_str or "WM_PROJECT_DIR=/" not in stdout_str:
                        return ValidationResult(
                            target_level,
                            False,
                            "Dynamic compilation via 'coded' function objects is required, but WM_PROJECT_DIR environment variable is not set correctly in your OpenFOAM environment."
                        )
                except Exception as e:
                    return ValidationResult(
                        target_level,
                        False,
                        f"Failed to verify wmake/OpenFOAM environment for dynamic compilation: {e}"
                    )

            orig_endTime = cd.content.get("endTime")
            stop_at_present = "stopAt" in cd.content
            orig_stopAt = cd.content.get("stopAt", "endTime")

            # Determine steps to run
            if target_level == 3:
                steps = 1
            elif target_level == 4:
                steps = 10
            else:
                steps = 200

            cd["endTime"] = str(steps)
            cd["stopAt"] = "endTime"
            cd.writeFile()
        except Exception as e:
            return ValidationResult(target_level, False, f"Failed to modify controlDict: {e}")

        # Launch the solver as a process
        # Wait, since the solver is launched in casePath, we can call launchSolver.
        # But wait, launchSolver is asynchronous or starts it in background.
        # Let's import ParallelEnvironment
        from foamflow_core.mpi import ParallelEnvironment
        from foamflow.coredb.project import Project
        
        project = Project.instance()
        # Single core for validation
        pe = ParallelEnvironment(1, Project.instance().pType, "")
        
        # Write validation logs
        log_path = root / "workflow_certification" / "logs" / "validate_config.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        
        success = False
        message = ""
        exit_code = "UNKNOWN"
        proc = None
        import psutil

        try:
            # Launch solver
            process_info = launchSolver(solver_cmd, root, project.uuid, pe)
            if not process_info:
                raise RuntimeError("Solver launch returned no process information.")
            pid, create_time = process_info

            # Monitor process completion or failure
            try:
                proc = psutil.Process(pid)
            except psutil.NoSuchProcess:
                # Process already exited before we could attach — treat exit log
                # as the source of truth below (M-12).
                proc = None
            
            # Wait for completion or timeout.
            # L3/L4 are quick checks (1 / 10 steps) but the FIRST run on a cold
            # WSL distro must boot the distro, source the OpenFOAM environment and
            # open the mesh, which alone can take ~30-40s. A 30s budget killed the
            # solver mid-startup (empty logs, "validation failed"). Give cold
            # starts headroom.
            start_t = time.time()
            timeout = 120 if target_level <= 4 else 300

            if proc is not None:
                while time.time() - start_t < timeout:
                    try:
                        if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                            break
                    except psutil.NoSuchProcess:
                        break
                    except psutil.Error:
                        break
                    await asyncio.sleep(0.5)

                try:
                    if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                        proc.kill()
                        exit_code = "KILLED"
                        message = "Process timed out."
                    else:
                        # Reap exit code (guarded — process may already be gone, M-13).
                        try:
                            exit_code = proc.wait(timeout=5)
                        except psutil.NoSuchProcess:
                            exit_code = 0
                        if exit_code in (0, None):
                            success = True
                        else:
                            message = f"Process failed with exit code {exit_code}."
                except psutil.NoSuchProcess:
                    # Disappeared mid-check — fall back to exit-log inspection.
                    success = True
                except psutil.Error as e:
                    message = f"Process state check failed: {e}"
                    
            # Parse stdout/stderr for FOAM FATAL ERROR
            stdout_path = root / "stdout.log"
            stderr_path = root / "stderr.log"
            
            stdout_content = ""
            stderr_content = ""
            if stdout_path.is_file():
                with open(stdout_path, "r", encoding="utf-8", errors="ignore") as f:
                    stdout_content = f.read()
            if stderr_path.is_file():
                with open(stderr_path, "r", encoding="utf-8", errors="ignore") as f:
                    stderr_content = f.read()

            # Append to validation log
            with open(log_path, "a", encoding="utf-8") as val_log:
                val_log.write(f"\n--- Validation L{target_level} run at {time.ctime()} ---\n")
                val_log.write(f"Solver: {solver_cmd.executable} {' '.join(solver_cmd.command_args())}\n")
                val_log.write(f"Exit code: {exit_code}\n")
                val_log.write(f"Stdout summary:\n{stdout_content[-1000:]}\n")
                val_log.write(f"Stderr summary:\n{stderr_content[-1000:]}\n")

            combined_output = stdout_content + stderr_content
            if ConfigValidationService.output_has_solver_failure(combined_output):
                success = False
                message = "OpenFOAM solver failure detected in solver output."
                details = ConfigValidationService.first_solver_failure(combined_output)
                if details:
                    message += f" Details: {details}"
            
            # Residual parsing for L4/L5
            if success and target_level >= 4:
                # Check stdout for residuals: look for "Solving for U" or "Solving for p"
                if not re.search(r"Solving for", stdout_content):
                    success = False
                    message = f"No solver iterations found in output for L{target_level}."
                
                # Check for NaNs
                if re.search(r"\bnan\b|\binf\b", stdout_content, re.IGNORECASE):
                    success = False
                    message = "NaN or Inf values detected in solver output."

        except Exception as e:
            success = False
            message = f"Exception running validation: {e}"
        finally:
            # Under WSL, psutil only sees the outer wsl.exe; kill the inner Linux
            # solver PID too so validation never orphans a solver (R6.2 WSL PID).
            try:
                from foamflow_core.run import (
                    get_solver_backend, read_inner_solver_pid, cleanup_solver_pid_files,
                )
                if get_solver_backend() == 'openfoam_v13':
                    from foamflow_core.environment_manager import EnvironmentManager, WSLExecutor
                    executor = EnvironmentManager.instance().get_executor()
                    if isinstance(executor, WSLExecutor):
                        inner_pid = read_inner_solver_pid(root, timeout=0.5)
                        if inner_pid:
                            prefix = ['wsl.exe']
                            if getattr(executor._config, 'wsl_distro', ''):
                                prefix += ['-d', executor._config.wsl_distro]
                            import subprocess as _sp
                            _sp.run(prefix + ['kill', '-9', str(inner_pid)],
                                    stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, **no_window_kwargs())
                        cleanup_solver_pid_files(root)
            except Exception as e:
                logger.error(f"WSL validation inner-PID cleanup failed: {e}")

            # Never leave a validation solver running/zombie behind (H-2).
            if proc is not None:
                try:
                    if proc.is_running():
                        proc.kill()
                        try:
                            proc.wait(timeout=5)
                        except (psutil.NoSuchProcess, psutil.TimeoutExpired):
                            pass
                except psutil.NoSuchProcess:
                    pass
                except psutil.Error as e:
                    logger.error(f"Failed to clean up validation solver process: {e}")

            # Restore controlDict
            try:
                cd = ParsedParameterFile(str(control_dict_path))
                if orig_endTime is None:
                    cd.content.pop("endTime", None)
                else:
                    cd["endTime"] = orig_endTime
                if stop_at_present:
                    cd["stopAt"] = orig_stopAt
                else:
                    cd.content.pop("stopAt", None)
                cd.writeFile()
            except Exception as e:
                logger.error(f"Failed to restore controlDict: {e}"); _mark_restore_failed(root, e)  # noqa: E702 FA-A64-5

        return ValidationResult(target_level, success, message)

    @classmethod
    async def run_validation(cls, target_level: int = 2) -> List[ValidationResult]:
        """Runs the validation checks up to target_level."""
        await WorkflowStateService.acquire_lock("validate_config")
        try:
            return await cls._run_validation_unlocked(target_level)
        finally:
            WorkflowStateService.release_lock()

    @classmethod
    async def _run_validation_unlocked(cls, target_level: int = 2) -> List[ValidationResult]:
        """Runs the validation checks up to target_level. Caller must hold the workflow lock."""
        results = []

        # Level 0
        l0 = await cls.validate_l0()
        results.append(l0)
        if not l0.success:
            cls._update_config_state(CanonicalConfigState.INVALID)
            return results

        # Level 1
        if target_level >= 1:
            l1 = await cls.validate_l1()
            results.append(l1)
            if not l1.success:
                cls._update_config_state(CanonicalConfigState.INVALID)
                return results

        # Level 2
        if target_level >= 2:
            l2 = await cls.validate_l2()
            results.append(l2)
            if not l2.success:
                cls._update_config_state(CanonicalConfigState.INVALID)
                return results

        # Static checks make the config validated; dynamic checks promote it to approved.
        cls._update_config_state(CanonicalConfigState.VALIDATED)

        # Level 3
        if target_level >= 3:
            l3 = await cls.validate_l3_l5(3)
            results.append(l3)
            if not l3.success:
                cls._update_config_state(CanonicalConfigState.INVALID)
                return results
            metadata = WorkflowStateService.load_metadata()
            metadata["l3_evidence_hash"] = WorkflowStateService.compute_base_config_hash()
            WorkflowStateService.save_metadata(metadata)

        # Level 4
        if target_level >= 4:
            l4 = await cls.validate_l3_l5(4)
            results.append(l4)
            if not l4.success:
                cls._update_config_state(CanonicalConfigState.INVALID)
                return results

        # Level 5
        if target_level >= 5:
            l5 = await cls.validate_l3_l5(5)
            results.append(l5)
            if not l5.success:
                cls._update_config_state(CanonicalConfigState.INVALID)
                return results

        if target_level >= 3:
            cls._update_config_state(CanonicalConfigState.APPROVED)

        return results

    @staticmethod
    def _update_config_state(state: CanonicalConfigState):
        metadata = WorkflowStateService.load_metadata()
        metadata["canonical_config_state"] = state.value
        if state == CanonicalConfigState.APPROVED:
            metadata["approved_config_hash"] = WorkflowStateService.compute_base_config_hash()
        WorkflowStateService.save_metadata(metadata)
        WorkflowStateService.write_state_trace()


def _mark_restore_failed(root, exc) -> None:
    """FA-A64-5: record the failed put-back so the next plain Run is refused with the reason."""
    from foamflow.openfoam.control_dict_runtime import mark_restore_failed
    mark_restore_failed(root, 'the validation run', exc)


# ---- FF-0906 (lane C): L0-L2 validation per region, from constant/regionProperties ------------------------
# A v13 multi-region case (foamMultiRun) names its regions in constant/regionProperties (regions (fluid (a b)
# solid (c)), regionProperties.C); the root system/ holds controlDict (+ fvSolution) only, every region has
# system/<region>/fvSchemes + fvSolution, constant/<region>/polyMesh/boundary and 0/<region>/ fields, and a
# solid region has T but no U or p. The checks above read the root only and stopped at the first region's
# uncompressed boundary. They now judge every region (fluid: U and p; solid: T), and read boundary and fields
# plain or compressed the way v13's IFstream does (<file>, else <file>.gz). Appended so no cited line moves.
try:
    from foamflow.base.field_files import fieldName as _ff_fieldName, fieldPath as _ff_fieldPath
except ImportError:                                      # branch without FF-0809's module: the same two rules
    def _ff_fieldPath(directory, name):
        from pathlib import Path as _P
        for candidate in (_P(directory) / name, _P(directory) / (name + '.gz')):
            if candidate.is_file():
                return candidate
        return None

    def _ff_fieldName(fileName):
        return fileName[:-3] if fileName.endswith('.gz') else fileName

_FF0906_FIELDS = ("U", "p", "p_rgh", "T", "k", "epsilon", "omega", "nut")
_FF0906_REQUIRED = {'fluid': ("U", "p"), 'solid': ("T",)}


def _ff0906_strip(text: str) -> str:
    text = re.sub(r"//.*", "", text)
    return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)


def _ff0906_read(path) -> str:
    import gzip
    data = path.read_bytes()
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    return data.decode('utf-8', errors='replace')


def case_regions(root) -> list:
    """[(region, role)] from constant/regionProperties (plain or .gz); [] for a single-region case."""
    if not root:
        return []
    path = _ff_fieldPath(root / "constant", "regionProperties")
    if path is None:
        return []
    try:
        text = _ff0906_strip(_ff0906_read(path))
    except OSError:
        return []
    m = re.search(r"\bregions\s*\((.*)\)\s*;", text, flags=re.DOTALL)
    if not m:
        return []
    return [(name, role) for role, names in re.findall(r"([A-Za-z_]\w*)\s*\(([^()]*)\)", m.group(1))
            for name in names.split()]


def _ff0906_patches(boundary_dir) -> List[str]:
    path = _ff_fieldPath(boundary_dir, "boundary")
    if path is None:
        return []
    try:
        content = _ff0906_strip(_ff0906_read(path))
        return re.findall(r"([a-zA-Z0-9_\-\.]+)\s*\{\s*type", content)
    except Exception as e:                               # noqa: BLE001 - as the reader it replaces
        logger.error(f"Failed to parse boundary file: {e}")
        return []


def _get_mesh_patches_ff0906(region: Optional[str] = None) -> List[str]:
    """The patches of ``region`` (constant/<region>/polyMesh/boundary); with no region, those of the single
    region, or of every region of a multi-region case."""
    root = FileSystem.caseRoot()
    if not root:
        return []
    if region:
        return _ff0906_patches(root / "constant" / region / "polyMesh")
    regions = case_regions(root)
    if not regions:
        return _ff0906_patches(root / "constant" / "polyMesh")
    out = []
    for rname, _role in regions:
        out.extend(_ff0906_patches(root / "constant" / rname / "polyMesh"))
    return out


ConfigValidationService.get_mesh_patches = staticmethod(_get_mesh_patches_ff0906)
_validate_l0_before_ff0906 = ConfigValidationService.validate_l0
_validate_l1_before_ff0906 = ConfigValidationService.validate_l1
_validate_l2_before_ff0906 = ConfigValidationService.validate_l2


async def _validate_l0_ff0906(cls) -> ValidationResult:
    root = FileSystem.caseRoot()
    regions = case_regions(root)
    if not regions:
        if root and (root / "constant" / "polyMesh").is_dir() and _ff_fieldPath(
                root / "constant" / "polyMesh", "boundary") is not None:
            missing = [f"system/{f}" for f in ("controlDict", "fvSchemes", "fvSolution")
                       if not (root / "system" / f).is_file()]
            zero = root / "0"
            if not zero.is_dir():
                missing.append("0/ directory")
            else:
                missing += [f"0/{f}" for f in ("U", "p") if _ff_fieldPath(zero, f) is None]
            if missing:
                return ValidationResult(0, False, f"Missing files/directories: {', '.join(missing)}")
            return ValidationResult(0, True, "All required files are present.")
        return await _validate_l0_before_ff0906.__func__(cls)
    missing = [] if (root / "system" / "controlDict").is_file() else ["system/controlDict"]
    for rname, role in regions:
        missing += [f"system/{rname}/{f}" for f in ("fvSchemes", "fvSolution")
                    if not (root / "system" / rname / f).is_file()]
        if _ff_fieldPath(root / "constant" / rname / "polyMesh", "boundary") is None:
            missing.append(f"constant/{rname}/polyMesh/boundary")
        zero = root / "0" / rname
        if not zero.is_dir():
            missing.append(f"0/{rname}/ directory")
            continue
        missing += [f"0/{rname}/{f}" for f in _FF0906_REQUIRED.get(role, ()) if _ff_fieldPath(zero, f) is None]
    if missing:
        return ValidationResult(0, False, f"Missing files/directories: {', '.join(missing)}")
    return ValidationResult(0, True, "All required files are present.")


def _ff0906_field_files(zero_dir):
    if not zero_dir.is_dir():
        return []
    return [f for f in sorted(zero_dir.iterdir()) if f.is_file() and _ff_fieldName(f.name) in _FF0906_FIELDS]


async def _validate_l1_ff0906(cls) -> ValidationResult:
    result = await _validate_l1_before_ff0906.__func__(cls)
    root = FileSystem.caseRoot()
    regions = case_regions(root)
    errors = []
    if not regions and root:
        for f in _ff0906_field_files(root / "0"):
            if f.name.endswith('.gz'):
                try:
                    ParsedParameterFile(str(f))
                except Exception as e:                   # noqa: BLE001 - reported as the syntax error it is
                    errors.append(f"Syntax error in 0/{f.name}: {e}")
    for rname, _role in regions:
        for name in ("fvSchemes", "fvSolution"):
            path = root / "system" / rname / name
            if path.is_file():
                try:
                    ParsedParameterFile(str(path))
                except Exception as e:                   # noqa: BLE001
                    errors.append(f"Syntax error in system/{rname}/{name}: {e}")
        for f in _ff0906_field_files(root / "0" / rname):
            try:
                ParsedParameterFile(str(f))
            except Exception as e:                       # noqa: BLE001
                errors.append(f"Syntax error in 0/{rname}/{f.name}: {e}")
    if not errors:
        return result
    if result.success:
        return ValidationResult(1, False, "; ".join(errors))
    return ValidationResult(1, False, "; ".join([result.message] + errors))


def _ff0906_check_fields(zero_dir, label, patches, errors):
    for f in _ff0906_field_files(zero_dir):
        try:
            pf = ParsedParameterFile(str(f))
            boundary_field = pf.content.get("boundaryField")
            if not boundary_field:
                errors.append(f"Field file {label}/{f.name} lacks boundaryField.")
                continue
            for p in patches:
                if p not in boundary_field:
                    errors.append(f"Patch '{p}' missing in boundaryField of {label}/{f.name}.")
        except Exception as e:                           # noqa: BLE001 - as the check it extends
            errors.append(f"Failed to check {label}/{f.name}: {e}")


async def _validate_l2_ff0906(cls) -> ValidationResult:
    root = FileSystem.caseRoot()
    regions = case_regions(root)
    if not regions:
        if not root:
            return ValidationResult(2, False, "No case root loaded.")
        patches = cls.get_mesh_patches()
        if not patches:
            return ValidationResult(2, False, "No boundary patches found in the mesh.")
        errors = []
        _ff0906_check_fields(root / "0", "0", patches, errors)
    else:
        errors = []
        for rname, _role in regions:
            patches = cls.get_mesh_patches(rname)
            if not patches:
                errors.append(f"No boundary patches found in the mesh of region {rname}.")
                continue
            _ff0906_check_fields(root / "0" / rname, f"0/{rname}", patches, errors)
    if errors:
        return ValidationResult(2, False, "; ".join(errors))
    return ValidationResult(2, True, "Patch and field consistency verified.")


ConfigValidationService.validate_l0 = classmethod(_validate_l0_ff0906)
ConfigValidationService.validate_l1 = classmethod(_validate_l1_ff0906)
ConfigValidationService.validate_l2 = classmethod(_validate_l2_ff0906)

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402

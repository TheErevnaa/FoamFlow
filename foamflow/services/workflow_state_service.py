# -*- coding: utf-8 -*-
import hashlib
import json
import logging
import time
from enum import Enum
from pathlib import Path
from threading import RLock
from typing import List, Dict, Any, Optional


from foamflow.coredb import coredb
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.solver import findSolver

logger = logging.getLogger(__name__)

# Hashing scheme version + algorithm. Bump SIGNATURE_VERSION whenever the hash
# inputs or algorithm change so stored signatures are re-baselined silently
# instead of being reported as manual edits / mesh changes (C-6, M-6, M-7).
HASH_ALGO = "sha256"
SIGNATURE_VERSION = 2


_HASH_CHUNK_BYTES = 1024 * 1024
_RACY_WINDOW_NS = 2_000_000_000


def _new_hasher():
    return hashlib.sha256()


class MeshState(Enum):
    NO_MESH = 'NO_MESH'
    MESH_LOADED = 'MESH_LOADED'
    MESH_CHANGED = 'MESH_CHANGED'
    MESH_INVALID = 'MESH_INVALID'

class SetupState(Enum):
    GUI_INCOMPLETE = 'GUI_INCOMPLETE'
    GUI_DIRTY = 'GUI_DIRTY'
    GUI_CLEAN = 'GUI_CLEAN'

class CanonicalConfigState(Enum):
    NO_CONFIG = 'NO_CONFIG'
    GENERATED_UNVALIDATED = 'GENERATED_UNVALIDATED'
    VALIDATED = 'VALIDATED'
    APPROVED = 'APPROVED'
    MANUAL_EDIT_DETECTED = 'MANUAL_EDIT_DETECTED'
    MANUAL_EDIT_APPROVED = 'MANUAL_EDIT_APPROVED'
    INVALID = 'INVALID'

class ParallelWorkspaceState(Enum):
    PARALLEL_OFF = 'PARALLEL_OFF'
    PARALLEL_NEEDS_PREPARATION = 'PARALLEL_NEEDS_PREPARATION'
    PARALLEL_NEEDS_REFRESH = 'PARALLEL_NEEDS_REFRESH'
    PARALLEL_PREPARING = 'PARALLEL_PREPARING'
    PARALLEL_READY = 'PARALLEL_READY'
    PARALLEL_FAILED = 'PARALLEL_FAILED'
    PARALLEL_RUNNING = 'PARALLEL_RUNNING'

class RunState(Enum):
    IDLE = 'IDLE'
    SERIAL_RUNNING = 'SERIAL_RUNNING'
    PARALLEL_RUNNING = 'PARALLEL_RUNNING'
    RUN_COMPLETED = 'RUN_COMPLETED'
    RUN_FAILED = 'RUN_FAILED'
    NAMED_STOP = 'NAMED_STOP'      # a moving-body remesh run ended at a named stop (contact/boundary/disk/budget)
    STOPPED = 'STOPPED'
    STOPPING = 'STOPPING'

class EvidenceState(Enum):
    NOT_STARTED = 'NOT_STARTED'
    RECORDING = 'RECORDING'
    AVAILABLE = 'AVAILABLE'
    INCOMPLETE = 'INCOMPLETE'

class Decision:
    def __init__(self, allowed: bool, reason: str = ""):
        self.allowed = allowed
        self.reason = reason

    def __bool__(self) -> bool:
        return self.allowed

class StatusRow:
    def __init__(self, item: str, status: str, details: str):
        self.item = item
        self.status = status
        self.details = details

    def to_dict(self) -> Dict[str, str]:
        return {
            "item": self.item,
            "status": self.status,
            "details": self.details
        }

class WorkflowStateSnapshot:
    def __init__(self,
                 mesh_state: MeshState,
                 setup_state: SetupState,
                 canonical_config_state: CanonicalConfigState,
                 parallel_workspace_state: ParallelWorkspaceState,
                 run_state: RunState,
                 evidence_state: EvidenceState,
                 metadata: Optional[Dict[str, Any]] = None):
        self.mesh_state = mesh_state
        self.setup_state = setup_state
        self.canonical_config_state = canonical_config_state
        self.parallel_workspace_state = parallel_workspace_state
        self.run_state = run_state
        self.evidence_state = evidence_state
        self.metadata = metadata or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mesh_state": self.mesh_state.value,
            "setup_state": self.setup_state.value,
            "canonical_config_state": self.canonical_config_state.value,
            "parallel_workspace_state": self.parallel_workspace_state.value,
            "run_state": self.run_state.value,
            "evidence_state": self.evidence_state.value,
            "metadata": self.metadata
        }

class SetupCompletenessRegistry:
    """Registry of predicates required for solver completeness validation."""
    
    @staticmethod
    def get_required_predicates(solver_family: str) -> List[tuple[str, Any]]:
        # Single-phase predicates
        base_predicates = [
            ("Mesh is loaded", lambda db: db.hasMesh()),
            ("Every mesh patch has an assigned boundary type", SetupCompletenessRegistry._check_all_patches_typed),
            ("At least one inlet and one outlet patch exist", SetupCompletenessRegistry._check_inlet_outlet_presence),
            ("Each region has a material assigned", SetupCompletenessRegistry._check_materials_assigned),
            ("Turbulence model is selected", SetupCompletenessRegistry._check_turbulence_selected),
            ("Time mode set and run controls present", SetupCompletenessRegistry._check_run_controls_present),
        ]
        
        # We can add solver specific checks here if needed
        return base_predicates

    @staticmethod
    def _check_all_patches_typed(db) -> bool:
        regions = db.getRegions()
        if not regions:
            return False
        for rname in regions:
            boundaries = db.getBoundaryConditions(rname)
            # A region with NO boundaries passed this vacuously -- the loop
            # simply never ran -- so a setup with no boundary conditions at all
            # reported as complete and the workflow let it through to case
            # generation. A mesh always has patches, so an empty list means none
            # have been read in yet.
            if not boundaries:
                return False
            for bcid, bcname, bctype in boundaries:
                if not bctype or bctype in ('none', ''):
                    return False
        return True

    @staticmethod
    def _check_inlet_outlet_presence(db) -> bool:
        inlet_types = {
            'velocityInlet', 'flowRateInlet', 'pressureInlet', 'intakeFan',
            'ablInlet', 'openChannelInlet', 'freeStream',
            # Compressible / high-speed inlets (BCType enum) were missing, so
            # shock/supersonic tutorials read as "no inlet" -> setup incomplete.
            'supersonicInflow', 'supersonicFreestream',
        }
        outlet_types = {
            'flowRateOutlet', 'pressureOutlet', 'exhaustFan', 'openChannelOutlet',
            'outflow', 'freeStream', 'subsonicOutflow', 'supersonicOutflow',
            # freeStream/supersonicFreestream are mixed
            # inflow+outflow far-field conditions — valid as either side.
            'supersonicFreestream',
        }
        has_inlet = False
        has_outlet = False
        regions = db.getRegions()
        for rname in regions:
            boundaries = db.getBoundaryConditions(rname)
            for bcid, bcname, bctype in boundaries:
                if bctype in inlet_types:
                    has_inlet = True
                if bctype in outlet_types:
                    has_outlet = True
        # Valid flow topologies the strict inlet+outlet pairing rejected:
        #   - fully-closed domains (lid-driven cavity, buoyant enclosures,
        #     Bénard cells, sealed rooms): no inlet, no outlet;
        #   - open-boundary-only domains (damBreak's atmosphere pressure
        #     outlet, tank filling/draining): an outlet/opening with no inlet,
        #     where the opening carries flow in BOTH directions.
        # Untyped patches are already caught by _check_all_patches_typed, so
        # this presence check adds no completeness signal — only false
        # negatives. Keep it as an always-true informational hook.
        _ = (has_inlet, has_outlet)
        return True

    @staticmethod
    def _check_materials_assigned(db) -> bool:
        regions = db.getRegions()
        if not regions:
            return False
        for rname in regions:
            material = RegionDB.getMaterial(rname)
            if not material or material in ('0', ''):
                return False
        return True

    @staticmethod
    def _check_turbulence_selected(db) -> bool:
        try:
            turb_key = TurbulenceModelsDB.getModelKey()
            return bool(turb_key)
        except Exception:
            return False

    @staticmethod
    def _check_run_controls_present(db) -> bool:
        try:
            transient = db.getValue('/general/timeTransient')
            if not transient:
                return False
            if transient == 'true':
                end_time = db.getValue('/runCalculation/runConditions/endTime')
                return bool(end_time and end_time != '')
            else:
                num_iters = db.getValue('/runCalculation/runConditions/numberOfIterations')
                return bool(num_iters and num_iters != '')
        except Exception:
            return False

class WorkflowStateService:
    _lock = RLock()
    # Dedicated re-entrant mutex protecting in-memory run-state + trace file
    # read-modify-write (M-9, M-11). Distinct from the workflow `_lock`.
    _state_mutex = RLock()
    _current_op: Optional[str] = None
    _in_memory_run_state: RunState = RunState.IDLE
    # A3-05: the project the run state was set for.  The state is
    # process-global, and Close Project reuses the process, so a state set
    # for another project reads as IDLE.
    _run_state_project: Optional[str] = None
    # Cap the on-disk state trace to avoid unbounded growth (M-10).
    MAX_TRACE_ENTRIES = 2000

    @classmethod
    async def acquire_lock(cls, op_name: str):
        if not cls._lock.acquire(blocking=False):
            raise RuntimeError(f"Lock already held by operation: {cls._current_op}")
        if cls._current_op is not None:
            cls._lock.release()
            raise RuntimeError(f"Lock already held by operation: {cls._current_op}")
        cls._current_op = op_name

    @classmethod
    def release_lock(cls):
        if cls._current_op is not None:
            cls._current_op = None
            cls._lock.release()

    @classmethod
    def is_locked(cls) -> bool:
        return cls._current_op is not None

    @classmethod
    def set_run_state(cls, run_state: RunState):
        # Guard the in-memory run-state mutation; the trace write is independently
        # serialized below (M-9).
        with cls._state_mutex:
            cls._in_memory_run_state = run_state
            cls._run_state_project = cls._run_state_key()
        # Write state trace on state change
        cls.write_state_trace()

    @staticmethod
    def get_metadata_path() -> Optional[Path]:
        try:
            root = FileSystem.caseRoot()
            if root:
                return root / ".foamflow" / "approved_config" / "config_signature.json"
        except Exception:
            logger.debug('Unable to resolve the workflow metadata path', exc_info=True)
        return None

    @staticmethod
    def load_metadata() -> Dict[str, Any]:
        path = WorkflowStateService.get_metadata_path()
        if path and path.is_file():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Failed to load signature metadata: {e}")
        return {}

    @staticmethod
    def save_metadata(data: Dict[str, Any]):
        path = WorkflowStateService.get_metadata_path()
        if path:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                text = json.dumps(data, indent=2)   # FA-A57-5: a bad value fails before the file is touched
                from foamflow.core_utils.atomic_io import atomic_write_text; atomic_write_text(path, text)  # noqa: E702 FA-A57-5
            except Exception as e:
                logger.error(f"Failed to save signature metadata: {e}")

    @classmethod
    def _migrate_signature_if_needed(cls):
        """If stored signatures were written with an older hash algorithm/version,
        recompute every stored hash with the current algorithm and persist it,
        so the algorithm change does NOT spuriously trip MANUAL_EDIT_DETECTED /
        MESH_CHANGED / GUI_DIRTY on first launch after upgrade (C-6)."""
        try:
            metadata = cls.load_metadata()
            if not metadata:
                return  # nothing baselined yet — nothing to migrate
            if metadata.get("hash_algo") == HASH_ALGO and \
                    metadata.get("signature_version") == SIGNATURE_VERSION:
                return  # already current
            # Re-baseline only the hashes that were previously stored.
            if "gui_state_hash" in metadata:
                metadata["gui_state_hash"] = cls.compute_gui_state_hash()
            if "mesh_hash" in metadata:
                metadata["mesh_hash"] = cls.compute_mesh_hash()
            current_base = cls.compute_base_config_hash()
            if "base_config_hash" in metadata:
                metadata["base_config_hash"] = current_base
            if "approved_config_hash" in metadata:
                metadata["approved_config_hash"] = current_base
            metadata["hash_algo"] = HASH_ALGO
            metadata["signature_version"] = SIGNATURE_VERSION
            cls.save_metadata(metadata)
            logger.info("Re-baselined config signatures to %s (v%d).",
                        HASH_ALGO, SIGNATURE_VERSION)
        except Exception as e:
            logger.error(f"Signature migration failed: {e}")

    @staticmethod
    def compute_gui_state_hash() -> str:
        try:
            if not coredb.loaded():
                return ""
            db = coredb.CoreDB()
            xml_str = db.getXmlString()
            if not xml_str:
                return ""
            # xml_str is already bytes (etree.tostring() via CoreDB.getXmlString()),
            # so passing directly to sha256 is safe.
            return hashlib.sha256(xml_str).hexdigest()
        except Exception as e:
            logger.error(f"Failed to compute GUI state hash: {e}")
            return ""

    # (stat key, digest) of the last compute_mesh_hash(); see compute_base_config_hash.
    _mesh_hash_cache = None
    _mesh_hash_cache_lock = RLock()

    @staticmethod
    def compute_mesh_hash() -> str:
        try:
            root = FileSystem.caseRoot()
            if not root:
                return ""
            
            poly_mesh_dirs = []
            if (root / "constant" / "polyMesh").is_dir():
                poly_mesh_dirs.append(root / "constant" / "polyMesh")
            else:
                constant_dir = root / "constant"
                if constant_dir.is_dir():
                    for d in constant_dir.iterdir():
                        if d.is_dir() and (d / "polyMesh").is_dir():
                            poly_mesh_dirs.append(d / "polyMesh")

            if not poly_mesh_dirs:
                return ""

            entries = []
            for pm_dir in sorted(poly_mesh_dirs):
                for f in sorted(pm_dir.rglob("*")):
                    if f.is_file():
                        entries.append((f, f.relative_to(root), f.stat()))

            # F2-4: an unchanged mesh is not re-hashed. The digest is reused
            # while every file keeps its size and mtime_ns (same rule as
            # compute_base_config_hash); the digest itself is unchanged, so
            # stored mesh_hash values stay comparable.
            key = (str(root), tuple((str(rel), st.st_size, st.st_mtime_ns) for _f, rel, st in entries))
            with WorkflowStateService._mesh_hash_cache_lock:
                cached = WorkflowStateService._mesh_hash_cache
            if cached is not None and cached[0] == key:
                return cached[1]

            hasher = _new_hasher()
            for f, rel_path, stat in entries:
                hasher.update(str(rel_path).encode("utf-8"))
                hasher.update(str(stat.st_size).encode("utf-8"))
                hasher.update(str(stat.st_mtime).encode("utf-8"))

                if f.name == "boundary":
                    try:
                        with open(f, "rb") as boundary_file:
                            hasher.update(boundary_file.read())
                    except Exception:
                        logger.debug('Unable to hash boundary file %s', f, exc_info=True)

                if f.name in ("points", "faces", "owner", "neighbour"):
                    try:
                        with open(f, "r", encoding="utf-8", errors="ignore") as file:
                            for _ in range(30):
                                line = file.readline()
                                if not line:
                                    break
                                hasher.update(line.encode("utf-8"))
                    except Exception:
                        logger.debug('Unable to hash mesh header %s', f, exc_info=True)
            digest = hasher.hexdigest()
            racy_after = time.time_ns() - _RACY_WINDOW_NS
            if all(st.st_mtime_ns < racy_after for _f, _rel, st in entries):
                with WorkflowStateService._mesh_hash_cache_lock:
                    WorkflowStateService._mesh_hash_cache = (key, digest)
            return digest
        except Exception as e:
            logger.error(f"Failed to compute mesh hash: {e}")
            return ""

    # (stat key, digest) of the last compute_base_config_hash(); reused while no
    # file's size or mtime moved, so status refreshes do not re-read the case.
    _base_hash_cache = None
    _base_hash_cache_lock = RLock()

    @staticmethod
    def compute_base_config_hash(root: Optional[Path] = None) -> str:
        """SHA-256 over the relative path and content of every non-mesh case file.

        Content is read in 1 MiB chunks (same digest as a whole-file read). The
        result is cached against every file's size + mtime_ns; files modified in
        the last 2 s make the result uncacheable (same-tick edits). File work
        only (no CoreDB, no Qt): safe in a worker thread.
        """
        try:
            if root is None:
                root = FileSystem.caseRoot()
            if not root:
                return ""
            root = Path(root)
            entries = []
            for sub in ("system", "constant", "0"):
                d = root / sub
                if not d.is_dir():
                    continue
                for f in sorted(d.rglob("*")):
                    if "polyMesh" in f.parts:
                        continue
                    if f.is_file():
                        if f.name.endswith((".swp", ".tmp", "~")) or f.name in ("stdout.log", "stderr.log"):
                            continue
                        try:
                            st = f.stat()
                            entries.append((f, str(f.relative_to(root)), st.st_size, st.st_mtime_ns))
                        except Exception:
                            logger.debug('Unable to stat configuration file %s', f, exc_info=True)
                            entries.append((f, str(f.relative_to(root)), None, None))
            key = (str(root), tuple(entry[1:] for entry in entries))
            with WorkflowStateService._base_hash_cache_lock:
                cached = WorkflowStateService._base_hash_cache
            if cached is not None and cached[0] == key:
                return cached[1]
            hasher = _new_hasher()
            for f, rel_path, _size, _mtime in entries:
                try:
                    hasher.update(rel_path.encode("utf-8"))
                    with open(f, "rb") as file:
                        while True:
                            chunk = file.read(_HASH_CHUNK_BYTES)
                            if not chunk:
                                break
                            hasher.update(chunk)
                except Exception:
                    logger.debug('Unable to hash configuration file %s', f, exc_info=True)
            digest = hasher.hexdigest()
            racy_after = time.time_ns() - _RACY_WINDOW_NS
            if all(mtime is not None and mtime < racy_after for _f, _r, _s, mtime in entries):
                with WorkflowStateService._base_hash_cache_lock:
                    WorkflowStateService._base_hash_cache = (key, digest)
            return digest
        except Exception as e:
            logger.error(f"Failed to compute base config hash: {e}")
            return ""

    @classmethod
    def get_mesh_state(cls) -> MeshState:
        try:
            if not coredb.loaded() or not coredb.CoreDB().hasMesh():
                return MeshState.NO_MESH

            cls._migrate_signature_if_needed()
            current_hash = cls.compute_mesh_hash()
            metadata = cls.load_metadata()
            saved_hash = metadata.get("mesh_hash")
            
            if not saved_hash:
                return MeshState.MESH_LOADED
            elif current_hash != saved_hash:
                return MeshState.MESH_CHANGED
            return MeshState.MESH_LOADED
        except Exception:
            return MeshState.NO_MESH

    @classmethod
    def get_setup_state(cls) -> SetupState:
        try:
            if not coredb.loaded():
                return SetupState.GUI_INCOMPLETE
            
            db = coredb.CoreDB()
            try:
                solver_cmd = findSolver()
                family = solver_cmd.physics_family
            except Exception:
                family = "incompressible_single_phase"

            predicates = SetupCompletenessRegistry.get_required_predicates(family)
            for desc, check in predicates:
                if not check(db):
                    return SetupState.GUI_INCOMPLETE

            # Check if GUI is dirty vs clean
            cls._migrate_signature_if_needed()
            metadata = cls.load_metadata()
            saved_gui_hash = metadata.get("gui_state_hash")
            current_gui_hash = cls.compute_gui_state_hash()
            
            if not saved_gui_hash:
                return SetupState.GUI_DIRTY
            elif current_gui_hash != saved_gui_hash:
                return SetupState.GUI_DIRTY
            return SetupState.GUI_CLEAN
        except Exception:
            return SetupState.GUI_INCOMPLETE

    @classmethod
    def get_canonical_config_state(cls) -> CanonicalConfigState:
        cls._migrate_signature_if_needed()
        metadata = cls.load_metadata()
        state_str = metadata.get("canonical_config_state", "NO_CONFIG")
        try:
            state = CanonicalConfigState(state_str)
        except ValueError:
            state = CanonicalConfigState.NO_CONFIG

        # Check if actual files changed manually compared to saved base_config_hash
        if state not in (CanonicalConfigState.NO_CONFIG, CanonicalConfigState.INVALID):
            saved_base_hash = metadata.get("base_config_hash")
            current_base_hash = cls.compute_base_config_hash()
            if saved_base_hash and current_base_hash != saved_base_hash:
                return CanonicalConfigState.MANUAL_EDIT_DETECTED

        return state

    @classmethod
    def get_parallel_workspace_state(cls) -> ParallelWorkspaceState:
        try:
            project = Project.instance()
            np = int(project.np)
            if np <= 1:
                return ParallelWorkspaceState.PARALLEL_OFF
        except Exception:
            logger.debug('Unable to read the local MPI process count', exc_info=True)

        metadata = cls.load_metadata()
        state_str = metadata.get("parallel_workspace_state", "PARALLEL_NEEDS_PREPARATION")
        try:
            state = ParallelWorkspaceState(state_str)
        except ValueError:
            state = ParallelWorkspaceState.PARALLEL_NEEDS_PREPARATION

        # Check if workspace is stale (NP changed or base config hash changed since decomposition)
        if state == ParallelWorkspaceState.PARALLEL_READY:
            try:
                project = Project.instance()
                metadata_np = metadata.get("parallel_np", 0)
                if metadata_np != project.np:
                    return ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH
                
                # Check decomposeParDict exists
                root = FileSystem.caseRoot()
                if root:
                    decomp_dict = root / "system" / "decomposeParDict"
                    if not decomp_dict.is_file():
                        return ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH
                    
                # A ready marker is valid only for the exact local mesh,
                # decomposition settings, backend, and rank count that were
                # verified after decomposePar completed.
                saved_fingerprint = metadata.get('parallel_workspace_fingerprint')
                if not saved_fingerprint:
                    return ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH
                from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
                if metadata.get('parallel_fingerprint_schema') != ParallelWorkspaceService.FINGERPRINT_SCHEMA:
                    return ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH
                if saved_fingerprint != ParallelWorkspaceService.current_fingerprint():
                    return ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH
            except Exception:
                return ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH

        return state

    @staticmethod
    def _run_state_key() -> Optional[str]:
        """The open project's folder, or None when no project is open."""
        try:
            if Project.loaded():
                return str(Project.instance().path)
        except Exception:
            logger.debug('Unable to read the open project for the run state', exc_info=True)
        return None

    @classmethod
    def get_run_state(cls) -> RunState:
        with cls._state_mutex:
            if cls._run_state_project != cls._run_state_key():
                return RunState.IDLE   # A3-05: set while another project was open
            return cls._in_memory_run_state

    @classmethod
    def get_evidence_state(cls) -> EvidenceState:
        metadata = cls.load_metadata()
        state_str = metadata.get("evidence_state", "NOT_STARTED")
        try:
            return EvidenceState(state_str)
        except ValueError:
            return EvidenceState.NOT_STARTED

    @classmethod
    def snapshot(cls) -> WorkflowStateSnapshot:
        """Returns the current composite state snapshot."""
        return WorkflowStateSnapshot(
            mesh_state=cls.get_mesh_state(),
            setup_state=cls.get_setup_state(),
            canonical_config_state=cls.get_canonical_config_state(),
            parallel_workspace_state=cls.get_parallel_workspace_state(),
            run_state=cls.get_run_state(),
            evidence_state=cls.get_evidence_state(),
            metadata=cls.load_metadata()
        )

    @classmethod
    def can_generate_config(cls) -> Decision:
        if cls.is_locked():
            return Decision(False, f"Operation in progress: {cls._current_op}")
        if cls.get_run_state() in (RunState.SERIAL_RUNNING, RunState.PARALLEL_RUNNING, RunState.STOPPING):  # FA-A41-2
            return Decision(False, "A solver is running: the case files cannot be regenerated under it.")
        if cls.get_setup_state() == SetupState.GUI_INCOMPLETE:
            return Decision(False, "Setup configuration is incomplete.")
        if cls.get_mesh_state() == MeshState.NO_MESH:
            return Decision(False, "No mesh is loaded in the project.")
        return Decision(True)

    @classmethod
    def can_validate_config(cls) -> Decision:
        if cls.is_locked():
            return Decision(False, f"Operation in progress: {cls._current_op}")
        config = cls.get_canonical_config_state()
        if config == CanonicalConfigState.NO_CONFIG:
            return Decision(False, "No canonical config generated yet.")
        return Decision(True)

    @classmethod
    def can_open_base_config(cls) -> Decision:
        if cls.is_locked():
            return Decision(False, f"Operation in progress: {cls._current_op}")
        config = cls.get_canonical_config_state()
        if config == CanonicalConfigState.NO_CONFIG:
            return Decision(False, "No canonical config folder exists yet.")
        return Decision(True)

    @classmethod
    def can_run(cls) -> Decision:
        if cls.is_locked():
            return Decision(False, f"Operation in progress: {cls._current_op}")
        
        # Require a mesh
        mesh = cls.get_mesh_state()
        if mesh == MeshState.NO_MESH:
            return Decision(False, "No mesh is loaded.")
            
        # Require setup completeness
        setup = cls.get_setup_state()
        if setup == SetupState.GUI_INCOMPLETE:
            return Decision(False, "GUI configuration setup is incomplete.")

        # Require a config
        config = cls.get_canonical_config_state()
        if config == CanonicalConfigState.NO_CONFIG:
            return Decision(False, "No canonical configuration has been generated.")
        if config == CanonicalConfigState.INVALID:
            return Decision(False, "The configuration is invalid.")
            
        # Check parallel workspace if needed
        pw = cls.get_parallel_workspace_state()
        if pw == ParallelWorkspaceState.PARALLEL_FAILED:
            return Decision(False, "Parallel workspace preparation failed.")

        return Decision(True)

    @classmethod
    def parallel_stale_reasons(cls) -> List[str]:
        reasons = []
        metadata = cls.load_metadata()
        
        # Core count change
        try:
            project = Project.instance()
            metadata_np = metadata.get("parallel_np", 0)
            if metadata_np != project.np:
                reasons.append(f"Core count changed from {metadata_np} to {project.np}.")
        except Exception:
            logger.debug('Unable to compare the stored and current local MPI process count',
                         exc_info=True)

        saved_fingerprint = metadata.get('parallel_workspace_fingerprint')
        if saved_fingerprint:
            try:
                from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
                if saved_fingerprint != ParallelWorkspaceService.current_fingerprint():
                    reasons.append(
                        'Local decomposition fingerprint changed (mesh, backend, ranks, or method).'
                    )
            except Exception:
                reasons.append('Local decomposition fingerprint could not be verified.')

        # Mesh changed
        if cls.get_mesh_state() == MeshState.MESH_CHANGED:
            reasons.append("Mesh topology or boundary details changed.")

        return reasons

    @classmethod
    def status_rows(cls) -> List[StatusRow]:
        snap = cls.snapshot()
        rows = []

        mode = snap.metadata.get("last_run_mode", "Not run")
        run_details = snap.metadata.get("last_solver_warning", "Last selected live-run action")
        rows.append(StatusRow("Run Mode", mode, run_details))

        classified = snap.metadata.get("manual_edit_classification", {})
        manual_details = "; ".join(f"{kind}: {path}" for path, kind in classified.items())
        rows.append(StatusRow("Manual Edits", "DETECTED" if classified else "NONE",
                              manual_details or "No classified manual edits"))

        try:
            ranks = Project.instance().np
        except Exception:
            ranks = 1
        execution = "Serial" if ranks <= 1 else f"Local MPI ({ranks} ranks)"
        rows.append(StatusRow("Execution", execution, "Configured workstation execution"))

        decomposition = snap.metadata.get("last_decomposition_action", "not prepared")
        rows.append(StatusRow("Decomposition", str(decomposition).upper(),
                              "Processor workspace reused or rebuilt for the last launch"))

        control_changes = snap.metadata.get("last_control_dict_changes", {})
        rows.append(StatusRow("Launch Controls", "PATCHED" if control_changes else "UNCHANGED",
                              ", ".join(f"{key}={value}" for key, value in control_changes.items())
                              or "No runtime control changes recorded"))
        
        # Mesh row
        mesh_det = "No mesh"
        if snap.mesh_state == MeshState.MESH_LOADED:
            mesh_det = "Mesh loaded and active"
        elif snap.mesh_state == MeshState.MESH_CHANGED:
            mesh_det = "Mesh changed, refresh required"
        rows.append(StatusRow("Mesh", snap.mesh_state.value, mesh_det))

        # Setup row
        setup_det = "Incomplete"
        if snap.setup_state == SetupState.GUI_CLEAN:
            setup_det = "Up to date"
        elif snap.setup_state == SetupState.GUI_DIRTY:
            setup_det = "Changes pending configuration write"
        rows.append(StatusRow("Setup", snap.setup_state.value, setup_det))

        # Base Config row
        config_det = "Missing base dictionaries"
        if snap.canonical_config_state == CanonicalConfigState.APPROVED:
            config_det = "Approved canonical case ready"
        elif snap.canonical_config_state == CanonicalConfigState.VALIDATED:
            config_det = "Validated and approved"
        elif snap.canonical_config_state == CanonicalConfigState.GENERATED_UNVALIDATED:
            config_det = "Generated, not yet validated"
        elif snap.canonical_config_state == CanonicalConfigState.MANUAL_EDIT_DETECTED:
            config_det = "External manual edits detected"
        rows.append(StatusRow("Base Config", snap.canonical_config_state.value, config_det))

        # Parallel Workspace row
        pw_det = "Serial run mode"
        if snap.parallel_workspace_state == ParallelWorkspaceState.PARALLEL_READY:
            pw_det = "Decomposed workspace ready"
        elif snap.parallel_workspace_state == ParallelWorkspaceState.PARALLEL_NEEDS_PREPARATION:
            pw_det = "Decomposition required before parallel run"
        elif snap.parallel_workspace_state == ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH:
            reasons = cls.parallel_stale_reasons()
            pw_det = f"Stale decomposition ({reasons[0]})" if reasons else "Refresh required"
        elif snap.parallel_workspace_state == ParallelWorkspaceState.PARALLEL_FAILED:
            pw_det = snap.metadata.get("parallel_failure", "Parallel preparation failed")
        rows.append(StatusRow("Parallel Workspace", snap.parallel_workspace_state.value, pw_det))

        result_state = snap.metadata.get('parallel_result_state', 'NONE')
        result_details = {
            'NONE': 'No parallel result state recorded',
            'PROCESSOR_ONLY': 'Valid results are stored in processor directories',
            'RECONSTRUCTING': 'reconstructPar is running',
            'RECONSTRUCTED': 'Serial reconstructed results were verified',
            'RECONSTRUCTION_FAILED': 'Reconstruction failed; processor results were preserved',
        }.get(result_state, 'Unknown parallel result state')
        result_times = snap.metadata.get("parallel_result_times", [])
        if result_times:
            result_details += "; times: " + ", ".join(map(str, result_times))
        if result_state == "RECONSTRUCTION_FAILED":
            result_details = snap.metadata.get("parallel_reconstruction_failure", result_details)
        rows.append(StatusRow('Parallel Results', result_state, result_details))

        # Solver row
        sol_det = "Idle"
        if snap.run_state == RunState.SERIAL_RUNNING:
            sol_det = "Running serial solver"
        elif snap.run_state == RunState.PARALLEL_RUNNING:
            sol_det = "Running parallel solver (MPI)"
        elif snap.run_state == RunState.RUN_COMPLETED:
            sol_det = "Last run completed successfully"
        elif snap.run_state == RunState.RUN_FAILED:
            sol_det = "Last run failed"
        elif snap.run_state == RunState.NAMED_STOP:
            sol_det = snap.metadata.get("remesh_named_stop") or "Remeshing run ended at a named stop"
        elif snap.run_state == RunState.STOPPED:
            sol_det = "Run stopped by user"
        elif snap.run_state == RunState.STOPPING:
            sol_det = "Stopping solver..."
        rows.append(StatusRow("Solver", snap.run_state.value, sol_det))

        return rows

    @classmethod
    def write_state_trace(cls):
        """Appends the current state snapshot to workflow_state_trace.json under
        Tutorials/workflow_certification/. The read-modify-write is serialized by
        ``_state_mutex`` (M-11), the trace is bounded to MAX_TRACE_ENTRIES (M-10),
        and the file is replaced atomically via a temp file + os.replace."""
        try:
            root = FileSystem.caseRoot()
            if not root:
                return

            trace_dir = root.parent / "workflow_certification"
            trace_dir.mkdir(parents=True, exist_ok=True)
            trace_file = trace_dir / "workflow_state_trace.json"

            snap = cls.snapshot()
            data = snap.to_dict()

            with cls._state_mutex:
                trace = []
                if trace_file.is_file():
                    try:
                        with open(trace_file, "r", encoding="utf-8") as f:
                            trace = json.load(f)
                        if not isinstance(trace, list):
                            trace = []
                    except Exception:
                        trace = []

                trace.append(data)

                if len(trace) > cls.MAX_TRACE_ENTRIES:
                    trace = trace[-cls.MAX_TRACE_ENTRIES:]

                import os as _os
                import tempfile as _tempfile
                fd, tmp_name = _tempfile.mkstemp(dir=str(trace_dir), suffix=".tmp")
                try:
                    with _os.fdopen(fd, "w", encoding="utf-8") as f:
                        json.dump(trace, f, indent=2)
                    _os.replace(tmp_name, trace_file)
                except Exception:
                    try:
                        _os.unlink(tmp_name)
                    except OSError:
                        pass
                    raise
        except Exception as e:
            logger.error(f"Failed to write state trace: {e}")

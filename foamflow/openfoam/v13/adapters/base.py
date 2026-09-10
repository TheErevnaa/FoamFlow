# -*- coding: utf-8 -*-
from abc import ABC, abstractmethod
from typing import List, Optional, Any
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


def gravity_enabled() -> bool:
    """
    True when the operating-conditions gravity vector is non-zero.

    Used to decide whether buoyancy fields (p_rgh) should be written.
    OpenFOAM 13's 'fluid' solver module switches to the gravity-driven
    (p_rgh) formulation purely on the presence of 0/p_rgh, so writing it
    for non-buoyant cases (e.g. shockTube, forwardStep) makes the solver
    demand div(phid,p_rgh) schemes and fail. Defaults to True on any
    read error to preserve previous behaviour.
    """
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.general_db import GeneralDB
        v = CoreDBReader().getVector(
            GeneralDB.OPERATING_CONDITIONS_XPATH + '/gravity/direction')
        return any(abs(float(c)) > 1e-30 for c in v)
    except Exception:
        return True


def reference_pressure_required() -> bool:
    """True when constant/pRef should be written.

    Buoyant (p_rgh) cases read the reference pressure from pRef, so any
    gravity-driven case needs it. Compressible cases run at an elevated
    absolute reference pressure also ship pRef even without gravity — e.g.
    reverseBurner at 10 bar with g=(0 0 0). The operating-conditions pressure
    defaults to 0 (gauge), so a strictly-positive value is the signal that the
    user pinned a non-atmospheric reference. Returns False on read error so a
    missing/zero pressure never forces a spurious pRef onto gauge cases.
    """
    if gravity_enabled():
        return True
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.general_db import GeneralDB
        # The elevated-reference case only applies to compressible flow, where
        # pressure is absolute. Incompressible pressure is kinematic, so a stray
        # operating pressure must never force a pRef there.
        if not GeneralDB.isCompressible():
            return False
        p = float(CoreDBReader().getValue(
            GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        return p > 0
    except (LookupError, ValueError, TypeError):
        return False


class SolverFamilyAdapter(ABC):
    @property
    @abstractmethod
    def family_key(self) -> str:
        """The identifier of the physics family (e.g. 'incompressible_single_phase')."""
        pass

    @abstractmethod
    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        """Names of the files needed in the constant directory."""
        pass

    @abstractmethod
    def required_system_files(self, spec: CaseSpec) -> List[str]:
        """Names of the files needed in the system directory."""
        pass

    @abstractmethod
    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        """Fields required in 0 directory."""
        pass

    @abstractmethod
    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        """Redundant files that must be cleaned/not written."""
        pass

    @abstractmethod
    def validate(self, spec: CaseSpec) -> List[str]:
        """Perform validations and return list of error messages."""
        pass

    @abstractmethod
    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        """Return custom dictionary file instances (e.g. physicalProperties, thermophysicalTransport)."""
        pass

    @abstractmethod
    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        """Return boundary condition / field files."""
        pass

    def pressure_dimensions(self, spec: CaseSpec, field: str) -> str:
        """Return the dimension string for the pressure field in this solver family."""
        return '[1 -1 -2 0 0 0 0]'

    def total_pressure_bc_fields(self, spec: CaseSpec, region: str) -> dict:
        """Return solver-specific fields (e.g. U and phi) for totalPressure boundary condition."""
        return {}

    def turbulent_intensity_tke_bc_fields(self, spec: CaseSpec, field_name: str) -> dict:
        """Return U and phi overrides for turbulent intensity inlet boundary condition."""
        if '.' in field_name:
            phase_suffix = field_name.split('.', 1)[1]
            return {
                'U': f'U.{phase_suffix}',
                'phi': f'phi.{phase_suffix}'
            }
        return {}

    def required_keywords(self, spec: CaseSpec) -> dict:
        """Return a mapping of filename -> list of dotted keyword paths required in that file.
        Example: {'constant/physicalProperties': ['continuousPhaseName'], 'system/fvSolution': ['PIMPLE']}
        """
        return {}


def check_manifest(adapter: SolverFamilyAdapter, spec: CaseSpec, case_dir: Any) -> List[str]:
    """
    Compare the generated files in case_dir against the adapter's declared manifest.
    Returns a list of error strings detailing discrepancies.
    """
    from pathlib import Path
    case_path = Path(case_dir)
    errors = []
    
    def get_reg_adapter(rname: str) -> SolverFamilyAdapter:
        if spec.physics_family == 'conjugate_heat_transfer' and hasattr(adapter, 'get_region_adapter'):
            return adapter.get_region_adapter(spec, rname)
        return adapter
    
    # 1. Check expected constant files
    for rname in spec.regions:
        reg_adapter = get_reg_adapter(rname)
        req_const = reg_adapter.required_constant_files(spec)
        r_const_dir = case_path / "constant" / rname
        for fname in req_const:
            if not (r_const_dir / fname).is_file():
                errors.append(f"Missing required constant file: constant/{rname}/{fname}")
                
    # 2. Check expected system files
    for rname in spec.regions:
        reg_adapter = get_reg_adapter(rname)
        req_sys = reg_adapter.required_system_files(spec)
        r_sys_dir = case_path / "system" / rname
        for fname in req_sys:
            if fname in ("fvOptions", "fvModels"):
                continue
            if not (r_sys_dir / fname).is_file():
                if len(spec.regions) == 1 and (case_path / "system" / fname).is_file():
                    continue
                errors.append(f"Missing required system file: system/{rname}/{fname}")
                
    # 3. Check expected initial fields
    times = [d.name for d in case_path.glob('[0-9]*') if d.is_dir()]
    time_dir_name = max(times, key=lambda x: float(x)) if times else '0'
    for rname in spec.regions:
        reg_adapter = get_reg_adapter(rname)
        req_fields = reg_adapter.required_initial_fields(spec, rname)
        r_0_dir = case_path / time_dir_name / rname
        for fname in req_fields:
            if not (r_0_dir / fname).is_file():
                errors.append(f"Missing required initial field: {time_dir_name}/{rname}/{fname}")
                
    # 4. Check forbidden files
    for rname in spec.regions:
        reg_adapter = get_reg_adapter(rname)
        forbidden = set(reg_adapter.forbidden_files(spec))
        forbidden.update(["transportProperties", "thermophysicalProperties", "mechanicalProperties", "thermalProperties"])
        
        r_const_dir = case_path / "constant" / rname
        for fname in forbidden:
            if (r_const_dir / fname).exists():
                errors.append(f"Forbidden file exists in constant: constant/{rname}/{fname}")
            r_sys_dir = case_path / "system" / rname
            if (r_sys_dir / fname).exists():
                errors.append(f"Forbidden file exists in system: system/{rname}/{fname}")
            if (case_path / "constant" / fname).exists():
                errors.append(f"Forbidden file exists in constant: constant/{fname}")
                
    return errors


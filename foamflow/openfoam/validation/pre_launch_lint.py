# -*- coding: utf-8 -*-
import os
import asyncio
import json
import datetime
import subprocess
from pathlib import Path
from typing import List

from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow.openfoam.v13.adapters import get_adapter
from foamflow.openfoam.v13.adapters.base import check_manifest
from foamflow_core.environment_manager import EnvironmentManager
from foamflow.openfoam.validation.species_combustion_validator import validate_species_combustion

# Generic capability rule (v46): dynamic-mesh movers whose motion is driven by a
# particular controlDict user-time. Extend as new time-coupled movers are added;
# no per-case or per-solver branching.
MOVER_REQUIRED_USER_TIME = {
    'multiValveEngine': 'engine',   # piston/valve motion is crank-angle driven
}


def _check_mover_user_time() -> List[str]:
    """The selected dynamic-mesh mover must be paired with the user time it needs."""
    from foamflow.coredb import coredb
    from foamflow.coredb.run_calculation_db import RunCalculationDB
    errors: List[str] = []
    db = coredb.CoreDB()
    try:
        mover = db.getValue('/dynamicMesh/moverType')
    except Exception:
        mover = 'none'
    required = MOVER_REQUIRED_USER_TIME.get(mover)
    if required:
        actual = RunCalculationDB.getUserTimeType(db)
        if actual != required:
            errors.append(
                f"Dynamic-mesh mover '{mover}' requires user time '{required}' "
                f"(Run Conditions > Time Control) but it is '{actual}'.")
    return errors


async def pre_launch_lint(spec: CaseSpec, case_dir: Path) -> List[str]:
    """Perform pre-launch validation checks on the generated case directories."""
    errors = []
    
    # 1. Check adapter existence
    adapter = get_adapter(spec.physics_family)
    if not adapter:
        errors.append(f"No solver family adapter found for physics family '{spec.physics_family}'.")
        return errors
        
    # 2. Run adapter.validate(spec)
    try:
        errors.extend(adapter.validate(spec))
    except Exception as e:
        errors.append(f"Adapter validation error: {e}")
        
    # 3. Compare manifest (generated files vs declarations)
    try:
        errors.extend(check_manifest(adapter, spec, case_dir))
    except Exception as e:
        errors.append(f"Manifest validation error: {e}")
        
    # 4. Check required keywords in generated files
    try:
        req_kws = adapter.required_keywords(spec)
        for rel_path, keywords in req_kws.items():
            possible_paths = []
            if len(spec.regions) == 1:
                possible_paths.append(case_dir / rel_path)
                parts = rel_path.split('/', 1)
                if len(parts) == 2:
                    possible_paths.append(case_dir / parts[0] / spec.regions[0] / parts[1])
            else:
                parts = rel_path.split('/', 1)
                if len(parts) == 2:
                    for rname in spec.regions:
                        possible_paths.append(case_dir / parts[0] / rname / parts[1])
                else:
                    possible_paths.append(case_dir / rel_path)

            for p in possible_paths:
                if p.is_file():
                    with open(p, 'r', encoding='utf-8', errors='replace') as f:
                        content = f.read()
                    for kw in keywords:
                        import re
                        if not re.search(r'\b' + re.escape(kw) + r'\b', content):
                            errors.append(f"Required keyword '{kw}' missing in dictionary file '{p.relative_to(case_dir)}'.")
    except Exception as e:
        errors.append(f"Keyword validation error: {e}")

    # 5. Species & combustion validation
    try:
        species_err = validate_species_combustion()
        if species_err:
            errors.append(species_err)
    except Exception as e:
        errors.append(f"Species/combustion validation error: {e}")

    # 5b. Dynamic-mesh mover ↔ user-time consistency (generic capability rule).
    try:
        errors.extend(_check_mover_user_time())
    except Exception as e:
        errors.append(f"Mover/user-time validation error: {e}")

    # 6. Runtime checks (non-root user, writability)
    try:
        executor = EnvironmentManager.instance().get_executor()
        res = await executor.validate()
        if not res.valid:
            errors.append(f"WSL environment verification failed: {res.error_message}")
    except Exception as e:
        errors.append(f"Environment check error: {e}")
        
    return errors

async def write_case_manifest(spec: CaseSpec, case_dir: Path):
    """Write case.foamflow.json manifest file into the generated case directory."""
    from foamflow.coredb.app_settings import AppSettings
    
    # 1. Resolve commit (worker thread — git can be slow and must not block
    #    the Qt/asyncio event loop)
    commit = "unknown"
    try:
        commit = (await asyncio.to_thread(
            subprocess.check_output,
            ["git", "rev-parse", "HEAD"],
            cwd=os.path.dirname(__file__),
            text=True
        )).strip()
    except Exception:
        commit = "500efc32"  # fallback baseline commit

    # 2. Resolve UID if WSL
    uid = 1000
    try:
        executor = EnvironmentManager.instance().get_executor()
        cmd_id = executor._bash_wrapper('id -u')
        proc_id = await asyncio.create_subprocess_exec(
            *cmd_id,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout_id, _ = await asyncio.wait_for(proc_id.communicate(), timeout=5)
        uid = int(stdout_id.decode('utf-8', errors='replace').strip())
    except Exception:
        pass

    # 3. Collect phase qualified fields
    phase_fields = []
    try:
        # Check standard phase materials in CaseSpec
        for rname in spec.regions:
            phase_fields.extend(spec.phase_materials_by_region.get(rname, []))
    except Exception:
        pass

    manifest = {
        "foamflow_version": "1.0.0",
        "openfoam_version": "13",
        "physics_family": spec.physics_family,
        "solver_module": spec.solver_module,
        "wsl_distro": AppSettings.getV13WslDistro(),
        "wsl_user": AppSettings.getV13WslUser(),
        "uid": uid,
        "pressure_form": "kinematic" if spec.physics_family in ("incompressible_single_phase", "dpm_dense_colliding", "dpm_dense_mppic") else "static",
        "phase_qualified_fields": phase_fields,
        "registry_status": "L6_parity_complete",
        "generated_at": datetime.datetime.utcnow().isoformat() + "Z",
        "generator_commit": commit
    }

    manifest_path = case_dir / "case.foamflow.json"
    try:
        with open(manifest_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=4)
    except Exception:
        pass

# -*- coding: utf-8 -*-
import os

class LagrangianCloudFvModelWriter:
    @staticmethod
    def write(case_dir, cloud):
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            from foamflow.openfoam.v13.case_spec import CaseSpec
            spec = CaseSpec.from_db()
            if spec.solver_module == "incompressibleDenseParticleFluid":
                # For incompressible DPM, coupling is explicitly handled by the solver (Fd and Dc),
                # so fvModels clouds model is not used and will fail with thermo error.
                return

        fv_models_path = os.path.join(case_dir, "constant", "fvModels")
        
        # Read or create fvModels
        if os.path.exists(fv_models_path):
            with open(fv_models_path, "r", encoding="utf-8") as f:
                content = f.read()
        else:
            content = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "constant";
    object      fvModels;
}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //
"""
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            continuous_phase = cloud.carrier_phase
            from foamflow.openfoam.v13.case_spec import CaseSpec
            spec = CaseSpec.from_db()
            is_dense = (spec.dpm_type == "dense" or spec.solver_module == "incompressibleDenseParticleFluid")
            if continuous_phase and is_dense:
                u_name = f"U.{continuous_phase}"
                rho_name = f"rho.{continuous_phase}"
            else:
                u_name = "U"
                rho_name = "rho"
            entry = f"""
clouds
{{
    type            clouds;
    libs            ("liblagrangianParcel.so");
    U               {u_name};
    rho             {rho_name};
    clouds          ({cloud.name});
}}
"""
        else:
            entry = f"""
{cloud.name}Source
{{
    type            lagrangianSources;
    active          true;
    cloud           {cloud.name};
}}
"""
        # Ensure we write inside the file
        if entry not in content:
            # Simple append at the end, ensuring it is syntactically correct
            content += entry
            with open(fv_models_path, "w", encoding="utf-8") as f:
                f.write(content)

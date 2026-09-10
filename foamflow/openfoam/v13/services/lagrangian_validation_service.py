# -*- coding: utf-8 -*-
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry

class ValidationError(Exception):
    pass

class LagrangianValidationService:
    @staticmethod
    def validate_config() -> list[str]:
        errors = []
        props = DPMModelManager.properties()
        if not props.enabled:
            return errors

        reg = LagrangianRegistry()
        energy_on = ModelsDB.isEnergyModelOn()
        species_on = hasattr(ModelsDB, 'isSpeciesModelOn') and ModelsDB.isSpeciesModelOn()

        # 1. Cloud-level validations
        for cloud in props.clouds:
            c_type = cloud.cloud_type
            supported_models = reg.get_supported_models(c_type)

            # Energy dependency
            if ("heatTransfer" in supported_models or c_type in ("thermodynamicParcel", "reactingParcel", "reactingMulticomponentParcel")) and not energy_on:
                errors.append(f"Cloud '{cloud.name}' utilizes heat transfer/thermodynamic options but Energy modeling is disabled.")

            # Species dependency
            if ("phaseChange" in supported_models or c_type in ("reactingParcel", "reactingMulticomponentParcel")) and not species_on:
                errors.append(f"Cloud '{cloud.name}' utilizes phase change/reaction options but Species modeling is disabled.")

            # Carrier Region check. A single-region case stores its default
            # region with an EMPTY name (''), while DEFAULT_REGION_NAME is
            # 'region0' and an empty <carrierRegion/> element parses to None —
            # so normalize all three to the canonical default before comparing,
            # otherwise every single-region DPM/cloud case fails validation.
            from foamflow.coredb.coredb_reader import CoreDBReader
            from foamflow.coredb.region_db import DEFAULT_REGION_NAME
            carrier = cloud.carrier_region or DEFAULT_REGION_NAME
            regions = [r or DEFAULT_REGION_NAME for r in CoreDBReader().getRegions()]
            if carrier not in regions:
                errors.append(f"Cloud '{cloud.name}' references carrier region '{cloud.carrier_region}' which does not exist.")

            # Raw override targets check
            for block in cloud.raw_blocks:
                if reg.is_forbidden_target(block.target_file):
                    errors.append(f"Cloud '{cloud.name}' contains a forbidden raw override targeting legacy file '{block.target_file}'.")

        # 2. Solver-level compatibility validations
        resolved_solver = ModelsDB.getResolvedSolverModule() if hasattr(ModelsDB, 'getResolvedSolverModule') else None
        if not resolved_solver:
            # Fallback check on solver executable/name
            from foamflow.openfoam.solver import findSolver
            try:
                solver = findSolver()
                resolved_solver = getattr(solver, 'solver_module', None)
            except Exception:
                pass

        if resolved_solver:
            # Standard single-phase solver module check
            if resolved_solver in ["incompressibleFluid", "isothermalFluid"]:
                # Kinematic clouds only, must be one-way (functionObject).
                #
                # v13 Lagrangian clouds are exempt from BOTH rules. Their type
                # names are a different vocabulary (`kinematicParticleCloud`,
                # not `kinematicParticle`), and coupling is not a solver
                # constraint there but a choice of REGISTRATION PATH: the same
                # cloud class is registered into the fvModel table and the
                # functionObject table by the same pair of macros
                # (cloud_fvModel.H:228, cloud_functionObject.H:173). Applying
                # the legacy rules to them rejected TJunction outright.
                for cloud in props.clouds:
                    if getattr(cloud, 'framework', '') == 'v13Lagrangian':
                        continue
                    if cloud.coupling_mode == "twoWayFvModel":
                        errors.append(f"Solver module '{resolved_solver}' does not support two-way fvModel coupling. Use one-way functionObject instead.")
                    if cloud.cloud_type not in ["kinematicParcel", "kinematicParticle"]:
                        errors.append(f"Solver module '{resolved_solver}' only supports kinematic clouds.")

        # 3. v13 Lagrangian cross-file invariants. Each is a FatalError at run
        # time that no single-file writer can catch on its own.
        for cloud in props.clouds:
            if getattr(cloud, 'framework', '') != 'v13Lagrangian':
                continue
            models = {n: s for n, s in (cloud.lagrangian_models or {}).items()
                      if isinstance(s, dict)}
            if not models:
                errors.append(f"Cloud '{cloud.name}' has no Lagrangian models, so it "
                              f"would construct but never inject a parcel.")
            types = [s.get('type') for s in models.values()]

            # A field's `sources` key indexes the model list by name
            # (CloudStateField.C:85), so an unknown key aborts the run.
            for fdata in (cloud.fields or []):
                for entry in (getattr(fdata, 'source_entries', None) or []):
                    model = entry.get('model')
                    if model and model not in models:
                        errors.append(
                            f"Cloud '{cloud.name}' field '{fdata.name}' takes its "
                            f"source from '{model}', which is not one of its "
                            f"Lagrangian models ({', '.join(sorted(models)) or 'none'}).")

            # turbulentDispersion::postConstruct() aborts on zero or more than
            # one drag model in the same dictionary.
            if 'turbulentDispersion' in types:
                drags = [t for t in types if t and 'Drag' in t]
                if len(drags) != 1:
                    errors.append(
                        f"Cloud '{cloud.name}' uses turbulentDispersion, which "
                        f"requires exactly one drag model; it has {len(drags)}.")

            # The `gravity` model reads constant/g (gravity.C:57). No check is
            # needed: CaseGenerator appends G() unconditionally, so the file is
            # always present.

            # A kinematic cloud has no parcel mass and cannot start without the
            # density ratio; a massive cloud must not carry one.
            needs = reg.v13_needs_rho_by_rhoc(cloud.cloud_type)
            has = 'rhoByRhoc' in (cloud.physical_properties or {})
            if needs and not has:
                errors.append(f"Cloud '{cloud.name}' is a {cloud.cloud_type} and "
                              f"requires a density ratio (rhoByRhoc).")
            elif resolved_solver == "fluid":
                # Supports thermodynamic clouds
                pass

        return errors

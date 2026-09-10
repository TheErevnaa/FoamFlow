# -*- coding: utf-8 -*-
from PySide6.QtCore import QCoreApplication
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.coredb.material_db import MaterialDB

VALID_EXPLICIT_MODELS = {
    'unityLewisEddyDiffusivity',
    'nonUnityLewisEddyDiffusivity',
    'FickianFourier',
    'FickianEddyDiffusivity',
    'MaxwellStefanFourier',
}

def validate_species_combustion(rname: str = '') -> str:
    """Perform pre-generation validation for OpenFOAM v13 species and combustion.
    
    Returns error string if validation fails, or empty string if it passes.
    """
    errors = []
    workflow = SpeciesCombustionModelDB.getWorkflowType()
    if workflow == 'off':
        return ''

    # 1. Mixture Checks
    params = SpeciesCombustionModelDB.getSpeciesTransportParams()
    mixture = params.get('mixtureMaterial')
    if not mixture:
        errors.append(QCoreApplication.translate(
            'SpeciesCombustionValidator',
            'Workflow is active but no mixture material is selected. Choose a mixture material in the Mixture tab.'
        ))
        return '\n'.join(errors)

    species = MaterialDB.getSpecies(mixture)
    if len(species) < 2:
        errors.append(QCoreApplication.translate(
            'SpeciesCombustionValidator',
            'Mixture must contain at least 2 species for transport calculations. Add species to the mixture database.'
        ))

    # 2. Balancing species
    default_sp = params.get('defaultSpecies')
    if not default_sp or default_sp not in species.values():
        errors.append(QCoreApplication.translate(
            'SpeciesCombustionValidator',
            'No valid default balancing species selected. Choose one balancing species from the mixture table.'
        ))

    # 3. Thermophysical transport mode checks
    transport_mode = params.get('thermophysicalTransportMode', 'openfoamDefault')
    if transport_mode == 'explicit':
        model = params.get('thermophysicalTransportModel', '')
        if model not in VALID_EXPLICIT_MODELS:
            errors.append(QCoreApplication.translate(
                'SpeciesCombustionValidator',
                f'Invalid thermophysical transport model "{model}". Select a valid model from the available options.'
            ))
        
        prt = params.get('Prt', 0.85)
        sct = params.get('Sct', 0.7)
        if prt <= 0:
            errors.append(QCoreApplication.translate(
                'SpeciesCombustionValidator',
                'Prt (turbulent Prandtl number) must be a positive value.'
            ))
        if sct <= 0:
            errors.append(QCoreApplication.translate(
                'SpeciesCombustionValidator',
                'Sct (turbulent Schmidt number) must be a positive value.'
            ))

    # 4. Diffusion model checks
    diff_model = params.get('diffusionModel')
    if diff_model == 'MaxwellStefanFourier':
        pairs = SpeciesCombustionModelDB.getBinaryPairDiffusivities()
        # Verify that all pair combinations exist
        species_names = list(species.values())
        missing_pairs = []
        for i in range(len(species_names)):
            for j in range(i + 1, len(species_names)):
                p1 = f"{species_names[i]}-{species_names[j]}"
                p2 = f"{species_names[j]}-{species_names[i]}"
                if p1 not in pairs and p2 not in pairs:
                    missing_pairs.append(p1)
        if missing_pairs:
            errors.append(QCoreApplication.translate(
                'SpeciesCombustionValidator',
                f"Maxwell-Stefan requires binary pair diffusivities for all species pairs. Missing: {', '.join(missing_pairs)}."
            ))

    # 5. Reaction mechanism checks for reacting workflows
    if workflow == 'reactingMulticomponent':
        chem_params = SpeciesCombustionModelDB.getChemistryParams()
        if chem_params.get('enabled', False):
            try:
                mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
                mech_mode = mech_params.get('mode', 'none')
                if mech_mode == 'none':
                    errors.append(QCoreApplication.translate(
                        'SpeciesCombustionValidator',
                        'Chemistry is enabled but no reaction mechanism is configured. '
                        'Configure a reaction mechanism in the Combustion & Chemistry tab.'
                    ))
                elif mech_mode == 'externalOpenFOAM':
                    ext_files = SpeciesCombustionModelDB.getExternalDataFiles()
                    if 'reactions' not in ext_files:
                        errors.append(QCoreApplication.translate(
                            'SpeciesCombustionValidator',
                            'External reaction mechanism mode requires a reaction file. '
                            'Select an external reaction file in the Combustion & Chemistry tab.'
                        ))
            except Exception:
                pass  # Reaction mechanism section may not exist yet

            # C1: numeric/enum sanity for the chemistry integrator
            init_dt = chem_params.get('initialChemicalTimeStep')
            max_dt = chem_params.get('maxChemicalTimeStep')
            try:
                if init_dt is not None and float(init_dt) <= 0:
                    errors.append(QCoreApplication.translate(
                        'SpeciesCombustionValidator',
                        'Initial chemical time step must be positive.'))
                if max_dt is not None and float(max_dt) <= 0:
                    errors.append(QCoreApplication.translate(
                        'SpeciesCombustionValidator',
                        'Maximum chemical time step must be positive.'))
                if (init_dt is not None and max_dt is not None
                        and float(max_dt) < float(init_dt)):
                    errors.append(QCoreApplication.translate(
                        'SpeciesCombustionValidator',
                        'Maximum chemical time step must be >= initial chemical time step.'))
            except (ValueError, TypeError):
                errors.append(QCoreApplication.translate(
                    'SpeciesCombustionValidator',
                    'Chemical time steps must be numeric.'))

            solver = chem_params.get('solver')
            if solver and solver not in ('ode', 'EulerImplicit', 'none'):
                errors.append(QCoreApplication.translate(
                    'SpeciesCombustionValidator',
                    f'Unsupported chemistry solver "{solver}". '
                    'Expected one of: ode, EulerImplicit, none.'))
            # FF-0062. The whitelist used to accept 'TDAC', 'standard' and
            # 'none', and the MESSAGE recommended two of them. v13 registers
            # exactly one method type -- `chemistryModel` -- and measured
            # end-to-end (tools/exhaustive_validation/chemistry_method_probe.py,
            # control first) `TDAC` and a nonsense value abort identically at
            # construction. So a user who typed TDAC was told by the product
            # that TDAC was one of the expected answers, then watched the run
            # stop. `none` is NOT kept: chemistry_properties.py emits `method`
            # unconditionally and defaults it to `chemistryModel`, so there is
            # no omission path for `none` to take. `chemistryReductionMethod`
            # and `chemistryTabulationMethod` DO register more types in v13,
            # but they are different keywords and are not what this selects.
            method = chem_params.get('method')
            if method and method not in ('chemistryModel',):
                errors.append(QCoreApplication.translate(
                    'SpeciesCombustionValidator',
                    f'Unsupported chemistry method "{method}". '
                    'v13 registers one chemistry method type: chemistryModel.'))

    return '\n'.join(errors)

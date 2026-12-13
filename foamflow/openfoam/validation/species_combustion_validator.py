# -*- coding: utf-8 -*-
from PySide6.QtCore import QCoreApplication
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.coredb.material_db import MaterialDB

# RX1-009 (T8-S9): every multicomponent model v13 registers, in some regime
# (fluidMulticomponentThermophysicalTransportModels.C:43-83), from the one table;
# the list here used to lack unityLewisFourier. Which regime applies is checked
# below by species_transport_rules.explicit_model_refusal, the save's own rule.
from foamflow.coredb.species_combustion_model_db import ALL_MULTICOMPONENT_TRANSPORT_MODELS as _ALL_MC
from foamflow.openfoam.validation.species_transport_rules import current_regime, explicit_model_refusal, missing_binary_pairs
VALID_EXPLICIT_MODELS = set(_ALL_MC)

def validate_species_combustion(rname: str = '') -> str:
    """Perform pre-generation validation for OpenFOAM v13 species and combustion.
    
    Returns error string if validation fails, or empty string if it passes.
    """
    errors = []
    workflow = SpeciesCombustionModelDB.getWorkflowType()
    if workflow in ('off', 'premixedXi'):  # premixedXi: no mixture material; T9-R2 B: its Xi profile model
        return '' if workflow == 'off' else _xiProfileModelError()

    # 1. Mixture Checks
    params = SpeciesCombustionModelDB.getSpeciesTransportParams()
    mixture = params.get('mixtureMaterial') or _region_mixture(rname)
    if not mixture:
        errors.append(QCoreApplication.translate(
            'SpeciesCombustionValidator',
            'Workflow is active but no mixture material is selected. Choose a mixture material in the Mixture tab.'
        ))
        return '\n'.join(errors)

    species = MaterialDB.getSpecies(mixture)
    if len(species) < 1:  # SP-014: v13 runs a one-specie mixture (multicomponentThermo.C:84-106)
        errors.append(QCoreApplication.translate(
            'SpeciesCombustionValidator',
            'Mixture contains no species. Add at least one specie to the mixture on Setup > Materials.'
        ))

    # 2. Balancing species
    default_sp = params.get('defaultSpecies') or SpeciesCombustionModelDB.balancingSpecieName(mixture)
    # balancingSpecieName answers the OpenFOAM token (formula naming / an
    # openfoamName override) while getSpecies answers display names; accept
    # either namespace (LWB-069 / WB-195: "No valid default balancing species
    # selected" with "Name species by chemical formula" on).
    known = set(species.values()) | {MaterialDB.getOpenfoamName(mid) for mid in species}
    if not default_sp or default_sp not in known:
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
        errors.extend(r for r in [explicit_model_refusal(model, current_regime())] if r and model in VALID_EXPLICIT_MODELS)  # RX1-009: the regime
        prt = params.get('Prt', 1)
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
    if (transport_mode == 'explicit'  # FF-0063/FF-0140: the case's table
            and SpeciesCombustionModelDB.diffusivityTableKind(params) == 'D'):
        pairs = SpeciesCombustionModelDB.getBinaryPairDiffusivities()
        # Verify that all pair combinations exist
        species_names = list(species.values())
        missing_pairs = []
        missing_pairs += missing_binary_pairs(species_names, pairs)  # RX1-011: one rule, also the writer's
        # FA-RD-14: self pairs too (Fickian.C:204-239). The loop that stood here
        # is validation/species_transport_rules.missing_binary_pairs now, so the
        # thermophysicalTransport writer and this check cannot disagree about
        # which pairs a binary table lacks.
        #
        if missing_pairs:
            errors.append(QCoreApplication.translate(
                'SpeciesCombustionValidator',
                f"Transport model '{params.get('thermophysicalTransportModel') or ''}' requires binary pair diffusivities for all species pairs. Missing: {', '.join(missing_pairs)}."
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
                __import__('logging').getLogger(__name__).debug('reaction mechanism section not present yet', exc_info=True)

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


def _region_mixture(rname: str = '') -> str:
    """The mixture the writers will use when the speciesTransport leaf is empty.

    `constant/physicalProperties`, `constant/speciesThermo` and
    `constant/thermophysicalTransport` all resolve the mixture as
    `params['mixtureMaterial'] or RegionDB.getMaterial(rname)`. An empty leaf is
    therefore not "no mixture": it is the region's own material, and the
    v17->v18 migration writes exactly that empty leaf for every project it
    upgrades. Refusing it here refused cases the writers generate correctly
    (Phase 7 carriers test_156_aachenBomb and test_165_simplifiedSiwek, region
    material `gasMix`). The refusal stands when no region's material is a
    mixture. `rname` is honoured when it names a region; the generator calls
    with '' and then every region is consulted, the first mixture winning.
    """
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    from foamflow.base.material.material import MaterialType
    try:
        regions = coredb.CoreDB().getRegions()
    except (LookupError, AssertionError, AttributeError):
        return ''
    for name in ([rname] if rname in regions else regions):
        try:
            mid = RegionDB.getMaterial(name)
            if mid and MaterialDB.getType(mid) == MaterialType.MIXTURE:
                return mid
        except (LookupError, ValueError, TypeError, AttributeError):
            continue
    return ''


def _xiProfileModelError() -> str:
    """T9-R2 B: the premixed (XiFluid) Xi profile model; the save rule U-XI-PROFILE-MODEL
    (foamflow/commands/save_rules.py) refuses the save with the same text."""
    from foamflow.openfoam.constant.combustion_properties_xi import xiProfileModelError
    return xiProfileModelError()

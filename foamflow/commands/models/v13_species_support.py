# -*- coding: utf-8 -*-
"""T9-P (W4): the OpenFOAM v13 support table (foamflow/openfoam/v13_support.py, kind ``model``) read by
the Species & Combustion operations.

Rows used (``category:value`` per solver module):

* ``species:species:on``: species are solved only where v13 builds a multicomponent thermo
  (multicomponentFluid.C:49, XiFluid.C:49, multiphaseEuler ReactingPhaseModel.C:44);
* ``combustion:<model>``: a combustion model is constructed only in multicomponentFluid
  (multicomponentFluid.C:56) and multiphaseEuler (ReactingPhaseModel.C:44); ``premixed`` is XiFluid;
* ``chemistry_solver:<solver>``: the chemistry solver runs only under a combustion model;
* ``species_transport:<model>``: the multicomponent thermophysical transport models.

The module judged is the one the case would run WITH the settings being saved or offered: species on
and the combustion model they leave, every other setting as stored (``candidate_module``). Turning the
workflow on moves a single-phase case to multicomponentFluid, so the table is never asked about the
module the case runs before the change. A multi-region case (foamMultiRun: each fluid region runs
fluid or multicomponentFluid by coredb/region_solver_rule.py) and an unresolvable state give no
module, and nothing is refused (v13_support: unknown = supported). When the resolver refuses the state
(combustion with multiphase, premixed on an incompressible case: the registry's own conflicts), the
module the other settings select is judged instead, unless that module is a species module, where the
conflict is the registry's and not a module fact.

One decider: ``models.species_combustion.offered`` (:func:`offered`) answers which workflows,
combustion models, zone child models, chemistry solvers and transport models the table accepts, with
the table's reason for each refused one; the dialog greys or hides what it refuses (dialog tail
``_applyV13SpeciesOffer``). ``models.species_combustion.save`` and ``check`` refuse a refused pair with
the same reason (:func:`refusal`), as do ``models.multiphase.save`` (species on, then a family that
has no species) and the generation backstop (setup_api rules ``models.species.module``).
"""
from __future__ import annotations

from typing import Optional

KIND = 'model'
TITLE = 'Species & Combustion'
#: the dialog's workflows (species_combustion_dialog.py _getActiveWorkflowType), 'off' left out
WORKFLOWS = ('nonReactingMulticomponent', 'reactingMulticomponent', 'premixedXi', 'zoneCombustion')
#: the combustion model each workflow is judged with when offered (the Reacting workflow: any of its
#: models; laminar stands for them: the combustion rows agree for every model but premixed)
WORKFLOW_MODEL = {'nonReactingMulticomponent': 'off', 'reactingMulticomponent': 'laminar',
                  'premixedXi': 'premixed', 'zoneCombustion': 'zoneCombustion'}
#: the dialog's combo items (species_combustion_dialog.py combCombo, zoneChildModelCombo,
#: chemSolverEdit); tests/test_t9_p_species_table.py keeps them equal to the dialog
COMBUSTION_MODELS = ('laminar', 'pasr', 'edc', 'diffusion', 'infinitelyFastChemistry', 'fsd',
                     'zoneCombustion', 'premixed')
ZONE_MODELS = ('laminar', 'PaSR', 'EDC', 'diffusion', 'infinitelyFastChemistry')
CHEMISTRY_SOLVERS = ('ode', 'EulerImplicit', 'none')
_SPECIES_MODULES = ('multicomponentFluid', 'XiFluid')
_NO_MODEL = ('', 'off', 'none')


def _transport_models() -> tuple:
    from foamflow.coredb.species_combustion_model_db import ALL_MULTICOMPONENT_TRANSPORT_MODELS
    return tuple(ALL_MULTICOMPONENT_TRANSPORT_MODELS)


def _resolve(species_on: bool, combustion_model: str):
    from foamflow.openfoam.solver import previewSolver
    return previewSolver(species_on=species_on, combustion_model=combustion_model)


def candidate_module(species_on: bool = True, combustion_model: str = 'off') -> str:
    """The v13 solver module the case runs with species ``species_on`` and ``combustion_model``, every
    other setting as stored; '' when unknown (no case, multi-region, or no module resolves)."""
    try:
        cmd = _resolve(species_on, combustion_model or 'off')
    except Exception:                                       # noqa: BLE001 - the registry refuses this state
        if (combustion_model or 'off') in _NO_MODEL:
            return ''
        try:
            cmd = _resolve(species_on, 'off')
        except Exception:                                   # noqa: BLE001 - no module known: no verdict
            return ''
        if getattr(cmd, 'is_multi_run', False) or (cmd.solver_module or '') in _SPECIES_MODULES:
            return ''
        return cmd.solver_module or ''
    if getattr(cmd, 'is_multi_run', False):
        return ''
    return getattr(cmd, 'solver_module', '') or ''


def _reason(module: Optional[str], name: str) -> str:
    if not module:
        return ''
    from foamflow.openfoam import v13_support
    return v13_support.refusal_reason(KIND, module, name)


def species_reason(module: Optional[str]) -> str:
    """The table's reason (with its v13 citation) why ``module`` solves no species; '' = accepted."""
    return _reason(module, 'species:species:on')


def combustion_reason(model: str, module: Optional[str]) -> str:
    if (model or 'off') in _NO_MODEL:
        return ''
    return _reason(module, f'combustion:{model}')


def chemistry_solver_reason(solver: str, module: Optional[str]) -> str:
    return _reason(module, f'chemistry_solver:{solver}') if solver else ''


def transport_reason(model: str, module: Optional[str]) -> str:
    return _reason(module, f'species_transport:{model}') if model else ''


def species_lead(module: str) -> str:
    return (f'Species are not solved here: these settings run the OpenFOAM 13 solver module {module}, which '
            f'has no species. ')


def species_accepted(module: str) -> str:
    return (f' Set the workflow off, or change the settings that select {module} (multiphase, particles, film, '
            f'structural analysis): a single-phase species case runs multicomponentFluid.')


def workflow_refusal(workflow: str) -> str:
    """'' or why ``workflow`` is not accepted (species, then its combustion model)."""
    model = WORKFLOW_MODEL.get(workflow, 'off')
    module = candidate_module(True, model)
    why = species_reason(module)
    if why:
        return species_lead(module) + why + species_accepted(module)
    why = combustion_reason(model, module)
    if why:
        return f'The combustion model {model} is not available with module {module}: {why}'
    return ''


def _stored(db, xpath, default=''):
    try:
        return db.getValue(xpath) or default
    except (LookupError, ValueError, TypeError, AttributeError):
        return default


def refusal(values: dict, db) -> Optional[dict]:
    """The table's refusal of the OK ({field, title, message}) or None: species, combustion model,
    zone child model, chemistry solver, explicit transport model, each on the module these values run."""
    from . import species_combustion as sc
    workflow = values.get('workflow') or 'off'
    if workflow == 'off':
        return None
    model = sc._model_after(values, db)
    if workflow == 'zoneCombustion' or model == 'zoneCombustion':  # FF-0891: on every module, as the writer
        from foamflow.openfoam.v13.combustion_registry import zone_child_refusal
        child = (values.get('zone') or {}).get('model') or _stored(db, f'{sc.COMB_XPATH}/zoneCombustion/model', 'PaSR')
        why = zone_child_refusal(child)
        if why:
            return {'field': 'zone.model', 'title': 'Zone Combustion', 'message': why}
    module = candidate_module(True, model)
    if not module:
        return None
    why = species_reason(module)
    if why:
        return {'field': 'workflow', 'title': TITLE,
                'message': species_lead(module) + why + species_accepted(module)}
    why = combustion_reason(model, module)
    if why:
        return {'field': 'combustion.model', 'title': 'Combustion Model',
                'message': f'The combustion model {model} is not available with module {module}: {why} '
                           f'Choose another workflow or change the settings that select {module}.'}
    if workflow == 'zoneCombustion':
        zone = values.get('zone') or {}
        child = zone.get('model') or _stored(db, f'{sc.COMB_XPATH}/zoneCombustion/model', 'PaSR')
        why = combustion_reason(child, module)
        if why:
            return {'field': 'zone.model', 'title': 'Zone Combustion',
                    'message': f'The zone combustion submodel {child} is not available with module {module}: '
                               f'{why} Choose another submodel.'}
    chem = values.get('chemistry') or {}
    if workflow in sc.REACTING and chem.get('solver'):
        why = chemistry_solver_reason(str(chem['solver']), module)
        if why:
            return {'field': 'chemistry.solver', 'title': 'Chemistry Solver',
                    'message': f'The chemistry solver {chem["solver"]} is not available with module {module}: '
                               f'{why} Choose another solver or workflow.'}
    t = values.get('transport') or {}
    if t and workflow != 'premixedXi':
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
        stored = SCM.getSpeciesTransportParams(db) or {}
        mode = t.get('thermophysicalTransportMode') or stored.get('thermophysicalTransportMode')
        if mode == 'explicit':
            tm = t.get('thermophysicalTransportModel') or stored.get('thermophysicalTransportModel')
            why = transport_reason(str(tm or ''), module)
            if why:
                return {'field': 'transport.thermophysicalTransportModel', 'title': 'Thermophysical Transport',
                        'message': f'The transport model {tm} is not available with module {module}: {why} '
                                   f'Choose another model, or the OpenFOAM default.'}
    return None


def _split(names, reason_of) -> tuple:
    reasons = {n: reason_of(n) for n in names}
    return [n for n in names if not reasons[n]], {n: r for n, r in reasons.items() if r}


def offered() -> dict:
    """``models.species_combustion.offered``: per part, the values the table accepts on the module the
    case would run with them, and the refused ones with the table's reason."""
    modules = {wf: candidate_module(True, WORKFLOW_MODEL[wf]) for wf in WORKFLOWS}
    out = {'modules': modules}
    out['workflows'], out['refused_workflows'] = _split(WORKFLOWS, workflow_refusal)
    out['combustion_models'], out['refused_combustion_models'] = _split(
        COMBUSTION_MODELS, lambda m: combustion_reason(m, candidate_module(True, m)))
    zone_module = modules['zoneCombustion']
    out['zone_models'], out['refused_zone_models'] = _split(
        ZONE_MODELS, lambda m: combustion_reason(m, zone_module))
    reacting = modules['reactingMulticomponent']
    out['chemistry_solvers'], out['refused_chemistry_solvers'] = _split(
        CHEMISTRY_SOLVERS, lambda s: chemistry_solver_reason(s, reacting))
    species = modules['nonReactingMulticomponent']
    out['transport_models'], out['refused_transport_models'] = _split(
        _transport_models(), lambda m: transport_reason(m, species))
    return out


def operation():
    from ..operations import Operation
    return Operation(
        'models.species_combustion.offered', 'models', offered, (), result='object', errors=('no_case',),
        description='{modules {workflow: module}, workflows, refused_workflows {workflow: reason}, '
                    'combustion_models, refused_combustion_models, zone_models, refused_zone_models, '
                    'chemistry_solvers, refused_chemistry_solvers, transport_models, refused_transport_models}: '
                    'what the OpenFOAM 13 solver module the settings run accepts (v13 support table, kind model, '
                    'categories species, combustion, chemistry_solver, species_transport)',
        source='foamflow/view/setup/models/species_combustion_dialog.py _applyV13SpeciesOffer')


__all__ = ['KIND', 'WORKFLOWS', 'WORKFLOW_MODEL', 'COMBUSTION_MODELS', 'ZONE_MODELS', 'CHEMISTRY_SOLVERS',
           'candidate_module', 'species_reason', 'combustion_reason', 'chemistry_solver_reason',
           'transport_reason', 'workflow_refusal', 'refusal', 'offered', 'operation']

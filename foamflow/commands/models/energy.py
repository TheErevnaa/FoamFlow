# -*- coding: utf-8 -*-
"""Energy model (work package S1-4): the Energy dialog
(foamflow/view/setup/models/energy_dialog.py) as commands.

``models.energy.get``  -- {energy, include_denied, exclude_denied, <group>: {...}}:
    what the dialog opens with, and why a switch is refused (the reason the
    dialog words in its "Input Error" box), or null.
``models.energy.save`` -- the energy switch and the three energy fvModels
    groups (buoyancyEnergy, viscousHeating, heatTransfer) in one transaction.

A switch the dialog would not let through (it puts the radio back) is
refused with ``precondition_failed`` and the same reason; saving the stored
value again is always allowed, as the dialog's OK was.
"""
from __future__ import annotations

from ..errors import PreconditionFailed
from ..operations import Operation, Param
from . import fvmodels

GROUPS = ('buoyancy_energy', 'viscous_heating', 'heat_transfer')
INCLUDE_DENIED = ('multiphase_incompressible',)
EXCLUDE_DENIED = ('density_based', 'dpm', 'multi_region', 'radiation', 'species')


def denials() -> dict:
    """The dialog's __init__ rules, as reasons."""
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.base.model.model import DPMParticleType
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    include = None
    if ModelsDB.anyMultiphaseRegion() and not GeneralDB.isCompressible():
        include = 'multiphase_incompressible'
    exclude = None
    if GeneralDB.isCompressible() and GeneralDB.isDensityBased():
        exclude = 'density_based'
    elif DPMModelManager.isModelOn() and DPMModelManager.particleType() in (DPMParticleType.DROPLET,
                                                                          DPMParticleType.COMBUSTING):
        exclude = 'dpm'
    elif RegionDB.isMultiRegion():
        exclude = 'multi_region'
    elif ModelsDB.isRadiationModelOn():
        exclude = 'radiation'
    elif SpeciesCombustionModelDB.getWorkflowType() != 'off':
        exclude = 'species'
    return {'include_denied': include, 'exclude_denied': exclude}


def get() -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    db = coredb.CoreDB()
    out = {'energy': ModelsDB.isEnergyModelOn(), **denials()}
    for group in GROUPS:
        out[group] = fvmodels.group_values(db, group)
    return out


def save(energy=None, **groups) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    for group in GROUPS:
        fvmodels.check_group_values(group, groups.get(group), group)
    db = coredb.CoreDB()
    stored = ModelsDB.isEnergyModelOn()
    if energy is None:
        energy = stored
    if energy != stored:
        rule = denials()
        reason = rule['exclude_denied'] if not energy else rule['include_denied']
        if reason:
            raise PreconditionFailed(f'the energy model cannot be switched {"on" if energy else "off"}: {reason}',
                                     reason=reason)
    ModelsDB.setEnergyModel(energy, db=db)
    written = {}
    for group in GROUPS:
        written[group] = fvmodels.save_group(db, group, groups.get(group))
    return {'energy': energy, 'written': written}


def _group_param(group):
    keys = ', '.join(['enabled'] + [s.key for s in fvmodels.specs(group)])
    return Param(group, 'object', required=False,
                 description=f'the {fvmodels.MODEL_KEYS[group]} fvModel: {{{keys}}} '
                             '(texts; booleans for enabled and switches; [x, y, z] texts for vectors); '
                             'a leaf left out keeps its shown value')


def operations() -> list:
    return [
        Operation('models.energy.get', 'models', get, (), result='object', errors=('no_case',),
                  description='{energy, include_denied, exclude_denied, buoyancy_energy, viscous_heating, '
                              'heat_transfer}: the Energy dialog as it opens; a *_denied reason says why that '
                              'switch is refused',
                  source='foamflow/view/setup/models/energy_dialog.py EnergyDialog.__init__/_load'),
        Operation('models.energy.save', 'models', save,
                  (Param('energy', 'boolean', required=False, nullable=True,
                         description='energy model on (include) or off; left out keeps it'),
                   *(_group_param(g) for g in GROUPS)),
                  result='object',
                  errors=('validation_failed', 'precondition_failed', 'no_case', 'persistence_failed'),
                  description='{energy, written}: the energy switch and the energy fvModels groups in one '
                              'transaction (a group is written only when it applies to the case)',
                  writes=True, transaction='command',
                  source='foamflow/view/setup/models/energy_dialog.py EnergyDialog.accept'),
    ]


__all__ = ['get', 'save', 'denials', 'operations', 'GROUPS']


# T8-S2 (sweep area 4, cluster A4-1): energy off is refused on compressibleVoF, which
# always solves the energy equation (solved_equations.ENERGY_OFF_COMPRESSIBLE_VOF_MESSAGE).
# The Energy dialog's OK goes through save, so the GUI and the API give the same
# refusal with the same stated reason; generation refuses a stored case the same way
# (services/setup_api/rules.py physics_combination_refusals). End-of-file override.
EXCLUDE_DENIED = EXCLUDE_DENIED + ('compressible_vof', 'compressible_multiphase_vof')
_denials_before_compressible_vof = denials
_save_before_compressible_vof = save


def denials() -> dict:  # noqa: F811
    out = _denials_before_compressible_vof()
    if out['exclude_denied'] is None:
        from foamflow.openfoam.v13.solved_equations import energy_off_refusal
        refused = energy_off_refusal()
        if refused:
            out['exclude_denied'] = refused[0]
    return out


def save(energy=None, **groups) -> dict:  # noqa: F811
    if energy is False:
        from foamflow.coredb.models_db import ModelsDB
        if ModelsDB.isEnergyModelOn():
            from foamflow.openfoam.v13.solved_equations import energy_off_refusal
            refused = energy_off_refusal()
            if refused and denials()['exclude_denied'] == refused[0]:
                raise PreconditionFailed('the energy model cannot be switched off: ' + refused[1],
                                         reason=refused[0])
    return _save_before_compressible_vof(energy, **groups)


def energy_off_denied_message():
    """The stated reason the Energy dialog shows on its disabled "Not include" choice
    (None when energy may be switched off for the module's reason)."""
    from foamflow.openfoam.v13.solved_equations import energy_off_refusal
    refused = energy_off_refusal()
    if refused and denials()['exclude_denied'] == refused[0]:
        return 'the energy model cannot be switched off: ' + refused[1]
    return None


def refuse_created_energy_off_state(was_refused, subject: str) -> None:
    """Raise (inside the caller's transaction, which then rolls back) when a save just
    created Energy off on a module that cannot run without it. ``was_refused`` is
    energy_off_state() taken before the save, so a stored state is not blamed on an
    unrelated edit."""
    now = energy_off_state()
    if now and not was_refused:
        raise PreconditionFailed(f'{subject} would leave the energy model off on the '
                                 + now[1], reason=now[0])


def energy_off_state():
    """(reason code, message) when Energy is off and the module refuses that, else None."""
    from foamflow.coredb.models_db import ModelsDB
    try:
        if ModelsDB.isEnergyModelOn():
            return None
    except (LookupError, ValueError, TypeError):
        return None
    from foamflow.openfoam.v13.solved_equations import energy_off_refusal
    return energy_off_refusal()

# -*- coding: utf-8 -*-
"""Structural mechanics (work package S1-6 part A): the Structural Mechanics
Settings dialog (``foamflow/view/setup/models/structural_dialog.py``).

``models.structural.get``   what the dialog opens with: the offered analysis
                            types (structural only on a single-region case,
                            FA-A42-6), the stored values, and the notices the
                            dialog words (no regions, no solid region, the
                            fluid-only models a structural save turns off).
``models.structural.save``  the dialog's OK, in one transaction: a value equal
                            to the stored one is not written again (FA-A34-7);
                            a structural save also turns turbulence to laminar
                            and radiation off when they are on (FF-0146).
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed

ANALYSIS_TYPES = ('thermal', 'structural')
XPATH = '/models/structuralModels'


def offered() -> list:
    """FA-A42-6: Structural is offered only on a single-region case."""
    from foamflow.coredb.region_db import RegionDB
    return ['thermal'] if RegionDB.isMultiRegion() else list(ANALYSIS_TYPES)


def fluid_only_models_on(db) -> list:
    """FF-0146: the fluid-only models that are selected now, as keys
    ('turbulence', 'radiation'); energy is deliberately not one of them."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    on = []
    if TurbulenceModelsDB.getModelKey(db) != 'laminar':
        on.append('turbulence')
    if ModelsDB.isRadiationModelOn(db):
        on.append('radiation')
    return on


def has_solid_region(db) -> bool:
    for r in db.getRegions():
        mid = db.getValue(f'/regions/region[name="{r}"]/material')
        if mid and db.getValue(f'/materials/material[@mid="{mid}"]/phase') == 'solid':
            return True
    return False


def get() -> dict:
    from ..transaction import require_case
    db = require_case()
    analysis = db.getValue(XPATH + '/analysisType') or 'thermal'
    t_stress = db.getValue(XPATH + '/thermalStress') or 'no'
    p_stress = db.getValue(XPATH + '/planeStress') or 'yes'
    choices = offered()
    return {'analysis_type': analysis if analysis in choices else choices[0],
            'stored_analysis_type': analysis,
            'thermal_stress': t_stress in ('yes', 'true'),
            'plane_stress': p_stress in ('yes', 'true'),
            'offered': choices,
            'has_regions': bool(db.getRegions()),
            'has_solid_region': has_solid_region(db),
            'fluid_only_models_on': fluid_only_models_on(db)}


def save(analysis_type: str, thermal_stress: bool = None, plane_stress: bool = None) -> dict:
    """StructuralDialog._accept. ``thermal_stress`` / ``plane_stress`` are read
    only for a structural save; left out, the stored value is kept."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    choices = offered()
    if analysis_type not in choices:
        msg = f'analysis_type: {analysis_type!r} is not offered on this case (offered: {", ".join(choices)})'
        raise ValidationFailed(msg, errors=[FieldError('analysis_type', 'not_a_choice', msg, reason='choice_refused')])
    db = coredb.CoreDB()
    written = []

    def set_if_changed(leaf, value):          # FA-A34-7: an OK with no edit leaves the stored values as they are
        xpath = f'{XPATH}/{leaf}'
        stored = str(db.getValue(xpath)).strip().lower()
        if stored != value and not (value == 'false' and stored in ('off', '0', 'no')):
            db.setValue(xpath, value)
            written.append(leaf)

    set_if_changed('analysisType', analysis_type)
    turned_off = []
    if analysis_type == 'structural':
        if thermal_stress is not None:
            set_if_changed('thermalStress', 'true' if thermal_stress else 'false')
        if plane_stress is not None:
            set_if_changed('planeStress', 'true' if plane_stress else 'false')
        # FF-0146: the PROJECT made consistent with a solidDisplacement case;
        # energy is NOT turned off (thermalStress needs real T conditions).
        if TurbulenceModelsDB.getModelKey(db) != 'laminar':
            TurbulenceModelsDB.setSimulationType(db, 'laminar')
            TurbulenceModelsDB.setModelKey(db, 'laminar')
            turned_off.append('turbulence')
        if ModelsDB.isRadiationModelOn(db):
            ModelsDB.setRadiationModel(RadiationModel.OFF, db)
            turned_off.append('radiation')
    return {'analysis_type': analysis_type, 'written': written, 'turned_off': turned_off}


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/structural_dialog.py '
    return [
        Operation('models.structural.get', 'models', get, (), result='object', errors=('no_case',),
                  description='{analysis_type, stored_analysis_type, thermal_stress, plane_stress, offered, '
                              'has_regions, has_solid_region, fluid_only_models_on}: the dialog as it opens',
                  source=src + 'StructuralDialog._load/_validate_regions/_fluidOnlyModelsThatAreOn'),
        Operation('models.structural.save', 'models', save,
                  (Param('analysis_type', 'string', choices=list(ANALYSIS_TYPES),
                         description="'thermal' or 'structural' (structural only on a single-region case)"),
                   Param('thermal_stress', 'boolean', required=False, nullable=True,
                         description='structural only; left out keeps the stored value'),
                   Param('plane_stress', 'boolean', required=False, nullable=True,
                         description='structural only; left out keeps the stored value')),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{analysis_type, written, turned_off}: the dialog OK in one transaction; a '
                              'structural save turns turbulence to laminar and radiation off when on',
                  writes=True, transaction='command', source=src + 'StructuralDialog._accept'),
    ]


# ---- FF-0769: a multi-region case sets structural analysis per solid region -----------------------------------
# foamMultiRun loads one module per region (regionSolvers.C:118,155), so the case-wide analysis type of this dialog
# is a single-region setting. In a multi-region case 'structural' is refused with where it is set instead
# (models.structural_region.save), and the FF-0146 switch-off of turbulence / radiation (a solidDisplacement case
# has no fluid) runs only in a single-region case: a structural region never touches the fluid regions' models.
# Appended so no register-cited line moves.
MULTI_REGION_TEXT = ('In a multi-region case structural analysis is set per solid region '
                     '(models.structural_region.save).')

_save_before_ff0769 = save
_get_before_ff0769 = get


def get() -> dict:  # noqa: F811 - FF-0769: the dialog's multi-region note
    out = _get_before_ff0769()
    from foamflow.coredb.region_db import RegionDB
    multi = bool(RegionDB.isMultiRegion())
    out['multi_region'] = multi
    out['multi_region_note'] = MULTI_REGION_TEXT if multi else ''
    return out


def save(analysis_type: str, thermal_stress: bool = None, plane_stress: bool = None) -> dict:  # noqa: F811
    from foamflow.coredb.region_db import RegionDB
    if analysis_type == 'structural' and RegionDB.isMultiRegion():
        raise ValidationFailed(MULTI_REGION_TEXT, errors=[FieldError('analysis_type', 'not_a_choice',
                                                                     MULTI_REGION_TEXT, reason='multi_region')])
    return _save_before_ff0769(analysis_type, thermal_stress, plane_stress)


get.__wrapped__ = _get_before_ff0769
save.__wrapped__ = _save_before_ff0769
_operations_before_ff0769 = operations


def operations() -> list:  # noqa: F811 - the ops call the FF-0769 get / save
    import dataclasses
    fns = {'models.structural.get': get, 'models.structural.save': save}
    out = []
    for op in _operations_before_ff0769():
        if op.id == 'models.structural.get':
            op = dataclasses.replace(op, fn=fns[op.id], description=op.description + '; plus multi_region and '
                                     'multi_region_note (the per-region note of a multi-region case)')
        elif op.id == 'models.structural.save':
            op = dataclasses.replace(op, fn=fns[op.id], description=op.description + '; in a multi-region case '
                                     "'structural' is refused (set per region: models.structural_region.save)")
        out.append(op)
    return out

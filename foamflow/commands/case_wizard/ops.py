# -*- coding: utf-8 -*-
"""Operations of the family ``case_wizard``: the New Project wizard's choices.

* ``case_wizard.choices.plan`` -- what the choices write and which pages the
  wizard shows for them (no project needed);
* ``case_wizard.choices.apply`` -- write the choices into the open project's
  store in one transaction (the wizard calls it on the store of the project it
  has just made).
"""
from __future__ import annotations

from ..errors import ValidationFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'case_wizard'

CHOICES_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'multiphase_model': {'type': 'string', 'enum': list(rules.MULTIPHASE_CHOICES), 'default': 'off'},
        'gravity': {'type': 'array', 'minItems': 3, 'maxItems': 3,
                    'items': {'type': ['number', 'string'], 'minimum': rules.GRAVITY_MIN,
                              'maximum': rules.GRAVITY_MAX},
                    'default': list(rules.DEFAULT_GRAVITY),
                    'description': 'x, y, z in m/s2; written only when multiphase_model is not off'},
        'species': {'type': 'boolean', 'default': False},
    },
}
_CHOICES = Param('choices', 'object', required=False, default={}, schema=CHOICES_SCHEMA,
                 description='the wizard choices; keys left out take the wizard defaults')


def _checked(choices: dict) -> dict:
    errors = rules.refusals(choices or {})
    if errors:
        raise ValidationFailed(errors=errors)
    return choices or {}


def plan(choices: dict = None) -> dict:
    choices = _checked(choices)
    return {'choices': rules.normalised(choices), 'values': rules.values(choices), 'pages': rules.pages(choices)}


def apply(choices: dict = None) -> dict:
    from foamflow.coredb import coredb
    from ..inputs import _steps
    choices = _checked(choices)
    pairs = rules.values(choices)
    _steps.apply_in_command(coredb.CoreDB(), [_steps.setValue(x, v, x) for x, v in pairs])
    return {'choices': rules.normalised(choices), 'written': [x for x, _ in pairs]}


def operations() -> list:
    return [
        Operation('case_wizard.choices.plan', FAMILY, plan, (_CHOICES,), result='object',
                  errors=('validation_failed',), needs_case=False, reads=False,
                  description='{choices, values: [[xpath, text]], pages}: what the New Project wizard writes '
                              'for these choices, in order, and the pages it shows',
                  source='foamflow.view.case_wizard.case_wizard.CaseWizard.accept'),
        Operation('case_wizard.choices.apply', FAMILY, apply, (_CHOICES,), result='object',
                  errors=('validation_failed', 'persistence_failed', 'busy', 'no_case'), writes=True, transaction='command',
                  refused_while_solver_runs=True,
                  description="write the New Project wizard's choices (solver type, flow type, energy, "
                              'multiphase model, gravity, species) into the open store in one transaction',
                  source='foamflow.view.case_wizard.case_wizard.CaseWizard.accept'),
    ]


# ---- R3 / FF-0342 (owner decision 2026-11-19): /models/speciesRequested is optional ------------------
# rules.values may name /models/speciesRequested (the Species Model page's Include, recorded only); the
# element is added when the store does not hold it yet (as /models/pressureMode is). Appended so no
# register-cited line moves.
_apply_local = apply


def _step(db, xpath, value):
    from ..inputs import _steps
    if xpath == rules.SPECIES_REQUESTED and not db.exists(xpath):
        return _steps.add('/models', f'<speciesRequested xmlns="https://foamflow.org">{value}</speciesRequested>',
                          xpath)
    return _steps.setValue(xpath, value, xpath)


def apply(choices: dict = None) -> dict:  # noqa: F811 - R3 / FF-0342, see above
    from foamflow.coredb import coredb
    from ..inputs import _steps
    choices = _checked(choices)
    pairs = rules.values(choices)
    db = coredb.CoreDB()
    _steps.apply_in_command(db, [_step(db, x, v) for x, v in pairs])
    return {'choices': rules.normalised(choices), 'written': [x for x, _ in pairs],
            'species_requested': rules.species_recorded(choices)}


_operations_local = operations


def operations() -> list:  # noqa: F811 - R3 / FF-0342, see above
    out = []
    for op in _operations_local():
        if op.id == 'case_wizard.choices.apply':
            import dataclasses
            op = dataclasses.replace(op, description=(   # fn: the global apply above, read when the list is built
                op.description + '; species true (with multiphase_model off) records the Species Model '
                "page's Include in /models/speciesRequested: speciesModels stays off and no solver or "
                'mixture is picked, the Models page completes the setup'))
        out.append(op)
    return out


# ---- local API review G-S3: case_wizard.choices.apply is destructive ----------------------------------------------
# It overwrites solverType, flowType, energyModels, multiphaseModels, speciesModels (and gravity) of the
# open store, so it needs confirm=true; the question's facts come from case_wizard.choices.plan (what
# the choices write). The window calls it on the store of the project it has just made, after the
# person's Finish, so its calls pass confirm=true. Appended so no register-cited line moves.
_operations_not_destructive = operations


def operations() -> list:  # noqa: F811 - local API review G-S3, see above
    import dataclasses
    out = []
    for op in _operations_not_destructive():
        if op.id == 'case_wizard.choices.apply':
            op = dataclasses.replace(op, destructive=True, plan_op='case_wizard.choices.plan',
                                     errors=tuple(op.errors) + ('confirm_required',))
        out.append(op)
    return out


operations.__wrapped__ = _operations_not_destructive


# ---- MRMP / FF-0841: /models/multiphaseRequested (the multiphase model is stored per region) -------------
# rules.values names /models/multiphaseRequested in place of the deleted /models/multiphaseModels/model; the
# optional element is added when the store does not hold it yet (as speciesRequested above). The regions
# built from the mesh later are seeded from it (coredb.addRegion, base/region/regions_cache.py); a store that
# already holds exactly one region (the API on a meshed single-region store) gets that region's model set
# too, as the seed would have done. A multi-region store's regions are not touched: each region's model is
# set in the Multiphase dialog (models.multiphase.save with its region). Appended so no register-cited line
# moves.
_stepWithoutMultiphaseRequested = _step


def _step(db, xpath, value):  # noqa: F811 - MRMP, see above
    from ..inputs import _steps
    if xpath == rules.MULTIPHASE_REQUESTED and not db.exists(xpath):
        return _steps.add('/models', f'<multiphaseRequested xmlns="https://foamflow.org">{value}'
                                     f'</multiphaseRequested>', xpath)
    return _stepWithoutMultiphaseRequested(db, xpath, value)


_step.__wrapped__ = _stepWithoutMultiphaseRequested
_applyWithoutRegionSeed = apply


def apply(choices: dict = None) -> dict:  # noqa: F811 - MRMP, see above
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    from ..inputs import _steps
    choices = _checked(choices)
    pairs = rules.values(choices)
    db = coredb.CoreDB()
    steps = [_step(db, x, v) for x, v in pairs]
    regions = db.getRegions()
    if len(regions) == 1 and db.exists(RegionDB.multiphaseXPath(regions[0]) + '/model'):
        xpath = RegionDB.multiphaseXPath(regions[0]) + '/model'
        steps.append(_steps.setValue(xpath, rules.normalised(choices)['multiphase_model'], xpath))
    _steps.apply_in_command(db, steps)
    return {'choices': rules.normalised(choices), 'written': [x for x, _ in pairs],
            'species_requested': rules.species_recorded(choices)}


apply.__wrapped__ = _applyWithoutRegionSeed

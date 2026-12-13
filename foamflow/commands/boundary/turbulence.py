# -*- coding: utf-8 -*-
"""Turbulence inputs of one boundary: the group the inlet and outlet dialogs
embed (view/setup/boundary_conditions/turbulence_*_widget.py).

Which group a case shows follows the turbulence model
(``ConditionalWidgetHelper.turbulenceWidget``): k-epsilon, k-omega (and
transition SST), Spalart-Allmaras, or LES with a k-equation subgrid model.
Any other model has no boundary turbulence inputs (``not_applicable``).

The values are a plain dict keyed by the store's element names
(``specification``, ``turbulentKineticEnergy``, ...; LES ``mappedOffset`` is
``{'x', 'y', 'z'}``). Each model's saving rule is one ``plan_*`` function
returning ordered steps (``inputs._steps``); the widget queues them on its
dialog's batch writer, ``boundary.turbulence.set`` applies them in its own
command transaction. ``check`` is the dialog's validation (the first refusal,
in the dialog's order, with the dialog's text).

Rules kept from the widgets:

* k-epsilon / k-omega ``nutBoundary`` is optional: an existing leaf is set; an
  absent one is created only for a value other than ``calculated``.
* k-omega values are stored as stripped text (the dialog passed them through
  ``PFloat``); the other models store the text as typed.
* LES ``mappedInterpolationScheme`` (stripped, empty means ``cell``) and
  ``mappedOffset`` are written only for the mapped-internal-value method; an
  absent leaf is created. A created offset is checked as a number vector
  first. ``turbulentViscosityRatio`` is always written.
"""
from __future__ import annotations

from typing import Optional

from ..inputs import _steps
from . import applies

NS = 'https://foamflow.org'
MODELS = ('k_epsilon', 'k_omega', 'spalart_allmaras', 'les')
NUT_CHOICES = ('calculated', 'fixedValue', 'zeroGradient')

# boundary types whose dialog embeds the turbulence group
TYPES = ('velocityInlet', 'flowRateInlet', 'pressureInlet', 'intakeFan', 'openChannelInlet', 'freeStream',
         'pressureOutlet', 'openChannelOutlet')

BLOCKS = {'k_epsilon': '/turbulence/k-epsilon', 'k_omega': '/turbulence/k-omega',
          'spalart_allmaras': '/turbulence/spalartAllmaras', 'les': '/turbulence/les'}
SST_BLOCK = '/turbulence/transitionSST'

KEYS = {
    'k_epsilon': ('specification', 'turbulentKineticEnergy', 'turbulentDissipationRate', 'turbulentIntensity',
                  'turbulentViscosityRatio', 'turbulentLengthScale', 'nutBoundary'),
    'k_omega': ('specification', 'turbulentKineticEnergy', 'specificDissipationRate', 'turbulentIntensity',
                'turbulentViscosityRatio', 'turbulentLengthScale', 'nutBoundary', 'intermittency',
                'momentumThicknessRe'),
    'spalart_allmaras': ('specification', 'modifiedTurbulentViscosity', 'turbulentViscosityRatio'),
    'les': ('specification', 'subgridKineticEnergy', 'subgridTurbulentIntensity', 'turbulentViscosityRatio',
            'mappedInterpolationScheme', 'mappedOffset'),
}

# English names (the window passes its translated ones)
LABELS = {
    'specification': 'Turbulence Specification',
    'les_specification': 'LES Specification',
    'nutBoundary': 'nut',
    'turbulentKineticEnergy': 'Turbulent Kinetic Energy',
    'turbulentDissipationRate': 'Turbulent Dissipation Rate',
    'specificDissipationRate': 'Specific Dissipation Rate',
    'turbulentIntensity': 'Turbulent Intensity',
    'turbulentViscosityRatio': 'Turbulent Viscosity Ratio',
    'turbulentLengthScale': 'Turbulent Length Scale',
    'intermittency': 'Intermittency',
    'momentumThicknessRe': 'Transition onset momentum-thickness Re',
    'modifiedTurbulentViscosity': 'Modified Turbulent Viscosity',
    'subgridKineticEnergy': 'Subgrid Kinetic Energy',
    'subgridTurbulentIntensity': 'Subgrid Turbulent Intensity',
    'mappedInterpolationScheme': 'Interpolation Scheme',
    'mappedOffset': 'Sampling Offset',
}


def specifications(model: str) -> tuple:
    from foamflow.base.boundary.turbulence import KEpsilonSpecification, KOmegaSpecification
    from foamflow.coredb.boundary_db import SpalartAllmarasSpecification
    from foamflow.coredb.turbulence_model_db import SubgridKineticEnergySpecificationMethod
    enum = {'k_epsilon': KEpsilonSpecification, 'k_omega': KOmegaSpecification,
            'spalart_allmaras': SpalartAllmarasSpecification,
            'les': SubgridKineticEnergySpecificationMethod}[model]
    return tuple(e.value for e in enum)


def model_of(db=None) -> Optional[str]:
    """The group the case shows, or None (ConditionalWidgetHelper.turbulenceWidget)."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    ras = TurbulenceModelsDB.getRASModel(db)
    if ras == TurbulenceModel.K_EPSILON:
        return 'k_epsilon'
    if ras in (TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST):
        return 'k_omega'
    if ras == TurbulenceModel.SPALART_ALLMARAS:
        return 'spalart_allmaras'
    if TurbulenceModelsDB.isLESKEqnModel(db):
        return 'les'
    return None


def is_transition_sst(db=None) -> bool:
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    return TurbulenceModelsDB.getRASModel(db) == TurbulenceModel.TRANSITION_SST


def _label(labels, key):
    return (labels or {}).get(key) or LABELS[key]


def _text(db, path) -> str:
    return (db.getValue(path) or '') if db.exists(path) else ''


# ---------------------------------------------------------------- read
def read(db, bc_xpath: str, model: str, sst: bool = False) -> dict:
    """The stored values of ``model`` (an absent optional leaf reads as the
    dialog shows it: ``calculated``, ``cell``, a zero offset, '')."""
    base = bc_xpath + BLOCKS[model]
    out = {}
    for key in KEYS[model]:
        if key in ('intermittency', 'momentumThicknessRe'):
            if sst:
                out[key] = _text(db, bc_xpath + SST_BLOCK + '/' + key)
            continue
        if key == 'mappedOffset':
            path = base + '/mappedOffset'
            out[key] = ({c: db.getValue(f'{path}/{c}') for c in 'xyz'} if db.exists(path)
                        else {'x': '0', 'y': '0', 'z': '0'})
            continue
        text = _text(db, f'{base}/{key}')
        if key == 'nutBoundary':
            text = text or 'calculated'
        elif key == 'mappedInterpolationScheme':
            text = text or 'cell'
        out[key] = text
    return out


# ---------------------------------------------------------------- check
def _pfloat(values, key, labels, **limits):
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    PFloat(str(values.get(key, '')), _label(labels, key), **limits)


def check(model: str, values: dict, labels: Optional[dict] = None, sst: bool = False) -> Optional[tuple]:
    """``(key, message)`` of the first value the dialog refuses, or None."""
    spec = values.get('specification')
    if model == 'k_epsilon':
        order = {'kAndEpsilon': (('turbulentKineticEnergy', dict(low=0)),
                                 ('turbulentDissipationRate', dict(low=0, lowInclusive=False))),
                 'intensityAndViscosityRatio': (('turbulentIntensity', dict(low=0, high=100)),
                                                ('turbulentViscosityRatio', dict(low=0, lowInclusive=False))),
                 'intensityAndLengthScale': (('turbulentIntensity', dict(low=0, high=100)),
                                             ('turbulentLengthScale', dict(low=0, lowInclusive=False)))}
        checks = order.get(spec, ())
    elif model == 'k_omega':
        order = {'kAndOmega': (('turbulentKineticEnergy', dict(low=0)),
                               ('specificDissipationRate', dict(low=0, lowInclusive=False))),
                 'intensityAndViscosityRatio': (('turbulentIntensity', dict(low=0, high=100)),
                                                ('turbulentViscosityRatio', dict(low=0, lowInclusive=False))),
                 'intensityAndLengthScale': (('turbulentIntensity', dict(low=0, high=100)),
                                             ('turbulentLengthScale', dict(low=0, lowInclusive=False)))}
        checks = order.get(spec, ())
        if sst:
            checks = checks + (('intermittency', dict(low=0, high=1)), ('momentumThicknessRe', dict(low=0)))
    elif model == 'spalart_allmaras':
        checks = {'modifiedTurbulentViscosity': (('modifiedTurbulentViscosity', dict(low=0)),),
                  'turbulentViscosityRatio': (('turbulentViscosityRatio', dict(low=0, lowInclusive=False)),),
                  }.get(spec, ())
    else:
        checks = ()
        if spec in ('subgridScaleK', 'mappedInternalValue'):
            checks += (('subgridKineticEnergy', dict(low=0)),)
        elif spec == 'subgridScaleIntensity':
            checks += (('subgridTurbulentIntensity', dict(low=0, high=100)),)
        checks += (('turbulentViscosityRatio', dict(low=0, lowInclusive=False)),)
    for key, limits in checks:
        try:
            _pfloat(values, key, labels, **limits)
        except ValueError as e:
            return key, str(e)
    return None


def refusal_code(value) -> str:
    """``not_a_number`` for text that is no number, else ``out_of_range``."""
    try:
        float(str(value).strip())
    except (TypeError, ValueError):
        return 'not_a_number'
    return 'out_of_range'


# ---------------------------------------------------------------- plans
def _nut(base: str, value: str, exists: bool, labels) -> list:
    value = value or 'calculated'
    if exists:
        return [_steps.setValue(base + '/nutBoundary', value, _label(labels, 'nutBoundary'))]
    if value != 'calculated':
        return [_steps.add(base, f'<nutBoundary xmlns="{NS}">{value}</nutBoundary>')]
    return []


def plan(model: str, bc_xpath: str, values: dict, stored: dict, labels: Optional[dict] = None,
         sst: bool = False) -> list:
    """The steps that save ``values``. ``stored``: ``{'nutBoundary',
    'mappedInterpolationScheme', 'mappedOffset'}`` -> whether that optional
    leaf exists now. Raises ``ValueError`` (the dialog's text) for an LES
    offset that is created and is not a number vector."""
    base = bc_xpath + BLOCKS[model]
    v = values
    spec = v.get('specification')
    L = lambda k: _label(labels, k)                                    # noqa: E731
    S = lambda k, strip=False: _steps.setValue(                        # noqa: E731
        f'{base}/{k}', str(v.get(k, '')).strip() if strip else v.get(k, ''), L(k))
    steps = []
    if model == 'k_epsilon':
        steps.append(_steps.setValue(base + '/specification', spec, L('specification')))
        steps += _nut(base, v.get('nutBoundary'), stored.get('nutBoundary', False), labels)
        steps += {'kAndEpsilon': [S('turbulentKineticEnergy'), S('turbulentDissipationRate')],
                  'intensityAndViscosityRatio': [S('turbulentIntensity'), S('turbulentViscosityRatio')],
                  'intensityAndLengthScale': [S('turbulentIntensity'), S('turbulentLengthScale')]}.get(spec, [])
    elif model == 'k_omega':
        steps.append(_steps.setValue(base + '/specification', spec, L('specification')))
        steps += {'kAndOmega': [S('turbulentKineticEnergy', True), S('specificDissipationRate', True)],
                  'intensityAndViscosityRatio': [S('turbulentIntensity', True),
                                                 S('turbulentViscosityRatio', True)],
                  'intensityAndLengthScale': [S('turbulentIntensity', True),
                                              S('turbulentLengthScale', True)]}.get(spec, [])
        if sst:
            sst_base = bc_xpath + SST_BLOCK
            steps += [_steps.setValue(f'{sst_base}/{k}', str(v.get(k, '')).strip(), L(k))
                      for k in ('intermittency', 'momentumThicknessRe')]
        steps += _nut(base, v.get('nutBoundary'), stored.get('nutBoundary', False), labels)
    elif model == 'spalart_allmaras':
        steps.append(_steps.setValue(base + '/specification', spec, L('specification')))
        steps += {'modifiedTurbulentViscosity': [S('modifiedTurbulentViscosity')],
                  'turbulentViscosityRatio': [S('turbulentViscosityRatio')]}.get(spec, [])
    else:
        steps.append(_steps.setValue(base + '/specification', spec, L('les_specification')))
        if spec == 'subgridScaleK':
            steps.append(S('subgridKineticEnergy'))
        elif spec == 'subgridScaleIntensity':
            steps.append(S('subgridTurbulentIntensity'))
        elif spec == 'mappedInternalValue':
            steps.append(S('subgridKineticEnergy'))
            scheme = str(v.get('mappedInterpolationScheme', '')).strip() or 'cell'
            if stored.get('mappedInterpolationScheme', False):
                steps.append(_steps.setValue(base + '/mappedInterpolationScheme', scheme,
                                             L('mappedInterpolationScheme')))
            else:
                steps.append(_steps.add(base, f'<mappedInterpolationScheme xmlns="{NS}">{scheme}'
                                              f'</mappedInterpolationScheme>', L('mappedInterpolationScheme')))
            offset = v.get('mappedOffset') or {}
            if stored.get('mappedOffset', False):
                steps += [_steps.setValue(f'{base}/mappedOffset/{c}', str(offset.get(c, '')), L('mappedOffset'))
                          for c in 'xyz']
            else:
                from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
                x, y, z = (str(PFloat(str(offset.get(c, '')), L('mappedOffset'))) for c in 'xyz')
                steps.append(_steps.add(base, f'<mappedOffset xmlns="{NS}"><x>{x}</x><y>{y}</y><z>{z}</z>'
                                              f'</mappedOffset>', L('mappedOffset')))
        steps.append(S('turbulentViscosityRatio'))
    return steps


def optional_leaves(db, bc_xpath: str, model: str) -> dict:
    base = bc_xpath + BLOCKS[model]
    return {k: db.exists(f'{base}/{k}') for k in ('nutBoundary', 'mappedInterpolationScheme', 'mappedOffset')}


# ---------------------------------------------------------------- commands
def _model_rule(db, ctx):
    model = model_of(db)
    if model is None:
        return 'the turbulence model has no boundary turbulence inputs'
    return None


def _context(db, bcid):
    ctx = applies.require(db, bcid, types=TYPES, model=_model_rule, what='boundary turbulence')
    model = model_of(db)
    applies.require(db, bcid, block=BLOCKS[model], what='boundary turbulence')
    return ctx, model, is_transition_sst(db)


def get(bcid) -> dict:
    from ..transaction import require_case
    db = require_case()
    ctx, model, sst = _context(db, bcid)
    return {'bcid': int(ctx['bcid']), 'model': model, 'transition_sst': sst,
            'values': read(db, ctx['xpath'], model, sst)}


def _as_text(key, value, errors):
    from ..errors import FieldError
    if key == 'mappedOffset':
        if not isinstance(value, dict) or set(value) - set('xyz'):
            errors.append(FieldError('values.mappedOffset', 'wrong_type', 'mappedOffset is {x, y, z}'))
            return None
        return {c: _as_text(c, value[c], errors) for c in value}
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        errors.append(FieldError(f'values.{key}', 'wrong_type', f'{key} is a number or its text'))
        return None
    return value if isinstance(value, str) else str(value)


def set_(bcid, values: dict) -> dict:
    """Write the turbulence values of boundary ``bcid``; keys left out keep
    their stored value."""
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    ctx, model, sst = _context(db, bcid)
    keys = [k for k in KEYS[model] if sst or k not in ('intermittency', 'momentumThicknessRe')]
    errors = [FieldError(f'values.{k}', 'unknown_field', f'the {model} group has no value {k!r}')
              for k in values if k not in keys]
    merged = read(db, ctx['xpath'], model, sst)
    for k, value in values.items():
        if k in keys:
            text = _as_text(k, value, errors)
            if k == 'mappedOffset' and isinstance(text, dict):
                merged[k] = {**merged[k], **text}
            elif text is not None:
                merged[k] = text
    if errors:
        raise ValidationFailed(errors=errors)
    if merged['specification'] not in specifications(model):
        raise ValidationFailed(errors=[FieldError('values.specification', 'not_a_choice',
                                                  f'{merged["specification"]!r} is not one of '
                                                  f'{list(specifications(model))}',
                                                  choices=list(specifications(model)))])
    if 'nutBoundary' in merged and merged['nutBoundary'] not in NUT_CHOICES:
        raise ValidationFailed(errors=[FieldError('values.nutBoundary', 'not_a_choice',
                                                  f'nutBoundary is one of {list(NUT_CHOICES)}',
                                                  choices=list(NUT_CHOICES))])
    refused = check(model, merged, sst=sst)
    if refused:
        raise ValidationFailed(errors=[FieldError(f'values.{refused[0]}', refusal_code(merged.get(refused[0])),
                                                  refused[1])])
    try:
        steps = plan(model, ctx['xpath'], merged, optional_leaves(db, ctx['xpath'], model), sst=sst)
    except ValueError as e:
        raise ValidationFailed(errors=[FieldError('values.mappedOffset', 'not_a_number', str(e))]) from e
    _steps.apply_in_command(db, steps)
    return {'bcid': int(ctx['bcid']), 'model': model, 'written': [s['xpath'] for s in steps]}


def operations() -> list:
    from ..operations import Operation, Param
    bcid = Param('bcid', 'integer', description=applies.BCID_DESCRIPTION)
    errors = ('validation_failed', 'not_found', 'not_applicable', 'no_case')
    return [
        Operation('boundary.turbulence.get', 'boundary', get, (bcid,), result='object', errors=errors,
                  description='{bcid, model, transition_sst, values}: the turbulence inputs of an inlet or '
                              'outlet boundary for the case\'s turbulence model', source=__name__),
        Operation('boundary.turbulence.set', 'boundary', set_,
                  (bcid, Param('values', 'object', description='{store element name: number or text}; '
                               'LES mappedOffset is {x, y, z}; keys left out keep their value',
                               schema={'type': 'object', 'additionalProperties': {'oneOf': [
                                   {'type': 'number'}, {'type': 'string'},
                                   {'type': 'object', 'properties': {
                                       c: {'oneOf': [{'type': 'number'}, {'type': 'string'}]}
                                       for c in 'xyz'}}]}})),
                  result='object', errors=errors + ('persistence_failed', 'busy'), writes=True,
                  transaction='command', refused_while_solver_runs=True,
                  description='write the turbulence inputs of one boundary in one transaction', source=__name__),
    ]


__all__ = ['MODELS', 'TYPES', 'BLOCKS', 'KEYS', 'LABELS', 'model_of', 'is_transition_sst', 'read', 'check',
           'plan', 'optional_leaves', 'operations', 'specifications']

# Control names the dialogs use for the keys above: the k-epsilon .ui spells its
# epsilon line edit ``turbuelnetDissipationRate``; it reads and writes the store
# key ``turbulentDissipationRate`` (turbulence_k_epsilon_widget.py).


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# The Mapped dialog is the velocity inlet dialog (mapped_dialog.py) and embeds the turbulence group;
# its values are written to 0/* as the velocity inlet's (coredb_reader.py, GG-876: a Mapped boundary
# is written as a velocity inlet). The operation takes them as the window does.
TYPES = TYPES + ('mapped',)


# ------------------------------------------------------- GW.7 PF-10 (gw7-pf, 2026-12-11; module tail)
# The Wave dialog embeds the turbulence group: k.py, epsilon.py, omega.py and nut.py write a wave patch from
# <patch>/turbulence (inletOutlet, as v13 incompressibleFluid/waveSubSurface has on top, inlet and outlet).
TYPES = TYPES + ('wave',)

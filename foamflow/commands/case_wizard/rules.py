# -*- coding: utf-8 -*-
"""The New Project wizard's rule, as plain dicts.

Choices (every key optional):

* ``multiphase_model``: ``'off'`` (default) or ``'volumeOfFluid'`` -- the radio
  buttons the Multiphase Model page shows (its Mixture button is hidden);
* ``gravity``: ``[x, y, z]`` (m/s2), numbers or their text, each within
  [-200, 200] (the Gravity page's validator); written (and checked) only
  when the multiphase model is not off. Default ``['0.0', '0.0', '0.0']`` (the page's
  start text);
* ``species``: bool (default False).

``values(choices)`` gives the ordered ``[xpath, text]`` pairs the wizard
writes into the new project's store; ``refusals(choices)`` the field
refusals.
"""
from __future__ import annotations

MULTIPHASE_CHOICES = ('off', 'volumeOfFluid')
GRAVITY_MIN = -200.0
GRAVITY_MAX = 200.0
DEFAULT_GRAVITY = ('0.0', '0.0', '0.0')
KEYS = ('multiphase_model', 'gravity', 'species')

GENERAL = '/general'
GRAVITY = '/general/operatingConditions/gravity'
MODELS = '/models'


def _text(value) -> str:
    return value if isinstance(value, str) else repr(float(value)) if isinstance(value, float) else str(value)


def normalised(choices: dict) -> dict:
    """The choices with the defaults filled in; gravity as three texts."""
    gravity = choices.get('gravity')
    if not isinstance(gravity, (list, tuple)) or len(gravity) != 3:    # unused when the model is off
        gravity = DEFAULT_GRAVITY
    return {'multiphase_model': choices.get('multiphase_model', 'off'),
            'gravity': [_text(v) for v in gravity],
            'species': bool(choices.get('species', False))}


def values(choices: dict) -> list:
    """The ordered ``[xpath, text]`` the wizard writes (``CaseWizard.accept``)."""
    c = normalised(choices)
    out = [[f'{GENERAL}/solverType', 'pressureBased'],
           # Flow type defaults to incompressible; the Models > Flow Type dialog changes it later
           [f'{GENERAL}/flowType', 'incompressible'],
           [f'{MODELS}/energyModels', 'off'],
           [MULTIPHASE_REQUESTED, c['multiphase_model']]]  # MRMP / FF-0841: recorded, regions are seeded from it
    if c['multiphase_model'] != 'off':
        for axis, text in zip('xyz', c['gravity']):
            out.append([f'{GRAVITY}/direction/{axis}', text])
    out.append([f'{MODELS}/speciesModels', 'on' if c['species'] else 'off'])
    return out


def refusals(choices: dict) -> list:
    """Field refusals of ``choices`` (empty when they can be written)."""
    from ..errors import FieldError
    out = [FieldError(f'choices.{k}', 'unknown_field', f'the wizard has no choice {k!r}')
           for k in sorted(set(choices) - set(KEYS))]
    model = choices.get('multiphase_model', 'off')
    if model not in MULTIPHASE_CHOICES:
        out.append(FieldError('choices.multiphase_model', 'not_a_choice',
                              f'{model!r} is not one of {list(MULTIPHASE_CHOICES)}'))
    if 'species' in choices and not isinstance(choices['species'], bool):
        out.append(FieldError('choices.species', 'wrong_type', 'species is true or false'))
    gravity = choices.get('gravity')
    # The gravity is written (so checked) only when the multiphase model is on: the
    # wizard keeps whatever the Gravity page last held when the person goes back to Off.
    if gravity is not None and model != 'off':
        if not isinstance(gravity, (list, tuple)) or len(gravity) != 3:
            out.append(FieldError('choices.gravity', 'wrong_type', 'gravity is [x, y, z]'))
        else:
            for axis, v in zip('xyz', gravity):
                name = f'choices.gravity.{axis}'
                if isinstance(v, bool) or not isinstance(v, (int, float, str)):
                    out.append(FieldError(name, 'wrong_type', f'gravity {axis} is a number'))
                    continue
                if isinstance(v, str) and not v.strip():
                    out.append(FieldError(name, 'empty', f'gravity {axis} needs a value'))
                    continue
                try:
                    number = float(v)
                except ValueError:
                    out.append(FieldError(name, 'not_a_number', f'gravity {axis} must be a number'))
                    continue
                if not GRAVITY_MIN <= number <= GRAVITY_MAX:
                    out.append(FieldError(name, 'out_of_range',
                                          f'gravity {axis} must be within [{GRAVITY_MIN:g}, {GRAVITY_MAX:g}]'))
    return out


def pages(choices: dict) -> list:
    """The pages the wizard walks through for ``choices`` (``CaseWizard.nextId``)."""
    shown = ['workspace', 'multiphase_model']
    if normalised(choices)['multiphase_model'] != 'off':
        shown.append('gravity_model')
    return shown + ['last']


__all__ = ['MULTIPHASE_CHOICES', 'GRAVITY_MIN', 'GRAVITY_MAX', 'DEFAULT_GRAVITY', 'KEYS', 'normalised',
           'values', 'refusals', 'pages']


# ---- R3 / FF-0342 (owner decision 2026-11-19): the Species Model page ---------------------------
# The wizard shows the Species Model page when the multiphase model is off (Multiphase -> Species ->
# last page). Include only RECORDS the choice: speciesModels stays off and no solver or mixture is
# picked; /models/speciesRequested (optional, xs:boolean) is written true so the Models page can
# complete the setup (its Species & Combustion row says so and is preselected). The page is not on the
# path when the multiphase model is on, so ``species`` is then not recorded (as gravity is ignored when
# the model is off). Appended so no register-cited line moves.
SPECIES_REQUESTED = f'{MODELS}/speciesRequested'
SPECIES_PAGE = 'species_model'


def species_recorded(choices: dict) -> bool:
    """Whether the wizard records the Species Model page's Include for ``choices``."""
    c = normalised(choices)
    return c['species'] and c['multiphase_model'] == 'off'


_values_local = values


def values(choices: dict) -> list:
    """The ordered ``[xpath, text]`` the wizard writes (``CaseWizard.accept``): speciesModels off, and
    speciesRequested true when Include is recorded (``species_recorded``)."""
    out = [[x, 'off'] if x == f'{MODELS}/speciesModels' else [x, v] for x, v in _values_local(choices)]
    if species_recorded(choices):
        out.append([SPECIES_REQUESTED, 'true'])
    return out


_pages_local = pages


def pages(choices: dict) -> list:
    """The pages the wizard walks through for ``choices`` (``CaseWizard.nextId``)."""
    shown = _pages_local(choices)
    if normalised(choices)['multiphase_model'] == 'off':
        shown.insert(shown.index('last'), SPECIES_PAGE)
    return shown


__all__ += ['SPECIES_REQUESTED', 'SPECIES_PAGE', 'species_recorded']


# ---- MRMP / FF-0841: the multiphase model is stored per region -------------------------------------------
# The wizard runs before any mesh exists, so before any region: it records the Multiphase Model page's
# choice in /models/multiphaseRequested (optional, like speciesRequested above), and every region built
# from the mesh is seeded from it (coredb.addRegion, base/region/regions_cache.py). Appended so no
# register-cited line moves.
MULTIPHASE_REQUESTED = f'{MODELS}/multiphaseRequested'

__all__ += ['MULTIPHASE_REQUESTED']

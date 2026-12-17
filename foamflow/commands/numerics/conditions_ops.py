# -*- coding: utf-8 -*-
"""Operations of the Numerical Conditions page (S4-1, family ``numerics``).

``solution/numerical_conditions/numerical_conditions_page.py``: every control of
the page is a value of ``numerics.page.save`` keyed by the control's object
name (texts as typed, a choice's item, booleans for tick boxes, radios and
checkable groups); ``numerics.page.get`` is what the page shows after its load
and which controls a person can change; ``numerics.page.defaults`` is Reset to
Defaults (nothing saved); ``numerics.editor.open`` opens the editors the page's
buttons open, in the window. The rules are ``conditions_rules.py``, shared with
the page's own save.
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from ..shell.kit import live
from . import conditions_rules as rules

FAMILY = 'numerics'
EDITORS = ('advanced', 'linear_solvers', 'scheme_overrides', 'relaxation_overrides', 'region_numerics')
EDITOR_BUTTONS = {'advanced': 'advanced', 'linear_solvers': 'linearSolvers',
                  'scheme_overrides': 'schemeOverridesButton', 'relaxation_overrides': 'relaxationOverridesButton',
                  'region_numerics': 'regionNumericsButton'}
_PAGE_SRC = 'view.solution.numerical_conditions.numerical_conditions_page.NumericalConditionsPage'

_VALUE = {'type': ['string', 'boolean', 'null']}
_VALUES = {'type': 'object', 'additionalProperties': False,
           'properties': {k: ({'type': 'boolean'} if k in rules.BOOLEAN_KEYS else
                              {'type': ['string', 'null']} if k in rules.COMBOS else {'type': ['string', 'number']})
                          for k in rules.KEYS}}
_OFFERED = {'type': 'object', 'additionalProperties': {
    'type': 'array', 'items': {'type': 'boolean'}, 'minItems': 2, 'maxItems': 2}}
_ITEMS = {'type': 'object', 'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}}
_MESSAGE = {'type': 'object', 'additionalProperties': False, 'required': ['title', 'text'],
            'properties': {'title': {'type': 'string'}, 'text': {'type': 'string'}}}
_PAGE = {'type': 'object', 'additionalProperties': False, 'required': ['values', 'offered', 'items'],
         'properties': {'values': _VALUES, 'offered': _OFFERED, 'items': _ITEMS}}
_SAVED = {'type': 'object', 'additionalProperties': False, 'required': ['values', 'warnings'],
          'properties': {'values': _VALUES, 'warnings': {'type': 'array', 'items': _MESSAGE}}}
_DEFAULTS = {'type': 'object', 'additionalProperties': False, 'required': ['values'],
             'properties': {'values': _VALUES}}

# the control a refusal of the save is about
_REFUSAL_FIELDS = {'Film Residual Control': 'filmResidualControl', 'Maximum Particle Volume Fraction': 'maxParticleVolumeFraction', 'Under-Relaxation Factor Radiation Intensity': 'underRelaxationFactorRadiation',
                   'Multiphase Sub-Cycles per Time Step': 'multiphaseMaxIterationsPerTimeStep',
                   'Unsupported Combination': 'discretizationSchemeTime'}


def _db():
    from ..transaction import require_case
    return require_case()


def items(f) -> dict:
    """The choices each combo box offers."""
    out = {}
    for name in rules.COMBOS:
        out[name] = list(rules.time_items(f) if name == 'discretizationSchemeTime' else rules.scheme_items(f, name) if name in rules.SCHEME_ITEMS else rules.CHOICES[name])
    return out


def _state(db):
    f = rules.facts(db)
    v = rules.read(db, f)
    return f, v, rules.context(db, f, v), rules.offered(db, f, v)


def page_get() -> dict:
    db = _db()
    f, v, _ctx, o = _state(db)
    return {'values': v, 'offered': o, 'items': items(f)}


def page_facts() -> dict:
    """The case facts numerics.page.get decides with (conditions_rules.facts of the open case), for the page's
    load gates (FF-0771 steady rows, FF-0801 disabled reasons): the view reads them here, not from the store."""
    return rules.facts(_db())


def page_defaults() -> dict:
    db = _db()
    f, v, ctx, _o = _state(db)
    rules.reset(v, ctx, f)
    return {'values': v}


def _check(given, v, o, f) -> None:
    if not isinstance(given, dict):
        raise ValidationFailed(errors=[FieldError('values', 'wrong_type', '{control: value} is expected')])
    errors = [FieldError(f'values.{k}', 'unknown_field', f'{k!r} is not a control of the page')
              for k in given if k not in rules.KEYS]
    if errors:
        raise ValidationFailed(errors=errors)
    choices = items(f)
    for key, value in given.items():
        field = f'values.{key}'
        if key in rules.BOOLEAN_KEYS:
            if not isinstance(value, bool):
                errors.append(FieldError(field, 'wrong_type', 'true or false is expected'))
        elif key in rules.COMBOS:
            if not isinstance(value, str):
                errors.append(FieldError(field, 'wrong_type', 'one of the choices is expected'))
        elif not isinstance(value, str) and not _number_as_text(given, key, value):
            errors.append(FieldError(field, 'wrong_type', 'the text as typed, or a number, is expected'))
    if errors:
        raise ValidationFailed(errors=errors)


def _edit(db, f, v, ctx, given) -> None:
    """The edits in the order given, each checked against what the page offers
    after the ones before it (Point mode shows the location, Improve Stability
    enables the limiting factor, Local Euler shows the time-step limits)."""
    choices = items(f)
    for key, value in given.items():
        if value != v[key]:             # unchanged: nothing a person would have to do
            shown, enabled = rules.offered(db, f, v).get(key, (True, True))
            if not (shown and enabled):
                raise _not_offered(key, f'{key} is not shown or not enabled for this case')
            if key in rules.COMBOS and value not in choices[key]:
                raise _not_offered(key, f'{value!r} is not offered for {key}: {choices[key]}', value)
        rules.apply_edits(v, ctx, {key: value})


def page_save(values=None, reset=False) -> dict:
    """Edits as a person makes them, then the page's save; keys left out keep
    what the page shows."""
    from foamflow.coredb.unchanged_value_writer import UnchangedValueSkippingWriter
    db = _db()
    f, v, ctx, o = _state(db)
    if reset:
        rules.reset(v, ctx, f)
    given = {} if values is None else dict(values)
    _check(given, v, o, f)
    _edit(db, f, v, ctx, given)
    plan = rules.save_plan(db, v, ctx)
    warnings = [{'title': m['title'], 'text': m['text']} for m in plan['messages'] if not m['fatal']]
    if plan['refused']:
        last = plan['messages'][-1]
        field = 'values.' + _REFUSAL_FIELDS.get(last['title'], '')
        raise ValidationFailed(last['text'], errors=[_refusal(field.rstrip('.'), last)],
                               warnings=warnings)
    writer = UnchangedValueSkippingWriter()
    rules.queue(writer, plan['items'])
    if writer.write() > 0:
        text = writer.firstError().toMessage()
        raise ValidationFailed(text, errors=[FieldError('values', 'schema_refused', text, reason='invalid')], warnings=warnings)
    return {'values': rules.read(db), 'warnings': warnings}


def operations() -> list:
    return [
        Operation('numerics.page.get', FAMILY, page_get, (), result='object', result_schema=_PAGE,
                  description='the Numerical Conditions page after its load: values {control: value} keyed by '
                  "the controls' names (texts as shown, a choice's item, booleans for tick boxes, radios and "
                  'groups), offered {control: [shown, enabled]} and the choices of each combo box',
                  source=_PAGE_SRC + '._load'),
        Operation('numerics.page.save', FAMILY, page_save, (
            Param('values', 'object', required=False, default=None, nullable=True, schema=_VALUES,
                  description='{control: value} as numerics.page.get names them; keys left out keep what the '
                  'page shows. Edits act as a person\'s: typing a count or clicking MULES Global Bounds '
                  'unticks its Automatic box, picking a MULES variant unticks the variant\'s'),
            Param('reset', 'boolean', required=False, default=False,
                  description='Reset to Defaults first (the new-project values), then the edits')),
                  result='object', result_schema=_SAVED,
                  errors=_SAVE_ERRORS, writes=True, transaction='command',
                  refused_while_solver_runs=True,
                  description="the page's save: its checks (a refused film residual control, sub-cycle "
                  'Function1 or ddt(alpha) / sub-cycle combination, or a value the store refuses: '
                  'validation_failed, nothing written), warnings that let the save go on (a MULES number '
                  'or G residual that is not a number: that value is not saved; the sub-cycle check)',
                  source=_PAGE_SRC + '.save'),
        Operation('numerics.page.defaults', FAMILY, page_defaults, (), result='object', result_schema=_DEFAULTS,
                  description='the values Reset to Defaults puts on the page (nothing is saved; save with '
                  'numerics.page.save reset=true)', source=_PAGE_SRC + '._resetToDefaults'),
        live('numerics.editor.open', 'numerical_conditions_editors', 'open',
             (Param('editor', 'string', choices=EDITORS,
                    description='advanced, linear_solvers, scheme_overrides, relaxation_overrides, '
                    'region_numerics (offered for a multi-region or film case)'),),
             errors=('not_applicable',),
             description="opens one of the page's editors in the window, as its button does",
             source=_PAGE_SRC + '._advancedSetup'),
    ]


# ----------------------------------------------------------------------------- API_CONVENTIONS.md 2, 4.2, 4.3
_SAVE_ERRORS = ('validation_failed', 'no_case', 'busy', 'persistence_failed')


def _number_as_text(given, key, value) -> bool:
    """A finite JSON number for a text box is taken as its text (decision 2); the
    page's own checks then read it as they read what a person types."""
    import math
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return False
    given[key] = str(value)
    return True


def _not_offered(key, message, value=None):
    """A control the page hides or disables, or a choice it does not offer on this case:
    ``not_applicable`` on that field; a name that is no choice of the box at all: ``not_a_choice``."""
    known = value is None or value in rules.CHOICES.get(key, ())
    return ValidationFailed(message, errors=[FieldError(f'values.{key}', 'not_applicable' if known
                                                        else 'not_a_choice', message)])


# Q6 (owner 2026-11-19): the ddt / sub-cycle combination OpenFOAM v13 stops at is one rule over
# two controls, answered as the layout's two-field rule is (FF-0294): code ``cross_field``, rule
# ``unsupported_combination``, ``fields`` naming both controls. numerics.page.save, .save_shown and
# numerics.scheme_overrides.set (whose rows hold ddt(alpha)) answer it the same way.
COMBINATION_RULE = 'unsupported_combination'
COMBINATION_FIELDS = ('values.discretizationSchemeTime', 'values.multiphaseMaxIterationsPerTimeStep')


def combination_error(field, message, fields=COMBINATION_FIELDS, **extra) -> dict:
    from ..errors import cross_field_error
    return cross_field_error(field, message, rule=COMBINATION_RULE, fields=fields, **extra)


def _refusal(field, last) -> dict:
    """The page's own refusal: a rule over two controls (the ddt / sub-cycle combination) is
    ``cross_field`` (Q6); the others ``schema_refused``; the page's word kept as ``reason``."""
    if last['title'] == 'Unsupported Combination':
        return combination_error(field, last['text'], reason='refused')
    return FieldError(field, 'schema_refused', last['text'], reason='refused')


from . import shock_scheme_rule as _shock_scheme_rule  # noqa: E402,F401 -- T9-W2: registers save rule U-SHOCK-SCHEME


# T9-O2 (step O): op-level carrier of U-FILM-LTS (the time scheme combo picks the ddt default): a localEuler
# ddt on a standalone film case is refused by the page save itself with generation's text
# (case_generator.filmTimeSchemeError; the module builds no rDeltaT, localEulerDdt.C:44-53).
from ..save_rules import carries as _carries  # noqa: E402

page_save = _carries('numerics.page.save', 'U-FILM-LTS')(page_save)


# ---- MRMP / FF-0841 (lane C): the multiphase block is one region's ----------------------------------------
# numerics.page.get / save / defaults / facts take ``region``: the multiphase region whose block
# (regions/region/multiphase/numerics) the page shows and writes. Left out = the first region running a
# multiphase model; in a case with more than one multiphase region the save must name it (missing /
# required). A region that runs no multiphase model has no block: not_applicable. Appended so no cited line
# moves.
import contextlib  # noqa: E402


def _with_mp_region(region, fn, *args, **kwargs):
    with _mp_region_scope(region):
        return fn(*args, **kwargs)


@contextlib.contextmanager
def _mp_region_scope(region):
    """The multiphase region the rules read and write inside the block (None: the one already picked).
    The wrappers below call the def they replace by its kept name inside this block, so the static op-hop
    deriver (tools/exhaustive_validation/derive_verify_xpath.py, kept-name rebinding) still reaches the
    writes behind them."""
    from ..errors import NotFound
    db = _db()
    regions = db.getRegions()
    if region is not None:
        if region not in regions:
            raise NotFound(f'no region {region!r}', field='region')
        if len(regions) > 1 and region not in rules.mp_regions(db):
            message = (f'region {region!r} runs no multiphase model, so it has no multiphase numerics; give one '
                       f'of the multiphase regions {rules.mp_regions(db)}')
            raise ValidationFailed(message, errors=[FieldError('region', 'not_applicable', message)])
    if region is None:          # left out: the region already picked (the page's), else the default
        yield
        return
    token = rules.set_mp_region(region)
    try:
        yield
    finally:
        rules.reset_mp_region(token)


_page_get_before_region = page_get
_page_save_before_region = page_save
_page_defaults_before_region = page_defaults
_page_facts_before_region = page_facts


def page_get(region=None) -> dict:  # noqa: F811
    with _mp_region_scope(region):
        return _page_get_before_region()


def page_defaults(region=None) -> dict:  # noqa: F811
    with _mp_region_scope(region):
        return _page_defaults_before_region()


def page_facts(region=None) -> dict:  # noqa: F811
    with _mp_region_scope(region):
        return _page_facts_before_region()


def page_save(values=None, reset=False, region=None) -> dict:  # noqa: F811
    if region is None:
        mp = rules.mp_regions(_db())
        if len(mp) > 1:
            message = ('region: required when more than one region runs a multiphase model (one of '
                       + ', '.join(repr(r) for r in mp) + '); each region carries its own multiphase numerics')
            raise ValidationFailed(message, errors=[FieldError('region', 'missing', message, reason='required')])
    with _mp_region_scope(region):
        return _page_save_before_region(values, reset)


page_get.__wrapped__ = _page_get_before_region
page_save.__wrapped__ = _page_save_before_region
page_defaults.__wrapped__ = _page_defaults_before_region
page_facts.__wrapped__ = _page_facts_before_region

_operations_before_region = operations
_REGION = Param('region', 'string', required=False, default=None, nullable=True,
                description='the multiphase region whose multiphase block (regions/region/multiphase/numerics) is '
                            'read or written; left out = the first region running a multiphase model; required '
                            'by the save when more than one region runs one')


def operations() -> list:  # noqa: F811
    import dataclasses
    fns = {'numerics.page.get': page_get, 'numerics.page.save': page_save,
           'numerics.page.defaults': page_defaults}
    out = []
    for op in _operations_before_region():
        if op.id in fns:
            errors = tuple(op.errors) + tuple(e for e in ('validation_failed', 'not_found') if e not in op.errors)
            op = dataclasses.replace(op, fn=fns[op.id], params=(*op.params, _REGION), errors=errors)
        out.append(op)
    return out


operations.__wrapped__ = _operations_before_region


# ---- Owner decision 2026-12-09: the Moving Mesh rows on a static mesh ----------------------------------------------
# numerics.page.get does not offer moveMeshOuterCorrectors / correctMeshPhi / checkMeshCourantNo while no region's
# mesh moves (conditions_rules.MOVING_MESH_ROWS, the page's GW.6 Moving Mesh group). An edit to one of them is
# answered as every row the page does not offer (not_applicable on that field, the same text), with the reason and
# what makes it offered. Appended so no register-cited line moves.
_not_offered_before_moving_mesh = _not_offered


def _not_offered(key, message, value=None):  # noqa: F811
    if value is None and key in rules.MOVING_MESH_ROWS and not rules.mesh_moves():
        message = f'{message}: {rules.MOVING_MESH_REASON}'
    return _not_offered_before_moving_mesh(key, message, value)


_not_offered.__wrapped__ = _not_offered_before_moving_mesh


# ---- GW.7 PF-5 (2026-12-11): Apply Previous Correction while MULES is explicit: the reason and what enables it ----
_not_offered_before_pf5 = _not_offered


def _not_offered(key, message, value=None):  # noqa: F811
    if value is None and key == rules.PREVIOUS_CORRECTION:
        message = f'{message}: {rules.PREVIOUS_CORRECTION_REASON} (two-phase VoF and drift flux only)'
    return _not_offered_before_pf5(key, message, value)


_not_offered.__wrapped__ = _not_offered_before_pf5


# FF-1114c (R11.14 lane C): the run-stop D residual is offered only where D is solved.
_not_offered_before_ff1114c = _not_offered


def _not_offered(key, message, value=None):  # noqa: F811
    if value is None and key == 'displacementResidual':
        message = (f'{message}: the displacement run stop (PIMPLE residualControl D) is offered only for a '
                   'structural (solidDisplacement) case, the only module that solves D; a structural region of a '
                   'multi-region case states its own with numerics.structural_region.set residualControlD')
    return _not_offered_before_ff1114c(key, message, value)


_not_offered.__wrapped__ = _not_offered_before_ff1114c

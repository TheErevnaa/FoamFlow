# -*- coding: utf-8 -*-
"""Operations of the family ``run_conditions``: the Run Conditions page.

* ``run_conditions.settings.get`` -- the stored settings, as the page shows them;
* ``run_conditions.settings.set`` -- one save of the page (rule in ``rules.py``).
"""
from __future__ import annotations

import logging

from ..errors import ValidationFailed, field_refusal
from ..operations import Operation, Param
from . import rules

logger = logging.getLogger(__name__)

FAMILY = 'run_conditions'
PAGE = 'foamflow.view.solution.run_conditions.run_conditions_page.RunConditionsPage'


def _schema(kind):
    if kind == 'bool':
        return {'type': 'boolean'}
    if isinstance(kind, tuple):
        return {'type': 'string', 'enum': list(kind)}
    return {'type': ['number', 'string'] if kind == 'number' else 'string'}


SETTINGS_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': dict({key: dict(_schema(kind), description=label) for key, (_leaf, label, kind)
                        in rules.KEYS.items()},
                       transient={'type': 'boolean', 'description': 'read only (the answer of get); ignored'}),
}
_SETTINGS = Param('settings', 'object', required=False, default={}, schema=SETTINGS_SCHEMA,
                  description='the Run Conditions settings; keys left out keep their stored value. The time '
                              'stepping method, time step size, end time and report interval in seconds are '
                              'written for a transient case, the number of iterations and the report interval '
                              'in steps for a steady one; an empty LTS value clears it')
_LABELS = Param('labels', 'object', required=False, nullable=True,
                description='optional {key: label}: the words a store refusal names the value by '
                            '(the window passes its translated labels)')


def get() -> dict:
    from foamflow.coredb import coredb
    return rules.read(coredb.CoreDB())


def set_(settings: dict = None, labels: dict = None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.libdb import DocumentInvalid, ValueException
    settings = dict(settings or {})
    errors = rules.shape_refusals(settings)
    if errors:
        raise ValidationFailed(errors=errors)
    words = {k: label for k, (_leaf, label, _kind) in rules.KEYS.items()}
    words.update({k: v for k, v in (labels or {}).items() if isinstance(v, str)})
    db = coredb.CoreDB()
    stored = rules.read(db)
    transient = stored['transient']
    s = rules.merged(stored, settings)
    errors = rules.rule_refusals(s, transient)
    if errors:
        raise ValidationFailed(errors=errors)
    at = ['']
    try:
        _write(db, s, transient, words, at)
    except (ValueException, DocumentInvalid) as exc:
        raise ValidationFailed(errors=[field_refusal(at[0], exc)]) from exc
    return {'settings': {k: s[k] for k in rules.KEYS}, 'transient': transient}


def _write(db, s: dict, transient: bool, words: dict, at: list) -> None:
    from lxml import etree
    from foamflow.coredb.run_calculation_db import RunCalculationDB, setTimeControl
    x = rules.XPATH

    def put(key, value=None, label=True):
        at[0] = f'settings.{key}'
        leaf = rules.KEYS[key][0]
        if label:
            db.setValue(f'{x}/{leaf}', s[key] if value is None else value, words[key])
        else:
            db.setValue(f'{x}/{leaf}', s[key] if value is None else value)

    if transient:
        put('time_stepping_method', label=False)
        put('time_step_size')
        put('end_time')
        put('report_interval_seconds')
    else:
        put('number_of_iterations')
        put('report_interval_steps')
    put('max_courant_number')
    put('max_courant_number_vof')
    put('max_delta_t')
    for key in rules.LTS_KEYS:
        leaf, value = rules.KEYS[key][0], s[key].strip()
        at[0] = f'settings.{key}'
        if not value:
            # A3-07: a cleared field clears the stored value (blank means the v13 default)
            if db.exists(f'{x}/{leaf}'):
                db.setValue(f'{x}/{leaf}', '')
            continue
        try:
            db.setValue(f'{x}/{leaf}', value, words[key])
        except LookupError:
            # a project written before the leaf existed: add it; an old project's
            # sequence may refuse it, then the value is not applied and the save goes on
            try:
                db.addElementFromString(x, f'<{leaf} xmlns="{rules.NS}">{value}</{leaf}>')
            except (LookupError, ValueError, etree.DocumentInvalid) as e:
                logger.warning('could not create runConditions/%s (%s); the LTS coefficient was not applied',
                               leaf, e)
    if transient:
        yref = s['yref'].strip()
        at[0] = 'settings.yref'
        if db.exists(f'{x}/Yref'):
            db.setValue(f'{x}/Yref', yref)
        elif yref:
            try:
                db.addElementFromString(x, f'<Yref xmlns="{rules.NS}">{yref}</Yref>')
            except (LookupError, ValueError, etree.DocumentInvalid) as e:
                logger.warning('could not store runConditions/Yref (%s)', e)
    if s['retain_only_most_recent_files']:
        put('retain_only_most_recent_files', 'true', label=False)
        put('maximum_number_of_data_files')
    else:
        put('retain_only_most_recent_files', 'false', label=False)
    put('data_write_format')
    put('data_write_precision')
    put('time_precision')
    at[0] = 'settings.user_time_type'
    RunCalculationDB.setUserTimeType(s['user_time_type'], db)
    if s['user_time_type'] == 'engine':
        at[0] = 'settings.engine_omega'
        RunCalculationDB.setEngineOmega(s['engine_omega'], db)
    at[0] = 'settings.start_time'
    RunCalculationDB.setStartTime(s['start_time'].strip() or '0', db)
    at[0] = 'settings.write_control'
    control = s['write_control']
    setTimeControl({
        'startFrom': s['start_from'],
        'stopAt': s['stop_at'],
        'writeControl': control,
        'writeInterval': s['write_interval'].strip() if control in rules.INTERVAL_CONTROLS else '',
        'timeFormat': s['time_format'],
    }, db)


def operations() -> list:
    return [
        Operation('run_conditions.settings.get', FAMILY, get, (), result='object', errors=('no_case', 'validation_failed'),
                  description='the Run Conditions settings as the page shows them, and transient (whether '
                              'the case is transient: which of the time or iteration settings a save writes)',
                  source=PAGE + '._load'),
        Operation('run_conditions.settings.set', FAMILY, set_, (_SETTINGS, _LABELS), result='object',
                  errors=('validation_failed', 'persistence_failed', 'no_case'), writes=True, transaction='command',
                  description='one save of the Run Conditions page, in one transaction. Refused before '
                              'anything is written: LTS reference mass fractions that are not species/value '
                              'pairs (transient), a write interval that is not a whole number of steps >= 1 '
                              '(timeStep) or a positive number of seconds (clockTime, cpuTime); then the '
                              'store refuses the first value it does not take, and nothing is kept',
                  source=PAGE + '.save'),
    ]


# ---- local API review G-S3 (step 4, S2 phase 2): keys the time mode does not use are not dropped silently ----------
# A transient case writes the time stepping method, time step size, end time, report interval in seconds
# and the LTS Yref; a steady case writes the number of iterations and the report interval in steps
# (_write above). A key of the other mode is not written (OpenFOAM never reads it: nothing for v13 to
# stop on), so the save goes on, and its answer names, in `warnings`, every such key given with a value
# other than the stored one (a value the save did not apply). Appended so no cited line moves.
TRANSIENT_ONLY = ('time_stepping_method', 'time_step_size', 'end_time', 'report_interval_seconds', 'yref')
STEADY_ONLY = ('number_of_iterations', 'report_interval_steps')


def ignored_keys(stored: dict, settings: dict, transient: bool) -> list:
    """The keys of ``settings`` the time mode does not write whose value differs from the stored one."""
    def same(key):
        kind = rules.KEYS[key][2]
        value = settings[key]
        if kind in ('number', 'text') and not isinstance(value, (bool, list, dict)) and value is not None:
            value = rules.text(value)
        return value == stored.get(key)
    other = STEADY_ONLY if transient else TRANSIENT_ONLY
    return [k for k in other if k in settings and not same(k)]


_set_dropping_silently = set_


def set_(settings: dict = None, labels: dict = None) -> dict:  # noqa: F811 - see above
    from foamflow.coredb import coredb
    stored = rules.read(coredb.CoreDB())
    out = _set_dropping_silently(settings, labels)
    ignored = ignored_keys(stored, dict(settings or {}), out['transient'])
    mode = 'transient' if out['transient'] else 'steady'
    out['warnings'] = [{'field': f'settings.{k}', 'code': 'ignored',
                        'message': f'{rules.KEYS[k][1]} is not used by a {mode} case: not written'}
                       for k in ignored]
    return out


set_.__wrapped__ = _set_dropping_silently
_operations_without_warnings = operations


def operations() -> list:  # noqa: F811 - see above
    import dataclasses
    out = []
    for op in _operations_without_warnings():
        if op.id == 'run_conditions.settings.set':
            op = dataclasses.replace(op, description=op.description + (
                '. The answer lists in warnings [{field, code: ignored, message}] every key the time mode '
                'does not write (transient: number_of_iterations, report_interval_steps; steady: '
                'time_stepping_method, time_step_size, end_time, report_interval_seconds, yref) given '
                'with a value other than the stored one'))
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_warnings


# ---- FF-1117m (R11.15 D-WINT): a write interval the write control does not use is not dropped silently ---------------
# The page shows Write Interval only for timeStep / clockTime / cpuTime (run_conditions_page.py:258); for runTime and
# Automatic the interval written to controlDict is Report Interval Seconds (transient) or Report Interval Steps (steady)
# (control_dict.py:151, 161), which v13 reads as writeInterval (TimeIO.C:57). A write_interval given with any
# other control was stored as '' with warnings [] (test_31: write_interval 90 with runTime, controlDict kept 5).
_set_before_1117m = set_


def set_(settings: dict = None, labels: dict = None) -> dict:  # noqa: F811 - see above
    out = _set_before_1117m(settings, labels)
    given = str((settings or {}).get('write_interval', '') or '').strip()
    control = out['settings'].get('write_control')
    if given and control not in rules.INTERVAL_CONTROLS:
        where = 'report_interval_seconds' if out['transient'] else 'report_interval_steps'
        out['warnings'] = list(out.get('warnings') or []) + [{
            'field': 'settings.write_interval', 'code': 'ignored',
            'message': f'Write Interval is used only with write control timeStep, clockTime or cpuTime: not written. '
                       f'With write control {control} the write interval is {where}.'}]
    return out


set_.__wrapped__ = _set_before_1117m

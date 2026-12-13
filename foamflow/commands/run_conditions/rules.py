# -*- coding: utf-8 -*-
"""The Run Conditions page's rule: what one save writes, in which order, and
what it refuses before writing
(``foamflow.view.solution.run_conditions.run_conditions_page.RunConditionsPage.save``).

The settings are one plain dict (``KEYS``). ``read`` gives the stored
settings the way the page shows them; ``refusals`` checks the dict's shape
and the two rules the page checks before writing (the LTS reference mass
fractions of a transient case; the write interval of the step and
clock-time write controls); the store checks the numbers themselves.
"""
from __future__ import annotations

import math

from ..errors import FieldError

XPATH = '/runCalculation/runConditions'
NS = 'https://foamflow.org'

TIME_STEPPING_METHODS = ('fixed', 'adaptive')
DATA_WRITE_FORMATS = ('ascii',)     # binary is not offered: the case is always written ascii (FA-RG-14)
USER_TIME_TYPES = ('real', 'engine')
START_FROM = ('startTime', 'firstTime', 'latestTime')
STOP_AT = ('endTime', 'nextWrite')
WRITE_CONTROLS = ('auto', 'timeStep', 'runTime', 'clockTime', 'cpuTime')
TIME_FORMATS = ('general', 'fixed', 'scientific')
INTERVAL_CONTROLS = ('timeStep', 'clockTime', 'cpuTime')     # the write controls that take an interval

# key -> (leaf under runConditions or '', English label (the page's), kind)
KEYS = {
    'time_stepping_method': ('timeSteppingMethod', 'Time Stepping Method', TIME_STEPPING_METHODS),
    'time_step_size': ('timeStepSize', 'Time Step Size', 'number'),
    'end_time': ('endTime', 'End Time', 'number'),
    'report_interval_seconds': ('reportIntervalSeconds', 'Report Interval Seconds', 'number'),
    'number_of_iterations': ('numberOfIterations', 'Number of Iteration', 'number'),
    'report_interval_steps': ('reportIntervalSteps', 'Report Interval Interation Steps', 'number'),
    'max_courant_number': ('maxCourantNumber', 'Courant Number', 'number'),
    'max_courant_number_vof': ('VoFMaxCourantNumber', 'Courant Number For VoF', 'number'),
    'max_delta_t': ('maxDeltaT', 'Max Time Step Size', 'number'),
    'lts_smoothing_coeff': ('rDeltaTSmoothingCoeff', 'LTS Coefficient', 'number'),
    'lts_damping_coeff': ('rDeltaTDampingCoeff', 'LTS Coefficient', 'number'),
    'lts_alpha_temp': ('alphaTemp', 'LTS Coefficient', 'number'),
    'lts_alpha_y': ('alphaY', 'LTS Coefficient', 'number'),
    'yref': ('Yref', 'LTS Reference Mass Fractions', 'text'),
    'retain_only_most_recent_files': ('retainOnlyTheMostRecentFiles', 'Retain Only the Most Recent Files', 'bool'),
    'maximum_number_of_data_files': ('maximumNumberOfDataFiles', 'Maximum Number of Data Files', 'number'),
    'data_write_format': ('dataWriteFormat', 'Data Write Format', DATA_WRITE_FORMATS),
    'data_write_precision': ('dataWritePrecision', 'Data Write Precision', 'number'),
    'time_precision': ('timePrecision', 'Time Precision', 'number'),
    'user_time_type': ('', 'Time Control', USER_TIME_TYPES),
    'engine_omega': ('', 'Engine speed [rpm]', 'number'),
    'start_time': ('', 'Start Time', 'number'),
    'start_from': ('', 'Start From', START_FROM),
    'stop_at': ('', 'Stop At', STOP_AT),
    'write_control': ('', 'Write Control', WRITE_CONTROLS),
    'write_interval': ('', 'Write Interval', 'number'),
    'time_format': ('', 'Time Directory Format', TIME_FORMATS),
}
LTS_KEYS = ('lts_smoothing_coeff', 'lts_damping_coeff', 'lts_alpha_temp', 'lts_alpha_y')
READ_ONLY = ('transient',)          # in the answer of run_conditions.settings.get; ignored by set

YREF_REFUSED = 'LTS Reference Mass Fractions: enter species/value pairs, e.g. "O2 0.1 CH4 0.1".'
STEPS_REFUSED = 'Write Interval: enter a whole number of time steps, at least 1.'
SECONDS_REFUSED = 'Write Interval: enter a positive number of seconds.'


def _leaf(db, key: str, absent=''):
    try:
        return db.getValue(f'{XPATH}/{KEYS[key][0]}') or absent
    except LookupError:
        return absent


def read(db) -> dict:
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.run_calculation_db import RunCalculationDB, getTimeControl
    out = {key: db.getValue(f'{XPATH}/{leaf}') for key, (leaf, _l, kind) in KEYS.items()
           if leaf and key not in LTS_KEYS + ('yref',) and kind != 'bool'}
    out.update({key: _leaf(db, key) for key in LTS_KEYS + ('yref',)})
    out['retain_only_most_recent_files'] = db.getValue(f'{XPATH}/retainOnlyTheMostRecentFiles') == 'true'
    if out['data_write_format'] not in DATA_WRITE_FORMATS:
        out['data_write_format'] = 'ascii'          # an old project's binary is shown (and saved) as ascii
    out['user_time_type'] = RunCalculationDB.getUserTimeType(db)
    out['engine_omega'] = str(RunCalculationDB.getEngineOmega(db)).split('[')[0].strip()
    out['start_time'] = RunCalculationDB.getStartTime(db)
    control = getTimeControl(db)
    out.update({'start_from': control['startFrom'], 'stop_at': control['stopAt'],
                'write_control': control['writeControl'], 'write_interval': control['writeInterval'],
                'time_format': control['timeFormat']})
    out['transient'] = GeneralDB.isTimeTransient()
    return out


def text(value) -> str:
    if isinstance(value, bool) or value is None or isinstance(value, (list, dict)):
        raise TypeError(value)
    return value if isinstance(value, str) else str(value)


def shape_refusals(settings: dict) -> list:
    out = []
    for key, value in settings.items():
        if key in READ_ONLY:
            continue
        if key not in KEYS:
            out.append(FieldError(f'settings.{key}', 'unknown_field', f'{key!r} is not a Run Conditions setting'))
            continue
        _leaf_name, label, kind = KEYS[key]
        if kind == 'bool':
            if not isinstance(value, bool):
                out.append(FieldError(f'settings.{key}', 'wrong_type', f'{label}: give true or false'))
        elif isinstance(kind, tuple):
            if value not in kind:
                out.append(FieldError(f'settings.{key}', 'not_a_choice',
                                      f'{label}: {value!r} is not one of {list(kind)}', choices=list(kind)))
        else:
            try:
                text(value)
            except TypeError:
                out.append(FieldError(f'settings.{key}', 'wrong_type', f'{label}: give a {kind}'))
    return out


def _number_code(value: str, integer: bool = False) -> str:
    try:
        number = float(value)
    except ValueError:
        return 'empty' if not value else 'not_a_number'
    if not math.isfinite(number):          # FF-0868: int('nan') raised in the page's check
        return 'not_a_number'
    if integer and number != int(number):
        return 'not_an_integer'
    return 'out_of_range'


def rule_refusals(s: dict, transient: bool) -> list:
    """The page's checks before anything is written."""
    from foamflow.openfoam.system.writers.fv_solution_writers import parse_yref
    out = []
    yref = s['yref'].strip()
    if transient and yref and not parse_yref(yref):
        out.append(FieldError('settings.yref', 'schema_refused', YREF_REFUSED))
    control, interval = s['write_control'], s['write_interval'].strip()
    if control == 'timeStep' and not (interval.isdigit() and int(interval) >= 1):
        out.append(FieldError('settings.write_interval', _number_code(interval, integer=True), STEPS_REFUSED))
    if control in ('clockTime', 'cpuTime'):
        try:
            valid = float(interval) > 0
        except ValueError:
            valid = False
        if not valid:
            out.append(FieldError('settings.write_interval', _number_code(interval), SECONDS_REFUSED))
    if control in ('clockTime', 'cpuTime') and not _out_has(out, 'settings.write_interval') \
            and _number_code(interval) == 'not_a_number':          # FF-0868: 'inf' passed the '> 0' check above
        out.append(FieldError('settings.write_interval', 'not_a_number', SECONDS_REFUSED))
    return out


def _out_has(out: list, field: str) -> bool:
    return any(e.get('field') == field for e in out)


def merged(stored: dict, settings: dict) -> dict:
    out = {k: stored[k] for k in KEYS}
    out.update({k: v for k, v in settings.items() if k in KEYS})
    for key, (_leaf_name, _label, kind) in KEYS.items():
        if kind in ('number', 'text'):
            out[key] = text(out[key])
    return out


# --------------------------------------------------------------------------- FF-0343
# The two labels a refusal names the iteration count and the report interval by
# were misspelt ("Number of Iteration", "Report Interval Interation Steps"). The
# entries above keep their place (line cited by the register); the spelt labels
# replace them here, at the module tail, before any caller reads KEYS.
KEYS['number_of_iterations'] = ('numberOfIterations', 'Number of Iterations', 'number')
KEYS['report_interval_steps'] = ('reportIntervalSteps', 'Report Interval (Iteration Steps)', 'number')

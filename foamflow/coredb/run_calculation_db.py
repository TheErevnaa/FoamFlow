#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from foamflow.coredb import coredb


class TimeSteppingMethod(Enum):
    FIXED = "fixed"
    ADAPTIVE = "adaptive"


class DataWriteFormat(Enum):
    BINARY = "binary"
    ASCII = "ascii"


class RunCalculationDB:
    RUN_CALCULATION_XPATH = '/runCalculation'
    RUN_CONDITIONS_XPATH = '/runCalculation/runConditions'
    USER_TIME_XPATH = RUN_CONDITIONS_XPATH + '/userTime'

    # ── Generic user-time (time-control) registry (v46) ──────────────────────
    # controlDict `userTime` maps solver time to a user-facing time unit. This is
    # the ONLY place that enumerates the types; each maps to its per-type param
    # names. Orthogonal to dynamic mesh — any transient case may pick a user time.
    USER_TIME_TYPES = {
        'real':   (),            # seconds (default) — no userTime block emitted
        'engine': ('omega',),    # crank-angle degrees, omega [rpm]
    }

    @classmethod
    def getUserTimeType(cls, db=None) -> str:
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.USER_TIME_XPATH + '/type') or 'real'
        except LookupError:
            return 'real'

    @classmethod
    def setUserTimeType(cls, value: str, db=None):
        if db is None:
            db = coredb.CoreDB()
        db.setValue(cls.USER_TIME_XPATH + '/type', value)

    @classmethod
    def getEngineOmega(cls, db=None) -> str:
        """Engine speed as a dimensioned string, e.g. '1500 [rpm]'."""
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.USER_TIME_XPATH + '/engine/omega') or '1000 [rpm]'
        except LookupError:
            return '1000 [rpm]'

    @classmethod
    def setEngineOmega(cls, value, db=None):
        """Accepts a bare rpm number or a dimensioned string; stores 'N [rpm]'."""
        if db is None:
            db = coredb.CoreDB()
        s = str(value).strip()
        if '[' not in s:
            s = f'{s} [rpm]'
        db.setValue(cls.USER_TIME_XPATH + '/engine/omega', s)

    START_TIME_XPATH = RUN_CALCULATION_XPATH + '/runConditions/startTime'

    @classmethod
    def getStartTime(cls, db=None) -> str:
        """Absolute simulation start time (default '0'). A non-zero value (e.g.
        an engine crank-angle start '-180') drives controlDict startFrom
        startTime / startTime and the initial-field time directory."""
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.START_TIME_XPATH) or '0'
        except LookupError:
            return '0'

    @classmethod
    def setStartTime(cls, value, db=None):
        if db is None:
            db = coredb.CoreDB()
        db.setValue(cls.START_TIME_XPATH, str(value))


# GAP-V01-7/8/9/10/11/12/14: controlDict time controls (OpenFOAM 13 Time.C:101-131, :39-44,
# :46-55, TimeIO.C:87-99). Stored in the optional runConditions/timeControl container, so a
# project written before it existed reads the defaults, which are what the writer always wrote.
TIME_CONTROL_XPATH = RunCalculationDB.RUN_CONDITIONS_XPATH + '/timeControl'
TIME_CONTROL_DEFAULTS = {
    'startFrom': 'startTime',
    'stopAt': 'endTime',
    'writeControl': 'auto',
    'writeInterval': '',
    'timeFormat': 'general',
}
TIME_CONTROL_CHOICES = {
    'startFrom': ('startTime', 'firstTime', 'latestTime'),
    'stopAt': ('endTime', 'nextWrite'),
    'writeControl': ('auto', 'timeStep', 'runTime', 'clockTime', 'cpuTime'),
    'timeFormat': ('general', 'fixed', 'scientific'),
}


def getTimeControl(db=None) -> dict:
    if db is None:
        db = coredb.CoreDB()
    values = dict(TIME_CONTROL_DEFAULTS)
    for key in values:
        try:
            values[key] = db.getValue(f'{TIME_CONTROL_XPATH}/{key}') or values[key]
        except LookupError:
            pass
    return values


def setTimeControl(values: dict, db=None):
    """Store the time controls; creates the container in a project that has none."""
    if db is None:
        db = coredb.CoreDB()
    merged = {**TIME_CONTROL_DEFAULTS, **values}
    if not db.exists(TIME_CONTROL_XPATH):
        body = ''.join(f'<{k}>{merged[k]}</{k}>' for k in TIME_CONTROL_DEFAULTS)
        db.addElementFromString(
            RunCalculationDB.RUN_CONDITIONS_XPATH,
            f'<timeControl xmlns="https://foamflow.org">{body}</timeControl>')
        return
    for key in TIME_CONTROL_DEFAULTS:
        path = f'{TIME_CONTROL_XPATH}/{key}'
        if db.exists(path):
            db.setValue(path, merged[key])
        else:
            db.addElementFromString(
                TIME_CONTROL_XPATH, f'<{key} xmlns="https://foamflow.org">{merged[key]}</{key}>')

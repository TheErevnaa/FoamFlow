# -*- coding: utf-8 -*-
"""How often a monitor executes and writes: every N time steps, or at write time.

R2-fix3 T GG-688/753-758/785/797/806: v13 tutorials write monitors with
`writeControl writeTime` (e.g. incompressibleFluid/cylinder forces); the
Monitors dialogs offered only an integer step count.
"""

# R2-fix5 GFOS BFS-078: v13 timeControl.C:32-43 also offers outputTime and the physical-time
# controls; the latter read <prefix>Interval as a scalar (timeControl.C:130-150, label for
# timeStep/writeTime/outputTime).
TIME_CONTROLS = ('runTime', 'adjustableRunTime', 'clockTime', 'cpuTime')
WRITE_CONTROLS = ('timeStep', 'writeTime', 'outputTime') + TIME_CONTROLS + ('runTimes',)
# Controls that carry no interval of their own: runTimes (its times list). writeTime/outputTime
# read <prefix>Interval as a count of write times, default 1 (v13 timeControl.C:126-129, run on
# every intervalSteps_-th write time at :272-278), so they take the Write Interval box.
INTERVAL_FREE_CONTROLS = ('runTimes',)
WRITE_TIME_CONTROLS = ('writeTime', 'outputTime')


def monitorInterval(base):
    """The interval of a monitor base: a whole number of steps, or a time/seconds value for TIME_CONTROLS."""
    value = float(base.writeInterval)
    if getattr(base, 'writeControl', 'timeStep') in TIME_CONTROLS:
        return int(value) if value.is_integer() else value
    return int(value)


def monitorCadence(interval, writeControl: str = 'timeStep', options: dict | None = None) -> dict:
    """The execute/write control entries of a monitor function object.

    R2-fix5 GFOS MA-046: `runTimes` (timeControl.C:164-262) takes a list of times (`times`), or
    (time, interval) pairs (`frequencies`, with `repeat`) from `options`."""
    if writeControl not in WRITE_CONTROLS:
        raise ValueError(f'write control {writeControl!r} is not one of {WRITE_CONTROLS}')
    if writeControl == 'runTimes':
        return {**runTimesCadence(options or {}), **_timeWindow(options)}
    if writeControl in INTERVAL_FREE_CONTROLS:
        return {'executeControl': writeControl, 'writeControl': writeControl, **_timeWindow(options)}
    if writeControl in WRITE_TIME_CONTROLS:
        # a whole count of write times; 1 is v13's lookupOrDefault and is not written
        count = int(float(interval))
        steps = {} if count == 1 else {'executeInterval': count, 'writeInterval': count}
        return {'executeControl': writeControl, 'writeControl': writeControl, **steps, **_timeWindow(options)}
    return {'executeControl': writeControl, 'executeInterval': interval,
            'writeControl': writeControl, 'writeInterval': interval, **_timeWindow(options)}


def _timeWindow(options: dict | None) -> dict:
    """GAP-V06-22/23: startTime / endTime, read by every function object (timeControl.C:86-89)."""
    return {k: (options or {})[k] for k in ('startTime', 'endTime') if (options or {}).get(k) is not None}


_CADENCE_KEYS = tuple(p + k for p in ('execute', 'write') for k in ('Control', 'Interval', 'Times', 'Frequencies', 'Repeat')) + ('startTime', 'endTime')


def applyCadence(data: dict, cadence: dict | None) -> dict:
    """R2-fix5 GFOS: a generic function-object monitor's chosen write control (`options['cadence']`:
    control, interval, times / frequencies / repeat) replaces the execute/write entries its writer made."""
    if not cadence:
        return data
    control = cadence.get('control', 'timeStep')
    for key in _CADENCE_KEYS:
        data.pop(key, None)
    data.update(monitorCadence(cadence.get('interval', 1), control, cadence))
    return data


def runTimesCadence(options: dict) -> dict:
    """execute/write entries for `runTimes`: `<prefix>Times (..)` or `<prefix>Frequencies ((t f) ..)` + `<prefix>Repeat`."""
    times = [float(t) for t in options.get('times') or []]
    pairs = [(float(t), float(f)) for t, f in options.get('frequencies') or []]
    if not times and not pairs:
        raise ValueError('write control runTimes needs a list of times or of (time, interval) pairs')
    out = {}
    for prefix in ('execute', 'write'):
        out[prefix + 'Control'] = 'runTimes'
        if times:
            out[prefix + 'Times'] = times
        else:
            out[prefix + 'Frequencies'] = [list(p) for p in pairs]
            if options.get('repeat'):
                out[prefix + 'Repeat'] = 'true'
    return out

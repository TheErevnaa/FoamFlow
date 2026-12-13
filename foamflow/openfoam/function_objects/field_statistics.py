#!/usr/bin/env python
# -*- coding: utf-8 -*-


def _foFieldMinMaxBase(fields: list[str], rname: str) -> dict:
    """Generate a 'fieldMinMax' function object dictionary for v13.

    Reports min/max values and locations for specified fields.
    """
    data = {
        'type': 'fieldMinMax',
        'fields': fields,
        'log': 'false',
        'mode': 'magnitude',
    }

    if rname:
        data['region'] = rname

    return data


def foFieldMinMaxReport(fields: list[str], rname: str) -> dict:
    data = _foFieldMinMaxBase(fields, rname)
    data.update({
        'executeControl': 'onEnd',
        'writeControl': 'onEnd',
    })
    return data


MIN_MAX_MODES = ('magnitude', 'component')


def foFieldMinMaxMonitor(fields: list[str], rname: str, interval: int, options: dict | None = None) -> dict:
    data = _foFieldMinMaxBase(fields, rname)
    # FA-RH2-8: the stored mode (magnitude | component) reaches the entry; the v13 coded converter
    # (control_dict_writers.adjust_function_object) writes the component-wise extrema of a vector field for it
    mode = str((options or {}).get('mode') or 'magnitude')
    if mode not in MIN_MAX_MODES:
        raise ValueError(f'fieldMinMax mode must be one of {", ".join(MIN_MAX_MODES)}')
    data['mode'] = mode
    data.update({
        'executeControl': 'timeStep',
        'executeInterval': interval,
        'writeControl': 'timeStep',
        'writeInterval': interval,
    })
    return data


def _foFieldAverageBase(fields: list[str], rname: str) -> dict:
    """Generate a 'fieldAverage' function object dictionary for v13.

    Reports time-averaged field values. v13 reads each `fields` entry as a
    word, optionally followed by a dictionary (fieldAverageItemIO.C); a bare
    `{p {...}}` dictionary aborts with "expected word, found '{'". The
    averaging options are the function object's own defaults (fieldAverage.C
    reads mean, prime2Mean and base at its top level).
    """
    data = {
        'type': 'fieldAverage',
        'fields': list(fields),
        'mean': 'on',
        'prime2Mean': 'off',
        'base': 'iteration',
        'log': 'false',
    }

    if rname:
        data['region'] = rname

    return data


def foFieldAverageReport(fields: list[str], rname: str) -> dict:
    data = _foFieldAverageBase(fields, rname)
    data.update({
        'executeControl': 'onEnd',
        'writeControl': 'onEnd',
    })
    return data


def foFieldAverageMonitor(fields: list[str], rname: str, interval: int, options: dict | None = None) -> dict:
    # R2-fix2 K GG-023 GG-024: the average samples every time step and the
    # mean fields are written with the solution (v13 etc/caseDicts/functions/
    # fields/fieldAverage.cfg: writeControl writeTime); `interval` is not an
    # averaging stride.  prime2Mean is the user's choice (pitzDailyLES:
    # `#includeFunc fieldAverage(U, p, prime2Mean = yes)`).
    data = _foFieldAverageBase(fields, rname)
    data.update({
        'prime2Mean': 'on' if (options or {}).get('prime2Mean') else 'off',
        'executeControl': 'timeStep',
        'executeInterval': 1,
        'writeControl': 'writeTime',
    })
    applyFieldAverageOptions(data, options)  # R2-fix5 GFOS BFS-079
    return data


def applyFieldAverageOptions(data: dict, options: dict | None) -> dict:
    """R2-fix5 GFOS BFS-079: the rest of fieldAverage's keywords (fieldAverage.C:216-230,
    fieldAverageItemIO.C:54-56). Only what is set is written; the monitor's `base iteration` stays.

    options: base ('iteration' | 'time'), window (> 0), windowName, restartOnRestart, restartOnOutput,
    periodicRestart + restartPeriod, meanOffFields / prime2MeanFields (per-field switches).
    """
    options = options or {}
    if options.get('base') in ('iteration', 'time'):
        data['base'] = options['base']
    if (window := float(options.get('window') or 0)) > 0:
        data['window'] = window
        if options.get('windowName'):
            data['windowName'] = str(options['windowName'])
    for key in ('restartOnRestart', 'restartOnOutput'):
        if options.get(key):
            data[key] = 'true'
    if options.get('periodicRestart'):
        period = float(options.get('restartPeriod') or 0)
        if period <= 0:
            raise ValueError('fieldAverage periodicRestart needs a restartPeriod greater than zero')
        data['periodicRestart'] = 'true'
        data['restartPeriod'] = period
    meanOff = set(options.get('meanOffFields') or [])
    prime2On = set(options.get('prime2MeanFields') or [])
    if meanOff or prime2On:
        globalPrime2 = data.get('prime2Mean') == 'on'
        # R2-fix6 AUD-001: v13 fieldAverageTemplates.C:202-207 fatals "To calculate the prime-squared
        # average, the mean average must also be selected", so a field with prime2Mean on keeps its mean.
        data['fields'] = [
            (f, {'mean': 'off' if (f in meanOff and not (f in prime2On or globalPrime2)) else 'on',
                 'prime2Mean': 'on' if (f in prime2On or globalPrime2) else 'off'})
            if f in meanOff or f in prime2On else f
            for f in data['fields']]
    return data

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""'age' (residence time) function object writer (2026-06-12, Test 14).

Solves the steady age transport equation alongside the flow (cf.
tutorials/incompressibleFluid/roomResidenceTime). The GUI already emits the
matching numerics: div(phi,age) scheme (fv_schemes.py) and an 'age' solver
entry (fv_solution.py).
"""


AGE_EXECUTE_CONTROLS = ('timeStep', 'writeTime')


def _ageOptions(options: dict | None) -> dict:
    """The Age monitor's own controls, checked against v13 age.C:118-125."""
    options = dict(options or {})
    control = options.get('executeControl', 'timeStep')
    if control not in AGE_EXECUTE_CONTROLS:
        raise ValueError(f'age: executeControl {control!r} is not one of {AGE_EXECUTE_CONTROLS}')
    nCorr = int(options.get('nCorr', 5))  # DF-24: v13 default 5 (age.C:118-122)
    if nCorr < 1:
        raise ValueError('age: nCorr must be at least 1')
    return {'executeControl': control, 'nCorr': nCorr, 'diffusion': bool(options.get('diffusion', False))}  # DF-25: age.C:124


def _foAgeBase(rname: str | None) -> dict:
    data = {
        'type': 'age',
        # OpenFOAM 13 auto-loads libfieldFunctionObjects (codebase convention
        # enforced by test_no_libs_in_any_fo_file: omit the libs entry).
        # DF-24 / DF-25: the OpenFOAM 13 age defaults, nCorrectors 5 and
        # diffusion false (age.C:118-124), written as shown.
        'diffusion': 'off',
        'nCorrectors': 5,
        'log': 'true',
    }
    if rname:
        data['region'] = rname
    return data


def foAgeReport(rname: str | None) -> dict:
    data = _foAgeBase(rname)
    data.update({
        'executeControl': 'onEnd',
        'writeControl': 'onEnd',
    })
    return data


def foAgeMonitor(rname: str | None, interval: int, options: dict | None = None) -> dict:
    # GG-353: the Age monitor's solve cadence, correctors and diffusion are
    # the dialog's choices (options); the tutorial solves at writeTime.
    chosen = _ageOptions(options)
    data = _foAgeBase(rname)
    data['nCorrectors'] = chosen['nCorr']
    data['diffusion'] = 'on' if chosen['diffusion'] else 'off'
    data['executeControl'] = chosen['executeControl']
    if chosen['executeControl'] == 'timeStep':
        data['executeInterval'] = interval
    data['writeControl'] = 'writeTime'
    return data

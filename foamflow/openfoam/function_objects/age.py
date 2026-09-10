#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""'age' (residence time) function object writer (2026-06-12, Test 14).

Solves the steady age transport equation alongside the flow (cf.
tutorials/incompressibleFluid/roomResidenceTime). The GUI already emits the
matching numerics: div(phi,age) scheme (fv_schemes.py) and an 'age' solver
entry (fv_solution.py).
"""


def _foAgeBase(rname: str | None) -> dict:
    data = {
        'type': 'age',
        # OpenFOAM 13 auto-loads libfieldFunctionObjects (codebase convention
        # enforced by test_no_libs_in_any_fo_file: omit the libs entry).
        # Defaults follow the OpenFOAM 13 age FO: solve to convergence each
        # execute with diffusion off unless enabled.
        'diffusion': 'on',
        'nCorr': 10,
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


def foAgeMonitor(rname: str | None, interval: int) -> dict:
    data = _foAgeBase(rname)
    data.update({
        'executeControl': 'timeStep',
        'executeInterval': interval,
        'writeControl': 'writeTime',
    })
    return data

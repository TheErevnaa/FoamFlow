#!/usr/bin/env python
# -*- coding: utf-8 -*-


def _foPowerBase(patches: list[str], rname: str) -> dict:
    """Generate a 'power' function object dictionary for v13.

    The 'power' FO computes the mechanical power on specified patches:
        power = sum(p * phi) over patches

    Available in OpenFOAM v13 as a standard function object.
    """
    data = {
        'type': 'power',
        'patches': patches,
        'updateHeader': 'false',
        'log': 'false',
    }

    if rname:
        data['region'] = rname

    return data


def foPowerReport(patches: list[str], rname: str) -> dict:
    data = _foPowerBase(patches, rname)
    data.update({
        'executeControl': 'onEnd',
        'writeControl': 'onEnd',
    })
    return data


def foPowerMonitor(patches: list[str], rname: str, interval: int) -> dict:
    data = _foPowerBase(patches, rname)
    data.update({
        'executeControl': 'timeStep',
        'executeInterval': interval,
        'writeControl': 'timeStep',
        'writeInterval': interval,
    })
    return data

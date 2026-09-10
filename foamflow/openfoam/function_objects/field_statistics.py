#!/usr/bin/env python
# -*- coding: utf-8 -*-


def _foFieldMinMaxBase(fields: list[str], rname: str) -> dict:
    """Generate a 'fieldMinMax' function object dictionary for v13.

    Reports min/max values and locations for specified fields.
    """
    data = {
        'type': 'fieldMinMax',
        'fields': fields,
        'writeToFile': 'true',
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


def foFieldMinMaxMonitor(fields: list[str], rname: str, interval: int) -> dict:
    data = _foFieldMinMaxBase(fields, rname)
    data.update({
        'executeControl': 'timeStep',
        'executeInterval': interval,
        'writeControl': 'timeStep',
        'writeInterval': interval,
    })
    return data


def _foFieldAverageBase(fields: list[str], rname: str) -> dict:
    """Generate a 'fieldAverage' function object dictionary for v13.

    Reports time-averaged field values.
    """
    mean_fields = []
    for f in fields:
        mean_fields.append({
            f: {
                'mean': 'on',
                'prime2Mean': 'off',
                'base': 'iteration',
            }
        })

    data = {
        'type': 'fieldAverage',
        'fields': mean_fields,
        'writeToFile': 'true',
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


def foFieldAverageMonitor(fields: list[str], rname: str, interval: int) -> dict:
    data = _foFieldAverageBase(fields, rname)
    data.update({
        'executeControl': 'timeStep',
        'executeInterval': interval,
        'writeControl': 'timeStep',
        'writeInterval': interval,
    })
    return data

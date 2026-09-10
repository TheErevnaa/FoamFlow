#!/usr/bin/env python
# -*- coding: utf-8 -*-


def _foCutLayerAverageBase(
    patches: list[str],
    fields: list[str],
    direction: list[float],
    nLayers: int,
    rname: str
) -> dict:
    """Generate a 'cutLayerAverage' function object dictionary.

    Computes area-averaged field values on cross-sectional layers
    along a specified direction.

    If not available in v13, fallback to sampledSurfaces with
    cutting planes.
    """
    data = {
        'type': 'cutLayerAverage',
        'patches': patches,
        'fields': fields,
        'direction': direction,
        'nLayers': nLayers,
        'writeToFile': 'true',
        'log': 'false',
    }

    if rname:
        data['region'] = rname

    return data


def foCutLayerAverageReport(
    patches: list[str],
    fields: list[str],
    direction: list[float],
    nLayers: int,
    rname: str
) -> dict:
    data = _foCutLayerAverageBase(patches, fields, direction, nLayers, rname)
    data.update({
        'executeControl': 'onEnd',
        'writeControl': 'onEnd',
    })
    return data

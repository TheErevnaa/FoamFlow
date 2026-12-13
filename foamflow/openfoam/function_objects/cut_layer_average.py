#!/usr/bin/env python
# -*- coding: utf-8 -*-


def _foCutLayerAverageBase(
    patches: list[str],
    fields: list[str],
    direction: list[float],
    nLayers: int,
    rname: str
) -> dict:
    """Generate a v13 'cutLayerAverage' function object dictionary.

    OpenFOAM 13 ``cutLayerAverage::read`` (functionObjects/field/
    cutLayerAverage/cutLayerAverage.C) requires a cell zone (``cellZone``;
    generatedCellZone FATALs "cellZone not specified" without it), exactly one
    of ``direction``/``distance``, ``nPoints`` and a ``setFormat``. It has no
    ``patches`` or ``nLayers`` keyword: the layers are cut through the whole
    zone, so ``patches`` is accepted for caller compatibility and not emitted.
    Shape follows etc/caseDicts/functions/graphs/graphCutLayerAverage.
    """
    data = {
        'type': 'cutLayerAverage',
        'cellZone': 'all',
        'fields': fields,
        'direction': direction,
        'nPoints': int(nLayers),
        'interpolate': 'no',
        'axis': 'default',
        'setFormat': 'raw',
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

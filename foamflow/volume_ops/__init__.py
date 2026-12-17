#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Volume operations: the filters and numbers that run on the volume (R11.14 A2.4).

Read README.md in this folder.  Short form:

    from foamflow import volume_ops
    ref = volume_ops.refOf(graphic)                  # a VolumeRef
    res = await volume_ops.request('field.range', {'field': 'p'}, ref)

No module of this package imports PySide6, shiboken6, qasync or foamflow.main:
A2.3's data server imports it (tests/test_r1114_a24_volume_ops_contract.py).
"""
from foamflow.volume_ops.ref import DECOMPOSED, SERIAL, VolumeMeta, VolumeRef, VolumeRefError
from foamflow.volume_ops.registry import discover, kinds, lookup, volume_op
from foamflow.volume_ops.result import Result
from foamflow.volume_ops.view import LocalVolumeView, VolumeView
from foamflow.volume_ops.client import (
    ParamsNotPlain, ServerModeUnavailable, Superseded, VolumeReleased, adoptRead, canBlock, hold, holdAsync,
    holdTime, isHeld, isLocal, isRemote, refOf, release, request, requestBlocking)

__all__ = [
    'DECOMPOSED', 'SERIAL', 'VolumeMeta', 'VolumeRef', 'VolumeRefError',
    'discover', 'kinds', 'lookup', 'volume_op', 'Result', 'LocalVolumeView', 'VolumeView',
    'ParamsNotPlain', 'ServerModeUnavailable', 'Superseded', 'VolumeReleased', 'adoptRead', 'canBlock',
    'hold', 'holdAsync', 'holdTime', 'isHeld', 'isLocal', 'isRemote', 'refOf', 'release', 'request',
    'requestBlocking',
]

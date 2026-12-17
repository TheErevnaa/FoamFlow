#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""``Result``: what a volume operation gives back (A2.4 P1).

One of:
- ``polydata``: a ``vtkPolyData`` (surfaces, lines, points) for the screen;
- ``image``: a ``vtkImageData`` (voxel grid of a volume render);
- ``numbers``: a plain dict (ranges, counts, ids, probe values);
- ``blocks``: a dict ``name -> vtkPolyData`` (boundary patches);
- ``file``: the path of a file the operation wrote.

``reason`` says why a result is empty when it is empty on purpose (an
iso-value outside the field range, for instance).  ``info`` carries small
extras (timings, counts) the window may log.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

KINDS = ('polydata', 'image', 'numbers', 'blocks', 'file')


@dataclass
class Result:
    kind: str
    value: Any = None
    reason: Optional[str] = None
    info: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f'Result kind must be one of {KINDS}, got {self.kind!r}')

    @property
    def empty(self) -> bool:
        value = self.value
        if value is None:
            return True
        if self.kind in ('polydata', 'image'):
            return value.GetNumberOfPoints() == 0
        if self.kind in ('numbers', 'blocks'):
            return not value
        return False


def polydata(pd, reason: Optional[str] = None, **info) -> Result:
    return Result('polydata', pd, reason, info)


def emptyPolydata(reason: str, **info) -> Result:
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    return Result('polydata', vtkPolyData(), reason, info)


def image(img, reason: Optional[str] = None, **info) -> Result:
    return Result('image', img, reason, info)


def numbers(values: dict, reason: Optional[str] = None, **info) -> Result:
    return Result('numbers', dict(values), reason, info)


def blocks(values: dict, reason: Optional[str] = None, **info) -> Result:
    return Result('blocks', dict(values), reason, info)


def file(path, reason: Optional[str] = None, **info) -> Result:
    return Result('file', str(path), reason, info)

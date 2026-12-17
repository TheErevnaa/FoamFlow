#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""``VolumeRef``: the window's handle on a volume the data server holds (A2.4 P1).

The window never holds the internal mesh.  It holds a ``VolumeRef``: which case,
time, region and source (one folder or processor folders), the generation of the
read, and the metadata the window shows without asking (bounds, cell and point
counts, polyhedra count, field names, field ranges once asked).

``GetBounds()``, ``GetNumberOfCells()`` and ``GetNumberOfPoints()`` answer from
the metadata, so the window code that only reads those (graphic_view,
time_toolbar, scene_tools) needs no edit.  Any other VTK call raises
``VolumeRefError`` naming the request to use instead.
"""
from __future__ import annotations

import itertools
import math
import threading
from dataclasses import dataclass, field
from typing import Optional

SERIAL = 'SERIAL'           # one folder (reconstructed case)
DECOMPOSED = 'DECOMPOSED'   # processor folders

_counter = itertools.count(1)
_counterLock = threading.Lock()


def newKey(prefix: str = 'vol') -> str:
    with _counterLock:
        return f'{prefix}-{next(_counter)}'


class VolumeRefError(TypeError):
    """A VTK call on a ``VolumeRef``: the volume is not in the window.

    Not an AttributeError on purpose: ``getattr(ref, name, None)`` and ``hasattr``
    must not hide a window site that still expects a VTK grid."""


#: VTK calls the window made on the internal mesh -> the request that answers them.
_REQUEST_FOR = {
    'GetCellData': "a compute request that names its fields; ranges: 'field.range'",
    'GetPointData': "a compute request that names its fields; ranges: 'field.range'",
    'GetScalarRange': "'field.range'",
    'GetCell': "'select.byid' or 'locate.point'",
    'GetCellType': "'volume.meta' (cellTypes census)",
    'GetPoints': "a compute request; the window gets polydata back, never the volume",
    'GetPoint': "'locate.nearest'",
    'FindCell': "'locate.point'",
    'FindPoint': "'locate.nearest'",
    'NewInstance': 'a compute request (scaffold.*, stream.*, section.*, probe.*, selection.*)',
    'ShallowCopy': 'a compute request (scaffold.*, stream.*, section.*, probe.*, selection.*)',
    'DeepCopy': 'a compute request (scaffold.*, stream.*, section.*, probe.*, selection.*)',
    'GetActualMemorySize': "'volume.meta'",
}


@dataclass
class VolumeMeta:
    bounds: tuple = (0.0, -1.0, 0.0, -1.0, 0.0, -1.0)   # VTK's "empty" bounds
    nCells: int = 0
    nPoints: int = 0
    nPolyhedra: int = 0
    cellTypes: dict = field(default_factory=dict)       # VTK cell type -> count
    cellFields: dict = field(default_factory=dict)      # name -> number of components
    pointFields: dict = field(default_factory=dict)     # name -> number of components
    nPieces: int = 0                                     # internalMesh leaves held
    ranges: dict = field(default_factory=dict)          # (name, component, points) -> (min, max)

    def asDict(self) -> dict:
        return {'bounds': tuple(self.bounds), 'nCells': self.nCells, 'nPoints': self.nPoints,
                'nPolyhedra': self.nPolyhedra, 'cellTypes': dict(self.cellTypes),
                'cellFields': dict(self.cellFields), 'pointFields': dict(self.pointFields),
                'nPieces': self.nPieces}


class VolumeRef:
    """See the module notes.  Plain data: picklable, no VTK object inside."""

    __slots__ = ('case', 'time', 'region', 'source', 'generation', 'key', 'meta')

    def __init__(self, case: str, time: str, region: str = '', source: str = SERIAL,
                 generation: int = 0, key: Optional[str] = None, meta: Optional[VolumeMeta] = None):
        self.case = str(case)
        self.time = str(time)
        self.region = region or ''
        self.source = source or SERIAL
        self.generation = int(generation or 0)
        self.key = key or newKey()
        self.meta = meta if meta is not None else VolumeMeta()

    # -- what the window may ask without a request ---------------------------
    def GetBounds(self, out=None):
        bounds = tuple(float(b) for b in self.meta.bounds)
        if out is not None:         # VTK's GetBounds(double[6]) form
            for i, value in enumerate(bounds):
                out[i] = value
            return None
        return bounds

    def GetNumberOfCells(self) -> int:
        return int(self.meta.nCells)

    def GetNumberOfPoints(self) -> int:
        return int(self.meta.nPoints)

    @property
    def layout(self) -> str:
        return 'decomposed' if self.source == DECOMPOSED else 'reconstructed'

    @property
    def hasPolyhedra(self) -> bool:
        return self.meta.nPolyhedra > 0

    def fieldNames(self, points: bool = False) -> list:
        return sorted(self.meta.pointFields if points else self.meta.cellFields)

    def knownRange(self, name: str, component=None, points: bool = False):
        """A range already answered by 'field.range' (None when not asked yet)."""
        return self.meta.ranges.get((name, component, bool(points)))

    def isEmpty(self) -> bool:
        return self.meta.nCells == 0

    # -- identity ------------------------------------------------------------
    def __bool__(self) -> bool:     # `graphic.internalMesh or data` keeps the ref
        return True

    def __eq__(self, other) -> bool:
        return isinstance(other, VolumeRef) and other.key == self.key

    def __hash__(self) -> int:
        return hash(self.key)

    def __repr__(self) -> str:
        return (f'VolumeRef({self.key}: case={self.case!r} time={self.time} region={self.region!r} '
                f'source={self.source} cells={self.meta.nCells})')

    def __getstate__(self):
        return {s: getattr(self, s) for s in self.__slots__}

    def __setstate__(self, state):
        for s in self.__slots__:
            object.__setattr__(self, s, state[s])

    # -- everything else is a named error ------------------------------------
    def __getattr__(self, name: str):
        if name.startswith('__') or name.startswith('_'):
            raise AttributeError(name)
        hint = _REQUEST_FOR.get(name)
        if hint is None and name[:1].isupper():
            hint = "a volume_ops request (foamflow.volume_ops.client.request(kind, params, ref))"
        if hint is None:
            raise AttributeError(f'{type(self).__name__!s} has no attribute {name!r}')
        raise VolumeRefError(
            f'{name}() was called on a VolumeRef ({self.key}). The internal mesh is not in the window '
            f'(R11.14 A2.4): use {hint}.')


def isFiniteRange(rng) -> bool:
    return (rng is not None and len(rng) == 2
            and all(isinstance(v, (int, float)) and math.isfinite(v) for v in rng))

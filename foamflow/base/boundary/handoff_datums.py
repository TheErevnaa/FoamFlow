#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Imported datums of a FoamMesh hand-off (plan part 3, G5; HO3 wave 3 lane W3B).

Every datum point, axis, plane and coordinate system of the FoamCAD model arrives in
``setup.datums[]`` with its name. They have no purpose attached. FoamFlow lists them under
"Imported datums" (the import summary) and offers them, by name, wherever a dialog takes a point,
a direction, a plane or a coordinate system:

* a point -> a probe / monitor point, the reference pressure location;
* a plane (point and normal) or an axis (point and direction) -> a sampling plane;
* a coordinate system (origin, e1, e2) -> a porous zone's frame.

Nothing is created from a datum until the person picks it: the pickers fill the dialog's fields,
and the dialog's own OK or Save stores them through its operation. The API reads the same list
through ``mesh.handoff.datums``.

Shapes read (part 1, 9.3): ``{id, name, kind, ...}`` with kind ``point`` (``position`` or
``point``), ``axis`` (``point``/``origin`` and ``direction``/``axis``), ``plane`` (``point`` and
``normal``) and ``frame`` (``origin``, ``e1``, ``e2``; ``coordinateSystem`` read as frame). A datum
whose FoamMesh check failed, or whose vectors are malformed, is not offered.

No Qt, no FoamMesh import.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable, List, Optional

from foamflow.openfoam.polymesh import foammesh_handoff as fh

KIND_POINT = 'point'
KIND_AXIS = 'axis'
KIND_PLANE = 'plane'
KIND_FRAME = 'frame'
KINDS = (KIND_POINT, KIND_AXIS, KIND_PLANE, KIND_FRAME)
_ALIASES = {'coordinateSystem': KIND_FRAME, 'csys': KIND_FRAME, 'coordinate_system': KIND_FRAME,
            'line': KIND_AXIS}
KIND_TEXT = {KIND_POINT: 'point', KIND_AXIS: 'axis', KIND_PLANE: 'plane', KIND_FRAME: 'coordinate system'}


@dataclass(frozen=True)
class Datum:
    id: str
    name: str
    kind: str
    point: Optional[List[float]] = None       # point; axis / plane base point; frame origin
    direction: Optional[List[float]] = None   # axis direction; plane normal
    e1: Optional[List[float]] = None          # frame
    e2: Optional[List[float]] = None          # frame

    def toDict(self) -> dict:
        return asdict(self)

    @property
    def label(self) -> str:
        return f'{self.name} ({KIND_TEXT.get(self.kind, self.kind)})'


def _first(item: fh.CarriedItem, *keys) -> Optional[List[float]]:
    for k in keys:
        v = item.vector(k)
        if v is not None:
            return v
    return None


def _datum(item: fh.CarriedItem) -> Optional[Datum]:
    kind = str(item.data.get('kind') or '')
    kind = _ALIASES.get(kind, kind)
    name = item.name or item.id
    if kind not in KINDS or not name:
        return None
    did = item.id or f'datum:{name}'
    if kind == KIND_POINT:
        p = _first(item, 'position', 'point', 'origin')
        return Datum(did, name, kind, point=p) if p else None
    if kind == KIND_AXIS:
        p, d = _first(item, 'point', 'origin', 'position'), _first(item, 'direction', 'axis')
        return Datum(did, name, kind, point=p, direction=d) if p and d and any(d) else None
    if kind == KIND_PLANE:
        p, n = _first(item, 'point', 'origin', 'position'), _first(item, 'normal')
        return Datum(did, name, kind, point=p, direction=n) if p and n and any(n) else None
    o, e1, e2 = _first(item, 'origin', 'point'), _first(item, 'e1'), _first(item, 'e2')
    return Datum(did, name, kind, point=o, e1=e1, e2=e2) if o and e1 and e2 and any(e1) and any(e2) else None


def datumsOf(handoff: Optional[fh.Handoff], kinds: Optional[Iterable[str]] = None) -> List[Datum]:
    """The usable datums of the file, of the given kinds (all when None), in the file's order."""
    if handoff is None:
        return []
    wanted = set(kinds) if kinds is not None else set(KINDS)
    out = []
    for item in handoff.usableSetupItems('datums'):
        d = _datum(item)
        if d is not None and d.kind in wanted:
            out.append(d)
    return out


def skippedDatums(handoff: Optional[fh.Handoff]) -> List[dict]:
    """``[{name, reason}]`` of the datums that are not offered (a failed check or a malformed entry)."""
    if handoff is None:
        return []
    out = []
    for item in handoff.datums():
        name = item.name or item.id or '?'
        if item.failed:
            out.append({'name': name, 'reason': item.reason or 'FoamMesh check failed'})
        elif _datum(item) is None:
            out.append({'name': name, 'reason': 'kind or vectors not readable'})
    return out


def offeredDatums(kinds: Optional[Iterable[str]] = None) -> List[Datum]:
    """The open case's imported datums of the given kinds (none without a .foammesh hand-off)."""
    try:
        return datumsOf(fh.current(), kinds)
    except Exception:  # noqa: BLE001 - an unreadable hand-off offers nothing
        return []


def fmt(value: float) -> str:
    return format(float(value), '.12g')


def unit(v: List[float]) -> List[float]:
    n = sum(c * c for c in v) ** 0.5
    return [c / n for c in v] if n > 0 else list(v)


# ------------------------------------------------- HO3 wave 4 lane W4B (Q-F5 gate; module tail)
# Imported datums come from the setup block: read only when the case's setup block may be read (owner
# decision Q-F5, base/boundary/handoff_setup.py setupGated). Appended so no cited line moves (FF-H712).
_datumsOf_ungated = datumsOf
_skippedDatums_ungated = skippedDatums


def _datumsOf_gated(handoff: Optional[fh.Handoff], kinds: Optional[Iterable[str]] = None) -> List[Datum]:
    from foamflow.base.boundary import handoff_setup
    return _datumsOf_ungated(handoff_setup.setupGated(handoff), kinds)


def _skippedDatums_gated(handoff: Optional[fh.Handoff]) -> List[dict]:
    from foamflow.base.boundary import handoff_setup
    return _skippedDatums_ungated(handoff_setup.setupGated(handoff))


_datumsOf_gated.__wrapped__ = _datumsOf_ungated
_skippedDatums_gated.__wrapped__ = _skippedDatums_ungated
datumsOf = _datumsOf_gated
skippedDatums = _skippedDatums_gated

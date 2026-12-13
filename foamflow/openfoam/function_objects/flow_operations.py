#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Net, forward, reverse and absolute flow through a surface (CS E, deep audit P3-03).

A pure builder: no CoreDB, no Qt, no file writes. ``flowFunctionObjects``
returns the two OpenFOAM v13 ``surfaceFieldValue`` dictionaries on the flux
field (``phi`` by default) over a boundary patch, a list of patches or a face
zone:

* net       ``sum`` of the face fluxes (``orientedSum`` on a face zone, see below),
* absolute  ``sumMag`` of the face fluxes, the sum of their magnitudes.

``combine(net, absolute)`` turns the two numbers into the four flows:
forward = (absolute + net) / 2 and reverse = (absolute - net) / 2, the reverse
flow reported as a positive magnitude.

v13 keywords, confirmed in
``src/functionObjects/field/fieldValues/surfaceFieldValue/surfaceFieldValue.C``:

* the selection is chosen by key (``selectionTypeNames.select(dict)``):
  ``faceZone``, ``patch``, ``patches`` or ``sampledSurface`` (L59-64);
* ``operation`` names include ``sum``, ``sumMag`` and ``orientedSum`` (L74-76);
  ``sumMag`` is ``gSum(weights*cmptMag(values))``, ``orientedSum`` is
  ``gSum(signs*weights*values)`` (surfaceFieldValueTemplates.C L230-243);
* the face signs are the face zone's ``flipMap`` (L139) and 1 on a patch
  (L197), so on a face zone ``sum`` ignores the zone's orientation while
  ``orientedSum`` follows it. The net flow through a face zone therefore uses
  ``orientedSum``; on patches both are the same and ``sum`` is used;
* ``fields`` is read by ``fieldValue`` (fieldValue.C L90).

A sampled surface (a cut) is refused: only vol fields can be sampled onto it,
so the face flux cannot be summed there.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence, Union

#: the selection keys this builder emits (v13 surfaceFieldValue selectionTypeNames)
FLOW_SELECTIONS = ('patch', 'patches', 'faceZone')

#: forward / reverse are not meaningful when the absolute flow is at or below this
NEAR_ZERO_FLOW = 1e-12


class FlowSurfaceRefused(ValueError):
    """A surface on which the flow operations cannot be built; the text says why."""


@dataclass(frozen=True)
class FlowFunctionObjects:
    """The two function objects of one flow report and the names they run under."""
    netName: str
    absoluteName: str
    net: dict
    absolute: dict
    netOperation: str          # 'sum' on patches, 'orientedSum' on a face zone

    def functions(self) -> dict:
        """{name: dictionary} for a controlDict ``functions`` entry or a report run."""
        return {self.netName: self.net, self.absoluteName: self.absolute}


@dataclass(frozen=True)
class FlowSplit:
    """Net, absolute, forward and reverse flow. ``reverse`` is a positive
    magnitude. A value is None when an input was unknown; ``note`` then (or when
    the absolute flow is near zero, or the inputs disagree) says why."""
    net: Optional[float]
    absolute: Optional[float]
    forward: Optional[float]
    reverse: Optional[float]
    note: str = ''


def flowRefusal(selection: str) -> Optional[str]:
    """Why the flow operations cannot run on a ``selection`` of this kind, or None."""
    if selection in FLOW_SELECTIONS:
        return None
    if selection == 'sampledSurface':
        return ('net, forward, reverse and absolute flow sum the face flux phi, a surface field; '
                'only vol fields can be sampled onto a cut surface, so this version refuses it. '
                'Use a boundary patch or a face zone.')
    return f'unknown surface selection {selection!r}; expected one of {", ".join(FLOW_SELECTIONS)}'


def _base(selection: str, name: Union[str, Sequence[str]], field: str, operation: str,
          region: str, cadence: Optional[dict]) -> dict:
    data = {
        'type': 'surfaceFieldValue',

        selection: list(name) if selection == 'patches' else name,
        'surfaceFormat': 'none',
        'fields': [field],
        'operation': operation,

        'writeFields': 'false',

        'log': 'false',
    }
    if cadence:
        data.update(cadence)
    else:
        data.update({
            'executeControl': 'onEnd',

            'writeControl': 'onEnd',
        })
    if region:
        data['region'] = region
    return data


def flowFunctionObjects(selection: str, name: Union[str, Sequence[str]], *, field: str = 'phi',
                        region: str = '', prefix: str = 'flow',
                        cadence: Optional[dict] = None) -> FlowFunctionObjects:
    """The ``sum`` and ``sumMag`` surfaceFieldValue dictionaries of the flux
    ``field`` over a patch (``selection='patch'``, ``name`` a patch), several
    patches (``'patches'``, ``name`` a list) or a face zone (``'faceZone'``).

    Without ``cadence`` both run once at the end (a report, like
    ``foSurfaceFieldValueReport``); a ``cadence`` dict (e.g. from
    ``cadence.monitorCadence``) replaces that for a monitor.
    Raises FlowSurfaceRefused for a sampled surface or an unknown selection."""
    refusal = flowRefusal(selection)
    if refusal:
        raise FlowSurfaceRefused(refusal)
    if selection == 'patches':
        names = [str(n) for n in ([name] if isinstance(name, str) else name) if str(n)]
        if not names:
            raise FlowSurfaceRefused('select at least one patch')
        name = names
    elif not isinstance(name, str) or not name.strip():
        raise FlowSurfaceRefused(f'select a {"face zone" if selection == "faceZone" else "patch"}')
    if not field:
        raise FlowSurfaceRefused('select the flux field')
    netOperation = 'orientedSum' if selection == 'faceZone' else 'sum'
    return FlowFunctionObjects(
        netName=f'{prefix}_net', absoluteName=f'{prefix}_absolute',
        net=_base(selection, name, field, netOperation, region, cadence),
        absolute=_base(selection, name, field, 'sumMag', region, cadence),
        netOperation=netOperation)


def combine(net: Optional[float], absolute: Optional[float], *,
            nearZero: float = NEAR_ZERO_FLOW) -> FlowSplit:
    """FlowSplit(net, absolute, forward, reverse, note) with
    forward = (absolute + net) / 2 and reverse = (absolute - net) / 2 >= 0."""
    if net is None or absolute is None:
        missing = ' and '.join(n for n, v in (('net', net), ('absolute', absolute)) if v is None)
        return FlowSplit(net, absolute, None, None,
                         f'the {missing} flow is unknown, so forward and reverse flow are unknown')
    net, absolute = float(net), float(absolute)
    if not (math.isfinite(net) and math.isfinite(absolute)):
        return FlowSplit(net, absolute, None, None, 'the net or absolute flow is not a finite number')
    if absolute < 0:
        return FlowSplit(net, absolute, None, None,
                         f'the absolute flow {absolute:g} is negative; it is a sum of magnitudes')
    notes = []
    slack = 1e-9 * max(absolute, abs(net)) + nearZero
    if abs(net) > absolute + slack:
        return FlowSplit(net, absolute, None, None,
                         f'the net flow {net:g} exceeds the absolute flow {absolute:g}; the two values '
                         'do not come from the same surface, field and time')
    forward = max(0.0, (absolute + net) / 2.0)
    reverse = max(0.0, (absolute - net) / 2.0)
    if absolute <= nearZero:
        notes.append(f'the absolute flow is near zero ({absolute:g} <= {nearZero:g}); '
                     'there is no flow to split into forward and reverse')
    return FlowSplit(net, absolute, forward, reverse, ' '.join(notes))


def splitFaceFluxes(fluxes: Sequence[float], *, nearZero: float = NEAR_ZERO_FLOW) -> FlowSplit:
    """``combine`` of the net (sum) and absolute (sum of magnitudes) of face
    fluxes, as the two function objects compute them on a patch."""
    values = [float(v) for v in fluxes]
    return combine(sum(values), sum(abs(v) for v in values), nearZero=nearZero)


__all__ = ['FLOW_SELECTIONS', 'NEAR_ZERO_FLOW', 'FlowSurfaceRefused', 'FlowFunctionObjects', 'FlowSplit',
           'flowRefusal', 'flowFunctionObjects', 'combine', 'splitFaceFluxes']

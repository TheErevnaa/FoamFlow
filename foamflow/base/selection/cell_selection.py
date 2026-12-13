#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Cell selection definition: a whole-cell selection of one solver region.

A definition names one region, a scope inside it (the whole region, a cell
zone, a cell set or an axis-aligned box tested at the cell centre) and a flat
list of conditions combined with all (AND) or any (OR).  A matching cell
counts with its full volume.

Pure module: dataclasses, a versioned JSON codec, validation of a definition
on its own, and the one-line text written into exports.  No Qt, no CoreDB,
no file access.

Bounds are stored in the field file's units (m3 for the cell volume);
``Bound.shown`` keeps the value and unit as the user typed them and is never
used for a comparison.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from typing import Optional

VERSION = 1

SCOPE_KINDS = ('region', 'cellZone', 'cellSet', 'box')
QUANTITY_KINDS = ('field', 'cellVolume', 'expression')
COMPONENTS = ('magnitude', 'x', 'y', 'z', '')
COMBINE_MODES = ('all', 'any')
POINT_DATA_POLICIES = ('refuse', 'average')


class DefinitionFormatError(ValueError):
    """A stored definition text that cannot be decoded (bad JSON, unknown version)."""


@dataclass(frozen=True)
class Bound:
    value: float
    inclusive: bool = True
    shown: str = ''


@dataclass(frozen=True)
class Quantity:
    kind: str = 'field'
    field: str = ''
    component: str = ''
    expressionId: str = ''


@dataclass(frozen=True)
class Condition:
    quantity: Quantity
    lower: Optional[Bound] = None
    upper: Optional[Bound] = None


@dataclass(frozen=True)
class Scope:
    kind: str = 'region'
    zone: str = ''
    cellSet: str = ''
    boxMin: Optional[tuple] = None
    boxMax: Optional[tuple] = None


@dataclass(frozen=True)
class CellSelectionDefinition:
    v: int = VERSION
    region: str = ''
    scope: Scope = field(default_factory=Scope)
    conditions: tuple = ()
    combine: str = 'all'
    pointData: str = 'refuse'

    def withConditions(self, *conditions: Condition) -> 'CellSelectionDefinition':
        return replace(self, conditions=tuple(conditions))


# -- JSON codec ---------------------------------------------------------------

def _boundToDict(b: Optional[Bound]):
    if b is None:
        return None
    return {'value': float(b.value), 'inclusive': bool(b.inclusive), 'shown': str(b.shown)}


def toDict(defn: CellSelectionDefinition) -> dict:
    s = defn.scope
    return {
        'v': int(defn.v),
        'region': defn.region,
        'scope': {'kind': s.kind, 'zone': s.zone, 'cellSet': s.cellSet,
                  'boxMin': None if s.boxMin is None else [float(x) for x in s.boxMin],
                  'boxMax': None if s.boxMax is None else [float(x) for x in s.boxMax]},
        'conditions': [{'quantity': {'kind': c.quantity.kind, 'field': c.quantity.field,
                                     'component': c.quantity.component,
                                     'expressionId': c.quantity.expressionId},
                        'lower': _boundToDict(c.lower), 'upper': _boundToDict(c.upper)}
                       for c in defn.conditions],
        'combine': defn.combine,
        'pointData': defn.pointData,
    }


def _boundFromDict(d) -> Optional[Bound]:
    if d is None:
        return None
    if not isinstance(d, dict) or 'value' not in d:
        raise DefinitionFormatError(f'a bound must be an object with a "value": {d!r}')
    try:
        value = float(d['value'])
    except (TypeError, ValueError):
        raise DefinitionFormatError(f'bound value {d["value"]!r} is not a number') from None
    return Bound(value=value, inclusive=bool(d.get('inclusive', True)), shown=str(d.get('shown', '')))


def _vec(v):
    if v is None:
        return None
    try:
        out = tuple(float(x) for x in v)
    except (TypeError, ValueError):
        raise DefinitionFormatError(f'box corner {v!r} is not three numbers') from None
    if len(out) != 3:
        raise DefinitionFormatError(f'box corner {v!r} is not three numbers')
    return out


def fromDict(d: dict) -> CellSelectionDefinition:
    if not isinstance(d, dict):
        raise DefinitionFormatError('a cell selection definition must be a JSON object')
    v = d.get('v')
    if v != VERSION:
        raise DefinitionFormatError(
            f'cell selection definition version {v!r} is not supported (this FoamFlow reads version {VERSION})')
    s = d.get('scope') or {}
    if not isinstance(s, dict):
        raise DefinitionFormatError('"scope" must be an object')
    scope = Scope(kind=str(s.get('kind', 'region')), zone=str(s.get('zone', '') or ''),
                  cellSet=str(s.get('cellSet', '') or ''),
                  boxMin=_vec(s.get('boxMin')), boxMax=_vec(s.get('boxMax')))
    conditions = []
    for c in d.get('conditions') or ():
        if not isinstance(c, dict):
            raise DefinitionFormatError(f'a condition must be an object: {c!r}')
        q = c.get('quantity') or {}
        if not isinstance(q, dict):
            raise DefinitionFormatError(f'a quantity must be an object: {q!r}')
        quantity = Quantity(kind=str(q.get('kind', 'field')), field=str(q.get('field', '') or ''),
                            component=str(q.get('component', '') or ''),
                            expressionId=str(q.get('expressionId', '') or ''))
        conditions.append(Condition(quantity=quantity, lower=_boundFromDict(c.get('lower')),
                                    upper=_boundFromDict(c.get('upper'))))
    return CellSelectionDefinition(v=VERSION, region=str(d.get('region', '') or ''), scope=scope,
                                   conditions=tuple(conditions), combine=str(d.get('combine', 'all')),
                                   pointData=str(d.get('pointData', 'refuse')))


def encode(defn: CellSelectionDefinition) -> str:
    """The stored JSON text of ``defn`` (stable key order)."""
    return json.dumps(toDict(defn), sort_keys=True, ensure_ascii=False, allow_nan=False)


def decode(text: str) -> CellSelectionDefinition:
    """The definition stored in ``text``; DefinitionFormatError on bad JSON or an unknown ``v``."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as e:
        raise DefinitionFormatError(f'cell selection definition is not valid JSON: {e}') from None
    return fromDict(data)


# -- validation ---------------------------------------------------------------

def _finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def quantityLabel(q: Quantity) -> str:
    """Short text of a quantity: ``|U|``, ``U.y``, ``T``, ``cell volume``, ``expression e1``."""
    if q.kind == 'cellVolume':
        return 'cell volume'
    name = q.field if q.kind == 'field' else f'expression {q.expressionId}'
    if q.component == 'magnitude':
        return f'|{name}|'
    if q.component in ('x', 'y', 'z'):
        return f'{name}.{q.component}'
    return name


def validate(defn: CellSelectionDefinition) -> list:
    """Problems of ``defn`` on its own (no mesh needed); [] when it is complete."""
    errors: list = []
    if defn.v != VERSION:
        errors.append(f'Definition version {defn.v!r} is not supported (expected {VERSION}).')
    if not isinstance(defn.region, str):
        errors.append('The region must be a name.')
    if defn.combine not in COMBINE_MODES:
        errors.append(f'Unknown match mode "{defn.combine}" (use all or any).')
    if defn.pointData not in POINT_DATA_POLICIES:
        errors.append(f'Unknown point-data policy "{defn.pointData}" (use refuse or average).')

    s = defn.scope
    if s.kind not in SCOPE_KINDS:
        errors.append(f'Unknown scope "{s.kind}".')
    elif s.kind == 'cellZone' and not s.zone.strip():
        errors.append('Enter the cell zone name.')
    elif s.kind == 'cellSet' and not s.cellSet.strip():
        errors.append('Enter the cell set name.')
    elif s.kind == 'box':
        if s.boxMin is None or s.boxMax is None or len(s.boxMin) != 3 or len(s.boxMax) != 3:
            errors.append('A box needs a min and a max corner of three numbers each.')
        elif not all(_finite(x) for x in (*s.boxMin, *s.boxMax)):
            errors.append('Every box corner coordinate must be a finite number.')
        else:
            for axis, lo, hi in zip('xyz', s.boxMin, s.boxMax):
                if float(lo) > float(hi):
                    errors.append(f'Box min {axis} ({lo:g}) is above box max {axis} ({hi:g}).')

    for i, c in enumerate(defn.conditions, start=1):
        q = c.quantity
        where = f'Condition {i}'
        if q.kind not in QUANTITY_KINDS:
            errors.append(f'{where}: unknown quantity "{q.kind}".')
            continue
        if q.component not in COMPONENTS:
            errors.append(f'{where}: unknown component "{q.component}" (use magnitude, x, y, z or none).')
        if q.kind == 'field' and not q.field.strip():
            errors.append(f'{where}: choose a field.')
        if q.kind == 'expression' and not q.expressionId.strip():
            errors.append(f'{where}: choose an expression.')
        if q.kind == 'cellVolume' and q.component:
            errors.append(f'{where}: the cell volume has no component.')
        if c.lower is None and c.upper is None:
            errors.append(f'{where} ({quantityLabel(q)}) has no bound: give a lower or an upper bound.')
            continue
        bad = False
        for side, b in (('lower', c.lower), ('upper', c.upper)):
            if b is not None and not _finite(b.value):
                errors.append(f'{where}: the {side} bound must be a finite number.')
                bad = True
        if bad or c.lower is None or c.upper is None:
            continue
        lo, hi = float(c.lower.value), float(c.upper.value)
        if lo > hi:
            errors.append(f'{where} ({quantityLabel(q)}): the lower bound {lo:g} is above the upper bound {hi:g}.')
        elif lo == hi and not (c.lower.inclusive and c.upper.inclusive):
            errors.append(f'{where} ({quantityLabel(q)}): equal bounds with an exclusive side never match.')
    return errors


# -- description --------------------------------------------------------------

def _num(b: Bound) -> str:
    return b.shown.strip() if b.shown and b.shown.strip() else f'{float(b.value):g}'


def describeCondition(c: Condition) -> str:
    label = quantityLabel(c.quantity)
    if c.quantity.kind == 'cellVolume':
        label = 'V'
    unit = ' m3' if c.quantity.kind == 'cellVolume' else ''

    def text(b: Bound) -> str:
        return _num(b) if b.shown.strip() else _num(b) + unit

    if c.lower is not None and c.upper is not None:
        return (f'{text(c.lower)} {"≤" if c.lower.inclusive else "<"} {label} '
                f'{"≤" if c.upper.inclusive else "<"} {text(c.upper)}')
    if c.lower is not None:
        return f'{label} {"≥" if c.lower.inclusive else ">"} {text(c.lower)}'
    if c.upper is not None:
        return f'{label} {"≤" if c.upper.inclusive else "<"} {text(c.upper)}'
    return f'{label} (no bound)'


def describeScope(s: Scope) -> str:
    if s.kind == 'cellZone':
        return f'zone {s.zone}'
    if s.kind == 'cellSet':
        return f'set {s.cellSet}'
    if s.kind == 'box':
        lo = ', '.join(f'{float(x):g}' for x in (s.boxMin or ()))
        hi = ', '.join(f'{float(x):g}' for x in (s.boxMax or ()))
        return f'box [{lo}]–[{hi}] (cell centre)'
    return ''


def describe(defn: CellSelectionDefinition) -> str:
    """One-line definition text, e.g. ``region fluid ∩ zone room ∩ (|U| < 0.5 m/s)``."""
    parts = [f'region {defn.region}' if defn.region else 'region (single)']
    scope = describeScope(defn.scope)
    if scope:
        parts.append(scope)
    if defn.conditions:
        joiner = ' and ' if defn.combine == 'all' else ' or '
        parts.append('(' + joiner.join(describeCondition(c) for c in defn.conditions) + ')')
    return ' ∩ '.join(parts)

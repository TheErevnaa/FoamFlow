#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One colour scale for several graphics (R11.26, plan section D).

Two or more graphics of the same quantity can share one scale: one legend, one colour map, one number of levels, one
number format, and a range from the smallest to the largest value of the members that are shown. It happens only when
it is asked for. The group is kept in each member's render options (``colormap.linkGroup``), so it is saved with the
project; what a member had before is kept beside it (``colormap.ownScale``) and comes back when it leaves the group.
"""
from __future__ import annotations

import json
import logging
from uuid import uuid4

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QColor

from foamflow.base.graphic.color_scheme import ColormapScheme
from foamflow.base.render import colormap_options as O

logger = logging.getLogger(__name__)

OWN_SCALE = 'colormap.ownScale'
_COLOURS = ('customMinColor', 'customMaxColor')
_PLAIN = ('numberOfLevels', 'useCustomRange', 'customRangeMin', 'customRangeMax', 'clipToRange', 'useCustomColorScheme')
#: placement, the group itself and what it replaced stay each graphic's own
_NOT_SHARED = (O.LINK_GROUP, OWN_SCALE, 'colormap.x', 'colormap.y', 'colormap.w', 'colormap.h',
               'colormap.orientation')


class CannotShare(ValueError):
    """The graphics do not show the same quantity in the same unit."""


def _options(graphic) -> dict:
    options = getattr(graphic, 'renderOptions', None)
    return options if options is not None else {}


def _sharedOptions(graphic) -> dict:
    return {k: v for k, v in _options(graphic).items() if k.startswith('colormap.') and k not in _NOT_SHARED}


# ---- which graphics fit together ------------------------------------------ #
def quantity(graphic) -> tuple:
    """(solver field, component, unit shown): the same for graphics that can share."""
    from foamflow.base.units import field_units
    from foamflow.openfoam.solver_field import getSolverFieldName
    field = getattr(graphic, 'field', None)
    component = None
    try:
        from foamflow.base.constants import FieldType
        if field.type == FieldType.VECTOR:
            component = getattr(graphic.fieldComponent, 'name', None)
    except Exception:       # noqa: BLE001 - a field without a type is a scalar
        logger.debug('field type unreadable', exc_info=True)
    try:
        unit = field_units.graphicDisplay(graphic).unit
    except Exception:       # noqa: BLE001 - no case: the quantity alone decides
        unit = ''
    return getSolverFieldName(field), component, unit


def colouredByValue(graphic) -> bool:
    """Some part of the graphic takes its colours from the field (whether or not its eye is on)."""
    items = list((getattr(graphic, 'displayItems', None) or {}).values())
    if not items:
        return _options(graphic).get('kind') != 'dpm'
    return any(not getattr(item, 'solidColor', False) for item in items)


def whyNot(graphic, other) -> str:
    """Why ``other`` cannot share the scale of ``graphic``; '' when it can."""
    tr = QCoreApplication.translate
    if not colouredByValue(other):
        return tr('ColourSharing', 'It is not coloured by a value.')
    if quantity(graphic) != quantity(other):
        return tr('ColourSharing', 'It shows another quantity: {0}.').format(
            getattr(other, 'fieldDisplayName', '') or quantity(other)[0])
    return ''


def groupOf(graphic) -> str:
    return O.linkGroup(graphic)


def members(graphic, candidates) -> list:
    """The graphics of ``candidates`` sharing one scale with ``graphic`` (itself included); [] when it shares none."""
    return O.groupMembers(graphic, candidates) if groupOf(graphic) else []


# ---- the scale of one graphic --------------------------------------------- #
def scaleOf(graphic) -> dict:
    out = {name: getattr(graphic, name, None) for name in _PLAIN}
    out['colorScheme'] = getattr(getattr(graphic, 'colorScheme', None), 'name', None)
    for name in _COLOURS:
        colour = getattr(graphic, name, None)
        out[name] = colour.name(QColor.NameFormat.HexArgb) if isinstance(colour, QColor) else None
    out['options'] = _sharedOptions(graphic)
    return out


def setScale(graphic, scale: dict) -> None:
    for name in _PLAIN:
        if scale.get(name) is not None:
            setattr(graphic, name, scale[name])
    scheme = scale.get('colorScheme')
    if scheme in ColormapScheme.__members__:
        graphic.colorScheme = ColormapScheme[scheme]
    for name in _COLOURS:
        if scale.get(name):
            setattr(graphic, name, QColor(scale[name]))
    options = _options(graphic)
    for key in _sharedOptions(graphic):
        del options[key]
    options.update(scale.get('options') or {})


# ---- share and separate --------------------------------------------------- #
def share(graphics, candidates=()) -> list:
    """``graphics`` get one scale, the look of the first one's. Members of a group one of them is in already come
    along (looked up in ``candidates``). Returns every member. Raises ``CannotShare`` and changes nothing when two
    of them show different quantities."""
    wanted = []
    for g in graphics:
        for m in members(g, candidates) or [g]:
            if all(m is not x for x in wanted):
                wanted.append(m)
    if len(wanted) < 2:
        raise CannotShare(QCoreApplication.translate('ColourSharing', 'Choose two or more graphics.'))
    first = wanted[0]
    for other in wanted[1:]:
        reason = whyNot(first, other)
        if reason:
            raise CannotShare(f'{other.name}: {reason}')
    if not groupOf(first):
        _remember(first)
        if not _sameFixedRange(wanted):         # else the range is that of the members, from the smallest to the largest
            first.useCustomRange = False
            _options(first).pop(O.LOCKED_RANGE, None)
        _options(first)[O.LINK_GROUP] = uuid4().hex
    group, scale = groupOf(first), scaleOf(first)
    for other in wanted[1:]:
        if groupOf(other) != group:
            if not groupOf(other):
                _remember(other)
            _options(other)[O.LINK_GROUP] = group
        setScale(other, scale)
    return wanted


def _sameFixedRange(graphics) -> bool:
    """RG-175: all of them have one and the same fixed range; joining their scales keeps it."""
    from foamflow.base.units.field_units import RANGE_UNIT_KEY
    try:
        ranges = {(float(g.customRangeMin), float(g.customRangeMax), _options(g).get(RANGE_UNIT_KEY),
                   _options(g).get(O.LOCKED_RANGE)) for g in graphics}
    except (TypeError, ValueError, AttributeError):
        return False
    return len(ranges) == 1 and all(getattr(g, 'useCustomRange', False) for g in graphics)


def follow(graphic, candidates) -> tuple[list, bool]:
    """``graphic`` was edited (and is being saved): the members of its group take the same scale. Returns
    (the other graphics that changed, whether ``graphic`` left the group because it shows another quantity now)."""
    others = [m for m in members(graphic, candidates) if m.uuid != graphic.uuid]
    if others and whyNot(others[0], graphic):
        _options(graphic).pop(O.LINK_GROUP, None)       # the new quantity keeps the settings just made for it
        _options(graphic).pop(OWN_SCALE, None)
        return [], True
    return spread(graphic, others), False


def _remember(graphic) -> None:
    _options(graphic)[OWN_SCALE] = json.dumps(scaleOf(graphic))


def _leave(graphic) -> None:
    options = _options(graphic)
    options.pop(O.LINK_GROUP, None)
    try:
        own = json.loads(options.pop(OWN_SCALE, '') or '{}')
    except ValueError:
        own = {}
    if own:
        setScale(graphic, own)


def separate(graphic, candidates, everyone: bool = False) -> list:
    """``graphic`` (or, with ``everyone``, the whole group) goes back to its own scale and range. A group of one is
    no group: the last member leaves too. Returns the graphics that changed."""
    group = members(graphic, candidates)
    if not group:
        return []
    leaving = group if everyone or len(group) <= 2 else [graphic]
    for g in leaving:
        _leave(g)
    return leaving


def spread(source, targets) -> list:
    """An edit of the shared legend made on ``source`` reaches the other members. Returns those that changed."""
    scale, changed = scaleOf(source), []
    for other in targets:
        if other is not source and scaleOf(other) != scale:
            setScale(other, scale)
            changed.append(other)
    return changed

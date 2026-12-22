#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""UI2 A7 (PKG-10, UI-E-005): one vocabulary and one meaning for the colour-scale range.

The legend pop-up, the colour-map dialog and the graphic editor offer the same four
choices (ParaView's names) and read / write the same ``Graphic`` state, so a saved
scene keeps loading and nothing is stored under a new key:

=========  ===========================================  ====================================
mode       meaning                                      stored as
=========  ===========================================  ====================================
auto       data range of this time step (automatic)     none of the three below
global     data range over all time steps                renderOptions ``colormap.range=global``
scaff      data range of the visible surfaces only      ``relevantScaffoldsOnly``
custom     the typed Min / Max                           ``useCustomRange`` + customRangeMin/Max
=========  ===========================================  ====================================

"Lock current range" freezes the range now in force for every time step
(renderOptions ``colormap.lockedRange``, CMAP-05); a custom range wins over it.
"""
from __future__ import annotations

from foamflow.base.render import colormap_options as O
from foamflow.base.units import field_units

# the ids are the ones the graphic editor's Range box has always carried
TIME, ALL_TIMES, VISIBLE, CUSTOM = 'auto', 'global', 'scaff', 'custom'

RANGE_KEY = 'colormap.range'

# (mode, label, tooltip): the same words in the pop-up, the dialog and the editor.
MODES = (
    (TIME, 'Data range, this time step', 'Rescale to the data range of the time step shown.'),
    (ALL_TIMES, 'Data range, all time steps', 'Rescale to the data range over every time step.'),
    (VISIBLE, 'Visible data range', 'Rescale to the values of the surfaces that are visible.'),
    (CUSTOM, 'Custom range', 'Use the Min and Max typed here.'),
)
LOCK_TEXT = 'Lock current range'
UNLOCK_TEXT = 'Unlock range'
LOCK_TIP = 'Keep the range now in force for every time step.'
LOCK_CUSTOM_TIP = 'A custom range already stays the same at every time step; choose an automatic range to lock one.'


def canLock(graphic) -> bool:
    """RG-208: a lock only means something on an automatic range (a custom range wins over it);
    an existing lock can always be taken off."""
    return isLocked(graphic) or rangeMode(graphic) != CUSTOM


def modeLabels() -> list[tuple[str, str]]:
    return [(mode, label) for mode, label, _tip in MODES]


def rangeMode(graphic) -> str:
    """The mode ``graphic`` is in (custom > visible > all time steps > this step)."""
    if getattr(graphic, 'useCustomRange', False):
        return CUSTOM
    if getattr(graphic, 'relevantScaffoldsOnly', False):
        return VISIBLE
    options = getattr(graphic, 'renderOptions', None) or {}
    if str(options.get(RANGE_KEY, '') or '') == 'global':
        return ALL_TIMES
    return TIME


def setRangeMode(graphic, mode: str, low=None, high=None) -> str:
    """Put ``graphic`` in ``mode`` (state only; the caller redraws / persists).

    Custom takes ``low`` / ``high`` when given, else keeps the typed values, else
    starts from the range now shown."""
    if mode not in {m for m, _l, _t in MODES}:
        raise ValueError(f'unknown colour-scale range mode {mode!r}')
    options = graphic.renderOptions
    graphic.useCustomRange = mode == CUSTOM
    if mode == CUSTOM:
        if low is not None and high is not None:
            graphic.customRangeMin, graphic.customRangeMax = f'{float(low):g}', f'{float(high):g}'
            field_units.stampRangeUnit(graphic)     # A4-01: typed in the shown unit
        elif not _customUsable(graphic):
            # GH U-2: the custom range is in the shown unit (Pa for kinematic pressure)
            from foamflow.view.results.graphics import legend_units
            low, high = legend_units.shownRange(graphic, float(graphic.rangeMin), float(graphic.rangeMax))
            graphic.customRangeMin = f'{low:g}'
            graphic.customRangeMax = f'{high:g}'
            field_units.stampRangeUnit(graphic)
        return mode
    graphic.relevantScaffoldsOnly = mode == VISIBLE
    if mode == ALL_TIMES:
        options[RANGE_KEY] = 'global'
    else:
        options.pop(RANGE_KEY, None)
    return mode


def _customUsable(graphic) -> bool:
    try:
        return float(graphic.customRangeMin) < float(graphic.customRangeMax)
    except (TypeError, ValueError):
        return False


def isLocked(graphic) -> bool:
    options = getattr(graphic, 'renderOptions', None) or {}
    return O.parseRange(options.get(O.LOCKED_RANGE)) is not None


def lockCurrentRange(graphic):
    """Freeze the range now in force; returns (low, high) or None when none is known yet."""
    rng = O.effectiveRange(graphic)
    if rng is None:
        return None
    lo, hi = rng
    if not lo < hi:
        hi = lo + (abs(lo) * 1e-6 or 1e-6)
    graphic.renderOptions[O.LOCKED_RANGE] = f'{lo:g},{hi:g}'
    return lo, hi


def unlockRange(graphic) -> None:
    graphic.renderOptions.pop(O.LOCKED_RANGE, None)


def badgeText(graphic) -> str:
    """Short word the legend carries: how its range is decided."""
    mode = rangeMode(graphic)
    if mode == CUSTOM:
        return 'fixed'
    if isLocked(graphic):
        return 'locked'
    return 'auto'


def typedRangeValid(low, high):
    """(low, high) floats when both parse and low < high, else None."""
    try:
        low, high = float(low), float(high)
    except (TypeError, ValueError):
        return None
    return (low, high) if low < high else None

# -*- coding: utf-8 -*-
"""Colour legend in the shown unit (GH U-2).

The mappers colour with the stored values (kinematic pressure p/rho on an
incompressible case).  When the unit module shows those values in Pa
(``field_units.Display.factor`` = reference density), the legend gets its own
copy of the colour table whose range is the stored range x factor: the same
colours, labelled in Pa.  The copy follows every later change of the original
table (an observer on its ModifiedEvent).  With factor 1 the legend uses the
original table, as before.
"""
from __future__ import annotations

import logging

from vtkmodules.vtkCommonCore import vtkCommand, vtkLookupTable

from foamflow.base.units import field_units

logger = logging.getLogger(__name__)

#: id(actor) -> state dict
_states: dict = {}


def graphicDisplay(graphic) -> field_units.Display:
    try:
        return field_units.graphicDisplay(graphic)
    except Exception:   # noqa: BLE001 - a unit problem never breaks the legend
        logger.debug('legend unit not resolved', exc_info=True)
        return field_units.Display()


def copyScaled(source: vtkLookupTable, target: vtkLookupTable, factor: float) -> None:
    """``target`` = ``source`` with its range x ``factor`` (same colours)."""
    target.DeepCopy(source)
    lo, hi = source.GetTableRange()
    target.SetTableRange(lo * factor, hi * factor)
    for i in range(source.GetNumberOfTableValues()):
        # re-inserted after the range change so Build() keeps these colours
        target.SetTableValue(i, *source.GetTableValue(i))


def labelFormat(actor, graphic, own=False) -> None:
    """The numbers of a legend in the number format of its graphic (contour, arrows, lines and particles alike).
    ``own``: this is the legend of the graphic's own colours."""
    if own:
        _ownLegends[graphic.uuid] = actor
    try:
        from foamflow.base.graphic import props_xml as props
        from foamflow.base.render import label_format
        options = getattr(graphic, 'renderOptions', None) or {}
        label_format.dress(actor, props.getStr(options, 'colormap.format', label_format.DEFAULT_FORMAT))
    except Exception:   # noqa: BLE001
        logger.debug('legend label format kept', exc_info=True)


def _release(actor) -> None:
    state = _states.pop(id(actor), None)
    if state is None:
        return
    source, tag = state.get('source'), state.get('tag')
    if source is not None and tag is not None:
        source.RemoveObserver(tag)


def fieldDisplay(fieldName: str, region: str = '') -> field_units.Display:
    """The display of a solver field by name (a legend of another field than
    the graphic's, such as the arrows' own colour field, A4-07)."""
    try:
        return field_units.reportDisplay(fieldName, region=region)
    except Exception:   # noqa: BLE001 - a unit problem never breaks the legend
        logger.debug('legend unit of %s not resolved', fieldName, exc_info=True)
        return field_units.Display()


def apply(actor, lut, graphic, display=None) -> float:
    """Point ``actor`` (a vtkScalarBarActor) at a legend table for ``lut`` in
    the unit ``graphic``'s field is shown in (or ``display``'s, when given).
    Returns the factor applied."""
    if actor is None or lut is None or graphic is None:
        return 1.0
    if display is None:
        display = graphicDisplay(graphic)
    factor = display.factor
    state = _states.get(id(actor))
    if factor == 1.0:
        if state is not None:
            _release(actor)
            actor.SetLookupTable(lut)
        labelFormat(actor, graphic)
        return 1.0
    if state is None or state.get('source') is not lut:
        _release(actor)
        state = {'table': vtkLookupTable(), 'source': lut, 'tag': None}
        _states[id(actor)] = state
    state['factor'] = factor
    table = state['table']

    def sync(*_args):
        copyScaled(lut, table, state['factor'])

    sync()
    if state['tag'] is None:
        state['tag'] = lut.AddObserver(vtkCommand.ModifiedEvent, sync)
    actor.SetLookupTable(table)
    labelFormat(actor, graphic)
    return factor


def storedRange(graphic, low: float, high: float) -> tuple[float, float]:
    """A range typed in the shown unit (the custom colour range) as stored values."""
    display = graphicDisplay(graphic)
    return display.stored(low), display.stored(high)


def shownRange(graphic, low: float, high: float) -> tuple[float, float]:
    """A stored-value range (the data range) in the shown unit."""
    display = graphicDisplay(graphic)
    return display.value(low), display.value(high)


# ---- the numbers of a graphic's own legend (RG-155) ---- #
import weakref  # noqa: E402

_ownLegends = weakref.WeakValueDictionary()     # graphic uuid -> its drawn legend


def legendNumbers(graphic) -> tuple:
    """(lo, hi, number of labels, log scale) of the graphic's own legend, in the shown unit: as it is drawn, else as
    the stored settings say."""
    from foamflow.base.graphic import props_xml as props
    options = getattr(graphic, 'renderOptions', None) or {}
    bar = _ownLegends.get(getattr(graphic, 'uuid', None))
    lut = bar.GetLookupTable() if bar is not None else None
    if lut is not None:
        lo, hi = lut.GetRange()[:2]
        log = bool(lut.UsingLogScale())
    else:
        if getattr(graphic, 'useCustomRange', False):
            lo, hi = float(graphic.customRangeMin), float(graphic.customRangeMax)
        else:
            lo, hi = shownRange(graphic, float(getattr(graphic, 'rangeMin', 0.0)), float(getattr(graphic, 'rangeMax', 1.0)))
        log = props.getBool(options, 'colormap.log') and lo > 0
    return lo, hi, max(2, props.getInt(options, 'colormap.labels', 5)), log

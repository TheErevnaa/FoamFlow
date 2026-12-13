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


def _labelFormat(actor, graphic, lo, hi) -> None:
    try:
        from foamflow.base.graphic import props_xml as props
        from foamflow.base.render import label_format
        fmt = label_format.safe(props.getStr(graphic.renderOptions, 'colormap.format', '%-#6.5g'))
        actor.SetLabelFormat(label_format.adaptive(fmt, lo, hi, actor.GetNumberOfLabels()))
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
    lo, hi = table.GetTableRange()
    _labelFormat(actor, graphic, lo, hi)
    return factor


def storedRange(graphic, low: float, high: float) -> tuple[float, float]:
    """A range typed in the shown unit (the custom colour range) as stored values."""
    display = graphicDisplay(graphic)
    return display.stored(low), display.stored(high)


def shownRange(graphic, low: float, high: float) -> tuple[float, float]:
    """A stored-value range (the data range) in the shown unit."""
    display = graphicDisplay(graphic)
    return display.value(low), display.value(high)

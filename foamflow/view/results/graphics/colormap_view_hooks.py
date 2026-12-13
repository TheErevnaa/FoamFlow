#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 cmap: the canvas side of the colour-map options (base/render/colormap_options).

``install(VisualReportView)`` wraps two methods of the canvas:

* ``_updateLookupTable`` -- after the scheme fills a graphic's table:
  per-field default on a field change (CMAP-20), locked / linked range
  (CMAP-05), the shared legend's table (CMAP-17), reverse / centre /
  opacity / NaN colour (CMAP-02/10/11/19), then the legend's font, units,
  ticks, colours, background and frame (CMAP-14/16/18).  The other in-view
  members of a link group are brought to the same range.
* ``_restackScalarBars`` -- a graphic sharing another's legend shows none.
"""
from __future__ import annotations

import logging

from foamflow.base.render import colormap_defaults as D
from foamflow.base.render import colormap_options as O
from foamflow.view.results.graphics import legend_units

logger = logging.getLogger(__name__)

NEWLINE = chr(10)   # the legend title's trailing blank line (see _badge)


# --------------------------------------------------------------------------- #
# who is in the view
# --------------------------------------------------------------------------- #
def viewGraphics(view) -> list:
    out = []
    primary = getattr(view, '_graphic', None)
    if primary is not None:
        out.append(primary)
    out.extend(getattr(view, '_overlayGraphics', {}).values())
    return out


def rangeCandidates(view) -> list:
    """Graphics whose range a link group may take: the view's, then every
    graphic of the project (GraphicsDB) that has a range."""
    out = viewGraphics(view)
    try:
        from foamflow.base.graphic.graphics_db import GraphicsDB
        out.extend(GraphicsDB().getVisualReports().values())
    except Exception as exc:   # noqa: BLE001 - no project open (tests)
        logger.debug('no project open: %s', exc)
    return out


def legendOwner(view, graphic):
    """CMAP-17: the graphic whose legend ``graphic`` shares in ``view``, or
    None.  The owner is the view's primary graphic when it is in the link
    group, else the first overlay in the group."""
    if graphic is None or not O.getBool(graphic.renderOptions, O.SHARED_LEGEND):
        return None
    group = O.linkGroup(graphic)
    if not group:
        return None
    for candidate in viewGraphics(view):
        if O.linkGroup(candidate) == group:
            return candidate if candidate is not graphic else None
    return None


def legendSharers(view, owner) -> list:
    """The graphics in ``view`` that show ``owner``'s legend instead of theirs."""
    return [g for g in viewGraphics(view) if g is not owner and legendOwner(view, g) is owner]


def visibleMappers(view, graphic) -> list:
    """CMAP-04: the scaffold mappers of ``graphic``'s visible display items."""
    out = []
    for control in list(getattr(view, '_controls', {}).values()):
        if getattr(control, 'graphicUuid', None) != getattr(graphic, 'uuid', None):
            continue
        actor = getattr(control, '_scaffoldActor', None)
        mapper = getattr(control, '_scaffoldMapper', None)
        if actor is None or mapper is None or not actor.GetVisibility():
            continue
        out.append(mapper)
    return out


def lutComponent(lut):
    """The array component ``lut`` colours by (None = magnitude)."""
    from vtkmodules.vtkCommonCore import vtkScalarsToColors
    if lut is not None and lut.GetVectorMode() == vtkScalarsToColors.COMPONENT:
        return lut.GetVectorComponent()
    return None


def visibleRangeOf(view, graphic):
    lut = getattr(view, '_graphicLookupTables', {}).get(
        getattr(graphic, 'uuid', None), getattr(view, '_lookupTable', None))
    return O.visibleRange(visibleMappers(view, graphic), lutComponent(lut))


# --------------------------------------------------------------------------- #
# the wrapped methods
# --------------------------------------------------------------------------- #
def _actorFor(view, graphic, given):
    if given is not None:
        return given
    if graphic is getattr(view, '_graphic', None):
        colormap = getattr(view, '_colormap', None)
        return colormap.GetScalarBarActor() if colormap is not None else None
    return getattr(view, '_overlayScalarBars', {}).get(graphic.uuid)


def _lutFor(view, graphic, given):
    if given is not None:
        return given
    return getattr(view, '_graphicLookupTables', {}).get(graphic.uuid, getattr(view, '_lookupTable', None))


def afterLookupTable(view, original, graphic=None, lookupTable=None, scalarBarActor=None):
    graphic = graphic or getattr(view, '_graphic', None)
    if graphic is None:
        return
    busy = view.__dict__.setdefault('_p4CmapBusy', set())
    if id(graphic) in busy:
        return
    busy.add(id(graphic))
    try:
        _dress(view, original, graphic, lookupTable, scalarBarActor)
    except Exception:   # noqa: BLE001 - an option never breaks the base colouring
        logger.warning('colour-map options not applied', exc_info=True)
        from foamflow.view.results.graphics import results_notice
        results_notice.tell('The colour-map options could not be applied; the default scale is shown.')
    finally:
        busy.discard(id(graphic))


def _badge(actor, graphic):
    """PKG-10: the legend says how its range is decided: [auto], [locked] or [fixed].

    It rides in the bar's component title, which VTK draws after the title on
    the same text.  The canvas ends the title with a newline (a blank line that
    keeps the title clear of the tick labels); a badge after that newline lands
    on the blank line, on top of the labels (S0 look notes).  So the newline
    moves to the end of the badge: one title line, then the blank line.

    GH RT T4 (owner): an automatic range shows no badge at all; only a locked
    or fixed range carries one."""
    try:
        from foamflow.view.results.graphics.colormap_range_modes import badgeText
        title = actor.GetTitle() or ''
        newline = title.endswith(NEWLINE) or (actor.GetComponentTitle() or '').endswith(NEWLINE)
        actor.SetTitle(title.rstrip(NEWLINE))
        text = badgeText(graphic)
        badge = '' if text == 'auto' else f'[{text}]'
        actor.SetComponentTitle(badge + (NEWLINE if newline else ''))
    except Exception:   # noqa: BLE001 - a missing badge must never stop the redraw
        logger.debug('legend badge not set', exc_info=True)


def _dress(view, original, graphic, lookupTable, scalarBarActor):
    if D.applyOnFieldChange(graphic):     # CMAP-20: refill from the new default
        original(view, graphic, lookupTable, scalarBarActor)
        try:
            from foamflow.view.results.graphics.legend_popup import persistGraphic
            persistGraphic(graphic)
        except Exception:   # noqa: BLE001
            logger.debug('field default not persisted', exc_info=True)
    lut = _lutFor(view, graphic, lookupTable)
    actor = _actorFor(view, graphic, scalarBarActor)
    if lut is None:
        return
    options = graphic.renderOptions or {}

    # CMAP-05: locked (time) and linked (graphics) range
    rng = None
    if not graphic.useCustomRange:
        rng = O.parseRange(options.get(O.LOCKED_RANGE))
    linked = O.linkedRange(graphic, rangeCandidates(view))
    if linked is not None:
        rng = linked
    if rng is not None:
        lut.SetTableRange(*rng)

    # CMAP-17: a sharer colours with its owner's table (its legend is hidden)
    owner = legendOwner(view, graphic)
    ownerLut = _lutFor(view, owner, None) if owner is not None else None
    if ownerLut is not None and ownerLut is not lut:
        mode, component = lut.GetVectorMode(), lut.GetVectorComponent()
        lut.DeepCopy(ownerLut)
        lut.SetVectorMode(mode)
        lut.SetVectorComponent(component)
        lut.Build()
    else:
        # A4-05: "Centre at" is typed in the shown unit (Pa for kinematic
        # pressure), so the table range is compared in that unit too
        factor = legend_units.graphicDisplay(graphic).factor
        lo, hi = lut.GetTableRange()
        O.applyLookupTableOptions(lut, options, lo * factor, hi * factor)

    if actor is not None:
        # GH U-2: legend numbers in the shown unit (Pa for kinematic pressure).
        # A4-03: first, so "range ends" and typed ticks are read on the shown table
        legend_units.apply(actor, lut, graphic)
        O.applyScalarBarOptions(actor, options)
        _badge(actor, graphic)
        sharers = legendSharers(view, graphic)
        if sharers:
            title = actor.GetTitle() or ''
            prefix = f'{graphic.name} : '
            if title.startswith(prefix):
                names = ', '.join([graphic.name] + [g.name for g in sharers])
                actor.SetTitle(f'{names} : ' + title[len(prefix):])

    # the rest of the group in this view follows (range, shared table)
    if O.linkGroup(graphic) and not view.__dict__.get('_p4CmapFollowing'):
        view._p4CmapFollowing = True
        try:
            for other in viewGraphics(view):
                if other is graphic or O.linkGroup(other) != O.linkGroup(graphic):
                    continue
                otherLut = _lutFor(view, other, None)
                if otherLut is None or otherLut is lut:
                    continue
                original(view, other, otherLut, _actorFor(view, other, None))
                afterLookupTable(view, original, other, otherLut, _actorFor(view, other, None))
        finally:
            view._p4CmapFollowing = False
        if owner is None and legendSharers(view, graphic):
            restack = getattr(view, '_restackScalarBars', None)
            if restack is not None:
                restack()


def afterRestack(view, original):
    """CMAP-17: lay out without the sharers' bars, then hide them."""
    flags = getattr(view, '_graphicLegendVisible', {})
    bars = getattr(view, '_overlayScalarBars', {})
    overlays = getattr(view, '_overlayGraphics', {})
    hidden = []
    for uid, graphic in overlays.items():
        if uid in bars and legendOwner(view, graphic) is not None and flags.get(uid, True):
            flags[uid] = False
            hidden.append(uid)
    try:
        original(view)
    finally:
        for uid in hidden:
            flags[uid] = True
    for uid in hidden:
        bars[uid].SetVisibility(0)
    # an overlay that stopped sharing gets its bar back (only one hidden here)
    before = view.__dict__.get('_p4SharedHidden', set())
    for uid in before - set(hidden):
        if uid in bars:
            bars[uid].SetVisibility(bool(getattr(view, '_legendsVisible', True)
                                         and flags.get(uid, True)))
    view._p4SharedHidden = set(hidden)


def install(cls) -> None:
    if getattr(cls, '_p4CmapInstalled', False):
        return
    baseUpdate = cls._updateLookupTable
    baseRestack = cls._restackScalarBars

    def _updateLookupTable(self, graphic=None, lookupTable=None, scalarBarActor=None):
        baseUpdate(self, graphic, lookupTable, scalarBarActor)
        afterLookupTable(self, baseUpdate, graphic, lookupTable, scalarBarActor)

    def _restackScalarBars(self):
        afterRestack(self, baseRestack)

    _updateLookupTable.__doc__ = baseUpdate.__doc__
    cls._updateLookupTable = _updateLookupTable
    cls._restackScalarBars = _restackScalarBars
    cls._p4CmapInstalled = True
    try:
        D.installCreationHook()
    except Exception:   # noqa: BLE001
        logger.debug('colour-map default creation hook not installed', exc_info=True)

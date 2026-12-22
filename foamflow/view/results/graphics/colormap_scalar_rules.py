#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FF-0805: the colour-map rules one graphic's options apply to a lookup table,
shared by the surface path (graphic_view._updateLookupTable,
display_control._applyScalarInterpolationMode) and the particle path
(dpm particles and tracks, lagrangian._AutoRangeColoring).

The rules read ``graphic.renderOptions`` and ``graphic.clipToRange`` (the
document the editor writes through results.graphic_edit.apply):

* log scale (``colormap.log``) only on a strictly positive range;
* above / below colours (``colormap.aboveColor`` / ``colormap.belowColor``)
  and their switches (``colormap.useAbove`` / ``colormap.useBelow``, both on
  with ``clipToRange``);
* banded (``colormap.banded``): the mapper does not interpolate scalars
  before mapping, so each table value is a flat band;
* the locked range (``colormap.lockedRange``), the imported control points
  (``colormap.imported``), reverse / centre / opacity / NaN colour
  (colormap_options.applyLookupTableOptions) and the legend box
  (colormap_options.applyScalarBarOptions).
"""
from __future__ import annotations

import logging

from PySide6.QtGui import QColor

from foamflow.base.graphic import props_xml as _props
from foamflow.base.render import colormap_options as O; from foamflow.view.results.graphics import legend_units

logger = logging.getLogger(__name__)

TRANSPARENT = '#00000000'


def logScaleOn(options, lo) -> bool:
    """Log10 colouring is applied only when asked for and the range is above 0."""
    return _props.getBool(options, 'colormap.log') and lo is not None and lo > 0


def applyLogScale(lut, options, lo) -> None:
    if logScaleOn(options, lo):
        lut.SetScaleToLog10()
    else:
        lut.SetScaleToLinear()


def rgba(options, key, default=TRANSPARENT) -> tuple:
    color = QColor(_props.getStr(options, key, default))
    if not color.isValid():
        color = QColor(default)
    return color.getRgbF()


def outOfRangeSwitches(graphic) -> tuple[bool, bool]:
    """(use the above colour, use the below colour); clip to range turns both on."""
    options = graphic.renderOptions
    clip = bool(graphic.clipToRange)
    return (clip or _props.getBool(options, 'colormap.useAbove'),
            clip or _props.getBool(options, 'colormap.useBelow'))


def applyOutOfRange(lut, graphic) -> None:
    options = graphic.renderOptions
    lut.SetAboveRangeColor(*rgba(options, 'colormap.aboveColor'))
    lut.SetBelowRangeColor(*rgba(options, 'colormap.belowColor'))
    useAbove, useBelow = outOfRangeSwitches(graphic)
    lut.SetUseAboveRangeColor(1 if useAbove else 0)
    lut.SetUseBelowRangeColor(1 if useBelow else 0)


def bandedOn(options) -> bool:
    return _props.getBool(options, 'colormap.banded')


def applyBanded(mapper, options) -> None:
    if mapper is None:
        return
    if bandedOn(options):
        mapper.InterpolateScalarsBeforeMappingOff()
    else:
        mapper.InterpolateScalarsBeforeMappingOn()


def lockedRange(graphic):
    """The locked range (lo, hi), or None (CMAP-05; a custom range wins)."""
    if graphic.useCustomRange:
        return None
    return O.parseRange((graphic.renderOptions or {}).get(O.LOCKED_RANGE))


# --------------------------------------------------------------------------- #
# the particle path (dpm particles and tracks)
# --------------------------------------------------------------------------- #
def dressParticleItem(graphic, item) -> tuple | None:
    """Apply the graphic's colour-map options to a coloured particle / track
    item: its lookup table, its mapper and its legend.  The item's own data
    range (``item._dataRange``, set when the data ranged the table) is the
    range unless the range is locked.  Returns the (lo, hi) applied."""
    lut = getattr(item, '_lut', None)
    data = getattr(item, '_dataRange', None)
    if lut is None or data is None or getattr(item, '_userLut', False):
        return None
    options = graphic.renderOptions or {}
    lo, hi = lockedRange(graphic) or _withPeers(item, data)

    levels = max(2, int(graphic.numberOfLevels or 256))
    lut.SetNumberOfTableValues(levels)
    lut.SetTableRange(lo, hi)
    lut.ForceBuild()
    _applyScheme(graphic, lut, levels)      # RG-100: the colours of the graphic, as on its surfaces
    _applyImportedPoints(graphic, lut)
    applyLogScale(lut, options, lo)
    O.applyLookupTableOptions(lut, options, lo, hi)
    applyOutOfRange(lut, graphic)
    lut.Build()

    mapper = getattr(item, '_mapper', None)
    if mapper is not None:
        mapper.SetScalarRange(lo, hi)
        applyBanded(mapper, options)
    item._bandedOption = bandedOn(options)

    bar = getattr(item, '_scalarBar', None)
    if bar is not None:
        item._syncBarLut()
        _legendLook(bar)
        O.applyScalarBarOptions(bar, options); legend_units.labelFormat(bar, graphic)   # RG-100, RG-152
        bar.Modified()
    return lo, hi


def _applyImportedPoints(graphic, lut) -> None:
    """The control points (``colormap.imported``) through the surface path's resampler."""
    if not (graphic.renderOptions or {}).get(O.IMPORTED):
        return
    from foamflow.view.results.graphics.graphic_view import VisualReportView
    VisualReportView._applyImportedColormap(None, graphic, lut)


def dressSceneItems(graphic, sceneManager, keys) -> list:
    """Bind the dress to the scene's particle items (it runs again on every
    re-range as the clock moves) and dress the ones ranged already."""
    from functools import partial
    dressed = []
    for key in keys:
        item = sceneManager.item(key) if sceneManager is not None else None
        if item is None or not hasattr(item, '_lut'):
            continue
        item.afterColorRange = partial(_dressWithPeers, graphic)
        dressed.append((key, item))
    items = [item for _key, item in dressed]
    for item in items:
        item._scalePeers = [o for o in items if o is not item and o._colorName == item._colorName]
    return [key for key, item in dressed if _dressQuietly(graphic, item) is not None]


def _dressWithPeers(graphic, item):
    """``item`` got a new data range: it and the items on the same scale are coloured again."""
    out = _dressQuietly(graphic, item)
    for peer in getattr(item, '_scalePeers', ()):
        _dressQuietly(graphic, peer)
    return out


def _withPeers(item, data) -> tuple:
    """RG-99: particles and their tracks coloured by one quantity read one legend, so they have one range."""
    ranges = [data] + [r for r in (getattr(p, '_dataRange', None) for p in getattr(item, '_scalePeers', ()))
                       if r is not None]
    return min(r[0] for r in ranges), max(r[1] for r in ranges)


def _applyScheme(graphic, lut, levels) -> None:
    if getattr(graphic, 'useCustomColorScheme', False):
        low, high = graphic.customMinColor.getRgbF(), graphic.customMaxColor.getRgbF()
        for i in range(levels):
            t = i / (levels - 1)
            lut.SetTableValue(i, *(a + t * (b - a) for a, b in zip(low[:3], high[:3])))
        return
    scheme = getattr(graphic, 'colorScheme', None)
    if scheme is None:
        return
    from foamflow.base.graphic.color_scheme import getColorTable
    table = getColorTable(scheme, levels)
    for i in range(levels):
        lut.SetTableValue(i, *table[i * 3:i * 3 + 3])


def _legendLook(bar) -> None:
    """RG-100: the letters of the other legends."""
    from foamflow.view.results.graphics.graphic_view import _legendFonts
    bar.UnconstrainedFontSizeOn()
    _legendFonts(bar)


def _dressQuietly(graphic, item):
    try:
        return dressParticleItem(graphic, item)
    except Exception:   # noqa: BLE001 - an option never breaks the base colouring
        logger.warning('colour-map options not applied to the particles', exc_info=True)
        return None


def particleRange(sceneManager, keys):
    """The data range of the first coloured particle item (the dpm lock's range)."""
    for key in keys:
        item = sceneManager.item(key) if sceneManager is not None else None
        data = getattr(item, '_dataRange', None) if item is not None else None
        if data is not None:
            return data
    return None

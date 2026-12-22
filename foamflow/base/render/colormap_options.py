#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 cmap: the colour-map and legend options a graphic carries beyond the
preset / levels / range it always had (gap matrix CMAP-02..21).

Every option is a ``Graphic.renderOptions`` entry (persisted with the graphic,
restored on reopen like the other ``colormap.*`` keys).  This module is the
one place that reads them: ``applyLookupTableOptions`` runs after
``GraphicView._updateLookupTable`` has filled the table from the scheme, and
``applyScalarBarOptions`` dresses the legend.  Qt-free; VTK + numpy only.

Keys (all optional; absent = the behaviour before P4):

  colormap.reverse         'true'      CMAP-02  table read high -> low
  colormap.lockedRange     'lo,hi'     CMAP-05  range frozen across time steps
  colormap.linkGroup       name        CMAP-05  graphics sharing one range (union)
  colormap.opacity         't:a, ...'  CMAP-10  opacity function over the range
                                                (t in 0..1; a bare number = constant)
  colormap.nanColor        '#rrggbb'   CMAP-11  NaN / missing-value colour
  colormap.fontFamily      default|Arial|Courier|Times   CMAP-14
  colormap.fontSize        int (0 = automatic)           CMAP-14
  colormap.units           text, shown as 'title [units]' CMAP-14
  colormap.ticks           'v1, v2, ...' CMAP-16  labels at these values
  colormap.rangeLabels     'true'      CMAP-16  label only the range ends
  colormap.textColor       '#rrggbb'   CMAP-18
  colormap.background      'true'      CMAP-18  draw a legend background ...
  colormap.backgroundColor '#rrggbb'   CMAP-18  ... in this colour
  colormap.frame           'true'      CMAP-18  draw a border ...
  colormap.frameColor      '#rrggbb'   CMAP-18  ... in this colour
  colormap.center          number      CMAP-19  the table's middle colour sits here
"""
from __future__ import annotations

import logging
import math

logger = logging.getLogger(__name__)

REVERSE = 'colormap.reverse'
LOCKED_RANGE = 'colormap.lockedRange'
LINK_GROUP = 'colormap.linkGroup'
OPACITY = 'colormap.opacity'
NAN_COLOR = 'colormap.nanColor'
FONT_FAMILY = 'colormap.fontFamily'
FONT_SIZE = 'colormap.fontSize'
UNITS = 'colormap.units'
TICKS = 'colormap.ticks'
RANGE_LABELS = 'colormap.rangeLabels'
TEXT_COLOR = 'colormap.textColor'
BACKGROUND = 'colormap.background'
BACKGROUND_COLOR = 'colormap.backgroundColor'
FRAME = 'colormap.frame'
FRAME_COLOR = 'colormap.frameColor'
CENTER = 'colormap.center'
IMPORTED = 'colormap.imported'
IMPORTED_NAME = 'colormap.importedName'

DEFAULT_NAN = '#ffffff'
DEFAULT_TEXT = '#ffffff'
DEFAULT_BACKGROUND = '#202020'
DEFAULT_FRAME = '#ffffff'
FONT_FAMILIES = ('default', 'Arial', 'Courier', 'Times')


# --------------------------------------------------------------------------- #
# parsing (pure)
# --------------------------------------------------------------------------- #
def _opts(options) -> dict:
    return options if isinstance(options, dict) else {}


def getBool(options, key, default=False) -> bool:
    v = _opts(options).get(key)
    if v is None:
        return default
    return str(v).strip().lower() in ('true', '1', 'yes', 'on')


def hexToRgb(text, default='#ffffff') -> tuple[float, float, float]:
    """'#rrggbb' -> (r, g, b) in 0..1; ``default`` for anything else."""
    for value in (text, default):
        value = str(value or '').strip()
        if len(value) == 7 and value[0] == '#':
            try:
                return tuple(int(value[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
            except ValueError:
                pass
    return 1.0, 1.0, 1.0


def rgbToHex(r, g, b) -> str:
    return '#%02x%02x%02x' % tuple(max(0, min(255, int(round(c * 255)))) for c in (r, g, b))


def parseNumber(text):
    """float, None for blank; ValueError for anything else."""
    text = str(text or '').strip()
    if not text:
        return None
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f'not a finite number: {text!r}')
    return value


def parseOpacity(text) -> list[tuple[float, float]] | None:
    """'0:0.1, 0.5:1, 1:1' -> sorted [(t, a)]; a bare number is a constant
    opacity; blank -> None.  ValueError for anything else."""
    text = str(text or '').strip()
    if not text:
        return None
    parts = [p.strip() for p in text.replace(';', ',').split(',') if p.strip()]
    if len(parts) == 1 and ':' not in parts[0]:
        a = float(parts[0])
        if not 0.0 <= a <= 1.0:
            raise ValueError('opacity must be between 0 and 1')
        return [(0.0, a), (1.0, a)]
    points = []
    for part in parts:
        t, sep, a = part.partition(':')
        if not sep:
            raise ValueError(f'expected position:opacity, got {part!r}')
        t, a = float(t), float(a)
        if not (0.0 <= t <= 1.0 and 0.0 <= a <= 1.0):
            raise ValueError('positions and opacities must be between 0 and 1')
        points.append((t, a))
    if len(points) < 2:
        raise ValueError('give at least two position:opacity pairs')
    return sorted(points)


def parseTicks(text) -> list[float]:
    """'0, 0.5, 1' -> [0.0, 0.5, 1.0]; blank -> [].  ValueError otherwise."""
    text = str(text or '').strip()
    if not text:
        return []
    out = []
    for part in text.replace(';', ',').split(','):
        part = part.strip()
        if part:
            value = float(part)
            if not math.isfinite(value):
                raise ValueError(f'not a finite number: {part!r}')
            out.append(value)
    return sorted(set(out))


def parseRange(text):
    """'lo,hi' -> (lo, hi) with lo < hi, else None."""
    try:
        lo, hi = (float(x) for x in str(text or '').split(','))
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
        return None
    return lo, hi


def optionProblems(options) -> list[str]:
    """Human-readable problems with the text options (empty = valid)."""
    options = _opts(options)
    problems = []
    for key, parse, label in ((OPACITY, parseOpacity, 'Opacity function'),
                              (TICKS, parseTicks, 'Tick positions'),
                              (CENTER, parseNumber, 'Centre value')):
        try:
            parse(options.get(key, ''))
        except (TypeError, ValueError) as exc:
            problems.append(f'{label}: {exc}')
    return problems


def interpolate(points, x):
    """Piecewise-linear through sorted (x, y) points, clamped at the ends."""
    if not points:
        return None
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            t = (x - x0) / ((x1 - x0) or 1.0)
            return y0 + t * (y1 - y0)
    return points[-1][1]


# --------------------------------------------------------------------------- #
# ranges (CMAP-04 / CMAP-05)
# --------------------------------------------------------------------------- #
def _storedRange(graphic, lo, hi):
    """A typed range is in the shown unit (Pa); the colour tables hold the stored one (p/rho) (RG-176)."""
    if getattr(graphic, 'field', None) is None:
        return lo, hi
    from foamflow.base.units import field_units
    try:
        display = field_units.graphicDisplay(graphic)
    except Exception:       # noqa: BLE001 - no case: the value as it is
        logger.debug('unit of the range unreadable', exc_info=True)
        return lo, hi
    return display.stored(lo), display.stored(hi)


def effectiveRange(graphic):
    """The range ``graphic`` colours by, in stored values: custom > locked > computed.  None
    when it has not been computed yet (rangeMin == rangeMax == 0)."""
    if graphic is None:
        return None
    if getattr(graphic, 'useCustomRange', False):
        try:
            lo, hi = float(graphic.customRangeMin), float(graphic.customRangeMax)
            if lo < hi:
                return _storedRange(graphic, lo, hi)
        except (TypeError, ValueError):
            pass
    locked = parseRange(_opts(getattr(graphic, 'renderOptions', None)).get(LOCKED_RANGE))
    if locked is not None:
        return locked
    lo, hi = getattr(graphic, 'rangeMin', 0), getattr(graphic, 'rangeMax', 0)
    try:
        lo, hi = float(lo), float(hi)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lo) and math.isfinite(hi)) or (lo == 0 and hi == 0):
        return None
    return lo, hi


def linkGroup(graphic) -> str:
    return str(_opts(getattr(graphic, 'renderOptions', None)).get(LINK_GROUP, '') or '').strip()


def groupMembers(graphic, candidates) -> list:
    """The graphics of ``candidates`` (``graphic`` included) in its link group."""
    group = linkGroup(graphic)
    if not group:
        return [graphic]
    out, seen = [], set()
    for g in [graphic, *candidates]:
        if g is None or id(g) in seen:
            continue
        seen.add(id(g))
        if linkGroup(g) == group:
            out.append(g)
    return out


def linkedRange(graphic, candidates):
    """Union of the effective ranges of ``graphic``'s link group (CMAP-05),
    or None when the graphic is in no group / nothing is computed."""
    if not linkGroup(graphic):
        return None
    ranges = [r for r in (effectiveRange(g) for g in groupMembers(graphic, candidates))
              if r is not None]
    if not ranges:
        return None
    lo = min(r[0] for r in ranges)
    hi = max(r[1] for r in ranges)
    return (lo, hi) if lo < hi else None


def arrayValues(dataSet, arrayName: str, point: bool, component=None):
    """numpy values of ``arrayName`` on ``dataSet`` (point or cell data);
    ``component`` None = magnitude of a vector.  Empty array when absent.
    A composite dataset is walked leaf by leaf."""
    import numpy as np
    from vtkmodules.util.numpy_support import vtk_to_numpy
    chunks = []

    def leaf(ds):
        if ds is None:
            return
        if hasattr(ds, 'NewIterator') and not hasattr(ds, 'GetPointData'):
            it = ds.NewIterator()
            it.InitTraversal()
            while not it.IsDoneWithTraversal():
                leaf(it.GetCurrentDataObject())
                it.GoToNextItem()
            return
        if not hasattr(ds, 'GetPointData'):
            return
        attrs = ds.GetPointData() if point else ds.GetCellData()
        arr = attrs.GetArray(arrayName) if attrs is not None else None
        if arr is None or arr.GetNumberOfTuples() == 0:
            return
        values = vtk_to_numpy(arr).astype(float)
        if values.ndim == 2:
            if component is None or component < 0 or component >= values.shape[1]:
                values = np.linalg.norm(values, axis=1)
            else:
                values = values[:, component]
        chunks.append(values.ravel())

    leaf(dataSet)
    if not chunks:
        return np.zeros(0)
    values = np.concatenate(chunks)
    return values[np.isfinite(values)]


def visibleRange(mappers, component=None):
    """CMAP-04: (min, max) over what the given mappers actually draw -- each
    mapper's input after its filters, the array it colours by, the
    association it uses -- or None when nothing is drawn."""
    import numpy as np
    lo, hi = math.inf, -math.inf
    for mapper in mappers:
        if mapper is None or not mapper.GetScalarVisibility():
            continue
        try:
            mapper.Update()
        except Exception:   # noqa: BLE001 - a broken pipeline draws nothing
            logger.debug('visibleRange: mapper update failed', exc_info=True)
            continue
        data = mapper.GetInputDataObject(0, 0)
        name = mapper.GetArrayName()
        if data is None or not name:
            continue
        # VTK_SCALAR_MODE_USE_CELL_DATA (2) / _USE_CELL_FIELD_DATA (4) read cells
        point = mapper.GetScalarMode() not in (2, 4)
        values = arrayValues(data, name, point, component)
        if values.size:
            lo, hi = min(lo, float(np.min(values))), max(hi, float(np.max(values)))
    if lo > hi:
        return None
    return lo, hi


def histogram(values, bins=32, lo=None, hi=None):
    """(counts, edges) of ``values`` (CMAP-21), over [lo, hi] when given."""
    import numpy as np
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return [], []
    rng = None
    if lo is not None and hi is not None and lo < hi:
        rng = (min(lo, float(values.min())), max(hi, float(values.max())))
    counts, edges = np.histogram(values, bins=bins, range=rng)
    return counts.tolist(), edges.tolist()


# --------------------------------------------------------------------------- #
# the lookup table (CMAP-02 / 10 / 11 / 19)
# --------------------------------------------------------------------------- #
def tableColours(lut) -> list[tuple[float, float, float, float]]:
    return [tuple(lut.GetTableValue(i)) for i in range(lut.GetNumberOfTableValues())]


def _sample(colours, s):
    """Colour at fraction ``s`` (0..1) along ``colours`` (linear)."""
    n = len(colours)
    if n == 1:
        return colours[0]
    x = min(max(s, 0.0), 1.0) * (n - 1)
    i = min(int(x), n - 2)
    t = x - i
    return tuple(a + t * (b - a) for a, b in zip(colours[i], colours[i + 1]))


def centredFraction(v, lo, hi, centre):
    """Where value ``v`` reads the table so ``centre`` takes the middle colour."""
    if v <= centre:
        return 0.5 * (v - lo) / ((centre - lo) or 1.0)
    return 0.5 + 0.5 * (v - centre) / ((hi - centre) or 1.0)


def applyLookupTableOptions(lut, options, lo=None, hi=None) -> list[str]:
    """Reverse, centre, opacity function and NaN colour on a filled table.
    ``lo``/``hi`` default to the table range.  Returns what was applied."""
    options = _opts(options)
    applied = []
    n = lut.GetNumberOfTableValues()
    if lo is None or hi is None:
        lo, hi = lut.GetTableRange()
    colours = tableColours(lut)
    changed = False
    if getBool(options, REVERSE) and n > 1:
        colours = colours[::-1]
        changed = True
        applied.append('reverse')
    try:
        centre = parseNumber(options.get(CENTER))
    except ValueError:
        centre = None
    if centre is not None and lo < centre < hi and n > 1:
        base = list(colours)
        colours = []
        for i in range(n):
            v = lo + (hi - lo) * i / (n - 1)
            colours.append(_sample(base, centredFraction(v, lo, hi, centre)))
        changed = True
        applied.append('centre')
    try:
        opacity = parseOpacity(options.get(OPACITY))
    except ValueError:
        opacity = None
    if opacity:
        colours = [(r, g, b, min(max(interpolate(opacity, i / max(1, n - 1)), 0.0), 1.0))
                   for i, (r, g, b, _a) in enumerate(colours)]
        changed = True
        applied.append('opacity')
    if changed:
        for i, (r, g, b, a) in enumerate(colours):
            lut.SetTableValue(i, r, g, b, a)
    r, g, b = hexToRgb(options.get(NAN_COLOR), DEFAULT_NAN)
    lut.SetNanColor(r, g, b, 1.0)
    if NAN_COLOR in options:
        applied.append('nan')
    lut.Build()
    return applied


# --------------------------------------------------------------------------- #
# the legend (CMAP-14 / 16 / 18)
# --------------------------------------------------------------------------- #
def titleWithUnits(title: str, options) -> str:
    """'name : field\\n' -> 'name : field [units]\\n' (CMAP-14)."""
    units = str(_opts(options).get(UNITS, '') or '').strip()
    if not units:
        return title
    body = title.rstrip('\n')
    tail = title[len(body):]
    suffix = f' [{units}]'
    if body.endswith(suffix):
        return title
    return body + suffix + tail


def legendLabels(options, lo, hi) -> list[float] | None:
    """The values the legend labels (CMAP-16): the user's ticks inside the
    range, or the two range ends, or None (automatic labels)."""
    options = _opts(options)
    if getBool(options, RANGE_LABELS):
        return [lo, hi]
    try:
        ticks = parseTicks(options.get(TICKS))
    except ValueError:
        ticks = []
    ticks = [t for t in ticks if lo <= t <= hi]
    return ticks or None


def applyScalarBarOptions(actor, options, lo=None, hi=None) -> list[str]:
    """Font, units, ticks, text colour, background and frame on a
    vtkScalarBarActor (the primary legend's actor or an overlay's)."""
    from vtkmodules.vtkCommonCore import VTK_FONT_FILE, vtkDoubleArray
    options = _opts(options)
    applied = []
    if actor is None:
        return applied
    lut = actor.GetLookupTable()
    if (lo is None or hi is None) and lut is not None:
        lo, hi = lut.GetRange()[:2]

    title = actor.GetTitle() or ''
    newTitle = titleWithUnits(title, options)
    if newTitle != title:
        actor.SetTitle(newTitle)
        applied.append('units')

    props = (actor.GetTitleTextProperty(), actor.GetLabelTextProperty())
    family = str(options.get(FONT_FAMILY, 'default') or 'default')
    for prop in props:
        if family == 'Arial':
            prop.SetFontFamilyToArial()
        elif family == 'Courier':
            prop.SetFontFamilyToCourier()
        elif family == 'Times':
            prop.SetFontFamilyToTimes()
        elif prop.GetFontFile():
            prop.SetFontFamily(VTK_FONT_FILE)
    if family != 'default':
        applied.append('font')

    try:
        size = int(float(options.get(FONT_SIZE, 0) or 0))
    except (TypeError, ValueError):
        size = 0
    original = getattr(actor, '_p4FontSizes', None)
    if size > 0:
        if original is None:
            actor._p4FontSizes = (props[0].GetFontSize(), props[1].GetFontSize())
        props[0].SetFontSize(size + 2)
        props[1].SetFontSize(size)
        applied.append('fontSize')
    elif original is not None:
        props[0].SetFontSize(original[0])
        props[1].SetFontSize(original[1])
        actor._p4FontSizes = None

    text = hexToRgb(options.get(TEXT_COLOR), DEFAULT_TEXT)
    for prop in props:
        prop.SetColor(*text)
    if TEXT_COLOR in options:
        applied.append('textColor')

    background = getBool(options, BACKGROUND)
    actor.SetDrawBackground(1 if background else 0)
    actor.GetBackgroundProperty().SetColor(
        *hexToRgb(options.get(BACKGROUND_COLOR), DEFAULT_BACKGROUND))
    frame = getBool(options, FRAME)
    actor.SetDrawFrame(1 if frame else 0)
    actor.GetFrameProperty().SetColor(*hexToRgb(options.get(FRAME_COLOR), DEFAULT_FRAME))
    if background:
        applied.append('background')
    if frame:
        applied.append('frame')

    labels = legendLabels(options, lo, hi) if lo is not None and hi is not None else None
    if labels:
        array = vtkDoubleArray()
        for value in labels:
            array.InsertNextValue(float(value))
        actor.SetCustomLabels(array)
        actor.SetUseCustomLabels(1)
        applied.append('ticks')
    else:
        actor.SetUseCustomLabels(0)

    try:
        useOpacity = bool(parseOpacity(options.get(OPACITY)))
    except ValueError:
        useOpacity = False
    actor.SetUseOpacity(1 if useOpacity else 0)
    return applied


# --------------------------------------------------------------------------- #
# custom control points (CMAP-09): ParaView RGBPoints <-> [(x, '#rrggbb')]
# --------------------------------------------------------------------------- #
def pointsFromRgbPoints(flat) -> list[tuple[float, str]]:
    """ParaView ``RGBPoints`` [x, r, g, b, ...] -> [(t 0..1, '#rrggbb')]."""
    flat = [float(v) for v in flat]
    xs = flat[0::4]
    if not xs:
        return []
    lo, hi = xs[0], xs[-1]
    span = (hi - lo) or 1.0
    return [((flat[i] - lo) / span, rgbToHex(flat[i + 1], flat[i + 2], flat[i + 3]))
            for i in range(0, len(flat) - 3, 4)]


def rgbPointsFromPoints(points) -> list[float]:
    """[(t, '#rrggbb')] -> ParaView ``RGBPoints`` over 0..1 (sorted by t)."""
    out = []
    for t, colour in sorted(points, key=lambda p: float(p[0])):
        out.extend([float(t), *hexToRgb(colour)])
    return out


def pointsFromTable(lut, count=5) -> list[tuple[float, str]]:
    """``count`` evenly spaced control points sampled from a filled table."""
    colours = tableColours(lut)
    if not colours:
        return [(0.0, '#000000'), (1.0, '#ffffff')]
    count = max(2, int(count))
    out = []
    for k in range(count):
        s = k / (count - 1)
        r, g, b, _a = _sample(colours, s)
        out.append((s, rgbToHex(r, g, b)))
    return out


def paraviewPreset(name: str, points, opacity=None) -> list[dict]:
    """A ParaView colour-map preset (list of one dict) for export."""
    preset = {'Name': name or 'FoamFlow custom', 'ColorSpace': 'RGB',
              'RGBPoints': rgbPointsFromPoints(points)}
    if opacity:
        preset['Points'] = [v for t, a in opacity for v in (t, a, 0.5, 0.0)]
    return [preset]

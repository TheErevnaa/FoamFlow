# -*- coding: utf-8 -*-
"""Rules of the Results workspace's graphic property panel
(``results_workspace_page.py: GraphicsObjectPanel``), on plain dicts.

For each panel group (contour, vectors, pathlines, particles):

* ``<group>_values(graphic)`` -- the values the panel shows for ``graphic``
  (what its ``bind`` puts in the fields, clamped to the fields' ranges);
* ``<group>_problems(values)`` -- the refusals of a full value dict
  (``FieldError`` list; empty: the values can be applied);
* ``apply_<group>(graphic, values)`` -- what the panel's change slot writes on
  the graphic model object (the caller saves it).

The window's slots build the full value dict from the fields; an operation
called with some values only fills the rest from ``<group>_values``. No widget
here: a value is what the field holds (a spin box's number, a combo's data, a
line edit's text).
"""
from __future__ import annotations

import math

from ..errors import FieldError

# --------------------------------------------------------------------------- choices and ranges (the panel's fields)
CONTOUR_MODES = ('', 'lines', 'banded', 'both')
ORIENTATIONS = ('horizontal', 'vertical')
VECTOR_STYLES = ('arrow', 'cone', 'line', 'sphere')
VECTOR_SAMPLING = ('random', 'stride', 'volume')
LINE_STYLES = ('line', 'ribbon', 'tube')
LINE_PATTERNS = ('solid', 'dashed', 'dotted')
DIRECTIONS = ('forward', 'backward', 'both')
TRACK_STYLES = ('line', 'tube')
ARROW_SPACING_DEFAULT = 20      # display_control reads stream.arrowSpacing as getInt(.., 20)

# name: (low, high, decimals or None for an integer)
RANGES = {
    'contour': {'levels': (1, 256, None), 'legend_labels': (2, 64, None)},
    'vectors': {'max': (1, 1_000_000, None), 'stride': (1, 100_000, None),
                'clamp_min': (0.0, 1e12, 6), 'clamp_max': (0.0, 1e12, 6)},
    'pathlines': {'max_steps': (1, 1_000_000, None), 'arrow_spacing': (1, 1_000_000, None)},
    'particles': {'size_scale': (0.0001, 1_000_000.0, 4), 'fixed_size': (1e-9, 1_000_000_000.0, 9),
                  'every_nth': (1, 100_000, None), 'max_count': (1, 10_000_000, None),
                  'tube_radius': (1e-9, 1_000_000_000.0, 9), 'history_length': (0, 100_000, None)},
}
TEXTS = {
    'contour': ('explicit_levels', 'legend_title', 'legend_format', 'range_min', 'range_max'),
    'vectors': ('scale', 'color_by'),
    'pathlines': ('step_size', 'max_length', 'tolerance', 'line_width'),
    'particles': ('cloud',),
}
FLAGS = {
    'contour': ('manual_range', 'clip'),
    'vectors': ('fixed_length',),
    'pathlines': ('accuracy', 'arrows'),
    'particles': ('show', 'spheres', 'tracks', 'size_by_d'),
}


def colormap_names() -> tuple:
    from foamflow.base.graphic.color_scheme import ColormapScheme
    return tuple(m.name for m in ColormapScheme)


def choices(group: str) -> dict:
    return {
        'contour': {'mode': CONTOUR_MODES, 'colormap': colormap_names(), 'legend_orientation': ORIENTATIONS},
        'vectors': {'style': VECTOR_STYLES, 'sampling': VECTOR_SAMPLING},
        'pathlines': {'style': LINE_STYLES, 'pattern': LINE_PATTERNS, 'direction': DIRECTIONS},
        'particles': {'track_style': TRACK_STYLES},
    }[group]


GROUPS = ('contour', 'vectors', 'pathlines', 'particles')
# the panel group a graphic's kind shows (ResultsWorkspacePage._classifyGraphic)
GROUP_OF_KIND = {'contour': 'contour', 'vectors': 'vectors', 'pathlines': 'pathlines',
                 'particleTracks': 'particles'}


def keys(group: str) -> tuple:
    return tuple(RANGES[group]) + TEXTS[group] + FLAGS[group] + tuple(choices(group))


# --------------------------------------------------------------------------- reading helpers
def _prop_bool(props, key, default=False) -> bool:
    return str(props.get(key, 'true' if default else 'false')).lower() == 'true'


def _prop_float(props, key, default: float) -> float:
    try:
        return float(props.get(key, default))
    except (TypeError, ValueError):
        return default


def _prop_int(props, key, default: int) -> int:
    try:
        return int(props.get(key, default))
    except (TypeError, ValueError):
        return default


def _first_item_props(graphic) -> dict:
    items = list(getattr(graphic, 'displayItems', {}).values())
    if not items:
        return {}
    props = getattr(items[0], 'properties', None)
    return props if isinstance(props, dict) else {}


def _clamp(group, name, value):
    lo, hi, dec = RANGES[group][name]
    value = min(max(value, lo), hi)
    return round(float(value), dec) if dec is not None else int(value)


def _one_of(value, allowed, default):
    return value if value in allowed else default


def _item_props(item) -> dict:
    props = getattr(item, 'properties', None)
    if not isinstance(props, dict):
        item.properties = {}
        props = item.properties
    return props


def kind_of(graphic) -> str:
    """The panel kind of a graphic (ResultsWorkspacePage._classifyGraphic)."""
    items = list(getattr(graphic, 'displayItems', {}).values())
    types = [getattr(item, 'itemType', 'scaffold') for item in items]
    options = getattr(graphic, 'renderOptions', None) or {}
    if options.get('mesh.display') == 'true' or any(t == 'mesh' for t in types):
        return 'mesh'
    if any(t == 'particleTracks' for t in types) or (not items and options.get('kind') == 'dpm'):
        return 'particleTracks'
    if any(t in ('pathlines', 'particles') for t in types) or any(getattr(i, 'streamlinesOn', False)
                                                                  for i in items):
        return 'pathlines'
    if getattr(graphic, 'includeVectors', False) or any(t == 'vectors' for t in types) \
            or any(getattr(i, 'vectorsOn', False) for i in items):
        return 'vectors'
    primary = types[0] if types else 'contour'
    return 'contour' if primary in ('scaffold', 'contour') else primary


# --------------------------------------------------------------------------- contour
def _range_texts(graphic, manual: bool):
    if not manual:
        return '', ''
    low = str(getattr(graphic, 'customRangeMin', '0.0'))
    high = str(getattr(graphic, 'customRangeMax', '0.0'))
    try:
        usable = math.isfinite(float(low)) and math.isfinite(float(high)) and float(low) < float(high)
    except ValueError:
        usable = False
    if not usable:
        try:
            shown = (float(graphic.rangeMin), float(graphic.rangeMax))
        except (AttributeError, TypeError, ValueError):
            shown = None
        if shown is not None and shown[0] < shown[1]:
            low, high = ('%g' % shown[0]), ('%g' % shown[1])
    return low, high


def contour_values(graphic) -> dict:
    from foamflow.base.graphic.color_scheme import DEFAULT_COLORMAP
    props = _first_item_props(graphic)
    options = getattr(graphic, 'renderOptions', {}) or {}
    scheme = getattr(graphic, 'colorScheme', DEFAULT_COLORMAP)
    names = colormap_names()
    manual = bool(getattr(graphic, 'useCustomRange', False))
    low, high = _range_texts(graphic, manual)
    return {
        'levels': _clamp('contour', 'levels', int(getattr(graphic, 'numberOfLevels', 256))),
        'mode': _one_of(props.get('contour.mode', ''), CONTOUR_MODES, ''),
        'explicit_levels': str(props.get('contour.levels', '')),
        'colormap': getattr(scheme, 'name', '') if getattr(scheme, 'name', '') in names else names[0],
        'legend_title': str(options.get('colormap.title', getattr(graphic, 'fieldDisplayName', '') or '')),
        'legend_labels': _clamp('contour', 'legend_labels', _prop_int(options, 'colormap.labels', 5)),
        'legend_format': str(options.get('colormap.format', '%-#6.5g')),
        'legend_orientation': _one_of(options.get('colormap.orientation', 'horizontal'), ORIENTATIONS,
                                      'horizontal'),
        'manual_range': manual, 'range_min': low, 'range_max': high,
        'clip': bool(getattr(graphic, 'clipToRange', False)),
    }


def _finite(text):
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def contour_problems(values: dict) -> list:
    """The Classic colour-map rule the panel applies before it saves: Min and
    Max are numbers (empty counts as 0.0); Min < Max while the range is
    manual."""
    out = []
    low = _finite(str(values['range_min']).strip() or '0.0')
    high = _finite(str(values['range_max']).strip() or '0.0')
    for name, v in (('range_min', low), ('range_max', high)):
        if v is None:
            out.append(FieldError(name, 'not_a_number', 'Custom Range Min and Max must be numbers'))
    if not out and values['manual_range'] and low >= high:
        out.append(FieldError('range_max', 'out_of_range',
                              'Custom Range Max should be greater than Custom Range Min'))
    return out


def apply_contour(graphic, values: dict) -> None:
    from foamflow.base.graphic.color_scheme import ColormapScheme
    from foamflow.base.units import field_units
    graphic.numberOfLevels = int(values['levels'])
    graphic.colorScheme = ColormapScheme[values['colormap']]
    options = getattr(graphic, 'renderOptions', None)
    if not isinstance(options, dict):
        options = {}
        graphic.renderOptions = options
    options.pop('colormap.title', None)   # an empty or auto title (the field's display name) is not stored
    title = str(values['legend_title']).strip()
    if title not in ('', getattr(graphic, 'fieldDisplayName', '')):
        options['colormap.title'] = title
    options['colormap.labels'] = str(int(values['legend_labels']))
    options['colormap.format'] = str(values['legend_format']).strip() or '%-#6.5g'
    options['colormap.orientation'] = values['legend_orientation']
    graphic.useCustomRange = bool(values['manual_range'])
    keep = not graphic.useCustomRange      # empty fields on an automatic range keep the stored range
    graphic.customRangeMin = str(values['range_min']).strip() or (
        str(getattr(graphic, 'customRangeMin', '0.0')) if keep else '0.0')
    graphic.customRangeMax = str(values['range_max']).strip() or (
        str(getattr(graphic, 'customRangeMax', '0.0')) if keep else '0.0')
    field_units.stampRangeUnit(graphic)   # A4-01: the boxes are in the shown unit
    graphic.clipToRange = bool(values['clip'])
    for item in getattr(graphic, 'displayItems', {}).values():
        props = _item_props(item)
        props['contour.mode'] = values['mode']
        props['contour.bands'] = str(int(values['levels']))
        props['contour.levels'] = str(values['explicit_levels']).strip()


# --------------------------------------------------------------------------- vectors
def vectors_values(graphic) -> dict:
    props = _first_item_props(graphic)
    return {
        'scale': str(getattr(graphic, 'vectorScaleFactor', '1.0')),
        'style': _one_of(props.get('vector.style', 'arrow'), VECTOR_STYLES, 'arrow'),
        'max': _clamp('vectors', 'max', int(getattr(graphic, 'vectorNumMax', 1000))),
        'sampling': _one_of(props.get('vector.sampling', 'random'), VECTOR_SAMPLING, 'random'),
        'stride': _clamp('vectors', 'stride', _prop_int(props, 'vector.stride', 1)),
        'fixed_length': bool(getattr(graphic, 'vectorFixedLength', False)),
        'color_by': str(props.get('vector.colorField', '')),
        'clamp_min': _clamp('vectors', 'clamp_min', _prop_float(props, 'vector.clampMin', 0.0)),
        'clamp_max': _clamp('vectors', 'clamp_max', _prop_float(props, 'vector.clampMax', 0.0)),
    }


def apply_vectors(graphic, values: dict) -> None:
    graphic.vectorScaleFactor = str(values['scale']).strip() or '1.0'
    graphic.vectorNumMax = int(values['max'])
    graphic.vectorFixedLength = bool(values['fixed_length'])
    for item in getattr(graphic, 'displayItems', {}).values():
        props = _item_props(item)
        props['vector.style'] = values['style']
        props['vector.sampling'] = values['sampling']
        props['vector.stride'] = str(int(values['stride']))
        props['vector.colorField'] = str(values['color_by']).strip()
        props['vector.clampMin'] = str(float(values['clamp_min']))
        props['vector.clampMax'] = str(float(values['clamp_max']))


# --------------------------------------------------------------------------- pathlines
def pathlines_values(graphic) -> dict:
    from foamflow.base.graphic import props_xml, stream_scale
    defaults = stream_scale.defaultsFor(stream_scale.units(graphic))
    props = _first_item_props(graphic)
    method = props.get('stream.integrator') or stream_scale.defaultIntegrator(graphic)
    style = props.get('stream.style') or getattr(getattr(graphic, 'streamlineType', None), 'value', 'ribbon')
    items = list(getattr(graphic, 'displayItems', {}).values())
    forward = any(getattr(i, 'streamlinesIntegrateForward', True) for i in items) if items else True
    backward = any(getattr(i, 'streamlinesIntegrateBackward', False) for i in items) if items else False
    return {
        'step_size': str(getattr(graphic, 'stepSize', defaults['stepSize'])),
        'max_steps': _clamp('pathlines', 'max_steps', int(getattr(graphic, 'maxSteps', defaults['maxSteps']))),
        'max_length': str(getattr(graphic, 'maxLength', defaults['maxLength'])),
        'accuracy': method == 'rk45',
        'tolerance': str(getattr(graphic, 'tolerance', '1.0e-6')),
        'style': _one_of(style, LINE_STYLES, 'line'),
        'line_width': str(getattr(graphic, 'lineWidth', defaults['lineWidth'])),
        'pattern': _one_of(props.get('stream.linePattern', 'solid'), LINE_PATTERNS, 'solid'),
        'arrows': _prop_bool(props, 'stream.arrows', False),
        'arrow_spacing': _clamp('pathlines', 'arrow_spacing', max(1, props_xml.getInt(
            props or {}, 'stream.arrowSpacing', ARROW_SPACING_DEFAULT))),
        'direction': 'both' if forward and backward else 'backward' if backward else 'forward',
    }


def apply_pathlines(graphic, values: dict) -> None:
    from foamflow.base.graphic import stream_scale
    from foamflow.base.graphic.graphic import StreamlineType
    defaults = stream_scale.defaultsFor(stream_scale.units(graphic))
    graphic.stepSize = str(values['step_size']).strip() or defaults['stepSize']
    graphic.maxSteps = int(values['max_steps'])
    graphic.maxLength = str(values['max_length']).strip() or defaults['maxLength']
    graphic.accuracyControl = bool(values['accuracy'])
    graphic.tolerance = str(values['tolerance']).strip() or '1.0e-6'
    style = values['style']
    if style in ('line', 'ribbon'):        # the stored legacy choice follows
        graphic.streamlineType = StreamlineType(style)
    graphic.lineWidth = str(values['line_width']).strip() or defaults['lineWidth']
    direction = values['direction']
    for item in getattr(graphic, 'displayItems', {}).values():
        item.streamlinesIntegrateForward = direction in ('both', 'forward')
        item.streamlinesIntegrateBackward = direction in ('both', 'backward')
        props = _item_props(item)
        props['stream.linePattern'] = values['pattern']
        props['stream.arrows'] = 'true' if values['arrows'] else 'false'
        props['stream.arrowSpacing'] = str(int(values['arrow_spacing']))
        props['stream.style'] = style
        if props.get('stream.integrator') or bool(values['accuracy']) != (
                stream_scale.defaultIntegrator(graphic) == 'rk45'):
            props['stream.integrator'] = 'rk45' if values['accuracy'] else 'rk4'


# --------------------------------------------------------------------------- particles
def particles_values(graphic, clouds=()) -> dict:
    props = getattr(graphic, 'renderOptions', {}) or {}
    saved = props.get('particles.cloud') or ''
    shown = list(clouds) + ([saved] if saved and saved not in clouds else [])
    return {
        'cloud': saved if saved else (shown[0] if shown else ''),
        'show': _prop_bool(props, 'particles.show', True),
        'spheres': _prop_bool(props, 'particles.spheres', True),
        'tracks': _prop_bool(props, 'particles.tracks', False),
        'size_by_d': _prop_bool(props, 'particles.sizeByD', True),
        'size_scale': _clamp('particles', 'size_scale', _prop_float(props, 'particles.sizeScale', 1.0)),
        'fixed_size': _clamp('particles', 'fixed_size', _prop_float(props, 'particles.fixedSize', 0.001)),
        'every_nth': _clamp('particles', 'every_nth', _prop_int(props, 'particles.everyNth', 1)),
        'max_count': _clamp('particles', 'max_count', _prop_int(props, 'particles.maxCount', 50000)),
        'track_style': _one_of(props.get('particles.trackStyle', 'line'), TRACK_STYLES, 'line'),
        'tube_radius': _clamp('particles', 'tube_radius', _prop_float(props, 'particles.tubeRadius', 0.002)),
        'history_length': _clamp('particles', 'history_length',
                                 _prop_int(props, 'particles.historyLength', 0)),
    }


def apply_particles(graphic, values: dict) -> None:
    props = getattr(graphic, 'renderOptions', None)
    if props is None:
        graphic.renderOptions = props = {}
    flag = (lambda k: 'true' if values[k] else 'false')
    props['particles.cloud'] = values['cloud'] or ''
    props['particles.show'] = flag('show')
    props['particles.spheres'] = flag('spheres')
    props['particles.tracks'] = flag('tracks')
    props['particles.sizeByD'] = flag('size_by_d')
    props['particles.sizeScale'] = str(float(values['size_scale']))
    props['particles.fixedSize'] = str(float(values['fixed_size']))
    props['particles.everyNth'] = str(int(values['every_nth']))
    props['particles.maxCount'] = str(int(values['max_count']))
    props['particles.trackStyle'] = values['track_style']
    props['particles.tubeRadius'] = str(float(values['tube_radius']))
    props['particles.historyLength'] = str(int(values['history_length']))


# --------------------------------------------------------------------------- common checks
def value_problems(group: str, values: dict, clouds=None) -> list:
    """Type, range and choice refusals of one value dict (all keys present)."""
    out = []
    for name, (lo, hi, dec) in RANGES[group].items():
        v = values[name]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            out.append(FieldError(name, 'not_a_number', f'{v!r} is not a number'))
        elif dec is None and int(v) != v:
            out.append(FieldError(name, 'not_an_integer', f'{v!r} is not an integer'))
        elif not (lo <= v <= hi) or (isinstance(v, float) and not math.isfinite(v)):
            out.append(FieldError(name, 'out_of_range', f'{v!r} is outside [{lo}, {hi}]'))
    for name in TEXTS[group]:
        if not isinstance(values[name], str):
            out.append(FieldError(name, 'wrong_type', 'a text value'))
    for name in FLAGS[group]:
        if not isinstance(values[name], bool):
            out.append(FieldError(name, 'wrong_type', 'true or false'))
    for name, allowed in choices(group).items():
        if values[name] not in allowed:
            out.append(FieldError(name, 'not_a_choice', f'one of {list(allowed)}'))
    if group == 'particles' and clouds is not None and isinstance(values['cloud'], str):
        if values['cloud'] not in tuple(clouds) + ('',):
            out.append(FieldError('cloud', 'not_a_choice', f'one of {list(clouds) or ["(none)"]}'))
    if not out and group == 'contour':
        out.extend(contour_problems(values))
    return out


def normalised(group: str, values: dict) -> dict:
    """Spin-box values as the fields hold them (decimals)."""
    out = dict(values)
    for name, (lo, hi, dec) in RANGES[group].items():
        out[name] = round(float(out[name]), dec) if dec is not None else int(out[name])
    return out


VALUES = {'contour': contour_values, 'vectors': vectors_values, 'pathlines': pathlines_values,
          'particles': particles_values}
APPLY = {'contour': apply_contour, 'vectors': apply_vectors, 'pathlines': apply_pathlines,
         'particles': apply_particles}


# --------------------------------------------------------------------------- FF-0397 (step 4 S4 phase 2)
# The vector Scale and the pathline Step Size / Maximum Length / Tolerance / Line
# width boxes are free text the store reads as numbers (base/graphic/validation
# graphicProblems).  The operation refuses a non-number (validation_failed, with
# the field and its message) instead of leaving it to the store's
# persistence_failed; a blank box is the default, as apply_* writes it.  The rules
# and messages are the store's (validation._number, _POSITIVE_FLOATS).
# Appended: the lines above are register-cited (FF-H712).
NUMBER_TEXTS = {
    'vectors': {'scale': ('Vector scale factor', False)},
    'pathlines': {'step_size': ('Step Size', True), 'max_length': ('Maximum Length', True),
                  'tolerance': ('Tolerance', True), 'line_width': ('Line width', True)},
}


def number_text_problems(group: str, values: dict) -> list:
    """Refusals of the free-text number boxes of ``group`` (blank: the default)."""
    from foamflow.base.graphic.validation import _number
    out = []
    for name, (label, positive) in NUMBER_TEXTS.get(group, {}).items():
        text = values.get(name)
        if not isinstance(text, str) or not text.strip():
            continue                     # not text: refused as wrong_type already; blank: the default
        value = _number(text, float)
        if value is None:
            out.append(FieldError(name, 'not_a_number', f'{label} "{text}" is not a number.'))
        elif positive and value <= 0:
            out.append(FieldError(name, 'out_of_range', f'{label} should be greater than zero ("{text}").', reason='not_positive'))
    return out


_value_problems_without_number_texts = value_problems


def _value_problems_with_number_texts(group: str, values: dict, clouds=None) -> list:
    return _value_problems_without_number_texts(group, values, clouds) + number_text_problems(group, values)


_value_problems_with_number_texts.__name__ = 'value_problems'
_value_problems_with_number_texts.__qualname__ = 'value_problems'
_value_problems_with_number_texts.__wrapped__ = _value_problems_without_number_texts
value_problems = _value_problems_with_number_texts

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pure scaffold geometry and the scaffold dialogs' input rules (Wave 4 SCF).

Seam S-COPY (API_CONTRACTS §3): the view code stays untouched and a parity test
(``tests/test_w4_scf_geometry_parity.py``) pins ``dialog == service`` over the
manifest's input partitions.  The integrator later re-points the views here and
deletes their copies.

Sources copied (baseline ce54139f):

* ``PlaneScaffoldDialog._parseVec`` :130, ``_setVecFields`` :137,
  ``_applyConstructor`` :162-210, ``_flipNormal`` :226, ``_originOrZero`` :266,
  ``_constructorError`` :272-296, ``_boundsText`` :298, ``_valid``/``_okClicked``
  :238-342 -> :func:`plane_constructor_error`, :func:`apply_plane_constructor`,
  :func:`flip_normal_texts`, :func:`plane_bounds_texts`, :func:`dialog_ok`.
* The other eleven dialogs' ``_okClicked``/``_valid`` (disk, sphere, line, rake,
  parallelogram, point, isoSurface, isoClip, region, curve, boundary) ->
  :func:`dialog_ok`.
* ``view/results/workspace/surface_geometry`` (0 cited, but in the facade-guard
  BASELINE, so copied rather than moved): ``unit`` :45, ``spacedValues`` :57,
  ``lineFromDirection`` :75, ``lineAlongAxis`` :81, ``planeOffset`` :231 ->
  :func:`unit`, :func:`spaced_values`, :func:`line_from_direction`,
  :func:`line_along_axis`, :func:`plane_offset`.

The typed API constructor (SCF-05) is :func:`plane_from`.

Qt-free apart from ``foamflow.base`` (QtCore translate only): no ``foamflow.view``,
no ``PySide6.QtWidgets`` (guard G-API-1).  Nothing here writes anything.
"""
from __future__ import annotations

import dataclasses
import math
from typing import Iterable, NamedTuple, Optional, Sequence

Vec3 = tuple[float, float, float]

# Dialog threshold for a zero normal (plane_scaffold_dialog.py:183/:197/:288/:294).
DEGENERATE_EPS = 1e-30

# PlaneScaffoldDialog constructor combo data -> API method names (SCF-05).
DIALOG_PLANE_METHODS = {
    'direct': 'point_normal',
    '2point': 'two_point',
    '3point': 'three_point',
    'xy': 'offset_xy',
    'yz': 'offset_yz',
    'zx': 'offset_zx',
}
PLANE_METHODS = tuple(DIALOG_PLANE_METHODS.values())
_AXIS_OF = {'xy': 2, 'yz': 0, 'zx': 1}

# Plane dialog messages (self.tr() is the identity without a translator).
MSG_POINTS = 'Enter valid x, y, z numbers for all required points.'
MSG_COINCIDENT = 'The two points must be different to define a normal.'
MSG_COLLINEAR = 'The three points are collinear, so they do not define a plane.'
MSG_TWO_POINT_OK = 'Normal points from Point 1 toward Point 2.'
MSG_THREE_POINT_OK = 'Normal computed from the three points.'
MSG_AXIS_OK = 'Origin and normal set for the {0} plane.'
MSG_FLIP_BAD = 'Enter a valid normal before flipping.'
MSG_FLIP_OK = 'Plane normal reversed.'
MSG_BOUNDS = 'Bounds must be x,y,z numbers.'
# Other dialogs' pre-checks.
MSG_ENTER_NAME = 'Enter the name.'
MSG_NAME_EXISTS = 'The name already exists.'
MSG_SURFACE_NAME_EXISTS = 'Surface Name already exists.'
MSG_NO_ISO_VALUES = 'No value for Iso-Values'
MSG_BAD_ISO_VALUES = 'Invalid value for Iso-Values'
MSG_SPACING = 'Spacing value should be greater than zero'
MSG_NO_BOUNDARY = 'One boundary should be selected.'


class GeometryInputError(ValueError):
    """An input that cannot define the geometry.  ``code`` is the stable error
    code the results API reports (``ValidationError.errors[*].code``)."""

    def __init__(self, code: str, message: str, path: str = ''):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path


# ====================================================================== #
# Vectors (surface_geometry.py :29-55)
# ====================================================================== #
def _sub(a, b) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _cross(u, v) -> Vec3:
    return (u[1] * v[2] - u[2] * v[1],
            u[2] * v[0] - u[0] * v[2],
            u[0] * v[1] - u[1] * v[0])


def norm(a) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def unit(a, what='The direction') -> Vec3:
    """surface_geometry.unit :45."""
    length = norm(a)
    if not math.isfinite(length) or length < 1e-30:
        raise GeometryInputError('degenerate', f'{what} must not be zero.')
    return _mul(a, 1.0 / length)


def finite_vec(value, path: str = '') -> Vec3:
    """``value`` as a finite Vec3, else GeometryInputError (non_finite / arity)."""
    try:
        parts = tuple(float(c) for c in value)
    except (TypeError, ValueError) as exc:
        raise GeometryInputError('malformed', f'{path or "vector"} must be three numbers.', path) from exc
    if len(parts) != 3:
        raise GeometryInputError('wrong_arity', f'{path or "vector"} must be three numbers.', path)
    if not all(math.isfinite(c) for c in parts):
        raise GeometryInputError('non_finite', f'{path or "vector"} must be finite.', path)
    return parts  # type: ignore[return-value]


def finite_number(value, path: str = '') -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise GeometryInputError('malformed', f'{path or "value"} must be a number.', path) from exc
    if not math.isfinite(number):
        raise GeometryInputError('non_finite', f'{path or "value"} must be finite.', path)
    return number


# ====================================================================== #
# Inline-editor derived methods (surface_geometry.py :57-91, :231)
# ====================================================================== #
def spaced_values(lo: float, hi: float, count: int, spacing: str = 'linear') -> list[float]:
    """``count`` values from ``lo`` to ``hi`` inclusive, linear or logarithmic."""
    count = int(count)
    if count < 1:
        raise GeometryInputError('below_min', 'Surfaces must be at least 1.', 'count')
    if not (math.isfinite(lo) and math.isfinite(hi)):
        raise GeometryInputError('non_finite', 'From and to must be finite numbers.')
    if count == 1:
        return [float(lo)]
    if spacing == 'log':
        if lo <= 0 or hi <= 0:
            raise GeometryInputError('out_of_range',
                                     'Logarithmic spacing needs from and to greater than 0.')
        a, b = math.log10(lo), math.log10(hi)
        return [10 ** (a + (b - a) * i / (count - 1)) for i in range(count)]
    return [lo + (hi - lo) * i / (count - 1) for i in range(count)]


def line_from_direction(start, direction, length: float) -> tuple[Vec3, Vec3]:
    if not math.isfinite(length) or length <= 0:
        raise GeometryInputError('out_of_range', 'Length must be greater than 0.', 'length')
    return tuple(start), _add(start, _mul(unit(direction), length))


def line_along_axis(start, axis: str, bounds: Optional[Sequence[float]]) -> tuple[Vec3, Vec3]:
    """The line through ``start`` along X/Y/Z, clipped to the domain ``bounds``
    (xmin, xmax, ymin, ymax, zmin, zmax)."""
    if bounds is None:
        raise GeometryInputError('no_mesh', 'Load the mesh first: the line is clipped to the domain.')
    index = 'XYZ'.index(axis)
    p1, p2 = list(start), list(start)
    p1[index], p2[index] = float(bounds[2 * index]), float(bounds[2 * index + 1])
    return tuple(p1), tuple(p2)


def plane_offset(origin, normal, distanceAlong: float) -> tuple[Vec3, Vec3]:
    """surface_geometry.planeOffset :231: the parallel plane ``distanceAlong``
    along the (unit) normal."""
    n = unit(normal, 'The base surface normal')
    return _add(origin, _mul(n, float(distanceAlong))), n


# ====================================================================== #
# Plane constructors: typed API (SCF-05)
# ====================================================================== #
def plane_from(method: str, *, origin=None, normal=None, p1=None, p2=None, p3=None,
               offset=None) -> tuple[Vec3, Vec3]:
    """(origin, normal) for ``method`` in :data:`PLANE_METHODS`.

    Same arithmetic as the Plane dialog: two-point normal = P2 - P1 un-normalised,
    three-point normal = (P2-P1) x (P3-P1), axis planes keep the in-plane origin
    components (``origin`` defaults to 0,0,0 as ``_originOrZero`` does).
    Degenerate inputs (|n_i| < 1e-30 for all i) raise code ``degenerate``.
    """
    if method not in PLANE_METHODS:
        raise GeometryInputError('unknown_method',
                                 f'Unknown plane method {method!r}; one of {", ".join(PLANE_METHODS)}.',
                                 'method')
    if method == 'point_normal':
        o = finite_vec(_required(origin, 'origin'), 'origin')
        n = finite_vec(_required(normal, 'normal'), 'normal')
        if all(abs(c) < DEGENERATE_EPS for c in n):
            raise GeometryInputError('degenerate', 'Normal must not be the zero vector.', 'normal')
        return o, n
    if method in ('two_point', 'three_point'):
        a = finite_vec(_required(p1 if p1 is not None else origin, 'p1'), 'p1')
        b = finite_vec(_required(p2, 'p2'), 'p2')
        if method == 'two_point':
            n = _sub(b, a)
            if all(abs(c) < DEGENERATE_EPS for c in n):
                raise GeometryInputError('degenerate', MSG_COINCIDENT, 'p2')
            return a, n
        c = finite_vec(_required(p3, 'p3'), 'p3')
        n = _cross(_sub(b, a), _sub(c, a))
        if all(abs(x) < DEGENERATE_EPS for x in n):
            raise GeometryInputError('degenerate', MSG_COLLINEAR, 'p3')
        return a, n
    axis = _AXIS_OF[method[-2:]]
    o = list(finite_vec(origin, 'origin')) if origin is not None else [0.0, 0.0, 0.0]
    o[axis] = finite_number(0.0 if offset is None else offset, 'offset')
    n = [0.0, 0.0, 0.0]
    n[axis] = 1.0
    return tuple(o), tuple(n)


def _required(value, path):
    if value is None:
        raise GeometryInputError('missing_input', f'{path} is required for this method.', path)
    return value


# ====================================================================== #
# Plane dialog, text level (S-COPY; parity with PlaneScaffoldDialog)
# ====================================================================== #
def parse_vec_text(text: str) -> list[float]:
    """PlaneScaffoldDialog._parseVec :130 (ValueError on anything else)."""
    parts = [float(x) for x in text.split(',')]
    if len(parts) != 3:
        raise ValueError(text)
    return parts


def format_g12(value: float) -> str:
    """PlaneScaffoldDialog._setVecFields :137 formatting (W1-E C-09)."""
    return f'{value:.12g}'


def _origin_from_texts(origin_texts) -> list[float]:
    return [float(origin_texts[0]), float(origin_texts[1]), float(origin_texts[2])]


def plane_constructor_error(kind: str, origin_texts, p2_text: str, p3_text: str,
                            offset_text: str) -> Optional[str]:
    """PlaneScaffoldDialog._constructorError :272-296 (kind = combo data)."""
    if kind == 'direct':
        return None
    try:
        if kind in ('2point', '3point'):
            p1 = _origin_from_texts(origin_texts)
            p2 = parse_vec_text(p2_text)
            p3 = parse_vec_text(p3_text) if kind == '3point' else None
        else:
            float(offset_text or '0')
    except ValueError:
        return MSG_POINTS
    if kind == '2point' and all(abs(p2[i] - p1[i]) < DEGENERATE_EPS for i in range(3)):
        return MSG_COINCIDENT
    if kind == '3point':
        n = _cross(_sub(p2, p1), _sub(p3, p1))
        if all(abs(c) < DEGENERATE_EPS for c in n):
            return MSG_COLLINEAR
    return None


class PlaneConstructorResult(NamedTuple):
    origin: Optional[tuple[str, str, str]]   # new origin field texts, None = unchanged
    normal: Optional[tuple[str, str, str]]   # new normal field texts, None = unchanged
    status: str                              # the status label text ('' = cleared)


def apply_plane_constructor(kind: str, origin_texts, p2_text: str, p3_text: str,
                            offset_text: str) -> PlaneConstructorResult:
    """PlaneScaffoldDialog._applyConstructor :162-210."""
    if kind == 'direct':
        return PlaneConstructorResult(None, None, '')
    try:
        if kind in ('2point', '3point'):
            p1 = _origin_from_texts(origin_texts)
            p2 = parse_vec_text(p2_text)
            if kind == '3point':
                p3 = parse_vec_text(p3_text)
        else:
            offset = float(offset_text or '0')
    except ValueError:
        return PlaneConstructorResult(None, None, MSG_POINTS)

    if kind == '2point':
        n = [p2[i] - p1[i] for i in range(3)]
        if all(abs(c) < DEGENERATE_EPS for c in n):
            return PlaneConstructorResult(None, None, MSG_COINCIDENT)
        return PlaneConstructorResult(None, tuple(format_g12(c) for c in n), MSG_TWO_POINT_OK)
    if kind == '3point':
        n = _cross(_sub(p2, p1), _sub(p3, p1))
        if all(abs(c) < DEGENERATE_EPS for c in n):
            return PlaneConstructorResult(None, None, MSG_COLLINEAR)
        return PlaneConstructorResult(None, tuple(format_g12(c) for c in n), MSG_THREE_POINT_OK)
    axis = _AXIS_OF[kind]
    normal = [0.0, 0.0, 0.0]
    normal[axis] = 1.0
    try:
        origin = _origin_from_texts(origin_texts)   # _originOrZero :266 (W1-E C-10)
    except ValueError:
        origin = [0.0, 0.0, 0.0]
    origin[axis] = offset
    return PlaneConstructorResult(tuple(format_g12(c) for c in origin),
                                  tuple(format_g12(c) for c in normal),
                                  MSG_AXIS_OK.format(kind.upper()))


def flip_normal_texts(normal_texts) -> tuple[Optional[tuple[str, str, str]], str]:
    """PlaneScaffoldDialog._flipNormal :226 -> (new normal texts or None, status)."""
    try:
        normal = [-float(normal_texts[0]), -float(normal_texts[1]), -float(normal_texts[2])]
    except ValueError:
        return None, MSG_FLIP_BAD
    return tuple(format_g12(c) for c in normal), MSG_FLIP_OK


def plane_bounds_texts(bmin_text: str, bmax_text: str) -> Optional[tuple[str, ...]]:
    """PlaneScaffoldDialog._boundsText :298: six bound strings, or None."""
    try:
        bmin = parse_vec_text(bmin_text)
        bmax = parse_vec_text(bmax_text)
    except ValueError:
        return None
    return tuple(format_g12(v) for v in (*bmin, *bmax))


# ====================================================================== #
# Every scaffold dialog's OK flow (S-COPY; parity tests drive the real dialogs)
# ====================================================================== #
class DialogOutcome(NamedTuple):
    accepted: bool
    message: Optional[str]      # the one message box the dialog shows on refusal
    fields: dict                # fields the dialog writes onto the live scaffold on accept


def _store(store):
    if store is not None:
        return store
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    return ScaffoldsDB()


def _refuse(message) -> DialogOutcome:
    return DialogOutcome(False, message, {})


def _errors(store, draft) -> Optional[str]:
    errors = store.scaffoldErrors(draft)
    return '\n'.join(errors) if errors else None


_SIMPLE_TEXT_FIELDS = {
    'disk': ('centerX', 'centerY', 'centerZ', 'normalX', 'normalY', 'normalZ',
             'outerRadius', 'innerRadius'),
    'sphere': ('centerX', 'centerY', 'centerZ', 'radius'),
    'line': ('point1X', 'point1Y', 'point1Z', 'point2X', 'point2Y', 'point2Z'),
    'parallelogram': ('originX', 'originY', 'originZ', 'point1X', 'point1Y', 'point1Z',
                      'point2X', 'point2Y', 'point2Z'),
}
_SIMPLE_INT_FIELDS = {
    'disk': ('radialSamples', 'circumferentialSamples'),
    'sphere': ('longitudeSamples', 'latitudeSamples'),
    'line': ('numberOfSamples',),
    'parallelogram': ('point1Samples', 'point2Samples'),
}
DIALOG_KINDS = ('plane', 'disk', 'sphere', 'line', 'rake', 'parallelogram', 'point',
                'isoSurface', 'isoClip', 'region', 'curve', 'boundary')


def curve_points_text(text: str) -> str:
    """CurveScaffoldDialog._pointsText :88."""
    return '; '.join(p.strip() for p in text.replace('\n', ';').split(';') if p.strip())


def curve_samples(text: str) -> int:
    """CurveScaffoldDialog._draft :92-95 sample parse."""
    samples = text.strip()
    return int(samples) if samples.lstrip('-').isdigit() else 0


def dialog_ok(kind: str, scaffold, inputs: dict, store=None) -> DialogOutcome:
    """What the Classic dialog of ``kind`` does when OK is pressed with the widget
    texts ``inputs`` (keys = the scaffold field the widget edits; plane also
    takes ``constructor``, ``p2``, ``p3``, ``offset``, ``bounded``, ``boundsMin``,
    ``boundsMax``; isoSurface/isoClip ``field``/``fieldComponent`` objects;
    boundary ``boundaries`` list).  ``scaffold`` is not modified."""
    store = _store(store)
    if kind == 'rake':
        kind = 'line'
    if kind in _SIMPLE_TEXT_FIELDS:
        texts = {k: inputs[k] for k in _SIMPLE_TEXT_FIELDS[kind] + _SIMPLE_INT_FIELDS[kind]}
        draft = dataclasses.replace(scaffold, name=inputs['name'], **texts)
        message = _errors(store, draft)
        if message:
            return _refuse(message)
        fields = {'name': inputs['name']}
        fields.update({k: inputs[k] for k in _SIMPLE_TEXT_FIELDS[kind]})
        fields.update({k: int(inputs[k]) for k in _SIMPLE_INT_FIELDS[kind]})
        return DialogOutcome(True, None, fields)
    handler = _HANDLERS.get(kind)
    if handler is None:
        raise GeometryInputError('unknown_kind', f'No dialog for scaffold kind {kind!r}.', 'kind')
    return handler(scaffold, inputs, store)


def _plane_ok(plane, inputs, store) -> DialogOutcome:
    kind = inputs.get('constructor', 'direct')
    origin = tuple(inputs[f'origin{a}'] for a in 'XYZ')
    normal = tuple(inputs[f'normal{a}'] for a in 'XYZ')
    p2, p3, offset = inputs.get('p2', ''), inputs.get('p3', ''), inputs.get('offset', '0')
    error = plane_constructor_error(kind, origin, p2, p3, offset)
    if error is not None:
        return _refuse(error)
    applied = apply_plane_constructor(kind, origin, p2, p3, offset)
    origin = applied.origin or origin
    normal = applied.normal or normal
    bounded = bool(inputs.get('bounded', plane.bounded))
    bounds = plane_bounds_texts(inputs.get('boundsMin', ''), inputs.get('boundsMax', ''))
    if bounds is None:
        if bounded:
            return _refuse(MSG_BOUNDS)
        bounds = (plane.boundsMinX, plane.boundsMinY, plane.boundsMinZ,
                  plane.boundsMaxX, plane.boundsMaxY, plane.boundsMaxZ)
    fields = dict(name=inputs['name'],
                  originX=origin[0], originY=origin[1], originZ=origin[2],
                  normalX=normal[0], normalY=normal[1], normalZ=normal[2],
                  bounded=bounded,
                  boundsMinX=bounds[0], boundsMinY=bounds[1], boundsMinZ=bounds[2],
                  boundsMaxX=bounds[3], boundsMaxY=bounds[4], boundsMaxZ=bounds[5])
    message = _errors(store, dataclasses.replace(plane, **fields))
    if message:
        return _refuse(message)
    return DialogOutcome(True, None, fields)


def _named(scaffold, inputs, store):
    """The point / isoClip / region / curve name pre-checks."""
    name = inputs['name'].strip()
    if not name:
        return name, MSG_ENTER_NAME
    if store.nameDuplicates(scaffold.uuid, name):
        return name, MSG_NAME_EXISTS
    return name, None


def _point_ok(point, inputs, store) -> DialogOutcome:
    name, message = _named(point, inputs, store)
    if message:
        return _refuse(message)
    fields = dict(name=name, pointX=inputs['pointX'], pointY=inputs['pointY'], pointZ=inputs['pointZ'])
    message = _errors(store, dataclasses.replace(point, **fields))
    if message:
        return _refuse(message)
    return DialogOutcome(True, None, fields)


def _iso_clip_ok(clip, inputs, store) -> DialogOutcome:
    name, message = _named(clip, inputs, store)
    if message:
        return _refuse(message)
    message = _errors(store, dataclasses.replace(
        clip, name=name, minValue=inputs['minValue'], maxValue=inputs['maxValue']))
    if message:
        return _refuse(message)
    fields = {'name': name}
    if inputs.get('field') is not None:
        fields['field'] = inputs['field']
    if inputs.get('fieldComponent') is not None:
        fields['fieldComponent'] = inputs['fieldComponent']
    fields.update(minValue=inputs['minValue'], maxValue=inputs['maxValue'])
    return DialogOutcome(True, None, fields)


def _iso_surface_ok(surface, inputs, store) -> DialogOutcome:
    name = inputs['name']
    if store.nameDuplicates(surface.uuid, name):
        return _refuse(MSG_SURFACE_NAME_EXISTS)
    if not inputs['isoValues'].split():
        return _refuse(MSG_NO_ISO_VALUES)
    for s in inputs['isoValues'].split():
        try:
            float(s)
        except ValueError:
            return _refuse(MSG_BAD_ISO_VALUES)
    try:
        if float(inputs['spacing']) <= 0:
            raise ValueError
    except ValueError:
        return _refuse(MSG_SPACING)
    draft = dataclasses.replace(
        surface, name=name,
        field=inputs.get('field') or surface.field,
        fieldComponent=inputs.get('fieldComponent') or surface.fieldComponent,
        isoValues=inputs['isoValues'].strip(),
        surfacePerValue=inputs['surfacePerValue'],
        spacing=inputs['spacing'].strip())
    message = _errors(store, draft)
    if message:
        return _refuse(message)
    return DialogOutcome(True, None, dict(
        name=name, field=inputs.get('field'), fieldComponent=inputs.get('fieldComponent'),
        isoValues=inputs['isoValues'].strip(), surfacePerValue=inputs['surfacePerValue'],
        spacing=inputs['spacing'].strip()))


def _all_fields(draft) -> dict:
    return {f.name: getattr(draft, f.name) for f in dataclasses.fields(draft)
            if f.init and f.name != 'uuid'}


def _region_ok(region, inputs, store) -> DialogOutcome:
    name, message = _named(region, inputs, store)
    if message:
        return _refuse(message)
    draft = dataclasses.replace(
        region, name=name, method=inputs['method'],
        expression=inputs['expression'].strip(), zoneName=inputs['zoneName'].strip(),
        setName=inputs['setName'].strip(),
        boxMinX=inputs['boxMinX'], boxMinY=inputs['boxMinY'], boxMinZ=inputs['boxMinZ'],
        boxMaxX=inputs['boxMaxX'], boxMaxY=inputs['boxMaxY'], boxMaxZ=inputs['boxMaxZ'])
    message = _errors(store, draft)
    if message:
        return _refuse(message)
    return DialogOutcome(True, None, _all_fields(draft))


def _curve_ok(curve, inputs, store) -> DialogOutcome:
    name, message = _named(curve, inputs, store)
    if message:
        return _refuse(message)
    draft = dataclasses.replace(
        curve, name=name, method=inputs['method'], points=curve_points_text(inputs['points']),
        numberOfSamples=curve_samples(inputs['numberOfSamples']),
        patch=inputs['patch'].strip(), featureAngle=inputs['featureAngle'].strip())
    message = _errors(store, draft)
    if message:
        return _refuse(message)
    return DialogOutcome(True, None, _all_fields(draft))


def _boundary_ok(scaffold, inputs, store) -> DialogOutcome:
    from foamflow.base.scaffold.validation import scaffoldErrors
    name = inputs['name']
    errors = scaffoldErrors(dataclasses.replace(scaffold, name=name, boundaries=list(inputs['boundaries'])))
    if errors:                                   # P-4 resolved: BoundaryScaffoldDialog._valid runs it
        return _refuse('\n'.join(errors))
    if store.nameDuplicates(scaffold.uuid, name):
        return _refuse(MSG_SURFACE_NAME_EXISTS)
    boundaries = list(inputs['boundaries'])
    if len(boundaries) == 0:
        return _refuse(MSG_NO_BOUNDARY)
    return DialogOutcome(True, None, {'name': name, 'boundaries': boundaries})


_HANDLERS = {
    'plane': _plane_ok,
    'point': _point_ok,
    'isoClip': _iso_clip_ok,
    'isoSurface': _iso_surface_ok,
    'region': _region_ok,
    'curve': _curve_ok,
    'boundary': _boundary_ok,
}


def apply_fields(scaffold, fields: dict):
    """A copy of ``scaffold`` with ``fields`` (never the live object)."""
    return dataclasses.replace(scaffold, **fields)


def iter_dialog_kinds() -> Iterable[str]:
    return iter(DIALOG_KINDS)

# =========================================================================== #
# Wave 4 REP report geometry (merged from p7w4-rrep 7c711965, seam S-COPY).
# The pitch axis rule itself is force_coeffs.carryPitchAxis (DF-23 rework).
# =========================================================================== #
import sys  # noqa: E402
from typing import Callable  # noqa: E402


# ---------------------------------------------------------------------------
# Force pitch axis
# ---------------------------------------------------------------------------

class PitchAxisError(ValueError):
    """The explicit pitch axis cannot be emitted; the text says why."""


def pitch_axis_for(axis, drag0, lift0, dragDir, liftDir) -> list:
    """The emitted pitch axis for an explicit ``axis`` given at AOA=0, AOS=0.

    The axis is turned with the directions (force_coeffs.carryPitchAxis): one
    normal to the unrotated drag/lift comes out as unit(dragDir x liftDir) with
    its sense, one in or across the drag/lift plane keeps its components along
    drag, lift and drag x lift (DF-23 rework, owner 2026-12-09: v13 accepts an
    in-plane pitch axis, so the report no longer refuses one)."""
    from foamflow.openfoam.function_objects.force_coeffs import carryPitchAxis
    try:
        return carryPitchAxis(axis, drag0, lift0, dragDir, liftDir)
    except ValueError as e:
        raise PitchAxisError(str(e)) from e


# ---------------------------------------------------------------------------
# Point -> region
# ---------------------------------------------------------------------------

class MeshProvider:
    """``loaded()`` -> bool; ``regions()`` -> region names; ``dataset(rname)`` -> vtkDataSet."""

    def loaded(self) -> bool:            # pragma: no cover - interface
        raise NotImplementedError

    def regions(self) -> Sequence[str]:  # pragma: no cover - interface
        raise NotImplementedError

    def dataset(self, rname: str):       # pragma: no cover - interface
        raise NotImplementedError


class _AppMeshProvider(MeshProvider):
    """The running application's internal-mesh actors (the Classic dialog's source)."""

    @staticmethod
    def _app():
        mod = sys.modules.get('foamflow.app')
        return getattr(mod, 'app', None) if mod is not None else None

    def loaded(self) -> bool:
        app = self._app()
        try:
            return bool(app is not None and app.internalMeshActorsLoaded())
        except Exception:
            return False

    def regions(self) -> Sequence[str]:
        from foamflow.coredb import coredb
        return list(coredb.CoreDB().getRegions())

    def dataset(self, rname: str):
        return self._app().internalMeshActor(rname).dataSet


_provider: MeshProvider = _AppMeshProvider()


def set_mesh_provider(provider: Optional[MeshProvider]) -> MeshProvider:
    """Install ``provider`` (None restores the application provider); returns the previous one."""
    global _provider
    previous = _provider
    _provider = provider if provider is not None else _AppMeshProvider()
    return previous


def mesh_loaded() -> bool:
    return _provider.loaded()


def point_in_dataset(point, dataSet) -> bool:
    """``foamflow.mesh.vtk_loader.isPointInDataSet`` without the rendering imports
    (FRZ-01: bounding-box pre-check, one cached locator per mesh)."""
    from foamflow.mesh import cell_locator_cache
    return cell_locator_cache.pointInDataSet(point, dataSet)


def region_for_point(coordinate, regions: Optional[Iterable[str]] = None,
                     dataset: Optional[Callable[[str], object]] = None) -> Optional[str]:
    """The first region whose internal-mesh dataset contains ``coordinate``, else None.

    With no arguments the installed mesh provider is used, exactly as the
    Classic dialog walks ``CoreDB().getRegions()`` only when mesh actors are
    loaded."""
    if regions is None:
        regions = _provider.regions() if _provider.loaded() else ()
    if dataset is None and isinstance(_provider, _AppMeshProvider):
        return _appRegionForPoint(coordinate, list(regions))     # FF-1116n: locate.point
    if dataset is None:
        dataset = _provider.dataset
    for rname in regions:
        if point_in_dataset(coordinate, dataset(rname)):
            return rname
    return None


# R11.14 A2 switch (FF-1116n): the application's point -> region test is the
# ``locate.point`` request where the Setup mesh is held (``mesh/volume_locate``,
# the point dialogs' path), never a locator over the mesh in the window.  An
# injected provider or dataset (tests, scripts) keeps the direct test above.
class CellsStillLoading(RuntimeError):
    """The data server is still reading the cells: no region can be told yet."""


def _stillReading(rname: str) -> bool:
    from foamflow.openfoam.polymesh import polymesh_loader
    check = getattr(polymesh_loader, 'cellsStillReading', None)     # lane a23x (server mode)
    if check is None:
        return False
    app = _AppMeshProvider._app()
    try:
        info = app.internalMeshActor(rname) if app is not None else None
    except Exception:       # noqa: BLE001 - no actor: nothing is being read
        return False
    return bool(info is not None and check(info))


def _refuseWhileReading(regions) -> None:
    reading = [r for r in regions if _stillReading(r)]
    if reading:
        raise CellsStillLoading('The mesh cells are still loading in the data server; try again in a moment.')


async def region_for_point_async(coordinate, regions: Optional[Iterable[str]] = None,
                                 dataset: Optional[Callable[[str], object]] = None) -> Optional[str]:
    """``region_for_point`` awaited: the ``locate.point`` request per region (no
    locator in the window, no block of the event loop)."""
    if dataset is not None or not isinstance(_provider, _AppMeshProvider):
        return region_for_point(coordinate, regions, dataset)
    if regions is None:
        regions = _provider.regions() if _provider.loaded() else ()
    regions = list(regions)
    if not regions:
        return None
    _refuseWhileReading(regions)
    from foamflow.mesh import volume_locate
    return await volume_locate.regionForPoint([float(v) for v in coordinate], regions)


def _appRegionForPoint(coordinate, regions: list) -> Optional[str]:
    """The application provider's test for a caller that cannot await: with no
    event loop on this thread it runs ``region_for_point_async`` to the end.
    With one running (a synchronous API call such as ``validate``/``plan`` from
    the window) it cannot wait: the cells already in the window (local mode)
    are tested as before; cells the data server holds or still reads (no
    dataset here) are refused with the reason, never read in the window."""
    import asyncio
    if not regions:
        return None
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(region_for_point_async(coordinate, regions))
    _refuseWhileReading(regions)
    datasets = [(rname, _provider.dataset(rname)) for rname in regions]
    if any(data is None for _rname, data in datasets):
        raise CellsStillLoading('The mesh cells are held in the data server; '
                                'this point needs the awaited test (region_for_point_async).')
    for rname, data in datasets:
        if point_in_dataset(coordinate, data):
            return rname
    return None

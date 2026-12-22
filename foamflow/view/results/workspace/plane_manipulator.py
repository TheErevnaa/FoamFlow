#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One plane manipulator for every plane in the Results viewport (GH S18).

Used by the section tool (``section_gizmo.SectionGizmo``), the plane and disk
dialogs (``scaffolds/surface_preview_controller``) and the inline surface
editor (``surface_editor_preview``).  It replaces the stock
``vtkImplicitPlaneWidget2``, whose box was half the model (``PlaceFactor`` 0.5),
clamped a typed origin into that box, drew white handles sized from the box
and showed a full box outline at all times.

What is drawn
-------------
* the sheet: the plane cut by the data bounds plus a small margin, a
  translucent fill in the theme accent with a crisp outline.  A plane that
  misses the data box is drawn as a model-sized square, never a tiny patch;
* the data box as a thin outline, only while a handle is dragged;
* handles, kept at a constant size on screen and drawn on top of the model
  (an overlay renderer on layer 1 that shares the camera):

  ======== ==========================================================
  arrow    push / pull the plane along its normal (also: the sheet)
  ball     at the arrow tip: tilt the normal freely (any angle)
  rings    two arcs: rotate about one in-plane axis
  centre   move the origin in the plane
  ======== ==========================================================

* a readout next to the handle while dragging: origin, normal and the angle
  turned.  Shift snaps: rotation to the snap step (15 degrees by default,
  5 / 15 / 45 settable), a tilt to the nearest axis or diagonal direction.
  A right click on a handle opens a menu: align the normal to X / Y / Z, flip,
  centre on the model, snap step.

Cost
----
Nothing here filters data.  A mouse move does a few world/display
conversions, rebuilds a polygon of at most six points and re-renders.  The
owners decide what a move costs; :attr:`planeMoved` fires per move,
:attr:`interactionFinished` once on release, so an exact cut belongs on the
release (see ``surface_editor_preview``).

Events
------
The observers sit on the interactor at priority 1.0, above the FoamFlow camera
styles (priority 0 on the interactor), so a press on a handle is taken (the
event is aborted) and any other press reaches the camera.  Picking is pure
screen-space geometry against the handle shapes: no hardware pick, no render.

Pure geometry is in module-level functions so it can be tested without a
render window.
"""
from __future__ import annotations

import logging
import math

from PySide6.QtCore import QObject, Signal
from vtkmodules.vtkCommonCore import vtkCommand, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkCommonTransforms import vtkTransform
from vtkmodules.vtkFiltersSources import (vtkArrowSource, vtkOutlineSource,
                                          vtkSphereSource)
from vtkmodules.vtkRenderingCore import (vtkActor, vtkPolyDataMapper, vtkRenderer,
                                         vtkTextActor)

from widgets.rendering import click_owner

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Look (pixel sizes; colours come from theme tokens)
# --------------------------------------------------------------------------- #

MAX_SHEET_OPACITY = 0.5
DEFAULT_SHEET_OPACITY = 0.18
SHEET_MARGIN = 0.05          # the sheet overhangs the data box by 5 % of its size
ARROW_PX = 84.0              # arrow length on screen
TILT_PX = 104.0              # tilt ball distance from the origin
BALL_PX = 7.5                # tilt ball radius
CENTRE_PX = 7.0              # centre handle radius
RING_PX = 62.0               # rotation arc radius
PICK_TOLERANCE_PX = 8.0
SNAP_STEPS = (5.0, 15.0, 45.0)
DEFAULT_SNAP_STEP = 15.0
_ARC_SEGMENTS = 48
_PRIORITY = 1.0

# theme tokens (see foamflow/view/theming/tokens.py)
_TOKENS = {
    'fill': 'accent', 'hover': 'accent.hover', 'box': 'border',
    'text': 'text.primary', 'label': 'legend.bg',
}
_FALLBACK = {
    'fill': (0.16, 0.40, 0.77), 'hover': (0.14, 0.35, 0.68), 'box': (0.51, 0.54, 0.58),
    'text': (0.12, 0.13, 0.16), 'label': (1.0, 1.0, 1.0),
}

DRAG_AXES = ('free', 'x', 'y', 'z', 'normal')
HANDLES = ('centre', 'ball', 'arrow', 'ring_u', 'ring_v', 'sheet')

_VTK_CURSOR_DEFAULT = 0
_VTK_CURSOR_SIZEALL = 8
_VTK_CURSOR_HAND = 9
_CURSORS = {'centre': _VTK_CURSOR_SIZEALL, 'arrow': _VTK_CURSOR_SIZEALL,
            'sheet': _VTK_CURSOR_SIZEALL}


# --------------------------------------------------------------------------- #
# Vector helpers
# --------------------------------------------------------------------------- #

def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _length(a):
    return math.sqrt(_dot(a, a))


def unit(v):
    """``v`` normalised; ValueError for a zero vector."""
    length = _length(v)
    if length < 1e-300 or not math.isfinite(length):
        raise ValueError('zero vector')
    return (v[0] / length, v[1] / length, v[2] / length)


def plane_frame(normal):
    """Two unit in-plane axes (u, v) with u x v = normal."""
    n = unit(normal)
    helper = min(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
                 key=lambda e: abs(_dot(e, n)))
    u = unit(_cross(helper, n))
    v = _cross(n, u)
    return u, v


def rotate(vector, axis, degrees):
    """``vector`` turned about ``axis`` by ``degrees`` (right hand)."""
    k = unit(axis)
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    kv = _cross(k, vector)
    kd = _dot(k, vector)
    return tuple(vector[i] * c + kv[i] * s + k[i] * kd * (1.0 - c) for i in range(3))


def signed_angle(a, b, axis):
    """Angle in degrees from ``a`` to ``b`` about ``axis``."""
    return math.degrees(math.atan2(_dot(_cross(a, b), unit(axis)), _dot(a, b)))


def angle_between(a, b):
    c = _dot(unit(a), unit(b))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def snap_angle(degrees, step):
    step = float(step)
    if step <= 0:
        return float(degrees)
    return round(float(degrees) / step) * step


def _snap_directions():
    found = []
    for x in (-1, 0, 1):
        for y in (-1, 0, 1):
            for z in (-1, 0, 1):
                if (x, y, z) != (0, 0, 0):
                    found.append(unit((x, y, z)))
    return tuple(found)


SNAP_DIRECTIONS = _snap_directions()      # the 6 axes, 12 edge and 8 corner diagonals


def snap_direction(normal):
    """The axis-aligned or 45-degree diagonal direction nearest ``normal``."""
    n = unit(normal)
    return max(SNAP_DIRECTIONS, key=lambda d: _dot(d, n))


# --------------------------------------------------------------------------- #
# Drag-axis constraint (shared with the section gizmo)
# --------------------------------------------------------------------------- #

def axis_direction(axis, normal):
    """The unit direction a drag may move along, or None for free movement."""
    key = str(axis).lower()
    if key == 'free':
        return None
    if key in ('x', 'y', 'z'):
        vec = [0.0, 0.0, 0.0]
        vec['xyz'.index(key)] = 1.0
        return tuple(vec)
    if key == 'normal':
        length = sum(float(v) ** 2 for v in normal) ** 0.5
        if length < 1e-12:
            return None
        return tuple(float(v) / length for v in normal)
    raise ValueError(f'drag axis must be one of {DRAG_AXES}, got {axis!r}')


def pointer_travel(start, direction, ray_near, ray_far):
    """Parameter t of the point ``start + t*direction`` nearest the pointer ray.

    ``ray_near``/``ray_far`` are two world points on the ray under the cursor.
    None if the ray is degenerate or runs along ``direction``.
    """
    ray = [ray_far[i] - ray_near[i] for i in range(3)]
    length = sum(v * v for v in ray) ** 0.5
    if not length:
        return None
    ray = [v / length for v in ray]
    cosine = sum(direction[i] * ray[i] for i in range(3))
    denom = 1.0 - cosine * cosine
    if denom < 1e-6:
        return None
    off = [start[i] - ray_near[i] for i in range(3)]
    along_ray = sum(ray[i] * off[i] for i in range(3))
    along_line = sum(direction[i] * off[i] for i in range(3))
    return (cosine * along_ray - along_line) / denom


def constrained_origin(start, direction, travel, start_travel):
    """``start`` moved along ``direction`` by the pointer's travel since the press."""
    shift = travel - start_travel
    return [start[i] + shift * direction[i] for i in range(3)]


def project_onto_axis(start, current, direction):
    """``current`` projected onto the line ``start + t*direction``."""
    t = sum((current[i] - start[i]) * direction[i] for i in range(3))
    return [start[i] + t * direction[i] for i in range(3)]


def ray_plane(near, far, point, normal):
    """Where the ray near->far meets the plane (point, normal); None if parallel."""
    d = _sub(far, near)
    denom = _dot(d, normal)
    if abs(denom) < 1e-12 * max(_length(d), 1e-300):
        return None
    t = _dot(_sub(point, near), normal) / denom
    return _add(near, _mul(d, t))


def ray_sphere(near, far, centre, radius, prefer=None):
    """Where the ray meets the sphere, or the sphere point closest to the ray.

    Of the two hits, the one nearer ``prefer`` (the previous tip) is taken, so a
    tilt stays continuous when the tip passes behind the origin; with no
    ``prefer`` the hit nearer the camera."""
    d = unit(_sub(far, near))
    oc = _sub(near, centre)
    b = _dot(oc, d)
    c = _dot(oc, oc) - radius * radius
    disc = b * b - c
    if disc >= 0:
        root = math.sqrt(disc)
        hits = [_add(near, _mul(d, t)) for t in (-b - root, -b + root)]
        if prefer is None:
            return hits[0]
        return min(hits, key=lambda h: _length(_sub(h, prefer)))
    closest = _add(near, _mul(d, -b))
    off = _sub(closest, centre)
    return _add(centre, _mul(unit(off), radius))


class LockGate:
    """Lock + Ctrl-drag-once decision, with no VTK in it.

    ``press(ctrl)`` is called on every left press before a handle is picked and
    returns whether the manipulator may take it.  A locked gate only lets a
    Ctrl press through, and only until that drag (or a press on no handle) ends.
    """

    def __init__(self):
        self.locked = False
        self.ctrl_once = False

    def set_locked(self, locked, interacting=False):
        locked = bool(locked)
        # A live re-sync re-asserts the same lock mid Ctrl-drag; keep the drag.
        if locked == self.locked and self.ctrl_once:
            return
        self.locked = locked
        self.ctrl_once = False

    def press(self, ctrl):
        if self.locked and ctrl:
            self.ctrl_once = True
        return self.accepts()

    def accepts(self):
        return (not self.locked) or self.ctrl_once

    def release(self, interacting):
        """A release with no drag in progress closes the one-shot."""
        if self.ctrl_once and not interacting:
            self.ctrl_once = False

    def drag_ended(self):
        self.ctrl_once = False


def clamp_opacity(value):
    return min(max(float(value), 0.0), MAX_SHEET_OPACITY)


# --------------------------------------------------------------------------- #
# Sheet geometry
# --------------------------------------------------------------------------- #

def valid_bounds(bounds):
    try:
        b = tuple(float(v) for v in bounds)
    except (TypeError, ValueError):
        return False
    return (len(b) == 6 and all(math.isfinite(v) for v in b)
            and b[0] <= b[1] and b[2] <= b[3] and b[4] <= b[5])


def expand_bounds(bounds, fraction=SHEET_MARGIN):
    """``bounds`` grown on every side by ``fraction`` of the box diagonal."""
    b = [float(v) for v in bounds]
    diag = math.sqrt(sum((b[2 * i + 1] - b[2 * i]) ** 2 for i in range(3)))
    pad = fraction * diag if diag > 0 else 0.5
    return (b[0] - pad, b[1] + pad, b[2] - pad, b[3] + pad, b[4] - pad, b[5] + pad)


_BOX_EDGES = ((0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7),
              (0, 4), (1, 5), (2, 6), (3, 7))


def plane_box_polygon(origin, normal, bounds):
    """The plane cut by the box: 3..6 corner points in order, or [] if it misses."""
    n = unit(normal)
    corners = [(bounds[i], bounds[2 + j], bounds[4 + k])
               for k in (0, 1) for j in (0, 1) for i in (0, 1)]
    dist = [_dot(_sub(c, origin), n) for c in corners]
    points = []
    for a, b in _BOX_EDGES:
        da, db = dist[a], dist[b]
        if (da > 0) == (db > 0) and da != 0 and db != 0:
            continue
        if da == db:
            candidates = (corners[a], corners[b])
        else:
            t = da / (da - db)
            candidates = (_add(corners[a], _mul(_sub(corners[b], corners[a]), t)),)
        for p in candidates:
            if all(_length(_sub(p, q)) > 1e-12 * (1 + _length(p)) for q in points):
                points.append(p)
    if len(points) < 3:
        return []
    centre = _mul((sum(p[0] for p in points), sum(p[1] for p in points),
                   sum(p[2] for p in points)), 1.0 / len(points))
    u, v = plane_frame(n)
    points.sort(key=lambda p: math.atan2(_dot(_sub(p, centre), v), _dot(_sub(p, centre), u)))
    return points


def sheet_polygon(origin, normal, bounds, margin=SHEET_MARGIN):
    """What the sheet draws: the plane cut by the (margin-grown) data box.

    A plane that misses the box is drawn as a square through ``origin`` as
    wide as the box diagonal, so the sheet is never a tiny patch."""
    box = expand_bounds(bounds, margin)
    polygon = plane_box_polygon(origin, normal, box)
    if polygon:
        return polygon
    diag = math.sqrt(sum((box[2 * i + 1] - box[2 * i]) ** 2 for i in range(3)))
    half = 0.5 * (diag if diag > 0 else 1.0)
    u, v = plane_frame(normal)
    return [_add(origin, _add(_mul(u, su * half), _mul(v, sv * half)))
            for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def point_in_polygon_2d(point, polygon):
    x, y = point
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def distance_to_segment_2d(p, a, b):
    ax, ay = b[0] - a[0], b[1] - a[1]
    length2 = ax * ax + ay * ay
    if length2 <= 0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / length2))
    return math.hypot(p[0] - a[0] - t * ax, p[1] - a[1] - t * ay)


def arc_points(origin, axis_a, axis_b, radius, start=-90.0, stop=90.0,
               segments=_ARC_SEGMENTS):
    """Points of the arc ``origin + r(cos t a + sin t b)`` for t in [start, stop]."""
    out = []
    for i in range(segments + 1):
        t = math.radians(start + (stop - start) * i / segments)
        out.append(_add(origin, _add(_mul(axis_a, radius * math.cos(t)),
                                     _mul(axis_b, radius * math.sin(t)))))
    return out


def world_per_pixel(renderer, point):
    """World length of one screen pixel at ``point`` (camera-distance aware)."""
    camera = renderer.GetActiveCamera()
    height = max(1, int(renderer.GetSize()[1]))
    if camera.GetParallelProjection():
        return 2.0 * camera.GetParallelScale() / height
    direction = unit(camera.GetDirectionOfProjection())
    depth = _dot(_sub(point, camera.GetPosition()), direction)
    depth = max(depth, 1e-9 * max(1.0, _length(camera.GetPosition())))
    return 2.0 * depth * math.tan(math.radians(camera.GetViewAngle()) / 2.0) / height


def theme_rgb(key, fallback):
    """A theme token as an (r, g, b) tuple, or ``fallback`` with no theme loaded."""
    try:
        from PySide6.QtGui import QColor
        from foamflow.view.theming import themeManager
        if themeManager.tokens() is not None:
            c = QColor(themeManager.colorHex(key))
            if c.isValid():
                r, g, b, _a = c.getRgbF()
                return (r, g, b)
    except Exception:                                       # noqa: BLE001
        logger.debug('plane manipulator theme lookup failed', exc_info=True)
    return fallback


def _fmt(v):
    return f'{float(v):.4g}'


def readout_text(origin, normal, angle=None):
    lines = ['Origin  ' + '  '.join(_fmt(v) for v in origin),
             'Normal  ' + '  '.join(f'{float(v):.3f}' for v in normal)]
    if angle is not None:
        lines.append(f'Angle  {float(angle):.1f}°')
    return '\n'.join(lines)


# --------------------------------------------------------------------------- #
# VTK building blocks
# --------------------------------------------------------------------------- #

def _polyline(points, closed=False):
    pts = vtkPoints()
    for p in points:
        pts.InsertNextPoint(*p)
    cells = vtkCellArray()
    n = len(points)
    cells.InsertNextCell(n + (1 if closed and n else 0))
    for i in range(n):
        cells.InsertCellPoint(i)
    if closed and n:
        cells.InsertCellPoint(0)
    data = vtkPolyData()
    data.SetPoints(pts)
    data.SetLines(cells)
    return data


def _polygon(points):
    pts = vtkPoints()
    for p in points:
        pts.InsertNextPoint(*p)
    cells = vtkCellArray()
    cells.InsertNextCell(len(points))
    for i in range(len(points)):
        cells.InsertCellPoint(i)
    data = vtkPolyData()
    data.SetPoints(pts)
    data.SetPolys(cells)
    return data


def _actor(data=None, port=None):
    mapper = vtkPolyDataMapper()
    if port is not None:
        mapper.SetInputConnection(port)
    elif data is not None:
        mapper.SetInputData(data)
    mapper.ScalarVisibilityOff()
    actor = vtkActor()
    actor.SetMapper(mapper)
    actor.SetPickable(0)
    actor.SetUseBounds(False)        # never part of ResetCamera / visible bounds
    return actor


def _fontFile():
    try:
        from resources import resource
        path = resource.file('PretendardVariable.ttf')
        return str(path) if path.exists() else None
    except Exception:                                       # noqa: BLE001
        logger.debug('plane manipulator: no theme font', exc_info=True)
        return None


# --------------------------------------------------------------------------- #
# The manipulator
# --------------------------------------------------------------------------- #

class PlaneManipulator(QObject):
    """A model-sized plane with push, tilt, rotate and move handles.

    Programmatic changes (``setPlane``, ``setBounds``) emit nothing, so fields
    and handle stay in sync without feedback loops; a user gesture (drag or a
    context-menu action) emits ``interactionStarted``, ``planeMoved`` and
    ``interactionFinished``.
    """

    planeMoved = Signal(object, object)          # origin, normal: every drag move
    interactionStarted = Signal()
    interactionFinished = Signal(object, object)  # origin, normal on release
    hoverChanged = Signal(str)                   # handle name or ''

    def __init__(self, interactor, parent=None, renderer=None):
        super().__init__(parent)
        self._interactor = interactor
        self._renderer = renderer
        self._overlay = None
        self._origin = (0.0, 0.0, 0.0)
        self._normal = (0.0, 0.0, 1.0)
        self._bounds = (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)
        self._gate = LockGate()
        self._dragAxis = 'free'
        self._snapStep = DEFAULT_SNAP_STEP
        self._sheetOpacity = DEFAULT_SHEET_OPACITY
        self._sheetPickable = True
        self._sheetVisible = True
        self._shown = False
        self._closed = False
        self._hover = ''
        self._drag = None             # the active gesture (dict) or None
        self._dragOrigin = None       # origin at the press (drag-axis constraint)
        self._otherButton = False     # a press the camera took is still down
        self._angle = None
        self._tags = []
        self._renderTag = None
        self._wpp = 1.0
        self._menu = None
        self._colours = {}

        self._buildActors()
        self.applyTheme()
        self._connectTheme()
        if interactor is not None:
            for event, slot in (
                    (vtkCommand.LeftButtonPressEvent, self._onPress),
                    (vtkCommand.MouseMoveEvent, self._onMove),
                    (vtkCommand.LeftButtonReleaseEvent, self._onRelease),
                    (vtkCommand.RightButtonPressEvent, self._onRightPress),
                    (vtkCommand.MiddleButtonPressEvent, self._onOtherPress),
                    (vtkCommand.MiddleButtonReleaseEvent, self._onOtherRelease),
                    (vtkCommand.RightButtonReleaseEvent, self._onOtherRelease)):
                self._tags.append(interactor.AddObserver(event, slot, _PRIORITY))

    # ------------------------------------------------------------------ build
    def _buildActors(self):
        self._sheet = _actor(_polygon([(0, 0, 0), (1, 0, 0), (0, 1, 0)]))
        self._outline = _actor(_polyline([(0, 0, 0), (1, 0, 0)]))
        self._box = _actor()
        self._boxSource = vtkOutlineSource()
        self._box.GetMapper().SetInputConnection(self._boxSource.GetOutputPort())
        self._box.SetVisibility(False)

        # handles in pixel units; one transform places, orients and scales them
        self._handleTransform = vtkTransform()
        arrow = vtkArrowSource()
        arrow.SetTipLength(0.24)
        arrow.SetTipRadius(0.085)
        arrow.SetShaftRadius(0.028)
        arrow.SetTipResolution(28)
        arrow.SetShaftResolution(20)
        arrowScale = vtkTransform()
        arrowScale.Scale(ARROW_PX, ARROW_PX, ARROW_PX)
        from vtkmodules.vtkFiltersGeneral import vtkTransformPolyDataFilter
        scaled = vtkTransformPolyDataFilter()
        scaled.SetTransform(arrowScale)
        scaled.SetInputConnection(arrow.GetOutputPort())
        self._arrow = _actor(port=scaled.GetOutputPort())
        self._arrowFilter = scaled          # keep the pipeline alive

        ball = vtkSphereSource()
        ball.SetRadius(BALL_PX)
        ball.SetCenter(TILT_PX, 0.0, 0.0)
        ball.SetThetaResolution(24)
        ball.SetPhiResolution(16)
        self._ball = _actor(port=ball.GetOutputPort())
        self._ballSource = ball

        centre = vtkSphereSource()
        centre.SetRadius(CENTRE_PX)
        centre.SetThetaResolution(24)
        centre.SetPhiResolution(16)
        self._centre = _actor(port=centre.GetOutputPort())
        self._centreSource = centre

        # local frame: x = normal, y = u, z = v.  Ring about u lies in (x, z),
        # ring about v in (x, y); both on the normal side, -90..+90 degrees.
        self._ringU = _actor(_polyline(arc_points((0, 0, 0), (1, 0, 0), (0, 0, 1), RING_PX)))
        self._ringV = _actor(_polyline(arc_points((0, 0, 0), (1, 0, 0), (0, 1, 0), RING_PX)))

        self._handleActors = {'arrow': self._arrow, 'ball': self._ball,
                              'centre': self._centre, 'ring_u': self._ringU,
                              'ring_v': self._ringV}
        for actor in self._handleActors.values():
            actor.SetUserTransform(self._handleTransform)
            prop = actor.GetProperty()
            prop.SetAmbient(0.35)
            prop.SetDiffuse(0.75)
            prop.SetSpecular(0.25)
            prop.SetSpecularPower(30)
        for actor in (self._ringU, self._ringV, self._outline, self._box):
            prop = actor.GetProperty()
            prop.SetRenderLinesAsTubes(True)
            prop.LightingOff()

        self._label = vtkTextActor()
        self._label.SetUseBounds(False)
        self._label.SetVisibility(False)
        self._label.SetPickable(0)
        tp = self._label.GetTextProperty()
        tp.SetFontSize(13)
        font = _fontFile()
        if font is not None:
            tp.SetFontFamily(4)       # VTK_FONT_FILE
            tp.SetFontFile(font)
        tp.SetFrame(1)
        tp.SetFrameWidth(1)
        tp.SetBackgroundOpacity(0.88)
        tp.SetLineSpacing(1.15)
        tp.SetJustificationToLeft()
        tp.SetVerticalJustificationToBottom()

    def _sceneActors(self):
        return (self._sheet, self._outline, self._box)

    def _overlayActors(self):
        return tuple(self._handleActors.values())

    # ------------------------------------------------------------------ theme
    def _connectTheme(self):
        try:
            from foamflow.view.theming import themeManager
            themeManager.themeChanged.connect(self._onThemeChanged)
            self._themeConnected = True
        except Exception:                                   # noqa: BLE001
            self._themeConnected = False
            logger.debug('plane manipulator: no theme signal', exc_info=True)

    def _onThemeChanged(self, *_):
        self.applyTheme()
        self._render()

    def colours(self):
        return dict(self._colours)

    def applyTheme(self):
        """Read the colours from the theme tokens (live restyle)."""
        self._colours = {role: theme_rgb(token, _FALLBACK[role])
                         for role, token in _TOKENS.items()}
        # the centre handle: the accent lifted towards white, readable on both themes
        self._colours['centre'] = tuple(0.45 * a + 0.55 for a in self._colours['fill'])
        c = self._colours
        sheet = self._sheet.GetProperty()
        sheet.SetColor(*c['fill'])
        sheet.SetOpacity(self._sheetOpacity)
        # the contour of the plane lies in the same place: it is drawn in front, without a speckled mix (RG-185)
        self._sheet.GetMapper().SetResolveCoincidentTopologyToPolygonOffset()
        self._sheet.GetMapper().SetRelativeCoincidentTopologyPolygonOffsetParameters(4.0, 4.0)
        sheet.LightingOff()
        sheet.BackfaceCullingOff()
        outline = self._outline.GetProperty()
        outline.SetColor(*c['fill'])
        outline.SetLineWidth(2.0)
        box = self._box.GetProperty()
        box.SetColor(*c['box'])
        box.SetOpacity(0.7)
        box.SetLineWidth(1.0)
        self._centre.GetProperty().SetColor(*c['centre'])
        tp = self._label.GetTextProperty()
        tp.SetColor(*c['text'])
        tp.SetBackgroundColor(*c['label'])
        tp.SetFrameColor(*c['box'])
        self._applyHighlight()

    def _applyHighlight(self):
        c = self._colours
        active = self._drag['handle'] if self._drag else self._hover
        for name, actor in self._handleActors.items():
            prop = actor.GetProperty()
            hot = name == active
            if name == 'centre':
                prop.SetColor(*(c['hover'] if hot else c['centre']))
                prop.SetEdgeColor(*c['fill'])
                continue
            prop.SetColor(*(c['hover'] if hot else c['fill']))
            if name.startswith('ring'):
                prop.SetLineWidth(4.5 if hot else 3.0)
        sheetHot = active == 'sheet'
        self._sheet.GetProperty().SetOpacity(
            min(self._sheetOpacity * (1.6 if sheetHot else 1.0), 1.0))
        self._outline.GetProperty().SetLineWidth(3.0 if sheetHot or active else 2.0)
        self._outline.GetProperty().SetColor(*(c['hover'] if active else c['fill']))

    # ------------------------------------------------------------------ public
    def setPlane(self, origin, normal):
        """Place the plane.  Emits nothing."""
        try:
            n = unit([float(v) for v in normal])
        except ValueError:
            return
        self._origin = tuple(float(v) for v in origin)
        self._normal = n
        self._update()
        self._render()

    def plane(self):
        return tuple(self._origin), tuple(self._normal)

    def setBounds(self, bounds):
        """Fit the sheet to ``bounds`` (xmin,xmax,ymin,ymax,zmin,zmax); the plane stays."""
        if valid_bounds(bounds):
            self._bounds = tuple(float(v) for v in bounds)
            self._boxSource.SetBounds(*self._bounds)
            self._update()
            self._render()

    def bounds(self):
        return tuple(self._bounds)

    def fitToVisibleData(self):
        """Re-fit the sheet to what the renderer shows now (data or visibility changed)."""
        renderer = self.renderer()
        if renderer is None:
            return False
        bounds = renderer.ComputeVisiblePropBounds()
        if not valid_bounds(bounds):
            return False
        self.setBounds(bounds)
        return True

    def sheetPolygon(self):
        return sheet_polygon(self._origin, self._normal, self._bounds)

    def setDragAxis(self, axis):
        axis_direction(axis, (0, 0, 1))              # validates
        self._dragAxis = str(axis).lower()

    def dragAxis(self):
        return self._dragAxis

    def setSnapStep(self, degrees):
        self._snapStep = max(0.0, float(degrees))

    def snapStep(self):
        return self._snapStep

    def setLocked(self, locked):
        self._gate.set_locked(locked)

    def isLocked(self):
        return self._gate.locked

    def processesEvents(self):
        """False while a locked manipulator leaves the presses to the camera."""
        return self._gate.accepts()

    def setSheetOpacity(self, a):
        self._sheetOpacity = clamp_opacity(a)
        self._applyHighlight()
        self._render()

    def sheetOpacity(self):
        return self._sheetOpacity

    def setSheetPickable(self, pickable):
        """Whether a press on the sheet pushes the plane (default) or goes to the camera."""
        self._sheetPickable = bool(pickable)

    def sheetPickable(self):
        return self._sheetPickable

    def setSheetVisible(self, visible):
        """Hide the sheet (a disk or a bounded plane draws its own shape)."""
        self._sheetVisible = bool(visible)
        self._sheet.SetVisibility(self._shown and self._sheetVisible)
        self._outline.SetVisibility(self._shown and self._sheetVisible)
        self._render()

    def sheetVisible(self):
        return self._sheetVisible

    def renderer(self):
        if self._renderer is not None:
            return self._renderer
        iren = self._interactor
        if iren is None:
            return None
        try:
            x, y = iren.GetLastEventPosition()
            found = iren.FindPokedRenderer(x, y)
        except Exception:                                   # noqa: BLE001
            logger.debug('plane manipulator: no renderer', exc_info=True)
            found = None
        if found is None:
            window = iren.GetRenderWindow()
            found = window.GetRenderers().GetFirstRenderer() if window else None
        self._renderer = found
        return found

    def show(self):
        if self._closed or self._shown:
            return
        renderer = self.renderer()
        if renderer is None:
            return
        for actor in self._sceneActors():
            renderer.AddActor(actor)
        self._overlay = self._makeOverlay(renderer)
        target = self._overlay if self._overlay is not None else renderer
        for actor in self._overlayActors():
            target.AddActor(actor)
        target.AddActor2D(self._label)
        self._renderTag = renderer.AddObserver(vtkCommand.StartEvent, self._onRenderStart)
        self._shown = True
        self._sheet.SetVisibility(self._sheetVisible)
        self._outline.SetVisibility(self._sheetVisible)
        self._update()
        self._render()

    def hide(self):
        if not self._shown:
            return
        self._cancelDrag()
        renderer = self.renderer()
        if renderer is not None:
            for actor in self._sceneActors():
                renderer.RemoveActor(actor)
            if self._renderTag is not None:
                renderer.RemoveObserver(self._renderTag)
        self._renderTag = None
        target = self._overlay if self._overlay is not None else renderer
        if target is not None:
            for actor in self._overlayActors():
                target.RemoveActor(actor)
            target.RemoveActor2D(self._label)
        self._dropOverlay()
        self._shown = False
        self._setHover('')
        self._render()

    def isShown(self):
        return self._shown

    def isClosed(self):
        return self._closed

    def close(self):
        """Remove every observer and prop this manipulator added."""
        if self._closed:
            return
        self.hide()
        if self._interactor is not None:
            for tag in self._tags:
                self._interactor.RemoveObserver(tag)
        self._tags = []
        if getattr(self, '_themeConnected', False):
            try:
                from foamflow.view.theming import themeManager
                themeManager.themeChanged.disconnect(self._onThemeChanged)
            except (RuntimeError, TypeError):
                pass
            self._themeConnected = False
        self._closed = True

    # -- user-level actions (also on the right-click menu) ------------------ #
    def alignTo(self, axis):
        """Normal along x / y / z (sign kept when it already points that way)."""
        key = str(axis).lower()
        target = [0.0, 0.0, 0.0]
        target['xyz'.index(key)] = 1.0
        if _dot(target, self._normal) < 0:
            target = [-v for v in target]
        self._userSet(self._origin, target)

    def flip(self):
        self._userSet(self._origin, _mul(self._normal, -1.0))

    def centreOnModel(self):
        b = self._bounds
        centre = ((b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2)
        locked, self._dragAxis = self._dragAxis, 'free'      # a menu move is not a drag along the lock
        try:
            self._userSet(centre, self._normal)
        finally:
            self._dragAxis = locked

    def _userSet(self, origin, normal):
        self.beginInteraction()
        self.interactTo(origin, normal)
        self.endInteraction()

    # -- gestures driven programmatically (tests, menu) ---------------------- #
    def beginInteraction(self, handle='sheet'):
        self._drag = {'handle': handle, 'origin': self._origin, 'normal': self._normal}
        self._dragOrigin = self._origin
        self._angle = None
        self._box.SetVisibility(self._shown)
        self.interactionStarted.emit()

    def interactTo(self, origin=None, normal=None):
        """Move like a drag would (the drag-axis constraint applies to the origin)."""
        if normal is not None:
            try:
                self._normal = unit([float(v) for v in normal])
            except ValueError:
                pass
        if origin is not None:
            self._origin = tuple(self._constrain([float(v) for v in origin]))
        self._update()
        self.planeMoved.emit(tuple(self._origin), tuple(self._normal))

    def endInteraction(self):
        self._drag = None
        self._dragOrigin = None
        self._angle = None
        self._gate.drag_ended()
        self._box.SetVisibility(False)
        self._label.SetVisibility(False)
        self._applyHighlight()
        self._restoreUpdateRate()
        self._render()
        self.interactionFinished.emit(tuple(self._origin), tuple(self._normal))

    def _cancelDrag(self):
        """Drop a gesture without a signal (hide/close mid-drag)."""
        if self._drag is not None:
            self._drag = None
            self._dragOrigin = None
            self._angle = None
            self._gate.drag_ended()
            self._box.SetVisibility(False)
            self._label.SetVisibility(False)
            self._restoreUpdateRate()

    def _constrain(self, origin):
        direction = axis_direction(self._dragAxis, self._normal)
        if direction is None or self._dragOrigin is None:
            return list(origin)
        return project_onto_axis(self._dragOrigin, origin, direction)

    # ------------------------------------------------------------------ drawing
    def _update(self):
        polygon = self.sheetPolygon()
        self._sheet.GetMapper().SetInputData(_polygon(polygon))
        self._outline.GetMapper().SetInputData(_polyline(polygon, closed=True))
        self._placeHandles()
        if self._drag is not None and self._label.GetVisibility():
            self._placeLabel()

    def _placeHandles(self):
        renderer = self.renderer() if self._shown else None
        if renderer is not None:
            try:
                self._wpp = world_per_pixel(renderer, self._origin)
            except ValueError:
                pass
        n = self._normal
        u, v = plane_frame(n)
        s = self._wpp
        o = self._origin
        m = (n[0] * s, u[0] * s, v[0] * s, o[0],
             n[1] * s, u[1] * s, v[1] * s, o[1],
             n[2] * s, u[2] * s, v[2] * s, o[2],
             0.0, 0.0, 0.0, 1.0)
        self._handleTransform.SetMatrix(m)

    def _placeLabel(self):
        renderer = self.renderer()
        if renderer is None:
            return
        handle = self._drag['handle'] if self._drag else 'centre'
        anchor = self._handleAnchor(handle)
        x, y = self._toDisplay(renderer, anchor)
        self._label.SetInput(readout_text(self._origin, self._normal, self._angle))
        width, height = renderer.GetSize()
        x = min(max(4.0, x + 18.0), max(4.0, width - 240.0))
        y = min(max(4.0, y + 14.0), max(4.0, height - 70.0))
        self._label.SetDisplayPosition(int(x), int(y))
        self._label.SetVisibility(True)

    def _handleAnchor(self, handle):
        n, s, o = self._normal, self._wpp, self._origin
        if handle == 'ball':
            return _add(o, _mul(n, TILT_PX * s))
        if handle == 'arrow':
            return _add(o, _mul(n, ARROW_PX * s))
        return o

    def _onRenderStart(self, *_):
        # Constant pixel size: re-scale the handles for the camera of this frame.
        # Only the handle transform is touched here: changing the overlay
        # renderer inside a render corrupted the heap under
        # vtkWindowToImageFilter (image export), see _syncOverlay.
        renderer = self.renderer()
        if renderer is None:
            return
        try:
            wpp = world_per_pixel(renderer, self._origin)
        except ValueError:
            return
        if abs(wpp - self._wpp) > 1e-9 * max(abs(wpp), 1e-300):
            self._wpp = wpp
            self._placeHandles()

    def _syncOverlay(self):
        """Overlay viewport and camera follow the scene renderer (outside a render)."""
        overlay, renderer = self._overlay, self._renderer
        if overlay is None or renderer is None:
            return
        viewport = tuple(renderer.GetViewport())
        if tuple(overlay.GetViewport()) != viewport:
            overlay.SetViewport(*viewport)
        if overlay.GetActiveCamera() is not renderer.GetActiveCamera():
            overlay.SetActiveCamera(renderer.GetActiveCamera())

    def _makeOverlay(self, renderer):
        window = renderer.GetRenderWindow()
        if window is None:
            return None
        overlay = vtkRenderer()
        overlay.SetLayer(1)
        overlay.SetInteractive(0)
        overlay.SetActiveCamera(renderer.GetActiveCamera())
        overlay.SetViewport(renderer.GetViewport())
        overlay.SetUseDepthPeeling(0)
        if window.GetNumberOfLayers() < 2:
            window.SetNumberOfLayers(2)
        window.AddRenderer(overlay)
        return overlay

    def _dropOverlay(self):
        overlay, self._overlay = self._overlay, None
        if overlay is None:
            return
        window = overlay.GetRenderWindow()
        if window is not None:
            window.RemoveRenderer(overlay)

    def _render(self):
        if self._interactor is None or not self._shown:
            return
        self._syncOverlay()
        try:
            self._interactor.Render()
        except Exception:                                   # noqa: BLE001
            logger.debug('plane manipulator render failed', exc_info=True)

    def _restoreUpdateRate(self):
        iren = self._interactor
        if iren is None:
            return
        window = iren.GetRenderWindow()
        if window is not None:
            window.SetDesiredUpdateRate(iren.GetStillUpdateRate())

    # ------------------------------------------------------------------ picking
    @staticmethod
    def _toDisplay(renderer, point):
        renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
        renderer.WorldToDisplay()
        d = renderer.GetDisplayPoint()
        return d[0], d[1]

    @staticmethod
    def _ray(renderer, x, y):
        ends = []
        for depth in (0.0, 1.0):
            renderer.SetDisplayPoint(x, y, depth)
            renderer.DisplayToWorld()
            w = renderer.GetWorldPoint()
            if not w[3]:
                return None
            ends.append(tuple(w[i] / w[3] for i in range(3)))
        return ends

    def pick(self, x, y):
        """The handle under display point (x, y), or ''."""
        renderer = self.renderer()
        if renderer is None or not self._shown:
            return ''
        self._syncOverlay()
        try:
            self._wpp = world_per_pixel(renderer, self._origin)
        except ValueError:
            return ''
        self._placeHandles()
        n, s, o = self._normal, self._wpp, self._origin
        u, v = plane_frame(n)
        p = (float(x), float(y))
        tol = PICK_TOLERANCE_PX
        disp = lambda w: self._toDisplay(renderer, w)            # noqa: E731
        centre = disp(o)
        if math.hypot(p[0] - centre[0], p[1] - centre[1]) <= CENTRE_PX + tol:
            return 'centre'
        ball = disp(_add(o, _mul(n, TILT_PX * s)))
        if math.hypot(p[0] - ball[0], p[1] - ball[1]) <= BALL_PX + tol:
            return 'ball'
        tip = disp(_add(o, _mul(n, ARROW_PX * s)))
        if distance_to_segment_2d(p, centre, tip) <= tol:
            return 'arrow'
        for name, axisB in (('ring_u', v), ('ring_v', u)):
            arc = [disp(w) for w in arc_points(o, n, axisB, RING_PX * s, segments=24)]
            if min(distance_to_segment_2d(p, arc[i], arc[i + 1])
                   for i in range(len(arc) - 1)) <= tol:
                return name
        if self._sheetVisible and self._sheetPickable:
            ray = self._ray(renderer, x, y)
            hit = ray_plane(ray[0], ray[1], o, n) if ray else None
            if hit is not None:
                poly = [(_dot(_sub(q, o), u), _dot(_sub(q, o), v)) for q in self.sheetPolygon()]
                if point_in_polygon_2d((_dot(_sub(hit, o), u), _dot(_sub(hit, o), v)), poly):
                    return 'sheet'
        return ''

    def _setHover(self, name):
        if name == self._hover:
            return
        self._hover = name
        self._applyHighlight()
        self._setCursor(_CURSORS.get(name, _VTK_CURSOR_HAND) if name else _VTK_CURSOR_DEFAULT)
        self.hoverChanged.emit(name)
        self._render()

    def _setCursor(self, shape):
        iren = self._interactor
        window = iren.GetRenderWindow() if iren is not None else None
        if window is not None:
            try:
                window.SetCurrentCursor(shape)
            except Exception:                               # noqa: BLE001
                logger.debug('plane manipulator cursor failed', exc_info=True)

    # ------------------------------------------------------------------ events
    @staticmethod
    def _abort(iren, tag):
        command = iren.GetCommand(tag)
        if command is not None:
            command.SetAbortFlag(1)

    def _tagFor(self, index):
        return self._tags[index] if index < len(self._tags) else None

    def _onPress(self, iren, _event):
        if not self._shown or self._closed or click_owner.taken():
            return
        if not self._gate.press(bool(iren.GetControlKey())):
            self._otherButton = True
            return
        x, y = iren.GetEventPosition()
        handle = self.pick(x, y)
        if not handle:
            self._otherButton = True
            return
        renderer = self.renderer()
        ray = self._ray(renderer, x, y)
        if ray is None:
            return
        self.beginInteraction(handle)
        self._drag.update(self._startGesture(handle, ray))
        window = iren.GetRenderWindow()
        if window is not None:
            window.SetDesiredUpdateRate(iren.GetDesiredUpdateRate())
        self._label.SetVisibility(True)
        self._placeLabel()
        self._applyHighlight()
        self._abort(iren, self._tagFor(0))
        self._render()

    def _startGesture(self, handle, ray):
        o, n = self._origin, self._normal
        near, far = ray
        if handle in ('arrow', 'sheet', 'centre'):
            direction = axis_direction(self._dragAxis, n)
            if direction is None and handle != 'centre':
                direction = n
            if direction is not None:
                return {'direction': direction,
                        'travel0': pointer_travel(o, direction, near, far)}
            return {'hit0': ray_plane(near, far, o, n)}
        if handle == 'ball':
            return {'radius': TILT_PX * self._wpp}
        axis = plane_frame(n)[0 if handle == 'ring_u' else 1]
        hit = ray_plane(near, far, o, axis)
        return {'axis': axis, 'r0': _sub(hit, o) if hit is not None else None}

    def _onMove(self, iren, _event):
        if not self._shown or self._closed:
            return
        x, y = iren.GetEventPosition()
        if self._drag is None:
            if not self._otherButton:
                self._setHover(None if click_owner.taken() else self.pick(x, y))
            return
        renderer = self.renderer()
        ray = self._ray(renderer, x, y) if renderer is not None else None
        if ray is not None:
            origin, normal = self._gesture(ray, bool(iren.GetShiftKey()))
            if origin is not None:
                self._origin = tuple(origin)
            if normal is not None:
                self._normal = normal
            self._update()
            self._placeLabel()
            self.planeMoved.emit(tuple(self._origin), tuple(self._normal))
            self._render()
        self._abort(iren, self._tagFor(1))

    def _gesture(self, ray, snap):
        """(origin or None, normal or None) for the pointer ray of this move."""
        g = self._drag
        handle = g['handle']
        near, far = ray
        o0, n0 = g['origin'], g['normal']
        if handle in ('arrow', 'sheet', 'centre'):
            direction = g.get('direction')
            if direction is not None:
                travel = pointer_travel(o0, direction, near, far)
                if travel is None or g.get('travel0') is None:
                    return None, None
                return constrained_origin(o0, direction, travel, g['travel0']), None
            hit = ray_plane(near, far, o0, n0)
            if hit is None or g.get('hit0') is None:
                return None, None
            return _add(o0, _sub(hit, g['hit0'])), None
        if handle == 'ball':
            tip = _add(o0, _mul(self._normal, g['radius']))
            point = ray_sphere(near, far, o0, g['radius'], prefer=tip)
            try:
                normal = unit(_sub(point, o0))
            except ValueError:
                return None, None
            if snap:
                normal = snap_direction(normal)
            self._angle = angle_between(n0, normal)
            return None, normal
        axis, r0 = g['axis'], g.get('r0')
        hit = ray_plane(near, far, o0, axis)
        if hit is None or r0 is None or _length(r0) == 0:
            return None, None
        angle = signed_angle(r0, _sub(hit, o0), axis)
        if snap:
            angle = snap_angle(angle, self._snapStep)
        self._angle = angle
        return None, unit(rotate(n0, axis, angle))

    def _onRelease(self, iren, _event):
        self._otherButton = False
        if self._drag is None:
            self._gate.release(False)
            return
        self.endInteraction()
        self._abort(iren, self._tagFor(2))

    def _onOtherPress(self, iren, _event):
        self._otherButton = True

    def _onOtherRelease(self, iren, _event):
        self._otherButton = False

    def _onRightPress(self, iren, _event):
        if not self._shown or self._closed or self._drag is not None:
            self._otherButton = True
            return
        x, y = iren.GetEventPosition()
        if not self.pick(x, y) or not self._gate.accepts():
            self._otherButton = True
            return
        self._abort(iren, self._tagFor(3))
        self._showMenu()

    def menuActions(self):
        """(label, callable) for the handle's right-click menu."""
        actions = [(self.tr('Normal along X'), lambda: self.alignTo('x')),
                   (self.tr('Normal along Y'), lambda: self.alignTo('y')),
                   (self.tr('Normal along Z'), lambda: self.alignTo('z')),
                   (self.tr('Flip normal'), self.flip),
                   (self.tr('Centre on model'), self.centreOnModel)]
        for step in SNAP_STEPS:
            actions.append((self.tr('Snap step {0}°').format(int(step)),
                            lambda s=step: self.setSnapStep(s)))
        return actions

    def _showMenu(self):
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu
        menu = QMenu()
        for index, (label, slot) in enumerate(self.menuActions()):
            if index == 5:
                menu.addSeparator()
            action = menu.addAction(label)
            if label.startswith(self.tr('Snap step')):
                action.setCheckable(True)
                action.setChecked(label == self.tr('Snap step {0}°').format(int(self._snapStep)))
            action.triggered.connect(slot)
        self._menu = menu
        menu.popup(QCursor.pos())


__all__ = ['PlaneManipulator', 'LockGate', 'axis_direction', 'pointer_travel',
           'constrained_origin', 'project_onto_axis', 'sheet_polygon',
           'plane_box_polygon', 'world_per_pixel', 'snap_angle', 'snap_direction',
           'rotate', 'plane_frame', 'readout_text', 'clamp_opacity', 'DRAG_AXES']

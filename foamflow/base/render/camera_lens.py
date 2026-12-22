#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One place for the lens and the projection of a 3D view's camera (R11.26; no Qt).

Three rules, for every camera in FoamFlow:

* **Fitting moves the camera, never the lens.** ``vtkCamera.Zoom`` changes the view angle of a perspective camera, so
  each fit left another lens behind and the next one started from it.
* **The sideways lens angle is limited.** The view angle is the up-and-down one. On a 21:9 screen the sideways angle
  grows with the width and objects near the edge are drawn stretched (18 % at 21:9, 38 % at 32:9, 11 % at 16:9).
  On a view wider than 16:9 the lens is narrowed to the sideways angle it has at 16:9 and the camera moves back by the
  same amount, so the model keeps its size. ``userAngle`` stays the angle the user set.
* **A straight view (±X ±Y ±Z) is flat.** In perspective the near end of a long domain is larger than the far end, so
  a top view shows the inner side walls. The user's own projection comes back when the view is turned.

What is remembered per camera lives on the camera object itself (VTK keeps a Python attribute as long as the camera).
"""
from __future__ import annotations

import math

WIDE_ASPECT = 16.0 / 9.0
DEFAULT_ANGLE = 30.0
_EPS = 1e-6


def _halfTan(angle: float) -> float:
    return math.tan(math.radians(angle) / 2.0)


def _direction(camera) -> tuple:
    return tuple(camera.GetDirectionOfProjection())


def _moveAlongView(camera, factor: float) -> None:
    """Scale the distance to the focal point."""
    focal, position = camera.GetFocalPoint(), camera.GetPosition()
    camera.SetPosition(*(f + (p - f) * factor for f, p in zip(focal, position)))


# ------------------------------------------------------------------ the lens
def wideLensAngle(angle: float, aspect: float) -> float:
    """The view angle to draw with, for the angle the user set and a view ``aspect`` times wider than high."""
    if aspect <= WIDE_ASPECT:
        return float(angle)
    return 2.0 * math.degrees(math.atan(_halfTan(angle) * WIDE_ASPECT / aspect))


def userAngle(camera) -> float:
    """The view angle the user set, also while a wide view draws with a narrower one."""
    kept = getattr(camera, '_ffLens', None)
    if kept is not None and abs(kept[1] - camera.GetViewAngle()) < _EPS:
        return kept[0]
    return camera.GetViewAngle()


def setUserAngle(camera, angle: float) -> None:
    """Set the lens without moving the camera (a wide view narrows it again before it draws)."""
    releaseWideLens(camera)
    camera._ffLens = None
    camera.SetViewAngle(float(angle))


def releaseWideLens(camera) -> None:
    """Back to the user's own lens and the camera place that goes with it."""
    angle = userAngle(camera)
    current = camera.GetViewAngle()
    if abs(angle - current) < _EPS:
        return
    if not camera.GetParallelProjection():
        _moveAlongView(camera, _halfTan(current) / _halfTan(angle))
    camera.SetViewAngle(angle)
    camera._ffLens = None


def userPosition(camera) -> tuple:
    """Where the camera would stand with the user's own lens: what is saved and reported."""
    angle, current = userAngle(camera), camera.GetViewAngle()
    if camera.GetParallelProjection() or abs(angle - current) < _EPS:
        return tuple(camera.GetPosition())
    factor = _halfTan(current) / _halfTan(angle)
    return tuple(f + (p - f) * factor for f, p in zip(camera.GetFocalPoint(), camera.GetPosition()))


def place(camera) -> tuple:
    """Where the camera stands and how large it draws, the same for every width of the view."""
    size = camera.GetParallelScale() if camera.GetParallelProjection() else userAngle(camera)
    return (*userPosition(camera), *camera.GetFocalPoint(), *camera.GetViewUp(), size)


def samePlace(a, b) -> bool:
    reach = max(1e-12, math.dist(a[:3], a[3:6]))
    return (math.dist(a[:6], b[:6]) < 1e-5 * reach and math.dist(a[6:9], b[6:9]) < 1e-5
            and abs(a[9] - b[9]) < 1e-5 * max(abs(a[9]), 1e-12))


def applyWideLens(camera, width: float, height: float) -> bool:
    """Draw with the lens a view of this size needs. True when the camera changed."""
    if width <= 0 or height <= 0 or camera.GetParallelProjection():
        return False
    angle, current = userAngle(camera), camera.GetViewAngle()
    wanted = wideLensAngle(angle, width / float(height))
    if abs(wanted - current) < _EPS:
        return False
    _moveAlongView(camera, _halfTan(current) / _halfTan(wanted))
    camera.SetViewAngle(wanted)
    camera._ffLens = None if abs(wanted - angle) < _EPS else (angle, camera.GetViewAngle())
    return True


# ------------------------------------------------------------ the projection
def setProjection(camera, parallel: bool) -> None:
    """Change the projection; what lies at the focal point keeps its size on screen."""
    parallel = bool(parallel)
    if bool(camera.GetParallelProjection()) == parallel:
        return
    tangent = _halfTan(camera.GetViewAngle())
    if parallel:
        camera.SetParallelScale(camera.GetDistance() * tangent)
    else:
        distance = camera.GetDistance()
        if distance > 0 and camera.GetParallelScale() > 0:
            _moveAlongView(camera, camera.GetParallelScale() / tangent / distance)
    camera.SetParallelProjection(1 if parallel else 0)


def userParallel(camera) -> bool:
    """The projection the user chose, also while a straight view is drawn flat."""
    kept = getattr(camera, '_ffStraight', None)
    return bool(camera.GetParallelProjection()) if kept is None else kept[0]


def chooseProjection(camera, parallel: bool) -> None:
    """The user's own choice; it also ends the flat drawing of a straight view."""
    camera._ffStraight = None
    setProjection(camera, parallel)


def enterStraightView(camera) -> None:
    """The camera now looks along an axis: draw flat until it is turned."""
    camera._ffStraight = (userParallel(camera), _direction(camera))
    setProjection(camera, True)


def leaveStraightView(camera) -> bool:
    """Back to the user's projection (Isometric, free turning). True when the projection changed."""
    kept = getattr(camera, '_ffStraight', None)
    camera._ffStraight = None
    if kept is None or kept[0]:
        return False
    setProjection(camera, False)
    return True


def turnedAway(camera) -> bool:
    kept = getattr(camera, '_ffStraight', None)
    return kept is not None and sum(a * b for a, b in zip(kept[1], _direction(camera))) < 1.0 - 1e-7


def keepProjectionAfterMove(camera) -> None:
    """The camera was placed exactly (saved view, API): the user's projection, without moving it again."""
    if turnedAway(camera):
        parallel = userParallel(camera)
        camera._ffStraight = None
        camera.SetParallelProjection(1 if parallel else 0)


def isAxisDirection(direction) -> bool:
    size = math.sqrt(sum(c * c for c in direction))
    return size > 0 and max(abs(c) for c in direction) / size > 1.0 - 1e-7


# ----------------------------------------------------------------- each frame
def beforeFrame(renderer) -> None:
    """Called at the start of each frame: a resize, a turn and a lens set directly are all seen here."""
    camera = renderer.GetActiveCamera()
    if _isCaptureCopy(renderer, camera):
        return
    changed = leaveStraightView(camera) if turnedAway(camera) else False
    width, height = renderer.GetSize()
    if applyWideLens(camera, width, height) or changed:
        renderer.ResetCameraClippingRange()
    renderer._ffCamera = camera


def _isCaptureCopy(renderer, camera) -> bool:
    """``vtkWindowToImageFilter`` (thumbnails, pictures, film frames) draws with copies of the camera. A copy has the
    narrowed lens (or a tile of it) but not our note of it, and it SHARES its view matrix with the real camera:
    narrowing the copy again moved the picture and left the real view drawn 7 % too small until the next turn
    (RG-159). A copy stands exactly where the real camera stands."""
    real = getattr(renderer, '_ffCamera', None)
    return (real is not None and real is not camera and getattr(camera, '_ffLens', None) is None
            and camera.GetPosition() == real.GetPosition() and camera.GetFocalPoint() == real.GetFocalPoint())


# ------------------------------------------------------------------------ fit
def fitBounds(renderer, bounds, fx: float, fy: float) -> bool:
    """Move the camera so ``bounds`` fill ``fx`` of the view's width or ``fy`` of its height. The lens is kept."""
    if bounds is None or bounds[0] > bounds[1] or fx <= 0 or fy <= 0:
        return False
    width, height = renderer.GetSize()
    if width <= 0 or height <= 0:
        return False
    camera = renderer.GetActiveCamera()
    toward = tuple(-c for c in _direction(camera))
    camera.OrthogonalizeViewUp()
    up = camera.GetViewUp()
    right = (up[1] * toward[2] - up[2] * toward[1], up[2] * toward[0] - up[0] * toward[2],
             up[0] * toward[1] - up[1] * toward[0])
    centre = tuple((bounds[2 * i] + bounds[2 * i + 1]) / 2.0 for i in range(3))
    diagonal = math.sqrt(sum((bounds[2 * i + 1] - bounds[2 * i]) ** 2 for i in range(3)))
    if diagonal <= 0:
        return False
    aspect = width / float(height)
    tangent = _halfTan(wideLensAngle(userAngle(camera), aspect))
    distance = scale = 0.0
    for corner in range(8):
        rel = [bounds[2 * i + ((corner >> i) & 1)] - centre[i] for i in range(3)]
        x, y, z = (abs(sum(a * b for a, b in zip(rel, right))), abs(sum(a * b for a, b in zip(rel, up))),
                   sum(a * b for a, b in zip(rel, toward)))
        scale = max(scale, x / (aspect * fx), y / fy)
        distance = max(distance, z + max(x / (aspect * fx), y / fy) / tangent)
    if scale <= 0:
        return False
    releaseWideLens(camera)
    if camera.GetParallelProjection():
        distance = max(diagonal * 2.0, scale / tangent)
        camera.SetParallelScale(scale)
    camera.SetFocalPoint(*centre)
    camera.SetPosition(*(c + t * distance for c, t in zip(centre, toward)))
    if not camera.GetParallelProjection():
        angle, wanted = camera.GetViewAngle(), wideLensAngle(camera.GetViewAngle(), aspect)
        if abs(wanted - angle) > _EPS:          # placed for the narrow lens, so set it with the place
            camera.SetViewAngle(wanted)
            camera._ffLens = (angle, camera.GetViewAngle())
    renderer.ResetCameraClippingRange()
    return True

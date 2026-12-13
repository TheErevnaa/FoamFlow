#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Scene layers of the viewport tools (P4 vpa).

  - MeasurementLayer   VIEW-25 distance / angle lines and labels
  - HighlightLayer     VIEW-13 / VIEW-14 picked cell, node or selection
  - CursorReadout      VIEW-24 always-on x y z under the pointer
  - stereo modes       VIEW-21 VTK anaglyph / split / interlaced / crystal-eyes
  - ViewCube           VIEW-30 vtkCameraOrientationWidget
"""
from __future__ import annotations

import json
import logging

from PySide6.QtCore import QEvent, QObject
from vtkmodules.vtkCommonCore import vtkCommand, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkRenderingCore import (vtkActor, vtkBillboardTextActor3D,
                                         vtkDataSetMapper, vtkPolyDataMapper,
                                         vtkWorldPointPicker)

from foamflow.view.results.graphics import viewport_framing
from foamflow.view.results.graphics import viewport_geometry as geo

logger = logging.getLogger(__name__)

MEASURE_KEY = 'measure.items'
STEREO_KEY = 'views.stereo'
VIEW_CUBE_KEY = 'views.viewCube'
VIEW_ANGLE_KEY = 'views.viewAngle'


# ---------------------------------------------------------------------------
# VIEW-25 measurements
# ---------------------------------------------------------------------------
def _polylineActor(points, color, width=2.0, pointSize=9.0):
    pts = vtkPoints()
    for p in points:
        pts.InsertNextPoint(*p)
    lines = vtkCellArray()
    if len(points) >= 2:
        lines.InsertNextCell(len(points))
        for i in range(len(points)):
            lines.InsertCellPoint(i)
    verts = vtkCellArray()
    for i in range(len(points)):
        verts.InsertNextCell(1)
        verts.InsertCellPoint(i)
    poly = vtkPolyData()
    poly.SetPoints(pts)
    poly.SetLines(lines)
    poly.SetVerts(verts)
    mapper = vtkPolyDataMapper()
    mapper.SetInputData(poly)
    mapper.ScalarVisibilityOff()
    actor = vtkActor()
    actor.SetMapper(mapper)
    prop = actor.GetProperty()
    prop.SetColor(*color)
    prop.SetLineWidth(width)
    prop.SetPointSize(pointSize)
    prop.RenderPointsAsSpheresOff()  # VTK 9.5.2 draws nothing for sphere points on the AMD driver (see lagrangian.py, 7bb76af8)
    prop.LightingOff()
    actor.PickableOff()
    return actor


def _label(text, position, color):
    label = vtkBillboardTextActor3D()
    label.SetInput(text)
    label.SetPosition(*position)
    tp = label.GetTextProperty()
    tp.SetFontSize(15)
    tp.SetColor(*color)
    tp.SetBackgroundColor(0.08, 0.09, 0.12)
    tp.SetBackgroundOpacity(0.75)
    tp.SetJustificationToCentered()
    tp.SetVerticalJustificationToBottom()
    label.PickableOff()
    return label


class MeasurementLayer:
    """Finished measurements (kind 'distance' / 'angle') and the one in progress."""
    COLOR = (1.0, 0.85, 0.15)

    def __init__(self, renderer):
        self._renderer = renderer
        self._items = []          # [{'kind', 'points', 'actors'}]
        self._pending = []        # points of the measurement being clicked
        self._pendingKind = None
        self._pendingActor = None

    # -- data --------------------------------------------------------------
    def items(self) -> list:
        return [{'kind': i['kind'], 'points': [list(p) for p in i['points']]} for i in self._items]

    def values(self) -> list:
        """[(kind, value, text)] of the finished measurements."""
        out = []
        for item in self._items:
            pts = item['points']
            if item['kind'] == 'angle':
                out.append(('angle', geo.angleDegrees(*pts), geo.measurementText('angle', pts)))
            else:
                out.append(('distance', geo.distance(*pts), geo.measurementText('distance', pts)))
        return out

    def toJson(self) -> str:
        return json.dumps(self.items())

    def loadJson(self, text) -> int:
        self.clear()
        try:
            items = json.loads(text or '[]')
        except (TypeError, ValueError):
            return 0
        for item in items if isinstance(items, list) else []:
            try:
                kind = item['kind']
                points = [tuple(float(c) for c in p) for p in item['points']]
            except (KeyError, TypeError, ValueError):
                continue
            if (kind, len(points)) in (('distance', 2), ('angle', 3)):
                self._add(kind, points)
        return len(self._items)

    # -- clicking ----------------------------------------------------------
    def begin(self, kind):
        self.cancelPending()
        self._pendingKind = 'angle' if kind == 'angle' else 'distance'

    def pendingKind(self):
        return self._pendingKind

    def pendingPoints(self):
        return list(self._pending)

    def addPoint(self, point):
        """Add a clicked world point; returns the finished item's text, or ''."""
        if self._pendingKind is None:
            return ''
        self._pending.append(tuple(float(c) for c in point))
        need = 3 if self._pendingKind == 'angle' else 2
        if len(self._pending) < need:
            self._drawPending()
            return ''
        points, self._pending = self._pending, []
        self._dropPendingActor()
        self._add(self._pendingKind, points)
        return geo.measurementText(self._pendingKind, points)

    def _drawPending(self):
        self._dropPendingActor()
        self._pendingActor = _polylineActor(self._pending, (1.0, 1.0, 1.0), 1.0)
        self._renderer.AddActor(self._pendingActor)

    def _dropPendingActor(self):
        if self._pendingActor is not None:
            self._renderer.RemoveActor(self._pendingActor)
            self._pendingActor = None

    def cancelPending(self):
        self._pending = []
        self._dropPendingActor()

    def end(self):
        self.cancelPending()
        self._pendingKind = None

    def _add(self, kind, points):
        line = _polylineActor(points, self.COLOR)
        if kind == 'angle':
            anchor = points[1]
        else:
            anchor = tuple((a + b) / 2 for a, b in zip(*points))
        text = geo.measurementText(kind, points)
        if kind == 'distance':
            text = text.split('  ')[0]
        label = _label(text, anchor, self.COLOR)
        self._renderer.AddActor(line)
        self._renderer.AddActor(label)
        self._items.append({'kind': kind, 'points': points, 'actors': (line, label)})

    def clear(self):
        self.end()
        for item in self._items:
            for actor in item['actors']:
                self._renderer.RemoveActor(actor)
        self._items = []

    def actors(self):
        return [a for item in self._items for a in item['actors']]


# ---------------------------------------------------------------------------
# VIEW-13 / VIEW-14 highlight
# ---------------------------------------------------------------------------
class HighlightLayer:
    """Draws one highlighted dataset (cells) or one node over the scene."""
    COLOR = (1.0, 0.2, 0.25)

    def __init__(self, renderer):
        self._renderer = renderer
        self._actors = []

    def clear(self):
        for actor in self._actors:
            self._renderer.RemoveActor(actor)
        self._actors = []

    def showCells(self, dataset):
        self.clear()
        if dataset is None or dataset.GetNumberOfCells() == 0:
            return None
        mapper = vtkDataSetMapper()
        mapper.SetInputData(dataset)
        mapper.ScalarVisibilityOff()
        surface = vtkActor()
        surface.SetMapper(mapper)
        prop = surface.GetProperty()
        prop.SetColor(*self.COLOR)
        prop.SetOpacity(0.55)
        prop.EdgeVisibilityOn()
        prop.SetEdgeColor(1.0, 0.9, 0.9)
        prop.SetLineWidth(2.0)
        surface.PickableOff()
        self._renderer.AddActor(surface)
        self._actors = [surface]
        return surface

    def showPoint(self, position):
        self.clear()
        actor = _polylineActor([position], self.COLOR, pointSize=16.0)
        self._renderer.AddActor(actor)
        self._actors = [actor]
        return actor

    def actors(self):
        return list(self._actors)


# ---------------------------------------------------------------------------
# VIEW-24 cursor readout
# ---------------------------------------------------------------------------
CURSOR_SETTINGS_KEY = 'results/cursorReadout'


def cursorReadoutEnabled() -> bool:
    from PySide6.QtCore import QSettings
    value = QSettings('FOAMFlow', 'FOAMFlow').value(CURSOR_SETTINGS_KEY, True)
    return value not in (False, 'false', '0', 0)


def setCursorReadoutEnabled(on: bool) -> None:
    from PySide6.QtCore import QSettings
    QSettings('FOAMFlow', 'FOAMFlow').setValue(CURSOR_SETTINGS_KEY, bool(on))


def worldUnderCursor(renderer, x, y):
    """World point of the rendered surface at display (x, y), or None over
    the background (z-buffer at the far plane)."""
    try:
        z = renderer.GetZ(int(x), int(y))
    except Exception:
        return None
    if z >= 0.999999:
        return None
    picker = vtkWorldPointPicker()
    picker.Pick(int(x), int(y), 0, renderer)
    return tuple(picker.GetPickPosition())


class _ResizeFollower(QObject):
    def __init__(self, widget, callback):
        super().__init__(widget)
        self._callback = callback
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self._callback()
        return False


class CursorReadout:
    """A corner label tracking the world x y z under the pointer, whatever
    tool or interactor style is active (it observes the interactor)."""
    def __init__(self, interactor, renderer, parent=None):
        self._iren = interactor
        self._renderer = renderer
        self._enabled = False
        self._observers = []
        self._text = ''
        self._label = None
        if parent is not None:
            self._label = self._makeLabel(parent)
            self._follow = _ResizeFollower(parent, self._place)
            viewport_framing.addClearListener(self._place)
            self._label.destroyed.connect(
                lambda *_: viewport_framing.removeClearListener(self._place))

    def label(self):
        return self._label

    def text(self) -> str:
        return self._text

    def enabled(self) -> bool:
        return self._enabled

    def setEnabled(self, on: bool):
        on = bool(on)
        if on == self._enabled:
            return
        self._enabled = on
        if on:
            self._observers = [
                self._iren.AddObserver(vtkCommand.MouseMoveEvent, self._moved, -1.0),
                self._iren.AddObserver(vtkCommand.LeaveEvent, self._left, -1.0)]
            self._setText(self._idleText())
        else:
            for tag in self._observers:
                self._iren.RemoveObserver(tag)
            self._observers = []
            self._setText('')

    @staticmethod
    def _idleText():
        return 'x —  y —  z —'

    def update(self, x, y) -> str:
        point = worldUnderCursor(self._renderer, x, y)
        if point is None:
            text = self._idleText()
        else:
            text = 'x %.5g  y %.5g  z %.5g' % point
        self._setText(text)
        return text

    def _moved(self, obj, event):
        x, y = self._iren.GetEventPosition()
        renderer = self._iren.FindPokedRenderer(x, y) or self._renderer
        self._renderer, previous = renderer, self._renderer
        try:
            self.update(x, y)
        finally:
            self._renderer = previous

    def _left(self, obj, event):
        self._setText(self._idleText())

    def _setText(self, text):
        self._text = text
        label = self._label
        if label is None:
            return
        if not text:
            label.hide()
            return
        label.setText(text)
        label.adjustSize()
        self._place()
        label.raise_()
        label.show()

    def _place(self):
        """Bottom right of the free area, clear of the panels and the Output chip;
        bottom left without a shell."""
        label = self._label
        parent = label.parentWidget() if label is not None else None
        if parent is None:
            return
        x, bottom = 8, parent.height()
        clear = viewport_framing.clearInViewport()
        if clear is not None:
            x = clear.x + clear.w - label.width() - 8
            bottom = min(bottom, clear.y + clear.h)
        label.move(x, max(0, bottom - label.height() - 8))

    @staticmethod
    def _makeLabel(parent):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        from foamflow.view.results.graphics.interactor_styles import _chromeColor
        label = QLabel(parent)
        label.setObjectName('results.cursorReadout')
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        label.setStyleSheet(
            'QLabel#results\\.cursorReadout{padding:2px 7px;border-radius:5px;'
            'font-family:Consolas,monospace;font-size:10px;'
            'background:%s;border:1px solid %s;color:%s;}' % (
                _chromeColor('bg.elevated', 'palette(window)'),
                _chromeColor('border', 'palette(mid)'),
                _chromeColor('text.secondary', 'palette(window-text)')))
        label.hide()
        return label


# ---------------------------------------------------------------------------
# VIEW-21 stereo
# ---------------------------------------------------------------------------
STEREO_MODES = (
    ('off', 'Off'),
    ('anaglyph', 'Anaglyph (red / cyan glasses)'),
    ('redblue', 'Red / blue'),
    ('sidebyside', 'Side by side'),
    ('interlaced', 'Interlaced (passive 3D monitor)'),
    ('checkerboard', 'Checkerboard (DLP 3D)'),
    ('crystaleyes', 'Crystal-eyes (quad-buffer, active shutter)'),
)
_STEREO_SETTERS = {
    'anaglyph': 'SetStereoTypeToAnaglyph',
    'redblue': 'SetStereoTypeToRedBlue',
    'sidebyside': 'SetStereoTypeToSplitViewportHorizontal',
    'interlaced': 'SetStereoTypeToInterlaced',
    'checkerboard': 'SetStereoTypeToCheckerboard',
    'crystaleyes': 'SetStereoTypeToCrystalEyes',
}


class StereoUnavailable(RuntimeError):
    pass


def applyStereo(renderWindow, mode: str) -> str:
    """Switch the window's stereo rendering; returns the mode now active.

    Crystal-eyes needs a quad-buffered (stereo-capable) OpenGL window, which
    must be requested before the window is created; a window without it
    raises StereoUnavailable instead of showing mono under a stereo label."""
    mode = mode if mode in _STEREO_SETTERS else 'off'
    if mode == 'off':
        renderWindow.StereoRenderOff()
        return 'off'
    if mode == 'crystaleyes' and not renderWindow.GetStereoCapableWindow():
        raise StereoUnavailable(
            'This OpenGL window has no quad-buffer stereo; crystal-eyes needs a '
            'stereo-capable graphics card and driver.')
    getattr(renderWindow, _STEREO_SETTERS[mode])()
    renderWindow.StereoRenderOn()
    renderWindow.StereoUpdate()
    return mode


def currentStereo(renderWindow) -> str:
    if not renderWindow.GetStereoRender():
        return 'off'
    import vtkmodules.vtkRenderingCore as rc
    table = {
        rc.VTK_STEREO_ANAGLYPH: 'anaglyph',
        rc.VTK_STEREO_RED_BLUE: 'redblue',
        rc.VTK_STEREO_SPLITVIEWPORT_HORIZONTAL: 'sidebyside',
        rc.VTK_STEREO_INTERLACED: 'interlaced',
        rc.VTK_STEREO_CHECKERBOARD: 'checkerboard',
        rc.VTK_STEREO_CRYSTAL_EYES: 'crystaleyes',
    }
    return table.get(renderWindow.GetStereoType(), 'off')


# ---------------------------------------------------------------------------
# VIEW-30 view cube
# ---------------------------------------------------------------------------
class ViewCube:
    """Clickable orientation widget in a corner: click an axis handle to look
    along it, drag it to rotate the camera."""
    def __init__(self, renderer, interactor):
        self._renderer = renderer
        self._iren = interactor
        self._widget = None

    def widget(self):
        return self._widget

    def shown(self) -> bool:
        return self._widget is not None and bool(self._widget.GetEnabled())

    def setShown(self, on: bool):
        if on and self._widget is None:
            from vtkmodules.vtkInteractionWidgets import vtkCameraOrientationWidget
            widget = vtkCameraOrientationWidget()
            widget.SetParentRenderer(self._renderer)
            widget.SetInteractor(self._iren)
            widget.SetAnimate(True)
            widget.SetAnimatorTotalFrames(12)
            rep = widget.GetRepresentation()
            try:
                rep.AnchorToUpperRight()
                rep.SetSize(110, 110)
            except Exception:
                logger.debug('view cube representation options unavailable', exc_info=True)
            self._widget = widget
        if self._widget is None:
            return
        if on:
            self._widget.On()
        else:
            self._widget.Off()

    def dispose(self):
        if self._widget is not None:
            self._widget.Off()
            self._widget.SetInteractor(None)
            self._widget = None

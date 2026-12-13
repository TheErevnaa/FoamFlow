#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Interactor styles of the viewport tools (P4 vpa): zoom to box, distance /
angle measurement and rectangle / polygon cell selection.

Each style is a trackball camera (middle / right / wheel keep moving the
camera) that routes Esc to ``onEscape`` (``interactor_styles._ToolStyle``).
VTK runs a style's default handler only while no observer is registered for
that event, so every observed event calls the default by hand.
"""
from __future__ import annotations

from vtkmodules.vtkCommonCore import vtkCommand, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkRenderingCore import vtkActor2D, vtkCoordinate, vtkPolyDataMapper2D

from foamflow.view.results.graphics.interactor_styles import _ToolStyle

CLICK_SLOP = 3     # pixels a press may move and still be a click


class RubberBand:
    """A 2D outline in display coordinates drawn over the scene."""
    def __init__(self, renderer, color=(1.0, 0.85, 0.2)):
        self._renderer = renderer
        self._points = vtkPoints()
        self._lines = vtkCellArray()
        self._poly = vtkPolyData()
        self._poly.SetPoints(self._points)
        self._poly.SetLines(self._lines)
        coordinate = vtkCoordinate()
        coordinate.SetCoordinateSystemToDisplay()
        mapper = vtkPolyDataMapper2D()
        mapper.SetInputData(self._poly)
        mapper.SetTransformCoordinate(coordinate)
        self.actor = vtkActor2D()
        self.actor.SetMapper(mapper)
        self.actor.GetProperty().SetColor(*color)
        self.actor.GetProperty().SetLineWidth(1.5)
        self.actor.PickableOff()
        self._shown = False

    def setOutline(self, points, closed=True):
        self._points.Reset()
        self._lines.Reset()
        n = len(points)
        for x, y in points:
            self._points.InsertNextPoint(float(x), float(y), 0.0)
        if n >= 2:
            ids = list(range(n)) + ([0] if closed and n > 2 else [])
            self._lines.InsertNextCell(len(ids))
            for i in ids:
                self._lines.InsertCellPoint(i)
        self._points.Modified()
        self._lines.Modified()
        self._poly.Modified()
        if not self._shown:
            self._renderer.AddViewProp(self.actor)
            self._shown = True

    def hide(self):
        if self._shown:
            self._renderer.RemoveViewProp(self.actor)
            self._shown = False

    @property
    def shown(self):
        return self._shown


def _render(style):
    iren = style.GetInteractor()
    if iren is not None and iren.GetRenderWindow() is not None:
        iren.GetRenderWindow().Render()


class _ClickStyle(_ToolStyle):
    """Left click (press and release within CLICK_SLOP) calls ``_clicked``;
    a left drag rotates the camera as usual."""
    def __init__(self, onEscape=None):
        super().__init__(onEscape)
        self._pressPos = None
        self.AddObserver(vtkCommand.LeftButtonPressEvent, self._press, 10.0)
        self.AddObserver(vtkCommand.LeftButtonReleaseEvent, self._release, 10.0)

    def _press(self, obj, event):
        self._pressPos = tuple(self.GetInteractor().GetEventPosition())
        self.OnLeftButtonDown()

    def _release(self, obj, event):
        pos = tuple(self.GetInteractor().GetEventPosition())
        self.OnLeftButtonUp()
        start, self._pressPos = self._pressPos, None
        if start is not None and abs(pos[0] - start[0]) <= CLICK_SLOP \
                and abs(pos[1] - start[1]) <= CLICK_SLOP:
            self._clicked(*pos)

    def _clicked(self, x, y):
        pass


class ZoomBoxStyle(_ToolStyle):
    """VIEW-02: left-drag a box; on release the view zooms to it."""
    def __init__(self, renderer, onBox=None, onEscape=None):
        super().__init__(onEscape)
        self._onBox = onBox
        self._band = RubberBand(renderer)
        self._start = None
        self.AddObserver(vtkCommand.LeftButtonPressEvent, self._press, 10.0)
        self.AddObserver(vtkCommand.LeftButtonReleaseEvent, self._release, 10.0)
        self.AddObserver(vtkCommand.MouseMoveEvent, self._move, 10.0)

    def _press(self, obj, event):
        self._start = tuple(self.GetInteractor().GetEventPosition())

    def _move(self, obj, event):
        if self._start is None:
            self.OnMouseMove()
            return
        x, y = self.GetInteractor().GetEventPosition()
        x0, y0 = self._start
        self._band.setOutline([(x0, y0), (x, y0), (x, y), (x0, y)])
        _render(self)

    def _release(self, obj, event):
        start, self._start = self._start, None
        self._band.hide()
        if start is None:
            return
        x, y = self.GetInteractor().GetEventPosition()
        if self._onBox is not None:
            self._onBox(start[0], start[1], x, y)

    def cleanup(self):
        self._band.hide()


class MeasureStyle(_ClickStyle):
    """VIEW-25: each left click on the model adds a point (``onClick(x, y)``)."""
    def __init__(self, onClick=None, onEscape=None):
        super().__init__(onEscape)
        self._onClick = onClick

    def _clicked(self, x, y):
        if self._onClick is not None:
            self._onClick(x, y)

    def cleanup(self):
        pass


class AreaSelectStyle(_ToolStyle):
    """VIEW-14: 'rect' -- left-drag a rectangle; 'polygon' -- left clicks add
    corners, a double click, right click or Enter closes it, Backspace drops
    the last corner.  ``onPolygon([(x, y), ...])`` gets the display outline."""
    def __init__(self, renderer, shape='rect', onPolygon=None, onEscape=None):
        super().__init__(onEscape)
        self.shape = 'polygon' if shape == 'polygon' else 'rect'
        self._onPolygon = onPolygon
        self._band = RubberBand(renderer, color=(0.2, 0.9, 1.0))
        self._start = None
        self._corners = []
        self.AddObserver(vtkCommand.LeftButtonPressEvent, self._press, 10.0)
        self.AddObserver(vtkCommand.LeftButtonReleaseEvent, self._release, 10.0)
        self.AddObserver(vtkCommand.MouseMoveEvent, self._move, 10.0)
        self.AddObserver(vtkCommand.LeftButtonDoubleClickEvent, self._close, 10.0)
        self.AddObserver(vtkCommand.RightButtonPressEvent, self._rightPress, 10.0)

    def corners(self):
        return list(self._corners)

    def _pos(self):
        return tuple(self.GetInteractor().GetEventPosition())

    def _press(self, obj, event):
        if self.shape == 'rect':
            self._start = self._pos()
        else:
            self.addCorner(*self._pos())

    def addCorner(self, x, y):
        if self._corners and self._corners[-1] == (x, y):
            return
        self._corners.append((x, y))
        self._band.setOutline(self._corners, closed=False)
        _render(self)

    def _move(self, obj, event):
        x, y = self._pos()
        if self.shape == 'rect':
            if self._start is None:
                self.OnMouseMove()
                return
            x0, y0 = self._start
            self._band.setOutline([(x0, y0), (x, y0), (x, y), (x0, y)])
        else:
            if not self._corners:
                self.OnMouseMove()
                return
            self._band.setOutline(self._corners + [(x, y)], closed=False)
        _render(self)

    def _release(self, obj, event):
        if self.shape != 'rect':
            return
        start, self._start = self._start, None
        self._band.hide()
        if start is None:
            return
        x, y = self._pos()
        if abs(x - start[0]) < 2 or abs(y - start[1]) < 2:
            _render(self)
            return
        self._emit([(start[0], start[1]), (x, start[1]), (x, y), (start[0], y)])

    def _close(self, obj=None, event=None):
        if self.shape == 'polygon':
            self.finishPolygon()

    def _rightPress(self, obj, event):
        if self.shape == 'polygon' and self._corners:
            self.finishPolygon()
            return
        self.OnRightButtonDown()

    def finishPolygon(self):
        corners, self._corners = self._corners, []
        self._band.hide()
        if len(corners) >= 3:
            self._emit(corners)
        else:
            _render(self)

    def _emit(self, polygon):
        if self._onPolygon is not None:
            self._onPolygon(polygon)

    def _keyPress(self, obj, event):
        key = self.GetInteractor().GetKeySym()
        if self.shape == 'polygon' and key in ('Return', 'KP_Enter'):
            self.finishPolygon()
            return
        if self.shape == 'polygon' and key == 'BackSpace' and self._corners:
            self._corners.pop()
            if self._corners:
                self._band.setOutline(self._corners, closed=False)
            else:
                self._band.hide()
            _render(self)
            return
        super()._keyPress(obj, event)

    def cleanup(self):
        self._corners = []
        self._band.hide()

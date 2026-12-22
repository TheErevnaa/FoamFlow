#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The scale bar of the 3D view (R11.26, RG-109).

VTK's own ``vtkLegendScaleActor`` draws its numbers along the edges of the whole view:
behind the settings panel, cut at the border, and with another look at another picture
size.  This bar is one line of a round length with its value, at the bottom of the part
of the view no panel covers, worked out again before every render.  A screenshot or an
export draws the same bar, because it renders the same actors.
"""
from __future__ import annotations

import math

from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkRenderingCore import vtkActor2D, vtkCoordinate, vtkPolyDataMapper2D, vtkTextActor

SHARE = 0.22                # the longest bar, as a part of the free width
LIFT = 0.075                # height of the bar above the bottom of the free area
TICK = 0.010
FONT_SHARE = 0.022          # letter height as a part of the view height: same look at every size


def freeArea() -> tuple:
    """(left, bottom, right, top) no panel covers, as parts of the view. Set by the view layer."""
    return 0.0, 0.0, 1.0, 1.0


def niceLength(longest: float) -> float:
    """The largest 1, 2 or 5 x 10^n that is not above ``longest``."""
    if not math.isfinite(longest) or longest <= 0:
        return 0.0
    base = 10.0 ** math.floor(math.log10(longest))
    return next((m * base for m in (5.0, 2.0, 1.0) if m * base <= longest * (1 + 1e-9)), base)


def lengthText(metres: float) -> str:
    for scale, unit in ((1.0, 'm'), (1e-3, 'mm'), (1e-6, 'µm')):
        if metres >= scale * 0.999:
            return f'{metres / scale:g} {unit}'
    return f'{metres:.3g} m'


def viewWidth(renderer) -> float:
    """The width of the view in metres, at the focal point."""
    camera = renderer.GetActiveCamera()
    aspect = renderer.GetTiledAspectRatio()
    if camera.GetParallelProjection():
        height = 2.0 * camera.GetParallelScale()
    else:
        height = 2.0 * camera.GetDistance() * math.tan(math.radians(camera.GetViewAngle()) / 2.0)
        if camera.GetUseHorizontalViewAngle():
            return height
    return height * aspect


def contrastOf(renderer) -> tuple:
    """Black on a light background, white on a dark one (0..1)."""
    colour = renderer.GetBackground()
    if renderer.GetGradientBackground():
        colour = [0.5 * (a + b) for a, b in zip(colour, renderer.GetBackground2())]
    light = 0.2126 * colour[0] + 0.7152 * colour[1] + 0.0722 * colour[2]
    return (0.0, 0.0, 0.0) if light > 0.45 else (1.0, 1.0, 1.0)


class ScaleRuler:
    def __init__(self, renderer):
        self._renderer = renderer
        self._points = vtkPoints()
        self._points.SetNumberOfPoints(6)
        lines = vtkCellArray()
        for a, b in ((0, 1), (2, 3), (4, 5)):
            lines.InsertNextCell(2)
            lines.InsertCellPoint(a)
            lines.InsertCellPoint(b)
        self._data = vtkPolyData()
        self._data.SetPoints(self._points)
        self._data.SetLines(lines)
        place = vtkCoordinate()
        place.SetCoordinateSystemToNormalizedViewport()
        mapper = vtkPolyDataMapper2D()
        mapper.SetInputData(self._data)
        mapper.SetTransformCoordinate(place)
        self._bar = vtkActor2D()
        self._bar.SetMapper(mapper)
        self._bar.GetProperty().SetLineWidth(2)
        self._label = vtkTextActor()
        self._label.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
        prop = self._label.GetTextProperty()
        prop.SetJustificationToCentered()
        prop.SetVerticalJustificationToBottom()
        for actor in self.actors():
            renderer.AddViewProp(actor)
        self._tag = renderer.AddObserver('StartEvent', lambda *_: self.update())
        self.update()

    def actors(self) -> tuple:
        return self._bar, self._label

    def text(self) -> str:
        return self._label.GetInput() or ''

    def ends(self) -> tuple:
        """x of the two ends and y of the bar, as parts of the view."""
        a, b = self._points.GetPoint(0), self._points.GetPoint(1)
        return a[0], b[0], a[1]

    def SetVisibility(self, on) -> None:
        for actor in self.actors():
            actor.SetVisibility(1 if on else 0)

    def GetVisibility(self) -> int:
        return self._bar.GetVisibility()

    def update(self) -> None:
        if not self._bar.GetVisibility():
            return
        left, bottom, right, _top = freeArea()
        width = viewWidth(self._renderer)
        length = niceLength(width * (right - left) * SHARE)
        if length <= 0:
            return
        part = length / width
        middle, y = 0.5 * (left + right), bottom + LIFT
        x0, x1 = middle - 0.5 * part, middle + 0.5 * part
        for i, (x, yy) in enumerate(((x0, y), (x1, y), (x0, y - TICK), (x0, y + TICK), (x1, y - TICK), (x1, y + TICK))):
            self._points.SetPoint(i, x, yy, 0.0)
        self._points.Modified()
        self._data.Modified()
        self._label.SetInput(lengthText(length))
        self._label.SetPosition(middle, y + TICK)
        window = self._renderer.GetRenderWindow()
        height = window.GetSize()[1] if window is not None else 0
        self._label.GetTextProperty().SetFontSize(max(11, int(round(FONT_SHARE * height))))
        colour = contrastOf(self._renderer)
        self._bar.GetProperty().SetColor(*colour)
        self._label.GetTextProperty().SetColor(*colour)

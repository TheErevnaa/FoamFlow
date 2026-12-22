#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The measured box around the model (the "cube axes" button; R11.26, RG-68).

vtkCubeAxesActor drew in raw red, green and blue, wrote as many numbers as the range asked for whatever the length of
the axis on screen (they overprinted on a short side), scaled them silently ("Axis (x10^-3)", cut by the view) and
named no unit. Here each axis is written on one outer edge of the box: a title with its unit, and round numbers only
as close as there is room for. A number that would touch another one, a title or a legend is left out.
"""
from __future__ import annotations

import math

import numpy as np
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper, vtkTextActor

FONT_SIZE = 12
GAP = 8                 # pixels between the box, the numbers and the title
MAX_NUMBERS = 6


def niceTicks(lo: float, hi: float, most: int) -> list:
    """Round values within [lo, hi], at most ``most`` of them (at least one place on the axis is named)."""
    span = hi - lo
    if span <= 0 or most < 1:
        return []
    exponent = math.floor(math.log10(span / most))
    for power in range(exponent, exponent + 3):
        for base in (1.0, 2.0, 2.5, 5.0):
            step = base * 10.0 ** power
            first, last = math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9)
            if 0 < last - first + 1 <= most:
                return [i * step + 0.0 for i in range(first, last + 1)]
    return [hi]


def numberTexts(values) -> list:
    """The same number of decimals on every number of an axis."""
    if not values:
        return []
    biggest = max(abs(v) for v in values)
    if biggest and not 1e-3 <= biggest < 1e5:
        return ['%.3g' % v for v in values]
    decimals = next((d for d in range(7) if all(abs(round(v, d) - v) <= 1e-9 * max(1.0, biggest) for v in values)), 6)
    return ['%.*f' % (decimals, v) for v in values]


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class BoxAxes:
    """Lines and texts of the box; ``update()`` places them for the camera, before each frame."""

    def __init__(self, renderer, bounds, colour, unit: str = 'm'):
        self._renderer, self._bounds, self._unit = renderer, tuple(bounds), unit
        self._box, self._grid = self._lines(0.9, 1.5), self._lines(0.18, 1.0)
        self._texts: list = []
        self._key = None
        self._colourOf = colour if callable(colour) else (lambda: colour)
        self.setColour(self._colourOf())
        for actor in (self._box, self._grid):
            renderer.AddActor(actor)
        self._tag = renderer.AddObserver('StartEvent', lambda *_: self.update())

    @staticmethod
    def _lines(opacity, width):
        actor = vtkActor()
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(vtkPolyData())
        actor.SetMapper(mapper)
        actor.PickableOff()
        actor.UseBoundsOff()
        actor.GetProperty().LightingOff()
        actor.GetProperty().SetOpacity(opacity)
        actor.GetProperty().SetLineWidth(width)
        return actor

    def setColour(self, colour) -> None:
        self._colour = tuple(colour)
        self._key = None
        for actor in (self._box, self._grid, *self._texts):
            (actor.GetTextProperty() if actor in self._texts else actor.GetProperty()).SetColor(*self._colour)

    def remove(self) -> None:
        self._renderer.RemoveObserver(self._tag)
        for actor in (self._box, self._grid, *self._texts):
            self._renderer.RemoveViewProp(actor)
        self._texts = []

    def texts(self) -> list:
        """[(text, (left, bottom, right, top) in pixels)] of what is written now."""
        return [(a.GetInput(), self._rect(a)) for a in self._texts if a.GetVisibility()]

    # ------------------------------------------------------------- placing
    def _project(self, points):
        width, height = self._renderer.GetSize()
        matrix = self._renderer.GetActiveCamera().GetCompositeProjectionTransformMatrix(width / height, -1, 1)
        m = np.array([[matrix.GetElement(r, c) for c in range(4)] for r in range(4)])
        p = np.c_[np.asarray(points, float), np.ones(len(points))] @ m.T
        w = np.where(np.abs(p[:, 3]) < 1e-12, 1e-12, p[:, 3])
        return np.c_[(p[:, 0] / w + 1) * width / 2, (p[:, 1] / w + 1) * height / 2]

    def _nearSide(self, axis) -> int:
        """1 when the upper face of ``axis`` is turned to the camera, 0 the lower one, -1 neither (both edge-on)."""
        camera = self._renderer.GetActiveCamera()
        if camera.GetParallelProjection():
            toward = -camera.GetDirectionOfProjection()[axis]
            return -1 if abs(toward) < 1e-6 else int(toward > 0)
        position = camera.GetPosition()[axis]
        lo, hi = self._bounds[2 * axis:2 * axis + 2]
        return 1 if position > hi else 0 if position < lo else -1

    def _corner(self, axis, value, sides) -> list:
        point = [self._bounds[2 * i + sides[i]] for i in range(3)]
        point[axis] = value
        return point

    def update(self) -> None:
        camera, size = self._renderer.GetActiveCamera(), self._renderer.GetSize()
        if size[0] <= 0 or size[1] <= 0:
            return
        if self._colourOf() != self._colour:
            self.setColour(self._colourOf())
        bars = self._legends()
        key = (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(), camera.GetViewAngle(),
               camera.GetParallelProjection(), camera.GetParallelScale(), camera.GetWindowCenter(), size, tuple(bars))
        if key == self._key:
            return
        self._key = key
        near = [self._nearSide(i) for i in range(3)]
        box, grid, titles, numbers = [], [], [], []
        ticks = [[] for _ in range(3)]
        centre = self._project([[(self._bounds[2 * i] + self._bounds[2 * i + 1]) / 2 for i in range(3)]])[0]
        for axis in range(3):
            lo, hi = self._bounds[2 * axis:2 * axis + 2]
            b, c = [i for i in range(3) if i != axis]
            edges = []
            for sb in (0, 1):
                for sc in (0, 1):
                    sides = {axis: 0, b: sb, c: sc}
                    ends = [self._corner(axis, lo, sides), self._corner(axis, hi, sides)]
                    box.append(ends)
                    outer = (near[b] == sb) != (near[c] == sc) or -1 in (near[b], near[c])
                    edges.append((ends, outer))
            if hi <= lo:
                continue
            best = None
            for ends, outer in edges:
                if not outer:
                    continue
                p = self._project(ends)
                along = p[1] - p[0]
                length = float(np.hypot(*along))
                if length < 24:
                    continue
                flat = abs(along[0]) >= abs(along[1])
                middle = p.mean(axis=0) - centre
                score = -middle[1] if flat else -middle[0]
                if best is None or score > best[0]:
                    best = (score, p, length, flat, along / length)
            if best is None:
                continue
            _score, p, length, flat, along = best
            out = np.array([along[1], -along[0]])
            if np.dot(out, p.mean(axis=0) - centre) < 0:
                out = -out
            ticks[axis] = niceTicks(lo, hi, min(MAX_NUMBERS, max(1, int(length // (64 if flat else 34)))))
            for value, text in zip(ticks[axis], numberTexts(ticks[axis])):
                numbers.append((text, p[0] + (p[1] - p[0]) * (value - lo) / (hi - lo) + out * GAP, out))
            titles.append((f'{"XYZ"[axis]} ({self._unit})', p, out))
        for axis in range(3):                   # faint lines on the far faces
            for other in (i for i in range(3) if i != axis):
                if near[other] < 0:
                    continue
                far, third = 1 - near[other], 3 - axis - other
                for value in ticks[axis]:
                    grid.append([self._corner(axis, value, {axis: 0, other: far, third: s}) for s in (0, 1)])
        self._setLines(self._box, box)
        self._setLines(self._grid, grid)
        self._write(titles, numbers, bars, size)

    @staticmethod
    def _setLines(actor, segments) -> None:
        points, lines = vtkPoints(), vtkCellArray()
        points.SetDataTypeToDouble()
        for a, b in segments:
            lines.InsertNextCell(2)
            lines.InsertCellPoint(points.InsertNextPoint(a))
            lines.InsertCellPoint(points.InsertNextPoint(b))
        data = vtkPolyData()
        data.SetPoints(points)
        data.SetLines(lines)
        actor.GetMapper().SetInputData(data)

    def _legends(self) -> list:
        out = []
        props = self._renderer.GetViewProps()
        for i in range(props.GetNumberOfItems()):
            prop = props.GetItemAsObject(i)
            if isinstance(prop, vtkScalarBarActor) and prop.GetVisibility():
                x0, y0 = prop.GetPositionCoordinate().GetComputedViewportValue(self._renderer)
                x1, y1 = prop.GetPosition2Coordinate().GetComputedViewportValue(self._renderer)
                out.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
        return out

    def _text(self, index):
        while len(self._texts) <= index:
            actor = vtkTextActor()
            actor.PickableOff()
            actor.UseBoundsOff()
            look = actor.GetTextProperty()
            look.SetFontSize(FONT_SIZE)
            look.SetColor(*self._colour)
            look.SetJustificationToCentered()
            look.SetVerticalJustificationToCentered()
            actor.GetPositionCoordinate().SetCoordinateSystemToViewport()
            self._renderer.AddViewProp(actor)
            self._texts.append(actor)
        return self._texts[index]

    def _rect(self, actor) -> tuple:
        box = [0.0] * 4
        actor.GetBoundingBox(self._renderer, box)
        x, y = actor.GetPosition()
        return x + box[0], y + box[2], x + box[1], y + box[3]

    def _write(self, titles, numbers, bars, size) -> None:
        taken, used, reach = list(bars), 0, {}

        def put(text, at, out, room) -> bool:
            nonlocal used
            actor = self._text(used)
            actor.SetInput(text)
            actor.SetPosition(0, 0)
            x0, y0, x1, y1 = self._rect(actor)
            half = abs(out[0]) * (x1 - x0) / 2 + abs(out[1]) * (y1 - y0) / 2
            at = at + out * (half + room)
            actor.SetPosition(float(at[0]), float(at[1]))
            rect = self._rect(actor)
            inside = rect[0] >= 0 and rect[1] >= 0 and rect[2] <= size[0] and rect[3] <= size[1]
            if not inside or any(_overlap(rect, other) for other in taken):
                return False
            actor.SetVisibility(True)
            taken.append(rect)
            used += 1
            reach[tuple(out)] = max(reach.get(tuple(out), 0.0), 2 * half)
            return True

        for text, at, out in numbers:
            put(text, at, out, 0.0)
        for text, (start, end), out in titles:
            for part in (0.5, 0.3, 0.7, 0.12, 0.88):        # beside a legend when the middle is taken
                if put(text, start + (end - start) * part, out, 2 * GAP + reach.get(tuple(out), 0.0)):
                    break
        for actor in self._texts[used:]:
            actor.SetVisibility(False)

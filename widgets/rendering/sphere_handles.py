#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Drag handles of a sphere: the dot at its centre moves it, the dot on its rim sets the radius.

``vtkSphereWidget2`` has an unseen handle of a fixed size on the screen. It lies over a small sphere and takes the
drag, so nothing moves (RG-194); the radius needs the right button there. This class keeps the calls of that widget
and of its representation, so an owner uses it the same way."""

import math

from vtkmodules.vtkCommonCore import vtkCommand
from vtkmodules.vtkFiltersSources import vtkSphereSource
from vtkmodules.vtkInteractionWidgets import vtkLineRepresentation, vtkLineWidget2
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

_FIRST = 1.0            # before the observers of the owner, who read the sphere


class SphereHandles:
    def __init__(self, bounds, wire=False):
        self._line = vtkLineRepresentation()
        self._line.PlaceWidget(list(bounds))
        self._widget = vtkLineWidget2()
        self._widget.SetRepresentation(self._line)
        self._widget.AddObserver(vtkCommand.InteractionEvent, self._dragged, _FIRST)
        self._centre, self._arm = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)
        self._interactor = self._renderer = None
        self._source = self._actor = None
        if wire:
            self._source = vtkSphereSource()
            self._source.SetThetaResolution(24)
            self._source.SetPhiResolution(12)
            mapper = vtkPolyDataMapper()
            mapper.SetInputConnection(self._source.GetOutputPort())
            self._actor = vtkActor()
            self._actor.SetMapper(mapper)
            self._actor.GetProperty().SetRepresentationToWireframe()
            self._actor.GetProperty().LightingOff()
            self._actor.PickableOff()

    # ------------------------------------------------ the widget's calls
    def SetInteractor(self, interactor):
        self._interactor = interactor
        self._widget.SetInteractor(interactor)

    def SetRepresentation(self, _representation):
        """The representation is this object."""

    def GetRepresentation(self):
        return self

    def AddObserver(self, event, callback):
        return self._widget.AddObserver(event, callback)

    def RemoveObserver(self, tag):
        self._widget.RemoveObserver(tag)

    def InvokeEvent(self, event):
        self._widget.InvokeEvent(event)

    def GetEnabled(self):
        return self._widget.GetEnabled()

    def SetEnabled(self, on):
        if on:
            self._alongTheScreen()
        self._widget.SetEnabled(on)
        self._showWire(bool(on))

    # -------------------------------------------- the representation's calls
    def GetCenter(self):
        return self._centre

    def GetRadius(self):
        return math.hypot(*self._arm)

    def SetCenter(self, *centre):
        self._centre = tuple(float(v) for v in (centre[0] if len(centre) == 1 else centre))
        self._place()

    def SetRadius(self, radius):
        length = self.GetRadius()
        self._arm = tuple(v / length * float(radius) for v in self._arm)
        self._place()

    # ------------------------------------------------------------ inside
    def _rim(self):
        return [c + a for c, a in zip(self._centre, self._arm)]

    def _place(self):
        self._line.SetPoint1WorldPosition(list(self._centre))
        self._line.SetPoint2WorldPosition(self._rim())
        if self._source is not None:
            self._source.SetCenter(*self._centre)
            self._source.SetRadius(self.GetRadius())

    def _alongTheScreen(self):
        """The arm lies across the view, so its two dots do not cover each other."""
        window = self._interactor.GetRenderWindow() if self._interactor is not None else None
        renderer = window.GetRenderers().GetFirstRenderer() if window is not None else None
        if renderer is None:
            return
        self._renderer = renderer
        radius, camera = self.GetRadius(), renderer.GetActiveCamera()
        look, up = camera.GetDirectionOfProjection(), camera.GetViewUp()
        right = (look[1] * up[2] - look[2] * up[1], look[2] * up[0] - look[0] * up[2],
                 look[0] * up[1] - look[1] * up[0])
        length = math.hypot(*right)
        if length > 1e-9:
            self._arm = tuple(v / length * radius for v in right)
            self._place()

    def _showWire(self, on):
        if self._actor is None or self._renderer is None:
            return
        if on:
            self._renderer.AddActor(self._actor)
        else:
            self._renderer.RemoveActor(self._actor)

    def _dragged(self, *_):
        centre = self._line.GetPoint1WorldPosition()
        rim = self._line.GetPoint2WorldPosition()
        if math.dist(centre, self._centre) > 1e-9 * self.GetRadius():
            self._centre = tuple(centre)            # the radius stays
        elif math.dist(rim, centre) > 0:
            self._arm = tuple(r - c for r, c in zip(rim, centre))
        self._place()

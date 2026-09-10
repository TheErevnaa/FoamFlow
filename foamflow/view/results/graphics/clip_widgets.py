# -*- coding: utf-8 -*-
"""Interactive 3D clip widgets for the Results filters panel."""
from __future__ import annotations

import asyncio
import logging

from vtkmodules.vtkCommonCore import vtkCommand
from vtkmodules.vtkCommonDataModel import vtkPlane
from vtkmodules.vtkInteractionWidgets import (vtkBoxRepresentation, vtkBoxWidget2,
                                              vtkImplicitPlaneRepresentation,
                                              vtkImplicitPlaneWidget2,
                                              vtkSphereRepresentation,
                                              vtkSphereWidget2)

from foamflow.base.graphic import props_xml as P

logger = logging.getLogger(__name__)


class ClipWidgetController:
    """Owns one live VTK clip widget.

    Widget state is intentionally transient. On EndInteractionEvent it writes
    the committed values back to DisplayItem.properties and reruns the display
    pipeline once.
    """

    def __init__(self, view):
        self._view = view
        self._widget = None
        self._representation = None
        self._control = None
        self._observerTag = None
        self._busy = False

    def off(self):
        if self._widget is None:
            return
        try:
            if self._observerTag is not None:
                self._widget.RemoveObserver(self._observerTag)
            self._widget.SetEnabled(0)
        except Exception:
            logger.exception('failed to disable clip widget')
        finally:
            self._widget = None
            self._representation = None
            self._control = None
            self._observerTag = None

    def showFor(self, control):
        self.off()
        props = control.displayItem.properties
        shape = P.getStr(props, 'clip.shape', '')
        if shape not in ('plane', 'box', 'sphere'):
            return

        self._control = control
        interactor = self._view.interactor()
        bounds = self._bounds(control)

        if shape == 'plane':
            rep = vtkImplicitPlaneRepresentation()
            rep.PlaceWidget(bounds)
            rep.SetOrigin(*P.getFloats(props, 'clip.origin', self._center(bounds)))
            rep.SetNormal(*P.getFloats(props, 'clip.normal', (1, 0, 0)))
            widget = vtkImplicitPlaneWidget2()
        elif shape == 'box':
            rep = vtkBoxRepresentation()
            rep.PlaceWidget(P.getFloats(props, 'clip.bounds', bounds))
            widget = vtkBoxWidget2()
        else:
            rep = vtkSphereRepresentation()
            rep.PlaceWidget(bounds)
            rep.SetCenter(*P.getFloats(props, 'clip.origin', self._center(bounds)))
            rep.SetRadius(P.getFloat(props, 'clip.radius', self._radius(bounds)))
            widget = vtkSphereWidget2()

        widget.SetInteractor(interactor)
        widget.SetRepresentation(rep)
        self._observerTag = widget.AddObserver(
            vtkCommand.EndInteractionEvent, self._commit)
        widget.SetEnabled(1)
        self._widget = widget
        self._representation = rep
        self._view.refresh()

    @staticmethod
    def _center(bounds):
        return ((bounds[0] + bounds[1]) * 0.5,
                (bounds[2] + bounds[3]) * 0.5,
                (bounds[4] + bounds[5]) * 0.5)

    @staticmethod
    def _radius(bounds):
        dx = bounds[1] - bounds[0]
        dy = bounds[3] - bounds[2]
        dz = bounds[5] - bounds[4]
        return max(dx, dy, dz) * 0.25

    def _bounds(self, control):
        try:
            bounds = control.displayItem.dataSet.GetBounds()
            if bounds and bounds[1] >= bounds[0]:
                return bounds
        except Exception:
            pass
        return self._view.renderer().ComputeVisiblePropBounds()

    def _commit(self, *_):
        if self._busy or self._control is None:
            return
        asyncio.create_task(self._commitAsync())

    async def _commitAsync(self):
        self._busy = True
        try:
            control = self._control
            props = control.displayItem.properties
            shape = P.getStr(props, 'clip.shape', '')
            rep = self._representation
            if shape == 'plane':
                plane = vtkPlane()
                rep.GetPlane(plane)
                P.setFloats(props, 'clip.origin', plane.GetOrigin())
                P.setFloats(props, 'clip.normal', plane.GetNormal())
            elif shape == 'box':
                P.setFloats(props, 'clip.bounds', rep.GetBounds())
            elif shape == 'sphere':
                P.setFloats(props, 'clip.origin', rep.GetCenter())
                props['clip.radius'] = repr(float(rep.GetRadius()))
            await control.displayItem.markUpdated()
            await control.executePipeline()
            self._view.refresh()
        except Exception:
            logger.exception('clip widget commit failed')
        finally:
            self._busy = False

# -*- coding: utf-8 -*-
"""Interactive 3D clip widgets for the Results filters panel.

A plane clip uses the shared ``PlaneManipulator`` (GH S18 / WC): the sheet is
sized to the data and the origin is never clamped.  While the plane is
dragged the control's props are clipped by their mappers (``ClipPreview``);
the exact clip runs once, on release, and replaces the preview.  Box and
sphere clips keep the stock VTK widgets.
"""
from __future__ import annotations

import logging

from vtkmodules.vtkCommonCore import vtkCommand
from vtkmodules.vtkInteractionWidgets import (vtkBoxRepresentation, vtkBoxWidget2,
                                              vtkSphereRepresentation,
                                              vtkSphereWidget2)

from foamflow.base.graphic import props_xml as P
from foamflow.base.render.interaction.preview_clip import ClipPreview
from foamflow.core_utils import tasks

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
        self._again = False           # released while a commit ran: commit once more after it
        self._manipulator = None      # plane clip: the shared PlaneManipulator
        self._preview = None          # plane clip: mapper clipping while dragging

    def manipulator(self):
        return self._manipulator

    def off(self):
        if self._manipulator is not None:
            manipulator, self._manipulator = self._manipulator, None
            preview, self._preview = self._preview, None
            self._control = None
            try:
                manipulator.close()
                if preview is not None:
                    preview.cancel()
            except Exception:
                logger.exception('failed to close the clip plane')
            self._view.refresh()
            return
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
            self._showPlane(control, interactor, bounds)
            return
        if shape == 'box':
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

    def _showPlane(self, control, interactor, bounds):
        from foamflow.view.results.workspace.plane_manipulator import PlaneManipulator
        props = control.displayItem.properties
        manipulator = PlaneManipulator(interactor, renderer=self._view.renderer())
        manipulator.setBounds(bounds)
        manipulator.setPlane(P.getFloats(props, 'clip.origin', self._center(bounds)),
                             P.getFloats(props, 'clip.normal', (1, 0, 0)))
        manipulator.planeMoved.connect(self._onPlaneMoved)
        manipulator.interactionFinished.connect(self._commit)
        manipulator.show()
        self._manipulator = manipulator
        self._preview = ClipPreview(control.actors())
        self._view.refresh()

    @staticmethod
    def _keptNormal(props, normal):
        """The normal whose side the exact clip keeps (the preview keeps the normal side)."""
        keepsNormalSide = not P.getBool(props, 'clip.invert')   # crinkle keeps the same side (FA-RR3-3)
        return tuple(normal) if keepsNormalSide else tuple(-float(v) for v in normal)

    def _onPlaneMoved(self, origin, normal):
        """A drag move: no clip is computed; the props are clipped by their mappers."""
        if self._preview is None or self._control is None:
            return
        try:
            props = self._control.displayItem.properties
            self._preview.move(origin, self._keptNormal(props, normal))
        except Exception:
            logger.exception('clip plane preview failed')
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
        if self._control is None:
            return
        if self._busy:
            self._again = True
            return
        tasks.spawn(self._commitAsync(), owner=self._view, name='clip widget commit')

    async def _commitAsync(self):
        self._busy = True
        try:
            control = self._control
            props = control.displayItem.properties
            shape = P.getStr(props, 'clip.shape', '')
            rep = self._representation
            preview = self._preview
            if shape == 'plane':
                if self._manipulator is None:
                    return
                origin, normal = self._manipulator.plane()
                P.setFloats(props, 'clip.origin', origin)
                P.setFloats(props, 'clip.normal', normal)
            elif shape == 'box':
                P.setFloats(props, 'clip.bounds', rep.GetBounds())
            elif shape == 'sphere':
                P.setFloats(props, 'clip.origin', rep.GetCenter())
                props['clip.radius'] = repr(float(rep.GetRadius()))
            await _gfx.item_apply(control.displayItem)
            await control.executePipeline()
            if preview is not None and preview is self._preview:
                preview.handOver()        # the exact clip is on screen: drop the mapper planes
            self._view.refresh()
        except Exception:
            logger.exception('clip widget commit failed')
        finally:
            self._busy = False
            if self._again:
                self._again = False
                self._commit()


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402

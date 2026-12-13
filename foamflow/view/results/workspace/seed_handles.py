#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Drag handles for pathline seeds in the Results viewport (GH R4S, S-P5).

The graphics editor's Seeds tab typed every seed as x,y,z.  Now the seeds
the user places have handles on the model:

==============  ============================================================
seed type       handle
==============  ============================================================
point           a point cursor (the seed)
line / rake     a line with two end handles (the rake ends)
plane grid      the shared ``PlaneManipulator`` (origin = grid centre,
                normal = grid normal)
circle          the same manipulator (centre and normal)
sphere cloud    a sphere (centre and radius)
==============  ============================================================

The seed points themselves are marked while the handles are shown, and move
with the handle.  The typed fields and the handles stay in step both ways: a
drag writes the fields as it moves, a typed value moves the handle.

While a handle is dragged nothing is traced.  On release the lines are traced
ONCE from the new seeds (``DisplayControl.previewSeeds``: the seeds are not
stored until Save; Cancel traces the stored seeds again).  A typed value
committed with Enter traces once as well.  Unsteady lines are cached by their
seeds (``unsteady_stream.traceKey``), so new seeds trace again and Save then
reuses the preview's lines.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal

from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)

#: seed type -> the handle that places it
HANDLE_KINDS = {'point': 'point', 'line': 'line', 'planeGrid': 'plane',
                'circle': 'plane', 'sphereCloud': 'sphere'}
#: seed markers are drawn up to this many points (a 1000 x 1000 grid is not)
MAX_MARKERS = 20000
MARKER_PX = 6.0
#: a point cursor spans this fraction of the model diagonal
POINT_CURSOR_FRACTION = 0.08


class SeedHandles(QObject):
    """Drag handles for one ``PathlinesPanel``.

    ``controlOf()`` returns the live ``DisplayControl`` that draws the
    panel's display item (None when the graphic is not shown); its view
    carries the handles."""

    traced = Signal()             # a preview trace finished (tests, status)

    def __init__(self, panel, controlOf, parent=None):
        super().__init__(parent)
        self._panel = panel
        self._controlOf = controlOf
        self._shown = True
        self._closed = False
        self._busy = False
        self._dragging = False
        self._widget = None
        self._widgetKind = None
        self._view = None
        self._observers = []
        self._marker = None
        self._task = None
        self._wanted = None
        self._previewed = False
        self._lastTraced = panel.seedProperties()     # what the control draws now
        self.traceCount = 0                           # preview traces started
        self._typed = QTimer(self)                    # typed edits: one trace per turn
        self._typed.setSingleShot(True)
        self._typed.setInterval(0)
        self._typed.timeout.connect(self.preview)
        panel.seedEdited.connect(self._seedEdited)
        self.sync()

    # ------------------------------------------------------------- state
    def setShown(self, on: bool) -> None:
        self._shown = bool(on)
        self.sync()

    def isShown(self) -> bool:
        return self._shown

    def isDragging(self) -> bool:
        return self._dragging

    def handleKind(self):
        """'point', 'line', 'plane', 'sphere' or None (no handle shown)."""
        return self._widgetKind

    def widget(self):
        return self._widget

    def markerPoints(self) -> int:
        marker = self._marker
        if marker is None or not marker.GetVisibility():
            return 0
        return marker.GetMapper().GetInput().GetNumberOfPoints()

    # ----------------------------------------------------------- the view
    def _control(self):
        try:
            return self._controlOf()
        except Exception:      # noqa: BLE001 - the editor is being torn down
            logger.debug('seed handles: no live control', exc_info=True)
            return None

    def _liveView(self):
        control = self._control()
        view = getattr(control, '_view', None)
        if view is None or not hasattr(view, 'interactor'):
            return None
        try:
            return view if view.interactor() is not None else None
        except Exception:      # noqa: BLE001 - a closed view
            logger.debug('seed handles: view has no interactor', exc_info=True)
            return None

    def _bounds(self):
        bounds = self._panel.bounds()
        if bounds is not None:
            return bounds
        view = self._view
        try:
            return tuple(view.renderer().ComputeVisiblePropBounds())
        except Exception:      # noqa: BLE001 - no renderer: a unit box
            logger.debug('seed handles: no visible bounds', exc_info=True)
            return (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)

    def _render(self):
        view = self._view
        if view is None:
            return
        try:
            view.refresh()
        except Exception:      # noqa: BLE001 - a closed view
            logger.debug('seed handles: refresh failed', exc_info=True)

    # ------------------------------------------------------- typed -> handle
    def _seedEdited(self):
        self.sync()
        self._typed.start()

    def sync(self) -> None:
        """Show the handle the seed type uses where the fields put it."""
        if self._closed or self._busy:
            return
        geometry = self._panel.seedGeometry()
        kind = HANDLE_KINDS.get(geometry['type']) if geometry is not None else None
        view = self._liveView() if (self._shown and kind is not None) else None
        if view is None:
            self._clearWidget()
            self._clearMarker()
            return
        if view is not self._view or kind != self._widgetKind:
            self._clearWidget()
            self._clearMarker()
            self._view = view
            self._makeWidget(kind, view)
        if self._widget is None:
            return
        self._busy = True
        try:
            self._placeWidget(geometry)
        finally:
            self._busy = False
        self._updateMarker()
        self._render()

    def _makeWidget(self, kind, view):
        from vtkmodules.vtkCommonCore import vtkCommand
        from vtkmodules.vtkInteractionWidgets import (
            vtkLineRepresentation, vtkLineWidget2, vtkPointWidget, vtkSphereRepresentation,
            vtkSphereWidget2)
        bounds = self._bounds()
        if kind == 'plane':
            from .plane_manipulator import PlaneManipulator
            manipulator = PlaneManipulator(view.interactor(), parent=self)
            manipulator.setBounds(bounds)
            manipulator.setSheetVisible(False)       # the seed markers show the grid
            manipulator.interactionStarted.connect(self._dragStarted)
            manipulator.planeMoved.connect(self._moved)
            manipulator.interactionFinished.connect(self._dragFinished)
            manipulator.show()
            self._widget, self._widgetKind = manipulator, kind
            return
        if kind == 'line':
            rep = vtkLineRepresentation()
            rep.PlaceWidget(list(bounds))
            widget = vtkLineWidget2()
        elif kind == 'sphere':
            rep = vtkSphereRepresentation()
            rep.PlaceWidget(list(bounds))
            rep.SetRepresentationToWireframe()
            widget = vtkSphereWidget2()
        else:
            rep = None
            widget = vtkPointWidget()
            widget.TranslationModeOn()           # the cursor moves with the seed, unbounded
            widget.AllOff()                      # the three axes only: no box, no shadows
        widget.SetInteractor(view.interactor())
        if rep is not None:
            widget.SetRepresentation(rep)
        for event, slot in ((vtkCommand.StartInteractionEvent, self._dragStarted),
                            (vtkCommand.InteractionEvent, self._moved),
                            (vtkCommand.EndInteractionEvent, self._dragFinished)):
            self._observers.append(widget.AddObserver(event, slot))
        self._widget, self._widgetKind = widget, kind
        if kind == 'point':
            self._placePointCursor(self._panel.seedGeometry()['p1'])
        widget.SetEnabled(1)

    def _placePointCursor(self, point):
        b = self._bounds()
        size = POINT_CURSOR_FRACTION * max(
            1e-12, ((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2) ** 0.5)
        half = 0.5 * size
        self._widget.PlaceWidget(point[0] - half, point[0] + half, point[1] - half,
                                 point[1] + half, point[2] - half, point[2] + half)
        self._widget.SetPosition(*point)

    def _placeWidget(self, g):
        kind, w = self._widgetKind, self._widget
        if kind == 'plane':
            w.setPlane(g['p1'], g['normal'])
        elif kind == 'line':
            rep = w.GetRepresentation()
            rep.SetPoint1WorldPosition(list(g['p1']))
            rep.SetPoint2WorldPosition(list(g['p2']))
        elif kind == 'sphere':
            rep = w.GetRepresentation()
            rep.SetCenter(*g['p1'])
            rep.SetRadius(max(1e-12, float(g['radius'])))
        elif kind == 'point':
            self._placePointCursor(g['p1'])

    # ------------------------------------------------------- handle -> typed
    def _moved(self, *_):
        """A handle moved: write the fields and move the markers (no trace)."""
        if self._busy or self._widget is None:
            return
        kind, w = self._widgetKind, self._widget
        if kind == 'plane':
            origin, normal = w.plane()
            values = {'p1': origin, 'normal': normal}
        elif kind == 'line':
            rep = w.GetRepresentation()
            values = {'p1': tuple(rep.GetPoint1WorldPosition()),
                      'p2': tuple(rep.GetPoint2WorldPosition())}
        elif kind == 'sphere':
            rep = w.GetRepresentation()
            values = {'p1': tuple(rep.GetCenter()), 'radius': float(rep.GetRadius())}
        else:
            values = {'p1': tuple(w.GetPosition())}
        self._busy = True
        try:
            self._panel.setSeedGeometry(**values)
        finally:
            self._busy = False
        self._updateMarker()

    def _dragStarted(self, *_):
        self._dragging = True
        self._typed.stop()

    def _dragFinished(self, *_):
        """The handle is let go: last position into the fields, then one trace."""
        self._moved()
        self._dragging = False
        self.preview()

    # --------------------------------------------------------------- trace
    def preview(self):
        """Trace once from the seeds the fields hold, unless they are what
        is drawn already.  Returns the running task (await it in tests)."""
        if self._closed or self._dragging or self._control() is None:
            return self._task
        override = self._panel.seedProperties()
        if not override:
            return self._task
        self._wanted = override
        if self._task is None or self._task.done():
            self._task = tasks.spawn(self._run(), owner=tasks.PROJECT,
                                     name='pathline seed preview')
        return self._task

    async def _run(self):
        while self._wanted is not None:
            wanted, self._wanted = self._wanted, None
            if wanted == self._lastTraced:
                continue
            control = self._control()
            if control is None:
                return
            self._lastTraced = wanted
            self._previewed = True
            self.traceCount += 1
            await control.previewSeeds(wanted)
            self.traced.emit()

    def commit(self) -> None:
        """Save stored the fields: the control traces its own seeds again
        (Save rebuilds it; no trace here)."""
        control = self._control()
        if control is not None:
            control.seedOverride = None
        self._previewed = False
        self._lastTraced = self._panel.seedProperties()

    def revert(self):
        """Cancel: trace the stored seeds again if a preview replaced them."""
        self._typed.stop()
        self._wanted = None
        if not self._previewed:
            return None
        self._previewed = False
        control = self._control()
        if control is None:
            return None
        self._lastTraced = None
        return tasks.spawn(control.previewSeeds(None), owner=tasks.PROJECT,
                           name='pathline seed preview undone')

    # -------------------------------------------------------------- markers
    def _updateMarker(self):
        from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
        from foamflow.base.render import sources as rsources
        geometry = self._panel.seedGeometry()
        view = self._view
        if geometry is None or view is None or self._widget is None:
            self._clearMarker()
            return
        props = self._panel.seedProperties()
        nx, ny = int(props.get('seed.nx', 10) or 10), int(props.get('seed.ny', 10) or 10)
        count = int(props.get('seed.count', 20) or 20)
        if (nx * ny if geometry['type'] == 'planeGrid' else count) > MAX_MARKERS:
            self._clearMarker()
            return
        try:
            points = rsources.makeSeedPoints(rsources.SeedConfig(
                seedType=rsources.SeedType(geometry['type']), point1=geometry['p1'],
                point2=geometry['p2'], normal=geometry['normal'], radius=geometry['radius'],
                count=count, nx=nx, ny=ny))
        except ValueError:
            logger.debug('seed handles: no seed markers', exc_info=True)
            self._clearMarker()
            return
        if self._marker is None:
            from .plane_manipulator import theme_rgb
            mapper = vtkPolyDataMapper()
            mapper.ScalarVisibilityOff()
            actor = vtkActor()
            actor.SetMapper(mapper)
            actor.PickableOff()
            prop = actor.GetProperty()
            prop.SetRepresentationToPoints()
            prop.SetPointSize(MARKER_PX)
            prop.RenderPointsAsSpheresOff()    # nothing is drawn for sphere points on some drivers
            prop.SetColor(*theme_rgb('accent', (0.16, 0.40, 0.77)))
            prop.LightingOff()
            self._marker = actor
            view.addActor(actor)
        self._marker.GetMapper().SetInputData(points)
        self._marker.SetVisibility(True)

    def _clearMarker(self):
        if self._marker is None:
            return
        view = self._view
        if view is not None:
            try:
                view.removeActor(self._marker)
            except Exception:      # noqa: BLE001 - a closed view
                logger.debug('seed handles: marker already gone', exc_info=True)
        self._marker = None

    # --------------------------------------------------------------- close
    def _clearWidget(self):
        self._dragging = False
        widget, kind = self._widget, self._widgetKind
        self._widget, self._widgetKind = None, None
        if widget is None:
            return
        if kind == 'plane':
            for signal in (widget.interactionStarted, widget.planeMoved,
                           widget.interactionFinished):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    logger.debug('seed handles: signal already disconnected', exc_info=True)
            widget.close()
            widget.deleteLater()
            return
        for tag in self._observers:
            widget.RemoveObserver(tag)
        self._observers.clear()
        try:
            widget.SetEnabled(0)
        except Exception:      # noqa: BLE001 - a closed interactor
            logger.debug('seed handles: widget already off', exc_info=True)

    def close(self) -> None:
        if self._closed:
            return
        self._typed.stop()
        try:
            self._panel.seedEdited.disconnect(self._seedEdited)
        except (RuntimeError, TypeError):
            logger.debug('seed handles: panel already gone', exc_info=True)
        self._clearWidget()
        self._clearMarker()
        self._render()
        self._closed = True
        self._view = None

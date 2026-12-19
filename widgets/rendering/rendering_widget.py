#!/usr/bin/env python
# -*- coding: utf-8 -*-

# A simple script to demonstrate the vtkCutter function

import logging
import math
import platform
from typing import Optional

# noinspection PyUnresolvedReferences
import vtkmodules.vtkInteractionStyle
# noinspection PyUnresolvedReferences
import vtkmodules.vtkRenderingOpenGL2
from PySide6.QtCore import QTimer, Qt, Signal, QObject
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget, QFileDialog, QMessageBox, QVBoxLayout
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.vtkCommonColor import vtkNamedColors
from vtkmodules.vtkCommonCore import vtkCommand
# load implementations for rendering and interaction factory classes
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from vtkmodules.vtkInteractionWidgets import vtkLogoRepresentation, vtkLogoWidget, vtkOrientationMarkerWidget
from vtkmodules.vtkIOImage import vtkJPEGReader, vtkPNGReader
from vtkmodules.vtkRenderingAnnotation import vtkAxesActor, vtkCubeAxesActor
from vtkmodules.vtkRenderingCore import vtkActor, vtkRenderer, vtkPropPicker, vtkLightKit, vtkProp

from foamflow.base.render import gl_check
from foamflow.base.render.quality import (DEFAULT_ANTI_ALIASING, DEFAULT_BETTER_TRANSPARENCY,
                                          ViewportQuality)
from foamflow_core.vtk_threads import isRenderingHold

from resources import resource


logger = logging.getLogger(__name__)

colors = vtkNamedColors()

RENDER_DELAY_TIME = 200
REPAINT_SUPPRESS_TIME = 100

# Brand mark painted as a watermark in the corner of the 3D view.
RENDER_LOGO_RESOURCE = 'erevnaa_logo.png'


def imageReaderForFileSignature(fileName):
    """Return a VTK image reader selected from the file's real signature.

    Some legacy FoamFlow resources have an extension that does not match their
    encoded format (notably ``foamsolve_logo.png``, which is a JFIF/JPEG).  VTK
    readers trust the selected reader, so choosing by suffix produces repeated
    pipeline and texture errors.
    """
    try:
        with open(fileName, 'rb') as stream:
            signature = stream.read(8)
    except (OSError, TypeError):
        return None

    if signature.startswith(b'\x89PNG\r\n\x1a\n'):
        reader = vtkPNGReader()
    elif signature.startswith(b'\xff\xd8\xff'):
        reader = vtkJPEGReader()
    else:
        return None
    reader.SetFileName(str(fileName))
    return reader


def viewportQualitySettings():
    """(anti-aliasing mode, better transparency) from the app settings, with defaults."""
    antiAliasing, betterTransparency = None, None
    try:
        from foamflow.coredb.app_settings import AppSettings
        antiAliasing, betterTransparency = AppSettings.getViewportQuality()
    except Exception:
        # before AppSettings.setup() (tests, tools) there is no settings file: use the defaults
        logger.debug('Viewport quality settings could not be read', exc_info=True)
    if antiAliasing is None:
        antiAliasing = DEFAULT_ANTI_ALIASING
    if betterTransparency is None:
        betterTransparency = DEFAULT_BETTER_TRANSPARENCY
    return antiAliasing, bool(betterTransparency)


_glMessageShown = False


def showOpenGLProblem(info, parent=None) -> bool:
    """Tell the user, once per session, that the 3D view cannot be drawn."""
    global _glMessageShown
    if info is None or info.usable or _glMessageShown:
        return False
    if QApplication.instance() is None:
        return False
    _glMessageShown = True
    box = QMessageBox(QMessageBox.Icon.Warning, QApplication.translate('RenderingWidget', '3D view unavailable'),
                      info.userMessage(), QMessageBox.StandardButton.Ok, parent)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
    return True


def checkOpenGLAtStartup(parent=None):
    """Start-up OpenGL check: probe, log through the app log, and explain a problem."""
    info = gl_check.probeOpenGL()
    showOpenGLProblem(info, parent)
    return info


class RenderWindowInteractor(QVTKRenderWindowInteractor):
    def __init__(self, parent=None, **kw):
        self._delayTimer = QTimer()
        self._delayTimer.setInterval(RENDER_DELAY_TIME)
        self._delayTimer.setSingleShot(True)
        self._delayTimer.timeout.connect(self._timeout)

        self._suppressTimer = QTimer()
        self._suppressTimer.setInterval(REPAINT_SUPPRESS_TIME)
        self._suppressTimer.setSingleShot(True)

        self._finalized = False
        super().__init__(parent=parent, **kw)

    def Finalize(self):
        # Called by closeEvent and by the parent's destroyed signal; may run more than once.
        self._finalized = True
        self._delayTimer.stop()
        if self._RenderWindow is not None:
            self._RenderWindow.Finalize()
            self._RenderWindow = None

    def isFinalized(self) -> bool:
        return self._finalized

    def resizeEvent(self, ev):
        if self._finalized:
            return
        super().resizeEvent(ev)

    def paintEvent(self, ev):
        if self._finalized:
            return
        if isRenderingHold():
            self._delayTimer.start()
            return

        if platform.system() == 'Darwin':
            if not self._suppressTimer.isActive():
                self._suppressTimer.start()
                super().paintEvent(ev)
        else:
            super().paintEvent(ev)

    def _timeout(self):
        if self._finalized:
            return
        self.Render()  # Render() just calls QWidget.update(), which just schedules repaint

    def mouseDoubleClickEvent(self, ev: QMouseEvent):
        ctrl, shift = self._GetCtrlShift(ev)

        x, y = ev.position().x(), ev.position().y()

        self._setEventInformation(x, y,
                                  ctrl, shift, chr(0), 0, None)

        if self._ActiveButton == Qt.MouseButton.LeftButton:
            self._Iren.InvokeEvent(vtkCommand.LeftButtonDoubleClickEvent, None)
        elif self._ActiveButton == Qt.MouseButton.RightButton:
            self._Iren.InvokeEvent(vtkCommand.RightButtonDoubleClickEvent, None)
        elif self._ActiveButton == Qt.MiddleButton:
            self._Iren.InvokeEvent(vtkCommand.MiddleButtonDoubleClickEvent, None)


class MouseHandler(QObject):
    mouseClicked = Signal(float, float, bool)

    def __init__(self, style):
        super().__init__()

        self._style = style
        self._pressPos = None
        self._pressed = False

    def leftButtonPressed(self, obj, event):
        self._pressed = True

        x, y = self._style.GetInteractor().GetEventPosition()
        self._pressPos = (x, y)

        handled = self._leftButtonPressed(x, y)

        # The style does not run its own handler if observer is registered
        if not handled:
            self._style.OnLeftButtonDown()

    def leftButtonReleased(self, obj, event):
        self._pressed = False

        x, y = self._style.GetInteractor().GetEventPosition()

        handled = self._leftButtonReleased(x, y)

        # The style does not run its own handler if observer is registered
        if not handled:
            self._style.OnLeftButtonUp()

    def mouseMoved(self, obj, event):
        x, y = self._style.GetInteractor().GetEventPosition()
        px, py = self._style.GetInteractor().GetLastEventPosition()

        handled = self._mouseMoved(x, y, px, py)

        # The style does not run its own handler if observer is registered
        if not handled:
            self._style.OnMouseMove()

    def _leftButtonPressed(self, x, y):
        return False

    def _leftButtonReleased(self, x, y):
        if (x, y) == self._pressPos:
            self._leftButtonClicked(x, y)
        return False

    def _leftButtonClicked(self, x, y):
        self.mouseClicked.emit(x, y, self._style.GetInteractor().GetControlKey())
        return False

    def _mouseMoved(self, x, y, px, py):
        return False


class RenderingWidget(QWidget):
    actorPicked = Signal(vtkActor, bool)
    viewClosed = Signal()

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)

        self._dialog: Optional[QFileDialog] = None

        self._originAxes: Optional[vtkOrientationMarkerWidget] = None
        self._cubeAxesActor: Optional[vtkCubeAxesActor] = None

        self._actorPicker = vtkPropPicker()

        self._style = vtkInteractorStyleTrackballCamera()
        self._widget = RenderWindowInteractor(self)
        self._widget.SetInteractorStyle(self._style)
        self._style.OnMouseWheelBackward()

        self._renderer = vtkRenderer()
        self._widget.GetRenderWindow().AddRenderer(self._renderer)
        # self._style.SetDefaultRenderer(self._renderer)

        self._widget.Initialize()
        self._widget.Start()

        # LOOK-04: anti-aliasing and depth peeling for the live view
        antiAliasing, betterTransparency = viewportQualitySettings()
        lastGL = gl_check.lastResult()
        self._quality = ViewportQuality(self._widget.GetRenderWindow(), antiAliasing, betterTransparency,
                                        softwareGL=bool(lastGL and lastGL.software),
                                        onChanged=self.refresh).attach()
        self._glChecked = False
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.finalizeRenderWindow)
        _keepOverlaysNative(self)  # overlays native over the canvas, their insides not
        self._applyThemeBackground()  # the mockup's viewport gradient, per theme
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(self._applyThemeBackground)

        self._lightKit = vtkLightKit()
        self._lightKit.AddLightsToRenderer(self._renderer)

        self._logoWidget = vtkLogoWidget()
        self._showLogo()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._widget)

        self._originalMouseObserver = MouseHandler(self._style)
        self._mouseObserver = self._originalMouseObserver

        self._mouseObserver.mouseClicked.connect(self._mouseClicked)

        # To pick actors
        self._style.AddObserver(vtkCommand.LeftButtonPressEvent, self._leftButtonPressEvent)
        self._style.AddObserver(vtkCommand.LeftButtonReleaseEvent, self._leftButtonReleaseEvent)

        self._style.AddObserver(vtkCommand.MouseMoveEvent, self._mouseMoveEvent)

        # To adjust origin axes size on zoom
        # self._style.AddObserver(vtkCommand.MouseWheelForwardEvent, self._mouseWheelForwardEvent)
        # self._style.AddObserver(vtkCommand.MouseWheelBackwardEvent, self._mouseWheelBackwardEvent)
        # self._style.AddObserver(vtkCommand.InteractionEvent, self._interactionEvent)

    def interactor(self):
        return self._widget._Iren

    def renderer(self):
        return self._renderer

    def addActor(self, actor: vtkProp):
        self._renderer.AddActor(actor)

    def removeActor(self, actor: vtkProp):
        self._renderer.RemoveActor(actor)

    def refresh(self):
        if self._viewFinalized():
            return
        self._widget.Render()

    def _viewFinalized(self) -> bool:
        try:
            return bool(self._widget._finalized)
        except AttributeError:   # a stand-in interactor (tests) has no flag
            return False

    def viewportQuality(self) -> ViewportQuality:
        return self._quality

    def finalizeRenderWindow(self):
        """Release the OpenGL context (STB-21). Safe to call more than once."""
        if self._viewFinalized():
            return
        self._quality.detach()
        self._widget.Finalize()

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._glChecked and not self._viewFinalized():
            # STB-21: works without the start-up call; the first view checks the context it got
            self._glChecked = True
            info = gl_check.checkRenderWindow(self._widget.GetRenderWindow())
            if info.software:
                self._quality.setSoftwareGL(True)
            showOpenGLProblem(info, self)
            # S12-GPU: log the adapters and the one in use, off the GUI thread
            import threading
            from foamflow.tools import gpu_preference
            threading.Thread(target=gpu_preference.lateCheck, args=(info.renderer,),
                             name='gpu-late-check', daemon=True).start()

    def closeEvent(self, ev):
        self.finalizeRenderWindow()
        super().closeEvent(ev)

    def fitCamera(self):
        cubeAxesOn = False
        if self._cubeAxesActor is not None:
            self._hideCubeAxes()
            cubeAxesOn = True

        rects = None
        try:
            from foamflow.view.results.graphics import viewport_framing
            rects = viewport_framing.clearRects()
        except Exception:
            rects = None
        if rects is None:
            self._renderer.ResetCamera()
        else:
            viewport_framing.framing().fit(self._renderer, rects[0], rects[1])

        if cubeAxesOn:
            self._showCubeAxes()

        self._widget.Render()

    def close(self):
        self.viewClosed.emit()
        self._quality.detach()
        self._widget.close()

        return super().close()

    def pickActor(self, x, y):
        # VTK picking APIs want integer pixel coordinates; callers pass floats
        # (Qt event positions scaled by the device pixel ratio), which raises
        # "FindPokedRenderer ... integer argument expected, got float".
        x, y = int(x), int(y)
        renderer = self._widget._Iren.FindPokedRenderer(x, y)
        if renderer is None:
            renderer = self._renderer
        self._actorPicker.PickProp(x, y, renderer)
        actor = self._actorPicker.GetActor()

        return actor

    def clear(self):
        self._renderer.RemoveAllViewProps()
        self._showLogo()

    def _turnCamera(self, orientation: tuple[float, float, float], up: tuple[float, float, float]):
        camera = self._renderer.GetActiveCamera()
        d = camera.GetDistance()
        fx, fy, fz = camera.GetFocalPoint()
        camera.SetPosition(fx-orientation[0]*d, fy-orientation[1]*d, fz-orientation[2]*d)
        camera.SetViewUp(up[0], up[1], up[2])

    def _getClosestAxis(self, u: tuple[float, float, float]) -> tuple[float, float, float]:
        axis = [0, 0, 0]
        i = u.index(max(u, key=abs))
        v = 1 if u[i] > 0 else -1
        axis[i] = v
        return axis

    def alignCamera(self):
        camera = self._renderer.GetActiveCamera()

        orientation = camera.GetDirectionOfProjection()
        orientation = self._getClosestAxis(orientation)

        up = camera.GetViewUp()
        up = self._getClosestAxis(up)

        self._turnCamera(orientation, up)
        self._widget.Render()

    def lookAlong(self, direction, up):
        """View ▾ (mockup): look along `direction` with `up` on screen, then fit."""
        n = sum(c * c for c in direction) ** 0.5 or 1.0
        self._turnCamera(tuple(c / n for c in direction), up)
        self.fitCamera()

    def isClipped(self) -> bool:
        return getattr(self, '_clip', None) is not None

    def setClip(self, on: bool) -> None:
        """Clip plane (mockup ✂): a display-only cut through every actor on the
        canvas, with a plane widget to drag and tilt it. Nothing is written to
        the case; off removes the plane from the mappers it was added to."""
        from vtkmodules.vtkCommonDataModel import vtkPlane
        from vtkmodules.vtkInteractionWidgets import (vtkImplicitPlaneRepresentation,
                                                      vtkImplicitPlaneWidget2)
        clip = getattr(self, '_clip', None)
        if not on:
            if clip is not None:
                widget, plane, mappers = clip
                widget.Off(); _dropClipObserver(self)   # FF-0753
                for m in mappers:
                    m.RemoveClippingPlane(plane)
                self._clip = None
                self._widget.Render()
            return
        if clip is not None:
            return
        bounds = self._renderer.ComputeVisiblePropBounds()
        if bounds[0] > bounds[1]:
            return   # nothing on the canvas to cut
        center = [(bounds[2 * i] + bounds[2 * i + 1]) / 2 for i in range(3)]
        plane = vtkPlane()
        plane.SetOrigin(center)
        plane.SetNormal(1, 0, 0)
        rep = vtkImplicitPlaneRepresentation()
        rep.SetPlaceFactor(1.05)
        rep.PlaceWidget(bounds)
        rep.SetOrigin(center)
        rep.SetNormal(1, 0, 0)
        rep.OutlineTranslationOff()
        rep.DrawPlaneOff()
        widget = vtkImplicitPlaneWidget2()
        widget.SetInteractor(self.interactor())
        widget.SetRepresentation(rep)

        def moved(*_):
            rep.GetPlane(plane)
            self._widget.Render()
        widget.AddObserver(vtkCommand.InteractionEvent, moved)
        mappers = []
        # FF-0753: the plane cuts the actors shown now, and every actor added
        # or shown later: before each render the new visible ones get it too.
        _clipNewActors(self._renderer, plane, mappers)
        self._clipObserver = self._renderer.AddObserver(
            vtkCommand.StartEvent,
            lambda *_: _clipNewActors(self._renderer, plane, mappers))
        # Off removes the plane from every mapper in that list and drops the
        # observer (_dropClipObserver).
        widget.On()
        self._clip = (widget, plane, mappers)
        self._widget.Render()

    def rollCamera(self):
        self._renderer.GetActiveCamera().Roll(-90)
        self._widget.Render()

    def setParallelProjection(self, checked):
        if checked:
            self._renderer.GetActiveCamera().ParallelProjectionOn()
        else:
            self._renderer.GetActiveCamera().ParallelProjectionOff()
        self._widget.Render()

    def setAxisVisible(self, checked):
        if checked:
            self._showOriginAxes()
        else:
            self._hideOriginAxes()

        # self._resizeOriginAxis()
        self._widget.Render()

    def setCubeAxisVisible(self, checked):
        if checked:
            self._showCubeAxes()
        else:
            self._hideCubeAxes()
        self._widget.Render()

    def getBounds(self):
        return self._renderer.ComputeVisiblePropBounds()

    def setBackground1(self, r, g, b):
        self._renderer.SetBackground(r, g, b)

    def setBackground2(self, r, g, b):
        self._renderer.SetBackground2(r, g, b)

    def background1(self):
        return self._renderer.GetBackground()

    def background2(self):
        return self._renderer.GetBackground2()

    def setMouseHandler(self, observer):
        self._mouseObserver = observer

    def resetMouseHandler(self):
        self._mouseObserver = self._originalMouseObserver

    def _showCubeAxes(self):
        if self._cubeAxesActor is not None:
            return

        self._cubeAxesActor = vtkCubeAxesActor()
        self._cubeAxesActor.SetBounds(self.getBounds())
        self._cubeAxesActor.SetScreenSize(12)
        self._cubeAxesActor.SetCamera(self._renderer.GetActiveCamera())

        axisColors = (
            colors.GetColor3d("Red"),
            colors.GetColor3d("Lime"),
            colors.GetColor3d("Blue")
        )
        for i in range(3):
            self._cubeAxesActor.GetTitleTextProperty(i).SetColor(axisColors[i])
            self._cubeAxesActor.GetLabelTextProperty(i).SetColor(axisColors[i])

        self._cubeAxesActor.DrawXGridlinesOn()
        self._cubeAxesActor.DrawYGridlinesOn()
        self._cubeAxesActor.DrawZGridlinesOn()
        self._cubeAxesActor.SetGridLineLocation(self._cubeAxesActor.VTK_GRID_LINES_FURTHEST)

        self._cubeAxesActor.XAxisMinorTickVisibilityOff()
        self._cubeAxesActor.YAxisMinorTickVisibilityOff()
        self._cubeAxesActor.ZAxisMinorTickVisibilityOff()

        self._cubeAxesActor.SetFlyModeToOuterEdges()

        self._renderer.AddActor(self._cubeAxesActor)

    def _hideCubeAxes(self):
        if self._cubeAxesActor is not None:
            self._renderer.RemoveActor(self._cubeAxesActor)
            self._cubeAxesActor = None

    def _showOriginAxes(self):
        if self._originAxes is None:
            self._originAxes = vtkOrientationMarkerWidget()
            self._originAxes.SetViewport(0.0, 0.0, 0.16, 0.16)  # a small corner triad
            self._originAxes.SetOrientationMarker(vtkAxesActor())
            self._originAxes.SetInteractor(self._widget)

        self._originAxes.EnabledOn()

    def _hideOriginAxes(self):
        if self._originAxes is not None:
            self._originAxes.EnabledOff()

    # def _resizeOriginAxis(self):
    #     if self._originActor:
    #         camera = self._renderer.GetActiveCamera()

    #         d = camera.GetDirectionOfProjection()
    #         p = camera.GetPosition()
    #         distance = abs(-p[0]*d[0]-p[1]*d[1]-p[2]*d[2])

    #         degree = camera.GetViewAngle()
    #         radian = math.radians(degree/3.0)
    #         length = distance * math.tan(radian)

    #         # length = self._style.getOriginActorLength()
    #         self._originActor.SetTotalLength(length, length, length)

    def _leftButtonPressEvent(self, obj, event):
        self._mouseObserver.leftButtonPressed(obj, event)

    def _leftButtonReleaseEvent(self, obj, event):
        self._mouseObserver.leftButtonReleased(obj, event)

    def _mouseMoveEvent(self, obj, event):
        self._mouseObserver.mouseMoved(obj, event)

    def _mouseClicked(self, x, y, controlKeyPressed):
        self.actorPicked.emit(self.pickActor(x, y), controlKeyPressed)

    # def _mouseWheelForwardEvent(self, obj, event):
    #     # The style does not run its own handler if observer is registered
    #     self._style.OnMouseWheelForward()

    #     self._resizeOriginAxis()
    #     self._widget.Render()

    # def _mouseWheelBackwardEvent(self, obj, event):
    #     # The style does not run its own handler if observer is registered
    #     self._style.OnMouseWheelBackward()

    #     self._resizeOriginAxis()
    #     self._widget.Render()

    # # This is a true observer calling.
    # # No need to call style's method
    # def _interactionEvent(self, obj, event):
    #     self._resizeOriginAxis()
    #     self._widget.Render()

    def _showLogo(self):
        reader = imageReaderForFileSignature(resource.file(RENDER_LOGO_RESOURCE))
        if reader is None:
            self._logoWidget.Off()
            return
        reader.Update()
        if reader.GetOutput() is None or reader.GetOutput().GetNumberOfPoints() == 0:
            self._logoWidget.Off()
            return

        # The box is sized for a stacked emblem-over-wordmark, and inset from the
        # corner so the wordmark does not sit on the viewport edge.  VTK fits the
        # image inside the box preserving its aspect ratio.
        logoRepresentation = vtkLogoRepresentation()
        logoRepresentation.SetImage(reader.GetOutput())
        logoRepresentation.SetPosition(0.895, 0.012)
        logoRepresentation.SetPosition2(0.095, 0.085)
        logoRepresentation.GetImageProperty().SetOpacity(0.35)

        self._logoWidget.SetInteractor(self._widget)
        self._logoWidget.SetRepresentation(logoRepresentation)
        self._logoWidget.ProcessEventsOff()

        self.refresh()
        self._logoWidget.On()

        self.refresh()

    def _applyThemeBackground(self, *_):
        # VTK paints Background2 at the top and Background at the bottom
        from foamflow.view.theming.status_colors import token

        def rgb(h):
            h = h.lstrip('#')
            return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

        self._renderer.GradientBackgroundOn()
        self._renderer.SetBackground2(*rgb(token('viewport.top')))
        self._renderer.SetBackground(*rgb(token('viewport.bottom')))
        window = self._renderer.GetRenderWindow()
        if window is not None and self.isVisible():
            window.Render()

def _keepOverlaysNative(canvas) -> None:
    from foamflow.view.shell.native_overlays import keepOverlaysNative
    keepOverlaysNative(canvas)


# S6Bc: with a project open, the mouse on the canvas of the window whose
# viewport provider is attached runs operations: a click (pick)
# viewport.pick, the end of a camera move (orbit, pan, zoom: the style moves
# the camera, its EndInteractionEvent hands the placement it left)
# viewport.camera.set. With no project, for another canvas, while an
# operation runs, or when the operation is refused, the slots run as before.
def _viewportCanvas(widget) -> bool:
    """``widget`` is the render view the attached viewport provider acts on."""
    try:
        from foamflow.commands import session
        from foamflow.commands.shell import host
        from foamflow.coredb import coredb
        if not coredb.loaded() or session().depth:
            return False
        provider = host.attached('viewport')
        return provider is not None and provider._view() is widget
    except Exception:       # noqa: BLE001 - no addressable canvas: the slot's own path
        return False


def _mouseClickedRouted(self, x, y, controlKeyPressed):
    if _viewportCanvas(self):
        from foamflow.commands import execute
        res = execute('viewport.pick', {'x': int(x), 'y': int(y), 'add': bool(controlKeyPressed)})
        if res['ok']:
            return
        logger.debug('viewport.pick refused: %s', res['error'])
    return RenderingWidget._mouseClickedLocal(self, x, y, controlKeyPressed)


def _cameraMovedLocal(self, obj=None, event=None):
    """The camera move is done (the style moved the camera): nothing more."""
    return None


def _cameraMoved(self, obj=None, event=None):
    if not _viewportCanvas(self):
        return RenderingWidget._cameraMovedLocal(self, obj, event)
    from foamflow.commands import execute
    cam = self._renderer.GetActiveCamera()
    res = execute('viewport.camera.set', {'position': list(cam.GetPosition()),
                                          'focal_point': list(cam.GetFocalPoint()),
                                          'view_up': list(cam.GetViewUp())})
    if not res['ok']:
        logger.debug('viewport.camera.set refused: %s', res['error'])
        return RenderingWidget._cameraMovedLocal(self, obj, event)
    return None


def observeCameraMoves(widget):
    """Hand each finished camera move of ``widget``'s style to ``_cameraMoved``."""
    widget._style.AddObserver(vtkCommand.EndInteractionEvent, lambda obj, event: widget._cameraMoved(obj, event))


_RenderingWidgetInitLocal = RenderingWidget.__init__


def _renderingWidgetInit(self, parent: QWidget = None):
    _RenderingWidgetInitLocal(self, parent)
    observeCameraMoves(self)


_renderingWidgetInit.__wrapped__ = _RenderingWidgetInitLocal
RenderingWidget.__init__ = _renderingWidgetInit
RenderingWidget._mouseClickedLocal = RenderingWidget._mouseClicked
_mouseClickedRouted.__name__ = '_mouseClicked'
_mouseClickedRouted.__qualname__ = 'RenderingWidget._mouseClicked'
_mouseClickedRouted.__wrapped__ = RenderingWidget._mouseClickedLocal
RenderingWidget._mouseClicked = _mouseClickedRouted
RenderingWidget._cameraMovedLocal = _cameraMovedLocal
_cameraMoved.__wrapped__ = _cameraMovedLocal
RenderingWidget._cameraMoved = _cameraMoved


# FF-0753: the display-only clip plane follows actors added or shown after it
# was switched on.  Appended so no cited line moves (FF-H712).
def _clipNewActors(renderer, plane, mappers: list) -> None:
    props = renderer.GetViewProps()
    props.InitTraversal()
    for _ in range(props.GetNumberOfItems()):
        prop = props.GetNextProp()
        mapper = prop.GetMapper() if isinstance(prop, vtkActor) else None
        if mapper is not None and prop.GetVisibility() and mapper not in mappers:
            mapper.AddClippingPlane(plane)
            mappers.append(mapper)


def _dropClipObserver(view) -> None:
    tag = getattr(view, '_clipObserver', None)
    if tag is not None:
        view._renderer.RemoveObserver(tag)
        view._clipObserver = None


_RenderWindowInteractorInitLocal = RenderWindowInteractor.__init__


def _renderWindowInteractorInit(self, parent=None, **kw):
    """On a windowless Qt platform (offscreen, minimal) VTK gets no fake window handle."""
    _RenderWindowInteractorInitLocal(self, parent, **kw)
    gl_check.detachFromWindowlessPlatform(self._RenderWindow, QApplication.platformName())


_renderWindowInteractorInit.__wrapped__ = _RenderWindowInteractorInitLocal
RenderWindowInteractor.__init__ = _renderWindowInteractorInit


# ==== R11.14 A2.5 (FF-1115f, FF-1115h): no lag on screen ====================
# Appended so no register-cited line above moves (FF-H712).
#
# Render on demand: the canvas draws only when asked (QVTK's paint after
# refresh()/update(), or the interaction style's own frame); nothing draws
# while the view is idle.  Two additions:
#
# * First draw in blocks (draw_staging.FirstDrawStager): when the actors that
#   were never drawn add up to more than 5 M triangles, each frame uploads
#   about 1 M triangles more and asks for the next frame, so no single frame
#   holds the window (a whole 20 M surface took 0.37 s in one frame).
# * keepPicture(): while a time change applies its new data (one graphic after
#   the other, filters in between), refresh() draws nothing; the last picture
#   stays on screen and the new one is drawn once, complete, when the last
#   holder lets go.  The camera still moves (the interaction style draws its
#   own frames), so a long read never freezes the window.
import contextlib  # noqa: E402
import weakref  # noqa: E402

from foamflow.base.render.draw_staging import FirstDrawStager  # noqa: E402

_RenderingWidgetInitStaged = RenderingWidget.__init__


def _renderingWidgetInitA25(self, parent: QWidget = None):
    _RenderingWidgetInitStaged(self, parent)
    self._pictureHolds = 0
    refresh = weakref.WeakMethod(self.refresh)     # the renderer must not keep the view alive

    def nextFrame():
        method = refresh()
        if method is not None:
            method()
    self._stager = FirstDrawStager(self._renderer, nextFrame)


_renderingWidgetInitA25.__wrapped__ = _RenderingWidgetInitStaged
RenderingWidget.__init__ = _renderingWidgetInitA25
RenderingWidget._pictureHolds = 0
RenderingWidget._stager = None

_finalizeRenderWindowLocal = RenderingWidget.finalizeRenderWindow


def _finalizeRenderWindowA25(self):
    stager, self._stager = self._stager, None
    if stager is not None:
        stager.detach()
    _finalizeRenderWindowLocal(self)


_finalizeRenderWindowA25.__wrapped__ = _finalizeRenderWindowLocal
_finalizeRenderWindowA25.__name__ = 'finalizeRenderWindow'
_finalizeRenderWindowA25.__qualname__ = 'RenderingWidget.finalizeRenderWindow'
RenderingWidget.finalizeRenderWindow = _finalizeRenderWindowA25


_refreshLocal = RenderingWidget.refresh


def _refreshUnlessHeld(self):
    if self._pictureHolds > 0:
        self._pictureDirty = True      # drawn once when the last holder lets go
        return
    _refreshLocal(self)


_refreshUnlessHeld.__wrapped__ = _refreshLocal
_refreshUnlessHeld.__name__ = 'refresh'
_refreshUnlessHeld.__qualname__ = 'RenderingWidget.refresh'
RenderingWidget.refresh = _refreshUnlessHeld
RenderingWidget._pictureDirty = False


def _holdPicture(self) -> None:
    self._pictureHolds += 1


def _releasePicture(self) -> None:
    if self._pictureHolds <= 0:
        return
    self._pictureHolds -= 1
    if self._pictureHolds == 0 and self._pictureDirty:
        self._pictureDirty = False
        self.refresh()


@contextlib.contextmanager
def _keepPicture(self):
    """refresh() draws nothing until the block ends; then one frame if one was asked."""
    _holdPicture(self)
    try:
        yield self
    finally:
        _releasePicture(self)


def _pictureHeld(self) -> bool:
    return self._pictureHolds > 0


RenderingWidget.keepPicture = _keepPicture
RenderingWidget.isPictureHeld = _pictureHeld
RenderingWidget.firstDrawStager = lambda self: self._stager
# ==== end of the R11.14 A2.5 block ==========================================


# ==== R11.24 S: no 2 s render-window probe per view ==========================
# Appended so no register-cited line above moves (FF-H712).
#
# VTK 9.6's vtkRenderWindow() goes through the object factory, which on Windows
# tries the OpenGL window before it hands it out: it enumerates the driver's
# pixel formats (772 on the NVIDIA + AMD test PC). Measured 2.2-2.5 s per call,
# with the GIL held, on the GUI thread -- every viewport paid it once more on
# top of its own Initialize(), and the first one was most of the start-up
# "FoamFlow (Not Responding)". The class it hands out on a Windows desktop is
# vtkWin32OpenGLRenderWindow; constructing that class directly takes 0.00 s
# and gives the same window. FoamFlow's own OpenGL start-up gate
# (foamflow.base.render.gl_check) has already checked the driver in a child
# process. A VTK_DEFAULT_OPENGL_WINDOW override, a windowless Qt platform or a
# non-Windows system keeps the factory.
import os as _os  # noqa: E402

_RenderWindowInteractorInitFactory = RenderWindowInteractor.__init__


def directRenderWindow(platformName: str):
    """A vtkWin32OpenGLRenderWindow made without the factory's probe, or None
    when the factory should choose (not Windows, a windowless Qt platform, an
    explicit VTK_DEFAULT_OPENGL_WINDOW)."""
    if platform.system() != 'Windows' or _os.environ.get('VTK_DEFAULT_OPENGL_WINDOW'):
        return None
    if (platformName or '').lower() != 'windows':
        return None
    cls = getattr(vtkmodules.vtkRenderingOpenGL2, 'vtkWin32OpenGLRenderWindow', None)
    return cls() if cls is not None else None


def _renderWindowInteractorInitDirect(self, parent=None, **kw):
    if kw.get('rw') is None:
        try:
            rw = directRenderWindow(QApplication.platformName())
        except Exception:  # noqa: BLE001 - the factory makes the window as before
            logger.debug('direct render window not made; the VTK factory makes it', exc_info=True)
            rw = None
        if rw is not None:
            kw['rw'] = rw
    _RenderWindowInteractorInitFactory(self, parent, **kw)


_renderWindowInteractorInitDirect.__wrapped__ = _RenderWindowInteractorInitFactory
RenderWindowInteractor.__init__ = _renderWindowInteractorInitDirect
# ==== end of the R11.24 S block ===============================================

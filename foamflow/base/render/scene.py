# -*- coding: utf-8 -*-
"""SceneManager: renderer-level state for the Results 3D view.

Owns color bars, orientation triad, background presets, and display-item
registration. Mirror/periodic repeats create transform-copied actors that
share the source data (no duplication). No Qt imports.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from vtkmodules.vtkCommonCore import vtkLookupTable
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkCommonTransforms import vtkTransform
from vtkmodules.vtkInteractionWidgets import (vtkLogoRepresentation, vtkLogoWidget,
                                              vtkOrientationMarkerWidget)
from vtkmodules.vtkIOImage import vtkImageReader2Factory
from vtkmodules.vtkRenderingAnnotation import (vtkAxesActor,
                                               vtkScalarBarActor)
from vtkmodules.vtkRenderingCore import vtkActor, vtkRenderer, vtkTextActor

from foamflow.base.render.pipeline_item import DisplayItemBase
from foamflow.base.render import camera_lens
logger = logging.getLogger(__name__)
#: () -> (top, bottom) hex colours of the theme's own background, set by the view layer (this module knows no Qt)
defaultBackground: Optional[Callable] = None

BACKGROUND_PRESETS = {
    'default': {'gradient': True, 'color1': (0.32, 0.34, 0.43), 'color2': (0.75, 0.78, 0.82)},
    'gradient': {'gradient': True, 'color1': (0.32, 0.34, 0.43), 'color2': (0.75, 0.78, 0.82)},
    'default-gradient': {'gradient': True, 'color1': (0.32, 0.34, 0.43), 'color2': (0.75, 0.78, 0.82)},
    'white-paper': {'gradient': False, 'color1': (1.0, 1.0, 1.0), 'color2': (1.0, 1.0, 1.0)},
    'black': {'gradient': False, 'color1': (0.0, 0.0, 0.0), 'color2': (0.0, 0.0, 0.0)},
}


@dataclass
class RepeatConfig:
    """Mirror/periodic display repeats (G-F5)."""
    mirrorPlanes: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = None  # (origin, normal)
    periodicCount: int = 0
    periodicAxis: Tuple[float, float, float] = (0.0, 0.0, 1.0)
    periodicOrigin: Tuple[float, float, float] = (0.0, 0.0, 0.0)   # a point on the axis
    periodicAngleDeg: float = 0.0

    def __post_init__(self):
        if self.mirrorPlanes is None:
            self.mirrorPlanes = []


def _mirrorMatrix(origin, normal) -> vtkMatrix4x4:
    nx, ny, nz = normal
    norm = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    nx, ny, nz = nx / norm, ny / norm, nz / norm
    d = -(nx * origin[0] + ny * origin[1] + nz * origin[2])
    m = vtkMatrix4x4()
    vals = [
        1 - 2 * nx * nx, -2 * nx * ny, -2 * nx * nz, -2 * nx * d,
        -2 * nx * ny, 1 - 2 * ny * ny, -2 * ny * nz, -2 * ny * d,
        -2 * nx * nz, -2 * ny * nz, 1 - 2 * nz * nz, -2 * nz * d,
        0, 0, 0, 1,
    ]
    for r in range(4):
        for c in range(4):
            m.SetElement(r, c, vals[r * 4 + c])
    return m


class SceneManager:
    """Single-renderer scene management (multi-viewport arrives in R5-T6)."""

    def __init__(self, renderer: vtkRenderer, interactor=None):
        self._renderer = renderer
        self._interactor = interactor
        self._items: Dict[str, DisplayItemBase] = {}
        self._repeatActors: List[vtkActor] = []
        self._repeatConfig = RepeatConfig()

        self._scalarBar: Optional[vtkScalarBarActor] = None
        self._timeStamp: Optional[vtkTextActor] = None
        self._axesWidget: Optional[vtkOrientationMarkerWidget] = None
        self._textAnnotations: Dict[str, vtkTextActor] = {}
        self._scaleRuler = None                 # base/render/scale_ruler.ScaleRuler, on first use
        self._logoWidget: Optional[vtkLogoWidget] = None
        self._layout = '1'
        self._linkedCameras = True
        self._extraRenderers: List[vtkRenderer] = []
        self._viewportCopies: Dict[Tuple[int, str, int], vtkActor] = {}
        self._primaryViewportActors = set()

    def renderer(self) -> vtkRenderer:
        return self._renderer

    def renderers(self) -> List[vtkRenderer]:
        return [self._renderer] + list(self._extraRenderers)

    # ------------------------------------------------------------------ #
    # items
    # ------------------------------------------------------------------ #
    def addItem(self, key: str, item: DisplayItemBase):
        if key in self._items:
            self.removeItem(key)
        item.build()
        for actor in item.actors():
            self._renderer.AddActor(actor)
        self._items[key] = item
        self._rebuildRepeats()

    def removeItem(self, key: str):
        item = self._items.pop(key, None)
        if item is None:
            return
        for actor in item.actors():
            self._renderer.RemoveActor(actor)
        self._rebuildRepeats()

    # ------------------------------------------------------------------ #
    # multi-viewport
    # ------------------------------------------------------------------ #
    def setLayout(self, layout: str = '1', linkedCameras: bool = True):
        layouts = {
            '1': [(0.0, 0.0, 1.0, 1.0)],
            '2h': [(0.0, 0.5, 1.0, 1.0), (0.0, 0.0, 1.0, 0.5)],
            '2v': [(0.0, 0.0, 0.5, 1.0), (0.5, 0.0, 1.0, 1.0)],
            '4': [(0.0, 0.5, 0.5, 1.0), (0.5, 0.5, 1.0, 1.0),
                  (0.0, 0.0, 0.5, 0.5), (0.5, 0.0, 1.0, 0.5)],
        }
        layout = layout if layout in layouts else '1'
        window = self._renderer.GetRenderWindow()
        if window is None:
            return

        for actor in self._viewportCopies.values():
            for renderer in self._extraRenderers:
                renderer.RemoveActor(actor)
        self._viewportCopies.clear()

        for renderer in self._extraRenderers:
            window.RemoveRenderer(renderer)
        self._extraRenderers.clear()

        rects = layouts[layout]
        self._renderer.SetViewport(*rects[0])
        primaryCamera = self._renderer.GetActiveCamera()
        for rect in rects[1:]:
            renderer = vtkRenderer()
            renderer.SetViewport(*rect)
            renderer.SetBackground(*self._renderer.GetBackground())
            renderer.SetBackground2(*self._renderer.GetBackground2())
            if self._renderer.GetGradientBackground():
                renderer.GradientBackgroundOn()
            else:
                renderer.GradientBackgroundOff()
            if linkedCameras:
                renderer.SetActiveCamera(primaryCamera)
            window.AddRenderer(renderer)
            self._extraRenderers.append(renderer)
        self._layout = layout
        self._linkedCameras = linkedCameras

    def layout(self) -> str:
        return self._layout

    def viewportCount(self) -> int:
        return len(self.renderers())

    def syncViewportActors(self, actorMap: Dict[str, List[vtkActor]],
                           matrix: Dict[str, List[bool]] = None):
        """Apply per-viewport item visibility for DisplayControl actors."""
        matrix = matrix or {}
        renderers = self.renderers()

        for actors in actorMap.values():
            for actor in actors:
                self._renderer.RemoveActor(actor)
        for actor in list(self._primaryViewportActors):
            self._renderer.RemoveActor(actor)
        self._primaryViewportActors.clear()
        for actor in self._viewportCopies.values():
            for renderer in self._extraRenderers:
                renderer.RemoveActor(actor)
        self._viewportCopies.clear()

        for key, actors in actorMap.items():
            flags = list(matrix.get(key, [True] * len(renderers)))
            if len(flags) < len(renderers):
                flags.extend([True] * (len(renderers) - len(flags)))
            for rendererIndex, renderer in enumerate(renderers):
                if not flags[rendererIndex]:
                    continue
                if rendererIndex == 0:
                    for actor in actors:
                        renderer.AddActor(actor)
                        self._primaryViewportActors.add(actor)
                else:
                    for actorIndex, actor in enumerate(actors):
                        copy = _followingCopy(actor, self._viewportCopies.values)
                        renderer.AddActor(copy)
                        self._viewportCopies[(rendererIndex, key, actorIndex)] = copy
        self._rebuildRepeats()      # FF-0752: DisplayControl actors repeat too

    def item(self, key: str) -> Optional[DisplayItemBase]:
        return self._items.get(key)

    def items(self) -> Dict[str, DisplayItemBase]:
        return dict(self._items)

    def updateTime(self, timeValue: float):
        for item in self._items.values():
            try:
                item.updateTime(timeValue)
            except Exception:
                logger.exception('updateTime failed for item %s', item.name)

    # ------------------------------------------------------------------ #
    # color bar
    # ------------------------------------------------------------------ #
    def showScalarBar(self, lut: vtkLookupTable, title: str = '',
                      horizontal: bool = False, labels: int = 5,
                      fmt: str = '%-#6.5g'):
        self.hideScalarBar()
        bar = vtkScalarBarActor()
        bar.SetLookupTable(lut)
        bar.SetTitle(title)
        bar.SetNumberOfLabels(max(2, labels))
        _labelfmt.dress(bar, fmt)
        if horizontal:
            bar.SetOrientationToHorizontal()
            bar.SetPosition(0.2, 0.05)
            bar.SetWidth(0.6)
            bar.SetHeight(0.08)
        else:
            bar.SetOrientationToVertical()
            bar.SetPosition(0.88, 0.15)
            bar.SetWidth(0.08)
            bar.SetHeight(0.7)
        self._renderer.AddActor2D(bar)
        self._scalarBar = bar

    def hideScalarBar(self):
        if self._scalarBar is not None:
            self._renderer.RemoveActor2D(self._scalarBar)
            self._scalarBar = None

    # ------------------------------------------------------------------ #
    # annotations
    # ------------------------------------------------------------------ #
    def setTimeStamp(self, text: Optional[str]):
        if self._timeStamp is None and text:
            ta = vtkTextActor()
            ta.GetTextProperty().SetFontSize(14)
            ta.SetPosition(10, 10)
            self._renderer.AddActor2D(ta)
            self._timeStamp = ta
        if self._timeStamp is not None:
            if text:
                self._timeStamp.SetInput(text)
                self._timeStamp.SetVisibility(True)
            else:
                self._timeStamp.SetVisibility(False)

    def addTextAnnotation(self, key: str, text: str, pos=(0.05, 0.9),
                          fontSize: int = 18):
        actor = self._textAnnotations.get(key)
        if actor is None:
            actor = vtkTextActor()
            actor.GetTextProperty().SetFontSize(int(fontSize))
            actor.GetTextProperty().SetColor(1.0, 1.0, 1.0)
            self._renderer.AddActor2D(actor)
            self._textAnnotations[key] = actor
        actor.SetInput(text)
        actor.SetPosition(float(pos[0]), float(pos[1]))
        actor.SetVisibility(bool(text))

    def clearTextAnnotations(self):
        for actor in self._textAnnotations.values():
            self._renderer.RemoveActor2D(actor)
        self._textAnnotations.clear()

    def showScaleRuler(self, on: bool = True):
        if on and self._scaleRuler is None:
            from foamflow.base.render.scale_ruler import ScaleRuler     # RG-109: inside the free area
            self._scaleRuler = ScaleRuler(self._renderer)
        if self._scaleRuler is not None:
            self._scaleRuler.SetVisibility(1 if on else 0)
            self._scaleRuler.update()

    def setLogoOverlay(self, imagePath: Optional[str], corner: str = 'bottom-right'):
        if self._logoWidget is not None:
            self._logoWidget.Off()
            self._logoWidget = None
        if not imagePath or self._interactor is None:
            return

        reader = vtkImageReader2Factory.CreateImageReader2(str(imagePath))
        if reader is None:
            logger.warning('No VTK image reader for logo %s', imagePath)
            return
        reader.SetFileName(str(imagePath))
        reader.Update()

        rep = vtkLogoRepresentation()
        rep.SetImage(reader.GetOutput())
        positions = {
            'top-left': (0.02, 0.88, 0.16, 0.10),
            'top-right': (0.82, 0.88, 0.16, 0.10),
            'bottom-left': (0.02, 0.02, 0.16, 0.10),
            'bottom-right': (0.82, 0.02, 0.16, 0.10),
        }
        x, y, w, h = positions.get(corner, positions['bottom-right'])
        rep.SetPosition(x, y)
        rep.SetPosition2(w, h)
        rep.GetImageProperty().SetOpacity(0.85)

        widget = vtkLogoWidget()
        widget.SetInteractor(self._interactor)
        widget.SetRepresentation(rep)
        widget.ProcessEventsOff()
        widget.On()
        self._logoWidget = widget

    def showOrientationAxes(self, show: bool = True):
        if show and self._axesWidget is None and self._interactor is not None:
            axes = vtkAxesActor()
            widget = vtkOrientationMarkerWidget()
            widget.SetOrientationMarker(axes)
            widget.SetInteractor(self._interactor)
            widget.SetViewport(0.0, 0.0, 0.18, 0.18)
            widget.EnabledOn()
            widget.InteractiveOff()
            self._axesWidget = widget
        elif self._axesWidget is not None:
            self._axesWidget.SetEnabled(1 if show else 0)

    # ------------------------------------------------------------------ #
    # background
    # ------------------------------------------------------------------ #
    def applyBackgroundPreset(self, name: str):
        preset = BACKGROUND_PRESETS.get(name)
        self._renderer._ffBackground = None if name == 'default' else name      # a theme change leaves a chosen one
        if name == 'default' and defaultBackground is not None:
            self.applyThemeBackground(*defaultBackground())      # RG-113: the first background, not a grey one
            return
        if not preset:
            return
        self._renderer.SetBackground(*preset['color1'])
        self._renderer.SetBackground2(*preset['color2'])
        if preset['gradient']:
            self._renderer.GradientBackgroundOn()
        else:
            self._renderer.GradientBackgroundOff()

    def applyThemeBackground(self, topHex: str, bottomHex: str):
        """Apply a gradient viewport background from theme colors (hex strings).

        Colors are supplied by the view layer (theme tokens) so that base/render
        stays decoupled from the theming module. Applies to every renderer so all
        viewports — including results graphics scenes — stay consistent.
        """
        def rgb(h: str):
            h = h.lstrip('#')
            return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)

        top, bottom = rgb(topHex), rgb(bottomHex)
        for renderer in self.renderers():
            # VTK gradient paints Background2 at top, Background at bottom.
            renderer.SetBackground2(*top)
            renderer.SetBackground(*bottom)
            renderer.GradientBackgroundOn()
        window = self._renderer.GetRenderWindow()
        if window is not None:
            window.Render()

    # ------------------------------------------------------------------ #
    # camera helpers (V-1, V-2)
    # ------------------------------------------------------------------ #
    _STD_VIEWS = {
        '+x': ((1, 0, 0), (0, 0, 1)), '-x': ((-1, 0, 0), (0, 0, 1)),
        '+y': ((0, 1, 0), (0, 0, 1)), '-y': ((0, -1, 0), (0, 0, 1)),
        '+z': ((0, 0, 1), (0, 1, 0)), '-z': ((0, 0, -1), (0, 1, 0)),
        'iso': ((1, 1, 1), (0, 0, 1)),
    }

    def setStandardView(self, key: str):
        view = self._STD_VIEWS.get(key.lower())
        if not view:
            return
        cam = self._renderer.GetActiveCamera()
        fp = cam.GetFocalPoint()
        dist = cam.GetDistance()
        direction, up = view
        norm = math.sqrt(sum(c * c for c in direction))
        cam.SetPosition(fp[0] + dist * direction[0] / norm,
                        fp[1] + dist * direction[1] / norm,
                        fp[2] + dist * direction[2] / norm)
        cam.SetViewUp(*up)
        (camera_lens.leaveStraightView if key.lower() == 'iso' else camera_lens.enterStraightView)(cam)
        self._renderer.ResetCameraClippingRange()

    def fitView(self):
        self._renderer.ResetCamera()

    def setParallelProjection(self, parallel: bool):
        camera_lens.chooseProjection(self._renderer.GetActiveCamera(), parallel)

    def serializeCamera(self) -> dict:
        cam = self._renderer.GetActiveCamera()
        turning = {} if getattr(cam, '_ffStraight', None) is None else {'userParallel': camera_lens.userParallel(cam)}
        return {
            **turning,      # a straight view drawn flat: the projection that comes back when it is turned
            'position': camera_lens.userPosition(cam),
            'focalPoint': cam.GetFocalPoint(),
            'viewUp': cam.GetViewUp(),
            'parallel': bool(cam.GetParallelProjection()),
            'parallelScale': cam.GetParallelScale(),
        }

    def restoreCamera(self, data: dict):
        cam = self._renderer.GetActiveCamera()
        camera_lens.releaseWideLens(cam)
        cam._ffStraight = None
        cam.SetPosition(*data['position'])
        cam.SetFocalPoint(*data['focalPoint'])
        cam.SetViewUp(*data['viewUp'])
        cam.SetParallelProjection(1 if data.get('parallel') else 0)
        if 'parallelScale' in data:
            cam.SetParallelScale(data['parallelScale'])
        if 'userParallel' in data:
            cam._ffStraight = (bool(data['userParallel']), tuple(cam.GetDirectionOfProjection()))
        self._renderer.ResetCameraClippingRange()

    # ------------------------------------------------------------------ #
    # mirror / periodic repeats (G-F5)
    # ------------------------------------------------------------------ #
    def setRepeats(self, cfg: RepeatConfig):
        self._repeatConfig = cfg
        self._rebuildRepeats()

    def _rebuildRepeats(self):
        for actor in self._repeatActors:
            self._renderer.RemoveActor(actor)
        self._repeatActors.clear()

        cfg = self._repeatConfig
        transforms = []

        for origin, normal in cfg.mirrorPlanes:
            origin, normal = repeatVector(origin), repeatVector(normal, nonZero=True)
            if origin is None or normal is None:    # SCN-06: a bad stored value
                logger.warning('mirror repeat ignored: origin and a non-zero '
                               'normal must be three finite numbers')
                continue
            t = vtkTransform()
            t.SetMatrix(_mirrorMatrix(origin, normal))
            transforms.append(t)

        axis = repeatVector(cfg.periodicAxis, nonZero=True)
        if cfg.periodicCount > 0 and cfg.periodicAngleDeg and axis is None:
            logger.warning('periodic repeats ignored: the axis must be three '
                           'finite numbers, not all zero (%r)', cfg.periodicAxis)
        elif cfg.periodicCount > 0 and cfg.periodicAngleDeg:
            for i in range(1, cfg.periodicCount + 1):
                t = vtkTransform()
                pivot = repeatVector(cfg.periodicOrigin) or (0.0, 0.0, 0.0)
                t.Translate(*pivot)
                t.RotateWXYZ(cfg.periodicAngleDeg * i, *axis)
                t.Translate(*(-v for v in pivot))
                transforms.append(t)

        if not transforms:
            return

        # FF-0752: scene items AND the DisplayControl actors of the primary view.
        for srcActor in _repeatSources(self):
            if isinstance(srcActor, vtkActor):        # a volume has no actor copy
                for t in transforms:
                    copy = _followingCopy(srcActor, lambda: self._repeatActors)
                    copy.SetUserTransform(t)          # shares mapper/data
                    self._renderer.AddActor(copy)
                    self._repeatActors.append(copy)

from foamflow.base.render import label_format as _labelfmt  # noqa: E402


def repeatVector(value, nonZero: bool = False):
    """``value`` as a tuple of three finite floats, else None (SCN-06/07).

    ``nonZero`` also rejects the zero vector (a mirror normal or a rotation
    axis has no direction then).
    """
    try:
        vec = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        return None
    if len(vec) != 3 or not all(math.isfinite(v) for v in vec):
        return None
    if nonZero and not any(vec):
        return None
    return vec


def _repeatSources(manager: SceneManager) -> list:
    """The actors a mirror/periodic repeat copies (FF-0752): every scene item
    actor, then every DisplayControl actor shown in the primary viewport."""
    sources = [a for item in manager._items.values() for a in item.actors()]
    sources += [a for a in manager._primaryViewportActors if a not in sources]
    return sources


def _followingCopy(src: vtkActor, live) -> vtkActor:
    """A ShallowCopy of ``src`` whose visibility follows ``src`` (FF-0752).

    The copy shares mapper and property, so data and colour follow by
    themselves; visibility is actor-level, so an observer on ``src`` copies
    it over. ``live()`` returns the collection the copy is kept in; once the
    copy has left it the observer removes itself.
    """
    # ShallowCopy makes the copy's shader property; without the OpenGL2
    # factory overrides vtkShaderProperty.New() is null and VTK crashes
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
    copy = vtkActor()
    copy.ShallowCopy(src)
    tag = []

    def follow(obj, _event):
        if not any(c is copy for c in live()):
            obj.RemoveObserver(tag[0])
        elif copy.GetVisibility() != obj.GetVisibility():
            copy.SetVisibility(obj.GetVisibility())

    tag.append(src.AddObserver('ModifiedEvent', follow))
    return copy


# ==== R11.14 win tail block: late display-item changes draw themselves ==============================
# Appended so no register-cited line above moves.  A server-mode zone shell (ZoneSource) arrives after
# ``build``; the item calls ``onShellChanged`` and the scene asks its view for a frame.
def _setRenderHook(self, hook: Optional[Callable[[], None]]):
    """How a late change asks for a frame: the view's render on demand.  None:
    the render window renders at once."""
    self._renderHook = hook


def _requestRender(self):
    """A display item changed after it was built: draw it.  A closed view is skipped."""
    hook = getattr(self, '_renderHook', None)
    try:
        if hook is not None:
            hook()
            return
        window = self._renderer.GetRenderWindow()
        if window is not None:
            window.Render()
    except Exception:   # noqa: BLE001 - a closed view has nothing to draw
        logger.debug('scene: late render skipped', exc_info=True)


def _itemChanged(self, item):
    if any(i is item for i in self._items.values()):
        self._renderer.ResetCameraClippingRange()
        self.requestRender()


_addItemBase = SceneManager.addItem


def _addItemWithHook(self, key: str, item: DisplayItemBase):
    if hasattr(item, 'onShellChanged') and item.onShellChanged is None:
        item.onShellChanged = self._itemChanged
    _addItemBase(self, key, item)


SceneManager.setRenderHook = _setRenderHook
SceneManager.requestRender = _requestRender
SceneManager._itemChanged = _itemChanged
SceneManager.addItem = _addItemWithHook
# ==== end of the R11.14 win tail block ===============================================================

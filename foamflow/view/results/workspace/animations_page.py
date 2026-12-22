#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-28 / WP-I: the Animations page (recipes, recordings found in the case).

Recipes (time playback, orbit, camera path) are edited here and saved with
the project (``FileDB`` text key ``ResultsAnimations``).  Render DRIVES the
existing ``VideoRecorder`` (``animations_render.RecipeRecorder``) frame by
frame: the backend moves the time / camera, applies the recipe's graphics,
legend, time stamp and background to the live scene, the recorder grabs and
encodes, and everything is restored afterwards.  Preview runs the same frames
in the viewport without a file.  Recordings come from ``MediaService`` (no
disk discovery in this view).
"""
from __future__ import annotations

import inspect
import json
import logging
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Callable, Optional
from PySide6.QtCore import Qt, QTimer, Signal, QObject, QUrl, QSize
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget)

logger = logging.getLogger(__name__)

RECIPE_TYPES = (('time', 'Time playback'), ('orbit', 'Orbit'),
                ('camera', 'Camera path'), ('sweep', 'Section sweep'))
ORBIT_FRAMES_PER_TURN_PER_FPS = 8        # mockup aFrames(): turns * fps * 8
VIDEO_KINDS = ('video/mp4', 'video/webm', 'video/x-msvideo', 'image/gif', 'image/sequence')
VIDEO_SUFFIXES = ('.mp4', '.webm', '.avi', '.gif')
RECORDER_KEYS = ('fps', 'scale', 'quality', 'bitrate', 'loop', 'offscreen',
                 'maxFrames')
STORE_KEY = 'ResultsAnimations'
TYPE_LABELS = dict(RECIPE_TYPES, recording='Screen recording')
FPS_CHOICES = (12, 24, 25, 30, 60)
STEP_CHOICES = (1, 2, 5, 10)
BITRATE_CHOICES = (0, 4, 8, 16, 32)       # Mbit/s; 0 = Automatic
MULTIPLIERS = (1, 2, 3, 4)
CAMERA_MODES = (('fixed', 'Fixed (current view)'),
                ('follow', 'Follow the selected patch'),
                ('live', 'As recorded'))
BACKGROUNDS = (('screen', 'As on screen'), ('white', 'White'),
               ('transparent', 'Transparent (PNG frames)'))
CAMERA_PATH_DURATION = 4.0               # CameraAnimationDialog's default
THUMB = QSize(132, 74)


# ---------------------------------------------------------------------- #
# pure helpers
# ---------------------------------------------------------------------- #
def clampRange(start: int, end: int, count: int) -> tuple[int, int]:
    """1-based inclusive frame range clamped to ``1..count`` and ordered.
    ``(0, 0)`` when there are no times."""
    if count <= 0:
        return 0, 0
    a = max(1, min(int(start), count))
    b = max(1, min(int(end), count))
    return (a, b) if a <= b else (b, a)


def frameIndices(count: int, start: int, end: int, step: int = 1) -> list[int]:
    """0-based indices into the time list for a 1-based frame window."""
    a, b = clampRange(start, end, count)
    if a == 0:
        return []
    return list(range(a - 1, b, max(1, int(step))))


def timeIndices(times, tFrom=None, tTo=None, step: int = 1) -> list[int]:
    """Indices of the written times inside ``[tFrom, tTo]`` (seconds; None is
    the first / last time), every ``step``-th one."""
    values = [float(t) for t in times]
    if not values:
        return []
    lo = values[0] if tFrom is None else float(tFrom)
    hi = values[-1] if tTo is None else float(tTo)
    if lo > hi:
        lo, hi = hi, lo
    eps = 1e-9 * max(1.0, abs(lo), abs(hi))
    picked = [i for i, t in enumerate(values) if lo - eps <= t <= hi + eps]
    return picked[::max(1, int(step))]


def outputWindow(total: int, f0: int, f1: int) -> range:
    """The output's "Frames f0 to f1 of total" window (0-based, f1 exclusive;
    ``f1 <= 0`` means up to the last frame)."""
    total = max(0, int(total))
    a = max(0, min(int(f0), total))
    b = total if int(f1) <= 0 else max(0, min(int(f1), total))
    if b < a:
        a, b = b, a
    return range(a, b)


@dataclass
class AnimationRecipe:
    id: str = 'anim1'
    type: str = 'time'
    # --- VideoRecorder settings (keyword names match the recorder) ---
    fps: float = 24.0
    scale: int = 1                       # size multiplier
    quality: int = 85
    bitrate: int = 0                     # kbit/s, 0 = automatic
    loop: bool = True
    offscreen: bool = True
    maxFrames: int = 0
    # --- recipe ---
    fmt: str = 'mp4'
    step: int = 1
    turns: float = 1.0
    sweepSteps: int = 60                 # section sweep: planes (SCN-28)
    folder: str = ''
    name: str = '{id}'
    graphics: list = field(default_factory=list)
    camera: str = 'fixed'
    timeFrom: Optional[float] = None
    timeTo: Optional[float] = None
    resolution: str = 'view'
    background: str = 'screen'
    legend: bool = True
    stamp: bool = True
    f0: int = 0
    f1: int = 0
    rendered: str = ''                   # the film last made from it (RG-91)

    def recorderSettings(self) -> dict:
        return {key: getattr(self, key) for key in RECORDER_KEYS}

    def frameSettings(self) -> dict:
        """The two ``RecipeRecorder`` extras: final size and transparency."""
        from .animations_render import resolutionSize
        size = resolutionSize(self.resolution)
        mult = max(1, int(self.scale))
        return {'size': (size[0] * mult, size[1] * mult) if size else None,
                'transparent': self.background == 'transparent'
                and self.fmt == 'png'}

    def fileStem(self, fieldName: str = '') -> str:
        stem = self.name.replace('{id}', self.id).replace('{field}', fieldName)
        return stem.strip() or self.id

    def outputPath(self, fieldName: str = '') -> Optional[Path]:
        if not self.folder:
            return None
        from .animations_render import suffixFor
        return Path(self.folder) / (self.fileStem(fieldName)
                                    + suffixFor(self.fmt))

    def orbitFrames(self) -> int:
        return max(1, int(round(self.turns * self.fps
                                * ORBIT_FRAMES_PER_TURN_PER_FPS)))

    def toDict(self) -> dict:
        return asdict(self)

    @classmethod
    def fromDict(cls, data: dict) -> 'AnimationRecipe':
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in dict(data).items() if k in names})


# ---------------------------------------------------------------------- #
# persistence: with the project (FileDB, saved by File > Save)
# ---------------------------------------------------------------------- #
class ProjectStore:
    """Recipes as JSON text in the project's ``configuration.h5``."""

    @staticmethod
    def _project():
        try:
            from foamflow.coredb.project import Project
            return Project.instance() if Project.loaded() else None
        except Exception:
            return None

    def key(self) -> Optional[str]:
        project = self._project()
        try:
            return str(project.path) if project is not None else None
        except Exception:
            return None

    def load(self) -> list:
        project = self._project()
        if project is None:
            return []
        try:   # FA-A66-4: getText is None when nothing is stored; an error is not "none"
            text = project.fileDB().getText(STORE_KEY)
        except Exception as exc:
            raise ValueError(f'the stored animations could not be read: {exc}') from exc
        if not text:
            return []
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError(f'the stored animations are not readable JSON: {exc}') from exc
        return list(data.get('recipes', [])) if isinstance(data, dict) else []

    def save(self, recipes: list) -> bool:
        project = self._project()
        if project is None:
            return False
        project.fileDB().putText(STORE_KEY, json.dumps(
            {'version': 1, 'recipes': recipes}))
        return True


# ---------------------------------------------------------------------- #
# backend (viewport side); the default resolves from the workspace
# ---------------------------------------------------------------------- #
class WorkspaceBackend:
    """Adapter over the workspace's Results canvas, its TimeController, the
    shared VisibilityModel and the scene's legend / stamp / background."""

    def __init__(self, workspace):
        self._workspace = workspace
        self._state: dict = {}
        self._refs: dict = {}

    def _view(self):
        viewport = getattr(self._workspace, '_viewport', None)
        try:
            return viewport.currentView() if viewport is not None else None
        except Exception:
            return None

    def _controller(self):
        view = self._view()
        getter = getattr(view, 'timeController', None)
        try:
            return getter() if getter is not None else None
        except Exception:
            logger.debug('animations: no time controller', exc_info=True)
            return None

    def _renderer(self):
        try:
            return self._view()._view.renderer()
        except Exception:
            return None

    def _scene(self):
        return getattr(self._view(), '_sceneManager', None)

    def _graphic(self):
        controller = self._controller()
        graphic = controller.graphic() if controller is not None else None
        return graphic or getattr(self._view(), '_graphic', None)

    def times(self) -> list:
        controller = self._controller()
        if controller is not None:
            found = controller.times()
        else:                   # RG-28: the times are the case's, whether a graphic is shown or not
            from foamflow.view.results.graphics import time_toolbar
            try:
                found = time_toolbar._availableTimes()
            except Exception:   # noqa: BLE001 - no case open
                logger.debug('animations: no written times', exc_info=True)
                found = []
        out = []
        for t in found:
            try:
                out.append(float(t))
            except (TypeError, ValueError):
                continue
        return out

    def showsGraphic(self) -> bool:
        """Something on the canvas changes with time."""
        return self._controller() is not None

    def renderWindow(self):
        renderer = self._renderer()
        return renderer.GetRenderWindow() if renderer is not None else None

    def windowSize(self) -> tuple:
        window = self.renderWindow()
        try:
            return tuple(window.GetSize()) if window is not None else (0, 0)
        except Exception:
            return (0, 0)

    def fieldName(self) -> str:
        graphic = self._graphic()
        if graphic is None:
            return ''
        name = getattr(graphic, 'fieldDisplayName', '') or ''
        if not name:
            value = getattr(graphic, 'field', '')
            name = str(getattr(value, 'codeName', '') or getattr(value, 'name', '') or '')
        return name

    def graphics(self) -> list:
        """``(key, label, visible)`` for every Graphics object with an eye."""
        model = getattr(self._workspace, 'visibilityModel', None)
        try:
            model = model() if model is not None else None
        except Exception:
            model = None
        if model is None:
            return []
        from .results_object import ResultsCategory
        out, self._refs = [], {}
        for ref in model.trackedRefs():
            if ref.category is not ResultsCategory.GRAPHICS or not model.hasEye(ref):
                continue
            # FA-A53-5: keyed by the graphic's uid, so a rename does not drop it from a recipe
            key = str(ref.owner_uid) if getattr(ref, 'owner_uid', None) is not None else ref.title
            if key in self._refs:
                continue
            self._refs[key] = (model, ref)
            try:
                visible = bool(model.isVisible(ref))
            except Exception:
                visible = False
            out.append((key, ref.title, visible))
        return out

    def namedViews(self) -> dict:
        graphic = self._graphic()
        try:
            return json.loads((graphic.renderOptions or {}).get('views.named', '{}') or '{}')
        except Exception:
            return {}

    def cameraDuration(self) -> float:
        graphic = self._graphic()
        try:
            return float(graphic.renderOptions.get('camera.duration', CAMERA_PATH_DURATION))
        except Exception:
            return CAMERA_PATH_DURATION

    def cameraAnimator(self, fps: float):
        views = self.cameraKeyViews()       # FF-0757: the stored path, in its order
        if len(views) < 2:
            return None
        from foamflow.base.render.animation import CameraAnimator, CameraKeyframe
        keyframes = [CameraKeyframe(name, camera) for name, camera in views]
        return CameraAnimator(keyframes, self.cameraDuration(), fps)

    def cameraKeyViews(self) -> list:
        """[(name, camera)] the camera animation flies through (FF-0757): the
        key views Scenes > Camera animation stored (camera.keyViews), in the
        order chosen there; without a stored path of two or more views, every
        named view by name (the path before Scenes stored one)."""
        graphic = self._graphic()
        try:
            stored = json.loads((graphic.renderOptions or {}).get('camera.keyViews', '[]') or '[]')
            path = [(str(name), camera) for name, camera in stored if isinstance(camera, dict)]
        except Exception:
            path = []
        if len(path) >= 2:
            return path
        views = self.namedViews()
        return [(name, views[name]) for name in sorted(views)]

    # ---- one render ----------------------------------------------------- #
    def begin(self, recipe, plan):
        from .animations_render import cameraState
        s = self._state = {}
        matched = []
        if recipe.graphics:
            self.graphics()
            # a recipe saved before uid keys holds titles: still honoured
            matched = [key for key, (model, ref) in self._refs.items()
                       if key in recipe.graphics or ref.title in recipe.graphics]
            if not matched:         # before anything is changed: the render does not start
                raise LookupError('None of the graphics chosen for this animation exists any '
                                  'more (deleted, or renamed in an old recipe): choose them again.')
        view = self._view()
        renderer = self._renderer()
        controller = self._controller()
        if controller is not None and recipe.type == 'time':
            controller.pause()
        if renderer is not None:
            camera = renderer.GetActiveCamera()
            s['camera'] = cameraState(camera)
            s['parallelScale'] = camera.GetParallelScale()
        if recipe.type == 'camera':
            s['animator'] = self.cameraAnimator(recipe.fps)
            if s['animator'] is None:
                raise ValueError('A camera path needs at least two saved views '
                                 '(Scene Tools › Camera animation).')
        if recipe.type == 'orbit':
            s['orbitTotal'] = recipe.orbitFrames()
        if recipe.type == 'sweep':
            s['sweep'] = self._beginSectionSweep(recipe)
        if view is not None and hasattr(view, 'setLegendsVisible'):
            s['legend'] = bool(getattr(view, '_legendsVisible', True))
            view.setLegendsVisible(bool(recipe.legend))
        scene = self._scene()
        if scene is not None and recipe.background == 'white':
            from foamflow.view.results.graphics import scene_tools
            s['background'] = scene_tools._snapshotBackground(scene)
            for r in scene_tools._backgroundRenderers(scene):
                r.SetBackground(1.0, 1.0, 1.0)
                r.GradientBackgroundOff()
        changed = False
        if recipe.graphics:
            s['visibility'] = []
            for key, (model, ref) in self._refs.items():
                want = key in matched
                was = bool(model.isVisible(ref))
                if was != want:                 # restored by end()
                    s['visibility'].append((model, ref, was))
                    model.setVisible(ref, want)
                    changed = True
        if recipe.type == 'time':
            return self._beginTimes(changed) if self._wantsOneRange() or changed else None
        return _settle() if changed else None

    def _wantsOneRange(self) -> bool:
        from foamflow.view.results.graphics import time_playback
        controller = self._controller()
        return (controller is not None and len(controller.times()) > 1
                and time_playback.choice(self._graphic()) == time_playback.ALL_TIMES)

    async def _beginTimes(self, changed) -> None:
        """RG-97: one colour range over all times for the film, as while playing."""
        from foamflow.view.results.graphics import time_playback
        if changed:
            await _settle()
        state, controller = self._state, self._controller()
        if controller is None or not self._wantsOneRange():
            return
        oneRange = time_playback.PlaybackRange()
        await oneRange.hold(time_playback.shownGraphics(self._view()), controller.times())
        if state is self._state:
            state['oneRange'] = oneRange
        else:                       # ended meanwhile
            oneRange.release()

    def prepareFrame(self, recipe, k, plan):
        """Position the scene for frame ``k``; may return an awaitable."""
        from .animations_render import orbitAboutZ
        p = plan[k]
        renderer = self._renderer()
        if recipe.type == 'sweep':
            sectionSweepFrame(self._state['sweep'], p)
            return None
        if recipe.type == 'time':
            controller = self._controller()
            if controller is None:      # RG-28: never a film of one standing picture
                raise ValueError('Show a graphic first: nothing in the view changes with time.')
            controller.setIndex(p)
            return controller.applyTime(controller.times()[p])
        if renderer is None:
            return None
        camera = renderer.GetActiveCamera()
        if recipe.type == 'orbit':
            total = self._state.get('orbitTotal') or recipe.orbitFrames()
            orbitAboutZ(camera, self._state['camera'],
                        360.0 * recipe.turns * p / total)
        elif recipe.type == 'camera':
            self._state['animator'].applyFrame(camera, p)
        renderer.ResetCameraClippingRange()
        return None

    def beforeCapture(self, recipe, k, plan) -> None:
        """Camera mode and time stamp for the frame about to be grabbed."""
        from .animations_render import applyCameraState, followBounds
        renderer = self._renderer()
        if renderer is not None and recipe.type == 'time':
            camera = renderer.GetActiveCamera()
            if recipe.camera == 'fixed' and 'camera' in self._state:
                applyCameraState(camera, self._state['camera'])
            elif recipe.camera == 'follow':
                followBounds(camera, renderer.ComputeVisiblePropBounds())
            renderer.ResetCameraClippingRange()
        scene = self._scene()
        if scene is not None and hasattr(scene, 'setTimeStamp'):
            scene.setTimeStamp(self.stampText() if recipe.stamp else None)

    def stampText(self) -> str:
        controller = self._controller()
        t = controller.currentTime() if controller is not None else None
        try:
            from foamflow.coredb.project import Project
            case = getattr(Project.instance(), 'name', '') or '' if Project.loaded() else ''
        except Exception:
            case = ''
        stamp = f't = {float(t):g}' if t is not None else ''
        return f'{case}  {stamp}'.strip()

    def sectionTool(self):
        getter = getattr(self._workspace, 'sectionTool', None)
        try:
            return getter() if getter is not None else None
        except Exception:
            return None

    def sectionSweepReady(self) -> bool:
        tool = self.sectionTool()
        return tool is not None and tool.isActive()

    def _beginSectionSweep(self, recipe):
        """Start the section tool's own sweep, paused: the render job then
        steps it one plane per frame (SCN-28)."""
        tool = self.sectionTool()
        if tool is None or not tool.isActive() \
                or not tool.startSweep(max(2, int(recipe.sweepSteps))):
            raise ValueError('A section sweep needs the section tool on a plane '
                             '(Section button in the viewport toolbar).')
        tool._sweepTimer.stop()          # frames are driven by the render job
        return tool

    def end(self) -> None:
        from .animations_render import applyCameraState
        s, self._state = self._state, {}
        if s.get('oneRange') is not None and s['oneRange'].release():
            controller = self._controller()
            now = controller.currentTime() if controller is not None else None
            if now is not None:
                _whenDone(controller.applyTime(now), lambda: None)      # its own colour range again
        if s.get('sweep') is not None:
            try:
                s['sweep'].stopSweep(restore=True)      # plane back where it was
            except Exception:
                logger.debug('animations: section sweep restore failed', exc_info=True)
                from foamflow.view.results.graphics import results_notice
                results_notice.tell('The section plane could not be put back after the animation.')
        view = self._view()
        renderer = self._renderer()
        for model, ref, was in s.get('visibility', []):
            try:
                model.setVisible(ref, was)
            except Exception:
                logger.debug('animations: visibility restore failed', exc_info=True)
                from foamflow.view.results.graphics import results_notice
                results_notice.tell('The graphics shown before the animation could not be restored.')
        if 'background' in s:
            from foamflow.view.results.graphics import scene_tools
            scene_tools._restoreBackground(s['background'])
        if 'legend' in s and view is not None:
            view.setLegendsVisible(s['legend'])
        if renderer is not None and 'camera' in s:
            camera = renderer.GetActiveCamera()
            applyCameraState(camera, s['camera'])
            camera.SetParallelScale(s['parallelScale'])
            renderer.ResetCameraClippingRange()
        stamp = getattr(view, '_updateStamp', None)
        try:
            if stamp is not None:
                stamp()
            elif self._scene() is not None:
                self._scene().setTimeStamp(None)
        except Exception:
            logger.debug('animations: stamp restore failed', exc_info=True)
        refresh = getattr(getattr(view, '_view', None), 'refresh', None)
        if refresh is not None:
            refresh()


async def _settle():
    """Let ``DisplayItem.instanceUpdated`` reach the actors before frame 0."""
    import asyncio
    for _ in range(3):
        await asyncio.sleep(0)


# ---------------------------------------------------------------------- #
# render job: drives the recorder, one frame per event-loop turn
# ---------------------------------------------------------------------- #
class RenderJob(QObject):
    progress = Signal(int, int)
    finished = Signal(object)          # Path (None for a preview)
    failed = Signal(str)
    canceled = Signal()

    def __init__(self, recipe, plan, backend, recorderFactory, parent=None, *,
                 path=None, frameSettings=None, preview: bool = False):
        super().__init__(parent)
        self._recipe = recipe
        self._plan = list(plan)
        self._backend = backend
        self._factory = recorderFactory
        self._path = path if path is not None or preview else recipe.outputPath()
        self._frameSettings = dict(frameSettings or {})
        self._preview = bool(preview)
        self._interval = int(1000 / max(1.0, recipe.fps)) if preview else 0
        self._recorder = None
        self.frameSize = None          # (w, h) the recorder wrote (SCN-18)
        self._k = 0
        self._total = len(self._plan)
        self._cancel = False
        self._done = False
        self._running = False

    def total(self) -> int:
        return self._total

    def recipeId(self) -> str:
        return self._recipe.id

    def isPreview(self) -> bool:
        return self._preview

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        path = self._path
        try:
            if self._total <= 0:
                raise ValueError('There are no frames to render.')
            if self._preview:
                from .animations_render import NullRecorder
                self._recorder = NullRecorder()
            else:
                if path is None:
                    raise ValueError('Choose a folder to save to.')
                path.parent.mkdir(parents=True, exist_ok=True)
                self._recorder = self._factory(
                    path, **self._recipe.recorderSettings(), **self._frameSettings)
            pending = self._backend.begin(self._recipe, self._plan)
        except Exception as exc:
            logger.exception('animations: render could not start')
            self._abortRecorder()
            self._close()
            self.failed.emit(str(exc))
            return
        self._running = True
        self.progress.emit(0, self._total)
        self._pending = _whenFrameReady(pending, lambda: QTimer.singleShot(0, self._step), self._failLate)

    def cancel(self) -> None:
        if self._done:
            return
        self._cancel = True
        pending, self._pending = getattr(self, '_pending', None), None
        if pending is not None and not pending.done():
            pending.cancel()           # AH RX P2-04: a stalled preparation never holds Cancel
            self._finishCancel()
        elif not self._running:
            self._finishCancel()

    # -- internals ------------------------------------------------------ #
    def _step(self) -> None:
        if self._done:
            return
        if self._cancel:
            self._finishCancel()
            return
        if self._k >= self._total:
            self._complete()
            return
        try:
            pending = self._backend.prepareFrame(self._recipe, self._k,
                                                 self._plan)
        except Exception as exc:
            self._fail(exc)
            return
        self._pending = _whenFrameReady(_thenSettled(pending), self._capture, self._failLate)

    def _capture(self) -> None:
        if self._done:
            return
        if self._cancel:
            self._finishCancel()
            return
        try:
            hook = getattr(self._backend, 'beforeCapture', None)
            if hook is not None:
                hook(self._recipe, self._k, self._plan)
            added = self._recorder.addFrame(self._backend.renderWindow())
        except Exception as exc:
            self._fail(exc)
            return
        if added is False:             # recorder hit maxFrames
            self._complete()
            return
        self._k += 1
        self.progress.emit(self._k, self._total)
        QTimer.singleShot(self._interval, self._step)

    def _complete(self) -> None:
        recorder = self._recorder
        try:
            path = recorder.finish()
        except Exception as exc:
            self._fail(exc)
            return
        self.frameSize = getattr(recorder, 'frameSize', None)   # SCN-18
        self._close()
        self.finished.emit(path)

    def _fail(self, exc) -> None:
        logger.exception('animations: render failed')
        self._abortRecorder()
        self._close()
        self.failed.emit(str(exc))

    def _finishCancel(self) -> None:
        self._abortRecorder()
        self._close()
        self.canceled.emit()

    def _abortRecorder(self) -> None:
        recorder, self._recorder = self._recorder, None
        abort = getattr(recorder, 'abort', None)
        if abort is not None:
            try:
                abort()
            except Exception:
                logger.debug('animations: abort failed', exc_info=True)

    def _close(self) -> None:
        self._done = True
        self._running = False
        self._recorder = None
        try:
            self._backend.end()
        except Exception:
            logger.debug('animations: backend end failed', exc_info=True)


async def _thenSettled(pending):
    """``pending`` (None or an awaitable), then every Results filter job in
    the VTK worker and the pipeline steps after it (GH S11): the frame is
    captured only once its overlays are in place."""
    from foamflow.base.render import capture_settle
    if pending is not None and hasattr(pending, '__await__'):
        await pending
    await capture_settle.settled()


def _whenDone(pending, callback) -> None:
    """Run ``callback`` once ``pending`` (None or an awaitable) has finished:
    on the running event loop (the app's qasync loop), or synchronously when
    there is none."""
    if pending is None or not hasattr(pending, '__await__'):
        callback()
        return
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(pending)
        except Exception:
            logger.exception('animations: frame step failed')
        finally:
            loop.close()
        callback()
        return
    task = asyncio.ensure_future(pending)
    task.add_done_callback(lambda _t: callback())


def sectionSweepFrame(tool, index: int) -> None:
    """Put the section tool's paused sweep on plane ``index`` with an exact
    cut (the same plane sequence ``SectionToolController.startSweep`` plays)."""
    from foamflow.view.results.workspace.section_plane import SectionPlane
    sweep = tool._sweep
    if sweep is None:
        raise ValueError('The section sweep was stopped.')
    start = sweep['start']
    plane = SectionPlane(start.normal, start.ref, sweep['offsets'][index])
    tool._plane = plane
    origin, normal = plane.origin(), plane.normal
    gizmo = tool.gizmo()
    if gizmo is not None:
        gizmo.setPlane(origin, normal)
    tool._display(origin, normal, exact=True)
    sweep['i'] = index + 1


def speedText(tr, rate: float, transient: bool = True) -> str:
    """The Speed label (SCN-27): three significant digits, so slow motion
    reads 0.00125 s rather than 0.0 s (one decimal from 1 up); a steady case's times are iteration
    numbers, so it says iterations."""
    number = f'{rate:.1f}' if abs(rate) >= 1 else f'{rate:.3g}'
    if transient:
        return tr('{0} s of flow per second of video').format(number)
    return tr('{0} iterations per second of video').format(number)


def _caseIsTransient() -> bool:
    try:
        from foamflow.coredb.general_db import GeneralDB
        return GeneralDB.isTimeTransient()
    except Exception:       # no case open: keep the time wording
        return True


def savedNote(tr, path, size=None) -> str:
    """'Saved <path>' plus the frame size actually written (SCN-18)."""
    if size:
        return tr('Saved {0} ({1} \u00d7 {2} px)').format(path, size[0], size[1])
    return tr('Saved {0}').format(path)


def _defaultRecorderFactory(path, **settings):
    from .animations_render import RecipeRecorder
    return RecipeRecorder(path, **settings)


def _defaultMedia():
    from foamflow.services.results.media_service import MediaService
    return MediaService().entries()


def _defaultMediaDir() -> str:
    try:
        from foamflow.services.results.media_service import MediaService
        root = MediaService.mediaRoot()
        return str(root) if root is not None else ''
    except Exception:
        return ''


def _announce(path) -> None:
    from foamflow.services.results.media_service import MediaService
    MediaService().announce(path)


def _openUrl(path) -> bool:
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _reveal(path) -> bool:
    """Show ``path`` in the file manager (selected on Windows)."""
    path = Path(path)
    import sys
    if sys.platform == 'win32' and path.exists():
        import subprocess
        try:
            subprocess.Popen(['explorer', '/select,', str(path)], **no_window_kwargs())
            return True
        except OSError:
            logger.debug('animations: explorer failed', exc_info=True)
    folder = path if path.is_dir() else path.parent
    return _openUrl(folder)


def _isVideoEntry(entry) -> bool:
    return (entry.kind in VIDEO_KINDS
            or Path(entry.path).suffix.lower() in VIDEO_SUFFIXES)


# ---------------------------------------------------------------------- #
# the page
# ---------------------------------------------------------------------- #
class _FirstFrame(QSpinBox):
    """The first frame, counted from 1 on screen; the value stays the number of frames left out before it."""

    def textFromValue(self, value) -> str:
        return str(value + 1)

    def valueFromText(self, text) -> int:
        return int(text or 1) - 1

    def validate(self, text, position):
        from PySide6.QtGui import QValidator
        if not text.strip():
            return QValidator.State.Intermediate, text, position
        good = text.strip().isdigit() and int(text) - 1 <= self.maximum()
        low = good and int(text) - 1 < self.minimum()
        return (QValidator.State.Intermediate if low else QValidator.State.Acceptable if good
                else QValidator.State.Invalid), text, position


class AnimationsPage(QWidget):
    """Animations: gallery (recipes + recordings found in the case) and the
    selected item's settings, laid out as the mockup's ``animsHTML``."""

    renderStarted = Signal(str)
    renderFinished = Signal(object)

    def __init__(self, workspace=None, *, backend=None, recorderFactory=None,
                 mediaProvider: Callable = None, announce: Callable = None,
                 opener: Callable = None, store=None, revealer: Callable = None,
                 parent=None):
        super().__init__(parent)
        self.setObjectName('results.animations.page')
        self._workspace = workspace
        self._backend = backend or WorkspaceBackend(workspace)
        self._recorderFactory = recorderFactory or _defaultRecorderFactory
        self._mediaProvider = mediaProvider or _defaultMedia
        self._announce = announce or _announce
        self._opener = opener or _openUrl
        self._revealer = revealer or _reveal
        self._store = store if store is not None else ProjectStore()
        self._storeKey = object()           # never equal: first refresh loads
        self._recipes: list[AnimationRecipe] = []
        self._recordings: list = []
        self._counter = 0
        self._current: Optional[AnimationRecipe] = None
        self._recording = None              # MediaEntry when one is selected
        self._job: Optional[RenderJob] = None
        self._loading = False
        self._times: list = []
        self._graphics: list = []
        self._saveTimer = QTimer(self)
        self._saveTimer.setSingleShot(True)
        self._saveTimer.setInterval(300)
        self._saveTimer.timeout.connect(self.saveRecipes)
        self._build()
        self.refresh()
        try:
            from foamflow.services.results.media_service import MediaService
            MediaService().mediaChanged.connect(self.refreshRecordings)
        except Exception:
            logger.debug('animations: media signal unavailable', exc_info=True)

    # ---- construction -------------------------------------------------- #
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        bar = QHBoxLayout()
        self._newButton = QPushButton(self.tr('＋ New animation ▾'))
        self._newButton.setObjectName('results.animations.new')
        self._newButton.setToolTip(self.tr('Time playback, Orbit or Camera path'))
        # Integration: the workspace action bar's RMENU.anim is the ONE menu
        # (its entries call the shown page's newRecipe); without a bar (tests,
        # a bare page) the page builds its own with the same entries.
        bar_ = getattr(self._workspace, '_actionBar', None)
        menuOf = getattr(bar_, 'animationMenu', None)
        self._newMenu = menuOf(self._newButton) if callable(menuOf) else None
        if self._newMenu is None:
            self._newMenu = QMenu(self._newButton)
            self._newMenu.setObjectName('results.animations.newMenu')
            for key, label in RECIPE_TYPES:
                action = self._newMenu.addAction(self.tr(label))
                action.setData(key)
                action.triggered.connect(lambda _c=False, k=key: self.newRecipe(k))
        self._newButton.setMenu(self._newMenu)
        chevronInText(self._newButton)     # its text ends in '▾': one chevron only
        self._count = QLabel('')
        self._count.setObjectName('results.animations.count')
        bar.addWidget(self._newButton)
        bar.addStretch(1)
        bar.addWidget(self._count)
        outer.addLayout(bar)

        self._list = QListWidget()
        self._list.setObjectName('results.animations.list')
        self._list.setViewMode(QListWidget.ViewMode.IconMode)
        self._list.setFlow(QListWidget.Flow.LeftToRight)
        self._list.setWrapping(True)
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._list.setMovement(QListWidget.Movement.Static)
        self._list.setIconSize(THUMB)
        self._list.setGridSize(QSize(THUMB.width() + 24, THUMB.height() + 64))
        self._list.setWordWrap(True)
        self._list.setMaximumHeight(THUMB.height() + 84)
        self._list.setToolTip(self.tr('Click: show settings'))
        self._list.currentRowChanged.connect(self._rowChanged)
        self._list.itemDoubleClicked.connect(lambda _i: self.play())
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._listMenu)
        from PySide6.QtGui import QKeySequence, QShortcut
        self._deleteKey = QShortcut(QKeySequence(Qt.Key.Key_Delete), self._list)
        self._deleteKey.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._deleteKey.activated.connect(lambda: self.deleteRecipe())
        outer.addWidget(self._list)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._sections: dict = {}
        self._editor = QFrame()
        self._editor.setObjectName('results.animations.editor')
        self._editor.setFrameShape(QFrame.Shape.StyledPanel)
        box = QVBoxLayout(self._editor)
        box.addLayout(self._buildHeader())
        self._note = QLabel('')
        self._note.setObjectName('results.animations.note')
        self._note.setWordWrap(True)
        box.addWidget(self._note)
        box.setSpacing(8)
        for title, key, builder, expanded in (
                (self.tr('What'), 'what', self._buildWhat, True),
                (self.tr('Time'), 'time', self._buildTime, True),
                (self.tr('Frames'), 'frames', self._buildFrames, True),
                (self.tr('Output'), 'output', self._buildOutput, False),
                (self.tr('Saved to'), 'saved', self._buildSaved, True)):
            box.addWidget(self._group(title, key, builder(), expanded))
        box.addLayout(self._buildGo()); box.addWidget(self._planNote)  # S12-D8: the plan note on its own row under the buttons
        box.addStretch(1)
        scroll.setWidget(self._editor)
        outer.addWidget(scroll, 1)

    def _group(self, title: str, key: str, form: QFormLayout, expanded: bool) -> QWidget:
        """A collapsible section holding one form (UI-C-010: grouped, Output collapsed)."""
        from foamflow.view.widgets.collapsible_group import CollapsibleGroup
        group = CollapsibleGroup(title, f'results.animations.section.{key}', self._editor)
        body = QWidget()
        form.setContentsMargins(0, 0, 0, 0)
        body.setLayout(form)
        group.setBodyWidget(body)
        if key == 'output':
            expanded = self._outputExpandedSetting(expanded)
        group.setCollapsed(not expanded)
        self._sections[key] = group
        if key == 'output':
            group._toggle.toggled.connect(self._rememberOutputExpanded)
        return group

    _OUTPUT_KEY = 'results/animations/outputExpanded'

    def _outputExpandedSetting(self, default: bool) -> bool:
        """UI-C-010: Output stays collapsed or open the way the user left it."""
        from PySide6.QtCore import QSettings
        value = QSettings('FOAMFlow', 'FOAMFlow').value(self._OUTPUT_KEY, default)
        if isinstance(value, str):
            return value.lower() == 'true'
        return bool(value)

    def _rememberOutputExpanded(self, on: bool) -> None:
        from PySide6.QtCore import QSettings
        QSettings('FOAMFlow', 'FOAMFlow').setValue(self._OUTPUT_KEY, bool(on))

    def _toolButton(self, text: str, tip: str, name: str, slot) -> QToolButton:
        button = QToolButton()
        button.setText(text)
        button.setToolTip(tip)
        button.setObjectName(name)
        button.setAutoRaise(True)
        button.clicked.connect(lambda _c=False: slot())
        return button

    def _buildHeader(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._title = QLabel('')
        self._title.setObjectName('results.animations.title')
        self._title.setWordWrap(True)      # a long recipe name wraps beside the buttons
        font = self._title.font()
        font.setBold(True)
        self._title.setFont(font)
        self._playButton = self._toolButton('▶', self.tr('Play'),
                                            'results.animations.play', self.play)
        self._folderButton = self._toolButton(
            '📂', self.tr('Show in folder'), 'results.animations.showFolder',
            self.showInFolder)
        self._dupButton = self._toolButton(
            '⧉', self.tr('Duplicate'), 'results.animations.duplicate',
            self.duplicate)
        row.addWidget(self._title, 1)
        for w in (self._playButton, self._folderButton, self._dupButton):
            row.addWidget(w)
        return row

    def _form(self) -> QFormLayout:
        lay = QFormLayout()
        lay.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        # A row too long for the floating sheet puts its field under the label
        # instead of widening the sheet.
        lay.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        return lay

    def _buildWhat(self) -> QFormLayout:
        lay = self._form()
        self._type = QComboBox()
        self._type.setObjectName('results.animations.type')
        for key, label in (*RECIPE_TYPES, ('recording', TYPE_LABELS['recording'])):
            self._type.addItem(self.tr(label), key)
        self._chips = WrapBox()             # RG-90: as tall as its lines
        self._chips.setObjectName('results.animations.graphics')
        self._chipGrid = WrapRowLayout(self._chips)       # as many to a line as fit the sheet
        self._chipGrid.setContentsMargins(0, 0, 0, 0)
        self._chipButtons: dict = {}
        self._noChips = QLabel(self.tr('No Graphics objects yet'))
        self._noChips.setObjectName('results.animations.noGraphics')

        camera = QWidget()
        camRow = WrapRowLayout(camera)
        self._turns = QDoubleSpinBox()
        self._turns.setObjectName('results.animations.turns')
        self._turns.setRange(0.5, 20.0)
        self._turns.setSingleStep(0.5)
        self._turnsLabel = QLabel(self.tr('turns about Z'))
        self._sweepSteps = QSpinBox()
        self._sweepSteps.setObjectName('results.animations.sweepSteps')
        self._sweepSteps.setRange(2, 1000)
        self._sweepStepsLabel = QLabel(self.tr('planes across the section tool\'s plane range'))
        self._keyframes = QLabel('')
        self._keyframes.setObjectName('results.animations.keyframes')
        self._editPath = QPushButton(self.tr('Edit in Scene Tools › Camera animation'))
        self._editPath.setObjectName('results.animations.editCameraPath')
        self._editPath.setFlat(True)
        self._editPath.clicked.connect(self._editCameraPath)
        self._camera = QComboBox()
        self._camera.setObjectName('results.animations.camera')
        for key, label in CAMERA_MODES:
            self._camera.addItem(self.tr(label), key)
        for w in (self._turns, self._turnsLabel, self._sweepSteps, self._sweepStepsLabel,
                  self._keyframes, self._editPath, self._camera):
            camRow.addWidget(w)
        camRow.addStretch(1)
        lay.addRow(self.tr('Type'), self._type)
        lay.addRow(self.tr('Graphics'), self._chips)
        lay.addRow(self.tr('Camera'), camera)
        self._type.currentIndexChanged.connect(self._formChanged)
        self._turns.valueChanged.connect(self._formChanged)
        self._sweepSteps.valueChanged.connect(self._formChanged)
        self._camera.currentIndexChanged.connect(self._formChanged)
        return lay

    def _buildTime(self) -> QFormLayout:
        lay = self._form()
        span = QWidget()
        row = WrapRowLayout(span, spacing=6)    # "to" goes under "from" when narrow
        self._timeFrom = QDoubleSpinBox()
        self._timeFrom.setObjectName('results.animations.timeFrom')
        self._timeTo = QDoubleSpinBox()
        self._timeTo.setObjectName('results.animations.timeTo')
        for w in (self._timeFrom, self._timeTo):
            w.setDecimals(6)
            w.setSuffix(' s')
            row.addWidget(w)
        self._step = QComboBox()
        self._step.setObjectName('results.animations.step')
        lay.addRow(self.tr('From · to'), span)
        lay.addRow(self.tr('Step'), self._step)
        for w in (self._timeFrom, self._timeTo):
            w.valueChanged.connect(self._formChanged)
        self._step.currentIndexChanged.connect(self._formChanged)
        return lay

    def _buildFrames(self) -> QFormLayout:
        lay = self._form()
        self._fps = QComboBox()
        self._fps.setObjectName('results.animations.fps')
        for value in FPS_CHOICES:
            self._fps.addItem(self.tr('{0} fps').format(value), value)
        self._length = QLabel('')
        self._length.setObjectName('results.animations.length')
        self._speed = QLabel('')
        self._speed.setObjectName('results.animations.speed')
        lay.addRow(self.tr('Frame rate'), self._fps)
        lay.addRow(self.tr('Frames · length'), self._length)
        lay.addRow(self.tr('Speed'), self._speed)
        self._fps.currentIndexChanged.connect(self._formChanged)
        return lay

    def _buildOutput(self) -> QFormLayout:
        from . import animations_render as AR
        lay = self._outputForm = self._form()
        self._fmt = QComboBox()
        self._fmt.setObjectName('results.animations.format')
        for key, label, _suffix, _codec in AR.FORMATS:
            if AR.unavailableReason(key):
                continue            # FA-A53-7: a format that cannot be written is not offered
            self._fmt.addItem(self.tr(label), key)
        self._resolution = QComboBox()
        self._resolution.setObjectName('results.animations.resolution')
        for key, label, _size in AR.RESOLUTIONS:
            self._resolution.addItem(self.tr(label), key)
        quality = QWidget()
        qrow = QHBoxLayout(quality)
        qrow.setContentsMargins(0, 0, 0, 0)
        self._quality = QSlider(Qt.Orientation.Horizontal)
        self._quality.setObjectName('results.animations.quality')
        self._quality.setRange(10, 100)
        self._qualityValue = QLabel('')
        self._qualityValue.setObjectName('results.animations.qualityValue')
        qrow.addWidget(self._quality, 1)
        qrow.addWidget(self._qualityValue)
        self._bitrate = QComboBox()
        self._bitrate.setObjectName('results.animations.bitrate')
        for value in BITRATE_CHOICES:
            self._bitrate.addItem(self.tr('Automatic') if not value
                                  else self.tr('{0} Mbit/s').format(value),
                                  value * 1000)
        self._loop = QCheckBox(self.tr('Loop forever'))
        self._loop.setObjectName('results.animations.loop')
        self._scale = QComboBox()
        self._scale.setObjectName('results.animations.scale')
        for value in MULTIPLIERS:
            self._scale.addItem(f'×{value}', value)
        frames = QWidget()
        frow = WrapRowLayout(frames, spacing=6)    # wraps in a narrow sheet
        self._start = _FirstFrame()
        self._start.setObjectName('results.animations.frameStart')
        self._end = QSpinBox()
        self._end.setObjectName('results.animations.frameEnd')
        self._frameOf = QLabel('')
        self._frameOf.setObjectName('results.animations.frameOf')
        frow.addWidget(self._start)
        frow.addWidget(QLabel(self.tr('to')))
        frow.addWidget(self._end)
        frow.addWidget(self._frameOf)
        frow.addStretch(1)
        self._offscreen = WrapCheckBox(self.tr('Off-screen (keep working)'))
        self._offscreen.setToolTip(self.tr('Off-screen (keep working while it renders)'))
        self._offscreen.setObjectName('results.animations.offscreen')
        self._background = QComboBox()
        self._background.setObjectName('results.animations.background')
        for key, label in BACKGROUNDS:
            self._background.addItem(self.tr(label), key)
        include = QWidget()
        irow = QHBoxLayout(include)
        irow.setContentsMargins(0, 0, 0, 0)
        self._legend = QCheckBox(self.tr('Legend'))
        self._legend.setObjectName('results.animations.legend')
        self._stamp = QCheckBox(self.tr('Time stamp'))
        self._stamp.setObjectName('results.animations.stamp')
        irow.addWidget(self._legend)
        irow.addWidget(self._stamp)
        irow.addStretch(1)
        lay.addRow(self.tr('Format'), self._fmt)
        lay.addRow(self.tr('Resolution'), self._resolution)
        lay.addRow(self.tr('Quality'), quality)
        lay.addRow(self.tr('Bitrate'), self._bitrate)
        lay.addRow(self.tr('Loop'), self._loop)
        lay.addRow(self.tr('Size multiplier'), self._scale)
        lay.addRow(self.tr('Frames'), frames)
        lay.addRow(self.tr('Render'), self._offscreen)
        lay.addRow(self.tr('Background'), self._background)
        lay.addRow(self.tr('Include'), include)
        for w in (self._fmt, self._resolution, self._bitrate, self._scale,
                  self._background):
            w.currentIndexChanged.connect(self._formChanged)
        for w in (self._quality, self._start, self._end):
            w.valueChanged.connect(self._formChanged)
        for w in (self._loop, self._offscreen, self._legend, self._stamp):
            w.toggled.connect(self._formChanged)
        return lay

    def _buildSaved(self) -> QFormLayout:
        lay = self._form()
        self._folder = ElidedPathEdit()
        self._folder.setObjectName('results.animations.folder')
        self._folderOpen = self._toolButton(
            '📂', self.tr('Show in folder'), 'results.animations.folderOpen',
            self.showInFolder)
        folder = pathBlock(self.tr('Folder'), self._folder, self._folderOpen)
        self._name = QLineEdit()
        self._name.setObjectName('results.animations.name')
        self._name.setToolTip(self.tr('{id} stands for the name of the animation, {field} for the field on screen.\n'
                                      'The full path below shows the result.'))
        self._path = QLabel('')
        self._path.setObjectName('results.animations.fullPath')
        self._path.setWordWrap(True)
        self._path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addRow(folder)         # own full-width row, path cut in the middle (UI-F-012)
        lay.addRow(self.tr('File name'), self._name)
        lay.addRow(self.tr('Full path'), self._path)
        self._folder.textChanged.connect(self._formChanged)
        self._name.textChanged.connect(self._formChanged)
        return lay

    def _buildGo(self) -> QHBoxLayout:
        run = QHBoxLayout()
        self._estimate = QLabel('')
        self._estimate.setObjectName('results.animations.estimate')
        self._estimate.setWordWrap(True)
        self._progress = QProgressBar()
        self._progress.setObjectName('results.animations.progress')
        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        self._progress.setTextVisible(False)
        self._progress.setMaximumWidth(120)
        self._progress.setVisible(False)
        self._previewButton = QPushButton(self.tr('Preview'))
        self._previewButton.setObjectName('results.animations.preview')
        self._previewButton.setToolTip(self.tr('Play it in the viewport without saving'))
        self._previewButton.clicked.connect(self.preview)
        self._renderButton = QPushButton(self.tr('Render'))
        self._renderButton.setObjectName('results.animations.render')
        self._renderButton.setDefault(True)
        self._renderButton.clicked.connect(self.render)
        self._cancelButton = QPushButton(self.tr('Cancel'))
        self._cancelButton.setObjectName('results.animations.cancel')
        self._cancelButton.setVisible(False)
        self._cancelButton.clicked.connect(self.cancelRender)
        run.addWidget(self._estimate)
        run.addStretch(1)
        self._buildPlanNote()                      # AG RS 3; S12-D8: placed on its own row by the caller (fits the narrow sheet)
        for w in (self._progress, self._previewButton, self._renderButton,
                  self._cancelButton):
            run.addWidget(w)
        return run

    # ---- recipes -------------------------------------------------------- #
    def recipes(self) -> list[AnimationRecipe]:
        return list(self._recipes)

    def currentRecipe(self) -> Optional[AnimationRecipe]:
        return self._current

    def _nextId(self) -> str:
        ids = {r.id for r in self._recipes}
        while True:
            self._counter += 1
            candidate = f'anim{self._counter}'
            if candidate not in ids:
                return candidate

    def newRecipe(self, kind: str = 'time', *, persist: bool = True,
                  **overrides) -> AnimationRecipe:
        from .animations_render import unavailableReason
        fmt = overrides.pop('fmt', 'mp4')
        if unavailableReason(fmt):
            fmt = 'gif'
        visible = [key for key, _label, shown in self._graphics if shown]
        recipe = AnimationRecipe(id=self._nextId(), type=kind, fmt=fmt,
                                 folder=_defaultMediaDir(), graphics=visible,
                                 **overrides)
        self._recipes.append(recipe)
        self._rebuildList(select=('recipe', recipe.id))
        if persist:
            self._scheduleSave()
        return recipe

    def duplicate(self) -> Optional[AnimationRecipe]:
        if self._recording is not None:
            from .animations_render import readRecording
            info = readRecording(self._recording.path)
            fps = min(FPS_CHOICES, key=lambda v: abs(v - (info['fps'] or 24)))
            return self.newRecipe('time', fps=float(fps),
                                  fmt=info['fmt'] or 'mp4')
        if self._current is None:
            return None
        copy = replace(self._current, id=self._nextId(), rendered='',
                       graphics=list(self._current.graphics))
        self._recipes.append(copy)
        self._rebuildList(select=('recipe', copy.id))
        self._scheduleSave()
        return copy

    def deleteRecipe(self, recipe=None, confirm: bool = True) -> bool:
        """FA-A53-6: remove a stored recipe (the Del key and the list's context menu)."""
        recipe = recipe or self._current
        if recipe is None or recipe not in self._recipes:
            return False
        if confirm:
            from PySide6.QtWidgets import QMessageBox
            button = QMessageBox.question(
                self, self.tr('Delete animation'),
                self.tr('Delete the animation recipe {0}? Files it already wrote are kept.').format(
                    recipe.id))
            if button != QMessageBox.StandardButton.Yes:
                return False
        row = self._recipes.index(recipe)
        self._recipes.remove(recipe)
        if self._current is recipe:
            self._current = None
        neighbour = self._recipes[min(row, len(self._recipes) - 1)] if self._recipes else None
        self._rebuildList(select=('recipe', neighbour.id) if neighbour is not None else None)
        self._scheduleSave()
        return True

    def renameRecipe(self) -> None:
        """A recipe is named by its File name field: put the cursor there."""
        self._name.setFocus()
        self._name.selectAll()

    def _listMenu(self, pos) -> None:
        item = self._list.itemAt(pos)
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not data or data[0] != 'recipe':
            return
        self._list.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction(self.tr('Rename (File name)'), self.renameRecipe)
        menu.addAction(self.tr('Duplicate'), self.duplicate)
        menu.addAction(self.tr('Delete'), lambda: self.deleteRecipe())
        menu.exec(self._list.viewport().mapToGlobal(pos))

    def _scheduleSave(self) -> None:
        self._saveTimer.start()

    def saveRecipes(self) -> bool:
        self._saveTimer.stop()
        if getattr(self, '_storeUnreadable', None):   # FA-A66-4: never over unread recipes
            from foamflow.view.results.graphics import results_notice
            results_notice.notSaved(self.tr('{0}; saving would replace them').format(
                self._storeUnreadable), self)
            return False
        try:
            return bool(self._store.save([r.toDict() for r in self._recipes]))
        except Exception:
            logger.exception('animations: could not save recipes')
            return False

    def _loadStored(self) -> None:
        self._storeUnreadable = None
        try:
            stored = [AnimationRecipe.fromDict(d) for d in self._store.load()]
        except Exception as exc:
            logger.exception('animations: stored recipes unreadable')
            stored = []
            self._storeUnreadable = str(exc) or type(exc).__name__   # FA-A66-4
            from foamflow.view.results.graphics import results_notice
            results_notice.tell(self.tr('The saved animations could not be read ({0}); changes '
                                        'here are not saved.').format(self._storeUnreadable), self)
        self._recipes = stored
        self._counter = 0
        for r in stored:
            tail = r.id[4:] if r.id.startswith('anim') else ''
            if tail.isdigit():
                self._counter = max(self._counter, int(tail))
        self._current = None
        if not self._recipes:
            self.newRecipe('time', persist=False)

    # ---- gallery -------------------------------------------------------- #
    def _rebuildList(self, select=None) -> None:
        if select is None:
            item = self._list.currentItem()
            select = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        made = self._madeHere()               # RG-91: a recipe's own film is its card, not a second one
        self._recordings = [e for e in getattr(self, '_foundRecordings', self._recordings)
                            if _samePath(e.path) not in made]
        self._list.blockSignals(True)
        self._list.clear()
        for recipe in self._recipes:
            item = QListWidgetItem(self._recipeIcon(recipe), self._rowText(recipe))
            item.setToolTip(self._rowText(recipe))       # the caption is elided in the grid
            item.setData(Qt.ItemDataRole.UserRole, ('recipe', recipe.id))
            self._list.addItem(item)
        for entry in self._recordings:
            item = QListWidgetItem(self._recordingIcon(entry),
                                   self._recordingText(entry))
            item.setToolTip(self._recordingText(entry))
            item.setData(Qt.ItemDataRole.UserRole, ('recording', str(entry.path)))
            self._list.addItem(item)
        row = 0
        for i in range(self._list.count()):
            if select is not None and self._list.item(i).data(
                    Qt.ItemDataRole.UserRole) == tuple(select):
                row = i
        if self._list.count():
            self._list.setCurrentRow(row)
        self._list.blockSignals(False)
        self._updateCount()
        if self._list.count():
            self._rowChanged(row)

    def _rowText(self, recipe) -> str:
        ext = 'png…' if recipe.fmt == 'png' else recipe.fmt
        return (f'{recipe.id}.{ext}\n'
                f'{self.tr(TYPE_LABELS[recipe.type])} · {recipe.fps:g} fps\n'
                + (self.tr('made here') if self._film(recipe) else self.tr('Not rendered yet')))

    def _film(self, recipe) -> bool:
        """RG-147: the recipe has been rendered and its file is there."""
        path = self.outputPath(recipe)
        return path is not None and (path.is_file() or path.with_suffix('').is_dir())

    def _recordingText(self, entry) -> str:
        return f'{entry.name}\n{self.tr(TYPE_LABELS["recording"])}\n● ' + self.tr(
            'found in the case')

    def _seconds(self, recipe) -> float:
        return self.frameTotal(recipe) / max(1.0, recipe.fps)

    def _thumb(self, seconds: Optional[float], progress: Optional[float],
               image: Optional[QPixmap] = None, film: bool = True) -> QIcon:
        pix = QPixmap(THUMB)
        palette = self.palette()
        painter = QPainter(pix)
        try:
            if image is not None and not image.isNull():
                big = image.scaled(THUMB, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)     # RG-85: its middle, not squeezed
                painter.drawPixmap((THUMB.width() - big.width()) // 2, (THUMB.height() - big.height()) // 2, big)
            else:
                gradient = QLinearGradient(0, 0, THUMB.width(), THUMB.height())
                gradient.setColorAt(0.0, palette.highlight().color())
                gradient.setColorAt(1.0, palette.mid().color())
                painter.fillRect(pix.rect(), gradient)
            painter.setPen(palette.highlightedText().color())
            font = painter.font()
            font.setPointSize(16)
            painter.setFont(font)
            if film:                       # RG-147: no play sign on a film that does not exist
                painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, '▶')
            if seconds is not None:
                font.setPointSize(8)
                painter.setFont(font)
                painter.drawText(pix.rect().adjusted(0, 0, -4, -2),
                                 Qt.AlignmentFlag.AlignRight
                                 | Qt.AlignmentFlag.AlignBottom,
                                 f'{seconds:.1f} s')
            if progress is not None:
                height = 4
                painter.fillRect(0, THUMB.height() - height, THUMB.width(),
                                 height, QColor(palette.base().color()))
                painter.fillRect(0, THUMB.height() - height,
                                 int(THUMB.width() * progress), height,
                                 palette.highlight().color())
        finally:
            painter.end()
        return QIcon(pix)

    def _recipeIcon(self, recipe) -> QIcon:
        progress = None
        if self._job is not None and self._job.recipeId() == recipe.id \
                and not self._job.isPreview():
            progress = self._progress.value() / max(1, self._progress.maximum())
        path = recipe.outputPath(self._fieldName())
        image = self._savedPicture(path) if path is not None and path.is_file() else None
        film = self._film(recipe)
        return self._thumb(self._seconds(recipe) if film else None, progress, image, film)

    @staticmethod
    def _savedPicture(path) -> Optional[QPixmap]:
        """First frame of a saved animation: the file itself for a GIF, else the
        thumbnail stored when it was rendered."""
        from foamflow.view.results.workspace import saved_thumbs
        image = saved_thumbs.decodeScaled(path) if Path(path).suffix.lower() == '.gif' \
            else saved_thumbs.loadThumb(saved_thumbs.animationKey(path))
        return None if image is None else QPixmap.fromImage(image)

    def _recordingIcon(self, entry) -> QIcon:
        return self._thumb(None, None, self._savedPicture(entry.path))

    def _refreshRow(self, recipe) -> None:
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == ('recipe', recipe.id):
                item.setText(self._rowText(recipe))
                item.setToolTip(self._rowText(recipe))
                item.setIcon(self._recipeIcon(recipe))

    def _rowChanged(self, row: int) -> None:
        item = self._list.item(row) if row >= 0 else None
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not data:
            return
        if data[0] == 'recipe':
            recipe = next((r for r in self._recipes if r.id == data[1]), None)
            if recipe is not None:
                self._recording = None
                self._current = recipe
                self._loadForm(recipe)
        else:                                      # a recording found in the case
            entry = next((e for e in self._recordings
                          if str(e.path) == data[1]), None)
            self._current = None
            self._recording = entry
            self._loadRecording(entry)

    def _loadRecording(self, entry) -> None:
        from .animations_render import nearestResolution, readRecording
        if entry is None:
            return
        info = readRecording(entry.path)
        fps = info['fps'] or 24.0
        shown = AnimationRecipe(
            id=Path(entry.path).stem, type='time',
            fps=float(min(FPS_CHOICES, key=lambda v: abs(v - fps))),
            fmt=info['fmt'] or 'mp4', folder=str(Path(entry.path).parent),
            name=Path(entry.path).stem,
            resolution=nearestResolution(info['size'] or entry.dimensions))
        self._loadForm(shown, readOnly=True)
        self._title.setText(f'{entry.name} · {self.tr(TYPE_LABELS["recording"])}')
        frames = info['frames']
        self._length.setText(
            self.tr('{0} frames · {1:.1f} s of video').format(frames, frames / fps)
            if frames else '—')
        self._estimate.setText(self.tr('{0:.1f} MB').format(
            getattr(entry, 'size', 0) / 1e6) if getattr(entry, 'size', 0) else '')
        self._path.setText(str(entry.path))
        self._note.setText(self.tr(
            'A recording is a finished video. Its settings are read from the file; '
            'duplicate it as a Time playback to make a new one.'))
        self._note.setVisible(True)
        self._updateButtons()

    # ---- form <-> recipe ------------------------------------------------ #
    def _editable(self):
        return (self._type, self._chips, self._turns, self._camera,
                self._timeFrom, self._timeTo, self._step, self._fps, self._fmt,
                self._resolution, self._quality, self._bitrate, self._loop,
                self._scale, self._start, self._end, self._offscreen,
                self._background, self._legend, self._stamp, self._folder,
                self._name, self._editPath, self._sweepSteps)

    def _rebuildChips(self, selected) -> None:
        for button in self._chipButtons.values():
            self._chipGrid.removeWidget(button)
            button.deleteLater()
        self._chipButtons = {}
        self._chipGrid.removeWidget(self._noChips)
        if not self._graphics:
            self._chipGrid.addWidget(self._noChips)
            self._noChips.show()
            return
        self._noChips.hide()
        for key, label, _shown in self._graphics:
            chip = QToolButton()
            chip.setObjectName('results.animations.graphic')
            chip.setText(label)
            chip.setCheckable(True)
            chip.setChecked(key in selected or label in selected)
            chip.setProperty('chipKey', key)
            chip.toggled.connect(self._formChanged)
            self._chipGrid.addWidget(chip)
            self._chipButtons[key] = chip

    def _applyStepItems(self) -> None:
        dt = None
        if len(self._times) > 1:
            dt = (self._times[-1] - self._times[0]) / (len(self._times) - 1)
        labels = {1: self.tr('Every written time'), 2: self.tr('Every 2nd'),
                  5: self.tr('Every 5th'), 10: self.tr('Every 10th')}
        current = self._step.currentData()
        self._step.blockSignals(True)
        self._step.clear()
        for value in STEP_CHOICES:
            text = labels[value]
            if dt:
                text += f' ({dt * value:g} s)'
            self._step.addItem(text, value)
        self._step.setCurrentIndex(max(0, self._step.findData(current)))
        self._step.blockSignals(False)

    def _applyBounds(self) -> None:
        """Time spinboxes are bounded by the written times."""
        lo = self._times[0] if self._times else 0.0
        hi = self._times[-1] if self._times else 0.0
        for w in (self._timeFrom, self._timeTo):
            w.setRange(lo, hi)
            w.setSingleStep((hi - lo) / max(1, len(self._times) - 1) if hi > lo else 0.1)

    def _setCombo(self, combo, value) -> None:
        index = combo.findData(value)
        if index < 0 and isinstance(value, (int, float)) and combo.count():
            index = min(range(combo.count()),
                        key=lambda i: abs(float(combo.itemData(i)) - float(value)))
        combo.setCurrentIndex(max(0, index))

    def _loadForm(self, recipe: AnimationRecipe, readOnly: bool = False) -> None:
        self._loading = True
        try:
            self._applyBounds()
            self._applyStepItems()
            self._type.setCurrentIndex(self._type.findData(
                'recording' if readOnly else recipe.type))
            self._type.view().setRowHidden(self._type.findData('recording'),
                                           not readOnly)
            self._rebuildChips(set(recipe.graphics))
            self._turns.setValue(recipe.turns)
            self._sweepSteps.setValue(int(recipe.sweepSteps))
            self._setCombo(self._camera, recipe.camera)
            self._timeFrom.setValue(recipe.timeFrom if recipe.timeFrom is not None
                                    else self._timeFrom.minimum())
            self._timeTo.setValue(recipe.timeTo if recipe.timeTo is not None
                                  else self._timeTo.maximum())
            self._setCombo(self._step, recipe.step)
            self._setCombo(self._fps, recipe.fps)
            self._setCombo(self._fmt, recipe.fmt)
            self._setCombo(self._resolution, recipe.resolution)
            self._quality.setValue(int(recipe.quality))
            self._qualityValue.setText(str(self._quality.value()))
            self._setCombo(self._bitrate, recipe.bitrate)
            self._loop.setChecked(recipe.loop)
            self._setCombo(self._scale, recipe.scale)
            self._offscreen.setChecked(recipe.offscreen)
            self._setCombo(self._background, recipe.background)
            self._legend.setChecked(recipe.legend)
            self._stamp.setChecked(recipe.stamp)
            self._folder.setText(recipe.folder)
            self._name.setText(recipe.name)
            self._loadFrameWindow(recipe)
        finally:
            self._loading = False
        for w in self._editable():
            w.setEnabled(not readOnly)
        self._note.setVisible(False)
        self._note.setText('')
        if not readOnly:
            self._syncEnabled(recipe)
        self._syncSummary(recipe)

    def _loadFrameWindow(self, recipe) -> None:
        total = self.frameTotal(recipe)
        window = outputWindow(total, recipe.f0, recipe.f1)
        for w in (self._start, self._end):
            w.blockSignals(True)
        self._start.setRange(0, max(0, total - 1))
        self._end.setRange(0, max(0, total))
        self._start.setValue(window.start)
        self._end.setValue(window.stop)
        for w in (self._start, self._end):
            w.blockSignals(False)
        self._frameOf.setText(self.tr('of {0}').format(total))

    def _chipSelection(self) -> list:
        return [key for key, chip in self._chipButtons.items() if chip.isChecked()]

    def _timeValue(self, spin, edge) -> Optional[float]:
        if not self._times:
            return None
        value = float(spin.value())
        tol = 10 ** -spin.decimals()
        return None if abs(value - edge) <= tol else value

    def recipeFromForm(self) -> Optional[AnimationRecipe]:
        base = self._current
        if base is None:
            return None
        kind = self._type.currentData()
        draft = replace(
            base, type=kind if kind in TYPE_LABELS and kind != 'recording' else base.type,
            graphics=self._chipSelection(), turns=float(self._turns.value()),
            sweepSteps=int(self._sweepSteps.value()),
            camera=self._camera.currentData() or 'fixed',
            timeFrom=self._timeValue(self._timeFrom, self._timeFrom.minimum()),
            timeTo=self._timeValue(self._timeTo, self._timeTo.maximum()),
            step=int(self._step.currentData() or 1),
            fps=float(self._fps.currentData() or 24),
            fmt=self._fmt.currentData() or 'mp4',
            resolution=self._resolution.currentData() or 'view',
            quality=int(self._quality.value()),
            bitrate=int(self._bitrate.currentData() or 0),
            loop=self._loop.isChecked(),
            scale=int(self._scale.currentData() or 1),
            offscreen=self._offscreen.isChecked(),
            background=self._background.currentData() or 'screen',
            legend=self._legend.isChecked(), stamp=self._stamp.isChecked(),
            folder=self._folder.text().strip(), name=self._name.text().strip())
        if draft.background == 'transparent' and draft.fmt != 'png':
            draft = replace(draft, background='screen')
        # the output frame window is over the frames of the draft itself
        total = self.frameTotal(draft)
        f0 = min(int(self._start.value()), total)
        f1 = int(self._end.value())
        unchanged = (total == self.frameTotal(base))
        if not unchanged:                      # the frame list moved: keep the window
            f0, f1 = base.f0, base.f1
        return replace(draft, f0=f0, f1=0 if f1 >= total else f1)

    def recorderSettings(self) -> dict:
        """The settings object handed to ``VideoRecorder`` for the form."""
        recipe = self.recipeFromForm()
        return recipe.recorderSettings() if recipe is not None else {}

    def _formChanged(self, *_a) -> None:
        if self._loading or self._current is None:
            return
        recipe = self.recipeFromForm()
        index = self._recipes.index(self._current)
        self._recipes[index] = recipe
        self._current = recipe
        self._loading = True
        try:
            self._loadFrameWindow(recipe)
            if recipe.background != self._background.currentData():
                self._setCombo(self._background, recipe.background)
            self._qualityValue.setText(str(recipe.quality))
        finally:
            self._loading = False
        self._refreshRow(recipe)
        self._syncEnabled(recipe)
        self._syncSummary(recipe)
        self._scheduleSave()

    def _syncEnabled(self, recipe) -> None:
        from .animations_render import FFMPEG_FORMATS
        kind = recipe.type
        isTime = kind == 'time'
        for w in (self._timeFrom, self._timeTo, self._step):
            w.setEnabled(isTime and len(self._times) > 0)
        self._turns.setVisible(kind == 'orbit')
        self._turnsLabel.setVisible(kind == 'orbit')
        self._sweepSteps.setVisible(kind == 'sweep')
        self._sweepStepsLabel.setVisible(kind == 'sweep')
        self._keyframes.setVisible(kind == 'camera')
        self._editPath.setVisible(kind == 'camera')
        self._camera.setVisible(isTime)
        if kind == 'camera':
            self._keyframes.setText(self.tr('{0} key frames ·').format(
                len(self._namedViews())))
        lay = self._outputForm
        lay.setRowVisible(self._bitrate, recipe.fmt in FFMPEG_FORMATS)
        # FA-RR2-11: Quality is the encoder's quality scale (MP4, AVI) and is
        # not used for GIF, PNG frames, WebM (VP9) or under a set Bitrate
        lay.setRowVisible(self._quality.parentWidget(),
                          recipe.fmt in ('mp4', 'avi') and not recipe.bitrate)
        lay.setRowVisible(self._loop, recipe.fmt == 'gif')
        from foamflow.view.widgets.combo_items import setComboItemEnabled
        setComboItemEnabled(self._background, self._background.findData('transparent'),
                            recipe.fmt == 'png')
        self._updateButtons()

    def _sectionSweepReady(self) -> bool:
        getter = getattr(self._backend, 'sectionSweepReady', None)
        try:
            return bool(getter()) if getter is not None else False
        except Exception:
            return False

    def _namedViews(self) -> dict:
        getter = getattr(self._backend, 'namedViews', None)
        try:
            return dict(getter()) if getter is not None else {}
        except Exception:
            return {}

    def _cameraAnimator(self, recipe):
        getter = getattr(self._backend, 'cameraAnimator', None)
        try:
            return getter(recipe.fps) if getter is not None else None
        except Exception:
            logger.debug('animations: camera path unavailable', exc_info=True)
            return None

    def frameTotal(self, recipe=None) -> int:
        """Frames the recipe generates before the output window is applied."""
        recipe = recipe or self.recipeFromForm()
        if recipe is None:
            return 0
        if recipe.type == 'orbit':
            return recipe.orbitFrames()
        if recipe.type == 'sweep':
            return max(2, int(recipe.sweepSteps))
        if recipe.type == 'camera':
            animator = self._cameraAnimator(recipe)
            return animator.frameCount() if animator is not None else 0
        return len(timeIndices(self._times, recipe.timeFrom, recipe.timeTo,
                               recipe.step))

    def framePlan(self, recipe=None) -> list:
        """Per-frame parameter list a render walks: time indices for a time
        playback, generated frame numbers for an orbit or a camera path."""
        recipe = recipe or self.recipeFromForm()
        if recipe is None:
            return []
        total = self.frameTotal(recipe)
        window = outputWindow(total, recipe.f0, recipe.f1)
        if recipe.type == 'time':
            picked = timeIndices(self._times, recipe.timeFrom, recipe.timeTo,
                                 recipe.step)
            return [picked[i] for i in window]
        return list(window)

    def _fieldName(self) -> str:
        getter = getattr(self._backend, 'fieldName', None)
        try:
            return str(getter() or '') if getter is not None else ''
        except Exception:
            return ''

    def outputPath(self, recipe=None) -> Optional[Path]:
        recipe = recipe or self._current
        return recipe.outputPath(self._fieldName()) if recipe is not None else None

    def megapixels(self, recipe) -> float:
        size = recipe.frameSettings()['size']
        if size is None:
            getter = getattr(self._backend, 'windowSize', None)
            window = getter() if getter is not None else (0, 0)
            mult = max(1, int(recipe.scale))
            size = (window[0] * mult, window[1] * mult) if window and window[0] \
                else (1600, 1000)
        return size[0] * size[1] / 1e6

    def estimateMB(self, recipe) -> float:
        from .animations_render import estimateMB
        return estimateMB(len(self.framePlan(recipe)), recipe.fmt, recipe.quality,
                          recipe.bitrate, recipe.fps, self.megapixels(recipe))

    def _syncSummary(self, recipe) -> None:
        self._title.setText(f'{recipe.id} · {self.tr(TYPE_LABELS[recipe.type])}')
        path = self.outputPath(recipe)
        if path is not None and recipe.fmt == 'png':
            stem = path.stem
            shown = str(path.with_suffix('') / f'{stem}_######.png')
        else:
            shown = str(path) if path else ''
        self._path.setText(shown)
        total = self.frameTotal(recipe)
        fps = max(1.0, recipe.fps)
        self._length.setText(self.tr('{0} frames · {1:.1f} s of video').format(
            total, total / fps))
        picked = timeIndices(self._times, recipe.timeFrom, recipe.timeTo,
                             recipe.step) if recipe.type == 'time' else []
        if len(picked) > 1:
            flow = self._times[picked[-1]] - self._times[picked[0]]
            video = (len(picked) - 1) / fps
            self._speed.setText(speedText(self.tr, flow / video, _caseIsTransient()))
        else:
            self._speed.setText('—')
        frames = len(self.framePlan(recipe))
        mb = self.estimateMB(recipe)
        self._estimate.setText(self.tr('{0} frames · {1:.1f} s · ≈ {2} MB').format(
            frames, frames / fps, f'{mb:.1f}' if mb < 10 else f'{mb:.0f}'))
        if recipe.type == 'time' and not self._times:
            self._showNote(self.tr('The case has no written times yet.'))
        elif recipe.type == 'camera' and total == 0:
            self._showNote(self.tr('Save at least two named views first.'))
        elif recipe.type == 'sweep' and not self._sectionSweepReady():
            self._showNote(self.tr('Turn on the section tool on a plane '
                                   '(Section button) to sweep it.'))

    def _showNote(self, text: str) -> None:
        self._note.setText(text)
        self._note.setVisible(bool(text))

    # ---- times / recordings -------------------------------------------- #
    def refresh(self) -> None:
        """Re-read the time list, the Graphics objects, the project's stored
        recipes (when the project changed) and the recordings."""
        try:
            self._times = [float(t) for t in self._backend.times()]
        except Exception:
            logger.debug('animations: times unavailable', exc_info=True)
            self._times = []
        getter = getattr(self._backend, 'graphics', None)
        try:
            self._graphics = list(getter()) if getter is not None else []
        except Exception:
            logger.debug('animations: graphics unavailable', exc_info=True)
            self._graphics = []
        try:
            key = self._store.key()
        except Exception:
            key = None
        if key != self._storeKey:
            self._storeKey = key
            self._loadStored()
        self.refreshRecordings()

    def refreshRecordings(self) -> None:
        try:
            entries = [e for e in self._mediaProvider() if _isVideoEntry(e)]
        except Exception:
            logger.debug('animations: media listing failed', exc_info=True)
            entries = []
        self._recordings = self._foundRecordings = entries
        self._rebuildList()

    def _madeHere(self) -> set:
        made = set()
        for recipe in self._recipes:
            path = self.outputPath(recipe)
            made.update(_samePath(p) for p in (path, recipe.rendered) if p)
        return made

    def recordings(self) -> list:
        return list(self._recordings)

    def _updateCount(self) -> None:
        self._count.setText(self.tr('{0} in this case').format(
            len(self._recipes) + len(self._recordings)))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self.isRendering():
            self.refresh()

    # ---- actions -------------------------------------------------------- #
    def _openTools(self, *_a) -> None:
        action = getattr(self._workspace, '_openAnimationTools', None)
        if action is not None:
            action()

    def _editCameraPath(self, *_a) -> None:
        action = getattr(self._workspace, '_openAnimationTool', None)
        if action is not None:
            action('camera')

    def isRendering(self) -> bool:
        return self._job is not None and self._job.isRunning()

    def _updateButtons(self) -> None:
        busy = self.isRendering()
        recipe = self._current
        rendering = busy and not self._job.isPreview()
        self._renderButton.setVisible(not rendering and self._recording is None)
        missing = self._emptyPlanReason(recipe) if not busy else ''   # AG RS 3
        self._renderButton.setEnabled(not busy and recipe is not None and not missing)
        self._previewButton.setVisible(self._recording is None)
        self._previewButton.setEnabled(not busy and recipe is not None and not missing)
        self._showPlanNote(missing)
        self._cancelButton.setVisible(busy)
        self._progress.setVisible(rendering)
        path = self.outputPath(recipe) if recipe is not None else None
        exists = path is not None and (path.is_file() or path.with_suffix('').is_dir())
        self._renderButton.setText(self.tr('Re-render') if exists else self.tr('Render'))
        self._playButton.setEnabled(exists or self._recording is not None)
        self._playButton.setToolTip(self.tr('Play') if self._playButton.isEnabled() else
                                    self.tr('Not rendered yet: press Render first'))
        self._folderButton.setEnabled(bool(path) or self._recording is not None)
        self._dupButton.setEnabled(recipe is not None or self._recording is not None)

    def _launch(self, preview: bool) -> Optional[RenderJob]:
        if self.isRendering():
            return self._job
        recipe = self.recipeFromForm()
        if recipe is None:
            return None
        if not preview:
            from .animations_render import unavailableReason
            reason = unavailableReason(recipe.fmt)
            if reason:
                self._showNote(self.tr('Render failed: {0}').format(reason))
                return None
        plan = self.framePlan(recipe)
        job = RenderJob(recipe, plan, self._backend, self._recorderFactory, self,
                        path=self.outputPath(recipe),
                        frameSettings=recipe.frameSettings(), preview=preview)
        job.progress.connect(self._onProgress)
        job.finished.connect(self._onFinished)
        job.failed.connect(self._onFailed)
        job.canceled.connect(self._onCanceled)
        self._job = job
        self._firstFrame = None if preview else self._grabFirstFrame()
        if not preview:
            self.renderStarted.emit(recipe.id)
        job.start()
        self._updateButtons()
        return job

    def _grabFirstFrame(self):
        """The view as it is before the first frame is rendered (PKG-12)."""
        try:
            from foamflow.view.results.workspace import saved_thumbs
            window = self._backend.renderWindow()
            if window is None:
                return None
            return saved_thumbs.grabRenderWindow(window)
        except Exception:
            logger.debug('animations: first frame not grabbed', exc_info=True)
            return None

    def _storeFirstFrame(self, path) -> None:
        """Keep a first-frame thumbnail beside the case results; a GIF is decoded
        directly, other formats use the frame grabbed when the render started."""
        from foamflow.view.results.workspace import saved_thumbs
        image = getattr(self, '_firstFrame', None)
        self._firstFrame = None
        if Path(path).suffix.lower() == '.gif' or image is None:
            return
        saved_thumbs.storeThumb(saved_thumbs.animationKey(path), image)

    def render(self, *_a) -> Optional[RenderJob]:
        return self._launch(preview=False)

    def preview(self, *_a):
        """Play the recipe's frames in the viewport without saving; a
        recording is opened in the system player."""
        if self._recording is not None:
            return bool(self._opener(str(self._recording.path)))
        return self._launch(preview=True)

    def play(self, *_a) -> bool:
        if self._recording is not None:
            return bool(self._opener(str(self._recording.path)))
        path = self.outputPath()
        if path is None:
            return False
        if self._current is not None and self._current.fmt == 'png':
            path = path.with_suffix('')
        if not path.exists():
            self._showNote(self.tr('Render it first.'))
            return False
        return bool(self._opener(str(path)))

    def showInFolder(self, *_a) -> bool:
        if self._recording is not None:
            return bool(self._revealer(Path(self._recording.path)))
        path = self.outputPath()
        if path is None:
            return False
        if self._current is not None and self._current.fmt == 'png':
            path = path.with_suffix('')
        if not path.exists():
            path = path.parent
            path.mkdir(parents=True, exist_ok=True)
        return bool(self._revealer(path))

    def cancelRender(self, *_a) -> None:
        if self._job is not None:
            self._job.cancel()

    def _onProgress(self, done: int, total: int) -> None:
        self._progress.setRange(0, max(1, total))
        self._progress.setValue(done)
        if self._job is not None and not self._job.isPreview():
            self._cancelButton.setText(self.tr('Cancel {0} %').format(
                int(round(100 * done / max(1, total)))))
            recipe = next((r for r in self._recipes if r.id == self._job.recipeId()), None)
            if recipe is not None:
                self._refreshRow(recipe)
        self._updateButtons()

    def _finishJob(self) -> None:
        self._job = None
        self._progress.setValue(0)
        self._cancelButton.setText(self.tr('Cancel'))
        self._updateButtons()

    def _onFinished(self, path) -> None:
        preview = self._job is not None and self._job.isPreview()
        size = getattr(self._job, 'frameSize', None)
        recipeId = self._job.recipeId() if self._job is not None else None
        self._finishJob()
        if preview or path is None:
            return
        self._showNote(savedNote(self.tr, path, size))
        self._noteRendered(recipeId, path)
        try:
            self._storeFirstFrame(path)
        except Exception:
            logger.debug('animations: thumbnail not stored', exc_info=True)
        try:
            self._announce(path)
        except Exception:
            logger.debug('animations: announce failed', exc_info=True)
        self.refreshRecordings()
        self.renderFinished.emit(path)

    def _onFailed(self, message: str) -> None:
        self._finishJob()
        self._showNote(self.tr('Render failed: {0}').format(message))

    def _onCanceled(self) -> None:
        self._finishJob()
        self._showNote(self.tr('Render canceled; no file was kept.'))

    def showTab(self, name: str) -> None:       # parity with other pages
        return None

    # ---- AG RS 3: an empty frame plan ----------------------------------- #
    def _buildPlanNote(self) -> QLabel:
        """The note under Preview / Render that says why they are off."""
        self._planNote = QLabel('')
        self._planNote.setObjectName('results.animations.planNote')
        self._planNote.setWordWrap(True)
        self._planNote.setVisible(False)
        return self._planNote

    def _showPlanNote(self, text: str) -> None:
        note = getattr(self, '_planNote', None)
        if note is not None:
            note.setText(text)
            note.setVisible(bool(text))

    def _emptyPlanReason(self, recipe) -> str:
        """'' when ``recipe`` has frames to render (or there is no recipe);
        otherwise the selection that is missing, for the note by the buttons."""
        if recipe is None:
            return ''
        shows = getattr(self._backend, 'showsGraphic', None)
        if recipe.type == 'time' and shows is not None and self._times and not recipe.graphics and not shows():
            return self.tr('Nothing in the view changes with time: show a graphic, or tick one above.')
        try:
            if self.framePlan(recipe):
                return ''
            total = self.frameTotal(recipe)
        except Exception:
            logger.debug('animations: frame plan unavailable', exc_info=True)
            return ''
        if recipe.type == 'time':
            if not self._times:
                return self.tr('No frames: the case has no written times yet.')
            if total == 0:
                return self.tr('No frames: the From / To time range holds no written time.')
        elif recipe.type == 'camera' and total == 0:
            return self.tr('No frames: save at least two named views first.')
        elif recipe.type == 'orbit' and total == 0:
            return self.tr('No frames: set the number of turns.')
        return self.tr('No frames: the Frames start-to-end window is empty.')


def recorderParameterNames() -> set:
    """Constructor keywords of the real VideoRecorder (used by tests)."""
    from foamflow.base.render.exporters import VideoRecorder
    return set(inspect.signature(VideoRecorder.__init__).parameters) - {'self'}


def registerPages(registry) -> None:
    # resolved by name: MenuItem is the navigator's enum and the facade guard
    # (test_gfx_w3b_facade_guard) counts a static import of that view package
    from foamflow.view.main_window.navigator_view import MenuItem
    registry.register(MenuItem.MENU_RESULTS_ANIMATIONS,
                      lambda workspace: AnimationsPage(workspace))


# Narrow-sheet widgets, imported last so the lines cited above keep their
# numbers; the names are resolved when the page is built at run time.
from foamflow.view.widgets.narrow_widgets import (  # noqa: E402
    WrapBox, WrapCheckBox, WrapRowLayout, chevronInText)
from foamflow.view.results.workspace.path_field import (  # noqa: E402
    ElidedPathEdit, pathBlock)

# fx3 (P-A5C-7): a time animation captured every frame before its time was
# applied.  ``prepareFrame`` moves the clock (``setIndex``), whose listener
# starts ``applyTime`` as a task, and returns a second ``applyTime`` for the same
# time; ``_whenDone`` schedules that one AFTER the task, so it finds the
# controller busy, parks the time as pending and returns at once: the frame was
# grabbed while the first apply was still reading, and journey 5's GIF showed
# the starting time's particles in all five frames.  The frame now also waits
# (bounded) until the controller is idle, i.e. the requested time is on screen.
# Appended at the end so no earlier line moves.
import asyncio as _fx3_asyncio  # noqa: E402

FRAME_TIME_APPLY_TIMEOUT_S = 120.0
_prepareFrameBase = WorkspaceBackend.prepareFrame


def _prepareFrameApplied(self, recipe, k, plan):
    pending = _prepareFrameBase(self, recipe, k, plan)
    if getattr(recipe, 'type', None) != 'time' or pending is None:
        return pending
    controller = self._controller()
    isBusy = getattr(controller, 'isBusy', None)
    if isBusy is None:
        return pending

    async def _applied():
        await pending
        loop = _fx3_asyncio.get_running_loop()
        deadline = loop.time() + FRAME_TIME_APPLY_TIMEOUT_S
        while isBusy():
            if loop.time() > deadline:
                raise TimeoutError(f'frame {k}: time {plan[k]} was not applied within '
                                   f'{FRAME_TIME_APPLY_TIMEOUT_S:g} s')
            await _fx3_asyncio.sleep(0.02)

    return _applied()


_prepareFrameApplied.__doc__ = _prepareFrameBase.__doc__
WorkspaceBackend.prepareFrame = _prepareFrameApplied


# AH RX P1-12 / P2-04: the frame-preparation task's RESULT decides what comes
# next.  ``_whenDone`` above called the capture once the task finished, even
# when it raised, so a failed time load still counted a frame and the job could
# emit ``finished``.  A failure now ends the job in ``failed``; the task is
# returned so Cancel can cancel it, and a late completion after the job ended is
# discarded (``_capture`` and ``_failLate`` check ``_done``).  Appended at the
# end so no earlier line moves.
def _whenFrameReady(pending, callback, failed):
    """Run ``callback`` once ``pending`` (None or an awaitable) succeeded, or
    ``failed(exc)`` if it raised.  Returns the asyncio task (None when the work
    ran synchronously)."""
    import asyncio
    if pending is None or not hasattr(pending, '__await__'):
        callback()
        return None
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(pending)
        except Exception as exc:                       # noqa: BLE001
            logger.error('animations: frame step failed', exc_info=exc)
            failed(exc)
            return None
        finally:
            loop.close()
        callback()
        return None
    from foamflow.core_utils.tasks import spawn
    task = spawn(pending, name='animation frame', report=False)   # the callback owns errors

    def done(t):
        if t.cancelled():
            return                     # Cancel already ended the job
        exc = t.exception()
        if exc is not None:
            logger.error('animations: frame preparation failed', exc_info=exc)
            failed(exc)
        else:
            callback()
    task.add_done_callback(done)
    return task


def _renderJobFailLate(self, exc) -> None:
    """A preparation failure, unless the job already ended (cancelled)."""
    if self._done:
        return
    self._pending = None
    self._fail(exc)


RenderJob._failLate = _renderJobFailLate


# ---------------------------------------------------------------------------
# The command layer (S6-5 part d). The page's actions run as the operations
# workspace.animations.* (commands/workspace/animation_ops.py) on the live page
# (provider 'animations'), used while a project is open; the operations call
# the old bodies, kept as ...Local. Appended at the end so no earlier line moves.
import contextlib as _cmdContext  # noqa: E402

import shiboken6 as _shiboken  # noqa: E402

from foamflow.commands.shell import host as _cmdHost  # noqa: E402
from foamflow.commands.workspace import animation_ops as _animOps  # noqa: E402

_ANIM_PART = _animOps.PART


def _animCommands(page) -> bool:
    """Route through the operations: a project is open, ``page`` is the live
    page and no operation of it is running already."""
    if getattr(page, '_cmdInside', 0):
        return False
    prov = _cmdHost.attached(_ANIM_PART)
    return _animOps.store_open() and prov is not None and prov.owns(page)


@_cmdContext.contextmanager
def _inside(page):
    page._cmdInside = getattr(page, '_cmdInside', 0) + 1
    try:
        yield
    finally:
        page._cmdInside -= 1


def _formValues(page) -> dict:
    recipe = page.recipeFromForm()
    data = recipe.toDict() if recipe is not None else {}
    return {k: data[k] for k in _animOps.FIELDS if k in data}


class AnimationsCommandHost:
    """The live Animations page, as seen by the command layer. Each method
    runs the page's own body and keeps its return value for the page's slot
    (``_cmdNative``)."""

    def __init__(self, page):
        self._page = page

    def alive(self) -> bool:
        return _shiboken.isValid(self._page)

    def owns(self, widget) -> bool:
        return widget is self._page

    def _run(self, fn, *a, **k):
        p = self._page
        with _inside(p):
            value = fn(*a, **k)
        p._cmdNative = value
        return value

    # ---- queries
    def state(self) -> dict:
        p = self._page
        cur = p.currentRecipe()
        form = p.recipeFromForm() if cur is not None else None
        job = p._job
        path = p.outputPath(cur) if cur is not None else None
        buttons = {n: [b.isEnabled(), b.isVisibleTo(p), b.text()] for n, b in (
            ('render', p._renderButton), ('preview', p._previewButton), ('cancel', p._cancelButton),
            ('play', p._playButton), ('show_in_folder', p._folderButton), ('duplicate', p._dupButton))}
        return {'recipes': [r.toDict() for r in p.recipes()],
                'recordings': [{'name': e.name, 'path': str(e.path)} for e in p.recordings()],
                'current': cur.id if cur is not None else None,
                'recording': str(p._recording.path) if p._recording is not None else None,
                'form': form.toDict() if form is not None else None,
                'frames': p.frameTotal(form) if form is not None else 0,
                'output': str(path) if path is not None else None,
                'rendering': p.isRendering(), 'preview': bool(job is not None and job.isPreview()),
                'progress': [p._progress.value(), p._progress.maximum()],
                'note': p._note.text(), 'plan_note': p._planNote.text(), 'buttons': buttons,
                'sections': {k: g.isExpanded() for k, g in p._sections.items()}}

    # ---- recipes
    def new(self, kind='time') -> dict:
        recipe = self._run(self._page.newRecipeLocal, kind)
        return {'id': recipe.id, 'recipe': recipe.toDict()}

    def select(self, item) -> dict:
        from foamflow.commands.errors import NotFound
        p = self._page
        rows = [i for i in range(p._list.count())
                if (p._list.item(i).data(Qt.ItemDataRole.UserRole) or (None, None))[1] == item]
        if not rows:
            raise NotFound(f'no gallery row {item!r}', field='item')
        row = rows[0]
        if p._list.currentRow() != row:
            p._list.blockSignals(True)
            p._list.setCurrentRow(row)
            p._list.blockSignals(False)
        self._run(p._rowChangedLocal, row)
        return {'current': p._current.id if p._current is not None else None,
                'recording': str(p._recording.path) if p._recording is not None else None}

    def _apply(self, values: dict, folder) -> None:
        """Put the values the form does not show yet into its fields."""
        p = self._page
        now = _formValues(p)
        combos = {'type': p._type, 'camera': p._camera, 'step': p._step, 'fps': p._fps, 'fmt': p._fmt,
                  'resolution': p._resolution, 'bitrate': p._bitrate, 'scale': p._scale,
                  'background': p._background}
        p._loading = True
        try:
            for key, value in values.items():
                if now.get(key) == value:
                    continue
                if key in combos:
                    p._setCombo(combos[key], value)
                elif key == 'graphics':
                    for name, chip in p._chipButtons.items():
                        chip.setChecked(name in set(value or ()))
                elif key in ('timeFrom', 'timeTo'):
                    spin = p._timeFrom if key == 'timeFrom' else p._timeTo
                    spin.setValue(float(value) if value is not None else
                                  (spin.minimum() if key == 'timeFrom' else spin.maximum()))
                elif key in ('turns',):
                    p._turns.setValue(float(value))
                elif key in ('sweepSteps', 'quality'):
                    (p._sweepSteps if key == 'sweepSteps' else p._quality).setValue(int(value))
                elif key == 'f0':
                    p._start.setValue(int(value))
                elif key == 'f1':
                    p._end.setValue(int(value) if value else p._end.maximum())
                elif key in ('loop', 'offscreen', 'legend', 'stamp'):
                    getattr(p, '_' + key).setChecked(bool(value))
                elif key == 'name':
                    p._name.setText(str(value))
            if folder is not None and p._folder.text().strip() != str(folder).strip():
                p._folder.setText(str(folder))
        finally:
            p._loading = False

    def set(self, values=None, folder=None) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        p = self._page
        if p._current is None:
            raise PreconditionFailed('select a recipe (a recording is read-only)', reason='no_recipe')
        self._apply(dict(values or {}), folder)
        self._run(p._formChangedLocal)
        return {'recipe': p._current.toDict()}

    def duplicate(self) -> dict:
        copy = self._run(self._page.duplicateLocal)
        return {'id': copy.id if copy is not None else None}

    def delete(self, id=None) -> dict:
        from foamflow.commands.errors import NotFound
        p = self._page
        recipe = p._current if id is None else next((r for r in p.recipes() if r.id == id), None)
        if recipe is None:
            raise NotFound(f'no recipe {id!r}' if id else 'no recipe is selected', field='id')
        return {'deleted': bool(self._run(p.deleteRecipeLocal, recipe, confirm=False))}

    def rename(self, name=None) -> dict:
        p = self._page
        if name is None:
            self._run(p.renameRecipeLocal)
        else:
            self.set({'name': name})
        return {'name': p._name.text()}

    # ---- the run buttons
    def preview(self) -> dict:
        value = self._run(self._page.previewLocal)
        return {'started': isinstance(value, RenderJob), 'opened': value is True}

    def render(self) -> dict:
        p = self._page
        job = self._run(p.renderLocal)
        path = p.outputPath() if job is not None else None
        return {'started': job is not None, 'id': job.recipeId() if job is not None else None,
                'path': str(path) if path is not None else None}

    def cancel(self) -> dict:
        p = self._page
        running = p.isRendering()
        self._run(p.cancelRenderLocal)
        return {'cancelled': running}

    def play(self) -> dict:
        return {'opened': bool(self._run(self._page.playLocal))}

    def showInFolder(self) -> dict:
        return {'shown': bool(self._run(self._page.showInFolderLocal))}

    def editCameraPath(self) -> dict:
        p = self._page
        self._run(p._editCameraPathLocal)
        return {'opened': getattr(p._workspace, '_openAnimationTool', None) is not None}


_AnimationsPageInitNoCommands = AnimationsPage.__init__


def _animationsPageInit(self, *a, **k):
    _AnimationsPageInitNoCommands(self, *a, **k)
    _cmdHost.attach(_ANIM_PART, AnimationsCommandHost(self))


_animationsPageInit.__wrapped__ = _AnimationsPageInitNoCommands
AnimationsPage.__init__ = _animationsPageInit


def _routeSlot(name: str, op: str, params=lambda self, *a, **k: {}, gate=None):
    local = getattr(AnimationsPage, name)
    setattr(AnimationsPage, name + 'Local', local)

    def routed(self, *a, **k):
        if not _animCommands(self) or (gate is not None and not gate(self, *a, **k)):
            return local(self, *a, **k)
        self._cmdNative = None
        _cmdHost.via(_ANIM_PART, op, params(self, *a, **k), lambda: local(self, *a, **k), owner=self,
                     log=logger)
        native, self._cmdNative = self._cmdNative, None
        return native

    routed.__name__, routed.__wrapped__ = name, local
    routed.__qualname__ = f'AnimationsPage.{name}'
    setattr(AnimationsPage, name, routed)


def _rowItem(self, row, *_a):
    item = self._list.item(row) if row >= 0 else None
    data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
    return data[1] if data else None


_routeSlot('newRecipe', 'workspace.animations.new', lambda self, kind='time', **k: {'kind': kind},
           gate=lambda self, kind='time', *, persist=True, **overrides: persist and not overrides)
_routeSlot('duplicate', 'workspace.animations.duplicate')
_routeSlot('renameRecipe', 'workspace.animations.rename')
_routeSlot('preview', 'workspace.animations.preview')
_routeSlot('render', 'workspace.animations.render')
_routeSlot('cancelRender', 'workspace.animations.cancel')
_routeSlot('play', 'workspace.animations.play')
_routeSlot('showInFolder', 'workspace.animations.show_in_folder')
_routeSlot('_editCameraPath', 'workspace.animations.edit_camera_path')
_routeSlot('_formChanged', 'workspace.animations.set',
           lambda self, *a: {'values': _formValues(self), 'folder': self._folder.text().strip()},
           gate=lambda self, *a: not self._loading and self._current is not None)
_routeSlot('_rowChanged', 'workspace.animations.select', lambda self, row, *a: {'item': _rowItem(self, row)},
           gate=lambda self, row, *a: _rowItem(self, row) is not None)

_deleteRecipeLocal = AnimationsPage.deleteRecipe
AnimationsPage.deleteRecipeLocal = _deleteRecipeLocal


def _routedDeleteRecipe(self, recipe=None, confirm: bool = True) -> bool:
    """The window asks its question; the yes is the operation's confirm."""
    target = recipe or self._current
    if not _animCommands(self) or target is None or target not in self._recipes:
        return _deleteRecipeLocal(self, recipe, confirm)
    if confirm:
        from PySide6.QtWidgets import QMessageBox
        button = QMessageBox.question(
            self, self.tr('Delete animation'),
            self.tr('Delete the animation recipe {0}? Files it already wrote are kept.').format(target.id))
        if button != QMessageBox.StandardButton.Yes:
            return False
    self._cmdNative = None
    _cmdHost.via(_ANIM_PART, 'workspace.animations.delete', {'id': target.id, 'confirm': True},
                 lambda: _deleteRecipeLocal(self, target, False), owner=self, log=logger)
    native, self._cmdNative = self._cmdNative, None
    return bool(native)


_routedDeleteRecipe.__name__, _routedDeleteRecipe.__wrapped__ = 'deleteRecipe', _deleteRecipeLocal
_routedDeleteRecipe.__qualname__ = 'AnimationsPage.deleteRecipe'
AnimationsPage.deleteRecipe = _routedDeleteRecipe


# ---------------------------------------------------------------------- #
# defect stage (tail, cited lines keep their place)
# ---------------------------------------------------------------------- #
def _formRefusals(page, values: dict) -> list:
    """FF-0289: what the form cannot hold, per field, before anything is put
    into it: a choice its combo does not list, a number outside its spin box,
    a graphic it has no chip for, a frame outside the frame window. A value
    equal to the one shown is left alone (the form keeps it)."""
    from foamflow.commands.errors import FieldError
    p = page
    now = _formValues(p)
    combos = {'type': p._type, 'camera': p._camera, 'step': p._step, 'fps': p._fps, 'fmt': p._fmt,
              'resolution': p._resolution, 'bitrate': p._bitrate, 'scale': p._scale,
              'background': p._background}
    spins = {'turns': p._turns, 'sweepSteps': p._sweepSteps, 'quality': p._quality,
             'timeFrom': p._timeFrom, 'timeTo': p._timeTo}
    out = []
    changed = {k: v for k, v in values.items() if now.get(k) != v}
    for key, value in changed.items():
        if key in combos:
            items = [combos[key].itemData(i) for i in range(combos[key].count())]
            if value not in items:
                out.append(FieldError(f'values.{key}', 'not_a_choice', f'{value!r} is not one of {items}'))
        elif key in spins and value is not None:
            lo, hi = spins[key].minimum(), spins[key].maximum()
            if not lo - 1e-9 <= float(value) <= hi + 1e-9:
                out.append(FieldError(f'values.{key}', 'out_of_range', f'{value!r} is outside {lo:g} .. {hi:g}'))
        elif key == 'graphics':
            missing = [n for n in value or () if n not in p._chipButtons]
            if missing:
                out.append(FieldError('values.graphics', 'not_a_choice',
                                      f'no graphic {missing} in the viewport; one of {sorted(p._chipButtons)}'))
    frames = [k for k in ('f0', 'f1') if k in changed and changed[k]]
    if frames and not out:
        base = p.recipeFromForm()
        data = dict(base.toDict() if base is not None else {})
        data.update({k: v for k, v in changed.items() if k not in ('f0', 'f1')})
        total = max(0, p.frameTotal(AnimationRecipe.fromDict(data)))
        for key in frames:
            if not 0 <= int(changed[key]) <= total:
                out.append(FieldError(f'values.{key}', 'out_of_range',
                                      f'{changed[key]!r} is outside the frame window 0 .. {total}'))
    return out


_setWithoutFormCheck = AnimationsCommandHost.set


def _setChecked(self, values=None, folder=None) -> dict:
    from foamflow.commands.errors import PreconditionFailed, ValidationFailed
    if self._page._current is None:
        raise PreconditionFailed('select a recipe (a recording is read-only)', reason='no_recipe')
    errors = _formRefusals(self._page, dict(values or {}))
    if errors:
        raise ValidationFailed(errors=errors)
    return _setWithoutFormCheck(self, values, folder)


_setChecked.__name__, _setChecked.__wrapped__ = 'set', _setWithoutFormCheck
_setChecked.__qualname__ = 'AnimationsCommandHost.set'
AnimationsCommandHost.set = _setChecked


# ---------------------------------------------------------------------- #
# R-RES C4 (owner yes 2026-11-19): a workspace.animations.* operation writes
# the project store before it returns. The page body still schedules its
# 300 ms save; the operation runs that save at once, so an API client that
# reads the store right after the call sees the change. The window's edits
# run the same operations, so they are written at once too. The page's own
# body (no project open) keeps the timer.
# ---------------------------------------------------------------------- #
_runWithoutStoreWrite = AnimationsCommandHost._run


def _runThenStore(self, fn, *a, **k):
    value = _runWithoutStoreWrite(self, fn, *a, **k)
    p = self._page
    if not getattr(p, '_cmdInside', 0) and p._saveTimer.isActive():
        p.saveRecipes()
    return value


_runThenStore.__name__, _runThenStore.__wrapped__ = '_run', _runWithoutStoreWrite
_runThenStore.__qualname__ = 'AnimationsCommandHost._run'
AnimationsCommandHost._run = _runThenStore


# ---------------------------------------------------------------------------
# FF-0471 (step 4 S4, 2026-11-20): Duplicate gives the copy its own file name.
# The copy kept the source's File name and folder, so a renamed recipe and its
# copy rendered to the same file (the second overwrote the first).  A name
# without "{id}" gets "_<new id>" appended; a "{id}" name is already distinct.
# Re-routed through workspace.animations.duplicate as before.  Appended: the
# lines above are register-cited (FF-H712).
_duplicateSameFile = AnimationsPage.duplicateLocal


def _duplicateOwnFile(self) -> Optional[AnimationRecipe]:
    if self._recording is not None or self._current is None:
        return _duplicateSameFile(self)
    newId = self._nextId()
    name = self._current.name
    if '{id}' not in name:
        name = f'{name.strip() or self._current.id}_{newId}'
    copy = replace(self._current, id=newId, name=name, rendered='', graphics=list(self._current.graphics))
    self._recipes.append(copy)
    self._rebuildList(select=('recipe', copy.id))
    self._scheduleSave()
    return copy


_duplicateOwnFile.__name__ = 'duplicate'
_duplicateOwnFile.__qualname__ = 'AnimationsPage.duplicate'
_duplicateOwnFile.__wrapped__ = _duplicateSameFile
AnimationsPage.duplicate = _duplicateOwnFile
_routeSlot('duplicate', 'workspace.animations.duplicate')


# ---------------------------------------------------------------------------
# FF-0470 (owner's yes 2026-11-20): with nothing left in the gallery (the last
# recipe deleted, no recording in the case) the form is cleared and disabled and
# Duplicate is disabled: before, the deleted recipe's settings stayed shown and
# editable, and edits and Duplicate went nowhere.  Selecting or adding a recipe
# loads the form and enables it again (_loadForm).  Appended: the lines above
# are register-cited (FF-H712).
_rebuildListKeepingForm = AnimationsPage._rebuildList


def _clearForm(self) -> None:
    """No recipe and no recording selected: an empty, disabled form."""
    self._current = None
    self._recording = None
    self._loading = True
    try:
        self._rebuildChips(set())
        self._name.setText('')
        self._folder.setText('')
        for label in (self._title, self._length, self._estimate, self._path):
            label.setText('')
    finally:
        self._loading = False
    for w in self._editable():
        w.setEnabled(False)
    self._showNote(self.tr('No animation: add one with + New animation.'))
    self._updateButtons()


def _rebuildListClearingForm(self, select=None) -> None:
    _rebuildListKeepingForm(self, select)
    if not self._list.count():
        self._clearForm()


AnimationsPage._clearForm = _clearForm
_rebuildListClearingForm.__name__ = '_rebuildList'
_rebuildListClearingForm.__qualname__ = 'AnimationsPage._rebuildList'
_rebuildListClearingForm.__wrapped__ = _rebuildListKeepingForm
AnimationsPage._rebuildList = _rebuildListClearingForm


# ---------------------------------------------------------------------------
# FF-0453 (G3, owner's yes 2026-11-20): workspace.animations.set takes the
# recipe id (commands/workspace/animation_ops.py: without the page it changes
# that stored recipe; on the page it selects that recipe first, as a click on
# its gallery row does).  No id: the selected recipe, as before.
_setSelectedOnly = AnimationsCommandHost.set


def _setById(self, values=None, folder=None, id=None):     # noqa: A002 (the parameter's name)
    p = self._page
    if id is not None and (p._current is None or p._current.id != id):
        if not any(r.id == id for r in p.recipes()):
            from foamflow.commands.errors import NotFound
            raise NotFound(f'no animation recipe {id!r}; enter one of {[r.id for r in p.recipes()]}',
                           field='id')
        self.select(id)
    return _setSelectedOnly(self, values, folder)


_setById.__name__, _setById.__wrapped__ = 'set', _setSelectedOnly
_setById.__qualname__ = 'AnimationsCommandHost.set'
AnimationsCommandHost.set = _setById


# ---------------------------------------------------------------------------
# FF-0462 (one code path, 2026-11-20): the recipes reach the project store only
# through an operation. With a project open and this page attached, the store's
# save outside any running operation calls workspace.animations.save (the page's
# autosave as an operation); that operation, and every other operation of the
# page, runs the former body (_projectStoreSaveLocal) inside itself. No page
# attached or no project: the former body, as before. Appended (FF-H712).
import contextvars as _ff0462Ctx  # noqa: E402

_STORE_SAVE_INSIDE = _ff0462Ctx.ContextVar('animations_store_save_inside', default=False)
_projectStoreSaveLocal = ProjectStore.save


def _projectStoreSaveRouted(self, recipes: list) -> bool:
    from foamflow.commands import CommandError, session
    if _STORE_SAVE_INSIDE.get() or session().depth > 0 or not _animOps.store_open() \
            or _cmdHost.attached(_ANIM_PART) is None:
        return _projectStoreSaveLocal(self, recipes)
    try:
        return bool(session().call('workspace.animations.save', {})['saved'])
    except CommandError as exc:
        logger.warning('animations: the recipes were not saved: %s', exc.message)
        return False


_projectStoreSaveRouted.__name__, _projectStoreSaveRouted.__wrapped__ = 'save', _projectStoreSaveLocal
_projectStoreSaveRouted.__qualname__ = 'ProjectStore.save'
ProjectStore.save = _projectStoreSaveRouted


def _hostSave(self) -> dict:
    token = _STORE_SAVE_INSIDE.set(True)
    try:
        return {'saved': bool(self._run(self._page.saveRecipes))}
    finally:
        _STORE_SAVE_INSIDE.reset(token)


AnimationsCommandHost.save = _hostSave


# GW.6 lane E (widget audit 2026-12-07, results_ws/46, owner approved): What, Time (From and
# to on one row), Frames (Frame rate, Frame range moved here from Output, Frames · length,
# Speed), an open File section (Format moved next to the extension it sets, Folder, File
# name, Full path), then 'Picture and quality' (the rest of Output) closed and last.  Every
# widget and objectName stays; the Output form keeps the rows its visibility rules address.
# Appended so no register-cited line moves (FF-H712).
def _gw6FormOf(widget):
    from foamflow.view.results.disclosure import _containingLayout
    lay = _containingLayout(widget)
    return lay if isinstance(lay, QFormLayout) else None


def _gw6MoveRow(field, target: QFormLayout, at: int, label: str):
    source = _gw6FormOf(field)
    if source is None or source is target:
        return
    taken = source.takeRow(field)
    old = taken.labelItem.widget() if taken.labelItem is not None else None
    if old is not None:
        old.hide()
        old.deleteLater()
    target.insertRow(at, label, field)


def _gw6Regroup(self):
    sections = getattr(self, '_sections', {})
    out, saved, frames = sections.get('output'), sections.get('saved'), sections.get('frames')
    if out is None or saved is None or frames is None:
        return
    framesForm = _gw6FormOf(self._fps)
    savedForm = _gw6FormOf(self._name)
    # Time: From and to side by side
    span = self._timeFrom.parentWidget()
    timeForm = _gw6FormOf(span)
    if timeForm is not None:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        for box in (self._timeFrom, self._timeTo):   # side by side they must still fit the 350 px sheet:
            box.setMinimumWidth(60)                  # the range's text alone asks ~130 px each
        h.addWidget(self._timeFrom, 1)
        h.addWidget(QLabel(self.tr('to')))
        h.addWidget(self._timeTo, 1)
        row.setObjectName('results.animations.timeSpan')
        timeForm.replaceWidget(span, row)
        span.hide()
    # Frames: the frame range moves next to the frame rate
    if framesForm is not None:
        _gw6MoveRow(self._start.parentWidget(), framesForm, 1, self.tr('Frame range'))
    # File: Format first, then Folder, File name, Full path
    if savedForm is not None:
        _gw6MoveRow(self._fmt, savedForm, 0, self.tr('Format'))
    saved._title = self.tr('File')
    saved._toggle.setText(saved._title)
    saved.setCollapsed(False)
    # Picture and quality: what is left of Output, in this order, closed and last
    form = self._outputForm
    order = [self._resolution, self._scale, self._quality.parentWidget(), self._bitrate, self._loop,
             self._background, self._legend.parentWidget(), self._offscreen]
    for i, field in enumerate(order):
        if _gw6FormOf(field) is form:
            taken = form.takeRow(field)
            label = taken.labelItem.widget() if taken.labelItem is not None else None
            form.insertRow(i, label, field) if label is not None else form.insertRow(i, field)
    out._title = self.tr('Picture and quality')
    out._toggle.setText(out._title)
    editor = out.parentWidget().layout()
    editor.removeWidget(out)
    editor.insertWidget(editor.indexOf(saved) + 1, out)


_AnimationsInitNoGw6 = AnimationsPage.__init__


def _animationsInitGw6(self, *args, **kwargs):
    _AnimationsInitNoGw6(self, *args, **kwargs)
    try:
        _gw6Regroup(self)
    except Exception:
        logging.getLogger(__name__).exception('animations page regroup failed')


_animationsInitGw6.__name__ = '__init__'
_animationsInitGw6.__qualname__ = 'AnimationsPage.__init__'
_animationsInitGw6.__wrapped__ = _AnimationsInitNoGw6
from functools import update_wrapper; update_wrapper(_animationsInitGw6, _AnimationsInitNoGw6)   # keep annotations (FF-0770)
AnimationsPage.__init__ = _animationsInitGw6

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402


# RG-91 / RG-90 (R11.26; module tail, so no cited line moves)
def _samePath(path) -> str:
    import os
    return os.path.normcase(os.path.abspath(str(path)))


def _noteRendered(self, recipeId, path) -> None:
    """The recipe remembers its film: a later change of name, folder or field
    does not turn the film into a second card."""
    recipe = next((r for r in self._recipes if r.id == recipeId), None)
    if recipe is None or recipe.rendered == str(path):
        return
    recipe.rendered = str(path)
    self._scheduleSave()


AnimationsPage._noteRendered = _noteRendered

# -*- coding: utf-8 -*-
"""TimeClock: pure-logic playback clock for the Results scene.

The Qt layer supplies the actual timer (QTimer) and calls tick(); this
module owns time-index state, looping, and listener notification so it
stays testable without Qt. Also provides PulseAnimator math for
streamline comet animation (G-P6).
"""
from __future__ import annotations

import bisect
import logging
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

logger = logging.getLogger(__name__)


class TimeClock:
    """Owns the list of available time values and the playback cursor."""

    def __init__(self):
        self._times: List[float] = []
        self._index: int = 0
        self._playing = False
        self._loop = True
        self._fps = 10.0
        self._listeners: List[Callable[[float, int], None]] = []

    # ------------------------------------------------------------------ #
    def setTimes(self, times: Sequence[float]):
        self._times = sorted(float(t) for t in times)
        self._index = min(self._index, max(0, len(self._times) - 1))

    def times(self) -> List[float]:
        return list(self._times)

    def currentTime(self) -> Optional[float]:
        if not self._times:
            return None
        return self._times[self._index]

    def currentIndex(self) -> int:
        return self._index

    def count(self) -> int:
        return len(self._times)

    # ------------------------------------------------------------------ #
    def addListener(self, fn: Callable[[float, int], None]):
        if fn not in self._listeners:
            self._listeners.append(fn)

    def removeListener(self, fn: Callable[[float, int], None]):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _notify(self):
        t = self.currentTime()
        if t is None:
            return
        for fn in list(self._listeners):
            try:
                fn(t, self._index)
            except Exception:
                logger.exception('TimeClock listener failed')

    # ------------------------------------------------------------------ #
    def setIndex(self, index: int):
        if not self._times:
            return
        index = max(0, min(len(self._times) - 1, int(index)))
        if index != self._index:
            self._index = index
            self._notify()

    def setNearestTime(self, timeValue: float):
        if not self._times:
            return
        i = bisect.bisect_left(self._times, timeValue)
        if i >= len(self._times):
            i = len(self._times) - 1
        elif i > 0 and abs(self._times[i - 1] - timeValue) <= abs(self._times[i] - timeValue):
            i -= 1
        self.setIndex(i)

    def first(self):
        self.setIndex(0)

    def last(self):
        self.setIndex(len(self._times) - 1)

    def next(self):
        if self._index + 1 < len(self._times):
            self.setIndex(self._index + 1)
        elif self._loop:
            self.setIndex(0)
        else:
            self.pause()

    def previous(self):
        self.setIndex(self._index - 1)

    # ------------------------------------------------------------------ #
    def play(self):
        self._playing = True

    def pause(self):
        self._playing = False

    def isPlaying(self) -> bool:
        return self._playing

    def setLoop(self, loop: bool):
        self._loop = bool(loop)

    def setFps(self, fps: float):
        self._fps = max(0.1, float(fps))

    def fps(self) -> float:
        return self._fps

    def tick(self):
        """Advance one frame; the Qt layer calls this from its timer at fps."""
        if self._playing:
            self.next()


class PulseAnimator:
    """Parametric comet positions along polylines for pulse animation.

    Given per-line cumulative arc lengths, computes which segment of each
    line is 'lit' at a phase in [0,1). Pure math — the display item maps
    the result onto opacity/point extraction.
    """

    def __init__(self, pulseWidth: float = 0.1, continuous: bool = True):
        self.pulseWidth = max(1e-6, min(1.0, pulseWidth))
        self.continuous = continuous
        self._phase = 0.0
        self._travelled = 0.0

    @property
    def done(self) -> bool:
        """Single mode: the pulse has made its one pass along the lines."""
        return (not self.continuous) and self._travelled >= 1.0

    def advance(self, dt: float, speed: float = 0.2):
        """speed = fraction of line length per second."""
        self._travelled += dt * speed
        self._phase = (self._phase + dt * speed) % 1.0

    def phase(self) -> float:
        return self._phase

    def window(self) -> tuple:
        """Returns (start, end) normalized arc-length window of the pulse.
        end may exceed 1.0; callers wrap when continuous."""
        start = self._phase
        return start, start + self.pulseWidth

    def isLit(self, s: float) -> bool:
        """Is normalized arc position s inside the pulse window?"""
        start, end = self.window()
        if end <= 1.0:
            return start <= s <= end
        return s >= start or s <= (end - 1.0)


class SweepController:
    """Pure controller for sweep-surface animation.

    It yields evenly spaced origins from origin0 to origin1, inclusive, so
    the Qt layer can update clip.origin or a plane scaffold and render/grab
    each frame.
    """

    def __init__(self, origin0, origin1, nSteps: int):
        self.origin0 = tuple(float(v) for v in origin0)
        self.origin1 = tuple(float(v) for v in origin1)
        self.nSteps = max(2, int(nSteps))
        if len(self.origin0) != 3 or len(self.origin1) != 3:
            raise ValueError('Sweep origins must be 3-tuples')

    def origins(self):
        for i in range(self.nSteps):
            t = i / max(1, self.nSteps - 1)
            yield tuple(self.origin0[j] + (self.origin1[j] - self.origin0[j]) * t
                        for j in range(3))


@dataclass
class CameraKeyframe:
    name: str
    camera: dict


class CameraAnimator:
    """Interpolate saved named-view camera dictionaries.

    The actual interpolation uses vtkCameraInterpolator when VTK is present.
    It is imported lazily so TimeClock/PulseAnimator unit tests remain usable
    in environments without VTK.
    """

    def __init__(self, keyframes: Sequence[CameraKeyframe],
                 duration: float = 4.0, fps: float = 24.0):
        if len(keyframes) < 2:
            raise ValueError('Camera animation needs at least two keyframes')
        self.keyframes = list(keyframes)
        self.duration = max(0.1, float(duration))
        self.fps = max(1.0, float(fps))

    def frameCount(self) -> int:
        return max(2, int(round(self.duration * self.fps)))

    def times(self):
        n = len(self.keyframes)
        if n == 1:
            return [0.0]
        return [i / (n - 1) for i in range(n)]

    @staticmethod
    def _applyDict(camera, data: dict):
        camera.SetPosition(*data['position'])
        camera.SetFocalPoint(*data['focalPoint'])
        camera.SetViewUp(*data['viewUp'])
        camera.SetParallelProjection(1 if data.get('parallel') else 0)
        if 'parallelScale' in data:
            camera.SetParallelScale(float(data['parallelScale']))

    def buildInterpolator(self):
        from vtkmodules.vtkRenderingCore import vtkCamera, vtkCameraInterpolator

        interpolator = vtkCameraInterpolator()
        for t, keyframe in zip(self.times(), self.keyframes):
            cam = vtkCamera()
            self._applyDict(cam, keyframe.camera)
            interpolator.AddCamera(t, cam)
        return interpolator

    def applyFrame(self, camera, index: int):
        interpolator = self.buildInterpolator()
        n = self.frameCount()
        t = max(0.0, min(1.0, index / max(1, n - 1)))
        interpolator.InterpolateCamera(t, camera)

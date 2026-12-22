#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""What the time bar does beyond stepping (R11.26, RG-88 / RG-97 / RG-148).

* ``PlaybackRange``: while a case plays, or is rendered, one colour range holds over all
  times, so a colour means the same value in every frame.  The ranges are read once, in the
  volume worker, in pieces (progress), and kept by ``all_times_range``'s cache.  The other
  choice, "each time's own range", is stored with the graphic (``playback.range``).
* ``orbitFrames``: one paced turn of the camera for every place that offers Orbit.
* ``fillMenu``: the entries of the former Time window, now a menu on the time bar.
"""
import asyncio
import logging
import time as _time

from foamflow.base.graphic import props_xml as P
from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)

RANGE_KEY = 'playback.range'
ALL_TIMES, CURRENT = 'all', 'current'
RANGE_CHOICES = (ALL_TIMES, CURRENT)
PIECES = 12             # the times are read in about this many pieces, one progress step each
SECONDS_PER_TURN = 10.0


# ---------------------------------------------------------------------------
# the colour range while playing
# ---------------------------------------------------------------------------
def choice(graphic) -> str:
    stored = P.getStr(getattr(graphic, 'renderOptions', None) or {}, RANGE_KEY, ALL_TIMES)
    return stored if stored in RANGE_CHOICES else ALL_TIMES


def storeChoice(graphic, value: str) -> None:
    """The choice is saved with the project, on the graphic the view belongs to."""
    if value not in RANGE_CHOICES:
        raise ValueError(f'unknown colour range choice {value!r}')
    if choice(graphic) == value:
        return
    graphic.renderOptions[RANGE_KEY] = value
    from foamflow.commands.results_graphics import client
    client.save(graphic)


def rangeWhilePlaying(graphic):
    """(low, high) held for ``graphic`` now, or None."""
    return getattr(graphic, '_playbackRange', None)


def shownGraphics(view) -> list:
    """The graphics on the canvas of ``view`` whose colours follow their data."""
    from foamflow.base.graphic.colour_sharing import colouredByValue
    found, seen = [], set()
    first = getattr(view, '_graphic', None)
    for graphic in ([first] if first is not None else []) + list(
            (getattr(view, '_overlayGraphics', None) or {}).values()):
        if graphic.uuid in seen or getattr(graphic, 'useCustomRange', False):
            continue
        seen.add(graphic.uuid)
        if getattr(graphic, 'field', None) is not None and colouredByValue(graphic):     # else no range to read
            found.append(graphic)
    return found


class PlaybackRange:
    """Holds one colour range over all times on the shown graphics."""

    def __init__(self):
        self._held = []

    def isHeld(self) -> bool:
        return bool(self._held)

    async def hold(self, graphics, times, progress=None) -> bool:
        """Read the ranges and hold them.  ``progress(done, total)`` counts times."""
        from foamflow.view.results.graphics import all_times_range
        times = list(times)
        size = max(4, -(-len(times) // PIECES))
        pieces = [times[i:i + size] for i in range(0, len(times), size)]
        total, done, found = len(times) * len(graphics), 0, []
        for graphic in graphics:
            low = high = None
            for piece in pieces:
                try:
                    rng = await all_times_range.allTimesRange(graphic, times=piece)
                except Exception:       # noqa: BLE001 - an unreadable piece narrows the range, no more
                    logger.warning('colour range of %d times could not be read', len(piece), exc_info=True)
                    rng = None
                if rng is not None:
                    low = rng[0] if low is None else min(low, rng[0])
                    high = rng[1] if high is None else max(high, rng[1])
                done += len(piece)
                if progress is not None:
                    progress(done, total)
            if low is not None:
                found.append((graphic, (low, high)))
        for graphic, rng in found:      # only when every range is known: no half-changed picture
            graphic._playbackRange = rng
            self._held.append(graphic)
        return bool(found)

    def release(self) -> bool:
        held, self._held = self._held, []
        for graphic in held:
            graphic._playbackRange = None
        return bool(held)


class PlaybackPreparation:
    """The step between Play and the first frame, for one ``TimeController``."""

    def __init__(self, controller):
        self._controller = controller
        self._range = PlaybackRange()
        self._task = None
        self.done = self.total = 0

    def isRunning(self) -> bool:
        return self._task is not None and not self._task.done()

    def begin(self) -> bool:
        """True when the ranges are being read first; the controller then starts later."""
        c = self._controller
        view = c._owner
        graphic = getattr(view, '_graphic', None)
        if self._range.isHeld() or graphic is None or choice(graphic) == CURRENT:
            return False
        graphics = shownGraphics(view)
        if not graphics:
            return False
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False
        self.done, self.total = 0, len(graphics) * c.count()
        self._task = tasks.spawn(self._run(graphics, c.times()), owner=c, name='colour ranges over all times')
        return True

    async def _run(self, graphics, times):
        c = self._controller
        try:
            await self._range.hold(graphics, times, self._progress)
        finally:
            self._task = None
        if not c.isDisposed():
            c._startPlaying()

    def _progress(self, done, total):
        self.done, self.total = done, total
        if not self._controller.isDisposed():
            self._controller.stateChanged.emit()

    def cancel(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()

    def end(self) -> None:
        """Playback is over: each time shows its own range again."""
        self.cancel()
        c = self._controller
        if not self._range.release() or c.isDisposed():
            return
        now = c.currentTime()
        if now is None:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        tasks.spawn(c.applyTime(now), owner=c, name='results time step')

    def release(self) -> None:
        self.cancel()
        self._range.release()


# ---------------------------------------------------------------------------
# Orbit
# ---------------------------------------------------------------------------
class _Escape:
    """Esc stops a running camera turn."""

    def __init__(self, widget):
        self.pressed = False
        self._shortcut = None
        from PySide6.QtWidgets import QWidget
        if issubclass(type(widget), QWidget):
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QKeySequence, QShortcut
            self._shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), widget)
            self._shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            self._shortcut.activated.connect(self.press)
            self._shortcut.activatedAmbiguously.connect(self.press)

    def press(self):
        self.pressed = True

    def remove(self):
        if self._shortcut is not None:
            self._shortcut.setEnabled(False)
            self._shortcut.deleteLater()
            self._shortcut = None


_turning = {}


def stopOrbit(view=None) -> bool:
    """Stop the running turn(s); True when one ran."""
    stopped = [e for key, e in list(_turning.items()) if view is None or key == id(view)]
    for escape in stopped:
        escape.press()
    return bool(stopped)


async def orbitFrames(renderer, frames, refresh, video=None, view=None) -> int:
    """One full turn about the focal point in ``SECONDS_PER_TURN`` seconds, whatever the
    computer's speed; as fast as it goes while recording (each frame is one grab).
    Esc stops it.  Asking again while it turns stops the turn.  Returns the frames shown."""
    from foamflow.view.results.graphics.scene_tools import makeOrbitFrames
    if stopOrbit(view):
        return 0
    frames = max(1, int(frames))
    escape = _turning[id(view)] = _Escape(view)
    pause = SECONDS_PER_TURN / frames
    count = 0
    try:
        for _ in makeOrbitFrames(renderer, nFrames=frames):
            began = _time.perf_counter()
            refresh()
            recording = video is not None and getattr(video, 'recording', False)
            if recording:
                video.grab()
            count += 1
            await asyncio.sleep(0 if recording else max(0.0, pause - (_time.perf_counter() - began)))
            if escape.pressed:
                break
    finally:
        if _turning.get(id(view)) is escape:
            del _turning[id(view)]
        escape.remove()
    return count


# ---------------------------------------------------------------------------
# the menu of the time bar
# ---------------------------------------------------------------------------
def fillMenu(menu, view, tr) -> None:
    """The functions of the former Time window, for the graphic ``view`` shows."""
    menu.clear()
    graphic = getattr(view, '_graphic', None)
    if graphic is None:
        menu.addAction(tr('Show a graphic first')).setEnabled(False)
        return
    view.openTimeToolbar()
    tools = getattr(view, '_timeToolbar', None)
    if tools is None:
        menu.addAction(tr('Show a graphic first')).setEnabled(False)
        return
    video = tools._video
    recording = bool(video is not None and video.recording)

    def add(name, text, slot, tip=''):
        action = menu.addAction(text)
        action.setObjectName(name)
        action.triggered.connect(lambda _checked=False: slot())
        if tip:
            action.setToolTip(tip)
        return action

    menu.setToolTipsVisible(True)
    add('results.timeRecord', tr('Stop recording') if recording else tr('Record a video…'),
        tools._recordButton.click)
    add('results.timeOrbit', tr('Orbit'), tools._orbitButton.click,
        tr('Turn the camera once around the model (Esc stops it)'))
    tools.syncSweepEnabled()
    sweep = add('results.timeSweep', tr('Sweep a clip plane…'), tools._sweepButton.click,
                tools._sweepButton.toolTip())
    sweep.setEnabled(tools._sweepButton.isEnabled())
    add('results.timeCamera', tr('Camera path…'), tools._cameraButton.click,
        tr('Fly the camera through saved views'))
    menu.addSeparator()
    sub = menu.addMenu(tr('Colour range while playing'))
    sub.setObjectName('results.timeRangeMenu')
    from PySide6.QtGui import QActionGroup
    group = QActionGroup(sub)
    for value, text in ((ALL_TIMES, tr('One range over all times')), (CURRENT, tr("Each time's own range"))):
        action = sub.addAction(text)
        action.setObjectName(f'results.timeRange.{value}')
        action.setCheckable(True)
        action.setChecked(choice(graphic) == value)
        group.addAction(action)
        action.triggered.connect(lambda _checked=False, v=value: chooseRange(view, v))


def chooseRange(view, value: str) -> None:
    """The menu's choice, through the operation when the view has one."""
    from foamflow.view.results.graphics import time_toolbar
    controller = view.timeController()
    if controller is None:
        return
    tools = getattr(view, '_timeToolbar', None)
    if tools is None:
        controller.setPlaybackRange(value)
        return
    time_toolbar._runClock(tools, 'results.graphic_view.playback_set', {'colour_range': value},
                           lambda: controller.setPlaybackRange(value))

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""TimeController (WP-23a, R-6): the Results clock, outside any dialog.

``GraphicView`` owns one controller per bound graphic.  ``TimeToolbar`` (the
dialog) and the time strip (WP-23) are *views* of it: they ``attach`` and
``detach``; they never stop it by being closed, except that

  * playback stops when the LAST attached view detaches, when the graphic is
    unbound or rebound (``shutdown``), or on app close;
  * directory polling runs while any view is attached.

After ``shutdown`` every method is a no-op that logs once, so a view holding a
stale reference cannot raise.
"""
import logging

from PySide6.QtCore import QObject, QTimer, Signal
import shiboken6

from foamflow.base.render.animation import TimeClock
from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)


def _times():
    """Resolved at call time through ``time_toolbar`` so a patch of
    ``time_toolbar._availableTimes`` (the historical seam) still applies."""
    from foamflow.view.results.graphics import time_toolbar
    return time_toolbar._availableTimes()


def _resultsContext():
    from foamflow.services.results import result_files
    from foamflow.services.results.results_service import ResultsService
    return ResultsService.instance().context(result_files.case_root())


def _timeText(t) -> str:
    """FA-A55-9: a time whose folder holds no field is marked where it is still named
    (RG-102: the player's own list leaves it out)."""
    if t is None:
        return 't = —'
    text = f't = {t:g}'
    try:
        if not _resultsContext().has_fields(t):
            text += ' (no fields)'
    except Exception:   # no case open: nothing to mark
        logger.debug('time %r: field check skipped', t, exc_info=True)
    return text


def _isFieldless(exc) -> bool:
    from foamflow.services.results.results_context import TimeHasNoFields
    return isinstance(exc, TimeHasNoFields)


def _requireFields(timeValue) -> None:
    """FA-A55-9: refuse a chosen time without fields (TimeHasNoFields, a
    LookupError the toolbar reports); any other failure leaves the old path."""
    from foamflow.services.results.results_context import TimeHasNoFields
    try:
        context = _resultsContext()
        context.require_fields(timeValue)
    except TimeHasNoFields:
        raise
    except Exception:
        logger.debug('time %r: field check skipped', timeValue, exc_info=True)


class TimeController(QObject):
    """Clock, play timer, directory timer and apply-time logic.

    Signals
      timeChanged(float)      the clock moved (index and time value)
      timeApplied(object)     the scene finished applying a time value
      stateChanged()          play / pause / loop / follow / fps / times changed
    """

    timeChanged = Signal(float)
    timeApplied = Signal(object)
    stateChanged = Signal()

    def __init__(self, graphic, sceneManager, refresh, videoController=None,
                 applyTime=None, owner=None, parent=None, pollMs=1000):
        super().__init__(parent)
        self._graphic = graphic
        self._scene = sceneManager
        self._refresh = refresh
        self._video = videoController
        self._applyTimeCallback = applyTime
        self._owner = owner               # the GraphicView (for _updateStamp)
        self._busy = False
        self._pendingTime = None
        self._rangeRecording = False
        self._disposed = False
        self._warned = False
        self._views = []
        self._fps = 5.0
        self._loop = False
        self._followLatest = False
        self._playMode = 'forward'        # P4 VIEW-11: forward / reverse / bounce
        self._direction = 1
        self._bounceTurned = False
        self._reportedTimeFailure = None
        self._fieldlessLatest = None      # FA-A55-9: followed latest time, not written yet
        from foamflow.view.results.graphics.time_playback import PlaybackPreparation
        self._preparation = PlaybackPreparation(self)   # RG-97: one colour range over all times

        self._clock = TimeClock()
        self._clock.setLoop(False)
        self._clock.setTimes(_times())
        try:
            self._clock.setNearestTime(float(graphic.time))
        except (TypeError, ValueError, AttributeError):
            pass
        self._clock.addListener(self._clockChanged)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._directoryTimer = QTimer(self)
        self._directoryTimer.setInterval(pollMs)
        self._directoryTimer.timeout.connect(self.refreshAvailableTimes)

    # ------------------------------------------------------------------ #
    # lifecycle
    def isDisposed(self) -> bool:
        return self._disposed

    def _alive(self) -> bool:
        if self._disposed:
            if not self._warned:
                self._warned = True
                logger.warning('TimeController used after shutdown; ignored')
            return False
        return True

    def attach(self, view) -> None:
        if not self._alive():
            return
        if view not in self._views:
            self._views.append(view)
        self._syncDirectoryTimer()

    def detach(self, view) -> None:
        if self._disposed:
            return
        if view in self._views:
            self._views.remove(view)
        self._pruneViews()
        if not self._views:
            self.pause()
        self._syncDirectoryTimer()

    def _pruneViews(self) -> None:
        # a view destroyed without detaching must not keep playback alive
        self._views = [v for v in self._views
                       if not isinstance(v, QObject) or shiboken6.isValid(v)]

    def viewCount(self) -> int:
        self._pruneViews()
        return len(self._views)

    def _syncDirectoryTimer(self) -> None:
        self._pruneViews()
        if self._views and not self._disposed:
            if not self._directoryTimer.isActive():
                self._directoryTimer.start()
        else:
            self._directoryTimer.stop()

    def shutdown(self) -> None:
        """Stop timers and drop listeners (the old closeEvent duties)."""
        if self._disposed:
            return
        self._timer.stop()
        self._directoryTimer.stop()
        self._clock.removeListener(self._clockChanged)
        self._clock.pause()
        self._disposed = True
        self._preparation.release()
        self._views = []
        self._pendingTime = None
        self._cancelPendingLoads()   # AH RV P1-13: no late load after disposal
        self.stateChanged.emit()

    # ------------------------------------------------------------------ #
    # state
    def clock(self) -> TimeClock:
        return self._clock

    def times(self):
        return self._clock.times()

    def count(self) -> int:
        return self._clock.count()

    def currentIndex(self) -> int:
        return self._clock.currentIndex()

    def currentTime(self):
        return self._clock.currentTime()

    def timeText(self) -> str:
        return _timeText(self._clock.currentTime())

    def fps(self) -> float:
        return self._fps

    def isLoop(self) -> bool:
        return self._loop

    def isFollowLatest(self) -> bool:
        return self._followLatest

    def isBusy(self) -> bool:
        return self._busy

    def isPlaying(self) -> bool:
        return (not self._disposed) and self._timer.isActive()

    def videoController(self):
        return self._video

    def graphic(self):
        return self._graphic

    def sceneManager(self):
        return self._scene

    def refresh(self):
        return self._refresh()

    def setIndex(self, index: int) -> None:
        if self._alive():
            self._clock.setIndex(index)

    def first(self) -> None:
        if self._alive():
            self._clock.first()

    def previous(self) -> None:
        if self._alive():
            self._clock.previous()

    def next(self) -> None:
        if self._alive():
            self._clock.next()

    def latest(self) -> None:
        if self._alive():
            self._clock.last()

    def setFps(self, fps: float) -> None:
        if not self._alive():
            return
        fps = max(0.5, min(60.0, float(fps)))
        if fps == self._fps:
            return
        self._fps = fps
        self._clock.setFps(fps)
        if self._timer.isActive():
            self._timer.setInterval(self._interval())
        self.stateChanged.emit()

    def setLoop(self, on: bool) -> None:
        if not self._alive():
            return
        on = bool(on)
        if on == self._loop:
            return
        self._loop = on
        self._clock.setLoop(on)
        self.stateChanged.emit()

    PLAY_MODES = ('forward', 'reverse', 'bounce')

    def playMode(self) -> str:
        return self._playMode

    def setPlayMode(self, mode: str) -> None:
        """P4 VIEW-11: ``forward``, ``reverse`` or ``bounce`` (ping-pong).

        Loop still decides whether playback stops at the end: forward / reverse
        stop at the last / first step, bounce stops when it is back where the
        pass started; with Loop on all three repeat."""
        if not self._alive():
            return
        mode = str(mode).lower()
        if mode not in self.PLAY_MODES:
            raise ValueError(f'unknown play mode {mode!r}')
        if mode == self._playMode:
            return
        self._playMode = mode
        self._direction = -1 if mode == 'reverse' else 1
        self._bounceTurned = False
        self.stateChanged.emit()

    def setFollowLatest(self, on: bool) -> None:
        if not self._alive():
            return
        on = bool(on)
        if on == self._followLatest:
            return
        self._followLatest = on
        self.stateChanged.emit()

    def _interval(self) -> int:
        return max(20, int(1000.0 / self._fps))

    # ------------------------------------------------------------------ #
    # playback
    def play(self) -> None:
        if not self._alive() or self._timer.isActive():
            return
        if self._clock.count() <= 1 or self._preparation.isRunning():
            return
        if self._preparation.begin():     # RG-97: the first frame waits for the colour range
            self.stateChanged.emit()
            return
        self._startPlaying()

    def isPreparing(self) -> bool:
        """The colour ranges are being read; the first frame follows."""
        return (not self._disposed) and self._preparation.isRunning()

    def preparedTimes(self) -> tuple:
        """(read, all) times while ``isPreparing``."""
        return self._preparation.done, self._preparation.total

    def playbackRange(self) -> str:
        from foamflow.view.results.graphics import time_playback
        return time_playback.choice(self._graphic)

    def setPlaybackRange(self, value: str) -> None:
        """RG-97: 'all' (one colour range over all times) or 'current' (each time's own)."""
        if not self._alive():
            return
        from foamflow.view.results.graphics import time_playback
        before = self.playbackRange()
        time_playback.storeChoice(self._graphic, value)
        if value == before:
            return
        if self.isPlaying() or self.isPreparing():
            self.pause()
            self.play()
        self.stateChanged.emit()

    def _startPlaying(self) -> None:
        if self._disposed or self._timer.isActive():
            return
        self._direction = -1 if self._playMode == 'reverse' else 1
        self._bounceTurned = False
        if self._playMode == 'bounce' and self._clock.currentIndex() >= self._clock.count() - 1:
            self._direction = -1          # a bounce started at the end runs back
        elif self._playMode != 'bounce' and not self._loop:
            # RG-160: a case opens at its last time; Play there starts over instead of stopping at once
            start, end = (0, self._clock.count() - 1)[::self._direction]
            if self._clock.currentIndex() == end:
                self._clock.setIndex(start)
        self._timer.start(self._interval())
        self._clock.play()
        self.stateChanged.emit()

    def pause(self) -> None:
        if self._disposed:
            return
        was = self._timer.isActive() or self._preparation.isRunning()
        self._timer.stop()
        self._clock.pause()
        self._preparation.end()
        if was:
            self.stateChanged.emit()

    def togglePlay(self) -> None:
        if self.isPlaying() or self.isPreparing():
            self.pause()
        else:
            self.play()

    def _tick(self) -> None:
        if self._busy:
            return                     # skip frames while a read is running
        self._timer.setInterval(self._interval())
        if self._playMode != 'forward':
            self._tickModes()
            return
        idx = self._clock.currentIndex()
        if idx >= self._clock.count() - 1 and not self._loop:
            self.pause()
            return
        self._clock.next()

    def _tickModes(self) -> None:
        """P4 VIEW-11: one reverse or bounce step."""
        idx, last = self._clock.currentIndex(), self._clock.count() - 1
        if self._playMode == 'reverse':
            if idx <= 0:
                if not self._loop:
                    self.pause()
                    return
                self._clock.setIndex(last)
                return
            self._clock.setIndex(idx - 1)
            return
        # bounce
        nxt = idx + self._direction
        if nxt < 0 or nxt > last:
            if self._bounceTurned and not self._loop:
                self.pause()
                return
            self._direction = -self._direction
            self._bounceTurned = True
            nxt = idx + self._direction
        self._clock.setIndex(max(0, min(last, nxt)))

    def refreshAvailableTimes(self) -> None:
        """Detect result directories without rebuilding the render widget."""
        if self._disposed:
            return
        try:
            # W1-B: same list the clock was built from
            values = _times()
        except (TypeError, ValueError, OSError):
            return
        if values == self._clock.times():
            self._retryFieldlessLatest()   # FA-A55-9
            return
        was_latest = (
            self._clock.count() > 0
            and self._clock.currentIndex() == self._clock.count() - 1)
        current = self._clock.currentTime()
        self._clock.setTimes(values)
        clamped = self._clock.currentIndex()   # setTimes clamps without notifying
        if self._followLatest or was_latest:
            self._clock.last()
        elif current is not None:
            self._clock.setNearestTime(current)
        self._applySilentMove(current, clamped)   # AH RV P2-03
        self.stateChanged.emit()

    # ------------------------------------------------------------------ #
    # clock -> scene
    def _clockChanged(self, timeValue, index) -> None:
        self.timeChanged.emit(float(timeValue))
        if self._rangeRecording:
            return
        tasks.spawn(self.applyTime(timeValue), owner=self, name='results time step')

    def setRangeRecording(self, on: bool) -> None:
        self._rangeRecording = bool(on)

    async def applyTime(self, timeValue) -> None:
        if self._disposed:
            return
        if self._busy:
            self._pendingTime = timeValue   # W2-E A-07: the latest request wins
            return
        self._busy = True
        try:
            _requireFields(timeValue)   # FA-A55-9
            applied = await (self._applyTimeCallback or self._applyOwnTime)(timeValue)
            if self._disposed:   # AH RV P1-13: a replacement owns the scene now
                return
            if not applied:   # W2-E B-05: a truthy result already moved the scene
                self._scene.updateTime(timeValue)
            self.timeApplied.emit(timeValue)   # W2-E A-07: label = applied time
            getattr(self._owner, '_updateStamp', lambda: None)()  # R5-T2 stamp
            self._refresh()
            if self._video is not None and self._video.recording:
                self._video.grab()
        except Exception as exc:   # GFX-FU-004: a refused time is shown
            from foamflow.view.results.graphics import time_toolbar
            if self._followLatest and _isFieldless(exc):
                # FA-A55-9: the solver is still writing the latest time; not
                # the user's choice, so no box; retried at the next poll
                self._fieldlessLatest = timeValue
                logger.info('latest time not written yet: %s', exc)
            else:
                time_toolbar._reportTimeFailure(self, exc)
        finally:
            self._busy = False
        pending, self._pendingTime = self._pendingTime, None
        if pending is not None and pending != timeValue and not self._disposed:
            await self.applyTime(pending)

    async def _applyOwnTime(self, timeValue):
        from foamflow.view.results.graphics.graphic_view import _resolveTimeDirName
        self._graphic.time = _resolveTimeDirName(timeValue)
        await self._graphic.updatePolyMesh()   # async read (threaded)
        return None   # the controller moves the scene itself

    # ------------------------------------------------------------------ #
    # AH RV helpers (kept at the end of the class)
    def _retryFieldlessLatest(self) -> None:
        """FA-A55-9: re-apply a followed latest time once its fields exist."""
        pending = getattr(self, '_fieldlessLatest', None)
        if pending is None or self._disposed:
            return
        try:
            ready = _resultsContext().has_fields(pending)
        except Exception:
            ready = False
        if ready:
            self._fieldlessLatest = None
            tasks.spawn(self.applyTime(pending), owner=self, name='results time step')

    def _cancelPendingLoads(self) -> None:
        """P1-13: cancel the spawned time steps of this controller, except the
        task that is running this shutdown (it ends at its next check)."""
        import asyncio
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        for task in tuple(tasks.pending(self)):
            if task is not current:
                task.cancel()

    def _applySilentMove(self, previous, clamped) -> None:
        """P2-03: a change of the time list can move the clock without a
        listener call (``setTimes`` clamps the index; an equal index can hold
        a different value).  Apply such a move through the redraw path."""
        if self._disposed or self._clock.currentIndex() != clamped:
            return                      # a setIndex move already notified
        now = self._clock.currentTime()
        if now is None or now == previous:
            return
        self._clockChanged(now, clamped)

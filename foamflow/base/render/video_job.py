#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One video recording, Qt-widget-free (Wave 4 GFX, API_CONTRACTS §3 seam
"video controller").

``VideoRecordingController`` (view/results/graphics/scene_tools.py) kept the
recorder, the overlay restore, the frame capture with its recursion guard,
the frame clock and the finish/abort in one class with its dialogs, timer and
progress bar.  The recording itself lives here so the results API
(``media.record_*``) drives the SAME recorder lifecycle with no dialog; the
controller keeps the QTimer / dialogs / progress and delegates to a VideoJob.
"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)


class VideoJob:
    """A started recording.  ``recorderFactory(path, **kw)`` is
    ``exporters.VideoRecorder`` (passed in so the caller's patchable name is
    used); ``restoreOverlays`` puts the export overlays back."""

    def __init__(self, renderWindow, settings: dict, recorderFactory,
                 restoreOverlays=None, refresh=None, clock=time.monotonic):
        self.renderWindow = renderWindow
        self.settings = dict(settings)
        self._factory = recorderFactory
        self._restoreOverlays = restoreOverlays or (lambda: None)
        self._refresh = refresh
        self._clock = clock
        self.recorder = None
        self.grabbing = False
        self.lastFrameAt = None
        self.frameTimes: list[float] = []
        self.minInterval = 1.0 / max(1.0, float(self.settings.get('fps', 15.0)))

    # ---- lifecycle ------------------------------------------------------ #
    def start(self) -> None:
        """Refresh and open the recorder; on failure the overlays are put
        back and the exception propagates."""
        try:
            if self._refresh is not None:
                self._refresh()
            s = self.settings
            self.recorder = self._factory(
                s['path'], fps=s['fps'], scale=s['scale'], quality=s['quality'],
                bitrate=s.get('bitrate', 0), loop=s.get('loop', True),
                offscreen=s.get('offscreen', False))
        except Exception:
            self.close()
            raise

    @property
    def active(self) -> bool:
        return self.recorder is not None

    def capture(self) -> bool:
        """Add one frame (False when not recording, re-entered, or the
        recorder refused/failed)."""
        if self.recorder is None or self.grabbing:
            return False
        self.grabbing = True
        try:
            added = self.recorder.addFrame(self.renderWindow)
        except Exception:
            logger.exception('video frame grab failed')
            return False
        finally:
            self.grabbing = False
        if added is False:
            return False
        self.lastFrameAt = self._clock()
        self.frameTimes.append(self.lastFrameAt)
        return True

    def throttleDelay(self) -> float:
        """Seconds until the next event capture may run (fps throttle)."""
        if self.lastFrameAt is None:
            return 0.0
        return max(0.0, self.minInterval - (self._clock() - self.lastFrameAt))

    def finish(self):
        """Encode; returns ``(path, truncated, maxFrames)``.  The job is closed
        whether or not encoding succeeds."""
        recorder = self.recorder
        try:
            path = recorder.finish()
            return (path, bool(getattr(recorder, 'truncated', False)),
                    getattr(recorder, 'maxFrames', 0))
        finally:
            self.close()

    def abort(self) -> None:
        recorder = self.recorder
        if recorder is not None:
            try:
                abort = getattr(recorder, 'abort', None)
                if abort is not None:
                    abort()
            except Exception:
                logger.debug('could not abort recorder', exc_info=True)
        self.close()

    def close(self) -> None:
        """Drop the recorder, put the overlays back, refresh (idempotent)."""
        try:
            self._restoreOverlays()
        finally:
            self._restoreOverlays = lambda: None
            self.recorder = None
            refresh, self._refresh = self._refresh, None
            if refresh is not None:
                try:
                    refresh()
                except Exception:
                    logger.debug('refresh after recording failed', exc_info=True)

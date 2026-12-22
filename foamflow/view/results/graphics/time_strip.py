#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Time strip (WP-23, TB-BOT in Results): a second VIEW of the TimeController.

First / previous / play-pause / next / latest, slider, time label, fps, Loop,
Follow latest and "More".  The strip owns no clock and no timer: every control
calls a ``TimeController`` method.  "More" is a menu (RG-88): record, orbit,
sweep, camera path and the colour range while playing (``time_playback.fillMenu``);
the separate Time window is gone.

Coordinator wiring (TB-BOT, Results only)::

    strip = TimeStrip(parent)
    strip.bindView(graphicView)          # follows timeControllerChanged
    layout.addWidget(strip)

The strip never keeps a disposed controller: on ``timeControllerChanged(None)``
(unbind, or the first half of a rebind) it detaches and disables itself.
"""
import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSlider, QToolButton, QWidget)
import shiboken6

logger = logging.getLogger(__name__)


class TimeStrip(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.timeStrip')
        self._controller = None
        self._view = None
        self._updating = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)

        def btn(name, text, tip, slot):
            b = QToolButton()
            b.setObjectName(name)
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            layout.addWidget(b)
            return b

        self._firstButton = btn('results.timeFirst', '⏮', self.tr('First'),
                                lambda: self._call('first'))
        self._prevButton = btn('results.timePrevious', '◀', self.tr('Previous'),
                               lambda: self._call('previous'))
        self._playButton = btn('results.timePlay', '▶', self.tr('Play / pause'),
                               lambda: self._call('togglePlay'))
        self._nextButton = btn('results.timeNext', '▶|', self.tr('Next'),
                               lambda: self._call('next'))
        self._latestButton = btn('results.timeLatest', '⏭', self.tr('Latest'),
                                 lambda: self._call('latest'))

        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setObjectName('results.timeSlider')
        self._slider.valueChanged.connect(self._sliderMoved)
        self._slider.setToolTip(self.tr('Time step (the time in s is shown to the right)'))
        layout.addWidget(self._slider, stretch=1)

        self._timeLabel = QLabel('')
        self._timeLabel.setObjectName('results.timeLabel')
        layout.addWidget(self._timeLabel)

        layout.addWidget(QLabel(self.tr('fps')))
        # P3 VT-08: out-of-range or unreadable fps is refused with a red frame and
        # a tooltip instead of a silent revert.
        from foamflow.view.results.workspace.input_feedback import CheckedDoubleSpinBox
        self._fps = CheckedDoubleSpinBox(decimals=1, minimum=0.5, maximum=60.0)
        self._fps.setToolTip(self.tr('Playback speed in frames per second (0.5 to 60)'))
        self._fps.setObjectName('results.timeFps')
        self._fps.valueChanged.connect(self._fpsChanged)
        layout.addWidget(self._fps)

        self._loop = QCheckBox(self.tr('Loop'))
        self._loop.setObjectName('results.timeLoop')
        self._loop.toggled.connect(lambda on: self._call('setLoop', on))
        layout.addWidget(self._loop)

        from foamflow.view.results.graphics.time_play_mode import makePlayModeCombo
        self._playMode = makePlayModeCombo(   # P4 VIEW-11
            'results.timePlayMode', lambda mode: self._call('setPlayMode', mode))
        layout.addWidget(self._playMode)

        self._follow = QCheckBox(self.tr('Follow latest'))
        self._follow.setObjectName('results.timeFollowLatest')
        self._follow.toggled.connect(lambda on: self._call('setFollowLatest', on))
        layout.addWidget(self._follow)

        # RG-139: a running recording is seen on the bar, and stopped there
        self._recording = QPushButton(self.tr('● Recording'))
        self._recording.setObjectName('results.timeRecording')
        self._recording.setToolTip(self.tr('A video is being recorded. Click to stop.'))
        self._recording.setProperty('shellText', True)
        self._recording.clicked.connect(self._stopRecording)
        self._recording.hide()
        layout.addWidget(self._recording)

        self._dialogButton = QPushButton(self.tr('More'))
        self._dialogButton.setObjectName('results.timeDialog')
        self._dialogButton.setToolTip(self.tr(
            'Record a video, orbit, sweep a clip plane, camera path, colour range while playing'))
        self._menu = QMenu(self._dialogButton)
        self._menu.setObjectName('results.timeMenu')
        self._menu.aboutToShow.connect(self._fillMenu)
        self._dialogButton.setMenu(self._menu)
        # P3 VT-10: never squeezed below its text (it was clipped to "ime.")
        self._dialogButton.setProperty('shellText', True)       # as wide as its word, not one glyph cell
        self._dialogButton.setMinimumWidth(
            self._dialogButton.fontMetrics().horizontalAdvance(self._dialogButton.text()) + 20)     # + the menu arrow
        layout.addWidget(self._dialogButton)
        from foamflow.view.results.graphics.scene_tools import recordingStrips
        recordingStrips.add(self)             # told when a recording starts or ends, whoever started it

        self._sync()

    # ------------------------------------------------------------------ #
    # binding
    def bindView(self, graphicView) -> None:
        """Follow ``graphicView.timeControllerChanged`` and adopt its current
        controller (None when no graphic is bound)."""
        if self._view is graphicView:
            return
        self.unbindView()
        self._view = graphicView
        graphicView.timeControllerChanged.connect(self.setController)
        current = None
        if getattr(graphicView, '_graphic', None) is not None:
            try:
                current = graphicView.timeController()
            except Exception:
                logger.exception('time controller unavailable')
        self.setController(current)

    def unbindView(self) -> None:
        view, self._view = self._view, None
        if view is not None and shiboken6.isValid(view):
            try:
                view.timeControllerChanged.disconnect(self.setController)
            except (RuntimeError, TypeError):
                pass
        self.setController(None)

    def controller(self):
        return self._controller

    def setController(self, controller) -> None:
        if controller is not None and controller.isDisposed():
            controller = None            # never cache a disposed controller
        if controller is self._controller:
            self._sync()
            return
        old, self._controller = self._controller, None
        if old is not None and shiboken6.isValid(old):
            for sig, slot in ((old.timeChanged, self._onTimeChanged),
                              (old.timeApplied, self._onTimeApplied),
                              (old.stateChanged, self._onState)):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            old.detach(self)             # no-op on a disposed controller
        if controller is not None:
            controller.timeChanged.connect(self._onTimeChanged)
            controller.timeApplied.connect(self._onTimeApplied)
            controller.stateChanged.connect(self._onState)
            controller.attach(self)
            self._controller = controller
        self._sync()

    def _live(self):
        c = self._controller
        if c is None or not shiboken6.isValid(c) or c.isDisposed():
            return None
        return c

    # ------------------------------------------------------------------ #
    # controls -> controller
    def _call(self, method, *args):
        c = self._live()
        if c is not None:
            getattr(c, method)(*args)

    def _sliderMoved(self, value):
        if self._updating:
            return
        try:
            from foamflow.base.render.time_cache import cancelPrefetch
            cancelPrefetch()
        except Exception:
            logger.exception('failed to cancel time prefetch')
        self._call('setIndex', value)

    def _fpsChanged(self, value):
        if not self._updating:
            self._call('setFps', value)

    def _fillMenu(self):
        from foamflow.view.results.graphics import time_playback
        view = self._view
        if view is not None and shiboken6.isValid(view):
            time_playback.fillMenu(self._menu, view, self.tr)

    def _syncRecording(self):
        c = self._live()
        video = c.videoController() if c is not None else None
        on = bool(video is not None and getattr(video, 'recording', False))
        if on == self._recording.isHidden():
            if on:
                from foamflow.view.theming.colors import tokenHex
                self._recording.setStyleSheet(f'color: {tokenHex("status.err")}; font-weight: bold;')
            self._recording.setVisible(on)

    def _stopRecording(self):
        view = self._view
        if view is None or not shiboken6.isValid(view):
            return
        view.openTimeToolbar()
        tools = getattr(view, '_timeToolbar', None)
        if tools is not None and tools._video is not None and tools._video.recording:
            tools._recordButton.click()
        self._syncRecording()

    def reveal(self) -> bool:
        """Bring the bar this strip sits on into view (the shell gives ``revealBar``)."""
        show = getattr(self, 'revealBar', None)
        if callable(show):
            show()
        return self.isVisible()

    # ------------------------------------------------------------------ #
    # controller -> controls
    def _onState(self):
        self._sync()

    def _onTimeChanged(self, _timeValue):
        c = self._live()
        if c is None:
            return
        self._updating = True
        try:
            self._slider.setValue(c.currentIndex())
            self._timeLabel.setText(_withUnit(c.timeText()))
            self._slider.setToolTip(self._sliderTip(c))
        finally:
            self._updating = False

    def _sliderTip(self, c) -> str:
        """P3 VT-10: the slider says which time it stands on, with its unit."""
        return self.tr('Time %(t)s (step %(i)d of %(n)d)') % {
            't': _withUnit(c.timeText()), 'i': c.currentIndex() + 1, 'n': max(1, c.count())}

    def _onTimeApplied(self, timeValue):
        try:
            self._timeLabel.setText(f't = {float(timeValue):g} s')
        except (TypeError, ValueError):
            self._timeLabel.setText(f't = {timeValue}')

    def _sync(self):
        c = self._live()
        if c is None:
            self.setEnabled(False)
            self._timeLabel.setText(self.tr('no graphic'))
            self._playButton.setText('▶')
            self._syncRecording()
            return
        self.setEnabled(True)
        self._updating = True
        try:
            self._slider.setRange(0, max(0, c.count() - 1))
            self._slider.setValue(c.currentIndex())
            multi = c.count() > 1     # FA-A50-8: stepping and playback need more than one time
            for w in (self._firstButton, self._prevButton, self._playButton, self._nextButton,
                      self._slider, self._fps, self._loop, self._playMode):
                w.setEnabled(multi)
            for box, value in ((self._loop, c.isLoop()),
                               (self._follow, c.isFollowLatest())):
                if box.isChecked() != value:
                    box.blockSignals(True)
                    box.setChecked(value)
                    box.blockSignals(False)
            if self._fps.value() != c.fps():
                self._fps.blockSignals(True)
                self._fps.setValue(c.fps())
                self._fps.blockSignals(False)
            preparing = c.isPreparing()
            self._playButton.setText('❚❚' if c.isPlaying() or preparing else '▶')
            self._playButton.setToolTip(self._playTip(c))
            from foamflow.view.results.graphics.time_play_mode import syncPlayModeCombo
            syncPlayModeCombo(self._playMode, c)
            self._timeLabel.setText(self._preparingText(c) if preparing else _withUnit(c.timeText()))
            self._slider.setToolTip(self._sliderTip(c))
        finally:
            self._updating = False
        self._syncRecording()

    def _preparingText(self, c) -> str:
        return self.tr('Reading colour ranges: %(i)d of %(n)d') % dict(zip('in', c.preparedTimes()))

    def _playTip(self, c) -> str:
        from foamflow.view.results.graphics.time_playback import ALL_TIMES
        if c.playbackRange() == ALL_TIMES:
            return self.tr('Play / pause. The colours keep one range over all times (see More).')
        return self.tr('Play / pause. The colours use the range of each time (see More).')

    def closeEvent(self, event):
        self.unbindView()
        super().closeEvent(event)


def _withUnit(text: str) -> str:
    """The mockup's label reads "t = 0.5 s" (TimeController.timeText has no unit)."""
    return text if text.endswith('—') else f'{text} s'


def revealTimeStrip(view) -> bool:
    """Show the time bar of ``view``; False when it has none (a view of its own)."""
    controller = getattr(view, '_timeController', None)
    for strip in list(getattr(controller, '_views', None) or ()):
        if isinstance(strip, TimeStrip) and shiboken6.isValid(strip):
            return strip.reveal()
    return False

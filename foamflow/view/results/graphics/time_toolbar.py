#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Global time toolbar (R4-T1/T2): |< < play/pause > >| slider t= fps loop,
plus record (video) and orbit-animation buttons.

WP-23a: this dialog is a VIEW of a ``TimeController`` (time_controller.py).
The controller owns the clock, the play / directory timers and the apply-time
logic and outlives the dialog; closing the dialog only detaches the view.
A dialog built without a controller (tests, standalone use) makes and owns a
private one, so it behaves exactly as before (close stops playback).

Drives:
  - Graphic.time + Graphic.updatePolyMesh() (re-reads case at time t,
    updating every scaffold display item)
  - SceneManager.updateTime() (particles, tracks, sets-VTK items)
  - pulse animations stay QTimer-driven and follow automatically (R4-T2)
"""
import asyncio
import logging

import qasync
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QSpinBox, QToolButton,
                               QWidget)

from foamflow.services.results import result_files
from foamflow.services.results.results_service import ResultsService
from foamflow.view.results.graphics.time_controller import TimeController
from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)


class TimeToolbar(QDialog):
    """Non-modal floating toolbar above the 3D view."""

    def __init__(self, parent, graphic, sceneManager, refresh,
                 videoController=None, applyTime=None, controller=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Time'))
        self.setWindowFlag(Qt.WindowType.Tool)
        self._updating = False
        self._ownsController = controller is None
        if controller is None:
            controller = TimeController(graphic, sceneManager, refresh,
                                        videoController, applyTime,
                                        owner=parent, parent=self)
        self._controller = controller
        self._attached = False
        self._toolsOnly = False         # RG-88: True = never shown, only the functions of the time bar's menu
        self._connected = None
        c = controller

        layout = QHBoxLayout(self)

        def btn(text, slot):
            b = QToolButton()
            b.setObjectName('initB')
            b.setText(text)
            b.clicked.connect(slot)
            layout.addWidget(b)
            return b

        btn('|<', lambda: self._controller.first())
        btn('<', lambda: self._controller.previous())
        self._playButton = btn('▶', self._togglePlay)
        btn('>', lambda: self._controller.next())
        btn('>|', lambda: self._controller.latest())
        self._latestButton = QPushButton(self.tr('Latest'))
        self._latestButton.setObjectName('latestButton')
        self._latestButton.clicked.connect(lambda: self._controller.latest())
        layout.addWidget(self._latestButton)

        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.valueChanged.connect(self._sliderMoved)
        layout.addWidget(self._slider, stretch=1)

        self._timeLabel = QLabel(c.timeText())
        layout.addWidget(self._timeLabel)

        layout.addWidget(QLabel(self.tr('fps')))
        self._fps = QDoubleSpinBox(decimals=1, minimum=0.5, maximum=60.0)
        self._fps.setObjectName('fps')
        self._fps.setValue(c.fps())
        self._fps.valueChanged.connect(lambda v: self._controller.setFps(v))
        layout.addWidget(self._fps)

        self._loop = QCheckBox(self.tr('Loop'))
        self._loop.setObjectName('loop')
        self._loop.toggled.connect(lambda on: self._controller.setLoop(on))
        layout.addWidget(self._loop); self._addPlayMode(layout)   # P4 VIEW-11

        self._followLatest = QCheckBox(self.tr('Follow latest'))
        self._followLatest.setObjectName('followLatest')
        self._followLatest.setToolTip(self.tr(
            'Automatically display new result times while the solver runs.'))
        self._followLatest.toggled.connect(
            lambda on: self._controller.setFollowLatest(on))
        layout.addWidget(self._followLatest)

        self._recordButton = QPushButton('🎥')
        self._recordButton.setObjectName('recordButton')
        self._recordButton.setCheckable(True)
        self._recordButton.toggled.connect(self._toggleRecord)
        layout.addWidget(self._recordButton)

        self._orbitButton = QPushButton(self.tr('Orbit'))
        self._orbitButton.setObjectName('orbitButton')
        self._orbitButton.clicked.connect(self._runOrbit)
        layout.addWidget(self._orbitButton)

        self._sweepButton = QPushButton(self.tr('Sweep...'))
        self._sweepButton.setObjectName('sweepButton')
        self._sweepButton.clicked.connect(self._runSweep)
        layout.addWidget(self._sweepButton)

        self._cameraButton = QPushButton(self.tr('Camera...'))
        self._cameraButton.setObjectName('cameraButton')
        self._cameraButton.clicked.connect(self._runCameraAnimation)
        layout.addWidget(self._cameraButton)

        self._attach()
        self.syncRecordingState()

    # ------------------------------------------------------------------ #
    # controller binding (the dialog is a view)
    def controller(self):
        return self._controller

    def _attach(self):
        """Bind to the current controller and mirror its state."""
        c = self._controller
        if self._connected is not c:
            self._disconnectController()
            c.timeChanged.connect(self._onTimeChanged)
            c.timeApplied.connect(self._onTimeApplied)
            c.stateChanged.connect(self._syncFromController)
            self._connected = c
        if not self._toolsOnly:
            c.attach(self)
            self._attached = True
        self._syncFromController()

    def _detach(self):
        if self._attached:
            self._controller.detach(self)
            self._attached = False

    def _disconnectController(self):
        c = self._connected
        if c is None:
            return
        for sig, slot in ((c.timeChanged, self._onTimeChanged),
                          (c.timeApplied, self._onTimeApplied),
                          (c.stateChanged, self._syncFromController)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connected = None

    def setController(self, controller):
        """Rebind this view to another controller (rebind of the graphic).
        None means "no graphic": the dialog is disabled until rebound."""
        if controller is self._controller:
            return
        self._detach()
        self._disconnectController()
        if controller is None:
            # keep the disposed controller so the delegates stay readable
            self._ownsController = False
            self.setEnabled(False)
            self._timeLabel.setText(self.tr('no graphic'))
            return
        self._controller = controller
        self._ownsController = False
        self.setEnabled(True)
        if not controller.isDisposed():
            self._attach()

    def _syncFromController(self):
        c = self._controller
        self._updating = True
        try:
            self._slider.setRange(0, max(0, c.count() - 1))
            self._slider.setValue(c.currentIndex())
            multi = c.count() > 1     # FA-A50-8: stepping and playback need more than one time
            for w in (*self.findChildren(QToolButton), self._slider, self._fps, self._loop,
                      self._playMode):
                w.setEnabled(multi)
            for box, value in ((self._loop, c.isLoop()),
                               (self._followLatest, c.isFollowLatest())):
                if box.isChecked() != value:
                    box.blockSignals(True)
                    box.setChecked(value)
                    box.blockSignals(False)
            if self._fps.value() != c.fps():
                self._fps.blockSignals(True)
                self._fps.setValue(c.fps())
                self._fps.blockSignals(False)
            self._playButton.setText('⏸' if c.isPlaying() else '▶')
            self._timeLabel.setText(c.timeText()); self._syncPlayMode(c)
        finally:
            self._updating = False

    def _onTimeChanged(self, _timeValue):
        self._updating = True
        try:
            self._slider.setValue(self._controller.currentIndex())
            self._timeLabel.setText(self._controller.timeText())
        finally:
            self._updating = False

    def _onTimeApplied(self, timeValue):
        # W2-E A-07: the label shows the time that was applied
        self._timeLabel.setText(_timeLabelText(timeValue))

    # delegates kept for the existing callers / tests ------------------- #
    def _togglePlay(self):
        """The play button's slot since before WP-23a (G8 spies on it)."""
        self._controller.togglePlay()

    @property
    def _clock(self):
        return self._controller.clock()

    @property
    def _timer(self):
        return self._controller._timer

    @property
    def _directoryTimer(self):
        return self._controller._directoryTimer

    @property
    def _graphic(self):
        return self._controller.graphic()

    @property
    def _scene(self):
        return self._controller.sceneManager()

    @property
    def _refresh(self):
        return self._controller.refresh

    @property
    def _video(self):
        return self._controller.videoController()

    @property
    def _busy(self):
        return self._controller._busy

    @_busy.setter
    def _busy(self, value):
        self._controller._busy = bool(value)

    async def _applyTime(self, timeValue):
        await self._controller.applyTime(timeValue)

    # ------------------------------------------------------------------ #
    def syncRecordingState(self):
        recording = bool(self._video is not None and self._video.recording)
        self._recordButton.blockSignals(True)
        try:
            self._recordButton.setChecked(recording)
        finally:
            self._recordButton.blockSignals(False)

    def enterEvent(self, event):
        self.syncSweepEnabled()       # a clip may have been added since the toolbar was shown
        return super().enterEvent(event)

    def showEvent(self, event):
        if not self._attached and not self._controller.isDisposed():
            self._attach()
        self.syncRecordingState()
        self.syncSweepEnabled()
        return super().showEvent(event)

    def _sliderMoved(self, value):
        if not self._updating:
            try:
                from foamflow.base.render.time_cache import cancelPrefetch
                cancelPrefetch()
            except Exception:
                logger.exception('failed to cancel time prefetch')
            self._controller.setIndex(value)

    # ------------------------------------------------------------------ #
    def _toggleRecord(self, checked):
        if self._video is None:
            return
        if checked:
            if self._video.recording:
                self.syncRecordingState()
                return
            # Seed the recording dialog with the toolbar's current fps so the
            # chosen frame rate actually drives the recorder (previously the
            # recorder always used its hardcoded 15 fps default).
            if not self._video.start(self._dialogParent(), self._fps.value(),
                                     frameCount=self._clock.count(),
                                     currentFrame=self._clock.currentIndex(),
                                     sceneManager=self._scene,
                                     refresh=self._refresh):
                self._recordButton.setChecked(False)
            elif self._video.settings.get('recordRange'):
                tasks.spawn(self._recordConfiguredRange(), owner=self, name='record time range')
        else:
            self._video.stop(self._dialogParent())
        self.syncRecordingState()

    def useAsTools(self) -> None:
        """RG-88: the window is gone. The object stays unseen and does what the time bar's
        menu asks; it does not count as a view of the clock."""
        self._toolsOnly = True
        self._detach()
        self._syncFromController()

    def _dialogParent(self):
        """The window a dialog opens over: this one is no longer shown."""
        parent = self.parent()
        return parent if self._toolsOnly and isinstance(parent, QWidget) else self

    async def _recordConfiguredRange(self):
        if self._video is None or not self._video.recording:
            return
        settings = dict(getattr(self._video, 'settings', {}) or {})
        start = max(0, min(self._clock.count() - 1,
                           int(settings.get('frameStart', 0))))
        end = max(0, min(self._clock.count() - 1,
                         int(settings.get('frameEnd', self._clock.count() - 1))))
        if end < start:
            start, end = end, start
        self._controller.setRangeRecording(True)
        self._recordButton.setEnabled(False)
        from foamflow.view.results.graphics import time_playback
        oneRange = time_playback.PlaybackRange()
        try:
            self._controller.pause()
            if self._controller.playbackRange() == time_playback.ALL_TIMES:     # RG-97: a film too
                await oneRange.hold(time_playback.shownGraphics(self.parent()), self._clock.times())
            for index in range(start, end + 1):
                if (self._video is None or not self._video.recording
                        or self._video.cancelRequested):
                    break
                self._clock.setIndex(index)
                # setIndex schedules _applyTime via the clock listener. If the
                # selected frame was already current, run it explicitly.
                if self._clock.currentIndex() == index and not self._busy:
                    timeValue = self._clock.currentTime()
                    if timeValue is not None:
                        await self._applyTime(timeValue)
                while self._busy:
                    if self._video is None or self._video.cancelRequested:
                        break
                    await asyncio.sleep(0.01)
                if self._video is None or self._video.cancelRequested:
                    break
            if self._video is not None and self._video.recording:
                self._video.stop(self._dialogParent())
        finally:
            oneRange.release()
            self._controller.setRangeRecording(False)
            self._recordButton.setEnabled(True)
            self.syncRecordingState()

    @qasync.asyncSlot()
    async def _runOrbit(self):
        """360-degree orbit about the focal point; recorded if recording."""
        from foamflow.view.results.graphics.scene_tools import orbitFramesOf
        from foamflow.view.results.graphics.time_playback import orbitFrames
        await orbitFrames(self._scene.renderer(), orbitFramesOf(self._graphic),  # Scenes page setting
                          self._refresh, self._video, self.parent())

    def _planeClipControls(self) -> list:
        controls = []
        for control in getattr(self.parent(), '_controls', {}).values():
            props = control.displayItem.properties
            if props.get('clip.shape') == 'plane':
                controls.append(control)
        return controls

    def syncSweepEnabled(self):
        """FA-A50-7: Sweep needs a plane clip, so the button is off without one."""
        has = bool(self._planeClipControls())
        self._sweepButton.setEnabled(has)
        self._sweepButton.setToolTip(self.tr('Animate a plane clip across the domain') if has else
                                     self.tr('Needs a plane clip on this graphic'))

    @qasync.asyncSlot()
    async def _runSweep(self):
        """Animate a selected plane clip origin across the current domain."""
        controls = self._planeClipControls()
        if not controls:
            return

        dialog = QDialog(self._dialogParent())
        dialog.setWindowTitle(self.tr('Sweep'))
        form = QFormLayout(dialog)
        itemCombo = QComboBox()
        itemCombo.setObjectName('runSweepItemCombo')
        for control in controls:
            itemCombo.addItem(control.displayItem.name, control)
        form.addRow(self.tr('Plane clip'), itemCombo)
        steps = QSpinBox(minimum=2, maximum=10000)
        steps.setObjectName('runSweepSteps')
        steps.setValue(60)
        form.addRow(self.tr('Steps'), steps)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        from foamflow.base.graphic import props_xml as P
        from foamflow.base.render.animation import SweepController
        control = itemCombo.currentData()
        props = control.displayItem.properties
        normal = P.getFloats(props, 'clip.normal', (1.0, 0.0, 0.0))
        try:
            bounds = self._graphic.internalMesh.GetBounds()
        except Exception:
            bounds = control.displayItem.dataSet.GetBounds()
        center = ((bounds[0] + bounds[1]) * 0.5,
                  (bounds[2] + bounds[3]) * 0.5,
                  (bounds[4] + bounds[5]) * 0.5)
        diag = ((bounds[1] - bounds[0]) ** 2
                + (bounds[3] - bounds[2]) ** 2
                + (bounds[5] - bounds[4]) ** 2) ** 0.5
        norm = max(1.0e-30, sum(v * v for v in normal) ** 0.5)
        unit = tuple(v / norm for v in normal)
        origin0 = tuple(center[i] - unit[i] * diag * 0.5 for i in range(3))
        origin1 = tuple(center[i] + unit[i] * diag * 0.5 for i in range(3))

        savedOrigin = props.get('clip.origin')   # W2-E A-11
        self._busy = True
        try:
            for origin in SweepController(origin0, origin1, steps.value()).origins():
                P.setFloats(props, 'clip.origin', origin)
                await _gfx.item_apply(control.displayItem)
                await control.executePipeline()
                self._refresh()
                if self._video is not None and self._video.recording:
                    self._video.grab()
                await asyncio.sleep(0)
        finally:
            # W2-E A-11: a sweep is an animation; leave the user's plane as it was
            if savedOrigin is None:
                props.pop('clip.origin', None)
            else:
                props['clip.origin'] = savedOrigin
            try:
                await _gfx.item_apply(control.displayItem)
                await control.executePipeline()
                self._refresh()
            except Exception:
                logger.exception('clip restore after sweep failed')
                from foamflow.view.results.graphics import results_notice
                results_notice.tell('The clip plane could not be put back after the sweep; the view may show the last sweep position.')
            self._busy = False

    @qasync.asyncSlot()
    async def _runCameraAnimation(self):
        from foamflow.view.results.graphics import scene_tools
        await scene_tools.runCameraAnimation(
            self._dialogParent(), self._graphic, self._scene, self._refresh, self._video)

    def closeEvent(self, event):
        # WP-23a: closing only detaches this view.  The controller stops
        # playback when its last view detaches; a private controller (no
        # GraphicView) dies with the dialog, as the old closeEvent did.
        self._detach()
        if self._ownsController:
            self._controller.shutdown()
        super().closeEvent(event)

    # P4 VIEW-11: playback direction (forward / reverse / bounce)
    def _addPlayMode(self, layout):
        from foamflow.view.results.graphics.time_play_mode import makePlayModeCombo
        self._playMode = makePlayModeCombo(
            'playMode', lambda mode: self._controller.setPlayMode(mode))
        layout.addWidget(self._playMode)

    def _syncPlayMode(self, controller):
        from foamflow.view.results.graphics.time_play_mode import syncPlayModeCombo
        syncPlayModeCombo(self._playMode, controller)


def _availableTimes() -> list:
    """W1-B: the ResultsContext time values (serial + processor0 merged)."""
    # W2-E A-17/E-12: GUI-generated (collateral) time directories excluded
    context = ResultsService.instance().context(result_files.case_root())
    return _playableTimes(context, context.time_values(include_generated=False))


def _playableTimes(context, times) -> list:
    """RG-102: a time folder without fields has nothing to show, so the player leaves it
    out, and says so once per case. A folder still being written comes in as soon as its
    fields are there."""
    if not hasattr(context, 'has_fields'):       # a stand-in with nothing but a list of times
        return list(times)
    from foamflow.services.results.results_context import fieldless_times
    empty, settled = fieldless_times(context, times)
    if not empty:
        return list(times)
    if settled:
        from foamflow.view.results.graphics import results_notice
        if ResultsService.instance().notice_once(('fieldlessTimes', str(context.case_root), tuple(settled))):
            shown = ', '.join(f'{t:g}' for t in settled[:6]) + (', …' if len(settled) > 6 else '')
            results_notice.tell(QCoreApplication.translate(
                'TimeToolbar', '%(n)d of %(all)d time folders hold no fields and are left out of the player: '
                't = %(t)s') % {'n': len(settled), 'all': len(times), 't': shown})
    return [t for t in times if t not in empty]


def _timeLabelText(timeValue) -> str:
    try:
        return f't = {float(timeValue):g}'
    except (TypeError, ValueError):
        return f't = {timeValue}'


def _showTimeWarning(parent, title, text):
    """RG-102: a notice, not a box that stops the work."""
    from foamflow.view.results.graphics import results_notice
    results_notice.tell(f'{title}: {text}', parent if isinstance(parent, QWidget) else None)


def _reportTimeFailure(toolbar, exc):
    """GFX-FU-004: a time the results refuse to resolve (AmbiguousTime,
    TimeUnavailable) is told to the user once per distinct message, so a
    playback pass over it does not re-open the box every frame.  Any other
    failure is logged, as before.  Called from inside the except block."""
    if not isinstance(exc, LookupError):
        logger.exception('time update failed')
        return
    logger.warning('time update refused: %s', exc)
    text = str(exc)
    if getattr(toolbar, '_reportedTimeFailure', None) == text:
        return
    toolbar._reportedTimeFailure = text
    parent = toolbar if isinstance(toolbar, QWidget) else getattr(toolbar, '_owner', None)
    _showTimeWarning(parent, toolbar.tr('Time'), text)


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# S6Bc: with a project open, the clock's controls run operations on the view's
# controller: first / previous / next / last / Latest and the slider
# results.graphic_view.time_step, the fps box, Loop and Follow latest
# results.graphic_view.playback_set, Record (its start)
# results.graphic_view.video_record. A toolbar built on its own (no project,
# a test, a view the provider does not find), or a change made while an
# operation runs, keeps the slot's own path; so does a refused operation.
def _routedGraphic(bar):
    """The uuid of the graphic whose view owns ``bar`` when its controls run as
    operations, else None."""
    from foamflow.commands import session
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    try:
        if not coredb.loaded() or session().depth:
            return None
        view = bar.parent()
        g = getattr(view, '_graphic', None)
        provider = host.attached('results_graphic')
        if view is None or g is None or provider is None:
            return None
        if provider.view(str(g.uuid)) is not view or getattr(view, '_timeController', None) is not bar._controller:
            return None
        return str(g.uuid)
    except Exception:       # noqa: BLE001 - no addressable view: the slot's own path
        return None


def _runClock(bar, op, params, local):
    graphic = _routedGraphic(bar)
    if graphic is None:
        return local()
    from foamflow.commands import execute
    res = execute(op, dict(params, graphic=graphic))
    if not res['ok']:
        _tellRefused(op, res['error'], logger)
        return local()
    return res['result']


_STEP_BUTTONS = {'|<': 'first', '<': 'previous', '>': 'next', '>|': 'latest'}


def _stepClicked(self, action):
    _runClock(self, 'results.graphic_view.time_step', {'action': action},
              lambda: getattr(self._controller, action)())


def _fpsChanged(self, value):
    _runClock(self, 'results.graphic_view.playback_set', {'fps': float(value)},
              lambda: self._controller.setFps(value))


def _loopToggled(self, on):
    _runClock(self, 'results.graphic_view.playback_set', {'loop': bool(on)},
              lambda: self._controller.setLoop(on))


def _followLatestToggled(self, on):
    _runClock(self, 'results.graphic_view.playback_set', {'follow_latest': bool(on)},
              lambda: self._controller.setFollowLatest(on))


def _sliderMovedRouted(self, value):
    if self._updating:
        return
    _runClock(self, 'results.graphic_view.time_step', {'action': 'index', 'index': int(value)},
              lambda: TimeToolbar._sliderMovedLocal(self, value))


def _toggleRecordRouted(self, checked):
    """Record pressed: the settings dialog, then results.graphic_view.video_record
    with its values (the provider starts the recorder and, for a frame range,
    the toolbar's range recording)."""
    graphic = _routedGraphic(self) if checked else None
    video = self._video
    if (graphic is None or video is None or video.recording
            or getattr(self.parent(), '_videoController', None) is not video):
        return TimeToolbar._toggleRecordLocal(self, checked)
    from foamflow.view.results.graphics import scene_tools
    options = scene_tools.askVideoSettings(video, self._dialogParent(), self._fps.value(), frameCount=self._clock.count(),
                                           currentFrame=self._clock.currentIndex())
    if options is None:
        self._recordButton.setChecked(False)
        self.syncRecordingState()
        return
    from foamflow.commands import execute
    res = execute('results.graphic_view.video_record', {
        'on': True, 'path': str(options['path']), 'fps': float(options['fps']), 'scale': int(options['scale']),
        'quality': int(options['quality']), 'bitrate': int(options['bitrate']), 'loop': bool(options['loop']),
        'offscreen': bool(options['offscreen']), 'legend': bool(options['includeLegend']),
        'annotations': bool(options['includeAnnotations']), 'frame_range': bool(options['recordRange']),
        'frame_start': int(options['frameStart']) + 1, 'frame_end': int(options['frameEnd']) + 1,
        'graphic': graphic})
    if not res['ok']:
        _tellRefused('results.graphic_view.video_record', res['error'], logger)
        if res['error'].get('details', {}).get('reason') != 'not_started':   # the recorder told the user
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self._dialogParent(), self.tr('Record Video'),
                                self.tr('Recording could not start:\n{}').format(res['error'].get('message', '')))
        self._recordButton.setChecked(False)
    self.syncRecordingState()


_TimeToolbarInitLocal = TimeToolbar.__init__


def _timeToolbarInit(self, parent, graphic, sceneManager, refresh, videoController=None, applyTime=None,
                     controller=None):
    _TimeToolbarInitLocal(self, parent, graphic, sceneManager, refresh, videoController, applyTime, controller)
    for button in self.findChildren(QToolButton, 'initB'):
        action = _STEP_BUTTONS.get(button.text())
        if action is not None:
            button.clicked.disconnect()
            button.clicked.connect(lambda _checked=False, a=action: self._stepClicked(a))
    for signal, slot in ((self._latestButton.clicked, lambda _checked=False: self._stepClicked('latest')),
                         (self._fps.valueChanged, self._fpsChanged), (self._loop.toggled, self._loopToggled),
                         (self._followLatest.toggled, self._followLatestToggled)):
        signal.disconnect()
        signal.connect(slot)


_timeToolbarInit.__wrapped__ = _TimeToolbarInitLocal
TimeToolbar.__init__ = _timeToolbarInit
TimeToolbar._stepClicked = _stepClicked
TimeToolbar._fpsChanged = _fpsChanged
TimeToolbar._loopToggled = _loopToggled
TimeToolbar._followLatestToggled = _followLatestToggled
for _name, _routed in (('_sliderMoved', _sliderMovedRouted), ('_toggleRecord', _toggleRecordRouted)):
    setattr(TimeToolbar, _name + 'Local', getattr(TimeToolbar, _name))
    _routed.__name__ = _name
    _routed.__qualname__ = f'TimeToolbar.{_name}'
    _routed.__wrapped__ = getattr(TimeToolbar, _name + 'Local')
    setattr(TimeToolbar, _name, _routed)
del _name, _routed


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)

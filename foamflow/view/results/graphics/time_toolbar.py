#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Global time toolbar (R4-T1/T2): |< < play/pause > >| slider t= fps loop,
plus record (video) and orbit-animation buttons.

Drives:
  - Graphic.time + Graphic.updatePolyMesh() (re-reads case at time t,
    updating every scaffold display item)
  - SceneManager.updateTime() (particles, tracks, sets-VTK items)
  - pulse animations stay QTimer-driven and follow automatically (R4-T2)
"""
import asyncio
import logging

import qasync
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QSpinBox, QToolButton)

from foamflow.base.render.animation import TimeClock
from foamflow.openfoam.file_system import FileSystem
from foamflow.services.results.time_directory_service import TimeDirectoryService

logger = logging.getLogger(__name__)


class TimeToolbar(QDialog):
    """Non-modal floating toolbar above the 3D view."""

    def __init__(self, parent, graphic, sceneManager, refresh,
                 videoController=None, applyTime=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Time'))
        self.setWindowFlag(Qt.WindowType.Tool)
        self._graphic = graphic
        self._scene = sceneManager
        self._refresh = refresh
        self._video = videoController
        self._applyTimeCallback = applyTime
        self._updating = False
        self._busy = False
        self._rangeRecording = False

        self._clock = TimeClock()
        times = [float(value) for value in
                 TimeDirectoryService.names(FileSystem.caseRoot())]
        self._clock.setTimes(times)
        try:
            self._clock.setNearestTime(float(graphic.time))
        except (TypeError, ValueError):
            pass
        self._clock.addListener(self._clockChanged)

        layout = QHBoxLayout(self)

        def btn(text, slot):
            b = QToolButton()
            b.setObjectName('initB')
            b.setText(text)
            b.clicked.connect(slot)
            layout.addWidget(b)
            return b

        btn('|<', self._clock.first)
        btn('<', self._clock.previous)
        self._playButton = btn('▶', self._togglePlay)
        btn('>', self._clock.next)
        btn('>|', self._clock.last)
        self._latestButton = QPushButton(self.tr('Latest'))
        self._latestButton.setObjectName('latestButton')
        self._latestButton.clicked.connect(self._clock.last)
        layout.addWidget(self._latestButton)

        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(0, max(0, self._clock.count() - 1))
        self._slider.setValue(self._clock.currentIndex())
        self._slider.valueChanged.connect(self._sliderMoved)
        layout.addWidget(self._slider, stretch=1)

        self._timeLabel = QLabel(self._timeText())
        layout.addWidget(self._timeLabel)

        layout.addWidget(QLabel(self.tr('fps')))
        self._fps = QDoubleSpinBox(decimals=1, minimum=0.5, maximum=60.0)
        self._fps.setObjectName('fps')
        self._fps.setValue(5.0)
        self._fps.valueChanged.connect(self._clock.setFps)
        layout.addWidget(self._fps)

        self._loop = QCheckBox(self.tr('Loop'))
        self._loop.setObjectName('loop')
        self._loop.toggled.connect(self._clock.setLoop)
        layout.addWidget(self._loop)

        self._followLatest = QCheckBox(self.tr('Follow latest'))
        self._followLatest.setObjectName('followLatest')
        self._followLatest.setToolTip(self.tr(
            'Automatically display new result times while the solver runs.'))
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

        # playback driver
        from PySide6.QtCore import QTimer
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._directoryTimer = QTimer(self)
        self._directoryTimer.setInterval(1000)
        self._directoryTimer.timeout.connect(self._refreshAvailableTimes)
        self._directoryTimer.start()
        self.syncRecordingState()

    # ------------------------------------------------------------------ #
    def syncRecordingState(self):
        recording = bool(self._video is not None and self._video.recording)
        self._recordButton.blockSignals(True)
        try:
            self._recordButton.setChecked(recording)
        finally:
            self._recordButton.blockSignals(False)

    def showEvent(self, event):
        self.syncRecordingState()
        return super().showEvent(event)

    def _timeText(self):
        t = self._clock.currentTime()
        return f't = {t:g}' if t is not None else 't = —'

    def _togglePlay(self):
        if self._timer.isActive():
            self._timer.stop()
            self._playButton.setText('▶')
        else:
            if self._clock.count() <= 1:
                return
            self._timer.start(max(20, int(1000.0 / self._fps.value())))
            self._playButton.setText('⏸')

    def _tick(self):
        if self._busy:
            return                     # skip frames while a read is running
        idx = self._clock.currentIndex()
        if idx >= self._clock.count() - 1 and not self._loop.isChecked():
            self._togglePlay()
            return
        self._timer.setInterval(max(20, int(1000.0 / self._fps.value())))
        self._clock.next()

    def _refreshAvailableTimes(self):
        """Detect result directories without rebuilding the render widget."""
        try:
            values = [
                float(value) for value in
                TimeDirectoryService.names(FileSystem.caseRoot())]
        except (TypeError, ValueError, OSError):
            return
        if values == self._clock.times():
            return
        was_latest = (
            self._clock.count() > 0
            and self._clock.currentIndex() == self._clock.count() - 1)
        current = self._clock.currentTime()
        self._clock.setTimes(values)
        self._slider.setRange(0, max(0, self._clock.count() - 1))
        if self._followLatest.isChecked() or was_latest:
            self._clock.last()
        elif current is not None:
            self._clock.setNearestTime(current)
        self._slider.setValue(self._clock.currentIndex())
        self._timeLabel.setText(self._timeText())

    def _sliderMoved(self, value):
        if not self._updating:
            try:
                from foamflow.base.render.time_cache import cancelPrefetch
                cancelPrefetch()
            except Exception:
                logger.exception('failed to cancel time prefetch')
            self._clock.setIndex(value)

    def _clockChanged(self, timeValue, index):
        self._updating = True
        self._slider.setValue(index)
        self._timeLabel.setText(self._timeText())
        self._updating = False
        if self._rangeRecording:
            return
        asyncio.create_task(self._applyTime(timeValue))

    async def _applyTime(self, timeValue):
        if self._busy:
            return
        self._busy = True
        try:
            if self._applyTimeCallback is not None:
                await self._applyTimeCallback(timeValue)
            else:
                self._graphic.time = str(timeValue)
                await self._graphic.updatePolyMesh()   # async read (threaded)
            self._scene.updateTime(timeValue)
            getattr(self.parent(), '_updateStamp', lambda: None)()  # R5-T2 stamp
            self._refresh()
            if self._video is not None and self._video.recording:
                self._video.grab()
        except Exception:
            logger.exception('time update failed')
        finally:
            self._busy = False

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
            if not self._video.start(self, self._fps.value(),
                                     frameCount=self._clock.count(),
                                     currentFrame=self._clock.currentIndex(),
                                     sceneManager=self._scene,
                                     refresh=self._refresh):
                self._recordButton.setChecked(False)
            elif self._video.settings.get('recordRange'):
                asyncio.create_task(self._recordConfiguredRange())
        else:
            self._video.stop(self)
        self.syncRecordingState()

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
        self._rangeRecording = True
        self._recordButton.setEnabled(False)
        try:
            if self._timer.isActive():
                self._togglePlay()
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
                self._video.stop(self)
        finally:
            self._rangeRecording = False
            self._recordButton.setEnabled(True)
            self.syncRecordingState()

    @qasync.asyncSlot()
    async def _runOrbit(self):
        """360-degree orbit about the focal point; recorded if recording."""
        from foamflow.view.results.graphics.scene_tools import makeOrbitFrames
        renderer = self._scene.renderer()
        for _ in makeOrbitFrames(renderer, nFrames=120):
            self._refresh()
            if self._video is not None and self._video.recording:
                self._video.grab()
            await asyncio.sleep(0)

    @qasync.asyncSlot()
    async def _runSweep(self):
        """Animate a selected plane clip origin across the current domain."""
        controls = []
        for control in getattr(self.parent(), '_controls', {}).values():
            props = control.displayItem.properties
            if props.get('clip.shape') == 'plane':
                controls.append(control)
        if not controls:
            return

        dialog = QDialog(self)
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

        self._busy = True
        try:
            for origin in SweepController(origin0, origin1, steps.value()).origins():
                P.setFloats(props, 'clip.origin', origin)
                await control.displayItem.markUpdated()
                await control.executePipeline()
                self._refresh()
                if self._video is not None and self._video.recording:
                    self._video.grab()
                await asyncio.sleep(0)
        finally:
            self._busy = False

    @qasync.asyncSlot()
    async def _runCameraAnimation(self):
        from foamflow.view.results.graphics import scene_tools
        await scene_tools.runCameraAnimation(
            self, self._graphic, self._scene, self._refresh, self._video)

    def closeEvent(self, event):
        self._timer.stop()
        self._directoryTimer.stop()
        self._clock.removeListener(self._clockChanged)
        super().closeEvent(event)

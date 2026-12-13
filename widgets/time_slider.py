#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel, QSlider

class TimeSlider(QObject):
    currentTimeChanged = Signal(str)
    lastTimeChanged = Signal(str)

    def __init__(self, uiSlider: QSlider, uiCurrentTime: QLabel, uiLastTime: QLabel):
        super().__init__()

        self._timeValues = ['0']

        self._uiCurrentTIme = uiCurrentTime
        self._uiLastTIme = uiLastTime
        self._slider = uiSlider

        self._uiCurrentTIme.setText(_withUnit('0'))
        self._uiLastTIme.setText(_withUnit('0'))

        self._slider.setRange(0, 0)
        self._slider.setTracking(False)

        self._slider.sliderMoved.connect(self._sliderMoved)
        self._slider.valueChanged.connect(self._sliderValueChanged)

    def setDisable(self):
        self._slider.setEnabled(False)

    def setEnable(self):
        self._slider.setEnabled(True)

    def getCurrentTime(self) -> str:
        return self._timeValues[self._slider.value()]

    def setCurrentTime(self, time: str):
        index = _matchTime(self._timeValues, time)   # W2-E A-04: by value
        if index is not None:
            self._slider.setValue(index)
            self._uiCurrentTIme.setText(_withUnit(self._timeValues[index]))

    def updateTimeValues(self, timeValues: list[str]):
        # FF-0020.  An empty list is a state the product reaches by ordinary
        # means -- the time directories removed under a graphic that outlived
        # them, or `get_times()` mapping a failed read of the case root onto
        # [] -- and every line below indexes `timeValues[-1]`.  Normalising
        # here rather than only at the call sites is the point: two of the four
        # callers guarded and two did not, and a caller-side fix leaves the
        # trap for the next caller.  It also keeps `self._timeValues` from ever
        # being assigned an empty list, which is what would move the raise from
        # the line below up into the early return.
        if not timeValues:
            timeValues = ['0']

        if (len(self._timeValues) == len(timeValues)
            and self._timeValues[-1] == timeValues[-1]):
            return

        currentTime = self._timeValues[self._slider.value()]
        if currentTime in timeValues:
            self._slider.setValue(timeValues.index(currentTime))
        else:
            self._slider.setValue(0)
            self.currentTimeChanged.emit('0')

        self._slider.setMaximum(len(timeValues)-1)

        if self._timeValues[-1] != timeValues[-1]:
            self._uiLastTIme.setText(_withUnit(timeValues[-1]))
            self.lastTimeChanged.emit(timeValues[-1])

        self._timeValues = timeValues

    def _sliderMoved(self, index):
        self._uiCurrentTIme.setText(_withUnit(self._timeValues[index]))

    def _sliderValueChanged(self, index):
        self._uiCurrentTIme.setText(_withUnit(self._timeValues[index]))
        self.currentTimeChanged.emit(self._timeValues[index])


def _matchTime(values, time):
    """W2-E A-04: index of ``time`` in ``values``, exact text first, then by
    numeric value ('100.0' and '1e2' both select directory '100')."""
    if time in values:
        return values.index(time)
    from decimal import Decimal, InvalidOperation
    try:
        wanted = Decimal(str(time).strip())
    except (InvalidOperation, ValueError):
        return None
    for index, value in enumerate(values):
        try:
            if Decimal(str(value).strip()) == wanted:
                return index
        except (InvalidOperation, ValueError):
            continue
    return None


# P3 G-20: the slider labels showed bare time-directory names ("0 ... 10").
# A transient case's time directories are simulated seconds; a steady case's
# are iteration counts.
def _withUnit(time: str) -> str:
    return f'{time} {_timeUnit()}'


def _timeUnit() -> str:
    try:
        from foamflow.coredb import coredb
        if coredb.loaded():
            from foamflow.coredb.general_db import GeneralDB
            if not GeneralDB.isTimeTransient():
                return 'iter'
    except Exception:  # noqa: BLE001 -- no case: the time unit
        pass
    return 's'

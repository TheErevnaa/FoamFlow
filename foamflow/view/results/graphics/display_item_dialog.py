#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QDialog
import qasync

from foamflow.view.results.graphics.display_control import DisplayControl
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog

from .display_item_dialog_ui import Ui_DisplayItemDialog


class DisplayItemDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_DisplayItemDialog()
        self._ui.setupUi(self)

        self._ui.maxNumberOfSamplingPoints.setValidator(QIntValidator())

        self._displayControl: DisplayControl = None

        self._connectSignalsSlots()

    def _connectSignalsSlots(self):
        self._ui.streamlinesIntegrateForward.clicked.connect(self._forwardStateClicked)
        self._ui.streamlinesIntegrateBackward.clicked.connect(self._backwardStateClicked)
        self._ui.ok.clicked.connect(self._okClicked)
        self._ui.cancel.clicked.connect(self._cancelClicked)

    def setDisplayControl(self, displayControl: DisplayControl):
        self._displayControl = displayControl

        item = displayControl.displayItem

        self._ui.maxNumberOfSamplingPoints.setText(str(item.maxNumberOfSamplePoints))

        self._ui.streamlinesIntegrateForward.setChecked(item.streamlinesIntegrateForward)
        self._ui.streamlinesIntegrateBackward.setChecked(item.streamlinesIntegrateBackward)

    def _forwardStateClicked(self, checked: bool):
        if not checked:
            if not self._ui.streamlinesIntegrateBackward.isChecked():
                self._ui.streamlinesIntegrateForward.setChecked(True)

    def _backwardStateClicked(self, checked: bool):
        if not checked:
            if not self._ui.streamlinesIntegrateForward.isChecked():
                self._ui.streamlinesIntegrateBackward.setChecked(True)

    @qasync.asyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        maxNumber = self._maxNumberOfSamplingPoints()
        forward = self._ui.streamlinesIntegrateForward.isChecked()
        backward = self._ui.streamlinesIntegrateBackward.isChecked()

        item = self._displayControl.displayItem

        if maxNumber != item.maxNumberOfSamplePoints \
            or forward != item.streamlinesIntegrateForward \
                or backward != item.streamlinesIntegrateBackward:
            progressDialog = ProgressDialog(self, self.tr('Graphics Parameters'), openDelay=500)
            progressDialog.setLabelText(self.tr('Updating Graphics...'))
            progressDialog.open()

            item.maxNumberOfSamplePoints = maxNumber
            item.streamlinesIntegrateForward = forward
            item.streamlinesIntegrateBackward = backward

            await _gfx.item_apply(item)   # S6A S6-3: results.graphic_edit.item_apply

            await self._displayControl.executePipeline()

            progressDialog.close()

        super().accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        super().reject()

    async def _valid(self) -> bool:
        maxNumberOfSamplingPoints = self._maxNumberOfSamplingPoints()
        if maxNumberOfSamplingPoints is None or maxNumberOfSamplingPoints <= 0:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Max. Number of Sample points should be greater than 0.'))
            return False

        return True

    def _maxNumberOfSamplingPoints(self) -> int | None:
        # FF-0081: QIntValidator calls "", "-" and "+" Intermediate, so OK can
        # be pressed with any of them in the box. None sends _valid down the
        # same Input Error path as a count <= 0 instead of raising out of an
        # asyncSlot, where the ValueError would be lost and OK would go dead.
        try:
            return int(self._ui.maxNumberOfSamplingPoints.text())
        except ValueError:
            return None


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402

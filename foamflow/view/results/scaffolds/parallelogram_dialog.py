#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import QDialog

from foamflow.base.scaffold.parallelogram import Parallelogram
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

from widgets.async_message_box import AsyncMessageBox

from .parallelogram_dialog_ui import Ui_ParallelogramDialog
from .point_pick_helper import PointPickController
from foamflow.core_utils import tasks


class ParallelogramDialog(QDialog):
    def __init__(self, parent, line: Parallelogram, isNew=False):
        super().__init__(parent)

        self._ui = Ui_ParallelogramDialog()
        self._ui.setupUi(self)

        self._line = line

        if isNew:
            self._ui.ok.setText('Create')

        self._ui.name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))

        self._ui.originX.setValidator(QDoubleValidator())
        self._ui.originY.setValidator(QDoubleValidator())
        self._ui.originZ.setValidator(QDoubleValidator())

        self._ui.point1X.setValidator(QDoubleValidator())
        self._ui.point1Y.setValidator(QDoubleValidator())
        self._ui.point1Z.setValidator(QDoubleValidator())

        self._ui.point2X.setValidator(QDoubleValidator())
        self._ui.point2Y.setValidator(QDoubleValidator())
        self._ui.point2Z.setValidator(QDoubleValidator())

        self._ui.point1Samples.setValidator(QIntValidator())
        self._ui.point2Samples.setValidator(QIntValidator())

        self._ui.name.setText(line.name)

        self._ui.originX.setText(line.originX)
        self._ui.originY.setText(line.originY)
        self._ui.originZ.setText(line.originZ)

        self._ui.point1X.setText(line.point1X)
        self._ui.point1Y.setText(line.point1Y)
        self._ui.point1Z.setText(line.point1Z)

        self._ui.point2X.setText(line.point2X)
        self._ui.point2Y.setText(line.point2Y)
        self._ui.point2Z.setText(line.point2Z)

        self._ui.point1Samples.setText(str(line.point1Samples))
        self._ui.point2Samples.setText(str(line.point2Samples))

        self._addPickControls()

        self._connectSignalsSlots()

    def _addPickControls(self):
        # GW.6-D (scaffolds/06_parallelogram): each corner's pick sits on its own row
        # of the Corners X/Y/Z grid (column 4) instead of a separate 'Pick from 3D
        # view' box; the buttons keep their objectNames (makeButtonBtn_0.._2) and wiring.
        self._pickController = PointPickController(self)
        grid = self._ui.gridLayout_3
        grid.addWidget(self._pickController.button(
            self._ui.originX, self._ui.originY, self._ui.originZ, self.tr('Pick')), 1, 4)
        grid.addWidget(self._pickController.button(
            self._ui.point1X, self._ui.point1Y, self._ui.point1Z, self.tr('Pick')), 2, 4)
        grid.addWidget(self._pickController.button(
            self._ui.point2X, self._ui.point2Y, self._ui.point2Z, self.tr('Pick')), 3, 4)

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._okClicked)
        self._ui.cancel.clicked.connect(self._cancelClicked)

    @tasks.guardedAsyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        self._line.name = self._ui.name.text()

        self._line.originX = self._ui.originX.text()
        self._line.originY = self._ui.originY.text()
        self._line.originZ = self._ui.originZ.text()

        self._line.point1X = self._ui.point1X.text()
        self._line.point1Y = self._ui.point1Y.text()
        self._line.point1Z = self._ui.point1Z.text()

        self._line.point2X = self._ui.point2X.text()
        self._line.point2Y = self._ui.point2Y.text()
        self._line.point2Z = self._ui.point2Z.text()

        self._line.point1Samples = int(self._ui.point1Samples.text())
        self._line.point2Samples = int(self._ui.point2Samples.text())

        self.accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        self.reject()

    async def _valid(self) -> bool:
        # W1-E (C-03/C-04/C-05/C-14): validate a staged copy (finite,
        # non-collinear corner points, samples >= 2, case-file schema)
        # before any mutation.
        import dataclasses
        draft = dataclasses.replace(
            self._line,
            name=self._ui.name.text(),
            originX=self._ui.originX.text(), originY=self._ui.originY.text(), originZ=self._ui.originZ.text(),
            point1X=self._ui.point1X.text(), point1Y=self._ui.point1Y.text(), point1Z=self._ui.point1Z.text(),
            point2X=self._ui.point2X.text(), point2Y=self._ui.point2Y.text(), point2Z=self._ui.point2Z.text(),
            point1Samples=self._ui.point1Samples.text(),
            point2Samples=self._ui.point2Samples.text())
        errors = ScaffoldsDB().scaffoldErrors(draft)
        if errors:
            await AsyncMessageBox().critical(self, self.tr('Input Error'), '\n'.join(errors))
            return False

        return True


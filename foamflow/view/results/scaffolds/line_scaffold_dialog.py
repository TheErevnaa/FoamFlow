#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import QDialog

from foamflow.base.scaffold.line_scaffold import LineScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

from widgets.async_message_box import AsyncMessageBox

from .line_scaffold_dialog_ui import Ui_LineScaffoldDialog
from .point_pick_helper import PointPickController
from foamflow.core_utils import tasks


class LineScaffoldDialog(QDialog):
    def __init__(self, parent, line: LineScaffold, isNew=False):
        super().__init__(parent)

        self._ui = Ui_LineScaffoldDialog()
        self._ui.setupUi(self)

        self._line = line

        if isNew:
            self._ui.ok.setText('Create')

        self._ui.name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))

        self._ui.point1X.setValidator(QDoubleValidator())
        self._ui.point1Y.setValidator(QDoubleValidator())
        self._ui.point1Z.setValidator(QDoubleValidator())

        self._ui.point2X.setValidator(QDoubleValidator())
        self._ui.point2Y.setValidator(QDoubleValidator())
        self._ui.point2Z.setValidator(QDoubleValidator())

        self._ui.numberOfSamples.setValidator(QIntValidator())

        self._ui.name.setText(line.name)

        self._ui.point1X.setText(line.point1X)
        self._ui.point1Y.setText(line.point1Y)
        self._ui.point1Z.setText(line.point1Z)

        self._ui.point2X.setText(line.point2X)
        self._ui.point2Y.setText(line.point2Y)
        self._ui.point2Z.setText(line.point2Z)

        self._ui.numberOfSamples.setText(str(line.numberOfSamples))

        self._addPickControls()

        self._connectSignalsSlots()

    def _addPickControls(self):
        # GW.6-D (scaffolds/04_line, 05_rake): each point's pick sits on its own row of
        # the End points X/Y/Z grid (column 4) instead of a separate 'Pick from 3D
        # view' box; the buttons keep their objectNames (makeButtonBtn_0, _1) and wiring.
        self._pickController = PointPickController(self)
        grid = self._ui.gridLayout_2
        grid.addWidget(self._pickController.button(
            self._ui.point1X, self._ui.point1Y, self._ui.point1Z, self.tr('Pick')), 1, 4)
        grid.addWidget(self._pickController.button(
            self._ui.point2X, self._ui.point2Y, self._ui.point2Z, self.tr('Pick')), 2, 4)

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._okClicked)
        self._ui.cancel.clicked.connect(self._cancelClicked)

    @tasks.guardedAsyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        self._line.name = self._ui.name.text()

        self._line.point1X = self._ui.point1X.text()
        self._line.point1Y = self._ui.point1Y.text()
        self._line.point1Z = self._ui.point1Z.text()

        self._line.point2X = self._ui.point2X.text()
        self._line.point2Y = self._ui.point2Y.text()
        self._line.point2Z = self._ui.point2Z.text()

        self._line.numberOfSamples = int(self._ui.numberOfSamples.text())

        self.accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        self.reject()

    async def _valid(self) -> bool:
        # W1-E (C-03/C-04/C-05): validate a staged copy (finite, distinct
        # endpoints, samples >= 2, case-file schema) before any mutation.
        # RakeScaffoldDialog inherits this.
        import dataclasses
        draft = dataclasses.replace(
            self._line,
            name=self._ui.name.text(),
            point1X=self._ui.point1X.text(), point1Y=self._ui.point1Y.text(), point1Z=self._ui.point1Z.text(),
            point2X=self._ui.point2X.text(), point2Y=self._ui.point2Y.text(), point2Z=self._ui.point2Z.text(),
            numberOfSamples=self._ui.numberOfSamples.text())
        errors = ScaffoldsDB().scaffoldErrors(draft)
        if errors:
            await AsyncMessageBox().critical(self, self.tr('Input Error'), '\n'.join(errors))
            return False

        return True


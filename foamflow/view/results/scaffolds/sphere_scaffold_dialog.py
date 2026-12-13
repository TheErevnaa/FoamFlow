#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import QDialog

from foamflow.base.scaffold.sphere_scaffold import SphereScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

from widgets.async_message_box import AsyncMessageBox

from .sphere_scaffold_dialog_ui import Ui_SphereScaffoldDialog
from .point_pick_helper import PointPickController
from foamflow.core_utils import tasks


class SphereScaffoldDialog(QDialog):
    def __init__(self, parent, sphere: SphereScaffold, isNew=False):
        super().__init__(parent)

        self._ui = Ui_SphereScaffoldDialog()
        self._ui.setupUi(self)

        self._sphere = sphere

        if isNew:
            self._ui.ok.setText('Create')

        self._ui.name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))

        self._ui.centerX.setValidator(QDoubleValidator())
        self._ui.centerY.setValidator(QDoubleValidator())
        self._ui.centerZ.setValidator(QDoubleValidator())

        self._ui.radius.setValidator(QDoubleValidator())

        self._ui.longitudeSamples.setValidator(QIntValidator())
        self._ui.latitudeSamples.setValidator(QIntValidator())

        self._ui.name.setText(sphere.name)

        self._ui.centerX.setText(sphere.centerX)
        self._ui.centerY.setText(sphere.centerY)
        self._ui.centerZ.setText(sphere.centerZ)

        self._ui.radius.setText(sphere.radius)

        self._ui.longitudeSamples.setText(str(sphere.longitudeSamples))
        self._ui.latitudeSamples.setText(str(sphere.latitudeSamples))

        self._addPickControls()

        self._connectSignalsSlots()

    def _addPickControls(self):
        # GW.6-D (scaffolds/08_sphere): the Center pick sits on the Center row of the
        # Geometry X/Y/Z grid (column 4) instead of a separate 'Pick from 3D view'
        # box; the button keeps its objectName (makeButtonBtn_0) and its wiring.
        self._pickController = PointPickController(self)
        pick = self._pickController.button(
            self._ui.centerX, self._ui.centerY, self._ui.centerZ, self.tr('Pick'))
        self._ui.gridLayout_2.addWidget(pick, 1, 4)

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._okClicked)
        self._ui.cancel.clicked.connect(self._cancelClicked)

    @tasks.guardedAsyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        self._sphere.name = self._ui.name.text()

        self._sphere.centerX = self._ui.centerX.text()
        self._sphere.centerY = self._ui.centerY.text()
        self._sphere.centerZ = self._ui.centerZ.text()

        self._sphere.radius = self._ui.radius.text()

        self._sphere.longitudeSamples = int(self._ui.longitudeSamples.text())
        self._sphere.latitudeSamples = int(self._ui.latitudeSamples.text())

        self.accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        self.reject()

    async def _valid(self) -> bool:
        # W1-E (C-03/C-04/C-05): validate a staged copy (finite center,
        # radius > 0, samples >= 4, case-file schema) before any mutation.
        import dataclasses
        draft = dataclasses.replace(
            self._sphere,
            name=self._ui.name.text(),
            centerX=self._ui.centerX.text(), centerY=self._ui.centerY.text(), centerZ=self._ui.centerZ.text(),
            radius=self._ui.radius.text(),
            longitudeSamples=self._ui.longitudeSamples.text(),
            latitudeSamples=self._ui.latitudeSamples.text())
        errors = ScaffoldsDB().scaffoldErrors(draft)
        if errors:
            await AsyncMessageBox().critical(self, self.tr('Input Error'), '\n'.join(errors))
            return False

        return True

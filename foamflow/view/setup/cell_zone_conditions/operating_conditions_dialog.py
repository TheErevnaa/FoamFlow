#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog, QMessageBox, QLineEdit, QFormLayout

from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.general_db import GeneralDB
from .operating_conditions_dialog_ui import Ui_OperatingConditionsDialog


class OperatingConditionsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_OperatingConditionsDialog()
        self._ui.setupUi(self)

        # Reference height for constant/hRef (buoyant/gravity cases; distinct
        # from the atmosphericBoundaryLayer referenceHeight).
        self._referenceHeightEdit = QLineEdit(self)
        self._referenceHeightEdit.setObjectName('referenceHeightEdit')
        self._referenceHeightEdit.setToolTip(self.tr(
            'Reference height hRef [m] written to constant/hRef '
            '(buoyant solvers; 0 omits the file default).'))
        form = self._ui.referencePressureLocationX.parentWidget().layout()
        if isinstance(form, QFormLayout):
            form.addRow(self.tr('Reference Height [m]'), self._referenceHeightEdit)

        self._xpath = GeneralDB.OPERATING_CONDITIONS_XPATH
        self._load()

    def accept(self):
        writer = CoreDBWriter()
        writer.append(self._xpath + '/pressure', self._ui.operationPressure.text(), self.tr("Operating Pressure"))
        writer.append(self._xpath + '/referencePressureLocation/x',
                      self._ui.referencePressureLocationX.text(), self.tr("Refeerence Pressure Location X"))
        writer.append(self._xpath + '/referencePressureLocation/y',
                      self._ui.referencePressureLocationY.text(), self.tr("Refeerence Pressure Location Y"))
        writer.append(self._xpath + '/referencePressureLocation/z',
                      self._ui.referencePressureLocationZ.text(), self.tr("Refeerence Pressure Location Z"))
        if self._referenceHeightEdit.text().strip():
            writer.append(self._xpath + '/referenceHeight',
                          self._referenceHeightEdit.text(), self.tr("Reference Height"))

        errorCount = writer.write()
        if errorCount > 0:
            QMessageBox.critical(self, self.tr("Input Error"), writer.firstError().toMessage())
        else:
            super().accept()

    def _load(self):
        db = coredb.CoreDB()

        def _optional(path, default=''):
            # Optional leaves (created on first save) must load as defaults
            # instead of raising LookupError.
            try:
                return db.getValue(path)
            except LookupError:
                return default

        self._ui.operationPressure.setText(_optional(self._xpath + '/pressure', '101325'))
        self._ui.referencePressureLocationX.setText(_optional(self._xpath + '/referencePressureLocation/x', '0'))
        self._ui.referencePressureLocationY.setText(_optional(self._xpath + '/referencePressureLocation/y', '0'))
        self._ui.referencePressureLocationZ.setText(_optional(self._xpath + '/referencePressureLocation/z', '0'))
        self._referenceHeightEdit.setText(_optional(self._xpath + '/referenceHeight'))

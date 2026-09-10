#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.project import Project
from foamflow.coredb.reference_values_db import ReferenceValuesDB
from foamflow.view.widgets.content_page import ContentPage
from .reference_values_page_ui import Ui_ReferenceValuesPage


class ReferenceValuesPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_ReferenceValuesPage()
        self._ui.setupUi(self)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH
        apply_numeric_validator_with_feedback(self._ui.area, 'area', self.tr("Area"), xpath=xpath + '/area')
        apply_numeric_validator_with_feedback(self._ui.density, 'density', self.tr("Density"), xpath=xpath + '/density')
        apply_numeric_validator_with_feedback(self._ui.length, 'length', self.tr("Length"), xpath=xpath + '/length')
        apply_numeric_validator_with_feedback(self._ui.velocity, 'velocity', self.tr("Velocity"), xpath=xpath + '/velocity')
        apply_numeric_validator_with_feedback(self._ui.pressure, 'pressure', self.tr("Pressure"), xpath=xpath + '/pressure')

        self._connectSignalsSlots()
        self._updateEnabled()
        self._load()

    @qasync.asyncSlot()
    async def save(self):
        xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH

        writer = CoreDBWriter()
        writer.append(xpath + '/area', self._ui.area.text(), self.tr("Area"))
        writer.append(xpath + '/density', self._ui.density.text(), self.tr("Density"))
        writer.append(xpath + '/length', self._ui.length.text(), self.tr("Length"))
        writer.append(xpath + '/velocity', self._ui.velocity.text(), self.tr("Velocity"))
        writer.append(xpath + '/pressure', self._ui.pressure.text(), self.tr("Pressure"))

        errorCount = writer.write()
        if errorCount > 0:
            QMessageBox.critical(self, self.tr("Input Error"), writer.firstError().toMessage())
            return False

        return True

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

    def _load(self):
        db = coredb.CoreDB()

        xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH
        self._ui.area.setText(db.getValue(xpath + '/area'))
        self._ui.density.setText(db.getValue(xpath + '/density'))
        self._ui.length.setText(db.getValue(xpath + '/length'))
        self._ui.velocity.setText(db.getValue(xpath + '/velocity'))
        self._ui.pressure.setText(db.getValue(xpath + '/pressure'))

    def _updateEnabled(self):
        self.setEnabled(not WorkflowAPIFacade.instance().is_solver_active())

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb.models_db import ModelsDB
from .cyclic_dialog_ui import Ui_CyclicDialog
from .coupled_boundary_condition_dialog import CoupledBoundaryConditionDialog


class CyclicDialog(CoupledBoundaryConditionDialog):
    BOUNDARY_TYPE = BoundaryType.CYCLIC
    RELATIVE_XPATH = '/cyclic'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid)
        self._ui = Ui_CyclicDialog()
        self._ui.setupUi(self)

        self._xpath = BoundaryDB.getXPath(bcid)
        self._coupledBoundary = None
        self._dialog = None

        self._buildPrghCyclicWidgets()

        self._connectSignalsSlots()
        self._load()

    def _buildPrghCyclicWidgets(self):
        # Buoyant/VoF cyclic hydrostatic pressure (prghCyclicPressure, e.g.
        # trayedPipe). Only meaningful when the case solves p_rgh, so gate on a
        # multiphase or plain-p buoyancy model. Built programmatically to avoid
        # regenerating the .ui.
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit
        self._prghCyclicGroup = QGroupBox(self.tr('Hydrostatic Cyclic Pressure (prghCyclicPressure)'))
        self._prghCyclicGroup.setCheckable(True)
        self._prghCyclicGroup.setChecked(False)
        form = QFormLayout(self._prghCyclicGroup)
        self._rhoInf = QLineEdit()
        self._rhoInf.setObjectName('rhoInf')
        self._rhoInf.setPlaceholderText(self.tr('optional — pins pressure level on one patch of the pair'))
        form.addRow(self.tr('rhoInf'), self._rhoInf)

        try:
            visible = ModelsDB.isMultiphaseModelOn() or ModelsDB.isBuoyancyForceOn()
        except Exception:
            visible = True
        self._prghCyclicGroup.setVisible(visible)

        layout = self.layout()
        if layout is not None:
            layout.addWidget(self._prghCyclicGroup)

    @qasync.asyncSlot()
    async def accept(self):
        if not self._coupledBoundary:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Coupled Boundary'))
            return

        try:
            with coredb.CoreDB() as db:
                coupleTypeChanged = self._changeCoupledBoundary(db, self._coupledBoundary, self.BOUNDARY_TYPE)

                checked = self._prghCyclicGroup.isChecked() and self._prghCyclicGroup.isVisible()
                db.setValue(self._xpath + '/cyclic/prghCyclicPressure', 'true' if checked else 'false')
                val = self._rhoInf.text().strip() if checked else ''
                if val:
                    if db.exists(self._xpath + '/cyclic/rhoInf'):
                        db.setValue(self._xpath + '/cyclic/rhoInf', val)
                    else:
                        db.addElementFromString(self._xpath + '/cyclic',
                                                '<rhoInf xmlns="https://foamflow.org">%s</rhoInf>' % val)
                elif db.exists(self._xpath + '/cyclic/rhoInf'):
                    # Empty rhoInf: the writer skips it, so the partner patch omits the key.
                    db.setValue(self._xpath + '/cyclic/rhoInf', '')

                if coupleTypeChanged:
                    self.boundaryTypeChanged.emit(int(self._coupledBoundary))

                super().accept()
        except ValueException as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectCoupledBoundary)

    def _load(self):
        db = coredb.CoreDB()
        self._setCoupledBoundary(db.getValue(self._xpath + '/coupledBoundary'))

        if db.exists(self._xpath + '/cyclic/prghCyclicPressure'):
            self._prghCyclicGroup.setChecked(db.getBool(self._xpath + '/cyclic/prghCyclicPressure'))
        if db.exists(self._xpath + '/cyclic/rhoInf'):
            self._rhoInf.setText(db.getValue(self._xpath + '/cyclic/rhoInf'))

    def _selectCoupledBoundary(self):
        if not self._dialog:
            self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                          BoundaryDB.getBoundarySelectorItemsForCoupling(self._bcid))
            self._dialog.accepted.connect(self._coupledBoundaryAccepted)

        self._dialog.open()

    def _coupledBoundaryAccepted(self):
        self._setCoupledBoundary(self._dialog.selectedItem())

    def _setCoupledBoundary(self, bcid):
        if bcid != '0':
            self._coupledBoundary = str(bcid)
            self._ui.coupledBoundary.setText(BoundaryDB.getBoundaryName(bcid))
        else:
            self._coupledBoundary = 0
            self._ui.coupledBoundary.setText('')

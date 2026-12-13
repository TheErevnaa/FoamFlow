#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Casson coefficients, matching what v13's Casson::read() actually looks up.

The v13 source reads exactly m, tau0, nuMin and nuMax from
`optionalSubDict("CassonCoeffs")` and nothing else -- see
src/MomentumTransportModels/momentumTransportModels/laminar/generalisedNewtonian/
generalisedNewtonianViscosityModels/strainRateViscosityModels/Casson/Casson.C

The form is built here rather than from a .ui file because the generated
*_ui.py modules are build artefacts; a four-field form is not worth a build
step, and this way the objectNames are visible at the point they are set.
"""
import qasync
from PySide6.QtWidgets import QDialog, QVBoxLayout, QFormLayout, QDialogButtonBox, QLabel

from widgets.async_message_box import AsyncMessageBox
from widgets.validation.validation import FormValidator
from widgets.pfloat_line_edit import PFloatLineEdit

from foamflow.coredb import coredb
from foamflow.coredb.material_schema import CassonViscosity


class ViscosityCassonDialog(QDialog):
    def __init__(self, parent, xpath, data):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Casson Viscosity'))
        self.setObjectName('viscosityCassonDialog')

        layout = QVBoxLayout(self)
        note = QLabel(self.tr(
            'Shear-thinning law for blood and similar suspensions.\n'
            'nu = (sqrt(tau0 / strainRate) + sqrt(m))^2, clipped to [nuMin, nuMax].'))
        note.setWordWrap(True)
        layout.addWidget(note)

        form = QFormLayout()
        self._m = PFloatLineEdit()
        self._m.setObjectName('cassonM')
        self._tau0 = PFloatLineEdit()
        self._tau0.setObjectName('cassonTau0')
        self._nuMin = PFloatLineEdit()
        self._nuMin.setObjectName('cassonMinimumViscosity')
        self._nuMax = PFloatLineEdit()
        self._nuMax.setObjectName('cassonMaximumViscosity')
        form.addRow(self.tr('m (m²/s):'), self._m)
        form.addRow(self.tr('tau0 (m²/s²):'), self._tau0)
        form.addRow(self.tr('Minimum Viscosity (m²/s):'), self._nuMin)
        form.addRow(self.tr('Maximum Viscosity (m²/s):'), self._nuMax)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._ok = buttons.button(QDialogButtonBox.Ok)
        self._ok.setObjectName('ok')
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._ok.clicked.connect(self._accept)

        self._xpath = xpath + '/transport/casson'
        self._load(data)

    def getValues(self):
        return CassonViscosity(
            m=self._m.text(),
            tau0=self._tau0.text(),
            minimumViscosity=self._nuMin.text(),
            maximumViscosity=self._nuMax.text(),
        )

    @qasync.asyncSlot()
    async def _accept(self):
        validator = FormValidator()
        validator.addRequiredValidation(self._m, self.tr('m'))
        validator.addRequiredValidation(self._tau0, self.tr('tau0'))
        validator.addRequiredValidation(self._nuMin, self.tr('Minimum Viscosity'))
        validator.addRequiredValidation(self._nuMax, self.tr('Maximum Viscosity'))

        valid, msg = validator.validate()
        if valid:
            self.accept()
        else:
            await AsyncMessageBox().information(self, self.tr('Input Error'), msg)

    def _load(self, data):
        if data is None:
            db = coredb.CoreDB()
            try:
                # Each read goes straight into its widget, as before the belt,
                # so the loader-address derivation still binds the four
                # objectNames to their leaves. Reading into a `data` local
                # first would give that local a second, non-read binding in
                # the handler below, and the derivation refuses such a local
                # -- the four addresses would silently leave the inventory.
                self._m.setText(db.getValue(self._xpath + '/m'))
                self._tau0.setText(db.getValue(self._xpath + '/tau0'))
                self._nuMin.setText(
                    db.getValue(self._xpath + '/minimumViscosity'))
                self._nuMax.setText(
                    db.getValue(self._xpath + '/maximumViscosity'))
                return
            except LookupError:
                # FF-0028 belt. `casson` is minOccurs="0" and reached the
                # schema without a migration, so a project upgraded before
                # v61 has no block here at all. This runs in the CONSTRUCTOR,
                # so the raise escapes before the dialog exists and the user
                # gets no window and no message -- the campaign artefact's
                # whole detail is the bare string `LookupError:`, because
                # `getValue`'s raise carries no argument.
                #
                # A missing block means "not configured yet", which is what a
                # brand new material means too, so the answer is the same
                # answer: the schema defaults. Written back only if the user
                # presses OK.
                data = CassonViscosity()

        self._m.setText(data.m)
        self._tau0.setText(data.tau0)
        self._nuMin.setText(data.minimumViscosity)
        self._nuMax.setText(data.maximumViscosity)

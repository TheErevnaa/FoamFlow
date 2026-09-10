#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""An arbitrary measured rheology curve: nu as a Function1 of strain rate.

v13 builds this one with

    Function1<scalar>::New("function", dimless/dimTime, dimKinematicViscosity,
                           viscosityProperties.optionalSubDict("strainRateFunctionCoeffs"))

so the coefficient is a Function1 keyed `function`, mapping strain rate (1/s) to
kinematic viscosity (m²/s). A table is what the model is for -- a constant nu is
simply a Newtonian fluid, and choosing it here would make the selection a no-op.
The constant form is still offered because v13 accepts it and hiding a valid
choice is its own kind of lie; the note says what it means.

v13's own header documents the example as `function polynomial ((0 0.1) (1 1.3))`.
Function1 has many more forms than the two this shares with every other Function1
control in the product -- constant and table. A table reproduces any of them to
whatever resolution the user wants, and widening the shared widget is a change to
every Function1 in the GUI, so it is deliberately not done here.
"""
import qasync
from PySide6.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox, QLabel

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.base import Function1Scalar
from foamflow.base.constants import Function1Type
from foamflow.coredb import coredb
from foamflow.view.setup.models.DPM.function1_widget import Function1ScalarWidget


class ViscosityStrainRateFunctionDialog(QDialog):
    def __init__(self, parent, xpath, data):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Strain-Rate Function Viscosity'))
        self.setObjectName('viscosityStrainRateFunctionDialog')

        layout = QVBoxLayout(self)
        note = QLabel(self.tr(
            'Kinematic viscosity as a function of strain rate.\n'
            'Table rows are (strain rate 1/s, kinematic viscosity m²/s); v13 '
            'interpolates linearly between them.\n'
            'A constant value makes the fluid Newtonian.'))
        note.setWordWrap(True)
        layout.addWidget(note)

        self._function = Function1ScalarWidget(self)
        self._function.setObjectName('function')
        self._function.setObjectName('strainRateFunction')
        self._function.setup([Function1Type.CONSTANT, Function1Type.TABLE])
        layout.addWidget(self._function)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._ok = buttons.button(QDialogButtonBox.Ok)
        self._ok.setObjectName('ok')
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._ok.clicked.connect(self._accept)

        self._xpath = xpath + '/transport/strainRateFunction'
        self._data = data
        self._load(data)

    def getValues(self):
        data = Function1Scalar()
        self._function.updateData(data)
        return data

    @qasync.asyncSlot()
    async def _accept(self):
        data = self.getValues()
        if data.type == Function1Type.TABLE and len(data.table) < 2:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'),
                self.tr('A strain-rate table needs at least two rows to '
                        'interpolate between.'))
            return
        self.accept()

    def _load(self, data):
        if data is None:
            data = Function1Scalar.fromElement(
                coredb.CoreDB().getElement(self._xpath + '/function'))
        self._function.setData(data)

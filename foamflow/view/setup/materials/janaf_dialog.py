#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtWidgets import QDialog

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.material_schema import JanafSpecificHeat
from .janaf_dialog_ui import Ui_JanafDialog


class JanafDialog(QDialog):
    def __init__(self, parent, title, xpath, data):
        super().__init__(parent)
        self._ui = Ui_JanafDialog()
        self._ui.setupUi(self)
        self.setWindowTitle(title)

        self._connectSignalsSlots()

        self._xpath = xpath + '/specificHeat/janaf'
        self._data = data

        self._load()

    def getValues(self):
        return self._data

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        if self._data is None:
            db = coredb.CoreDB()

            def _value(path, default):
                # The janaf subtree is created on first save; opening the
                # dialog right after switching the specification to JANAF
                # must show defaults instead of raising LookupError.
                try:
                    return db.getValue(path) or default
                except LookupError:
                    return default

            self._ui.tLow.setText(_value(self._xpath + '/lowTemperature', '200'))
            self._ui.tCommon.setText(_value(self._xpath + '/commonTemperature', '1000'))
            self._ui.tHigh.setText(_value(self._xpath + '/highTemperature', '6000'))
            lowCoefficients = _value(self._xpath + '/lowCoefficients', '0 0 0 0 0 0 0')
            highCoefficients = _value(self._xpath + '/highCoefficients', '0 0 0 0 0 0 0')

        else:
            self._ui.tLow.setText(self._data.lowTemperature)
            self._ui.tCommon.setText(self._data.commonTemperature)
            self._ui.tHigh.setText(self._data.highTemperature)
            lowCoefficients = self._data.lowCoefficients
            highCoefficients = self._data.highCoefficients

        coefficients = lowCoefficients.split()
        self._ui.a0Low.setText(coefficients[0])
        self._ui.a1Low.setText(coefficients[1])
        self._ui.a2Low.setText(coefficients[2])
        self._ui.a3Low.setText(coefficients[3])
        self._ui.a4Low.setText(coefficients[4])
        self._ui.a5Low.setText(coefficients[5])
        self._ui.a6Low.setText(coefficients[6])

        coefficients = highCoefficients.split()
        self._ui.a0High.setText(coefficients[0])
        self._ui.a1High.setText(coefficients[1])
        self._ui.a2High.setText(coefficients[2])
        self._ui.a3High.setText(coefficients[3])
        self._ui.a4High.setText(coefficients[4])
        self._ui.a5High.setText(coefficients[5])
        self._ui.a6High.setText(coefficients[6])

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            # v13 janafThermo::checkInputData bounds only the ORDER
            # (Tlow < Tcommon <= Thigh); there is no 200 K / 6000 K limit
            # (t195 biconic uses 100 / 10000; t165 simplifiedSiwek Tlow 0).
            tLow    = PFloat(self._ui.tLow.text(),    self.tr('T<sub>Low</sub>'), low=0)  # GG-526/538: t165 writes Tlow 0
            tCommon = PFloat(self._ui.tCommon.text(), self.tr('T<sub>Common</sub>'))
            tHigh   = PFloat(self._ui.tHigh.text(),   self.tr('T<sub>High</sub>'))

            a0Low = PFloat(self._ui.a0Low.text(), self.tr('Low Coefficient a0'))
            a1Low = PFloat(self._ui.a1Low.text(), self.tr('Low Coefficient a1'))
            a2Low = PFloat(self._ui.a2Low.text(), self.tr('Low Coefficient a2'))
            a3Low = PFloat(self._ui.a3Low.text(), self.tr('Low Coefficient a3'))
            a4Low = PFloat(self._ui.a4Low.text(), self.tr('Low Coefficient a4'))
            a5Low = PFloat(self._ui.a5Low.text(), self.tr('Low Coefficient a5'))
            a6Low = PFloat(self._ui.a6Low.text(), self.tr('Low Coefficient a6'))

            a0High = PFloat(self._ui.a0High.text(), self.tr('High Coefficient a0'))
            a1High = PFloat(self._ui.a1High.text(), self.tr('High Coefficient a1'))
            a2High = PFloat(self._ui.a2High.text(), self.tr('High Coefficient a2'))
            a3High = PFloat(self._ui.a3High.text(), self.tr('High Coefficient a3'))
            a4High = PFloat(self._ui.a4High.text(), self.tr('High Coefficient a4'))
            a5High = PFloat(self._ui.a5High.text(), self.tr('High Coefficient a5'))
            a6High = PFloat(self._ui.a6High.text(), self.tr('High Coefficient a6'))

        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        if tLow >= tCommon:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('T<sub>Common</sub> must be greater than T<sub>Low</sub>.'))
            return

        if tHigh < tCommon:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('T<sub>Common</sub> must not exceed T<sub>High</sub>.'))
            return

        self._data = JanafSpecificHeat(
            lowTemperature=str(tLow),
            commonTemperature=str(tCommon),
            highTemperature=str(tHigh),
            lowCoefficients=f"{str(a0Low)} "
                            f"{str(a1Low)} "
                            f"{str(a2Low)} "
                            f"{str(a3Low)} "
                            f"{str(a4Low)} "
                            f"{str(a5Low)} "
                            f"{str(a6Low)}",
            highCoefficients=f"{str(a0High)} "
                             f"{str(a1High)} "
                             f"{str(a2High)} "
                             f"{str(a3High)} "
                             f"{str(a4High)} "
                             f"{str(a5High)} "
                             f"{str(a6High)}"
        )

        self.accept()

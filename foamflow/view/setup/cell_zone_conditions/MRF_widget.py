#!/usr/bin/env python
# -*- coding: utf-8 -*-

import math

from PySide6.QtWidgets import QCheckBox, QWidget

from foamflow.base.base import Function1Scalar
from foamflow.base.constants import Function1Type
from foamflow.view.setup.models.DPM.function1_widget import Function1ScalarWidget

from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from .MRF_widget_ui import Ui_MRFWidget


class MRFWidget(QWidget):
    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_MRFWidget()
        self._ui.setupUi(self)
        self.setVisible(False)

        self._xpath = xpath + '/mrf'

        # MA-051: optional time-varying speed (v13 omega is a Function1,
        # MRFZone.C:176-178). Unchecked = the constant speed above, as before.
        self._speedFnCb = QCheckBox(self.tr('Time-varying speed (table, rad/s)'), self)
        self._speedFnCb.setObjectName('rotatingSpeedFunctionEnabled')
        self._speedFn = Function1ScalarWidget(self)
        self._speedFn.setObjectName('rotatingSpeedFunction')
        self._speedFn.setup([Function1Type.CONSTANT, Function1Type.TABLE])
        self._speedFn.setVisible(False)
        self._ui.formLayout.addRow(self._speedFnCb)
        self._ui.formLayout.addRow(self._speedFn)
        self._speedFnCb.toggled.connect(self._speedFn.setVisible)
        self._speedFnCb.toggled.connect(self._seedSpeedFn)

        self._connectSignalsSlots()

    def _seedSpeedFn(self, checked):
        # FF-0245: ticking the box on a zone that has no stored function left
        # the Function1 widget empty (constant '' / table None). Seed the
        # constant from the rotating speed (rpm -> rad/s) and the table as [].
        if not checked or self._speedFn._constant is None:
            return
        if self._speedFn._constant.text().strip():
            return
        try:
            rad = float(self._ui.rotatingSpeed.text()) * 2.0 * math.pi / 60.0
        except ValueError:
            rad = 0.0
        self._speedFn._constant.setText(f'{rad:.10g}')

    def load(self):
        db = coredb.CoreDB()
        self._ui.rotatingSpeed.setText(db.getValue(self._xpath + '/rotatingSpeed'))
        self._ui.rotationAxisOriginX.setText(db.getValue(self._xpath + '/rotationAxisOrigin/x'))
        self._ui.rotationAxisOriginY.setText(db.getValue(self._xpath + '/rotationAxisOrigin/y'))
        self._ui.rotationAxisOriginZ.setText(db.getValue(self._xpath + '/rotationAxisOrigin/z'))
        self._ui.rotationAxisDirectionX.setText(db.getValue(self._xpath + '/rotationAxisDirection/x'))
        self._ui.rotationAxisDirectionY.setText(db.getValue(self._xpath + '/rotationAxisDirection/y'))
        self._ui.rotationAxisDirectionZ.setText(db.getValue(self._xpath + '/rotationAxisDirection/z'))
        fnXpath = self._xpath + '/rotatingSpeedFunction'
        if db.exists(fnXpath):
            self._speedFn.setData(Function1Scalar.fromElement(db.getElement(fnXpath)))
            self._speedFnCb.setChecked(True)
        else:
            self._speedFnCb.setChecked(False)

    def values(self):
        """The mrf settings of cell_zones.condition.set."""
        ui, fn = self._ui, self._speedFn
        return {'rotating_speed': ui.rotatingSpeed.text(),
                'origin': [ui.rotationAxisOriginX.text(), ui.rotationAxisOriginY.text(),
                           ui.rotationAxisOriginZ.text()],
                'direction': [ui.rotationAxisDirectionX.text(), ui.rotationAxisDirectionY.text(),
                              ui.rotationAxisDirectionZ.text()],
                'speed_function': {
                    'enabled': self._speedFnCb.isChecked(), 'type': fn._type.currentData().value,
                    'constant': fn._constant.text(),
                    'table': [[row.t, row.v] for row in fn._inputs[Function1Type.TABLE].data() or []]}}
    def _connectSignalsSlots(self):
        # MA-058 / AUD-039: v13 MRFZone reads no nonRotatingPatches; the static-boundary selector is gone.
        pass

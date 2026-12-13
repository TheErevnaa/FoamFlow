#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Point scaffold dialog (G1-T2). Mutates the scaffold and accepts;
persistence is handled by the caller (scaffold_actions pattern)."""
import qasync
from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QRegularExpressionValidator
from PySide6.QtWidgets import QDialog, QFormLayout, QLineEdit, QPushButton, QHBoxLayout

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.scaffold.point_scaffold import PointScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.view.results.scaffolds.point_pick_helper import PointPickController


class PointScaffoldDialog(QDialog):
    def __init__(self, parent, point: PointScaffold, isNew=False):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Point'))
        self._point = point

        form = QFormLayout(self)
        self._name = QLineEdit(point.name)
        self._name.setObjectName('name')
        self._name.setValidator(QRegularExpressionValidator(
            QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))
        form.addRow(self.tr('Name'), self._name)

        self._x = QLineEdit(point.pointX)
        self._x.setObjectName('x')
        self._y = QLineEdit(point.pointY)
        self._y.setObjectName('y')
        self._z = QLineEdit(point.pointZ)
        self._z.setObjectName('z')
        for w in (self._x, self._y, self._z):
            w.setValidator(QDoubleValidator())
        form.addRow(self.tr('X (m)'), self._x)
        form.addRow(self.tr('Y (m)'), self._y)
        form.addRow(self.tr('Z (m)'), self._z)

        self._pickController = PointPickController(self)
        form.addRow(self._pickController.button(self._x, self._y, self._z))

        buttons = QHBoxLayout()
        ok = QPushButton(self.tr('Create') if isNew else self.tr('OK'))
        ok.setObjectName('initOk')
        ok.clicked.connect(self._okClicked)
        cancel = QPushButton(self.tr('Cancel'))
        cancel.setObjectName('initCancel')
        cancel.clicked.connect(self.reject)
        buttons.addStretch()
        buttons.addWidget(ok)
        buttons.addWidget(cancel)
        form.addRow(buttons)
        # GW.6-D (scaffolds/09_point): coordinates carry their unit (labels above); Create / OK is the
        # default button, Pick a secondary one (point_pick_helper turns its autoDefault off); a little
        # wider so long coordinate values fit.
        ok.setDefault(True)
        cancel.setAutoDefault(False)
        self.setMinimumWidth(320)

    @qasync.asyncSlot()
    async def _okClicked(self):
        name = self._name.text().strip()
        if not name:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('Enter the name.'))
            return
        if ScaffoldsDB().nameDuplicates(self._point.uuid, name):
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('The name already exists.'))
            return
        # W1-E (C-03/C-04): nan/inf passed float() and then failed the
        # case-file save; validate a staged copy instead.
        import dataclasses
        errors = ScaffoldsDB().scaffoldErrors(dataclasses.replace(
            self._point, name=name, pointX=self._x.text(), pointY=self._y.text(), pointZ=self._z.text()))
        if errors:
            await AsyncMessageBox().information(self, self.tr('Input Error'), '\n'.join(errors))
            return

        self._point.name = name
        self._point.pointX = self._x.text()
        self._point.pointY = self._y.text()
        self._point.pointZ = self._z.text()
        self.accept()

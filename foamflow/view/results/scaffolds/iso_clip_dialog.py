#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Iso-clip scaffold dialog (G1-T2). Mutates the scaffold and accepts;
persistence is handled by the caller (ScaffoldsPage pattern)."""
import qasync
from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QPushButton)

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.scaffold.iso_clip import IsoClipScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.view.widgets.post_field_selector import (loadFieldsComboBox,
                                                       connectFieldsToComponents)


class IsoClipDialog(QDialog):
    def __init__(self, parent, isoClip: IsoClipScaffold, isNew=False):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Iso-Clip'))
        self._isoClip = isoClip

        form = QFormLayout(self)
        self._name = QLineEdit(isoClip.name)
        self._name.setObjectName('name')
        self._name.setValidator(QRegularExpressionValidator(
            QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))
        form.addRow(self.tr('Name'), self._name)

        self._field = QComboBox()
        self._field.setObjectName('field')
        self._fieldComponent = QComboBox()
        self._fieldComponent.setObjectName('fieldComponent')
        loadFieldsComboBox(self._field)
        connectFieldsToComponents(self._field, self._fieldComponent)
        # preselect current field
        for i in range(self._field.count()):
            f = self._field.itemData(i)
            if f is not None and f.codeName == isoClip.field.codeName \
                    and f.category == isoClip.field.category:
                self._field.setCurrentIndex(i)
                break
        form.addRow(self.tr('Field'), self._field)
        form.addRow(self.tr('Component'), self._fieldComponent)

        self._minValue = QLineEdit(isoClip.minValue)
        self._minValue.setObjectName('minValue')
        self._maxValue = QLineEdit(isoClip.maxValue)
        self._maxValue.setObjectName('maxValue')
        for w in (self._minValue, self._maxValue):
            w.setValidator(QDoubleValidator())
        form.addRow(self.tr('Min value'), self._minValue)
        form.addRow(self.tr('Max value'), self._maxValue)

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

    @qasync.asyncSlot()
    async def _okClicked(self):
        name = self._name.text().strip()
        if not name:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('Enter the name.'))
            return
        if ScaffoldsDB().nameDuplicates(self._isoClip.uuid, name):
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('The name already exists.'))
            return
        try:
            lo = float(self._minValue.text())
            hi = float(self._maxValue.text())
        except ValueError:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('Values must be numbers.'))
            return
        if hi <= lo:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('Max must be greater than Min.'))
            return

        self._isoClip.name = name
        if self._field.currentData() is not None:
            self._isoClip.field = self._field.currentData()
        if self._fieldComponent.currentData() is not None:
            self._isoClip.fieldComponent = self._fieldComponent.currentData()
        self._isoClip.minValue = self._minValue.text()
        self._isoClip.maxValue = self._maxValue.text()
        self.accept()

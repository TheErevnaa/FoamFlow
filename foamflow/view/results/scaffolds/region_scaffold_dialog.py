#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Region scaffold dialog (WP-40, N-24). Mutates the scaffold and accepts;
persistence is handled by the caller (scaffold_actions pattern), exactly as
for PointScaffoldDialog."""
import dataclasses

import qasync
from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QPushButton,
                               QWidget)

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.scaffold.region_scaffold import RegionScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

_METHODS = (('expr', 'Expression'), ('czone', 'Cell zone'), ('set', 'Cell set (topoSet)'), ('box', 'Box'))


class RegionScaffoldDialog(QDialog):
    def __init__(self, parent, region: RegionScaffold, isNew=False):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Region'))
        self._region = region

        form = QFormLayout(self)
        self._form = form
        self._name = QLineEdit(region.name)
        self._name.setObjectName('name')
        self._name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))
        form.addRow(self.tr('Name'), self._name)

        self._method = QComboBox()
        self._method.setObjectName('results.regionMethod')
        for key, label in _METHODS:
            self._method.addItem(self.tr(label), key)
        self._method.setCurrentIndex(max(0, self._method.findData(region.method)))
        form.addRow(self.tr('Method'), self._method)

        self._expression = QLineEdit(region.expression)
        self._expression.setObjectName('results.regionExpression')
        self._expression.setPlaceholderText('mag(U) < 0.5')
        self._zone = QLineEdit(region.zoneName)
        self._zone.setObjectName('results.regionZone')
        self._set = QLineEdit(region.setName)
        self._set.setObjectName('results.regionSet')
        self._boxMin = [self._number('results.regionBoxMin' + a, getattr(region, 'boxMin' + a)) for a in 'XYZ']
        self._boxMax = [self._number('results.regionBoxMax' + a, getattr(region, 'boxMax' + a)) for a in 'XYZ']

        self._rows = {
            'expr': [(self.tr('Expression'), self._expression)],
            'czone': [(self.tr('Cell zone'), self._zone)],
            'set': [(self.tr('Cell set'), self._set)],
            'box': [('', self._boxHeader()), (self.tr('Box min'), self._triple(self._boxMin)),
                    (self.tr('Box max'), self._triple(self._boxMax))],
        }
        self._rowWidgets = {}
        for key, rows in self._rows.items():
            for label, widget in rows:
                form.addRow(label, widget)
                self._rowWidgets[widget] = form.labelForField(widget)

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

        self._method.currentIndexChanged.connect(self._showMethod)
        self._gw6dInit(ok, cancel)  # GW.6-D scaffolds/11_region: shows the method's rows, width, default

    @staticmethod
    def _number(objectName, text):
        w = QLineEdit(text)
        w.setObjectName(objectName)
        w.setValidator(QDoubleValidator())
        return w

    @staticmethod
    def _triple(edits):
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        for e in edits:
            row.addWidget(e)
        return box

    def _showMethod(self):
        current = self._method.currentData()
        for key, rows in self._rows.items():
            for _label, widget in rows:
                visible = key == current
                widget.setVisible(visible)
                label = self._form.labelForField(widget)
                if label is not None:
                    label.setVisible(visible)

    def _gw6dInit(self, ok, cancel):
        """GW.6-D (scaffolds/11_region): the chosen method's rows, a width a real expression fits in,
        Create / OK as the default button."""
        self._showMethod()
        self.setMinimumWidth(420)
        ok.setDefault(True)
        cancel.setAutoDefault(False)

    def _boxHeader(self):
        """GW.6-D (scaffolds/11_region): column header over the Box min / Box max triples."""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        header = QWidget()
        header.setObjectName('boxHeader')
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        for text in (self.tr('X (m)'), self.tr('Y (m)'), self.tr('Z (m)')):
            label = QLabel(text)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(label)
        return header

    def _draft(self, name):
        return dataclasses.replace(
            self._region, name=name, method=self._method.currentData(),
            expression=self._expression.text().strip(), zoneName=self._zone.text().strip(),
            setName=self._set.text().strip(),
            boxMinX=self._boxMin[0].text(), boxMinY=self._boxMin[1].text(), boxMinZ=self._boxMin[2].text(),
            boxMaxX=self._boxMax[0].text(), boxMaxY=self._boxMax[1].text(), boxMaxZ=self._boxMax[2].text())

    @qasync.asyncSlot()
    async def _okClicked(self):
        name = self._name.text().strip()
        if not name:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Enter the name.'))
            return
        if ScaffoldsDB().nameDuplicates(self._region.uuid, name):
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('The name already exists.'))
            return
        draft = self._draft(name)
        errors = ScaffoldsDB().scaffoldErrors(draft)
        if errors:
            await AsyncMessageBox().information(self, self.tr('Input Error'), '\n'.join(errors))
            return

        for f in dataclasses.fields(draft):
            if f.init and f.name != 'uuid':
                setattr(self._region, f.name, getattr(draft, f.name))
        self.accept()

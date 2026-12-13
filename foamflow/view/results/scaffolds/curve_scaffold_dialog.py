#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Curve scaffold dialog (WP-40, N-24). Mutates the scaffold and accepts;
persistence is handled by the caller (scaffold_actions pattern), exactly as
for PointScaffoldDialog."""
import dataclasses

import qasync
from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.scaffold.curve_scaffold import CurveScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

_METHODS = (('spline', 'Spline'), ('poly', 'Polyline'), ('arc', 'Arc (3 points)'),
            ('edge', 'Feature edge of a patch'))


class CurveScaffoldDialog(QDialog):
    def __init__(self, parent, curve: CurveScaffold, isNew=False):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Curve'))
        self._curve = curve

        form = QFormLayout(self)
        self._form = form
        self._name = QLineEdit(curve.name)
        self._name.setObjectName('name')
        self._name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))
        form.addRow(self.tr('Name'), self._name)

        self._method = QComboBox()
        self._method.setObjectName('results.curveMethod')
        for key, label in _METHODS:
            self._method.addItem(self.tr(label), key)
        self._method.setCurrentIndex(max(0, self._method.findData(curve.method)))
        form.addRow(self.tr('Method'), self._method)

        self._points = QPlainTextEdit(curve.points.replace('; ', ';\n') if curve.points else '')
        self._points.setObjectName('results.curvePoints')
        self._points.setPlaceholderText('x y z; x y z; ...')
        self._points.setMaximumHeight(90)
        self._patch = QLineEdit(curve.patch)
        self._patch.setObjectName('results.curvePatch')
        self._angle = QLineEdit(curve.featureAngle)
        self._angle.setObjectName('results.curveFeatureAngle')
        self._angle.setValidator(QDoubleValidator())
        self._samples = QLineEdit(str(curve.numberOfSamples))
        self._samples.setObjectName('results.curveSamples')
        self._samples.setValidator(QIntValidator())

        self._rows = {
            'points': (self.tr('Points (x y z; ...)'), self._points, ('spline', 'poly', 'arc')),
            'samples': (self.tr('Number of samples'), self._samples, ('spline', 'arc')),
            'patch': (self.tr('Patch'), self._patch, ('edge',)),
            'angle': (self.tr('Feature angle'), self._angle, ('edge',)),
        }
        for label, widget, _methods in self._rows.values():
            form.addRow(label, widget)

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
        self._showMethod()

    def _showMethod(self):
        current = self._method.currentData()
        for _label, widget, methods in self._rows.values():
            visible = current in methods
            widget.setVisible(visible)
            label = self._form.labelForField(widget)
            if label is not None:
                label.setVisible(visible)

    def _pointsText(self) -> str:
        return '; '.join(p.strip() for p in self._points.toPlainText().replace('\n', ';').split(';') if p.strip())

    def _draft(self, name):
        samples = self._samples.text().strip()
        return dataclasses.replace(
            self._curve, name=name, method=self._method.currentData(), points=self._pointsText(),
            numberOfSamples=int(samples) if samples.lstrip('-').isdigit() else 0,
            patch=self._patch.text().strip(), featureAngle=self._angle.text().strip())

    @qasync.asyncSlot()
    async def _okClicked(self):
        name = self._name.text().strip()
        if not name:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Enter the name.'))
            return
        if ScaffoldsDB().nameDuplicates(self._curve.uuid, name):
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('The name already exists.'))
            return
        draft = self._draft(name)
        errors = ScaffoldsDB().scaffoldErrors(draft)
        if errors:
            await AsyncMessageBox().information(self, self.tr('Input Error'), '\n'.join(errors))
            return

        for f in dataclasses.fields(draft):
            if f.init and f.name != 'uuid':
                setattr(self._curve, f.name, getattr(draft, f.name))
        self.accept()


# FF-0770 (2026-11-30): the scaffold rule needs 2 or more samples, so the box takes 2 to the label maximum.
_init_before_ff0770 = CurveScaffoldDialog.__init__


def _init_ff0770(self, *args, **kwargs):
    _init_before_ff0770(self, *args, **kwargs)
    self._samples.setValidator(QIntValidator(2, 2147483647, self._samples))


import functools  # noqa: E402  AB1.U3 2026-12-05: update_wrapper keeps __init__'s annotations for the fixture census
functools.update_wrapper(_init_ff0770, _init_before_ff0770)
CurveScaffoldDialog.__init__ = _init_ff0770

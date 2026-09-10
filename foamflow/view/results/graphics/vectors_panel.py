#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fluent-style Vectors panel (R3-T4 UI).

Edits DisplayItem.properties consumed by DisplayControl's vector pipeline:
    vector.style / sampling / stride / inPlane / planeNormal /
    vector.colorField / clampMin / clampMax
"""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QLineEdit,
                               QSpinBox, QVBoxLayout)

from foamflow.base.graphic import props_xml as P


class VectorsPanel(QDialog):
    def __init__(self, parent, displayItem):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Vectors'))
        self._item = displayItem
        props = displayItem.properties

        layout = QVBoxLayout(self)

        styleBox = QGroupBox(self.tr('Style'))
        form = QFormLayout(styleBox)
        self._style = QComboBox()
        self._style.setObjectName('style')
        for label, value in ((self.tr('Arrow'), 'arrow'), (self.tr('Cone'), 'cone'),
                             (self.tr('Line'), 'line'), (self.tr('Sphere'), 'sphere')):
            self._style.addItem(label, value)
        self._style.setCurrentIndex(max(0, self._style.findData(
            P.getStr(props, 'vector.style', 'arrow'))))
        form.addRow(self.tr('Glyph'), self._style)
        layout.addWidget(styleBox)

        sampleBox = QGroupBox(self.tr('Sampling'))
        form = QFormLayout(sampleBox)
        self._sampling = QComboBox()
        self._sampling.setObjectName('sampling')
        for label, value in ((self.tr('Random'), 'random'), (self.tr('Stride'), 'stride')):
            self._sampling.addItem(label, value)
        self._sampling.setCurrentIndex(max(0, self._sampling.findData(
            P.getStr(props, 'vector.sampling', 'random'))))
        form.addRow(self.tr('Mode'), self._sampling)
        self._stride = QSpinBox(minimum=1, maximum=100000)
        self._stride.setObjectName('stride')
        self._stride.setValue(P.getInt(props, 'vector.stride', 1))
        form.addRow(self.tr('Stride (every Nth)'), self._stride)
        layout.addWidget(sampleBox)

        projBox = QGroupBox(self.tr('Projection'))
        form = QFormLayout(projBox)
        self._inPlane = QCheckBox(self.tr('In-plane (tangential) component only'))
        self._inPlane.setObjectName('inPlane')
        self._inPlane.setChecked(P.getBool(props, 'vector.inPlane'))
        form.addRow(self._inPlane)
        self._planeNormal = QLineEdit(','.join(
            str(x) for x in P.getFloats(props, 'vector.planeNormal', (0, 0, 1))))
        self._planeNormal.setObjectName('planeNormal')
        form.addRow(self.tr('Plane normal'), self._planeNormal)
        layout.addWidget(projBox)

        colorBox = QGroupBox(self.tr('Color'))
        form = QFormLayout(colorBox)
        self._colorField = QLineEdit(P.getStr(props, 'vector.colorField', ''))
        self._colorField.setObjectName('colorField')
        self._colorField.setPlaceholderText(
            self.tr("empty = colormap field · 'fixed' = item color · or a field name"))
        form.addRow(self.tr('Color by'), self._colorField)
        layout.addWidget(colorBox)

        clampBox = QGroupBox(self.tr('Length clamp'))
        form = QFormLayout(clampBox)
        self._clampMin = QDoubleSpinBox(decimals=6, maximum=1e12)
        self._clampMin.setObjectName('clampMin')
        self._clampMin.setValue(P.getFloat(props, 'vector.clampMin', 0.0))
        self._clampMax = QDoubleSpinBox(decimals=6, maximum=1e12)
        self._clampMax.setObjectName('clampMax')
        self._clampMax.setValue(P.getFloat(props, 'vector.clampMax', 0.0))
        form.addRow(self.tr('Min'), self._clampMin)
        form.addRow(self.tr('Max (0 = off)'), self._clampMax)
        layout.addWidget(clampBox)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def applyToItem(self):
        props = self._item.properties
        props['vector.style'] = self._style.currentData()
        props['vector.sampling'] = self._sampling.currentData()
        props['vector.stride'] = str(self._stride.value())
        props['vector.inPlane'] = 'true' if self._inPlane.isChecked() else 'false'
        try:
            P.setFloats(props, 'vector.planeNormal',
                        [float(x) for x in self._planeNormal.text().split(',')])
        except ValueError:
            pass
        props['vector.colorField'] = self._colorField.text().strip()
        props['vector.clampMin'] = str(self._clampMin.value())
        props['vector.clampMax'] = str(self._clampMax.value())

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Display Filters panel (R3-T1/T2/T3/T5/T6): clip, threshold/iso-volume,
warp, and contour controls for one display item.

Writes DisplayItem.properties consumed by DisplayControl's scaffold
filter chain. A mini-histogram (numpy) previews the threshold range.
"""
import numpy as np

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QLineEdit,
                               QSpinBox, QVBoxLayout, QWidget)

from foamflow.base.graphic import props_xml as P


class MiniHistogram(QWidget):
    """Tiny bar histogram of a field array (R3-T6)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(48)
        self._counts = []

    def setValues(self, values, bins=32):
        if values is None or len(values) == 0:
            self._counts = []
        else:
            counts, _ = np.histogram(np.asarray(values), bins=bins)
            self._counts = counts.tolist()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#f4f4f4'))
        if not self._counts:
            return
        w = self.width() / len(self._counts)
        peak = max(self._counts) or 1
        painter.setBrush(QColor('#5588cc'))
        painter.setPen(Qt.PenStyle.NoPen)
        for i, c in enumerate(self._counts):
            h = (c / peak) * (self.height() - 4)
            painter.drawRect(int(i * w), int(self.height() - h), max(1, int(w) - 1), int(h))


def _vec(props, key, default):
    return QLineEdit(','.join(str(x) for x in P.getFloats(props, key, default)))


class FiltersPanel(QDialog):
    def __init__(self, parent, displayItem, fieldArray=None):
        """fieldArray: optional numpy array of the current color field for
        the histogram preview and threshold slider bounds."""
        super().__init__(parent)
        self.setWindowTitle(self.tr('Display Filters'))
        self._item = displayItem
        props = displayItem.properties

        layout = QVBoxLayout(self)

        # ---- Clip --------------------------------------------------------
        clipBox = QGroupBox(self.tr('Clip'))
        form = QFormLayout(clipBox)
        self._clipShape = QComboBox()
        self._clipShape.setObjectName('clipShape')
        for label, value in ((self.tr('Off'), ''), (self.tr('Plane'), 'plane'),
                             (self.tr('Box'), 'box'), (self.tr('Sphere'), 'sphere')):
            self._clipShape.addItem(label, value)
        self._clipShape.setCurrentIndex(max(0, self._clipShape.findData(
            P.getStr(props, 'clip.shape', ''))))
        form.addRow(self.tr('Shape'), self._clipShape)
        self._clipOrigin = _vec(props, 'clip.origin', (0, 0, 0))
        form.addRow(self.tr('Origin / Center'), self._clipOrigin)
        self._clipNormal = _vec(props, 'clip.normal', (0, 0, 1))
        form.addRow(self.tr('Normal'), self._clipNormal)
        self._clipBounds = QLineEdit(','.join(str(x) for x in P.getFloats(
            props, 'clip.bounds', (0, 1, 0, 1, 0, 1))))
        self._clipBounds.setObjectName('clipBounds')
        form.addRow(self.tr('Box bounds'), self._clipBounds)
        self._clipRadius = QDoubleSpinBox(decimals=6, maximum=1e9)
        self._clipRadius.setObjectName('clipRadius')
        self._clipRadius.setValue(P.getFloat(props, 'clip.radius', 0.1))
        form.addRow(self.tr('Sphere radius'), self._clipRadius)
        self._clipInvert = QCheckBox(self.tr('Invert'))
        self._clipInvert.setObjectName('clipInvert')
        self._clipInvert.setChecked(P.getBool(props, 'clip.invert'))
        form.addRow(self._clipInvert)
        self._clipCrinkle = QCheckBox(self.tr('Crinkle (whole cells)'))
        self._clipCrinkle.setObjectName('clipCrinkle')
        self._clipCrinkle.setChecked(P.getBool(props, 'clip.crinkle'))
        form.addRow(self._clipCrinkle)
        self._show3dWidget = QCheckBox(self.tr('Show 3D widget'))
        self._show3dWidget.setObjectName('show3dWidget')
        form.addRow(self._show3dWidget)
        layout.addWidget(clipBox)

        # ---- Threshold / iso-volume ---------------------------------------
        threshBox = QGroupBox(self.tr('Threshold / Iso-volume'))
        form = QFormLayout(threshBox)
        self._threshField = QLineEdit(P.getStr(props, 'thresh.field', ''))
        self._threshField.setObjectName('threshField')
        self._threshField.setPlaceholderText(self.tr('field name (empty = off)'))
        form.addRow(self.tr('Field'), self._threshField)
        lo = float(np.min(fieldArray)) if fieldArray is not None and len(fieldArray) else 0.0
        hi = float(np.max(fieldArray)) if fieldArray is not None and len(fieldArray) else 1.0
        self._threshMin = QDoubleSpinBox(decimals=6, minimum=-1e12, maximum=1e12)
        self._threshMin.setObjectName('threshMin')
        self._threshMin.setValue(P.getFloat(props, 'thresh.min', lo))
        self._threshMax = QDoubleSpinBox(decimals=6, minimum=-1e12, maximum=1e12)
        self._threshMax.setObjectName('threshMax')
        self._threshMax.setValue(P.getFloat(props, 'thresh.max', hi))
        form.addRow(self.tr('Min'), self._threshMin)
        form.addRow(self.tr('Max'), self._threshMax)
        self._hist = MiniHistogram()
        self._hist.setValues(fieldArray)
        form.addRow(self.tr('Distribution'), self._hist)
        layout.addWidget(threshBox)

        # ---- Warp ----------------------------------------------------------
        warpBox = QGroupBox(self.tr('Warp'))
        form = QFormLayout(warpBox)
        self._warpMode = QComboBox()
        self._warpMode.setObjectName('warpMode')
        for label, value in ((self.tr('Off'), ''),
                             (self.tr('By scalar (profile/elevation)'), 'scalar'),
                             (self.tr('By vector (deform)'), 'vector')):
            self._warpMode.addItem(label, value)
        self._warpMode.setCurrentIndex(max(0, self._warpMode.findData(
            P.getStr(props, 'warp.mode', ''))))
        form.addRow(self.tr('Mode'), self._warpMode)
        self._warpField = QLineEdit(P.getStr(props, 'warp.field', ''))
        self._warpField.setObjectName('warpField')
        self._warpField.setPlaceholderText(self.tr('empty = colormap field'))
        form.addRow(self.tr('Field'), self._warpField)
        self._warpFactor = QDoubleSpinBox(decimals=6, minimum=-1e9, maximum=1e9)
        self._warpFactor.setObjectName('warpFactor')
        self._warpFactor.setValue(P.getFloat(props, 'warp.factor', 1.0))
        form.addRow(self.tr('Scale factor'), self._warpFactor)
        layout.addWidget(warpBox)

        # ---- Contours --------------------------------------------------------
        contourBox = QGroupBox(self.tr('Contours'))
        form = QFormLayout(contourBox)
        self._contourMode = QComboBox()
        self._contourMode.setObjectName('contourMode')
        for label, value in ((self.tr('Smooth (legacy)'), ''),
                             (self.tr('Banded (filled)'), 'banded'),
                             (self.tr('Lines'), 'lines'),
                             (self.tr('Banded + lines'), 'both')):
            self._contourMode.addItem(label, value)
        self._contourMode.setCurrentIndex(max(0, self._contourMode.findData(
            P.getStr(props, 'contour.mode', ''))))
        form.addRow(self.tr('Mode'), self._contourMode)
        self._contourBands = QSpinBox(minimum=2, maximum=256)
        self._contourBands.setObjectName('contourBands')
        self._contourBands.setValue(P.getInt(props, 'contour.bands', 10))
        form.addRow(self.tr('Bands'), self._contourBands)
        self._contourLabels = QCheckBox(self.tr('Inline labels'))
        self._contourLabels.setObjectName('contourLabels')
        self._contourLabels.setChecked(P.getBool(props, 'contour.labels'))
        form.addRow(self._contourLabels)
        layout.addWidget(contourBox)

        # ---- Presentation / performance ---------------------------------
        styleBox = QGroupBox(self.tr('Presentation'))
        form = QFormLayout(styleBox)
        self._ambient = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=1.0)
        self._ambient.setObjectName('ambient')
        self._ambient.setValue(P.getFloat(props, 'light.ambient', 0.3))
        form.addRow(self.tr('Ambient'), self._ambient)
        self._diffuse = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=1.0)
        self._diffuse.setObjectName('diffuse')
        self._diffuse.setValue(P.getFloat(props, 'light.diffuse', 0.3))
        form.addRow(self.tr('Diffuse'), self._diffuse)
        self._edgeColor = QLineEdit(P.getStr(props, 'edge.color', '#808080'))
        self._edgeColor.setObjectName('edgeColor')
        form.addRow(self.tr('Edge color'), self._edgeColor)
        self._lodDisabled = QCheckBox(self.tr('Disable interaction LOD'))
        self._lodDisabled.setObjectName('lodDisabled')
        self._lodDisabled.setChecked(P.getBool(props, 'lod.disabled'))
        form.addRow(self._lodDisabled)
        self._processorColor = QCheckBox(self.tr('Color by processor'))
        self._processorColor.setObjectName('processorColor')
        self._processorColor.setChecked(P.getBool(props, 'color.processor'))
        form.addRow(self._processorColor)
        layout.addWidget(styleBox)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def applyToItem(self):
        props = self._item.properties
        props['clip.shape'] = self._clipShape.currentData()
        for key, edit in (('clip.origin', self._clipOrigin),
                          ('clip.normal', self._clipNormal),
                          ('clip.bounds', self._clipBounds)):
            try:
                P.setFloats(props, key, [float(x) for x in edit.text().split(',')])
            except ValueError:
                pass
        props['clip.radius'] = str(self._clipRadius.value())
        props['clip.invert'] = 'true' if self._clipInvert.isChecked() else 'false'
        props['clip.crinkle'] = 'true' if self._clipCrinkle.isChecked() else 'false'
        props['thresh.field'] = self._threshField.text().strip()
        props['thresh.min'] = str(self._threshMin.value())
        props['thresh.max'] = str(self._threshMax.value())
        props['warp.mode'] = self._warpMode.currentData()
        props['warp.field'] = self._warpField.text().strip()
        props['warp.factor'] = str(self._warpFactor.value())
        props['contour.mode'] = self._contourMode.currentData()
        props['contour.bands'] = str(self._contourBands.value())
        props['contour.labels'] = 'true' if self._contourLabels.isChecked() else 'false'
        props['light.ambient'] = str(self._ambient.value())
        props['light.diffuse'] = str(self._diffuse.value())
        props['edge.color'] = self._edgeColor.text().strip() or '#808080'
        props['lod.disabled'] = 'true' if self._lodDisabled.isChecked() else 'false'
        props['color.processor'] = 'true' if self._processorColor.isChecked() else 'false'

    def show3dWidget(self):
        return self._show3dWidget.isChecked()

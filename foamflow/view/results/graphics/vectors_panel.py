#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fluent-style Vectors panel (R3-T4 UI).

Edits DisplayItem.properties consumed by DisplayControl's vector pipeline:
    vector.style / sampling / stride / inPlane / planeNormal /
    vector.colorField / clampMin / clampMax /
    vector.tangential / box (GH R4V V-P11, V-P10)
"""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QLineEdit,
                               QSpinBox, QVBoxLayout)

from foamflow.base.graphic import props_xml as P
from foamflow.base.graphic import vector_options
from foamflow.view.results.graphics.filters_panel import (checkFloats, parseFloats,
                                                          warnInvalidInput)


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
        # GH RV V-P2: uniform by area is the default; a stored item keeps its mode
        for label, value in ((self.tr('Uniform (by area)'), 'uniform'),
                             (self.tr('Random'), 'random'), (self.tr('Stride'), 'stride'),
                             (self.tr('Grid in a box (volume)'), 'volume')):   # GH R4V V-P10
            self._sampling.addItem(label, value)
        self._sampling.setCurrentIndex(max(0, self._sampling.findData(
            vector_options.samplingMode(props))))
        form.addRow(self.tr('Mode'), self._sampling)
        self._stride = QSpinBox(minimum=1, maximum=100000)
        self._stride.setObjectName('stride')
        self._stride.setValue(P.getInt(props, 'vector.stride', 1))
        form.addRow(self.tr('Stride (every Nth)'), self._stride)
        # GH R4V V-P10: the box of the volume grid; empty = the model bounds
        self._volumeBox = QLineEdit(P.getStr(props, vector_options.BOX_KEY, ''))
        self._volumeBox.setObjectName('volumeBox')
        self._volumeBox.setPlaceholderText(self.tr('Model bounds'))
        self._volumeBox.setToolTip(self.tr('Min x, y, z, then max x, y, z'))
        form.addRow(self.tr('Box (min, max)'), self._volumeBox)
        from foamflow.view.widgets.xyz_boxes import LimitBoxes, replaceField
        replaceField(self._volumeBox, unit='m', make=LimitBoxes)
        self._volumeBox.setEnabled(self._sampling.currentData() == 'volume')
        self._sampling.currentIndexChanged.connect(
            lambda: self._volumeBox.setEnabled(self._sampling.currentData() == 'volume'))
        layout.addWidget(sampleBox)

        projBox = QGroupBox(self.tr('Projection'))
        form = QFormLayout(projBox)
        self._inPlane = QCheckBox(self.tr('In-plane (tangential) component only'))
        self._inPlane.setObjectName('inPlane')
        self._inPlane.setChecked(P.getBool(props, 'vector.inPlane'))
        form.addRow(self._inPlane)
        # GH R4V V-P11: along the surface, with its own normal at each point
        self._tangential = QCheckBox(self.tr('Tangential to the surface'))
        self._tangential.setObjectName('tangential')
        self._tangential.setToolTip(self.tr('Drop the part normal to the surface at each '
                                            'point. Works on curved surfaces and walls.'))
        self._tangential.setChecked(vector_options.isTangential(props))
        form.addRow(self._tangential)
        self._inPlane.toggled.connect(lambda on: on and self._tangential.setChecked(False))
        self._tangential.toggled.connect(lambda on: on and self._inPlane.setChecked(False))
        # GH RV V-P4: a plane surface without a typed normal shows its own normal
        self._planeNormal = QLineEdit(','.join(
            f'{x:g}' for x in vector_options.planeNormal(displayItem)))
        self._planeNormal.setObjectName('planeNormal')
        # FA-A59-2: the shown default (the plane's own normal, else +z) is not stored,
        # so a rotated plane surface keeps projecting on its own normal
        self._planeNormalShown = self._planeNormal.text()
        self._planeNormalStored = props.get('vector.planeNormal') not in (None, '')
        form.addRow(self.tr('Plane normal'), self._planeNormal)
        from foamflow.view.widgets.xyz_boxes import replaceField; replaceField(self._planeNormal, separator=',')  # noqa: E702
        layout.addWidget(projBox)

        def gate(*_):       # the consumer reads each control only in its own mode
            mode = self._sampling.currentData()
            self._stride.setEnabled(mode == 'stride')
            self._tangential.setEnabled(mode != 'volume')
            self._planeNormal.setEnabled(self._inPlane.isChecked())
        self._sampling.currentIndexChanged.connect(gate)
        self._inPlane.toggled.connect(gate)
        gate()

        colorBox = QGroupBox(self.tr('Colour'))
        form = QFormLayout(colorBox)
        self._colorField = QLineEdit(P.getStr(props, 'vector.colorField', ''))
        self._colorField.setObjectName('colorField')
        self._colorField.setPlaceholderText(
            self.tr("empty = vector field magnitude · 'fixed' = item color · or a field name"))
        form.addRow(self.tr('Colour by'), self._colorField)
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

    def inputProblems(self):
        """Every malformed numeric input, as display lines; empty when all valid (B-20)."""
        problems = []
        checkFloats(problems, self.tr('Plane normal'), self._planeNormal.text(), 3,
                    nonZero=True)
        if (self._sampling.currentData() == 'volume' and self._volumeBox.text().strip()
                and vector_options.parseBox(self._volumeBox.text()) is None):
            problems.append(self.tr('Box: six numbers, min x, y, z then max x, y, z, '
                                    'each min not above its max'))
        if 0 < self._clampMax.value() < self._clampMin.value():
            problems.append(self.tr('Length clamp: Min is greater than Max'))
        return problems

    def accept(self):
        problems = self.inputProblems()
        if problems:
            warnInvalidInput(self, self.tr('Vectors'), problems)
            return
        super().accept()

    def applyToItem(self):
        """Write the panel into the item. Raises ValueError on malformed input
        rather than keeping a stale value silently (accept() refuses it first)."""
        problems = self.inputProblems()
        if problems:
            raise ValueError('; '.join(problems))
        props = self._item.properties
        props['vector.style'] = self._style.currentData()
        props['vector.sampling'] = self._sampling.currentData()
        props['vector.stride'] = str(self._stride.value())
        props['vector.inPlane'] = 'true' if self._inPlane.isChecked() else 'false'
        # GH R4V: new keys are written only once used, so an older item saves as before
        if self._tangential.isChecked() or vector_options.TANGENTIAL_KEY in props:
            props[vector_options.TANGENTIAL_KEY] = 'true' if self._tangential.isChecked() else 'false'
        box = vector_options.parseBox(self._volumeBox.text())
        if box is not None:
            P.setFloats(props, vector_options.BOX_KEY, box)
        elif vector_options.BOX_KEY in props:
            props[vector_options.BOX_KEY] = ''
        if self._planeNormalStored or self._planeNormal.text() != self._planeNormalShown:
            P.setFloats(props, 'vector.planeNormal',
                        parseFloats(self._planeNormal.text(), 3, nonZero=True))
        elif 'vector.planeNormal' in props:
            props['vector.planeNormal'] = ''
        props['vector.colorField'] = self._colorField.text().strip()
        props['vector.clampMin'] = str(self._clampMin.value())
        props['vector.clampMax'] = str(self._clampMax.value())


# ==== GW.6 lane E tail block (results/24, widget decision 2026-12-07) ================================
# Appended so the register-cited line above does not move.  Three boxes: Glyph (Glyph, Colour by with a
# visible syntax hint, Length clamp Min / Max), Sampling (Stride / Box only for their mode) and
# Projection (Plane normal right under In-plane, only when ticked).  Visibility only: every field keeps
# its value and is written by applyToItem as before.
def _gw6Regroup(self):
    from PySide6.QtWidgets import QGroupBox
    from foamflow.view.results.disclosure import hideWhenDisabled
    from foamflow.view.results.graphics import panel_layout as L
    boxes = {b.title(): b for b in self.findChildren(QGroupBox)}
    glyph = boxes[self.tr('Style')]
    glyph.setTitle(self.tr('Glyph'))
    glyph.setObjectName('vectorsGlyphGroup')
    form = glyph.layout()
    L.moveRow(form, self.tr('Colour by'), self._colorField)
    self._colorField.setPlaceholderText(self.tr('empty = vector field magnitude'))
    form.addRow('', L.caption(self.tr("empty = vector field magnitude; 'fixed' = item colour; "
                                      "or a field name"), 'colorFieldHint', glyph))
    L.moveRow(form, self.tr('Length clamp Min'), self._clampMin)
    L.moveRow(form, self.tr('Max (0 = off)'), self._clampMax)
    for title in (self.tr('Colour'), self.tr('Length clamp')):
        boxes[title].hide()
    projection = boxes[self.tr('Projection')].layout()
    projection.removeWidget(self._tangential)
    projection.addRow(self._tangential)
    projection.addRow(L.caption(self.tr('The two ticks exclude each other; Tangential is not available '
                                        'for the volume grid.'), 'projectionNote'))
    hideWhenDisabled(self._stride)
    hideWhenDisabled(self._volumeBox)
    hideWhenDisabled(self._planeNormal)


from foamflow.view.results.graphics.panel_layout import wrapInit as _gw6WrapInit  # noqa: E402
_gw6WrapInit(VectorsPanel, _gw6Regroup)
# ==== end of the GW.6 lane E tail block ==============================================================

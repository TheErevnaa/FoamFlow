#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Display Filters panel (R3-T1/T2/T3/T5/T6): clip, threshold/iso-volume,
warp, and contour controls for one display item.

Writes DisplayItem.properties consumed by DisplayControl's scaffold
filter chain. A mini-histogram (numpy) previews the threshold range.
"""
import math

import numpy as np

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLineEdit,
                               QMessageBox, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from foamflow.base.graphic import props_xml as P


from foamflow.view.theming.status_colors import token  # noqa: E402


class MiniHistogram(QWidget):
    """Tiny bar histogram of a field array (R3-T6)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(48)
        self._counts = []
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(lambda *_: self.update())   # UI-D-003

    def setValues(self, values, bins=32):
        if values is None or len(values) == 0:
            self._counts = []
        else:
            counts, _ = np.histogram(np.asarray(values), bins=bins)
            self._counts = counts.tolist()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(token('bg.input')))
        if not self._counts:
            return
        w = self.width() / len(self._counts)
        peak = max(self._counts) or 1
        painter.setBrush(QColor(token('accent')))
        painter.setPen(Qt.PenStyle.NoPen)
        for i, c in enumerate(self._counts):
            h = (c / peak) * (self.height() - 4)
            painter.drawRect(int(i * w), int(self.height() - h), max(1, int(w) - 1), int(h))


def _pair(first, caption, second, name):
    """Two short fields on one form row: ``first  caption second`` (GW.6)."""
    from PySide6.QtWidgets import QLabel
    holder = QWidget()
    holder.setObjectName(name)
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(first, 1)
    label = QLabel(caption, holder)
    label.setObjectName(f'{name}Caption')
    row.addWidget(label)
    row.addWidget(second, 1)
    return holder


def _vec(props, key, default):
    return QLineEdit(','.join(str(x) for x in P.getFloats(props, key, default)))


# Wave 4 GFX S-MOVE: the parsers live in the Qt-free validation module.
from foamflow.base.graphic.validation import checkFloats, parseFloats  # noqa: E402,F401


def warnInvalidInput(parent, title, problems):
    """Say which inputs were refused; the dialog stays open and nothing is written."""
    QMessageBox.warning(parent, title,
                        parent.tr('These values are not valid and were not applied:')
                        + '\n\n' + '\n'.join(problems))


class FiltersPanel(QDialog):
    def __init__(self, parent, displayItem, fieldArray=None, fieldLookup=None):
        """fieldArray: optional numpy array of the current color field for
        the histogram preview and threshold slider bounds."""
        super().__init__(parent)
        self.setWindowTitle(self.tr('Display Filters'))
        self._item = displayItem
        props = displayItem.properties

        # UI-E-003: the groups below sit in one scroll area, so the dialog is
        # as tall as the screen allows and never wider than its widest row.
        # GW.6 (results/23, owner-approved widget decision 2026-12-07): four
        # tabs replace the 1,900 px stack; each filter shows its rows only when
        # it is on; the performance options sit in a closed Advanced section.
        outer = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setObjectName('filtersScroll')
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName('filtersBody')
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        bodyLayout = QVBoxLayout(body)
        bodyLayout.setContentsMargins(0, 0, 0, 0)
        self._tabs = QTabWidget(body)
        self._tabs.setObjectName('filtersTabs')
        bodyLayout.addWidget(self._tabs)
        self.resize(460, 560)

        def tab(title, name):
            page = QWidget()
            page.setObjectName(name)
            pageLayout = QVBoxLayout(page)
            self._tabs.addTab(page, title)
            return pageLayout

        clipTab = tab(self.tr('Clip && Threshold'), 'filtersTabClip')
        warpTab = tab(self.tr('Warp && Contours'), 'filtersTabWarp')
        lightTab = tab(self.tr('Lighting'), 'filtersTabLighting')
        edgesTab = tab(self.tr('Edges && LIC'), 'filtersTabEdges')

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
        form.addRow(self.tr('Origin'), self._clipOrigin)
        self._clipNormal = _vec(props, 'clip.normal', (0, 0, 1))
        form.addRow(self.tr('Normal'), self._clipNormal)
        self._clipBounds = QLineEdit(','.join(str(x) for x in P.getFloats(
            props, 'clip.bounds', (0, 1, 0, 1, 0, 1))))
        self._clipBounds.setObjectName('clipBounds')
        self._clipBounds.setPlaceholderText('xmin, xmax, ymin, ymax, zmin, zmax')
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
        self._show3dWidget.setChecked(P.getBool(props, 'clip.widget'))
        form.addRow(self._show3dWidget)
        self._clipForm = form
        clipTab.addWidget(clipBox)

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
        self._threshRange = _pair(self._threshMin, self.tr('Max'), self._threshMax, 'threshRange')
        form.addRow(self.tr('Min'), self._threshRange)
        self._hist = MiniHistogram()
        self._hist.setValues(fieldArray)
        form.addRow(self.tr('Distribution'), self._hist)
        self._wireHistogramRefresh(fieldLookup)
        clipTab.addWidget(threshBox)
        clipTab.addStretch(1)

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
        self._warpField.setPlaceholderText(self.tr('empty = colour-map field'))
        form.addRow(self.tr('Field'), self._warpField)
        self._warpFactor = QDoubleSpinBox(decimals=6, minimum=-1e9, maximum=1e9)
        self._warpFactor.setObjectName('warpFactor')
        self._warpFactor.setValue(P.getFloat(props, 'warp.factor', 1.0))
        form.addRow(self.tr('Scale factor'), self._warpFactor)
        warpTab.addWidget(warpBox)

        # ---- Contours --------------------------------------------------------
        contourBox = QGroupBox(self.tr('Contours'))
        form = QFormLayout(contourBox)
        self._contourMode = QComboBox()
        self._contourMode.setObjectName('contourMode')
        for label, value in ((self.tr('Smooth'), ''),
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
        warpTab.addWidget(contourBox)
        warpTab.addStretch(1)

        # ---- Lighting (was Presentation) ---------------------------------
        styleBox = QGroupBox(self.tr('Lighting'))
        styleBox.setObjectName('filtersLightingGroup')
        form = QFormLayout(styleBox)
        self._ambient = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=1.0)
        self._ambient.setObjectName('ambient')
        from foamflow.view.results.graphics.display_control import defaultLight
        _amb, _dif = defaultLight(not getattr(displayItem, 'solidColor', False))
        self._ambient.setValue(P.getFloat(props, 'light.ambient', _amb))
        self._diffuse = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=1.0)
        self._diffuse.setObjectName('diffuse')
        self._diffuse.setSingleStep(0.05)
        self._diffuse.setValue(P.getFloat(props, 'light.diffuse', _dif))
        self._styleForm = form
        # UI-E-003: the shared swatch + validated hex box, not a bare text box.
        # The swatch keeps the bare name 'edgeColor' (the harvesters key on it).
        from foamflow.view.results.workspace.graphic_editor_forms import ColorButton
        self._edgeColor = ColorButton('edgeColor', QColor(
            P.getStr(props, 'edge.color', '#808080') or '#808080'), self)
        self._edgeColor.setObjectName('edgeColor')
        self._edgeColorHex = self._edgeColor.hexField()
        meshBox = QGroupBox(self.tr('Mesh edges && points'))
        meshBox.setObjectName('filtersMeshEdgesGroup')
        meshForm = QFormLayout(meshBox)
        edgeRow = QHBoxLayout()
        edgeRow.addWidget(self._edgeColor)
        edgeRow.addWidget(self._edgeColorHex, 1)
        meshForm.addRow(self.tr('Mesh edge colour'), edgeRow)
        self._meshForm = meshForm
        lightTab.addWidget(styleBox)
        lightTab.addWidget(meshBox)

        # ---- Performance / colouring: closed Advanced section --------------
        perfBox = QGroupBox(self.tr('Performance and colouring'))
        perfBox.setObjectName('filtersPerformanceGroup')
        pform = QFormLayout(perfBox)
        self._lodDisabled = QCheckBox(self.tr('Disable interaction LOD'))
        self._lodDisabled.setObjectName('lodDisabled')
        self._lodDisabled.setChecked(P.getBool(props, 'lod.disabled'))
        pform.addRow(self._lodDisabled)
        self._processorColor = QCheckBox(self.tr('Colour by processor'), perfBox)
        self._processorColor.setObjectName('processorColor')
        self._processorColor.setChecked(P.getBool(props, 'color.processor'))
        from foamflow.view.results.graphics.display_control import hasProcessorArray
        if hasProcessorArray(getattr(displayItem, 'dataSet', None)):   # no array -> no dead box
            pform.addRow(self._processorColor)
        else:
            self._processorColor.hide()
        self._buildRenderingGroups(edgesTab, props, form)   # P4 gfxa
        from foamflow.view.widgets.collapsible_group import CollapsibleGroup
        self._advanced = CollapsibleGroup(self.tr('Advanced'), 'filtersAdvanced', self)
        self._advanced.setBodyWidget(perfBox)
        # a closed Advanced section opens by itself when it holds a non-default value
        self._advanced.setCollapsed(not (self._lodDisabled.isChecked()
                                         or (self._processorColor.isChecked()
                                             and not self._processorColor.isHidden())))
        lightTab.addWidget(self._advanced)
        lightTab.addStretch(1)
        edgesTab.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        from foamflow.view.results.workspace.section_cap import installCapControls
        installCapControls(self)   # P4 VIEW-16: cap the cut face of a plane clip
        from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos
        fitFormsAndCombos(body)    # a long row wraps its field under its label; combos shrink
        self._wireDisclosure()

    # GW.6 (results/23): a filter's rows show only when it is on.  Visibility
    # only: every hidden field keeps its value and is written as before.
    def _wireDisclosure(self):
        for signal in (self._clipShape.currentIndexChanged, self._clipCap.toggled,
                       self._threshField.textChanged, self._warpMode.currentIndexChanged,
                       self._featureEdges.toggled, self._normalGlyphs.toggled, self._licOn.toggled):
            signal.connect(self._updateDisclosure)
        from foamflow.view.widgets.xyz_boxes import LimitBoxes, replaceField
        replaceField(self._clipOrigin, unit='m', separator=','); replaceField(self._clipNormal, separator=',')  # noqa: E702
        replaceField(self._clipBounds, unit='m', separator=',', make=LimitBoxes, paired=True)
        self._updateDisclosure()

    def _updateDisclosure(self, *_):
        from foamflow.view.results.disclosure import setRowVisible
        shape = self._clipShape.currentData() or ''
        originLabel = self._clipForm.labelForField(self._clipOrigin.parentWidget())
        if originLabel is not None:
            originLabel.setText(self.tr('Center') if shape == 'sphere' else self.tr('Origin'))
        for widget, shown in ((self._clipOrigin, shape in ('plane', 'sphere')),
                              (self._clipNormal, shape == 'plane'),
                              (self._clipBounds, shape == 'box'),
                              (self._clipRadius, shape == 'sphere'),
                              (self._clipInvert, bool(shape)),
                              (self._clipCrinkle, bool(shape)),
                              (self._show3dWidget, bool(shape)),
                              (self._clipCap, shape == 'plane'),
                              (self._clipCapColour, shape == 'plane' and self._clipCap.isChecked()),
                              (self._threshRange, bool(self._threshField.text().strip())),
                              (self._hist, bool(self._threshField.text().strip())),
                              (self._warpField, bool(self._warpMode.currentData())),
                              (self._warpFactor, bool(self._warpMode.currentData())),
                              (self._featureAngle, self._featureEdges.isChecked()),
                              (self._featureColor, self._featureEdges.isChecked()),
                              (self._featureWidth, self._featureEdges.isChecked()),
                              (self._normalScale, self._normalGlyphs.isChecked()),
                              (self._normalMax, self._normalGlyphs.isChecked()),
                              (self._licField, self._licOn.isChecked()),
                              (self._licStepRow, self._licOn.isChecked()),
                              (self._licContrast, self._licOn.isChecked()),
                              (self._licEnhanced, self._licOn.isChecked()),
                              (self._licIntensity, self._licOn.isChecked())):
            setRowVisible(widget, shown)

    def inputProblems(self):
        """Every malformed numeric input, as display lines; empty when all valid."""
        problems = []
        checkFloats(problems, self.tr('Clip origin / center'), self._clipOrigin.text(), 3)
        checkFloats(problems, self.tr('Clip normal'), self._clipNormal.text(), 3,
                    nonZero=True)
        bounds = checkFloats(problems, self.tr('Box bounds'), self._clipBounds.text(), 6)
        if bounds is not None and any(bounds[i] > bounds[i + 1] for i in (0, 2, 4)):
            problems.append(self.tr('Box bounds: each min must not exceed its max '
                                    '(xmin,xmax,ymin,ymax,zmin,zmax)'))
        if (self._threshField.text().strip()
                and self._threshMin.value() > self._threshMax.value()):
            problems.append(self.tr('Threshold: Min is greater than Max'))
        problems += self._renderingProblems()
        return problems

    def accept(self):
        problems = self.inputProblems()
        if problems:
            warnInvalidInput(self, self.tr('Display Filters'), problems)
            return
        super().accept()

    def applyToItem(self):
        """Write the panel into the item. Raises ValueError on malformed input
        rather than keeping a stale value silently (accept() refuses it first)."""
        problems = self.inputProblems()
        if problems:
            raise ValueError('; '.join(problems))
        props = self._item.properties
        props['clip.shape'] = self._clipShape.currentData()
        P.setFloats(props, 'clip.origin', parseFloats(self._clipOrigin.text(), 3))
        P.setFloats(props, 'clip.normal', parseFloats(self._clipNormal.text(), 3))
        P.setFloats(props, 'clip.bounds', parseFloats(self._clipBounds.text(), 6))
        props['clip.widget'] = 'true' if self._show3dWidget.isChecked() else 'false'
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
        props['edge.color'] = self._edgeColor.color().name()
        props['lod.disabled'] = 'true' if self._lodDisabled.isChecked() else 'false'
        props['color.processor'] = 'true' if self._processorColor.isChecked() else 'false'
        from foamflow.view.results.workspace.section_cap import writeCapProps
        writeCapProps(self, props)   # P4 VIEW-16
        self._applyRendering(props)

    def show3dWidget(self):
        return self._show3dWidget.isChecked()

    # W2-H item 8: the histogram follows edits of the threshold field.
    # fieldLookup(name) -> array or None; an empty name means the colour field.
    def _wireHistogramRefresh(self, fieldLookup):
        self._fieldLookup = fieldLookup
        self._histField = self._threshField.text().strip()
        if fieldLookup is not None:
            self._threshField.editingFinished.connect(self._refreshHistogram)

    def _refreshHistogram(self):
        name = self._threshField.text().strip()
        if self._fieldLookup is None or name == self._histField:
            return
        self._histField = name
        try:
            values = self._fieldLookup(name)
        except Exception:
            values = None
        self._hist.setValues(values)
        # GFX-FU-030: Min/Max follow the newly selected field's range too.
        if values is not None and len(values):
            self._threshMin.setValue(float(np.min(values)))
            self._threshMax.setValue(float(np.max(values)))

    # ------------------------------------------------------------------ #
    # P4 gfxa: shading / specular (GFX-31), point size (GFX-17), feature
    # edges (GFX-18), curvature + normals (GFX-38), surface LIC (GFX-23).
    # Keys and defaults: foamflow.base.render.representation.
    # ------------------------------------------------------------------ #
    def _buildRenderingGroups(self, layout, props, styleForm):
        from foamflow.base.render import representation as R
        from foamflow.view.results.workspace.graphic_editor_forms import ColorButton
        D = R.DEFAULTS

        def colour(name, key):
            w = ColorButton(name, QColor(P.getStr(props, key, D[key]) or D[key]), self)
            w.setObjectName(name)
            return w

        def dspin(name, lo, hi, key, decimals=2, step=None):
            w = QDoubleSpinBox(decimals=decimals, minimum=lo, maximum=hi)
            w.setObjectName(name)
            if step is not None:
                w.setSingleStep(step)
            w.setValue(P.getFloat(props, key, D[key]))
            return w

        def ispin(name, lo, hi, key):
            w = QSpinBox(minimum=lo, maximum=hi)
            w.setObjectName(name)
            w.setValue(P.getInt(props, key, D[key]))
            return w

        def choice(name, items, key):
            w = QComboBox()
            w.setObjectName(name)
            for label, value in items:
                w.addItem(label, value)
            w.setCurrentIndex(max(0, w.findData(P.getStr(props, key, items[0][1]))))
            return w

        def check(name, text, key, default=False):
            w = QCheckBox(text)
            w.setObjectName(name)
            w.setChecked(P.getBool(props, key, default))
            return w

        # Lighting: Shading first, then the short pairs on one row each
        # (GW.6 results/23); point size goes to "Mesh edges & points".
        self._shading = choice('shading', ((self.tr('Default'), ''), (self.tr('Flat'), 'flat'),
                                           (self.tr('Smooth (Gouraud)'), 'smooth'),
                                           (self.tr('Phong'), 'phong')), R.SHADING)
        styleForm.addRow(self.tr('Shading'), self._shading)
        styleForm.addRow(self.tr('Ambient'), _pair(self._ambient, self.tr('Diffuse'), self._diffuse,
                                                   'ambientDiffuse'))
        self._specular = dspin('specular', 0.0, 1.0, R.SPECULAR, step=0.05)
        self._specularPower = dspin('specularPower', 1.0, 128.0, R.SPECULAR_POWER, decimals=1)
        styleForm.addRow(self.tr('Specular'), _pair(self._specular, self.tr('power'), self._specularPower,
                                                    'specularPair'))
        self._specularColor = colour('specularColor', R.SPECULAR_COLOR)
        styleForm.addRow(self.tr('Specular colour'), self._specularColor)
        self._pointSize = dspin('pointSize', 1.0, 50.0, R.POINT_SIZE, decimals=1)
        self._meshForm.addRow(self.tr('Point size'), self._pointSize)

        # Feature edges
        box = QGroupBox(self.tr('Feature edges'))
        box.setObjectName('filtersFeatureEdgesGroup')
        form = QFormLayout(box)
        self._featureEdges = check('featureEdges', self.tr('Show feature edges'), R.FE_ON)
        form.addRow(self._featureEdges)
        self._featureAngle = dspin('featureAngle', 0.0, 180.0, R.FE_ANGLE, decimals=1)
        self._featureAngle.setSuffix(' deg')
        form.addRow(self.tr('Feature angle'), self._featureAngle)
        self._featureColor = colour('featureColor', R.FE_COLOR)
        form.addRow(self.tr('Feature edge colour'), self._featureColor)
        self._featureWidth = dspin('featureWidth', 0.5, 10.0, R.FE_WIDTH, decimals=1)
        form.addRow(self.tr('Line width'), self._featureWidth)
        layout.addWidget(box)

        # Curvature & normals
        box = QGroupBox(self.tr('Curvature && normals'))
        box.setObjectName('filtersCurvatureNormalsGroup')
        form = QFormLayout(box)
        self._curvature = choice('curvature', ((self.tr('Off'), ''), (self.tr('Gaussian'), 'gaussian'),
                                               (self.tr('Mean'), 'mean'),
                                               (self.tr('Maximum'), 'maximum'),
                                               (self.tr('Minimum'), 'minimum')), R.CURVATURE)
        form.addRow(self.tr('Colour by curvature'), self._curvature)
        self._normalGlyphs = check('normalGlyphs', self.tr('Show surface normals'), R.NORMALS_ON)
        form.addRow(self._normalGlyphs)
        self._normalScale = dspin('normalScale', 0.001, 1.0, R.NORMALS_SCALE, decimals=3,
                                  step=0.01)
        form.addRow(self.tr('Normal length (of diagonal)'), self._normalScale)
        self._normalMax = ispin('normalMax', 1, 1_000_000, R.NORMALS_MAX)
        form.addRow(self.tr('Max normals'), self._normalMax)
        layout.addWidget(box)

        # Surface LIC
        box = QGroupBox(self.tr('Surface LIC'))
        form = QFormLayout(box)
        self._licOn = check('licOn', self.tr('Line integral convolution'), R.LIC_ON)
        form.addRow(self._licOn)
        self._licField = QLineEdit(P.getStr(props, R.LIC_FIELD, ''))
        self._licField.setObjectName('licField')
        self._licField.setPlaceholderText(self.tr('vector field (empty = U)'))
        form.addRow(self.tr('Vector field'), self._licField)
        self._licSteps = ispin('licSteps', 1, 500, R.LIC_STEPS)
        self._licStepSize = dspin('licStepSize', 0.01, 10.0, R.LIC_STEP_SIZE, step=0.05)
        self._licStepRow = _pair(self._licSteps, self.tr('Step size'), self._licStepSize, 'licStepRow')
        form.addRow(self.tr('Steps'), self._licStepRow)
        self._licContrast = choice('licContrast', ((self.tr('Off'), 'off'), (self.tr('LIC'), 'lic'),
                                                   (self.tr('Colour'), 'color'),
                                                   (self.tr('LIC and colour'), 'both')),
                                   R.LIC_CONTRAST)
        form.addRow(self.tr('Enhance contrast'), self._licContrast)
        self._licEnhanced = check('licEnhanced', self.tr('Enhanced LIC (two passes)'),
                                  R.LIC_ENHANCED, True)
        form.addRow(self._licEnhanced)
        self._licIntensity = dspin('licIntensity', 0.0, 1.0, R.LIC_INTENSITY, step=0.05)
        form.addRow(self.tr('LIC intensity'), self._licIntensity)
        layout.addWidget(box)

    def _renderingProblems(self):
        return []   # every rendering control is bounded (spin boxes, combos, swatches)

    def _applyRendering(self, props):
        from foamflow.base.render import representation as R
        D, put = R.DEFAULTS, R.setNonDefault
        put(props, R.SHADING, self._shading.currentData(), '')
        put(props, R.SPECULAR, self._specular.value(), D[R.SPECULAR])
        put(props, R.SPECULAR_POWER, self._specularPower.value(), D[R.SPECULAR_POWER])
        put(props, R.SPECULAR_COLOR, self._specularColor.color().name(), D[R.SPECULAR_COLOR])
        put(props, R.POINT_SIZE, self._pointSize.value(), D[R.POINT_SIZE])
        put(props, R.FE_ON, self._featureEdges.isChecked(), False)
        put(props, R.FE_ANGLE, self._featureAngle.value(), D[R.FE_ANGLE])
        put(props, R.FE_COLOR, self._featureColor.color().name(), D[R.FE_COLOR])
        put(props, R.FE_WIDTH, self._featureWidth.value(), D[R.FE_WIDTH])
        put(props, R.CURVATURE, self._curvature.currentData(), '')
        put(props, R.NORMALS_ON, self._normalGlyphs.isChecked(), False)
        put(props, R.NORMALS_SCALE, self._normalScale.value(), D[R.NORMALS_SCALE])
        put(props, R.NORMALS_MAX, self._normalMax.value(), D[R.NORMALS_MAX])
        put(props, R.LIC_ON, self._licOn.isChecked(), False)
        put(props, R.LIC_FIELD, self._licField.text().strip(), '')
        put(props, R.LIC_STEPS, self._licSteps.value(), D[R.LIC_STEPS])
        put(props, R.LIC_STEP_SIZE, self._licStepSize.value(), D[R.LIC_STEP_SIZE])
        put(props, R.LIC_CONTRAST, self._licContrast.currentData(), D[R.LIC_CONTRAST])
        put(props, R.LIC_ENHANCED, self._licEnhanced.isChecked(), True)
        put(props, R.LIC_INTENSITY, self._licIntensity.value(), D[R.LIC_INTENSITY])

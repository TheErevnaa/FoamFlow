#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QColor, QDoubleValidator, QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLineEdit,
                               QMessageBox, QPushButton, QDoubleSpinBox, QSpinBox)
import qasync

from foamflow.base.constants import FieldType
from foamflow.base.field import VECTOR_COMPONENT_TEXTS
from foamflow.base.graphic.color_scheme import ColorbarWidget, ColormapScheme
from foamflow.base.graphic.graphic import Graphic
from foamflow.base.graphic import props_xml as P
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from foamflow.base.graphic.color_scheme import colormapName
from .colormap_scheme_dialog import ColormapSchemeDialog
from .colormap_dialog_ui import Ui_ColormapDialog


class ColormapDialog(ResizableDialog, DialogManagerMixin):
    def __init__(self, parent, graphic: Graphic):
        super().__init__(parent)
        self._ui = Ui_ColormapDialog()
        self._ui.setupUi(self)

        self._graphic = graphic

        self._dialog = None
        self._colorbarWidget = None

        self._colorbarLayout = QHBoxLayout(self._ui.presetColorBar)
        self._colorbarLayout.setContentsMargins(0, 0, 0, 0)

        self._ui.fieldDisplayName.setText(graphic.fieldDisplayName)
        self._ui.fieldDisplayName.setValidator(QRegularExpressionValidator(QRegularExpression(r'(^\p{L}$)|(^\p{L}[\p{L}\p{N}\p{Z}_\(\)]*[\p{L}\p{N}_\)]$)')))

        self._ui.numberOfLevels.setText(str(graphic.numberOfLevels))
        self._ui.numberOfLevels.setValidator(QIntValidator(1, 256))

        self._ui.useNodeValues.setChecked(graphic.useNodeValues)

        self._ui.relevantScaffoldsOnly.setChecked(graphic.relevantScaffoldsOnly)

        fieldName = graphic.field.text

        if graphic.field.type == FieldType.VECTOR:
            fieldName += '  ( ' + VECTOR_COMPONENT_TEXTS[graphic.fieldComponent] + ' )'

        self._ui.colorBy.setText(fieldName)

        self._ui.rangeMin.setText(f'{graphic.rangeMin:g}')
        self._ui.rangeMax.setText(f'{graphic.rangeMax:g}')

        self._ui.useCustomRange.setChecked(graphic.useCustomRange)
        self._updateCustomRangeGroupVisibility(graphic.useCustomRange)

        self._ui.customRangeMin.setText(graphic.customRangeMin)
        self._ui.customRangeMin.setValidator(QDoubleValidator())

        self._ui.customRangeMax.setText(graphic.customRangeMax)
        self._ui.customRangeMax.setValidator(QDoubleValidator())

        self._ui.clipToRange.setChecked(graphic.clipToRange)

        self._setPresetColorScheme(graphic.colorScheme)
        self._presetColorScheme = graphic.colorScheme

        if graphic.useCustomColorScheme:
            self._ui.useCustomColorScheme.setChecked(True)
        else:
            self._ui.usePresetColorScheme.setChecked(True)

        self._useCustomColorSchemeToggled(graphic.useCustomColorScheme)

        sheet = self._getCustomColorButtonStyleSheet(graphic.customMinColor)
        self._ui.customMinColor.setStyleSheet(sheet)
        self._customMinColor = graphic.customMinColor

        sheet = self._getCustomColorButtonStyleSheet(graphic.customMaxColor)
        self._ui.customMaxColor.setStyleSheet(sheet)
        self._customMaxColor = graphic.customMaxColor

        self._updateCustomColorBar()
        self._setupAdvancedOptions()

        self._connectSignalsSlots()

    def _setupAdvancedOptions(self):
        props = self._graphic.renderOptions
        box = QGroupBox(self.tr('Advanced legend options'))
        form = QFormLayout(box)
        self._quickPreset = QComboBox()
        self._quickPreset.setObjectName('quickPreset')
        self._quickPreset.addItem(self.tr('Rainbow'), ColormapScheme.BlueToRedRainbow)
        self._quickPreset.addItem(self.tr('Viridis'), ColormapScheme.Viridis)
        self._quickPreset.addItem(self.tr('CoolWarm'), ColormapScheme.CoolToWarm)
        self._quickPreset.addItem(self.tr('Blue-Red'), ColormapScheme.BlueToRedRainbow)
        self._quickPreset.addItem(self.tr('Gray'), ColormapScheme.Gray)
        self._quickPreset.setCurrentIndex(max(0, self._quickPreset.findData(
            self._graphic.colorScheme)))
        self._quickPreset.currentIndexChanged.connect(
            lambda: self._setPresetColorScheme(self._quickPreset.currentData()))
        form.addRow(self.tr('Preset'), self._quickPreset)
        self._logScale = QCheckBox(self.tr('Log scale'))
        self._logScale.setObjectName('logScale')
        self._logScale.setChecked(P.getBool(props, 'colormap.log'))
        form.addRow(self._logScale)
        self._banded = QCheckBox(self.tr('Banded colors'))
        self._banded.setObjectName('banded')
        self._banded.setChecked(P.getBool(props, 'colormap.banded'))
        form.addRow(self._banded)
        self._labelCount = QSpinBox(minimum=2, maximum=64)
        self._labelCount.setObjectName('labelCount')
        self._labelCount.setValue(P.getInt(props, 'colormap.labels', 5))
        form.addRow(self.tr('Label count'), self._labelCount)
        self._labelFormat = QLineEdit(P.getStr(props, 'colormap.format', '%-#6.5g'))
        self._labelFormat.setObjectName('labelFormat')
        form.addRow(self.tr('Label format'), self._labelFormat)
        self._title = QLineEdit(P.getStr(props, 'colormap.title',
                                         self._graphic.fieldDisplayName))
        self._title.setObjectName('title')
        form.addRow(self.tr('Title'), self._title)
        self._orientation = QComboBox()
        self._orientation.setObjectName('orientation')
        self._orientation.addItem(self.tr('Horizontal'), 'horizontal')
        self._orientation.addItem(self.tr('Vertical'), 'vertical')
        self._orientation.setCurrentIndex(max(0, self._orientation.findData(
            P.getStr(props, 'colormap.orientation', 'horizontal'))))
        form.addRow(self.tr('Orientation'), self._orientation)
        self._legendX = QDoubleSpinBox(decimals=3, minimum=0.0, maximum=1.0,
                                       singleStep=0.01)
        self._legendX.setObjectName('legendX')
        self._legendY = QDoubleSpinBox(decimals=3, minimum=0.0, maximum=1.0,
                                       singleStep=0.01)
        self._legendY.setObjectName('legendY')
        self._legendW = QDoubleSpinBox(decimals=3, minimum=0.01, maximum=1.0,
                                       singleStep=0.01)
        self._legendW.setObjectName('legendW')
        self._legendH = QDoubleSpinBox(decimals=3, minimum=0.01, maximum=1.0,
                                       singleStep=0.01)
        self._legendH.setObjectName('legendH')
        orientation = P.getStr(props, 'colormap.orientation', 'horizontal')
        defaults = (0.88, 0.15, 0.08, 0.7) if orientation == 'vertical' \
            else (0.35, 0.03, 0.3, 0.1)
        for widget, key, default in (
                (self._legendX, 'colormap.x', defaults[0]),
                (self._legendY, 'colormap.y', defaults[1]),
                (self._legendW, 'colormap.w', defaults[2]),
                (self._legendH, 'colormap.h', defaults[3])):
            widget.setValue(P.getFloat(props, key, default))
        form.addRow(self.tr('Position X'), self._legendX)
        form.addRow(self.tr('Position Y'), self._legendY)
        form.addRow(self.tr('Width'), self._legendW)
        form.addRow(self.tr('Height'), self._legendH)
        self._belowColor = QLineEdit(P.getStr(props, 'colormap.belowColor', '#00000000'))
        self._belowColor.setObjectName('belowColor')
        self._aboveColor = QLineEdit(P.getStr(props, 'colormap.aboveColor', '#00000000'))
        self._aboveColor.setObjectName('aboveColor')
        form.addRow(self.tr('Below-range color'), self._belowColor)
        form.addRow(self.tr('Above-range color'), self._aboveColor)
        self._useRangeColors = QCheckBox(self.tr('Use range colors'))
        self._useRangeColors.setObjectName('useRangeColors')
        self._useRangeColors.setChecked(
            P.getBool(props, 'colormap.useBelow')
            or P.getBool(props, 'colormap.useAbove'))
        form.addRow(self._useRangeColors)
        self._importPreset = QPushButton(self.tr('Import ParaView preset (.json)...'))
        self._importPreset.setObjectName('importPreset')
        form.addRow(self._importPreset)
        self.layout().insertWidget(self.layout().count() - 1, box)

    def _connectSignalsSlots(self):
        self._ui.computeRange.clicked.connect(self._computeRange)
        self._ui.useCustomRange.stateChanged.connect(self._updateCustomRangeGroupVisibility)
        self._ui.useCustomColorScheme.toggled.connect(self._useCustomColorSchemeToggled)
        self._ui.customMinColor.clicked.connect(self._customMinColorClicked)
        self._ui.customMaxColor.clicked.connect(self._customMaxColorClicked)
        self._ui.select.clicked.connect(self._openSchemeDialog)
        self._importPreset.clicked.connect(self._importParaviewPreset)
        self._ui.ok.clicked.connect(self._okClicked)
        self._ui.cancel.clicked.connect(self._cancelClicked)

    @qasync.asyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        self._graphic.fieldDisplayName = self._ui.fieldDisplayName.text().strip()
        self._graphic.numberOfLevels = int(self._ui.numberOfLevels.text())
        self._graphic.useNodeValues = True if self._ui.useNodeValues.isChecked() else False
        self._graphic.relevantScaffoldsOnly = True if self._ui.relevantScaffoldsOnly.isChecked() else False
        self._graphic.useCustomRange = True if self._ui.useCustomRange.isChecked() else False
        self._graphic.customRangeMin = self._ui.customRangeMin.text()
        self._graphic.customRangeMax = self._ui.customRangeMax.text()
        self._graphic.clipToRange = True if self._ui.clipToRange.isChecked() else False
        self._graphic.useCustomColorScheme = True if self._ui.useCustomColorScheme.isChecked() else False
        self._graphic.colorScheme = self._presetColorScheme
        self._graphic.customMinColor = self._customMinColor
        self._graphic.customMaxColor = self._customMaxColor
        props = self._graphic.renderOptions
        props['colormap.log'] = 'true' if self._logScale.isChecked() else 'false'
        props['colormap.banded'] = 'true' if self._banded.isChecked() else 'false'
        props['colormap.labels'] = str(self._labelCount.value())
        props['colormap.format'] = self._labelFormat.text().strip() or '%-#6.5g'
        props['colormap.title'] = self._title.text().strip() or self._graphic.fieldDisplayName
        props['colormap.orientation'] = self._orientation.currentData()
        props['colormap.x'] = f'{self._legendX.value():.3f}'
        props['colormap.y'] = f'{self._legendY.value():.3f}'
        props['colormap.w'] = f'{self._legendW.value():.3f}'
        props['colormap.h'] = f'{self._legendH.value():.3f}'
        props['colormap.belowColor'] = self._belowColor.text().strip() or '#00000000'
        props['colormap.aboveColor'] = self._aboveColor.text().strip() or '#00000000'
        props['colormap.useBelow'] = 'true' if self._useRangeColors.isChecked() else 'false'
        props['colormap.useAbove'] = 'true' if self._useRangeColors.isChecked() else 'false'

        progressDialog = ProgressDialog(self, self.tr('Graphics Parameters'), openDelay=500)
        progressDialog.setLabelText(self.tr('Applying Graphics parameters...'))
        progressDialog.open()

        await self._graphic.notifyReportUpdated()

        progressDialog.close()

        super().accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        super().reject()

    async def _valid(self) -> bool:
        if self._ui.useCustomRange.isChecked():
            rangeMin = float(self._ui.customRangeMin.text())
            rangeMax = float(self._ui.customRangeMax.text())
            if rangeMin >= rangeMax:
                await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                    self.tr('Custom Range Max should be greater than Custom Range Min'))
                return False

        numberOfLevels = int(self._ui.numberOfLevels.text())
        if numberOfLevels < 1:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Number of levels should be greater than 0'))
            return False

        if numberOfLevels > 256:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Number of levels should be less than 257'))
            return False

        return True

    def _computeRange(self):
        rMin, rMax = self._graphic.getValueRange(self._ui.useNodeValues.isChecked(),
                                                 self._ui.relevantScaffoldsOnly.isChecked())
        self._ui.rangeMin.setText(f'{rMin:g}')
        self._ui.rangeMax.setText(f'{rMax:g}')

        self._graphic.rangeMin = rMin
        self._graphic.rangeMax = rMax

    def _openSchemeDialog(self):
        self._dialog = ColormapSchemeDialog(self, self._presetColorScheme)
        self._dialog.schemeSelected.connect(self._setPresetColorScheme)
        self._dialog.open()

    def _importParaviewPreset(self):
        import json
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import Colormap'), '', 'ParaView colormap (*.json)')
        if not fileName:
            return
        try:
            with open(fileName, encoding='utf-8') as f:
                data = json.load(f)
            preset = data[0] if isinstance(data, list) else data
            rgbPoints = preset['RGBPoints']
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Import Colormap'),
                                self.tr('Could not read preset: {}').format(exc))
            return
        self._graphic.renderOptions['colormap.imported'] = json.dumps(rgbPoints)
        self._graphic.renderOptions['colormap.importedName'] = str(preset.get('Name', ''))

    def _updateCustomRangeGroupVisibility(self, checked):
        self._ui.customRangeGroup.setVisible(checked)

    def _useCustomColorSchemeToggled(self, checked: bool):
        if checked:
            self._ui.customSchemeGroup.show()
            self._ui.presetSchemeGroup.hide()
        else:
            self._ui.customSchemeGroup.hide()
            self._ui.presetSchemeGroup.show()

    def _setPresetColorScheme(self, scheme: ColormapScheme):
        self._ui.presetColorScheme.setText(colormapName[scheme])

        if self._colorbarWidget is not None:
            self._colorbarLayout.removeWidget(self._colorbarWidget)

        self._colorbarWidget = ColorbarWidget(scheme, 240, 20)
        self._colorbarLayout.addWidget(self._colorbarWidget)

        self._presetColorScheme = scheme

    def _customMinColorClicked(self):
        self._dialog = QColorDialog(self._customMinColor, self)
        self._dialog.colorSelected.connect(self._customMinColorSelected)
        self._dialog.open()

    def _customMaxColorClicked(self):
        self._dialog = QColorDialog(self._customMaxColor, self)
        self._dialog.colorSelected.connect(self._customMaxColorSelected)
        self._dialog.open()

    def _customMinColorSelected(self, color: QColor):
        sheet = self._getCustomColorButtonStyleSheet(color)
        self._ui.customMinColor.setStyleSheet(sheet)
        self._customMinColor = color
        self._updateCustomColorBar()

    def _customMaxColorSelected(self, color: QColor):
        sheet = self._getCustomColorButtonStyleSheet(color)
        self._ui.customMaxColor.setStyleSheet(sheet)
        self._customMaxColor = color
        self._updateCustomColorBar()

    def _getCustomColorButtonStyleSheet(self, color: QColor):
        r, g, b, a = color.getRgb()
        return f'background: rgb({r}, {g}, {b}); border-style: solid; border-color:black; border-width: 1'

    def _updateCustomColorBar(self):
        self._ui.customColorBar.setStyleSheet(
            f'background-color: qlineargradient(x1: 0, y1: 0,x2: 1, y2: 0, stop: 0 {self._customMinColor.name()}, stop: 1 {self._customMaxColor.name()});'
            'border-style: solid; border-color:black; border-width: 1;')

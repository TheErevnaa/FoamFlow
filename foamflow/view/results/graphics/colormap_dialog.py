#!/usr/bin/env python
# -*- coding: utf-8 -*-
import logging
from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QColor, QDoubleValidator, QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLineEdit,
                               QMessageBox, QPushButton, QDoubleSpinBox, QSpinBox)
import qasync

from foamflow.base.constants import FieldType
from foamflow.base.field import VECTOR_COMPONENT_TEXTS
from foamflow.base.graphic.color_scheme import ColormapScheme
from foamflow.view.results.graphics.colorbar_widget import ColorbarWidget
from foamflow.base.graphic.graphic import Graphic
from foamflow.base.graphic import props_xml as P
from foamflow.base.units import field_units
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from foamflow.view.widgets.dialog_helper import DialogManagerMixin
from foamflow.base.graphic.color_scheme import colormapName
from .colormap_scheme_dialog import ColormapSchemeDialog
from .colormap_dialog_ui import Ui_ColormapDialog
from . import legend_units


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

        # GH U-2: ranges are shown (and the custom range typed) in the shown unit
        shownMin, shownMax = legend_units.shownRange(graphic, graphic.rangeMin, graphic.rangeMax)
        self._ui.rangeMin.setText(f'{shownMin:g}')
        self._ui.rangeMax.setText(f'{shownMax:g}')
        unitTip = legend_units.graphicDisplay(graphic).tooltip
        if unitTip:
            for edit in (self._ui.rangeMin, self._ui.rangeMax,
                         self._ui.customRangeMin, self._ui.customRangeMax):
                edit.setToolTip(unitTip)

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

        self._updateCustomColorBar(); self._setupStopHex()   # UI2 A7: hex boxes (same line: register-cited file)
        self._setupAdvancedOptions()

        self._connectSignalsSlots()

    def _setupAdvancedOptions(self):
        props = self._graphic.renderOptions
        box = QGroupBox(self.tr('Advanced legend options'))
        form = QFormLayout(box)
        self._quickPreset = QComboBox()
        self._quickPreset.setObjectName('quickPreset')
        self._quickPreset.addItem(self.tr('Viridis'), ColormapScheme.Viridis)
        self._quickPreset.addItem(self.tr('CoolWarm'), ColormapScheme.CoolToWarm)
        # W4-GFX: 'Blue-Red' repeated BlueToRedRainbow ('Rainbow'); one entry per scheme.
        self._quickPreset.addItem(self.tr('Gray'), ColormapScheme.Gray)
        # LOOK-17: the rainbow map stays for saved graphics, last and marked legacy
        self._quickPreset.addItem(self.tr('Rainbow (legacy)'), ColormapScheme.BlueToRedRainbow)
        self._quickPreset.setCurrentIndex(max(0, self._quickPreset.findData(
            self._graphic.colorScheme)))
        self._quickPreset.currentIndexChanged.connect(
            lambda: self._setPresetColorScheme(self._quickPreset.currentData()))
        form.addRow(self.tr('Preset'), self._quickPreset)
        self._logScale = QCheckBox(self.tr('Log scale'))
        self._logScale.setObjectName('logScale')
        self._logScale.setChecked(P.getBool(props, 'colormap.log'))
        form.addRow(self._logScale)
        self._banded = QCheckBox(self.tr('Banded colours'))
        self._banded.setObjectName('banded')
        self._banded.setChecked(P.getBool(props, 'colormap.banded'))
        form.addRow(self._banded)
        from foamflow.view.results.workspace.input_feedback import CheckedSpinBox as _C; self._labelCount = _C(); self._labelCount.setRange(2, 64)  # R6-GFX-06
        self._labelCount.setObjectName('labelCount')
        self._labelCount.setValue(P.getInt(props, 'colormap.labels', 5))
        form.addRow(self.tr('Label count'), self._labelCount)
        self._labelFormat = QLineEdit(P.getStr(props, 'colormap.format', '%-#6.5g'))
        self._labelFormat.setObjectName('labelFormat')
        from foamflow.view.results.workspace.number_format_row import NumberFormatRow; self._labelFormatRow = NumberFormatRow(self._labelFormat, legend=lambda: _legendNumbers(self)); form.addRow(self.tr('Number format'), self._labelFormatRow)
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
        # FF-0749 (owner 2026-12-02, ParaView rule): the legend is pinned only by a
        # drag or a real edit of x/y/w/h; "Auto position" hands it back to the layout
        self._autoPosition = QCheckBox(self.tr('Auto position'))
        self._autoPosition.setObjectName('autoPosition')
        self._autoPosition.setChecked('colormap.x' not in props)
        self._autoPosition.toggled.connect(self._autoPositionToggled)
        for widget in (self._legendX, self._legendY, self._legendW, self._legendH):
            widget.valueChanged.connect(self._legendRectEdited)
        self._orientation.currentIndexChanged.connect(self._orientationChangedForAuto)
        form.addRow(self._autoPosition)
        form.addRow(self.tr('Position X'), self._legendX)
        form.addRow(self.tr('Position Y'), self._legendY)
        form.addRow(self.tr('Width'), self._legendW)
        form.addRow(self.tr('Height'), self._legendH)
        self._belowColor = QLineEdit(P.getStr(props, 'colormap.belowColor', '#00000000'))
        self._belowColor.setObjectName('belowColor')
        self._aboveColor = QLineEdit(P.getStr(props, 'colormap.aboveColor', '#00000000'))
        self._aboveColor.setObjectName('aboveColor')
        form.addRow(self.tr('Below-range colour'), self._belowColor)
        form.addRow(self.tr('Above-range colour'), self._aboveColor)
        # W2-E A-14: below- and above-range colors are separate options
        self._useRangeColors = QCheckBox(self.tr('Use below-range colour'))
        self._useRangeColors.setObjectName('useRangeColors')
        self._useRangeColors.setChecked(P.getBool(props, 'colormap.useBelow'))
        self._useAboveRangeColor = QCheckBox(self.tr('Use above-range colour'))
        self._useAboveRangeColor.setObjectName('useAboveRangeColor')
        self._useAboveRangeColor.setChecked(P.getBool(props, 'colormap.useAbove'))
        form.addRow(self._useRangeColors, self._useAboveRangeColor)
        self._importPreset = QPushButton(self.tr('Import ParaView preset (.json)...'))
        self._importPreset.setObjectName('importPreset')
        form.addRow(self._importPreset)
        self.layout().insertWidget(self.layout().count() - 1, box)

    @staticmethod
    def _legendDefaults(orientation) -> tuple:
        return (0.88, 0.15, 0.08, 0.7) if orientation == 'vertical' else (0.35, 0.03, 0.3, 0.1)

    def _setLegendRect(self, rect) -> None:
        """Show ``rect`` in the x/y/w/h boxes without counting it as an edit."""
        self._settingLegendRect = True
        try:
            for widget, value in zip((self._legendX, self._legendY, self._legendW, self._legendH), rect):
                widget.setValue(value)
        finally:
            self._settingLegendRect = False

    def _legendRectEdited(self, _value=None) -> None:
        """FF-0749: a real edit of x/y/w/h pins the legend (leaves Auto position)."""
        if getattr(self, '_settingLegendRect', False) or not self._autoPosition.isChecked():
            return
        self._autoPosition.blockSignals(True)
        self._autoPosition.setChecked(False)
        self._autoPosition.blockSignals(False)

    def _autoPositionToggled(self, checked: bool) -> None:
        """FF-0749: Auto position shows the automatic layout's defaults again."""
        if checked:
            self._setLegendRect(self._legendDefaults(self._orientation.currentData()))

    def _orientationChangedForAuto(self, _index=None) -> None:
        if self._autoPosition.isChecked():
            self._setLegendRect(self._legendDefaults(self._orientation.currentData()))

    @staticmethod
    def _unpinLegend(props) -> None:
        """FF-0749: Auto position removes the stored x/y/w/h, so the legend
        rejoins auto clearance and restacking."""
        for key in ('colormap.x', 'colormap.y', 'colormap.w', 'colormap.h'):
            props.pop(key, None)

    def _connectSignalsSlots(self):
        self._ui.computeRange.clicked.connect(self._computeRange)
        self._ui.useCustomRange.stateChanged.connect(self._updateCustomRangeGroupVisibility)
        self._ui.useCustomColorScheme.toggled.connect(self._useCustomColorSchemeToggled)
        self._ui.customMinColor.clicked.connect(self._customMinColorClicked)
        self._ui.customMaxColor.clicked.connect(self._customMaxColorClicked)
        self._ui.select.clicked.connect(self._openSchemeDialog)
        self._importPreset.clicked.connect(self._importParaviewPreset)
        self._ui.ok.clicked.connect(self._okGuarded)   # W2-E A-14
        self._ui.cancel.clicked.connect(self._cancelClicked); _followLegend(self)

    async def _okClicked(self):   # W2-E A-14: driven by _okGuarded
        if not await self._valid():
            return
        self._graphic.fieldDisplayName = self._ui.fieldDisplayName.text().strip()
        self._graphic.numberOfLevels = int(self._ui.numberOfLevels.text())
        self._graphic.useNodeValues = True if self._ui.useNodeValues.isChecked() else False
        self._graphic.relevantScaffoldsOnly = True if self._ui.relevantScaffoldsOnly.isChecked() else False
        self._graphic.useCustomRange = True if self._ui.useCustomRange.isChecked() else False
        self._graphic.customRangeMin = self._ui.customRangeMin.text()
        self._graphic.customRangeMax = self._ui.customRangeMax.text()
        field_units.stampRangeUnit(self._graphic)   # A4-01: the boxes are in the shown unit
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
        props['colormap.useAbove'] = 'true' if self._useAboveRangeColor.isChecked() else 'false'
        self._applyStaged()   # W2-E A-14: computed range / imported preset
        progressDialog = self._progress = ProgressDialog(self, self.tr('Graphics Parameters'), openDelay=500)
        progressDialog.setLabelText(self.tr('Applying Graphics parameters...'))
        progressDialog.open()
        return await _okApply(self, progressDialog)   # S6A S6-3: results.graphic_edit.apply (below)
        await self._graphic.notifyReportUpdated()

        progressDialog.close()

        super().accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        super().reject()

    async def _valid(self) -> bool:
        if self._ui.useCustomRange.isChecked():
            rangeMin = _parseNumber(self._ui.customRangeMin.text(), float)
            rangeMax = _parseNumber(self._ui.customRangeMax.text(), float)
            if rangeMin is None or rangeMax is None:
                await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                    self.tr('Custom Range Min and Max must be numbers'))
                return False
            if rangeMin >= rangeMax:
                await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                    self.tr('Custom Range Max should be greater than Custom Range Min'))
                return False
            if self._logScale.isChecked() and rangeMin <= 0:
                # R6-GFX-06: a logarithmic scale cannot span zero or negative values
                await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                    self.tr('Log scale needs a Custom Range Min greater than zero'))
                return False

        numberOfLevels = _parseNumber(self._ui.numberOfLevels.text(), int)
        if numberOfLevels is None or numberOfLevels < 1:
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
        shownMin, shownMax = legend_units.shownRange(self._graphic, rMin, rMax)   # GH U-2
        self._ui.rangeMin.setText(f'{shownMin:g}')
        self._ui.rangeMax.setText(f'{shownMax:g}')

        # W2-E A-14: staged; applied to the graphic only on OK
        self._stagedRange = (rMin, rMax)

    def _openSchemeDialog(self):
        self._dialog = ColormapSchemeDialog(self, self._presetColorScheme)
        self._dialog.schemeSelected.connect(self._setPresetColorScheme)
        self._dialog.open()

    def _importParaviewPreset(self):
        import json
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import Colour Map'), '', 'ParaView colour map (*.json)')
        if not fileName:
            return
        try:
            with open(fileName, encoding='utf-8') as f:
                data = json.load(f)
            preset = data[0] if isinstance(data, list) else data
            rgbPoints = preset['RGBPoints']
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Import Colour Map'),
                                self.tr('Could not read preset: {}').format(exc))
            return
        # W2-E A-14: staged; applied to the graphic only on OK
        self._stagedImport = (json.dumps(rgbPoints), str(preset.get('Name', '')))

    def _updateCustomRangeGroupVisibility(self, checked):
        # PKG-10: Min and Max are always there; typing in them chooses the custom range
        self._ui.customRangeGroup.setVisible(True)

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
        from foamflow.view.widgets import colour_field
        colour_field.openPalette(self._ui.customMinColor, self._customMinColor,
                                 self._customMinColorSelected, title=self.tr('Colour'))

    def _customMaxColorClicked(self):
        from foamflow.view.widgets import colour_field
        colour_field.openPalette(self._ui.customMaxColor, self._customMaxColor,
                                 self._customMaxColorSelected, title=self.tr('Colour'))

    def _customMinColorSelected(self, color: QColor):
        sheet = self._getCustomColorButtonStyleSheet(color)
        self._ui.customMinColor.setStyleSheet(sheet)
        self._customMinColor = color
        self._updateCustomColorBar()
        self._syncStopHex()

    def _customMaxColorSelected(self, color: QColor):
        sheet = self._getCustomColorButtonStyleSheet(color)
        self._ui.customMaxColor.setStyleSheet(sheet)
        self._customMaxColor = color
        self._updateCustomColorBar()
        self._syncStopHex()

    def _getCustomColorButtonStyleSheet(self, color: QColor):
        # the fill is the colour being edited; the border is the theme's
        from foamflow.view.widgets.colour_field import tokenHex
        r, g, b, a = color.getRgb()
        return (f'background: rgb({r}, {g}, {b}); border-style: solid; '
                f'border-color: {tokenHex("border", "#888888")}; border-width: 1')

    def _updateCustomColorBar(self):
        from foamflow.view.widgets.colour_field import tokenHex
        self._ui.customColorBar.setStyleSheet(
            f'background-color: qlineargradient(x1: 0, y1: 0,x2: 1, y2: 0, stop: 0 {self._customMinColor.name()}, stop: 1 {self._customMaxColor.name()});'
            f'border-style: solid; border-color: {tokenHex("border", "#888888")}; border-width: 1;')

    def _onThemeChanged(self, *_):
        """A live theme switch re-reads the borders baked into the stop swatches."""
        self._ui.customMinColor.setStyleSheet(
            self._getCustomColorButtonStyleSheet(self._customMinColor))
        self._ui.customMaxColor.setStyleSheet(
            self._getCustomColorButtonStyleSheet(self._customMaxColor))
        self._updateCustomColorBar()

    def _syncStopHex(self):
        """UI-C-006: the two custom stops show / take a #rrggbb like every swatch."""
        for edit, color in ((self._minHex, self._customMinColor),
                            (self._maxHex, self._customMaxColor)):
            if edit.text().lower() != color.name():
                edit.setText(color.name())

    def _stopHexEdited(self, which: str):
        edit = self._minHex if which == 'min' else self._maxHex
        color = QColor(edit.text())
        if edit.hasAcceptableInput() and color.isValid():
            (self._customMinColorSelected if which == 'min'
             else self._customMaxColorSelected)(color)
        else:
            self._syncStopHex()

    def _setupStopHex(self):
        from foamflow.view.widgets.colour_field import HexEdit, connectThemeChanged
        row = QHBoxLayout()
        self._minHex, self._maxHex = HexEdit(), HexEdit()
        self._minHex.setProperty('hexFor', 'customMinColor')   # accessory of the swatch: no name of its own
        self._maxHex.setProperty('hexFor', 'customMaxColor')
        row.addWidget(self._minHex)
        row.addStretch(1)
        row.addWidget(self._maxHex)
        self._ui.customSchemeGroup.layout().addLayout(row)
        self._syncStopHex()
        self._minHex.editingFinished.connect(lambda: self._stopHexEdited('min'))
        self._maxHex.editingFinished.connect(lambda: self._stopHexEdited('max'))
        connectThemeChanged(self)

    def _applyStaged(self):
        """W2-E A-14: commit what Compute / Import staged (OK only)."""
        if self._autoPosition.isChecked():   # FF-0749: only a placed legend keeps x/y/w/h
            self._unpinLegend(self._graphic.renderOptions)
        staged = getattr(self, '_stagedRange', None)
        if staged is not None:
            self._graphic.rangeMin, self._graphic.rangeMax = staged
        staged = getattr(self, '_stagedImport', None)
        if staged is not None:
            self._graphic.renderOptions['colormap.imported'] = staged[0]
            self._graphic.renderOptions['colormap.importedName'] = staged[1]
        self._stagedRange = self._stagedImport = None

    @qasync.asyncSlot()
    async def _okGuarded(self):
        """W2-E A-14: a failure while applying closes the progress dialog
        and is reported instead of leaving the dialog stuck."""
        self._progress = None
        try:
            await self._okClicked()
        except Exception as ex:
            logging.getLogger(__name__).exception('colormap apply failed')
            await AsyncMessageBox().critical(
                self, self.tr('Graphics Parameters'),
                self.tr('Applying the colour map failed: {}').format(ex))
        finally:
            if self._progress is not None:
                self._progress.close()
                self._progress = None


def _parseNumber(text, conv):
    """W2-E A-14: None for text that is not a number of the wanted type."""
    try:
        return conv(str(text).strip())
    except (TypeError, ValueError):
        return None



# A5A-P3 (Gate 4 fx1): the legend title is stored as plain text
# (renderOptions['colormap.title']) and falls back to fieldDisplayName when it is
# absent.  OK stored the title box's text unconditionally, so the default --
# the field's display name when the dialog opened -- became a fixed title and
# the legend kept naming the old field after a field change.  The Classic rule:
# the title follows the field until the user sets one in this dialog.  A title
# that is empty, equals the display name being saved, or is the untouched auto
# default is not stored; a typed title is kept across field changes.
# End-of-file seam: lines 193-225 are register-cited.
_fx1SetupAdvancedOptions = ColormapDialog._setupAdvancedOptions
_fx1ApplyStaged = ColormapDialog._applyStaged


def _setupAdvancedOptionsP3(self):
    _fx1SetupAdvancedOptions(self)
    stored = P.getStr(self._graphic.renderOptions or {}, 'colormap.title', '')
    self._titleAuto = (not stored) or stored == self._graphic.fieldDisplayName
    self._titleShown = self._title.text().strip()


def _applyStagedP3(self):
    props = self._graphic.renderOptions
    text = self._title.text().strip()
    if isinstance(props, dict) and (
            not text or text == self._graphic.fieldDisplayName
            or (getattr(self, '_titleAuto', False) and text == getattr(self, '_titleShown', None))):
        props.pop('colormap.title', None)
    return _fx1ApplyStaged(self)


ColormapDialog._setupAdvancedOptions = _setupAdvancedOptionsP3
ColormapDialog._applyStaged = _applyStagedP3


# P4 cmap (CMAP-02/04/05/09/10/11/14/16/17/18/19/20/21): the "More colour-map
# options" box (colormap_extras.ColormapExtras).  End-of-file seam, like the
# A5A-P3 one above: the box is built after "Advanced legend options", its
# text options are validated with the dialog's own message, and its values
# are written after the staged compute / import (an import also fills the
# control-point editor, so what OK writes is what the editor shows).
_p4SetupAdvancedOptions = ColormapDialog._setupAdvancedOptions
_p4ApplyStaged = ColormapDialog._applyStaged
_p4Valid = ColormapDialog._valid
_p4ImportParaviewPreset = ColormapDialog._importParaviewPreset


def _setupAdvancedOptionsP4(self):
    _p4SetupAdvancedOptions(self)
    from .colormap_extras import ColormapExtras
    self._p4Extras = ColormapExtras(self)
    self.layout().insertWidget(self.layout().count() - 1, self._p4Extras.box)
    from .colormap_dialog_layout import regroup      # UI2 A7: Range / Colour map / Legend / Position
    regroup(self)


async def _validP4(self) -> bool:
    problems = self._p4Extras.problems() if getattr(self, '_p4Extras', None) else []
    if problems:
        await AsyncMessageBox().critical(self, self.tr('Input Error'), '\n'.join(problems))
        return False
    return await _p4Valid(self)


def _applyStagedP4(self):
    result = _p4ApplyStaged(self)
    if getattr(self, '_p4Extras', None) is not None:
        self._p4Extras.write()
    return result


def _importParaviewPresetP4(self):
    _p4ImportParaviewPreset(self)
    staged = getattr(self, '_stagedImport', None)
    if staged is not None and getattr(self, '_p4Extras', None) is not None:
        self._p4Extras.loadImported(*staged)


ColormapDialog._setupAdvancedOptions = _setupAdvancedOptionsP4
ColormapDialog._valid = _validP4
ColormapDialog._applyStaged = _applyStagedP4
ColormapDialog._importParaviewPreset = _importParaviewPresetP4


# S6A (S6-3): OK persists through the command layer (results.graphic_edit.apply,
# foamflow/commands/results_graphics); the input checks are the plain-dict rule
# results_graphics.rules.colormap_refusals (the same texts, first one shown).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402
from foamflow.commands.results_graphics.rules import colormap_refusals as _colormapRefusals  # noqa: E402


async def _okApply(self, progressDialog):
    """The end of OK: persist + redraw through the command layer, then close."""
    await _gfx.apply(self._graphic)
    progressDialog.close()
    super(ColormapDialog, self).accept()


async def _validByRules(self) -> bool:
    problems = _colormapRefusals({
        'use_custom_range': self._ui.useCustomRange.isChecked(),
        'custom_range_min': self._ui.customRangeMin.text(),
        'custom_range_max': self._ui.customRangeMax.text(),
        'log_scale': self._logScale.isChecked(),
        'number_of_levels': self._ui.numberOfLevels.text()})
    if problems:
        await AsyncMessageBox().critical(self, self.tr('Input Error'), self.tr(problems[0]))
        return False
    return True


_p4Valid = _validByRules     # _validP4 runs the extras' checks, then these


# ---- R11.26 RG-155: the number format row shows the first and last number of this legend ---- #
def _legendNumbers(dialog) -> tuple:
    """(lo, hi, number of labels, log scale) as the open dialog has them."""
    ui, graphic = dialog._ui, dialog._graphic
    lo, hi, _count, log = legend_units.legendNumbers(graphic)
    if ui.useCustomRange.isChecked():
        lo, hi = float(ui.customRangeMin.text()), float(ui.customRangeMax.text())
    elif graphic.useCustomRange or dialog.__dict__.get('_stagedRange') is not None:
        lo, hi = legend_units.shownRange(graphic, *(dialog.__dict__.get('_stagedRange')
                                                    or (graphic.rangeMin, graphic.rangeMax)))
    return lo, hi, dialog._labelCount.value(), dialog._logScale.isChecked() and lo > 0


def _followLegend(dialog) -> None:
    ui, row = dialog._ui, dialog._labelFormatRow
    for signal in (ui.useCustomRange.toggled, ui.customRangeMin.textChanged, ui.customRangeMax.textChanged,
                   ui.rangeMin.textChanged, ui.rangeMax.textChanged, dialog._logScale.toggled,
                   dialog._labelCount.valueChanged):
        signal.connect(row.refresh)

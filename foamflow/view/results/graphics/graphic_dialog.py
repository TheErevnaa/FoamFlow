#!/usr/bin/env python
# -*- coding: utf-8 -*-
import logging
from uuid import UUID
from PySide6.QtCore import QCoreApplication, QRegularExpression
from PySide6.QtGui import QDoubleValidator, QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import QDialog, QSpinBox

import qasync

from foamflow.base.constants import FieldType
from foamflow.base.field import CollateralField, Field
from foamflow.base.graphic.graphic import Graphic, StreamlineType, readGraphicMesh
from foamflow.base.graphic import stream_scale
from foamflow.base.graphic.display_item import DisplayItem
from foamflow.base.graphic import vector_options
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow.openfoam.solver_field import getAvailableFields
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.view.widgets.multi_selector_dialog import MultiSelectorDialog, SelectorItem
from foamflow.core_utils.collateral_fields import calculateCollateralField
from foamflow.view.results.graphics import graphic_build
from foamflow.view.results.graphics.graphic_build import GraphicBuildCancelled
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from widgets.time_slider import TimeSlider

from .graphic_dialog_ui import Ui_GraphicDialog

_FIELD_FAILED = object()     # GH R3T T11: _build's "the field calculation failed"


class GraphicDialog(QDialog):
    def __init__(self, parent, graphic: Graphic, times: list[str]):
        super().__init__(parent)

        self._ui = Ui_GraphicDialog()
        self._ui.setupUi(self)

        self._STREAMLINE_TYPE_TEXTS: dict[StreamlineType, str] = None
        self._retranslateUi()

        self._ui.name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))

        self._ui.name.setText(graphic.name)

        self._timeSlider = TimeSlider(self._ui.slider, self._ui.currentTime, self._ui.lastTime)
        self._timeSlider.updateTimeValues(times)
        self._timeSlider.setCurrentTime(graphic.time)

        self._fields: list[Field] = _graphicFields(getAvailableFields)  # W4-GFX Phase E: + static p, expressions
        for f in self._fields:
            self._ui.field.addItem(f.text, f)

            if f.type == FieldType.VECTOR:
                self._ui.vectorField.addItem(f.text, f)

        # Set Configured Field into combobox
        index = _fieldIndex(self._ui.field, graphic.field)   # P3 G-07: Field ==, not identity
        self._ui.field.setCurrentIndex(index)

        if graphic.field.type == FieldType.VECTOR:
            self._ui.fieldComponent.setEnabled(True)
            index = self._ui.fieldComponent.findData(graphic.fieldComponent)
            self._ui.fieldComponent.setCurrentIndex(index)
        else:
            self._ui.fieldComponent.setEnabled(False)

        index = _fieldIndex(self._ui.vectorField, graphic.vectorField, fallback=0)   # P3 G-07
        self._ui.vectorField.setCurrentIndex(index)

        self._ui.scaleFactor.setText(graphic.vectorScaleFactor)

        self._ui.vectorFixedLength.setChecked(graphic.vectorFixedLength)

        # B8-04: vectorNumMax — max number of displayed vectors (Fluent "Skip"-equivalent)
        # xpath: graphics/graphic/vectorNumMax
        from foamflow.view.results.workspace.input_feedback import CheckedSpinBox; self._vectorNumMax = CheckedSpinBox(self)  # noqa: E702
        self._vectorNumMax.setObjectName('vectorNumMax')
        self._vectorNumMax.setRange(1, 1_000_000)
        self._vectorNumMax.setValue(graphic.vectorNumMax)
        # GH RV V-P5: the value shown when the dialog opened; a change is
        # written to every surface that draws arrows (one budget)
        self._vectorNumMaxBaseline = graphic.vectorNumMax
        self._vectorNumMax.setToolTip(
            self.tr('Maximum number of arrows drawn on each surface.'))
        # A labelled row inside the Vectors group (graphic_dialog.ui
        # `includeVectors`). This read `vectorsFormLayout`, which the .ui never
        # defined, so the AttributeError fallback ALWAYS ran and the spinbox
        # sat unlabelled at the foot of the dialog, outside the group whose
        # checkbox governs it (FF-P006).
        from PySide6.QtWidgets import QHBoxLayout, QLabel
        _row = QHBoxLayout()
        self._ui.includeVectors.layout().addLayout(_row)   # while empty: a filled one gets item wrappers (dep-items)
        _label = QLabel(self.tr('Max Vectors'), self._ui.includeVectors)
        _label.setBuddy(self._vectorNumMax)
        _row.addWidget(_label)
        _row.addWidget(self._vectorNumMax)
        _row.addStretch()

        self._graphic = graphic

        self._ui.stepSize.setText(graphic.stepSize)
        self._ui.maxSteps.setText(str(graphic.maxSteps))
        self._ui.maxLength.setText(graphic.maxLength)
        self._ui.accuracyControl.setChecked(graphic.accuracyControl)
        self._ui.tolerance.setText(graphic.tolerance)

        self._ui.stepSize.setValidator(QDoubleValidator())
        self._ui.maxSteps.setValidator(QRegularExpressionValidator(QRegularExpression(r'-?\d{0,12}')))
        self._ui.maxLength.setValidator(QDoubleValidator())
        self._ui.tolerance.setValidator(QDoubleValidator())

        for lineType in StreamlineType:
            self._ui.lineStyle.addItem(self.STREAMLINE_TYPE_TEXTS[lineType], lineType)
        index = self._ui.lineStyle.findData(graphic.streamlineType)
        self._ui.lineStyle.setCurrentIndex(index)

        self._ui.lineWidth.setText(graphic.lineWidth)
        self._ui.lineWidth.setValidator(QDoubleValidator())
        # GH RS (S-P1, S-D6): the units the graphic's streamline numbers are in
        self._ui.label_7.setText(self.tr(stream_scale.stepLabel(graphic)))
        self._ui.label_11.setText(self.tr(stream_scale.maxLengthLabel(graphic)))
        self._ui.label_14.setText(self.tr(stream_scale.widthLabel(
            graphic, graphic.streamlineType.value)))
        self._ui.lineWidth.setToolTip(self.tr(stream_scale.widthTip(graphic)))

        self._selectedScaffolds: list[UUID] = []

        self._setScaffolds(self._graphic.getScaffolds())

        self._showKindGroups()
        self._connectSignalsSlots()

    def _connectSignalsSlots(self):
        self._ui.field.currentIndexChanged.connect(self._fieldChanged)
        self._ui.select.clicked.connect(self._selectClicked)
        self._ui.update.clicked.connect(self._updateGuarded)   # W2-E A-10
        self._ui.cancel.clicked.connect(self._cancelClicked)

    # W2-E A-10: driven by _updateGuarded, which owns the error path
    async def _updateClicked(self):
        self._ui.update.setEnabled(False)
        if not await self._valid():
            self._ui.update.setEnabled(True)
            return

        time = self._timeSlider.getCurrentTime()

        field: Field = self._ui.field.currentData()
        fieldComponent = self._ui.fieldComponent.currentData()
        selected = list(self._selectedScaffolds)

        progressDialog = self._progress = ProgressDialog(
            self, self.tr('Graphics Parameters'), cancelable=True, openDelay=500)
        progressDialog.setLabelText(self.tr('Applying Graphics parameters...'))
        if hasattr(progressDialog, 'cancelClicked'):    # GH R3T T11 (a stand-in box has none)
            progressDialog.cancelClicked.connect(graphic_build.cancel)
        progressDialog.open()

        # GH R3T T11: the slow part (field calculation, mesh read, surface
        # cuts) is a cancellable job that changes nothing; the graphic is
        # changed below, only once the job is done.
        self.buildCancelled = False
        try:
            mesh = await graphic_build.run(self._build(field, time, selected, progressDialog),
                                           label=self._buildLabel(), owner=self, key=self)
        except GraphicBuildCancelled:
            self.buildCancelled = True
            _closeIfAlive(progressDialog)   # FF-0774: the dialog (its parent) may be gone
            _enableUpdate(self)
            return
        if not _alive(self): return   # noqa: E701  FF-0774: the dialog went away mid-build
        if mesh is _FIELD_FAILED:
            _abortIfAlive(progressDialog, self.tr('Calculation failed'))   # AB1-C3 / FF-0774
            self._ui.update.setEnabled(True)
            return

        self._graphic.name = self._ui.name.text()

        if self._graphic.field != field:
            self._graphic.field = field
            self._graphic.useCustomRange = False
            self._graphic.fieldDisplayName = self._graphic.getDefaultFieldDisplayName()

        if self._graphic.fieldComponent != fieldComponent:
            self._graphic.fieldComponent = fieldComponent
            self._graphic.fieldDisplayName = self._graphic.getDefaultFieldDisplayName()
            self._graphic.useCustomRange = False

        self._graphic.vectorField = self._ui.vectorField.currentData()
        self._graphic.vectorScaleFactor = self._ui.scaleFactor.text()
        if self._vectorNumMax.value() != self._vectorNumMaxBaseline:
            vector_options.applyArrowBudget(self._graphic, self._vectorNumMax.value())
            self._vectorNumMaxBaseline = self._vectorNumMax.value()
        self._graphic.vectorNumMax = self._vectorNumMax.value()
        self._graphic.vectorFixedLength = self._ui.vectorFixedLength.isChecked()

        self._graphic.stepSize = self._ui.stepSize.text()
        self._graphic.maxSteps = int(self._ui.maxSteps.text())
        self._graphic.maxLength = self._ui.maxLength.text()
        # (W2-H: a second, identical stepSize assignment stood here; removed)
        self._graphic.accuracyControl = self._ui.accuracyControl.isChecked()
        self._graphic.tolerance = self._ui.tolerance.text()
        self._graphic.streamlineType = self._ui.lineStyle.currentData()
        self._graphic.lineWidth = self._ui.lineWidth.text()

        current = set(self._graphic.getScaffolds())
        removedScaffolds = current - set(selected)
        addedScaffolds = [uuid for uuid in selected if uuid not in current]

        for scaffoldUuid in removedScaffolds:
            await _gfx.item_remove(self._graphic, scaffoldUuid)   # S6A S6-3: results.graphic_edit.item_remove

        if mesh is None:    # GH RT T2: no surface (particle tracks) needs no mesh read
            self._graphic.time = time
        else:
            mesh.applyTo(self._graphic)
            await self._graphic.instanceUpdated.emit(self._graphic.uuid)

        for scaffoldUuid in addedScaffolds:
            item = DisplayItem(scaffoldUuid=scaffoldUuid, dataSet=None if mesh is None else mesh.dataSets.get(scaffoldUuid))
            await _gfx.item_add(self._graphic, item)   # S6A S6-3: results.graphic_edit.item_add

        self._graphic.rangeMin, self._graphic.rangeMax = self._graphic.getValueRange(self._graphic.useNodeValues, self._graphic.relevantScaffoldsOnly)

        _closeIfAlive(progressDialog)   # FF-0774

        _enableUpdate(self)

        super().accept()

    async def _build(self, field, time, selected, progressDialog):
        """GH R3T T11: the job half of Update; reads, never changes the graphic.

        Returns the read mesh (readGraphicMesh), None when no surface is
        selected, or _FIELD_FAILED.

        No reader.refresh(): it invalidated the whole time cache, so every
        graphic created or edited with another field or time re-read the case
        and held a mesh of its own (GH R3T: about 5 GB each at 20 M cells).
        A field or time change needs no re-read (the reader reads every
        field; readTime reads the time asked for).  A collateral field
        calculation invalidates the times it wrote (fields_written) and flags
        the reader; entering the reader applies that rescan."""
        if isinstance(field, CollateralField):
            _label(progressDialog, QCoreApplication.translate('GraphicDialog', 'Calculating Collateral Field...'))
            rc = await calculateCollateralField([field], [time])
            if rc != 0:
                return _FIELD_FAILED
            async with OpenFOAMReader():
                pass
        # FA-RL4-2: the vector field (Vectors of = Vorticity / Wall Shear Stress) is a
        # collateral field too; uncalculated, the glyphs fell back to 'coord'.
        vectorField = self._ui.vectorField.currentData()
        if isinstance(vectorField, CollateralField) and vectorField != field:
            _label(progressDialog, QCoreApplication.translate('GraphicDialog', 'Calculating Collateral Field...'))
            rc = await calculateCollateralField([vectorField], [time])
            if rc != 0:
                return _FIELD_FAILED
            async with OpenFOAMReader():
                pass

        _label(progressDialog, QCoreApplication.translate('GraphicDialog', 'Updating Graphics...'))   # FF-0774
        if not selected:
            return None
        return await readGraphicMesh(self._graphic, time, selected)

    def _buildLabel(self) -> str:
        name = self._ui.name.text() or self._graphic.name
        if getattr(self, 'creating', False):
            return self.tr('Creating {}').format(name)
        return self.tr('Updating {}').format(name)

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        super().reject()

    async def _valid(self) -> bool:
        name = self._ui.name.text()
        if GraphicsDB().nameDuplicates(self._graphic.uuid, name):
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Graphic Name already exists.'))
            return False

        # GH RT T2: refused before the mesh read, which is the expensive step
        if not self._selectedScaffolds and self._needsSurface():
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                             self.tr('Pick at least one surface.'))
            return False

        field: Field = self._ui.field.currentData()
        if field is None:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Pick a valid colour-by field.'))
            return False

        stepSize = _parseNumber(self._ui.stepSize.text(), float)
        if stepSize is None or stepSize <= 0:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Step Size should be greater than zero.'))
            return False

        maxSteps = _parseNumber(self._ui.maxSteps.text(), int)
        if maxSteps is None or maxSteps <= 0 or maxSteps > 2_147_483_647:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Steps should be a whole number from 1 to 2,147,483,647.'))
            return False

        maxLength = _parseNumber(self._ui.maxLength.text(), float)
        if maxLength is None or maxLength <= 0:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Maximum Length should be greater than zero.'))
            return False

        tolerance = _parseNumber(self._ui.tolerance.text(), float)
        if tolerance is None or tolerance <= 0:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Tolerance should be greater than zero.'))
            return False

        lineWidth = _parseNumber(self._ui.lineWidth.text(), float)
        if lineWidth is None or lineWidth <= 0:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Line width should be greater than zero.'))
            return False

        return True

    def _fieldChanged(self, index):
        field: Field = self._ui.field.currentData()
        if field is None:
            # R6-GFX-04: a heading row (or no row) is not a field; the combo's
            # own snap (field_picker._snapOffHeading) moves the selection on and
            # this slot runs again with the real field.
            return

        if field.type == FieldType.VECTOR:
            self._ui.fieldComponent.setEnabled(True)
        else:
            self._ui.fieldComponent.setEnabled(False)

    @qasync.asyncSlot()
    async def _selectClicked(self):
        allScaffolds = [SelectorItem(s.name, s.name, str(s.uuid)) for s in ScaffoldsDB().getScaffolds().values()]
        selectedScaffolds = [str(uuid) for uuid in self._selectedScaffolds]
        self._dialog = MultiSelectorDialog(self, self.tr('Select surfaces'), allScaffolds, selectedScaffolds)
        self._dialog.accepted.connect(self._scaffoldsChanged)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _scaffoldsChanged(self):
        scaffoldUuidList = [UUID(uuidStr) for uuidStr in self._dialog.selectedItems()]
        self._setScaffolds(scaffoldUuidList)

    def _setScaffolds(self, scaffoldUuidList: list[UUID]):
        # W2-E A-12 (W1-E guard): a scaffold deleted under the graphic is
        # skipped with a warning instead of raising out of the dialog.
        self._selectedScaffolds = []
        self._ui.scaffolds.clear()
        for uuid in scaffoldUuidList:
            s = ScaffoldsDB().findScaffold(uuid)
            if s is None:
                logging.getLogger(__name__).warning(
                    'graphic dialog: scaffold %s no longer exists', uuid)
                continue
            self._selectedScaffolds.append(uuid)
            self._ui.scaffolds.addItem(s.name)

    def _kind(self) -> str:
        from foamflow.base.graphic.graphic_kind import kindOf
        return kindOf(self._graphic)

    def _needsSurface(self) -> bool:
        """GH RT T2/T3: a graphic being CREATED (the New path sets
        ``creating``) is drawn on surfaces, except particle tracks (drawn from
        the cloud) and the mesh display.  The tabbed editor's save of an
        existing graphic is not refused here."""
        if not getattr(self, 'creating', False): return False   # noqa: E701
        from foamflow.base.graphic.graphic_kind import customKindOf
        return self._kind() not in ('dpm', 'mesh') and not customKindOf(self._graphic)   # RG-94

    def _showKindGroups(self):
        """GH RT T3: particle tracks have no use for Color by, Vectors or
        Streamlines (the cloud's own colouring is in the editor)."""
        relevant = self._kind() != 'dpm'
        for widget in (self._ui.widget_3, self._ui.widget_5,
                       self._ui.includeVectors, self._ui.groupBox_2):
            widget.setVisible(relevant)

    def _retranslateUi(self):
        self.STREAMLINE_TYPE_TEXTS = {
            StreamlineType.LINE: QCoreApplication.translate('GraphicDialog', 'Line'),
            StreamlineType.RIBBON: QCoreApplication.translate('GraphicDialog', 'Ribbon'),
        }

    @qasync.asyncSlot()
    async def _updateGuarded(self):
        """W2-E A-10: any failure while applying re-enables Update, closes
        the progress dialog and is reported instead of being swallowed."""
        self._progress = None
        try:
            await self._updateClicked()
        except GraphicBuildCancelled:
            self.buildCancelled = True      # superseded by a newer build
        except Exception as ex:
            if _reportable(self, ex):   # FF-0774: silent when the dialog itself is gone
                await AsyncMessageBox().critical(
                    self, self.tr('Graphics Parameters'),
                    self.tr('Updating the graphic failed: {}').format(ex))
        finally:
            if self._progress is not None:
                _closeIfAlive(self._progress)   # FF-0774
                self._progress = None
            _enableUpdate(self)


def _parseNumber(text, conv):
    """W2-E A-10: None for text that is not a number of the wanted type."""
    try:
        return conv(str(text).strip())
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# W4-GFX Phase E (B1 + static p).  Appended so no register-cited line moves.
# The Field / Vector combos list graphicFields: getAvailableFields, "Static
# Pressure (p)" after "Pressure (p_rgh)" on a p_rgh module (REP D-1), and every
# expression's output field.  An expression output is drawn only from the file
# expressions.materialize (EXP-19) wrote at the chosen time; otherwise the
# dialog refuses with the text the results API gives (code not_materialized).
# --------------------------------------------------------------------------- #
def _graphicFields(available):
    from foamflow.base.graphic.graphic_fields import graphicFields
    return graphicFields(includeCoordinate=True, available=available)


def _expressionProblem(field, vectorField, time):
    """The refusal GraphicsAPI gives (code not_materialized), or None."""
    from foamflow.base.graphic.graphic_fields import expressionFieldProblem
    from foamflow.services.results import result_files
    root = result_files.case_root() if result_files.has_case() else None
    for f in (field, vectorField):
        problem = expressionFieldProblem(f, root, time)
        if problem:
            return problem
    return None


_validNoExpressionCheck = GraphicDialog._valid


async def _validWithExpressionCheck(self) -> bool:
    if not await _validNoExpressionCheck(self):
        return False
    problem = _expressionProblem(self._ui.field.currentData(), self._ui.vectorField.currentData(),
                                 self._timeSlider.getCurrentTime())
    if problem:
        await AsyncMessageBox().critical(self, self.tr('Input Error'), problem)
        return False
    return True


GraphicDialog._valid = _validWithExpressionCheck


# --------------------------------------------------------------------------- #
# P3 G-07.  QComboBox.findData compares a Python item by identity, and the
# per-phase fields of a multiphaseEuler case (PhaseBasicField U.<mid>) are new
# instances on every getAvailableFields() call, so the configured field (an
# equal but distinct object) was never found: the Vector combo stayed at -1,
# currentData() was None and toElement raised on vectorField.category.
# --------------------------------------------------------------------------- #
def _fieldIndex(combo, field, fallback=-1) -> int:
    """Index of the item whose data == ``field`` (Field.__eq__), else
    ``fallback`` when the combo has items (-1 when it is empty)."""
    for i in range(combo.count()):
        if combo.itemData(i) == field:
            return i
    return fallback if combo.count() else -1


# --------------------------------------------------------------------------- #
# P3 G-12 / G-18.  The vector scale factor had no validator and no check, so
# "nan" or "1.0x" was stored; the other numeric boxes dropped a refused
# keystroke (and kept a non-positive or non-finite entry) without a word until
# Update.  Each box now shows its rule (red frame + tooltip, and a tooltip on a
# refused keystroke or on leaving a bad entry), and Update refuses a bad scale
# factor or a non-finite number with the same message box as the other fields.
# --------------------------------------------------------------------------- #
def _numberRules(self):
    """(widget, conv, minimum, exclusive, message) for every numeric box the
    dialog has (a stand-in without a box skips it)."""
    ui = self._ui
    rules = (
        (getattr(ui, 'scaleFactor', None), float, 0.0, True,
         'Scale Factor should be a number greater than zero.'),
        (getattr(ui, 'stepSize', None), float, 0.0, True, 'Step Size should be greater than zero.'),
        (getattr(ui, 'maxSteps', None), int, 0, True, 'Steps should be a whole number from 1 to 2,147,483,647.'),
        (getattr(ui, 'maxLength', None), float, 0.0, True,
         'Maximum Length should be greater than zero.'),
        (getattr(ui, 'tolerance', None), float, 0.0, True, 'Tolerance should be greater than zero.'),
        (getattr(ui, 'lineWidth', None), float, 0.0, True, 'Line width should be greater than zero.'),
        (getattr(self, '_vectorNumMax', None), int, 1, False,
         'Max Vectors should be a whole number from 1 to 1,000,000.'),
    )
    return [(w, conv, lo, ex, self.tr(msg)) for w, conv, lo, ex, msg in rules if w is not None]


_initNoNumberChecks = GraphicDialog.__init__


def _initWithNumberChecks(self, parent, graphic: Graphic, times: list[str]):
    _initNoNumberChecks(self, parent, graphic, times)
    from foamflow.view.widgets.inline_number_check import installNumberCheck
    self._ui.scaleFactor.setValidator(QDoubleValidator(self._ui.scaleFactor))
    for widget, conv, minimum, exclusive, message in _numberRules(self):
        installNumberCheck(widget, message, conv, minimum, exclusive,
                           2_147_483_647 if widget is self._ui.maxSteps else None)


GraphicDialog.__init__ = _initWithNumberChecks

_validNoNumberChecks = _validNoExpressionCheck


async def _validWithNumberChecks(self) -> bool:
    from foamflow.view.widgets.inline_number_check import numberProblem
    for widget, conv, minimum, exclusive, message in _numberRules(self):
        if isinstance(widget, QSpinBox):
            continue        # its value is always in range
        if numberProblem(widget.text(), conv, minimum, exclusive):
            await AsyncMessageBox().critical(self, self.tr('Input Error'), message)
            return False
    return await _validNoNumberChecks(self)


# _validWithExpressionCheck (GraphicDialog._valid) calls this name at run time.
_validNoExpressionCheck = _validWithNumberChecks


# --------------------------------------------------------------------------- #
# P4 GFX-03.  The Field list is grouped by category (unselectable headings),
# each field shows its unit (from its file's dimensions at the graphic's time),
# and a "Find a field" box beside it narrows the list.  The item data stays the
# Field, so findData / currentData readers are unchanged.
# --------------------------------------------------------------------------- #
_initNoFieldGroups = GraphicDialog.__init__


def _initWithFieldGroups(self, parent, graphic: Graphic, times: list[str]):
    _initNoFieldGroups(self, parent, graphic, times)
    from foamflow.view.results.graphics import field_picker
    from foamflow.base.field import VortexMeasureField
    if isinstance(graphic.field, VortexMeasureField) and graphic.field not in self._fields:
        # GFX-22: a vortex graphic coloured by helicity keeps that field listed
        self._fields.append(graphic.field)
        self._ui.field.addItem(graphic.field.text, graphic.field)
        self._ui.field.setCurrentIndex(self._ui.field.count() - 1)
    field_picker.populate(self._ui.field, self._fields,
                          field_picker.defaultUnitOf(str(getattr(graphic, 'time', '0'))), self.tr)
    if self._ui.field.currentData() is not None:
        self._ui.fieldComponent.setEnabled(self._ui.field.currentData().type == FieldType.VECTOR)
    self._fieldSearch = field_picker.installSearch(self._ui.field, self._ui.field.parentWidget())
    layout = self._ui.field.parentWidget().layout()
    if layout is not None:
        layout.insertWidget(layout.indexOf(self._ui.field) + 1, self._fieldSearch)


GraphicDialog.__init__ = _initWithFieldGroups


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# --------------------------------------------------------------------------- #
# FF-0458 (step 4 S4, 2026-11-20): Update of a stored graphic commits through
# results.graphic_edit.apply (the model's persist, then the redraw of every view
# of the graphic), the operation the colour-map dialog and the tabbed editor's
# Advanced settings run.  The dialog's own body still reads the window into the
# live graphic (the in-process form of the operation's graphic); the accept it
# ends with is held until the operation has run, so a refused graphic keeps the
# dialog open with the reason (the store puts the live graphic back).  A new
# graphic (not yet in the project) is added by its creator, as before.
# Appended: the lines above are register-cited (FF-H712).
_updateClickedNotApplying = GraphicDialog._updateClicked


def _isStoredGraphic(dialog) -> bool:
    from foamflow.coredb import coredb
    try:
        return coredb.loaded() and GraphicsDB().getVisualReports().get(dialog._graphic.uuid) is dialog._graphic
    except Exception:   # noqa: BLE001 - no project store: the graphic is not a stored one
        return False


async def _updateClickedThroughApply(self):
    if not _isStoredGraphic(self):
        return await _updateClickedNotApplying(self)
    self._acceptHeld, self._holdAccept = False, True
    try:
        await _updateClickedNotApplying(self)
    finally:
        self._holdAccept = False
    if not self._acceptHeld:
        return None
    self._acceptHeld = False
    await _gfx.apply(self._graphic)          # results.graphic_edit.apply
    QDialog.done(self, QDialog.DialogCode.Accepted.value)
    return None


def _doneHoldingUpdateAccept(self, result):
    if getattr(self, '_holdAccept', False) and int(getattr(result, 'value', result)) == 1:   # Accepted
        self._acceptHeld = True              # Update's own accept: run the operation first
        return None
    return QDialog.done(self, result)


_updateClickedThroughApply.__name__ = '_updateClicked'
_updateClickedThroughApply.__qualname__ = 'GraphicDialog._updateClicked'
_updateClickedThroughApply.__wrapped__ = _updateClickedNotApplying
GraphicDialog._updateClicked = _updateClickedThroughApply
_doneHoldingUpdateAccept.__name__ = 'done'
_doneHoldingUpdateAccept.__qualname__ = 'GraphicDialog.done'
_doneHoldingUpdateAccept.__wrapped__ = QDialog.done
GraphicDialog.done = _doneHoldingUpdateAccept


# --------------------------------------------------------------------------- #
# FF-0774 (tail; the lines above are register-cited).  Destroying the dialog
# while Update builds (the editor's rebuild, the person closing it) cancels the
# build (graphic_build.run, owner=self) and deletes the ProgressDialog with it.
# Every use of the progress box after an await, and of the dialog's own
# widgets after the build, is guarded; a build that ends because its dialog is
# gone is silent (logged), not an "Updating the graphic failed: ... already
# deleted" box.
# --------------------------------------------------------------------------- #
def _alive(obj) -> bool:
    """False once the C++ object behind ``obj`` is deleted (a non-Qt stand-in is alive)."""
    if obj is None:
        return False
    import shiboken6
    return shiboken6.isValid(obj)


def _closeIfAlive(progressDialog) -> None:
    if _alive(progressDialog):
        progressDialog.close()


def _label(progressDialog, text: str) -> None:
    if _alive(progressDialog):
        progressDialog.setLabelText(text)


def _enableUpdate(dialog) -> None:
    if _alive(dialog):
        dialog._ui.update.setEnabled(True)


def _reportable(dialog, ex) -> bool:
    """True: show the failure box.  False when the dialog is gone (logged only)."""
    if not _alive(dialog):
        logging.getLogger(__name__).info('graphic update ended after its dialog was closed: %s', ex)
        return False
    logging.getLogger(__name__).exception('graphic update failed')
    return True


# AB1-C3 (FF-0774 reopen, 2026-12-04): the _FIELD_FAILED path aborted the progress box unguarded; when the box was
# already deleted (its build cancelled, the dialog itself alive) that raised "Internal C++ object (ProgressDialog)
# already deleted" and _updateGuarded showed it as "Updating the graphic failed". The abort is guarded, and a
# failure that only names the deleted progress box is logged, not shown.
def _abortIfAlive(progressDialog, text: str) -> None:
    if _alive(progressDialog):
        progressDialog.abort(text)
    else:
        logging.getLogger(__name__).info('graphic update: %s (the progress box was already closed)', text)


_reportable_before_ab1_c3 = _reportable


def _reportable(dialog, ex) -> bool:  # noqa: F811 -- AB1-C3
    """As before, and False for a RuntimeError about the deleted ProgressDialog (logged only)."""
    if isinstance(ex, RuntimeError) and 'ProgressDialog' in str(ex) and 'already deleted' in str(ex):
        logging.getLogger(__name__).info('graphic update touched its closed progress box: %s', ex)
        return False
    return _reportable_before_ab1_c3(dialog, ex)


# --------------------------------------------------------------------------- #
# AB1.C2-FIX2 F3 (owner decision 3, 2026-12-06): the Field and Vector lists of a
# graphic drawn on one region are that region's fields: on a solidDisplacement
# region Displacement (D), Equivalent Stress (sigmaEq) and, with thermal stress,
# Temperature; never the fluid fields (solver_field.getAvailableFields region
# form).  "Every region" ('') keeps the case list.  The Graphic editor's Region
# row calls setFieldRegion when its choice changes, so the lists follow it.
# Appended so no register-cited line moves.
# --------------------------------------------------------------------------- #
def regionFields(region: str) -> list:
    """graphicFields for the graphic's ``region`` ('' = every region)."""
    from foamflow.openfoam import solver_field
    name = region or None
    return _graphicFields(lambda includeCoordinate: solver_field.getAvailableFields(includeCoordinate,
                                                                                    region=name))


def setFieldRegion(self, region: str) -> None:
    """Rebuild the Field and Vector lists for ``region``; a selection the region
    still offers stays, else the first field of the region is selected."""
    from foamflow.view.results.graphics import field_picker
    graphic = self._graphic
    fields = regionFields(region)
    if getattr(self, '_fields', None) == fields:
        return
    self._fields = fields
    field_picker.populate(self._ui.field, fields,
                          field_picker.defaultUnitOf(str(getattr(graphic, 'time', '0')), region or ''), self.tr)
    if self._ui.field.currentIndex() < 0:
        self._ui.field.setCurrentIndex(field_picker.firstField(self._ui.field))
    current = self._ui.field.currentData()
    self._ui.fieldComponent.setEnabled(current is not None and current.type == FieldType.VECTOR)
    vector = self._ui.vectorField.currentData()
    blocked = self._ui.vectorField.blockSignals(True)
    try:
        self._ui.vectorField.clear()
        for f in fields:
            if f.type == FieldType.VECTOR:
                self._ui.vectorField.addItem(f.text, f)
        self._ui.vectorField.setCurrentIndex(_fieldIndex(self._ui.vectorField, vector, fallback=0))
    finally:
        self._ui.vectorField.blockSignals(blocked)


GraphicDialog.setFieldRegion = setFieldRegion

_initNoRegionFields = GraphicDialog.__init__


def _initWithRegionFields(self, parent, graphic: Graphic, times: list[str]):
    _initNoRegionFields(self, parent, graphic, times)
    try:
        region = str(graphic.region or '')
    except Exception:   # noqa: BLE001 - a stand-in graphic without render options
        region = ''
    if region:
        self.setFieldRegion(region)


GraphicDialog.__init__ = _initWithRegionFields

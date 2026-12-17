#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QRegularExpressionValidator
from PySide6.QtWidgets import QDialog

from foamflow.base.constants import FieldType, VectorComponent
from foamflow.base.field import CollateralField, Field
from foamflow.openfoam.solver_field import getAvailableFields
from foamflow.base.scaffold.iso_surface import IsoSurface
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

# R11.14 A2.4 P2 (FF-1115r): the range is a volume_ops answer (field.range);
# no own reader and no merged internal mesh in the dialog.
from foamflow.core_utils.collateral_fields import calculateCollateralField
from foamflow.openfoam.solver_field import getSolverFieldName
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from widgets.time_slider import TimeSlider

from .iso_surface_dialog_ui import Ui_IsoSurfaceDialog


class IsoSurfaceDialog(QDialog):
    def __init__(self, parent, surface: IsoSurface, times: list[str], isNew=False):
        super().__init__(parent)

        self._ui = Ui_IsoSurfaceDialog()
        self._ui.setupUi(self)

        self._surface = surface

        self._fields = getAvailableFields(includeCoordinate=True)

        for f in self._fields:
            self._ui.field.addItem(f.text, f)

        # Set Configured Field into combobox
        index = self._ui.field.findData(surface.field)
        self._ui.field.setCurrentIndex(index)

        if surface.field.type == FieldType.VECTOR:
            self._ui.fieldComponent.setEnabled(True)
            index = self._ui.fieldComponent.findData(surface.fieldComponent)
            self._ui.fieldComponent.setCurrentIndex(index)
        else:
            self._ui.fieldComponent.setEnabled(False)

        if isNew:
            self._ui.ok.setText('Create')

        self._timeSlider = TimeSlider(self._ui.slider, self._ui.currentTime, self._ui.lastTime)
        times = list(times or ['0'])
        self._timeSlider.updateTimeValues(times)
        self._timeSlider.setCurrentTime(times[-1])

        self._ui.name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))
        self._ui.spacing.setValidator(QDoubleValidator())

        self._ui.name.setText(surface.name)

        index = self._ui.field.findData(surface.field)
        self._ui.field.setCurrentIndex(index)

        self._ui.isoValues.setText(surface.isoValues)
        self._ui.surfacesPerValue.setValue(surface.surfacePerValue)
        self._ui.spacing.setText(surface.spacing)

        self._gw6dRows()  # GW.6-D scaffolds/03_isoSurface: Component / Spacing hidden, not greyed

        self._connectSignalsSlots()

    def _connectSignalsSlots(self):
        self._ui.field.currentIndexChanged.connect(self._fieldChanged)
        self._ui.computeRange.clicked.connect(self._computeRangeClicked)
        self._ui.surfacesPerValue.valueChanged.connect(self._surfacesPerValueChanged)
        self._ui.ok.clicked.connect(self._okClicked)
        self._ui.cancel.clicked.connect(self._cancelClicked)

    @qasync.asyncSlot()
    async def _computeRangeClicked(self):
        time = self._timeSlider.getCurrentTime()
        field: Field = self._ui.field.currentData()
        fieldComponent: VectorComponent = self._ui.fieldComponent.currentData()

        progressDialog = ProgressDialog(self, self.tr('Range Calculation'))
        progressDialog.setLabelText(self.tr('Computing range...'))
        progressDialog.open()

        try:  # W1-E (C-13): a failure must reach the user, not strand the dialog
            if isinstance(field, CollateralField):
                progressDialog.setLabelText(self.tr('Calculating Collateral Field...'))
                rc = await calculateCollateralField([field], [time])
                if rc != 0:
                    progressDialog.finish(self.tr('Calculation failed'))
                    return
            progressDialog.setLabelText(self.tr('Computing range...'))
            # R11.14 A2.4 P2 (FF-1115r): the range is the volume_ops answer
            # field.range on the point values (the values the contour reads),
            # not an own reader and merge in the window: the volume at this
            # time is read through the time cache, held by volume_ops for the
            # one request, then released.  A vector field gives the range of
            # its magnitude or of the chosen component; NaN values (a field
            # absent in some region) are left out of the range.
            # (A failure is shown in the progress dialog below.)
            rangeMin, rangeMax = await _fieldPointRange(float(time), field, fieldComponent)

            if not (float('-inf') < rangeMin <= rangeMax < float('inf')):
                raise ValueError(self.tr('no finite values at time {0}').format(time))
        except Exception as e:
            progressDialog.finish(self.tr('Range computation failed: {0}').format(e))
            return

        self._ui.rangeMin.setText(f'{rangeMin:.4g}')
        self._ui.rangeMax.setText(f'{rangeMax:.4g}')

        progressDialog.close()

    @qasync.asyncSlot()
    async def _surfacesPerValueChanged(self, value):
        self._showSpacing(value)

    @qasync.asyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        self._surface.name = self._ui.name.text()
        self._surface.field = self._ui.field.currentData()
        self._surface.fieldComponent = self._ui.fieldComponent.currentData()
        self._surface.isoValues = self._ui.isoValues.text().strip()
        self._surface.surfacePerValue = self._ui.surfacesPerValue.value()
        self._surface.spacing = self._ui.spacing.text().strip()

        self.accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        self.reject()

    async def _valid(self) -> bool:
        name = self._ui.name.text()
        if ScaffoldsDB().nameDuplicates(self._surface.uuid, name):
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Surface Name already exists.'))
            return False

        strings = self._ui.isoValues.text().split()

        if not strings:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('No value for Iso-Values'))
            return False

        for s in self._ui.isoValues.text().split():
            try:
                float(s)
            except ValueError:
                await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                 self.tr('Invalid value for Iso-Values'))
                return False

        try:
            if float(self._ui.spacing.text()) <= 0:
                raise ValueError
        except ValueError:
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Spacing value should be greater than zero'))
            return False

        # W1-E (C-13): nan/inf pass float() but fail xs:double, so the save
        # failed silently; check a staged copy (finite values, schema) too.
        import dataclasses
        draft = dataclasses.replace(
            self._surface, name=name,
            field=self._ui.field.currentData() or self._surface.field,
            fieldComponent=self._ui.fieldComponent.currentData() or self._surface.fieldComponent,
            isoValues=self._ui.isoValues.text().strip(),
            surfacePerValue=self._ui.surfacesPerValue.value(),
            spacing=self._ui.spacing.text().strip())
        errors = ScaffoldsDB().scaffoldErrors(draft)
        if errors:
            await AsyncMessageBox().critical(self, self.tr('Input Error'), '\n'.join(errors))
            return False

        return True

    def _fieldChanged(self, index):
        field: Field = self._ui.field.currentData()

        if field.type == FieldType.VECTOR:
            self._ui.fieldComponent.setEnabled(True)
        else:
            self._ui.fieldComponent.setEnabled(False)
        self._showComponent()

    # GW.6-D (scaffolds/03_isoSurface, 2026-12-07): progressive disclosure. Component is a row only for a
    # vector field and Spacing only when Surfaces per value > 1; both are hidden, not greyed, and both keep
    # their value (the Save path reads them whatever their visibility, as before).
    def _gw6dRows(self):
        self._ui.computeRange.setAutoDefault(False)
        # direct (synchronous) connection: the row follows the spin box at once, with or without the
        # qasync loop that runs the older async slot
        self._ui.surfacesPerValue.valueChanged.connect(self._showSpacing)
        self._showComponent()
        self._showSpacing(self._ui.surfacesPerValue.value())

    def _showComponent(self):
        field = self._ui.field.currentData()
        self._ui.fieldForm.setRowVisible(self._ui.fieldComponent,
                                         field is not None and field.type == FieldType.VECTOR)

    def _showSpacing(self, value):
        self._ui.isoForm.setRowVisible(self._ui.spacing, value > 1)


async def _fieldPointRange(timeValue: float, field: Field, fieldComponent: VectorComponent):
    """(min, max) of ``field``'s point values at ``timeValue`` (a vector: its
    magnitude or one component), from volume_ops request field.range."""
    from foamflow.volume_ops import client, scaffold_ops
    component = None
    if field.type == FieldType.VECTOR:
        component = {VectorComponent.X: 0, VectorComponent.Y: 1,
                     VectorComponent.Z: 2}.get(fieldComponent, 'magnitude')
    from foamflow.services.results import result_files
    caseRoot = result_files.case_root()
    _block, ref = await scaffold_ops.holdTime(caseRoot, timeValue)
    try:
        value = (await client.request('field.range', {'field': getSolverFieldName(field),
                                                      'component': component, 'points': True}, ref)).value
    finally:
        client.release(ref)
    return float(value['min']), float(value['max'])

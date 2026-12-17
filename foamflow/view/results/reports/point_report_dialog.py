#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

logger = logging.getLogger(__name__)

import math
import uuid
# W2-A: case paths, the parallel environment and the dict come from report_runner
from typing import Optional

import qasync
from PySide6.QtWidgets import QDialog

from foamflow.base.constants import VectorComponent, FieldType
from foamflow.base.field import CollateralField, SpecieField, UserScalarField, Field
from foamflow.core_utils.collateral_fields import collateralFieldDict
from foamflow.openfoam.solver_field import getSolverFieldName, getSolverComponentName
# W2-A: case paths, the parallel environment and the dict come from report_runner
from foamflow_core.mesh import Bounds
from foamflow.view.results.reports.report_runner import ReportError, errorText, formatValue, runReport
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from widgets.rendering.point_widget import PointWidget
from widgets.selector_dialog import SelectorDialog

from foamflow.app import app
from foamflow.coredb import coredb, coredb_reader
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.mesh import volume_locate
# W2-A: case paths, the parallel environment and the dict come from report_runner
# W2-A: case paths, the parallel environment and the dict come from report_runner
from foamflow.services.results.active_pick_service import ActivePickService
# W2-A: the report dict goes through report_runner.runReport (standalone contract)
from foamflow.openfoam.function_objects.components import foComponentsReport
from foamflow.openfoam.function_objects.mag import foMagReport
from foamflow.openfoam.function_objects.patch_probes import foPatchProbesReport
from foamflow.openfoam.function_objects.probes import foProbesReport
# W2-A: report_runner parses the probe file with the W2-B reader (readPostFile)
from foamflow.view.results.reports import report_units
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox, connectFieldsToComponents
from .point_report_dialog_ui import Ui_PointReportDialog


def _getRegionForPoint(coordinate: [float, float, float]) -> Optional[str]:
    """``_getRegionForPointAsync`` for callers with no event loop (scripts, tests).
    R11.14 A2.4 P4 (FF-1115w): no point test runs on the GUI thread any more."""
    regions = coredb.CoreDB().getRegions() if app.internalMeshActorsLoaded() else ()
    return volume_locate.regionForPointNow(coordinate, regions)


async def _getRegionForPointAsync(coordinate: [float, float, float]) -> Optional[str]:
    """The region whose mesh holds ``coordinate``: the ``locate.point`` request
    where the mesh is held (R11.14 A2.4 P4; FRZ-01 kept it off the GUI thread)."""
    regions = coredb_reader.CoreDBReader().getRegions() if app.internalMeshActorsLoaded() else ()
    return await volume_locate.regionForPoint(coordinate, regions)


class PointReportDialog(QDialog):
    TEXT_FOR_NONE_BOUNDARY = 'None'

    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_PointReportDialog()
        self._ui.setupUi(self)

        self._snapOntoBoundary = None
        self._lastRows = []

        self._renderingView = ActivePickService().view()
        self._bounds = (Bounds(*self._renderingView.getBounds())
                        if self._renderingView is not None else None)
        self._pointWidget = (PointWidget(self._renderingView)
                             if self._renderingView is not None else None)

        loadFieldsComboBox(self._ui.field)

        if self._pointWidget is not None:
            self._pointWidget.outlineOff()
            self._pointWidget.setBounds(self._bounds)
            self._pointWidget.pointMoved.connect(self._pointMoved)
        self.finished.connect(self._cleanupPointWidget)

        self._connectSignalsSlots()
        attachExportButtons(self, self._ui.horizontalLayout_2,
                            self.tr('Export Point Report'),
                            self._exportHeaders, self._exportRows)

        self._load()

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectSnapOntoBoundary)
        self._ui.coordinateX.editingFinished.connect(self._movePointWidget)
        self._ui.coordinateY.editingFinished.connect(self._movePointWidget)
        self._ui.coordinateZ.editingFinished.connect(self._movePointWidget)
        self._ui.compute.clicked.connect(self._compute)
        self._ui.close.clicked.connect(self._accept)

        connectFieldsToComponents(self._ui.field, self._ui.fieldComponent)

    def _load(self):
        self._ui.coordinateX.setText('0')
        self._ui.coordinateY.setText('0')
        self._ui.coordinateZ.setText('0')

        self._setSnapOntoBoundary(None)

        self._movePointWidget()
        if self._pointWidget is not None:
            self._pointWidget.on()

    @qasync.asyncSlot()
    async def _accept(self):
        self.accept()

    def _cleanupPointWidget(self, *_):
        if self._pointWidget is not None:
            self._pointWidget.close()
            self._pointWidget = None

    def _pointMoved(self, point):
        self._ui.coordinateX.setText(f'{point[0]:.9g}')
        self._ui.coordinateY.setText(f'{point[1]:.9g}')
        self._ui.coordinateZ.setText(f'{point[2]:.9g}')

    def _setSnapOntoBoundary(self, bcid):
        self._snapOntoBoundary = bcid
        if bcid is None:
            self._ui.snapOntoBoundary.setText(self.TEXT_FOR_NONE_BOUNDARY)
        else:
            self._ui.snapOntoBoundary.setText(BoundaryDB.getBoundaryText(bcid))

    def _selectSnapOntoBoundary(self):
        self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                      BoundaryDB.getBoundarySelectorItems(), self.TEXT_FOR_NONE_BOUNDARY)
        self._dialog.accepted.connect(self._snapOntoBoundaryChanged)
        self._dialog.open()

    def _snapOntoBoundaryChanged(self):
        self._setSnapOntoBoundary(self._dialog.selectedItem())

    def _movePointWidget(self):
        if self._pointWidget is None or self._bounds is None:
            return
        try:
            point = (
                float(self._ui.coordinateX.text()),
                float(self._ui.coordinateY.text()),
                float(self._ui.coordinateZ.text())
            )

            if self._bounds.includes(point):
                self._pointWidget.setPosition(*point)
                self._pointWidget.on()
            else:
                self._pointWidget.off()

        except Exception:
            logger.exception('Failed to parse point coordinates for point widget')
            self._pointWidget.off()

    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        self._ui.compute.setEnabled(False)

        field: Field = self._ui.field.currentData()
        fieldComponent: VectorComponent = self._ui.fieldComponent.currentData()

        coordinate = _parseCoordinate(self._ui.coordinateX.text(),
                                      self._ui.coordinateY.text(),
                                      self._ui.coordinateZ.text())  # None: not a number

        rname = await _getRegionForPointAsync(coordinate) if coordinate is not None else None
        if rname is None:
            self._refusedBeforeRun()   # P3 REP-10: no stale value under the refusal
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), self._noRegionMessage() if coordinate is not None else self._coordinateMessage())
            return

        seed = str(uuid.uuid4())

        foName = f'delete_me_{seed}_point'

        functions = {}
        solverFieldName = getSolverFieldName(field)

        if isinstance(field, CollateralField):
            functions.update(collateralFieldDict([field], [rname]))  # FO for generating the collateral field

        elif isinstance(field, SpecieField):
            if field.codeName not in MaterialDB.getSpecies(RegionDB.getMaterial(rname)):
                await AsyncMessageBox().information(self, self.tr("Input Error"),
                                                    self.tr("The region where the material is configured does not contain selected surface."))
                self._ui.compute.setEnabled(True)
                return

        elif isinstance(field, UserScalarField):
            if rname != UserDefinedScalarsDB.getRegion(field.codeName):
                await AsyncMessageBox().information(self, self.tr("Input Error"),
                                                    self.tr("The region where the scalar field is configured does not contain selected surface."))
                self._ui.compute.setEnabled(True)
                return

        if field.type == FieldType.SCALAR:
            reportFieldName = solverFieldName

        else:  # FieldType.VECTOR
            if fieldComponent == VectorComponent.MAGNITUDE:
                functions['mag1'] = foMagReport(solverFieldName, rname)
            else:
                functions['components1'] = foComponentsReport(solverFieldName, rname)

            reportFieldName = getSolverComponentName(field, fieldComponent)

        self._ui.resultValue.setText('Calculating...')

        if self._snapOntoBoundary:
            boundary = BoundaryDB.getBoundaryName(self._snapOntoBoundary)
            functions[foName] = foPatchProbesReport(boundary, reportFieldName, coordinate, rname)
        else:
            functions[foName] = foProbesReport(reportFieldName, coordinate, rname)

        progressDialog = ProgressDialog(self, self.tr('Point Report'), openDelay=500)
        progressDialog.setLabelText(self.tr('Generating Report...'))
        progressDialog.open()

        try:
            # GFX-020/021: the standalone contract writes the dict OpenFOAM 13 runs, and
            # only what THIS run of `foName` wrote is read (a stale file never counts).
            output = await runReport(functions, foName)
            value = self._probeValue(output, reportFieldName)
        except Exception as e:
            if not isinstance(e, ReportError):
                logger.exception('point report failed')
            progressDialog.abort(self.tr('Computing failed'))
            self._ui.resultValue.setText('')
            self._lastRows = []
            self._ui.compute.setEnabled(True)
            await AsyncMessageBox().warning(self, self.tr('Computing failed'), errorText(e))
            return

        # D-27: the value stays a float so the export precision applies
        # GH U-2: shown by the display rule (kinematic pressure in Pa, °C ...)
        display = report_units.pointDisplay(reportFieldName, rname)
        value = report_units.shown(value, display)
        self._ui.resultValue.setText(report_units.withUnit(formatValue(value), display))
        self._ui.resultValue.setToolTip(display.tooltip)
        self._lastRows = [[coordinate[0], coordinate[1], coordinate[2],
                           field.text,
                           getattr(fieldComponent, 'name', str(fieldComponent)),
                           self._ui.snapOntoBoundary.text(),
                           value, display.unit]]

        progressDialog.finish(self.tr('Calculation Completed'))

        self._ui.compute.setEnabled(True)

    @staticmethod
    def _probeValue(output, fieldName) -> float:
        """Probe 0's value at the latest time (W2-B column `0`; a vector is `0_x..`).

        A location in no cell is skipped by OpenFOAM with a warning and leaves a
        sentinel or no column; that is an error to show, never the answer.

        A patch probe (snap onto boundary) samples the nearest face of the patch
        and is named the same way.
        """
        row = output.lastRow(fieldName)
        if '0' not in row.index:
            raise ReportError(f'{fieldName}: the probe wrote no value for the point '
                              f'(columns {list(row.index)}); check the point is inside the mesh.')
        value = float(row['0'])
        if not math.isfinite(value) or abs(value) >= 1e300:
            raise ReportError(f'{fieldName}: OpenFOAM found no cell or face for the point '
                              f'(value {value!r}); move the point inside the mesh or boundary.')
        return value

    def _exportHeaders(self):
        """Columns of the export; x/y/z and value are floats (D-27)."""
        return ['x', 'y', 'z', 'field', 'component', 'boundary', 'value', 'unit']

    def _exportRows(self):
        """The last computed row, or nothing after a failed Compute."""
        return list(self._lastRows)

    def applyReportDefinitionOptions(self, options: dict):
        for key, widget in (('x', self._ui.coordinateX),
                            ('y', self._ui.coordinateY),
                            ('z', self._ui.coordinateZ)):
            if key in options:
                widget.setText(str(options[key]))
        self._setSnapOntoBoundary(options.get('snapBoundary') or None)
        self._setFieldCombo(self._ui.field, options.get('fieldCategory'),
                            options.get('fieldCodeName'))
        component = options.get('fieldComponent')
        if component:
            self._setComboByName(self._ui.fieldComponent, component)
        self._movePointWidget()

    def reportDefinitionOptions(self) -> dict:
        field: Field = self._ui.field.currentData()
        component = self._ui.fieldComponent.currentData()
        return {
            'x': self._ui.coordinateX.text(),
            'y': self._ui.coordinateY.text(),
            'z': self._ui.coordinateZ.text(),
            'snapBoundary': self._snapOntoBoundary or '',
            'fieldCategory': getattr(getattr(field, 'category', None), 'value', ''),
            'fieldCodeName': getattr(field, 'codeName', ''),
            'fieldComponent': getattr(component, 'name', str(component)),
        }

    @staticmethod
    def _setFieldCombo(combo, category, codeName):
        if not category or not codeName:
            return
        for i in range(combo.count()):
            field = combo.itemData(i)
            if (getattr(getattr(field, 'category', None), 'value', '') == category
                    and getattr(field, 'codeName', '') == codeName):
                combo.setCurrentIndex(i)
                return

    @staticmethod
    def _setComboByName(combo, name):
        for i in range(combo.count()):
            data = combo.itemData(i)
            if getattr(data, 'name', str(data)) == name:
                combo.setCurrentIndex(i)
                return

    def _noRegionMessage(self):
        # With no mesh actors loaded _getRegionForPoint walks nothing; say so (FF-H1047).
        if not app.internalMeshActorsLoaded():
            return self.tr('No mesh loaded. Open or load a mesh first.')
        return self.tr('The point is not in the mesh.')

    def _coordinateMessage(self):
        # W2-H: a blank or non-numeric coordinate is refused before any compute.
        return self.tr('Enter a finite number for each of X, Y and Z.')


def _parseCoordinate(x: str, y: str, z: str) -> Optional[list]:
    """The three coordinate texts as floats, or None if any is not a finite number."""
    try:
        values = [float(x), float(y), float(z)]
    except (TypeError, ValueError):
        return None
    return values if all(math.isfinite(v) for v in values) else None


from foamflow.coredb.material_db import MaterialDB  # noqa: E402


# W4 D-1 (S-OVR): Compute refuses while the solver runs on this case -- the
# rule results().reports.compute applies (results_api._base.refuse_if_solver_running).
from foamflow.view.results.reports.d1_guard import guardComputeSlot  # noqa: E402

guardComputeSlot(PointReportDialog, '_compute', 'point report')

# W4 REP D-1: a report dialog offers static pressure p next to p_rgh.
from foamflow.view.widgets.post_field_selector import loadReportFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811


# P3 REP-10 (label): after the "point is not in the mesh" refusal the result
# label kept the .ui placeholder 0 (or the previous value), read as a result.
def _refusedBeforeRun(self):
    """Compute was refused before any run: re-enable it and clear the shown value."""
    self._ui.compute.setEnabled(True)
    self._ui.resultValue.setText('-')
    self._lastRows = []


PointReportDialog._refusedBeforeRun = _refusedBeforeRun


# ---------------------------------------------------------------------------
# FF-0464 (step 4 S4, 2026-11-20): Compute runs the operation results.reports.compute
# while the command layer serves the FoamFlow window (one code path with the
# Quantities page and a script); the dialog's own body is kept as _computeLocal and
# runs only without it.  The point's region is still looked up here first, so the
# "not in the mesh" refusal and its cleared value stay the dialog's.  The D-1 guard
# wraps the routed slot.  Appended at the end: the lines above are register-cited
# (FF-H712).
from foamflow.view.results.reports.surface_report_dialog import (  # noqa: E402
    computeThroughOperation, operationErrorText, reportCommandsServe, resultNumber)

_computeGuardedLocal = PointReportDialog._compute
PointReportDialog._computeLocal = _computeGuardedLocal.__wrapped__   # the D-1 guard and the own body


async def _computeThroughOperation(self):
    saveReportDefinitionOptions(self)
    self._ui.compute.setEnabled(False)
    field = self._ui.field.currentData()
    fieldComponent = self._ui.fieldComponent.currentData()
    coordinate = _parseCoordinate(self._ui.coordinateX.text(),
                                  self._ui.coordinateY.text(),
                                  self._ui.coordinateZ.text())  # None: not a number
    rname = await _getRegionForPointAsync(coordinate) if coordinate is not None else None
    if rname is None:
        self._refusedBeforeRun()
        await AsyncMessageBox().information(
            self, self.tr('Input Error'),
            self._noRegionMessage() if coordinate is not None else self._coordinateMessage())
        return
    reportFieldName = (getSolverFieldName(field) if field.type == FieldType.SCALAR
                       else getSolverComponentName(field, fieldComponent))
    self._ui.resultValue.setText('Calculating...')
    progressDialog = ProgressDialog(self, self.tr('Point Report'), openDelay=500)
    progressDialog.setLabelText(self.tr('Generating Report...'))
    progressDialog.open()
    try:
        result = await computeThroughOperation('point', self.reportDefinitionOptions())
        value = resultNumber(result, 0, 1)
    except Exception as e:
        if not isinstance(e, ReportError):
            logger.info('point report refused: %s', e)
        progressDialog.abort(self.tr('Computing failed'))
        self._ui.resultValue.setText('')
        self._lastRows = []
        self._ui.compute.setEnabled(True)
        await AsyncMessageBox().warning(self, self.tr('Computing failed'), operationErrorText(e))
        return
    # the operation's value is already shown by the display rule; its unit and
    # tooltip are the same rule's
    display = report_units.pointDisplay(reportFieldName, rname)
    self._ui.resultValue.setText(report_units.withUnit(formatValue(value), display))
    self._ui.resultValue.setToolTip(display.tooltip)
    self._lastRows = [[coordinate[0], coordinate[1], coordinate[2],
                       field.text,
                       getattr(fieldComponent, 'name', str(fieldComponent)),
                       self._ui.snapOntoBoundary.text(),
                       value, display.unit]]
    progressDialog.finish(self.tr('Calculation Completed'))
    self._ui.compute.setEnabled(True)


async def _computeRouted(self, *_signalArgs):
    if not reportCommandsServe():
        return await PointReportDialog._computeLocal(self)
    return await _computeThroughOperation(self)


_computeRouted.__name__ = '_compute'
_computeRouted.__wrapped__ = _computeGuardedLocal
PointReportDialog._compute = qasync.asyncSlot()(_computeRouted)
guardComputeSlot(PointReportDialog, '_compute', 'point report')


# GW.6 lane E (widget audit 2026-12-07, results/03, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(PointReportDialog)


# R11.14 lane E (FF-1114h): the field list of this Results report is the foamPostProcess one (+ sigmaEq and the
# sigma components of a solidDisplacement region).  Appended so no register-cited line moves.
from foamflow.view.widgets.post_field_selector import loadPostProcessReportFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811


# ==== R11.14 win tail block: "cells still loading" instead of a read in the window ==================
# Appended so no register-cited line moves.  Server mode: while the data server still reads the cells
# and no volume is held for the region, ``volume_locate.regionForPoint`` answers None and records why;
# the "no region" message then says to try again (nothing reads the cells here).
_noRegionMessageNoLoading = PointReportDialog._noRegionMessage


def _noRegionMessageWithLoading(self):
    from foamflow.mesh import volume_locate as _vl
    if _vl.takeStillLoading():
        return self.tr(_vl.STILL_LOADING_TEXT)
    return _noRegionMessageNoLoading(self)


_noRegionMessageWithLoading.__name__ = '_noRegionMessage'
_noRegionMessageWithLoading.__wrapped__ = _noRegionMessageNoLoading
PointReportDialog._noRegionMessage = _noRegionMessageWithLoading
# ==== end of the R11.14 win tail block ==============================================================

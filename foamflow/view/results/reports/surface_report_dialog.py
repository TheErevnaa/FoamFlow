#!/usr/bin/env python
# -*- coding: utf-8 -*-

# W2-A: case paths, the parallel environment and the dict come from report_runner
import uuid
# W2-A: case paths, the parallel environment and the dict come from report_runner

import qasync
from PySide6.QtWidgets import QDialog

# W2-A: case paths, the parallel environment and the dict come from report_runner
from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow.view.results.reports.report_runner import ReportError, errorText, firstValue, formatValue, runReport
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog
from widgets.selector_dialog import SelectorDialog, SelectorItem

from foamflow.base.constants import FieldType, VectorComponent
from foamflow.base.field import VELOCITY, CollateralField, Field, SpecieField, UserScalarField
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.core_utils.collateral_fields import collateralFieldDict
import logging
# W2-A: case paths, the parallel environment and the dict come from report_runner
from foamflow.openfoam.function_objects.surface_field_value import sampledSurfaceRefusal, singleValueSurfaceReportTypes  # noqa: E501 AK P303
from foamflow.openfoam.function_objects.components import foComponentsReport
from foamflow.openfoam.function_objects.mag import foMagReport
from foamflow.openfoam.function_objects.surface_field_value import (SurfaceReportType, foSurfaceFieldValueReport,
                                                                    foSurfaceFieldValueSampledReport)
from foamflow.openfoam.function_objects.scaffold_sampled_surface import isScaffoldReportable, scaffoldSampledSurface
logger = logging.getLogger(__name__)
from foamflow.openfoam.solver_field import getSolverComponentName, getSolverFieldName
from foamflow.view.results.reports import report_units
from foamflow.view.results.reports.report_export import attachExportButtons
from foamflow.view.results.reports.report_definition_adapter import saveReportDefinitionOptions
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox, connectFieldsToComponents

from .surface_report_dialog_ui import Ui_SurfaceReportDialog


class SurfaceReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_SurfaceReportDialog()
        self._ui.setupUi(self)

        self._surface = None
        self._lastRows = []

        for t in singleValueSurfaceReportTypes():  # AK P303: this dialog shows one value per surface
            text: str = MonitorDB.surfaceReportTypeToText(t) or ''
            self._ui.reportType.addItem(text, t)

        loadFieldsComboBox(self._ui.field)

        self._ui.field.setCurrentIndex(0)

        field: Field = self._ui.field.currentData()
        if field.type == FieldType.VECTOR:
            self._ui.fieldComponent.setEnabled(True)
            self._ui.fieldComponent.setCurrentIndex(0)
        else:
            self._ui.fieldComponent.setEnabled(False)

        self._connectSignalsSlots()
        attachExportButtons(self, self._ui.horizontalLayout_2,
                            self.tr('Export Surface Report'),
                            self._exportHeaders, self._exportRows)

        self._load()

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectSurface)
        self._ui.reportType.currentIndexChanged.connect(self._updateInputFields)
        self._ui.field.currentIndexChanged.connect(self._updateInputFields)
        self._ui.compute.clicked.connect(self._compute)
        self._ui.close.clicked.connect(self._accept)

        connectFieldsToComponents(self._ui.field, self._ui.fieldComponent)

    def _load(self):
        pass

    @qasync.asyncSlot()
    async def _accept(self):
        self.accept()

    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        self._ui.compute.setEnabled(False)

        reportType: SurfaceReportType = self._ui.reportType.currentData()

        field: Field = self._ui.field.currentData()
        fieldComponent: VectorComponent = self._ui.fieldComponent.currentData()

        if refusal := self._inputRefusal(reportType):
            await AsyncMessageBox().information(self, self.tr("Input Error"), refusal)
            self._ui.compute.setEnabled(True)
            return

        kind, ident = self._surface
        if kind == 'boundary':
            rname = BoundaryDB.getBoundaryRegion(ident)
        else:
            # A scaffold cut spans the internal mesh; report against the first
            # region (single-region cases). Multi-region selection is a TODO.
            regions = CoreDBReader().getRegions()
            rname = regions[0] if regions else ''

        seed = self._seed = uuidToNnstr(uuid.uuid4())

        foName = f'delete_me_{seed}_surface'

        functions = self._functions = {}

        reportFieldName = None
        if reportType == SurfaceReportType.MASS_FLOW_RATE:
            solverFieldName = 'phi'
            functions[foName] = self._makeReport(solverFieldName, reportType, rname)

        elif reportType == SurfaceReportType.VOLUME_FLOW_RATE:
            solverFieldName = 'U'
            functions[foName] = self._makeReport(solverFieldName, reportType, rname)

        else:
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

            reportFieldName = solverFieldName
            if field.type == FieldType.SCALAR:
                functions[foName] = self._makeReport(solverFieldName, reportType, rname)

            else:  # FieldType.VECTOR
                if fieldComponent == VectorComponent.MAGNITUDE:
                    functions['mag1'] = foMagReport(solverFieldName, rname)
                else:
                    functions['components1'] = foComponentsReport(solverFieldName, rname)

                solverComponentName = getSolverComponentName(field, fieldComponent)
                reportFieldName = solverComponentName
                functions[foName] = self._makeReport(solverComponentName, reportType, rname)

        progressDialog = ProgressDialog(self, self.tr('Surface Report'), openDelay=500)
        progressDialog.setLabelText(self.tr('Generating Report...'))
        progressDialog.open()

        try:
            # GFX-020/021: the standalone contract writes the dict OpenFOAM 13 runs, and
            # only what THIS run of `foName` wrote is read (a stale file never counts).
            output = await runReport(functions, foName)
            value = firstValue(output.lastRow('surfaceFieldValue.dat'))
        except Exception as e:
            if not isinstance(e, ReportError):
                logger.exception('surface report failed')
            progressDialog.abort(self.tr('Computing failed'))
            self._ui.resultValue.setText('')
            self._lastRows = []
            self._ui.compute.setEnabled(True)
            await AsyncMessageBox().warning(self, self.tr('Computing failed'), errorText(e))
            return

        # D-27: the value stays a float so the export precision applies
        # GH U-2: shown by the display rule (kinematic pressure in Pa, °C ...)
        display = report_units.surfaceDisplay(reportType, reportFieldName or solverFieldName, rname)
        value = report_units.shown(value, display)
        self._ui.resultValue.setText(report_units.withUnit(formatValue(value), display))
        self._ui.resultValue.setToolTip(display.tooltip)
        self._lastRows = [[self._surfaceLabel(),
                           MonitorDB.surfaceReportTypeToText(reportType) or reportType.value,
                           field.text,
                           getattr(fieldComponent, 'name', str(fieldComponent)),
                           value, display.unit]]

        progressDialog.finish(self.tr('Calculation Completed'))

        self._ui.compute.setEnabled(True)

    def _inputRefusal(self, reportType):
        """Why Compute cannot run on the selection, or None (GFX-019; W1-A sampled gate)."""
        if not self._surface:
            return self.tr('Select Surface.')
        kind, ident = self._surface
        if kind == 'boundary':
            return None
        if ScaffoldsDB().findScaffold(ident) is None:
            return self.tr('The selected surface no longer exists. Select another one.')
        # a sampled cut carries no face flux: phi-weighted types are refused before writing
        refusal = sampledSurfaceRefusal(reportType, '') or (None if scaffoldSampledSurface(ScaffoldsDB().findScaffold(ident)) else 'this surface has no OpenFOAM sampled surface')  # R6 SURF-01
        if refusal:
            return (self.tr('This report type cannot run on this surface: ')
                    + refusal)
        return None

    def _scaffoldName(self, ident) -> str:
        """The scaffold's name, or a marker once it has been deleted (GFX-019)."""
        scaffold = ScaffoldsDB().findScaffold(ident)
        return scaffold.name if scaffold is not None else self.tr('(deleted surface)')

    def _exportHeaders(self):
        return ['surface', 'reportType', 'field', 'component', 'value', 'unit']

    def _exportRows(self):
        return list(self._lastRows)

    def _setSurface(self, surface):
        self._surface = surface; _offerRunnableTypes(self)   # the list holds only the types that run on this surface
        self._ui.surface.setText(self._surfaceLabel())

    def _surfaceLabel(self) -> str:
        if not self._surface:
            return ''
        kind, ident = self._surface
        if kind == 'boundary':
            return BoundaryDB.getBoundaryText(ident)
        return self._scaffoldName(ident)

    def _makeReport(self, fieldName, reportType, rname):
        """Build the surfaceFieldValue FO for the selected surface — a boundary
        patch, or a scaffold cut via an OpenFOAM sampledSurface."""
        kind, ident = self._surface
        if kind == 'boundary':
            return foSurfaceFieldValueReport(BoundaryDB.getBoundaryName(ident), fieldName, reportType, rname,
                                             **_absWeight(self._functions, reportType, self._seed, rname))
        scaffold = ScaffoldsDB().findScaffold(ident)  # Compute refused a deleted one
        sampled = scaffoldSampledSurface(scaffold)
        return foSurfaceFieldValueSampledReport(scaffold.name, sampled, fieldName,
                                                reportType, rname)

    def _selectSurface(self):
        items = [SelectorItem(item.label, item.text, ('boundary', item.data))
                 for item in BoundaryDB.getBoundarySelectorItems()]
        for scaffold in ScaffoldsDB().getScaffolds().values():
            if isScaffoldReportable(scaffold):
                items.append(SelectorItem(scaffold.name, scaffold.name,
                                          ('scaffold', scaffold.uuid)))
        self._dialog = SelectorDialog(self, self.tr("Select Surface"), self.tr("Select Surface"),
                                      items)
        self._dialog.accepted.connect(self._surfaceChanged)
        self._dialog.open()

    def _surfaceChanged(self):
        self._setSurface(self._dialog.selectedItem())

    def _updateInputFields(self):
        reportType: SurfaceReportType = self._ui.reportType.currentData()

        if reportType in [SurfaceReportType.MASS_FLOW_RATE, SurfaceReportType.VOLUME_FLOW_RATE]:
            self._ui.field.setEnabled(False)
            index = self._ui.field.findData(VELOCITY)
            self._ui.field.setCurrentIndex(index)

            self._ui.fieldComponent.setEnabled(False)
            index = self._ui.fieldComponent.findData(VectorComponent.MAGNITUDE)
            self._ui.fieldComponent.setCurrentIndex(index)

        else:
            self._ui.field.setEnabled(True)
            field: Field = self._ui.field.currentData()

            if field.type == FieldType.VECTOR:
                self._ui.fieldComponent.setEnabled(True)
            else:
                self._ui.fieldComponent.setEnabled(False)

    def applyReportDefinitionOptions(self, options: dict):
        kind = options.get('surfaceKind')
        ident = options.get('surfaceId')
        if kind and ident:
            if kind == 'scaffold':
                try:
                    ident = uuid.UUID(str(ident))
                except Exception:
                    pass
            self._setSurface((kind, ident))
        self._setComboByValue(self._ui.reportType, options.get('reportType'))
        self._setFieldCombo(self._ui.field, options.get('fieldCategory'),
                            options.get('fieldCodeName'))
        self._setComboByName(self._ui.fieldComponent,
                             options.get('fieldComponent'))
        self._updateInputFields()

    def reportDefinitionOptions(self) -> dict:
        field: Field = self._ui.field.currentData()
        component = self._ui.fieldComponent.currentData()
        kind, ident = self._surface if self._surface else ('', '')
        reportType = self._ui.reportType.currentData()
        return {
            'surfaceKind': kind,
            'surfaceId': str(ident),
            'reportType': getattr(reportType, 'value', str(reportType)),
            'fieldCategory': getattr(getattr(field, 'category', None), 'value', ''),
            'fieldCodeName': getattr(field, 'codeName', ''),
            'fieldComponent': getattr(component, 'name', str(component)),
        }

    @staticmethod
    def _setComboByValue(combo, value):
        if not value:
            return
        for i in range(combo.count()):
            data = combo.itemData(i)
            if getattr(data, 'value', str(data)) == value:
                combo.setCurrentIndex(i)
                return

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
        if not name:
            return
        for i in range(combo.count()):
            data = combo.itemData(i)
            if getattr(data, 'name', str(data)) == name:
                combo.setCurrentIndex(i)
                return


from foamflow.coredb.material_db import MaterialDB  # noqa: E402


# W4 D-1 (S-OVR): Compute refuses while the solver runs on this case -- the
# rule results().reports.compute applies (results_api._base.refuse_if_solver_running).
from foamflow.view.results.reports.d1_guard import guardComputeSlot  # noqa: E402

guardComputeSlot(SurfaceReportDialog, '_compute', 'surface report')

# W4 REP D-1: a report dialog offers static pressure p next to p_rgh.
from foamflow.view.widgets.post_field_selector import loadReportFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811


def _absWeight(functions, reportType, seed, rname) -> dict:
    """AK FU1: Mass-Weighted Average weights by |flux|; this adds the `mag` function
    object it reads (before the surface one) and returns the keyword that allows it."""
    from foamflow.services.results_api._quantity import absWeightCompanion
    return absWeightCompanion(functions, reportType, f'delete_me_{seed}', rname)


def _offerRunnableTypes(dialog) -> None:
    """The report types for the selected surface.  A scaffold is an OpenFOAM sampled
    surface and carries no face flux, so the flux-weighted types and the flow rates are
    not in its list (user rule 2026-11-13: offer only what works)."""
    combo = dialog._ui.reportType
    onScaffold = bool(dialog._surface) and dialog._surface[0] != 'boundary'
    wanted = [t for t in singleValueSurfaceReportTypes() if not (onScaffold and sampledSurfaceRefusal(t, ''))]
    if [combo.itemData(i) for i in range(combo.count())] == wanted:
        return
    current = combo.currentData()
    blocked = combo.blockSignals(True)
    combo.clear()
    for t in wanted:
        combo.addItem(MonitorDB.surfaceReportTypeToText(t) or '', t)
    combo.setCurrentIndex(wanted.index(current) if current in wanted else 0)
    combo.blockSignals(blocked)
    dialog._updateInputFields()


# ---------------------------------------------------------------------------
# FF-0464 (step 4 S4, 2026-11-20): Compute runs the operation results.reports.compute
# (the Results API's REP-11, the same planner and runner the Quantities page and a
# script use) while the command layer serves the FoamFlow window; the dialog's own
# body is kept as _computeLocal and runs only without it (no project open, no
# window attached to the command host, or inside an operation).  The D-1 guard
# wraps the routed slot.  The helpers below are shared by the volume, point, flux
# and force dialogs.  Appended at the end: the lines above are register-cited
# (FF-H712).
def reportCommandsServe() -> bool:
    """Compute runs through the operation: a project is open, the FoamFlow window is
    attached to the command host and no operation is running already."""
    try:
        from foamflow.commands import session
        from foamflow.commands.shell import host
        from foamflow.coredb import coredb
        return bool(coredb.loaded()) and host.attached('window') is not None and session().depth == 0
    except Exception:   # noqa: BLE001 - no command layer: the dialog's own body
        logger.debug('report dialog: the command layer is not usable', exc_info=True)
        return False


async def computeThroughOperation(kind: str, options: dict):
    """results.reports.compute of ``{'kind', 'options'}`` (the options the dialog
    saves), awaited to its ReportResult."""
    from foamflow.commands import session
    spec = {'kind': kind, 'options': {str(k): v for k, v in (options or {}).items() if v is not None}}
    return await session().call_async('results.reports.compute', {'id_or_spec': spec}, raw=True)


def operationErrorText(exc) -> str:
    """The reason a refused or failed operation gives (each refused field's message),
    as the dialogs show a failure."""
    from foamflow.commands import CommandError
    from foamflow.view.results.reports.report_runner import boundedText
    if isinstance(exc, CommandError):
        errors = (getattr(exc, 'details', None) or {}).get('errors') or ()
        text = '\n'.join(str(e.get('message')) for e in errors if isinstance(e, dict) and e.get('message'))
        return boundedText(text or exc.message or exc.code)
    return errorText(exc)


def resultNumber(result, row: int = -1, column: int = 1):
    """The value of a ReportResult cell, or ReportError with the result's notes when
    the report gave none (a surface, volume or point the run wrote no number for)."""
    import numbers
    try:
        value = result.rows[row][column]
    except (IndexError, TypeError):
        value = None
    if isinstance(value, numbers.Real) and not isinstance(value, bool):
        return float(value)
    notes = [str(n) for n in (result.notes or ()) if n]
    raise ReportError('\n'.join(notes) or f'the report gave no value ({value!r})')


def _surfaceReportFieldName(reportType, field, fieldComponent) -> str:
    """The field the classic body reads its display rule with (its reportFieldName)."""
    if reportType == SurfaceReportType.MASS_FLOW_RATE:
        return 'phi'
    if reportType == SurfaceReportType.VOLUME_FLOW_RATE:
        return 'U'
    if field.type == FieldType.SCALAR:
        return getSolverFieldName(field)
    return getSolverComponentName(field, fieldComponent)


_computeGuardedLocal = SurfaceReportDialog._compute
SurfaceReportDialog._computeLocal = _computeGuardedLocal.__wrapped__   # the D-1 guard and the own body


async def _computeThroughOperation(self):
    saveReportDefinitionOptions(self)
    self._ui.compute.setEnabled(False)
    reportType = self._ui.reportType.currentData()
    field = self._ui.field.currentData()
    fieldComponent = self._ui.fieldComponent.currentData()
    if refusal := self._inputRefusal(reportType):
        await AsyncMessageBox().information(self, self.tr("Input Error"), refusal)
        self._ui.compute.setEnabled(True)
        return
    kind, ident = self._surface
    if kind == 'boundary':
        rname = BoundaryDB.getBoundaryRegion(ident)
    else:
        regions = CoreDBReader().getRegions()
        rname = regions[0] if regions else ''
    progressDialog = ProgressDialog(self, self.tr('Surface Report'), openDelay=500)
    progressDialog.setLabelText(self.tr('Generating Report...'))
    progressDialog.open()
    try:
        result = await computeThroughOperation('surface', self.reportDefinitionOptions())
        value = resultNumber(result)            # the Total row: the surface's value, shown as displayed
    except Exception as e:
        if not isinstance(e, ReportError):
            logger.info('surface report refused: %s', e)
        progressDialog.abort(self.tr('Computing failed'))
        self._ui.resultValue.setText('')
        self._lastRows = []
        self._ui.compute.setEnabled(True)
        await AsyncMessageBox().warning(self, self.tr('Computing failed'), operationErrorText(e))
        return
    # the operation's value is already shown by the display rule (kinematic pressure
    # in Pa, the mass flow basis ...); the unit and its tooltip are the same rule's
    display = report_units.surfaceDisplay(reportType, _surfaceReportFieldName(reportType, field, fieldComponent),
                                          rname)
    self._ui.resultValue.setText(report_units.withUnit(formatValue(value), display))
    self._ui.resultValue.setToolTip(display.tooltip)
    self._lastRows = [[self._surfaceLabel(),
                       MonitorDB.surfaceReportTypeToText(reportType) or reportType.value,
                       field.text,
                       getattr(fieldComponent, 'name', str(fieldComponent)),
                       value, display.unit]]
    progressDialog.finish(self.tr('Calculation Completed'))
    self._ui.compute.setEnabled(True)


async def _computeRouted(self, *_signalArgs):
    if not reportCommandsServe():
        return await SurfaceReportDialog._computeLocal(self)
    return await _computeThroughOperation(self)


_computeRouted.__name__ = '_compute'
_computeRouted.__wrapped__ = _computeGuardedLocal
SurfaceReportDialog._compute = qasync.asyncSlot()(_computeRouted)
guardComputeSlot(SurfaceReportDialog, '_compute', 'surface report')


# GW.6 lane E (widget audit 2026-12-07, results/01, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(SurfaceReportDialog)


# R11.14 lane E (FF-1114h): the field list of this Results report is the foamPostProcess one (+ sigmaEq and the
# sigma components of a solidDisplacement region).  Appended so no register-cited line moves.
from foamflow.view.widgets.post_field_selector import loadPostProcessReportFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811

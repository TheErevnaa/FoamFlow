#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Flux report (R6-T8, Fluent 'Flux Reports' parity).

One click computes the flux (the surface sum of the flux field, phi by default)
through EVERY boundary via a surfaceFieldValue loop, shows a table with a net-imbalance row and
exports CSV / markdown / clipboard (R6-T9 export buttons).
"""
import logging
import uuid

import qasync
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from foamflow_core.natural_name_uuid import uuidToNnstr
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog

from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.services.results_api._quantity import carriesNoFlux, fluxColumnTitle
from foamflow.openfoam.function_objects.surface_field_value import (SurfaceReportType,
                                                                    foSurfaceFieldValueReport)
from foamflow.view.results.reports.report_runner import (ReportError, boundedText, errorText, firstValue,
                                                         formatValue, runReports)
from foamflow.view.results.reports.report_export import copyRows, exportRows
from foamflow.view.results.reports.report_definition_adapter import (
    saveReportDefinitionOptions)

logger = logging.getLogger(__name__)

# W2-A: every boundary's surfaceFieldValue runs in ONE standalone foamPostProcess
# (report_runner.runReports).  A boundary that wrote no value is shown as failed
# and named; the net imbalance is then withheld instead of summed over the rest.

class FluxReportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Flux Report (all boundaries)'))
        self.resize(520, 420)

        layout = QVBoxLayout(self)
        self._table = QTableWidget(0, 3)
        # GH UA U-3: the value column names what is summed (mass or volume
        # flux, from the field's dimensions); set again on every Compute
        self._valueTitle = self.tr('Flux')
        self._table.setHorizontalHeaderLabels(
            [self.tr('Region'), self.tr('Boundary'), self._valueTitle])
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)

        form = QFormLayout()
        self._field = QLineEdit('phi')
        self._field.setObjectName('field')
        form.addRow(self.tr('Flux field'), self._field)
        self._regionFilter = QLineEdit()
        self._regionFilter.setObjectName('regionFilter')
        self._regionFilter.setPlaceholderText(self.tr('empty = all regions'))
        form.addRow(self.tr('Region filter'), self._regionFilter)
        self._includeNet = QCheckBox(self.tr('Include net imbalance row'))
        self._includeNet.setObjectName('includeNet')
        self._includeNet.setChecked(True)
        form.addRow('', self._includeNet)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self._computeButton = QPushButton(self.tr('Compute'))
        self._computeButton.setObjectName('computeButton')
        self._computeButton.clicked.connect(self._compute)
        buttons.addWidget(self._computeButton)
        copyButton = QPushButton(self.tr('Copy'))
        copyButton.setObjectName('initCopyButton')
        copyButton.clicked.connect(self._copy)
        buttons.addWidget(copyButton)
        csvButton = QPushButton(self.tr('Export CSV'))
        csvButton.setObjectName('initCsvButton')
        csvButton.clicked.connect(lambda: self._export('csv'))
        buttons.addWidget(csvButton)
        mdButton = QPushButton(self.tr('Export Markdown'))
        mdButton.setObjectName('initMdButton')
        mdButton.clicked.connect(lambda: self._export('md'))
        buttons.addWidget(mdButton)
        buttons.addStretch()
        closeButton = QPushButton(self.tr('Close'))
        closeButton.setObjectName('initCloseButton')
        closeButton.clicked.connect(self.reject)
        buttons.addWidget(closeButton)
        layout.addLayout(buttons)

        self._rows = []     # (region, boundary, value or None, error or None)

    # ------------------------------------------------------------------ #
    @qasync.asyncSlot()
    async def _compute(self):
        saveReportDefinitionOptions(self)
        self._computeButton.setEnabled(False)
        seed = uuidToNnstr(uuid.uuid4())

        boundaries = []     # (bcid, rname, name); selector item.data is the bcid
        regionFilter = self._regionFilter.text().strip()
        for item in BoundaryDB.getBoundarySelectorItems():
            bcid = item.data
            if carriesNoFlux(bcid):     # W4: an empty patch carries no flux (the planner's rule)
                continue
            rname = BoundaryDB.getBoundaryRegion(bcid)
            name = BoundaryDB.getBoundaryName(bcid)
            if regionFilter and rname != regionFilter:
                continue
            boundaries.append((bcid, rname, name))
        if boundaries:
            self._updateValueTitle(boundaries[0][1])

        functions = {}
        names = {}
        for i, (bcid, rname, name) in enumerate(boundaries):
            foName = f'delete_me_{seed}_flux{i}'
            functions[foName] = foSurfaceFieldValueReport(
                name, self._field.text().strip() or 'phi',
                SurfaceReportType.MASS_FLOW_RATE, rname)
            names[foName] = (rname, name)

        if not functions:
            await AsyncMessageBox().information(self, self.tr('Flux Report'),
                                                self.tr('No boundaries found.'))
            self._computeButton.setEnabled(True)
            return

        progressDialog = ProgressDialog(self, self.tr('Flux Report'), openDelay=500)
        progressDialog.setLabelText(self.tr('Computing fluxes for {} boundaries...')
                                    .format(len(functions)))
        progressDialog.open()

        self._rows = []
        try:
            # GFX-020/021: one standalone run (v13 dict: direct entries, no onEnd);
            # each boundary is read only from what THIS run wrote for it.
            outputs = await runReports(functions, list(functions))
        except Exception as e:
            if not isinstance(e, ReportError):
                logger.exception('flux report failed')
            progressDialog.abort(self.tr('Computing failed'))
            self._fillTable()
            self._computeButton.setEnabled(True)
            await AsyncMessageBox().warning(self, self.tr('Computing failed'), errorText(e))
            return

        for foName, (rname, name) in names.items():
            try:
                value, error = firstValue(outputs[foName].lastRow('surfaceFieldValue.dat')), None
            except Exception as e:     # this boundary only; the others stand
                value, error = None, str(e)
            self._rows.append((rname or 'default', name, value, error))

        self._fillTable()
        progressDialog.finish(self.tr('Calculation Completed'))
        self._computeButton.setEnabled(True)

        failed = self._failedRows()
        if failed:
            # a boundary without a value is named, and the net is not computed over it
            await AsyncMessageBox().warning(
                self, self.tr('Flux Report'),
                boundedText(self.tr('No flux was computed for {} boundaries; the net imbalance '
                                    'of their region is not shown:\n').format(len(failed))
                            + '\n'.join(f'{rname}/{name}: {error}' for rname, name, _, error in failed)))

    def _updateValueTitle(self, rname):
        """'Mass flux [kg/s]' / 'Volume flux [m³/s]' / 'Sum of <field>' from the
        dimensions of the flux field the dialog sums."""
        field = self._field.text().strip() or 'phi'
        try:
            self._valueTitle = fluxColumnTitle(field, rname or '')
        except Exception:
            logger.warning('flux report: no unit for %s', field, exc_info=True)
            self._valueTitle = self.tr('Sum of {}').format(field)
        self._table.setHorizontalHeaderLabels(
            [self.tr('Region'), self.tr('Boundary'), self._valueTitle])

    def _failedRows(self):
        return [row for row in sorted(self._rows) if row[2] is None]

    def _regions(self):
        return sorted({rname for rname, _, _, _ in self._rows})

    def _net(self, rname=None):
        """The net imbalance of ``rname`` (every row when None), or None when any
        of its boundaries has no value (never a partial sum).

        GFX-FU-019: each region conserves mass on its own, so the dialog shows one
        net per region; a sum over regions could cancel two imbalances, and a solid
        region without ``phi`` voided the fluid's net."""
        rows = [row for row in self._rows if rname is None or row[0] == rname]
        if not rows or any(value is None for _, _, value, _ in rows):
            return None
        return sum(value for _, _, value, _ in rows)

    def _fillTable(self):
        rows = sorted(self._rows)
        regions = self._regions() if rows and self._includeNet.isChecked() else []
        self._table.setRowCount(len(rows) + len(regions))
        for r, (rname, name, value, error) in enumerate(rows):
            self._table.setItem(r, 0, QTableWidgetItem(rname))
            self._table.setItem(r, 1, QTableWidgetItem(name))
            item = QTableWidgetItem(self.tr('failed') if value is None else formatValue(value))
            if error:
                item.setToolTip(boundedText(error, 600))
            self._table.setItem(r, 2, item)
        for r, rname in enumerate(regions, len(rows)):
            net = self._net(rname)
            self._table.setItem(r, 0, QTableWidgetItem(rname))
            self._table.setItem(r, 1, QTableWidgetItem(self.tr('NET (imbalance)')))
            self._table.setItem(r, 2, QTableWidgetItem(
                self.tr('incomplete') if net is None else formatValue(net)))

    # ------------------------------------------------------------------ #
    def _exportRows(self):
        """Region, boundary, flux as a float (D-27; None for a failed boundary)."""
        rows = [[rname, name, value] for rname, name, value, _ in sorted(self._rows)]
        if rows and self._includeNet.isChecked():
            rows.extend([rname, 'NET', self._net(rname)] for rname in self._regions())
        return rows

    def _copy(self):
        copyRows(['region', 'boundary', self._valueTitle], self._exportRows())

    def _export(self, kind):
        if not self._rows:
            return
        exportRows(self, self.tr('Export Flux Report'),
                   ['Region', 'Boundary', self._valueTitle],
                   self._exportRows(), kind)

    def applyReportDefinitionOptions(self, options: dict):
        self._field.setText(str(options.get('field', 'phi') or 'phi'))
        self._regionFilter.setText(str(options.get('region', '') or ''))
        self._includeNet.setChecked(str(options.get('includeNet', True)).strip().lower() in _TRUE)

    def reportDefinitionOptions(self) -> dict:
        return {
            'field': self._field.text().strip() or 'phi',
            'region': self._regionFilter.text().strip(),
            'includeNet': self._includeNet.isChecked(),
        }

# Saved options come back as strings: bool('False') is True (WP-F integration).
_TRUE = ('true', '1', 'yes', 'on')


# W4 D-1 (S-OVR): Compute refuses while the solver runs on this case -- the
# rule results().reports.compute applies (results_api._base.refuse_if_solver_running).
from foamflow.view.results.reports.d1_guard import guardComputeSlot  # noqa: E402

guardComputeSlot(FluxReportDialog, '_compute', 'flux report')


# ---------------------------------------------------------------------------
# FF-0464 / FF-0452 (step 4 S4, 2026-11-20): Compute runs the operation
# results.reports.compute while the command layer serves the FoamFlow window (one
# code path with the Quantities page and a script); the dialog's own body is kept
# as _computeLocal and runs only without it.  The operation's patch rows are put
# back into the dialog's (region, boundary, value, error) rows, so the table, its
# per-region net and the failed-boundary warning are the dialog's own.  The D-1
# guard wraps the routed slot.  Appended at the end: the lines above are
# register-cited (FF-H712).
from foamflow.view.results.reports.surface_report_dialog import (  # noqa: E402
    computeThroughOperation, operationErrorText, reportCommandsServe)


def _fluxBoundaries(dialog):
    """(rname, name) of the boundaries Compute sums: the dialog's own selection."""
    regionFilter = dialog._regionFilter.text().strip()
    out = []
    for item in BoundaryDB.getBoundarySelectorItems():
        bcid = item.data
        if carriesNoFlux(bcid):
            continue
        rname = BoundaryDB.getBoundaryRegion(bcid)
        if regionFilter and rname != regionFilter:
            continue
        out.append((rname, BoundaryDB.getBoundaryName(bcid)))
    return out


def _operationFluxRows(result, boundaries):
    """The dialog's rows from the operation's: (region or 'default', boundary,
    value or None, error or None); the Net rows are the dialog's own sums."""
    byLabel = {}
    for rname, name in boundaries:
        byLabel.setdefault(name, (rname, name))
    for rname, name in boundaries:
        byLabel[f'{rname or ""}:{name}'] = (rname, name)   # a multi-region label wins
    notes = [str(n) for n in (result.notes or ())]
    rows = []
    for row in result.rows or ():
        label, value = str(row[0]), row[1]
        if label == 'Net' or label.startswith('Net ('):
            continue
        rname, name = byLabel.get(label, ('', label))
        region = rname or 'default'
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            rows.append((region, name, float(value), None))
            continue
        prefix = f'{region}/{name}: '
        error = next((n[len(prefix):] for n in notes if n.startswith(prefix)), str(value))
        rows.append((region, name, None, error))
    return rows


_computeGuardedLocal = FluxReportDialog._compute
FluxReportDialog._computeLocal = _computeGuardedLocal.__wrapped__   # the D-1 guard and the own body


async def _computeThroughOperation(self):
    saveReportDefinitionOptions(self)
    self._computeButton.setEnabled(False)
    boundaries = _fluxBoundaries(self)
    if boundaries:
        self._updateValueTitle(boundaries[0][0])
    if not boundaries:
        await AsyncMessageBox().information(self, self.tr('Flux Report'),
                                            self.tr('No boundaries found.'))
        self._computeButton.setEnabled(True)
        return
    progressDialog = ProgressDialog(self, self.tr('Flux Report'), openDelay=500)
    progressDialog.setLabelText(self.tr('Computing fluxes for {} boundaries...')
                                .format(len(boundaries)))
    progressDialog.open()
    self._rows = []
    try:
        result = await computeThroughOperation('flux', self.reportDefinitionOptions())
    except Exception as e:
        if not isinstance(e, ReportError):
            logger.info('flux report refused: %s', e)
        progressDialog.abort(self.tr('Computing failed'))
        self._fillTable()
        self._computeButton.setEnabled(True)
        await AsyncMessageBox().warning(self, self.tr('Computing failed'), operationErrorText(e))
        return
    self._rows = _operationFluxRows(result, boundaries)
    self._fillTable()
    progressDialog.finish(self.tr('Calculation Completed'))
    self._computeButton.setEnabled(True)
    failed = self._failedRows()
    if failed:
        await AsyncMessageBox().warning(
            self, self.tr('Flux Report'),
            boundedText(self.tr('No flux was computed for {} boundaries; the net imbalance '
                                'of their region is not shown:\n').format(len(failed))
                        + '\n'.join(f'{rname}/{name}: {error}' for rname, name, _, error in failed)))


async def _computeRouted(self, *_signalArgs):
    if not reportCommandsServe():
        return await FluxReportDialog._computeLocal(self)
    return await _computeThroughOperation(self)


_computeRouted.__name__ = '_compute'
_computeRouted.__wrapped__ = _computeGuardedLocal
FluxReportDialog._compute = qasync.asyncSlot()(_computeRouted)
guardComputeSlot(FluxReportDialog, '_compute', 'flux report')


# GW.6 lane E (widget audit 2026-12-07, results/05, owner approved): the regrouped layout.
# Appended so no register-cited line moves (FF-H712); see report_regroup.py.
from foamflow.view.results.reports import report_regroup as _gw6Regroup  # noqa: E402

_gw6Regroup.install(FluxReportDialog)

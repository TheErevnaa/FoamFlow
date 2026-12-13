#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Mesh quality dialog (WP-35): the checkMesh table, thresholds, "highlight failing cells",
CSV export.  Parsing and the command line live in ``check_mesh_parser`` (Qt-free).

The command runs through ``foamflow.services.mesh_repair.defaultRunner`` (the Solver
Environment, the same layer the other checkMesh callers use); the runner is injectable:
``runner(argv, cwd, onOutput) -> returncode`` (sync or async).
"""

import logging

import qasync
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QSizePolicy, QTableWidgetItem, QVBoxLayout)

from foamflow.view.theming import status_colors as sc
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from . import check_mesh_parser as cmp
from foamflow.core_utils import tasks

_STATUS_TEXT = {cmp.OK: 'OK', cmp.WARN: 'Warning', cmp.FAILED: 'Failed'}


def _statusColor(status):
    return {cmp.OK: sc.success, cmp.WARN: sc.warning, cmp.FAILED: sc.danger}[status]()


def _console(text):
    """I-06: output goes to the Console through the MainWindow facade."""
    try:
        from foamflow.app import app
        win = getattr(app, 'window', None)
        if win is not None:
            win.appendConsole(text)
    except Exception:   # noqa: BLE001 - the console is a convenience, never a failure
        logging.getLogger(__name__).debug('_console: ignored', exc_info=True)


class MeshQualityDialog(QDialog):
    checked = Signal(object)    # CheckMeshResult, after every run / setText

    def __init__(self, parent=None, case=None, runner=None, console=None):
        super().__init__(parent)
        self.setObjectName('shell.meshQualityDialog')
        self.setWindowTitle(self.tr('Mesh quality - checkMesh'))
        if case is None:
            try:
                from foamflow.openfoam.file_system import FileSystem
                case = FileSystem.caseRoot()
            except Exception:   # noqa: BLE001 - no case loaded: the dialog still parses text
                case = None
        self._case = case
        self._runner = runner
        self._console = console or _console
        self._busy = False
        self.lastResult = None
        self.lastLog = ''

        # GW.6 widget decision menus/02_mesh_quality: inputs first ("checkMesh options", Run at the end of
        # the box), then "Result" (status line, table, Export), the generated command in a closed
        # section last, Close alone in the bottom row.
        v = QVBoxLayout(self)
        options = QGroupBox(self.tr('checkMesh options'))
        options.setObjectName('shell.meshQuality.optionsGroup')
        optionsLayout = QVBoxLayout(options)
        result = QGroupBox(self.tr('Result'))
        result.setObjectName('shell.meshQuality.resultGroup')
        resultLayout = QVBoxLayout(result)

        self._summary = QLabel(self.tr('Not checked yet.'))
        self._summary.setObjectName('shell.meshQuality.summary')
        self._summary.setWordWrap(True)
        resultLayout.addWidget(self._summary)

        self._table = QTableWidget(0, 4)
        self._table.setObjectName('shell.meshQuality.table')
        self._table.setHorizontalHeaderLabels([self.tr('Check'), self.tr('Value'),
                                               self.tr('Limit'), self.tr('Status')])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        resultLayout.addWidget(self._table, 1)

        form = QFormLayout()
        self._nonOrth = QDoubleSpinBox()
        self._nonOrth.setObjectName('shell.meshQuality.nonOrthThreshold')
        self._nonOrth.setRange(1.0, 180.0)
        self._nonOrth.setDecimals(1)
        self._nonOrth.setValue(cmp.DEFAULT_NON_ORTH)
        self._nonOrth.setSuffix(' deg')
        self._skew = QDoubleSpinBox()
        self._skew.setObjectName('shell.meshQuality.skewThreshold')
        self._skew.setRange(0.1, 100.0)
        self._skew.setDecimals(2)
        self._skew.setValue(cmp.DEFAULT_SKEW)
        # T3-29: a multi-region case has no constant/polyMesh; the user picks a region
        self._region = QComboBox()
        self._region.setObjectName('shell.meshQuality.region')
        regions = cmp.listMeshRegions(case) if case is not None else []
        if regions:
            pass  # FA-RP4-3: no "All regions" entry; v13 checkMesh has -region, not -allRegions
            for name in regions:
                self._region.addItem(name, name)
        form.addRow(self.tr('Region'), self._region)
        form.setRowVisible(self._region, bool(regions))
        form.addRow(self.tr('Non-orthogonality threshold (-nonOrthThreshold)'), self._nonOrth)
        form.addRow(self.tr('Skewness threshold (-skewThreshold)'), self._skew)
        optionsLayout.addLayout(form)

        self._highlight = QCheckBox(self.tr('Write the failing faces and cells as surfaces (-writeSurfaces)'))
        self._highlight.setObjectName('shell.meshQuality.highlight')
        optionsLayout.addWidget(self._highlight)

        self._preview = QLineEdit()
        self._preview.setObjectName('shell.meshQuality.command')
        self._preview.setReadOnly(True)
        self._preview.setMinimumWidth(0)
        self._preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        command = CollapsibleGroup(self.tr('Command'), 'shell.meshQuality.commandSection', self)
        command.setBodyWidget(self._preview)

        self._run = QPushButton(self.tr('Run checkMesh'))
        self._run.setObjectName('shell.meshQuality.run')
        self._export = QPushButton(self.tr('Export table (CSV)...'))
        self._export.setObjectName('shell.meshQuality.export')
        self._close = QPushButton(self.tr('Close'))
        self._close.setObjectName('shell.meshQuality.close')
        runRow = QHBoxLayout()
        runRow.addWidget(self._run)
        runRow.addStretch(1)
        optionsLayout.addLayout(runRow)
        exportRow = QHBoxLayout()
        exportRow.addWidget(self._export)
        exportRow.addStretch(1)
        resultLayout.addLayout(exportRow)

        v.addWidget(options)
        v.addWidget(result, 1)
        v.addWidget(command)

        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self._close)
        v.addLayout(row)

        self._run.clicked.connect(self._onRun)
        self._export.clicked.connect(self._onExport)
        self._close.clicked.connect(self.accept)
        for w in (self._nonOrth, self._skew):
            w.valueChanged.connect(self._updatePreview)
        self._region.currentIndexChanged.connect(self._updatePreview)
        self._highlight.toggled.connect(self._updatePreview)
        self._updatePreview()
        self._export.setEnabled(False)
        self.resize(720, 560)

    # ---- command ------------------------------------------------------------------------
    def argv(self):
        from foamflow.commands.mesh import rules   # S5-4: the argv of mesh.quality.argv / .check
        return rules.quality_argv(self._case, self.values())

    def values(self):
        return {'non_orth': self._nonOrth.value(), 'skew': self._skew.value(),
                'write_surfaces': self._highlight.isChecked(), 'region': self._region.currentData() or ''}

    def _updatePreview(self, *_):
        try:
            text = ' '.join(self.argv())
        except ValueError as e:
            text = str(e)
        self._preview.setText(text)
        self._preview.setCursorPosition(0)
        self._preview.setToolTip(text)   # the line is cut at a narrow width; the tooltip has it all

    # ---- table --------------------------------------------------------------------------
    def setText(self, text, returncode=None):
        """Parse checkMesh output, show it, publish it to the strip."""
        res = cmp.parseCheckMesh(text, self._nonOrth.value(), self._skew.value())
        res.returncode = returncode
        self.lastLog = text
        self._show(res)
        cmp.publishResult(res)
        self.checked.emit(res)
        return res

    def _show(self, res):
        self.lastResult = res
        t = self._table
        t.setRowCount(0)
        group = None
        for r in res.rows:
            if r.group != group:
                group = r.group
                i = t.rowCount()
                t.insertRow(i)
                h = QTableWidgetItem(group)
                f = h.font()
                f.setBold(True)
                h.setFont(f)
                t.setItem(i, 0, h)
                t.setSpan(i, 0, 1, 4)
            i = t.rowCount()
            t.insertRow(i)
            t.setItem(i, 0, QTableWidgetItem(r.check))
            t.setItem(i, 1, QTableWidgetItem(r.value))
            t.setItem(i, 2, QTableWidgetItem(r.limit))
            st = QTableWidgetItem(self.tr(_STATUS_TEXT[r.status]))
            st.setForeground(QBrush(QColor(_statusColor(r.status))))
            t.setItem(i, 3, st)
        if res.runFailed:
            self._summary.setText(self.tr('checkMesh stopped with exit code %d before checking the mesh. '
                                          'See the console for the error.') % res.returncode)
            self._export.setEnabled(False)
            return
        parts = ['%s cells' % format(res.cells, ','), '%s faces' % format(res.faces, ','),
                 '%s points' % format(res.points, ','), '%d patches' % res.patches]
        self._summary.setText('  |  '.join(parts) + '  |  ' + res.summaryText())
        self._export.setEnabled(bool(res.rows))

    def rowTexts(self):
        """[[check, value, limit, status], ...] of the data rows (group headers skipped)."""
        out = []
        for i in range(self._table.rowCount()):
            if self._table.columnSpan(i, 0) > 1:
                continue
            out.append([self._table.item(i, c).text() for c in range(4)])
        return out

    # ---- run ----------------------------------------------------------------------------
    @qasync.asyncSlot()
    async def _onRun(self):
        await self.runNow()

    async def runNow(self):
        if self._busy:
            return self.lastResult
        if self._case is None:
            self._summary.setText(self.tr('No case loaded.'))
            return None
        self._busy = True
        self._run.setEnabled(False)
        # S5-4: the run of mesh.quality.check (commands.mesh.rules.run_check); the
        # dialog parses, shows and publishes the text as before.
        try:
            from foamflow.commands.mesh import rules
            from foamflow.services import mesh_repair as mr
            runner = self._runner or mr.defaultRunner
            text, r = await rules.run_check(self._case, self.argv(), runner, self._console)
            return self.setText(text, returncode=r)
        finally:
            self._busy = False
            self._run.setEnabled(True)

    # ---- export -------------------------------------------------------------------------
    def exportCsv(self, path):
        if self.lastResult is None:
            return ''
        return cmp.tableToCsv(self.lastResult.rows, path)

    def _onExport(self):
        path, _ = QFileDialog.getSaveFileName(self, self.tr('Export table'), 'checkMesh.csv',
                                              self.tr('CSV (*.csv)'))
        if path:
            self.exportCsv(path)


def openMeshQualityDialog(parent=None, autorun=True, case=None, runner=None):
    """Coordinator hook for Case Tools > Run checkMesh.  Shows the dialog (non-modal) and, with
    ``autorun``, runs checkMesh in it.  Returns the dialog."""
    dlg = MeshQualityDialog(parent, case=case, runner=runner)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    dlg.show()
    if autorun:
        try:
            tasks.spawn(dlg.runNow(), owner=dlg, name='checkMesh run')
        except RuntimeError:   # no running loop (tests): the user presses Run
            pass
    return dlg

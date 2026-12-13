#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The "Fit..." dialog of a material property (06_INTEGRATION_PLAN section 5).

Data: a library entry's shipped isobars (or a solid's tabulated source function), a pasted /
CSV table, or the case's own tabulated (p, T) table. Forms: only those valid for the property
(``fitting.PROPERTY_FORMS``) that the case writer can write and the material dialog offers
(``case_library.writableForms``). "Use in case" writes the coefficients through
``materials.material.apply_fit`` (S3-1); "Save to my library" hands the fit (and the user's data points) to the
material's save-to-library flow.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

import pyqtgraph as pg

from foamflow.base.material import case_library, fitting
from foamflow.base.material.library import DataPoints
from foamflow.base.material.material import Phase
from foamflow.view.theming import chart_style, status_colors

logger = logging.getLogger(__name__)

SOURCE_LIBRARY = 'library'
SOURCE_TABLE = 'table'
SOURCE_CASE_TABLE = 'caseTable'

FORM_LABELS = {
    'polynomial': 'Polynomial (up to 8 coefficients)',
    'rPolynomial': 'rPolynomial (reciprocal polynomial)',
    'Boussinesq': 'Boussinesq (linear in T)',
    'const': 'Constant',
    'janaf': 'JANAF (7 + 7 coefficients)',
    'sutherland': 'Sutherland',
}

ID_ROLE = Qt.ItemDataRole.UserRole


@dataclass
class FitContext:
    """What the dialog needs from the material."""
    prop: str                                   # rho | Cp | mu | kappa
    phase: Phase
    xpath: str                                  # CoreDB material xpath
    materialName: str = ''
    availableSpecs: list | None = None          # specifications the material dialog offers
    catalog: object = None                      # MaterialCatalog (None: no library source)
    originId: str | None = None                 # libraryOrigin id, preselects the entry
    caseTable: object = None                    # tabulated.Table2D of this property, or None
    molecularWeight: float | None = None        # janaf
    hf: float = 0.0                             # janaf h(298.15 K)
    pressure: float = 101325.0                  # default p (rPolynomial, case table)
    admitted: Callable | None = None            # spec -> None (ok) or a reason string
    tolerance: float = fitting.DEFAULT_TOL
    selections: Callable | None = None          # S3-1: () -> {density, specific_heat, transport} shown


class PropertyFitDialog(QDialog):
    usedInCase = Signal(str, object, object)        # prop, FitResult, case_library.ApplyOutcome
    saveRequested = Signal(str, object, object)     # prop, (key, model), [DataPoints]

    def __init__(self, parent, context: FitContext):
        super().__init__(parent)
        self.setObjectName('propertyFitDialog')
        self._ctx = context
        label, unit = case_library.PROPERTY_LABELS[context.prop]
        self._label, self._unit = label, unit
        self.setWindowTitle(self.tr('Fit {0}').format(label) + (f' - {context.materialName}' if context.materialName else ''))
        self.resize(900, 640)
        self._entry = None
        self._T = None
        self._y = None
        self._dataP = None
        self._dataSource = ''
        self.result: fitting.FitResult | None = None

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        layout.addLayout(top, 1)

        # ------------------------------------------------------------- data
        left = QVBoxLayout()
        top.addLayout(left, 2)
        dataBox = QGroupBox(self.tr('Data'))
        dl = QVBoxLayout(dataBox)
        self._sourceCombo = QComboBox()
        self._sourceCombo.setObjectName('fitSource')
        self._sourceCombo.addItem(self.tr('Library entry'), SOURCE_LIBRARY)
        self._sourceCombo.addItem(self.tr('Pasted or CSV table'), SOURCE_TABLE)
        if context.caseTable is not None:
            self._sourceCombo.addItem(self.tr('Tabulated (p, T) table of this material'), SOURCE_CASE_TABLE)
        dl.addWidget(self._sourceCombo)
        self._stack = QStackedWidget()
        dl.addWidget(self._stack)

        lib = QWidget()
        lf = QFormLayout(lib)
        lf.setContentsMargins(0, 0, 0, 0)
        self._entryEdit = QLineEdit()
        self._entryEdit.setObjectName('fitEntry')
        self._entryEdit.setPlaceholderText(self.tr('type a name or id'))
        self._entryStrings = {}
        if context.catalog is not None:
            try:
                for item in context.catalog.items():
                    self._entryStrings[f'{item.name}  [{item.id}]'] = item
            except Exception:
                # The dialog still opens; only the name completion list is short.
                logger.warning('Could not list library entries for the fit dialog', exc_info=True)
        completer = QCompleter(sorted(self._entryStrings), self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._entryEdit.setCompleter(completer)
        completer.activated.connect(self._entryPicked)
        self._entryEdit.returnPressed.connect(lambda: self._entryPicked(self._entryEdit.text()))
        self._curveCombo = QComboBox()
        self._curveCombo.setObjectName('fitCurve')
        lf.addRow(self.tr('Entry'), self._entryEdit)
        lf.addRow(self.tr('Curve'), self._curveCombo)
        self._stack.addWidget(lib)

        tab = QWidget()
        tl = QVBoxLayout(tab)
        tl.setContentsMargins(0, 0, 0, 0)
        self._tableEdit = QPlainTextEdit()
        self._tableEdit.setObjectName('fitTable')
        self._tableEdit.setPlaceholderText(self.tr('T [K] and {0} [{1}], one point per line, e.g.\n'
                                                   '300  1.2\n350  1.1\n(tab, comma, semicolon or spaces)')
                                           .format(label, unit))
        tl.addWidget(self._tableEdit)
        csv = QPushButton(self.tr('Load CSV...'))
        csv.setObjectName('fitLoadCsv')
        csv.clicked.connect(lambda: self.loadCsv())
        tl.addWidget(csv, 0, Qt.AlignmentFlag.AlignLeft)
        self._stack.addWidget(tab)

        case = QWidget()
        cf = QFormLayout(case)
        cf.setContentsMargins(0, 0, 0, 0)
        self._casePEdit = QLineEdit(f'{context.pressure:g}')
        self._casePEdit.setObjectName('fitCaseP')
        cf.addRow(self.tr('Pressure [Pa]'), self._casePEdit)
        self._stack.addWidget(case)
        left.addWidget(dataBox)

        # ------------------------------------------------------------- form
        fitBox = QGroupBox(self.tr('Fit'))
        ff = QFormLayout(fitBox)
        self._formCombo = QComboBox()
        self._formCombo.setObjectName('fitForm')
        for form in case_library.writableForms(context.prop, context.availableSpecs):
            if context.phase == Phase.SOLID and form in ('sutherland', 'janaf', 'Boussinesq', 'rPolynomial'):
                continue
            if form in ('sutherland', 'janaf', 'Boussinesq') and context.phase != Phase.GAS:
                continue
            self._formCombo.addItem(self.tr(FORM_LABELS.get(form, form)), form)
        self._ncoSpin = QSpinBox()
        self._ncoSpin.setObjectName('fitCoefficients')
        self._ncoSpin.setRange(1, fitting.MAX_POLY_COEFFS)
        self._ncoSpin.setValue(fitting.MAX_POLY_COEFFS)
        self._ncoSpin.setToolTip(self.tr('Most coefficients allowed; the lowest order that meets the tolerance is used.'))
        self._tolSpin = QDoubleSpinBox()
        self._tolSpin.setObjectName('fitTolerance')
        self._tolSpin.setRange(0.001, 50.0)
        self._tolSpin.setDecimals(3)
        self._tolSpin.setSingleStep(0.1)
        self._tolSpin.setSuffix(' %')
        self._tolSpin.setValue(100.0 * context.tolerance)
        self._pEdit = QLineEdit(f'{context.pressure:g}')
        self._pEdit.setObjectName('fitPressure')
        self._pEdit.setToolTip(self.tr('Pressure of the data (rPolynomial)'))
        ff.addRow(self.tr('Form'), self._formCombo)
        ff.addRow(self.tr('Max. coefficients'), self._ncoSpin)
        ff.addRow(self.tr('Tolerance'), self._tolSpin)
        ff.addRow(self.tr('Pressure [Pa]'), self._pEdit)
        self._fitForm = ff
        self._fitButton = QPushButton(self.tr('Fit'))
        self._fitButton.setObjectName('fitRun')
        ff.addRow('', self._fitButton)
        left.addWidget(fitBox)

        resBox = QGroupBox(self.tr('Result'))
        rl = QVBoxLayout(resBox)
        self._errorLabel = QLabel(self.tr('No fit yet.'))
        self._errorLabel.setObjectName('fitError')
        self._errorLabel.setWordWrap(True)
        self._coeffText = QPlainTextEdit()
        self._coeffText.setObjectName('fitCoefficientsText')
        self._coeffText.setReadOnly(True)
        self._coeffText.setMaximumHeight(110)
        rl.addWidget(self._errorLabel)
        rl.addWidget(self._coeffText)
        left.addWidget(resBox)
        left.addStretch()

        # ------------------------------------------------------------- plot
        self._plot = pg.PlotWidget()
        self._plot.setObjectName('fitPlot')
        self._plot.setMinimumWidth(380)
        self._plot.addLegend()
        self._dataItem = self._plot.plot([], [], pen=None, symbol='o', symbolSize=5, name=self.tr('data'))
        self._fitItem = self._plot.plot([], [], name=self.tr('fit'))
        top.addWidget(self._plot, 3)
        chart_style.bindChart(self, self._applyChartTheme)

        # ------------------------------------------------------------- buttons
        self._status = QLabel()
        self._status.setObjectName('fitStatus')
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self._useButton = QPushButton(self.tr('Use in Case'))
        self._useButton.setObjectName('fitUseInCase')
        self._saveButton = QPushButton(self.tr('Save to My Library...'))
        self._saveButton.setObjectName('fitSaveToLibrary')
        close = QPushButton(self.tr('Close'))
        for b in (self._useButton, self._saveButton, close):
            buttons.addWidget(b)
        layout.addLayout(buttons)

        self._sourceCombo.currentIndexChanged.connect(self._sourceChanged)
        self._formCombo.currentIndexChanged.connect(self._formChanged)
        self._fitButton.clicked.connect(lambda: self.runFit())
        self._useButton.clicked.connect(lambda: self.useInCase())
        self._saveButton.clicked.connect(lambda: self.requestSave())
        close.clicked.connect(self.reject)

        if self._formCombo.count() == 0:
            self._setError(self.tr('No form of {0} can be written for this material with the current '
                                   'models.').format(label))
            self._fitButton.setEnabled(False)
        self._formChanged()
        self._updateButtons()
        if context.originId and context.catalog is not None:
            self.setEntry(context.originId)
        elif context.caseTable is not None:
            self.setSource(SOURCE_CASE_TABLE)
        self._sourceChanged()

    # ------------------------------------------------------------------ helpers
    def forms(self) -> list[str]:
        return [self._formCombo.itemData(i) for i in range(self._formCombo.count())]

    def setForm(self, form: str) -> bool:
        i = self._formCombo.findData(form)
        if i >= 0:
            self._formCombo.setCurrentIndex(i)
        return i >= 0

    def setSource(self, source: str) -> bool:
        i = self._sourceCombo.findData(source)
        if i >= 0:
            self._sourceCombo.setCurrentIndex(i)
            self._stack.setCurrentIndex(i if source != SOURCE_CASE_TABLE else 2)
        return i >= 0

    def setTableText(self, text: str):
        self.setSource(SOURCE_TABLE)
        self._tableEdit.setPlainText(text)

    def setTolerance(self, fraction: float):
        self._tolSpin.setValue(100.0 * fraction)

    def _setError(self, text):
        self._status.setStyleSheet(f'color: {status_colors.danger()};')
        self._status.setText(text)

    def _setInfo(self, text, warn=False):
        self._status.setStyleSheet(f'color: {status_colors.warning() if warn else status_colors.success()};')
        self._status.setText(text)

    def _applyChartTheme(self):
        chart_style.stylePlotWidget(self._plot, xLabel='T (K)', yLabel=f'{self._label} ({self._unit})',
                                    gridAlpha=0.4)
        reference = chart_style.referenceColor()
        self._dataItem.setSymbolBrush(pg.mkBrush(reference))
        self._dataItem.setSymbolPen(pg.mkPen(reference))
        self._fitItem.setPen(chart_style.seriesPen(0))

    def _sourceChanged(self, *_):
        source = self._sourceCombo.currentData()
        self._stack.setCurrentIndex({SOURCE_LIBRARY: 0, SOURCE_TABLE: 1, SOURCE_CASE_TABLE: 2}[source])

    def _formChanged(self, *_):
        form = self._formCombo.currentData()
        self._fitForm.setRowVisible(self._ncoSpin, form == 'polynomial')
        # FA-RL1-6: one isobar fixes C3 = C4 = 0 (rPolynomial.C:39), so the
        # pressure changes nothing and is not asked for.
        self._fitForm.setRowVisible(self._pEdit, False)

    def _updateButtons(self):
        ok = self.result is not None
        self._useButton.setEnabled(ok)
        self._saveButton.setEnabled(ok)

    # ------------------------------------------------------------------ library source
    def _entryPicked(self, text):
        item = self._entryStrings.get(text)
        if item is None and text:
            key = text.strip()
            item = self._ctx.catalog.get(key) if self._ctx.catalog is not None else None
            if item is None:
                hits = self._ctx.catalog.search(key) if self._ctx.catalog is not None else []
                item = hits[0] if hits else None
        if item is None:
            self._setError(self.tr('No library entry "{0}".').format(text))
            return
        self.setEntry(item.id, source=item.source)

    def setEntry(self, entry_id: str, source: str | None = None) -> bool:
        cat = self._ctx.catalog
        try:
            self._entry = cat.load_entry(entry_id, source=source)
        except Exception as ex:
            self._entry = None
            self._setError(self.tr('Cannot read library entry "{0}": {1}').format(entry_id, ex))
            return False
        self.setSource(SOURCE_LIBRARY)
        self._entryEdit.setText(f'{self._entry.name}  [{self._entry.id}]')
        self._curveCombo.clear()
        field_ = case_library.ISOBAR_FIELD[self._ctx.prop]
        want = self._ctx.phase.value
        best = -1
        for info in self._entry.isobars:
            try:
                values = self._entry.isobar(info.p, info.phase).get(field_)
            except Exception:
                continue
            if values is None or np.count_nonzero(np.isfinite(values)) < 2:
                continue
            text = self.tr('{0} isobar, p = {1:g} Pa, T {2:g} .. {3:g} K').format(
                info.phase, info.p, info.T_range[0], info.T_range[1])
            self._curveCombo.addItem(text, ('isobar', info.p, info.phase))
            if best < 0 and info.phase == want:
                best = self._curveCombo.count() - 1
        func = (self._entry.functions or {}).get(field_)
        if isinstance(func, dict) and isinstance(func.get('values'), list) and len(func['values']) >= 2:
            self._curveCombo.addItem(self.tr('source table ({0})').format(func.get('note') or func.get('form', '')),
                                     ('function', field_, None))
            if best < 0 and want == 'solid':
                best = self._curveCombo.count() - 1
        if self._curveCombo.count() == 0:
            self._setError(self.tr('"{0}" has no {1} curve to fit (no isobars).').format(self._entry.name, field_))
            return False
        self._curveCombo.setCurrentIndex(max(best, 0))
        self._status.clear()
        return True

    def curves(self) -> list:
        return [self._curveCombo.itemData(i) for i in range(self._curveCombo.count())]

    # ------------------------------------------------------------------ data
    def loadCsv(self, path: str | Path | None = None) -> bool:
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, self.tr('Load data'), '',
                                                  self.tr('Tables (*.csv *.txt *.dat);;All files (*)'))
            if not path:
                return False
        try:
            text = Path(path).read_text(encoding='utf-8-sig')
        except OSError as ex:
            self._setError(str(ex))
            return False
        self.setTableText(text)
        self._dataSource = Path(path).name
        return True

    def data(self):
        """(T, y, p, source description) of the selected source. Raises FitError."""
        source = self._sourceCombo.currentData()
        prop = self._ctx.prop
        if source == SOURCE_TABLE:
            T, y = fitting.xy_from_text(self._tableEdit.toPlainText())
            return T, y, None, self._dataSource or 'pasted table'
        if source == SOURCE_CASE_TABLE:
            p = self._float(self._casePEdit.text(), self.tr('pressure'))
            T, y = fitting.xy_from_table2d(self._ctx.caseTable, p)
            return T, y, p, f'case tabulated table at p = {p:g} Pa'
        if self._entry is None:
            raise fitting.FitError(self.tr('Pick a library entry first.'))
        curve = self._curveCombo.currentData()
        if curve is None:
            raise fitting.FitError(self.tr('The entry has no curve for this property.'))
        if curve[0] == 'isobar':
            _, p, phase = curve
            d = self._entry.isobar(p, phase)
            T, y = d['T'], d[case_library.ISOBAR_FIELD[prop]]
            m = np.isfinite(T) & np.isfinite(y)
            return T[m], y[m], p, f'library {self._entry.id} {phase} isobar p = {p:g} Pa'
        values = np.asarray(self._entry.functions[curve[1]]['values'], float)
        return values[:, 0], values[:, 1], None, f'library {self._entry.id} source table'

    @staticmethod
    def _float(text, what):
        try:
            v = float(str(text).strip())
        except ValueError:
            raise fitting.FitError(f'{what} {text!r} is not a number') from None
        if not math.isfinite(v):
            raise fitting.FitError(f'{what} must be finite')
        return v

    # ------------------------------------------------------------------ fit
    @Slot()
    def runFit(self) -> fitting.FitResult | None:
        self.result = None
        self._updateButtons()
        form = self._formCombo.currentData()
        if form is None:
            return None
        try:
            T, y, p, desc = self.data()
            kw = {}
            if form == 'polynomial':
                kw['nco'] = self._ncoSpin.value()
            elif form == 'rPolynomial':
                kw['p'] = p if p is not None else self._ctx.pressure  # FA-RL1-6
            elif form == 'janaf':
                W = self._ctx.molecularWeight
                if not W:
                    raise fitting.FitError(self.tr('JANAF needs the molecular weight: enter it under Other '
                                                   'Properties first.'))
                kw.update(W=W, hf=self._ctx.hf)
            result = fitting.fit(form, T, y, tol=self._tolSpin.value() / 100.0, **kw)
        except (fitting.FitError, ValueError) as ex:
            self._setError(str(ex))
            self._plotData(None, None)
            return None
        self._T, self._y, self._dataP, self._dataSourceDesc = np.asarray(T, float), np.asarray(y, float), p, desc
        if form == 'rPolynomial':
            self._dataP = kw['p']
        self.result = result
        self._showResult()
        self._updateButtons()
        return result

    def _plotData(self, T, y):
        if T is None:
            self._dataItem.setData([], [])
            self._fitItem.setData([], [])
            return
        self._dataItem.setData(T, y)

    def _showResult(self):
        r = self.result
        T = self._T
        self._plotData(T, self._y)
        Td = np.linspace(T.min(), T.max(), 300) if T.size > 1 else T
        try:
            yd = r.evaluate(Td, None if self._dataP is None else np.full(Td.shape, self._dataP))
            self._fitItem.setData(Td, np.asarray(yd, float))
        except fitting.FitError:
            self._fitItem.setData([], [])
        ok = r.meets_tolerance
        text = self.tr('max error {0:.3g} %, rms {1:.3g} % over T {2:g} .. {3:g} K').format(
            100 * r.max_rel_err, 100 * r.rms_rel_err, r.T_range[0], r.T_range[1])
        if r.order is not None:
            text += self.tr(', {0} coefficients').format(r.order)
        text += self.tr(' - meets the tolerance') if ok else self.tr(' - does NOT meet the tolerance')
        self._errorLabel.setText(text)
        self._errorLabel.setStyleSheet(f'color: {status_colors.success() if ok else status_colors.warning()};')
        try:
            leaves = case_library.caseLeaves(self._ctx.prop, r, phase=self._ctx.phase)
            self._coeffText.setPlainText('\n'.join(f'{k.lstrip("/")}: {v}' for k, v in leaves.items()))
        except case_library.CaseLibraryError as ex:
            self._coeffText.setPlainText(str(ex))
        self._status.clear()

    # ------------------------------------------------------------------ actions
    @Slot()
    def useInCase(self) -> case_library.ApplyOutcome | None:
        r = self.result
        if r is None:
            return None
        from foamflow.commands import session
        from foamflow.commands.errors import CommandError
        spec = case_library.specificationFor(self._ctx.prop, r.form)
        if self._ctx.admitted is not None:
            reason = self._ctx.admitted(self._ctx.prop, spec)
            if reason:
                self._setError(reason)
                return None
        try:   # S3-1: materials.material.apply_fit writes the fit (one command transaction)
            done = session().call('materials.material.apply_fit', fitParams(self._ctx, r))
        except CommandError as ex:
            self._setError(self.tr('Not written: {0}').format(ex.message))
            return None
        outcome = case_library.ApplyOutcome(leaves=done['leaves'], note=done['note'], specification=(
            None if done['specification'] is None else type(spec)(done['specification'])))
        if outcome.note:
            self._setInfo(outcome.note, warn=True)
        else:
            self._setInfo(self.tr('Written to the case: {0} {1}.').format(self._label, FORM_LABELS.get(r.form, r.form)))
        self.usedInCase.emit(self._ctx.prop, r, outcome)
        return outcome

    def libraryModel(self) -> tuple[str, dict]:
        return case_library.libraryModelFromFit(self._ctx.prop, self._ctx.phase.value, self.result,
                                                source=getattr(self, '_dataSourceDesc', None))

    def dataPoints(self) -> list:
        """The user's own data as DataPoints (library and case-table data are not copied)."""
        if self.result is None or self._sourceCombo.currentData() != SOURCE_TABLE:
            return []
        return [DataPoints(name=f'{self._ctx.prop}_data', property=self._ctx.prop, T=self._T, values=self._y,
                           unit=self._unit, source=self._dataSource or 'pasted table')]

    @Slot()
    def requestSave(self):
        if self.result is None:
            return
        try:
            model = self.libraryModel()
        except case_library.CaseLibraryError as ex:
            self._setError(str(ex))
            return
        self.saveRequested.emit(self._ctx.prop, model, self.dataPoints())


def fitParams(ctx: FitContext, result) -> dict:
    """The ``materials.material.apply_fit`` call of "Use in case" (S3-1): the
    material of ``ctx.xpath``, the fit as plain data, and the specifications the
    Material dialog shows (its own admission check passed on those)."""
    import re
    mid = re.search(r'material\[@mid=[\'"]([^\'"]+)[\'"]\]', ctx.xpath).group(1)

    def plain(v):
        if isinstance(v, np.ndarray):
            return v.tolist()
        if isinstance(v, (np.floating, np.integer)):
            return v.item()
        if isinstance(v, dict):
            return {k: plain(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [plain(x) for x in v]
        return v

    t_range = [float(t) for t in result.T_range]
    return {'mid': mid, 'prop': ctx.prop, 'form': result.form, 'coeffs': plain(result.coeffs),
            'T_range': t_range if all(math.isfinite(t) for t in t_range) else None,
            'selections': ctx.selections() if ctx.selections is not None else None}

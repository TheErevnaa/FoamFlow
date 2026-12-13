#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.commands.run import doe as _doe

from typing import Dict, Any, List, Optional

import numpy as np
import pandas as pd

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QTableWidgetItem, QComboBox

from widgets.async_message_box import AsyncMessageBox

from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .doe_dialog_ui import Ui_DoEDialog
from foamflow.core_utils import tasks


class DoEDialog(ResizableDialog):
    samplesGenerated = Signal(pd.DataFrame)

    def __init__(self, parent, userParams: Dict[str, Dict[str, Any]], maxDoeIndex: int):
        super().__init__(parent)
        self._ui = Ui_DoEDialog()
        self._ui.setupUi(self)

        self._userParams = userParams
        self._maxDoeIndex = maxDoeIndex
        self._resultDF: Optional[pd.DataFrame] = None

        self._populateVariablesTable()
        self._connectSignalsSlots()

        self._ui.rbLHS.setChecked(True)
        self._updateStack()

    def isClearChecked(self):
        return self._ui.clearOldCases.isChecked()

    @tasks.guardedAsyncSlot()
    async def accept(self):
        try:
            rows = self._readTable()
            # P1-08: the preview and the import share one generator, one seed and
            # one restart count, and the design is cached by its inputs, so the
            # rows imported are the rows the preview showed.  How the design was
            # made (method, seed, options) travels with it in df.attrs["doe"].
            df = self._designFor(rows)
            self._lastDesignInfo = dict(df.attrs.get("doe", {}))

            # S4-6: the case names and the text values are the rule of
            # run.doe.import (foamflow/commands/run/doe.named_table): the
            # names are case_<n>, numbered after the largest existing case_<n>
            # unless the old cases are cleared; every value is kept as text and
            # the table is indexed by "Case Name" (the batch table's index).
            # A failure of the design or of the naming is shown below as
            # "Failed: ..." and the dialog stays open.
            df = _doe.named_table(df, self.isClearChecked(), self._maxDoeIndex)
            #
            # (no other change of the frame: the design record stays on
            # self._lastDesignInfo, read by designInfo())
            self._resultDF = df
            self.samplesGenerated.emit(df)
            super().accept()
        except Exception as e:
            await AsyncMessageBox().information(self, self.tr("Generate Samples"), f"Failed: {e}")

    def _connectSignalsSlots(self):
        self._ui.rbLHS.toggled.connect(self._updateStack)
        self._ui.rbSobol.toggled.connect(self._updateStack)
        self._ui.rbFullFact.toggled.connect(self._updateStack)

        self._ui.spnSamples.valueChanged.connect(self._refreshPreview)
        self._ui.tblVars.itemChanged.connect(self._refreshPreview)

        self._ui.buttonBox.accepted.connect(self.accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def _updateStack(self):
        isFullFactorial = self._ui.rbFullFact.isChecked()

        if isFullFactorial:
            self._ui.stackMethod.setCurrentWidget(self._ui.pageFullFact)
        else:
            self._ui.stackMethod.setCurrentWidget(self._ui.pageSpaceFilling)

        tbl = self._ui.tblVars
        tbl.setColumnHidden(3, not isFullFactorial)

        self._refreshPreview()

    def _populateVariablesTable(self):
        tbl = self._ui.tblVars
        names = list(self._userParams.keys())

        tbl.setRowCount(len(names))
        tbl.setHorizontalHeaderLabels(["Name", "Min", "Max", "Levels", "Scale"])
        tbl.verticalHeader().setVisible(False)

        for r, name in enumerate(names):
            it_name = QTableWidgetItem(name)
            it_name.setFlags(it_name.flags() ^ Qt.ItemIsEditable)
            tbl.setItem(r, 0, it_name)

            v = self._userParams.get(name, {}).get("value", 0.0)
            for c, val in [(1, v), (2, v)]:
                tbl.setItem(r, c, QTableWidgetItem(str(val)))

            tbl.setItem(r, 3, QTableWidgetItem("3"))

            comboScale = QComboBox()
            comboScale.setObjectName(f'doeScale_{name}')
            comboScale.addItems(["linear", "log"])
            comboScale.setMinimumWidth(comboScale.sizeHint().width() + 8)   # UI-B-010
            comboScale.currentIndexChanged.connect(self._refreshPreview)
            tbl.setCellWidget(r, 4, comboScale)

        tbl.resizeColumnsToContents()
        tbl.horizontalHeader().setStretchLastSection(True)   # UI-B-009: no one-pixel sideways bar
        tbl.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _readTable(self) -> List[Dict[str, Any]]:
        tbl = self._ui.tblVars
        rows = []
        for r in range(tbl.rowCount()):
            name = tbl.item(r, 0).text()
            vmin = float(tbl.item(r, 1).text())
            vmax = float(tbl.item(r, 2).text())
            levels = int(tbl.item(r, 3).text()) if tbl.item(r, 3) else 3
            scale = tbl.cellWidget(r, 4).currentText()
            rows.append(dict(name=name, vmin=vmin, vmax=vmax,
                             levels=levels, scale=scale))
        return rows

    def _refreshPreview(self):
        try:
            rows = self._readTable()
            # P1-08 / P2-06: one cached design, rendered with a bounded row count;
            # an over-limit full factorial is counted, never allocated.
            self._ui.txtPreview.setPlainText(self._previewText(rows))
        except Exception as e:
            self._ui.txtPreview.setPlainText(f"(preview error) {e}")

    # ---- S4-6: the design rules are foamflow/commands/run/doe.py (run.doe.*) ----

    _latinSimple = staticmethod(_doe.latin_simple)
    _pairwiseMinDist = staticmethod(_doe.pairwise_min_dist)
    _vdcorput = staticmethod(_doe.vdcorput)
    _fullFactorialCount = staticmethod(_doe.full_factorial_count)

    def _genLHS(self, rows: List[Dict[str, Any]], n: int, maximin_restarts=20) -> pd.DataFrame:
        return _doe.gen_lhs(rows, n, maximin_restarts)

    def _genSobol(self, rows: List[Dict[str, Any]], n: int) -> pd.DataFrame:
        return _doe.gen_sobol(rows, n)

    def _scaleColumnsFromUnit(self, U: np.ndarray, rows):
        return _doe.scale_columns_from_unit(U, rows)

    def _halton(self, n: int, d: int) -> np.ndarray:
        return _doe.halton(n, d)

    def _genFullFactorial(self, rows: List[Dict[str, Any]]) -> pd.DataFrame:
        return _doe.gen_full_factorial(rows)

    # ---- P1-08: one design, previewed and imported row for row ----------------

    DOE_SEED = _doe.DOE_SEED
    LHS_MAXIMIN_RESTARTS = _doe.LHS_MAXIMIN_RESTARTS
    # P2-06: above this a full factorial is refused; previews show at most PREVIEW_MAX_ROWS
    FULL_FACTORIAL_MAX_ROWS = _doe.FULL_FACTORIAL_MAX_ROWS
    PREVIEW_MAX_ROWS = _doe.PREVIEW_MAX_ROWS

    def _designMethod(self) -> str:
        if self._ui.rbFullFact.isChecked():
            return "fullFactorial"
        if self._ui.rbSobol.isChecked():
            return "sobol"
        return "lhs"

    def _samples(self) -> int:
        return int(self._ui.spnSamples.value())

    def _designKey(self, rows: List[Dict[str, Any]]):
        return _doe.design_key(self._designMethod(), self._samples(), rows)

    def _designInfoFor(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        return _doe.design_info(self._designMethod(), self._samples(), rows)

    def _generateDesign(self, rows: List[Dict[str, Any]]) -> pd.DataFrame:
        return _doe.generate_design(self._designMethod(), self._samples(), rows)

    def _designFor(self, rows: List[Dict[str, Any]]) -> pd.DataFrame:
        """The design for these inputs: the cached one if the preview built it."""
        if getattr(self, "_designCache", None) is None:
            self._designCache = _doe.DesignCache()
        return self._designCache.design(self._designMethod(), self._samples(), rows)

    def designInfo(self) -> Dict[str, Any]:
        """Method, seed and options of the design last imported (empty before)."""
        return dict(getattr(self, "_lastDesignInfo", {}) or {})

    def _previewText(self, rows: List[Dict[str, Any]]) -> str:
        if getattr(self, "_designCache", None) is None:
            self._designCache = _doe.DesignCache()
        return _doe.preview_text(self._designMethod(), self._samples(), rows, self._designCache)

    def _overLimitText(self, count: int) -> str:
        return _doe.over_limit_text(count)

    def _checkFullFactorialLimit(self, rows: List[Dict[str, Any]]) -> None:
        _doe.check_full_factorial_limit(rows)

    def _sobol(self, n: int, d: int) -> np.ndarray:
        return _doe.sobol(n, d)


# ---- GW.6 (widget decision solution/13, 2026-12-07) ------------------------------------------------
# About 460 px wide; Samples sits inside Design Method with its label on the left (doe_dialog.ui);
# with no variables the Preview says so instead of pandas' 'Empty DataFrame' text. Code added at
# the module tail so no line the register cites moves.
def _DoEDialog_init_gw6(self, parent, userParams: Dict[str, Dict[str, Any]], maxDoeIndex: int):  # annotated: the dialog fixture recipe reads typing.get_type_hints (GW7-T3)
    _DoEDialog_init_gw6.__wrapped__(self, parent, userParams, maxDoeIndex)
    from PySide6.QtWidgets import QSizePolicy
    self._ui.stackMethod.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    self.setMinimumWidth(460)


def _DoEDialog_refreshPreview_gw6(self):
    if self._ui.tblVars.rowCount() == 0:
        self._ui.txtPreview.setPlainText(self.tr('No variables yet - define user parameters first'))
        return
    _DoEDialog_refreshPreview_gw6.__wrapped__(self)


def _installDoEEmptyPreview(cls):
    import functools
    for attr, fn in (('__init__', _DoEDialog_init_gw6), ('_refreshPreview', _DoEDialog_refreshPreview_gw6)):
        functools.update_wrapper(fn, getattr(cls, attr), assigned=(), updated=())
        setattr(cls, attr, fn)


_installDoEEmptyPreview(DoEDialog)

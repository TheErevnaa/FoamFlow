#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Reusable OpenFOAM Function1 editor (Phase-1 foundation widget).

Edits a scalar ``Function1`` (constant / table / square / scale-squarePulse /
sine) backed by :class:`foamflow.base.function1.Function1`. Intended for reuse by
time / crank-angle boundary conditions, DPM injection flow-rate profiles, and
fvModels source rates, so every consumer shares one editor and one serialiser.
"""

from PySide6.QtWidgets import (
    QWidget, QComboBox, QLineEdit, QFormLayout, QVBoxLayout, QStackedWidget,
    QTableWidget, QTableWidgetItem, QPushButton, QHBoxLayout,
)

from foamflow.base.function1 import Function1, Function1Type


class Function1Editor(QWidget):
    def __init__(self, valueLabel='Value', parent=None):
        super().__init__(parent)
        self._valueLabel = valueLabel

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self._typeCombo = QComboBox()
        self._typeCombo.setObjectName('typeCombo')
        for t in (Function1Type.CONSTANT, Function1Type.TABLE, Function1Type.SQUARE,
                  Function1Type.SCALE, Function1Type.SINE):
            self._typeCombo.addItem(t.value, t)
        self._typeCombo.currentIndexChanged.connect(self._onTypeChanged)
        root.addWidget(self._typeCombo)

        self._stack = QStackedWidget()
        root.addWidget(self._stack)

        self._fields = {}   # (type, key) -> QLineEdit
        self._pageIndex = {}

        self._pageIndex[Function1Type.CONSTANT] = self._addForm(
            Function1Type.CONSTANT, [(self._valueLabel, 'constant')])
        self._pageIndex[Function1Type.TABLE] = self._addTablePage()
        self._pageIndex[Function1Type.SQUARE] = self._addForm(
            Function1Type.SQUARE, [('Amplitude', 'amplitude'), ('Frequency', 'frequency'),
                                   ('Level', 'level'), ('Mark/Space', 'markSpace'), ('Start', 'start')])
        self._pageIndex[Function1Type.SCALE] = self._addForm(
            Function1Type.SCALE, [('Start', 'start'), ('Duration', 'duration'), ('Value', 'value')])
        self._pageIndex[Function1Type.SINE] = self._addForm(
            Function1Type.SINE, [('Amplitude', 'amplitude'), ('Frequency', 'frequency'),
                                 ('Level', 'level'), ('Start', 'start')])

        self._onTypeChanged()

    def _addForm(self, t, rows):
        page = QWidget()
        form = QFormLayout(page)
        for label, key in rows:
            edit = QLineEdit()
            edit.setObjectName(f'function1_{t}_{key}')
            self._fields[(t, key)] = edit
            form.addRow(self.tr(label), edit)
        return self._stack.addWidget(page)

    def _addTablePage(self):
        page = QWidget()
        v = QVBoxLayout(page)
        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels([self.tr('t'), self.tr('value')])
        v.addWidget(self._table)
        btns = QHBoxLayout()
        addBtn = QPushButton(self.tr('Add Row'))
        addBtn.setObjectName('addTablePageAddBtn')
        rmBtn = QPushButton(self.tr('Remove Row'))
        rmBtn.setObjectName('addTablePageRmBtn')
        addBtn.clicked.connect(lambda: self._table.insertRow(self._table.rowCount()))
        rmBtn.clicked.connect(lambda: self._table.removeRow(self._table.currentRow())
                              if self._table.currentRow() >= 0 else None)
        btns.addWidget(addBtn)
        btns.addWidget(rmBtn)
        v.addLayout(btns)
        return self._stack.addWidget(page)

    def _onTypeChanged(self):
        self._stack.setCurrentIndex(self._pageIndex[self._typeCombo.currentData()])

    # ── value access ────────────────────────────────────────────────────────
    def load(self, function1: Function1):
        idx = self._typeCombo.findData(function1.type)
        self._typeCombo.setCurrentIndex(idx if idx >= 0 else 0)
        for (t, key), edit in self._fields.items():
            if t == function1.type:
                edit.setText(str(function1.params.get(key, '')))
        self._table.setRowCount(0)
        for (tt, vv) in function1.table:
            r = self._table.rowCount()
            self._table.insertRow(r)
            self._table.setItem(r, 0, QTableWidgetItem(str(tt)))
            self._table.setItem(r, 1, QTableWidgetItem(str(vv)))
        self._onTypeChanged()

    def toFunction1(self) -> Function1:
        t = self._typeCombo.currentData()
        params = {}
        for (tt, key), edit in self._fields.items():
            if tt == t and edit.text().strip():
                params[key] = edit.text().strip()
        table = []
        if t == Function1Type.TABLE:
            for r in range(self._table.rowCount()):
                ti = self._table.item(r, 0)
                vi = self._table.item(r, 1)
                if ti and vi and ti.text().strip() and vi.text().strip():
                    table.append((ti.text().strip(), vi.text().strip()))
        return Function1(type=t, params=params, table=table)

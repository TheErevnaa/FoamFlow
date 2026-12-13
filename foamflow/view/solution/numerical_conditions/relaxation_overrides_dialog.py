#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Relaxation Factor Overrides dialog (Numerical Conditions page).

The dialog edits the whole table of
``numericalConditions/relaxationOverrides``. What it offers, what it opens
with and what OK stores are the rules of
``foamflow/commands/numerics/relaxation_rules.py``; the operations
``numerics.relaxation_overrides.get`` / ``.set`` call the same rules
(work package S4-2).

* the field combo offers the solver fields and alpha.<phase> of every
  secondary phase (GG-412); it is editable, so any text is taken;
* the target combo offers Auto, fields, equations;
* the factor boxes take numbers from 0 to 1 (the store's schema checks them
  on OK);
* OK keeps the rows with a field and a factor or a final factor, removes
  the stored block and adds the new one, in one batch write; a refusal is
  shown as the writer's first error and the dialog stays open.

The stored block, one override per kept row, in table order::

    <relaxationOverrides>
      <override field="U">
        <factor>0.7</factor>            (left out when the box is empty)
        <finalFactor>0.9</finalFactor>  (left out when the box is empty)
        <target>auto</target>
      </override>
    </relaxationOverrides>

A stored target the combo does not know is shown (and stored again) as Auto;
an empty block is removed by OK.
"""

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
)

from foamflow.commands.inputs import _steps
from foamflow.commands.numerics import relaxation_rules as rules
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter

from foamflow.view.solution.panel_fit import autoSizeColumns
import logging

logger = logging.getLogger(__name__)


class RelaxationOverridesDialog(QDialog):
    # the combos' lists are the rules' (the same objects)
    _targets = rules.TARGETS
    _fields = rules.FIELDS

    @staticmethod
    def _phaseFields():
        """GG-412: alpha.<phase> for each secondary phase of the case."""
        return rules.phase_fields()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Relaxation Factor Overrides'))
        self.resize(620, 340)

        self._validator = QDoubleValidator(0.0, 1.0, 10, self)
        self._validator.setNotation(QDoubleValidator.Notation.ScientificNotation)

        self._table = QTableWidget(0, 4, self)
        self._table.setHorizontalHeaderLabels([
            self.tr('Field'),
            self.tr('Target'),
            self.tr('Factor'),
            self.tr('Final Factor'),
        ])
        self._table.horizontalHeader().setStretchLastSection(True)
        autoSizeColumns(self._table)   # UI-B-009: no one-pixel sideways bar

        addButton = QPushButton(self.tr('Add'), self)
        addButton.setObjectName('initAddButton')
        removeButton = QPushButton(self.tr('Remove'), self)
        removeButton.setObjectName('initRemoveButton')
        addButton.clicked.connect(self._addEmptyRow)
        removeButton.clicked.connect(self._removeSelectedRows)

        actions = QHBoxLayout()
        actions.addWidget(addButton)
        actions.addWidget(removeButton)
        actions.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self._table)
        layout.addLayout(actions)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        for override in rules.read(coredb.CoreDB()):
            self._addRow(
                override['field'],
                override['target'],
                override['factor'],
                override['final_factor'],
            )

    def _addEmptyRow(self):
        self._addRow('', 'auto', '', '')

    def _addRow(self, field, target, factor, finalFactor):
        row = self._table.rowCount()
        self._table.insertRow(row)

        fieldCombo = QComboBox(self)
        fieldCombo.setObjectName('addRowFieldCombo')
        fieldCombo.setEditable(True)
        fieldCombo.addItems(self._fields + self._phaseFields())
        fieldCombo.setEditText(field)
        self._table.setCellWidget(row, 0, fieldCombo)

        targetCombo = QComboBox(self)
        targetCombo.setObjectName('addRowTargetCombo')
        for value, label in self._targets.items():
            targetCombo.addItem(label, value)
        targetCombo.setCurrentIndex(max(0, targetCombo.findData(target)))
        self._table.setCellWidget(row, 1, targetCombo)

        factorEdit = QLineEdit(factor, self)
        factorEdit.setObjectName('addRowFactorEdit')
        factorEdit.setValidator(self._validator)
        self._table.setCellWidget(row, 2, factorEdit)

        finalFactorEdit = QLineEdit(finalFactor, self)
        finalFactorEdit.setObjectName('addRowFinalFactorEdit')
        finalFactorEdit.setValidator(self._validator)
        self._table.setCellWidget(row, 3, finalFactorEdit)

    def _removeSelectedRows(self):
        for row in sorted({index.row() for index in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(row)

    def accept(self):
        rows = []
        for row in range(self._table.rowCount()):
            rows.append({'field': self._table.cellWidget(row, 0).currentText(),
                         'target': self._table.cellWidget(row, 1).currentData(),
                         'factor': self._table.cellWidget(row, 2).text(),
                         'final_factor': self._table.cellWidget(row, 3).text()})
        # OK: numerics.relaxation_overrides.set, run by the command session (VF1), keeps the rows
        # (relaxation_rules.kept), removes the stored block and adds the kept rows (relaxation_rules.steps)

        from foamflow.commands import CommandError, ValidationFailed
        from foamflow.commands.numerics import window_vf1 as route
        if not route.routed():          # no project open: there is no store to save to
            return
        try:
            saved = route.call('numerics.relaxation_overrides.set', {'rows': rows})
        except ValidationFailed as e:
            # a store refusal comes back with the text the batch writer showed (window_vf1.writer_text)
            QMessageBox.critical(self, self.tr('Input Error'), route.writer_text(e))
            return
        except CommandError as e:
            QMessageBox.critical(self, self.tr('Input Error'), e.message)
            return
        warnings = (saved or {}).get('warnings') if isinstance(saved, dict) else None
        if warnings:    # FF-0370: saved; the consequence is named
            QMessageBox.warning(self, self.tr('Relaxation Factor Overrides'), '\n'.join(warnings))
        super().accept()


# ---- GW.6 (widget decision solution/09, 2026-12-07) ------------------------------------------------
# A one-line note above the table, an empty-state hint in it, Add / Remove directly under it and
# Remove only while a row is selected (a row whose cell gets the focus is selected). Code added at
# the module tail so no line the register cites moves.
def _RelaxationOverridesDialog_init_gw6(self, parent=None):
    _RelaxationOverridesDialog_init_gw6.__wrapped__(self, parent)
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel
    from foamflow.view.solution.table_hints import bindRemoveButton, emptyHint
    note = QLabel(self.tr('An override replaces the relaxation factor of one field. Target: Auto, '
                          'the field, or its equation. A blank Final Factor writes no <field>Final '
                          'entry.'), self)
    note.setObjectName('relaxationOverridesNote')
    note.setTextFormat(Qt.TextFormat.PlainText)
    note.setWordWrap(True)
    self.layout().insertWidget(0, note)
    emptyHint(self._table, self.tr('No overrides - press Add'))
    bindRemoveButton(self._table, self.findChild(QPushButton, 'initRemoveButton'))


def _installRelaxationNote(cls):
    import functools
    functools.update_wrapper(_RelaxationOverridesDialog_init_gw6, cls.__init__, assigned=(), updated=())
    cls.__init__ = _RelaxationOverridesDialog_init_gw6


_installRelaxationNote(RelaxationOverridesDialog)

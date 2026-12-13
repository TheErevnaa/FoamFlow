#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QGroupBox,
                               QStyledItemDelegate, QTreeWidget, QTreeWidgetItem)

from foamflow.coredb import coredb
from foamflow.commands.inputs import _steps, potential_patches as rules


logger = logging.getLogger(__name__)


class PotentialPatchTreatmentWidget(QGroupBox):
    """Per-patch boundary type for the velocity potential.

    potentialFoam does not read a boundary type for Phi from anywhere the user
    can see: createFields.H builds it from the PRESSURE field, fixedValue on
    every patch whose pressure patch fixesValue() and zeroGradient on the rest.
    A tutorial that ships its own 0/Phi can disagree with that, and ballValve
    does — its inlet is prghTotalPressure, which fixes a value, yet its Phi
    states zeroGradient there so the potential solve is driven by the outlets
    rather than pinned at the inlet.

    Every row therefore defaults to `Automatic`, which reproduces the inference
    exactly and writes nothing; a row only matters once someone changes it.
    """

    RELATIVE_XPATH = rules.RELATIVE_XPATH

    #: FRZ-15 / S15-2: above this many patches the rows are a list with a combo
    #: editor on demand, not one combo per patch. A combo is about a dozen
    #: widgets; hundreds of them held the GUI thread for seconds.
    ROW_WIDGET_LIMIT = 40

    def __init__(self, rname):
        super().__init__(self.tr('Potential Boundary by Patch'))

        self._rname = rname
        self._combos = {}
        self.setObjectName('potentialPatchTreatments')

        self._layout = QFormLayout(self)
        self.setToolTip(self.tr(
            'Leave a patch on Automatic unless the case needs the potential '
            'boundary to differ from what the pressure field implies.'))

    def _patchNames(self):
        try:
            return [name for _, name, _
                    in coredb.CoreDB().getBoundaryConditions(self._rname)]
        except Exception:
            logger.debug('no boundary list for region %r', self._rname,
                         exc_info=True)
            return []

    def rebuild(self, rname):
        """Repopulate the rows for `rname`'s patches.

        The page exists before any mesh does, so the rows cannot be built in
        __init__.

        QFormLayout.removeRow DELETES the row's label and field — that is what
        keeps a stale combo out of findChild's reach, and it also means the
        widgets must not be touched again afterwards. Dropping the dictionary is
        the whole of the cleanup.
        """
        self._rname = rname
        while self._layout.rowCount():
            self._layout.removeRow(0)
        self._combos = {}

        names = self._patchNames()
        if len(names) > self.ROW_WIDGET_LIMIT:
            self._buildList(names)
            return

        # The list is read again here on purpose: tools/exhaustive_validation
        # reads this loop's spelling to derive the combos' addresses.
        for name in self._patchNames():
            combo = QComboBox()
            combo.setObjectName(f'potentialPatch_{name}')
            combo.addItem(self.tr('Automatic (from the pressure field)'), '')
            combo.addItem(self.tr('Fixed value'), 'fixedValue')
            combo.addItem(self.tr('Zero gradient'), 'zeroGradient')
            self._layout.addRow(name, combo)
            self._combos[name] = combo

    def _choices(self):
        return [(self.tr('Automatic (from the pressure field)'), ''),
                (self.tr('Fixed value'), 'fixedValue'),
                (self.tr('Zero gradient'), 'zeroGradient')]

    def _buildList(self, names):
        """One list row per patch; the choice is edited in a combo built on demand.

        Each row stands in `self._combos` for the combo it replaces, so load and
        appendToWriter read and write it the same way.
        """
        choices = self._choices()
        tree = QTreeWidget()
        tree.setObjectName('potentialPatchList')
        tree.setColumnCount(2)
        tree.setHeaderLabels([self.tr('Patch'), self.tr('Potential boundary')])
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        tree.setMinimumHeight(240)
        tree.setItemDelegateForColumn(1, _TreatmentDelegate(choices, tree))
        tree.setEditTriggers(QAbstractItemView.EditTrigger.CurrentChanged
                             | QAbstractItemView.EditTrigger.SelectedClicked
                             | QAbstractItemView.EditTrigger.DoubleClicked
                             | QAbstractItemView.EditTrigger.EditKeyPressed)
        items = [QTreeWidgetItem([name, '']) for name in names]
        for item in items:
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self._combos = {name: _TreatmentRow(item, choices) for name, item in zip(names, items)}
        for row in self._combos.values():
            row.setCurrentIndex(0)
        tree.addTopLevelItems(items)
        tree.resizeColumnToContents(0)
        self._layout.addRow(tree)

    def load(self):
        # One read for the patches that have a stored choice, instead of one
        # lookup per patch (S15-2): commands/inputs/potential_patches.py.
        stored = rules.read(coredb.CoreDB(), self._rname, self._combos)
        for name, combo in self._combos.items():
            value = stored[name]
            combo.setCurrentIndex(max(combo.findData(value), 0))

    def appendToWriter(self, writer, db):
        """Persist the choices. `db` is only read; `writer` does the writing.

        The rule (which rows are created or set) is `plan` in
        commands/inputs/potential_patches.py; its steps are queued on
        `writer`, which may be any object with append/addElement.
        """
        labels = {'group': self.tr('Potential Boundary by Patch'),
                  'patch': self.tr('Potential Boundary on {}')}
        choices = {}
        for name, combo in self._combos.items():
            # Automatic is '': the rule writes nothing for it unless a row
            # is stored, which then takes '' (back to automatic). A list row
            # answers currentData as the combo does.
            value = combo.currentData() or ''
            choices[name] = value
        stored = rules.stored_state(db, self._rname, self._combos)
        _steps.apply_to_writer(writer, rules.plan(self._rname, choices, stored, labels))
        return True


class _TreatmentRow:
    """A list row in place of a combo: the three calls load and appendToWriter make."""

    def __init__(self, item, choices):
        self._item = item
        self._choices = choices

    def findData(self, value):
        for i, (_, data) in enumerate(self._choices):
            if data == value:
                return i
        return -1

    def setCurrentIndex(self, index):
        text, data = self._choices[index]
        self._item.setText(1, text)
        self._item.setData(1, Qt.ItemDataRole.UserRole, data)

    def currentData(self):
        return self._item.data(1, Qt.ItemDataRole.UserRole)


class _TreatmentDelegate(QStyledItemDelegate):
    """Edits a row's choice in a combo that exists only while it is being edited."""

    def __init__(self, choices, parent):
        super().__init__(parent)
        self._choices = choices

    def createEditor(self, parent, option, index):
        editor = QComboBox(parent)
        for text, data in self._choices:
            editor.addItem(text, data)
        editor.activated.connect(lambda _i, e=editor: self._commit(e))
        return editor

    def _commit(self, editor):
        self.commitData.emit(editor)
        self.closeEditor.emit(editor)

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(max(editor.findData(index.data(Qt.ItemDataRole.UserRole)), 0))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentData(), Qt.ItemDataRole.UserRole)
        model.setData(index, editor.currentText(), Qt.ItemDataRole.DisplayRole)


# R-SOL (one code path, 2026-11-18): the choices store through 'inputs.potential_patches.set'
# (input_route); the former body is appendToWriterLocal.
def _PotentialPatchTreatmentWidget_appendToWriter_routed(self, writer, db):
    """Queue 'inputs.potential_patches.set' on the page's writer (its transaction, its order)."""
    from foamflow.view.widgets import input_route
    if not input_route.can_queue(writer):
        return self.appendToWriterLocal(writer, db)
    values = {name: combo.currentData() or '' for name, combo in self._combos.items()}
    input_route.queue(writer, 'inputs.potential_patches.set', {'region': self._rname, 'values': values},
                      self.tr('Potential Boundary by Patch'))
    return True


PotentialPatchTreatmentWidget.appendToWriterLocal = PotentialPatchTreatmentWidget.appendToWriter
PotentialPatchTreatmentWidget.appendToWriter = _PotentialPatchTreatmentWidget_appendToWriter_routed

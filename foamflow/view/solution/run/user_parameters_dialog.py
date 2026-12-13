#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import IntEnum, auto

import qasync
from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QTreeWidgetItem, QLineEdit, QHeaderView

from foamflow.services.user_parameters import UserParameters
from widgets.async_message_box import AsyncMessageBox
# (FlatPushButton no longer imported: the per-row trash button was removed 2026-12-08)

from foamflow.coredb.batch_parameter_db import BATCH_PARAMETER_PATTERN
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.commands.run import user_parameters as rules
from foamflow.coredb.run_calculation_db import RunCalculationDB
from .user_parameters_dialog_ui import Ui_UserParametersDialog


class Column(IntEnum):
    NAME = 0
    VALUE = auto()
    REMOVE = auto()


class ItemMode(IntEnum):
    ADD = auto()
    EDIT = auto()


class UserParametersDialog(QDialog):
    XPATH = RunCalculationDB.RUN_CALCULATION_XPATH + '/batch/parameters'

    def __init__(self, parent, parameters):
        super().__init__(parent)
        self._ui = Ui_UserParametersDialog()
        self._ui.setupUi(self)

        self._parameters = parameters

        self._ui.parameters.setColumnWidth(Column.REMOVE, 20)
        self._ui.parameters.header().setSectionResizeMode(Column.NAME, QHeaderView.ResizeMode.Stretch)
        self._ui.parameters.header().setMinimumSectionSize(20)    # UI-B-009: no one-pixel sideways bar
        self._ui.parameters.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._connectSignalsSlots()

        for name, data in self._parameters.items():
            self._addItem(name, data['value'], data['usages'] == 0)

    @qasync.asyncSlot()
    async def _accept(self):
        parameters, refusal = rules.check(self._rows())   # S4-6: the checks and the write are rules
        if refusal is not None:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self._refusalText(refusal))
            return
        writer = rules.writer(parameters, self._parameters)
        rules.set_runtime(parameters)
        await self._writeCheckedLocal(writer)

    def _rows(self):
        """The dialog's rows for the rules: the stored parameters, then the added ones."""
        rows = []
        for i in range(self._ui.parameters.topLevelItemCount()):
            item = self._ui.parameters.topLevelItem(i)
            value = self._ui.parameters.itemWidget(item, Column.VALUE).text()
            if item.type() == ItemMode.ADD:
                name = self._ui.parameters.itemWidget(item, Column.NAME).text()
                rows.append(rules.row(name, value, added=True))
            else:
                rows.append(rules.row(item.text(Column.NAME), value, removed=item.isHidden()))
        return rows

    def _refusalText(self, refusal):
        if refusal['code'] == 'empty_name':
            return self.tr('Parameter name cannot be empty at line {}').format(refusal['line'])
        if refusal['code'] == 'duplicate':
            return self.tr('Duplicate parameter name - ') + refusal['name']
        return self.tr('Value must be a float - ') + refusal['name']

    def _connectSignalsSlots(self):
        self._ui.add.clicked.connect(lambda: self._addItem())
        self._ui.ok.clicked.connect(self._accept)
        self._ui.cancel.clicked.connect(self.close)

    def _removeItem(self, item):
        if item.type() == ItemMode.ADD:
            self._ui.parameters.takeTopLevelItem(self._ui.parameters.indexOfTopLevelItem(item))
        else:
            item.setHidden(True)

    # OK of the dialog, in three steps (S4-6):
    #   1. rules.check walks the rows in order and stops at the first refusal
    #      (an added row with no name, a name already given above, a value
    #      that is not a float -- the value of a removed row is checked too);
    #   2. rules.writer collects the store changes and rules.set_runtime sets
    #      the run-time parameters (the reader keeps its case overrides);
    #   3. the write below, shown as an Input Error box when the store refuses.
    # run.user_parameters.set runs the same rules without the dialog.
    # The write keeps its place (line cited by the register). The run-time
    # parameters are set before it, so a write the store refuses leaves them
    # changed: recorded as an S4-6 defect, not fixed.
    async def _writeCheckedLocal(self, writer):
        errorCount = writer.write()
        if errorCount > 0:
            await AsyncMessageBox().information(self, self.tr("Input Error"), writer.firstError().toMessage())
        else:
            self.accept()

    def _addItem(self, name=None, value='0', removable=True):
        mode = ItemMode.ADD if name is None else ItemMode.EDIT

        item = QTreeWidgetItem(self._ui.parameters, mode)
        if mode == ItemMode.ADD:
            nameEdit = QLineEdit()
            nameEdit.setObjectName('addItemNameEdit')
            nameEdit.setValidator(QRegularExpressionValidator(QRegularExpression(BATCH_PARAMETER_PATTERN)))
            self._ui.parameters.setItemWidget(item, Column.NAME, nameEdit)
            nameEdit.setFocus()
        else:
            item.setText(Column.NAME, name)

        self._ui.parameters.setItemWidget(item, Column.VALUE, QLineEdit(value))

        # owner yes 2026-12-08 (v13 audit 8): no per-row trash button any more. Whether a row may be removed
        # (no case uses it) is kept on the row itself; the Remove button under the table acts on the selected
        # row (_selectedRemovable below reads this flag).
        item.setData(Column.NAME, Qt.ItemDataRole.UserRole, bool(removable))
        #



# ---- VF3: OK goes through run.user_parameters.set ---------------------------------------------
# The rows are checked here first (rules.check, the dialog's texts and row order); what they say
# is passed to the operation as values (name -> value) and remove (stored names hidden), and the
# operation sets the run-time parameters and writes the store. The old OK is kept as
# UserParametersDialog._acceptLocal (used only when no project is open).
@qasync.asyncSlot()
async def _UserParametersDialog_accept_routed(self):
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return await self._acceptLocal.__wrapped__(self)
    parameters, refusal = rules.check(self._rows())
    if refusal is not None:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self._refusalText(refusal))
        return
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    values = {n: v for n, v in parameters.items() if v is not None}
    remove = [n for n, v in parameters.items() if v is None and n in self._parameters]
    try:
        session().call('run.user_parameters.set', {'values': values, 'remove': remove})
    except CommandError as exc:
        errors = getattr(exc, 'errors', None) or []
        await AsyncMessageBox().information(self, self.tr("Input Error"),
                                            errors[0]['message'] if errors else exc.message)
        return
    self.accept()


UserParametersDialog._acceptLocal = UserParametersDialog._accept
UserParametersDialog._accept = UserParametersDialog._UserParametersDialog_accept_routed = _UserParametersDialog_accept_routed
# R-SOL (one code path, 2026-11-18): the store write of the old OK is _writeCheckedLocal, reached only
# from UserParametersDialog._acceptLocal (no project open); OK writes through run.user_parameters.set.
UserParametersDialog._writeChecked = UserParametersDialog._writeCheckedLocal


async def _UserParametersDialog_acceptLocal(self):
    """FF-0356: the no-project OK writes the store first and sets the run-time
    parameters only after an accepted write (``rules.apply``), as the operation does."""
    parameters, refusal = rules.check(self._rows())
    if refusal is not None:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self._refusalText(refusal))
        return
    error = rules.apply(parameters, self._parameters)
    if error:
        await AsyncMessageBox().information(self, self.tr('Input Error'), error)
        return
    self.accept()


def _installAcceptLocalWrittenFirst(cls):
    """Bind the write-first local OK on the view's own class; the old body (run time
    set before the write) stays reachable as ``__wrapped__.__wrapped__``."""
    import functools
    old = cls._acceptLocal
    cls._acceptLocal = cls._UserParametersDialog_acceptLocal = qasync.asyncSlot()(_UserParametersDialog_acceptLocal)
    functools.update_wrapper(_UserParametersDialog_acceptLocal, getattr(old, '__wrapped__', old),
                             assigned=(), updated=())


_installAcceptLocalWrittenFirst(UserParametersDialog)


# ---- FF-0358: the name box takes every key; OK refuses a name that is not upper case with the reason
# The box's validator used to drop the keys BATCH_PARAMETER_PATTERN refuses, so a lower-case name
# arrived empty and was refused as "cannot be empty". The box now accepts any word (letters, digits,
# _) and rules.check refuses a name that is not upper case, saying why and what to enter.
_NAME_BOX_PATTERN = '[A-Za-z0-9_]*'


def _UserParametersDialog_addItem_any_case(self, name=None, value='0', removable=True):
    _UserParametersDialog_addItem_any_case.__wrapped__(self, name, value, removable)
    if name is None:
        tree = self._ui.parameters
        item = tree.topLevelItem(tree.topLevelItemCount() - 1)
        nameEdit = tree.itemWidget(item, Column.NAME) if item is not None else None
        if isinstance(nameEdit, QLineEdit):
            nameEdit.setValidator(QRegularExpressionValidator(QRegularExpression(_NAME_BOX_PATTERN), nameEdit))
            nameEdit.setPlaceholderText(self.tr('UPPER_CASE name'))
            nameEdit.setToolTip(self.tr('Batch parameter names are upper case (A-Z, 0-9, _), so they '
                                        'cannot collide with OpenFOAM keywords.'))


def _UserParametersDialog_refusalText_invalid_name(self, refusal):
    if refusal['code'] == 'invalid_name':
        return self.tr(rules.INVALID_NAME).format(
            name=refusal['name'], where=self.tr(' at line {}').format(refusal['line']),
            example=rules._example_name(refusal['name']))
    return _UserParametersDialog_refusalText_invalid_name.__wrapped__(self, refusal)


def _installNameReason(cls):
    """Bind the any-case name box and the invalid-name text on the view's own class;
    the old methods stay reachable as ``__wrapped__``."""
    import functools
    for attr, fn in (('_addItem', _UserParametersDialog_addItem_any_case),
                     ('_refusalText', _UserParametersDialog_refusalText_invalid_name)):
        functools.update_wrapper(fn, getattr(cls, attr), assigned=(), updated=())
        setattr(cls, attr, fn)


_installNameReason(UserParametersDialog)


# ---- GW.6 (widget decision solution/12, 2026-12-07): labelled Add / Remove under the table ----------
# The .ui puts a labelled Add and a Remove button under the table (Add keeps its objectName 'add'),
# condenses the naming rule to one line and spells Cancel. Remove acts on the selected row and is
# enabled only while a removable row (no case uses it) is selected; the per-row trash buttons were
# removed 2026-12-08 (owner yes). The table shows 'No parameters - press Add' while it has no row.
# Code added at the module tail so no line the register cites moves.
def _UserParametersDialog_init_gw6(self, parent, parameters):
    _UserParametersDialog_init_gw6.__wrapped__(self, parent, parameters)
    from foamflow.view.solution.table_hints import bindRemoveButton, emptyHint
    self._emptyHint = emptyHint(self._ui.parameters, self.tr('No parameters - press Add'))
    self._removeBinding = bindRemoveButton(self._ui.parameters, self._ui.remove,
                                           lambda: self._selectedRemovable() is not None)
    self._ui.remove.clicked.connect(self._removeSelected)
    self._ui.parameters.setColumnHidden(Column.REMOVE, True)   # audit 8: the trash column is empty now


def _UserParametersDialog_selectedRemovable(self):
    """The selected visible row when it may be removed (its removable flag: no case uses it), else None."""
    tree = self._ui.parameters
    for item in tree.selectedItems():
        if not item.isHidden() and item.data(Column.NAME, Qt.ItemDataRole.UserRole):
            return item
    return None


def _UserParametersDialog_removeSelected(self):
    item = self._selectedRemovable()
    if item is not None:
        self._removeItem(item)


def _UserParametersDialog_removeItem_gw6(self, item):
    _UserParametersDialog_removeItem_gw6.__wrapped__(self, item)
    self._ui.parameters.clearSelection()
    hint = getattr(self, '_emptyHint', None)
    if hint is not None:
        hint.refresh()
    binding = getattr(self, '_removeBinding', None)
    if binding is not None:
        binding.refresh()


def _installAddRemoveUnderTable(cls):
    import functools
    for attr, fn in (('__init__', _UserParametersDialog_init_gw6),
                     ('_removeItem', _UserParametersDialog_removeItem_gw6)):
        functools.update_wrapper(fn, getattr(cls, attr), assigned=(), updated=())
        setattr(cls, attr, fn)
    cls._selectedRemovable = _UserParametersDialog_selectedRemovable
    cls._removeSelected = _UserParametersDialog_removeSelected


_installAddRemoveUnderTable(UserParametersDialog)

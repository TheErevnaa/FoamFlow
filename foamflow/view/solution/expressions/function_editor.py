# -*- coding: utf-8 -*-
"""User-function editor (W4-EXPR-03 A2).

Pure, typed user functions ``name(args) = expression`` are managed next to the
expressions they serve: the Expressions page carries a "User Functions" group
(list + Add / Edit / Delete).  Every save and delete goes through
``results().expressions`` (EXP-14/15/16), so the editor accepts exactly what the
API accepts; a refusal is shown inline, typed (``code``), and the dialog stays
open with the user's text intact.

Definition syntax (one line)::

    twice(x) = 2*x
    speedSq(v: vector) = mag(v)*mag(v)
    scaled(a: scalar [0 1 -1 0 0 0 0], k) = a*k

A parameter is ``name``, ``name: type`` or ``name: type [dims]``; the type is
``scalar`` (default) or ``vector``.
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from foamflow.view.solution.panel_fit import setThemedColor
from foamflow.view.theming import status_colors

# S4-unlisted: the definition syntax and the saves are the rules of the family
# ``expressions`` (foamflow/commands/expressions/rules.py), shared with the
# operations expressions.function.parse / .save / .remove / functions.list.
from foamflow.commands.expressions import rules as _fn
from foamflow.commands.expressions.rules import (  # noqa: F401 -- re-exported
    DefinitionSyntaxError, describe_refusal, format_definition, parse_definition)


def _api():
    return _fn.api()


class FunctionDialog(QDialog):
    """Create or edit one user function; saves through results().expressions."""

    def __init__(self, parent, record=None):
        super().__init__(parent)
        self._record = record
        self.setWindowTitle(self.tr('User Function'))
        self.definition = QLineEdit(format_definition(record) if record else '', self)
        self.definition.setObjectName('definition')
        self.definition.setPlaceholderText('twice(x) = 2*x')
        self.resultType = QComboBox(self)
        self.resultType.setObjectName('resultType')
        self.resultType.addItem(self.tr('scalar'), 'scalar')
        self.resultType.addItem(self.tr('vector'), 'vector')
        if record is not None:
            self.resultType.setCurrentIndex(max(0, self.resultType.findData(record.result_type)))
        self.resultDims = QLineEdit((record.result_dims or '') if record else '', self)
        self.resultDims.setObjectName('resultDims')
        self.resultDims.setPlaceholderText(self.tr('optional, e.g. [0 1 -1 0 0 0 0]'))
        self.description = QLineEdit(record.description if record else '', self)
        self.description.setObjectName('description')

        definitionGroup = QGroupBox(self.tr('Definition'), self)
        form = QFormLayout(definitionGroup)
        form.addRow(self.tr('Function'), self.definition)
        form.addRow(self.tr('Description'), self.description)
        resultGroup = QGroupBox(self.tr('Result'), self)
        rform = QFormLayout(resultGroup)
        rform.addRow(self.tr('Type'), self.resultType)
        rform.addRow(self.tr('Dimensions'), self.resultDims)

        self.status = QLabel(self)
        self.status.setObjectName('status')
        self.status.setWordWrap(True)

        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self._buttons.accepted.connect(self.save)
        self._buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(definitionGroup)
        layout.addWidget(resultGroup)
        layout.addWidget(self.status)
        layout.addWidget(self._buttons)
        # GW.6 (widget decision solution/16, 2026-12-07): about 400 px wide, so the placeholders
        # ('optional, e.g. [0 1 -1 0 0 0 0]', the function example) show in full.
        self.setMinimumWidth(400)
        self.savedId = record.id if record else None

    def values(self) -> dict:
        """The dialog's input as the plain dict of expressions.function.save."""
        return {'definition': self.definition.text(), 'result_type': self.resultType.currentData(),
                'result_dims': self.resultDims.text(), 'description': self.description.text()}

    def spec(self) -> dict:
        return _fn.spec_from(self.values())

    def _refuse(self, text):
        self.status.setText('✗ ' + text)
        setThemedColor(self.status, status_colors.danger)

    def save(self) -> bool:
        """Commit through the API; on refusal stay open and show the typed error inline."""
        from foamflow.services.results_api.errors import ResultsApiError
        try:
            spec = self.spec()
        except DefinitionSyntaxError as exc:
            self._refuse(f'[definition_syntax] {exc.path}: {exc}')
            return False
        try:
            saved = _fn.save_spec(spec, self._record)  # expressions.function.save
        except ResultsApiError as exc:
            self._refuse(describe_refusal(exc))
            return False
        self.savedId = saved
        self.status.setText('')
        self.accept()
        return True


class FunctionsGroup(QGroupBox):
    """The "User Functions" group on the Expressions page."""

    def __init__(self, parent):
        super().__init__(self.tr('User Functions'), parent)
        self.setObjectName('userFunctions')
        self.list = QListWidget(self)
        self.list.setObjectName('functionList')
        self.add = QPushButton(self.tr('Add'), self)
        self.add.setObjectName('addFunction')
        self.edit = QPushButton(self.tr('Edit'), self)
        self.edit.setObjectName('editFunction')
        self.delete = QPushButton(self.tr('Delete'), self)
        self.delete.setObjectName('deleteFunction')
        self.status = QLabel(self)
        self.status.setObjectName('functionStatus')
        self.status.setWordWrap(True)

        buttons = QHBoxLayout()
        buttons.addWidget(self.add)
        buttons.addWidget(self.edit)
        buttons.addWidget(self.delete)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.status)
        layout.addLayout(buttons)

        self.add.clicked.connect(lambda: self.openDialog(None))
        self.edit.clicked.connect(lambda: self.current() is not None and self.openDialog(self.current()))
        self.delete.clicked.connect(self.deleteCurrent)
        self.list.itemDoubleClicked.connect(lambda *_: self.openDialog(self.current()))
        self.load()

    def load(self):
        self.list.clear()
        try:
            records = _fn.function_records()  # expressions.functions.list
        except Exception as exc:  # noqa: BLE001 -- no case open: an empty, disabled group
            self.status.setText(describe_refusal(exc))
            records = ()
        for r in records:
            item = QListWidgetItem(format_definition(r))
            item.setData(256, r)
            item.setToolTip(_fn.list_tooltip(r))
            self.list.addItem(item)

    def current(self):
        item = self.list.currentItem()
        return item.data(256) if item is not None else None

    def dialog(self, record=None) -> FunctionDialog:
        return FunctionDialog(self, record)

    def openDialog(self, record):
        if record is None and self.sender() is self.edit:
            return
        d = self.dialog(record)
        if d.exec() == QDialog.Accepted:
            self.status.setText('')
            self.load()

    def deleteCurrent(self) -> bool:
        from foamflow.services.results_api.errors import ResultsApiError
        record = self.current()
        if record is None:
            return False
        try:
            _fn.remove_function(record.id, record.etag)  # expressions.function.remove
        except ResultsApiError as exc:
            self.status.setText('✗ ' + describe_refusal(exc))
            setThemedColor(self.status, status_colors.danger)
            return False
        self.status.setText('')
        self.load()
        return True


# ---- R-SOL (one code path, 2026-11-18): the User Function dialog's OK and the group's Delete call
# expressions.function.save / expressions.function.remove; the inline refusal shows the results
# layer's error as before. The former bodies stay as saveLocal and deleteCurrentLocal.
def _refusalOf(exc):
    """The results layer's error behind a command error (what describe_refusal names)."""
    from foamflow.services.results_api.errors import ResultsApiError
    cause = getattr(exc, 'cause', None) or exc.__cause__
    return cause if isinstance(cause, ResultsApiError) else exc


def _projectOpen() -> bool:
    from foamflow.coredb import coredb
    return coredb.loaded()


def _FunctionDialog_save_routed(self) -> bool:
    """OK: 'expressions.function.save' through the session; on refusal stay open, typed error inline."""
    if not _projectOpen():
        return self.saveLocal()
    try:
        self.spec()
    except DefinitionSyntaxError as exc:
        self._refuse(f'[definition_syntax] {exc.path}: {exc}')
        return False
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    record = self._record
    params = dict(self.values(), id=str(record.id) if record is not None else '',
                  etag=str(record.etag or '') if record is not None else '')
    try:
        saved = session().call('expressions.function.save', params)
    except CommandError as exc:
        self._refuse(describe_refusal(_refusalOf(exc)))
        return False
    self.savedId = saved['id']
    self.status.setText('')
    self.accept()
    return True


def _FunctionsGroup_deleteCurrent_routed(self) -> bool:
    """Delete: 'expressions.function.remove' through the session (refused while something calls it)."""
    if not _projectOpen():
        return self.deleteCurrentLocal()
    record = self.current()
    if record is None:
        return False
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        session().call('expressions.function.remove',
                       {'id': str(record.id), 'etag': str(record.etag or ''), 'confirm': True})
    except CommandError as exc:
        self.status.setText('✗ ' + describe_refusal(_refusalOf(exc)))
        setThemedColor(self.status, status_colors.danger)
        return False
    self.status.setText('')
    self.load()
    return True


FunctionDialog.saveLocal = FunctionDialog.save
FunctionDialog.save = _FunctionDialog_save_routed
FunctionsGroup.deleteCurrentLocal = FunctionsGroup.deleteCurrent
FunctionsGroup.deleteCurrent = _FunctionsGroup_deleteCurrent_routed

# -*- coding: utf-8 -*-
from __future__ import annotations

from PySide6.QtWidgets import (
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

from foamflow.base.expression.expression import ExpressionConfiguration
from foamflow.commands.expressions import page_rules as rules
from foamflow.view.solution.panel_fit import setThemedColor
from foamflow.view.theming import status_colors
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.dimension_set_widget import DimensionSetWidget


class ExpressionDialog(QDialog):
    def __init__(self, parent, data: ExpressionConfiguration | None = None):
        super().__init__(parent)
        self._data = data or rules.new_configuration()
        self.setWindowTitle(self.tr('Expression'))
        self.name = QLineEdit(self._data.name, self)
        self.name.setObjectName('name')
        self.expression = QLineEdit(self._data.expressionText, self)
        self.expression.setObjectName('expression')
        self.dimensions = DimensionSetWidget(self)
        self.dimensions.setDimensionString(self._data.dimensions)
        self.fieldName = QLineEdit(self._data.fieldName, self)
        self.fieldName.setObjectName('fieldName')
        self.region = QLineEdit(self._data.region, self)
        self.region.setObjectName('region')

        form = QFormLayout()
        form.addRow(self.tr('Name'), self.name)
        form.addRow(self.tr('Expression'), self.expression)
        form.addRow(self.tr('Dimensions'), self.dimensions)
        form.addRow(self.tr('Field Name'), self.fieldName)
        form.addRow(self.tr('Region'), self.region)

        # Plan E1: inline validation status, shown beneath the editor so a
        # no-code user knows whether the expression will work before saving.
        self._status = QLabel(self)
        self._status.setWordWrap(True)

        # Plan E2: read-only preview of what OpenFOAM will receive.
        self._previewGroup = QGroupBox(self.tr('Generated OpenFOAM Output (preview)'), self)
        previewForm = QFormLayout(self._previewGroup)
        muted = status_colors.muted
        self._previewResultType = QLabel(self)
        setThemedColor(self._previewResultType, muted)
        self._previewFieldName = QLabel(self)
        setThemedColor(self._previewFieldName, muted)
        self._previewFoName = QLabel(self)
        setThemedColor(self._previewFoName, muted)
        self._previewReferenced = QLabel(self)
        setThemedColor(self._previewReferenced, muted)
        self._previewReferenced.setWordWrap(True)
        previewForm.addRow(self.tr('Result type:'), self._previewResultType)
        previewForm.addRow(self.tr('Generated field:'), self._previewFieldName)
        previewForm.addRow(self.tr('Function object:'), self._previewFoName)
        previewForm.addRow(self.tr('Referenced fields:'), self._previewReferenced)

        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._status)
        layout.addWidget(self._previewGroup)
        layout.addWidget(self._buttons)

        # Re-validate live on any change.
        self.name.textChanged.connect(self._revalidate)
        self.expression.textChanged.connect(self._revalidate)
        self.fieldName.textChanged.connect(self._revalidate)
        self.region.textChanged.connect(self._revalidate)
        self.dimensions.dimensionChanged.connect(self._revalidate)
        self._revalidate()
        self.setMinimumWidth(self.minimumSizeHint().width())   # UI-B-007: no clipped exponent boxes

    def _currentConfig(self) -> ExpressionConfiguration:
        """A throwaway config reflecting the current widget values."""
        return rules.configured(self._data, self.values())

    def values(self) -> dict:
        """The dialog's values as the expressions.expression.* commands take them."""
        return {'name': self.name.text(), 'expression': self.expression.text(),
                'dimensions': self.dimensions.dimensionString(), 'field_name': self.fieldName.text(),
                'region': self.region.text()}

    def validationResult(self):
        """Run parser/type/dimension validation for the current widget state."""
        cfg = self._currentConfig()
        return rules.validation(cfg), cfg

    def _revalidate(self):
        ok_button = self._buttons.button(QDialogButtonBox.Ok)
        result = rules.check(self._currentConfig())    # the expressions.expression.check rule
        state = result['state']

        # Name is always required.
        if state == 'no_name':
            self._status.setText(self.tr('⚠ Name is required.'))
            setThemedColor(self._status, status_colors.danger)
            ok_button.setEnabled(False)
            self._clearPreview()
            return

        if state == 'empty':
            self._status.setText(self.tr('Enter an expression to validate.'))
            setThemedColor(self._status, lambda: status_colors.token('text.secondary'))
            ok_button.setEnabled(False)
            self._clearPreview()
            return

        if state in ('invalid', 'collision'):     # W4 MON-EXPR P-RMEX-7: a name collision too
            msg = result['message'] or self.tr('Invalid expression.')
            self._status.setText('✗ ' + msg)
            setThemedColor(self._status, status_colors.danger)
            ok_button.setEnabled(False)
            self._clearPreview()
            return

        type_name = result['type_name']
        status = self.tr('✓ Valid {0} expression.').format(type_name)
        if result['warning']:
            status += '  ' + result['warning']
        self._status.setText(status)
        setThemedColor(self._status, status_colors.success)
        ok_button.setEnabled(True)

        preview = result['preview']
        self._previewResultType.setText(preview['result_type'])
        self._previewFieldName.setText(preview['field_name'])
        self._previewFoName.setText(preview['function_object'])
        self._previewReferenced.setText(', '.join(preview['referenced_fields']) or '—')

    def _clearPreview(self):
        for lbl in (self._previewResultType, self._previewFieldName,
                    self._previewFoName, self._previewReferenced):
            lbl.setText('—')

    def data(self):
        self._data.name = self.name.text().strip()
        self._data.expressionText = self.expression.text().strip()
        self._data.dimensions = self.dimensions.dimensionString()
        self._data.fieldName = self.fieldName.text().strip()
        self._data.region = self.region.text().strip()
        return self._data


class ExpressionsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._list = QListWidget(self)
        self._list.setObjectName('list')
        self._add = QPushButton(self.tr('Add'), self)
        self._add.setObjectName('add')
        self._edit = QPushButton(self.tr('Edit'), self)
        self._edit.setObjectName('edit')
        self._delete = QPushButton(self.tr('Delete'), self)
        self._delete.setObjectName('delete')

        buttons = QHBoxLayout()
        buttons.addWidget(self._add)
        buttons.addWidget(self._edit)
        buttons.addWidget(self._delete)
        buttons.addStretch(1)

        title = QLabel(self.tr('Expressions'), self)
        font = title.font()
        font.setPointSize(14)
        font.setBold(True)
        title.setFont(font)

        # Plan E3: use-site view — show which reports consume the selected
        # expression's field.
        self._usage = QLabel(self)
        self._usage.setWordWrap(True)
        setThemedColor(self._usage, status_colors.muted)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(self._list, 1)
        layout.addWidget(self._usage)
        layout.addLayout(buttons)

        self._add.clicked.connect(self._addExpression)
        self._edit.clicked.connect(self._editExpression)
        self._delete.clicked.connect(self._deleteExpression)
        self._list.currentItemChanged.connect(lambda *_: self._updateUsage())
        self._load()

    @staticmethod
    def _reportsUsing(expression_uuid):
        """Names of saved function-object reports referencing this expression."""
        from foamflow.base.report.report import ReportManager
        ref = str(expression_uuid)
        return [report.name for report in ReportManager.getFunctionObjectReports()
                if ref in report.expressionRefs]

    def _updateUsage(self):
        item = self._list.currentItem()
        if item is None:
            self._usage.setText('')
            return
        users = _consumersOf(item.data(256).uuid)  # FA-A41-4: every slot, as Delete does
        if users:
            self._usage.setText(self.tr('Used by: {0}').format(
                ', '.join(f'{kind} "{name}"' for kind, _, name, _ in users)))
        else:
            self._usage.setText(self.tr('Not used by any report, monitor or expression.'))

    def _load(self):
        self._list.clear()
        for expression in rules.expression_records():
            item = QListWidgetItem(rules.list_text(expression))
            item.setData(256, expression)
            self._list.addItem(item)
        self._updateUsage()

    def _addExpression(self):
        dialog = ExpressionDialog(self)
        if dialog.exec() == QDialog.Accepted:
            rules.add(dialog.data())
            self._load()

    def _editExpression(self):
        # replaced below (AH RF P2-01): the edit goes through results().expressions
        _editExpressionKeepingReferences(self)

    def _deleteExpression(self):
        # replaced below (P-RMEX-28): a consumed expression is refused
        _deleteExpressionRefusingConsumers(self)

# --------------------------------------------------------------------------- #
# W4 MON-EXPR P-RMEX-7: the dialog enabled OK for a name (or output field) that
# collides with a saved expression, a user function or a case field, and the
# page then saved it.  The E5 namespace check results().expressions applies
# (checkExpressionNames -> NameCollisionError) runs on every revalidation: it is
# the ``collision`` state of commands/expressions/page_rules.check.
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# W4-EXPR-03 A2: user functions are managed where expressions are -- a grouped
# "User Functions" editor below the expression list (function_editor.py).
# --------------------------------------------------------------------------- #
def _initWithFunctions(init):
    def wrapped(self, parent):
        init(self, parent)
        from foamflow.view.solution.expressions.function_editor import FunctionsGroup
        self.functions = FunctionsGroup(self)
        self.layout().addWidget(self.functions, 1)
    wrapped.__wrapped__ = init
    return wrapped


ExpressionsPage.__init__ = _initWithFunctions(ExpressionsPage.__init__)


# --------------------------------------------------------------------------- #
# W4 MON-EXPR P-RMEX-28 (REP Phase F item 3): Delete asked "Delete anyway?"
# for an expression a report uses and then removed it unchecked, leaving the
# report consuming a field nothing produces.  It is now refused, as EXP-10
# remove refuses it: every registered consumer slot (REP's report slot, the
# monitor slot, expressions that read it) is consulted and the message names
# the consumers; the expression stays stored.
# --------------------------------------------------------------------------- #
def _consumersOf(expression_uuid) -> list:
    """(kind, id, name, slot) of every consumer of the expression, REP's slot included."""
    return rules.consumers(expression_uuid)


def _deleteExpressionRefusingConsumers(self):
    item = self._list.currentItem()
    if item is None:
        return
    expression = item.data(256)
    from PySide6.QtWidgets import QMessageBox
    consumers = rules.remove(expression.uuid)      # [] when it was removed
    if not consumers:
        self._load()
        return
    QMessageBox.warning(
        self, self.tr('Delete Expression'),
        self.tr('Expression "{0}" is used by {1}.\n\n'
                'Remove it from those first.').format(
            expression.name, ', '.join(f'{kind} "{name}"' for kind, _, name, _ in consumers)))


_deleteExpressionRefusingConsumers.__wrapped__ = ExpressionsPage._deleteExpression
ExpressionsPage._deleteExpression = _deleteExpressionRefusingConsumers


# --------------------------------------------------------------------------- #
# P-A5D-8 (fx2): the list was read only at construction, and the page object is
# kept between visits, so an expression renamed/added/removed elsewhere (the
# results().expressions API, a script) still showed its old entry. The page now
# re-reads the stored expressions whenever it is shown, keeping the selected
# expression selected (by uuid).
# --------------------------------------------------------------------------- #
def _showEventReloading(self, ev):
    item = self._list.currentItem()
    selected = item.data(256).uuid if item is not None else None
    self._load()
    for row in range(self._list.count()):
        if self._list.item(row).data(256).uuid == selected:
            self._list.setCurrentRow(row)
            break
    ContentPage.showEvent(self, ev)


ExpressionsPage.showEvent = _showEventReloading


# --------------------------------------------------------------------------- #
# W4 A5 (a5b) P-A5B-1: a graphic, plot or report of an expression's output
# field needs the field written (EXP-19 materialize); the Graphic dialog
# refuses with "materialize it first (Expressions > Materialize ...)", but the
# Expressions page offered no Materialize action, so the GUI dead-ended.  The
# page now has one: it runs results().expressions.materialize for the selected
# expression at the latest or at every written time, as a background job, and
# shows the written files or the typed refusal inline.
# --------------------------------------------------------------------------- #
MATERIALIZE_TIMES = rules.MATERIALIZE_TIMES


def _materializeStatus(self, text, colour):
    self._materializeStatus.setText(text)
    self._materializeStatus.setStyleSheet(f'color: {colour};')


def materializeSelected(self):
    """Start EXP-19 for the selected expression; returns the asyncio task (or None)."""
    import asyncio
    item = self._list.currentItem()
    if item is None:
        _materializeStatus(self, self.tr('Select an expression to materialize.'), status_colors.danger())
        return None
    expression = item.data(256)
    times = self._materializeTimes.currentData()
    from foamflow.services.results_api.errors import ResultsApiError
    from foamflow.view.solution.expressions.function_editor import describe_refusal
    try:
        job = rules.materialize_start(expression.uuid, times)
    except ResultsApiError as exc:
        _materializeStatus(self, '✗ ' + describe_refusal(exc), status_colors.danger())
        return None
    self._materialize.setEnabled(False)
    _materializeStatus(self, self.tr('Materializing {0}…').format(expression.name), status_colors.muted())

    async def finish():
        try:
            receipt = await job.result()
        except ResultsApiError as exc:
            _materializeStatus(self, '✗ ' + describe_refusal(exc), status_colors.danger())
            return None
        except Exception as exc:  # noqa: BLE001 -- shown, never swallowed
            _materializeStatus(self, f'✗ {type(exc).__name__}: {exc}', status_colors.danger())
            return None
        finally:
            self._materialize.setEnabled(True)
        _materializeStatus(self, self.tr('✓ {0} written at time(s) {1} ({2} file(s)).').format(
            expression.name, ', '.join(receipt.times), len(receipt.files)), status_colors.success())
        return receipt

    self._materializeTask = _agCancelWithProject(asyncio.get_event_loop().create_task(finish()), job)
    return self._materializeTask


def _initWithMaterialize(init):
    def wrapped(self, parent):
        init(self, parent)
        from PySide6.QtWidgets import QComboBox
        self._materializeTimes = QComboBox(self)
        self._materializeTimes.setObjectName('materializeTimes')
        for text, value in MATERIALIZE_TIMES:
            self._materializeTimes.addItem(self.tr(text), value)
        self._materialize = QPushButton(self.tr('Materialize'), self)
        self._materialize.setObjectName('materialize')
        self._materialize.setToolTip(self.tr('Write the selected expression\'s output field into the time '
                                             'folder(s), so graphics, plots and reports can show it.'))
        self._materializeStatus = QLabel(self)
        self._materializeStatus.setObjectName('materializeStatus')
        self._materializeStatus.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self._materialize)
        row.addWidget(self._materializeTimes)
        row.addWidget(self._materializeStatus, 1)
        layout = self.layout()
        layout.insertLayout(layout.indexOf(self._usage) + 2, row)
        self._materialize.clicked.connect(lambda: materializeSelected(self))
    wrapped.__wrapped__ = init
    return wrapped


ExpressionsPage.materializeSelected = materializeSelected
ExpressionsPage.__init__ = _initWithMaterialize(ExpressionsPage.__init__)


# --------------------------------------------------------------------------- #
# W4 fx4 P-A5B-3: after an upstream expression (or a user function it calls)
# is edited, the files written by Materialize are stale, but the status kept
# showing "✓ ... (1 file(s))".  Two corrections, page-local:
#   * the count names every field file the job rewrote -- the selected
#     expression's own file plus the files of the expressions it depends on
#     (EXP-19 writes the whole dependency closure);
#   * each materialized expression's definition fingerprint (the etags of every
#     expression/function in its closure) is kept; when it no longer matches,
#     the status says the written files are outdated and names them.
# --------------------------------------------------------------------------- #
def _ff4ClosureFingerprint(eid):
    """{expression id: (name, field name)} of the closure and the sorted (id, etag) fingerprint, or (None, None)."""
    return rules.closure_fingerprint(eid)


def _ff4StaleNames(self):
    stale = []
    for eid, rec in list(getattr(self, '_ff4Materialized', {}).items()):
        _names, fp = _ff4ClosureFingerprint(eid)
        if fp != rec['fingerprint']:
            stale.append(rec['name'])
    return stale


def _ff4RefreshMaterializeStatus(self):
    if getattr(self, '_materializeStatus', None) is None:
        return
    stale = _ff4StaleNames(self)
    if stale:
        times = sorted({t for rec in self._ff4Materialized.values() for t in rec['times']}, key=float)
        _materializeStatus(self, self.tr('⚠ Outdated: the written field(s) of {0} at time(s) {1} are stale -- '
                                         'an expression or function they use changed after Materialize. '
                                         'Materialize again.').format(', '.join(stale), ', '.join(times)),
                           status_colors.warning())


def _ff4MaterializeSelectedTracked(self):
    import asyncio
    import time as _time
    from pathlib import Path
    item = self._list.currentItem()
    expression = item.data(256) if item is not None else None
    started = _time.time()
    closure = {}
    if expression is not None:
        names, _fp = _ff4ClosureFingerprint(expression.uuid)
        for eid in (names or {}):
            closure[eid] = _ff4ClosureFingerprint(eid)[1]
        closure_names = names or {}
    task = _ff4MaterializeSelectedTracked.__wrapped__(self)
    if task is None:
        return None

    async def tracked():
        receipt = await task
        if receipt is None:
            return None
        paths = rules.rewritten_files(receipt, closure_names, started)
        store = self.__dict__.setdefault('_ff4Materialized', {})
        for eid, fp in closure.items():
            if fp is not None:
                store[eid] = {'name': closure_names[eid][0], 'fingerprint': fp, 'times': tuple(receipt.times)}
        rewritten = sorted(Path(p).name for p in paths)
        _materializeStatus(self, self.tr('✓ {0} written at time(s) {1} ({2} file(s)). Rewritten: {3}.').format(
            expression.name, ', '.join(receipt.times), len(paths), ', '.join(rewritten)), status_colors.success())
        _ff4RefreshMaterializeStatus(self)
        return receipt

    self._materializeTask = _agCancelWithProject(asyncio.get_event_loop().create_task(tracked()))
    return self._materializeTask


_ff4MaterializeSelectedTracked.__wrapped__ = ExpressionsPage.materializeSelected
ExpressionsPage.materializeSelected = _ff4MaterializeSelectedTracked


def _ff4LoadThenRefresh(load):
    def wrapped(self):
        load(self)
        _ff4RefreshMaterializeStatus(self)
    wrapped.__wrapped__ = load
    return wrapped


ExpressionsPage._load = _ff4LoadThenRefresh(ExpressionsPage._load)


def _ff4InitWithStaleTracking(init):
    def wrapped(self, parent):
        init(self, parent)
        self._materialize.clicked.disconnect()
        self._materialize.clicked.connect(lambda: self.materializeSelected())
        functions = getattr(self, 'functions', None)
        if functions is not None and hasattr(functions, 'load'):
            group_load = functions.load

            def load_then_refresh(*a, **k):
                out = group_load(*a, **k)
                _ff4RefreshMaterializeStatus(self)
                return out
            functions.load = load_then_refresh
    wrapped.__wrapped__ = init
    return wrapped


ExpressionsPage.__init__ = _ff4InitWithStaleTracking(ExpressionsPage.__init__)


# --------------------------------------------------------------------------- #
# AG RS 4: closing the project stops a Materialize in flight. The page task
# was a bare task no owner held, and the Results job behind it is shielded
# (``Job.result`` awaits ``asyncio.shield(job._task)``), so after the project
# closed the job went on writing field files. Now a watcher held by the
# project cancels the page task when the project closes, and a page task that
# ends cancelled cancels its Results job.
# --------------------------------------------------------------------------- #
async def _agWatchPageTask(task, job):
    import asyncio
    try:
        await asyncio.wait({task})
    except asyncio.CancelledError:          # the project closed (tasks.cancel_project)
        task.cancel()
        if job is not None:
            job.cancel()
        raise


def _agCancelJobIfCancelled(job, task):
    if task.cancelled():
        job.cancel()


def _agCancelWithProject(task, job=None):
    """Hold ``task`` (a Materialize page task) with the project; when it is
    cancelled, cancel ``job`` (its shielded Results job) too. Returns ``task``."""
    import functools
    from foamflow.core_utils import tasks
    tasks.spawn(_agWatchPageTask(task, job), owner=tasks.PROJECT,
                name='materialize: stop with the project', report=False)
    if job is not None:
        task.add_done_callback(functools.partial(_agCancelJobIfCancelled, job))
    return task


# --------------------------------------------------------------------------- #
# AH RF P2-01: Edit saved the dialog with ExpressionManager.updateExpression,
# unchecked: a renamed expression left its dependants' formulas naming the old
# symbol, and a changed output field left monitors and reports reading the old
# field. Edit now goes through results().expressions in ONE transaction: a
# rename is EXP-08 (dependant formulas follow, a consumed label-derived field is
# pinned), the other changes are EXP-07 (a moved output field moves every
# consumer, both report stores included; dependants are revalidated). A refusal
# keeps the stored expression unchanged and names the reason.
# The usage line counts every report that references the expression by id.
# --------------------------------------------------------------------------- #
def applyExpressionEdit(before, after) -> None:
    """Store the dialog's ``after`` over the stored ``before`` atomically (raises ResultsApiError)."""
    rules.apply_edit(before, after)


def _editExpressionKeepingReferences(self):
    import copy
    item = self._list.currentItem()
    if item is None:
        return
    before = copy.deepcopy(item.data(256))
    dialog = ExpressionDialog(self, copy.deepcopy(before))
    if dialog.exec() != QDialog.Accepted:
        return
    from PySide6.QtWidgets import QMessageBox
    from foamflow.services.results_api.errors import ResultsApiError
    from foamflow.view.solution.expressions.function_editor import describe_refusal
    try:
        applyExpressionEdit(before, dialog.data())
    except ResultsApiError as exc:
        QMessageBox.warning(self, self.tr('Edit Expression'),
                            self.tr('Expression "{0}" was not changed: {1}').format(
                                before.name, describe_refusal(exc)))
    self._load()


_editExpressionKeepingReferences.__wrapped__ = ExpressionsPage._editExpression
ExpressionsPage._editExpression = _editExpressionKeepingReferences


def _reportsUsingEitherStore(expression_uuid):
    """Names of saved reports (function-object reports and definitions) referencing the expression."""
    return rules.report_names(expression_uuid)


ExpressionsPage._reportsUsing = staticmethod(_reportsUsingEitherStore)


# ---- VF3 (VF3-D2): Add and Edit go through expressions.expression.add / .edit ----------------------
# The dialog is opened and checked as before; its OK values are the operation's plain values (label,
# text, dimensions, output field, region), so the store write runs in the operation's transaction with
# its events. An edit the store refuses shows the same box with the same words (the refusal of the
# results layer is the operation error's cause). The old bodies are kept as _addExpressionLocal and
# _editExpressionLocal and run only when no project is open.
def _projectOpen():
    from foamflow.coredb import coredb
    return coredb.loaded()


def _plainValues(cfg) -> dict:
    return {'name': cfg.name, 'expression': cfg.expressionText, 'dimensions': cfg.dimensions,
            'field_name': cfg.fieldName or '', 'region': cfg.region or ''}


def _ExpressionsPage_addExpression_routed(self):
    if not _projectOpen():
        return self._addExpressionLocal()
    dialog = ExpressionDialog(self)
    if dialog.exec() == QDialog.Accepted:
        from PySide6.QtWidgets import QMessageBox
        from foamflow.commands import session
        from foamflow.commands.errors import CommandError
        from foamflow.services.results_api.errors import ResultsApiError
        from foamflow.view.solution.expressions.function_editor import describe_refusal
        cfg = dialog.data()
        # the id the dialog drew: its preview named the function object from it
        try:
            session().call('expressions.expression.add', dict(_plainValues(cfg), id=str(cfg.uuid)))
        except CommandError as exc:          # FF-0815 (6): a refused add is shown, as the edit's refusal is
            cause = exc.__cause__
            reason = describe_refusal(cause) if isinstance(cause, ResultsApiError) else exc.message
            QMessageBox.warning(self, self.tr('Add Expression'),
                                self.tr('Expression "{0}" was not added: {1}').format(cfg.name, reason))
        self._load()


def _ExpressionsPage_editExpression_routed(self):
    if not _projectOpen():
        return self._editExpressionLocal()
    import copy
    item = self._list.currentItem()
    if item is None:
        return
    before = copy.deepcopy(item.data(256))
    dialog = ExpressionDialog(self, copy.deepcopy(before))
    if dialog.exec() != QDialog.Accepted:
        return
    from PySide6.QtWidgets import QMessageBox
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    from foamflow.services.results_api.errors import ResultsApiError
    from foamflow.view.solution.expressions.function_editor import describe_refusal
    try:
        session().call('expressions.expression.edit', dict(_plainValues(dialog.data()), id=str(before.uuid)))
    except CommandError as exc:
        cause = exc.__cause__
        reason = describe_refusal(cause) if isinstance(cause, ResultsApiError) else exc.message
        QMessageBox.warning(self, self.tr('Edit Expression'),
                            self.tr('Expression "{0}" was not changed: {1}').format(before.name, reason))
    self._load()


ExpressionsPage._addExpressionLocal = ExpressionsPage._addExpression
_ExpressionsPage_addExpression_routed.__wrapped__ = ExpressionsPage._addExpression
ExpressionsPage._addExpression = _ExpressionsPage_addExpression_routed
ExpressionsPage._editExpressionLocal = ExpressionsPage._editExpression
_ExpressionsPage_editExpression_routed.__wrapped__ = ExpressionsPage._editExpression
ExpressionsPage._editExpression = _ExpressionsPage_editExpression_routed


# ---- R-SOL (one code path, 2026-11-18; FF-0460): Delete calls expressions.expression.remove -------
# The operation refuses a consumed expression (precondition_failed, its consumers in the details);
# the window shows the same box with the same words. The former bodies stay as
# _deleteExpressionRefusingConsumersLocal and applyExpressionEditLocal and run only with no project.
_deleteExpressionRefusingConsumersLocal = _deleteExpressionRefusingConsumers
applyExpressionEditLocal = applyExpressionEdit


def _ExpressionsPage_deleteExpression_routed(self):
    if not _projectOpen():
        return _deleteExpressionRefusingConsumersLocal(self)
    item = self._list.currentItem()
    if item is None:
        return
    expression = item.data(256)
    from PySide6.QtWidgets import QMessageBox
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError, PreconditionFailed
    try:
        session().call('expressions.expression.remove', {'id': str(expression.uuid), 'confirm': True})
    except PreconditionFailed as exc:
        consumers = exc.details.get('consumers') or []
        QMessageBox.warning(
            self, self.tr('Delete Expression'),
            self.tr('Expression "{0}" is used by {1}.\n\n'
                    'Remove it from those first.').format(
                expression.name, ', '.join(f'{c["kind"]} "{c["name"]}"' for c in consumers)))
        return
    except CommandError as exc:
        QMessageBox.warning(self, self.tr('Delete Expression'), exc.message)
        return
    self._load()


def _applyExpressionEdit_routed(before, after) -> None:
    """Store the dialog's ``after`` over the stored ``before`` through 'expressions.expression.edit'
    (one transaction); a refusal raises the results layer's ResultsApiError as before."""
    if not _projectOpen():
        return applyExpressionEditLocal(before, after)
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    from foamflow.services.results_api.errors import ResultsApiError
    try:
        session().call('expressions.expression.edit', dict(_plainValues(after), id=str(before.uuid)))
    except CommandError as exc:
        cause = getattr(exc, 'cause', None) or exc.__cause__
        if isinstance(cause, ResultsApiError):
            raise cause from exc
        # the operation's own check (the dialog's check, run again): the caller shows a
        # results-layer refusal, so the same errors go out as one
        from foamflow.services.results_api.errors import ValidationError
        raise ValidationError(exc.message, errors=[
            {'path': e.get('field', ''), 'code': e.get('code', ''), 'message': e.get('message', '')}
            for e in (getattr(exc, 'errors', None) or [])]) from exc


ExpressionsPage._deleteExpressionLocal = ExpressionsPage._deleteExpression
ExpressionsPage._deleteExpression = _ExpressionsPage_deleteExpression_routed
applyExpressionEdit = _applyExpressionEdit_routed


# ---- GW.6 (widget decision solution/15, 2026-12-07) ------------------------------------------------
# A 'Definition' group (Name, Expression, and the validation line directly under Expression), an
# 'Output field' group (Field name, Region, Dimensions: the preset combo, with the seven exponent
# boxes only while the preset is Custom; the letters' tooltips carry the legend) and the generated
# OpenFOAM output preview as a collapsed section, last above OK / Cancel. Only the layout changes:
# the same widgets (same objectNames) are moved, values() / data() read them whether shown or not.
# Code added at the module tail so no line the register cites moves.
def _dimensionExponentWidgets(widget) -> list:
    """The exponent grid and the legend note of a DimensionSetWidget (the shared widget itself is
    not changed)."""
    found = []
    grid = getattr(widget, '_grid', None)
    if grid is not None and grid.parentWidget() is not None:
        found.append(grid.parentWidget())
    for label in widget.findChildren(QLabel):
        if label.text().startswith('<b>SI base dimension exponents'):
            found.append(label)
    return found


def _ExpressionDialog_init_gw6(self, parent, data=None):
    _ExpressionDialog_init_gw6.__wrapped__(self, parent, data)
    from PySide6.QtWidgets import QComboBox
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    layout = self.layout()
    from foamflow.view.widgets.layout_items import layoutAt; oldForm = layoutAt(layout, 0)  # noqa: E702 (no bare itemAt)
    for field in (self.name, self.expression, self.dimensions, self.fieldName, self.region):
        label = oldForm.labelForField(field)
        if label is not None:
            oldForm.removeWidget(label)
            label.hide()
            label.setParent(None)
            label.deleteLater()
        oldForm.removeWidget(field)
    layout.removeItem(oldForm)
    oldForm.deleteLater()
    layout.removeWidget(self._status)
    layout.removeWidget(self._previewGroup)

    definitionGroup = QGroupBox(self.tr('Definition'), self)
    definitionGroup.setObjectName('definitionGroup')
    form = QFormLayout(definitionGroup)
    form.addRow(self.tr('Name'), self.name)
    form.addRow(self.tr('Expression'), self.expression)
    form.addRow('', self._status)

    outputGroup = QGroupBox(self.tr('Output field'), self)
    outputGroup.setObjectName('outputFieldGroup')
    outputForm = QFormLayout(outputGroup)
    outputForm.addRow(self.tr('Field name'), self.fieldName)
    outputForm.addRow(self.tr('Region'), self.region)
    outputForm.addRow(self.tr('Dimensions'), self.dimensions)

    self._previewGroup.setTitle('')
    self._previewGroup.setFlat(True)
    self._previewSection = CollapsibleGroup(self.tr('Generated OpenFOAM output (preview)'),
                                            'generatedOutputPreview', self)
    self._previewSection.setBodyWidget(self._previewGroup)

    layout.insertWidget(0, definitionGroup)
    layout.insertWidget(1, outputGroup)
    layout.insertWidget(2, self._previewSection)
    layout.insertStretch(3, 1)

    self._dimensionExponents = _dimensionExponentWidgets(self.dimensions)
    presets = self.dimensions.findChild(QComboBox, 'presetCombo')
    self.dimensions.dimensionChanged.connect(self._showExponentsForCustom)
    if presets is not None:
        presets.currentIndexChanged.connect(self._showExponentsForCustom)
    # a dimension set from code (setDimensionString / setDimensions sync the preset with its signals
    # blocked) shows or hides the boxes too
    for name in ('setDimensionString', 'setDimensions'):
        original = getattr(self.dimensions, name)

        def _setAndShow(value, _original=original):
            _original(value)
            self._showExponentsForCustom()
        setattr(self.dimensions, name, _setAndShow)
    self._showExponentsForCustom()
    self.setMinimumWidth(0)
    self.setMinimumWidth(self.minimumSizeHint().width())


def _ExpressionDialog_showExponentsForCustom(self, *args):
    """The seven exponent boxes show only while the preset is Custom; a stored dimension no preset
    matches opens as Custom, so it is always shown. dimensionString() reads the boxes either way."""
    from PySide6.QtWidgets import QComboBox
    presets = self.dimensions.findChild(QComboBox, 'presetCombo')
    custom = presets is None or presets.currentData() is None
    for widget in self._dimensionExponents:
        widget.setVisible(custom)


def _installExpressionGroups(cls):
    import functools
    functools.update_wrapper(_ExpressionDialog_init_gw6, cls.__init__, assigned=(), updated=())
    cls.__init__ = _ExpressionDialog_init_gw6
    cls._showExponentsForCustom = _ExpressionDialog_showExponentsForCustom


_installExpressionGroups(ExpressionDialog)

# --------------------------------------------------------------------------- #
# GW.6 lane A (2026-12-07, widget decision pages_solution/07_expressions, owner
# approved): two equal boxed lists, Expressions and User Functions, each with
# its own Add / Edit / Delete and an empty-list hint; Materialize and its
# labelled "At time" combo sit in a titled block under Expressions; status
# lines show plain states (written / outdated / failed) -- raw internal text
# such as "[no_case] ... -- rebind()" is never shown.  Widgets are only moved:
# every objectName, signal and operation is unchanged.
# --------------------------------------------------------------------------- #
import re as _gw6Re

_GW6_CODE = _gw6Re.compile(r'^\[([^\]]*)\]\s*')
_GW6_PATH = _gw6Re.compile(r'^[\w.\[\]/-]+:\s+')
_GW6_EXC = _gw6Re.compile(r'^[A-Za-z_]\w*(?:Error|Exception|Failed|Refused):\s*')


def _gw6PlainReason(part: str) -> str:
    code = ''
    match = _GW6_CODE.match(part)
    if match:
        code = match.group(1)
        part = part[match.end():]
        part = _GW6_PATH.sub('', part, count=1)
    else:
        part = _GW6_EXC.sub('', part, count=1)
    if code == 'no_case' or 'no case was open' in part:
        return 'no case is open'
    if code == 'stale' or 'rebind()' in part:  # a stale binding is one plain reason, not its internal 'bound to c1'
        return 'the open case changed; open the page again'
    return part.strip() or 'the operation was refused'


def plainStatus(text: str) -> str:
    """A status line in plain words: a failure reads "✗ Failed: <reason>"; the
    refusal code, the field path, the exception class and "-- rebind()" hints
    are dropped.  Success and outdated lines pass unchanged."""
    if not text:
        return text
    failed = text.startswith('✗')
    body = text[1:].strip() if failed else text
    if not failed and not _GW6_CODE.match(body):
        return text
    reasons = []
    for part in body.split('; '):
        reason = _gw6PlainReason(part)
        if reason not in reasons:
            reasons.append(reason)
    reason = '; '.join(reasons)
    if not failed and reason == 'no case is open':
        return 'No case is open.'
    return f'✗ Failed: {reason}'


_materializeStatusRaw = _materializeStatus


def _materializeStatus(self, text, colour):  # noqa: F811 -- GW.6: plain states only
    _materializeStatusRaw(self, plainStatus(text), colour)


def _gw6PlainLabel(label):
    """Route every setText on ``label`` through plainStatus."""
    raw = label.setText

    def setText(text):
        raw(plainStatus(text))
    label.setText = setText
    return label


def _gw6EmptyHint(parent, listWidget, text, objectName):
    hint = QLabel(text, parent)
    hint.setObjectName(objectName)
    setThemedColor(hint, status_colors.muted)

    def refresh(*_):
        try:
            hint.setVisible(listWidget.count() == 0)
        except RuntimeError:   # the list is being destroyed with the page
            pass
    model = listWidget.model()
    model.rowsInserted.connect(refresh)
    model.rowsRemoved.connect(refresh)
    model.modelReset.connect(refresh)
    refresh()
    return hint


def _gw6TakeLayoutHolding(layout, widget):
    from foamflow.view.widgets.layout_items import childLayouts  # no bare itemAt, no takeAt of a layout the caller re-adds
    for sub in childLayouts(layout):
        if sub.indexOf(widget) >= 0:
            layout.removeItem(sub)
            return sub
    return None


def _regroupExpressionsGW6(self):
    layout = self.layout()
    buttons = _gw6TakeLayoutHolding(layout, self._add)
    oldRow = _gw6TakeLayoutHolding(layout, self._materialize)
    for w in (self._list, self._usage):
        layout.removeWidget(w)
    if oldRow is not None:
        for w in (self._materialize, self._materializeTimes, self._materializeStatus):
            oldRow.removeWidget(w)
        oldRow.deleteLater()

    group = QGroupBox(self.tr('Expressions'), self)
    group.setObjectName('gw6ExpressionsGroup')
    box = QVBoxLayout(group)
    box.addWidget(self._list, 1)
    self._gw6ExpressionsEmpty = _gw6EmptyHint(group, self._list, self.tr('No expressions defined'),
                                             'gw6ExpressionsEmpty')
    box.addWidget(self._gw6ExpressionsEmpty)
    box.addWidget(self._usage)
    if buttons is not None:
        box.addLayout(buttons)

    write = QGroupBox(self.tr('Write the selected expression as a field'), self)
    write.setObjectName('gw6MaterializeGroup')
    writeBox = QVBoxLayout(write)
    row = QHBoxLayout()
    atTime = QLabel(self.tr('At time'), write)
    atTime.setObjectName('gw6MaterializeAtTimeLabel')
    atTime.setBuddy(self._materializeTimes)
    row.addWidget(atTime)
    row.addWidget(self._materializeTimes, 1)
    row.addWidget(self._materialize)
    writeBox.addLayout(row)
    writeBox.addWidget(self._materializeStatus)

    insertAt = layout.indexOf(self.functions)
    if insertAt < 0:
        insertAt = layout.count()
    layout.insertWidget(insertAt, group, 1)
    layout.insertWidget(insertAt + 1, write)
    layout.setStretchFactor(self.functions, 1)
    self._gw6ExpressionsGroup = group
    self._gw6MaterializeGroup = write

    functions = self.functions
    functions._gw6Empty = _gw6EmptyHint(functions, functions.list, self.tr('No user functions defined'),
                                        'gw6FunctionsEmpty')
    functions.layout().insertWidget(1, functions._gw6Empty)
    _gw6PlainLabel(functions.status)
    functions.status.setText(functions.status.text())


def _initWithGW6Regroup(init):
    def wrapped(self, parent):
        init(self, parent)
        _regroupExpressionsGW6(self)
    wrapped.__wrapped__ = init
    return wrapped


ExpressionsPage.__init__ = _initWithGW6Regroup(ExpressionsPage.__init__)

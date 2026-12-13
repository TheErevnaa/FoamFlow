#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Repair the mesh dialog (WP-35b): pick a v13 utility, see the exact command, back up, run,
re-check, before / after table, restore.  All logic lives in foamflow.services.mesh_repair."""

import logging
import qasync
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from foamflow.services import mesh_repair as mr


def _console(text):
    """I-06: output goes to the Console through the MainWindow facade."""
    try:
        from foamflow.app import app
        win = getattr(app, 'window', None)
        if win is not None:
            win.appendConsole(text)
    except Exception:   # noqa: BLE001 - the console is a convenience, never a failure
        logging.getLogger(__name__).debug('_console: ignored', exc_info=True)


class MeshRepairDialog(QDialog):
    repaired = Signal(object)   # RepairResult, after a run (ok or not)

    def __init__(self, parent=None, case=None, runner=None, console=None, suggested=()):
        super().__init__(parent)
        self.setObjectName('shell.meshRepairDialog')
        self.setWindowTitle(self.tr('Repair the mesh - OpenFOAM v13 utilities'))
        if case is None:
            from foamflow.openfoam.file_system import FileSystem
            case = FileSystem.caseRoot()
        self._case = case
        self._runner = runner
        self._console = console or _console
        self._busy = False
        self.lastResult = None

        v = QVBoxLayout(self)
        note = QLabel(self.tr('OpenFOAM v13 has no single repair command. It has separate utilities, each '
                              'fixing one kind of problem. FoamFlow shows the exact command, keeps a '
                              'backup, and checks the mesh again afterwards.'))
        note.setWordWrap(True)
        v.addWidget(note)

        # FA-RW2-8: a multi-region case repairs one region (constant/<region>/polyMesh).
        from foamflow.view.main_window.menu.mesh import check_mesh_parser as cmp
        self._region = QComboBox()
        self._region.setObjectName('shell.meshRepairRegion')
        for name in cmp.listMeshRegions(case):
            self._region.addItem(name, name)
        self._region.setVisible(self._region.count() > 0)
        v.addWidget(self._region)

        self._list = QListWidget()
        self._list.setObjectName('shell.meshRepairList')
        for u in mr.UTILITIES:
            tag = ' (suggested)' if u.key in suggested or u.program in suggested else ''
            it = QListWidgetItem('%s\n%s  [%s]%s' % (u.title, u.when, u.program, tag))
            it.setData(Qt.UserRole, u.key)
            self._list.addItem(it)
        # Long entries wrap inside the list; no sideways scrollbar at a narrow width.
        self._list.setWordWrap(True)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setCurrentRow(0)
        v.addWidget(self._list, 1)

        self._args = QLineEdit()
        self._args.setObjectName('shell.meshRepairArgs')
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        v.addWidget(self._hint)
        v.addWidget(self._args)

        self._where = QComboBox()
        self._where.setObjectName('shell.meshRepairWhere')
        self._where.addItem(self.tr('Replace constant/polyMesh'), False)
        self._where.addItem(self.tr('A new time folder (-noOverwrite)'), True)
        v.addWidget(self._where)

        self._backup = QCheckBox(self.tr('Copy constant/polyMesh to polyMesh.orig first (default)'))
        self._backup.setObjectName('shell.meshRepairBackup')
        self._backup.setChecked(True)
        self._backup.setToolTip(self.tr('Replacing constant/polyMesh always takes the backup; only a new time folder can run without it.'))
        self._recheck = QCheckBox(self.tr('Run checkMesh again and show before / after'))
        self._recheck.setObjectName('shell.meshRepairRecheck')
        self._recheck.setChecked(True)
        self._existing = QComboBox()
        self._existing.setObjectName('shell.meshRepairExisting')
        self._existing.addItem(self.tr('If polyMesh.orig exists: stop'), mr.EXISTING_REFUSE)
        self._existing.addItem(self.tr('If polyMesh.orig exists: replace the old backup'), mr.EXISTING_REPLACE)
        self._existing.addItem(self.tr('If polyMesh.orig exists: keep both (numbered)'), mr.EXISTING_NUMBERED)
        for w in (self._backup, self._recheck, self._existing):
            v.addWidget(w)

        self._preview = QPlainTextEdit()
        self._preview.setObjectName('shell.meshRepairCommand')
        self._preview.setReadOnly(True)
        self._preview.setMaximumHeight(90)
        v.addWidget(self._preview)

        self._table = QTableWidget(0, 3)
        self._table.setObjectName('shell.meshRepairTable')
        self._table.setHorizontalHeaderLabels([self.tr('Check'), self.tr('Before'), self.tr('After')])
        v.addWidget(self._table)

        self._status = QLabel()
        self._status.setObjectName('shell.meshRepairStatus')
        self._status.setWordWrap(True)
        v.addWidget(self._status)

        row = QHBoxLayout()
        self._run = QPushButton()
        self._run.setObjectName('shell.meshRepairRun')
        self._restore = QPushButton(self.tr('Restore the backup'))
        self._restore.setObjectName('shell.meshRepairRestore')
        close = QPushButton(self.tr('Close'))
        close.clicked.connect(self.reject)
        row.addWidget(self._run)
        row.addWidget(self._restore)
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)

        self._list.currentRowChanged.connect(self._onUtility)
        self._args.textChanged.connect(self._refresh)
        self._where.currentIndexChanged.connect(self._refresh)
        self._backup.toggled.connect(self._refresh)
        self._recheck.toggled.connect(self._refresh)
        self._run.clicked.connect(self._onRun)
        self._restore.clicked.connect(self._onRestore)
        self._region.currentIndexChanged.connect(self._onRegion)
        self._onRegion()
        self._onUtility()
        self.resize(720, 760)

    # -- state -> request ------------------------------------------------------------------
    def utility(self):
        return mr.utility(self._list.currentItem().data(Qt.UserRole))

    def request(self):
        from foamflow.commands.mesh import rules   # S5-4: the request of mesh.repair.plan / .run
        return rules.repair_request(self._case, self.values())

    def values(self):
        return {'utility': self.utility().key, 'args': self._args.text(),
                'new_time': bool(self._where.currentData()), 'backup': self._backup.isChecked(),
                'recheck': self._recheck.isChecked(), 'existing_backup': self._existing.currentData(),
                'region': self._region.currentData() or ''}

    def _onRegion(self, *_):
        """FA-RW2-8: utilities without -region are not offered for a region."""
        region = self._region.currentData() or ''
        for i in range(self._list.count()):
            it = self._list.item(i)
            it.setHidden(bool(region) and mr.utility(it.data(Qt.UserRole)).program in mr.NO_REGION_OPTION)
        if self._list.currentItem() is None or self._list.currentItem().isHidden():
            self._list.setCurrentRow(next(i for i in range(self._list.count())
                                          if not self._list.item(i).isHidden()))
        self._refresh()

    def commandPreview(self):
        return self._preview.toPlainText()

    def _onUtility(self, *_):
        u = self.utility()
        self._hint.setText(self.tr('Options for %s: %s') % (u.program, '; '.join(u.options) or self.tr('none')))
        self._run.setText(self.tr('Run %s') % u.program)
        self._refresh()

    def _refresh(self, *_):
        try:
            text = self.request().preview()
        except ValueError as e:   # AJ MT P3-01: shlex on an unfinished quote while typing
            self._argsError = self.tr('The options cannot be read yet (%s). Close the quote to run.') % e
            self._preview.setPlainText(self._argsError)
            self._run.setEnabled(False)
            return
        self._argsError = None
        replacing = not self._where.currentData()   # replacing constant/polyMesh always takes the backup
        self._backup.setEnabled(not replacing)
        if replacing and not self._backup.isChecked():
            self._backup.setChecked(True)
        self._preview.setPlainText(text)
        self._run.setEnabled(not self._busy)

    def _setBusy(self, busy):
        self._busy = busy
        for w in (self._run, self._restore, self._list):
            w.setEnabled(not busy)
        if getattr(self, '_argsError', None) is not None:   # AJ MT P3-01 (set by _refresh)
            self._run.setEnabled(False)

    def _fill(self, rows):
        self._table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                self._table.setItem(r, c, QTableWidgetItem(text))

    # -- actions ---------------------------------------------------------------------------
    @qasync.asyncSlot()
    async def _onRun(self):
        if self._busy:
            return
        self._setBusy(True)
        try:
            await self.runNow()
        finally:
            self._setBusy(False)

    async def runNow(self):
        """Run the current selection; awaitable so tests can drive it without qasync."""
        if getattr(self, '_argsError', None) is not None:
            self._status.setText(self._argsError)
            return None
        from foamflow.commands.mesh import rules   # S5-4: the run of mesh.repair.run
        res = await rules.run_repair(self.request(), self._runner, self._console)
        self.lastResult = res
        self._fill(res.rows)
        self._status.setText(res.message)
        self.repaired.emit(res)
        if res.ok:
            self.meshChanged.emit('repair')
        return res

    def _onRestore(self):
        ok = QMessageBox.question(self, self.tr('Restore the backup'),
                                  self.tr('Replace constant/polyMesh with constant/polyMesh.orig?')
                                  ) == QMessageBox.Yes
        if ok:
            self.restoreNow()

    def restoreNow(self):
        from foamflow.commands.mesh import rules   # S5-4: the restore of mesh.repair.restore
        try:
            msg = self.tr(rules.restore_backup(self._case, self._region.currentData() or ''))
        except mr.MeshRepairError as e:
            msg = str(e)
        else:
            self.meshChanged.emit('restore')
        self._status.setText(msg)
        self._console(msg)
        return msg

    # AJ MT P2-03: emitted with 'repair' or 'restore' once constant/polyMesh was replaced.
    # Declared at the end of the class so the lines the register ledger cites do not move.
    meshChanged = Signal(str)


# FA-RP4-4: zipUpMesh and flattenMesh take no -noOverwrite in OpenFOAM 13 (neither
# zipUpMesh.C nor flattenMesh.C includes addNoOverwriteOption.H), so for them the
# "A new time folder" choice is withdrawn and the run replaces constant/polyMesh.
_RP4_4_NO_OVERWRITE_ABSENT = frozenset({'zipUpMesh', 'flattenMesh'})
_MeshRepairDialog_onUtility_before_rp4_4 = MeshRepairDialog._onUtility


def _rp4_4_onUtility(self, *args):
    if self.utility().program in _RP4_4_NO_OVERWRITE_ABSENT:
        self._where.setCurrentIndex(0)
        self._where.setVisible(False)
    else:
        self._where.setVisible(True)
    return _MeshRepairDialog_onUtility_before_rp4_4(self, *args)


_rp4_4_onUtility.__wrapped__ = _MeshRepairDialog_onUtility_before_rp4_4
MeshRepairDialog._onUtility = _rp4_4_onUtility


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): Run calls mesh.repair.run and Restore calls
# mesh.repair.restore, the operations an API client calls. The dialog's runner and
# Console go to the operation through its seam (mesh.ops.repair_window_seam). The
# former bodies stay as runNowLocal / restoreNowLocal and run only when the dialog
# is not on the open project's case folder (no project, a scratch case).
# EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _onOpenCaseRMW(dialog) -> bool:
    from pathlib import Path
    from foamflow.coredb import coredb
    from foamflow.openfoam.file_system import FileSystem
    root = FileSystem.caseRoot()
    if not coredb.loaded() or root is None or dialog._case is None:
        return False
    try:
        return Path(dialog._case).resolve() == Path(root).resolve()
    except OSError:
        return False


def _DialogReloadsTheMeshRMW():
    """The dialog reloads the mesh itself (meshChanged -> viewport_tools._meshChangedOnDisk): the
    operation's mesh.changed must not reload it a second time (main_window.windowReloadsTheMesh)."""
    from foamflow.view.main_window.main_window import windowReloadsTheMesh
    return windowReloadsTheMesh()


async def _MeshRepairDialog_runNow_routed(self):
    """Run: 'mesh.repair.run' with the dialog's values (confirm: Run is the person's yes)."""
    if not _onOpenCaseRMW(self):
        return await self.runNowLocal()
    if getattr(self, '_argsError', None) is not None:
        self._status.setText(self._argsError)
        return None
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    from foamflow.commands.mesh import ops as meshOps
    sink = []
    try:
        with meshOps.repair_window_seam(self._runner, self._console, sink), _DialogReloadsTheMeshRMW():
            await session().call_async('mesh.repair.run', {'request': self.values(), 'confirm': True})
    except CommandError as exc:
        self._status.setText(exc.message)
        return None
    res = sink[-1]
    self.lastResult = res
    self._fill(res.rows)
    self._status.setText(res.message)
    self.repaired.emit(res)
    if res.ok:
        self.meshChanged.emit('repair')
    return res


def _MeshRepairDialog_restoreNow_routed(self):
    """Restore: 'mesh.repair.restore' for the dialog's region (confirm: the question was answered)."""
    if not _onOpenCaseRMW(self):
        return self.restoreNowLocal()
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        with _DialogReloadsTheMeshRMW():
            out = session().call('mesh.repair.restore', {'region': self._region.currentData() or '', 'confirm': True})
    except CommandError as exc:
        msg = exc.message
    else:
        msg = self.tr(out['message'])
        self.meshChanged.emit('restore')
    self._status.setText(msg)
    self._console(msg)
    return msg


MeshRepairDialog.runNowLocal = MeshRepairDialog.runNow
MeshRepairDialog.restoreNowLocal = MeshRepairDialog.restoreNow
MeshRepairDialog.runNow = _MeshRepairDialog_runNow_routed
MeshRepairDialog.restoreNow = _MeshRepairDialog_restoreNow_routed


# --------------------------------------------------------------------------- #
# GW.6 widget decision menus/03_mesh_repair (owner-approved 2026-12-07): numbered steps.
#   1. Problem to fix      Region (multi-region case) + the utility list drawn as a three-column
#                          table (Repair, Use it for, Utility)
#   2. Options for <prog>  Arguments + the hint line under it
#   3. Result & safety     Write the repaired mesh to (hidden for zipUpMesh / flattenMesh, as before),
#                          the backup box, "If polyMesh.orig exists" right under it (hidden while
#                          no backup is taken), Run checkMesh again
#   4. Check: before / after (columns stretch)
#   then the status line, the generated commands in a closed section, and the buttons.
# Every widget, objectName, signal and value is the one built above: they are only re-parented.
# A hidden field keeps its value (values() reads it as before). EOF override; no line above moves.
# --------------------------------------------------------------------------- #
from PySide6.QtCore import QRect, QSize  # noqa: E402
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import (QFormLayout, QGroupBox, QHeaderView, QStyle, QStyledItemDelegate,  # noqa: E402
                               QWidget)

_GW6_REPAIR_COLUMNS = (0.32, 0.42, 0.26)   # Repair, Use it for, Utility (share of the row width)
_GW6_REPAIR_PAD = 6
# a utility name is one long word (createNonConformalCouples): it may break anywhere
_GW6_REPAIR_WRAP = (Qt.TextFlag.TextWordWrap, Qt.TextFlag.TextWordWrap, Qt.TextFlag.TextWrapAnywhere)


def _gw6RepairCells(item):
    """(Repair, Use it for, Utility) of a utility-list item, from the utility it holds."""
    u = mr.utility(item.data(Qt.UserRole))
    tag = ' (suggested)' if item.text().endswith('(suggested)') else ''
    return u.title, u.when, u.program + tag


def _gw6RepairWidths(total):
    widths = [int(total * share) for share in _GW6_REPAIR_COLUMNS]
    widths[-1] = total - sum(widths[:-1])
    return widths


class _RepairRowDelegate(QStyledItemDelegate):
    """Draws a utility-list item as three wrapped columns. The item (its text, its data, its
    hidden state) is unchanged: only the drawing differs."""

    def _rects(self, rect):
        x = rect.x()
        out = []
        for w in _gw6RepairWidths(rect.width()):
            out.append(QRect(x + _GW6_REPAIR_PAD, rect.y() + 3, max(w - 2 * _GW6_REPAIR_PAD, 10), rect.height() - 6))
            x += w
        return out

    def paint(self, painter, option, index):
        item_option = option.__class__(option)
        self.initStyleOption(item_option, index)
        item_option.text = ''
        widget = option.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, item_option, painter, widget)
        listWidget = widget
        item = listWidget.item(index.row()) if hasattr(listWidget, 'item') else None
        if item is None:
            return super().paint(painter, option, index)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        role = option.palette.ColorRole.HighlightedText if selected else option.palette.ColorRole.Text
        painter.save()
        painter.setPen(option.palette.color(role))
        for rect, text, wrap in zip(self._rects(option.rect), _gw6RepairCells(item), _GW6_REPAIR_WRAP):
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | wrap), text)
        painter.restore()

    def sizeHint(self, option, index):
        widget = option.widget
        item = widget.item(index.row()) if widget is not None and hasattr(widget, 'item') else None
        if item is None:
            return super().sizeHint(option, index)
        width = max(widget.viewport().width(), 300)
        fm = QFontMetrics(option.font)
        height = 0
        for w, text, wrap in zip(_gw6RepairWidths(width), _gw6RepairCells(item), _GW6_REPAIR_WRAP):
            r = fm.boundingRect(0, 0, max(w - 2 * _GW6_REPAIR_PAD, 10), 10000, int(wrap), text)
            height = max(height, r.height())
        return QSize(width, height + 8)


class _RepairListHeader(QWidget):
    """The column titles over the utility list, at the delegate's column widths."""

    def __init__(self, listWidget, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.meshRepairListHeader')
        self._list = listWidget
        self._labels = [QLabel(t, self) for t in (self.tr('Repair'), self.tr('Use it for'), self.tr('Utility'))]
        for label in self._labels:
            font = label.font()
            font.setBold(True)
            label.setFont(font)
        self.setFixedHeight(self._labels[0].sizeHint().height() + 4)
        listWidget.viewport().installEventFilter(self)   # a scrollbar narrows the rows: follow it

    def eventFilter(self, watched, event):
        if event.type() == event.Type.Resize:
            self._place()
        return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _place(self):
        x = self._list.frameWidth()
        for label, w in zip(self._labels, _gw6RepairWidths(self._list.viewport().width())):
            label.setGeometry(x + _GW6_REPAIR_PAD, 0, max(w - 2 * _GW6_REPAIR_PAD, 10), self.height())
            x += w


def _gw6RegroupRepair(self):
    v = self.layout()
    moved = (self._region, self._list, self._hint, self._args, self._where, self._backup, self._recheck,
             self._existing, self._preview, self._table, self._status)
    for w in moved:
        v.removeWidget(w)

    # 1. Problem to fix
    problem = QGroupBox(self.tr('1. Problem to fix'), self)
    problem.setObjectName('shell.meshRepairProblemGroup')
    problemLayout = QVBoxLayout(problem)
    regionForm = QFormLayout()
    regionForm.addRow(self.tr('Region'), self._region)
    regionForm.setRowVisible(self._region, self._region.count() > 0)
    problemLayout.addLayout(regionForm)
    self._list.setItemDelegate(_RepairRowDelegate(self._list))
    self._list.setUniformItemSizes(False)
    self._list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
    self._list.setResizeMode(QListWidget.ResizeMode.Adjust)   # rows re-wrap when the width changes
    self._listHeader = _RepairListHeader(self._list, problem)
    problemLayout.addWidget(self._listHeader)
    problemLayout.addWidget(self._list, 1)

    # 2. Options for <utility>
    self._optionsGroup = QGroupBox(self)
    self._optionsGroup.setObjectName('shell.meshRepairOptionsGroup')
    optionsForm = QFormLayout(self._optionsGroup)
    optionsForm.addRow(self.tr('Arguments'), self._args)
    optionsForm.addRow('', self._hint)

    # 3. Result & safety
    safety = QGroupBox(self.tr('3. Result && safety'), self)
    safety.setObjectName('shell.meshRepairSafetyGroup')
    safetyForm = QFormLayout(safety)
    self._whereLabel = QLabel(self.tr('Write the repaired mesh to'))
    self._whereLabel.setObjectName('shell.meshRepairWhereLabel')
    safetyForm.addRow(self._whereLabel, self._where)
    safetyForm.addRow(self._backup)
    self._existingLabel = QLabel(self.tr('If polyMesh.orig exists'))
    self._existingLabel.setObjectName('shell.meshRepairExistingLabel')
    safetyForm.addRow(self._existingLabel, self._existing)
    safetyForm.addRow(self._recheck)

    # 4. Check: before / after
    check = QGroupBox(self.tr('4. Check: before / after'), self)
    check.setObjectName('shell.meshRepairCheckGroup')
    checkLayout = QVBoxLayout(check)
    self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    self._table.verticalHeader().setVisible(False)
    checkLayout.addWidget(self._table)

    commands = CollapsibleGroup(self.tr('Commands that will run'), 'shell.meshRepairCommandSection', self)
    commands.setBodyWidget(self._preview)
    self._commandSection = commands

    at = v.count() - 1          # the button row stays last
    for w, stretch in ((problem, 2), (self._optionsGroup, 0), (safety, 0), (check, 1), (self._status, 0),
                       (commands, 0)):
        v.insertWidget(at, w, stretch)
        at += 1


def _gw6SyncRepairRows(self):
    """Labels follow their fields; the polyMesh.orig choice shows only while a backup is taken."""
    if not hasattr(self, '_whereLabel'):
        return
    self._whereLabel.setVisible(not self._where.isHidden())
    takesBackup = self._backup.isChecked()
    self._existing.setVisible(takesBackup)
    self._existingLabel.setVisible(takesBackup)
    u = self.utility()
    self._optionsGroup.setTitle(self.tr('2. Options for %s') % u.program)
    # The command preview is closed by default: an options-parse error shows in the status line too.
    error = getattr(self, '_argsError', None)
    if error is not None:
        self._status.setText(error)
        self._gw6ShowsArgsError = True
    elif getattr(self, '_gw6ShowsArgsError', False):
        self._status.setText('')
        self._gw6ShowsArgsError = False


_MeshRepairDialog_init_before_gw6 = MeshRepairDialog.__init__
_MeshRepairDialog_refresh_before_gw6 = MeshRepairDialog._refresh
_MeshRepairDialog_onUtility_before_gw6 = MeshRepairDialog._onUtility


def _gw6_init(self, *args, **kwargs):
    _MeshRepairDialog_init_before_gw6(self, *args, **kwargs)
    _gw6RegroupRepair(self)
    self._backup.toggled.connect(lambda *_: _gw6SyncRepairRows(self))
    _gw6SyncRepairRows(self)


def _gw6_refresh(self, *args):
    out = _MeshRepairDialog_refresh_before_gw6(self, *args)
    _gw6SyncRepairRows(self)
    return out


def _gw6_onUtility(self, *args):
    out = _MeshRepairDialog_onUtility_before_gw6(self, *args)
    _gw6SyncRepairRows(self)
    return out


from foamflow.view.widgets.collapsible_group import CollapsibleGroup  # noqa: E402

_gw6_init.__wrapped__ = _MeshRepairDialog_init_before_gw6
_gw6_refresh.__wrapped__ = _MeshRepairDialog_refresh_before_gw6
_gw6_onUtility.__wrapped__ = _MeshRepairDialog_onUtility_before_gw6
MeshRepairDialog.__init__ = _gw6_init
MeshRepairDialog._refresh = _gw6_refresh
MeshRepairDialog._onUtility = _gw6_onUtility

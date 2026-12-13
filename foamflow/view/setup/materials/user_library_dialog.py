#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The user's material library in the GUI (06_INTEGRATION_PLAN section 4).

* :class:`SaveToLibraryDialog` - "Save to my library": name, id, note, then
  ``UserLibrary.save_new`` of a prepared :class:`UserMaterialSpec`.
* :class:`UserLibraryDialog` - the "My library" manager: edit metadata, duplicate,
  delete, export and import (one JSON plus npz per entry).

Public entry point for other widgets (the library browser's "My library" node, the
materials page): ``UserLibraryDialog.openUserLibraryManager(parent)`` or the module
function :func:`openUserLibraryManager`. Both open the manager non-modally and return it.
The shipped library is never written: every write goes through ``catalog.user_library()``.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget)

from foamflow.base.material.library import UserMaterialSpec, default_catalog, make_id
from foamflow.commands import session
from foamflow.commands.errors import CommandError
from foamflow.commands.materials.specdata import spec_to_data
from foamflow.base.material.library.entry import GROUPS, SHADOW_LABEL
from foamflow.base.material.library.user_library import USER_CATEGORIES
from foamflow.view.theming import status_colors

ID_ROLE = Qt.ItemDataRole.UserRole


def _errorStyle(label: QLabel):
    label.setStyleSheet(f'color: {status_colors.danger()};')
    label.setWordWrap(True)


def _specSummary(spec: UserMaterialSpec) -> list[str]:
    lines = []
    for key in sorted(spec.models or {}):
        m = spec.models[key]
        err = m.get('max_rel_err') if isinstance(m, dict) else None
        lines.append(f'{key}' + (f'   (max error {100 * err:.3g} %)' if isinstance(err, (int, float)) else ''))
    for dp in spec.data_points or []:
        name = dp.name if hasattr(dp, 'name') else dp.get('name')
        prop = dp.property if hasattr(dp, 'property') else dp.get('property')
        n = len(dp.T) if hasattr(dp, 'T') else len(dp.get('T', ()))
        lines.append(f'data points: {name} ({prop}, {n} points)')
    for role, key in (spec.references or {}).items():
        lines.append(f'reference [{role}]: {key}')
    return lines


class SaveToLibraryDialog(QDialog):
    """Name / id / note, then save ``spec`` as a new user entry. ``savedEntry`` holds the result."""

    saved = Signal(object)          # MaterialEntry

    def __init__(self, parent, spec: UserMaterialSpec, catalog=None):
        super().__init__(parent)
        self.setObjectName('saveToLibraryDialog')
        self.setWindowTitle(self.tr('Save to My Library'))
        self.setMinimumWidth(480)
        self._spec = spec
        self._catalog = catalog or default_catalog()
        self._lib = self._catalog.user_library()
        self._idEdited = False
        self.savedEntry = None

        layout = QVBoxLayout(self)
        entryBox = QGroupBox(self.tr('Library entry'))
        form = QFormLayout(entryBox)
        self._nameEdit = QLineEdit(spec.name)
        self._nameEdit.setObjectName('libraryNameEdit')
        self._idEdit = QLineEdit(self._lib.unique_id(make_id(spec.name)))
        self._idEdit.setObjectName('libraryIdEdit')
        self._idEdit.setToolTip(self.tr('File name of the entry in your library (letters, digits, _ . + -).'))
        self._noteEdit = QPlainTextEdit(spec.note or '')
        self._noteEdit.setObjectName('libraryNoteEdit')
        self._noteEdit.setPlaceholderText(self.tr('Where the values come from, what they are valid for ...'))
        self._noteEdit.setMaximumHeight(90)
        self._overwrite = QCheckBox(self.tr('Replace the existing entry with this id'))
        self._overwrite.setObjectName('libraryOverwrite')
        form.addRow(self.tr('Name'), self._nameEdit)
        form.addRow(self.tr('Id'), self._idEdit)
        form.addRow(self.tr('Note'), self._noteEdit)
        form.addRow('', self._overwrite)
        layout.addWidget(entryBox)

        contentBox = QGroupBox(self.tr('Content'))
        cl = QVBoxLayout(contentBox)
        self._content = QListWidget()
        self._content.setObjectName('libraryContentList')
        self._content.addItems(_specSummary(spec) or [self.tr('(constants only)')])
        cl.addWidget(self._content)
        layout.addWidget(contentBox)

        self._status = QLabel()
        self._status.setObjectName('libraryStatus')
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._nameEdit.textEdited.connect(self._nameChanged)
        self._idEdit.textEdited.connect(self._idChanged)
        self._updateStatus()

    def _nameChanged(self, text):
        if not self._idEdited:
            self._idEdit.setText(self._lib.unique_id(make_id(text)))
        self._updateStatus()

    def _idChanged(self, _text):
        self._idEdited = True
        self._updateStatus()

    def _updateStatus(self):
        entry_id = self._idEdit.text().strip()
        exists = bool(entry_id) and self._lib.exists(entry_id)
        self._overwrite.setVisible(exists)
        notes = []
        if exists:
            notes.append(self.tr('Your library already has an entry "{0}".').format(entry_id))
        item = self._catalog.get(entry_id, source='shipped') if entry_id else None
        if item is not None:
            notes.append(self.tr('This id is a FoamFlow library entry: your entry will be shown instead '
                                 'of it ({0}).').format(SHADOW_LABEL))
        notes.extend(str(c) for c in (self._spec.cautions or []))   # FA-A64-8: what the entry does not carry
        self._status.setStyleSheet(f'color: {status_colors.warning()};' if notes else '')
        self._status.setText('\n'.join(notes))

    @Slot()
    def save(self) -> bool:
        spec = self._spec
        spec.name = self._nameEdit.text().strip()
        spec.note = self._noteEdit.toPlainText().strip() or None
        entry_id = self._idEdit.text().strip()
        try:   # S3-1: materials.user_library.save_spec (the spec in its plain-data form)
            saved = session().call('materials.user_library.save_spec', {
                'spec': spec_to_data(spec), 'entry_id': entry_id or None, 'overwrite': self._overwrite.isChecked()})
            entry = self._lib.load(saved['id'])
        except CommandError as ex:
            _errorStyle(self._status)
            self._status.setText(self.tr('An entry "{0}" exists. Choose another id or tick "Replace".')
                                 .format(entry_id) if ex.code == 'conflict' else ex.message)
            return False
        self.savedEntry = entry
        self.saved.emit(entry)
        self.accept()
        return True


class UserLibraryDialog(QDialog):
    """The "My library" manager."""

    libraryChanged = Signal()

    _instances: list = []           # keeps non-modal managers alive

    def __init__(self, parent=None, catalog=None):
        super().__init__(parent)
        self.setObjectName('userLibraryDialog')
        self.setWindowTitle(self.tr('My Material Library'))
        self.resize(820, 520)
        self._catalog = catalog or default_catalog()
        self._lib = self._catalog.user_library()
        self._entry = None

        layout = QVBoxLayout(self)
        root = self._lib.root
        pathLabel = QLabel(self.tr('Folder: {0}').format(root))
        pathLabel.setObjectName('userLibraryPath')
        pathLabel.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pathLabel.setStyleSheet(f'color: {status_colors.muted()};')
        layout.addWidget(pathLabel)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self._tree = QTreeWidget()
        self._tree.setObjectName('userLibraryTree')
        self._tree.setHeaderLabels([self.tr('Material'), self.tr('Id')])
        self._tree.setRootIsDecorated(True)
        ll.addWidget(self._tree)
        listButtons = QHBoxLayout()
        self._importButton = QPushButton(self.tr('Import...'))
        self._importButton.setObjectName('userLibraryImport')
        self._exportButton = QPushButton(self.tr('Export...'))
        self._exportButton.setObjectName('userLibraryExport')
        self._duplicateButton = QPushButton(self.tr('Duplicate'))
        self._duplicateButton.setObjectName('userLibraryDuplicate')
        self._deleteButton = QPushButton(self.tr('Delete'))
        self._deleteButton.setObjectName('userLibraryDelete')
        for b in (self._importButton, self._exportButton, self._duplicateButton, self._deleteButton):
            listButtons.addWidget(b)
        ll.addLayout(listButtons)
        splitter.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        metaBox = QGroupBox(self.tr('Metadata'))
        form = QFormLayout(metaBox)
        self._idLabel = QLabel()
        self._idLabel.setObjectName('userLibraryId')
        self._nameEdit = QLineEdit()
        self._nameEdit.setObjectName('userLibraryName')
        self._categoryCombo = QComboBox()
        self._categoryCombo.setObjectName('userLibraryCategory')
        self._categoryCombo.addItems(list(USER_CATEGORIES))
        self._aliasesEdit = QLineEdit()
        self._aliasesEdit.setObjectName('userLibraryAliases')
        self._aliasesEdit.setPlaceholderText(self.tr('comma separated'))
        self._formulaEdit = QLineEdit()
        self._formulaEdit.setObjectName('userLibraryFormula')
        self._casEdit = QLineEdit()
        self._casEdit.setObjectName('userLibraryCas')
        self._noteEdit = QPlainTextEdit()
        self._noteEdit.setObjectName('userLibraryNote')
        self._noteEdit.setMaximumHeight(100)
        form.addRow(self.tr('Id'), self._idLabel)
        form.addRow(self.tr('Name'), self._nameEdit)
        form.addRow(self.tr('Category'), self._categoryCombo)
        form.addRow(self.tr('Aliases'), self._aliasesEdit)
        form.addRow(self.tr('Formula'), self._formulaEdit)
        form.addRow(self.tr('CAS'), self._casEdit)
        form.addRow(self.tr('Note'), self._noteEdit)
        self._saveButton = QPushButton(self.tr('Save Changes'))
        self._saveButton.setObjectName('userLibrarySave')
        form.addRow('', self._saveButton)
        rl.addWidget(metaBox)

        infoBox = QGroupBox(self.tr('Content'))
        il = QVBoxLayout(infoBox)
        self._infoLabel = QLabel()
        self._infoLabel.setObjectName('userLibraryInfo')
        self._infoLabel.setWordWrap(True)
        self._infoLabel.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._modelList = QListWidget()
        self._modelList.setObjectName('userLibraryModels')
        il.addWidget(self._infoLabel)
        il.addWidget(self._modelList)
        rl.addWidget(infoBox, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        self._status = QLabel()
        self._status.setObjectName('userLibraryStatus')
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)

        self._tree.currentItemChanged.connect(self._selectionChanged)
        self._saveButton.clicked.connect(lambda: self.saveMetadata())
        self._duplicateButton.clicked.connect(lambda: self.duplicateSelected())
        self._deleteButton.clicked.connect(lambda: self.deleteSelected())
        self._exportButton.clicked.connect(lambda: self.exportSelected())
        self._importButton.clicked.connect(lambda: self.importFile())

        self.reload()

    # ------------------------------------------------------------------ public entry point
    @classmethod
    def openUserLibraryManager(cls, parent=None, catalog=None, select: str | None = None) -> 'UserLibraryDialog':
        """Open the manager non-modally (the browser's "My library" node, the materials page)."""
        dialog = cls(parent, catalog)
        cls._instances.append(dialog)
        dialog.finished.connect(lambda _r, d=dialog: cls._instances.remove(d) if d in cls._instances else None)
        if select:
            dialog.select(select)
        dialog.open()
        return dialog

    # ------------------------------------------------------------------ state
    def ids(self) -> list[str]:
        out = []
        for i in range(self._tree.topLevelItemCount()):
            group = self._tree.topLevelItem(i)
            out.extend(group.child(j).data(0, ID_ROLE) for j in range(group.childCount()))
        return out

    def currentId(self) -> str | None:
        item = self._tree.currentItem()
        return item.data(0, ID_ROLE) if item is not None else None

    def select(self, entry_id: str) -> bool:
        for i in range(self._tree.topLevelItemCount()):
            group = self._tree.topLevelItem(i)
            for j in range(group.childCount()):
                if group.child(j).data(0, ID_ROLE) == entry_id:
                    self._tree.setCurrentItem(group.child(j))
                    return True
        return False

    def reload(self, select: str | None = None):
        select = select or self.currentId()
        self._catalog.refresh()
        self._tree.clear()
        groups: dict[str, list] = {}
        for item in self._catalog.filter(source='user'):
            groups.setdefault(item.group, []).append(item)
        order = {g: i for i, g in enumerate(GROUPS)}
        for group in sorted(groups, key=lambda g: order.get(g, len(order))):
            top = QTreeWidgetItem([f'{group} ({len(groups[group])})'])
            top.setFlags(top.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            self._tree.addTopLevelItem(top)
            for item in sorted(groups[group], key=lambda it: it.name.lower()):
                child = QTreeWidgetItem([item.name + ('  *' if item.shadows else ''), item.id])
                child.setData(0, ID_ROLE, item.id)
                if item.shadows:
                    child.setToolTip(0, SHADOW_LABEL)
                top.addChild(child)
            top.setExpanded(True)
        self._tree.resizeColumnToContents(0)
        if not (select and self.select(select)):
            self._showEntry(None)
        if not self._lib.root.is_dir() or not self._lib.ids():
            self._status.setText(self.tr('Your library is empty. Use "Save to my library" in a material, '
                                         'or Import.'))

    def _selectionChanged(self, current, _previous):
        entry_id = current.data(0, ID_ROLE) if current is not None else None
        entry = None
        if entry_id:
            try:
                entry = self._catalog.load_entry(entry_id, source='user')
            except Exception as ex:     # a broken file must not break the manager
                self._setError(str(ex))
        self._showEntry(entry)

    def _showEntry(self, entry):
        self._entry = entry
        enabled = entry is not None
        for w in (self._nameEdit, self._categoryCombo, self._aliasesEdit, self._formulaEdit, self._casEdit,
                  self._noteEdit, self._saveButton, self._duplicateButton, self._deleteButton,
                  self._exportButton):
            w.setEnabled(enabled)
        self._modelList.clear()
        if entry is None:
            for w in (self._nameEdit, self._aliasesEdit, self._formulaEdit, self._casEdit):
                w.clear()
            self._noteEdit.clear()
            self._idLabel.clear()
            self._infoLabel.clear()
            return
        self._idLabel.setText(entry.id)
        self._nameEdit.setText(entry.name)
        idx = self._categoryCombo.findText(entry.category)
        self._categoryCombo.setCurrentIndex(max(idx, 0))
        self._aliasesEdit.setText(', '.join(entry.aliases))
        self._formulaEdit.setText(entry.formula or '')
        self._casEdit.setText(entry.cas or '')
        self._noteEdit.setPlainText(entry.note or '')
        src = entry.source_info
        lines = [self.tr('Grade: {0}').format(entry.grade)]
        if src.get('created'):
            lines.append(self.tr('Created {0}, modified {1}').format(src.get('created'), src.get('modified', '')))
        origin = src.get('origin') or {}
        if origin:
            lines.append(self.tr('Origin: {0}').format(', '.join(f'{k}={v}' for k, v in origin.items()
                                                                if v not in (None, ''))))
        if entry.shadows:
            lines.append(SHADOW_LABEL)
        self._infoLabel.setText('\n'.join(lines))
        for key, m in sorted(entry.all_models().items()):
            err = f'   max error {100 * m.max_rel_err:.3g} %' if m.max_rel_err is not None else ''
            bad = f'   INVALID: {m.invalid}' if m.invalid else ''
            self._modelList.addItem(f'{key}{err}{bad}')
        for name, dp in entry.data_points.items():
            self._modelList.addItem(self.tr('data points: {0} ({1}, {2} points)').format(name, dp.property, len(dp.T)))
        for ref in entry.references:
            self._modelList.addItem(self.tr('reference [{0}]: {1}').format(ref.role, ref.citation or ref.key))

    def _setError(self, text):
        _errorStyle(self._status)
        self._status.setText(text)

    def _setInfo(self, text):
        self._status.setStyleSheet(f'color: {status_colors.success()};')
        self._status.setText(text)

    def _changed(self, select=None, message=None):
        self.reload(select=select)
        if message:
            self._setInfo(message)
        self.libraryChanged.emit()

    def _confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------ actions
    def saveMetadata(self) -> bool:
        entry = self._entry
        if entry is None:
            return False
        name = self._nameEdit.text().strip()
        if not name:
            self._setError(self.tr('A material needs a name.'))
            return False
        # S3-2: materials.user_library.update rewrites the entry (FA-A30-1: '' clears the note)
        settings = {'name': name, 'note': self._noteEdit.toPlainText().strip(),
                    'category': self._categoryCombo.currentText(),
                    'aliases': [a.strip() for a in self._aliasesEdit.text().split(',') if a.strip()],
                    'formula': self._formulaEdit.text().strip(), 'cas': self._casEdit.text().strip()}
        try:
            session().call('materials.user_library.update', {'entry_id': entry.id, 'settings': settings})
        except CommandError as ex:
            self._setError(ex.message)
            return False
        self._changed(select=entry.id, message=self.tr('Saved "{0}".').format(name))
        return True

    def duplicateSelected(self, new_id: str | None = None) -> str | None:
        entry_id = self.currentId()
        if not entry_id:
            return None
        try:
            new = session().call('materials.user_library.duplicate', {'entry_id': entry_id, 'new_id': new_id})['id']
        except CommandError as ex:
            self._setError(ex.message)
            return None
        self._changed(select=new, message=self.tr('Duplicated as "{0}".').format(new))
        return new

    def deleteSelected(self, confirm: bool = True) -> bool:
        entry_id = self.currentId()
        if not entry_id:
            return False
        if confirm and not self._confirm(self.tr('Delete material'),
                                         self.tr('Delete "{0}" from your library? The files are removed; '
                                                 'export it first to keep a copy.').format(entry_id)):
            return False
        try:
            session().call('materials.user_library.delete', {'entry_id': entry_id, 'confirm': True})
        except CommandError as ex:
            self._setError(ex.message)
            return False
        self._changed(message=self.tr('Deleted "{0}".').format(entry_id))
        return True

    def exportSelected(self, dest_dir: str | Path | None = None) -> list[Path]:
        entry_id = self.currentId()
        if not entry_id:
            return []
        if dest_dir is None:
            dest_dir = QFileDialog.getExistingDirectory(self, self.tr('Export to folder'))
            if not dest_dir:
                return []
        try:
            paths = [Path(p) for p in session().call('materials.user_library.export', {
                'entry_id': entry_id, 'directory': str(dest_dir)})['paths']]
        except CommandError as ex:
            self._setError(ex.message)
            return []
        self._setInfo(self.tr('Exported {0}').format(', '.join(str(p) for p in paths)))
        return paths

    def importFile(self, json_path: str | Path | None = None, new_id: str | None = None,
                   overwrite: bool = False) -> str | None:
        if json_path is None:
            json_path, _ = QFileDialog.getOpenFileName(self, self.tr('Import material'), '',
                                                       self.tr('Material entry (*.json)'))
            if not json_path:
                return None
        # S3-2: materials.user_library.import_entry (a taken id gets a unique one unless overwrite)
        try:
            new = session().call('materials.user_library.import_entry', {
                'path': str(Path(json_path)), 'new_id': new_id, 'overwrite': overwrite})['id']
        except CommandError as ex:
            self._setError(ex.message)          # 'Import refused: ...'
            return None
        self._changed(select=new, message=self.tr('Imported "{0}".').format(new))
        return new


def openUserLibraryManager(parent=None, catalog=None, select: str | None = None) -> UserLibraryDialog:
    """Module-level form of :meth:`UserLibraryDialog.openUserLibraryManager`."""
    return UserLibraryDialog.openUserLibraryManager(parent, catalog, select)

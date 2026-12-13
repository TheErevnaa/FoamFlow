#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Manage Custom Types — preset-authoring dialog (WS-H2b).

The single place where a Custom Boundary **Preset** (a named, reusable
boundary-level recipe) is created, edited, duplicated, or deleted (decision
D9.B). It reuses :class:`CustomBCEditor` in its preset-authoring context
(``setFieldTexts`` / ``getFieldTexts``) for the field BCs, and persists through
:class:`CustomBCModel`'s preset API (which validates each field's patch type
against the v13 catalog, D8).

User-authored presets are stored with ``provenance = user`` and therefore are
**not** promoted into the normal "Change Boundary Type" picker (D11) — they live
in the advanced/custom library. (Tutorial/builtin presets come from mining, H0.)
"""

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QListWidget, QLineEdit, QPushButton, QLabel,
                               QCheckBox, QGroupBox, QWidget, QTabWidget,
                               QComboBox)

from foamflow.view.setup.boundary_conditions.custom_bc_editor import CustomBCEditor
from foamflow.commands.boundary import custom_types
from foamflow.commands.errors import ValidationFailed
from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
from foamflow.view.theming import status_colors

logger = logging.getLogger(__name__)


class ManageCustomTypesDialog(QDialog):
    """CRUD dialog for user-authored Custom Boundary Presets."""

    def __init__(self, parent, case_root: Path):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Manage Custom BCs'))
        self.resize(860, 620)
        self.setMinimumSize(700, 500)

        self._model = CustomBCModel(case_root)
        self._current = None  # name of the preset being edited (None = unsaved/new)
        self._currentFieldBC = None

        main = QVBoxLayout(self)
        self._tabs = QTabWidget()
        self._tabs.setObjectName('tabs')
        main.addWidget(self._tabs, 1)

        self._buildFieldBCTab()
        self._buildPresetTab()

        self._loadFieldList()
        self._loadList()

    # --------------------------------------------------------------- Field BC tab
    def _buildFieldBCTab(self):
        tab = QWidget()
        outer = QHBoxLayout(tab)

        left = QVBoxLayout()
        outer.addLayout(left, 0)   # joins while empty, then fills (layout_items.py)
        left.addWidget(QLabel(self.tr('Field BCs')))
        self._fieldList = QListWidget()
        self._fieldList.setObjectName('fieldList')
        self._fieldList.currentTextChanged.connect(self._onFieldBCSelect)
        left.addWidget(self._fieldList, 1)

        list_btns = QHBoxLayout()
        left.addLayout(list_btns)
        self._fieldNewBtn = QPushButton(self.tr('New'))
        self._fieldNewBtn.setObjectName('fieldNewBtn')
        self._fieldNewBtn.clicked.connect(self._onFieldBCNew)
        self._fieldDupBtn = QPushButton(self.tr('Duplicate'))
        self._fieldDupBtn.setObjectName('fieldDupBtn')
        self._fieldDupBtn.clicked.connect(self._onFieldBCDuplicate)
        self._fieldDelBtn = QPushButton(self.tr('Delete'))
        self._fieldDelBtn.setObjectName('fieldDelBtn')
        self._fieldDelBtn.clicked.connect(self._onFieldBCDelete)
        for b in (self._fieldNewBtn, self._fieldDupBtn, self._fieldDelBtn):
            list_btns.addWidget(b)

        right = QVBoxLayout()
        outer.addLayout(right, 1)
        form = QFormLayout()
        right.addLayout(form)
        self._fieldNameEdit = QLineEdit()
        self._fieldNameEdit.setObjectName('fieldNameEdit')
        form.addRow(self.tr('Name:'), self._fieldNameEdit)
        self._fieldScopeCombo = QComboBox()
        self._fieldScopeCombo.setObjectName('fieldScopeCombo')
        self._fieldScopeCombo.addItems(CustomBCEditor.STANDARD_FIELDS)
        self._fieldScopeCombo.currentTextChanged.connect(self._onFieldScopeChanged)
        form.addRow(self.tr('Field:'), self._fieldScopeCombo)

        self._fieldEditor = CustomBCEditor(self, object_name='fieldBcEditor')
        self._fieldEditor.setCustomModel(self._model)
        self._fieldEditor.setFields([self._fieldScopeCombo.currentText()])
        right.addWidget(self._fieldEditor, 1)

        note = QLabel(self.tr(
            'Named Field BCs are reusable per-field choices. They appear only '
            'inside matching field dropdowns, never in the whole-boundary '
            'Change Type picker.'))
        note.setWordWrap(True)
        note.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        right.addWidget(note)

        bottom = QHBoxLayout()
        right.addLayout(bottom)
        self._fieldStatus = QLabel('')
        bottom.addWidget(self._fieldStatus, 1)
        self._fieldSaveBtn = QPushButton(self.tr('Save Field BC'))
        self._fieldSaveBtn.setObjectName('fieldSaveBtn')
        self._fieldSaveBtn.clicked.connect(self._saveFieldBC)
        bottom.addWidget(self._fieldSaveBtn)

        self._tabs.addTab(tab, self.tr('Field BCs'))

    def _buildPresetTab(self):
        tab = QWidget()
        outer = QHBoxLayout(tab)

        # ---- Left: preset list + list actions -------------------------------
        left = QVBoxLayout()
        outer.addLayout(left, 0)   # joins while empty, then fills (layout_items.py)
        left.addWidget(QLabel(self.tr('Custom Types (Presets)')))
        self._list = QListWidget()
        self._list.setObjectName('list')
        self._list.currentTextChanged.connect(self._onSelect)
        left.addWidget(self._list, 1)

        list_btns = QHBoxLayout()
        left.addLayout(list_btns)
        self._newBtn = QPushButton(self.tr('New'))
        self._newBtn.setObjectName('newBtn')
        self._newBtn.clicked.connect(self._onNew)
        self._dupBtn = QPushButton(self.tr('Duplicate'))
        self._dupBtn.setObjectName('dupBtn')
        self._dupBtn.clicked.connect(self._onDuplicate)
        self._delBtn = QPushButton(self.tr('Delete'))
        self._delBtn.setObjectName('delBtn')
        self._delBtn.clicked.connect(self._onDelete)
        for b in (self._newBtn, self._dupBtn, self._delBtn):
            list_btns.addWidget(b)

        # ---- Right: editor for the selected/new preset ----------------------
        right = QVBoxLayout()
        outer.addLayout(right, 1)

        form = QFormLayout()
        right.addLayout(form)
        self._nameEdit = QLineEdit()
        self._nameEdit.setObjectName('nameEdit')
        form.addRow(self.tr('Name:'), self._nameEdit)

        # Field BCs (reuses the shared catalog-first editor, preset context).
        self._editor = CustomBCEditor(self, object_name='presetBcEditor')
        self._editor.setCustomModel(self._model)
        self._editor.setFields(CustomBCEditor.STANDARD_FIELDS)
        right.addWidget(self._editor, 1)

        right.addWidget(self._buildMetadataGroup())

        note = QLabel(self.tr(
            'User-authored presets appear in the Change Type picker of every boundary '
            'whose geometry, solver module and fields they fit.'))
        note.setWordWrap(True)
        note.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        right.addWidget(note)

        bottom = QHBoxLayout()
        right.addLayout(bottom)
        self._status = QLabel('')
        bottom.addWidget(self._status, 1)
        self._saveBtn = QPushButton(self.tr('Save Preset'))
        self._saveBtn.setObjectName('saveBtn')
        self._saveBtn.clicked.connect(self._save)
        self._closeBtn = QPushButton(self.tr('Close'))
        self._closeBtn.setObjectName('closeBtn')
        self._closeBtn.clicked.connect(self.accept)
        bottom.addWidget(self._saveBtn)
        bottom.addWidget(self._closeBtn)

        self._tabs.addTab(tab, self.tr('Boundary Presets'))

    def _loadFieldList(self):
        self._fieldList.blockSignals(True)
        self._fieldList.clear()
        for name in self._model.list_field_bcs():
            rec = self._model.get_field_bc(name) or {}
            scope = rec.get('field_scope', '?')
            ptype = rec.get('patchField_type', '?')
            self._fieldList.addItem(f'{name}  [{scope}: {ptype}]')
        self._fieldList.blockSignals(False)

    def _fieldNameFromItemText(self, text: str) -> str:
        return text.split('  [', 1)[0].strip()

    def _onFieldBCSelect(self, item_text: str):
        if not item_text:
            return
        name = self._fieldNameFromItemText(item_text)
        rec = self._model.get_field_bc(name)
        if not rec:
            return
        self._currentFieldBC = name
        self._fieldNameEdit.setText(name)
        scope = rec.get('field_scope') or 'U'
        self._fieldScopeCombo.blockSignals(True)
        idx = self._fieldScopeCombo.findText(scope)
        if idx < 0:
            self._fieldScopeCombo.addItem(scope)
            idx = self._fieldScopeCombo.findText(scope)
        self._fieldScopeCombo.setCurrentIndex(idx)
        self._fieldScopeCombo.blockSignals(False)
        self._fieldEditor.setFields([scope])
        self._fieldEditor.setFieldText(scope, rec.get('dictionary', ''))
        self._setFieldStatus('')

    def _onFieldBCNew(self):
        self._currentFieldBC = None
        self._fieldList.clearSelection()
        self._fieldNameEdit.clear()
        scope = self._fieldScopeCombo.currentText() or 'U'
        self._fieldEditor.setFields([scope])
        self._fieldEditor.setFieldText(scope, '')
        self._setFieldStatus(self.tr('New Field BC — define one field and Save.'))

    def _onFieldBCDuplicate(self):
        if not self._currentFieldBC:
            self._setFieldStatus(self.tr('Select a Field BC to duplicate.'), error=True)
            return
        base = self._fieldNameEdit.text().strip() or self._currentFieldBC
        self._currentFieldBC = None
        self._fieldNameEdit.setText(f'{base} copy')
        self._fieldList.clearSelection()
        self._setFieldStatus(self.tr('Duplicated — rename and Save.'))

    def _onFieldBCDelete(self):
        item = self._fieldList.currentItem()
        name = self._fieldNameFromItemText(item.text()) if item else self._currentFieldBC
        if not name:
            self._setFieldStatus(self.tr('Select a Field BC to delete.'), error=True)
            return
        custom_types.delete_field_bc(self._model, name)   # boundary.custom_types.field_bc.delete
        self._currentFieldBC = None
        self._loadFieldList()
        self._onFieldBCNew()
        self._setFieldStatus(self.tr('Deleted "{0}".').format(name))

    def _onFieldScopeChanged(self, scope: str):
        if not scope:
            return
        self._fieldEditor.setFields([scope])

    def _saveFieldBC(self) -> bool:
        scope = self._fieldScopeCombo.currentText().strip()
        text = ''
        if self._fieldNameEdit.text().strip():
            text = self._fieldEditor.getFieldText(scope)
            if not text or not text.strip():
                field_texts = self._fieldEditor.getFieldTexts()
                text = field_texts.get(scope, '')
        # boundary.custom_types.field_bc.save: the rule refuses, the dialog shows its own text
        try:
            name = custom_types.save_field_bc(self._model, {
                'name': self._fieldNameEdit.text(), 'field': scope, 'text': text or '',
                'replaces': self._currentFieldBC})['name']
        except ValidationFailed as e:
            self._setFieldStatus(self._refusalText(e, self.tr('Enter a Field BC name.'),
                                                   self.tr('Define a custom dictionary.')), error=True)
            return False
        self._currentFieldBC = name
        self._loadFieldList()
        for i in range(self._fieldList.count()):
            item = self._fieldList.item(i)
            if self._fieldNameFromItemText(item.text()) == name:
                self._fieldList.setCurrentItem(item)
                break
        self._setFieldStatus(self.tr('Saved "{0}".').format(name))
        return True

    def _refusalText(self, e: ValidationFailed, noName: str, noContent: str) -> str:
        err = e.errors[0]
        if err['code'] == 'empty':
            return noName if err['field'] == 'name' else noContent
        return self.tr('Cannot save: {0}').format(err["model_message"])

    def _setFieldStatus(self, text: str, error: bool = False):
        self._fieldStatus.setText(text)
        color = status_colors.danger() if error else status_colors.success()
        self._fieldStatus.setStyleSheet(f'color: {color};')

    # ----------------------------------------------------------------- metadata
    def _buildMetadataGroup(self) -> QWidget:
        group = QGroupBox(self.tr('Compatibility'))
        gl = QVBoxLayout(group)

        geo_row = QHBoxLayout()
        gl.addLayout(geo_row)   # joins while empty, then fills (layout_items.py)
        geo_row.addWidget(QLabel(self.tr('Allowed geometry:')))
        self._geoPatch = QCheckBox('patch')
        self._geoPatch.setObjectName('geoPatch')
        self._geoPatch.setChecked(True)
        self._geoWall = QCheckBox('wall')
        self._geoWall.setObjectName('geoWall')
        geo_row.addWidget(self._geoPatch)
        geo_row.addWidget(self._geoWall)
        geo_row.addStretch()

        sm_row = QHBoxLayout()
        gl.addLayout(sm_row)
        sm_row.addWidget(QLabel(self.tr('Allowed solver modules:')))
        self._solverModules = QLineEdit()
        self._solverModules.setObjectName('solverModules')
        self._solverModules.setPlaceholderText(
            self.tr('comma-separated, e.g. incompressibleFluid, fluid (blank = any)'))
        sm_row.addWidget(self._solverModules, 1)

        hint = QLabel(self.tr(
            'Required fields are the fields you define above; the preset is '
            'offered only where those fields and the geometry/solver match.'))
        hint.setWordWrap(True)
        hint.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        gl.addWidget(hint)
        return group

    def _allowedGeometry(self) -> list:
        geo = []
        if self._geoPatch.isChecked():
            geo.append('patch')
        if self._geoWall.isChecked():
            geo.append('wall')
        return geo

    def _allowedSolverModules(self) -> list:
        return [s.strip() for s in self._solverModules.text().split(',') if s.strip()]

    # -------------------------------------------------------------------- list
    def _loadList(self):
        self._list.blockSignals(True)
        self._list.clear()
        for name in self._model.list_presets():
            self._list.addItem(name)
        self._list.blockSignals(False)

    def _onSelect(self, name: str):
        if not name:
            return
        preset = self._model.get_preset(name)
        if not preset:
            return
        self._current = name
        self._nameEdit.setText(name)
        self._editor.setFieldTexts(preset.get('field_bcs', {}))
        geo = preset.get('allowed_geometry', [])
        self._geoPatch.setChecked('patch' in geo or not geo)
        self._geoWall.setChecked('wall' in geo)
        self._solverModules.setText(', '.join(preset.get('allowed_solver_modules', [])))
        self._setStatus('')

    def _onNew(self):
        self._current = None
        self._list.clearSelection()
        self._nameEdit.clear()
        self._editor.setFieldTexts({})
        self._geoPatch.setChecked(True)
        self._geoWall.setChecked(False)
        self._solverModules.clear()
        self._setStatus(self.tr('New preset — define fields and Save.'))

    def _onDuplicate(self):
        if not self._current:
            self._setStatus(self.tr('Select a preset to duplicate.'), error=True)
            return
        base = self._nameEdit.text().strip() or self._current
        self._current = None
        self._nameEdit.setText(f'{base} copy')
        self._list.clearSelection()
        self._setStatus(self.tr('Duplicated — rename and Save.'))

    def _onDelete(self):
        name = self._list.currentItem().text() if self._list.currentItem() else self._current
        if not name:
            self._setStatus(self.tr('Select a preset to delete.'), error=True)
            return
        custom_types.delete_preset(self._model, name)     # boundary.custom_types.preset.delete
        self._current = None
        self._loadList()
        self._onNew()
        self._setStatus(self.tr('Deleted "{0}".').format(name))

    # -------------------------------------------------------------------- save
    def _save(self) -> bool:
        # boundary.custom_types.preset.save (a rename drops the edited entry first)
        try:
            name = custom_types.save_preset(self._model, {
                'name': self._nameEdit.text(),
                'field_bcs': self._editor.getFieldTexts() if self._nameEdit.text().strip() else {},
                'allowed_geometry': self._allowedGeometry(),
                'allowed_solver_modules': self._allowedSolverModules(),
                'replaces': self._current})['name']
        except ValidationFailed as e:
            self._setStatus(self._refusalText(e, self.tr('Enter a preset name.'),
                                              self.tr('Define at least one field BC.')), error=True)
            return False
        self._current = name
        self._loadList()
        items = self._list.findItems(name, Qt.MatchFlag.MatchExactly)
        if items:
            self._list.setCurrentItem(items[0])
        self._setStatus(self.tr('Saved "{0}".').format(name))
        return True

    def _setStatus(self, text: str, error: bool = False):
        self._status.setText(text)
        color = status_colors.danger() if error else status_colors.success()
        self._status.setStyleSheet(f'color: {color};')


# ------------------------------------------------- BND2 Q1 (owner, 2026-11-19; module tail)
# The Save / Delete buttons write the case's custom-BC file, which the four
# boundary.custom_types writing operations refuse while the solver runs: the
# window refuses them the same way, with the operations' reason
# (custom_types.busy_refusal), and changes nothing.
def _refusingWhileSolverRuns(method, status):
    def wrapped(self):                    # the buttons' slots take no argument
        text = custom_types.busy_refusal()
        if text:
            getattr(self, status)(text, error=True)
            return False
        return method(self)
    wrapped.__wrapped__ = method
    wrapped.__name__ = method.__name__
    return wrapped


def _installBusyRefusals():
    import sys
    module = sys.modules[__name__]
    for cls in [c for c in vars(module).values() if isinstance(c, type) and c.__module__ == __name__]:
        for name, status in (('_save', '_setStatus'), ('_onDelete', '_setStatus'),
                             ('_saveFieldBC', '_setFieldStatus'), ('_onFieldBCDelete', '_setFieldStatus')):
            if name in vars(cls) and hasattr(cls, status):
                setattr(cls, name, _refusingWhileSolverRuns(vars(cls)[name], status))


_installBusyRefusals()


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path: the four writing buttons (Save / Delete of a preset, Save / Delete of a Field BC)
# call boundary.custom_types.preset.save / .preset.delete / .field_bc.save / .field_bc.delete, the
# operations an API client calls; a refusal reaches the button's own status text as before. The
# dialog's model is then read again from the case's file, which the operation wrote. Without an open
# project the former rule runs on the dialog's model.
class _CustomTypesByOperation:
    """The dialog's ``custom_types``: the helpers it reads pass through; the four writes go to the
    operations."""
    _OPS = {'save_preset': ('boundary.custom_types.preset.save',
                            lambda v: {'name': v.get('name'), 'field_bcs': v.get('field_bcs') or {},
                                       'allowed_geometry': v.get('allowed_geometry'),
                                       'allowed_solver_modules': v.get('allowed_solver_modules'),
                                       'replaces': v.get('replaces')}),
            'save_field_bc': ('boundary.custom_types.field_bc.save',
                              lambda v: {'name': v.get('name'), 'field': v.get('field'), 'text': v.get('text'),
                                         'replaces': v.get('replaces')}),
            'delete_preset': ('boundary.custom_types.preset.delete', lambda name: {'name': name}),
            'delete_field_bc': ('boundary.custom_types.field_bc.delete', lambda name: {'name': name})}

    def __init__(self, module):
        self._module = module

    def __getattr__(self, name):
        if name not in self._OPS:
            return getattr(self._module, name)

        def write(model, arg):
            from foamflow.commands.session import session
            from . import one_operation as _one
            if not _one.routable():
                return getattr(self._module, name)(model, arg)
            op_id, params = self._OPS[name]
            try:
                return session().call(op_id, params(arg), raw=True)
            finally:
                fresh = CustomBCModel(model.case_root)
                model.__dict__.update(fresh.__dict__)
        return write


custom_types = _CustomTypesByOperation(custom_types)


# ------------------------------------------------- GW.6 lane B (widget audit bc/28, owner-approved 2026-12-07; module tail)
# One list-detail skeleton on both tabs: the saved list in a titled box with New / Duplicate / Delete,
# the scope note on top as a hint, 'Identity' (Name + ONE Field combo), '1. Start from' (Patch type +
# Insert Template with its Required entries under it, then Saved Field BC + Apply Saved), '2. Dictionary
# text' (the raw editor takes the spare height; State, Validate Syntax and Revert on one row), on Boundary
# Presets '3. Compatibility'; one footer under the tabs (status, Save Field BC / Save Preset, Close), Save
# the primary button.  Widgets only move: objectNames, slots and the four operations stay as they are.
def _gw6WidgetsOf(layout):
    from foamflow.view.widgets.layout_items import layoutWidgets
    return [w for w in layoutWidgets(layout) if w is not None]


def _gw6LayoutHolding(layout, widget):
    from foamflow.view.widgets.layout_items import childLayouts
    for sub in childLayouts(layout):
        if sub is not None and sub.indexOf(widget) >= 0:
            return sub
    return None


def _gw6Row(host, *widgets, stretchAfter=None, source=None):
    # the row joins its host while still empty, then fills (layout_items.py: addLayout wraps present items)
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    host.addLayout(row)
    for i, w in enumerate(widgets):
        if w is None:
            row.addStretch(1)
            continue
        if source is not None:
            source.removeWidget(w)
        row.addWidget(w, 1 if i == stretchAfter else 0)
    return row


def _gw6RegroupEditor(editor, prefix):
    """Give one CustomBCEditor the '1. Start from' / '2. Dictionary text' steps (this dialog only)."""
    from PySide6.QtWidgets import QPlainTextEdit
    lay = editor.layout()
    # 1. Start from
    start = QGroupBox(editor.tr('1. Start from'), editor)
    start.setObjectName(f'{prefix}StartFromGroup')
    sl = QVBoxLayout(start)
    pt = _gw6LayoutHolding(lay, editor._patchTypeCombo)
    ptw = _gw6WidgetsOf(pt)
    _gw6Row(sl, *ptw, stretchAfter=ptw.index(editor._patchTypeCombo), source=pt)
    for w in (editor._patchTypeDesc, editor._parameterForm):
        lay.removeWidget(w)
        sl.addWidget(w)
    sv = _gw6LayoutHolding(lay, editor._savedFieldBCCombo)
    svw = _gw6WidgetsOf(sv)
    _gw6Row(sl, *svw, stretchAfter=svw.index(editor._savedFieldBCCombo), source=sv)
    # 2. Dictionary text
    dic = QGroupBox(editor.tr('2. Dictionary text'), editor)
    dic.setObjectName(f'{prefix}DictionaryGroup')
    dl = QVBoxLayout(dic)
    info = [w for w in editor.findChildren(QLabel) if w.parentWidget() is editor
            and lay.indexOf(w) > lay.indexOf(editor._checkOutput) and lay.indexOf(w) < lay.indexOf(editor._editor)]
    for w in info + [editor._editor]:
        lay.removeWidget(w)
        dl.addWidget(w, 1 if isinstance(w, QPlainTextEdit) else 0)
    lay.removeWidget(editor._stateLabel)
    lay.removeWidget(editor._validateBtn)
    lay.removeWidget(editor._statusLabel)
    lay.removeWidget(editor._revertBtn)
    _gw6Row(dl, editor._stateLabel, None, editor._statusLabel, editor._validateBtn, editor._revertBtn)
    pos = lay.indexOf(editor._checkOutput) + 1
    lay.insertWidget(1, start)          # under the editor's own Field row
    lay.insertWidget(pos + 1, dic, 1)
    return start, dic


def _gw6ListBox(title, objectName, layout):
    """Put the list column (label, list, New / Duplicate / Delete) into a titled box."""
    box = QGroupBox(title)
    box.setObjectName(objectName)
    bl = QVBoxLayout(box)
    from foamflow.view.widgets.layout_items import childLayouts
    for w in _gw6WidgetsOf(layout):
        layout.removeWidget(w)
        if isinstance(w, QLabel):
            w.setVisible(False)        # the old plain heading: the box title replaces it (kept, hidden)
            continue
        bl.addWidget(w, 1)
    for sub in childLayouts(layout):
        if sub is None:
            continue
        btns = _gw6WidgetsOf(sub)
        _gw6Row(bl, *btns, source=sub)
    box.setMinimumWidth(220)
    return box


def _gw6Identity(dlg, title, objectName, rows):
    box = QGroupBox(title)
    box.setObjectName(objectName)
    form = QFormLayout(box)
    for label, w in rows:
        form.addRow(label, w)
    return box


def _gw6Note(text):
    from .bc_layout import mutedHint
    return mutedHint(text)


def _gw6Layout(self):
    from .bc_layout import mutedHint
    for btn in (self._fieldNewBtn, self._fieldDupBtn, self._fieldDelBtn, self._newBtn, self._dupBtn,
                self._delBtn, self._closeBtn):
        btn.setAutoDefault(False)
    footer = QHBoxLayout()
    footer.setObjectName('gw6Footer')
    self.layout().addLayout(footer)     # joins while empty (layout_items.py)
    for tabIndex, (listW, nameEdit, editor, saveBtn, status, listTitle, prefix) in enumerate((
            (self._fieldList, self._fieldNameEdit, self._fieldEditor, self._fieldSaveBtn, self._fieldStatus,
             self.tr('Saved Field BCs'), 'fieldBc'),
            (self._list, self._nameEdit, self._editor, self._saveBtn, self._status,
             self.tr('Custom Types (Presets)'), 'preset'))):
        tab = self._tabs.widget(tabIndex)
        outer = tab.layout()
        from foamflow.view.widgets.layout_items import childLayouts
        left, right = [s for s in childLayouts(outer) if s is not None][:2]
        box = _gw6ListBox(listTitle, f'{prefix}ListBox', left)
        outer.insertWidget(0, box, 0)
        # the right column: [form, editor, (metadata), note, bottom]
        form = _gw6LayoutHolding(right, nameEdit) or [s for s in childLayouts(right) if s is not None][0]
        notes = [w for w in _gw6WidgetsOf(right) if isinstance(w, QLabel)]
        for n in notes:
            right.removeWidget(n)
            hint = mutedHint(n.text(), tab, f'{prefix}ScopeHint')
            n.setVisible(False)        # the old bottom note (kept, hidden): the hint on top shows its text
            right.insertWidget(0, hint)
        # Identity: Name + one Field combo
        fieldCombo = self._fieldScopeCombo if tabIndex == 0 else editor._fieldCombo
        for w in (nameEdit, self._fieldScopeCombo) if tabIndex == 0 else (nameEdit,):
            lbl = form.labelForField(w)
            form.takeRow(w) if hasattr(form, 'takeRow') else None
            if lbl is not None:
                lbl.setVisible(False)  # the new Identity form gives the label
        own = _gw6LayoutHolding(editor.layout(), editor._fieldCombo)
        ownLabels = [w for w in _gw6WidgetsOf(own) if isinstance(w, QLabel)] if own is not None else []
        if tabIndex == 0:
            # the editor holds only this one field here: its own Field combo is hidden (kept, still set)
            editor._fieldCombo.setVisible(False)
            for w in ownLabels:
                w.setVisible(False)
        else:
            if own is not None:
                own.removeWidget(editor._fieldCombo)
            for w in ownLabels:
                w.setVisible(False)
        ident = _gw6Identity(self, self.tr('Identity'), f'{prefix}IdentityGroup',
                             [(self.tr('Name'), nameEdit), (self.tr('Field'), fieldCombo)])
        right.insertWidget(1, ident)
        _gw6RegroupEditor(editor, prefix)
        if tabIndex == 1:
            self._geoPatch.parentWidget().setTitle(self.tr('3. Compatibility'))
        # the bottom row moves to the one footer under the tabs
        bottom = _gw6LayoutHolding(right, saveBtn)
        if bottom is not None:
            for w in _gw6WidgetsOf(bottom):
                bottom.removeWidget(w)
        footer.addWidget(status, 1)
        saveBtn.setDefault(tabIndex == 0)
        footer.addWidget(saveBtn)
    footer.addWidget(self._closeBtn)
    self._tabs.currentChanged.connect(lambda _i, s=self: _gw6FooterFollow(s))
    _gw6FooterFollow(self)


def _gw6FooterFollow(self):
    onField = self._tabs.currentIndex() == 0
    for w in (self._fieldStatus, self._fieldSaveBtn):
        w.setVisible(onField)
    for w in (self._status, self._saveBtn):
        w.setVisible(not onField)
    self._fieldSaveBtn.setDefault(onField)
    self._saveBtn.setDefault(not onField)


_ManageCustomTypesDialog_init_before_gw6 = ManageCustomTypesDialog.__init__


def _ManageCustomTypesDialog_init_gw6(self, parent, case_root):
    _ManageCustomTypesDialog_init_before_gw6(self, parent, case_root)
    self._gw6Layout()


_ManageCustomTypesDialog_init_gw6.__wrapped__ = _ManageCustomTypesDialog_init_before_gw6
ManageCustomTypesDialog.__init__ = _ManageCustomTypesDialog_init_gw6
ManageCustomTypesDialog._gw6Layout = _gw6Layout

# GW.7 t5: keep the wrapped __init__'s annotations, which typing.get_type_hints reads (FF-0770, as panel_layout.wrapInit).
import functools  # noqa: E402
functools.update_wrapper(_ManageCustomTypesDialog_init_gw6, _ManageCustomTypesDialog_init_before_gw6)

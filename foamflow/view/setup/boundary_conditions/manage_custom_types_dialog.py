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
from foamflow.openfoam.boundary_conditions.custom_bc_model import (
    CustomBCModel, PROVENANCE_USER)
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
        left.addWidget(QLabel(self.tr('Field BCs')))
        self._fieldList = QListWidget()
        self._fieldList.setObjectName('fieldList')
        self._fieldList.currentTextChanged.connect(self._onFieldBCSelect)
        left.addWidget(self._fieldList, 1)

        list_btns = QHBoxLayout()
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
        left.addLayout(list_btns)
        outer.addLayout(left, 0)

        right = QVBoxLayout()
        form = QFormLayout()
        self._fieldNameEdit = QLineEdit()
        self._fieldNameEdit.setObjectName('fieldNameEdit')
        form.addRow(self.tr('Name:'), self._fieldNameEdit)
        self._fieldScopeCombo = QComboBox()
        self._fieldScopeCombo.setObjectName('fieldScopeCombo')
        self._fieldScopeCombo.addItems(CustomBCEditor.STANDARD_FIELDS)
        self._fieldScopeCombo.currentTextChanged.connect(self._onFieldScopeChanged)
        form.addRow(self.tr('Field:'), self._fieldScopeCombo)
        right.addLayout(form)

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
        self._fieldStatus = QLabel('')
        bottom.addWidget(self._fieldStatus, 1)
        self._fieldSaveBtn = QPushButton(self.tr('Save Field BC'))
        self._fieldSaveBtn.setObjectName('fieldSaveBtn')
        self._fieldSaveBtn.clicked.connect(self._saveFieldBC)
        bottom.addWidget(self._fieldSaveBtn)
        right.addLayout(bottom)

        outer.addLayout(right, 1)
        self._tabs.addTab(tab, self.tr('Field BCs'))

    def _buildPresetTab(self):
        tab = QWidget()
        outer = QHBoxLayout(tab)

        # ---- Left: preset list + list actions -------------------------------
        left = QVBoxLayout()
        left.addWidget(QLabel(self.tr('Custom Types (Presets)')))
        self._list = QListWidget()
        self._list.setObjectName('list')
        self._list.currentTextChanged.connect(self._onSelect)
        left.addWidget(self._list, 1)

        list_btns = QHBoxLayout()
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
        left.addLayout(list_btns)
        outer.addLayout(left, 0)

        # ---- Right: editor for the selected/new preset ----------------------
        right = QVBoxLayout()

        form = QFormLayout()
        self._nameEdit = QLineEdit()
        self._nameEdit.setObjectName('nameEdit')
        form.addRow(self.tr('Name:'), self._nameEdit)
        right.addLayout(form)

        # Field BCs (reuses the shared catalog-first editor, preset context).
        self._editor = CustomBCEditor(self, object_name='presetBcEditor')
        self._editor.setCustomModel(self._model)
        self._editor.setFields(CustomBCEditor.STANDARD_FIELDS)
        right.addWidget(self._editor, 1)

        right.addWidget(self._buildMetadataGroup())

        note = QLabel(self.tr(
            'User-authored presets are stored as "user" provenance and appear in '
            'the advanced custom library — not the normal Change Type picker.'))
        note.setWordWrap(True)
        note.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        right.addWidget(note)

        bottom = QHBoxLayout()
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
        right.addLayout(bottom)

        outer.addLayout(right, 1)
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
        self._model.remove_field_bc(name)
        self._model.save()
        self._currentFieldBC = None
        self._loadFieldList()
        self._onFieldBCNew()
        self._setFieldStatus(self.tr(f'Deleted "{name}".'))

    def _onFieldScopeChanged(self, scope: str):
        if not scope:
            return
        self._fieldEditor.setFields([scope])

    def _saveFieldBC(self) -> bool:
        name = self._fieldNameEdit.text().strip()
        if not name:
            self._setFieldStatus(self.tr('Enter a Field BC name.'), error=True)
            return False
        scope = self._fieldScopeCombo.currentText().strip()
        text = self._fieldEditor.getFieldText(scope)
        if not text or not text.strip():
            field_texts = self._fieldEditor.getFieldTexts()
            text = field_texts.get(scope, '')
        if not text or not text.strip():
            self._setFieldStatus(self.tr('Define a custom dictionary.'), error=True)
            return False

        if self._currentFieldBC and self._currentFieldBC != name:
            self._model.remove_field_bc(self._currentFieldBC)

        try:
            self._model.add_field_bc(name, scope, text, validate=True)
        except ValueError as e:
            self._setFieldStatus(self.tr(f'Cannot save: {e}'), error=True)
            return False

        self._model.save()
        self._currentFieldBC = name
        self._loadFieldList()
        for i in range(self._fieldList.count()):
            item = self._fieldList.item(i)
            if self._fieldNameFromItemText(item.text()) == name:
                self._fieldList.setCurrentItem(item)
                break
        self._setFieldStatus(self.tr(f'Saved "{name}".'))
        return True

    def _setFieldStatus(self, text: str, error: bool = False):
        self._fieldStatus.setText(text)
        color = status_colors.danger() if error else status_colors.success()
        self._fieldStatus.setStyleSheet(f'color: {color};')

    # ----------------------------------------------------------------- metadata
    def _buildMetadataGroup(self) -> QWidget:
        group = QGroupBox(self.tr('Compatibility'))
        gl = QVBoxLayout(group)

        geo_row = QHBoxLayout()
        geo_row.addWidget(QLabel(self.tr('Allowed geometry:')))
        self._geoPatch = QCheckBox('patch')
        self._geoPatch.setObjectName('geoPatch')
        self._geoPatch.setChecked(True)
        self._geoWall = QCheckBox('wall')
        self._geoWall.setObjectName('geoWall')
        geo_row.addWidget(self._geoPatch)
        geo_row.addWidget(self._geoWall)
        geo_row.addStretch()
        gl.addLayout(geo_row)

        sm_row = QHBoxLayout()
        sm_row.addWidget(QLabel(self.tr('Allowed solver modules:')))
        self._solverModules = QLineEdit()
        self._solverModules.setObjectName('solverModules')
        self._solverModules.setPlaceholderText(
            self.tr('comma-separated, e.g. incompressibleFluid, fluid (blank = any)'))
        sm_row.addWidget(self._solverModules, 1)
        gl.addLayout(sm_row)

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
        self._model.remove_preset(name)
        self._model.save()
        self._current = None
        self._loadList()
        self._onNew()
        self._setStatus(self.tr(f'Deleted "{name}".'))

    # -------------------------------------------------------------------- save
    def _save(self) -> bool:
        name = self._nameEdit.text().strip()
        if not name:
            self._setStatus(self.tr('Enter a preset name.'), error=True)
            return False
        field_bcs = self._editor.getFieldTexts()
        if not field_bcs:
            self._setStatus(self.tr('Define at least one field BC.'), error=True)
            return False

        # Renaming an existing preset: drop the old entry.
        if self._current and self._current != name:
            self._model.remove_preset(self._current)

        try:
            self._model.add_preset(
                name, field_bcs,
                provenance=PROVENANCE_USER,
                required_fields=sorted(field_bcs.keys()),
                allowed_geometry=self._allowedGeometry(),
                allowed_solver_modules=self._allowedSolverModules(),
                validate=True)
        except ValueError as e:
            self._setStatus(self.tr(f'Cannot save: {e}'), error=True)
            return False

        self._model.save()
        self._current = name
        self._loadList()
        items = self._list.findItems(name, Qt.MatchFlag.MatchExactly)
        if items:
            self._list.setCurrentItem(items[0])
        self._setStatus(self.tr(f'Saved "{name}".'))
        return True

    def _setStatus(self, text: str, error: bool = False):
        self._status.setText(text)
        color = status_colors.danger() if error else status_colors.success()
        self._status.setStyleSheet(f'color: {color};')

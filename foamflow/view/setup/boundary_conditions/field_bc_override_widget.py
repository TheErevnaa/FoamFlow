#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Reusable per-field custom-BC selector for physical type dialogs (D12/D13).

Embedded into every physical-type dialog (via the boundary page) so per-field
customization is reachable *in context*: each field the case produces gets a
selector — Standard / a saved named Field BC / a local custom / **New Custom…**.
"New Custom…" opens the catalog-first editor scoped to that one field and can
optionally name & save the result as a reusable Field BC (D12).
"""

import logging
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QCheckBox, QVBoxLayout, QWidget)

from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
from foamflow.view.setup.boundary_conditions.custom_bc_editor import CustomBCEditor
from foamflow.view.theming import status_colors

logger = logging.getLogger(__name__)


def _resolve_solver_module():
    try:
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
        return getattr(cmd, 'solver_module', None) if cmd else None
    except Exception:
        return None


class NewCustomFieldDialog(QDialog):
    """Author (and optionally name+save) a custom dict for a single field."""

    def __init__(self, field, model, solver_module=None, initial_text='', parent=None):
        super().__init__(parent)
        self._field = field
        self._model = model
        self.setWindowTitle(self.tr(f'Custom Boundary Condition — {field}'))
        self.resize(560, 480)

        layout = QVBoxLayout(self)
        self._editor = CustomBCEditor(self)
        if solver_module:
            self._editor.setSolverModule(solver_module)
        self._editor.setFields([field])
        if initial_text:
            self._editor.setFieldTexts({field: initial_text})
        layout.addWidget(self._editor, 1)

        save_row = QHBoxLayout()
        self._saveCheck = QCheckBox(self.tr('Save as reusable Field BC named:'))
        self._saveCheck.setObjectName('saveCheck')
        self._nameEdit = QLineEdit()
        self._nameEdit.setObjectName('nameEdit')
        self._nameEdit.setPlaceholderText(self.tr('e.g. swirlInletU'))
        save_row.addWidget(self._saveCheck)
        save_row.addWidget(self._nameEdit, 1)
        layout.addLayout(save_row)

        self._status = QLabel('')
        self._status.setStyleSheet(f'color: {status_colors.danger()};')
        layout.addWidget(self._status)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._onAccept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._text = ''
        self._savedName = None

    def _onAccept(self):
        text = self._editor.getFieldTexts().get(self._field, '')
        if not text or not text.strip():
            self._status.setText(self.tr('Enter a boundary condition dictionary, or Cancel.'))
            return
        if self._saveCheck.isChecked():
            name = self._nameEdit.text().strip()
            if not name:
                self._status.setText(self.tr('Enter a name, or untick "Save as reusable".'))
                return
            try:
                self._model.add_field_bc(name, self._field, text)
            except ValueError as e:
                self._status.setText(self.tr(f'Cannot save: {e}'))
                return
            self._savedName = name
        self._text = text
        self.accept()

    @property
    def text(self):
        return self._text

    @property
    def saved_name(self):
        return self._savedName


class FieldBCOverrideWidget(QGroupBox):
    """Per-field custom-BC selector shown inside a boundary type dialog."""

    STANDARD = 'standard'
    SAVED = 'saved'
    LOCAL = 'local'
    NEW = 'new'

    def __init__(self, bcid, case_root: Path, parent=None, fields=None, solver_module=None):
        super().__init__(parent)
        self.setTitle(self.tr('Field Overrides'))
        self._bcid = bcid
        # include_library=True so a patch linked to a tutorial/library preset
        # resolves its effective fields here too (gap #5).
        self._model = CustomBCModel(case_root, include_library=True) if case_root is not None else None
        self._solver_module = solver_module or _resolve_solver_module()
        self._combos = {}
        self._notes = {}
        self._prev = {}
        self._guard = False

        layout = QVBoxLayout(self)
        hint = QLabel(self.tr(
            'Keep "Standard" to use this boundary type\'s own settings, or choose / '
            'create a custom condition for a single field. Custom fields override '
            'this type only for that field.'))
        hint.setWordWrap(True)
        hint.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        layout.addWidget(hint)

        self._form = QFormLayout()
        layout.addLayout(self._form)

        if self._model is None:
            self.setVisible(False)
            return

        # Always offer every field the case produces (gap #1: no longer hidden
        # when there are no saved Field BCs yet).
        for field in self._resolveFields(fields):
            self._form.addRow(field + ':', self._buildRow(field))

        self.setVisible(bool(self._combos))

    def _resolveFields(self, fields):
        if fields:
            return list(fields)
        try:
            from foamflow.openfoam.v13.case_fields import editable_fields
            return editable_fields() or CustomBCEditor.STANDARD_FIELDS
        except Exception:
            logger.debug('Could not derive editable fields for override widget', exc_info=True)
            return CustomBCEditor.STANDARD_FIELDS

    def ensureField(self, field: str):
        """Expose an arbitrary field row (e.g. p_rgh, pointDisplacement,
        phase-qualified U.gas) so any field present in the case can receive a
        custom BC through this widget — not just the default standard set."""
        if self._model is None:
            return None
        if field not in self._combos:
            self._form.addRow(field + ':', self._buildRow(field))
            self.setVisible(True)
        return self._combos.get(field)

    def _buildRow(self, field: str):
        container = QWidget(self)
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        combo = QComboBox(container)
        combo.setObjectName('buildRowCombo')
        note = QLabel('')
        note.setStyleSheet(f'color: {status_colors.warning()}; font-size: 11px;')
        row.addWidget(combo, 1)
        row.addWidget(note)

        # Register before populate/refresh so handlers can resolve the field.
        self._combos[field] = combo
        self._notes[field] = note

        self._populateCombo(field, combo)
        combo.currentIndexChanged.connect(lambda _idx, f=field: self._onComboChanged(f))
        self._prev[field] = combo.currentIndex()
        self._refreshNote(field)
        return container

    def _populateCombo(self, field, combo):
        self._guard = True
        combo.clear()
        combo.addItem(self.tr('Standard'), {'kind': self.STANDARD})
        for name in self._model.list_field_bcs(field):
            rec = self._model.get_field_bc(name) or {}
            combo.addItem(f'{name} ({rec.get("patchField_type", "?")})',
                          {'kind': self.SAVED, 'name': name})

        # Preserve an existing effective custom that isn't a known saved BC.
        effective = self._model.effective_field_bcs(self._bcid).get(field)
        selected = 0
        if effective:
            matched = next(
                (i for i in range(combo.count())
                 if (combo.itemData(i) or {}).get('kind') == self.SAVED
                 and (self._model.get_field_bc((combo.itemData(i) or {}).get('name')) or {}).get('dictionary') == effective),
                None)
            if matched is not None:
                selected = matched
            else:
                combo.addItem(self.tr('Custom (local)'), {'kind': self.LOCAL, 'dictionary': effective})
                selected = combo.count() - 1

        combo.addItem(self.tr('New Custom…'), {'kind': self.NEW})
        combo.setCurrentIndex(selected)
        self._guard = False

    def _onComboChanged(self, field):
        if self._guard:
            return
        combo = self._combos[field]
        data = combo.currentData() or {}
        if data.get('kind') == self.NEW:
            self._openNewCustom(field)
            return
        self._prev[field] = combo.currentIndex()
        self._refreshNote(field)

    def _openNewCustom(self, field):
        combo = self._combos[field]
        # Seed with an existing local dict if one is selected.
        prev_data = combo.itemData(self._prev.get(field, 0)) or {}
        initial = prev_data.get('dictionary', '') if prev_data.get('kind') == self.LOCAL else ''
        dlg = NewCustomFieldDialog(field, self._model, self._solver_module, initial, self)
        if dlg.exec():
            if dlg.saved_name:
                # Now a reusable saved Field BC — rebuild and select it.
                self._populateCombo(field, combo)
                idx = next((i for i in range(combo.count())
                            if (combo.itemData(i) or {}).get('name') == dlg.saved_name), 0)
                self._guard = True
                combo.setCurrentIndex(idx)
                self._guard = False
            else:
                # Local-only custom: replace/insert the LOCAL item and select it.
                self._setLocal(field, dlg.text)
        else:
            # Cancelled — revert to the previous selection.
            self._guard = True
            combo.setCurrentIndex(self._prev.get(field, 0))
            self._guard = False
        self._prev[field] = combo.currentIndex()
        self._refreshNote(field)

    def _setLocal(self, field, text):
        combo = self._combos[field]
        self._guard = True
        # Drop any existing LOCAL item.
        for i in range(combo.count()):
            if (combo.itemData(i) or {}).get('kind') == self.LOCAL:
                combo.removeItem(i)
                break
        # Insert just before "New Custom…" (the last item).
        insert_at = combo.count() - 1
        combo.insertItem(insert_at, self.tr('Custom (local)'),
                         {'kind': self.LOCAL, 'dictionary': text})
        combo.setCurrentIndex(insert_at)
        self._guard = False

    def _refreshNote(self, field):
        data = self._combos[field].currentData() or {}
        custom = data.get('kind') in (self.SAVED, self.LOCAL)
        self._notes[field].setText(self.tr('↳ overrides this type') if custom else '')

    def save(self):
        if self._model is None:
            return
        for field, combo in self._combos.items():
            data = combo.currentData() or {}
            kind = data.get('kind')
            if kind == self.SAVED:
                self._model.apply_field_bc(self._bcid, data.get('name'))
            elif kind == self.LOCAL:
                self._model.set_field_custom(self._bcid, field, data.get('dictionary', ''))
            elif kind == self.STANDARD:
                self._model.clear_field(self._bcid, field)

        self._model.save()
        try:
            from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
            BoundaryCondition.reset_custom_bc_store()
        except Exception:
            logger.debug('Could not reset custom BC model singleton', exc_info=True)

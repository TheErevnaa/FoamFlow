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

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QCheckBox, QVBoxLayout, QWidget)

from foamflow.commands.boundary import custom_fields
from foamflow.commands.errors import ValidationFailed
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


def _mesh_patch_type(bcid):
    """Mesh patch type ('patch', 'wall', ...) of a boundary, or None when unknown."""
    if not bcid:
        return None
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        gt = BoundaryDB.getGeometryType(BoundaryDB.getBoundaryType(bcid)).value
    except Exception:
        return None
    return {'mappedWall': 'wall'}.get(gt, gt)


class NewCustomFieldDialog(QDialog):
    """Author (and optionally name+save) a custom dict for a single field."""

    def __init__(self, field, model, solver_module=None, initial_text='', parent=None, *, bcid=None,
                 initial_binding=None):
        super().__init__(parent)
        self._field = field
        self._model = model
        self._binding = None
        self.setWindowTitle(self.tr('Custom Boundary Condition — {0}').format(field))
        self.resize(560, 480)

        layout = QVBoxLayout(self)
        self._editor = CustomBCEditor(self); self._editor.setCustomModel(model)  # noqa: E702; FA-A37-10: Saved Field BC lists this case's saved Field BCs
        if solver_module:
            self._editor.setSolverModule(solver_module)
        pt = _mesh_patch_type(bcid)
        if pt:
            self._editor.setMeshPatchType(pt)
        self._editor.setFields([field])
        if initial_text:
            self._editor.setFieldTexts({field: initial_text})
        # Executable expression binding (W4 BC): the editor plans against this boundary.
        self._editor.setBindingContext(bcid, getattr(model, 'case_root', None))
        if initial_text and initial_binding:
            self._editor.setBinding(field, initial_text, initial_binding)
        layout.addWidget(self._editor, 1)

        save_row = QHBoxLayout()
        self._saveCheck = QCheckBox(self.tr('Save as reusable Field BC named:'))
        self._saveCheck.setObjectName('saveCheck')
        self._nameEdit = QLineEdit()
        self._nameEdit.setObjectName('nameEdit')
        self._nameEdit.setPlaceholderText(self.tr('e.g. swirlInletU'))
        self._nameEdit.setEnabled(False)  # a name is read only when Save as reusable is ticked
        self._saveCheck.toggled.connect(self._nameEdit.setEnabled)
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
        name = self._nameEdit.text() if self._saveCheck.isChecked() else None
        try:
            custom_fields.check_new_custom(self._model, self._field, text, name)
        except ValidationFailed as e:
            err = e.errors[0]
            if err['code'] == 'empty':
                self._status.setText(self.tr('Enter a name, or untick "Save as reusable".') if err['field'] == 'name'
                                     else self.tr('Enter a boundary condition dictionary, or Cancel.'))
            else:
                self._status.setText(self.tr('Cannot save: {0}').format(err["model_message"]))
            return
        if name is not None:
            self._savedName = name.strip()
        self._text = text
        self._binding = None if self._savedName else self._editor.bindingFor(self._field)
        self.accept()

    @property
    def text(self):
        return self._text

    @property
    def saved_name(self):
        return self._savedName

    @property
    def binding(self):
        """The expression-binding record when the accepted text is a generated binding."""
        return self._binding


class FieldBCOverrideWidget(QGroupBox):
    """Per-field custom-BC selector shown inside a boundary type dialog."""

    STANDARD = 'standard'
    SAVED = 'saved'
    LOCAL = 'local'
    NEW = 'new'

    # STB-09: True when the field list was read, False while it could not be read.
    fieldListStateChanged = Signal(bool)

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
        self._fieldListError = None     # STB-09: reason while the field list cannot be read
        self._okButtonsDisabled = []    # host OK buttons this widget disabled

        layout = QVBoxLayout(self)
        hint = QLabel(self.tr(
            'Keep "Standard" to use this boundary type\'s own settings, or choose / '
            'create a custom condition for a single field. Custom fields override '
            'this type only for that field.'))
        hint.setWordWrap(True)
        hint.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        layout.addWidget(hint)

        # STB-09: shown only when the field list cannot be read.
        self._errorRow = QWidget(self)
        errorLayout = QHBoxLayout(self._errorRow)
        errorLayout.setContentsMargins(0, 0, 0, 0)
        self._errorLabel = QLabel('', self._errorRow)
        self._errorLabel.setObjectName('bcOverride.fieldListError')
        self._errorLabel.setWordWrap(True)
        self._errorLabel.setStyleSheet(f'color: {status_colors.danger()};')
        self._retryButton = QPushButton(self.tr('Retry'), self._errorRow)
        self._retryButton.setObjectName('bcOverride.fieldListRetry')
        self._retryButton.clicked.connect(self.retryFieldList)
        errorLayout.addWidget(self._errorLabel, 1)
        errorLayout.addWidget(self._retryButton)
        self._errorRow.setVisible(False)
        layout.addWidget(self._errorRow)

        self._form = QFormLayout()
        layout.addLayout(self._form)

        if self._model is None:
            self.setVisible(False)
            return

        # Always offer every field the case produces (gap #1: no longer hidden
        # when there are no saved Field BCs yet).
        self._fields = fields
        self._loadFields()

    def _loadFields(self):
        """Read the field list and add its rows; on a read fault show the error line (STB-09)."""
        from foamflow.openfoam.v13.case_fields import FieldListReadError
        try:
            fields = self._resolveFields(self._fields, strict=True)
        except FieldListReadError as e:
            self._setFieldListError(e.reason)
            fields = []
        else:
            self._setFieldListError(None)
        self._addFieldRows(fields)

    def _addFieldRows(self, fields):
        for field in fields:
            if field not in self._combos:
                self._form.addRow(field + ':', self._buildRow(field))

        self.setVisible(bool(self._combos) or self._fieldListError is not None)

    def fieldListError(self):
        """STB-09: the reason the field list could not be read, or None."""
        return self._fieldListError

    def retryFieldList(self):
        """STB-09: read the field list again; on success show the fields and release OK."""
        if self._model is None:
            return
        self._loadFields()

    def _resolveFields(self, fields, strict=False):
        """The fields to offer; with ``strict`` a field-list read fault raises FieldListReadError."""
        if fields:
            return list(fields)
        from foamflow.openfoam.v13.case_fields import FieldListReadError
        try:
            from foamflow.openfoam.v13.case_fields import editable_fields
            return editable_fields(strict=strict) or CustomBCEditor.STANDARD_FIELDS
        except FieldListReadError:
            raise
        except Exception:
            logger.debug('Could not derive editable fields for override widget', exc_info=True)
            return CustomBCEditor.STANDARD_FIELDS

    def _setFieldListError(self, reason):
        changed = (reason is None) != (self._fieldListError is None)
        self._fieldListError = reason
        if reason is None:
            self._errorLabel.setText('')
        else:
            self._errorLabel.setText(self.tr('Could not read the field list: ') + reason)
        self._errorRow.setVisible(reason is not None)
        self._applyOkState()
        if changed:
            self.fieldListStateChanged.emit(reason is None)

    def _hostOkButtons(self):
        """The OK buttons of the dialog this widget sits in (not of dialogs it opens)."""
        host = self.window()
        if host is self:
            return []
        buttons = []
        for box in host.findChildren(QDialogButtonBox):
            ok = box.button(QDialogButtonBox.StandardButton.Ok)
            if ok is not None and ok.window() is host:
                buttons.append(ok)
        # A2-07: most boundary dialogs have a plain OK push button (self._ui.ok).
        for ok in host.findChildren(QPushButton, 'ok'):
            if ok.window() is host and ok not in buttons:
                buttons.append(ok)
        return buttons

    def _applyOkState(self):
        """Hold the host OK disabled while the field list cannot be read; restore it after."""
        if self._fieldListError is not None:
            for ok in self._hostOkButtons():
                if ok.isEnabled() and ok not in self._okButtonsDisabled:
                    ok.setEnabled(False)
                    self._okButtonsDisabled.append(ok)
        else:
            for ok in self._okButtonsDisabled:
                try:
                    ok.setEnabled(True)
                except RuntimeError:    # the host dialog is already gone
                    logger.debug('OK button deleted before the field list was read', exc_info=True)
            self._okButtonsDisabled = []

    def showEvent(self, event):
        # The host may add its button box after this widget is built.
        self._applyOkState()
        super().showEvent(event)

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
        # the rows' rule (an existing effective custom that is no saved BC stays as "Custom (local)")
        row = custom_fields.row_choices(self._model, self._bcid, field)
        for choice in row['offered']:
            if choice['kind'] == self.SAVED:
                combo.addItem(f'{choice["name"]} ({choice["patch_type"]})',
                              {'kind': self.SAVED, 'name': choice['name']})
            elif choice['kind'] == self.LOCAL:
                combo.addItem(self.tr('Custom (local)'), {k: v for k, v in choice.items()})
            else:
                combo.addItem(self.tr('Standard'), {'kind': self.STANDARD})

        combo.addItem(self.tr('New Custom…'), {'kind': self.NEW})
        combo.setCurrentIndex(row['selected'])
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
        dlg = NewCustomFieldDialog(field, self._model, self._solver_module, initial, self, bcid=self._bcid,
                                   initial_binding=prev_data.get('binding') if initial else None)
        # PF-6: no nested loop in the combo's own signal; the dialog dies unanswered with a host that closes.
        dlg.finished.connect(lambda result, f=field, d=dlg: self._newCustomFinished(f, d, result))
        dlg.open()

    def _newCustomFinished(self, field, dlg, result):
        combo = self._combos[field]
        self._guard = True
        if not result:          # Cancelled: revert to the previous selection.
            combo.setCurrentIndex(self._prev.get(field, 0))
        elif dlg.saved_name:    # Now a reusable saved Field BC: rebuild and select it.
            self._populateCombo(field, combo)
            self._guard = True
            combo.setCurrentIndex(next((i for i in range(combo.count())
                                        if (combo.itemData(i) or {}).get('name') == dlg.saved_name), 0))
        else:                   # Local-only custom: replace/insert the LOCAL item and select it.
            self._setLocal(field, dlg.text, dlg.binding)
        self._guard = False
        self._prev[field] = combo.currentIndex()
        self._refreshNote(field); dlg.deleteLater()  # noqa: E702

    def _setLocal(self, field, text, binding=None):
        combo = self._combos[field]
        self._guard = True
        # Drop any existing LOCAL item.
        for i in range(combo.count()):
            if (combo.itemData(i) or {}).get('kind') == self.LOCAL:
                combo.removeItem(i)
                break
        # Insert just before "New Custom…" (the last item).
        insert_at = combo.count() - 1
        local = {'kind': self.LOCAL, 'dictionary': text}
        if binding:
            local['binding'] = binding
        combo.insertItem(insert_at, self.tr('Custom (local)'), local)
        combo.setCurrentIndex(insert_at)
        self._guard = False

    def _refreshNote(self, field):
        data = self._combos[field].currentData() or {}
        custom = data.get('kind') in (self.SAVED, self.LOCAL)
        self._notes[field].setText(self.tr('↳ overrides this type') if custom else '')

    def save(self):
        if self._model is None:
            return
        custom_fields.save_choices(self._model, self._bcid,
                                   {field: combo.currentData() or {} for field, combo in self._combos.items()})

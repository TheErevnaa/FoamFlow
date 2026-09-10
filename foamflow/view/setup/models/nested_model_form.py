# -*- coding: utf-8 -*-
"""Recursive, registry-driven model-picker + coefficient form.

This is the central abstraction for GUI-native Euler multiphase authoring
(interfacial drag/lift/heat model trees, population-balance coalescence/breakup
stacks, phase-change sub-models). It replaces the flat MultiphaseCoefficientForm
for models whose coefficients include nested sub-model choices.

Spec shape (all keys optional)::

    {
        'coefficients': {name: default_str, ...},          # QLineEdit per coeff
        'submodels': {                                     # one nested picker per role
            role: {
                'allowed': [model_name, ...],
                'default': model_name,
                'models':  {model_name: <nested spec>, ...},
            },
            ...
        },
        'stacks': {                                        # add/remove list of models
            role: {
                'allowed': [model_name, ...],
                'models':  {model_name: <nested spec>, ...},
            },
            ...
        },
    }

`getValues()` returns a nested dict; each chosen sub-model dict carries its
selected model name under the ``'_model'`` key, and stacks return a list of such
dicts. `load(values)` restores that structure.
"""

from PySide6.QtWidgets import (QWidget, QFormLayout, QVBoxLayout, QHBoxLayout,
                               QLineEdit, QComboBox, QLabel, QGroupBox,
                               QPushButton)


class NestedModelForm(QWidget):
    MODEL_KEY = '_model'

    def __init__(self, spec=None, values=None, parent=None, *, object_name='nestedModel'):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._layout = QFormLayout(self)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._spec = {}
        self._coeffEdits = {}
        self._submodels = {}   # role -> (combo, {model_name: child NestedModelForm})
        self._stacks = {}      # role -> _ModelStack
        if spec is not None:
            self.setSpec(spec, values)

    # ------------------------------------------------------------------ build
    def setSpec(self, spec, values=None):
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._spec = spec or {}
        self._coeffEdits = {}
        self._submodels = {}
        self._stacks = {}
        values = values or {}

        for name, default in (self._spec.get('coefficients') or {}).items():
            edit = QLineEdit(str(values.get(name, default)))
            edit.setObjectName(f'{self.objectName()}_{name}')
            self._coeffEdits[name] = edit
            self._layout.addRow(name, edit)

        for role, info in (self._spec.get('submodels') or {}).items():
            self._buildSubmodel(role, info, values.get(role))

        for role, info in (self._spec.get('stacks') or {}).items():
            stack = _ModelStack(
                role, info, values.get(role),
                object_name=f'{self.objectName()}_{role}Stack')
            self._stacks[role] = stack
            self._layout.addRow(stack)

        if not (self._coeffEdits or self._submodels or self._stacks):
            lbl = QLabel(self.tr('No adjustable coefficients for this model.'))
            lbl.setStyleSheet('font-style: italic;')
            self._layout.addRow(lbl)

    def _buildSubmodel(self, role, info, value):
        allowed = list(info.get('allowed') or [])
        models = info.get('models') or {}
        combo = QComboBox()
        combo.setObjectName(f'{self.objectName()}_{role}Combo')
        for m in allowed:
            combo.addItem(m, m)

        container = QGroupBox()
        vbox = QVBoxLayout(container)
        vbox.setContentsMargins(0, 0, 0, 0)
        children = {}
        for m in allowed:
            child = NestedModelForm(
                models.get(m, {}),
                object_name=f'{self.objectName()}_{role}_{m}')
            child.setVisible(False)
            vbox.addWidget(child)
            children[m] = child

        def _swap(_i=0, combo=combo, children=children):
            sel = combo.currentData()
            for m, ch in children.items():
                ch.setVisible(m == sel)

        combo.currentIndexChanged.connect(_swap)
        self._layout.addRow(role, combo)
        self._layout.addRow('', container)
        self._submodels[role] = (combo, children)

        selected = None
        if isinstance(value, dict):
            selected = value.get(self.MODEL_KEY)
        selected = selected or info.get('default') or (allowed[0] if allowed else None)
        idx = combo.findData(selected)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        _swap()
        if isinstance(value, dict) and selected in children:
            children[selected].load(value)

    # ------------------------------------------------------------------ io
    def getValues(self):
        out = {name: edit.text() for name, edit in self._coeffEdits.items()}
        for role, (combo, children) in self._submodels.items():
            sel = combo.currentData()
            sub = children[sel].getValues() if sel in children else {}
            sub[self.MODEL_KEY] = sel
            out[role] = sub
        for role, stack in self._stacks.items():
            out[role] = stack.getValues()
        return out

    def load(self, values):
        self.setSpec(self._spec, values or {})


class _ModelStack(QGroupBox):
    """An add/remove list of NestedModelForms sharing one `allowed` model set
    (e.g. population-balance coalescence/breakup model lists)."""

    def __init__(self, role, info, values=None, parent=None, *, object_name='modelStack'):
        super().__init__(role, parent)
        self.setObjectName(object_name)
        self._info = info or {}
        self._rows = []   # list of (combo, NestedModelForm-container)
        self._nextRowId = 0
        outer = QVBoxLayout(self)
        self._rowsBox = QVBoxLayout()
        outer.addLayout(self._rowsBox)
        btnRow = QHBoxLayout()
        addBtn = QPushButton(self.tr('Add'))
        addBtn.setObjectName(f'{object_name}_addButton')
        addBtn.clicked.connect(lambda: self._addRow())
        btnRow.addWidget(addBtn)
        btnRow.addStretch()
        outer.addLayout(btnRow)
        for entry in (values or []):
            self._addRow(entry)

    def _addRow(self, value=None):
        row_id = self._nextRowId
        self._nextRowId += 1
        row_name = f'{self.objectName()}_row{row_id}'
        allowed = list(self._info.get('allowed') or [])
        models = self._info.get('models') or {}
        rowWidget = QWidget()
        rowWidget.setObjectName(row_name)
        rl = QVBoxLayout(rowWidget)
        rl.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        combo = QComboBox()
        combo.setObjectName(f'{row_name}_modelCombo')
        for m in allowed:
            combo.addItem(m, m)
        removeBtn = QPushButton(self.tr('Remove'))
        removeBtn.setObjectName(f'{row_name}_removeButton')
        top.addWidget(combo)
        top.addWidget(removeBtn)
        rl.addLayout(top)

        form = NestedModelForm(
            models.get(allowed[0], {}) if allowed else {},
            object_name=f'{row_name}_form')
        rl.addWidget(form)

        def _swap(_i=0):
            form.setSpec(models.get(combo.currentData(), {}))

        combo.currentIndexChanged.connect(_swap)
        self._rowsBox.addWidget(rowWidget)
        entry = [combo, form, rowWidget]
        self._rows.append(entry)

        def _remove():
            self._rowsBox.removeWidget(rowWidget)
            rowWidget.deleteLater()
            if entry in self._rows:
                self._rows.remove(entry)
        removeBtn.clicked.connect(_remove)

        if isinstance(value, dict):
            sel = value.get(NestedModelForm.MODEL_KEY)
            idx = combo.findData(sel)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            form.setSpec(models.get(sel, {}), value)

    def getValues(self):
        result = []
        for combo, form, _w in self._rows:
            sub = form.getValues()
            sub[NestedModelForm.MODEL_KEY] = combo.currentData()
            result.append(sub)
        return result

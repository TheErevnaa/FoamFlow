# -*- coding: utf-8 -*-
"""Recursive, registry-driven model-picker + coefficient form.

This is the central abstraction for GUI-native Euler multiphase authoring
(interfacial drag/lift/heat model trees, phase-change sub-models). It replaces the flat MultiphaseCoefficientForm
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
    }

`getValues()` returns a nested dict; each chosen sub-model dict carries its
selected model name under the ``'_model'`` key. `load(values)` restores that
structure.
"""

from PySide6.QtWidgets import (QWidget, QFormLayout, QVBoxLayout,
                               QLineEdit, QComboBox, QLabel, QGroupBox)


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
        values = values or {}

        for name, default in (self._spec.get('coefficients') or {}).items():
            edit = QLineEdit(str(values.get(name, default)))
            edit.setObjectName(f'{self.objectName()}_{name}')
            self._coeffEdits[name] = edit
            self._layout.addRow(name, edit)

        for role, info in (self._spec.get('submodels') or {}).items():
            self._buildSubmodel(role, info, values.get(role))

        if not (self._coeffEdits or self._submodels):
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
        return out

    def load(self, values):
        self.setSpec(self._spec, values or {})

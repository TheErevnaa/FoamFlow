#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Grouped parameter form for one v13 catalog patch-field type (R2-fix5 GBC).

The Custom BC editor used to give a bare template for a catalog type. This form
shows what v13 reads for the chosen type in two groups:

  * "Required entries"  - the keys the v13 constructor must find (always written);
  * "Optional entries"  - keys it reads with a default (written only when ticked).

``text()`` composes the dictionary through ``bc_catalog.build_text`` so the result
holds exactly the keys v13 reads for the type and no others. With nothing edited it
equals ``bc_catalog.example_text(name)`` (the previous behaviour of Insert Template).
"""
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QGroupBox, QLabel, QLineEdit,
                               QVBoxLayout, QWidget)

from foamflow.commands.boundary import custom_types
from foamflow.openfoam.v13 import bc_catalog
from foamflow.view.theming import status_colors


class CatalogParameterForm(QWidget):
    def __init__(self, parent=None, *, object_name='catalogParameterForm'):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._name = ''; self._field = ''  # noqa: E702 FA-A79-18: the field the defaults are for
        self._required = {}   # key -> QLineEdit
        self._optional = {}   # key -> (QCheckBox, QLineEdit)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._requiredBox = QGroupBox(self.tr('Required entries'), self)
        self._requiredBox.setObjectName(f'{object_name}_required')
        self._requiredForm = QFormLayout(self._requiredBox)
        self._optionalBox = QGroupBox(self.tr('Optional entries (written only when ticked)'), self)
        self._optionalBox.setObjectName(f'{object_name}_optional')
        self._optionalForm = QFormLayout(self._optionalBox)
        self._source = QLabel('', self)
        self._source.setObjectName(f'{object_name}_source')
        self._source.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        self._source.setWordWrap(True)
        lay.addWidget(self._requiredBox)
        lay.addWidget(self._optionalBox)
        lay.addWidget(self._source)
        self.setType('')

    # ---- model ---------------------------------------------------------
    def setType(self, name, field=None):
        self._name = name or ''
        self._field = field  # FA-A25-1: templates follow the field type
        self._clear(self._requiredForm)
        self._clear(self._optionalForm)
        self._required.clear()
        self._optional.clear()
        required = bc_catalog.parameters_for_field(self._name, self._field) if self._name else {}
        optional = bc_catalog.optional_parameters_for_field(self._name, self._field) if self._name else {}
        for key, default in required.items():
            edit = QLineEdit(_ranked(key, str(default), getattr(self, '_field', '')), self)  # FA-RL2-17
            edit.setObjectName(f'{self.objectName()}_req_{key}')
            self._required[key] = edit
            self._requiredForm.addRow(key, edit)
        for key, default in optional.items():
            tick = QCheckBox(self)
            tick.setObjectName(f'{self.objectName()}_tick_{key}')
            edit = QLineEdit(_ranked(key, str(default), getattr(self, '_field', '')), self)  # FA-RL2-17
            edit.setObjectName(f'{self.objectName()}_opt_{key}')
            edit.setEnabled(False)
            tick.toggled.connect(edit.setEnabled)
            row = QWidget(self)
            from PySide6.QtWidgets import QHBoxLayout
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(tick)
            h.addWidget(edit, 1)
            self._optional[key] = (tick, edit)
            self._optionalForm.addRow(key, row)
        for a, b in (bc_catalog.either_or_pairs(self._name) if self._name else []):
            # FA-A25-1: v13 refuses both keys; the ticked one replaces the other.
            for opt, req in ((a, b), (b, a)):
                if opt in self._optional and req in self._required:
                    self._optional[opt][0].toggled.connect(
                        lambda on, e=self._required[req]: e.setEnabled(not on))
        self._requiredBox.setVisible(bool(required))
        self._optionalBox.setVisible(bool(optional))
        src = bc_catalog.source_of(self._name) if self._name else ''
        self._source.setText(self.tr('OpenFOAM v13 source: %1').replace('%1', src) if src else '')
        self._source.setVisible(bool(src))

    @staticmethod
    def _clear(form):
        while form.rowCount():
            form.removeRow(0)

    def typeName(self):
        return self._name

    def requiredKeys(self):
        return list(self._required)

    def optionalKeys(self):
        return list(self._optional)

    def setOptionalChecked(self, key, checked=True):
        self._optional[key][0].setChecked(checked)

    def setValue(self, key, value):
        if key in self._required:
            self._required[key].setText(str(value))
        elif key in self._optional:
            self._optional[key][1].setText(str(value))

    def text(self):
        values = {k: e.text().strip() for k, e in self._required.items()}
        chosen = []
        for k, (tick, edit) in self._optional.items():
            if tick.isChecked():
                chosen.append(k)
                values[k] = edit.text().strip()
        return custom_types.template_text(self._name, values, chosen, getattr(self, '_field', None))

    def setField(self, field):
        """FA-A79-18: the field the defaults are written for (U gets vector defaults)."""
        self.setType(self._name, field or '')


_FIELD_VALUED_KEYS = custom_types.FIELD_VALUED_KEYS
_VECTOR_FIELDS = custom_types.VECTOR_FIELDS


def _ranked(key, default, field):
    """FA-RL2-17: one catalog template serves fields of every rank; on a vector field a
    field-valued key's scalar zero becomes a vector zero (v13 reads `value` as a
    vectorField, src/OpenFOAM/fields/Fields/Field/Field.C:217). Scalar-only keys such
    as valueFraction are left alone. The rule: boundary.custom_types (ranked_default)."""
    return custom_types.ranked_default(key, default, field)

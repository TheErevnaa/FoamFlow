#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fluent-style "Field Category ▸ Field" picker widget.

Used by graphic_dialog, iso_surface_dialog, and report dialogs
(xpaths ``*/fieldCategory`` + ``*/fieldCodeName``).

Usage:
    sel = FieldSelectorWidget(self)
    layout.addRow(self.tr('Field'), sel)

    # load
    sel.setValue(db.getValue(xp + '/fieldCategory'),
                 db.getValue(xp + '/fieldCodeName'))

    # save
    writer.append(xp + '/fieldCategory', sel.category(), self.tr('Field Category'))
    writer.append(xp + '/fieldCodeName',  sel.codeName(),  self.tr('Field'))

    # react to changes
    sel.fieldChanged.connect(lambda cat, code: ...)
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget, QHBoxLayout, QComboBox

# ---------------------------------------------------------------------------
# Static field catalogue  (category → [(codeName, displayText)])
# "Phases" and "User Defined" are populated at runtime — see populate*()
# ---------------------------------------------------------------------------
FIELD_CATALOG: dict[str, list[tuple[str, str]]] = {
    'Pressure': [
        ('p', 'Static Pressure'),
        ('p_rgh', 'p_rgh'),
        ('totalPressure', 'Total Pressure'),
    ],
    'Velocity': [
        ('U', 'Velocity'),
        ('mag(U)', 'Velocity Magnitude'),
        ('vorticity', 'Vorticity'),
        ('machNumber', 'Mach Number'),
    ],
    'Temperature': [
        ('T', 'Static Temperature'),
        ('wallHeatFlux', 'Wall Heat Flux'),
        ('heatTransferCoefficient', 'Heat Transfer Coefficient'),
    ],
    'Turbulence': [
        ('k', 'Turb. Kinetic Energy'),
        ('epsilon', 'Dissipation Rate'),
        ('omega', 'Specific Dissipation'),
        ('nut', 'Turbulent Viscosity'),
        ('wallYPlus', 'Wall Y+'),
        ('wallShearStress', 'Wall Shear Stress'),
    ],
    'Phases': [],        # populated from RegionDB at runtime when multiphase on
    'User Defined': [],  # populated from UserDefinedScalarsDB at runtime
}

# Categories that have vector fields (for vector_only mode)
_VECTOR_CATEGORIES = {'Velocity'}


class FieldSelectorWidget(QWidget):
    """Two linked combo boxes: Field Category → Field.

    Parameters
    ----------
    vector_only : bool
        When True only the ``Velocity`` category is shown (used for the
        vector glyph field selector in graphic dialogs).
    """

    #: Emitted when either combo changes: (category: str, codeName: str)
    fieldChanged = Signal(str, str)

    def __init__(self, parent=None, vector_only: bool = False):
        super().__init__(parent)
        self._vector_only = vector_only

        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)

        self._category = QComboBox(self)
        self._category.setObjectName('category')
        self._field = QComboBox(self)
        self._field.setObjectName('field')
        h.addWidget(self._category, 1)
        h.addWidget(self._field, 2)

        for cat in FIELD_CATALOG:
            if vector_only and cat not in _VECTOR_CATEGORIES:
                continue
            self._category.addItem(cat)

        self._category.currentTextChanged.connect(self._populateFields)
        self._field.currentIndexChanged.connect(
            lambda: self.fieldChanged.emit(self.category(), self.codeName() or '')
        )
        self._populateFields(self._category.currentText())

    # ------------------------------------------------------------------
    # Runtime catalogue population
    # ------------------------------------------------------------------

    def populatePhases(self, phase_names: list[str]):
        """Replace the Phases catalogue entries with *phase_names*.

        Call this when the multiphase model is toggled on.
        """
        FIELD_CATALOG['Phases'] = [(f'alpha.{p}', f'Volume Fraction ({p})')
                                    for p in phase_names]
        if self._category.currentText() == 'Phases':
            self._populateFields('Phases')

    def populateUserDefined(self, scalar_names: list[str]):
        """Replace the User Defined catalogue entries with *scalar_names*.

        Call this when UDS scalars change.
        """
        FIELD_CATALOG['User Defined'] = [(n, n) for n in scalar_names]
        if self._category.currentText() == 'User Defined':
            self._populateFields('User Defined')

    # ------------------------------------------------------------------
    # CoreDB round-trip API
    # ------------------------------------------------------------------

    def category(self) -> str:
        return self._category.currentText()

    def codeName(self) -> str | None:
        return self._field.currentData()

    def setValue(self, category: str, code_name: str):
        """Set both combos from CoreDB values."""
        idx = self._category.findText(category)
        if idx >= 0:
            self._category.setCurrentIndex(idx)
        self._field.setCurrentIndex(max(0, self._field.findData(code_name)))

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _populateFields(self, category: str):
        self._field.blockSignals(True)
        self._field.clear()
        for code, text in FIELD_CATALOG.get(category, []):
            self._field.addItem(text, code)
        self._field.blockSignals(False)
        self.fieldChanged.emit(self.category(), self.codeName() or '')

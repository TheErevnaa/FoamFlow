#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D9 GAP-V03-2: the "Adsorbing Wall" group of the wall page.

One transfer coefficient c per specie (0 = not adsorbed) and the property that
drives the transfer, v13 adsorptionMassFraction
(adsorptionMassFractionFvPatchScalarField.H:27-60). Offered only on a
single-phase multicomponent region. The saving rule is the boundary commands'
(foamflow.commands.boundary.adsorption, group ``adsorption`` of
``boundary.fields``); the field writer is
foamflow.openfoam.boundary_conditions.adsorption.
"""
from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QLineEdit

from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.boundary_conditions import adsorption
from foamflow.commands.boundary import _bsteps, adsorption as _rules

_PROPERTY_LABELS = {
    'massFraction': 'Mass Fraction',
    'moleFraction': 'Mole Fraction',
    'molarConcentration': 'Molar Concentration',
    'partialPressure': 'Partial Pressure',
}


class AdsorptionWidget(QGroupBox):
    def __init__(self, bcid, parent=None):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)
        self._on = adsorption.offered(bcid)
        self._edits = {}
        self._names = {}
        self.setObjectName('adsorptionGroup')
        self.setTitle(self.tr('Adsorbing Wall'))
        self.setCheckable(True)
        self.setChecked(False)
        if not self._on:
            return
        self.setToolTip(self.tr(
            'The wall adsorbs species: each specie leaves through the wall at c x the property '
            'next to the wall. c = 0: the specie is not adsorbed. U and T on this wall follow the '
            'transferred mass (specieTransferVelocity, specieTransferTemperature).'))
        form = QFormLayout(self)
        self._property = QComboBox(self)
        self._property.setObjectName('adsorptionProperty')
        for value in adsorption.PROPERTIES:
            self._property.addItem(self.tr(_PROPERTY_LABELS[value]), value)
        form.addRow(self.tr('Driving Property'), self._property)
        mixture = RegionDB.getMaterial(BoundaryDB.getBoundaryRegion(bcid))
        for mid, name in MaterialDB.getSpecies(mixture).items():
            edit = QLineEdit('0', self)
            edit.setObjectName(f'adsorptionC_{mid}')
            self._edits[str(mid)] = edit
            self._names[str(mid)] = name
            form.addRow(self.tr('c ({0})').format(name), edit)

    def on(self):
        return self._on

    def load(self, db):
        if not self._on:
            return
        self.setChecked(db.exists(self._xpath + adsorption.ELEMENT))
        self._property.setCurrentIndex(max(0, self._property.findData(adsorption.property_of(db, self._xpath))))
        for mid, edit in self._edits.items():
            edit.setText(adsorption.coefficient(db, self._xpath, mid))

    def _coefficients(self):
        return _rules.coefficients({mid: edit.text() for mid, edit in self._edits.items()}, self._names,
                                   self.tr('Adsorption coefficient c of {0}'))

    def validate(self):
        """Raises ValueError like the other wall-page validators."""
        if not self._on or not self.isChecked():
            return
        values = self._coefficients()
        if any(float(c) < 0 for c in values.values()):
            raise ValueError(self.tr('An adsorption coefficient c cannot be negative.'))

    def save(self, db):
        if not self._on:
            return
        on = self.isChecked()
        _bsteps.apply_to_db(db, _rules.steps(db, self._xpath, on, self._property.currentData(),
                                             self._coefficients() if on else {}))


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: v13 runs a negative c (no bound), so the widget no longer refuses it (was "An
# adsorption coefficient c cannot be negative."); the wall operation answers it with a warning,
# which the wall dialog shows after the save. A non-number is still refused here, as before.
_validate_before_v13 = AdsorptionWidget.validate


def _validate_v13(self):
    """Raises ValueError (a coefficient that is no number) like the other wall-page validators."""
    if not self._on or not self.isChecked():
        return
    self._coefficients()


_validate_v13.__wrapped__ = _validate_before_v13
AdsorptionWidget.validate = _validate_v13

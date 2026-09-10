#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox

from foamflow.coredb import coredb


class InletPressureWidget(QGroupBox):
    """Pressure treatment at a flux-prescribed inlet.

    The exact analogue of the wall dialog's Wall Pressure group. The default
    follows the field — `p` extrapolates (zeroGradient) while `p_rgh` takes the
    flux-consistent correction — and that is what most of the corpus does
    (p: zeroGradient 53 of 89 inlets, p_rgh: fixedFluxPressure 41 of 43). The
    minority is a genuine per-case choice: cyclone, Goldschmidt and
    verticalChannel state fixedFluxPressure for p, while cavitatingBullet and
    nozzleFlow2D state zeroGradient for p_rgh, and nothing else in the setup
    distinguishes them. Leaving this on Default preserves existing behaviour.
    """

    def __init__(self, xpath, relativeXPath):
        super().__init__()

        self._xpath = xpath
        self._relative = relativeXPath

        self.setTitle(self.tr('Inlet Pressure'))
        self.setObjectName('inletPressureGroup')
        layout = QFormLayout(self)

        self._treatment = QComboBox()
        self._treatment.setObjectName('pressureTreatment')
        self._treatment.addItem(self.tr('Default for this field'), 'fieldDefault')
        self._treatment.addItem(
            self.tr('Flux-consistent (fixedFluxPressure)'), 'fluxConsistent')
        self._treatment.addItem(self.tr('Zero gradient'), 'zeroGradient')
        # Non-reflecting inflow: the acoustic wave leaves through the boundary
        # rather than reflecting off it. A closed one-dimensional flame tube
        # needs it at the inlet as well as the outlet.
        self._treatment.addItem(
            self.tr('Non-reflecting (waveTransmissive)'), 'waveTransmissive')
        self._treatment.setToolTip(self.tr(
            'Default extrapolates p and applies the flux-consistent correction '
            'to p_rgh. Flux-consistent sets the inlet pressure gradient from the '
            'prescribed flux; zero gradient extrapolates it from the interior. '
            'The two differ by the body-force term, so they coincide only where '
            'no body force acts on the boundary.'))
        layout.addRow(self.tr('Pressure Treatment'), self._treatment)

        self._load()

    def _path(self):
        return self._xpath + self._relative + '/pressureTreatment'

    def _load(self):
        db = coredb.CoreDB()
        value = db.getValue(self._path()) if db.exists(self._path()) else ''
        index = self._treatment.findData(value or 'fieldDefault')
        self._treatment.setCurrentIndex(max(index, 0))

    def appendToWriter(self, db):
        """Write the choice. `db` is an open CoreDB transaction."""
        value = self._treatment.currentData() or 'fieldDefault'
        if not db.exists(self._path()):
            # Created carrying its value: addElementFromString validates, and an
            # empty element fails the enumeration facet, rolling the transaction
            # back — the same trap the wall control hit.
            db.addElementFromString(
                self._xpath + self._relative,
                f'<pressureTreatment xmlns="https://foamflow.org">'
                f'{value}</pressureTreatment>')
            return True
        db.setValue(self._path(), value)
        return True

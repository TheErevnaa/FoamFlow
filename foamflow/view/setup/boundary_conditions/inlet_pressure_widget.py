#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox, QCheckBox, QHBoxLayout, QLineEdit, QWidget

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

        # FF-1119l (owner 2026-12-16): gamma (Cp/Cv) of the waveTransmissive inlet. Automatic
        # (default) writes Cp/Cv of the gas and shows it read-only; clear, the typed value is written.
        self._gammaRow = QWidget()
        _gl = QHBoxLayout(self._gammaRow)
        _gl.setContentsMargins(0, 0, 0, 0)
        self._gamma = QLineEdit()
        self._gamma.setObjectName('waveGamma')
        self._gamma.setToolTip(self.tr(
            'Ratio of specific heats gamma (Cp/Cv) of the non-reflecting condition, used for the wave '
            'speed sqrt(gamma/psi). Must be greater than 1.'))
        self._gammaAuto = QCheckBox(self.tr('Automatic'))
        self._gammaAuto.setObjectName('waveGammaAutomatic')
        self._gammaAuto.setToolTip(self.tr('Ticked: gamma is Cp/Cv of the gas. Clear: the typed value is written.'))
        _gl.addWidget(self._gamma, 1)
        _gl.addWidget(self._gammaAuto)
        layout.addRow(self.tr('Ratio of specific heats gamma'), self._gammaRow)
        self._typedGamma = ''

        self._load()
        self._gateWaveTransmissive()
        self._gammaAuto.toggled.connect(self._syncGamma)
        self._treatment.currentIndexChanged.connect(self._syncGamma)
        self._syncGamma()

    def _gateWaveTransmissive(self):
        """FF-P006 b9-2 F1: grey out waveTransmissive where v13 aborts on it.

        The reason is the item's tooltip. A stored waveTransmissive the case
        cannot run falls back to the field default, so OK clears it; p.py
        refuses it independently.
        """
        from PySide6.QtCore import Qt
        from foamflow.openfoam.v13.bc_admissibility import waveTransmissiveBlocker

        why = waveTransmissiveBlocker()
        idx = self._treatment.findData('waveTransmissive')
        if not why or idx < 0:
            return
        if self._treatment.currentIndex() == idx:
            self._treatment.setCurrentIndex(0)
        # FA-A05-9: an unavailable choice is hidden, not greyed out
        self._treatment.removeItem(idx)

    def _path(self):
        return self._xpath + self._relative + '/pressureTreatment'

    def _load(self):
        db = coredb.CoreDB()
        value = db.getValue(self._path()) if db.exists(self._path()) else ''
        index = self._treatment.findData(value or 'fieldDefault')
        self._treatment.setCurrentIndex(max(index, 0))
        from foamflow.openfoam.v13 import wave_gamma
        automatic, typed = wave_gamma.stored(db, self._xpath + self._relative)
        self._typedGamma = typed
        self._gammaAuto.setChecked(automatic)
        self._gamma.setText(typed)

    def _syncGamma(self, *_):
        """FF-1119l: the gamma row only with waveTransmissive; Automatic shows Cp/Cv read-only."""
        from foamflow.openfoam.v13 import wave_gamma
        wave = self._treatment.currentData() == 'waveTransmissive'
        self.layout().setRowVisible(self._gammaRow, wave)
        automatic = self._gammaAuto.isChecked()
        if automatic:
            if not self._gamma.isReadOnly():
                self._typedGamma = self._gamma.text()
            self._gamma.setReadOnly(True)
            self._gamma.setText(wave_gamma.derived_text(self._xpath, inlet=True))
        else:
            if self._gamma.isReadOnly():
                self._gamma.setText(self._typedGamma)
            self._gamma.setReadOnly(False)

    def gammaValues(self) -> dict:
        """The gamma fields of group inlet_pressure (the typed text kept while Automatic is ticked)."""
        automatic = self._gammaAuto.isChecked()
        return {'wave_gamma_automatic': automatic,
                'wave_gamma': self._typedGamma if automatic else self._gamma.text()}

    def values(self) -> dict:
        """The group inlet_pressure values of the widget."""
        return {'pressure_treatment': self._treatment.currentData() or 'fieldDefault', **self.gammaValues()}

    def appendToWriter(self, db):
        """Write the choice. `db` is an open CoreDB transaction.

        The rules of group inlet_pressure (commands/boundary/inlet_groups.py):
        a missing leaf is created carrying its value (addElementFromString
        validates, and an empty element fails the enumeration facet, rolling
        the transaction back -- the same trap the wall control hit), else set.
        """
        from foamflow.commands.boundary import _bsteps
        _bsteps.apply_to_db(db, self.steps(db))
        return True

    def steps(self, db):
        """The steps of the choice (group inlet_pressure)."""
        from foamflow.commands.boundary import inlet_groups as _inlet
        g = self.gammaValues()
        return _inlet.pressure_steps(db, self._xpath, self._relative, self._treatment.currentData(),
                                     g['wave_gamma_automatic'], g['wave_gamma'])

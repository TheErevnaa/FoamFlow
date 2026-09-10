#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit

from foamflow.coredb import coredb


class PatchVelocitySeedWidget(QGroupBox):
    """The velocity a flux- or pressure-driven patch starts from.

    Conditions like pressureInletOutletVelocity and flowRateInletVelocity derive
    the patch velocity every step, but they still carry a stated starting value.
    It is not cosmetic: it is what the initial flux is built from, and on a stiff
    steady or LTS case an inlet that starts at zero while its mass flow is
    imposed spikes the first pressure solve.

    Blank means "use the region's initial velocity", which is what the GUI has
    always written and what most of the corpus states ($internalField, 73 of 115
    pressureInletOutletVelocity patches). The rest state something else — 42 pin
    it to zero (DTCHull's atmosphere, waterChannel's) and a few give the real
    inflow (verticalChannelLTS's 0 14.68 0) — and no derivation tells them apart.
    """

    def __init__(self, xpath, relativeXPath, title=None):
        super().__init__()

        self._xpath = xpath
        self._relative = relativeXPath

        self.setTitle(title or self.tr('Initial Patch Velocity'))
        self.setObjectName('patchVelocitySeedGroup')
        layout = QFormLayout(self)

        self._seed = QLineEdit()
        self._seed.setObjectName('velocitySeed')
        self._seed.setPlaceholderText(self.tr('region initial velocity'))
        self._seed.setToolTip(self.tr(
            'The velocity this patch starts from, as three components — for '
            'example "0 0 0". The condition recomputes the patch every step; '
            'this is only the starting value, but it is what the initial flux '
            'is built from. Leave blank to use the region initial velocity.'))
        layout.addRow(self.tr('Velocity (x y z) [m/s]'), self._seed)

        self._load()

    def _path(self):
        return self._xpath + self._relative + '/velocitySeed'

    def _load(self):
        db = coredb.CoreDB()
        self._seed.setText(
            (db.getValue(self._path()) or '') if db.exists(self._path()) else '')

    def appendToWriter(self, db):
        """Write the seed. `db` is an open CoreDB transaction."""
        text = self._seed.text().strip()
        if not db.exists(self._path()):
            if not text:
                return True          # Blank: leave the optional element absent.
            db.addElementFromString(
                self._xpath + self._relative,
                f'<velocitySeed xmlns="https://foamflow.org">{text}</velocitySeed>')
            return True
        db.setValue(self._path(), text)
        return True

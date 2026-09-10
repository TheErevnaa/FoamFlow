#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox

from foamflow.coredb import coredb
from foamflow.coredb.region_db import RegionDB


logger = logging.getLogger(__name__)


class PotentialPatchTreatmentWidget(QGroupBox):
    """Per-patch boundary type for the velocity potential.

    potentialFoam does not read a boundary type for Phi from anywhere the user
    can see: createFields.H builds it from the PRESSURE field, fixedValue on
    every patch whose pressure patch fixesValue() and zeroGradient on the rest.
    A tutorial that ships its own 0/Phi can disagree with that, and ballValve
    does — its inlet is prghTotalPressure, which fixes a value, yet its Phi
    states zeroGradient there so the potential solve is driven by the outlets
    rather than pinned at the inlet.

    Every row therefore defaults to `Automatic`, which reproduces the inference
    exactly and writes nothing; a row only matters once someone changes it.
    """

    RELATIVE_XPATH = '/initialization/potentialFlow/patchTreatments'

    def __init__(self, rname):
        super().__init__(self.tr('Potential Boundary by Patch'))

        self._rname = rname
        self._combos = {}
        self.setObjectName('potentialPatchTreatments')

        self._layout = QFormLayout(self)
        self.setToolTip(self.tr(
            'Leave a patch on Automatic unless the case needs the potential '
            'boundary to differ from what the pressure field implies.'))

    def _patchNames(self):
        try:
            return [name for _, name, _
                    in coredb.CoreDB().getBoundaryConditions(self._rname)]
        except Exception:
            logger.debug('no boundary list for region %r', self._rname,
                         exc_info=True)
            return []

    def rebuild(self, rname):
        """Repopulate the rows for `rname`'s patches.

        The page exists before any mesh does, so the rows cannot be built in
        __init__.

        QFormLayout.removeRow DELETES the row's label and field — that is what
        keeps a stale combo out of findChild's reach, and it also means the
        widgets must not be touched again afterwards. Dropping the dictionary is
        the whole of the cleanup.
        """
        self._rname = rname
        while self._layout.rowCount():
            self._layout.removeRow(0)
        self._combos = {}

        for name in self._patchNames():
            combo = QComboBox()
            combo.setObjectName(f'potentialPatch_{name}')
            combo.addItem(self.tr('Automatic (from the pressure field)'), '')
            combo.addItem(self.tr('Fixed value'), 'fixedValue')
            combo.addItem(self.tr('Zero gradient'), 'zeroGradient')
            self._layout.addRow(name, combo)
            self._combos[name] = combo

    def load(self):
        db = coredb.CoreDB()
        base = RegionDB.getXPath(self._rname) + self.RELATIVE_XPATH
        for name, combo in self._combos.items():
            leaf = f'{base}/patch[name="{name}"]/treatment'
            value = (db.getValue(leaf) or '') if db.exists(leaf) else ''
            combo.setCurrentIndex(max(combo.findData(value), 0))

    def appendToWriter(self, writer, db):
        """Persist the choices. `db` is only read; `writer` does the writing."""
        base = RegionDB.getXPath(self._rname) + self.RELATIVE_XPATH
        if not db.exists(base):
            if all(not c.currentData() for c in self._combos.values()):
                return True          # every patch automatic: write nothing
            writer.addElement(
                RegionDB.getXPath(self._rname) + '/initialization/potentialFlow',
                '<patchTreatments xmlns="https://foamflow.org"/>',
                self.tr('Potential Boundary by Patch'))
        for name, combo in self._combos.items():
            value = combo.currentData() or ''
            leaf = f'{base}/patch[name="{name}"]/treatment'
            label = self.tr('Potential Boundary on {}').format(name)
            if db.exists(leaf):
                writer.append(leaf, value, label)
            elif value:
                writer.addElement(base, (
                    '<patch xmlns="https://foamflow.org">'
                    f'<name>{name}</name>'
                    f'<treatment>{value}</treatment>'
                    '</patch>'), label)
        return True

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox

from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB


logger = logging.getLogger(__name__)


class PhaseTemperatureTreatmentWidget(QGroupBox):
    """Outlet temperature treatment, per phase.

    The patch-level Temperature switch applies to every phase at once, and the
    multiphaseEuler tutorials do not: bed and boilingBed extrapolate their
    stationary solid while clamping gas and liquid on the SAME outlet, and
    fluidisedBedLaminar extrapolates its particles while clamping the air. No
    property of the phase predicts which — LBend's `solids` and
    fluidisedBedLaminar's `particles` are both plain purePhaseModels yet take
    opposite treatments — so each phase says for itself.

    Blank leaves a phase on the patch-level treatment, which is what every
    existing project has.
    """

    RELATIVE_XPATH = '/pressureOutlet/phaseTemperatureTreatment'

    def __init__(self, rname, xpath):
        super().__init__(self.tr('Outlet Temperature by Phase'))

        self._rname = rname
        self._xpath = xpath
        self._combos = {}

        self._on = (ModelsDB.isMultiphaseModelOn()
                    and ModelsDB.isEnergyModelOn()
                    and bool(self._phaseMids()))
        self.setObjectName('phaseTemperatureTreatment')

        if self._on:
            layout = QFormLayout(self)
            for mid in self._phaseMids():
                combo = QComboBox()
                combo.setObjectName(f'phaseTemperature_{MaterialDB.getName(mid)}')
                combo.addItem(self.tr('Follow the patch setting'), '')
                combo.addItem(self.tr('Backflow value (inletOutlet)'), 'inletOutlet')
                combo.addItem(self.tr('Zero gradient'), 'zeroGradient')
                layout.addRow(MaterialDB.getName(mid), combo)
                self._combos[mid] = combo
            self.setToolTip(self.tr(
                'Each phase can take its own temperature treatment at this '
                'outlet. Leave a phase on the patch setting unless the case '
                'genuinely needs it to differ.'))

    def _phaseMids(self):
        try:
            mids = list(RegionDB.getSecondaryMaterials(self._rname))
        except Exception:
            return []
        try:
            primary = RegionDB.getMaterial(self._rname)
            if primary is not None and primary not in mids:
                mids.insert(0, primary)
        except Exception:
            # No primary material yet (a region mid-setup): the secondaries alone
            # are still a usable list, so show those rather than nothing.
            logger.debug('no primary material for region %r; listing secondaries only',
                         self._rname, exc_info=True)
        return mids

    def on(self):
        return self._on

    def load(self):
        if not self._on:
            return
        db = coredb.CoreDB()
        for mid, combo in self._combos.items():
            leaf = f'{self._xpath}{self.RELATIVE_XPATH}/phase[material="{mid}"]/treatment'
            value = (db.getValue(leaf) or '') if db.exists(leaf) else ''
            index = combo.findData(value)
            combo.setCurrentIndex(max(index, 0))

    def appendToWriter(self, db):
        """Write each phase's choice. `db` is an open CoreDB transaction."""
        if not self._on:
            return True
        base = self._xpath + self.RELATIVE_XPATH
        if not db.exists(base):
            if all(not c.currentData() for c in self._combos.values()):
                return True          # every phase on the patch setting: write nothing
            db.addElementFromString(
                self._xpath + '/pressureOutlet',
                '<phaseTemperatureTreatment xmlns="https://foamflow.org"/>')
        for mid, combo in self._combos.items():
            value = combo.currentData() or ''
            leaf = f'{base}/phase[material="{mid}"]/treatment'
            if db.exists(leaf):
                db.setValue(leaf, value)
            elif value:
                db.addElementFromString(base, (
                    '<phase xmlns="https://foamflow.org">'
                    f'<material>{mid}</material>'
                    f'<treatment>{value}</treatment>'
                    '</phase>'))
        return True

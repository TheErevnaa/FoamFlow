#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QVBoxLayout, QFormLayout, QComboBox, QDialogButtonBox

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.widgets.resizable_dialog import ResizableDialog


class OutflowDialog(ResizableDialog):
    """Extrapolating outlet: everything leaves the domain at zero gradient.

    The one thing that is not always zero-gradient is the VELOCITY. An outflow
    patch that can see reverse flow is usually written as `inletOutlet`, which
    clamps the patch to zero on inflow rather than extrapolating an inflow
    profile the outlet cannot support. Across the OpenFOAM 13 tutorials the
    split is real — 8 outflow patches take zeroGradient and 4 take inletOutlet
    (weirOverflow, turbineSiting, parshallFlume, waterChannel) — while the
    turbulence fields on the same patches are inletOutlet 10 out of 10 and so
    need no choice. Pressure, turbulence and phase fractions are unaffected.
    """

    RELATIVE_XPATH = '/outflow'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        self.setWindowTitle(self.tr('Outflow'))
        self.setMinimumSize(460, 150)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._velocityTreatment = QComboBox()
        self._velocityTreatment.setObjectName('velocityTreatment')
        self._velocityTreatment.addItem(
            self.tr('Extrapolated (zeroGradient)'), 'zeroGradient')
        self._velocityTreatment.addItem(
            self.tr('Clamped on reverse flow (inletOutlet)'), 'inletOutlet')
        self._velocityTreatment.setToolTip(self.tr(
            'Extrapolated copies the interior velocity onto the patch. Clamped '
            'does the same while flow leaves, but imposes zero velocity on any '
            'face where the flux reverses, so the outlet cannot draw an '
            'unphysical inflow profile back into the domain.'))
        form.addRow(self.tr('Velocity Treatment'), self._velocityTreatment)

        self._pressureTreatment = QComboBox()
        self._pressureTreatment.setObjectName('pressureTreatment')
        self._pressureTreatment.addItem(self.tr('Extrapolated (zeroGradient)'), 'fieldDefault')
        self._pressureTreatment.addItem(
            self.tr('Flux-consistent (fixedFluxPressure)'), 'fluxConsistent')
        self._pressureTreatment.setToolTip(self.tr(
            'Extrapolated copies the interior pressure onto the patch. '
            'Flux-consistent sets its gradient from the flux instead; the two '
            'differ by the body-force term, so they coincide only where no body '
            'force acts on the boundary.'))
        form.addRow(self.tr('Pressure Treatment'), self._pressureTreatment)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        db = coredb.CoreDB()
        xp = self._xpath + self.RELATIVE_XPATH + '/velocityTreatment'
        value = db.getValue(xp) if db.exists(xp) else 'zeroGradient'
        index = self._velocityTreatment.findData(value or 'zeroGradient')
        self._velocityTreatment.setCurrentIndex(max(index, 0))
        px = self._xpath + self.RELATIVE_XPATH + '/pressureTreatment'
        pvalue = db.getValue(px) if db.exists(px) else ''
        self._pressureTreatment.setCurrentIndex(
            max(self._pressureTreatment.findData(pvalue or 'fieldDefault'), 0))

    @qasync.asyncSlot()
    async def _accept(self):
        xp = self._xpath + self.RELATIVE_XPATH
        try:
            with coredb.CoreDB() as db:
                # minOccurs=0 subtree: seed it before writing, the same way the
                # other optional BC blocks are created on first use.
                if not db.exists(xp):
                    db.addElementFromString(
                        self._xpath,
                        '<outflow xmlns="https://foamflow.org">'
                        '<velocityTreatment>zeroGradient</velocityTreatment>'
                        '</outflow>')
                db.setValue(xp + '/velocityTreatment',
                            self._velocityTreatment.currentData(),
                            self.tr('Velocity Treatment'))
                px = xp + '/pressureTreatment'
                if not db.exists(px):
                    db.addElementFromString(
                        xp, '<pressureTreatment xmlns="https://foamflow.org">'
                            f'{self._pressureTreatment.currentData()}</pressureTreatment>')
                else:
                    db.setValue(px, self._pressureTreatment.currentData(),
                                self.tr('Pressure Treatment'))
            self.accept()
        except ValueException as e:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), dbErrorToMessage(e))

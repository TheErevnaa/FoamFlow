#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QVBoxLayout, QFormLayout, QComboBox, QDialogButtonBox

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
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
        self._buildMatchedFlowRate(form)  # GAP-V03-29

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
        self._loadMatchedFlowRate(db)
        px = self._xpath + self.RELATIVE_XPATH + '/pressureTreatment'
        pvalue = db.getValue(px) if db.exists(px) else ''
        self._storedPressureTreatment = pvalue  # zeroGradient and fieldDefault both write zeroGradient
        self._pressureTreatment.setCurrentIndex(
            max(self._pressureTreatment.findData(pvalue or 'fieldDefault'), 0))

    @qasync.asyncSlot()
    async def _accept(self):
        from foamflow.commands.boundary import _bsteps, outlets as _outlets
        try:
            steps = _outlets.outflow_steps(coredb.CoreDB(), self._xpath, self._velocityTreatment.currentData(),
                                           self._pressureTreatment.currentData(), self._matchedValues(),
                                           {'velocity_treatment': self.tr('Velocity Treatment'),
                                            'pressure_treatment': self.tr('Pressure Treatment')})
            _bsteps.apply_now(steps)
            self.accept()
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        except (ValueException, DocumentInvalid) as e:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), dbErrorToMessage(e))


# GAP-V03-29: matchedFlowRateOutletVelocity (OpenFOAM 13 src/finiteVolume/fields/fvPatchFields/
# derived/matchedFlowRateOutletVelocity/matchedFlowRateOutletVelocityFvPatchVectorField.C:42-60):
# the outflow velocity corrected to carry the flow rate of a chosen inlet patch of the region.
def _buildMatchedFlowRate(self, form):
    from PySide6.QtWidgets import QCheckBox
    from foamflow.coredb.general_db import GeneralDB
    self._velocityTreatment.addItem(
        self.tr('Match the flow rate of an inlet (matchedFlowRateOutletVelocity)'), 'matchedFlowRate')
    self._matchedInletPatch = QComboBox()
    self._matchedInletPatch.setObjectName('matchedInletPatch')
    rname = BoundaryDB.getBoundaryRegion(self._bcid)
    for bcid, name, _type in coredb.CoreDB().getBoundaryConditions(rname):
        if str(bcid) != str(self._bcid):
            self._matchedInletPatch.addItem(name, name)
    self._matchedMassFlow = QCheckBox(self.tr('Match the mass flow rate (else the volumetric)'))
    self._matchedMassFlow.setObjectName('matchedMassFlow')
    # mass matching reads rho (C:51, :182-206): a compressible case only
    _gateMatchedMassFlow(self)  # FF-0801: says why, and what enables it
    form.addRow(self.tr('Inlet Patch'), self._matchedInletPatch)
    form.addRow('', self._matchedMassFlow)
    self._matchedForm = form
    self._velocityTreatment.currentIndexChanged.connect(self._syncMatchedFlowRate)
    self._syncMatchedFlowRate()


def _syncMatchedFlowRate(self, *_):
    on = self._velocityTreatment.currentData() == 'matchedFlowRate'
    self._matchedForm.setRowVisible(self._matchedInletPatch, on)
    self._matchedForm.setRowVisible(self._matchedMassFlow, on)


def _matchedValues(self):
    if self._velocityTreatment.currentData() != 'matchedFlowRate':
        return None
    from foamflow.commands.boundary import outlets as _outlets
    inlet = self._matchedInletPatch.currentData()
    refused = _outlets.outflow_check({'velocity_treatment': 'matchedFlowRate', 'matched_inlet_patch': inlet},
                                     no_inlet=self.tr('Choose the inlet patch whose flow rate the outflow matches.'))
    if refused:
        raise ValueError(refused[2])
    return inlet, self._matchedMassFlow.isEnabled() and self._matchedMassFlow.isChecked()


def _loadMatchedFlowRate(self, db):
    xp = self._xpath + self.RELATIVE_XPATH
    if db.exists(xp + '/matchedInletPatch'):
        idx = self._matchedInletPatch.findData(db.getValue(xp + '/matchedInletPatch'))
        if idx >= 0:
            self._matchedInletPatch.setCurrentIndex(idx)
    if db.exists(xp + '/matchedMassFlow'):
        self._matchedMassFlow.setChecked(db.getValue(xp + '/matchedMassFlow') == 'true')
    self._syncMatchedFlowRate()


OutflowDialog._buildMatchedFlowRate = _buildMatchedFlowRate
OutflowDialog._syncMatchedFlowRate = _syncMatchedFlowRate
OutflowDialog._matchedValues = _matchedValues
OutflowDialog._loadMatchedFlowRate = _loadMatchedFlowRate


def _gateMatchedMassFlow(self):
    """FF-0801: mass flow matching is enabled on a compressible case only; greyed out, it says why."""
    from foamflow.coredb.general_db import GeneralDB
    compressible = GeneralDB.isCompressible()
    self._matchedMassFlow.setEnabled(compressible)
    self._matchedMassFlow.setToolTip('' if compressible else self.tr(
        'Mass flow matching reads the density rho (OpenFOAM-13 matchedFlowRateOutletVelocity), '
        'which an incompressible case does not have. Set Flow Type to Compressible '
        '(Setup > General) to match the mass flow rate.'))

#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, ContactAngleModel, InterfaceMode
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow.openfoam.solver import is_vof_multiphase


class Alpha(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, mid: str):
        super().__init__(region, time, processorNo, 'alpha.' + MaterialDB.getOpenfoamName(mid))

        self._mid = mid

        if mid != region.mid:  # This material is not primary material
            self._initialValue = self._getInitialFraction(mid)
        else:
            sumFractions = 0.0
            for s in region.secondaryMaterials:
                sumFractions += float(self._getInitialFraction(s))
            self._initialValue = 1.0 - sumFractions

    def build0(self):
        self._data = None

        if ModelsDB.isMultiphaseModelOn() and self._region.secondaryMaterials:
            self._data = {
                'dimensions': self.DIMENSIONS,
                'internalField': ('uniform', self._initialValue),
                'boundaryField': self._constructBoundaryField()
            }

        return self

    def _constructBoundaryField(self):
        field = {}

        _INLET_TYPES = (
            BoundaryType.VELOCITY_INLET.value, BoundaryType.FLOW_RATE_INLET.value,
            BoundaryType.PRESSURE_INLET.value,
        )
        _OUTLET_TYPES = (
            BoundaryType.PRESSURE_OUTLET.value, BoundaryType.FLOW_RATE_OUTLET.value,
            BoundaryType.VELOCITY_OUTLET.value, BoundaryType.OUTFLOW.value,
        )
        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            # Euler-Euler: a dispersed phase that never participates (a
            # fluidised-bed solid, not injected at any inlet) uses zeroGradient on
            # flow patches; a non-injected phase at THIS inlet also uses
            # zeroGradient; an injected phase keeps its configured fraction below.
            if self._mid != self._region.mid:
                from foamflow.openfoam.v13.euler_bc_policy import (
                    is_multiphase_euler, phase_enters_patch, phase_participates,
                    phase_role)
                if is_multiphase_euler():
                    # A GRANULAR phase extrapolates at an outflow: it is a
                    # settling solid, not a fluid that can be drawn back in.
                    # bed and boilingBed give alpha.gas/alpha.liquid inletOutlet
                    # at the outlet but alpha.solid zeroGradient. This is
                    # per-PHASE, which neither the patch backflow switch nor the
                    # per-field backflowVolumeFraction override can express.
                    _granular_outflow = (
                        type_ in _OUTLET_TYPES
                        and phase_role(self._region.rname, self._mid) == 'granular')
                    _skip = (_granular_outflow
                             or (type_ in _INLET_TYPES
                                 and not phase_enters_patch(self._region.rname, self._mid, bcid))
                             or (type_ in _OUTLET_TYPES
                                 and not phase_participates(self._region.rname, self._mid)))
                    if _skip:
                        field[name] = self._constructZeroGradient()
                        continue

            # Euler-Euler: the PRIMARY (continuous) phase at an inlet where its own
            # velocity uses interstitialInletVelocity (a prescribed SUPERFICIAL
            # inlet velocity) leaves the phase fraction free — zeroGradient — since
            # the superficial velocity already encodes it (fluidisedBed: alpha.air
            # inlet is zeroGradient). Inlets that pin the primary velocity
            # (fixedValue: bubbleColumn / steamInjection) keep fixedValue(1 - sum).
            elif self._mid == self._region.mid and type_ == BoundaryType.VELOCITY_INLET.value:
                from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
                from foamflow.base.boundary.velocity_inlet import VelocityProfile
                _ppath = xpath + '/velocityInlet/velocity/component/profile'
                if (is_multiphase_euler() and self._db.exists(_ppath)
                        and self._db.getValue(_ppath)
                        == VelocityProfile.INTERSTITIAL_INLET_VELOCITY.value):
                    field[name] = self._constructZeroGradient()
                    continue

            if self._mid != self._region.mid:  # This material is not primary material
                volumeFraction = self._getBoundaryFraction(bcid, self._mid)
            else:
                sumFractions = 0.0
                for s in self._region.secondaryMaterials:
                    fraction = self._getBoundaryFraction(bcid, s)
                    sumFractions += float(fraction)
                volumeFraction = 1.0 - sumFractions

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(volumeFraction)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValue(volumeFraction)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(volumeFraction)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletAlpha(xpath, volumeFraction)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(volumeFraction)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: None),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructVariableHeightFlowRate()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructVariableHeightFlowRate()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: None),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: None),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: None),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: None),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: None),
                BoundaryType.WALL.value:                (lambda: self._constructWallAlpha(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceAlpha(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructPressureOutletAlpha(self, xpath, inletValue):
        # Total-pressure INLET with a fixed inflow composition (fixedInletValues):
        # the phase fraction is prescribed at the boundary, not extrapolated from
        # the interior (pure inflow, no backflow), matching the tutorial inlet.
        if (self._db.exists(xpath + '/pressureOutlet/fixedInletValues')
                and self._db.getValue(xpath + '/pressureOutlet/fixedInletValues') == 'true'):
            return self._constructFixedValue(inletValue)
        # Per-field VOLUME-FRACTION treatment overrides the shared
        # calculatedBackflow (which also drives T and the species): 'false' =>
        # zeroGradient even when backflow is on for the others; 'true' => alpha
        # uses its backflow form even when the switch is clear; absent => legacy.
        # The analogue of backflowTurbulence for k/epsilon/omega, needed because
        # one switch cannot describe a patch whose tutorial mixes the forms.
        _bvf = (self._db.getValue(xpath + '/pressureOutlet/backflowVolumeFraction')
                if self._db.exists(xpath + '/pressureOutlet/backflowVolumeFraction') else '')
        _bvf = str(_bvf).strip()
        if _bvf == 'false':
            return self._constructZeroGradient()
        # A free-surface outlet that lets the interface height float:
        # variableHeightFlowRate clamps alpha into [lowerBound, upperBound] and
        # passes the flux, which is what DTCHullWave and planingHullW3 write on
        # a pressure outlet. The open-channel outlet has always produced it; a
        # pressure outlet had no way to ask for it.
        if _bvf == 'variableHeightFlowRate':
            return self._constructVariableHeightFlowRate()
        if (_bvf == 'true'
                or self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true'):
            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            if is_multiphase_euler():
                # Euler alpha outlet: seed `value` from the boundary fraction too
                # (not the internal field) so it matches the tutorial (I5).
                return self._constructInletOutlet(inletValue, value=inletValue)
            return self._constructInletOutlet(inletValue)
        else:
            return self._constructZeroGradient()

    def _constructVariableHeightFlowRate(self):
        return {
            'type': 'variableHeightFlowRate',
            'lowerBound': 0.0,
            'upperBound': 1.0,
            'value': self._initialValueByTime()
        }

    def _constructWallAlpha(self, xpath):
        # multiphase (>2 phases) has its own contact angle handling.
        # Euler-Euler with >2 phases uses the same v13 'alphaContactAngle' +
        # contactAngleProperties form (multiphaseEuler/damBreak4phase) — the
        # 2-phase 'contactAngle' type is invalid there.
        if is_vof_multiphase():
            return self._constructWallAlphaForMultiphase(xpath)
        try:
            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            from foamflow.coredb.region_db import RegionDB
            if is_multiphase_euler() and len(RegionDB.getSecondaryMaterials(self._region.rname)) >= 2:
                return self._constructWallAlphaForMultiphase(xpath)
        except LookupError:
            pass  # region has no secondary-materials element -> 2-phase handling

        contactAngleModel = self._db.getValue(xpath + '/wall/wallAdhesions/model')
        if contactAngleModel == ContactAngleModel.DISABLE.value:
            return self._constructZeroGradient()

        caXpath = f'{xpath}/wall/wallAdhesions/wallAdhesion[mid="{self._mid}"][mid="{self._region.mid}"]'

        return self._constructWallAlphaV13(xpath, caXpath, contactAngleModel)

    def _constructWallAlphaV13(self, xpath, caXpath, contactAngleModel):
        """v13 contactAngle: runtime-selectable model in a 'contactAngle' sub-dict.

        Foundation-13 contactAngleModel::New reads a sub-dictionary literally
        named 'contactAngle' (with a 'type' key), plus top-level 'limit'/'value'.
        Dynamic model keys are theta0/uTheta/thetaAdv/thetaRec.
        """
        if contactAngleModel == ContactAngleModel.CONSTANT.value:
            return {
                'type': 'contactAngle',
                'contactAngle': {
                    'type': 'constant',
                    'theta0': self._db.getValue(caXpath + '/contactAngle'),
                },
                'limit': self._db.getValue(xpath + '/wall/wallAdhesions/limit'),
                'value': self._initialValueByTime()
            }
        elif contactAngleModel == ContactAngleModel.DYNAMIC.value:
            return {
                'type': 'contactAngle',
                'contactAngle': {
                    'type': 'dynamic',
                    'theta0': self._db.getValue(caXpath + '/contactAngle'),
                    'uTheta': self._db.getValue(caXpath + '/characteristicVelocityScale'),
                    'thetaAdv': self._db.getValue(caXpath + '/advancingContactAngle'),
                    'thetaRec': self._db.getValue(caXpath + '/recedingContactAngle'),
                },
                'limit': self._db.getValue(xpath + '/wall/wallAdhesions/limit'),
                'value': self._initialValueByTime()
            }


    def _constructInterfaceAlpha(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return None
        else:
            return self._constructCyclicAMI()

    def _getInitialFraction(self, mid: str) -> str:
        xpath = RegionDB.getXPath(self._region.rname)
        fraction = self._db.getValue(
            f'{xpath}/initialization/initialValues/volumeFractions/volumeFraction[material="{mid}"]/fraction')

        return fraction

    def _getBoundaryFraction(self, bcid: int, mid: str) -> str:
        xpath = BoundaryDB.getXPath(bcid)
        fraction = self._db.getValue(f'{xpath}/volumeFractions/volumeFraction[material="{mid}"]/fraction')

        return fraction

    def _constructWallAlphaForMultiphase(self, xpath):
        contactAngleModel = ContactAngleModel(self._db.getValue(xpath + '/wall/wallAdhesions/model'))
        if contactAngleModel == ContactAngleModel.DISABLE:
            return self._constructZeroGradient()

        return self._constructWallAlphaMultiphaseV13(xpath, contactAngleModel)

    def _constructWallAlphaMultiphaseV13(self, xpath, contactAngleModel):
        """v13 multiphase alphaContactAngle.

        Foundation-13 uses type 'alphaContactAngle' with a 'contactAngleProperties'
        sub-dict keyed by the *other* phase name, each holding 'theta0' (degrees).
        There is no 'limit' key. Every phase field carries this BC listing all
        other phases (see damBreak4phase); pair xpaths are stored once per pair
        and the [mid=A][mid=B] predicate matches either storage order.
        """
        contactAngleProperties = {}

        allPhases = [self._region.mid] + list(self._region.secondaryMaterials)
        for other in allPhases:
            if other == self._mid:
                continue
            name = MaterialDB.getOpenfoamName(other)
            caXpath = (
                f'{xpath}/wall/wallAdhesions/wallAdhesion'
                f'[mid="{self._mid}"][mid="{other}"]'
            )
            theta0 = (self._db.getValue(caXpath + '/contactAngle')
                      if self._db.exists(caXpath) else '90')
            contactAngleProperties[name] = {
                'theta0': theta0,
            }

        return {
            'type': 'alphaContactAngle',
            'contactAngleProperties': contactAngleProperties,
            'value': self._initialValueByTime()
        }


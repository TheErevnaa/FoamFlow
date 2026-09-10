#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from foamflow.base.boundary.turbulence import KEpsilonSpecification, KOmegaSpecification
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, ShearCondition
from foamflow.coredb.boundary_db import InterfaceMode
from foamflow.coredb.turbulence_model_db import TurbulenceModel, SubgridKineticEnergySpecificationMethod
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


logger = logging.getLogger(__name__)


class K(BoundaryCondition):
    DIMENSIONS = '[0 2 -2 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'k')

        self._initialValue = region.initialK
        self._model = TurbulenceModelsDB.getRASModel()

    def build0(self):
        self._data = None

        if not self._region.isFluid():
            return self

        if (self._model in [TurbulenceModel.K_EPSILON, TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST]
                or TurbulenceModelsDB.isLESKEqnModel()):
            self._data = {
                'dimensions': self.DIMENSIONS,
                'internalField': ('uniform', self._initialValue),
                'boundaryField': self._constructBoundaryField()
            }

        return self

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)
            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletK(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructAtmBoundaryLayerInletK()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructInletOutletByModel(xpath)),
                # An OUTFLOW patch clamps its MIXTURE turbulence to the interior
                # value on reverse flow rather than extrapolating, but a
                # PER-PHASE (Euler) field still extrapolates. Measured over
                # every tutorial whose patch FoamFlow types as `outflow`:
                # single-phase k/epsilon/omega are inletOutlet 10/10, per-phase
                # (k.water, epsilon.water) are zeroGradient 2/2. The hardcoded
                # extrapolation was right for the second group and wrong for the
                # first. (U on the same patches is genuinely mixed --
                # zeroGradient 8 vs inletOutlet 4 -- so it keeps its own control.)
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient() if self._isPhaseQualified()
                                                         else self._constructInletOutlet(self._initialValue)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStreamK(xpath)),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructKqRWallFunction(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructKqRWallFunction(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceK(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructInletOutletByModel(self, xpath, hardInflow=False):
        # A per-phase multiphaseEuler field at a HARD-inflow patch (velocity /
        # flow-rate inlet, where the flux direction is imposed) takes the
        # explicit value as a plain fixedValue -- the v13 convention across
        # LBend, bubbleColumn(LES), aeratedStirredTankMRF, fluidisedBed and
        # hydrofoil. inletOutlet stays for the mixture field and for patches
        # whose flux may reverse (pressure inlet, far-field, open channel).
        # A hard-inflow patch takes the stated value as a plain fixedValue.
        #
        # This used to be narrowed to per-phase multiphaseEuler fields, on the
        # evidence of LBend / bubbleColumn / fluidisedBed. The convention is in
        # fact universal: across every OpenFOAM 13 tutorial that has a velocity
        # inlet, the turbulence field there is `fixedValue` 578 times and
        # `inletOutlet` ZERO times. It is also sound — a velocity inlet imposes
        # the flux direction, so the inletOutlet fallback it was guarding
        # against can never engage on such a patch.
        #
        # Open-channel and supersonic inlets are hard inflows for the same
        # reason and were missed: an open-channel inlet writes
        # variableHeightFlowRateInletVelocity (the flux is imposed) and a
        # supersonic inflow has every characteristic entering the domain, so
        # nothing can leave either. The tutorials agree — over the corpus those
        # two patch kinds carry `fixedValue` 6/6 (weirOverflow, parshallFlume,
        # prism) and `inletOutlet` never; diffuserIntake states an intensity
        # instead, which is a different spec choice, not a reversing flux.
        # subsonicInlet is deliberately NOT in this set: it can carry an
        # outgoing characteristic, and no tutorial pins it either way.
        _phaseFixed = hardInflow
        if self._model == TurbulenceModel.K_EPSILON:
            spec = self._db.getValue(xpath + '/turbulence/k-epsilon/specification')
            if spec == KEpsilonSpecification.EXTRAPOLATED.value:
                return self._constructZeroGradient()
            if spec == KEpsilonSpecification.K_AND_EPSILON.value:
                _kv = self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentKineticEnergy')
                return (self._constructFixedValue(_kv) if _phaseFixed
                        else self._constructInletOutlet(_kv))
            elif spec == KEpsilonSpecification.SPATIAL_DISTRIBUTION.value:
                return self._constructExternalMappedScalar()
            elif spec in (KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value,
                          KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value):
                return self._constructTurbulentIntensityInletOutletTKE(
                    float(self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentIntensity')) / 100.0)
        elif self._model == TurbulenceModel.K_OMEGA or self._model == TurbulenceModel.TRANSITION_SST:
            spec = self._db.getValue(xpath + '/turbulence/k-omega/specification')
            if spec == KOmegaSpecification.EXTRAPOLATED.value:
                return self._constructZeroGradient()
            if spec == KOmegaSpecification.K_AND_OMEGA.value:
                _kv = self._db.getValue(xpath + '/turbulence/k-omega/turbulentKineticEnergy')
                return (self._constructFixedValue(_kv) if _phaseFixed
                        else self._constructInletOutlet(_kv))
            elif spec == KOmegaSpecification.SPATIAL_DISTRIBUTION.value:
                return self._constructExternalMappedScalar()
            elif spec in (KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO.value,
                          KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE.value):
                return self._constructTurbulentIntensityInletOutletTKE(
                    float(self._db.getValue(xpath + '/turbulence/k-omega/turbulentIntensity')) / 100.0)
        elif TurbulenceModelsDB.isLESKEqnModel():
            spec = self._db.getValue(xpath + '/turbulence/les/specification')
            if spec == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_K.value:
                _kv = self._db.getValue(xpath + '/turbulence/les/subgridKineticEnergy')
                return (self._constructFixedValue(_kv) if _phaseFixed
                        else self._constructInletOutlet(_kv))
            elif spec == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_INTENSITY.value:
                return self._constructTurbulentIntensityInletOutletTKE(
                    float(self._db.getValue(xpath + '/turbulence/les/subgridTurbulentIntensity')) / 100.0)
            elif spec == SubgridKineticEnergySpecificationMethod.MAPPED_INTERNAL_VALUE.value:
                # Recycling / developed LES inlet (pitzDailyLESDevelopedInlet): k
                # sampled from the internal field at the mapped patch.
                _lp = xpath + '/turbulence/les'
                return {
                    'type': 'mappedInternalValue',
                    'interpolationScheme': self._db.getValue(_lp + '/mappedInterpolationScheme'),
                    'value': ('uniform', self._db.getValue(_lp + '/subgridKineticEnergy')),
                }

    def _constructTurbulentIntensityInletOutletTKE(self, turbulentIntensity):
        # Foundation v13 uses the native turbulentIntensityKineticEnergyInlet
        # (there is no turbulentIntensityInletOutletTKE patch).
        res = {
            'type': 'turbulentIntensityKineticEnergyInlet',
            'intensity': turbulentIntensity,
            'value': self._initialValueByTime()
        }
        try:
            from foamflow.openfoam.v13.case_spec import CaseSpec
            from foamflow.openfoam.v13.adapters import get_adapter
            spec = CaseSpec.from_db()
            adapter = get_adapter(spec.physics_family)
            if adapter:
                object_name = self._header.get('object', 'k')
                overrides = adapter.turbulent_intensity_tke_bc_fields(spec, object_name)
                res.update(overrides)
        except Exception:
            logger.exception(
                'Failed to apply OpenFOAM v13 turbulent-intensity TKE boundary overrides; using default k BC.')
        return res

    def _constructAtmBoundaryLayerInletK(self):
        # Foundation v13 has only the stock atmBoundaryLayerInletK; the NextFOAM
        # Pasquill-stability variant does not exist in v13.
        return self._constructAtmBoundaryLayerInlet('atmBoundaryLayerInletK')
        # return {
        #     'type': 'atmBoundaryLayerInletK',
        #     'flowDir': self._db.getVector(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/flowDirection'),
        #     'zDir': self._db.getVector(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/groundNormalDirection'),
        #     'Uref': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/referenceFlowSpeed'),
        #     'Zref': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/referenceHeight'),
        #     'z0': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/surfaceRoughnessLength'),
        #     'd': self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/minimumZCoordinate')
        # }

    def _constructKqRWallFunction(self, xpath):
        # No wall model selected at all: k extrapolates. An explicit choice,
        # so it wins over the resolved-LES / transition-SST derivations below.
        if self._wallTurbulenceExtrapolated(xpath):
            return self._constructZeroGradient()
        # NCC remnant wall: no turbulence wall model, k extrapolates.
        if self._wallForcesZeroGradientTurbulence(xpath):
            return self._constructZeroGradient()
        # A frictionless (slip) wall carries no wall shear, so a log-law wall
        # function is meaningless there — k extrapolates (zeroGradient), matching
        # the tutorial convention for slip/free-stream side walls (e.g. T3A above/top).
        if (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
                and not self._slipWallKeepsWallFunction(xpath)):
            if self._slipWallMirrorsTurbulence(xpath):
                return self._constructSlip()
            return self._constructZeroGradient()
        # The transition SST model (kOmegaSSTLM) integrates through the viscous
        # sublayer to a resolved wall, so k is fixed to 0 at the wall (T3A plate),
        # not the high-Re kqRWallFunction. omega keeps its wall function.
        if self._model == TurbulenceModel.TRANSITION_SST:
            return self._constructFixedValue(0)
        # LES with a resolved-wall k-equation subgrid model (kEqn/dynamicKEqn)
        # resolves the near-wall SGS energy, so k is fixed at the wall
        # (pitzDailyLES upperWall/lowerWall = 0), not the high-Re kqRWallFunction.
        # The value is a structured field: 0 by default, or a small floor (e.g.
        # 1e-11, nozzleFlow2D walls) entered to avoid a hard zero.
        # ...but only for the single-phase field. v13's per-phase Euler LES
        # models (continuousGasKEqn/NicenoKEqn) are wall-MODELLED, and the
        # multiphaseEuler tutorials keep kqRWallFunction on k.<phase>
        # (bubbleColumnLES 0/k.air walls).
        if TurbulenceModelsDB.isLESKEqnModel() and not self._isPhaseQualified():
            _kpath = xpath + '/wall/turbulence/resolvedWallKineticEnergy'
            kval = self._db.getValue(_kpath) if self._db.exists(_kpath) else '0'
            return self._constructFixedValue(kval)
        wf = self._db.getValue(xpath + '/wall/turbulence/wallFunction') if self._db.exists(xpath + '/wall/turbulence/wallFunction') else 'auto'
        if wf in ('resolved', 'lowRe'):
            return {
                'type': 'kLowReWallFunction',
                'value': self._initialValueByTime()
            }

        data = {
            'type': 'kqRWallFunction',
            'value': self._initialValueByTime()
        }

        if self._db.exists(xpath + '/wall/turbulence/Cmu'):
            cmu = float(self._db.getValue(xpath + '/wall/turbulence/Cmu'))
            if cmu != 0.09:
                data['Cmu'] = cmu
        if self._db.exists(xpath + '/wall/turbulence/kappa'):
            kappa = float(self._db.getValue(xpath + '/wall/turbulence/kappa'))
            if kappa != 0.41:
                data['kappa'] = kappa
        if self._db.exists(xpath + '/wall/turbulence/E'):
            E = float(self._db.getValue(xpath + '/wall/turbulence/E'))
            if E != 9.8:
                data['E'] = E

        return data

    def _constructPressureOutletK(self, xpath):
        # Per-field turbulence backflow overrides the shared calculatedBackflow
        # (which also drives alpha/T): 'false' => zeroGradient even if backflow
        # is on for alpha/T; 'true' => backflow on; absent => legacy behaviour.
        bt = (self._db.getValue(xpath + '/pressureOutlet/backflowTurbulence')
              if self._db.exists(xpath + '/pressureOutlet/backflowTurbulence') else '')
        if bt == 'false':
            return self._constructZeroGradient()
        if bt == 'true':
            return self._constructInletOutletByModel(xpath)
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutletByModel(xpath)
        else:
            return self._constructZeroGradient()

    def _constructFreeStreamK(self, xpath):
        k = None
        if self._model == TurbulenceModel.K_EPSILON:
            spec = self._db.getValue(xpath + '/turbulence/k-epsilon/specification')
            if spec == KEpsilonSpecification.EXTRAPOLATED.value:
                return self._constructZeroGradient()
            if spec == KEpsilonSpecification.K_AND_EPSILON.value:
                k = float(self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentKineticEnergy'))
            elif spec in (KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value,
                          KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value):
                return self._constructTurbulentIntensityInletOutletTKE(
                    float(self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentIntensity')) / 100.0)
        elif self._model == TurbulenceModel.K_OMEGA or self._model == TurbulenceModel.TRANSITION_SST:
            spec = self._db.getValue(xpath + '/turbulence/k-omega/specification')
            if spec == KOmegaSpecification.EXTRAPOLATED.value:
                return self._constructZeroGradient()
            if spec == KOmegaSpecification.K_AND_OMEGA.value:
                k = float(self._db.getValue(xpath + '/turbulence/k-omega/turbulentKineticEnergy'))
            elif spec in (KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO.value,
                          KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE.value):
                return self._constructTurbulentIntensityInletOutletTKE(
                    float(self._db.getValue(xpath + '/turbulence/k-omega/turbulentIntensity')) / 100.0)
        elif TurbulenceModelsDB.isLESKEqnModel():
            spec = self._db.getValue(xpath + '/turbulence/les/specification')
            if spec == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_K.value:
                k = float(self._db.getValue(xpath + '/turbulence/les/subgridKineticEnergy'))
            elif spec == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_INTENSITY.value:
                return self._constructTurbulentIntensityInletOutletTKE(
                    float(self._db.getValue(xpath + '/turbulence/les/subgridTurbulentIntensity')) / 100.0)

        return self._constructFreeStream(k)

    def _constructInterfaceK(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructKqRWallFunction(xpath)
        else:
            return self._constructCyclicAMI()

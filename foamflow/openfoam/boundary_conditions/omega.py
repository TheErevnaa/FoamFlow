#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.boundary.turbulence import KOmegaSpecification
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode, ShearCondition
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Omega(BoundaryCondition):
    DIMENSIONS = '[0 0 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'omega')

        self._initialValue = region.initialOmega

    def build0(self):
        self._data = None

        if (TurbulenceModelsDB.getRASModel() in [TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST]
                and self._region.isFluid()):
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
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletOmega(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructAtmBoundaryLayerInletOmega()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                # A wave patch is an inlet-outlet for turbulence, exactly as in
                # k and epsilon. v13's libwaves provides waveVelocity, waveAlpha
                # and waveInletOutlet only -- there is no omega-specific wave
                # patch field to select -- so mirroring k/epsilon is both the
                # correct treatment and the only one v13 supports. Without this
                # row a wave patch on a k-omega case fell through to the
                # dispatcher default and never got its inlet-outlet omega.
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
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStreamOmega(xpath)),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructWallOmega(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructNEXTOmegaBlendedWallFunction(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceOmega(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructInletOutletByModel(self, xpath, hardInflow=False, atOutlet=False):
        # A per-phase multiphaseEuler field at a hard-inflow patch takes the
        # explicit value as plain fixedValue (hydrofoil 0/omega.gas inlet); see
        # the matching note in k.py.
        # A hard-inflow patch takes the stated value as a plain fixedValue.
        #
        # This used to be narrowed to per-phase multiphaseEuler fields, on the
        # evidence of LBend / bubbleColumn / fluidisedBed. The convention is in
        # fact universal: across every OpenFOAM 13 tutorial that has a velocity
        # inlet, the turbulence field there is `fixedValue` 578 times and
        # `inletOutlet` ZERO times. It is also sound — a velocity inlet imposes
        # the flux direction, so the inletOutlet fallback it was guarding
        # against can never engage on such a patch.
        _phaseFixed = hardInflow
        # kkLOmega (elipsekkLOmega tutorial) uses a plain fixedValue omega at
        # INLETS. Not at an outlet: the same tutorial writes `inletOutlet` there,
        # and applying the inlet form to every patch overrode the outlet's own
        # backflow treatment — an explicit user choice — with a hardcoded one.
        if TurbulenceModelsDB.getModelKey() == 'kkLOmega' and not atOutlet:
            return self._constructFixedValue(self._initialValue)
        spec = self._db.getValue(xpath + '/turbulence/k-omega/specification')
        if spec == KOmegaSpecification.EXTRAPOLATED.value:
            return self._constructZeroGradient()
        if spec == KOmegaSpecification.K_AND_OMEGA.value:
            _ov = self._db.getValue(xpath + '/turbulence/k-omega/specificDissipationRate')
            return (self._constructFixedValue(_ov) if _phaseFixed
                    else self._constructInletOutlet(_ov))
        elif spec == KOmegaSpecification.SPATIAL_DISTRIBUTION.value:
            return self._constructExternalMappedScalar()
        elif spec == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletTDR(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentViscosityRatio'))
        elif spec == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE.value:
            return self._constructTurbulentMixingLength(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentLengthScale'))

    def _constructAtmBoundaryLayerInletOmega(self):
        # Foundation v13 has only the stock atmBoundaryLayerInletOmega; the
        # NextFOAM Pasquill-stability variant does not exist in v13.
        return self._constructAtmBoundaryLayerInlet('atmBoundaryLayerInletOmega')

    def _constructNEXTOmegaBlendedWallFunction(self, xpath):
        # Foundation v13 omegaWallFunction has no 'blending' keyword (that is an
        # ESI/OpenFOAM.com option); it blends viscous/log internally.
        data = {
            'type': 'omegaWallFunction',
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

    def _constructAtmOmegaWallFunction(self, xpath):
        # Foundation-13 has no 'atmOmegaWallFunction' (ESI-only). Fall back to the
        # stock omegaWallFunction for atmospheric walls.
        return self._constructNEXTOmegaBlendedWallFunction(xpath)

    def _constructPressureOutletOmega(self, xpath):
        bt = (self._db.getValue(xpath + '/pressureOutlet/backflowTurbulence')
              if self._db.exists(xpath + '/pressureOutlet/backflowTurbulence') else '')
        if bt == 'false':
            return self._constructZeroGradient()
        if bt == 'true':
            return self._constructInletOutletByModel(xpath, atOutlet=True)
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutletByModel(xpath, atOutlet=True)
        else:
            return self._constructZeroGradient()

    def _constructFreeStreamOmega(self, xpath):
        spec = self._db.getValue(xpath + '/turbulence/k-omega/specification')
        if spec == KOmegaSpecification.K_AND_OMEGA.value:
            return self._constructFreeStream(
                float(self._db.getValue(xpath + '/turbulence/k-omega/specificDissipationRate')))
        elif spec == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletTDR(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentViscosityRatio'))
        elif spec == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE.value:
            return self._constructTurbulentMixingLength(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentLengthScale'))

    def _constructWallOmega(self, xpath):
        if self._wallTurbulenceExtrapolated(xpath):
            return self._constructZeroGradient()
        # kkLOmega integrates to the wall and uses zeroGradient omega there
        # (elipsekkLOmega tutorial), not the high-Re omegaWallFunction.
        if TurbulenceModelsDB.getModelKey() == 'kkLOmega':
            return self._constructZeroGradient()
        # A frictionless (slip) wall has no wall shear — omega extrapolates
        # (zeroGradient), not the log-law omegaWallFunction (e.g. T3A above/top).
        if self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value:
            if self._slipWallMirrorsTurbulence(xpath):
                return self._constructSlip()
            return self._constructZeroGradient()
        if self._isAtmosphericWall(xpath):
            return self._constructAtmOmegaWallFunction(xpath)
        elif (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.NO_SLIP.value
              and float(self._db.getValue(xpath + '/wall/velocity/wallRoughness/height')) > 0):
            return self._constructOmegaWallFunction(xpath)
        else:
            return self._constructNEXTOmegaBlendedWallFunction(xpath)

    def _constructInterfaceOmega(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructNEXTOmegaBlendedWallFunction(xpath)
        else:
            return self._constructCyclicAMI()

    def _constructOmegaWallFunction(self, xpath):
        # Foundation v13 omegaWallFunction has no 'blending' keyword (that is an
        # ESI/OpenFOAM.com option); it blends viscous/log internally.
        data = {
            'type': 'omegaWallFunction',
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

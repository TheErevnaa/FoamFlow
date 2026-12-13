#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode, WallMotion, ShearCondition
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, KEpsilonModel, NearWallTreatment, TurbulenceModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Nut(BoundaryCondition):
    DIMENSIONS = '[0 2 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'nut')

        self._initialValue = region.initialNut
        self._model = TurbulenceModelsDB.getModel()

    def build0(self):
        if self._model == TurbulenceModel.LAMINAR:
            return None

        if self._region.isFluid():
            self._data = {
                'dimensions': self.DIMENSIONS,
                'internalField': ('uniform', self._initialValue),
                'boundaryField': self._constructBoundaryField()
            }

        return self

    def _constructFreeStreamNut(self, xpath):
        # Spalart-Allmaras farfield (e.g. airFoil2D): nut is a freestream field
        # seeded from the SA modified turbulent viscosity (nut ~ nuTilda in the
        # freestream). Non-SA models keep the solver-calculated nut.
        if self._model == TurbulenceModel.SPALART_ALLMARAS:
            try:
                return self._constructFreeStream(
                    float(self._db.getValue(
                        xpath + '/turbulence/spalartAllmaras/modifiedTurbulentViscosity')))
            except LookupError:
                pass  # BC predates the SA nuTilda element -> calculated nut
        # FF-P006 F3: the free-stream dialog offers the k-epsilon/k-omega nut
        # choice; a prescribed nut was silently written `calculated`.
        return self._inletNut(xpath)

    def _constructVelocityInletNut(self, xpath):
        # A recycling / developed inlet (mappedInternalValue velocity profile)
        # extrapolates the eddy viscosity from the internal field
        # (pitzDailyLESDevelopedInlet nut = zeroGradient); a fixed-value inlet
        # keeps the solver-calculated nut placeholder.
        ppath = xpath + '/velocityInlet/velocity/component/profile'
        if self._db.exists(ppath) and self._db.getValue(ppath) == 'mappedInternalValue':
            return self._constructZeroGradient()
        return self._inletNut(xpath)

    def _nutPrescribed(self, xpath) -> bool:
        """True when this patch PRESCRIBES its eddy viscosity (nutBoundary fixedValue).

        The corpus splits: 23 inlet patches leave nut solver-calculated and 5
        pin it as a fixedValue from the internal field. A prescribed value is
        held for the whole run, so the two are not interchangeable and the
        choice has to come from the case.
        """
        for model in ('k-epsilon', 'k-omega'):
            leaf = f'{xpath}/turbulence/{model}/nutBoundary'
            try:
                if self._db.exists(leaf) and self._db.getValue(leaf) == 'fixedValue':
                    return True
            except (LookupError, ValueError, TypeError):
                continue
        return False

    def _inletNut(self, xpath):
        """`calculated` unless this patch PRESCRIBES its eddy viscosity."""
        if self._nutPrescribed(xpath):
            # The region's initial nut — NOT the raw
            # initialValues/turbulentViscosity leaf, which is the nut/nu
            # RATIO. Reading the ratio put a value 1/nu times too large on
            # the patch (oscillatingInlet pinned its inlet at 703 m^2/s
            # against an internal field of 7e-4).
            return self._constructFixedValue(self._initialValue)
        # GG-244: DTCHull / planingHull open-channel outlets write `nut zeroGradient`.
        if self._nutBoundaryIs(xpath, 'zeroGradient'):
            return self._constructZeroGradient()
        return self._constructCalculated()

    def _nutBoundaryIs(self, xpath, value) -> bool:
        for model in ('k-epsilon', 'k-omega'):
            leaf = f'{xpath}/turbulence/{model}/nutBoundary'
            try:
                if self._db.exists(leaf) and self._db.getValue(leaf) == value:
                    return True
            except (LookupError, ValueError, TypeError):
                continue
        return False

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructVelocityInletNut(xpath)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._inletNut(xpath)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._inletNut(xpath)), BoundaryType.PLENUM.value:      (lambda: self._inletNut(xpath)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructCalculated()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletNut(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._inletNut(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructCalculated()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructCalculated()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._inletNut(xpath)),
                BoundaryType.WAVE.value:                (lambda: self._inletNut(xpath)),  # PF-10: the Wave dialog's nut choice
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._inletNut(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStreamNut(xpath)),


                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructCalculated()),
                BoundaryType.WALL.value:                (lambda: self._constructWallNut(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructWallFunctionByModel(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceNut(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.NON_CONFORMAL_ERROR.value: (lambda: {'type': 'nonConformalError'}),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructWallFunctionByModel(self, xpath):
        # LES: match the OpenFOAM LES tutorials, which use zeroGradient for nut at
        # walls — the sub-grid viscosity is not wall-modelled. The RANS
        # nutUSpaldingWallFunction iterates on the wall-adjacent velocity and
        # SIGFPEs on marginal LES meshes (e.g. 2D smallPoolFire's kEqn::correctNut).
        if TurbulenceModelsDB.getModel() == TurbulenceModel.LES:
            # Default LES wall nut is zeroGradient (smallPoolFire-class
            # tutorials; resolved-wall kEqn::correctNut SIGFPE guard). BUT an
            # explicit per-wall wallFunction selection must win — the cyclone
            # LES tutorial uses nutkWallFunction on its walls.
            _wf = (self._db.getValue(xpath + '/wall/turbulence/wallFunction')
                   if xpath and self._db.exists(xpath + '/wall/turbulence/wallFunction')
                   else 'auto')
            if _wf in ('standard', 'nutk', 'wallFunction'):
                return self._constructNEXTNutkWallFunction(xpath)
            # FF-P006: 'logLaw' is built by the Spalding constructor, which
            # maps it to nutUWallFunction; routing it anywhere else wrote the
            # model default instead of the form the combo names.
            if _wf in ('spalding', 'logLaw'):
                return self._constructNEXTNutSpaldingWallFunction(xpath)
            # A per-phase Euler field is wall-modelled even under LES: v13's
            # continuousGasKEqn/NicenoKEqn pair with nutkWallFunction on
            # nut.<phase> (bubbleColumnLES 0/nut.air walls). Only the
            # single-phase resolved-wall case extrapolates.
            if self._isPhaseQualified():
                return self._constructNEXTNutkWallFunction(xpath)
            # FF-P006 b9-3 W3: an explicit "Low-Re / Resolved" wall was
            # written as the extrapolating default. nutLowReWallFunction sets
            # the wall nut to zero (nutLowReWallFunctionFvPatchScalarField.C
            # nut() returns 0), which is what a resolved wall means, and it does
            # not iterate, so the kEqn::correctNut SIGFPE guard is unaffected.
            if _wf in ('resolved', 'lowRe'):
                return {'type': 'nutLowReWallFunction',
                        'value': self._initialValueByTime()}
            return {'type': 'zeroGradient'}
        # An explicit per-wall wall-function choice wins for EVERY RANS model,
        # not just LES. v13 pairs omegaWallFunction with nutkWallFunction in the
        # k-omega tutorials (multicomponentFluid/verticalChannelLTS); forcing
        # Spalding there makes omegaWallFunction::calculate SIGFPE, and there was
        # no way to select nutk from the GUI for a k-omega wall.
        _explicit_wf = (self._db.getValue(xpath + '/wall/turbulence/wallFunction')
                        if xpath and self._db.exists(xpath + '/wall/turbulence/wallFunction')
                        else 'auto')
        if _explicit_wf in ('standard', 'nutk', 'wallFunction'):
            return self._constructNEXTNutkWallFunction(xpath)
        # FF-P006: 'logLaw' ("Log-law (nutUWallFunction)") was not in this
        # explicit list, so under k-epsilon it fell through to nutkWallFunction.
        if _explicit_wf in ('spalding', 'logLaw'):
            return self._constructNEXTNutSpaldingWallFunction(xpath)
        # kkLOmega (Walters-Cokljat low-Re transition) integrates to the wall and
        # uses the low-Re wall function for nut (elipsekkLOmega tutorial), not the
        # high-Re Spalding/nutk functions.
        if TurbulenceModelsDB.getModelKey() == 'kkLOmega':
            return {'type': 'nutLowReWallFunction', 'value': self._initialValueByTime()}
        if self._model == TurbulenceModel.K_EPSILON:
            # FF-0439: v13 realizableKE has no two-layer switch (realizableKE.C:162-166
            # reads A0, C2, sigmak, sigmaEps only) and no control sets the old
            # /k-epsilon/realizable/nearWallTreatment leaf, so a stored value no
            # longer picks the wall function: every k-epsilon variant writes
            # nutkWallFunction on an 'auto' wall. Spalding is the per-wall
            # 'spalding' choice of the Wall dialog (handled above).

            return self._constructNEXTNutkWallFunction(xpath)
        else:
            return self._constructNEXTNutSpaldingWallFunction(xpath)

    def _constructNEXTNutkWallFunction(self, xpath):
        wf = self._db.getValue(xpath + '/wall/turbulence/wallFunction') if self._db.exists(xpath + '/wall/turbulence/wallFunction') else 'auto'
        if wf in ('resolved', 'lowRe'):
            return {
                'type': 'nutLowReWallFunction',  # FF-0099: k casts to it
                'value': self._initialValueByTime()
            }

        data = {
            'type': 'nutkWallFunction',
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

    def _constructNEXTNutSpaldingWallFunction(self, xpath):
        wf = self._db.getValue(xpath + '/wall/turbulence/wallFunction') if self._db.exists(xpath + '/wall/turbulence/wallFunction') else 'auto'
        if wf in ('resolved', 'lowRe'):
            return {
                'type': 'nutLowReWallFunction',  # FF-0099: k casts to it
                'value': self._initialValueByTime()
            }

        data = {
            # Spalding blends across the buffer layer, so it is the safe default
            # at any y+. `logLaw` selects the plain log-law form the v13
            # tutorials mostly use; the two give different wall nu_t (and so a
            # different wall shear stress) wherever the first cell is not deep
            # in the log layer, which is why this is a choice and not a detail.
            'type': ('nutUWallFunction' if wf == 'logLaw'
                     else 'nutUSpaldingWallFunction'),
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

    def _constructRoughWallFunctionByModel(self, xpath):
        # An explicit per-wall wall-function choice wins here exactly as it does
        # on the smooth path. Without this the rough path branched on the
        # turbulence model alone, so a k-omega rough wall always got
        # nutURoughWallFunction and `nutk` was unselectable from the GUI —
        # DTCHull's hull ships nutkRoughWallFunction.
        _explicit_wf = (self._db.getValue(xpath + '/wall/turbulence/wallFunction')
                        if xpath and self._db.exists(xpath + '/wall/turbulence/wallFunction')
                        else 'auto')
        if _explicit_wf in ('standard', 'nutk', 'wallFunction'):
            return self._constructNutkRoughWallFunctionn(xpath)
        # FA-A05-3: Log-law + roughness = nutURoughWallFunction; resolved / low-Re = nutLowReWallFunction (no roughness in v13)
        if _explicit_wf in ('spalding', 'logLaw'):
            return self._constructNutURoughWallFunction(xpath)
        if _explicit_wf in ('resolved', 'lowRe'):
            return {'type': 'nutLowReWallFunction', 'value': self._initialValueByTime()}
        if self._model == TurbulenceModel.K_EPSILON:
            # FF-0439: as on the smooth path, the hidden realizable
            # /k-epsilon/realizable/nearWallTreatment leaf (no v13 keyword, no
            # control) no longer picks the rough wall function: every k-epsilon
            # variant writes nutkRoughWallFunction on an 'auto' wall; the
            # per-wall 'spalding' / 'logLaw' choice gives nutURoughWallFunction
            # (handled above).

            return self._constructNutkRoughWallFunctionn(xpath)
        else:
            return self._constructNutURoughWallFunction(xpath)

    def _constructNutkRoughWallFunctionn(self, xpath):
        return {
            'type': 'nutkRoughWallFunction',
            'Ks': ('uniform', self._db.getValue(xpath + '/wall/velocity/wallRoughness/height')),
            'Cs': ('uniform', self._db.getValue(xpath + '/wall/velocity/wallRoughness/constant')),
            'value': self._initialValueByTime()
        }

    def _constructNutURoughWallFunction(self, xpath):
        # FA-RF-002: Ks and Cs, read with no default
        # (nutURoughWallFunctionFvPatchScalarField.C:220-221); no roughnessFactor in v13.
        return {
            'type': 'nutURoughWallFunction',
            'Ks': ('uniform', self._db.getValue(xpath + '/wall/velocity/wallRoughness/height')),
            'Cs': ('uniform', self._db.getValue(xpath + '/wall/velocity/wallRoughness/constant')),
            'value': self._initialValueByTime()
        }

    def _constructAtmNutkWallFunction(self):
        # Foundation-13 has no 'atmNutkWallFunction' (ESI-only). The atmospheric
        # nut wall function in Foundation-13 is 'nutkAtmRoughWallFunction' (z0).
        return {
            'type': 'nutkAtmRoughWallFunction',
            'z0': ('uniform', self._db.getValue(BoundaryDB.ABL_INLET_CONDITIONS_XPATH + '/surfaceRoughnessLength')),
            'value': self._initialValueByTime()
        }

    def _constructPressureOutletNut(self, xpath):
        # Per-field nut treatment, the analogue of backflowTurbulence for k and
        # friends. Absent keeps the derived form, which is right for most of the
        # corpus (59 pressure-outlet patches write `calculated`, 11
        # `zeroGradient`); two write `inletOutlet` and could not say so.
        _bn = (self._db.getValue(xpath + '/pressureOutlet/backflowNut')
               if self._db.exists(xpath + '/pressureOutlet/backflowNut') else '')
        _bn = str(_bn).strip()
        if _bn == 'inletOutlet':
            return self._constructInletOutlet(self._initialValue)
        if _bn == 'zeroGradient':
            return self._constructZeroGradient()
        if _bn == 'calculated':
            return self._constructCalculated()
        # FF-P006 F3: an explicit backflowNut above wins; otherwise the nut
        # choice the dialog's turbulence widget offers is honoured -- but only
        # with backflow on, the one state in which the dialog shows and saves
        # that widget. The leaf sits at the boundary root, so a prescription
        # left by an unchecked backflow or an earlier inlet type would
        # otherwise pin nut on an outlet whose k/epsilon write zeroGradient
        # (b9-11 N3).
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            if self._nutPrescribed(xpath):
                return self._constructFixedValue(self._initialValue)
            return self._constructCalculated()
        else:
            return self._constructZeroGradient()

    def _constructWallNut(self, xpath):
        if self._wallTurbulenceExtrapolated(xpath):
            return self._constructZeroGradient()
        # NCC remnant wall: no wall model, nut is solver-calculated.
        if self._wallForcesZeroGradientTurbulence(xpath):
            return self._constructCalculated()
        # A granular (kineticTheory) phase derives its viscosity from kinetic
        # theory, not from an eddy-viscosity wall function: v13 writes
        # "calculated" on nut.<granular phase> walls while the continuous phase
        # keeps its wall function (LBend nut.solids vs nut.gas).
        if self._isGranularPhase():
            return self._constructCalculated()
        isRoughWall = float(self._db.getValue(xpath + '/wall/velocity/wallRoughness/height')) > 0
        wallMotion = WallMotion(self._db.getValue(xpath + '/wall/velocity/wallMotion/type'))
        if wallMotion == WallMotion.STATIONARY_WALL:
            if self._db.getBool(xpath + '/wall/velocity/wallMotion/stationaryWall/atmosphericWall'):
                return self._constructAtmNutkWallFunction()

        # A frictionless (slip) wall has no wall shear — nut is solver-calculated
        # there (matching the slip/free-stream convention, e.g. T3A above/top),
        # not a smooth/rough wall function. This holds whether the wall is
        # stationary or moves with the mesh (e.g. propeller nonCouple slip walls).
        # Exception: a porous-zone bounding wall keeps its wall function (opt-in).
        if (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
                and not self._slipWallKeepsWallFunction(xpath)):
            if self._slipWallMirrorsTurbulence(xpath):
                return self._constructSlip()
            return self._constructCalculated()

        if isRoughWall:
            return self._constructRoughWallFunctionByModel(xpath)
        else:
            return self._constructWallFunctionByModel(xpath)

    def _constructInterfaceNut(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructWallFunctionByModel(xpath)
        else:
            return self._constructCyclicAMI()

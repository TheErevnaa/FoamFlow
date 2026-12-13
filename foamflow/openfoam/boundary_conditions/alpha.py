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

        if RegionDB.isMultiphaseRegion(self._region.rname) and self._region.secondaryMaterials:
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
                if is_multiphase_euler(rname=self._region.rname):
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
                                 and _inletLeavesPhaseFree(self._region.rname, self._mid, bcid))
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
                if (is_multiphase_euler(rname=self._region.rname) and self._db.exists(_ppath)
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
                BoundaryType.ABL_INLET.value:           (lambda: self._refuseNotOffered(BoundaryType.ABL_INLET.value)),
                BoundaryType.WAVE.value:                (lambda: _waveInletOutletAlpha(self, xpath) or self._constructWaveAlpha()),  # D9 GAP-V03-58
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructVariableHeightFlowRate()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient() if open_channel_fraction(self._db, xpath) == 'zeroGradient' else self._constructVariableHeightFlowRate()),  # PF-28
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructInletOutlet(volumeFraction)),  # AB1.C2-FIX2 F1: inflow fraction (phi.<phase> on Euler)
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructZeroGradient()),


                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: None),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._refuseNotOffered(BoundaryType.SUPERSONIC_INFLOW.value)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: None),
                BoundaryType.WALL.value:                (lambda: self._constructWallAlpha(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceAlpha(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(volumeFraction)),  # noqa: F601 - FF-P034 supersedes the entry above (kept for the FF-0572 citation)
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructWaveAlpha(self):
        """GG-317: waveAlpha at a Wave inlet (v13 waveAlphaFvPatchScalarField.H:
        ``liquid`` defaults to true; the tutorials, DTCHullWave and wave, state
        only alpha.water). The field that setWaves fills is the liquid one; with
        a second phase field in the case it is the gas side, ``liquid false``."""
        res = {'type': 'waveAlpha', 'libs': ['"libwaves.so"']}
        if not self._isWaveLiquidPhase():
            res['liquid'] = 'false'
        return res

    def _isWaveLiquidPhase(self) -> bool:
        """True when this alpha is the wave liquid: setWavesAlpha names it (or
        the alpha.water default does). When that name matches no phase of the
        region every field counts as liquid, the plain v13 default."""
        from foamflow.openfoam.constant.wave_properties import _waveXPath, defaultSetWavesAlpha
        names = {'alpha.' + MaterialDB.getOpenfoamName(m)
                 for m in [self._region.mid, *self._region.secondaryMaterials]}
        wanted = defaultSetWavesAlpha(self._db, self._region.rname)
        xp = _waveXPath(self._region.rname, self._db) + '/setWavesAlpha'  # MRMP: the region's wave conditions, read from the writer's db
        if self._db.exists(xp) and (self._db.getValue(xp) or '').strip():
            wanted = self._db.getValue(xp).strip()
        return wanted not in names or wanted == 'alpha.' + MaterialDB.getOpenfoamName(self._mid)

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
            if is_multiphase_euler(rname=self._region.rname):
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
        if is_vof_multiphase(self._region.rname):
            return self._constructWallAlphaForMultiphase(xpath)
        try:
            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            from foamflow.coredb.region_db import RegionDB
            # Every multiphaseEuler case, 2-phase included: 'contactAngle' is in
            # libinterfaceProperties, which multiphaseEuler neither links nor
            # applies (only interfaceProperties::correctContactAngle reads it);
            # multiphaseEuler's correctContactAngle honours alphaContactAngle
            # only (FF-P006 b9-9).
            if is_multiphase_euler(rname=self._region.rname) and len(RegionDB.getSecondaryMaterials(self._region.rname)) >= 1:
                return self._constructWallAlphaForMultiphase(xpath)
        except LookupError:
            pass  # region has no secondary-materials element -> 2-phase handling

        contactAngleModel = self._db.getValue(xpath + '/wall/wallAdhesions/model')
        if contactAngleModel == ContactAngleModel.DISABLE.value:
            return self._constructZeroGradient()
        if contactAngleModel == ContactAngleModel.INTERFACE_COMPRESSION.value: return {'type': 'interfaceCompression'}  # GG-671: v13 interfaceCompressionFvPatchScalarField.C:79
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
        elif contactAngleModel == ContactAngleModel.GRAVITATIONAL.value:
            # gravitationalContactAngle.C:46-49: theta0, gTheta, thetaAdv, thetaRec, all essential
            return {
                'type': 'contactAngle',
                'contactAngle': {
                    'type': 'gravitational',
                    'theta0': self._db.getValue(caXpath + '/contactAngle'),
                    'gTheta': (self._db.getValue(caXpath + '/gravitationalTheta')
                               if self._db.exists(caXpath + '/gravitationalTheta') else '0.1'),
                    'thetaAdv': self._db.getValue(caXpath + '/advancingContactAngle'),
                    'thetaRec': self._db.getValue(caXpath + '/recedingContactAngle'),
                },
                'limit': self._db.getValue(xpath + '/wall/wallAdhesions/limit'),
                'value': self._initialValueByTime()
            }
        elif contactAngleModel == ContactAngleModel.TEMPERATURE_DEPENDENT.value:
            # temperatureDependentContactAngle.C:30-31: Function1 theta0 of T (field T by default)
            return {
                'type': 'contactAngle',
                'contactAngle': {
                    'type': 'temperatureDependent',
                    'theta0': (self._db.getValue(caXpath + '/temperatureTheta0')
                               if self._db.exists(caXpath + '/temperatureTheta0') else 'constant 90'),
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

        # One stored angle per pair must be written as a CONSISTENT pair: v13
        # alphaContactAngle requires alpha.A[B] == alpha.B[A].reversed()
        # (180 - theta0/thetaA/thetaR, same uTheta), else FatalError "contain
        # inconsistent properties" (damBreak4phase with 60/60, FF-P006 b9-9).
        # Convention (as for 2-phase VoF, where the angle sits on the secondary
        # phase's alpha): for a pair A before B in allPhases order, the entered
        # angle is measured through B, so alpha.B carries it as entered and
        # alpha.A carries the supplement.
        dynamic = contactAngleModel == ContactAngleModel.DYNAMIC
        allPhases = [self._region.mid] + list(self._region.secondaryMaterials)
        myIndex = allPhases.index(self._mid) if self._mid in allPhases else len(allPhases)
        for index, other in enumerate(allPhases):
            if other == self._mid:
                continue
            name = MaterialDB.getOpenfoamName(other)
            caXpath = (
                f'{xpath}/wall/wallAdhesions/wallAdhesion'
                f'[mid="{self._mid}"][mid="{other}"]'
            )
            stored = self._db.exists(caXpath)
            angles = {  # not named props: the bag censuses key on that name
                'theta0': self._db.getValue(caXpath + '/contactAngle') if stored else '90',
            }
            if dynamic and stored:
                angles['uTheta'] = self._db.getValue(caXpath + '/characteristicVelocityScale')
                angles['thetaA'] = self._db.getValue(caXpath + '/advancingContactAngle')
                angles['thetaR'] = self._db.getValue(caXpath + '/recedingContactAngle')
            if myIndex < index:   # this phase is A of the pair: write the supplement
                for key in ('theta0', 'thetaA', 'thetaR'):
                    if key in angles:
                        angles[key] = _supplement(angles[key])
            contactAngleProperties[name] = angles

        return {
            'type': 'alphaContactAngle',
            'contactAngleProperties': contactAngleProperties,
            'value': self._initialValueByTime()
        }


def _supplement(angle):
    """180 - angle, as written text; a non-numeric entry (an expression) is
    left for OpenFOAM to reject rather than guessed at."""
    try:
        value = 180.0 - float(angle)
    except (TypeError, ValueError):
        return angle
    return '%.15g' % value  # AUD-133: :g kept 6 significant digits


def _inletLeavesPhaseFree(rname, mid, bcid) -> bool:
    """True when an Euler phase not injected at this inlet is left free
    (zeroGradient) rather than pinned at its configured fraction/temperature.

    R2-fix C (LWB-061): a phase with inlet fraction 0 was always written
    zeroGradient. Across the v13 multiphaseEuler tutorials a zero-fraction
    inlet is `fixedValue uniform 0` in 13 entries (hydrofoil alpha.gas,
    wallBoilingIATE alpha.gas, titaniaSynthesisSurface alpha.particles, ...)
    with T fixedValue alongside; zeroGradient appears only for the granular
    bed solid of fluidisedBed/fluidisedBedLaminar. So only a granular phase
    is left free.
    """
    from foamflow.openfoam.v13.euler_bc_policy import phase_enters_patch, phase_role
    return (not phase_enters_patch(rname, mid, bcid)
            and phase_role(rname, mid) == 'granular')


# D9 GAP-V03-58: a Wave patch set to "values above / below the wave" writes each
# phase fraction as waveInletOutlet (waveInletOutletFvPatchField.H:27-50);
# otherwise the tutorials' waveAlpha stays.
def _waveInletOutletAlpha(bc, xpath):
    from foamflow.openfoam.boundary_conditions import wave_inlet_outlet
    return wave_inlet_outlet.phase_bc(bc._db, xpath, bc._mid)


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule for the contact angles: theta0, uTheta, thetaAdv, thetaRec and gTheta are read
# with no default (contactAngleModels constant :45, dynamic :45-48, gravitational :46-49,
# temperatureDependent :55); a pair added since starts blank (coredb/boundary_db.py), and the
# writer's 0.1 / constant 90 for an absent gTheta / theta0 Function1 are gone. A blank one reaching
# the case write is refused with the v13 line (the Save already refuses it, commands/boundary/
# wall.py check_contact_v13).
_constructWallAlphaV13_with_defaults = Alpha._constructWallAlphaV13


def _constructWallAlphaV13_checked(self, xpath, caXpath, contactAngleModel):
    from foamflow.commands.boundary.wall import CONTACT_LEAVES, CONTACT_REQUIRED
    model = getattr(contactAngleModel, 'value', contactAngleModel)
    for (m, field), (entry, ref) in CONTACT_REQUIRED.items():
        if m != model:
            continue
        path = caXpath + '/' + CONTACT_LEAVES[field]
        if not (str(self._db.getValue(path) or '').strip() if self._db.exists(path) else ''):
            raise ValueError(f'Wall patch "{self._db.getValue(xpath + "/name")}": the contact angle model\'s '
                             f'{entry} is blank and OpenFOAM 13 requires it with no default ({ref}). Enter it in '
                             f'the wall dialog.')
    return _constructWallAlphaV13_with_defaults(self, xpath, caXpath, contactAngleModel)


_constructWallAlphaV13_checked.__wrapped__ = _constructWallAlphaV13_with_defaults
Alpha._constructWallAlphaV13 = _constructWallAlphaV13_checked
_constructWallAlphaMultiphaseV13_with_defaults = Alpha._constructWallAlphaMultiphaseV13


def _constructWallAlphaMultiphaseV13_checked(self, xpath, contactAngleModel):
    """alphaContactAngle (alphaContactAngleFvPatchScalarField.C:118-122): theta0, and with the
    dynamic model uTheta, thetaA and thetaR, of every stored pair of this phase."""
    ref = ('src/multiphaseModels/multiphaseProperties/alphaContactAngle/'
           'alphaContactAngleFvPatchScalarField.C')
    dynamic = getattr(contactAngleModel, 'value', contactAngleModel) == ContactAngleModel.DYNAMIC.value
    leaves = (('contactAngle', 'theta0', 118),) + ((('characteristicVelocityScale', 'uTheta', 120),
                                                   ('advancingContactAngle', 'thetaA', 121),
                                                   ('recedingContactAngle', 'thetaR', 122)) if dynamic else ())
    for other in [self._region.mid] + list(self._region.secondaryMaterials):
        if other == self._mid:
            continue
        ca = f'{xpath}/wall/wallAdhesions/wallAdhesion[mid="{self._mid}"][mid="{other}"]'
        if not self._db.exists(ca):
            continue
        for leaf, entry, line in leaves:
            if not str(self._db.getValue(ca + '/' + leaf) or '').strip():
                raise ValueError(f'Wall patch "{self._db.getValue(xpath + "/name")}": the contact angle {entry} '
                                 f'with {MaterialDB.getOpenfoamName(other)} is blank and OpenFOAM 13 requires it '
                                 f'with no default ({ref}:{line}). Enter it in the wall dialog.')
    return _constructWallAlphaMultiphaseV13_with_defaults(self, xpath, contactAngleModel)


_constructWallAlphaMultiphaseV13_checked.__wrapped__ = _constructWallAlphaMultiphaseV13_with_defaults
Alpha._constructWallAlphaMultiphaseV13 = _constructWallAlphaMultiphaseV13_checked


# T8-S6 follow-up: alpha.<phase> is written in a multiphase case only, where the offer rule
# (services/setup_api/rules) withholds supersonicInflow (it states no phase fraction) and ablInlet
# (GG-646: no v13 multiphase ABL). A case that reaches the writer anyway is stopped with the same
# reason, never a silently missing patch entry.
MULTIPHASE_ABL_REFUSAL = (
    'ablInlet is not offered in a multiphase case: OpenFOAM 13 atmospheric boundary-layer inlets set velocity, '
    'k and epsilon only and no phase fraction (no v13 multiphase case uses one). Accepted when multiphase is '
    'off; use a velocity inlet, which states the phase fractions.')


def _refuseNotOffered(self, type_):
    from foamflow.services.setup_api.rules import SUPERSONIC_INFLOW_MULTIPHASE_REFUSAL
    supersonic = type_ == BoundaryType.SUPERSONIC_INFLOW.value
    why = SUPERSONIC_INFLOW_MULTIPHASE_REFUSAL if supersonic else MULTIPHASE_ABL_REFUSAL
    raise ValueError(why)


Alpha._refuseNotOffered = _refuseNotOffered

from foamflow.commands.boundary.outlets import open_channel_fraction  # noqa: E402 - PF-28 (end of file: no line moves)

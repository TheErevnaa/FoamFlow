#!/usr/bin/env python
# -*- coding: utf-8 -*-
from uuid import UUID
import logging

logger = logging.getLogger(__name__)


from foamflow_core.natural_name_uuid import uuidToNnstr

from foamflow.base.base import SpatialScalarList
from foamflow.base.boundary.flow_rate_port import FlowRateSpecification
from foamflow.base.boundary.temperature import TemperatureProfile, TemperatureTemporalDistributionSpecification
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, WallHeatTransferMode
from foamflow.coredb.boundary_db import InterfaceMode
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.project import Project
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class T(BoundaryCondition):
    DIMENSIONS = '[0 0 0 1 0 0 0]'

    def __init__(self, region, time, processorNo, fieldName='T'):
        super().__init__(region, time, processorNo, fieldName)

        self._initialValue = region.initialTemperature
        # Optional per-phase internal-field-only override (Euler-Euler): the phase
        # is initialised to a different internal temperature than its boundary /
        # outlet values (fluidisedBed air: internal 600 in the hot bed, but cold
        # 300 inflow at the inlet). None => internalField follows _initialValue.
        self._internalFieldValue = None

    def build0(self):
        internal = (self._internalFieldValue if self._internalFieldValue is not None
                    else self._initialValue)
        if not ModelsDB.isEnergyModelOn():
            # compressibleMultiphaseVoF is labelled isothermal in the GUI, but
            # Foundation v13 still advances its shared T field. A calculated
            # patch is a derived-field placeholder and cannot contribute to
            # the laplacian assembled by thermophysicalPredictor().
            solves_isothermal_t = False
            try:
                from foamflow.openfoam.solver import findSolver
                solves_isothermal_t = (
                    findSolver().solver_module == 'compressibleMultiphaseVoF')
            except Exception:
                pass
            boundary_field = {}
            for bcid, name, type_ in self._region.boundaries:
                if type_ == BoundaryType.EMPTY.value:
                    boundary_field[name] = {'type': 'empty'}
                elif type_ == BoundaryType.WEDGE.value:
                    boundary_field[name] = {'type': 'wedge'}
                elif type_ == BoundaryType.CYCLIC.value:
                    boundary_field[name] = {'type': 'cyclic'}
                elif type_ == BoundaryType.CYCLIC_ACMI.value:
                    boundary_field[name] = {'type': 'cyclicACMI'}
                elif type_ == BoundaryType.SYMMETRY.value:
                    # Constraint patches REQUIRE the matching patchField even
                    # for the inert energy-off T stub ("patch type symmetry
                    # and patchField type calculated" fatal — plateHole).
                    boundary_field[name] = {'type': 'symmetry'}
                elif type_ == BoundaryType.NON_CONFORMAL_CYCLIC.value:
                    boundary_field[name] = {'type': 'nonConformalCyclic'}
                elif type_ == BoundaryType.NON_CONFORMAL_ERROR.value:
                    boundary_field[name] = {'type': 'nonConformalError'}
                else:
                    if solves_isothermal_t:
                        boundary_field[name] = {'type': 'zeroGradient'}
                    else:
                        boundary_field[name] = {
                            'type': 'calculated',
                            'value': ('uniform', self._initialValue)
                        }
            self._data = {
                'dimensions': self.DIMENSIONS,
                'internalField': ('uniform', internal),
                'boundaryField': boundary_field
            }
            return self

        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', internal),
            'boundaryField': self._constructBoundaryField()
        }

        return self

    def _inletZeroGradientTemperature(self, phase_name) -> bool:
        """A phase whose T is zeroGradient at inlets (a non-thermally-injected
        carrier phase). Authored as a space-separated phase list on the eulerEuler
        node (eulerEuler/inletZeroGradientTPhases)."""
        if not phase_name:
            return False
        try:
            from foamflow.coredb.region_db import RegionDB
            xp = (RegionDB.getXPath(self._region.rname)
                  + '/phaseInteractions/interactionModels/eulerEuler/inletZeroGradientTPhases')
            if self._db.exists(xp):
                return phase_name in (self._db.getValue(xp) or '').split()
        except (LookupError, ValueError, TypeError):
            return False
        return False

    def _constructBoundaryField(self):
        field = {}
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.openfoam.solver import is_film_region_solver
        params = ModelsDB.getFilmParams()
        # The film-BC branch must apply ONLY to the actual film region. In a
        # COUPLED film case is_film_region_solver() is globally True, so without
        # excluding the primary/solid region the primary region (e.g. the solid
        # 'panel') would also take the film branch and default its wall T to
        # zeroGradient — silently killing the film<->solid thermal coupling.
        is_film_region = (
            (is_film_region_solver() and self._region.rname != params.get('primaryRegionName', '')) or
            (self._region.rname == params.get('filmRegionName', 'film') and ModelsDB.isFilmModelOn())
        )

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            if is_film_region and type_ not in (BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value, BoundaryType.CYCLIC.value, BoundaryType.WEDGE.value, BoundaryType.CYCLIC_ACMI.value):
                film_bc = ModelsDB.getFilmBoundary(bcid)
                t_type = film_bc.get('T', 'zeroGradient')
                if t_type == 'fixedValue':
                    field[name] = {
                        'type': 'fixedValue',
                        'value': ('uniform', float(film_bc.get('TValue', self._initialValue)))
                    }
                elif t_type == 'coupledTemperature':
                    field[name] = {
                        'type': 'coupledTemperature',
                        'Tnbr': 'T',
                        'value': ('uniform', self._initialValue)
                    }
                else:
                    field[name] = {'type': 'zeroGradient'}
                continue

            # Euler-Euler: a dispersed phase that does not participate at a flow
            # patch (a fluidised-bed solid) gets zeroGradient for T.<phase>,
            # skipping the single-phase fixedValue / total-temperature logic.
            _T_INLETS = (
                BoundaryType.VELOCITY_INLET.value, BoundaryType.FLOW_RATE_INLET.value,
                BoundaryType.PRESSURE_INLET.value)
            _T_OUTLETS = (
                BoundaryType.PRESSURE_OUTLET.value, BoundaryType.FLOW_RATE_OUTLET.value,
                BoundaryType.OUTFLOW.value)
            if type_ in _T_INLETS or type_ in _T_OUTLETS:
                from foamflow.openfoam.v13.euler_bc_policy import (
                    is_multiphase_euler, phase_name, phase_mid, phase_enters_patch,
                    phase_participates, phase_role)
                if is_multiphase_euler():
                    _ph = phase_name(self)
                    _mid = phase_mid(self._region.rname, _ph) if _ph is not None else None
                    if _mid is not None:
                        # A carrier phase that is not thermally injected at inlets
                        # (bubbleColumnEvaporating liquid: T.liquid zeroGradient at
                        # the gas sparger inlet, inletOutlet at the outlet) — authored
                        # per-phase on the eulerEuler node so it stays structural.
                        _carrier_inlet = (type_ in _T_INLETS
                                          and self._inletZeroGradientTemperature(_ph))
                        # A GRANULAR phase extrapolates at an outflow. It is a
                        # settling solid, not a fluid that can be drawn back in,
                        # and every tutorial that has one writes it that way:
                        # fluidisedBed and fluidisedBedLaminar give T.air
                        # inletOutlet but T.particles zeroGradient, bed and
                        # boilingBed the same for T.solid. This is per-PHASE, so
                        # neither the patch switch nor the per-field
                        # backflowTemperature override can express it.
                        _granular_outflow = (
                            type_ in _T_OUTLETS
                            and phase_role(self._region.rname, _mid) == 'granular')
                        _skip = (_carrier_inlet
                                 or _granular_outflow
                                 or (type_ in _T_INLETS
                                     and not phase_enters_patch(self._region.rname, _mid, bcid))
                                 or (type_ in _T_OUTLETS
                                     and not phase_participates(self._region.rname, _mid)))
                        # An EXPLICIT per-phase treatment outranks every rule
                        # above. The granular-outflow rule in particular is not
                        # universal: LBend's `solids` IS a kineticTheory phase
                        # and its tutorial still writes T.solids inletOutlet, so
                        # the phase has to be able to say so.
                        if self._phaseTemperatureTreatment(xpath):
                            _skip = False
                        if _skip:
                            field[name] = self._constructZeroGradient()
                            continue

            profile = self._db.getValue(xpath + '/temperature/profile')

            if type_ == BoundaryType.WALL.value:
                if WallHeatTransferMode(self._db.getValue(xpath + '/wall/heatTransfer/type')) == WallHeatTransferMode.TEMPERATURE_DISTRIBUTION:
                    df = Project.instance().fileDB().getDataFrame(uuidToNnstr(UUID(self._db.getValue(xpath + '/wall/heatTransfer/temperatureDistributionName'))))
                    field[name] = self._constructTimeVaryingMappedFixedValue(self._region.rname, name, 'T', df)
                else:
                    field[name] = self._constructWallT(xpath, float(self._db.getValue(xpath + '/temperature/constant')))
            elif type_ == BoundaryType.THERMO_COUPLED_WALL.value:
                field[name] = self._constructCompressibleTurbulentTemperatureCoupledMixed(xpath, type_)
            elif profile == TemperatureProfile.CONSTANT.value:
                constant = float(self._db.getValue(xpath + '/temperature/constant'))

                # Euler-Euler: a phase with an EXPLICIT per-phase initial value
                # (scalarFields T.<phase>, e.g. bubbleColumn T.water=350) uses it
                # for its constant inlet/outlet too — the single boundary
                # temperature cannot express per-phase values. Phases WITHOUT an
                # override keep the boundary temperature (fluidisedBed: hot 600
                # bed with cold 300 gas inflow — inlet must stay 300).
                from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler, phase_name
                if is_multiphase_euler():
                    _ph = phase_name(self)
                    if _ph is not None:
                        try:
                            from foamflow.coredb.initialization_db import InitializationDB
                            _ov = InitializationDB.getScalarFields(
                                self._region.rname, None).get(f'T.{_ph}')
                            if _ov is not None:
                                constant = float(_ov)
                        except Exception:
                            logger.debug('no per-phase T override; using region '
                                         'temperature', exc_info=True)

                field[name] = {
                    BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(constant)),
                    BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFlowRateInletT(xpath, constant)),
                    BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                    BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructInletOutletTotalTemperature(xpath, constant)),
                    BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletT(xpath, constant)),
                    BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(constant)),
                    BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                    BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(constant)),
                    BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(constant)),
                    BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructFixedValue(constant)),
                    BoundaryType.PLENUM.value:              (lambda: self._constructFixedValue(float(self._db.getValue(xpath + '/plenum/temperature')))),
                    BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                    BoundaryType.FREE_STREAM.value:         (lambda: self._constructInletOutlet(constant)),
                    BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructFarfieldRiemann(xpath + '/farFieldRiemann', self._db.getValue(xpath + '/farFieldRiemann/staticTemperature'))),
                    BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructSubsonicInlet(xpath + '/subsonicInlet')),
                    BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructSubsonicOutflow(xpath + '/subsonicOutflow')),
                    BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(float(self._db.getValue(xpath + '/supersonicInflow/staticTemperature')))),
                    BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructInletOutlet(float(self._db.getValue(xpath + '/supersonicFreestream/staticTemperature')))),
                    BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                    BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                    BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceT(xpath)),
                    BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                    BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                    BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                    BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                    BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                    BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                    BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
                }.get(type_, lambda: None)()
            elif profile == TemperatureProfile.SPATIAL_DISTRIBUTION.value:
                field[name] = self._constructTimeVaryingMappedFixedValue(
                    self._region.rname, name, 'T',
                    SpatialScalarList.fromElement(
                        self._db.getElement(xpath + '/temperature/spatialDistribution')).dataFrame())
            elif profile == TemperatureProfile.TEMPORAL_DISTRIBUTION.value:
                spec = self._db.getValue(xpath + '/temperature/temporalDistribution/specification')
                if spec == TemperatureTemporalDistributionSpecification.PIECEWISE_LINEAR.value:
                    field[name] = self._constructUniformFixedValue(
                        xpath + '/temperature/temporalDistribution/piecewiseLinear', self.TableType.TEMPORAL_SCALAR_LIST
                    )
                elif spec == TemperatureTemporalDistributionSpecification.POLYNOMIAL.value:
                    field[name] = self._constructUniformFixedValue(
                        xpath + '/temperature/temporalDistribution/polynomial', self.TableType.POLYNOMIAL)

        return field

    def _constructInletOutletTotalTemperature(self, xpath, constant):
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        # inletOutletTotalTemperature.updateCoeffs() looks up the mixture
        # compressibility field 'psi'. Both Euler-Euler and compressibleVoF carry
        # only per-phase thermo (physicalProperties.<phase> / thermo:psi.<phase>),
        # so that lookup FATALs ("request for volScalarField psi … failed",
        # verified cases 44/45, 2026-07-04). The tutorials use a plain inletOutlet
        # on the outlet T there — fall back to it, preserving backflow semantics.
        if is_multiphase_euler() or ModelsDB.isCompressibleVoF():
            return self._constructInletOutlet(constant)
        if ModelsDB.isEnergyModelOn():
            gamma = self._calculateGamma(MaterialDB.getMaterialComposition(xpath + '/species', self._region.mid), constant)
        else:
            gamma = 1.0

        return {
            'type': 'inletOutletTotalTemperature',
            'gamma': gamma,
            'inletValue': ('uniform', constant),
            'T0': ('uniform', constant)
        }

    def _constructTotalTemperature(self, xpath, constant):
        """Stagnation temperature imposed whichever way the flux points.

        The same T0 and gamma as the inletOutlet form, without the direction
        switch: totalTemperature is a plain fixedValue derivative, so it holds
        on outflow faces too.
        """
        if ModelsDB.isEnergyModelOn():
            gamma = self._calculateGamma(
                MaterialDB.getMaterialComposition(xpath + '/species', self._region.mid),
                constant)
        else:
            gamma = 1.0
        return {
            'type': 'totalTemperature',
            'gamma': gamma,
            'T0': ('uniform', constant),
        }

    def _constructCompressibleTurbulentTemperatureCoupledMixed(self, xpath, type_=None):
        # Foundation-13 replaced compressible::turbulentTemperature*CoupledMixed
        # with the unified 'coupledTemperature' BC. kappa is taken from the
        # thermophysicalTransportModel, so there is no 'kappaMethod' keyword.
        # Radiation is handled via qr/qrNbr instead of a separate Rad type.
        data = {
            'type': 'coupledTemperature',
            'Tnbr': 'T',
            'value': self._initialValueByTime()
        }

        if ModelsDB.isRadiationModelOn():
            # CHT radiation coupling: a participating fluid region (P1/fvDOM)
            # exposes its own `qr`; an opaqueSolid region has none and instead
            # reads the neighbour's via `qrNbr` (reverseBurner: gas `qr qr`,
            # solid `qrNbr qr`). Emitting `qr qr` for the solid aborts the solver
            # ("request for volScalarField qr from objectRegistry <solid> failed").
            if self._region.isSolid():
                data['qrNbr'] = 'qr'
            else:
                data['qr'] = 'qr'

        if type_ == BoundaryType.THERMO_COUPLED_WALL.value:
            wallLayersXpath = xpath + '/thermoCoupledWall/temperature/wallLayers'
            if self._db.getAttribute(wallLayersXpath, 'disabled') == 'false':
                data['thicknessLayers'] = self._db.getValue(wallLayersXpath + '/thicknessLayers').split()
                data['kappaLayers'] = self._db.getValue(wallLayersXpath + '/thermalConductivityLayers').split()

        return data

    def _constructCompressibleturbulentTemperatureRadCoupledMixed(self, xpath, type_=None):
        return self._constructCompressibleTurbulentTemperatureCoupledMixed(xpath, type_)

    def _constructFlowRateInletT(self, xpath, constant):
        # A prescribed-flow inlet fixes the temperature it admits, whichever way
        # the flow is specified.
        #
        # The mass-flow branch used to return inletOutletTotalTemperature, whose
        # recovery term is ACTIVE with flow — so the inlet ran at a different
        # temperature from the reference. Measured against the corpus: of the 12
        # cases with a massFlowRate inlet and a 0/T, **all 12** use a plain
        # fixedValue and NONE uses the total form. The distinction the branch
        # drew does not exist in the references.
        return self._constructFixedValue(constant)

    def _phaseTemperatureTreatment(self, xpath):
        """This phase's own outlet temperature treatment, or '' to fall through.

        Keyed by material mid, the same way the patch's volumeFractions are.
        Returns '' for a mixture field, an unlisted phase, or a non-Euler case.
        """
        try:
            from foamflow.openfoam.v13.euler_bc_policy import (
                is_multiphase_euler, phase_name, phase_mid)
            if not is_multiphase_euler():
                return ''
            ph = phase_name(self)
            if ph is None:
                return ''
            mid = phase_mid(self._region.rname, ph)
            if mid is None:
                return ''
            leaf = (xpath + '/pressureOutlet/phaseTemperatureTreatment'
                    + f'/phase[material="{mid}"]/treatment')
            if not self._db.exists(leaf):
                return ''
            return (self._db.getValue(leaf) or '').strip()
        except Exception:
            logger.debug('per-phase outlet temperature treatment unavailable',
                         exc_info=True)
            return ''

    def _constructPressureOutletT(self, xpath, constant=None):
        # Total-pressure INLET with a fixed inflow temperature (fixedInletValues):
        # the tutorial fixes T at the boundary (pure inflow) instead of the
        # inletOutlet backflow form.
        if (self._db.exists(xpath + '/pressureOutlet/fixedInletValues')
                and self._db.getValue(xpath + '/pressureOutlet/fixedInletValues') == 'true'):
            if constant is None:
                constant = float(self._db.getValue(xpath + '/temperature/constant'))
            return self._constructFixedValue(constant)
        # Euler-Euler: a phase with an explicit per-phase initial value uses it
        # for its outlet backflow too (bubbleColumn T.water=350), since the
        # single backflow temperature cannot express per-phase values.
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler, phase_name
        if is_multiphase_euler():
            _ph = phase_name(self)
            if _ph is not None:
                try:
                    from foamflow.coredb.initialization_db import InitializationDB
                    _ov = InitializationDB.getScalarFields(
                        self._region.rname, None).get(f'T.{_ph}')
                    if _ov is not None and self._db.getValue(
                            xpath + '/pressureOutlet/calculatedBackflow') == 'true':
                        return self._constructInletOutlet(float(_ov))
                except Exception:
                    logger.debug('no per-phase T backflow override; using '
                                 'configured backflow temperature', exc_info=True)
        # PER-PHASE treatment first: it is the only thing that can express a patch
        # whose phases disagree, which is what the multiphaseEuler tutorials do
        # (bed and boilingBed extrapolate the stationary solid while clamping gas
        # and liquid on the SAME outlet). Absent leaves the phase on the
        # patch-level treatment below, so nothing else changes.
        _phaseTreatment = self._phaseTemperatureTreatment(xpath)
        if _phaseTreatment == 'zeroGradient':
            return self._constructZeroGradient()
        if _phaseTreatment == 'inletOutlet':
            return self._constructInletOutlet(constant)

        # Per-field TEMPERATURE treatment overrides the shared calculatedBackflow
        # (which also drives alpha and the species): 'false' => zeroGradient even
        # when backflow is on for the others; 'true' => T uses its backflow form
        # even when the switch is clear; absent => legacy behaviour.
        #
        # "Calculate Backflow" is one switch for every field on the patch, and
        # several tutorials mix the forms — fluidisedBed's outlet is inletOutlet
        # for T.air but zeroGradient for alpha and the rest — so the single
        # switch could only ever get part of such a patch right. This is the
        # exact analogue of backflowTurbulence for k/epsilon/omega.
        _bt = (self._db.getValue(xpath + '/pressureOutlet/backflowTemperature')
               if self._db.exists(xpath + '/pressureOutlet/backflowTemperature') else '')
        _bt = str(_bt).strip()
        if _bt == 'false':
            return self._constructZeroGradient()
        if (_bt == 'true'
                or self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true'):
            _spec = self._db.getValue(
                xpath + '/pressureOutlet/backflowTemperatureSpecification')
            if _spec == 'staticTemperature':
                constant = float(self._db.getValue(xpath + '/pressureOutlet/backflowStaticTemperature'))
                return self._constructInletOutlet(constant)
            if _spec == 'totalTemperatureImposed':
                constant = float(self._db.getValue(
                    xpath + '/pressureOutlet/backflowTotalTemperature'))
                return self._constructTotalTemperature(xpath, constant)
            else:
                constant = float(self._db.getValue(xpath + '/pressureOutlet/backflowTotalTemperature'))
                return self._constructInletOutletTotalTemperature(xpath, constant)
        else:
            return self._constructZeroGradient()

    def _constructInterfaceT(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructCompressibleTurbulentTemperatureCoupledMixed(xpath)
        else:
            return self._constructCyclicAMI()

    def _constructWallT(self, xpath, constant):
        if self._isAtmosphericWall(xpath):
            return self._constructFixedValue(constant)
        else:
            spec = self._db.getValue(xpath + '/wall/heatTransfer/type')
            if spec == WallHeatTransferMode.ADIABATIC.value:
                return self._constructZeroGradient()
            elif spec == WallHeatTransferMode.CONSTANT_TEMPERATURE.value:
                t = self._db.getValue(xpath + '/wall/heatTransfer/temperature')
                return self._constructFixedValue(t)
            elif spec == WallHeatTransferMode.SMOLUCHOWSKI_JUMP.value:
                # Rarefied-gas Smoluchowski temperature jump (stock OpenFOAM v13
                # smoluchowskiJumpTFvPatchScalarField). Twall is the sibling
                # wall temperature entry.
                spath = xpath + '/wall/heatTransfer/smoluchowskiJump'
                twall = self._db.getValue(xpath + '/wall/heatTransfer/temperature')
                return {
                    'type': 'smoluchowskiJumpT',
                    'accommodationCoeff': self._db.getValue(spath + '/accommodationCoeff'),
                    'Twall': ('uniform', twall),
                    'gamma': self._db.getValue(spath + '/gamma'),
                    # Seed at the wall temperature, not the free-stream init T.
                    'value': ('uniform', twall),
                }
            elif spec == WallHeatTransferMode.EXTERNAL_COUPLED.value:
                # Co-simulation coupling (externalCoupledTemperature): temperature
                # is exchanged with a partner solver through a comms directory each
                # coupling step. Twall is the sibling wall temperature entry.
                epath = xpath + '/wall/heatTransfer/externalCoupled'
                twall = self._db.getValue(xpath + '/wall/heatTransfer/temperature')
                # commsDir/file are OpenFOAM fileName entries: the dialog stores them
                # bare (user-friendly), but the dictionary needs them quoted so that
                # paths with ${FOAM_CASE} expansion parse correctly. Quote here unless
                # the stored value is already quoted.
                def _q(v):
                    v = (v or '').strip()
                    return v if (v.startswith('"') and v.endswith('"')) else f'"{v}"'
                return {
                    'type': 'externalCoupledTemperature',
                    'commsDir': _q(self._db.getValue(epath + '/commsDir')),
                    'file': _q(self._db.getValue(epath + '/file')),
                    'initByExternal': self._db.getValue(epath + '/initByExternal'),
                    'log': 'true',
                    'value': ('uniform', twall),
                }
            elif spec == WallHeatTransferMode.CONSTANT_HEAT_FLUX.value:
                # Foundation-13 'externalTemperature' replaces
                # externalWallHeatFluxTemperature: no 'mode'/'kappaMethod'; the
                # presence of 'q' (Function1) selects fixed-flux behaviour.
                q = self._db.getValue(xpath + '/wall/heatTransfer/heatFlux')
                return {
                    'type': 'externalTemperature',
                    'q': ('constant', q),
                    'value': self._initialValueByTime()
                }
            elif spec == WallHeatTransferMode.CONVECTION.value:
                # 'externalTemperature' selects convective behaviour from the
                # presence of 'h'+'Ta' (Function1); no 'mode'/'kappaMethod'.
                data = {
                    'type': 'externalTemperature',
                    'h': ('constant', self._db.getValue(xpath + '/wall/heatTransfer/heatTransferCoefficient')),
                    'Ta': ('constant', self._db.getValue(xpath + '/wall/heatTransfer/freeStreamTemperature')),
                    'emissivity': self._db.getValue(xpath + '/wall/heatTransfer/externalEmissivity'),
                    'value': self._initialValueByTime()
                }

                wallLayersXpath = xpath + '/wall/heatTransfer/wallLayers'
                if self._db.getAttribute(wallLayersXpath, 'disabled') == 'false':
                    data['thicknessLayers'] = self._db.getValue(wallLayersXpath + '/thicknessLayers').split()
                    data['kappaLayers'] = self._db.getValue(wallLayersXpath + '/thermalConductivityLayers').split()

                return data

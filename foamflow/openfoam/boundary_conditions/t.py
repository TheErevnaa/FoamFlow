#!/usr/bin/env python
# -*- coding: utf-8 -*-
from uuid import UUID; from foamflow.openfoam.generation_report import writer_fault
import logging

logger = logging.getLogger(__name__)


from foamflow_core.natural_name_uuid import uuidToNnstr

from foamflow.base.base import SpatialScalarList
from foamflow.base.boundary.flow_rate_port import FlowRateSpecification
from foamflow.base.boundary.temperature import TemperatureProfile, TemperatureTemporalDistributionSpecification
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, WallHeatTransferMode
from foamflow.coredb.boundary_db import InterfaceMode
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB; from foamflow.coredb.region_db import RegionDB  # noqa: E702
from foamflow.coredb.project import Project
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions import gbcs_thermal  # noqa: E702 (no line shift: citations)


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
        if not ModelsDB.isEnergyModelOn() and not _solvesFilmEnergy(self):  # T8-S5 F3: a thermal film solves e whatever the global energy switch
            # compressibleMultiphaseVoF is labelled isothermal in the GUI, but
            # Foundation v13 still advances its shared T field. A calculated
            # patch is a derived-field placeholder and cannot contribute to
            # the laplacian assembled by thermophysicalPredictor().
            # FF-0142: no swallow -- a solver that cannot be resolved is an
            # error, not "not compressibleMultiphaseVoF". Guard on a falsy
            # return, the idiom fv_schemes.py/fv_solution.py use.
            from foamflow.openfoam.solver import findSolver
            _cmd = findSolver()
            solves_isothermal_t = bool(
                _cmd and _cmd.solver_module == 'compressibleMultiphaseVoF')
            boundary_field = {}
            for bcid, name, type_ in self._region.boundaries:
                if type_ == BoundaryType.EMPTY.value:
                    boundary_field[name] = {'type': 'empty'}
                elif type_ == BoundaryType.WEDGE.value:
                    boundary_field[name] = {'type': 'wedge'}
                elif type_ == BoundaryType.CYCLIC.value or _energyOffCyclic(self, bcid, type_):  # FA-A22-6
                    boundary_field[name] = {'type': 'cyclic'}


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
                    if solves_isothermal_t or (_cmd and _cmd.solver_module == 'compressibleVoF'):  # T8-S4 M5: v13 compressibleVoF solves T
                        boundary_field[name] = {'type': 'zeroGradient'}
                    else:
                        boundary_field[name] = _thermalStressPatch(self) or {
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
        # FF-0101: is_film_region_solver import removed (no longer used here)
        params = ModelsDB.getFilmParams()
        # The film-BC branch must apply ONLY to the actual film region. In a
        # COUPLED film case is_film_region_solver() is globally True, so without
        # excluding the primary/solid region the primary region (e.g. the solid
        # 'panel') would also take the film branch and default its wall T to
        # zeroGradient — silently killing the film<->solid thermal coupling.
        # FF-0101: asked positively -- "is this the FILM region" -- and not as
        # "any region but the one named primary", which misfired whenever the
        # primary name did not name the actual primary (ModelsDB.isFilmRegion).
        is_film_region = ModelsDB.isFilmRegion(self._region.rname, params)

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            if is_film_region and _constraint_entry(self, bcid, type_) is None:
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

            # D9 GAP-V03-2: an adsorbing wall carries specieTransferTemperature
            # (adsorptionMassFractionFvPatchScalarField.H:31-33).
            if type_ == BoundaryType.WALL.value:
                from foamflow.openfoam.boundary_conditions import adsorption as _adsorption
                _ads = _adsorption.temperature_bc(self._db, xpath)
                if _ads is not None:
                    field[name] = _ads
                    continue

            # BFS-011: semi-permeable membrane patch (multicomponentFluid/membrane/0/T)
            if gbcs_thermal.membrane_temperature(
                    self._db, xpath, '$internalField') is not None:
                field[name] = gbcs_thermal.membrane_temperature(self._db, xpath, '$internalField')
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
                if is_multiphase_euler(rname=self._region.rname):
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
                                     and _inletLeavesPhaseFree(self._region.rname, _mid, bcid))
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
                if is_multiphase_euler(rname=self._region.rname):
                    _ph = phase_name(self)
                    if _ph is not None:
                        try:
                            from foamflow.coredb.initialization_db import InitializationDB
                            _ov = InitializationDB.getScalarFields(
                                self._region.rname, None).get(f'T.{_ph}')
                            if _ov is not None:
                                constant = float(_ov)
                        except Exception as exc:
                            writer_fault('t._constructBoundaryField', exc); logger.debug('no per-phase T override; using region '
                                         'temperature', exc_info=True)

                field[name] = {
                    BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(constant)),
                    BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFlowRateInletT(xpath, constant)),
                    BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()), BoundaryType.VELOCITY_OUTLET.value: (lambda: self._constructInletOutlet(constant)), BoundaryType.WAVE.value: (lambda: self._constructInletOutlet(constant)),  # FA-A05-4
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


                    BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(float(self._db.getValue(xpath + '/supersonicInflow/staticTemperature')))),
                    BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructInletOutlet(float(self._db.getValue(xpath + '/supersonicFreestream/staticTemperature')))),
                    BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                    BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                    BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceT(xpath)),
                    BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                    BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                    BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                    BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                    BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                    BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
                }.get(type_, lambda: None)()
            elif profile == TemperatureProfile.OUTLET_MAPPED.value:  # GAP-V03-34
                field[name] = self._constructOutletMappedT(xpath)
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

        from foamflow.openfoam.boundary_conditions.solar_heat import apply_solar_heat; return apply_solar_heat(self, field)  # noqa: E702 FA-A75-3 (no line shift: citations)

    def _constructInletOutletTotalTemperature(self, xpath, constant):
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        # inletOutletTotalTemperature.updateCoeffs() looks up the mixture
        # compressibility field 'psi'. Both Euler-Euler and compressibleVoF carry
        # only per-phase thermo (physicalProperties.<phase> / thermo:psi.<phase>),
        # so that lookup FATALs ("request for volScalarField psi … failed",
        # verified cases 44/45, 2026-07-04). The tutorials use a plain inletOutlet
        # on the outlet T there — fall back to it, preserving backflow semantics.
        if is_multiphase_euler(rname=self._region.rname) or RegionDB.isCompressibleVoFRegion(self._region.rname):
            return self._constructInletOutlet(constant)
        if ModelsDB.isEnergyModelOn():
            gamma = self._calculateGamma(MaterialDB.getMaterialComposition(xpath + '/species', self._region.mid), constant)
        else:
            gamma = 1.0

        return {
            'type': 'inletOutletTotalTemperature',
            'gamma': gamma,
            # FA-A22-7: no inletValue; C:42-62 zeroes refValue and fills the patch from T0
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
        _iT = _interfaceTemperature(self, xpath); data = {  # noqa: E702 - MRMP: type and Tnbr per region
            'type': _iT[0],
            'Tnbr': _iT[1],
            'value': self._initialValueByTime()
        }

        if ModelsDB.getRadiationModel().value in ('p1', 'fvdom', 'viewfactor'):  # FA-RC2-10: only these register qr (P1.C:69, fvDOM.C:242, viewFactor.C:272); opaqueSolid does not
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
                data['kappaLayers'] = self._db.getValue(wallLayersXpath + '/thermalConductivityLayers').split(); _layersMatch(self._db, xpath, data)  # noqa: E702; FA-A79-9

        # MA-042 / BFS-003: coupled heat source qs/Qs and the multiphase switch
        gbcs_thermal.apply_coupled(data, self._db, xpath)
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
            if not is_multiphase_euler(rname=self._region.rname):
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
        except Exception as exc:
            writer_fault('t._phaseTemperatureTreatment', exc); logger.debug('per-phase outlet temperature treatment unavailable',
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
        if is_multiphase_euler(rname=getattr(getattr(self, '_region', None), 'rname', None)):
            _ph = phase_name(self)
            if _ph is not None:
                try:
                    from foamflow.coredb.initialization_db import InitializationDB
                    _ov = InitializationDB.getScalarFields(
                        self._region.rname, None).get(f'T.{_ph}')
                    if _ov is not None and self._db.getValue(
                            xpath + '/pressureOutlet/calculatedBackflow') == 'true':
                        return self._constructInletOutlet(float(_ov))
                except Exception as exc:
                    writer_fault('t._constructPressureOutletT', exc); logger.debug('no per-phase T backflow override; using '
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
            return self._constructInletOutlet(_outletBackflowT(self, xpath, constant))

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
        if _bt == 'fixedValueInletOutlet':
            # GAP-V03-24: fixedValueInletOutletFvPatchField.H:30-55 (phi default phi,
            # `value` required): fixed on inflow, the fixed value approximated through
            # the gradient on outflow, so T stays at the stated value either way.
            return {'type': 'fixedValueInletOutlet',
                    'value': ('uniform', _outletBackflowT(self, xpath, constant))}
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
        # PF-23: an atmospheric rough wall (nut nutkAtmRoughWallFunction) keeps the heat transfer and the thermal
        # wall function of any wall: v13 fluid/stackPlume/0 wall has T zeroGradient and alphat
        # compressible::alphatWallFunction.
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
            # smoluchowskiJumpT is compiled into shockFluid ONLY
            # (applications/modules/shockFluid/derivedFvPatchFields); any
            # other solver aborts on the unknown type (FF-P006 F7).
            from foamflow.openfoam.solver import is_density_based
            if not is_density_based():
                raise ValueError(
                    f'Wall "{self._db.getValue(xpath + "/name")}": the Smoluchowski temperature jump '
                    f'(smoluchowskiJumpT) exists only in the OpenFOAM v13 shockFluid solver.')
            spath = xpath + '/wall/heatTransfer/smoluchowskiJump'
            twall = self._db.getValue(xpath + '/wall/heatTransfer/temperature')
            return {
                'type': 'smoluchowskiJumpT',
                'accommodationCoeff': _valueOr(self._db, spath + '/accommodationCoeff', '0.85'),
                'Twall': ('uniform', twall),
                'gamma': _valueOr(self._db, spath + '/gamma', '1.4'),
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
        elif spec == WallHeatTransferMode.TEMPERATURE_PROFILE.value:
            # GAP-V03-21: fixedProfileFvPatchField.C:39-56 reads profile (a Function1 of
            # the distance), origin and direction; value is not read.
            ppath = xpath + '/wall/heatTransfer/temperatureProfile'
            flat = (self._db.getValue(ppath + '/values') or '').split()
            return {
                'type': 'fixedProfile',
                'profile': {'type': 'table',
                            'values': [[flat[i], flat[i + 1]] for i in range(0, len(flat) - 1, 2)]},
                'direction': [self._db.getValue(ppath + '/direction/' + c) for c in 'xyz'],
                'origin': self._db.getValue(ppath + '/origin'),
            }
        elif spec == WallHeatTransferMode.THERMAL_BAFFLE_1D.value:
            # GG-007: thermalBaffle1DFvPatchScalarField.H (Usage); circuitBoardCooling
            # createBafflesDict.baffle1D. The master patch carries the layer, the
            # neighbour only the type and value.
            bpath = _bafflePath(self._db, xpath)  # FA-RF3-1: a paired neighbour reads the master's layer
            bc = {
                'type': 'compressible::thermalBaffle1D<eConstSolidThermoPhysics>',
                'value': ('uniform', float(_valueOr(self._db, xpath + '/wall/heatTransfer/temperature', self._initialValue) or self._initialValue)),  # FA-RF3-1: Initial Temperature seeds the patch (also when the wall T is blank, NEW-DF-X1)
            }
            if bpath is None:
                return bc
            def _f(leaf, default):
                return float(_valueOr(self._db, bpath + '/' + leaf, default))
            bc['thickness'] = ('uniform', _f('thickness', '0.005'))
            bc['qs'] = ('uniform', _f('qs', '0'))
            bc['specie'] = {'molWeight': _f('molWeight', '20')}
            bc['transport'] = {'kappa': _f('kappa', '1')}
            bc['thermodynamics'] = {'hf': _f('hf', '0'), 'Cv': _f('Cv', '10')}
            bc['equationOfState'] = {'rho': _f('rho', '10')}
            return bc
        elif spec == WallHeatTransferMode.CONSTANT_HEAT_FLUX.value:
            # Foundation-13 'externalTemperature' replaces
            # externalWallHeatFluxTemperature: no 'mode'/'kappaMethod'; the
            # presence of 'q' (Function1) selects fixed-flux behaviour.
            q = self._db.getValue(xpath + '/wall/heatTransfer/heatFlux')
            # FA-A11-3: the convection keys are deleted from a merged 0/T; v13
            # reads q and h independently (externalTemperatureFvPatchScalarField.C:105-160).
            from foamflow.openfoam.boundary_conditions.boundary_condition import REMOVE_KEY
            return gbcs_thermal.apply_external({
                'type': 'externalTemperature',
                'q': ('constant', q),
                'value': self._initialValueByTime(),
                'h': REMOVE_KEY, 'Ta': REMOVE_KEY, 'emissivity': REMOVE_KEY,
                'thicknessLayers': REMOVE_KEY, 'kappaLayers': REMOVE_KEY,
            }, self._db, xpath)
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
            # v13 externalTemperature aborts when `emissivity` appears with
            # thicknessLayers/kappaLayers (externalTemperatureFvPatchScalarField.C:200-205),
            # and an emissivity of 0 adds nothing to hEff (.C:382-391), so
            # the stored default 0 is omitted rather than written.
            try:
                if float(data['emissivity']) == 0:
                    del data['emissivity']
            except (TypeError, ValueError):
                pass

            wallLayersXpath = xpath + '/wall/heatTransfer/wallLayers'
            if self._db.getAttribute(wallLayersXpath, 'disabled') == 'false':
                if 'emissivity' in data:
                    # The same abort for a NONZERO emissivity: v13 accepts
                    # radiation to the ambient OR wall layers, never both.
                    # The dialog disables one while the other is set; this
                    # stops a case that reached here another way (FF-P006 F6).
                    raise ValueError(
                        f'Wall "{self._db.getValue(xpath + "/name")}": OpenFOAM v13 externalTemperature cannot combine an external '
                        f'emissivity with wall layers. Set the emissivity to 0 or disable the wall layers.')
                data['thicknessLayers'] = self._db.getValue(wallLayersXpath + '/thicknessLayers').split()
                data['kappaLayers'] = self._db.getValue(wallLayersXpath + '/thermalConductivityLayers').split(); _layersMatch(self._db, xpath, data)  # noqa: E702; FA-A79-9
            # FA-A11-3: keys of the heat-flux form, and the layers / emissivity
            # this form left out, are deleted from a merged 0/T
            # (externalTemperatureFvPatchScalarField.C:105-160).
            from foamflow.openfoam.boundary_conditions.boundary_condition import REMOVE_KEY
            data['q'] = REMOVE_KEY
            for _k in ('emissivity', 'thicknessLayers', 'kappaLayers'):
                data.setdefault(_k, REMOVE_KEY)

            # MA-035 / BFS-004: relaxation, Q, qr/qrRelaxation, multiphase type
            return gbcs_thermal.apply_external(data, self._db, xpath)


def _thermalStressPatch(t_writer):
    """The T patch for solidDisplacement with thermalStress on and energy off,
    or None when that is not the case.

    v13 solidDisplacement::thermophysicalPredictor() runs
    solid::thermophysicalPredictor() whenever physicalProperties says
    `thermalStress yes`; the GUI's energy-off switch does not reach it. The
    energy equation is assembled on `e`, whose patch types the thermo derives
    from T's, so every `calculated` T placeholder became a calculated `e`
    patch and the run aborted ("cannot be called for a calculatedFvPatchField
    ... of field e"). zeroGradient (the compressibleMultiphaseVoF treatment
    above) is not enough here: with a steadyState ddt the all-Neumann e
    equation is singular and GAMG diverges. With no thermal boundary
    conditions authored, the patches hold T at its initial value, so the
    equation is well posed -- and the user is told so, once per region.

    That does not make the thermal-stress term inert. v13 applies it to the
    ABSOLUTE temperature with no reference (solidDisplacement.C: DEqn +=
    fvc::grad(threeKalpha*T); sigma -= I*threeKalpha*T; tractionDisplacement
    adds n*threeK*alphav*T/(2mu + lambda) to the patch gradient), so a uniform
    T is a uniform thermal strain alphav*T measured from 0 K: traction
    boundaries let the body expand by it, and fixed-displacement boundaries
    hold it as an isotropic stress of 3K*alphav*T. The notice says that.
    """
    # The FF-0142 idiom: findSolver() is called bare (an unresolvable solver
    # raises) and a falsy or non-solid answer means "not this case".
    from foamflow.openfoam import solver as _solver
    from foamflow.coredb.structural_db import StructuralDB
    cmd = _solver.findSolver(getattr(getattr(t_writer, '_region', None), 'rname', None))
    if getattr(cmd, 'physics_family', None) != 'solid_displacement':
        return None
    if not StructuralDB.isThermalStressEnabled(getattr(getattr(t_writer, '_region', None), 'rname', None)):
        return None
    if not getattr(t_writer, '_thermalStressNoticed', False):
        t_writer._thermalStressNoticed = True
        from foamflow.openfoam.boundary_conditions.boundary_condition import raiseFieldNotice
        raiseFieldNotice(
            f'Thermal stress is on in the structural analysis but the energy '
            f'model is off, so region "{t_writer._region.rname}" has no '
            f'temperature boundary conditions. Its T patches were written as '
            f'fixedValue {t_writer._initialValue}, so the temperature stays '
            f'uniform at its initial value. OpenFOAM v13 applies thermal stress '
            f'to the absolute temperature (there is no reference temperature), '
            f'so this is still a uniform thermal strain of alphav x '
            f'{t_writer._initialValue} measured from 0 K: free (traction) '
            f'boundaries expand by it, and fixed-displacement boundaries hold '
            f'it as a uniform isotropic stress. Turn the energy model on and '
            f'set wall temperatures for a temperature-driven load, or turn '
            f'thermal stress off.')
    return {'type': 'fixedValue', 'value': ('uniform', t_writer._initialValue)}


# R5 (2026-10-24). A Free Stream temperature is an inflow/outflow condition
# (constant: inletOutlet, as v13's fluid/aerofoilNACA0012 writes 0/T on its
# freestream patch). The temporal branch above is shared with the fixed-value
# inlets and emits uniformFixedValue, which would pin T on the outflow part of
# the patch as well. Its inflow/outflow form in v13 is uniformInletOutlet,
# whose `uniformInletValue` is a Function1 read exactly as uniformFixedValue
# reads `uniformValue` (uniformInletOutletFvPatchField.H:94), so the table or
# polynomial carries over unchanged. Its Spatial profile is written per face
# (_spatialAsNonuniformList below): v13 has no inflow/outflow mapped table.
_constructBoundaryField_fixedTemporal = T._constructBoundaryField


def _freeStreamTemporalAsInletOutlet(self):
    field = _constructBoundaryField_fixedTemporal(self)
    for bcid, name, type_ in self._region.boundaries:
        patch = field.get(name)
        if (type_ != BoundaryType.FREE_STREAM.value or not isinstance(patch, dict)
                or patch.get('type') != 'uniformFixedValue'):
            continue
        xpath = BoundaryDB.getXPath(bcid)
        if self._db.getValue(xpath + '/temperature/profile') != TemperatureProfile.TEMPORAL_DISTRIBUTION.value:
            continue
        converted = {'type': 'uniformInletOutlet', 'uniformInletValue': patch['uniformValue']}
        converted['value'] = self._initialValueByTime()
        field[name] = converted
    return field


T._constructBoundaryField = _freeStreamTemporalAsInletOutlet


# R5 (2026-10-24, user decision "YES GO AHEAD"). A spatial temperature on a
# Pressure Inlet or a Free Stream. The shared spatial branch writes
# timeVaryingMappedFixedValue, a FIXED value: it would pin T on outflow faces
# and drop the total-temperature condition. v13 reads both conditions'
# temperature as a per-face field instead -- T0_("T0", dimTemperature, dict,
# p.size()) at (inletOutlet)TotalTemperatureFvPatchScalarField.C:46, and
# Field<Type>("inletValue", ..., dict, p.size()) at inletOutletFvPatchField.C:58-59
# -- so the table is interpolated onto the patch face centres
# (nonuniform_profile.py) and written as `nonuniform List<scalar>` into the
# same condition the Constant profile writes. No boundaryData is written.
_SPATIAL_PER_FACE_TYPES = (BoundaryType.PRESSURE_INLET.value, BoundaryType.FREE_STREAM.value)
_constructTimeVaryingMapped_fixed = T._constructTimeVaryingMappedFixedValue


def _spatialAsNonuniformList(self, rname, bname, field, data):
    match = [(bcid, type_) for bcid, name, type_ in self._region.boundaries if name == bname]
    if field != 'T' or not match or match[0][1] not in _SPATIAL_PER_FACE_TYPES:
        return _constructTimeVaryingMapped_fixed(self, rname, bname, field, data)
    from PyFoam.Basics.DataStructures import Field
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.openfoam.boundary_conditions.nonuniform_profile import patchProfile
    bcid, type_ = match[0]
    xpath = BoundaryDB.getXPath(bcid)
    values = patchProfile(FileSystem.caseRoot(), rname, bname, data.values.tolist())
    mean = sum(values) / len(values)
    if type_ == BoundaryType.PRESSURE_INLET.value:
        patch = self._constructInletOutletTotalTemperature(xpath, mean)
    else:
        patch = self._constructInletOutlet(mean)
    for key in ('T0', 'inletValue'):
        if key in patch:
            patch[key] = Field(list(values), name='List<scalar>')
    if isinstance(patch.get('value'), tuple):
        patch['value'] = Field(list(values), name='List<scalar>')
    return patch


T._constructTimeVaryingMappedFixedValue = _spatialAsNonuniformList


def _outletBackflowT(bc, xpath, constant):
    """The backflow temperature a per-phase `inletOutlet` outlet uses.

    R2-fix C (LWB-116, LWB-062): the per-phase "Backflow value" treatment wrote
    the patch's own inlet temperature (`temperature/constant`, 300 by default)
    as inletValue, ignoring the backflow temperature entered on the Pressure
    Outlet (t183 293.15, t188 372.76). The entered static temperature is used
    for the static specification, the total temperature otherwise; the patch
    temperature only when neither is stored.
    """
    po = xpath + '/pressureOutlet'
    try:
        spec = bc._db.getValue(po + '/backflowTemperatureSpecification')
    except Exception:
        spec = None
    leaves = (('/backflowStaticTemperature', '/backflowTotalTemperature')
              if spec == 'staticTemperature'
              else ('/backflowTotalTemperature', '/backflowStaticTemperature'))
    for leaf in leaves:
        try:
            if bc._db.exists(po + leaf):
                return float(bc._db.getValue(po + leaf))
        except (TypeError, ValueError):
            continue
    return constant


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


def _valueOr(db, xpath, default):
    """A leaf's value, or the schema default when the optional block is
    absent (R2-fix C, LWB-105: a wall saved before <smoluchowskiJump> was
    stored stopped the T writer with a LookupError)."""
    try:
        if db.exists(xpath):
            return db.getValue(xpath)
    except Exception as exc:
        logger.debug('db read failed, using default: %s', exc)
    return default


def _energyOffCyclic(bc, bcid, type_):
    """FA-A22-6: Porous Jump, Fan and an internal Interface are cyclic-family
    constraint patches; fvPatchFieldNew.C:147-170 rejects a non-constraint
    patchField there, so the energy-off T stub writes cyclic as the energy-on
    map does (an internal interface is cyclic in the mesh, FF-P006)."""
    if type_ in (BoundaryType.POROUS_JUMP.value, BoundaryType.FAN.value):
        return True
    return type_ == BoundaryType.INTERFACE.value and bc._db.getValue(
        BoundaryDB.getXPath(bcid) + '/interface/mode') != InterfaceMode.REGION_INTERFACE.value


def _layersMatch(db, xpath, data):
    """FA-A79-9: v13 stops when thicknessLayers and kappaLayers differ in length
    (externalTemperatureFvPatchScalarField.C:194); refused here with the wall named."""
    if len(data['thicknessLayers']) != len(data['kappaLayers']):
        raise ValueError(
            f'Wall "{db.getValue(xpath + "/name")}": the wall layers need one thermal conductivity '
            f'per thickness ({len(data["thicknessLayers"])} thicknesses, {len(data["kappaLayers"])} conductivities).')


def _bafflePath(db, xpath):
    """FA-RF3-1: the thermalBaffle1D layer a patch writes. The owner is the lower patch
    index whichever role it has (thermalBaffle1DFvPatchScalarField.C:165-170) and the
    solid is read on the owner only (:59-63), so a paired neighbour carries the
    master's layer; an unpaired neighbour writes none (None)."""
    own = xpath + '/wall/heatTransfer/thermalBaffle1D'
    if _valueOr(db, own + '/role', 'master') != 'neighbour':
        return own
    pair = str(_valueOr(db, xpath + '/coupledBoundary', '0'))
    if pair in ('', '0'):
        return None
    return BoundaryDB.getXPath(int(pair)) + '/wall/heatTransfer/thermalBaffle1D'


# GAP-V03-34: outletMappedUniformInlet (OpenFOAM 13 src/finiteVolume/fields/fvPatchFields/
# derived/outletMappedUniformInlet/outletMappedUniformInletFvPatchField.C:42-43: outletPatch
# required, phi by name; a fixedValue, so `value` is the starting temperature). The inlet takes
# the flux-weighted mean temperature of the chosen outlet patch.
def _constructOutletMappedT(self, xpath):
    leaf = xpath + '/temperature/outletPatch'
    outlet = (str(self._db.getValue(leaf) or '').strip() if self._db.exists(leaf) else '')
    if not outlet:
        raise ValueError(f'outletMappedUniformInlet on {xpath}: no outlet patch is chosen')
    return {'type': 'outletMappedUniformInlet', 'outletPatch': outlet,
            'value': ('uniform', float(self._db.getValue(xpath + '/temperature/constant')))}


T._constructOutletMappedT = _constructOutletMappedT


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# smoluchowskiJumpT reads accommodationCoeff with no default and gamma with default 1.4
# (applications/modules/shockFluid/derivedFvPatchFields/T/smoluchowskiJumpTFvPatchScalarField.C:47,49). The writer no longer invents 0.85 for an
# absent or blank coefficient: it stops, said; a blank gamma is v13's 1.4.
SMOLUCHOWSKI_REF = 'applications/modules/shockFluid/derivedFvPatchFields/T/smoluchowskiJumpTFvPatchScalarField.C:47'
_constructWallT_before_v13 = T._constructWallT


def _constructWallT_v13(self, xpath, constant):
    data = _constructWallT_before_v13(self, xpath, constant)
    if isinstance(data, dict) and data.get('type') == 'smoluchowskiJumpT':
        from foamflow.openfoam.boundary_conditions.u import _blankLeaf, _patchName
        if _blankLeaf(self._db, xpath + '/wall/heatTransfer/smoluchowskiJump/accommodationCoeff'):
            raise ValueError(f'Wall "{_patchName(self._db, xpath)}": the Smoluchowski jump accommodationCoeff is '
                             f'blank and OpenFOAM 13 requires accommodationCoeff with no default '
                             f'({SMOLUCHOWSKI_REF}). Enter it in the wall dialog.')
        if not str(data.get('gamma') or '').strip():
            data['gamma'] = '1.4'
    return data


_constructWallT_v13.__wrapped__ = _constructWallT_before_v13
T._constructWallT = _constructWallT_v13


# ---- T8-S5 F3 (2026-11-23): a thermal film region solves its energy with Energy off ---------------------
# The v13 `film` module (the solver of FilmModel.THERMAL) always solves he (film/thermophysicalPredictor.C:38),
# so its T needs real patch types; the energy-off branch of build0 wrote `calculated` patches ("cannot be
# called for a calculatedFvPatchField on patch inlet of field e"). Appended so no cited line moves.
def _solvesFilmEnergy(t) -> bool:
    try:
        from foamflow.coredb.models_db import FilmModel
        if ModelsDB.getFilmModel() != FilmModel.THERMAL:
            return False
        return bool(ModelsDB.isFilmRegion(t._region.rname, ModelsDB.getFilmParams()))
    except (LookupError, ValueError, TypeError, AttributeError, AssertionError):  # AssertionError: no CoreDB open
        return False


def _interfaceTemperature(t, xpath) -> tuple:
    """MRMP (FF-0841): (type, Tnbr) of this region's coupled-interface temperature patch.

    multiphaseCoupledTemperature on every T.<phase> of a multiphaseEuler region, coupledTemperature
    elsewhere; Tnbr names the neighbour region's temperature field (T.<primary phase> when the neighbour
    runs multiphaseEuler). Rule and v13 evidence: v13/euler_bc_policy.interface_temperature."""
    from foamflow.openfoam.v13.euler_bc_policy import interface_temperature, neighbour_region
    return interface_temperature(t._region.rname, neighbour_region(t._db, xpath))


# FF-0895: a film region writes the constraint patchField on every constraint patch (nonConformalCyclic,
# nonConformalError, a non-region interface written as a v13 cyclic, porous-jump and fan baffles too); only a
# patch that is not a constraint takes the film entry (v13 fvPatchFieldNew.C refuses another type there).
def _constraint_entry(bc, bcid, type_):
    from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry
    return constraint_entry(bc, bcid, type_)


# ------------------------------------------------- GW.6 B3 DF-15 (defaults audit 2026-12-07, owner approved; module
# tail). q, h and Ta start empty: OpenFOAM 13 codes no value for them (externalTemperatureFvPatchScalarField.C:112-123
# q, 125-137 h, 158-169 Ta). A wall whose chosen mode reads an empty one stops the case writing, said, instead of
# writing an empty or invented value.
EXTERNAL_T_REF = ('src/ThermophysicalTransportModels/coupledThermophysicalTransportModels/externalTemperature/'
                  'externalTemperatureFvPatchScalarField.C')
_EXTERNAL_T_REQUIRED = {
    WallHeatTransferMode.CONSTANT_HEAT_FLUX.value: (('heatFlux', 'the heat flux q', '112-123'),),
    WallHeatTransferMode.CONVECTION.value: (('heatTransferCoefficient', 'the heat transfer coefficient h', '125-137'),
                                            ('freeStreamTemperature', 'the ambient temperature Ta', '158-169')),
}
_constructWallT_before_df15 = T._constructWallT


def _constructWallT_df15(self, xpath, constant):
    from foamflow.openfoam.boundary_conditions.u import _blankLeaf, _patchName
    ht = xpath + '/wall/heatTransfer'
    try:
        mode = self._db.getValue(ht + '/type')
    except LookupError:
        mode = None
    for leaf, entry, lines in _EXTERNAL_T_REQUIRED.get(mode, ()):
        if _blankLeaf(self._db, f'{ht}/{leaf}'):
            raise ValueError(f'Wall "{_patchName(self._db, xpath)}": {entry} is empty and OpenFOAM 13 requires it '
                             f'for this heat transfer mode with no default ({EXTERNAL_T_REF}:{lines}). '
                             f'Enter it in the wall dialog (Thermal tab).')
    return _constructWallT_before_df15(self, xpath, constant)


_constructWallT_df15.__wrapped__ = _constructWallT_before_df15
T._constructWallT = _constructWallT_df15


# ------------------------------------------------------- GW.6 DF-14 (owner yes 2026-12-07; module tail)
# supersonicInflow's velocity / static pressure / static temperature start blank (fixedValue reads 'value'
# with no default, fvPatchField.C:89-103); a blank one reaching the case write is refused with that reason.
from .v13_blank_guards import install_supersonic_inflow_guard as _gw6_ssi_guard  # noqa: E402
_gw6_ssi_guard(T)


# ------------------------------------------------- GW.6 NEW-DF-X1 / NEW-DF-X2 (owner yes 2026-12-07; module tail)
# X1: a fixed-temperature wall with an empty temperature stops the case writing (fixedValue reads 'value' with no
# default, fvPatchField.C:89-103) instead of writing an empty or invented value.
# X2: wall layers that are on but empty stop it too (coupledTemperatureFvPatchScalarField.C:156-159: with the
# layers present v13 reads both lists; an empty pair would silently mean no layer).
FIXED_VALUE_REF = 'src/finiteVolume/fields/fvPatchFields/fvPatchField/fvPatchField.C:89-103'
COUPLED_T_REF = ('src/ThermophysicalTransportModels/coupledThermophysicalTransportModels/coupledTemperature/'
                 'coupledTemperatureFvPatchScalarField.C:156-159')
_constructWallT_before_x1 = T._constructWallT


def _constructWallT_x1(self, xpath, constant):
    from foamflow.openfoam.boundary_conditions.u import _blankLeaf, _patchName
    ht = xpath + '/wall/heatTransfer'
    try:
        mode = self._db.getValue(ht + '/type')
    except LookupError:
        mode = None
    if (mode == WallHeatTransferMode.CONSTANT_TEMPERATURE.value and _blankLeaf(
            self._db, ht + '/temperature')):  # PF-23: an atmospheric wall too
        raise ValueError(f'Wall "{_patchName(self._db, xpath)}": the wall temperature is empty and OpenFOAM 13 '
                         f"reads the fixedValue 'value' with no default ({FIXED_VALUE_REF}). Enter it in the wall "
                         f'dialog (Thermal tab).')
    return _constructWallT_before_x1(self, xpath, constant)


_constructWallT_x1.__wrapped__ = _constructWallT_before_x1
T._constructWallT = _constructWallT_x1
_layersMatch_before_x2 = _layersMatch


def _layersMatch(db, xpath, data):  # noqa: F811 - NEW-DF-X2
    if not data.get('thicknessLayers') or not data.get('kappaLayers'):
        raise ValueError(f'Wall "{db.getValue(xpath + "/name")}": the wall layers are on but empty, and OpenFOAM 13 '
                         f'reads thicknessLayers and kappaLayers with no default ({COUPLED_T_REF}). Enter at least '
                         f'one layer (thickness in m, thermal conductivity in W/(m·K)) or turn the wall layers off.')
    return _layersMatch_before_x2(db, xpath, data)


_layersMatch.__wrapped__ = _layersMatch_before_x2

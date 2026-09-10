#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum
import logging
from uuid import UUID

from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator

from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.coredb.project import Project
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.coredb.coredb_reader import Region
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.solver import usePrgh, useGaugePressureInPrgh
from foamflow_core.natural_name_uuid import uuidToNnstr


logger = logging.getLogger(__name__)


TYPE_MAP = {
    BoundaryType.VELOCITY_INLET:        'calculated',
    BoundaryType.VELOCITY_OUTLET:       'calculated',
    BoundaryType.FLOW_RATE_INLET:       'calculated',
    BoundaryType.FLOW_RATE_OUTLET:      'calculated',
    BoundaryType.PRESSURE_INLET:        'calculated',
    BoundaryType.INTAKE_FAN:            'calculated',
    BoundaryType.EXHAUST_FAN:           'calculated',
    BoundaryType.ABL_INLET:             'calculated',
    BoundaryType.OPEN_CHANNEL_INLET:    'calculated',
    BoundaryType.FREE_STREAM:           'calculated',
    BoundaryType.FAR_FIELD_RIEMANN:     'calculated',
    BoundaryType.SUBSONIC_INLET:        'calculated',
    BoundaryType.SUPERSONIC_INFLOW:     'calculated',
    BoundaryType.SUPERSONIC_FREESTREAM: 'calculated',
    BoundaryType.PRESSURE_OUTLET:       'calculated',
    # Plenum (plenumPressure) is a pressure-family opening; the companion
    # calculated-p file treats it like the other pressure boundaries
    # (helmholtzResonance/modelled).
    BoundaryType.PLENUM:                'calculated',
    BoundaryType.OPEN_CHANNEL_OUTLET:   'calculated',
    BoundaryType.WAVE:                  'calculated',
    BoundaryType.OUTFLOW:               'calculated',
    BoundaryType.SUBSONIC_OUTFLOW:      'calculated',
    BoundaryType.SUPERSONIC_OUTFLOW:    'calculated',
    BoundaryType.WALL:                  'calculated',
    BoundaryType.THERMO_COUPLED_WALL:   'calculated',
    BoundaryType.POROUS_JUMP:           'cyclic',
    BoundaryType.FAN:                   'cyclic',
    BoundaryType.SYMMETRY:              'symmetry',
    BoundaryType.INTERFACE:             'cyclicAMI',
    BoundaryType.EMPTY:                 'empty',
    BoundaryType.CYCLIC:                'cyclic',
    BoundaryType.CYCLIC_ACMI:           'cyclicACMI',
    BoundaryType.NON_CONFORMAL_CYCLIC: 'nonConformalCyclic',
    BoundaryType.NON_CONFORMAL_ERROR:  'nonConformalError',
    BoundaryType.WEDGE:                 'wedge',
}


class FanPressureDirection(Enum):
    IN = 'in'
    OUT = 'out'


class P(BoundaryCondition):
    DIMENSIONS = '[1 -1 -2 0 0 0 0]'

    def __init__(self, region: Region, time, processorNo, field):
        super().__init__(region, time, processorNo, field)

        self._operatingPressure = 0

        self._field = field
        self._usePrgh = False

        self._initialValue = 0
        self._buoyantPressureMode = 'p'

        self.dimensions = self.DIMENSIONS
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            try:
                from foamflow.openfoam.v13.case_spec import CaseSpec
                from foamflow.openfoam.v13.adapters import get_adapter
                spec = CaseSpec.from_db()
                self._buoyantPressureMode = spec.buoyant_pressure_mode
                adapter = get_adapter(spec.physics_family)
                if adapter:
                    self.dimensions = adapter.pressure_dimensions(spec, field)
            except Exception:
                logger.exception(
                    'Failed to apply OpenFOAM v13 pressure dimensions for %s; using default dimensions.', field)

    def build0(self):
        self._data = None

        initialGaugePressure = float(
            self._db.getValue(f'{RegionDB.getXPath(self._region.rname)}/initialization/initialValues/pressure'))

        self._usePrgh = usePrgh()
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13 and self._buoyantPressureMode in ('p_rgh', 'ph_rgh'):
            # An explicit buoyant pressure formulation (buoyant_pressure_mode from
            # /models/pressureMode) is the authoritative p_rgh signal — keep the
            # usePrgh() result and skip the solver-module downgrade below. p_rgh
            # is a per-case modeling choice, not gravity-derivable (reverseBurner
            # g=0 uses p_rgh), and for multiRegion CHT the top-level findSolver()
            # reports 'fluid', not the region's 'multicomponentFluid', so the
            # downgrade would wrongly drop p_rgh.
            self._usePrgh = True
        elif get_backend() == OpenFoamBackend.OPENFOAM_V13:
            try:
                from foamflow.openfoam.solver import findSolver
                cmd = findSolver()
                if cmd.solver_module == 'isothermalFluid':
                    from foamflow.openfoam.v13.adapters.base import gravity_enabled
                    if not gravity_enabled():
                        self._usePrgh = False
                elif cmd.solver_module in ('incompressibleFluid', 'shockFluid', 'XiFluid', 'multicomponentFluid', 'incompressibleDenseParticleFluid') or cmd.physics_family in ('isothermal_film_standalone', 'isothermal_film_coupled'):
                    self._usePrgh = False
                elif cmd.solver_module == 'fluid':
                    from foamflow.openfoam.v13.adapters.base import gravity_enabled
                    if not gravity_enabled():
                        self._usePrgh = False
            except Exception:
                logger.exception('Failed to determine OpenFOAM v13 p_rgh pressure behavior; using generic solver rules.')

        if not GeneralDB.isCompressible():
            self._operatingPressure = 0
        else:
            self._operatingPressure = float(self._db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        if self._field in ('p_rgh', 'ph_rgh'):
            if not self._usePrgh:
                return self  # no "p_rgh" file

            # ph_rgh (hydrostatic pressure split) is a gauge field just like
            # p_rgh — it must carry the gauge pressure, not the absolute
            # operating pressure. Otherwise ph_rgh seeds at the operating
            # pressure (e.g. 101325) instead of 0 (smallPoolFire2D reference is
            # uniform 0), while the absolute p field still needs the operating
            # pressure so rho = psi*p is non-zero (else fluidThermo::nu() = mu/rho
            # FPEs at the first momentum predictor).
            if useGaugePressureInPrgh():
                self._operatingPressure = 0  # This makes Gauge Pressure value unchanged

        self._initialValue = initialGaugePressure + self._operatingPressure

        forceCalculatedType = False
        if self._field == 'p' and self._usePrgh:  # "p" field is calculated internally by the solver
            forceCalculatedType = True

        self._data = {
            'dimensions': self.dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(forceCalculatedType)
        }

        return self

    def _constructBoundaryField(self, forceCalculatedType):
        field = {}
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.openfoam.solver import is_film_region_solver
        params = ModelsDB.getFilmParams()
        # Film-BC branch must apply ONLY to the film region; in a coupled case
        # is_film_region_solver() is globally True, so the primary/solid region
        # must be excluded (else its p defaults via the film branch).
        is_film_region = (
            (is_film_region_solver() and self._region.rname != params.get('primaryRegionName', '')) or
            (self._region.rname == params.get('filmRegionName', 'film') and ModelsDB.isFilmModelOn())
        )

        for boundaryModel in BoundaryService.getBoundariesIn(self._region.rname):
            bcid = boundaryModel.boundary.bcid
            name = boundaryModel.boundary.name
            type_ = BoundaryDB.getBoundaryType(bcid)

            if is_film_region and type_ not in (BoundaryType.EMPTY, BoundaryType.SYMMETRY, BoundaryType.CYCLIC, BoundaryType.WEDGE, BoundaryType.CYCLIC_ACMI):
                film_bc = ModelsDB.getFilmBoundary(bcid)
                p_type = film_bc.get('p', 'zeroGradient')
                if p_type == 'mappedPressure':
                    field[name] = {
                        'type': 'mappedField',
                        'fieldName': 'p',
                        'setAverage': False,
                        'average': ('uniform', 0.0),
                        'value': ('uniform', self._initialValue),
                        'region': film_bc.get('neighborRegion', ''),
                        'patch': film_bc.get('neighborPatch', '')
                    }
                else:
                    field[name] = {'type': 'zeroGradient'}
                continue

            t = TYPE_MAP[type_]
            if type_ == BoundaryType.INTERFACE:
                spec = self._db.getValue(BoundaryDB.getXPath(bcid) + '/interface/mode')
                if spec == InterfaceMode.REGION_INTERFACE.value:
                    t = 'calculated'

            if forceCalculatedType:
                field[name] = {
                    'calculated': (lambda: self._constructCalculated()),
                    'cyclic':     (lambda: self._constructCyclic()),
                    'symmetry':   (lambda: self._constructSymmetry()),
                    'cyclicAMI':  (lambda: self._constructCyclicAMI()),
                    'cyclicACMI': (lambda: self._constructCyclicACMI()),
                    'nonConformalCyclic': (lambda: self._constructNonConformalCyclic()),
                    'empty':      (lambda: self._constructEmpty()),
                    'wedge':      (lambda: self._constructWedge())
                }.get(t, lambda: None)()
            else:
                xpath = BoundaryDB.getXPath(bcid)

                if type_ in (BoundaryType.VELOCITY_INLET, BoundaryType.FLOW_RATE_INLET) \
                        and self._field in ('p', 'p_rgh'):
                    # An EXPLICIT inlet pressure treatment outranks the
                    # field-derived default below, exactly as wall/pressureTreatment
                    # does at a wall. The default is right for most of the corpus
                    # (p: zeroGradient 53 of 89; p_rgh: fixedFluxPressure 41 of 43)
                    # but the minority is a real per-case choice — cyclone,
                    # Goldschmidt and verticalChannel state fixedFluxPressure for p,
                    # cavitatingBullet and nozzleFlow2D state zeroGradient for p_rgh.
                    _ip = xpath + ('/velocityInlet' if type_ == BoundaryType.VELOCITY_INLET
                                   else '/flowRateInlet') + '/pressureTreatment'
                    _pt = (self._db.getValue(_ip) or '').strip() if self._db.exists(_ip) else ''
                    if _pt == 'zeroGradient':
                        field[name] = self._constructZeroGradient()
                        continue
                    if _pt == 'fluxConsistent':
                        field[name] = self._constructFluxPressure()
                        continue
                    if _pt == 'waveTransmissive':
                        # Non-reflecting INFLOW. The outlet switch could not
                        # reach an inlet, so a case wanting it at both ends
                        # (XiFluid/1D) could only have it at one.
                        _t = 300.0
                        _tx = xpath + '/temperature/constant'
                        if self._db.exists(_tx):
                            try:
                                _t = float(self._db.getValue(_tx))
                            except (TypeError, ValueError):
                                pass
                        field[name] = self._constructWaveTransmissive(xpath, _t)
                        continue

                if self._field == 'p_rgh' and type_ in (
                        BoundaryType.VELOCITY_INLET, BoundaryType.FLOW_RATE_INLET):
                    # A flux-prescribed inlet on a BUOYANT case takes the
                    # pressure-gradient correction. This used to be narrowed to
                    # Euler-Euler and compressibleVoF, on the evidence of
                    # angledDuct's unbounded energy inversion. Measured across
                    # the corpus, it is the p_rgh convention outright: of the 20
                    # reference p_rgh inlets, 18 are fixedFluxPressure and 2 are
                    # zeroGradient (nozzleFlow2D, cavitatingBullet). p_rgh only
                    # exists when gravity acts, which is exactly when the two
                    # differ — by the rho*g*h term the correction supplies.
                    field[name] = self._constructFluxPressure()
                    continue

                field[name] = {
                    BoundaryType.VELOCITY_INLET:        (lambda: self._constructZeroGradient()),
                    BoundaryType.VELOCITY_OUTLET:       (lambda: self._constructFluxPressure()),
                    BoundaryType.FLOW_RATE_INLET:       (lambda: self._constructZeroGradient()),
                    BoundaryType.FLOW_RATE_OUTLET:      (lambda: self._constructZeroGradient()),
                    BoundaryType.PRESSURE_INLET:        (lambda: self._constructPressureInletP(xpath)),
                    BoundaryType.PRESSURE_OUTLET:       (lambda: self._constructPressureOutletP(xpath)),
                    BoundaryType.INTAKE_FAN:            (lambda: self._constructFanPressure(xpath, bcid, FanPressureDirection.IN)),
                    BoundaryType.EXHAUST_FAN:           (lambda: self._constructFanPressure(xpath, bcid, FanPressureDirection.OUT)),
                    BoundaryType.ABL_INLET:             (lambda: self._constructZeroGradient()),
                    BoundaryType.OPEN_CHANNEL_INLET:    (lambda: self._constructZeroGradient()),
                    BoundaryType.OPEN_CHANNEL_OUTLET:   (lambda: self._constructZeroGradient()),
                    BoundaryType.PLENUM:                (lambda: self._constructPlenumPressure(xpath)),
                    BoundaryType.WAVE:                  (lambda: {'type': 'fixedFluxExtrapolatedPressure'}),
                    BoundaryType.OUTFLOW:               (lambda: self._constructOutflowP(xpath)),
                    BoundaryType.FREE_STREAM:           (lambda: self._constructFreestreamPressure(self._operatingPressure + float(self._db.getValue(xpath + '/freeStream/pressure')))),
                    BoundaryType.FAR_FIELD_RIEMANN:     (lambda: self._constructFarfieldRiemann(xpath + '/farFieldRiemann', self._operatingPressure + float(self._db.getValue(xpath + '/farFieldRiemann/staticPressure')))),
                    BoundaryType.SUBSONIC_INLET:        (lambda: self._constructSubsonicInlet(xpath + '/subsonicInlet')),
                    BoundaryType.SUBSONIC_OUTFLOW:      (lambda: self._constructSubsonicOutflow(xpath + '/subsonicOutflow')),
                    BoundaryType.SUPERSONIC_INFLOW:     (lambda: self._constructFixedValue(self._operatingPressure + float(self._db.getValue(xpath + '/supersonicInflow/staticPressure')))),
                    BoundaryType.SUPERSONIC_FREESTREAM: (lambda: {'type': 'zeroGradient'}),
                    BoundaryType.SUPERSONIC_OUTFLOW:    (lambda: self._constructZeroGradient()),
                    BoundaryType.WALL:                  (lambda: self._constructWall(xpath)),
                    BoundaryType.THERMO_COUPLED_WALL:   (lambda: self._constructFluxPressure()),
                    BoundaryType.SYMMETRY:              (lambda: self._constructSymmetry()),
                    BoundaryType.INTERFACE:             (lambda: self._constructInterfacePressure(self._db.getValue(xpath + '/interface/mode'))),
                    BoundaryType.POROUS_JUMP:           (lambda: self._constructPorousBafflePressure(xpath + '/porousJump')),
                    BoundaryType.FAN:                   (lambda: self._constructFan(xpath, bcid)),
                    BoundaryType.EMPTY:                 (lambda: self._constructEmpty()),
                    BoundaryType.CYCLIC:                (lambda: self._constructPrghCyclicOrPlain(xpath)),
                    BoundaryType.CYCLIC_ACMI:           (lambda: self._constructCyclicACMI()),
                    BoundaryType.NON_CONFORMAL_CYCLIC: (lambda: self._constructNonConformalCyclic()),
                    BoundaryType.WEDGE:                 (lambda: self._constructWedge())
                }.get(type_, lambda: None)()

        return field

    def _constructTotalPressure(self, pressure):
        if self._field == 'p_rgh':
            try:
                from foamflow.openfoam.solver import findSolver
                cmd = findSolver()
                if cmd and cmd.solver_module == 'isothermalFluid':
                    from foamflow.openfoam.v13.adapters.base import gravity_enabled
                    if gravity_enabled():
                        return {
                            'type': 'waveSurfacePressure'
                        }
            except Exception:
                logger.debug('solver probe failed; keeping totalPressure for '
                             'p_rgh outlet', exc_info=True)

        res = {
            'type': 'totalPressure',
            'p0': ('uniform', pressure)
        }
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            try:
                from foamflow.openfoam.v13.case_spec import CaseSpec
                from foamflow.openfoam.v13.adapters import get_adapter
                spec = CaseSpec.from_db()
                val_adapter = get_adapter(spec.physics_family)
                if val_adapter:
                    overrides = val_adapter.total_pressure_bc_fields(spec, self._region.rname)
                    res.update(overrides)
            except Exception:
                logger.exception(
                    'Failed to apply OpenFOAM v13 total-pressure boundary overrides; using default totalPressure BC.')
        return res

    def _constructOutflowP(self, xpath):
        """Extrapolated by default; flux-consistent when the patch asks for it.

        An outflow extrapolates everything, which is right nearly everywhere —
        but waterChannel's p_rgh outlet takes the flux-consistent correction, and
        the outflow type had no setting at all to say so.
        """
        _pt = (self._db.getValue(xpath + '/outflow/pressureTreatment')
               if self._db.exists(xpath + '/outflow/pressureTreatment') else '')
        if str(_pt).strip() == 'fluxConsistent':
            return self._constructFluxPressure()
        return self._constructZeroGradient()

    def _constructPressureInletP(self, xpath):
        """Total pressure by default; a stated STATIC pressure is a fixedValue.

        The pressure outlet has always offered the choice and the inlet never
        did, so an inlet that simply holds a static level — capillaryRise's
        `fixedValue uniform 0` on p_rgh — could not be expressed at all.
        """
        _p = self._operatingPressure + float(self._db.getValue(xpath + '/pressureInlet/pressure'))
        _spec = xpath + '/pressureInlet/pressureSpecification'
        if self._db.exists(_spec) and (self._db.getValue(_spec) or '').strip() == 'staticPressure':
            return self._constructFixedValue(_p)
        return self._constructTotalPressure(_p)

    def _constructPressureOutletP(self, xpath):
        # Opt-in fixedMean outlet (acoustic, helmholtzResonance): fixes the patch
        # mean pressure to a supplied value. Takes precedence over the default forms.
        if (self._field == 'p'
                and self._db.exists(xpath + '/pressureOutlet/fixedMeanValue')
                and self._db.getValue(xpath + '/pressureOutlet/fixedMeanValue').strip()):
            return self._constructFixedMean(xpath)
        # Opt-in VoF entrainment outlet (mixer/stirred tank): p -> entrainmentPressure,
        # p_rgh -> prghEntrainmentPressure, both with the supplied p0.
        if (self._db.exists(xpath + '/pressureOutlet/entrainmentP0')
                and self._db.getValue(xpath + '/pressureOutlet/entrainmentP0').strip()):
            p0 = self._db.getValue(xpath + '/pressureOutlet/entrainmentP0').strip()
            if self._field == 'p_rgh':
                return {'type': 'prghEntrainmentPressure', 'p0': ('uniform', p0)}
            return {
                'type': 'entrainmentPressure', 'rho': 'rho', 'psi': 'none', 'gamma': '1',
                'p0': ('uniform', p0), 'value': ('uniform', p0),
            }
        if self._field == 'p_rgh':
            # Explicit buoyant pressure-outlet form (Buoyant pressure form picker):
            # takes precedence over the auto-detected prgh/prghTotal choice.
            prgh_form = (self._db.getValue(xpath + '/pressureOutlet/prghForm')
                         if self._db.exists(xpath + '/pressureOutlet/prghForm') else '')
            if prgh_form == 'totalHydrostatic':
                return {'type': 'prghTotalHydrostaticPressure', 'value': ('uniform', '0')}
            if prgh_form == 'total':
                # Open total-pressure outlet (trickle-bed 'top'): prghTotalPressure
                # for p_rgh while U stays pressureInletOutletVelocity — decoupled
                # from the nonReflective flag, which forces U to waveTransmissive.
                return self._constructPrghTotalPressure()
            if prgh_form == 'entrainment':
                p0 = (self._db.getValue(xpath + '/pressureOutlet/prghEntrainmentP0')
                      if self._db.exists(xpath + '/pressureOutlet/prghEntrainmentP0') else '1e5')
                return {'type': 'prghEntrainmentPressure',
                        'p0': ('uniform', p0), 'value': ('uniform', p0)}

            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            if is_multiphase_euler():
                # Euler-Euler p_rgh outlet: static -> prghPressure; open/non-reflective
                # (atmosphere-vented) -> prghTotalPressure. Never totalPressure.
                if self._db.getValue(xpath + '/pressureOutlet/nonReflective') == 'true':
                    return self._constructPrghTotalPressure()
                return self._constructPrghPressure()
            # Single-phase gravity-driven buoyant fluid (e.g. hotRoomComfort): the
            # p_rgh static pressure outlet is prghPressure (references the buoyant
            # p split), NOT the single-phase totalPressure — which subtracts the
            # dynamic head and is inconsistent with the p_rgh formulation (the same
            # reason reverseBurner's explicit p_rgh mode uses fixedValue below).
            # Scoped tightly: only a gravity-derived buoyant fluid (mode left at 'p')
            # hits this — VoF/free-surface (waveSurface/totalPressure), multiphase
            # Euler (handled above) and the explicit p_rgh/ph_rgh modes (fixedValue,
            # below) are all excluded, so no VoF/Euler/reverseBurner case changes.
            elif (self._buoyantPressureMode not in ('p_rgh', 'ph_rgh')
                    and self._db.getValue(xpath + '/pressureOutlet/nonReflective') != 'true'):
                try:
                    from foamflow.openfoam.solver import findSolver
                    from foamflow.openfoam.v13.adapters.base import gravity_enabled
                    _multiphase_prgh = ('vof_two_phase', 'compressible_vof',
                                        'vof_multiphase', 'vof_cavitation',
                                        'drift_flux',
                                        'multiphase_euler', 'euler_euler')
                    # isothermalFluid is the free-surface solver — its p_rgh outlet
                    # is waveSurfacePressure (handled in _constructTotalPressure),
                    # NOT the single-phase buoyant prghPressure.
                    if (findSolver().physics_family not in _multiphase_prgh
                            and findSolver().solver_module != 'isothermalFluid'
                            and gravity_enabled()):
                        return self._constructPrghPressure()
                except Exception:
                    logger.exception(
                        'Single-phase buoyant p_rgh outlet detection failed; using default pressure BC.')
        if self._db.getValue(xpath + '/pressureOutlet/nonReflective') == 'true':
            t = 300
            if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
                t = float(self._db.getValue(xpath + '/pressureOutlet/backflowTotalTemperature'))
            return self._constructWaveTransmissive(xpath, t)
        elif self._db.getValue(xpath + '/pressureOutlet/pressureSpecification') == 'staticPressure':
            return self._constructFixedValue(
                self._operatingPressure + float(self._db.getValue(xpath + '/pressureOutlet/staticPressure')))
        elif (self._db.exists(xpath + '/pressureOutlet/totalPressureProfile')
              and self._db.getValue(xpath + '/pressureOutlet/totalPressureProfile') == 'temporalDistribution'):
            # Time-varying total pressure (e.g. TJunction inlet p0 ramp): emit
            # uniformTotalPressure with a p0 table from the temporal (t, v) list.
            base = xpath + '/pressureOutlet/totalPressureTemporal'
            t = self._db.getValue(base + '/t').split()
            v = self._db.getValue(base + '/v').split()
            return {
                'type': 'uniformTotalPressure',
                'p0': {
                    'type': 'table',
                    'values': [[t[i], self._operatingPressure + float(v[i])] for i in range(len(t))],
                },
            }
        else:
            p_out = self._operatingPressure + float(self._db.getValue(xpath + '/pressureOutlet/totalPressure'))
            # An explicit buoyant pressure formulation (buoyant_pressure_mode from
            # /models/pressureMode, e.g. reverseBurner) takes the gauge pressure
            # directly (fixedValue) at a pressure outlet. totalPressure subtracts
            # the dynamic head, which is inconsistent with the p_rgh split and
            # diverges — the reverseBurner reference uses fixedValue. This is
            # gated on the explicit mode so VoF/multiphase p_rgh (which reach
            # p_rgh via physics_family, not pressureMode) keep totalPressure, and
            # isothermalFluid free-surface p_rgh keeps waveSurfacePressure.
            if self._field == 'p_rgh' and self._buoyantPressureMode in ('p_rgh', 'ph_rgh'):
                return self._constructFixedValue(p_out)
            return self._constructTotalPressure(p_out)

    def _constructFreestreamPressure(self, pressure):
        return {
            'type': 'freestreamPressure',
            'freestreamValue': ('uniform', pressure)
        }

    def _constructPrghCyclicOrPlain(self, xpath):
        # Buoyant/VoF cyclic patches can carry the hydrostatic prghCyclicPressure
        # (e.g. trayedPipe top/bottom); otherwise a plain cyclic constraint. rhoInf
        # pins the pressure level and is authored on only one patch of the pair.
        if (self._field == 'p_rgh'
                and self._db.exists(xpath + '/cyclic/prghCyclicPressure')
                and self._db.getBool(xpath + '/cyclic/prghCyclicPressure')):
            data = {'type': 'prghCyclicPressure', 'patchType': 'cyclic'}
            if self._db.exists(xpath + '/cyclic/rhoInf'):
                rhoInf = self._db.getValue(xpath + '/cyclic/rhoInf').strip()
                if rhoInf:
                    data['rhoInf'] = rhoInf
            return data
        return self._constructCyclic()

    def _constructPlenumPressure(self, xpath):
        # Lumped 0-D supply-plenum chamber (helmholtzResonance). Values are stored
        # verbatim (with OpenFOAM units like [g/s]/[l]/[%]/[bar]) so the solver reads
        # the dimensioned quantity and the gate normalises both sides identically.
        base = xpath + '/plenum'
        keys = ['gamma', 'R', 'supplyMassFlowRate', 'supplyTotalTemperature',
                'plenumVolume', 'plenumDensity', 'plenumTemperature',
                'inletAreaRatio', 'inletDischargeCoefficient', 'timeScale']
        data = {'type': 'plenumPressure'}
        from PyFoam.Basics.DataStructures import Unparsed
        for k in keys:
            v = self._db.getValue(base + '/' + k)
            # A dimensioned value with a '/' in its unit ("0.1 [g/s]") gets
            # QUOTED by FoamFileGenerator, which the solver rejects reading a
            # scalar. Emit unit-tagged values as raw unquoted tokens.
            data[k] = Unparsed(v) if '[' in str(v) else v
        data['value'] = ('uniform', self._db.getValue(base + '/value'))
        return data

    def _constructFixedMean(self, xpath):
        # p outlet that fixes the patch MEAN to `meanValue` (acoustic outlet).
        return {
            'type': 'fixedMean',
            'meanValue': ('constant', self._db.getValue(xpath + '/pressureOutlet/fixedMeanValue')),
        }

    def _constructWall(self, xpath=None):
        # Wall pressure treatment. `pressureTreatment` is the current control;
        # the older `fixedFluxExtrapolatedPressure` boolean is still honoured so
        # projects saved before the enum existed behave identically.
        if xpath is not None and self._field in ('p', 'p_rgh'):
            treatment = ''
            if self._db.exists(xpath + '/wall/pressureTreatment'):
                treatment = (self._db.getValue(xpath + '/wall/pressureTreatment')
                             or '').strip()
            if not treatment and self._db.exists(
                    xpath + '/wall/fixedFluxExtrapolatedPressure') and \
                    self._db.getBool(xpath + '/wall/fixedFluxExtrapolatedPressure'):
                treatment = 'extrapolated'
            if treatment == 'extrapolated':
                return {'type': 'fixedFluxExtrapolatedPressure'}
            if treatment == 'zeroGradient':
                # What most v13 tutorials write at a wall. Identical to
                # fixedFluxPressure wherever no body force acts on the boundary,
                # and the only form the reference cases actually contain.
                return {'type': 'zeroGradient'}
        return self._constructFluxPressure()

    def _constructFluxPressure(self):
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
            if cmd.solver_module == 'shockFluid':
                return {
                    'type': 'zeroGradient'
                }
        except Exception:
            logger.exception('Failed to determine shock-fluid pressure wall behavior; using fixedFluxPressure.')
        return {
            'type': 'fixedFluxPressure',
            # Initial seed only (the solver overwrites it from the flux), but
            # the v13 tutorials ship it (depthCharge walls `value uniform 1e5`)
            # and omitting it leaves the field unseeded before the first solve.
            'value': ('uniform', self._initialValue),
        }

    def _continuousPhaseName(self):
        """OpenFOAM name of the continuous (primary) phase, or '' if unavailable."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            return MaterialDB.getOpenfoamName(RegionDB.getMaterial(self._region.rname))
        except Exception:
            return ''

    def _constructPrghPressure(self):
        # Euler-Euler static pressure outlet: the p_rgh (buoyant) split uses the
        # prghPressure BC, not the single-phase totalPressure.
        return {
            'type': 'prghPressure',
            'p': self._initialValueByTime(),
            'value': self._initialValueByTime()
        }

    def _constructPrghTotalPressure(self):
        # Open / atmosphere-vented Euler-Euler outlet: prghTotalPressure references
        # the continuous phase's U/phi/rho (see tutorial_presets.yaml).
        res = {
            'type': 'prghTotalPressure',
            'p0': self._initialValueByTime(),
            'value': self._initialValueByTime()
        }
        cont = self._continuousPhaseName()
        if cont:
            res['U'] = f'U.{cont}'
            res['phi'] = f'phi.{cont}'
            res['rho'] = f'rho.{cont}'
        return res

    def _constructInterfacePressure(self, spec):
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructFluxPressure()
        else:
            return self._constructCyclicAMI()

    def _constructPorousBafflePressure(self, xpath):
        return {
            'type': 'porousBafflePressure',
            'patchType': 'cyclic',
            'D': self._db.getValue(xpath + '/darcyCoefficient'),
            'I': self._db.getValue(xpath + '/inertialCoefficient'),
            'length': self._db.getValue(xpath + '/porousMediaThickness'),
            'value': self._initialValueByTime()
        }

    def _cyclicPatchIsOwner(self, bcid):
        """True when this side of a cyclic pair is the one OpenFOAM asks.

        fanPressureJump reads its jump data only `if (cyclicPatch().owner())`
        — the neighbour side takes none, which is why TJunctionFan states the
        table on fan0 and leaves fan1 bare. Ownership follows the patch order
        in the mesh, so the pair's first patch is the owner.
        """
        partner = BoundaryDB.getCoupledBoundary(str(bcid))
        if not partner or str(partner) == '0':
            return True
        order = [str(b[0]) for b in self._region.boundaries]
        try:
            return order.index(str(bcid)) < order.index(str(partner))
        except ValueError:
            return True

    def _constructFan(self, xpath, bcid):
        # The neighbour half of the pair carries the type and nothing else.
        if not self._cyclicPatchIsOwner(bcid):
            return {
                'type': 'fanPressureJump',
                'patchType': 'cyclic',
            }

        _spec = xpath + '/fan/jumpSpecification'
        if self._db.exists(_spec) and self._db.getValue(_spec) == 'constantJump':
            # `jumpTable` is fanPressureJump's backwards-compatibility path: a
            # Function1 of the local velocity, which a zero-order polynomial
            # makes a constant. Emitted as the tutorials write it, with the
            # `jump` field seeded at zero.
            _jump = 0.0
            _jx = xpath + '/fan/pressureJump'
            if self._db.exists(_jx):
                try:
                    _jump = float(self._db.getValue(_jx))
                except (TypeError, ValueError):
                    pass
            return {
                'type': 'fanPressureJump',
                'patchType': 'cyclic',
                'jump': ('uniform', 0),
                'jumpTable': {
                    'type': 'polynomial',
                    'coeffs': [_jump],
                },
            }

        fanCurveFileName = f'fanCurve_{bcid}'
        self._writeFanCurveFile(fanCurveFileName, xpath)

        # `fan` does NOT exist in OpenFOAM 13: the only registered fan patch
        # fields are `fanPressureJump` and `fanPressure` (verified against
        # /opt/openfoam13/src — fanFvPatchField survives only as a name in
        # fanPressureJump's own documentation, as the class it replaced). A case
        # using the GUI's Fan boundary therefore aborted with "Unknown patchField
        # type fan" before the first time step.
        #
        # fanPressureJump takes the jump as a Function1 of the total volumetric
        # flow rate through the patch under `fanCurve` — which is exactly what
        # the GUI's fan curve is. (`jumpTable` is its backwards-compatibility
        # mode, where the jump is a function of local velocity instead.)
        return {
            'type': 'fanPressureJump',
            'patchType': 'cyclic',
            'fanCurve': {
                'type': 'table',
                'file': f'constant/{fanCurveFileName}',
                'outOfBounds': 'clamp'
            },
            'value': self._initialValueByTime()
        }

    def _constructFanPressure(self, xpath, bcid, direction):
        fanCurveFileName = f'fanCurve_{bcid}'
        self._writeFanCurveFile(fanCurveFileName, xpath)

        p0 = self._operatingPressure + float(self._db.getValue(xpath + '/pressure'))
        return {
            'type': 'fanPressure',
            'direction': direction.value,
            'fanCurve': {
                'type': 'table',
                'file': f'constant/{fanCurveFileName}',
                'outOfBounds': 'clamp'
            },
            'p0': ('uniform', p0),
            'value': self._initialValueByTime()
        }

    def _writeFanCurveFile(self, fileName, xpath):
        fanCurveName = UUID(self._db.getValue(xpath + '/fanCurveName'))
        fanCurve = None
        if fanCurveName.int != 0:
            df = Project.instance().fileDB().getDataFrame(uuidToNnstr(fanCurveName))
            if df is None:
                raise ValueError(f'Fan curve data is missing for {fileName}.')

            if self._db.getBool(xpath + '/fan/reverseDirection'):
                df.iloc[:, 1:] = -df.iloc[:, 1:]

            fanCurve = df.values.tolist()
            if len(fanCurve) == 0:
                raise ValueError(f'Fan curve data is empty for {fileName}.')

            if len(fanCurve[0]) > 2:  # if it includes vector value
                fanCurve = [[row[0], row[1:]] for row in fanCurve]

        if fanCurve is None:
            raise ValueError(f'Fan curve data is missing for {fileName}.')

        path = FileSystem.constantPath() / fileName
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w') as f:
            f.write(str(FoamFileGenerator(fanCurve)))

#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum; from foamflow.openfoam.generation_report import writer_fault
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
    BoundaryType.INTERFACE:             'cyclic',  # v13 has no cyclicAMI (FF-P006 F4)
    BoundaryType.EMPTY:                 'empty',
    BoundaryType.CYCLIC:                'cyclic',

    BoundaryType.NON_CONFORMAL_CYCLIC: 'nonConformalCyclic',
    BoundaryType.NON_CONFORMAL_ERROR:  'nonConformalError',
    BoundaryType.WEDGE:                 'wedge',
}


def _patchName(db, xpath):
    try:
        return db.getValue(xpath + '/name')
    except Exception:
        return xpath


def _refuseWaveTransmissive(db, xpath):
    """FF-P006 b9-2 F1: never write waveTransmissive where v13 aborts on it.

    Refused rather than replaced: a case that quietly solves a different
    boundary condition is worse than one that stops (the FF-0097 rule).
    """
    from foamflow.openfoam.v13.bc_admissibility import waveTransmissiveBlocker
    why = waveTransmissiveBlocker(db)
    if why:
        raise ValueError(
            f'Boundary "{_patchName(db, xpath)}": {why} '
            'Clear the non-reflecting option on this boundary.')


def _refuseTotalHydrostatic(db, xpath):
    """FF-P006 b9-2 F2: never write prghTotalHydrostaticPressure without ph_rgh.

    ph_rgh exists only in the isothermalFluid family (bc_admissibility.py).
    Refused rather than replaced, by the same rule as waveTransmissive.
    """
    from foamflow.openfoam.v13.bc_admissibility import totalHydrostaticBlocker
    why = totalHydrostaticBlocker()
    if why:
        raise ValueError(
            f'Boundary "{_patchName(db, xpath)}": {why} '
            'Choose another Outlet Pressure Form.')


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
            except Exception as exc:
                writer_fault('p.__init__', exc); logger.exception(
                    'Failed to apply OpenFOAM v13 pressure dimensions for %s; using default dimensions.', field)

    def build0(self):
        self._data = None

        initialGaugePressure = float(
            self._db.getValue(f'{RegionDB.getXPath(self._region.rname)}/initialization/initialValues/pressure'))

        # T8-S2 D7: one rule decides p vs p_rgh for every writer
        # (v13/pressure_formulation.py, read through solver.usePrgh()).
        # It used to be re-decided here: the stored p_rgh/ph_rgh mode forced
        # True even when usePrgh() said p (a stale buoyancyForce toggle), and
        # multicomponentFluid / XiFluid were downgraded to p even with gravity,
        # while usePrgh() kept True -- so the p patches were written
        # `calculated` with no 0/p_rgh and v13 stopped with "cannot be called
        # for a calculatedFvPatchField ... of field p" (P-2, SP-003).
        # v13 truth: buoyancy.C:99-112 (buoyant iff 0/p_rgh exists);
        # isothermalFluid.H:101-105 owns the optional buoyancy, and
        # fluid, multicomponentFluid (multicomponentFluid.H:77) and XiFluid
        # (XiFluid.H:143) derive from isothermalFluid, so all four take the
        # gravity rule; incompressibleFluid, shockFluid,
        # incompressibleDenseParticleFluid and the film modules have no
        # p_rgh. The precedence is written once in that module:
        #   module without p_rgh -> p; VoF/Euler/driftFlux -> p_rgh;
        #   explicit p_rgh/ph_rgh -> that; buoyancyForce toggle -> p (+fvModel);
        #   gravity -> p_rgh; else p.
        # For multiRegion CHT the top-level family stands for the regions'
        # fluid / multicomponentFluid modules (the same gravity rule).
        try:
            self._usePrgh = usePrgh(self._region.rname)
        except Exception as exc:  # noqa: BLE001 - usePrgh() records its own fallback
            writer_fault('p.build0', exc); logger.exception('Failed to determine OpenFOAM v13 p_rgh pressure behavior; using generic solver rules.')
            self._usePrgh = False
        # (end of the T8-S2 D7 block; the operating-pressure rule follows)


        if not GeneralDB.isCompressible() and not _densityFollowsAbsolutePressure(self):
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

        self._kinematicRho = _kinematicDensity(self)  # FA-A21-3
        self._initialValue = self._pa(initialGaugePressure + self._operatingPressure)

        forceCalculatedType = False
        if self._field == 'p' and self._usePrgh:  # "p" field is calculated internally by the solver
            forceCalculatedType = True

        self._data = {
            'dimensions': self.dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(forceCalculatedType)
        }

        return self

    def _pa(self, value):
        """FA-A21-3: a pressure in Pa in the units of this field.

        On a kinematic-pressure module p is p/rho [0 2 -2]
        (tutorials/incompressibleFluid/pitzDaily/0/p:16;
        totalPressureFvPatchScalarField.H:106), so a value in Pa is divided by
        the density physicalProperties carries. Elsewhere it is unchanged."""
        rho = getattr(self, '_kinematicRho', None)
        if not rho:
            return value
        return float(value) / rho

    def _constructBoundaryField(self, forceCalculatedType):
        field = {}
        from foamflow.coredb.models_db import ModelsDB
        # FF-0101: is_film_region_solver import removed (no longer used here)
        params = ModelsDB.getFilmParams()
        # Film-BC branch must apply ONLY to the film region; in a coupled case
        # is_film_region_solver() is globally True, so the primary/solid region
        # must be excluded (else its p defaults via the film branch).
        # FF-0101: asked positively -- "is this the FILM region" -- rather
        # than "any region but the one named primary" (see
        # ModelsDB.isFilmRegion for how the old form misfired).
        is_film_region = ModelsDB.isFilmRegion(self._region.rname, params)

        for boundaryModel in BoundaryService.getBoundariesIn(self._region.rname):
            bcid = boundaryModel.boundary.bcid
            name = boundaryModel.boundary.name
            type_ = BoundaryDB.getBoundaryType(bcid)
            from foamflow.coredb.boundary_db import FIELD_TYPE_ALIASES  # FA-RF3-6: Mapped writes a velocity inlet's p
            type_ = BoundaryType(FIELD_TYPE_ALIASES.get(type_.value, type_.value))

            if is_film_region and _constraint_entry(self, bcid, type_) is None:
                film_bc = ModelsDB.getFilmBoundary(bcid)
                p_type = film_bc.get('p', 'zeroGradient')
                if p_type in ('mappedPressure', 'mappedFilmPressure'):
                    # BFS-001: `mappedField` is not a v13 patch field; every film
                    # tutorial uses mappedFilmPressure (mappedFilmPressureFvPatchScalarField.H:58),
                    # which takes only `value` (multiRegion/film/*/0/film/p).
                    field[name] = {
                        'type': 'mappedFilmPressure',
                        'value': '$internalField',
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
                        _refuseWaveTransmissive(self._db, xpath)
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
                        field[name] = self._constructWaveTransmissive(xpath, _t, gammaBase=_ip.rsplit('/', 1)[0])
                        continue

                if self._field == 'p_rgh' and type_ in (
                        BoundaryType.VELOCITY_INLET, BoundaryType.FLOW_RATE_INLET,
                        BoundaryType.ABL_INLET, BoundaryType.FLOW_RATE_OUTLET, BoundaryType.WAVE):  # GG-316: v13 incompressibleVoF/wave, DTCHullWave inlet; PF-22: fluid/stackPlume inletWind, VoFToFilm/VoF bottom (open channel: zeroGradient, parshallFlume, weirOverflow, DTCHull)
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
                    BoundaryType.OPEN_CHANNEL_OUTLET:   (lambda: self._constructOpenChannelOutletP(xpath)),
                    BoundaryType.PLENUM:                (lambda: self._constructPlenumPressure(xpath)),
                    BoundaryType.WAVE:                  (lambda: {'type': 'fixedFluxExtrapolatedPressure'}),
                    BoundaryType.OUTFLOW:               (lambda: self._constructOutflowP(xpath)),
                    BoundaryType.FREE_STREAM:           (lambda: _freestreamPressureOfPhase(self, self._pa(self._operatingPressure + float(self._db.getValue(xpath + '/freeStream/pressure'))), xpath)),  # AB1.C2-FIX2 F1


                    BoundaryType.SUPERSONIC_INFLOW:     (lambda: _supersonicInflowPressure(self, xpath)),  # FA-RF2-1 absolute pInf; FF-H1325 p_rgh gauge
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

                    BoundaryType.NON_CONFORMAL_CYCLIC: (lambda: self._constructNonConformalCyclic()),
                    BoundaryType.WEDGE:                 (lambda: self._constructWedge())
                }.get(type_, lambda: None)()

        return field

    def _waveDdtOk(self):
        if not GeneralDB.isTimeTransient():
            return False
        try:
            scheme = self._db.getValue('/numericalConditions/discretizationSchemes/time')
        except (LookupError, ValueError, TypeError):
            scheme = ''
        return scheme != 'localEuler'

    def _constructTotalPressure(self, pressure, free_surface=False):  # OD-x2 (FF-H1361): free_surface = the explicit Free-surface outlet form only
        if self._field == 'p_rgh':
            try:
                from foamflow.openfoam.solver import findSolver
                cmd = findSolver(getattr(getattr(self, '_region', None), 'rname', None))
                if free_surface and cmd and cmd.solver_module == 'isothermalFluid' and potentialFreeSurface(getattr(getattr(self, '_region', None), 'rname', '')):  # FF-H1327; OD-x2 FF-H1361
                    from foamflow.openfoam.v13.adapters.base import gravity_enabled
                    if gravity_enabled() and self._waveDdtOk():  # FA-RF3-11: Euler / CrankNicolson / backward ddt only (waveSurfacePressureFvPatchScalarField.C:43-47, :192-197)
                        # FA-A74-2: a fixedValue field, value is required
                        # (waveSurfacePressureFvPatchScalarField.C:60; fixedValueFvPatchField.H:92;
                        # potentialFreeSurfaceOscillatingBox/0/p_rgh:26-27).
                        return {
                            'type': 'waveSurfacePressure',
                            'value': self._initialValueByTime(),
                        }
            except Exception as exc:
                writer_fault('p._constructTotalPressure', exc); logger.debug('solver probe failed; keeping totalPressure for '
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
            except Exception as exc:
                writer_fault('p._constructTotalPressure', exc); logger.exception(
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
        _p = self._pa(self._operatingPressure + float(self._db.getValue(xpath + '/pressureInlet/pressure')))
        _spec = xpath + '/pressureInlet/pressureSpecification'
        if self._db.exists(_spec) and (self._db.getValue(_spec) or '').strip() == 'staticPressure':
            return self._constructFixedValue(_p)
        res = self._constructTotalPressure(_p)
        if self._field == 'p_rgh' and res.get('type') == 'totalPressure':
            # GG-230: p_rgh takes prghTotalPressure (ballValve/0/p_rgh inlet; 39
            # v13 tutorial p_rgh files to parshallFlume's one totalPressure).
            res = {'type': 'prghTotalPressure', 'p0': ('uniform', _p), 'value': ('uniform', _p)}
            cont = self._continuousPhaseName()
            if cont and _perPhaseNamesRegistered(self):
                res.update({'U': f'U.{cont}', 'phi': f'phi.{cont}', 'rho': f'rho.{cont}'})
        return res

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
            if self._field == 'p' and getattr(self, '_kinematicRho', None):
                p0 = self._pa(p0)
            if self._field == 'p_rgh':
                return {'type': 'prghEntrainmentPressure', 'p0': ('uniform', p0)}
            return {
                'type': 'entrainmentPressure', 'rho': 'rho', 'psi': 'none', 'gamma': '1',
                'p0': ('uniform', p0), 'value': ('uniform', p0),
            }
        _formed = self._constructStepEOutletForm(xpath)
        if _formed is not None:
            return _formed
        # GG-460..466 / GG-822: the outlet form Entrainment applies to p too
        # (multicomponentFluid/SandiaD_LTS/0/p, incompressibleFluid/
        # simpleRushtonMRF/0/p.orig). p0 is in the p field's own units
        # (entrainmentPressureFvPatchScalarField.H: p_p = p_0 - 0.5|Un|^2), so
        # it is what totalPressure's p0 would get here: operating pressure +
        # the outlet pressure. A buoyant case never reaches this for p (its p
        # is calculated); its p_rgh takes prghEntrainmentPressure below.
        if (self._field == 'p'
                and self._db.exists(xpath + '/pressureOutlet/prghForm')
                and self._db.getValue(xpath + '/pressureOutlet/prghForm') == 'entrainment'):
            spec = ('staticPressure'
                    if self._db.getValue(xpath + '/pressureOutlet/pressureSpecification') == 'staticPressure'
                    else 'totalPressure')
            p0 = self._pa(self._operatingPressure + float(self._db.getValue(xpath + '/pressureOutlet/' + spec)))
            return {'type': 'entrainmentPressure',
                    'p0': ('uniform', p0), 'value': ('uniform', p0)}
        if self._field == 'p_rgh':
            # Explicit buoyant pressure-outlet form (Buoyant pressure form picker):
            # takes precedence over the auto-detected prgh/prghTotal choice.
            prgh_form = (self._db.getValue(xpath + '/pressureOutlet/prghForm')
                         if self._db.exists(xpath + '/pressureOutlet/prghForm') else '')
            if prgh_form == 'totalHydrostatic':
                _refuseTotalHydrostatic(self._db, xpath)
                return {'type': 'prghTotalHydrostaticPressure', 'value': ('uniform', '0')}
            if prgh_form == 'total' and self._prghTemporalP0(xpath) is not None:
                # GAP-V03-44: a time-varying total pressure on p_rgh is
                # prghUniformTotalPressure, p0 a Function1 of time
                # (PrghPressure/prghPressureFvPatchScalarFields.C:41,
                # uniformTotalPressureFvPatchScalarField.C:43-56).
                res = self._constructPrghTotalPressure(xpath)
                res['type'] = 'prghUniformTotalPressure'
                res['p0'] = self._prghTemporalP0(xpath)
                return res
            if prgh_form == 'total':
                # Open total-pressure outlet (trickle-bed 'top'): prghTotalPressure
                # for p_rgh while U stays pressureInletOutletVelocity — decoupled
                # from the nonReflective flag, which forces U to waveTransmissive.
                return self._constructPrghTotalPressure(xpath)
            if prgh_form == 'entrainment':
                p0 = (self._db.getValue(xpath + '/pressureOutlet/prghEntrainmentP0')
                      if self._db.exists(xpath + '/pressureOutlet/prghEntrainmentP0') else '1e5')
                return {'type': 'prghEntrainmentPressure',
                        'p0': ('uniform', p0), 'value': ('uniform', p0)}

            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            if is_multiphase_euler(rname=self._region.rname):
                # Euler-Euler p_rgh outlet: static -> prghPressure; open/non-reflective
                # (atmosphere-vented) -> prghTotalPressure. Never totalPressure.
                if self._db.getValue(xpath + '/pressureOutlet/nonReflective') == 'true':
                    return self._constructPrghTotalPressure(xpath)
                return self._constructPrghPressure(xpath)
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
                    # OD-x2 (FF-H1361): an isothermalFluid outlet is prghPressure too; the
                    # free surface (waveSurfacePressure) is written only for the explicit
                    # Free-surface form (_constructStepEOutletForm, returned above).
                    if (findSolver(self._region.rname).physics_family not in _multiphase_prgh
                            and not _freeSurfaceForm(self, xpath)  # OD-x2 (FF-H1361): isothermalFluid takes prghPressure too; the free surface is the explicit form
                            and gravity_enabled()):
                        return self._constructPrghPressure(xpath)
                except Exception as exc:
                    writer_fault('p._constructPressureOutletP', exc); logger.exception(
                        'Single-phase buoyant p_rgh outlet detection failed; using default pressure BC.')
        if self._db.getValue(xpath + '/pressureOutlet/nonReflective') == 'true':
            _refuseWaveTransmissive(self._db, xpath)
            t = 300
            if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
                t = float(self._db.getValue(xpath + '/pressureOutlet/backflowTotalTemperature'))
            return self._withWaveInfinity(xpath, self._constructWaveTransmissive(xpath, t, gammaBase=xpath + '/pressureOutlet'))
        elif self._db.getValue(xpath + '/pressureOutlet/pressureSpecification') == 'staticPressure':
            return self._constructFixedValue(
                self._pa(self._operatingPressure + float(self._db.getValue(xpath + '/pressureOutlet/staticPressure'))))
        elif (self._db.exists(xpath + '/pressureOutlet/totalPressureProfile')
              and self._db.getValue(xpath + '/pressureOutlet/totalPressureProfile') == 'temporalDistribution'):
            # Time-varying total pressure (e.g. TJunction inlet p0 ramp): emit
            # uniformTotalPressure with a p0 table from the temporal (t, v) list.
            base = xpath + '/pressureOutlet/totalPressureTemporal'
            t = self._db.getValue(base + '/t').split()
            v = self._db.getValue(base + '/v').split(); _refuseBadTable(self._db, xpath, t, v)  # noqa: E702; FA-A78-18
            return {
                'type': 'uniformTotalPressure',
                'p0': {
                    'type': 'table',
                    'values': [[t[i], self._pa(self._operatingPressure + float(v[i]))] for i in range(len(t))],
                },
            }
        else:
            p_out = self._pa(self._operatingPressure + float(self._db.getValue(xpath + '/pressureOutlet/totalPressure')))
            # An explicit buoyant pressure formulation (buoyant_pressure_mode from
            # /models/pressureMode, e.g. reverseBurner) takes the gauge pressure
            # directly (fixedValue) at a pressure outlet. totalPressure subtracts
            # the dynamic head, which is inconsistent with the p_rgh split and
            # diverges — the reverseBurner reference uses fixedValue. This is
            # gated on the explicit mode so VoF/multiphase p_rgh (which reach
            # p_rgh via physics_family, not pressureMode) keep totalPressure, and
            # the explicit Free-surface form keeps waveSurfacePressure (OD-x2).
            if self._field == 'p_rgh' and self._buoyantPressureMode in ('p_rgh', 'ph_rgh'):
                return self._constructFixedValue(p_out)
            return self._constructTotalPressure(p_out)

    def _constructFreestreamPressure(self, pressure, xpath=None):
        from foamflow.openfoam.boundary_conditions import gbcs_thermal
        return gbcs_thermal.apply_freestream_pressure({
            'type': 'freestreamPressure',
            'freestreamValue': ('uniform', pressure)
        }, self._db, xpath)

    def _constructPrghCyclicOrPlain(self, xpath):
        # Buoyant/VoF cyclic patches can carry the hydrostatic prghCyclicPressure
        # (e.g. trayedPipe top/bottom); otherwise a plain cyclic constraint. rhoInf
        # pins the pressure level and is authored on only one patch of the pair.
        # FA-A73-9: v13 looks rhoInf up with no default on the owner patch
        # (prghCyclicPressureFvPatchScalarField.C:48-53), and which half owns depends
        # on the mesh order, so the pair is read as one: the switch and rhoInf of
        # either half are written on both halves (trayedPipe/0/p_rgh:32-40).
        def _side(xp):
            on = (self._db.exists(xp + '/cyclic/prghCyclicPressure')
                  and self._db.getBool(xp + '/cyclic/prghCyclicPressure'))
            rho = (self._db.getValue(xp + '/cyclic/rhoInf').strip()
                   if self._db.exists(xp + '/cyclic/rhoInf') else '')
            return on, rho
        if self._field == 'p_rgh':
            on, rhoInf = _side(xpath)
            partner = (self._db.getValue(xpath + '/coupledBoundary')
                       if self._db.exists(xpath + '/coupledBoundary') else '0')
            if partner and str(partner) != '0':
                p_on, p_rho = _side(BoundaryDB.getXPath(partner))
                on = on or p_on
                rhoInf = rhoInf or p_rho
            if on:
                if not rhoInf:
                    raise ValueError(
                        f'Cyclic patch "{self._db.getValue(xpath + "/name")}": Hydrostatic Cyclic '
                        f'Pressure needs rhoInf (prghCyclicPressure reads it with no default). '
                        f'Enter rhoInf in the cyclic dialog.')
                return {'type': 'prghCyclicPressure', 'patchType': 'cyclic', 'rhoInf': rhoInf}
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
            'meanValue': ('constant', self._pa(self._db.getValue(xpath + '/pressureOutlet/fixedMeanValue'))
                          if getattr(self, '_kinematicRho', None)
                          else self._db.getValue(xpath + '/pressureOutlet/fixedMeanValue')),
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
            cmd = findSolver(self._region.rname)
            if cmd.solver_module == 'shockFluid':
                return {
                    'type': 'zeroGradient'
                }
        except Exception as exc:
            writer_fault('p._constructFluxPressure', exc); logger.exception('Failed to determine shock-fluid pressure wall behavior; using fixedFluxPressure.')
        return {
            'type': 'fixedFluxPressure',
            # No `value`: v13 reads value and gradient both-or-neither
            # (fixedFluxPressureFvPatchScalarField.C:44-58), so a lone value is
            # discarded and the patch seeded from the internal field anyway.
            # Never add a `gradient` to "fix" that: it feeds a fake wall flux.
        }

    def _continuousPhaseName(self):
        """OpenFOAM name of the continuous (primary) phase, or '' if unavailable."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            return MaterialDB.getOpenfoamName(RegionDB.getMaterial(self._region.rname))
        except Exception as exc:
            writer_fault('p._continuousPhaseName', exc); return ''

    def _constructPrghPressure(self, xpath=None):
        # Euler-Euler static pressure outlet: the p_rgh (buoyant) split uses the
        # prghPressure BC, not the single-phase totalPressure.
        # FA-RF2-2: `p` is the outlet pressure the user stated, in the p_rgh
        # field's own convention (PrghPressureFvPatchScalarField.C:103-106,
        # hotRoomComfort/0/p_rgh outlet).
        _p = self._prghOutletPressure(xpath)
        return {
            'type': 'prghPressure',
            'p': ('uniform', _p) if _p is not None else self._initialValueByTime(),
            'value': self._initialValueByTime()
        }

    def _prghOutletPressure(self, xpath):
        """FA-RF2-2: operating + the stated outlet pressure (static or total), or None."""
        if not xpath:
            return None
        base = xpath + '/pressureOutlet/'
        try:
            spec = self._db.getValue(base + 'pressureSpecification')
            leaf = 'staticPressure' if spec == 'staticPressure' else 'totalPressure'
            if not self._db.exists(base + leaf):
                return None
            return self._operatingPressure + float(self._db.getValue(base + leaf))
        except (LookupError, ValueError, TypeError):
            return None

    def _withWaveInfinity(self, xpath, bc):
        """GG-012: the far-field relaxation of advective / waveTransmissive.

        advectiveFvPatchField.C:67-80 reads ``lInf`` (optional, must not be
        negative) and, when it is given, requires ``fieldInf``; the relaxation
        toward fieldInf acts only for lInf > 0 (:183, :309-312 write both back
        together). forwardStep and prism state fieldInf 1 / lInf 3, nacaAirfoil
        1e5 / 1. Both come from the Pressure Outlet dialog; absent or blank lInf
        keeps today's output. Only the pressure field takes them.
        """
        if self._field != 'p':
            return bc
        base = xpath + '/pressureOutlet/'

        def text(tag):
            return str(self._db.getValue(base + tag) or '').strip() if self._db.exists(base + tag) else ''
        lInf, fieldInf = text('lInf'), text('fieldInf')
        if not lInf:
            return bc
        if not fieldInf:
            logger.warning('pressure outlet lInf %s given without fieldInf; v13 needs both, writing neither', lInf)
            return bc
        out = {}
        for key, val in bc.items():
            if key == 'value':
                out['fieldInf'] = fieldInf
                out['lInf'] = lInf
            out[key] = val
        out.setdefault('fieldInf', fieldInf)
        out.setdefault('lInf', lInf)
        return out

    def _constructPrghTotalPressure(self, xpath=None):
        # Open / atmosphere-vented Euler-Euler outlet: prghTotalPressure references
        # the continuous phase's U/phi/rho (see tutorial_presets.yaml).
        _p = self._prghOutletPressure(xpath)  # FA-RF2-2: the stated outlet pressure
        res = {
            'type': 'prghTotalPressure',
            'p0': ('uniform', _p) if _p is not None else self._initialValueByTime(),
            'value': self._initialValueByTime()
        }
        cont = _ventedPhaseName(self, xpath) or self._continuousPhaseName()
        if cont and _perPhaseNamesRegistered(self):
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
            # FA-A74-1: fixedJump with jumpRequired reads `jump` on the owner side with
            # no default (fixedJumpFvPatchField.C:58-63); the tutorial writes it on both
            # halves (damBreakPorousBaffle/system/createBafflesDict:44).
            'jump': ('uniform', 0),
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
            return self._withFanReverse(xpath, {
                'type': 'fanPressureJump',
                'patchType': 'cyclic',
                'jump': ('uniform', 0),
                'jumpTable': {
                    'type': 'polynomial',
                    'coeffs': [self._pa(_jump)],
                },
            })

        fanCurveFileName = f'fanCurve_{bcid}'
        # The curve is written as drawn; the direction goes to `reverse`
        # (see _withFanReverse), never into the curve's sign.
        self._writeFanCurveFile(fanCurveFileName, xpath, negateForReverse=False)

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
        return self._withFanReverse(xpath, {
            'type': 'fanPressureJump',
            'patchType': 'cyclic',
            'fanCurve': {
                'type': 'table',
                'file': f'constant/{fanCurveFileName}',
                'outOfBounds': 'clamp'
            },
            'value': self._initialValueByTime()
        })

    def _withFanReverse(self, xpath, entry):
        # v13 fanPressureJump reads `reverse` (fanPressureJumpFvPatchScalarField.C:55)
        # and applies it as a sign: jump = sign*max(fanCurve(max(sign*Q, 0)), 0)
        # (.C:133,165; .C:197 for jumpTable). Negating the curve instead, as
        # this writer used to, makes every tabulated jump <= 0, which the
        # max(.., 0) clips to zero: a reversed fan produced no jump at all.
        if self._db.getBool(xpath + '/fan/reverseDirection'):
            entry['reverse'] = 'true'
        return entry

    def _constructFanPressure(self, xpath, bcid, direction):
        fanCurveFileName = f'fanCurve_{bcid}'
        self._writeFanCurveFile(fanCurveFileName, xpath)

        p0 = self._pa(self._operatingPressure + float(self._db.getValue(xpath + '/pressure')))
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

    def _writeFanCurveFile(self, fileName, xpath, negateForReverse=True):
        fanCurveName = UUID(self._db.getValue(xpath + '/fanCurveName'))
        fanCurve = None
        if fanCurveName.int != 0:
            df = Project.instance().fileDB().getDataFrame(uuidToNnstr(fanCurveName))
            if df is None:
                raise ValueError(f'Fan curve data is missing for {fileName}. OpenFOAM v13 reads the fan pressure rise from that table (fanPressure, totalPressure p0). Enter the curve with Edit Fan Curve on the fan boundary condition (Setup > Boundary Conditions) and save it.')  # SP-012: reason and fix

            if negateForReverse and self._db.getBool(xpath + '/fan/reverseDirection'):
                df.iloc[:, 1:] = -df.iloc[:, 1:]
            if getattr(self, '_kinematicRho', None):  # FA-A21-3: the curve's pressure in p's units
                df.iloc[:, 1:] = df.iloc[:, 1:] / self._kinematicRho

            fanCurve = df.values.tolist()
            if len(fanCurve) == 0:
                raise ValueError(f'Fan curve data is empty for {fileName}. OpenFOAM v13 reads the fan pressure rise from that table (fanPressure, totalPressure p0). Enter the curve with Edit Fan Curve on the fan boundary condition (Setup > Boundary Conditions) and save it.')  # SP-012: reason and fix

            if len(fanCurve[0]) > 2:  # if it includes vector value
                fanCurve = [[row[0], row[1:]] for row in fanCurve]

        if fanCurve is None:
            raise ValueError(f'Fan curve data is missing for {fileName}. OpenFOAM v13 reads the fan pressure rise from that table (fanPressure, totalPressure p0). Enter the curve with Edit Fan Curve on the fan boundary condition (Setup > Boundary Conditions) and save it.')  # SP-012: reason and fix

        path = FileSystem.constantPath() / fileName
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w') as f:
            f.write(str(FoamFileGenerator(fanCurve)))


def _kinematicDensity(bc):
    """FA-A21-3: the density that turns Pa into the kinematic `p`, else None.

    Only the `p` field of a kinematic-pressure module (case_density.py's
    KINEMATIC_PRESSURE_MODULES) is p/rho. The density is the one
    physicalProperties writes (physical_properties.py: case_density), so the
    written p and nu = mu/rho agree."""
    if bc._field != 'p':
        return None
    from foamflow.openfoam.function_objects.case_density import isKinematicPressureModule
    if not isKinematicPressureModule():
        return None
    from foamflow.openfoam.constant.case_density import case_density
    rho = float(case_density(bc._db, bc._region.rname, RegionDB.getMaterial(bc._region.rname)))
    if rho <= 0:
        raise ValueError(f'Region "{bc._region.rname}": the material density is {rho}; '
                         'a kinematic pressure (p/rho) cannot be written.')
    return rho


def _perPhaseNamesRegistered(bc):
    """True only where the solver registers U.<phase>/phi.<phase>/rho.<phase>.

    prghTotalPressure reads U, phi and rho by name, defaulting to the mixture
    "U", "phi", "rho" (v13 totalPressureFvPatchScalarField.C and
    PrghPressureFvPatchScalarField.C, lookupOrDefault). Only multiphaseEuler
    registers per-phase fields; the VoF family (VoFSolver.C registers "U" and
    "phi", every VoF mixture registers "rho") does not, so a per-phase name
    there aborts the first p_rgh update with "request for surfaceScalarField
    phi.<phase> ... failed" (test_152_wave, test_124_damBreak4phaseFineLaminar).
    Every v13 VoF/multiRegion/multicomponentFluid tutorial writes no U/phi/rho
    on this patch; every multiphaseEuler one names the continuous phase.
    """
    if bc._perPhasePhiExists():
        return True
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    return is_multiphase_euler(rname=bc._region.rname)


# FF-H1145 re-drive (2026-10-18). `build0` zeroed the operating pressure on
# the flow-type flag alone. With energy on, an "incompressible" project still
# resolves to the `fluid` module, whose thermo is the region material's, and
# a perfectGas or PengRobinsonGas material makes rho a function of ABSOLUTE p:
# a gauge 0 there gives rho = 0 and fluidThermo::nu() = mu/rho aborts with a
# floating-point exception in the kEpsilon constructor (carrier
# test_61_hotRadiationRoomFvDOM, GeneralPage.flowType=incompressible). The
# kinematic-pressure modules (incompressibleFluid, the VoF family) write no
# such thermo and keep the gauge value.
_ABSOLUTE_PRESSURE_EOS = ('perfectGas', 'PengRobinsonGas')
_THERMO_FLUID_MODULES = ('fluid', 'isothermalFluid', 'multicomponentFluid')  # SP-008: multicomponentFluid's thermo too (perfectGasI.H:59-61 rho = p/(R T))


def _densityFollowsAbsolutePressure(bc):
    try:
        from foamflow.openfoam.solver import findSolver
        if findSolver(bc._region.rname).solver_module not in _THERMO_FLUID_MODULES:
            return False
        from foamflow.coredb.material_db import MaterialDB
        mid = RegionDB.getMaterial(bc._region.rname)
        path = MaterialDB.getXPath(mid) + '/density/specification'
        return (_buoyantPressureIsAbsolute(bc) or bc._db.exists(path)
                and bc._db.getValue(path) in _ABSOLUTE_PRESSURE_EOS)
    except Exception as exc:
        writer_fault('p._densityFollowsAbsolutePressure', exc); logger.exception('Failed to decide whether %s needs absolute pressure.',
                         bc._field)
        return False


def _ventedPhaseName(bc, xpath) -> str:
    """The phase that fills a vented Euler outlet (R2-fix C, LWB-110).

    prghTotalPressure takes U/phi/rho of the phase leaving through the patch.
    The region primary (the liquid in bubbleColumn*) is wrong there: the
    tutorials vent the gas (bubbleColumnLaminar outlet: U.air phi.air
    rho.air), and with the liquid's fields the run FPEs in Schiller-Naumann.
    The patch's own volume fractions decide when authored; otherwise the
    first gas phase of the region; '' leaves the caller's fallback.
    """
    try:
        from foamflow.coredb.region_db import RegionDB
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.base.material.material import Phase
        rname = bc._region.rname
        primary = RegionDB.getMaterial(rname)
        secondaries = list(RegionDB.getSecondaryMaterials(rname) or [])
        if not secondaries:
            return ''
        if xpath:
            fractions = {}
            for mid in secondaries:
                fxp = f'{xpath}/volumeFractions/volumeFraction[material="{mid}"]/fraction'
                if bc._db.exists(fxp):
                    fractions[mid] = float(bc._db.getValue(fxp))
            if fractions:
                fractions[primary] = 1.0 - sum(fractions.values())
                best = max(fractions, key=fractions.get)
                if fractions[best] > 0.5:
                    return MaterialDB.getOpenfoamName(best)
        for mid in [primary] + secondaries:
            if MaterialDB.getPhase(mid) == Phase.GAS:
                return MaterialDB.getOpenfoamName(mid)
    except Exception:  # noqa: BLE001 - keep the primary-phase fallback
        logger.debug('vented phase lookup failed', exc_info=True)
    return ''


def _buoyantPressureIsAbsolute(bc):
    """The calculated `p` of a buoyant solver is absolute: p = p_rgh + rho*gh + pRef.

    v13 (isothermalFluid correctBuoyantPressure.C:228,245) rebuilds p from p_rgh
    and the reference pressure in constant/pRef, and at construction forces
    p_rgh = p - rho*gh - pRef (hydrostaticInitialisation.C:118). A gauge 0 in
    0/p next to a pRef of 101325 therefore starts the run 101325 Pa out of
    equilibrium: the first pressure solve jumps the pressure, a rhoConst
    enthalpy h = Cp*T + p/rho shifts T by p/(rho*Cp) (0.024 K for water), and
    the transient seeds the pressure-velocity mode that blows up a PISO
    (nCorrectors 1, momentumPredictor on) run (planning/pcm/03_GRAVITY.md).
    So 0/p carries the operating pressure whenever pRef is written, exactly as
    the compressible perfectGas rule above does. p_rgh and ph_rgh stay gauge.
    """
    if getattr(bc, '_field', None) != 'p' or not getattr(bc, '_usePrgh', False):
        return False
    from foamflow.openfoam.v13.adapters.base import reference_pressure_required
    return reference_pressure_required()


def _refuseBadTable(db, xpath, t, v):
    """FA-A78-18: v13 Table::check (Table.C:56-80) aborts on an empty table or a time
    that does not strictly increase; unequal t/v lists have no meaning. Refused with
    the boundary named, as _refuseWaveTransmissive does."""
    try:
        times = [float(x) for x in t]
        [float(x) for x in v]
    except ValueError:
        times = None
    if not times or len(t) != len(v) or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError(
            f'Boundary "{_patchName(db, xpath)}": the total-pressure table needs equal '
            'numbers of times and values, with times strictly increasing.')


# Step E (GAP-V03-4, 43, 46, 52, 53): further outlet pressure forms, chosen in the
# Outlet Pressure Form combo like Entrainment; coefficients in pressureOutlet/outletFormCoeffs.
def _formCoeff(self, xpath, leaf, default):
    p = xpath + '/pressureOutlet/outletFormCoeffs/' + leaf
    if self._db.exists(p):
        v = self._db.getValue(p)
        if v is not None and str(v).strip() != '':
            return str(v).strip()
    return default


def _formVector(self, xpath, leaf, default):
    return [float(c) for c in self._formCoeff(xpath, leaf, default).split()]


def _constructStepEOutletForm(self, xpath):
    leaf = xpath + '/pressureOutlet/prghForm'
    form = self._db.getValue(leaf) if self._db.exists(leaf) else ''
    if form == 'uniformDensityHydrostatic':
        # GAP-V03-43 / GAP-V03-53: uniformDensityHydrostaticPressureFvPatchScalarField.C:44-47
        # (rhoRef, pRef required; pRefPoint optional, else hRef); the p_rgh form is
        # makePrghPatchScalarField(uniformDensityHydrostaticPressure, ...) (prghPressureFvPatchScalarFields.C:45-49).
        pRef = self._formCoeff(xpath, 'pRef', '1e5')
        res = {'type': ('prghUniformDensityHydrostaticPressure' if self._field == 'p_rgh'
                        else 'uniformDensityHydrostaticPressure'),
               'rhoRef': self._formCoeff(xpath, 'rhoRef', '1000'),
               'pRef': pRef}
        point = self._formCoeff(xpath, 'pRefPoint', '')
        if point:
            res['pRefPoint'] = [float(c) for c in point.split()]
        res['value'] = ('uniform', pRef)
        return res
    if form == 'alphaFixedPressure' and self._field == 'p_rgh':
        # GAP-V03-4: alphaFixedPressureFvPatchScalarField.C:44 reads p (a field,
        # required); p_rgh = p - rho (g & Cf) (:120-130).
        p = self._prghOutletPressure(xpath)
        p = self._operatingPressure if p is None else p
        return {'type': 'alphaFixedPressure', 'p': ('uniform', p), 'value': ('uniform', p)}
    if form == 'transonicEntrainment' and self._field == 'p':
        # GAP-V03-52: transonicEntrainmentPressureFvPatchScalarField.C:41-46
        # (gamma required, Mb default 0.5, p0 required; rho/psi/phi by name).
        p0 = self._prghOutletPressure(xpath)
        p0 = self._operatingPressure if p0 is None else p0
        res = {'type': 'transonicEntrainmentPressure',
               'gamma': self._formCoeff(xpath, 'gamma', '1.4')}
        mb = self._formCoeff(xpath, 'Mb', '0.5')
        if float(mb) != 0.5:
            res['Mb'] = mb
        res['p0'] = ('uniform', p0)
        res['value'] = ('uniform', p0)
        return res
    if form == 'fixedMeanOutletInlet' and self._field == 'p':
        # GAP-V03-19: fixedMeanOutletInletFvPatchField.C:40-57 (meanValue a Function1,
        # required; `value` required; phi by name): the mean is fixed on outflow faces,
        # inflow faces are zeroGradient.
        p0 = self._prghOutletPressure(xpath)
        p0 = self._operatingPressure if p0 is None else p0
        return {'type': 'fixedMeanOutletInlet', 'meanValue': p0, 'value': ('uniform', p0)}
    if form == 'outletInlet' and self._field == 'p':
        # GAP-V03-33: outletInletFvPatchField.H:30-60 (outletValue required, phi
        # default phi): the outlet pressure on outflow faces, zeroGradient on inflow.
        p0 = self._prghOutletPressure(xpath)
        p0 = self._operatingPressure if p0 is None else p0
        return {'type': 'outletInlet', 'outletValue': ('uniform', p0), 'value': ('uniform', p0)}
    if form == 'rotatingTotal' and self._field == 'p':
        # GAP-V03-46: rotatingTotalPressureFvPatchScalarField.C:43-45 (origin, axis
        # required; omega a Function1 of time) on the totalPressure base.
        p0 = self._prghOutletPressure(xpath)
        p0 = self._operatingPressure if p0 is None else p0
        res = self._constructTotalPressure(p0)
        res['type'] = 'rotatingTotalPressure'
        res['origin'] = self._formVector(xpath, 'origin', '0 0 0')
        res['axis'] = self._formVector(xpath, 'axis', '0 0 1')
        # Function1s::omega reads omega [rad/s] or rpm (OpenFOAM/primitives/omega/omega.C:35-55)
        res['rpm'] = self._formCoeff(xpath, 'omegaRpm', '0')
        res['value'] = ('uniform', p0)
        return res
    return None


def _prghTemporalP0(self, xpath):
    """The p0 table of a time-varying total-pressure outlet, or None."""
    base = xpath + '/pressureOutlet/'
    if not (self._db.exists(base + 'totalPressureProfile')
            and self._db.getValue(base + 'totalPressureProfile') == 'temporalDistribution'
            and self._db.getValue(base + 'pressureSpecification') != 'staticPressure'):
        return None
    t = self._db.getValue(base + 'totalPressureTemporal/t').split()
    v = self._db.getValue(base + 'totalPressureTemporal/v').split()
    _refuseBadTable(self._db, xpath, t, v)
    return {'type': 'table',
            'values': [[t[i], self._operatingPressure + float(v[i])] for i in range(len(t))]}


P._formCoeff = _formCoeff
P._formVector = _formVector
P._constructStepEOutletForm = _constructStepEOutletForm
P._prghTemporalP0 = _prghTemporalP0

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: the plenum's v13 entries start blank in a new project. A blank one reaching the
# case write is refused here, as rhoInf is above (plenumPressure reads it with no default), and a
# blank timeScale is left out (v13's default 0, plenumPressureFvPatchScalarField.C:65).
_constructPlenumPressure_with_every_key = P._constructPlenumPressure


def _constructPlenumPressure(self, xpath):
    from foamflow.commands.boundary.outlets import PLENUM_LEAVES, PLENUM_REQUIRED
    base = xpath + '/plenum'
    labels = dict(PLENUM_LEAVES)
    for leaf in ('gamma', 'R', 'supplyMassFlowRate', 'supplyTotalTemperature', 'plenumVolume', 'plenumDensity',
                 'plenumTemperature', 'inletAreaRatio', 'inletDischargeCoefficient', 'value'):
        if not str(self._db.getValue(base + '/' + leaf) or '').strip():
            entry, ref = PLENUM_REQUIRED[leaf]
            raise ValueError(f'Plenum patch "{self._db.getValue(xpath + "/name")}": {labels[leaf]} is blank and '
                             f'OpenFOAM 13 requires {entry} with no default ({ref}). Enter it in the plenum '
                             f'dialog.')
    data = _constructPlenumPressure_with_every_key(self, xpath)
    if not str(data.get('timeScale') or '').strip():
        data.pop('timeScale', None)
    return data


_constructPlenumPressure.__wrapped__ = _constructPlenumPressure_with_every_key
P._constructPlenumPressure = _constructPlenumPressure


# The outlet pressure forms: a coefficient v13 reads with no default is no longer filled in by the
# writer (rhoRef 1000, pRef 1e5, gamma 1.4, origin (0 0 0), axis (0 0 1), rpm 0 were FoamFlow's); a
# blank one is refused with its v13 line. Mb keeps v13's default 0.5 (transonicEntrainmentPressure
# ...C:45); a blank pRefPoint is v13's Zero (uniformDensityHydrostaticPressure...C:47).
_formCoeff_with_foamflow_defaults = _formCoeff


def _formCoeff(self, xpath, leaf, default):        # noqa: F811
    from foamflow.commands.boundary.pressure_outlet import COEFF_REQUIRED
    if leaf not in COEFF_REQUIRED:
        return _formCoeff_with_foamflow_defaults(self, xpath, leaf, default)
    got = _formCoeff_with_foamflow_defaults(self, xpath, leaf, None)
    if got is None:
        entry, ref = COEFF_REQUIRED[leaf]
        raise ValueError(f'Pressure outlet "{self._db.getValue(xpath + "/name")}": {leaf} is blank and OpenFOAM 13 '
                         f'requires {entry} with no default ({ref}). Enter it in the pressure outlet dialog.')
    return got


_formCoeff.__wrapped__ = _formCoeff_with_foamflow_defaults
P._formCoeff = _formCoeff


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: prghEntrainmentPressure reads p0 with no default (dynamicPressure
# FvPatchScalarField.C:124); the writer's 1e5 for an absent prghEntrainmentP0 is gone, and a blank
# one reaching the case write is refused with that reason (the Save already refuses it,
# commands/boundary/pressure_outlet.py).
_constructPressureOutletP_with_p0_default = P._constructPressureOutletP


def _constructPressureOutletP(self, xpath):
    out = _constructPressureOutletP_with_p0_default(self, xpath)
    if (isinstance(out, dict) and out.get('type') == 'prghEntrainmentPressure' and self._field == 'p_rgh'
            and not str(self._db.getValue(xpath + '/pressureOutlet/entrainmentP0')
                        if self._db.exists(xpath + '/pressureOutlet/entrainmentP0') else '').strip()):
        leaf = xpath + '/pressureOutlet/prghEntrainmentP0'
        if not (str(self._db.getValue(leaf) or '').strip() if self._db.exists(leaf) else ''):
            raise ValueError(f'Pressure outlet patch "{self._db.getValue(xpath + "/name")}": '
                             'Entrainment p0 is blank and OpenFOAM 13 requires p0 with no default '
                             '(src/finiteVolume/fields/fvPatchFields/derived/dynamicPressure/'
                             'dynamicPressureFvPatchScalarField.C:124). Enter it in the pressure outlet dialog.')
    return out


_constructPressureOutletP.__wrapped__ = _constructPressureOutletP_with_p0_default
P._constructPressureOutletP = _constructPressureOutletP


# ------------------------------------------------------- FF-H1325 (Q2-B, 2026-11-27; module tail)
def _supersonicInflowPressure(bc, xpath):
    """The stated absolute static pressure of a supersonic inflow, in this field's frame.

    On `p` it is the absolute pInf (FA-RF2-1). On a buoyant case the patch is written on
    `p_rgh`, which v13 relates to the absolute pressure by p = p_rgh + rho*gh + pRef
    (src/finiteVolume/cfdTools/general/buoyancy/buoyancy.C:58-75 reads pRef;
    hydrostaticInitialisation.C:118). The writer keeps p_rgh gauge and writes
    constant/pRef = operating pressure, so an absolute 101325 on the p_rgh inlet next to a
    pRef of 101325 held the inlet at twice the stated pressure and the first pressure solve
    blew up (sigFpe in PBiCGStab::solve). The p_rgh patch is prghPressure with
    p = pInf - pRef (PrghPressureFvPatchScalarField.C:103-106: p_rgh = p - rho*gh), the
    same convention as the hotRoomComfort/0/p_rgh outlet, so the patch carries the stated
    static pressure exactly.
    """
    static = float(bc._db.getValue(xpath + '/supersonicInflow/staticPressure'))
    if bc._field != 'p_rgh':
        return bc._constructFixedValue(static)
    from foamflow.openfoam.v13.adapters.base import reference_pressure_required
    pref = 0.0
    if reference_pressure_required():
        try:
            pref = float(bc._db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        except (LookupError, ValueError, TypeError):
            pref = 101325.0  # the constant/pRef writer's own fallback (constant/p_ref.py)
    gauge = static - pref
    return {
        'type': 'prghPressure',
        'p': ('uniform', gauge),
        'value': ('uniform', gauge),
    }


# ------------------------------------------------------- FF-H1327 (Q2-B, 2026-11-27; module tail)
def potentialFreeSurface(rname: str = '') -> bool:
    """True when an isothermalFluid pressure boundary is the potential free surface of a liquid.

    waveSurfacePressure is the hydrostatic pressure of a displaced free surface, p_rgh = -rho*g*zeta,
    zeta integrated from the patch flux (waveSurfacePressureFvPatchScalarField.H:28-40), and its velocity
    partner is pressureInletOutletParSlipVelocity. OpenFOAM 13 uses the pair only in the potentialFreeSurface
    tutorials (tutorials/isothermalFluid/potentialFreeSurfaceOscillatingBox/0/p_rgh, 0/U freeSurface), both
    rhoConst liquids (constant/physicalProperties: equationOfState rhoConst). On a gas (psi > 0, e.g.
    perfectGas, area4_bc_type_x_physics_3way-0321) a pressure inlet or outlet is not a free surface: it was
    written as one and the run stopped (sigFpe in omegaWallFunction). So the pair is kept where the written
    equation of state has psi = 0, or cannot be told; elsewhere the boundary is the ordinary buoyant
    pressure boundary of the other p_rgh modules.
    """
    try:
        from foamflow.services.setup_api.rules import written_equation_of_state, PSI_ZERO_EQUATIONS_OF_STATE
        eos = written_equation_of_state(rname)
    except Exception as exc:  # noqa: BLE001 - unknown keeps the earlier behaviour
        writer_fault('p.potentialFreeSurface', exc)
        return True
    return eos is None or eos in PSI_ZERO_EQUATIONS_OF_STATE


# ------------------------------------------------------- FF-H1361 (OD-x2, 2026-11-27; module tail)
def _freeSurfaceForm(bc, xpath) -> bool:
    """The pressure outlet at ``xpath`` has the explicit Free-surface form (v13/bc_admissibility.py)."""
    from foamflow.openfoam.v13.bc_admissibility import isFreeSurfaceOutlet
    return isFreeSurfaceOutlet(bc._db, xpath)


_constructStepEOutletForm_before_free_surface = P._constructStepEOutletForm


def _constructStepEOutletFormFreeSurface(self, xpath):
    """The Free-surface outlet form: p_rgh waveSurfacePressure (potentialFreeSurfaceOscillatingBox/0/p_rgh:23-27),
    written only when the user picks the form; p stays calculated (the buoyant p, build0). Where v13 cannot run
    it, generation refuses the form first (services/setup_api/rules.py _free_surface_outlet_refusals)."""
    if self._field == 'p_rgh' and _freeSurfaceForm(self, xpath):
        return self._constructTotalPressure(self._initialValueByTime(), free_surface=True)
    return _constructStepEOutletForm_before_free_surface(self, xpath)


_constructStepEOutletFormFreeSurface.__wrapped__ = _constructStepEOutletForm_before_free_surface
P._constructStepEOutletForm = _constructStepEOutletFormFreeSurface


# FF-0895: a film region writes the constraint patchField on every constraint patch (nonConformalCyclic,
# nonConformalError, a non-region interface written as a v13 cyclic, porous-jump and fan baffles too); only a
# patch that is not a constraint takes the film entry (v13 fvPatchFieldNew.C refuses another type there).
def _constraint_entry(bc, bcid, type_):
    from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry
    return constraint_entry(bc, bcid, type_)


# AB1.C2-FIX2 F1 (owner decision 1, 2026-12-06): Free Stream on a multiphaseEuler region. freestreamPressure reads
# the velocity by name, default "U" (v13 freestreamPressureFvPatchScalarField.C:41, :104-108); multiphaseEuler has
# only U.<phase> (MovingPhaseModel.C:129), so the patch names the phase the boundary picks (default the continuous
# phase), as bubbleColumnLaminar/0/p_rgh names U.air for prghTotalPressure. Measured on a test PC (v13, 2026-12-06,
# c2fix2/F1/summary_*.txt): without the keyword "request for volVectorField U ... failed"; with U U.air or
# U U.water the run reaches End. The VoF family registers the mixture U (VoFSolver.C:100): no keyword there.
def _freestreamPressureOfPhase(bc, pressure, xpath):
    res = bc._constructFreestreamPressure(pressure, xpath)
    if (isinstance(res, dict) and res.get('type') == 'freestreamPressure' and xpath
            and _perPhaseNamesRegistered(bc)):
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.openfoam.v13.euler_bc_policy import FREE_STREAM_VELOCITY_PHASE, free_stream_velocity_phase
        leaf = xpath + FREE_STREAM_VELOCITY_PHASE
        stored = bc._db.getValue(leaf) if bc._db.exists(leaf) else ''
        try:
            mid = free_stream_velocity_phase(bc._region.rname, stored)
        except ValueError as e:
            raise ValueError(f'Boundary "{bc._db.getValue(xpath + "/name")}": {e}') from e
        res['U'] = f'U.{MaterialDB.getOpenfoamName(mid)}'
    return res


# ------------------------------------------------------- GW.6 DF-14 / DF-16 (owner yes 2026-12-07; module tail)
# supersonicInflow's values and porousBafflePressure's D / I / length start blank (v13 reads them with no
# default: fvPatchField.C:89-103; porousBafflePressureFvPatchField.C:56, 62, 68); a blank one reaching the
# case write is refused with that reason, never written blank or replaced by an invented value.
from .v13_blank_guards import install_supersonic_inflow_guard as _gw6_ssi_guard, porous_jump_blank as _gw6_pj_blank  # noqa: E402,E501
_gw6_ssi_guard(P)
_constructPorousBafflePressure_unchecked = P._constructPorousBafflePressure


def _constructPorousBafflePressure_gw6(self, xpath):
    _gw6_pj_blank(self._db, xpath)
    return _constructPorousBafflePressure_unchecked(self, xpath)


_constructPorousBafflePressure_gw6.__wrapped__ = _constructPorousBafflePressure_unchecked
P._constructPorousBafflePressure = _constructPorousBafflePressure_gw6


# ---- GW.7 PF-28 (2026-12-11): p_rgh beside the open-channel outlet's volume fraction form: fixedFluxPressure with
# zeroGradient alpha (incompressibleVoF/wave and forcedUpstreamWave, right), else zeroGradient (DTCHull and others).
def _constructOpenChannelOutletP(self, xpath):
    from foamflow.commands.boundary.outlets import open_channel_fraction
    if self._field == 'p_rgh' and open_channel_fraction(self._db, xpath) == 'zeroGradient':
        return self._constructFluxPressure()
    return self._constructZeroGradient()


P._constructOpenChannelOutletP = _constructOpenChannelOutletP

#!/usr/bin/env python
# -*- coding: utf-8 -*-

from math import sqrt
import logging

logger = logging.getLogger(__name__)


from foamflow_core.openfoam.dictionary.dictionary_file import DataClass

from foamflow.base.base import SpatialVectorList
from foamflow.base.boundary.flow_rate_port import FlowRateSpecification
from foamflow.base.boundary.velocity_inlet import VelocitySpecification, VelocityProfile, CoordinateSystem
from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.coredb.boundary_db import WallMotion, ShearCondition, MovingWallMotion
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class U(BoundaryCondition):
    DIMENSIONS = '[0 1 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'U', DataClass.CLASS_VOL_VECTOR_FIELD)

        self._initialValue = self._region.initialVelocity

    def build0(self):
        self._data = None

        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }

        return self

    def _constructBoundaryField(self):
        field = {}
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.openfoam.solver import is_film_region_solver
        params = ModelsDB.getFilmParams()
        # Film-BC branch must apply ONLY to the film region; in a coupled case
        # is_film_region_solver() is globally True, so the primary/solid region
        # must be excluded (else its U defaults to noSlip via the film branch).
        is_film_region = (
            (is_film_region_solver() and self._region.rname != params.get('primaryRegionName', '')) or
            (self._region.rname == params.get('filmRegionName', 'film') and ModelsDB.isFilmModelOn())
        )

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)
            # The patch under construction, so the constructors that take no
            # xpath (pressureInletOutletVelocity) can still read a per-patch
            # optional leaf.
            self._currentBcid = bcid

            if is_film_region and type_ not in (BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value, BoundaryType.CYCLIC.value, BoundaryType.WEDGE.value, BoundaryType.CYCLIC_ACMI.value):
                film_bc = ModelsDB.getFilmBoundary(bcid)
                u_type = film_bc.get('U', 'noSlip')
                if u_type == 'zeroGradient':
                    field[name] = {'type': 'zeroGradient'}
                elif u_type == 'slip':
                    field[name] = {'type': 'slip'}
                elif u_type == 'fixedValue':
                    uv = film_bc.get('UValue', {'x': 0.0, 'y': 0.0, 'z': 0.0})
                    field[name] = {
                        'type': 'fixedValue',
                        'value': ('uniform', [float(uv.get('x', 0.0)), float(uv.get('y', 0.0)), float(uv.get('z', 0.0))])
                    }
                elif u_type == 'filmSurfaceVelocity':
                    sv = film_bc.get('surfaceVelocity', {'x': 0.0, 'y': 0.0, 'z': 0.0})
                    field[name] = {
                        'type': 'filmSurfaceVelocity',
                        'value': ('uniform', [float(sv.get('x', 0.0)), float(sv.get('y', 0.0)), float(sv.get('z', 0.0))])
                    }
                else:
                    field[name] = {'type': 'noSlip'}
                continue

            # Euler-Euler per-phase velocity policy (I4): a non-participating
            # phase gets zeroGradient on flow patches; a participating phase's
            # constant inlet is seeded from its per-phase _initialValue (in
            # _constructVelocityInletU). Walls are untouched (noSlip / granular
            # slip handled elsewhere).
            _U_INLETS = (
                BoundaryType.VELOCITY_INLET.value, BoundaryType.FLOW_RATE_INLET.value,
                BoundaryType.PRESSURE_INLET.value)
            _U_OUTLETS = (
                BoundaryType.PRESSURE_OUTLET.value, BoundaryType.FLOW_RATE_OUTLET.value,
                BoundaryType.OUTFLOW.value)
            if type_ in _U_INLETS or type_ in _U_OUTLETS or type_ == BoundaryType.WALL.value:
                from foamflow.openfoam.v13.euler_bc_policy import (
                    is_multiphase_euler, phase_name, phase_mid, phase_enters_patch,
                    phase_participates, phase_role, granular_config)
                if is_multiphase_euler():
                    _ph = phase_name(self)
                    _mid = phase_mid(self._region.rname, _ph) if _ph is not None else None
                    if _mid is not None:
                        # Granular (kinetic-theory) dispersed phase: walls use the
                        # JohnsonJacksonParticleSlip partial-slip law; confined
                        # flow patches pin the solid velocity (tutorial
                        # fluidisedBed: inlet/outlet fixedValue (0 0 0)).
                        if phase_role(self._region.rname, _mid) == 'granular':
                            if type_ == BoundaryType.WALL.value:
                                _spec = 0.01
                                try:
                                    _cfg = granular_config(self._region.rname, _mid)
                                    if _cfg is not None:
                                        _spec = float(_cfg._value('specularityCoefficient', '0.01'))
                                except Exception:
                                    logger.debug('granular config unavailable; using '
                                                 'default specularityCoefficient', exc_info=True)
                                field[name] = {
                                    'type': 'JohnsonJacksonParticleSlip',
                                    'specularityCoefficient': _spec,
                                    'value': ('uniform', [0.0, 0.0, 0.0]),
                                }
                            else:
                                field[name] = self._constructFixedValue(self._initialValue)
                            continue
                        if type_ == BoundaryType.WALL.value:
                            pass  # non-granular walls keep the standard dispatch below
                        else:
                            _skip = ((type_ in _U_INLETS
                                      and not phase_enters_patch(self._region.rname, _mid, bcid))
                                     or (type_ in _U_OUTLETS
                                         and not phase_participates(self._region.rname, _mid)))
                            if _skip:
                                # A STATIONARY dispersed phase (zero init velocity)
                                # pinned at a confined flow patch — the fluidisedBed
                                # particles that stay in the bed — is fixedValue (0 0 0),
                                # matching the tutorial and the granular pin above. A
                                # moving dispersed phase keeps zeroGradient (extrapolate).
                                _iv = self._initialValue
                                try:
                                    _comps = (list(_iv) if hasattr(_iv, '__iter__')
                                              and not isinstance(_iv, str) else [_iv])
                                    _stationary = all(abs(float(c)) < 1e-30 for c in _comps)
                                except (TypeError, ValueError):
                                    _stationary = False
                                if _stationary:
                                    field[name] = self._constructFixedValue(self._initialValue)
                                else:
                                    field[name] = self._constructZeroGradient()
                                continue

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructVelocityInletU(xpath, name)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructFixedValue(self._db.getVector(xpath + '/velocityOutlet/velocity'))),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFlowRateInletVelocity(xpath + '/flowRateInlet')),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructFlowRateOutletVelocity(xpath + '/flowRateOutlet')),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructPressureInletOutletVelocity()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletU(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructPressureInletOutletVelocity()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructPressureInletOutletVelocity()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructAtmBoundaryLayerInletVelocity()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructVariableHeightFlowRateInletVelocity(self._db.getValue(xpath + '/openChannelInlet/volumeFlowRate'))),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructOutletPhaseMeanVelocity(self._db.getValue(xpath + '/openChannelOutlet/meanVelocity'))),
                BoundaryType.PLENUM.value:              (lambda: self._constructPressureInletVelocity()),
                BoundaryType.WAVE.value:                (lambda: self._constructWaveVelocity()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructOutflowU(xpath)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreestreamVelocity(xpath + '/freeStream')),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructFarfieldRiemannU(xpath)),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructSubsonicInlet(xpath + '/subsonicInlet')),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructSubsonicOutflow(xpath + '/subsonicOutflow')),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(self._db.getVector(xpath + '/supersonicInflow/velocity'))),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructSupersonicFreestream(xpath + '/supersonicFreestream')),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructWallU(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructNoSlip()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceU(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructFlowRateInletVelocity(self, xpath):
        # flowRateInletVelocity is a fixedValue-derived BC and needs a `value`
        # entry as its starting velocity — the outlet variant already emits one.
        # Without it the inlet starts undefined/zero while the mass flow is
        # imposed, which spikes the first pressure solve and diverges stiff
        # steady/LTS solvers (verticalChannelLTS/Steady).
        # flowRateInletVelocity parameterisations are mutually exclusive
        # (volumetricFlowRate | massFlowRate | meanVelocity[+profile]). Mark the
        # alternatives REMOVE_KEY so the build0 merge deletes stale keys left by
        # a tutorial-seeded 0/ file of the SAME type (venturiTube ships
        # meanVelocity/profile; merging massFlowRate over it made a mixed,
        # solver-invalid dict).
        from foamflow.openfoam.boundary_conditions.boundary_condition import REMOVE_KEY
        _raw = self._patchVelocitySeed('/flowRateInlet')
        _seed = ('uniform', _raw) if _raw is not None else None
        spec = self._db.getValue(xpath + '/flowRate/specification')
        if spec == FlowRateSpecification.VOLUME_FLOW_RATE.value:
            return {
                'type': 'flowRateInletVelocity',
                'volumetricFlowRate': self._db.getValue(xpath + '/flowRate/volumeFlowRate'),
                'value': _seed if _seed is not None else self._initialValueByTime(),
                'massFlowRate': REMOVE_KEY,
                'rhoInlet': REMOVE_KEY,
                'meanVelocity': REMOVE_KEY,
                'profile': REMOVE_KEY,
            }
        elif spec == FlowRateSpecification.MASS_FLOW_RATE.value:
            data = {
                'type': 'flowRateInletVelocity',
                'massFlowRate': self._db.getValue(xpath + '/flowRate/massFlowRate'),
                'rhoInlet': self._region.density,
                'value': _seed if _seed is not None else self._initialValueByTime(),
                'volumetricFlowRate': REMOVE_KEY,
                'meanVelocity': REMOVE_KEY,
                'profile': REMOVE_KEY,
            }
            # Optional extrapolation profile (e.g. turbulentBL). When set, it
            # replaces the REMOVE_KEY so flowRateInletVelocity carries `profile`.
            if self._db.exists(xpath + '/flowRate/profile'):
                _prof = self._db.getValue(xpath + '/flowRate/profile').strip()
                if _prof and _prof != 'constant':
                    data['profile'] = _prof
            return data
        elif spec == FlowRateSpecification.MEAN_VELOCITY.value:
            # v13 takes the mean as a Function1, so it is `meanVelocity constant
            # <v>;` — a bare scalar is a parse error. venturiTube pairs it with
            # `profile laminarBL`, which shapes the uniform mean into a laminar
            # boundary layer; expressing that inlet as a mass flow rate instead
            # imposes different physics entirely (and needs the patch area).
            data = {
                'type': 'flowRateInletVelocity',
                'meanVelocity': ('constant', self._db.getValue(xpath + '/flowRate/meanVelocity')),
                'value': _seed if _seed is not None else self._initialValueByTime(),
                'volumetricFlowRate': REMOVE_KEY,
                'massFlowRate': REMOVE_KEY,
                'rhoInlet': REMOVE_KEY,
                'profile': REMOVE_KEY,
            }
            if self._db.exists(xpath + '/flowRate/profile'):
                _prof = self._db.getValue(xpath + '/flowRate/profile').strip()
                if _prof and _prof != 'constant':
                    data['profile'] = _prof
            return data

    def _constructFlowRateOutletVelocity(self, xpath):
        spec = self._db.getValue(xpath + '/flowRate/specification')
        if spec == FlowRateSpecification.VOLUME_FLOW_RATE.value:
            return {
                'type': 'flowRateOutletVelocity',
                'volumetricFlowRate': self._db.getValue(xpath + '/flowRate/volumeFlowRate'),
                'value': self._initialValueByTime()
            }
        elif spec == FlowRateSpecification.MASS_FLOW_RATE.value:
            return {
                'type': 'flowRateOutletVelocity',
                'massFlowRate': self._db.getValue(xpath + '/flowRate/massFlowRate'),
                'rhoOutlet': self._region.density,
                'value': self._initialValueByTime()
            }

    def _constructPressureInletVelocity(self):
        # U derived from the patch pressure flux (inflow-only companion of a
        # plenumPressure p patch, e.g. helmholtzResonance plenum).
        return {
            'type': 'pressureInletVelocity',
            'value': 'uniform (0 0 0)',
        }

    def _constructWaveVelocity(self):
        # OpenFOAM waves-library inlet: U follows the wave train defined in
        # constant/waveProperties (waveSubSurface). No per-patch params.
        # libs as a LIST so FoamFileGenerator emits `libs ("libwaves.so");` — a
        # raw string is single-quoted (`libs '("libwaves.so")';`) → invalid, the
        # solver fatals "invalid first character '''" (waveSubSurface 0/U).
        return {'type': 'waveVelocity', 'libs': ['"libwaves.so"']}

    def _patchVelocitySeed(self, relativeXPath, bcid=None):
        """The stated starting velocity for this patch, or None to derive it.

        Blank/absent means the region's initial velocity, which is what the GUI
        has always written. A stated value is a LIST, matching CoreDB.getVector:
        PyFoam renders a list as the OpenFOAM vector `(0 0 0)`, while a tuple
        falls through to str() and emits `(0, 0, 0)`, which the solver rejects.
        """
        if bcid is None:
            bcid = getattr(self, '_currentBcid', None)
        if bcid is None:
            return None
        leaf = BoundaryDB.getXPath(str(bcid)) + relativeXPath + '/velocitySeed'
        if not self._db.exists(leaf):
            return None
        raw = (self._db.getValue(leaf) or '').strip()
        if not raw:
            return None
        parts = raw.replace('(', ' ').replace(')', ' ').replace(',', ' ').split()
        if len(parts) != 3:
            logger.warning("velocitySeed %r is not three components; deriving instead", raw)
            return None
        try:
            return [float(x) for x in parts]
        except ValueError:
            logger.warning("velocitySeed %r is not numeric; deriving instead", raw)
            return None

    def _constructPressureInletOutletVelocity(self):
        bc_type = 'pressureInletOutletVelocity'
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
            if cmd and cmd.solver_module == 'isothermalFluid':
                from foamflow.openfoam.v13.adapters.base import gravity_enabled
                if gravity_enabled():
                    bc_type = 'pressureInletOutletParSlipVelocity'
        except Exception:
            logger.debug('solver probe failed; keeping pressureInletOutletVelocity',
                         exc_info=True)

        _seed = self._patchVelocitySeed('/pressureOutlet')
        res = {
            'type': bc_type,
            'value': ('uniform', _seed) if _seed is not None else self._initialValueByTime()
        }
        field_name = self._header.get('object', 'U')
        # phi.<phase> only exists for Euler-Euler (see BoundaryCondition.
        # _perPhasePhiExists) — VoF phase-suffixed fields use the mixture phi.
        if '.' in field_name and self._perPhasePhiExists():
            phase = field_name.split('.', 1)[1]
            res['phi'] = f'phi.{phase}'
        return res

    def _constructOutflowU(self, xpath):
        """Outflow velocity: extrapolated, or clamped to zero on reverse flow.

        Everything else on an outflow patch zero-gradients out; the velocity is
        the one field the corpus splits on — 8 outflow patches take zeroGradient
        and 4 take inletOutlet (weirOverflow, turbineSiting, parshallFlume,
        waterChannel), against turbulence which is inletOutlet 10/10 there. The
        Outflow dialog's Velocity Treatment picks between them; absent (every
        project that predates the control) keeps the previous zeroGradient.
        """
        _vt = (self._db.getValue(xpath + '/outflow/velocityTreatment')
               if self._db.exists(xpath + '/outflow/velocityTreatment') else '')
        if str(_vt).strip() == 'inletOutlet':
            # A LIST, matching CoreDB.getVector: PyFoam renders a list as the
            # OpenFOAM vector `(0 0 0)`, a tuple as `(0, 0, 0)`.
            return self._constructInletOutlet([0.0, 0.0, 0.0])
        return self._constructZeroGradient()

    def _constructPressureOutletU(self, xpath):
        # An EXPLICIT per-field velocity treatment outranks the patch-level
        # non-reflecting flag, the same way backflowTurbulence outranks
        # calculatedBackflow. `nonReflective` is really a PRESSURE property --
        # it makes p waveTransmissive -- and a case can want that while its
        # velocity simply extrapolates: XiFluid/1D writes `waveTransmissive` for
        # p at both ends and `zeroGradient` for U at the outlet. Checking
        # nonReflective first made that combination unreachable.
        _explicit = (self._db.getValue(xpath + '/pressureOutlet/backflowVelocity')
                     if self._db.exists(xpath + '/pressureOutlet/backflowVelocity')
                     else '')
        if (not str(_explicit).strip()
                and self._db.getValue(xpath + '/pressureOutlet/nonReflective') == 'true'):
            t = 300
            if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
                t = float(self._db.getValue(xpath + '/pressureOutlet/backflowTotalTemperature'))
            return self._constructWaveTransmissive(xpath, t)
        # Per-field velocity treatment, the analogue of backflowTurbulence.
        # Absent => pressureInletOutletVelocity, which is what this method
        # always returned; 'zeroGradient' is the plain extrapolating outlet a
        # large part of the v13 corpus actually writes and that the GUI had no
        # way to produce.
        _bv = (self._db.getValue(xpath + '/pressureOutlet/backflowVelocity')
               if self._db.exists(xpath + '/pressureOutlet/backflowVelocity') else '')
        if str(_bv).strip() == 'zeroGradient':
            return self._constructZeroGradient()
        if str(_bv).strip() == 'fluxCorrected':
            # Extrapolates the TANGENTIAL velocity and then replaces the normal
            # component with the solved flux: evaluate() does
            #   operator==(*this - n*(n & *this) + n*phip/magS)
            # so the patch velocity is exactly consistent with phi rather than
            # being reconciled with it by the pressure equation. angledDuctLTS
            # writes it on the outlet.
            return self._constructFluxCorrectedVelocity()
        if str(_bv).strip() == 'inletOutlet':
            # Clamps to a stated velocity on reverse flow, without
            # pressureInletOutletVelocity's tangential treatment.
            #
            # That velocity is ZERO by default, not the region's initial
            # velocity. `inletValue` here is the BC's refValue -- the velocity
            # actually imposed on reverse flow -- so seeding it with the inlet
            # speed drives fluid IN through the outlet whenever the flux
            # reverses. Measured across every OpenFOAM 13 tutorial: of the
            # uniform inletOutlet velocity patches, 33 use `(0 0 0)` and 2 do
            # not (nacaAirfoil, forwardStep). Those two state it explicitly.
            _bvv = (self._db.getValue(xpath + '/pressureOutlet/backflowVelocityValue')
                    if self._db.exists(xpath + '/pressureOutlet/backflowVelocityValue')
                    else '')
            _bvv = str(_bvv).strip()
            # A LIST, matching CoreDB.getVector: PyFoam renders a list as the
            # OpenFOAM vector `(0 0 0)`, while a tuple falls through to str()
            # and emits `(0, 0, 0)` — commas and all, which the solver rejects.
            if _bvv:
                parts = _bvv.replace('(', ' ').replace(')', ' ').split()
                if len(parts) == 3:
                    return self._constructInletOutlet([float(p) for p in parts])
                logger.warning(
                    "backflowVelocityValue %r is not three components; using zero",
                    _bvv)
            return self._constructInletOutlet([0.0, 0.0, 0.0])
        return self._constructPressureInletOutletVelocity()

    def _constructFluxCorrectedVelocity(self):
        """Velocity taken from the flux at an outflow patch."""
        return {
            'type': 'fluxCorrectedVelocity',
            'value': self._initialValueByTime(),
        }

    def _constructAtmBoundaryLayerInletVelocity(self):
        # Foundation v13 has only the stock atmBoundaryLayerInletVelocity; the
        # NextFOAM Pasquill-stability variant does not exist in v13.
        return self._constructAtmBoundaryLayerInlet('atmBoundaryLayerInletVelocity')

    def _constructVariableHeightFlowRateInletVelocity(self, flowRate):
        return {
            'type': 'variableHeightFlowRateInletVelocity',
            'alpha': 'alpha.' + MaterialDB.getOpenfoamName(self._region.secondaryMaterials[0]),
            'flowRate': flowRate,
            'value': self._initialValueByTime()
        }

    def _constructOutletPhaseMeanVelocity(self, UnMean):
        # v13 reads the mean normal velocity as "UnMean" (a Function1), not
        # "Umean" — outletPhaseMeanVelocityFvPatchVectorField.C. The wrong key
        # aborts decomposePar/foamRun with "keyword UnMean is undefined".
        return {
            'type': 'outletPhaseMeanVelocity',
            'alpha': 'alpha.' + MaterialDB.getOpenfoamName(self._region.secondaryMaterials[0]),
            'UnMean': UnMean,
            # The constructor takes `value` when present and patchInternalField()
            # when it is not, so for a uniform internal field the two agree — but
            # every tutorial using this condition (DTCHull, DTCHullMoving,
            # rotatingCube) writes `value $internalField`, and without it the
            # patch has no stated initial value to restart or post-process from.
            'value': self._initialValueByTime(),
        }

    def _constructSupersonicFreestream(self, xpath):
        # OpenFOAM supersonicFreestream U patch field: the free-stream state ahead
        # of a supersonic body (UInf/pInf/TInf + gamma); the solver derives the
        # in/out characteristics from it.
        UInf = self._db.getVector(xpath + '/velocity')
        return {
            'type': 'supersonicFreestream',
            # UInf is read as a bare vector (dict.lookup >> vector), NOT a Field:
            # 'uniform (...)' makes the solver fatal in Istream::readBegin.
            'UInf': UInf,
            'pInf': self._db.getValue(xpath + '/staticPressure'),
            'TInf': self._db.getValue(xpath + '/staticTemperature'),
            'gamma': self._db.getValue(xpath + '/gamma'),
            'value': ('uniform', UInf),
        }

    def _constructFreestreamVelocity(self, xpath):
        dx, dy, dz = self._db.getFlowDirection(xpath + '/flowDirection')
        dMag = sqrt(dx ** 2 + dy ** 2 + dz ** 2)
        speed = float(self._db.getValue(xpath + '/speed'))
        am = speed / dMag

        return {
            'type': 'freestreamVelocity',
            'freestreamValue': ('uniform', [am * dx, am * dy, am * dz])
        }

    def _constructNoSlip(self):
        # v13 noSlipFvPatchVectorField. This used to write fixedValue (0 0 0)
        # instead, for ParaView's benefit. The two are NOT the same once the
        # mesh moves: noSlip imposes the WALL's own velocity, fixedValue pins
        # the lab-frame velocity, so every moving-mesh case silently held its
        # walls still in the lab frame (mixerVessel, propeller, movingCone,
        # engine2Valve2D). 176 reference patches across the corpus say noSlip
        # against 9 that say fixedValue (0 0 0) — this is the tutorial idiom as
        # well as the correct condition.
        return {'type': 'noSlip'}

    def _constructMovingWallVelocity(self):
        # Zero is the corpus majority and stays the default: of the
        # movingWallVelocity patches in the OpenFOAM 13 tutorials, 24 state
        # `uniform (0 0 0)` and 20 state `$internalField`. Deriving it from the
        # region velocity instead fixed rotor2D and broke wingMotion2D (both),
        # DTCHull and DTCHullMoving — so it is a per-wall choice, and the wall
        # dialog's Initial Patch Velocity states it.
        _seed = self._patchVelocitySeed('/wall')
        return {
            'type': 'movingWallVelocity',
            'value': ('uniform', _seed) if _seed is not None else 'uniform (0 0 0)',
        }

    def _constructMovingWallSlipVelocity(self):
        return {
            'type': 'movingWallSlipVelocity',
            'value': 'uniform (0 0 0)'
        }

    def _constructRotatingWallVelocity(self, xpath):
        return {
            'type': 'rotatingWallVelocity',
            'origin': self._db.getVector(xpath + '/rotationAxisOrigin'),
            'axis': self._db.getVector(xpath + '/rotationAxisDirection'),
            'omega': float(self._db.getValue(xpath + '/speed')) * 2 * 3.141592 / 60,
        }

    def _constructVelocityInletU(self, xpath, name):
        # Euler-Euler participating phase: seed the constant inlet from this
        # phase's own _initialValue (per-phase override, I3/I4). The single
        # boundary velocity cannot express per-phase inlets; inlet==init is the
        # deliberate v3 coupling (mirrors per-phase T).
        from foamflow.openfoam.v13.euler_bc_policy import (
            is_multiphase_euler, phase_name, phase_mid, is_continuous,
            is_dense_particle_carrier)
        _ph = phase_name(self)
        # Dense Lagrangian particle carrier (incompressibleDenseParticleFluid): the
        # gas-distributor inlet uses interstitialInletVelocity (superficial U /
        # local carrier fraction alpha.<phase>) when the component profile is set
        # to that mode. Unlike the Euler branch there is NO inlet==init coupling —
        # the boundary-specified velocity is used, and a non-interstitial DPM inlet
        # falls through to the normal fixedValue-from-boundary path (so a plain DPM
        # inlet like cyclone's -10 is preserved).
        if _ph is not None and is_dense_particle_carrier():
            _ppath = xpath + '/velocityInlet/velocity/component/profile'
            if (self._db.exists(_ppath)
                    and self._db.getValue(_ppath) == VelocityProfile.INTERSTITIAL_INLET_VELOCITY.value):
                _vec = self._db.getVector(xpath + '/velocityInlet/velocity/component/constant')
                return {
                    'type': 'interstitialInletVelocity',
                    'inletVelocity': ('uniform', _vec),
                    'alpha': f'alpha.{_ph}',
                    'value': ('uniform', _vec),
                }
        if is_multiphase_euler() and _ph is not None:
            # Opt-in via the component-profile enum: the continuous phase at this
            # inlet uses interstitialInletVelocity (U = inletVelocity / alpha) — a
            # prescribed superficial inlet velocity divided by the local phase
            # fraction (fluidisedBed air inlet). Any other profile => plain
            # fixedValue (the v3 inlet==init coupling), so every other Euler case
            # is unaffected.
            _ppath = xpath + '/velocityInlet/velocity/component/profile'
            if (self._db.exists(_ppath)
                    and self._db.getValue(_ppath) == VelocityProfile.INTERSTITIAL_INLET_VELOCITY.value
                    and is_continuous(self._region.rname,
                                      phase_mid(self._region.rname, _ph))):
                return {
                    'type': 'interstitialInletVelocity',
                    'inletVelocity': ('uniform', self._initialValue),
                    'alpha': f'alpha.{_ph}',
                    'value': self._initialValueByTime(),
                }
            return self._constructFixedValue(self._initialValue)
        spec = VelocitySpecification(self._db.getValue(xpath + '/velocityInlet/velocity/specification'))
        coordinateSystem = CoordinateSystem(self._db.getValue(xpath + '/velocityInlet/velocity/coordinateSystem'))
        if spec == VelocitySpecification.MAGNITUDE:
            profile = VelocityProfile(self._db.getValue(xpath + '/velocityInlet/velocity/magnitudeNormal/profile'))
            if profile == VelocityProfile.CONSTANT:
                return self._constructSurfaceNormalFixedValue(
                    self._db.getValue(xpath + '/velocityInlet/velocity/magnitudeNormal/constant'))
            elif profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                return self._constructSurfaceNormalUniformFixedValue(
                    xpath + '/velocityInlet/velocity/magnitudeNormal/temporalDistribution/piecewiseLinear',
                    self.TableType.TEMPORAL_SCALAR_LIST)
        elif coordinateSystem == CoordinateSystem.CARTESIAN:
            profile = VelocityProfile(self._db.getValue(xpath + '/velocityInlet/velocity/component/profile'))
            if profile == VelocityProfile.CONSTANT:
                return self._constructFixedValue(
                    self._db.getVector(xpath + '/velocityInlet/velocity/component/constant'))
            elif profile == VelocityProfile.SPATIAL_DISTRIBUTION:
                return self._constructTimeVaryingMappedFixedValue(
                    self._region.rname, name, 'U',
                    SpatialVectorList.fromElement(
                        self._db.getElement(xpath + '/velocityInlet/velocity/component/spatialDistribution')).dataFrame())
            elif profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                return self._constructUniformFixedValue(
                    xpath + '/velocityInlet/velocity/component/temporalDistribution/piecewiseLinear',
                    self.TableType.TEMPORAL_VECTOR_LIST)
            elif profile == VelocityProfile.TURBULENT_INLET:
                return self._constructTurbulentInlet(xpath + '/velocityInlet/velocity/component')
            elif profile == VelocityProfile.MAPPED_INTERNAL_VALUE:
                return self._constructMappedInternalValue(xpath + '/velocityInlet/velocity/component')
            elif profile == VelocityProfile.EXTERNAL_MAPPED:
                return self._constructExternalMappedVector()
            elif profile == VelocityProfile.CODED:
                return self._constructCodedInlet(xpath + '/velocityInlet/velocity/component/coded')
        elif coordinateSystem == CoordinateSystem.LOCAL_CYLINDRICAL:
            return self._constructCylindricalInletVelocity(xpath)

    def _constructTurbulentInlet(self, xpath):
        # LES synthetic-eddy inlet (e.g. pitzDailyLES). The `constant` vector is the
        # mean reference velocity; fluctuationScale is the per-component RMS fraction.
        ref = self._db.getVector(xpath + '/constant')
        return {
            'type': 'turbulentInlet',
            'referenceField': ('uniform', ref),
            'fluctuationScale': self._db.getVector(xpath + '/fluctuationScale'),
            'value': ('uniform', ref)
        }

    def _constructMappedInternalValue(self, xpath):
        # Recycling / developed inlet (e.g. pitzDailyLESDevelopedInlet): sample the
        # internal field at the mapped patch and re-scale to `average`.
        avg = self._db.getVector(xpath + '/constant')
        return {
            'type': 'mappedInternalValue',
            'interpolationScheme': self._db.getValue(xpath + '/mappedInterpolationScheme'),
            'average': avg,
            'value': ('uniform', avg)
        }

    def _constructCodedInlet(self, xpath):
        # Structured coded (expression) inlet. The C++ body is authored in a
        # labelled widget and serialised via PyFoam Codestream to the exact
        # #{ ... #}; form. Two shapes: a patch-field codedFixedValue (pipeCyclic
        # swirl) or a spatially-uniform coded uniformFixedValue (pitzDailyPulse).
        from PyFoam.Basics.DataStructures import Codestream
        codedType = self._db.getValue(xpath + '/type')
        name = self._db.getValue(xpath + '/name')
        code = self._db.getValue(xpath + '/code')
        codeInclude = self._db.getValue(xpath + '/codeInclude') if self._db.exists(xpath + '/codeInclude') else ''

        if codedType == 'uniformCoded':
            data = {
                'type': 'uniformFixedValue',
                'uniformValue': 'coded',
                'name': name,
            }
            if codeInclude.strip():
                data['codeInclude'] = Codestream(codeInclude)
            data['code'] = Codestream(code)
            return data

        # default: codedFixedValue
        data = {
            'type': 'codedFixedValue',
            'name': name,
        }
        if codeInclude.strip():
            data['codeInclude'] = Codestream(codeInclude)
        data['code'] = Codestream(code)
        data['value'] = ('uniform', self._initialValue)
        return data

    def _constructFarfieldRiemannU(self, xpath):
        gamma = 1.4
        mw = self._db.getMolecularWeight(MaterialDB.getMaterialComposition(xpath + '/species', self._region.mid))
        a = sqrt(gamma * (UNIVERSAL_GAS_CONSTANT / mw)
                 * float(self._db.getValue(xpath + '/farFieldRiemann/staticTemperature')))
        dx, dy, dz = self._db.getFlowDirection(xpath + '/farFieldRiemann/flowDirection')
        dMag = sqrt(dx ** 2 + dy ** 2 + dz ** 2)
        mInf = float(self._db.getValue(xpath + '/farFieldRiemann/machNumber'))
        am = a * mInf / dMag

        return self._constructFarfieldRiemann(xpath + '/farFieldRiemann', [am * dx, am * dy, am * dz])

    def _constructWallU(self, xpath):
        wallMotion = WallMotion(self._db.getValue(xpath + '/wall/velocity/wallMotion/type'))
        if wallMotion == WallMotion.STATIONARY_WALL:
            if self._db.getBool(xpath + '/wall/velocity/wallMotion/stationaryWall/atmosphericWall'):
                return self._constructNoSlip()
            elif self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.NO_SLIP.value:
                return self._constructNoSlip()
            elif self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.MAXWELL_SLIP.value:
                return self._constructMaxwellSlipU(xpath)
            else:
                return self._construcSlip()
        else:
            movingMotion = MovingWallMotion(self._db.getValue(xpath + '/wall/velocity/wallMotion/movingWall/motion'))
            if movingMotion == MovingWallMotion.TRANSLATIONAL_MOTION:
                base = xpath + '/wall/velocity/translationalMovingWall'
                velocity = self._db.getVector(base + '/velocity')
                leaf = base + '/velocityCondition'
                if (self._db.exists(leaf)
                        and self._db.getValue(leaf) == 'translatingWall'):
                    # Imposes only the tangential part (updateCoeffs assigns
                    # U - n(n&U)), so a wall at an angle to the motion cannot
                    # be driven through itself.
                    return self._constructTranslatingWallVelocity(velocity)
                return self._constructFixedValue(velocity)
            elif movingMotion == MovingWallMotion.ROTATIONAL_MOTION:
                return self._constructRotatingWallVelocity(xpath + '/wall/velocity/rotationalMovingWall')
            elif movingMotion == MovingWallMotion.MESH_MOTION:
                # A mesh-moving wall with a slip shear condition follows the mesh
                # displacement but imposes no tangential no-slip (e.g. propeller
                # nonCouple faces): movingWallSlipVelocity, not movingWallVelocity.
                if self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value:
                    return self._constructMovingWallSlipVelocity()
                return self._constructMovingWallVelocity()
            elif movingMotion == MovingWallMotion.MRF_NO_SLIP:
                return self._constructMRFnoSlip()
            elif movingMotion == MovingWallMotion.PRESCRIBED_NORMAL_VELOCITY:
                return self._constructPrescribedNormalVelocity(xpath)

    def _constructTranslatingWallVelocity(self, velocity):
        """A wall that slides in its own plane.

        `U` is the stated wall velocity and is a Function1, so it can be made
        time-varying later; `value` seeds the patch for the first evaluation.
        """
        return {
            'type': 'translatingWallVelocity',
            'U': velocity,
            'value': ('uniform', velocity),
        }

    def _constructPrescribedNormalVelocity(self, xpath):
        # Free-surface floating object (potentialFreeSurfaceOscillatingBox): the box
        # face oscillates with a sine normal velocity, linearly ramped in. Emits
        # fixedNormalInletOutletVelocity with a Function1 (scale·linearRamp × sine).
        base = xpath + '/wall/velocity/prescribedNormalVelocity'
        amp = self._db.getVector(base + '/amplitude')
        freq = self._db.getValue(base + '/frequency')
        ramp = self._db.getValue(base + '/rampDuration')
        fixTang = self._db.getBool(base + '/fixTangentialInflow')
        return {
            'type': 'fixedNormalInletOutletVelocity',
            'fixTangentialInflow': 'true' if fixTang else 'false',
            'normalVelocity': {
                'type': 'uniformFixedValue',
                'uniformValue': {
                    'type': 'scale',
                    'scale': {'type': 'linearRamp', 'start': 0, 'duration': ramp},
                    'value': {'type': 'sine', 'amplitude': amp, 'frequency': freq,
                              'start': 0, 'level': [0.0, 0.0, 0.0]},
                },
            },
            'value': ('uniform', [0.0, 0.0, 0.0]),
        }

    def _constructMRFnoSlip(self):
        # A wall that is no-slip in a rotating MRF cellZone's reference frame:
        # stationary relative to the zone, so it rotates in the absolute frame.
        # OpenFOAM computes the wall velocity from the enclosing MRF zone.
        return {
            'type': 'MRFnoSlip',
            'value': 'uniform (0 0 0)',
        }

    def _constructMaxwellSlipU(self, xpath):
        # Rarefied-gas Maxwell velocity slip (stock OpenFOAM v13
        # maxwellSlipUFvPatchVectorField). Uwall is the wall's own velocity —
        # (0 0 0) for a stationary wall. thermalCreep/curvature are on/off flags.
        mpath = xpath + '/wall/velocity/maxwellSlip'
        return {
            'type': 'maxwellSlipU',
            'accommodationCoeff': self._db.getValue(mpath + '/accommodationCoeff'),
            'Uwall': ('uniform', [0.0, 0.0, 0.0]),
            'thermalCreep': 'on' if self._db.getBool(mpath + '/thermalCreep') else 'off',
            'curvature': 'on' if self._db.getBool(mpath + '/curvature') else 'off',
            # Seed the boundary value at the wall velocity (0), not the region's
            # free-stream init — otherwise the first momentum flux sees the
            # free-stream speed on the wall faces and FPEs before the mixed BC
            # re-evaluates the slip velocity.
            'value': ('uniform', [0.0, 0.0, 0.0]),
        }

    def _constructInterfaceU(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructNoSlip()
        else:
            return self._constructCyclicAMI()

    def _constructCylindricalInletVelocity(self, xpath):
        def table(times, values):
            t = times.split()
            v = values.split()

            return [[t[i], v[i]] for i in range(len(t))]

        profile = VelocityProfile(self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/profile'))
        if profile == VelocityProfile.CONSTANT:
            return {
                'type': 'swirlInletVelocity',
                'origin': self._db.getVector(xpath + '/velocityInlet/velocity/localCylindrical/axisOrigin'),
                'axis': self._db.getVector(xpath + '/velocityInlet/velocity/localCylindrical/axisDirection'),
                'axialVelocity': {
                    'type': 'constant',
                    'value': self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/constant/axialVelocity')
                },
                'radialVelocity': {
                    'type': 'constant',
                    'value': self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/constant/radialVelocity')
                },
                'omega': {
                    'type': 'constant',
                    'value': self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/constant/angularSpeed')
                },
                'value': self._initialValueByTime()
            }
        elif profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
            return {
                'type': 'swirlInletVelocity',
                'origin': self._db.getVector(xpath + '/velocityInlet/velocity/localCylindrical/axisOrigin'),
                'axis': self._db.getVector(xpath + '/velocityInlet/velocity/localCylindrical/axisDirection'),
                'axialVelocity': {
                    'type': 'table',
                    'values': table(
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/t'),
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/u'))
                },
                'radialVelocity': {
                    'type': 'table',
                    'values': table(
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/t'),
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/v'))
                },
                'omega': {
                    'type': 'table',
                    'values': table(
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/t'),
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/omega'))
                },
                'value': self._initialValueByTime()
            }

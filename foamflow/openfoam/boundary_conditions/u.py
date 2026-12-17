#!/usr/bin/env python
# -*- coding: utf-8 -*-

from math import pi, sqrt; from foamflow.openfoam.generation_report import writer_fault
import logging

logger = logging.getLogger(__name__)


from foamflow_core.openfoam.dictionary.dictionary_file import DataClass

from foamflow.base.base import SpatialVectorList
from foamflow.base.boundary.flow_rate_port import FlowRateSpecification
from foamflow.base.boundary.velocity_inlet import VelocitySpecification, VelocityProfile, CoordinateSystem

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.coredb.boundary_db import WallMotion, ShearCondition, MovingWallMotion
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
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
        # FF-0101: is_film_region_solver import removed (no longer used here)
        params = ModelsDB.getFilmParams()
        # Film-BC branch must apply ONLY to the film region; in a coupled case
        # is_film_region_solver() is globally True, so the primary/solid region
        # must be excluded (else its U defaults to noSlip via the film branch).
        # FF-0101: asked positively -- "is this the FILM region" -- rather
        # than "any region but the one named primary" (see
        # ModelsDB.isFilmRegion for how the old form misfired).
        is_film_region = ModelsDB.isFilmRegion(self._region.rname, params)

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)
            # The patch under construction, so the constructors that take no
            # xpath (pressureInletOutletVelocity) can still read a per-patch
            # optional leaf.
            self._currentBcid = bcid

            if is_film_region and _constraint_entry(self, bcid, type_) is None:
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
                    # MA-031: Cs (filmSurfaceVelocityFvPatchVectorField.C:42, default 0): written only
                    # when set, ahead of `value` as the cylinder tutorials order it.
                    cs = float(film_bc.get('surfaceVelocityCs', 0.0) or 0.0)
                    if cs != 0.0:
                        field[name] = {'type': 'filmSurfaceVelocity', 'Cs': cs, 'value': field[name]['value']}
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
                    phase_participates, phase_role, granular_config, is_kinetic_theory)
                if is_multiphase_euler(rname=self._region.rname):
                    _ph = phase_name(self)
                    _mid = phase_mid(self._region.rname, _ph) if _ph is not None else None
                    if _mid is not None:
                        # Granular (kinetic-theory) dispersed phase: walls use the
                        # JohnsonJacksonParticleSlip partial-slip law; confined
                        # flow patches pin the solid velocity (tutorial
                        # fluidisedBed: inlet/outlet fixedValue (0 0 0)).
                        if phase_role(self._region.rname, _mid) == 'granular':
                            if type_ == BoundaryType.WALL.value and not is_kinetic_theory(self._region.rname, _mid):
                                # FA-A19-3: phasePressure walls pin the solid
                                # (fluidisedBedLaminar/0/U.particles:36-40).
                                field[name] = {'type': 'fixedValue', 'value': ('uniform', [0.0, 0.0, 0.0])}
                            elif type_ == BoundaryType.WALL.value:
                                _spec = 0.01
                                try:
                                    _cfg = granular_config(self._region.rname, _mid)
                                    if _cfg is not None:
                                        _spec = float(_cfg._value('specularityCoefficient', '0.01'))
                                except Exception as exc:
                                    writer_fault('u._constructBoundaryField', exc); logger.debug('granular config unavailable; using '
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
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructPressureInletU(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletU(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructPressureInletOutletVelocity()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructPressureInletOutletVelocity()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructAtmBoundaryLayerInletVelocity(name)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructVariableHeightFlowRateInletVelocity(self._db.getValue(xpath + '/openChannelInlet/volumeFlowRate'))),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructOutletPhaseMeanVelocity(self._db.getValue(xpath + '/openChannelOutlet/meanVelocity'))),
                BoundaryType.PLENUM.value:              (lambda: self._constructPressureInletVelocity()),
                BoundaryType.WAVE.value:                (lambda: self._constructWaveVelocity()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructOutflowU(xpath)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreestreamVelocity(xpath + '/freeStream')),


                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(self._db.getVector(xpath + '/supersonicInflow/velocity'))),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructSupersonicFreestream(xpath + '/supersonicFreestream')),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: _membraneU(self, xpath) or _adsorptionU(self, xpath) or self._constructWallU(xpath)),  # FA-RF3-5, D9 GAP-V03-2
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructThermoCoupledWallU(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceU(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructFlowRateInletVelocity(self, xpath):
        data = _eulerPhaseRate(self, xpath, self._constructFlowRateInletVelocityBase(xpath))  # D9 FA-A74-3
        data = _withRateFunction1(self, xpath, data)  # D1: GAP-V03-102
        data = self._withSwirl(xpath, data)  # GAP-V03-49
        return self._withFlowRateRamp(xpath, data)

    def _withFlowRateRamp(self, xpath, data):
        """GG-275: wrap the flow-rate Function1 in `scale { linearRamp }`.

        v13 reads volumetricFlowRate / massFlowRate / meanVelocity as a Function1;
        aeratedStirredTankMRF 0/U.gas writes `type scale; scale { type linearRamp;
        start 5; duration 0.1; } value 1.12 [m^3/min]`. Both optional leaves must be set.
        """
        if not isinstance(data, dict):
            return data
        start = xpath + '/flowRate/rampStart'
        duration = xpath + '/flowRate/rampDuration'
        try:
            if not (self._db.exists(start) and self._db.exists(duration)) or float(self._db.getValue(duration)) <= 0:  # FA-A79-13: Ramp.H:126
                return data
            ramp = {'type': 'linearRamp', 'start': float(self._db.getValue(start)),
                    'duration': float(self._db.getValue(duration))}
            ramp = _rampShape(self, xpath, ramp)  # GAP-V03-80..86
        except (LookupError, ValueError, TypeError):
            return data
        for key in ('volumetricFlowRate', 'massFlowRate', 'meanVelocity'):
            value = data.get(key)
            if value is None or not isinstance(value, (str, int, float, tuple, dict)):  # D1: a Function1 dict
                continue
            if isinstance(value, tuple) and value[0] == 'constant':  # ('constant', v) -> the bare value inside `scale`
                value = value[-1]
            data[key] = {'type': 'scale', 'scale': ramp, 'value': value}
        return data

    def _constructFlowRateInletVelocityBase(self, xpath):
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
            data = {
                'type': 'flowRateInletVelocity',
                'volumetricFlowRate': self._db.getValue(xpath + '/flowRate/volumeFlowRate'),
                'value': _seed if _seed is not None else self._initialValueByTime(),
                'massFlowRate': REMOVE_KEY,
                'rhoInlet': REMOVE_KEY,
                'meanVelocity': REMOVE_KEY,
                'profile': REMOVE_KEY,
            }
            # FF-P006 F4: v13 reads `profile` independently of the flow-rate
            # form (flowRateInletVelocityFvPatchVectorField.C reads it in the
            # dictionary constructor and applies it in updateValues for every
            # form), so a volumetric rate is shaped by it too.
            if self._db.exists(xpath + '/flowRate/profile'):
                _prof = self._db.getValue(xpath + '/flowRate/profile').strip()
                if _prof and _prof != 'constant':
                    data['profile'] = _prof
            return data
        elif spec == FlowRateSpecification.MASS_FLOW_RATE.value:
            # R2-fix2 I (WB-074): v13 reads rhoInlet only when no `rho` field
            # is registered (flowRateInletVelocityFvPatchVectorField.C:103-121).
            # A multiphase solver registers the mixture rho, and the region
            # density is the primary phase's (air on a water inlet), so the
            # entry is left out there (compressibleVoF/angledDuct has none).
            from foamflow.coredb.region_db import RegionDB
            data = {
                'type': 'flowRateInletVelocity',
                'massFlowRate': self._db.getValue(xpath + '/flowRate/massFlowRate'),
                'rhoInlet': (REMOVE_KEY if RegionDB.isMultiphaseRegion(self._region.rname)
                             else self._region.density),
                'value': _seed if _seed is not None else self._initialValueByTime(),
                'volumetricFlowRate': REMOVE_KEY,
                'meanVelocity': REMOVE_KEY,
                'profile': REMOVE_KEY,
            }
            # FA-A74-4: multiphaseEuler registers only rho.<phase>, so the mass
            # rate names the phase density (flowRateInletVelocityFvPatchVectorField.C:194;
            # tutorials/multiphaseEuler/titaniaSynthesis/0/U.vapour:28 `rho rho.vapour`).
            from foamflow.openfoam.v13 import euler_bc_policy
            _ph = euler_bc_policy.phase_name(self)
            if _ph and euler_bc_policy.is_multiphase_euler(rname=self._region.rname):
                data['rho'] = f'rho.{_ph}'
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
        # FA-A11-3: the other form's keys are deleted from a merged 0/U; v13 reads
        # volumetricFlowRate first (flowRateOutletVelocityFvPatchVectorField.C:88-100).
        from foamflow.openfoam.boundary_conditions.boundary_condition import REMOVE_KEY
        spec = self._db.getValue(xpath + '/flowRate/specification')
        if spec == FlowRateSpecification.VOLUME_FLOW_RATE.value:
            return {
                'type': 'flowRateOutletVelocity',
                'volumetricFlowRate': self._db.getValue(xpath + '/flowRate/volumeFlowRate'),
                'value': self._initialValueByTime(),
                'massFlowRate': REMOVE_KEY,
                'rhoOutlet': REMOVE_KEY,
            }
        elif spec == FlowRateSpecification.MASS_FLOW_RATE.value:
            return {
                'type': 'flowRateOutletVelocity',
                'massFlowRate': self._db.getValue(xpath + '/flowRate/massFlowRate'),
                'rhoOutlet': self._region.density,
                'value': self._initialValueByTime(),
                'volumetricFlowRate': REMOVE_KEY,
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

    def _constructPressureInletOutletVelocity(self, xpath=None):
        bc_type = 'pressureInletOutletVelocity'
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver(self._region.rname)
            if cmd and cmd.solver_module == 'isothermalFluid' and _freeSurfaceOutlet(self, xpath) and _potentialFreeSurface(getattr(getattr(self, '_region', None), 'rname', '')):  # FF-H1327; OD-x2 FF-H1361
                from foamflow.openfoam.v13.adapters.base import gravity_enabled
                if gravity_enabled():
                    bc_type = 'pressureInletOutletParSlipVelocity'
        except Exception as exc:
            writer_fault('u._constructPressureInletOutletVelocity', exc); logger.debug('solver probe failed; keeping pressureInletOutletVelocity',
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
        # GG-245: pressureInletOutletVelocity reads tangentialVelocity as a Function1
        # (pressureInletOutletVelocityFvPatchVectorField.C:50-55; refValue = tV - n(n.tV),
        # :105-110). DTCHull / planingHull atmosphere patches state (-1.668 0 0). A LIST
        # so PyFoam renders (x y z). ParSlip does not read it.
        if xpath and bc_type == 'pressureInletOutletVelocity':
            # GG-245: the dedicated Tangential Velocity entry outranks the Backflow
            # Velocity edit. It is a Function1: three components, or a macro such
            # as $internalField (DTCHull / planingHull state that), or any other
            # Function1 text, written as typed.
            _tv = xpath + '/pressureOutlet/tangentialVelocity'
            _tvText = str(self._db.getValue(_tv) or '').strip() if self._db.exists(_tv) else ''
            if _tvText:
                if _tvText == 'internalField':
                    # Stored without the '$': CoreDBReader resolves a leading '$' as a
                    # DB parameter reference. The dialog maps both spellings to this.
                    res['tangentialVelocity'] = _initialVelocityList(self)  # FF-1117h: not the macro
                    return res
                _parts = _tvText.replace('(', ' ').replace(')', ' ').replace(',', ' ').split()
                try:
                    res['tangentialVelocity'] = ([float(q) for q in _parts] if len(_parts) == 3
                                                 else _tvText)
                except ValueError:
                    res['tangentialVelocity'] = _tvText
                return res
            leaf = xpath + '/pressureOutlet/backflowVelocityValue'
            try:
                parts = str(self._db.getValue(leaf) if self._db.exists(leaf) else '').replace('(', ' ').replace(')', ' ').split()
                if len(parts) == 3:
                    res['tangentialVelocity'] = [float(q) for q in parts]
            except (LookupError, ValueError, TypeError):
                logger.debug('tangentialVelocity skipped', exc_info=True)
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
        if str(_vt).strip() == 'matchedFlowRate':
            return self._constructMatchedFlowRateOutlet(xpath)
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
            from foamflow.openfoam.boundary_conditions.p import _refuseWaveTransmissive
            _refuseWaveTransmissive(self._db, xpath)
            t = 300
            if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
                t = float(self._db.getValue(xpath + '/pressureOutlet/backflowTotalTemperature'))
            return self._constructWaveTransmissive(xpath, t, gammaBase=xpath + '/pressureOutlet')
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
        return self._constructPressureInletOutletVelocity(xpath)

    def _constructFluxCorrectedVelocity(self):
        """Velocity taken from the flux at an outflow patch."""
        return {
            'type': 'fluxCorrectedVelocity',
        }

    def _constructAtmBoundaryLayerInletVelocity(self, name=None):
        # Foundation v13 has only the stock atmBoundaryLayerInletVelocity; the
        # NextFOAM Pasquill-stability variant does not exist in v13.
        return self._constructAtmBoundaryLayerInlet('atmBoundaryLayerInletVelocity', name)

    def _constructVariableHeightFlowRateInletVelocity(self, flowRate):
        return {
            'type': 'variableHeightFlowRateInletVelocity',
            'alpha': 'alpha.' + MaterialDB.getOpenfoamName(_openChannelLiquid(self._region)),  # FA-A38-4
            'flowRate': flowRate,
            'value': self._initialValueByTime()
        }

    def _constructOutletPhaseMeanVelocity(self, UnMean):
        # v13 reads the mean normal velocity as "UnMean" (a Function1), not
        # "Umean" — outletPhaseMeanVelocityFvPatchVectorField.C. The wrong key
        # aborts decomposePar/foamRun with "keyword UnMean is undefined".
        return {
            'type': 'outletPhaseMeanVelocity',
            'alpha': 'alpha.' + MaterialDB.getOpenfoamName(_openChannelLiquid(self._region)),  # FA-A38-4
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
        return _withSupersonicFreestreamFields(self, xpath, {  # MRMP: T/p/psi named per module
            'type': 'supersonicFreestream',
            # UInf is read as a bare vector (dict.lookup >> vector), NOT a Field:
            # 'uniform (...)' makes the solver fatal in Istream::readBegin.
            'UInf': UInf,
            'pInf': self._db.getValue(xpath + '/staticPressure'),
            'TInf': self._db.getValue(xpath + '/staticTemperature'),
            'gamma': self._db.getValue(xpath + '/gamma'),
            'value': ('uniform', UInf),
        })

    def _constructFreestreamVelocity(self, xpath):
        dx, dy, dz = self._db.getFlowDirection(xpath + '/flowDirection')
        dMag = sqrt(dx ** 2 + dy ** 2 + dz ** 2)
        speed = float(self._db.getValue(xpath + '/speed'))
        am = speed / dMag
        value = [am * dx, am * dy, am * dz]

        if self._db.exists(xpath + '/mrfFrame') and self._db.getValue(xpath + '/mrfFrame') == 'true':
            # GAP-V03-1: v13 MRFFreestreamVelocityFvPatchVectorField.C:41 reads freestreamValue0
            # (a bare vector) and rotates it with the MRF zone; MRFPatchField.C:37,52-80 resolves
            # the zone by MRFZoneName, required with two or more zones.
            from foamflow.openfoam.v13.wall_bc_availability import mrfZoneCount, mrfZoneKeyword, mrfZoneNames
            zone = (self._db.getValue(xpath + '/mrfZone') if self._db.exists(xpath + '/mrfZone') else '') or ''
            count = mrfZoneCount(self._region.rname, self._db)
            if count == 0:
                raise ValueError('the free stream is fixed in an MRF frame, but no cell zone of the region is MRF '
                                 '(OpenFOAM stops with "There are no MRF zones").')
            zoneName = ''
            if count > 1:
                if zone not in mrfZoneNames(self._region.rname, self._db):
                    raise ValueError('the free stream is fixed in an MRF frame; choose one of the region\'s {0} MRF '
                                     'cell zones (OpenFOAM stops with "MRFZoneName not specified").'.format(count))
                zoneName = mrfZoneKeyword(zone)
            entry = {
                'type': 'MRFFreestreamVelocity',
                'freestreamValue0': value,
                'freestreamValue': ('uniform', value),
            }
            if zoneName:
                entry['MRFZoneName'] = zoneName
            return entry

        return {
            'type': 'freestreamVelocity',
            'freestreamValue': ('uniform', value)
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
        _seed = self._patchVelocitySeed('/wall')  # FA-A38-3: movingWallSlipVelocityFvPatchVectorField.C:61-64 reads value
        return {
            'type': 'movingWallSlipVelocity',
            'value': ('uniform', _seed) if _seed is not None else 'uniform (0 0 0)'}

    def _constructRotatingWallVelocity(self, xpath):
        return {
            'type': 'rotatingWallVelocity',
            'origin': self._db.getVector(xpath + '/rotationAxisOrigin'),
            'axis': self._db.getVector(xpath + '/rotationAxisDirection'),
            'omega': float(self._db.getValue(xpath + '/speed')) * 2 * pi / 60,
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
        if _ph is not None and is_dense_particle_carrier(rname=self._region.rname):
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
        if is_multiphase_euler(rname=self._region.rname) and _ph is not None:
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
                    'inletVelocity': ('uniform', _eulerPhaseU(self, xpath, _ph)),  # D9 FA-RF2-3
                    'alpha': f'alpha.{_ph}',
                    'value': self._initialValueByTime(),
                }
            return _eulerInletU(self, xpath, name, _ph)  # R2-fix C LWB-137/121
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
                return self._constructMappedInternalValue(xpath + '/velocityInlet/velocity/component', name)
            elif profile == VelocityProfile.EXTERNAL_MAPPED:
                return self._constructExternalMappedVector()
            elif profile == VelocityProfile.MAPPED_VALUE:
                return self._constructMappedValue(xpath + '/velocityInlet/velocity/component', name)
            elif profile in (VelocityProfile.MAPPED_FLOW_RATE_VELOCITY, VelocityProfile.MAPPED_VELOCITY_FLUX):
                # GAP-V03-27: mappedFlowRateVelocityFvPatchVectorField.C:44-55; GAP-V03-28:
                # mappedVelocityFluxFvPatchField.C:43-52. nbrPhi/phi/rho by name (defaults),
                # `value` required; the mesh patch must map from a different patch.
                data = self._constructMappedValue(xpath + '/velocityInlet/velocity/component', name,
                                                  average=False)
                data['type'] = profile.value
                return data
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

    def _constructMappedInternalValue(self, xpath, name):
        # Recycling / developed inlet (e.g. pitzDailyLESDevelopedInlet): sample the
        # internal field at the mapped patch and re-scale to `average`.
        avg = self._db.getVector(xpath + '/constant')
        data = {
            'type': 'mappedInternalValue',
            'interpolationScheme': self._db.getValue(xpath + '/mappedInterpolationScheme') if self._db.exists(xpath + '/mappedInterpolationScheme') else 'cell',  # FA-A11-1
            'average': avg,
        }
        # FF-P006: without a mapper v13 stops on an ordinary patch.
        offset = self._mappedInternalOffset(name, xpath + '/mappedOffset')
        if offset is not None:
            data['offset'] = offset
        data['value'] = ('uniform', avg)
        return data

    def _constructMappedValue(self, xpath, name, value=None, average=True):
        """GAP-JOIN-3, GAP-V08-9: OpenFOAM 13 mappedValueFvPatchField.C:121-160.

        `field` defaults to the field's own name and is not written; `setAverage`
        defaults to found("average"), so `average` alone switches it on; `value`
        is required (fixedValue base). The mapper must come from a mapped mesh
        patch, else v13 stops (C:150-160).
        """
        meshType = self._meshPatchType(name)
        if meshType and (not meshType.startswith('mapped') or meshType == 'mappedInternal'):
            raise ValueError(f'mappedValue on patch {name}: the mesh patch is {meshType}, '
                             f'not a mapped patch, so OpenFOAM finds no sample patch')
        const = self._db.getVector(xpath + '/constant')
        data = {'type': 'mappedValue'}
        if average and self._db.exists(xpath + '/mappedSetAverage') \
                and self._db.getValue(xpath + '/mappedSetAverage') == 'true':
            data['average'] = const
        data['value'] = ('uniform', const if value is None else value)
        return data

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

    # _constructFarfieldRiemannU removed (T9 R1): no v13 farfieldRiemann











    def _constructWallU(self, xpath):
        wallMotion = WallMotion(self._db.getValue(xpath + '/wall/velocity/wallMotion/type'))
        if wallMotion == WallMotion.STATIONARY_WALL:
            if self._db.getBool(xpath + '/wall/velocity/wallMotion/stationaryWall/atmosphericWall'):
                return self._constructNoSlip()
            elif self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.NO_SLIP.value:
                return self._constructNoSlip()
            elif self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.MAXWELL_SLIP.value:
                return self._constructMaxwellSlipU(xpath)
            elif self._db.getValue(xpath + '/wall/velocity/shearCondition') in (
                    ShearCondition.FIXED_NORMAL_SLIP.value, ShearCondition.FIXED_SHEAR_STRESS.value):
                return self._constructStepEShear(xpath)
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
                return self._constructMRFnoSlip(xpath)
            elif movingMotion == MovingWallMotion.PRESCRIBED_NORMAL_VELOCITY:
                return self._constructPrescribedNormalVelocity(xpath)

    def _constructTranslatingWallVelocity(self, velocity):
        """A wall that slides in its own plane.

        `U` is the stated wall velocity and is a Function1, so it can be made
        time-varying later (v13 never reads `value` here).
        """
        return {
            'type': 'translatingWallVelocity',
            'U': velocity,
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
        sine = {'type': 'sine', 'amplitude': amp, 'frequency': freq,
                'start': 0, 'level': [0.0, 0.0, 0.0]}
        # rampDuration 0 is the schema default and the value the dialog seeds,
        # but v13 linearRamp divides by it (Ramp.H:126, (t - start)/duration):
        # 0/0 at construction is a SIGFPE (FF-P006 b9-4). No ramp means the
        # sine alone, so drop the scale wrapper rather than write duration 0.
        try:
            unramped = float(ramp) <= 0
        except (TypeError, ValueError):
            unramped = False    # a parameter expression: leave it to the user
        uniformValue = sine if unramped else {
            'type': 'scale',
            'scale': {'type': 'linearRamp', 'start': 0, 'duration': ramp},
            'value': sine,
        }
        return {
            'type': 'fixedNormalInletOutletVelocity',
            'fixTangentialInflow': 'true' if fixTang else 'false',
            'normalVelocity': {
                'type': 'uniformFixedValue',
                'uniformValue': uniformValue,
            },
            'value': ('uniform', [0.0, 0.0, 0.0]),
        }

    def _constructMRFnoSlip(self, xpath=None):
        # A wall that is no-slip in a rotating MRF cellZone's reference frame:
        # stationary relative to the zone, so it rotates in the absolute frame.
        # OpenFOAM computes the wall velocity from the enclosing MRF zone.
        # v13 MRFPatchField::MRFzone resolves the zone by MRFZoneName, and
        # without it only when the region has exactly one: with two or more
        # the wall's chosen zone is written as MRFZoneName (schema v63), and a
        # missing or unknown zone is refused rather than written into a case
        # foamRun aborts on (FF-P006 b9-9, b10-8).
        from foamflow.openfoam.v13.wall_bc_availability import (
            mrfNoSlipFrameError, mrfNoSlipZoneName, mrfZoneCount, wallMrfZone)
        zone = wallMrfZone(self._db, xpath) if xpath else ''
        reason = mrfNoSlipFrameError(self._region.rname, zone, self._db)  # GG-357
        if reason:
            raise ValueError(reason)
        if mrfZoneCount(self._region.rname, self._db) <= 1:
            zone = ''
        zoneName = mrfNoSlipZoneName(self._region.rname, zone, self._db)[0]
        # GAP-V08-12: with the slip shear condition the frame-fixed wall is MRFslip
        # (MRFslipFvPatchVectorField.C:36-54, same `value` and MRFZoneName keys).
        slip = (bool(xpath) and self._db.getValue(xpath + '/wall/velocity/shearCondition')
                == ShearCondition.SLIP.value)
        entry = {
            'type': 'MRFslip' if slip else 'MRFnoSlip',
            'value': 'uniform (0 0 0)',
        }
        if zoneName:
            entry['MRFZoneName'] = zoneName
        return entry

    def _constructMaxwellSlipU(self, xpath):
        # Rarefied-gas Maxwell velocity slip (stock OpenFOAM v13
        # maxwellSlipUFvPatchVectorField). Uwall is the wall's own velocity —
        # (0 0 0) for a stationary wall. thermalCreep/curvature are on/off flags.
        mpath = xpath + '/wall/velocity/maxwellSlip'
        # maxwellSlipU is linked into libshockFluid only; any other solver
        # module aborts on "Unknown patchField type maxwellSlipU" (FF-P006 b9-9).
        from foamflow.openfoam.v13.wall_bc_availability import maxwellSlipAvailable
        ok, reason = maxwellSlipAvailable(self._region.rname)
        if not ok:
            raise ValueError(reason)
        # The curvature term is (mu/rho) n & devTau, identically zero in an
        # inviscid gas -- and v13 cannot evaluate it there: it reads the patch
        # field devTauCorrFlux, which only a momentum transport model
        # registers, and shockFluid builds none when mu is 0 (the Inviscid
        # model writes mu 0). Curvature on then aborts the first step in
        # maxwellSlipUFvPatchVectorField::updateCoeffs (b9-11). shockFluid
        # decides "inviscid" from max(mu) alone, so a laminar case with a
        # material viscosity of 0 is inviscid too (b10-8).
        from foamflow.openfoam.v13.wall_bc_availability import regionIsInviscid
        curvature = (self._db.getBool(mpath + '/curvature')
                     and not regionIsInviscid(self._region.rname, self._db))
        return {
            'type': 'maxwellSlipU',
            'accommodationCoeff': self._db.getValue(mpath + '/accommodationCoeff'),
            'Uwall': ('uniform', [0.0, 0.0, 0.0]),
            'thermalCreep': 'on' if self._db.getBool(mpath + '/thermalCreep') else 'off',
            'curvature': 'on' if curvature else 'off',
            # Seed the boundary value at the wall velocity (0), not the region's
            # free-stream init — otherwise the first momentum flux sees the
            # free-stream speed on the wall faces and FPEs before the mixed BC
            # re-evaluates the slip velocity.
            'value': ('uniform', [0.0, 0.0, 0.0]),
        }

    def _constructThermoCoupledWallU(self, xpath):
        """A CHT interface is a no-slip wall unless its shear condition is slip:
        reverseBurner's gas side of gas_to_solid is frictionless (0/gas/U
        `slip`) while its turbulence fields keep their wall functions (GG-205)."""
        if self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value:
            return self._construcSlip()
        # GAP-V03-32: movingMappedWallVelocityFvPatchVectorField.C:36-45 reads only
        # `value` (engine2Valve2D/0/fluid/U:50: value uniform (0 0 0)).
        if (self._db.getValue(xpath + '/wall/velocity/wallMotion/type') == WallMotion.MOVING_WALL.value
                and self._db.getValue(xpath + '/wall/velocity/wallMotion/movingWall/motion')
                == MovingWallMotion.MESH_MOTION.value):
            return {'type': 'movingMappedWallVelocity', 'value': ('uniform', [0, 0, 0])}
        return self._constructNoSlip()

    def _constructInterfaceU(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:  # PF-19: slip as v13 CHT/reverseBurner/0/gas/U gas_to_solid
            return self._construcSlip() if self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value else self._constructNoSlip()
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
                # FA-A38-1: the dialog takes rpm; omega1.C:37-59 reads `rpm` in rpm.
                'rpm': {
                    'type': 'constant',
                    'value': self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/constant/angularSpeed')
                },
                'value': self._initialValueByTime()
            }
        elif profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
            # FF-P006 F2: v13 swirlInletVelocity reads axialVelocity and
            # radialVelocity as Function2s of (time, radius). v13 registers no
            # Function2 `table` ("Unknown Function2 type table"), so a time
            # table is wrapped in Function2 `function1`, whose `value1` is a
            # Function1 of the FIRST argument -- time. omega is a Function1 of
            # time already and keeps the plain table.
            return {
                'type': 'swirlInletVelocity',
                'origin': self._db.getVector(xpath + '/velocityInlet/velocity/localCylindrical/axisOrigin'),
                'axis': self._db.getVector(xpath + '/velocityInlet/velocity/localCylindrical/axisDirection'),
                'axialVelocity': {
                    'type': 'function1',
                    'value1': {
                        'type': 'table',
                        'values': table(
                            self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/t'),
                            self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/u'))
                    },
                },
                'radialVelocity': {
                    'type': 'function1',
                    'value1': {
                        'type': 'table',
                        'values': table(
                            self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/t'),
                            self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/v'))
                    },
                },
                'omega': {
                    'type': 'table',
                    'values': table(
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/t'),
                        self._db.getValue(xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution/omega'))
                },
                'value': self._initialValueByTime()
            }


def _eulerInletU(bc, xpath, name, phase):
    """A multiphaseEuler velocity inlet for one phase (non-interstitial).

    R2-fix C (LWB-137, LWB-121): every profile other than interstitial was
    written fixedValue(initial value), so a Mapped Internal (developed/
    recycling) inlet never reached 0/U.<phase>. The v13 wallBoiling tutorials
    (wallBoilingIATE, wallBoilingPolydisperse, wallBoilingPolydisperseTwoGroups,
    CHT/wallBoiling) write mappedInternalValue on every phase's inlet, with
    `average` on the continuous liquid only; the gas has no `average`, so
    setAverage is off for it (mappedInternalValueFvPatchField.C:73,
    `setAverage` defaults to `dict.found("average")`). Any other profile keeps
    the deliberate inlet==init coupling (fixedValue of the phase initial U).
    """
    from foamflow.openfoam.v13.euler_bc_policy import is_continuous, phase_mid
    comp = xpath + '/velocityInlet/velocity/component'
    try:
        cprofile = (bc._db.getValue(comp + '/profile')
                    if bc._db.getValue(xpath + '/velocityInlet/velocity/specification')
                    == VelocitySpecification.COMPONENT.value else None)
    except Exception as exc:
        writer_fault('u._eulerInletU', exc); cprofile = None
    if cprofile == VelocityProfile.MAPPED_VALUE.value:
        # GAP-JOIN-3: Grossetete/0/U.gas, U.liquid: mappedValue on every phase,
        # value = the phase's initial U; `average` only on the continuous phase.
        return bc._constructMappedValue(
            comp, name, value=bc._initialValue,
            average=is_continuous(bc._region.rname, phase_mid(bc._region.rname, phase)))
    mapped = cprofile == VelocityProfile.MAPPED_INTERNAL_VALUE.value
    if not mapped:
        return bc._constructFixedValue(_eulerPhaseU(bc, xpath, phase))  # D9 FA-RF2-3
    data = bc._constructMappedInternalValue(comp, name)
    if not is_continuous(bc._region.rname, phase_mid(bc._region.rname, phase)):
        data.pop('average', None)
        data['value'] = ('uniform', bc._initialValue)
    return data


def _openChannelLiquid(region):
    """FA-A38-4. The phase the Open Channel flowRate / UnMean apply to: the
    liquid (variableHeightFlowRateInletVelocity...C:43-51,
    outletPhaseMeanVelocity...C:45-53 read alpha as that phase). The first
    liquid among the secondary materials, then the primary; the first
    secondary material when none is liquid (the former choice)."""
    from foamflow.base.material.material import Phase
    for mid in [*region.secondaryMaterials, region.mid]:
        try:
            if MaterialDB.getPhase(mid) == Phase.LIQUID:
                return mid
        except (LookupError, ValueError):
            continue
    return region.secondaryMaterials[0]


def _eulerPhaseU(bc, xpath, phase):
    """D9 FA-RF2-3: this phase's own inlet velocity (one U.<phase> each).

    The per-phase row of the velocity inlet; a project without one keeps the
    phase initial U it wrote before.
    """
    from foamflow.openfoam.v13 import euler_phase_inlets
    from foamflow.openfoam.v13.euler_bc_policy import phase_mid
    v = euler_phase_inlets.stored_velocity(bc._db, xpath, phase_mid(bc._region.rname, phase))
    return v if v is not None else bc._initialValue


def _eulerPhaseRate(bc, xpath, data):
    """D9 FA-A74-3: a multiphaseEuler flow-rate inlet carries this phase's own rate.

    OpenFOAM 13 divides the rate by alpha*rho*area when `alpha` is named
    (flowRateInletVelocityFvPatchVectorField.C:152, :325-330), so the phase
    enters at the rate the user gave it, the aeratedStirredTankMRF form
    (0/U.gas: `alpha alpha.gas`). A phase with no fraction at the inlet does not
    enter: fixedValue (0 0 0) as that tutorial's U.liquid. Without a saved row the
    shared rate is written as before.
    """
    if not isinstance(data, dict):
        return data
    from foamflow.openfoam.v13 import euler_bc_policy, euler_phase_inlets
    ph = euler_bc_policy.phase_name(bc)
    if not ph or not euler_bc_policy.is_multiphase_euler(rname=bc._region.rname):
        return data
    mid = euler_bc_policy.phase_mid(bc._region.rname, ph)
    bc_xpath = xpath[:-len(euler_phase_inlets.FLOW_RATE_INLET)] if xpath.endswith(
        euler_phase_inlets.FLOW_RATE_INLET) else xpath
    rate = euler_phase_inlets.stored_flow_rate(bc._db, bc_xpath, mid)
    if rate is None:
        return data
    fraction = euler_phase_inlets.inlet_fraction(
        bc._db, bc_xpath, mid, euler_bc_policy.is_continuous(bc._region.rname, mid))
    if fraction <= euler_phase_inlets.EPS:
        return bc._constructFixedValue([0.0, 0.0, 0.0])
    for key in ('volumetricFlowRate', 'massFlowRate', 'meanVelocity'):
        if key in data and isinstance(data[key], (str, int, float, tuple)):
            data[key] = ('constant', rate) if key == 'meanVelocity' else rate
    data['alpha'] = f'alpha.{ph}'
    return data


def _adsorptionU(bc, xpath):
    # D9 GAP-V03-2: an adsorbing wall carries specieTransferVelocity
    # (adsorptionMassFractionFvPatchScalarField.H:31-32).
    from foamflow.openfoam.boundary_conditions import adsorption
    return adsorption.velocity_bc(bc._db, xpath)


def _membraneU(bc, xpath):
    # FA-RF3-5: a membrane wall carries the transferred mass flux
    # (multicomponentFluid/membrane/0/U: specieTransferVelocity).
    from foamflow.openfoam.boundary_conditions import gbcs_thermal
    return gbcs_thermal.membrane_velocity(bc._db, xpath)


# Step E (GAP-JOIN-1, GAP-V03-23): two further stationary-wall shear conditions.
def _shearCoeff(self, xpath, leaf):
    p = xpath + '/wall/velocity/shearCoeffs/' + leaf
    text = (self._db.getValue(p) if self._db.exists(p) else '') or '0 0 0'
    return [float(c) for c in str(text).split()]


def _constructStepEShear(self, xpath):
    if self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.FIXED_NORMAL_SLIP.value:
        # fixedNormalSlipFvPatchField.C:53: `fixedValue` required; the patch-normal
        # component is set to that of fixedValue, the tangential part slips.
        return {'type': 'fixedNormalSlip',
                'fixedValue': ('uniform', self._shearCoeff(xpath, 'normalSlipValue'))}
    # fixedShearStressFvPatchVectorField.C:43: tau [m2/s2], default zero; the value is
    # the patch-internal field (:45), so `value` is not read.
    return {'type': 'fixedShearStress', 'tau': self._shearCoeff(xpath, 'tau')}


U._shearCoeff = _shearCoeff
U._constructStepEShear = _constructStepEShear


# GAP-V03-29: matchedFlowRateOutletVelocityFvPatchVectorField.C:42-60 (inletPatch required;
# volumetric default true, rho by name when false; `value` optional), :170-180 (FatalError
# when the inlet patch is not found).
def _constructMatchedFlowRateOutlet(self, xpath):
    leaf = xpath + '/outflow/matchedInletPatch'
    inlet = (self._db.getValue(leaf) if self._db.exists(leaf) else '') or ''
    if not inlet.strip():
        raise ValueError(f'matchedFlowRateOutletVelocity on {xpath}: no inlet patch is chosen')
    data = {'type': 'matchedFlowRateOutletVelocity', 'inletPatch': inlet.strip()}
    mass = xpath + '/outflow/matchedMassFlow'
    if self._db.exists(mass) and self._db.getValue(mass) == 'true':
        data['volumetric'] = False
    data['value'] = self._initialValueByTime()
    return data


U._constructMatchedFlowRateOutlet = _constructMatchedFlowRateOutlet


# Step E (GAP-V03-38, 39, 40, 42, 45): the pressure inlet's Velocity Treatment.
_PRESSURE_INLET_VELOCITY = {
    # treatment -> (v13 type, the coefficients it reads)
    'pressureInletUniformVelocity': ('pressureInletUniformVelocity', ()),
    'pressureDirectedInletVelocity': ('pressureDirectedInletVelocity', ('inletDirection',)),
    'pressureDirectedInletOutletVelocity': ('pressureDirectedInletOutletVelocity', ('inletDirection',)),
    'pressureNormalInletOutletVelocity': ('pressureNormalInletOutletVelocity', ()),
    'rotatingPressureInletOutletVelocity': ('rotatingPressureInletOutletVelocity', ('origin', 'axis', 'omegaRpm')),
}
_PRESSURE_INLET_VELOCITY_DEFAULTS = {'inletDirection': '1 0 0', 'origin': '0 0 0', 'axis': '0 0 1',
                                     'omegaRpm': '0'}


def _constructPressureInletU(self, xpath):
    """OpenFOAM 13 src/finiteVolume/fields/fvPatchFields/derived:
    pressureInletUniformVelocity (pressureInletUniformVelocityFvPatchVectorField.C:36-45, the
    pressureInletVelocity base; value required), pressureDirectedInletVelocity and
    pressureDirectedInletOutletVelocity (inletDirection a vector field, required; C:44-50),
    pressureNormalInletOutletVelocity (C:43-44, phi/rho by name), and
    rotatingPressureInletOutletVelocity (origin, axis required, omega or rpm; C:58-62)."""
    leaf = xpath + '/pressureInlet/velocityTreatment'
    treatment = (str(self._db.getValue(leaf) or '').strip() if self._db.exists(leaf) else '')
    if treatment not in _PRESSURE_INLET_VELOCITY:
        return self._constructPressureInletOutletVelocity()
    typ, coeffs = _PRESSURE_INLET_VELOCITY[treatment]
    data = {'type': typ}
    for c in coeffs:
        p = xpath + '/pressureInlet/velocityCoeffs/' + c
        text = (str(self._db.getValue(p) or '').strip() if self._db.exists(p) else '') \
            or _PRESSURE_INLET_VELOCITY_DEFAULTS[c]
        if c == 'inletDirection':
            data['inletDirection'] = ('uniform', [float(x) for x in text.split()])
        elif c == 'omegaRpm':
            data['rpm'] = text
        else:
            data[c] = [float(x) for x in text.split()]
    data['value'] = self._initialValueByTime()
    return data


U._constructPressureInletU = _constructPressureInletU


# GAP-V03-49: swirlFlowRateInletVelocity (OpenFOAM 13 src/finiteVolume/fields/fvPatchFields/
# derived/swirlFlowRateInletVelocity/swirlFlowRateInletVelocityFvPatchVectorField.C:81-160):
# origin/axis default to the patch centre and normal (:82-103), volumetricFlowRate or
# massFlowRate (:122-145, rhoInlet optional), radialVelocity a Function2 (required, :108-117),
# omega/rpm (:154-156). meanVelocity and `profile` are not read.
def _withSwirl(self, xpath, data):
    from foamflow.openfoam.boundary_conditions.boundary_condition import REMOVE_KEY
    leaf = xpath + '/flowRate/profile'
    if not (isinstance(data, dict) and self._db.exists(leaf)
            and (self._db.getValue(leaf) or '').strip() == 'swirl'):
        return data
    if 'meanVelocity' in data and data['meanVelocity'] is not REMOVE_KEY:
        raise ValueError(f'swirlFlowRateInletVelocity on {xpath}: it takes a volume or mass '
                         f'flow rate, not a mean velocity')
    base = xpath + '/flowRate/swirlCoeffs/'

    def coeff(name, default):
        if self._db.exists(base + name):
            text = str(self._db.getValue(base + name) or '').strip()
            if text:
                return text
        return default
    out = {'type': 'swirlFlowRateInletVelocity'}
    for name in ('origin', 'axis'):
        text = coeff(name, '')
        if text:
            out[name] = [float(c) for c in text.split()]
    for key, val in data.items():
        if key in ('type', 'value'):
            continue
        out[key] = val
    out['profile'] = REMOVE_KEY  # a stale profile key of a merged 0/U is dropped
    out['radialVelocity'] = coeff('radialVelocity', '0')
    from foamflow.base.function2 import function2Entry
    radial = function2Entry(self._db, base + 'radialVelocityFunction2')  # D1: GAP-V03-95..100
    if radial is not None:
        out['radialVelocity'] = radial
    out['rpm'] = coeff('rpm', '0')
    from foamflow.base.function1 import function1Entry
    rpm = function1Entry(self._db, base + 'rpmFunction1')  # D1: GAP-V03-102, omega1.C:31-36
    if rpm is not None:
        out['rpm'] = rpm
    out['value'] = data.get('value')
    return out


U._withSwirl = _withSwirl


# GAP-V03-80, 81, 82, 83, 84, 85, 86: the other OpenFOAM 13 ramps of the flow-rate ramp. All
# derive from Function1s::Ramp (src/OpenFOAM/primitives/functions/Function1/Ramp/Ramp.C:39-40:
# start default 0, duration required): quadraticRamp, halfCosineRamp, quarterCosineRamp,
# quarterSineRamp, exponentialSqrRamp (exponentialSqrRampI.H:31-38); squarePulse
# (squarePulse/squarePulse.C:49-50, start and duration); reverseRamp wraps any of them as its
# `ramp` sub-entry (reverseRamp/reverseRamp.C:49) and runs it backwards.
_RAMP_SHAPES = ('linearRamp', 'quadraticRamp', 'halfCosineRamp', 'quarterCosineRamp',
                'quarterSineRamp', 'exponentialSqrRamp', 'squarePulse')


def _rampShape(self, xpath, ramp):
    shape = xpath + '/flowRate/rampShape'
    text = (str(self._db.getValue(shape) or '').strip() if self._db.exists(shape) else '')
    if text in _RAMP_SHAPES:
        ramp = dict(ramp, type=text)
    reverse = xpath + '/flowRate/rampReverse'
    if self._db.exists(reverse) and self._db.getValue(reverse) == 'true':
        # RV-BC-1: reverseRamp is Ramp<reverseRamp> (reverseRamp.C:48): Ramp.C:39-40 reads
        # start and the required duration at its own level, beside the `ramp` sub-entry.
        ramp = {'type': 'reverseRamp', 'start': ramp['start'], 'duration': ramp['duration'],
                'ramp': ramp}
    return ramp


# D1 (GAP-V03-102, FA-RG4-1): the flow rate, or the mean velocity, as a Function1 of time.
# flowRateInletVelocityFvPatchVectorField.C:156-194 reads meanVelocity / volumetricFlowRate /
# massFlowRate with Function1<scalar>::New, so any Function1 is accepted there (and
# swirlFlowRateInletVelocityFvPatchVectorField.C:122-145 reads the two rates the same way).
# Absent element = the plain number of the chosen form, written exactly as before.
def _withRateFunction1(self, xpath, data):
    from foamflow.base.function1 import Function1Type, loadFunction1
    from foamflow.openfoam.boundary_conditions.boundary_condition import REMOVE_KEY
    if not isinstance(data, dict):
        return data
    f = loadFunction1(self._db, xpath + '/flowRate/rateFunction1')
    if f is None or f.type == Function1Type.CONSTANT:
        return data
    for key in ('volumetricFlowRate', 'massFlowRate', 'meanVelocity'):
        if key in data and data[key] is not REMOVE_KEY:
            data[key] = f.toOpenFOAM()
    return data

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: supersonicFreestream's UInf, pInf, TInf and gamma start blank in a new project
# (read with no default, supersonicFreestreamFvPatchVectorField.C:45-48); a blank one reaching the case
# write is refused with that reason, as the cyclic rhoInf is in p.py.
_constructSupersonicFreestream_unchecked = U._constructSupersonicFreestream


def _constructSupersonicFreestream(self, xpath):
    ref = ('src/finiteVolume/fields/fvPatchFields/derived/supersonicFreestream/'
           'supersonicFreestreamFvPatchVectorField.C')
    for leaf, entry, line in (('velocity/x', 'UInf', 45), ('velocity/y', 'UInf', 45), ('velocity/z', 'UInf', 45),
                              ('staticPressure', 'pInf', 46), ('staticTemperature', 'TInf', 47),
                              ('gamma', 'gamma', 48)):
        if not str(self._db.getValue(f'{xpath}/{leaf}') or '').strip():
            name = self._db.getValue(xpath.rsplit('/', 1)[0] + '/name')
            raise ValueError(f'Supersonic freestream patch "{name}": {entry} is blank and OpenFOAM 13 requires it '
                             f'with no default ({ref}:{line}). Enter it in the supersonic freestream dialog.')
    return _constructSupersonicFreestream_unchecked(self, xpath)


_constructSupersonicFreestream.__wrapped__ = _constructSupersonicFreestream_unchecked
U._constructSupersonicFreestream = _constructSupersonicFreestream


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule for the pressure-inlet velocity treatments and the swirl profile: the
# writer's own values for a blank or absent entry v13 reads with no default (inletDirection 1 0 0,
# origin 0 0 0, axis 0 0 1, rpm 0; swirl rpm and radialVelocity 0) are gone; a blank one reaching
# the case write is refused with the v13 line (the Save already refuses it, commands/boundary/
# inlet_types.py).
_constructPressureInletU_with_defaults = U._constructPressureInletU


def _patchName(db, xpath) -> str:
    return str(db.getValue(xpath + '/name')) if db.exists(xpath + '/name') else xpath


def _blankLeaf(db, path) -> bool:
    return not (str(db.getValue(path) or '').strip() if db.exists(path) else '')


def _constructPressureInletU_v13(self, xpath):
    from foamflow.commands.boundary.inlet_types import velocity_required
    leaf = xpath + '/pressureInlet/velocityTreatment'
    treatment = (str(self._db.getValue(leaf) or '').strip() if self._db.exists(leaf) else '')
    for c in _PRESSURE_INLET_VELOCITY.get(treatment, ('', ()))[1]:
        if _blankLeaf(self._db, xpath + '/pressureInlet/velocityCoeffs/' + c):
            entry, ref = velocity_required(treatment, c)
            raise ValueError(f'Pressure inlet patch "{_patchName(self._db, xpath)}": {c} is blank and '
                             f'OpenFOAM 13 requires {entry} with no default ({ref}). Enter it in the pressure '
                             f'inlet dialog.')
    return _constructPressureInletU_with_defaults(self, xpath)


_constructPressureInletU_v13.__wrapped__ = _constructPressureInletU_with_defaults
U._constructPressureInletU = _constructPressureInletU_v13
_withSwirl_with_defaults = U._withSwirl


def _withSwirl_v13(self, xpath, data):
    leaf = xpath + '/flowRate/profile'
    if isinstance(data, dict) and self._db.exists(leaf) and (self._db.getValue(leaf) or '').strip() == 'swirl':
        ref = ('src/finiteVolume/fields/fvPatchFields/derived/swirlFlowRateInletVelocity/'
               'swirlFlowRateInletVelocityFvPatchVectorField.C')
        base = xpath + '/flowRate/swirlCoeffs/'
        for name, function, entry, lines in (('rpm', 'rpmFunction1', 'omega, rpm or tangentialVelocity', '154-174'),
                                             ('radialVelocity', 'radialVelocityFunction2', 'radialVelocity',
                                              '108-118')):
            if _blankLeaf(self._db, base + name) and not self._db.exists(base + function):
                raise ValueError(f'Flow rate inlet patch "{_patchName(self._db, xpath)}": the swirl {name} is '
                                 f'blank and OpenFOAM 13 requires {entry} with no default ({ref}:{lines}). Enter it '
                                 f'in the flow rate inlet dialog.')
    return _withSwirl_with_defaults(self, xpath, data)


_withSwirl_v13.__wrapped__ = _withSwirl_with_defaults
U._withSwirl = _withSwirl_v13


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: a negative ramp duration is a value v13 runs with (Ramp.H:126: the ramp runs
# backwards; the operation accepts it with a warning), so it is written as stored; only 0, which the
# ramp divides by (Ramp.H:126,133) and the operation refuses, is still left out.
_withFlowRateRamp_before_v13 = U._withFlowRateRamp


def _withFlowRateRampV13(self, xpath, data):
    try:
        path = xpath + '/flowRate/rampDuration'
        negative = self._db.exists(path) and float(self._db.getValue(path)) < 0
    except (LookupError, ValueError, TypeError):
        negative = False
    if not negative or not isinstance(data, dict) or not self._db.exists(xpath + '/flowRate/rampStart'):
        return _withFlowRateRamp_before_v13(self, xpath, data)
    try:
        ramp = {'type': 'linearRamp', 'start': float(self._db.getValue(xpath + '/flowRate/rampStart')),
                'duration': float(self._db.getValue(xpath + '/flowRate/rampDuration'))}
        ramp = _rampShape(self, xpath, ramp)
    except (LookupError, ValueError, TypeError):
        return data
    for key in ('volumetricFlowRate', 'massFlowRate', 'meanVelocity'):
        value = data.get(key)
        if value is None or not isinstance(value, (str, int, float, tuple, dict)):
            continue
        if isinstance(value, tuple) and value[0] == 'constant':
            value = value[-1]
        data[key] = {'type': 'scale', 'scale': ramp, 'value': value}
    return data


_withFlowRateRampV13.__wrapped__ = _withFlowRateRamp_before_v13
U._withFlowRateRamp = _withFlowRateRampV13


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# maxwellSlipU reads accommodationCoeff with no default (applications/modules/shockFluid/derivedFvPatchFields/U/maxwellSlipUFvPatchVectorField.C:47):
# a blank stored value (a project saved before the Save refused it) stops here, said, instead of
# writing an empty entry.
MAXWELL_SLIP_REF = 'applications/modules/shockFluid/derivedFvPatchFields/U/maxwellSlipUFvPatchVectorField.C:47'
_constructMaxwellSlipU_before_v13 = U._constructMaxwellSlipU


def _constructMaxwellSlipU_v13(self, xpath):
    data = _constructMaxwellSlipU_before_v13(self, xpath)
    if isinstance(data, dict) and data.get('type') == 'maxwellSlipU' \
            and not str(data.get('accommodationCoeff') or '').strip():
        raise ValueError(f'Wall "{_patchName(self._db, xpath)}": the Maxwell slip accommodationCoeff is blank and '
                         f'OpenFOAM 13 requires accommodationCoeff with no default ({MAXWELL_SLIP_REF}). '
                         f'Enter it in the wall dialog.')
    return data


_constructMaxwellSlipU_v13.__wrapped__ = _constructMaxwellSlipU_before_v13
U._constructMaxwellSlipU = _constructMaxwellSlipU_v13


# ------------------------------------------------------- FF-H1327 (Q2-B, 2026-11-27; module tail)
def _potentialFreeSurface(rname: str = '') -> bool:
    """The rule of boundary_conditions/p.py potentialFreeSurface (one rule for p_rgh and U)."""
    from foamflow.openfoam.boundary_conditions.p import potentialFreeSurface
    return potentialFreeSurface(rname)


# ------------------------------------------------------- FF-H1361 (OD-x2, 2026-11-27; module tail)
def _freeSurfaceOutlet(bc, xpath) -> bool:
    """pressureInletOutletParSlipVelocity is the velocity of the explicit Free-surface outlet form only
    (potentialFreeSurfaceOscillatingBox/0/U:23-27); a plain pressure inlet or outlet keeps
    pressureInletOutletVelocity (tutorials/fluid/hotRoomComfort/0/U outlet)."""
    from foamflow.openfoam.v13.bc_admissibility import isFreeSurfaceOutlet
    return isFreeSurfaceOutlet(bc._db, xpath)


# --------------------------------------------------------------------------- #
# MRMP (FF-0841, owner yes 2026-12-02): supersonicFreestream in a multiphase region.
#
# v13 supersonicFreestreamFvPatchVectorField.C:42-44 reads the field NAMES `T`, `p`, `psi`
# (defaults "T", "p", "psi") and looks all three up on the patch (:128-134). The multiphase
# thermos register psi only per phase (basicThermo::phasePropertyName, fluidThermo.C:52 ->
# `psi.<phase>`), and multiphaseEuler has no mixture T either, so the defaults abort at the
# first step (runs c1b / c2b, STEP_M_RESUME/SUPERSONIC/RESULT.md). Written names (runs c1, c2,
# c3, 50 steps to End each):
#   compressibleVoF, compressibleMultiphaseVoF:  U          T T;         p p; psi psi.<gas>;
#   multiphaseEuler:                             U.<gas>    T T.<gas>;   p p; psi psi.<gas>;
# The BC takes R = 1/(psi*T) and c = sqrt(gamma/psi): valid for a perfect gas only, so the
# named phase must be a perfect-gas phase. The other phases' U.<phase> of a multiphaseEuler
# region keep the plain inlet treatment (fixedValue at the phase velocity, bubbleColumn
# 0/U.water inlet). Single-phase regions keep the defaults (forwardStep, prism).
# --------------------------------------------------------------------------- #
SUPERSONIC_GAS_PHASE_LEAF = '/gasPhase'
_NO_PSI_MODULES = ('incompressibleVoF', 'incompressibleMultiphaseVoF', 'incompressibleDriftFlux')
_PERFECT_GAS_REASON = ('supersonicFreestream assumes a perfect gas (R = 1/(psi*T), c = sqrt(gamma/psi), '
                       'supersonicFreestreamFvPatchVectorField.C)')


def _supersonicPerfectGasPhases(db, rname) -> list:
    from foamflow.base.material.material import DensitySpecification
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.constant.thermophysical_properties import region_density_specification
    out = []
    for mid in [RegionDB.getMaterial(rname)] + list(RegionDB.getSecondaryMaterials(rname)):
        try:
            if _densitySpecIn(rname, db, mid) == DensitySpecification.PERFECT_GAS:  # MRMP lane Z
                out.append(mid)
        except (LookupError, ValueError) as exc:
            writer_fault('u._supersonicPerfectGasPhases', exc)
    return out


def supersonic_freestream_gas_phase(db, xpath, rname):
    """The material id of the gas phase a supersonicFreestream patch of a multiphase region names,
    None in a single-phase region. ``xpath`` is the boundary's `<bc>/supersonicFreestream` element.

    Raises ValueError (a writer refusal: reason and what makes it accepted) when the region's module
    registers no psi, or no perfect-gas phase can be named."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.solver import findSolver
    if not RegionDB.isMultiphaseRegion(rname, db):
        return None
    label = f'region "{rname}"' if rname else 'the region'
    module = getattr(findSolver(rname), 'solver_module', '') or ''
    if module in _NO_PSI_MODULES:
        raise ValueError(
            f'supersonicFreestream on {label}: the {module} module has no compressibility field psi '
            f'(incompressible phases), and the condition reads psi; accepted with a compressible module '
            f'(compressibleVoF, compressibleMultiphaseVoF, multiphaseEuler) or in a single-phase region.')
    perfect = _supersonicPerfectGasPhases(db, rname)
    leaf = xpath + SUPERSONIC_GAS_PHASE_LEAF
    chosen = db.getValue(leaf) if db.exists(leaf) else ''
    if chosen:
        if chosen not in perfect:
            raise ValueError(
                f'supersonicFreestream on {label}: the chosen phase "{MaterialDB.getName(chosen)}" is not a '
                f'perfect gas; {_PERFECT_GAS_REASON}. Accepted once a perfect-gas phase is chosen.')
        return chosen
    if len(perfect) == 1:
        return perfect[0]
    names = ', '.join(f'"{MaterialDB.getName(m)}"' for m in perfect)
    raise ValueError(
        f'supersonicFreestream on {label}: '
        + (f'no phase is a perfect gas; {_PERFECT_GAS_REASON}. Accepted once a phase uses the perfect-gas '
           f'density law.' if not perfect else
           f'the phases {names} are all perfect gases and none is chosen for this boundary. Accepted once '
           f'the gas phase of the boundary is chosen.'))


def _withSupersonicFreestreamFields(bc, xpath, data):
    """Name T/p/psi on a multiphase region's supersonicFreestream patch (see the note above)."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.v13 import euler_bc_policy
    rname = bc._region.rname
    gas = supersonic_freestream_gas_phase(bc._db, xpath, rname)
    if gas is None:
        return data
    gas_name = MaterialDB.getOpenfoamName(gas)
    euler = euler_bc_policy.is_multiphase_euler(rname=rname)
    if euler:
        ph = euler_bc_policy.phase_name(bc)
        if ph != gas_name:
            return bc._constructFixedValue(bc._initialValueByTime()) if ph else data
    out = {'type': data['type'], 'T': f'T.{gas_name}' if euler else 'T', 'p': 'p', 'psi': f'psi.{gas_name}'}
    out.update((k, v) for k, v in data.items() if k != 'type')
    return out


# FF-0895: a film region writes the constraint patchField on every constraint patch (nonConformalCyclic,
# nonConformalError, a non-region interface written as a v13 cyclic, porous-jump and fan baffles too); only a
# patch that is not a constraint takes the film entry (v13 fvPatchFieldNew.C refuses another type there).
def _constraint_entry(bc, bcid, type_):
    from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry
    return constraint_entry(bc, bcid, type_)


# MRMP lane Z (FF-0841): region_density_specification asks the region being written whether it is compressible
# (region_module.writing_region); a boundary writer runs outside the constant writers' building_region, so it
# names its region here. Appended so no cited line moves.
def _densitySpecIn(rname, db, mid):
    from foamflow.openfoam.constant.thermophysical_properties import region_density_specification
    from foamflow.openfoam.v13.region_module import building_region
    with building_region(rname):
        return region_density_specification(db, mid)


# ------------------------------------------------------- GW.6 DF-14 (owner yes 2026-12-07; module tail)
# supersonicInflow's velocity / static pressure / static temperature start blank (fixedValue reads 'value'
# with no default, fvPatchField.C:89-103); a blank one reaching the case write is refused with that reason.
from .v13_blank_guards import install_supersonic_inflow_guard as _gw6_ssi_guard  # noqa: E402
_gw6_ssi_guard(U)



def _initialVelocityList(bc) -> list:
    """FF-1117h (R11.15): `tangentialVelocity $internalField` resolved to the region's uniform initial velocity, the
    value the macro has in the v13 tutorials' 0/U.orig (DTCHullWave, DTCHull, planingHullW3: internalField uniform
    ($UxMean 0 0)). The macro stayed literal in FoamFlow's 0/U; after setWaves/setFields/mapFields made the internal
    field nonuniform, decomposePar, setWaves and the solver read `tangentialVelocity nonuniform ...` as a Function1 and
    stopped ("Unknown Function1 type nonuniform", DTCHullWave "Decomposition failed")."""
    return [float(v) for v in bc._initialValue]

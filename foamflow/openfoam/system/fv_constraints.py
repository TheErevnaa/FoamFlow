#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.material.material import MaterialType
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


class FvConstraints(DictionaryFile):
    """OpenFOAM Foundation v13 system/<region>/fvConstraints writer."""

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(rname), 'fvConstraints')
        self._rname = rname
        self._db = CoreDBReader()

    def _isTransonic(self) -> bool:
        """True for a compressible case with a supersonic in/outflow boundary
        (transonic PIMPLE mode). Such cases run a strong shock whose pressure
        legitimately spans large ratios; the auto limitPressure guard (a narrow
        minFactor/maxFactor window) would clip the shock and destabilise it, so
        it is skipped — matching the transonic tutorials, which ship no
        fvConstraints (forwardStep, prism)."""
        from foamflow.coredb.general_db import GeneralDB
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
        try:
            if not GeneralDB.isCompressible():
                return False
            # WB-012: the General High-speed flag declares the regime, as it
            # does for fvSolution's `transonic` (fv_solution.py). forwardStep,
            # prism, nacaAirfoil, shockTube ship no fvConstraints.
            if (self._db.exists('/general/highSpeedCompressible')
                    and self._db.getValue('/general/highSpeedCompressible') == 'true'):
                return True
            for btype in (BoundaryType.SUPERSONIC_INFLOW, BoundaryType.SUPERSONIC_OUTFLOW):
                if BoundaryDB.getBoundaryConditionsByType(btype, self._rname):
                    return True
        except (LookupError, ValueError, TypeError):
            pass
        return False

    def _hasPressureReferenceBoundary(self) -> bool:
        """True when at least one boundary fixes an absolute pressure, so
        limitPressure's `minFactor`/`maxFactor` form can evaluate a reference
        pressure. A domain closed to pressure (only velocity/flow-rate inlets,
        walls, empty/symmetry/wedge — e.g. nc7h16) provides no reference, and
        the minFactor form fatals ("reference pressure cannot be evaluated from
        the boundary conditions"); such cases must skip the auto limitPressure
        (the tutorials never ship it for them)."""
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
        ref_types = (
            BoundaryType.PRESSURE_INLET, BoundaryType.INTAKE_FAN,
            BoundaryType.PRESSURE_OUTLET, BoundaryType.EXHAUST_FAN,
            BoundaryType.OPEN_CHANNEL_INLET, BoundaryType.OPEN_CHANNEL_OUTLET,
            BoundaryType.FREE_STREAM,
            BoundaryType.SUBSONIC_OUTFLOW,
            BoundaryType.SUPERSONIC_INFLOW,  # T8-S6 A4-6: not supersonicFreestream/-Outflow, p zeroGradient (p.py)
            BoundaryType.PLENUM,  # v13 limitPressure.C:69-80 counts fixesValue or calculated p patches only
            # OUTFLOW deliberately absent: its p field is zeroGradient
            # (no Dirichlet value), so it provides NO reference pressure —
            # counting it made shockTube emit minFactor limitPressure and
            # fatal "reference pressure cannot be evaluated" (case 8).
        )
        for btype in ref_types:
            try:
                if BoundaryDB.getBoundaryConditionsByType(btype, self._rname):
                    return True
            except (LookupError, ValueError, TypeError):
                continue
        return False

    def build(self):
        if self._data is not None:
            return self

        data = {}

        # limitTemperature looks up a single-phase `basicThermo physicalProperties`
        # via its constrainedFields(); Euler-Euler only registers per-phase thermo
        # (physicalProperties.<phase>), so the constraint aborts the solver. The
        # multiphaseEuler tutorials never ship it — skip for that family.
        # compressibleVoF likewise registers only physicalProperties.<phase>
        # (compressibleTwoPhaseVoFMixture), so limitTemperature fatals in
        # momentumPredictor with "request for basicThermo physicalProperties …
        # failed" (verified: case 47 depthCharge3D stack, 2026-07-04; same
        # signature crashed 40/45/46/47 on 2026-06-30). No compressibleVoF
        # tutorial ships fvConstraints — skip for that family too.
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        # R2-fix5 SW (GG-161/174/254/137): Advanced > "Write automatic limits"
        # off drops the auto limitT and limitp; default on keeps today's output.
        from foamflow.coredb.write_switches import isOn as _switchOn
        _auto_limits = _switchOn(self._db, 'autoLimits')
        if (_auto_limits and ModelsDB.isEnergyModelOn() and not is_multiphase_euler(rname=self._rname)
                and not RegionDB.isCompressibleVoFRegion(self._rname, self._db)):
            data['limitT'] = {
                'type': 'limitTemperature',
                'cellZone': 'all',
                'min': _inTableWindow(self, 'min', self._db.getValue('/numericalConditions/advanced/limits/minimumStaticTemperature')),
                'max': _inTableWindow(self, 'max', self._db.getValue('/numericalConditions/advanced/limits/maximumStaticTemperature'))
            }

        # zeroDimensionalFixedPressure pairs the constant/fvModels model with a
        # fvConstraints constraint of the same entry name carrying the pressure
        # (nc7h16 0-D reactor). Decided HERE, before limitPressure, because the
        # limiter has to know about it (FF-0049).
        zero_d = ModelsDB.getConstantFvModels(self._db).get('zeroDimensionalFixedPressure', {})
        from foamflow.openfoam.feature_availability import should_emit_feature
        zero_d_enabled = should_emit_feature(
            self._db, 'zero_d_reactor', zero_d.get('enabled', False),
            model_name='zeroDimensionalFixedPressure')

        # limitPressure is only valid for a fluid region that solves an
        # ABSOLUTE pressure directly. It is skipped otherwise because:
        #  - solid regions have no `p` field → "lookup of p from objectRegistry
        #    <solidRegion>" fatal at construction;
        #  - incompressible cases have no absolute reference pressure, so its
        #    `minFactor`/`maxFactor` form fatals with "'minFactor' specified
        #    rather than 'min' ... reference pressure cannot be evaluated";
        #  - buoyant / p_rgh cases evaluate a `fixedFluxPressure` patch before
        #    the solver sets its flux gradient ("updateCoeffs(snGradp) MUST be
        #    called before ...");
        #  - FF-0049: a ZERO-DIMENSIONAL case has no patches at all, so it has
        #    no `p` boundary field for v13 to evaluate a reference pressure
        #    from, and the same "'minFactor' specified rather than 'min'" fatal
        #    stops the reactor on the one mesh it can run on. That shape is a
        #    fourth entry in this list and not something
        #    `_hasPressureReferenceBoundary()` can see: that predicate asks the
        #    CONFIGURED boundary list, and the zero-dimensional mesh the reactor
        #    needs is not built from it.
        # The tutorials never ship limitPressure for any of these.
        from foamflow.openfoam.solver import usePrgh
        from foamflow.coredb.general_db import GeneralDB
        if (_auto_limits
                and MaterialDB.isFluid(RegionDB.getMaterial(self._rname))
                and GeneralDB.isCompressible()
                and (not usePrgh() or _userPressureWindow(self._db))
                and (not self._isTransonic() or _userPressureWindow(self._db))  # squareBend 0.1/2
                and not zero_d_enabled
                and self._hasPressureReferenceBoundary()):
            data['limitp'] = {
                'type': 'limitPressure',
                'minFactor': self._db.getValue('/numericalConditions/advanced/limits/minimumPressureFactor'),
                'maxFactor': self._db.getValue('/numericalConditions/advanced/limits/maximumPressureFactor')
            }

        # Structured limitPressure with an absolute `min` (bubblePipe / pipeBend):
        # the built-in minFactor/maxFactor limitPressure above is skipped for
        # p_rgh cases, but these tutorials still ship a `limitPressure { min ...; }`.
        # Authored via the fv_constraint facade -> models/fvModels/limitPressureMin.
        try:
            lp_min = self._db.getValue(ModelsDB.MODELS_XPATH + '/fvModels/limitPressureMin') or ''
        except (LookupError, ValueError, TypeError):
            lp_min = ''
        if lp_min.strip() and _hasRegionPressure(self._rname):  # GW.7 PF-41
            data['limitp'] = {'type': 'limitPressure', 'min': lp_min.strip()}
            # MA-075: v13 limitPressure.C reads min together with maxFactor
            # (the factor then scales the boundary reference). Empty = absent.
            _mf = self._fvModelsText('limitPressureMaxFactor')
            if _mf:
                data['limitp']['maxFactor'] = _mf

        # fv::bound — clips a scalar field at a minimum. Registered in
        # OpenFOAM 13 as TypeName("bound"); ballValve and damBreak both bound
        # p at 100 Pa, and without it the pressure solve can go negative in the
        # first steps. A YAML list of {field, min}.
        try:
            import yaml
            _bound_raw = self._db.getValue(
                ModelsDB.MODELS_XPATH + '/fvModels/boundFields') or ''
        except (LookupError, ValueError, TypeError):
            _bound_raw = ''
        if _bound_raw.strip():
            for _li, _b in enumerate(_yamlList(_bound_raw), 1):  # FA-A07-6
                if not isinstance(_b, dict) or not _b.get('field') or not _listEntryActsInRegion('bound_fields', _b, _li, self._rname):  # FF-0969
                    continue
                _entry = {'type': 'bound', 'field': _b['field']}
                if _b.get('min') is None:  # FA-RB2-10: boundConstraint.C:52-53 field + min required, no max
                    _boundMissingMin(_b['field']); continue
                _entry['min'] = _b['min']
                # (no max: boundConstraint.C readCoeffs reads only field and min)
                data[f"bound{_b['field']}"] = _entry

        # Structured per-phase limitTemperature (boilingBed: limitTgas / limitTliquid,
        # each min/max over cellZone all). Authored via the fv_constraint facade as a
        # YAML list on models/fvModels/limitTemperaturePhases. The single-phase limitT
        # above is skipped for the Euler family, so this covers those cases.
        try:
            import yaml
            lt_raw = self._db.getValue(ModelsDB.MODELS_XPATH + '/fvModels/limitTemperaturePhases') or ''
        except (LookupError, ValueError, TypeError):
            lt_raw = ''
        if lt_raw.strip():
            for _li, lt in enumerate(_yamlList(lt_raw), 1):  # FA-A07-6
                if not isinstance(lt, dict) or not lt.get('phase') or not _listEntryActsInRegion('limit_temperature_phases', lt, _li, self._rname):  # FF-0969
                    continue
                data[f"limitT{lt['phase']}"] = {
                    'type': 'limitTemperature',
                    # FA-RB2-9: no 'active' key (limitTemperature.C:51-54)
                    'cellZone': lt.get('cellZone', 'all'),
                    'min': lt.get('min'),
                    'max': lt.get('max'),
                    'phase': lt['phase'],
                }
                if lt.get('field'):  # MA-076: limitTemperature.C:53 optional `field`
                    data[f"limitT{lt['phase']}"]['field'] = lt['field']

        for czid, czname in self._db.getCellZones(self._rname):
            xpath = CellZoneDB.getXPath(czid)
            self._addFixedValues(data, czname, xpath + '/fixedValues'); _addScalarFixedValues(self, data, czname, xpath + '/fixedValues')  # FA-RL2-8

        # The constraint itself, decided above so that limitPressure could be
        # skipped for the same case (FF-0049).
        if zero_d_enabled:
            data['zeroDimensionalFixedPressure1'] = {
                'type': 'zeroDimensionalFixedPressure',
                'pressure': zero_d.get('pressure', '101325'),
            }
            # MA-076: zeroDimensionalFixedPressureConstraint.C:121,123 field names.
            for _leaf, _key in (('zeroDimensionalPressureName', 'p'),
                                ('zeroDimensionalDensityName', 'rho')):
                _nm = self._fvModelsText(_leaf)
                if _nm:
                    data['zeroDimensionalFixedPressure1'][_key] = _nm

        # GG-356: the absolute limitPressure maximum the Advanced dialog stores
        # at /models/fvModels/limitPressureMax (fluid/mixerVessel2DMRF `min
        # 0.8e5; max 1.2e5;`, multiphaseEuler/hydrofoil `min 1; max 1e12;`).
        # v13 limitPressure.C:53-58 takes min and max as absolutes, and
        # :114-117 reads a lone `max` beside min or minFactor, so an absolute
        # max replaces maxFactor and is written alone when no other limit is.
        # A fluid region only: a solid region has no p.
        try:
            lp_max = (self._db.getValue(ModelsDB.MODELS_XPATH + '/fvModels/limitPressureMax') or '').strip()
        except (LookupError, ValueError, TypeError):
            lp_max = ''
        try:
            lp_max_fluid = bool(lp_max) and MaterialDB.isFluid(RegionDB.getMaterial(self._rname))
        except (LookupError, ValueError, TypeError):
            lp_max_fluid = False
        if lp_max_fluid:
            limitp = data.get('limitp')
            if not isinstance(limitp, dict) or limitp.get('type') != 'limitPressure':
                limitp = {'type': 'limitPressure'}
                data['limitp'] = limitp
            if 'max' not in limitp:
                limitp.pop('maxFactor', None)
                limitp['max'] = lp_max

        # MA-075: the pressure field limitPressure looks up (limitPressure.C
        # readCoeffs: pName default "p"); only a stated name is written.
        _pname = self._fvModelsText('limitPressureName')
        if _pname and isinstance(data.get('limitp'), dict):
            data['limitp']['p'] = _pname

        # SMC-032: fv::limitMag, `field` and `max` both required
        # (limitMag.C:51-52); an entry missing either is skipped.
        for _li, _m in enumerate(self._fvModelsYamlList('limitMagFields'), 1):
            if not isinstance(_m, dict) or not _m.get('field') or _m.get('max') is None or not _listEntryActsInRegion('limit_mag_fields', _m, _li, self._rname):  # FF-0969
                continue
            data[str(_m.get('name') or f"limitMag{_m['field']}")] = {
                'type': 'limitMag', 'cellZone': _m.get('cellZone', 'all'),
                'field': _m['field'], 'max': _m['max']}

        # SMC-033: fv::patchMeanVelocityForce (patchMeanVelocityForce.C:53
        # requires `patch`; Ubar/relaxation as meanVelocityForce).
        for _li, _m in enumerate(self._fvModelsYamlList('patchMeanVelocityForces'), 1):
            if not isinstance(_m, dict) or not _m.get('patch') or not _listEntryActsInRegion('patch_mean_velocity_forces', _m, _li, self._rname):  # FF-0969
                continue
            _e = {'type': 'patchMeanVelocityForce',
                  'cellZone': _m.get('cellZone', 'all'), 'patch': _m['patch']}
            # AUD-022: meanVelocityForce::readCoeffs (meanVelocityForce.C:56)
            # does dict.lookup<vector>("Ubar") and patchMeanVelocityForce
            # inherits it, so an entry without Ubar aborts v13 -- refuse it.
            if _m.get('Ubar') is None:
                raise ValueError(
                    "fvConstraints: the patchMeanVelocityForce entry for patch "
                    "'%s' needs Ubar (v13 meanVelocityForce.C:56 has no default); "
                    "add e.g. Ubar: [1, 0, 0] to the Patch Mean Velocity Forces "
                    "list in the Advanced dialog." % _m['patch'])
            if _m.get('Ubar') is not None:
                _ub = _m['Ubar']
                _e['Ubar'] = ('(%s)' % ' '.join(str(c) for c in _ub)
                              if isinstance(_ub, (list, tuple)) else _ub)
            if _m.get('relaxation') is not None:
                _e['relaxation'] = _m['relaxation']
            data[str(_m.get('name') or f"patchMeanVelocityForce_{_m['patch']}")] = _e

        # GG-542..550: fixedTemperature sources that select a sphere (or a named
        # zone) and run over a time window, e.g. multicomponentFluid/
        # simplifiedSiwek's ignition `source1`. A YAML list of {name,
        # temperature | (mode lookup, T), phase, timeStart, duration, cellZone},
        # cellZone a zone name or {type sphere, zoneType cell, centre, radius}.
        # v13 fixedTemperature.C readCoeffs: mode is required (uniform reads
        # `temperature`, lookup reads optional `T`); phase is optional.
        try:
            _fts_raw = self._db.getValue(
                ModelsDB.MODELS_XPATH + '/fvModels/fixedTemperatureSources') or ''
        except (LookupError, ValueError, TypeError):
            _fts_raw = ''
        if _fts_raw.strip():
            import yaml
            for _i, _s in enumerate(_yamlList(_fts_raw), 1):   # F4S3 s6: unreadable text never stops the write
                if not isinstance(_s, dict) or not _actsInRegion(_s, _i, self._rname):  # GW.7 PF-41
                    continue
                _e = {'type': 'fixedTemperature'}
                # FA-A23-2: no timeStart / duration -- fixedTemperature.C:65-105
                # reads mode and temperature only, and no fvConstraint has a
                # time window (it would act for the whole run).
                _cz = _s.get('cellZone', 'all')
                if isinstance(_cz, dict):
                    _cz = dict(_cz)
                    if isinstance(_cz.get('centre'), (list, tuple)):
                        _cz['centre'] = list(_cz['centre'])
                if isinstance(_cz, dict) and isinstance(_cz.get('box'), (list, tuple)):
                    # v13 boxToCell reads `box (min) (max);` (two vectors, no outer list)
                    _cz['box'] = ' '.join('(%s)' % ' '.join(str(c) for c in _v) for _v in _cz['box'])
                self._check_zone_generator(_s.get('name') or f'source{_i}', _cz)
                _e['cellZone'] = _cz
                _e['mode'] = _s.get('mode', 'uniform')
                if _e['mode'] == 'lookup':
                    if _s.get('T') is not None:
                        _e['T'] = _s['T']
                elif _s.get('temperature') is not None:
                    _e['temperature'] = _s['temperature']
                if _s.get('phase'):
                    _e['phase'] = _s['phase']
                if _s.get('fraction') is not None:
                    # GG-206: optional Function1 scaling the constraint (reverseBurner ignition table)
                    _e['fraction'] = _s['fraction']
                data[str(_s.get('name') or f'source{_i}')] = _e

        if data:
            self._data = data
        else:
            # A previous generation may have written fvConstraints (e.g. limitT
            # before the compressibleVoF exclusion). Writers never delete files,
            # so the stale constraint would keep crashing the solver — remove it
            # when this build produces nothing.
            try:
                path = self.fullPath()
                if path.exists():
                    path.unlink()
            except OSError:
                pass

        return self

    @staticmethod
    def _check_zone_generator(name, zone):
        """SMC-031: a dict ``cellZone`` is a v13 zoneGenerator; warn (never fail)
        when its ``type`` is not one the zoneGenerator selection table has."""
        if not isinstance(zone, dict):
            return
        from foamflow.base.fv_models.v13_registry import ZONE_GENERATOR_TYPES
        if zone.get('type') not in ZONE_GENERATOR_TYPES:
            from foamflow.openfoam.generation_report import GenerationReport
            GenerationReport.current().warn(
                f"fvConstraints {name}: cellZone type '{zone.get('type')}' is not a v13 "
                f"zoneGenerator ({', '.join(ZONE_GENERATOR_TYPES)})")
    def _fvModelsText(self, leaf) -> str:
        try:
            return str(self._db.getValue(ModelsDB.MODELS_XPATH + '/fvModels/' + leaf) or '').strip()
        except (LookupError, ValueError, TypeError):
            return ''

    def _fvModelsYamlList(self, leaf) -> list:
        raw = self._fvModelsText(leaf)
        if not raw:
            return []
        import yaml
        try:
            value = yaml.safe_load(raw)
        except yaml.YAMLError:
            return []
        return value if isinstance(value, list) else []

    def _cell_zone_value(self, czname):
        return 'all' if czname == 'All' else czname

    def _is_enabled(self, xpath):
        try:
            return self._db.getAttribute(xpath, 'disabled') == 'false'
        except (LookupError, ValueError, TypeError):
            return False

    def _addFixedValues(self, data, czname, xpath):
        # meanVelocityForce is an fvConstraint in OpenFOAM v13 (fv::meanVelocityForce
        # derives from fvConstraint; both channel395 and ductSecondaryFlow tutorials
        # place it in system/fvConstraints), so it is emitted here.
        if _fluid_region(self._db, self._rname): self._addFixedVelocity(data, czname, xpath + '/velocity')  # FA-A04-6
        if ModelsDB.isEnergyModelOn():
            self._addFixedTemperature(data, czname, xpath + '/temperature')

        modelsType = self._ras_model() if _fluid_region(self._db, self._rname) else None  # FA-A04-6
        if modelsType == TurbulenceModel.SPALART_ALLMARAS:
            self._addFixedField(data, czname, xpath + '/modifiedTurbulentViscosity', 'nuTilda')
        elif modelsType == TurbulenceModel.K_EPSILON:
            self._addFixedField(data, czname, xpath + '/turbulentKineticEnergy', 'k')
            self._addFixedField(data, czname, xpath + '/turbulentDissipationRate', 'epsilon')
        elif modelsType == TurbulenceModel.K_OMEGA or modelsType == TurbulenceModel.TRANSITION_SST:
            self._addFixedField(data, czname, xpath + '/turbulentKineticEnergy', 'k')
            self._addFixedField(data, czname, xpath + '/specificDissipationRate', 'omega')

        if ModelsDB.isSpeciesModelOn():
            material = RegionDB.getMaterial(self._rname)
            if MaterialDB.getType(material) == MaterialType.MIXTURE:
                for mid, specie in MaterialDB.getSpecies(material).items():
                    self._addFixedField(
                        data,
                        czname,
                        f'{xpath}/species/mixture[mid="{material}"]/specie[mid="{mid}"]/value',
                        specie)

    def _addFixedVelocity(self, data, czname, xpath):
        if not self._is_enabled(xpath):
            return

        entry = {
            'type': 'meanVelocityForce',
            'cellZone': self._cell_zone_value(czname),
            'Ubar': self._db.getVector(xpath + '/velocity')
        }

        # relaxation is an optional v13 meanVelocityForce key (default 1, used by
        # no tutorial). Emit it only when the user set a non-default value so
        # default cases stay byte-identical to the tutorials.
        try:
            relaxation = self._db.getValue(xpath + '/relaxation')
            if float(relaxation) != 1.0:
                entry['relaxation'] = relaxation
        except (LookupError, ValueError, TypeError):
            pass

        _uname = self._fvModelsText('meanVelocityForceFieldName')  # MA-076: meanVelocityForce.C:55
        if _uname:
            entry['U'] = _uname

        data[f'fixedVelocity_{czname}'] = entry

    def _addFixedTemperature(self, data, czname, xpath):
        if not self._is_enabled(xpath):
            return

        # v13 fvConstraint type is the bare name (verified against tutorials:
        # fixedTemperature, not fixedTemperatureConstraint).
        data[f'fixedTemperature_{czname}'] = {
            'type': 'fixedTemperature',
            'cellZone': self._cell_zone_value(czname),
            'mode': 'uniform',
            'temperature': self._db.getValue(xpath)
        }

    def _addFixedField(self, data, czname, xpath, fieldType):
        if not self._is_enabled(xpath):
            return

        data[f'fixedValue_{czname}_{fieldType}'] = {
            'type': 'fixedValue',
            'cellZone': self._cell_zone_value(czname),
            'fieldValues': {
                fieldType: self._db.getValue(xpath)
            }
        }

    def _ras_model(self):
        try:
            return TurbulenceModelsDB.getRASModel(self._db)
        except (LookupError, ValueError, TypeError, KeyError):
            return None


# LWB-074: the p_rgh exclusion in FvConstraints.build() guards only the AUTO
# default limitPressure window (minFactor 0.5 / maxFactor 2). A window the user
# entered in the Advanced dialog is written for a p_rgh case too:
# multicomponentFluid/verticalChannel* run gravity with limitPressure
# minFactor 0.9 maxFactor 1.5, and v13 limitPressure.C:63-83 takes its
# reference pressure from the fixesValue or calculated p patches, which a
# p_rgh case's p has. (Appended here so no register-cited line moves.)
def _sameNumber(text, value) -> bool:
    try:
        return abs(float(text) - value) <= 1e-12 * max(1.0, abs(value))
    except (TypeError, ValueError):
        return False


def _userPressureWindow(db) -> bool:
    limits = '/numericalConditions/advanced/limits/'
    return not (_sameNumber(db.getValue(limits + 'minimumPressureFactor'), 0.5)
                and _sameNumber(db.getValue(limits + 'maximumPressureFactor'), 2))


def _inTableWindow(constraints, which: str, value):
    """limitTemperature evaluates the energy at its min and max, and v13 stops when a Table set is asked
    for a temperature outside its tables (UniformTable2.C checkRange: low <= T < high). So for a region
    whose material uses a Table set the written limit is pulled inside the tables' common temperature
    range; any other region keeps the user's value unchanged (ml-forms, found by the v13 runtime gate)."""
    try:
        from foamflow.base.material import tabulated
        db = constraints._db
        xpath = MaterialDB.getXPath(db.getValue(RegionDB.getXPath(constraints._rname) + '/material'))
        if not tabulated.selectsTables(db, xpath):
            return value
        w = tabulated.window(tabulated.load(db, xpath))
        if w is None:
            return value
        span = w.THigh - w.TLow
        t = float(value)
        t = max(t, w.TLow) if which == 'min' else min(t, w.THigh - 1e-3 * span)
        return value if t == float(value) else format(t, '.10g')
    except (LookupError, ValueError, TypeError):
        return value


def _fluid_region(db, rname):
    """FA-A04-6: the solid module solves only energy (applications/modules/solid),
    so U and turbulence constraints apply to fluid regions only. Unknown -> fluid."""
    try:
        return bool(db.getRegionProperties(rname).isFluid())
    except Exception:
        return True


def _addScalarFixedValues(writer, data, czname, xpath):
    """FA-RL2-8: user-defined scalar zone fixed values (fixedValueConstraint).
    scalarTransport.C:228-231 constrains with the mesh-level fvConstraints::New(mesh_)."""
    from foamflow.openfoam.system import fv_options
    for scalarID, fieldName in writer._db.getUserDefinedScalarsInRegion(writer._rname):
        vx = f'{xpath}/userDefinedScalars/scalar[scalarID="{scalarID}"]/value'
        if writer._db.getAttribute(vx, 'disabled') == 'false':
            data[f'fixedValue_{czname}_{fieldName}'] = fv_options.generateFixedValueField(czname, vx, fieldName)


def _boundMissingMin(field):
    """FA-RB2-10: fv::bound needs `min` (boundConstraint.C:53 lookup<scalar>)."""
    from foamflow.openfoam.generation_report import GenerationReport
    GenerationReport.current().error(
        f'Field Bounds: the fv::bound entry for "{field}" has no min; OpenFOAM 13 bound '
        f'requires field and min. The entry was not written to fvConstraints.')


def _yamlList(raw):
    """FA-A07-6: the entries of a free YAML list text; text that does not
    parse, or is not a list, gives none instead of aborting the write."""
    import logging
    import yaml
    log = logging.getLogger(__name__)
    try:
        value = yaml.safe_load(raw)
    except yaml.YAMLError:
        log.warning('fvConstraints: YAML list text does not parse; ignored: %r', raw)
        return []
    if not isinstance(value, list):
        if value is not None:
            log.warning('fvConstraints: YAML text is not a list; ignored: %r', raw)
        return []
    return value


# T8-S2 RX1-008: a solid region whose Cv is a table (heSolidThermo / eIcoTabulated,
# Cv a NonUniformTable: eIcoTabulatedThermo.C:36-60) stops v13 when limitTemperature
# evaluates the energy at its min / max outside the table ("1 out of range 250 to 800
# of NonUniformTable Cv"; limitTemperature.C:141-145 evaluates he at Tmin and Tmax).
# The written limits are pulled inside the Cv table's range, as _inTableWindow does for
# a fluid Table set. End-of-file override so no cited line moves (FF-H712).
def solid_cv_table_range(db, xpath):
    """(TLow, THigh) of the solid material's Cv table, or None (no Cv table)."""
    from foamflow.openfoam.constant.material_extras import _leaf
    try:
        if db.getValue(xpath + '/phase') != 'solid':
            return None
    except (LookupError, ValueError, TypeError):
        return None
    model = _leaf(db, xpath, 'solidThermoModel')
    temps = []
    if model == 'eIcoTabulated':                       # applySolidVariants wins (material_extras.py)
        temps = _leaf(db, xpath, 'solidThermoCoeffs').split()[0::2]
    elif not model:
        try:
            spec = db.getValue(xpath + '/specificHeat/specification')
        except (LookupError, ValueError, TypeError):
            spec = ''
        if spec == 'table':
            from foamflow.base.material import solid_tables
            temps = [t for t, _ in solid_tables.readRows(db, xpath + solid_tables.CV_TABLE)]
    try:
        temps = sorted(float(t) for t in temps)
    except (TypeError, ValueError):
        return None
    if len(temps) < 2 or temps[-1] <= temps[0]:
        return None
    return temps[0], temps[-1]


_inTableWindow_before_solid_cv = _inTableWindow


def _inTableWindow(constraints, which: str, value):  # noqa: F811
    value = _inTableWindow_before_solid_cv(constraints, which, value)
    try:
        db = constraints._db
        xpath = MaterialDB.getXPath(db.getValue(RegionDB.getXPath(constraints._rname) + '/material'))
        rng = solid_cv_table_range(db, xpath)
        if rng is None:
            return value
        low, high = rng
        t = float(value)
        t = max(t, low) if which == 'min' else min(t, high - 1e-3 * (high - low))
        return value if t == float(value) else format(t, '.10g')
    except (LookupError, ValueError, TypeError):
        return value


# ---- AB1.C2-FIX round 3 G4 / NEW-G2-6: a film region gets no limitPressure ------------------------------------
# The v13 film modules never constrain p: isothermalFilm / film call fvConstraints().constrain only on alpha, U, UEqn
# and he (applications/modules/isothermalFilm/continuityPredictor.C:48, correctAlpha.C:122-124,
# momentumPredictor.C:118; applications/modules/film/thermophysicalPredictor.C:47, 51); the film p is the thermo
# pressure (isothermalFilm.C:261). limitPressure still reads its window when it is constructed: without both min and
# max it scans the p patches for a fixed value (src/fvConstraints/limitPressure/limitPressure.C:63-87), and the film
# p writer gives every film patch zeroGradient, so the minFactor / maxFactor form fatals ("'minFactor' specified
# rather than 'min'", limitPressure.C:97-106). No v13 film tutorial ships fvConstraints in a film region
# (tutorials/multiRegion/film/*/system/film). A film region therefore gets no limitp entry, automatic or authored;
# the other entries (limitTemperature, constrained by film/thermophysicalPredictor.C:51) are kept.
def _is_film_region(rname) -> bool:
    # fx12 (T9 C2, D3): the film identity comes from region_solver_rule, the one D3 rule: film_region_name is the
    # name region_role answers 'film' for (None while the film model is off). A single-region case with the film on
    # is the film whatever its mesh region is called (the isothermal_film_standalone family, capability_registry).
    from foamflow.coredb.region_solver_rule import film_region_name
    try:
        film = film_region_name()
        if film is None:
            return False
        return not RegionDB.isMultiRegion() or rname == film
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


_buildWithLimitPressureInFilm = FvConstraints.build


def _buildWithoutLimitPressureInFilm(self):
    built = self._data is not None
    _buildWithLimitPressureInFilm(self)
    if built or not isinstance(self._data, dict) or 'limitp' not in self._data or not _is_film_region(self._rname):
        return self
    self._data.pop('limitp')
    if not self._data:
        self._data = None
        try:                                    # as build(): a stale file from an earlier generation goes
            path = self.fullPath()
            if path.exists():
                path.unlink()
        except OSError:
            pass
    return self


_buildWithoutLimitPressureInFilm.__wrapped__ = _buildWithLimitPressureInFilm
FvConstraints.build = _buildWithoutLimitPressureInFilm


# ------------------------------------------------ GW.7 gc (module tail): a per-field p override fixes p
# A boundary of any type may carry a per-field override (phaseFieldBC field="p" or "p_rgh") that the case
# writer writes verbatim to 0/p. turbineSiting (test_118) keeps its outlet an outflow boundary with
# `p uniformFixedValue`, as the v13 tutorial ships it (incompressibleFluid/turbineSiting/0/p outlet). v13 asks
# the patch field, not a FoamFlow boundary type: fixedValueFvPatchField::fixesValue() and
# mixedFvPatchField::fixesValue() return true (fixedValueFvPatchField.H:136-139, mixedFvPatchField.H:161-164),
# so p.needReference() is false and adjustPhi does nothing (adjustPhi.C:41), and limitPressure counts the
# patch as a reference (limitPressure.C:69-80). The types below are the v13 pressure patch fields derived from
# fixedValue or mixed (base class at the first `public` of each header under
# src/finiteVolume/fields/fvPatchFields): dynamicPressure (totalPressure, entrainmentPressure, fanPressure)
# derives fixedValue; inletOutlet, outletInlet (fixedMeanOutletInlet) and freestreamPressure derive mixed.
P_FIXING_OVERRIDE_TYPES = (
    'fixedValue', 'uniformFixedValue', 'totalPressure', 'uniformTotalPressure', 'fanPressure',
    'entrainmentPressure', 'prghTotalHydrostaticPressure', 'fixedMean', 'fixedMeanOutletInlet',
    'timeVaryingMappedFixedValue', 'freestreamPressure', 'inletOutlet', 'outletInlet',
)


def _pOverrideTypes(rname) -> list:
    """The `type` of every per-field p / p_rgh override on any boundary of the region."""
    import yaml
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    db = coredb.CoreDB()
    out = []
    for btype in BoundaryType:
        try:
            rows = BoundaryDB.getBoundaryConditionsByType(btype, rname or None)
        except (LookupError, ValueError, TypeError):
            continue
        for bcid, _name in rows:
            for field in ('p', 'p_rgh'):
                xp = BoundaryDB.getXPath(bcid) + f'/phaseFieldBC[@field="{field}"]'
                try:
                    if not db.exists(xp):
                        continue
                    data = yaml.safe_load(db.getValue(xp) or '')
                except Exception:  # noqa: BLE001 -- an unreadable override fixes nothing
                    continue
                if isinstance(data, dict) and data.get('type'):
                    out.append(str(data['type']))
    return out


_hasPressureReferenceBoundaryByType = FvConstraints._hasPressureReferenceBoundary


def _hasPressureReferenceBoundaryOrOverride(self) -> bool:
    """A boundary type that fixes p, or a per-field p override whose v13 patch field fixes the value."""
    if _hasPressureReferenceBoundaryByType(self):
        return True
    return any(t in P_FIXING_OVERRIDE_TYPES for t in _pOverrideTypes(getattr(self, '_rname', None)))


FvConstraints._hasPressureReferenceBoundary = _hasPressureReferenceBoundaryOrOverride


# ---- GW.7 PF-41 (2026-12-11): a fixed temperature source is written to its own region --------------------------
# v13 builds the fvConstraints of a region from system/<region>/fvConstraints (multiRegion/CHT/reverseBurner ships the
# file for gas only); the list was written to every region. A row without a region, or with one the case does not
# have, is reported as an error and not written.
def _actsInRegion(source: dict, index: int, rname: str) -> bool:
    from foamflow.commands.numerics.fixed_temperature import case_regions, region_refusal
    regions = case_regions()
    if not regions:
        return True
    bad = region_refusal(source, index - 1, regions)
    if bad is None:
        return str(source['region']).strip() == rname
    from foamflow.openfoam.generation_report import GenerationReport
    GenerationReport.current().error(f'Fixed Temperature Sources: {bad[1]}. The source was not written.')
    return False


def _hasRegionPressure(rname: str) -> bool:
    """A solid region has no p to limit (the maximum is kept out of it too, GG-356)."""
    try:
        return not RegionDB.isMultiRegion() or MaterialDB.isFluid(RegionDB.getMaterial(rname))
    except (LookupError, ValueError, TypeError):
        return True


# ---- FF-0969 (2026-12-12): the four constraint lists are written to their own region -----------------------------
# Per-Phase Temperature Limits, Field Bounds, Magnitude Limits and Patch Mean Velocity Forces were written to every
# region (patchMeanVelocityForce.C:55-59 stops a region without the patch). As for the fixed temperature sources
# (FF-0968): in a case with several regions an entry is written to the region it names only; one without a region of
# the case is reported as an error and not written. A single-region case is written as before.
def _listEntryActsInRegion(key: str, entry: dict, index: int, rname: str) -> bool:
    from foamflow.commands.numerics.advanced_rules import REGION_LISTS, entry_region_refusal
    from foamflow.commands.numerics.fixed_temperature import case_regions
    regions = case_regions()
    if not regions:
        return True
    bad = entry_region_refusal(entry, index, regions)
    if bad is None:
        return str(entry['region']).strip() == rname
    from foamflow.openfoam.generation_report import GenerationReport
    GenerationReport.current().error(f'{REGION_LISTS[key][1]}: {bad[1]}. The constraint was not written.')
    return False


# ---- FF-1118s (R11.16 w6): no automatic limitT where the region's module solves no energy ----------------------------
# The automatic limitT was written whenever the Energy switch was on. A module that solves no energy equation never
# constrains he, so v13 constructs the constraint, never applies it and warns that it was never used: isothermalFilm's
# thermophysicalPredictor only corrects the thermo (applications/modules/isothermalFilm/isothermalFilm.C:488-491) and
# fvConstraints().constrain is called on alpha, U and UEqn only (continuityPredictor.C:48, correctAlpha.C:122-124,
# momentumPredictor.C:118); limitTemperature acts on he (src/fvConstraints/limitTemperature/limitTemperature.C:81-95).
# The v13 isothermalFilm tutorial ships no fvConstraints (tutorials/isothermalFilm/rivuletPanel/system). The module
# decides, from region_solver_rule.MODULE_FACTS (solves_energy), as for fvSchemes / fvSolution
# (v13/solved_equations.py). Only the automatic entry (the one build() writes, key limitT) is dropped.
_buildWithAutoLimitTForEveryModule = FvConstraints.build


def _regionSolvesNoEnergy(rname) -> bool:
    try:
        from foamflow.coredb.region_solver_rule import MODULE_FACTS
        from foamflow.openfoam.v13.region_module import region_module
        facts = MODULE_FACTS.get(region_module(rname))
        return facts is not None and not facts.solves_energy
    except Exception as exc:  # noqa: BLE001 - an unknown module keeps today's output
        __import__('foamflow.openfoam.generation_report', fromlist=['x']).writer_fault('fv_constraints._regionSolvesNoEnergy', exc)
        return False


def _buildWithoutAutoLimitTWhereNoEnergy(self):
    built = self._data is not None
    _buildWithAutoLimitTForEveryModule(self)
    if built or not isinstance(self._data, dict) or 'limitT' not in self._data:
        return self
    if not _regionSolvesNoEnergy(self._rname):
        return self
    self._data.pop('limitT')
    if not self._data:
        self._data = None
        try:                                    # as build(): a stale file from an earlier generation goes
            path = self.fullPath()
            if path.exists():
                path.unlink()
        except OSError:
            pass
    return self


_buildWithoutAutoLimitTWhereNoEnergy.__wrapped__ = _buildWithAutoLimitTForEveryModule
FvConstraints.build = _buildWithoutAutoLimitTWhereNoEnergy

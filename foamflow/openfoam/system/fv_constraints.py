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
            BoundaryType.FREE_STREAM, BoundaryType.FAR_FIELD_RIEMANN,
            BoundaryType.SUBSONIC_INLET, BoundaryType.SUBSONIC_OUTFLOW,
            BoundaryType.SUPERSONIC_INFLOW, BoundaryType.SUPERSONIC_FREESTREAM,
            BoundaryType.SUPERSONIC_OUTFLOW, BoundaryType.PLENUM,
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
        if (ModelsDB.isEnergyModelOn() and not is_multiphase_euler()
                and not ModelsDB.isCompressibleVoF(self._db)):
            data['limitT'] = {
                'type': 'limitTemperature',
                'cellZone': 'all',
                'min': self._db.getValue('/numericalConditions/advanced/limits/minimumStaticTemperature'),
                'max': self._db.getValue('/numericalConditions/advanced/limits/maximumStaticTemperature')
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
        if (MaterialDB.isFluid(RegionDB.getMaterial(self._rname))
                and GeneralDB.isCompressible()
                and not usePrgh()
                and not self._isTransonic()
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
        if lp_min.strip():
            data['limitp'] = {'type': 'limitPressure', 'min': lp_min.strip()}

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
            for _b in (yaml.safe_load(_bound_raw) or []):
                if not isinstance(_b, dict) or not _b.get('field'):
                    continue
                _entry = {'type': 'bound', 'field': _b['field']}
                if _b.get('min') is not None:
                    _entry['min'] = _b['min']
                if _b.get('max') is not None:
                    _entry['max'] = _b['max']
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
            for lt in (yaml.safe_load(lt_raw) or []):
                if not isinstance(lt, dict) or not lt.get('phase'):
                    continue
                data[f"limitT{lt['phase']}"] = {
                    'type': 'limitTemperature',
                    'active': lt.get('active', 'yes'),
                    'cellZone': lt.get('cellZone', 'all'),
                    'min': lt.get('min'),
                    'max': lt.get('max'),
                    'phase': lt['phase'],
                }

        for czid, czname in self._db.getCellZones(self._rname):
            xpath = CellZoneDB.getXPath(czid)
            self._addFixedValues(data, czname, xpath + '/fixedValues')

        # The constraint itself, decided above so that limitPressure could be
        # skipped for the same case (FF-0049).
        if zero_d_enabled:
            data['zeroDimensionalFixedPressure1'] = {
                'type': 'zeroDimensionalFixedPressure',
                'pressure': zero_d.get('pressure', '101325'),
            }

        # Expert raw fvConstraints — verbatim fragment merged last (same escape
        # hatch as /models/fvModels/expertRaw; e.g. zeroDimensionalFixedPressure
        # which must pair with the fvModel of the same name, nc7h16).
        try:
            raw = self._db.getValue(ModelsDB.MODELS_XPATH + '/fvModels/constraintsExpertRaw') or ''
        except (LookupError, ValueError, TypeError):
            raw = ''
        if raw.strip():
            from foamflow.openfoam.constant.radiation_properties import _parse_raw_foam_dict
            data.update(_parse_raw_foam_dict(raw))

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
        self._addFixedVelocity(data, czname, xpath + '/velocity')
        if ModelsDB.isEnergyModelOn():
            self._addFixedTemperature(data, czname, xpath + '/temperature')

        modelsType = self._ras_model()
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

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Writer for constant/<region>/fvModels.

In OpenFOAM 13's modular solvers this file carries the per-region fvModels that
are authored at the constant level (as opposed to the system/<region>/fvModels
that FvOptions writes). Several v13 model families are handled here:

* radiation — ``radiation { type radiation; libs ("libradiationModels.so"); }``
  activates the radiation source term in the energy equation, paired 1:1 with
  the constant/<region>/radiationProperties model. It is emitted on exactly the
  same condition as the RadiationProperties writer (ModelsDB.isRadiationModelOn)
  and applies to both fluid and solid regions (e.g. reverseBurner gas + solid).

* heatSource and volume sources are emitted as OpenFOAM v13 fvModels entries,
  with region and zone selection handled by this writer.

* porousResistance and actuationDisk entries are authored from cell-zone
  conditions, using only OpenFOAM v13-supported model names.

The file is only written when at least one entry is produced, so cases without
constant-level fvModels gain no new file.
"""
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile; from foamflow.openfoam.generation_report import writer_fault

from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.system.writers.base import DictWriter
from foamflow.openfoam.system.writers.fv_options_writers import V13FvOptionsWriter
from foamflow.base.fv_models.fv_model import rotor_disk_table_errors, target_coeff_trim_coeffs
from foamflow.base.fv_models import (
    InterRegionHeatTransfer,
    InterRegionPorosityForce,
    IsotropicDamping,
    MultiphaseEulerCavitation,
    RotorDisk,
    WaveForcing,
    BXiIgnited,
    MultiCycleConstantBXiIgnition,
    CompressibleVoFCavitation,
    ConstantBXiIgnition,
    MassSource,
    OUForce,
    PhaseLimitStabilisation,
    SolidThermalEquilibrium,
    VoFCavitation,
    VoFTurbulenceDamping,
    V13RegistryFvModel,
    VolumeBlockage,
    VolumeSource,
    ZeroDimensionalFixedPressure,
)


def case_solver_modules():
    """FA-A28-6: the solver modules this case's regions run, or None when
    they cannot be told. Multi-region cases run the regionSolvers
    control_dict.py writes (fluid / multicomponentFluid / solid / film)."""
    if RegionDB.isMultiRegion():
        return _mrmpCaseRegionModules()  # MRMP: the modules regionSolvers names
    try:
        from foamflow.openfoam.solver import findSolver
        module = getattr(findSolver(), 'solver_module', '') or ''
    except Exception:
        return None
    return (module,) if module else None


def _region_is_fluid(db, rname):
    """True if the region is a fluid region.

    Defaults to True (legacy fluid behavior) for under-specified regions whose
    material — and therefore phase — has not been set yet, so heat-source gating
    never raises on minimal/in-test region setups.
    """
    try:
        return db.getRegionProperties(rname).isFluid()
    except LookupError:
        return True


def volume_source_entry_names(db, rname, getter=None):
    """{zone name: fvModels entry name} of every zone with Volume Source on.

    FA-A04-2: constant/fvModels is a dictionary (a repeated keyword replaces
    the earlier entry), so two zones need two names. One zone keeps the
    tutorial name `volumeSource` (incompressibleFluid/blockedChannel); two or
    more are written `volumeSource_<zone>`. 0/<field> sources use the same names
    (GeometricFieldSources.C:264 looks the fieldSource up by the entry name)."""
    if getter is None:
        getter = CellZoneDB.getConstantFvModels
    zones = [czname for czid, czname in db.getCellZones(rname)
             if getter(czid, db)['volumeSource']['enabled']]
    if len(zones) == 1:
        return {zones[0]: 'volumeSource'}
    return {z: f'volumeSource_{z}' for z in zones}


class FvModelsConstant(DictionaryFile):
    """Writer for constant/<region>/fvModels (radiation + solid heat sources)."""

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'fvModels')
        self._rname = rname
        self._db = CoreDBReader()

    def _stationary_phase_names(self) -> set:
        """OpenFOAM names of phases modelled as pureStationaryPhaseModel (fixed
        bed) — flagged `stationaryPhase=true` on their eulerEuler interaction
        pair. A stationary phase carries no momentum equation, so the solver
        registers no momentumTransport model for it; fvModels that look one up
        (phaseTurbulenceStabilisation) must skip it or the solver aborts in
        objectRegistry::lookupObject. Mirrors PhasePropertiesEuler._is_stationary."""
        # GG-310 follow-up: a solid-material phase is stationary at write time.
        from foamflow.openfoam.constant.phase_properties_euler import solid_phase_names
        names = set(solid_phase_names(self._db, self._rname))
        base = (RegionDB.getXPath(self._rname)
                + '/phaseInteractions/interactionModels/eulerEuler/pairs')
        if not self._db.exists(base):
            return names
        try:
            for pair in self._db.getElements(base + '/pair'):
                opts = {child.tag.split('}', 1)[-1]: (child.text or '') for child in pair}
                if (opts.get('stationaryPhase') or '').strip().lower() != 'true':
                    continue
                dispersed_mid = opts.get('dispersed', '').strip()
                if dispersed_mid:
                    names.add(MaterialDB.getOpenfoamName(dispersed_mid))
        except (LookupError, ValueError, TypeError):
            return names
        return names

    def build(self):
        if self._data is not None:
            return self

        data = {}

        # NOTE on entry ORDER: fvModels are constructed in dictionary order and
        # each entry's `libs` are loaded as it is constructed. The radiation
        # entry must come AFTER the clouds entry: cloud-coupled radiation
        # submodels (absorptionEmissionModel cloud / scatterModel cloud) are
        # registered by liblagrangianParcel.so, which the clouds entry loads —
        # radiation-first aborts with "Unknown absorptionEmissionModel type
        # cloud" (simplifiedSiwek). The tutorials order clouds before radiation.

        # buoyancyForce fvModel — the plain-p buoyancy formulation (the solver
        # keeps static p; usePrgh() is False). Emitted for a buoyant fluid region
        # when the buoyancyForce toggle is set and gravity is active. p_rgh/ph_rgh
        # cases carry buoyancy in the pressure equation, so isBuoyancyForceOn() is
        # False for them and this does not fire. Matches verticalChannel.
        buoyancy_configured = ModelsDB.isBuoyancyForceOn()
        if (self._feature_enabled('buoyancy_force', buoyancy_configured,
                                  'buoyancyForce')
                and _region_is_fluid(self._db, self._rname)):
            # GG-426: no gravity gate. v13 multicomponentFluid/filter writes
            # buoyancyForce with constant/g (0 0 0); buoyancyForce.C:76-80
            # reads the case's `g` and adds it, zero or not. The toggle is
            # off by default, so only a case that asks for the entry gets it.
            # (Was: emitted only when g != 0, which made filter unauthorable.)
            # The General page offers the toggle on the same terms
            # (FeatureAvailability.supports_plain_p_buoyancy).
            data['buoyancyForce'] = {'type': 'buoyancyForce'}
            data['buoyancyForce'].update(self._field_names(
                self._leaf_text(ModelsDB.MODELS_XPATH + '/buoyancyForceNames'),
                'buoyancyForce', 'buoyancyForce'))

        # Lagrangian clouds fvModel — registers each cloud's <cloudName>Properties
        # so a carrier solver (multicomponentFluid/fluid) tracks them. Authored
        # only for the multi-cloud case (e.g. coal + limestone); single-cloud and
        # dense-particle-solver cases use the legacy constant/cloudProperties
        # convention (an unnamed `clouds` fvModel resolves to it) and are left
        # untouched here to avoid regressing the working single-cloud path.
        # Guarded on the specific errors raised when the DPM/CoreDB state isn't
        # available (e.g. a mocked-DB unit test) — default to no registration.
        try:
            from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
            # DENSE resolves to a dense-particle solver (incompressibleDense-
            # ParticleFluid / denseParticleFluid) which constructs its cloud from
            # constant/cloudProperties ITSELF — an additional clouds fvModel
            # double-constructs the cloud against the unsuffixed U field and
            # fatals (`request for volVectorField U ... available: U.air`),
            # cf. the cyclone tutorial which has no constant/fvModels at all.
            if DPMModelManager.solverParticleType() not in (DPMParticleType.NONE,
                                                            DPMParticleType.DENSE):
                _clouds = DPMModelManager.properties().clouds or []
                # v13 Lagrangian framework: a cloud exists ONLY because of this
                # entry, and its KEYWORD is the cloud name that names
                # {0,constant,system}/Lagrangian/<name>/. Nothing else — no
                # constant/clouds list, no directory scan — constructs it, and
                # omitting the entry is silent: the case runs single-phase with
                # the whole Lagrangian tree unread.
                #
                # This replaces the legacy `clouds` block for such a cloud
                # rather than adding to it: `type clouds` + liblagrangianParcel
                # is the pre-v13 registration and would construct a second,
                # different cloud from a constant/<name>Properties that the v13
                # path never writes.
                from foamflow.openfoam.lagrangian.cloud_placement import v13_clouds_in_region  # AH CL P1-06
                from foamflow.openfoam.lagrangian.v13_writers import v13_cloud_type_name
                _v13 = [c for c in v13_clouds_in_region(_clouds, self._rname, self._db.getRegions())
                        if c.coupling_mode == 'twoWayFvModel']  # only in the carrier region's fvModels
                for _c in _v13:
                    data[_c.name] = {
                        'type': v13_cloud_type_name(_c.cloud_type),
                        'libs': ['"libLagrangianCloud.so"'],
                    }
                from foamflow.openfoam.lagrangian.cloud_placement import legacy_clouds_in_region  # FA-RL2-12
                _clouds = legacy_clouds_in_region(_clouds, self._rname, self._db.getRegions())
                if not _clouds or DPMModelManager.cloudsAsFunctionObject():
                    pass  # none, or carried by the controlDict `fvModel` function object
                elif len(_clouds) > 1:
                    data['clouds'] = {
                        'type': 'clouds',
                        'libs': ['"liblagrangianParcel.so"'],
                        'clouds': [c.name for c in _clouds],
                    }
                else:
                    # Single cloud: emit the unnamed `clouds` fvModel (no cloud
                    # list). OpenFOAM resolves it to the region's cloudProperties
                    # — matches the verticalChannel/multicomponentFluid tutorials,
                    # which use a bare `clouds { type clouds; libs (...); }` block.
                    data['clouds'] = {
                        'type': 'clouds',
                        'libs': ['"liblagrangianParcel.so"'],
                    }
        except (AssertionError, LookupError, AttributeError, ValueError):
            pass
        from foamflow.openfoam.v13.vof_clouds import apply as _vof_clouds; _vof_clouds(data, self._rname)  # GAP-V05-1

        # Radiation source term — paired with constant/<region>/radiationProperties.
        # Emitted after clouds (see ORDER note above).
        if ModelsDB.isRadiationModelOn():
            data['radiation'] = {
                'type': 'radiation',
                'libs': ['"libradiationModels.so"'],
            }
        if 'radiation' in data and not radiationHasAThermo(self._db, self._rname): del data['radiation']  # noqa: E701
        # Heat sources — solid regions only (fluid energy sources go to FvOptions).
        if not _region_is_fluid(self._db, self._rname):
            for czid, czname in self._db.getCellZones(self._rname):
                xpath = CellZoneDB.getXPath(czid) + '/sourceTerms/energy'
                if self._db.getAttribute(xpath, 'disabled') == 'false':
                    # v13 heatSource takes either q (per unit volume, W/m^3) or
                    # Q (total power, W) — never a volumeMode key. The energy
                    # source unit selects which is emitted.
                    entry = {
                        'type': 'heatSource',
                        'cellZone': 'all' if czname == 'All' else czname,
                    }
                    unit = self._db.getValue(xpath + '/unit')
                    value = self._heat_source_function1(xpath)
                    if unit == 'valuePerUnitVolume':
                        entry['q'] = value
                    elif unit == 'valueForEntireCellZone':
                        entry['Q'] = value
                    else:
                        raise ValueError(f'Unsupported source unit: {unit}')
                    data[f'energySource_{czname}'] = entry

        for czid, czname in self._db.getCellZones(self._rname):
            xpath = CellZoneDB.getXPath(czid)
            self._add_cell_zone_models(data, czname, xpath)
            self._add_source_terms(data, czname, xpath + '/sourceTerms'); _addScalarSources(self, data, czname, xpath + '/sourceTerms')  # FA-RL2-8

        for model in self._constant_fv_models():
            if model.enabled:
                data[model.entry_name] = model.to_openfoam_dict()
                extra = getattr(model, 'field_names', None)
                if extra:       # MA-069/070/071: name keys live with the model's coeffs
                    body = data[model.entry_name]
                    body = body.get(f'{model.model_type}Coeffs', body)
                    body.update(extra)

        # Only materialise the file when there is at least one entry.
        if data:
            self._data = data

        return self

    def _cell_zone_value(self, czname):
        return 'all' if czname == 'All' else czname

    def _enabled(self, xpath):
        try:
            return self._db.getAttribute(xpath, 'disabled') == 'false'
        except (LookupError, ValueError, TypeError):
            return False

    def _feature_enabled(self, feature, enabled, model_name=None):
        """Shared emission guard consumed by every relocated fvModel."""
        from foamflow.openfoam.feature_availability import should_emit_feature
        return should_emit_feature(
            self._db, feature, enabled, model_name=model_name, rname=self._rname)  # MRMP: this region

    def _add_cell_zone_models(self, data, czname, xpath):
        try:
            zone_type = self._db.getValue(xpath + '/zoneType')
        except (LookupError, ValueError, TypeError, KeyError):
            return
        if zone_type == 'porous':
            self._add_porous(data, czname, xpath + '/porous')
        elif zone_type == 'actuatorDisk':
            self._add_actuation_disk(data, czname, xpath + '/actuatorDisk')

    def _getVectorOrDefault(self, xpath, default):
        try:
            return self._db.getVector(xpath)
        except LookupError:
            return default

    def _porosity_coordinate_system(self, xpath, block):
        """The porosity model's ``coordinateSystem`` entry (MA-050).

        A non-blank porous/coordinateSystemName is written as a bare word, a
        lookup into the global coordinateSystems (coordinateSystemNew.C:36-41,
        tutorial incompressibleFluid/porousBlockage). Otherwise the inline
        cartesian + axesRotation block, with the pair of axes chosen by
        porous/axesOrder (axesRotation.C:242-262: e1/e2, e2/e3 or e3/e1;
        default e1/e2 = the historical output).
        """
        def leaf(tag):
            try:
                return (self._db.getValue(f'{xpath}/{tag}') or '').strip()
            except (LookupError, ValueError, TypeError, AttributeError):
                return ''
        name = leaf('coordinateSystemName')
        if name:
            return name
        d1 = self._db.getVector(f'{xpath}/{block}/direction1Vector')
        d2 = self._db.getVector(f'{xpath}/{block}/direction2Vector')
        order = leaf('axesOrder') or 'e1e2'
        rotation = {'type': 'axesRotation', 'e1': d1, 'e2': d2}
        if order != 'e1e2':
            try:
                d3 = self._db.getVector(f'{xpath}/direction3Vector')
            except (LookupError, ValueError, TypeError, AttributeError):
                d3 = None
            if order == 'e2e3' and d3:
                rotation = {'type': 'axesRotation', 'e2': d2, 'e3': d3}
            elif order == 'e3e1' and d3:
                rotation = {'type': 'axesRotation', 'e1': d1, 'e3': d3}
            else:
                self._report_warn(
                    f'Porosity axes order {order} needs a Direction-3 vector; '
                    'the default e1/e2 axes were written.')
        return {
            'type': 'cartesian',
            'origin': self._getVectorOrDefault(f'{xpath}/{block}/origin', [0, 0, 0]),
            'coordinateRotation': rotation,
        }

    def _field_names(self, text, key, label):
        """Optional field-name keys (MA-069/070/071) -> {key: value}.

        Unknown keys / malformed values are reported once and skipped; the v13
        default applies to every key left out.
        """
        from foamflow.base.fv_models.v13_registry import FIELD_NAME_KEYS, parse_field_names
        names, problems = parse_field_names(text, FIELD_NAME_KEYS[key])
        for problem in problems:
            self._report_warn(f'{label} field names: {problem}')
        return names

    def _leaf_text(self, xpath):
        try:
            return self._db.getValue(xpath) or ''
        except (LookupError, ValueError, TypeError, AttributeError):
            return ''

    @staticmethod
    def _report_warn(message):
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().warn(message)

    def _add_porous(self, data, czname, xpath):
        model = self._db.getValue(xpath + '/model')
        coeffs = {
            'cellZone': self._cell_zone_value(czname),
        }

        if model == 'darcyForchheimer':
            coeffs.update({
                'type': 'DarcyForchheimer',
                'd': self._db.getVector(xpath + '/darcyForchheimer/viscousResistanceCoefficient'),
                'f': self._db.getVector(xpath + '/darcyForchheimer/inertialResistanceCoefficient'),
                'coordinateSystem': self._porosity_coordinate_system(xpath, 'darcyForchheimer')
            })
        elif model == 'fixedCoeff':
            fixed = {
                'alpha': self._db.getVector(xpath + '/fixedCoeff/alpha'),
                'beta': self._db.getVector(xpath + '/fixedCoeff/beta'),
                'rhoRef': self._db.getValue(xpath + '/fixedCoeff/rhoRef'),
                'coordinateSystem': self._porosity_coordinate_system(xpath, 'fixedCoeff')
            }
            coeffs.update({
                'type': 'fixedCoeff',
                'fixedCoeffCoeffs': fixed,
            })
        elif model in ('powerLaw', 'solidification'):
            # MA-055: powerLaw.C:54-57 / solidification.C:55-58
            def leaf(tag, default=''):
                try:
                    return (self._db.getValue(f'{xpath}/{model}/{tag}') or default).strip()
                except (LookupError, ValueError, TypeError, AttributeError):
                    return default
            if model == 'powerLaw':
                block = {'C0': leaf('C0'), 'C1': leaf('C1')}   # FF-H1358: no default (powerLaw.C:55-56)
                if leaf('rho', 'rho') != 'rho':
                    block['rho'] = leaf('rho')
            else:
                block = {}
                for tag, dflt in (('T', 'T'), ('alpha', 'none'), ('rho', 'rho')):
                    if leaf(tag, dflt) != dflt:
                        block[tag] = leaf(tag)
                block['D'] = leaf('D', '0')
            # AUD-106: porosityModel.C:107 builds coordinateSystem::New(mesh,
            # coeffDict) for every model; powerLaw.C:54-57 / solidification.C:55-58
            # use that base constructor, so <model>Coeffs must carry it. The
            # direction vectors live with the Darcy-Forchheimer block.
            for src in (model, 'darcyForchheimer'):
                try:
                    block['coordinateSystem'] = self._porosity_coordinate_system(xpath, src)
                    break
                except (LookupError, ValueError, TypeError, AttributeError):
                    continue
            coeffs.update({'type': model, f'{model}Coeffs': block})
        else:
            return

        # MA-071: porosityForce.C:55-61 U/UNames, DarcyForchheimer.C:57-59 rho/mu/nu
        key = 'porosityForce.DarcyForchheimer' if model == 'darcyForchheimer' else 'porosityForce'
        coeffs.update(self._field_names(self._leaf_text(xpath + '/fieldNames'), key, 'porosity'))

        # Optional authored entry name (v13 filter tutorial names it 'filter1');
        # default keeps the historical porosity_<zone> convention.
        try:
            entry = self._db.getValue(xpath + '/entryName').strip()
        except (LookupError, ValueError, TypeError, AttributeError):
            entry = ''
        key = entry or f'porosity_{czname}'
        if key in data:
            # AUD-140: entries are keyed by name; a repeat would overwrite.
            self._report_warn(
                f'Porosity entry name {key} is used by more than one zone; '
                f'zone {czname} was written as porosity_{czname}.')
            key = f'porosity_{czname}'
        data[key] = {
            'type': 'porosityForce',
            'porosityForceCoeffs': coeffs,
        }

    def _heat_source_function1(self, xpath):
        """The heatSource q/Q value (MA-068).

        heatSource.C:69-100 reads q (or Q) with Function1<scalar>::New, so the
        energy block's constant / piecewiseLinear / polynomial specification
        is written in the same Function1 forms the semiImplicitSource uses.
        A constant (or an unreadable specification) is the historical plain
        number.
        """
        try:
            spec = self._db.getValue(xpath + '/specification') or 'constant'
        except (LookupError, ValueError, TypeError, AttributeError):
            spec = 'constant'
        if spec == 'constant':
            return self._db.getValue(xpath + '/constant')
        rate = DictWriter.for_backend(V13FvOptionsWriter).format_injection_rate(
            'q', spec, xpath, self._db)
        return rate['q']['explicit'] if rate else self._db.getValue(xpath + '/constant')

    def _add_actuation_disk(self, data, czname, xpath):
        # NOTE: no monitorMethod key — it is absent from the v13 turbineSiting
        # tutorial's actuationDisk and is not required by the v13 fvModel.
        names = self._field_names(
            self._leaf_text(xpath + '/fieldNames'), 'actuationDisk', 'actuationDisk')
        # GAP-V04-9: radialActuationDisk.C:53-56 adds `coeffs` (three scalars).
        radial = self._leaf_text(xpath + '/diskModel') == 'radialActuationDisk'
        data[f'actuationDisk_{czname}'] = {
            'type': 'radialActuationDisk' if radial else 'actuationDisk',
            'cellZone': self._cell_zone_value(czname),
            'diskDir': self._db.getVector(xpath + '/diskDirection'),
            'Cp': self._db.getValue(xpath + '/powerCoefficient'),
            'Ct': self._db.getValue(xpath + '/thrustCoefficient'),
            'diskArea': self._db.getValue(xpath + '/diskArea'),
            'upstreamPoint': self._db.getVector(xpath + '/upstreamPoint'),
            **names,
        }
        if radial:
            from foamflow.commands.cell_zones.condition import radial_coeffs  # FF-H1317: coeffs (c0 c1 c2);
            data[f'actuationDisk_{czname}']['coeffs'] = radial_coeffs(self._leaf_text(xpath + '/radialCoeffs')) or []

    def _add_source_terms(self, data, czname, xpath):
        if RegionDB.isMultiphaseRegion(self._rname, self._db) or ModelsDB.isSpeciesModelOn():
            materials: [str] = self._db.getList(xpath + '/materials/materialSource/material')
            for mid in materials:
                name = MaterialDB.getOpenfoamName(mid)
                if RegionDB.isMultiphaseRegion(self._rname, self._db):
                    name = 'alpha.' + name

                if self._add_source_field(data, czname, xpath + f'/materials/materialSource[material="{mid}"]', name):
                    sourceFieldName = self._source_field_name(czname, name)
                    # FA-A04-3: semiImplicitSource.C:174 eqn += Su - fvm::SuSp(-Sp, psi);
                    # Sp multiplies the solved field, so a copy of the species Sp on rho
                    # would be a different mass source. Continuity takes the explicit part.
                    if not RegionDB.isMultiphaseRegion(self._rname, self._db):   # fvModels.C:109-130: no VoF module asks for a rho source
                        species = data[sourceFieldName]['sources'][name]
                        data[sourceFieldName]['sources']['rho'] = {**species, 'implicit': 0}
        else:
            if self._add_source_field(data, czname, xpath + '/mass', 'rho'):
                try:
                    from foamflow.openfoam.v13.region_module import region_compressible
                    incompressible = region_compressible(self._rname) is False  # MRMP: the region's module
                except Exception as exc:
                    writer_fault('fv_models_constant._add_source_terms', exc); incompressible = False
                if incompressible:
                    # AUD-121: fvModels.C:129 checkApplied -- rho is never solved.
                    self._report_warn(
                        f'The mass source of zone {czname} acts on rho, which an '
                        'incompressible solver does not solve; v13 ignores it.')

        if _region_is_fluid(self._db, self._rname):
            self._add_source_field(data, czname, xpath + '/energy', self._energy_field_name())
            self._add_momentum_source(data, czname, xpath + '/momentum')

        modelsType = self._ras_model() if _region_is_fluid(self._db, self._rname) else None  # FA-A04-6
        if modelsType == TurbulenceModel.SPALART_ALLMARAS:
            self._add_source_field(data, czname, xpath + '/modifiedTurbulentViscosity', 'nuTilda')
        elif modelsType == TurbulenceModel.K_EPSILON:
            self._add_source_field(data, czname, xpath + '/turbulentKineticEnergy', 'k')
            self._add_source_field(data, czname, xpath + '/turbulentDissipationRate', 'epsilon')
        elif modelsType == TurbulenceModel.K_OMEGA or modelsType == TurbulenceModel.TRANSITION_SST:
            self._add_source_field(data, czname, xpath + '/turbulentKineticEnergy', 'k')
            self._add_source_field(data, czname, xpath + '/specificDissipationRate', 'omega')

    def _energy_field_name(self):
        """Name of the solved energy field: h for sensibleEnthalpy, e for
        sensibleInternalEnergy. semiImplicitSource looks its source up by the
        equation field's name (semiImplicitSource.C:148 fieldSu_[field.name()]),
        so a source keyed 'h' is silently ignored when the thermo solves for e
        (MA-semiImplicitSource-energy)."""
        try:
            from foamflow.openfoam.constant.thermophysical_properties import _constructFluid
            energy = str(_constructFluid(self._rname)['thermoType']['energy'])
        except Exception as exc:  # unreadable/under-specified region: keep the legacy key
            writer_fault('fv_models_constant._energy_field_name', exc); return 'h'
        from foamflow.openfoam.v13.absolute_energy import field_name  # GAP-V02-10/11: ha / ea
        return field_name(energy)

    def _add_source_field(self, data, czname, xpath, field_type):
        if not self._enabled(xpath):
            return False

        writer = DictWriter.for_backend(V13FvOptionsWriter)
        data[self._source_field_name(czname, field_type)] = {
            'type': writer.source_term_type(),
            'cellZone': self._cell_zone_value(czname),
            'volumeMode': self._volume_mode(xpath),
            'sources': writer.format_injection_rate(field_type, self._source_specification(xpath, field_type), xpath, self._db)
        }
        return True

    def _add_momentum_source(self, data, czname, xpath):
        """Momentum (U) semiImplicitSource — the vector sibling of the scalar
        sources above (planarPoiseuille's constant pressure-gradient forcing).
        The velocity source is a vector, so it cannot go through
        format_injection_rate, which formats a single scalar leaf.
        """
        if not self._db.exists(xpath) or not self._enabled(xpath):
            return False

        data[f'vectorSource_{czname}_U'] = {
            'type': DictWriter.for_backend(V13FvOptionsWriter).source_term_type(),
            'cellZone': self._cell_zone_value(czname),
            'volumeMode': self._volume_mode(xpath),
            'sources': {
                'U': {
                    'explicit': self._db.getVector(xpath + '/constant'),
                    'implicit': 0,
                }
            },
        }
        return True

    def _source_field_name(self, czname, field_type):
        return f'scalarSource_{czname}_{field_type}'

    def _source_specification(self, xpath, field_type):
        if field_type in ['nuTilda', 'k', 'epsilon', 'omega']:
            return 'constant'
        return self._db.getValue(xpath + '/specification')

    def _volume_mode(self, xpath):
        unit = self._db.getValue(xpath + '/unit')
        if unit == 'valueForEntireCellZone':
            return 'absolute'
        if unit == 'valuePerUnitVolume':
            return 'specific'
        raise ValueError(f'Unsupported source unit: {unit}')

    def _ras_model(self):
        try:
            return TurbulenceModelsDB.getRASModel(self._db)
        except (LookupError, ValueError, TypeError, KeyError):
            return None

    def _constant_fv_models(self):
        models = []
        settings = ModelsDB.getConstantFvModels(self._db)

        cavitation = RegionDB.getCavitationFvModel(self._rname, self._db)
        if cavitation:
            coeff_style = settings['cavitation'].get('coeffStyle', 'auto')
            if coeff_style == 'auto':
                coeff_style = 'flatSelected' if RegionDB.isCompressibleVoFRegion(self._rname, self._db) else 'allModelCoeffs'
            cavitation_kwargs = {
                'model': cavitation['model'],
                'liquid': cavitation['liquid'],
                'pSat': cavitation['pSat'],
                'schnerrSauer': cavitation['schnerrSauer'],
                'kunz': cavitation['kunz'],
                'merkle': cavitation['merkle'],
                # Saito is compressible-only; the dialog gates the selection, and
                # VoFCavitation writes SaitoCoeffs only when it is the model.
                'saito': cavitation.get('saito', {}),
                'coeff_style': coeff_style,
            }
            if RegionDB.isEulerEulerRegion(self._rname, self._db):
                models.append(MultiphaseEulerCavitation(
                    phases=cavitation.get('phases', f"({cavitation['liquid']})"),
                    model=cavitation['model'],
                    pSat=cavitation['pSat'],
                    kunz=cavitation['kunz'],
                    schnerrSauer=cavitation['schnerrSauer'],
                    merkle=cavitation['merkle'],
                    saito=cavitation.get('saito', {})))
            elif RegionDB.isCompressibleVoFRegion(self._rname, self._db):
                models.append(CompressibleVoFCavitation(**cavitation_kwargs))
            else:
                models.append(VoFCavitation(**cavitation_kwargs))

        damping = settings['vofTurbulenceDamping']
        if self._feature_enabled(
                'vof_turbulence_damping', damping['enabled'],
                'vofTurbulenceDamping'):
            models.append(VoFTurbulenceDamping(delta=damping['delta'], compressible=RegionDB.isCompressibleVoFRegion(self._rname, self._db)))  # FA-RL1-9

        stabilisation = settings['phaseLimitStabilisation']
        if self._feature_enabled(
                'phase_limit_stabilisation', stabilisation['enabled'],
                'phaseLimitStabilisation'):
            models.append(PhaseLimitStabilisation(
                field=stabilisation['field'],
                rate=stabilisation['rate'],
                residualAlpha=stabilisation['residualAlpha']))

        pts = settings['phaseTurbulenceStabilisation']
        if self._feature_enabled(
                'phase_turbulence_stabilisation', pts['enabled'],
                'phaseTurbulenceStabilisation'):
            primary = RegionDB.getMaterial(self._rname)
            names = [MaterialDB.getOpenfoamName(mid)
                     for mid in [primary] + list(RegionDB.getSecondaryMaterials(self._rname))]
            models.extend(_phaseTurbulenceEntries(pts, names, self._stationary_phase_names()))

        phase_change = settings['phaseChange']
        if self._feature_enabled(
                'phase_change', phase_change['enabled'], 'phaseChange'):
            if phase_change.get('mechanism') == 'massDiffusionLimitedPhaseChange':
                import yaml
                from foamflow.base.fv_models.fv_model import MassDiffusionLimitedPhaseChange
                raw = (phase_change.get('interfaceComposition') or '').strip()
                comps = yaml.safe_load(raw) if raw else []
                models.append(MassDiffusionLimitedPhaseChange(
                    phases=_phasePair(phase_change['phases']),
                    energySemiImplicit=phase_change['energySemiImplicit'],
                    interface_compositions=comps if isinstance(comps, list) else [],
                    diffusiveBlending=phase_change['diffusiveBlending'],
                    diffusiveCorrelation=phase_change['diffusiveCorrelation'],
                    diffusiveLe=phase_change['diffusiveLe']))
            elif phase_change.get('mechanism') in ('coefficientPhaseChange', 'coefficientMassTransfer'):
                # GAP-V04-5 coefficientPhaseChange.C:43-48 + phaseChange.C:45 (energySemiImplicit);
                # GAP-V04-4 coefficientMassTransfer.C:43-46 + massTransfer.C:62-67 (phases, C)
                from foamflow.base.fv_models.fv_model import V13RegistryFvModel
                mechanism = phase_change['mechanism']
                params = {'phases': _phasePair(phase_change['phases'])}
                if mechanism == 'coefficientPhaseChange':
                    params['energySemiImplicit'] = phase_change['energySemiImplicit']
                params['C'] = phase_change.get('C') or '0.1'
                models.append(V13RegistryFvModel(kind=mechanism, entry_name='phaseChange',
                                                 params=params))
            else:
                from foamflow.base.fv_models.fv_model import PhaseChange
                models.append(PhaseChange(
                    phases=_phasePair(phase_change['phases']),
                    energySemiImplicit=phase_change['energySemiImplicit'],
                    pressureImplicit=phase_change['pressureImplicit'],
                    saturationType=phase_change['saturationType'],
                    saturationValue=phase_change['saturationValue'], saturationCoeffs=dict(
                        phase_change.get('saturationCoeffs') or {},
                        values=phase_change.get('saturationValues', ''))))   # GAP-V05-45

        # Structured wall-boiling stack (wallBoiling family + boilingBed): a YAML list
        # of typed fvModels emitted verbatim from their structured specs.
        wb_raw = (settings.get('wallBoilingModels') or '').strip()
        if self._feature_enabled('wall_boiling', bool(wb_raw), 'wallBoilingModels'):
            import yaml
            from foamflow.base.fv_models.fv_model import PhaseChange, WallBoiling, RawFvModel
            for entry in (yaml.safe_load(wb_raw) or []):
                if not isinstance(entry, dict):
                    continue
                kind = entry.get('kind')
                name = entry.get('name', kind)
                from foamflow.base.fv_models.v13_registry import validate_wall_boiling_entry, WALL_BOILING_OPTIONAL
                for problem in validate_wall_boiling_entry(entry):
                    self._report_warn(f'Wall boiling stack {name}: {problem}')
                if kind == 'heatTransferLimitedPhaseChange':
                    models.append(PhaseChange(
                        entry_name=name, phases=entry.get('phases', '(liquid gas)'),
                        energySemiImplicit=entry.get('energySemiImplicit', 'yes'),
                        pressureImplicit=entry.get('pressureImplicit', 'no'),
                        saturation=entry.get('saturation')))
                elif kind in ('wallBoiling', 'phaseSurfaceBoiling'):
                    models.append(WallBoiling(
                        entry_name=name, model_type=kind,
                        phases=entry.get('phases', '(liquid gas)'),
                        phase=entry.get('phase'),
                        energySemiImplicit=entry.get('energySemiImplicit', 'no'),
                        saturation=entry.get('saturation'),
                        partitioningModel=entry.get('partitioningModel'),
                        nucleationSiteModel=entry.get('nucleationSiteModel'),
                        departureDiameterModel=entry.get('departureDiameterModel'),
                        departureFrequencyModel=entry.get('departureFrequencyModel'),
                        # FA-A78-9: wallBoiling.C:285-293 (phaseSurfaceBoiling reads none of them)
                        optional={k: entry[k] for k in WALL_BOILING_OPTIONAL
                                  if kind == 'wallBoiling' and entry.get(k) not in (None, '')}))
                elif kind == 'raw' and isinstance(entry.get('body'), dict):
                    # A structured verbatim block (bedHeat semiImplicitSource) kept as
                    # a typed dict — emitted as-is under its name.
                    models.append(RawFvModel(entry_name=name, body=entry['body']))

        # GAP-V05-10/12..22: the structured wallBoiling / phaseSurfaceBoiling group.
        # It replaces a stack entry of the same name (said in the report).
        wb = settings.get('wallBoiling') or {}
        if self._feature_enabled('wall_boiling', wb.get('enabled'), 'wallBoiling'):
            structured = _structuredWallBoiling(wb)
            if any(getattr(m, 'entry_name', None) == structured.entry_name for m in models):
                self._report_warn(f'Wall boiling: the structured {structured.entry_name} '
                                  'replaces the stack entry of the same name')
                models[:] = [m for m in models
                             if getattr(m, 'entry_name', None) != structured.entry_name]
            models.append(structured)

        # GAP-V05-5/7/8/9/11: the structured multiphaseEuler fvModel groups.
        for name, feature in _EULER_FV_MODEL_FEATURES.items():
            stored = settings.get(name) or {}
            if self._feature_enabled(feature, stored.get('enabled'), name):
                if any(getattr(m, 'entry_name', None) == name for m in models):
                    self._report_warn(f'{name}: the structured group replaces the entry '
                                      'of the same name')
                    models[:] = [m for m in models if getattr(m, 'entry_name', None) != name]
                models.append(_structuredEulerFvModel(name, stored))

        zero_d = settings.get('zeroDimensionalFixedPressure', {})
        if self._feature_enabled(
                'zero_d_reactor', zero_d.get('enabled'),
                'zeroDimensionalFixedPressure'):
            models.append(ZeroDimensionalFixedPressure())
        # GAP-V04-14: zeroDimensionalMassSource.C:45-57 -- massFlowRate [kg/s]
        zero_d_mass = settings.get('zeroDimensionalMassSource', {})
        if self._feature_enabled('zero_d_mass_source', zero_d_mass.get('enabled'),
                                 'zeroDimensionalMassSource'):
            from foamflow.base.fv_models.fv_model import V13RegistryFvModel
            models.append(V13RegistryFvModel(
                kind='zeroDimensionalMassSource', entry_name='zeroDimensionalMassSource',
                params={'massFlowRate': zero_d_mass.get('massFlowRate') or '1e-4'}))
        # GAP-V04-2 buoyancyEnergy.C:51-60 (phase, U); GAP-V04-13 viscousHeating.C:50-53 (phase)
        for feature, key, names in (('buoyancy_energy', 'buoyancyEnergy', (('phase', 'phase'), ('U', 'UName'))),
                                    ('viscous_heating', 'viscousHeating', (('phase', 'phase'),))):
            entry = settings.get(key, {})
            if (self._feature_enabled(feature, entry.get('enabled'), key)
                    and _region_is_fluid(self._db, self._rname)):
                from foamflow.base.fv_models.fv_model import V13RegistryFvModel
                models.append(V13RegistryFvModel(kind=key, entry_name=key, params={
                    word: entry[leaf].strip() for word, leaf in names
                    if str(entry.get(leaf) or '').strip()}))
        ht = settings.get('heatTransfer', {})
        if (self._feature_enabled('heat_transfer', ht.get('enabled'), 'heatTransfer')
                and _region_is_fluid(self._db, self._rname)):
            models.append(_heat_transfer_model(ht))  # GAP-V04-7

        ou_force = settings['ouForce']
        if self._feature_enabled('ou_force', ou_force['enabled'], 'ouForce'):
            models.append(OUForce(
                sigma=ou_force['sigma'],
                alpha=ou_force['alpha'],
                kUpper=ou_force['kUpper'],
                kLower=ou_force['kLower']))

        ignition = settings['xiIgnition']
        if self._feature_enabled('xi_ignition', ignition['enabled'], 'xiIgnition'):
            if ignition['type'] in ('constantbXiIgnition', 'multiCycleConstantbXiIgnition'):
                _common = dict(
                    cellZone=ignition['cellZone'],
                    start=ignition['start'],
                    duration=ignition['duration'],
                    strength=ignition['strength'],
                    xiCorrType=ignition['xiCorrType'],
                    xiCorrCellZone=ignition['xiCorrCellZone'],
                    xiCorrThickness=ignition.get('xiCorrThickness', '0.001'),
                    xiCorrCylinderFraction=ignition.get('xiCorrCylinderFraction', '0.25'),
                    xiCorrBMin=ignition.get('xiCorrBMin', ''),
                    xiCorrSphereFraction=ignition.get('xiCorrSphereFraction', ''))
                if ignition['type'] == 'multiCycleConstantbXiIgnition':
                    models.append(MultiCycleConstantBXiIgnition(
                        period=ignition.get('period', '720'),
                        combustionDuration=ignition.get('combustionDuration', '245'),
                        **_common))
                else:
                    models.append(ConstantBXiIgnition(**_common))
            else:
                models.append(BXiIgnited())

        self._append_fvmodels_families(models, settings)

        volume_source_names = volume_source_entry_names(self._db, self._rname)
        blockage_phases = {}        # FA-A04-2: entry name -> volumePhase
        equilibrium_phases = []     # FA-A04-2: solidPhase of each entry
        for czid, _czname in self._db.getCellZones(self._rname):
            zone_settings = CellZoneDB.getConstantFvModels(czid, self._db)
            for blockage in zone_settings['volumeBlockages']:
                # volumeBlockage.C:56-62 has no zone: the same name and phase
                # from two zones is one model; a different phase gets its own name.
                bname = blockage['entryName']
                if blockage_phases.get(bname) == blockage['volumePhase']:
                    continue
                if bname in blockage_phases:
                    bname = f"{bname}_{blockage['volumePhase']}"
                    if bname in blockage_phases:
                        continue
                blockage_phases[bname] = blockage['volumePhase']
                models.append(VolumeBlockage(
                    entry_name=bname,
                    volumePhase=blockage['volumePhase']))

            equilibrium = zone_settings['solidThermalEquilibrium']
            if equilibrium['enabled'] and equilibrium['solidPhase'] not in equilibrium_phases:
                # solidThermalEquilibrium.C:53-57 has no zone: one model per solid phase.
                _ste = SolidThermalEquilibrium(solidPhase=equilibrium['solidPhase'])
                if equilibrium_phases:
                    _ste.entry_name = f"solidThermalEquilibrium_{equilibrium['solidPhase']}"
                equilibrium_phases.append(equilibrium['solidPhase'])
                models.append(_ste)

            volume_source = zone_settings['volumeSource']
            if volume_source['enabled']:
                _vs = VolumeSource(
                    cellZone=self._cell_zone_value(volume_source['cellZone']),
                    volumetricFlowRate=volume_source['volumetricFlowRate'])
                _vs.entry_name = volume_source_names.get(_czname, 'volumeSource')
                _vs.field_names = self._field_names(
                    volume_source.get('fieldNames', ''), 'volumeSource', 'volumeSource')
                models.append(_vs)

            mass_source = zone_settings['massSource']
            if mass_source['enabled']:
                # phase is a multiphase-only key (multiphaseEuler / multicomponent);
                # for single-phase the v13 massSource omits it.
                phase = mass_source['phase'] if RegionDB.isMultiphaseRegion(self._rname, self._db) else ''
                entry_name = 'massSource' if _czname == 'All' else f'massSource_{_czname}'
                _ms = MassSource(
                    entry_name=entry_name,
                    cellZone=self._cell_zone_selection(mass_source, _czname),
                    phase=phase,
                    massFlowRate=self._mass_flow_rate(mass_source['massFlowRate']))
                _ms.field_names = self._field_names(
                    mass_source.get('fieldNames', ''), 'massSource', 'massSource')
                models.append(_ms)

            acceleration = zone_settings.get('acceleration') or {}
            if acceleration.get('enabled'):
                models.append(_acceleration_model(acceleration, _czname))  # GAP-V04-1

        return models

    def _cell_zone_selection(self, mass_source, czname):
        """v13 cellZone: a named zone, or a containsPoints selection dict
        (filter/injection tutorials) when point-based selection is chosen."""
        if mass_source.get('cellZoneType') == 'containsPoints':
            p = mass_source['point']
            return {
                'type': 'containsPoints',
                'points': [[float(p['x']), float(p['y']), float(p['z'])]],
            }
        return self._cell_zone_value(czname)

    @staticmethod
    def _mass_flow_rate(rate):
        """Build the v13 massFlowRate value: a scalar for `constant`, or a
        Function1 sub-dictionary for `square`/`scale` (scale uses squarePulse,
        matching the filter/injection tutorials)."""
        rate_type = rate.get('type', 'constant')
        if rate_type == 'square':
            s = rate['square']
            return {
                'type': 'square',
                'amplitude': s['amplitude'],
                'frequency': s['frequency'],
                'level': s['level'],
                'markSpace': s['markSpace'],
            }
        if rate_type == 'scale':
            s = rate['scale']
            return {
                'type': 'scale',
                'scale': 'squarePulse',
                'start': s['start'],
                'duration': s['duration'],
                'value': s['value'],
            }
        return rate['constant']

    def _append_fvmodels_families(self, models, settings):
        """Track F: broader v13 fvModels families authored at /models/fvModels
        (wave damping/forcing, inter-region coupling, rotorDisk). Each is emitted
        only when enabled."""
        iso = settings['isotropicDamping']
        if self._feature_enabled(
                'isotropic_damping', iso['enabled'], 'isotropicDamping') \
                and _region_is_fluid(self._db, self._rname):  # FA-RL1-10: needs U
            models.append(IsotropicDamping(
                origin=iso['origin'], direction=iso['direction'],
                scaleStart=iso['scaleStart'], scaleDuration=iso['scaleDuration'],
                lambdaValue=iso['lambdaValue'], value=iso['value'],
                scaleType=iso.get('scaleType', 'halfCosineRamp'), U=iso.get('UName', '')))

        vd = settings.get('verticalDamping', {})
        if self._feature_enabled(
                'vertical_damping', vd.get('enabled', False), 'verticalDamping'):
            # GAP-V04-12: verticalDamping.C:45-79, forcing.C:45-103
            from foamflow.base.fv_models.fv_model import VerticalDamping
            models.append(VerticalDamping(
                origin=vd['origin'], direction=vd['direction'],
                scaleStart=vd['scaleStart'], scaleDuration=vd['scaleDuration'],
                lambdaValue=vd['lambdaValue'], lambdaBoundary=vd['lambdaBoundary'],
                writeForceFields=vd['writeForceFields'], scaleType=vd['scaleType'],
                U=vd['UName']))

        wave = settings['waveForcing']
        if self._feature_enabled('wave_forcing', wave['enabled'], 'waveForcing'):
            models.append(WaveForcing(
                liquidPhase=wave['liquidPhase'],
                origins=self._parse_vector_list(wave['origins']),
                directions=self._parse_vector_list(wave['directions']),
                scaleStart=wave['scaleStart'], scaleDuration=wave['scaleDuration'],
                lambdaCoeff=wave['lambdaCoeff'],
                lambdaBoundaryCoeff=wave['lambdaBoundaryCoeff'],
                lambdaValue=wave['lambdaValue'],
                writeForceFields=wave['writeForceFields'],
                lambdaSpecification=wave['lambdaSpecification'],
                scaleType=wave.get('scaleType', 'halfCosineRamp'), U=wave.get('UName', '')))

        irht = settings['interRegionHeatTransfer']
        irht_side = None
        if self._feature_enabled(
                'inter_region_heat_transfer', irht['enabled'],
                'interRegionHeatTransfer'):
            irht_side = self._inter_region_side(irht)
        if irht_side is not None:
            _nbr, _master = irht_side
            _irht = InterRegionHeatTransfer(
                nbrRegion=_nbr, master=_master,
                interpolationMethod=irht['interpolationMethod'], semiImplicit=irht['semiImplicit'],
                Av=irht.get('Av', ''), AoV=irht.get('AoV', ''),
                htcModel=irht.get('heatTransferCoefficientModel', ''),
                htc=irht.get('htc', ''), htcFunc=irht.get('htcFunc', ''),
                U=irht.get('htcU', ''), UNbr=irht.get('htcUNbr', ''),
                a=irht.get('htcA', ''), b=irht.get('htcB', ''), c=irht.get('htcC', ''),
                L=irht.get('htcL', ''), Pr=irht.get('htcPr', ''))
            _irht.field_names = self._field_names(
                irht.get('fieldNames', ''), 'interRegionHeatTransfer', 'interRegionHeatTransfer')
            models.append(_irht)

        irpf = settings['interRegionPorosityForce']
        if self._feature_enabled(
                'inter_region_porosity_force', irpf['enabled'],
                'interRegionPorosityForce') and self._rname != irpf['nbrRegion']:  # FA-RL2-10
            _irpf = InterRegionPorosityForce(
                nbrRegion=irpf['nbrRegion'], interpolationMethod=irpf['interpolationMethod'],
                d=irpf['d'], f=irpf['f'], origin=irpf['origin'], e1=irpf['e1'], e2=irpf['e2'],
                coordinateSystemName=irpf.get('coordinateSystemName', ''))
            _irpf.field_names = self._field_names(
                irpf.get('fieldNames', ''), 'interRegionPorosityForce', 'interRegionPorosityForce')
            models.append(_irpf)

        rotor = settings['rotorDisk']
        if (self._feature_enabled('rotor_disk', rotor['enabled'], 'rotorDisk')
                and self._rotor_disk_belongs_here(rotor)):
            blade = self._parse_json(rotor['blade'], default=[])
            profiles = self._parse_json(rotor['profiles'], default={})
            problems = rotor_disk_table_errors(blade, profiles)
            if problems:
                # AUD-108: rotorDisk.C:511-512 reads blade and profiles as
                # required sub-dicts; a blade is never invented.
                self._report_warn(
                    'Rotor Disk is enabled but its tables are not usable, so no '
                    'rotorDisk entry was written: ' + ' '.join(problems))
                blade = None
        else:
            blade = None
            if (self._feature_enabled('rotor_disk', rotor['enabled'], 'rotorDisk')
                    and not self._rotor_disk_zone_in_mesh(rotor)):
                # FA-A34-4: generatedCellZone.C:100-115 reads the cellZone by
                # name (or `all`); a zone no region holds is never constructed.
                self._report_warn(
                    f"Rotor Disk is enabled but its cell zone "
                    f"'{rotor.get('cellZone', '')}' is not a cell zone of the mesh, "
                    "so no rotorDisk entry was written.")
        if blade is not None:
            models.append(RotorDisk(
                cellZone=self._cell_zone_value(rotor['cellZone']), nBlades=rotor['nBlades'], tipEffect=rotor['tipEffect'],
                inletFlowType=rotor['inletFlowType'], inletVelocity=rotor['inletVelocity'],
                origin=rotor['origin'], axis=rotor['axis'], refDirection=rotor['refDirection'],
                omega=rotor['omega'], trimModel=rotor['trimModel'],
                theta0=rotor['theta0'], theta1c=rotor['theta1c'], theta1s=rotor['theta1s'],
                beta0=rotor['beta0'], beta1c=rotor['beta1c'], beta2s=rotor['beta2s'],
                rhoRef=rotor['rhoRef'],
                blade={'data': blade} if blade else {},
                profiles=profiles,
                geometryMode=rotor.get('geometryMode', 'specified'),
                pointAbove=(self._parse_vector_list(rotor.get('pointAbove', '')) or [[]])[0],
                targetTrim=(self._parse_yaml_mapping(rotor.get('targetTrim', ''))
                            or target_coeff_trim_coeffs(rotor.get('targetCoeffTrim', {}))),  # GAP-V04-69..82
                inletNormalVelocity=rotor.get('inletNormalVelocity', ''),
                UName=rotor.get('UName', '')))

        self._append_additional_models(models, settings)
        from foamflow.openfoam.constant.solidification_emit import append_dedicated_models
        append_dedicated_models(models, self._db, self._rname)

    def _rotor_disk_belongs_here(self, rotor):
        """AUD-109: rotorDisk is a global setting with one cellZone, but only
        the region that holds that zone can construct it (generatedCellZone.C:
        109-117 aborts "Cannot find cellZone" elsewhere). The pseudo-zone
        'All'/'all' means the whole mesh and stays in every region."""
        zone = str(rotor.get('cellZone', '')).strip()
        if zone in ('All', 'all'):
            return True
        try:
            return zone in [n for _i, n in self._db.getCellZones(self._rname)]
        except (LookupError, ValueError, TypeError, AttributeError):
            return True

    def _inter_region_side(self, irht):
        """FA-A28-2: interRegionHeatTransfer is one entry per region, each
        naming the other region, one master and one not (interRegionModel.C:
        45-54, 68-75; tutorials/multiRegion/CHT/heatExchanger air master false,
        porous master true). The stored entry belongs to the region that is
        not its neighbour; the neighbour gets the mirror (nbrRegion = owner,
        master flipped). Returns (nbrRegion, master) or None to write nothing."""
        nbr = str(irht.get('nbrRegion', '')).strip()
        master = str(irht.get('master', 'false')).strip().lower()
        try:
            regions = list(self._db.getRegions())
        except (LookupError, ValueError, TypeError, AttributeError):
            regions = []
        if self._rname != nbr:
            return nbr, irht.get('master', 'false')
        owners = [r for r in regions if r != nbr]
        if len(owners) != 1:
            self._report_warn(
                'Inter-Region Heat Transfer: the neighbour region '
                f"'{nbr}' gets no mirrored entry because the case has "
                f'{len(owners)} other regions; set the entry per region.')
            return None
        flipped = 'false' if master in ('true', 'yes', 'on', '1') else 'true'
        return owners[0], flipped

    def _rotor_disk_zone_in_mesh(self, rotor):
        """FA-A34-4: True when the rotorDisk cellZone is `All` or a cell
        zone of some region of the mesh."""
        zone = str(rotor.get('cellZone', '')).strip()
        if zone in ('All', 'all'):
            return True
        try:
            return any(zone == n for r in self._db.getRegions()
                       for _i, n in self._db.getCellZones(r))
        except (LookupError, ValueError, TypeError, AttributeError):
            return True

    def _append_additional_models(self, models, settings):
        """R2-fix5 GFVM: registry-backed v13 fvModels (SMC-xxx) authored as a
        YAML list in /models/fvModels/additionalModels. An entry with a
        ``region`` is written only into that region's fvModels; one without is
        written into every region's (like the other global fvModels groups).
        Invalid entries are skipped and reported, never fatal."""
        raw = (settings.get('additionalModels') or '').strip()
        if not raw:
            return
        import yaml
        from foamflow.base.fv_models.v13_registry import (
            EDITOR_KEYS, SPECS, validate_entry)
        from foamflow.openfoam.generation_report import GenerationReport
        try:
            entries = yaml.safe_load(raw) or []
        except yaml.YAMLError as ex:
            GenerationReport.current().warn(
                f'Additional fvModels YAML could not be read and was skipped: {ex}')
            return
        if not isinstance(entries, list):
            GenerationReport.current().warn(
                'Additional fvModels must be a YAML list; nothing was written.')
            return
        from foamflow.base.fv_models.v13_registry import duplicate_names
        later = {j for _i, j, _n in duplicate_names(entries)}
        for idx, entry in enumerate(entries):
            if idx in later:
                GenerationReport.current().warn(
                    f'Additional fvModels entry {idx} skipped: name '
                    f'"{entry.get("name") or entry["kind"]}" is already used by an earlier entry.')
                continue
            if not isinstance(entry, dict) or entry.get('kind') not in SPECS:
                GenerationReport.current().warn(
                    f'Additional fvModels entry skipped (unknown kind): {entry!r}')
                continue
            if entry.get('enabled') is False:
                continue
            from foamflow.base.fv_models.v13_registry import MODULE_KINDS
            need = MODULE_KINDS.get(entry['kind'])
            mods = _mrmpRegionModules(self._rname) if need else None  # MRMP: this region's module
            if need and mods is not None and need not in mods:
                _mrmpWarnSkipped(
                    entry, need, f'Additional fvModels {entry.get("name") or entry["kind"]} skipped: '
                    f'{entry["kind"]} needs the {need} solver module.')
                continue
            region = entry.get('region')
            if region not in (None, '') and region != self._rname:
                continue
            for problem in validate_entry(entry):
                GenerationReport.current().warn(
                    f'Additional fvModels {entry.get("name") or entry["kind"]}: {problem}')
            params = {k: v for k, v in entry.items() if k not in EDITOR_KEYS}
            models.append(V13RegistryFvModel(
                kind=entry['kind'], entry_name=entry.get('name') or entry['kind'],
                params=params))

    @staticmethod
    def _parse_yaml_mapping(text):
        """A YAML mapping typed into a text field; {} when blank or not a mapping."""
        if not text or not str(text).strip():
            return {}
        import yaml
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def _parse_json(text, default):
        """Parse a JSON-encoded rotorDisk table; fall back to the default on any
        error so a malformed/empty field never breaks generation."""
        import json
        if not text:
            return default
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _parse_vector_list(text):
        """Parse whitespace/paren-grouped vectors into a list of [x, y, z] floats,
        e.g. '(0 0.75 0.5) (0 0.25 0.5)'."""
        if not text:
            return []
        nums = [float(n) for n in text.replace('(', ' ').replace(')', ' ').split()]
        return [nums[i:i + 3] for i in range(0, len(nums) - len(nums) % 3, 3)]


def radiationHasAThermo(db, rname=''):
    """Whether v13's fv::radiation can be constructed in this region.

    OpenFOAM v13 `src/radiationModels/fvModels/radiation/radiation.C:64`
    builds the model from `mesh.lookupObject<basicThermo>("physicalProperties")`
    -- ONE thermo registered under that name. The single-phase thermo
    modules (fluid, multicomponentFluid, solid) register it; every
    multiphase module does not: compressibleVoF and multiphaseEuler register
    one thermo per phase (`physicalProperties.<phase>`), incompressibleVoF and
    driftFlux none. So on a multiphase fluid region foamRun aborts at
    solver construction ("request for basicThermo physicalProperties ...
    failed", wave-2 A4, test_46_damBreak), and no v13 VoF, drift-flux or
    Euler tutorial uses radiation. Solid regions keep their own thermo.
    """
    if not _region_is_fluid(db, rname):
        return True
    try:
        return RegionDB.isMultiphaseRegion(rname, db) is not True  # bool; a mock is not
    except (LookupError, ValueError):
        return True


# LWB-119: v13 reads a phase-change model's `phases` as a Pair<word>
# (massTransfer.C:67 dict.lookup<Pair<word>>("phases")), so the Phases field
# typed as `steam water` wrote an unbracketed entry and the solver stopped
# reading constant/fvModels. Two words are written as the pair `(a b)`;
# anything else is refused before a fatal file is written. Appended so no
# register-cited line moves.
def _phasePair(text) -> str:
    words = str(text or '').replace('(', ' ').replace(')', ' ').split()
    if len(words) != 2:
        raise ValueError(f'Phase change "Phases" must name two phases, e.g. (steam water); got {text!r}')
    return f'({words[0]} {words[1]})'


def _phaseTurbulenceEntries(pts, phase_names, stationary):
    """One phaseTurbulenceStabilisation<Phase> entry per selected moving phase.

    v13 phaseTurbulenceStabilisation reads one `phase` per entry; hydrofoil
    carries it for gas only, wallBoiling / aeratedStirredTankMRF for gas and
    liquid (GG-585..588). `pts['phases']` is the stored selection; empty means
    nothing was stored and every moving phase is written, as before. A
    stationary (fixed-bed) phase has no momentum-transport model registered;
    stabilising its turbulence aborts the solver, so it is always skipped."""
    from foamflow.base.fv_models.fv_model import PhaseTurbulenceStabilisation
    chosen = set((pts.get('phases') or '').split())
    stray = sorted(chosen - set(phase_names))
    if stray:  # FA-A02-11: a name that is not a phase stabilises nothing
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().warn(
            'Phase Turbulence Stabilisation: ' + ', '.join(stray)
            + ' is not a phase of this case and is skipped.')
    return [PhaseTurbulenceStabilisation(
                entry_name=f'phaseTurbulenceStabilisation{p[:1].upper()}{p[1:]}',
                phase=p, alphaInversion=pts['alphaInversion'])
            for p in phase_names
            if p not in stationary and (not chosen or p in chosen)]


def _addScalarSources(writer, data, czname, xpath):
    """FA-RL2-8: user-defined scalar zone sources. scalarTransport.C:227 adds the
    mesh-level fvModels::New(mesh_) to its equation, so they live here, not in
    the function object."""
    from foamflow.openfoam.system import fv_options
    for scalarID, fieldName in writer._db.getUserDefinedScalarsInRegion(writer._rname):
        sx = f'{xpath}/userDefinedScalars/scalarSource[scalarID="{scalarID}"]'
        if writer._db.getAttribute(sx, 'disabled') == 'false':
            data[f'scalarSource_{czname}_{fieldName}'] = fv_options.generateSourceTermField(czname, sx, fieldName)


def _structuredWallBoiling(wb):
    """GAP-V05-10/12..22: WallBoiling from the structured group's stored leaves.

    wallBoiling.C:242-293 / phaseSurfaceBoiling.C:59-94: saturationTemperature,
    the four sub-model dicts, and the optional tolerance,
    useLiquidTemperatureWallFunction, Prt, bubbleWaitingTimeRatio. A blank
    coefficient is not written, so the v13 default applies. Sub-model keywords:
    Lavieville.C:78, cosine.C:86-87, linear.C:79-80; LemmertChawla.C:76-78,
    KocamustafaogullariIshiiNucleationSite.C:99; TolubinskiKostanchuk.C:82-84,
    KocamustafaogullariIshiiDepartureDiameter.C:90;
    KocamustafaogullariIshiiDepartureFrequency.C:87, Cole (none)."""
    from foamflow.base.fv_models.fv_model import WallBoiling
    from foamflow.base.saturation_models import saturation_temperature_dict

    def val(key):
        return str(wb.get(key) or '').strip()

    def sub(type_key, keys_by_type):
        kind = val(type_key)
        block = {'type': kind}
        for key in keys_by_type.get(kind, ()):
            if val(key):
                block[key] = val(key)
        return block

    model = val('model') or 'wallBoiling'
    saturation = saturation_temperature_dict(
        val('saturationTemperature/type') or 'constant',
        value=val('saturationTemperature/value') or '372.76',
        coeffs={k: val('saturationTemperature/' + k)
                for k in ('A', 'B', 'C', 'coefficients', 'values')})
    entry = WallBoiling(
        entry_name=model, model_type=model,
        phases=val('phases') or '(liquid gas)',
        phase=(val('phase') or None) if model == 'phaseSurfaceBoiling' else None,
        energySemiImplicit=val('energySemiImplicit') or 'no',
        saturation=saturation,
        partitioningModel=sub('partitioningModel', {
            'Lavieville': ('alphaCrit',), 'cosine': ('alphaLiquid0', 'alphaLiquid1'),
            'linear': ('alphaLiquid0', 'alphaLiquid1')}),
        nucleationSiteModel=sub('nucleationSiteModel', {
            'LemmertChawla': ('Cn', 'NRef', 'deltaTRef'), 'KocamustafaogullariIshii': ('Cn',)}),
        departureDiameterModel=sub('departureDiameterModel', {
            'TolubinskiKostanchuk': ('dRef', 'dMax', 'dMin'),
            'KocamustafaogullariIshii': ('phi',)}),
        departureFrequencyModel=sub('departureFrequencyModel', {
            'KocamustafaogullariIshii': ('Cf',)}))
    extras = {k: val(k) for k in ('tolerance', 'useLiquidTemperatureWallFunction', 'Prt',
                                  'bubbleWaitingTimeRatio') if val(k)}
    if model != 'wallBoiling':   # RV-X4-1: only wallBoiling.C:285-293 reads them
        extras = {}
    if extras:
        base = entry.to_openfoam_dict

        def to_openfoam_dict():
            data = base()
            data.update(extras)
            return data
        entry.to_openfoam_dict = to_openfoam_dict
    return entry


# GAP-V05-5/7/8/9/11: the feature gate of each structured multiphaseEuler fvModel
# group (all link libmultiphaseEulerFvModels, so all are multiphaseEuler only).
_EULER_FV_MODEL_FEATURES = {
    'reactionDrivenPhaseChange': 'phase_change',
    'homogeneousCondensation': 'phase_change',
    'homogeneousLiquidPhaseSeparation': 'phase_change',
    'KochFriedlanderSintering': 'phase_change',
    'interfaceTurbulenceDamping': 'phase_turbulence_stabilisation',
}


def _structuredEulerFvModel(name, stored):
    """GAP-V05-5/7/8/9/11: one multiphaseEuler fvModel from its structured group.

    reactionDrivenPhaseChange: phases, species, energySemiImplicit
    (reactionDrivenPhaseChange.C:49-52; phaseChange.C:45,101-122; titaniaSynthesis
    constant/fvModels). homogeneousCondensation: phases, specie, energySemiImplicit,
    pSat (homogeneousCondensation.C:46-53; saturationPressureModelNew.C:43-73).
    homogeneousLiquidPhaseSeparation: phases, specie, energySemiImplicit, solubility
    as a Function1 of T (homogeneousLiquidPhaseSeparation.C:52-70).
    KochFriedlanderSintering: populationBalance, Cs, n, m, Ta, dpMin (optional, 0)
    (KochFriedlanderSintering.C:54-65,87-91). interfaceTurbulenceDamping: phase,
    delta, C2 (1.92), betaStar (0.09), beta (0.072) (interfaceTurbulenceDamping.C:188-200).
    A blank optional coefficient is not written, so the v13 default applies."""
    from foamflow.base.fv_models.fv_model import RawFvModel

    def val(key):
        return str(stored.get(key) or '').strip()

    def word_list(text):
        return text if text.startswith('(') else '(' + text + ')'

    body = {'type': name, 'libs': '("libmultiphaseEulerFvModels.so")'}
    if name == 'KochFriedlanderSintering':
        keys = ('populationBalance', 'Cs', 'n', 'm', 'Ta', 'dpMin')
    elif name == 'interfaceTurbulenceDamping':
        keys = ('phase', 'delta', 'C2', 'betaStar', 'beta')
    else:
        keys = ()
        body['phases'] = _phasePair(val('phases'))
        if name == 'reactionDrivenPhaseChange':
            body['species'] = word_list(val('species'))
        else:
            body['specie'] = val('specie')
        body['energySemiImplicit'] = val('energySemiImplicit') or 'no'
    for key in keys:
        if val(key):
            body[key] = val(key)
    if name == 'homogeneousCondensation':
        from foamflow.base.saturation_models import saturation_pressure_entry
        kind = val('pSatType') or 'ArdenBuck'
        if kind == 'constant':
            body['pSat'] = saturation_pressure_entry({'type': 'constant', 'value': val('pSatValue')})
        elif kind == 'Antoine':
            body['pSat'] = saturation_pressure_entry(
                {'type': 'Antoine', 'A': val('A'), 'B': val('B'), 'C': val('C')})
        else:
            body['pSat'] = kind
    if name == 'homogeneousLiquidPhaseSeparation':
        if (val('solubilityType') or 'constant') == 'table':
            from foamflow.base.saturation_models import function1_temperature_dict
            body['solubility'] = function1_temperature_dict(val('solubilityValues'))['function']
        else:
            body['solubility'] = val('solubilityValue')
    return RawFvModel(entry_name=name, body=body)


def _heat_transfer_model(ht):
    """GAP-V04-7: the v13 heatTransfer fvModel (src/fvModels/interRegion/heatTransfer/
    heatTransfer.C:53-68): cellZone, semiImplicit, Ta required; phase and T optional;
    Av wins over AoV (heatTransferAv.C:50-56); the heatTransferCoefficientModel keys
    are read from the model dict itself (heatTransferCoefficientModel.C:95,
    optionalSubDict), the same keys as interRegionHeatTransfer."""
    from foamflow.base.fv_models.fv_model import InterRegionHeatTransfer, V13RegistryFvModel
    def given(key):
        return str(ht.get(key) or '').strip()
    params = {'cellZone': given('cellZone') or 'all',
              'semiImplicit': 'true' if given('semiImplicit').lower() in ('true', 'yes', 'on', '1')
              else 'false'}
    params.update({'Ta': given('Ta')} if given('Ta') else {})  # DF-01: no invented 300 K (heatTransfer.C:61)
    if given('Av'):
        params['Av'] = given('Av')
    elif given('AoV'):
        params['AoV'] = given('AoV')
    model = given('heatTransferCoefficientModel') or 'constant'
    params['heatTransferCoefficientModel'] = model
    params.update(InterRegionHeatTransfer(
        htcModel=model, htc=given('htc'), htcFunc=given('htcFunc'), U=given('htcU'),
        a=given('htcA'), b=given('htcB'), c=given('htcC'), L=given('htcL'),
        Pr=given('htcPr')).htc_coeffs())
    if given('phase'):
        params['phase'] = given('phase')
    if given('TName'):
        params['T'] = given('TName')
    return V13RegistryFvModel(kind='heatTransfer', entry_name='heatTransfer', params=params)


def _acceleration_model(acceleration, czname):
    """GAP-V04-1: the v13 acceleration fvModel (src/fvModels/general/acceleration/
    acceleration.C:52-66) on one cell zone: cellZone, U (default U, written only
    when set) and velocity, a Function1<vector> [m/s] -- a constant vector, or
    `scale` with value and a ramp (acceleration.H:36-48)."""
    from foamflow.base.fv_models.fv_model import V13RegistryFvModel
    velocity = (str(acceleration.get('velocity') or '0 0 0').split() + ['0', '0', '0'])[:3]
    params = {'cellZone': 'all' if czname == 'All' else czname}
    if str(acceleration.get('UName') or '').strip():
        params['U'] = acceleration['UName'].strip()
    ramp = acceleration.get('rampType') or 'constant'
    if ramp == 'constant':
        params['velocity'] = velocity
    else:
        params['velocity'] = 'scale'
        params['value'] = velocity
        params['scale'] = {'type': ramp, 'start': acceleration.get('rampStart') or '0',
                           'duration': acceleration.get('rampDuration') or '0'}
    name = 'acceleration' if czname == 'All' else f'acceleration_{czname}'
    return V13RegistryFvModel(kind='acceleration', entry_name=name, params=params)


# FF-0790 (appended so no cited line moves, FF-H712): coefficientPhaseChange writes the Species
# field as `species (<names>)` (v13 phaseChange.C:95-118 readSpecies); blank writes nothing.
_constant_fv_models_before_ff0790 = FvModelsConstant._constant_fv_models


def _constant_fv_models_ff0790(self):
    models = _constant_fv_models_before_ff0790(self)
    species = None
    for model in models:
        if getattr(model, 'kind', None) == 'coefficientPhaseChange':
            if species is None:
                from foamflow.openfoam.constant.phase_properties_euler import coefficientSpecies
                species = coefficientSpecies(
                    (ModelsDB.getConstantFvModels(self._db).get('phaseChange') or {}).get('species', ''))
            if species:
                model.params['species'] = '(' + ' '.join(species) + ')'
    return models


_constant_fv_models_ff0790.__wrapped__ = _constant_fv_models_before_ff0790   # source readers see the body
FvModelsConstant._constant_fv_models = _constant_fv_models_ff0790


# ---- MRMP / FF-0841: per-region solver modules ---------------------------------------------------------
# A multi-region case runs the module regionSolvers names for each region (region_solver_rule.
# region_solver_module), not a fixed fluid/solid/film set, and a module-bound fvModel (MODULE_KINDS: VoFClouds,
# VoFFilmTransfer, the multiphaseEuler ones) can be constructed only in a region that module solves.
from foamflow.openfoam.v13 import region_module as _mrmp  # noqa: E402


def _mrmpCaseRegionModules():
    from foamflow.coredb.coredb import CoreDB
    from foamflow.coredb.region_solver_rule import region_solver_module
    db = CoreDB()
    return tuple(dict.fromkeys(m for m in (region_solver_module(r, db) for r in db.getRegions()) if m))


def _mrmpRegionModules(rname):
    """The modules this region's fvModels file is read by: in a multi-region case the region's own module,
    else the case module (case_solver_modules)."""
    if RegionDB.isMultiRegion():
        from foamflow.coredb.region_solver_rule import region_solver_module
        module = region_solver_module(rname)
        return (module,) if module else None
    return case_solver_modules()


def _mrmpWarnSkipped(entry, need, message):
    """An entry bound to a region-less module is skipped quietly in the regions another module solves when
    some region of the case runs ``need`` (it is written there); otherwise the skip is reported."""
    from foamflow.openfoam.generation_report import GenerationReport
    if RegionDB.isMultiRegion() and entry.get('region') in (None, '') and need in (_mrmpCaseRegionModules() or ()):
        return
    GenerationReport.current().warn(message)


# ---- FF-0769 (restored 12-04, amendment 6): g for hydrostaticDisplacement ----------------------------------------
# A region that runs solidDisplacement with a hydrostatic boundary gets one buoyancyForce entry. It exists only to
# register g: buoyancyForce.C:76-86 reads constant/<region>/g (MUST_READ) on the region's mesh, which registers the
# object hydrostaticDisplacementFvPatchVectorField.C:89-90 looks up; addSupFields() is U only and solidDisplacement
# solves D, so it adds no source term (v13 prints "Model registerG defined for field U but never used"). Probed 12-04
# with foamRun (plateHole) and foamMultiRun beside a fluid: rc 0. Appended so no register-cited line moves.
HYDROSTATIC_G_ENTRY, HYDROSTATIC_G_TYPE = 'registerG', 'buoyancyForce'  # v13 fvModel type name only (no p/p_rgh choice)
HYDROSTATIC_G_NOTICE = ('Region "{region}": constant/{where}fvModels has a buoyancyForce entry "registerG" only so '
                        'that g is registered for the hydrostaticDisplacement boundary {names}; solidDisplacement '
                        'solves D, so the entry adds no source term (OpenFOAM reports it as never used).')


def hydrostatic_g_region(db, rname) -> bool:
    """True when region ``rname`` runs solidDisplacement and one of its boundaries is hydrostatic."""
    from foamflow.coredb.structural_db import StructuralDB
    from foamflow.openfoam.solver import is_structural_solid
    try:
        return bool(is_structural_solid(rname or None) and StructuralDB.hydrostaticBoundaries(rname, db))
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


_buildWithoutHydrostaticG = FvModelsConstant.build


def _buildWithHydrostaticG(self):
    if self._data is not None:
        return self
    _buildWithoutHydrostaticG(self)
    if not hydrostatic_g_region(self._db, self._rname):
        return self
    from foamflow.coredb.structural_db import StructuralDB
    data = dict(self._data or {})
    data[HYDROSTATIC_G_ENTRY] = {'type': HYDROSTATIC_G_TYPE}
    self._data = data
    names = ', '.join(f'"{n}"' for _, n in StructuralDB.hydrostaticBoundaries(self._rname, self._db))
    from foamflow.openfoam.boundary_conditions import boundary_condition as _bc
    _bc.raiseFieldNotice(HYDROSTATIC_G_NOTICE.format(region=self._rname, names=names,
                                                     where=f'{self._rname}/' if self._rname else ''))
    return self


_buildWithHydrostaticG.__wrapped__ = _buildWithoutHydrostaticG
FvModelsConstant.build = _buildWithHydrostaticG


# AB1.FXQ: hydrostatic_g_region answers from the db it is given. The writer's own db (a CoreDBReader in a run, a
# fake in a unit test) holds the boundaries; only a region with a hydrostatic boundary asks which module runs it,
# and a multi-region case asks region_solver_module with that db. Before, every fvModels build asked
# solver.is_structural_solid first, which opens the live CoreDB (coredb.py:158 assert in a unit test, and a
# second CoreDB read in a run). Only the single-region case still asks the case command (findSolver). Appended so
# no register-cited line moves; the writer and the solidDisplacement adapter look the name up at call time.
_hydrostaticGRegionLiveFirst = hydrostatic_g_region


def hydrostatic_g_region(db, rname) -> bool:  # noqa: F811 - AB1.FXQ: the db decides first
    """True when region ``rname`` runs solidDisplacement and one of its boundaries is hydrostatic."""
    from foamflow.coredb.structural_db import StructuralDB
    try:
        if not StructuralDB.hydrostaticBoundaries(rname, db):
            return False
        if rname and len(db.getRegions()) > 1:
            from foamflow.coredb.region_solver_rule import is_structural_region
            return is_structural_region(rname, db)
        from foamflow.openfoam.solver import is_structural_solid
        return bool(is_structural_solid(None))
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


hydrostatic_g_region.__wrapped__ = _hydrostaticGRegionLiveFirst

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
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.system.writers.base import DictWriter
from foamflow.openfoam.system.writers.fv_options_writers import V13FvOptionsWriter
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
    VolumeBlockage,
    VolumeSource,
    ZeroDimensionalFixedPressure,
)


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
        names = set()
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
            gravity_on = True
            try:
                from foamflow.openfoam.v13.adapters.base import gravity_enabled
                gravity_on = gravity_enabled()
            except (LookupError, ImportError, ValueError, TypeError):
                pass  # under-specified/mocked DB — default to emitting the force
            if gravity_on:
                data['buoyancyForce'] = {'type': 'buoyancyForce'}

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
            if DPMModelManager.particleType() not in (DPMParticleType.NONE,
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
                _v13 = [c for c in _clouds
                        if getattr(c, 'framework', '') == 'v13Lagrangian'
                        and c.coupling_mode == 'twoWayFvModel']
                for _c in _v13:
                    data[_c.name] = {
                        'type': _c.cloud_type,
                        'libs': ['"libLagrangianCloud.so"'],
                    }
                _clouds = [c for c in _clouds
                           if getattr(c, 'framework', '') != 'v13Lagrangian']
                if not _clouds:
                    pass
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

        # Radiation source term — paired with constant/<region>/radiationProperties.
        # Emitted after clouds (see ORDER note above).
        if ModelsDB.isRadiationModelOn():
            data['radiation'] = {
                'type': 'radiation',
                'libs': ['"libradiationModels.so"'],
            }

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
                    value = self._db.getValue(xpath + '/constant')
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
            self._add_source_terms(data, czname, xpath + '/sourceTerms')

        for model in self._constant_fv_models():
            if model.enabled:
                data[model.entry_name] = model.to_openfoam_dict()

        # Expert raw fvModels — a verbatim OpenFOAM dictionary fragment APPENDED
        # at write time (never round-tripped through PyFoam: its re-serialization
        # corrupts vector lists, e.g. containsPoints `points ((x y z))` came out
        # as a length-prefixed list the solver rejects). Covers models without a
        # first-class dialog yet (zeroDimensionalFixedPressure, massSource, Euler
        # phase change/interfaceComposition, verticalDamping...).
        try:
            self._raw_append = (ModelsDB.getConstantFvModels(self._db).get('expertRaw') or '').strip()
        except (LookupError, AttributeError, ValueError, TypeError):
            self._raw_append = ''

        # Only materialise the file when there is at least one entry.
        if data or self._raw_append:
            self._data = data

        return self

    def write(self):
        super().write()
        raw = getattr(self, '_raw_append', '')
        if raw and self._data is not None:
            path = self.fullPath()
            if path.exists():
                with open(path, 'a') as f:
                    f.write('\n' + raw + '\n')
            else:
                # raw-only fvModels (no generated entries): base write skipped
                # the empty dict, so emit header + raw ourselves.
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, 'w') as f:
                    f.write('FoamFile\n{\n    format      ascii;\n    class       dictionary;\n'
                            '    location    "constant";\n    object      fvModels;\n}\n\n' + raw + '\n')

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
            self._db, feature, enabled, model_name=model_name)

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
                'coordinateSystem': {
                    'type': 'cartesian',
                    'origin': self._getVectorOrDefault(xpath + '/darcyForchheimer/origin', [0, 0, 0]),
                    'coordinateRotation': {
                        'type': 'axesRotation',
                        'e1': self._db.getVector(xpath + '/darcyForchheimer/direction1Vector'),
                        'e2': self._db.getVector(xpath + '/darcyForchheimer/direction2Vector'),
                    }
                }
            })
        elif model == 'fixedCoeff':
            fixed = {
                'alpha': self._db.getVector(xpath + '/fixedCoeff/alpha'),
                'beta': self._db.getVector(xpath + '/fixedCoeff/beta'),
                'rhoRef': self._db.getValue(xpath + '/fixedCoeff/rhoRef'),
                'coordinateSystem': {
                    'type': 'cartesian',
                    'origin': self._getVectorOrDefault(xpath + '/fixedCoeff/origin', [0, 0, 0]),
                    'coordinateRotation': {
                        'type': 'axesRotation',
                        'e1': self._db.getVector(xpath + '/fixedCoeff/direction1Vector'),
                        'e2': self._db.getVector(xpath + '/fixedCoeff/direction2Vector'),
                    }
                }
            }
            coeffs.update({
                'type': 'fixedCoeff',
                'fixedCoeffCoeffs': fixed,
            })
        else:
            return

        # Optional authored entry name (v13 filter tutorial names it 'filter1');
        # default keeps the historical porosity_<zone> convention.
        try:
            entry = self._db.getValue(xpath + '/entryName').strip()
        except (LookupError, ValueError, TypeError, AttributeError):
            entry = ''
        data[entry or f'porosity_{czname}'] = {
            'type': 'porosityForce',
            'porosityForceCoeffs': coeffs,
        }

    def _add_actuation_disk(self, data, czname, xpath):
        # NOTE: no monitorMethod key — it is absent from the v13 turbineSiting
        # tutorial's actuationDisk and is not required by the v13 fvModel.
        data[f'actuationDisk_{czname}'] = {
            'type': 'actuationDisk',
            'cellZone': self._cell_zone_value(czname),
            'diskDir': self._db.getVector(xpath + '/diskDirection'),
            'Cp': self._db.getValue(xpath + '/powerCoefficient'),
            'Ct': self._db.getValue(xpath + '/thrustCoefficient'),
            'diskArea': self._db.getValue(xpath + '/diskArea'),
            'upstreamPoint': self._db.getVector(xpath + '/upstreamPoint'),
        }

    def _add_source_terms(self, data, czname, xpath):
        if ModelsDB.isMultiphaseModelOn() or ModelsDB.isSpeciesModelOn():
            materials: [str] = self._db.getList(xpath + '/materials/materialSource/material')
            for mid in materials:
                name = MaterialDB.getOpenfoamName(mid)
                if ModelsDB.isMultiphaseModelOn():
                    name = 'alpha.' + name

                if self._add_source_field(data, czname, xpath + f'/materials/materialSource[material="{mid}"]', name):
                    sourceFieldName = self._source_field_name(czname, name)
                    data[sourceFieldName]['sources']['rho'] = data[sourceFieldName]['sources'][name]
        else:
            self._add_source_field(data, czname, xpath + '/mass', 'rho')

        if _region_is_fluid(self._db, self._rname):
            self._add_source_field(data, czname, xpath + '/energy', 'h')
            self._add_momentum_source(data, czname, xpath + '/momentum')

        modelsType = self._ras_model()
        if modelsType == TurbulenceModel.SPALART_ALLMARAS:
            self._add_source_field(data, czname, xpath + '/modifiedTurbulentViscosity', 'nuTilda')
        elif modelsType == TurbulenceModel.K_EPSILON:
            self._add_source_field(data, czname, xpath + '/turbulentKineticEnergy', 'k')
            self._add_source_field(data, czname, xpath + '/turbulentDissipationRate', 'epsilon')
        elif modelsType == TurbulenceModel.K_OMEGA or modelsType == TurbulenceModel.TRANSITION_SST:
            self._add_source_field(data, czname, xpath + '/turbulentKineticEnergy', 'k')
            self._add_source_field(data, czname, xpath + '/specificDissipationRate', 'omega')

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
                coeff_style = 'flatSelected' if ModelsDB.isCompressibleVoF(self._db) else 'allModelCoeffs'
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
            if ModelsDB.isEulerEulerModel(self._db):
                models.append(MultiphaseEulerCavitation(
                    phases=cavitation.get('phases', f"({cavitation['liquid']})"),
                    model=cavitation['model'],
                    pSat=cavitation['pSat'],
                    kunz=cavitation['kunz']))
            elif ModelsDB.isCompressibleVoF(self._db):
                models.append(CompressibleVoFCavitation(**cavitation_kwargs))
            else:
                models.append(VoFCavitation(**cavitation_kwargs))

        damping = settings['vofTurbulenceDamping']
        if self._feature_enabled(
                'vof_turbulence_damping', damping['enabled'],
                'vofTurbulenceDamping'):
            models.append(VoFTurbulenceDamping(delta=damping['delta']))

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
            from foamflow.base.fv_models.fv_model import PhaseTurbulenceStabilisation
            primary = RegionDB.getMaterial(self._rname)
            stationary = self._stationary_phase_names()
            for mid in [primary] + list(RegionDB.getSecondaryMaterials(self._rname)):
                pname = MaterialDB.getOpenfoamName(mid)
                # A stationary (fixed-bed) phase has no momentum-transport model
                # registered; stabilising its turbulence aborts the solver.
                if pname in stationary:
                    continue
                models.append(PhaseTurbulenceStabilisation(
                    entry_name=f'phaseTurbulenceStabilisation{pname[:1].upper()}{pname[1:]}',
                    phase=pname, alphaInversion=pts['alphaInversion']))

        phase_change = settings['phaseChange']
        if self._feature_enabled(
                'phase_change', phase_change['enabled'], 'phaseChange'):
            if phase_change.get('mechanism') == 'massDiffusionLimitedPhaseChange':
                import yaml
                from foamflow.base.fv_models.fv_model import MassDiffusionLimitedPhaseChange
                raw = (phase_change.get('interfaceComposition') or '').strip()
                comps = yaml.safe_load(raw) if raw else []
                models.append(MassDiffusionLimitedPhaseChange(
                    phases=phase_change['phases'],
                    energySemiImplicit=phase_change['energySemiImplicit'],
                    interface_compositions=comps if isinstance(comps, list) else [],
                    diffusiveBlending=phase_change['diffusiveBlending'],
                    diffusiveCorrelation=phase_change['diffusiveCorrelation'],
                    diffusiveLe=phase_change['diffusiveLe']))
            else:
                from foamflow.base.fv_models.fv_model import PhaseChange
                models.append(PhaseChange(
                    phases=phase_change['phases'],
                    energySemiImplicit=phase_change['energySemiImplicit'],
                    pressureImplicit=phase_change['pressureImplicit'],
                    saturationType=phase_change['saturationType'],
                    saturationValue=phase_change['saturationValue']))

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
                        departureFrequencyModel=entry.get('departureFrequencyModel')))
                elif kind == 'raw' and isinstance(entry.get('body'), dict):
                    # A structured verbatim block (bedHeat semiImplicitSource) kept as
                    # a typed dict — emitted as-is under its name.
                    models.append(RawFvModel(entry_name=name, body=entry['body']))

        zero_d = settings.get('zeroDimensionalFixedPressure', {})
        if self._feature_enabled(
                'zero_d_reactor', zero_d.get('enabled'),
                'zeroDimensionalFixedPressure'):
            models.append(ZeroDimensionalFixedPressure())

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
                    xiCorrCylinderFraction=ignition.get('xiCorrCylinderFraction', '0.25'))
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

        for czid, _czname in self._db.getCellZones(self._rname):
            zone_settings = CellZoneDB.getConstantFvModels(czid, self._db)
            for blockage in zone_settings['volumeBlockages']:
                models.append(VolumeBlockage(
                    entry_name=blockage['entryName'],
                    volumePhase=blockage['volumePhase']))

            equilibrium = zone_settings['solidThermalEquilibrium']
            if equilibrium['enabled']:
                models.append(SolidThermalEquilibrium(solidPhase=equilibrium['solidPhase']))

            volume_source = zone_settings['volumeSource']
            if volume_source['enabled']:
                models.append(VolumeSource(
                    cellZone=volume_source['cellZone'],
                    volumetricFlowRate=volume_source['volumetricFlowRate']))

            mass_source = zone_settings['massSource']
            if mass_source['enabled']:
                # phase is a multiphase-only key (multiphaseEuler / multicomponent);
                # for single-phase the v13 massSource omits it.
                phase = mass_source['phase'] if ModelsDB.isMultiphaseModelOn() else ''
                entry_name = 'massSource' if _czname == 'All' else f'massSource_{_czname}'
                models.append(MassSource(
                    entry_name=entry_name,
                    cellZone=self._cell_zone_selection(mass_source, _czname),
                    phase=phase,
                    massFlowRate=self._mass_flow_rate(mass_source['massFlowRate'])))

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
                'isotropic_damping', iso['enabled'], 'isotropicDamping'):
            models.append(IsotropicDamping(
                origin=iso['origin'], direction=iso['direction'],
                scaleStart=iso['scaleStart'], scaleDuration=iso['scaleDuration'],
                lambdaValue=iso['lambdaValue'], value=iso['value']))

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
                lambdaSpecification=wave['lambdaSpecification']))

        irht = settings['interRegionHeatTransfer']
        if self._feature_enabled(
                'inter_region_heat_transfer', irht['enabled'],
                'interRegionHeatTransfer'):
            models.append(InterRegionHeatTransfer(
                nbrRegion=irht['nbrRegion'], master=irht['master'],
                interpolationMethod=irht['interpolationMethod'], semiImplicit=irht['semiImplicit']))

        irpf = settings['interRegionPorosityForce']
        if self._feature_enabled(
                'inter_region_porosity_force', irpf['enabled'],
                'interRegionPorosityForce'):
            models.append(InterRegionPorosityForce(
                nbrRegion=irpf['nbrRegion'], interpolationMethod=irpf['interpolationMethod'],
                d=irpf['d'], f=irpf['f'], origin=irpf['origin'], e1=irpf['e1'], e2=irpf['e2']))

        rotor = settings['rotorDisk']
        if self._feature_enabled('rotor_disk', rotor['enabled'], 'rotorDisk'):
            blade = self._parse_json(rotor['blade'], default=[])
            profiles = self._parse_json(rotor['profiles'], default={})
            models.append(RotorDisk(
                cellZone=rotor['cellZone'], nBlades=rotor['nBlades'], tipEffect=rotor['tipEffect'],
                inletFlowType=rotor['inletFlowType'], inletVelocity=rotor['inletVelocity'],
                origin=rotor['origin'], axis=rotor['axis'], refDirection=rotor['refDirection'],
                omega=rotor['omega'], trimModel=rotor['trimModel'],
                theta0=rotor['theta0'], theta1c=rotor['theta1c'], theta1s=rotor['theta1s'],
                beta0=rotor['beta0'], beta1c=rotor['beta1c'], beta2s=rotor['beta2s'],
                rhoRef=rotor['rhoRef'], rhoInf=rotor['rhoInf'],
                blade={'data': blade} if blade else {},
                profiles=profiles))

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

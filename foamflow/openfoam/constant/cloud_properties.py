#!/usr/bin/env python
# -*- coding:, # utf-8 -*-
import csv
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

from foamflow.base.material.material import MaterialType, Phase
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile, DataClass

from foamflow.base.boundary.boundary import PatchInteractionType
from foamflow.base.model.DPM_model import DPMModelManager, KinematicModel, FlowRate, DiameterDistribution, Injection
from foamflow.base.model.DPM_model import ConeInjection, PointInjection, SurfaceInjection
from foamflow.base.model.model import DPMEvaporationModel, DPMTrackingScheme, DPMParticleType, DPMTurbulentDispersion, DPMFlowRateSpec
from foamflow.base.model.model import DPMDragForce, DPMLiftForce, DPMInjectionType, DPMDiameterDistribution
from foamflow.base.model.model import DPMParticleVelocityType, DPMParticleSpeed
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from foamflow.openfoam.dictionary_helper import DictionaryHelper
from foamflow.openfoam.file_system import FileSystem
from foamflow.services.boundary.boundary_service import BoundaryService


def _getGasName(liquidMid: str, rname: str):
    db = CoreDBReader()

    mid = RegionDB.getMaterial(rname)
    if MaterialDB.getType(mid) != MaterialType.MIXTURE:  # Requirement for SLG Thermo
        return ''

    # Build species table to find a specie corresponding to liquids in the droplet
    species: dict[str, str] = {}  # {<chemicalFormula>: <specieName>}
    for specie, name in MaterialDB.getSpecies(mid).items():
        chemicalFormula = MaterialDB.getChemicalFormula(specie)
        species[chemicalFormula] = name

    chemicalFormula = MaterialDB.getChemicalFormula(liquidMid)

    if chemicalFormula in species:  # It should be in the fluid mixture
        return species[chemicalFormula]  # use the name of corresponding specie in the fluid
    else:
        return ''


class CloudProperties(DictionaryFile):
    def __init__(self, rname: str, cloud=None):
        # A carrier-solver case with more than one Lagrangian cloud writes one
        # constant/<cloudName>Properties per cloud (registered via the fvModels
        # `clouds (name1 name2 ...)` list). A single cloud keeps the legacy
        # constant/cloudProperties filename so existing single-cloud/dense cases
        # are byte-for-byte unchanged.
        object_name = f'{cloud.name}Properties' if cloud is not None else 'cloudProperties'
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), object_name)

        self._rname = rname
        self._cloud = cloud

        self._helper = DictionaryHelper()
        self._db = CoreDBReader()

    def _cloudRadiationEnabled(self) -> bool:
        """Whether this cloud supplies coefficients to a radiation model.

        OpenFOAM's ThermoCloud initializes ``Ep``, ``ap`` and ``sigmap`` to
        zero and only accumulates them when ``subModels/radiation`` is on.
        Merely selecting the ``cloud`` absorption/scatter adapter therefore
        constructs and runs while silently contributing no radiation.  Keep
        the cloud-side switch derived from the same model selections as
        radiationProperties so the two dictionaries cannot disagree.
        """
        try:
            # Model selections are edited in the active CoreDB.  CoreDBReader
            # is suitable for immutable material/region lookups below, but it
            # can lag the live model document during GUI save.
            if not ModelsDB.isRadiationModelOn():
                return False
            absorption = ModelsDB.getAbsorptionParams().get(
                'model', 'none')
            if absorption == 'cloud':
                return True
            if absorption == 'binary':
                xpath = ModelsDB.RADIATION_MODELS_XPATH + '/absorptionEmission/binary'
                def _binary_model(name, default):
                    try:
                        return self._db.getValue(xpath + '/' + name) or default
                    except (LookupError, ValueError, TypeError):
                        return default
                model1 = _binary_model('model1', 'constant')
                model2 = _binary_model('model2', 'cloud')
                if 'cloud' in (model1, model2):
                    return True
            return ModelsDB.getScatterModel().get('model') == 'cloud'
        except (LookupError, ValueError, TypeError, AttributeError):
            return False

    def build(self):
        if self._data is not None:
            return self

        properties = DPMModelManager.properties()

        # The cloud this file describes: the one passed in (multi-cloud), else the
        # first (single-cloud/legacy). All per-cloud reads below go through it.
        cloud = self._cloud
        if cloud is None and properties.clouds:
            cloud = properties.clouds[0]

        integrationScheme = {
            DPMTrackingScheme.IMPLICIT: 'Euler',
            DPMTrackingScheme.ANALYTIC: 'analytical'
        }.get(properties.numericalConditions.trackingScheme)

        particleType = properties.particleType
        if particleType == DPMParticleType.INERT:
            mid = properties.inert.inertParticle
        elif self._cloud is not None and getattr(cloud, 'material_ref', None) and cloud.material_ref != '0':
            # Per-cloud particle base material (rho0/Cp0). Falls back to the
            # aggregated droplet composition for the legacy single-cloud path.
            mid = cloud.material_ref
        else:
            mid = properties.droplet.composition[0].mid

        # Determine cloud type for the type keyword in cloudProperties
        if properties.denseCollisionModel == 'mppic' and particleType == DPMParticleType.DENSE:
            cloudType = 'MPPICCloud'
        elif properties.denseCollisionModel == 'dem' and particleType == DPMParticleType.DENSE:
            cloudType = 'collidingCloud'
        elif cloud is not None:
            ptype_to_ctype = {
                # 'reactingMulticomponentCloud' is NOT a valid OF13 parcelCloud;
                # the multiphase (gas/liquid/solid) reacting parcel — coal with
                # devolatilisation + surface reaction — is reactingMultiphaseCloud.
                'reactingMulticomponentParcel': 'reactingMultiphaseCloud',
                'reactingParcel': 'reactingCloud',
                # OF13 parcelCloud table names (verified against the v13
                # tutorials): thermoCloud / sprayCloud — 'thermodynamicCloud'
                # does not exist and fatals at cloud construction.
                'thermodynamicParcel': 'thermoCloud',
                'sprayParcel': 'sprayCloud',
                # v13's plain kinematic cloud is registered as just 'cloud' —
                # 'kinematicCloud' does not exist and fatals with
                # "Unknown parcelCloud kinematicCloud". The full v13 table is
                # cloud / collidingCloud / MPPICCloud / thermoCloud /
                # sprayCloud / reactingCloud / reactingMultiphaseCloud.
                'kinematicParcel': 'cloud'
            }
            cloudType = ptype_to_ctype.get(cloud.cloud_type, 'cloud')
        else:
            cloudType = 'cloud'
        # Injection constructors need the resolved cloud family (the
        # lookupTable injection type name is family-prefixed).
        self._resolvedCloudType = cloudType
        cloud_radiation = self._cloudRadiationEnabled()

        carrier_phase = (
            cloud.carrier_phase
            if cloud is not None and cloud.carrier_phase
            else 'air'
        )
        source_schemes = {
            'rho':       'explicit 1',
            'U':         'explicit 1',
            'Yi':        'explicit 1',
            'h':         'explicit 1',
            'radiation': 'explicit 1',
        }
        if particleType == DPMParticleType.COMBUSTING:
            # reactingMultiphaseCloud (coal) interpolates mu (not "thermo.mu") and
            # the radiation field G; it does not use the kinematic muc/DUcDt/curlUcDt.
            interpolation_schemes = {
                'rho': 'cell', 'U': 'cellPoint', 'mu': 'cell', 'T': 'cell',
                'Cp': 'cell', 'kappa': 'cell', 'p': 'cell', 'G': 'cell',
            }
        else:
            interpolation_schemes = {
                'rho': 'cell',
                'U': 'cellPoint',
                # A reacting droplet cloud (reactingCloud, e.g. verticalChannel)
                # interpolates the carrier viscosity as plain `mu`; the quoted
                # "thermo.mu"/muc/DUcDt/curlUcDt entries serve kinematic/spray
                # clouds. Without `mu` the solver aborts "keyword mu is undefined
                # in cloudProperties/interpolationSchemes".
                'mu': 'cell',
                '"thermo.mu"':  'cell',
                'T': 'cell',
                'Cp':  'cell',
                'kappa': 'cell',
                'p':  'cell',
                'muc':  'cell',
                'DUcDt': 'cell',
                'curlUcDt': 'cell',
            }
        if cloud_radiation:
            # ThermoCloud::setCellValues samples the incident radiation field
            # when its radiation switch is enabled.
            interpolation_schemes['G'] = 'cell'
        if particleType == DPMParticleType.DENSE:
            # incompressibleDenseParticleFluid::prePredictor() calls
            # clouds.SU(Uc).diag(): the momentum source MUST be semiImplicit —
            # an explicit-only source never allocates the matrix diagonal and
            # the solver aborts "diagPtr_ unallocated" (Goldschmidt/column/
            # injectionChannel).
            # Tutorial-exact (Goldschmidt): dense clouds carry ONLY the
            # momentum source key; extra bare entries (rho/Yi/h/radiation)
            # make the cloud request carrier fields the denseParticleFluid
            # registry does not hold ("request for volVectorField U failed").
            source_schemes = {'U': 'semiImplicit 1'}
            # denseParticleFluid registers ONLY phase-suffixed carrier fields
            # (U.air/rho.air/...): any bare-field interpolation entry makes the
            # cloud request the missing plain field ("request for volVectorField
            # U ... failed", Goldschmidt DEM). Mirror the tutorial exactly —
            # suffixed quartet only.
            interpolation_schemes = {
                f'rho.{carrier_phase}': 'cell',
                f'U.{carrier_phase}': 'cellPoint',
                f'mu.{carrier_phase}': 'cell',
                f'alpha.{carrier_phase}': 'cell',
            }

        constantProperties = {
            'rho0': self._db.getValue(MaterialDB.getXPath(mid) + '/density/constant'),
            'T0': self._helper.pFloatValue(properties.droplet.temperature),
            'Cp0': self._db.getValue(MaterialDB.getXPath(mid) + '/specificHeat/constant'),
        }
        if particleType == DPMParticleType.DENSE:
            constantProperties['youngsModulus'] = self._helper.pFloatValue(properties.dense.youngModulus)
            constantProperties['poissonsRatio'] = self._helper.pFloatValue(properties.dense.poissonsRatio)

        if particleType == DPMParticleType.COMBUSTING:
            # A coal reactingMultiphaseCloud with devolatilisation requires extra
            # parcel constants (radiation emissivity/scatter, devolatilisation
            # temperature/latent heat/enthalpy retention, constant-volume flag).
            # Without TDevol the parcelThermo aborts ("keyword TDevol is
            # undefined"). Defaults match the tutorial coal parcel; each is
            # overridable via the cloud's physicalProperties.
            pp = cloud.physical_properties if cloud is not None else {}
            constantProperties['epsilon0'] = pp.get('epsilon0', 1)
            constantProperties['f0'] = pp.get('f0', 0.5)
            constantProperties['TDevol'] = pp.get('TDevol', 400)
            constantProperties['LDevol'] = pp.get('LDevol', 0)
            constantProperties['hRetentionCoeff'] = pp.get('hRetentionCoeff', 1)
            constantProperties['constantVolume'] = self._helper.boolValue(
                str(pp.get('constantVolume', 'true')).lower() not in ('false', 'no', 'off', '0'))
        elif particleType == DPMParticleType.DROPLET:
            # Evaporating (reacting) parcels read the constant-volume flag at
            # phase-change construction — "keyword constantVolume is undefined"
            # with liquidEvaporationBoil (parcelInBox). All droplet tutorials
            # ship `constantVolume false` (an evaporating droplet shrinks).
            pp = cloud.physical_properties if cloud is not None else {}
            constantProperties['constantVolume'] = self._helper.boolValue(
                str(pp.get('constantVolume', 'false')).lower() not in ('false', 'no', 'off', '0'))

        if cloud_radiation:
            # ThermoParcel reads these demand-driven entries when Ep/ap/sigmap
            # are evaluated.  They were previously present only for combusting
            # parcels, leaving reacting/spray cloud radiation incomplete.
            pp = cloud.physical_properties if cloud is not None else {}
            constantProperties.setdefault('epsilon0', pp.get('epsilon0', 1))
            constantProperties.setdefault('f0', pp.get('f0', 0.5))

        self._data = {
            'type': cloudType,
            'solution': {
                'active': 'true',
                'maxTrackTime': 5.0,
                'coupled': self._helper.boolValue(properties.numericalConditions.interactionWithContinuousPhase),
                'transient': self._helper.boolValue(GeneralDB.isTimeTransient()),
                'cellValueSourceCorrection': self._helper.boolValue(properties.numericalConditions.nodeBasedAveraging),
                'maxCo': self._helper.pFloatValue(properties.numericalConditions.maxParticleCourantNumber),
                'calcFrequency': self._helper.pFloatValue(properties.numericalConditions.DPMIterationInterval),
                'sourceTerms': {
                    'resetOnStartup': 'false',
                    'schemes': source_schemes
                },
                'interpolationSchemes' : interpolation_schemes,
                'integrationSchemes': {
                    'U': integrationScheme,
                    'T': integrationScheme
                }
            },
            'constantProperties': constantProperties,
            'subModels': {
                'particleForces': self._constructParticleForce(properties.kinematicModel, carrier_phase, particleType),
                'injectionModels': self._constructInjections(self._cloudInjections(cloud)),
                'patchInteractionModel': 'localInteraction',
                'heatTransferModel': properties.heatTransfer.specification.value,
                'RanzMarshallCoeffs': {
                    'BirdCorrection': self._helper.boolValue(properties.heatTransfer.ranzMarsahll.birdCorrection),
                },
                'surfaceFilmModel': 'none',
                'stochasticCollisionModel': 'none',
                'localInteractionCoeffs': {
                    'patches': self._constructLocalInteractionCoeff()
                },
                'phaseChangeModel' : 'none',
                'devolatilisationModel': 'none',
                'surfaceReactionModel': 'none',
                'radiation': 'on' if cloud_radiation else 'off',
            },
            'cloudFunctions': self._buildCloudFunctions()
        }

        turbulenceDispersion = (
            DPMTurbulentDispersion.NONE if TurbulenceModelsDB.getModel() != TurbulenceModel.SPALART_ALLMARAS
            else properties.turbulentDispersion)
        self._data['subModels']['dispersionModel'] = turbulenceDispersion.value

        if DPMModelManager.particleType() == DPMParticleType.DROPLET:
            subModels = self._buildReactingSubmodels(properties)
            self._data['subModels'].update(subModels)

        # sprayCloud (aachenBomb): the spray parcel REQUIRES atomisationModel and
        # breakupModel entries — without them the solver fatals "keyword
        # atomisationModel is undefined in cloudProperties/subModels". Values come
        # from the DPM dialog's physical-models selection (cloud.lagrangian_models);
        # defaults match the v13 reference (none + ReitzDiwakar).
        if cloudType == 'sprayCloud':
            _lm = cloud.lagrangian_models if cloud is not None else {}
            self._data['subModels'].setdefault(
                'atomisationModel', _lm.get('atomisationModel', 'none'))
            _breakup = _lm.get('breakupModel', 'ReitzDiwakar')
            self._data['subModels'].setdefault('breakupModel', _breakup)
            if _breakup == 'ReitzDiwakar':
                # ReitzDiwakar looks its coefficients up with a hard lookup
                # (no code defaults) — the standard values from the v13
                # aachenBomb reference; overridable via lagrangian_models
                # ReitzDiwakarCoeffs (the dialog's coefficient form).
                self._data['subModels'].setdefault(
                    'ReitzDiwakarCoeffs',
                    _lm.get('ReitzDiwakarCoeffs') or {
                        'solveOscillationEq': 'yes',
                        'Cbag': 6,
                        'Cb': 0.785,
                        'Cstrip': 0.5,
                        'Cs': 10,
                    })

        # Per-cloud multiphase composition (e.g. coal reactingMultiphaseCloud):
        # when this cloud carries its own gas/liquid/solid composition, author the
        # real singleMixtureFractionCoeffs from it — overriding the aggregated
        # single-material mock used by the legacy droplet path.
        # Applies to the multi-cloud per-cloud files AND the legacy single-cloud
        # cloudProperties (cloud falls back to properties.clouds[0] above) —
        # aachenBomb's single sprayCloud carries its composition on the cloud.
        if cloud is not None and cloud.composition:
            _comp = self._buildCompositionCoeffs(cloud)
            if _comp:
                self._data['subModels'].update(_comp)

        # Apply user-selected physical model families chosen in the DPM dialog
        # (stored per-cloud in lagrangianModels); they take precedence over defaults.
        lm = cloud.lagrangian_models if cloud is not None else {}
        self._applySubmodelWithCoeffs(cloud, 'heatTransfer')
        if lm.get('turbulentDispersion'):
            self._data['subModels']['dispersionModel'] = lm['turbulentDispersion']
        if lm.get('dragForce'):
            drag_data = {}
            drag_name = lm['dragForce']
            # User-edited coefficients from the DPM dialog (e.g. nonSphere phi,
            # Tomiyama sigma/contamination); empty for the coeff-less drags.
            drag_coeffs = {k: v for k, v in dict(lm.get('dragForceCoeffs') or {}).items() if str(v) != ''}
            if drag_name in ('PlessisMasliyahDrag', 'ErgunWenYuDrag', 'WenYuDrag', 'GidaspowErgunWenYuDrag'):
                drag_coeffs['alphac'] = f'alpha.{carrier_phase}'
            drag_data[drag_name] = drag_coeffs
            if str(lm.get('gravity', '')).lower() in ('true', 'yes', 'on', '1'):
                drag_data['gravity'] = ''
            self._data['subModels']['particleForces'] = drag_data
        self._applySubmodelWithCoeffs(cloud, 'devolatilisation')
        self._applySubmodelWithCoeffs(cloud, 'surfaceReaction')
        self._applySubmodelWithCoeffs(cloud, 'phaseChange')
        if lm.get('lift'):
            liftKey = {'SaffmanMei': 'SaffmanMeiLiftForce', 'Tomiyama': 'TomiyamaLift'}.get(lm['lift'], lm['lift'])
            if liftKey and liftKey not in self._data['subModels']['particleForces']:
                self._data['subModels']['particleForces'][liftKey] = {
                    k: v for k, v in dict(lm.get('liftCoeffs') or {}).items() if str(v) != ''}

        if particleType == DPMParticleType.DENSE:
            # User-editable dense coefficients from the DPM dialog
            # (Dense Particle settings, stored in the cloud's physicalProperties)
            pp = cloud.physical_properties if cloud is not None else {}
            alphaPacked = pp.get('alphaPacked', 0.6)
            pSolid = pp.get('pSolid', 10.0)
            beta = pp.get('beta', 2.0)
            eps = pp.get('eps', 1e-7)
            e = pp.get('e', 0.9)

            if properties.denseCollisionModel == 'mppic':
                # v13 MPPIC requires averagingMethod in the solution block
                # ('dual' is the standard/recommended method; configurable via
                # the cloud's physicalProperties).
                self._data['solution']['averagingMethod'] = pp.get('averagingMethod', 'dual')
                self._data['subModels']['packingModel'] = properties.dense.packingModel
                self._data['subModels']['dampingModel'] = properties.dense.dampingModel
                self._data['subModels']['isotropyModel'] = properties.dense.isotropyModel

                particle_stress = {
                    'type': 'HarrisCrighton',
                    'alphaPacked': alphaPacked,
                    'pSolid': pSolid,
                    'beta': beta,
                    'eps': eps
                }
                correction = {
                    'type': pp.get('correctionLimitingMethod', 'absolute'),
                    'e': e
                }
                if correction['type'] == 'none':
                    correction.pop('e', None)

                self._data['subModels']['explicitCoeffs'] = {
                    'particleStressModel': particle_stress,
                    'correctionLimitingMethod': correction,
                }
                self._data['subModels']['implicitCoeffs'] = {
                    'alphaMin': pp.get('alphaMin', 0.0001),
                    'rhoMin': pp.get('rhoMin', 1.0),
                    'applyLimiting': self._helper.boolValue(str(pp.get('applyLimiting', 'true')).lower() != 'false'),
                    'applyGravity': self._helper.boolValue(str(pp.get('applyGravity', 'false')).lower() == 'true'),
                    'particleStressModel': {
                        'type': 'HarrisCrighton',
                        'alphaPacked': alphaPacked,
                        'pSolid': pp.get('implicitPSolid', pSolid),
                        'beta': beta,
                        'eps': pp.get('implicitEps', 1e-2)
                    }
                }
                self._data['subModels']['relaxationCoeffs'] = {
                    'timeScaleModel': {
                        'type': pp.get('relaxationTimeScaleModel', 'nonEquilibrium'),
                        'alphaPacked': alphaPacked,
                        'e': e
                    }
                }
                self._data['subModels']['stochasticCoeffs'] = {
                    'timeScaleModel': {
                        'type': 'isotropic',
                        'alphaPacked': alphaPacked,
                        'e': e
                    }
                }
            else:
                self._data['subModels']['collisionModel'] = 'pairCollision'
                self._data['subModels']['pairCollisionCoeffs'] = {
                    'pairModel': 'pairSpringSliderDashpot',
                    'maxInteractionDistance': 0.0025,
                    'writeReferredParticleCloud': 'no',
                    'pairSpringSliderDashpotCoeffs': {
                        'useEquivalentSize': 'no',
                        'alpha': 0.9,
                        'b': 1.5,
                        'mu': pp.get('frictionCoeff', 0.1),
                        'cohesionEnergyDensity': 0.0,
                        'volumeFactor': 1.0,
                        'collisionResolutionSteps': 12
                    },
                    'wallModel': 'wallSpringSliderDashpot',
                    'wallSpringSliderDashpotCoeffs': {
                        'useEquivalentSize': 'no',
                        'collisionResolutionSteps': 12,
                        'youngsModulus': pp.get('youngsModulus', 1e8),
                        'poissonsRatio': pp.get('poissonsRatio', 0.23),
                        'alpha': 0.9,
                        'b': 1.5,
                        'mu': pp.get('frictionCoeff', 0.1),
                        'cohesionEnergyDensity': 0.0
                    },
                    # Carrier-velocity remap: denseParticleFluid registers only
                    # U.<phase>; without this the collision model looks up the
                    # plain U field and fatals (Goldschmidt DEM; tutorial line
                    # `U  U.air;` in pairCollisionCoeffs).
                    'U': f'U.{carrier_phase}',
                }

        self._applyRawV13Blocks(cloud)

        return self

    def _applyRawV13Blocks(self, cloud):
        """Deep-merge the cloud's rawV13Blocks targeting this cloudProperties.

        Escape hatch for injection/sub-model keys the dialog cannot express
        (aachenBomb coneInjection flowRateProfile table, filter
        reactingLookupTableInjection). The content is parsed with the
        brace-aware custom-BC parser — NOT PyFoam — so Function1 tables and
        nested tuple lists survive serialisation verbatim. A `null` (or
        `none`) leaf deletes the writer's key, mirroring the Euler raw hooks.
        """
        if cloud is None or not getattr(cloud, 'raw_blocks', None):
            return
        name = getattr(cloud, 'name', '') or 'cloud'
        targets = {f'constant/{name}Properties', f'{name}Properties',
                   'constant/cloudProperties', 'cloudProperties'}
        from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition

        def _merge(dst, src):
            for k, v in src.items():
                if isinstance(v, str) and v.strip().lower() in ('null', 'none') \
                        and k in dst and isinstance(dst.get(k), (dict, list)):
                    del dst[k]
                elif isinstance(v, dict) and isinstance(dst.get(k), dict):
                    _merge(dst[k], v)
                else:
                    dst[k] = v

        for block in cloud.raw_blocks:
            tgt = str(getattr(block, 'target_file', '') or '').strip().replace('\\', '/').lstrip('/')
            if tgt not in targets:
                continue
            content = getattr(block, 'content', '') or ''
            if not content.strip():
                continue
            try:
                parsed = BoundaryCondition._parse_custom_bc_text(content)
            except Exception:
                logger.warning('rawV13Blocks: unparsable block for %s — skipped', name)
                continue
            if isinstance(parsed, dict):
                _merge(self._data, parsed)

    def _constructParticleForce(self, model: KinematicModel, carrier_phase: str = 'air', particle_type=None):
        # Dense (MPPIC/DEM) clouds need a volume-fraction-aware drag. The default
        # sphereDrag has no alphac correction and is physically invalid for dense
        # packing (and the OF13 dense solver expects an alphac-bearing drag), so
        # promote an unconfigured sphereDrag to PlessisMasliyah for dense clouds.
        drag_spec = model.dragForce.specification
        if particle_type == DPMParticleType.DENSE and drag_spec == DPMDragForce.SPHERICAL:
            drag_spec = DPMDragForce.DU_PIESSIS_AND_MASLIYAH

        # OF13 drag models that read the carrier-phase volume-fraction field.
        VOLUME_FRACTION_DRAGS = (
            DPMDragForce.DU_PIESSIS_AND_MASLIYAH,
            DPMDragForce.GIDASPOW,
            DPMDragForce.WEN_AND_YU,
        )

        def dragForceDict(specification):
            coeffs = {}
            if specification == DPMDragForce.NON_SPHERICAL:
                coeffs['phi'] = self._helper.pFloatValue(model.dragForce.nonSphereDrag.shapeFactor)
            elif specification == DPMDragForce.TOMIYAMA:
                coeffs['sigma'] = self._helper.pFloatValue(model.dragForce.tomyamaDrag.surfaceTension)
                coeffs['contamination'] = model.dragForce.tomyamaDrag.contamination.value
            if specification in VOLUME_FRACTION_DRAGS:
                coeffs['alphac'] = f'alpha.{carrier_phase}'
            return coeffs

        def liftForceDict(specification):
            if specification == DPMLiftForce.TOMIYAMA:
                return {
                    'sigma': self._helper.pFloatValue(model.liftForce.tomiyamaLift.surfaceTension),
                }

            return {}

        data = {
            drag_spec.value: dragForceDict(drag_spec),
        }

        if model.liftForce.specification != DPMLiftForce.NONE:
            data[model.liftForce.specification.value] = liftForceDict(model.liftForce.specification)

        if model.gravity:
            data['gravity'] = ''

        if model.pressureGradient:
            data['pressureGradient'] = {}

        if not model.brownianMotionForce.disabled \
            and TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR \
                and ModelsDB.isEnergyModelOn():
            data['BrownianMotion'] = {
                'lambda': self._helper.pFloatValue(model.brownianMotionForce.molecularFreePathLength),
                'turbulence': self._helper.boolValue(model.brownianMotionForce.useTurbulence),
                'spherical': 'false'
            }

        return data

    def _constructFlowRate(self, flowRate: FlowRate):
        if GeneralDB.isTimeTransient():
            startTime = self._helper.pFloatValue(flowRate.startTime)
            duration = float(self._helper.pFloatValue(flowRate.stopTime)) - float(startTime)
        else:
            startTime = 0
            duration = 1

        if flowRate.specification == DPMFlowRateSpec.PARTICLE_COUNT:
            return {
                'parcelBasisType': 'fixed',
                # v13: the presence of the legacy parcelBasisType key makes
                # uniformParcelSize MANDATORY (InjectionModel ctor only
                # defaults it when parcelBasisType is absent AND nParticle>0)
                # — without it patchInjection aborts (injectionChannel).
                'uniformParcelSize': 'nParticle',
                'parcelsPerSecond': self._helper.pFloatValue(flowRate.particleCount.parcelPerSecond),
                'nParticle': self._helper.pFloatValue(flowRate.particleCount.numberOfParticlesPerParcel),
                'massTotal': '0',
                'flowRateProfile': self._helper.function1ScalarValue(flowRate.particleVolume.volumeFlowRate),
                'massFlowRate': ('constant', '0'),
                'SOI': startTime,
                'duration': duration
            }
        elif flowRate.specification == DPMFlowRateSpec.PARTICLE_VOLUME:
            return {
                'parcelBasisType': 'mass',
                'parcelsPerSecond': self._helper.pFloatValue(flowRate.particleVolume.parcelPerSecond),
                'massTotal': self._helper.pFloatValue(flowRate.particleVolume.totalMass),
                'flowRateProfile': self._helper.function1ScalarValue(flowRate.particleVolume.volumeFlowRate),
                'massFlowRate': ('constant', self._helper.pFloatValue(flowRate.particleVolume.massFlowRate)),
                'SOI': startTime,
                'duration': duration
            }

    def _constructSizeDistribution(self, distribution: DiameterDistribution):
        if distribution.type == DPMDiameterDistribution.UNIFORM:
            return {
                'type': 'fixedValue',
                'fixedValueDistribution': {
                    'value': self._helper.pFloatValue(distribution.diameter)
                }
            }
        # v13 Foam::distributions read flat keys and REQUIRE Q (weighting-size
        # exponent; 0 = number-weighted, 3 = mass/volume-weighted). RosinRammler
        # takes 'd' (no 'lambda' backwards-compat) and there is no separate
        # massRosinRammler type — mass weighting IS Q=3.
        elif distribution.type == DPMDiameterDistribution.LINEAR:
            return {
                'type': 'uniform',
                'Q': 0,
                'min': self._helper.pFloatValue(distribution.minDiameter),
                'max': self._helper.pFloatValue(distribution.maxDiameter)
            }
        elif distribution.type in (DPMDiameterDistribution.ROSIN_RAMMLER,
                                   DPMDiameterDistribution.MASS_ROSIN_RAMMLER):
            return {
                'type': 'RosinRammler',
                'Q': 3 if distribution.type == DPMDiameterDistribution.MASS_ROSIN_RAMMLER else 0,
                'min': self._helper.pFloatValue(distribution.minDiameter),
                'max': self._helper.pFloatValue(distribution.maxDiameter),
                'd': self._helper.pFloatValue(distribution.meanDiameter),
                'n': self._helper.pFloatValue(distribution.spreadParameter)
            }
        elif distribution.type == DPMDiameterDistribution.NORMAL:
            return {
                'type': 'normal',
                'Q': 0,
                'min': self._helper.pFloatValue(distribution.minDiameter),
                'max': self._helper.pFloatValue(distribution.maxDiameter),
                'mu': self._helper.pFloatValue(distribution.meanDiameter),
                'sigma': self._helper.pFloatValue(distribution.stdDeviation)
            }

    def _cloudInjections(self, cloud):
        """Injections for the cloud this file describes. A cloud with its own
        per-cloud injections uses them (multi-cloud carrier case, e.g. the coal
        cloud injecting from coalCloudPositions); otherwise fall back to the
        legacy global injection list (single-cloud/legacy path)."""
        own = getattr(cloud, 'injections', None) if cloud is not None else None
        if own:
            return own
        return DPMModelManager.injections()

    def _manualInjectionPositionsFileName(self):
        """Per-cloud positions filename (<cloudName>Positions) so each cloud in a
        multi-cloud case reads its own points; single-cloud keeps the legacy
        constant/cloudPositions name for byte-for-byte compatibility."""
        return f'{self._cloud.name}Positions' if self._cloud is not None else 'cloudPositions'

    def _constructManualInjection(self, injection: PointInjection):
        positionsFileName = self._manualInjectionPositionsFileName()
        positions = self._manualInjectionPositions(injection)
        positionsFile = DictionaryFile(self._casePath, self._header['location'], positionsFileName, DataClass.CLASS_VECTOR_FIELD,
                                       data=positions)
        positionsFile.write()

        # Mass-based manual injection (coal/limestone clouds): a positive
        # massTotal distributes the given mass over the positions with
        # volume-uniform parcels — the tutorial-canonical multiphase-parcel
        # form. massTotal 0 keeps the legacy fixed-nParticle form.
        try:
            mass_total = float(injection.massTotal.text)
        except (AttributeError, TypeError, ValueError):
            mass_total = 0.0
        if mass_total > 0:
            return {
                'type': 'manualInjection',
                'massTotal': self._helper.pFloatValue(injection.massTotal),
                'uniformParcelSize': 'volume',
                'SOI': self._helper.pFloatValue(injection.injectionTime),
                'positionsFile': f'"{positionsFileName}"',
                'U0': self._helper.vectorValue(injection.particleVelocity)
            }

        return {
            'type': 'manualInjection',
            'parcelBasisType': 'fixed',
            'nParticle': self._helper.pFloatValue(injection.numberOfParticlesPerPoint),
            # OF13 manualInjection requires uniformParcelSize (nParticle |
            # surfaceArea | volume). With parcelBasisType fixed + nParticle each
            # parcel carries the same real-particle count, so 'nParticle' is the
            # consistent sizing. Omitting it aborts the solver ("keyword
            # uniformParcelSize is undefined").
            'uniformParcelSize': 'nParticle',
            'massTotal': '0',
            'massFlowRate': ('constant', '0'),
            'parcelsPerSecond': '1',
            'SOI': self._helper.pFloatValue(injection.injectionTime),
            'positionsFile': f'"{positionsFileName}"',
            'U0': self._helper.vectorValue(injection.particleVelocity)
        }

    def _manualInjectionPositions(self, injection: PointInjection):
        if injection.positionsCsvFile:
            parsed = self._readPositionsFile(injection.positionsCsvFile)
            if parsed:
                return parsed
        return [self._helper.vectorValue(v) for v in injection.positions]

    @staticmethod
    def _readPositionsFile(path: str):
        source = Path(path)
        if not source.is_file():
            return []

        text = source.read_text(encoding='utf-8', errors='ignore')
        if 'FoamFile' in text or re.search(r'\(\s*\(?[-+0-9.eE]+\s+[-+0-9.eE]+\s+[-+0-9.eE]+\)?', text):
            points = []
            for x, y, z in re.findall(r'\(\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\)', text):
                points.append([float(x), float(y), float(z)])
            if points:
                return points

        points = []
        with source.open(newline='', encoding='utf-8-sig') as handle:
            sample = handle.read(4096)
            handle.seek(0)
            try:
                has_header = csv.Sniffer().has_header(sample) if sample.strip() else False
            except csv.Error:
                has_header = False
            reader = csv.reader(handle)
            header = next(reader, None) if has_header else None
            indices = [0, 1, 2]
            if header:
                lower = [h.strip().lower() for h in header]
                if all(name in lower for name in ('x', 'y', 'z')):
                    indices = [lower.index('x'), lower.index('y'), lower.index('z')]
            for row in reader:
                if len(row) <= max(indices):
                    continue
                try:
                    points.append([float(row[indices[0]]), float(row[indices[1]]), float(row[indices[2]])])
                except ValueError:
                    continue
        return points

    def _constructPatchInjection(self, injection: SurfaceInjection):
        return {
            'type': 'patchInjection',
            'patchName': BoundaryDB.getBoundaryName(injection.bcid),
            'velocityType': ('fixedValue' if injection.particleVelocity.type == DPMParticleVelocityType.CONSTANT
                             else 'patchValue' if injection.particleVelocity.type == DPMParticleVelocityType.FACE_VALUE
                             else 'zeroGradient'),
            'U0': self._helper.vectorValue(injection.particleVelocity.value),
        }

    def _constructConeInjection(self, injection: ConeInjection):
        return {
            'type': 'coneNozzleInjection',
            'injectionMethod': injection.injectorType.value,
            'flowType': ('constantVelocity' if injection.particleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED
                         else 'pressureDrivenVelocity' if injection.particleSpeed == DPMParticleSpeed.FROM_PRESSURE
                         else 'flowRateAndDischarge'),
            'UMag': self._helper.pFloatValue(injection.injectionSpeed),
            'Pinj': self._helper.function1ScalarValue(injection.injectorPressure),
            'Cd': self._helper.function1ScalarValue(injection.dischargeCoeff),
            'outerDiameter': float(self._helper.pFloatValue(injection.outerRadius)) * 2,
            'innerDiameter': float(self._helper.pFloatValue(injection.innerRadius)) * 2,
            'thetaInner': self._helper.function1ScalarValue(injection.innerConeAngle),
            'thetaOuter': self._helper.function1ScalarValue(injection.outerConeAngle),
            'position': self._helper.function1VectorValue(injection.position),
            'direction': self._helper.function1VectorValue(injection.axis),
            'omega': self._helper.function1ScalarValue(injection.swirlVelocity),
        }

    def _constructSimpleConeInjection(self, injection):
        # FoamFlow "simple cone" (Fluent-style, angle-based, no nozzle
        # hydraulics) maps to the OF13 coneNozzleInjection using the cone half
        # angles; diameters/pressure default to 0 (point disc, constant velocity).
        return {
            'type': 'coneNozzleInjection',
            'injectionMethod': 'disc',
            'flowType': injection.flowType,
            'UMag': self._helper.pFloatValue(injection.injectionSpeed),
            'Pinj': ('constant', 0),
            'Cd': ('constant', 0),
            'outerDiameter': 0,
            'innerDiameter': 0,
            'thetaInner': self._helper.function1ScalarValue(injection.thetaInner),
            'thetaOuter': self._helper.function1ScalarValue(injection.thetaOuter),
            'position': self._helper.function1VectorValue(injection.position),
            'direction': self._helper.function1VectorValue(injection.axis),
            'omega': ('constant', 0),
        }

    def _constructPatchFlowRateInjection(self, injection):
        return {
            'type': 'patchFlowRateInjection',
            'patchName': BoundaryDB.getBoundaryName(injection.bcid),
            'U0': self._helper.vectorValue(injection.particleVelocity.value),
            'concentration': self._helper.pFloatValue(injection.numberDensity),
            'parcelConcentration': self._helper.pFloatValue(injection.numberDensity),
            'flowRateProfile': ('constant', 1),
        }

    def _constructCellZoneInjection(self, injection):
        return {
            'type': 'cellZoneInjection',
            'cellZone': injection.cellZone,
            'numberDensity': self._helper.pFloatValue(injection.numberDensity),
            'U0': self._helper.vectorValue(injection.particleVelocity.value),
        }

    def _constructInjections(self, injections: list[Injection]):
        data = {}

        for injection in injections:
            itype = injection.type
            inj = injection.injector
            # Explicit per-type dispatch. Previously SIMPLE_CONE / PATCH_FLOW_RATE
            # / CELL_ZONE silently fell through to coneNozzleInjection.
            if itype == DPMInjectionType.POINT:
                entry = self._constructManualInjection(inj.pointInjection)
            elif itype == DPMInjectionType.SURFACE:
                entry = self._constructPatchInjection(inj.surfaceInjection)
                entry.update(self._constructFlowRate(inj.flowRate))
            elif itype == DPMInjectionType.CONE:
                entry = self._constructConeInjection(inj.coneInjection)
                entry.update(self._constructFlowRate(inj.flowRate))
            elif itype == DPMInjectionType.SIMPLE_CONE:
                entry = self._constructSimpleConeInjection(inj.simpleConeInjection)
                entry.update(self._constructFlowRate(inj.flowRate))
            elif itype == DPMInjectionType.PATCH_FLOW_RATE:
                entry = self._constructPatchFlowRateInjection(inj.patchFlowRateInjection)
            elif itype == DPMInjectionType.CELL_ZONE:
                entry = self._constructCellZoneInjection(inj.cellZoneInjection)
            elif itype == DPMInjectionType.LOOKUP_TABLE:
                entry = self._constructLookupTableInjection(inj.lookupTableInjection)
                # The lookup table supplies per-parcel diameters — no
                # sizeDistribution block (filter tutorial).
                data[injection.name] = entry
                continue
            else:
                raise ValueError(
                    f"DPM injection type '{itype.value}' is not supported for OpenFOAM v13 "
                    f"cloudProperties generation (supported: point, surface, cone, "
                    f"simpleCone, patchFlowRate, cellZone, lookupTable).")

            entry['sizeDistribution'] = self._constructSizeDistribution(injection.diameterDistribution)
            data[injection.name] = entry

        return data

    def _constructLookupTableInjection(self, lt):
        """<family>LookupTableInjection: parcels seeded from the user-supplied
        scalarListList table constant/<inputFile> (filter tutorial's
        reactingLookupTableInjection reading parcelInjectionProperties; the
        table itself is imported through the Attached Data Files panel). The
        concrete type name is cloud-family-dependent."""
        family_by_cloud = {
            'cloud': 'kinematicLookupTableInjection',
            'thermoCloud': 'thermoLookupTableInjection',
            'reactingCloud': 'reactingLookupTableInjection',
            'reactingMultiphaseCloud': 'reactingMultiphaseLookupTableInjection',
            'sprayCloud': 'reactingLookupTableInjection',
        }
        cloud_type = getattr(self, '_resolvedCloudType', None) or 'reactingCloud'
        return {
            'type': family_by_cloud.get(cloud_type, 'reactingLookupTableInjection'),
            'uniformParcelSize': lt.uniformParcelSize or 'volume',
            'SOI': lt.soi or '0',
            'inputFile': f'"{lt.inputFile}"',
            'duration': lt.duration or '1',
            'parcelsPerSecond': lt.parcelsPerSecond or '100',
            'randomise': 'true' if lt.randomise else 'false',
        }

    def _constructLocalInteractionCoeff(self):
        localPatches = []

        for bcid, name, ptype in self._db.getBoundaryConditions(''):
            interaction = BoundaryService.patchInteraction(str(bcid))

            localPatches.append(name)
            if interaction.type == PatchInteractionType.REFLECT:
                localPatches.append({
                    'type': 'rebound',
                    'e': self._helper.pFloatValue(interaction.reflect.normal),
                    'mu': (1 - float(self._helper.pFloatValue(interaction.reflect.tangential))),
                })
            elif interaction.type == PatchInteractionType.ESCAPE:
                localPatches.append({
                    'type': 'escape'
                })
            elif interaction.type == PatchInteractionType.TRAP:
                localPatches.append({
                    'type': 'stick'
                })
            else:  # type_ == PatchInteractionType.NONE
                localPatches.append({
                    'type': 'none'
                })

        return localPatches

    def _fluidFormulaToSpecie(self):
        """chemicalFormula -> fluid-mixture specie name for this region (same map
        _constructSLGThermo uses), so parcel-composition species match the names
        in physicalProperties (mixture species + SLGThermo liquids)."""
        cached = getattr(self, '_formulaMap', None)
        if cached is not None:
            return cached
        result = {}
        try:
            mixMid = RegionDB.getMaterial(self._rname)
            if MaterialDB.getType(mixMid) == MaterialType.MIXTURE:
                for specie, name in MaterialDB.getSpecies(mixMid).items():
                    result[MaterialDB.getChemicalFormula(specie)] = name
        except (LookupError, ValueError, TypeError):
            pass
        self._formulaMap = result
        return result

    def _resolveSpecieName(self, mid):
        """OpenFOAM name for a composition specie, matching physicalProperties:
        solids keep their material name; gas/liquid map to the fluid mixture
        specie by chemical formula (so e.g. the H2O droplet liquid resolves to the
        'H2O' SLGThermo liquid, not the 'waterLiquid' material name)."""
        if MaterialDB.getPhase(mid) == Phase.SOLID:
            return MaterialDB.getOpenfoamName(mid)
        try:
            formula = MaterialDB.getChemicalFormula(mid)
        except (LookupError, ValueError, TypeError):
            return MaterialDB.getOpenfoamName(mid)
        return self._fluidFormulaToSpecie().get(formula, MaterialDB.getOpenfoamName(mid))

    def _buildCompositionCoeffs(self, cloud):
        """Build compositionModel coeffs from a cloud's own per-phase composition."""
        return self._buildCompositionCoeffsFromEntries(getattr(cloud, 'composition', None) or [])

    def _buildCompositionCoeffsFromEntries(self, composition):
        """Build compositionModel coeffs from authored material/fraction entries.

        Single active phases use singlePhaseMixture; genuinely multiphase parcels
        use singleMixtureFraction with per-phase mass splits.
        """
        from collections import OrderedDict
        phase_key = {Phase.GAS: 'gas', Phase.LIQUID: 'liquid', Phase.SOLID: 'solid'}
        phases = {'gas': OrderedDict(), 'liquid': OrderedDict(), 'solid': OrderedDict()}
        totals = {'gas': 0.0, 'liquid': 0.0, 'solid': 0.0}
        for entry in composition:
            try:
                frac = float(entry.composition)
            except (TypeError, ValueError):
                continue
            key = phase_key.get(MaterialDB.getPhase(entry.mid))
            if key is None:
                continue
            name = self._resolveSpecieName(entry.mid)
            phases[key][name] = phases[key].get(name, 0.0) + frac
            totals[key] += frac

        grand = sum(totals.values())
        if grand <= 0:
            return {}

        def _norm(d, total):
            return {k: round(v / total, 6) for k, v in d.items()} if total > 0 else {}

        # Single-phase reacting clouds (e.g. verticalChannel's evaporating-droplet
        # reactingCloud — liquid only) use the `singlePhaseMixture` composition
        # model; only genuinely multiphase clouds (coal: gas+liquid+solid) use
        # `singleMixtureFraction`. Emitting the multiphase model for a one-phase
        # cloud aborts the solver ("Unknown composition model type
        # singleMixtureFraction. Valid: none, singlePhaseMixture").
        active_phases = [p for p in ('gas', 'liquid', 'solid') if totals[p] > 0]
        if len(active_phases) == 1:
            ph = active_phases[0]
            return {
                'compositionModel': 'singlePhaseMixture',
                'singlePhaseMixtureCoeffs': {
                    'phases': [ph, _norm(phases[ph], totals[ph])],
                },
            }

        return {
            'compositionModel': 'singleMixtureFraction',
            'singleMixtureFractionCoeffs': {
                'phases': [
                    'gas', _norm(phases['gas'], totals['gas']),
                    'liquid', _norm(phases['liquid'], totals['liquid']),
                    'solid', _norm(phases['solid'], totals['solid']),
                ],
                'YGasTot0': round(totals['gas'] / grand, 6),
                'YLiquidTot0': round(totals['liquid'] / grand, 6),
                'YSolidTot0': round(totals['solid'] / grand, 6),
            }
        }

    _SUBMODEL_KEY = {
        'devolatilisation': 'devolatilisationModel',
        'surfaceReaction': 'surfaceReactionModel',
        'phaseChange': 'phaseChangeModel',
        'heatTransfer': 'heatTransferModel',
    }

    @staticmethod
    def _coerceCoeff(type_, val):
        """Coerce a registry coefficient value to its OpenFOAM output form:
        bool→'yes'/'no' (via DictionaryHelper), float/int→number, string→verbatim."""
        if type_ == 'bool':
            b = val if isinstance(val, bool) else str(val).strip().lower() in ('true', '1', 'yes', 'on')
            return DictionaryHelper().boolValue(b)
        if type_ in ('float', 'int'):
            try:
                return float(val)
            except (TypeError, ValueError):
                return val
        return val

    def _compositionSpecies(self, cloud, phase):
        names = []
        for entry in getattr(cloud, 'composition', None) or []:
            try:
                if MaterialDB.getPhase(entry.mid) == phase:
                    names.append(self._resolveSpecieName(entry.mid))
            except (LookupError, ValueError, TypeError):
                continue
        return names

    def _applySubmodelWithCoeffs(self, cloud, family):
        """Set subModels['<family>Model'] = selected keyword and emit its
        coefficient block from the registry (coeffBlock + per-coeff outputName +
        typed coercion of the user-edited lagrangian_models['<family>Coeffs']),
        plus derived species lists (volatileData/activeLiquids) from the cloud
        composition. Fixes the 'model name emitted, coefficients omitted' gap."""
        if cloud is None:
            return
        lm = cloud.lagrangian_models or {}
        keyword = lm.get(family)
        if not keyword:
            return

        from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
        opt = next((o for o in LagrangianRegistry().get_model_options(family)
                    if o.get('keyword') == keyword), None)

        self._data['subModels'][self._SUBMODEL_KEY[family]] = keyword
        if not opt or not opt.get('coeffBlock'):
            return

        coeffs_in = dict(lm.get(family + 'Coeffs') or {})
        block = {}
        for cname, cinfo in (opt.get('coefficients') or {}).items():
            out = cinfo.get('outputName')
            if not out:
                continue  # input-only (e.g. volatileA0) — feeds a derived list below
            block[out] = self._coerceCoeff(cinfo.get('type'), coeffs_in.get(cname, cinfo.get('default')))

        # Derived species lists — reuse the authored parcel composition.
        if keyword == 'constantRateDevolatilisation':
            a0 = self._coerceCoeff('float', coeffs_in.get('volatileA0', 12))
            gas = self._compositionSpecies(cloud, Phase.GAS)
            if gas:
                block['volatileData'] = [[s, a0] for s in gas]
        elif keyword in ('liquidEvaporation', 'liquidEvaporationBoil'):
            liquids = self._compositionSpecies(cloud, Phase.LIQUID)
            if liquids:
                block['activeLiquids'] = liquids

        self._data['subModels'][opt['coeffBlock']] = block

    def _buildReactingSubmodels(self, properties):
        solid = {}
        liquid = {}
        composition = list(getattr(properties.droplet, 'composition', None) or [])
        for material in composition:
            phase = MaterialDB.getPhase(material.mid)
            fraction = float(material.composition)
            if phase == Phase.SOLID:
                solid[MaterialDB.getOpenfoamName(material.mid)] = fraction
            elif phase == Phase.LIQUID:
                liquid[self._resolveSpecieName(material.mid)] = fraction

        subModels = self._buildCompositionCoeffsFromEntries(composition)
        if not subModels:
            subModels = {'compositionModel': 'none'}
        subModels.update({
            'liquidEvaporationCoeffs': {
                'enthalpyTransfer': properties.evaporation.enthalpyTransferType.value,
                'activeLiquids': list(liquid.keys())
            }
        })

        if properties.evaporation.model == DPMEvaporationModel.DIFFUSION_CONTROLLED:
            subModels['phaseChangeModel'] = 'liquidEvaporation'
        elif properties.evaporation.model == DPMEvaporationModel.CONVECTION_DIFFUSION_CONTROLLED:
            subModels['phaseChangeModel'] = 'liquidEvaporationBoil'

        return subModels

    def _buildCloudFunctions(self)->dict:
        if GeneralDB.isTimeTransient():
            return {}
        else:
            return {
                'particleTracks1': {
                    'type': 'particleTracks',
                    'trackInterval': '5',
                    'maxSamples': '1000000',
                    'resetOnWrite': 'yes'
                }
            }

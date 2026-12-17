#!/usr/bin/env python
# -*- coding:, # utf-8 -*-
import copy; from foamflow.openfoam.generation_report import writer_fault
import csv
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

from PyFoam.Basics.DataStructures import Unparsed
from foamflow.base.material.material import MaterialType, Phase
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile, DataClass

from foamflow.base.boundary.boundary import PatchInteractionType
from foamflow.base.model.DPM_model import DPMModelManager, FlowRate, DiameterDistribution, Injection
from foamflow.base.model.DPM_model import ConeInjection, PointInjection, SurfaceInjection
from foamflow.base.model.model import DPMTrackingScheme, DPMParticleType, DPMTurbulentDispersion, DPMFlowRateSpec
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

    mid = _cloudCarrierMid(rname)  # FF-0875: the VoFClouds carrier phase under compressibleVoF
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


# FA-A18-5 / FA-A18-6: sub-models v13 registers per parcelCloud type.
# makeParcelStochasticCollisionModels.H:38 (none only),
# makeSprayParcelStochasticCollisionModels.H:40-42 (ORourke, trajectory),
# makeReactingMultiphaseParcelStochasticCollisionModels.H:39-40 (suppressionCollision);
# applications/modules/isothermalFilm/fvModels/filmCloudTransfer/cloudFilmTransfer/
# make{Thermo,Reacting,ReactingMultiphase,Spray}ParcelCloudFilmTransfer.C:31.
_PARCEL_TO_CLOUD = {
    'reactingMulticomponentParcel': 'reactingMultiphaseCloud',
    'reactingParcel': 'reactingCloud',
    'thermodynamicParcel': 'thermoCloud',
    'sprayParcel': 'sprayCloud',
    'kinematicParcel': 'cloud',
}
STOCHASTIC_COLLISION_MODELS = {
    'sprayCloud': ('ORourke', 'trajectory'),
    'reactingMultiphaseCloud': ('suppressionCollision',),
}
CLOUD_FILM_TRANSFER_CLOUDS = ('thermoCloud', 'reactingCloud', 'reactingMultiphaseCloud', 'sprayCloud')


def parcelCloudType(parcelType: str) -> str:
    """The v13 parcelCloud a (non-dense) cloud of this parcel type builds."""
    return _PARCEL_TO_CLOUD.get(parcelType, 'cloud')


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

        # D-P2: tracking, numerics, dense constants and the inert material come
        # from THIS cloud. With one cloud, `cloud` is clouds[0], so the output
        # is the same as reading the first-cloud compatibility properties.
        own = _propertiesOfCloud(properties, cloud)
        numerics = own.numericalConditions
        dense = own.dense
        denseModel = own.denseCollisionModel

        integrationScheme = {
            DPMTrackingScheme.IMPLICIT: 'Euler'
            # analytic removed (T9 R1): v13 tracks linear | parabolic (cloud.C:505); analytical stays an integration scheme
        }.get(numerics.trackingScheme)

        particleType = own.particleType  # FF-0876: THIS cloud's type (properties.particleType is clouds[0]'s)
        if particleType == DPMParticleType.INERT:
            mid = _cloudMaterialMid(cloud.material_ref) if cloud is not None else properties.inert.inertParticle
        elif self._cloud is not None and getattr(cloud, 'material_ref', None) and cloud.material_ref != '0':
            # Per-cloud particle base material (rho0/Cp0). Falls back to the
            # aggregated droplet composition for the legacy single-cloud path.
            mid = _cloudMaterialMid(cloud.material_ref)
        else:
            mid = properties.droplet.composition[0].mid

        # Determine cloud type for the type keyword in cloudProperties
        if denseModel == 'mppic' and particleType == DPMParticleType.DENSE:
            cloudType = 'MPPICCloud'
        elif denseModel == 'dem' and particleType == DPMParticleType.DENSE:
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
            if properties.carrier_solver == 'fluid':
                # On the plain fluid module the cloud is a `clouds` fvModel and
                # the carrier fields are unsuffixed (v13 hopperParticles
                # cloudProperties: rho cell; U cellPoint; mu cell).
                interpolation_schemes = {'rho': 'cell', 'U': 'cellPoint', 'mu': 'cell'}

        constantProperties = {
            'rho0': self._db.getValue(MaterialDB.getXPath(mid) + '/density/constant'),
            'T0': self._helper.pFloatValue(properties.droplet.temperature),
            'Cp0': self._db.getValue(MaterialDB.getXPath(mid) + '/specificHeat/constant'),
        }
        if particleType == DPMParticleType.DENSE:
            constantProperties['youngsModulus'] = self._helper.pFloatValue(dense.youngModulus)
            constantProperties['poissonsRatio'] = self._helper.pFloatValue(dense.poissonsRatio)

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
                'maxTrackTime': self._solutionMaxTrackTime(cloud),
                'coupled': self._helper.boolValue(numerics.interactionWithContinuousPhase and _twoWayCoupled(cloud)),
                'transient': self._helper.boolValue(cloudTracksTransiently()),
                'cellValueSourceCorrection': self._helper.boolValue(numerics.nodeBasedAveraging),
                'maxCo': self._helper.pFloatValue(numerics.maxParticleCourantNumber),
                'calcFrequency': self._helper.pFloatValue(numerics.DPMIterationInterval),
                'sourceTerms': {
                    'resetOnStartup': self._helper.boolValue(str(self._cloudPhysical(cloud).get('resetOnStartup', False)).strip().lower() in ('true', '1', 'yes', 'on')),
                    'schemes': source_schemes
                },
                'interpolationSchemes' : interpolation_schemes,
                'integrationSchemes': {
                    'U': self._integrationSchemeFor(cloud, 'U', integrationScheme),
                    'T': self._integrationSchemeFor(cloud, 'T', integrationScheme)
                }
            },
            'constantProperties': constantProperties,
            'subModels': {
                'particleForces': self._constructParticleForce(carrier_phase, properties.solverParticleType),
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
            'cloudFunctions': self._cloudFunctions(properties)
        }

        # FA-A18-9: the stub properties.turbulentDispersion is always NONE
        self._data['subModels']['dispersionModel'] = DPMTurbulentDispersion.NONE.value

        if particleType == DPMParticleType.DROPLET:  # FF-0876: gated per cloud, not on clouds[0]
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
                    _coeffDict(_lm.get('ReitzDiwakarCoeffs')) or {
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

        # Every thermo-family cloud (thermo / reacting / reactingMultiphase /
        # spray) constructs its composition model with a hard lookup of
        # subModels/compositionModel (OpenFOAM 13 ThermoCloud.C:45-52,
        # CompositionModelNew.C:38). With no composition rows nothing writes it,
        # so refuse the case here instead of writing a case that fatals.
        if (cloudType in ('thermoCloud', 'reactingCloud', 'reactingMultiphaseCloud', 'sprayCloud')
                and 'compositionModel' not in self._data['subModels']):
            _cname = getattr(cloud, 'name', None) or 'cloud'
            raise ValueError(f'Cloud {_cname!r} ({cloudType}) needs at least one composition row: '
                             'OpenFOAM 13 requires subModels/compositionModel.')

        # Apply user-selected physical model families chosen in the DPM dialog
        # (stored per-cloud in lagrangianModels); they take precedence over defaults.
        lm = cloud.lagrangian_models if cloud is not None else {}
        self._applySubmodelWithCoeffs(cloud, 'heatTransfer')
        if lm.get('turbulentDispersion'):
            self._data['subModels']['dispersionModel'] = lm['turbulentDispersion']
        # FA-RP2-2: distortedSphereDrag is registered for sprayCloud only
        # (makeSprayParcelSubmodels.C:70); elsewhere the default drag stands.
        if lm.get('dragForce') and not (lm['dragForce'] == 'distortedSphereDrag'
                                        and cloudType != 'sprayCloud'):
            drag_data = {}
            drag_name = lm['dragForce']
            # User-edited coefficients from the DPM dialog (e.g. nonSphere phi,
            # Tomiyama sigma/contamination); empty for the coeff-less drags.
            drag_coeffs = {k: v for k, v in _coeffDict(lm.get('dragForceCoeffs')).items() if str(v) != ''}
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
                    k: v for k, v in _coeffDict(lm.get('liftCoeffs')).items() if str(v) != ''}

        if particleType == DPMParticleType.DENSE:
            # User-editable dense coefficients from the DPM dialog
            # (Dense Particle settings, stored in the cloud's physicalProperties)
            pp = cloud.physical_properties if cloud is not None else {}
            alphaPacked = pp.get('alphaPacked', 0.6)
            pSolid = pp.get('pSolid', 10.0)
            beta = pp.get('beta', 2.0)
            eps = pp.get('eps', 1e-7)
            e = pp.get('e', 0.9)

            if denseModel == 'mppic':
                # v13 MPPIC requires averagingMethod in the solution block
                # ('dual' is the standard/recommended method; configurable via
                # the cloud's physicalProperties).
                self._data['solution']['averagingMethod'] = pp.get('averagingMethod', 'dual')
                self._data['subModels']['packingModel'] = dense.packingModel
                self._data['subModels']['dampingModel'] = dense.dampingModel
                self._data['subModels']['isotropyModel'] = dense.isotropyModel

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
                    'U': self._carrierVelocityName(),  # plain U on the fluid carrier
                }

        self._applyRawV13Blocks(cloud)
        if cloud is not None:
            self._applyCloudSettings(cloud, properties)
            self._applyRawV13Blocks(cloud)  # the raw blocks keep the last word

        # FA-RP2-3: a dense drag interpolates its carrier volume fraction
        # `alphac` through interpolationSchemes (OpenFOAM 13 DenseDragForce.C:
        # 101-105 -> interpolation.C:85 lookup), also on a non-dense cloud.
        _forces = self._data.get('subModels', {}).get('particleForces') or {}
        _interp = self._data.get('solution', {}).get('interpolationSchemes')
        if isinstance(_forces, dict) and isinstance(_interp, dict):
            for _coeffs in _forces.values():
                if isinstance(_coeffs, dict) and _coeffs.get('alphac'):
                    _interp.setdefault(str(_coeffs['alphac']), 'cell')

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
            except Exception as exc:
                writer_fault('cloud_properties._applyRawV13Blocks', exc, dropped=True); logger.warning('rawV13Blocks: unparsable block for %s — skipped', name)
                continue
            if isinstance(parsed, dict):
                _merge(self._data, parsed)

    def _constructParticleForce(self, carrier_phase: str = 'air', particle_type=None):
        # A legacy cloud has no force controls (the fixed KinematicModel of
        # DPMModelProperties was removed, FA-RL2-16): sphereDrag only. Dense
        # (MPPIC/DEM) clouds need a volume-fraction-aware drag (the default
        # sphereDrag has no alphac correction and the OF13 dense solver expects
        # an alphac-bearing drag), so they get PlessisMasliyah.
        if particle_type == DPMParticleType.DENSE:
            return {DPMDragForce.DU_PIESSIS_AND_MASLIYAH.value: {'alphac': f'alpha.{carrier_phase}'}}
        return {DPMDragForce.SPHERICAL.value: {}}

    def _constructFlowRate(self, flowRate: FlowRate):
        if cloudTracksTransiently():
            startTime = self._helper.pFloatValue(flowRate.startTime)
            duration = float(self._helper.pFloatValue(flowRate.stopTime)) - float(startTime)
        else:
            startTime = 0
            duration = 1

        # v13 InjectionModel (src/lagrangian/parcel/submodels/Momentum/
        # InjectionModel/InjectionModel/InjectionModel.C):
        #  - ctor :518-529 defaults uniformParcelSize to nParticle ONLY when
        #    parcelBasisType is absent and nParticle > 0, else looks it up
        #    (the legacy parcelBasisType key is never read otherwise);
        #  - readMassFlowRate :95-170: nParticle makes massFlowRate/massTotal
        #    dead (warning); massFlowRate + massTotal together is fatal; a
        #    steady cloud forbids massTotal and requires massFlowRate;
        #    flowRateProfile is only read as the shape of a massTotal injection.
        # The dialog shows Total Mass + the rate profile on a transient case
        # and Mass Flow Rate on a steady one (injection_dialog.py), so the
        # writer follows the same split: transient -> massTotal + the
        # dimensionless flowRateProfile shape (v13 normalises it by its
        # integral, so its magnitude does not scale the mass); steady ->
        # massFlowRate only (LWB-072/076). Never both (fatal).
        if flowRate.specification == DPMFlowRateSpec.PARTICLE_COUNT:
            return {
                'uniformParcelSize': 'nParticle',
                'parcelsPerSecond': self._helper.pFloatValue(flowRate.particleCount.parcelPerSecond),
                'nParticle': self._helper.pFloatValue(flowRate.particleCount.numberOfParticlesPerParcel),
                'SOI': startTime,
                'duration': duration
            }
        elif flowRate.specification == DPMFlowRateSpec.PARTICLE_VOLUME:
            data = {
                'uniformParcelSize': 'volume',
                'parcelsPerSecond': self._helper.pFloatValue(flowRate.particleVolume.parcelPerSecond),
                'SOI': startTime,
                'duration': duration
            }
            if (cloudTracksTransiently()
                    and getattr(flowRate.particleVolume, 'massBasis', '') != 'massFlowRate'):
                # GG-810: a transient injection may choose massFlowRate instead
                # (cyclone); a steady one never takes massTotal (fatal in v13).
                data['massTotal'] = self._helper.pFloatValue(flowRate.particleVolume.totalMass)
                data['flowRateProfile'] = self._helper.function1ScalarValue(
                    flowRate.particleVolume.volumeFlowRate)
            else:
                data['massFlowRate'] = ('constant', self._helper.pFloatValue(
                    flowRate.particleVolume.massFlowRate))
            return data

    def _constructInjectionTiming(self, flowRate: FlowRate, duration=False, massTotal=False):
        """The InjectionModel base keys of an injector that has no rate of its own
        (AUD-003). InjectionModel.C:517-529 reads uniformParcelSize (no default unless
        nParticle > 0), :549-552 SOI on a transient cloud. patchFlowRateInjection
        also reads `duration` (PatchFlowRateInjection.C:48 -> InjectionModel.C:68-80,
        transient only); cellZoneInjection reads massTotal (CellZoneInjection.C:164 ->
        InjectionModel.C:35-65: ignored with nParticle, fatal on a steady cloud)."""
        transient = cloudTracksTransiently()
        start = self._helper.pFloatValue(flowRate.startTime) if transient else 0
        data = {}
        if flowRate.specification == DPMFlowRateSpec.PARTICLE_COUNT:
            data['uniformParcelSize'] = 'nParticle'
            data['nParticle'] = self._helper.pFloatValue(flowRate.particleCount.numberOfParticlesPerParcel)
        else:
            data['uniformParcelSize'] = 'volume'
            if massTotal:
                if not transient:
                    raise ValueError(
                        'cellZoneInjection with a particle-volume basis needs a transient case '
                        '(OpenFOAM v13 rejects massTotal on a steady-state cloud); use the '
                        'particle-count basis or a transient solver.')
                data['massTotal'] = self._helper.pFloatValue(flowRate.particleVolume.totalMass)
        data['SOI'] = start
        if duration and transient:
            data['duration'] = float(self._helper.pFloatValue(flowRate.stopTime)) - float(start)
        return data

    def _constructSizeDistribution(self, distribution: DiameterDistribution):
        # v13 distribution::New (src/OpenFOAM/distributions/distribution/
        # distributionNew.C:39-66) reads `type` then the flat keys (or the
        # optional <type>Distribution sub-dict). The injection reads it as a
        # sub-dictionary (PatchInjection.C:102), so an unhandled type that
        # writes an empty entry is run-fatal (LWB-040/073).
        if distribution.type == DPMDiameterDistribution.FIXED_VALUE:
            # One diameter: v13 fixedValue (fixedValue.C:57 value). The old
            # one-diameter 'uniform' is gone (item 30); 'uniform' is now the
            # v13 min-to-max distribution, written below.
            return {
                'type': 'fixedValue',
                'value': self._helper.pFloatValue(distribution.diameter)
            }
        elif distribution.type == DPMDiameterDistribution.EXPONENTIAL:
            # exponential.C:80-82 min, max, lambda; distribution.C:85 Q.
            return {
                'type': 'exponential',
                'Q': sizeExponentQ(distribution),
                'min': self._helper.pFloatValue(distribution.minDiameter),
                'max': self._helper.pFloatValue(distribution.maxDiameter),
                'lambda': self._helper.pFloatValue(distribution.expLambda),
            }
        elif distribution.type == DPMDiameterDistribution.GENERAL:
            # tabulatedDensity.C:63-67 reads the `distribution` table of
            # (size density) pairs. Q 3: the tabulated PDF is mass/volume
            # weighted, as in every v13 tutorial that uses it
            # (multicomponentFluid/verticalChannel*).
            rows = _parseDistributionTable(distribution.generalTable)
            if not rows:
                raise ValueError(
                    'Injection size distribution "General (tabulated PDF)" has no '
                    '(diameter density) rows; enter the table in the Injection dialog.')
            return {
                'type': 'tabulatedDensity',
                'Q': sizeExponentQ(distribution),
                'distribution': rows,
            }
        # v13 Foam::distributions read flat keys and REQUIRE Q (weighting-size
        # exponent; 0 = number-weighted, 3 = mass/volume-weighted). RosinRammler
        # takes 'd' (no 'lambda' backwards-compat) and there is no separate
        # massRosinRammler type — mass weighting IS Q=3.
        elif distribution.type == DPMDiameterDistribution.UNIFORM:
            return {
                'type': 'uniform',
                'Q': sizeExponentQ(distribution),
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
                'Q': sizeExponentQ(distribution),
                'min': self._helper.pFloatValue(distribution.minDiameter),
                'max': self._helper.pFloatValue(distribution.maxDiameter),
                'mu': self._helper.pFloatValue(distribution.meanDiameter),
                'sigma': self._helper.pFloatValue(distribution.stdDeviation)
            }
        elif distribution.type in (DPMDiameterDistribution.MULTI_FIXED_VALUE,
                                   DPMDiameterDistribution.TABULATED_CUMULATIVE,
                                   DPMDiameterDistribution.MULTI_NORMAL):
            return self._constructTabulatedFamily(distribution)
        raise ValueError(
            f"Injection size distribution '{distribution.type.value}' has no "
            f"OpenFOAM v13 writer.")

    def _constructTabulatedFamily(self, distribution: DiameterDistribution):
        # MA-064. multiFixedValue.C:65 `values` ((size weight) ...), normalised
        # by v13; tabulatedCumulative.C:67 `distribution` ((size cumulative) ...)
        # starting at 0 (.C:73-78); multiNormal.C:49,125-137 min, max and the
        # equal-length lists mu, sigma, strength (Q 0 as its header example).
        kind = distribution.type
        if kind == DPMDiameterDistribution.MULTI_NORMAL:
            rows = _parseDistributionColumns(distribution.generalTable, 3)
            if not rows:
                raise ValueError(
                    'Injection size distribution "Multi-Normal" has no '
                    '(mu sigma strength) rows; enter the table in the Injection dialog.')
            return {
                'type': 'multiNormal',
                'Q': sizeExponentQ(distribution),
                'min': self._helper.pFloatValue(distribution.minDiameter),
                'max': self._helper.pFloatValue(distribution.maxDiameter),
                'mu': [r[0] for r in rows],
                'sigma': [r[1] for r in rows],
                'strength': [r[2] for r in rows],
            }
        rows = _parseDistributionColumns(distribution.generalTable, 2)
        if not rows:
            raise ValueError(
                f'Injection size distribution "{kind.value}" has no (size value) rows; '
                'enter the table in the Injection dialog.')
        if kind == DPMDiameterDistribution.MULTI_FIXED_VALUE:
            return {'type': 'multiFixedValue', 'Q': sizeExponentQ(distribution), 'values': rows}
        if rows[0][1] != 0:
            raise ValueError('Injection size distribution "tabulatedCumulative" must start at a '
                             'cumulative value of 0 (tabulatedCumulative.C:73-78).')
        return {'type': 'tabulatedCumulative', 'Q': sizeExponentQ(distribution), 'distribution': rows}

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
        if not positions:
            # FA-A40-10: ManualInjection.C:43-53 reads the positions file
            # MUST_READ; an empty one is never written, so say so.
            from foamflow.openfoam.generation_report import GenerationReport
            GenerationReport.current().warn(
                'A point injection has no positions; '
                f'constant/{positionsFileName} is not written and OpenFOAM cannot start the cloud.')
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
        # AUD-105: readMassTotal (InjectionModel.C:53-60) is fatal on a steady cloud unless
        # nParticle is given, so a steady case always takes the nParticle form below.
        if mass_total > 0 and cloudTracksTransiently():
            return {
                'type': 'manualInjection',
                'massTotal': self._helper.pFloatValue(injection.massTotal),
                'uniformParcelSize': 'volume',
                'SOI': self._helper.pFloatValue(injection.injectionTime),
                'positionsFile': f'"{positionsFileName}"',
                'U0': self._helper.vectorValue(injection.particleVelocity)
            }

        # nParticle form (v13 granular/hopper): with parcelBasisType absent and
        # nParticle > 0 the InjectionModel ctor defaults uniformParcelSize to
        # nParticle (InjectionModel.C:518-529) and readMassTotal ignores any
        # mass (InjectionModel.C:41-52), so the tutorial writes only these
        # keys (WB-036/037/038/052/078).
        return {
            'type': 'manualInjection',
            'nParticle': self._helper.pFloatValue(injection.numberOfParticlesPerPoint),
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
            # PatchInjection.C:108-119: U0 is a vector, or a WORD naming the
            # carrier velocity field the parcels take (face value). There is
            # no velocityType keyword.
            'U0': (self._carrierVelocityName()
                   if injection.particleVelocity.type != DPMParticleVelocityType.CONSTANT
                   else self._helper.vectorValue(injection.particleVelocity.value)),
        }

    def _carrierVelocityName(self):
        if DPMModelManager.solverParticleType() == DPMParticleType.DENSE:
            cloud = self._cloud
            if cloud is None:
                clouds = DPMModelManager.properties().clouds
                cloud = clouds[0] if clouds else None
            phase = getattr(cloud, 'carrier_phase', None) or 'air'
            return f'U.{phase}'
        return 'U'

    def _constructConeInjection(self, injection: ConeInjection):
        # v13 has coneInjection, not coneNozzleInjection (WB-123; valid types
        # are listed by the run-time table). ConeInjection.C:36-171 reads
        # injectionMethod point|disc, dInner/dOuter (disc and
        # flowRateAndDischarge), flowType, Umag | Pinj | Cd, position,
        # direction, thetaInner, thetaOuter. There is no swirl entry.
        data = {
            'type': 'coneInjection',
            'injectionMethod': injection.injectorType.value,
            'flowType': ('constantVelocity' if injection.particleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED
                         else 'pressureDrivenVelocity' if injection.particleSpeed == DPMParticleSpeed.FROM_PRESSURE
                         else 'flowRateAndDischarge'),
            'dInner': float(self._helper.pFloatValue(injection.innerRadius)) * 2,
            'dOuter': float(self._helper.pFloatValue(injection.outerRadius)) * 2,
            'thetaInner': self._helper.function1ScalarValue(injection.innerConeAngle),
            'thetaOuter': self._helper.function1ScalarValue(injection.outerConeAngle),
            'position': self._helper.function1VectorValue(injection.position),
            'direction': self._helper.function1VectorValue(injection.axis),
        }
        if injection.particleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED:
            data['Umag'] = ('constant', self._helper.pFloatValue(injection.injectionSpeed))
        elif injection.particleSpeed == DPMParticleSpeed.FROM_PRESSURE:
            data['Pinj'] = self._helper.function1ScalarValue(injection.injectorPressure)
        else:
            data['Cd'] = self._helper.function1ScalarValue(injection.dischargeCoeff)
        return data

    # simpleCone removed (T9 R1): v13 has no simpleCone; Cone writes the same coneInjection













    def _constructPatchFlowRateInjection(self, injection):
        # PatchFlowRateInjection.C:43-75: phi / rho name the carrier fields
        # (default phi / rho); exactly one of concentration (= volumeRatio),
        # volumeRatio and massRatio is the injected ratio; parcelConcentration
        # is required. InjectionModel.C:139 flowRateProfile (Function1, MA-060).
        # AUD-104: the ratio and parcelConcentration are two inputs (nParcelsToInject
        # multiplies them, .C:186-200); the ratio is numberDensity, as before.
        value = self._helper.pFloatValue(injection.numberDensity)
        ratio = getattr(injection, 'ratioKind', '') or 'concentration'
        data = {
            'type': 'patchFlowRateInjection',
            'patchName': BoundaryDB.getBoundaryName(injection.bcid),
            'U0': self._helper.vectorValue(injection.particleVelocity.value),
            ratio: value,
            'parcelConcentration': self._helper.pFloatValue(
                injection.parcelConcentration),
        }
        for attr, key in (('phiName', 'phi'), ('rhoName', 'rho')):
            if getattr(injection, attr, ''):
                data[key] = getattr(injection, attr)
        profile = (getattr(injection, 'flowRateProfile', '') or '').strip()
        data['flowRateProfile'] = Unparsed(profile) if profile else ('constant', 1)
        return data

    def _constructCellZoneInjection(self, injection):
        return {
            'type': 'cellZoneInjection',
            'cellZone': injection.cellZone,
            'numberDensity': self._helper.pFloatValue(injection.numberDensity),
            'U0': self._helper.vectorValue(injection.particleVelocity.value),
        }

    def _constructFieldActivatedInjection(self, fa):
        """SMC-058. FieldActivatedInjection.C:41-79: factor, referenceField,
        thresholdField, positionsFile (constant/<name>, MUST_READ), parcelsPerInjector,
        U0 and sizeDistribution are plain lookups; massTotal is InjectionModel.C:63
        (steady state is fatal, :53-60), uniformParcelSize InjectionModel.C:529, SOI :553.
        None has a default, so a blank one raises instead of being invented."""
        if not cloudTracksTransiently():
            raise ValueError('fieldActivatedInjection needs a transient case whose time scheme is not steadyState or localEuler: its massTotal is '
                             'fatal on a steady-state cloud in OpenFOAM v13 (InjectionModel.C:53-60).')
        required = (('referenceField', fa.referenceField), ('thresholdField', fa.thresholdField),
                    ('factor', fa.factor), ('parcelsPerInjector', fa.parcelsPerInjector),
                    ('massTotal', fa.massTotal), ('positions', fa.positions))
        blank = [n for n, v in required if not str(v or '').strip()]
        if blank:
            raise ValueError('fieldActivatedInjection needs a value for: ' + ', '.join(blank)
                             + ' (OpenFOAM v13 has no default for them).')
        positions = [self._parseTriple(line, 'a position')
                     for line in str(fa.positions).splitlines() if line.strip()]
        name = (f'{self._cloud.name}FieldActivatedPositions' if self._cloud is not None
                else 'fieldActivatedPositions')
        DictionaryFile(self._casePath, self._header['location'], name, DataClass.CLASS_VECTOR_FIELD,
                       data=positions).write()
        return {
            'type': 'fieldActivatedInjection',
            'factor': float(fa.factor),
            'referenceField': fa.referenceField.strip(),
            'thresholdField': fa.thresholdField.strip(),
            'positionsFile': f'"{name}"',
            'parcelsPerInjector': int(float(fa.parcelsPerInjector)),
            'massTotal': float(fa.massTotal),
            'uniformParcelSize': 'volume',
            'SOI': float(fa.soi or 0),
            'U0': self._parseTriple(fa.velocity, 'U0'),
        }

    @staticmethod
    def _parseTriple(text, what):
        parts = re.findall(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', str(text))
        if len(parts) != 3:
            raise ValueError(f'fieldActivatedInjection: {what} must be three numbers "x y z", got "{text}".')
        return [float(v) for v in parts]

    def _constructInjections(self, injections: list[Injection]):
        data = {}

        for injection in injections:
            itype = injection.type
            inj = injection.injector
            # Explicit per-type dispatch. Previously PATCH_FLOW_RATE
            # / CELL_ZONE silently fell through to coneNozzleInjection.
            if itype == DPMInjectionType.POINT:
                entry = self._constructManualInjection(inj.pointInjection)
            elif itype == DPMInjectionType.SURFACE:
                entry = self._constructPatchInjection(inj.surfaceInjection)
                entry.update(self._constructFlowRate(inj.flowRate))
            elif itype == DPMInjectionType.CONE:
                entry = self._constructConeInjection(inj.coneInjection)
                entry.update(self._constructFlowRate(inj.flowRate))
                if entry.get('flowType') == 'flowRateAndDischarge':
                    # AUD-101: nParticle turns massFlowRate into NaN (InjectionModel.C:95-107),
                    # so Umag = massFlowRate/(rho Cd A) is NaN and Cd = 0 divides by zero.
                    if entry.get('uniformParcelSize') == 'nParticle':
                        raise ValueError(
                            f"Injection '{injection.name}': Particle Speed \"from Discharge Coeff\" needs "
                            'the Particle Volume flow rate (a mass flow rate), not Particle Count.')
                    cd = entry.get('Cd')
                    if isinstance(cd, (tuple, list)) and len(cd) == 2 and cd[0] == 'constant':
                        try:
                            bad = float(cd[1]) <= 0
                        except (TypeError, ValueError):
                            bad = False
                        if bad:
                            raise ValueError(f"Injection '{injection.name}': the discharge coefficient "
                                             'must be greater than 0.')



            elif itype == DPMInjectionType.PATCH_FLOW_RATE:
                entry = self._constructPatchFlowRateInjection(inj.patchFlowRateInjection)
                entry.update(self._constructInjectionTiming(inj.flowRate, duration=True))
            elif itype == DPMInjectionType.CELL_ZONE:
                entry = self._constructCellZoneInjection(inj.cellZoneInjection)
                entry.update(self._constructInjectionTiming(inj.flowRate, massTotal=True))
            elif itype == DPMInjectionType.FIELD_ACTIVATED:
                entry = self._constructFieldActivatedInjection(inj.fieldActivatedInjection)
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
                    f"patchFlowRate, cellZone, fieldActivated, lookupTable).")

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
            # makeParcelInjectionModels.H:49 registers momentumLookupTableInjection for
            # the momentum / colliding / MPPIC clouds; there is no "kinematic" type and
            # the spray table registers none (AUD-103).
            'cloud': 'momentumLookupTableInjection',
            'collidingCloud': 'momentumLookupTableInjection',
            'MPPICCloud': 'momentumLookupTableInjection',
            'thermoCloud': 'thermoLookupTableInjection',
            'reactingCloud': 'reactingLookupTableInjection',
            'reactingMultiphaseCloud': 'reactingMultiphaseLookupTableInjection',
        }
        cloud_type = getattr(self, '_resolvedCloudType', None) or 'reactingCloud'
        if cloud_type == 'sprayCloud':
            raise ValueError('Lookup Table injection is not available for a sprayCloud '
                             '(OpenFOAM v13 registers no lookup-table injection for spray parcels).')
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

        for bcid, name, ptype in self._db.getBoundaryConditions(self._rname):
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
            mixMid = _cloudCarrierMid(self._rname)  # FF-0875: the carrier phase's species (VoFClouds)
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
            from foamflow.openfoam.constant.material_extras import builtinSolidClass  # GAP-V02-17..19
            return builtinSolidClass(CoreDBReader(), MaterialDB.getXPath(mid)) or MaterialDB.getOpenfoamName(mid)
        try:
            formula = MaterialDB.getChemicalFormula(mid)
        except (LookupError, ValueError, TypeError):
            return MaterialDB.getOpenfoamName(mid)
        return (self._fluidFormulaToSpecie().get(formula, MaterialDB.getOpenfoamName(mid)) if (self._fluidFormulaToSpecie() or MaterialDB.getPhase(mid) != Phase.LIQUID) else (__import__('foamflow.openfoam.constant.thermophysical_properties', fromlist=['x']).pureCarrierLiquidName(mid) or MaterialDB.getOpenfoamName(mid)))  # T8-S5 P4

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
            # AUD-112: no rounding. phaseProperties.C:123 / SingleMixtureFraction.C:112
            # require the fractions to total 1 within small (1e-15); six decimals give
            # 0.333333 x 3 = 0.999999 and abort the cloud.
            return {k: v / total for k, v in d.items()} if total > 0 else {}

        # Single-phase reacting clouds (e.g. verticalChannel's evaporating-droplet
        # reactingCloud — liquid only) use the `singlePhaseMixture` composition
        # model; only genuinely multiphase clouds (coal: gas+liquid+solid) use
        # `singleMixtureFraction`. Emitting the multiphase model for a one-phase
        # cloud aborts the solver ("Unknown composition model type
        # singleMixtureFraction. Valid: none, singlePhaseMixture").
        active_phases = [p for p in ('gas', 'liquid', 'solid') if totals[p] > 0]
        if len(active_phases) == 1 and getattr(self, '_resolvedCloudType', None) != 'reactingMultiphaseCloud':  # SP-010: reactingMultiphaseCloud registers only none/singleMixtureFraction (makeReactingMultiphaseParcelCompositionModels.H:39-40)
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
                'YGasTot0': totals['gas'] / grand,
                'YLiquidTot0': totals['liquid'] / grand,
                'YSolidTot0': totals['solid'] / grand,
            }
        }

    # MA-063: cloudSolution.C:116-120 (maxTrackTime), 139-143 (sourceTerms
    # resetOnStartup); integrationSchemes is read for "U" (MomentumCloud.C:83)
    # and "T" (ThermoCloud.C:59) only, Euler | analytical (parcel/integrationScheme).
    _INTEGRATION_SCHEMES = ('Euler', 'analytical')

    @staticmethod
    def _cloudPhysical(cloud) -> dict:
        pp = getattr(cloud, 'physical_properties', None)
        return pp if isinstance(pp, dict) else {}

    def _solutionMaxTrackTime(self, cloud) -> float:
        try:
            value = float(self._cloudPhysical(cloud).get('maxTrackTime', 5.0))
        except (TypeError, ValueError):
            return 5.0
        return value if value > 0 else 5.0

    def _integrationSchemeFor(self, cloud, variable, fallback):
        chosen = self._cloudPhysical(cloud).get('integrationScheme' + variable)
        return chosen if chosen in self._INTEGRATION_SCHEMES else fallback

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
        _ctype = getattr(self, '_resolvedCloudType', None)
        if _ctype and family in _FAMILY_CLOUD_TYPES and _ctype not in _FAMILY_CLOUD_TYPES[family]:
            return  # FA-A18-7: the v13 cloud class never constructs this family

        from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
        opt = next((o for o in LagrangianRegistry().get_model_options(family)
                    if o.get('keyword') == keyword), None)

        self._data['subModels'][self._SUBMODEL_KEY[family]] = keyword
        if not opt or not opt.get('coeffBlock'):
            return

        coeffs_in = _coeffDict(lm.get(family + 'Coeffs'))
        # SMC-054: a `required` coefficient has no v13 default; never invent one.
        absent = [c for c, ci in (opt.get('coefficients') or {}).items()
                  if ci.get('required') and str(coeffs_in.get(c) if coeffs_in.get(c) is not None else '').strip() == '']
        if absent:
            raise ValueError(f"{keyword} needs a value for {', '.join(absent)} "
                             f"(OpenFOAM v13 has no default for them).")
        block = {}
        for cname, cinfo in (opt.get('coefficients') or {}).items():
            out = cinfo.get('outputName')
            if not out:
                continue  # input-only (e.g. volatileA0) — feeds a derived list below
            if cinfo.get('optional') and str(coeffs_in.get(cname) if coeffs_in.get(cname) is not None else '').strip() == '':
                continue  # SMC-054: v13 readIfPresent / lookupOrDefault key, written only when given
            block[out] = self._coerceCoeff(cinfo.get('type'), coeffs_in.get(cname, cinfo.get('default')))

        # Derived species lists — reuse the authored parcel composition.
        if keyword == 'constantRateDevolatilisation':
            a0 = self._coerceCoeff('float', coeffs_in.get('volatileA0', 12))
            gas = self._compositionSpecies(cloud, Phase.GAS)
            if not gas:  # FA-RP2-5: ConstantRateDevolatilisation.C:38 looks volatileData up
                raise ValueError('constantRateDevolatilisation needs at least one gas specie '
                                 'in the parcel composition (volatileData).')
            block['volatileData'] = [[s, a0] for s in gas]
        elif keyword == 'singleKineticRateDevolatilisation':
            # SMC-054: SingleKineticRateDevolatilisation.H:45-49 volatileData
            # ((specie A1 E) ...); an empty list is fatal (.C:44-47).
            a1 = self._coerceCoeff('float', coeffs_in.get('volatileA1', 12))
            e_act = self._coerceCoeff('float', coeffs_in.get('volatileE', 0.5))
            gas = self._compositionSpecies(cloud, Phase.GAS)
            if not gas:
                raise ValueError('singleKineticRateDevolatilisation needs at least one gas specie '
                                 'in the parcel composition (volatileData).')
            block['volatileData'] = [[s, a1, e_act] for s in gas]
        elif keyword in ('liquidEvaporation', 'liquidEvaporationBoil'):
            liquids = self._compositionSpecies(cloud, Phase.LIQUID) or self._cloudRefLiquids(cloud)
            if liquids:
                block['activeLiquids'] = liquids

        self._data['subModels'][opt['coeffBlock']] = block

    def _cloudRefLiquids(self, cloud):
        """LWB-030 / WB-174 (t161 filter, t168 verticalChannelLTS): a droplet
        cloud whose parcel is one liquid material (Material Ref waterLiquid,
        composition table left empty as the DPM dialog hint says) lost
        activeLiquids and foamRun stopped: v13 LiquidEvaporation.C:82 reads it
        with a plain lookup. With no liquid in the composition table, the
        parcel's own liquid Material Ref is the active liquid."""
        ref = getattr(cloud, 'material_ref', None)
        if not ref or ref == '0':
            return []
        try:
            mid = _cloudMaterialMid(ref)
            if MaterialDB.getPhase(mid) == Phase.LIQUID:
                return [self._resolveSpecieName(mid)]
        except (LookupError, ValueError, TypeError):
            pass
        return []

    def _buildReactingSubmodels(self, properties):
        solid = {}
        liquid = {}
        composition = list(getattr(properties.droplet, 'composition', None) or [])
        for material in composition:
            phase = MaterialDB.getPhase(material.mid)
            fraction = float(material.composition)
            if phase == Phase.SOLID:
                solid[self._resolveSpecieName(material.mid)] = fraction  # GAP-V02-17..19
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

    def _cloudFunctions(self, properties) -> dict:
        """`cloudFunctions` as written: the DPM dialog's two Post-Processing
        boxes applied over the time-mode default above (FF-0017).

        The default stands only while the project has stored no choice
        (attribute None); a stored choice decides in both directions. Both
        types are v13 cloud functions -- makeParcelCloudFunctionObjects.H
        registers ParticleTracks and SizeDistribution -- and every keyword
        below is one their constructors look up with no default.
        """
        functions = dict(self._buildCloudFunctions())
        tracks = getattr(properties, 'post_particle_tracks', None)
        if tracks is True and 'particleTracks1' not in functions:
            functions['particleTracks1'] = {
                'type': 'particleTracks',
                'trackInterval': '5',
                'maxSamples': '1000000',
                'resetOnWrite': 'yes'
            }
        elif tracks is False:
            functions.pop('particleTracks1', None)
        if getattr(properties, 'post_size_distribution', None):
            functions['sizeDistribution1'] = {
                'type': 'sizeDistribution',
                'nPoints': '40',
                'setFormat': 'raw'
            }
        return functions

    # ── The cloud's own DPM-dialog settings (round-2 fix wave 2, package L) ──
    # Applied by build() after the base dictionary is assembled; each reads one
    # group of keys from the cloud's physicalProperties / lagrangianModels blob
    # and leaves the former output when the key is unset.
    def _applyCloudSettings(self, cloud, properties):
        data = self._data
        self._writeSourceTermSchemes(data, cloud, properties)
        self._writeCollisionCoeffs(data, cloud)
        self._writeWallLocalModel(data, cloud)
        self._writeGravityForce(data, cloud)
        self._writeCellValueAndPacking(data, cloud)
        self._writeConstantProperties(data, cloud)
        self._writeCpuLoad(data, cloud)
        self._writeExtraCloudFunctions(data, cloud)
        self._writePatchInteractions(data, cloud)
        self._writeSprayModels(data, cloud)
        self._writeFilmModel(data, cloud)
        self._writeStochasticCollision(data, cloud)
        self._writeExtraParticleForces(data, cloud)
        self._writeManualInjectionBounds(data, cloud)
        self._writeParticleStressModel(data, cloud)
        self._writeLocalInteractionWriteFields(data, cloud)

    # GG-517..521/524/525, GG-691: solution.sourceTerms.schemes.
    # cloudSolution.C:146-173 reads every entry of `schemes` by name (toc) and
    # accepts `explicit` or `semiImplicit` (anything else is fatal), followed by
    # the relaxation coefficient. The scheme is the cloud's choice (DPM dialog,
    # Tracking & Numerics, physicalProperties sourceTermsScheme) -- the coal
    # cloud of simplifiedSiwek and verticalChannelLTS use semiImplicit. A
    # thermoCloud carries no mass or specie source, so it lists only U, h and
    # radiation (simplifiedSiwek limestoneCloudProperties). Dense clouds keep
    # their mandatory U semiImplicit 1.
    _SOURCE_SCHEME_KINDS = ('explicit', 'semiImplicit')

    def _writeSourceTermSchemes(self, data, cloud, properties):
        terms = data.get('solution', {}).get('sourceTerms')
        if not (isinstance(terms, dict) and isinstance(terms.get('schemes'), dict)):
            return
        schemes = dict(terms['schemes'])
        if data.get('type') == 'thermoCloud':
            for key in ('rho', 'Yi'):
                schemes.pop(key, None)
        pp = getattr(cloud, 'physical_properties', None) or {}
        kind = str(pp.get('sourceTermsScheme') or '').strip()
        if kind in self._SOURCE_SCHEME_KINDS:
            coeff = str(pp.get('sourceTermsCoeff') or '1').strip() or '1'
            schemes = {k: f'{kind} {coeff}' for k in schemes}
        terms['schemes'] = schemes

    # GG-124 / GG-125: DEM pair and wall spring-slider-dashpot coefficients.
    # PairSpringSliderDashpot.C:93-111 and WallSpringSliderDashpot.C:171-194
    # look up alpha, b, mu (and the wall model's own youngsModulus /
    # poissonsRatio) with no default, and the two models take DIFFERENT values
    # in every v13 DEM tutorial (Goldschmidt: pair alpha 0.02 / wall alpha
    # 0.01, wall mu 0.09, wall poissonsRatio 0.23). Each is the cloud's own
    # entry when set (pairAlpha, pairB, pairMu, wallAlpha, wallB, wallMu,
    # wallYoungsModulus, wallPoissonsRatio); unset keeps alpha 0.9, b 1.5 and
    # the particle's friction / elastic constants.
    _PAIR_KEYS = (('pairAlpha', 'alpha'), ('pairB', 'b'), ('pairMu', 'mu'))
    _WALL_KEYS = (('wallAlpha', 'alpha'), ('wallB', 'b'), ('wallMu', 'mu'),
                  ('wallYoungsModulus', 'youngsModulus'), ('wallPoissonsRatio', 'poissonsRatio'))

    @staticmethod
    def _setIfGiven(block: dict, pp: dict, pairs) -> None:
        for src, dst in pairs:
            value = pp.get(src)
            if value is not None and str(value).strip() != '':
                block[dst] = str(value).strip()

    def _writeCollisionCoeffs(self, data, cloud):
        coeffs = data.get('subModels', {}).get('pairCollisionCoeffs')
        if not isinstance(coeffs, dict):
            return
        pp = cloud.physical_properties or {}
        # FA-A18-8: PairCollision.C:552 reads maxInteractionDistance with no
        # default; contacts beyond it are missed (hopper tutorials: 0.006). A
        # stored value wins; otherwise the largest injected diameter, when it
        # exceeds the former 0.0025.
        _mid = self._given(pp, 'maxInteractionDistance')
        if _mid is not None:
            coeffs['maxInteractionDistance'] = _mid
        else:
            _dmax = _largestInjectedDiameter(data)
            try:
                _cur = float(coeffs.get('maxInteractionDistance', 0) or 0)
            except (TypeError, ValueError):
                _cur = 0.0
            if _dmax is not None and _dmax > _cur:
                coeffs['maxInteractionDistance'] = _dmax
        if isinstance(coeffs.get('pairSpringSliderDashpotCoeffs'), dict):
            self._setIfGiven(coeffs['pairSpringSliderDashpotCoeffs'], pp, self._PAIR_KEYS)
        if isinstance(coeffs.get('wallSpringSliderDashpotCoeffs'), dict):
            self._setIfGiven(coeffs['wallSpringSliderDashpotCoeffs'], pp, self._WALL_KEYS)

    # ── v13 source gaps (round-2 fix wave 5, package GCLD) ──────────────────
    # Each reads one group of keys from the cloud's physicalProperties /
    # lagrangianModels blob (same pattern as the wave-2 rows above) and leaves
    # the former output when the key is unset.
    @staticmethod
    def _given(pp, key):
        value = pp.get(key)
        text = '' if value is None else str(value).strip()
        return text or None

    @staticmethod
    def _isOn(value) -> bool:
        return str(value).strip().lower() in ('true', 'yes', 'on', '1')

    def _requireKeys(self, pp, what, pairs):
        """{coefficient: value} for the (key, coefficient) pairs; a missing one is
        fatal in v13 (plain lookup, no default), so refuse it here."""
        values, missing = {}, []
        for key, coeff in pairs:
            value = self._given(pp, key)
            if value is None:
                missing.append(coeff)
            else:
                values[coeff] = value
        if missing:
            raise ValueError(f'{what} needs {", ".join(missing)}; enter it in the DPM dialog.')
        return values

    # SMC-052: wallModel wallLocalSpringSliderDashpot (hopperEmptying,
    # hopperInitialState). WallLocalSpringSliderDashpot.C:197-200 reads
    # collisionResolutionSteps and useEquivalentSize; :244 takes the sub-dict
    # named after each wall patch; :249-264 read poissonsRatio, youngsModulus,
    # alpha, b, mu, cohesionEnergyDensity from it with no default. A patch not
    # listed in pp 'wallLocalPatches' ("patch:E:nu:alpha:b:mu[:cohesion];...")
    # takes the DEM Wall values (the wallSpringSliderDashpot ones).
    _WALL_LOCAL_KEYS = ('youngsModulus', 'poissonsRatio', 'alpha', 'b', 'mu', 'cohesionEnergyDensity')

    def _writeWallLocalModel(self, data, cloud):
        coeffs = data.get('subModels', {}).get('pairCollisionCoeffs')
        pp = cloud.physical_properties or {}
        if not isinstance(coeffs, dict) or self._given(pp, 'wallModel') != 'wallLocalSpringSliderDashpot':
            return
        base = dict(coeffs.get('wallSpringSliderDashpotCoeffs') or {})
        defaults = {k: base.get(k, 0 if k == 'cohesionEnergyDensity' else None) for k in self._WALL_LOCAL_KEYS}
        listed = {}
        for part in str(self._given(pp, 'wallLocalPatches') or '').split(';'):
            name, _, rest = part.partition(':')
            if name.strip():
                listed[name.strip()] = [f.strip() for f in rest.split(':')]
        # WallLocalSpringSliderDashpot.C:240-264 takes subDict(<patch>) for EVERY wall
        # patch, so a patch the user did not list still needs its block (DEM Wall values).
        patches = list(listed)
        patches += [name for _bcid, name, ptype in self._db.getBoundaryConditions(self._rname)
                    if str(ptype).strip().lower() == 'wall' and name not in listed]
        if not patches:
            raise ValueError('wallLocalSpringSliderDashpot needs at least one wall patch '
                             '(none in this region, none listed in DEM Local Wall Patches).')
        block = {
            'useEquivalentSize': base.get('useEquivalentSize', 'no'),
            'collisionResolutionSteps': base.get('collisionResolutionSteps', 12),
        }
        for patch in patches:
            given = listed.get(patch, [])
            entry = {}
            for i, key in enumerate(self._WALL_LOCAL_KEYS):
                entry[key] = given[i] if i < len(given) and given[i] else defaults[key]
            block[patch] = entry
        rebuilt = {}
        for key, value in coeffs.items():
            if key == 'wallSpringSliderDashpotCoeffs':
                continue
            rebuilt[key] = 'wallLocalSpringSliderDashpot' if key == 'wallModel' else value
            if key == 'wallModel':
                rebuilt['wallLocalSpringSliderDashpotCoeffs'] = block
        coeffs.clear()
        coeffs.update(rebuilt)

    # SMC-053: surfaceFilmModel cloudFilmTransfer (multiRegion/film cylinder,
    # splashPanel). CloudFilmTransfer.C:575 reads interactionType (absorb |
    # bounce | splashBai; no default), :590-597 deltaWet, Adry, Awet, Cf (no
    # default), splashParcelType (default -1), parcelsPerSplash (default 2),
    # all for splashBai only.
    def _writeFilmModel(self, data, cloud):
        pp = cloud.physical_properties or {}
        sub = data.get('subModels')
        if not isinstance(sub, dict) or self._given(pp, 'surfaceFilmModel') != 'cloudFilmTransfer':
            return
        ctype = getattr(self, '_resolvedCloudType', None) or 'cloud'
        if ctype not in CLOUD_FILM_TRANSFER_CLOUDS:   # FA-A18-6
            raise ValueError(
                f'Cloud "{getattr(cloud, "name", "")}": Surface Film Model cloudFilmTransfer does not exist '
                f'for a {ctype} in OpenFOAM 13. Set it to (default) in the Discrete Phase dialog.')
        # AUD-031: cloudFilmTransfer is registered by libfilmCloudTransfer.so only; a
        # case without it dies with "Unknown surface film model type cloudFilmTransfer"
        # (run-checked on the multiRegion/film/cylinder tutorial with its libs line removed).
        libs = list(data.get('libs') or [])
        if '"libfilmCloudTransfer.so"' not in libs:
            libs.append('"libfilmCloudTransfer.so"')
        data['libs'] = libs
        kind = self._given(pp, 'filmInteractionType') or 'absorb'
        coeffs = {'interactionType': kind}
        if kind == 'splashBai':
            coeffs.update(self._requireKeys(pp, 'cloudFilmTransfer splashBai', (
                ('filmDeltaWet', 'deltaWet'), ('filmAdry', 'Adry'), ('filmAwet', 'Awet'), ('filmCf', 'Cf'))))
            for key, coeff in (('filmSplashParcelType', 'splashParcelType'),
                               ('filmParcelsPerSplash', 'parcelsPerSplash')):
                if self._given(pp, key) is not None:
                    coeffs[coeff] = self._given(pp, key)
            order = ('interactionType', 'deltaWet', 'splashParcelType', 'parcelsPerSplash', 'Adry', 'Awet', 'Cf')
            coeffs = {k: coeffs[k] for k in order if k in coeffs}
        sub['surfaceFilmModel'] = 'cloudFilmTransfer'
        sub['cloudFilmTransferCoeffs'] = coeffs

    # SMC-055: stochasticCollisionModel. TypeName ORourke / trajectory /
    # suppressionCollision (ORourkeCollision.H:92, TrajectoryCollision.H:84,
    # SuppressionCollision.H:71); coefficients in <type>Coeffs:
    # ORourkeCollision.C:304 coalescence, TrajectoryCollision.C:141-142 cSpace
    # and cTime (no default), SuppressionCollision.C:43-46 suppressionCloud
    # (no default) and suppressedParcelType (default -1).
    def _writeStochasticCollision(self, data, cloud):
        pp = cloud.physical_properties or {}
        sub = data.get('subModels')
        model = self._given(pp, 'stochasticCollisionModel')
        if not isinstance(sub, dict) or model not in ('ORourke', 'trajectory', 'suppressionCollision'):
            return
        ctype = getattr(self, '_resolvedCloudType', None) or 'cloud'
        if model not in STOCHASTIC_COLLISION_MODELS.get(ctype, ()):   # FA-A18-5
            raise ValueError(
                f'Cloud "{getattr(cloud, "name", "")}": Stochastic Collision Model {model} does not exist '
                f'for a {ctype} in OpenFOAM 13. Set it to (default) in the Discrete Phase dialog.')
        if model == 'ORourke':
            coeffs = {'coalescence': self._helper.boolValue(self._isOn(pp.get('collisionORourkeCoalescence', 'true')))}
        elif model == 'trajectory':
            coeffs = self._requireKeys(pp, 'trajectory collision', (
                ('collisionTrajectoryCSpace', 'cSpace'), ('collisionTrajectoryCTime', 'cTime')))
        else:
            coeffs = self._requireKeys(pp, 'suppressionCollision', (
                ('collisionSuppressionCloud', 'suppressionCloud'),))
            if self._given(pp, 'collisionSuppressedParcelType') is not None:
                coeffs['suppressedParcelType'] = self._given(pp, 'collisionSuppressedParcelType')
        sub['stochasticCollisionModel'] = model
        sub[model + 'Coeffs'] = coeffs

    # SMC-056: particle forces. ParamagneticForce.C:43,48 (HdotGradH name,
    # default HdotGradH; magneticSusceptibility, no default), ScaledForce.C:38,66
    # (forceType and factor, the wrapped force reads its own coefficients from
    # the same dictionary), NonInertialFrameForce.C:42-69 (four optional field
    # names; written only when changed from their defaults).
    _NON_INERTIAL_NAMES = (
        ('forceNonInertialLinearAcceleration', 'linearAccelerationName', 'linearAcceleration'),
        ('forceNonInertialAngularVelocity', 'angularVelocityName', 'angularVelocity'),
        ('forceNonInertialAngularAcceleration', 'angularAccelerationName', 'angularAcceleration'),
        ('forceNonInertialCentreOfRotation', 'centreOfRotationName', 'centreOfRotation'),
    )

    def _writeExtraParticleForces(self, data, cloud):
        forces = data.get('subModels', {}).get('particleForces')
        if not isinstance(forces, dict):
            return
        pp = cloud.physical_properties or {}
        susceptibility = self._given(pp, 'forceParamagneticSusceptibility')
        if susceptibility is not None:
            entry = {'magneticSusceptibility': susceptibility}
            field = self._given(pp, 'forceParamagneticHdotGradH')
            if field is not None and field != 'HdotGradH':
                entry['HdotGradH'] = field
            forces['paramagnetic'] = entry
        scaled = self._given(pp, 'forceScaledType')
        if scaled is not None:
            entry = self._requireKeys(pp, 'scaled force', (('forceScaledFactor', 'factor'),))
            forces['scaled'] = {'forceType': scaled, **entry}
        # Step E GAP-V07-7: virtualMass, Cvm plain lookup (VirtualMassForce.C:40,
        # TypeName VirtualMassForce.H:63). GAP-V07-6: BrownianMotion, lambda plain
        # lookup (BrownianMotionForce.C:46, TypeName .H:74), registered for the
        # thermo-derived clouds only (makeThermoParcelForces.H:41).
        cvm = self._given(pp, 'forceVirtualMassCvm')
        if cvm is not None:
            forces['virtualMass'] = {'Cvm': cvm}
        brownian = self._given(pp, 'forceBrownianLambda')
        if brownian is not None:
            if data.get('type') not in ('thermoCloud', 'reactingCloud', 'reactingMultiphaseCloud', 'sprayCloud'):
                raise ValueError('The BrownianMotion force exists only for thermo, reacting, '
                                 'reactingMultiphase and spray clouds; clear Brownian lambda or change the cloud type.')
            forces['BrownianMotion'] = {'lambda': brownian}
        if self._isOn((cloud.lagrangian_models or {}).get('nonInertialFrame', 'false')):
            entry = {}
            for key, name, default in self._NON_INERTIAL_NAMES:
                value = self._given(pp, key)
                if value is not None and value != default:
                    entry[name] = value
            forces['nonInertialFrame'] = entry or ''

    # SMC-058: ManualInjection.C:74 ignoreOutOfBounds (default false).
    def _writeManualInjectionBounds(self, data, cloud):
        pp = cloud.physical_properties or {}
        if not self._isOn(pp.get('manualIgnoreOutOfBounds', 'false')):
            return
        for entry in (data.get('subModels', {}).get('injectionModels') or {}).values():
            if isinstance(entry, dict) and entry.get('type') == 'manualInjection':
                entry['ignoreOutOfBounds'] = 'yes'

    # MA-059 (and the exponential model of SMC-058): MPPIC particleStressModel.
    # Lun.C:55-56 (e, eps), exponential.C:55-57 (preExp, expMax, g0), all with
    # no default, next to the base class's alphaPacked (ParticleStressModel.C:44).
    def _writeParticleStressModel(self, data, cloud):
        sub = data.get('subModels', {})
        pp = cloud.physical_properties or {}
        model = self._given(pp, 'particleStressModel')
        if model not in ('Lun', 'exponential') or not isinstance(sub.get('explicitCoeffs'), dict):
            return
        alphaPacked = sub['explicitCoeffs']['particleStressModel']['alphaPacked']
        if model == 'Lun':
            extra = {'e': self._given(pp, 'stressLunE') or pp.get('e', 0.9),
                     'eps': self._given(pp, 'stressLunEps') or pp.get('eps', 1e-7)}
        else:
            extra = self._requireKeys(pp, 'exponential particle stress model', (
                ('stressExpPreExp', 'preExp'), ('stressExpExpMax', 'expMax'), ('stressExpG0', 'g0')))
        stress = {'type': model, 'alphaPacked': alphaPacked, **extra}
        sub['explicitCoeffs']['particleStressModel'] = dict(stress)
        if isinstance(sub.get('implicitCoeffs'), dict):
            sub['implicitCoeffs']['particleStressModel'] = dict(stress)

    # MA-062: LocalInteraction.C:94 writeFields (default false).
    def _writeLocalInteractionWriteFields(self, data, cloud):
        coeffs = data.get('subModels', {}).get('localInteractionCoeffs')
        pp = cloud.physical_properties or {}
        if isinstance(coeffs, dict) and self._isOn(pp.get('localInteractionWriteFields', 'false')):
            coeffs['writeFields'] = 'yes'

    # GG-016 / GG-422: the gravity particle force. v13 registers it as the
    # particleForces entry `gravity` (makeParcelForces.H: GravityForce,
    # TypeName "gravity"; no coefficients). It was emitted only when a drag
    # model was also stored on the cloud; the DPM dialog's "Gravity Force on
    # Particles" box (lagrangianModels gravity) decides it for every cloud.
    def _writeGravityForce(self, data, cloud):
        value = (cloud.lagrangian_models or {}).get('gravity')
        forces = data.get('subModels', {}).get('particleForces')
        if value is None or not isinstance(forces, dict):
            return
        if str(value).strip().lower() in ('true', 'yes', 'on', '1'):
            forces['gravity'] = ''
        else:
            forces.pop('gravity', None)

    # GG-013 / GG-366: cellValueSourceCorrection (cloudSolution.C:131 looks it
    # up with no default) was always `true`; most dense tutorials and the
    # hopper / verticalChannelLTS clouds have it off. Now the cloud's setting.
    # GG-192: MPPIC packing. NoPacking.H:58 registers `none`; Explicit reads
    # only explicitCoeffs and Implicit implicitCoeffs (Implicit.C:62-65). With
    # no packing neither block is written (injectionChannel), explicit packing
    # writes only explicitCoeffs; implicit keeps both (cyclone, column).
    def _writeCellValueAndPacking(self, data, cloud):
        pp = cloud.physical_properties or {}
        value = pp.get('cellValueSourceCorrection')
        if value is not None and str(value).strip() != '':
            data['solution']['cellValueSourceCorrection'] = self._helper.boolValue(
                str(value).strip().lower() not in ('false', 'off', 'no', '0'))
        sub = data.get('subModels', {})
        packing = sub.get('packingModel')
        if packing == 'none':
            sub.pop('explicitCoeffs', None)
            sub.pop('implicitCoeffs', None)
        elif packing == 'explicit':
            sub.pop('implicitCoeffs', None)

    # GG-272 / GG-522: parcel constantProperties. rho0 / Cp0 came from the
    # cloud's material and T0 was always 300; aachenBomb's spray parcel is
    # 1000 / 4187 / 320. parcelTypeId is optional (MomentumParcelI.H:66,
    # default -1); simplifiedSiwek's limestone cloud sets 2. Each is the
    # cloud's own entry when set; unset keeps the former value.
    _CONSTANT_PROPERTY_KEYS = ('rho0', 'T0', 'Cp0', 'parcelTypeId')

    def _writeConstantProperties(self, data, cloud):
        const = data.get('constantProperties')
        if isinstance(const, dict):
            self._setIfGiven(const, cloud.physical_properties or {},
                             [(k, k) for k in self._CONSTANT_PROPERTY_KEYS])
            # Step E GAP-V07-2 / GAP-V07-3: SprayParcelI.H:58-59 sigma0, mu0
            # (demand-driven), sprayCloud only.
            if data.get('type') == 'sprayCloud':
                self._setIfGiven(const, cloud.physical_properties or {}, [('sigma0', 'sigma0'), ('mu0', 'mu0')])

    # GG-098: cpuLoad. MomentumCloud.C:301 reads it with lookupOrDefault
    # (false); true feeds the per-cell particle cost to the load balancer
    # (cyclone). Written only when the cloud's box is ticked.
    def _writeCpuLoad(self, data, cloud):
        value = str((cloud.physical_properties or {}).get('cpuLoad', '')).strip().lower()
        if value in ('true', 'yes', 'on', '1'):
            data['cpuLoad'] = 'true'
        else:
            data.pop('cpuLoad', None)

    # GG-193 / GG-423 / GG-693 / GG-746 / GG-747 / GG-748: cloud function
    # objects beyond particleTracks / sizeDistribution. All four are registered
    # by makeParcelCloudFunctionObjects.H:49-61; their constructors look up:
    #   patchPostProcessing  maxStoredParcels, patches (PatchPostProcessing.C:136,143)
    #   facePostProcessing   surfaceFormat, resetOnWrite, log, faceZones
    #                        (FacePostProcessing.C:249-259)
    #   volumeFraction       nothing;  massFlux  write (optional, Flux.C:96)
    # Values as in verticalChannel (patches (outlet), maxStoredParcels 100),
    # filter (facePostProcessing vtk / no / yes) and injectionChannel.
    @staticmethod
    def _wordList(text) -> list:
        return [w for w in re.split(r'[\s,;()]+', str(text or '')) if w]

    def _writeExtraCloudFunctions(self, data, cloud):
        pp = cloud.physical_properties or {}
        functions = data.setdefault('cloudFunctions', {})
        patches = self._wordList(pp.get('patchPostProcessingPatches'))
        if patches:
            functions['patchPostProcessing1'] = {
                'type': 'patchPostProcessing',
                'maxStoredParcels': str(pp.get('patchPostProcessingMaxStoredParcels') or '100').strip() or '100',
                'patches': patches,
            }
        zones = self._wordList(pp.get('facePostProcessingFaceZones'))
        if zones:
            functions['facePostProcessing1'] = {
                'type': 'facePostProcessing',
                'surfaceFormat': 'vtk',
                'resetOnWrite': 'no',
                'log': 'yes',
                'faceZones': zones,
            }
        for key, name, type_ in (('cloudFunctionVolumeFraction', 'volumeFraction1', 'volumeFraction'),
                                 ('cloudFunctionMassFlux', 'massFlux1', 'massFlux')):
            if str(pp.get(key, '')).strip().lower() in ('true', 'yes', 'on', '1'):
                functions[name] = {'type': type_}
        self._writeParticleErosion(functions, pp)
        self._writeParticleCollector(functions, pp)
        self._writeParticleTrapAndFluxes(functions, pp)

    # Step E GAP-V04-49..53: numberFlux / volumeFlux (Flux.C:96, as massFlux),
    # relativeVelocity (no keywords), particleTrap (ParticleTrap.C:42-46: alpha
    # default alpha, threshold plain lookup), patchCollisionDensity
    # (PatchCollisionDensity.C:121: minSpeed default -1). The keywords sit in the
    # entry itself (subModelBase.C:63 optionalSubDict).
    def _writeParticleTrapAndFluxes(self, functions, pp):
        for key, name, type_ in (('cloudFunctionNumberFlux', 'numberFlux1', 'numberFlux'),
                                 ('cloudFunctionVolumeFlux', 'volumeFlux1', 'volumeFlux'),
                                 ('cloudFunctionRelativeVelocity', 'relativeVelocity1', 'relativeVelocity')):
            if self._isOn(pp.get(key, '')):
                functions[name] = {'type': type_}
        if self._isOn(pp.get('cloudFunctionParticleTrap', '')):
            entry = {'type': 'particleTrap'}
            if self._given(pp, 'particleTrapAlpha') is not None:
                entry['alpha'] = self._given(pp, 'particleTrapAlpha')
            entry.update(self._requireKeys(pp, 'particleTrap', (('particleTrapThreshold', 'threshold'),)))
            functions['particleTrap1'] = entry
        if self._isOn(pp.get('cloudFunctionPatchCollisionDensity', '')):
            entry = {'type': 'patchCollisionDensity'}
            if self._given(pp, 'patchCollisionDensityMinSpeed') is not None:
                entry['minSpeed'] = self._given(pp, 'patchCollisionDensityMinSpeed')
            functions['patchCollisionDensity1'] = entry

    # Step E GAP-V07-22: ParticleErosion.C:79-84 (p plain lookup, psi / K
    # lookupOrDefault 2, patches word list).
    def _writeParticleErosion(self, functions, pp):
        patches = self._wordList(pp.get('particleErosionPatches'))
        if not patches:
            return
        entry = {'type': 'particleErosion', 'patches': patches}
        entry.update(self._requireKeys(pp, 'particleErosion', (('particleErosionP', 'p'),)))
        for key, coeff in (('particleErosionPsi', 'psi'), ('particleErosionK', 'K')):
            if self._given(pp, key) is not None:
                entry[coeff] = self._given(pp, key)
        functions['particleErosion1'] = entry

    @staticmethod
    def _numbers(text) -> list:
        return [float(n) for n in re.findall(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', str(text or ''))]

    def _vectorOf(self, pp, key, what):
        values = self._numbers(self._given(pp, key))
        if len(values) != 3:
            raise ValueError(f'particleCollector {what} needs three numbers (x y z); enter it in the DPM dialog.')
        return values

    # Step E GAP-V07-21: ParticleCollector.C:504-522 (parcelType default -1;
    # removeCollected, negateParcelsOppositeNormal, surfaceFormat, resetOnWrite,
    # log plain lookups), :529-566 (mode polygon -> polygons + normal;
    # concentricCircle -> normal + :152-162 origin, radius, nSector, refDir when
    # nSector > 1). surfaceFormat / resetOnWrite / log as splashPanel and the
    # facePostProcessing sibling (vtk / no / yes).
    def _writeParticleCollector(self, functions, pp):
        mode = self._given(pp, 'particleCollectorMode')
        if mode not in ('concentricCircle', 'polygon'):
            return
        entry = {'type': 'particleCollector', 'mode': mode}
        if mode == 'concentricCircle':
            entry['origin'] = self._vectorOf(pp, 'particleCollectorOrigin', 'origin')
            radius = self._numbers(self._given(pp, 'particleCollectorRadius'))
            if not radius:
                raise ValueError('particleCollector concentricCircle needs a radius list; enter it in the DPM dialog.')
            entry['radius'] = radius
            nSector = self._given(pp, 'particleCollectorNSector') or '1'
            if not re.fullmatch(r'[1-9]\d*', nSector):
                raise ValueError('particleCollector nSector must be a whole number >= 1.')
            entry['nSector'] = int(nSector)
            if int(nSector) > 1:
                entry['refDir'] = self._vectorOf(pp, 'particleCollectorRefDir', 'refDir')
        else:
            polygons = []
            for chunk in str(self._given(pp, 'particleCollectorPolygons') or '').split(';'):
                points = [self._numbers(pt) for pt in chunk.split(',') if pt.strip()]
                if not points:
                    continue
                if len(points) < 3 or any(len(pt) != 3 for pt in points):
                    raise ValueError('particleCollector polygon needs three or more "x y z" points per polygon.')
                polygons.append(points)
            if not polygons:
                raise ValueError('particleCollector polygon mode needs at least one polygon; '
                                 'enter it in the DPM dialog.')
            entry['polygons'] = polygons
        entry['normal'] = self._vectorOf(pp, 'particleCollectorNormal', 'normal')
        entry['negateParcelsOppositeNormal'] = self._helper.boolValue(
            self._isOn(pp.get('particleCollectorNegateOpposite', 'false')))
        entry['removeCollected'] = self._helper.boolValue(
            self._isOn(pp.get('particleCollectorRemoveCollected', 'false')))
        if self._given(pp, 'particleCollectorParcelType') is not None:
            entry['parcelType'] = self._given(pp, 'particleCollectorParcelType')
        entry.update({'surfaceFormat': 'vtk', 'resetOnWrite': 'no', 'log': 'yes'})
        functions['particleCollector1'] = entry

    # GG-424: per-patch interaction from the DPM dialog's Patch Interactions
    # table. pp 'patchInteractions' holds "patch:type;patch:type"; each named
    # patch's localInteraction entry is replaced. Keywords from
    # LocalInteraction.C:178-209 (type, e, mu); rebound keeps the boundary's
    # e/mu when it had them, else e 1 mu 0 (filter's walls).
    # WB-179: standardWallInteraction (StandardWallInteraction.C:40 type,
    # :65-66 e default 1, mu default 0), as parcelInBox; one rule for all walls.
    # GG-015 / GG-099: a rebound entry may carry its own coefficients,
    # "patch:rebound:e:mu" (LocalInteraction.C:208-209, e default 1, mu
    # default 0), as GoldschmidtMPPIC / cyclone on non-wall patches; and
    # patchInteractionModel none (NoInteraction.H:54), as hopperEmptying.
    PATCH_INTERACTION_TYPES = ('rebound', 'escape', 'stick', 'none')

    @classmethod
    def _patchInteractionParts(cls, text):
        for part in str(text or '').split(';'):
            name, _, rest = part.partition(':')
            fields = [f.strip() for f in rest.split(':')]
            if name.strip() and fields[0] in cls.PATCH_INTERACTION_TYPES:
                yield name.strip(), fields[0], fields[1:]

    @classmethod
    def patchInteractionMap(cls, text) -> dict:
        return {name: kind for name, kind, _ in cls._patchInteractionParts(text)}

    @classmethod
    def patchReboundCoeffs(cls, text) -> dict:
        """{patch: (e, mu)} for rebound entries that carry coefficients; a blank
        one is '' (the writer then keeps its default)."""
        return {name: tuple((extra + ['', ''])[:2]) for name, kind, extra in cls._patchInteractionParts(text)
                if kind == 'rebound' and any(extra[:2])}

    def _writePatchInteractions(self, data, cloud):
        pp = cloud.physical_properties or {}
        sub = data.get('subModels')
        if not isinstance(sub, dict):
            return
        if str(pp.get('patchInteractionModel', '')).strip() == 'none':
            sub['patchInteractionModel'] = 'none'
            sub.pop('localInteractionCoeffs', None)
            return
        if str(pp.get('patchInteractionModel', '')).strip() == 'rebound':
            # Step E GAP-V04-44: Rebound.C:38 UFactor, a plain lookup in
            # reboundCoeffs (subModelBase.C:63): no v13 default.
            sub['patchInteractionModel'] = 'rebound'
            sub.pop('localInteractionCoeffs', None)
            sub['reboundCoeffs'] = self._requireKeys(pp, 'patchInteractionModel rebound',
                                                     (('reboundUFactor', 'UFactor'),))
            return
        if str(pp.get('patchInteractionModel', '')).strip() == 'standardWallInteraction':
            coeffs = {'type': str(pp.get('standardWallInteractionType') or 'rebound').strip()}
            for key in ('e', 'mu'):
                value = str(pp.get('standardWallInteraction_' + key, '')).strip()
                if value:
                    coeffs[key] = value
            sub['patchInteractionModel'] = 'standardWallInteraction'
            sub.pop('localInteractionCoeffs', None)
            sub['standardWallInteractionCoeffs'] = coeffs
            return
        overrides = self.patchInteractionMap(pp.get('patchInteractions'))
        rebounds = self.patchReboundCoeffs(pp.get('patchInteractions'))
        patches = (sub.get('localInteractionCoeffs') or {}).get('patches')
        if not overrides or not isinstance(patches, list):
            return
        for i in range(0, len(patches) - 1, 2):
            name, entry = patches[i], patches[i + 1]
            kind = overrides.get(name) if isinstance(name, str) else None
            if kind is None:
                continue
            new = {**_constraintPatchType(self._rname, name), 'type': kind}  # GW.7 PF-37
            if kind == 'rebound':
                old = entry if isinstance(entry, dict) and entry.get('type') == 'rebound' else {}
                e, mu = rebounds.get(name, ('', ''))
                new['e'] = e or old.get('e', 1)
                new['mu'] = mu or old.get('mu', 0)
            patches[i + 1] = new

    # GG-270: spray breakup / atomisation chosen in the DPM dialog's breakup
    # and atomisation families (lagrangianModels breakupModel /
    # atomisationModel and their '<key>Coeffs'). Only ReitzDiwakar used to get a
    # coefficient block, and TABCoeffs (aachenBomb: Cmu 10 against the code's
    # 5, BreakupModel.C:73-85, read only when solveOscillationEq) never
    # appeared.
    _SPRAY_FAMILIES = (('breakup', 'breakupModel'), ('atomisation', 'atomisationModel'))
    _AACHENBOMB_TAB_COEFFS = {'y0': 0.0, 'yDot0': 0.0, 'Cmu': 10.0, 'Comega': 8.0, 'WeCrit': 12.0}

    def _writeSprayModels(self, data, cloud):
        if data.get('type') != 'sprayCloud':
            return
        sub = data.get('subModels')
        if not isinstance(sub, dict):
            return
        from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
        lm = cloud.lagrangian_models or {}
        for family, key in self._SPRAY_FAMILIES:
            keyword = lm.get(key)
            if not keyword:
                continue
            sub[key] = keyword
            opt = next((o for o in LagrangianRegistry().get_model_options(family)
                        if o.get('keyword') == keyword), None)
            if not opt or not opt.get('coeffBlock'):
                continue
            sub[opt['coeffBlock']] = sprayCoeffBlock(
                opt, keyword, _coeffDict(lm.get(key + 'Coeffs')), CloudProperties._coerceCoeff)
        breakup = sub.get('breakupModel')
        if breakup and breakup != 'none' and 'TABCoeffs' not in sub:
            sub['TABCoeffs'] = dict(self._AACHENBOMB_TAB_COEFFS)


def sprayCoeffBlock(opt, keyword, given, coerce, strict=True):
    """The <keyword>Coeffs dict for a spray breakup / atomisation registry option.
    ONE builder for the case writer and the DPM raw-preview (SMC-057), so they
    cannot drift. ETAB / SHF / LISA / blobsSheet coefficients are hard lookups with
    no v13 default (ETAB.C:45-47, SHF.C:38-57, LISAAtomisation.C:38-42,
    BlobsSheetAtomisation.C:38-39): `required`, never invented. strict=False (the
    preview) leaves a blank required key out instead of raising."""
    coefficients = opt.get('coefficients') or {}
    absent = [c for c, ci in coefficients.items()
              if ci.get('required') and str(given.get(c) if given.get(c) is not None else '').strip() == '']
    if absent and strict:
        raise ValueError(f"{keyword} needs a value for {', '.join(absent)} "
                         f"(OpenFOAM v13 has no default for them).")
    block = {}
    for cname, cinfo in coefficients.items():
        if cname in absent:
            continue
        value = given.get(cname)
        if value in (None, ''):
            value = cinfo.get('default')
        value = coerce(cinfo.get('type'), value)
        if cinfo.get('omitDefault') and value == coerce(cinfo.get('type'), cinfo.get('default')):
            continue  # a lookupOrDefault entry at its v13 default (BreakupModel.C:73-74 y0 / yDot0)
        block[cinfo.get('outputName') or cname] = value
    return block


def _parseDistributionColumns(text, columns: int) -> list:
    """Rows of `columns` floats from the dialog's table text (OpenFOAM list form
    or one row per line); [] when the numbers do not fill whole rows."""
    if not text:
        return []
    numbers = re.findall(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', str(text))
    values = [float(n) for n in numbers]
    if not values or len(values) % columns:
        return []
    return [values[i:i + columns] for i in range(0, len(values), columns)]


def _parseDistributionTable(text) -> list:
    """(size density) rows of a tabulated size PDF from the dialog's text:
    either the OpenFOAM list form `((d v) (d v))` or one `d v` pair per line
    (comma, tab or space separated). Returns [[d, v], ...] as floats."""
    if not text:
        return []
    numbers = re.findall(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', str(text))
    values = [float(n) for n in numbers]
    if len(values) < 4 or len(values) % 2:
        return []
    return [[values[i], values[i + 1]] for i in range(0, len(values), 2)]


def _coeffDict(value) -> dict:
    """A stored coefficient block as a dict. An empty block round-trips the
    DPM XML as None and older projects hold it as the string 'None'
    (WB-188/LWB-032); both mean 'no coefficients'."""
    if isinstance(value, dict):
        return dict(value)
    return {}


def _propertiesOfCloud(properties, cloud):
    """D-P2: ``properties`` as seen with ``cloud`` as its only cloud.

    The model's compatibility properties (numericalConditions, dense,
    denseCollisionModel) read clouds[0]; on this view they read ``cloud``,
    so each cloud file carries its own cloud's values. Unchanged when
    ``cloud`` is None or already the first cloud."""
    if cloud is None or (properties.clouds and properties.clouds[0] is cloud):
        return properties
    view = copy.copy(properties)
    view.clouds = [cloud]
    return view


def _cloudMaterialMid(ref: str) -> str:
    """A cloud's material_ref is a material id; projects saved by the DPM dialog
    before the W3-P7 fix hold the material NAME there. Resolve either to the id."""
    for mid, name, _type, _phase in MaterialDB.getMaterials():
        if ref == mid:
            return mid
    for mid, name, _type, _phase in MaterialDB.getMaterials():
        if ref == name:
            return mid
    return ref


# LWB-045 / WB-178 / GG-367: a cloud the user set to one-way coupling
# (couplingMode oneWayFunctionObject: no fvModels source, the cloud runs as a
# function object) must not claim `coupled true` -- the v13 parcelInBox /
# hopper tutorials ship `coupled false` for such a cloud; MomentumCloud reads
# solution.coupled to decide whether it accumulates carrier source terms.
# Appended so no register-cited line moves.
def _twoWayCoupled(cloud) -> bool:
    return getattr(cloud, 'coupling_mode', 'twoWayFvModel') != 'oneWayFunctionObject'


def _largestInjectedDiameter(data):
    """FA-A18-8: the largest diameter any injection's sizeDistribution can
    give (its `value` or `max`), or None when none is readable."""
    found = []

    def _walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ('value', 'max') and not isinstance(value, (dict, list, tuple)):
                    try:
                        found.append(float(value))
                    except (TypeError, ValueError):
                        pass
                else:
                    _walk(value)

    injections = (data or {}).get('subModels', {}).get('injectionModels') or {}
    if isinstance(injections, dict):
        for model in injections.values():
            if isinstance(model, dict):
                _walk(model.get('sizeDistribution'))
    return max(found) if found else None


# FA-A18-7. The v13 cloud classes that construct each thermal/reacting model
# family: ThermoCloud.C:36-43 (heatTransfer), ReactingCloud.C:35-40
# (phaseChange), ReactingMultiphaseCloud.C:36-47 (devolatilisation,
# surfaceReaction); sprayCloud derives from ReactingCloud (sprayCloud.H:51).
_FAMILY_CLOUD_TYPES = {
    'heatTransfer': {'thermoCloud', 'reactingCloud', 'sprayCloud', 'reactingMultiphaseCloud'},
    'phaseChange': {'reactingCloud', 'sprayCloud', 'reactingMultiphaseCloud'},
    'devolatilisation': {'reactingMultiphaseCloud'},
    'surfaceReaction': {'reactingMultiphaseCloud'},
}
_PARCEL_CLOUD_TYPES = {
    'kinematicParcel': 'cloud',
    'thermodynamicParcel': 'thermoCloud',
    'reactingParcel': 'reactingCloud',
    'sprayParcel': 'sprayCloud',
    'reactingMulticomponentParcel': 'reactingMultiphaseCloud',
}


def cloudConstructsFamily(parcel_type, family) -> bool:
    """True when the cloud a parcel type resolves to constructs *family*
    (families outside the gated four are always constructed)."""
    if family not in _FAMILY_CLOUD_TYPES:
        return True
    return _PARCEL_CLOUD_TYPES.get(parcel_type, 'cloud') in _FAMILY_CLOUD_TYPES[family]


# ---- Step 4 S2 phase 2 (owner Q3, a fault): v13 required dense coefficients have no FoamFlow default ----
# The dense block above writes youngsModulus 1e8, poissonsRatio 0.23 and mu 0.1 (DEM), alphaPacked 0.6,
# pSolid 10, beta 2, eps 1e-7, e 0.9 (MPPIC) and implicit pSolid / eps when the cloud stores none, while
# the DPM dialog showed 1e8, 0.3, 0.2, ... OpenFOAM 13 reads every one of them with no default:
#   WallSpringSliderDashpot.C:173 mu, :192 poissonsRatio, :194 youngsModulus;
#   PairSpringSliderDashpot.C:95 mu;
#   ParticleStressModel.C:44 alphaPacked; HarrisCrighton.C:55-57 pSolid, beta, eps;
#   TimeScaleModel.C:44-45 alphaPacked, e; absolute.C:49 e
#   (src/lagrangian/parcel/submodels/..., OpenFOAM-13 tag 20260212).
# So such a coefficient is blank and required: the dialog shows an absent one blank, models.dpm.save
# refuses a dense cloud whose model reads one that is blank or absent, and the writer refuses to
# generate it instead of writing a FoamFlow number. A coefficient of a model the cloud does not use is
# not required. Appended so no register-cited line moves.
_V13_DEM = (   # (cloud keys, the first given wins), dialog key, label, v13 entry, v13 source
    (('wallYoungsModulus', 'youngsModulus'), 'youngsModulus', "Young's Modulus", 'youngsModulus',
     'WallSpringSliderDashpot.C:194'),
    (('wallPoissonsRatio', 'poissonsRatio'), 'poissonsRatio', "Poisson's Ratio", 'poissonsRatio',
     'WallSpringSliderDashpot.C:192'),
    (('wallMu', 'frictionCoeff'), 'frictionCoeff', 'Friction Coefficient', 'mu', 'WallSpringSliderDashpot.C:173'),
    (('pairMu', 'frictionCoeff'), 'frictionCoeff', 'Friction Coefficient', 'mu', 'PairSpringSliderDashpot.C:95'),
)
_V13_MPPIC = {   # dialog key: (label, v13 entry, v13 source)
    'alphaPacked': ('Packed Volume Fraction', 'alphaPacked', 'ParticleStressModel.C:44, TimeScaleModel.C:44'),
    'pSolid': ('pSolid', 'pSolid', 'HarrisCrighton.C:55'),
    'beta': ('beta', 'beta', 'HarrisCrighton.C:56'),
    'eps': ('eps', 'eps', 'HarrisCrighton.C:57'),
    'e': ('Restitution e', 'e', 'TimeScaleModel.C:45, absolute.C:49'),
    'implicitPSolid': ('Implicit Packing pSolid', 'pSolid', 'HarrisCrighton.C:55'),
    'implicitEps': ('Implicit Packing eps', 'eps', 'HarrisCrighton.C:57'),
}


def _mppicUsed(pp: dict, dense) -> list:
    """The MPPIC coefficients the cloud's packing, damping, isotropy and correction models read."""
    packing = str(dense.packingModel).strip()
    timescale = str(dense.dampingModel).strip() == 'relaxation' or str(dense.isotropyModel).strip() == 'stochastic'
    correction = str(pp.get('correctionLimitingMethod') or 'absolute').strip() != 'none'
    # pSolid, beta and eps are HarrisCrighton's (HarrisCrighton.C:55-57); the Lun and
    # exponential stress models read their own entries (written by _writeParticleStressModel).
    harris = str(pp.get('particleStressModel') or 'HarrisCrighton').strip() not in ('Lun', 'exponential')
    used = []
    if packing in ('explicit', 'implicit') or timescale:
        used.append('alphaPacked')
    if packing == 'explicit' and harris:
        used += ['pSolid', 'beta', 'eps']
    if packing == 'implicit' and harris:
        used += ['implicitPSolid', 'beta', 'implicitEps']
    if timescale or packing == 'explicit' and correction:
        used.append('e')
    return used


def missingDenseCoefficients(properties, cloud) -> list:
    """[(dialog key, message)]: the dense coefficients ``cloud`` needs that it does not hold."""
    if cloud is None:
        return []
    view = _propertiesOfCloud(properties, cloud)
    if view.particleType != DPMParticleType.DENSE:
        return []
    pp = cloud.physical_properties or {}

    def given(key):
        value = pp.get(key)
        return value is not None and str(value).strip() != ''

    out, seen = [], set()
    model = view.denseCollisionModel
    if model == 'dem':
        for keys, key, label, entry, source in _demCoefficients(pp):     # GW.7 PF-7, module tail
            if not any(given(k) for k in keys) and key not in seen:
                seen.add(key)
                out.append((key, f'{label} is required by the DEM collision model: OpenFOAM 13 reads {entry} '
                                 f'with no default ({source}); enter it in the DPM dialog.'))
    elif model == 'mppic':
        for key in _mppicUsed(pp, view.dense):
            if not given(key) and key not in seen:
                seen.add(key)
                label, entry, source = _V13_MPPIC[key]
                out.append((key, f'{label} is required by the MPPIC model: OpenFOAM 13 reads {entry} with no '
                                 f'default ({source}); enter it in the DPM dialog.'))
    return out


_applyCloudSettingsWithFoamFlowDefaults = CloudProperties._applyCloudSettings


def _applyCloudSettingsRequiringV13Coefficients(self, cloud, properties):
    missing = missingDenseCoefficients(properties, cloud)
    if missing:
        raise ValueError(' '.join(message for _key, message in missing))
    return _applyCloudSettingsWithFoamFlowDefaults(self, cloud, properties)


_applyCloudSettingsRequiringV13Coefficients.__wrapped__ = _applyCloudSettingsWithFoamFlowDefaults
CloudProperties._applyCloudSettings = _applyCloudSettingsRequiringV13Coefficients



# ---- Step 4 S2 phase 3 (owner rule 2026-11-19: a value v13 reads with no default is blank and required) --
# The DEM spring-slider-dashpot coefficients and the Lun particle stress model's e and eps: OpenFOAM 13
# reads each with no default (the citations below); the writer wrote FoamFlow's own numbers (alpha 0.9,
# b 1.5, cohesionEnergyDensity 0, collisionResolutionSteps 12, useEquivalentSize no, volumeFactor 1, Lun e
# 0.9 / eps 1e-7) for a cloud that stores none. They are now the cloud's own entries; a dense cloud
# without one is refused by models.dpm.save and by the writer. Appended so no register-cited line moves.
_V13_DEM_SPRING = (   # (cloud key, label, v13 entry, v13 source, wall-local reads it per patch)
    ('pairAlpha', 'DEM Pair alpha', 'alpha', 'PairSpringSliderDashpot.C:93', False),
    ('pairB', 'DEM Pair b', 'b', 'PairSpringSliderDashpot.C:94', False),
    ('pairCohesionEnergyDensity', 'DEM Pair cohesionEnergyDensity', 'cohesionEnergyDensity',
     'PairSpringSliderDashpot.C:98', False),
    ('pairCollisionResolutionSteps', 'DEM Pair collisionResolutionSteps', 'collisionResolutionSteps',
     'PairSpringSliderDashpot.C:103', False),
    ('pairUseEquivalentSize', 'DEM Pair useEquivalentSize', 'useEquivalentSize',
     'PairSpringSliderDashpot.C:106', False),
    ('wallAlpha', 'DEM Wall alpha', 'alpha', 'WallSpringSliderDashpot.C:171', True),
    ('wallB', 'DEM Wall b', 'b', 'WallSpringSliderDashpot.C:172', True),
    ('wallCohesionEnergyDensity', 'DEM Wall cohesionEnergyDensity', 'cohesionEnergyDensity',
     'WallSpringSliderDashpot.C:176', True),
    ('wallCollisionResolutionSteps', 'DEM Wall collisionResolutionSteps', 'collisionResolutionSteps',
     'WallSpringSliderDashpot.C:181, WallLocalSpringSliderDashpot.C:197', False),
    ('wallUseEquivalentSize', 'DEM Wall useEquivalentSize', 'useEquivalentSize',
     'WallSpringSliderDashpot.C:184, WallLocalSpringSliderDashpot.C:200', False),
)
_V13_DEM_VOLUME_FACTOR = (   # read only when its useEquivalentSize is on
    ('pairVolumeFactor', 'pairUseEquivalentSize', 'DEM Pair volumeFactor', 'PairSpringSliderDashpot.C:111'),
    ('wallVolumeFactor', 'wallUseEquivalentSize', 'DEM Wall volumeFactor',
     'WallSpringSliderDashpot.C:189, WallLocalSpringSliderDashpot.C:205'),
)
_V13_LUN = (('stressLunE', 'Lun e', 'e', 'Lun.C:55'), ('stressLunEps', 'Lun eps', 'eps', 'Lun.C:56'))
_SWITCH_WORDS = ('yes', 'no', 'on', 'off', 'true', 'false', 'y', 'n')


def _switchOn(value) -> bool:
    return str(value).strip().lower() in ('yes', 'on', 'true', 'y')


_missingDenseCoefficientsOfPhase2 = missingDenseCoefficients


def missingDenseCoefficients(properties, cloud) -> list:  # noqa: F811 - see above
    """[(dialog key, message)]: the dense coefficients ``cloud`` needs that it does not hold."""
    out = _missingDenseCoefficientsOfPhase2(properties, cloud)
    if cloud is None:
        return out
    view = _propertiesOfCloud(properties, cloud)
    if view.particleType != DPMParticleType.DENSE:
        return out
    pp = cloud.physical_properties or {}

    def given(key):
        value = pp.get(key)
        return value is not None and str(value).strip() != ''

    model = view.denseCollisionModel
    if model == 'dem':
        wallLocal = str(pp.get('wallModel') or '').strip() == 'wallLocalSpringSliderDashpot'
        for key, label, entry, source, perPatch in _V13_DEM_SPRING:
            if perPatch and wallLocal:
                continue        # each wall patch's own entry; the writer refuses a patch without it
            if key.endswith('UseEquivalentSize') and given(key) \
                    and str(pp[key]).strip().lower() not in _SWITCH_WORDS:
                out.append((key, f'{label} must be yes or no: OpenFOAM 13 reads {entry} as a switch ({source}).'))
            elif not given(key):
                out.append((key, f'{label} is required by the DEM collision model: OpenFOAM 13 reads {entry} '
                                 f'with no default ({source}); enter it in the DPM dialog.'))
        for key, switch, label, source in _V13_DEM_VOLUME_FACTOR:
            if given(switch) and _switchOn(pp[switch]) and not given(key):
                out.append((key, f'{label} is required when useEquivalentSize is yes: OpenFOAM 13 reads '
                                 f'volumeFactor with no default ({source}); enter it in the DPM dialog.'))
    elif model == 'mppic':
        packing = str(view.dense.packingModel).strip()
        if packing in ('explicit', 'implicit') and str(pp.get('particleStressModel') or '').strip() == 'Lun':
            for key, label, entry, source in _V13_LUN:
                if not given(key):
                    out.append((key, f'{label} is required by the Lun particle stress model: OpenFOAM 13 reads '
                                     f'{entry} with no default ({source}); enter it in the DPM dialog.'))
    return out


missingDenseCoefficients.__wrapped__ = _missingDenseCoefficientsOfPhase2

CloudProperties._PAIR_KEYS = CloudProperties._PAIR_KEYS + (
    ('pairCohesionEnergyDensity', 'cohesionEnergyDensity'),
    ('pairCollisionResolutionSteps', 'collisionResolutionSteps'),
    ('pairUseEquivalentSize', 'useEquivalentSize'), ('pairVolumeFactor', 'volumeFactor'))
CloudProperties._WALL_KEYS = CloudProperties._WALL_KEYS + (
    ('wallCohesionEnergyDensity', 'cohesionEnergyDensity'),
    ('wallCollisionResolutionSteps', 'collisionResolutionSteps'),
    ('wallUseEquivalentSize', 'useEquivalentSize'), ('wallVolumeFactor', 'volumeFactor'))

_writeCollisionCoeffsWithFoamFlowVolumeFactor = CloudProperties._writeCollisionCoeffs


def _writeCollisionCoeffsV13(self, data, cloud):
    """volumeFactor is written only when the cloud holds it: v13 reads it only under useEquivalentSize
    (PairSpringSliderDashpot.C:108-111); the former fixed 1.0 was never read."""
    _writeCollisionCoeffsWithFoamFlowVolumeFactor(self, data, cloud)
    coeffs = data.get('subModels', {}).get('pairCollisionCoeffs')
    pp = cloud.physical_properties or {}
    if isinstance(coeffs, dict) and isinstance(coeffs.get('pairSpringSliderDashpotCoeffs'), dict) \
            and self._given(pp, 'pairVolumeFactor') is None:
        coeffs['pairSpringSliderDashpotCoeffs'].pop('volumeFactor', None)


_writeCollisionCoeffsV13.__wrapped__ = _writeCollisionCoeffsWithFoamFlowVolumeFactor
CloudProperties._writeCollisionCoeffs = _writeCollisionCoeffsV13

_writeWallLocalModelWithFoamFlowFallback = CloudProperties._writeWallLocalModel
_WALL_LOCAL_SOURCES = {'youngsModulus': 'WallLocalSpringSliderDashpot.C:251',
                       'poissonsRatio': 'WallLocalSpringSliderDashpot.C:249',
                       'alpha': 'WallLocalSpringSliderDashpot.C:257', 'b': 'WallLocalSpringSliderDashpot.C:259',
                       'mu': 'WallLocalSpringSliderDashpot.C:261',
                       'cohesionEnergyDensity': 'WallLocalSpringSliderDashpot.C:264'}


def _writeWallLocalModelV13(self, data, cloud):
    """A wall patch not listed in DEM Local Wall Patches takes the DEM Wall values; one the cloud does not
    hold is refused (v13 reads each per patch with no default) instead of FoamFlow's 0.9 / 1.5 / 0."""
    coeffs = data.get('subModels', {}).get('pairCollisionCoeffs')
    pp = cloud.physical_properties or {}
    if not isinstance(coeffs, dict) or self._given(pp, 'wallModel') != 'wallLocalSpringSliderDashpot':
        return _writeWallLocalModelWithFoamFlowFallback(self, data, cloud)
    wall = coeffs.get('wallSpringSliderDashpotCoeffs')
    if isinstance(wall, dict):
        for src, dst in (('wallAlpha', 'alpha'), ('wallB', 'b'),
                         ('wallCohesionEnergyDensity', 'cohesionEnergyDensity'), ('wallMu', 'mu')):
            if self._given(pp, src) is None and (dst != 'mu' or self._given(pp, 'frictionCoeff') is None):
                wall[dst] = None
    _writeWallLocalModelWithFoamFlowFallback(self, data, cloud)
    block = coeffs.get('wallLocalSpringSliderDashpotCoeffs') or {}
    if block and self._given(pp, 'wallVolumeFactor') is not None:      # WallLocalSpringSliderDashpot.C:205
        block['volumeFactor'] = self._given(pp, 'wallVolumeFactor')
    missing = [f'{patch} {key} ({_WALL_LOCAL_SOURCES[key]})' for patch, entry in block.items()
               if isinstance(entry, dict) for key, value in entry.items()
               if key in _WALL_LOCAL_SOURCES and (value is None or str(value).strip() == '')]
    if missing:
        raise ValueError('wallLocalSpringSliderDashpot: OpenFOAM 13 reads these per wall patch with no default: '
                         + ', '.join(missing) + '; enter them in DEM Local Wall Patches or as the DEM Wall '
                         'values in the DPM dialog.')


_writeWallLocalModelV13.__wrapped__ = _writeWallLocalModelWithFoamFlowFallback
CloudProperties._writeWallLocalModel = _writeWallLocalModelV13

_writeParticleStressModelWithFoamFlowLun = CloudProperties._writeParticleStressModel


def _writeParticleStressModelV13(self, data, cloud):
    pp = cloud.physical_properties or {}
    if self._given(pp, 'particleStressModel') == 'Lun' \
            and isinstance(data.get('subModels', {}).get('explicitCoeffs'), dict):
        self._requireKeys(pp, 'The Lun particle stress model (OpenFOAM 13 Lun.C:55-56 reads e and eps with '
                              'no default)', (('stressLunE', 'e'), ('stressLunEps', 'eps')))
    return _writeParticleStressModelWithFoamFlowLun(self, data, cloud)


_writeParticleStressModelV13.__wrapped__ = _writeParticleStressModelWithFoamFlowLun
CloudProperties._writeParticleStressModel = _writeParticleStressModelV13


# ---- FF-0875 (MRMP lane Z2): parcel clouds of a compressibleVoF region (VoFClouds) ---------------------------
# VoFClouds builds the clouds from the carrier phase's thermo and rho (VoFClouds.C:63-88): the composition species
# are the carrier's (CompositionModel.C:52-70) and the clouds interpolate the carrier's own fields, rho.<carrier>,
# mu.<carrier>, T.<carrier>, Cp.<carrier> and kappa.<carrier>, with the shared U and p
# (MomentumParcelTrackingDataI.H:34-56, ThermoParcelTrackingDataI.H:35-66). interpolation::New looks each field up
# by its name (interpolation.C:85) and stops on a missing one. Tutorial
# multiRegion/film/cylinderVoF/constant/VoF/cloudProperties interpolationSchemes: rho.air, U, mu.air, T.air,
# Cp.air, kappa.air, p.

def _cloudCarrierMid(rname: str) -> str:
    """The material whose species the region's parcel clouds exchange with: the VoFClouds carrier phase's under
    compressibleVoF, else the region's material."""
    from foamflow.openfoam.v13.vof_clouds import cloud_carrier_mid
    return cloud_carrier_mid(rname)


# Entries kept as written: the radiation field and the force-model fields are not carrier-phase fields.
_VOF_KEPT_INTERPOLATION_FF0875 = ('G', 'DUcDt', 'curlUcDt')


def vofCarrierInterpolationSchemes(carrier_phase: str, written: dict) -> dict:
    """interpolationSchemes of a VoFClouds cloud whose carrier phase is ``carrier_phase``."""
    schemes = {f'rho.{carrier_phase}': 'cell', 'U': 'cellPoint', f'mu.{carrier_phase}': 'cell',
               f'T.{carrier_phase}': 'cell', f'Cp.{carrier_phase}': 'cell', f'kappa.{carrier_phase}': 'cell',
               'p': 'cell'}
    for key in _VOF_KEPT_INTERPOLATION_FF0875:
        if key in (written or {}):
            schemes[key] = written[key]
    return schemes


_build_before_ff0875 = CloudProperties.build


def _build_with_vof_carrier_fields(self):
    fresh = self._data is None
    out = _build_before_ff0875(self)
    if fresh and isinstance(self._data, dict) and isinstance(self._data.get('solution'), dict):
        from foamflow.openfoam.v13.vof_clouds import carrier
        found = carrier(self._rname)
        if found:
            solution = self._data['solution']
            solution['interpolationSchemes'] = vofCarrierInterpolationSchemes(
                found[0], solution.get('interpolationSchemes'))
    return out


_build_with_vof_carrier_fields.__wrapped__ = _build_before_ff0875
CloudProperties.build = _build_with_vof_carrier_fields


# ---- FF-0876 (MRMP lane Z): a cloud writes only the model families its v13 class constructs ------------------
# The subModels block names phaseChangeModel, devolatilisationModel and surfaceReactionModel for every cloud, and a
# droplet parcel adds its evaporation coefficients, although only ReactingCloud builds phaseChange
# (ReactingCloud.C:35-40) and only ReactingMultiphaseCloud builds devolatilisation and surfaceReaction
# (ReactingMultiphaseCloud.C:36-47; _FAMILY_CLOUD_TYPES above). A thermoCloud therefore carried entries v13 never
# reads. They are dropped for a cloud that does not construct the family; phaseChangeModel stays as `none`, as the
# v13 thermoCloud tutorial writes it (multiRegion/film/cylinderVoF/constant/VoF/cloudProperties).
_FF0876_FAMILY_KEYS = (('devolatilisation', 'devolatilisationModel'), ('surfaceReaction', 'surfaceReactionModel'),
                       ('phaseChange', 'phaseChangeModel'))
_build_before_ff0876_families = CloudProperties.build


def _build_dropping_unconstructed_families(self):
    out = _build_before_ff0876_families(self)
    data = self._data if isinstance(self._data, dict) else {}
    sub, ctype = data.get('subModels'), data.get('type')
    if isinstance(sub, dict) and ctype:
        for family, key in _FF0876_FAMILY_KEYS:
            if ctype in _FAMILY_CLOUD_TYPES[family] or key not in sub:
                continue
            model = sub.get(key)
            if isinstance(model, str) and model != 'none':
                sub.pop(f'{model}Coeffs', None)
            if family == 'phaseChange':
                sub[key] = 'none'
                for k in [k for k in sub if k.startswith('liquidEvaporation') and k.endswith('Coeffs')]:
                    sub.pop(k)   # the droplet parcel's evaporation coefficients (liquidEvaporation[Boil])
            else:
                sub.pop(key)
    return out


_build_dropping_unconstructed_families.__wrapped__ = _build_before_ff0876_families
CloudProperties.build = _build_dropping_unconstructed_families


# ---- GW.7 PF-2 (2026-12-10): Q, the size exponent the distribution is weighted by --------------------
# distribution.C:85 looks Q up with no default for every distribution but fixedValue (0 = by number,
# 3 = by volume or mass; any non-negative value, :90-95). The injection stores it as sizeExponentQ; blank
# keeps the value of the type: 3 for the two tabulated curves (the v13 tutorials ship them so), 0 otherwise.
DEFAULT_SIZE_EXPONENT_Q = {DPMDiameterDistribution.GENERAL: 3, DPMDiameterDistribution.TABULATED_CUMULATIVE: 3}


def sizeExponentQ(distribution):
    text = str(getattr(distribution, 'sizeExponentQ', '') or '').strip()
    if not text:
        return DEFAULT_SIZE_EXPONENT_Q.get(distribution.type, 0)
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not 0 <= value < float('inf'):
        raise ValueError(f"Injection size distribution: the weighting exponent Q must be zero or a positive "
                         f"number, not '{text}' (0 = by number, 3 = by volume or mass; OpenFOAM v13 distribution.C:90-95).")
    return int(value) if value == int(value) else value


# ---- GW.7 PF-3 (2026-12-10): a cloud tracks transiently only on a truly transient case ----------------
# cloudSolution.C:106-126 switches a cloud to steady tracking under local time stepping (ddtSchemes default
# localEuler) and under steady schemes, whatever `transient` says; massTotal is then fatal
# (InjectionModel.C:112-117). The writer above and the injection dialog both ask this one rule.
def cloudTracksTransiently() -> bool:
    if not GeneralDB.isTimeTransient():
        return False
    try:
        from foamflow.coredb import coredb
        from foamflow.openfoam.system.writers.fv_solution_writers import _effective_ddt_default
        return _effective_ddt_default(coredb.CoreDB()) not in ('localEuler', 'steadyState')
    except (AssertionError, LookupError, ValueError, TypeError, AttributeError, RuntimeError):
        logger.debug('time scheme unreadable; the cloud follows the time mode', exc_info=True)
        return True


# ---- GW.7 PF-7 (2026-12-11): which DEM coefficients v13 reads, by wall model ----------------------------
# wallLocalSpringSliderDashpot reads mu, youngsModulus and poissonsRatio from each wall patch's own entry
# (WallLocalSpringSliderDashpot.C:249-261), so no wall-wide value is asked for; the writer refuses a patch
# that has neither its own value nor a DEM Wall value. The particle's own youngsModulus and poissonsRatio
# are read whatever the wall model is: PairSpringSliderDashpot.C:114-116 takes them from constantProperties
# (the hopper tutorials set them there, 6e8 and 0.35), so a wall value does not stand in for them.
_PARTICLE_ELASTIC = {'youngsModulus': 'PairSpringSliderDashpot.C:116',
                     'poissonsRatio': 'PairSpringSliderDashpot.C:114'}


def _demCoefficients(pp) -> list:
    """The ``_V13_DEM`` rows the cloud's pair and wall models read."""
    wallLocal = str(pp.get('wallModel') or '').strip() == 'wallLocalSpringSliderDashpot'
    rows = []
    for keys, key, label, entry, source in _V13_DEM:
        if key in _PARTICLE_ELASTIC:
            pair = _PARTICLE_ELASTIC[key]
            rows.append(((key,), key, label, entry, pair if wallLocal else f'{source}, {pair}'))
        elif not (wallLocal and 'wallMu' in keys):
            rows.append((keys, key, label, entry, source))
    return rows


# ---- GW.7 PF-37: an explicit interaction on a constraint patch ---------------------------------------------------
# v13 LocalInteraction.C:165-188 gives a constraint patch the interaction `none` whatever its entry says, unless the
# entry holds `patchType` with the type the patch has in the mesh (another type stops the run), as the cyclic halves
# of multicomponentFluid/filter: "cycRight.*" { patchType cyclic; type rebound; }. The constraint types are those with
# a pointPatchField of the same name (polyPatch.C:238-241): bc_catalog holds that v13 list.
def _constraintPatchType(rname: str, name: str) -> dict:
    """``{'patchType': <type>}`` for a patch FoamFlow writes to the mesh as a constraint patch, else ``{}``."""
    from foamflow.coredb.boundary_db import BoundaryType
    from foamflow.openfoam.polymesh.boundary import Boundary
    from foamflow.openfoam.v13.bc_catalog import _CONSTRAINT_PATCH_TYPES
    boundary, kind = Boundary(rname), None
    if boundary.fullPath().is_file() or boundary.fullPath().with_name('boundary.gz').is_file():
        content = boundary.build()._boundaryDict.content
        kind = content[name].get('type') if name in content else None    # the type written to the mesh
    if kind is None:                                                     # no mesh yet: the type it will get
        kind = next((BoundaryDB.getGeometryType(BoundaryType(t)).value
                     for _b, n, t in CoreDBReader().getBoundaryConditions(rname) if n == name), '')
    return {'patchType': str(kind)} if str(kind) in _CONSTRAINT_PATCH_TYPES else {}


# ---- R11.19 D-POS (r1119-c, 2026-12-17; module tail, FF-H712, so no cited line moves) -----------------------
# ManualInjection.C:43-53 reads the positions file MUST_READ, so a point injection without points cannot
# start. Generate used to warn (FA-A40-10) and run into a t=0 stop (test_28_Goldschmidt); it now refuses with
# the reason and the remedy before anything of the cloud is written. The points the project holds (imported
# at save, DPM_model.importPointInjectionPositions) come first; the named file is read only when it has none.
def _manualInjectionPositionsProjectFirst(self, injection: PointInjection):
    if injection.positions:
        return [self._helper.vectorValue(v) for v in injection.positions]
    if injection.positionsCsvFile:
        from foamflow.base.model.DPM_model import readPositionsFile
        return readPositionsFile(injection.positionsCsvFile)
    return []


def noPositionsRefusal(positionsFileName: str, injection) -> str:
    """The Generate refusal for a point injection without points, with what makes it accepted."""
    source = str(getattr(injection, 'positionsCsvFile', '') or '').strip()
    where = (f' Its positions file "{source}" is not on this computer and the project holds '
             'no imported points.' if source else ' The project holds no points for it.')
    return (f'A point injection has no positions, so constant/{positionsFileName} cannot be '
            'written and OpenFOAM stops at the first time step (ManualInjection.C:43-53 '
            f'reads it).{where} Import the positions in Models > Particles > Injection '
            '(Import CSV, or a vectorField such as v13 constant/cloudPositions), or give '
            'positionsCsvFile a file that exists when the model is saved, then Generate again.')


_constructManualInjectionWithoutRefusal = CloudProperties._constructManualInjection


def _constructManualInjectionRefusingNoPositions(self, injection: PointInjection):
    if not self._manualInjectionPositions(injection):
        message = noPositionsRefusal(self._manualInjectionPositionsFileName(), injection)
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().warn(message)
        raise ValueError(message)
    return _constructManualInjectionWithoutRefusal(self, injection)


CloudProperties._manualInjectionPositions = _manualInjectionPositionsProjectFirst
CloudProperties._constructManualInjection = _constructManualInjectionRefusingNoPositions

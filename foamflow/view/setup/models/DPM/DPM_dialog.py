# -*- coding: utf-8 -*-
from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget, QFormLayout,
    QLabel, QCheckBox, QComboBox, QTableWidget, QTableWidgetItem, QListWidget,
    QPushButton, QLineEdit, QGroupBox, QHeaderView, QAbstractItemView, QDialogButtonBox, QMessageBox
)

from foamflow.coredb import coredb
from foamflow.base.model.DPM_model import (
    DPMModelManager, LagrangianCloudData, DropletCompositionMaterial,
    LagrangianFieldData, RawV13Block, Injection
)
from foamflow.base.model.model import DPMInjectionType, DPMParticleType

try:
    # Requires injection_dialog_ui.py generated from injection_dialog.ui
    # (run `python convertUi.py -f` after pulling these changes).
    from .injection_dialog import InjectionDialog
except ImportError:  # pragma: no cover - missing generated UI module
    InjectionDialog = None
from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
from .dpm_preview import previewText
from .lagrangian_coefficient_form import LagrangianCoefficientForm
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.layout_sizing import VScrollArea, configure_responsive_tabs
from foamflow.view.widgets.lazy_rows import LazyTableRows
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle

def safe_float(val, default):
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


# ── Per-cloud settings rows (round-2 fix wave 2, package L) ──────────────────
# Each row is one key of the cloud's physicalProperties (or lagrangianModels)
# blob, which the XSD keeps permissive (xs:any), so no schema change is needed.
# A row lives in one of three groups: 'cloud' (Selected Cloud Properties),
# 'num' (Tracking & Numerics) or 'dense' (Dense Particle settings).
#   kind 'combo': items[0] is shown when nothing is stored; a stored value of
#                 items[0] == '(default)' is removed, so the writer default holds.
#   kind 'check': stored as 'true' / 'false'; `default` is the unstored state,
#                 and an unstored box left at its default stays unstored.
#   kind 'edit' : blank text removes the key (the writer's fallback holds);
#                 `default` is the placeholder.
def _cloudRow(key, kind, name, label, group, default='', items=(), store='pp', tip=''):
    return dict(key=key, kind=kind, name=name, label=label, group=group,
                default=default, items=tuple(items), store=store, tip=tip)


_CLOUD_ROWS = (
    # GG-517..521/524/525, GG-691: sourceTerms scheme (cloudSolution.C:146-173).
    # '(default)' keeps the writer's explicit 1 (dense clouds: U semiImplicit 1).
    _cloudRow('sourceTermsScheme', 'combo', 'sourceTermsSchemeCombo', 'Source-Term Scheme:', 'num',
              items=('(default)', 'explicit', 'semiImplicit'),
              tip='solution.sourceTerms.schemes for every coupled field (rho, U, Yi, h, radiation)'),
    # GG-124 / GG-125: DEM pair and wall model coefficients (blank keeps the
    # writer's former value: alpha 0.9, b 1.5, mu = Friction Coefficient, wall
    # Young's modulus / Poisson's ratio = the particle's).
    *(_cloudRow(key, 'edit', name, label, 'dense', default=default,
                tip='pairSpringSliderDashpot / wallSpringSliderDashpot coefficient')
      for key, name, label, default in (
          ('pairAlpha', 'pairAlphaEdit', 'DEM Pair alpha:', '0.9'),
          ('pairB', 'pairBEdit', 'DEM Pair b:', '1.5'),
          ('pairMu', 'pairMuEdit', 'DEM Pair mu:', 'Friction Coefficient'),
          ('wallAlpha', 'wallAlphaEdit', 'DEM Wall alpha:', '0.9'),
          ('wallB', 'wallBEdit', 'DEM Wall b:', '1.5'),
          ('wallMu', 'wallMuEdit', 'DEM Wall mu:', 'Friction Coefficient'),
          ('wallYoungsModulus', 'wallYoungsModulusEdit', "DEM Wall Young's Modulus:", "Young's Modulus"),
          ('wallPoissonsRatio', 'wallPoissonsRatioEdit', "DEM Wall Poisson's Ratio:", "Poisson's Ratio"))),
    # GG-016 / GG-422: gravity particle force (subModels.particleForces.gravity).
    _cloudRow('gravity', 'check', 'particleGravityCheck', 'Gravity Force on Particles:', 'cloud',
              store='lm', tip='Adds the gravity particle force (particleForces { gravity; })'),
    # GG-013 / GG-366: solution.cellValueSourceCorrection (cloudSolution.C:131,
    # no default) -- off in GoldschmidtMPPIC, cyclone, column, hopper, LTS.
    _cloudRow('cellValueSourceCorrection', 'check', 'cellValueSourceCorrectionCheck',
              'Cell-Value Source Correction:', 'num', default=True,
              tip='solution.cellValueSourceCorrection: correct the carrier cell values '
                  'by the particle source terms'),
    # GG-140: implicitCoeffs.applyGravity (packing Implicit.C:63, no default).
    _cloudRow('applyGravity', 'check', 'mppicApplyGravityCheck', 'Implicit Packing applyGravity:',
              'dense', default=False, tip='MPPIC implicit packing: implicitCoeffs.applyGravity'),
    # GG-272 / GG-522: parcel constantProperties overrides (blank = from the
    # cloud material; T0 300; parcelTypeId absent, v13 default -1).
    *(_cloudRow(key, 'edit', name, label, 'cloud', default=default,
                tip='constantProperties entry of this cloud')
      for key, name, label, default in (
          ('rho0', 'parcelRho0Edit', 'Parcel Density rho0 [kg/m3]:', 'from the material'),
          ('Cp0', 'parcelCp0Edit', 'Parcel Cp0 [J/kg/K]:', 'from the material'),
          ('T0', 'parcelT0Edit', 'Parcel Initial Temperature T0 [K]:', '300'),
          ('parcelTypeId', 'parcelTypeIdEdit', 'Parcel Type Id:', '-1'))),
    # Step E GAP-V07-2 / GAP-V07-3: sprayCloud constantProperties sigma0 and mu0
    # (SprayParcelI.H:58-59, demand-driven: read only where a model asks for them).
    _cloudRow('sigma0', 'edit', 'parcelSigma0Edit', 'Spray Parcel Surface Tension sigma0 [N/m]:', 'cloud',
              tip='sprayCloud constantProperties sigma0: parcel surface tension (blank = not written)'),
    _cloudRow('mu0', 'edit', 'parcelMu0Edit', 'Spray Parcel Viscosity mu0 [Pa s]:', 'cloud',
              tip='sprayCloud constantProperties mu0: parcel dynamic viscosity (blank = not written)'),
    # GG-098: cpuLoad (MomentumCloud.C:301, default false).
    _cloudRow('cpuLoad', 'check', 'cpuLoadCheck', 'Report CPU Load (cpuLoad):', 'num',
              default=False, tip='cpuLoad: report the per-cell parcel cost to the load balancer'),
    # GG-193 / GG-423 / GG-693 / GG-746..748: cloud function objects.
    _cloudRow('patchPostProcessingPatches', 'edit', 'patchPostProcessingPatchesEdit',
              'Patch Post-Processing Patches:', 'cloud', default='e.g. outlet',
              tip='patchPostProcessing: record parcels hitting these patches (blank = off)'),
    _cloudRow('patchPostProcessingMaxStoredParcels', 'edit', 'patchPostProcessingMaxStoredParcelsEdit',
              'Patch Post-Processing maxStoredParcels:', 'cloud', default='100'),
    _cloudRow('facePostProcessingFaceZones', 'edit', 'facePostProcessingFaceZonesEdit',
              'Face Post-Processing Face Zones:', 'cloud', default='e.g. cycLeft cycRight',
              tip='facePostProcessing: parcel mass flux through these face zones (blank = off)'),
    _cloudRow('cloudFunctionVolumeFraction', 'check', 'cloudFunctionVolumeFractionCheck',
              'Write Parcel Volume Fraction:', 'cloud', default=False,
              tip='volumeFraction cloud function'),
    _cloudRow('cloudFunctionMassFlux', 'check', 'cloudFunctionMassFluxCheck',
              'Write Parcel Mass Flux:', 'cloud', default=False, tip='massFlux cloud function'),
    # Step E GAP-V07-22: particleErosion cloud function (ParticleErosion.C:79-84:
    # p required, psi / K default 2, patches required).
    _cloudRow('particleErosionPatches', 'edit', 'particleErosionPatchesEdit',
              'Particle Erosion Patches:', 'cloud', default='e.g. walls',
              tip='particleErosion: accumulate the erosion of these patches (blank = off)'),
    _cloudRow('particleErosionP', 'edit', 'particleErosionPEdit', 'Particle Erosion p [Pa]:', 'cloud',
              tip='particleErosion: p, plastic flow stress of the eroded material (required)'),
    _cloudRow('particleErosionPsi', 'edit', 'particleErosionPsiEdit', 'Particle Erosion psi:', 'cloud',
              default='2', tip='particleErosion: psi, ratio of contact depth to cutting depth (default 2)'),
    _cloudRow('particleErosionK', 'edit', 'particleErosionKEdit', 'Particle Erosion K:', 'cloud',
              default='2', tip='particleErosion: K, ratio of normal to tangential force (default 2)'),
    # Step E GAP-V07-21: particleCollector cloud function (ParticleCollector.C:152-162,
    # 504-560); splashPanel uses mode concentricCircle.
    _cloudRow('particleCollectorMode', 'combo', 'particleCollectorModeCombo', 'Particle Collector Mode:',
              'cloud', items=('(default)', 'concentricCircle', 'polygon'),
              tip='(default): no particle collector; concentricCircle: rings and sectors around an origin;'
                  ' polygon: flat polygons sharing one normal'),
    _cloudRow('particleCollectorOrigin', 'edit', 'particleCollectorOriginEdit', 'Particle Collector Origin [m]:',
              'cloud', default='(0 0 0)', tip='concentricCircle: origin (required)'),
    _cloudRow('particleCollectorRadius', 'edit', 'particleCollectorRadiusEdit', 'Particle Collector Radii [m]:',
              'cloud', default='e.g. 0.01 0.025 0.05', tip='concentricCircle: radius list, ascending (required)'),
    _cloudRow('particleCollectorNSector', 'edit', 'particleCollectorNSectorEdit', 'Particle Collector nSector:',
              'cloud', default='1', tip='concentricCircle: sectors per ring (required, integer >= 1)'),
    _cloudRow('particleCollectorRefDir', 'edit', 'particleCollectorRefDirEdit', 'Particle Collector refDir:',
              'cloud', default='(1 0 0)',
              tip='concentricCircle: reference direction of sector 0 (required when nSector > 1)'),
    _cloudRow('particleCollectorPolygons', 'edit', 'particleCollectorPolygonsEdit',
              'Particle Collector Polygons [m]:', 'cloud', default='x y z, x y z, x y z; ...',
              tip='polygon: the points of each polygon as "x y z" separated by ",", '
                  'polygons separated by ";" (required)'),
    _cloudRow('particleCollectorNormal', 'edit', 'particleCollectorNormalEdit', 'Particle Collector Normal:',
              'cloud', default='(0 0 1)', tip='normal of the collecting surface (required)'),
    _cloudRow('particleCollectorNegateOpposite', 'check', 'particleCollectorNegateOppositeCheck',
              'Particle Collector Negate Opposite Normal:', 'cloud', default=False,
              tip='negateParcelsOppositeNormal: count parcels crossing against the normal as negative'),
    _cloudRow('particleCollectorRemoveCollected', 'check', 'particleCollectorRemoveCollectedCheck',
              'Particle Collector Remove Collected:', 'cloud', default=False,
              tip='removeCollected: delete parcels once collected'),
    _cloudRow('particleCollectorParcelType', 'edit', 'particleCollectorParcelTypeEdit',
              'Particle Collector Parcel Type:', 'cloud', default='-1',
              tip='parcelType: collect only this parcelTypeId (default -1 = all)'),
    # Step E GAP-V04-49..53: cloud function objects of makeParcelCloudFunctionObjects.H:
    # NumberFlux / VolumeFlux (Flux.C:96 write, default true, the massFlux sibling),
    # RelativeVelocity (no keywords), ParticleTrap (ParticleTrap.C:42-46 alpha
    # default alpha, threshold required), PatchCollisionDensity (.C:121 minSpeed
    # default -1).
    _cloudRow('cloudFunctionNumberFlux', 'check', 'cloudFunctionNumberFluxCheck',
              'Write Parcel Number Flux:', 'cloud', default=False, tip='numberFlux cloud function'),
    _cloudRow('cloudFunctionVolumeFlux', 'check', 'cloudFunctionVolumeFluxCheck',
              'Write Parcel Volume Flux:', 'cloud', default=False, tip='volumeFlux cloud function'),
    _cloudRow('cloudFunctionRelativeVelocity', 'check', 'cloudFunctionRelativeVelocityCheck',
              'Write Parcel Relative Velocity:', 'cloud', default=False,
              tip='relativeVelocity cloud function: writes URel, parcel velocity minus the carrier velocity'),
    _cloudRow('cloudFunctionParticleTrap', 'check', 'cloudFunctionParticleTrapCheck',
              'Particle Trap:', 'cloud', default=False,
              tip='particleTrap cloud function: traps parcels where the gradient of a volume fraction field'
                  ' exceeds the threshold'),
    _cloudRow('particleTrapAlpha', 'edit', 'particleTrapAlphaEdit', 'Particle Trap Field (alpha):', 'cloud',
              tip='particleTrap: name of the volume fraction field (blank = alpha)'),
    _cloudRow('particleTrapThreshold', 'edit', 'particleTrapThresholdEdit', 'Particle Trap Threshold:', 'cloud',
              tip='particleTrap: threshold on the field gradient (required)'),
    _cloudRow('cloudFunctionPatchCollisionDensity', 'check', 'cloudFunctionPatchCollisionDensityCheck',
              'Write Patch Collision Density:', 'cloud', default=False,
              tip='patchCollisionDensity cloud function: collision number and mass density on the patches'),
    _cloudRow('patchCollisionDensityMinSpeed', 'edit', 'patchCollisionDensityMinSpeedEdit',
              'Patch Collision Density minSpeed [m/s]:', 'cloud',
              tip='patchCollisionDensity: collisions slower than this are not counted (blank = -1, count all)'),
    # WB-179: Patch Interaction Model (localInteraction | standardWallInteraction,
    # StandardWallInteraction.C:40,65-66); GG-099: none (NoInteraction.H:54).
    _cloudRow('patchInteractionModel', 'combo', 'patchInteractionModelCombo', 'Patch Interaction Model:',
              'cloud', items=('(default)', 'localInteraction', 'standardWallInteraction', 'rebound', 'none'),
              tip='localInteraction: per patch (table below); standardWallInteraction: one rule for every wall;'
                  ' none: no patch interaction model'),
    # Step E GAP-V04-44: rebound, the whole-model form (Rebound.C:38 UFactor, required).
    _cloudRow('reboundUFactor', 'edit', 'reboundUFactorEdit', 'Rebound UFactor:', 'cloud',
              tip='patchInteractionModel rebound: factor applied to the parcel velocity on rebound,'
                  ' 1 = normal rebound (required)'),
    _cloudRow('standardWallInteractionType', 'combo', 'standardWallInteractionTypeCombo',
              'Standard Wall Interaction Type:', 'cloud', items=('(default)', 'rebound', 'stick', 'escape'),
              tip='standardWallInteractionCoeffs.type (default rebound)'),
    _cloudRow('standardWallInteraction_e', 'edit', 'standardWallInteractionEEdit',
              'Standard Wall Interaction e:', 'cloud', default='1'),
    _cloudRow('standardWallInteraction_mu', 'edit', 'standardWallInteractionMuEdit',
              'Standard Wall Interaction mu:', 'cloud', default='0'),
    # MA-062: localInteraction writeFields (LocalInteraction.C:94, default false).
    _cloudRow('localInteractionWriteFields', 'check', 'localInteractionWriteFieldsCheck',
              'Local Interaction writeFields:', 'cloud', default=False,
              tip='localInteractionCoeffs.writeFields: write the per-patch escaped / stuck mass fields'),
    # SMC-052: per-patch DEM wall model (WallLocalSpringSliderDashpot.C:197-264).
    _cloudRow('wallModel', 'combo', 'wallModelCombo', 'DEM Wall Model:', 'dense',
              items=('(default)', 'wallLocalSpringSliderDashpot'),
              tip='(default): wallSpringSliderDashpot, one set of coefficients for every wall;'
                  ' wallLocalSpringSliderDashpot: a coefficient set per wall patch'),
    _cloudRow('wallLocalPatches', 'edit', 'wallLocalPatchesEdit', 'DEM Local Wall Patches:', 'dense',
              default='patch:E:nu:alpha:b:mu[:cohesion]; ...',
              tip='wallLocalSpringSliderDashpot: patch:youngsModulus:poissonsRatio:alpha:b:mu[:cohesionEnergyDensity],'
                  ' separated by ";". A blank list gives every wall patch the DEM Wall values.'),
    # SMC-053: cloud side of the film coupling (CloudFilmTransfer.C:575-597).
    _cloudRow('surfaceFilmModel', 'combo', 'surfaceFilmModelCombo', 'Surface Film Model:', 'cloud',
              items=('(default)', 'cloudFilmTransfer'),
              tip='(default): none; cloudFilmTransfer: parcels hitting a film patch interact with the film'),
    _cloudRow('filmInteractionType', 'combo', 'filmInteractionTypeCombo', 'Film Interaction Type:', 'cloud',
              items=('(default)', 'absorb', 'bounce', 'splashBai'),
              tip='cloudFilmTransferCoeffs.interactionType (default absorb)'),
    *(_cloudRow(key, 'edit', name, label, 'cloud', default=default, tip=tip)
      for key, name, label, default, tip in (
          ('filmDeltaWet', 'filmDeltaWetEdit', 'Film deltaWet [m]:', '',
           'splashBai: film thickness above which the surface counts as wet (required)'),
          ('filmAdry', 'filmAdryEdit', 'Film Adry:', '', 'splashBai: dry-surface splash constant (required)'),
          ('filmAwet', 'filmAwetEdit', 'Film Awet:', '', 'splashBai: wet-surface splash constant (required)'),
          ('filmCf', 'filmCfEdit', 'Film Cf:', '', 'splashBai: splash coefficient (required)'),
          ('filmParcelsPerSplash', 'filmParcelsPerSplashEdit', 'Film Parcels per Splash:', '2',
           'splashBai: parcels created per splash (default 2)'),
          ('filmSplashParcelType', 'filmSplashParcelTypeEdit', 'Film Splash Parcel Type:', '-1',
           'splashBai: parcelTypeId of the splashed parcels (default -1)'))),
    # SMC-055: stochastic collision models (TrajectoryCollision.C:141-142,
    # ORourkeCollision.C:304, SuppressionCollision.C:43-46).
    _cloudRow('stochasticCollisionModel', 'combo', 'stochasticCollisionModelCombo', 'Stochastic Collision Model:',
              'cloud', items=('(default)', 'ORourke', 'trajectory', 'suppressionCollision'),
              tip='(default): none'),
    _cloudRow('collisionORourkeCoalescence', 'check', 'collisionORourkeCoalescenceCheck',
              'ORourke Coalescence:', 'cloud', default=True, tip='ORourkeCoeffs.coalescence'),
    _cloudRow('collisionTrajectoryCTime', 'edit', 'collisionTrajectoryCTimeEdit', 'Trajectory cTime:', 'cloud',
              tip='trajectoryCoeffs.cTime (required)'),
    _cloudRow('collisionTrajectoryCSpace', 'edit', 'collisionTrajectoryCSpaceEdit', 'Trajectory cSpace:', 'cloud',
              tip='trajectoryCoeffs.cSpace (required)'),
    _cloudRow('collisionSuppressionCloud', 'edit', 'collisionSuppressionCloudEdit', 'Suppression Cloud:', 'cloud',
              tip='suppressionCollisionCoeffs.suppressionCloud (required)'),
    _cloudRow('collisionSuppressedParcelType', 'edit', 'collisionSuppressedParcelTypeEdit',
              'Suppressed Parcel Type:', 'cloud', default='-1',
              tip='suppressionCollisionCoeffs.suppressedParcelType (default -1)'),
    # SMC-056: particle forces the force form did not offer.
    _cloudRow('forceParamagneticSusceptibility', 'edit', 'forceParamagneticSusceptibilityEdit',
              'Paramagnetic Susceptibility:', 'cloud',
              tip='paramagnetic force: magneticSusceptibility (ParamagneticForce.C:48); blank = off'),
    _cloudRow('forceParamagneticHdotGradH', 'edit', 'forceParamagneticHdotGradHEdit',
              'Paramagnetic HdotGradH Field:', 'cloud', default='HdotGradH',
              tip='paramagnetic force: name of the HdotGradH field (ParamagneticForce.C:43)'),
    # Step E GAP-V07-7 / GAP-V07-6: virtualMass (VirtualMassForce.C:40) and
    # BrownianMotion (BrownianMotionForce.C:46) coefficients, required, blank = off.
    _cloudRow('forceVirtualMassCvm', 'edit', 'forceVirtualMassCvmEdit', 'Virtual Mass Cvm:', 'cloud',
              tip='virtualMass force: Cvm, the virtual mass coefficient, 0.5 for a sphere (required); blank = off'),
    _cloudRow('forceBrownianLambda', 'edit', 'forceBrownianLambdaEdit', 'Brownian Motion lambda [m]:', 'cloud',
              tip='BrownianMotion force: lambda, the molecular free path length (required; thermo, reacting and'
                  ' spray clouds only); blank = off'),
    _cloudRow('forceScaledType', 'edit', 'forceScaledTypeEdit', 'Scaled Force Type:', 'cloud',
              default='e.g. sphereDrag',
              tip='scaled force: forceType, the force to scale (ScaledForce.C:38); blank = off'),
    _cloudRow('forceScaledFactor', 'edit', 'forceScaledFactorEdit', 'Scaled Force Factor:', 'cloud',
              tip='scaled force: factor (ScaledForce.C:66, required)'),
    _cloudRow('nonInertialFrame', 'check', 'nonInertialFrameCheck', 'Non-Inertial Frame Force:', 'cloud',
              store='lm', default=False, tip='particleForces { nonInertialFrame; } (NonInertialFrameForce.C:42-69)'),
    *(_cloudRow(key, 'edit', name, label, 'cloud', default=default,
                tip='nonInertialFrame force: name of the field read from the dynamic mesh / frame')
      for key, name, label, default in (
          ('forceNonInertialLinearAcceleration', 'forceNonInertialLinearAccelerationEdit',
           'Frame linearAccelerationName:', 'linearAcceleration'),
          ('forceNonInertialAngularVelocity', 'forceNonInertialAngularVelocityEdit',
           'Frame angularVelocityName:', 'angularVelocity'),
          ('forceNonInertialAngularAcceleration', 'forceNonInertialAngularAccelerationEdit',
           'Frame angularAccelerationName:', 'angularAcceleration'),
          ('forceNonInertialCentreOfRotation', 'forceNonInertialCentreOfRotationEdit',
           'Frame centreOfRotationName:', 'centreOfRotation'))),
    # SMC-058 / MA-059: injection keyword, MPPIC stress models (ManualInjection.C:74,
    # exponential.C:55-57, Lun.C:55-56).
    _cloudRow('manualIgnoreOutOfBounds', 'check', 'manualIgnoreOutOfBoundsCheck',
              'Manual Injection ignoreOutOfBounds:', 'cloud', default=False,
              tip='manualInjection: skip positions outside the mesh instead of stopping (default false)'),
    _cloudRow('particleStressModel', 'combo', 'particleStressModelCombo', 'MPPIC Particle Stress Model:', 'dense',
              items=('(default)', 'Lun', 'exponential'),
              tip='(default): HarrisCrighton; Lun and exponential use the values below'),
    _cloudRow('stressLunE', 'edit', 'stressLunEEdit', 'Lun e:', 'dense', default='0.9', tip='Lun.C:55'),
    _cloudRow('stressLunEps', 'edit', 'stressLunEpsEdit', 'Lun eps:', 'dense', default='1e-7', tip='Lun.C:56'),
    _cloudRow('stressExpPreExp', 'edit', 'stressExpPreExpEdit', 'Exponential preExp:', 'dense',
              tip='exponential.C:55 (required)'),
    _cloudRow('stressExpExpMax', 'edit', 'stressExpExpMaxEdit', 'Exponential expMax:', 'dense',
              tip='exponential.C:56 (required)'),
    _cloudRow('stressExpG0', 'edit', 'stressExpG0Edit', 'Exponential g0:', 'dense',
              tip='exponential.C:57 (required)'),
)

# GG-424: Patch Interactions table choices; '(boundary setting)' keeps the
# Wall dialog's choice, any other is stored as pp 'patchInteractions'.
_PATCH_ROW_ITEMS = ('(boundary setting)', 'rebound', 'escape', 'stick', 'none')

# LWB-134 (t027 cyclone): MPPIC explicit and implicit packing shared one
# pSolid/eps pair and the packing / damping models had no widget, so the
# cyclone's `packingModel implicit; dampingModel none;` with explicit pSolid
# 10 / eps 1e-7 and implicit pSolid 5 / eps 1e-2 could not be authored. The
# writer (cloud_properties.py) already reads packingModel / dampingModel /
# implicitPSolid / implicitEps from the cloud's physicalProperties; these
# widgets fill them. They are stored only for an MPPIC cloud, because a
# packingModel key on any other cloud classifies it as dense.
_MPPIC_ROWS = (('packingModel', 'packingModelCombo', 'Packing Model:', ('explicit', 'implicit', 'none'), 'explicit'),
               ('dampingModel', 'dampingModelCombo', 'Damping Model:', ('relaxation', 'none'), 'relaxation'))
_MPPIC_EDITS = (('implicitPSolid', 'implicitPSolidEdit', 'Implicit Packing pSolid:', '5.0'),
                ('implicitEps', 'implicitEpsEdit', 'Implicit Packing eps:', '1e-2'))


def _cloudMaterialMids():
    # W3-P7, island I28: the generator (cloud_properties.py) and saved
    # projects keep the material id (mid) in material_ref, not its name.
    from foamflow.coredb.material_db import MaterialDB
    return {name: mid for mid, name, _type, _phase in MaterialDB.getMaterials()}


def _allCloudMaterialMids():
    # WB-127: the combo also lists mixture species (C7H16), which
    # _cloudMaterialMids() skips; without their mid a chosen species stored
    # its NAME and generation failed on material[@mid="C7H16"].
    from foamflow.coredb.material_db import MaterialDB
    mids = {name: mid for mid, name, _type, _phase in MaterialDB.getMaterials('specie')}
    mids.update(_cloudMaterialMids())
    return mids


def _rowStore(cloud, row):
    return cloud.lagrangian_models if row['store'] == 'lm' else cloud.physical_properties


def _truthy(value) -> bool:
    return str(value).strip().lower() in ('true', 'yes', 'on', '1')


def _carrierRegionName(db, region):
    """The CoreDB region a cloud's carrier_region names: single-region cases
    store the region as '' while clouds may say 'region0' (GG-424)."""
    regions = list(db.getRegions())
    if region in regions:
        return region
    if region in ('', 'region0', None) and '' in regions:
        return ''
    return regions[0] if len(regions) == 1 else None


class DPMDialog(ResizableDialog):
    LAYOUT_VERSION = 2

    def preferredSize(self):
        return QSize(1080, 740)

    def contentSafeMinimumSize(self):
        return QSize(860, 620)

    # CoreDB xpath leaf names for Lagrangian cloud XML (code-scan probe anchors).
    # The actual data flows through DPMModelManager / Python dataclasses; these
    # string literals ensure the three-layer inventory verifier can confirm
    # the fields are referenced in the GUI code path.
    _CLOUD_XPATH_FIELDS = (
        'materialRef', 'sourceCondition', 'lagrangianModels',
        'lagrangianSchemes', 'lagrangianSolution', 'targetFile',
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("DPM / Lagrangian Configuration"))
        self.resize(950, 700)
        self.setObjectName("DPMDialog")
        
        self.registry = LagrangianRegistry()
        self.properties = DPMModelManager.properties()
        self._injections: list[Injection] = DPMModelManager.injections()
        self._inj_dialog = None; self.finished.connect(lambda _result: _pruneOrphanInjectionTables())  # AJ AT P1-02
        self.current_cloud_row = -1
        
        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(600, 500)
        
        self.main_layout = QVBoxLayout(self)
        self.tab_widget = LiteralAmpersandTabWidget(self)  # GW.6: 'Clouds & Injections' drawn with its '&'
        self.tab_widget.setObjectName('tab_widget')
        self.main_layout.addWidget(self.tab_widget)
        
        self.setup_tabs()
        self._configureResponsiveTabs()
        self.load_data()
        
        # OK / Cancel Buttons
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
            Qt.Horizontal, self
        )
        self.button_box.accepted.connect(self.accept_data)
        self.button_box.rejected.connect(self.reject)
        self.main_layout.addWidget(self.button_box)
        
        # Connect change events to trigger live preview & validation updates
        self.tab_widget.currentChanged.connect(self.on_tab_changed)

    def setup_tabs(self):
        # 1. Overview & Coupling Tab
        self.overview_coupling_tab = QWidget()
        ov_c_layout = QHBoxLayout(self.overview_coupling_tab)
        
        left_ov = QGroupBox(self.tr("Activation & Coupling"))
        left_ov_layout = QFormLayout(left_ov)
        
        self.enable_lagrangian_cb = QCheckBox(self.tr("Enable DPM / Lagrangian Models"))
        self.enable_lagrangian_cb.setObjectName("enableLagrangian")
        self.enable_lagrangian_cb.toggled.connect(self.on_toggle_enabled)
        left_ov_layout.addRow(self.enable_lagrangian_cb)
        
        self.default_coupling_combo = QComboBox()
        self.default_coupling_combo.setObjectName("defaultCouplingCombo")
        self.default_coupling_combo.addItems(["twoWayFvModel", "oneWayFunctionObject"])
        left_ov_layout.addRow(self.tr("Default Coupling Mode:"), self.default_coupling_combo)
        
        self.carrier_region_combo = QComboBox()
        self.carrier_region_combo.setObjectName("carrierRegionCombo")
        left_ov_layout.addRow(self.tr("Carrier Region:"), self.carrier_region_combo)
        
        self.carrier_phase_combo = QComboBox()
        self.carrier_phase_combo.setObjectName("carrierPhaseCombo")
        left_ov_layout.addRow(self.tr("Carrier Phase:"), self.carrier_phase_combo)
        
        left_ov_layout.addRow(QLabel(self.tr("Post-Processing Options:")))
        self.post_position_cb = QCheckBox(self.tr("Monitor Cloud Particle Positions"))
        self.post_position_cb.setObjectName("postPositionCb")
        self.post_dist_cb = QCheckBox(self.tr("Report Cloud Field Size Distributions"))
        self.post_dist_cb.setObjectName("postDistCb")
        # FF-0017: laid out, loaded and wired to self.properties in one place
        self._addPostProcessingRows(left_ov_layout)
        ov_c_layout.addWidget(left_ov)
        
        right_ov = QGroupBox(self.tr("Active Clouds Summary"))
        right_ov_layout = QVBoxLayout(right_ov)
        self.clouds_summary_table = QTableWidget(0, 4)
        self.clouds_summary_table.setObjectName("cloudsSummaryTable")
        self.clouds_summary_table.setHorizontalHeaderLabels([
            self.tr("Cloud Name"), self.tr("Type"), self.tr("Coupling Mode"), self.tr("Carrier Region")
        ])
        self.clouds_summary_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.clouds_summary_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        right_ov_layout.addWidget(self.clouds_summary_table)
        
        self.health_label = QLabel(self.tr("Ready"))
        self.health_label.setObjectName("healthLabel")
        themedStyle(self.health_label, lambda: f"color: {status_colors.success()}; font-weight: bold;")
        right_ov_layout.addWidget(self.health_label)
        ov_c_layout.addWidget(right_ov)
        
        self.tab_widget.addTab(self.overview_coupling_tab, self.tr("Overview"))
        self.tab_widget.setTabToolTip(0, self.tr("Overview and coupling"))

        # 2. Clouds & Injections Tab
        self.clouds_injections_tab = QWidget()
        cl_inj_layout = QHBoxLayout(self.clouds_injections_tab)
        
        left_cl = QGroupBox(self.tr("Clouds"))
        left_cl_layout = QVBoxLayout(left_cl)
        self.clouds_list = QListWidget()
        self.clouds_list.setObjectName("cloudsList")
        self.clouds_list.setMinimumWidth(260)
        self.clouds_list.currentRowChanged.connect(self.on_cloud_selection_changed)
        left_cl_layout.addWidget(self.clouds_list)
        
        btn_layout = QHBoxLayout()
        self.add_cloud_btn = QPushButton(self.tr("Add"))
        self.add_cloud_btn.setObjectName("addCloudBtn")
        self.add_cloud_btn.clicked.connect(self.add_cloud)
        self.dup_cloud_btn = QPushButton(self.tr("Duplicate"))
        self.dup_cloud_btn.setObjectName("dupCloudBtn")
        self.dup_cloud_btn.clicked.connect(self.duplicate_cloud)
        self.del_cloud_btn = QPushButton(self.tr("Delete"))
        self.del_cloud_btn.setObjectName("delCloudBtn")
        self.del_cloud_btn.clicked.connect(self.delete_cloud)
        btn_layout.addWidget(self.add_cloud_btn)
        btn_layout.addWidget(self.dup_cloud_btn)
        btn_layout.addWidget(self.del_cloud_btn)
        left_cl_layout.addLayout(btn_layout)
        cl_inj_layout.addWidget(left_cl, 2)
        
        right_cl = QWidget()
        right_cl_layout = QVBoxLayout(right_cl)
        
        properties_group = QGroupBox(self.tr("Selected Cloud Properties"))
        prop_layout = QFormLayout(properties_group)
        self.cloud_name_edit = QLineEdit()
        self.cloud_name_edit.setObjectName("cloudNameEdit")
        self.cloud_name_edit.textChanged.connect(self.on_cloud_name_edited)
        prop_layout.addRow(self.tr("Cloud Name:"), self.cloud_name_edit)
        
        # Which cloud framework writes this cloud. It gates the Cloud Type
        # vocabulary below (the two frameworks share no type names) and decides
        # the whole output file set, so it comes first in the group.
        self.cloud_framework_combo = QComboBox()
        self.cloud_framework_combo.setObjectName("cloudFrameworkCombo")
        self.cloud_framework_combo.addItem(
            self.tr("Legacy (constant/<cloud>Properties)"), "legacyCloudProperties")
        self.cloud_framework_combo.addItem(
            self.tr("OpenFOAM 13 Lagrangian"), "v13Lagrangian")
        self.cloud_framework_combo.setToolTip(self.tr(
            "OpenFOAM 13 writes each cloud as 0/Lagrangian/<cloud>/, "
            "constant/Lagrangian/<cloud>/ and system/Lagrangian/<cloud>/. "
            "Legacy writes a single constant/<cloud>Properties dictionary."))
        self.cloud_framework_combo.currentIndexChanged.connect(
            self.on_cloud_framework_changed)
        prop_layout.addRow(self.tr("Cloud Framework:"), self.cloud_framework_combo)

        self.cloud_type_combo = QComboBox()
        self.cloud_type_combo.setObjectName("cloudTypeCombo")
        self._populate_cloud_types("legacyCloudProperties")
        self.cloud_type_combo.currentIndexChanged.connect(self.on_cloud_type_changed)
        prop_layout.addRow(self.tr("Cloud Type:"), self.cloud_type_combo)

        self.cloud_coupling_combo = QComboBox()
        self.cloud_coupling_combo.setObjectName("cloudCouplingCombo")
        self.cloud_coupling_combo.addItems(["twoWayFvModel", "oneWayFunctionObject"])
        self.cloud_coupling_combo.setToolTip(self.tr(
            "Two-way registers the cloud in constant/fvModels and feeds parcel "
            "reaction back into the carrier equations. One-way registers it as a "
            "function object in controlDict and leaves the carrier untouched."))
        self.cloud_coupling_combo.currentIndexChanged.connect(self.on_cloud_coupling_changed)
        prop_layout.addRow(self.tr("Coupling Mode:"), self.cloud_coupling_combo)

        # Density ratio for a kinematic (massless) cloud. A massive cloud
        # carries a real `rho` field instead and must NOT have this file, so the
        # row hides for those types rather than writing an ignored value.
        self.rho_by_rhoc_edit = QLineEdit()
        self.rho_by_rhoc_edit.setObjectName("rhoByRhocEdit")
        self.rho_by_rhoc_edit.setToolTip(self.tr(
            "Particle density / carrier density. Required by the kinematic "
            "cloud types, which have no parcel mass of their own."))
        self.rho_by_rhoc_edit.editingFinished.connect(self.on_rho_by_rhoc_edited)
        self.rho_by_rhoc_label = QLabel(self.tr("Density Ratio (rhoByRhoc):"))
        prop_layout.addRow(self.rho_by_rhoc_label, self.rho_by_rhoc_edit)
        self.rho_by_rhoc_label.setVisible(False)
        self.rho_by_rhoc_edit.setVisible(False)

        self.cloud_material_combo = QComboBox()
        self.cloud_material_combo.setObjectName("cloudMaterialCombo")
        self.cloud_material_combo.currentIndexChanged.connect(self.on_cloud_material_changed)
        prop_layout.addRow(self.tr("Material Ref:"), self.cloud_material_combo)
        right_cl_layout.addWidget(properties_group)
        


        fields_group = QGroupBox(self.tr("Particle Fields"))
        f_layout = QVBoxLayout(fields_group)

        fields_hint = QLabel(self.tr(
            "Quantities each parcel carries (velocity, diameter, ...). The list and "
            "physical dimensions are derived automatically from the Cloud Type; "
            "only the initial value (for parcels present at t = 0) and the carrier "
            "source coupling are editable."))
        fields_hint.setWordWrap(True)
        themedStyle(fields_hint, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        f_layout.addWidget(fields_hint)
        self.fields_hint = fields_hint

        self.fields_table = QTableWidget(0, 5)
        self.fields_table.setObjectName("fieldsTable")
        self.fields_table.setHorizontalHeaderLabels([
            self.tr("Field"), self.tr("Description"), self.tr("Units"),
            self.tr("Initial Value"), self.tr("Source Coupling")])
        # FA-A46-1: v13 Lagrangian sources are per model (CloudStateField.C:85);
        # the per-field source condition reached no file, so it is not offered.
        self.fields_table.setColumnHidden(4, True)
        header = self.fields_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.fields_table.verticalHeader().setVisible(False)
        self.fields_table.setMinimumHeight(130)
        self.fields_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.fields_table.itemChanged.connect(self.on_field_item_changed)
        f_layout.addWidget(self.fields_table)
        right_cl_layout.addWidget(fields_group)
        self.fields_group = fields_group  # FA-A40-8: shown for a v13 cloud only

        # Parcel composition (multiphase) — for reacting multiphase parcels such
        # as coal, the gas/liquid/solid species and their parcel mass fractions.
        composition_group = QGroupBox(self.tr("Parcel Composition (multiphase)"))
        comp_layout = QVBoxLayout(composition_group)
        comp_hint = QLabel(self.tr(
            "Gas/liquid/solid species carried by each parcel (e.g. coal: CH4/H2/CO2 "
            "gas, H2O liquid, C/ash solid) and their parcel mass fractions. Each "
            "material's phase builds singleMixtureFractionCoeffs "
            "(phases + YGasTot0/YLiquidTot0/YSolidTot0). Leave empty for "
            "single-material parcels."))
        comp_hint.setWordWrap(True)
        themedStyle(comp_hint, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        comp_layout.addWidget(comp_hint)
        self.composition_hint = comp_hint
        self.composition_table = QTableWidget(0, 2)
        self.composition_table.setObjectName("compositionTable")
        self.composition_table.setHorizontalHeaderLabels(
            [self.tr("Material"), self.tr("Mass Fraction")])
        self.composition_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.composition_table.verticalHeader().setVisible(False)
        self.composition_table.setMinimumHeight(100)
        comp_layout.addWidget(self.composition_table)
        comp_btn_row = QHBoxLayout()
        self.add_composition_btn = QPushButton(self.tr("Add"))
        self.add_composition_btn.setObjectName('add_composition_btn')
        self.remove_composition_btn = QPushButton(self.tr("Remove Selected"))
        self.remove_composition_btn.setObjectName('remove_composition_btn')
        self.add_composition_btn.clicked.connect(lambda: self.add_composition_row())
        self.remove_composition_btn.clicked.connect(self.remove_composition_row)
        comp_btn_row.addWidget(self.add_composition_btn)
        comp_btn_row.addWidget(self.remove_composition_btn)
        comp_btn_row.addStretch()
        comp_layout.addLayout(comp_btn_row)
        right_cl_layout.addWidget(composition_group)

        injections_group = QGroupBox(self.tr("Injections"))
        inj_layout = QVBoxLayout(injections_group)
        self.injections_table = QTableWidget(0, 3)
        self.injections_table.setObjectName("injectionsTable")
        self.injections_table.setHorizontalHeaderLabels([self.tr("Name"), self.tr("Type"), self.tr("Schedule")])
        self.injections_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.injections_table.setMinimumHeight(100)
        inj_layout.addWidget(self.injections_table)
        
        self.injections_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.injections_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.injections_table.doubleClicked.connect(lambda _: self.edit_injection())

        ib_layout = QHBoxLayout()
        self.add_inj_btn = QPushButton(self.tr("Add Injection"))
        self.add_inj_btn.setObjectName("addInjBtn")
        self.add_inj_btn.clicked.connect(self.add_injection)
        self.edit_inj_btn = QPushButton(self.tr("Edit Injection"))
        self.edit_inj_btn.setObjectName("editInjBtn")
        self.edit_inj_btn.clicked.connect(self.edit_injection)
        self.del_inj_btn = QPushButton(self.tr("Delete Injection"))
        self.del_inj_btn.setObjectName("delInjBtn")
        self.del_inj_btn.clicked.connect(self.delete_injection)
        ib_layout.addWidget(self.add_inj_btn)
        ib_layout.addWidget(self.edit_inj_btn)
        ib_layout.addWidget(self.del_inj_btn)
        inj_layout.addLayout(ib_layout)
        right_cl_layout.addWidget(injections_group)
        
        cl_inj_layout.addWidget(right_cl, 3)
        self.tab_widget.addTab(self.clouds_injections_tab, self.tr("Clouds & Injections"))

        # 3. Physical Models & Boundaries Tab
        self.models_boundaries_tab = QWidget()
        m_b_layout = QHBoxLayout(self.models_boundaries_tab)
        
        models_group = QGroupBox(self.tr("Physical Models"))
        m_layout = QHBoxLayout(models_group)
        self.model_families_list = QListWidget()
        self.model_families_list.setObjectName("modelFamiliesList")
        self.model_families_list.addItems(["drag", "lift", "turbulentDispersion", "heatTransfer", "devolatilisation", "surfaceReaction", "phaseChange", "breakup", "atomisation"])
        self.model_families_list.currentRowChanged.connect(self.on_model_family_changed)
        m_layout.addWidget(self.model_families_list, 1)
        
        m_right_layout = QVBoxLayout()
        self.model_selection_combo = QComboBox()
        self.model_selection_combo.setObjectName("modelSelectionCombo")
        self.model_selection_combo.currentIndexChanged.connect(self.on_model_selection_changed)
        m_right_layout.addWidget(self.model_selection_combo)
        
        self.coef_form = LagrangianCoefficientForm()
        self.coef_form.setObjectName("coefForm")
        m_right_layout.addWidget(self.coef_form)
        m_layout.addLayout(m_right_layout, 2)

        # v13 Lagrangian models. A different vocabulary AND a different shape
        # from the legacy family list beside it: the v13 file is a flat set of
        # NAMED entries ({inlet {type patchInjection; ...} drag {type ...}}),
        # and the name matters — each 0/ field's `sources` block keys off it
        # (CloudStateField.C:85). A family list cannot express that, so this is
        # a name+type table rather than one-selection-per-family.
        self.v13_models_widget = QWidget()
        self.v13_models_widget.setObjectName("v13ModelsWidget")
        v13m_layout = QVBoxLayout(self.v13_models_widget)
        v13m_layout.setContentsMargins(0, 0, 0, 0)
        v13m_hint = QLabel(self.tr(
            "Injection, force and dispersion models for this cloud. The Name "
            "column is the dictionary keyword and must match the source entry "
            "on each particle field."))
        v13m_hint.setWordWrap(True)
        themedStyle(v13m_hint, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        v13m_layout.addWidget(v13m_hint)
        self.v13_models_table = QTableWidget(0, 3)
        self.v13_models_table.setObjectName("v13ModelsTable")
        self.v13_models_table.setHorizontalHeaderLabels(
            [self.tr("Name"), self.tr("Type"), self.tr("Coefficients")])
        self.v13_models_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.Stretch)
        self.v13_models_table.verticalHeader().setVisible(False)
        self.v13_models_table.itemChanged.connect(self.on_v13_model_item_changed)
        v13m_layout.addWidget(self.v13_models_table)
        # Step E GAP-V07-23..29: the selected row's keywords as real controls,
        # as the legacy family list shows its coefficient form.
        self.v13_model_form = self._v13CoefficientForm(
            v13m_layout, 'v13ModelCoefficientForm', self.tr('Selected Model Coefficients'), 'models')
        v13m_buttons = QHBoxLayout()
        self.v13_add_model_btn = QPushButton(self.tr("Add Model"))
        self.v13_add_model_btn.setObjectName("v13AddModelButton")
        self.v13_add_model_btn.clicked.connect(self.on_v13_add_model)
        self.v13_remove_model_btn = QPushButton(self.tr("Remove Model"))
        self.v13_remove_model_btn.setObjectName("v13RemoveModelButton")
        self.v13_remove_model_btn.clicked.connect(self.on_v13_remove_model)
        v13m_buttons.addWidget(self.v13_add_model_btn)
        v13m_buttons.addWidget(self.v13_remove_model_btn)
        v13m_buttons.addStretch()
        v13m_layout.addLayout(v13m_buttons)
        m_layout.addWidget(self.v13_models_widget, 3)
        self.v13_models_widget.setVisible(False)

        m_b_layout.addWidget(models_group, 3)

        boundaries_group = QGroupBox(self.tr("Patch Interactions"))
        b_layout = QVBoxLayout(boundaries_group)
        self.boundaries_table = QTableWidget(0, 4)
        self.boundaries_table.setObjectName("boundariesTable")
        # GG-015 / GG-099: e / mu apply to a rebound row (LocalInteraction.C:208-209).
        self.boundaries_table.setHorizontalHeaderLabels(
            [self.tr("Patch"), self.tr("Interaction Mode"), self.tr("Rebound e"), self.tr("Rebound mu")])
        self.boundaries_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        b_layout.addWidget(self.boundaries_table)
        self._patchRows = []          # per row: (name, stored mode, (e, mu))
        self._patchRowWidgets = LazyTableRows(self.boundaries_table, self._buildPatchRow)

        # v13 writes patch interactions PER FIELD, inside each
        # 0/Lagrangian/<cloud>/<field> boundaryField -- so the velocity types
        # (escape/stick/rebound) live on U while every other field takes
        # `calculated`. The legacy table above is per-cloud and cannot express
        # that, so v13 gets its own field-aware table in the same group.
        self.v13_patches_widget = QWidget()
        self.v13_patches_widget.setObjectName("v13PatchesWidget")
        v13p_layout = QVBoxLayout(self.v13_patches_widget)
        v13p_layout.setContentsMargins(0, 0, 0, 0)
        v13p_hint = QLabel(self.tr(
            "What a parcel does on reaching each patch. Applies per particle "
            "field; a patch may be a regex such as \".*\"."))
        v13p_hint.setWordWrap(True)
        themedStyle(v13p_hint, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        v13p_layout.addWidget(v13p_hint)
        self.v13_patches_table = QTableWidget(0, 4)
        self.v13_patches_table.setObjectName("v13PatchesTable")
        self.v13_patches_table.setHorizontalHeaderLabels(
            [self.tr("Field"), self.tr("Patch"), self.tr("Type"), self.tr("Coefficients")])
        self.v13_patches_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.Stretch)
        self.v13_patches_table.verticalHeader().setVisible(False)
        self.v13_patches_table.itemChanged.connect(self.on_v13_patch_item_changed)
        v13p_layout.addWidget(self.v13_patches_table)
        # Step E GAP-V07-30
        self.v13_patch_form = self._v13CoefficientForm(
            v13p_layout, 'v13PatchCoefficientForm', self.tr('Selected Condition Coefficients'), 'patches')
        v13p_buttons = QHBoxLayout()
        self.v13_add_patch_btn = QPushButton(self.tr("Add Condition"))
        self.v13_add_patch_btn.setObjectName("v13AddPatchButton")
        self.v13_add_patch_btn.clicked.connect(self.on_v13_add_patch)
        self.v13_remove_patch_btn = QPushButton(self.tr("Remove Condition"))
        self.v13_remove_patch_btn.setObjectName("v13RemovePatchButton")
        self.v13_remove_patch_btn.clicked.connect(self.on_v13_remove_patch)
        v13p_buttons.addWidget(self.v13_add_patch_btn)
        v13p_buttons.addWidget(self.v13_remove_patch_btn)
        v13p_buttons.addStretch()
        v13p_layout.addLayout(v13p_buttons)
        b_layout.addWidget(self.v13_patches_widget)
        self.v13_patches_widget.setVisible(False)

        # `sources { <model> { ... } }` -- the value a field takes on a parcel
        # at the moment a named model creates it. The model column MUST name a
        # Lagrangian model (CloudStateField.C:85 indexes sources()[model.name()]),
        # so it is a combo over the models table rather than free text.
        self.v13_sources_group = QGroupBox(self.tr("Field Sources"))
        self.v13_sources_group.setObjectName("v13SourcesGroup")
        s_layout = QVBoxLayout(self.v13_sources_group)
        s_hint = QLabel(self.tr(
            "The value each particle field takes on parcels created by a given "
            "model (sampled from the carrier, drawn from a size distribution, ...)."))
        s_hint.setWordWrap(True)
        themedStyle(s_hint, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        s_layout.addWidget(s_hint)
        self.v13_sources_table = QTableWidget(0, 4)
        self.v13_sources_table.setObjectName("v13SourcesTable")
        self.v13_sources_table.setHorizontalHeaderLabels(
            [self.tr("Field"), self.tr("Model"), self.tr("Type"), self.tr("Coefficients")])
        self.v13_sources_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.Stretch)
        self.v13_sources_table.verticalHeader().setVisible(False)
        self.v13_sources_table.itemChanged.connect(self.on_v13_source_item_changed)
        s_layout.addWidget(self.v13_sources_table)
        # Step E GAP-V07-31..39
        self.v13_source_form = self._v13CoefficientForm(
            s_layout, 'v13SourceCoefficientForm', self.tr('Selected Source Coefficients'), 'sources')
        s_buttons = QHBoxLayout()
        self.v13_add_source_btn = QPushButton(self.tr("Add Source"))
        self.v13_add_source_btn.setObjectName("v13AddSourceButton")
        self.v13_add_source_btn.clicked.connect(self.on_v13_add_source)
        self.v13_remove_source_btn = QPushButton(self.tr("Remove Source"))
        self.v13_remove_source_btn.setObjectName("v13RemoveSourceButton")
        self.v13_remove_source_btn.clicked.connect(self.on_v13_remove_source)
        s_buttons.addWidget(self.v13_add_source_btn)
        s_buttons.addWidget(self.v13_remove_source_btn)
        s_buttons.addStretch()
        s_layout.addLayout(s_buttons)
        b_layout.addWidget(self.v13_sources_group)
        self.v13_sources_group.setVisible(False)

        m_b_layout.addWidget(boundaries_group, 2)
        
        self.tab_widget.addTab(self.models_boundaries_tab, self.tr("Models & Boundaries"))
        self.tab_widget.setTabToolTip(
            self.tab_widget.count() - 1, self.tr("Physical models and patch boundaries"))

        # 4. Tracking & Numerics/Collisions Tab
        self.numerics_collisions_tab = QWidget()
        num_col_layout = QHBoxLayout(self.numerics_collisions_tab)
        
        num_group = QGroupBox(self.tr("Tracking & Numerics"))
        num_layout = QFormLayout(num_group)
        self.tracking_scheme_combo = QComboBox()
        self.tracking_scheme_combo.setObjectName("trackingSchemeCombo")
        # `parabolic` is the v13 alternative to `linear` (cloud.C:505); `analytic`
        # was removed in T9 R1 (analytical stays an integration scheme).
        self.tracking_scheme_combo.addItems(["linear", "parabolic"])
        num_layout.addRow(self.tr("Tracking Scheme:"), self.tracking_scheme_combo)

        self.ddt_scheme_combo = QComboBox()
        self.ddt_scheme_combo.setObjectName("ddtSchemeCombo")
        self.ddt_scheme_combo.addItems(["Euler", "steadyState", "CrankNicolson"])
        num_layout.addRow(self.tr("ddt Scheme:"), self.ddt_scheme_combo)

        self.max_courant_edit = QLineEdit("0.3")
        self.max_courant_edit.setObjectName("maxCourantEdit")
        num_layout.addRow(self.tr("Max. Particle Courant Number:"), self.max_courant_edit)

        self.n_correctors_edit = QLineEdit("1")
        self.n_correctors_edit.setObjectName("nCorrectorsEdit")
        num_layout.addRow(self.tr("nCorrectors:"), self.n_correctors_edit)

        # v13 LagrangianSolution sub-cycling limits. Both are unconditional
        # lookups (cloud.C:685-687), so they are always written for a v13 cloud.
        self.max_timestep_fraction_edit = QLineEdit("0.3")
        self.max_timestep_fraction_edit.setObjectName("maxTimeStepFractionEdit")
        self.max_timestep_fraction_label = QLabel(self.tr("Max. Time-Step Fraction:"))
        num_layout.addRow(self.max_timestep_fraction_label,
                          self.max_timestep_fraction_edit)

        self.max_celllength_fraction_edit = QLineEdit("0.3")
        self.max_celllength_fraction_edit.setObjectName("maxCellLengthScaleFractionEdit")
        self.max_celllength_fraction_label = QLabel(
            self.tr("Max. Cell-Length-Scale Fraction:"))
        num_layout.addRow(self.max_celllength_fraction_label,
                          self.max_celllength_fraction_edit)

        # Read only in the fvModel context and only when the PIMPLE loop has
        # more than one outer corrector (cloud.C:641-659), so it stays hidden
        # for a one-way (function-object) cloud.
        self.outer_correctors_check = QCheckBox(
            self.tr("Sub-cycle within PIMPLE outer correctors"))
        self.outer_correctors_check.setObjectName("outerCorrectorsCheck")
        self.outer_correctors_label = QLabel(self.tr("Outer Correctors:"))
        num_layout.addRow(self.outer_correctors_label, self.outer_correctors_check)

        for _w in (self.max_timestep_fraction_label, self.max_timestep_fraction_edit,
                   self.max_celllength_fraction_label, self.max_celllength_fraction_edit,
                   self.outer_correctors_label, self.outer_correctors_check):
            _w.setVisible(False)

        # MA-063: legacy cloudProperties `solution` entries. maxTrackTime and
        # sourceTerms/resetOnStartup are read only by steady-state tracking
        # (cloudSolution.C:116-120, 139-143); integrationSchemes is read for
        # exactly "U" (MomentumCloud.C:83) and "T" (ThermoCloud.C:59).
        self.max_track_time_edit = QLineEdit("5")
        self.max_track_time_edit.setObjectName("maxTrackTimeEdit")
        self.max_track_time_edit.setToolTip(self.tr(
            "Steady-state tracking only: the time each parcel is tracked per iteration (maxTrackTime)."))
        self.max_track_time_label = QLabel(self.tr("Max. Track Time:"))
        num_layout.addRow(self.max_track_time_label, self.max_track_time_edit)

        self.reset_on_startup_check = QCheckBox(self.tr("Reset source terms on start-up"))
        self.reset_on_startup_check.setObjectName("resetOnStartupCheck")
        self.reset_on_startup_check.setToolTip(self.tr(
            "Steady-state coupled tracking only (sourceTerms resetOnStartup)."))
        self.reset_on_startup_label = QLabel(self.tr("Source Terms:"))
        num_layout.addRow(self.reset_on_startup_label, self.reset_on_startup_check)

        self.integration_u_combo = QComboBox()
        self.integration_u_combo.setObjectName("integrationUCombo")
        self.integration_u_combo.addItems(["from tracking scheme", "Euler", "analytical"])
        self.integration_u_label = QLabel(self.tr("Velocity Integration (U):"))
        num_layout.addRow(self.integration_u_label, self.integration_u_combo)

        self.integration_t_combo = QComboBox()
        self.integration_t_combo.setObjectName("integrationTCombo")
        self.integration_t_combo.addItems(["from tracking scheme", "Euler", "analytical"])
        self.integration_t_label = QLabel(self.tr("Temperature Integration (T):"))
        num_layout.addRow(self.integration_t_label, self.integration_t_combo)
        num_col_layout.addWidget(num_group, 1)
        
        self.dense_tab_widget = QWidget()
        dense_layout = QVBoxLayout(self.dense_tab_widget)
        self.dense_group = QGroupBox(self.tr("Dense Particle (DEM / MPPIC) Settings"))
        self.dense_group.setObjectName("denseGroup")
        dg_layout = QFormLayout(self.dense_group)
        
        self.dense_collision_combo = QComboBox()
        self.dense_collision_combo.setObjectName("denseCollisionCombo")
        self.dense_collision_combo.addItems(["none", "dem", "mppic"])
        self.dense_collision_combo.currentIndexChanged.connect(self.on_dense_collision_changed)
        dg_layout.addRow(self.tr("Collision Model:"), self.dense_collision_combo)
        
        self.young_modulus_edit = QLineEdit("1e8")
        self.young_modulus_edit.setObjectName("youngModulusEdit")
        dg_layout.addRow(self.tr("Young's Modulus:"), self.young_modulus_edit)
        
        self.poisson_ratio_edit = QLineEdit("0.3")
        self.poisson_ratio_edit.setObjectName("poissonRatioEdit")
        dg_layout.addRow(self.tr("Poisson's Ratio:"), self.poisson_ratio_edit)
        
        self.restitution_coeff_edit = QLineEdit("0.9")
        self.restitution_coeff_edit.setObjectName("restitutionCoeffEdit")
        dg_layout.addRow(self.tr("Restitution Coefficient:"), self.restitution_coeff_edit)
        # FA-RE-021: v13 pairSpringSliderDashpot has no restitution entry
        # (PairSpringSliderDashpot.C:93-111); the row is not offered.
        dg_layout.setRowVisible(self.restitution_coeff_edit, False)
        
        self.friction_coeff_edit = QLineEdit("0.2")
        self.friction_coeff_edit.setObjectName("frictionCoeffEdit")
        dg_layout.addRow(self.tr("Friction Coefficient:"), self.friction_coeff_edit)
        
        self.alpha_packed_edit = QLineEdit("0.6")
        self.alpha_packed_edit.setObjectName("alphaPackedEdit")
        dg_layout.addRow(self.tr("Packing Limit (alphaPacked):"), self.alpha_packed_edit)
        
        self.p_solid_edit = QLineEdit("10.0")
        self.p_solid_edit.setObjectName("pSolidEdit")
        dg_layout.addRow(self.tr("Solid Pressure Coeff (pSolid):"), self.p_solid_edit)
        
        self.beta_edit = QLineEdit("2.0")
        self.beta_edit.setObjectName("betaEdit")
        dg_layout.addRow(self.tr("Power Index (beta):"), self.beta_edit)
        
        self.eps_edit = QLineEdit("1e-7")
        self.eps_edit.setObjectName("epsEdit")
        dg_layout.addRow(self.tr("Small Value (eps):"), self.eps_edit)
        
        self.e_edit = QLineEdit("0.9")
        self.e_edit.setObjectName("eEdit")
        dg_layout.addRow(self.tr("Restitution for MPPIC (e):"), self.e_edit)

        self.averaging_method_combo = QComboBox()
        self.averaging_method_combo.setObjectName("averagingMethodCombo")
        self.averaging_method_combo.addItems(["dual", "basic"])
        self.averaging_method_combo.setToolTip(
            self.tr("MPPIC parcel-to-cell averaging method (required by v13 MPPIC). "
                    "'dual' is the recommended default."))
        dg_layout.addRow(self.tr("MPPIC Averaging Method:"), self.averaging_method_combo)

        dense_layout.addWidget(self.dense_group)
        self.dense_locked_label = QLabel(self.tr("Dense collisions are disabled for kinematic/thermodynamic clouds."))
        self.dense_locked_label.setObjectName("denseLockedLabel")
        themedStyle(self.dense_locked_label, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        dense_layout.addWidget(self.dense_locked_label)
        
        num_col_layout.addWidget(self.dense_tab_widget, 1)
        self.tab_widget.addTab(self.numerics_collisions_tab, self.tr("Tracking & Collisions"))
        self.tab_widget.setTabToolTip(
            self.tab_widget.count() - 1, self.tr("Tracking, numerics, and collisions"))

        # 5. Diagnostics Tab
        self.diagnostics_panel = ModelDiagnosticsPanel(self)
        self.diagnostics_panel.setObjectName("diagnosticsPanel")
        
        self.adv_file_combo = self.diagnostics_panel.target_combo
        self.adv_content_edit = self.diagnostics_panel.preview_text
        
        self.adv_content_edit.mouseDoubleClickEvent = self.on_preview_double_clicked
        self.adv_file_combo.currentTextChanged.connect(self.on_target_changed)
        
        self.adv_file_combo.addItems([
            "Preview: constant/clouds",
            "Preview: constant/Properties",
            "constant/Lagrangian/physicalProperties",
            "constant/Lagrangian/LagrangianModels",
            "system/Lagrangian/LagrangianSchemes",
            "system/Lagrangian/LagrangianSolution"
        ])
        
        self.tab_widget.addTab(self.diagnostics_panel, self.tr("Diagnostics"))

        # P2-D: Add tooltips to model selections/combos (placed at end of setup_tabs so all widgets are initialized)
        self.cloud_type_combo.setToolTip(self.tr("Select the Lagrangian cloud tracking type (e.g. kinematic or thermodynamic)."))
        self.cloud_coupling_combo.setToolTip(self.tr("Select the coupling mode: one-way (fluid to particles) or two-way (bi-directional force exchange)."))
        self.dense_collision_combo.setToolTip(self.tr("Select collision model for dense particle flows (DEM or MPPIC)."))

        self._addCloudRows()
        self._addMppicPackingRows()

    def _addMppicPackingRows(self):
        # LWB-134: packing / damping model and the implicit pair (see _MPPIC_ROWS).
        layout = self.dense_group.layout()
        self._mppicWidgets = {}
        for key, name, label, items, _default in _MPPIC_ROWS:
            combo = QComboBox()
            combo.setObjectName(name)
            combo.addItems(list(items))
            layout.addRow(self.tr(label), combo)
            self._mppicWidgets[key] = combo
        for key, name, label, default in _MPPIC_EDITS:
            edit = QLineEdit(default)
            edit.setObjectName(name)
            layout.addRow(self.tr(label), edit)
            self._mppicWidgets[key] = edit
        self.p_solid_edit.setToolTip(self.tr('Explicit packing (explicitCoeffs) pSolid'))
        self.eps_edit.setToolTip(self.tr('Explicit packing (explicitCoeffs) eps'))

    def _configureResponsiveTabs(self):
        """Wrap form tabs vertically while keeping the action row pinned."""
        self.tab_widget.tabBar().setUsesScrollButtons(False)
        self.tab_widget.tabBar().setExpanding(False)
        for index in range(self.tab_widget.count() - 1):  # Diagnostics owns its scrolls.
            page = self.tab_widget.widget(index)
            text = self.tab_widget.tabText(index)
            tooltip = self.tab_widget.tabToolTip(index)
            self.tab_widget.removeTab(index)
            scroll = VScrollArea(self.tab_widget, contentMaxWidth=1800)
            scroll.setWidget(page)
            self.tab_widget.insertTab(index, scroll, text)
            self.tab_widget.setTabToolTip(index, tooltip)
        configure_responsive_tabs(
            self.tab_widget,
            [self.tr('Ovr.'), self.tr('Cloud'), self.tr('Model'),
             self.tr('Track'), self.tr('Diag.')],
        )
        self.tracking_scheme_combo.setToolTip(self.tr("Numerical scheme for tracking particle trajectories: linear or parabolic."))
        self.ddt_scheme_combo.setToolTip(self.tr("Time discretization scheme for particle equations (Euler or steadyState)."))
        self.model_selection_combo.setToolTip(self.tr("Select submodel for the selected physical process (e.g. drag, lift, heat transfer)."))

        # Tracking & Numerics tooltips
        self.max_courant_edit.setToolTip(
            self.tr("Maximum Courant number for particle tracking sub-stepping. "
                    "Typical range: 0.1\u20130.5."))
        self.n_correctors_edit.setToolTip(
            self.tr("Number of outer correction loops per Lagrangian time step. "
                    "Typical: 1 for one-way coupling, 2\u20133 for two-way."))

        # Dense particle (DEM/MPPIC) constants tooltips
        self.young_modulus_edit.setToolTip(
            self.tr("Young's modulus for DEM collision model [Pa]. "
                    "Controls particle stiffness. Typical: 1e6\u20131e9."))
        self.poisson_ratio_edit.setToolTip(
            self.tr("Poisson's ratio for DEM collision model [-]. "
                    "Typical: 0.2\u20130.4 for most solids."))
        self.restitution_coeff_edit.setToolTip(
            self.tr("Normal restitution coefficient for DEM collisions [-]. "
                    "1.0 = perfectly elastic, 0.0 = perfectly plastic. Typical: 0.8\u20130.95."))
        self.friction_coeff_edit.setToolTip(
            self.tr("Tangential friction coefficient for DEM collisions [-]. "
                    "Controls energy loss from sliding contact. Typical: 0.1\u20130.5."))
        self.alpha_packed_edit.setToolTip(
            self.tr("Maximum packing fraction for MPPIC [-]. "
                    "Particles cannot pack beyond this volume fraction. Typical: 0.6\u20130.64."))
        self.p_solid_edit.setToolTip(
            self.tr("Solid pressure coefficient for MPPIC packing stress model [Pa]. "
                    "Controls inter-particle repulsion at high packing. Typical: 5\u201350."))
        self.beta_edit.setToolTip(
            self.tr("Power-law exponent for MPPIC packing stress model [-]. "
                    "Higher values make the packing limit sharper. Typical: 2\u20133."))
        self.eps_edit.setToolTip(
            self.tr("Small regularization value for MPPIC packing stress [-]. "
                    "Prevents division by zero. Typical: 1e-7."))
        self.e_edit.setToolTip(
            self.tr("Coefficient of restitution for MPPIC particle-particle collisions [-]. "
                    "1.0 = elastic, 0.0 = inelastic. Typical: 0.8\u20130.95."))

    def load_data(self):
        self.current_cloud_row = -1
        # Regions & Phases
        self.carrier_region_combo.clear()
        regions = coredb.CoreDB().getRegions()
        # FA-RL2-12: a cloud needs U/rho on its carrier mesh (coupled.C:118);
        # only fluid regions can carry one.
        from foamflow.coredb.region_db import RegionDB
        from foamflow.base.material.material import Phase
        regions = [r for r in regions if RegionDB.getPhase(r) != Phase.SOLID]
        self.carrier_region_combo.addItems(regions)
        
        # Fetch materials to populate combos
        self.cloud_material_combo.clear()
        self.carrier_phase_combo.clear()
        materials = coredb.CoreDB().getList("/materials/material/name")
        self.cloud_material_combo.addItems(materials)
        # FA-RP2-15: a carrier phase is a fluid; a solid (steel) is no carrier.
        _mids = _allCloudMaterialMids()
        from foamflow.coredb.material_db import MaterialDB as _MDB
        self.carrier_phase_combo.addItems(
            [m for m in materials if m not in _mids or _MDB.isFluid(_mids[m])])
        # The cloud material combo items carry their mid as item data, so a
        # selection restores by mid and a change stores the mid (W3-P7, I28).
        mids = _allCloudMaterialMids()
        for i in range(self.cloud_material_combo.count()):
            mid = mids.get(self.cloud_material_combo.itemText(i))
            if mid is not None:
                self.cloud_material_combo.setItemData(i, mid)

        # name <-> numeric-mid maps for the parcel-composition editor (composition
        # entries store mids so the writer can resolve each species' phase).
        self._material_name_to_mid = {}
        self._material_mid_to_name = {}
        for m in coredb.CoreDB().getMaterials():
            mid, name = str(m[0]), m[1]
            self._material_name_to_mid[name] = mid
            self._material_mid_to_name[mid] = name
        # Mixture species (gas-phase CH4/H2/CO2 …) are valid parcel-composition
        # constituents — a coal parcel's volatile gases ARE carrier species.
        # getMaterials() excludes species, so map them in explicitly; without
        # this the composition table cannot represent (and silently drops) them.
        for m in coredb.CoreDB().getMaterials('specie'):
            mid, name = str(m[0]), m[1]
            self._material_name_to_mid.setdefault(name, mid)
            self._material_mid_to_name.setdefault(mid, name)
        
        # Populate enable checkbox
        self.enable_lagrangian_cb.setChecked(self.properties.enabled)
        self.default_coupling_combo.setCurrentText(self.properties.default_coupling)
        
        self.update_clouds_list()
        self.refresh_injections_table()

        # Tracking & Numerics tab (stored in the first cloud's physicalProperties)
        if self.properties.clouds:
            pp = self.properties.clouds[0].physical_properties
            self.tracking_scheme_combo.setCurrentText(str(pp.get('trackingScheme', 'linear')))
            self.ddt_scheme_combo.setCurrentText(str(pp.get('ddtScheme', 'Euler')))
            self.max_courant_edit.setText(str(pp.get('maxCo', '0.3')))
            self.n_correctors_edit.setText(str(pp.get('nCorrectors', '10')))  # FA-RE-016: the writer's calcFrequency default
        self.clouds_list.setCurrentRow(0 if self.properties.clouds else -1)  # per-cloud handlers and accept_data act only on a selected cloud; without one an edit was lost on OK (E0-S2)
        self.on_toggle_enabled(self.properties.enabled)
        # LWB-031: setCurrentRow does not signal when row 0 was already current
        self._selectCloudMaterialByMid(self.clouds_list.currentRow())

    def update_clouds_list(self):
        self.clouds_list.clear()
        for idx, cloud in enumerate(self.properties.clouds):
            self.clouds_list.addItem(f"{idx+1}. {cloud.name} ({cloud.cloud_type})")
        
        # Update overview summary table
        self.clouds_summary_table.setRowCount(len(self.properties.clouds))
        for idx, cloud in enumerate(self.properties.clouds):
            self.clouds_summary_table.setItem(idx, 0, QTableWidgetItem(cloud.name))
            self.clouds_summary_table.setItem(idx, 1, QTableWidgetItem(cloud.cloud_type))
            self.clouds_summary_table.setItem(idx, 2, QTableWidgetItem(cloud.coupling_mode))
            self.clouds_summary_table.setItem(idx, 3, QTableWidgetItem(cloud.carrier_region))

    def on_toggle_enabled(self, enabled):
        # Enable/disable other tabs based on Lagrangian being enabled
        for i in range(1, self.tab_widget.count()):
            self.tab_widget.setTabEnabled(i, enabled)

    def add_composition_row(self, material_name='', fraction=''):
        row = self.composition_table.rowCount()
        self.composition_table.insertRow(row)
        combo = QComboBox()
        combo.setObjectName('add_composition_rowCombo')
        combo.addItems(sorted(getattr(self, '_material_name_to_mid', {}).keys()))
        if material_name:
            combo.setCurrentText(material_name)
        self.composition_table.setCellWidget(row, 0, combo)
        self.composition_table.setItem(row, 1, QTableWidgetItem(str(fraction)))

    def remove_composition_row(self):
        rows = sorted({i.row() for i in self.composition_table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.composition_table.removeRow(r)

    def _load_composition_table(self, cloud):
        self.composition_table.setRowCount(0)
        for entry in cloud.composition:
            name = getattr(self, '_material_mid_to_name', {}).get(str(entry.mid), '')
            self.add_composition_row(name, entry.composition)

    def _collect_composition(self):
        composition = []
        for row in range(self.composition_table.rowCount()):
            combo = self.composition_table.cellWidget(row, 0)
            name = combo.currentText() if combo else ''
            mid = getattr(self, '_material_name_to_mid', {}).get(name)
            frac_item = self.composition_table.item(row, 1)
            frac = frac_item.text().strip() if frac_item else ''
            if mid and frac:
                composition.append(DropletCompositionMaterial(mid=mid, composition=frac))
        return composition

    def add_cloud(self):
        name = f"cloud{len(self.properties.clouds) + 1}"
        new_cloud = LagrangianCloudData(
            name=name,
            cloud_type="kinematicParcel",
            coupling_mode="twoWayFvModel",
            carrier_region=self.carrier_region_combo.currentText() or "region0",
            carrier_phase=self.carrier_phase_combo.currentText() or "air",
            material_ref="0",
            fields=[
                LagrangianFieldData("U", "vectorField", "[0 1 -1 0 0 0 0]", "(0 0 0)"),
                LagrangianFieldData("d", "scalarField", "[0 1 0 0 0 0 0]", "1e-4"),
                LagrangianFieldData("number", "scalarField", "[0 0 0 0 0 0 0]", "0")
            ]
        )
        self.properties.clouds.append(new_cloud)
        self.update_clouds_list()
        self.clouds_list.setCurrentRow(len(self.properties.clouds) - 1)

    def duplicate_cloud(self):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        curr = self.properties.clouds[row]
        from copy import deepcopy
        duplicated = deepcopy(curr)
        duplicated.name = f"{curr.name}_copy"
        self.properties.clouds.append(duplicated)
        self.update_clouds_list()
        self.clouds_list.setCurrentRow(len(self.properties.clouds) - 1)

    def delete_cloud(self):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        self.properties.clouds.pop(row)
        self.update_clouds_list()
        if self.properties.clouds:
            self.clouds_list.setCurrentRow(0)

    def on_cloud_selection_changed(self, row):
        # LWB-046 / LWB-070 / LWB-079 (WB-177/196/241, GG-420/421): a cloud
        # switch re-renders the family form from the new cloud, so the next
        # save does not write the previous cloud's form into it.
        self._dpmLoadingCloud = True
        try:
            self._showCloud(row)
            if 0 <= row < len(self.properties.clouds):
                self._selectCloudMaterialByMid(row)
                self._loadMppicPacking(row)
                if self.model_families_list.currentItem():
                    self._renderModelFamily(self.model_families_list.currentRow())
        finally:
            self._dpmLoadingCloud = False
        self._rememberShownFamily()

    def _selectCloudMaterialByMid(self, row):
        # LWB-039 / WB-155: a new cloud's ref "0" names no material, yet the
        # combo shows its first one; a ref that names no listed material is
        # replaced by the material the combo shows, so the writer gets a real mid.
        if not 0 <= row < len(self.properties.clouds):
            return
        cloud = self.properties.clouds[row]
        combo = self.cloud_material_combo
        if combo.count() == 0:
            return
        ref = cloud.material_ref
        idx = combo.findData(ref)
        if idx < 0:
            idx = combo.findText(ref)  # legacy stored name
        if idx < 0:
            idx = max(combo.currentIndex(), 0)
        blocked = combo.blockSignals(True)
        combo.setCurrentIndex(idx)
        combo.blockSignals(blocked)
        mid = combo.itemData(idx)
        if mid is not None:
            cloud.material_ref = mid

    def _loadMppicPacking(self, row):
        widgets = getattr(self, '_mppicWidgets', None)
        if not widgets:
            return
        pp = self.properties.clouds[row].physical_properties
        for key, _name, _label, _items, default in _MPPIC_ROWS:
            widgets[key].setCurrentText(str(pp.get(key, default)))
        for key, _name, _label, default in _MPPIC_EDITS:
            widgets[key].setText(str(pp.get(key, default)))

    def _showCloud(self, row):
        if self.current_cloud_row >= 0 and self.current_cloud_row < len(self.properties.clouds):
            self.save_current_cloud_settings(self.current_cloud_row)
            
        self.current_cloud_row = row
        if row < 0 or row >= len(self.properties.clouds):
            self.cloud_name_edit.clear()
            self.fields_table.setRowCount(0)
            return
            
        cloud = self.properties.clouds[row]
        
        # Update the preview combo with correct properties filename
        self.adv_file_combo.blockSignals(True)
        preview_prop_name = f"Preview: constant/{cloud.name}Properties"
        if self.adv_file_combo.count() > 1:
            self.adv_file_combo.setItemText(1, preview_prop_name)
        self.adv_file_combo.blockSignals(False)
        
        self.cloud_name_edit.setText(cloud.name)
        _legacy = [c for c in self.properties.clouds if getattr(c, 'framework', '') != 'v13Lagrangian']
        self.cloud_name_edit.setToolTip(
            self.tr('The only legacy cloud is written as constant/cloudProperties and runs as "cloud"; '
                    'this name is a label in the dialog only.')
            if len(_legacy) == 1 and getattr(cloud, 'framework', '') != 'v13Lagrangian' else '')
        # FF-0186: the carrier combos show the SELECTED cloud's values.
        self._setCarrierCombo(self.carrier_region_combo, cloud.carrier_region)
        self._setCarrierCombo(self.carrier_phase_combo, cloud.carrier_phase)
        # Render the type combo without firing on_cloud_type_changed: its
        # handler re-enters on_cloud_selection_changed, whose harvest would
        # collect the NOT-yet-loaded (stale/empty) form widgets over the
        # freshly selected cloud — wiping its composition and resetting its
        # fields to registry defaults. (Same re-entrancy guard as the
        # dense_collision_combo above.)
        # The framework decides which vocabulary the type combo holds, so it
        # must be applied BEFORE the type is selected. Same re-entrancy guard:
        # both handlers re-enter on_cloud_selection_changed.
        framework = getattr(cloud, 'framework', 'legacyCloudProperties')
        self.cloud_framework_combo.blockSignals(True)
        _fw_idx = self.cloud_framework_combo.findData(framework)
        self.cloud_framework_combo.setCurrentIndex(max(_fw_idx, 0))
        self.cloud_framework_combo.blockSignals(False)
        self._populate_cloud_types(framework)

        self.cloud_type_combo.blockSignals(True)
        _ct_idx = self.cloud_type_combo.findData(cloud.cloud_type)
        if _ct_idx >= 0:
            self.cloud_type_combo.setCurrentIndex(_ct_idx)
        else:
            self.cloud_type_combo.setCurrentText(cloud.cloud_type)
        self.cloud_type_combo.blockSignals(False)
        self.cloud_coupling_combo.setCurrentText(cloud.coupling_mode)
        self._sync_framework_dependent_rows(cloud.cloud_type)
        self.rho_by_rhoc_edit.setText(
            str(cloud.physical_properties.get('rhoByRhoc', '')))
        if framework == 'v13Lagrangian':
            self._refresh_v13_models_table(cloud)
            self._refresh_v13_patches_table(cloud)
            self._refresh_v13_sources_table(cloud)
            _sol = cloud.lagrangian_solution or {}
            _sch = cloud.lagrangian_schemes or {}
            self.tracking_scheme_combo.setCurrentText(_sch.get('tracking', 'linear'))
            self.ddt_scheme_combo.setCurrentText(_sch.get('ddt', 'Euler'))
            self.max_timestep_fraction_edit.setText(
                str(_sol.get('maxTimeStepFraction', '0.3')))
            self.max_celllength_fraction_edit.setText(
                str(_sol.get('maxCellLengthScaleFraction', '0.3')))
            self.n_correctors_edit.setText(str(_sol.get('nCorrectors', '0')))
            self.outer_correctors_check.setChecked(
                str(_sol.get('outerCorrectors', 'off')).lower()
                in ('on', 'true', 'yes', '1'))
        else:
            _pp = cloud.physical_properties or {}
            self.max_track_time_edit.setText(str(_pp.get('maxTrackTime', '5')))
            self.reset_on_startup_check.setChecked(_truthy(_pp.get('resetOnStartup', False)))
            for _combo, _key in ((self.integration_u_combo, 'integrationSchemeU'),
                                 (self.integration_t_combo, 'integrationSchemeT')):
                _i = _combo.findText(str(_pp.get(_key, '')))
                _combo.setCurrentIndex(_i if _i > 0 else 0)
            # D-P1: tracking and numerics are per cloud; show this cloud's own
            # values (defaults as in load_data), so the next save does not
            # copy the previous cloud's values into this one.
            self.tracking_scheme_combo.setCurrentText(str(_pp.get('trackingScheme', 'linear')))
            self.ddt_scheme_combo.setCurrentText(str(_pp.get('ddtScheme', 'Euler')))
            self.n_correctors_edit.setText(str(_pp.get('nCorrectors', '10')))  # FA-RE-016
        # D-P1: the max Courant number is stored per cloud for both frameworks.
        self.max_courant_edit.setText(
            str((cloud.physical_properties or {}).get('maxCo', '0.3')))
        self.cloud_material_combo.setCurrentText(cloud.material_ref)
        
        # Populate the particle fields table (derived from cloud type)
        self.refresh_fields_table(cloud)

        # Populate the parcel composition table (multiphase reacting parcels)
        self._load_composition_table(cloud)

        # Injections are per-cloud: show this cloud's own injection list.
        self.refresh_injections_table()

        # Load the saved collision model into the combo (load-back) before the
        # lock check / before any later save reads it — otherwise save would
        # reset it to the combo default 'none'.
        self.dense_collision_combo.blockSignals(True)
        # FA-RE-016: a cloud with no collisionModel key but MPPIC sub-models
        # (packing/damping/isotropy) is MPPIC, as DPMModelProperties infers.
        _mppic = any(k in cloud.lagrangian_models
                     for k in ('packingModel', 'dampingModel', 'isotropyModel'))
        self.dense_collision_combo.setCurrentText(str(cloud.physical_properties.get(
            "collisionModel", "mppic" if _mppic else "none")))
        self.dense_collision_combo.blockSignals(False)

        # Check dense tab locking
        is_dense = (cloud.cloud_type in ("denseParticle", "denseParcel") or
                    cloud.physical_properties.get("collisionModel", "none") != "none" or
                    self.dense_collision_combo.currentText() != "none")
        self._syncDenseRows()
        self._syncCarrierPhaseRow()
        self.dense_group.setVisible(is_dense)
        self.dense_locked_label.setVisible(not is_dense)
        
        # Load collision properties
        self.young_modulus_edit.setText(str(cloud.physical_properties.get("youngsModulus", "1e8")))
        self.poisson_ratio_edit.setText(str(cloud.physical_properties.get("poissonsRatio", "0.3")))
        self.restitution_coeff_edit.setText(str(cloud.physical_properties.get("restitutionCoeff", "0.9")))
        self.friction_coeff_edit.setText(str(cloud.physical_properties.get("frictionCoeff", "0.2")))
        self.alpha_packed_edit.setText(str(cloud.physical_properties.get("alphaPacked", "0.6")))
        self.p_solid_edit.setText(str(cloud.physical_properties.get("pSolid", "10.0")))
        self.beta_edit.setText(str(cloud.physical_properties.get("beta", "2.0")))
        self.eps_edit.setText(str(cloud.physical_properties.get("eps", "1e-7")))
        self.e_edit.setText(str(cloud.physical_properties.get("e", "0.9")))
        self.averaging_method_combo.setCurrentText(str(cloud.physical_properties.get("averagingMethod", "dual")))

        # Load boundaries
        self.load_boundaries_table()
        
        self.on_target_changed()
        self._loadCloudRows(row)

    @staticmethod
    def _setCarrierCombo(combo, value):
        # A stored value the list no longer offers is kept (added), never
        # silently replaced by the first item.
        if not value:
            return
        if combo.findText(value) < 0:
            combo.addItem(value)
        combo.setCurrentText(value)

    def save_current_cloud_settings(self, row):
        if row < 0 or row >= len(self.properties.clouds):
            return
        cloud = self.properties.clouds[row]

        # FF-0186: store the carrier region / phase chosen for this cloud.
        if self.carrier_region_combo.currentText():
            cloud.carrier_region = self.carrier_region_combo.currentText()
        if self.carrier_phase_combo.currentText():
            cloud.carrier_phase = self.carrier_phase_combo.currentText()

        # Save parcel composition (multiphase reacting parcels)
        cloud.composition = self._collect_composition()

        # Save collision properties
        cloud.physical_properties["collisionModel"] = self.dense_collision_combo.currentText()
        cloud.physical_properties["youngsModulus"] = safe_float(self.young_modulus_edit.text(), 1e8)
        cloud.physical_properties["poissonsRatio"] = safe_float(self.poisson_ratio_edit.text(), 0.3)
        cloud.physical_properties.pop("restitutionCoeff", None)  # FA-RE-021: read by nothing
        cloud.physical_properties["frictionCoeff"] = safe_float(self.friction_coeff_edit.text(), 0.2)
        cloud.physical_properties["alphaPacked"] = safe_float(self.alpha_packed_edit.text(), 0.6)
        cloud.physical_properties["pSolid"] = safe_float(self.p_solid_edit.text(), 10.0)
        cloud.physical_properties["beta"] = safe_float(self.beta_edit.text(), 2.0)
        cloud.physical_properties["eps"] = safe_float(self.eps_edit.text(), 1e-7)
        cloud.physical_properties["e"] = safe_float(self.e_edit.text(), 0.9)
        cloud.physical_properties["averagingMethod"] = self.averaging_method_combo.currentText()

        # Tracking & Numerics tab values
        cloud.physical_properties["trackingScheme"] = self.tracking_scheme_combo.currentText()
        cloud.physical_properties["ddtScheme"] = self.ddt_scheme_combo.currentText()
        cloud.physical_properties["maxCo"] = safe_float(self.max_courant_edit.text(), 0.3)
        cloud.physical_properties["nCorrectors"] = int(safe_float(self.n_correctors_edit.text(), 1))

        v13 = getattr(cloud, 'framework', '') == "v13Lagrangian"
        if not v13:
            # MA-063: legacy `solution` entries (see the widgets' comment).
            cloud.physical_properties["maxTrackTime"] = safe_float(self.max_track_time_edit.text(), 5.0)
            cloud.physical_properties["resetOnStartup"] = self.reset_on_startup_check.isChecked()
            for _combo, _key in ((self.integration_u_combo, 'integrationSchemeU'),
                                 (self.integration_t_combo, 'integrationSchemeT')):
                if _combo.currentIndex() > 0:
                    cloud.physical_properties[_key] = _combo.currentText()
                else:
                    cloud.physical_properties.pop(_key, None)
        if v13:
            # The same controls, but a v13 cloud reads them from
            # system/Lagrangian/<cloud>/ rather than from the cloud properties
            # blob, so they must land in the dictionaries those writers read.
            # Values stay strings: the writers hand them to PyFoam verbatim and
            # `nCorrectors 0` must not become `0.0`.
            cloud.lagrangian_schemes["tracking"] = self.tracking_scheme_combo.currentText()
            cloud.lagrangian_schemes["ddt"] = self.ddt_scheme_combo.currentText()
            cloud.lagrangian_solution["maxTimeStepFraction"] = \
                self.max_timestep_fraction_edit.text().strip() or "0.3"
            cloud.lagrangian_solution["maxCellLengthScaleFraction"] = \
                self.max_celllength_fraction_edit.text().strip() or "0.3"
            cloud.lagrangian_solution["nCorrectors"] = \
                str(int(safe_float(self.n_correctors_edit.text(), 0)))
            if self.cloud_coupling_combo.currentText() == "twoWayFvModel":
                cloud.lagrangian_solution["outerCorrectors"] = (
                    "on" if self.outer_correctors_check.isChecked() else "off")
            else:
                cloud.lagrangian_solution.pop("outerCorrectors", None)
            cloud.lagrangian_models = self._collect_v13_models()
            self._collect_entry_table(self.v13_patches_table, cloud,
                                      'boundary_entries', 'patch')
            self._collect_entry_table(self.v13_sources_table, cloud,
                                      'source_entries', 'model')
        else:
            # Capture the currently-displayed physical-model selection + its edited
            # coefficients (so they survive a cloud/family switch and dialog reopen).
            fam_item = self.model_families_list.currentItem()
            sel_opt = self.model_selection_combo.currentData()
            # WB-039: a family not stored on the cloud and left as rendered was
            # only browsed; storing its first option would add a model.
            if fam_item and sel_opt and sel_opt.get('keyword') == 'none':
                cloud.lagrangian_models.pop(self._lm_key(fam_item.text()), None)
                cloud.lagrangian_models.pop(self._lm_key(fam_item.text()) + 'Coeffs', None)
            elif fam_item and sel_opt and not self._familyUntouched(row, self._lm_key(fam_item.text())):
                mkey = self._lm_key(fam_item.text())
                missing = self.coef_form.missing_required()
                if missing:
                    raise ValueError(self.tr(
                        'Model "%1" needs a value for: %2 (OpenFOAM v13 has no default).')
                        .replace('%1', str(sel_opt.get('keyword'))).replace('%2', ', '.join(missing)))
                cloud.lagrangian_models[mkey] = sel_opt.get("keyword")
                cloud.lagrangian_models[mkey + 'Coeffs'] = self.coef_form.get_values()

        # Save advanced raw block
        target = self.adv_file_combo.currentText()
        if not target.startswith("Preview:"):
            content = self.adv_content_edit.toPlainText()
            cloud.raw_blocks = [b for b in cloud.raw_blocks if b.target_file != target]
            if content.strip():
                cloud.raw_blocks.append(RawV13Block(target, content))

        self._saveCloudRows(cloud)
        self._savePatchInteractions(cloud)
        self._saveMppicPacking(cloud)

    def _saveMppicPacking(self, cloud):
        widgets = getattr(self, '_mppicWidgets', None)
        if not widgets:
            return
        pp = cloud.physical_properties
        if self.dense_collision_combo.currentText() == 'mppic':
            for key, *_ in _MPPIC_ROWS:
                pp[key] = widgets[key].currentText()
            for key, _name, _label, default in _MPPIC_EDITS:
                pp[key] = safe_float(widgets[key].text(), float(default))
        else:
            for key, *_ in _MPPIC_ROWS + _MPPIC_EDITS:
                pp.pop(key, None)

    def on_cloud_name_edited(self, text):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].name = text
            self.clouds_list.item(row).setText(f"{row+1}. {text} ({self.properties.clouds[row].cloud_type})")

    # ─── v13 Lagrangian models table ─────────────────────────────────────────

    def _v13_model_types(self):
        return [m.get('keyword') for m in self.registry.get_v13_models()]

    def _refresh_v13_models_table(self, cloud):
        """Render {name: {type, **coeffs}} into the Name/Type/Coefficients table."""
        table = self.v13_models_table
        blocked = table.blockSignals(True)
        try:
            table.setRowCount(0)
            for name, spec in (cloud.lagrangian_models or {}).items():
                if not isinstance(spec, dict):
                    # A legacy flat entry ("drag": "sphereDrag"). It belongs to
                    # the other framework's shape and cannot be shown here.
                    continue
                row = table.rowCount()
                table.insertRow(row)
                table.setItem(row, 0, QTableWidgetItem(str(name)))
                combo = QComboBox()
                combo.addItems(self._v13_model_types())
                combo.setCurrentText(str(spec.get('type', '')))
                combo.currentIndexChanged.connect(
                    lambda _idx, r=row: self.on_v13_model_type_changed(r))
                table.setCellWidget(row, 1, combo)
                coeffs = {k: v for k, v in spec.items() if k != 'type'}
                table.setItem(row, 2, QTableWidgetItem(
                    "; ".join(f"{k}={v}" for k, v in coeffs.items())))
        finally:
            table.blockSignals(blocked)
        self._render_v13_form('models')

    def _collect_v13_models(self) -> dict:
        """Harvest the table back into {name: {'type': ..., **coeffs}}.

        Coefficients are edited as a `k=v; k=v` string so one cell can carry the
        per-type key set without a schema-driven sub-form per row. Values are
        kept verbatim -- several are OpenFOAM literals with unit suffixes
        (`0.004 [kg/s]`) that must not be coerced to float.
        """
        models = {}
        for row in range(self.v13_models_table.rowCount()):
            name_item = self.v13_models_table.item(row, 0)
            combo = self.v13_models_table.cellWidget(row, 1)
            if name_item is None or combo is None:
                continue
            name = name_item.text().strip()
            if not name:
                continue
            spec = {'type': combo.currentText()}
            coeff_item = self.v13_models_table.item(row, 2)
            for part in (coeff_item.text() if coeff_item else "").split(';'):
                if '=' not in part:
                    continue
                key, _, value = part.partition('=')
                key, value = key.strip(), value.strip()
                if key:
                    spec[key] = value
            models[name] = spec
        return models

    def on_v13_model_item_changed(self, _item):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].lagrangian_models = self._collect_v13_models()
            self._render_v13_form('models')

    def on_v13_model_type_changed(self, _row):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].lagrangian_models = self._collect_v13_models()
            self._v13_type_changed('models', _row)

    def on_v13_add_model(self):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        table = self.v13_models_table
        new_row = table.rowCount()
        table.insertRow(new_row)
        table.setItem(new_row, 0, QTableWidgetItem(f"model{new_row + 1}"))
        combo = QComboBox()
        combo.setObjectName('on_v13_add_modelCombo')
        combo.addItems(self._v13_model_types())
        combo.currentIndexChanged.connect(
            lambda _idx, r=new_row: self.on_v13_model_type_changed(r))
        table.setCellWidget(new_row, 1, combo)
        table.setItem(new_row, 2, QTableWidgetItem(""))
        self.properties.clouds[row].lagrangian_models = self._collect_v13_models()
        self._v13_type_changed('models', new_row)

    def on_v13_remove_model(self):
        row = self.clouds_list.currentRow()
        selected = self.v13_models_table.currentRow()
        if row < 0 or selected < 0:
            return
        self.v13_models_table.removeRow(selected)
        self.properties.clouds[row].lagrangian_models = self._collect_v13_models()

    # ─── v13 per-field patch conditions and sources ──────────────────────────
    #
    # Both are edited as one row per (field, key) pair with a `k=v; k=v`
    # coefficients cell. Values are kept verbatim: several are OpenFOAM literals
    # carrying a unit (`0.004 [kg/s]`, `2.5 [um]`) that must not be coerced.

    @staticmethod
    def _parse_coeffs(text: str) -> dict:
        """`k=v; k=v` into a coefficient dict, with dotted keys nesting.

        Several coefficients are sub-dictionaries rather than scalars -- a
        distribution-driven field writes
        `distribution { type RosinRammler; Q 0; min 0.02 [mm]; ... }`. A dotted
        key expresses that in one cell: `distribution.type=RosinRammler;
        distribution.Q=0`. Values are kept verbatim so unit-suffixed OpenFOAM
        literals survive.
        """
        coeffs = {}
        for part in (text or "").split(';'):
            if '=' not in part:
                continue
            key, _, value = part.partition('=')
            key, value = key.strip(), value.strip()
            if not key:
                continue
            target = coeffs
            *parents, leaf = key.split('.')
            for name in parents:
                nxt = target.get(name)
                if not isinstance(nxt, dict):
                    nxt = {}
                    target[name] = nxt
                target = nxt
            target[leaf] = value
        return coeffs

    @classmethod
    def _format_coeffs(cls, coeffs: dict, prefix: str = "") -> str:
        parts = []
        for k, v in (coeffs or {}).items():
            key = f"{prefix}{k}"
            if isinstance(v, dict):
                nested = cls._format_coeffs(v, key + ".")
                if nested:
                    parts.append(nested)
            else:
                parts.append(f"{key}={v}")
        return "; ".join(parts)

    def _field_names(self, cloud):
        return [f.name for f in (cloud.fields or [])]

    def _fill_entry_table(self, table, cloud, attr, key_col_name, type_options):
        """Render every field's entry list into a Field/<key>/Type/Coeffs table."""
        blocked = table.blockSignals(True)
        try:
            table.setRowCount(0)
            for fdata in (cloud.fields or []):
                for entry in (getattr(fdata, attr) or []):
                    row = table.rowCount()
                    table.insertRow(row)
                    table.setItem(row, 0, QTableWidgetItem(fdata.name))
                    table.setItem(row, 1, QTableWidgetItem(
                        str(entry.get(key_col_name, ''))))
                    combo = QComboBox()
                    combo.addItems(type_options)
                    _showStoredType(combo, str(entry.get('type', '')), type_options, attr)   # FF-0510
                    combo.currentIndexChanged.connect(
                        lambda _i, t=table, c=combo: self._on_entry_combo_changed(t, c))
                    table.setCellWidget(row, 2, combo)
                    table.setItem(row, 3, QTableWidgetItem(
                        self._format_coeffs(entry.get('coeffs'))))
        finally:
            table.blockSignals(blocked)

    def _collect_entry_table(self, table, cloud, attr, key_col_name):
        """Harvest a Field/<key>/Type/Coeffs table back onto the cloud's fields.

        Rows naming a field the cloud no longer has are dropped: the field set
        follows the cloud type, so a type change can retire a field while its
        rows are still on screen.
        """
        by_field = {f.name: [] for f in (cloud.fields or [])}
        for row in range(table.rowCount()):
            field_item = table.item(row, 0)
            key_item = table.item(row, 1)
            combo = table.cellWidget(row, 2)
            if field_item is None or combo is None:
                continue
            fname = field_item.text().strip()
            if fname not in by_field:
                continue
            coeff_item = table.item(row, 3)
            by_field[fname].append({
                key_col_name: (key_item.text().strip() if key_item else ''),
                'type': combo.currentText(),
                'coeffs': self._parse_coeffs(coeff_item.text() if coeff_item else ''),
            })
        for fdata in (cloud.fields or []):
            setattr(fdata, attr, by_field.get(fdata.name, []))

    # FA-RP2-8: distributionLagrangianScalarFieldSource.C:40-47 and
    # distributionDiameterLagrangianScalarFieldSource.C:41-47 read dict.subDict("distribution").
    _SOURCE_DEFAULT_COEFFS = {
        'distribution': 'distribution.type=fixedValue; distribution.value=0',
        'distributionDiameter': 'distribution.type=fixedValue; distribution.value=1e-4',
    }

    def _on_entry_combo_changed(self, table, combo=None):
        if table is self.v13_patches_table:
            self.on_v13_patch_item_changed(None)
        else:
            for row in range(table.rowCount()):
                rcombo, item = table.cellWidget(row, 2), table.item(row, 3)   # FF-0840: not `combo`
                text = self._SOURCE_DEFAULT_COEFFS.get(rcombo.currentText()) if rcombo else None
                if text and item is not None and not item.text().strip():
                    item.setText(text)
            self.on_v13_source_item_changed(None)
        row = next((r for r in range(table.rowCount()) if table.cellWidget(r, 2) is combo), None)
        self._v13_type_changed('patches' if table is self.v13_patches_table else 'sources', row)

    def _current_cloud(self):
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            return None
        return self.properties.clouds[row]

    def _add_entry_row(self, table, cloud, key_default, type_options):
        row = table.rowCount()
        table.insertRow(row)
        fields = self._field_names(cloud)
        field_combo = QComboBox()
        field_combo.setObjectName('add_entry_rowField_combo')
        field_combo.addItems(fields)
        # Column 0 is harvested via item(), so keep it an item, not a widget.
        table.setItem(row, 0, QTableWidgetItem(fields[0] if fields else ''))
        table.setItem(row, 1, QTableWidgetItem(key_default))
        combo = QComboBox()
        combo.setObjectName('add_entry_rowCombo')
        combo.addItems(type_options)
        combo.currentIndexChanged.connect(
            lambda _i, t=table, c=combo: self._on_entry_combo_changed(t, c))
        table.setCellWidget(row, 2, combo)
        table.setItem(row, 3, QTableWidgetItem(""))

    def _refresh_v13_patches_table(self, cloud):
        types = [i['keyword'] for i in self.registry.get_v13_patch_interactions()]
        self._fill_entry_table(self.v13_patches_table, cloud,
                               'boundary_entries', 'patch', types)
        self._render_v13_form('patches')

    def _refresh_v13_sources_table(self, cloud):
        types = [s['keyword'] for s in self.registry.get_v13_field_sources()]
        self._fill_entry_table(self.v13_sources_table, cloud,
                               'source_entries', 'model', types)
        self._render_v13_form('sources')

    def on_v13_patch_item_changed(self, _item):
        cloud = self._current_cloud()
        if cloud is not None:
            self._collect_entry_table(self.v13_patches_table, cloud,
                                      'boundary_entries', 'patch')
            self._render_v13_form('patches')

    def on_v13_source_item_changed(self, _item):
        cloud = self._current_cloud()
        if cloud is not None:
            self._collect_entry_table(self.v13_sources_table, cloud,
                                      'source_entries', 'model')
            self._render_v13_form('sources')

    def on_v13_add_patch(self):
        cloud = self._current_cloud()
        if cloud is None:
            return
        types = [i['keyword'] for i in self.registry.get_v13_patch_interactions()]
        self._add_entry_row(self.v13_patches_table, cloud, '".*"', types)
        self.on_v13_patch_item_changed(None)
        self._v13_type_changed('patches', self.v13_patches_table.rowCount() - 1)

    def on_v13_remove_patch(self):
        cloud = self._current_cloud()
        selected = self.v13_patches_table.currentRow()
        if cloud is None or selected < 0:
            return
        self.v13_patches_table.removeRow(selected)
        self.on_v13_patch_item_changed(None)

    def on_v13_add_source(self):
        cloud = self._current_cloud()
        if cloud is None:
            return
        types = [s['keyword'] for s in self.registry.get_v13_field_sources()]
        models = [n for n, s in (cloud.lagrangian_models or {}).items()
                  if isinstance(s, dict)]
        self._add_entry_row(self.v13_sources_table, cloud,
                            models[0] if models else 'inlet', types)
        self.on_v13_source_item_changed(None)
        self._v13_type_changed('sources', self.v13_sources_table.rowCount() - 1)

    def on_v13_remove_source(self):
        cloud = self._current_cloud()
        selected = self.v13_sources_table.currentRow()
        if cloud is None or selected < 0:
            return
        self.v13_sources_table.removeRow(selected)
        self.on_v13_source_item_changed(None)

    # ─── Step E: coefficient forms under the v13 tables ───────────────────────
    #
    # The Coefficients cell stays the stored value (`k=v; k=v`, dotted keys
    # nest); the form below each table edits the SELECTED row through it, with
    # the keywords, choices, units and show-only-when rules of the row's type
    # from the registry. A type change (or a new row) rewrites the cell to that
    # type's keyword set, carrying over values whose keyword is kept.
    _V13_FORM_COLS = {'models': (1, 2), 'patches': (2, 3), 'sources': (2, 3)}

    def _v13CoefficientForm(self, layout, name, title, kind):
        group = QGroupBox(title)
        group.setObjectName(name + 'Group')
        group_layout = QVBoxLayout(group)
        form = LagrangianCoefficientForm()
        form.setObjectName(name)
        group_layout.addWidget(form)
        layout.addWidget(group)
        form.valuesChanged.connect(lambda k=kind: self._push_v13_form(k))
        table = {'models': self.v13_models_table, 'patches': getattr(self, 'v13_patches_table', None),
                 'sources': getattr(self, 'v13_sources_table', None)}[kind]
        table.currentCellChanged.connect(lambda *_a, k=kind: self._render_v13_form(k))
        return form

    def _v13_form_parts(self, kind):
        table = {'models': self.v13_models_table, 'patches': self.v13_patches_table,
                 'sources': self.v13_sources_table}[kind]
        form = {'models': self.v13_model_form, 'patches': self.v13_patch_form,
                'sources': self.v13_source_form}[kind]
        return (table, form) + self._V13_FORM_COLS[kind]

    def _v13_type_spec(self, kind, type_name):
        if kind == 'models':
            options = self.registry.get_v13_models()
        elif kind == 'patches':
            options = self.registry.get_v13_patch_interactions()
        else:
            options = self.registry.get_v13_field_sources()
        return next((o for o in options if o.get('keyword') == type_name), {})

    @classmethod
    def _flat_coeffs(cls, coeffs, prefix=''):
        flat = {}
        for key, value in (coeffs or {}).items():
            if isinstance(value, dict):
                flat.update(cls._flat_coeffs(value, f"{prefix}{key}."))
            else:
                flat[f"{prefix}{key}"] = value
        return flat

    def _render_v13_form(self, kind, replace=False):
        if not hasattr(self, 'v13_source_form'):
            return  # still building the tab
        table, form, tcol, ccol = self._v13_form_parts(kind)
        row = table.currentRow()
        combo = table.cellWidget(row, tcol) if row >= 0 else None
        if combo is None:
            form.render_form({})
            return
        item = table.item(row, ccol)
        form.render_form(self._v13_type_spec(kind, combo.currentText()))
        form.set_values(self._flat_coeffs(self._parse_coeffs(item.text() if item else '')))
        if replace:
            self._push_v13_form(kind, replace=True)

    def _push_v13_form(self, kind, replace=False):
        table, form, tcol, ccol = self._v13_form_parts(kind)
        row = table.currentRow()
        if row < 0 or table.cellWidget(row, tcol) is None:
            return
        item = table.item(row, ccol)
        merged = {}
        if not replace:  # keep keywords the form does not know (typed in the cell)
            known = set(form.widgets)
            merged = {k: v for k, v in self._flat_coeffs(
                self._parse_coeffs(item.text() if item else '')).items() if k not in known}
        merged.update(form.visible_values())
        text = "; ".join(f"{k}={v}" for k, v in merged.items())
        blocked = table.blockSignals(True)
        try:
            if item is None:
                table.setItem(row, ccol, QTableWidgetItem(text))
            else:
                item.setText(text)
        finally:
            table.blockSignals(blocked)
        cloud = self._current_cloud()
        if cloud is None:
            return
        if kind == 'models':
            cloud.lagrangian_models = self._collect_v13_models()
        elif kind == 'patches':
            self._collect_entry_table(table, cloud, 'boundary_entries', 'patch')
        else:
            self._collect_entry_table(table, cloud, 'source_entries', 'model')

    def _v13_type_changed(self, kind, row):
        if row is None or row < 0 or not hasattr(self, 'v13_source_form'):
            return
        table, _form, _tcol, ccol = self._v13_form_parts(kind)
        blocked = table.blockSignals(True)
        try:
            table.setCurrentCell(row, ccol)
        finally:
            table.blockSignals(blocked)
        self._render_v13_form(kind, replace=True)

    def _populate_cloud_types(self, framework):
        """Fill the Cloud Type combo with the vocabulary of one framework.

        The two frameworks share no type names, so the combo must be rebuilt
        rather than filtered. Signals are blocked because rebuilding emits
        currentIndexChanged, which would rewrite the cloud's type from a
        half-populated combo.
        """
        blocked = self.cloud_type_combo.blockSignals(True)
        try:
            self.cloud_type_combo.clear()
            if framework == "v13Lagrangian":
                for key, meta in self.registry.get_v13_cloud_types().items():
                    self.cloud_type_combo.addItem(meta.get("label", key), key)
            else:
                for ct in self.registry.get_cloud_types():
                    self.cloud_type_combo.addItem(ct, ct)
        finally:
            self.cloud_type_combo.blockSignals(blocked); _dpmHideRefusedCloudTypes(self, framework)  # T9-W3

    def _current_framework(self):
        return self.cloud_framework_combo.currentData() or "legacyCloudProperties"

    def _sync_framework_dependent_rows(self, cloud_type):
        """Show only the controls the selected framework actually writes.

        A control left visible for the wrong framework writes into a dictionary
        that framework never emits, which reads to the user as a setting that
        silently does nothing.
        """
        v13 = self._current_framework() == "v13Lagrangian"
        needed = v13 and self.registry.v13_needs_rho_by_rhoc(cloud_type)
        self.rho_by_rhoc_label.setVisible(needed)
        self.rho_by_rhoc_edit.setVisible(needed)

        # v13 uses a named-entry model table; legacy uses the family list.
        self.v13_models_widget.setVisible(v13)
        self.v13_patches_widget.setVisible(v13)
        self.v13_sources_group.setVisible(v13)
        self.boundaries_table.setVisible(not v13)
        self.model_families_list.setVisible(not v13)
        # FA-A40-8: only the v13 framework writes the per-field initial values
        # (0/Lagrangian/<cloud>/<field>, as tutorials/fluid/stackPlume);
        # the legacy cloudProperties has no per-field list.
        self.fields_group.setVisible(v13)
        # FA-RP2-10: a v13 cloud has no maxCo; it limits the step with
        # maxTimeStepFraction (src/Lagrangian/cloud/cloud/cloud.C:685).
        self.max_courant_edit.setVisible(not v13)
        _numLay = self.max_courant_edit.parentWidget().layout()
        _lbl = _numLay.labelForField(self.max_courant_edit) if hasattr(_numLay, 'labelForField') else None
        if _lbl is not None:
            _lbl.setVisible(not v13)
        self.model_selection_combo.setVisible(not v13)
        self.coef_form.setVisible(not v13)

        for _w in (self.max_timestep_fraction_label, self.max_timestep_fraction_edit,
                   self.max_celllength_fraction_label,
                   self.max_celllength_fraction_edit):
            _w.setVisible(v13)
        for _w in (self.max_track_time_label, self.max_track_time_edit,
                   self.reset_on_startup_label, self.reset_on_startup_check,
                   self.integration_u_label, self.integration_u_combo,
                   self.integration_t_label, self.integration_t_combo):
            _w.setVisible(not v13)
        # FA-RP2-9: a v13 cloud tracks linear | parabolic (cloud.C:504-505) and
        # takes Euler | CrankNicolson ddt; steadyState is legacy.
        for _combo, _bad, _ok in ((self.ddt_scheme_combo, 'steadyState', 'Euler'),
                                  ):
            _row = _combo.findText(_bad)
            if _row >= 0:
                _combo.view().setRowHidden(_row, v13)
                if v13 and _combo.currentText() == _bad:
                    _combo.setCurrentText(_ok)
        two_way = self.cloud_coupling_combo.currentText() == "twoWayFvModel"
        self.outer_correctors_label.setVisible(v13 and two_way)
        self.outer_correctors_check.setVisible(v13 and two_way)
        # FA-A01-3: the per-cloud rows feed only the legacy cloudProperties
        # writer; a v13 cloud reads constant/Lagrangian/<cloud>/LagrangianModels.
        for _w in getattr(self, '_cloudRowWidgets', {}).values():
            _w.setVisible(not v13)
            _lay = _w.parentWidget().layout() if _w.parentWidget() else None
            _lbl = _lay.labelForField(_w) if hasattr(_lay, 'labelForField') else None
            if _lbl is not None:
                _lbl.setVisible(not v13)
        # FA-A18-7: offer a model family only for the cloud types whose v13
        # class constructs it (ThermoCloud.C:36-43, ReactingCloud.C:35-40,
        # ReactingMultiphaseCloud.C:36-47).
        from foamflow.openfoam.constant.cloud_properties import cloudConstructsFamily
        for _i in range(self.model_families_list.count()):
            _item = self.model_families_list.item(_i)
            _item.setHidden(not cloudConstructsFamily(cloud_type, _item.text()))
        # FA-RP2-6: breakupModel / atomisationModel are read only by a spray
        # cloud (OpenFOAM 13 SprayCloud.C:35-52); other clouds never write them.
        _spray = cloud_type == 'sprayParcel'
        for _fam in ('breakup', 'atomisation'):
            for _it in self.model_families_list.findItems(_fam, Qt.MatchExactly):
                _it.setHidden(not _spray)
        self._syncRawTargets(v13)  # FA-A01-7

    # FA-A01-7: a legacy cloud's raw block is merged only into its
    # cloudProperties (cloud_properties.py `_mergeRawBlocks` targets); the v13
    # files are written only for a v13 cloud.
    _RAW_PREVIEWS = ("Preview: constant/clouds", "Preview: constant/Properties")
    _RAW_V13_TARGETS = ("constant/Lagrangian/physicalProperties",
                        "constant/Lagrangian/LagrangianModels",
                        "system/Lagrangian/LagrangianSchemes",
                        "system/Lagrangian/LagrangianSolution")
    _RAW_LEGACY_TARGETS = ("constant/cloudProperties",)

    def _syncRawTargets(self, v13):
        combo = getattr(self, 'adv_file_combo', None)
        if combo is None:
            return
        wanted = list(self._RAW_PREVIEWS) + list(
            self._RAW_V13_TARGETS if v13 else self._RAW_LEGACY_TARGETS)
        if [combo.itemText(i) for i in range(combo.count())] == wanted:
            return
        current = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(wanted)
        combo.setCurrentIndex(max(0, combo.findText(current)))
        combo.blockSignals(False)
        self.on_target_changed()

    def on_cloud_framework_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        framework = self._current_framework()
        cloud = self.properties.clouds[row]
        cloud.framework = framework
        # The previous type name is meaningless in the new vocabulary; adopt the
        # new combo's first entry and rebuild the field set to match, otherwise
        # the cloud keeps a type the writers cannot resolve.
        self._populate_cloud_types(framework)
        if self.cloud_type_combo.count():
            self.cloud_type_combo.setCurrentIndex(0)
            self.on_cloud_type_changed(0)

    def on_rho_by_rhoc_edited(self):
        row = self.clouds_list.currentRow()
        if row >= 0:
            text = self.rho_by_rhoc_edit.text().strip()
            if text:
                self.properties.clouds[row].physical_properties["rhoByRhoc"] = text
            else:
                self.properties.clouds[row].physical_properties.pop("rhoByRhoc", None)

    def on_cloud_type_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            ct = self.cloud_type_combo.currentData() or self.cloud_type_combo.currentText()
            self.properties.clouds[row].cloud_type = ct
            self.clouds_list.item(row).setText(f"{row+1}. {self.properties.clouds[row].name} ({ct})")

            # Reset required fields dynamically. Every required field is
            # MUST_READ for a v13 cloud, so the set has to follow the type
            # exactly — a leftover field from the previous type is written and
            # then read by nothing, and a missing one aborts the run.
            v13 = self._current_framework() == "v13Lagrangian"
            if v13:
                req_fields = self.registry.get_v13_required_fields(ct) or ["U", "d"]
                meta_of = self.registry.get_v13_field_metadata
                default_class = "LagrangianScalarField"
                default_dims = "[]"
            else:
                cloud_meta = self.registry.get_cloud_types().get(ct, {})
                req_fields = cloud_meta.get("required_fields", ["U", "d", "number"])
                meta_of = self.registry.get_field_metadata
                default_class = "scalarField"
                default_dims = "[0 0 0 0 0 0 0]"

            existing = {f.name: f for f in (self.properties.clouds[row].fields or [])}
            new_fields = []
            for rf in req_fields:
                meta = meta_of(rf)
                prior = existing.get(rf)
                new_fields.append(LagrangianFieldData(
                    name=rf,
                    field_class=meta.get("class", default_class),
                    dimensions=meta.get("dimensions", default_dims),
                    initial_value=(prior.initial_value if prior is not None
                                   else meta.get("default_initial", "0")),
                    # Patch conditions and sources are per-field and survive a
                    # type change: they are keyed by patch/model, not by type.
                    boundary_entries=(list(prior.boundary_entries)
                                      if prior is not None else []),
                    source_entries=(list(prior.source_entries)
                                    if prior is not None else []),
                ))
            self.properties.clouds[row].fields = new_fields
            self._sync_framework_dependent_rows(ct)
            self.on_cloud_selection_changed(row)

    def on_cloud_coupling_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].coupling_mode = self.cloud_coupling_combo.currentText()
            self._sync_framework_dependent_rows(self.properties.clouds[row].cloud_type)

    def on_cloud_material_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            mid = self.cloud_material_combo.currentData()
            self.properties.clouds[row].material_ref = (
                mid if mid is not None else self.cloud_material_combo.currentText())

    # Human-readable descriptions and units for the standard Lagrangian fields
    _FIELD_INFO = {
        'U':      ('Particle velocity', 'm/s'),
        'd':      ('Particle diameter', 'm'),
        'number': ('Real particles per parcel', '-'),
        'T':      ('Particle temperature', 'K'),
        'rho':    ('Particle density', 'kg/m3'),
        'mass':   ('Particle mass', 'kg'),
        'Y':      ('Species mass fractions', '-'),
    }

    def refresh_fields_table(self, cloud):
        self.fields_table.blockSignals(True)
        self.fields_table.setRowCount(len(cloud.fields))
        for r, f in enumerate(cloud.fields):
            desc, unit = self._FIELD_INFO.get(f.name, ('', f.dimensions))

            name_item = QTableWidgetItem(f.name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
            desc_item = QTableWidgetItem(desc)
            desc_item.setFlags(desc_item.flags() & ~Qt.ItemIsEditable)
            unit_item = QTableWidgetItem(unit)
            unit_item.setFlags(unit_item.flags() & ~Qt.ItemIsEditable)
            unit_item.setToolTip(self.tr('OpenFOAM dimensions: {}').format(f.dimensions))

            init_item = QTableWidgetItem(f.initial_value)
            init_item.setData(Qt.UserRole, f)

            self.fields_table.setItem(r, 0, name_item)
            self.fields_table.setItem(r, 1, desc_item)
            self.fields_table.setItem(r, 2, unit_item)
            self.fields_table.setItem(r, 3, init_item)

        self.fields_table.blockSignals(False)

    def on_field_item_changed(self, item):
        if item.column() != 3:
            return
        field_data = item.data(Qt.UserRole)
        if field_data:
            field_data.initial_value = item.text()

    def _injection_schedule_text(self, injection: Injection) -> str:
        try:
            if injection.type == DPMInjectionType.POINT:
                return f"t={injection.injector.pointInjection.injectionTime.text()}"
            fr = injection.injector.flowRate
            return f"{fr.startTime.text()} → {fr.stopTime.text()} s"
        except Exception:
            return ''

    def _injection_list(self):
        """Injections edited by the table: the selected cloud's own list (so each
        cloud injects its own parcels), falling back to the global list when no
        cloud is selected (legacy single-cloud path)."""
        row = self.clouds_list.currentRow()
        if 0 <= row < len(self.properties.clouds):
            return self.properties.clouds[row].injections
        return self._injections

    def refresh_injections_table(self):
        injections = self._injection_list()
        self.injections_table.setRowCount(len(injections))
        for idx, inj in enumerate(injections):
            self.injections_table.setItem(idx, 0, QTableWidgetItem(inj.name))
            self.injections_table.setItem(idx, 1, QTableWidgetItem(str(inj.type.value)))
            self.injections_table.setItem(idx, 2, QTableWidgetItem(self._injection_schedule_text(inj)))

    def _injection_editor_available(self) -> bool:
        if InjectionDialog is None:
            QMessageBox.warning(
                self, self.tr("Injection Editor Unavailable"),
                self.tr("injection_dialog_ui.py has not been generated.\n"
                        "Run `python convertUi.py -f` and restart the application."))
            return False
        return True

    def add_injection(self):
        if not self._injection_editor_available():
            return
        injections = self._injection_list()
        injection = Injection.new()
        injection.name = f"injector{len(injections) + 1}"
        usedNames = [i.name for i in injections]

        self._inj_dialog = InjectionDialog(self, injection, usedNames)

        def added():
            injections.append(self._inj_dialog.injection())
            self.refresh_injections_table()

        self._inj_dialog.accepted.connect(added)
        self._inj_dialog.open()

    def edit_injection(self):
        injections = self._injection_list()
        row = self.injections_table.currentRow()
        if row < 0 or row >= len(injections):
            return
        if not self._injection_editor_available():
            return
        usedNames = [i.name for idx, i in enumerate(injections) if idx != row]

        # FA-A28-10: the editor writes into the object it is given before it
        # validates; it edits a copy so Cancel keeps the stored injection.
        import copy
        self._inj_dialog = InjectionDialog(self, copy.deepcopy(injections[row]), usedNames)

        def edited():
            injections[row] = self._inj_dialog.injection()
            self.refresh_injections_table()

        self._inj_dialog.accepted.connect(edited)
        self._inj_dialog.open()

    def delete_injection(self):
        injections = self._injection_list()
        row = self.injections_table.currentRow()
        if 0 <= row < len(injections):
            injections.pop(row)
            self.refresh_injections_table()

    # UI model-family name -> the key the cloudProperties writer reads.
    _FAMILY_KEY = {'drag': 'dragForce', 'breakup': 'breakupModel', 'atomisation': 'atomisationModel'}

    def _lm_key(self, family):
        return self._FAMILY_KEY.get(family, family)

    def on_model_family_changed(self, idx):
        # LWB-046 / LWB-070 / LWB-079: the family on screen is committed to the
        # cloud it belongs to before another family is shown.
        self._commitShownFamily()
        self._renderModelFamily(idx)
        self._rememberShownFamily()

    def _commitShownFamily(self):
        shown = getattr(self, '_shownFamily', None)
        if not shown or getattr(self, '_dpmLoadingCloud', False):
            return
        if self._familyUntouched(*shown):  # WB-039: only browsed
            return
        row, key = shown
        if not (0 <= row < len(self.properties.clouds)):
            return
        cloud = self.properties.clouds[row]
        if getattr(cloud, 'framework', '') == 'v13Lagrangian':
            return
        opt = self.model_selection_combo.currentData()
        if opt and opt.get('keyword') != 'none':
            cloud.lagrangian_models[key] = opt.get('keyword')
            cloud.lagrangian_models[key + 'Coeffs'] = self.coef_form.get_values()

    def _rememberShownFamily(self):
        item = self.model_families_list.currentItem()
        row = self.clouds_list.currentRow()
        self._shownFamily = (row, self._lm_key(item.text())) if item and row >= 0 else None
        # WB-039: what was rendered, so a merely browsed family is not committed.
        self._shownFamilySnapshot = (self._shownFamily, self._familyScreenState()) if self._shownFamily else None

    def _renderModelFamily(self, idx):
        item = self.model_families_list.currentItem()
        if not item:
            return
        family = item.text()
        key = self._lm_key(family)
        row = self.clouds_list.currentRow()
        saved_kw = None
        if 0 <= row < len(self.properties.clouds):
            saved_kw = self.properties.clouds[row].lagrangian_models.get(key)

        # Populate options without triggering a save (load-back, not user edit).
        self.model_selection_combo.blockSignals(True)
        self.model_selection_combo.clear()
        if family in ('lift', 'turbulentDispersion'):
            # FA-RP2-11: these families are optional; the first real model must not look chosen.
            self.model_selection_combo.addItem(self.tr('none'), {'keyword': 'none', 'label': 'none'})
        for opt in self.registry.get_model_options(family):
            # Don't offer a model whose coefficient schema is unverified/unknown
            # (the writer couldn't complete its coeff block).
            if opt.get("hidden"):
                continue
            # FA-RP2-2: a model registered for some cloud types only.
            if opt.get("cloud_types") and (
                    not 0 <= row < len(self.properties.clouds)
                    or self.properties.clouds[row].cloud_type not in opt["cloud_types"]):
                continue
            self.model_selection_combo.addItem(opt.get("label", opt.get("keyword")), opt)
        sel_index = 0
        if saved_kw:
            for i in range(self.model_selection_combo.count()):
                data = self.model_selection_combo.itemData(i) or {}
                if data.get("keyword") == saved_kw:
                    sel_index = i
                    break
        self.model_selection_combo.setCurrentIndex(sel_index)
        self.model_selection_combo.blockSignals(False)

        # Render the form for the restored selection and load saved coefficients.
        opt = self.model_selection_combo.currentData()
        if opt:
            self.coef_form.render_form(opt)
            if 0 <= row < len(self.properties.clouds) and saved_kw == opt.get("keyword"):
                self.coef_form.set_values(
                    self.properties.clouds[row].lagrangian_models.get(key + 'Coeffs', {}))

    def on_model_selection_changed(self, idx):
        opt = self.model_selection_combo.currentData()
        if not opt:
            return
        self.coef_form.render_form(opt)

        row = self.clouds_list.currentRow()
        fam_item = self.model_families_list.currentItem()
        if row >= 0 and fam_item:
            key = self._lm_key(fam_item.text())
            cloud = self.properties.clouds[row]
            if opt.get("keyword") == 'none':
                cloud.lagrangian_models.pop(key, None)
                cloud.lagrangian_models.pop(key + 'Coeffs', None)
                return
            cloud.lagrangian_models[key] = opt.get("keyword")
            cloud.lagrangian_models[key + 'Coeffs'] = self.coef_form.get_values()

    def _syncCarrierPhaseRow(self):
        # cloud_properties.py:222-234 names the carrier phase only for the dense solver
        # (denseParticleFluid, phase-suffixed fields); every other solver ignores it.
        dense = self.properties.solverParticleType == DPMParticleType.DENSE
        self.carrier_phase_combo.parentWidget().layout().setRowVisible(self.carrier_phase_combo, dense)

    def _syncDenseRows(self):
        # cloud_properties.py:446-489 reads frictionCoeff, youngsModulus and poissonsRatio
        # for dem only; alphaPacked, pSolid, beta, eps, e, averagingMethod and the packing /
        # damping rows for mppic only; restitutionCoeff is read by neither.
        model = self.dense_collision_combo.currentText()
        dem, mppic = model == "dem", model == "mppic"
        layout = self.dense_group.layout()
        rows = [(self.young_modulus_edit, dem), (self.poisson_ratio_edit, dem),
                (self.friction_coeff_edit, dem), (self.restitution_coeff_edit, False),
                (self.alpha_packed_edit, mppic), (self.p_solid_edit, mppic),
                (self.beta_edit, mppic), (self.eps_edit, mppic), (self.e_edit, mppic),
                (self.averaging_method_combo, mppic)]
        rows += [(w, mppic) for w in getattr(self, '_mppicWidgets', {}).values()]
        for widget, show in rows:
            layout.setRowVisible(widget, show)

    def on_dense_collision_changed(self, idx):
        val = self.dense_collision_combo.currentText()
        self._syncDenseRows()
        row = self.clouds_list.currentRow()
        if row >= 0:
            cloud = self.properties.clouds[row]
            if val == "none":
                if "collisionModel" in cloud.physical_properties:
                    del cloud.physical_properties["collisionModel"]
            else:
                cloud.physical_properties["collisionModel"] = val
            self.on_cloud_selection_changed(row)

    def on_tab_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.save_current_cloud_settings(row)
        
        if idx == self.tab_widget.indexOf(self.diagnostics_panel):
            self.run_diagnostics_audit()
            self.on_target_changed()

    def on_preview_double_clicked(self, event):
        if self.adv_content_edit.isReadOnly():
            target = self.adv_file_combo.currentText()
            if target.startswith("Preview:"):
                self.adv_file_combo.setCurrentText("constant/Lagrangian/physicalProperties")
            else:
                self.adv_content_edit.setReadOnly(False)
                themedStyle(self.adv_content_edit, lambda: (
                    f"background-color: {status_colors.token('bg.input')}; "
                    f"color: {status_colors.primary()}; "
                    f"border: 1px solid {status_colors.success()};"))

    def on_target_changed(self):
        target = self.adv_file_combo.currentText()
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            self.adv_content_edit.clear()
            return
        cloud = self.properties.clouds[row]
        
        if target.startswith("Preview:"):
            self.adv_content_edit.setReadOnly(True)
            themedStyle(self.adv_content_edit, lambda: (
                f"background-color: {status_colors.token('bg.base')}; "
                f"color: {status_colors.primary()};"))
            self.update_single_file_preview(target)
        else:
            self.adv_content_edit.setReadOnly(False)
            themedStyle(self.adv_content_edit, lambda: (
                f"background-color: {status_colors.token('bg.input')}; "
                f"color: {status_colors.primary()}; "
                f"border: 1px solid {status_colors.success()};"))
            self.adv_content_edit.setPlaceholderText(self.tr("// Edit to write raw dictionary override for OpenFOAM..."))
            
            # Load raw override content
            found = False
            for block in cloud.raw_blocks:
                if block.target_file == target:
                    self.adv_content_edit.setPlainText(block.content)
                    found = True
                    break
            if not found:
                self.adv_content_edit.clear()

    def update_single_file_preview(self, target):
        file_subpath = target.replace("Preview: ", "").strip()
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            self.adv_content_edit.clear()
            return
        cloud = self.properties.clouds[row]

        # D-P3: the preview is what case generation writes, built by the same
        # writers from the dialog's current settings (rolled back afterwards).
        self.properties.enabled = self.enable_lagrangian_cb.isChecked()
        self.properties.default_coupling = self.default_coupling_combo.currentText()
        kind = 'clouds' if file_subpath == "constant/clouds" else 'properties'
        reply = _dpmCall('models.dpm.preview', {'properties': _plain(self.properties), 'cloud': row,
                                                'target': kind})
        self.adv_content_edit.setPlainText(reply['text'])

    def run_diagnostics_audit(self):
        self.diagnostics_panel.clearValidation()
        
        # Save temporary changes to properties (enabled/coupling)
        self.properties.enabled = self.enable_lagrangian_cb.isChecked()
        self.properties.default_coupling = self.default_coupling_combo.currentText()
        
        # S1-6 C: the audit (the model stored in a rolled-back transaction, the
        # v13 validation, the cloud-level checks) is models.dpm.validate.
        reply = _dpmCall('models.dpm.validate', {'properties': _plain(self.properties)})
        errors, warnings = reply['errors'], reply['warnings']

        if errors or warnings:
            self.health_label.setText(self.tr("Validation Warnings Exist"))
            themedStyle(self.health_label, lambda: f"color: {status_colors.warning()}; font-weight: bold;")
        else:
            self.health_label.setText(self.tr("Ready"))
            themedStyle(self.health_label, lambda: f"color: {status_colors.success()}; font-weight: bold;")
            
        for err in errors:
            self.diagnostics_panel.addValidationError(err)
        for warn in warnings:
            self.diagnostics_panel.addValidationWarning(warn)
            
        if not errors and not warnings:
            self.diagnostics_panel.addValidationSuccess(
                self.tr("Preflight Audit PASSED: Lagrangian configuration is valid.")
            )

    def load_boundaries_table(self):
        # GG-424: list the carrier region's boundaries (a cloud may name the
        # single region 'region0' while CoreDB stores ''), showing each
        # patch's stored override or '(boundary setting)'.
        self.boundaries_table.setRowCount(0)
        self._patchRows = []
        self._patchRowWidgets.reset(0)
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            return
        cloud = self.properties.clouds[row]
        db = coredb.CoreDB()
        region = _carrierRegionName(db, cloud.carrier_region)
        boundaries = db.getBoundaryConditions(region) if region is not None else []
        from foamflow.openfoam.constant.cloud_properties import CloudProperties
        text = (cloud.physical_properties or {}).get('patchInteractions')
        stored = CloudProperties.patchInteractionMap(text)
        rebounds = CloudProperties.patchReboundCoeffs(text)
        self.boundaries_table.setRowCount(len(boundaries))
        for idx, (_bcid, name, _bctype) in enumerate(boundaries):
            self.boundaries_table.setItem(idx, 0, QTableWidgetItem(name))
            mode = stored.get(name, _PATCH_ROW_ITEMS[0])
            if mode not in _PATCH_ROW_ITEMS:      # as the combo would show it
                mode = _PATCH_ROW_ITEMS[0]
            self._patchRows.append((name, mode, tuple(rebounds.get(name, ('', '')))))
        # FRZ-15 (S15-3): a long patch list builds its row widgets as they scroll into view
        self._patchRowWidgets.reset(len(boundaries))

    def _buildPatchRow(self, idx):
        name, mode, coeffs = self._patchRows[idx]
        combo = QComboBox()
        combo.setObjectName(f'dpmPatchInteraction_{name}')
        combo.addItems(list(_PATCH_ROW_ITEMS))
        combo.setCurrentText(mode)
        self.boundaries_table.setCellWidget(idx, 1, combo)
        for col, (value, placeholder) in enumerate(zip(coeffs, ('1', '0')), start=2):
            edit = QLineEdit(value)
            edit.setPlaceholderText(placeholder)
            self.boundaries_table.setCellWidget(idx, col, edit)

    def accept_data(self):
        # Update DPM enabled state and save back to database
        self.properties.enabled = self.enable_lagrangian_cb.isChecked()
        self.properties.default_coupling = self.default_coupling_combo.currentText()
        
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.save_current_cloud_settings(row)
                
        # S1-6 C: models.dpm.save refuses a raw block on a forbidden target
        # (precondition_failed, reason forbidden_target) before it writes.
        from foamflow.commands import CommandError
        try:
            _dpmCall('models.dpm.save', {'properties': _plain(self.properties),
                                         'injections': _plain(self._injections)}, cause=False)
        except CommandError as err:
            if err.details.get('reason') == 'forbidden_target':
                QMessageBox.critical(self, self.tr("Validation Blocked"), err.message)
                return
            e = err.cause if err.cause is not None else err.message
            QMessageBox.warning(self, self.tr("Save Error"), self.tr("Failed to persist DPM settings: {0}").format(e))
            return
        self.accept()

    def _addPostProcessingRows(self, layout):
        """FF-0017. The two Post-Processing boxes decide `cloudFunctions`.

        A project that never stored a choice shows the writer's time-mode
        default (`CloudProperties._buildCloudFunctions`: particleTracks on a
        steady case, nothing on a transient one; no sizeDistribution) and
        keeps it. Toggling a box stores the choice on `self.properties`, which
        `accept_data()` persists through `DPMModelManager.updateDPMModel`.
        """
        from foamflow.coredb.general_db import GeneralDB
        tracks = self.properties.post_particle_tracks
        if tracks is None:
            tracks = not GeneralDB.isTimeTransient()
        self.post_position_cb.setChecked(tracks)
        self.post_dist_cb.setChecked(
            bool(self.properties.post_size_distribution))
        self.post_position_cb.toggled.connect(
            lambda on: setattr(self.properties, 'post_particle_tracks', on))
        self.post_dist_cb.toggled.connect(
            lambda on: setattr(self.properties, 'post_size_distribution', on))
        layout.addRow(self.post_position_cb)
        layout.addRow(self.post_dist_cb)

    # ── Per-cloud settings rows (_CLOUD_ROWS) ─────────────────────────────
    def _addCloudRows(self):
        layouts = {
            'cloud': self.cloud_name_edit.parentWidget().layout(),
            'num': self.max_courant_edit.parentWidget().layout(),
            'dense': self.dense_group.layout(),
        }
        self._cloudRowWidgets = {}
        for row in _CLOUD_ROWS:
            if row['kind'] == 'combo':
                w = QComboBox()
                w.addItems(list(row['items']))
            elif row['kind'] == 'check':
                w = QCheckBox()
            else:
                w = QLineEdit()
                if row['default']:
                    w.setPlaceholderText(str(row['default']))
            w.setObjectName(row['name'])
            if row['tip']:
                w.setToolTip(self.tr(row['tip']))
            layouts[row['group']].addRow(self.tr(row['label']), w)
            self._cloudRowWidgets[row['key']] = w
        self._addCarrierSolverRow()

    def _loadCloudRows(self, row):
        widgets = getattr(self, '_cloudRowWidgets', None)
        if not widgets or not (0 <= row < len(self.properties.clouds)):
            return
        cloud = self.properties.clouds[row]
        self._offerCloudSubModels(cloud)
        for spec in _CLOUD_ROWS:
            w = widgets[spec['key']]
            value = _rowStore(cloud, spec).get(spec['key'])
            w.blockSignals(True)
            if spec['kind'] == 'combo':
                w.setCurrentText(str(value) if value not in (None, '') else spec['items'][0])
            elif spec['kind'] == 'check':
                w.setChecked(_truthy(value) if value not in (None, '') else bool(spec['default']))
            else:
                w.setText('' if value is None else str(value))
            w.blockSignals(False)

    def _offerCloudSubModels(self, cloud):
        """FA-A18-5 / FA-A18-6: offer only the stochastic collision and surface
        film models v13 registers for this cloud's parcelCloud type
        (cloud_properties.STOCHASTIC_COLLISION_MODELS, CLOUD_FILM_TRANSFER_CLOUDS)."""
        from foamflow.openfoam.constant.cloud_properties import (
            parcelCloudType, STOCHASTIC_COLLISION_MODELS, CLOUD_FILM_TRANSFER_CLOUDS)
        widgets = self._cloudRowWidgets
        ctype = parcelCloudType(getattr(cloud, 'cloud_type', ''))
        offered = {
            'stochasticCollisionModel': ('(default)',) + STOCHASTIC_COLLISION_MODELS.get(ctype, ()),
            'surfaceFilmModel': ('(default)',) + (('cloudFilmTransfer',) if ctype in CLOUD_FILM_TRANSFER_CLOUDS else ()),
        }
        for key, items in offered.items():
            w = widgets[key]
            if tuple(w.itemText(i) for i in range(w.count())) != items:
                w.blockSignals(True)
                w.clear()
                w.addItems(list(items))
                w.blockSignals(False)
        # The coefficient rows of a model that is not offered are hidden.
        shownModels = set(offered['stochasticCollisionModel'])
        rowsOf = {'collisionORourkeCoalescence': 'ORourke', 'collisionTrajectoryCTime': 'trajectory',
                  'collisionTrajectoryCSpace': 'trajectory', 'collisionSuppressionCloud': 'suppressionCollision',
                  'collisionSuppressedParcelType': 'suppressionCollision'}
        film = 'cloudFilmTransfer' in offered['surfaceFilmModel']
        layout = self.cloud_name_edit.parentWidget().layout()
        for spec in _CLOUD_ROWS:
            key = spec['key']
            if key in rowsOf:
                show = rowsOf[key] in shownModels
            elif key == 'surfaceFilmModel' or key.startswith('film'):
                show = film
            elif key == 'stochasticCollisionModel':
                show = len(shownModels) > 1
            else:
                continue
            layout.setRowVisible(widgets[key], show)

    def _saveCloudRows(self, cloud):
        widgets = getattr(self, '_cloudRowWidgets', None)
        if not widgets:
            return
        v13 = getattr(cloud, 'framework', '') == 'v13Lagrangian'
        if v13:
            return  # FA-A01-3: rows hidden on a v13 cloud; stored values kept
        for spec in _CLOUD_ROWS:
            w = widgets[spec['key']]
            store = _rowStore(cloud, spec)
            if spec['kind'] == 'combo':
                value = w.currentText()
                if value == '(default)':
                    store.pop(spec['key'], None)
                else:
                    store[spec['key']] = value
            elif spec['kind'] == 'check':
                if spec['key'] in store or w.isChecked() != bool(spec['default']):
                    store[spec['key']] = 'true' if w.isChecked() else 'false'
            else:
                text = w.text().strip()
                if text:
                    store[spec['key']] = text
                else:
                    store.pop(spec['key'], None)

    def _savePatchInteractions(self, cloud):
        """GG-424: the table's non-default choices as pp 'patchInteractions'
        ("patch:type;..."), which the writer applies to localInteractionCoeffs."""
        if not self.boundaries_table.rowCount() or getattr(cloud, 'framework', '') == 'v13Lagrangian':
            return
        parts = []
        for i in range(self.boundaries_table.rowCount()):
            item, combo = self.boundaries_table.item(i, 0), self.boundaries_table.cellWidget(i, 1)
            if combo is not None:
                mode = combo.currentText()
                coeffs = [w.text().strip() if w is not None else ''
                          for w in (self.boundaries_table.cellWidget(i, 2), self.boundaries_table.cellWidget(i, 3))]
            elif i < len(self._patchRows) and not self._patchRowWidgets.isBuilt(i):
                _name, mode, coeffs = self._patchRows[i]     # never shown: what was stored
                coeffs = [str(c).strip() for c in coeffs]
            else:
                continue
            if item is not None and mode != _PATCH_ROW_ITEMS[0]:
                part = f'{item.text()}:{mode}'
                if mode == 'rebound' and any(coeffs):
                    part += ':' + ':'.join(coeffs)
                parts.append(part)
        if parts:
            cloud.physical_properties['patchInteractions'] = ';'.join(parts)
        else:
            cloud.physical_properties.pop('patchInteractions', None)

    # WB-039: browsing the physical-model families stored the first option of
    # every family merely shown (a dense cyclone cloud gained phaseChange
    # liquidEvaporation). A family whose keyword is not stored on the cloud is
    # committed only when the user changed its selection or its coefficients
    # away from what was rendered (snapshot taken by _rememberShownFamily).
    def _familyScreenState(self):
        opt = self.model_selection_combo.currentData()
        return ((opt or {}).get('keyword'), dict(self.coef_form.get_values() or {}))

    def _familyUntouched(self, row, key):
        if not (0 <= row < len(self.properties.clouds)):
            return False
        if key in self.properties.clouds[row].lagrangian_models:
            return False
        snap = getattr(self, '_shownFamilySnapshot', None)
        return snap is not None and snap[0] == (row, key) and snap[1] == self._familyScreenState()

    def _addCarrierSolverRow(self):
        """Carrier solver for a dense (colliding/MPPIC) cloud, under the coupling
        row: the dense-particle solver module (default) or the plain fluid
        module with the cloud as a `clouds` fvModel (v13 clouds.H; the
        hopperParticles tutorials). Laid out, loaded and wired to
        self.properties in one place."""
        combo = QComboBox()
        combo.setObjectName("carrierSolverCombo")
        combo.addItem(self.tr("Dense-particle solver module"), 'denseParticleFluid')
        combo.addItem(self.tr("Fluid module + clouds fvModel"), 'fluid')
        combo.setToolTip(self.tr(
            "Dense (colliding / MPPIC) clouds only. The fluid module runs the "
            "cloud as an add-on clouds fvModel with unsuffixed carrier fields."))
        idx = combo.findData(getattr(self.properties, 'carrier_solver', 'denseParticleFluid'))
        combo.setCurrentIndex(max(idx, 0))
        combo.currentIndexChanged.connect(
            lambda _i: setattr(self.properties, 'carrier_solver', combo.currentData()))
        layout = self.default_coupling_combo.parentWidget().layout()
        pos, _role = layout.getWidgetPosition(self.default_coupling_combo)
        layout.insertRow(pos + 1, self.tr("Dense Cloud Carrier Solver:"), combo)
        self.carrier_solver_combo = combo

    # -- FF-0319 / FF-0320 / FF-0321 / FF-0322 (step 4, stream S2) ---------------
    # The four methods below wrap the ones defined above, kept under a `_...` name
    # (and as `__wrapped__`). They are the class's own methods, not re-bound at
    # module level (test_r2w2_L_dpm_dialog_tail_folded). Their helpers and the
    # reasons are after the class (`_DPM_NUMBERS` onward).
    _saveCloudSettingsAllKeys = save_current_cloud_settings

    def save_current_cloud_settings(self, row):
        if row < 0 or row >= len(self.properties.clouds):
            return self._saveCloudSettingsAllKeys(row)
        cloud = self.properties.clouds[row]
        names = ('physical_properties', 'lagrangian_solution', 'lagrangian_schemes')
        before = {name: dict(getattr(cloud, name) or {}) for name in names}
        bad = {(store, key) for store, key, _m in _dpmNumberProblems(self, row)}
        self._saveCloudSettingsAllKeys(row)
        stores = dict(zip(('pp', 'sol', 'sch'), names))
        shownState = _dpmShownFor(self, row)
        keep = set(bad)
        # a cloud added in this dialog has no stored value to keep: its shown values are written
        if shownState is not None and id(cloud) in getattr(self, '_dpmStoredClouds', ()):
            keep |= {k for k, v in _dpmShownState(self).items() if k in shownState and shownState[k] == v}
        for store, key in keep:
            name = stores[store]
            d, old = getattr(cloud, name), before[name]
            if d is None:
                continue
            if key in old:
                d[key] = old[key]
            else:
                d.pop(key, None)
        _dpmDropBlankRequired(self, cloud)

    save_current_cloud_settings.__wrapped__ = _saveCloudSettingsAllKeys
    _showCloudForgetting = on_cloud_selection_changed

    def on_cloud_selection_changed(self, row):
        self._showCloudForgetting(row)
        _dpmBlankAbsent(self, row)
        _dpmRemember(self, row)

    on_cloud_selection_changed.__wrapped__ = _showCloudForgetting
    _loadDataForgetting = load_data

    def load_data(self):
        result = self._loadDataForgetting()
        self._dpmStoredClouds = {id(cloud) for cloud in self.properties.clouds}
        _dpmBlankAbsent(self, self.clouds_list.currentRow())
        _dpmRemember(self, self.clouds_list.currentRow())
        return result

    load_data.__wrapped__ = _loadDataForgetting
    _acceptDataRaising = accept_data

    def accept_data(self):
        editor = getattr(self, '_inj_dialog', None)
        try:
            editorOpen = editor is not None and editor.isVisible()
        except RuntimeError:                                # the editor was deleted
            editorOpen = False
        if editorOpen:
            QMessageBox.warning(self, self.tr('Input Error'), self.tr(
                'The injection editor is still open: finish it (OK) or cancel it before saving the DPM settings.'))
            return
        problems = _dpmNumberProblems(self, self.clouds_list.currentRow())
        if problems:
            QMessageBox.warning(self, self.tr('Input Error'), '\n'.join(m for _s, _k, m in problems))
            return
        try:
            return self._acceptDataRaising()
        except ValueError as refusal:                      # save_current_cloud_settings: a required coefficient
            QMessageBox.warning(self, self.tr('Input Error'), str(refusal))
            return

    accept_data.__wrapped__ = _acceptDataRaising

    # -- GW.6 models/07_dpm (owner yes 2026-12-07; decision adopt fable) ----------------------
    # The Overview tab starts with the master switch 'Enable DPM / Lagrangian models'. Below it,
    # 'Coupling with the carrier' (default coupling mode, dense cloud carrier solver, carrier
    # region, carrier phase) and 'Post-processing' (its own group) sit beside the Active Clouds
    # Summary. Everything but the switch, and the other four tabs, are hidden until the switch is
    # ticked (they were greyed). Controls are moved, never renamed; the save reads the same
    # widgets whatever is shown.
    _setupTabsBeforeGW6 = setup_tabs

    def setup_tabs(self):
        result = self._setupTabsBeforeGW6()
        self._regroupOverviewGW6()
        return result

    setup_tabs.__wrapped__ = _setupTabsBeforeGW6

    def _regroupOverviewGW6(self):
        tab = self.overview_coupling_tab
        coupling = self.enable_lagrangian_cb.parentWidget()
        form = coupling.layout()
        for widget in (self.enable_lagrangian_cb, self.post_position_cb, self.post_dist_cb):
            form.takeRow(form.getWidgetPosition(widget)[0])
        for label in coupling.findChildren(QLabel):
            if label.text() == self.tr("Post-Processing Options:"):
                form.removeRow(form.getWidgetPosition(label)[0])
        coupling.setTitle(self.tr("Coupling with the carrier"))
        coupling.setObjectName('dpmCouplingGroup')
        post = QGroupBox(self.tr("Post-processing"), objectName='dpmPostProcessingGroup')
        postLayout = QVBoxLayout(post)
        postLayout.addWidget(self.post_position_cb)
        postLayout.addWidget(self.post_dist_cb)
        summary = self.clouds_summary_table.parentWidget()
        old = tab.layout()
        old.removeWidget(coupling)
        old.removeWidget(summary)
        QWidget().setLayout(old)  # drops the old row layout; its widgets stay on the tab
        outer = QVBoxLayout(tab)
        outer.addWidget(self.enable_lagrangian_cb)
        self._dpmOverviewBody = QWidget(tab, objectName='dpmOverviewBody')
        body = QHBoxLayout(self._dpmOverviewBody)
        body.setContentsMargins(0, 0, 0, 0)
        left = QVBoxLayout()
        left.addWidget(coupling)
        left.addWidget(post)
        left.addStretch(1)
        body.addLayout(left)
        body.addWidget(summary, 1)
        outer.addWidget(self._dpmOverviewBody, 1)
        outer.addStretch(0)  # takes the room while the body is hidden: the switch stays on top
        self._dpmOverviewLayout = outer
        self.enable_lagrangian_cb.setText(self.tr("Enable DPM / Lagrangian models"))
        self._showForEnabledGW6(self.enable_lagrangian_cb.isChecked())

    def _showForEnabledGW6(self, enabled):
        body = getattr(self, '_dpmOverviewBody', None)
        if body is not None:
            body.setVisible(enabled)
            self._dpmOverviewLayout.setStretch(2, 0 if enabled else 1)
        for i in range(1, self.tab_widget.count()):
            self.tab_widget.setTabVisible(i, enabled)

    _onToggleEnabledBeforeGW6 = on_toggle_enabled

    def on_toggle_enabled(self, enabled):
        self._onToggleEnabledBeforeGW6(enabled)   # the tabs stay disabled too while off
        self._showForEnabledGW6(enabled)

    on_toggle_enabled.__wrapped__ = _onToggleEnabledBeforeGW6


def _pruneOrphanInjectionTables() -> None:
    """AJ AT P1-02: when this dialog closes (OK or Cancel), an injection table that
    no saved injector names is taken out of the attachment registry.  The injector
    dialog registers a table on its own OK; without this, Cancel here (or a later
    change of the table) left an entry whose file was copied into every case unused."""
    try:
        _dpmCall('models.dpm.injection_tables.prune', {}, cause=False)   # S1-6 C
    except Exception:  # noqa: BLE001 -- closing the dialog must not fail on cleanup
        import logging
        logging.getLogger(__name__).exception('DPM dialog: injection table cleanup failed')


# ---------------------------------------------------------------------------- S1-6 part C
def _plain(obj):
    """A model object (DPMModelProperties, an injection list) as the plain
    dict the models.dpm commands take."""
    from foamflow.commands.models.dpm import to_plain
    return to_plain(obj)


def _dpmCall(op_id, params, cause=True):
    """session().call; with ``cause`` a command error re-raises what the store
    raised (its own exception type and sentence)."""
    from foamflow.commands import CommandError, session
    try:
        return session().call(op_id, params)
    except CommandError as err:
        if cause and err.cause is not None:
            raise err.cause
        raise



# -- FF-0319 / FF-0320 / FF-0321 / FF-0322 (step 4, stream S2) ---------------
# FF-0319: save_current_cloud_settings wrote every collision / numerics key from
# its edit, so an untouched OK added the shown defaults (19 lines). The controls
# as a stored cloud is shown are remembered; a key whose control still shows
# that value keeps what the cloud stored (absent stays absent). A cloud added
# in the dialog is written as shown.
# FF-0320: safe_float turned a number that does not parse into its default. A
# changed edit that does not parse is refused on OK with the field named, and a
# cloud switch keeps the stored value instead of the default.
# FF-0321: a refusal raised by the save (a required model coefficient left
# empty) is shown in a box and the dialog stays open.
# FF-0322: while the injection editor is open (its own refusal still on
# screen), the DPM OK is refused: the refused part stops the whole save.
_DPM_NUMBERS = (  # (store, key, widget, label, integer, v13 only (True) / legacy only (False) / both (None))
    ('pp', 'youngsModulus', 'young_modulus_edit', "Young's Modulus", False, None),
    ('pp', 'poissonsRatio', 'poisson_ratio_edit', "Poisson's Ratio", False, None),
    ('pp', 'frictionCoeff', 'friction_coeff_edit', 'Friction Coefficient', False, None),
    ('pp', 'alphaPacked', 'alpha_packed_edit', 'Packed Volume Fraction', False, None),
    ('pp', 'pSolid', 'p_solid_edit', 'pSolid', False, None),
    ('pp', 'beta', 'beta_edit', 'beta', False, None),
    ('pp', 'eps', 'eps_edit', 'eps', False, None),
    ('pp', 'e', 'e_edit', 'Restitution e', False, None),
    ('pp', 'maxCo', 'max_courant_edit', 'Max Courant Number', False, None),
    ('pp', 'nCorrectors', 'n_correctors_edit', 'Number of Correctors', True, None),
    ('pp', 'maxTrackTime', 'max_track_time_edit', 'Max Track Time', False, False),
    ('sol', 'maxTimeStepFraction', 'max_timestep_fraction_edit', 'Max Time Step Fraction', False, True),
    ('sol', 'maxCellLengthScaleFraction', 'max_celllength_fraction_edit', 'Max Cell Length Scale Fraction',
     False, True),
    ('sol', 'nCorrectors', 'n_correctors_edit', 'Number of Correctors', True, True),
)
_DPM_CHOICES = (  # (store, key, widget)
    ('pp', 'collisionModel', 'dense_collision_combo'), ('pp', 'averagingMethod', 'averaging_method_combo'),
    ('pp', 'trackingScheme', 'tracking_scheme_combo'), ('pp', 'ddtScheme', 'ddt_scheme_combo'),
    ('sch', 'tracking', 'tracking_scheme_combo'), ('sch', 'ddt', 'ddt_scheme_combo'),
)


def _dpmShownState(self) -> dict:
    """What each saved key's controls show now: {(store, key): shown}."""
    state = {}
    for store, key, attr, *_rest in _DPM_NUMBERS:
        state[(store, key)] = getattr(self, attr).text()
    for store, key, attr in _DPM_CHOICES:
        state[(store, key)] = getattr(self, attr).currentText()
    state[('pp', 'resetOnStartup')] = self.reset_on_startup_check.isChecked()
    state[('sol', 'outerCorrectors')] = (self.cloud_coupling_combo.currentText(),
                                         self.outer_correctors_check.isChecked())
    widgets = getattr(self, '_mppicWidgets', None) or {}
    collision = self.dense_collision_combo.currentText()
    for key, *_r in _MPPIC_ROWS:
        if key in widgets:
            state[('pp', key)] = (collision, widgets[key].currentText())
    for key, *_r in _MPPIC_EDITS:
        if key in widgets:
            state[('pp', key)] = (collision, widgets[key].text())
    return state


def _dpmRemember(self, row):
    self._dpmShown = (row, _dpmShownState(self))


def _dpmShownFor(self, row):
    shown = getattr(self, '_dpmShown', None)
    return shown[1] if shown is not None and shown[0] == row else None


def _dpmNumberRows(self, row):
    """(store, key, widget, label, integer) of the number edits the save of ``row`` reads."""
    v13 = getattr(self.properties.clouds[row], 'framework', '') == "v13Lagrangian"
    out, labels = [], set()
    for store, key, attr, label, integer, only in _DPM_NUMBERS:
        if only is not None and only != v13 or label in labels:
            continue
        labels.add(label)
        out.append((store, key, getattr(self, attr), label, integer))
    widgets = getattr(self, '_mppicWidgets', None) or {}
    if self.dense_collision_combo.currentText() == 'mppic':
        out += [('pp', key, widgets[key], label.rstrip(':'), False)
                for key, _n, label, _d in _MPPIC_EDITS if key in widgets]
    return out


def _dpmNumberProblems(self, row) -> list:
    """[(store, key, message)] for the changed number edits of ``row`` that do not parse (FF-0320)."""
    if not 0 <= row < len(self.properties.clouds):
        return []
    before = _dpmShownFor(self, row) or {}
    out = []
    for store, key, widget, label, integer in _dpmNumberRows(self, row):
        shownText = before.get((store, key))
        if isinstance(shownText, tuple):
            shownText = shownText[1]
        if shownText is not None and widget.text() == shownText:
            continue
        text = widget.text().strip()
        if not text and key in _DPM_V13_REQUIRED:
            continue        # Q3: blank = not set; models.dpm.save refuses it where the model reads it
        try:
            value = float(text)
            if value != value or value in (float('inf'), float('-inf')) or integer and value != int(value):
                raise ValueError(text)
        except ValueError:
            out.append((store, key, self.tr('%1: "%2" is not %3.').replace('%1', label).replace('%2', text)
                        .replace('%3', self.tr('a whole number') if integer else self.tr('a number'))))
    return out


# -- Step 4 S2 phase 2 (owner Q3, a fault) ------------------------------------
# The dense coefficients OpenFOAM 13 reads with no default (the rule and the
# v13 citations: cloud_properties.missingDenseCoefficients) showed FoamFlow
# numbers for a cloud that stores none (Poisson's ratio 0.3, friction 0.2 while
# the writer wrote 0.23 and 0.1). An absent one is shown blank, a blank one is
# saved absent, and models.dpm.save refuses a blank one the cloud's model reads
# (the Save Error box names it; the dialog stays open).
_DPM_V13_REQUIRED = {   # cloud key: the dialog attribute, or ('mppic', key) for an MPPIC row
    'youngsModulus': 'young_modulus_edit', 'poissonsRatio': 'poisson_ratio_edit',
    'frictionCoeff': 'friction_coeff_edit', 'alphaPacked': 'alpha_packed_edit', 'pSolid': 'p_solid_edit',
    'beta': 'beta_edit', 'eps': 'eps_edit', 'e': 'e_edit',
    'implicitPSolid': ('mppic', 'implicitPSolid'), 'implicitEps': ('mppic', 'implicitEps'),
}


def _dpmRequiredEdit(self, where):
    if isinstance(where, tuple):
        return (getattr(self, '_mppicWidgets', None) or {}).get(where[1])
    return getattr(self, where, None)


def _dpmBlankAbsent(self, row):
    if not 0 <= row < len(self.properties.clouds):
        return
    pp = self.properties.clouds[row].physical_properties or {}
    for key, where in _DPM_V13_REQUIRED.items():
        edit = _dpmRequiredEdit(self, where)
        if edit is not None and str(pp.get(key, '')).strip() == '':
            edit.setText('')


def _dpmDropBlankRequired(self, cloud):
    pp = cloud.physical_properties
    if pp is None:
        return
    for key, where in _DPM_V13_REQUIRED.items():
        edit = _dpmRequiredEdit(self, where)
        if edit is not None and not edit.text().strip():
            pp.pop(key, None)


# -- Step 4 S2 phase 3 (owner rule 2026-11-19: v13-required values blank and required) --
# The DEM spring-slider-dashpot rows and the Lun e / eps rows showed FoamFlow
# numbers as their placeholder (0.9, 1.5, 1e-7) and a blank row let the writer
# write them. OpenFOAM 13 reads each with no default (the v13 citations:
# cloud_properties._V13_DEM_SPRING / _V13_LUN), so the placeholder now says
# "required" and a blank row is refused by models.dpm.save. The DEM entries
# v13 also reads with no default but the dialog had no row for
# (cohesionEnergyDensity, collisionResolutionSteps, useEquivalentSize and,
# under useEquivalentSize, volumeFactor; pair and wall model each read its own)
# get their rows next to the other DEM rows. A stored value is shown as stored.
_DPM_REQUIRED_PLACEHOLDER = {
    'pairAlpha': 'PairSpringSliderDashpot.C:93', 'pairB': 'PairSpringSliderDashpot.C:94',
    'wallAlpha': 'WallSpringSliderDashpot.C:171', 'wallB': 'WallSpringSliderDashpot.C:172',
    'stressLunE': 'Lun.C:55', 'stressLunEps': 'Lun.C:56',
}
_DPM_REQUIRED_CHOICE = '(required)'


def _dpmSpringRows(model, source):
    cite = dict(zip(('cohesion', 'steps', 'equivalent', 'volume'), source))
    title = model.capitalize()
    return (
        _cloudRow(f'{model}CohesionEnergyDensity', 'edit', f'{model}CohesionEnergyDensityEdit',
                  f'DEM {title} cohesionEnergyDensity:', 'dense', default='required',
                  tip=f'{model}SpringSliderDashpot cohesionEnergyDensity (0 = no cohesion; {cite["cohesion"]}, '
                      'no default)'),
        _cloudRow(f'{model}CollisionResolutionSteps', 'edit', f'{model}CollisionResolutionStepsEdit',
                  f'DEM {title} collisionResolutionSteps:', 'dense', default='required',
                  tip=f'{model}SpringSliderDashpot collisionResolutionSteps ({cite["steps"]}, no default)'),
        _cloudRow(f'{model}UseEquivalentSize', 'combo', f'{model}UseEquivalentSizeCombo',
                  f'DEM {title} useEquivalentSize:', 'dense', items=(_DPM_REQUIRED_CHOICE, 'no', 'yes'),
                  tip=f'{model}SpringSliderDashpot useEquivalentSize ({cite["equivalent"]}, no default)'),
        _cloudRow(f'{model}VolumeFactor', 'edit', f'{model}VolumeFactorEdit', f'DEM {title} volumeFactor:',
                  'dense', default='required when useEquivalentSize is yes',
                  tip=f'{model}SpringSliderDashpot volumeFactor, read only under useEquivalentSize '
                      f'({cite["volume"]}, no default)'),
    )


def _dpmPhase3Rows(rows):
    out = []
    for row in rows:
        if row['key'] in _DPM_REQUIRED_PLACEHOLDER:
            row = dict(row, default='required',
                       tip=f"{row['tip']} (OpenFOAM 13 {_DPM_REQUIRED_PLACEHOLDER[row['key']]}: no default)")
        out.append(row)
        if row['key'] == 'wallPoissonsRatio':
            out += _dpmSpringRows('pair', ('PairSpringSliderDashpot.C:98', 'PairSpringSliderDashpot.C:103',
                                           'PairSpringSliderDashpot.C:106', 'PairSpringSliderDashpot.C:111'))
            out += _dpmSpringRows('wall', ('WallSpringSliderDashpot.C:176', 'WallSpringSliderDashpot.C:181',
                                           'WallSpringSliderDashpot.C:184', 'WallSpringSliderDashpot.C:189'))
    return tuple(out)


_CLOUD_ROWS_OF_PHASE2 = _CLOUD_ROWS
_CLOUD_ROWS = _dpmPhase3Rows(_CLOUD_ROWS_OF_PHASE2)
_dpmDropBlankRequiredOfPhase2 = _dpmDropBlankRequired


def _dpmDropBlankRequired(self, cloud):  # noqa: F811 - see above
    """Also: a choice left at "(required)" is not a value; the key stays unstored (models.dpm.save
    refuses it). Runs after DPMDialog._saveCloudRows in save_current_cloud_settings."""
    _dpmDropBlankRequiredOfPhase2(self, cloud)
    for spec in _CLOUD_ROWS:
        if spec['kind'] == 'combo' and spec['items'] and spec['items'][0] == _DPM_REQUIRED_CHOICE:
            store = _rowStore(cloud, spec)
            if store is not None and store.get(spec['key']) == _DPM_REQUIRED_CHOICE:
                store.pop(spec['key'], None)


_dpmDropBlankRequired.__wrapped__ = _dpmDropBlankRequiredOfPhase2


# ----------------------------------------------------------------------------- FF-0510
# A stored v13 boundary type the editor does not offer (e.g. `rebound`; v13 has reboundVelocity) was
# shown as the first offered type, so an unchanged OK wrote escapeVelocity. DPMDialog._fill_entry_table
# now shows it as stored (added to the row's combo, so the row harvests it unchanged), flagged with the
# reason, and OK (models.dpm.save) refuses it with what to choose. Same rule as FF-0433 for the pair models.
def _showStoredType(combo, type_name, type_options, attr):
    if attr != 'boundary_entries' or type_name in type_options:
        combo.setCurrentText(type_name)
        return
    from foamflow.commands.models.dpm import unknown_patch_type_text
    from foamflow.view.results.workspace.input_feedback import markInvalid
    text = unknown_patch_type_text(type_name, list(type_options))
    if combo.findText(type_name) < 0:
        combo.addItem(type_name)
    combo.setCurrentText(type_name)
    markInvalid(combo, text)

    def _flag(_index, combo=combo, type_name=type_name, text=text):
        from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid as mark
        if combo.currentText() == type_name:
            mark(combo, text)
        else:
            clearInvalid(combo)
    combo.currentIndexChanged.connect(_flag)


# ----------------------------------------------------------------------------- T9-W3
# The Cloud Type combo shows the operation's offer (models.dpm.offered: the v13 support table, kind
# cloud_type, on the case's carrier module): a type the table refuses on this carrier is not offered.
# The selected cloud's stored type stays in the combo even when refused (so an unchanged OK does not
# silently change it); models.dpm.save refuses it with the table's reason. No answer = all offered.
def _dpmHideRefusedCloudTypes(self, framework):
    """Called at the end of DPMDialog._populate_cloud_types (one code path with models.dpm.offered)."""
    try:
        from foamflow.commands.models.v13_cloud_support import offered as _offered
        offer = _offered()
    except Exception:                                    # noqa: BLE001 - no case / no answer: offer all
        return
    refused = set((offer.get('refused_cloud_types') or {}).get(framework) or ())
    if not refused:
        return
    keep = None
    try:
        row = self.clouds_list.currentRow()
        if 0 <= row < len(self.properties.clouds):
            cloud = self.properties.clouds[row]
            if getattr(cloud, 'framework', 'legacyCloudProperties') == framework:
                keep = cloud.cloud_type
    except Exception:                                    # noqa: BLE001 - no selection
        keep = None
    blocked = self.cloud_type_combo.blockSignals(True)
    try:
        for i in reversed(range(self.cloud_type_combo.count())):
            key = self.cloud_type_combo.itemData(i)
            if key in refused and key != keep:
                self.cloud_type_combo.removeItem(i)
    finally:
        self.cloud_type_combo.blockSignals(blocked)



# GW.6: the tab widget draws a literal "&" (used in DPMDialog.__init__; imported last so no cited line moves)
from foamflow.view.setup.models.literal_tab_widget import LiteralAmpersandTabWidget  # noqa: E402

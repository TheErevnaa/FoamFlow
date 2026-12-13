#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from dataclasses import field as dataClassField
from enum import Enum

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.dynamic_mesh.motion_definition import MotionDefinition
from foamflow.base.dynamic_mesh.moving_boundary import MovingBoundaryEntry
from foamflow.base.dynamic_mesh.rigid_body_dynamics import RigidBodyDynamics
from foamflow.base.dynamic_mesh.mover_multivalve_engine import MultiValveEngine
from foamflow.base.dynamic_mesh.topo_changer import TopoChanger
from foamflow.base.dynamic_mesh.zones_generator import ZonesGenerator
from foamflow.base.dynamic_mesh.mesh_sequence import MeshSequence
from foamflow.base.dynamic_mesh.remesh_settings import RemeshSettings
from foamflow.base.dynamic_mesh.dict_utils import load_dict_text as _loadDictText, dump_dict_text as _dumpDictText


class MotionType(Enum):
    NONE                 = 'none'
    MOVING_CELL_ZONE     = 'movingCellZone'
    MOVING_BOUNDARY      = 'movingBoundary'
    RIGID_BODY_DYNAMICS  = 'rigidBodyDynamics'


class MoverType(Enum):
    """OpenFOAM v13 dynamicMeshDict top-level mover type (primary axis).

    The three legacy MotionTypes are flavors of the MOTION_SOLVER mover; new
    movers (e.g. multiValveEngine) are siblings. Stored explicitly from Phase 3;
    until then it is derived from motionType via resolveMoverType().
    """
    NONE                 = 'none'
    MOTION_SOLVER        = 'motionSolver'
    MULTI_VALVE_ENGINE   = 'multiValveEngine'
    # fvMeshMovers inkJet / interpolator (inkJet_fvMeshMover.C:48-50,
    # interpolator_fvMeshMover.C:54 + dynamicMeshPointInterpolator.C:41-42).
    INK_JET              = 'inkJet'
    INTERPOLATOR         = 'interpolator'


def resolveMoverType(data) -> 'MoverType':
    """Resolve the effective mover type for a DynamicMesh / RegionMotion.

    Honors an explicitly-set moverType when present; otherwise derives it from
    the legacy motionType (none -> NONE, anything else -> MOTION_SOLVER) so
    existing cases route through the motion-solver builders unchanged.
    """
    explicit = getattr(data, 'moverType', None)
    if explicit is not None and explicit != MoverType.NONE:
        return explicit
    flavor = resolveMotionSolverFlavor(data)
    return MoverType.MOTION_SOLVER if flavor != MotionType.NONE else MoverType.NONE


# Keys the motion solvers that do NOT read `diffusivity` require, with the v13 line that reads them.
_SOLVER_REQUIRED_KEYS = {
    # displacementLinearMotionSolver.C:55-57
    'displacementLinear': ('axis', 'xFixed', 'xMoving'), 'displacementLayered': ('oppositePatches',),  # FA-A39-1: displacementLayeredMotionSolver.C:136
    # interpolatingSolidBodyMotionSolver.C:96-101 (+ solidBodyMotionFunction::New)
    'interpolatingSolidBody': ('solidBodyMotionFunction', 'patches', 'CofG',
                               'innerDistance', 'outerDistance'),
}
# Solvers whose parameters are exactly the dict stored in movingBoundarySolverCoeffs.
FLAT_COEFFS_MOTION_SOLVERS = ('displacementLinear', 'multiSolidBody', 'interpolatingSolidBody', 'displacementLayered')


def missingMotionSolverKeys(solver, coeffs):
    """Required keys absent from *coeffs* for a flat-coefficient motion solver.

    multiSolidBody (multiSolidBodyMotionSolver.C:65-84) takes one sub-dict per
    cellZone, so it needs at least one dict-valued entry."""
    coeffs = coeffs or {}
    if solver == 'multiSolidBody':
        return [] if any(isinstance(v, dict) for v in coeffs.values()) else ['<cellZone sub-dict>']
    return [k for k in _SOLVER_REQUIRED_KEYS.get(solver, ()) if k not in coeffs]


def resolveMotionSolverFlavor(data) -> 'MotionType':
    """Resolve the motion-solver flavor while keeping legacy motionType support."""
    flavor = getattr(data, 'motionSolverFlavor', None)
    if flavor is not None and flavor != MotionType.NONE:
        return flavor
    return getattr(data, 'motionType', MotionType.NONE)


@dataclass
class DynamicMeshAdvancedOptions:
    movingBoundaryMotionSolver: str = 'displacementLaplacian'
    movingBoundaryDiffusivity: str = 'inverseDistance'
    movingBoundaryComponent: str = ''
    movingBoundaryDirectionalDiffusivity: list[str] = dataClassField(default_factory=list)
    # v13 motionDiffusivity extras (SMC-034/035/039): `quadratic` / `exponential` wrap a
    # base diffusivity, `exponential` reads a scalar first, `file` names a file in constant/.
    movingBoundaryDiffusivityBase: str = 'inverseDistance'
    movingBoundaryDiffusivityAlpha: str = '1'
    movingBoundaryDiffusivityFile: str = 'motionDiffusivity'
    # rigidBodyMotion mover `report on` (v13 default off; sixDoF always reports)
    rigidBodyReport: bool = False
    # displacement(Component)Laplacian `frozenPointsZone` (MA-065); '' = not written
    movingBoundaryFrozenPointsZone: str = ''
    # displacementLinear / multiSolidBody / interpolatingSolidBody parameters (SMC-041),
    # written flat into the mover; {} = not written.
    movingBoundarySolverCoeffs: dict = dataClassField(default_factory=dict)
    # inkJet / interpolator movers (SMC-043); written only for those mover types.
    inkJetAmplitude: str = '0'
    inkJetFrequency: str = '0'
    inkJetRefPlaneX: str = '0'
    interpolatorField: str = 'pointDisplacement'
    interpolatorScheme: str = 'linear'
    interpolatorDisplacement: bool = True
    # fvMeshMover optional `velocityFields` (fvMeshMover.C), any mover (SMC-044)
    moverVelocityFields: list[str] = dataClassField(default_factory=list)
    # sixDoFRigidBodyMotion mover-only keys (v13). The body itself (mass,
    # inertia, constraints, restraints) comes from the moving boundary's
    # RigidBodyMotion; these are the mesh-morphing and initial-state keys the
    # motionSolver reads that have no boundary-condition equivalent.
    sixDoFInnerDistance: str = ''
    sixDoFOuterDistance: str = ''
    sixDoFVelocity: list[str] = dataClassField(default_factory=list)
    sixDoFAngularMomentum: list[str] = dataClassField(default_factory=list)
    topoChangerEnabled: bool = False
    topoChangerType: str = 'none'
    distributorEnabled: bool = False
    distributorType: str = 'none'
    motionSolverCoeffs: dict = dataClassField(default_factory=dict)
    topoChangerCoeffs: dict = dataClassField(default_factory=dict)
    distributorCoeffs: dict = dataClassField(default_factory=dict)
    rawAdvancedDict: str = ''

    @classmethod
    def fromElement(cls, e):
        if e is None:
            return DynamicMeshAdvancedOptions()

        topo = e.find('topoChanger', namespaces=nsmap)
        distributor = e.find('distributor', namespaces=nsmap)
        topo_type = topo.findtext('type', default='none', namespaces=nsmap) if topo is not None else 'none'
        distributor_type = (distributor.findtext('type', default='none', namespaces=nsmap)
                            if distributor is not None else 'none')

        return DynamicMeshAdvancedOptions(
            movingBoundaryMotionSolver=(e.findtext('movingBoundaryMotionSolver', default='displacementLaplacian',
                                                   namespaces=nsmap) or 'displacementLaplacian'),
            movingBoundaryDiffusivity=(e.findtext('movingBoundaryDiffusivity', default='inverseDistance',
                                                  namespaces=nsmap) or 'inverseDistance'),
            movingBoundaryComponent=(e.findtext('movingBoundaryComponent', default='', namespaces=nsmap) or ''),
            movingBoundaryDirectionalDiffusivity=(
                e.findtext('movingBoundaryDirectionalDiffusivity', default='', namespaces=nsmap) or ''
            ).split(),
            movingBoundaryDiffusivityBase=(e.findtext('movingBoundaryDiffusivityBase', default='inverseDistance',
                                                      namespaces=nsmap) or 'inverseDistance'),
            movingBoundaryDiffusivityAlpha=(e.findtext('movingBoundaryDiffusivityAlpha', default='1',
                                                       namespaces=nsmap) or '1'),
            movingBoundaryDiffusivityFile=(e.findtext('movingBoundaryDiffusivityFile', default='motionDiffusivity',
                                                      namespaces=nsmap) or 'motionDiffusivity'),
            movingBoundaryFrozenPointsZone=(e.findtext('movingBoundaryFrozenPointsZone', default='', namespaces=nsmap) or ''),
            rigidBodyReport=((e.findtext('rigidBodyReport', default='false', namespaces=nsmap) or 'false') == 'true'),
            movingBoundarySolverCoeffs=_loadDictText(
                e.findtext('movingBoundarySolverCoeffs', default='', namespaces=nsmap)),
            inkJetAmplitude=(e.findtext('inkJetAmplitude', default='0', namespaces=nsmap) or '0'),
            inkJetFrequency=(e.findtext('inkJetFrequency', default='0', namespaces=nsmap) or '0'),
            inkJetRefPlaneX=(e.findtext('inkJetRefPlaneX', default='0', namespaces=nsmap) or '0'),
            interpolatorField=(e.findtext('interpolatorField', default='pointDisplacement',
                                          namespaces=nsmap) or 'pointDisplacement'),
            interpolatorScheme=(e.findtext('interpolatorScheme', default='linear',
                                           namespaces=nsmap) or 'linear'),
            interpolatorDisplacement=((e.findtext('interpolatorDisplacement', default='true',
                                                  namespaces=nsmap) or 'true') != 'false'),
            moverVelocityFields=(e.findtext('moverVelocityFields', default='', namespaces=nsmap) or '').split(),
            topoChangerEnabled=(topo is not None and topo.get('enabled', 'false') == 'true'),
            topoChangerType=topo_type,
            distributorEnabled=(distributor is not None and distributor.get('enabled', 'false') == 'true'),
            distributorType=distributor_type,
            motionSolverCoeffs=_loadDictText(e.findtext('motionSolverCoeffs', default='', namespaces=nsmap)),
            topoChangerCoeffs=_loadDictText(e.findtext('topoChangerCoeffs', default='', namespaces=nsmap),
                                            {'type': topo_type} if topo_type != 'none' else {}),
            distributorCoeffs=_loadDictText(e.findtext('distributorCoeffs', default='', namespaces=nsmap),
                                            {'type': distributor_type} if distributor_type != 'none' else {}),
            rawAdvancedDict=e.findtext('rawAdvancedDict', default='', namespaces=nsmap) or '',
            sixDoFInnerDistance=(e.findtext('sixDoFInnerDistance', default='', namespaces=nsmap) or ''),
            sixDoFOuterDistance=(e.findtext('sixDoFOuterDistance', default='', namespaces=nsmap) or ''),
            sixDoFVelocity=(e.findtext('sixDoFVelocity', default='', namespaces=nsmap) or '').split(),
            sixDoFAngularMomentum=(
                e.findtext('sixDoFAngularMomentum', default='', namespaces=nsmap) or '').split(),
        )

    def toElement(self):
        topoCoeffs = dict(self.topoChangerCoeffs or {})
        if self.topoChangerType != 'none':
            topoCoeffs.setdefault('type', self.topoChangerType)
        distributorCoeffs = dict(self.distributorCoeffs or {})
        if self.distributorType != 'none':
            distributorCoeffs.setdefault('type', self.distributorType)

        diffusivityExtras = [
            E(tag, value) for tag, value, default in (
                ('movingBoundaryDiffusivityBase', self.movingBoundaryDiffusivityBase, 'inverseDistance'),
                ('movingBoundaryDiffusivityAlpha', self.movingBoundaryDiffusivityAlpha, '1'),
                ('movingBoundaryDiffusivityFile', self.movingBoundaryDiffusivityFile, 'motionDiffusivity'))
            if value != default]  # omitted at the default: saved projects stay byte-identical
        return E('advancedOptions',
                 E('movingBoundaryMotionSolver', self.movingBoundaryMotionSolver),
                 E('movingBoundaryDiffusivity', self.movingBoundaryDiffusivity),
                 *diffusivityExtras,
                 *([E('rigidBodyReport', 'true')] if self.rigidBodyReport else []),
                 *([E('movingBoundarySolverCoeffs', _dumpDictText(self.movingBoundarySolverCoeffs))]
                   if self.movingBoundarySolverCoeffs else []),
                 *[E(tag, value) for tag, value, default in (
                     ('inkJetAmplitude', self.inkJetAmplitude, '0'),
                     ('inkJetFrequency', self.inkJetFrequency, '0'),
                     ('inkJetRefPlaneX', self.inkJetRefPlaneX, '0'),
                     ('interpolatorField', self.interpolatorField, 'pointDisplacement'),
                     ('interpolatorScheme', self.interpolatorScheme, 'linear')) if value != default],
                 *([E('interpolatorDisplacement', 'false')] if not self.interpolatorDisplacement else []),
                 *([E('moverVelocityFields', ' '.join(self.moverVelocityFields))]
                   if self.moverVelocityFields else []),
                 *([E('movingBoundaryFrozenPointsZone', self.movingBoundaryFrozenPointsZone)]
                   if self.movingBoundaryFrozenPointsZone else []),
                 E('movingBoundaryComponent', self.movingBoundaryComponent),
                 E('movingBoundaryDirectionalDiffusivity',
                   ' '.join(str(v) for v in self.movingBoundaryDirectionalDiffusivity)),
                 E('topoChanger', E('type', self.topoChangerType),
                   enabled='true' if self.topoChangerEnabled else 'false'),
                 E('distributor', E('type', self.distributorType),
                   enabled='true' if self.distributorEnabled else 'false'),
                 E('sixDoFInnerDistance', self.sixDoFInnerDistance),
                 E('sixDoFOuterDistance', self.sixDoFOuterDistance),
                 E('sixDoFVelocity', ' '.join(str(v) for v in self.sixDoFVelocity)),
                 E('sixDoFAngularMomentum', ' '.join(str(v) for v in self.sixDoFAngularMomentum)),
                 E('motionSolverCoeffs', _dumpDictText(self.motionSolverCoeffs)),
                 E('topoChangerCoeffs', _dumpDictText(topoCoeffs)),
                 E('distributorCoeffs', _dumpDictText(distributorCoeffs)),
                 E('rawAdvancedDict', self.rawAdvancedDict))




def _parseCommonDynamicMeshElement(e):
    motionType = MotionType(e.find('motionType', namespaces=nsmap).text)

    moverTypeText = e.findtext('moverType', default='none', namespaces=nsmap) or 'none'
    try:
        moverType = MoverType(moverTypeText)
    except ValueError:
        moverType = MoverType.NONE

    flavorText = e.findtext('motionSolverFlavor', default=motionType.value, namespaces=nsmap) or motionType.value
    try:
        motionSolverFlavor = MotionType(flavorText)
    except ValueError:
        motionSolverFlavor = motionType

    motionDefinitions = []
    movingCellZoneElement = e.find('movingCellZone', namespaces=nsmap)
    if movingCellZoneElement is not None:
        for mde in movingCellZoneElement.findall('motionDefinition', namespaces=nsmap):
            motionDefinitions.append(MotionDefinition.fromElement(mde))
    motionDefinitions.sort(key=lambda md: md.order)

    movingBoundaries = []
    movingBoundaryElement = e.find('movingBoundary', namespaces=nsmap)
    if movingBoundaryElement is not None:
        for be in movingBoundaryElement.findall('boundary', namespaces=nsmap):
            movingBoundaries.append(MovingBoundaryEntry.fromElement(be))

    rigidBodyDynamics = RigidBodyDynamics.fromElement(e.find('rigidBodyDynamics', namespaces=nsmap))
    advancedOptions = DynamicMeshAdvancedOptions.fromElement(e.find('advancedOptions', namespaces=nsmap))
    multiValveEngine = MultiValveEngine.fromElement(e.find('multiValveEngine', namespaces=nsmap))
    topoChanger = TopoChanger.fromElement(e.find('topoChanger', namespaces=nsmap))
    zonesGenerator = ZonesGenerator.fromElement(e.find('zonesGenerator', namespaces=nsmap))
    meshSequence = MeshSequence.fromElement(e.find('meshSequence', namespaces=nsmap))

    return (motionType, moverType, motionSolverFlavor, motionDefinitions, movingBoundaries, rigidBodyDynamics,
            advancedOptions, multiValveEngine, topoChanger, zonesGenerator, meshSequence)


def _commonDynamicMeshChildren(data):
    movingCellZoneElement = E('movingCellZone')
    for md in data.motionDefinitions:
        movingCellZoneElement.append(md.toElement())

    movingBoundaryElement = E('movingBoundary')
    for mb in data.movingBoundaries:
        movingBoundaryElement.append(mb.toElement())

    return [
        E('motionType', data.motionType.value),
        E('moverType', data.moverType.value),
        E('motionSolverFlavor', resolveMotionSolverFlavor(data).value),
        movingCellZoneElement,
        movingBoundaryElement,
        data.rigidBodyDynamics.toElement(),
        data.advancedOptions.toElement(),
        data.multiValveEngine.toElement(),
        data.topoChanger.toElement(),
        data.zonesGenerator.toElement(),
        data.meshSequence.toElement(),
    ]


@dataclass
class DynamicMeshRegionMotion:
    region: str = ''
    enabled: bool = False
    motionType: MotionType = MotionType.NONE
    moverType: MoverType = MoverType.NONE  # explicit from Phase 3; else derived via resolveMoverType
    motionSolverFlavor: MotionType = MotionType.NONE
    motionDefinitions: list[MotionDefinition] = dataClassField(default_factory=list)
    movingBoundaries: list[MovingBoundaryEntry] = dataClassField(default_factory=list)
    rigidBodyDynamics: RigidBodyDynamics = dataClassField(default_factory=RigidBodyDynamics)
    advancedOptions: DynamicMeshAdvancedOptions = dataClassField(default_factory=DynamicMeshAdvancedOptions)
    multiValveEngine: MultiValveEngine = dataClassField(default_factory=MultiValveEngine)
    topoChanger: TopoChanger = dataClassField(default_factory=TopoChanger)
    zonesGenerator: ZonesGenerator = dataClassField(default_factory=ZonesGenerator)
    meshSequence: MeshSequence = dataClassField(default_factory=MeshSequence)
    # Moving-body remeshing settings of this region (schema v65).
    remesh: RemeshSettings = dataClassField(default_factory=RemeshSettings)

    @classmethod
    def fromElement(cls, e):
        (motionType, moverType, motionSolverFlavor, motionDefinitions, movingBoundaries, rigidBodyDynamics,
         advancedOptions, multiValveEngine, topoChanger, zonesGenerator, meshSequence) = \
            _parseCommonDynamicMeshElement(e)
        return DynamicMeshRegionMotion(
            region=e.findtext('region', default='', namespaces=nsmap) or '',
            enabled=e.get('enabled', 'false') == 'true',
            motionType=motionType,
            moverType=moverType,
            motionSolverFlavor=motionSolverFlavor,
            motionDefinitions=motionDefinitions,
            movingBoundaries=movingBoundaries,
            rigidBodyDynamics=rigidBodyDynamics,
            advancedOptions=advancedOptions,
            multiValveEngine=multiValveEngine,
            topoChanger=topoChanger,
            zonesGenerator=zonesGenerator,
            meshSequence=meshSequence,
            remesh=RemeshSettings.fromElement(e.find('remesh', namespaces=nsmap)))

    def toElement(self):
        return E('regionMotion',
                 E('region', self.region),
                 *_commonDynamicMeshChildren(self),
                 self.remesh.toElement('remesh'),
                 enabled='true' if self.enabled else 'false')

    def replaceWith(self, other: 'DynamicMeshRegionMotion'):
        self.region = other.region
        self.enabled = other.enabled
        self.motionType = other.motionType
        self.moverType = other.moverType
        self.motionSolverFlavor = other.motionSolverFlavor
        self.motionDefinitions = other.motionDefinitions
        self.movingBoundaries = other.movingBoundaries
        self.rigidBodyDynamics = other.rigidBodyDynamics
        self.advancedOptions = other.advancedOptions
        self.multiValveEngine = other.multiValveEngine
        self.topoChanger = other.topoChanger
        self.zonesGenerator = other.zonesGenerator
        self.meshSequence = other.meshSequence
        self.remesh = other.remesh

    def isMoving(self) -> bool:
        return self.enabled and resolveMoverType(self) != MoverType.NONE


DYNAMIC_MESH_PATH = '/dynamicMesh'


@dataclass
class DynamicMesh:
    motionType: MotionType = MotionType.NONE
    moverType: MoverType = MoverType.NONE  # explicit from Phase 3; else derived via resolveMoverType
    motionSolverFlavor: MotionType = MotionType.NONE
    motionDefinitions: list[MotionDefinition] = dataClassField(default_factory=list)
    movingBoundaries: list[MovingBoundaryEntry] = dataClassField(default_factory=list)
    rigidBodyDynamics: RigidBodyDynamics = dataClassField(default_factory=RigidBodyDynamics)
    advancedOptions: DynamicMeshAdvancedOptions = dataClassField(default_factory=DynamicMeshAdvancedOptions)
    multiValveEngine: MultiValveEngine = dataClassField(default_factory=MultiValveEngine)
    topoChanger: TopoChanger = dataClassField(default_factory=TopoChanger)
    zonesGenerator: ZonesGenerator = dataClassField(default_factory=ZonesGenerator)
    meshSequence: MeshSequence = dataClassField(default_factory=MeshSequence)
    remesh: RemeshSettings = dataClassField(default_factory=RemeshSettings)
    regionMotions: list[DynamicMeshRegionMotion] = dataClassField(default_factory=list)

    @classmethod
    def fromElement(cls, e):
        (motionType, moverType, motionSolverFlavor, motionDefinitions, movingBoundaries, rigidBodyDynamics,
         advancedOptions, multiValveEngine, topoChanger, zonesGenerator, meshSequence) = \
            _parseCommonDynamicMeshElement(e)

        regionMotions = []
        regionMotionsElement = e.find('regionMotions', namespaces=nsmap)
        if regionMotionsElement is not None:
            for rme in regionMotionsElement.findall('regionMotion', namespaces=nsmap):
                regionMotions.append(DynamicMeshRegionMotion.fromElement(rme))

        return DynamicMesh(motionType=motionType,
                           moverType=moverType,
                           motionSolverFlavor=motionSolverFlavor,
                           motionDefinitions=motionDefinitions,
                           movingBoundaries=movingBoundaries,
                           rigidBodyDynamics=rigidBodyDynamics,
                           advancedOptions=advancedOptions,
                           multiValveEngine=multiValveEngine,
                           topoChanger=topoChanger,
                           zonesGenerator=zonesGenerator,
                           meshSequence=meshSequence,
                           remesh=RemeshSettings.fromElement(e.find('remesh', namespaces=nsmap)),
                           regionMotions=regionMotions)

    def replaceWith(self, other: 'DynamicMesh'):
        self.motionType = other.motionType
        self.moverType = other.moverType
        self.motionSolverFlavor = other.motionSolverFlavor
        self.motionDefinitions = other.motionDefinitions
        self.movingBoundaries = other.movingBoundaries
        self.rigidBodyDynamics = other.rigidBodyDynamics
        self.advancedOptions = other.advancedOptions
        self.multiValveEngine = other.multiValveEngine
        self.topoChanger = other.topoChanger
        self.zonesGenerator = other.zonesGenerator
        self.meshSequence = other.meshSequence
        self.remesh = other.remesh
        self.regionMotions = other.regionMotions

    def ensureRegionMotion(self, region: str) -> DynamicMeshRegionMotion:
        for regionMotion in self.regionMotions:
            if regionMotion.region == region:
                return regionMotion

        regionMotion = DynamicMeshRegionMotion(region=region)
        self.regionMotions.append(regionMotion)
        return regionMotion

    def motionForRegion(self, region: str):
        for regionMotion in self.regionMotions:
            if regionMotion.region == region:
                return regionMotion if regionMotion.enabled else DynamicMeshRegionMotion(region=region)

        if self.regionMotions:
            return DynamicMeshRegionMotion(region=region)

        return self

    def remeshForRegion(self, region: str) -> RemeshSettings:
        """Remesh settings in force for ``region`` (what the writers read).

        With per-region motions each region carries its own; a region whose
        motion is not enabled has none (formulation off). Without regionMotions
        (single-region case) the root ``remesh`` applies, exactly as before.
        """
        if region and self.regionMotions:
            return self.motionForRegion(region).remesh
        return self.remesh

    def storedRemeshForRegion(self, region: str) -> RemeshSettings:
        """Remesh settings as stored for ``region``, even when its motion is disabled (the GUI edits these)."""
        if region and self.regionMotions:
            return self.ensureRegionMotion(region).remesh
        return self.remesh

    def setRemeshForRegion(self, region: str, settings: RemeshSettings):
        if region and self.regionMotions:
            self.ensureRegionMotion(region).remesh = settings
        else:
            self.remesh = settings

    def hasMotionForRegion(self, region: str) -> bool:
        data = self.motionForRegion(region)
        if isinstance(data, DynamicMeshRegionMotion):
            return data.isMoving()
        return resolveMoverType(data) != MoverType.NONE

    def toElement(self, tag):
        regionMotionsElement = E('regionMotions')
        for regionMotion in self.regionMotions:
            regionMotionsElement.append(regionMotion.toElement())

        return E(tag,
                 *_commonDynamicMeshChildren(self),
                 self.remesh.toElement('remesh'),
                 regionMotionsElement)


def regionCarriesWriterOutput(motion) -> bool:
    """True when *motion* holds settings the dynamicMeshDict writer emits even
    with no mover: a mesh sequence, a topology changer, generated zones, a
    distributor or a raw advanced dictionary.

    A single-region case writes these from the /dynamicMesh root whatever the
    motion type. A multi-region case reads them through ``motionForRegion``,
    which hides a regionMotion whose ``enabled`` is false -- so a region left
    disabled because its motion type is None lost every one of them at case
    generation, after the page had saved them. The page keeps such a region
    enabled; ``isMoving`` still requires a mover, so nothing starts to move.
    """
    adv = getattr(motion, 'advancedOptions', None)
    return bool(
        motion.meshSequence.enabled
        or motion.topoChanger.enabled
        or motion.zonesGenerator.enabled
        or (adv is not None and (adv.distributorEnabled or adv.topoChangerEnabled
                                 or (adv.rawAdvancedDict or '').strip())))

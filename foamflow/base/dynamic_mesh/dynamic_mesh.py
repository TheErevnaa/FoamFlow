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

        return E('advancedOptions',
                 E('movingBoundaryMotionSolver', self.movingBoundaryMotionSolver),
                 E('movingBoundaryDiffusivity', self.movingBoundaryDiffusivity),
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
            meshSequence=meshSequence)

    def toElement(self):
        return E('regionMotion',
                 E('region', self.region),
                 *_commonDynamicMeshChildren(self),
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
                 regionMotionsElement)

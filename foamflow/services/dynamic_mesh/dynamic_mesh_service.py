#!/usr/bin/env python
# -*- coding: utf-8 -*-

from threading import Lock

from bidict import bidict

from foamflow.base.dynamic_mesh.dynamic_mesh import (
    DYNAMIC_MESH_PATH, DynamicMesh, DynamicMeshRegionMotion, MotionType, MoverType,
    resolveMotionSolverFlavor, resolveMoverType,
)
from foamflow.base.dynamic_mesh.moving_boundary import (
    MovingBoundaryEntry, PRESCRIBED_DISPLACEMENT_TYPES, PointMotionType)
from foamflow.base.event_bus import EventBus, RegionComponents
from foamflow.coredb import coredb

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType


_mutex = Lock()


CONSTRAINT_BOUNDARY_TYPE_MAP = {
    BoundaryType.POROUS_JUMP: PointMotionType.CYCLIC,
    BoundaryType.FAN:         PointMotionType.CYCLIC,
    BoundaryType.SYMMETRY:    PointMotionType.SYMMETRY,
    BoundaryType.INTERFACE:   PointMotionType.CYCLIC,
    BoundaryType.EMPTY:       PointMotionType.EMPTY,
    BoundaryType.CYCLIC:      PointMotionType.CYCLIC,

    BoundaryType.WEDGE:       PointMotionType.WEDGE,
}

class DynamicMeshService:
    GRAPHICS_PATH = '/graphics'

    def __new__(cls, *args, **kwargs):
        with _mutex:
            if not hasattr(cls, '_instance'):
                cls._instance = super(DynamicMeshService, cls).__new__(cls, *args, **kwargs)

        return cls._instance

    def __init__(self):
        with _mutex:
            if hasattr(self, '_initialized'):
                return
            else:
                self._initialized = True

        EventBus().onMeshLoading.asyncConnect(self._handleMeshUpdate)
        EventBus().onProjectOpen.asyncConnect(self._handleProjectOpen)
        EventBus().onProjectClose.asyncConnect(self._handleProjectClose)
        EventBus().onBoundaryTypeChange.asyncConnect(self._handleBoundaryTypeChange)

        EventBus().onSaving.connect(self._handleSave)

        self._dynamicMesh = DynamicMesh()

    def getDynamicMesh(self, rname: str | None = None):
        if rname is None:
            return self._dynamicMesh
        return self._dynamicMesh.ensureRegionMotion(rname) if self._dynamicMesh.regionMotions \
            else self._dynamicMesh

    def hasMotionForRegion(self, rname: str):
        return self._dynamicMesh.hasMotionForRegion(rname)

    def describeWorkflow(self, dynamicMesh=None, rname: str | None = None) -> dict:
        data = self._resolveDescriptionData(dynamicMesh, rname)
        moverType = resolveMoverType(data)
        motionSolverFlavor = resolveMotionSolverFlavor(data)

        if moverType == MoverType.MULTI_VALVE_ENGINE:
            workflow = 'multiValveEngine'
        elif moverType in (MoverType.INK_JET, MoverType.INTERPOLATOR):
            workflow = moverType.value
        elif moverType == MoverType.MOTION_SOLVER:
            workflow = motionSolverFlavor.value
        elif self._hasTopologyWorkflow(data):
            workflow = 'topology'
        else:
            workflow = 'none'

        return {
            'workflow': workflow,
            'motionType': self._enumValue(getattr(data, 'motionType', MotionType.NONE)),
            'moverType': moverType.value,
            'motionSolverFlavor': motionSolverFlavor.value,
            'region': getattr(data, 'region', rname or ''),
            'regionMotions': [rm.region for rm in getattr(data, 'regionMotions', [])],
            'enabled': moverType != MoverType.NONE or self._hasTopologyWorkflow(data),
        }

    def describeOpenFoamOutput(self, dynamicMesh=None, rname: str | None = None) -> dict:
        data = self._resolveDescriptionData(dynamicMesh, rname)
        workflow = self.describeWorkflow(data, rname)
        moverType = resolveMoverType(data)
        motionSolverFlavor = resolveMotionSolverFlavor(data)

        blocks = []
        files = []
        auxiliaryFiles = []

        if moverType != MoverType.NONE:
            blocks.append({'name': 'mover', 'type': moverType.value})
            files.append('constant/dynamicMeshDict')

        if moverType == MoverType.MOTION_SOLVER:
            blocks.append({'name': 'motionSolver', 'type': motionSolverFlavor.value})

        topoChanger = getattr(data, 'topoChanger', None)
        advancedOptions = getattr(data, 'advancedOptions', None)
        if self._isEnabled(topoChanger) or getattr(advancedOptions, 'topoChangerEnabled', False):
            blocks.append({
                'name': 'topoChanger',
                'type': self._topoChangerType(data),
            })
            if 'constant/dynamicMeshDict' not in files:
                files.append('constant/dynamicMeshDict')

        if getattr(advancedOptions, 'distributorEnabled', False):
            blocks.append({
                'name': 'distributor',
                'type': getattr(advancedOptions, 'distributorType', 'none'),
            })
            if 'constant/dynamicMeshDict' not in files:
                files.append('constant/dynamicMeshDict')

        zonesGenerator = getattr(data, 'zonesGenerator', None)
        if self._isEnabled(zonesGenerator):
            blocks.append({
                'name': 'zonesGenerator',
                'type': 'zonesGenerator',
            })
            auxiliaryFiles.append('constant/zonesGenerator')

        meshSequence = getattr(data, 'meshSequence', None)
        if self._isEnabled(meshSequence):
            blocks.append({
                'name': 'meshSequence',
                'type': getattr(getattr(meshSequence, 'sourceKind', None), 'value', 'meshSequence'),
            })
            auxiliaryFiles.extend(['constant/meshTimes', 'constant/meshes'])

        if getattr(advancedOptions, 'rawAdvancedDict', ''):
            blocks.append({'name': 'advancedOptions', 'type': 'rawAdvancedDict'})
            if 'constant/dynamicMeshDict' not in files:
                files.append('constant/dynamicMeshDict')

        return {
            **workflow,
            'files': files,
            'auxiliaryFiles': auxiliaryFiles,
            'blocks': blocks,
        }

    def describeBoundaryConditionImpact(self, dynamicMesh=None, rname: str | None = None) -> dict:
        data = self._resolveDescriptionData(dynamicMesh, rname)
        motionSolverFlavor = resolveMotionSolverFlavor(data)
        boundaries = []
        requiredFields = []
        notes = []

        if motionSolverFlavor == MotionType.MOVING_BOUNDARY:
            requiredFields.append('0/pointDisplacement')
            notes.append('OpenFOAM v13 may also require pointMotionU or pointMotionUx depending on the selected solver family.')
            for entry in getattr(data, 'movingBoundaries', []):
                boundaryInfo = self._boundaryInfo(entry.boundary)
                boundaries.append({
                    'boundary': entry.boundary,
                    'name': boundaryInfo['name'],
                    'patchType': boundaryInfo['type'],
                    'pointMotionType': entry.pointMotionType.value,
                    'generatedField': 'pointDisplacement',
                    'generatedBoundaryType': self._pointDisplacementBoundaryType(entry),
                    'usesFixedNormal': entry.useFixedNormal,
                })

        elif motionSolverFlavor == MotionType.RIGID_BODY_DYNAMICS:
            requiredFields.append('0/pointDisplacement')
            notes.append('Rigid body patches are written as calculated pointDisplacement boundaries; other patches remain fixed-value zero.')
            for body in getattr(getattr(data, 'rigidBodyDynamics', None), 'bodies', []):
                for boundary in getattr(body, 'boundaries', []):
                    boundaryInfo = self._boundaryInfo(boundary)
                    boundaries.append({
                        'boundary': boundary,
                        'name': boundaryInfo['name'],
                        'patchType': boundaryInfo['type'],
                        'body': getattr(body, 'name', ''),
                        'generatedField': 'pointDisplacement',
                        'generatedBoundaryType': 'calculated',
                    })

        return {
            'motionSolverFlavor': motionSolverFlavor.value,
            'requiredFields': requiredFields,
            'boundaries': boundaries,
            'notes': notes,
        }

    def validateChtInterfaceMotion(self) -> list[str]:
        if not coredb.loaded():
            return []

        db = coredb.CoreDB()
        errors = []
        seen = set()
        for rname in db.getRegions():
            for bcid, bcname, bctype in db.getBoundaryConditions(rname):
                if BoundaryType(bctype) != BoundaryType.THERMO_COUPLED_WALL:
                    continue
                xpath = BoundaryDB.getXPath(bcid)
                coupled = db.getValue(xpath + '/coupledBoundary')
                if coupled == '0':
                    continue
                pair = frozenset({str(bcid), str(coupled)})
                if pair in seen:
                    continue
                seen.add(pair)

                otherRegion = BoundaryDB.getBoundaryRegion(coupled)
                movingThis = self._boundaryHasActiveMotion(rname, str(bcid))
                movingOther = self._boundaryHasActiveMotion(otherRegion, str(coupled))
                if movingThis != movingOther:
                    errors.append(
                        f'Thermo-coupled wall "{bcname}" has one-sided dynamic mesh motion. '
                        f'Enable compatible motion on both coupled patches or keep both fixed.')

        return errors

    def _boundaryHasActiveMotion(self, rname: str, bcid: str) -> bool:
        data = self._dynamicMesh.motionForRegion(rname)
        if hasattr(data, 'enabled') and not data.enabled:
            return False

        flavor = resolveMotionSolverFlavor(data)
        if flavor == MotionType.MOVING_CELL_ZONE:
            return bool(data.motionDefinitions)

        if flavor == MotionType.MOVING_BOUNDARY:
            entry = next((mb for mb in data.movingBoundaries if mb.boundary == bcid), None)
            return entry is not None and entry.pointMotionType in (
                PointMotionType.PRESCRIBED_MOTION,
                PointMotionType.RIGID_BODY_MOTION,
                *PRESCRIBED_DISPLACEMENT_TYPES,
            )

        if flavor == MotionType.RIGID_BODY_DYNAMICS:
            return any(bcid in body.boundaries for body in data.rigidBodyDynamics.bodies)

        return False

    async def load(self):
        db = coredb.CoreDB()
        self._dynamicMesh.replaceWith(DynamicMesh.fromElement(db.getElement(DYNAMIC_MESH_PATH)))
        # ToDo: For compatibility. Remove this code block after 20271231
        # Add boundaries to moving boundary list
        # Begin
        if len(self._dynamicMesh.movingBoundaries) == 0 and not self._dynamicMesh.regionMotions:
            rnames = db.getRegions()

            if len(rnames) == 1:  # Dynamic Mesh does not support multi-region
                boundaries = [str(bcid) for bcid, bcname, typeStr in db.getBoundaryConditions(rnames[0])]
                self._dynamicMesh.movingBoundaries = self._generateMovingBoundaries(boundaries)
            elif len(rnames) > 1:
                for rname in rnames:
                    boundaries = [str(bcid) for bcid, bcname, typeStr in db.getBoundaryConditions(rname)]
                    self._dynamicMesh.regionMotions.append(
                        DynamicMeshRegionMotion(region=rname,
                                                movingBoundaries=self._generateMovingBoundaries(boundaries)))
        # End

    def saveToCoreDB(self) -> bool:
        """Put the dynamic-mesh settings in CoreDB. Returns False, writing
        nothing, when CoreDB holds them already (WB3: the save after a mesh load
        or a plain Save then neither validates the document nor marks it changed).
        An open CoreDB transaction covers the write; else it takes its own."""
        db = coredb.CoreDB()
        element = self._dynamicMesh.toElement('dynamicMesh')
        if self._sameElement(db.getElement(DYNAMIC_MESH_PATH), element):
            return False

        if getattr(db, '_backupTree', None):   # inside a transaction (see coredb.require_transaction)
            db.replaceElement(DYNAMIC_MESH_PATH, element)
        else:
            with db:
                db.replaceElement(DYNAMIC_MESH_PATH, element)

        return True

    @staticmethod
    def _sameElement(a, b) -> bool:
        """Same tags (with their namespace), attributes, text and nesting, in the
        same order. Namespace prefixes and the tail of *a* itself do not count."""
        nodesA, nodesB = list(a.iter()), list(b.iter())
        if len(nodesA) != len(nodesB):
            return False
        for x, y in zip(nodesA, nodesB):
            if x.tag != y.tag or len(x) != len(y) or dict(x.attrib) != dict(y.attrib):
                return False
            if (x.text or '') != (y.text or ''):
                return False
            if x is not a and (x.tail or '') != (y.tail or ''):
                return False
        return True

    async def _handleProjectOpen(self):
        await self.load()

    async def _handleProjectClose(self):
        self._dynamicMesh.replaceWith(DynamicMesh())

    async def _handleMeshUpdate(self,
                                oldMesh: dict[str, RegionComponents],
                                newMesh: dict[str, RegionComponents]):

        if len(newMesh) == 0:
            return

        if len(newMesh) > 1:
            self._syncRegionMotions(oldMesh, newMesh)
            return

        newDefaultRegion = list(newMesh.values())[0]
        newBoundaries = bidict(newDefaultRegion['boundaries'])
        newCellZones  = bidict(newDefaultRegion['cellZones'])

        if len(oldMesh) == 0:
            self._dynamicMesh.replaceWith(DynamicMesh())
            boundaries = [bcid for bcname, bcid in newBoundaries.items()]
            self._dynamicMesh.movingBoundaries = self._generateMovingBoundaries(boundaries)
            return

        oldDefaultRegion = list(oldMesh.values())[0]
        oldBoundaries = bidict(oldDefaultRegion['boundaries'])
        oldCellZones  = bidict(oldDefaultRegion['cellZones'])

        for md in self._dynamicMesh.motionDefinitions:
            md.processMeshUpdate(oldCellZones, newCellZones)

        newMovingBoundaries: list[MovingBoundaryEntry] = []
        for bcname, bcid in newBoundaries.items():
            if bcname in oldBoundaries:
                mb = next(mb for mb in self._dynamicMesh.movingBoundaries if mb.boundary == oldBoundaries[bcname])
            else:
                mb = MovingBoundaryEntry(boundary=bcid)

            newMovingBoundaries.append(mb)

        self._dynamicMesh.movingBoundaries = newMovingBoundaries

        for body in self._dynamicMesh.rigidBodyDynamics.bodies:
            body.processMeshUpdate(oldBoundaries, newBoundaries)

    def _syncRegionMotions(self,
                           oldMesh: dict[str, RegionComponents],
                           newMesh: dict[str, RegionComponents]):
        existing = {rm.region: rm for rm in self._dynamicMesh.regionMotions}
        synced: list[DynamicMeshRegionMotion] = []

        for rname, newRegion in newMesh.items():
            regionMotion = existing.get(rname, DynamicMeshRegionMotion(region=rname))
            newBoundaries = bidict(newRegion['boundaries'])
            newCellZones = bidict(newRegion['cellZones'])

            if rname not in oldMesh:
                if not regionMotion.movingBoundaries:
                    regionMotion.movingBoundaries = self._generateMovingBoundaries(
                        [bcid for bcname, bcid in newBoundaries.items()])
                synced.append(regionMotion)
                continue

            oldRegion = oldMesh[rname]
            oldBoundaries = bidict(oldRegion['boundaries'])
            oldCellZones = bidict(oldRegion['cellZones'])

            for md in regionMotion.motionDefinitions:
                md.processMeshUpdate(oldCellZones, newCellZones)

            newMovingBoundaries: list[MovingBoundaryEntry] = []
            for bcname, bcid in newBoundaries.items():
                if bcname in oldBoundaries:
                    mb = next((mb for mb in regionMotion.movingBoundaries
                               if mb.boundary == oldBoundaries[bcname]), None)
                    if mb is None:
                        mb = MovingBoundaryEntry(boundary=bcid)
                else:
                    mb = MovingBoundaryEntry(boundary=bcid)
                newMovingBoundaries.append(mb)
            regionMotion.movingBoundaries = newMovingBoundaries

            for body in regionMotion.rigidBodyDynamics.bodies:
                body.processMeshUpdate(oldBoundaries, newBoundaries)

            synced.append(regionMotion)

        self._dynamicMesh.regionMotions = synced

    # This method is left here just to leave a scaffold for future evolution
    async def _handleBoundaryTypeChange(self, bcid: str, oldType: BoundaryType, newType: BoundaryType):
        boundaryEntry = next((be for be in self._dynamicMesh.movingBoundaries if be.boundary == bcid), None)
        if boundaryEntry is None:
            return  # FF-0899: a boundary outside the root movingBoundaries (region motion) is not an error

    def _handleSave(self):
        self.saveToCoreDB()

    def _generateMovingBoundaries(self, boundaries: list[str]):
        movingBoundaries = []
        for bcid in boundaries:
            mb = MovingBoundaryEntry(boundary=str(bcid))
            movingBoundaries.append(mb)

        return movingBoundaries

    def _resolveDescriptionData(self, dynamicMesh=None, rname: str | None = None):
        if dynamicMesh is not None:
            return dynamicMesh.motionForRegion(rname) if rname and hasattr(dynamicMesh, 'motionForRegion') else dynamicMesh
        return self.getDynamicMesh(rname)

    @staticmethod
    def _enumValue(value):
        return value.value if hasattr(value, 'value') else str(value)

    @staticmethod
    def _isEnabled(value) -> bool:
        return bool(value is not None and getattr(value, 'enabled', False))

    def _hasTopologyWorkflow(self, data) -> bool:
        advancedOptions = getattr(data, 'advancedOptions', None)
        return any([
            self._isEnabled(getattr(data, 'topoChanger', None)),
            self._isEnabled(getattr(data, 'zonesGenerator', None)),
            self._isEnabled(getattr(data, 'meshSequence', None)),
            getattr(advancedOptions, 'topoChangerEnabled', False),
            getattr(advancedOptions, 'distributorEnabled', False),
        ])

    def _topoChangerType(self, data) -> str:
        topoChanger = getattr(data, 'topoChanger', None)
        if self._isEnabled(topoChanger):
            return self._enumValue(getattr(topoChanger, 'changerType', 'none'))

        advancedOptions = getattr(data, 'advancedOptions', None)
        return getattr(advancedOptions, 'topoChangerType', 'none')

    def _boundaryInfo(self, bcid: str) -> dict:
        if not coredb.loaded():
            return {'name': str(bcid), 'type': ''}

        try:
            return {
                'name': BoundaryDB.getBoundaryName(bcid),
                'type': BoundaryDB.getBoundaryType(bcid).value,
            }
        except Exception:
            return {'name': str(bcid), 'type': ''}

    @staticmethod
    def _pointDisplacementBoundaryType(entry: MovingBoundaryEntry) -> str:
        if entry.pointMotionType == PointMotionType.FIXED:
            return 'fixedValue'
        if entry.pointMotionType == PointMotionType.SLIP:
            return 'fixedNormalSlip' if entry.useFixedNormal else 'slip'
        if entry.pointMotionType == PointMotionType.PRESCRIBED_MOTION:
            return 'solidBodyMotionDisplacement'
        if entry.pointMotionType == PointMotionType.RIGID_BODY_MOTION:
            return 'calculated'  # FF-0899: the writer's entry (pointDisplacement.py _constructRigidBodyMotion)
        return entry.pointMotionType.value

# Auto-instantiate the singleton so that event bus connections are established at import time
_instance = DynamicMeshService()

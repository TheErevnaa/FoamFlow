#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import math
import tempfile
from uuid import UUID

from foamflow.base.dynamic_mesh.dynamic_mesh import (
    MotionType, MoverType, resolveMotionSolverFlavor, resolveMoverType,
)
from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
from foamflow.base.dynamic_mesh.motion_function import MotionFunction, MotionFunctionType
from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
from foamflow.base.dynamic_mesh.restraint import RestraintType
from foamflow.base.dynamic_mesh.rigid_body_dynamics import Joint, JointType
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.file_system import FileSystem
from foamflow.coredb.app_settings import AppSettings

log = logging.getLogger(__name__)

# Saved-project compatibility: keys that were once offered under a name v13 does
# not register. Mapped to the real TypeName so an old project still generates.
_MOTION_SOLVER_ALIASES = {
    'displacementLayeredMotion': 'displacementLayered',
}


def _is_v13_backend() -> bool:
    try:
        return AppSettings.getSolverBackend() == 'openfoam_v13'
    except Exception:
        return False


def _clean_number(v):
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return v
    return int(fv) if fv.is_integer() else fv


def _rotation_omega(f: MotionFunction, *, v13_flat: bool = False):
    if getattr(f, 'omegaFunction', None) is not None and f.omegaFunction.enabled:
        omega = f.omegaFunction
        if omega.functionType == 'scaleTable':
            return {
                'type': 'scale',
                'scale': {
                    'type': 'table',
                    'values': [[_clean_number(t), _clean_number(v)] for t, v in omega.values],
                },
                'value': _clean_number(omega.value),
            }
    if v13_flat:
        return f'{_clean_number(f.rpm)} [rpm]'
    return float(f.rpm) * 2 * math.pi / 60.0


def _flatten_solid_body_motion(motion: dict) -> dict:
    result = {'solidBodyMotionFunction': motion['solidBodyMotionFunction']}
    coeff_key = motion['solidBodyMotionFunction'] + 'Coeffs'
    result.update(motion.get(coeff_key, {}))
    return result


def getMotionFunctionDict(f: MotionFunction, *, v13_flat: bool = False):
    if f.functionType == MotionFunctionType.ROTATION:
        return {
            'solidBodyMotionFunction': 'rotatingMotion',
            'rotatingMotionCoeffs': {
                'origin': f.origin.toFloatList(),
                'axis': f.axis.toFloatList(),
                'omega': _rotation_omega(f, v13_flat=v13_flat)
            }
        }
    elif f.functionType == MotionFunctionType.ROTATING_OSCILLATION:
        return {
            'solidBodyMotionFunction': 'oscillatingRotatingMotion',
            'oscillatingRotatingMotionCoeffs': {
                'origin': f.origin.toFloatList(),
                'amplitude': f.angularAmplitude.toFloatList(),
                'omega': float(f.rpm) * 2 * math.pi / 60.0
            }
        }
    elif f.functionType == MotionFunctionType.LINEAR_TRANSLATION:
        return {
            'solidBodyMotionFunction': 'linearMotion',
            'linearMotionCoeffs': {
                'velocity': f.velocity.toFloatList()
            }
        }
    elif f.functionType == MotionFunctionType.LINEAR_OSCILLATION:
        return {
            'solidBodyMotionFunction': 'oscillatingLinearMotion',
            'oscillatingLinearMotionCoeffs': {
                'amplitude': f.linearAmplitude.toFloatList(),
                'omega': _clean_number(float(f.frequency) * 2 * math.pi)
            }
        }
    elif f.functionType == MotionFunctionType.MANUAL_POSITION:
        return {
            'solidBodyMotionFunction': 'tabulated6DoFMotion',
            'tabulated6DoFMotionCoeffs': {
                'CofG': f.origin.toFloatList(),
                'timeDataFileName': f'"<constant>/{uuidToNnstr(f.uuid)}"'
            }
        }
    elif f.functionType == MotionFunctionType.SIX_DOF_MOTION:
        # v13 sixDoFMotion::read: CofG plus `translation` and `rotation` as
        # Function1<vector>. The tutorials give both as a `table` reading two
        # columns of one data file (incompressibleVoF/sloshingTank3D6DoF).
        def _table(fileName, columns):
            entry = {'type': 'table'}
            if str(fileName).strip():
                entry['file'] = f'"{str(fileName).strip()}"'
            cols = [int(c) for c in str(columns).replace(',', ' ').split() if c.strip()]
            if cols:
                entry['columns'] = cols
            return entry

        return {
            'solidBodyMotionFunction': 'sixDoFMotion',
            'sixDoFMotionCoeffs': {
                'CofG': f.origin.toFloatList(),
                'translation': _table(f.sixDoF.translationFile, f.sixDoF.translationColumns),
                'rotation': _table(f.sixDoF.rotationFile, f.sixDoF.rotationColumns),
            }
        }
    elif f.functionType == MotionFunctionType.SDA:
        # Ship Design Analysis motion (G-04 follow-up, 2026-06-12):
        # cf. tutorials/incompressibleVoF/sloshingTank2D constant/dynamicMeshDict.
        return {
            'solidBodyMotionFunction': 'SDA',
            'SDACoeffs': {
                'CofG': f.origin.toFloatList(),
                'lambda': f.sda.scaleRatio,
                'rollAmax': f.sda.rollAmax,
                'rollAmin': f.sda.rollAmin,
                'heaveA': f.sda.heaveA,
                'swayA': f.sda.swayA,
                'Q': f.sda.Q,
                'Tp': f.sda.Tp,
                'Tpn': f.sda.Tpn,
                'dTi': f.sda.dTi,
                'dTp': f.sda.dTp,
            }
        }


def writeManualPositionsDataFile(f: MotionFunction):
    # Write the table consumed by tabulated6DoFMotion. Format:
    #     N
    #     (
    #         (t ((surge sway heave) (roll pitch yaw)))
    #         ...
    #     )
    p = f.positions
    assert len(p.t) == len(p.surge) == len(p.sway) == len(p.heave) \
            == len(p.roll) == len(p.pitch) == len(p.yaw)

    path = FileSystem.constantPath() / uuidToNnstr(f.uuid)
    with open(path, 'w') as file:
        file.write(f'{len(p.t)} (\n')
        for i in range(len(p.t)):
            file.write(f'({p.t[i]} (({p.surge[i]} {p.sway[i]} {p.heave[i]}) ({p.roll[i]} {p.pitch[i]} {p.yaw[i]})))\n')
        file.write(')\n')


class DynamicMeshDict(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'dynamicMeshDict')

        self._rname = rname

        self._dynamicMesh = DynamicMeshService().getDynamicMesh()

    def build(self):
        if self._data is not None:
            return self

        # Resolve region-specific motion when the root DynamicMesh has regionMotions.
        # motionForRegion() returns the per-region DynamicMeshRegionMotion (or self
        # when there are no regionMotions), so a single-region case continues to work
        # exactly as before.
        mesh = self._dynamicMesh.motionForRegion(self._rname) if self._rname else self._dynamicMesh

        _saved = self._dynamicMesh
        self._dynamicMesh = mesh
        try:
            moverType = resolveMoverType(self._dynamicMesh)
            if moverType == MoverType.MULTI_VALVE_ENGINE:
                self._buildMultiValveEngine()
            elif moverType == MoverType.MOTION_SOLVER:
                # The motionSolver mover dispatches on the legacy motionType flavor.
                self._buildMotionSolver()
            if self._data is None:
                self._data = {}
            self._appendFirstClassDynamicMeshBlocks()
            self._appendAdvancedDynamicBlocks()
        finally:
            self._dynamicMesh = _saved

        return self

    # ── H3: Preview mode — generate() / write() split ─────────────────────────
    #
    # generate() produces the formatted OpenFOAM dictionary string WITHOUT
    # touching the filesystem.  The GUI preview panel calls this; the case
    # generator calls write() as before.  Both paths go through build() so the
    # logic stays in one place.

    def generate(self) -> str:
        """Build and return the formatted dynamicMeshDict string (no I/O).

        Safe to call from the GUI preview panel without a valid case path.
        Returns an empty string when the dynamic mesh is inactive.
        """
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator

        self.build()
        if not self._data:
            return ''
        return str(FoamFileGenerator(self._serializationData(), header=self._header))

    def _serializationData(self):
        """Return writer-only values without leaking PyFoam types from asDict()."""
        data = dict(self._data or {})
        topo = data.get('topoChanger')
        if not isinstance(topo, dict):
            return data
        topo = dict(topo)
        cycle = topo.get('cycle')
        if isinstance(cycle, str) and cycle.strip().startswith('#'):
            # PyFoam quotes directive strings.  Use Unparsed only at the I/O
            # boundary so the public dictionary remains plain Python data.
            from PyFoam.Basics.DataStructures import Unparsed
            topo['cycle'] = Unparsed(cycle.strip())
        data['topoChanger'] = topo
        return data

    def _write(self, processorNo=None):
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        path = self.fullPath(processorNo)
        if self._data:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, 'w', encoding='utf-8') as stream:
                stream.write(str(FoamFileGenerator(
                    self._serializationData(), header=self._header)))
        else:
            path.unlink(missing_ok=True)

    def writeAtomic(self):
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        if self._data:
            with tempfile.NamedTemporaryFile(
                    mode='w', delete=False, dir=self.fullPath().parent,
                    encoding='utf-8') as stream:
                stream.write(str(FoamFileGenerator(
                    self._serializationData(), header=self._header)))
                temporary = stream.name
            from pathlib import Path
            Path(temporary).replace(self.fullPath())

    def generatePreview(self) -> str:
        """Public alias for the GUI dictionary preview panel.

        Resets internal state so repeated calls always reflect current model
        data (the cached self._data would otherwise serve stale content).
        """
        self._data = None   # force rebuild so GUI always sees fresh output
        return self.generate()

    def _buildMotionSolver(self):
        """The motionSolver mover: dispatch on the legacy motionType flavor.

        Output is identical to the pre-refactor build() so existing rotating-zone,
        moving-boundary and rigid-body cases are byte-for-byte unchanged.
        """
        flavor = resolveMotionSolverFlavor(self._dynamicMesh)
        if flavor == MotionType.MOVING_CELL_ZONE:
            self._buildMovingCellZone()
        elif flavor == MotionType.MOVING_BOUNDARY:
            self._buildMovingBoundary()
        elif flavor == MotionType.RIGID_BODY_DYNAMICS:
            self._buildRigidBodyDynamics()

    def _buildMultiValveEngine(self):
        """Emit the v13 ``mover { type multiValveEngine; ... }`` block (+ topoChanger).

        Layer-1 authoring only: the per-event meshes consumed by a meshToMesh
        topoChanger (constant/meshTimes + per-time meshes) are produced by the
        external mesh-prep pipeline, not here.
        """
        from foamflow.base.dynamic_mesh.mover_multivalve_engine import MotionLawType

        mve = self._dynamicMesh.multiValveEngine

        def _num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return v

        def motionLawDict(law):
            if law.lawType == MotionLawType.CRANK_CONNECTING_ROD:
                return {
                    'type': 'crankConnectingRodMotion',
                    'conRodLength': _num(law.conRodLength),
                    'stroke': _num(law.stroke),
                }
            return {
                'type': 'table',
                'values': [[_num(t), _num(lift)] for t, lift in law.values],
                'outOfBounds': law.outOfBounds,
                'interpolationScheme': law.interpolationScheme,
            }

        def componentDict(comp, is_valve):
            d = {
                'patches': list(comp.patches),
                'axis': comp.axis.toFloatList(),
                'movingFrozenLayerThickness': _num(comp.movingFrozenLayerThickness),
                'travelInterval': _num(comp.travelInterval),
                'cosineScale': _num(comp.cosineScale),
            }
            if is_valve:
                d['minLift'] = _num(comp.minLift)
            d['motion'] = motionLawDict(comp.motionLaw)
            # Cell zones moving rigidly with / frozen against this component —
            # emitted only when present (a flat piston / simple valve has none).
            if getattr(comp, 'movingZones', None):
                d['movingZones'] = list(comp.movingZones)
            if getattr(comp, 'frozenZones', None):
                d['frozenZones'] = list(comp.frozenZones)
            return d

        mover = {
            'type': 'multiValveEngine',
            'libs': ['"libfvMeshMoversMultiValveEngine.so"'],
            'slidingPatches': list(mve.slidingPatches),
            'linerPatches': list(mve.linerPatches),
            'piston': componentDict(mve.piston, is_valve=False),
        }
        if mve.valves:
            mover['valves'] = {v.name: componentDict(v, is_valve=True) for v in mve.valves}

        self._data = {'mover': mover}

    def _topoChangerDict(self, topo):
        if topo is None or not topo.enabled:
            return None

        def _num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return v

        if topo.changerType == TopoChangerType.MESH_TO_MESH:
            if topo.timesInline:
                times = [_num(t) for t in topo.timesInline]
            else:
                times = [f'#include "{topo.timesInclude}"']
            topoDict = {
                'type': 'meshToMesh',
                'libs': ['"libmeshToMeshTopoChanger.so"'],
                'times': times,
                'timeDelta': _num(topo.timeDelta),
            }
            if str(topo.repeat).strip():
                topoDict['repeat'] = _num(topo.repeat)
            if str(getattr(topo, 'cycle', '')).strip():
                # Keep the authoring value lossless in asDict().  Directive
                # wrapping belongs at the serialization boundary above.
                topoDict['cycle'] = str(topo.cycle).strip()
            if str(getattr(topo, 'begin', '')).strip():
                topoDict['begin'] = _num(topo.begin)
            return topoDict

        if topo.changerType == TopoChangerType.REFINER:
            # Use structured RefinerTopoChanger when available
            from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
            if topo.refiner is not None and isinstance(topo.refiner, RefinerTopoChanger):
                return topo.refiner.asDict()

        # Fallback: raw coefficients passthrough for unknown types
        topoDict = dict(getattr(topo, 'rawCoeffs', None) or {})
        topoDict.setdefault('type', topo.changerType.value)
        return topoDict

    def _appendFirstClassDynamicMeshBlocks(self):
        """Emit first-class topoChanger, distributor, and zonesGenerator blocks.

        First-class structured models take precedence over advanced raw dicts.
        """
        topo = self._dynamicMesh.topoChanger
        topoDict = self._topoChangerDict(topo)
        if topoDict:
            self._data['topoChanger'] = topoDict

        # First-class distributor (V2-2)
        from foamflow.base.dynamic_mesh.distributor import DynamicMeshDistributor
        distributor = getattr(self._dynamicMesh, 'distributor', None)
        if distributor is not None and isinstance(distributor, DynamicMeshDistributor) and distributor.enabled:
            self._data['distributor'] = distributor.asDict()

        # constant/zonesGenerator (cell/face zone generation, e.g. ignition zone)
        if self._dynamicMesh.zonesGenerator.enabled:
            self._writeZonesGenerator(self._dynamicMesh.zonesGenerator)

    def _appendAdvancedDynamicBlocks(self):
        """Apply advanced (raw) overrides — with collision detection.

        Audit C3: self._data.update(raw) silently overwrites structured blocks.
        Emit an import-time warning when first-class and advanced both set the
        same key so that the user can diagnose the collision before export.
        """
        import logging
        _log = logging.getLogger(__name__)

        adv = self._dynamicMesh.advancedOptions
        if not adv:
            return

        if adv.topoChangerEnabled and adv.topoChangerType and adv.topoChangerType != 'none':
            if 'topoChanger' in self._data:
                _log.warning(
                    "DynamicMeshDict: first-class topoChanger AND advanced "
                    "topoChangerEnabled are both set — advanced dict will overwrite "
                    "the structured block. Disable one to avoid silent data loss."
                )
            self._data['topoChanger'] = adv.topoChangerCoeffs if adv.topoChangerCoeffs else {
                'type': adv.topoChangerType
            }
        if adv.distributorEnabled and adv.distributorType and adv.distributorType != 'none':
            if 'distributor' in self._data:
                _log.warning(
                    "DynamicMeshDict: first-class distributor AND advanced "
                    "distributorEnabled are both set — advanced dict will overwrite "
                    "the structured block. Disable one to avoid silent data loss."
                )
            self._data['distributor'] = adv.distributorCoeffs if adv.distributorCoeffs else {
                'type': adv.distributorType
            }
        if adv.rawAdvancedDict:
            import yaml
            try:
                raw = yaml.safe_load(adv.rawAdvancedDict) or {}
                collisions = [k for k in raw if k in self._data]
                if collisions:
                    _log.warning(
                        "DynamicMeshDict: rawAdvancedDict overwrites structured keys: %s. "
                        "Use expert mode intentionally or clear rawAdvancedDict.",
                        collisions,
                    )
                self._data.update(raw)
            except Exception as e:
                _log.warning(f"Failed to parse rawAdvancedDict: {e}")

    def _writeZonesGenerator(self, zonesGenerator):
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator

        # Use the structured asDict() if available (V2-4 model), else legacy inline
        data = {}
        for z in zonesGenerator.zones:
            if hasattr(z, 'asDict'):
                zd = z.asDict()
            else:
                zd = {
                    'type': z.shape,
                    'zoneType': z.zoneType,
                    'moveUpdate': 'true' if z.moveUpdate else 'false',
                    'point1': z.point1.toFloatList(),
                    'point2': z.point2.toFloatList(),
                }
                try:
                    zd['radius'] = float(z.radius)
                except (TypeError, ValueError):
                    zd['radius'] = z.radius
            data[z.name] = zd

        # constant/zonesGenerator is read during fvMesh construction;
        # system/createZonesDict is what the standalone createZones utility
        # reads (venturiTube). Same content, different consumer.
        if getattr(zonesGenerator, 'target', 'zonesGenerator') == 'createZonesDict':
            header = dict(self._header)
            header['object'] = 'createZonesDict'
            header['location'] = '"system"'
            path = self.fullPath().parent.parent / 'system' / 'createZonesDict'
        else:
            header = dict(self._header)
            header['object'] = 'zonesGenerator'
            path = self.fullPath().parent / 'zonesGenerator'
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(str(FoamFileGenerator(data, header=header)))

    def _buildMovingCellZone(self):
        def _cell_zone_entry(motionDefinition):
            if not motionDefinition.cellZones:
                return None
            cellZoneNames = [CellZoneDB.getCellZoneName(czid) for czid in motionDefinition.cellZones]
            if any(CellZoneDB.isRegion(name) for name in cellZoneNames):
                return 'all'
            if len(cellZoneNames) == 1:
                # v13 zoneGenerators::lookup takes the zone WORD; the quoted
                # regex form '"(ball)"' is searched literally and fatals
                # "Cannot find cellZone (ball)" (ballValve mover).
                return cellZoneNames[0]
            return '"(' + '|'.join(cellZoneNames) + ')"'

        def _single_solver_dict(motionDefinition):
            mFunction = motionDefinition.motionFunctions[0]
            if mFunction.functionType == MotionFunctionType.MANUAL_POSITION:
                writeManualPositionsDataFile(mFunction)
            data = {
                'motionSolver': 'solidBody',
                **_flatten_solid_body_motion(getMotionFunctionDict(mFunction, v13_flat=True)),
            }
            cellZone = _cell_zone_entry(motionDefinition)
            if cellZone:
                data['cellZone'] = cellZone
            return data

        def _multi_solver_dict(motionDefinition):
            """v13 flat multiMotion: the component motions are named sub-dicts
            of the mover itself, not a solidBodyCoeffs sub-dict
            (incompressibleVoF/sloshingCylinder, incompressibleFluid/testTubeMixer)."""
            data = {'motionSolver': 'solidBody',
                    'solidBodyMotionFunction': 'multiMotion'}
            cellZone = _cell_zone_entry(motionDefinition)
            if cellZone:
                data['cellZone'] = cellZone
            for mFunction in motionDefinition.motionFunctions:
                if mFunction.functionType == MotionFunctionType.MANUAL_POSITION:
                    writeManualPositionsDataFile(mFunction)
                data[uuidToNnstr(mFunction.uuid)] = getMotionFunctionDict(
                    mFunction, v13_flat=True)
            return data

        if _is_v13_backend() and len(self._dynamicMesh.motionDefinitions) == 1:
            functions = self._dynamicMesh.motionDefinitions[0].motionFunctions
            if len(functions) == 1:
                solverDict = _single_solver_dict(self._dynamicMesh.motionDefinitions[0])
            elif len(functions) > 1:
                solverDict = _multi_solver_dict(self._dynamicMesh.motionDefinitions[0])
            else:
                solverDict = None
            if solverDict is not None:
                self._data = {
                    'mover': {
                        'type': 'motionSolver',
                        'libs': ['"libfvMotionSolvers.so"'],
                        **solverDict
                    }
                }
                return

        solvers = {}

        for motionDefinition in self._dynamicMesh.motionDefinitions:
            if _is_v13_backend() and len(motionDefinition.motionFunctions) == 1:
                mdData = _single_solver_dict(motionDefinition)
            else:
                multiMotionCoeffs = {}

                for mFunction in motionDefinition.motionFunctions:
                    multiMotionCoeffs[uuidToNnstr(mFunction.uuid)] = getMotionFunctionDict(mFunction)
                    if mFunction.functionType == MotionFunctionType.MANUAL_POSITION:
                        writeManualPositionsDataFile(mFunction)

                mdData = {
                    'motionSolver': 'solidBody',
                    'solidBodyCoeffs': {
                        'solidBodyMotionFunction': 'multiMotion',
                        'multiMotionCoeffs': multiMotionCoeffs
                    }
                }

                cellZone = _cell_zone_entry(motionDefinition)
                if cellZone:
                    mdData['solidBodyCoeffs']['cellZone'] = cellZone

            solvers[uuidToNnstr(motionDefinition.uuid)] = mdData

        if _is_v13_backend():
            self._data = {
                'mover': {
                    'type': 'motionSolver',
                    'libs': ['"libfvMotionSolvers.so"'],
                    'motionSolver': 'motionSolverList',
                    'solvers': solvers
                }
            }
        else:
            self._data = {
                'dynamicFvMesh': 'dynamicMotionSolverListFvMesh',
                'motionSolverLibs': ['fvMotionSolvers'],
                'solvers': solvers
            }

    def _buildSixDoFMover(self, movingBoundaries, adv):
        """OpenFOAM v13 ``sixDoFRigidBodyMotion`` motionSolver mover.

        v13-only: the solver is registered as motionSolver "sixDoFRigidBodyMotion"
        by libsixDoFRigidBodyMotion.so. It moves the patches it is given, so —
        unlike the pre-v13 route — there is NO pointDisplacement boundary
        condition (v13 ships no sixDoFRigidBodyDisplacement pointPatchField).
        Body/solver/constraint/restraint blocks are shared with that BC writer.
        """
        from foamflow.openfoam.boundary_conditions.pointDisplacement import (
            normalizedOrientationTensor)
        from foamflow.openfoam.constant.six_dof_rigid_body import buildBody

        # The body is authored on the moving boundary that carries rigid-body motion.
        entry = next((mb for mb in self._dynamicMesh.movingBoundaries
                      if mb.pointMotionType == PointMotionType.RIGID_BODY_MOTION), None)

        mover = {
            'type': 'motionSolver',
            'libs': ['"libsixDoFRigidBodyMotion.so"'],
            'motionSolver': 'sixDoFRigidBodyMotion',
            'patches': movingBoundaries,
        }
        if adv and adv.sixDoFInnerDistance:
            mover['innerDistance'] = _clean_number(adv.sixDoFInnerDistance)
        if adv and adv.sixDoFOuterDistance:
            mover['outerDistance'] = _clean_number(adv.sixDoFOuterDistance)

        if entry is not None:
            body = buildBody(entry.rigidBodyMotion, normalizedOrientationTensor)
            # centreOfRotation defaults to centreOfMass in v13 and the solver
            # rejects nothing, but the tutorials keep the body block lean.
            body.pop('centreOfRotation', None)
            mover.update(body)

        if adv and adv.sixDoFVelocity:
            mover['velocity'] = [_clean_number(v) for v in adv.sixDoFVelocity]
        if adv and adv.sixDoFAngularMomentum:
            mover['angularMomentum'] = [_clean_number(v) for v in adv.sixDoFAngularMomentum]

        # g / rho are read by the solver to convert patch pressure into force.
        # An incompressible (kinematic-pressure) run needs the rhoInf form.
        try:
            from foamflow.coredb.coredb_reader import CoreDBReader
            from foamflow.coredb.general_db import GeneralDB
            gravity = CoreDBReader().getVector(
                GeneralDB.OPERATING_CONDITIONS_XPATH + '/gravity/direction')
            if gravity and any(float(v) for v in gravity):
                mover['g'] = [_clean_number(v) for v in gravity]
        except Exception:
            log.debug('gravity unavailable for six-DoF mover', exc_info=True)
        try:
            from foamflow.coredb.general_db import GeneralDB
            if not GeneralDB.isCompressible():
                # Kinematic-pressure (incompressible) run: the solver needs the
                # reference density to turn p into a force.
                mover['rho'] = 'rhoInf'
                mover['rhoInf'] = 1
        except Exception:
            log.debug('density regime unavailable for six-DoF mover', exc_info=True)

        mover['report'] = 'on'
        return mover

    def _buildMovingBoundary(self):
        movingBoundaries = [BoundaryDB.getBoundaryName(mb.boundary) for mb in self._dynamicMesh.movingBoundaries
                            if mb.pointMotionType in (PointMotionType.PRESCRIBED_MOTION, PointMotionType.RIGID_BODY_MOTION)]

        # Allow advancedOptions to override solver type and diffusivity
        adv = self._dynamicMesh.advancedOptions
        motionSolver = (
            adv.movingBoundaryMotionSolver
            if adv and adv.movingBoundaryMotionSolver
            else 'displacementLaplacian'
        )
        # Projects saved before the type name was corrected carry the C++ class
        # name; v13 only knows TypeName("displacementLayered").
        motionSolver = _MOTION_SOLVER_ALIASES.get(motionSolver, motionSolver)
        diffusivity = (
            adv.movingBoundaryDiffusivity
            if adv and adv.movingBoundaryDiffusivity
            else 'inverseDistance'
        )
        if _is_v13_backend() and motionSolver == 'sixDoFRigidBodyMotion':
            self._data = {'mover': self._buildSixDoFMover(movingBoundaries, adv)}
            return

        if _is_v13_backend() and motionSolver == 'velocityComponentLaplacian':
            directional = list(getattr(adv, 'movingBoundaryDirectionalDiffusivity', None) or [])
            directional = [_clean_number(v) for v in (directional or [1, 1, 1])]
            self._data = {
                'mover': {
                    'type': 'motionSolver',
                    'libs': ['"libfvMotionSolvers.so"'],
                    'motionSolver': motionSolver,
                    'component': (getattr(adv, 'movingBoundaryComponent', None) or 'x'),
                    'diffusivity': ('directional', directional),
                }
            }
            return

        coeffsKey = motionSolver + 'Coeffs'

        if _is_v13_backend():
            self._data = {
                'mover': {
                    'type': 'motionSolver',
                    'libs': ['"libfvMotionSolvers.so"'],
                    'motionSolver': motionSolver,
                    coeffsKey: {
                        'diffusivity': (diffusivity, movingBoundaries)
                    }
                }
            }
        else:
            self._data = {
                'dynamicFvMesh': 'dynamicMotionSolverFvMesh',
                'motionSolverLibs': ['fvMotionSolvers'],
                'motionSolver': motionSolver,
                coeffsKey: {
                    'diffusivity': (diffusivity, movingBoundaries)
                }
            }

    def _buildRigidBodyDynamics(self):
        rbd = self._dynamicMesh.rigidBodyDynamics

        if rbd.solver.solverType == RigidBodyDynamicsSolverType.NEWMARK:
            solver = {
                'type': 'Newmark',
                'gamma': float(rbd.solver.velocityIntegrationCoefficient),
                'beta': float(rbd.solver.positionIntegrationCoefficient)
            }
        elif rbd.solver.solverType == RigidBodyDynamicsSolverType.CRANK_NICOLSON:
            solver = {
                'type': 'CrankNicolson',
                'aoc': float(rbd.solver.offCenteringAccelerationCoefficient),
                'beta': float(rbd.solver.offCenteringVelocityCoefficient)
            }
        elif rbd.solver.solverType == RigidBodyDynamicsSolverType.SYMPLECTIC:
            solver = {
                'type': 'symplectic',
            }
        else:
            raise AssertionError

        bodies = {}
        restraints = {}  # must be initialised before the loop (empty bodies case)
        for body in rbd.bodies:
            bDict = {
                'type': 'rigidBody',
                'parent': 'root' if body.parent == UUID(int=0) else uuidToNnstr(body.parent),
                'mass': float(body.mass),
                'centreOfMass': body.centerOfMass.toFloatList(),
                'inertia': [float(i) for i in body.momentOfInertia],
                'transform': ([float(i) for i in body.orientation], body.localOrigin.toFloatList()),
                'patches': [BoundaryDB.getBoundaryName(bcid) for bcid in body.boundaries],
                'innerDistance': float(body.deformationOffset),
                'outerDistance': float(body.deformationDistance)
            }

            jDict = self._compactJointDict([self._jointDict(j) for j in body.joints])
            if len(jDict) == 1:
                bDict['joint'] = jDict[0]
            elif len(jDict) > 1:
                bDict['joint'] = {
                    'type': 'composite',
                    'joints': jDict
                }

            bodies[uuidToNnstr(body.uuid)] = bDict

            for r in body.restraints:
                if r.restraintType == RestraintType.SIMPLE_DAMPER:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'linearDamper',
                        'body': uuidToNnstr(body.uuid),
                        'coeff': float(r.dampingConstant)
                    }
                elif r.restraintType == RestraintType.TRANSLATIONAL_SPRING:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'linearSpring',
                        'body': uuidToNnstr(body.uuid),
                        'refAttachmentPt': r.attachmentPoint.toFloatList(),
                        'anchor': r.anchorPoint.toFloatList(),
                        'restLength': float(r.restLength),
                        'stiffness': float(r.springConstant),
                        'damping': float(r.dampingConstant)
                    }
                elif r.restraintType == RestraintType.ROTATIONAL_SPRING:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'linearAxialAngularSpring',
                        'body': uuidToNnstr(body.uuid),
                        'axis': r.axis.toFloatList(),
                        'stiffness': float(r.springConstant),
                        'damping': float(r.dampingConstant)
                    }
                elif r.restraintType == RestraintType.SPHERICAL_ANGULAR_DAMPER:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'sphericalAngularDamper',
                        'body': uuidToNnstr(body.uuid),
                        'coeff': float(r.dampingConstant)
                    }
                elif r.restraintType == RestraintType.EXTERNAL_FORCE:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'externalForce',
                        'body': uuidToNnstr(body.uuid),
                        'location': r.location.toFloatList(),
                        'force': r.force.toFloatList()
                    }
                else:
                    # Fail loud rather than silently dropping a restraint the
                    # writer doesn't recognise (enum/GUI/writer must stay in sync).
                    raise ValueError(
                        f"Unsupported rigid-body restraint type: {r.restraintType}")

        self._data = {
            **({'mover': {'type': 'motionSolver', 'libs': ['"libfvMeshMovers.so"', '"libfvMotionSolvers.so"', '"librigidBodyMeshMotion.so"']}} if _is_v13_backend() else {'dynamicFvMesh': 'dynamicMotionSolverFvMesh'}),
            **({} if _is_v13_backend() else {'motionSolverLibs': ['rigidBodyMeshMotion']}),
            'motionSolver': 'rigidBodyMotion',
            'rigidBodyMotionCoeffs': {
                'solver': solver,
                'accelerationRelaxation': float(rbd.accelerationRelaxationFactor),
                'accelerationDamping': float(rbd.accelerationDampingFactor),
                'bodies': bodies,
            },
            'restraints': restraints
        }

    def _jointDict(self, joint: Joint) -> dict:
        if joint.jointType == JointType.SPHERICAL:
            return {'type': 'Rs' }

        elif joint.jointType == JointType.PRISMATIC:
            if joint.direction.isXAligned():
                return {'type': 'Px' }
            elif joint.direction.isYAligned():
                return {'type': 'Py' }
            elif joint.direction.isZAligned():
                return {'type': 'Pz' }
            else:
                return {'type': 'Pa',
                        'axis': joint.direction.toFloatList() }

        elif joint.jointType == JointType.REVOLUTE:
            if joint.axis.isXAligned():
                return {'type': 'Rx' }
            elif joint.axis.isYAligned():
                return {'type': 'Ry' }
            elif joint.axis.isZAligned():
                return {'type': 'Rz' }
            else:
                return {'type': 'Ra',
                        'axis': joint.axis.toFloatList() }

        else:
            raise AssertionError

    def _compactJointDict(self, joints):
        result = []
        i = 0
        while i < len(joints):
            if i + 2 < len(joints):
                types = [joints[i + k]['type'] for k in range(3)]
                if set(types) == {'Px', 'Py', 'Pz'}:
                    result.append({'type': 'Pxyz'})
                    i += 3
                    continue
                elif all(t in ('Rx', 'Ry', 'Rz') for t in types) and len(set(types)) == 3:
                    axes = ''.join(t[1] for t in types)
                    result.append({'type': f'R{axes}'})
                    i += 3
                    continue
            result.append(joints[i])
            i += 1
        return result

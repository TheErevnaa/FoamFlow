#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging; from foamflow.openfoam.generation_report import writer_fault
import math
import re
import tempfile
from uuid import UUID

from foamflow.base.dynamic_mesh.dynamic_mesh import (
    MotionType, MoverType, resolveMotionSolverFlavor, resolveMoverType,
)
from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
from foamflow.base.dynamic_mesh.dynamic_mesh import FLAT_COEFFS_MOTION_SOLVERS
from foamflow.base.dynamic_mesh.motion_function import MotionFunction, MotionFunctionType
from foamflow.base.dynamic_mesh.moving_boundary import PRESCRIBED_DISPLACEMENT_TYPES, PointMotionType
from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation
from foamflow.base.dynamic_mesh.restraint import RestraintType
from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType, Joint, JointType
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType
from foamflow.services.dynamic_mesh.remesh.contracts import ZoneSet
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
    except Exception as exc:
        writer_fault('dynamic_mesh_dict._is_v13_backend', exc); return False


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
                'omega': _clean_number(float(f.frequency if f.frequency is not None else 0) * 2 * math.pi)
            }
        }
    elif f.functionType == MotionFunctionType.MANUAL_POSITION:
        # J2-F1: v13 has no tabulated6DoFMotion; sixDoFMotion reads the same
        # (t (translation) (rotation[deg])) table through two Function1 tables
        # (sixDoFMotion.C:87-119, as incompressibleVoF/sloshingTank3D6DoF).
        table = f'"$FOAM_CASE/constant/{uuidToNnstr(f.uuid)}"'
        return {
            'solidBodyMotionFunction': 'sixDoFMotion',
            'sixDoFMotionCoeffs': {
                'CofG': f.origin.toFloatList(),
                'translation': {'type': 'table', 'file': table, 'columns': [0, 1]},
                'rotation': {'type': 'table', 'file': table, 'columns': [0, 2]},
            }
        }
    elif f.functionType == MotionFunctionType.SIX_DOF_MOTION:
        # v13 sixDoFMotion::read: CofG plus `translation` and `rotation` as
        # Function1<vector>. The tutorials give both as a `table` reading two
        # columns of one data file (incompressibleVoF/sloshingTank3D6DoF).
        def _table(fileName, columns):
            entry = {'type': 'table'}
            if str(fileName).strip():
                entry['file'] = f'"{str(fileName).strip().strip(chr(34)).strip()}"'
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
    elif f.functionType == MotionFunctionType.AXIS_ROTATION:
        # axisRotationMotion.C:100-101: `origin` and vector `omega` [rad/s].
        return {
            'solidBodyMotionFunction': 'axisRotationMotion',
            'axisRotationMotionCoeffs': {
                'origin': f.origin.toFloatList(),
                'omega': f.axisOmega.toFloatList(),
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
    # Write the table consumed by sixDoFMotion's translation (columns 0 1)
    # and rotation (columns 0 2) Function1 tables (J2-F1). Format, as
    # sloshingTank3D6DoF/constant/6DoF.dat:
    #     N
    #     (
    #         (t (surge sway heave) (roll pitch yaw))
    #         ...
    #     )
    p = f.positions
    assert len(p.t) == len(p.surge) == len(p.sway) == len(p.heave) \
            == len(p.roll) == len(p.pitch) == len(p.yaw)
    if not FileSystem.hasCase(): return     # FF-0388: no case root (the cwd stands in): no stray file
    path = FileSystem.constantPath() / uuidToNnstr(f.uuid)
    with open(path, 'w') as file:
        file.write(f'{len(p.t)} (\n')
        for i in range(len(p.t)):
            file.write(f'({p.t[i]} ({p.surge[i]} {p.sway[i]} {p.heave[i]}) ({p.roll[i]} {p.pitch[i]} {p.yaw[i]}))\n')
        file.write(')\n')


class DynamicMeshDict(DictionaryFile):
    # Class-level defaults: the remesh state is off unless __init__ says otherwise,
    # so a writer built without __init__ (as the rigid-body tests do) stays valid.
    _remeshMinBufferThickness = None
    remeshCapPending = False
    _remeshLocalWindow = False

    def __init__(self, rname: str, remeshMinBufferThickness=None):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'dynamicMeshDict')

        self._rname = rname
        # Local remeshing: thinnest buffer (metres) of the constructed zones.
        # None until the zones exist; the outerDistance cap is then pending.
        self._remeshMinBufferThickness = remeshMinBufferThickness
        self.remeshCapPending = False
        self._remeshLocalWindow = False

        self._dynamicMesh = DynamicMeshService().getDynamicMesh()

    def build(self):
        if self._data is not None:
            return self

        # Resolve region-specific motion when the root DynamicMesh has regionMotions.
        # motionForRegion() returns the per-region DynamicMeshRegionMotion (or self
        # when there are no regionMotions), so a single-region case continues to work
        # exactly as before.
        mesh = self._dynamicMesh.motionForRegion(self._rname) if self._rname else self._dynamicMesh
        # Remesh settings are per region (the root's when there are no regionMotions).
        remesh = self._dynamicMesh.remeshForRegion(self._rname)
        self._remeshLocalWindow = (remesh is not None
                                   and remesh.formulation == RemeshFormulation.LOCAL_WINDOW)
        self.remeshCapPending = False

        _saved = self._dynamicMesh
        self._dynamicMesh = mesh
        try:
            moverType = resolveMoverType(self._dynamicMesh)
            if moverType == MoverType.MULTI_VALVE_ENGINE:
                self._buildMultiValveEngine()
            elif moverType in (MoverType.INK_JET, MoverType.INTERPOLATOR):
                self._buildSimpleMover(moverType)
            elif moverType == MoverType.MOTION_SOLVER:
                # The motionSolver mover dispatches on the legacy motionType flavor.
                self._buildMotionSolver()
            if self._data is None:
                self._data = {}
            self._appendMoverVelocityFields()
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
            self._writeSixDoFDataFiles()  # GG-484: the imported sixDoFMotion table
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

    def _buildSimpleMover(self, moverType):
        """inkJet / interpolator fvMeshMovers.

        inkJet_fvMeshMover.C:48-50 reads amplitude, frequency, refPlaneX;
        interpolator_fvMeshMover.C:54 reads `displacement` and
        dynamicMeshPointInterpolator.C:41-42 reads `field` and `interpolationScheme`.
        R2-fix6 AUD-002: each lives in its own library (libinkJet_fvMeshMover.so,
        libinterpolator_fvMeshMover.so) that nothing links, and fvMeshMoverNew.C:57-80 opens
        only mover.libs, so the type is unknown without a `libs` entry."""
        adv = self._dynamicMesh.advancedOptions

        def _num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return v

        if moverType == MoverType.INK_JET:
            mover = {'type': 'inkJet',
                     'libs': ['"libinkJet_fvMeshMover.so"'],
                     'amplitude': _num(adv.inkJetAmplitude),
                     'frequency': _num(adv.inkJetFrequency),
                     'refPlaneX': _num(adv.inkJetRefPlaneX)}
        else:
            mover = {'type': 'interpolator',
                     'libs': ['"libinterpolator_fvMeshMover.so"'],
                     'field': adv.interpolatorField,
                     'interpolationScheme': adv.interpolatorScheme,
                     'displacement': 'true' if adv.interpolatorDisplacement else 'false'}
        self._data = {'mover': mover}

    def _appendMoverVelocityFields(self):
        """fvMeshMover optional `velocityFields`, valid on every mover."""
        adv = self._dynamicMesh.advancedOptions
        fields = list(getattr(adv, 'moverVelocityFields', None) or [])
        mover = self._data.get('mover') if isinstance(self._data, dict) else None
        if fields and isinstance(mover, dict):
            mover['velocityFields'] = fields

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
                **({'axis': _unit_axis(comp.axis.toFloatList())} if comp.axis is not None else {}),  # Q-DMPHYS-16 blank: not written; FA-A39-3: piston.C:210, valve.C:144 use displacement()*axis
                'movingFrozenLayerThickness': _num(comp.movingFrozenLayerThickness),
                **({'travelInterval': _num(comp.travelInterval)} if str(comp.travelInterval or '').strip() else {}),  # DF-27: blank not written (v13 great, movingObject.C:313-316)
                **({'cosineScale': _num(comp.cosineScale)} if str(comp.cosineScale or '').strip() else {}),  # DF-26: blank not written (v13 0, movingObject.C:309-312)
            }
            # SMC-045: movingObject.C:278,286; written only when set (v13 great / 0).
            if str(getattr(comp, 'maxMotionDistance', '') or '').strip():
                d['maxMotionDistance'] = _num(comp.maxMotionDistance)
            if str(getattr(comp, 'staticFrozenLayerThickness', '0') or '0').strip() != '0':
                d['staticFrozenLayerThickness'] = _num(comp.staticFrozenLayerThickness)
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
            # AUD-122: valveList.C:40-54 keys each valve by its name; a duplicate or blank name would
            # keep only the last valve and leave the others' patches unmoved, so it is refused.
            names = [str(v.name).strip() for v in mve.valves]
            if not all(names) or len(set(names)) != len(names):
                raise ValueError('multiValveEngine valves need unique, non-empty names '
                                 f'(got {", ".join(repr(n) for n in names)}).')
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

        def _positive(v):
            try:
                return float(str(v).strip()) > 0
            except (TypeError, ValueError):
                return bool(str(v or '').strip())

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
            if _positive(topo.repeat) and _positive(getattr(topo, 'cycle', '')):
                # FA-A39-4: meshToMesh_fvMeshTopoChanger.C:131-135 stops on both.
                raise ValueError('Mesh-to-mesh topology change: Repeat and Cycle are both set, and '
                                 'OpenFOAM 13 stops with "Both repeat and cycle options specified". '
                                 'Clear one of them on Setup > Dynamic Mesh.')
            if str(getattr(topo, 'cycle', '')).strip():
                # Keep the authoring value lossless in asDict().  Directive
                # wrapping belongs at the serialization boundary above.
                topoDict['cycle'] = str(topo.cycle).strip()
            if str(getattr(topo, 'begin', '')).strip():
                topoDict['begin'] = _num(topo.begin)
            if getattr(topo, 'velocityFields', None):
                topoDict['velocityFields'] = list(topo.velocityFields)
            return topoDict

        if topo.changerType == TopoChangerType.REFINER:
            # Use structured RefinerTopoChanger when available
            from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
            if topo.refiner is not None and isinstance(topo.refiner, RefinerTopoChanger):
                return topo.refiner.asDict()

    def _appendFirstClassDynamicMeshBlocks(self):
        """Emit first-class topoChanger, distributor, and zonesGenerator blocks.

        First-class structured models take precedence over advanced raw dicts.
        """
        topo = self._dynamicMesh.topoChanger
        topoDict = self._topoChangerDict(topo)
        if topoDict:
            self._data['topoChanger'] = topoDict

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
                # FA-A64-1: a dropped raw box is a Generate error, not a log line
                from foamflow.openfoam.generation_report import GenerationReport
                GenerationReport.current().error(
                    f'Dynamic Mesh Raw Advanced Dictionary does not parse and was not written: {e}')

    def _writeZonesGenerator(self, zonesGenerator):
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator

        data = {}
        for z in zonesGenerator.zones:
            zd = z.asDict()
            data[z.name] = zd

        # constant/zonesGenerator is read during fvMesh construction;
        # system/createZonesDict is what the standalone createZones utility
        # reads (venturiTube). Same content, different consumer.
        if getattr(zonesGenerator, 'target', 'zonesGenerator') == 'createZonesDict':
            header = dict(self._header)
            header['object'] = 'createZonesDict'
            # FA-RW2-2: systemDict reads system/<region>/createZonesDict (createZones.C:155);
            # a multi-region case wrote constant/system/createZonesDict.
            header['location'] = f'"system/{self._rname}"' if self._rname else '"system"'
            path = FileSystem.systemPath(self._rname or '') / 'createZonesDict'
        else:
            header = dict(self._header)
            header['object'] = 'zonesGenerator'
            path = self.fullPath().parent / 'zonesGenerator'
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(str(FoamFileGenerator(data, header=header)))

    def _buildMovingCellZone(self):
        def _cell_zone_entry(motionDefinition):
            # v13 solidBodyMotionSolver reads cellZone through zoneGenerator
            # lookup and fatals "cellZone not specified" when absent; the GUI
            # documents an empty list as "entire domain", which v13 spells
            # `all` (sloshingTank2D/sloshingCylinder tutorials).
            if not motionDefinition.cellZones:
                return 'all'
            cellZoneNames = [CellZoneDB.getCellZoneName(czid) for czid in motionDefinition.cellZones]
            if any(CellZoneDB.isRegion(name) for name in cellZoneNames):
                return 'all'
            if len(cellZoneNames) == 1:
                # v13 zoneGenerators::lookup takes the zone WORD; the quoted
                # regex form '"(ball)"' is searched literally and fatals
                # "Cannot find cellZone (ball)" (ballValve mover).
                return cellZoneNames[0]
            # FA-A39-2: cellZone is a word or a zoneGenerator dict
            # (generatedCellZone.C:96-117); a quoted "(a|b)" is looked up by
            # exact name and not found. Several zones are a union of lookups
            # (union.H:36-70, zoneGeneratorList.C:132-159 empty keyword).
            return {'type': 'union', 'name': '_'.join(cellZoneNames), 'zoneType': 'cell',
                    **{name: '' for name in cellZoneNames}}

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

        self._data = {
            'mover': {
                'type': 'motionSolver',
                'libs': ['"libfvMotionSolvers.so"'],
                'motionSolver': 'motionSolverList',
                'solvers': solvers
            }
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
            # PyFoam's FoamFileGenerator prints 3/6/9-number lists with "%g"
            # (6 significant digits): the entered 10-digit mass properties lost
            # precision and the orientation stopped being orthonormal against
            # the 15-digit referenceOrientation (LWB-129, wingMotion2D). Hand
            # these over pre-formatted at full precision.
            for key in ('centreOfMass', 'momentOfInertia', 'orientation'):
                if isinstance(body.get(key), (list, tuple)):
                    body[key] = _fullPrecisionList(body[key])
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
        except Exception as exc:
            writer_fault('dynamic_mesh_dict._buildSixDoFMover', exc); log.debug('gravity unavailable for six-DoF mover', exc_info=True)
        # R2-fix6 AUD-015: sixDoFRigidBodyMotionSolver.C:92,110-112 reads `rho` (default "rho") and,
        # for "rhoInf", the value. Only a kinematic-pressure module has no rho field; its rhoInf is
        # the case density (as for rigidBodyMotion), not 1. incompressibleVoF (floatingObject) keeps rho.
        if _solverModule(getattr(self, '_rname', None)) in _KINEMATIC_PRESSURE_MODULES:  # MRMP: the region's module
            mover['rho'] = 'rhoInf'
            mover['rhoInf'] = _referenceDensity()

        if adv is not None and getattr(adv, 'rigidBodyReport', False):
            mover['report'] = 'on'   # sixDoFRigidBodyMotion.C:133: default false
        return mover

    def _buildMovingBoundary(self):
        movingBoundaries = [BoundaryDB.getBoundaryName(mb.boundary) for mb in self._dynamicMesh.movingBoundaries
                            if mb.pointMotionType in (PointMotionType.PRESCRIBED_MOTION, PointMotionType.RIGID_BODY_MOTION,
                                                      *PRESCRIBED_DISPLACEMENT_TYPES)]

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

        if _is_v13_backend() and motionSolver in FLAT_COEFFS_MOTION_SOLVERS:
            # SMC-041: these solvers read their own keys from the mover dict and
            # never read `diffusivity`.
            self._data = {
                'mover': {
                    'type': 'motionSolver',
                    'libs': ['"libfvMotionSolvers.so"'],
                    # FA-RB-007: multiSolidBodyMotionSolver.H:70 TypeName is the class name.
                    'motionSolver': ('multiSolidBodyMotionSolver' if motionSolver == 'multiSolidBody'
                                     else motionSolver),
                    **dict(getattr(adv, 'movingBoundarySolverCoeffs', None) or {}),
                }
            }
            return

        if _is_v13_backend() and motionSolver in _COMPONENT_MOTION_SOLVERS:
            directional = list(getattr(adv, 'movingBoundaryDirectionalDiffusivity', None) or [])
            directional = [_clean_number(v) for v in (directional or [1, 1, 1])]
            self._data = {
                'mover': {
                    'type': 'motionSolver',
                    'libs': ['"libfvMotionSolvers.so"'],
                    'motionSolver': motionSolver,
                    'component': (getattr(adv, 'movingBoundaryComponent', None) or 'x'),
                    'diffusivity': _componentDiffusivity(motionSolver, diffusivity, directional, movingBoundaries, adv),
                }
            }
            _addFrozenPointsZone(self._data['mover'], motionSolver, adv)
            return

        coeffsKey = motionSolver + 'Coeffs'

        self._data = {
            'mover': {
                'type': 'motionSolver',
                'libs': ['"libfvMotionSolvers.so"'],
                'motionSolver': motionSolver,
                coeffsKey: {
                    'diffusivity': _genericDiffusivity(diffusivity, adv, movingBoundaries)
                }
            }
        }
        _addFrozenPointsZone(self._data['mover'][coeffsKey], motionSolver, adv)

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
                'voc': float(rbd.solver.offCenteringVelocityCoefficient)
            }
        elif rbd.solver.solverType == RigidBodyDynamicsSolverType.SYMPLECTIC:
            solver = {
                'type': 'symplectic',
            }
        else:
            raise AssertionError

        bodyNames = _rigidBodyNames(rbd.bodies)

        bodies = {}
        restraints = {}  # must be initialised before the loop (empty bodies case)
        for body in rbd.bodies:
            bDict = {
                'type': 'rigidBody',
                'parent': 'root' if body.parent == UUID(int=0) else bodyNames.get(body.parent, uuidToNnstr(body.parent)),
                'mass': float(body.mass),
                'centreOfMass': body.centerOfMass.toFloatList(),
                'inertia': [float(i) for i in body.momentOfInertia],
                'transform': ([float(i) for i in body.orientation], body.localOrigin.toFloatList()),
                'patches': [BoundaryDB.getBoundaryName(bcid) for bcid in body.boundaries],
                'innerDistance': float(body.deformationOffset),
                'outerDistance': float(body.deformationDistance)
            }
            _applyBodyType(bDict, body)
            if body.mergeWith != UUID(int=0):
                # rigidBodyModel.C:186-192: `mergeWith` replaces `parent` and `joint`.
                del bDict['parent']
                bDict['mergeWith'] = bodyNames.get(body.mergeWith, uuidToNnstr(body.mergeWith))
            if self._remeshLocalWindow:
                # The zone builder names the body's protected points
                # (ZoneSet.PROTECTED_POINTZONE); they move rigidly with weight 1.
                bDict['pointZones'] = [ZoneSet.PROTECTED_POINTZONE.format(body=bodyNames[body.uuid])]
                if self._remeshMinBufferThickness is None:
                    self.remeshCapPending = True
                else:
                    # Retained cells must keep weight 0: the deformation may not
                    # reach past the thinnest buffer. T8-M2P: refused, never lowered in silence.
                    cap = float(self._remeshMinBufferThickness)
                    if bDict['outerDistance'] <= 0.0 or bDict['outerDistance'] > cap:
                        raise _remesh_outer_distance_refusal(body.name, bDict['outerDistance'], cap)
                    if bDict['innerDistance'] >= bDict['outerDistance']:
                        log.warning('Body %s: innerDistance %s is not below the capped outerDistance %s',
                                    body.name, bDict['innerDistance'], bDict['outerDistance'])

            # R2-fix6 AUD-018: rigidBodyMeshMotion.C:106-119 reads pointZones from each body's own dict
            # (bodyMesh); a coeffs-level list is never read, so the zones go into every body.
            if getattr(rbd, 'pointZones', None):
                bDict['pointZones'] = list(dict.fromkeys([*bDict.get('pointZones', []), *rbd.pointZones]))

            jDict = ([] if body.mergeWith != UUID(int=0)
                     else self._compactJointDict([self._jointDict(j) for j in body.joints]))
            if len(jDict) == 1:
                bDict['joint'] = jDict[0]
            elif len(jDict) > 1:
                bDict['joint'] = {
                    'type': 'composite',
                    'joints': jDict
                }

            bodies[bodyNames[body.uuid]] = bDict

            for r in body.restraints:
                if r.restraintType == RestraintType.SIMPLE_DAMPER:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'linearDamper',
                        'body': bodyNames[body.uuid],
                        'coeff': float(r.dampingConstant)
                    }
                elif r.restraintType == RestraintType.TRANSLATIONAL_SPRING:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'linearSpring',
                        'body': bodyNames[body.uuid],
                        'refAttachmentPt': r.attachmentPoint.toFloatList(),
                        'anchor': r.anchorPoint.toFloatList(),
                        'restLength': float(r.restLength),
                        'stiffness': float(r.springConstant),
                        'damping': float(r.dampingConstant)
                    }
                    if r.allowSlack:
                        # linearSpring.C:129 lookupOrDefault<Switch>("allowSlack", false)
                        restraints[uuidToNnstr(r.uuid)]['allowSlack'] = 'on'
                elif r.restraintType == RestraintType.ROTATIONAL_SPRING:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'linearAxialAngularSpring',
                        'body': bodyNames[body.uuid],
                        'axis': r.axis.toFloatList(),
                        'stiffness': float(r.springConstant),
                        'damping': float(r.dampingConstant)
                    }
                    if not r.useBoundaryOrientation:
                        # linearAxialAngularSpring.C:150 (MA-067); ticked = v13 default identity
                        restraints[uuidToNnstr(r.uuid)]['referenceOrientation'] = (
                            _fullPrecisionList([float(i) for i in r.orientation]))
                elif r.restraintType == RestraintType.SPHERICAL_ANGULAR_DAMPER:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'sphericalAngularDamper',
                        'body': bodyNames[body.uuid],
                        'coeff': float(r.dampingConstant)
                    }
                elif r.restraintType == RestraintType.EXTERNAL_FORCE:
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'externalForce',
                        'body': bodyNames[body.uuid],
                        'location': r.location.toFloatList(),
                        'force': (_function1Vector(r.forceFunction) if r.forceFunction is not None
                                  else r.force.toFloatList())
                    }
                elif r.restraintType == RestraintType.PROPELLER_DISK_FORCE:
                    # GAP-V04-23: propellerDiskForce.C:145 restraint::read -- `body` only
                    restraints[uuidToNnstr(r.uuid)] = {
                        'type': 'propellerDiskForce',
                        'body': bodyNames[body.uuid],
                    }
                else:
                    # Fail loud rather than silently dropping a restraint the
                    # writer doesn't recognise (enum/GUI/writer must stay in sync).
                    raise ValueError(
                        f"Unsupported rigid-body restraint type: {r.restraintType}")

        # FA-A39-7: rigidBodyMeshMotion.C:196-210 stops on a merged body that
        # carries patches; its patches move with the body it is merged into.
        byUuid = {b.uuid: b for b in rbd.bodies}
        for body in rbd.bodies:
            if body.mergeWith == UUID(int=0):
                continue
            master, seen = body, set()
            while master.mergeWith != UUID(int=0) and master.mergeWith in byUuid and master.uuid not in seen:
                seen.add(master.uuid)
                master = byUuid[master.mergeWith]
            mDict, bDict = bodies.get(bodyNames.get(master.uuid)), bodies[bodyNames[body.uuid]]
            for key in ('patches', 'pointZones'):
                moved = bDict.pop(key, None)
                if moved and mDict is not None and mDict is not bDict:
                    mDict[key] = list(dict.fromkeys([*mDict.get(key, []), *moved]))
            bDict.pop('innerDistance', None)
            bDict.pop('outerDistance', None)

        self._data = {
            'mover': {'type': 'motionSolver', 'libs': ['"libfvMotionSolvers.so"', '"librigidBodyMeshMotion.so"']},
        }
        # rigidBodyModel.C reads restraints from the dict holding bodies; v13 fvMeshMoverNew.C
        # hands motionSolver::New the mover sub-dict alone, so everything lives inside mover.
        coeffs = {'solver': solver,
                  'accelerationRelaxation': float(rbd.accelerationRelaxationFactor),
                  'accelerationDamping': float(rbd.accelerationDampingFactor),
                  'bodies': bodies, 'restraints': restraints}
        # rigidBodyMeshMotion.C:173-181,347-348: `rho` (default "rho") goes to a forces
        # object; a kinematic-pressure solver has no rho field, so name rhoInf (MA-049).
        from foamflow.openfoam.function_objects.case_density import forcesRhoEntries
        coeffs.update(forcesRhoEntries())
        adv = getattr(self._dynamicMesh, 'advancedOptions', None)
        if adv is not None and getattr(adv, 'rigidBodyReport', False):
            coeffs['report'] = 'on'
        # rigidBodyMeshMotion.C:183-190: optional Function1<scalar> ramp (default OneConstant)
        if getattr(rbd, 'ramp', None) is not None:
            coeffs['ramp'] = _function1Scalar(rbd.ramp)
        solverKeys = {'motionSolver': 'rigidBodyMotion', 'rigidBodyMotionCoeffs': coeffs}
        self._data['mover'].update(solverKeys)
        if getattr(rbd, 'meshSolver', ''):
            _useRigidBodyMeshSolver(self._data['mover'], rbd)
        if any(r.get('type') == 'propellerDiskForce' for r in restraints.values()):
            # the restraint is selected while the mover is built, before fvModels load their libs
            # (rigidBodyPropellerDisk/Make/files: both live in librigidBodyPropellerDisk)
            self._data['mover']['libs'].append('"librigidBodyPropellerDisk.so"')

    def _jointDict(self, joint: Joint) -> dict:
        if joint.jointType == JointType.FLOATING:
            return {'type': 'floating'}  # floatingJoint.C:63-66 (composite Pxyz + Rzyx), no keys read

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

        elif joint.jointType == JointType.ROTATING:
            from foamflow.services.dynamic_mesh.remesh import motion_input
            return {'type': 'rotating',
                    'omega': motion_input.function1_value(motion_input.vector_spec(joint.motion, joint.axis.toFloatList()))}

        elif joint.jointType == JointType.RIGID:
            return {'type': 'rigid'}  # GAP-V04-22: rigid.C:62-66, no keys

        elif joint.jointType in (JointType.FUNCTION, JointType.FUNCTION_DOT):
            # GAP-V04-19/20: function.C:56-57 / functionDot.C:56-57 read `function` (Function1<scalar>)
            # and `delta` (lookupOrDefault rootSmall)
            from foamflow.base.base import BatchableNumber, Function1Scalar
            jd = {'type': joint.jointType.value,
                  'function': _function1Scalar(joint.function if joint.function is not None
                                               else Function1Scalar(constant=BatchableNumber('0')))}
            if joint.delta:
                jd['delta'] = float(joint.delta)
            return jd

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
                elif all(t in ('Rx', 'Ry', 'Rz') for t in types) and len(set(types)) == 3 and ''.join(t[1] for t in types) in ('xyz', 'yxz', 'zyx'):
                    # FA-A39-8: only Rxyz, Ryxz and Rzyx are joint types
                    # (rigidBodyDynamics/joints); other orders stay single joints.
                    axes = ''.join(t[1] for t in types)
                    result.append({'type': f'R{axes}'})
                    i += 3
                    continue
            result.append(joints[i])
            i += 1
        return result

    def _writeSixDoFDataFiles(self):
        """GG-484: copy each sixDoFMotion's imported table into constant/
        under the name its `file` entry ("$FOAM_CASE/constant/<name>")
        references (six_dof_data_file.py)."""
        from foamflow.openfoam.constant.six_dof_data_file import writeSixDoFDataFiles
        mesh = self._dynamicMesh.motionForRegion(self._rname) if self._rname else self._dynamicMesh
        functions = [f for md in getattr(mesh, 'motionDefinitions', []) for f in md.motionFunctions]
        functions += [f for mb in getattr(mesh, 'movingBoundaries', []) for f in mb.motionFunctions]
        if functions:
            writeSixDoFDataFiles(functions, FileSystem.caseRoot() / 'constant')


def _applyBodyType(bDict, body):
    """rigidBody::New (bodies/rigidBody/rigidBody.C:77) selects the class by `type`; each reads
    only its own keys: cuboidI.H:70-73 mass, centreOfMass, L; sphereI.H:60-63 mass, centreOfMass,
    radius; masslessBodyI.H none. The default rigidBody keeps its dictionary untouched."""
    if body.bodyType == BodyType.CUBOID:
        del bDict['inertia']
        bDict['type'] = 'cuboid'
        bDict['L'] = body.cuboidSize.toFloatList()
    elif body.bodyType == BodyType.SPHERE:
        del bDict['inertia']
        bDict['type'] = 'sphere'
        bDict['radius'] = float(body.sphereRadius)
    elif body.bodyType == BodyType.MASSLESS_BODY:
        for key in ('mass', 'centreOfMass', 'inertia'):
            del bDict[key]
        bDict['type'] = 'masslessBody'


def _useRigidBodyMeshSolver(target, rbd):
    """GAP-V04-17: rigidBodyMotionSolver (rigidBodyMeshMotionSolver.H:69). The same rigid-body keys as
    rigidBodyMotion, read from <type>Coeffs (motionSolver.C:107); each body reads only `patches`
    (rigidBodyMeshMotionSolver.C:64), so the interpolation distances go; the mesh follows the
    displacement motion solver of the `meshSolver` sub-dictionary (:113-124), which reads `diffusivity`
    (displacementLaplacianFvMotionSolver.C:81, displacementSBRStressFvMotionSolver.C:82)."""
    coeffs = target.pop('rigidBodyMotionCoeffs')
    for body in coeffs['bodies'].values():
        body.pop('innerDistance', None)
        body.pop('outerDistance', None)
    patches = list(dict.fromkeys(p for body in coeffs['bodies'].values() for p in body.get('patches', [])))
    diffusivity = rbd.meshSolverDiffusivity or 'inverseDistance'
    coeffs['meshSolver'] = {
        'motionSolver': rbd.meshSolver,
        # uniform and inverseVolume read nothing more; the distance family reads the patch list
        'diffusivity': diffusivity if diffusivity in ('uniform', 'inverseVolume') else (diffusivity, patches),
    }
    target['motionSolver'] = 'rigidBodyMotionSolver'
    target['rigidBodyMotionSolverCoeffs'] = coeffs


def _function1Scalar(f):
    from foamflow.base.constants import Function1Type
    if f.type == Function1Type.TABLE:
        return 'table', [[r.t, r.v] for r in f.table]
    return 'constant', f.constant.text


def _function1Vector(f):
    from foamflow.base.constants import Function1Type
    if f.type == Function1Type.TABLE:
        return 'table', [[r.t, [r.x, r.y, r.z]] for r in f.table]
    return 'constant', f.constant.toFloatList()


# Single-component motion solvers (v13 componentDisplacementMotionSolver /
# componentVelocityMotionSolver): `component` and `diffusivity` are read from
# the mover dictionary itself (or its <type>Coeffs sub-dictionary), so they are
# written flat beside `motionSolver`, as in the movingCone tutorials.
_COMPONENT_MOTION_SOLVERS = ('velocityComponentLaplacian', 'displacementComponentLaplacian')


_FOAM_WORD = re.compile(r'^[A-Za-z_][A-Za-z0-9_.:-]*$')


def _fullPrecisionList(values) -> str:
    return '(' + ' '.join('%.15g' % float(v) for v in values) + ')'


def _rigidBodyNames(bodies) -> dict:
    """Body uuid -> dictionary key. The user's body name is the key v13
    rigidBodyModel reports and restraints refer to (floatingObject tutorial);
    fall back to the uuid word only when the name is blank, not a valid
    OpenFOAM word, or already taken."""
    names, used = {}, set()
    for body in bodies:
        name = (body.name or '').strip()
        if not name or not _FOAM_WORD.match(name) or name in used or name == 'root':
            name = uuidToNnstr(body.uuid)
        used.add(name)
        names[body.uuid] = name
    return names


def _addFrozenPointsZone(target, motionSolver, adv):
    """`frozenPointsZone`, read from the dict that holds `diffusivity` by
    displacementLaplacianFvMotionSolver.C:83-91 and displacementComponentLaplacianFvMotionSolver.C:79-84."""
    zone = getattr(adv, 'movingBoundaryFrozenPointsZone', '') if adv else ''
    if zone and motionSolver in ('displacementLaplacian', 'displacementComponentLaplacian'):
        target['frozenPointsZone'] = zone


# Solver modules whose `p` is kinematic (same set control_dict.py names for forces).
_KINEMATIC_PRESSURE_MODULES = ('incompressibleFluid', 'incompressibleDenseParticleFluid')


def _solverModule(rname=None):
    try:
        from foamflow.openfoam.solver import findSolver
        return findSolver(rname).solver_module
    except Exception as exc:
        writer_fault('dynamic_mesh_dict._solverModule', exc); return None


def _referenceDensity():
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.reference_values_db import ReferenceValuesDB
        return float(CoreDBReader().getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/density'))
    except Exception as exc:
        # AUD-042: the fallback density is a real choice, so say so.
        writer_fault('dynamic_mesh_dict._referenceDensity', exc); log.warning('Reference density unreadable; rhoInf falls back to 1.0', exc_info=True)
        return 1.0


def createZonesArgs(rname: str = ''):
    """FA-RW2-2: the createZones command line the initialiser runs, or None.

    With "Zone Definitions In" = system/createZonesDict the zones are made by
    the createZones utility (createZones.C:140-161), not during fvMesh
    construction, so it runs before the fields are set."""
    root = DynamicMeshService().getDynamicMesh()
    mesh = root.motionForRegion(rname) if rname else root
    zones = getattr(mesh, 'zonesGenerator', None)
    if (zones is None or not zones.enabled or not zones.zones
            or getattr(zones, 'target', 'zonesGenerator') != 'createZonesDict'):
        return None
    return ['createZones', '-region', rname] if rname else ['createZones']


def _componentDiffusivity(motionSolver, diffusivity, directional, movingBoundaries, adv=None):
    """The `diffusivity` entry of a component motion solver.

    Both component solvers follow the page's diffusivity choice (FA-A78-16:
    velocityComponentLaplacianFvMotionSolver.C:73-76 reads it through
    motionDiffusivity::New, as displacementComponentLaplacian does):
    motionDiffusivity::New reads a type word then that type's own
    arguments -- directional a vector, the inverse-distance family a patch
    list, uniform nothing."""
    if diffusivity == 'directional':
        return ('directional', directional)
    if diffusivity == 'uniform':
        return 'uniform'
    if diffusivity in _EXTRA_DIFFUSIVITIES:
        return _extraDiffusivity(diffusivity, adv, movingBoundaries)
    return (diffusivity, movingBoundaries)


def _genericDiffusivity(diffusivity, adv, movingBoundaries):
    """The `diffusivity` entry of a non-component motion solver
    (<type>Coeffs { diffusivity ... }).

    v13 motionDiffusivity::New reads a type word, then hands the rest of the
    stream to that type's constructor. directionalDiffusivity reads one vector
    (`diffusivityVector_(mdData)`, as in the movingCone tutorials'
    `directional (1 200 0)`), so the patch list the inverse-distance family
    takes cannot follow it: v13 would try to read a patch name as a vector.
    The vector is the page's Directional Diffusivity Coefficients."""
    if diffusivity == 'directional':
        directional = list(getattr(adv, 'movingBoundaryDirectionalDiffusivity', None) or [])
        return ('directional', [_clean_number(v) for v in (directional or [1, 1, 1])])
    if diffusivity in _EXTRA_DIFFUSIVITIES:
        return _extraDiffusivity(diffusivity, adv, movingBoundaries)
    return (diffusivity, movingBoundaries)


# v13 src/fvMotionSolver/motionDiffusivity: types whose arguments differ from the
# plain `<type> <patch list>` form (SMC-034..040).
_EXTRA_DIFFUSIVITIES = ('inverseVolume', 'file', 'motionDirectional', 'quadratic', 'exponential')


def _extraDiffusivity(name, adv, movingBoundaries):
    """The token tuple for a motionDiffusivity type with its own arguments.

    inverseVolume reads nothing (inverseVolumeDiffusivity.C:50-54); file reads one
    word, the file name under constant/ (fileDiffusivity.C:57); motionDirectional
    reads one vector (motionDirectionalDiffusivity.C:55); quadratic is
    `quadratic <base...>` (quadraticDiffusivity.C:54) and exponential is
    `exponential <alpha> <base...>` (exponentialDiffusivity.C:54-55), the base being
    any motionDiffusivity read from the same stream."""
    if name == 'inverseVolume':
        return 'inverseVolume'
    if name == 'file':
        return ('file', getattr(adv, 'movingBoundaryDiffusivityFile', None) or 'motionDiffusivity')
    if name == 'motionDirectional':
        directional = list(getattr(adv, 'movingBoundaryDirectionalDiffusivity', None) or [])
        return ('motionDirectional', [_clean_number(v) for v in (directional or [1, 1, 1])])
    base = getattr(adv, 'movingBoundaryDiffusivityBase', None) or 'inverseDistance'
    if base in ('quadratic', 'exponential'):
        base = 'inverseDistance'  # no stacking from the page
    if base == 'uniform':
        baseTokens = ('uniform',)
    elif base == 'directional':
        directional = list(getattr(adv, 'movingBoundaryDirectionalDiffusivity', None) or [])
        baseTokens = ('directional', [_clean_number(v) for v in (directional or [1, 1, 1])])
    elif base in _EXTRA_DIFFUSIVITIES:
        inner = _extraDiffusivity(base, adv, movingBoundaries)
        baseTokens = inner if isinstance(inner, tuple) else (inner,)
    else:
        baseTokens = (base, movingBoundaries)
    if name == 'exponential':
        alpha = getattr(adv, 'movingBoundaryDiffusivityAlpha', None) or '1'
        return ('exponential', _clean_number(alpha)) + baseTokens
    return ('quadratic',) + baseTokens


def _unit_axis(axis):
    """FA-A39-3: movingObject.C:273 reads the axis without normalising it, so a
    non-unit axis scales the stroke and the valve lift by |axis|."""
    norm = math.sqrt(sum(float(c) ** 2 for c in axis))
    return [float(c) / norm for c in axis] if norm > 0 else list(axis)


# ------------------------------------------------ T8-M2P (module tail): the remesh outerDistance limit refuses
# With local remeshing (the owner's own feature, not v13) the morph band may not reach past the thinnest buffer
# or to the nearest fixed boundary (case_zones.outer_distance_cap: buffer thickness less one cell, never below
# half of it, and short of the fixed-patch distance; planning/remesh_p0/FINDINGS.md A). The writer used to lower a
# larger outerDistance to that limit in silence (area5 rbd_remesh, body_hole: 0.015 written as
# 0.005000000000000001). OpenFOAM 13 rigidBodyMeshMotion has no upper bound of its own (rigidBodyMeshMotion.C:
# 120-121 reads innerDistance and outerDistance with no default and no limit), so the value the user gave is
# written as given or refused with the reason; the limit is mesh-derived, so it is known only once Generate has
# built the zones.
RULE_REMESH_OUTER_DISTANCE_ID = 'dynamic_mesh.remesh_outer_distance'


def _remesh_outer_distance_refusal(body: str, outer: float, cap: float):
    from foamflow.services.setup_api.rules import SetupRuleRefusal, _refusal
    what = (f'the outer deformation distance {outer:.6g} m is not positive' if outer <= 0.0
            else f'the outer deformation distance {outer:.6g} m is larger than {cap:.6g} m')
    message = (
        f'{what}, the limit moving-body local remeshing sets on this mesh: points farther than outerDistance '
        f'from the body do not move, so the morph band must stay inside the thinnest buffer (its thickness less '
        f'one cell) and short of the nearest fixed boundary, or retained cells deform and fixed-boundary cells '
        f'invert. OpenFOAM 13 rigidBodyMeshMotion itself has no upper bound; this is the limit of FoamFlow '
        f'remeshing, which writes the value as given or refuses it. Accepted with an outer deformation distance '
        f'of at most {cap:.6g} m (Dynamic Mesh page, rigid body), or with a thicker buffer (Minimum buffer cells '
        f'on the remesh panel) when the buffer, not a fixed boundary, sets the limit.')
    return SetupRuleRefusal([_refusal(RULE_REMESH_OUTER_DISTANCE_ID, 'out_of_range', f'Rigid body "{body}"',
                                      message)])


# ---- R11.19 D-6DOF (r1119-c, 2026-12-17; module tail, FF-H712, so no cited line moves) ----------------------
# test_148_sloshingTank3D6DoF: a sixDoFMotion whose `file` names $FOAM_CASE/constant/6DoF.dat was written
# although the table was never imported and was not in the case; every rank stopped "Cannot open file"
# (TableFileReader.C:107). The dialog and the API (motion_rules.six_dof_table_problem) check it; a model
# reaching Generate by another route (a replayed project) was not checked. Generate now refuses it with the
# reason and what to do, before dynamicMeshDict is written.
def _motionFunctionsOfRegion(self):
    mesh = self._dynamicMesh.motionForRegion(self._rname) if self._rname else self._dynamicMesh
    functions = [f for md in getattr(mesh, 'motionDefinitions', []) for f in md.motionFunctions]
    functions += [f for mb in getattr(mesh, 'movingBoundaries', []) for f in mb.motionFunctions]
    return functions


def _refuseMissingSixDoFTables(self):
    from foamflow.openfoam.constant.six_dof_data_file import missingTableProblems, missingTablesMessage
    functions = _motionFunctionsOfRegion(self)
    if not functions:
        return
    problems = missingTableProblems(functions, FileSystem.caseRoot() / 'constant')
    if problems:
        raise ValueError(missingTablesMessage(problems))


_writeWithoutSixDoFTableCheck = DynamicMeshDict._write


def _writeRefusingMissingSixDoFTables(self, processorNo=None):
    if self._data:
        _refuseMissingSixDoFTables(self)
    return _writeWithoutSixDoFTableCheck(self, processorNo)


DynamicMeshDict._refuseMissingSixDoFTables = _refuseMissingSixDoFTables
DynamicMeshDict._write = _writeRefusingMissingSixDoFTables

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Derived surfaces (P4 package surf): surfaces built from the mesh by an
operation, or from other saved surfaces.

One scaffold class, stored like every other kind (a ``derivedScaffold`` element
in ``/scaffolds/derivedScaffolds`` of the case file, schema-validated), holds

* ``operation`` -- what builds it (see OPERATIONS),
* ``sources``   -- the uuids of the surfaces it is built from (space-separated),
* ``params``    -- the operation's inputs as a JSON object.

``getDataSet`` sends the operations on the volume to ``volume_ops`` (request
``scaffold.derived``, R11.14 A2.4 P2) and builds the surface-only ones from the
source surfaces' own data sets with ``foamflow.base.render.surface_ops``,
so a graphic, the editor preview, a report and the export all see the same
surface.  A derived surface is a reference of each of its sources (a registered
reference slot), so a source cannot be deleted from under it.
"""
from __future__ import annotations

import contextvars
import json
import math
from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData

from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.base.scaffold.surface_kinds import ensureContainer, findNamedDataSet
from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap

CONTAINER = 'derivedScaffolds'
TAG = 'derivedScaffold'

# operation -> (label, name prefix, gap-matrix id)
OPERATIONS = {
    'slices': ('Parallel planes', 'slices', 'SURF-03'),
    'implicit': ('Cylinder / cone', 'cylinder', 'SURF-11'),
    'surfaceThreshold': ('Threshold of a surface', 'threshold', 'SURF-14'),
    'surfaceSlice': ('Slice of a surface', 'slice-lines', 'SURF-24'),
    'merge': ('Merged surfaces', 'merged', 'SURF-17'),
    'wallOffset': ('Offset from walls', 'wall-offset', 'SURF-21'),
    'wallLayer': ('Wall-adjacent cells', 'wall-layer', 'SURF-25'),
    'streamline': ('Streamlines', 'streamline', 'SURF-22'),
    'resample': ('Voxel resample', 'resample', 'SURF-23'),
}

# Default inputs per operation (the editor fills its rows from these).
DEFAULTS = {
    'slices': {'origin': [0, 0, 0], 'normal': [1, 0, 0], 'count': 5, 'mode': 'auto',
               'start': 0, 'end': 1, 'spacing': 0.1},
    'implicit': {'shape': 'cylinder', 'centre': [0, 0, 0], 'axis': [0, 0, 1],
                 'radius': 0.1, 'angle': 30},
    'surfaceThreshold': {'field': None, 'component': 1, 'lo': 0, 'hi': 1},
    'surfaceSlice': {'origin': [0, 0, 0], 'normal': [1, 0, 0], 'count': 1, 'spacing': 0.1},
    'merge': {},
    'wallOffset': {'patches': [], 'distance': 0.01},
    'wallLayer': {'patches': [], 'layers': 1},
    'streamline': {'field': None, 'direction': 'both', 'maxLength': 0, 'maxSeeds': 200},
    'resample': {'dims': [20, 20, 20], 'bounded': False, 'bmin': [0, 0, 0], 'bmax': [1, 1, 1]},
}

# How many source surfaces an operation takes: (minimum, maximum or None).
SOURCE_COUNT = {'surfaceThreshold': (1, 1), 'surfaceSlice': (1, 1), 'merge': (2, None),
                'streamline': (1, 1)}

_BUILDING = contextvars.ContextVar('derived_scaffold_building', default=())


def isDerivedKind(kind) -> bool:
    return kind in OPERATIONS


def _finite(value, label) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{label} must be a finite number.') from None
    if not math.isfinite(number):
        raise ValueError(f'{label} must be a finite number.')
    return number


def _vec(value, label):
    try:
        out = [float(c) for c in value]
    except (TypeError, ValueError):
        raise ValueError(f'{label} must be three finite numbers x, y, z.') from None
    if len(out) != 3 or not all(math.isfinite(c) for c in out):
        raise ValueError(f'{label} must be three finite numbers x, y, z.')
    return out


@dataclass
class DerivedScaffold(Scaffold):
    operation: str = 'slices'
    sources: str = ''
    params: str = '{}'

    # ------------------------------------------------------------ accessors
    def sourceUuids(self) -> list[str]:
        return [s for s in str(self.sources or '').split() if s]

    def paramDict(self) -> dict:
        try:
            value = json.loads(self.params or '{}')
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    def param(self, key):
        params = self.paramDict()
        if key in params:
            return params[key]
        return DEFAULTS.get(self.operation, {}).get(key)

    def label(self) -> str:
        return OPERATIONS.get(self.operation, (self.operation,))[0]

    # ---------------------------------------------------------- persistence
    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}
        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}/{TAG}'):
            s = DerivedScaffold.fromElement(e)
            scaffolds[s.uuid] = s
        return scaffolds

    @classmethod
    def fromElement(cls, e):
        def t(path):
            node = e.find(path, namespaces=nsmap)
            return (node.text or '') if node is not None else ''
        return DerivedScaffold(uuid=UUID(t('uuid')), name=t('name'), operation=t('operation'),
                               sources=t('sources'), params=t('params') or '{}')

    def toElement(self):
        return E('derivedScaffold',  # literal root: the address deriver reads it (== TAG)
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('operation', self.operation),
                 E('sources', self.sources),
                 E('params', self.params))

    def xpath(self):
        return f'/{TAG}[uuid="{str(self.uuid)}"]'

    def addElement(self):
        ensureContainer(Scaffold.SCAFFOLDS_PATH, CONTAINER)
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + f'/{CONTAINER}' + self.xpath())

    # ----------------------------------------------------------- validation
    def errors(self) -> list[str]:
        """Why the stored inputs cannot build the surface (empty = fine)."""
        op, p = self.operation, self.param
        if op not in OPERATIONS:
            return [f'Unknown derived surface operation {op!r}.']
        if not _isJson(self.params) or not isinstance(json.loads(self.params or '{}'), dict):
            return ['The surface inputs are not readable.']
        errors = []
        lo, hi = SOURCE_COUNT.get(op, (0, 0))
        n = len(self.sourceUuids())
        if n < lo:
            errors.append('Choose the parent surface.' if lo == 1
                          else f'Choose at least {lo} surfaces.')
        if hi is not None and n > hi:
            errors.append(f'Choose at most {hi} surface.' if hi == 1 else f'Choose at most {hi} surfaces.')
        if str(self.uuid) in self.sourceUuids():
            errors.append('A surface cannot be built from itself.')
        try:
            if op in ('slices', 'surfaceSlice'):
                _vec(p('origin'), 'Origin')
                normal = _vec(p('normal'), 'Normal')
                if all(abs(c) < 1e-30 for c in normal):
                    errors.append('Normal must not be the zero vector.')
                count = int(p('count'))
                if count < 1:
                    errors.append('Number of planes must be at least 1.')
                if op == 'slices' and p('mode') == 'range':
                    _finite(p('start'), 'From')
                    _finite(p('end'), 'To')
                elif op == 'surfaceSlice' or p('mode') == 'spacing':
                    spacing = _finite(p('spacing'), 'Spacing')
                    if count > 1 and spacing == 0:
                        errors.append('Spacing must not be zero for more than one plane.')
                    if op == 'slices':
                        _finite(p('start'), 'From')
            elif op == 'implicit':
                _vec(p('centre'), 'Centre')
                axis = _vec(p('axis'), 'Axis')
                if all(abs(c) < 1e-30 for c in axis):
                    errors.append('Axis must not be the zero vector.')
                if p('shape') == 'cylinder':
                    if _finite(p('radius'), 'Radius') <= 0:
                        errors.append('Radius should be greater than zero.')
                elif p('shape') == 'cone':
                    angle = _finite(p('angle'), 'Half-angle')
                    if not 0 < angle < 90:
                        errors.append('Half-angle must be between 0 and 90 degrees.')
                else:
                    errors.append('Choose a cylinder or a cone.')
            elif op == 'surfaceThreshold':
                if not p('field'):
                    errors.append('Choose the field.')
                if _finite(p('lo'), 'From') > _finite(p('hi'), 'To'):
                    errors.append('From must not be greater than To.')
            elif op in ('wallOffset', 'wallLayer'):
                if not p('patches'):
                    errors.append('Tick at least one patch.')
                if op == 'wallOffset' and _finite(p('distance'), 'Distance') <= 0:
                    errors.append('Distance should be greater than zero.')
                if op == 'wallLayer' and int(p('layers')) < 1:
                    errors.append('Layers must be at least 1.')
            elif op == 'streamline':
                if p('direction') not in ('forward', 'backward', 'both'):
                    errors.append('Choose the direction.')
                if _finite(p('maxLength'), 'Maximum length') < 0:
                    errors.append('Maximum length should not be negative.')
                if int(p('maxSeeds')) < 1:
                    errors.append('Seeds must be at least 1.')
            elif op == 'resample':
                dims = [int(d) for d in p('dims')]
                if len(dims) != 3 or any(d < 2 for d in dims):
                    errors.append('Each grid dimension must be at least 2.')
                elif dims[0] * dims[1] * dims[2] > 50_000_000:
                    errors.append('The grid is too large (more than 50 million points).')
                if p('bounded'):
                    bmin, bmax = _vec(p('bmin'), 'Box min'), _vec(p('bmax'), 'Box max')
                    if any(bmin[i] >= bmax[i] for i in range(3)):
                        errors.append('Box min must be below Box max on every axis.')
        except (TypeError, ValueError) as exc:
            errors.append(str(exc))
        return errors

    # ------------------------------------------------------------- building
    async def _sourceDataSets(self, mBlock):
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        building = _BUILDING.get()
        if str(self.uuid) in building:
            raise ValueError(f'{self.name} is built from itself.')
        token = _BUILDING.set(building + (str(self.uuid),))
        try:
            out = []
            for uid in self.sourceUuids():
                source = ScaffoldsDB().findScaffold(uid)
                if source is None:
                    raise ValueError(f'A surface {self.name} is built from no longer exists.')
                out.append(await source.getDataSet(mBlock))
            return out
        finally:
            _BUILDING.reset(token)

    def _fieldName(self):
        field = self.param('field')
        if not field:
            return None
        from foamflow.base.constants import FieldCategory
        from foamflow.base.field import getFieldInstance
        from foamflow.openfoam.solver_field import getSolverFieldName
        try:
            instance = getFieldInstance(FieldCategory(field['category']), field['codeName'])
        except Exception:
            return field.get('codeName')
        return getSolverFieldName(instance)

    def _component(self):
        from foamflow.base.constants import VectorComponent
        try:
            comp = VectorComponent(int(self.param('component')))
        except (TypeError, ValueError):
            return None
        return {VectorComponent.X: 0, VectorComponent.Y: 1, VectorComponent.Z: 2}.get(comp)

    def _walls(self, mBlock):
        walls = []
        for name in self.param('patches') or ():
            data = findNamedDataSet(mBlock, str(name))
            if data is not None:
                walls.append(data)
        return walls

    def requestParams(self, export: bool = False, seeds=None) -> dict:
        """The plain inputs of ``scaffold.derived`` (R11.14 A2.4 P2): the
        operation's resolved inputs, the vector field (streamlines), the seed
        points (an (n, 3) array of the parent surface's points) and ``export``."""
        op = self.operation
        keys = _VOLUME_KEYS.get(op, ())
        params = {'operation': op, 'params': {k: self.param(k) for k in keys}, 'export': bool(export)}
        if op == 'streamline':
            params['field'] = self._fieldName() or 'U'
            params['seeds'] = seeds
        return params

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        from foamflow.base.render import surface_ops as ops
        from foamflow_core.vtk_threads import vtk_run_in_thread
        from foamflow.volume_ops import scaffold_ops

        errors = self.errors()
        if errors:
            raise ValueError(errors[0])
        op, p = self.operation, self.param
        sources = await self._sourceDataSets(mBlock) if op in SOURCE_COUNT else []
        if op in scaffold_ops.VOLUME_OPERATIONS:
            # R11.14 A2.4 P2: the operations that cut or sample the volume run
            # where it is (volume_ops request scaffold.derived).
            seeds = _pointsOf(sources[0]) if op == 'streamline' else None
            return await scaffold_ops.dataSet('scaffold.derived', self.requestParams(seeds=seeds), mBlock)

        # surface-only operations work on the parent surfaces in the window
        def build():
            if op == 'surfaceThreshold':
                return ops.thresholdSurface(sources[0], self._fieldName(), self._component(),
                                            float(p('lo')), float(p('hi')))
            if op == 'surfaceSlice':
                offsets = ops.parallelOffsets(int(p('count')), 'spacing', 0.0, 0.0,
                                              float(p('spacing')))
                return ops.cutParallel(sources[0], p('origin'), p('normal'), offsets)
            return ops.mergeSurfaces(sources)

        return await vtk_run_in_thread(build)

    async def getExportDataSet(self, mBlock):
        """What "Export" writes: the full structured grid for a voxel resample
        (vtkImageData, .vti), the surface itself for every other operation."""
        if self.operation != 'resample':
            return await self.getDataSet(mBlock)
        errors = self.errors()
        if errors:
            raise ValueError(errors[0])
        from foamflow.volume_ops import scaffold_ops
        return await scaffold_ops.dataSet('scaffold.derived', self.requestParams(export=True), mBlock)


# R11.14 A2.4 P2: the inputs each volume operation reads (``scaffold.derived``)
_VOLUME_KEYS = {
    'slices': ('origin', 'normal', 'count', 'mode', 'start', 'end', 'spacing'),
    'implicit': ('shape', 'centre', 'axis', 'radius', 'angle'),
    'wallOffset': ('patches', 'distance'),
    'wallLayer': ('patches', 'layers'),
    'streamline': ('direction', 'maxLength', 'maxSeeds'),
    'resample': ('bounded', 'bmin', 'bmax', 'dims'),
}


def _pointsOf(dataSet):
    """The points of a parent surface as an (n, 3) float array (streamline seeds)."""
    import numpy as np
    if dataSet is None or dataSet.GetNumberOfPoints() == 0 or dataSet.GetPoints() is None:
        return np.zeros((0, 3))
    from vtkmodules.util.numpy_support import vtk_to_numpy
    return np.array(vtk_to_numpy(dataSet.GetPoints().GetData()), dtype=np.float64)


def _isJson(text) -> bool:
    try:
        json.loads(text or '{}')
    except ValueError:
        return False
    return True


def newDerivedScaffold(operation: str, name: str = None, uuid=None) -> DerivedScaffold:
    """A fresh derived surface of ``operation`` with its default inputs."""
    from uuid import uuid4
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    if operation not in OPERATIONS:
        raise ValueError(f'unknown derived surface operation {operation!r}')
    if name is None:
        name = ScaffoldsDB()._getNewScaffoldName(OPERATIONS[operation][1])
    return DerivedScaffold(uuid=uuid or uuid4(), name=name, operation=operation,
                           params=json.dumps(DEFAULTS[operation]))


# ------------------------------------------------- reference slot (sources)
def _derivedReferences(uuid):
    from foamflow.base.scaffold.scaffold_references import SlotReference
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    key = str(uuid)
    out = []
    for s in list(ScaffoldsDB().getScaffolds().values()):
        if isinstance(s, DerivedScaffold) and key in s.sourceUuids() and str(s.uuid) != key:
            out.append(SlotReference('surface', s.uuid, s.name, 'derivedScaffold.sources'))
    return out


def registerReferenceSlot():
    from foamflow.base.scaffold.scaffold_references import register_reference_slot
    register_reference_slot('surface', _derivedReferences, replace=True)


registerReferenceSlot()
import foamflow.base.selection.derived_op  # noqa: E402,F401  (registers cellSelection; must stay last)


# RG-143: streamlines follow a vector field.  A scalar was accepted and drew nothing.
_errorsAnyField = DerivedScaffold.errors


def _errorsVectorField(self) -> list[str]:
    errors = _errorsAnyField(self)
    if self.operation == 'streamline' and self.param('field'):
        from foamflow.base.constants import FieldCategory, FieldType
        from foamflow.base.field import getFieldInstance
        ref = self.param('field')
        try:
            field = getFieldInstance(FieldCategory(ref['category']), ref['codeName'])
        except Exception:   # noqa: BLE001 - a field of the case this list does not know
            return errors
        if field.type != FieldType.VECTOR:
            errors.append('Streamlines need a vector field, such as Velocity.')
    return errors


DerivedScaffold.errors = _errorsVectorField
_errorsVectorField.__wrapped__ = _errorsAnyField

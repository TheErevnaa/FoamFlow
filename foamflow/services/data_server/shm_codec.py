# -*- coding: utf-8 -*-
"""Dataset hand-back through shared memory (README "Dataset hand-back").

Server side: ``pack(dataObject)`` copies every array of a VTK composite tree into shared-memory blocks and
returns ``(tree, arrays, blocks)``: a picklable descriptor, the array table and the open blocks (kept by the
server until the window acknowledges them).

Window side: ``copyOut(arrays)`` copies every array out of the blocks into the window's own numpy arrays and
closes the blocks (run it on a worker thread: numpy releases the GIL while it copies); ``build`` /
``buildAsync`` make VTK objects from those copies.  No VTK array ever points into shared memory: a no-copy
view crashes the window when the block goes (V1 Q4, access violation reproduced).

Imports numpy and VTK data-model modules only (no Qt), so the server's entry stays light.
"""
from __future__ import annotations

import logging
import secrets
from multiprocessing import shared_memory

import numpy as np

logger = logging.getLogger(__name__)

#: a block is closed at about this size; a larger array gets a block of its own
BLOCK_BYTES = 64 * 1024 ** 2
_ALIGN = 64
#: block names start with this, so a sweep after a kill finds only ours
NAME_PREFIX = 'ffds_'


def _vtk():
    from vtkmodules import vtkCommonCore, vtkCommonDataModel
    return vtkCommonCore, vtkCommonDataModel


# ----------------------------------------------------------------------------------------- server side
def _toNumpy(array):
    """A numpy view (or copy) of a VTK data array, also of implicit arrays (affine offsets)."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    try:
        out = vtk_to_numpy(array)
    except Exception:  # noqa: BLE001 - an implicit array has no buffer: copy it into a plain one
        core, _ = _vtk()
        plain = core.vtkDataArray.CreateDataArray(array.GetDataType())
        plain.DeepCopy(array)
        out = vtk_to_numpy(plain)
        out = np.array(out, copy=True)
    return out


class _Packer:
    def __init__(self, prefix: str):
        self.prefix = prefix
        self.arrays = []        # (block name, offset, dtype str, shape)
        self.pending = []       # numpy arrays not yet written, with their array index
        self.blocks = []        # SharedMemory objects (open)
        self._planned = []      # [(size, [(index, offset)])]

    def add(self, values) -> int:
        values = np.ascontiguousarray(values)
        index = len(self.arrays)
        self.arrays.append(None)
        self.pending.append((index, values))
        return index

    def flush(self):
        """Lay the arrays out in blocks and copy them in."""
        groups = []
        current, size = [], 0
        for index, values in self.pending:
            nbytes = int(values.nbytes)
            padded = (nbytes + _ALIGN - 1) // _ALIGN * _ALIGN
            if current and size + padded > BLOCK_BYTES:
                groups.append((current, size))
                current, size = [], 0
            current.append((index, values, size))
            size += max(padded, _ALIGN)
        if current:
            groups.append((current, size))
        for members, total in groups:
            name = f'{NAME_PREFIX}{self.prefix}_{secrets.token_hex(6)}'
            shm = shared_memory.SharedMemory(name=name, create=True, size=max(total, _ALIGN), track=False)
            self.blocks.append(shm)
            for index, values, offset in members:
                if values.nbytes:
                    target = np.ndarray(values.shape, dtype=values.dtype, buffer=shm.buf, offset=offset)
                    target[...] = values
                    del target
                self.arrays[index] = (shm.name, offset, values.dtype.str, tuple(values.shape))
        self.pending = []


def _dataArrays(packer, attributes) -> list:
    out = []
    if attributes is None:
        return out
    for i in range(attributes.GetNumberOfArrays()):
        array = attributes.GetAbstractArray(i)
        if array is None:
            continue
        name = array.GetName()
        if array.IsA('vtkDataArray'):
            out.append({'name': name, 'vtkType': array.GetDataType(),
                        'ncomp': array.GetNumberOfComponents(), 'index': packer.add(_toNumpy(array))})
        elif array.IsA('vtkStringArray'):
            out.append({'name': name, 'strings': [array.GetValue(j) for j in range(array.GetNumberOfValues())]})
    return out


def _active(obj) -> dict:
    """Names of the active scalars / vectors / normals of a dataset's point and cell data."""
    out = {}
    if not obj.IsA('vtkDataSet'):
        return out
    for where, attrs in (('point', obj.GetPointData()), ('cell', obj.GetCellData())):
        for what in ('Scalars', 'Vectors', 'Normals'):
            array = getattr(attrs, 'Get' + what)()
            if array is not None and array.GetName():
                out[f'{where}{what}'] = array.GetName()
    return out


def _restoreActive(out, node) -> None:
    for key, name in (node.get('active') or {}).items():
        attrs = out.GetPointData() if key.startswith('point') else out.GetCellData()
        what = key[5:] if key.startswith('point') else key[4:]
        getattr(attrs, 'SetActive' + what)(name)


def _cellArray(packer, cells):
    if cells is None or cells.GetNumberOfCells() == 0:
        return None
    return {'offsets': packer.add(_toNumpy(cells.GetOffsetsArray())),
            'connectivity': packer.add(_toNumpy(cells.GetConnectivityArray()))}


def _describe(packer, obj):
    if obj is None:
        return None
    if obj.IsA('vtkMultiBlockDataSet') or obj.IsA('vtkMultiPieceDataSet'):
        multi = obj.IsA('vtkMultiBlockDataSet')
        _, dm = _vtk()
        children = []
        count = obj.GetNumberOfBlocks() if multi else obj.GetNumberOfPieces()
        for i in range(count):
            child = obj.GetBlock(i) if multi else obj.GetPiece(i)
            name = None
            if obj.HasMetaData(i) and obj.GetMetaData(i).Has(dm.vtkCompositeDataSet.NAME()):
                name = obj.GetMetaData(i).Get(dm.vtkCompositeDataSet.NAME())
            children.append((name, _describe(packer, child)))
        return {'type': 'multiblock' if multi else 'multipiece', 'children': children}
    node = {'active': _active(obj),
            'pointData': _dataArrays(packer, obj.GetPointData() if obj.IsA('vtkDataSet') else None),
            'cellData': _dataArrays(packer, obj.GetCellData() if obj.IsA('vtkDataSet') else None),
            'fieldData': _dataArrays(packer, obj.GetFieldData())}
    if obj.IsA('vtkUnstructuredGrid') or obj.IsA('vtkPolyData'):
        points = obj.GetPoints()
        node['points'] = None if points is None else {'vtkType': points.GetDataType(),
                                                      'index': packer.add(_toNumpy(points.GetData()))}
    if obj.IsA('vtkUnstructuredGrid'):
        node['type'] = 'unstructured'
        types = obj.GetCellTypesArray()
        node['types'] = None if types is None else packer.add(_toNumpy(types))
        node['cells'] = _cellArray(packer, obj.GetCells())
        faces = obj.GetPolyhedronFaces()
        locations = obj.GetPolyhedronFaceLocations()
        if faces is not None and locations is not None and faces.GetNumberOfCells() > 0:
            node['polyFaces'] = _cellArray(packer, faces)
            node['polyLocations'] = {'offsets': packer.add(_toNumpy(locations.GetOffsetsArray())),
                                     'connectivity': packer.add(_toNumpy(locations.GetConnectivityArray()))}
        return node
    if obj.IsA('vtkPolyData'):
        node['type'] = 'polydata'
        for key, cells in (('verts', obj.GetVerts()), ('lines', obj.GetLines()),
                           ('polys', obj.GetPolys()), ('strips', obj.GetStrips())):
            node[key] = _cellArray(packer, cells)
        return node
    if obj.IsA('vtkImageData'):
        # volume_ops 'image' results (volume.image): geometry as plain numbers, arrays by shared memory
        node['type'] = 'image'
        node['extent'] = list(obj.GetExtent())
        node['origin'] = list(obj.GetOrigin())
        node['spacing'] = list(obj.GetSpacing())
        matrix = obj.GetDirectionMatrix()
        node['direction'] = [matrix.GetElement(i, j) for i in range(3) for j in range(3)]
        return node
    # any other data object: the legacy writer's binary string (rare, small)
    from vtkmodules.vtkIOLegacy import vtkGenericDataObjectWriter
    writer = vtkGenericDataObjectWriter()
    writer.SetInputData(obj)
    writer.SetFileTypeToASCII()
    writer.WriteToOutputStringOn()
    writer.Write()
    return {'type': 'legacy', 'data': writer.GetOutputStdString()}


def pack(obj, prefix: str = 'p'):
    """``(tree, arrays, blocks)``: descriptor, array table, open shared-memory blocks."""
    packer = _Packer(prefix)
    tree = _describe(packer, obj)
    packer.flush()
    return tree, packer.arrays, packer.blocks


def releaseBlocks(blocks) -> None:
    for shm in blocks:
        try:
            shm.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            shm.unlink()
        except Exception:  # noqa: BLE001 - Windows: gone with its last handle
            pass


# ----------------------------------------------------------------------------------------- window side
class LostAnswer(RuntimeError):
    """A block of the answer could not be attached: the server died before the window copied it."""


def copyOut(arrays) -> list:
    """The window's own copies of every array (attach, copy, close).  Raises LostAnswer."""
    byBlock = {}
    for index, ref in enumerate(arrays):
        byBlock.setdefault(ref[0], []).append(index)
    out = [None] * len(arrays)
    for name, indices in byBlock.items():
        try:
            shm = shared_memory.SharedMemory(name=name, create=False, track=False)
        except (FileNotFoundError, OSError) as error:
            raise LostAnswer(f'shared-memory block {name} is gone: {error}') from error
        try:
            for index in indices:
                _name, offset, dtype, shape = arrays[index]
                dt = np.dtype(dtype)
                count = int(np.prod(shape)) if shape else 1
                view = np.frombuffer(shm.buf, dtype=dt, count=count, offset=offset)
                out[index] = view.reshape(shape).copy()
                del view
        finally:
            shm.close()
    return out


def unlinkByName(names) -> None:
    """After a kill: unlink the blocks of the dead server (Linux keeps them in /dev/shm otherwise)."""
    for name in names:
        try:
            shm = shared_memory.SharedMemory(name=name, create=False, track=False)
        except (FileNotFoundError, OSError):
            continue
        try:
            shm.close()
            shm.unlink()
        except Exception:  # noqa: BLE001
            pass


def _wrap(values, vtkType):
    """A VTK array of ``vtkType`` over the window's own numpy copy (kept alive by the array)."""
    core, _ = _vtk()
    array = core.vtkDataArray.CreateDataArray(vtkType)
    flat = np.ascontiguousarray(values).ravel()
    ncomp = values.shape[1] if values.ndim == 2 else 1
    array.SetNumberOfComponents(ncomp)
    if flat.size:
        array.SetVoidArray(flat, flat.size, 1)
    array._numpy_reference = flat
    return array


def _wrapAs(values, cls):
    flat = np.ascontiguousarray(values).ravel()
    array = cls()
    if flat.size:
        array.SetVoidArray(flat, flat.size, 1)
    array._numpy_reference = flat
    return array


def _int64(values):
    core, _ = _vtk()
    return _wrapAs(values.astype(np.int64, copy=False), core.vtkTypeInt64Array)


def _buildCells(data, copies):
    _, dm = _vtk()
    cells = dm.vtkCellArray()
    if data is None:
        return cells
    cells.SetData(_int64(copies[data['offsets']]), _int64(copies[data['connectivity']]))
    return cells


def _setArrays(attributes, entries, copies):
    core, _ = _vtk()
    for entry in entries:
        if 'strings' in entry:
            array = core.vtkStringArray()
            array.SetName(entry['name'])
            for value in entry['strings']:
                array.InsertNextValue(value)
            attributes.AddArray(array)
            continue
        values = copies[entry['index']]
        array = _wrap(values, entry['vtkType'])
        array.SetNumberOfComponents(entry['ncomp'])
        if entry['name'] is not None:
            array.SetName(entry['name'])
        attributes.AddArray(array)


def _buildLeaf(node, copies):
    core, dm = _vtk()
    kind = node['type']
    if kind == 'legacy':
        from vtkmodules.vtkIOLegacy import vtkGenericDataObjectReader
        reader = vtkGenericDataObjectReader()
        reader.ReadFromInputStringOn()
        reader.SetInputString(node['data'])
        reader.Update()
        out = reader.GetOutput().NewInstance()
        out.ShallowCopy(reader.GetOutput())
        return out
    if kind == 'image':
        out = dm.vtkImageData()
        out.SetExtent(*node['extent'])
        out.SetOrigin(*node['origin'])
        out.SetSpacing(*node['spacing'])
        out.SetDirectionMatrix(*node['direction'])
        _setArrays(out.GetPointData(), node['pointData'], copies)
        _setArrays(out.GetCellData(), node['cellData'], copies)
        _setArrays(out.GetFieldData(), node['fieldData'], copies)
        _restoreActive(out, node)
        return out
    out = dm.vtkUnstructuredGrid() if kind == 'unstructured' else dm.vtkPolyData()
    if node.get('points') is not None:
        points = core.vtkPoints()
        points.SetData(_wrap(copies[node['points']['index']], node['points']['vtkType']))
        out.SetPoints(points)
    if kind == 'unstructured':
        if node.get('types') is not None:
            types = _wrapAs(copies[node['types']], core.vtkUnsignedCharArray)
            cells = _buildCells(node['cells'], copies)
            if node.get('polyFaces') is not None:
                out.SetPolyhedralCells(types, cells, _buildCells(node['polyLocations'], copies),
                                       _buildCells(node['polyFaces'], copies))
            else:
                out.SetCells(types, cells)
    else:
        for key, setter in (('verts', out.SetVerts), ('lines', out.SetLines),
                            ('polys', out.SetPolys), ('strips', out.SetStrips)):
            if node.get(key) is not None:
                setter(_buildCells(node[key], copies))
    _setArrays(out.GetPointData(), node['pointData'], copies)
    _setArrays(out.GetCellData(), node['cellData'], copies)
    _setArrays(out.GetFieldData(), node['fieldData'], copies)
    _restoreActive(out, node)
    return out


def _newComposite(node):
    _, dm = _vtk()
    return dm.vtkMultiBlockDataSet() if node['type'] == 'multiblock' else dm.vtkMultiPieceDataSet()


def _setChild(parent, node, i, name, child):
    _, dm = _vtk()
    if node['type'] == 'multiblock':
        parent.SetBlock(i, child)
    else:
        parent.SetPiece(i, child)
    if name is not None:
        parent.GetMetaData(i).Set(dm.vtkCompositeDataSet.NAME(), name)


def build(tree, copies):
    """The VTK object of ``tree`` from the window's copies (all at once)."""
    if tree is None:
        return None
    if tree['type'] in ('multiblock', 'multipiece'):
        out = _newComposite(tree)
        if tree['type'] == 'multiblock':
            out.SetNumberOfBlocks(len(tree['children']))
        else:
            out.SetNumberOfPieces(len(tree['children']))
        for i, (name, child) in enumerate(tree['children']):
            _setChild(out, tree, i, name, build(child, copies))
        return out
    return _buildLeaf(tree, copies)


async def buildAsync(tree, copies, pause=None):
    """``build`` one leaf at a time; ``await pause()`` between leaves lets the window's loop run."""
    if tree is None:
        return None
    if tree['type'] in ('multiblock', 'multipiece'):
        out = _newComposite(tree)
        if tree['type'] == 'multiblock':
            out.SetNumberOfBlocks(len(tree['children']))
        else:
            out.SetNumberOfPieces(len(tree['children']))
        for i, (name, child) in enumerate(tree['children']):
            _setChild(out, tree, i, name, await buildAsync(child, copies, pause))
        return out
    leaf = _buildLeaf(tree, copies)
    if pause is not None:
        await pause()
    return leaf


def leafCount(tree) -> int:
    if tree is None:
        return 0
    if tree['type'] in ('multiblock', 'multipiece'):
        return sum(leafCount(child) for _n, child in tree['children'])
    return 1

#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

from vtkmodules.vtkCommonCore import VTK_DOUBLE, VTK_FLOAT, VTK_MULTIBLOCK_DATA_SET, VTK_POLY_DATA, vtkDataArray, vtkMath
from vtkmodules.vtkCommonDataModel import vtkCompositeDataIterator, vtkCompositeDataSet, vtkDataSet, vtkDataSetAttributes, vtkMultiBlockDataSet, vtkPolyData, vtkUnstructuredGrid
from vtkmodules.vtkFiltersCore import vtkAppendFilter, vtkAppendPolyData, vtkArrayCalculator, vtkPointDataToCellData

from PyFoam.RunDictionary.ParsedParameterFile import ParsedBoundaryDict, ParsedParameterFile

from foamflow_core.openfoam.constants import Directory
from foamflow_core.vtk_threads import vtk_run_in_thread


def _addArrayIfNotExists(dsa: vtkDataSetAttributes, name: str, numComponents: int,
                         numTuples: int, dataType: int = VTK_FLOAT):
    """Pads a missing field with NaN; promotes an existing one to dataType.

    GFX-FU-013: vtkAppendFilter keeps an array only when every input holds
    it with the same data type, so the padding must use the field's merged
    type (not always float32) and a region holding a narrower type must be
    promoted.  numTuples comes from the dataset: an attributes object with
    no arrays reports 0 tuples.
    """
    existing = dsa.GetArray(name)
    if existing is not None:
        if existing.GetDataType() == dataType:
            return
        promoted = vtkDataArray.CreateDataArray(dataType)
        promoted.DeepCopy(existing)
        promoted.SetName(name)
        dsa.AddArray(promoted)  # replaces the same-named array
        return

    dataArray = vtkDataArray.CreateDataArray(dataType)
    dataArray.SetName(name)
    dataArray.SetNumberOfComponents(numComponents)
    dataArray.SetNumberOfTuples(numTuples)
    dataArray.Fill(vtkMath.Nan())

    dsa.AddArray(dataArray)


def _collectArrayFields(dsa: vtkDataSetAttributes) -> dict[str, tuple[int, int]]:
    fields: dict[str, tuple[int, int]] = {}
    for i in range(dsa.GetNumberOfArrays()):
        dataArray: vtkDataArray = dsa.GetArray(i)
        if dataArray is None:  # non-numeric (string) array
            continue
        name = dataArray.GetName()
        fields[name] = (dataArray.GetNumberOfComponents(), dataArray.GetDataType())

    return fields


def _mergeFieldTypes(perRegion: list[dict[str, tuple[int, int]]]) -> dict[str, tuple[int, int]]:
    """FieldName -> (NumberOfComponents, merged VTK data type).

    One type held everywhere is kept; mixed types, or a non-floating type
    that needs NaN padding, become VTK_DOUBLE (exact for float32 and
    for ints up to 2**53).
    """
    merged: dict[str, tuple[int, int]] = {}
    types: dict[str, set[int]] = {}
    for fields in perRegion:
        for name, (numComponents, dataType) in fields.items():
            merged.setdefault(name, (numComponents, dataType))
            types.setdefault(name, set()).add(dataType)
    for name, (numComponents, dataType) in merged.items():
        padded = any(name not in fields for fields in perRegion)
        if len(types[name]) > 1 or (padded and dataType not in (VTK_FLOAT, VTK_DOUBLE)):
            merged[name] = (numComponents, VTK_DOUBLE)
    return merged


def isPolyMesh(path: Path):
    if not path.is_dir():
        return False

    checkFiles = ['boundary', 'faces', 'neighbour', 'owner', 'points']
    for f in checkFiles:
        if path.joinpath(f).is_file() or path.joinpath(f'{f}.gz').is_file():
            continue
        else:
            return False

    return True


def loadRegions(constant: Path):
    regions = []
    regionPropFile = constant / Directory.REGION_PROPERTIES_FILE_NAME

    if regionPropFile.is_file():
        regionsDict = ParsedParameterFile(regionPropFile).content['regions']
        for i in range(1, len(regionsDict), 2):
            for rname in regionsDict[i]:
                if not constant.joinpath(rname).is_dir():
                    raise RuntimeError(f'"{rname}" directory not found.')
                if not isPolyMesh(constant / rname / 'polyMesh'):
                    raise RuntimeError(f'Cannot find polyMesh files,')

                regions.append(rname)

    return regions if regions else ['']


def removeVoidBoundaries(caseRoot: Path, keep=None):
    """
    This only works on reconstructed case
    because decomposed cases generally have some boundaries that have nFaces==0
    :param caseRoot:
    :param keep: optional keep(rname, bcname, type) -> bool; a zero-face patch
        it accepts is kept (FoamMesh's coupling patches, see
        foamflow.openfoam.polymesh.foammesh_handoff). None keeps nothing.
    :return:
    """
    constant = caseRoot / 'constant'
    regions = loadRegions(constant)
    for rname in regions:
        if not isPolyMesh(constant / rname / 'polyMesh'):
            continue
        boundaryPath = constant / rname / 'polyMesh' / 'boundary'
        boundaryDict = ParsedBoundaryDict(str(boundaryPath), treatBinaryAsASCII=True)
        boundaries = boundaryDict.content

        for b in list(boundaries.keys()):
            if boundaries[b]['nFaces'] == 0:
                if keep is not None and keep(rname, b, str(boundaries[b].get('type', ''))):
                    continue
                del boundaries[b]

        boundaryDict.writeFile()


def findBlock(mBlock: vtkMultiBlockDataSet, name: str, type_: int):
    n = mBlock.GetNumberOfBlocks()
    for i in range(0, n):
        if not mBlock.HasMetaData(i):
            continue

        if name != mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME()):
            continue

        ds: vtkDataSet = mBlock.GetBlock(i)
        dsType = ds.GetDataObjectType()

        if dsType != type_:
            continue

        if ds.GetNumberOfCells() == 0:
            continue

        return ds

    return None


def internalMeshLeaves(mBlock) -> list:
    """The ``internalMesh`` datasets of ``mBlock`` in traversal order."""
    dataSetList: list[vtkDataSet] = []
    iterator: vtkCompositeDataIterator = mBlock.NewIterator()
    while not iterator.IsDoneWithTraversal():
        if (iterator.HasCurrentMetaData()
                and iterator.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME()) == 'internalMesh'):
            dataSet: vtkDataSet = iterator.GetCurrentDataObject()
            if dataSet is not None:
                dataSetList.append(dataSet)
        iterator.GoToNextItem()
    return dataSetList


def mergeInternalLeaves(dataSetList: list) -> vtkUnstructuredGrid:
    """The merged internal mesh of ``dataSetList`` (blocking; run it off the window).

    R11.14 A2.4 P1: the one merge rule, shared by ``collectInternalMesh``, the
    internal-mesh cache and ``foamflow.volume_ops``.  Fields a piece lacks are
    padded with NaN in the merged type (GFX-FU-013); points are NOT merged (the
    outer-surface rule, ``volume_ops.rules.outerSurface``, removes the faces
    the pieces share)."""
    cellFields = _mergeFieldTypes([_collectArrayFields(ds.GetCellData()) for ds in dataSetList])
    pointFields = _mergeFieldTypes([_collectArrayFields(ds.GetPointData()) for ds in dataSetList])

    appendFilter = vtkAppendFilter()
    for dataSet in dataSetList:
        # Pad / promote on a shallow copy so the caller's region arrays keep
        # their own type (GFX-FU-013).
        copy: vtkDataSet = dataSet.NewInstance()
        copy.ShallowCopy(dataSet)

        cellData = copy.GetCellData()
        for name, (numComponents, dataType) in cellFields.items():
            _addArrayIfNotExists(cellData, name, numComponents, copy.GetNumberOfCells(), dataType)

        pointData = copy.GetPointData()
        for name, (numComponents, dataType) in pointFields.items():
            _addArrayIfNotExists(pointData, name, numComponents, copy.GetNumberOfPoints(), dataType)

        appendFilter.AddInputData(copy)
    appendFilter.Update()

    collectedMesh: vtkUnstructuredGrid = appendFilter.GetOutput()
    collectedMesh.GetCellData().SetActiveVectors('U')
    collectedMesh.GetPointData().SetActiveVectors('U')
    return collectedMesh


async def collectInternalMesh(mBlock: vtkMultiBlockDataSet) -> vtkUnstructuredGrid:
    """``mergeInternalLeaves`` of ``mBlock``'s internal meshes, on the VTK worker."""
    return await vtk_run_in_thread(mergeInternalLeaves, internalMeshLeaves(mBlock))


async def collectBoundaryMesh(mBlock: vtkMultiBlockDataSet, boundaries: list[tuple[str, str]]) -> vtkPolyData:
    """Returns merged vtkPolyData

    Returns a vtkPolyData that includes all the boundaries in the list

    Args:
        mBlock: Output of vtkOpenFOAMReader()
        boundaries: List of tuples consist of rname and bcname

    Returns:
        vtkPolyData that includes all the boundaries in the list
    """

    dataSetList: list[vtkPolyData] = []

    # Collect Fields to make union Field list
    cellPerBoundary: list[dict[str, tuple[int, int]]] = []
    pointPerBoundary: list[dict[str, tuple[int, int]]] = []

    for rname, bcname in boundaries:
        if rname != '':  # multi-region
            block = findBlock(mBlock, rname, VTK_MULTIBLOCK_DATA_SET)
            if block is None:
                raise AssertionError('Corrupted Case: Region not exists')
        else:
            block = mBlock

        block = findBlock(block, 'boundary', VTK_MULTIBLOCK_DATA_SET)
        if block is None:
            raise AssertionError('Corrupted Case: boundary group not exists')

        dataSet = findBlock(block, bcname, VTK_POLY_DATA)
        if dataSet is None:
            raise AssertionError('Corrupted Case: boundary not exists')

        dataSetList.append(dataSet)

        cellPerBoundary.append(_collectArrayFields(dataSet.GetCellData()))
        pointPerBoundary.append(_collectArrayFields(dataSet.GetPointData()))

    cellFields = _mergeFieldTypes(cellPerBoundary)    # FieldName -> (NumberOfComponents, DataType)
    pointFields = _mergeFieldTypes(pointPerBoundary)

    appendFilter = vtkAppendPolyData()

    for dataSet in dataSetList:
        copy = vtkPolyData()  # pad / promote without touching the reader's blocks (GFX-FU-013)
        copy.ShallowCopy(dataSet)

        cellData = copy.GetCellData()
        for name, (numComponents, dataType) in cellFields.items():
            _addArrayIfNotExists(cellData, name, numComponents, copy.GetNumberOfCells(), dataType)

        pointData = copy.GetPointData()
        for name, (numComponents, dataType) in pointFields.items():
            _addArrayIfNotExists(pointData, name, numComponents, copy.GetNumberOfPoints(), dataType)

        appendFilter.AddInputData(copy)

    await vtk_run_in_thread(appendFilter.Update)

    return appendFilter.GetOutput()


async def addCoordinateVector(mBlock: vtkMultiBlockDataSet, name: str) -> vtkMultiBlockDataSet:
    calculator = vtkArrayCalculator()
    calculator.SetAttributeTypeToPointData()
    calculator.AddCoordinateVectorVariable( "pCoords",  0, 1, 2)
    calculator.SetFunction('pCoords')

    calculator.SetInputData(mBlock)
    calculator.SetResultArrayName(name)

    await vtk_run_in_thread(calculator.Update)

    return await pointDataToCellData(calculator.GetOutput(), [name])


async def pointDataToCellData(mBlock: vtkMultiBlockDataSet, arrayNames: list[str]) -> vtkMultiBlockDataSet:
    n = mBlock.GetNumberOfBlocks()

    for i in range(n):
        block = mBlock.GetBlock(i)

        if isinstance(block, vtkDataSet):
            conv = vtkPointDataToCellData()
            conv.PassPointDataOn()
            conv.ProcessAllArraysOff()
            conv.SetInputData(block)
            for name in arrayNames:
                conv.AddPointDataArray(name)
            await vtk_run_in_thread(conv.Update)
            newBlock = conv.GetOutput()
            mBlock.SetBlock(i, newBlock)
        elif isinstance(block, vtkMultiBlockDataSet):
            newBlock = await pointDataToCellData(block, arrayNames)
            mBlock.SetBlock(i, newBlock)

    return mBlock


# P3 G-08: a patch with no faces (movingCone's `axis` (empty) and its
# non-conformal `internal` patch) is read as a 0-cell vtkPolyData block, which
# findBlock skips, so collectBoundaryMesh raised "boundary not exists" for the
# Mesh Display scaffold (every boundary of the case).  A patch that IS in the
# read mesh but has no faces contributes nothing and is dropped; a patch that
# is absent from the read mesh still raises.
def _boundaryBlockIsEmpty(mBlock: vtkMultiBlockDataSet, rname: str, bcname: str) -> bool:
    """True when ``bcname`` is present in the read mesh with 0 cells."""
    block = findBlock(mBlock, rname, VTK_MULTIBLOCK_DATA_SET) if rname != '' else mBlock
    if block is None:
        return False
    block = findBlock(block, 'boundary', VTK_MULTIBLOCK_DATA_SET)
    if block is None:
        return False
    for i in range(block.GetNumberOfBlocks()):
        if block.HasMetaData(i) and block.GetMetaData(i).Get(vtkCompositeDataSet.NAME()) == bcname:
            ds = block.GetBlock(i)
            if ds is not None and ds.GetDataObjectType() == VTK_POLY_DATA and ds.GetNumberOfCells() == 0:
                return True
    return False


_collectBoundaryMeshAllNonEmpty = collectBoundaryMesh


async def collectBoundaryMesh(mBlock: vtkMultiBlockDataSet,  # noqa: F811
                              boundaries: list[tuple[str, str]]) -> vtkPolyData:
    present = [(r, b) for r, b in boundaries if not _boundaryBlockIsEmpty(mBlock, r, b)]
    if boundaries and not present:
        return vtkPolyData()    # every requested patch is faceless
    return await _collectBoundaryMeshAllNonEmpty(mBlock, present)


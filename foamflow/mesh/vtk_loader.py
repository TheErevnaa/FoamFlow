#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

from vtkmodules.vtkRenderingCore import vtkPolyDataMapper, vtkDataSetMapper, vtkActor, vtkFollower
from vtkmodules.vtkIOLegacy import vtkPolyDataReader
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkHexahedron, vtkUnstructuredGrid
from vtkmodules.vtkFiltersSources import vtkLineSource, vtkSphereSource
from vtkmodules.vtkFiltersCore import vtkTubeFilter
from vtkmodules.vtkIOGeometry import vtkSTLReader
from vtkmodules.vtkRenderingFreeType import vtkVectorText

from foamflow.mesh import cell_locator_cache


def loadVtkFile(file):
    if not file.exists():
        return None

    r = vtkPolyDataReader()
    r.SetFileName(file)
    r.Update()

    mapper = vtkPolyDataMapper()
    mapper.SetInputData(r.GetOutput())

    actor = vtkActor()
    actor.SetMapper(mapper)

    return actor


def loadSTL(path: Path):
    reader = vtkSTLReader()
    reader.SetFileName(str(path))
    reader.Update()

    mapper = vtkPolyDataMapper()
    mapper.SetInputData(reader.GetOutput())
    actor = vtkActor()
    actor.SetMapper(mapper)
    return actor


def hexActor(point1, point2):
    minX, minY, minZ = point1
    maxX, maxY, maxZ = point2

    pointCoordinates = list()
    pointCoordinates.append([minX, minY, minZ])
    pointCoordinates.append([maxX, minY, minZ])
    pointCoordinates.append([maxX, maxY, minZ])
    pointCoordinates.append([minX, maxY, minZ])
    pointCoordinates.append([minX, minY, maxZ])
    pointCoordinates.append([maxX, minY, maxZ])
    pointCoordinates.append([maxX, maxY, maxZ])
    pointCoordinates.append([minX, maxY, maxZ])

    points = vtkPoints()

    hexahedron = vtkHexahedron()

    for i in range(0, len(pointCoordinates)):
        points.InsertNextPoint(pointCoordinates[i])
        hexahedron.GetPointIds().SetId(i, i)

    uGrid = vtkUnstructuredGrid()
    uGrid.SetPoints(points)
    uGrid.InsertNextCell(hexahedron.GetCellType(), hexahedron.GetPointIds())

    mapper = vtkDataSetMapper()
    mapper.SetInputData(uGrid)

    actor = vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.8, 0.8, 0.8)

    return actor


def cylinderActor(point1, point2, radius):
    line = vtkLineSource()
    line.SetPoint1(*point1)
    line.SetPoint2(*point2)

    cyl = vtkTubeFilter()
    cyl.SetInputConnection(line.GetOutputPort())
    cyl.SetRadius(float(radius))
    cyl.SetNumberOfSides(32)
    cyl.CappingOn()

    mapper = vtkDataSetMapper()
    mapper.SetInputConnection(cyl.GetOutputPort())

    actor = vtkActor()
    actor.SetMapper(mapper)

    return actor


def sphereActor(point, radius):
    sphere = vtkSphereSource()
    sphere.SetCenter(*point)
    sphere.SetRadius(radius)
    sphere.SetPhiResolution(100)
    sphere.SetThetaResolution(100)

    mapper = vtkDataSetMapper()
    mapper.SetInputConnection(sphere.GetOutputPort())

    actor = vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.8, 0.8, 0.8)

    return actor


def lineActor(point1, point2):
    lineSource = vtkLineSource()
    lineSource.SetPoint1(point1)
    lineSource.SetPoint2(point2)

    mapper = vtkPolyDataMapper()
    mapper.SetInputConnection(lineSource.GetOutputPort())

    actor = vtkActor()
    actor.SetMapper(mapper)

    return actor


def labelActor(text):
    label = vtkVectorText()
    label.SetText(text)

    mapper = vtkPolyDataMapper()
    mapper.SetInputConnection(label.GetOutputPort())

    actor = vtkFollower()
    actor.SetMapper(mapper)

    return actor


def isPointInDataSet(point, dataSet):
    # FRZ-01: bounding-box pre-check, then one locator per mesh, built once and
    # cached until the next mesh is published (was a new whole-mesh locator per call).
    return cell_locator_cache.pointInDataSet(point, dataSet)


async def isPointInDataSetAsync(point, dataSet):
    """isPointInDataSet with a not-yet-built locator built in the VTK worker thread."""
    return await cell_locator_cache.pointInDataSetAsync(point, dataSet)

# -*- coding: utf-8 -*-
"""Dashed and dotted lines for the pathline Line style (FA-RR3-2).

vtkProperty.SetLineStipplePattern is not drawn by the VTK OpenGL2 back end,
so a dashed or dotted pattern is cut into the geometry instead: every polyline
is split, by arc length, into the "on" pieces of the pattern.  The cut points
carry the point data interpolated along their edge and every piece keeps the
cell data of its line, so colouring by a field and the arrows read the same
arrays as on a solid line.
"""
from __future__ import annotations

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.util.vtkAlgorithm import VTKPythonAlgorithmBase
from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

#: (on, off) lengths of each pattern, as fractions of the data's diagonal
PATTERNS = {
    'dashed': (0.02, 0.012),
    'dotted': (0.004, 0.012),
}


def dashPolyData(polyData: vtkPolyData, pattern: str) -> vtkPolyData:
    """The lines of ``polyData`` cut into the ``pattern``'s on-pieces; an
    unknown pattern (solid) or no lines returns a shallow copy."""
    out = vtkPolyData()
    lengths = PATTERNS.get(pattern)
    nLines = polyData.GetNumberOfLines() if polyData is not None else 0
    if lengths is None or not nLines or polyData.GetNumberOfPoints() < 2:
        if polyData is not None:
            out.ShallowCopy(polyData)
        return out
    pts = vtk_to_numpy(polyData.GetPoints().GetData()).astype(float)
    diagonal = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))) or 1.0
    on, off = lengths[0] * diagonal, lengths[1] * diagonal
    period = on + off

    inPD, inCD = polyData.GetPointData(), polyData.GetCellData()
    outPts, outLines = vtkPoints(), vtkCellArray()
    outPD, outCD = out.GetPointData(), out.GetCellData()
    outPD.InterpolateAllocate(inPD)
    outCD.CopyAllocate(inCD)

    def addPoint(i0, i1, t):
        if t <= 0.0:
            new = outPts.InsertNextPoint(pts[i0])
            outPD.CopyData(inPD, i0, new)
        elif t >= 1.0:
            new = outPts.InsertNextPoint(pts[i1])
            outPD.CopyData(inPD, i1, new)
        else:
            new = outPts.InsertNextPoint(pts[i0] + t * (pts[i1] - pts[i0]))
            outPD.InterpolateEdge(inPD, new, i0, i1, t)
        return new

    def closePiece(piece, cellId):
        if len(piece) >= 2:
            outLines.InsertNextCell(len(piece), piece)
            outCD.CopyData(inCD, cellId, outLines.GetNumberOfCells() - 1)

    lines = polyData.GetLines()
    lines.InitTraversal()
    offset = polyData.GetNumberOfVerts()        # cell ids: verts, then lines
    ids = vtkIdList()
    cellIndex = 0
    while lines.GetNextCell(ids):
        cellId = offset + cellIndex
        cellIndex += 1
        n = ids.GetNumberOfIds()
        if n < 2:
            continue
        idx = [ids.GetId(k) for k in range(n)]
        seg = np.linalg.norm(np.diff(pts[idx], axis=0), axis=1)
        s0 = 0.0
        piece = []
        if s0 % period < on:
            piece.append(addPoint(idx[0], idx[0], 0.0))
        for k in range(n - 1):
            a, b, length = idx[k], idx[k + 1], seg[k]
            s1 = s0 + length
            # pattern boundaries inside (s0, s1]
            edge = (np.floor(s0 / period)) * period
            cuts = []
            while edge <= s1:
                for boundary in (edge, edge + on):
                    if s0 < boundary < s1 or (boundary == s0 and k > 0):
                        cuts.append(boundary)
                edge += period
            for boundary in cuts:
                t = (boundary - s0) / length if length > 0 else 0.0
                p = addPoint(a, b, t)
                if piece:                      # an "on" piece ends here
                    piece.append(p)
                    closePiece(piece, cellId)
                    piece = []
                else:                          # an "on" piece starts here
                    piece = [p]
            if piece:
                piece.append(addPoint(a, b, 1.0))
            s0 = s1
        closePiece(piece, cellId)

    out.SetPoints(outPts)
    out.SetLines(outLines)
    return out


class LineDashFilter(VTKPythonAlgorithmBase):
    """A one-in one-out polydata filter running ``dashPolyData``."""

    def __init__(self, pattern: str = 'solid'):
        VTKPythonAlgorithmBase.__init__(self, nInputPorts=1, inputType='vtkPolyData',
                                        nOutputPorts=1, outputType='vtkPolyData')
        self._pattern = pattern

    def RequestData(self, request, inInfo, outInfo):
        source = vtkPolyData.GetData(inInfo[0])
        result = dashPolyData(source, self._pattern)
        vtkPolyData.GetData(outInfo).ShallowCopy(result)
        return 1

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A bounded drop-in for vtkMaskPoints (G-02).

VTK 9.5.2's vtkMaskPoints spins forever, now and then, in its random modes
RANDOM_SAMPLING (1) and SPATIALLY_STRATIFIED (2): a loop over
``vtkMaskPoints.Update()`` with ``RandomModeType(1)`` on 83 .. 100 000 input
points and a 50 .. 100 point budget never returns after a few hundred calls
(scratch_w6/gfxa/mask_probe3.py).  The vectors graphic ran that filter on the
GUI thread through vtkGlyph3D.Update(), so a save could freeze the app for
good.

``MaskPoints`` keeps the vtkMaskPoints API the graphics code uses, draws the
random sample for modes 0..2 itself (numpy, bounded work).  GH RV: the stride
and the uniform-spatial modes (3..5) are no longer delegated to vtkMaskPoints
either (foamflow.base.render.vector_sampling): its capped stride covered only
the first ids, and its UNIFORM_SPATIAL_SURFACE put the wrong point data on the
sampled positions.  Every mode is capped at ``HARD_CAP`` points so a 10-million "max sampling points" cannot build hundreds of millions of
glyph vertices on the GUI thread.
"""

import numpy as np
from vtkmodules.util.vtkAlgorithm import VTKPythonAlgorithmBase
from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkDataSet, vtkPolyData
from vtkmodules.vtkFiltersCore import vtkMaskPoints

from foamflow.base.render import vector_sampling

HARD_CAP = 100_000

# modes this class samples itself; vtkMaskPoints may never return in 1 and 2
_OWN_RANDOM_MODES = (vtkMaskPoints.RANDOMIZED_ID_STRIDES,
                     vtkMaskPoints.RANDOM_SAMPLING,
                     vtkMaskPoints.SPATIALLY_STRATIFIED)


def sampleIds(n: int, k: int, mode: int, seed=None) -> np.ndarray:
    """``k`` distinct, sorted point ids out of ``n`` (bounded, O(n) at most)."""
    k = max(0, min(int(k), int(n)))
    if k == 0:
        return np.empty(0, dtype=np.int64)
    rng = np.random.default_rng(seed)
    if mode == vtkMaskPoints.RANDOM_SAMPLING:
        return np.sort(rng.choice(n, size=k, replace=False)).astype(np.int64)
    # stratified by id: one random id in each of k equal id ranges
    edges = np.linspace(0.0, float(n), k + 1)
    ids = np.floor(edges[:-1] + rng.random(k) * (edges[1:] - edges[:-1])).astype(np.int64)
    return np.clip(ids, 0, n - 1)


class MaskPoints(VTKPythonAlgorithmBase):
    RANDOMIZED_ID_STRIDES = vtkMaskPoints.RANDOMIZED_ID_STRIDES
    RANDOM_SAMPLING = vtkMaskPoints.RANDOM_SAMPLING
    SPATIALLY_STRATIFIED = vtkMaskPoints.SPATIALLY_STRATIFIED
    UNIFORM_SPATIAL_BOUNDS = vtkMaskPoints.UNIFORM_SPATIAL_BOUNDS
    UNIFORM_SPATIAL_SURFACE = vtkMaskPoints.UNIFORM_SPATIAL_SURFACE
    UNIFORM_SPATIAL_VOLUME = vtkMaskPoints.UNIFORM_SPATIAL_VOLUME

    def __init__(self):
        VTKPythonAlgorithmBase.__init__(self, nInputPorts=1, inputType='vtkDataSet',
                                        nOutputPorts=1, outputType='vtkPolyData')
        self._maximum = 100
        self._onRatio = 2
        self._offset = 0
        self._random = False
        self._randomType = vtkMaskPoints.RANDOMIZED_ID_STRIDES
        self._seed = None
        self._areaSampler = vector_sampling.AreaSampler()

    # --- vtkMaskPoints-compatible parameters ------------------------------
    def _set(self, attr, value):
        if getattr(self, attr) != value:
            setattr(self, attr, value)
            self.Modified()

    def SetMaximumNumberOfPoints(self, n):
        self._set('_maximum', int(n))

    def GetMaximumNumberOfPoints(self):
        return self._maximum

    def GetEffectiveMaximum(self):
        return max(0, min(self._maximum, HARD_CAP))

    def SetOnRatio(self, r):
        self._set('_onRatio', max(1, int(r)))

    def GetOnRatio(self):
        return self._onRatio

    def SetOffset(self, o):
        self._set('_offset', max(0, int(o)))

    def GetOffset(self):
        return self._offset

    def SetRandomMode(self, on):
        self._set('_random', bool(on))

    def RandomModeOn(self):
        self.SetRandomMode(True)

    def RandomModeOff(self):
        self.SetRandomMode(False)

    def GetRandomMode(self):
        return int(self._random)

    def SetRandomModeType(self, t):
        self._set('_randomType', int(t))

    def GetRandomModeType(self):
        return self._randomType

    def SetRandomSeed(self, seed):
        self._set('_seed', int(seed))

    def GetRandomSeed(self):
        return 1 if self._seed is None else self._seed

    # --- vtkPolyDataAlgorithm conveniences ---------------------------------
    def SetInputData(self, data):
        self.SetInputDataObject(0, data)

    def GetOutput(self):
        return self.GetOutputDataObject(0)

    # --- execution ----------------------------------------------------------
    def RequestData(self, request, inInfo, outInfo):
        inp = vtkDataSet.GetData(inInfo[0])
        out = vtkPolyData.GetData(outInfo)
        if inp is None:
            return 1
        budget = self.GetEffectiveMaximum()
        if self._random and self._randomType in _OWN_RANDOM_MODES:
            n = inp.GetNumberOfPoints()
            # like vtkMaskPoints: only the id-stride mode thins by OnRatio
            share = n // self._onRatio if self._randomType == self.RANDOMIZED_ID_STRIDES else n
            ids = sampleIds(n, min(budget, share), self._randomType, self._seed)
            self._copyPoints(inp, ids, out)
            return 1

        n = inp.GetNumberOfPoints()
        if not self._random:
            # GH RV V-P3: every Nth over the whole surface, then thinned evenly
            # (vtkMaskPoints stopped at the budget: a strip of the first ids)
            ids = vector_sampling.strideIds(n, self._onRatio, self._offset, budget)
            self._copyPoints(inp, ids, out)
            return 1

        # GH RV V-P1: uniform spatial modes (3..5) are sampled here, by area on
        # the 2D cells, with the point data interpolated at each arrow; VTK's
        # UNIFORM_SPATIAL_SURFACE paired positions with the wrong point data.
        seed = vector_sampling.DEFAULT_SEED if self._seed is None else self._seed
        sampled = vector_sampling.sampleByArea(inp, budget, seed, self._areaSampler)
        if sampled is not None:
            out.ShallowCopy(sampled)
        else:   # no 2D cell (a point cloud, lines): seeded points of the input
            self._copyPoints(inp, vector_sampling.seededIds(n, budget, seed), out)
        return 1

    @staticmethod
    def _copyPoints(inp, ids, out):
        idList = vtkIdList()
        idList.SetNumberOfIds(len(ids))
        for j, i in enumerate(ids.tolist()):
            idList.SetId(j, i)
        pts = vtkPoints()
        src = inp.GetPoints() if hasattr(inp, 'GetPoints') else None
        if src is not None:
            pts.SetDataType(src.GetDataType())
            src.GetPoints(idList, pts)
        else:
            pts.SetDataTypeToDouble()
            for i in ids.tolist():
                pts.InsertNextPoint(inp.GetPoint(i))
        out.SetPoints(pts)
        outPD = out.GetPointData()
        outPD.CopyAllocate(inp.GetPointData(), len(ids))
        outPD.CopyData(inp.GetPointData(), idList, 0)

# -*- coding: utf-8 -*-
"""Particle data for the Results particle graphic, numpy end to end (GH R3D, D-P4).

The particle graphic (``lagrangian.LagrangianSource``) used to turn every
particle array into Python lists and back (``sources._toCloudData``), filter
with a per-particle loop and compute its statistics in Python, all on the GUI
thread: about 30 s for one million particles. This module keeps the reader's
numpy arrays:

* ``readCloudArrays``: one cloud at one time, as ``sources.CloudData`` whose
  fields are numpy arrays (``sources.readCloud`` without the list round trip);
* ``filterIndexArray`` / ``subsetPolyData``: the max-count / every-Nth / range
  filter, same particles and same values as the old loop;
* ``cloudStats``: the same numbers as ``lagrangian_core.computeStats`` on lists
  (same operations in the same order, so equal to the last bit);
* ``BoundedCache``: a least-recently-used cache limited by size and entries.

Nothing here touches a VTK object that is drawn, so the read and the polydata
build can run in a worker thread (the item puts the result in place on the
GUI thread). No Qt imports.
"""
from __future__ import annotations

import math
import os
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

import numpy as np

from foamflow.base.render import particle_io as _pio
from foamflow.base.render.lagrangian_core import CloudStats
from foamflow.base.render.sources import CloudData

#: Clouds whose files at one time are at least this big are read in the job
#: (off the GUI thread); smaller ones are read at once (about 0.1 s or less).
OFFTHREAD_MIN_BYTES = 4 * 1024 * 1024

#: Default bounds of the per-item caches.
CLOUD_CACHE_BYTES = 512 * 1024 * 1024
POLYDATA_CACHE_BYTES = 256 * 1024 * 1024
CACHE_ENTRIES = 16


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #
def readCloudArrays(timeDir: Path, cloudName: str,
                    wantedFields: Optional[Tuple[str, ...]] = None,
                    cancelled: Optional[Callable[[], bool]] = None) -> CloudData:
    """``sources.readCloud`` with numpy arrays in the CloudData fields.

    ``positions`` is an (n, 3) float64 array; ``scalarFields`` /
    ``vectorFields`` / ``labelFields`` hold the reader's float64 / int64
    arrays. ``cancelled()`` stops the read with ``particle_io.ReadCancelled``."""
    timeDir = Path(timeDir)
    family, _ = _pio.cloudDirIn(timeDir, cloudName)
    if family is not None:
        pc = _pio.readCloudDir(timeDir, cloudName, wantedFields, timeDir.parent, cancelled)
    else:
        pc = _pio.readCaseCloud(timeDir.parent, timeDir.name, cloudName, wantedFields, cancelled)
    return CloudData(name=pc.name, positions=np.asarray(pc.xyz, np.float64).reshape(-1, 3),
                     scalarFields=dict(pc.scalars), vectorFields=dict(pc.vectors),
                     labelFields=dict(pc.labels), family=pc.family, hasIds=pc.hasIds,
                     notes=list(pc.notes))


def emptyCloud(cloudName: str) -> CloudData:
    return CloudData(cloudName, positions=np.zeros((0, 3)))


def cloudFileBytes(timeDir: Optional[Path], cloudName: str) -> int:
    """Bytes on disk of a cloud at one time (root, else every ``processor*``)."""
    if timeDir is None:
        return 0
    timeDir = Path(timeDir)
    dirs = [timeDir]
    if _pio.cloudDirIn(timeDir, cloudName)[0] is None:
        dirs = [p / timeDir.name for p in _pio.processorDirs(timeDir.parent)]
    total = 0
    for base in dirs:
        family, cdir = _pio.cloudDirIn(base, cloudName)
        if family is None:
            continue
        try:
            with os.scandir(cdir) as entries:
                for entry in entries:
                    if entry.is_file():
                        total += entry.stat().st_size
        except OSError:
            continue
    return total


def cloudBytes(cloud: CloudData) -> int:
    """Memory held by a numpy-valued CloudData."""
    total = getattr(cloud.positions, 'nbytes', 0)
    for group in (cloud.scalarFields, cloud.vectorFields, cloud.labelFields):
        total += sum(getattr(v, 'nbytes', 0) for v in group.values())
    return int(total)


def polyDataBytes(pd) -> int:
    return int(pd.GetActualMemorySize()) * 1024 if pd is not None else 0


# --------------------------------------------------------------------------- #
# statistics
# --------------------------------------------------------------------------- #
def _present(values) -> bool:
    """The truth value the list version tests (``if values:``)."""
    return values is not None and len(values) > 0


def cloudStats(cloud: CloudData) -> CloudStats:
    """``computeStats(d, rho=, ages=, nParticles=, count=len(positions))`` on
    numpy fields, with the same result.

    min / max / mean use Python's own functions on a list (one C call each,
    same NaN behaviour and the same summation order); the mass is the
    per-particle product in the same operation order and a sequential sum
    (``cumsum``), as the loop did."""
    d = cloud.scalarFields.get('d')
    rho = cloud.scalarFields.get('rho')
    ages = cloud.scalarFields.get('age')
    nPar = cloud.scalarFields.get('nParticle')
    st = CloudStats()
    st.count = len(cloud.positions)
    if _present(d):
        dl = np.asarray(d, np.float64).tolist()
        st.dMin = min(dl)
        st.dMax = max(dl)
        st.dMean = sum(dl) / len(dl)
        if _present(rho) and len(rho) == len(dl):
            dv = np.asarray(d, np.float64)
            mass = np.asarray(rho, np.float64) * math.pi / 6.0 * dv ** 3
            if _present(nPar):
                k = min(len(nPar), len(mass))
                mass[:k] *= np.asarray(nPar, np.float64)[:k]
            st.totalMass = float(np.cumsum(mass)[-1])
    if _present(ages):
        al = np.asarray(ages, np.float64).tolist()
        st.ageMin = min(al)
        st.ageMax = max(al)
    return st


# --------------------------------------------------------------------------- #
# filters
# --------------------------------------------------------------------------- #
def filterIndexArray(n: int, fieldValues: Optional[Sequence[float]] = None,
                     fieldMin: Optional[float] = None, fieldMax: Optional[float] = None,
                     everyNth: int = 1, maxCount: Optional[int] = None) -> np.ndarray:
    """``lagrangian_core.filterIndices`` as an int64 array (same indices)."""
    idx = np.arange(n, dtype=np.int64)
    if fieldValues is not None and (fieldMin is not None or fieldMax is not None):
        lo = -math.inf if fieldMin is None else fieldMin
        hi = math.inf if fieldMax is None else fieldMax
        values = np.asarray(fieldValues, np.float64)[:n]
        idx = np.nonzero((lo <= values) & (values <= hi))[0].astype(np.int64)
    if everyNth > 1:
        idx = idx[::everyNth]
    if maxCount is not None and maxCount > 0 and len(idx) > maxCount:
        step = len(idx) / maxCount
        idx = idx[(np.arange(maxCount, dtype=np.int64) * step).astype(np.int64)]
    return idx


def subsetPolyData(pd, idx: np.ndarray):
    """The particles ``idx`` of ``pd`` as a new polydata, as the old per-particle
    loop built it: float32 points (the default ``vtkPoints`` type), one vertex
    per particle, every point array copied with its own array class."""
    from vtkmodules.util.numpy_support import (numpy_to_vtk, numpy_to_vtkIdTypeArray,
                                               vtk_to_numpy)
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

    idx = np.asarray(idx, np.int64)
    k = len(idx)
    out = vtkPolyData()
    pts = vtkPoints()
    src = pd.GetPoints()
    if k and src is not None:
        xyz = vtk_to_numpy(src.GetData()).reshape(-1, 3)[idx].astype(np.float32)
        pts.SetData(numpy_to_vtk(np.ascontiguousarray(xyz), deep=True))
    verts = vtkCellArray()
    if k:
        conn = np.empty(2 * k, dtype=np.int64)
        conn[0::2] = 1
        conn[1::2] = np.arange(k)
        verts.SetCells(k, numpy_to_vtkIdTypeArray(conn, deep=True))
    out.SetPoints(pts)
    out.SetVerts(verts)
    srcData = pd.GetPointData()
    for i in range(srcData.GetNumberOfArrays()):
        arr = srcData.GetArray(i)
        dst = arr.NewInstance()
        dst.SetName(arr.GetName())
        ncomp = arr.GetNumberOfComponents()
        dst.SetNumberOfComponents(ncomp)
        dst.SetNumberOfTuples(k)
        if k:
            values = vtk_to_numpy(arr).reshape(-1, ncomp)[idx]
            vtk_to_numpy(dst).reshape(-1, ncomp)[:] = values
        out.GetPointData().AddArray(dst)
    return out


# --------------------------------------------------------------------------- #
# cache
# --------------------------------------------------------------------------- #
class BoundedCache:
    """A least-recently-used mapping limited by total bytes and by entries.

    ``put`` evicts the oldest entries until both limits hold (the entry just
    put always stays). ``peek`` reads without touching the order, so a worker
    thread may look an entry up while the GUI thread owns the writes."""

    def __init__(self, maxBytes: int, maxEntries: int = CACHE_ENTRIES):
        self.maxBytes = int(maxBytes)
        self.maxEntries = int(maxEntries)
        self._data: 'OrderedDict' = OrderedDict()
        self._sizes: dict = {}
        self.bytes = 0

    def __contains__(self, key) -> bool:
        return key in self._data

    def __len__(self) -> int:
        return len(self._data)

    def keys(self):
        return list(self._data)

    def peek(self, key, default=None):
        return self._data.get(key, default)

    def get(self, key, default=None):
        if key not in self._data:
            return default
        self._data.move_to_end(key)
        return self._data[key]

    def __getitem__(self, key):
        if key not in self._data:
            raise KeyError(key)
        return self.get(key)

    def __setitem__(self, key, value) -> None:
        """``put`` with the size of a numpy-valued CloudData (else 0)."""
        self.put(key, value, cloudBytes(value) if isinstance(value, CloudData) else 0)

    def put(self, key, value, nbytes: int) -> None:
        self.pop(key)
        self._data[key] = value
        self._sizes[key] = int(nbytes)
        self.bytes += int(nbytes)
        while len(self._data) > 1 and (self.bytes > self.maxBytes
                                       or len(self._data) > self.maxEntries):
            old, _ = self._data.popitem(last=False)
            self.bytes -= self._sizes.pop(old, 0)

    def pop(self, key, default=None):
        if key not in self._data:
            return default
        self.bytes -= self._sizes.pop(key, 0)
        return self._data.pop(key)

    def clear(self) -> None:
        self._data.clear()
        self._sizes.clear()
        self.bytes = 0

# -*- coding: utf-8 -*-
"""LagrangianSource & ParticleTracksSource display items (R2-T10..T12).

Reads OpenFOAM lagrangian cloud data (direct ASCII parser in sources.py —
decision of gate R2-T9: the bundled vtkOpenFOAMReader's lagrangian support
is not relied upon; binary clouds raise a clear message telling the user to
write ASCII).

No Qt imports.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from vtkmodules.vtkCommonCore import vtkFloatArray, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkFiltersCore import vtkGlyph3D, vtkMaskPoints
from vtkmodules.vtkFiltersSources import vtkSphereSource
from vtkmodules.vtkIOXML import vtkXMLPolyDataReader
from vtkmodules.vtkIOLegacy import vtkPolyDataReader

from foamflow.base.render.pipeline_item import DisplayItemBase
from foamflow.base.render.sources import CloudData, readCloud, cloudToPolyData
from foamflow.base.render.lagrangian_core import (Frame, Track, CloudStats, computeStats,
                                                  filterIndices, lagrangianTimeDirs,
                                                  discoverAllClouds, stitchTracks)
from foamflow.base.render.filters import TubeConfig, makeTubeFilter

logger = logging.getLogger(__name__)

_TRACK_FIELDS = ('d', 'U', 'T', 'age', 'rho', 'nParticle', 'origId', 'origProcId')


class LagrangianSource(DisplayItemBase):
    """Particles of one cloud at the current time step (R2-T10/T11).

    Display: points or sphere glyphs; size fixed or scaled by diameter;
    color by any particle array; max-count sampling and field filters.
    """

    ITEM_TYPE = 'particles'

    def __init__(self, caseDir: Path, cloudName: str, name: str = ''):
        super().__init__(name or f'particles:{cloudName}')
        self._caseDir = Path(caseDir)
        self._cloudName = cloudName
        self._cache: Dict[float, vtkPolyData] = {}      # per (cloud,time) cache
        self._cloudCache: Dict[float, CloudData] = {}
        self._currentTime: Optional[float] = None
        self._stats: Optional[CloudStats] = None

        # display options (set before build / live)
        self.asSpheres = True
        self.sizeByDiameter = True
        self.sizeScale = 1.0
        self.fixedSize = 0.001
        self.maxCount = 50000
        self.everyNth = 1
        self.filterField: Optional[str] = None
        self.filterMin: Optional[float] = None
        self.filterMax: Optional[float] = None

        self._mask: Optional[vtkMaskPoints] = None
        self._glyph: Optional[vtkGlyph3D] = None

    # ------------------------------------------------------------------ #
    @property
    def cloudName(self) -> str:
        return self._cloudName

    @property
    def stats(self) -> Optional[CloudStats]:
        return self._stats

    def times(self):
        return [t for t, _ in lagrangianTimeDirs(self._caseDir, self._cloudName)]

    @staticmethod
    def discover(caseDir: Path) -> List[str]:
        return discoverAllClouds(caseDir)

    def availableArrays(self) -> List[str]:
        pd = self._polyDataFor(self._currentTime) if self._currentTime is not None else None
        if pd is None:
            return []
        data = pd.GetPointData()
        return [data.GetArrayName(i) for i in range(data.GetNumberOfArrays())]

    # ------------------------------------------------------------------ #
    def _cloudFor(self, timeValue: float) -> CloudData:
        if timeValue not in self._cloudCache:
            dirs = dict((t, d) for t, d in lagrangianTimeDirs(self._caseDir, self._cloudName))
            timeDir = dirs.get(timeValue)
            if timeDir is None and dirs:
                # nearest available time
                timeValue = min(dirs, key=lambda t: abs(t - timeValue))
                timeDir = dirs[timeValue]
            cloud = readCloud(timeDir, self._cloudName,
                              wantedFields=_TRACK_FIELDS) if timeDir else CloudData(self._cloudName)
            self._cloudCache[timeValue] = cloud
        return self._cloudCache[timeValue]

    def _polyDataFor(self, timeValue: float) -> vtkPolyData:
        if timeValue not in self._cache:
            cloud = self._cloudFor(timeValue)
            pd = cloudToPolyData(cloud)
            pd = self._applyFilters(pd, cloud)
            self._cache[timeValue] = pd
            self._stats = computeStats(
                cloud.scalarFields.get('d'),
                rho=cloud.scalarFields.get('rho'),
                ages=cloud.scalarFields.get('age'),
                nParticles=cloud.scalarFields.get('nParticle'),
                count=len(cloud.positions))
        return self._cache[timeValue]

    def _applyFilters(self, pd: vtkPolyData, cloud: CloudData) -> vtkPolyData:
        n = len(cloud.positions)
        fieldValues = None
        if self.filterField:
            fieldValues = cloud.scalarFields.get(self.filterField)
        idx = filterIndices(n, fieldValues=fieldValues, fieldMin=self.filterMin,
                            fieldMax=self.filterMax, everyNth=self.everyNth,
                            maxCount=self.maxCount)
        if len(idx) == n:
            return pd
        out = vtkPolyData()
        pts = vtkPoints()
        verts = vtkCellArray()
        srcData = pd.GetPointData()
        arrays = []
        for i in range(srcData.GetNumberOfArrays()):
            src = srcData.GetArray(i)
            dst = src.NewInstance()
            dst.SetName(src.GetName())
            dst.SetNumberOfComponents(src.GetNumberOfComponents())
            arrays.append((src, dst))
        for newId, i in enumerate(idx):
            pts.InsertNextPoint(pd.GetPoint(i))
            verts.InsertNextCell(1)
            verts.InsertCellPoint(newId)
            for src, dst in arrays:
                dst.InsertNextTuple(src.GetTuple(i))
        out.SetPoints(pts)
        out.SetVerts(verts)
        for _, dst in arrays:
            out.GetPointData().AddArray(dst)
        return out

    def invalidate(self):
        """Drop caches (filters changed)."""
        self._cache.clear()
        if self._built and self._currentTime is not None:
            self.updateTime(self._currentTime)

    # ------------------------------------------------------------------ #
    def _buildSource(self):
        times = self.times()
        self._currentTime = times[-1] if times else 0.0
        pd = self._polyDataFor(self._currentTime)

        self._mask = vtkMaskPoints()
        self._mask.SetInputData(pd)
        self._mask.SetMaximumNumberOfPoints(max(1, self.maxCount))
        self._mask.SetOnRatio(1)

        if self.asSpheres:
            sphere = vtkSphereSource()
            sphere.SetThetaResolution(8)
            sphere.SetPhiResolution(8)
            self._glyph = vtkGlyph3D()
            self._glyph.SetSourceConnection(sphere.GetOutputPort())
            self._glyph.SetInputConnection(self._mask.GetOutputPort())
            if self.sizeByDiameter and pd.GetPointData().GetArray('d') is not None:
                self._glyph.SetInputArrayToProcess(0, 0, 0, 0, 'd')
                self._glyph.SetScaleModeToScaleByScalar()
                self._glyph.SetScaleFactor(self.sizeScale)
            else:
                self._glyph.SetScaleModeToDataScalingOff()
                self._glyph.SetScaleFactor(self.fixedSize * self.sizeScale)
            self._glyph.SetColorModeToColorByScalar()
            return self._glyph.GetOutputPort()
        return self._mask.GetOutputPort()

    def updateTime(self, timeValue: float):
        if not self._built:
            return
        times = self.times()
        if times:
            timeValue = min(times, key=lambda t: abs(t - timeValue))
        self._currentTime = timeValue
        self._mask.SetInputData(self._polyDataFor(timeValue))
        self._mask.Modified()

    def serialize(self) -> dict:
        data = super().serialize()
        data.update({
            'cloudName': self._cloudName,
            'asSpheres': self.asSpheres,
            'sizeByDiameter': self.sizeByDiameter,
            'sizeScale': self.sizeScale,
            'fixedSize': self.fixedSize,
            'maxCount': self.maxCount,
            'everyNth': self.everyNth,
            'filterField': self.filterField or '',
            'filterMin': '' if self.filterMin is None else self.filterMin,
            'filterMax': '' if self.filterMax is None else self.filterMax,
        })
        return data

    def deserialize(self, data: dict):
        super().deserialize(data)
        self.asSpheres = bool(data.get('asSpheres', True))
        self.sizeByDiameter = bool(data.get('sizeByDiameter', True))
        self.sizeScale = float(data.get('sizeScale', 1.0))
        self.fixedSize = float(data.get('fixedSize', 0.001))
        self.maxCount = int(data.get('maxCount', 50000))
        self.everyNth = int(data.get('everyNth', 1))
        self.filterField = data.get('filterField') or None
        self.filterMin = float(data['filterMin']) if data.get('filterMin') not in (None, '') else None
        self.filterMax = float(data['filterMax']) if data.get('filterMax') not in (None, '') else None


class ParticleTracksSource(DisplayItemBase):
    """Particle tracks across time (R2-T12).

    Two data paths:
      1. stitch <time>/lagrangian/<cloud>/positions by (origProcId, origId)
      2. ingest particleTracks function-object output
         (postProcessing/<fo>/particleTracks.vtp|.vtk) when present.
    """

    ITEM_TYPE = 'particleTracks'

    def __init__(self, caseDir: Path, cloudName: str, name: str = ''):
        super().__init__(name or f'tracks:{cloudName}')
        self._caseDir = Path(caseDir)
        self._cloudName = cloudName
        self.style = 'line'                  # 'line' | 'tube'
        self.tubeRadius = 0.002
        self.historyLength = 0               # 0 = full history
        self.colorBy = 'residenceTime'       # or particle field name
        self._tracks: List[Track] = []

    # ------------------------------------------------------------------ #
    @staticmethod
    def findFoTracksFile(caseDir: Path) -> Optional[Path]:
        pp = Path(caseDir) / 'postProcessing'
        if not pp.is_dir():
            return None
        candidates = sorted(pp.rglob('particleTracks.vtp')) + sorted(pp.rglob('particleTracks.vtk'))
        return candidates[-1] if candidates else None

    def _loadFoTracks(self, path: Path) -> vtkPolyData:
        reader = vtkXMLPolyDataReader() if path.suffix == '.vtp' else vtkPolyDataReader()
        reader.SetFileName(str(path))
        reader.Update()
        return reader.GetOutput()

    def _buildFrames(self) -> List[Frame]:
        frames = []
        for t, timeDir in lagrangianTimeDirs(self._caseDir, self._cloudName):
            cloud = readCloud(timeDir, self._cloudName, wantedFields=_TRACK_FIELDS)
            if not cloud.positions:
                continue
            origIds = cloud.labelFields.get('origId', list(range(len(cloud.positions))))
            frames.append(Frame(
                time=t,
                positions=cloud.positions,
                origIds=origIds,
                origProcIds=cloud.labelFields.get('origProcId', []),
                fields={k: v for k, v in cloud.scalarFields.items()}))
        return frames

    def _tracksToPolyData(self) -> vtkPolyData:
        pd = vtkPolyData()
        points = vtkPoints()
        lines = vtkCellArray()

        resArr = vtkFloatArray()
        resArr.SetName('residenceTime')
        timeArr = vtkFloatArray()
        timeArr.SetName('time')
        fieldArrays: Dict[str, vtkFloatArray] = {}

        for track in self._tracks:
            if len(track.positions) < 2:
                continue
            startId = points.GetNumberOfPoints()
            for j, p in enumerate(track.positions):
                points.InsertNextPoint(*p)
                resArr.InsertNextValue(track.times[j] - track.times[0])
                timeArr.InsertNextValue(track.times[j])
                for name, vals in track.fields.items():
                    arr = fieldArrays.get(name)
                    if arr is None:
                        arr = fieldArrays[name] = vtkFloatArray()
                        arr.SetName(name)
                        # backfill for earlier points
                        for _ in range(startId + j):
                            arr.InsertNextValue(0.0)
                    arr.InsertNextValue(float(vals[j]) if j < len(vals) else 0.0)
            n = len(track.positions)
            lines.InsertNextCell(n)
            for j in range(n):
                lines.InsertCellPoint(startId + j)

        pd.SetPoints(points)
        pd.SetLines(lines)
        pd.GetPointData().AddArray(resArr)
        pd.GetPointData().AddArray(timeArr)
        for arr in fieldArrays.values():
            # pad to point count (tracks missing a field)
            while arr.GetNumberOfValues() < points.GetNumberOfPoints():
                arr.InsertNextValue(0.0)
            pd.GetPointData().AddArray(arr)
        return pd

    def rebuild(self) -> vtkPolyData:
        foFile = self.findFoTracksFile(self._caseDir)
        if foFile is not None:
            logger.info('particle tracks from FO output: %s', foFile)
            return self._loadFoTracks(foFile)
        self._tracks = stitchTracks(self._buildFrames(),
                                    historyLength=self.historyLength or None)
        return self._tracksToPolyData()

    def _buildSource(self):
        from vtkmodules.vtkFiltersCore import vtkPassThrough
        self._pass = vtkPassThrough()
        self._pass.SetInputData(self.rebuild())
        if self.style == 'tube':
            tube = makeTubeFilter(TubeConfig(radius=self.tubeRadius))
            tube.SetInputConnection(self._pass.GetOutputPort())
            self._tube = tube
            return tube.GetOutputPort()
        return self._pass.GetOutputPort()

    def updateTime(self, timeValue: float):
        # tracks show full (or windowed) history; history window follows clock
        if not self._built or not self.historyLength:
            return
        self._pass.SetInputData(self.rebuild())
        self._pass.Modified()

    def serialize(self) -> dict:
        data = super().serialize()
        data.update({'cloudName': self._cloudName, 'style': self.style,
                     'tubeRadius': self.tubeRadius,
                     'historyLength': self.historyLength, 'colorBy': self.colorBy})
        return data

    def deserialize(self, data: dict):
        super().deserialize(data)
        self.style = data.get('style', 'line')
        self.tubeRadius = float(data.get('tubeRadius', 0.002))
        self.historyLength = int(data.get('historyLength', 0))
        self.colorBy = data.get('colorBy', 'residenceTime')

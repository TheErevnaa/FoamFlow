# -*- coding: utf-8 -*-
"""LagrangianSource & ParticleTracksSource display items (R2-T10..T12).

Reads OpenFOAM particle clouds through ``sources.readCloud`` (backed by
``particle_io``, W1-D): legacy ``lagrangian/`` and v13 ``Lagrangian/`` clouds,
ASCII and binary, root or merged from ``processor*/``, barycentric positions
converted to xyz through the mesh tet decomposition. Data that cannot be
converted raises ``ParticleFormatError`` (a ValueError) naming the limitation.

Colouring (B-10): each item owns a lookup table whose range follows the
selected array on the current data (vector arrays by magnitude), and exposes a
scalar bar bound to it, so a colour field never maps through the mapper's
default 0..1 range.

No Qt imports.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from vtkmodules.vtkCommonCore import vtkFloatArray, vtkLookupTable, vtkPoints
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
from foamflow.base.render.particle_io import NO_IDS_NOTE, ReadCancelled, processorDirs
from foamflow.base.render import particle_load as _pl
from foamflow.base.render.particle_load import readCloudArrays

logger = logging.getLogger(__name__)

_TRACK_FIELDS = ('d', 'U', 'T', 'age', 'rho', 'nParticle', 'origId', 'origProcId')
_TIME_EPS = 1e-9
#: D-P4: the cloud's written times are listed again after this many seconds,
#: or at once when the case or a processor directory changed.
_TIMES_TTL = 2.0


def _nearest(times: List[float], timeValue: float) -> float:
    return min(times, key=lambda t: abs(t - timeValue))


class _AutoRangeColoring:
    """Mixin: colour by an array through an owned LUT ranged from the data (B-10)."""

    def _initColoring(self):
        self._lut = vtkLookupTable()
        self._lut.SetHueRange(0.667, 0.0)        # blue (min) -> red (max)
        self._lut.SetVectorModeToMagnitude()
        self._lut.SetNumberOfTableValues(256)
        self._lut.Build()
        self._userLut = False
        self._colorName: Optional[str] = None
        self._scalarBar = None
        self._ranged = False                     # the LUT range came from data
        self.colorNote: Optional[str] = None
        self._legendFactor = 1.0                 # legend shows value x factor (d in µm)
        self._legendLut: Optional[vtkLookupTable] = None

    @property
    def lookupTable(self) -> vtkLookupTable:
        return self._lut

    def colorRange(self) -> Optional[Tuple[float, float]]:
        """The range on display, or None while no data has ranged it."""
        if not self._colorName or self.colorNote or not self._ranged:
            return None
        lo, hi = self._lut.GetTableRange()
        return (lo, hi)

    def setColorField(self, arrayName: Optional[str], lookupTable: Optional[vtkLookupTable] = None,
                      useNodeValues: bool = True):
        self._colorName = arrayName or None
        if lookupTable is not None:
            self._lut = lookupTable
            self._userLut = True
            if self._scalarBar is not None:
                self._syncBarLut()
        super().setColorField(arrayName, self._lut, useNodeValues)
        self._refreshRange()

    def _colorData(self) -> Optional[vtkPolyData]:  # overridden
        return None

    def hasLegend(self) -> bool:
        """A colour field is set and is not known to be missing from the data."""
        return bool(self._colorName) and not self.colorNote

    def _refreshRange(self):
        """Range the owned LUT from the current data. A user-supplied LUT keeps its range."""
        self._doRefreshRange()
        if self._scalarBar is not None:
            self._scalarBar.SetVisibility(bool(self.colorRange()))

    def _doRefreshRange(self):
        self.colorNote = None
        self._ranged = self._userLut
        if not self._colorName:
            return
        pd = self._colorData()
        arr = pd.GetPointData().GetArray(self._colorName) if pd is not None else None
        if arr is None:
            if pd is not None and pd.GetNumberOfPoints() > 0:
                self.colorNote = f'colour field "{self._colorName}" is not in this data'
            return
        if self._userLut:
            return
        comp = -1 if arr.GetNumberOfComponents() > 1 else 0
        if arr.GetNumberOfTuples() == 0:
            return
        lo, hi = arr.GetRange(comp)
        self._ranged = True
        if hi <= lo:
            pad = abs(lo) * 1e-6 or 1e-12
            lo, hi = lo - pad, hi + pad
        self._lut.SetTableRange(lo, hi)
        self._lut.Build()
        if self._mapper is not None:
            self._mapper.SetScalarRange(lo, hi)
        if self._scalarBar is not None:
            self._syncBarLut()
            self._scalarBar.Modified()

    def setLegendFactor(self, factor: float):
        """Show the legend in another unit: labels read value x ``factor``
        (1e6 for a diameter in µm). The colours and the data are unchanged."""
        self._legendFactor = float(factor) if factor else 1.0
        if self._scalarBar is not None:
            self._syncBarLut()

    def _syncBarLut(self):
        barLut = self._barLookupTable()
        self._scalarBar.SetLookupTable(barLut)
        from foamflow.base.render import label_format as _lf   # one number rule for every legend; keeps the graphic's
        _lf.dress(self._scalarBar, None if hasattr(self._scalarBar, '_numbers') else _lf.DEFAULT_FORMAT)

    def _barLookupTable(self) -> vtkLookupTable:
        """The LUT the legend reads: the colour LUT itself, or a copy whose
        range is scaled by the legend factor."""
        if self._legendFactor == 1.0:
            return self._lut
        if self._legendLut is None:
            self._legendLut = vtkLookupTable()
        self._legendLut.DeepCopy(self._lut)
        lo, hi = self._lut.GetTableRange()
        self._legendLut.SetTableRange(lo * self._legendFactor, hi * self._legendFactor)
        return self._legendLut

    @property
    def scalarBarActor(self):
        """The scalar bar if ``scalarBar()`` created one, else None (no creation)."""
        return self._scalarBar

    def scalarBar(self):
        """A vtkScalarBarActor bound to this item's LUT (created on first call)."""
        if self._scalarBar is None:
            from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
            bar = vtkScalarBarActor()
            bar.SetOrientationToVertical()
            bar.SetPosition(0.02, 0.15)
            bar.SetWidth(0.07)
            bar.SetHeight(0.6)
            bar.SetNumberOfLabels(5)
            # the numbers are written by _syncBarLut, below
            self._scalarBar = bar
        self._syncBarLut()
        self._scalarBar.SetTitle(self._colorName or '')
        self._scalarBar.SetVisibility(bool(self.colorRange()))
        return self._scalarBar


class LagrangianSource(_AutoRangeColoring, DisplayItemBase):
    """Particles of one cloud at the current time step (R2-T10/T11).

    Display: points or sphere glyphs; size fixed or scaled by diameter;
    color by any particle array; max-count sampling and field filters.
    """

    ITEM_TYPE = 'particles'

    def __init__(self, caseDir: Path, cloudName: str, name: str = ''):
        super().__init__(name or f'particles:{cloudName}')
        self._caseDir = Path(caseDir)
        self._cloudName = cloudName
        # D-P4: bounded least-recently-used caches (they grew without limit)
        self._cache = _pl.BoundedCache(_pl.POLYDATA_CACHE_BYTES)        # time -> drawn polydata
        self._cloudCache = _pl.BoundedCache(_pl.CLOUD_CACHE_BYTES)      # time -> CloudData
        self._statsCache = _pl.BoundedCache(1 << 40, 64 * _pl.CACHE_ENTRIES)  # D-P5: stats per time
        self._currentTime: Optional[float] = None
        self._stats: Optional[CloudStats] = None
        self._initColoring()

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
        # GFX-013: the time the item is built at (the Graphic's time); None = latest
        self.initialTime: Optional[float] = None

        self._mask: Optional[vtkMaskPoints] = None
        self._glyph: Optional[vtkGlyph3D] = None

        # D-P4: off-thread load. ``loader`` is an offthread_jobs.LatestJob set
        # by the view (None: every time step is read at once, on the calling
        # thread). ``onDataApplied`` is called on the GUI thread after a load
        # was put in place (the view renders). Clouds smaller than
        # ``offThreadMinBytes`` on disk are read at once.
        self.loader = None
        self.onDataApplied = None
        self.offThreadMinBytes = _pl.OFFTHREAD_MIN_BYTES
        self._loadingKey = None       # (time, filter options) of the load in flight
        self._loadGen: Optional[int] = None
        self._released = False
        self._shownPd: Optional[vtkPolyData] = None
        self._shownNotes: List[str] = []
        self._timesCache = None       # (directory stamp, expiry, [(time, dir)])

    # ------------------------------------------------------------------ #
    @property
    def cloudName(self) -> str:
        return self._cloudName

    @property
    def stats(self) -> Optional[CloudStats]:
        return self._stats

    @property
    def currentTime(self) -> Optional[float]:
        return self._currentTime

    @property
    def loading(self) -> bool:
        """A time step is being read off the GUI thread (D-P4)."""
        return self._loadingKey is not None

    @property
    def notes(self) -> List[str]:
        """Limitations/provenance of the data on display (reader notes + colour)."""
        out: List[str] = list(self._shownNotes)
        if self.colorNote:
            out.append(self.colorNote)
        return out

    def _timesStamp(self) -> tuple:
        stamp = []
        for d in [self._caseDir] + processorDirs(self._caseDir):
            try:
                stamp.append(d.stat().st_mtime_ns)
            except OSError:
                stamp.append(None)
        return tuple(stamp)

    def _timeDirs(self) -> List[Tuple[float, Path]]:
        """The cloud's written times, listed again when the case or a processor
        directory changed, else at most every ``_TIMES_TTL`` seconds (D-P4: it
        was listed on every time step)."""
        stamp = self._timesStamp()
        now = time.monotonic()
        cached = self._timesCache
        if cached is not None and cached[0] == stamp and now < cached[1]:
            return cached[2]
        dirs = lagrangianTimeDirs(self._caseDir, self._cloudName)
        self._timesCache = (stamp, now + _TIMES_TTL, dirs)
        return dirs

    def times(self):
        return [t for t, _ in self._timeDirs()]

    @staticmethod
    def discover(caseDir: Path) -> List[str]:
        return discoverAllClouds(caseDir)

    def availableArrays(self) -> List[str]:
        if self.loader is None and self._currentTime is not None:
            pd = self._polyDataFor(self._currentTime)
        else:
            pd = self._shownPd
        if pd is None:
            return []
        data = pd.GetPointData()
        return [data.GetArrayName(i) for i in range(data.GetNumberOfArrays())]

    # ------------------------------------------------------------------ #
    def _timeDirFor(self, timeValue: float):
        """(time, directory) of ``timeValue``, else of the nearest written time."""
        dirs = dict(self._timeDirs())
        timeDir = dirs.get(timeValue)
        if timeDir is None and dirs:
            timeValue = _nearest(list(dirs), timeValue)
            timeDir = dirs[timeValue]
        return timeValue, timeDir

    def _cloudFor(self, timeValue: float) -> CloudData:
        cloud = self._cloudCache.get(timeValue)
        if cloud is None:
            timeValue, timeDir = self._timeDirFor(timeValue)
            cloud = self._cloudCache.get(timeValue)
            if cloud is not None and _filterFieldUnread(cloud, self.filterField):
                cloud = None             # FA-A58-1: the filter field is read with the cloud
            if cloud is None:
                cloud = (readCloudArrays(timeDir, self._cloudName,
                                         wantedFields=_wantedFields(self.filterField))
                         if timeDir else _pl.emptyCloud(self._cloudName))
                _markFilterFieldRead(cloud, self.filterField)
                self._cloudCache.put(timeValue, cloud, _pl.cloudBytes(cloud))
        return cloud

    def _polyDataFor(self, timeValue: float) -> vtkPolyData:
        pd = self._cache.get(timeValue)
        if pd is None:
            cloud = self._cloudFor(timeValue)
            pd = self._applyFilters(cloudToPolyData(cloud), cloud)
            self._cache.put(timeValue, pd, _pl.polyDataBytes(pd))
        # D-P5: the stats belong to the time asked for, also on a cache hit
        # (they were computed only on a miss, so a repeat view kept the stats
        # of the last time read). Cached per time; the filters do not change them.
        stats = self._statsCache.get(timeValue)
        if stats is None:
            stats = _pl.cloudStats(self._cloudFor(timeValue))
            self._statsCache.put(timeValue, stats, 0)
        self._stats = stats
        return pd

    def _colorData(self) -> Optional[vtkPolyData]:
        if self._currentTime is None:
            return None
        return self._shownPd

    def _filterOptions(self) -> tuple:
        return (self.filterField, self.filterMin, self.filterMax, self.everyNth, self.maxCount)

    @staticmethod
    def _filtered(pd: vtkPolyData, cloud: CloudData, options: tuple) -> vtkPolyData:
        """The max-count / every-Nth / range filter, in numpy (D-P4). Touches
        no state of the item, so it runs in the load job too."""
        field, lo, hi, everyNth, maxCount = options
        n = len(cloud.positions)
        fieldValues = _filterValues(cloud, field)      # FA-A58-1: vectors by magnitude, labels
        idx = _pl.filterIndexArray(n, fieldValues=fieldValues, fieldMin=lo, fieldMax=hi,
                                   everyNth=everyNth, maxCount=maxCount)
        if len(idx) == n:
            return pd
        return _pl.subsetPolyData(pd, idx)

    def _applyFilters(self, pd: vtkPolyData, cloud: CloudData) -> vtkPolyData:
        return self._filtered(pd, cloud, self._filterOptions())

    def invalidate(self):
        """Drop caches (filters changed)."""
        self._cache.clear()
        if self._built and self._currentTime is not None:
            self.updateTime(self._currentTime)

    # ------------------------------------------------------------------ #
    def _startTime(self) -> float:
        times = self.times()
        if not times:
            return 0.0
        if self.initialTime is not None:
            return _nearest(times, float(self.initialTime))
        return times[-1]

    def _configureGlyph(self, pd: Optional[vtkPolyData]) -> None:
        """Size the spheres by diameter when the data has ``d``."""
        if self._glyph is None:
            return
        if (self.sizeByDiameter and pd is not None
                and pd.GetPointData().GetArray('d') is not None):
            self._glyph.SetInputArrayToProcess(0, 0, 0, 0, 'd')
            self._glyph.SetScaleModeToScaleByScalar()
            self._glyph.SetScaleFactor(self.sizeScale)
        else:
            self._glyph.SetScaleModeToDataScalingOff()
            self._glyph.SetScaleFactor(self.fixedSize * self.sizeScale)

    def _buildSource(self):
        start = self._startTime()
        self._mask = vtkMaskPoints()
        self._mask.SetInputData(_emptyCloudPolyData())
        self._mask.SetMaximumNumberOfPoints(max(1, self.maxCount))
        self._mask.SetOnRatio(1)

        if self.asSpheres:
            sphere = vtkSphereSource()
            sphere.SetThetaResolution(8)
            sphere.SetPhiResolution(8)
            self._glyph = vtkGlyph3D()
            self._glyph.SetSourceConnection(sphere.GetOutputPort())
            self._glyph.SetInputConnection(self._mask.GetOutputPort())
            self._glyph.SetColorModeToColorByScalar()
        self._currentTime = start
        self._requestTime(start)
        if self._glyph is not None:
            return self._glyph.GetOutputPort()
        return self._mask.GetOutputPort()

    def updateTime(self, timeValue: float):
        if not self._built:
            return
        times = self.times()
        if times:
            timeValue = _nearest(times, timeValue)
        self._requestTime(timeValue)

    def _requestTime(self, timeValue: float) -> None:
        if self._loadOffThread(timeValue):
            return
        self._dropLoad()
        # D-P5: read first; a read error must not leave the new time set over
        # the previous time's particles (the caller clears the view).
        pd = self._polyDataFor(timeValue)
        self._show(timeValue, pd)

    def _show(self, timeValue: float, pd: vtkPolyData) -> None:
        """Put the data of ``timeValue`` on display (GUI thread)."""
        self._currentTime = timeValue
        self._shownPd = pd
        cloud = self._cloudCache.peek(timeValue)
        self._shownNotes = list(cloud.notes) if cloud is not None else []
        if cloud is not None and self.filterField and len(cloud.positions)                 and _filterValues(cloud, self.filterField) is None:
            self._shownNotes.append(f'Filter field "{self.filterField}" is not in the cloud '
                                    f'at this time; no particle is hidden by it')
        self._configureGlyph(pd)
        self._mask.SetInputData(pd)
        self._mask.Modified()
        self._refreshRange()

    # ---- D-P4: off-thread load ---------------------------------------- #
    def release(self) -> None:
        """The item is replaced or removed: drop the load in flight."""
        self._released = True
        self._dropLoad()

    def _dropLoad(self) -> None:
        if self._loadingKey is None:
            return
        self._loadingKey = None
        self._loadGen = None
        if self.loader is not None:
            self.loader.supersede()

    def _loadOffThread(self, timeValue: float) -> bool:
        """Start reading ``timeValue`` in the load job; False when it is read
        at once (no loader, already cached, or a small cloud)."""
        loader = self.loader
        if loader is None or self._released:
            return False
        options = self._filterOptions()
        key = (timeValue, options)
        if self._loadingKey == key and loader.pending:
            self.noDataNote = f'Loading particles at t={float(timeValue):g}...'
            return True                 # already on its way
        if timeValue in self._cache and timeValue in self._statsCache:
            return False
        tv, timeDir = self._timeDirFor(timeValue)
        cloud = self._cloudCache.peek(tv)
        if cloud is not None and _filterFieldUnread(cloud, self.filterField):
            cloud = None                 # FA-A58-1: re-read with the filter field
        size = (_pl.cloudBytes(cloud) if cloud is not None
                else _pl.cloudFileBytes(timeDir, self._cloudName))
        if size < self.offThreadMinBytes:
            return False

        name = self._cloudName
        gen = loader.generation + 1     # submit() supersedes: the request's generation

        def cancelled() -> bool:
            return loader.generation != gen or self._released

        def compute():
            # worker thread: no item state is read or written here
            try:
                data = cloud
                if data is None:
                    data = (readCloudArrays(timeDir, name, wantedFields=_wantedFields(options[0]),
                                            cancelled=cancelled)
                            if timeDir else _pl.emptyCloud(name))
                    _markFilterFieldRead(data, options[0])
                if cancelled():
                    return None
                pd = LagrangianSource._filtered(cloudToPolyData(data), data, options)
                return ('ok', data, pd, _pl.cloudStats(data))
            except ReadCancelled:
                return None
            except Exception as exc:  # noqa: BLE001 - shown in the viewport by _applyLoad
                return ('error', exc)

        def apply(result) -> None:
            self._applyLoad(gen, timeValue, tv, result)

        self._loadingKey = key
        self._loadGen = gen
        self.noDataNote = f'Loading particles at t={float(timeValue):g}...'
        task = loader.submit(compute, apply)
        if loader.generation != gen:    # never expected: keep the note honest
            logger.warning('particle load generation %s != %s', loader.generation, gen)
            self._loadGen = gen = loader.generation
        task.add_done_callback(lambda _t, g=gen: self._loadEnded(g))
        return True

    def _loadEnded(self, gen: int) -> None:
        """The job ended without applying (cancelled with the project)."""
        if self._loadGen == gen:
            self._loadingKey = None
            self._loadGen = None

    def _applyLoad(self, gen: int, timeValue: float, cloudTime: float, result) -> None:
        """GUI thread: put a finished load in place, or show why it failed."""
        if self._loadGen != gen or self._released:
            return
        self._loadingKey = None
        self._loadGen = None
        if result is None:
            return
        if result[0] == 'error':
            exc = result[1]
            logger.warning('Could not read particles of cloud %s at t=%g',
                           self._cloudName, float(timeValue), exc_info=exc)
            _lagrangianShowNothing(self, timeValue, _readErrorNote(self, timeValue, exc))
        else:
            _, cloud, pd, stats = result
            if cloudTime not in self._cloudCache:
                self._cloudCache.put(cloudTime, cloud, _pl.cloudBytes(cloud))
            self._cache.put(timeValue, pd, _pl.polyDataBytes(pd))
            self._statsCache.put(timeValue, stats, 0)
            self._stats = stats
            self.noDataNote = None
            self._show(timeValue, pd)
        self._syncNotice()
        callback = self.onDataApplied
        if callback is not None:
            try:
                callback()
            except Exception:  # noqa: BLE001 - a redraw failure must not lose the load
                logger.warning('particle redraw after load failed', exc_info=True)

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


_NUM = re.compile(r'^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$')


class ParticleTracksSource(_AutoRangeColoring, DisplayItemBase):
    """Particle tracks across time (R2-T12).

    Two data paths:
      1. stitch the cloud's time dirs by (origProcId, origId), up to the
         current time, keeping the last ``historyLength`` samples;
      2. a particleTracks function-object output
         (postProcessing/**/particleTracks.vtp|.vtk) that belongs to THIS
         cloud (B-14). It is used when stitching is impossible (no ids) or no
         history window is set; a history window is never silently dropped.
    ``source`` records which path was taken and ``notes`` why.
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
        self.currentTime: Optional[float] = None   # GFX-013: tracks up to this time
        self._tracks: List[Track] = []
        self._frameCache: Dict[float, CloudData] = {}
        self._pd: Optional[vtkPolyData] = None
        self._frameCount = -1
        self.source = 'none'                 # 'stitched' | 'functionObject' | 'none'
        self.notes: List[str] = []
        self._initColoring()

    # ------------------------------------------------------------------ #
    @staticmethod
    def _timeKey(rel: Path) -> float:
        nums = [float(p) for p in rel.parts[:-1] if _NUM.match(p)]
        return nums[-1] if nums else float('-inf')

    @staticmethod
    def findFoTracksFile(caseDir: Path, cloudName: Optional[str] = None) -> Optional[Path]:
        """The latest particleTracks VTK output of ``cloudName`` (B-14).

        A candidate belongs to the cloud when a directory of its path under
        ``postProcessing`` is the cloud name or ``<cloud>Tracks``. A file that
        names no cloud is accepted only when the case has a single cloud.
        Candidates are ordered by their numeric time directory, not lexically.
        """
        pp = Path(caseDir) / 'postProcessing'
        if not pp.is_dir():
            return None
        candidates = list(pp.rglob('particleTracks.vtp')) + list(pp.rglob('particleTracks.vtk'))
        if not candidates:
            return None
        if cloudName:
            own = {cloudName, f'{cloudName}Tracks'}
            clouds = set(discoverAllClouds(caseDir))
            others = set()
            for c in clouds - {cloudName}:
                others.update({c, f'{c}Tracks'})
            matched, unnamed = [], []
            for c in candidates:
                parts = set(c.relative_to(pp).parts[:-1])
                if parts & own:
                    matched.append(c)
                elif not parts & others:
                    unnamed.append(c)
            if not matched and len(clouds - {cloudName}) == 0:
                matched = unnamed
            candidates = matched
        if not candidates:
            return None
        candidates.sort(key=lambda c: (ParticleTracksSource._timeKey(c.relative_to(pp)),
                                       c.suffix == '.vtp', str(c)))
        return candidates[-1]

    def _loadFoTracks(self, path: Path) -> vtkPolyData:
        reader = vtkXMLPolyDataReader() if path.suffix == '.vtp' else vtkPolyDataReader()
        reader.SetFileName(str(path))
        reader.Update()
        return reader.GetOutput()

    def _frameTimes(self) -> List[Tuple[float, Path]]:
        dirs = lagrangianTimeDirs(self._caseDir, self._cloudName)
        if self.currentTime is not None:
            limit = float(self.currentTime) + _TIME_EPS * max(1.0, abs(float(self.currentTime)))
            dirs = [(t, d) for t, d in dirs if t <= limit]
        return dirs

    def _buildFrames(self) -> List[Frame]:
        """Frames up to ``currentTime``. Returns [] when the cloud carries no
        particle ids: positions are never stitched by array index."""
        frames = []
        hasIds = True
        for t, timeDir in self._frameTimes():
            cloud = self._frameCache.get(t)
            if cloud is None:
                cloud = self._frameCache[t] = readCloud(timeDir, self._cloudName,
                                                        wantedFields=_TRACK_FIELDS)
            for note in cloud.notes:
                if note not in self.notes:
                    self.notes.append(note)
            if len(cloud.positions) == 0:
                continue
            if not cloud.hasIds:
                hasIds = False
                continue
            frames.append(Frame(
                time=t,
                positions=cloud.positions,
                origIds=cloud.labelFields['origId'],
                origProcIds=cloud.labelFields.get('origProcId', []),
                fields={k: v for k, v in cloud.scalarFields.items()}))
        if not hasIds:
            if NO_IDS_NOTE not in self.notes:
                self.notes.append(NO_IDS_NOTE
                                  if any(c.family == 'v13' for c in self._frameCache.values())
                                  else 'the cloud has no origId field: tracks cannot be '
                                       'stitched by particle id')
            return []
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
        self.notes = []
        frames = self._buildFrames()
        self._frameCount = len(self._frameTimes())
        foFile = self.findFoTracksFile(self._caseDir, self._cloudName)
        if frames and (self.historyLength > 0 or foFile is None):
            if foFile is not None:
                self.notes.append(f'history length {self.historyLength} applied: tracks '
                                  f'stitched from the cloud, {foFile.name} not used')
            self.source = 'stitched'
            self._tracks = stitchTracks(frames, historyLength=self.historyLength or None)
            self._pd = self._tracksToPolyData()
        elif foFile is not None:
            logger.info('particle tracks from FO output: %s', foFile)
            self.source = 'functionObject'
            self.notes.append(f'tracks from function-object output {foFile}')
            if self.historyLength > 0:
                self.notes.append('history length is not applied to function-object tracks')
            self._tracks = []
            self._pd = self._loadFoTracks(foFile)
        else:
            self.source = 'none'
            self._tracks = []
            self._pd = self._tracksToPolyData()
        return self._pd

    def _colorData(self) -> Optional[vtkPolyData]:
        return self._pd

    def availableArrays(self) -> List[str]:
        """Arrays the tracks carry now or will carry once they have two frames."""
        names = ['residenceTime', 'time']
        pd = self._pd
        if pd is not None:
            data = pd.GetPointData()
            names += [data.GetArrayName(i) for i in range(data.GetNumberOfArrays())]
        if self.source != 'functionObject':
            for cloud in self._frameCache.values():
                names += list(cloud.scalarFields)
        return list(dict.fromkeys(n for n in names if n))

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
        """Tracks grow with the clock: rebuilt when the set of frames up to
        ``timeValue`` changes (frames are cached, so this re-reads nothing)."""
        if not self._built:
            return
        self.currentTime = float(timeValue)
        if self.source == 'functionObject' and self.historyLength <= 0:
            return
        if len(self._frameTimes()) == self._frameCount:
            return
        self._pass.SetInputData(self.rebuild())
        self._pass.Modified()
        self._refreshRange()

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


# --------------------------------------------------------------------------- #
# W4-GFX-D15: the OpenFOAM 13 particleTracks output was never found.
#
# v13 records tracks with the ``particleTracks`` cloud function (a cloud
# ``<cloud>Tracks`` in the time directories) and writes the VTK with the
# ``particleTracks`` UTILITY: ``<case>/VTK/tracks.vtk`` (setWriter vtk, set name
# "tracks"; applications/utilities/postProcessing/lagrangian/particleTracks),
# for the cloud named by ``system/particleTracksDict`` ``cloudName``.  The
# lookup above searched only ``postProcessing/**/particleTracks.vt[kp]``, which
# no v13 tool writes.  A postProcessing candidate still wins; otherwise
# VTK/tracks.vtk is taken when particleTracksDict names this cloud or
# ``<cloud>Tracks`` (or, with no cloud asked for / a single-cloud case, when
# the dict is absent).  Appended at the end so no earlier line moves.
# --------------------------------------------------------------------------- #
V13_TRACKS_FILE = ('VTK', 'tracks.vtk')
_TRACKS_DICT_CLOUD = re.compile(r'^\s*cloudName\s+([^\s;]+)\s*;', re.M)


def v13TracksFile(caseDir: Path, cloudName: Optional[str] = None) -> Optional[Path]:
    """``<case>/VTK/tracks.vtk`` when it belongs to ``cloudName`` (D15)."""
    path = Path(caseDir).joinpath(*V13_TRACKS_FILE)
    if not path.is_file():
        return None
    if not cloudName:
        return path
    dictPath = Path(caseDir) / 'system' / 'particleTracksDict'
    if dictPath.is_file():
        text = re.sub(r'//[^\n]*', '', dictPath.read_text(encoding='utf-8', errors='replace'))
        m = _TRACKS_DICT_CLOUD.search(text)
        return path if m and m.group(1) in (cloudName, f'{cloudName}Tracks') else None
    return path if set(discoverAllClouds(caseDir)) <= {cloudName} else None


_findFoTracksFilePostProcessing = ParticleTracksSource.findFoTracksFile


def _findFoTracksFile(caseDir: Path, cloudName: Optional[str] = None) -> Optional[Path]:
    return (_findFoTracksFilePostProcessing(caseDir, cloudName)
            or v13TracksFile(caseDir, cloudName))


_findFoTracksFile.__doc__ = ((ParticleTracksSource.findFoTracksFile.__doc__ or '')
                             + "\n        D15: else OpenFOAM 13's VTK/tracks.vtk (``v13TracksFile``).\n")
ParticleTracksSource.findFoTracksFile = staticmethod(_findFoTracksFile)

# --------------------------------------------------------------------------- #
# fx3 (P-A5C-6, P-A5C-5): particles are visible, move with the clock, and a
# clock time without cloud data draws nothing with a notice.
#
# P-A5C-6: sphere glyphs are sized by the physical diameter (5e-6..3e-4 m),
# far below one pixel on a metre-sized domain, and the cloud lies inside the
# closed boundary surface, so the opaque surface hid it: 27 moving particles
# changed 0-5 pixels.  Every particle is now also drawn as a round point of
# PARTICLE_POINT_PIXELS screen pixels (true-size spheres still draw when they
# are bigger), and particle/track fragments are written at a compressed depth
# (gl_FragDepth = z * PARTICLE_DEPTH_SCALE) so they draw over surfaces while
# keeping their own front-to-back order.
#
# P-A5C-5: ``updateTime`` snapped any clock time to the nearest written cloud
# time, so the clock at t=0 (no 0/lagrangian) silently drew t=0.0025.  A clock
# time that matches no written cloud time now draws nothing and shows
# ``noDataNote`` on the item's ``noticeActor`` (the results API refuses such a
# time the same way, GFX-16).  Appended at the end so no earlier line moves.
# --------------------------------------------------------------------------- #
PARTICLE_POINT_PIXELS = 6.0
PARTICLE_DEPTH_SCALE = 1e-3
_ON_TOP_FS = ('//VTK::Depth::Impl\n'
              '  gl_FragDepth = gl_FragCoord.z * {:.6g};\n'.format(PARTICLE_DEPTH_SCALE))


def drawOnTop(actor) -> None:
    """Draw ``actor`` over surfaces, keeping depth order among such actors."""
    # the OpenGL2 factory overrides must be registered before the actor makes
    # its shader property (without them the property is not an OpenGL one)
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
    sp = actor.GetShaderProperty()
    if sp is None or not hasattr(sp, 'AddFragmentShaderReplacement'):
        return
    sp.AddFragmentShaderReplacement(
        '//VTK::Depth::Impl', True, _ON_TOP_FS, False)


def roundPoints(actor, renderer) -> None:
    """Draw the points of ``actor`` round (RG-104). The part of a point's square outside its circle is dropped in the
    fragment shader, which works on every driver; triangles and lines are untouched (there the varying is the
    fragment's own place)."""
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
    sp = actor.GetShaderProperty()
    if sp is None or not hasattr(sp, 'AddFragmentShaderReplacement'):
        return
    dec, impl, depth = '//VTK::PositionVC::Dec', '//VTK::PositionVC::Impl', '//VTK::Depth::Impl'
    sp.AddVertexShaderReplacement(dec, True, dec + '\nout vec4 pointCentre;\n', False)
    sp.AddVertexShaderReplacement(impl, True, impl + '\n  pointCentre = gl_Position;\n', False)
    sp.AddFragmentShaderReplacement(dec, True, dec + '\nin vec4 pointCentre;\n', False)
    sp.AddFragmentShaderReplacement(depth, True, (
        '  if (length(gl_FragCoord.xy - pointView.xy - (pointCentre.xy / pointCentre.w * 0.5 + 0.5) * pointView.zw)'
        ' > pointRadius) { discard; }\n') + _ON_TOP_FS, False)
    uniforms = sp.GetFragmentCustomUniforms()

    def follow(ren, _event):
        if not ren.HasViewProp(actor):              # taken off the view: nothing to follow any more
            ren.RemoveObserver(tag)
            return
        w, h, x, y = ([0] for _ in range(4))
        ren.GetTiledSizeAndOrigin(w, h, x, y)
        uniforms.SetUniform4f('pointView', [float(v[0]) for v in (x, y, w, h)])
        uniforms.SetUniformf('pointRadius', actor.GetProperty().GetPointSize() / 2)
    tag = renderer.AddObserver('StartEvent', follow)


def _isWrittenTime(times: List[float], timeValue: float) -> Optional[float]:
    for t in times:
        if abs(t - timeValue) <= _TIME_EPS * max(1.0, abs(timeValue)):
            return t
    return None


_lagrangianBuildSourceBase = LagrangianSource._buildSource
_lagrangianBuildBase = LagrangianSource.build
_lagrangianUpdateTimeNearest = LagrangianSource.updateTime
_lagrangianNotesBase = LagrangianSource.notes


def _lagrangianBuildSource(self):
    port = _lagrangianBuildSourceBase(self)
    # every kept particle is a vertex (vtkMaskPoints emits none by default,
    # so the points representation drew nothing at all)
    self._mask.GenerateVerticesOn()
    self._mask.SingleVertexPerCellOn()
    if self._glyph is None:
        return port
    from vtkmodules.vtkFiltersCore import vtkAppendPolyData
    self._append = vtkAppendPolyData()
    self._append.AddInputConnection(port)
    self._append.AddInputConnection(self._mask.GetOutputPort())
    return self._append.GetOutputPort()


def _lagrangianBuild(self):
    if self._built:
        return
    _lagrangianBuildBase(self)
    for actor in self._actors:
        prop = actor.GetProperty()
        prop.SetPointSize(PARTICLE_POINT_PIXELS)
        # square GL points, not point-sprite spheres: VTK 9.5.2 draws NO fragment for
        # RenderPointsAsSpheres on the AMD Radeon compatibility-profile driver (plain-VTK repro),
        # which left every particle invisible; roundPoints cuts the 6 px square to a disc instead.
        prop.RenderPointsAsSpheresOff()
        drawOnTop(actor)
    if self.initialTime is not None:
        self.updateTime(float(self.initialTime))


def _emptyCloudPolyData() -> vtkPolyData:
    pd = vtkPolyData()
    pd.SetPoints(vtkPoints())
    pd.SetVerts(vtkCellArray())
    return pd


def _lagrangianUpdateTime(self, timeValue: float):
    if not self._built:
        return
    times = self.times()
    written = _isWrittenTime(times, float(timeValue)) if times else None
    if times and written is None:
        _lagrangianShowNothing(
            self, timeValue,
            f'No particle data for cloud "{self._cloudName}" at t={float(timeValue):g} s; '
            f'its saved times run from {times[0]:g} to {times[-1]:g} s')
    else:
        self.noDataNote = None
        try:
            _lagrangianUpdateTimeNearest(self, written if written is not None else timeValue)
        except Exception as exc:  # noqa: BLE001 - any reader failure; shown in the viewport
            # D-P5: a time step that cannot be read draws nothing under the new
            # time label and says why, instead of keeping the previous
            # time's particles on screen.
            logger.warning('Could not read particles of cloud %s at t=%g',
                           self._cloudName, float(timeValue), exc_info=True)
            _lagrangianShowNothing(
                self, written if written is not None else timeValue,
                _readErrorNote(self, timeValue, exc))
    self._syncNotice()


def _readErrorNote(self, timeValue: float, exc: BaseException) -> str:
    reason = str(exc).strip() or type(exc).__name__
    if len(reason) > 160:
        reason = reason[:157] + '...'
    return (f'Could not read particles of cloud "{self._cloudName}" '
            f'at t={float(timeValue):g}: {reason}')


def _lagrangianShowNothing(self, timeValue: float, note: str) -> None:
    """Draw no particles at ``timeValue`` and show ``note`` in the viewport."""
    self._dropLoad()
    self._currentTime = float(timeValue)
    self._stats = computeStats(None, count=0)
    self.noDataNote = note
    empty = _emptyCloudPolyData()
    self._shownPd = empty
    self._shownNotes = []
    self._mask.SetInputData(empty)
    self._mask.Modified()
    self._refreshRange()


def _lagrangianNotes(self) -> List[str]:
    out = list(_lagrangianNotesBase.fget(self))
    if getattr(self, 'noDataNote', None):
        out.insert(0, self.noDataNote)
    return out


def _noticeActor(self):
    """A 2D text actor that shows ``noDataNote`` (hidden while data is drawn)."""
    if getattr(self, '_notice', None) is None:
        from vtkmodules.vtkRenderingCore import vtkTextActor
        actor = vtkTextActor()
        actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
        actor.SetPosition(0.5, 0.94)
        tp = actor.GetTextProperty()
        tp.SetJustificationToCentered()
        tp.SetVerticalJustificationToTop()
        tp.SetFontSize(16)
        tp.SetColor(1.0, 0.85, 0.2)
        tp.SetBackgroundColor(0.0, 0.0, 0.0)
        tp.SetBackgroundOpacity(0.6)
        self._notice = actor
    self._syncNotice()
    return self._notice


def _syncNotice(self):
    note = getattr(self, 'noDataNote', None)
    if self.onNotice is not None:       # RG-103: the window shows it as one of its own notices
        self.onNotice(note if self._visible else None, bool(self.loading))
    actor = getattr(self, '_notice', None)
    if actor is None:
        return
    actor.SetInput(note or '')
    actor.SetVisibility(bool(note) and self._visible)


LagrangianSource.noDataNote = None
LagrangianSource._notice = None
LagrangianSource.onNotice = None      # callable(text or None, loading)
LagrangianSource._append = None
LagrangianSource._buildSource = _lagrangianBuildSource
LagrangianSource.build = _lagrangianBuild
LagrangianSource.updateTime = _lagrangianUpdateTime
LagrangianSource.notes = property(_lagrangianNotes, doc=_lagrangianNotesBase.__doc__)
LagrangianSource.noticeActor = _noticeActor
LagrangianSource._syncNotice = _syncNotice

_tracksBuildBase = ParticleTracksSource.build


def _tracksBuild(self):
    if self._built:
        return
    _tracksBuildBase(self)
    for actor in self._actors:
        drawOnTop(actor)


ParticleTracksSource.build = _tracksBuild


# --------------------------------------------------------------------------- #
# FA-A58-1: the particle filter reads the field it names.  The cloud reader
# loads the filter field with the track fields; a vector field filters by its
# magnitude (`U` or `mag(U)`), a label field by its value.
# --------------------------------------------------------------------------- #
def _filterFieldName(field) -> str:
    name = (field or '').strip()
    match = re.fullmatch(r'mag\((\w+)\)', name)
    return match.group(1) if match else name


def _wantedFields(field) -> tuple:
    name = _filterFieldName(field)
    return _TRACK_FIELDS + ((name,) if name and name not in _TRACK_FIELDS else ())


def _filterValues(cloud, field):
    """The values the filter compares, or None (no filter field, or not in the cloud)."""
    import numpy as np
    name = _filterFieldName(field)
    if not name or cloud is None:
        return None
    if name in cloud.scalarFields:
        return cloud.scalarFields[name]
    if name in cloud.vectorFields:
        return np.linalg.norm(np.asarray(cloud.vectorFields[name], np.float64).reshape(-1, 3), axis=1)
    if name in cloud.labelFields:
        return np.asarray(cloud.labelFields[name], np.float64)
    return None


def _markFilterFieldRead(cloud, field) -> None:
    name = _filterFieldName(field)
    if cloud is not None and name:
        tried = set(getattr(cloud, 'filterFieldsRead', ()) or ())
        tried.add(name)
        try:
            cloud.filterFieldsRead = tried
        except AttributeError:
            pass


def _filterFieldUnread(cloud, field) -> bool:
    """True when the cached cloud was read without the filter field asked for now."""
    name = _filterFieldName(field)
    if not name or name in _TRACK_FIELDS or _filterValues(cloud, field) is not None:
        return False
    return name not in (getattr(cloud, 'filterFieldsRead', ()) or ())


# FF-0805: the dpm graphic's colour-map options reach the particle and track
# colouring.  After the data ranged the owned table, the data range is kept
# (``_dataRange``) and the item's ``afterColorRange`` hook (set by
# particles_panel from the graphic, colormap_scalar_rules.dressParticleItem)
# applies the options again: every clock step re-ranges, then re-dresses.
_doRefreshRangeBeforeFF0805 = _AutoRangeColoring._doRefreshRange


def _doRefreshRangeDressed(self):
    _doRefreshRangeBeforeFF0805(self)
    if not self._ranged or self._userLut:
        return
    self._dataRange = tuple(self._lut.GetTableRange()[:2])
    hook = getattr(self, 'afterColorRange', None)
    if hook is not None:
        hook(self)


_AutoRangeColoring._doRefreshRange = _doRefreshRangeDressed

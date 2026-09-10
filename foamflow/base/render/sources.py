# -*- coding: utf-8 -*-
"""Sources for the Results pipeline: seeds, streamline tracer,
postProcessing/sets VTK files, and Lagrangian (particle) clouds.

No Qt imports.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import List, Optional, Tuple

from vtkmodules.vtkCommonCore import vtkPoints, vtkFloatArray, vtkIdTypeArray
from vtkmodules.vtkCommonDataModel import vtkPolyData, vtkCellArray
from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
from vtkmodules.vtkFiltersCore import vtkAppendPolyData
from vtkmodules.vtkIOLegacy import vtkPolyDataReader

from foamflow.base.render.pipeline_item import DisplayItemBase

logger = logging.getLogger(__name__)


# ====================================================================== #
# Seed sources (G-P1)
# ====================================================================== #
class SeedType(Enum):
    POINT = 'point'
    LINE = 'line'            # rake: N points between two ends
    CIRCLE = 'circle'
    PLANE_GRID = 'planeGrid'
    SPHERE_CLOUD = 'sphereCloud'
    POLYDATA = 'polyData'    # patch faces / scaffold: sample provided surface


@dataclass
class SeedConfig:
    seedType: SeedType = SeedType.POINT
    point1: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    point2: Tuple[float, float, float] = (1.0, 0.0, 0.0)   # line end / plane v1
    normal: Tuple[float, float, float] = (0.0, 0.0, 1.0)
    radius: float = 0.1
    count: int = 20            # line N / circle N / sphere N
    nx: int = 10               # plane grid
    ny: int = 10
    polyData: Optional[vtkPolyData] = None   # for POLYDATA sampling
    maxPolyDataPoints: int = 200


def _orthonormalBasis(n):
    nx, ny, nz = n
    norm = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    n = (nx / norm, ny / norm, nz / norm)
    # pick any vector not parallel to n
    a = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = (n[1] * a[2] - n[2] * a[1], n[2] * a[0] - n[0] * a[2], n[0] * a[1] - n[1] * a[0])
    un = math.sqrt(sum(c * c for c in u)) or 1.0
    u = tuple(c / un for c in u)
    v = (n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0])
    return u, v, n


def makeSeedPoints(cfg: SeedConfig) -> vtkPolyData:
    """Generate seed points as vtkPolyData (verts) from a SeedConfig."""
    points = vtkPoints()

    if cfg.seedType == SeedType.POINT:
        points.InsertNextPoint(*cfg.point1)

    elif cfg.seedType == SeedType.LINE:
        n = max(2, int(cfg.count))
        p1, p2 = cfg.point1, cfg.point2
        for i in range(n):
            t = i / (n - 1)
            points.InsertNextPoint(p1[0] + t * (p2[0] - p1[0]),
                                   p1[1] + t * (p2[1] - p1[1]),
                                   p1[2] + t * (p2[2] - p1[2]))

    elif cfg.seedType == SeedType.CIRCLE:
        u, v, _ = _orthonormalBasis(cfg.normal)
        n = max(3, int(cfg.count))
        c = cfg.point1
        for i in range(n):
            a = 2.0 * math.pi * i / n
            points.InsertNextPoint(
                c[0] + cfg.radius * (math.cos(a) * u[0] + math.sin(a) * v[0]),
                c[1] + cfg.radius * (math.cos(a) * u[1] + math.sin(a) * v[1]),
                c[2] + cfg.radius * (math.cos(a) * u[2] + math.sin(a) * v[2]))

    elif cfg.seedType == SeedType.PLANE_GRID:
        u, v, _ = _orthonormalBasis(cfg.normal)
        c = cfg.point1
        half = cfg.radius  # half-extent of the grid
        nx, ny = max(2, int(cfg.nx)), max(2, int(cfg.ny))
        for i in range(nx):
            for j in range(ny):
                s = -half + 2.0 * half * i / (nx - 1)
                t = -half + 2.0 * half * j / (ny - 1)
                points.InsertNextPoint(c[0] + s * u[0] + t * v[0],
                                       c[1] + s * u[1] + t * v[1],
                                       c[2] + s * u[2] + t * v[2])

    elif cfg.seedType == SeedType.SPHERE_CLOUD:
        # Fibonacci sphere for even distribution
        n = max(1, int(cfg.count))
        c = cfg.point1
        golden = math.pi * (3.0 - math.sqrt(5.0))
        for i in range(n):
            y = 1.0 - 2.0 * (i + 0.5) / n
            r = math.sqrt(max(0.0, 1.0 - y * y))
            a = golden * i
            points.InsertNextPoint(c[0] + cfg.radius * r * math.cos(a),
                                   c[1] + cfg.radius * y,
                                   c[2] + cfg.radius * r * math.sin(a))

    elif cfg.seedType == SeedType.POLYDATA:
        pd = cfg.polyData
        if pd is None:
            raise ValueError('SeedType.POLYDATA requires cfg.polyData')
        total = pd.GetNumberOfPoints()
        stride = max(1, total // max(1, cfg.maxPolyDataPoints))
        for i in range(0, total, stride):
            points.InsertNextPoint(pd.GetPoint(i))

    else:
        raise ValueError(f'Unknown seed type {cfg.seedType}')

    out = vtkPolyData()
    out.SetPoints(points)
    verts = vtkCellArray()
    for i in range(points.GetNumberOfPoints()):
        verts.InsertNextCell(1)
        verts.InsertCellPoint(i)
    out.SetVerts(verts)
    return out


# ====================================================================== #
# Streamline tracer (G-P1..P5)
# ====================================================================== #
class IntegrationDirection(Enum):
    FORWARD = 'forward'
    BACKWARD = 'backward'
    BOTH = 'both'


@dataclass
class TracerConfig:
    vectorArray: str = 'U'
    direction: IntegrationDirection = IntegrationDirection.FORWARD
    integratorOrder: int = 45              # 2 / 4 / 45
    maxSteps: int = 2000
    maxLength: float = 1.0e9               # propagation length limit
    terminalSpeed: float = 1.0e-12
    initialStepLength: float = 0.01


def buildStreamTracer(inputPort, seeds: vtkPolyData, cfg: TracerConfig) -> vtkStreamTracer:
    tracer = vtkStreamTracer()
    tracer.SetInputConnection(inputPort)
    tracer.SetSourceData(seeds)
    tracer.SetInputArrayToProcess(0, 0, 0, 0, cfg.vectorArray)

    if cfg.direction == IntegrationDirection.FORWARD:
        tracer.SetIntegrationDirectionToForward()
    elif cfg.direction == IntegrationDirection.BACKWARD:
        tracer.SetIntegrationDirectionToBackward()
    else:
        tracer.SetIntegrationDirectionToBoth()

    if cfg.integratorOrder == 2:
        tracer.SetIntegratorTypeToRungeKutta2()
    elif cfg.integratorOrder == 4:
        tracer.SetIntegratorTypeToRungeKutta4()
    else:
        tracer.SetIntegratorTypeToRungeKutta45()

    tracer.SetMaximumNumberOfSteps(int(cfg.maxSteps))
    tracer.SetMaximumPropagation(float(cfg.maxLength))
    tracer.SetTerminalSpeed(float(cfg.terminalSpeed))
    tracer.SetInitialIntegrationStep(float(cfg.initialStepLength))
    tracer.SetComputeVorticity(True)   # enables ribbon twist + vorticity color
    return tracer
    # Output point data includes 'IntegrationTime' (time-of-flight) and
    # cell data 'SeedIds' for per-line coloring (G-P5).


# ====================================================================== #
# Oil-flow / surface-restricted pathlines (R2-T6, G-P7)
# ====================================================================== #
def buildOilFlowTracer(surfacePolyData: vtkPolyData, seeds: vtkPolyData,
                       cfg: TracerConfig, shearArray: str = 'wallShearStress'
                       ) -> vtkStreamTracer:
    """Trace surface-restricted pathlines on a wall patch using the wall
    shear-stress direction field (generated on demand via the FO registry).

    Limitation (documented): uses the steady wall field of the current time.
    """
    tracer = vtkStreamTracer()
    tracer.SetInputData(surfacePolyData)
    tracer.SetSourceData(seeds)
    tracer.SetInputArrayToProcess(0, 0, 0, 0, shearArray)
    tracer.SetSurfaceStreamlines(True)          # constrain to the surface
    tracer.SetIntegrationDirectionToBoth()
    tracer.SetIntegratorTypeToRungeKutta4()
    tracer.SetMaximumNumberOfSteps(int(cfg.maxSteps))
    tracer.SetMaximumPropagation(float(cfg.maxLength))
    tracer.SetTerminalSpeed(float(cfg.terminalSpeed))
    tracer.SetInitialIntegrationStep(float(cfg.initialStepLength))
    tracer.SetComputeVorticity(False)
    return tracer


# ====================================================================== #
# postProcessing/sets VTK source (G-P9)
# ====================================================================== #
class SetsVtkSource(DisplayItemBase):
    """Renders OpenFOAM sample-set output (e.g. streamLine FO) from
    postProcessing/sets/<name>/<time>/*.vtk (legacy polydata)."""

    ITEM_TYPE = 'setsVtk'

    def __init__(self, setsDir: Path, name: str = ''):
        super().__init__(name or Path(setsDir).name)
        self._setsDir = Path(setsDir)
        self._append = None

    @staticmethod
    def discover(postProcessingDir: Path) -> List[Path]:
        """Find set directories that contain time dirs with .vtk files."""
        result = []
        root = Path(postProcessingDir) / 'sets'
        if not root.is_dir():
            return result
        for d in sorted(root.iterdir()):
            if d.is_dir() and any(d.glob('*/*.vtk')):
                result.append(d)
        return result

    def latestTimeDir(self) -> Optional[Path]:
        def _key(p: Path):
            try:
                return float(p.name)
            except ValueError:
                return -1.0
        times = [d for d in self._setsDir.iterdir() if d.is_dir()]
        return max(times, key=_key) if times else None

    def _buildSource(self):
        self._append = vtkAppendPolyData()
        self._loadLatest()
        return self._append.GetOutputPort()

    def _loadLatest(self):
        self._append.RemoveAllInputs()
        timeDir = self.latestTimeDir()
        count = 0
        if timeDir is not None:
            for f in sorted(timeDir.glob('*.vtk')):
                reader = vtkPolyDataReader()
                reader.SetFileName(str(f))
                reader.Update()
                self._append.AddInputData(reader.GetOutput())
                count += 1
        if count == 0:
            self._append.AddInputData(vtkPolyData())  # keep pipeline valid
        logger.debug('SetsVtkSource %s: loaded %d vtk files', self.name, count)

    def updateTime(self, timeValue: float):
        # sets output is per-write-time; reload latest <= timeValue
        self._loadLatest()


# ====================================================================== #
# Lagrangian (particle) source — direct OpenFOAM-file parser (G-D1)
#
# Fallback-first implementation per plan gate R2-T9: parses ASCII
# lagrangian files directly (positions + scalar/vector/label fields).
# Binary files are detected and rejected with a clear message (the GUI
# forces writeFormat ascii for these workflows; binary support can be
# added later with struct parsing).
# ====================================================================== #
_FOAM_ENTRY_RE = re.compile(r'^\s*(\d+)\s*$')


def _stripFoamHeader(text: str) -> str:
    """Remove FoamFile header block and comments."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    text = re.sub(r'//.*', '', text)
    m = re.search(r'FoamFile\s*\{.*?\}', text, flags=re.S)
    if m:
        text = text[m.end():]
    return text


def _parseFoamList(text: str) -> List[str]:
    """Parse 'N ( item item ... )' returning raw item strings.

    Items are either parenthesized tuples '(x y z)' or plain tokens.
    """
    body = _stripFoamHeader(text)
    # locate the first list: optional count then '('
    start = body.find('(')
    if start < 0:
        return []
    depth = 0
    items: List[str] = []
    token = []
    i = start
    while i < len(body):
        ch = body[i]
        if ch == '(':
            depth += 1
            if depth == 2:
                token = []
        elif ch == ')':
            if depth == 2:
                items.append('(' + ''.join(token).strip() + ')')
            depth -= 1
            if depth == 0:
                break
        elif depth == 1:
            if ch.isspace():
                if token and not token[-1].isspace():
                    word = ''.join(token).strip()
                    if word:
                        items.append(word)
                    token = []
            else:
                token.append(ch)
        elif depth == 2:
            token.append(ch)
        i += 1
    # tail token at depth 1
    return [it for it in items if it]


def _isBinaryFoamFile(raw: bytes) -> bool:
    head = raw[:2048].decode('latin-1', errors='replace')
    return 'format' in head and 'binary' in head.split('format', 1)[1][:40]


@dataclass
class CloudData:
    name: str
    positions: List[Tuple[float, float, float]] = field(default_factory=list)
    scalarFields: dict = field(default_factory=dict)   # name -> [float]
    vectorFields: dict = field(default_factory=dict)   # name -> [(x,y,z)]
    labelFields: dict = field(default_factory=dict)    # name -> [int]


def readCloud(timeDir: Path, cloudName: str,
              wantedFields: Tuple[str, ...] = ('d', 'U', 'T', 'age', 'origId', 'origProcId')
              ) -> CloudData:
    """Read one lagrangian cloud from <timeDir>/lagrangian/<cloudName>/."""
    cloudDir = Path(timeDir) / 'lagrangian' / cloudName
    data = CloudData(name=cloudName)

    posFile = cloudDir / 'positions'
    if not posFile.is_file():
        return data
    raw = posFile.read_bytes()
    if _isBinaryFoamFile(raw):
        raise ValueError(
            f'Lagrangian data for cloud "{cloudName}" is binary. '
            'Set Run Conditions > Data Write Format to ASCII to visualize particles.')
    for item in _parseFoamList(raw.decode('latin-1')):
        if item.startswith('('):
            nums = item.strip('()').split()
            # positions entries are "(x y z) cellId" or "(x y z cellId ...)"
            data.positions.append((float(nums[0]), float(nums[1]), float(nums[2])))

    for fieldName in wantedFields:
        f = cloudDir / fieldName
        if not f.is_file():
            continue
        rawF = f.read_bytes()
        if _isBinaryFoamFile(rawF):
            continue
        items = _parseFoamList(rawF.decode('latin-1'))
        if not items:
            continue
        if items[0].startswith('('):
            data.vectorFields[fieldName] = [
                tuple(float(x) for x in it.strip('()').split()[:3]) for it in items]
        elif fieldName.startswith('orig') or fieldName in ('cellID', 'origId', 'origProcId'):
            data.labelFields[fieldName] = [int(float(it)) for it in items]
        else:
            data.scalarFields[fieldName] = [float(it) for it in items]
    return data


def discoverClouds(timeDir: Path) -> List[str]:
    lag = Path(timeDir) / 'lagrangian'
    if not lag.is_dir():
        return []
    return sorted(d.name for d in lag.iterdir() if d.is_dir() and (d / 'positions').is_file())


def cloudToPolyData(cloud: CloudData) -> vtkPolyData:
    """Convert CloudData to vtkPolyData with point arrays for glyphing."""
    pd = vtkPolyData()
    points = vtkPoints()
    for p in cloud.positions:
        points.InsertNextPoint(*p)
    pd.SetPoints(points)

    verts = vtkCellArray()
    for i in range(points.GetNumberOfPoints()):
        verts.InsertNextCell(1)
        verts.InsertCellPoint(i)
    pd.SetVerts(verts)

    n = len(cloud.positions)
    for name, values in cloud.scalarFields.items():
        arr = vtkFloatArray()
        arr.SetName(name)
        for v in values[:n]:
            arr.InsertNextValue(v)
        pd.GetPointData().AddArray(arr)

    for name, values in cloud.vectorFields.items():
        arr = vtkFloatArray()
        arr.SetName(name)
        arr.SetNumberOfComponents(3)
        for v in values[:n]:
            arr.InsertNextTuple3(*v)
        pd.GetPointData().AddArray(arr)
        # magnitude convenience array
        mag = vtkFloatArray()
        mag.SetName(f'mag({name})')
        for v in values[:n]:
            mag.InsertNextValue(math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2))
        pd.GetPointData().AddArray(mag)

    for name, values in cloud.labelFields.items():
        arr = vtkIdTypeArray()
        arr.SetName(name)
        for v in values[:n]:
            arr.InsertNextValue(int(v))
        pd.GetPointData().AddArray(arr)
    return pd

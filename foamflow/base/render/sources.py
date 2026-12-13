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
#: GH RS (S-D4): oil-flow step in cell lengths, and the length limit
OIL_FLOW_STEP, OIL_FLOW_MIN_STEP, OIL_FLOW_MAX_STEP = 0.5, 0.05, 1.0
OIL_FLOW_LENGTHS = 4.0            # x patch diagonal, when no length is typed
OIL_FLOW_AUTO_LENGTH = 1.0e9      # TracerConfig maxLength at or above this: automatic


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
    # GH RS (S-D4): a fixed RK4 step of 0.01 cell x 2000 steps stopped every
    # line after about 20 cells.  Adaptive steps of 0.05..1 cell (from 0.5) and,
    # without a typed limit, a maximum length of 4 x the patch size.
    tracer.SetIntegratorTypeToRungeKutta45()
    tracer.SetIntegrationStepUnit(vtkStreamTracer.CELL_LENGTH_UNIT)
    tracer.SetInitialIntegrationStep(OIL_FLOW_STEP)
    tracer.SetMinimumIntegrationStep(OIL_FLOW_MIN_STEP)
    tracer.SetMaximumIntegrationStep(OIL_FLOW_MAX_STEP)
    tracer.SetMaximumNumberOfSteps(int(cfg.maxSteps))
    maxLength = float(cfg.maxLength)
    if not (0 < maxLength < OIL_FLOW_AUTO_LENGTH):
        maxLength = OIL_FLOW_LENGTHS * max(surfacePolyData.GetLength(), 1e-12)
    tracer.SetMaximumPropagation(maxLength)
    tracer.SetTerminalSpeed(float(cfg.terminalSpeed))
    tracer.SetComputeVorticity(False)
    return tracer



# ====================================================================== #
# postProcessing/sets VTK source (G-P9)
# ====================================================================== #
class SetsVtkSource(DisplayItemBase):
    """Renders OpenFOAM sample-set output (e.g. streamLine FO) from
    postProcessing/sets/<name>/<time>/*.vtk or, in v13,
    postProcessing/<name>/<time>/tracks.vtk (legacy polydata)."""

    ITEM_TYPE = 'setsVtk'

    def __init__(self, setsDir: Path, name: str = ''):
        super().__init__(name or Path(setsDir).name)
        self._setsDir = Path(setsDir)
        self._append = None

    @staticmethod
    def discover(postProcessingDir: Path) -> List[Path]:
        """Find set directories that contain time dirs with .vtk files:
        the legacy ``postProcessing/sets/<name>/<time>/*.vtk`` layout and
        the v13 ``streamlines`` function object's
        ``postProcessing/<name>/<time>/tracks.vtk`` (W4-GFX-D11: v13 writes
        no sets/ directory, so its streamline output was never offered)."""
        result = []
        pp = Path(postProcessingDir)
        root = pp / 'sets'
        if root.is_dir():
            for d in sorted(root.iterdir()):
                if d.is_dir() and any(d.glob('*/*.vtk')):
                    result.append(d)
        if pp.is_dir():
            for d in sorted(pp.iterdir()):
                if d.is_dir() and d.name != 'sets' and any(d.glob('*/tracks.vtk')):
                    result.append(d)
                elif d.is_dir() and d.name != 'sets':  # FA-RL4-3: postProcessing/<region>/<name>/<time>/tracks.vtk (streamlines.C:527-533)
                    result.extend(sd for sd in sorted(d.iterdir()) if sd.is_dir() and any(sd.glob('*/tracks.vtk')))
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
# Lagrangian (particle) source -- project-native reader (W1-D, GFX-009/012)
#
# Lane 0.5 measured that the installed VTK reads no OpenFOAM 13 particle
# output. ``particle_io`` reads legacy ``lagrangian/`` and v13 ``Lagrangian/``
# clouds (ASCII/binary, uniform lists, processor merge) and converts the
# barycentric positions to xyz through the mesh tet decomposition. Data it
# cannot convert raises ``ParticleFormatError`` (a ValueError) naming the
# limitation; barycentric weights are never returned as xyz.
# ====================================================================== #
from foamflow.base.render import particle_io as _pio            # noqa: E402
from foamflow.base.render.particle_io import ParticleFormatError  # noqa: E402,F401

_FOAM_ENTRY_RE = re.compile(r'^\s*(\d+)\s*$')
_UNIFORM_LIST_RE = re.compile(r'(\d+)\s*\{')


def _stripFoamHeader(text: str) -> str:
    """Remove FoamFile header block and comments."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    text = re.sub(r'//.*', '', text)
    m = re.search(r'FoamFile\s*\{.*?\}', text, flags=re.S)
    if m:
        text = text[m.end():]
    return text


def _parseFoamList(text: str) -> List[str]:
    """Parse 'N ( item item ... )' or the uniform 'N{item}', returning raw item strings.

    Items are either parenthesized tuples '(x y z)' or plain tokens. A uniform
    list returns its value N times ('27{0}' -> ['0'] * 27).
    """
    body = _stripFoamHeader(text)
    start = body.find('(')
    um = _UNIFORM_LIST_RE.search(body)
    if um and (start < 0 or um.start() < start):
        close = body.find('}', um.end())
        value = body[um.end():close if close >= 0 else len(body)].strip()
        if value.startswith('('):
            value = '(' + value.strip('()').strip() + ')'
        return [value] * int(um.group(1)) if value else []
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
            elif depth == 1 and token:
                word = ''.join(token).strip()
                if word:
                    items.append(word)
                token = []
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
    family: str = ''            # 'legacy' | 'v13' | 'xyz' | '' (no cloud)
    hasIds: bool = False        # origId present -> tracks can be stitched by id
    notes: List[str] = field(default_factory=list)     # limitations / provenance


def _toCloudData(pc) -> CloudData:
    data = CloudData(name=pc.name, family=pc.family, hasIds=pc.hasIds, notes=list(pc.notes))
    data.positions = [tuple(r) for r in pc.xyz.tolist()]
    data.scalarFields = {k: v.tolist() for k, v in pc.scalars.items()}
    data.vectorFields = {k: [tuple(r) for r in v.tolist()] for k, v in pc.vectors.items()}
    data.labelFields = {k: v.tolist() for k, v in pc.labels.items()}
    return data


def readCloud(timeDir: Path, cloudName: str,
              wantedFields: Optional[Tuple[str, ...]] = None) -> CloudData:
    """Read one cloud at ``<base>/<t>`` with xyz positions.

    ``timeDir`` is a time dir of the case root or of one processor dir; the
    mesh is ``<base>/constant/polyMesh`` (``<t>/polyMesh`` files win for a
    moving mesh). Both ``lagrangian/`` (legacy) and ``Lagrangian/`` (v13) are
    read. If ``<base>/<t>`` does not hold the cloud, the ``<base>/processor*/<t>``
    clouds are merged in processor order (fields stay aligned per particle).
    ``wantedFields`` None reads every particle field.

    Raises ParticleFormatError (a ValueError) when the data cannot be converted.
    """
    timeDir = Path(timeDir)
    family, _ = _pio.cloudDirIn(timeDir, cloudName)
    if family is not None:
        pc = _pio.readCloudDir(timeDir, cloudName, wantedFields, timeDir.parent)
    else:
        pc = _pio.readCaseCloud(timeDir.parent, timeDir.name, cloudName, wantedFields)
    return _toCloudData(pc)


def discoverClouds(timeDir: Path) -> List[str]:
    """Clouds in one time dir (``lagrangian/`` and ``Lagrangian/``), including
    those only present in ``processor*/<t>`` of the same case."""
    timeDir = Path(timeDir)
    found = set(_pio.cloudsIn(timeDir))
    for proc in _pio.processorDirs(timeDir.parent):
        found.update(_pio.cloudsIn(proc / timeDir.name))
    return sorted(found)


def cloudToPolyData(cloud: CloudData) -> vtkPolyData:
    """Convert CloudData to vtkPolyData with point arrays for glyphing."""
    import numpy as np
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

    pd = vtkPolyData()
    xyz = np.asarray(cloud.positions, dtype=np.float64).reshape(-1, 3)
    n = len(xyz)
    points = vtkPoints()
    points.SetData(numpy_to_vtk(np.ascontiguousarray(xyz), deep=True))
    pd.SetPoints(points)

    verts = vtkCellArray()
    if n:
        conn = np.empty(2 * n, dtype=np.int64)
        conn[0::2] = 1
        conn[1::2] = np.arange(n)
        verts.SetCells(n, numpy_to_vtkIdTypeArray(conn, deep=True))
    pd.SetVerts(verts)

    def _add(name, arr):
        vt = numpy_to_vtk(np.ascontiguousarray(arr), deep=True)
        vt.SetName(name)
        pd.GetPointData().AddArray(vt)

    for name, values in cloud.scalarFields.items():
        v = np.asarray(values, dtype=np.float32)
        if len(v) == n:
            _add(name, v)

    for name, values in cloud.vectorFields.items():
        v = np.asarray(values, dtype=np.float64).reshape(-1, 3)
        if len(v) != n:
            continue
        _add(name, v.astype(np.float32))
        # magnitude convenience array
        _add(f'mag({name})', np.linalg.norm(v, axis=1).astype(np.float32))

    for name, values in cloud.labelFields.items():
        v = np.asarray(values, dtype=np.int64)
        if len(v) != n:
            continue
        arr = numpy_to_vtkIdTypeArray(np.ascontiguousarray(v), deep=True)
        arr.SetName(name)
        pd.GetPointData().AddArray(arr)
    return pd

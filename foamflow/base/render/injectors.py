#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Discrete-phase injector display (P4 GFX-44).

``readInjectors(caseDir, cloud)`` reads the cloud's ``injectionModels`` from
``constant/<cloud>Properties`` (else ``constant/cloudProperties``) and returns
where each injector releases particles:

* manualInjection                  every position of its positions file
* coneInjection / coneNozzleInjection
                                   ``position`` + ``direction`` (an arrow), or each
                                   pair of an older ``positionDirection`` list
* *LookupTableInjection            the first vector of each ``inputFile`` entry
* patchInjection / patchFlowRateInjection
                                   the named patch (drawn from the graphic's mesh)
* cellZoneInjection                the named cellZone (from the mesh's zones)

``InjectorSource`` draws them: a sphere at each point, an arrow along each
direction and the injection patches / zones as surfaces, in one solid colour.
An injector it cannot place is listed in ``notes``, never drawn at the origin.

No Qt imports.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import numpy as np
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import (vtkCellArray, vtkCompositeDataSet,
                                           vtkMultiBlockDataSet, vtkPolyData)
from vtkmodules.vtkFiltersCore import vtkAppendPolyData, vtkGlyph3D
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
from vtkmodules.vtkFiltersSources import vtkArrowSource, vtkSphereSource
from vtkmodules.vtkCommonExecutionModel import vtkTrivialProducer

from foamflow.base.render.pipeline_item import DisplayItemBase

logger = logging.getLogger(__name__)

ITEM_KEY = 'particleInjectors'
OPTION_KEY = 'particles.injectors'
COLOR = (1.0, 0.0, 1.0)            # magenta: not a colour-map colour

_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
_VEC = re.compile(rf'\(\s*({_NUM})\s+({_NUM})\s+({_NUM})\s*\)')


@dataclass
class Injector:
    name: str
    type: str
    points: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    directions: Optional[np.ndarray] = None       # (N, 3) when the model has one
    patch: str = ''
    cellZone: str = ''
    note: str = ''


# --------------------------------------------------------------------------- #
# reading
# --------------------------------------------------------------------------- #
def _vectors(text: str) -> np.ndarray:
    found = _VEC.findall(text or '')
    return np.array(found, dtype=float).reshape(-1, 3)


def _vector(text) -> Optional[np.ndarray]:
    """A plain or ``constant (x y z)`` vector; None for a table/time function."""
    text = str(text or '').strip()
    if text.startswith('table') or text.startswith('tableFile'):
        return None
    v = _vectors(text)
    return v[0] if len(v) == 1 else None


def _body(text: str) -> str:
    """The file's content after its FoamFile header."""
    m = re.search(r'FoamFile\s*\{[^}]*\}', text)
    return text[m.end():] if m else text


def _word(value) -> str:
    return str(value or '').strip().strip('"').strip()


def propertiesFile(caseDir, cloud: str) -> Optional[Path]:
    constant = Path(caseDir) / 'constant'
    for name in (f'{cloud}Properties', 'cloudProperties'):
        p = constant / name
        if p.is_file():
            return p
    return None


def _dataFile(caseDir, name: str) -> Optional[Path]:
    name = _word(name)
    if not name:
        return None
    for base in (Path(caseDir) / 'constant', Path(caseDir)):
        p = base / name
        if p.is_file():
            return p
    return None


def _models(props: dict) -> dict:
    sub = props.get('subModels') if isinstance(props.get('subModels'), dict) else props
    models = sub.get('injectionModels') if isinstance(sub, dict) else None
    return models if isinstance(models, dict) else {}


def readInjectors(caseDir, cloud: str) -> List[Injector]:
    from foamflow.services.case_report_data import parseFoamDict
    path = propertiesFile(caseDir, cloud)
    if path is None:
        return []
    try:
        props = parseFoamDict(path.read_text(encoding='utf-8', errors='replace'))
    except Exception:   # noqa: BLE001 - an unreadable file has no injectors to show
        logger.exception('reading %s failed', path)
        return []
    out = []
    for name, model in _models(props).items():
        if not isinstance(model, dict):
            continue
        out.append(_injector(caseDir, name, model))
    return out


def _injector(caseDir, name: str, model: dict) -> Injector:
    kind = _word(model.get('type', ''))
    inj = Injector(name, kind)
    if kind == 'manualInjection':
        f = _dataFile(caseDir, model.get('positionsFile', model.get('file', '')))
        if f is None:
            inj.note = 'positions file not found'
        else:
            inj.points = _vectors(_body(f.read_text(encoding='utf-8', errors='replace')))
    elif kind in ('coneInjection', 'coneNozzleInjection'):
        if 'positionDirection' in model:
            pairs = _vectors(str(model['positionDirection']))
            inj.points, inj.directions = pairs[0::2], pairs[1::2]
        else:
            p, d = _vector(model.get('position')), _vector(model.get('direction'))
            if p is None:
                inj.note = 'position is not a constant vector'
            else:
                inj.points = p.reshape(1, 3)
                if d is not None:
                    inj.directions = d.reshape(1, 3)
    elif kind.endswith('LookupTableInjection'):
        f = _dataFile(caseDir, model.get('inputFile', ''))
        if f is None:
            inj.note = 'input file not found'
        else:
            # each entry: ( (position) (U) d rho mDot ... ) -> its first vector
            entries = re.findall(r'\(\s*(\([^()]*\))', _body(f.read_text(encoding='utf-8',
                                                                            errors='replace')))
            inj.points = _vectors(' '.join(entries))
    elif kind in ('patchInjection', 'patchFlowRateInjection'):
        inj.patch = _word(model.get('patch', model.get('patchName', '')))
    elif kind == 'cellZoneInjection':
        inj.cellZone = _word(model.get('cellZone', ''))
    else:
        inj.note = f'{kind or "unknown"} injection has no position to show'
    if not inj.note and not len(inj.points) and not inj.patch and not inj.cellZone:
        inj.note = 'no positions'
    return inj


# --------------------------------------------------------------------------- #
# mesh lookups (patch / zone surfaces from the graphic's reader output)
# --------------------------------------------------------------------------- #
def _name(mb, i) -> str:
    if mb.HasMetaData(i):
        meta = mb.GetMetaData(i)
        if meta.Has(vtkCompositeDataSet.NAME()):
            return meta.Get(vtkCompositeDataSet.NAME()) or ''
    return ''


def findBlock(root, leaf: str, groups=('boundary', 'patch', 'patches')):
    """The first leaf named ``leaf`` under a group named one of ``groups``."""
    groups = tuple(g.lower() for g in groups)

    def walk(mb, inGroup):
        if not isinstance(mb, vtkMultiBlockDataSet):
            return None
        for i in range(mb.GetNumberOfBlocks()):
            child, name = mb.GetBlock(i), _name(mb, i)
            if isinstance(child, vtkMultiBlockDataSet):
                hit = walk(child, inGroup or name.lower() in groups)
                if hit is not None:
                    return hit
            elif child is not None and inGroup and name == leaf:
                return child
        return None
    return walk(root, False)


def _surface(block) -> Optional[vtkPolyData]:
    geo = vtkGeometryFilter()
    geo.SetInputData(block)
    geo.Update()
    out = vtkPolyData()
    out.ShallowCopy(geo.GetOutput())
    return out if out.GetNumberOfPoints() else None


# --------------------------------------------------------------------------- #
# geometry
# --------------------------------------------------------------------------- #
def _pointCloud(points: np.ndarray) -> vtkPolyData:
    pts = vtkPoints()
    verts = vtkCellArray()
    for i, p in enumerate(points):
        pts.InsertNextPoint(*map(float, p))
        verts.InsertNextCell(1)
        verts.InsertCellPoint(i)
    pd = vtkPolyData()
    pd.SetPoints(pts)
    pd.SetVerts(verts)
    return pd


def _spheres(points: np.ndarray, radius: float) -> vtkPolyData:
    sphere = vtkSphereSource()
    sphere.SetRadius(radius)
    sphere.SetThetaResolution(12)
    sphere.SetPhiResolution(8)
    glyph = vtkGlyph3D()
    glyph.SetSourceConnection(sphere.GetOutputPort())
    glyph.SetInputData(_pointCloud(points))
    glyph.ScalingOff()
    glyph.OrientOff()
    glyph.Update()
    return glyph.GetOutput()


def _arrows(points: np.ndarray, directions: np.ndarray, length: float) -> vtkPolyData:
    from vtkmodules.util.numpy_support import numpy_to_vtk
    pd = _pointCloud(points)
    d = np.asarray(directions, dtype=float)
    norm = np.linalg.norm(d, axis=1)
    d = np.where(norm[:, None] > 0, d / np.where(norm > 0, norm, 1)[:, None], 0.0)
    arr = numpy_to_vtk(d.copy(), deep=True)
    arr.SetName('direction')
    pd.GetPointData().SetVectors(arr)
    arrow = vtkArrowSource()
    glyph = vtkGlyph3D()
    glyph.SetSourceConnection(arrow.GetOutputPort())
    glyph.SetInputData(pd)
    glyph.SetVectorModeToUseVector()
    glyph.OrientOn()
    glyph.SetScaleModeToDataScalingOff()
    glyph.SetScaleFactor(length)
    glyph.Update()
    return glyph.GetOutput()


def injectorGeometry(injectors: List[Injector], size: float, mesh=None):
    """(vtkPolyData of every drawable injector, notes)."""
    append = vtkAppendPolyData()
    notes, parts = [], 0
    for inj in injectors:
        label = f'Injector {inj.name} ({inj.type})'
        if inj.note:
            notes.append(f'{label}: {inj.note}')
            continue
        if len(inj.points):
            append.AddInputData(_spheres(inj.points, size))
            parts += 1
            if inj.directions is not None and len(inj.directions) == len(inj.points):
                append.AddInputData(_arrows(inj.points, inj.directions, 6 * size))
        for leaf, groups, what in ((inj.patch, ('boundary', 'patch', 'patches'), 'patch'),
                                   (inj.cellZone, ('zones', 'cellZones'), 'cellZone')):
            if not leaf:
                continue
            block = findBlock(mesh, leaf, groups) if mesh is not None else None
            surface = _surface(block) if block is not None else None
            if surface is None:
                notes.append(f'{label}: {what} "{leaf}" is not in the loaded mesh')
                continue
            append.AddInputData(surface)
            parts += 1
    out = vtkPolyData()
    if parts:
        append.Update()
        out.ShallowCopy(append.GetOutput())
    return out, notes


def markerSize(bounds) -> float:
    """1 % of the scene diagonal (bounds as VTK's 6-tuple); 1e-3 when empty."""
    try:
        b = np.asarray(bounds, dtype=float).reshape(3, 2)
        diag = float(np.linalg.norm(b[:, 1] - b[:, 0]))
    except (TypeError, ValueError):
        diag = 0.0
    return 0.01 * diag if np.isfinite(diag) and diag > 0 else 1e-3


class InjectorSource(DisplayItemBase):
    """The cloud's injectors as solid-coloured markers, arrows and surfaces."""

    ITEM_TYPE = 'particleInjectors'

    def __init__(self, caseDir, cloud: str, size: float = 1e-3, mesh=None):
        super().__init__(f'{cloud} injectors')
        self.caseDir, self.cloud, self.size, self.mesh = caseDir, cloud, size, mesh
        self.injectors: List[Injector] = []
        self.notes: List[str] = []
        self.polyData: Optional[vtkPolyData] = None

    def _buildSource(self):
        self.injectors = readInjectors(self.caseDir, self.cloud)
        self.polyData, self.notes = injectorGeometry(self.injectors, self.size, self.mesh)
        if not self.injectors:
            self.notes = [f'No injection models found for cloud {self.cloud}.']
        producer = vtkTrivialProducer()
        producer.SetOutput(self.polyData)
        self._producer = producer
        return producer.GetOutputPort()

    def build(self):
        super().build()
        for actor in self._actors:
            actor.GetProperty().SetColor(*COLOR)
            actor.PickableOff()

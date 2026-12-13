# -*- coding: utf-8 -*-
"""DisplayItemBase: the unit of the Results rendering pipeline.

source -> [filters] -> mapper -> actor

No Qt imports. Subclasses implement _buildSource(); filters are pluggable
vtk algorithms managed by FilterChain so they can be inserted/removed at
runtime without rebuilding the whole pipeline.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import List, Optional

from vtkmodules.vtkCommonCore import vtkLookupTable
from vtkmodules.vtkCommonExecutionModel import vtkAlgorithm
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

logger = logging.getLogger(__name__)


class FilterChain:
    """Ordered chain of vtkAlgorithms between a source port and a mapper.

    Filters are keyed by name so the Qt layer can toggle them
    (e.g. chain.insert('clip', clipAlg); chain.remove('clip')).
    """

    def __init__(self):
        self._names: List[str] = []
        self._algs: List[vtkAlgorithm] = []
        self._inputPort = None          # upstream output port
        self._downstream = None         # callable(outputPort) re-binding mapper

    def bind(self, inputPort, downstream):
        self._inputPort = inputPort
        self._downstream = downstream
        self._rewire()

    def insert(self, name: str, alg: vtkAlgorithm, index: Optional[int] = None):
        if name in self._names:
            self.remove(name)
        if index is None:
            index = len(self._algs)
        self._names.insert(index, name)
        self._algs.insert(index, alg)
        self._rewire()

    def remove(self, name: str):
        if name not in self._names:
            return
        i = self._names.index(name)
        self._names.pop(i)
        self._algs.pop(i)
        self._rewire()

    def get(self, name: str) -> Optional[vtkAlgorithm]:
        if name in self._names:
            return self._algs[self._names.index(name)]
        return None

    def names(self) -> List[str]:
        return list(self._names)

    def outputPort(self):
        if self._algs:
            return self._algs[-1].GetOutputPort()
        return self._inputPort

    def _rewire(self):
        if self._inputPort is None:
            return
        port = self._inputPort
        for alg in self._algs:
            alg.SetInputConnection(port)
            port = alg.GetOutputPort()
        if self._downstream is not None:
            self._downstream(port)


class DisplayItemBase(ABC):
    """Base class for every renderable item in the Results scene."""

    ITEM_TYPE = 'base'

    def __init__(self, name: str = ''):
        self.name = name or self.ITEM_TYPE
        self._visible = True
        self._opacity = 1.0
        self._actors: List[vtkActor] = []
        self._mapper: Optional[vtkPolyDataMapper] = None
        self._chain = FilterChain()
        self._lookupTable: Optional[vtkLookupTable] = None
        self._colorArray: Optional[str] = None
        self._useNodeValues = True
        self._built = False

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    @abstractmethod
    def _buildSource(self):
        """Create the source algorithm; return its output port."""

    def build(self):
        """Construct source -> chain -> mapper -> actor. Idempotent."""
        if self._built:
            return
        sourcePort = self._buildSource()

        self._mapper = vtkPolyDataMapper()
        self._mapper.ScalarVisibilityOff()

        def _bindMapper(port):
            # Mapper requires polydata; insert geometry extraction if the
            # upstream produces an unstructured grid.
            geo = vtkGeometryFilter()
            geo.SetInputConnection(port)
            self._mapper.SetInputConnection(geo.GetOutputPort())

        self._chain.bind(sourcePort, _bindMapper)

        actor = vtkActor()
        actor.SetMapper(self._mapper)
        self._actors = [actor]
        self._built = True
        self._applyState()

    def actors(self) -> List[vtkActor]:
        return list(self._actors)

    @property
    def filters(self) -> FilterChain:
        return self._chain

    # ------------------------------------------------------------------ #
    # state
    # ------------------------------------------------------------------ #
    def setVisible(self, visible: bool):
        self._visible = bool(visible)
        self._applyState()

    def isVisible(self) -> bool:
        return self._visible

    def setOpacity(self, opacity: float):
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self._applyState()

    def setColorField(self, arrayName: Optional[str],
                      lookupTable: Optional[vtkLookupTable] = None,
                      useNodeValues: bool = True):
        """Color by a data array, or pass None for solid color."""
        self._colorArray = arrayName
        if lookupTable is not None:
            self._lookupTable = lookupTable
        self._useNodeValues = useNodeValues
        self._applyColor()

    def setSolidColor(self, r: float, g: float, b: float):
        self._colorArray = None
        for actor in self._actors:
            actor.GetProperty().SetColor(r, g, b)
        self._applyColor()

    def _applyColor(self):
        if self._mapper is None:
            return
        if self._colorArray:
            self._mapper.ScalarVisibilityOn()
            if self._useNodeValues:
                self._mapper.SetScalarModeToUsePointFieldData()
            else:
                self._mapper.SetScalarModeToUseCellFieldData()
            self._mapper.SelectColorArray(self._colorArray)
            if self._lookupTable is not None:
                self._mapper.SetLookupTable(self._lookupTable)
                self._mapper.UseLookupTableScalarRangeOn()
        else:
            self._mapper.ScalarVisibilityOff()

    def _applyState(self):
        for actor in self._actors:
            actor.SetVisibility(self._visible)
            actor.GetProperty().SetOpacity(self._opacity)

    # ------------------------------------------------------------------ #
    # time
    # ------------------------------------------------------------------ #
    def updateTime(self, timeValue: float):  # noqa: B027  (optional hook)
        """Called by TimeClock when the global time changes.

        Default: no-op. Time-dependent items (mesh fields, particles,
        pulse animations) override this.
        """

    # ------------------------------------------------------------------ #
    # persistence (Qt layer serializes via these dicts)
    # ------------------------------------------------------------------ #
    def serialize(self) -> dict:
        return {
            'itemType': self.ITEM_TYPE,
            'name': self.name,
            'visible': self._visible,
            'opacity': self._opacity,
            'colorArray': self._colorArray or '',
            'useNodeValues': self._useNodeValues,
        }

    def deserialize(self, data: dict):
        self.name = data.get('name', self.name)
        self._visible = bool(data.get('visible', True))
        self._opacity = float(data.get('opacity', 1.0))
        self._colorArray = data.get('colorArray') or None
        self._useNodeValues = bool(data.get('useNodeValues', True))
        if self._built:
            self._applyState()
            self._applyColor()

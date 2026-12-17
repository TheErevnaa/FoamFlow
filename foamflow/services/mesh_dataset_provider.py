#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""View-neutral mesh data shared by the Setup and Results renderers.

The provider intentionally owns no VTK actors, mappers, widgets, renderer or
interactor.  Consumers build their own render-side objects from the immutable
dataset references published for one project generation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from PySide6.QtCore import QObject, Signal


def _releaseLocators() -> None:
    """Cell locators are cached per mesh dataset (FRZ-01); a new mesh drops them."""
    from foamflow.mesh import cell_locator_cache
    cell_locator_cache.clear()


def _releaseVolumes(refs) -> None:
    """The Setup volumes handed to volume_ops (R11.14 A2.4 P1) go with their mesh."""
    if not refs:
        return
    from foamflow import volume_ops
    for ref in refs:
        volume_ops.release(ref)


def _dataset(value: Any):
    """Return the vtkDataSet carried by an ActorInfo-like value."""
    data = getattr(value, 'dataSet', None)
    return data if data is not None else value


@dataclass(frozen=True)
class MeshDatasetSnapshot:
    generation: int
    regions: Mapping[str, Any] = field(default_factory=dict)
    boundaries: Mapping[tuple[str, str], Any] = field(default_factory=dict)
    cell_zones: Mapping[tuple[str, str], Any] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.regions or self.boundaries or self.cell_zones)

    def display_datasets(self) -> tuple[Any, ...]:
        """Datasets used for the default base-mesh layer.

        Boundary surfaces are preferred because they provide the useful outer
        skin.  Region internals are a fallback for meshes without boundary
        entries.  Duplicate object identities are removed deterministically.
        """
        source = self.boundaries.values() or self.regions.values()
        unique = []
        seen = set()
        for dataset in source:
            if dataset is None or id(dataset) in seen:
                continue
            seen.add(id(dataset))
            unique.append(dataset)
        return tuple(unique)


class MeshDatasetProvider(QObject):
    """Singleton source of immutable mesh datasets for renderer consumers."""

    meshReplaced = Signal(int)
    meshCleared = Signal(int)

    _instance: 'MeshDatasetProvider | None' = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        super().__init__()
        self._initialized = True
        self._generation = 0
        self._snapshot = MeshDatasetSnapshot(0)
        self._volumeRefs: dict = {}     # region -> VolumeRef of this generation's internal mesh

    @property
    def generation(self) -> int:
        return self._generation

    def snapshot(self) -> MeshDatasetSnapshot:
        return self._snapshot

    async def volumeRef(self, region: str = ''):
        """The ``VolumeRef`` of ``region``'s internal mesh (R11.14 A2.4 P1), or None.

        Requests on the Setup mesh (locate a point, a zone surface) go through
        ``foamflow.volume_ops.request`` with this ref.  Made on first ask, on the
        VTK worker (the census reads the cell types); dropped with the mesh."""
        region = str(region or '')
        ref = self._volumeRefs.get(region)
        from foamflow import volume_ops
        if ref is not None and volume_ops.isHeld(ref):
            return ref
        dataset = self._snapshot.regions.get(region)
        if dataset is None:
            return None
        from foamflow.volume_ops.ref import VolumeRef
        if isinstance(dataset, VolumeRef):      # r1114-enf: held in the data server; its info holds it
            return dataset
        generation = self._generation
        ref = await volume_ops.holdAsync('setup', '0', None, dataset, region=region,
                                         generation=generation)
        if generation != self._generation:      # the mesh was replaced meanwhile
            volume_ops.release(ref)
            return None
        self._volumeRefs[region] = ref
        return ref

    def replace(self, vtk_mesh: Mapping[str, Any]) -> MeshDatasetSnapshot:
        """Publish a loader ``vtkMesh`` payload without sharing render actors."""
        regions: dict[str, Any] = {}
        boundaries: dict[tuple[str, str], Any] = {}
        cell_zones: dict[tuple[str, str], Any] = {}

        for region_name, region in (vtk_mesh or {}).items():
            if not isinstance(region, Mapping):
                continue
            internal = region.get('internalMesh')
            if internal is not None:
                regions[str(region_name)] = _dataset(internal)
            for name, value in (region.get('boundary') or {}).items():
                boundaries[(str(region_name), str(name))] = _dataset(value)
            zones = region.get('zones') or {}
            for name, value in (zones.get('cellZones') or {}).items():
                cell_zones[(str(region_name), str(name))] = _dataset(value)

        _releaseLocators()
        _releaseVolumes(self._volumeRefs.values())
        self._volumeRefs = {}
        self._generation += 1
        self._snapshot = MeshDatasetSnapshot(
            self._generation, regions, boundaries, cell_zones)
        self.meshReplaced.emit(self._generation)
        return self._snapshot

    def clear(self) -> None:
        _releaseLocators()
        _releaseVolumes(self._volumeRefs.values())
        self._volumeRefs = {}
        self._generation += 1
        self._snapshot = MeshDatasetSnapshot(self._generation)
        self.meshCleared.emit(self._generation)


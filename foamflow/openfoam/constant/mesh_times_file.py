# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

from foamflow.base.dynamic_mesh.mesh_sequence import MeshSequence
from foamflow.openfoam.file_system import FileSystem


class MeshTimesFile:
    """Writes the meshToMesh event list consumed through #include meshTimes."""

    def __init__(self, mesh_sequence: MeshSequence, region: str = ''):
        self._mesh_sequence = mesh_sequence
        self._region = region

    @property
    def path(self) -> Path:
        return self._target_path()

    def _target_path(self) -> Path:
        target = self._mesh_sequence.effective_mesh_times_target(self._region)
        return FileSystem.caseRoot() / target

    def build(self):
        return self

    def write(self):
        if not self._mesh_sequence.enabled:
            return
        times = sorted(
            [event.effectiveTimeName for event in self._mesh_sequence.activeEvents],
            key=_time_sort_key)
        target = self._target_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(''.join(f'{time}\n' for time in times), encoding='utf-8')


def _time_sort_key(value: str):
    try:
        return (0, float(value))
    except (TypeError, ValueError):
        return (1, str(value))

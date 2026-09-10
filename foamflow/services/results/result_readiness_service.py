#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Result readiness predicates shared by Results UI and render controllers."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .time_directory_service import TimeDirectoryService


@dataclass(frozen=True)
class ResultReadiness:
    mesh_ready: bool
    available_times: tuple[str, ...]
    solved_time_available: bool
    decomposed_only: bool


class ResultReadinessService:
    def __init__(self, case_root: str | Path | None = None):
        self._case_root = Path(case_root) if case_root is not None else None

    @property
    def case_root(self) -> Path | None:
        return self._case_root

    def inspect(self) -> ResultReadiness:
        root = self._case_root
        mesh_ready = bool(root and (root / 'constant' / 'polyMesh').is_dir())
        times = TimeDirectoryService.names(root)
        # Time 0 is a valid post-processing time when it contains the requested
        # field; field_time_ready performs that object-level validation.
        solved = bool(times)
        decomposed = False
        if root and root.is_dir():
            try:
                processors = [p for p in root.glob('processor*') if p.is_dir()]
            except OSError:
                processors = []
            reconstructed_nonzero = any(
                TimeDirectoryService.parse(name) != 0 for name in times)
            decomposed = bool(processors and not reconstructed_nonzero)
        return ResultReadiness(mesh_ready, times, solved, decomposed)

    def surface_ready(self) -> bool:
        return self.inspect().mesh_ready

    def field_time_ready(self, time_name: str, field: str) -> bool:
        root = self._case_root
        if root is None or not field:
            return False
        time_dir = root / str(time_name)
        if (time_dir / field).is_file():
            return True
        # Multi-region fields live one level below the time directory.
        try:
            return any((region / field).is_file()
                       for region in time_dir.iterdir() if region.is_dir())
        except OSError:
            return False

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Result readiness predicates shared by Results UI and render controllers."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from foamflow.base.field_files import hasField
from .time_directory_service import TimeDirectoryService


@dataclass(frozen=True)
class ResultReadiness:
    mesh_ready: bool
    available_times: tuple[str, ...]
    solved_time_available: bool
    decomposed_only: bool
    # E-22: "something can be shown" (t=0 included) is not "a solver ran".
    viewable_fields_available: bool = False


class ResultReadinessService:
    def __init__(self, case_root: str | Path | None = None):
        self._case_root = Path(case_root) if case_root is not None else None

    @property
    def case_root(self) -> Path | None:
        return self._case_root

    def inspect(self) -> ResultReadiness:
        root = self._case_root
        mesh_ready = bool(root and (root / 'constant' / 'polyMesh').is_dir())
        serial_times = TimeDirectoryService.names(root)
        # W1-B: one time source (ResultsContext) for every lister.  Time 0 is a
        # valid post-processing time (viewable), but only a non-zero solver
        # time or postProcessing output counts as a solved result (E-22).
        if root is not None and root.is_dir():
            from .results_context import build_context
            context = build_context(root)
            times = tuple(context.times())
            solved = context.has_solved_result()
            viewable = context.has_viewable_fields()
        else:
            times, solved, viewable = serial_times, False, bool(serial_times)
        decomposed = False
        if root and root.is_dir():
            try:
                processors = [p for p in root.glob('processor*') if p.is_dir()]
            except OSError:
                processors = []
            reconstructed_nonzero = any(
                TimeDirectoryService.parse(name) != 0 for name in serial_times)
            decomposed = bool(processors and not reconstructed_nonzero)
        return ResultReadiness(mesh_ready, times, solved, decomposed, viewable)

    def surface_ready(self) -> bool:
        return self.inspect().mesh_ready

    def field_time_ready(self, time_name: str, field: str) -> bool:
        root = self._case_root
        if root is None or not field:
            return False
        # FF-0809: an un-reconstructed parallel run has the field under processor0 only
        for time_dir in (root / str(time_name), root / 'processor0' / str(time_name)):
            if hasField(time_dir, field):   # FF-0809: field or field.gz, as v13 reads
                return True
            # Multi-region fields live one level below the time directory.
            try:
                if any(hasField(region, field) for region in time_dir.iterdir() if region.is_dir()):
                    return True
            except OSError:
                pass
        return False

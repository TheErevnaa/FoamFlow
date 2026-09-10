# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


_REGISTRY_PATH = (
    Path(__file__).resolve().parents[3]
    / 'resources'
    / 'configurations'
    / 'openfoam_v13_existing_workflows.yaml'
)


@dataclass(frozen=True)
class ExistingWorkflowSpec:
    key: str
    display_name: str
    domain: str
    owner: str
    standalone_solver: bool
    existing_workflow: str
    coredb_paths: tuple[str, ...]
    gui_pages: tuple[str, ...]
    execution: str
    generated_files: dict[str, tuple[str, ...]]
    validation_status: str
    runtime_smoke: str
    solver_family: str | None = None
    solver_module: str | None = None
    region_solver: str | None = None
    adapter: str | None = None
    registry: str | None = None
    supported_modes: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, key: str, data: dict[str, Any]) -> 'ExistingWorkflowSpec':
        generated = {
            section: tuple(values or ())
            for section, values in (data.get('generated_files') or {}).items()
        }
        return cls(
            key=key,
            display_name=data['display_name'],
            domain=data['domain'],
            owner=data['owner'],
            standalone_solver=bool(data.get('standalone_solver', False)),
            existing_workflow=data.get('existing_workflow', ''),
            coredb_paths=tuple(data.get('coredb_paths', ())),
            gui_pages=tuple(data.get('gui_pages', ())),
            execution=data.get('execution', ''),
            generated_files=generated,
            validation_status=data.get('validation_status', 'unknown'),
            runtime_smoke=data.get('runtime_smoke', 'unknown'),
            solver_family=data.get('solver_family'),
            solver_module=data.get('solver_module'),
            region_solver=data.get('region_solver'),
            adapter=data.get('adapter'),
            registry=data.get('registry'),
            supported_modes=tuple(data.get('supported_modes', ())),
            notes=tuple(data.get('notes', ())),
        )


class ExistingWorkflowRegistry:
    def __init__(self, path: Path = _REGISTRY_PATH):
        self._path = path
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}

        self.version = data.get('version')
        self.backend = data.get('backend', 'openfoam_v13')
        self._items = {
            key: ExistingWorkflowSpec.from_dict(key, value)
            for key, value in (data.get('workflows') or {}).items()
        }

    def all(self) -> list[ExistingWorkflowSpec]:
        return [self._items[key] for key in sorted(self._items)]

    def get(self, key: str) -> ExistingWorkflowSpec:
        return self._items[key]

    def by_domain(self, domain: str) -> list[ExistingWorkflowSpec]:
        return [item for item in self.all() if item.domain == domain]


@lru_cache(maxsize=1)
def get_existing_workflow_registry() -> ExistingWorkflowRegistry:
    return ExistingWorkflowRegistry()

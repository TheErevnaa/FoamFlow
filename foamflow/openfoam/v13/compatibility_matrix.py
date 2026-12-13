# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


_MATRIX_PATH = (
    Path(__file__).resolve().parents[3]
    / 'resources'
    / 'configurations'
    / 'openfoam_v13_compatibility_matrix.yaml'
)


@dataclass(frozen=True)
class CompatibilityEntry:
    key: str
    display_name: str
    owner: str
    workflow: str
    standalone_solver: bool
    compatibility_status: str
    validation_status: str
    runtime_smoke_status: str
    generated_outputs: tuple[str, ...]
    intentional_limits: tuple[str, ...]
    supported_modes: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, key: str, data: dict[str, Any]) -> 'CompatibilityEntry':
        return cls(
            key=key,
            display_name=data['display_name'],
            owner=data['owner'],
            workflow=data['workflow'],
            standalone_solver=bool(data.get('standalone_solver', False)),
            compatibility_status=data['compatibility_status'],
            validation_status=data['validation_status'],
            runtime_smoke_status=data['runtime_smoke_status'],
            generated_outputs=tuple(data.get('generated_outputs', ())),
            intentional_limits=tuple(data.get('intentional_limits', ())),
            supported_modes=tuple(data.get('supported_modes', ())),
        )


class CompatibilityMatrix:
    def __init__(self, path: Path = _MATRIX_PATH):
        self._path = path
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        self.version = data.get('version')
        self.backend = data.get('backend', 'openfoam_v13')
        self._entries = {
            key: CompatibilityEntry.from_dict(key, value)
            for key, value in (data.get('capabilities') or {}).items()
        }

    def all(self) -> list[CompatibilityEntry]:
        return [self._entries[key] for key in sorted(self._entries)]

    def get(self, key: str) -> CompatibilityEntry:
        return self._entries[key]

    def unsupported_limits(self) -> dict[str, tuple[str, ...]]:
        return {
            entry.key: entry.intentional_limits
            for entry in self.all()
            if entry.intentional_limits
        }


@lru_cache(maxsize=1)
def get_compatibility_matrix() -> CompatibilityMatrix:
    return CompatibilityMatrix()

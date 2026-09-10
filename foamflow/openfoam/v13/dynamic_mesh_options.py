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
    / 'openfoam_v13_dynamic_mesh_options.yaml'
)


@dataclass(frozen=True)
class DynamicMeshOption:
    key: str
    display_name: str
    coeffs_name: str = ''
    parameters: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, key: str, data: dict[str, Any] | None):
        data = data or {}
        return cls(
            key=key,
            display_name=data.get('display_name', key),
            coeffs_name=data.get('coeffs_name', ''),
            parameters=dict(data.get('parameters') or {}),
        )


class DynamicMeshOptionsRegistry:
    def __init__(self, path: Path = _REGISTRY_PATH):
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}

        self.version = data.get('version')
        self.backend = data.get('backend', 'openfoam_v13')
        self.motion_solvers = self._load(data.get('moving_boundary_motion_solvers'))
        self.diffusivity = self._load(data.get('diffusivity'))
        self.topo_changers = self._load(data.get('topo_changers'))
        self.distributors = self._load(data.get('distributors'))

    @staticmethod
    def _load(data: dict[str, Any] | None) -> dict[str, DynamicMeshOption]:
        return {
            key: DynamicMeshOption.from_dict(key, value)
            for key, value in (data or {}).items()
        }


@lru_cache(maxsize=1)
def get_dynamic_mesh_options_registry() -> DynamicMeshOptionsRegistry:
    return DynamicMeshOptionsRegistry()

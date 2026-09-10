# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


class MultiphaseOptionsRegistry:
    _instance: 'MultiphaseOptionsRegistry | None' = None
    _DEFAULT_PATH = (
        Path(__file__).resolve().parents[3]
        / 'resources' / 'configurations' / 'openfoam_v13_multiphase_options.yaml'
    )

    def __init__(self, path: Path | None = None):
        self._path = path or self._DEFAULT_PATH
        with open(self._path, 'r', encoding='utf-8') as f:
            self._data = yaml.safe_load(f) or {}

    @classmethod
    def instance(cls) -> 'MultiphaseOptionsRegistry':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls):
        cls._instance = None

    def data(self) -> dict[str, Any]:
        return self._data

    def model_options(self) -> dict[str, Any]:
        return self._data.get('models', {})

    def vof_options(self) -> dict[str, Any]:
        return self._data.get('vof', {})

    def drift_flux_options(self) -> dict[str, Any]:
        return self._data.get('driftFlux', {})

    def euler_options(self) -> dict[str, Any]:
        return self._data.get('eulerEuler', {})

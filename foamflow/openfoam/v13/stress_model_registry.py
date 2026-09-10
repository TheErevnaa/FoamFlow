# -*- coding: utf-8 -*-
"""Registry of OpenFOAM v13 laminar stress models (viscoelastic / generalised
Newtonian), loaded from resources/configurations/openfoam_v13_stress_models.yaml.

Used by the momentum-transport writers and the GUI so that the set of supported
per-phase stress models is data, not code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml


@dataclass(frozen=True)
class StressModelEntry:
    key: str
    openfoam_type: str
    label: str
    family: str
    coeff_path: Optional[str] = None
    needs_stress_field: bool = False
    coefficients: dict[str, Any] = field(default_factory=dict)
    #: Only populated for generalisedNewtonian — selectable viscosity sub-models.
    viscosity_models: dict[str, Any] = field(default_factory=dict)


class StressModelRegistry:
    _instance: Optional['StressModelRegistry'] = None
    _DEFAULT_PATH = (
        Path(__file__).resolve().parents[3]
        / 'resources' / 'configurations' / 'openfoam_v13_stress_models.yaml'
    )

    def __init__(self, path: Optional[Path] = None):
        self._path = path or self._DEFAULT_PATH
        self._models: dict[str, StressModelEntry] = {}
        self._load()

    @classmethod
    def instance(cls) -> 'StressModelRegistry':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls):
        cls._instance = None

    def _load(self):
        with open(self._path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        for key, raw in (data.get('models') or {}).items():
            self._models[key] = StressModelEntry(
                key=key,
                openfoam_type=raw.get('openfoam_type', key),
                label=raw.get('label', key),
                family=raw.get('family', ''),
                coeff_path=raw.get('coeff_path'),
                needs_stress_field=bool(raw.get('needs_stress_field', False)),
                coefficients=raw.get('coefficients', {}) or {},
                viscosity_models=raw.get('viscosity_models', {}) or {},
            )

    def all(self) -> list[StressModelEntry]:
        return list(self._models.values())

    def get(self, key: str) -> Optional[StressModelEntry]:
        entry = self._models.get(key)
        if entry is None:
            for e in self._models.values():
                if e.openfoam_type == key:
                    return e
        return entry

    def needs_stress_field(self, key: str) -> bool:
        """True if the model (by key or OF type) solves a sigma.<phase> field."""
        entry = self.get(key)
        return bool(entry.needs_stress_field) if entry else False

    def is_viscoelastic(self, key: str) -> bool:
        entry = self.get(key)
        return bool(entry and entry.family == 'viscoelastic')

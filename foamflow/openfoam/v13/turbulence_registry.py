# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from foamflow.openfoam.v13.turbulence_families import narrow_to_active_multiphase
import yaml


@dataclass(frozen=True)
class SimulationTypeEntry:
    key: str
    label: str
    dictionary: str
    required_keys: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TurbulenceModelEntry:
    key: str
    simulation_type: str
    label: str
    family: str
    solver_families: list[str] = field(default_factory=list)
    required_fields: list[str] = field(default_factory=list)
    coeff_path: Optional[str] = None
    coefficients: dict[str, Any] = field(default_factory=dict)
    # gui_status: 'implemented' (must be selectable in the dialog) or
    # 'hidden' (deliberately not exposed; gui_reason explains why). The
    # reachability test enforces that every 'implemented' model round-trips.
    gui_status: str = 'implemented'
    gui_reason: str = ''
    libs: list[str] = field(default_factory=list)  # MOD-030: controlDict libs (bare names)


class TurbulenceRegistry:
    _instance: Optional['TurbulenceRegistry'] = None
    _DEFAULT_PATH = (
        Path(__file__).resolve().parents[3]
        / 'resources' / 'configurations' / 'openfoam_v13_turbulence_options.yaml'
    )

    def __init__(self, path: Optional[Path] = None):
        self._path = path or self._DEFAULT_PATH
        self._simulation_types: dict[str, SimulationTypeEntry] = {}
        self._models: dict[str, TurbulenceModelEntry] = {}
        self._load()

    @classmethod
    def instance(cls) -> 'TurbulenceRegistry':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls):
        cls._instance = None

    def _load(self):
        with open(self._path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}

        for key, raw in (data.get('simulationTypes') or {}).items():
            self._simulation_types[key] = SimulationTypeEntry(
                key=key,
                label=raw.get('label', key),
                dictionary=raw.get('dictionary', key),
                required_keys=raw.get('requiredKeys', [])
            )

        for key, raw in (data.get('models') or {}).items():
            self._models[key] = TurbulenceModelEntry(
                key=key,
                simulation_type=raw.get('simulationType', ''),
                label=raw.get('label', key),
                family=raw.get('family', ''),
                solver_families=raw.get('solverFamilies', []),
                required_fields=raw.get('requiredFields', []),
                coeff_path=raw.get('coeff_path'),
                coefficients=raw.get('coefficients', {}) or {},
                gui_status=raw.get('gui_status', 'implemented'),
                gui_reason=raw.get('gui_reason', ''),
                libs=list(raw.get('libs') or []),
            )

    def all_simulation_types(self) -> list[SimulationTypeEntry]:
        return list(self._simulation_types.values())

    def get_simulation_type(self, key: str) -> Optional[SimulationTypeEntry]:
        return self._simulation_types.get(key)

    def all_models(self) -> list[TurbulenceModelEntry]:
        return list(self._models.values())

    def get_model(self, key: str) -> Optional[TurbulenceModelEntry]:
        return self._models.get(key)

    def get_models(self, simulation_type: Optional[str] = None, solver_family: Optional[str] = None) -> list[TurbulenceModelEntry]:
        models = self.all_models()
        if simulation_type:
            models = [m for m in models if m.simulation_type == simulation_type]
        if solver_family:
            models = [m for m in models if solver_family in m.solver_families]
        return narrow_to_active_multiphase(models, solver_family)  # LWB-048

    def implemented_models(self) -> list[TurbulenceModelEntry]:
        """Models that must be selectable in the GUI (gui_status == implemented)."""
        return [m for m in self.all_models() if m.gui_status == 'implemented']

    def get_required_fields(self, model_key: str, energy_on: bool = False, species_on: bool = False) -> list[str]:
        model = self.get_model(model_key)
        if not model:
            return []
        fields = list(model.required_fields)
        if model_key != 'laminar' and energy_on:
            fields.append('alphat')
        return fields

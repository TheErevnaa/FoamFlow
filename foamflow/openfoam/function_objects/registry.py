# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


_REGISTRY_PATH = (
    Path(__file__).resolve().parents[3]
    / 'resources'
    / 'configurations'
    / 'openfoam_v13_function_objects.yaml'
)

_MONITOR_GROUP_ORDER = (
    'Forces',
    'Probes',
    'Surface',
    'Volume',
    'Field Statistics',
    'Derived Fields',
    'Expressions',
)


@dataclass(frozen=True)
class FunctionObjectGui:
    monitor_group: str | None = None
    monitor_action: str | None = None
    report_button: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> 'FunctionObjectGui':
        data = data or {}
        return cls(
            monitor_group=data.get('monitor_group'),
            monitor_action=data.get('monitor_action'),
            report_button=data.get('report_button'),
        )


@dataclass(frozen=True)
class FunctionObjectSpec:
    key: str
    type: str
    category: str
    display_name: str
    description: str
    scope: str
    workflows: tuple[str, ...]
    gui: FunctionObjectGui
    writer_functions: dict[str, str] = field(default_factory=dict)
    required_inputs: tuple[str, ...] = ()
    optional_inputs: tuple[str, ...] = ()
    output_path: str = ''
    validation_status: str = 'unknown'

    @classmethod
    def from_dict(cls, key: str, data: dict[str, Any]) -> 'FunctionObjectSpec':
        return cls(
            key=key,
            type=data['type'],
            category=data['category'],
            display_name=data['display_name'],
            description=data.get('description', ''),
            scope=data.get('scope', ''),
            workflows=tuple(data.get('workflows', ())),
            gui=FunctionObjectGui.from_dict(data.get('gui')),
            writer_functions=dict(data.get('writer_functions', {})),
            required_inputs=tuple(data.get('required_inputs', ())),
            optional_inputs=tuple(data.get('optional_inputs', ())),
            output_path=data.get('output_path', ''),
            validation_status=data.get('validation_status', 'unknown'),
        )

    def supports_workflow(self, workflow: str) -> bool:
        return workflow in self.workflows

    @property
    def is_gui_implemented(self) -> bool:
        return self.validation_status in {'implemented', 'implemented_backend'}


class FunctionObjectRegistry:
    def __init__(self, path: Path = _REGISTRY_PATH):
        self._path = path
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}

        self.version = data.get('version')
        self.backend = data.get('backend', 'openfoam_v13')
        self._items = {
            key: FunctionObjectSpec.from_dict(key, value)
            for key, value in (data.get('function_objects') or {}).items()
        }

    def all(self) -> list[FunctionObjectSpec]:
        return sorted(self._items.values(), key=lambda item: (item.category, item.display_name))

    def get(self, key: str) -> FunctionObjectSpec:
        return self._items[key]

    def by_workflow(self, workflow: str) -> list[FunctionObjectSpec]:
        return [item for item in self.all() if item.supports_workflow(workflow)]

    def by_category(self, category: str, workflow: str | None = None) -> list[FunctionObjectSpec]:
        items = [item for item in self.all() if item.category == category]
        if workflow:
            items = [item for item in items if item.supports_workflow(workflow)]
        return items

    def monitor_groups(self) -> dict[str, list[FunctionObjectSpec]]:
        groups: dict[str, list[FunctionObjectSpec]] = {}
        for item in self.by_workflow('monitor'):
            group = item.gui.monitor_group
            if not group:
                continue
            groups.setdefault(group, []).append(item)
        return {
            group: groups[group]
            for group in _MONITOR_GROUP_ORDER
            if group in groups
        } | {
            group: groups[group]
            for group in sorted(groups)
            if group not in _MONITOR_GROUP_ORDER
        }

    def report_buttons(self) -> dict[str, list[FunctionObjectSpec]]:
        buttons: dict[str, list[FunctionObjectSpec]] = {}
        for item in self.by_workflow('report'):
            button = item.gui.report_button
            if not button:
                continue
            buttons.setdefault(button, []).append(item)
        return buttons


@lru_cache(maxsize=1)
def get_function_object_registry() -> FunctionObjectRegistry:
    return FunctionObjectRegistry()

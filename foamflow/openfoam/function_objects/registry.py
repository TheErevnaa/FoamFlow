# -*- coding: utf-8 -*-
from __future__ import annotations

import logging; from foamflow.openfoam.generation_report import writer_fault
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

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
        # R2-fix5 KFOS BFS-083/084: the typed function objects come from the generic_fo table
        from foamflow.openfoam.function_objects.generic_fo import registryEntries
        for key, value in registryEntries().items():
            self._items.setdefault(key, FunctionObjectSpec.from_dict(key, value))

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


# Function objects that read the flow solution -- U, the flux phi, or the
# momentum transport model -- of the region they run in. v13's `solid` module
# owns none of them, so each aborts at its first execution there (age.C looks
# up `phi`: "request for surfaceScalarField phi from objectRegistry panel
# failed").
FLOW_SOLUTION_KEYS = frozenset({
    'age', 'vorticity', 'Q', 'MachNo', 'pressure_total', 'CourantNo',
    'wallShearStress', 'yPlus', 'turbulenceFields',
})


def region_refusal(key: str, rname: str, db=None) -> str:
    """Why v13 cannot run function object `key` in region `rname`, or ''.

    Answers only what was seen to abort under v13; a probe that cannot
    resolve the region says nothing rather than blocking a monitor v13 may
    well accept.
    """
    from foamflow.base.material.material import Phase
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB

    try:
        db = db or coredb.CoreDB()
        regions = list(db.getRegions())
        if not rname:
            if len(regions) != 1:
                return ''
            rname = regions[0]
        if RegionDB.getPhase(rname) == Phase.SOLID:
            module = 'solid'
        elif ModelsDB.isFilmRegion(rname, db=db):
            module = 'film'
        else:
            module = 'fluid'
        energy = ModelsDB.isEnergyModelOn(db)
    except Exception as exc:                                          # noqa: BLE001
        writer_fault('registry.region_refusal', exc); logger.debug('function object region probe failed', exc_info=True)
        return ''

    label = rname or 'Default Region'
    if module == 'solid' and key in FLOW_SOLUTION_KEYS:
        return (f'Region "{label}" is a solid region. This function object '
                f'reads the flow solution (velocity, flux, turbulence) of its '
                f'region, and the OpenFOAM v13 solid solver has none, so the '
                f'run would stop at the first time step. Choose a fluid region.')
    if module == 'film' and key == 'age':
        return (f'Region "{label}" is a film region. Age of fluid solves its '
                f'own equation in the region it runs in, and the film region '
                f'has no "age" linear solver, so OpenFOAM v13 would stop at '
                f'the first time step. Choose a fluid region.')
    if module == 'fluid' and key == 'wallHeatFlux' and not energy:
        return ('Wall Heat Flux reads the thermophysical transport model, '
                'which OpenFOAM v13 builds only when the energy equation is '
                'solved. Energy is off in this case, so the run would stop '
                '("Unable to find thermophysicalTransportModel"). Turn energy '
                'on in Models, or choose another function object.')
    return ''


# The names v13's turbulenceFields reads through its NamedEnums
# (turbulenceFields.C; kappaEff only for a compressible model). Any other name
# in `fields` aborts the run at the first execution.
TURBULENCE_FIELD_NAMES = ('k', 'epsilon', 'omega', 'nut', 'nuEff', 'R', 'kappaEff')

# Field pre-filled for a new monitor of `key`, where `p` would not run.
DEFAULT_FIELDS = {'turbulenceFields': 'nuEff'}


def fields_refusal(key: str, fields: list[str]) -> str:
    """Why v13 cannot run function object `key` over `fields`, or ''."""
    if key != 'turbulenceFields':
        return ''
    bad = [name for name in fields if name not in TURBULENCE_FIELD_NAMES]
    if not bad:
        return _model_held_fields_refusal(fields)
    return (f'Turbulence Fields stores turbulence quantities only '
            f'({", ".join(TURBULENCE_FIELD_NAMES)}); OpenFOAM v13 stops the '
            f'run on any other name. Remove: {", ".join(bad)}.')


# Fields a RAS model already holds under the same name. With `prefix` off,
# turbulenceFieldsTemplates.C stores each result under its bare name, so for
# one of these it finds the model's own field and assigns the model's value to
# it: "attempted assignment to self for field nut" (Phase 7 l5fix, I2).
MODEL_HELD_TURBULENCE_FIELDS = ('k', 'epsilon', 'omega', 'nut')


def _model_held_fields_refusal(fields: list[str]) -> str:
    held = [name for name in fields if name in MODEL_HELD_TURBULENCE_FIELDS]
    if not held:
        return ''
    return (f'The turbulence model already holds and writes '
            f'{", ".join(held)}. Turbulence Fields would store the same name '
            f'over it, which OpenFOAM v13 stops on ("attempted assignment to '
            f'self"). Use nuEff, R or kappaEff instead.')

# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import logging

import yaml

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CombustionModelEntry:
    key: str
    label: str
    openfoam_type: str
    solver_family: str
    requires: list[str] = field(default_factory=list)
    coeff_path: Optional[str] = None
    coefficients: dict[str, Any] = field(default_factory=dict)
    #: True only for models that integrate finite-rate (ODE) chemistry and
    #: therefore require a constant/chemistryProperties dictionary
    #: (laminar, PaSR, EDC). Single-step / mixture-fraction / flame-area
    #: models (infinitelyFastChemistry, diffusion, FSD) leave this False.
    uses_chemistry: bool = False


class CombustionRegistry:
    _instance: Optional['CombustionRegistry'] = None
    _DEFAULT_PATH = (
        Path(__file__).resolve().parents[3]
        / 'resources' / 'configurations' / 'openfoam_v13_combustion_models.yaml'
    )

    def __init__(self, path: Optional[Path] = None):
        self._path = path or self._DEFAULT_PATH
        self._models: dict[str, CombustionModelEntry] = {}
        self._load()

    @classmethod
    def instance(cls) -> 'CombustionRegistry':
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
            self._models[key] = CombustionModelEntry(
                key=key,
                label=raw.get('label', key),
                openfoam_type=raw.get('openfoam_type', key),
                solver_family=raw.get('solver_family', ''),
                requires=raw.get('requires', []),
                coeff_path=raw.get('coeff_path'),
                coefficients=raw.get('coefficients', {}) or {},
                uses_chemistry=bool(raw.get('uses_chemistry', False)),
            )

    def all(self) -> list[CombustionModelEntry]:
        return list(self._models.values())

    def get(self, key: str) -> Optional[CombustionModelEntry]:
        return self._models.get(key)

    def emitted_type(self, key: str) -> Optional[str]:
        """The v13 type name a stored GUI key is written into the case as.

        FF-0076. The stored token and the emitted type are different strings
        (`fsd` -> `FSD`), and that translation used to live only inside the
        dictionary writer. A second consumer was then written against the
        EMITTED spelling and compared it to the STORED one, so its guard was
        false for every selection the product can make -- and a false guard
        writes nothing and says nothing. Every consumer that has to ask which
        model is selected resolves through here, so a rename cannot leave one
        of them behind again.
        """
        entry = self._models.get(key)
        return entry.openfoam_type if entry else None

    def uses_chemistry(self, key: str) -> bool:
        """Whether the model (by registry key or OpenFOAM type) integrates
        finite-rate chemistry and thus needs constant/chemistryProperties."""
        entry = self._models.get(key)
        if entry is None:
            for e in self._models.values():
                if e.openfoam_type == key:
                    entry = e
                    break
        return bool(entry.uses_chemistry) if entry else False


def emitted_combustion_type(key: str) -> str:
    """Module-level form of `CombustionRegistry.emitted_type`, for the two
    guards outside this package that must agree with the writer.

    Falls back to the key itself when the registry cannot answer -- an
    unregistered key, or a registry that failed to load. That is exactly what a
    consumer comparing against the emitted spelling already had before FF-0076,
    so the fallback is never worse than the state this fix replaces, and it does
    not invent a second copy of the map to be wrong in a second way.
    """
    try:
        return CombustionRegistry.instance().emitted_type(key) or key
    except Exception:  # pragma: no cover - a registry that will not load
        return key


#: The workflows whose generated case carries a `constant/chemistryProperties`.
#:
#: FF-0037. Which file is written was being decided by the COMBUSTION MODEL and
#: what went in it by the WORKFLOW, from two leaves that never consult each
#: other; when they disagree the case gets a two-keyword dictionary with no
#: `chemistryType` and v13 stops in `basicChemistryModel::New`. Both gates now
#: read this one tuple.
#:
#: The set is the chemistry-capable subset of the three workflows
#: `species_combustion_dialog._updateTabStates` (`:950`) shows a combustion
#: group for -- `reactingMulticomponent`, `premixedXi`, `zoneCombustion`.
#: `premixedXi` is excluded because XiFluid's flame-wrinkling path integrates no
#: reactions and is served by a different adapter; `off` and
#: `nonReactingMulticomponent` are excluded because they have no combustion at
#: all. That dialog is the ONLY production writer of
#: `/models/combustionModels/model`, so deriving from the workflow is derived
#: from the same authoring path that set the model.
CHEMISTRY_WORKFLOWS = ('reactingMulticomponent', 'zoneCombustion')

#: v13's `zoneCombustion` is a wrapper: its constructor builds the real model
#: from a separate dictionary (`zoneCombustion.C:130-138`). This is where the
#: real model is stored.
ZONE_CHILD_XPATH = '/models/combustionModels/zoneCombustion/model'
ZONE_CHILD_DEFAULT = 'PaSR'


def combustion_key(name: str) -> Optional[str]:
    """The registry key for a model named by EITHER spelling.

    The stored zoneCombustion child is written by the dialog as
    `currentText()`, so it arrives in the emitted spelling (`PaSR`, `EDC`,
    `FSD`) while the rest of the product keys off `pasr`, `edc`, `fsd`. The
    translation is read out of the registry rather than written here as a
    literal map, for the reason FF-0043 records: a second copy of a mapping is a
    second thing to be wrong, and the two copies drift.
    """
    try:
        registry = CombustionRegistry.instance()
    except Exception:  # pragma: no cover - a registry that will not load
        logger.debug("combustion registry unavailable resolving %r", name)
        return None
    for entry in registry.all():
        if _key_of(entry) == name:
            return name
    for entry in registry.all():
        if entry.openfoam_type == name:
            return _key_of(entry)
    return None


def _key_of(entry) -> Optional[str]:
    """An entry's key, but only when it is a NAME.

    `openfoam_v13_combustion_models.yaml:5` writes the first model's key as an
    unquoted `off:`, which PyYAML resolves under YAML 1.1 to the boolean
    `False`. So one entry in the registry has `key is False` -- not a string any
    caller can look a model up by. Returning it would push a bool into every
    caller of this function under an `Optional[str]` annotation; it is dropped
    here instead, and the yaml itself is filed separately.
    """
    return entry.key if isinstance(entry.key, str) else None


def effective_combustion_model(combustion_model: str, db=None) -> str:
    """The model v13 will actually construct for `combustion_model`.

    FF-0047. `zoneCombustion` is a wrapper and not a combustion model in the
    sense that "does this model need chemistryProperties" means. Asking the
    wrapper made all five children the GUI offers fail -- the three chemistry
    children got no `chemistryProperties` at all, and the two single-step
    children got their reaction include appended to the wrapper's dictionary
    instead of the child's. Every question about what the model NEEDS goes
    through here first.

    Returns the argument unchanged for every other model, so a caller that is
    not looking at a wrapper is unaffected.
    """
    key = combustion_key(combustion_model) or combustion_model
    if key != 'zoneCombustion':
        return key
    child = None
    try:
        if db is None:
            from foamflow.coredb import coredb
            db = coredb.CoreDB()
        child = db.getValue(ZONE_CHILD_XPATH)
    except Exception as e:
        logger.debug("zoneCombustion child lookup failed: %s", e)
    child = child or ZONE_CHILD_DEFAULT
    return combustion_key(child) or child


#: Requirement tokens in a registry entry's `requires` list that name a
#: momentum-transport simulationType rather than a thermophysical capability.
#: Kept as a map so the yaml stays the only place a model's needs are written
#: down: giving some future model a `ras` requirement is then a one-line edit
#: to the yaml, and neither this module nor the checker gains a branch.
SIMULATION_TYPE_REQUIREMENTS = {'les': 'LES', 'ras': 'RAS'}


def required_simulation_type(combustion_model: str, db=None) -> Optional[str]:
    """The `constant/momentumTransport` simulationType this model demands.

    FF-0066. Returns `None` for every model that does not care, which is all of
    them but FSD today. The answer is read out of the registry's `requires`
    list, not written here as a literal, for the reason FF-0043 records: a
    second copy of a fact is a second thing to be wrong.

    The question goes through `effective_combustion_model` first, so FSD
    selected as a `zoneCombustion` CHILD is answered the same way as FSD
    selected directly -- the wrapper is not the model v13 constructs, and
    FF-0047 is the entry about what asking the wrapper costs.
    """
    key = effective_combustion_model(combustion_model, db)
    entry = CombustionRegistry.instance().get(key)
    if entry is None:
        return None
    for token in entry.requires:
        if token in SIMULATION_TYPE_REQUIREMENTS:
            return SIMULATION_TYPE_REQUIREMENTS[token]
    return None


def case_needs_chemistry_properties(combustion_model: str,
                                    workflow: Optional[str] = None,
                                    db=None) -> bool:
    """Whether this case must carry `constant/chemistryProperties`.

    FF-0037 correction (a), taken with FF-0047: the file is requested only when
    the workflow is one this product can fill the dictionary FOR, and only when
    the model that actually runs integrates finite-rate chemistry. Writing it
    outside `CHEMISTRY_WORKFLOWS` is what produced the unreadable two-keyword
    file; not writing it for a wrapper's chemistry child is what produced
    `cannot find file .../constant/chemistryProperties`.

    `ChemistryProperties.build` reads the same `CHEMISTRY_WORKFLOWS`, so the
    decision to WRITE the file and the decision about what goes IN it can no
    longer be taken from two different leaves.
    """
    if workflow is None:
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        workflow = SpeciesCombustionModelDB.getWorkflowType(db)
    if workflow not in CHEMISTRY_WORKFLOWS:
        return False
    return CombustionRegistry.instance().uses_chemistry(
        effective_combustion_model(combustion_model, db))

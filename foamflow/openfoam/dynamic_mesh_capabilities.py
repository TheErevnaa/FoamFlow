#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Dynamic Mesh Capability Catalog for OpenFOAM Foundation v13.

Loads ``openfoam_v13_dynamic_mesh_catalog.yaml`` and exposes a query API
so that GUI panels and the writer can ask whether a feature is supported,
visible, or blocked without embedding hard-coded string checks.

Usage::

    from foamflow.openfoam.dynamic_mesh_capabilities import DynamicMeshCapabilityCatalog

    catalog = DynamicMeshCapabilityCatalog.load()
    info = catalog.get_capability("refiner")       # -> CapabilityInfo | None
    if catalog.is_supported("refiner"):             # -> True
        ...
    blocked = catalog.blocked_diagnostics()         # list of (name, description)
    gui_list = catalog.list_capabilities("topo_changer", visible_only=True)

"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import yaml

_log = logging.getLogger(__name__)

_CATALOG_PATH = (
    Path(__file__).parent.parent.parent
    / "resources" / "configurations"
    / "openfoam_v13_dynamic_mesh_catalog.yaml"
)

# Support levels in ascending order of capability
_SUPPORTED_STATUSES = {"native", "partial", "import_workflow"}
_BLOCKED_STATUSES = {"blocked"}


@dataclass
class CapabilityInfo:
    """Description of one dynamic mesh capability entry."""

    name: str
    category: str           # mover | topo_changer | distributor | workflow | solver_flavor
    support: str            # native | partial | expert_raw | import_workflow | blocked
    backend_versions: list
    of_type: Optional[str]  # OpenFOAM dictionary 'type' keyword, None for workflows
    evidence: list          # canonical tutorial names
    incompatible: list      # other capability names that cannot coexist
    parallel_only: bool
    expert_only: bool
    gui_visible: bool
    description: str

    @property
    def is_supported(self) -> bool:
        return self.support in _SUPPORTED_STATUSES

    @property
    def is_blocked(self) -> bool:
        return self.support in _BLOCKED_STATUSES

    @property
    def is_native(self) -> bool:
        return self.support == "native"


class DynamicMeshCapabilityCatalog:
    """In-memory registry of dynamic mesh capabilities loaded from YAML.

    Instantiate via :meth:`load` (caches the singleton per process) or call
    ``DynamicMeshCapabilityCatalog(path)`` directly in tests.
    """

    _instance: Optional["DynamicMeshCapabilityCatalog"] = None

    def __init__(self, path: Path = _CATALOG_PATH):
        self._capabilities: dict[str, CapabilityInfo] = {}
        self._load(path)

    # ── Factory / singleton ───────────────────────────────────────────────

    @classmethod
    def load(cls) -> "DynamicMeshCapabilityCatalog":
        """Return the cached singleton; load from default YAML on first call."""
        if cls._instance is None:
            cls._instance = cls(_CATALOG_PATH)
        return cls._instance

    @classmethod
    def reload(cls) -> "DynamicMeshCapabilityCatalog":
        """Force a fresh load from disk (useful in tests)."""
        cls._instance = cls(_CATALOG_PATH)
        return cls._instance

    # ── Loading ───────────────────────────────────────────────────────────

    def _load(self, path: Path) -> None:
        if not path.is_file():
            _log.warning("Dynamic mesh catalog not found at %s", path)
            return
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            _log.error("Failed to load dynamic mesh catalog: %s", exc)
            return

        for name, entry in (raw.get("features") or {}).items():
            self._capabilities[name] = CapabilityInfo(
                name=name,
                category=entry.get("category", ""),
                support=entry.get("support", "blocked"),
                backend_versions=entry.get("backend_versions") or [],
                of_type=entry.get("of_type"),
                evidence=entry.get("evidence") or [],
                incompatible=entry.get("incompatible") or [],
                parallel_only=bool(entry.get("parallel_only", False)),
                expert_only=bool(entry.get("expert_only", False)),
                gui_visible=bool(entry.get("gui_visible", True)),
                description=(entry.get("description") or "").strip(),
            )

    # ── Query API ─────────────────────────────────────────────────────────

    def get_capability(self, name: str) -> Optional[CapabilityInfo]:
        """Return :class:`CapabilityInfo` for *name*, or ``None`` if unknown."""
        return self._capabilities.get(name)

    def is_supported(self, name: str, backend: str = "openfoam_v13") -> bool:
        """Return True if *name* is a native/partial/import_workflow capability."""
        info = self._capabilities.get(name)
        if info is None:
            return False
        if backend and info.backend_versions and backend not in info.backend_versions:
            return False
        return info.is_supported

    def is_blocked(self, name: str) -> bool:
        """Return True if *name* is explicitly blocked (Fluent-only, unsupported)."""
        info = self._capabilities.get(name)
        return info is not None and info.is_blocked

    def is_gui_visible(self, name: str) -> bool:
        """Return True if *name* should be shown in the GUI by default."""
        info = self._capabilities.get(name)
        return info is not None and info.gui_visible

    def list_capabilities(
        self,
        category: Optional[str] = None,
        visible_only: bool = False,
        supported_only: bool = False,
    ) -> List[CapabilityInfo]:
        """Return a list of capabilities, optionally filtered.

        Args:
            category:       Filter by category (mover, topo_changer, etc.).
            visible_only:   Exclude entries with ``gui_visible: false``.
            supported_only: Exclude blocked entries.
        """
        results = []
        for info in self._capabilities.values():
            if category and info.category != category:
                continue
            if visible_only and not info.gui_visible:
                continue
            if supported_only and not info.is_supported:
                continue
            results.append(info)
        return results

    def blocked_diagnostics(self) -> List[tuple]:
        """Return list of (name, description) for every blocked capability.

        Useful for the Fluent Assistant / preflight to explain what is not
        supported in OpenFOAM Foundation v13.
        """
        return [
            (info.name, info.description)
            for info in self._capabilities.values()
            if info.is_blocked
        ]

    def check_compatibility(self, selected: List[str]) -> List[str]:
        """Return a list of error strings for incompatible feature combinations.

        Args:
            selected: list of capability names currently active in the model.
        """
        errors = []
        selected_set = set(selected)
        for name in selected_set:
            info = self._capabilities.get(name)
            if info is None:
                continue
            for conflict in info.incompatible:
                if conflict in selected_set:
                    errors.append(
                        f"'{name}' is incompatible with '{conflict}'."
                    )
        return errors

    def diagnostic_for(self, name: str, backend: str = "openfoam_v13") -> str:
        """Return a human-readable diagnostic for an unsupported/unknown feature.

        Returns an empty string when the feature is fully supported.
        """
        info = self._capabilities.get(name)
        if info is None:
            return (
                f"'{name}' is not recognised in the OpenFOAM v13 dynamic mesh "
                f"catalog. Use expert raw dictionary mode if this is intentional."
            )
        if info.is_blocked:
            return (
                f"'{name}' is not available in OpenFOAM Foundation v13. "
                f"{info.description}"
            )
        if backend and info.backend_versions and backend not in info.backend_versions:
            return (
                f"'{name}' is not available for backend '{backend}'. "
                f"Supported backends: {info.backend_versions}."
            )
        if info.support == "partial":
            return (
                f"'{name}' is partially supported. {info.description}"
            )
        return ""

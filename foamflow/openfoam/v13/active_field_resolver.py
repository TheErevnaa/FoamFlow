# -*- coding: utf-8 -*-
"""
Active Field Resolver — Phase A.

Resolves the full set of initial fields that an adapter will write for a
given solver family + region configuration, enriched with field manifest
metadata (authoring_mode, category, gui_panel) and the coverage-decision
overlay (curated status for fields like flueGas).

Usage::

    from foamflow.openfoam.v13.case_spec import CaseSpec
    from foamflow.openfoam.v13.adapters import get_adapter
    from foamflow.openfoam.v13.active_field_resolver import ActiveFieldResolver

    spec = CaseSpec.from_db()
    adapter = get_adapter(spec.physics_family)
    resolver = ActiveFieldResolver(adapter, spec)
    fields = resolver.resolve(region_name)
    status = resolver.status_summary(region_name)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, TYPE_CHECKING

if TYPE_CHECKING:
    from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
    from foamflow.openfoam.v13.case_spec import CaseSpec

logger = logging.getLogger(__name__)


class ActiveFieldResolutionError(RuntimeError):
    """STB-09: the adapter could not list the initial fields of a region.

    Raised by ``ActiveFieldResolver.resolve_strict``. ``resolve`` keeps its
    old contract (an empty list) and records the error on the resolver, so a
    failure can be told apart from a region that legitimately has no fields.
    """

    def __init__(self, region: str, cause: BaseException) -> None:
        super().__init__(
            f"Could not resolve the initial fields of region {region!r}: "
            f"{type(cause).__name__}: {cause}")
        self.region = region
        self.cause = cause

# ---------------------------------------------------------------------------
# Path to decision overlay YAML (same constant used in audit tool)
# ---------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parents[4]  # repo root
_OVERLAY_PATH = (
    _ROOT / "resources" / "configurations" / "openfoam_v13_field_coverage_decisions.yaml"
)

# ---------------------------------------------------------------------------
# Category colour / navigation hints — used by the GUI widget
# ---------------------------------------------------------------------------
CATEGORY_COLOURS: Dict[str, str] = {
    "turbulence":    "#065f46",   # dark green
    "pressure":      "#6b21a8",   # purple
    "momentum":      "#1e40af",   # blue
    "thermal":       "#b45309",   # amber
    "multiphase":    "#9f1239",   # rose
    "species":       "#7c3aed",   # violet
    "combustion":    "#c2410c",   # orange
    "dynamic_mesh":  "#0e7490",   # cyan
    "scalar":        "#374151",   # gray
    "transport":     "#374151",   # gray
    "post":          "#94a3b8",   # slate
    "auxiliary":     "#64748b",   # muted
}

AUTHORING_MODE_COLOURS: Dict[str, str] = {
    "user_authored":     "#166534",   # green
    "generated_default": "#374151",   # dark gray
    "model_specific":    "#1e40af",   # blue
    "dynamic_pattern":   "#6b21a8",   # purple
    "output_only":       "#94a3b8",   # slate (greyed)
    "deferred":          "#92400e",   # amber (curated)
    "curated":           "#92400e",   # amber alias
}

# ---------------------------------------------------------------------------
# Navigation hints — maps base field name to (ui_attr, scroll_id)
# ---------------------------------------------------------------------------
FIELD_NAVIGATION_HINTS: Dict[str, Tuple[str, str]] = {
    "U":        ("_ui.velocity",          "velocity"),
    "p":        ("_ui.pressure",          "pressure"),
    "p_rgh":    ("_ui.pressure",          "pressure"),
    "ph_rgh":   ("_ui.pressure",          "pressure"),
    "T":        ("_ui.temperature",       "temperature"),
    "T.solid":  ("_ui.temperature",       "temperature"),
    "k":        ("_ui.turbulence",        "turbulence"),
    "epsilon":  ("_ui.turbulence",        "turbulence"),
    "omega":    ("_ui.turbulence",        "turbulence"),
    "nut":      ("_ui.turbulence",        "turbulence"),
    "mut":      ("_ui.turbulence",        "turbulence"),
    "nuTilda":  ("_ui.turbulence",        "turbulence"),
    "alpha":    ("_volumeFractionWidget", "volumeFraction"),
    "Yi":       ("_speciesWidget",        "species"),
    "Ydefault": ("_speciesWidget",        "species"),
    "tracer":   ("_scalarsWidget",        "scalars"),
    "s":        ("_scalarsWidget",        "scalars"),
}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ResolvedField:
    """A single initial field as it will be written to the 0/ directory."""
    canonical_name: str           # exact name written: "U.water", "k", "phi"
    base_name: str                # without phase: "U", "k", "phi"
    phase: Optional[str]          # "water" | None
    category: str                 # turbulence | pressure | momentum | thermal | …
    authoring_mode: str           # user_authored | generated_default | model_specific |
                                  # dynamic_pattern | output_only | deferred | curated
    gui_panel: str                # where in the GUI this field is configured
    nav_hint: Optional[str]       # scroll_id for Phase C navigation, or None
    is_output_only: bool          # phi, Phi, mag(U) — not user-editable
    is_phase_qualified: bool      # True if "." in canonical_name
    is_curated: bool              # flueGas etc. — planned but writer not yet wired


@dataclass
class FieldSetStatus:
    """Summary statistics for the compact always-visible badge."""
    total: int = 0
    user_authored: int = 0
    generated: int = 0            # generated_default + model_specific + dynamic_pattern
    output_only: int = 0
    curated: int = 0
    is_valid: bool = True
    # STB-09: set when the adapter raised, so "no fields" from a fault is
    # distinguishable from "no fields" by configuration.
    resolution_error: Optional[str] = None

    @property
    def label(self) -> str:
        parts = []
        if self.user_authored:
            parts.append(f"{self.user_authored} user-authored")
        if self.generated:
            parts.append(f"{self.generated} generated")
        if self.output_only:
            parts.append(f"{self.output_only} output-only")
        if self.curated:
            parts.append(f"{self.curated} curated")
        return " · ".join(parts) if parts else "no fields"

    @property
    def status_text(self) -> str:
        if not self.is_valid:
            return "Not configured"
        if self.total == 0:
            return "No fields resolved"
        return "Valid"


# ---------------------------------------------------------------------------
# Decision overlay loader (lightweight, cached per process)
# ---------------------------------------------------------------------------

_OVERLAY_CACHE: Optional[Dict[str, Dict[str, str]]] = None


def _load_overlay() -> Dict[str, Dict[str, str]]:
    global _OVERLAY_CACHE
    if _OVERLAY_CACHE is not None:
        return _OVERLAY_CACHE
    _OVERLAY_CACHE = {}
    try:
        import yaml
        if _OVERLAY_PATH.is_file():
            raw = yaml.safe_load(_OVERLAY_PATH.read_text(encoding="utf-8"))
            for entry in raw.get("field_decisions", []):
                name = entry.get("canonical_field", "").strip()
                if name:
                    _OVERLAY_CACHE[name] = {
                        "decision": str(entry.get("decision", "")),
                        "status":   str(entry.get("status", "")),
                        "authoring_mode": str(entry.get("authoring_mode", "")),
                    }
    except Exception:
        logger.warning("Could not read the field coverage decisions from %s; "
                       "curated/deferred field marks are not shown", _OVERLAY_PATH,
                       exc_info=True)
    return _OVERLAY_CACHE


# ---------------------------------------------------------------------------
# Category heuristics (fallback when field not in manifest)
# ---------------------------------------------------------------------------

_BASE_CATEGORY_MAP: Dict[str, str] = {
    "U":          "momentum",
    "p":          "pressure",
    "p_rgh":      "pressure",
    "ph_rgh":     "pressure",
    "T":          "thermal",
    # T.solid — porous solid-matrix temperature (non-LTE model).
    # Phase name "solid" is a fixed OF v13 convention (blockedChannel tutorial),
    # NOT a user-defined material phase name.  Distinct from T.air / T.water
    # (compressibleVoF) and T.particles (multiphaseEuler).
    "T.solid":    "thermal",
    "alpha":      "multiphase",
    "k":          "turbulence",
    "epsilon":    "turbulence",
    "omega":      "turbulence",
    "nut":        "turbulence",
    "mut":        "turbulence",
    "nuTilda":    "turbulence",
    "alphat":     "turbulence",
    "kt":         "turbulence",
    "kl":         "turbulence",
    "km":         "turbulence",
    "epsilonm":   "turbulence",
    "kappai":     "multiphase",
    "kappaDefault": "multiphase",
    "f":          "turbulence",
    "fDefault":   "multiphase",
    "Theta":      "multiphase",
    "sigma":      "multiphase",
    "phi":        "post",
    "Phi":        "post",
    "mag(U)":     "post",
    "Ydefault":   "species",
    "tracer":     "scalar",
    "s":          "scalar",
    "flueGas":    "scalar",
    "egr":        "combustion",
    "ft":         "combustion",
    "fu":         "combustion",
    "FSDomega":   "combustion",
    "pointMotionU":  "dynamic_mesh",
    "pointMotionUx": "dynamic_mesh",
    "mu":         "transport",
    "D":          "displacement",
}

_BASE_AUTHORING_MAP: Dict[str, str] = {
    "U":       "user_authored",
    "p":       "user_authored",
    "p_rgh":   "user_authored",
    "T":       "user_authored",
    # T.solid is model_specific — written only when porous non-LTE is active
    "T.solid": "model_specific",
    "alpha":   "user_authored",
    "phi":     "output_only",
    "Phi":     "output_only",
    "mag(U)":  "output_only",
    "flueGas": "deferred",
}

_OUTPUT_ONLY = {"phi", "Phi", "mag(U)"}
_CURATED_STATUSES = {"curated", "deferred"}


# ---------------------------------------------------------------------------
# ActiveFieldResolver
# ---------------------------------------------------------------------------

class ActiveFieldResolver:
    """
    Resolves the active field set for a given adapter + CaseSpec.

    The resolver calls ``adapter.required_initial_fields(spec, region)``
    and enriches each field name with:

    - Manifest metadata (category, authoring_mode, gui_panel) from
      ``foamflow.openfoam.v13.field_manifest``
    - Decision overlay data (curated/deferred status) from
      ``openfoam_v13_field_coverage_decisions.yaml``
    - Navigation hints for Phase C row-click navigation
    """

    def __init__(self, adapter: "SolverFamilyAdapter", spec: "CaseSpec") -> None:
        self._adapter = adapter
        self._spec = spec
        self._manifest_lookup: Dict[str, object] = {}
        self._overlay = _load_overlay()
        self._build_manifest_lookup()

    @property
    def resolution_errors(self) -> Dict[str, ActiveFieldResolutionError]:
        """STB-09: region -> error of the last failed resolve() of that region."""
        return self.__dict__.setdefault('_resolution_errors', {})

    def _build_manifest_lookup(self) -> None:
        try:
            from foamflow.openfoam.v13.field_manifest import get_manifest
            for entry in get_manifest():
                self._manifest_lookup[entry.canonical_name] = entry
        except Exception:
            logger.warning("Could not load the field manifest; field categories "
                           "fall back to built-in defaults", exc_info=True)

    def resolve(self, region: str) -> List[ResolvedField]:
        """Return the full ordered resolved field list for *region*.

        On an adapter error this logs the error with its traceback, records it
        in ``resolution_errors[region]`` and returns ``[]`` (the old contract).
        Use ``resolve_strict`` to get the error raised instead.
        """
        try:
            result = self.resolve_strict(region)
        except ActiveFieldResolutionError as e:
            logger.warning("%s", e, exc_info=e.cause)
            self.resolution_errors[region] = e
            return []
        self.resolution_errors.pop(region, None)
        return result

    def resolve_strict(self, region: str) -> List[ResolvedField]:
        """As ``resolve``, but raise ``ActiveFieldResolutionError`` on an adapter error."""
        try:
            names = self._adapter.required_initial_fields(self._spec, region)
        except Exception as e:
            raise ActiveFieldResolutionError(region, e) from e

        result: List[ResolvedField] = []
        for name in names:
            result.append(self._enrich(name))
        return result

    def resolve_all(self) -> Dict[str, List[ResolvedField]]:
        """Return {region_name: [ResolvedField]} for all spec regions."""
        return {r: self.resolve(r) for r in (self._spec.regions or [""])}

    def status_summary(self, region: str) -> FieldSetStatus:
        """Return a FieldSetStatus badge summary for *region*."""
        fields = self.resolve(region)
        status = FieldSetStatus()
        status.total = len(fields)
        status.is_valid = status.total > 0
        error = self.resolution_errors.get(region)
        if error is not None:
            status.resolution_error = str(error)
        for f in fields:
            if f.is_output_only:
                status.output_only += 1
            elif f.is_curated:
                status.curated += 1
            elif f.authoring_mode == "user_authored":
                status.user_authored += 1
            else:
                status.generated += 1
        return status

    # ------------------------------------------------------------------
    # Internal enrichment
    # ------------------------------------------------------------------

    def _enrich(self, canonical_name: str) -> ResolvedField:
        base, phase = self._split_phase(canonical_name)

        # 1. Try exact match in manifest first, then base name
        manifest_spec = (
            self._manifest_lookup.get(canonical_name)
            or self._manifest_lookup.get(base)
        )

        # 2. Try overlay
        overlay = self._overlay.get(canonical_name) or self._overlay.get(base) or {}
        overlay_status = overlay.get("status", "")

        # 3. Determine fields
        if manifest_spec:
            category = manifest_spec.category  # type: ignore[union-attr]
            authoring_mode = manifest_spec.authoring_mode  # type: ignore[union-attr]
            gui_panel = manifest_spec.gui_panel  # type: ignore[union-attr]
        else:
            category = _BASE_CATEGORY_MAP.get(canonical_name) or _BASE_CATEGORY_MAP.get(base) or ("species" if _is_species_field(self._spec, base) else "auxiliary")  # FA-A27-13
            authoring_mode = _BASE_AUTHORING_MAP.get(canonical_name) or _BASE_AUTHORING_MAP.get(base, "generated_default")  # FA-A27-13: T.solid before T
            gui_panel = ""

        # 4. Override authoring_mode when overlay marks it as curated/deferred
        if overlay_status in _CURATED_STATUSES:
            authoring_mode = "deferred"

        is_output_only = canonical_name in _OUTPUT_ONLY or base in _OUTPUT_ONLY
        is_curated = authoring_mode in ("deferred",) and overlay_status in _CURATED_STATUSES

        # 5. Nav hint (Phase C)
        nav_hint = FIELD_NAVIGATION_HINTS.get(canonical_name) or FIELD_NAVIGATION_HINTS.get(base) or (FIELD_NAVIGATION_HINTS["Yi"] if _is_species_field(self._spec, base) else None)  # FA-A27-13
        nav_hint_id = nav_hint[1] if nav_hint else None

        return ResolvedField(
            canonical_name=canonical_name,
            base_name=base,
            phase=phase,
            category=category,
            authoring_mode=authoring_mode,
            gui_panel=gui_panel,
            nav_hint=nav_hint_id,
            is_output_only=is_output_only,
            is_phase_qualified=phase is not None,
            is_curated=is_curated,
        )

    @staticmethod
    def _split_phase(name: str) -> Tuple[str, Optional[str]]:
        if "." in name:
            base, phase = name.split(".", 1)
            return base, phase
        return name, None


# Every point-motion field a v13 motion solver can read, not only the x
# component: velocityComponentLaplacian reads "pointMotionU" + component and
# displacementComponentLaplacian "pointDisplacement" + component (x, y or z).
# Added here, after the class, so no line above moves (test_no_silent_excepts
# pins its allowances by line number).
_BASE_CATEGORY_MAP.update({
    "pointMotionUy":      "dynamic_mesh",
    "pointMotionUz":      "dynamic_mesh",
    "pointDisplacement":  "dynamic_mesh",
    "pointDisplacementx": "dynamic_mesh",
    "pointDisplacementy": "dynamic_mesh",
    "pointDisplacementz": "dynamic_mesh",
})


def _is_species_field(spec, base: str) -> bool:
    """FA-A27-13: v13 names a species field after its specie (CH4, O2, ...;
    there is no 0/Yi file), so a field is a species field when its base name
    is a specie of the case's mixture in any region."""
    if not getattr(spec, "species_on", False):
        return False
    return any(base in (names or []) for names in (getattr(spec, "species_by_region", None) or {}).values())

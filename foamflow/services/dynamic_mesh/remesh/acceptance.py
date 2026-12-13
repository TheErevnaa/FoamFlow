"""Acceptance criteria of a remesh event as inputs (user decision 2026-11-02, planning package A).

Every threshold is a GUI setting (Acceptance tab of the Moving-Body Remeshing panel, ``RemeshSettings`` group
``acceptance``) and this module turns the settings into the objects the gates read: ``ValidationThresholds``
(recovery.py), the coverage and volume tolerances of ``StepsConfig`` (steps.py) and the backend quality limits.
The same defaults are read by the validation ladder (``remesh_validation/ladder/summary.py``) through ``DEFAULTS``.

Sources of the defaults (``SOURCES`` carries the same text for the tooltips, one place):

* non-orthogonality target 65 degrees: ``maxNonOrtho 65`` in OpenFOAM 13 ``etc/caseDicts/mesh/generation/
  meshQualityDict.cfg`` (the meshQualityControls snappyHexMesh includes); the repo's WORLD_CLASS_PLAN section 2
  scorecard uses the same 65.
* non-orthogonality fail line 70 degrees: ``scalar nonOrthThreshold = 70`` in OpenFOAM 13
  ``applications/utilities/mesh/manipulation/checkMesh/checkMesh.C`` (option ``-nonOrthThreshold``); faces above it are
  "severely non-orthogonal" (``src/meshCheck/polyMeshCheck/polyMeshCheck.C``) and fail the mesh. The fail line is
  handed to checkMesh as ``-nonOrthThreshold`` when it differs, so "Mesh OK" follows the setting. Above 90 degrees
  checkMesh reports a hard error, so the fail line cannot be set above 90.
* skewness 4: ``scalar skewThreshold = 4`` in the same checkMesh.C (option ``-skewThreshold``; "highly skew faces");
  ``maxInternalSkewness 4`` in meshQualityDict.cfg.
* aspect ratio 1000: ``aspectThreshold = 1000`` in OpenFOAM 13 ``src/meshCheck/checkGeometry.C`` and
  ``ValidationThresholds.max_aspect_ratio`` since WP0a (recovery.py).
* interface coverage 99.5 %: ``steps.COVERAGE_TOLERANCE`` (snappy and gmsh, eps 5e-3) set by planning/remesh_p0/
  PHASE3_INTERFACES.md; the product-case report (REPORT_product.md) names it "the 0.995 limit".
* conservation 1e-3: ``ValidationThresholds.conservation_relative`` since WP0a (REPORT_gates.md).
* volume tolerance 0.1 %: ``StepsConfig.volume_rtol`` 1e-3 for a snapped region (measured 7.6e-4 on a circle body in
  planning/remesh_p0/PHASE4_TRANSFER.md, "Replaced-volume tolerance"); the allowed mismatch of an event is this plus
  the coverage deficit the event passed, which is the 0.20 % seen in REPORT_product.md (0.1 % + 0.1 % deficit).
* continuity 1e-5: REPORT_gates.md (600 times above the worst healthy restart chunk 1.6e-8, 5 decades under a
  diverged one).
* cumulative drift 0.2 %: our measurement. The sum of the |volume mismatch| over the accepted events of 158 ladder
  and stress runs (one row.json per run, up to 13 events each) peaks at 2.6e-4 (0.026 %, the
  ``stress`` rung s2-0003, 2 events); the per-event median is 7.6e-6 and the per-event maximum 2.6e-4. The default
  is 8 times that peak and twice the per-event limit (0.1 %), so a run of ordinary events never reaches it while a
  systematic bias does. Commit of this module and the measurement script: see the report of rm-decisions.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Optional

#: defaults of the acceptance settings (== RemeshSettings defaults; a test keeps them in step)
DEFAULTS = {
    'non_ortho_target': 65.0, 'non_ortho_fail': 70.0, 'skew_fail': 4.0, 'max_aspect_ratio': 1000.0,
    'interface_coverage_min': 99.5, 'conservation_relative': 1e-3, 'volume_tolerance': 0.1,
    'max_continuity_error': 1e-5, 'max_cumulative_drift': 0.2,
    'reject_on_transfer_warning': True, 'reject_on_missing_continuity': True,
}

SOURCES = {
    'non_ortho_target': "OpenFOAM 13 meshQualityDict.cfg (snappyHexMesh quality controls): maxNonOrtho 65.",
    'non_ortho_fail': "OpenFOAM 13 checkMesh.C: nonOrthThreshold 70 degrees (severely non-orthogonal); above 90 "
                      "degrees checkMesh reports a hard error. snappyHexMesh's maxNonOrtho is kept 5 degrees "
                      "under it (65 at the default 70, OpenFOAM 13 meshQualityDict.cfg).",
    'skew_fail': "OpenFOAM 13 checkMesh.C: skewThreshold 4 (highly skew faces). snappyHexMesh's "
                 "maxInternalSkewness follows it (4 at the default, OpenFOAM 13 meshQualityDict.cfg).",
    'max_aspect_ratio': "OpenFOAM 13 checkGeometry.C: aspectThreshold 1000; our gate since WP0a (REPORT_gates).",
    'interface_coverage_min': "Coverage tolerance 5e-3 of the snappy and gmsh interfaces "
                              "(steps.COVERAGE_TOLERANCE, PHASE3_INTERFACES.md).",
    'conservation_relative': "Our gate since WP0a (REPORT_gates): 1e-3 of the conserved quantity per event.",
    'volume_tolerance': "Measured 7.6e-4 on a snapped circle body (PHASE4_TRANSFER.md); the event's own "
                        "allowance adds the coverage deficit (0.2 % seen in REPORT_product).",
    'max_continuity_error': "REPORT_gates: 600 times the worst healthy restart chunk (1.6e-8), 5 decades under a "
                            "diverged one.",
    'max_cumulative_drift': "Our measurement: the largest sum of the volume mismatch (relative to each window, before the sum was taken "
                            "as a fraction of the domain volume) over the accepted events of 158 ladder and stress runs is "
                            "0.026 %; the default is 8 times that and twice the per-event limit.",
}


def pct(value: float) -> float:
    """A percentage setting as a fraction."""
    return float(value) / 100.0


def validation_from_settings(settings, **overrides):
    """``ValidationThresholds`` of a ``RemeshSettings`` (the acceptance group and the restart continuity limit)."""
    from foamflow.services.dynamic_mesh.remesh.recovery import ValidationThresholds
    kw = dict(max_non_orthogonality=settings.non_ortho_fail, non_orthogonality_target=settings.non_ortho_target,
              max_skewness=settings.skew_fail, max_aspect_ratio=settings.max_aspect_ratio,
              conservation_relative=settings.conservation_relative,
              min_coverage=pct(settings.interface_coverage_min) - 1e-12,     # float slack: 1 - 5e-3 vs 0.995
              max_continuity_error=settings.recovery.max_continuity_error,
              reject_on_transfer_warning=settings.reject_on_transfer_warning,
              reject_on_missing_continuity=settings.reject_on_missing_continuity)
    kw.update(overrides)
    return ValidationThresholds(**kw)


def apply_to_steps_config(cfg, settings) -> None:
    """Coverage and volume tolerances of the transfer. A value equal to the default leaves the generator's own
    table in force (strict 1e-6 for an unknown generator in the tests), so a default project behaves as before."""
    if abs(settings.interface_coverage_min - DEFAULTS['interface_coverage_min']) > 1e-12:
        cfg.coverage_eps = 1.0 - pct(settings.interface_coverage_min)
    if abs(settings.volume_tolerance - DEFAULTS['volume_tolerance']) > 1e-12:
        cfg.volume_rtol_override = pct(settings.volume_tolerance)


def quality_limits(settings) -> dict:
    """The ``qualityLimits`` entry of the backend settings: the mesh the backend accepts is judged by the fail line."""
    return {'maxNonOrthogonality': float(settings.non_ortho_fail), 'maxSkewness': float(settings.skew_fail)}


# --------------------------------------------------------------------------
# tiers (the ladder verdict and the event flag read the same function)
# --------------------------------------------------------------------------

PASS, ACCEPTABLE, FAIL = 'PASS', 'ACCEPTABLE', 'FAIL'


def tier(value, target: float, fail: float) -> Optional[str]:
    """PASS at or below ``target``, ACCEPTABLE between target and ``fail`` (inclusive), FAIL above; None when the value
    is missing or not finite (the caller decides: absence is not a pass)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    if v <= target:
        return PASS
    return ACCEPTABLE if v <= fail else FAIL


# --------------------------------------------------------------------------
# cumulative drift
# --------------------------------------------------------------------------

LEDGER = os.path.join('remesh', 'drift.json')


@dataclass
class DriftState:
    total: float = 0.0                      # sum of the |relative volume mismatch| of the accepted events (fraction)
    events: int = 0
    worst_event: float = 0.0


class DriftLedger:
    """The cumulative conservation drift of a run: the sum, over the accepted events, of the relative mismatch between
    the volume of the removed window and the rebuilt region. Under the preserve-constants policy that mismatch is the
    relative change of the window integral of every conserved quantity (CONSERVATION_CONTRACT.md), so the sum bounds
    the drift the events add up to. Kept in ``<case>/remesh/drift.json`` so a restarted run continues the sum."""

    def __init__(self, case_dir: str, limit_percent: float):
        self.path = os.path.join(str(case_dir), LEDGER)
        self.limit = pct(limit_percent)
        self.state = DriftState()
        try:
            with open(self.path, encoding='utf-8') as fh:
                d = json.load(fh)
            self.state = DriftState(float(d.get('total', 0.0)), int(d.get('events', 0)), float(d.get('worst_event', 0.0)))
        except (OSError, ValueError, TypeError):
            pass

    def add(self, event: str, volume_mismatch, share=None) -> Optional[str]:
        """Add an accepted event; the named-stop reason when the sum is over the limit, else None.

        ``volume_mismatch`` is relative to the removed window. ``share`` (window volume / domain volume, from the
        event's assembly record; None = 1, the earlier window-relative sum) scales it to the fraction of the domain
        volume the event created or removed, which is what a conserved domain integral drifts by. A window
        mismatch is summed over windows of different size, so only the domain-relative form adds up."""
        try:
            v = abs(float(volume_mismatch))
        except (TypeError, ValueError):
            v = 0.0
        try:
            sh = 1.0 if share is None else float(share)
        except (TypeError, ValueError):
            sh = 1.0
        if math.isfinite(sh) and 0.0 < sh < 1.0:
            v *= sh
        if not math.isfinite(v):
            v = 0.0
        self.state.total += v
        self.state.events += 1
        self.state.worst_event = max(self.state.worst_event, v)
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            from foamflow.core_utils.atomic_io import atomic_write_text  # FA-A61-2: no half file
            atomic_write_text(self.path, json.dumps({'total': self.state.total, 'events': self.state.events,
                                                     'worst_event': self.state.worst_event, 'last_event': event}))
        except OSError:
            pass
        if self.limit > 0.0 and self.state.total > self.limit:
            return (f'drift: the volume mismatch of {self.state.events} accepted events adds up to '
                    f'{100.0 * self.state.total:.3g} %, over the {100.0 * self.limit:.3g} % limit (event {event})')
        return None

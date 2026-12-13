"""Eligibility for moving-body local remeshing: provenance plus zone rules."""
from __future__ import annotations

from .contracts import (
    EligibilityReport, Generator, PolyMeshTopology, Remeshability, ZoneParameters, ZoneSet,
)
from .zones import build_zones


def zone_eligibility(mesh: PolyMeshTopology, bodies, params: ZoneParameters,
                     provenance_report: EligibilityReport | None = None,
                     zones: ZoneSet | None = None, robust=None) -> EligibilityReport:
    """Combine an optional provenance report with the zone rules.

    Pass `zones` to reuse an already built ZoneSet instead of rebuilding it.
    The result is INELIGIBLE if either part is; each failing rule carries a
    one-sentence explanation in RuleResult.detail.
    """
    if zones is None:
        zones = build_zones(mesh, bodies, params, robust=robust)  # FA-A77-3
    rules = list(zones.report.rules)
    generator = Generator.UNKNOWN
    missing: list = []
    status = zones.report.remeshability
    if provenance_report is not None:
        generator = provenance_report.generator
        missing = list(provenance_report.missing)
        rules = list(provenance_report.rules) + rules
        if provenance_report.remeshability is Remeshability.INELIGIBLE:
            status = Remeshability.INELIGIBLE
        elif status is Remeshability.ELIGIBLE:
            status = provenance_report.remeshability
    return EligibilityReport(remeshability=status, generator=generator, rules=rules, missing=missing)

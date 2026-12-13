# -*- coding: utf-8 -*-
"""AH MON (GUI deep audit 2026-11-13, P1-08 / P1-09): one flux basis for live surface
monitors and standalone reports.

``resolveMassFlux`` is the single resolver.  It is ``_quantity.massFlowBasis`` (the rule the
standalone Mass Flow report has used since GH UA U-3): the controlDict's live Mass Flow
monitor sums the field it names, the live chart shows its unit and note, and the absolute
mass weighting weights by ``mag(<that field>)``.  So a live chart and a report of one case
sum one flux field, in one unit, with one fallback note.

OpenFOAM v13 facts used here (read from /opt/openfoam13/src):
* surfaceFieldValue multiplies its weight fields as they are, signs included
  (surfaceFieldValue.C:779-783); ``average`` divides by stabilise(gSum(weights), vSmall)
  (surfaceFieldValueTemplates.C:246-249); there is no absolute-weight keyword.
* the ``mag`` function object accepts a surface field (mag/magTemplates.C:44-49) and
  registers ``mag(<field>)`` (fieldExpression.C result name).
* VoF modules register ``rhoPhi`` with NO_WRITE (VoFSolver.C:128-139): it is on disk only
  when the user writes it, so the resolver falls back to phi there and says so.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

#: |sum of weights| below this fraction of the sum of |weights| is a near-zero denominator
NEAR_ZERO_RATIO = 1e-3
#: below this a sum of weights is zero (v13 adds vSmall = 1e-300 and divides by it)
ZERO_DENOMINATOR = 1e-300


def resolveMassFlux(rname: str = ''):
    """The ``MassFlowBasis`` of region ``rname``: field summed, scale, unit, text and note."""
    from foamflow.services.results_api import _quantity
    return _quantity.massFlowBasis(rname or '')


def basisForSummedField(field: str, rname: str = ''):
    """The basis of a live mass-flow value whose .dat header says it summed ``field``.

    The controlDict names the resolver's field when it is generated; when the case changed
    since (rhoPhi written later, or no longer), the header is the truth: a sum of ``phi``
    where the resolver now picks ``rhoPhi`` is a volume flow, and a sum of ``rhoPhi`` is
    a mass flow in kg/s."""
    from foamflow.services.results_api._quantity import MassFlowBasis
    basis = resolveMassFlux(rname)
    if not field or field == basis.field:
        return basis
    if field == 'rhoPhi':
        return MassFlowBasis('rhoPhi', 1.0, 'kg/s', 'Mass flow rate (rhoPhi)',
                             'The running controlDict sums rhoPhi, the mass flux.')
    return MassFlowBasis('phi', 1.0, 'm³/s', 'Volume flow (phi)',
                         'The running controlDict sums phi, a volume flux on this case; generate the '
                         'case again to sum the mass flux ' + basis.field + '.')


@dataclass
class SurfaceWeight:
    """What a weighted surface report is weighted by."""
    field: str            # the weightField written ('phi', 'mag(rhoPhi)', ...)
    flux: str             # the flux field behind it ('' for custom weights)
    signed: bool
    note: str = ''
    fallback: bool = False


def surfaceWeight(reportType, rname: str = '', options: dict | None = None) -> SurfaceWeight:
    """The weight of ``reportType`` (``options['weightFields']`` replaces it, monitor_options)."""
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
    custom = [str(w) for w in (options or {}).get('weightFields') or [] if str(w)]
    if custom:
        return SurfaceWeight(' '.join(custom), '', True, 'custom weight fields (Advanced), multiplied')
    if reportType != SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE:
        return SurfaceWeight('phi', 'phi', True,
                             'the signed face flux phi: opposing flow cancels in the denominator')
    try:
        basis = resolveMassFlux(rname)
    except Exception:   # noqa: BLE001 - no case: the absolute volume or mass flux phi
        logger.debug('flux basis not resolved', exc_info=True)
        return SurfaceWeight('mag(phi)', 'phi', False,
                             'the flux basis could not be read; weighted by |phi|', True)
    if basis.field != 'phi':
        return SurfaceWeight(f'mag({basis.field})', basis.field, False,
                             f'the absolute mass flux |{basis.field}|')
    if basis.unit == 'kg/s' and basis.scale == 1.0:
        return SurfaceWeight('mag(phi)', 'phi', False, 'the absolute mass flux |phi|')
    if basis.unit == 'kg/s':
        return SurfaceWeight('mag(phi)', 'phi', False,
                             'phi is a volume flux; the constant reference density cancels in the '
                             'average, so |phi| weighting is |mass flux| weighting')
    return SurfaceWeight('mag(phi)', 'phi', False,
                         'fallback: the mass flux rhoPhi is not written, so the average is weighted '
                         'by the absolute volume flux |phi|', True)


def weightFieldText(reportType, rname: str = '', options: dict | None = None) -> str:
    """The dialog's "Weight field" line; '' for an unweighted report type."""
    from foamflow.openfoam.function_objects.surface_field_value import WEIGHTED_SURFACE_REPORT_TYPES
    if reportType not in WEIGHTED_SURFACE_REPORT_TYPES:
        return ''
    w = surfaceWeight(reportType, rname, options)
    return f'{w.field}: {w.note}'


def denominatorFields(reportType, rname: str = '', options: dict | None = None) -> list:
    """The fields the denominator companion sums for a mass weighting ([] when not watched):
    [mag(F)] for the absolute weight, [phi, mag(phi)] (net and scale) for the signed one."""
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
    if reportType not in (SurfaceReportType.MASS_WEIGHTED_AVERAGE, SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE):
        return []
    w = surfaceWeight(reportType, rname, options)
    if not w.flux:
        return []      # custom weights: the denominator is their product, not watched
    return [w.field, f'mag({w.flux})'] if w.signed else [w.field]


def denominatorState(signedSum, absSum=None, peak=None):
    """``'zero'`` / ``'near-zero'`` / None for a weighted average's denominator.

    ``absSum`` is the sum of |weights| (the scale of a signed weight); for an absolute weight
    pass the largest denominator seen so far as ``peak``."""
    try:
        s = abs(float(signedSum))
    except (TypeError, ValueError):
        return None
    if s != s:      # NaN
        return None
    if s <= ZERO_DENOMINATOR:
        return 'zero'
    scale = absSum if absSum is not None else peak
    try:
        scale = abs(float(scale)) if scale is not None else None
    except (TypeError, ValueError):
        scale = None
    if scale and s <= NEAR_ZERO_RATIO * scale:
        return 'near-zero'
    return None

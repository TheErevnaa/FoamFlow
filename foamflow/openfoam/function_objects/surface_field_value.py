#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from foamflow.openfoam.function_objects.cadence import monitorCadence
from foamflow.openfoam.function_objects.monitor_options import applySurfaceOptions


# OpenFOAM Foundation v13 surfaceFieldValue::operationTypeNames_ is
#   none sum sumMag orientedSum average areaAverage areaIntegrate min max
#   minMag maxMag CoV UI areaNormalAverage areaNormalIntegrate
# (surfaceFieldValue.H:202-222). It has no weighted*/absWeighted* operation
# names and no `writeLocation` entry -- weighting is expressed as a plain
# operation plus a `weightField`, which v13 folds into every operation
# (surfaceFieldValueTemplates.C: gSum(weights*values) etc.). So a report type
# is only offered here when it maps onto that set; the abs-weighted forms and
# the surface min/max *location* forms have no v13 realisation and are absent
# rather than silently degraded.
class SurfaceReportType(Enum):
    SUM = 'sum'
    SUM_MAG = 'sumMag'
    ORIENTED_SUM = 'orientedSum'
    AVERAGE = 'average'
    AREA_WEIGHTED_AVERAGE = 'areaWeightedAverage'
    MASS_WEIGHTED_AVERAGE = 'massWeightedAverage'
    WEIGHTED_SUM = 'weightedSum'
    WEIGHTED_AVERAGE = 'weightedAverage'
    WEIGHTED_AREA_AVERAGE = 'weightedAreaAverage'
    WEIGHTED_AREA_INTEGRATE = 'weightedAreaIntegrate'
    INTEGRAL = 'Integral'
    MASS_FLOW_RATE = 'massFlowRate'
    VOLUME_FLOW_RATE = 'volumeFlowRate'
    MINIMUM = 'minimum'
    MAXIMUM = 'maximum'
    COEFFICIENT_OF_VARIATION = 'cov'
    UNIFORMITY = 'uniformity'
    # R2-fix5 GFOS BFS-080: surfaceFieldValue.C:73-88 also has minMag, maxMag and areaNormalAverage
    MINIMUM_MAGNITUDE = 'minimumMagnitude'
    MAXIMUM_MAGNITUDE = 'maximumMagnitude'
    AREA_NORMAL_AVERAGE = 'areaNormalAverage'
    # AH MON P1-08: weighted by the ABSOLUTE mass flux, written as weightField mag(<flux>)
    # (v13 has no absolute-weight keyword; see massWeightField below). The stored
    # 'massWeightedAverage' keeps its signed-phi meaning under an honest name.
    ABS_MASS_WEIGHTED_AVERAGE = 'absMassWeightedAverage'
    # AK P303 (deep audit P3-03): net, forward, reverse and absolute flow of the face flux.
    # Two function objects (flow_operations.flowFunctionObjects: `sum` / `orientedSum` and
    # `sumMag`), four numbers; never written by the single-value writers below.
    FLOW_SPLIT = 'flowSplit'


SURFACE_MONITOR_OPERATION = {
    SurfaceReportType.SUM: 'sum',
    SurfaceReportType.SUM_MAG: 'sumMag',
    SurfaceReportType.ORIENTED_SUM: 'orientedSum',
    SurfaceReportType.AVERAGE: 'average',
    SurfaceReportType.AREA_WEIGHTED_AVERAGE: 'areaAverage',
    # The weighted forms below are the same v13 operation as their unweighted
    # counterpart; the weighting comes from the weightField added in
    # _foSurfaceFieldValueBase.
    SurfaceReportType.MASS_WEIGHTED_AVERAGE: 'average',
    SurfaceReportType.WEIGHTED_SUM: 'sum',
    SurfaceReportType.WEIGHTED_AVERAGE: 'average',
    SurfaceReportType.WEIGHTED_AREA_AVERAGE: 'areaAverage',
    SurfaceReportType.WEIGHTED_AREA_INTEGRATE: 'areaIntegrate',
    SurfaceReportType.INTEGRAL: 'areaIntegrate',
    SurfaceReportType.MASS_FLOW_RATE: 'sum',
    SurfaceReportType.VOLUME_FLOW_RATE: 'areaNormalIntegrate',
    SurfaceReportType.MINIMUM: 'min',
    SurfaceReportType.MAXIMUM: 'max',
    SurfaceReportType.COEFFICIENT_OF_VARIATION: 'CoV',
    SurfaceReportType.UNIFORMITY: 'UI',
    SurfaceReportType.MINIMUM_MAGNITUDE: 'minMag',
    SurfaceReportType.MAXIMUM_MAGNITUDE: 'maxMag',
    SurfaceReportType.AREA_NORMAL_AVERAGE: 'areaNormalAverage',
    SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE: 'average',
    # AK P303: the net entry's operation on patches (its companion runs sumMag; on a face
    # zone the net entry runs orientedSum). Only flowSplitFunctionObjects writes this type.
    SurfaceReportType.FLOW_SPLIT: 'sum',
}

# The report types that carry a weightField. Kept as one tuple so the patch and
# sampled-surface writers cannot drift apart.
WEIGHTED_SURFACE_REPORT_TYPES = (
    SurfaceReportType.MASS_WEIGHTED_AVERAGE,
    SurfaceReportType.WEIGHTED_SUM,
    SurfaceReportType.WEIGHTED_AVERAGE,
    SurfaceReportType.WEIGHTED_AREA_AVERAGE,
    SurfaceReportType.WEIGHTED_AREA_INTEGRATE,
    SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE,
)


def _foSurfaceFieldValueBase(surface: str, field: str, reportType: SurfaceReportType, rname: str) -> dict:
    if reportType == SurfaceReportType.FLOW_SPLIT:   # AK P303: two function objects, never one
        raise UnsupportedReportWeighting(FLOW_SPLIT_SINGLE_REFUSAL)
    data = {
        'type': 'surfaceFieldValue',

        # v13 selects by key: `patch <name>;` (selectionTypeNames.select) (GFX-007)
        'patch': surface,
        'surfaceFormat': 'none',
        'fields': [field],
        'operation': SURFACE_MONITOR_OPERATION[reportType],

        'writeFields': 'false',

        'log': 'false',
    }

    if reportType in WEIGHTED_SURFACE_REPORT_TYPES:
        data['weightField'] = massWeightField(reportType, rname)  # AH MON P1-08: 'phi', or mag(<mass flux>)

    if rname:
        data['region'] = rname

    return data


def foSurfaceFieldValueReport(surface: str, field: str, reportType: SurfaceReportType, rname: str, magCompanion: bool = False) -> dict:  # noqa: E501
    if reportType == SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE and not magCompanion:  # AK FU1: the caller wrote mag(<flux>)
        raise UnsupportedReportWeighting(ABS_WEIGHT_REPORT_REFUSAL)  # AH MON P1-08
    data = _foSurfaceFieldValueBase(surface, field, reportType, rname)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foSurfaceFieldValueMonitor(surface: str, field: str, reportType: SurfaceReportType, rname: str, interval: int,
                              writeControl: str = 'timeStep', options: dict | None = None) -> dict:
    data = _foSurfaceFieldValueBase(surface, field, reportType, rname)
    data.update(monitorCadence(interval, writeControl, options))  # R2-fix3 T GG-688; MA-046
    applySurfaceOptions(data, options)  # R2-fix5 GFOS MA-041 BFS-082 MA-047

    return data


# ---------------------------------------------------------------------- #
# surfaceFieldValue over a sampled surface (a scaffold cut: plane / iso),
# rather than a mesh boundary patch. The sampledSurface sub-dictionary is
# built per scaffold type (see scaffold_sampled_surface.scaffoldSampledSurface).
#
# GFX-022: OpenFOAM 13 selects by KEY (selectionTypeNames.select): the cut is
# the sub-dictionary `sampledSurface { type cutPlane; ... }`, named after the
# function object.  `regionType`, `name` and `sampledSurfaceDict` are the
# ESI/legacy spelling and are not read by v13.
#
# Only VOL fields can be sampled onto a sampledSurface (surfaceFieldValue
# getFieldValues: "Only vol fields can be sampled"), so every form that needs
# the face flux `phi` -- the phi-weighted report types and the mass flow rate
# (a sum of phi) -- has no equivalent here and is REFUSED explicitly rather
# than emitted to abort in the solver.  v13 weights are scalar fields only, so
# a mass weighting rho*(U & Sf) cannot be rebuilt from vol fields either.
# ---------------------------------------------------------------------- #
class UnsupportedSampledWeighting(ValueError):
    """A surface report that cannot be evaluated on a sampled surface."""


def sampledSurfaceRefusal(reportType: SurfaceReportType, field: str):
    """Why `reportType` of `field` cannot run on a sampled surface, or None.

    Exposed so a dialog can disable the choice instead of catching the raise."""
    if reportType in WEIGHTED_SURFACE_REPORT_TYPES:
        return (f'{reportType.value} weights by the face flux phi, a surface field; '
                'only vol fields can be sampled onto a cut surface')
    if reportType == SurfaceReportType.FLOW_SPLIT:   # AK P303: the reason flow_operations gives
        from foamflow.openfoam.function_objects.flow_operations import flowRefusal
        return flowRefusal('sampledSurface')
    if reportType == SurfaceReportType.MASS_FLOW_RATE or field == 'phi':
        return ('the mass flow rate sums the face flux phi, a surface field; '
                'only vol fields can be sampled onto a cut surface')
    return None


def _foSurfaceFieldValueSampledBase(name: str, sampledSurfaceDict: dict, field: str,
                                    reportType: SurfaceReportType, rname: str) -> dict:
    # `name` is kept for signature compatibility: v13 names the sampled
    # surface after the function object itself.
    refusal = sampledSurfaceRefusal(reportType, field)
    if refusal:
        raise UnsupportedSampledWeighting(f'surface report on sampled surface {name!r}: {refusal}')

    data = {
        'type': 'surfaceFieldValue',

        'sampledSurface': sampledSurfaceDict,
        'surfaceFormat': 'none',
        'fields': [field],
        'operation': SURFACE_MONITOR_OPERATION[reportType],

        'writeFields': 'false',

        'log': 'false',
    }

    if rname:
        data['region'] = rname

    return data


def foSurfaceFieldValueSampledReport(name: str, sampledSurfaceDict: dict, field: str,
                                     reportType: SurfaceReportType, rname: str) -> dict:
    data = _foSurfaceFieldValueSampledBase(name, sampledSurfaceDict, field, reportType, rname)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


# ---------------------------------------------------------------------- #
# AH MON P1-08: signed and absolute mass weighting.
#
# OpenFOAM v13 multiplies the weight fields as they are (surfaceFieldValue.C:779-783,
# `weights *= getFieldValues<scalar>(name)`) and `average` is
# gSum(weights*values)/stabilise(gSum(weights), vSmall) (surfaceFieldValueTemplates.C:
# 246-249).  It has no absolute-weight keyword, so the absolute weight is the field the
# v13 `mag` function object registers for a surface field (mag/magTemplates.C:44-49),
# named `mag(<flux>)` by fieldExpression.C, and a live monitor writes that companion
# function object before the monitor (control_dict surface-monitor code).
# ---------------------------------------------------------------------- #
class UnsupportedReportWeighting(ValueError):
    """A surface report type the standalone report path cannot evaluate."""


ABS_WEIGHT_REPORT_REFUSAL = (
    'Mass-Weighted Average weights by the absolute mass flux, the field mag(<flux>) that a '
    'companion mag function object makes during the run; this report path does not write that '
    'companion. Use the Quantities surface report, a live surface monitor, or Flux-Weighted Average (signed).')

#: The names this module gives two report types in place of their stored-value text.
SURFACE_REPORT_TEXT = {
    SurfaceReportType.MASS_WEIGHTED_AVERAGE: 'Flux-Weighted Average (signed)',
    SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE: 'Mass-Weighted Average',
}


def surfaceReportTypeText(reportType) -> str:
    """The text a GUI shows for `reportType` (P1-08: honest names for the two mass weightings)."""
    if reportType in SURFACE_REPORT_TEXT:
        try:
            from PySide6.QtCore import QCoreApplication
            return QCoreApplication.translate('MonitorDB', SURFACE_REPORT_TEXT[reportType])
        except Exception:   # noqa: BLE001 - no Qt: the plain text
            return SURFACE_REPORT_TEXT[reportType]
    from foamflow.coredb.monitor_db import MonitorDB
    return MonitorDB.surfaceReportTypeToText(reportType) or reportType.value


def massWeightField(reportType, rname: str = '') -> str:
    """The weightField a weighted surface report writes: the signed face flux `phi`, or for
    the absolute mass weighting `mag(<mass flux>)` from the flux-basis resolver."""
    if reportType == SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE:
        from foamflow.openfoam.function_objects.flux_basis import surfaceWeight
        return surfaceWeight(reportType, rname).field
    return 'phi'


_STORABLE = {}


def surfaceReportTypeStorable(reportType) -> bool:
    """True when the project schema can store `reportType` for a surface monitor.

    The XSD lists every storable value (foamflow.cfg.xsd surfaceMonitor/reportType); a value
    it lacks fails validation and the whole transaction is rolled back, so a dialog offers
    only storable values."""
    if reportType not in _STORABLE:
        try:
            from resources import resource
            with open(resource.file('configurations/foamflow.cfg.xsd'), encoding='utf-8') as f:
                text = f.read()
            _STORABLE[reportType] = f'<xs:enumeration value="{reportType.value}"/>' in text
        except Exception:   # noqa: BLE001 - no schema found: offer only the values it always had
            _STORABLE[reportType] = reportType != SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE
    return _STORABLE[reportType]


def offeredSurfaceReportTypes() -> list:
    """The surface monitor report types a dialog offers (storable ones, in enum order)."""
    return [t for t in SurfaceReportType if surfaceReportTypeStorable(t)]


def foSurfaceWeightSumMonitor(monitorFo: dict, weightFields: list) -> dict:
    """A companion `sum` of the weighted average's denominator on the monitor's own faces and
    cadence (P1-08: the live display flags a zero or near-zero denominator).  `weightFields`
    is [weight] for an absolute weight, [phi, mag(phi)] for the signed one (sum and scale)."""
    data = {k: v for k, v in monitorFo.items()
            if k not in ('weightField', 'weightFields', 'writeNumberOfFaces', 'writeArea')}
    data['fields'] = list(weightFields)
    data['operation'] = 'sum'
    return data


def liveMassFlowField(rname: str = '') -> str:
    """AH MON P1-09: the flux field a live Mass Flow monitor sums, from the resolver the
    standalone Mass Flow report uses (flux_basis.resolveMassFlux); `phi` when unresolved."""
    try:
        from foamflow.openfoam.function_objects.flux_basis import resolveMassFlux
        return resolveMassFlux(rname).field or 'phi'
    except Exception:   # noqa: BLE001 - no case to read: the face flux as before
        import logging
        logging.getLogger(__name__).debug('mass flow basis not resolved', exc_info=True)
        return 'phi'


def _magCompanionName(functions: dict, flux: str, rname: str) -> str:
    for name, fo in functions.items():   # one already made for this flux and region
        if fo.get('type') == 'mag' and fo.get('field') == flux and fo.get('region', '') == (rname or ''):
            return name
    name = f'magFlux_{flux}' + (f'_{rname}' if rname else '')
    candidate, n = name, 1
    while candidate in functions:
        n += 1
        candidate = f'{name}_{n}'
    return candidate


def addSurfaceWeightCompanions(functions: dict, functionName: str, monitorFo: dict, reportType,
                               rname: str = '', options: dict | None = None) -> None:
    """AH MON P1-08: the companions a live mass-weighted surface monitor needs, added to
    `functions` BEFORE the monitor's own entry (v13 runs function objects in order):
    the `mag` of the flux (the absolute weight, and the signed weight's scale), and
    `<functionName>_weightSum`, the denominator the live chart checks for zero."""
    from foamflow.openfoam.function_objects.flux_basis import denominatorFields
    fields = denominatorFields(reportType, rname, options)
    if not fields or not functionName:
        return
    from foamflow.openfoam.function_objects.mag import foMagMonitor
    flux = fields[-1][4:-1]          # mag(<flux>) is always the last
    name = _magCompanionName(functions, flux, rname)
    if name not in functions:
        functions[name] = foMagMonitor(flux, rname, 1)    # every time step: fresh at each monitor execute
    functions[functionName + WEIGHT_SUM_SUFFIX] = foSurfaceWeightSumMonitor(monitorFo, fields)


WEIGHT_SUM_SUFFIX = '_weightSum'


# ---------------------------------------------------------------------- #
# AK P303 (deep audit P3-03): net, forward, reverse and absolute flow.
#
# The flow split is two surfaceFieldValue function objects on the flux field of the
# flux-basis resolver (flow_operations.flowFunctionObjects): the net flow (`sum`, or
# `orientedSum` on a face zone) and the absolute flow (`sumMag`). Forward and reverse
# are computed by the reader: forward = (absolute + net) / 2, reverse = (absolute - net) / 2.
# Its result is four numbers, so it is kept out of every list whose consumer takes one
# number (singleValueSurfaceReportTypes).
# ---------------------------------------------------------------------- #
FLOW_SPLIT_SINGLE_REFUSAL = (
    'the flow split is written as two function objects (net and absolute flow); '
    'use flow_operations.flowFunctionObjects or flowSplitMonitorFunctions')

#: report types whose result is more than one number per surface
MULTI_VALUE_SURFACE_REPORT_TYPES = (SurfaceReportType.FLOW_SPLIT,)

#: the absolute-flow companion of a flow-split monitor is `<functionName>` + this
FLOW_ABSOLUTE_SUFFIX = '_absolute'


def singleValueSurfaceReportTypes() -> list:
    """The surface report types whose result is one number (every type but the flow split)."""
    return [t for t in SurfaceReportType if t not in MULTI_VALUE_SURFACE_REPORT_TYPES]


def flowSplitSelection(patch: str, options: dict | None = None) -> tuple:
    """(selection, name) of a flow-split monitor: the face zone or the patches of the advanced
    options (as applySurfaceOptions chooses them), else the monitor's boundary patch."""
    options = options or {}
    if zone := str(options.get('faceZone') or '').strip():
        return 'faceZone', zone
    if patches := [str(p) for p in options.get('patches') or [] if str(p)]:
        return 'patches', patches
    return 'patch', patch


def flowSplitMonitorFunctions(patch: str, field: str, rname: str, interval, writeControl: str = 'timeStep',
                              options: dict | None = None) -> dict:
    """{'': net entry, FLOW_ABSOLUTE_SUFFIX: absolute entry} of a flow-split surface monitor on
    the monitor's cadence. Weight fields do not apply to a flow sum and are not written."""
    from foamflow.openfoam.function_objects.flow_operations import flowFunctionObjects
    options = options or {}
    selection, name = flowSplitSelection(patch, options)
    fos = flowFunctionObjects(selection, name, field=field, region=rname,
                              cadence=monitorCadence(interval, writeControl, options))
    for fo in (fos.net, fos.absolute):
        for key in ('writeNumberOfFaces', 'writeArea'):
            if options.get(key):
                fo[key] = 'true'
    return {'': fos.net, FLOW_ABSOLUTE_SUFFIX: fos.absolute}

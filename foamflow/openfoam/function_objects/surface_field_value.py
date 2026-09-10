#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum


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
}

# The report types that carry a weightField. Kept as one tuple so the patch and
# sampled-surface writers cannot drift apart.
WEIGHTED_SURFACE_REPORT_TYPES = (
    SurfaceReportType.MASS_WEIGHTED_AVERAGE,
    SurfaceReportType.WEIGHTED_SUM,
    SurfaceReportType.WEIGHTED_AVERAGE,
    SurfaceReportType.WEIGHTED_AREA_AVERAGE,
    SurfaceReportType.WEIGHTED_AREA_INTEGRATE,
)


def _foSurfaceFieldValueBase(surface: str, field: str, reportType: SurfaceReportType, rname: str) -> dict:
    data = {
        'type': 'surfaceFieldValue',

        'regionType': 'patch',
        'name': surface,
        'surfaceFormat': 'none',
        'fields': [field],
        'operation': SURFACE_MONITOR_OPERATION[reportType],

        'writeFields': 'false',

        'updateHeader': 'false',
        'log': 'false',
    }

    if reportType in WEIGHTED_SURFACE_REPORT_TYPES:
        data['weightField'] = 'phi'

    if rname:
        data['region'] = rname

    return data


def foSurfaceFieldValueReport(surface: str, field: str, reportType: SurfaceReportType, rname: str) -> dict:
    data = _foSurfaceFieldValueBase(surface, field, reportType, rname)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foSurfaceFieldValueMonitor(surface: str, field: str, reportType: SurfaceReportType, rname: str, interval: int) -> dict:
    data = _foSurfaceFieldValueBase(surface, field, reportType, rname)
    data.update({
        'executeControl': 'timeStep',
        'executeInterval': interval,

        'writeControl': 'timeStep',
        'writeInterval': interval,
    })

    return data


# ---------------------------------------------------------------------- #
# surfaceFieldValue over a sampled surface (a scaffold cut: plane / iso),
# rather than a mesh boundary patch. The sampledSurface sub-dictionary is
# built per scaffold type (see scaffold_sampled_surface.scaffoldSampledSurface).
# NOTE: validate the emitted dict with one real foamPostProcess run — there is
# no in-repo precedent for surfaceFieldValue on a sampledSurface.
# ---------------------------------------------------------------------- #
def _foSurfaceFieldValueSampledBase(name: str, sampledSurfaceDict: dict, field: str,
                                    reportType: SurfaceReportType, rname: str) -> dict:
    data = {
        'type': 'surfaceFieldValue',

        'regionType': 'sampledSurface',
        'name': name,
        'sampledSurfaceDict': sampledSurfaceDict,
        'surfaceFormat': 'none',
        'fields': [field],
        'operation': SURFACE_MONITOR_OPERATION[reportType],

        'writeFields': 'false',

        'updateHeader': 'false',
        'log': 'false',
    }

    if reportType in WEIGHTED_SURFACE_REPORT_TYPES:
        data['weightField'] = 'phi'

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


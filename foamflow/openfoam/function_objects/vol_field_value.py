#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from foamflow.openfoam.function_objects.cadence import monitorCadence
from foamflow.openfoam.function_objects.monitor_options import applyVolumeOptions
from foamflow.openfoam.function_objects.case_density import CASE, UnsupportedWeighting, densityWeightField


# OpenFOAM Foundation v13 volFieldValue::operationTypeNames_ is
#   none sum sumMag average volAverage volIntegrate min max minMag maxMag
#   CoV UI
# (volFieldValue.H:136-150). As with surfaceFieldValue there are no
# weighted*/absWeighted* operation names -- a weightField multiplies into the
# plain operation instead (volFieldValueTemplates.C). volFieldValue *does*
# support `writeLocation`, so the min/max location forms are real here.
class VolumeReportType(Enum):
    SUM = 'sum'
    SUM_MAG = 'sumMag'
    AVERAGE = 'average'
    VOLUME_AVERAGE = 'volumeAverage'
    VOLUME_INTEGRAL = 'volumeIntegral'
    WEIGHTED_SUM = 'weightedSum'
    WEIGHTED_AVERAGE = 'weightedAverage'
    WEIGHTED_VOLUME_AVERAGE = 'weightedVolumeAverage'
    WEIGHTED_VOLUME_INTEGRAL = 'weightedVolumeIntegral'
    MINIMUM = 'minimum'
    MAXIMUM = 'maximum'
    MINIMUM_LOCATION = 'minimumLocation'
    MAXIMUM_LOCATION = 'maximumLocation'
    COEFFICIENT_OF_VARIATION = 'cov'
    # R2-fix5 GFOS BFS-081: volFieldValue.C:56-67 also has UI, minMag and maxMag
    UNIFORMITY_INDEX = 'uniformityIndex'
    MINIMUM_MAGNITUDE = 'minimumMagnitude'
    MAXIMUM_MAGNITUDE = 'maximumMagnitude'


VOLUME_MONITOR_OPERATION = {
    VolumeReportType.SUM: 'sum',
    VolumeReportType.SUM_MAG: 'sumMag',
    VolumeReportType.AVERAGE: 'average',
    VolumeReportType.VOLUME_AVERAGE: 'volAverage',
    VolumeReportType.VOLUME_INTEGRAL: 'volIntegrate',
    # Same v13 operation as the unweighted form; the weighting comes from the
    # weightField added in _foVolFieldValueBase.
    VolumeReportType.WEIGHTED_SUM: 'sum',
    VolumeReportType.WEIGHTED_AVERAGE: 'average',
    VolumeReportType.WEIGHTED_VOLUME_AVERAGE: 'volAverage',
    VolumeReportType.WEIGHTED_VOLUME_INTEGRAL: 'volIntegrate',
    VolumeReportType.MINIMUM: 'min',
    VolumeReportType.MAXIMUM: 'max',
    VolumeReportType.MINIMUM_LOCATION: 'min',
    VolumeReportType.MAXIMUM_LOCATION: 'max',
    VolumeReportType.COEFFICIENT_OF_VARIATION: 'CoV',
    VolumeReportType.UNIFORMITY_INDEX: 'UI',
    VolumeReportType.MINIMUM_MAGNITUDE: 'minMag',
    VolumeReportType.MAXIMUM_MAGNITUDE: 'maxMag',
}


class VolumeType(Enum):
    All = 'all'
    CELLZONE = 'cellZone'


WEIGHTED_VOLUME_REPORT_TYPES = (
    VolumeReportType.WEIGHTED_SUM,
    VolumeReportType.WEIGHTED_AVERAGE,
    VolumeReportType.WEIGHTED_VOLUME_AVERAGE,
    VolumeReportType.WEIGHTED_VOLUME_INTEGRAL,
)

# average = gSum(w*v)/gSum(w), volAverage = gSum(w*V*v)/gSum(w*V): a uniform
# weight cancels (volFieldValueTemplates.C), so these survive a missing rho.
DENSITY_INVARIANT_VOLUME_REPORT_TYPES = (
    VolumeReportType.WEIGHTED_AVERAGE,
    VolumeReportType.WEIGHTED_VOLUME_AVERAGE,
)


def volumeWeightingRefusal(reportType: VolumeReportType, weightField=CASE):
    """Why `reportType` cannot be emitted on this case, or None (for UI gating)."""
    if reportType not in WEIGHTED_VOLUME_REPORT_TYPES or reportType in DENSITY_INVARIANT_VOLUME_REPORT_TYPES:
        return None
    if weightField is CASE:
        weightField = densityWeightField()
    if weightField:
        return None
    # FA-RH-4: on a kinematic-pressure module rho is the uniform rhoInf, applied by scaleFactor
    from foamflow.openfoam.function_objects import case_density
    if case_density.isKinematicPressureModule():
        try:
            case_density.caseReferenceDensity()
            return None
        except Exception:  # noqa: BLE001 -- no readable reference density
            return 'the reference density (rhoInf) of this case cannot be read'
    return 'this solver has no rho field to weight a sum/volume integral by'


def _foVolFieldValueBase(volumeType: VolumeType, volumeName: str, field: str, reportType: VolumeReportType, rname: str,
                         weightField=CASE) -> dict:
    data = {
        'type': 'volFieldValue',

        'fields': [field],
        'operation': VOLUME_MONITOR_OPERATION[reportType],

        'writeFields': 'false',

        'log': 'false',
    }

    # v13 volFieldValue reads its zone through generatedCellZone, whose key is
    # `cellZone all;` or `cellZone <name>;` -- `regionType` is not read and the
    # solver aborts "cellZone not specified" (GFX-008).
    if volumeType == VolumeType.All:
        data['cellZone'] = 'all'
    else:
        data['cellZone'] = volumeName

    if reportType in WEIGHTED_VOLUME_REPORT_TYPES:
        # D-19: the weight is the density FIELD, which a kinematic-pressure
        # module does not register (`weightField rho` aborts there).  With rho
        # uniform the weighted average/volAverage ARE the unweighted ones, so
        # the weight is dropped; weighted sum/volIntegrate are rhoInf times the
        # unweighted ones, which v13 applies as `scaleFactor` (FA-RH-4:
        # volFieldValue.C:262 reads it, volFieldValueTemplates.C:314 applies it).
        if weightField is CASE:
            weightField = densityWeightField()
        if weightField:
            data['weightField'] = weightField
        elif reportType not in DENSITY_INVARIANT_VOLUME_REPORT_TYPES:
            if refusal := volumeWeightingRefusal(reportType, weightField):
                raise UnsupportedWeighting(f'volume report {reportType.value}: {refusal}')
            from foamflow.openfoam.function_objects import case_density
            data['scaleFactor'] = float(case_density.caseReferenceDensity())

    if reportType in (VolumeReportType.MINIMUM_LOCATION,
                      VolumeReportType.MAXIMUM_LOCATION):
        data['writeLocation'] = 'true'

    if rname:
        data['region'] = rname

    return data


def foVolFieldValueReport(volumeType: VolumeType, volumeName: str, field: str, reportType: VolumeReportType, rname: str,
                          weightField=CASE) -> dict:
    data = _foVolFieldValueBase(volumeType, volumeName, field, reportType, rname, weightField)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foVolFieldValueMonitor(volumeType: VolumeType, volumeName: str, field: str, reportType: VolumeReportType, rname: str, interval: int,
                           weightField=CASE, writeControl: str = 'timeStep', options: dict | None = None) -> dict:
    data = _foVolFieldValueBase(volumeType, volumeName, field, reportType, rname, weightField)
    data.update(monitorCadence(interval, writeControl, options))  # R2-fix3 T GG-688; MA-046
    applyVolumeOptions(data, options)  # R2-fix5 GFOS BFS-082 MA-047

    return data

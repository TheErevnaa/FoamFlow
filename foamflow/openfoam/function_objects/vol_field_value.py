#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum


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
}


class VolumeType(Enum):
    All = 'all'
    CELLZONE = 'cellZone'


def _foVolFieldValueBase(volumeType: VolumeType, volumeName: str, field: str, reportType: VolumeReportType, rname: str) -> dict:
    data = {
        'type': 'volFieldValue',

        'fields': [field],
        'operation': VOLUME_MONITOR_OPERATION[reportType],

        'writeFields': 'false',

        'updateHeader': 'false',
        'log': 'false',
    }

    if volumeType == VolumeType.All:
        data['regionType'] = 'all'
    else:
        data['regionType'] = 'cellZone'
        data['name'] = volumeName

    if reportType in (
            VolumeReportType.WEIGHTED_SUM,
            VolumeReportType.WEIGHTED_AVERAGE,
            VolumeReportType.WEIGHTED_VOLUME_AVERAGE,
            VolumeReportType.WEIGHTED_VOLUME_INTEGRAL):
        data['weightField'] = 'rho'

    if reportType in (VolumeReportType.MINIMUM_LOCATION,
                      VolumeReportType.MAXIMUM_LOCATION):
        data['writeLocation'] = 'true'

    if rname:
        data['region'] = rname

    return data


def foVolFieldValueReport(volumeType: VolumeType, volumeName: str, field: str, reportType: VolumeReportType, rname: str) -> dict:
    data = _foVolFieldValueBase(volumeType, volumeName, field, reportType, rname)
    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foVolFieldValueMonitor(volumeType: VolumeType, volumeName: str, field: str, reportType: VolumeReportType, rname: str, interval: int) -> dict:
    data = _foVolFieldValueBase(volumeType, volumeName, field, reportType, rname)
    data.update({
        'executeControl': 'timeStep',
        'executeInterval': interval,

        'writeControl': 'timeStep',
        'writeInterval': interval,
    })

    return data

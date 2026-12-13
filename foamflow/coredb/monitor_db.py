#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import QCoreApplication, QObject, Signal

from foamflow.base.constants import FieldCategory
from foamflow.base.material.material import MaterialType
from foamflow.coredb.material_db import MaterialDB, IMaterialObserver
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType


class MonitorDBSignals(QObject):
    monitorChanged = Signal()


class MonitorDB:
    FORCE_MONITORS_XPATH   = '/monitors/forces'
    POINT_MONITORS_XPATH   = '/monitors/points'
    SURFACE_MONITORS_XPATH = '/monitors/surfaces'
    VOLUME_MONITORS_XPATH  = '/monitors/volumes'
    FUNCTION_OBJECT_MONITORS_XPATH = '/monitors/functionObjects'

    signals = MonitorDBSignals()

    @classmethod
    def getForceMonitorXPath(cls, name):
        return f'{cls.FORCE_MONITORS_XPATH}/forceMonitor[name="{name}"]'

    @classmethod
    def getPointMonitorXPath(cls, name):
        return f'{cls.POINT_MONITORS_XPATH}/pointMonitor[name="{name}"]'

    @classmethod
    def getSurfaceMonitorXPath(cls, name):
        return f'{cls.SURFACE_MONITORS_XPATH}/surfaceMonitor[name="{name}"]'

    @classmethod
    def getVolumeMonitorXPath(cls, name):
        return f'{cls.VOLUME_MONITORS_XPATH}/volumeMonitor[name="{name}"]'

    @classmethod
    def getFunctionObjectMonitorXPath(cls, name):
        return f'{cls.FUNCTION_OBJECT_MONITORS_XPATH}/functionObjectMonitor[name="{name}"]'

    @classmethod
    def surfaceReportTypeToText(cls, reportType):
        return {
            SurfaceReportType.SUM: QCoreApplication.translate('MonitorDB', 'Sum'),
            SurfaceReportType.SUM_MAG: QCoreApplication.translate('MonitorDB', 'Sum Magnitude'),
            SurfaceReportType.ORIENTED_SUM: QCoreApplication.translate('MonitorDB', 'Oriented Sum'),
            SurfaceReportType.AVERAGE: QCoreApplication.translate('MonitorDB', 'Average'),
            SurfaceReportType.AREA_WEIGHTED_AVERAGE: QCoreApplication.translate('MonitorDB', 'Area-Weighted Average'),
            SurfaceReportType.MASS_WEIGHTED_AVERAGE: QCoreApplication.translate('MonitorDB', 'Flux-Weighted Average (signed)'),
            SurfaceReportType.WEIGHTED_SUM: QCoreApplication.translate('MonitorDB', 'Weighted Sum'),
            SurfaceReportType.WEIGHTED_AVERAGE: QCoreApplication.translate('MonitorDB', 'Weighted Average'),
            SurfaceReportType.WEIGHTED_AREA_AVERAGE: QCoreApplication.translate('MonitorDB', 'Weighted Area Average'),
            SurfaceReportType.WEIGHTED_AREA_INTEGRATE: QCoreApplication.translate('MonitorDB', 'Weighted Area Integral'),
            SurfaceReportType.INTEGRAL: QCoreApplication.translate('MonitorDB', 'Integral'),
            SurfaceReportType.MASS_FLOW_RATE: QCoreApplication.translate('MonitorDB', 'Mass Flow Rate'),
            SurfaceReportType.VOLUME_FLOW_RATE: QCoreApplication.translate('MonitorDB', 'Volume Flow Rate'),
            SurfaceReportType.MINIMUM: QCoreApplication.translate('MonitorDB', 'Minimum'),
            SurfaceReportType.MAXIMUM: QCoreApplication.translate('MonitorDB', 'Maximum'),
            SurfaceReportType.COEFFICIENT_OF_VARIATION:
                QCoreApplication.translate('MonitorDB', 'Coefficient of Variation, CoV'),
            SurfaceReportType.UNIFORMITY: QCoreApplication.translate('MonitorDB', 'Uniformity'),
            SurfaceReportType.MINIMUM_MAGNITUDE: QCoreApplication.translate('MonitorDB', 'Minimum Magnitude'),  # BFS-080
            SurfaceReportType.MAXIMUM_MAGNITUDE: QCoreApplication.translate('MonitorDB', 'Maximum Magnitude'),
            SurfaceReportType.AREA_NORMAL_AVERAGE: QCoreApplication.translate('MonitorDB', 'Area-Normal Average'),
            SurfaceReportType.ABS_MASS_WEIGHTED_AVERAGE: QCoreApplication.translate('MonitorDB', 'Mass-Weighted Average'),
            SurfaceReportType.FLOW_SPLIT: QCoreApplication.translate('MonitorDB', 'Flow Split (net / forward / reverse / absolute)'),  # noqa: E501 AK P303
        }.get(reportType)

    @classmethod
    def volumeReportTypeToText(cls, reportType):
        return {
            VolumeReportType.SUM: QCoreApplication.translate('MonitorDB', 'Sum'),
            VolumeReportType.SUM_MAG: QCoreApplication.translate('MonitorDB', 'Sum Magnitude'),
            VolumeReportType.AVERAGE: QCoreApplication.translate('MonitorDB', 'Average'),
            VolumeReportType.VOLUME_AVERAGE: QCoreApplication.translate('MonitorDB', 'Volume Average'),
            VolumeReportType.VOLUME_INTEGRAL: QCoreApplication.translate('MonitorDB', 'Volume Integral'),
            VolumeReportType.WEIGHTED_SUM: QCoreApplication.translate('MonitorDB', 'Weighted Sum'),
            VolumeReportType.WEIGHTED_AVERAGE: QCoreApplication.translate('MonitorDB', 'Weighted Average'),
            VolumeReportType.WEIGHTED_VOLUME_AVERAGE: QCoreApplication.translate('MonitorDB', 'Weighted Volume Average'),
            VolumeReportType.WEIGHTED_VOLUME_INTEGRAL: QCoreApplication.translate('MonitorDB', 'Weighted Volume Integral'),
            VolumeReportType.MINIMUM: QCoreApplication.translate('MonitorDB', 'Minimum'),
            VolumeReportType.MAXIMUM: QCoreApplication.translate('MonitorDB', 'Maximum'),
            VolumeReportType.MINIMUM_LOCATION: QCoreApplication.translate('MonitorDB', 'Minimum Location'),
            VolumeReportType.MAXIMUM_LOCATION: QCoreApplication.translate('MonitorDB', 'Maximum Location'),
            VolumeReportType.COEFFICIENT_OF_VARIATION:
                QCoreApplication.translate('MonitorDB', 'Coefficient of Variation, CoV'),
            VolumeReportType.UNIFORMITY_INDEX: QCoreApplication.translate('MonitorDB', 'Uniformity Index'),  # BFS-081
            VolumeReportType.MINIMUM_MAGNITUDE: QCoreApplication.translate('MonitorDB', 'Minimum Magnitude'),
            VolumeReportType.MAXIMUM_MAGNITUDE: QCoreApplication.translate('MonitorDB', 'Maximum Magnitude'),
        }.get(reportType)


class MaterialObserver(IMaterialObserver):
    def materialRemoving(self, db, mid: str):
        removed = self._removeMonitors(db, mid)
        if MaterialDB.getType(mid) == MaterialType.MIXTURE:
            for sid in MaterialDB.getSpecies(mid):
                removed = self._removeMonitors(db, sid) or removed

        if removed:
            MonitorDB.signals.monitorChanged.emit()

    def specieRemoving(self, db, mid: str, primarySpecie: str):
        if self._removeMonitors(db, mid):
            MonitorDB.signals.monitorChanged.emit()

    def _removeMonitors(self, db, mid: str):
        if ModelsDB.anyMultiphaseRegion():
            category = FieldCategory.PHASE
        elif ModelsDB.isSpeciesModelOn():
            category = FieldCategory.SPECIE
        else:
            return False

        referencingFields = db.getElements(f'monitors/*/*[fieldCategory="{category.value}"][fieldCodeName="{mid}"]')
        if not referencingFields:
            return False

        for monitor in referencingFields:
            monitor.getparent().remove(monitor)

        return True

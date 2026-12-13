#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re
from dataclasses import dataclass, field
from enum import Enum, auto
from uuid import uuid4, UUID

from foamflow_core.natural_name_uuid import uuidToNnstr

from foamflow.base.base import DirectionSpecificationMethod
from foamflow.base.constants import FieldType, VectorComponent
from foamflow.base.field import getFieldInstance, Field, PRESSURE
from foamflow.base.xml_helper import Vector
from foamflow.coredb.coredb import CoreDB, nsmap
from foamflow.coredb.libdb import xmlToBool, xmlToStr, E, ValueException, dbErrorToMessage
from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
from foamflow.openfoam.solver_field import getSolverComponentName, getSolverFieldName
import logging

logger = logging.getLogger(__name__)


FORCE_MONITORS_XPATH   = '/monitors/forces'
POINT_MONITORS_XPATH   = '/monitors/points'
SURFACE_MONITORS_XPATH = '/monitors/surfaces'
VOLUME_MONITORS_XPATH  = '/monitors/volumes'
FUNCTION_OBJECT_MONITORS_XPATH = '/monitors/functionObjects'

FORCE_MONITOR_XPATH   = '/monitors/forces/forceMonitor'
POINT_MONITOR_XPATH   = '/monitors/points/pointMonitor'
SURFACE_MONITOR_XPATH = '/monitors/surfaces/surfaceMonitor'
VOLUME_MONITOR_XPATH  = '/monitors/volumes/volumeMonitor'
FUNCTION_OBJECT_MONITOR_XPATH = '/monitors/functionObjects/functionObjectMonitor'


class MonitorType(Enum):
    FORCE = auto()
    POINT = auto()
    SURFACE = auto()
    VOLUME = auto()
    FUNCTION_OBJECT = auto()


BASE_NAMES = {
    MonitorType.FORCE:      'force-mon',
    MonitorType.POINT:      'point-mon',
    MonitorType.SURFACE:    'surface-mon',
    MonitorType.VOLUME:     'volume-mon',
    MonitorType.FUNCTION_OBJECT: 'function-object-mon'
}


def _forceMonitorXPath(uuid):
    return f'{FORCE_MONITOR_XPATH}[uuid="{uuid}"]'


def _pointMonitorXPath(uuid):
    return f'{POINT_MONITOR_XPATH}[uuid="{uuid}"]'


def _surfaceMonitorXPath(uuid):
    return f'{SURFACE_MONITOR_XPATH}[uuid="{uuid}"]'


def _volumeMonitorXPath(uuid):
    return f'{VOLUME_MONITOR_XPATH}[uuid="{uuid}"]'


def _functionObjectMonitorXPath(uuid):
    return f'{FUNCTION_OBJECT_MONITOR_XPATH}[uuid="{uuid}"]'


def _forceMonitor(uuid):
    return CoreDB().getElement(f'{FORCE_MONITOR_XPATH}[uuid="{uuid}"]')


def _pointMonitor(uuid):
    return CoreDB().getElement(f'{POINT_MONITOR_XPATH}[uuid="{uuid}"]')


def _surfaceMonitor(uuid):
    return CoreDB().getElement(f'{SURFACE_MONITOR_XPATH}[uuid="{uuid}"]')


def _volumeMonitor(uuid):
    return CoreDB().getElement(f'{VOLUME_MONITOR_XPATH}[uuid="{uuid}"]')


def _functionObjectMonitor(uuid):
    return CoreDB().getElement(f'{FUNCTION_OBJECT_MONITOR_XPATH}[uuid="{uuid}"]')


# GG-077/GG-640: a point or surface monitor of a vector field can record all three
# components. It is a monitor-only value beside the VectorComponent members (an
# IntFlag keeps it as a pseudo-member), so the Results combos do not offer it.
FULL_VECTOR = VectorComponent(16)


@dataclass
class MonitorField:
    field: Field
    component: VectorComponent

    def displayText(self):
        if self.field.type == FieldType.SCALAR:
            return self.field.text

        if self.component == VectorComponent.X:
            component = 'X'
        elif self.component == VectorComponent.Y:
            component = 'Y'
        elif self.component == VectorComponent.Z:
            component = 'Z'
        elif self.component == FULL_VECTOR:
            component = 'Vector'
        else:
            component = 'Magnitude'

        return f'{component}-{self.field.text}'

    def openfoamField(self):
        if self.field.type == FieldType.VECTOR and self.component == FULL_VECTOR:
            return getSolverFieldName(self.field)  # v13 probes/surfaceFieldValue write (x y z)

        if self.field.type == FieldType.VECTOR:
            return getSolverComponentName(self.field, self.component)

        return getSolverFieldName(self.field)


def getMonitorField(element):
    return MonitorField(getFieldInstance(element.find('fieldCategory', namespaces=nsmap).text,
                                         element.find('fieldCodeName', namespaces=nsmap).text),
                        VectorComponent(int(element.find('fieldComponent', namespaces=nsmap).text)))


@dataclass
class MonitorBaseConfiguration:
    type: MonitorType
    uuid: UUID
    name: str
    writeInterval: str
    functionName: str = None
    showChart: bool = True
    # GG-688..: 'timeStep' (every writeInterval steps) or 'writeTime'; the optional
    # <writeControl> leaf is stored only when not the default.
    writeControl: str = 'timeStep'
    # R2-fix5 GFOS: optional v13 keywords of the dedicated monitors (function_objects/monitor_options.py:
    # force binData/porosity, surface faceZone/patches/weightFields, volume scaleFactor, the runTimes list ...)
    # as JSON in an optional <options> leaf, stored only when set.
    options: dict = field(default_factory=dict)

    @classmethod
    def newName(cls, monitorType):
        i = 1
        name = f'{BASE_NAMES[monitorType]}-1'
        while MonitorManager.isExistingName(name):
            i += 1
            name = f'{BASE_NAMES[monitorType]}-{i}'

        return name

    @staticmethod
    def fromElement(e, monitorType):
        return MonitorBaseConfiguration(
            type=monitorType,
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            writeInterval=e.find('writeInterval', namespaces=nsmap).text,
            functionName=e.find('functionName', namespaces=nsmap).text,
            writeControl=(e.findtext('writeControl', default='timeStep', namespaces=nsmap) or 'timeStep').strip(),
            options=(_optionsFromText(e.findtext('options', default='', namespaces=nsmap))
                     if monitorType != MonitorType.FUNCTION_OBJECT else {}))

    @classmethod
    def new(cls, monitorType):
        uuid = uuid4()

        return MonitorBaseConfiguration(
            type=monitorType,
            uuid=uuid,
            name=cls.newName(monitorType),
            writeInterval='1',
            functionName=uuidToNnstr(uuid))


@dataclass
class ForceDirection:
    specificationMethod: DirectionSpecificationMethod = DirectionSpecificationMethod.DIRECT
    dragDirection: Vector = field(default_factory= Vector.xUnit)
    liftDirection: Vector = field(default_factory= Vector.yUnit)
    angleOfAttack: str = '0'
    angleOfSideslip: str = '0'

    @staticmethod
    def fromElement(e):
        return ForceDirection(
            specificationMethod=DirectionSpecificationMethod(e.find('specificationMethod', namespaces=nsmap).text),
            dragDirection=Vector.fromElement(e.find('dragDirection', namespaces=nsmap)),
            liftDirection=Vector.fromElement(e.find('liftDirection', namespaces=nsmap)),
            angleOfAttack=e.find('angleOfAttack', namespaces=nsmap).text,
            angleOfSideslip=e.find('angleOfSideslip', namespaces=nsmap).text)

    def toElement(self):
        return E('forceDirection',  E.specificationMethod(self.specificationMethod.value),
                                    self.dragDirection.toElement('dragDirection'),
                                    self.liftDirection.toElement('liftDirection'),
                                    E.angleOfAttack(self.angleOfAttack),
                                    E.angleOfSideslip(self.angleOfSideslip))


@dataclass
class ForceMonitorConfiguration:
    monitorBase: MonitorBaseConfiguration
    forceDirection: ForceDirection
    centerOfRotation: Vector
    region: str
    boundaries: list[str]
    pitchAxisDirection: Vector | None = None  # DF-23: starts blank; v13 has no default (forceCoeffs.C:167)
    # GG-807/WB-297: write the companion forceCoeffs; the optional leaf
    # <coefficients> is written only when false (absent means on).
    coefficients: bool = True

    @classmethod
    def new(cls):
        return ForceMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.new(MonitorType.FORCE),
            forceDirection=ForceDirection(),
            centerOfRotation=Vector.zero(),
            region='',
            boundaries=[])

    @staticmethod
    def fromElement(e):
        return ForceMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.fromElement(e, MonitorType.FORCE),
            forceDirection=ForceDirection.fromElement(e.find('forceDirection', namespaces=nsmap)),
            centerOfRotation=Vector.fromElement(e.find('centerOfRotation', namespaces=nsmap)),
            region=xmlToStr(e.find('region', namespaces=nsmap).text),
            boundaries=e.find('boundaries', namespaces=nsmap).text.split(), pitchAxisDirection=_pitchAxisFromElement(e),
            coefficients=e.findtext('coefficients', default='true', namespaces=nsmap).strip() != 'false')

    def toElement(self):
        return E('forceMonitor',    E('uuid',          self.monitorBase.uuid),
                                    E('name',             self.monitorBase.name),
                                    E('showChart',        self.monitorBase.showChart),
                                    E('writeInterval',    self.monitorBase.writeInterval),
                                    self.forceDirection.toElement(),
                                    self.pitchAxisDirection.toElement('pitchAxisDirection'),  # DF-23: None -> module tail
                                    self.centerOfRotation.toElement('centerOfRotation'),
                                    E('region',           self.region),
                                    E('boundaries',       ' ' .join(self.boundaries)),
                                    E('functionName',     self.monitorBase.functionName),
                                    *([] if self.coefficients else [E('coefficients', 'false')]),
                                    *_writeControlElements(self.monitorBase),
                                    *_optionsElements(self.monitorBase.options))


@dataclass
class PointMonitorConfiguration:
    monitorBase: MonitorBaseConfiguration
    field: MonitorField
    coordinate: Vector
    snapOntoBoundary: str = '0'
    region: str = ''
    interval: str = '1'
    # R2-fix5 GFOS MA-034 (probes.C:282-303): the optional <fixedLocations> / <interpolationScheme> leaves
    # are stored only when not the v13 default (true / cell).
    fixedLocations: bool = True
    interpolationScheme: str = 'cell'

    @classmethod
    def new(cls):
        return PointMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.new(MonitorType.POINT),
            field=MonitorField(PRESSURE, VectorComponent.MAGNITUDE),
            coordinate=Vector.zero())

    @staticmethod
    def fromElement(e):
        snapOntoBoundary = xmlToBool(e.find('snapOntoBoundary', namespaces=nsmap).text)
        return PointMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.fromElement(e, MonitorType.POINT),
            field=getMonitorField(e),
            coordinate=Vector.fromElement(e.find('coordinate', namespaces=nsmap)),
            snapOntoBoundary=e.find('boundary', namespaces=nsmap).text if snapOntoBoundary else '0',
            region=xmlToStr(e.find('region', namespaces=nsmap).text),
            fixedLocations=xmlToBool(e.findtext('fixedLocations', default='true', namespaces=nsmap)),
            interpolationScheme=(e.findtext('interpolationScheme', default='cell', namespaces=nsmap) or 'cell').strip())

    def toElement(self):
        return E('pointMonitor',    E('uuid',             self.monitorBase.uuid),
                                    E('name',             self.monitorBase.name),
                                    E('showChart',        self.monitorBase.showChart),
                                    E('writeInterval',    self.monitorBase.writeInterval),
                                    E('fieldCategory',    self.field.field.category),
                                    E('fieldCodeName',    self.field.field.codeName),
                                    E('fieldComponent',   str(self.field.component)),
                                    E('interval',         self.interval),
                                    self.coordinate.toElement('coordinate'),
                                    E('snapOntoBoundary', self.snapOntoBoundary != '0'),
                                    E('boundary',         self.snapOntoBoundary),
                                    E('region',           self.region),
                                    E('functionName',     self.monitorBase.functionName),
                                    *_writeControlElements(self.monitorBase),
                                    *_probeElements(self),
                                    *_optionsElements(self.monitorBase.options))


@dataclass
class SurfaceMonitorConfiguration:
    monitorBase: MonitorBaseConfiguration
    reportType: SurfaceReportType
    field: MonitorField
    surface: str

    @classmethod
    def new(cls):
        return SurfaceMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.new(MonitorType.SURFACE),
            reportType=SurfaceReportType.AREA_WEIGHTED_AVERAGE,
            field=MonitorField(PRESSURE, VectorComponent.MAGNITUDE),
            surface='0')

    @staticmethod
    def fromElement(e):
        return SurfaceMonitorConfiguration(monitorBase=MonitorBaseConfiguration.fromElement(e, MonitorType.SURFACE),
                                           reportType=SurfaceReportType(e.find('reportType', namespaces=nsmap).text),
                                           field=getMonitorField(e),
                                           surface=e.find('surface', namespaces=nsmap).text)

    def toElement(self):
        return E('surfaceMonitor',  E('uuid',           self.monitorBase.uuid),
                                    E('name',           self.monitorBase.name),
                                    E('showChart',      self.monitorBase.showChart),
                                    E('writeInterval',  self.monitorBase.writeInterval),
                                    E('reportType',     self.reportType),
                                    E('fieldCategory',  self.field.field.category),
                                    E('fieldCodeName',  self.field.field.codeName),
                                    E('fieldComponent', str(self.field.component)),
                                    E('surface',        self.surface),
                                    E('functionName',   self.monitorBase.functionName),
                                    *_writeControlElements(self.monitorBase),
                                    *_optionsElements(self.monitorBase.options))


@dataclass
class VolumeMonitorConfiguration:
    monitorBase: MonitorBaseConfiguration
    reportType: VolumeReportType
    field: MonitorField
    volume: str

    @classmethod
    def new(cls):
        return VolumeMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.new(MonitorType.VOLUME),
            reportType=VolumeReportType.VOLUME_AVERAGE,
            field=MonitorField(PRESSURE, VectorComponent.MAGNITUDE),
            volume='0')

    @staticmethod
    def fromElement(e):
        return VolumeMonitorConfiguration(monitorBase=MonitorBaseConfiguration.fromElement(e, MonitorType.VOLUME),
                                          reportType=VolumeReportType(e.find('reportType', namespaces=nsmap).text),
                                          field=getMonitorField(e),
                                          volume=e.find('volume', namespaces=nsmap).text)

    def toElement(self):
        return E('volumeMonitor',   E('uuid',            self.monitorBase.uuid),
                                    E('name',            self.monitorBase.name),
                                    E('showChart',       self.monitorBase.showChart),
                                    E('writeInterval',   self.monitorBase.writeInterval),
                                    E('reportType',      self.reportType),
                                    E('fieldCategory',   self.field.field.category),
                                    E('fieldCodeName',   self.field.field.codeName),
                                    E('fieldComponent',  str(self.field.component)),
                                    E('volume',          self.volume),
                                    E('functionName',    self.monitorBase.functionName),
                                    *_writeControlElements(self.monitorBase),
                                    *_optionsElements(self.monitorBase.options))


@dataclass
class FunctionObjectMonitorConfiguration:
    monitorBase: MonitorBaseConfiguration
    functionObjectKey: str
    region: str = ''
    patches: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    expressionRefs: list[str] = field(default_factory=list)
    # R2-fix2 K: per-key settings with no element of their own (the custom
    # function object's type and entries, the write cadence), as JSON in an
    # optional <options>; /monitors/functionObjects is xs:any, so old projects
    # load and need no schema step.
    options: dict = field(default_factory=dict)

    @classmethod
    def new(cls, functionObjectKey: str):
        return FunctionObjectMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.new(MonitorType.FUNCTION_OBJECT),
            functionObjectKey=functionObjectKey)

    @staticmethod
    def fromElement(e):
        patches_text = e.find('patches', namespaces=nsmap).text or ''
        fields_text = e.find('fields', namespaces=nsmap).text or ''
        expression_refs = e.findtext('expressionRefs', default='', namespaces=nsmap) or ''
        return FunctionObjectMonitorConfiguration(
            monitorBase=MonitorBaseConfiguration.fromElement(e, MonitorType.FUNCTION_OBJECT),
            functionObjectKey=e.find('functionObjectKey', namespaces=nsmap).text,
            region=xmlToStr(e.find('region', namespaces=nsmap).text),
            patches=patches_text.split(),
            fields=[item for item in fields_text.replace(',', ' ').split() if item],
            expressionRefs=[item for item in expression_refs.replace(',', ' ').split() if item],
            options=_optionsFromText(e.findtext('options', default='', namespaces=nsmap)))

    def toElement(self):
        # <options> only when set (R2-fix2 K); Starred keeps derive_block_write_addresses' E() shape
        return E('functionObjectMonitor',
                 E('uuid',              self.monitorBase.uuid),
                 E('name',              self.monitorBase.name),
                 E('showChart',         self.monitorBase.showChart),
                 E('writeInterval',     self.monitorBase.writeInterval),
                 E('functionObjectKey', self.functionObjectKey),
                 E('region',            self.region),
                 E('patches',           ' '.join(self.patches)),
                 E('fields',            ' '.join(self.fields)),
                 E('expressionRefs',    ' '.join(self.expressionRefs)),
                 E('functionName',      self.monitorBase.functionName),
                 *_optionsElements(self.options))


def _optionsElements(options: dict) -> list:
    import json
    return [E('options', json.dumps(options, sort_keys=True))] if options else []


def _optionsFromText(text: str) -> dict:
    import json
    try:
        options = json.loads(text) if text else {}
    except ValueError:
        return {}
    return options if isinstance(options, dict) else {}


def _setOptions(db, xpath: str, options: dict) -> None:
    import json
    text = json.dumps(options, sort_keys=True) if options else ''
    if db.exists(xpath + '/options'):
        if text:
            db.setValue(xpath + '/options', text)
        else:
            db.removeElement(xpath + '/options')
    elif text:
        db.addElement(xpath, E('options', text))


# GG-805: a new monitor's function object is named after its display name,
# made a valid OpenFOAM word (v13 word::valid refuses whitespace, quotes, '/',
# '$', ';', '{', '}'; a leading digit or sign would read as a number) and unique
# within the case. A monitor that already has a stored functionName keeps it,
# so its postProcessing/<functionName>/ folder does not move.
_NOT_WORD_CHARS = re.compile(r'[^A-Za-z0-9_-]+')
# names ControlDict.build gives its own function objects (solverInfo_<n>,
# collateral_*, the mag1 / components1 derived fields, the final-time saver)
_RESERVED_FUNCTION_NAME = re.compile(
    r'^(solverInfo_\d+|collateral_.*|mag1(_.*)?|components1(_.*)?|foamflowSaveFinalTime)$')


def functionNameFromName(name: str) -> str:
    """`name` as an OpenFOAM word: other characters become '_'."""
    word = _NOT_WORD_CHARS.sub('_', (name or '').strip()).strip('_-')
    if not word:
        return 'monitor'
    return word if (word[0].isalpha() or word[0] == '_') else f'm_{word}'


def _takenFunctionNames(exclude=None) -> set:
    db = CoreDB()
    taken = set()
    for kind, xpath in ((MonitorType.FORCE, FORCE_MONITOR_XPATH), (MonitorType.POINT, POINT_MONITOR_XPATH),
                        (MonitorType.SURFACE, SURFACE_MONITOR_XPATH), (MonitorType.VOLUME, VOLUME_MONITOR_XPATH),
                        (MonitorType.FUNCTION_OBJECT, FUNCTION_OBJECT_MONITOR_XPATH)):
        for e in db.getElements(xpath):
            if exclude is not None and e.findtext('uuid', default='', namespaces=nsmap) == str(exclude):
                continue
            if fn := e.findtext('functionName', default='', namespaces=nsmap):
                taken.add(fn)
                if kind == MonitorType.FORCE:
                    taken.add(fn + '_forces')
    try:  # user-defined scalars and v13 Lagrangian clouds are function objects named by their field / cloud
        taken.update(fieldName for _sid, fieldName in db.getUserDefinedScalars())
        from foamflow.base.model.DPM_model import DPMModelManager
        taken.update(c.name for c in (DPMModelManager.properties().clouds or []))
    except Exception as exc:  # noqa: BLE001 -- no models: nothing more is taken
        logger.debug('no models; nothing more is taken: %s', exc)
    return taken


def uniqueFunctionName(name: str, force: bool = False, exclude=None) -> str:
    base = functionNameFromName(name)
    taken = _takenFunctionNames(exclude)

    if _RESERVED_FUNCTION_NAME.match(base):  # a suffix would stay in the reserved family (mag1_2)
        base = f'm_{base}'

    def free(candidate):
        return candidate not in taken and not (force and candidate + '_forces' in taken)

    candidate, n = base, 1
    while not free(candidate):
        n += 1
        candidate = f'{base}_{n}'
    return candidate


def _nameNewFunction(data, force: bool = False) -> None:
    """Name the function object of a monitor being added (GG-805). Only the
    default from new() (the uuid word) or a clash is replaced."""
    base = data.monitorBase
    current = base.functionName
    if current and current != uuidToNnstr(base.uuid) and current not in _takenFunctionNames(base.uuid):
        return
    base.functionName = uniqueFunctionName(base.name, force=force, exclude=base.uuid)


class MonitorManager:
    @staticmethod
    def isExistingName(name):
        return CoreDB().exists(f'monitors/*/*[name="{name}"]')

    @staticmethod
    def getForceMonitors():
        return [ForceMonitorConfiguration.fromElement(e) for e in CoreDB().getElements(FORCE_MONITOR_XPATH)]

    @staticmethod
    def getPointMonitors():
        return [PointMonitorConfiguration.fromElement(e) for e in CoreDB().getElements(POINT_MONITOR_XPATH)]

    @staticmethod
    def getSurfaceMonitors():
        return [SurfaceMonitorConfiguration.fromElement(e) for e in CoreDB().getElements(SURFACE_MONITOR_XPATH)]

    @staticmethod
    def getVolumeMonitors():
        return [VolumeMonitorConfiguration.fromElement(e) for e in CoreDB().getElements(VOLUME_MONITOR_XPATH)]

    @staticmethod
    def getFunctionObjectMonitors():
        return [FunctionObjectMonitorConfiguration.fromElement(e)
                for e in CoreDB().getElements(FUNCTION_OBJECT_MONITOR_XPATH)]

    @staticmethod
    def getForceMonitor(uuid):
        return ForceMonitorConfiguration.fromElement(_forceMonitor(uuid))

    @staticmethod
    def getPointMonitor(uuid):
        return PointMonitorConfiguration.fromElement(_pointMonitor(uuid))

    @staticmethod
    def getSurfaceMonitor(uuid):
        return SurfaceMonitorConfiguration.fromElement(_surfaceMonitor(uuid))

    @staticmethod
    def getVolumeMonitor(uuid):
        return VolumeMonitorConfiguration.fromElement(_volumeMonitor(uuid))

    @staticmethod
    def getFunctionObjectMonitor(uuid):
        return FunctionObjectMonitorConfiguration.fromElement(_functionObjectMonitor(uuid))

    @staticmethod
    def newForceMonitor():
        return ForceMonitorConfiguration.new()

    @staticmethod
    def newPointMonitor():
        return PointMonitorConfiguration.new()

    @staticmethod
    def newSurfaceMonitor():
        return SurfaceMonitorConfiguration.new()

    @staticmethod
    def newVolumeMonitor():
        return VolumeMonitorConfiguration.new()

    @staticmethod
    def newFunctionObjectMonitor(functionObjectKey: str):
        return FunctionObjectMonitorConfiguration.new(functionObjectKey)

    @staticmethod
    def addForceMonitor(data: ForceMonitorConfiguration):
        # CoreDB writes must run inside a transaction (require_transaction).
        with CoreDB():
            _nameNewFunction(data, force=True)  # GG-805
            CoreDB().addElement(FORCE_MONITORS_XPATH, data.toElement())

    @staticmethod
    def addPointMonitor(data: PointMonitorConfiguration):
        with CoreDB():
            _nameNewFunction(data)
            CoreDB().addElement(POINT_MONITORS_XPATH, data.toElement())

    @staticmethod
    def addSurfaceMonitor(data:SurfaceMonitorConfiguration):
        with CoreDB():
            _nameNewFunction(data)
            CoreDB().addElement(SURFACE_MONITORS_XPATH, data.toElement())

    @staticmethod
    def addVolumeMonitor(data: VolumeMonitorConfiguration):
        with CoreDB():
            _nameNewFunction(data)
            CoreDB().addElement(VOLUME_MONITORS_XPATH, data.toElement())

    @staticmethod
    def addFunctionObjectMonitor(data: FunctionObjectMonitorConfiguration):
        with CoreDB():
            if not CoreDB().exists(FUNCTION_OBJECT_MONITORS_XPATH):
                CoreDB().addElement('/monitors', E('functionObjects'))
            _nameNewFunction(data)
            CoreDB().addElement(FUNCTION_OBJECT_MONITORS_XPATH, data.toElement())

    @staticmethod
    def updateForceMonitor(data: ForceMonitorConfiguration):
        xpath = _forceMonitorXPath(data.monitorBase.uuid)
        try:
            with CoreDB() as db:
                _setNameAndWriteInterval(db, xpath, data.monitorBase)  # LWB-089

                db.setValue(xpath + '/forceDirection/specificationMethod', data.forceDirection.specificationMethod.value)
                db.replaceElement(xpath + '/forceDirection/dragDirection',
                                  data.forceDirection.dragDirection.toElement('dragDirection'))
                db.replaceElement(xpath + '/forceDirection/liftDirection',
                                  data.forceDirection.liftDirection.toElement('liftDirection'))

                if data.forceDirection.specificationMethod == DirectionSpecificationMethod.AOA_AOS:
                    db.setValue(xpath + '/forceDirection/angleOfSideslip', data.forceDirection.angleOfSideslip)
                    db.setValue(xpath + '/forceDirection/angleOfAttack', data.forceDirection.angleOfAttack)

                db.replaceElement(xpath + '/centerOfRotation', data.centerOfRotation.toElement('centerOfRotation'))
                db.replaceElement(xpath + '/pitchAxisDirection', pitchAxisOrBlank(data.pitchAxisDirection).toElement('pitchAxisDirection'))  # FA-RL9-4, DF-23
                db.setValue(xpath + '/region', data.region)
                db.setValue(xpath + '/boundaries', ' ' .join(data.boundaries))
                if db.exists(xpath + '/coefficients'):  # GG-807: absent means on
                    db.setValue(xpath + '/coefficients', 'true' if data.coefficients else 'false')
                elif not data.coefficients:
                    db.addElement(xpath, E('coefficients', 'false'))
                _setWriteControl(db, xpath, data.monitorBase)
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e))

    @staticmethod
    def updatePointMonitor(data: PointMonitorConfiguration):
        xpath = _pointMonitorXPath(data.monitorBase.uuid)
        try:
            with CoreDB() as db:
                _setNameAndWriteInterval(db, xpath, data.monitorBase)  # LWB-089

                db.setValue(xpath + '/fieldCategory', data.field.field.category.value)
                db.setValue(xpath + '/fieldCodeName', data.field.field.codeName)
                db.setValue(xpath + '/fieldComponent', str(data.field.component.value))
                db.replaceElement(xpath + '/coordinate', data.coordinate.toElement('coordinate'))
                db.setValue(xpath + '/snapOntoBoundary', 'false' if data.snapOntoBoundary == '0' else 'true')
                db.setValue(xpath + '/boundary', data.snapOntoBoundary)
                db.setValue(xpath + '/region', data.region)
                _setWriteControl(db, xpath, data.monitorBase)
                _setProbeSettings(db, xpath, data)  # MA-034
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e))

    @staticmethod
    def updateSurfaceMonitor(data: SurfaceMonitorConfiguration):
        xpath = _surfaceMonitorXPath(data.monitorBase.uuid)
        try:
            with CoreDB() as db:
                _setNameAndWriteInterval(db, xpath, data.monitorBase)  # LWB-089

                db.setValue(xpath + '/reportType', data.reportType.value)
                db.setValue(xpath + '/fieldCategory', data.field.field.category.value)
                db.setValue(xpath + '/fieldCodeName', data.field.field.codeName)
                db.setValue(xpath + '/fieldComponent', str(data.field.component.value))
                db.setValue(xpath + '/surface', data.surface)
                _setWriteControl(db, xpath, data.monitorBase)
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e))

    @staticmethod
    def updateVolumeMonitor(data: VolumeMonitorConfiguration):
        xpath = _volumeMonitorXPath(data.monitorBase.uuid)
        try:
            with CoreDB() as db:
                _setNameAndWriteInterval(db, xpath, data.monitorBase)  # LWB-089

                db.setValue(xpath + '/reportType', data.reportType.value)
                db.setValue(xpath + '/fieldCategory', data.field.field.category.value)
                db.setValue(xpath + '/fieldCodeName', data.field.field.codeName)
                db.setValue(xpath + '/fieldComponent', str(data.field.component.value))
                db.setValue(xpath + '/volume', data.volume)
                _setWriteControl(db, xpath, data.monitorBase)
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e))

    @staticmethod
    def updateFunctionObjectMonitor(data: FunctionObjectMonitorConfiguration):
        xpath = _functionObjectMonitorXPath(data.monitorBase.uuid)
        try:
            with CoreDB() as db:
                _setNameAndWriteInterval(db, xpath, data.monitorBase)  # LWB-089
                db.setValue(xpath + '/functionObjectKey', data.functionObjectKey)
                db.setValue(xpath + '/region', data.region)
                db.setValue(xpath + '/patches', ' '.join(data.patches))
                db.setValue(xpath + '/fields', ' '.join(data.fields))
                if db.exists(xpath + '/expressionRefs'):
                    db.setValue(xpath + '/expressionRefs', ' '.join(data.expressionRefs))
                else:
                    db.addElement(xpath, E('expressionRefs', ' '.join(data.expressionRefs)))
                _setOptions(db, xpath, data.options)  # R2-fix2 K
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e))

    @staticmethod
    def updatePointMonitorRegion(uuid, region):
        with CoreDB():
            CoreDB().setValue(_pointMonitorXPath(uuid) + '/region', region)

    @staticmethod
    def removeForceMonitor(uuid):
        with CoreDB():
            CoreDB().removeElement(_forceMonitorXPath(uuid))

    @staticmethod
    def removePointMonitor(uuid):
        with CoreDB():
            CoreDB().removeElement(_pointMonitorXPath(uuid))

    @staticmethod
    def removeSurfaceMonitor(uuid):
        with CoreDB():
            CoreDB().removeElement(_surfaceMonitorXPath(uuid))

    @staticmethod
    def removeVolumeMonitor(uuid):
        with CoreDB():
            CoreDB().removeElement(_volumeMonitorXPath(uuid))

    @staticmethod
    def removeFunctionObjectMonitor(uuid):
        with CoreDB():
            CoreDB().removeElement(_functionObjectMonitorXPath(uuid))

    @staticmethod
    def clearMonitors():
        with CoreDB() as db:
            db.clearElement(FORCE_MONITORS_XPATH)
            db.clearElement(POINT_MONITORS_XPATH)
            db.clearElement(SURFACE_MONITORS_XPATH)
            db.clearElement(VOLUME_MONITORS_XPATH)
            if db.exists(FUNCTION_OBJECT_MONITORS_XPATH):
                db.clearElement(FUNCTION_OBJECT_MONITORS_XPATH)


def _pitchAxisFromElement(e):
    """FU-010: the saved pitch axis.  `toElement` writes `pitchAxisDirection`
    and the schema requires it (optionalVector since DF-23).  DF-23: an empty
    x y z (or a missing element) reads back as None, the blank axis Save and
    the case write refuse; no `yUnit` stands in for it any more (v13 has no
    default, forceCoeffs.C:167)."""
    element = e.find('pitchAxisDirection', namespaces=nsmap)
    return _pitchAxisVectorOrNone(element)


# --------------------------------------------------------------------------- #
# W4 MON-EXPR (API_CONTRACTS G14, MON-11/MON-12): end-of-file override.
#
# Every toElement writes `showChart`, but fromElement never read it, so a
# monitor saved with showChart=false came back true and its chart was shown.
# The read-back below also reads the v64 leaf `enabled` (default true; a
# missing leaf -- every v63 project -- means enabled).
# --------------------------------------------------------------------------- #
_legacyMonitorBaseFromElement = MonitorBaseConfiguration.fromElement

#: class default for configurations built by new() (no element yet)
MonitorBaseConfiguration.enabled = True


def _readBool(e, tag, default):
    child = e.find(tag, namespaces=nsmap)
    if child is None or child.text is None or child.text.strip() == '':
        return default
    return child.text.strip() == 'true'


def _monitorBaseFromElement(e, monitorType):
    base = _legacyMonitorBaseFromElement(e, monitorType)
    base.showChart = _readBool(e, 'showChart', True)
    base.enabled = _readBool(e, 'enabled', True)
    return base


MonitorBaseConfiguration.fromElement = staticmethod(_monitorBaseFromElement)

_MONITOR_KIND_XPATHS = (
    (MonitorType.FORCE, FORCE_MONITOR_XPATH),
    (MonitorType.POINT, POINT_MONITOR_XPATH),
    (MonitorType.SURFACE, SURFACE_MONITOR_XPATH),
    (MonitorType.VOLUME, VOLUME_MONITOR_XPATH),
    (MonitorType.FUNCTION_OBJECT, FUNCTION_OBJECT_MONITOR_XPATH),
)


def monitorXPath(uuid):
    """(MonitorType, xpath) of the monitor with ``uuid`` in any of the 5 kinds, or (None, None)."""
    db = CoreDB()
    for kind, base in _MONITOR_KIND_XPATHS:
        xpath = f'{base}[uuid="{uuid}"]'
        if db.exists(xpath):
            return kind, xpath
    return None, None


def _getMonitor(uuid):
    kind, _ = monitorXPath(uuid)
    getter = {
        MonitorType.FORCE: MonitorManager.getForceMonitor,
        MonitorType.POINT: MonitorManager.getPointMonitor,
        MonitorType.SURFACE: MonitorManager.getSurfaceMonitor,
        MonitorType.VOLUME: MonitorManager.getVolumeMonitor,
        MonitorType.FUNCTION_OBJECT: MonitorManager.getFunctionObjectMonitor,
    }.get(kind)
    return None if getter is None else getter(uuid)


def _setShowChart(uuid, show: bool):
    """MON-12: persist showChart (the leaf exists in every monitor element)."""
    kind, xpath = monitorXPath(uuid)
    if kind is None:
        raise LookupError(f'monitor {uuid} not found')
    with CoreDB() as db:
        db.setValue(xpath + '/showChart', 'true' if show else 'false')


def _setEnabled(uuid, enabled: bool):
    """MON-11: persist `enabled`, placed right after `showChart`.

    The leaf is schema v64 (minOccurs=0, default true, after showChart).  On a
    v63 schema the typed monitor kinds refuse it (the replace is validated and
    rolled back); function-object monitors accept it already.
    """
    import copy
    kind, xpath = monitorXPath(uuid)
    if kind is None:
        raise LookupError(f'monitor {uuid} not found')
    with CoreDB() as db:
        element = copy.deepcopy(db.getElement(xpath))
        leaf = element.find('enabled', namespaces=nsmap)
        if leaf is None:
            anchor = element.find('showChart', namespaces=nsmap)
            leaf = E('enabled', 'true' if enabled else 'false')
            if anchor is not None:
                anchor.addnext(leaf)
            else:
                element.append(leaf)
        else:
            leaf.text = 'true' if enabled else 'false'
        db.replaceElement(xpath, element)


def _isEnabled(uuid) -> bool:
    m = _getMonitor(uuid)
    return True if m is None else bool(getattr(m.monitorBase, 'enabled', True))


MonitorManager.monitorXPath = staticmethod(monitorXPath)
MonitorManager.getMonitor = staticmethod(_getMonitor)
MonitorManager.setShowChart = staticmethod(_setShowChart)
MonitorManager.setEnabled = staticmethod(_setEnabled)
MonitorManager.isEnabled = staticmethod(_isEnabled)


# --------------------------------------------------------------------------- #
# W4 MON-EXPR (MON-09): toElement carries `enabled`.  No toElement wrote the
# leaf, so a duplicated (or re-added) disabled monitor came back enabled.  The
# leaf is written right after showChart, and only when false: an enabled
# monitor's element is byte-identical to before (and valid on schema v63).
# --------------------------------------------------------------------------- #
def _withEnabledLeaf(toElement):
    def wrapped(self):
        element = toElement(self)
        if not getattr(self.monitorBase, 'enabled', True):
            anchor = element.find('showChart', namespaces=nsmap)
            if anchor is None:
                anchor = next((c for c in element if c.tag.endswith('showChart')), None)
            leaf = E('enabled', 'false')
            if anchor is not None:
                anchor.addnext(leaf)
            else:
                element.append(leaf)
        return element
    wrapped.__wrapped__ = toElement
    return wrapped


for _cls in (ForceMonitorConfiguration, PointMonitorConfiguration, SurfaceMonitorConfiguration,
             VolumeMonitorConfiguration, FunctionObjectMonitorConfiguration):
    _cls.toElement = _withEnabledLeaf(_cls.toElement)
del _cls


# --------------------------------------------------------------------------- #
# W4 MON-EXPR P-RMEX-8: the monitor dialogs parsed writeInterval with
# PFloat(low=0, lowInclusive=False), so 0.5 was stored although the generated
# function objects use writeControl/executeControl timeStep, whose interval is
# an integer (ControlDict int()s it).  PWriteInterval is the dialogs' rule and
# matches results().monitors (ValidationError code `interval`): an integer >= 1.
# A user parameter ($name) must resolve to such an integer as well.
# --------------------------------------------------------------------------- #
from foamflow_core.pfloat import PFloat as _PFloat  # noqa: E402


class PWriteInterval(_PFloat):
    def __init__(self, text: str, name: str = '', **_ignored):
        super().__init__(text, name, low=1)
        if not float(self).is_integer():
            from PySide6.QtWidgets import QApplication
            raise ValueError(f"{name} {QApplication.translate('PFloat', 'must be a whole number of time steps')}")
        if not self._isParam:
            self._text = str(int(float(self)))


# LWB-089 (t110): renaming a monitor through Edit was lost -- the five
# update*Monitor writers stored writeInterval but never the name, so the DB
# kept "point-mon-1". R2-fix5 FO GG-784: the function-object entry name
# (functionName) follows the typed name when it was itself derived from the
# old display name (GG-805); a uuid word or a hand-set name keeps its
# postProcessing/<functionName>/ folder. Appended so no register-cited line moves.
def _derivedFromName(functionName: str, name: str) -> bool:
    """True when `functionName` is what GG-805 gives `name`: its word, or the word plus a `_<n>` suffix."""
    word = functionNameFromName(name)
    if _RESERVED_FUNCTION_NAME.match(word):
        word = f'm_{word}'
    return bool(re.fullmatch(re.escape(word) + r'(_\d+)?', functionName or ''))


def _setNameAndWriteInterval(db, xpath, base) -> None:
    if base.name:
        oldName = db.getValue(xpath + '/name') if db.exists(xpath + '/name') else ''
        stored = db.getValue(xpath + '/functionName') if db.exists(xpath + '/functionName') else ''
        db.setValue(xpath + '/name', base.name)
        if oldName and base.name != oldName and stored and _derivedFromName(stored, oldName):
            renamed = uniqueFunctionName(base.name, force=base.type == MonitorType.FORCE, exclude=base.uuid)
            if renamed != stored:
                db.setValue(xpath + '/functionName', renamed)
                base.functionName = renamed
    db.setValue(xpath + '/writeInterval', base.writeInterval)


# R2-fix3 T GG-688/753-758/785/797/806: the monitor's write control. Absent means
# 'timeStep' (every writeInterval steps), so old projects load unchanged.
def _writeControlElements(base) -> list:
    return [E('writeControl', base.writeControl)] if base.writeControl != 'timeStep' else []


def _setWriteControl(db, xpath, base) -> None:
    if db.exists(xpath + '/writeControl'):
        db.setValue(xpath + '/writeControl', base.writeControl)
    elif base.writeControl != 'timeStep':
        db.addElement(xpath, E('writeControl', base.writeControl))
    _setOptions(db, xpath, base.options)  # R2-fix5 GFOS


# R2-fix5 GFOS MA-034: optional point-monitor leaves, absent = the v13 default (probes.C:282-303).
def _probeElements(data) -> list:
    out = []
    if not data.fixedLocations:
        out.append(E('fixedLocations', 'false'))
    if data.interpolationScheme != 'cell':
        out.append(E('interpolationScheme', data.interpolationScheme))
    return out


def _setProbeSettings(db, xpath, data) -> None:
    for leaf, value, isDefault in (('fixedLocations', 'true' if data.fixedLocations else 'false', data.fixedLocations),
                                   ('interpolationScheme', data.interpolationScheme,
                                    data.interpolationScheme == 'cell')):
        if db.exists(f'{xpath}/{leaf}'):
            db.setValue(f'{xpath}/{leaf}', value)
        elif not isDefault:
            db.addElement(xpath, E(leaf, value))


# --------------------------------------------------------------------------- DF-23 (GW.6 gap, owner yes 2026-12-07)
from types import SimpleNamespace  # noqa: E402

# The force monitor's pitch axis starts blank (OpenFOAM 13 forceCoeffs reads pitchAxis with no default,
# forceCoeffs.C:167): None in the configuration, an empty x y z in the document (schema optionalVector).
def _blankAxisElement(tag):
    """`<tag>` with empty x y z: how the document holds the blank axis."""
    from lxml import etree
    from foamflow.coredb.libdb import ns
    element = etree.Element(f'{{{ns}}}{tag}', nsmap={None: ns})
    for c in 'xyz':
        etree.SubElement(element, f'{{{ns}}}{c}').text = ''
    return element


#: Stands in for a blank (None) axis where a Vector is serialised: ``.toElement(tag)`` gives empty x y z.
BLANK_PITCH_AXIS = SimpleNamespace(toElement=_blankAxisElement)


def pitchAxisOrBlank(axis):
    """`axis`, or :data:`BLANK_PITCH_AXIS` when it is None (the blank axis)."""
    return BLANK_PITCH_AXIS if axis is None else axis


_ForceMonitorConfiguration_toElement_before_df23 = ForceMonitorConfiguration.toElement


def _ForceMonitorConfiguration_toElement_df23(self):
    """The force monitor's element; a blank (None) pitch axis is written as empty x y z (DF-23). The class body
    keeps ``self.pitchAxisDirection.toElement('pitchAxisDirection')`` so the address stays derivable."""
    if self.pitchAxisDirection is not None:
        return _ForceMonitorConfiguration_toElement_before_df23(self)
    self.pitchAxisDirection = BLANK_PITCH_AXIS
    try:
        return _ForceMonitorConfiguration_toElement_before_df23(self)
    finally:
        self.pitchAxisDirection = None


_ForceMonitorConfiguration_toElement_df23.__wrapped__ = _ForceMonitorConfiguration_toElement_before_df23
ForceMonitorConfiguration.toElement = _ForceMonitorConfiguration_toElement_df23


def _pitchAxisVectorOrNone(element):
    if element is None:
        return None
    texts = [(element.findtext(c, default='', namespaces=nsmap) or '').strip() for c in 'xyz']
    if not any(texts):
        return None
    return Vector.fromElement(element)

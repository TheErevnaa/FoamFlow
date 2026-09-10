# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from foamflow.base.graphic.props_xml import propsFromElement, propsToElement
from foamflow.base.xml_helper import Vector
from foamflow.coredb import coredb
from foamflow.coredb.coredb import CoreDB, nsmap
from foamflow.coredb.libdb import E, xmlToStr


REPORTS_XPATH = '/reports'
FUNCTION_OBJECT_REPORTS_XPATH = '/reports/functionObjects'
FUNCTION_OBJECT_REPORT_XPATH = '/reports/functionObjects/functionObjectReport'
REPORT_DEFINITIONS_XPATH = '/reports/definitions'
REPORT_DEFINITION_XPATH = '/reports/definitions/report'


def _functionObjectReportXPath(uuid):
    return f'{FUNCTION_OBJECT_REPORT_XPATH}[uuid="{uuid}"]'


def _reportDefinitionXPath(uuid):
    return f'{REPORT_DEFINITION_XPATH}[uuid="{uuid}"]'


@dataclass
class ReportDefinition:
    """Saved Results Workspace report launcher.

    Function-object reports have a richer legacy model below. This generic
    model lets Fluent-style Reports keep named instances for Force, Point,
    Surface, Volume, Flux, Collateral Fields, DPM, etc., while each dialog can
    add detailed ``options`` keys over time.
    """

    uuid: UUID
    name: str
    kind: str
    options: dict = field(default_factory=dict)

    @staticmethod
    def new(name: str, kind: str, options: dict | None = None):
        return ReportDefinition(uuid=uuid4(), name=name, kind=kind,
                                options=options or {})

    @staticmethod
    def fromElement(e):
        return ReportDefinition(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            kind=e.find('kind', namespaces=nsmap).text,
            options=propsFromElement(e, 'options'),
        )

    def toElement(self):
        return E('report',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('kind', self.kind),
                 propsToElement('options', self.options))


@dataclass
class FunctionObjectReportConfiguration:
    uuid: UUID
    name: str
    functionObjectKey: str
    region: str = ''
    patches: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    expressionRefs: list[str] = field(default_factory=list)
    direction: Vector = field(default_factory=Vector.xUnit)
    layerCount: int = 3

    @classmethod
    def new(cls, functionObjectKey: str):
        uuid = uuid4()
        return FunctionObjectReportConfiguration(
            uuid=uuid,
            name=ReportManager.newName(),
            functionObjectKey=functionObjectKey,
        )

    @staticmethod
    def fromElement(e):
        patches_text = e.find('patches', namespaces=nsmap).text or ''
        fields_text = e.find('fields', namespaces=nsmap).text or ''
        expression_refs = e.findtext('expressionRefs', default='', namespaces=nsmap) or ''
        return FunctionObjectReportConfiguration(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            functionObjectKey=e.find('functionObjectKey', namespaces=nsmap).text,
            region=xmlToStr(e.find('region', namespaces=nsmap).text),
            patches=patches_text.split(),
            fields=[item for item in fields_text.replace(',', ' ').split() if item],
            expressionRefs=[item for item in expression_refs.replace(',', ' ').split() if item],
            direction=Vector.fromElement(e.find('direction', namespaces=nsmap)),
            layerCount=int(e.find('layerCount', namespaces=nsmap).text),
        )

    def toElement(self):
        return E('functionObjectReport',
                 E('uuid', self.uuid),
                 E('name', self.name),
                 E('functionObjectKey', self.functionObjectKey),
                 E('region', self.region),
                 E('patches', ' '.join(self.patches)),
                 E('fields', ' '.join(self.fields)),
                 E('expressionRefs', ' '.join(self.expressionRefs)),
                 self.direction.toElement('direction'),
                 E('layerCount', str(self.layerCount)))


class ReportManager:
    @staticmethod
    def newName(kind: str = 'function'):
        if kind != 'function':
            return ReportManager.newDefinitionName(kind)
        i = 1
        name = 'function-report-1'
        while ReportManager.isExistingName(name):
            i += 1
            name = f'function-report-{i}'
        return name

    @staticmethod
    def isExistingName(name):
        if not coredb.loaded():
            return False
        return CoreDB().exists(f'reports/*/*[name="{name}"]')

    @staticmethod
    def ensureBranch():
        db = CoreDB()
        if not db.exists(REPORTS_XPATH):
            db.addElement('/configuration',
                          E('reports', E('functionObjects'), E('definitions')))
            return
        if not db.exists(FUNCTION_OBJECT_REPORTS_XPATH):
            db.addElement(REPORTS_XPATH, E('functionObjects'))
        if not db.exists(REPORT_DEFINITIONS_XPATH):
            db.addElement(REPORTS_XPATH, E('definitions'))

    @staticmethod
    def getFunctionObjectReports():
        if not coredb.loaded() or not CoreDB().exists(FUNCTION_OBJECT_REPORTS_XPATH):
            return []
        return [FunctionObjectReportConfiguration.fromElement(e)
                for e in CoreDB().getElements(FUNCTION_OBJECT_REPORT_XPATH)]

    @staticmethod
    def addFunctionObjectReport(data: FunctionObjectReportConfiguration):
        with CoreDB():
            ReportManager.ensureBranch()
            CoreDB().addElement(FUNCTION_OBJECT_REPORTS_XPATH, data.toElement())

    @staticmethod
    def updateFunctionObjectReport(data: FunctionObjectReportConfiguration):
        with CoreDB():
            ReportManager.ensureBranch()
            CoreDB().replaceElement(_functionObjectReportXPath(data.uuid),
                                    data.toElement())

    @staticmethod
    def removeFunctionObjectReport(uuid):
        with CoreDB():
            if CoreDB().exists(FUNCTION_OBJECT_REPORTS_XPATH):
                CoreDB().removeElement(_functionObjectReportXPath(uuid))

    @staticmethod
    def newDefinitionName(kind: str) -> str:
        base = f'{kind}-report'
        existing = {report.name for report in ReportManager.getReportDefinitions()}
        existing.update(report.name for report in ReportManager.getFunctionObjectReports())
        i = 1
        name = f'{base}-{i}'
        while name in existing:
            i += 1
            name = f'{base}-{i}'
        return name

    @staticmethod
    def getReportDefinitions() -> list[ReportDefinition]:
        if not coredb.loaded() or not CoreDB().exists(REPORT_DEFINITIONS_XPATH):
            return []
        return [ReportDefinition.fromElement(e)
                for e in CoreDB().getElements(REPORT_DEFINITION_XPATH)]

    @staticmethod
    def addReportDefinition(report: ReportDefinition) -> None:
        with CoreDB():
            ReportManager.ensureBranch()
            CoreDB().addElement(REPORT_DEFINITIONS_XPATH, report.toElement())

    @staticmethod
    def updateReportDefinition(report: ReportDefinition) -> None:
        with CoreDB():
            ReportManager.ensureBranch()
            if CoreDB().exists(_reportDefinitionXPath(report.uuid)):
                CoreDB().removeElement(_reportDefinitionXPath(report.uuid))
            CoreDB().addElement(REPORT_DEFINITIONS_XPATH, report.toElement())

    @staticmethod
    def removeReportDefinition(uuid) -> None:
        with CoreDB():
            if CoreDB().exists(_reportDefinitionXPath(uuid)):
                CoreDB().removeElement(_reportDefinitionXPath(uuid))

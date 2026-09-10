#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Persisted Results Workspace plot definitions."""
from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.graphic.props_xml import propsFromElement, propsToElement

PLOTS_XPATH = '/reports/plots'
PLOT_XPATH = PLOTS_XPATH + '/plot'


def _plotXPath(uid: UUID) -> str:
    return f'{PLOT_XPATH}[uuid="{uid}"]'


@dataclass
class PlotDefinition:
    uuid: UUID
    name: str
    kind: str
    options: dict = field(default_factory=dict)

    @staticmethod
    def new(name: str, kind: str, options: dict | None = None):
        return PlotDefinition(uuid=uuid4(), name=name, kind=kind,
                              options=options or {})

    @staticmethod
    def fromElement(e):
        return PlotDefinition(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            kind=e.find('kind', namespaces=nsmap).text,
            options=propsFromElement(e, 'options'),
        )

    def toElement(self):
        return E('plot',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('kind', self.kind),
                 propsToElement('options', self.options))


class PlotDefinitionManager:
    @staticmethod
    def ensureBranch():
        db = coredb.CoreDB()
        if not db.exists('/reports'):
            db.addElement('/configuration', E('reports', E('plots')))
        elif not db.exists(PLOTS_XPATH):
            db.addElement('/reports', E('plots'))

    @staticmethod
    def newName(kind: str = 'xy') -> str:
        base = f'{kind}-plot'
        existing = {plot.name for plot in PlotDefinitionManager.plots()}
        i = 1
        name = f'{base}-{i}'
        while name in existing:
            i += 1
            name = f'{base}-{i}'
        return name

    @staticmethod
    def plots() -> list[PlotDefinition]:
        if not coredb.loaded() or not coredb.CoreDB().exists(PLOTS_XPATH):
            return []
        return [PlotDefinition.fromElement(e)
                for e in coredb.CoreDB().getElements(PLOT_XPATH)]

    @staticmethod
    def addPlot(plot: PlotDefinition) -> None:
        with coredb.CoreDB():
            PlotDefinitionManager.ensureBranch()
            coredb.CoreDB().addElement(PLOTS_XPATH, plot.toElement())

    @staticmethod
    def updatePlot(plot: PlotDefinition) -> None:
        with coredb.CoreDB():
            PlotDefinitionManager.ensureBranch()
            if coredb.CoreDB().exists(_plotXPath(plot.uuid)):
                coredb.CoreDB().removeElement(_plotXPath(plot.uuid))
            coredb.CoreDB().addElement(PLOTS_XPATH, plot.toElement())

    @staticmethod
    def removePlot(uid: UUID) -> None:
        with coredb.CoreDB():
            if coredb.CoreDB().exists(_plotXPath(uid)):
                coredb.CoreDB().removeElement(_plotXPath(uid))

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


# --- W4 PLOT (append): plots as expression consumers (D-4) -----------------------------
def plotQuantityFields(options: dict) -> list:
    """Field names a plot's quantities read: each series / fields / field / qx token
    as written and its base field (``mag(U)`` and ``U_x`` read ``U``)."""
    from foamflow.base.plot.plot_builder import baseField
    tokens = [part.partition('|')[0] for part in str(options.get('series', '')).split(';')]
    tokens += str(options.get('fields', '')).split(',')
    tokens += [str(options.get('field', '')), str(options.get('qx', ''))]
    out = []
    for token in (t.strip() for t in tokens):
        if token:
            out += [token, baseField(token)]
    return list(dict.fromkeys(out))


def plotExpressionConsumers(expression) -> list:
    """``(kind, id, name, slot)`` of every plot that reads ``expression``'s output field."""
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    word = expression_field_name(expression)
    return [('plot', str(p.uuid), p.name, 'options')
            for p in PlotDefinitionManager.plots() if word in plotQuantityFields(p.options or {})]


def _registerExpressionSlot() -> None:
    from foamflow.base.expression.expression import register_reference_slot
    register_reference_slot('plot', plotExpressionConsumers)


_registerExpressionSlot()


# FF-0259 Q4 (owner's decision 2026-11-19): deleting a plot clears its chart-id entry
# (/reports/charts) in the same transaction; the counter keeps its value, so the id
# is never given again (foamflow/base/plot/chart_ids.py).
_removePlotKeepingChartId = PlotDefinitionManager.removePlot


def _removePlotAndChartId(uid: UUID) -> None:
    from foamflow.base.plot import chart_ids
    with coredb.CoreDB():
        _removePlotKeepingChartId(uid)
        chart_ids.forget(chart_ids.plot_key(uid))


_removePlotAndChartId.__wrapped__ = _removePlotKeepingChartId
PlotDefinitionManager.removePlot = staticmethod(_removePlotAndChartId)

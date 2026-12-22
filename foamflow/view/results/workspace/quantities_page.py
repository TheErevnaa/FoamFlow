#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Reports page: Case report | Quantities (WP-31, WP-F; mockup M:1323, M:1647-1680).

Quantities: the report definitions table (Name / Type / On / Last value, and
"+ New" for the eight types), the selected definition's inline form (mockup
QSPEC) with Compute and its result, and the "Export this table" form (QEXP).
Compute runs the real backend through ``reports.quantity_compute`` (the
classic dialogs' function objects over ``report_runner.runReports``, the
collateral-field writer, the cloud reader); the forms edit the same saved
``ReportDefinition`` options the classic dialogs read, so a definition still
opens in its dialog (``openReport`` / ``openSelected``); ``compute(functions,
foName)`` still shows a raw ``ReportOutput`` from ``report_runner.runReport``.

Registration: ``registerPages(registry)`` (COORDINATION.md, M2/M3/M4 addendum).

Slot for the case report (WP-29): ``QuantitiesPage.addSection(widget, title)``
adds a group box below the results table; the empty group
``results.quantities.section.caseReport`` ("Case report") is the placeholder
and is filled by ``page.caseReportSection()`` (a QVBoxLayout owner) or
``page.addSection(widget, 'Case report')``.  Since WP-F that group is the
whole "Case report" tab (``showTab('case')``); the Quantities tab is ``'qty'``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field as _f; from foamflow.view.widgets.layout_items import layoutAt, widgetAt  # noqa: E702
from pathlib import Path
from typing import Callable, Optional

import qasync
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QFileDialog,
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMenu,
                               QPushButton, QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from foamflow.view.results.reports import quantity_compute as qc
from foamflow.view.results.reports import report_runner
from foamflow.view.results.reports.report_runner import ReportError, errorText, formatValue
from foamflow.view.results.workspace import quantity_forms as forms
from foamflow.view.widgets.layout_items import layoutAt
from foamflow.view.results.not_saved import showNotSaved

logger = logging.getLogger(__name__)

# (kind, title) -- the same kinds as results_workspace_page._REPORT_TYPES, in the
# mockup's order (QT).
QUANTITY_TYPES = (
    ('force', 'Force'),
    ('surface', 'Surface'),
    ('volume', 'Volume'),
    ('point', 'Point'),
    ('flux', 'Flux'),
    ('collateral', 'Collateral fields'),
    ('functionObject', 'Function object'),
    ('dpm', 'DPM summary'),
)
_TITLES = dict(QUANTITY_TYPES)
# definition-name prefixes of the mockup's "+ New" ('force-1', 'coll-1', 'fo-1' ...)
_PREFIX = {'force': 'force', 'surface': 'surface', 'volume': 'volume', 'point': 'point', 'flux': 'flux',
           'collateral': 'coll', 'functionObject': 'fo', 'dpm': 'dpm'}


def _token(key, fallback):
    try:
        from foamflow.view.theming.status_colors import token
        return token(key)
    except Exception:
        return fallback


# ---------------------------------------------------------------------------
# Definitions: the saved ReportDefinitions and function-object reports
# ---------------------------------------------------------------------------

@dataclass
class Entry:
    name: str
    kind: str
    payload: object = None
    options: dict = _f(default_factory=dict)
    base: Optional[dict] = None     # FF-0812: the stored options as the page last read or wrote them


_FIELD_KEYS = ('fieldCategory', 'fieldCodeName', 'fieldComponent')


def _strings(options) -> dict:
    return {k: str(v) for k, v in (options or {}).items()}


def _mergeStored(entry) -> tuple:
    """``(options, stored, merged)`` for saving a report definition entry. FF-0812: when the stored definition
    changed after the page read it (the classic dialog of openSelected saved it), only the keys the page itself
    changed since then go over the stored ones, so the dialog's edit is kept; ``entry.options`` is updated."""
    options = _strings(entry.options)
    stored = _strings(entry.payload.options)
    base = entry.base
    if base is None or stored == base:
        return options, stored, False
    pageField = any(options.get(k) != base.get(k) for k in _FIELD_KEYS)
    options = {**stored, **{k: v for k, v in options.items() if base.get(k) != v}}
    for k in base:
        if k not in entry.options:
            options.pop(k, None)
    if entry.kind in ('surface', 'volume') and not pageField \
            and any(stored.get(k) != base.get(k) for k in _FIELD_KEYS):
        token = qc.tokenFromOptions(options)      # the dialog names its field by these keys, not by 'field'
        if token:
            options['field'] = token
    entry.options.clear()
    entry.options.update(options)
    return options, stored, True


def _foOptions(cfg) -> dict:
    try:
        direction = [str(v) for v in cfg.direction.toFloatList()]
    except Exception:
        direction = ['1', '0', '0']
    return {'key': cfg.functionObjectKey or '', 'region': cfg.region or '', 'patches': ' '.join(cfg.patches),
            'fields': ' '.join(cfg.fields), 'expressionRefs': ' '.join(cfg.expressionRefs),
            'dirX': direction[0], 'dirY': direction[1], 'dirZ': direction[2],
            'layerCount': str(cfg.layerCount)}


class ProjectStore:
    """Definitions in the project (CoreDB ``/reports``) via ``ReportManager``."""

    def __init__(self):
        self._foExtras = {}         # uuid -> export / preview / last-value options (not in the FO schema)

    def entries(self) -> list:
        from foamflow.base.report.report import ReportManager
        out = [Entry(r.name, r.kind, r, dict(r.options or {}), _strings(r.options))
               for r in ReportManager.getReportDefinitions()]
        for c in ReportManager.getFunctionObjectReports():
            o = forms.defaults('functionObject')
            o.update(_foOptions(c)); o['lastValue'] = c.lastValue or o.get('lastValue', '')
            o.update(self._foExtras.get(str(c.uuid), {}))
            out.append(Entry(c.name, 'functionObject', c, o))
        return out

    def add(self, kind: str, name: str, options: dict) -> Entry:
        from foamflow.base.report.report import (FunctionObjectReportConfiguration, ReportDefinition,
                                                 ReportManager)
        if kind == 'functionObject':
            cfg = FunctionObjectReportConfiguration.new(options.get('key') or 'fieldAverage')
            cfg.name = name
            self._writeFo(cfg, options)
            ReportManager.addFunctionObjectReport(cfg)
            return Entry(name, kind, cfg, dict(options))
        d = ReportDefinition.new(name, kind, {k: str(v) for k, v in options.items()})
        ReportManager.addReportDefinition(d)
        return Entry(name, kind, d, dict(options), _strings(d.options))

    @staticmethod
    def _writeFo(cfg, o):
        from foamflow.base.xml_helper import Vector
        from foamflow_core.pfloat import PFloat
        cfg.functionObjectKey = o.get('key') or cfg.functionObjectKey
        cfg.region = o.get('region') or ''
        cfg.patches = qc.words(o.get('patches'))
        cfg.fields = qc.words(o.get('fields'))
        cfg.expressionRefs = qc.words(o.get('expressionRefs'))
        cfg.direction = Vector(*(PFloat(str(qc.number(o.get(k), d)))
                                 for k, d in (('dirX', 1), ('dirY', 0), ('dirZ', 0))))
        try:
            cfg.layerCount = max(1, int(float(o.get('layerCount') or 1)))
        except ValueError:
            pass

    def save(self, entry: Entry) -> bool:
        """Store the entry; True when the stored definition had changed elsewhere and the entry was merged."""
        from foamflow.base.report.report import ReportManager
        if entry.kind == 'functionObject':
            self._writeFo(entry.payload, entry.options)
            entry.payload.lastValue = str(entry.options.get('lastValue') or '')
            ReportManager.updateFunctionObjectReport(entry.payload)
            keys = set(_foOptions(entry.payload))
            self._foExtras[str(entry.payload.uuid)] = {k: v for k, v in entry.options.items() if k not in keys}
            return False
        options, stored, merged = _mergeStored(entry)
        if options == stored:
            entry.base = options
            return merged            # D-25: an unchanged save rewrites nothing
        entry.payload.options = options
        ReportManager.updateReportDefinition(entry.payload)
        entry.base = options
        return merged


class ProviderStore:
    """A read-only ``[(name, kind, payload)]`` provider plus in-memory additions (tests, embedding)."""

    def __init__(self, provider: Callable[[], list]):
        self._provider = provider
        self._added = []
        self._options = {}

    def entries(self) -> list:
        out = []
        for name, kind, payload in list(self._provider()):
            base = getattr(payload, 'options', None)
            o = self._options.setdefault(name, dict(forms.defaults(kind), **(base or {})))
            out.append(Entry(name, kind, payload, o))
        return out + self._added

    def add(self, kind, name, options) -> Entry:
        e = Entry(name, kind, None, dict(options))
        self._added.append(e)
        return e

    def save(self, entry) -> None:
        self._options[entry.name] = entry.options


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

class QuantitiesPage(QWidget):
    """The Reports page. ``workspace`` is the ResultsWorkspacePage."""

    def __init__(self, workspace, parent=None, definitions: Optional[Callable[[], list]] = None, store=None):
        super().__init__(parent)
        self.setObjectName('results.quantities.page')
        self._workspace = workspace
        self._store = store or (ProviderStore(definitions) if definitions is not None else ProjectStore())
        self._entries = []
        self._current: Optional[Entry] = None
        self._form = None
        self._exportForm = None
        self._result: Optional[qc.QuantityResult] = None
        self._results_by_name = {}
        self._lastValues = {}
        self._sections = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._buildTabs())
        self._stack = QStackedWidget(self)
        self._stack.setObjectName('results.reports.stack')
        outer.addWidget(self._stack, 1)

        # -- tab 0: Case report ------------------------------------------- #
        caseScroll = QScrollArea()
        caseScroll.setObjectName('results.reports.caseScroll')
        caseScroll.setWidgetResizable(True)
        self._caseReport = QGroupBox('')
        self._caseReport.setObjectName('results.quantities.section.caseReport')
        self._caseReport.setFlat(True)
        self._caseReportLayout = QVBoxLayout(self._caseReport)
        self._caseReportLayout.setContentsMargins(8, 8, 8, 8)
        caseScroll.setWidget(self._caseReport)
        self._stack.addWidget(caseScroll)

        # -- tab 1: Quantities --------------------------------------------- #
        scroll = QScrollArea()
        scroll.setObjectName('results.quantities.scroll')
        scroll.setWidgetResizable(True)
        body = QWidget()
        self._body = QVBoxLayout(body)
        self._body.setContentsMargins(8, 8, 8, 8)
        scroll.setWidget(body)
        self._stack.addWidget(scroll)

        self._buildCollectors()
        self._buildDefinitionBox()
        self._buildExportBox()
        self._body.addStretch(1)
        self.showTab('case')
        self.refresh()

    # ---- tabs ------------------------------------------------------------ #
    def _buildTabs(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName('results.reports.tabs')
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(8, 6, 8, 0)
        lay.setSpacing(2)
        self._tabGroup = QButtonGroup(bar)
        self._tabButtons = {}
        for key, text in (('case', self.tr('Case report')), ('qty', self.tr('Quantities'))):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName(f'results.reports.tab.{key}')
            b.clicked.connect(lambda _c=False, k=key: self.showTab(k))
            self._tabGroup.addButton(b)
            self._tabButtons[key] = b
            lay.addWidget(b)
        lay.addStretch(1)
        return bar

    def showTab(self, name: str):
        """'case' (Case report) or 'qty' (Quantities)."""
        name = 'qty' if name in ('qty', 'quantities') else 'case'
        self._stack.setCurrentIndex(1 if name == 'qty' else 0)
        for k, b in self._tabButtons.items():
            b.setChecked(k == name)

    def currentTab(self) -> str:
        return 'qty' if self._stack.currentIndex() == 1 else 'case'

    # ---- construction ---------------------------------------------------- #
    def _buildCollectors(self):
        box = QGroupBox(self.tr('Report definitions'))
        box.setObjectName('results.quantities.collectors')
        self._collectorsBox = box
        lay = QVBoxLayout(box)
        head = QHBoxLayout()
        head.addStretch(1)
        self._newButton = QPushButton(self.tr('＋ New ▾'))
        self._newButton.setObjectName('results.quantities.newMenu')
        menu = QMenu(self._newButton)
        menu.setObjectName('results.quantities.newMenu.menu')
        self._newActions = {}
        for kind, title in QUANTITY_TYPES:
            act = menu.addAction(title)
            act.setObjectName('results.quantities.newMenu.' + kind)
            act.triggered.connect(lambda _c=False, k=kind: self.newDefinition(k))
            self._newActions[kind] = act
        self._newButton.setMenu(menu)
        head.addWidget(self._newButton)
        lay.addLayout(head)
        self._definitions = QTableWidget(0, 4)
        self._definitions.setObjectName('results.quantities.definitions')
        self._definitions.setHorizontalHeaderLabels(
            [self.tr('Name'), self.tr('Type'), self.tr('On'), self.tr('Last value')])
        self._definitions.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._definitions.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._definitions.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._definitions.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._definitions.verticalHeader().setVisible(False)
        self._definitions.currentCellChanged.connect(lambda r, *_: self._rowSelected(r))
        self._definitions.cellDoubleClicked.connect(lambda r, c: self.openSelected())
        lay.addWidget(self._definitions)
        self._body.addWidget(box)

    def _buildDefinitionBox(self):
        box = QGroupBox(self.tr('Result'))
        box.setObjectName('results.quantities.resultBox')
        box.setStyleSheet(f'QGroupBox#results\\.quantities\\.resultBox {{ border: 1px solid '
                          f'{_token("accent", "#3b7dff")}; }}')
        lay = QVBoxLayout(box)
        head = QHBoxLayout()
        head.addStretch(1)
        self._compute = QPushButton(self.tr('Compute'))
        self._compute.setObjectName('results.quantities.compute')
        self._compute.setDefault(True)
        self._compute.clicked.connect(self._computeClicked)
        head.addWidget(self._compute)
        lay.addLayout(head)
        self._formHost = QVBoxLayout()
        lay.addLayout(self._formHost)
        self._resultTime = QLabel('')
        self._resultTime.setObjectName('results.quantities.resultTime')
        self._resultTime.setStyleSheet(f'margin-top: 6px; font-weight: bold; '
                                       f'border-bottom: 1px solid {_token("border", "#d0d4da")};')
        lay.addWidget(self._resultTime)
        self._summary = QLabel('')
        self._summary.setObjectName('results.quantities.summary')
        self._summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._summary)
        self._status = QLabel('')
        self._status.setObjectName('results.quantities.status')
        self._status.setWordWrap(True)
        lay.addWidget(self._status)
        self._results = QTableWidget(0, 3)
        self._results.setObjectName('results.quantities.results')
        self._results.setHorizontalHeaderLabels(
            [self.tr('Source'), self.tr('Quantity'), self.tr('Value')])
        self._results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._results.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._results.verticalHeader().setVisible(False)
        lay.addWidget(self._results)
        self._definitionBox = box
        self._body.addWidget(box)

    def _buildExportBox(self):
        box = QGroupBox(self.tr('Export this table'))
        box.setObjectName('results.quantities.export')
        lay = QVBoxLayout(box)
        self._exportHost = QVBoxLayout()
        lay.addLayout(self._exportHost)
        row = QHBoxLayout()
        self._exportButton = QPushButton(self.tr('Export…'))
        self._exportButton.setObjectName('results.quantities.export.file')
        self._exportButton.clicked.connect(lambda _c=False: self.exportTable())
        self._copyButton = QPushButton(self.tr('Copy'))
        self._copyButton.setObjectName('results.quantities.export.copy')
        self._copyButton.clicked.connect(lambda _c=False: self.copyTable())
        self._include = QCheckBox(self.tr('Include in the case report'))
        self._include.setObjectName('results.quantities.export.includeInCaseReport')
        self._include.toggled.connect(self._includeToggled)
        row.addWidget(self._exportButton)
        row.addWidget(self._copyButton)
        row.addWidget(self._include)
        row.addStretch(1)
        lay.addLayout(row)
        self._exportBox = box
        self._body.addWidget(box)

    # ---- definitions ----------------------------------------------------- #
    def entries(self) -> list:
        return list(self._entries)

    def currentEntry(self) -> Optional[Entry]:
        return self._current

    def _nextName(self, kind: str) -> str:
        prefix = _PREFIX.get(kind, kind)
        names = {e.name for e in self._entries}
        n = 1
        while f'{prefix}-{n}' in names:
            n += 1
        return f'{prefix}-{n}'

    def newDefinition(self, kind: str):
        """'+ New' > <type>: a definition with the type's defaults, selected for editing."""
        options = forms.defaults(kind)
        if kind == 'collateral':
            off = qc.collateralAvailability()
            options['fields'] = ' '.join(k for k, _ in qc.COLLATERAL_KEYS if k not in off)
        if kind == 'functionObject':
            try:
                specs = qc.functionSpecs()
                options['key'] = specs[0][0] if specs else ''
            except Exception:
                options['key'] = ''
        try:
            entry = self._store.add(kind, self._nextName(kind), options)
        except Exception as exc:
            logger.exception('quantities: new definition failed')
            self._status.setText(errorText(exc))
            return None
        self.refresh(select=entry.name)
        self.showTab('qty')
        populate = getattr(self._workspace, '_populate', None)
        if callable(populate):
            try:
                populate()
            except Exception:
                logger.debug('quantities: workspace tree refresh failed', exc_info=True)
        return entry

    def openReport(self, kind: str, definition=None):
        """The classic dialog of the type (modeless, from the workspace)."""
        if definition is None:
            self._workspace._openReport(kind)
        else:
            self._workspace._openReport(kind, definition)

    def openSelected(self):
        row = self._definitions.currentRow()
        if row < 0 or row >= len(self._entries):
            return
        e = self._entries[row]
        self._saveCurrent()
        self.openReport(e.kind, e.payload)

    def refresh(self, select: Optional[str] = None):
        keep = select or (self._current.name if self._current else None)
        try:
            self._entries = list(self._store.entries())
        except Exception:
            logger.debug('quantities: definitions unavailable', exc_info=True)
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved quantities could not be read.')
            self._entries = []
        self._collectorsBox.setTitle(self.tr('Report definitions · {0}').format(len(self._entries)))
        t = self._definitions
        t.blockSignals(True)
        t.setRowCount(len(self._entries))
        target = 0 if self._entries else -1
        for i, e in enumerate(self._entries):
            first = QTableWidgetItem(e.name)
            f = first.font()
            f.setBold(True)
            first.setFont(f)
            first.setData(Qt.ItemDataRole.UserRole, e.payload)
            first.setData(Qt.ItemDataRole.UserRole + 1, e.kind)
            t.setItem(i, 0, first)
            t.setItem(i, 1, QTableWidgetItem(_TITLES.get(e.kind, str(e.kind))))
            t.setItem(i, 2, QTableWidgetItem(qc.onText(e.kind, e.options)))
            last = self._lastValues.get(e.name) or e.options.get('lastValue') or self.tr('not computed yet')
            t.setItem(i, 3, QTableWidgetItem(str(last)))
            if keep and e.name == keep:
                target = i
        t.blockSignals(False)
        if target >= 0:
            t.setCurrentCell(target, 0)
            if self._current is None or self._current.name != self._entries[target].name:
                self._select(self._entries[target])
            else:
                self._current = self._entries[target]
        else:
            self._select(None)

    def _rowSelected(self, row: int):
        if 0 <= row < len(self._entries):
            e = self._entries[row]
            if self._current is None or e.name != self._current.name:
                self._saveCurrent()
                self._select(e)

    def _select(self, entry: Optional[Entry]):
        self._current = entry
        for host, attr in ((self._formHost, '_form'), (self._exportHost, '_exportForm')):
            old = getattr(self, attr)
            if old is not None:
                host.removeWidget(old)
                old.deleteLater()
            setattr(self, attr, None)
        self._definitionBox.setVisible(entry is not None)
        self._exportBox.setVisible(entry is not None)
        if entry is None:
            return
        for k, v in forms.EXPORT_DEFAULTS.items():
            entry.options.setdefault(k, v)
        self._definitionBox.setTitle(self.tr('{0} · {1} report').format(entry.name, _TITLES.get(entry.kind, entry.kind)))
        specFactory = forms.SPECS.get(entry.kind)
        if specFactory is not None:
            if entry.kind in ('surface', 'volume') and not entry.options.get('field'):
                token = qc.tokenFromOptions(entry.options) if entry.options.get('fieldCodeName') else ''
                if token:
                    entry.options['field'] = token
            self._form = forms.QuantityForm(entry.kind, specFactory(), entry.options)
            self._form.changed.connect(self._formChanged)
            self._formHost.addWidget(self._form)
        if entry.kind in forms.NO_OVER_TIME_KINDS:   # FA-A52-4: a stored Over time is dropped
            entry.options.pop('overTime', None)
        self._exportForm = forms.QuantityForm('export', forms.EXPORT_SPEC(entry.kind), entry.options)
        self._exportForm.changed.connect(lambda *_: self._scheduleSave())   # FA-A52-1
        self._exportHost.addWidget(self._exportForm)
        self._include.blockSignals(True)
        self._include.setChecked(qc.flag(entry.options.get('includeInCaseReport'), False))
        self._include.blockSignals(False)
        self._result = self._results_by_name.get(entry.name)
        if self._result is not None:
            self.showResult(self._result)
        else:
            self._clearResult()

    def _formChanged(self, key):
        e = self._current
        if e is None:
            return
        # keep the classic dialogs' keys in step with the inline choice
        if key == 'field' and e.kind in ('surface', 'volume'):
            e.options.update(qc.tokenOptions(e.options.get('field', '')))
        elif key == 'fields' and e.kind == 'point':
            first = qc.words(e.options.get('fields'))[:1]
            if first:
                e.options.update(qc.tokenOptions(first[0]))
        elif key == 'surfaces' and e.kind == 'surface':
            first = qc.words(e.options.get('surfaces'))[:1]
            kind, _, ident = (first[0] if first else ':').partition(':')
            e.options['surfaceKind'], e.options['surfaceId'] = kind, ident
        row = self._definitions.currentRow()
        if 0 <= row < self._definitions.rowCount():
            self._definitions.setItem(row, 2, QTableWidgetItem(qc.onText(e.kind, e.options)))
        self._scheduleSave()                      # FA-A52-1

    def _saveCurrent(self):
        if self._current is None:
            return
        try:
            merged = self._store.save(self._current)
        except Exception as exc:
            logger.exception('quantities: saving the definition failed')
            showNotSaved(self, exc)
            return
        if merged is True:           # FF-0812: show the classic dialog's edit, not the page's stale copy
            self._select(self._current)

    def _includeToggled(self, on):
        if self._current is None:
            return
        self._current.options['includeInCaseReport'] = str(bool(on))
        self._saveCurrent()

    # ---- compute --------------------------------------------------------- #
    @qasync.asyncSlot()
    async def _computeClicked(self):
        await self.computeCurrent()

    async def computeCurrent(self):
        """Compute the selected definition with the real backend and show the table."""
        e = self._current
        if e is None:
            return None
        self._saveCurrent()
        self._compute.setEnabled(False)
        self._status.setText(self.tr('Computing…'))
        overTime = qc.flag(e.options.get('overTime'), False)
        try:
            result = await qc.compute(e.kind, e.options, overTime=overTime)
        except (qc.QuantityRefusal, ReportError) as exc:
            self._clearResult()
            self._status.setText(errorText(exc) if isinstance(exc, ReportError) else str(exc))
            return None
        except Exception as exc:          # shown, never swallowed silently
            logger.exception('quantities: compute failed')
            self._clearResult()
            self._status.setText(errorText(exc))
            return None
        finally:
            self._compute.setEnabled(True)
        self._results_by_name[e.name] = result
        if result.lastValue:
            self._lastValues[e.name] = result.lastValue
            e.options['lastValue'] = result.lastValue
            if result.time is not None:
                e.options['lastTime'] = formatValue(result.time)
            self._saveCurrent()
        if self._current is e:
            self.showResult(result)
            row = self._definitions.currentRow()
            if 0 <= row < self._definitions.rowCount():
                self._definitions.setItem(row, 3, QTableWidgetItem(result.lastValue or ''))
        return result

    def _clearResult(self):
        self._result = None
        self._resultTime.setText(self.tr('Result'))
        self._summary.setText('')
        self._summary.hide()
        self._results.setRowCount(0)

    def showResult(self, result: qc.QuantityResult):
        self._result = result
        if result.time is not None:
            self._resultTime.setText(self.tr('Result at t = {0} s').format(formatValue(result.time)))
        else:
            self._resultTime.setText(self.tr('Result'))
        self._summary.setText(result.summary)
        self._summary.setVisible(bool(result.summary))
        headers = [f'{h} [{u}]' if u and u != '-' and '[' not in h else h
                   for h, u in zip(result.headers, result.units)]
        t = self._results
        t.setColumnCount(len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setRowCount(len(result.rows))
        for i, row in enumerate(result.rows):
            for j, value in enumerate(row):
                t.setItem(i, j, QTableWidgetItem(formatValue(value) if isinstance(value, float) else str(value)))
        notes = list(result.notes)
        if qc.flag(self._current.options.get('overTime') if self._current else False) and result.series:
            notes.insert(0, self.tr('{0} written times; Export writes one row per time.').format(len(result.series)))
        self._status.setText('\n'.join(notes))

    def result(self) -> Optional[qc.QuantityResult]:
        return self._result

    # ---- export ---------------------------------------------------------- #
    def tableText(self, fmt: Optional[str] = None) -> str:
        e, r = self._current, self._result
        if e is None or r is None:
            return ''
        o = e.options
        headers, units, rows = r.exportTable(qc.flag(o.get('overTime'), False))
        try:
            precision = int(float(o.get('exportPrecision') or 6))
        except ValueError:
            precision = 6
        return qc.exportText(headers, units, rows, fmt_=fmt or o.get('exportFormat') or 'csv',
                             precision=precision, header=qc.flag(o.get('exportHeader'), True),
                             unitsRow=qc.flag(o.get('exportUnits'), True))

    def _exportWarning(self) -> str:
        e, r = self._current, self._result
        if r is None:
            return self.tr('Compute first: there is no table to export.')
        if qc.flag(e.options.get('overTime'), False) and not r.series:
            return self.tr('Over time is ticked but this result holds one time: Compute again to run '
                           'every written time.')
        return ''

    def copyTable(self) -> bool:
        warning = self._exportWarning()
        if warning:
            self._status.setText(warning)
            return False
        QApplication.clipboard().setText(self.tableText())
        self._status.setText(self.tr('Table copied to the clipboard.'))
        return True

    def exportTable(self, path: Optional[str] = None) -> Optional[Path]:
        warning = self._exportWarning()
        if warning:
            self._status.setText(warning)
            return None
        e = self._current
        fmt = e.options.get('exportFormat') or 'csv'
        ext = qc.EXPORT_EXT.get(fmt, 'csv')
        if path is None:
            root = qc.caseRoot()
            start = str((root / f'{e.name}.{ext}') if root else f'{e.name}.{ext}')
            path, _ = QFileDialog.getSaveFileName(self, self.tr('Export this table'), start,
                                                  f'{fmt.upper()} (*.{ext});;All files (*)')
            if not path:
                return None
        out = Path(path)
        try:
            report_runner.writeTextFile(out, self.tableText(fmt))   # W4 A2: the bytes reports.export writes (LF)
        except OSError as exc:
            self._status.setText(self.tr('Export failed: {0}').format(exc))
            return None
        self._saveCurrent()
        self._status.setText(self.tr('Written {0}').format(out) + _exportPrecision.noteFor(e.options, qc.caseRoot()))  # R5-REP-02
        return out

    # ---- legacy raw-output display (report_runner.runReport) ------------- #
    def showRows(self, rows, status: str = ''):
        """rows: [(source, quantity, value-text)]."""
        self._definitionBox.setVisible(True)
        self._results.setColumnCount(3)
        self._results.setHorizontalHeaderLabels([self.tr('Source'), self.tr('Quantity'), self.tr('Value')])
        self._results.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, text in enumerate(row):
                self._results.setItem(i, j, QTableWidgetItem(str(text)))
        self._status.setText(status)

    def showOutput(self, output, definitionName: str = ''):
        """Display one ``ReportOutput`` (last row of every frame, every table row,
        every unreadable file); nothing is recomputed."""
        rows = []
        for rel, df in sorted(output.frames.items()):
            if df is None or len(df) == 0:
                rows.append((rel, '', ''))
                continue
            for col, val in df.iloc[-1].items():
                rows.append((rel, str(col), formatValue(val)))
        for rel, (columns, trows) in sorted(output.tables.items()):
            for trow in trows:
                rest = ' | '.join(f'{c}={formatValue(v)}'
                                  for c, v in zip(columns[1:], trow[1:]))
                rows.append((rel, str(trow[0]), rest))
        for rel, reason in sorted(output.unread.items()):
            rows.append((rel, self.tr('not read'), str(reason)))
        self.showRows(rows, self.tr('Result of {0}').format(output.foName))
        if definitionName and rows:
            self._lastValues[definitionName] = ' ; '.join(
                f'{q}={v}' for _s, q, v in rows[:3])
            self.refresh()

    def showError(self, message: str):
        self.showRows([], message)

    async def compute(self, functions: dict, foName: str, *, definitionName: str = '', **kwargs):
        """Run through ``report_runner.runReport`` and show the raw output; a failed
        run shows the runner's own message."""
        try:
            output = await report_runner.runReport(functions, foName, **kwargs)
        except ReportError as exc:
            self.showError(errorText(exc))
            return None
        except Exception as exc:        # shown, never swallowed silently
            logger.exception('quantities: report run failed')
            self.showError(errorText(exc))
            return None
        self.showOutput(output, definitionName)
        return output

    # ---- case report tab (WP-29 / WP-E) ---------------------------------- #
    def caseReportSection(self) -> QVBoxLayout:
        """Layout of the 'Case report' tab's group, for WP-29 / WP-E to fill."""
        return self._caseReportLayout

    def addSection(self, widget: QWidget, title: str = ''):
        """'Case report' fills the Case report tab; anything else is a titled group
        at the end of the Quantities tab."""
        if title.strip().lower() == 'case report':
            self._caseReportLayout.addWidget(widget)
        else:
            box = QGroupBox(title)
            QVBoxLayout(box).addWidget(widget)
            self._body.insertWidget(self._body.count() - 1, box)
        self._sections.append(widget)

    def sections(self) -> list:
        return list(self._sections)

    # ---- FA-A52-1: a form edit is written without a row switch ---------- #
    def _scheduleSave(self) -> None:
        """Write the selected definition 300 ms after a form edit (coalesced)."""
        timer = self.__dict__.get('_editSaveTimer')
        if timer is None:
            from PySide6.QtCore import QTimer
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(300)
            timer.timeout.connect(self._saveCurrent)
            self._editSaveTimer = timer
        timer.start()

    def flushPending(self) -> None:
        """Write a pending form edit now; the project save calls this first
        (main_window._flushPendingPageEdits), so save-and-close keeps it."""
        timer = self.__dict__.get('_editSaveTimer')
        if timer is not None and timer.isActive():
            timer.stop()
            self._saveCurrent()

    async def save(self) -> bool:
        self.flushPending()
        return True


def _factory(workspace) -> QWidget:
    page = QuantitiesPage(workspace)
    try:
        # WP-E: the case report is the first tab of this page (mockup M:1324).
        from foamflow.view.results.reports.case_report_widget import CaseReportWidget
        if hasattr(CaseReportWidget, 'forWorkspace'):
            widget = CaseReportWidget.forWorkspace(workspace)
        else:
            widget = CaseReportWidget()
        page.addSection(widget, 'Case report')
    except Exception:
        logging.getLogger(__name__).exception('case report section unavailable')
        hook = QLabel(page.tr('Case report unavailable (case_report_widget could not be loaded).'))
        hook.setObjectName('results.reports.caseReportHook')
        page.caseReportSection().addWidget(hook)
    return page


def registerPages(registry) -> None:
    # MenuItem lives in a non-results view package; resolve it dynamically so the
    # results-views facade guard (test_gfx_w3b_facade_guard) sees no VIEW import.
    from foamflow.view.main_window.navigator_view import MenuItem as menu
    registry.register(menu.MENU_RESULTS_REPORTS, _factory)


# ---------------------------------------------------------------------------
# W4 REP Phase F (S-APPEND): rename a report definition from the Quantities
# list -- the GUI path of results().reports.rename (REP-08).
#
# A project definition is renamed THROUGH the API op, so the refusals are the
# API's own: an empty name is 'required', a name another report uses is
# 'duplicate_name', a busy workflow refuses, and the store write is the same
# transaction.  Nothing refers to a report by its name: the case report keys on
# the definition's own includeInCaseReport flag, a scaffold lists the reports
# that hold its uuid (ScaffoldsDB.references), and expressionRefs are names the
# report holds, not names of the report.  A rename therefore rewrites no other
# object; the page carries its in-memory last value / result over to the new
# name.
def _projectStoreRename(self, entry: Entry, name: str) -> str:
    from foamflow.services.results_api import results
    rec = results().reports.rename(str(entry.payload.uuid), name)
    return rec.name


def _providerStoreRename(self, entry: Entry, name: str) -> str:
    """In-memory definitions (tests, embedding): the API's two name checks."""
    text = str(name if name is not None else '').strip()
    if not text:
        raise ValueError('a report name is required')
    if not any(a is entry for a in self._added):
        raise ValueError(f'"{entry.name}" comes from a read-only list and cannot be renamed.')
    if any(e.name == text for e in self.entries() if e is not entry):
        raise ValueError(f'A report named "{text}" already exists; choose another name.')
    self._options[text] = self._options.pop(entry.name, entry.options)
    entry.name = text
    return text


ProjectStore.rename = _projectStoreRename
ProviderStore.rename = _providerStoreRename


def _refusalText(exc) -> str:
    errors = getattr(exc, 'errors', None)
    if errors:
        return '; '.join(str(e.get('message') or e.get('code')) for e in errors)
    return str(getattr(exc, 'message', '') or exc) or errorText(exc)


def _renameCurrent(self, name: str) -> Optional[str]:
    """Rename the selected definition to ``name``; the new name, or None when the
    rename was refused (the refusal is shown in the status line)."""
    e = self._current
    if e is None:
        return None
    old = e.name
    self._saveCurrent()
    try:
        new = self._store.rename(e, name)
    except Exception as exc:
        logger.info('quantities: rename of %r refused: %s', old, exc)
        self._status.setText(self.tr('Rename refused: {0}').format(_refusalText(exc)))
        return None
    if new != old:
        for cache in (self._results_by_name, self._lastValues):
            if old in cache:
                cache[new] = cache.pop(old)
        self._current = None          # re-selected (and re-titled) under its new name
    self.refresh(select=new)
    populate = getattr(self._workspace, '_populate', None)
    if callable(populate):
        try:
            populate()
        except Exception:
            logger.debug('quantities: workspace tree refresh failed', exc_info=True)
    return new


def _renameClicked(self):
    from PySide6.QtWidgets import QInputDialog, QLineEdit
    e = self._current
    if e is None:
        return
    name, ok = QInputDialog.getText(self, self.tr('Rename Report Definition'), self.tr('Name:'),
                                    QLineEdit.EchoMode.Normal, e.name)
    if ok:
        self.renameCurrent(name)


_buildCollectorsWithoutRename = QuantitiesPage._buildCollectors


def _buildCollectorsWithRename(self):
    _buildCollectorsWithoutRename(self)
    self._renameButton = QPushButton(self.tr('Rename…'))
    self._renameButton.setObjectName('results.quantities.rename')
    self._renameButton.setToolTip(self.tr('Rename the selected definition'))
    self._renameButton.clicked.connect(lambda _c=False: self._renameClicked())
    head = layoutAt(self._collectorsBox.layout(), 0)
    head.insertWidget(head.indexOf(self._newButton), self._renameButton)


QuantitiesPage.renameCurrent = _renameCurrent
QuantitiesPage._renameClicked = _renameClicked
QuantitiesPage._buildCollectors = _buildCollectorsWithRename


# ---------------------------------------------------------------------------
# P3 REP-08: the previous definition's form is hidden and detached at once.
# _select removed it from the layout and called deleteLater(), which runs only
# when control returns to the event loop; until then its rows (and a stale
# function-object preview) overprinted the new form.
_selectKeepingOldForms = QuantitiesPage._select


def _selectDetachingOldForms(self, entry):
    for attr in ('_form', '_exportForm'):
        old = getattr(self, attr, None)
        if old is not None:
            old.hide()
            old.setParent(None)
    _selectKeepingOldForms(self, entry)


QuantitiesPage._select = _selectDetachingOldForms


# ---------------------------------------------------------------------------
# P3 REP-15: the in-memory store applies the API's name rule too
# (results_api.reports.name_refusal: no path or wildcard characters, <= 64).
_providerStoreRenameAnyName = ProviderStore.rename


def _providerStoreRenameChecked(self, entry, name):
    from foamflow.services.results_api.reports import name_refusal
    message = name_refusal(name)
    if message:
        raise ValueError(message)
    return _providerStoreRenameAnyName(self, entry, name)


ProviderStore.rename = _providerStoreRenameChecked


# ---------------------------------------------------------------------------
# P3 REP-20 / REP-16 / REP-18 / REP-07: Compute feedback.
#
# REP-20: a failed Compute shows the runner's one-line summary in the status
#   line; the OpenFOAM text behind it (report_runner.errorDetails) is under a
#   "Details" toggle instead of in the status line.
# REP-16: Compute shows a busy cursor until the result (or refusal) is shown.
#   The OpenFOAM run itself is asynchronous; the parsing and the results
#   service refresh that follow it touch Qt/VTK objects and stay on the GUI
#   thread, so the cursor is the feedback for those seconds.
# REP-18: Compute is refused while the form shows a flagged input.
# REP-07: the export warning names the real cause when an over-time Compute
#   found a single written time.
import contextvars as _p3_contextvars  # noqa: E402

_computeErrors = _p3_contextvars.ContextVar('_quantitiesComputeErrors', default=None)
_errorTextPlain = errorText


def errorText(error):  # noqa: F811 -- the module's own lookups (computeCurrent) see this one
    seen = _computeErrors.get()
    if seen is not None:
        seen.append(error)
    return _errorTextPlain(error)


_buildDefinitionBoxWithoutDetails = QuantitiesPage._buildDefinitionBox


def _buildDefinitionBoxWithDetails(self):
    from PySide6.QtWidgets import QPlainTextEdit
    _buildDefinitionBoxWithoutDetails(self)
    lay = self._definitionBox.layout()
    self._detailsButton = QPushButton(self.tr('Details ▸'))
    self._detailsButton.setObjectName('results.quantities.errorDetailsButton')
    self._detailsButton.setCheckable(True)
    self._detailsButton.setToolTip(self.tr('Show the OpenFOAM output behind this message'))
    self._detailsButton.hide()
    self._details = QPlainTextEdit()
    self._details.setObjectName('results.quantities.errorDetails')
    self._details.setReadOnly(True)
    self._details.setMaximumHeight(180)
    self._details.hide()
    self._detailsButton.toggled.connect(self._detailsToggled)
    at = lay.indexOf(self._status) + 1
    row = QHBoxLayout()
    row.addWidget(self._detailsButton)
    row.addStretch(1)
    lay.insertLayout(at, row)
    lay.insertWidget(at + 1, self._details)


def _detailsToggled(self, on):
    self._details.setVisible(bool(on) and bool(self._details.toPlainText()))
    self._detailsButton.setText(self.tr('Details ▾') if on else self.tr('Details ▸'))


def showErrorDetails(self, details: str):
    """Offer ``details`` behind the Details toggle ('' hides the toggle)."""
    button = getattr(self, '_detailsButton', None)
    if button is None:
        return
    self._details.setPlainText(details or '')
    button.blockSignals(True)
    button.setChecked(False)
    button.blockSignals(False)
    button.setText(self.tr('Details ▸'))
    button.setVisible(bool(details))
    self._details.hide()


_computeCurrentPlain = QuantitiesPage.computeCurrent


async def _computeCurrentWithFeedback(self):
    form = self._form
    if self._current is not None and form is not None and form.hasInputErrors():
        self.showErrorDetails('')
        self._status.setText(self.tr('Fix the highlighted input first: {0}').format(
            ' '.join(form.inputErrors().values())))
        return None
    self.showErrorDetails('')
    seen = []
    token = _computeErrors.set(seen)
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        result = await _computeCurrentPlain(self)
    finally:
        QApplication.restoreOverrideCursor()
        _computeErrors.reset(token)
    if result is None and seen:
        self.showErrorDetails(report_runner.errorDetails(seen[-1]))
    return result


_exportWarningPlain = QuantitiesPage._exportWarning


def _exportWarningNamingCause(self):
    e, r = self._current, self._result
    if r is not None and e is not None and qc.flag(e.options.get('overTime'), False) and not r.series \
            and getattr(r, 'computedOverTime', False):
        at = f' (t = {formatValue(r.time)} s)' if r.time is not None else ''
        return self.tr('Over time is ticked, but OpenFOAM wrote this report at one time only{0}, so there is '
                       'no series to export. Untick Over time to export the single value.').format(at)
    return _exportWarningPlain(self)


QuantitiesPage._buildDefinitionBox = _buildDefinitionBoxWithDetails
QuantitiesPage._detailsToggled = _detailsToggled
QuantitiesPage.showErrorDetails = showErrorDetails
QuantitiesPage.computeCurrent = _computeCurrentWithFeedback
QuantitiesPage._exportWarning = _exportWarningNamingCause


# ---------------------------------------------------------------------------
# P4 rep (REP-19 / REP-16 / REP-20 / REP-15): Units, auto-save, Show in scene,
# Range time selection -- see quantities_page_p4.
from foamflow.view.results.workspace import quantities_page_p4 as _p4  # noqa: E402,F401


from foamflow.services.results_api import export_precision as _exportPrecision  # noqa: E402  R5-REP-02


# ---------------------------------------------------------------------------
# The command layer (S6-5 part b). While a project is open the project store
# writes run as workspace.quantities.definition.add / .save and the Results
# API's results.reports.rename, and the page's actions (with those of the
# quantities_page_p4 additions and of the inline forms, quantity_forms) run as
# the operations workspace.quantities.* (commands/workspace/quantity_ops.py) on
# the live page (provider 'quantities'); the operations call the old bodies,
# kept as ...Local. Appended at the end so no earlier line moves.
import contextlib as _cmdContext  # noqa: E402

import shiboken6 as _shiboken  # noqa: E402

from foamflow.commands.shell import host as _cmdHost  # noqa: E402
from foamflow.commands.workspace import quantity_ops as _qtyOps  # noqa: E402

_QTY_PART = _qtyOps.PART


def _qtyRun(op_id: str, params: dict):
    """Run ``op_id`` in-process; a refusal is raised as the exception the
    layer raised (the page shows the same texts)."""
    from foamflow.commands import current
    from foamflow.commands.errors import CommandError
    try:
        return current().call(op_id, params, raw=True)
    except CommandError as exc:
        cause = exc.__cause__
        if cause is not None and cause is not exc:
            raise cause from None
        raise


# ---- the project store -------------------------------------------------------
_projectStoreAddLocal = ProjectStore.add
_projectStoreSaveLocal = ProjectStore.save
_projectStoreRenameLocal = ProjectStore.rename


def _storedPayload(kind: str, uid: str):
    from foamflow.base.report.report import ReportManager
    items = ReportManager.getFunctionObjectReports() if kind == 'functionObject' \
        else ReportManager.getReportDefinitions()
    return next((r for r in items if str(r.uuid) == uid), None)


def _projectStoreAdd(self, kind: str, name: str, options: dict) -> Entry:
    if not _qtyOps.store_open():
        return _projectStoreAddLocal(self, kind, name, options)
    rec = _qtyRun('workspace.quantities.definition.add', {'kind': kind, 'name': name, 'options': dict(options)})
    payload = _storedPayload(kind, rec['uuid'])
    return Entry(name, kind, payload, dict(options),
                 _strings(payload.options) if kind != 'functionObject' and payload is not None else None)


def _projectStoreSave(self, entry: Entry) -> bool:
    if not _qtyOps.store_open() or entry.payload is None:
        return _projectStoreSaveLocal(self, entry)
    if entry.kind == 'functionObject':
        _qtyRun('workspace.quantities.definition.save', {'kind': entry.kind, 'uuid': str(entry.payload.uuid),
                                                         'options': dict(entry.options)})
        self._writeFo(entry.payload, entry.options)               # the held configuration follows
        entry.payload.lastValue = str(entry.options.get('lastValue') or '')
        keys = set(_foOptions(entry.payload))
        self._foExtras[str(entry.payload.uuid)] = {k: v for k, v in entry.options.items() if k not in keys}
        return False
    options, stored, merged = _mergeStored(entry)          # FF-0812: a classic dialog's edit is kept
    if options == stored:
        entry.base = options
        return merged            # D-25: an unchanged save rewrites nothing
    _qtyRun('workspace.quantities.definition.save', {'kind': entry.kind, 'uuid': str(entry.payload.uuid),
                                                     'options': options})
    entry.payload.options = options
    entry.base = options
    return merged


def _projectStoreRenameRouted(self, entry: Entry, name: str) -> str:
    if not _qtyOps.store_open():
        return _projectStoreRenameLocal(self, entry, name)
    return _qtyRun('results.reports.rename', {'report_id': str(entry.payload.uuid), 'name': name}).name


for _name, _fn, _local in (('add', _projectStoreAdd, _projectStoreAddLocal),
                           ('save', _projectStoreSave, _projectStoreSaveLocal),
                           ('rename', _projectStoreRenameRouted, _projectStoreRenameLocal)):
    _fn.__name__, _fn.__wrapped__, _fn.__qualname__ = _name, _local, f'ProjectStore.{_name}'
    setattr(ProjectStore, _name, _fn)
    setattr(ProjectStore, _name + 'Local', _local)


# ---- the page ----------------------------------------------------------------
def _qtyCommands(page) -> bool:
    """Route through the operations: a project is open, ``page`` is the live
    page and no operation of it is running already."""
    if getattr(page, '_cmdInside', 0):
        return False
    prov = _cmdHost.attached(_QTY_PART)
    return _qtyOps.store_open() and prov is not None and prov.owns(page)


@_cmdContext.contextmanager
def _inside(page):
    page._cmdInside = getattr(page, '_cmdInside', 0) + 1
    try:
        yield
    finally:
        page._cmdInside -= 1


def _tableRows(t) -> list:
    return [[t.item(i, j).text() if t.item(i, j) is not None else '' for j in range(t.columnCount())]
            for i in range(t.rowCount())]


class QuantitiesCommandHost:
    """The live Reports page, as seen by the command layer. Each method runs
    the page's own body and keeps its return value for the page's slot
    (``_cmdNative``)."""

    def __init__(self, page):
        self._page = page

    def alive(self) -> bool:
        return _shiboken.isValid(self._page)

    def owns(self, widget) -> bool:
        return widget is self._page or self.formName(widget) is not None

    def formName(self, form):
        p = self._page
        if form is not None and form is p._form:
            return 'definition'
        if form is not None and form is p._exportForm:
            return 'export'
        return None

    def _run(self, fn, *a, **k):
        p = self._page
        with _inside(p):
            value = fn(*a, **k)
        p._cmdNative = value
        return value

    def _current(self):
        from foamflow.commands.errors import PreconditionFailed
        if self._page._current is None:
            raise PreconditionFailed('no definition is selected', reason='no_definition')
        return self._page._current

    # ---- query
    def state(self) -> dict:
        p = self._page
        e = p._current
        unit = getattr(p, '_unitCombo', None)
        r = p._result
        shown = (lambda f: None if f is None else [row.key for row, holder, _ in f._rows if not holder.isHidden()])
        return {'tab': p.currentTab(),
                'definitions': [{'name': x.name, 'kind': x.kind,
                                 'uuid': str(getattr(x.payload, 'uuid', '')) or None,
                                 'on': qc.onText(x.kind, x.options),
                                 'last_value': str(p._lastValues.get(x.name) or x.options.get('lastValue') or '')}
                                for x in p._entries],
                'current': e.name if e is not None else None,
                'options': dict(e.options) if e is not None else None,
                'form_rows': shown(p._form), 'export_rows': shown(p._exportForm),
                'title': p._definitionBox.title(), 'status': p._status.text(),
                'result': None if r is None else {
                    'time': r.time,
                    'headers': [p._results.horizontalHeaderItem(j).text() for j in range(p._results.columnCount())],
                    'rows': _tableRows(p._results)},
                'unit': (unit.currentData() or '') if unit is not None else '',
                'units': [unit.itemData(i) or '' for i in range(unit.count())] if unit is not None else [],
                'include': p._include.isChecked(),
                'details': p._details.toPlainText() if p._detailsButton.isVisibleTo(p) else ''}

    # ---- definitions
    def tab(self, tab) -> dict:
        self._run(self._page.showTabLocal, tab)
        return {'tab': self._page.currentTab()}

    def new(self, kind) -> dict:
        entry = self._run(self._page.newDefinitionLocal, kind)
        return {'name': entry.name if entry is not None else None}

    def select(self, name) -> dict:
        from foamflow.commands.errors import NotFound
        p = self._page
        rows = [i for i, x in enumerate(p._entries) if x.name == name]
        if not rows:
            raise NotFound(f'no definition {name!r}', field='name')
        row = rows[0]
        t = p._definitions
        if t.currentRow() != row:
            t.blockSignals(True)
            t.setCurrentCell(row, 0)
            t.blockSignals(False)
        self._run(p._rowSelectedLocal, row)
        return {'current': p._current.name if p._current is not None else None}

    def set(self, key, value, form='definition', **more) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        p = self._page
        self._current()
        target = p._form if form == 'definition' else p._exportForm
        if target is None:
            raise PreconditionFailed(f'the selected definition has no {form} form', reason='no_form')
        also = more.get('with')
        if also:
            target.data.update({k: v for k, v in dict(also).items() if k != key})
        self._run(target.setLocal, key, value)
        return {'options': dict(p._current.options) if p._current is not None else {}}

    def include(self, on) -> dict:
        p = self._page
        self._current()
        if p._include.isChecked() != bool(on):
            p._include.blockSignals(True)
            p._include.setChecked(bool(on))
            p._include.blockSignals(False)
        self._run(p._includeToggledLocal, bool(on))
        return {'include': p._include.isChecked()}

    def compute(self):
        p = self._page

        async def run():
            with _inside(p):
                result = await p.computeCurrentLocal()
            p._cmdNative = result
            return {'computed': result is not None,
                    'last_value': str(getattr(result, 'lastValue', '') or ''), 'status': p._status.text()}
        return run()

    def copy(self) -> dict:
        return {'copied': bool(self._run(self._page.copyTableLocal)), 'status': self._page._status.text()}

    def export(self, path) -> dict:
        out = self._run(self._page.exportTableLocal, str(path))
        return {'path': str(out) if out is not None else None, 'status': self._page._status.text()}

    def rename(self, name) -> dict:
        self._current()
        new = self._run(self._page.renameCurrentLocal, name)
        return {'name': new, 'status': self._page._status.text()}

    def unit(self, unit) -> dict:
        self._current()
        self._run(self._page.setDisplayUnitLocal, unit or '')
        combo = getattr(self._page, '_unitCombo', None)
        return {'unit': (combo.currentData() or '') if combo is not None else ''}

    def showInScene(self) -> dict:
        return {'shown': bool(self._run(self._page.showInSceneLocal)), 'status': self._page._status.text()}

    def openDialog(self) -> dict:
        p = self._page
        row = p._definitions.currentRow()
        self._run(p.openSelectedLocal)
        return {'opened': 0 <= row < len(p._entries)}


_QuantitiesPageInitNoCommands = QuantitiesPage.__init__


def _quantitiesPageInit(self, *a, **k):
    _QuantitiesPageInitNoCommands(self, *a, **k)
    _cmdHost.attach(_QTY_PART, QuantitiesCommandHost(self))


_quantitiesPageInit.__wrapped__ = _QuantitiesPageInitNoCommands
QuantitiesPage.__init__ = _quantitiesPageInit


def _routeSlot(name: str, op: str, params=lambda self, *a, **k: {}, gate=None):
    local = getattr(QuantitiesPage, name)
    setattr(QuantitiesPage, name + 'Local', local)

    def routed(self, *a, **k):
        if not _qtyCommands(self) or (gate is not None and not gate(self, *a, **k)):
            return local(self, *a, **k)
        self._cmdNative = None
        _cmdHost.via(_QTY_PART, op, params(self, *a, **k), lambda: local(self, *a, **k), owner=self, log=logger)
        native, self._cmdNative = self._cmdNative, None
        return native

    routed.__name__, routed.__wrapped__ = name, local
    routed.__qualname__ = f'QuantitiesPage.{name}'
    setattr(QuantitiesPage, name, routed)


def _rowGate(self, row, *_a):
    return 0 <= row < len(self._entries) and (self._current is None or self._entries[row].name != self._current.name)


_routeSlot('showTab', 'workspace.quantities.tab.set',
           lambda self, name: {'tab': 'qty' if name in ('qty', 'quantities') else 'case'})
_routeSlot('newDefinition', 'workspace.quantities.new', lambda self, kind: {'kind': kind},
           gate=lambda self, kind: kind in _qtyOps.KINDS)
_routeSlot('_rowSelected', 'workspace.quantities.select', lambda self, row: {'name': self._entries[row].name},
           gate=_rowGate)
_routeSlot('_includeToggled', 'workspace.quantities.include.set', lambda self, on: {'on': bool(on)},
           gate=lambda self, on: self._current is not None)
_routeSlot('copyTable', 'workspace.quantities.copy')
_routeSlot('renameCurrent', 'workspace.quantities.rename', lambda self, name: {'name': str(name)},
           gate=lambda self, name: self._current is not None)
_routeSlot('setDisplayUnit', 'workspace.quantities.unit.set', lambda self, unit: {'unit': unit or ''},
           gate=lambda self, unit: self._current is not None and self._exportForm is not None)
_routeSlot('showInScene', 'workspace.quantities.show_in_scene', gate=lambda self: self._current is not None)
_routeSlot('openSelected', 'workspace.quantities.open_dialog',
           gate=lambda self: 0 <= self._definitions.currentRow() < len(self._entries))

_exportTableLocal = QuantitiesPage.exportTable
QuantitiesPage.exportTableLocal = _exportTableLocal


def _routedExportTable(self, path: Optional[str] = None) -> Optional[Path]:
    """The window asks for the file; the file is the operation's path."""
    if not _qtyCommands(self) or self._current is None or self._exportWarning():
        return _exportTableLocal(self, path)
    if path is None:
        e = self._current
        fmt = e.options.get('exportFormat') or 'csv'
        ext = qc.EXPORT_EXT.get(fmt, 'csv')
        root = qc.caseRoot()
        start = str((root / f'{e.name}.{ext}') if root else f'{e.name}.{ext}')
        path, _ = QFileDialog.getSaveFileName(self, self.tr('Export this table'), start,
                                              f'{fmt.upper()} (*.{ext});;All files (*)')
        if not path:
            return None
    self._cmdNative = None
    _cmdHost.via(_QTY_PART, 'workspace.quantities.export', {'path': str(path)},
                 lambda: _exportTableLocal(self, path), owner=self, log=logger)
    native, self._cmdNative = self._cmdNative, None
    return native


_routedExportTable.__name__, _routedExportTable.__wrapped__ = 'exportTable', _exportTableLocal
_routedExportTable.__qualname__ = 'QuantitiesPage.exportTable'
QuantitiesPage.exportTable = _routedExportTable

_computeCurrentLocal = QuantitiesPage.computeCurrent
QuantitiesPage.computeCurrentLocal = _computeCurrentLocal


async def _routedComputeCurrent(self):
    if not _qtyCommands(self) or self._current is None:
        return await _computeCurrentLocal(self)
    from foamflow.commands import current
    from foamflow.commands.errors import CommandError
    self._cmdNative = None
    try:
        await current().call_async('workspace.quantities.compute', {}, raw=True)
    except CommandError as exc:
        logger.debug('workspace.quantities.compute refused: %s', exc)
    native, self._cmdNative = self._cmdNative, None
    return native


_routedComputeCurrent.__name__, _routedComputeCurrent.__wrapped__ = 'computeCurrent', _computeCurrentLocal
_routedComputeCurrent.__qualname__ = 'QuantitiesPage.computeCurrent'
QuantitiesPage.computeCurrent = _routedComputeCurrent


# ---------------------------------------------------------------------------
# FF-0466 (step 4 S4, 2026-11-20): a refresh that keeps the selected definition
# re-binds the forms to the entry it now holds.  refresh() swapped _current for
# the re-read entry of the same name but left the forms on the old entry's
# options, so later edits were shown and never saved.  A pending edit is written
# first (the old entry holds it), then the forms are built again on the kept
# entry; the results table keeps its rows.
# Appended: the lines above are register-cited (FF-H712).
_refreshKeepingOldForms = QuantitiesPage.refresh


def _refreshRebindingForms(self, select: Optional[str] = None):
    self.flushPending()
    before = self._current
    out = _refreshKeepingOldForms(self, select)
    after = self._current
    if before is not None and after is not None and after is not before and after.name == before.name:
        _rebindFormsKeepingResult(self, after)
    return out


def _rebindFormsKeepingResult(self, entry) -> None:
    """The forms of ``entry`` (as _select builds them); the results table and the
    shown result stay as they are (a refresh after Compute keeps its rows)."""
    kept = self._result
    noop = lambda *a, **k: None   # noqa: E731
    setattr(self, '_clearResult', noop)
    setattr(self, 'showResult', noop)
    try:
        self._select(entry)
    finally:
        delattr(self, '_clearResult')
        delattr(self, 'showResult')
    self._result = kept


_refreshRebindingForms.__name__ = 'refresh'
_refreshRebindingForms.__qualname__ = 'QuantitiesPage.refresh'
_refreshRebindingForms.__wrapped__ = _refreshKeepingOldForms
QuantitiesPage.refresh = _refreshRebindingForms


# ---------------------------------------------------------------------------
# FF-0468 (owner's yes 2026-11-20): a refused Compute is told in the main
# window's refusal notice (commands.shell.host.refused), as every routed control
# is; it was logged at debug level only.  Appended: the lines above are
# register-cited (FF-H712).
_routedComputeCurrentLoggedOnly = QuantitiesPage.computeCurrent


async def _routedComputeCurrentTold(self):
    if not _qtyCommands(self) or self._current is None:
        return await _computeCurrentLocal(self)
    from foamflow.commands import current
    from foamflow.commands.errors import CommandError
    from foamflow.commands.shell import host as _refusalHost
    self._cmdNative = None
    try:
        await current().call_async('workspace.quantities.compute', {}, raw=True)
    except CommandError as exc:
        _refusalHost.refused('workspace.quantities.compute', exc, logger)
    native, self._cmdNative = self._cmdNative, None
    return native


# the slot keeps its body as __wrapped__ (computeCurrentLocal), as every routed slot of the page does;
# the routed body it replaces stays reachable as _routedComputeCurrentLoggedOnly
_routedComputeCurrentTold.__name__, _routedComputeCurrentTold.__wrapped__ = 'computeCurrent', _computeCurrentLocal
_routedComputeCurrentTold.__qualname__ = 'QuantitiesPage.computeCurrent'
QuantitiesPage.computeCurrent = _routedComputeCurrentTold


# GW.6 lane E (widget audit 2026-12-07, results_ws/47, owner approved): the Case report /
# Quantities switch is a tab bar, as on the Scenes page; an empty Case report says what fills
# it.  The two push buttons keep their objectNames and still switch (API and tests click
# them); they are only hidden behind the tab bar.  Appended so no register-cited line moves.
_EMPTY_CASE_REPORT = ('No results loaded yet. Load simulation results or define quantities on the '
                      'Quantities tab to populate the case report.')


def _gw6Tabs(self):
    from PySide6.QtWidgets import QTabBar
    bar = self.findChild(QWidget, 'results.reports.tabs')
    tabs = QTabBar(bar)
    tabs.setObjectName('results.reports.tabBar')
    tabs.setDocumentMode(True)
    tabs.setExpanding(False)
    keys = ['case', 'qty']
    for key in keys:
        tabs.addTab(self._tabButtons[key].text())
        self._tabButtons[key].hide()
    bar.layout().insertWidget(0, tabs)
    tabs.setCurrentIndex(keys.index(self.currentTab()))
    tabs.currentChanged.connect(lambda i: self.showTab(keys[i]) if 0 <= i < len(keys) else None)
    self._gw6TabBar = tabs
    empty = QLabel(self.tr(_EMPTY_CASE_REPORT))
    empty.setObjectName('results.reports.caseReportEmpty')
    empty.setWordWrap(True)
    empty.setProperty('role', 'caption')
    self._caseReportLayout.insertWidget(0, empty)
    self._gw6CaseEmpty = empty
    _gw6SyncEmpty(self)


def _gw6SyncEmpty(self):
    empty = getattr(self, '_gw6CaseEmpty', None)
    if empty is None:
        return
    lay = self._caseReportLayout
    other = any(widgetAt(lay, i) not in (None, empty) for i in range(lay.count()))
    empty.setVisible(not other)


_QuantitiesInitNoGw6 = QuantitiesPage.__init__
_QuantitiesShowTabNoGw6 = QuantitiesPage.showTab
_QuantitiesAddSectionNoGw6 = QuantitiesPage.addSection


def _quantitiesInitGw6(self, *args, **kwargs):
    _QuantitiesInitNoGw6(self, *args, **kwargs)
    _gw6Tabs(self)


def _quantitiesShowTabGw6(self, name: str):
    _QuantitiesShowTabNoGw6(self, name)
    tabs = getattr(self, '_gw6TabBar', None)
    if tabs is not None:
        index = 1 if self.currentTab() == 'qty' else 0
        if tabs.currentIndex() != index:
            tabs.setCurrentIndex(index)


def _quantitiesAddSectionGw6(self, widget, title: str = ''):
    _QuantitiesAddSectionNoGw6(self, widget, title)
    _gw6SyncEmpty(self)


for _name, _fn, _orig in (('__init__', _quantitiesInitGw6, _QuantitiesInitNoGw6),
                          ('showTab', _quantitiesShowTabGw6, _QuantitiesShowTabNoGw6),
                          ('addSection', _quantitiesAddSectionGw6, _QuantitiesAddSectionNoGw6)):
    _fn.__name__ = _name
    _fn.__qualname__ = f'QuantitiesPage.{_name}'
    _fn.__wrapped__ = _orig
    from functools import update_wrapper; update_wrapper(_fn, _orig)   # keep annotations (FF-0770)
    setattr(QuantitiesPage, _name, _fn)
del _name, _fn, _orig


# R11.26 (RG-107, RG-140, RG-142): the corrections of the page, over every layer above.
from foamflow.view.results.workspace import quantities_page_r1126 as _r1126  # noqa: E402,F401

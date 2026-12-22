#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Widgets of the Results > Plots builder (mockup plotsHTML): the plot list
cards, the series rows of "3 · Y axis", the "Field vs field" sampler, the
page-level model picker and the plot-definition stores."""
from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QScrollArea, QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from foamflow.base.plot import chart_palette
from foamflow.view.results.plots import plot_builder
from foamflow.view.results.workspace.fit_helpers import fitCombo

logger = logging.getLogger(__name__)

# data colours of the plotted series; they colour data, not chrome.  LOOK-18:
# the shared colour-blind-safe cycle the figure draws with (light: white paper).
SERIES_COLOURS = chart_palette.seriesColours('light')


# ====================================================================== #
# Plot-definition stores
# ====================================================================== #
class ManagerStore:
    """The project's plot definitions (``PlotDefinitionManager``, CoreDB)."""

    def _m(self):
        from foamflow.base.plot.plot_definition import PlotDefinitionManager
        return PlotDefinitionManager

    def plots(self):
        try:
            return self._m().plots()
        except Exception:
            logger.debug('plots: definitions unavailable', exc_info=True)
            from foamflow.view.results.graphics import results_notice
            results_notice.tellOnce('The saved plots could not be read.')
            return []

    def newName(self, kind):
        try:
            return self._m().newName(kind)
        except Exception:
            return f'{kind}-plot-1'

    def add(self, definition):
        self._m().addPlot(definition)

    def update(self, definition):
        self._m().updatePlot(definition)

    def remove(self, uid):
        self._m().removePlot(uid)


class MemoryStore:
    """In-memory store with the same interface (tests, no project)."""

    def __init__(self):
        self._items = []

    def plots(self):
        return list(self._items)

    def newName(self, kind):
        names = {d.name for d in self._items}
        i = 1
        while f'{kind}-plot-{i}' in names:
            i += 1
        return f'{kind}-plot-{i}'

    def add(self, definition):
        self._items.append(definition)

    def update(self, definition):
        for i, d in enumerate(self._items):
            if d.uuid == definition.uuid:
                self._items[i] = definition
                return
        self._items.append(definition)

    def remove(self, uid):
        self._items = [d for d in self._items if d.uuid != uid]


# ====================================================================== #
# Plot list cards
# ====================================================================== #
class _Card(QFrame):
    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class PlotListBar(QScrollArea):
    """One card per saved plot (select, ⧉ duplicate, ✕ delete) and a
    "＋ New plot" card."""

    selected = Signal(object)
    duplicateRequested = Signal(object)
    deleteRequested = Signal(object)
    newRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.plots.list')
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._host = QWidget()
        self._row = QHBoxLayout(self._host)
        self._row.setContentsMargins(0, 0, 0, 0)
        self.setWidget(self._host)
        self._cards = {}
        self.setPlots([], None)

    def cards(self):
        return dict(self._cards)

    def setPlots(self, definitions, current):
        while self._row.count():
            item = self._row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._cards = {}
        for d in definitions:
            kind = _editorKind(d.kind)
            icon = plot_builder.KIND_INFO.get(kind, ('', d.kind, ''))[0]
            card = _Card()
            card.setObjectName('results.plots.card')
            card.setProperty('on', d.uuid == current)
            card.setFrameShape(QFrame.Shape.StyledPanel)
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            lay = QVBoxLayout(card)
            lay.setContentsMargins(8, 4, 4, 4)
            top = QHBoxLayout()
            title = QLabel(f'{icon} {d.name}')
            title.setObjectName('results.plots.card.title')
            font = title.font()
            font.setBold(d.uuid == current)
            title.setFont(font)
            top.addWidget(title, 1)
            for name, text, tip, signal in (
                    ('duplicate', '⧉', self.tr('Duplicate'), self.duplicateRequested),
                    ('delete', '✕', self.tr('Delete'), self.deleteRequested)):
                b = QToolButton()
                b.setObjectName(f'results.plots.card.{name}')
                b.setText(text)
                b.setToolTip(tip)
                b.setAutoRaise(True)
                b.clicked.connect(lambda _=False, s=signal, u=d.uuid: s.emit(u))
                top.addWidget(b)
            lay.addLayout(top)
            sub = QLabel(self.tr(plot_builder.KIND_INFO.get(kind, ('', d.kind, ''))[1]))
            sub.setObjectName('results.plots.card.sub')
            lay.addWidget(sub)
            card.clicked.connect(lambda u=d.uuid: self.selected.emit(u))
            self._row.addWidget(card)
            self._cards[d.uuid] = card
        add = QToolButton()
        add.setObjectName('results.plots.newPlot')
        add.setText(self.tr('＋ New plot'))
        add.setToolTip(self.tr('choose the type below'))
        add.clicked.connect(self.newRequested)
        self._row.addWidget(add)
        self._row.addStretch(1)
        self.setFixedHeight(max(self._host.sizeHint().height() + 6, 56))


def comboValue(combo) -> str:
    """The data of the chosen item of an editable combo, else its typed text."""
    i = combo.currentIndex()
    text = combo.currentText().strip()
    if i >= 0 and combo.currentText() == combo.itemText(i):
        data = combo.itemData(i)
        return text if data is None else str(data)
    return text


def _editorKind(definitionKind):
    from foamflow.view.results.plots.plots_page import DEFINITION_KIND
    return next((k for k, v in DEFINITION_KIND.items() if v == definitionKind), definitionKind)


# ====================================================================== #
# Series rows ("3 · Y axis · what is plotted")
# ====================================================================== #
class SeriesEditor(QWidget):
    """Rows of (quantity, style). ``multi`` allows several rows; ``styles``
    shows the Line / Markers / Line + markers picker."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.plots.series')
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._options = []
        self._multi = True
        self._styles = True
        self._rows = []
        self.setSeries([('', 'line')])

    def setOptions(self, options):
        self._options = list(options or [])
        self.setSeries(list(zip(self.series(), self.styles())) or [('', 'line')])

    def setMode(self, multi: bool, styles: bool):
        self._multi, self._styles = bool(multi), bool(styles)
        rows = list(zip(self.series(), self.styles())) or [('', 'line')]
        self.setSeries(rows if multi else rows[:1])

    def series(self):
        return [comboValue(r[0]) for r in self._rows]

    def styles(self):
        return [r[1].currentData() for r in self._rows]

    def addSeries(self, quantity='', style='line'):
        rows = list(zip(self.series(), self.styles()))
        rows.append((quantity, style))
        self.setSeries(rows)
        self.changed.emit()

    def removeSeries(self, index):
        rows = list(zip(self.series(), self.styles()))
        if 0 <= index < len(rows) and len(rows) > 1:
            del rows[index]
            self.setSeries(rows)
            self.changed.emit()

    def setSeries(self, rows):
        for row in self._rows:
            row[2].setParent(None); row[2].deleteLater()   # r3: gone from the editor at once (no ghost rows in findChildren)
        self._rows = []
        rows = list(rows) or [('', 'line')]
        for i, (quantity, style) in enumerate(rows):
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            swatch = QLabel()
            swatch.setObjectName('results.plots.series.swatch')
            swatch.setFixedSize(12, 12)
            swatch.setStyleSheet(f'background:{SERIES_COLOURS[i % len(SERIES_COLOURS)]};'
                                 'border-radius:2px')
            h.addWidget(swatch)
            field = QComboBox()
            field.setObjectName(f'results.plots.series.{i}.field')
            field.setEditable(True)
            # rows are built after the editor's fitFormsAndCombos pass: give
            # way to the sheet width here (the longest field name set it)
            field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            field.setMinimumContentsLength(6)
            fitCombo(field)       # full name in the tooltip, list at full width
            field.addItem(self.tr('(all fields)'), '')
            for key, label in self._options:
                field.addItem(label, key)
            index = field.findData(quantity)
            if index >= 0:
                field.setCurrentIndex(index)
            else:
                field.setEditText(quantity)
            field.currentIndexChanged.connect(lambda *_: self.changed.emit())
            field.editTextChanged.connect(lambda *_: self.changed.emit())
            h.addWidget(field, 1)
            st = QComboBox()
            st.setObjectName(f'results.plots.series.{i}.style')
            st.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            st.setMinimumContentsLength(5)
            fitCombo(st)
            for key, label in plot_builder.SERIES_STYLES:
                st.addItem(self.tr(label), key)
            st.setCurrentIndex(max(0, st.findData(style or 'line')))
            st.setVisible(self._styles)
            st.currentIndexChanged.connect(lambda *_: self.changed.emit())
            h.addWidget(st)
            rm = QToolButton()
            rm.setObjectName(f'results.plots.series.{i}.remove')
            rm.setText('✕')
            rm.setToolTip(self.tr('Remove'))
            rm.setAutoRaise(True)
            rm.setVisible(self._multi and len(rows) > 1)
            rm.clicked.connect(lambda _=False, k=i: self.removeSeries(k))
            h.addWidget(rm)
            self._layout.addWidget(box); box.show()   # r3: shown now, not at the next event-loop turn (the API reads it at once)
            self._rows.append((field, st, box))

    def rowWidgets(self, index):
        return self._rows[index][:2]


# ====================================================================== #
# Field vs field
# ====================================================================== #
class ScatterTab(QWidget):
    """"Field vs field": the X field; the Y field is the series of 3 · Y axis."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.plots.scatter')
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._xField = QComboBox()
        self._xField.setObjectName('results.plots.scatter.xField')
        self._xField.setEditable(True)
        form.addRow(self.tr('X field'), self._xField)
        self._region = QLabel(self.tr('The whole domain'))   # every cell of the internal mesh
        self._region.setObjectName('results.plots.scatter.region')
        form.addRow(self.tr('Over'), self._region)
        layout.addLayout(form)
        from foamflow.view.results.plots.plots_page import _timeText
        self._timeLabel = QLabel(_timeText(self, None))
        self._timeLabel.setWordWrap(True)
        layout.addWidget(self._timeLabel)
        layout.addStretch(1)
        self._data = None
        self._time = None

    def setOptions(self, options):
        current = self.xQuantity()
        self._xField.blockSignals(True)
        self._xField.clear()
        for key, label in options:
            self._xField.addItem(label, key)
        index = self._xField.findData(current)
        if index >= 0:
            self._xField.setCurrentIndex(index)
        else:
            self._xField.setEditText(current)
        self._xField.blockSignals(False)

    def xQuantity(self):
        return comboValue(self._xField)

    def setXQuantity(self, quantity):
        index = self._xField.findData(quantity)
        if index >= 0:
            self._xField.setCurrentIndex(index)
        else:
            self._xField.setEditText(quantity)

    def setWorkspaceTime(self, time):
        from foamflow.view.results.plots.plots_page import _timeText
        self._time = None if time is None else str(time)
        self._timeLabel.setText(_timeText(self, self._time))

    def workspaceTime(self):
        return self._time


# ====================================================================== #
# Pick on the model
# ====================================================================== #
class PagePicker(QObject):
    """Arms the canonical Results-viewport picker for a page (no dialog).
    ``pick(fill, keep)`` arms it; each click calls ``fill(x, y, z)``; with
    ``keep`` it re-arms after every point until ``stop()``."""

    armedChanged = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._picker = None
        self._fill = None
        self._keep = False

    def available(self) -> bool:
        try:
            from foamflow.services.results.active_pick_service import ActivePickService
            return ActivePickService().view() is not None
        except Exception:
            return False

    def isPicking(self) -> bool:
        return self._fill is not None

    def pick(self, fill, keep=False) -> bool:
        from foamflow.services.results.active_pick_service import ActivePickService
        from widgets.rendering.coordinate_picker import CoordinatePicker
        service = ActivePickService()
        view = service.view()
        if view is None:
            return False
        self.stop()
        self._picker = CoordinatePicker(view, self)
        self._picker.pointPicked.connect(self._onPicked)
        self._fill, self._keep = fill, keep
        service.setHint(self.tr('Click a point on the model in the Results viewport'))
        ok = self._picker.arm()
        self.armedChanged.emit(ok)
        return ok

    def stop(self):
        if self._picker is not None:
            self._picker.disarm()
            self._picker.deleteLater()
        self._picker = None
        was = self._fill is not None
        self._fill = None
        try:
            from foamflow.services.results.active_pick_service import ActivePickService
            ActivePickService().clearHint()
        except Exception:
            logger.debug('stop: ignored', exc_info=True)
        if was:
            self.armedChanged.emit(False)

    def _onPicked(self, x, y, z):
        fill = self._fill
        if fill is not None:
            fill(x, y, z)
        if self._keep and self._picker is not None and self._fill is not None:
            self._picker.arm()
        else:
            self.stop()


# ----------------------------------------------------------------- D-PLOT2 owner question 18 (yes 2026-11-19)
# "Duplicate" beside "+ New plot": copies the plot being edited (what "+ New plot" did before); the editor
# sets ``onDuplicateCurrent`` (its routed PlotEditor.duplicateCurrentPlot). Appended so no cited line moves.
_PlotListBarSetPlotsLocal = PlotListBar.setPlots


def _setPlotsWithDuplicate(self, definitions, current):
    _PlotListBarSetPlotsLocal(self, definitions, current)
    duplicateCurrent = QToolButton()
    duplicateCurrent.setObjectName('results.plots.duplicateCurrent')
    duplicateCurrent.setText(self.tr('⧉ Duplicate'))
    duplicateCurrent.setToolTip(self.tr('a new plot with the settings of the plot being edited'))
    duplicateCurrent.clicked.connect(lambda _=False: _duplicateCurrentClicked(self))
    self._row.insertWidget(max(0, self._row.count() - 1), duplicateCurrent)   # before the stretch
    self._duplicateCurrentButton = duplicateCurrent


def _duplicateCurrentClicked(bar):
    run = getattr(bar, 'onDuplicateCurrent', None)
    if callable(run):
        run()


_setPlotsWithDuplicate.__wrapped__ = _PlotListBarSetPlotsLocal
PlotListBar.setPlots = _setPlotsWithDuplicate


# R11.26 plots (RG-39)
class KindStack(QStackedWidget):
    """A stack that asks for the height of the page it shows, not of its tallest page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.currentChanged.connect(lambda _i: (self._fit(), self.updateGeometry()))

    def _fit(self):
        """The layout around asks the stack's own layout for the height at a width, and that one answers with the
        tallest page, hidden or not: an empty band above a short kind (RG-199). The limit holds it to the page shown."""
        page = self.currentWidget()
        if page is None:
            return
        height = max(self.heightForWidth(self.width()), page.minimumSizeHint().height())
        if height > 0 and height != self.maximumHeight():
            self.setMaximumHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def event(self, event):
        done = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:
            self._fit()
        return done

    def _page(self, size):
        page = self.currentWidget()
        if page is not None:
            size.setHeight(page.sizeHint().height())
        return size

    def sizeHint(self):
        return self._page(super().sizeHint())

    def minimumSizeHint(self):
        size, page = super().minimumSizeHint(), self.currentWidget()
        if page is not None:
            size.setHeight(page.minimumSizeHint().height())
        return size

    def hasHeightForWidth(self):
        page = self.currentWidget()
        return page is not None and (page.hasHeightForWidth() or page.sizePolicy().hasHeightForWidth())

    def heightForWidth(self, width):
        page = self.currentWidget()
        if page is None:
            return -1
        return page.heightForWidth(width) if self.hasHeightForWidth() else page.sizeHint().height()

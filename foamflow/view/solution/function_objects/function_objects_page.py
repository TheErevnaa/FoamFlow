# -*- coding: utf-8 -*-
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from foamflow.commands.monitors import rules  # catalogue, catalogue_filters (monitors.function_objects.catalogue)
from foamflow.view.solution.panel_fit import (
    ExpandTableButton, fitTable, sizeColumnsCapped)
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos

CELL_CAP = 120      # px: a wider cell is cut, its tooltip has the text
COMBO_CHARS = 8


class FunctionObjectsPage(ContentPage):
    """Read-only OpenFOAM 13 function object library for GUI placement."""

    _ALL = 'All'

    def __init__(self, parent):
        super().__init__(parent)
        self._registry = rules.library()  # the read-only OpenFOAM 13 library the rules read
        self._items = self._registry.all()
        self._filters = rules.catalogue_filters()
        self._rows = []

        self._title = QLabel(self.tr('Function Objects'))
        font = self._title.font()
        font.setPointSize(14)
        font.setBold(True)
        self._title.setFont(font)

        self._workflow = QComboBox(self)
        self._workflow.setObjectName('workflow')
        self._category = QComboBox(self)
        self._category.setObjectName('category')
        self._workflow.addItems(self._filters['workflows'])
        self._category.addItems(self._filters['categories'])

        self._table = QTableWidget(self)
        self._table.setColumnCount(len(rules.CATALOGUE_COLUMNS))
        self._table.setHorizontalHeaderLabels([self.tr(c) for c in rules.CATALOGUE_COLUMNS])
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectRows)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        # UI2 PKG-01/03: eight columns cannot fit the 420 px panel; they are capped,
        # the cut cells have tooltips, and Expand opens the table in a window
        fitTable(self._table, hscroll=True)
        self._expand = ExpandTableButton(self._table, self.tr('Function objects'), self,
                                         capWidth=CELL_CAP)

        # the filter rows are built below, inside the layout that holds them
        line = QFrame(self)
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)

        layout = QVBoxLayout(self)
        titleRow = QHBoxLayout()
        layout.addLayout(titleRow)   # joins while empty, then fills (layout_items.py)
        titleRow.addWidget(self._title, 1)
        titleRow.addWidget(self._expand)
        layout.addWidget(line)
        filters = QFormLayout()   # joins the layout while empty, then fills
        layout.addLayout(filters)
        filters.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        filters.addRow(self.tr('Workflow'), self._workflow)
        filters.addRow(self.tr('Category'), self._category)
        layout.addWidget(self._table, 1)

        fitFormsAndCombos(self, COMBO_CHARS)
        self._workflow.currentTextChanged.connect(self._refilter)
        self._category.currentTextChanged.connect(self._refilter)
        self._refilter()

    def _refilter(self):
        self._rows = rules.catalogue(self._workflow.currentText(), self._category.currentText())
        self._table.setRowCount(len(self._rows))
        for row, item in enumerate(self._rows):
            self._setRow(row, item)
        sizeColumnsCapped(self._table, CELL_CAP)

    def _setRow(self, row: int, item: dict):
        for column, value in enumerate(item['cells']):
            if column == len(item['cells']) - 1:
                value = self.tr(value)
            cell = QTableWidgetItem(value)
            cell.setToolTip(item['description'] if column == 0 else value)
            cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
            self._table.setItem(row, column, cell)

    def _guiStatus(self, item) -> str:
        """FA-A29-7: the GUI column (commands/monitors/rules.py _gui_status)."""
        return self.tr(rules._gui_status(item))

# --------------------------------------------------------------------------- #
# GW.6 lane A (2026-12-07, widget decision pages_solution/06_function_objects,
# owner approved): Workflow and Category share one row; the panel table shows
# Name | Category | GUI only (no sideways scroll); a "Selected: <name>" card
# under the table lists Type, Scope, Workflows, Required Inputs, Output, GUI
# and the description, with a line that supported objects are added on the
# Monitors page; Expand is a visible button and the expanded window keeps all
# eight columns.  The table still holds all eight columns (hidden in the
# panel), so the record and every reader see the same cells.
# --------------------------------------------------------------------------- #
from PySide6.QtWidgets import QGroupBox as _GW6GroupBox, QSizePolicy as _GW6SizePolicy  # noqa: E402

GW6_PANEL_COLUMNS = ('Name', 'Category', 'GUI')
GW6_CARD_FIELDS = ('Type', 'Scope', 'Workflows', 'Required Inputs', 'Output', 'GUI')


def _gw6PanelColumns(self, panel=True):
    for column, name in enumerate(rules.CATALOGUE_COLUMNS):
        self._table.setColumnHidden(column, panel and name not in GW6_PANEL_COLUMNS)


def _gw6Selected(self):
    """The catalogue row of the selected table row, or None."""
    row = self._table.currentRow()
    if 0 <= row < len(self._rows) and self._table.selectionModel().isRowSelected(row, self._table.rootIndex()):
        return self._rows[row]
    return None


def _gw6UpdateCard(self):
    item = _gw6Selected(self)
    card = self._gw6Card
    if item is None:
        card.setTitle(self.tr('Selected: none'))
        for label in self._gw6CardValues.values():
            label.setText('')
        self._gw6CardDescription.setText(self.tr('Select a function object to see its details.'))
        return
    cells = dict(zip(rules.CATALOGUE_COLUMNS, item['cells']))
    card.setTitle(self.tr('Selected: {0}').format(cells['Name']))
    for name, label in self._gw6CardValues.items():
        value = cells.get(name, '')
        label.setText(self.tr(value) if name == 'GUI' else (value or self.tr('none')))
    self._gw6CardDescription.setText(item['description'] or '')


def _regroupFunctionObjectsGW6(self):
    layout = self.layout()
    # the two filters on one row (the old form is emptied and dropped)
    from foamflow.view.widgets.layout_items import childLayouts  # no bare itemAt wrappers
    for form in childLayouts(layout):
        if isinstance(form, QFormLayout) and form.indexOf(self._workflow) >= 0:
            break
    else:
        form = None
    filterRow = QHBoxLayout()
    for text, combo in ((self.tr('Workflow'), self._workflow), (self.tr('Category'), self._category)):
        if form is not None:
            label = form.labelForField(combo)
            form.takeRow(combo)
            if label is not None:
                label.hide()
                label.deleteLater()
        caption = QLabel(text, self)
        caption.setBuddy(combo)
        combo.setSizePolicy(_GW6SizePolicy.Policy.Expanding, combo.sizePolicy().verticalPolicy())
        combo.setMinimumWidth(0)
        filterRow.addWidget(caption)
        filterRow.addWidget(combo, 1)
    if form is not None:
        layout.removeItem(form)
        form.deleteLater()
    layout.insertLayout(layout.indexOf(self._table), filterRow)

    # Expand: a visible button on its own row, above the table
    titleRow = None
    for sub in childLayouts(layout):
        if sub.indexOf(self._expand) >= 0:
            titleRow = sub
            break
    if titleRow is not None:
        titleRow.removeWidget(self._expand)
    self._expand.setAutoRaise(False)
    self._expand.setToolTip(self.tr('Open the table with all eight columns in a larger window'))
    expandRow = QHBoxLayout()
    self._gw6Count = QLabel(self)
    self._gw6Count.setObjectName('gw6FunctionObjectCount')
    expandRow.addWidget(self._gw6Count, 1)
    expandRow.addWidget(self._expand)
    layout.insertLayout(layout.indexOf(self._table), expandRow)

    # the "Selected" card under the table
    card = _GW6GroupBox(self.tr('Selected: none'), self)
    card.setObjectName('gw6SelectedCard')
    cardForm = QFormLayout(card)
    cardForm.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    self._gw6CardValues = {}
    for name in GW6_CARD_FIELDS:
        value = QLabel(card)
        value.setObjectName('gw6Card' + name.replace(' ', ''))
        value.setWordWrap(True)
        value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cardForm.addRow(self.tr(name), value)
        self._gw6CardValues[name] = value
    self._gw6CardDescription = QLabel(card)
    self._gw6CardDescription.setObjectName('gw6CardDescription')
    self._gw6CardDescription.setWordWrap(True)
    cardForm.addRow(self._gw6CardDescription)
    hint = QLabel(self.tr('Supported function objects are added on the Monitors page.'), card)
    hint.setObjectName('gw6CardMonitorsHint')
    hint.setWordWrap(True)
    font = hint.font()
    font.setItalic(True)
    hint.setFont(font)
    cardForm.addRow(hint)
    layout.addWidget(card)
    self._gw6Card = card

    _gw6PanelColumns(self, True)
    self._table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    self._table.itemSelectionChanged.connect(lambda: _gw6UpdateCard(self))
    self._expand.clicked.connect(lambda: _gw6Expanded(self))
    _gw6Refiltered(self)


def _gw6Expanded(self):
    dialog = self._expand._dialog
    if dialog is None:
        return
    _gw6PanelColumns(self, False)
    self._table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    for column in range(self._table.columnCount()):
        self._table.resizeColumnToContents(column)

    def back(_=0):
        _gw6PanelColumns(self, True)
        self._table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    dialog.finished.connect(back)


def _gw6Refiltered(self):
    if hasattr(self, '_gw6Count'):
        self._gw6Count.setText(self.tr('{0} function object(s)').format(len(self._rows)))
        _gw6UpdateCard(self)


_refilterBeforeGW6 = FunctionObjectsPage._refilter


def _refilterGW6(self):
    _refilterBeforeGW6(self)
    _gw6Refiltered(self)


_refilterGW6.__wrapped__ = _refilterBeforeGW6
FunctionObjectsPage._refilter = _refilterGW6

_initBeforeGW6 = FunctionObjectsPage.__init__


def _initGW6(self, parent):
    _initBeforeGW6(self, parent)
    _regroupFunctionObjectsGW6(self)


_initGW6.__wrapped__ = _initBeforeGW6
FunctionObjectsPage.__init__ = _initGW6

# -*- coding: utf-8 -*-
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from foamflow.openfoam.function_objects.registry import FunctionObjectSpec, get_function_object_registry
from foamflow.view.widgets.content_page import ContentPage


class FunctionObjectsPage(ContentPage):
    """Read-only OpenFOAM 13 function object library for GUI placement."""

    _ALL = 'All'

    def __init__(self, parent):
        super().__init__(parent)
        self._registry = get_function_object_registry()
        self._items = self._registry.all()

        self._title = QLabel(self.tr('Function Objects'))
        font = self._title.font()
        font.setPointSize(14)
        font.setBold(True)
        self._title.setFont(font)

        self._workflow = QComboBox(self)
        self._workflow.setObjectName('workflow')
        self._category = QComboBox(self)
        self._category.setObjectName('category')
        self._workflow.addItems(self._workflowOptions())
        self._category.addItems(self._categoryOptions(self._items))

        self._table = QTableWidget(self)
        self._table.setColumnCount(8)
        self._table.setHorizontalHeaderLabels([
            self.tr('Name'),
            self.tr('Type'),
            self.tr('Category'),
            self.tr('Scope'),
            self.tr('Workflows'),
            self.tr('Required Inputs'),
            self.tr('Output'),
            self.tr('GUI'),
        ])
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectRows)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)

        filters = QHBoxLayout()
        filters.addWidget(QLabel(self.tr('Workflow'), self))
        filters.addWidget(self._workflow, 1)
        filters.addWidget(QLabel(self.tr('Category'), self))
        filters.addWidget(self._category, 1)

        line = QFrame(self)
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)

        layout = QVBoxLayout(self)
        layout.addWidget(self._title)
        layout.addWidget(line)
        layout.addLayout(filters)
        layout.addWidget(self._table, 1)

        self._workflow.currentTextChanged.connect(self._refilter)
        self._category.currentTextChanged.connect(self._refilter)
        self._refilter()

    def _workflowOptions(self) -> list[str]:
        workflows = sorted({workflow for item in self._items for workflow in item.workflows})
        return [self._ALL] + workflows

    def _categoryOptions(self, items: list[FunctionObjectSpec]) -> list[str]:
        return [self._ALL] + sorted({item.category for item in items})

    def _refilter(self):
        workflow = self._workflow.currentText()
        category = self._category.currentText()
        items = self._items
        if workflow != self._ALL:
            items = [item for item in items if item.supports_workflow(workflow)]
        if category != self._ALL:
            items = [item for item in items if item.category == category]

        self._table.setRowCount(len(items))
        for row, item in enumerate(items):
            self._setRow(row, item)
        self._table.resizeRowsToContents()

    def _setRow(self, row: int, item: FunctionObjectSpec):
        values = [
            item.display_name,
            item.type,
            item.category,
            item.scope,
            ', '.join(item.workflows),
            ', '.join(item.required_inputs) if item.required_inputs else '',
            item.output_path,
            self._guiStatus(item),
        ]
        for column, value in enumerate(values):
            cell = QTableWidgetItem(value)
            cell.setToolTip(item.description if column == 0 else value)
            cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
            self._table.setItem(row, column, cell)

    def _guiStatus(self, item: FunctionObjectSpec) -> str:
        if item.key in {'fieldMinMax', 'fieldAverage', 'power'}:
            return self.tr('Monitor & Report')
        if item.key == 'cutLayerAverage':
            return self.tr('Report')
        if item.gui.monitor_action:
            return self.tr('Monitor: {0}').format(item.gui.monitor_action)
        if item.gui.report_button:
            return self.tr('Report')
        return self.tr('Registry')

#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Small fit helpers for the model and material dialogs.

Tables size their columns to the content (header text, cell text and cell
widgets such as combo boxes) and let the last column stretch, instead of
splitting the width into equal parts that cut headers and closed combos.
"""

from PySide6.QtWidgets import QAbstractItemView, QComboBox, QHeaderView, QTableWidget


def fitTable(table: QTableWidget) -> None:
    """Resize columns to contents, last column stretching; no 100 px cap."""
    header = table.horizontalHeader()
    header.setStretchLastSection(True)
    header.setMaximumSectionSize(16777215)
    header.setMinimumSectionSize(48)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    for column in range(table.columnCount()):
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
    refitTable(table)


def refitTable(table: QTableWidget) -> None:
    """Re-measure after rows or cell widgets were (re)built."""
    header = table.horizontalHeader()
    for column in range(table.columnCount()):
        if header.sectionResizeMode(column) != QHeaderView.ResizeMode.ResizeToContents:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            cell = table.cellWidget(row, column)
            if isinstance(cell, QComboBox):
                cell.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    table.resizeColumnsToContents()
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            item = table.item(row, column)
            if item is not None and item.text() and not item.toolTip():
                item.setToolTip(item.text())

#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QPushButton,
                                QTableWidget, QTableWidgetItem, QHeaderView,
                                QAbstractItemView)
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QFont

from foamflow.commands.help import rules as helpRules
from foamflow.view.theming import themeManager
from foamflow.view.theming.live import onThemeChanged, setRole

_FAMILY_NAMES = helpRules.FAMILY_NAMES   # S5-6 part B: the rows of help.capability_matrix

# Status -> the theme tokens that tint its cells (fill, text on the fill). The
# cells are re-tinted on a theme switch (_applyCellColours), nothing is baked.
_STATUS_TOKENS = {
    'Stable':           'status.success.bg',
    'Stable Candidate': 'status.success.bg',
    'Beta':             'status.warning.bg',
    'Experimental':     'status.danger.bg',
    'Planned':          'status.muted.bg',
}

_COLUMNS = helpRules.COLUMNS

class CapabilityMatrixDialog(QDialog):
    """Dialog displaying the OpenFOAM v13 capability matrix."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('OpenFOAM v13 Capability Matrix'))
        self.resize(850, 600)
        self.setMinimumSize(650, 450)

        layout = QVBoxLayout(self)

        # Info label
        info = QLabel(self.tr('Feature readiness for OpenFOAM Foundation v13 backend (Registry Truth)'))
        info_font = QFont()
        info_font.setPointSize(10)
        info.setFont(info_font)
        info.setAlignment(Qt.AlignLeft)
        setRole(info, 'muted')
        layout.addWidget(info)

        # Load registry families
        self._family_list = helpRules.capability_families()

        # Table
        self._rowStatus = []
        self._table = QTableWidget(len(self._family_list), len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.verticalHeader().setVisible(False)
        self._table.setMinimumHeight(150)   # the table scrolls, not the dialog

        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, len(_COLUMNS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)

        for row, family in enumerate(self._family_list):
            row_data = helpRules.capability_row(family)
            status = row_data[1]
            self._rowStatus.append(status)

            for col, value in enumerate(row_data):
                item = QTableWidgetItem(value)
                if col >= 2:  # emoji columns — centre
                    item.setTextAlignment(Qt.AlignCenter)
                self._table.setItem(row, col, item)

        self._table.itemSelectionChanged.connect(self._onSelectionChanged)
        layout.addWidget(self._table)

        # Detail Text Area
        self._detail_label = QLabel(self.tr("Select a feature to view details and known gaps"))
        self._detail_label.setWordWrap(True)
        setRole(self._detail_label, 'infoBox')
        self._detail_label.setMinimumHeight(100)
        self._detail_label.setTextFormat(Qt.RichText)
        layout.addWidget(self._detail_label)

        # Legend
        legend_layout = QVBoxLayout()
        legend = QLabel(
            self.tr('Legend: ✅ Ready  ⚠️ Partial / In progress  ❌ Not available'))
        setRole(legend, 'hint')
        legend_layout.addWidget(legend)
        layout.addLayout(legend_layout)

        # Close button
        close_btn = QPushButton(self.tr('Close'))
        close_btn.setObjectName('initClose_btn')
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn, alignment=Qt.AlignRight)

        onThemeChanged(self, self._applyCellColours)

        # Trigger selection of first row
        if len(self._family_list) > 0:
            self._table.selectRow(0)

    def _applyCellColours(self):
        text = QBrush(themeManager.color('text.primary'))
        for row, status in enumerate(self._rowStatus):
            fill = QBrush(themeManager.color(_STATUS_TOKENS.get(status, 'status.muted.bg')))
            for col in range(self._table.columnCount()):
                item = self._table.item(row, col)
                if item is not None:
                    item.setBackground(fill)
                    item.setForeground(text)

    def _get_status_text(self, status) -> str:
        return helpRules.status_text(status)

    def _onSelectionChanged(self):
        selected_ranges = self._table.selectedRanges()
        if not selected_ranges:
            self._detail_label.setText(self.tr("Select a feature to view details and known gaps"))
            return
        row = selected_ranges[0].topRow()
        d = helpRules.capability_detail(self._family_list[row])
        gaps_str = ", ".join(d['known_gaps']) if d['known_gaps'] else "None"
        detail_html = f"<b>Physics Family:</b> {d['key']} ({d['status_detail']})<br/>"
        detail_html += f"<b>Solver Module:</b> {d['executable']} -solver {d['solver_module']}<br/>"
        detail_html += f"<b>Support Reason:</b> {d['support_reason']}<br/>"
        detail_html += f"<b>Known Gaps:</b> {gaps_str}<br/>"
        if d['blocking_work'] and d['blocking_work'] != "None":
            detail_html += f"<b>Blocking Work / Next Steps:</b> {d['blocking_work']}<br/>"

        self._detail_label.setText(detail_html)

#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QPushButton,
                                QTableWidget, QTableWidgetItem, QHeaderView,
                                QAbstractItemView)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QBrush, QFont

from foamflow.openfoam.capability_registry import CapabilityRegistry, ImplementationLevel, ImplementationWave
from foamflow.view.theming import status_colors

_FAMILY_NAMES = {
    "incompressible_single_phase": "Incompressible Single-Phase",
    "compressible_isothermal_single_phase": "Compressible Isothermal",
    "single_phase_with_energy": "Buoyant Thermal / Energy",
    "compressible_single_phase": "Compressible Thermal",
    "conjugate_heat_transfer": "CHT (Multi-Region)",
    "vof_two_phase": "VoF (Two-Phase)",
    "vof_cavitation": "VoF Cavitation",
    "vof_multiphase": "VoF Multiphase (>2 phases)",
    "euler_euler": "Euler-Euler Multiphase",
    "drift_flux": "Drift Flux (Mixture)",
    "compressible_vof": "Compressible VoF",
    "compressible_multiphase_vof": "Compressible Multiphase VoF",
    "dpm_inert": "DPM (Inert Particles)",
    "dpm_droplet": "DPM (Droplets)",
    "dpm_combusting": "DPM (Combusting)",
    "density_based_compressible": "Density-Based Compressible",
    "premixed_combustion": "Premixed Combustion (XiFluid)",
    "isothermal_film_standalone": "Isothermal Film (Standalone)",
    "isothermal_film_coupled": "Isothermal Film (Coupled)",
    "dpm_dense_colliding": "Dense DPM (Colliding/DEM)",
    "dpm_dense_mppic": "Dense DPM (MPPIC)",
    "solid_displacement": "Solid Displacement (Structural)",
}

_STATUS_COLORS = {
    'Stable':           QColor('#1b5e20'), # Dark green
    'Stable Candidate': QColor('#33691e'), # Olive green
    'Beta':             QColor('#e65100'), # Dark orange
    'Experimental': QColor('#b71c1c'), # Dark red
    'Planned':      QColor('#37474f'), # Dark blue-gray
}

_COLUMNS = ['Physics', 'Status', 'GUI Support', 'Dict Writer', 'Validation', 'Test Case']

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
        info.setStyleSheet(f'color: {status_colors.muted()}; margin-bottom: 4px;')
        layout.addWidget(info)

        # Load registry families
        registry = CapabilityRegistry.instance()
        self._family_list = list(registry._families.values())

        # Table
        self._table = QTableWidget(len(self._family_list), len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.verticalHeader().setVisible(False)

        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, len(_COLUMNS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)

        for row, family in enumerate(self._family_list):
            status = self._get_status_text(family.status)
            bg_color = _STATUS_COLORS.get(status, QColor('#2b2b2b'))
            bg_brush = QBrush(bg_color)

            gui_support = '✅' if family.gui_reachable else '❌'
            dict_writer = '✅' if family.adapter else '❌'
            validation = '✅' if family.runtime_tested else ('⚠️' if family.adapter else '❌')
            test_case = '✅' if family.golden_tested else '❌'

            row_data = [
                _FAMILY_NAMES.get(family.key, family.key),
                status,
                gui_support,
                dict_writer,
                validation,
                test_case
            ]

            for col, value in enumerate(row_data):
                item = QTableWidgetItem(value)
                item.setBackground(bg_brush)
                if col >= 2:  # emoji columns — centre
                    item.setTextAlignment(Qt.AlignCenter)
                self._table.setItem(row, col, item)

        self._table.itemSelectionChanged.connect(self._onSelectionChanged)
        layout.addWidget(self._table)

        # Detail Text Area
        self._detail_label = QLabel(self.tr("Select a feature to view details and known gaps"))
        self._detail_label.setWordWrap(True)
        self._detail_label.setStyleSheet("border: 1px solid #444; padding: 10px; background-color: #262626; min-height: 100px; font-size: 12px; color: #eee;")
        self._detail_label.setTextFormat(Qt.RichText)
        layout.addWidget(self._detail_label)

        # Legend
        legend_layout = QVBoxLayout()
        legend = QLabel(
            self.tr('Legend: ✅ Ready  ⚠️ Partial / In progress  ❌ Not available'))
        legend.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        legend_layout.addWidget(legend)
        layout.addLayout(legend_layout)

        # Close button
        close_btn = QPushButton(self.tr('Close'))
        close_btn.setObjectName('initClose_btn')
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn, alignment=Qt.AlignRight)

        # Trigger selection of first row
        if len(self._family_list) > 0:
            self._table.selectRow(0)

    def _get_status_text(self, status) -> str:
        if isinstance(status, ImplementationLevel):
            if status == ImplementationLevel.L6_PARITY_COMPLETE:
                return "Stable"
            elif status == ImplementationLevel.L5_PARITY_CANDIDATE:
                return "Stable Candidate"
            elif status in (ImplementationLevel.L3_GUI_REACHABLE_PARTIAL, ImplementationLevel.L4_HIDDEN_PARTIAL):
                return "Beta"
            elif status == ImplementationLevel.L2_RESOLVER_CATALOG_PARTIAL:
                return "Experimental"
            else:
                return "Planned"
        elif isinstance(status, ImplementationWave):
            return "Planned"
        return "Planned"

    def _onSelectionChanged(self):
        selected_ranges = self._table.selectedRanges()
        if not selected_ranges:
            self._detail_label.setText(self.tr("Select a feature to view details and known gaps"))
            return
        row = selected_ranges[0].topRow()
        family = self._family_list[row]
        
        gaps_str = ", ".join(family.known_gaps) if family.known_gaps else "None"
        blocking_str = family.blocking_work if family.blocking_work else "None"
        reason_str = family.support_reason if family.support_reason else "No description"
        status_detail = family.status.value if hasattr(family.status, 'value') else str(family.status)
        
        detail_html = f"<b>Physics Family:</b> {self._family_list[row].key} ({status_detail})<br/>"
        detail_html += f"<b>Solver Module:</b> {family.executable} -solver {family.solver_module or ''}<br/>"
        detail_html += f"<b>Support Reason:</b> {reason_str}<br/>"
        detail_html += f"<b>Known Gaps:</b> {gaps_str}<br/>"
        if blocking_str and blocking_str != "None":
            detail_html += f"<b>Blocking Work / Next Steps:</b> {blocking_str}<br/>"
            
        self._detail_label.setText(detail_html)

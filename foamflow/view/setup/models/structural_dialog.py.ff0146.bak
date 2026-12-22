#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox, QCheckBox, QPushButton, QLabel, QGroupBox, QMessageBox
from foamflow.coredb import coredb
from foamflow.view.theming import status_colors

class StructuralDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Structural Mechanics Settings"))
        self.resize(360, 200)
        self._initUI()
        self._load()

    def _initUI(self):
        layout = QVBoxLayout(self)

        form = QFormLayout()

        self.analysis_combo = QComboBox()
        self.analysis_combo.setObjectName('analysis_combo')
        self.analysis_combo.addItems(["thermal", "structural"])
        self.analysis_combo.currentIndexChanged.connect(self._toggle_analysis)
        form.addRow(self.tr("Analysis Type:"), self.analysis_combo)

        self.settings_group = QGroupBox(self.tr("Structural Analysis Options"))
        group_layout = QVBoxLayout(self.settings_group)

        self.thermal_stress_cb = QCheckBox(self.tr("Enable Thermal Stress"))
        self.thermal_stress_cb.setObjectName('thermal_stress_cb')
        self.plane_stress_cb = QCheckBox(self.tr("Enable Plane Stress"))
        self.plane_stress_cb.setObjectName('plane_stress_cb')
        
        group_layout.addWidget(self.thermal_stress_cb)
        group_layout.addWidget(self.plane_stress_cb)

        form.addRow(self.settings_group)
        layout.addLayout(form)

        # Region warning label if no solid region is present
        self.warning_label = QLabel()
        self.warning_label.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
        self.warning_label.setWordWrap(True)
        layout.addWidget(self.warning_label)

        # Buttons
        btn_layout = QHBoxLayout()
        self.ok_btn = QPushButton(self.tr("OK"))
        self.ok_btn.setObjectName('ok_btn')
        self.ok_btn.clicked.connect(self._accept)
        self.cancel_btn = QPushButton(self.tr("Cancel"))
        self.cancel_btn.setObjectName('cancel_btn')
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addStretch()
        btn_layout.addWidget(self.ok_btn)
        btn_layout.addWidget(self.cancel_btn)
        layout.addLayout(btn_layout)

    def _toggle_analysis(self, index):
        is_structural = (self.analysis_combo.currentText() == "structural")
        self.settings_group.setEnabled(is_structural)

    def _load(self):
        db = coredb.CoreDB()
        analysis = db.getValue('/models/structuralModels/analysisType') or 'thermal'
        self.analysis_combo.setCurrentText(analysis)

        t_stress = db.getValue('/models/structuralModels/thermalStress') or 'no'
        p_stress = db.getValue('/models/structuralModels/planeStress') or 'yes'

        self.thermal_stress_cb.setChecked(t_stress in ('yes', 'true'))
        self.plane_stress_cb.setChecked(p_stress in ('yes', 'true'))

        self._toggle_analysis(self.analysis_combo.currentIndex())
        self._validate_regions()

    def _validate_regions(self):
        # Validate that there is at least one region, and if structural is selected, warn if no solid region is configured
        db = coredb.CoreDB()
        regions = db.getRegions()
        if not regions:
            self.warning_label.setText(self.tr("Warning: No regions defined in simulation."))
            return

        # Check if any material phase is solid
        has_solid = False
        for r in regions:
            mid = db.getValue(f'/regions/region[name="{r}"]/material')
            if mid:
                phase = db.getValue(f'/materials/material[@mid="{mid}"]/phase')
                if phase == 'solid':
                    has_solid = True
                    break
        
        if not has_solid and self.analysis_combo.currentText() == "structural":
            self.warning_label.setText(self.tr("Warning: Standard solidDisplacement requires at least one region assigned to a solid phase material."))
        else:
            self.warning_label.setText("")

    def _accept(self):
        analysis = self.analysis_combo.currentText()
        db = coredb.CoreDB()
        
        try:
            with db:
                db.setValue('/models/structuralModels/analysisType', analysis)
                if analysis == "structural":
                    db.setValue('/models/structuralModels/thermalStress', 'true' if self.thermal_stress_cb.isChecked() else 'false')
                    db.setValue('/models/structuralModels/planeStress', 'true' if self.plane_stress_cb.isChecked() else 'false')
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr(f"Failed to persist structural settings: {e}"))


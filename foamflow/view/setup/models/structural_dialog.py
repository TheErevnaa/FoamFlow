#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox, QCheckBox, QPushButton, QLabel, QGroupBox, QMessageBox
from foamflow.coredb import coredb; from foamflow.coredb.models_db import ModelsDB, RadiationModel; from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB  # FF-0146
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle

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

        self.analysis_combo = _StoredValueCombo()  # GW.6: labelled items, stored values unchanged
        self.analysis_combo.setObjectName('analysis_combo')
        # FA-A42-6: a multi-region case writes every solid region as `solid`
        # (control_dict regionSolvers), so Structural is offered only on a
        # single-region case until the per-region solver project.
        from foamflow.coredb.region_db import RegionDB
        self.analysis_combo.addItems(["thermal", "structural"])
        if RegionDB.isMultiRegion():
            self.analysis_combo.removeItem(self.analysis_combo.findText("structural"))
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
        themedStyle(self.warning_label, lambda: f"color: {status_colors.danger()}; font-weight: bold;")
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
        # FF-0146: the notice about what saving will turn off is worded
        # from the combo's CURRENT value, so it has to be re-worded when
        # the combo moves and not only when the dialog is loaded.
        self._validate_regions()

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
        structural = (self.analysis_combo.currentText() == "structural")
        messages = []

        if not regions:
            messages.append(
                self.tr("Warning: No regions defined in simulation.")
            )
        else:
            # Check if any material phase is solid
            has_solid = False
            for r in regions:
                mid = db.getValue(f'/regions/region[name="{r}"]/material')
                if mid:
                    phase = db.getValue(
                        f'/materials/material[@mid="{mid}"]/phase'
                    )
                    if phase == 'solid':
                        has_solid = True
                        break

            if not has_solid and structural:
                messages.append(
                    self.tr(
                        "Warning: Standard solidDisplacement requires at least one region assigned to a solid phase material."
                    )
                )

        # FF-0146.  The region warning used to `return` before this point,
        # which would have left a region-less project told nothing while
        # `_accept` still turned its models off.  Both notices are composed
        # and shown together instead.
        if structural:
            fluid_only = self._fluidOnlyModelsThatAreOn()
            if fluid_only:
                messages.append(
                    self.tr(
                        "Saving will turn off, because a solidDisplacement case cannot carry them: "
                    )
                    + ", ".join(fluid_only)
                )
        self.warning_label.setText("\n".join(messages))

    def _fluidOnlyModelsThatAreOn(self):
        """FF-0146. The fluid-only models that are selected right now.

        Read-only, and the single place that decides what 'fluid-only'
        means here, so the notice on the label and the writes in `_accept`
        cannot drift apart and name different models.  The ENERGY model is
        deliberately not in this list; see scratchpad/fix0146.py and the
        comment in `_accept`.
        """
        # S1-6: the rule is the command's (foamflow/commands/models/structural.py), so the
        # notice and the save's switch-off read one list
        from foamflow.commands.models.structural import fluid_only_models_on
        labels = {'turbulence': self.tr("turbulence"), 'radiation': self.tr("radiation")}
        return [labels[key] for key in fluid_only_models_on(coredb.CoreDB())]

    def _accept(self):
        from foamflow.commands import CommandError, session
        analysis = self.analysis_combo.currentText()

        try:
            # S1-6: models.structural.save -- the FA-A34-7 compare-before-write and the
            # FF-0146 turbulence/radiation switch-off (energy stays on), in one transaction
            params = {'analysis_type': analysis}
            if analysis == "structural":
                params['thermal_stress'] = self.thermal_stress_cb.isChecked()
                params['plane_stress'] = self.plane_stress_cb.isChecked()
            try:
                session().call('models.structural.save', params)
            except CommandError as err:
                raise err.cause if err.cause is not None else err
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr("Failed to persist structural settings: {0}").format(e))


# ---- FF-0769 (lane B): structural analysis is set per solid region in a multi-region case -----------------------
# foamMultiRun runs one module per region (regionSolvers.C:118,155), so a multi-region case chooses solid or
# solidDisplacement per solid region in Cell Zone Conditions (models.structural_region.save). The case-wide dialog
# then shows a one-line note instead of the analysis combo and the case options, and its OK writes nothing
# (models.structural.save refuses 'structural' there). A single-region case is unchanged. Appended so no cited
# line moves.
_initUI_before_ff0769 = StructuralDialog._initUI
_accept_before_ff0769 = StructuralDialog._accept
_validate_before_ff0769 = StructuralDialog._validate_regions


def _ff0769_multi_region() -> bool:
    try:
        from foamflow.coredb.region_db import RegionDB
        return RegionDB.isMultiRegion()
    except Exception:                                    # noqa: BLE001 - no case open: the single-region dialog
        return False


def _ff0769_initUI(self):
    _initUI_before_ff0769(self)
    self._multiRegion = _ff0769_multi_region()
    self.multi_region_note = QLabel(self.tr('Structural analysis is set per solid region in Cell Zone Conditions.'))
    self.multi_region_note.setObjectName('multi_region_note')
    self.multi_region_note.setWordWrap(True)
    self.layout().insertWidget(0, self.multi_region_note)
    self.multi_region_note.setVisible(self._multiRegion)
    if self._multiRegion:
        self.analysis_combo.hide()
        self.settings_group.hide()
        for lay in self.findChildren(QFormLayout):
            label = lay.labelForField(self.analysis_combo)
            if label is not None:
                label.hide()


def _ff0769_validate(self):
    if getattr(self, '_multiRegion', False):
        self.warning_label.setText('')                  # the case options are not used here
        return
    _validate_before_ff0769(self)


def _ff0769_accept(self):
    if getattr(self, '_multiRegion', False):
        self.accept()                                    # nothing case-wide to write in a multi-region case
        return
    _accept_before_ff0769(self)


StructuralDialog._initUI = _ff0769_initUI
StructuralDialog._validate_regions = _ff0769_validate
StructuralDialog._accept = _ff0769_accept


# ---- GW.6 (widget decision models/11_structural, owner-approved 2026-12-07) --------------------------------------
# The Analysis type items read as the per-region Region Type box ('Solid (solid)', 'Structural solid
# (solidDisplacement)'); the stored values stay 'thermal' / 'structural' (currentText() and setCurrentText()
# of this combo speak the stored value, so the save path and every caller are unchanged). The Structural
# Analysis Options group is hidden, not greyed, unless the analysis is structural. A multi-region case
# shows the note, an 'Open Cell Zone Conditions' button and Close. Appended so no cited line moves.
from PySide6.QtWidgets import QComboBox as _QComboBox, QDialogButtonBox as _QDialogButtonBox  # noqa: E402

_ANALYSIS_LABELS = {'thermal': 'Solid (solid)', 'structural': 'Structural solid (solidDisplacement)'}


class _StoredValueCombo(_QComboBox):
    """A combo whose items show a label and carry the stored value as item data;
    ``currentText`` / ``setCurrentText`` read and set the stored value."""

    def relabel(self, labels: dict):
        for i in range(self.count()):
            value = self.itemData(i) or _QComboBox.itemText(self, i)
            self.setItemData(i, value)
            self.setItemText(i, labels.get(value, value))

    def currentText(self):                              # noqa: N802 - Qt name
        value = self.currentData()
        return value if value is not None else _QComboBox.currentText(self)

    def setCurrentText(self, text):                     # noqa: N802 - Qt name
        i = self.findData(text)
        if i < 0:
            i = self.findText(text)
        if i >= 0:
            self.setCurrentIndex(i)


_initUI_before_gw6 = StructuralDialog._initUI
_toggle_before_gw6 = StructuralDialog._toggle_analysis


def _gw6_initUI(self):
    _initUI_before_gw6(self)
    self.analysis_combo.relabel({k: self.tr(v) for k, v in _ANALYSIS_LABELS.items()})
    self.thermal_stress_cb.setText(self.tr("Thermal stress"))
    self.plane_stress_cb.setText(self.tr("Plane stress"))
    for lay in self.findChildren(QFormLayout):
        label = lay.labelForField(self.analysis_combo)
        if label is not None:
            label.setText(self.tr("Analysis type"))
    # Multi-region: a way on to the per-region setting, and Close instead of OK / Cancel
    self.open_cell_zones_btn = QPushButton(self.tr("Open Cell Zone Conditions"))
    self.open_cell_zones_btn.setObjectName('open_cell_zones_btn')
    self.open_cell_zones_btn.clicked.connect(self._openCellZoneConditions)
    self.layout().insertWidget(1, self.open_cell_zones_btn)
    self.close_btn = QPushButton(self.tr("Close"))
    self.close_btn.setObjectName('close_btn')
    self.close_btn.clicked.connect(self.accept)          # writes nothing (_ff0769_accept)
    for lay in self.layout().children():
        if isinstance(lay, QHBoxLayout) and lay.indexOf(self.ok_btn) >= 0:
            lay.addWidget(self.close_btn)
    multi = getattr(self, '_multiRegion', False)
    self.open_cell_zones_btn.setVisible(multi)
    self.close_btn.setVisible(multi)
    self.ok_btn.setVisible(not multi)
    self.cancel_btn.setVisible(not multi)


def _gw6_toggle(self, index):
    _toggle_before_gw6(self, index)
    structural = (self.analysis_combo.currentText() == "structural")
    multi = getattr(self, '_multiRegion', False)
    self.settings_group.setVisible(structural and not multi)


def _gw6_openCellZoneConditions(self):
    try:
        from foamflow.app import app
        navigate = getattr(getattr(app, 'window', None), 'navigateToMenu', None)
        if navigate is not None:
            navigate('MENU_SETUP_CELL_ZONE_CONDITIONS')
    except Exception:                                    # noqa: BLE001 - no main window (tests, API)
        pass
    self.accept()


StructuralDialog._initUI = _gw6_initUI
StructuralDialog._toggle_analysis = _gw6_toggle
StructuralDialog._openCellZoneConditions = _gw6_openCellZoneConditions

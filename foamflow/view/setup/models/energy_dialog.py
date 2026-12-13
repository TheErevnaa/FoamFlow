#!/usr/bin/env python
# -*- coding: utf-8 -*-
import qasync
from PySide6.QtWidgets import QDialog, QMessageBox
 
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.base.model.model import DPMParticleType
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from widgets.async_message_box import AsyncMessageBox
from .energy_dialog_ui import Ui_EnergyDialog
 
 
class EnergyDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_EnergyDialog()
        self._ui.setupUi(self)
 
        self._includeDeniedMessage = None
        self._notIncludeDeniedMessage = None
 
        if ModelsDB.anyMultiphaseRegion() and not GeneralDB.isCompressible():
            self._includeDeniedMessage = self.tr('Energy Model is unavailable in incompressible Multiphase model.\n'
                                                 'Select Compressible flow type to enable Energy with multiphase.')
 
        if GeneralDB.isCompressible() and GeneralDB.isDensityBased():
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included for density-based compressible solver (shockFluid).')
        elif DPMModelManager.isModelOn() and DPMModelManager.particleType() in (DPMParticleType.DROPLET, DPMParticleType.COMBUSTING):
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included when DPM Model is active.')
        elif RegionDB.isMultiRegion():
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included in Multi-region mode.')
        elif ModelsDB.isRadiationModelOn():
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included when Radiation is active.')
        elif SpeciesCombustionModelDB.getWorkflowType() != 'off':
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included when Species Transport or Combustion is active.')
 
        self._connectSignalsSlots()
 
        self._load()
        self._setupEnergyFvModelEditors()

    def _setupEnergyFvModelEditors(self):
        # GAP-V04-2/13: energy-equation fvModels, the same group as the other fvModels
        from .fvmodel_editor import FvModelEditor, editor_specs
        specs = editor_specs()
        self._buoyancyEnergyEditor = FvModelEditor(
            self.tr('Buoyancy Energy (buoyancyEnergy)'), 'buoyancy_energy',
            'buoyancyEnergy', specs['buoyancy_energy'], self)
        self._viscousHeatingEditor = FvModelEditor(
            self.tr('Viscous Heating (viscousHeating)'), 'viscous_heating',
            'viscousHeating', specs['viscous_heating'], self)
        self._ui.verticalLayout_2.insertWidget(1, self._buoyancyEnergyEditor)
        self._ui.verticalLayout_2.insertWidget(2, self._viscousHeatingEditor)
        # GAP-V04-7: heat exchange with an ambient temperature (heatTransfer.C:53-68)
        self._heatTransferEditor = FvModelEditor(
            self.tr('Heat Transfer to Ambient (heatTransfer)'), 'heat_transfer',
            'heatTransfer', specs['heat_transfer'], self)
        self._ui.verticalLayout_2.insertWidget(3, self._heatTransferEditor)
 
    @qasync.asyncSlot()
    async def accept(self):
        from foamflow.commands import CommandError, session
        from .fvmodel_editor import editor_values
        try:  # models.energy.save: the switch and the three energy fvModels, one transaction
            session().call('models.energy.save', {'energy': self._ui.include.isChecked(),
                'buoyancy_energy': editor_values(self._buoyancyEnergyEditor),  # GAP-V04-2
                'viscous_heating': editor_values(self._viscousHeatingEditor),  # GAP-V04-13
                'heat_transfer': editor_values(self._heatTransferEditor)})  # GAP-V04-7
        except CommandError as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr("Failed to persist energy model: {0}").format(e.cause or e))
            return
        super().accept()
 
        if not self._ui.include.isChecked():
            await AsyncMessageBox().information(
                self, self.tr('Warning'),
                self.tr('Available material properties or specifications might have changed. '
                        'Please confirm the property values before continuing.'))

    def _connectSignalsSlots(self):
        if self._includeDeniedMessage is not None:
            self._ui.include.clicked.connect(self._denyInclude)

        if self._notIncludeDeniedMessage is not None:
            self._ui.notInclude.clicked.connect(self._denyNotInclude)

    def _load(self):
        if ModelsDB.isEnergyModelOn():
            self._ui.include.setChecked(True)
        else:
            self._ui.notInclude.setChecked(True)

    @qasync.asyncSlot()
    async def _denyInclude(self):
        self._ui.notInclude.setChecked(True)
        await AsyncMessageBox().information(self, self.tr('Input Error'), self._includeDeniedMessage)

    @qasync.asyncSlot()
    async def _denyNotInclude(self):
        self._ui.include.setChecked(True)
        await AsyncMessageBox().information(self, self.tr('Input Error'), self._notIncludeDeniedMessage)


# T8-S2 (owner decision 2026-11-23): on compressibleVoF / compressibleMultiphaseVoF
# the "Not include" choice is shown disabled, with the stated reason as the tooltip
# of both choices; it is not hidden. The reason is models.energy's (one code path).
_connectSignalsSlots_before_energy_off_rule = EnergyDialog._connectSignalsSlots


def _connectSignalsSlotsWithEnergyOffRule(self):
    _connectSignalsSlots_before_energy_off_rule(self)
    from foamflow.commands.models.energy import energy_off_denied_message
    self._energyOffDeniedMessage = energy_off_denied_message()
    if self._energyOffDeniedMessage:
        self._ui.notInclude.setEnabled(False)
        self._ui.notInclude.setToolTip(self._energyOffDeniedMessage)
        self._ui.include.setToolTip(self._energyOffDeniedMessage)


EnergyDialog._connectSignalsSlots = _connectSignalsSlotsWithEnergyOffRule


# GW.6 models/03_energy (owner yes 2026-12-07; decision hybrid, base gemini + codex):
# progressive disclosure. The optional energy sources show only while "Include" is chosen;
# each fvModel box shows only its Enable check box until it is ticked (hidden, not greyed);
# heat transfer to ambient is split into Where / Ambient & exchange area / Heat-transfer
# coefficient (only the chosen coefficient model's rows) with Semi-implicit in a collapsed
# Advanced section. Regrouping moves the controls; objectNames, fields and the save path
# (models.energy.save on editor_values, which never reads visibility) are unchanged.
_HT_GROUPS = (
    ('htWhereGroup', 'Where', ('cellZone', 'phase', 'TName')),
    ('htAmbientGroup', 'Ambient && exchange area', ('Ta', 'Av', 'AoV')),
    ('htCoefficientGroup', 'Heat-transfer coefficient',
     ('heatTransferCoefficientModel', 'htc', 'htcFunc', 'htcA', 'htcB', 'htcC', 'htcL', 'htcPr', 'htcU')),
)
# view captions and units (the FieldSpec labels stay: they name the field in refusals)
_HT_CAPTIONS = {
    'cellZone': ('Cell zone', ''), 'phase': ('Phase (blank = none)', ''),
    'TName': ('Temperature field (blank = T)', ''),
    'Ta': ('Ambient temperature Ta', 'K'), 'Av': ('Av, area per unit volume', '1/m'),
    'AoV': ('AoV (used when Av is blank)', '1/m'),
    'heatTransferCoefficientModel': ('Model', ''), 'htc': ('htc', 'W/(m2 K)'),
    'htcFunc': ('htcFunc (Function1 of |U|)', ''), 'htcU': ('U field (blank = U)', ''),
    'htcA': ('a', ''), 'htcB': ('b', ''), 'htcC': ('c', ''), 'htcL': ('L', 'm'), 'htcPr': ('Pr', ''),
    'semiImplicit': ('Semi-implicit source', ''),
}
# DF-01: no invented Ta / Av / htc; the placeholder states the meaning (no tutorial sets this model)
_HT_PLACEHOLDERS = {
    'Ta': 'ambient temperature, K (required)',
    'Av': 'area per unit volume, 1/m (Av or AoV required)',
    'AoV': 'used when Av is blank, 1/m',
    'htc': 'heat-transfer coefficient, W/(m2 K) (required)',
}
# heatTransferCoefficientModel -> the rows it reads (constant.C:62, function1.C:52-66, variable.C:54-60)
HT_COEFFICIENT_ROWS = {
    'constant': ('htc',),
    'function1': ('htcFunc', 'htcU'),
    'variable': ('htcA', 'htcB', 'htcC', 'htcL', 'htcPr', 'htcU'),
}


def _revealOnEnable(editor):
    """The box shows only its Enable check box until it is ticked."""
    editor.form_host.setVisible(editor.enable.isChecked())
    editor.enable.toggled.connect(editor.form_host.setVisible)


def _regroupHeatTransfer(editor):
    from PySide6.QtWidgets import QFormLayout, QGroupBox, QHBoxLayout, QLabel, QWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    form = editor.form
    while form.rowCount():
        taken = form.takeRow(0)
        label = taken.labelItem.widget() if taken.labelItem else None
        if label is not None:
            label.hide()
            label.setParent(None)
            label.deleteLater()
    editor.captions = {}
    editor.rowHosts = {}

    def addTo(layout, key):
        control = editor.controls[key]
        caption, unit = _HT_CAPTIONS.get(key, (key, ''))
        label = QLabel(editor.tr(caption), editor)
        label.setWordWrap(True)
        if key in _HT_PLACEHOLDERS and hasattr(control, 'setPlaceholderText'):
            control.setPlaceholderText(editor.tr(_HT_PLACEHOLDERS[key]))
        if unit:
            host = QWidget(editor)
            h = QHBoxLayout(host)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(control, 1)
            h.addWidget(QLabel(unit, host))
            layout.addRow(label, host)
            editor.rowHosts[key] = host
        else:
            layout.addRow(label, control)
            editor.rowHosts[key] = control
        editor.captions[key] = label

    for name, title, keys in _HT_GROUPS:
        box = QGroupBox(editor.tr(title), editor.form_host)
        box.setObjectName(name)
        layout = QFormLayout(box)
        for key in keys:
            addTo(layout, key)
        form.addRow(box)
    advanced = CollapsibleGroup(editor.tr('Advanced'), 'htAdvanced', editor.form_host)
    body = QWidget(advanced.body())
    layout = QFormLayout(body)
    addTo(layout, 'semiImplicit')
    advanced.setBodyWidget(body)
    form.addRow(advanced)
    editor.advanced = advanced

    combo = editor.controls['heatTransferCoefficientModel']

    def showCoefficientRows(*_):
        wanted = set(HT_COEFFICIENT_ROWS.get(combo.currentData(), ()))
        for key in ('htc', 'htcFunc', 'htcU', 'htcA', 'htcB', 'htcC', 'htcL', 'htcPr'):
            visible = key in wanted
            editor.rowHosts[key].setVisible(visible)
            editor.captions[key].setVisible(visible)

    combo.currentIndexChanged.connect(showCoefficientRows)
    showCoefficientRows()
    editor.showCoefficientRows = showCoefficientRows


_setupEnergyFvModelEditors_before_gw6 = EnergyDialog._setupEnergyFvModelEditors


def _setupEnergyFvModelEditorsGW6(self):
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    _setupEnergyFvModelEditors_before_gw6(self)
    layout = self._ui.verticalLayout_2
    self._energySources = QWidget(self)
    self._energySources.setObjectName('energySources')
    sources = QVBoxLayout(self._energySources)
    sources.setContentsMargins(0, 0, 0, 0)
    for editor in (self._buoyancyEnergyEditor, self._viscousHeatingEditor, self._heatTransferEditor):
        layout.removeWidget(editor)
        sources.addWidget(editor)
    layout.insertWidget(1, self._energySources)
    _regroupHeatTransfer(self._heatTransferEditor)
    for editor in (self._buoyancyEnergyEditor, self._viscousHeatingEditor, self._heatTransferEditor):
        _revealOnEnable(editor)
    # the optional energy sources show only while the energy equation is included (codex)
    self._energySources.setVisible(self._ui.include.isChecked())
    self._ui.include.toggled.connect(self._energySources.setVisible)
    self._ui.buttonBox.button(self._ui.buttonBox.StandardButton.Ok).setDefault(True)


EnergyDialog._setupEnergyFvModelEditors = _setupEnergyFvModelEditorsGW6

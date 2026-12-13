# -*- coding: utf-8 -*-
"""R2-fix5 GBCS: GUI for the optional `<boundary>/thermalExtras` group.

Covers BFS-004 / MA-035 (externalTemperature relaxation, power Q, q ramp, qr,
multiphase type), MA-042 / BFS-003 (coupledTemperature qs / Qs, multiphase type)
and BFS-010 / BFS-011 (semi-permeable membrane). Every control starts at the v13
default, and a default is not written to the case. The writer side is
`foamflow.openfoam.boundary_conditions.gbcs_thermal`.
"""
from PySide6.QtWidgets import QCheckBox, QFormLayout, QGroupBox, QLineEdit

from foamflow.commands.boundary import _bsteps, thermal_extras as _rules

# leaf -> default (the rule's tables: commands/boundary/thermal_extras.py); checkboxes default 'false'
_TEXT = _rules.TEXT
_CHECK = _rules.CHECK

# FA-RC2-8: solidRadiation takes the emissivity through the patch mapper
# (radiationCoupledBase.C:120-124), so a plain wall does not offer it.
PLAIN_WALL_EXTRAS = tuple(leaf for leaf, _ in _TEXT) + tuple(
    leaf for leaf in _CHECK if leaf != 'solidRadiationEmissivity')

_LABELS = {
    'externalRelaxation': 'External-temperature relaxation (default 1)',
    'heatFluxRampStart': 'Heat-flux ramp start [s]',
    'heatFluxRampDuration': 'Heat-flux ramp duration [s] (0 = no ramp)',
    'heatPower': 'Total heat power Q [W] (empty = use q)',
    'externalQr': 'Radiative flux field qr (empty = none)',
    'externalQrRelaxation': 'qr relaxation (default 1)',
    'coupledQs': 'Coupled interface heat flux qs [W/m2] (empty = none)',
    'coupledQ': 'Coupled interface heat power Qs [W] (empty = none)',
    'membraneNeighbourPatch': 'Membrane neighbour patch',
    'membraneC': 'Membrane transfer coefficient c',
    'membraneProperty': 'Membrane property',
}
_CHECK_LABELS = {
    'multiphaseTemperature': 'Multiphase (per-phase) temperature BC',
    'solidRadiationEmissivity': 'Radiation emissivity from the neighbouring solid (solidRadiation)',
    'freestreamSupersonic': 'Free-stream pressure supersonic switch',
    'membraneEnabled': 'Semi-permeable membrane patch',
}

# FA-RF3-4: the leaves a plain wall's writers read (externalTemperature extras,
# multiphase type, membrane); coupledQs/coupledQ, solidRadiation and the free-stream
# switch are read only on thermoCoupledWall / radiation-coupled / freeStream patches.
WALL_LEAVES = ('externalRelaxation', 'heatFluxRampStart', 'heatFluxRampDuration', 'heatPower',
               'externalQr', 'externalQrRelaxation', 'multiphaseTemperature', 'membraneEnabled',
               'membraneNeighbourPatch', 'membraneC', 'membraneProperty')
_MEMBRANE = ('membraneEnabled', 'membraneNeighbourPatch', 'membraneC', 'membraneProperty')


class ThermalExtrasWidget(QGroupBox):
    def __init__(self, parent=None, coupled=False, leaves=None):
        super().__init__('Advanced thermal options (v13)', parent)
        self.setObjectName('thermalExtras')
        form = QFormLayout(self)
        self._edits = {}
        self._checks = {}
        for leaf in _CHECK:
            if leaves is not None and leaf not in leaves:
                continue
            cb = QCheckBox(self)
            cb.setObjectName(leaf)
            self._checks[leaf] = cb
            form.addRow(self.tr(_CHECK_LABELS[leaf]), cb)
        for leaf, default in _TEXT:
            if coupled and not leaf.startswith(('coupled', 'membrane')):
                continue
            if leaves is not None and leaf not in leaves:
                continue
            e = QLineEdit(default, self)
            e.setObjectName(leaf)
            self._edits[leaf] = e
            form.addRow(self.tr(_LABELS[leaf]), e)

    def load(self, db, bxpath):
        base = bxpath + '/thermalExtras/'
        for leaf, e in self._edits.items():
            default = dict(_TEXT)[leaf]
            e.setText(db.getValue(base + leaf) if db.exists(base + leaf) else default)
        for leaf, cb in self._checks.items():
            cb.setChecked(db.exists(base + leaf) and db.getValue(base + leaf) == 'true')
        self._offerOnlyWhatIsWritten(bxpath)

    def values(self) -> dict:
        """{leaf: text} of the form, edits then checks (the rule's order)."""
        values = {leaf: e.text().strip() for leaf, e in self._edits.items()}
        values.update({leaf: 'true' if cb.isChecked() else 'false' for leaf, cb in self._checks.items()})
        return values

    def save(self, db, bxpath):
        """Write non-default values; an existing leaf is always updated (rule
        ``thermal_extras.steps``, applied in the host's transaction)."""
        _bsteps.apply_to_db(db, _rules.steps(db, bxpath, self.values()))

    def _offerOnlyWhatIsWritten(self, bxpath):
        """FA-RF3-2 / FA-RF3-5: the multiphase type exists only in the multiphaseEuler
        library, and a membrane needs multicomponent thermo (src/specieTransfer). A hidden
        tick saves as false, so a stale value is dropped on the next save."""
        from foamflow.coredb import coredb; from foamflow.openfoam.boundary_conditions import gbcs_thermal
        hide = set()
        if not gbcs_thermal.multiphase_euler(coredb.CoreDB().getValue(bxpath + '/../../name')):
            hide.add('multiphaseTemperature')
        if not gbcs_thermal.region_has_species(gbcs_thermal._bcid(bxpath)):
            hide.update(_MEMBRANE)
        form = self.layout()
        for leaf in hide:
            w = self._checks.get(leaf) or self._edits.get(leaf)
            if w is not None:
                label = form.labelForField(w)
                if label is not None:
                    label.hide()
                w.hide()
                if leaf in self._checks:
                    w.setChecked(False)


# ------------------------------------------------- GW.6 B3 (widget audit out_D2 bc/19_wall, owner approved
# 2026-12-07; module tail): the external-temperature qr relaxation says how it differs from the Radiation group's
# 'Radiative flux relaxation' (the radiation model's own); the label only, the leaf and default are unchanged.
_LABELS['externalQrRelaxation'] = 'qr relaxation of the qr field above (default 1)'

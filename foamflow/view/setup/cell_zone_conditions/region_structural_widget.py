#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FF-0769: the region type of a solid region in a multi-region case.

foamMultiRun loads one module per region (regionSolvers.C:118,155), so a solid region runs either `solid` or
`solidDisplacement` (a "structural solid"). The choice sits on the region's material panel in Cell Zone
Conditions and is shown only for a solid region of a multi-region case (never for a fluid or film region).
Choosing the structural solid shows the region's Thermal stress and Plane stress boxes.

One code path: the panel reads models.structural_region.get and writes models.structural_region.save, the
operations an API client calls (commands/models/structural_region.py). No value is invented: v13 reads
thermalStress and planeStress with no default, so a region that was never set shows the values seeded from the
single-region store (the plateHole values) and says so.
"""

from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox, QCheckBox, QLabel, QWidget, QVBoxLayout

THERMAL = 'thermal'
STRUCTURAL = 'structural'

#: analysis_type -> (label, module); the labels are region_solver_rule.MODULE_LABELS'.
_ITEMS = ((THERMAL, 'Solid (solid)'), (STRUCTURAL, 'Structural solid (solidDisplacement)'))


def _call(op_id, params):
    from foamflow.commands import session
    return session().call(op_id, params)


class RegionStructuralWidget(QGroupBox):
    """Region type combo plus the structural region's Thermal stress / Plane stress boxes."""

    def __init__(self, rname, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr('Region Type'))
        self.setObjectName('regionTypeGroup')
        self._rname = rname
        self._row = None

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self._type = QComboBox(self)
        self._type.setObjectName('regionType')
        self._type.setToolTip(self.tr(
            'The OpenFOAM module this solid region runs. Solid (solid) solves heat conduction; Structural solid '
            '(solidDisplacement) solves the displacement D, and with Thermal stress on also the temperature.'))
        form.addRow(self.tr('Type'), self._type)

        self._settings = QWidget(self)
        self._settings.setObjectName('regionStructuralSettings')
        sl = QVBoxLayout(self._settings)
        sl.setContentsMargins(0, 0, 0, 0)
        self._thermalStress = QCheckBox(self.tr('Thermal stress'), self._settings)
        self._thermalStress.setObjectName('regionThermalStress')
        self._thermalStress.setToolTip(self.tr(
            'thermalStress (physicalProperties): the region solves its energy equation and the temperature loads '
            'the displacement. Off: the temperature of the region is not solved.'))
        self._planeStress = QCheckBox(self.tr('Plane stress'), self._settings)
        self._planeStress.setObjectName('regionPlaneStress')
        self._planeStress.setToolTip(self.tr(
            'planeStress (physicalProperties): a thin 2-D plate (plane stress) instead of plane strain.'))
        sl.addWidget(self._thermalStress)
        sl.addWidget(self._planeStress)
        self._seeded = QLabel(self._settings)
        self._seeded.setObjectName('regionStructuralSeeded')
        self._seeded.setWordWrap(True)
        self._seeded.setText(self.tr(
            'Not set for this region yet: Thermal stress and Plane stress show the plateHole values. '
            'OpenFOAM 13 has no default for them, so both are always written.'))
        sl.addWidget(self._seeded)
        layout.addWidget(self._settings)

        self._notices = QLabel(self)
        self._notices.setObjectName('regionStructuralNotices')
        self._notices.setWordWrap(True)
        layout.addWidget(self._notices)

        self._type.currentIndexChanged.connect(self._typeChanged)
        self._fillTypes((THERMAL, STRUCTURAL))
        self._typeChanged()

    # ---- state ---------------------------------------------------------------------------------------------
    def _fillTypes(self, offered):
        current = self._type.currentData()
        self._type.blockSignals(True)
        self._type.clear()
        for value, label in _ITEMS:
            if value in offered:
                self._type.addItem(self.tr(label), value)
        index = self._type.findData(current)
        self._type.setCurrentIndex(index if index >= 0 else 0)
        self._type.blockSignals(False)

    def _typeChanged(self, *_):
        self._settings.setVisible(self._type.currentData() == STRUCTURAL)

    def load(self):
        """Read the region's row through models.structural_region.get."""
        row = _call('models.structural_region.get', {'region': self._rname})
        self._row = row
        offered = row.get('offered') or (THERMAL, STRUCTURAL)
        self._fillTypes(tuple(offered) if THERMAL in offered else (THERMAL,) + tuple(offered))
        index = self._type.findData(row.get('analysis_type') or THERMAL)
        self._type.setCurrentIndex(index if index >= 0 else 0)
        self._thermalStress.setChecked(bool(row.get('thermal_stress')))
        self._planeStress.setChecked(bool(row.get('plane_stress')))
        self._seeded.setVisible(bool(row.get('seeded_from_case')))
        self.setNotices(row.get('notices') or [])
        self._typeChanged()

    def setNotices(self, notices):
        self._notices.setText('\n'.join(notices))
        self._notices.setVisible(bool(notices))

    def analysisType(self):
        return self._type.currentData()

    def saveParams(self):
        """The params of models.structural_region.save, or None when nothing would change."""
        analysis = self._type.currentData()
        params = {'region': self._rname, 'analysis_type': analysis}
        if analysis == STRUCTURAL:
            params['thermal_stress'] = self._thermalStress.isChecked()
            params['plane_stress'] = self._planeStress.isChecked()
        row = self._row or {}
        if analysis == THERMAL:
            # a region never made structural keeps no element (the store stays as it was)
            if row.get('analysis_type', THERMAL) == THERMAL:
                return None
            return params
        if (row.get('analysis_type') == STRUCTURAL and not row.get('seeded_from_case')
                and bool(row.get('thermal_stress')) == params['thermal_stress']
                and bool(row.get('plane_stress')) == params['plane_stress']):
            return None
        return params

    def save(self):
        """Write through models.structural_region.save; returns its notices ([] when nothing was sent)."""
        params = self.saveParams()
        if params is None:
            return []
        result = _call('models.structural_region.save', params) or {}
        return list(result.get('notices') or [])


# ---- GW.6 lane A (cellzones/05_region_structural_structural, owner-approved widget decision 2026-12-07) -----------
# Thermal stress and Plane stress sit indented under the Type row they depend on; the note says in plain words why
# both are written (no tutorial name) and is drawn muted, with the notices line after it. Only the note's text,
# the indent and its look change: objectNames, load / saveParams / save and the visibility rule (shown for the
# structural solid) are as before. Appended so no cited line moves.
_gw6_region_structural_init_before = RegionStructuralWidget.__init__


def _gw6RegionStructuralInit(self, rname, parent=None):
    _gw6_region_structural_init_before(self, rname, parent)
    from foamflow.view.theming.live import setRole
    self._settings.layout().setContentsMargins(24, 0, 0, 0)
    self._seeded.setText(self.tr(
        'Not set for this region yet: the boxes show the values FoamFlow will write. '
        'OpenFOAM 13 has no default for them, so both are always written.'))
    setRole(self._seeded, 'hint')


_gw6RegionStructuralInit.__wrapped__ = _gw6_region_structural_init_before
RegionStructuralWidget.__init__ = _gw6RegionStructuralInit

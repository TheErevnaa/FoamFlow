#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D9 FA-RF2-3 / FA-A74-3: the "per phase" block of a multiphaseEuler inlet.

OpenFOAM 13 solves one U per phase, so a velocity inlet takes one velocity per
phase (U.<phase>) and a flow-rate inlet one rate per phase, which the writer
divides by the phase fraction (`alpha alpha.<phase>`,
flowRateInletVelocityFvPatchVectorField.C:152, :325-330). Built only on
multiphaseEuler. A phase with no volume fraction at the inlet does not enter,
so its row is disabled while the fraction is 0.

Rows that were never saved open on the values the case wrote before: the phase
initial velocity, and the phase's share (inlet fraction x shared rate) of the
shared rate, which gives the same inlet velocity once divided by the fraction.
"""
import logging

from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit, QLabel, QWidget, QHBoxLayout

from foamflow_core.pfloat import PFloat

from foamflow.base.boundary.flow_rate_port import FlowRateSpecification
from foamflow.base.xml_helper import Vector
from foamflow.commands.boundary import _bsteps, inlet_groups as _inlet
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.v13 import euler_phase_inlets
from foamflow.view.widgets.vector_widget import VectorWidget

logger = logging.getLogger(__name__)

_RATE_UNITS = {
    FlowRateSpecification.VOLUME_FLOW_RATE: 'm³/s',
    FlowRateSpecification.MASS_FLOW_RATE: 'kg/s',
    FlowRateSpecification.MEAN_VELOCITY: 'm/s',
}
_SHARED_LEAF = {
    FlowRateSpecification.VOLUME_FLOW_RATE: 'volumeFlowRate',
    FlowRateSpecification.MASS_FLOW_RATE: 'massFlowRate',
    FlowRateSpecification.MEAN_VELOCITY: 'meanVelocity',
}


class PhaseInletWidget(QGroupBox):
    def __init__(self, bcid, relative):
        super().__init__()
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)
        self._relative = relative
        self._velocity = relative == euler_phase_inlets.VELOCITY_INLET
        self._rname = BoundaryDB.getBoundaryRegion(bcid)
        self._on = ModelsDB.anyEulerEulerRegion()
        self._rows = {}      # mid -> VectorWidget | QLineEdit
        self._labels = {}    # mid -> label text
        self._units = []
        self._primary = None

        self.setObjectName('phaseInletGroup')
        self.setTitle(self.tr('Inlet Velocity per Phase') if self._velocity
                      else self.tr('Flow Rate per Phase'))
        if not self._on:
            return

        layout = QFormLayout(self)
        self._primary = str(RegionDB.getMaterial(self._rname))
        for mid in [self._primary] + [str(m) for m in RegionDB.getSecondaryMaterials(self._rname)]:
            name = MaterialDB.getOpenfoamName(mid)
            label = f'{MaterialDB.getName(mid)} (U.{name})'
            self._labels[mid] = MaterialDB.getName(mid)
            if self._velocity:
                editor = VectorWidget(self)
                editor.setObjectName(f'phaseInletVelocity_{mid}')
                layout.addRow(self.tr('{0} [m/s]').format(label), editor)
            else:
                editor = QLineEdit('0')
                editor.setObjectName(f'phaseInletFlowRate_{mid}')
                unit = QLabel()
                self._units.append(unit)
                holder = QWidget(self)
                hl = QHBoxLayout(holder)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.addWidget(editor)
                hl.addWidget(unit)
                layout.addRow(label, holder)
            self._rows[mid] = editor
        self.setToolTip(self.tr(
            'Each phase enters with its own value. A phase whose volume fraction at '
            'this inlet is 0 does not enter.') if self._velocity else self.tr(
            'Each phase enters at its own rate, divided by its volume fraction at this '
            'inlet (alpha.<phase>). A phase whose fraction is 0 does not enter.'))

    def on(self):
        return self._on

    # -- loading -----------------------------------------------------------

    def _phaseInitialVelocity(self, mid):
        from foamflow.coredb.initialization_db import InitializationDB
        try:
            override = InitializationDB.getVectorFields(self._rname, None).get(
                f'U.{MaterialDB.getOpenfoamName(mid)}')
        except Exception:
            logger.debug('no per-phase U init override', exc_info=True)
            override = None
        if override is not None:
            return override
        return coredb.CoreDB().getVector(InitializationDB.getXPath(self._rname) + '/initialValues/velocity')

    def load(self):
        if not self._on:
            return
        db = coredb.CoreDB()
        for mid, editor in self._rows.items():
            if self._velocity:
                v = euler_phase_inlets.stored_velocity(db, self._xpath, mid)
                if v is None:
                    v = self._phaseInitialVelocity(mid)
                editor.setVector(Vector(*(PFloat(str(c)) for c in v)))
            else:
                rate = euler_phase_inlets.stored_flow_rate(db, self._xpath, mid)
                if rate is None:
                    rate = self._sharedShare(db, mid)
                editor.setText(rate)

    def _sharedShare(self, db, mid):
        try:
            spec = FlowRateSpecification(db.getValue(self._xpath + '/flowRateInlet/flowRate/specification'))
            shared = float(db.getValue(self._xpath + '/flowRateInlet/flowRate/' + _SHARED_LEAF[spec]))
        except (LookupError, ValueError, KeyError):
            return '0'
        fraction = euler_phase_inlets.inlet_fraction(db, self._xpath, mid, mid == self._primary)
        return '%g' % (max(fraction, 0.0) * shared)

    # -- live state ----------------------------------------------------------

    def setSpecification(self, spec):
        for unit in self._units:
            unit.setText(_RATE_UNITS.get(spec, ''))

    def bindFractions(self, volumeFractionWidget):
        """Disable the row of a phase that has no volume fraction at this inlet."""
        self._fractionWidget = volumeFractionWidget
        if not self._on:
            return
        for row in getattr(volumeFractionWidget, '_fractions', {}).values():
            row._value.textChanged.connect(self._updateEntering)
        self._updateEntering()

    def _fractions(self):
        out = {}
        for mid, row in getattr(getattr(self, '_fractionWidget', None), '_fractions', {}).items():
            try:
                out[str(mid)] = float(row.value)
            except (TypeError, ValueError):
                out[str(mid)] = 0.0
        return out

    def _fraction(self, mid, fractions):
        if mid == self._primary:
            return 1.0 - sum(v for k, v in fractions.items() if k != mid)
        return fractions.get(mid, 0.0)

    def _updateEntering(self, *_):
        fractions = self._fractions()
        for mid, editor in self._rows.items():
            editor.setEnabled(self._fraction(mid, fractions) > euler_phase_inlets.EPS)

    # -- saving ----------------------------------------------------------------

    def _values(self):
        values = {}
        for mid, editor in self._rows.items():
            name = self._labels[mid]
            if self._velocity:
                v = editor.vector(self.tr('Inlet velocity of {0}').format(name))
                values[mid] = [float(v.x), float(v.y), float(v.z)]
            else:
                values[mid] = str(PFloat(editor.text(), self.tr('Flow rate of {0}').format(name)))
        return values

    def validate(self) -> (bool, str):
        if not self._on:
            return True, ''
        try:
            values = self._values()
        except ValueError as e:
            return False, str(e)
        if not self._velocity:
            fractions = self._fractions()
            for mid, rate in values.items():
                if self._fraction(mid, fractions) <= euler_phase_inlets.EPS and float(rate) != 0.0:
                    return False, self.tr(
                        'The volume fraction of {0} at this inlet is 0, so it does not enter: '
                        'its flow rate must be 0.').format(self._labels[mid])
        return True, ''

    def appendToWriter(self, db):
        """Write the rows. ``db`` is an open CoreDB transaction."""
        if not self._on:
            return True
        _bsteps.apply_to_db(db, self.steps(db))
        return True

    def steps(self, db):
        """The steps of the rows: the rules of group phase_inlets (commands/boundary/
        inlet_groups.py; euler_phase_inlets.write_rows). None on: no steps."""
        if not self._on:
            return []
        return _inlet.steps(db, self._xpath, self._relative, self._values())

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A number-conversion refusal names the field, says why and what to enter, as the operation answers
# it (commands/boundary/numbers.py): this module's checks use the family's PFloat (range texts unchanged).
from foamflow.commands.boundary.numbers import PFloat  # noqa: E402,F811

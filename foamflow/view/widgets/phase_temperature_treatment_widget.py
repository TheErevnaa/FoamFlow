#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox

from foamflow.commands.inputs import _steps, phase_temperature as rules
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.material_db import MaterialDB


logger = logging.getLogger(__name__)


class PhaseTemperatureTreatmentWidget(QGroupBox):
    """Outlet temperature treatment, per phase.

    The patch-level Temperature switch applies to every phase at once, and the
    multiphaseEuler tutorials do not: bed and boilingBed extrapolate their
    stationary solid while clamping gas and liquid on the SAME outlet, and
    fluidisedBedLaminar extrapolates its particles while clamping the air. No
    property of the phase predicts which — LBend's `solids` and
    fluidisedBedLaminar's `particles` are both plain purePhaseModels yet take
    opposite treatments — so each phase says for itself.

    Blank leaves a phase on the patch-level treatment, which is what every
    existing project has.
    """

    RELATIVE_XPATH = rules.RELATIVE_XPATH

    def __init__(self, rname, xpath):
        super().__init__(self.tr('Outlet Temperature by Phase'))

        self._rname = rname
        self._xpath = xpath
        self._combos = {}

        # FF-P006 b9-2 F3: only multiphaseEuler reads the per-phase treatment
        # (t.py _phaseTemperatureTreatment). On VoF it was shown and ignored.
        multiphase = ModelsDB.anyMultiphaseRegion()
        energy = multiphase and ModelsDB.isEnergyModelOn()
        euler = energy and self._isMultiphaseEuler(self._rname)
        self._on = rules.applies({'multiphase': multiphase, 'energy': energy, 'euler': euler,
                                  'phases': self._phaseMids() if euler else []}) is None
        self.setObjectName('phaseTemperatureTreatment')

        if self._on:
            layout = QFormLayout(self)
            for mid in self._phaseMids():
                combo = QComboBox()
                combo.setObjectName(f'phaseTemperature_{MaterialDB.getName(mid)}')
                combo.addItem(self.tr('Follow the patch setting'), '')
                combo.addItem(self.tr('Backflow value (inletOutlet)'), 'inletOutlet')
                combo.addItem(self.tr('Zero gradient'), 'zeroGradient')
                layout.addRow(MaterialDB.getName(mid), combo)
                self._combos[mid] = combo
            self.setToolTip(self.tr(
                'Each phase can take its own temperature treatment at this '
                'outlet. Leave a phase on the patch setting unless the case '
                'genuinely needs it to differ.'))

    @staticmethod
    def _isMultiphaseEuler(rname=None):
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        return is_multiphase_euler(rname=rname)

    def _phaseMids(self):
        return rules.phase_mids(self._rname)

    def on(self):
        return self._on

    def load(self):
        if not self._on:
            return
        stored = rules.read(coredb.CoreDB(), self._xpath, self._combos)
        for mid, combo in self._combos.items():
            index = combo.findData(stored[mid])
            combo.setCurrentIndex(max(index, 0))

    def appendToWriter(self, db):
        """Write each phase's choice. `db` is an open CoreDB transaction."""
        if not self._on:
            return True
        choices = {mid: combo.currentData() or '' for mid, combo in self._combos.items()}
        _steps.apply_to_db(db, rules.plan(self._xpath, choices, rules.stored_state(db, self._xpath, self._combos)))
        return True


# R-SOL (one code path, 2026-11-18): the choices store through 'inputs.phase_temperature.set', in
# the caller's open transaction; the former body is appendToWriterLocal.
def _PhaseTemperatureTreatmentWidget_appendToWriter_routed(self, db):
    """'inputs.phase_temperature.set' through the session (nested in the dialog's transaction)."""
    from foamflow.view.widgets import input_route
    target = input_route.target_of(self._xpath)
    if not self._on or target is None or target['kind'] != 'boundary' or not input_route.project_open() \
            or db is not coredb.CoreDB():
        return self.appendToWriterLocal(db)
    from foamflow.commands import session
    choices = {str(mid): combo.currentData() or '' for mid, combo in self._combos.items()}
    session().call('inputs.phase_temperature.set', {'target': target, 'values': choices})
    return True


PhaseTemperatureTreatmentWidget.appendToWriterLocal = PhaseTemperatureTreatmentWidget.appendToWriter
PhaseTemperatureTreatmentWidget.appendToWriter = _PhaseTemperatureTreatmentWidget_appendToWriter_routed


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# On a dialog's writer (the pressure outlet's GroupWriter) the choices queue as the
# 'inputs.phase_temperature.set' call, as the fractions, scalars and species widgets queue theirs:
# the routed dialog reads them back as boundary.fields.set's phase_temperature group. A transaction
# keeps the call above.
_appendToWriter_before_queue = PhaseTemperatureTreatmentWidget.appendToWriter


def _PhaseTemperatureTreatmentWidget_appendToWriter_routed(self, db):      # noqa: F811 - the slot keeps its routed name
    from foamflow.view.widgets import input_route
    if not self._on:
        return True                                     # nothing to store, as the former body
    target = input_route.target_of(self._xpath)
    if target is not None and target['kind'] == 'boundary' and input_route.can_queue(db):
        choices = {str(mid): combo.currentData() or '' for mid, combo in self._combos.items()}
        input_route.queue(db, 'inputs.phase_temperature.set', {'target': target, 'values': choices})
        return True
    return _appendToWriter_before_queue(self, db)


_PhaseTemperatureTreatmentWidget_appendToWriter_routed.__wrapped__ = _appendToWriter_before_queue
PhaseTemperatureTreatmentWidget.appendToWriter = _PhaseTemperatureTreatmentWidget_appendToWriter_routed


# The former body on a dialog's writer (not a transaction): its steps run as one queued function in
# the writer's transaction, so a GroupWriter sees a store write, not an inputs call, and its dialog
# keeps the former path whole.
_appendToWriterLocal_on_a_transaction = PhaseTemperatureTreatmentWidget.appendToWriterLocal


def _appendToWriterLocal_any(self, db):
    from foamflow.coredb.coredb_writer import CoreDBWriter
    from foamflow.view.widgets import input_route
    if isinstance(db, CoreDBWriter) and self._on:
        input_route.queue_function(db, lambda db=None: _appendToWriterLocal_on_a_transaction(self, db),
                                   'phaseTemperatureTreatment')
        return True
    return _appendToWriterLocal_on_a_transaction(self, db)


_appendToWriterLocal_any.__wrapped__ = _appendToWriterLocal_on_a_transaction
PhaseTemperatureTreatmentWidget.appendToWriterLocal = _appendToWriterLocal_any

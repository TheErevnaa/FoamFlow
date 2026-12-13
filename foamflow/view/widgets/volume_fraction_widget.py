#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit

from foamflow.commands.inputs import _steps, volume_fractions as rules
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow_core.pfloat import PFloat


MIN_FRACTION = 0.0
MAX_FRACTION = 1.0
DECIMAL_PRECISION = 1000  # Default value for QDoubleValidator


class FractionRow:

    def __init__(self, layout, mid):
        self._label = MaterialDB.getName(mid)
        self._value = QLineEdit('0')
        self._value.setObjectName(f'volumeFraction_{mid}_value')
        self._value.setValidator(QDoubleValidator(MIN_FRACTION, MAX_FRACTION, DECIMAL_PRECISION))
        layout.addRow(self._label, self._value)

    @property
    def label(self):
        return self._label

    @property
    def value(self):
        return self._value.text()

    @value.setter
    def value(self, value):
        self._value.setText(value)


class VolumeFractionWidget(QGroupBox):
    def __init__(self, rname):
        super().__init__(self.tr('Volume Fraction'))

        self._on = ModelsDB.anyMultiphaseRegion()
        self._fractions: dict[str, FractionRow]= {}

        self._rname = rname

        self._volumeFractionsLayout = None

        if self._on:
            self._volumeFractionsLayout = QFormLayout(self)
            for mid in RegionDB.getSecondaryMaterials(rname):
                self._fractions[mid] = FractionRow(self._volumeFractionsLayout, mid)

    def on(self):
        return self._on

    def load(self, xpath):
        if self._on:
            for mid in RegionDB.getSecondaryMaterials(self._rname):
                if mid not in self._fractions:
                    self._fractions[mid] = FractionRow(self._volumeFractionsLayout, mid)

            stored = rules.read(coredb.CoreDB(), xpath, self._fractions)
            for mid in self._fractions:
                self._fractions[mid].value = stored[mid]

    def validate(self) -> (bool, str):
        if self._on:
            # the rule raises ValueError for a text that is not a number
            broken = rules.refusal({mid: row.value for mid, row in self._fractions.items()})
            if broken:
                return False, {
                    'negative': self.tr('Fraction should have positive value'),
                    'above_one': self.tr('Fraction should be less than or equal to 1.0'),
                    'sum_above_one': self.tr('Sum of fractions should be less than or equal to 1.0'),
                }[broken['code']]

        return True, ''

    async def appendToWriter(self, writer: CoreDBWriter, xpath):
        if self._on:
            _steps.apply_to_writer(writer, self._plan(xpath, {mid: row.value for mid, row in self._fractions.items()}))

        return True

    def _plan(self, xpath, values):
        db = coredb.CoreDB()
        rows = [{'mid': mid, 'label': self._fractions[mid].label, 'text': values[mid]} for mid in self._fractions]
        return rules.plan(xpath, rows, {mid: rules.stored_fraction(db, xpath, mid) for mid in self._fractions})

    def accept(self, xpath):
        if not self._on:
            return

        sumFraction = 0.0  # Sum of secondary material fractions
        values = {}
        for mid in self._fractions:
            value = PFloat(self._fractions[mid].value,
                           self.tr('Volume fraction of {0}').format(self._fractions[mid].label),
                           MIN_FRACTION, MAX_FRACTION)
            sumFraction += float(value)
            values[mid] = str(value)

        if sumFraction > MAX_FRACTION:
            raise ValueError(self.tr('Sum of fractions should be less than or equal to 1.0'))

        _steps.apply_now(self._plan(xpath, values))


# R-SOL (one code path, 2026-11-18): the fractions store through 'inputs.volume_fractions.set'
# (input_route); the former bodies are appendToWriterLocal and acceptLocal.
async def _VolumeFractionWidget_appendToWriter_routed(self, writer: CoreDBWriter, xpath):
    """Queue 'inputs.volume_fractions.set' on the dialog's writer (its transaction, its order)."""
    from foamflow.view.widgets import input_route
    target = input_route.target_of(xpath, rules.SUBPATH)
    if not self._on or target is None or not input_route.can_queue(writer):
        return await self.appendToWriterLocal(writer, xpath)
    values = {str(mid): row.value for mid, row in self._fractions.items()}
    input_route.queue(writer, 'inputs.volume_fractions.set', {'target': target, 'values': values},
                      self.tr('Volume Fraction'))
    return True


def _VolumeFractionWidget_accept_routed(self, xpath):
    """'inputs.volume_fractions.set' in a transaction of its own, after the widget's own checks
    (their ValueError texts as before); a refusal of the operation raises ValueError."""
    from foamflow.view.widgets import input_route
    target = input_route.target_of(xpath, rules.SUBPATH)
    if not self._on or target is None or not input_route.project_open():
        return self.acceptLocal(xpath)
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    values, total = {}, 0.0
    for mid, row in self._fractions.items():
        value = PFloat(row.value, self.tr('Volume fraction of {0}').format(row.label), MIN_FRACTION, MAX_FRACTION)
        total += float(value)
        values[str(mid)] = str(value)
    if total > MAX_FRACTION:
        raise ValueError(self.tr('Sum of fractions should be less than or equal to 1.0'))
    try:
        session().call('inputs.volume_fractions.set', {'target': target, 'values': values})
    except CommandError as exc:
        errors = getattr(exc, 'errors', None) or []
        raise ValueError(errors[0]['message'] if errors else exc.message) from exc


VolumeFractionWidget.appendToWriterLocal = VolumeFractionWidget.appendToWriter
VolumeFractionWidget.appendToWriter = _VolumeFractionWidget_appendToWriter_routed
VolumeFractionWidget.acceptLocal = VolumeFractionWidget.accept
VolumeFractionWidget.accept = _VolumeFractionWidget_accept_routed


# FF-0303 (2026-11-19): validate() let the rule's ValueError (an empty or non-number fraction)
# escape the dialogs' save; the rule now refuses it ('not_a_number') and validate() answers
# (False, "Volume fraction of <material> must be a number"), so the dialog stays open.
def _VolumeFractionWidget_validate(self) -> (bool, str):
    if self._on:
        broken = rules.refusal({mid: row.value for mid, row in self._fractions.items()})
        if broken:
            if broken['code'] == 'not_a_number':
                return False, self.tr('Volume fraction of {0} must be a number').format(
                    self._fractions[broken['mid']].label)
            return False, {
                'negative': self.tr('Fraction should have positive value'),
                'above_one': self.tr('Fraction should be less than or equal to 1.0'),
                'sum_above_one': self.tr('Sum of fractions should be less than or equal to 1.0'),
            }[broken['code']]
    return True, ''


_VolumeFractionWidget_validate.__wrapped__ = VolumeFractionWidget.validate
VolumeFractionWidget.validate = _VolumeFractionWidget_validate

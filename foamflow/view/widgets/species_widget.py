#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.boundary import SpecieValue, SpecieRatios
from foamflow.base.material.material import MaterialType
from foamflow.commands.inputs import _steps, species as rules
from foamflow.coredb import coredb
from foamflow.coredb.material_db import MaterialDB


class SpeciesWidget(QGroupBox):
    def __init__(self, mid, optional=False):
        super().__init__()

        self._mid = mid

        self._on = False
        self._layout = None
        self._species = {}
        self._optional = optional

        self.setTitle(MaterialDB.getName(self._mid))
        self.setObjectName(f'species_{self._mid}')
        self.setCheckable(self._optional)
        self.setChecked(False)

        if MaterialDB.getType(self._mid) == MaterialType.MIXTURE:
            self._on = True
            self._layout = QFormLayout(self)
            for mid, name in MaterialDB.getSpecies(mid).items():
                editor = QLineEdit()
                # Named so the field is addressable — every other control in the
                # app carries an objectName, and these were the one composition
                # input that could not be reached by name. Specie names are
                # unique within a mixture, and the group box is itself named
                # species_<mid>, so a multi-mixture page stays unambiguous.
                editor.setObjectName(f'specie_{name}')
                self._layout.addRow(name, editor)
                self._species[mid] = (name, editor)

    def mid(self):
        return self._mid

    def species(self):
        return self._species.keys()

    def data(self):
        if not self._on:
            return None

        if self._optional and not self.isChecked():
            return None

        totalRatio = 0
        ratios = []
        for mid, row in self._species.items():
            fieldName, editor = row
            value = PFloat(editor.text(), self.tr('Speicie '+ fieldName))
            ratios.append(SpecieValue(mid, str(value)))
            totalRatio += float(value)

        if totalRatio == 0:
            raise ValueError(
                self.tr(
                    'The sum of the composition ratios of the mixture "{}" is 0.').format(MaterialDB.getName(self._mid)))

        return SpecieRatios(mid=self._mid,
                            ratios=ratios)

    def validate(self):
        if not self._on:
            return True, ''

        if self._optional and not self.isChecked():
            return True, ''

        totalRatio = 0
        try:
            for _, row in self._species.items():
                fieldName, editor = row
                value = PFloat(editor.text(), self.tr('Specie ' + fieldName))
                totalRatio += float(value)
        except ValueError as e:
            return False, str(e)

        if totalRatio == 0:
            return False, self.tr(
                'The sum of the composition ratios of the mixture "{}" is 0.').format(MaterialDB.getName(self._mid))

        return True, ''

    def on(self):
        return self._on

    def load(self, speciesXPath):
        # LWB-054: ConditionalWidgetHelper.speciesWidget hangs the per-phase
        # mixture groups (secondary Euler phases) on the primary widget as
        # _phaseWidgets and appendToWriter saves them, so load fills them too.
        # An optional group's on/off state cannot live in a `disabled`
        # attribute: the schema does not declare one on a BC mixture, so
        # setting it fails and reading it raised LookupError. The element is
        # the state: created when the group is ticked, so present means on,
        # and an unticked group removes it (generic_field.py then keeps the
        # patch default). The reading rule is commands/inputs/species.py.
        if self._on:
            shown = rules.read(coredb.CoreDB(), speciesXPath, self._mid, self._species, self._optional)
            if self._optional or not shown['present']:
                self.setChecked(shown['on'])
            for mid, (_name, editor) in self._species.items():
                editor.setText(shown['values'][mid])
        for phaseWidget in getattr(self, '_phaseWidgets', []):
            phaseWidget.load(speciesXPath)

    async def appendToWriter(self, writer, speciesXPath):
        # LWB-054 / FA-A44-1: the rule (commands/inputs/species.py `plan`)
        # removes an unticked optional group's mixture in the caller's writer
        # batch, so a refused or cancelled dialog keeps the stored
        # composition; a ticked one whose element is stored is created now,
        # in its own transaction (the schema has no `disabled` attribute on a
        # BC mixture, so a writer setAttribute would invalidate the batch).
        if not self._on:
            pass
        elif self._optional and not self.isChecked():
            context = {'on': True, 'optional': True, 'checked': False, 'mid': self._mid, 'species': []}
            stored = rules.stored_state(coredb.CoreDB(), speciesXPath, self._mid)
            _steps.apply_to_writer(writer, rules.plan(speciesXPath, context, stored, {})['steps'])
            return True
        else:
            context = {'on': True, 'optional': self._optional, 'checked': self.isChecked(), 'mid': self._mid,
                       'mixture_name': MaterialDB.getName(self._mid),
                       'species': [(mid, row[0]) for mid, row in self._species.items()]}
            stored = rules.stored_state(coredb.CoreDB(), speciesXPath, self._mid)
            plan = rules.plan(speciesXPath, context, stored, {mid: row[1].text() for mid, row in self._species.items()})
            _queue_now(writer, plan['now'])     # FF-0310 / FF-0444: in the dialog's batch, not at once
            _steps.apply_to_writer(writer, plan['steps'])
            refusal = plan['refusal'] if plan['refusal'] and plan['refusal']['notify'] else None
            if refusal and refusal['code'] == 'not_a_number':
                await AsyncMessageBox().information(
                    self, self.tr('Input Error'), self.tr('{} must be a float').format(refusal['name']))
            elif refusal:
                await AsyncMessageBox().information(
                    self, self.tr('Input Error'),
                    self.tr('The sum of the composition ratios of the mixture "{}" is 0.').format(
                        refusal['name']))
            if not plan['ok'] or (self._optional and not stored['base_exists']):
                return plan['ok']   # a refusal, or a section created in this batch

        for phase_widget in getattr(self, '_phaseWidgets', []):
            if not await phase_widget.appendToWriter(writer, speciesXPath):
                return False

        return True


# FF-0310 / FF-0444: the creation steps of a ticked optional group (the
# mixture element, its tolerated `disabled` attribute) are queued on the
# host's batch writer ahead of the values, so they run in the same store
# transaction as the rest of the save: a refused or cancelled save stores
# nothing, and a routed boundary window applies them inside its operation.
# The steps keep their own rules (commands/inputs/_steps.apply_to_db, which
# tolerates the attribute where the schema does not declare it).
_apply_queued = _steps.apply_queued      # FF-0462: the command layer applies the queued steps (no widget write)
# (commands/inputs/_steps.apply_queued: the rule commands/inputs/species.plan steps, in the writer's transaction)


def _queue_now(writer, steps) -> None:
    if steps:
        _steps.queue_on_writer(writer, _apply_queued, steps)


# R-MW (one code path, 2026-11-19): the composition group stores through
# inputs.species.set, the operation an API client calls. On a dialog's writer the
# operation call is queued at the widget's place (input_route), so the dialog's
# commit stays one transaction. The widget's own checks run first, as before: a
# value that is not a number or a sum of 0 shows its message and stops the save on
# the former body. A section created in the same batch (its species element not
# yet stored) is written by the former body, as the section's creation is. A
# store that is not the loaded project's, or an address the operation does not
# take, stays on the former body (appendToWriterLocal).
async def _SpeciesWidget_appendToWriter_routed(self, writer, speciesXPath):
    from foamflow.view.widgets import input_route
    target = input_route.target_of(speciesXPath, rules.SUBPATH)
    if not self._on or target is None or not input_route.can_queue(writer):
        return await SpeciesWidget.appendToWriterLocal(self, writer, speciesXPath)
    db = coredb.CoreDB()
    stored = rules.stored_state(db, speciesXPath, self._mid)
    if self._optional and not stored['base_exists']:
        return await SpeciesWidget.appendToWriterLocal(self, writer, speciesXPath)
    checked = self.isChecked()
    if not self._optional or checked:
        context = {'on': True, 'optional': self._optional, 'checked': checked, 'mid': self._mid,
                   'mixture_name': MaterialDB.getName(self._mid),
                   'species': [(mid, row[0]) for mid, row in self._species.items()]}
        values = {mid: row[1].text() for mid, row in self._species.items()}
        if not rules.plan(speciesXPath, context, stored, values)['ok']:
            return await SpeciesWidget.appendToWriterLocal(self, writer, speciesXPath)   # its message, then False
        params = {'target': target, 'mixture': str(self._mid),
                  'values': {str(mid): text for mid, text in values.items()}}
    else:
        params = {'target': target, 'mixture': str(self._mid)}
    if self._optional:
        params['enabled'] = checked
    input_route.queue(writer, 'inputs.species.set', params)
    if self._optional and not checked:
        return True
    for phase_widget in getattr(self, '_phaseWidgets', []):
        if not await phase_widget.appendToWriter(writer, speciesXPath):
            return False
    return True


SpeciesWidget.appendToWriterLocal = SpeciesWidget.appendToWriter
SpeciesWidget.appendToWriter = _SpeciesWidget_appendToWriter_routed


# FF-0311: the composition label is one translatable text, 'Species {0}', with the
# species name placed into it (it read 'Speicie ' / 'Specie ' + name inside tr()).
def _speciesLabel(self, fieldName):
    return self.tr('Species {0}').format(fieldName)


def _speciesData(self):
    if not self._on:
        return None

    if self._optional and not self.isChecked():
        return None

    totalRatio = 0
    ratios = []
    for mid, row in self._species.items():
        fieldName, editor = row
        value = PFloat(editor.text(), self._label(fieldName))
        ratios.append(SpecieValue(mid, str(value)))
        totalRatio += float(value)

    if totalRatio == 0:
        raise ValueError(
            self.tr(
                'The sum of the composition ratios of the mixture "{}" is 0.').format(MaterialDB.getName(self._mid)))

    return SpecieRatios(mid=self._mid,
                        ratios=ratios)


def _speciesValidate(self):
    if not self._on:
        return True, ''

    if self._optional and not self.isChecked():
        return True, ''

    totalRatio = 0
    try:
        for _, row in self._species.items():
            fieldName, editor = row
            value = PFloat(editor.text(), self._label(fieldName))
            totalRatio += float(value)
    except ValueError as e:
        return False, str(e)

    if totalRatio == 0:
        return False, self.tr(
            'The sum of the composition ratios of the mixture "{}" is 0.').format(MaterialDB.getName(self._mid))

    return True, ''


_speciesData.__wrapped__ = SpeciesWidget.data
_speciesValidate.__wrapped__ = SpeciesWidget.validate
SpeciesWidget._label = _speciesLabel
SpeciesWidget.data = _speciesData
SpeciesWidget.validate = _speciesValidate

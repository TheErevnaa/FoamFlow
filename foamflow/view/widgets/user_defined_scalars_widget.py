#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit

from foamflow.base.boundary.boundary import UserDefinedScalarValue
from foamflow.commands.inputs import _steps, scalars as rules
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow_core.pfloat import PFloat


class UserDefinedScalarsWidget(QGroupBox):
    def __init__(self, rname):
        super().__init__()

        self._rname = rname

        self._on = False
        self._layout = None
        self._scalars = {}

        self.setTitle(self.tr('User-defined Scalars'))

        db = coredb.CoreDB()
        if scalars := db.getUserDefinedScalarsInRegion(rname):
            self._on = True
            self._layout = QFormLayout(self)
            for scalarID, fieldName in scalars:
                editor = QLineEdit()
                editor.setObjectName(f'userScalar_{fieldName}')
                self._layout.addRow(fieldName, editor)
                self._scalars[scalarID] = (fieldName, editor)

    def data(self):
        if not self._on:
            return None

        data = []
        for scalarID in self._scalars:
            fieldName, editor = self._scalars[scalarID]
            data.append(UserDefinedScalarValue(
                scalarID=str(scalarID),
                value=str(PFloat(editor.text(), self.tr('User Defined Scalars' + fieldName)))))

        return data

    def validate(self):
        if not self._on:
            return True, ''

        try:
            for _, row in self._scalars.items():
                fieldName, editor = row
                PFloat(editor.text(), self.tr('User Defined Scalars' + fieldName))
        except ValueError as e:
            return False, str(e)

        return True, ''

    def on(self):
        return self._on

    def load(self, xpath):
        if self._on:
            stored = rules.read(coredb.CoreDB(), xpath, self._scalars)
            for scalarID in self._scalars:
                fieldName, editor = self._scalars[scalarID]
                editor.setText(stored[scalarID])

    def appendToWriter(self, writer: CoreDBWriter, xpath):
        if self._on:
            # FA-A44-2: a value filled by setText (Initialization > Compute From)
            # leaves isModified() false, so the rule compares with the stored
            # value too (commands/inputs/scalars.py).
            rows = [{'id': scalarID, 'name': fieldName, 'text': editor.text(), 'modified': editor.isModified()}
                    for scalarID, (fieldName, editor) in self._scalars.items()]
            stored = {row['id']: self._storedValue(xpath, row['id']) for row in rows}
            _steps.apply_to_writer(writer, rules.plan(xpath, rows, stored))

        return True

    @staticmethod
    def _storedValue(xpath, scalarID):
        return rules.stored_value(coredb.CoreDB(), xpath, scalarID)


# R-SOL (one code path, 2026-11-18): the scalars store through 'inputs.scalars.set' (input_route);
# the former body is appendToWriterLocal.
def _UserDefinedScalarsWidget_appendToWriter_routed(self, writer: CoreDBWriter, xpath):
    """Queue 'inputs.scalars.set' on the dialog's writer with the values a person changed (or that
    differ from the stored ones, FA-A44-2), as the former rule wrote them."""
    from foamflow.view.widgets import input_route
    target = input_route.target_of(xpath, rules.SUBPATH)
    if not self._on or target is None or not input_route.can_queue(writer):
        return self.appendToWriterLocal(writer, xpath)
    values = {}
    for scalarID, (_fieldName, editor) in self._scalars.items():
        text = editor.text()
        if editor.isModified() or text != self._storedValue(xpath, scalarID):
            values[str(scalarID)] = text
    if values:
        input_route.queue(writer, 'inputs.scalars.set', {'target': target, 'values': values},
                          self.tr('User-defined Scalars'))
    return True


UserDefinedScalarsWidget.appendToWriterLocal = UserDefinedScalarsWidget.appendToWriter
UserDefinedScalarsWidget.appendToWriter = _UserDefinedScalarsWidget_appendToWriter_routed


# FF-0304 (2026-11-19): the field name is a format argument of one translatable text, with the
# space the former concatenation inside tr() lacked.  data() and validate() are re-bound here so
# the register-cited lines above stay where they are (FF-H712); the former bodies stay reachable
# through __wrapped__.
def _UserDefinedScalarsWidget_label(self, fieldName):
    return self.tr('User Defined Scalars {0}').format(fieldName)


def _UserDefinedScalarsWidget_data(self):
    if not self._on:
        return None
    return [UserDefinedScalarValue(scalarID=str(scalarID),
                                   value=str(PFloat(editor.text(), self._label(fieldName))))
            for scalarID, (fieldName, editor) in self._scalars.items()]


def _UserDefinedScalarsWidget_validate(self):
    if not self._on:
        return True, ''
    try:
        for fieldName, editor in self._scalars.values():
            PFloat(editor.text(), self._label(fieldName))
    except ValueError as e:
        return False, str(e)
    return True, ''


_UserDefinedScalarsWidget_data.__wrapped__ = UserDefinedScalarsWidget.data
_UserDefinedScalarsWidget_validate.__wrapped__ = UserDefinedScalarsWidget.validate
UserDefinedScalarsWidget._label = _UserDefinedScalarsWidget_label
UserDefinedScalarsWidget.data = _UserDefinedScalarsWidget_data
UserDefinedScalarsWidget.validate = _UserDefinedScalarsWidget_validate

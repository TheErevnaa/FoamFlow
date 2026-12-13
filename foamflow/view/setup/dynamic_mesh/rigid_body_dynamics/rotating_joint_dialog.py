#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The dialog of a prescribed rotating joint (package A item 7).

A ``rotating`` joint turns its body about a fixed axis at an angular rate (rad/s) that follows a function of time. The
kinds offered are the ones OpenFOAM 13 reads for the ``omega`` entry of ``rotating`` (``rotating.C`` reads a
``Function1<vector>``): constant, table, sine, square, polynomial; an expression is sampled into a table
(``services/dynamic_mesh/remesh/motion_input.py``). Nothing else is offered, because OpenFOAM 13 rejects it.
"""
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox,
                               QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget)

from foamflow.base.dynamic_mesh.rigid_body_dynamics import Joint
from foamflow.base.event_bus import EventBus
from foamflow.commands.dynamic_mesh import rbd_rules
from foamflow.services.dynamic_mesh.remesh import motion_input as mi

KIND_LABELS = {
    'constant': 'Constant rate', 'table': 'Table of time and rate', 'sine': 'Sine', 'square': 'Square wave',
    'polynomial': 'Polynomial in time', 'expression': 'Expression in t',
}
HINTS = {
    'constant': "Rate in rad/s, the same at every time.",
    'table': "One 'time rate' pair per line, times strictly increasing. Outside the table the rate is held (clamp), "
             "repeated, or the run stops, as chosen.",
    'sine': "rate(t) = level + amplitude * sin(2 pi frequency (t - start)).",
    'square': "Square wave between level and level + amplitude; the mark/space ratio sets the share of the period spent high.",
    'polynomial': "Coefficients a0 a1 a2 ... of rate(t) = a0 + a1 t + a2 t^2 + ...",
    'expression': "A formula in t with numbers, + - * / **, pi, sin, cos, tan, exp, sqrt, abs; it is sampled into a "
                  "table between the two times.",
}
REBASE_NOTE = ("Moving-body remeshing cannot use this joint: its angle depends on time and the remesher cannot "
               "re-base it. The Dynamic Mesh check reports this before a run.")


def _spin(lo=-1e9, hi=1e9, dec=6, val=0.0):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setValue(val)
    return s


class RotatingJointDialog(QDialog):
    def __init__(self, parent, joint: Joint):
        super().__init__(parent)
        self.setObjectName('rotatingJointDialog')
        self.setWindowTitle(self.tr('Rotating joint (prescribed)'))
        self._joint = joint
        lay = QVBoxLayout(self)
        lay.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        # GW.6 dynmesh/21: 'Axis' and 'Angular rate' boxes; only the selected kind's rows are shown (no stacked
        # page reserving the tallest kind's height); the hint sits under those rows; the remeshing note is apart.
        axisBox = QGroupBox(self.tr('Axis'), self)
        axisBox.setObjectName('rotatingAxisGroup')
        axisForm = QFormLayout(axisBox)
        self._ax = [_spin(val=v) for v in (joint.axis.x, joint.axis.y, joint.axis.z)]
        axrow = QWidget()
        from PySide6.QtWidgets import QHBoxLayout
        h = QHBoxLayout(axrow)
        h.setContentsMargins(0, 0, 0, 0)
        for s in self._ax:
            s.setObjectName('rotatingAxis')
            s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            h.addWidget(s)
        axisForm.addRow(self.tr('Axis'), axrow)
        lay.addWidget(axisBox)
        rateBox = QGroupBox(self.tr('Angular rate'), self)
        rateBox.setObjectName('rotatingRateGroup')
        self._rateForm = QFormLayout(rateBox)
        self._kind = QComboBox()
        self._kind.setObjectName('rotatingKindCombo')
        for k in mi.KINDS:
            self._kind.addItem(KIND_LABELS[k], k)
        self._rateForm.addRow(self.tr('Kind'), self._kind)
        self._pages = {}
        for k in mi.KINDS:
            self._pages[k] = self._build(k)
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setObjectName('rotatingHint')
        self._rateForm.addRow('', self._hint)
        lay.addWidget(rateBox)
        line = QFrame(self)
        line.setObjectName('rotatingRebaseSeparator')
        line.setFrameShape(QFrame.Shape.HLine)
        lay.addWidget(line)
        note = QLabel(REBASE_NOTE)
        note.setWordWrap(True)
        note.setObjectName('rotatingRebaseNote')
        lay.addWidget(note)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self._kind.currentIndexChanged.connect(self._kindChanged)
        self._load(joint.motion)

    # -- pages ------------------------------------------------------------------------------------------------
    def _build(self, kind):
        """The kind's rows, added to the 'Angular rate' form (they share its label column); returns
        (the row fields, the widgets by key). _kindChanged shows only the selected kind's rows."""
        rows = []
        w = {}

        def addRow(label, field):
            self._rateForm.addRow(label, field)
            rows.append(field)

        if kind == 'constant':
            w['value'] = _spin(val=1.0)
            addRow(self.tr('Rate (rad/s)'), w['value'])
        elif kind == 'table':
            w['rows'] = QPlainTextEdit()
            w['rows'].setPlaceholderText('0 0\n1 0.5\n2 1.0')
            w['rows'].setFixedHeight(90)
            w['bounds'] = QComboBox()
            for b in ('clamp', 'repeat', 'warn', 'error'):
                w['bounds'].addItem(b, b)
            addRow(self.tr('Time and rate'), w['rows'])
            addRow(self.tr('Outside the table'), w['bounds'])
        elif kind in ('sine', 'square'):
            w['amplitude'] = _spin(val=1.0)
            w['frequency'] = _spin(0.0, 1e9, 6, 1.0)
            w['start'] = _spin(val=0.0)
            w['level'] = _spin(val=0.0)
            addRow(self.tr('Amplitude (rad/s)'), w['amplitude'])
            addRow(self.tr('Frequency (Hz)'), w['frequency'])
            addRow(self.tr('Start time (s)'), w['start'])
            addRow(self.tr('Level (rad/s)'), w['level'])
            if kind == 'square':
                w['markSpace'] = _spin(0.0, 1e6, 4, 1.0)
                addRow(self.tr('Mark/space ratio'), w['markSpace'])
        elif kind == 'polynomial':
            w['coeffs'] = QLineEdit('0 1')
            addRow(self.tr('Coefficients a0 a1 ...'), w['coeffs'])
        else:
            w['expr'] = QLineEdit('0.5 * sin(2 * pi * t)')
            w['t0'] = _spin(val=0.0)
            w['t1'] = _spin(val=1.0)
            addRow(self.tr('Rate (rad/s) ='), w['expr'])
            addRow(self.tr('From t (s)'), w['t0'])
            addRow(self.tr('To t (s)'), w['t1'])
        return rows, w

    def _kindChanged(self, *_):
        k = self._kind.currentData()
        for kind, (rows, _w) in self._pages.items():
            for field in rows:
                self._rateForm.setRowVisible(field, kind == k)
        self._hint.setText(HINTS[k])
        self.adjustSize()

    # -- spec <-> widgets ---------------------------------------------------------------------------------------
    def _load(self, spec):
        k = spec.get('type', 'constant')
        if k not in mi.KINDS:
            k = 'constant'
        self._kind.setCurrentIndex(self._kind.findData(k))
        w = self._pages[k][1]
        if k == 'constant':
            w['value'].setValue(float(spec.get('value', 1.0)))
        elif k == 'table':
            w['rows'].setPlainText('\n'.join(f'{r[0]} {r[1]}' for r in spec.get('rows', [])))
            w['bounds'].setCurrentIndex(max(0, w['bounds'].findData(spec.get('outOfBounds', 'clamp'))))
        elif k in ('sine', 'square'):
            for key in ('amplitude', 'frequency', 'start', 'level') + (('markSpace',) if k == 'square' else ()):
                if key in spec:
                    w[key].setValue(float(spec[key]))
        elif k == 'polynomial':
            w['coeffs'].setText(' '.join(str(c) for c in spec.get('coeffs', [0, 1])))
        else:
            w['expr'].setText(spec.get('expr', ''))
            w['t0'].setValue(float(spec.get('t0', 0.0)))
            w['t1'].setValue(float(spec.get('t1', 1.0)))
        self._kindChanged()

    def spec(self) -> dict:
        """The scalar-rate spec of the widgets; ``ValueError`` (``MotionInputError``) on bad input."""
        k = self._kind.currentData()
        w = self._pages[k][1]
        if k == 'constant':
            return {'type': k, 'value': w['value'].value()}
        if k == 'table':
            rows = []
            for line in w['rows'].toPlainText().splitlines():
                if line.strip():
                    parts = line.replace(',', ' ').split()
                    if len(parts) != 2:
                        raise mi.MotionInputError(f'table line {line!r} needs a time and a rate')
                    rows.append((float(parts[0]), float(parts[1])))
            return {'type': k, 'rows': rows, 'outOfBounds': w['bounds'].currentData()}
        if k in ('sine', 'square'):
            out = {'type': k}
            for key in ('amplitude', 'frequency', 'start', 'level') + (('markSpace',) if k == 'square' else ()):
                out[key] = w[key].value()
            return out
        if k == 'polynomial':
            return {'type': k, 'coeffs': [float(x) for x in w['coeffs'].text().replace(',', ' ').split()]}
        return {'type': k, 'expr': w['expr'].text(), 't0': w['t0'].value(), 't1': w['t1'].value()}

    def values(self) -> dict:
        """The dialog as plain values (a joint of dynamic_mesh.rigid_body.body.update); ValueError
        (MotionInputError) when a table line or a coefficient cannot be read."""
        return {'type': 'rotating', 'axis': [s.value() for s in self._ax], 'motion': self.spec()}

    def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_joint: the same check the writer
        and the preflight make)."""
        try:
            rbd_rules.apply_joint(self._joint, self.values())
        except ValueError as exc:                      # MotionInputError is a ValueError
            QMessageBox.warning(self, self.tr('Warning'), str(exc))
            return
        EventBus().onConfigChanged.emit()
        self.accept()

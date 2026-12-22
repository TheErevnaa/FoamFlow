#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fluent-style Pathlines panel (R2-T14, Part 3 spec).

Edits DisplayItem.properties consumed by DisplayControl's streamline
pipeline:
    seed.*  stream.*  tube.*  ribbon.twist  pulse.*
All controls persist via the schema-v24 properties element.
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLineEdit, QMessageBox, QPushButton,
                               QSpinBox, QVBoxLayout)

import math

from foamflow.base.graphic import props_xml as P
from foamflow.base.render import seed_defaults
from foamflow.view.results.workspace.input_feedback import CheckedSpinBox
from foamflow.view.results.graphics.filters_panel import (checkFloats, parseFloats,
                                                          warnInvalidInput)


def _vec3Text(values) -> str:
    return ','.join(str(x) for x in values)


def _fmt(value) -> str:
    """A dragged coordinate as typed text: six significant digits."""
    text = f'{float(value):.6g}'
    return '0' if text == '-0' else text


def _vec3Edit(props, key, default):
    e = QLineEdit(_vec3Text(P.getFloats(props, key, default)))
    e.setObjectName('vec3EditE')
    e.setPlaceholderText('x,y,z')
    return e


class _KeepKeys:
    """Which keys ``applyToItem`` writes.  GH RS (S-D8): an untouched control
    leaves its key alone, so OK on an untouched dialog does not change the
    picture (seeds 100 -> 20, tube radius, terminal speed).  The count goes
    with a new seed type, and (GH R4S) so does the seed geometry the dialog
    shows for it."""

    def __init__(self, props, values, initial):
        self._props, self._values, self._initial = props, values, initial
        self._typeChanged = values['seed.type'] != initial['seed.type']

    def __call__(self, key) -> bool:
        return (key in self._props or self._values[key] != self._initial[key]
                or (self._typeChanged and (key == 'seed.count'
                                           or key in seed_defaults.GEOMETRY_KEYS)))


class PathlinesPanel(QDialog):
    #: GH R4S (S-P5): the user changed the seeds (seed type, a typed value
    #: committed with Enter or on leaving the field, a count, a rake); not sent
    #: for ``setSeedGeometry`` (the drag handles' own writes)
    seedEdited = Signal()

    def __init__(self, parent, displayItem, bounds=None, graphic=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Streamlines'))
        self._item = displayItem
        props = displayItem.properties
        # GH R4S (S-P5): the model box new seeds are placed in (the surface the
        # graphic is drawn on when the caller gives none)
        self._bounds = (seed_defaults.validBounds(bounds) if bounds is not None
                        else seed_defaults.boundsOf(getattr(displayItem, 'dataSet', None)))
        self._filling = False

        layout = QVBoxLayout(self)

        # ---- Seed ------------------------------------------------------
        seedBox = QGroupBox(self.tr('Seed'))
        form = QFormLayout(seedBox)
        self._seedType = QComboBox()
        self._seedType.setObjectName('seedType')
        for label, value in ((self.tr('Surface'), 'scaffold'),
                             (self.tr('Point'), 'point'),
                             (self.tr('Line / Rake'), 'line'),
                             (self.tr('Circle'), 'circle'),
                             (self.tr('Plane grid'), 'planeGrid'),
                             (self.tr('Sphere cloud'), 'sphereCloud')):
            self._seedType.addItem(label, value)
        idx = self._seedType.findData(P.getStr(props, 'seed.type', 'scaffold'))
        self._seedType.setCurrentIndex(max(0, idx))
        form.addRow(self.tr('Type'), self._seedType)

        self._p1 = _vec3Edit(props, 'seed.p1', (0, 0, 0))
        self._p2 = _vec3Edit(props, 'seed.p2', (1, 0, 0))
        self._normal = _vec3Edit(props, 'seed.normal', (0, 0, 1))
        form.addRow(self.tr('Point 1 / Center'), self._p1)
        form.addRow(self.tr('Point 2'), self._p2)
        form.addRow(self.tr('Normal'), self._normal)
        from foamflow.view.widgets.xyz_boxes import replaceField
        for edit, unit in ((self._p1, 'm'), (self._p2, 'm'), (self._normal, None)): replaceField(edit, unit, ',')  # noqa: E701

        self._radius = QDoubleSpinBox(decimals=6, maximum=1e9)
        self._radius.setObjectName('radius')
        self._radius.setValue(P.getFloat(props, 'seed.radius', 0.1))
        form.addRow(self.tr('Radius / half-extent'), self._radius)

        # B-19: zero seeds traced nothing and said nothing, so 1 is the floor
        self._count = CheckedSpinBox()   # R6-GFX-06: a refused entry says so
        self._count.setRange(1, 100000)
        self._count.setObjectName('count')
        # GH RS (S-D8): an item without a seed count draws the surface budget
        # (maxNumberOfSamplePoints) from a surface and 20 from a point set
        self._count.setValue(P.getInt(props, 'seed.count', self._defaultCount(
            P.getStr(props, 'seed.type', 'scaffold'))))
        form.addRow(self.tr('Count (N)'), self._count)

        hl = QHBoxLayout()
        self._nx = QSpinBox(minimum=1, maximum=1000)
        self._nx.setObjectName('nx')
        self._nx.setValue(P.getInt(props, 'seed.nx', 10))
        self._ny = QSpinBox(minimum=1, maximum=1000)
        self._ny.setObjectName('ny')
        self._ny.setValue(P.getInt(props, 'seed.ny', 10))
        hl.addWidget(self._nx)
        hl.addWidget(self._ny)
        form.addRow(self.tr('Grid nx × ny'), hl)

        self._setUpSeedDefaults(props)

        self._preview = QCheckBox(self.tr('Show seed points'))
        self._preview.setObjectName('preview')
        self._preview.setChecked(P.getBool(props, 'seed.preview'))
        form.addRow(self._preview)
        self._fromRake = QPushButton(self.tr('From Rake...'))
        self._fromRake.setObjectName('fromRake')
        self._fromRake.clicked.connect(self._applyRakeSeed)
        form.addRow(self._fromRake)
        layout.addWidget(seedBox)

        # ---- Termination -------------------------------------------------
        termBox = QGroupBox(self.tr('Termination'))
        form = QFormLayout(termBox)
        self._terminalSpeed = QLineEdit(P.getStr(props, 'stream.terminalSpeed', '1e-12'))
        self._terminalSpeed.setObjectName('terminalSpeed')
        form.addRow(self.tr('Terminal speed'), self._terminalSpeed)
        layout.addWidget(termBox)

        # ---- Style -------------------------------------------------------
        styleBox = QGroupBox(self.tr('Style'))
        form = QFormLayout(styleBox)
        self._style = QComboBox()
        self._style.setObjectName('style')
        for label, value in ((self.tr('As set in the graphic'), ''),
                             (self.tr('Line'), 'line'),
                             (self.tr('Ribbon'), 'ribbon'),
                             (self.tr('Tube'), 'tube')):
            self._style.addItem(label, value)
        idx = self._style.findData(P.getStr(props, 'stream.style', ''))
        self._style.setCurrentIndex(max(0, idx))
        form.addRow(self.tr('Style'), self._style)

        self._ribbonTwist = QCheckBox(self.tr('Twist ribbon by vorticity'))
        self._ribbonTwist.setObjectName('ribbonTwist')
        self._ribbonTwist.setChecked(P.getBool(props, 'ribbon.twist'))
        form.addRow(self._ribbonTwist)

        self._tubeRadius = QDoubleSpinBox(decimals=6, maximum=1e9)
        self._tubeRadius.setObjectName('tubeRadius')
        shown = 0.005
        if 'tube.radius' not in props and graphic is not None:     # the radius that is drawn
            from foamflow.base.graphic import stream_scale
            b = self._bounds
            diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2) if b else 0.0
            shown = stream_scale.tubeRadius(graphic, props, diag) or shown
        self._tubeRadius.setValue(P.getFloat(props, 'tube.radius', shown))
        form.addRow(self.tr('Tube radius'), self._tubeRadius)
        self._tubeSides = QSpinBox(minimum=3, maximum=64)
        self._tubeSides.setObjectName('tubeSides')
        self._tubeSides.setValue(P.getInt(props, 'tube.sides', 12))
        form.addRow(self.tr('Tube sides'), self._tubeSides)
        self._tubeRadiusBy = QLineEdit(P.getStr(props, 'tube.radiusByArray', ''))
        self._tubeRadiusBy.setObjectName('tubeRadiusBy')
        self._tubeRadiusBy.setPlaceholderText(self.tr('field name (optional)'))
        form.addRow(self.tr('Tube radius × field'), self._tubeRadiusBy)
        layout.addWidget(styleBox)

        # ---- Color -------------------------------------------------------
        colorBox = QGroupBox(self.tr('Colour'))
        form = QFormLayout(colorBox)
        self._colorMode = QComboBox()
        self._colorMode.setObjectName('colorMode')
        for label, value in ((self.tr('Field (colour map)'), 'field'),
                             (self.tr('Time of flight'), 'tof'),
                             (self.tr('Seed / line ID'), 'seedId')):
            self._colorMode.addItem(label, value)
        idx = self._colorMode.findData(P.getStr(props, 'stream.colorMode', 'field'))
        self._colorMode.setCurrentIndex(max(0, idx))
        form.addRow(self.tr('Colour by'), self._colorMode)
        layout.addWidget(colorBox)

        # ---- Pulse -------------------------------------------------------
        pulseBox = QGroupBox(self.tr('Pulse animation'))
        form = QFormLayout(pulseBox)
        self._pulseMode = QComboBox()
        self._pulseMode.setObjectName('pulseMode')
        for label, value in ((self.tr('Off'), 'off'),
                             (self.tr('Continuous'), 'continuous'),
                             (self.tr('Single'), 'single')):
            self._pulseMode.addItem(label, value)
        idx = self._pulseMode.findData(P.getStr(props, 'pulse.mode', 'off'))
        self._pulseMode.setCurrentIndex(max(0, idx))
        form.addRow(self.tr('Mode'), self._pulseMode)
        self._pulseSpeed = QDoubleSpinBox(decimals=3, minimum=0.001, maximum=100.0)
        self._pulseSpeed.setObjectName('pulseSpeed')
        self._pulseSpeed.setValue(P.getFloat(props, 'pulse.speed', 0.2))
        form.addRow(self.tr('Speed (lines/s)'), self._pulseSpeed)
        self._pulseWidth = QDoubleSpinBox(decimals=3, minimum=0.001, maximum=1.0)
        self._pulseWidth.setObjectName('pulseWidth')
        self._pulseWidth.setValue(P.getFloat(props, 'pulse.width', 0.1))
        form.addRow(self.tr('Pulse width'), self._pulseWidth)
        layout.addWidget(pulseBox)

        # GH RS (S-D9): rows the chosen seed type does not use are disabled
        self._seedType.currentIndexChanged.connect(self._enableSeedRows)
        self._enableSeedRows()
        self._connectSeedEdits()
        # GH RS (S-D8): what the dialog showed when it opened; applyToItem writes
        # only what was there before or what the user changed
        self._initial = self._values()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def inputProblems(self):
        """Every malformed numeric input, as display lines; empty when all valid (B-20)."""
        problems = []
        checkFloats(problems, self.tr('Point 1 / Center'), self._p1.text(), 3)
        checkFloats(problems, self.tr('Point 2'), self._p2.text(), 3)
        checkFloats(problems, self.tr('Normal'), self._normal.text(), 3, nonZero=True)
        text = self._terminalSpeed.text().strip()
        try:
            speed = float(text)
            if not math.isfinite(speed) or speed < 0:
                raise ValueError
        except ValueError:
            problems.append(self.tr('Terminal speed: "{}" -- expected a number >= 0')
                            .format(text))
        return problems

    def accept(self):
        problems = self.inputProblems()
        if problems:
            warnInvalidInput(self, self.tr('Streamlines'), problems)
            return
        super().accept()

    def applyToItem(self):
        """Write panel values into displayItem.properties (call on accept).
        Raises ValueError on malformed input rather than keeping a stale value
        silently (accept() refuses it first)."""
        problems = self.inputProblems()
        if problems:
            raise ValueError('; '.join(problems))
        props = self._item.properties
        values = self._values()
        keep = _KeepKeys(props, values, self._initial)

        # One write per key, each naming its key and its control, so every
        # property this dialog persists keeps a literal address (a loop over
        # `_values()` would hide all of them behind `props[key]`).  Each value
        # is the one `_values()` reports for that key.
        if keep('seed.type'):
            props['seed.type'] = self._seedType.currentData()
        if keep('seed.p1'):
            P.setFloats(props, 'seed.p1', parseFloats(self._p1.text(), 3))
        if keep('seed.p2'):
            P.setFloats(props, 'seed.p2', parseFloats(self._p2.text(), 3))
        if keep('seed.normal'):
            P.setFloats(props, 'seed.normal', parseFloats(self._normal.text(), 3))
        if keep('seed.radius'):
            props['seed.radius'] = str(self._radius.value())
        if keep('seed.count'):
            props['seed.count'] = str(self._count.value())
        if keep('seed.nx'):
            props['seed.nx'] = str(self._nx.value())
        if keep('seed.ny'):
            props['seed.ny'] = str(self._ny.value())
        if keep('seed.preview'):
            props['seed.preview'] = 'true' if self._preview.isChecked() else 'false'
        if keep('stream.terminalSpeed'):
            props['stream.terminalSpeed'] = self._terminalSpeed.text().strip() or '1e-12'
        if keep('stream.style'):
            props['stream.style'] = self._style.currentData()
        if keep('ribbon.twist'):
            props['ribbon.twist'] = 'true' if self._ribbonTwist.isChecked() else 'false'
        if keep('tube.radius'):
            props['tube.radius'] = str(self._tubeRadius.value())
        if keep('tube.sides'):
            props['tube.sides'] = str(self._tubeSides.value())
        if keep('tube.radiusByArray'):
            props['tube.radiusByArray'] = self._tubeRadiusBy.text().strip()
        if keep('stream.colorMode'):
            props['stream.colorMode'] = self._colorMode.currentData()
        if keep('pulse.mode'):
            props['pulse.mode'] = self._pulseMode.currentData()
        if keep('pulse.speed'):
            props['pulse.speed'] = str(self._pulseSpeed.value())
        if keep('pulse.width'):
            props['pulse.width'] = str(self._pulseWidth.value())
        self._item.itemType = 'pathlines'

    def _values(self) -> dict:
        """Every property this dialog edits, as it would be written."""
        def floats(edit, key):
            try:
                out = {}
                P.setFloats(out, key, parseFloats(edit.text(), 3))
                return out[key]
            except ValueError:
                return edit.text().strip()
        return {
            'seed.type': self._seedType.currentData(),
            'seed.p1': floats(self._p1, 'seed.p1'),
            'seed.p2': floats(self._p2, 'seed.p2'),
            'seed.normal': floats(self._normal, 'seed.normal'),
            'seed.radius': str(self._radius.value()),
            'seed.count': str(self._count.value()),
            'seed.nx': str(self._nx.value()),
            'seed.ny': str(self._ny.value()),
            'seed.preview': 'true' if self._preview.isChecked() else 'false',
            'stream.terminalSpeed': self._terminalSpeed.text().strip() or '1e-12',
            'stream.style': self._style.currentData(),
            'ribbon.twist': 'true' if self._ribbonTwist.isChecked() else 'false',
            'tube.radius': str(self._tubeRadius.value()),
            'tube.sides': str(self._tubeSides.value()),
            'tube.radiusByArray': self._tubeRadiusBy.text().strip(),
            'stream.colorMode': self._colorMode.currentData(),
            'pulse.mode': self._pulseMode.currentData(),
            'pulse.speed': str(self._pulseSpeed.value()),
            'pulse.width': str(self._pulseWidth.value()),
        }

    # ------------------------------------------------------------------ #
    # GH R4S (S-P5): seeds placed in the model and dragged in the viewport
    # ------------------------------------------------------------------ #
    def _setUpSeedDefaults(self, props):
        """Seeds the user has not placed yet start inside the model.

        Stored values are kept as they are: an item that already traces from
        a point, line, ... keeps what it draws, even the old (0, 0, 0)
        defaults.  A graphic still seeded from its surface shows the model's
        defaults, and a new seed type picks its own while the user has not
        typed or dragged one."""
        stored = P.getStr(props, 'seed.type', 'scaffold')
        self._geometryPlaced = (stored in seed_defaults.PLACED_TYPES
                                or any(key in props for key in seed_defaults.GEOMETRY_KEYS))
        if not self._geometryPlaced and self._bounds is not None:
            self._fillDefaults('point')
        self._seedType.currentIndexChanged.connect(self._seedTypeChanged)

    def _fillDefaults(self, seedType):
        values = seed_defaults.defaultGeometry(seedType, self._bounds)
        self._filling = True
        try:
            self._p1.setText(','.join(_fmt(v) for v in values['seed.p1']))
            self._p2.setText(','.join(_fmt(v) for v in values['seed.p2']))
            self._normal.setText(','.join(_fmt(v) for v in values['seed.normal']))
            self._radius.setValue(values['seed.radius'])
        finally:
            self._filling = False

    def _seedTypeChanged(self, *unused):
        if (not self._geometryPlaced and self._bounds is not None
                and self.seedType() in seed_defaults.PLACED_TYPES):
            self._fillDefaults(self.seedType())

    def _connectSeedEdits(self):
        def placed(*unused):
            if not self._filling:
                self._geometryPlaced = True

        def edited(*unused):
            if not self._filling:
                self.seedEdited.emit()

        for edit in (self._p1, self._p2, self._normal):
            edit.textEdited.connect(placed)
            edit.editingFinished.connect(edited)
        self._radius.valueChanged.connect(placed)
        self._radius.editingFinished.connect(edited)
        for spin in (self._count, self._nx, self._ny):
            spin.editingFinished.connect(edited)
        self._seedType.currentIndexChanged.connect(edited)

    def bounds(self):
        """The model box the default seeds are placed in, or None."""
        return self._bounds

    def seedType(self) -> str:
        return self._seedType.currentData()

    def seedGeometry(self):
        """``{'type', 'p1', 'p2', 'normal', 'radius'}`` as the fields hold them,
        or None while a point or the normal does not parse."""
        try:
            p1 = tuple(parseFloats(self._p1.text(), 3))
            p2 = tuple(parseFloats(self._p2.text(), 3))
            normal = tuple(parseFloats(self._normal.text(), 3))
        except ValueError:
            return None
        if not any(normal):
            return None
        return {'type': self.seedType(), 'p1': p1, 'p2': p2, 'normal': normal,
                'radius': float(self._radius.value())}

    def setSeedGeometry(self, p1=None, p2=None, normal=None, radius=None):
        """Write dragged seed geometry into the fields (no ``seedEdited``)."""
        self._filling = True
        try:
            for edit, values in ((self._p1, p1), (self._p2, p2), (self._normal, normal)):
                if values is not None:
                    edit.setText(','.join(_fmt(v) for v in values))
            if radius is not None:
                self._radius.setValue(max(0.0, float(radius)))
        finally:
            self._filling = False
        self._geometryPlaced = True

    def seedProperties(self) -> dict:
        """The ``seed.*`` properties the fields hold now, as Save would write
        them (a preview trace uses them first); empty while a field is invalid."""
        if self.inputProblems():
            return {}
        return {key: value for key, value in self._values().items()
                if key.startswith('seed.') and key != 'seed.preview'}

    def _defaultCount(self, seedType) -> int:
        if seedType in ('', 'scaffold'):
            return max(1, int(getattr(self._item, 'maxNumberOfSamplePoints', 100) or 100))
        return 20

    #: GH RS (S-D9): the rows each seed type reads (sources.makeSeedPoints)
    SEED_ROWS = {'scaffold': ('count',),
                 'point': ('p1',),
                 'line': ('p1', 'p2', 'count', 'fromRake'),
                 'circle': ('p1', 'normal', 'radius', 'count'),
                 'planeGrid': ('p1', 'normal', 'radius', 'grid'),
                 'sphereCloud': ('p1', 'radius', 'count')}

    def _enableSeedRows(self, *unused):
        used = self.SEED_ROWS.get(self._seedType.currentData(), ())
        for name, widgets in (('p1', (self._p1,)), ('p2', (self._p2,)),
                              ('normal', (self._normal,)), ('radius', (self._radius,)),
                              ('count', (self._count,)), ('grid', (self._nx, self._ny)),
                              ('fromRake', (self._fromRake,))):
            for widget in widgets:
                widget.setEnabled(name in used)

    def _applyRakeSeed(self):
        from foamflow.base.scaffold.line_scaffold import LineScaffold
        from foamflow.base.scaffold.rake_scaffold import RakeScaffold
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

        rakes = [s for s in ScaffoldsDB().getScaffolds().values()
                 if isinstance(s, RakeScaffold)]
        legacyLines = [s for s in ScaffoldsDB().getScaffolds().values()
                       if isinstance(s, LineScaffold)
                       and not isinstance(s, RakeScaffold)]
        choices = rakes + legacyLines
        if not choices:
            QMessageBox.information(self, self.tr('Rake'),
                                    self.tr('No rakes are defined.'))
            return
        names = [s.name for s in choices]
        name, ok = QInputDialog.getItem(
            self, self.tr('Rake'), self.tr('Rake:'), names, 0, False)
        if not ok:
            return
        scaffold = choices[names.index(name)]
        self._seedType.setCurrentIndex(max(0, self._seedType.findData('line')))
        self._p1.setText(','.join([scaffold.point1X, scaffold.point1Y,
                                   scaffold.point1Z]))
        self._p2.setText(','.join([scaffold.point2X, scaffold.point2Y,
                                   scaffold.point2Z]))
        self._count.setValue(scaffold.numberOfSamples)
        self._geometryPlaced = True
        self.seedEdited.emit()


# ==== GW.6 lane E tail block (results/25, widget decision 2026-12-07) ====
# Seed shows only the rows the chosen type reads (SEED_ROWS, the same map
# that enables them), with per-type labels; Style and Colour merge into a
# 'Lines' box with only the chosen style's rows; pulse Speed / width hidden
# while Mode = Off; Terminal speed moves to a closed Advanced section.  Widgets
# are moved, never renamed; every value loads and saves as before.

#: per seed type, the label of each row it reads (results/25 decision)
_GW6_SEED_LABELS = {
    'point': {'p1': 'Point'},
    'line': {'p1': 'Point 1', 'p2': 'Point 2'},
    'circle': {'p1': 'Center', 'normal': 'Normal', 'radius': 'Radius'},
    'planeGrid': {'p1': 'Center', 'normal': 'Normal', 'radius': 'Half-extent'},
    'sphereCloud': {'p1': 'Center', 'radius': 'Radius'},
}


def _gw6SeedRowWidgets(self):
    return (('p1', self._p1), ('p2', self._p2), ('normal', self._normal),
            ('radius', self._radius), ('count', self._count))


def _gw6SyncSeedRows(self, *unused):
    from foamflow.view.results.disclosure import setRowVisible; from foamflow.view.widgets.xyz_boxes import rowWidget  # noqa: E702
    seedType = self._seedType.currentData()
    used = self.SEED_ROWS.get(seedType, ())
    labels = _GW6_SEED_LABELS.get(seedType, {})
    form = self._seedType.parentWidget().layout()
    for name, widget in _gw6SeedRowWidgets(self):
        setRowVisible(widget, name in used)
        label = form.labelForField(rowWidget(widget))
        if name in labels and label is not None:
            label.setText(self.tr(labels[name]))
    if self._gw6GridRow is not None:
        row, _role = form.getLayoutPosition(self._gw6GridRow)
        if row >= 0:
            form.setRowVisible(row, 'grid' in used)
    setRowVisible(self._fromRake, 'fromRake' in used)


def _gw6ResolvedStyle(self):
    style = self._style.currentData()
    return style or self._gw6GraphicStyle


def _gw6SyncStyleRows(self, *unused):
    from foamflow.view.results.disclosure import setRowVisible
    style = _gw6ResolvedStyle(self)
    setRowVisible(self._ribbonTwist, style == 'ribbon')
    for widget in (self._tubeRadius, self._tubeSides, self._tubeRadiusBy):
        setRowVisible(widget, style == 'tube')


def _gw6SyncPulseRows(self, *unused):
    from foamflow.view.results.disclosure import setRowVisible
    on = self._pulseMode.currentData() != 'off'
    setRowVisible(self._pulseSpeed, on)
    setRowVisible(self._pulseWidth, on)


def _gw6Regroup(self, graphic=None):
    from PySide6.QtWidgets import QDialogButtonBox as _Box, QFormLayout as _Form, QWidget as _W
    from foamflow.view.results.graphics.panel_layout import moveRow
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    # Grid nx x ny is a layout row; keep its handle for show / hide
    form = self._seedType.parentWidget().layout()
    self._gw6GridRow = None
    for child in form.children():
        if hasattr(child, 'indexOf') and child.indexOf(self._nx) >= 0:
            self._gw6GridRow = child
    # 'From Graphic' resolves to the graphic's own streamline type
    self._gw6GraphicStyle = getattr(getattr(graphic, 'streamlineType', None), 'value', 'ribbon')

    # ---- Lines: Style (+ its rows), Colour by last ----
    linesBox = self._style.parentWidget()
    linesBox.setTitle(self.tr('Lines'))
    linesBox.setObjectName('pathlinesLinesGroup')
    colourBox = self._colorMode.parentWidget()
    moveRow(linesBox.layout(), self.tr('Colour by'), self._colorMode)
    colourBox.hide()

    # ---- Advanced (closed): Terminal speed ----
    termBox = self._terminalSpeed.parentWidget()
    root = self.layout()
    advanced = CollapsibleGroup(self.tr('Advanced'), 'pathlinesAdvanced', self)
    body = _W()
    advForm = _Form(body)
    moveRow(advForm, self.tr('Terminal speed'), self._terminalSpeed)
    advanced.setBodyWidget(body)
    advanced.setCollapsed(True)
    termBox.hide()
    buttons = self.findChild(_Box)
    root.insertWidget(root.indexOf(buttons) if buttons is not None else root.count(), advanced)
    self._gw6Advanced = advanced

    self._seedType.currentIndexChanged.connect(lambda *a: _gw6SyncSeedRows(self))
    self._style.currentIndexChanged.connect(lambda *a: _gw6SyncStyleRows(self))
    self._pulseMode.currentIndexChanged.connect(lambda *a: _gw6SyncPulseRows(self))
    _gw6SyncSeedRows(self)
    _gw6SyncStyleRows(self)
    _gw6SyncPulseRows(self)


def _gw6WrapPathlines(cls):
    original = cls.__init__

    def __init__(self, parent, displayItem, bounds=None, graphic=None):
        original(self, parent, displayItem, bounds=bounds, graphic=graphic)
        _gw6Regroup(self, graphic)

    __init__.__name__ = '__init__'
    __init__.__qualname__ = f'{cls.__name__}.__init__'
    __init__.__wrapped__ = original
    cls.__init__ = __init__


_gw6WrapPathlines(PathlinesPanel)

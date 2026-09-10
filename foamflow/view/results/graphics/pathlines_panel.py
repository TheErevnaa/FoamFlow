#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fluent-style Pathlines panel (R2-T14, Part 3 spec).

Edits DisplayItem.properties consumed by DisplayControl's streamline
pipeline:
    seed.*  stream.*  tube.*  ribbon.twist  pulse.*
All controls persist via the schema-v24 properties element.
"""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLineEdit, QMessageBox, QPushButton,
                               QSpinBox, QVBoxLayout)

from foamflow.base.graphic import props_xml as P


def _vec3Edit(props, key, default):
    e = QLineEdit(','.join(str(x) for x in P.getFloats(props, key, default)))
    e.setObjectName('vec3EditE')
    e.setPlaceholderText('x,y,z')
    return e


class PathlinesPanel(QDialog):
    def __init__(self, parent, displayItem):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Pathlines'))
        self._item = displayItem
        props = displayItem.properties

        layout = QVBoxLayout(self)

        # ---- Seed ------------------------------------------------------
        seedBox = QGroupBox(self.tr('Seed'))
        form = QFormLayout(seedBox)
        self._seedType = QComboBox()
        self._seedType.setObjectName('seedType')
        for label, value in ((self.tr('Surface (scaffold)'), 'scaffold'),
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

        self._radius = QDoubleSpinBox(decimals=6, maximum=1e9)
        self._radius.setObjectName('radius')
        self._radius.setValue(P.getFloat(props, 'seed.radius', 0.1))
        form.addRow(self.tr('Radius / half-extent'), self._radius)

        self._count = QSpinBox(maximum=100000)
        self._count.setObjectName('count')
        self._count.setValue(P.getInt(props, 'seed.count', 20))
        form.addRow(self.tr('Count (N)'), self._count)

        hl = QHBoxLayout()
        self._nx = QSpinBox(maximum=1000)
        self._nx.setObjectName('nx')
        self._nx.setValue(P.getInt(props, 'seed.nx', 10))
        self._ny = QSpinBox(maximum=1000)
        self._ny.setObjectName('ny')
        self._ny.setValue(P.getInt(props, 'seed.ny', 10))
        hl.addWidget(self._nx)
        hl.addWidget(self._ny)
        form.addRow(self.tr('Grid nx × ny'), hl)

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
        for label, value in ((self.tr('From Graphic (legacy)'), ''),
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
        self._tubeRadius.setValue(P.getFloat(props, 'tube.radius', 0.005))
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
        colorBox = QGroupBox(self.tr('Color'))
        form = QFormLayout(colorBox)
        self._colorMode = QComboBox()
        self._colorMode.setObjectName('colorMode')
        for label, value in ((self.tr('Field (colormap)'), 'field'),
                             (self.tr('Time of flight'), 'tof'),
                             (self.tr('Seed / line ID'), 'seedId')):
            self._colorMode.addItem(label, value)
        idx = self._colorMode.findData(P.getStr(props, 'stream.colorMode', 'field'))
        self._colorMode.setCurrentIndex(max(0, idx))
        form.addRow(self.tr('Color by'), self._colorMode)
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

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def applyToItem(self):
        """Write panel values into displayItem.properties (call on accept)."""
        props = self._item.properties
        props['seed.type'] = self._seedType.currentData()
        for key, edit in (('seed.p1', self._p1), ('seed.p2', self._p2),
                          ('seed.normal', self._normal)):
            try:
                P.setFloats(props, key, [float(x) for x in edit.text().split(',')])
            except ValueError:
                pass
        props['seed.radius'] = str(self._radius.value())
        props['seed.count'] = str(self._count.value())
        props['seed.nx'] = str(self._nx.value())
        props['seed.ny'] = str(self._ny.value())
        props['seed.preview'] = 'true' if self._preview.isChecked() else 'false'
        props['stream.terminalSpeed'] = self._terminalSpeed.text() or '1e-12'
        props['stream.style'] = self._style.currentData()
        props['ribbon.twist'] = 'true' if self._ribbonTwist.isChecked() else 'false'
        props['tube.radius'] = str(self._tubeRadius.value())
        props['tube.sides'] = str(self._tubeSides.value())
        props['tube.radiusByArray'] = self._tubeRadiusBy.text().strip()
        props['stream.colorMode'] = self._colorMode.currentData()
        props['pulse.mode'] = self._pulseMode.currentData()
        props['pulse.speed'] = str(self._pulseSpeed.value())
        props['pulse.width'] = str(self._pulseWidth.value())
        self._item.itemType = 'pathlines'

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
                                    self.tr('No rake scaffolds are defined.'))
            return
        names = [s.name for s in choices]
        name, ok = QInputDialog.getItem(
            self, self.tr('Rake'), self.tr('Rake scaffold:'), names, 0, False)
        if not ok:
            return
        scaffold = choices[names.index(name)]
        self._seedType.setCurrentIndex(max(0, self._seedType.findData('line')))
        self._p1.setText(','.join([scaffold.point1X, scaffold.point1Y,
                                   scaffold.point1Z]))
        self._p2.setText(','.join([scaffold.point2X, scaffold.point2Y,
                                   scaffold.point2Z]))
        self._count.setValue(scaffold.numberOfSamples)

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QDoubleValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QWidget)

from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

from widgets.async_message_box import AsyncMessageBox

from .plane_scaffold_dialog_ui import Ui_PlaneScaffoldDialog
from .point_pick_helper import PointPickController


class PlaneScaffoldDialog(QDialog):
    def __init__(self, parent, plane: PlaneScaffold, isNew=False):
        super().__init__(parent)

        self._ui = Ui_PlaneScaffoldDialog()
        self._ui.setupUi(self)

        self._plane = plane

        if isNew:
            self._ui.ok.setText('Create')

        self._ui.name.setValidator(QRegularExpressionValidator(QRegularExpression('^[A-Za-z_][A-Za-z0-9_-]*')))

        self._ui.originX.setValidator(QDoubleValidator())
        self._ui.originY.setValidator(QDoubleValidator())
        self._ui.originZ.setValidator(QDoubleValidator())

        self._ui.normalX.setValidator(QDoubleValidator())
        self._ui.normalY.setValidator(QDoubleValidator())
        self._ui.normalZ.setValidator(QDoubleValidator())

        self._ui.name.setText(plane.name)

        self._ui.originX.setText(plane.originX)
        self._ui.originY.setText(plane.originY)
        self._ui.originZ.setText(plane.originZ)

        self._ui.normalX.setText(plane.normalX)
        self._ui.normalY.setText(plane.normalY)
        self._ui.normalZ.setText(plane.normalZ)

        # ---- plane constructors (G1-T3, S-1) ---------------------------
        self._pickController = PointPickController(self)

        self._constructorBox = QGroupBox(self.tr('Constructor helpers'))
        self._form = QFormLayout(self._constructorBox)
        form = self._form

        self._constructor = QComboBox()
        self._constructor.setObjectName('constructor')
        for label, value in ((self.tr('Point + normal (direct)'), 'direct'),
                             (self.tr('Two points (origin to normal)'), '2point'),
                             (self.tr('Three points'), '3point'),
                             ('XY (z = offset)', 'xy'),
                             ('YZ (x = offset)', 'yz'),
                             ('ZX (y = offset)', 'zx')):
            self._constructor.addItem(label, value)
        form.addRow(self.tr('Construct from'), self._constructor)

        # Point 1 is the Origin above; pick it straight into the origin fields.
        self._pickP1 = self._pickController.button(
            self._ui.originX, self._ui.originY, self._ui.originZ,
            self.tr('Pick Point 1 (origin)'))
        form.addRow(self.tr('Point 1 = Origin'), self._pickP1)

        self._p2 = QLineEdit()
        self._p2.setObjectName('p2')
        self._p2.setPlaceholderText('x,y,z')
        self._p2Row = self._rowWithPick(self._p2, self._pickController.vectorButton(self._p2))
        self._p3 = QLineEdit()
        self._p3.setObjectName('p3')
        self._p3.setPlaceholderText('x,y,z')
        self._p3Row = self._rowWithPick(self._p3, self._pickController.vectorButton(self._p3))
        form.addRow(self.tr('Point 2'), self._p2Row)
        form.addRow(self.tr('Point 3'), self._p3Row)

        self._offset = QLineEdit('0')
        self._offset.setObjectName('offset')
        self._offset.setValidator(QDoubleValidator())
        form.addRow(self.tr('Axis offset'), self._offset)

        self._status = QLabel()
        self._status.setWordWrap(True)
        form.addRow(self._status)

        self._flip = QPushButton(self.tr('Flip normal'))
        self._flip.setObjectName('flip')
        self._flip.setToolTip(self.tr(
            'Reverse the plane normal without moving the plane.'))
        form.addRow(self._flip)

        self._bounded = QCheckBox(self.tr('Bounded (clip to box)'))
        self._bounded.setObjectName('bounded')
        self._bounded.setChecked(plane.bounded)
        form.addRow(self._bounded)
        self._boundsMin = QLineEdit(
            f'{plane.boundsMinX},{plane.boundsMinY},{plane.boundsMinZ}')
        self._boundsMin.setObjectName('boundsMin')
        self._boundsMax = QLineEdit(
            f'{plane.boundsMaxX},{plane.boundsMaxY},{plane.boundsMaxZ}')
        self._boundsMax.setObjectName('boundsMax')
        form.addRow(self.tr('Bounds min (x,y,z)'), self._boundsMin)
        form.addRow(self.tr('Bounds max (x,y,z)'), self._boundsMax)

        self.layout().insertWidget(self.layout().count() - 1, self._constructorBox)

        self._connectSignalsSlots()
        self._updateConstructorVisibility()

    def _rowWithPick(self, lineEdit, pickButton) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(lineEdit)
        row.addWidget(pickButton)
        return container

    @staticmethod
    def _parseVec(text):
        parts = [float(x) for x in text.split(',')]
        if len(parts) != 3:
            raise ValueError(text)
        return parts

    @staticmethod
    def _setVecFields(xEdit, yEdit, zEdit, vec):
        xEdit.setText(f'{vec[0]:g}')
        yEdit.setText(f'{vec[1]:g}')
        zEdit.setText(f'{vec[2]:g}')

    def _origin(self):
        return [float(self._ui.originX.text()), float(self._ui.originY.text()),
                float(self._ui.originZ.text())]

    def _updateConstructorVisibility(self):
        kind = self._constructor.currentData()
        pointConstruct = kind in ('2point', '3point')
        threePoint = kind == '3point'
        axisAligned = kind in ('xy', 'yz', 'zx')

        self._form.setRowVisible(
            self._pickP1, kind in ('direct', '2point', '3point'))
        self._form.setRowVisible(self._p2Row, pointConstruct)
        self._form.setRowVisible(self._p3Row, threePoint)
        self._form.setRowVisible(self._offset, axisAligned)
        self._form.setRowVisible(
            self._status, pointConstruct or axisAligned)

        self._applyConstructor()

    def _applyConstructor(self):
        """Compute origin/normal from the selected constructor inputs."""
        kind = self._constructor.currentData()
        if kind == 'direct':
            self._status.clear()
            return

        try:
            if kind in ('2point', '3point'):
                p1 = self._origin()
                p2 = self._parseVec(self._p2.text())
                if kind == '3point':
                    p3 = self._parseVec(self._p3.text())
            else:
                offset = float(self._offset.text() or '0')
        except ValueError:
            self._status.setText(self.tr('Enter valid x, y, z numbers for all required points.'))
            return

        if kind == '2point':
            n = [p2[i] - p1[i] for i in range(3)]
            if all(abs(c) < 1e-30 for c in n):
                self._status.setText(self.tr(
                    'The two points must be different to define a normal.'))
                return
            self._setVecFields(
                self._ui.normalX, self._ui.normalY, self._ui.normalZ, n)
            self._status.setText(self.tr(
                'Normal points from Point 1 toward Point 2.'))
        elif kind == '3point':
            u = [p2[i] - p1[i] for i in range(3)]
            v = [p3[i] - p1[i] for i in range(3)]
            n = [u[1] * v[2] - u[2] * v[1],
                 u[2] * v[0] - u[0] * v[2],
                 u[0] * v[1] - u[1] * v[0]]
            if all(abs(c) < 1e-30 for c in n):
                self._status.setText(self.tr('The three points are collinear, so they do not define a plane.'))
                return
            self._setVecFields(self._ui.normalX, self._ui.normalY, self._ui.normalZ, n)
            self._status.setText(self.tr('Normal computed from the three points.'))
        else:
            axis = {'xy': 2, 'yz': 0, 'zx': 1}[kind]
            normal = [0.0, 0.0, 0.0]
            normal[axis] = 1.0
            origin = [0.0, 0.0, 0.0]
            origin[axis] = offset
            self._setVecFields(self._ui.originX, self._ui.originY, self._ui.originZ, origin)
            self._setVecFields(self._ui.normalX, self._ui.normalY, self._ui.normalZ, normal)
            self._status.setText(self.tr('Origin and normal set for the {0} plane.').format(kind.upper()))

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._okClicked)
        self._ui.cancel.clicked.connect(self._cancelClicked)

        self._constructor.currentIndexChanged.connect(self._updateConstructorVisibility)
        self._flip.clicked.connect(self._flipNormal)
        self._p2.editingFinished.connect(self._applyConstructor)
        self._p3.editingFinished.connect(self._applyConstructor)
        self._offset.editingFinished.connect(self._applyConstructor)
        self._ui.originX.editingFinished.connect(self._applyConstructor)
        self._ui.originY.editingFinished.connect(self._applyConstructor)
        self._ui.originZ.editingFinished.connect(self._applyConstructor)
        self._pickController.picked.connect(self._applyConstructor)

    def _flipNormal(self):
        try:
            normal = [-float(self._ui.normalX.text()),
                      -float(self._ui.normalY.text()),
                      -float(self._ui.normalZ.text())]
        except ValueError:
            self._status.setText(self.tr('Enter a valid normal before flipping.'))
            return
        self._setVecFields(
            self._ui.normalX, self._ui.normalY, self._ui.normalZ, normal)
        self._status.setText(self.tr('Plane normal reversed.'))

    @qasync.asyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        self._plane.name = self._ui.name.text()

        self._plane.originX = self._ui.originX.text()
        self._plane.originY = self._ui.originY.text()
        self._plane.originZ = self._ui.originZ.text()

        self._plane.normalX = self._ui.normalX.text()
        self._plane.normalY = self._ui.normalY.text()
        self._plane.normalZ = self._ui.normalZ.text()

        # bounded extents (G1-T3)
        self._plane.bounded = self._bounded.isChecked()
        try:
            bmin = self._parseVec(self._boundsMin.text())
            bmax = self._parseVec(self._boundsMax.text())
            (self._plane.boundsMinX, self._plane.boundsMinY,
             self._plane.boundsMinZ) = (f'{v:g}' for v in bmin)
            (self._plane.boundsMaxX, self._plane.boundsMaxY,
             self._plane.boundsMaxZ) = (f'{v:g}' for v in bmax)
        except ValueError:
            if self._plane.bounded:
                await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                 self.tr('Bounds must be x,y,z numbers.'))
                return

        self.accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        self.reject()

    async def _valid(self) -> bool:
        name = self._ui.name.text()
        if ScaffoldsDB().nameDuplicates(self._plane.uuid, name):
            await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                self.tr('Surface Name already exists.'))
            return False

        return True

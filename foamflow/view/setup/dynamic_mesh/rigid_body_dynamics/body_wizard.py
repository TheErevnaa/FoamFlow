#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Guided rigid-body authoring wizard."""

from __future__ import annotations

import qasync

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout,
)

from foamflow.base.dynamic_mesh.rigid_body_dynamics import Body, Joint, JointType
from foamflow.base.xml_helper import Vector
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.widgets.multi_selector_dialog import MultiSelectorDialog
from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.async_message_box import AsyncMessageBox
from widgets.pfloat_line_edit import PFloatLineEdit

from .inertia_helper import boxInertia, cylinderInertia, sphereInertia
from .orientation_helper import identityOrientation


class BodyWizard(QDialog):
    def __init__(self, parent, body: Body, existingNames: set[str]):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Guided Rigid Body'))
        self._body = body
        self._existingNames = existingNames
        self._boundaries = list(body.boundaries)
        self._dialog = None
        self._buildUi()
        self._refreshBoundaryLabel()

    def _buildUi(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self._name = QLineEdit(self._body.name)
        self._name.setObjectName('name')
        self._mass = PFloatLineEdit(str(self._body.mass or '1'))
        self._mass.setObjectName('mass')
        self._com = VectorWidget(self)
        self._com.setObjectName('com')
        self._com.setVector(self._body.centerOfMass)
        self._selectBoundaries = QPushButton(self.tr('Select Boundaries'))
        self._selectBoundaries.setObjectName('selectBoundaries')
        self._boundaryLabel = QLabel('')

        self._shape = QComboBox(self)
        self._shape.setObjectName('shape')
        self._shape.addItem(self.tr('Box'), 'box')
        self._shape.addItem(self.tr('Cylinder'), 'cylinder')
        self._shape.addItem(self.tr('Sphere'), 'sphere')
        self._dimA = PFloatLineEdit('1')
        self._dimA.setObjectName('dimA')
        self._dimB = PFloatLineEdit('1')
        self._dimB.setObjectName('dimB')
        self._dimC = PFloatLineEdit('1')
        self._dimC.setObjectName('dimC')
        self._cylinderAxis = QComboBox(self)
        self._cylinderAxis.setObjectName('cylinderAxis')
        for axis in ('x', 'y', 'z'):
            self._cylinderAxis.addItem(axis.upper(), axis)

        self._jointPreset = QComboBox(self)
        self._jointPreset.setObjectName('jointPreset')
        self._jointPreset.addItem(self.tr('Free'), 'free')
        self._jointPreset.addItem(self.tr('Spherical'), 'spherical')
        self._jointPreset.addItem(self.tr('Prismatic X'), 'prismatic-x')
        self._jointPreset.addItem(self.tr('Prismatic Y'), 'prismatic-y')
        self._jointPreset.addItem(self.tr('Prismatic Z'), 'prismatic-z')
        self._jointPreset.addItem(self.tr('Revolute X'), 'revolute-x')
        self._jointPreset.addItem(self.tr('Revolute Y'), 'revolute-y')
        self._jointPreset.addItem(self.tr('Revolute Z'), 'revolute-z')

        form.addRow(self.tr('Name'), self._name)
        form.addRow(self.tr('Boundaries'), self._selectBoundaries)
        form.addRow('', self._boundaryLabel)
        form.addRow(self.tr('Mass'), self._mass)
        form.addRow(self.tr('Centre of Mass'), self._com)
        form.addRow(self.tr('Inertia Shape'), self._shape)
        form.addRow(self.tr('Dimension A'), self._dimA)
        form.addRow(self.tr('Dimension B'), self._dimB)
        form.addRow(self.tr('Dimension C'), self._dimC)
        form.addRow(self.tr('Cylinder Axis'), self._cylinderAxis)
        form.addRow(self.tr('Joint'), self._jointPreset)

        self._buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(self._buttonBox)

        self._selectBoundaries.clicked.connect(self._selectBoundariesClicked)
        self._shape.currentIndexChanged.connect(self._updateShapeFields)
        self._buttonBox.accepted.connect(self._accept)
        self._buttonBox.rejected.connect(self.reject)
        self._updateShapeFields()

    def _updateShapeFields(self):
        shape = self._shape.currentData()
        self._dimB.setEnabled(shape in ('box', 'cylinder'))
        self._dimC.setEnabled(shape == 'box')
        self._cylinderAxis.setEnabled(shape == 'cylinder')

    def _refreshBoundaryLabel(self):
        if not self._boundaries:
            self._boundaryLabel.setText(self.tr('No boundaries selected'))
            return
        names = []
        for bcid in self._boundaries:
            try:
                names.append(BoundaryDB.getBoundaryText(bcid))
            except Exception:
                names.append(str(bcid))
        self._boundaryLabel.setText(', '.join(names))

    @qasync.asyncSlot()
    async def _selectBoundariesClicked(self):
        self._dialog = MultiSelectorDialog(
            self, self.tr('Select Boundaries'), BoundaryDB.getBoundarySelectorItems(), self._boundaries)
        self._dialog.accepted.connect(self._boundariesChanged)
        self._dialog.open()

    def _boundariesChanged(self):
        self._boundaries = self._dialog.selectedItems()
        self._refreshBoundaryLabel()

    @qasync.asyncSlot()
    async def _accept(self):
        name = self._name.text().strip()
        if not name:
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr('Body name is required.'))
            return
        if name in self._existingNames:
            await AsyncMessageBox().warning(
                self, self.tr('Warning'), self.tr('The name "{0}" is already in use.').format(name))
            return
        if not self._boundaries:
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr('Select at least one boundary.'))
            return

        try:
            mass = self._mass.pFloat(self.tr('Mass'), low=0, lowInclusive=False)
            centre = self._com.vector(self.tr('Centre of Mass'))
            a = float(self._dimA.pFloat(self.tr('Dimension A'), low=0, lowInclusive=False))
            b = float(self._dimB.pFloat(self.tr('Dimension B'), low=0, lowInclusive=False))
            c = float(self._dimC.pFloat(self.tr('Dimension C'), low=0, lowInclusive=False))
        except ValueError as exc:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(exc))
            return

        shape = self._shape.currentData()
        mass_float = float(mass)
        if shape == 'box':
            inertia = boxInertia(mass_float, a, b, c)
        elif shape == 'cylinder':
            inertia = cylinderInertia(mass_float, a, b, self._cylinderAxis.currentData())
        else:
            inertia = sphereInertia(mass_float, a)

        self._body.name = name
        self._body.mass = mass
        self._body.centerOfMass = centre
        self._body.localOrigin = centre
        self._body.orientation = identityOrientation()
        self._body.momentOfInertia = inertia
        self._body.boundaries = self._boundaries
        self._body.joints = self._buildJointPreset()
        self.accept()

    def _buildJointPreset(self) -> list[Joint]:
        preset = self._jointPreset.currentData()
        if preset == 'free':
            return []
        if preset == 'spherical':
            return [Joint(jointType=JointType.SPHERICAL)]
        kind, axis = preset.split('-', 1)
        vector = {
            'x': Vector.xUnit(),
            'y': Vector.yUnit(),
            'z': Vector.zUnit(),
        }[axis]
        if kind == 'prismatic':
            return [Joint(jointType=JointType.PRISMATIC, direction=vector)]
        return [Joint(jointType=JointType.REVOLUTE, axis=vector)]

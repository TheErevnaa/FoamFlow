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
from foamflow.commands.dynamic_mesh import rbd_rules
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.widgets.multi_selector_dialog import MultiSelectorDialog
from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.async_message_box import AsyncMessageBox
from widgets.pfloat_line_edit import PFloatLineEdit

from .widget_values import vector_texts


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
        self._mass = PFloatLineEdit('' if self._body.mass is None else str(self._body.mass))     # Q-DMPHYS-12
        self._mass.setObjectName('mass')
        self._com = VectorWidget(self)
        self._com.setObjectName('com')
        for _c in (self._com._x, self._com._y, self._com._z): _c.setText('')   # Q-DMPHYS-17: blank, required (rigidBodyInertiaI.H:68)
        self._selectBoundaries = QPushButton(self.tr('Select Boundaries'))
        self._selectBoundaries.setObjectName('selectBoundaries')
        self._boundaryLabel = QLabel('')

        self._shape = QComboBox(self)
        self._shape.setObjectName('shape')
        self._shape.addItem(self.tr('Box'), 'box')
        self._shape.addItem(self.tr('Cylinder'), 'cylinder')
        self._shape.addItem(self.tr('Sphere'), 'sphere')
        self._dimA = PFloatLineEdit('')     # Q-DMPHYS-19: blank, required where the shape uses it
        self._dimA.setObjectName('dimA')
        self._dimB = PFloatLineEdit('')
        self._dimB.setObjectName('dimB')
        self._dimC = PFloatLineEdit('')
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
            self, self.tr('Select Boundaries'), BoundaryDB.getMovingBodyBoundarySelectorItems(), self._boundaries)
        self._dialog.accepted.connect(self._boundariesChanged)
        self._dialog.open()

    def _boundariesChanged(self):
        self._boundaries = self._dialog.selectedItems()
        self._refreshBoundaryLabel()

    def values(self) -> dict:
        """The wizard as plain values (dynamic_mesh.rigid_body.body.add)."""
        return {'name': self._name.text(), 'boundaries': list(self._boundaries), 'mass': self._mass.text(),
                'center_of_mass': vector_texts(self._com), 'shape': self._shape.currentData(),
                'dim_a': self._dimA.text(), 'dim_b': self._dimB.text(), 'dim_c': self._dimC.text(),
                'cylinder_axis': self._cylinderAxis.currentData(), 'joint_preset': self._jointPreset.currentData()}

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_wizard): name, boundaries, mass,
        centre and dimensions are checked in that order; the inertia follows the shape, the
        joints the preset."""
        try:
            rbd_rules.apply_wizard(self._body, self.values(), self._existingNames)
        except ValueError as exc:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(exc))
            return
        self.accept()

    def _buildJointPreset(self) -> list[Joint]:
        return rbd_rules.preset_joints(self._jointPreset.currentData())


# T8-S7 A5-1 (2026-11-23), at the tail (FF-H712): the mesh deformation range of the body, as the
# Body dialog's Mesh Deformation Range group names it. OpenFOAM 13 reads innerDistance and
# outerDistance with no default (rigidBodyMeshMotion.C:120-121): both open blank and are required,
# the Outer Distance greater than the Offset from surface (rbd_rules.apply_wizard, the rule
# dynamic_mesh.rigid_body.body.add applies).
_BodyWizard_buildUi_no_range = BodyWizard._buildUi
_BodyWizard_values_no_range = BodyWizard.values


def _BodyWizard_buildUi(self):
    _BodyWizard_buildUi_no_range(self)
    from foamflow.view.widgets.layout_items import layoutAt
    form = layoutAt(self.layout(), 0)
    self._deformationOffset = PFloatLineEdit('')
    self._deformationOffset.setObjectName('deformationOffset')
    self._deformationOffset.setToolTip(self.tr(
        'innerDistance: the mesh closer than this to the body moves rigidly with it. Required '
        '(OpenFOAM 13 has no default).'))
    self._deformationDistance = PFloatLineEdit('')
    self._deformationDistance.setObjectName('deformationDistance')
    self._deformationDistance.setToolTip(self.tr(
        'outerDistance: the mesh farther than this from the body does not move. Required, and greater '
        'than the Offset from surface.'))
    form.addRow(self.tr('Offset from surface (m)'), self._deformationOffset)
    form.addRow(self.tr('Outer Distance (m)'), self._deformationDistance)


def _BodyWizard_values(self) -> dict:
    out = _BodyWizard_values_no_range(self)
    out.update(deformation_offset=self._deformationOffset.text(),
               deformation_distance=self._deformationDistance.text())
    return out


def _rebind(cls, name, fn):
    """The class's own method becomes ``fn``, wrapping the one it replaces (``fn.__wrapped__``)."""
    from functools import update_wrapper
    setattr(cls, name, update_wrapper(fn, getattr(cls, name)))


_rebind(BodyWizard, '_buildUi', _BodyWizard_buildUi)
_rebind(BodyWizard, 'values', _BodyWizard_values)


# GW.6 widget decision dynmesh/24_rb_body_wizard (2026-12-07), at the tail (FF-H712: lines 17 and
# 102-103 are cited). The flat rows become four boxes: 'Body' (Name, Boundaries with its status
# under the button), 'Mass and inertia' (Mass, Centre of Mass, Inertia Shape, then only the chosen
# shape's dimensions under their own names), 'Motion' (Joint) and 'Mesh Deformation Range'. Box:
# Side A / B / C; Cylinder: Radius (A), Length (B), Cylinder Axis; Sphere: Radius (A). A dimension
# the shape does not use is hidden (it was greyed); it keeps its text and values() reads it as before.
_BodyWizard_buildUi_flat = BodyWizard._buildUi
_BodyWizard_updateShape_flat = BodyWizard._updateShapeFields

_GW6_DIM_LABELS = {
    'box': ('Side A (m)', 'Side B (m)', 'Side C (m)'),
    'cylinder': ('Radius (m)', 'Length (m)', 'Side C (m)'),
    'sphere': ('Radius (m)', 'Side B (m)', 'Side C (m)'),
}


def _BodyWizard_buildUi_grouped(self):
    self._gw6Grouped = False
    _BodyWizard_buildUi_flat(self)
    from PySide6.QtWidgets import QFormLayout, QGroupBox, QVBoxLayout, QWidget
    from foamflow.view.setup.themed_style import mutedStyle
    from foamflow.view.widgets.layout_items import layoutAt
    flat = layoutAt(self.layout(), 0)
    fields = (self._name, self._selectBoundaries, self._boundaryLabel, self._mass, self._com, self._shape,
              self._dimA, self._dimB, self._dimC, self._cylinderAxis, self._jointPreset,
              self._deformationOffset, self._deformationDistance)
    for w in fields:     # the flat rows' labels go; each field gets a labelled row in its box
        label = flat.labelForField(w)
        if label is not None:
            label.hide()
            label.deleteLater()

    def box(objectName, title):
        group = QGroupBox(self.tr(title), self)
        group.setObjectName(objectName)
        return group, QFormLayout(group)

    def label(objectName, text):
        from PySide6.QtWidgets import QLabel
        w = QLabel(self.tr(text), self)
        w.setObjectName(objectName)
        return w

    body, bodyForm = box('bodyGroup', 'Body')
    bodyForm.addRow(self.tr('Name'), self._name)
    boundaries = QWidget(body)
    boundaries.setObjectName('boundariesCell')
    cell = QVBoxLayout(boundaries)
    cell.setContentsMargins(0, 0, 0, 0)
    cell.addWidget(self._selectBoundaries)
    cell.addWidget(self._boundaryLabel)
    self._boundaryLabel.setObjectName('boundaryStatus')
    self._boundaryLabel.setWordWrap(True)
    mutedStyle(self._boundaryLabel, 'font-style: italic;')
    bodyForm.addRow(self.tr('Boundaries'), boundaries)

    inertia, inertiaForm = box('massInertiaGroup', 'Mass and inertia')
    inertiaForm.addRow(self.tr('Mass (kg)'), self._mass)
    inertiaForm.addRow(self.tr('Centre of Mass (m)'), self._com)
    inertiaForm.addRow(self.tr('Inertia Shape'), self._shape)
    self._dimALabel = label('dimALabel', 'Side A (m)')
    self._dimBLabel = label('dimBLabel', 'Side B (m)')
    self._dimCLabel = label('dimCLabel', 'Side C (m)')
    inertiaForm.addRow(self._dimALabel, self._dimA)
    inertiaForm.addRow(self._dimBLabel, self._dimB)
    inertiaForm.addRow(self._dimCLabel, self._dimC)
    inertiaForm.addRow(self.tr('Cylinder Axis'), self._cylinderAxis)
    self._inertiaForm = inertiaForm

    motion, motionForm = box('motionGroup', 'Motion')
    motionForm.addRow(self.tr('Joint'), self._jointPreset)

    deformation, deformationForm = box('deformationGroup', 'Mesh Deformation Range')
    deformationForm.addRow(self.tr('Offset from surface (m)'), self._deformationOffset)
    deformationForm.addRow(self.tr('Outer Distance (m)'), self._deformationDistance)

    outer = self.layout()
    at = outer.indexOf(self._buttonBox)
    for i, group in enumerate((body, inertia, motion, deformation)):
        outer.insertWidget(at + i, group)
    self._gw6Grouped = True
    self._updateShapeFields()


def _BodyWizard_updateShape_grouped(self):
    _BodyWizard_updateShape_flat(self)
    if not getattr(self, '_gw6Grouped', False):
        return
    shape = self._shape.currentData()
    a, b, c = _GW6_DIM_LABELS.get(shape, _GW6_DIM_LABELS['box'])
    self._dimALabel.setText(self.tr(a))
    self._dimBLabel.setText(self.tr(b))
    self._dimCLabel.setText(self.tr(c))
    form = self._inertiaForm
    form.setRowVisible(self._dimB, shape in ('box', 'cylinder'))
    form.setRowVisible(self._dimC, shape == 'box')
    form.setRowVisible(self._cylinderAxis, shape == 'cylinder')
    self.adjustSize()


_rebind(BodyWizard, '_buildUi', _BodyWizard_buildUi_grouped)
_rebind(BodyWizard, '_updateShapeFields', _BodyWizard_updateShape_grouped)

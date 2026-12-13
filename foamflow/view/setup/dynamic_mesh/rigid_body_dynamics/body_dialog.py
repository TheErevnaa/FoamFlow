#!/usr/bin/env python
# -*- coding: utf-8 -*-

from copy import deepcopy
from uuid import UUID, uuid4

from PySide6.QtCore import QSize
import qasync

from PySide6.QtWidgets import QComboBox, QDialog, QMenu, QListWidgetItem

from foamflow.base.dynamic_mesh.restraint import Restraint, RestraintType, rigidBodyRestraintTypes
from foamflow.base.dynamic_mesh.rigid_body_dynamics import Body, BodyType, Joint, JointType
from foamflow.base.event_bus import EventBus
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.setup.dynamic_mesh.restraints.restraint_dialogs import RESTRAINT_DIALOGS, RotationalSpringDialog
from foamflow.view.setup.dynamic_mesh.restraints.restraint_widget import RESTRAINT_TYPE_NAMES, RestraintWidget
from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.joint_widget import JointWidget, JOINT_TYPE_NAMES
from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.joint_dialogs import JOINT_DIALOGS
from foamflow.view.widgets.multi_selector_dialog import MultiSelectorDialog
from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.pfloat_line_edit import PFloatLineEdit
from foamflow.commands.dynamic_mesh import rbd_rules
from widgets.async_message_box import AsyncMessageBox

from .body_dialog_ui import Ui_BodyDialog
from foamflow.view.setup.themed_style import mutedStyle


class BodyDialog(QDialog):
    NONE_UUID = UUID(int=0)

    def __init__(self, parent, body: Body, existingBodies: list[tuple[UUID, str]]):
        """
        existingBodies: list of (uuid, name) tuples for all bodies except this one,
                        used for parent selection.
        """
        super().__init__(parent)

        self._ui = Ui_BodyDialog()
        self._ui.setupUi(self)
        for _name in ('Ixx', 'Ixy', 'Ixz', 'Iyx', 'Iyy', 'Iyz', 'Izx', 'Izy', 'Izz'):
            mutedStyle(getattr(self._ui, f'moiLabel{_name}'), 'font-size: 8pt;')
        # the inertia tensor is symmetric: the lower triangle is never stored, so it is not shown
        for _w in ('moi10', 'moi20', 'moi21', 'moiLabelIyx', 'moiLabelIzx', 'moiLabelIzy'):
            getattr(self._ui, _w).setVisible(False)
        # the long axis labels wrap instead of clipping (UI-A-004)
        self._ui.comLabel.setMinimumWidth(110)
        self._ui.corLabel.setMinimumWidth(110)

        self._body = body
        self._joints = [deepcopy(j) for j in body.joints]
        self._restraints = [deepcopy(r) for r in body.restraints]
        self._boundaries = list(body.boundaries)
        self._existingNames = {bName for bUuid, bName in existingBodies if bUuid != body.uuid}
        self._dialog = None

        # Name and Parent
        self._ui.name.setText(body.name)
        self._ui.parentCombo.addItem(self.tr('None'), self.NONE_UUID)
        for bUuid, bName in existingBodies:
            if bUuid != body.uuid:
                self._ui.parentCombo.addItem(bName, bUuid)
        idx = self._ui.parentCombo.findData(body.parent)
        if idx >= 0:
            self._ui.parentCombo.setCurrentIndex(idx)

        # Mass Properties
        self._ui.mass.setText('' if body.mass is None else str(body.mass))     # Q-DMPHYS-12: blank = not entered
        self._ui.com.setVector(body.centerOfMass)
        self._ui.localOrigin.setVector(body.localOrigin)

        # Orientation Tensor
        oriEdits = [
            [self._ui.ori00, self._ui.ori01, self._ui.ori02],
            [self._ui.ori10, self._ui.ori11, self._ui.ori12],
            [self._ui.ori20, self._ui.ori21, self._ui.ori22],
        ]
        for i in range(3):
            for j in range(3):
                oriEdits[i][j].setPFloat(body.orientation[i * 3 + j])

        # Moment of Inertia Tensor

        self._ui.moi00.setText('' if body.momentOfInertia[0] is None else str(body.momentOfInertia[0]))
        self._ui.moi01.setText('' if body.momentOfInertia[1] is None else str(body.momentOfInertia[1]))
        self._ui.moi02.setText('' if body.momentOfInertia[2] is None else str(body.momentOfInertia[2]))
        self._ui.moi11.setText('' if body.momentOfInertia[3] is None else str(body.momentOfInertia[3]))
        self._ui.moi12.setText('' if body.momentOfInertia[4] is None else str(body.momentOfInertia[4]))
        self._ui.moi22.setText('' if body.momentOfInertia[5] is None else str(body.momentOfInertia[5]))

        # Mesh Deformation
        self._ui.deformationOffset.setPFloat(body.deformationOffset)
        self._ui.deformationDistance.setPFloat(body.deformationDistance)

        self._buildBodyTypeFields(body, existingBodies)

        # Add Joint menu
        jointMenu = QMenu(self._ui.addJointButton)
        for jt in JointType:
            action = jointMenu.addAction(JOINT_TYPE_NAMES[jt])
            action.triggered.connect(lambda checked=False, jtype=jt: self._addJoint(jtype))
        self._ui.addJointButton.setMenu(jointMenu)

        # Add Restraint menu
        restraintMenu = QMenu(self._ui.addRestraintButton)
        for rt in rigidBodyRestraintTypes():
            action = restraintMenu.addAction(RESTRAINT_TYPE_NAMES[rt])
            action.triggered.connect(lambda checked=False, rtype=rt: self._addRbdRestraint(rtype))
        self._ui.addRestraintButton.setMenu(restraintMenu)

        self._setBoundaries(self._boundaries)
        self._connectSignalsSlots()
        self._loadJoints()
        self._loadRbdRestraints()

    BODY_TYPE_NAMES = {
        BodyType.RIGID_BODY: 'Rigid body (mass, inertia)',
        BodyType.CUBOID: 'Cuboid (mass, side lengths)',
        BodyType.SPHERE: 'Sphere (mass, radius)',
        BodyType.MASSLESS_BODY: 'Massless body',
    }

    def _buildBodyTypeFields(self, body: Body, existingBodies):
        """Optional v13 body type and mergeWith (rigidBody.C:77, rigidBodyModel.C:186)."""
        # No group of their own: _gw6RelayoutBody puts Merge with in 'Body' and Type,
        # Side lengths L and Radius in 'Mass and inertia' (the old bodyTypeGroup shell is gone,
        # owner yes 2026-12-08).
        self._bodyTypeCombo = QComboBox(self)
        self._bodyTypeCombo.setObjectName('bodyTypeCombo')
        for bt in BodyType:
            self._bodyTypeCombo.addItem(self.tr(self.BODY_TYPE_NAMES[bt]), bt)
        self._cuboidSize = VectorWidget(self)
        self._cuboidSize.setObjectName('cuboidSize')
        self._cuboidSize.setVector(body.cuboidSize)
        self._sphereRadius = PFloatLineEdit(self)
        self._sphereRadius.setObjectName('sphereRadius')
        self._sphereRadius.setPFloat(body.sphereRadius)
        self._mergeCombo = QComboBox(self)
        self._mergeCombo.setObjectName('mergeWithCombo')
        self._mergeCombo.addItem(self.tr('None (joined to the parent)'), self.NONE_UUID)
        for bUuid, bName in existingBodies:
            if bUuid != body.uuid:
                self._mergeCombo.addItem(bName, bUuid)
        # The four fields get their labelled rows in _gw6RelayoutBody:
        #   Type           -> bodyTypeRow     (Mass and inertia)
        #   Side lengths L -> cuboidSizeRow   (Mass and inertia, Cuboid only)
        #   Radius         -> sphereRadiusRow (Mass and inertia, Sphere only)
        #   Merge with     -> mergeWithLabel + mergeWithCombo in the Body grid
        self._bodyTypeCombo.setCurrentIndex(self._bodyTypeCombo.findData(body.bodyType))
        # FA-A06-2: findData compares a Python UUID by identity, so a reloaded or
        # deep-copied body never matched and OK wrote None; compare the values.
        idx = next((i for i in range(self._mergeCombo.count())
                    if str(self._mergeCombo.itemData(i)) == str(body.mergeWith)), 0)
        self._mergeCombo.setCurrentIndex(idx)
        self._bodyTypeCombo.currentIndexChanged.connect(self._bodyTypeChanged)
        # (placed by _gw6RelayoutBody, which runs right after the constructor)
        self._bodyTypeChanged()

    def _bodyTypeChanged(self):
        bt = self._bodyTypeCombo.currentData()
        # Side lengths L / Radius: their rows are shown by type in _BodyDialog_bodyTypeChanged
        # (the grouped layout); the fields themselves are never hidden, so a field shown again
        # by its row is visible at once.
        # cuboid/sphere derive their inertia; massless has no mass at all
        self._ui.moiGroup.setEnabled(bt == BodyType.RIGID_BODY)
        self._ui.mass.setEnabled(bt != BodyType.MASSLESS_BODY)
        self._ui.com.setEnabled(bt != BodyType.MASSLESS_BODY)

    def _connectSignalsSlots(self):
        self._ui.selectBoundariesButton.clicked.connect(self._selectBoundariesClicked)
        self._ui.jointList.customContextMenuRequested.connect(self._showJointContextMenu)
        self._ui.jointList.itemDoubleClicked.connect(self._editJoint)
        self._ui.rbdRestraintList.customContextMenuRequested.connect(self._showRbdRestraintMenu)
        self._ui.rbdRestraintList.itemDoubleClicked.connect(self._editRbdRestraint)
        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    @qasync.asyncSlot()
    async def _selectBoundariesClicked(self):
        boundaries = BoundaryDB.getMovingBodyBoundarySelectorItems()
        self._dialog = MultiSelectorDialog(self, self.tr("Select Boundaries"), boundaries, self._boundaries)
        self._dialog.accepted.connect(self._boundariesChanged)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _boundariesChanged(self):
        self._setBoundaries(self._dialog.selectedItems())

    def _setBoundaries(self, boundaries):
        self._boundaries = boundaries
        self._ui.boundariesList.clear()
        for bcid in boundaries:
            self._ui.boundariesList.addItem(BoundaryDB.getBoundaryText(bcid))

    def _loadJoints(self):
        self._ui.jointList.clear()
        for j in self._joints:
            self._addJointItem(j)

    def _addJoint(self, jointType: JointType):
        joint = Joint(jointType=jointType)
        dialogClass = JOINT_DIALOGS.get(jointType)
        if dialogClass:
            self._dialog = dialogClass(self, joint)
            self._dialog.accepted.connect(lambda: self._jointAdded(joint))
            self._dialog.open()
        else:
            # Spherical has no dialog, just add directly
            self._jointAdded(joint)

    def _jointAdded(self, joint):
        self._joints.append(joint)
        self._addJointItem(joint)

    def _addJointItem(self, joint: Joint):
        widget = JointWidget(joint)
        item = QListWidgetItem()
        item.setSizeHint(widget.size())
        self._ui.jointList.addItem(item)
        self._ui.jointList.setItemWidget(item, widget)

    def _showJointContextMenu(self, pos):
        row = self._ui.jointList.currentRow()
        if row < 0:
            return
        menu = QMenu(self)
        if row > 0:
            menu.addAction(self.tr('Move Up')).triggered.connect(lambda: self._moveJoint(row, row - 1))
        if row < self._ui.jointList.count() - 1:
            menu.addAction(self.tr('Move Down')).triggered.connect(lambda: self._moveJoint(row, row + 1))
        joint = self._joints[row]
        if JOINT_DIALOGS.get(joint.jointType):  # FF-0852: only a joint with keys to edit
            menu.addAction(self.tr('Edit')).triggered.connect(self._editJoint)
        menu.addAction(self.tr('Remove')).triggered.connect(self._removeJoint)
        menu.exec(self._ui.jointList.mapToGlobal(pos))

    def _moveJoint(self, fromRow, toRow):
        self._joints[fromRow], self._joints[toRow] = self._joints[toRow], self._joints[fromRow]
        self._loadJoints()
        self._ui.jointList.setCurrentRow(toRow)

    def _editJoint(self):
        row = self._ui.jointList.currentRow()
        if row < 0:
            return
        joint = self._joints[row]
        dialogClass = JOINT_DIALOGS.get(joint.jointType)
        if dialogClass:
            self._dialog = dialogClass(self, joint)
            self._dialog.accepted.connect(lambda: self._jointEdited(row))
            self._dialog.open()

    def _jointEdited(self, row):
        widget = self._ui.jointList.itemWidget(self._ui.jointList.item(row))
        if isinstance(widget, JointWidget):
            widget.load()

    def _removeJoint(self):
        row = self._ui.jointList.currentRow()
        if row >= 0:
            del self._joints[row]
            self._ui.jointList.takeItem(row)

    def _loadRbdRestraints(self):
        self._ui.rbdRestraintList.clear()
        for r in self._restraints:
            self._addRbdRestraintItem(r)

    def _addRbdRestraint(self, restraintType: RestraintType):
        order = self._ui.rbdRestraintList.count() + 1
        restraint = Restraint(uuid=uuid4(), order=order, restraintType=restraintType)
        dialogClass = RESTRAINT_DIALOGS.get(restraintType)
        if dialogClass:
            if dialogClass is RotationalSpringDialog:
                self._dialog = dialogClass(self, restraint, rigidBody=True)
            else:
                self._dialog = dialogClass(self, restraint)
            self._dialog.accepted.connect(lambda: self._rbdRestraintAdded(restraint))
            self._dialog.open()
        else:
            self._rbdRestraintAdded(restraint)

    def _rbdRestraintAdded(self, restraint):
        self._restraints.append(restraint)
        self._addRbdRestraintItem(restraint)

    def _addRbdRestraintItem(self, restraint: Restraint):
        widget = RestraintWidget(restraint)
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 48))
        self._ui.rbdRestraintList.addItem(item)
        self._ui.rbdRestraintList.setItemWidget(item, widget)
        #self._ui.rbdRestraintList.updateGeometry()

    def _showRbdRestraintMenu(self, pos):
        row = self._ui.rbdRestraintList.currentRow()
        if row < 0:
            return
        menu = QMenu(self)
        if row > 0:
            menu.addAction(self.tr('Move Up')).triggered.connect(
                lambda: self._moveRbdRestraint(row, row - 1))
        if row < self._ui.rbdRestraintList.count() - 1:
            menu.addAction(self.tr('Move Down')).triggered.connect(
                lambda: self._moveRbdRestraint(row, row + 1))
        menu.addAction(self.tr('Edit')).triggered.connect(self._editRbdRestraint)
        menu.addAction(self.tr('Remove')).triggered.connect(self._removeRbdRestraint)
        menu.exec(self._ui.rbdRestraintList.mapToGlobal(pos))

    def _moveRbdRestraint(self, fromRow, toRow):
        self._restraints[fromRow], self._restraints[toRow] = self._restraints[toRow], self._restraints[fromRow]
        rbd_rules.renumber_restraints(self._restraints)  # FA-A33-3: load sorts by order, so renumber
        self._loadRbdRestraints()
        self._ui.rbdRestraintList.setCurrentRow(toRow)

    def _editRbdRestraint(self):
        row = self._ui.rbdRestraintList.currentRow()
        if row < 0:
            return
        restraint = self._restraints[row]
        dialogClass = RESTRAINT_DIALOGS.get(restraint.restraintType)
        if dialogClass:
            if dialogClass is RotationalSpringDialog:
                self._dialog = dialogClass(self, restraint, rigidBody=True)
            else:
                self._dialog = dialogClass(self, restraint)
            self._dialog.accepted.connect(lambda: self._rbdRestraintEdited(row))
            self._dialog.open()

    def _rbdRestraintEdited(self, row):
        widget = self._ui.rbdRestraintList.itemWidget(self._ui.rbdRestraintList.item(row))
        if isinstance(widget, RestraintWidget):
            widget.load()

    def _removeRbdRestraint(self):
        row = self._ui.rbdRestraintList.currentRow()
        if row >= 0:
            del self._restraints[row]
            self._ui.rbdRestraintList.takeItem(row)
            rbd_rules.renumber_restraints(self._restraints)   # FF-0391: Remove renumbers the orders as Move does

    def values(self) -> dict:
        """The dialog as plain values (dynamic_mesh.rigid_body.body.update): texts as typed, the
        parent and merge-with bodies as uuids ('00000000-...' = none), the joint and restraint
        lists as the dialog holds them."""
        from .widget_values import vector_texts
        return {
            'name': self._ui.name.text(),
            'parent': str(self._ui.parentCombo.currentData()),
            'mass': self._ui.mass.text(),
            'center_of_mass': vector_texts(self._ui.com),
            'local_origin': vector_texts(self._ui.localOrigin),
            'orientation': [getattr(self._ui, f'ori{i}{j}').text() for i in range(3) for j in range(3)],
            'moment_of_inertia': [getattr(self._ui, f'moi{n}').text() for n in ('00', '01', '02', '11', '12', '22')],
            'boundaries': list(self._boundaries),
            'deformation_offset': self._ui.deformationOffset.text(),
            'deformation_distance': self._ui.deformationDistance.text(),
            'body_type': self._bodyTypeCombo.currentData().value,
            'cuboid_size': vector_texts(self._cuboidSize),
            'sphere_radius': self._sphereRadius.text(),
            'merge_with': str(self._mergeCombo.currentData()),
            'joints': [rbd_rules.joint_values(j) for j in self._joints],
            'restraints': [rbd_rules.restraint_values(r) for r in self._restraints],
        }

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_body), with the joint and
        restraint objects the dialog's own sub-dialogs built."""
        values = {k: v for k, v in self.values().items() if k not in ('joints', 'restraints')}
        try:
            rbd_rules.apply_body(self._body, values, self._existingNames,
                                 joints=self._joints, restraints=self._restraints)
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 bodies): a .foammesh region that carries a mass (FoamCAD density x
# volume) offers its mass, centre of mass and inertia as this body's inputs. "Use" writes them into
# the fields only; OK stores them through the body's own operation. Hidden without such a region.
def _w3bFillBody(self, b):
    from foamflow.base.xml_helper import Vector
    ui = self._ui
    ui.mass.setText(b['mass'])
    if b.get('centre'):
        ui.com.setVector(Vector(*b['centre']))
    if b.get('inertia'):
        for edit, value in zip((ui.moi00, ui.moi01, ui.moi02, ui.moi11, ui.moi12, ui.moi22), b['inertia']):
            edit.setText(value)


def _w3bAddBodyOffer(self):
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget
    from foamflow.base.boundary import handoff_regions
    from foamflow.openfoam.polymesh import foammesh_handoff
    try:
        bodies = handoff_regions.bodies(foammesh_handoff.current())
    except Exception:  # noqa: BLE001 - an unreadable hand-off offers nothing
        bodies = []
    self._fileBodies = bodies
    if not bodies:
        return
    row = QWidget(self)
    row.setObjectName('bodyFromFile')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(QLabel(self.tr('Body from the FoamMesh file'), row))
    combo = QComboBox(row)
    combo.setObjectName('bodyFromFileCombo')
    for b in bodies:
        combo.addItem(self.tr('{0} (mass {1} kg)').format(b['name'], b['mass']), b['id'])
    layout.addWidget(combo, 1)
    button = QPushButton(self.tr('Use mass, centre and inertia'), row)
    button.setObjectName('bodyFromFileUse')
    button.setToolTip(self.tr('Fill the mass, centre of mass and moment of inertia from the file. OK stores them.'))
    button.clicked.connect(lambda: _w3bFillBody(self, self._fileBodies[combo.currentIndex()])
                           if 0 <= combo.currentIndex() < len(self._fileBodies) else None)
    layout.addWidget(button)
    self._ui.verticalLayout.insertWidget(self._ui.verticalLayout.indexOf(self._ui.buttonBox), row)
    self._bodyFromFile = row


def _w3bInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(BodyDialog, _w3bAddBodyOffer, 'body-from-file offer')


_w3bInstall()


# GW.6 widget decision dynmesh/23_rb_body (2026-12-07), at the tail (FF-H712: lines 20, 60 and 223-252
# are cited; runs after the W3B body offer above). Two columns above a two-list bottom row: left
# 'Body' (Name, Parent, Merge with) and 'Mass and inertia' (Type first, the FoamMesh body offer
# under it, Mass, Centre of Mass, Side lengths L / Radius, the upper-triangle inertia tensor); right
# 'Local Coordinate Frame', 'Mesh Deformation Range', 'Boundaries'; bottom 'Joints' | 'Restraints'
# with drop-down Add buttons. What the body type does not use is hidden (it was greyed): the tensor
# only for Rigid body, Mass and Centre of Mass hidden for Massless body. Every widget keeps its
# objectName; the emptied layout shells (widget_2, bodyTypeGroup) are removed. A hidden field keeps
# its text and values() reads it as before.
_BodyDialog_bodyTypeChanged_flat = BodyDialog._bodyTypeChanged


def _gw6Row(parent, objectName, label, field):
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
    row = QWidget(parent)
    row.setObjectName(objectName)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    text = QLabel(label, row)
    text.setObjectName(f'{objectName}Label')
    text.setMinimumWidth(110)
    layout.addWidget(text)
    layout.addWidget(field, 1)
    return row


def _gw6RelayoutBody(self):
    from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
    from foamflow.view.setup.dynamic_mesh.drop_down_button import styleAsDropDown
    ui = self._ui

    # Body: Name, Parent, Merge with (tree placement together)
    bodyGroup = QGroupBox(self.tr('Body'), self)
    bodyGroup.setObjectName('bodyGroup')
    QVBoxLayout(bodyGroup).addWidget(ui.topFormWidget)
    mergeLabel = QLabel(self.tr('Merge with'), ui.topFormWidget)
    mergeLabel.setObjectName('mergeWithLabel')
    ui.gridLayout.addWidget(mergeLabel, 2, 0)
    ui.gridLayout.addWidget(self._mergeCombo, 2, 1)

    # Mass and inertia: Type first, the file offer under it, then the values it fills
    inertia = ui.groupBox
    inertia.setTitle(self.tr('Mass and inertia'))
    column = ui.verticalLayout_2
    self._gw6TypeRow = _gw6Row(inertia, 'bodyTypeRow', self.tr('Type'), self._bodyTypeCombo)
    column.insertWidget(0, self._gw6TypeRow)
    offer = getattr(self, '_bodyFromFile', None)
    if offer is not None:
        offer.setParent(inertia)
        column.insertWidget(1, offer)
    self._gw6CuboidRow = _gw6Row(inertia, 'cuboidSizeRow', self.tr('Side lengths L (m)'), self._cuboidSize)
    self._gw6SphereRow = _gw6Row(inertia, 'sphereRadiusRow', self.tr('Radius (m)'), self._sphereRadius)
    at = column.indexOf(ui.moiGroup)
    column.insertWidget(at, self._gw6CuboidRow)
    column.insertWidget(at + 1, self._gw6SphereRow)
    note = QLabel(self.tr('Symmetric: upper triangle only.'), ui.moiGroup)
    note.setObjectName('moiSymmetricNote')
    mutedStyle(note, 'font-style: italic;')
    ui.moiGrid.addWidget(note, ui.moiGrid.rowCount(), 0, 1, -1)

    left = QWidget(self)
    left.setObjectName('bodyLeftColumn')
    leftLayout = QVBoxLayout(left)
    leftLayout.setContentsMargins(0, 0, 0, 0)
    leftLayout.addWidget(bodyGroup)
    leftLayout.addWidget(inertia)
    leftLayout.addStretch(1)

    right = QWidget(self)
    right.setObjectName('bodyRightColumn')
    rightLayout = QVBoxLayout(right)
    rightLayout.setContentsMargins(0, 0, 0, 0)
    ui.verticalSpacer.changeSize(0, 0)      # no forced blank band under the frame
    rightLayout.addWidget(ui.groupBox_2)
    rightLayout.addWidget(ui.deformationGroup)
    rightLayout.addWidget(ui.boundariesGroup)
    rightLayout.addStretch(1)

    columns = QWidget(self)
    columns.setObjectName('bodyColumns')
    columnsLayout = QHBoxLayout(columns)
    columnsLayout.setContentsMargins(0, 0, 0, 0)
    columnsLayout.addWidget(left, 1)
    columnsLayout.addWidget(right, 1)
    ui.verticalLayout.insertWidget(0, columns)

    for button in (ui.addJointButton, ui.addRestraintButton):
        styleAsDropDown(button)
    self.setMinimumWidth(0)
    ui.boundariesList.setMaximumHeight(90)
    self._gw6Grouped = True
    self._bodyTypeChanged()
    self.resize(920, self.sizeHint().height())


def _BodyDialog_bodyTypeChanged(self):
    _BodyDialog_bodyTypeChanged_flat(self)
    if not getattr(self, '_gw6Grouped', False):
        return
    bt = self._bodyTypeCombo.currentData()
    massless = bt == BodyType.MASSLESS_BODY
    self._gw6CuboidRow.setVisible(bt == BodyType.CUBOID)
    self._gw6SphereRow.setVisible(bt == BodyType.SPHERE)
    self._ui.moiGroup.setVisible(bt == BodyType.RIGID_BODY)
    self._ui.widget_3.setVisible(not massless)      # Mass
    self._ui.widget_5.setVisible(not massless)      # Centre of Mass
    offer = getattr(self, '_bodyFromFile', None)
    if offer is not None:
        offer.setVisible(not massless)


def _gw6InstallBody(cls):
    # setattr on ``cls`` and update_wrapper (sets __wrapped__): the dialog files keep no attribute
    # assignment outside the view object (tests/test_app_cmd_s5b_rbd_commands.py NoModelWriteLeft).
    # The annotations come from the innermost constructor (the W3B wrapInit wrapper has none), so
    # typing.get_type_hints still sees ``body`` for the dialog fixture's recipe; __wrapped__ = original.
    import inspect
    from functools import update_wrapper
    original = cls.__init__

    def __init__(self, *args, **kwargs):
        self._gw6Grouped = False
        original(self, *args, **kwargs)
        _gw6RelayoutBody(self)

    update_wrapper(__init__, inspect.unwrap(original))
    setattr(cls, '__init__', update_wrapper(__init__, original, assigned=(), updated=()))
    setattr(cls, '_bodyTypeChanged', _BodyDialog_bodyTypeChanged)


_gw6InstallBody(BodyDialog)

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtWidgets import QCheckBox, QDialog

from foamflow.base.base import Function1Vector
from foamflow.base.constants import Function1Type
from foamflow.base.dynamic_mesh.restraint import Restraint, RestraintType
from foamflow.base.event_bus import EventBus
from foamflow.commands.dynamic_mesh import rbd_rules
from widgets.async_message_box import AsyncMessageBox
from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.widget_values import vector_texts
from .simple_damper_dialog_ui import Ui_SimpleDamperDialog
from .translational_spring_dialog_ui import Ui_TranslationalSpringDialog
from .rotational_spring_dialog_ui import Ui_RotationalSpringDialog
from .spherical_angular_damper_dialog_ui import Ui_SphericalAngularDamperDialog
from .external_force_dialog_ui import Ui_ExternalForceDialog


_SPRING_TITLES = {
    RestraintType.ROTATIONAL_SPRING: 'Rotational Spring',
    RestraintType.AXIAL_ANGULAR_SPRING: 'Axial Angular Spring',
    RestraintType.SPHERICAL_ANGULAR_SPRING: 'Spherical Angular Spring',
}


class SimpleDamperDialog(QDialog):
    def __init__(self, parent, restraint: Restraint):
        super().__init__(parent)
        self._ui = Ui_SimpleDamperDialog()
        self._ui.setupUi(self)
        self._restraint = restraint

        self._ui.dampingConstant.setPFloat(restraint.dampingConstant)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        """The dialog as plain values (a restraint of dynamic_mesh.rigid_body.body.update)."""
        return {'type': self._restraint.restraintType.value, 'damping_constant': self._ui.dampingConstant.text()}

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            rbd_rules.apply_restraint(self._restraint, self.values())    # rule of the rigid-body commands
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return
        EventBus().onConfigChanged.emit()
        self.accept()


class TranslationalSpringDialog(QDialog):
    def __init__(self, parent, restraint: Restraint):
        super().__init__(parent)
        self._ui = Ui_TranslationalSpringDialog()
        self._ui.setupUi(self)
        self._restraint = restraint

        self._ui.attachmentPoint.setVector(restraint.attachmentPoint)
        self._ui.anchorPoint.setVector(restraint.anchorPoint)
        self._ui.restLength.setPFloat(restraint.restLength)
        self._ui.springConstant.setPFloat(restraint.springConstant)
        self._ui.dampingConstant.setPFloat(restraint.dampingConstant)
        # linearSpring.C:129 allowSlack (default off)
        self._allowSlack = QCheckBox(self.tr('Allow slack (no force below the rest length)'), self)
        self._allowSlack.setObjectName('allowSlack')
        self._allowSlack.setChecked(restraint.allowSlack)
        self._ui.restLengthLayout.addWidget(self._allowSlack)    # GW.6 dynmesh/12: beside the Rest Length it qualifies

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        """The dialog as plain values (a restraint of dynamic_mesh.rigid_body.body.update)."""
        return {
            'type': self._restraint.restraintType.value,
            'attachment_point': vector_texts(self._ui.attachmentPoint),
            'anchor_point': vector_texts(self._ui.anchorPoint),
            'rest_length': self._ui.restLength.text(),
            'spring_constant': self._ui.springConstant.text(),
            'damping_constant': self._ui.dampingConstant.text(),
            'allow_slack': self._allowSlack.isChecked(),
        }

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_restraint)."""
        try:
            rbd_rules.apply_restraint(self._restraint, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return
        EventBus().onConfigChanged.emit()
        self.accept()


class RotationalSpringDialog(QDialog):
    def __init__(self, parent, restraint: Restraint, showOrientation=True, rigidBody=False):
        super().__init__(parent)
        self._ui = Ui_RotationalSpringDialog()
        self._ui.setupUi(self)
        self._restraint = restraint
        self._showOrientation = showOrientation
        if rigidBody:
            # rigidBodyMotion has no boundary orientation: ticked means the v13 default
            # identity (referenceOrientation not written), MA-067.
            self._ui.useBoundaryOrientation.setText(self.tr('Identity (v13 default)'))

        self._ui.axis.setVector(restraint.axis)
        self._ui.springConstant.setPFloat(restraint.springConstant)
        self._ui.dampingConstant.setPFloat(restraint.dampingConstant)

        if showOrientation:
            self._ui.useBoundaryOrientation.setChecked(restraint.useBoundaryOrientation)
            oriEdits = [
                [self._ui.ori00, self._ui.ori01, self._ui.ori02],
                [self._ui.ori10, self._ui.ori11, self._ui.ori12],
                [self._ui.ori20, self._ui.ori21, self._ui.ori22],
            ]
            for i in range(3):
                for j in range(3):
                    oriEdits[i][j].setPFloat(restraint.orientation[i * 3 + j])
            self._ui.privateOrientation.setEnabled(not restraint.useBoundaryOrientation)
            self._showTensor(restraint.useBoundaryOrientation)

            self._ui.useBoundaryOrientation.toggled.connect(
                lambda checked: self._ui.privateOrientation.setEnabled(not checked))
            self._ui.useBoundaryOrientation.toggled.connect(self._showTensor)
        else:
            self._ui.orientation.setVisible(False)
        # GW.6 dynmesh/13, 16, 17: one dialog class, the window names the restraint being edited
        if restraint.restraintType in _SPRING_TITLES:
            self.setWindowTitle(self.tr(_SPRING_TITLES[restraint.restraintType]))

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def _showTensor(self, useBoundary: bool):
        """GW.6: the 3x3 tensor is hidden (not greyed) while the boundary / identity orientation is ticked;
        its cells keep their values and values() still sends them (rbd_rules reads the same tick)."""
        self._ui.orientationTensorLabel.setVisible(not useBoundary)
        self._ui.privateOrientation.setVisible(not useBoundary)
        self.adjustSize()

    def values(self) -> dict:
        """The dialog as plain values (a restraint of dynamic_mesh.rigid_body.body.update); the
        orientation only when the dialog shows it (the restraint keeps its own otherwise).
        """
        out = {
            'type': self._restraint.restraintType.value,
            'axis': vector_texts(self._ui.axis),
            'spring_constant': self._ui.springConstant.text(),
            'damping_constant': self._ui.dampingConstant.text(),
        }
        if self._showOrientation:
            out['use_boundary_orientation'] = self._ui.useBoundaryOrientation.isChecked()
            out['orientation'] = [
                getattr(self._ui, f'ori{i}{j}').text()
                for i in range(3)
                for j in range(3)
            ]
        return out

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_restraint): the axis, the
        spring and damping constants (not negative), then the orientation.
        """
        try:
            rbd_rules.apply_restraint(self._restraint, self.values())

        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()


class SphericalAngularSpringDialog(RotationalSpringDialog):
    """v13 sixDoF sphericalAngularSpring: stiffness, damping, referenceOrientation (no axis)."""

    def __init__(self, parent, restraint: Restraint, showOrientation=True, rigidBody=False):
        super().__init__(parent, restraint, showOrientation, rigidBody)
        self._ui.axis.setVisible(False)
        self._ui.axisLabel.setVisible(False)
        self.adjustSize()    # GW.6 dynmesh/17: no room kept for the hidden Axis row


class SphericalAngularDamperDialog(QDialog):
    """v13 RBD sphericalAngularDamper restraint (single 'coeff' scalar,
    stored in dampingConstant)."""

    def __init__(self, parent, restraint: Restraint):
        super().__init__(parent)
        self._ui = Ui_SphericalAngularDamperDialog()
        self._ui.setupUi(self)
        self._restraint = restraint

        self._ui.dampingConstant.setPFloat(restraint.dampingConstant)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    values = SimpleDamperDialog.values    # the same plain values: type, damping_constant

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            rbd_rules.apply_restraint(self._restraint, self.values())    # rule of the rigid-body commands
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return
        EventBus().onConfigChanged.emit()
        self.accept()


class ExternalForceDialog(QDialog):
    """v13 RBD externalForce restraint: a force vector applied at a point."""

    def __init__(self, parent, restraint: Restraint):
        super().__init__(parent)
        self._ui = Ui_ExternalForceDialog()
        self._ui.setupUi(self)
        self._restraint = restraint

        self._ui.location.setVector(restraint.location)
        self._ui.force.setVector(restraint.force)
        # externalForce.C:110: force is a Function1<vector> (constant or table of time, vector)
        from foamflow.view.setup.models.DPM.function1_widget import Function1VectorWidget
        self._forceFunction = Function1VectorWidget(self)
        self._forceFunction.setObjectName('forceFunction')
        self._forceFunction.setup([Function1Type.CONSTANT, Function1Type.TABLE])
        self._forceFunction.setData(restraint.forceFunction if restraint.forceFunction is not None
                                    else Function1Vector(constant=restraint.force))
        self._ui.formLayout.replaceWidget(self._ui.force, self._forceFunction)
        self._ui.force.hide()

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        """The dialog as plain values (a restraint of dynamic_mesh.rigid_body.body.update)."""
        from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.widget_values import function1_values
        return {'type': self._restraint.restraintType.value, 'location': vector_texts(self._ui.location),
                'force': function1_values(self._forceFunction, vector_valued=True)}

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_restraint): a constant force is the
        restraint's force (no function), a table its force function."""
        try:
            rbd_rules.apply_restraint(self._restraint, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return
        EventBus().onConfigChanged.emit()
        self.accept()


class PropellerDiskForceDialog(QDialog):
    """GAP-V04-23: propellerDiskForce reads only `body` (propellerDiskForce.C:145); the force comes from
    the body's rigidBodyPropellerDisk fvModel, so the dialog only says what the restraint needs."""
    def __init__(self, parent, restraint: Restraint):
        super().__init__(parent)
        from PySide6.QtWidgets import QDialogButtonBox, QLabel, QVBoxLayout
        self._restraint = restraint
        self.setWindowTitle(self.tr('Propeller Disk Force'))
        layout = QVBoxLayout(self)
        label = QLabel(self.tr(
            'Applies the force and torque of the rigidBodyPropellerDisk fvModel whose body is this body.\n'
            'Add that model under Additional v13 fvModels. It needs the interpolated mesh motion '
            '(no mesh solver).'), self)
        label.setWordWrap(True)
        layout.addWidget(label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict:
        return {'type': self._restraint.restraintType.value}

    def _accept(self):
        rbd_rules.apply_restraint(self._restraint, self.values())    # nothing to refuse
        EventBus().onConfigChanged.emit()
        self.accept()


RESTRAINT_DIALOGS = {
    RestraintType.SIMPLE_DAMPER: SimpleDamperDialog,
    RestraintType.TRANSLATIONAL_SPRING: TranslationalSpringDialog,
    RestraintType.ROTATIONAL_SPRING: RotationalSpringDialog,
    RestraintType.SPHERICAL_ANGULAR_DAMPER: SphericalAngularDamperDialog,
    RestraintType.EXTERNAL_FORCE: ExternalForceDialog,
    RestraintType.AXIAL_ANGULAR_SPRING: RotationalSpringDialog,
    RestraintType.SPHERICAL_ANGULAR_SPRING: SphericalAngularSpringDialog,
    RestraintType.PROPELLER_DISK_FORCE: PropellerDiskForceDialog,
}

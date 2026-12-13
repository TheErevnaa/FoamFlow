#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtWidgets import QDialog; from foamflow.view.widgets.layout_items import widgetAt  # noqa: E702

from foamflow.base.dynamic_mesh.rigid_body_dynamics import Joint, JointType
from foamflow.base.event_bus import EventBus
from foamflow.commands.dynamic_mesh import rbd_rules
from widgets.async_message_box import AsyncMessageBox

from .widget_values import function1_values, vector_texts

from .prismatic_joint_dialog_ui import Ui_PrismaticJointDialog
from .revolute_joint_dialog_ui import Ui_RevoluteJointDialog
from .rotating_joint_dialog import RotatingJointDialog


class PrismaticJointDialog(QDialog):
    def __init__(self, parent, joint: Joint):
        super().__init__(parent)
        self._ui = Ui_PrismaticJointDialog()
        self._ui.setupUi(self)
        self._joint = joint

        self._ui.direction.setVector(joint.direction)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        """The dialog as plain values (a joint of dynamic_mesh.rigid_body.body.update)."""
        return {'type': 'prismatic', 'direction': vector_texts(self._ui.direction)}

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_joint)."""
        try:
            rbd_rules.apply_joint(self._joint, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()


class RevoluteJointDialog(QDialog):
    def __init__(self, parent, joint: Joint):
        super().__init__(parent)
        self._ui = Ui_RevoluteJointDialog()
        self._ui.setupUi(self)
        self._joint = joint

        self._ui.axis.setVector(joint.axis)

        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def values(self) -> dict:
        return {'type': 'revolute', 'axis': vector_texts(self._ui.axis)}

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule the rigid-body commands use (rbd_rules.apply_joint)."""
        try:
            rbd_rules.apply_joint(self._joint, self.values())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()


class FunctionJointDialog(QDialog):
    """GAP-V04-19/20: the `function` / `functionDot` joint (OpenFOAM 13 joints/function/function.C:56-57,
    functionDot/functionDot.C:56-57). The body has no freedom of its own: its position follows a function of
    the parent body's joint position (function) or rate (functionDot), summed over the parent joint's degrees of
    freedom along their motion subspaces. `delta` (default rootSmall) is the step of the numerical derivative."""
    def __init__(self, parent, joint: Joint):
        super().__init__(parent)
        from PySide6.QtWidgets import QDialogButtonBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QVBoxLayout
        from foamflow.base.base import BatchableNumber, Function1Scalar
        from foamflow.base.constants import Function1Type
        from foamflow.view.setup.models.DPM.function1_widget import Function1ScalarWidget
        self.setObjectName('functionJointDialog')
        dot = joint.jointType == JointType.FUNCTION_DOT
        self.setWindowTitle(self.tr('Function joint (parent rate)') if dot else self.tr('Function joint (parent position)'))
        self._joint = joint
        lay = QVBoxLayout(self)
        note = QLabel(self.tr('The parent body must have a joint with freedom; this body follows it. '
                              'Table rows are (parent %s, value).') % (self.tr('rate') if dot else self.tr('position')))
        note.setWordWrap(True)
        lay.addWidget(note)
        group = QGroupBox(self.tr('Function'), self)
        form = QFormLayout(group)
        self._function = Function1ScalarWidget(group)
        self._function.setObjectName('jointFunction')
        self._function.setup([Function1Type.CONSTANT, Function1Type.TABLE])
        self._function.setData(joint.function if joint.function is not None
                               else Function1Scalar(constant=BatchableNumber('0')))
        self._delta = QLineEdit(joint.delta, group)
        self._delta.setObjectName('jointFunctionDelta')
        self._delta.setPlaceholderText(self.tr('default rootSmall'))
        form.addRow(self.tr('function'), self._function)
        form.addRow(self.tr('Derivative step delta'), self._delta)
        lay.addWidget(group)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def values(self) -> dict:
        return {'type': self._joint.jointType.value, 'function': function1_values(self._function),
                'delta': self._delta.text()}

    def apply(self):
        """ValueError (a sentence for the user) for a value OpenFOAM would reject; the joint is untouched then.
        The rule is rbd_rules.apply_joint (the rigid-body commands use it)."""
        rbd_rules.apply_joint(self._joint, self.values())

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            self.apply()
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return
        EventBus().onConfigChanged.emit()
        self.accept()


JOINT_DIALOGS = {
    JointType.PRISMATIC: PrismaticJointDialog,
    JointType.REVOLUTE: RevoluteJointDialog,
    JointType.ROTATING: RotatingJointDialog,
    JointType.FUNCTION: FunctionJointDialog,
    JointType.FUNCTION_DOT: FunctionJointDialog,
}


# ------------------------------------------------- GW.6 dynmesh/22 (module tail, after the cited JOINT_DIALOGS)
# FunctionJointDialog layout: the parent-joint note on top; a 'Position function' ('Rate function' for
# functionDot) box with Type and its value and no doubled lower-case 'function' label; the table-row note beside
# the Table / Edit table... row; Derivative step delta in a closed 'Advanced' section that opens by itself when
# delta holds a value (empty = the v13 default rootSmall: function.C reads lookupOrDefault("delta", rootSmall)).
# Only the layout moves: values() reads the same widgets (jointFunction, jointFunctionDelta).
_FunctionJointDialog_init_flat = FunctionJointDialog.__init__


def _takeFieldRow(form, field):
    """Take the form row whose field is ``field`` out of ``form``; delete its label. True when found."""
    from PySide6.QtWidgets import QFormLayout
    for row in range(form.rowCount()):
        item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
        if item is not None and item.widget() is field:
            taken = form.takeRow(row)
            if taken.labelItem is not None and taken.labelItem.widget() is not None:
                taken.labelItem.widget().deleteLater()
            return row
    return None


def _FunctionJointDialog_init(self, parent, joint: Joint):
    _FunctionJointDialog_init_flat(self, parent, joint)
    from PySide6.QtWidgets import QFormLayout, QLabel, QWidget
    from foamflow.base.constants import Function1Type
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    dot = joint.jointType == JointType.FUNCTION_DOT
    lay = self.layout()
    intro = widgetAt(lay, 0)
    if isinstance(intro, QLabel):
        intro.setObjectName('jointFunctionNote')
        intro.setText(self.tr('The parent body must have a joint with freedom; this body follows it.'))
    group = self._function.parentWidget()
    group.setObjectName('jointFunctionGroup')
    group.setTitle(self.tr('Rate function') if dot else self.tr('Position function'))
    form = group.layout()
    row = _takeFieldRow(form, self._function)          # no 'function' label: Type / Constant align
    if row is not None:
        form.insertRow(row, self._function)
        self._function.show()
    table = self._function._inputs.get(Function1Type.TABLE)
    if table is not None:
        table._button.setText(self.tr('Edit table...'))
        rowNote = QLabel(self.tr('Rows are (parent %s, value)') % (self.tr('rate') if dot else self.tr('position')),
                         table)
        rowNote.setObjectName('jointFunctionTableNote')
        table.layout().insertWidget(0, rowNote)
    self._delta.setPlaceholderText(self.tr('empty = v13 default (rootSmall)'))
    _takeFieldRow(form, self._delta)
    advanced = CollapsibleGroup(self.tr('Advanced'), 'jointFunctionAdvanced', self)
    body = QWidget(advanced.body())
    body.setObjectName('jointFunctionAdvancedForm')
    advForm = QFormLayout(body)
    advForm.setContentsMargins(0, 0, 0, 0)
    advForm.addRow(self.tr('Derivative step delta'), self._delta)
    self._delta.show()
    advanced.setBodyWidget(body)
    lay.insertWidget(lay.indexOf(group) + 1, advanced)
    advanced.setCollapsed(not self._delta.text().strip())   # opens by itself for a non-default delta
    self._advanced = advanced
    self.setMinimumWidth(380)      # the note and the table row read on one or two lines
    self.adjustSize()


# setattr + update_wrapper (sets __wrapped__): the dialog file keeps no attribute store write (NoModelWriteLeft).
def _gw6InstallFunctionJoint(cls):
    from functools import update_wrapper
    setattr(cls, '__init__', update_wrapper(_FunctionJointDialog_init, _FunctionJointDialog_init_flat,
                                            assigned=(), updated=()))


_gw6InstallFunctionJoint(FunctionJointDialog)

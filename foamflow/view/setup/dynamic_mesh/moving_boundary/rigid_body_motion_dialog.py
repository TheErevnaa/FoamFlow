#!/usr/bin/env python
# -*- coding: utf-8 -*-

from copy import deepcopy
from uuid import uuid4

import qasync

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QListWidget, QListWidgetItem, QMenu, QToolButton, QVBoxLayout

from foamflow.base.dynamic_mesh.moving_boundary import (
    RigidBodyMotion, TranslationalConstraintType, RotationalConstraintType,
)
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType
from foamflow.base.dynamic_mesh.restraint import Restraint, RestraintType, sixDoFRestraintTypes
from foamflow.commands.dynamic_mesh import boundary_rules
from foamflow.view.setup.dynamic_mesh.restraints.restraint_widget import RestraintWidget, RESTRAINT_TYPE_NAMES
from foamflow.view.setup.dynamic_mesh.restraints.restraint_dialogs import RESTRAINT_DIALOGS
from widgets.async_message_box import AsyncMessageBox
from .rigid_body_motion_dialog_ui import Ui_RigidBodyMotionDialog


_SOLVER_TYPE_NAMES = {
    RigidBodyDynamicsSolverType.NEWMARK: 'Newmark',
    RigidBodyDynamicsSolverType.CRANK_NICOLSON: 'Crank-Nicolson',
    RigidBodyDynamicsSolverType.SYMPLECTIC: 'Symplectic',
}

# Map combo box index to solver type
_SOLVER_TYPES = [RigidBodyDynamicsSolverType.NEWMARK, RigidBodyDynamicsSolverType.CRANK_NICOLSON, RigidBodyDynamicsSolverType.SYMPLECTIC]

# Newmark and Symplectic use integration coefficients (page 0),
# Crank-Nicolson uses off-centering coefficients (page 1)
_SOLVER_STACKED_INDEX = {
    RigidBodyDynamicsSolverType.NEWMARK: 0,
    RigidBodyDynamicsSolverType.CRANK_NICOLSON: 1,
    RigidBodyDynamicsSolverType.SYMPLECTIC: 2,
}


class RigidBodyMotionDialog(QDialog):
    def __init__(self, parent, model: RigidBodyMotion):
        super().__init__(parent)
        self._ui = Ui_RigidBodyMotionDialog()
        self._ui.setupUi(self)
        # sixDoFRigidBodyMotion reads a diagTensor momentOfInertia (sixDoFRigidBodyMotion.H:105):
        # only the diagonal cells moi00 / moi11 / moi22 exist (the off-diagonal ones were deleted, S5 review R8)

        self.setWindowTitle(self.tr('Rigid Body Motion'))

        self._model = model
        self._restraints: list[Restraint] = [deepcopy(r) for r in model.restraints]

        self._setupRestraintsList()
        self._setupSolverComboBox()
        self._connectSignals()
        self._load()

    # ------------------------------------------------------------------ setup
    def _setupRestraintsList(self):
        """Create a QListWidget inside the restraints scroll area."""
        self._restraintList = QListWidget()
        self._restraintList.setObjectName('restraintList')
        self._restraintList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._restraintList.customContextMenuRequested.connect(self._showRestraintContextMenu)
        self._restraintList.itemDoubleClicked.connect(self._editRestraint)

        layout = QVBoxLayout(self._ui.scrollAreaWidgetContents)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._restraintList)

        # Add button
        addBtn = QToolButton()
        addBtn.setObjectName('setupRestraintsListAddBtn')
        addBtn.setText(self.tr('Add Restraint'))
        addBtn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        addMenu = QMenu(addBtn)
        for rt in sixDoFRestraintTypes():
            action = addMenu.addAction(RESTRAINT_TYPE_NAMES[rt])
            action.triggered.connect(lambda checked=False, rtype=rt: self._addRestraint(rtype))
        addBtn.setMenu(addMenu)
        layout.addWidget(addBtn)

    def _setupSolverComboBox(self):
        for st in _SOLVER_TYPES:
            self._ui.solverCombo.addItem(_SOLVER_TYPE_NAMES[st])

    def _connectSignals(self):
        # Solver type combo box -> stacked widget
        self._ui.solverCombo.currentIndexChanged.connect(self._solverTypeChanged)

        # Translational constraint radio buttons
        self._ui.translationalFreeRadio.toggled.connect(self._translationalConstraintChanged)
        self._ui.translationalFixedRadio.toggled.connect(self._translationalConstraintChanged)
        self._ui.translationalDirectionalRadio.toggled.connect(self._translationalConstraintChanged)
        self._ui.translationalPlanarRadio.toggled.connect(self._translationalConstraintChanged)

        # Rotational constraint radio buttons
        self._ui.rotationalFreeRadio.toggled.connect(self._rotationalConstraintChanged)
        self._ui.rotationalFixedRadio.toggled.connect(self._rotationalConstraintChanged)
        self._ui.rotationalAxisRadio.toggled.connect(self._rotationalConstraintChanged)

        # Use boundary orientation checkbox
        self._ui.useBoundaryOrientation.toggled.connect(self._useBoundaryOrientationChanged)

        # Ok / Cancel
        self._ui.okButton.clicked.connect(self._accept)
        self._ui.cancelButton.clicked.connect(self.reject)

    # ------------------------------------------------------------------ load
    def _load(self):
        m = self._model

        # Mass
        self._ui.mass.setText('' if m.mass is None else str(m.mass))   # required, no default (phase 3)

        # Center of Mass
        self._ui.centerOfMass.setVector(m.centerOfMass)

        # Center of Rotation
        self._ui.centerOfRotation.setVector(m.centerOfRotation)

        # Orientation tensor (row-major: 9 space-separated values)
        oriEdits = [
            [self._ui.ori00, self._ui.ori01, self._ui.ori02],
            [self._ui.ori10, self._ui.ori11, self._ui.ori12],
            [self._ui.ori20, self._ui.ori21, self._ui.ori22],
        ]
        for i in range(3):
            for j in range(3):
                oriEdits[i][j].setPFloat(m.orientation[i * 3 + j])

        # Moment of Inertia tensor (row-major: 9 space-separated values)
        self._ui.moi00.setText('' if m.momentOfInertia[0] is None else str(m.momentOfInertia[0]))
        self._ui.moi11.setText('' if m.momentOfInertia[1] is None else str(m.momentOfInertia[1]))
        self._ui.moi22.setText('' if m.momentOfInertia[2] is None else str(m.momentOfInertia[2]))

        # Translational constraint
        radioMap = {
            TranslationalConstraintType.FREE: self._ui.translationalFreeRadio,
            TranslationalConstraintType.FIXED: self._ui.translationalFixedRadio,
            TranslationalConstraintType.LINE: self._ui.translationalDirectionalRadio,
            TranslationalConstraintType.PLANE: self._ui.translationalPlanarRadio,
        }
        radioMap[m.translationalConstraintType].setChecked(True)

        # Direction (line constraint)
        self._ui.direction.setVector(m.direction)

        # Normal (plane constraint)
        self._ui.normal.setVector(m.normal)

        # Rotational constraint
        rotRadioMap = {
            RotationalConstraintType.FREE: self._ui.rotationalFreeRadio,
            RotationalConstraintType.FIXED: self._ui.rotationalFixedRadio,
            RotationalConstraintType.AXIS: self._ui.rotationalAxisRadio,
        }
        rotRadioMap[m.rotationalConstraintType].setChecked(True)

        # Axis (rotation constraint)
        self._ui.axis.setVector(m.axis)

        # FA-RB-004: the Limit Angle group is deleted (S5 review R7; v13 axis constraint reads only axis).
        # The reference orientation below sat inside it and fed only the limit; it stays stored and
        # hidden as before, pending the owner's word.
        self._ui.widget.hide()

        # Use boundary orientation / constraint orientation
        self._ui.useBoundaryOrientation.setChecked(m.useBoundaryOrientation)
        constraintOriEdits = [
            [self._ui.cori00, self._ui.cori01, self._ui.cori02],
            [self._ui.cori10, self._ui.cori11, self._ui.cori12],
            [self._ui.cori20, self._ui.cori21, self._ui.cori22],
        ]
        for i in range(3):
            for j in range(3):
                constraintOriEdits[i][j].setPFloat(m.constraintOrientation[i * 3 + j])
        self._ui.privateOrientation.setEnabled(not m.useBoundaryOrientation)

        # Solver
        solver = m.solver
        solverIndex = _SOLVER_TYPES.index(solver.solverType)
        self._ui.solverCombo.setCurrentIndex(solverIndex)
        self._ui.solverStack.setCurrentIndex(_SOLVER_STACKED_INDEX[solver.solverType])

        self._ui.velocityIntegrationCoefficient.setPFloat(solver.velocityIntegrationCoefficient)
        self._ui.positionIntegrationCoefficient.setPFloat(solver.positionIntegrationCoefficient)
        self._ui.offCenteringAccelerationCoefficient.setPFloat(solver.offCenteringAccelerationCoefficient)
        self._ui.offCenteringVelocityCoefficient.setPFloat(solver.offCenteringVelocityCoefficient)

        # Acceleration factors
        self._ui.accelerationRelaxationFactor.setPFloat(m.accelerationRelaxationFactor)
        self._ui.accelerationDampingFactor.setPFloat(m.accelerationDampingFactor)

        # Constraint visibility
        self._updateTranslationalConstraintWidgets()
        self._updateRotationalConstraintWidgets()

        # Restraints
        self._loadRestraints()

    # -------------------------------------------------------- constraint UIs
    def _translationalConstraintChanged(self):
        self._updateTranslationalConstraintWidgets()

    def _rotationalConstraintChanged(self):
        self._updateRotationalConstraintWidgets()

    def _updateTranslationalConstraintWidgets(self):
        self._ui.direction.setEnabled(self._ui.translationalDirectionalRadio.isChecked())
        self._ui.normal.setEnabled(self._ui.translationalPlanarRadio.isChecked())
        # FA-RB2-2: the centre of rotation is written only inside a translational constraint
        # (point / line / plane `centreOfRotation`); with Free translation v13 uses the centre of mass.
        constrained = not self._ui.translationalFreeRadio.isChecked()
        self._ui.centerOfRotation.setVisible(constrained)
        self._ui.label_8.setVisible(constrained)

    def _updateRotationalConstraintWidgets(self):
        axisSelected = self._ui.rotationalAxisRadio.isChecked()
        self._ui.axis.setEnabled(axisSelected)

    def _useBoundaryOrientationChanged(self, checked):
        self._ui.privateOrientation.setEnabled(not checked)

    # --------------------------------------------------------- solver
    def _solverTypeChanged(self, index):
        if 0 <= index < len(_SOLVER_TYPES):
            solverType = _SOLVER_TYPES[index]
            self._ui.solverStack.setCurrentIndex(_SOLVER_STACKED_INDEX[solverType])

    # --------------------------------------------------------- restraints
    def _loadRestraints(self):
        self._restraintList.clear()
        for r in self._restraints:
            self._addRestraintItem(r)

    def _addRestraintItem(self, restraint: Restraint):
        widget = RestraintWidget(restraint)
        item = QListWidgetItem()
        item.setSizeHint(widget.sizeHint())
        self._restraintList.addItem(item)
        self._restraintList.setItemWidget(item, widget)

    def _addRestraint(self, restraintType: RestraintType):
        restraint = Restraint(
            uuid=uuid4(),
            order=len(self._restraints) + 1,
            restraintType=restraintType,
        )
        dialogClass = RESTRAINT_DIALOGS.get(restraintType)
        if dialogClass:
            self._dialog = dialogClass(self, restraint); _hideSlackForSixDoF(self._dialog)  # FA-RP3-1
            self._dialog.accepted.connect(lambda: self._restraintAdded(restraint))
            self._dialog.open()

    def _restraintAdded(self, restraint):
        self._restraints.append(restraint)
        self._addRestraintItem(restraint)

    def _showRestraintContextMenu(self, pos):
        row = self._restraintList.currentRow()
        if row < 0:
            return

        menu = QMenu(self)
        if row > 0:
            menu.addAction(self.tr('Move Up')).triggered.connect(lambda: self._moveRestraint(row, row - 1))
        if row < self._restraintList.count() - 1:
            menu.addAction(self.tr('Move Down')).triggered.connect(lambda: self._moveRestraint(row, row + 1))
        menu.addAction(self.tr('Edit')).triggered.connect(self._editRestraint)
        menu.addAction(self.tr('Remove')).triggered.connect(self._removeRestraint)
        menu.exec(self._restraintList.mapToGlobal(pos))

    def _moveRestraint(self, fromRow, toRow):
        self._restraints[fromRow], self._restraints[toRow] = \
            self._restraints[toRow], self._restraints[fromRow]
        self._loadRestraints()
        self._restraintList.setCurrentRow(toRow)

    def _editRestraint(self):
        row = self._restraintList.currentRow()
        if row < 0:
            return
        restraint = self._restraints[row]
        dialogClass = RESTRAINT_DIALOGS.get(restraint.restraintType)
        if dialogClass:
            self._dialog = dialogClass(self, restraint); _hideSlackForSixDoF(self._dialog)  # FA-RP3-1
            self._dialog.accepted.connect(lambda: self._restraintEdited(row))
            self._dialog.open()

    def _restraintEdited(self, row):
        widget = self._restraintList.itemWidget(self._restraintList.item(row))
        if isinstance(widget, RestraintWidget):
            widget.load()

    def _removeRestraint(self):
        row = self._restraintList.currentRow()
        if row >= 0:
            del self._restraints[row]
            self._restraintList.takeItem(row)

    # ------------------------------------------------------------------ save
    def _selectedTranslationalConstraintType(self) -> TranslationalConstraintType:
        if self._ui.translationalFreeRadio.isChecked():
            return TranslationalConstraintType.FREE
        elif self._ui.translationalFixedRadio.isChecked():
            return TranslationalConstraintType.FIXED
        elif self._ui.translationalDirectionalRadio.isChecked():
            return TranslationalConstraintType.LINE
        elif self._ui.translationalPlanarRadio.isChecked():
            return TranslationalConstraintType.PLANE
        return TranslationalConstraintType.FREE

    def _selectedRotationalConstraintType(self) -> RotationalConstraintType:
        if self._ui.rotationalFreeRadio.isChecked():
            return RotationalConstraintType.FREE
        elif self._ui.rotationalFixedRadio.isChecked():
            return RotationalConstraintType.FIXED
        elif self._ui.rotationalAxisRadio.isChecked():
            return RotationalConstraintType.AXIS
        return RotationalConstraintType.FREE

    def values(self) -> dict:
        """The fields as a plain dict (boundary_rules.RIGID_BODY_KEYS), texts as typed; the
        restraints travel as the dialog's own list."""
        ui = self._ui

        def vec(w):
            return [w._x.text(), w._y.text(), w._z.text()]
        return {
            'mass': ui.mass.text(), 'center_of_mass': vec(ui.centerOfMass),
            'center_of_rotation': vec(ui.centerOfRotation),
            'orientation': [getattr(ui, f'ori{i}{j}').text() for i in range(3) for j in range(3)],
            'moment_of_inertia': [ui.moi00.text(), ui.moi11.text(), ui.moi22.text()],
            'translational_constraint': self._selectedTranslationalConstraintType().value,
            'direction': vec(ui.direction), 'normal': vec(ui.normal),
            'rotational_constraint': self._selectedRotationalConstraintType().value, 'axis': vec(ui.axis),
            # no widgets (R7, FA-RB-004); the angle limits are not part of the model any more
            # Q-DMPHYS-10: no clockwise/counterclockwise (v13 axis.C:95 reads only axis)
            'use_boundary_orientation': ui.useBoundaryOrientation.isChecked(),
            'constraint_orientation': [getattr(ui, f'cori{i}{j}').text() for i in range(3) for j in range(3)],
            'solver_type': _SOLVER_TYPES[ui.solverCombo.currentIndex()].value,
            'velocity_integration_coefficient': ui.velocityIntegrationCoefficient.text(),
            'position_integration_coefficient': ui.positionIntegrationCoefficient.text(),
            'off_centering_acceleration_coefficient': ui.offCenteringAccelerationCoefficient.text(),
            'off_centering_velocity_coefficient': ui.offCenteringVelocityCoefficient.text(),
            'acceleration_relaxation_factor': ui.accelerationRelaxationFactor.text(),
            'acceleration_damping_factor': ui.accelerationDampingFactor.text(),
        }

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule dynamic_mesh.moving_boundary.update uses (boundary_rules.apply_rigid_body)."""
        try:
            boundary_rules.apply_rigid_body(self._model, self.values(), restraints=self._restraints)
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        self.accept()


def _hideSlackForSixDoF(dialog):
    """FA-RP3-1: the sixDoF linearSpring has no allowSlack (sixDoFRigidBodyMotion/restraints/
    linearSpring/linearSpring.C:113-117); only rigidBodyDynamics linearSpring.C:129 reads it."""
    slack = getattr(dialog, '_allowSlack', None)
    if slack is not None:
        slack.setChecked(False)
        slack.hide()


# GW.6 widget decision dynmesh/27_mb_rigid_body_motion (2026-12-07), at the tail (FF-H712: line 341
# is cited). A 2x2 layout: row 1 'Mass properties' | 'Constraints', row 2 'Restraints' | a closed
# 'Solver (advanced)' section. Ixx Iyy Izz on one row; Center of Rotation under the translational
# constraint that reveals it; the constraint vectors hidden (not greyed) until their radio is chosen;
# only the selected solver's coefficients shown. Every widget keeps its objectName; the emptied
# containers of the old layout stay, hidden. The Advanced section opens by itself when it holds a
# value other than the v13 default (Newmark gamma 0.5 / beta 0.25, Newmark.C:50-56; CrankNicolson
# aoc / voc 0.5, CrankNicolson.C:50-51; accelerationRelaxation / accelerationDamping 1,
# sixDoFRigidBodyMotion.C:131-132; any solver other than Newmark, FoamFlow's stored default).
_V13_SOLVER_DEFAULTS = {
    'velocityIntegrationCoefficient': 0.5, 'positionIntegrationCoefficient': 0.25,       # Newmark
    'offCenteringAccelerationCoefficient': 0.5, 'offCenteringVelocityCoefficient': 0.5,  # CrankNicolson
    'accelerationRelaxationFactor': 1.0, 'accelerationDampingFactor': 1.0,
}
_RigidBodyMotionDialog_init_flat = RigidBodyMotionDialog.__init__


def _gw6Box(parent, objectName, title, layoutClass):
    from PySide6.QtWidgets import QGroupBox
    box = QGroupBox(parent.tr(title), parent)
    box.setObjectName(objectName)
    layoutClass(box)
    return box


def _RigidBodyMotionDialog_init_grid(self, parent, model):
    _RigidBodyMotionDialog_init_flat(self, parent, model)
    _gw6Relayout(self)


def _gw6Relayout(self):
    from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget
    from foamflow.view.setup.dynamic_mesh.drop_down_button import styleAsDropDown
    from foamflow.view.setup.themed_style import mutedStyle
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    ui = self._ui

    # Mass properties: Mass, Center of Mass, Ixx Iyy Izz on one row, the orientation tensor
    mass = _gw6Box(self, 'massPropertiesGroup', 'Mass properties', QVBoxLayout)
    mass.layout().addWidget(ui.widget_8)
    ui.widget_8.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    ui.verticalSpacer_6.changeSize(0, 0)
    moiRow = QWidget(mass)
    moiRow.setObjectName('momentOfInertiaRow')
    row = QHBoxLayout(moiRow)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(QLabel(self.tr('Moment of Inertia (kg m2)'), moiRow))
    for label, edit in ((ui.label_26, ui.moi00), (ui.label_30, ui.moi11), (ui.label_34, ui.moi22)):
        row.addWidget(label)
        row.addWidget(edit, 1)
    mass.layout().addWidget(moiRow)
    mass.layout().addWidget(ui.groupBox_2)
    mass.layout().addStretch(1)

    # Constraints: translational (Center of Rotation under it), rotational
    constraints = _gw6Box(self, 'constraintsGroup', 'Constraints', QVBoxLayout)
    grid3 = ui.gridLayout_3
    r = grid3.rowCount()
    grid3.addWidget(ui.label_8, r, 0)
    grid3.addWidget(ui.centerOfRotation, r, 1)
    ui.translationalDirectionalRadio.setText(self.tr('Directional: direction'))
    ui.translationalPlanarRadio.setText(self.tr('Planar: normal'))
    constraints.layout().addWidget(ui.groupBox_3)
    constraints.layout().addWidget(ui.groupBox_4)
    constraints.layout().addStretch(1)

    # Restraints: the list and a real drop-down Add button
    ui.groupBox_11.setTitle(self.tr('Restraints'))
    add = self.findChild(QToolButton, 'setupRestraintsListAddBtn')
    if add is not None:
        styleAsDropDown(add)

    # Solver (advanced): solver, its coefficients only, acceleration factors
    advanced = CollapsibleGroup(self.tr('Solver (advanced)'), 'solverAdvanced', self)
    ui.groupBox_7.setTitle('')
    advanced.setBodyWidget(ui.groupBox_7)
    advanced.setBodyWidget(ui.groupBox_10)
    note = QLabel(self.tr('Symplectic has no coefficients.'), ui.page_3)
    note.setObjectName('symplecticNote')
    mutedStyle(note, 'font-style: italic;')
    QVBoxLayout(ui.page_3).addWidget(note)
    self._solverAdvanced = advanced

    gridHost = QWidget(self)
    gridHost.setObjectName('rigidBodyMotionGrid')
    grid = QGridLayout(gridHost)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.addWidget(mass, 0, 0)
    grid.addWidget(constraints, 0, 1)
    grid.addWidget(ui.groupBox_11, 1, 0)
    grid.addWidget(advanced, 1, 1, alignmentTop())
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1)
    outer = ui.verticalLayout
    outer.insertWidget(0, gridHost)     # the .ui holds the moved controls only, no layout shells
    # the emptied layout shells (widget_12, groupBox, groupBox_6, groupBox_12) are gone from the .ui
    # (owner yes 2026-12-08: no v13 key behind any of them)
    ui.okButton.setText(self.tr('OK'))

    # the vectors a constraint does not use are hidden, not greyed
    ui.translationalDirectionalRadio.toggled.connect(lambda *_: _gw6ConstraintVisibility(self))
    ui.translationalPlanarRadio.toggled.connect(lambda *_: _gw6ConstraintVisibility(self))
    ui.rotationalAxisRadio.toggled.connect(lambda *_: _gw6ConstraintVisibility(self))
    ui.solverCombo.currentIndexChanged.connect(lambda *_: _gw6FitSolverStack(self))
    _gw6ConstraintVisibility(self)
    _gw6FitSolverStack(self)
    advanced.setCollapsed(not _gw6SolverDiffersFromV13(self))
    self.adjustSize()


def alignmentTop():
    from PySide6.QtCore import Qt
    return Qt.AlignmentFlag.AlignTop


def _gw6ConstraintVisibility(self):
    ui = self._ui
    ui.direction.setVisible(ui.translationalDirectionalRadio.isChecked())
    ui.normal.setVisible(ui.translationalPlanarRadio.isChecked())
    ui.axis.setVisible(ui.rotationalAxisRadio.isChecked())


def _gw6FitSolverStack(self):
    """Only the selected solver's coefficients: the stack takes the current page's size."""
    from PySide6.QtWidgets import QSizePolicy
    stack = self._ui.solverStack
    for i in range(stack.count()):
        page = stack.widget(i)
        policy = QSizePolicy.Policy.Preferred if page is stack.currentWidget() else QSizePolicy.Policy.Ignored
        page.setSizePolicy(policy, policy)
    stack.adjustSize()


def _gw6SolverDiffersFromV13(self) -> bool:
    """True when the Solver section holds a value other than the v13 default (it then opens)."""
    ui = self._ui
    solverType = _SOLVER_TYPES[ui.solverCombo.currentIndex()] if ui.solverCombo.currentIndex() >= 0 else None
    if solverType not in (None, RigidBodyDynamicsSolverType.NEWMARK):
        return True
    names = ['accelerationRelaxationFactor', 'accelerationDampingFactor']
    if solverType == RigidBodyDynamicsSolverType.NEWMARK:
        names += ['velocityIntegrationCoefficient', 'positionIntegrationCoefficient']
    for name in names:
        text = getattr(ui, name).text().strip()
        if not text:
            continue
        try:
            if abs(float(text) - _V13_SOLVER_DEFAULTS[name]) > 1e-12:
                return True
        except ValueError:
            return True
    return False


def _gw6Install(cls):
    # update_wrapper keeps the constructor's annotations (typing.get_type_hints, the dialog
    # fixture's recipe) and sets __wrapped__; setattr on ``cls`` (no attribute assignment outside it)
    from functools import update_wrapper
    setattr(cls, '__init__', update_wrapper(_RigidBodyMotionDialog_init_grid, _RigidBodyMotionDialog_init_flat))


_gw6Install(RigidBodyMotionDialog)

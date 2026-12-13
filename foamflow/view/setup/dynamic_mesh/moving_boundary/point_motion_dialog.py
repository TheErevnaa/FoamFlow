#!/usr/bin/env python
# -*- coding: utf-8 -*-

from copy import deepcopy
from uuid import uuid4

import qasync

from PySide6.QtWidgets import QDialog, QMenu, QListWidgetItem, QSizePolicy

from foamflow.base.dynamic_mesh.motion_function import MotionFunction, MotionFunctionType
from foamflow.base.dynamic_mesh.moving_boundary import (
    DISPLACEMENT_COEFF_TYPES, PRESCRIBED_DISPLACEMENT_TYPES, MovingBoundaryEntry, PointMotionType
)
from foamflow.base.event_bus import EventBus
from foamflow.commands.dynamic_mesh import boundary_rules
from foamflow.view.setup.dynamic_mesh.motion_functions.motion_function_widget import MotionFunctionWidget, FUNCTION_TYPE_NAMES
from foamflow.view.setup.dynamic_mesh.motion_functions.motion_function_dialogs import MOTION_FUNCTION_DIALOGS
from widgets.async_message_box import AsyncMessageBox

from .point_motion_dialog_ui import Ui_PointMotionDialog
from .displacement_coeffs_page import DisplacementCoeffsPage
from foamflow.view.setup.dynamic_mesh.drop_down_button import styleAsDropDown
from foamflow.view.setup.themed_style import mutedStyle


POINT_MOTION_TYPE_NAMES = {
    PointMotionType.FIXED: 'Fixed',
    PointMotionType.SLIP: 'Slip',
    PointMotionType.PRESCRIBED_MOTION: 'Prescribed Motion',
    PointMotionType.RIGID_BODY_MOTION: 'Rigid Body Motion',
    PointMotionType.CYCLIC: 'Cyclic',
    PointMotionType.SYMMETRY: 'Symmetry',
    PointMotionType.EMPTY: 'Empty',
    PointMotionType.WEDGE: 'Wedge',
    PointMotionType.OSCILLATING_DISPLACEMENT: 'Oscillating Displacement',
    PointMotionType.ANGULAR_OSCILLATING_DISPLACEMENT: 'Angular Oscillating Displacement',
    PointMotionType.WAVE_DISPLACEMENT: 'Wave Displacement',
    PointMotionType.SURFACE_SLIP_DISPLACEMENT: 'Surface Slip Displacement',
    PointMotionType.FREE: 'Free (zeroGradient)',  # GAP-V03-68
}


def _squareWaveOffered(bcid) -> bool:
    # FA-RP3-4: offered on velocity solvers only (boundary_rules.square_wave_offered)
    return boundary_rules.square_wave_offered(bcid)


def _solidBodyFunctionsOffered(bcid) -> bool:
    # MOTION-D8: SDA / Six-DoF Motion / Axis Rotation (boundary_rules.solid_body_functions_offered)
    return boundary_rules.solid_body_functions_offered(bcid)


class PointMotionDialog(QDialog):
    def __init__(self, parent, entry: MovingBoundaryEntry):
        super().__init__(parent)

        self._ui = Ui_PointMotionDialog()
        self._ui.setupUi(self)

        self._entry = entry
        self._pointMotionType = entry.pointMotionType
        self._motionFunctions = [deepcopy(mf) for mf in entry.motionFunctions]
        self._rigidBodyMotion = deepcopy(entry.rigidBodyMotion)
        self._displacement = deepcopy(entry.displacement)
        self._displacementPage = DisplacementCoeffsPage(self)
        self._ui.stack.addWidget(self._displacementPage)

        # Normal vector
        self._ui.normalGroup.setChecked(entry.useFixedNormal)
        self._ui.normal.setVector(entry.normal)

        # Add motion function menu
        addMenu = QMenu(self._ui.addMfButton)
        # the Add menu (FA-RP3-4 square wave, MOTION-D8 solid-body functions): boundary_rules
        for value in boundary_rules.offered_function_types(entry.boundary,
                                                           square=_squareWaveOffered(entry.boundary),
                                                           solid=_solidBodyFunctionsOffered(entry.boundary)):
            ft = MotionFunctionType(value)
            action = addMenu.addAction(FUNCTION_TYPE_NAMES[ft])
            action.triggered.connect(lambda checked=False, ftype=ft: self._addMotionFunction(ftype))
        self._ui.addMfButton.setMenu(addMenu)
        # FA-RP3-3 / RV-X7-1: the earlier cell-zone-only offer was a FoamFlow choice, not an
        # OpenFOAM 13 limit (solidBodyMotionDisplacementPointPatchVectorField.C:47 takes any
        # function). MOTION-D8 (user decision 15 Nov): Ship Motion (SDA), Six-DoF Motion and
        # Axis Rotation are offered here too.
        self._ui.addMfButton.setToolTip(self.tr(
            'Motions of this boundary patch (written as solidBodyMotionDisplacement).'))
        styleAsDropDown(self._ui.addMfButton)
        mutedStyle(self._ui.noParamsNote, 'font-style: italic;')
        self._buildTypeCombo()

        self._connectSignalsSlots()
        self._updatePage()
        self._loadMotionFunctions()

    def _buildTypeCombo(self):
        """GW.6 25: the inline 'Point motion type' combo is the one place the type is chosen (the old
        type text, Change button and PointMotionTypeDialog were removed 2026-12-08, owner yes, v13 audit
        item 6). It lists boundary_rules.TYPE_RADIOS, in that order (the 9 point patch fields v13 lets the
        user choose; cyclic, symmetry, empty and wedge follow the patch type); a type this boundary cannot
        use (boundary_rules.allowed_types, GAP-V03-61/64: no oscillating types on
        velocityComponentLaplacian) is listed disabled, the reason in its tooltip.
        A saved type with no radio (cyclic, symmetry, empty, wedge: set by the boundary's own type) is
        listed, disabled, so the dialog shows it and keeps it unless another type is picked."""
        combo = self._ui.typeCombo
        try:
            allowed = boundary_rules.allowed_types(
                self._entry.boundary, component_solver=_velocityComponentSolver(self._entry.boundary))
        except Exception:  # noqa: BLE001 - a boundary the store cannot read: offer all
            allowed = set(PointMotionType)
        types = [PointMotionType(v) for v in boundary_rules.TYPE_RADIOS]
        if self._pointMotionType not in types:
            types.append(self._pointMotionType)
        model = combo.model()
        combo.blockSignals(True)
        for pmt in types:
            combo.addItem(self.tr(POINT_MOTION_TYPE_NAMES[pmt]), pmt)
            i = combo.count() - 1
            reason = '' if pmt in allowed and pmt.value in boundary_rules.TYPE_RADIOS                 else _typeRefusal(self._entry.boundary, pmt)
            item = model.item(i) if hasattr(model, 'item') else None
            if item is not None and reason:
                item.setEnabled(False)
                item.setToolTip(reason)
        combo.blockSignals(False)
        combo.currentIndexChanged.connect(self._typeComboChanged)

    def _typeComboChanged(self, index):
        pmt = self._ui.typeCombo.itemData(index)
        if pmt is not None and pmt != self._pointMotionType:
            self._pointMotionType = pmt
            self._updatePage()

    def _fitToPage(self):
        """GW.6 25: the stack takes the selected page's size, not the tallest page's."""
        stack = self._ui.stack
        for i in range(stack.count()):
            page = stack.widget(i)
            policy = QSizePolicy.Policy.Preferred if page is stack.currentWidget() else QSizePolicy.Policy.Ignored
            page.setSizePolicy(policy, policy)
            page.adjustSize()
        stack.adjustSize()
        self.adjustSize()

    def _connectSignalsSlots(self):
        self._ui.mfList.customContextMenuRequested.connect(self._showMfContextMenu)
        self._ui.mfList.itemDoubleClicked.connect(self._editMf)
        self._ui.editRigidBodyButton.clicked.connect(self._editRigidBodyMotion)
        self._ui.buttonBox.accepted.connect(self._accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def _updatePage(self):
        combo = self._ui.typeCombo
        index = combo.findData(self._pointMotionType)
        if index >= 0 and index != combo.currentIndex():
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)
        if self._pointMotionType == PointMotionType.SLIP:
            self._ui.stack.setCurrentWidget(self._ui.slipPage)
        elif self._pointMotionType == PointMotionType.PRESCRIBED_MOTION:
            self._ui.stack.setCurrentWidget(self._ui.prescribedPage)
        elif self._pointMotionType == PointMotionType.RIGID_BODY_MOTION:
            self._ui.stack.setCurrentWidget(self._ui.rigidBodyPage)
        elif self._pointMotionType in DISPLACEMENT_COEFF_TYPES:
            self._displacementPage.load(self._displacement, self._pointMotionType)
            self._ui.stack.setCurrentWidget(self._displacementPage)
        else:
            self._ui.stack.setCurrentWidget(self._ui.emptyPage)
        self._fitToPage()

    def _loadMotionFunctions(self):
        self._ui.mfList.clear()
        for mf in self._motionFunctions:
            widget = MotionFunctionWidget(mf)
            item = QListWidgetItem()
            item.setSizeHint(widget.size())
            self._ui.mfList.addItem(item)
            self._ui.mfList.setItemWidget(item, widget)

    def _addMotionFunction(self, functionType: MotionFunctionType):
        mf = MotionFunction(uuid=uuid4(), order=len(self._motionFunctions) + 1,
                            functionType=functionType)
        self._dialog = MOTION_FUNCTION_DIALOGS[functionType](self, mf)
        self._dialog.accepted.connect(lambda: self._motionFunctionAdded(mf))
        self._dialog.open()

    def _motionFunctionAdded(self, mf):
        self._motionFunctions.append(mf)
        widget = MotionFunctionWidget(mf)
        item = QListWidgetItem()
        item.setSizeHint(widget.size())
        self._ui.mfList.addItem(item)
        self._ui.mfList.setItemWidget(item, widget)

    def _showMfContextMenu(self, pos):
        row = self._ui.mfList.currentRow()
        if row < 0:
            return
        menu = QMenu(self)
        if row > 0:
            menu.addAction(self.tr('Move Up')).triggered.connect(lambda: self._moveMf(row, row - 1))
        if row < self._ui.mfList.count() - 1:
            menu.addAction(self.tr('Move Down')).triggered.connect(lambda: self._moveMf(row, row + 1))
        menu.addAction(self.tr('Edit')).triggered.connect(self._editMf)
        menu.addAction(self.tr('Remove')).triggered.connect(self._removeMf)
        menu.exec(self._ui.mfList.mapToGlobal(pos))

    def _moveMf(self, fromRow, toRow):
        self._motionFunctions[fromRow], self._motionFunctions[toRow] = \
            self._motionFunctions[toRow], self._motionFunctions[fromRow]
        self._loadMotionFunctions()
        self._ui.mfList.setCurrentRow(toRow)

    def _editMf(self):
        row = self._ui.mfList.currentRow()
        if row < 0:
            return
        mf = self._motionFunctions[row]
        dialogClass = MOTION_FUNCTION_DIALOGS.get(mf.functionType)
        if dialogClass:
            self._dialog = dialogClass(self, mf)
            self._dialog.accepted.connect(lambda: self._mfEdited(row))
            self._dialog.open()

    def _mfEdited(self, row):
        widget = self._ui.mfList.itemWidget(self._ui.mfList.item(row))
        if isinstance(widget, MotionFunctionWidget):
            widget.load()

    def _removeMf(self):
        row = self._ui.mfList.currentRow()
        if row >= 0:
            del self._motionFunctions[row]
            self._ui.mfList.takeItem(row)

    def _editRigidBodyMotion(self):
        from foamflow.view.setup.dynamic_mesh.moving_boundary.rigid_body_motion_dialog import RigidBodyMotionDialog
        self._dialog = RigidBodyMotionDialog(self, self._rigidBodyMotion)
        self._dialog.open()

    def normalTexts(self) -> list:
        """The normal's three texts as typed (boundary_rules reads them)."""
        return [self._ui.normal._x.text(), self._ui.normal._y.text(), self._ui.normal._z.text()]

    @qasync.asyncSlot()
    async def _accept(self):
        """The rule dynamic_mesh.moving_boundary.update uses (boundary_rules.accept_point_motion)."""
        displacementInput = (self._displacementPage.values()
                             if self._pointMotionType in DISPLACEMENT_COEFF_TYPES else {})
        try:
            boundary_rules.accept_point_motion(
                self._entry, self._pointMotionType, self._ui.normalGroup.isChecked(), self.normalTexts(),
                self._motionFunctions, self._rigidBodyMotion, self._displacement, displacementInput)
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        EventBus().onConfigChanged.emit()

        self.accept()


def _typeRefusal(bcid, pmt) -> str:
    """GW.6 25: why the type combo lists ``pmt`` disabled on this boundary, and what makes it offered
    (the conditions of boundary_rules.allowed_types)."""
    from foamflow.base.dynamic_mesh.moving_boundary import PRESCRIBED_DISPLACEMENT_TYPES as _PRESCRIBED
    if pmt.value not in boundary_rules.TYPE_RADIOS:
        return QDialog.tr('Set by the boundary type ({0}); it is not chosen here.').format(
            POINT_MOTION_TYPE_NAMES.get(pmt, pmt.value))
    try:
        if pmt in (PointMotionType.PRESCRIBED_MOTION, PointMotionType.RIGID_BODY_MOTION) + tuple(_PRESCRIBED)                 and not boundary_rules.mesh_motion_wall(bcid):
            return QDialog.tr('Offered on a wall whose motion is the mesh motion: set the boundary condition to '
                              'Moving Wall with Mesh Motion.')
        if pmt in (PointMotionType.OSCILLATING_DISPLACEMENT, PointMotionType.ANGULAR_OSCILLATING_DISPLACEMENT)                 and _velocityComponentSolver(bcid):
            return QDialog.tr('Not offered with velocityComponentLaplacian: the oscillating motions are vector '
                              'point fields; choose a motion solver that moves all three components.')
    except Exception:  # noqa: BLE001 - a boundary the store cannot read: the rule gives no reason either
        pass
    return QDialog.tr('Not offered on this boundary.')


def _velocityComponentSolver(bcid) -> bool:
    """GAP-V03-61/64: True on velocityComponentLaplacian (boundary_rules.velocity_component_solver)."""
    return boundary_rules.velocity_component_solver(bcid)

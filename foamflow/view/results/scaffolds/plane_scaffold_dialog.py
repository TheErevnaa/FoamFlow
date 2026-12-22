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
            self.tr('Pick'))
        form.addRow(self.tr('Point 1 = Origin'), self._pickP1)

        self._p2 = QLineEdit()
        self._p2.setObjectName('p2')
        self._p2.setPlaceholderText('x,y,z')
        self._p2Row = self._rowWithPick(self._p2, self._pickController.vectorButton(self._p2, self.tr('Pick')))
        self._p3 = QLineEdit()
        self._p3.setObjectName('p3')
        self._p3.setPlaceholderText('x,y,z')
        self._p3Row = self._rowWithPick(self._p3, self._pickController.vectorButton(self._p3, self.tr('Pick')))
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

        self._gw6dRegroup()  # GW.6-D scaffolds/07_plane: Definition box + Extent box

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
        xEdit.setText(f'{vec[0]:.12g}')  # W1-E C-09: ':g' kept 6 digits
        yEdit.setText(f'{vec[1]:.12g}')
        zEdit.setText(f'{vec[2]:.12g}')

    def _origin(self):
        return [float(self._ui.originX.text()), float(self._ui.originY.text()),
                float(self._ui.originZ.text())]

    def _updateConstructorVisibility(self):
        kind = self._constructor.currentData()
        pointConstruct = kind in ('2point', '3point')
        threePoint = kind == '3point'
        axisAligned = kind in ('xy', 'yz', 'zx')

        self._pickP1.setVisible(  # GW.6-D: the pick sits on the Origin row of the grid
            kind in ('direct', '2point', '3point'))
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
                self._ui.normalX, self._ui.normalY, self._ui.normalZ, self._signed(n))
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
            self._setVecFields(self._ui.normalX, self._ui.normalY, self._ui.normalZ, self._signed(n))
            self._status.setText(self.tr('Normal computed from the three points.'))
        else:
            axis = {'xy': 2, 'yz': 0, 'zx': 1}[kind]
            normal = [0.0, 0.0, 0.0]
            normal[axis] = 1.0
            origin = self._originOrZero()  # W1-E C-10: keep the in-plane components
            origin[axis] = offset
            self._setVecFields(self._ui.originX, self._ui.originY, self._ui.originZ, origin)
            self._setVecFields(self._ui.normalX, self._ui.normalY, self._ui.normalZ, self._signed(normal))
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
            self._ui.normalX, self._ui.normalY, self._ui.normalZ, self._flipped(normal))
        self._status.setText(self.tr('Plane normal reversed.'))

    @qasync.asyncSlot()
    async def _okClicked(self):
        if not await self._valid():
            return

        # W1-E (C-08): everything below was parsed and validated by _valid();
        # nothing on the live plane changes before that succeeds.
        self._plane.name = self._ui.name.text()

        self._plane.originX = self._ui.originX.text()
        self._plane.originY = self._ui.originY.text()
        self._plane.originZ = self._ui.originZ.text()

        self._plane.normalX = self._ui.normalX.text()
        self._plane.normalY = self._ui.normalY.text()
        self._plane.normalZ = self._ui.normalZ.text()

        # bounded extents (G1-T3)
        self._plane.bounded = self._bounded.isChecked()
        (self._plane.boundsMinX, self._plane.boundsMinY, self._plane.boundsMinZ,
         self._plane.boundsMaxX, self._plane.boundsMaxY, self._plane.boundsMaxZ) = self._stagedBounds

        self.accept()

    @qasync.asyncSlot()
    async def _cancelClicked(self):
        self.reject()

    def _originOrZero(self):
        try:
            return self._origin()
        except ValueError:
            return [0.0, 0.0, 0.0]

    def _constructorError(self) -> str | None:
        """Why the selected point constructor cannot define the plane
        (C-08: a failed 2pt/3pt construction used to keep the stale normal
        and let OK save it)."""
        kind = self._constructor.currentData()
        if kind == 'direct':
            return None
        try:
            if kind in ('2point', '3point'):
                p1 = self._origin()
                p2 = self._parseVec(self._p2.text())
                p3 = self._parseVec(self._p3.text()) if kind == '3point' else None
            else:
                float(self._offset.text() or '0')
        except ValueError:
            return self.tr('Enter valid x, y, z numbers for all required points.')
        if kind == '2point' and all(abs(p2[i] - p1[i]) < 1e-30 for i in range(3)):
            return self.tr('The two points must be different to define a normal.')
        if kind == '3point':
            u = [p2[i] - p1[i] for i in range(3)]
            v = [p3[i] - p1[i] for i in range(3)]
            n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
            if all(abs(c) < 1e-30 for c in n):
                return self.tr('The three points are collinear, so they do not define a plane.')
        return None

    def _boundsText(self):
        """Six bound strings, or None when the fields do not parse."""
        try:
            bmin = self._parseVec(self._boundsMin.text())
            bmax = self._parseVec(self._boundsMax.text())
        except ValueError:
            return None
        return tuple(f'{v:.12g}' for v in (*bmin, *bmax))

    async def _valid(self) -> bool:
        import dataclasses

        constructorError = self._constructorError()
        if constructorError is not None:
            await AsyncMessageBox().critical(self, self.tr('Input Error'), constructorError)
            return False
        self._applyConstructor()  # inputs typed but not yet committed

        bounds = self._boundsText()
        if bounds is None:
            if self._bounded.isChecked():
                await AsyncMessageBox().critical(self, self.tr('Input Error'),
                                                 self.tr('Bounds must be x,y,z numbers.'))
                return False
            # unbounded: unparseable text is ignored and the stored box kept
            bounds = (self._plane.boundsMinX, self._plane.boundsMinY, self._plane.boundsMinZ,
                      self._plane.boundsMaxX, self._plane.boundsMaxY, self._plane.boundsMaxZ)

        # Staged copy: finite origin, non-zero normal, min < max when bounded,
        # duplicate name and the case-file schema (C-03/C-04/C-08).
        draft = dataclasses.replace(
            self._plane,
            name=self._ui.name.text(),
            originX=self._ui.originX.text(), originY=self._ui.originY.text(), originZ=self._ui.originZ.text(),
            normalX=self._ui.normalX.text(), normalY=self._ui.normalY.text(), normalZ=self._ui.normalZ.text(),
            bounded=self._bounded.isChecked(),
            boundsMinX=bounds[0], boundsMinY=bounds[1], boundsMinZ=bounds[2],
            boundsMaxX=bounds[3], boundsMaxY=bounds[4], boundsMaxZ=bounds[5])
        errors = ScaffoldsDB().scaffoldErrors(draft)
        if errors:
            await AsyncMessageBox().critical(self, self.tr('Input Error'), '\n'.join(errors))
            return False

        self._stagedBounds = bounds
        return True

    # FA-A48-2: OK re-runs the constructor (_valid -> _applyConstructor), which
    # used to rebuild the unflipped normal.  The Flip is kept per constructor
    # and applied to every normal the constructor computes.
    def _signed(self, n):
        kind, sign = getattr(self, '_flipState', (None, 1.0))
        if kind == self._constructor.currentData() and sign < 0:
            return [-c for c in n]
        return n

    def _flipped(self, normal):
        kind = self._constructor.currentData()
        if kind != 'direct':
            oldKind, sign = getattr(self, '_flipState', (None, 1.0))
            self._flipState = (kind, -sign if oldKind == kind else -1.0)
        return normal


    def _gw6dRegroup(self):
        """GW.6-D (scaffolds/07_plane, 2026-12-07): the rows built above into the 'Constructor helpers'
        form are regrouped, not rebuilt (same widgets, objectNames and signals):
        Definition = Construct from, [imported datum], Origin (m) X/Y/Z + Pick, Normal X/Y/Z + Flip
        normal, then only the chosen method's rows (Point 2, Point 3, Axis offset (m), status);
        Extent = Bounded (clip to box), with Bounds min / max shown only while Bounded is ticked."""
        old = self._form
        definition = self._ui.definitionLayout
        grid = self._ui.gridLayout_2

        def take(widget):
            row = old.takeRow(widget)
            return row.labelItem.widget() if row.labelItem is not None else None

        constructRow = QWidget()
        constructRow.setObjectName('constructRow')
        constructForm = QFormLayout(constructRow)
        constructForm.setContentsMargins(0, 0, 0, 0)
        constructForm.addRow(take(self._constructor), self._constructor)
        definition.insertWidget(0, constructRow)

        p1Label = take(self._pickP1)  # 'Point 1 = Origin': the tooltip says it now
        if p1Label is not None:
            p1Label.deleteLater()
        self._pickP1.setToolTip(self._pickP1.toolTip() + ' ' + self.tr(
            'For the two- and three-point methods the Origin is Point 1.'))
        grid.addWidget(self._pickP1, 1, 4)
        take(self._flip)
        self._flip.setAutoDefault(False)
        grid.addWidget(self._flip, 2, 4)

        methodRows = QWidget()
        methodRows.setObjectName('methodRows')
        methodForm = QFormLayout(methodRows)
        methodForm.setContentsMargins(0, 0, 0, 0)
        for widget in (self._p2Row, self._p3Row, self._offset):
            methodForm.addRow(take(widget), widget)
        methodForm.labelForField(self._offset).setText(self.tr('Axis offset (m)'))
        take(self._status)
        methodForm.addRow(self._status)
        definition.addWidget(methodRows)

        # The old box keeps only Bounded and the bounds: it is the Extent box now.
        extent = self._constructorBox
        extent.setTitle(self.tr('Extent'))
        extent.setObjectName('extentBox')
        old.labelForField(self._boundsMin).setText(self.tr('Box min'))
        old.labelForField(self._boundsMax).setText(self.tr('Box max'))
        self._extentForm = old
        self._form = methodForm
        self.layout().insertWidget(self.layout().indexOf(self._ui.groupBox) + 1, extent)
        self._bounded.toggled.connect(self._showBounds)
        self._showBounds()

    def _showBounds(self, *_):
        """Bounds rows only while Bounded is ticked; hidden bounds keep their text and still round-trip."""
        on = self._bounded.isChecked(); from foamflow.view.widgets.xyz_boxes import rowWidget  # noqa: E702
        self._extentForm.setRowVisible(rowWidget(self._boundsMin), on)
        self._extentForm.setRowVisible(rowWidget(self._boundsMax), on)


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 datums): an imported datum plane (point, normal) or axis (point,
# direction) fills the origin and normal as a direct point + normal plane; OK stores it through the
# scaffold's own operation. Hidden without a .foammesh datum plane or axis.
def _w3bFillFromDatum(self, d):
    from foamflow.view.widgets.datum_picker import setVector
    i = self._constructor.findData('direct')
    if i >= 0:
        self._constructor.setCurrentIndex(i)
    setVector((self._ui.originX, self._ui.originY, self._ui.originZ), d.point)
    setVector((self._ui.normalX, self._ui.normalY, self._ui.normalZ), d.direction)


def _w3bAddDatumPicker(self):
    from foamflow.view.widgets.datum_picker import DatumPicker
    self._datumPicker = DatumPicker(self, ['plane', 'axis'], lambda d: _w3bFillFromDatum(self, d),
                                    'planeDatumPicker')
    # GW.6-D (scaffolds/07_plane): directly under Construct from, above the Origin / Normal it fills.
    self._ui.definitionLayout.insertWidget(1, self._datumPicker)


def _w3bInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(PlaneScaffoldDialog, _w3bAddDatumPicker, 'imported datum picker')


_w3bInstall()


# --------------------------------------------------------------------------- #
# RG-149: while the plane is moved (typed, dragged, set by a constructor), the
# bounds of a bounded plane move along its normal with it.
# --------------------------------------------------------------------------- #
def _followWithBox(self, *_):
    try:
        origin = self._origin()
        normal = [float(getattr(self._ui, 'normal' + a).text()) for a in 'XYZ']
    except ValueError:
        return
    if not self._bounded.isChecked():
        self._boxFollower.at(origin, normal)
        return
    try:
        lo, hi = self._parseVec(self._boundsMin.text()), self._parseVec(self._boundsMax.text())
    except ValueError:
        return
    box = self._boxFollower.follow(origin, normal, lo, hi)
    if box is not None:
        for edit, corner in zip((self._boundsMin, self._boundsMax), box):
            edit.setText(','.join(f'{0.0 if v == 0 else v:.12g}' for v in corner))


def _addBoxFollower(self):
    from foamflow.base.scaffold.plane_scaffold import BoxFollower
    self._boxFollower = BoxFollower()
    from foamflow.view.widgets.xyz_boxes import limitPair, replaceField
    replaceField(self._p2, unit='m', separator=','), replaceField(self._p3, unit='m', separator=',')
    rows = [replaceField(edit, unit='m', separator=',') for edit in (self._boundsMin, self._boundsMax)]
    if all(rows):
        limitPair(*rows)
    _followWithBox(self)
    for prefix in ('origin', 'normal'):
        for a in 'XYZ':
            getattr(self._ui, prefix + a).textChanged.connect(lambda *_: _followWithBox(self))
    self._bounded.toggled.connect(lambda *_: _followWithBox(self))


def _installBoxFollower():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(PlaneScaffoldDialog, _addBoxFollower, 'plane box follower')


_installBoxFollower()

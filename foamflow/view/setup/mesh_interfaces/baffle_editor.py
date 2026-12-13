# -*- coding: utf-8 -*-
"""Baffle (``createBaffles``) mesh-interface editor.

Lives on the Multi-Region Coupling page -- the Fluent "Mesh Interfaces" slot --
next to the inter-region fvModels editors, because creating a baffle pair is
how an internal face becomes an interface between two sides of the mesh.

The dialog authors WHERE the interface is cut and WHAT the two new patches are
called.  Their field values are then set on the ordinary Boundary Conditions
page, exactly as for any patch that came out of the mesher.
"""
from PySide6.QtCore import Qt, Signal; from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialogButtonBox, QFormLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from foamflow.base.mesh_interfaces.baffle_interface import (
    BaffleInterface, BafflePatchType, BaffleSourceType, BaffleSurfaceType,
    BaffleWorkflow,
)
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.theming import status_colors; from foamflow.view.setup.themed_style import themedStyle, mutedStyle


_SOURCE_LABELS = [
    (BaffleSourceType.FACE_ZONE, 'Face zone'),
    (BaffleSourceType.SURFACE,   'Geometric surface'),
]
_SURFACE_LABELS = [
    (BaffleSurfaceType.CYLINDER, 'Cylinder'),
    (BaffleSurfaceType.PLANE,    'Plane'),
    (BaffleSurfaceType.SPHERE,   'Sphere'),
]
_PATCH_TYPE_LABELS = [
    (BafflePatchType.PATCH,  'patch (couple / non-conformal)'),
    (BafflePatchType.WALL,   'wall (solid baffle)'),
    (BafflePatchType.CYCLIC, 'cyclic (fan / jump)'),
    (BafflePatchType.MAPPED_WALL, 'mappedWall (sampling pair, e.g. membrane)'),
]


def _fill(combo, pairs):
    for value, label in pairs:
        combo.addItem(label, value)


def _select(combo, value):
    idx = combo.findData(value)
    if idx >= 0:
        combo.setCurrentIndex(idx)


class BaffleDialog(ResizableDialog):
    """Add / edit a single baffle definition."""

    def __init__(self, parent=None, baffle: BaffleInterface = None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Baffle Definition'))
        self.setObjectName('baffleDialog')
        self._baffle = baffle or BaffleInterface()

        layout = QVBoxLayout(self)

        # --- Identification -------------------------------------------------
        idBox = QGroupBox(self.tr('Identification'), self)
        idForm = QFormLayout(idBox)
        self.baffleName = QLineEdit(idBox)
        self.baffleName.setObjectName('baffleName')
        self.baffleName.setToolTip(self.tr(
            'Key for this baffle in createBafflesDict, e.g. "nonCouple".'))
        idForm.addRow(self.tr('Baffle Name'), self.baffleName)
        layout.addWidget(idBox)

        # --- Face selection -------------------------------------------------
        srcBox = QGroupBox(self.tr('Face Selection'), self)
        srcForm = QFormLayout(srcBox)
        self.baffleSourceType = QComboBox(srcBox)
        self.baffleSourceType.setObjectName('baffleSourceType')
        _fill(self.baffleSourceType, _SOURCE_LABELS)
        srcForm.addRow(self.tr('Select Faces By'), self.baffleSourceType)

        self.baffleZoneName = QLineEdit(srcBox)
        self.baffleZoneName.setObjectName('baffleZoneName')
        self.baffleZoneName.setToolTip(self.tr(
            'Name of the existing faceZone whose faces are split.'))
        self._zoneRow = self.tr('Face Zone')
        srcForm.addRow(self._zoneRow, self.baffleZoneName)

        self.baffleSurfaceType = QComboBox(srcBox)
        self.baffleSurfaceType.setObjectName('baffleSurfaceType')
        _fill(self.baffleSurfaceType, _SURFACE_LABELS)
        srcForm.addRow(self.tr('Surface Shape'), self.baffleSurfaceType)

        self.bafflePoint1 = QLineEdit(srcBox)
        self.bafflePoint1.setObjectName('bafflePoint1')
        srcForm.addRow(self.tr('Point 1 / Centre'), self.bafflePoint1)
        self.bafflePoint2 = QLineEdit(srcBox)
        self.bafflePoint2.setObjectName('bafflePoint2')
        srcForm.addRow(self.tr('Point 2'), self.bafflePoint2)
        self.baffleRadius = QLineEdit(srcBox)
        self.baffleRadius.setObjectName('baffleRadius')
        srcForm.addRow(self.tr('Radius'), self.baffleRadius)
        self.baffleNormal = QLineEdit(srcBox)
        self.baffleNormal.setObjectName('baffleNormal')
        srcForm.addRow(self.tr('Normal'), self.baffleNormal)
        layout.addWidget(srcBox)
        self._srcForm = srcForm

        # --- Created patches ------------------------------------------------
        patchBox = QGroupBox(self.tr('Created Patches'), self)
        patchForm = QFormLayout(patchBox)
        self.baffleOwnerPatch = QLineEdit(patchBox)
        self.baffleOwnerPatch.setObjectName('baffleOwnerPatch')
        patchForm.addRow(self.tr('Owner Patch Name'), self.baffleOwnerPatch)
        self.baffleOwnerPatchType = QComboBox(patchBox)
        self.baffleOwnerPatchType.setObjectName('baffleOwnerPatchType')
        _fill(self.baffleOwnerPatchType, _PATCH_TYPE_LABELS)
        patchForm.addRow(self.tr('Owner Patch Type'), self.baffleOwnerPatchType)
        self.baffleNeighbourPatch = QLineEdit(patchBox)
        self.baffleNeighbourPatch.setObjectName('baffleNeighbourPatch')
        patchForm.addRow(self.tr('Neighbour Patch Name'), self.baffleNeighbourPatch)
        self.baffleNeighbourPatchType = QComboBox(patchBox)
        self.baffleNeighbourPatchType.setObjectName('baffleNeighbourPatchType')
        _fill(self.baffleNeighbourPatchType, _PATCH_TYPE_LABELS)
        patchForm.addRow(self.tr('Neighbour Patch Type'), self.baffleNeighbourPatchType)
        layout.addWidget(patchBox)

        hint = QLabel(self.tr(
            'Field values for these patches are set on the Boundary Conditions '
            'page once the mesh has been built.'), self)
        hint.setWordWrap(True)
        mutedStyle(hint)
        layout.addWidget(hint)

        self._errorLabel = QLabel('', self)
        self._errorLabel.setWordWrap(True)
        themedStyle(self._errorLabel, lambda: f'color: {status_colors.danger()};')
        self._errorLabel.setVisible(False)
        layout.addWidget(self._errorLabel)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.baffleSourceType.currentIndexChanged.connect(self._updateVisibility)
        self.baffleSurfaceType.currentIndexChanged.connect(self._updateVisibility)
        self._load()

    # ------------------------------------------------------------------ load
    def _load(self):
        b = self._baffle
        self.baffleName.setText(b.name)
        _select(self.baffleSourceType, b.sourceType)
        self.baffleZoneName.setText(b.zoneName)
        _select(self.baffleSurfaceType, b.surfaceType)
        self.bafflePoint1.setText(b.point1)
        self.bafflePoint2.setText(b.point2)
        self.baffleRadius.setText(b.radius)
        self.baffleNormal.setText(b.normal)
        self.baffleOwnerPatch.setText(b.ownerPatch)
        self.baffleNeighbourPatch.setText(b.neighbourPatch)
        _select(self.baffleOwnerPatchType, b.ownerPatchType)
        _select(self.baffleNeighbourPatchType, b.neighbourPatchType)
        self._updateVisibility()

    def _setRowVisible(self, widget, visible):
        label = self._srcForm.labelForField(widget)
        widget.setVisible(visible)
        if label is not None:
            label.setVisible(visible)

    def _updateVisibility(self):
        isZone = self.baffleSourceType.currentData() == BaffleSourceType.FACE_ZONE
        surface = self.baffleSurfaceType.currentData()
        self._setRowVisible(self.baffleZoneName, isZone)
        self._setRowVisible(self.baffleSurfaceType, not isZone)
        self._setRowVisible(self.bafflePoint1, not isZone)
        self._setRowVisible(
            self.bafflePoint2,
            not isZone and surface == BaffleSurfaceType.CYLINDER)
        self._setRowVisible(
            self.baffleRadius,
            not isZone and surface in (BaffleSurfaceType.CYLINDER,
                                       BaffleSurfaceType.SPHERE))
        self._setRowVisible(
            self.baffleNormal,
            not isZone and surface == BaffleSurfaceType.PLANE)

    # ----------------------------------------------------------------- save
    def result(self) -> BaffleInterface:
        return BaffleInterface(
            name=self.baffleName.text().strip(),
            sourceType=self.baffleSourceType.currentData(),
            zoneName=self.baffleZoneName.text().strip(),
            surfaceType=self.baffleSurfaceType.currentData(),
            point1=self.bafflePoint1.text().strip(),
            point2=self.bafflePoint2.text().strip(),
            radius=self.baffleRadius.text().strip(),
            normal=self.baffleNormal.text().strip(),
            ownerPatch=self.baffleOwnerPatch.text().strip(),
            neighbourPatch=self.baffleNeighbourPatch.text().strip(),
            ownerPatchType=self.baffleOwnerPatchType.currentData(),
            neighbourPatchType=self.baffleNeighbourPatchType.currentData(),
        )

    def _accept(self):
        errors = self.result().validate()
        if errors:
            self._errorLabel.setText('\n'.join(errors))
            self._errorLabel.setVisible(True)
            return
        self._baffle = self.result()
        self.accept()


class BaffleEditor(QGroupBox):
    """Table of baffles for one region, with Add / Edit / Remove."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr('Mesh Interfaces — Baffles (createBaffles)'))
        self.setObjectName('baffleEditor')
        self._workflow = BaffleWorkflow()

        layout = QVBoxLayout(self)
        note = QLabel(self.tr(
            'Splits internal faces into a facing pair of patches before the '
            'solver runs, e.g. to create a sliding interface, a solid baffle '
            'or a fan.'), self)
        note.setWordWrap(True)
        mutedStyle(note)
        layout.addWidget(note)

        self.baffleWorkflowEnabled = QCheckBox(
            self.tr('Create baffles for this region'), self)
        self.baffleWorkflowEnabled.setObjectName('baffleWorkflowEnabled')
        layout.addWidget(self.baffleWorkflowEnabled)

        optionsRow = QWidget(self)
        optionsLayout = QHBoxLayout(optionsRow)
        optionsLayout.setContentsMargins(0, 0, 0, 0)
        self.baffleInternalFacesOnly = QCheckBox(
            self.tr('Internal faces only'), optionsRow)
        self.baffleInternalFacesOnly.setObjectName('baffleInternalFacesOnly')
        self.baffleInternalFacesOnly.setChecked(True)
        optionsLayout.addWidget(self.baffleInternalFacesOnly)
        self.baffleUpdateFields = QCheckBox(
            self.tr('Update existing field files'), optionsRow)
        self.baffleUpdateFields.setObjectName('baffleUpdateFields')
        optionsLayout.addWidget(self.baffleUpdateFields)
        optionsLayout.addStretch()
        layout.addWidget(optionsRow)

        self.baffleTable = QTableWidget(0, 4, self)
        self.baffleTable.setObjectName('baffleTable')
        self.baffleTable.setHorizontalHeaderLabels([
            self.tr('Name'), self.tr('Cut By'),
            self.tr('Owner Patch'), self.tr('Neighbour Patch')])
        self.baffleTable.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents); self.baffleTable.horizontalHeader().setStretchLastSection(True); self.baffleTable.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # UI2 PKG-01: one line keeps the register-cited lines below in place
        self.baffleTable.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.baffleTable.setSelectionBehavior(QAbstractItemView.SelectRows)
        layout.addWidget(self.baffleTable)

        buttonRow = QWidget(self)
        buttonLayout = QHBoxLayout(buttonRow)
        buttonLayout.setContentsMargins(0, 0, 0, 0)
        buttonLayout.addStretch()
        self.baffleAddButton = QPushButton(self.tr('Add...'), buttonRow)
        self.baffleAddButton.setObjectName('baffleAddButton')
        self.baffleEditButton = QPushButton(self.tr('Edit...'), buttonRow)
        self.baffleEditButton.setObjectName('baffleEditButton')
        self.baffleRemoveButton = QPushButton(self.tr('Remove'), buttonRow)
        self.baffleRemoveButton.setObjectName('baffleRemoveButton')
        # FA-RB2-8: run createBaffles on the mesh now (backup first, as Mesh Repair does)
        self.baffleCreateNowButton = QPushButton(self.tr('Create Baffles Now'), buttonRow)
        self.baffleCreateNowButton.setObjectName('baffleCreateNowButton')
        self.baffleCreateNowButton.setToolTip(self.tr(
            'Save these baffles, back the polyMesh up to polyMesh.orig and run createBaffles on the mesh now. '
            'The new patches appear on the Boundary Conditions page. A failed run puts the polyMesh back.'))
        for b in (self.baffleAddButton, self.baffleEditButton, self.baffleRemoveButton, self.baffleCreateNowButton):
            buttonLayout.addWidget(b)
        layout.addWidget(buttonRow)
        self.baffleCreateStatus = QLabel('', self)
        self.baffleCreateStatus.setObjectName('baffleCreateStatus')
        self.baffleCreateStatus.setWordWrap(True)
        mutedStyle(self.baffleCreateStatus)
        layout.addWidget(self.baffleCreateStatus)
        self.baffleCreateNowButton.clicked.connect(lambda *_: self.createNowRequested.emit())

        self.baffleAddButton.clicked.connect(self._add)
        self.baffleEditButton.clicked.connect(self._edit)
        self.baffleRemoveButton.clicked.connect(self._remove)
        self.baffleTable.itemDoubleClicked.connect(lambda *_: self._edit())
        self.baffleWorkflowEnabled.toggled.connect(self._updateEnabled)
        self._updateEnabled()

    # ---------------------------------------------------------------- state
    def setWorkflow(self, workflow: BaffleWorkflow):
        self._workflow = workflow or BaffleWorkflow()
        self.baffleWorkflowEnabled.setChecked(self._workflow.enabled)
        self.baffleInternalFacesOnly.setChecked(self._workflow.internalFacesOnly)
        self.baffleUpdateFields.setChecked(self._workflow.updateFields)
        self._reload()

    def workflow(self) -> BaffleWorkflow:
        self._workflow.enabled = self.baffleWorkflowEnabled.isChecked()
        self._workflow.internalFacesOnly = self.baffleInternalFacesOnly.isChecked()
        self._workflow.updateFields = self.baffleUpdateFields.isChecked()
        return self._workflow

    def _updateEnabled(self):
        on = self.baffleWorkflowEnabled.isChecked()
        for w in (self.baffleInternalFacesOnly, self.baffleUpdateFields,
                  self.baffleTable, self.baffleAddButton,
                  self.baffleEditButton, self.baffleRemoveButton, self.baffleCreateNowButton):
            w.setEnabled(on)

    def _reload(self):
        baffles = self._workflow.baffles
        self.baffleTable.setRowCount(len(baffles))
        for row, b in enumerate(baffles):
            cutBy = (b.zoneName if b.sourceType == BaffleSourceType.FACE_ZONE
                     else b.surfaceType.value)
            for col, text in enumerate(
                    (b.name, cutBy, b.ownerPatch, b.neighbourPatch)):
                self.baffleTable.setItem(row, col, QTableWidgetItem(text))

    # ------------------------------------------------------------- actions
    def _add(self):
        dialog = BaffleDialog(self)
        if dialog.exec():
            self._workflow.baffles.append(dialog.result())
            self._reload()

    def _edit(self):
        row = self.baffleTable.currentRow()
        if row < 0 or row >= len(self._workflow.baffles):
            return
        dialog = BaffleDialog(self, self._workflow.baffles[row])
        if dialog.exec():
            self._workflow.baffles[row] = dialog.result()
            self._reload()

    def _remove(self):
        row = self.baffleTable.currentRow()
        if row < 0 or row >= len(self._workflow.baffles):
            return
        del self._workflow.baffles[row]
        self._reload()

    # FA-RB2-8: the page runs createBaffles when this fires (declared last so cited lines stay put).
    createNowRequested = Signal()

    def setCreateStatus(self, text):
        self.baffleCreateStatus.setText(text)

    def values(self) -> dict:
        """The workflow shown, as the plain dict of ``mesh_interfaces.baffles.set``."""
        from foamflow.commands.mesh_interfaces import rules
        return rules.workflow_to_dict(self.workflow())

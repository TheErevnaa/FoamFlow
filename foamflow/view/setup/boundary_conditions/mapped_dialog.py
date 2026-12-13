"""GG-876 (approved 2026-10-29): the "Mapped" boundary type.

A mesh patch of type mapped / mappedInternal (extrudeMesh's inlet in
multiphaseEuler/wallBoilingPolydisperse, pitzDailyLESDevelopedInlet) is a
velocity inlet whose mesh-level mapping is editable here. The inlet values are
the Velocity Inlet dialog's own; the mapping is saved to the optional <mapped>
block and written into constant/polyMesh/boundary (polymesh/boundary.py).
"""
from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QLabel, QLineEdit

from widgets.async_message_box import AsyncMessageBox
from foamflow.commands.boundary import _bsteps, mapped as _mapped
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.libdb import ValueException, DocumentInvalid, dbErrorToMessage
from foamflow.openfoam.polymesh.mapped_patch import (
    METHODS, OFFSET_MODES, mappingFromDB, mappingFromMesh, meshPatchEntry)
from foamflow.base.boundary.velocity_inlet import CoordinateSystem, VelocitySpecification
from .velocity_inlet_dialog import VelocityInletDialog, _applyOfferedProfiles


class MappedDialog(VelocityInletDialog):
    def __init__(self, parent, bcid):
        super().__init__(parent, bcid)
        self.setWindowTitle(self.tr('Mapped'))
        entry = meshPatchEntry(BoundaryDB.getBoundaryRegion(bcid), BoundaryDB.getBoundaryName(bcid))
        mesh = mappingFromMesh(entry)
        self._meshType = mesh['meshType'] if mesh['meshType'] in ('mapped', 'mappedInternal') else 'mappedInternal'

        group = QGroupBox(self.tr('Mapped Patch'), self)
        group.setObjectName('mappedPatchGroup')
        form = QFormLayout(group)
        form.addRow(self.tr('Mesh Patch Type:'), QLabel(self._meshType, group))
        self._neighbourRegion = QLineEdit(group)
        self._neighbourRegion.setObjectName('mappedNeighbourRegion')
        self._neighbourRegion.setPlaceholderText(self.tr('same region'))
        form.addRow(self.tr('Sample Region:'), self._neighbourRegion)
        self._neighbourPatch = QLineEdit(group)
        self._neighbourPatch.setObjectName('mappedNeighbourPatch')
        self._method = QComboBox(group)
        self._method.setObjectName('mappedMethod')
        for m in METHODS:
            self._method.addItem(m or self.tr('default (conformal search)'), m)
        self._method.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)  # UI-A-011
        self._offsetMode = QComboBox(group)
        self._offsetMode.setObjectName('mappedOffsetMode')
        for m in OFFSET_MODES:
            self._offsetMode.addItem(m, m)
        self._offset = [QLineEdit(group) for _ in range(3)]
        for edit, axis in zip(self._offset, 'XYZ'):
            edit.setObjectName('mappedOffset' + axis)
        self._distance = QLineEdit(group)
        self._distance.setObjectName('mappedDistance')
        if self._meshType == 'mapped':
            form.addRow(self.tr('Sample Patch:'), self._neighbourPatch)
            form.addRow(self.tr('Sample Mode (method):'), self._method)
            for w in (self._offsetMode, self._distance, *self._offset):
                w.hide()    # not in this form: would sit loose at the group's corner
        else:
            form.addRow(self.tr('Offset Mode:'), self._offsetMode)
            for edit, axis in zip(self._offset, 'XYZ'):
                form.addRow(self.tr('Offset {0}:').format(axis), edit)
            form.addRow(self.tr('Distance:'), self._distance)
            self._offsetMode.currentIndexChanged.connect(self._updateOffsetEnabled)
            for w in (self._neighbourPatch, self._method):
                w.hide()
        self._ui.dialogContents.layout().insertWidget(0, group)

        saved = mappingFromDB(coredb.CoreDB(), self._xpath)
        data = dict(mesh, **saved) if saved else mesh
        self._neighbourRegion.setText(data['neighbourRegion'])
        self._neighbourPatch.setText(data['neighbourPatch'])
        self._method.setCurrentIndex(max(self._method.findData(data['method']), 0))
        self._offsetMode.setCurrentIndex(max(self._offsetMode.findData(data['offsetMode']), 0))
        for edit, v in zip(self._offset, data['offset']):
            edit.setText(str(v))
        self._distance.setText(str(data['distance']))
        self._updateOffsetEnabled()
        self._updateProfileOptions()  # GAP-JOIN-3: Mapped Value follows the mesh patch type

    def _updateProfileOptions(self):
        # GAP-JOIN-3: Mapped Value is offered only here (a plain Velocity Inlet has
        # no mapper) and only for a Cartesian component inlet on a `mapped` patch.
        super()._updateProfileOptions()
        self._profileTypeCombo.setMappedValueEnabled(
            self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT
            and self._ui.coordinateSystem.currentData() == CoordinateSystem.CARTESIAN
            and self._mappedValueApplies())

    def _mappedValueApplies(self):
        # GAP-JOIN-3: mappedValue needs a mappedPatchBase mesh patch
        # (mappedValueFvPatchField.C:150-160); mappedInternal is not one.
        # Asked from the base __init__, before _meshType is set, so read the mesh.
        entry = meshPatchEntry(BoundaryDB.getBoundaryRegion(self._bcid), BoundaryDB.getBoundaryName(self._bcid))
        return mappingFromMesh(entry)['meshType'] == 'mapped'

    def _updateOffsetEnabled(self):
        direction = self._offsetMode.currentData() == 'direction'
        for edit in self._offset:
            edit.setEnabled(direction)
        self._distance.setEnabled(not direction)

    def mappingData(self) -> dict:
        """The mapping as entered; ValueError on a non-numeric offset/distance.
        The rule is the family's (boundary.fields, group mapped_patch)."""
        raw = {
            'neighbourRegion': self._neighbourRegion.text(),
            'neighbourPatch': self._neighbourPatch.text(),
            'method': self._method.currentData() or '',
            'offsetMode': self._offsetMode.currentData(),
            'offset': [e.text() for e in self._offset],
            'distance': self._distance.text(),
        }
        texts = {'offset': self.tr('Mapped Patch: the offset must be three numbers.'),
                 'distance': self.tr('Mapped Patch: the distance must be a number.'),
                 'patch': self.tr('Mapped Patch: a mapped patch needs a sample patch.')}
        data, refused = _mapped.data_of(self._meshType, raw, texts)
        if refused:
            raise ValueError(refused[2])
        return data

    def saveMapping(self) -> str:
        """Write the <mapped> block; '' on success, else the error text."""
        try:
            steps = _mapped.steps(coredb.CoreDB(), self._xpath, self._meshType, self.mappingData())
            _bsteps.apply_now(steps)
        except ValueError as e:
            return str(e)
        except (ValueException, DocumentInvalid) as e:
            return dbErrorToMessage(e)
        return ''

    def accept(self):
        # VelocityInletDialog._accept saved the inlet values and calls accept()
        # last; the mapping is saved here, and the dialog stays open on error.
        error = self.saveMapping()
        if error:
            AsyncMessageBox().information(self, self.tr('Input Error'), error)
            return
        super().accept()


# ------------------------------------------------------- BND2 Q2 (owner, 2026-11-19; module tail)
# The mapping is saved in the inlet dialog's one transaction (VelocityInletDialog._laterSteps), last,
# after the velocity and the pressure treatment: a refused mapping leaves nothing written (before, the
# inlet values were already saved when the mapping was refused). The mapping is checked before the
# transaction (its refusal is shown in the Input Error box and the dialog stays open, as before).
def _MappedDialog_laterSteps(self):
    data = self.mappingData()                  # ValueError: shown, nothing written
    xpath, meshType = self._xpath, self._meshType
    return lambda db: _mapped.steps(db, xpath, meshType, data)


def _MappedDialog_accept(self):
    if getattr(self, '_savedInOneTransaction', False):
        self._savedInOneTransaction = False
        return VelocityInletDialog.accept(self)    # the mapping was saved with the inlet values
    return _acceptSavingMappingAlone(self)


MappedDialog._laterSteps = _MappedDialog_laterSteps
_acceptSavingMappingAlone = MappedDialog.accept
MappedDialog.accept = _MappedDialog_accept


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# The mapping is group mapped_patch of the inlet dialog's one boundary.fields.set call (VF2: one
# operation per OK), checked before the call (its refusal is shown and the dialog stays open).
def _MappedDialog_mappedGroup(self):
    from . import one_operation as _one
    return _one.mapped_patch_of(self._meshType, self.mappingData())   # ValueError: shown, nothing written


MappedDialog._mappedGroup = _MappedDialog_mappedGroup


_mappedUpdateProfileOptions = MappedDialog._updateProfileOptions


def _updateProfileOptionsAsOffered(self):
    """FF-0777: setMappedValueEnabled re-enabled the mapped profiles that the multiphaseEuler
    filter of ``offered_profiles`` excludes (mappedFlowRateVelocity, mappedVelocityFlux); the
    command's offer is applied last."""
    _mappedUpdateProfileOptions(self)
    _applyOfferedProfiles(self)


MappedDialog._updateProfileOptions = _updateProfileOptionsAsOffered


# ------------------------------------------------- GW.6 widget audit bc/02 (owner-approved, 2026-12-07; module tail)
# Layout only (out_D2 bc/02_mapped, Gemini's layout): the Mapped Patch group keeps its place first, its labels lose
# the colons, Offset X / Y / Z become one 'Offset (x y z)' row in m, and the offset mode shows only the entry it
# uses (Offset for direction, Distance for normal): the other is hidden, not disabled. The values are still read
# and saved from every control as before (mappingData). The rest is the Velocity Inlet's layout (the subclass
# inherits it). Appended so no cited line moves (FF-H712).
_MappedDialog_init_noGW6 = MappedDialog.__init__


def _MappedDialog_init_gw6(self, parent, bcid):
    _MappedDialog_init_noGW6(self, parent, bcid)
    from .bc_layout import xyzRow, unitRow
    group = self.findChild(QGroupBox, 'mappedPatchGroup')
    form = group.layout()
    rows = []
    for r in range(form.rowCount()):
        label = form.itemAt(r, QFormLayout.ItemRole.LabelRole)
        field = form.itemAt(r, QFormLayout.ItemRole.FieldRole)
        rows.append((label.widget() if label else None, field.widget() if field else None))
    while form.rowCount():
        form.takeRow(0)
    names = {self.tr('Mesh Patch Type:'): self.tr('Mesh patch type'), self.tr('Sample Region:'): self.tr('Sample region'),
             self.tr('Sample Patch:'): self.tr('Sample patch'),
             self.tr('Sample Mode (method):'): self.tr('Sample mode (method)'),
             self.tr('Offset Mode:'): self.tr('Offset mode'), self.tr('Distance:'): self.tr('Distance')}
    self._offsetRow = None
    self._distanceRow = None
    for label, field in rows:
        if field in self._offset:
            if label is not None:
                label.hide()
            if field is self._offset[0]:
                self._offsetRow = xyzRow(*self._offset, parent=group, unit='m')
                form.addRow(self.tr('Offset (x y z)'), self._offsetRow)
            continue
        if field is self._distance:
            if label is not None:
                label.hide()
            self._distanceRow = unitRow(self._distance, 'm', parent=group)
            form.addRow(self.tr('Distance'), self._distanceRow)
            continue
        if label is not None:
            label.setText(names.get(label.text(), label.text().rstrip(':')))
        form.addRow(label, field)
    self._updateOffsetEnabled()


def _MappedDialog_updateOffsetShown(self):
    direction = self._offsetMode.currentData() == 'direction'
    for edit in self._offset:
        edit.setEnabled(True)
    self._distance.setEnabled(True)
    group = self.findChild(QGroupBox, 'mappedPatchGroup')
    form = group.layout() if group is not None else None
    if self._meshType == 'mapped' or form is None:
        return
    if getattr(self, '_offsetRow', None) is not None:
        form.setRowVisible(self._offsetRow, direction)
    if getattr(self, '_distanceRow', None) is not None:
        form.setRowVisible(self._distanceRow, not direction)


MappedDialog.__init__ = _MappedDialog_init_gw6
MappedDialog._updateOffsetEnabled = _MappedDialog_updateOffsetShown

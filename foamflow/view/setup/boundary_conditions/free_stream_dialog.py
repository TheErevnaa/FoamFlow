#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from foamflow.base.base import DirectionSpecificationMethod, DirectionSpecificationMethodTexts
from foamflow.commands.boundary import _bsteps, free_stream as _free, thermal_extras as _thermal
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.libdb import DocumentInvalid, ValueException, dbErrorToMessage
from foamflow.coredb.region_db import RegionDB
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from widgets.async_message_box import AsyncMessageBox
from .free_stream_dialog_ui import Ui_FreeStreamDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class FreeStreamDialog(ResizableDialog):
    RELATIVE_XPATH = '/freeStream'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_FreeStreamDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(500, 400)

        # P1-E: Programmatic QScrollArea wrapping
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.layout().removeWidget(self._ui.dialogContents)
        scroll.setWidget(self._ui.dialogContents)
        self.layout().insertWidget(0, scroll)

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.flowDirectionX, 'direction', self.tr('Flow Direction X'))
        apply_numeric_validator_with_feedback(self._ui.flowDirectionY, 'direction', self.tr('Flow Direction Y'))
        apply_numeric_validator_with_feedback(self._ui.flowDirectionZ, 'direction', self.tr('Flow Direction Z'))
        apply_numeric_validator_with_feedback(self._ui.dragDirectionX, 'direction', self.tr('Drag Direction X'))
        apply_numeric_validator_with_feedback(self._ui.dragDirectionY, 'direction', self.tr('Drag Direction Y'))
        apply_numeric_validator_with_feedback(self._ui.dragDirectionZ, 'direction', self.tr('Drag Direction Z'))
        apply_numeric_validator_with_feedback(self._ui.liftDirectionX, 'direction', self.tr('Lift Direction X'))
        apply_numeric_validator_with_feedback(self._ui.liftDirectionY, 'direction', self.tr('Lift Direction Y'))
        apply_numeric_validator_with_feedback(self._ui.liftDirectionZ, 'direction', self.tr('Lift Direction Z'))
        apply_numeric_validator_with_feedback(self._ui.AoA, 'angle', self.tr('Angle of Attack'))
        apply_numeric_validator_with_feedback(self._ui.AoS, 'angle', self.tr('Angle of Sideslip'))
        apply_numeric_validator_with_feedback(self._ui.speed, 'velocity', self.tr('Speed'), xpath=self._xpath + '/velocity/speed')
        apply_numeric_validator_with_feedback(self._ui.pressure, 'pressure', self.tr('Pressure'), xpath=self._xpath + '/pressure/pressure')

        self._turbulenceWidget = None
        self._temperatureWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._temperatureWidget = ConditionalWidgetHelper.temperatureWidget(self._xpath, bcid, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        from .thermal_extras_widget import ThermalExtrasWidget  # GBCS: BFS-006 supersonic free-stream pressure
        self._thermalExtras = ThermalExtrasWidget(self, leaves=('freestreamSupersonic',))
        layout.addWidget(self._thermalExtras)
        self._addMrfFrame(layout, rname)

        self._connectSignalsSlots()

        self._ui.specificationMethod.addItem(DirectionSpecificationMethodTexts[DirectionSpecificationMethod.DIRECT],
                                             DirectionSpecificationMethod.DIRECT)
        self._ui.specificationMethod.addItem(DirectionSpecificationMethodTexts[DirectionSpecificationMethod.AOA_AOS],
                                             DirectionSpecificationMethod.AOA_AOS)

        self._load()

    # The save is the rules of boundary.fields table freeStream (commands/boundary/
    # free_stream.py); the groups' widgets queue their own steps on the batch writer
    # and the supersonic switch and MRF frame follow in a second transaction.
    @qasync.asyncSlot()
    async def _accept(self):
        """Check and save, in the dialog's order.

        1. the direction components and angles (the dialog's texts);
        2. the turbulence, temperature, scalar and species groups queue their
           steps on the batch writer (each may refuse with its own box);
        3. the speed and pressure, then the k-omega widget's data() refusal;
        4. the free stream with the writer and the configuration count, the
           boundary's cache row reloaded after it;
        5. the supersonic switch and the MRF frame.
        """
        try:
            # the rules of boundary.fields table freeStream (commands/boundary/free_stream.py), in the dialog's order
            values = _free.direction_values(self._ui.specificationMethod.currentData().value, self._texts(),
                                            self._labels())

            writer = CoreDBWriter()

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not self._temperatureWidget.appendToWriter(writer):
                return

            if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                return

            if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                return

            values.update(_free.state_values({'speed': self._ui.speed.text(), 'pressure': self._ui.pressure.text()},
                                             self._labels()))
            self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before

            try:
                _bsteps.apply_now(_free.steps(self._xpath, values, writer))
            except ValueException as e:
                raise ValueError(dbErrorToMessage(e)) from e
            finally:
                RegionService.reloadBoundary(self._bcid)
            db = coredb.CoreDB()
            on = self._mrfFrame.isChecked() and not self._mrfFrameGroup.isHidden()
            _bsteps.apply_now(_thermal.steps(db, self._xpath, self._thermalExtras.values())
                              + _free.mrf_steps(db, self._xpath, on, self._mrfZoneCombo.currentData()))
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return
        except DocumentInvalid as e:
            # FF-0248: a schema refusal (e.g. an angle outside [-180, 180]) used to escape the slot.
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))
            return

        self.accept()

    def _labels(self):
        return {'flow': self.tr('Flow Direction'), 'drag': self.tr('Drag Direction'),
                'lift': self.tr('Lift Direction'), 'angle_of_attack': self.tr('Angle of Attack'),
                'angle_of_sideslip': self.tr('Angle of Sideslip'), 'speed': self.tr('Speed'),
                'pressure': self.tr('Pressure')}

    def _texts(self):
        ui = self._ui
        edits = {'flow_direction': (ui.flowDirectionX, ui.flowDirectionY, ui.flowDirectionZ),
                 'drag_direction': (ui.dragDirectionX, ui.dragDirectionY, ui.dragDirectionZ),
                 'lift_direction': (ui.liftDirectionX, ui.liftDirectionY, ui.liftDirectionZ)}
        texts = {f'{k}_{a}': e.text() for k, row in edits.items() for a, e in zip('xyz', row)}
        return {**texts, 'angle_of_attack': ui.AoA.text(), 'angle_of_sideslip': ui.AoS.text()}

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + self.RELATIVE_XPATH

        self._ui.specificationMethod.setCurrentIndex(
            self._ui.specificationMethod.findData(
                DirectionSpecificationMethod(db.getValue(path + '/flowDirection/specificationMethod'))))

        self._ui.flowDirectionX.setText(db.getValue(path + '/flowDirection/flowDirection/x'))
        self._ui.flowDirectionY.setText(db.getValue(path + '/flowDirection/flowDirection/y'))
        self._ui.flowDirectionZ.setText(db.getValue(path + '/flowDirection/flowDirection/z'))
        self._ui.dragDirectionX.setText(db.getValue(path + '/flowDirection/dragDirection/x'))
        self._ui.dragDirectionY.setText(db.getValue(path + '/flowDirection/dragDirection/y'))
        self._ui.dragDirectionZ.setText(db.getValue(path + '/flowDirection/dragDirection/z'))
        self._ui.liftDirectionX.setText(db.getValue(path + '/flowDirection/liftDirection/x'))
        self._ui.liftDirectionY.setText(db.getValue(path + '/flowDirection/liftDirection/y'))
        self._ui.liftDirectionZ.setText(db.getValue(path + '/flowDirection/liftDirection/z'))
        self._ui.AoA.setText(db.getValue(path + '/flowDirection/angleOfAttack'))
        self._ui.AoS.setText(db.getValue(path + '/flowDirection/angleOfSideslip'))

        self._ui.speed.setText(db.getValue(path + '/speed'))
        self._ui.pressure.setText(db.getValue(path + '/pressure'))

        self._turbulenceWidget.load()
        self._temperatureWidget.load()
        self._temperatureWidget.offerProfiles('constant', 'temporalDistribution', 'spatialDistribution')  # R5
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')
        self._thermalExtras.load(db, self._xpath)
        self._loadMrfFrame(db)

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)
        self._ui.specificationMethod.currentIndexChanged.connect(self._specificationMethodChanged)

    def _specificationMethodChanged(self):
        method = self._ui.specificationMethod.currentData()
        if method == DirectionSpecificationMethod.DIRECT:
            self._ui.directFlowDirection.show()
            self._ui.anglesFlowDirection.hide()
        else:
            self._ui.directFlowDirection.hide()
            self._ui.anglesFlowDirection.show()

    # GAP-V03-1: the free stream fixed in a rotating MRF frame. v13
    # MRFFreestreamVelocityFvPatchVectorField.C:41 (freestreamValue0) rotates the free-stream
    # velocity with the zone; MRFPatchField.C:37,52-80 needs MRFZoneName with two or more zones.
    # Offered only when the region has an MRF cell zone, as the wall's MRF Frame group is.
    def _addMrfFrame(self, layout, rname):
        from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox
        from foamflow.openfoam.v13.wall_bc_availability import mrfZoneNames
        self._mrfFrameGroup = QGroupBox(self.tr('MRF Frame'), self)
        self._mrfFrameGroup.setObjectName('mrfFrameGroup')
        form = QFormLayout(self._mrfFrameGroup)
        self._mrfFrame = QCheckBox(self.tr('Free stream fixed in the rotating MRF frame'), self)
        self._mrfFrame.setObjectName('mrfFrame')
        self._mrfFrame.setToolTip(self.tr(
            'The free-stream velocity is given at time 0 and rotates with the MRF cell zone '
            '(OpenFOAM MRFFreestreamVelocity).'))
        form.addRow(self._mrfFrame)
        self._mrfZoneCombo = QComboBox(self)
        self._mrfZoneCombo.setObjectName('mrfZone')
        for zone in mrfZoneNames(rname):
            self._mrfZoneCombo.addItem(zone, zone)
        form.addRow(self.tr('MRF Cell Zone:'), self._mrfZoneCombo)
        self._mrfZoneCombo.setEnabled(False)
        self._mrfFrame.toggled.connect(lambda on: self._mrfZoneCombo.setEnabled(on and self._mrfZoneCombo.count() > 1))
        layout.addWidget(self._mrfFrameGroup)
        self._mrfFrameGroup.setVisible(self._mrfZoneCombo.count() > 0)

    def _loadMrfFrame(self, db):
        path = self._xpath + self.RELATIVE_XPATH
        on = db.exists(path + '/mrfFrame') and db.getValue(path + '/mrfFrame') == 'true'
        self._mrfFrame.setChecked(on and not self._mrfFrameGroup.isHidden())
        if db.exists(path + '/mrfZone'):
            i = self._mrfZoneCombo.findData(db.getValue(path + '/mrfZone') or '')
            if i >= 0:
                self._mrfZoneCombo.setCurrentIndex(i)


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the dialog's OK is ONE writing operation, boundary.fields.set with the
# direction, speed, pressure, supersonic switch and MRF frame as its values (table freeStream) and
# the embedded parts as groups (turbulence, temperature, scalars, species), all or nothing. Before,
# the supersonic switch and the MRF frame were a second transaction. The checks run first, in the
# dialog's order, with the dialog's own messages, as before. The former body is kept for a store
# the operation does not take (no project open, or an input widget that answered with a store
# write: one_operation.GroupWriter).
_acceptLocal = FreeStreamDialog._accept


@qasync.asyncSlot()
async def _acceptInOneOperation(self):
    import inspect
    from . import one_operation as _one
    if not _one.routable():
        return await inspect.unwrap(_acceptLocal)(self)
    try:
        values = _free.direction_values(self._ui.specificationMethod.currentData().value, self._texts(),
                                        self._labels())
        if not self._turbulenceWidget.appendToWriter(CoreDBWriter()):     # its own checks only (a scratch writer)
            return
        if not self._temperatureWidget.appendToWriter(CoreDBWriter()):
            return
        queued = _one.GroupWriter(self._bcid)
        if not self._scalarsWidget.appendToWriter(queued, self._xpath + '/userDefinedScalars'):
            return
        if not await self._speciesWidget.appendToWriter(queued, self._xpath + '/species'):
            return
        inputs = queued.groups()
        if inputs is None:
            return await inspect.unwrap(_acceptLocal)(self)
        values.update(_free.state_values({'speed': self._ui.speed.text(), 'pressure': self._ui.pressure.text()},
                                         self._labels()))
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        values['freestream_supersonic'] = self._thermalExtras.values().get('freestreamSupersonic') == 'true'
        values['mrf_frame'] = self._mrfFrame.isChecked() and not self._mrfFrameGroup.isHidden()
        if values['mrf_frame']:
            values['mrf_zone'] = self._mrfZoneCombo.currentData()
        values = _one.applicable(self._bcid, None, values)
        groups = {name: part for name, part in (('turbulence', _one.turbulence_values(self._turbulenceWidget)),
                                                ('temperature', _one.temperature_of_widget(self._temperatureWidget)),
                                                ('scalars', inputs.get('scalars')),
                                                ('species', inputs.get('species'))) if part}
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return

    try:
        refused = _one.call('boundary.fields.set', self._bcid, values, groups)
    except DocumentInvalid as e:                       # FF-0248, as before
        refused = dbErrorToMessage(e)
    finally:
        RegionService.reloadBoundary(self._bcid)
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return

    self.accept()


FreeStreamDialog._accept = _acceptInOneOperation


# ------------------------------------------------------- AB1.C2-FIX2 F1 (owner decision 1, 2026-12-06; module tail)
# Free Stream on a multiphase case (VoF, drift-flux, multiphase VoF, Euler; measured in v13,
# c2fix2/F1/summary_*.txt). The dialog gains the boundary's per-phase volume fractions (the inflow fraction alpha
# takes at the patch: inletOutlet, alpha.py; group volume_fractions of boundary.fields.set, as the inlets) and, on
# a multiphaseEuler region, the phase whose velocity the free-stream pressure follows (U U.<phase>; table field
# velocity_phase, empty = the continuous phase). Appended so no cited line moves.
_initBeforeMultiphase = FreeStreamDialog.__init__
_loadBeforeMultiphase = FreeStreamDialog._load


def _initWithMultiphase(self, parent, bcid):
    _initBeforeMultiphase(self, parent, bcid)
    from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.v13.euler_bc_policy import free_stream_velocity_phases, is_multiphase_euler
    layout = self._ui.dialogContents.layout()
    rname = BoundaryDB.getBoundaryRegion(bcid)
    self._volumeFractionWidget = ConditionalWidgetHelper.volumeFractionWidget(rname, layout)
    self._velocityPhaseGroup = QGroupBox(self.tr('Free-stream Velocity Phase'), self)
    self._velocityPhaseGroup.setObjectName('velocityPhaseGroup')
    form = QFormLayout(self._velocityPhaseGroup)
    self._velocityPhaseCombo = QComboBox(self)
    self._velocityPhaseCombo.setObjectName('velocityPhase')
    self._velocityPhaseCombo.setToolTip(self.tr(
        'The phase whose velocity the free-stream pressure blend follows (OpenFOAM freestreamPressure "U" entry, '
        'U.<phase>). The continuous phase by default.'))
    try:
        euler = bool(is_multiphase_euler(rname=rname))
    except Exception:                                    # noqa: BLE001 - no solver for the region yet: not Euler
        euler = False
    if euler:
        phases = free_stream_velocity_phases(rname)
        self._velocityPhaseCombo.addItem(self.tr('Continuous phase ({0})').format(MaterialDB.getName(phases[0]))
                                         if phases else self.tr('Continuous phase'), '')
        for mid in phases:
            self._velocityPhaseCombo.addItem(MaterialDB.getName(mid), mid)
    form.addRow(self.tr('Phase:'), self._velocityPhaseCombo)
    layout.addWidget(self._velocityPhaseGroup)
    self._velocityPhaseGroup.setVisible(euler)
    _loadMultiphase(self, coredb.CoreDB())


def _loadMultiphase(self, db):
    if not hasattr(self, '_volumeFractionWidget'):
        return                                           # the first _load runs before the groups exist
    self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
    stored = _free.stored_velocity_phase(db, self._xpath)
    i = self._velocityPhaseCombo.findData(stored)
    if i < 0 and stored:                                 # a stored phase the region no longer has: shown, not dropped
        self._velocityPhaseCombo.addItem(self.tr('Material {0} (not a phase of this region)').format(stored), stored)
        i = self._velocityPhaseCombo.count() - 1
    self._velocityPhaseCombo.setCurrentIndex(max(i, 0))


def _loadWithMultiphase(self):
    _loadBeforeMultiphase(self)
    _loadMultiphase(self, coredb.CoreDB())


def _velocityPhaseShown(self) -> bool:
    return not self._velocityPhaseGroup.isHidden()


FreeStreamDialog.__init__ = _initWithMultiphase
FreeStreamDialog._load = _loadWithMultiphase

_acceptBeforeMultiphase = FreeStreamDialog._accept   # the one-operation OK above (its local fallback inside)


@qasync.asyncSlot()
async def _acceptWithMultiphase(self):
    """The OK with the volume fractions and the velocity phase: ONE boundary.fields.set (values + groups) when the
    store takes the operation; else the former OK, then the two parts through their own operations."""
    import inspect
    from . import one_operation as _one
    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return
    if not _one.routable():
        await inspect.unwrap(_acceptLocal)(self)
        if self.result() and self._volumeFractionWidget.on():
            writer = CoreDBWriter()
            if await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                _bsteps.apply_now([_bsteps.writer(writer)])   # vf2: the local OK applies the batch writer through boundary.window.save
        if self.result() and _velocityPhaseShown(self):
            db = coredb.CoreDB()
            _bsteps.apply_now(_free.velocity_phase_steps(db, self._xpath, self._velocityPhaseCombo.currentData()))
        return
    try:
        values = _free.direction_values(self._ui.specificationMethod.currentData().value, self._texts(),
                                        self._labels())
        if not self._turbulenceWidget.appendToWriter(CoreDBWriter()):     # its own checks only (a scratch writer)
            return
        if not self._temperatureWidget.appendToWriter(CoreDBWriter()):
            return
        queued = _one.GroupWriter(self._bcid)
        if not await self._volumeFractionWidget.appendToWriter(queued, self._xpath + '/volumeFractions'):
            return
        if not self._scalarsWidget.appendToWriter(queued, self._xpath + '/userDefinedScalars'):
            return
        if not await self._speciesWidget.appendToWriter(queued, self._xpath + '/species'):
            return
        inputs = queued.groups()
        if inputs is None:
            return await inspect.unwrap(_acceptLocal)(self)
        values.update(_free.state_values({'speed': self._ui.speed.text(), 'pressure': self._ui.pressure.text()},
                                         self._labels()))
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        values['freestream_supersonic'] = self._thermalExtras.values().get('freestreamSupersonic') == 'true'
        values['mrf_frame'] = self._mrfFrame.isChecked() and not self._mrfFrameGroup.isHidden()
        if values['mrf_frame']:
            values['mrf_zone'] = self._mrfZoneCombo.currentData()
        if _velocityPhaseShown(self):
            values['velocity_phase'] = self._velocityPhaseCombo.currentData() or ''
        values = _one.applicable(self._bcid, None, values)
        groups = {name: part for name, part in (('turbulence', _one.turbulence_values(self._turbulenceWidget)),
                                                ('temperature', _one.temperature_of_widget(self._temperatureWidget)),
                                                ('volume_fractions', inputs.get('volume_fractions')),
                                                ('scalars', inputs.get('scalars')),
                                                ('species', inputs.get('species'))) if part}
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return

    try:
        refused = _one.call('boundary.fields.set', self._bcid, values, groups)
    except DocumentInvalid as e:                       # FF-0248, as before
        refused = dbErrorToMessage(e)
    finally:
        RegionService.reloadBoundary(self._bcid)
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return

    self.accept()


FreeStreamDialog._accept = FreeStreamDialog._acceptWithMultiphase = _acceptWithMultiphase


# ------------------------------------------------------- GW.6 widget audit bc/08 (owner approved, 2026-12-07; module tail)
# out_D2 bc/08_freeStream (hybrid, base fable): a 'Free Stream' group at the top (speed, pressure and, on a
# multiphaseEuler region, the velocity phase), the 'Flow Direction' group directly under it (one title; one x y z
# row per vector), then turbulence, temperature, volume fractions, scalars / species, and the closed 'Advanced'
# section at the end with the supersonic switch and the MRF frame option. Presentation only: every objectName,
# field and the one-operation OK stay as they are; the save path never reads the section's open state. The
# velocity-phase group keeps its objectName and its shown / hidden flag (the OK reads it), only its frame goes.
_FreeStreamDialog_init_noGW6 = FreeStreamDialog.__init__


def _gw6FsUnbox(box):
    box.setTitle('')
    box.setFlat(True)
    box.setStyleSheet('QGroupBox { border: none; margin: 0px; padding: 0px; }')
    lay = box.layout()
    if lay is not None:
        lay.setContentsMargins(0, 0, 0, 0)


def _gw6FsVectorGrid(grid, rows, hidden):
    """Rebuild a label + X | Y | Z grid as one 'label  [x][y][z]' row per vector."""
    from .bc_layout import xyzRow
    while grid.count():
        grid.takeAt(0)
    for w in hidden:
        w.hide()
    for r, (label, text, fields) in enumerate(rows):
        label.setText(text)
        grid.addWidget(label, r, 0)
        grid.addWidget(xyzRow(*fields, parent=grid.parentWidget()), r, 1)
    grid.setColumnStretch(1, 1)


def _gw6FreeStreamLayout(self):
    from PySide6.QtWidgets import QGroupBox, QVBoxLayout, QFormLayout
    from .bc_layout import AdvancedSection
    ui = self._ui
    body = ui.dialogContents.layout()

    # Free Stream: Speed, then Pressure (and the Euler velocity phase under Pressure)
    fs = QGroupBox(self.tr('Free Stream'), ui.dialogContents)
    fs.setObjectName('freeStreamGroup')
    fsLay = QVBoxLayout(fs)
    form = ui.formLayout_3
    for field in (ui.speed, ui.pressure):
        row, _ = form.getWidgetPosition(field)
        label = form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget()
        form.takeRow(row)
        form.addRow(label, field)
    ui.label_10.setText(self.tr('Speed (m/s)'))
    ui.label_9.setText(self.tr('Pressure (Pa)'))
    at = body.indexOf(ui.widget)
    body.removeWidget(ui.widget)
    ui.widget.layout().setContentsMargins(0, 0, 0, 0)
    fsLay.addWidget(ui.widget)
    group = getattr(self, '_velocityPhaseGroup', None)
    if group is not None:
        body.removeWidget(group)
        _gw6FsUnbox(group)
        vpForm = group.layout()
        lbl = vpForm.labelForField(self._velocityPhaseCombo)
        if lbl is not None:
            lbl.setText(self.tr('Velocity phase'))
        fsLay.addWidget(group)
    body.insertWidget(max(at, 0), fs)

    # Flow Direction: moved from below the scroll area to directly under Free Stream, one title
    self.layout().removeWidget(ui.groupBox_2)
    ui.groupBox_2.setTitle(self.tr('Flow Direction'))
    ui.groupBox_2.setMaximumWidth(16777215)          # full width inside the scroll area
    body.insertWidget(body.indexOf(fs) + 1, ui.groupBox_2)
    ui.label_7.setText(self.tr('Specification method'))
    _gw6FsUnbox(ui.directFlowDirection)
    _gw6FsVectorGrid(ui.gridLayout_3,
                     [(ui.label_20, self.tr('Flow direction (x y z)'),
                       (ui.flowDirectionX, ui.flowDirectionY, ui.flowDirectionZ))],
                     (ui.label_21, ui.label_12, ui.label_8))
    ui.groupBox_4.setTitle(self.tr('Direction at AOA = 0, AOS = 0'))
    _gw6FsVectorGrid(ui.gridLayout_4,
                     [(ui.label_25, self.tr('Drag direction (x y z)'),
                       (ui.dragDirectionX, ui.dragDirectionY, ui.dragDirectionZ)),
                      (ui.label_26, self.tr('Lift direction (x y z)'),
                       (ui.liftDirectionX, ui.liftDirectionY, ui.liftDirectionZ))],
                     (ui.label_22, ui.label_23, ui.label_24))
    ui.label_27.setText(self.tr('Angle of attack, AOA (°)'))
    ui.label_28.setText(self.tr('Angle of sideslip, AOS (°)'))

    # Volume fractions right after Temperature
    vf = getattr(self, '_volumeFractionWidget', None)
    if vf is not None and body.indexOf(vf) >= 0:
        body.removeWidget(vf)
        after = -1
        for w in (self._temperatureWidget, self._turbulenceWidget, ui.groupBox_2):
            if w is not None and body.indexOf(w) >= 0:
                after = body.indexOf(w)
                break
        body.insertWidget(after + 1, vf)

    # Advanced (closed): the supersonic switch and the MRF frame option
    adv = AdvancedSection(ui.dialogContents, 'freeStreamAdvanced', self.tr('Advanced'))
    body.removeWidget(self._thermalExtras)
    _gw6FsUnbox(self._thermalExtras)
    teForm = self._thermalExtras.layout()
    cb = self._thermalExtras._checks.get('freestreamSupersonic')
    if cb is not None:
        row, _ = teForm.getWidgetPosition(cb)
        lbl = teForm.itemAt(row, QFormLayout.ItemRole.LabelRole)
        text = lbl.widget().text() if lbl is not None and lbl.widget() is not None else ''
        if lbl is not None and lbl.widget() is not None:
            lbl.widget().deleteLater()
        teForm.takeRow(row)
        cb.setText(text)
        teForm.insertRow(row, cb)
    adv.addWidget(self._thermalExtras)
    body.removeWidget(self._mrfFrameGroup)
    _gw6FsUnbox(self._mrfFrameGroup)
    mrfForm = self._mrfFrameGroup.layout()
    zl = mrfForm.labelForField(self._mrfZoneCombo)
    if zl is not None:
        zl.setText(self.tr('MRF cell zone'))

    def showZone(on):
        mrfForm.setRowVisible(self._mrfZoneCombo, bool(on))
    self._mrfFrame.toggled.connect(showZone)
    showZone(self._mrfFrame.isChecked())
    adv.addWidget(self._mrfFrameGroup)
    body.addWidget(adv)
    body.addStretch(1)
    self._advancedSection = adv
    adv.openIf((cb is not None and cb.isChecked())
               or (self._mrfFrame.isChecked() and not self._mrfFrameGroup.isHidden()))


def _FreeStreamDialog_init_gw6(self, parent, bcid):
    _FreeStreamDialog_init_noGW6(self, parent, bcid)
    _gw6FreeStreamLayout(self)


_FreeStreamDialog_init_gw6.__wrapped__ = _FreeStreamDialog_init_noGW6
FreeStreamDialog.__init__ = _FreeStreamDialog_init_gw6

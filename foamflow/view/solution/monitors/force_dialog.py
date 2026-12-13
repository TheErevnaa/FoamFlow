#!/usr/bin/env python
# -*- coding: utf-8 -*-

from types import SimpleNamespace

import qasync
from PySide6.QtWidgets import QDialog

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.base import DirectionSpecificationMethod, DirectionSpecificationMethodTexts
from foamflow.commands.monitors import rules
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.widgets.region_objects_selector import BoundariesSelector

from .monitor_options import addMonitorOptions
from .write_control import addWriteControlRow, loadWriteControl, readWriteControl
from .force_dialog_ui import Ui_ForceDialog


class ForceDialog(QDialog):
    def __init__(self, parent, uuid=None):
        """Constructs force monitor setup dialog.

        Args:
            name: Force Monitor name. If None, create a new monitor.
        """
        super().__init__(parent)
        self._ui = Ui_ForceDialog()
        self._ui.setupUi(self)
        self._writeControl = addWriteControlRow(self._ui)  # GG-688
        self._advanced = addMonitorOptions(self._ui, 'force', self._writeControl)  # R2-fix5 GFOS
        _addPitchAxisRow(self._ui)  # FA-RL9-4

        self._uuid = uuid
        self._base = None
        self._region = None
        self._isNew = False

        self._boundaries = None

        for method in DirectionSpecificationMethod:
            self._ui.specificationMethod.addItem(DirectionSpecificationMethodTexts[method], method)

        self._connectSignalsSlots()
        self._load()

        if WorkflowAPIFacade.instance().is_solver_running():
            self._ui.monitor.setEnabled(False)
            self._ui.ok.hide()
            self._ui.cancel.setText(self.tr('Close'))

    def getID(self):
        return self._base.uuid

    def reject(self):
        super().reject()

    def _connectSignalsSlots(self):
        self._ui.specificationMethod.currentIndexChanged.connect(self._onSpecificationMethodChanged)
        self._ui.select.clicked.connect(self._selectBoundaries)
        self._ui.ok.clicked.connect(self._accept)
        self._ui.coefficients.toggled.connect(self._ui.groupBox_2.setEnabled)  # FA-A08-2: only forceCoeffs reads them

    def _load(self):
        if self._uuid is None:
            self._isNew = True
            data = rules.new('force')
        else:
            data = rules.stored('force', self._uuid)
            self._ui.nameWidget.hide()
            self._ui.monitor.setTitle(data.monitorBase.name)

        self._base = data.monitorBase
        self._setValues(rules.values_of('force', data))
        self._onSpecificationMethodChanged()
        self._ui.groupBox_2.setEnabled(self._ui.coefficients.isChecked())  # FA-A08-2

    def _vectorEdits(self, name):
        return [getattr(self._ui, name + c) for c in 'XYZ']

    def _setValues(self, v: dict):
        """Show a monitor in the command's shape (commands/monitors/rules.py values_of)."""
        self._ui.name.setText(v['name'])
        self._ui.writeInterval.setText(v['write_interval'])
        loadWriteControl(self._writeControl, SimpleNamespace(writeControl=v['write_control']))
        self._advanced.setValues(v['advanced'])
        self._ui.coefficients.setChecked(v['coefficients'])  # GG-807/WB-297
        self._ui.specificationMethod.setCurrentIndex(
            self._ui.specificationMethod.findData(DirectionSpecificationMethod(v['specification_method'])))
        for key, name in _VECTORS.items():
            for edit, text in zip(self._vectorEdits(name), v[key]):
                edit.setText(text)
        self._ui.AoA.setText(v['angle_of_attack'])
        self._ui.AoS.setText(v['angle_of_sideslip'])
        self._region = v['region']
        self._setBoundaries(v['boundaries'])

    def _values(self) -> dict:
        """The dialog's values in the command's shape."""
        v = {'name': self._ui.name.text(), 'write_interval': self._ui.writeInterval.text(),
             'write_control': readWriteControl(self._writeControl), 'advanced': self._advanced.values(),
             'coefficients': self._ui.coefficients.isChecked(),
             'specification_method': self._ui.specificationMethod.currentData().value,
             'angle_of_attack': self._ui.AoA.text(), 'angle_of_sideslip': self._ui.AoS.text(),
             'region': self._region, 'boundaries': list(self._boundaries or [])}
        for key, name in _VECTORS.items():
            v[key] = [edit.text() for edit in self._vectorEdits(name)]
        return v

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            monitor_routes.save('force', self._values(), self._base, self._isNew)  # monitors.force.*
        except rules.Refused as e:
            await AsyncMessageBox().information(self, self.tr(e.title), str(e))
            return

        super().accept()

    def _setBoundaries(self, boundaries):
        self._boundaries = boundaries

        self._ui.boundaries.clear()
        for bcid in boundaries:
            self._ui.boundaries.addItem(BoundaryDB.getBoundaryText(bcid))

    def _selectBoundaries(self):
        self._dialog = BoundariesSelector(self, self._boundaries)
        self._dialog.accepted.connect(self._boundariesChanged)
        self._dialog.open()

    def _boundariesChanged(self):
        self._region = self._dialog.region()
        self._setBoundaries(self._dialog.selectedItems())

    def _onSpecificationMethodChanged(self):
        method = self._ui.specificationMethod.currentData()
        if method == DirectionSpecificationMethod.DIRECT:
            self._ui.direction.setTitle(self.tr('Direction'))
            self._ui.angles.hide()
        else:
            self._ui.direction.setTitle(self.tr('Direction at AOA=0, AOS=0'))
            self._ui.angles.show()


_VECTORS = {'drag_direction': 'dragDirection', 'lift_direction': 'liftDirection', 'pitch_axis': 'pitchAxis',
            'center_of_rotation': 'centerOfRotation'}


def _addPitchAxisRow(ui):
    """FA-RL9-4: forceCoeffs reads `pitchAxis` (forceCoeffs.C:54); the dialog had no control, so OK reset it."""
    from PySide6.QtWidgets import QLabel
    edit = type(ui.dragDirectionX)
    ui.gridLayout.addWidget(QLabel('Pitch Axis', ui.widget_5), 3, 0, 1, 1)
    for column, name in enumerate(('pitchAxisX', 'pitchAxisY', 'pitchAxisZ'), start=1):
        widget = edit(ui.widget_5)
        widget.setObjectName(name)
        setattr(ui, name, widget)
        ui.gridLayout.addWidget(widget, 3, column, 1, 1)


# FF-0456 (one code path): OK stores through monitors.force.create / .edit (monitor_routes.save)
from . import monitor_routes  # noqa: E402


# ------------------------------------------------- HO3 wave 2 (plan part 3, G6; module tail)
# A force monitor is offered each MRF or rotating moving zone's centre and axis: a row at the end of
# the Center of Rotation group. The button fills the centre of rotation and the pitch axis; OK stores
# them through the monitor's own operation. Nothing is written by the offer itself.
import logging as _logging  # noqa: E402 - module tail

_forceLogger = _logging.getLogger(__name__)
_ForceDialog_init_noZoneOffer = ForceDialog.__init__


def _ForceDialog_init(self, parent, uuid=None):
    _ForceDialog_init_noZoneOffer(self, parent, uuid)
    try:
        _addForceZoneOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        _forceLogger.warning('rotating-zone offer not built', exc_info=True)


def _addForceZoneOffer(self):
    from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QWidget
    from foamflow.base.boundary import zone_links
    offers = zone_links.forceZoneOffers()
    self._zoneOffers = offers
    if not offers:
        return
    row = QWidget(self._ui.groupBox_5)
    row.setObjectName('forceZoneOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    combo = QComboBox(row)
    combo.setObjectName('forceZoneOfferZone')
    for o in offers:
        combo.addItem(o['label'])
    button = QPushButton(self.tr("Use zone's centre and axis"), row)
    button.setObjectName('applyForceZoneOffer')
    button.setToolTip(self.tr('Fill the centre of rotation and the pitch axis from the zone. OK stores them.'))
    button.clicked.connect(lambda: _applyForceZoneOffer(self, combo.currentIndex()))
    layout.addWidget(combo, 1)
    layout.addWidget(button)
    self._ui.formLayout_5.addRow(self.tr('Rotating Zone'), row)
    self._ui.forceZoneOfferZone = combo
    self._ui.applyForceZoneOffer = button


def _applyForceZoneOffer(self, index):
    offers = getattr(self, '_zoneOffers', None) or []
    if not 0 <= index < len(offers):
        return
    o = offers[index]
    ui = self._ui
    for w, v in zip((ui.centerOfRotationX, ui.centerOfRotationY, ui.centerOfRotationZ), o['centre']):
        w.setText(v)
    for w, v in zip((ui.pitchAxisX, ui.pitchAxisY, ui.pitchAxisZ), o['axis']):
        w.setText(v)


_ForceDialog_init.__wrapped__ = _ForceDialog_init_noZoneOffer
ForceDialog.__init__ = _ForceDialog_init


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# The .foammesh's domain and rotating parts give a force monitor its directions (setup.domain,
# setup.frame, setup.rotatingParts): drag along the flow axis, lift the up axis made normal to it,
# pitch axis = lift x drag, centre of rotation the body's centre; a rotating part gives its centre and
# axis. A NEW monitor is filled from the domain; any monitor gets a row "From the FoamMesh file" whose
# button fills them again (it also restores them after a change). OK stores through the monitor's own
# operation (monitors.force.*). v13 forceCoeffs reads CofR, liftDir, dragDir, pitchAxis (forceCoeffs.C).
_ForceDialog_init_noFileOffer = ForceDialog.__init__


def _ForceDialog_init_w3a(self, parent, uuid=None):
    _ForceDialog_init_noFileOffer(self, parent, uuid)
    try:
        _addFileForceOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        _forceLogger.warning('FoamMesh file force offer not built', exc_info=True)


def _addFileForceOffer(self):
    from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QWidget
    from foamflow.base.boundary import handoff_setup
    offers = handoff_setup.forceOffers()
    self._fileForceOffers = offers
    if not offers:
        return
    row = QWidget(self._ui.groupBox_5)
    row.setObjectName('fileForceOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    combo = QComboBox(row)
    combo.setObjectName('fileForceOfferItem')
    for o in offers:
        combo.addItem(o['label'])
    button = QPushButton(self.tr('Use these directions'), row)
    button.setObjectName('applyFileForceOffer')
    button.setToolTip(self.tr('Fill the drag and lift directions, the pitch axis and the centre of rotation '
                              'that the FoamMesh file gives. OK stores them.'))
    button.clicked.connect(lambda: _applyFileForceOffer(self, combo.currentIndex()))
    layout.addWidget(combo, 1)
    layout.addWidget(button)
    self._ui.formLayout_5.addRow(self.tr('From the FoamMesh file'), row)
    self._ui.fileForceOfferItem = combo
    self._ui.applyFileForceOffer = button
    if self._isNew and offers[0]['label'].startswith('Domain'):
        _applyFileForceOffer(self, 0)


def _applyFileForceOffer(self, index):
    offers = getattr(self, '_fileForceOffers', None) or []
    if not 0 <= index < len(offers):
        return
    o = offers[index]
    for key, name in (('drag', 'dragDirection'), ('lift', 'liftDirection'), ('pitch', 'pitchAxis'),
                      ('centre', 'centerOfRotation')):
        if o.get(key) is not None:
            for edit, text in zip(self._vectorEdits(name), o[key]):
                edit.setText(text)


_ForceDialog_init_w3a.__wrapped__ = _ForceDialog_init_noFileOffer
ForceDialog.__init__ = _ForceDialog_init_w3a


# ------------------------------------------------- DF-23 (GW.6 gap, owner yes 2026-12-07; module tail)
# The Pitch Axis row starts blank: OpenFOAM 13 forceCoeffs reads pitchAxis with no default (forceCoeffs.C:167),
# and OK refuses it blank or zero (commands/monitors/rules.py pitch_axis_refusal; in-plane accepted, owner 12-09).
# The approved UX helper: a button "Set drag x lift" under the row fills unit(drag x lift) from the drag and lift
# rows (rules.drag_cross_lift); nothing is stored until OK, which goes through monitors.force.* as before.
_ForceDialog_init_noPitchHelper = ForceDialog.__init__

PITCH_AXIS_TIP = ('Pitch axis: the axis the moment coefficient Cm is taken about. OpenFOAM 13 has no default '
                  '(forceCoeffs.C:167), e.g. (0 0 1) = drag x lift for drag (1 0 0) and lift (0 1 0).')


def _ForceDialog_init_df23(self, parent, uuid=None):
    _ForceDialog_init_noPitchHelper(self, parent, uuid)
    _addPitchAxisHelper(self)


def _addPitchAxisHelper(self):
    from PySide6.QtWidgets import QPushButton
    ui = self._ui
    for edit, example in zip((ui.pitchAxisX, ui.pitchAxisY, ui.pitchAxisZ), ('0', '0', '1')):
        edit.setPlaceholderText(self.tr('e.g. {0}').format(example))
        edit.setToolTip(self.tr(PITCH_AXIS_TIP))
    button = QPushButton(self.tr('Set drag x lift'), ui.widget_5)
    button.setObjectName('setPitchAxisDragCrossLift')
    button.setToolTip(self.tr('Fill the pitch axis with unit(drag x lift) from the drag and lift directions above. '
                              'OK stores it.'))
    button.clicked.connect(lambda: _setPitchAxisDragCrossLift(self))
    ui.gridLayout.addWidget(button, 4, 1, 1, 3)
    ui.setPitchAxisDragCrossLift = button


def _setPitchAxisDragCrossLift(self):
    from PySide6.QtWidgets import QMessageBox
    try:
        texts = rules.drag_cross_lift(self._values())
    except rules.Refused as e:
        QMessageBox.information(self, self.tr(e.title), str(e))
        return
    for edit, text in zip(self._vectorEdits('pitchAxis'), texts):
        edit.setText(text)


_ForceDialog_init_df23.__wrapped__ = _ForceDialog_init_noPitchHelper
ForceDialog.__init__ = _ForceDialog_init_df23

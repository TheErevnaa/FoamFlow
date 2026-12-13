# -*- coding: utf-8 -*-
"""FF-0490: the ABL inlet dialog's case-wide note and its OK through
boundary.fields.set (installed on ABLInletDialog by the dialog module's last line)."""
import qasync
from PySide6.QtCore import QCoreApplication

from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.boundary import _bsteps, inlet_types as _inlets, velocity_inlet as _vi
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import FlowDirectionSpecificationMethod
from foamflow.services.region.region_service import RegionService
from .ABL_inlet_dialog import ABLInletDialog


# FF-0490 (owner's decision 2026-11-18): the dialog writes the case-wide
# /general/atmosphericBoundaryLayer block. (1) A note beside those fields says
# they apply to every atmospheric inlet of the case (text only). (2) OK writes
# them through boundary.fields.set (table ablInlet), the operation an API client
# calls; the scalars and species of this boundary then go through boundary.window.save
# (a second transaction: the view opens none itself). Appended at the tail (cited lines above stay).
_ABLInletDialog_init_plain = ABLInletDialog.__init__


def _ABLInletDialog_init(self, parent, bcid):
    from PySide6.QtWidgets import QLabel
    _ABLInletDialog_init_plain(self, parent, bcid)
    self._caseWideNote = QLabel(self.tr(
        'Flow direction, ground-normal direction, reference values and profile constants are case-wide: '
        'they apply to all atmospheric boundary layer inlets of this case.'), self._ui.dialogContents)
    self._caseWideNote.setObjectName('ablCaseWideNote')
    self._caseWideNote.setWordWrap(True)
    self._ui.dialogContents.layout().insertWidget(0, self._caseWideNote)


@qasync.asyncSlot()
async def _ABLInletDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    try:
        ui = self._ui
        edits = (
            ('flow_direction_x', ui.flowDirectionXComponent, self.tr("Flow Direction X-Component")),
            ('flow_direction_y', ui.flowDirectionYComponent, self.tr("Flow Direction Y-Component")),
            ('flow_direction_z', ui.flowDirectionZComponent, self.tr("Flow Direction Z-Component")),
            ('ground_normal_x', ui.groundNormalDirectionXComponent, self.tr("Ground-Normal Direction X-Component")),
            ('ground_normal_y', ui.groundNormalDirectionYComponent, self.tr("Ground-Normal Direction Y-Component")),
            ('ground_normal_z', ui.groundNormalDirectionZComponent, self.tr("Ground-Normal Direction Z-Component")),
            ('reference_flow_speed', ui.referenceFlowSpeed, self.tr("Reference Flow Speed")),
            ('reference_height', ui.referenceHeight, self.tr("Reference Height")),
            ('surface_roughness_length', ui.surfaceRoughnessLength, self.tr("Surface Roughness Length")),
            ('minimum_z_coordinate', ui.minimumZCoordinate, self.tr("Minimum z-coordinate")))
        values = {'flow_direction_method': FlowDirectionSpecificationMethod(
            ui.flowDirectionSpecMethod.currentData()).value}
        values.update({name: e.text() for name, e, _label in edits})
        values.update({n: e.text() for n, (e, _d) in self._profileEdits.items()})
        # the dialog's checks and texts first, as before (labels, the k-omega refusal)
        refused = _inlets.abl_refusal(values, {name: label for name, _e, label in edits}, None,
                                      QCoreApplication.translate('ABLInletDialog', _inlets.K_OMEGA_REFUSAL))
        if refused:
            raise ValueError(refused[2])
        scalars, species = self._scalarsWidget.data(), self._speciesWidget.data()
        db = coredb.CoreDB()
        extra = _vi.scalars_steps(self._xpath, None if scalars is None
                                  else [(s.scalarID, s.value) for s in scalars])
        if species is not None:
            extra += _vi.species_steps(db, self._xpath, species.mid, [(s.mid, s.value) for s in species.ratios])
        if values['flow_direction_method'] != _inlets.DIRECT:      # the table refuses fields that do not apply
            for a in ('x', 'y', 'z'):
                values.pop(f'flow_direction_{a}', None)
        try:
            # the case-wide block and this boundary's values, then its scalars and species
            session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values}, raw=True)
            if extra:
                session().call('boundary.window.save', {'steps': extra + [_bsteps.validate()]}, raw=True)
        except CommandError as e:
            raise ValueError(window_save.refusal_text(e)) from e
        finally:
            RegionService.reloadBoundary(self._bcid)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return

    self.accept()


ABLInletDialog.__init__ = _ABLInletDialog_init
ABLInletDialog._accept = _ABLInletDialog_accept


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the scalars and species of this boundary are groups of the same
# boundary.fields.set call (before: a second call, boundary.window.save), so the OK is ONE writing
# operation, all or nothing. The checks and texts are the FF-0490 OK's, in its order.
@qasync.asyncSlot()
async def _ABLInletDialog_acceptInOneOperation(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    from . import one_operation as _one
    try:
        ui = self._ui
        edits = (
            ('flow_direction_x', ui.flowDirectionXComponent, self.tr("Flow Direction X-Component")),
            ('flow_direction_y', ui.flowDirectionYComponent, self.tr("Flow Direction Y-Component")),
            ('flow_direction_z', ui.flowDirectionZComponent, self.tr("Flow Direction Z-Component")),
            ('ground_normal_x', ui.groundNormalDirectionXComponent, self.tr("Ground-Normal Direction X-Component")),
            ('ground_normal_y', ui.groundNormalDirectionYComponent, self.tr("Ground-Normal Direction Y-Component")),
            ('ground_normal_z', ui.groundNormalDirectionZComponent, self.tr("Ground-Normal Direction Z-Component")),
            ('reference_flow_speed', ui.referenceFlowSpeed, self.tr("Reference Flow Speed")),
            ('reference_height', ui.referenceHeight, self.tr("Reference Height")),
            ('surface_roughness_length', ui.surfaceRoughnessLength, self.tr("Surface Roughness Length")),
            ('minimum_z_coordinate', ui.minimumZCoordinate, self.tr("Minimum z-coordinate")))
        values = {'flow_direction_method': FlowDirectionSpecificationMethod(
            ui.flowDirectionSpecMethod.currentData()).value}
        values.update({name: e.text() for name, e, _label in edits})
        values.update({n: e.text() for n, (e, _d) in self._profileEdits.items()})
        refused = _inlets.abl_refusal(values, {name: label for name, _e, label in edits}, None,
                                      QCoreApplication.translate('ABLInletDialog', _inlets.K_OMEGA_REFUSAL))
        if refused:
            raise ValueError(refused[2])
        scalars, species = self._scalarsWidget.data(), self._speciesWidget.data()
        if values['flow_direction_method'] != _inlets.DIRECT:      # the table refuses fields that do not apply
            for a in ('x', 'y', 'z'):
                values.pop(f'flow_direction_{a}', None)
        groups = {name: part for name, part in (('scalars', _one.scalars_of_data(scalars)),
                                                ('species', _one.species_of_data(species))) if part}
        try:
            session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values, 'groups': groups},
                           raw=True)
        except CommandError as e:
            raise ValueError(window_save.refusal_text(e)) from e
        finally:
            RegionService.reloadBoundary(self._bcid)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return

    self.accept()


ABLInletDialog._accept = ABLInletDialog._ABLInletDialog_acceptInOneOperation = _ABLInletDialog_acceptInOneOperation


# ------------------------------------------------------- GW.6 lane B (widget audit bc/06, owner 2026-12-07; module tail)
# Case-wide note, then Directions (each vector on one row), Reference Profile (Uref, Zref, z0, minimum z) and a
# closed 'Profile constants (optional)' section that opens by itself when one constant differs from its v13
# default (atmBoundaryLayer.C:115-130). Flow direction is hidden, not greyed, for Surface-Normal. Controls only
# move: objectNames, load, the OK and the operation are unchanged.
_ABLInletDialog_init_before_gw6 = ABLInletDialog.__init__


def _gw6AblLayout(self):
    from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QWidget, QVBoxLayout
    from .bc_layout import AdvancedSection, xyzRow
    from .bc_dialog_base import themedStyle
    from foamflow.view.theming import status_colors
    ui = self._ui
    tr = self.tr
    body = ui.dialogContents.layout()
    themedStyle(self._caseWideNote, lambda: f'color: {status_colors.muted()};')
    # Directions
    ui.groupBox.setTitle(tr('Directions'))
    ui.label_11.setText(tr('Flow direction method'))
    f5 = ui.formLayout_5
    for e in (ui.flowDirectionXComponent, ui.flowDirectionYComponent, ui.flowDirectionZComponent):
        f5.takeRow(e)
    for lbl in (ui.label, ui.label_2, ui.label_3):
        lbl.hide()
    flowRow = xyzRow(ui.flowDirectionXComponent, ui.flowDirectionYComponent, ui.flowDirectionZComponent)
    flowRow.setObjectName('flowDirectionRow')
    f5.addRow(tr('Flow direction (x y z)'), flowRow)
    f2 = ui.formLayout_2
    for e in (ui.groundNormalDirectionXComponent, ui.groundNormalDirectionYComponent,
              ui.groundNormalDirectionZComponent):
        f2.takeRow(e)
    for lbl in (ui.label_4, ui.label_5, ui.label_6):
        lbl.hide()
    groundBox = QWidget(ui.groupBox)
    groundBox.setObjectName('groundNormalRow')
    gf = QFormLayout(groundBox)
    gf.setContentsMargins(0, 0, 0, 0)
    gf.addRow(tr('Ground-normal direction (x y z)'),
              xyzRow(ui.groundNormalDirectionXComponent, ui.groundNormalDirectionYComponent,
                     ui.groundNormalDirectionZComponent))
    ui.verticalLayout_3.addWidget(groundBox)
    ui.groupBox_2.hide()                      # emptied; kept for its objectName
    # Reference Profile
    body.removeWidget(ui.widget)
    ref = QGroupBox(tr('Reference Profile'), ui.dialogContents)
    ref.setObjectName('ablReferenceProfile')
    QVBoxLayout(ref).addWidget(ui.widget)
    ui.widget.layout().setContentsMargins(0, 0, 0, 0)
    body.insertWidget(body.indexOf(ui.groupBox_2) + 1, ref)
    # Profile constants: a closed section with units
    body.removeWidget(self._profileBox)
    sec = AdvancedSection(ui.dialogContents, 'ablProfileConstantsSection', tr('Profile constants (optional)'))
    self._profileBox.setTitle('')
    self._profileBox.setFlat(True)
    self._profileBox.setStyleSheet('QGroupBox { border: none; margin: 0px; padding: 0px; }')
    pf = self._profileBox.layout()
    for name, label in (('kappa', tr('von Karman constant, kappa [-]')),
                        ('Cmu', tr('Turbulence constant, Cmu [-]')),
                        ('Ulower', tr('Velocity offset below Zref, Ulower [m/s]')),
                        ('kLower', tr('Lower turbulent kinetic energy, kLower [m²/s²]')),
                        ('epsilonLower', tr('Lower dissipation rate, epsilonLower [m²/s³]'))):
        lbl = pf.labelForField(self._profileEdits[name][0])
        if lbl is not None:
            lbl.setText(label)
    sec.addWidget(self._profileBox)
    body.insertWidget(body.indexOf(ref) + 1, sec)
    self._ablProfileSection = sec

    def _changed(text, default):
        try:
            return float(text) != float(default)
        except (TypeError, ValueError):
            return str(text).strip() not in ('', str(default))
    sec.openIf(any(_changed(e.text(), d) for e, d in self._profileEdits.values()))
    # one label column across the blocks
    labels = [l for l in ui.dialogContents.findChildren(QLabel)
              if isinstance(l.parentWidget().layout(), QFormLayout) and l.isVisibleTo(ui.dialogContents)
              and l.parentWidget() is not self._profileBox]
    width = max((l.sizeHint().width() for l in labels), default=0)
    for l in labels:
        l.setMinimumWidth(width)
    body.addStretch(1)
    self._onFlowDirectionSpecMethodChanged()


def _ABLInletDialog_onFlowDirectionSpecMethodChanged_gw6(self):
    # hidden, not greyed: the vector is read only for Direct
    direct = self._ui.flowDirectionSpecMethod.currentData() == FlowDirectionSpecificationMethod.DIRECT
    self._ui.flowDirection.setEnabled(direct)
    self._ui.flowDirection.setVisible(direct)


def _ABLInletDialog_init_gw6(self, parent, bcid):
    _ABLInletDialog_init_before_gw6(self, parent, bcid)
    self._gw6AblLayout()


_ABLInletDialog_init_gw6.__wrapped__ = _ABLInletDialog_init_before_gw6
ABLInletDialog.__init__ = _ABLInletDialog_init_gw6
ABLInletDialog._gw6AblLayout = _gw6AblLayout
ABLInletDialog._onFlowDirectionSpecMethodChanged = _ABLInletDialog_onFlowDirectionSpecMethodChanged_gw6

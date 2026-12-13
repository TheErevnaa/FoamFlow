#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog

from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.boundary import _bsteps, inlet_types as _inlets, velocity_inlet as _vi
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, FlowDirectionSpecificationMethod
from foamflow.coredb.region_db import RegionDB
from foamflow.services.region.region_service import RegionService

from .ABL_inlet_dialog_ui import Ui_ABLInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class ABLInletDialog(QDialog):
    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_ABLInletDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(600, 500)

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
        self._generalXPath = BoundaryDB.ABL_INLET_CONDITIONS_XPATH

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.flowDirectionXComponent, 'direction', self.tr('Flow Direction X-Component'))
        apply_numeric_validator_with_feedback(self._ui.flowDirectionYComponent, 'direction', self.tr('Flow Direction Y-Component'))
        apply_numeric_validator_with_feedback(self._ui.flowDirectionZComponent, 'direction', self.tr('Flow Direction Z-Component'))
        
        apply_numeric_validator_with_feedback(self._ui.groundNormalDirectionXComponent, 'direction', self.tr('Ground-Normal Direction X-Component'))
        apply_numeric_validator_with_feedback(self._ui.groundNormalDirectionYComponent, 'direction', self.tr('Ground-Normal Direction Y-Component'))
        apply_numeric_validator_with_feedback(self._ui.groundNormalDirectionZComponent, 'direction', self.tr('Ground-Normal Direction Z-Component'))
        
        apply_numeric_validator_with_feedback(self._ui.referenceFlowSpeed, 'velocity', self.tr('Reference Flow Speed'))
        apply_numeric_validator_with_feedback(self._ui.referenceHeight, 'length', self.tr('Reference Height'))
        apply_numeric_validator_with_feedback(self._ui.surfaceRoughnessLength, 'length', self.tr('Surface Roughness Length'))
        apply_numeric_validator_with_feedback(self._ui.minimumZCoordinate, 'length', self.tr('Minimum z-coordinate'))
        
        # FF-P006 F2: the Pasquill stability class was a dead control. v13
        # atmBoundaryLayer (src/atmosphericModels) reads flowDir, zDir, kappa,
        # Cmu, Uref, Zref, z0, zGround and nothing about stability, and the
        # NextFOAM pasquill* patch fields do not exist in v13, so the group
        # and its writer are removed; the stored leaves are dropped on open
        # (migrate._RETIRED_LEAVES, FA-RF-008).
        self._scalarsWidget = None
        self._speciesWidget = None

        self._ui.flowDirectionSpecMethod.addItem(self.tr('Direct'),
                                                 FlowDirectionSpecificationMethod.DIRECT)
        self._ui.flowDirectionSpecMethod.addItem(self.tr('Surface-Normal'),
                                                 FlowDirectionSpecificationMethod.SURFACE_NORMAL)

        layout = self._ui.dialogContents.layout()
        # MA-036: optional atmBoundaryLayer.C:115-130 constants; the v13 defaults are shown and,
        # while they stay at the default, nothing extra is written.
        from PySide6.QtWidgets import QFormLayout, QGroupBox
        from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit
        self._profileBox = QGroupBox(self.tr('Profile constants (optional)'), self._ui.dialogContents)
        self._profileBox.setObjectName('ablProfileConstants')
        _form = QFormLayout(self._profileBox)
        self._profileEdits = {}
        for _name, _label, _default in (
                ('kappa', self.tr('von Karman constant (kappa)'), '0.41'),
                ('Cmu', self.tr('Turbulence constant (Cmu)'), '0.09'),
                ('Ulower', self.tr('Velocity offset below Zref (Ulower)'), '0'),
                ('kLower', self.tr('Lower turbulent kinetic energy (kLower)'), '0'),
                ('epsilonLower', self.tr('Lower dissipation rate (epsilonLower)'), '0')):
            _edit = BatchableFloatEdit(self._profileBox)
            _edit.setObjectName(_name)
            _edit.setText(_default)
            self._profileEdits[_name] = (_edit, _default)
            _form.addRow(_label, _edit)
        layout.addWidget(self._profileBox)
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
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
            # the dialog's checks in its order, the k-omega refusal (FF-P006 F3) after the flow direction
            refused = _inlets.abl_refusal(values, {name: label for name, _e, label in edits}, None, QCoreApplication.translate('ABLInletDialog', _inlets.K_OMEGA_REFUSAL))
            if refused:
                raise ValueError(refused[2])
            scalars, species = self._scalarsWidget.data(), self._speciesWidget.data()

            db = coredb.CoreDB()
            steps = _inlets.abl_steps(db, values)
            steps += _vi.scalars_steps(self._xpath, None if scalars is None
                                       else [(s.scalarID, s.value) for s in scalars])
            if species is not None:
                steps += _vi.species_steps(db, self._xpath, species.mid, [(s.mid, s.value) for s in species.ratios])
            try:
                _bsteps.apply_now(steps + [_bsteps.validate()])
            except ValueException as e:
                raise ValueError(dbErrorToMessage(e)) from e
            finally:
                RegionService.reloadBoundary(self._bcid)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _load(self):
        db = coredb.CoreDB()
        self._ui.flowDirectionSpecMethod.setCurrentIndex(
            self._ui.flowDirectionSpecMethod.findData(
                FlowDirectionSpecificationMethod(db.getValue(self._generalXPath + '/flowDirection/specMethod'))))
        self._ui.flowDirectionXComponent.setText(db.getValue(self._generalXPath + '/flowDirection/value/x'))
        self._ui.flowDirectionYComponent.setText(db.getValue(self._generalXPath + '/flowDirection/value/y'))
        self._ui.flowDirectionZComponent.setText(db.getValue(self._generalXPath + '/flowDirection/value/z'))

        self._ui.groundNormalDirectionXComponent.setText(db.getValue(self._generalXPath + '/groundNormalDirection/x'))
        self._ui.groundNormalDirectionYComponent.setText(db.getValue(self._generalXPath + '/groundNormalDirection/y'))
        self._ui.groundNormalDirectionZComponent.setText(db.getValue(self._generalXPath + '/groundNormalDirection/z'))

        self._ui.referenceFlowSpeed.setText(db.getValue(self._generalXPath + '/referenceFlowSpeed'))
        self._ui.referenceHeight.setText(db.getValue(self._generalXPath + '/referenceHeight'))
        self._ui.surfaceRoughnessLength.setText(db.getValue(self._generalXPath + '/surfaceRoughnessLength'))
        self._ui.minimumZCoordinate.setText(db.getValue(self._generalXPath + '/minimumZCoordinate'))

        for _name, (_edit, _default) in self._profileEdits.items():
            _xp = self._generalXPath + '/' + _name
            _edit.setText(db.getValue(_xp) if db.exists(_xp) else _default)

        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.flowDirectionSpecMethod.currentIndexChanged.connect(self._onFlowDirectionSpecMethodChanged)
        self._ui.ok.clicked.connect(self._accept)

    def _onFlowDirectionSpecMethodChanged(self):
        self._ui.flowDirection.setEnabled(
            self._ui.flowDirectionSpecMethod.currentData() == FlowDirectionSpecificationMethod.DIRECT)

    @staticmethod
    def checkTurbulenceModel():
        """Refuse the ABL inlet under a k-omega model (FF-P006 F3).

        v13 src/atmosphericModels has atmBoundaryLayerInletVelocity, -K and
        -Epsilon and no omega inlet at all, so an ABL inlet cannot supply the
        omega a k-omega SST run reads.
        """
        if _inlets.k_omega_on():  # the rule boundary.fields ablInlet refuses with
            raise ValueError(QCoreApplication.translate(
                'ABLInletDialog',
                'OpenFOAM v13 has no atmospheric boundary-layer inlet for omega (only Velocity, K and '
                'Epsilon), so the ABL inlet cannot be used with a k-omega turbulence model. '
                'Select a k-epsilon model.'))
from . import ABL_inlet_case_wide  # noqa: E402,F401  FF-0490

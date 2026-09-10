#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt, QSize

from widgets.async_message_box import AsyncMessageBox
from widgets.enum_button_group import EnumButtonGroup

from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, RANSModel, ShieldingFunctions
from foamflow.coredb.turbulence_model_db import TurbulenceRasModels, KEpsilonModel, NearWallTreatment, KOmegaModel
from foamflow.coredb.turbulence_model_db import SubgridScaleModel, LengthScaleModel, TurbulenceModelsDB
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .turbulence_dialog_ui import Ui_TurbulenceDialog
from foamflow.view.theming import status_colors
from foamflow.view.widgets.layout_sizing import ResponsiveGridWidget, configure_form_layout


class TurbulenceModelDialog(ResizableDialog):
    LAYOUT_VERSION = 3

    def preferredSize(self):
        return QSize(1040, 720)

    def contentSafeMinimumSize(self):
        return QSize(860, 600)

    def __init__(self, parent):
        self._turbulenceInitComplete = False
        super().__init__(parent)
        self._ui = Ui_TurbulenceDialog()
        self._ui.setupUi(self)
        self._configureResponsiveShell()

        # P3-C: Enforce minimum boundaries.
        # No inner scroll area: the QStackedWidget keeps each model's panel
        # compact, so the dialog sizes itself to the visible content instead.
        # Keep the minimum height small so the dialog can shrink for models
        # with no sub-model panel (Inviscid, Laminar, Transition SST, ...).
        self.setMinimumSize(640, 360)

        # P1-A: Set up QStackedWidget to manage submodels and prevent layout jumping
        from PySide6.QtWidgets import QStackedWidget, QWidget, QSizePolicy
        self._submodelStack = QStackedWidget(self._ui.widget)
        self._ui.verticalLayout_8.removeWidget(self._ui.kEpsilonModel)
        self._ui.verticalLayout_8.removeWidget(self._ui.kOmegaModel)
        self._ui.verticalLayout_8.removeWidget(self._ui.LESModel)
        self._ui.verticalLayout_8.removeWidget(self._ui.DESModel)
        
        self._submodelStack.addWidget(self._ui.kEpsilonModel)
        self._submodelStack.addWidget(self._ui.kOmegaModel)
        self._submodelStack.addWidget(self._ui.LESModel)
        self._submodelStack.addWidget(self._ui.DESModel)
        self._emptySubmodelWidget = QWidget(self._submodelStack)
        self._submodelStack.addWidget(self._emptySubmodelWidget)

        # k-omega has a single variant (SST) in OpenFOAM 13 — a group box with
        # one radio button looks broken. Show an informative note instead;
        # the hidden SST radio stays checked so load/save keep working.
        from PySide6.QtWidgets import QLabel, QVBoxLayout
        self._kOmegaInfoPage = QWidget(self._submodelStack)
        _koLayout = QVBoxLayout(self._kOmegaInfoPage)
        _koLabel = QLabel(self.tr(
            'Variant: <b>k-omega SST</b><br>'
            '<span style="color: gray;">The SST formulation is the only k-omega '
            'variant available in OpenFOAM 13.</span>'))
        _koLabel.setWordWrap(True)
        _koLayout.addWidget(_koLabel)
        _koLayout.addStretch()
        self._submodelStack.addWidget(self._kOmegaInfoPage)

        self._ui.verticalLayout_8.addWidget(self._submodelStack)

        # Allow QStackedWidget to shrink when shorter panels are shown
        self._submodelStack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        # The shell controls the pane allocation.  Do not let a catalogue size
        # hint force the details pane off-screen.
        self._ui.widget.setMinimumWidth(300)

        # NOTE: do NOT call setVisible(True) on the stacked pages here.
        # QStackedWidget manages page visibility itself; forcing all pages
        # visible makes them paint on top of each other (overlapping
        # "k-epsilon Model"/"k-omega Model" artifact).

        self._modelRadios = EnumButtonGroup()

        self._kEpsilonModelRadios = EnumButtonGroup()
        self._kOmegaModelRadios = EnumButtonGroup()
        self._nearWallTreatmentRadios = EnumButtonGroup()

        self._RANSModelRadios = EnumButtonGroup()
        self._shieldingFunctionsRadios = EnumButtonGroup()
        self._DESLengthScaleModelRadios = EnumButtonGroup()

        self._subgridScaleModelRadios = EnumButtonGroup()
        self._LESLengthScaleModelRadios = EnumButtonGroup()

        self._xpath = TurbulenceModelsDB.TURBULENCE_MODELS_XPATH

        self._modelRadios.addEnumButton(self._ui.inviscid,        TurbulenceModel.INVISCID)
        self._modelRadios.addEnumButton(self._ui.laminar,         TurbulenceModel.LAMINAR)
        self._modelRadios.addEnumButton(self._ui.spalartAllmaras, TurbulenceModel.SPALART_ALLMARAS)
        self._modelRadios.addEnumButton(self._ui.kEpsilon,        TurbulenceModel.K_EPSILON)
        self._modelRadios.addEnumButton(self._ui.kOmega,          TurbulenceModel.K_OMEGA)
        self._modelRadios.addEnumButton(self._ui.transitionSST,   TurbulenceModel.TRANSITION_SST)
        self._modelRadios.addEnumButton(self._ui.DES,             TurbulenceModel.DES)
        self._modelRadios.addEnumButton(self._ui.LES,             TurbulenceModel.LES)

        # P2-D: Selector tooltips
        self._ui.inviscid.setToolTip(self.tr("Inviscid flow (zero viscosity). Suitable for high-speed gas flows where viscous effects are negligible."))
        self._ui.laminar.setToolTip(self.tr("Laminar flow model. No turbulence modeling is applied."))
        self._ui.spalartAllmaras.setToolTip(self.tr("Spalart-Allmaras one-equation model. Widely used for aerospace and external aerodynamics applications."))
        self._ui.kEpsilon.setToolTip(self.tr("k-epsilon two-equation model. Suitable for general-purpose, high Reynolds number industrial flows."))
        self._ui.kOmega.setToolTip(self.tr("k-omega SST two-equation model. Combines the best features of k-omega near walls and k-epsilon in the free stream."))
        self._ui.transitionSST.setToolTip(self.tr("Transition SST model (4 equations). Models the transition of laminar flow to turbulent boundary layers."))
        self._ui.DES.setToolTip(self.tr("Detached Eddy Simulation (DES). Hybrid RANS-LES approach for massively separated flows (Transient only)."))
        self._ui.LES.setToolTip(self.tr("Large Eddy Simulation (LES). Directly resolves large turbulent structures while modeling small scales (Transient only)."))

        # P1-C: Live validators and tooltips application
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.energyPrandtlNumber, 'generic_positive', self.tr('Energy Prandtl Number'), xpath='/thermal/energyPrandtlNumber')
        apply_numeric_validator_with_feedback(self._ui.wallPrandtlNumber, 'generic_positive', self.tr('Wall Prandtl Number'), xpath='/thermal/wallPrandtlNumber')
        apply_numeric_validator_with_feedback(self._ui.threshold, 'generic_positive', self.tr('Threshold'), xpath='/k-epsilon/realizable/threshold')
        apply_numeric_validator_with_feedback(self._ui.blendingWidth, 'generic_positive', self.tr('Blending Width'), xpath='/k-epsilon/realizable/blendingWidth')
        apply_numeric_validator_with_feedback(self._ui.cDES, 'generic_positive', self.tr('cDES'), xpath='/des/modelConstants/DES')
        apply_numeric_validator_with_feedback(self._ui.cDESKEpsilon, 'generic_positive', self.tr('cDES (k-epsilon)'), xpath='/des/modelConstants/DESKEpsilon')
        apply_numeric_validator_with_feedback(self._ui.cDESKOmega, 'generic_positive', self.tr('cDES (k-omega)'), xpath='/des/modelConstants/DESKOmega')
        apply_numeric_validator_with_feedback(self._ui.ck, 'generic_positive', self.tr('ck'), xpath='/les/modelConstants/k')
        apply_numeric_validator_with_feedback(self._ui.ce, 'generic_positive', self.tr('ce'), xpath='/les/modelConstants/e')
        apply_numeric_validator_with_feedback(self._ui.cw, 'generic_positive', self.tr('cw'), xpath='/les/modelConstants/w')
        apply_numeric_validator_with_feedback(self._ui.turbulentSchmidtNumber, 'generic_positive', self.tr('Turbulent Schmidt Number'), xpath='/speciesAndScalars/turbulentSchmidtNumber')

        self._kEpsilonModelRadios.addEnumButton(self._ui.standard,   KEpsilonModel.STANDARD)
        self._kEpsilonModelRadios.addEnumButton(self._ui.RNG,        KEpsilonModel.RNG)
        self._kEpsilonModelRadios.addEnumButton(self._ui.realizable, KEpsilonModel.REALIZABLE)

        self._kOmegaModelRadios.addEnumButton(self._ui.SST, KOmegaModel.SST)

        self._nearWallTreatmentRadios.addEnumButton(self._ui.standardWallFunction,  NearWallTreatment.STANDARD_WALL_FUNCTIONS)
        self._nearWallTreatmentRadios.addEnumButton(self._ui.enhancedWallTreatment, NearWallTreatment.ENHANCED_WALL_TREATMENT)

        self._RANSModelRadios.addEnumButton(self._ui.RANSSpalartAllmaras,   RANSModel.SPALART_ALLMARAS)
        self._RANSModelRadios.addEnumButton(self._ui.RANSKOmegaSST,         RANSModel.K_OMEGA_SST)

        self._shieldingFunctionsRadios.addEnumButton(self._ui.DDES, ShieldingFunctions.DDES)
        self._shieldingFunctionsRadios.addEnumButton(self._ui.IDDES, ShieldingFunctions.IDDES)

        self._DESLengthScaleModelRadios.addEnumButton(self._ui.DESCubeRootVolume, LengthScaleModel.CUBE_ROOT_VOLUME)
        self._DESLengthScaleModelRadios.addEnumButton(self._ui.DESVanDriest, LengthScaleModel.VAN_DRIEST)
        self._DESLengthScaleModelRadios.addEnumButton(self._ui.DESSmooth, LengthScaleModel.SMOOTH)

        self._subgridScaleModelRadios.addEnumButton(self._ui.smagorinskyLilly,          SubgridScaleModel.SMAGORINSKY)
        self._subgridScaleModelRadios.addEnumButton(self._ui.WALE,                      SubgridScaleModel.WALE)
        self._subgridScaleModelRadios.addEnumButton(self._ui.kineticEnergyTransport,    SubgridScaleModel.DYNAMIC_KEQN)
        self._subgridScaleModelRadios.addEnumButton(self._ui.oneEquationEddyViscosity,  SubgridScaleModel.KEQN)

        self._LESLengthScaleModelRadios.addEnumButton(self._ui.LESCubeRootVolume, LengthScaleModel.CUBE_ROOT_VOLUME)
        self._LESLengthScaleModelRadios.addEnumButton(self._ui.LESVanDriest, LengthScaleModel.VAN_DRIEST)
        self._LESLengthScaleModelRadios.addEnumButton(self._ui.LESSmooth, LengthScaleModel.SMOOTH)

        self._ui.LES.setEnabled(GeneralDB.isTimeTransient())
        self._ui.DES.setEnabled(GeneralDB.isTimeTransient())
        if not GeneralDB.isTimeTransient():
            self._ui.LES.setToolTip(self.tr(
                'LES requires Transient simulation. Change Time in General settings to enable.'))
            self._ui.DES.setToolTip(self.tr(
                'DES requires Transient simulation. Change Time in General settings to enable.'))

        if not ModelsDB.isSpeciesModelOn():
            self._ui.schmidtNumber.hide()

        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        self._is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13
        if self._is_v13:
            self._ui.RASModelConstants.hide()
            self._ui.DESModelConstants.hide()
            self._ui.LESModelConstants.hide()

            from PySide6.QtWidgets import QGroupBox, QFormLayout, QVBoxLayout
            self._v13CoeffsGroup = QGroupBox(self._ui.widget_4)
            self._v13CoeffsGroup.setTitle(self.tr("Model Constants"))
            self._v13CoeffsLayout = QFormLayout(self._v13CoeffsGroup)
            configure_form_layout(self._v13CoeffsLayout, wrap=True)
            self._ui.verticalLayout_16.insertWidget(0, self._v13CoeffsGroup)

            # P1-A: Renamed from "Required Fields" with explanatory tooltip
            self._requiredFieldsGroup = QGroupBox(self._ui.widget_4)
            self._requiredFieldsGroup.setTitle(self.tr("OpenFOAM Fields Written"))
            self._requiredFieldsGroup.setToolTip(self.tr(
                "These are OpenFOAM field files and default wall functions generated "
                "or required by the selected turbulence model. Initial values are set "
                "in Initialization and boundary values in Boundary Conditions."))
            self._requiredFieldsLayout = QVBoxLayout(self._requiredFieldsGroup)
            self._ui.verticalLayout_16.insertWidget(1, self._requiredFieldsGroup)

            # P1-A: Remove expanding vertical gaps in v13 right column
            self._ui.verticalLayout_16.addStretch()

        # Expert turbulence overrides (wired 2026-06-10)
        # xpaths: /models/turbulenceModels/printCoeffs,
        #         /models/turbulenceModels/expert/{rawMomentumTransport,rawModelCoeffs}
        from PySide6.QtWidgets import QWidget as _QW, QFormLayout as _QFL, QCheckBox as _QCB, QLineEdit as _QLE
        from foamflow.view.widgets.collapsible_group import CollapsibleGroup as _CG
        self._expertGroup = _CG(
            self.tr('Expert / Raw Overrides'), 'turbulenceExpertOverrides', self)
        _expertBody = _QW()
        _expertForm = _QFL(_expertBody)
        self._printCoeffsCb = _QCB(self.tr('Print model coefficients to log (printCoeffs)'))
        self._printCoeffsCb.setToolTip(self.tr(
            'OpenFOAM: momentumTransport -> printCoeffs. Logs effective model constants at startup.'))
        _expertForm.addRow(self._printCoeffsCb)
        self._rawMomentumTransportEdit = _QLE()
        self._rawMomentumTransportEdit.setToolTip(self.tr(
            'Raw momentumTransport dictionary override (expert). Empty = use structured settings.'))
        _expertForm.addRow(self.tr('Raw momentumTransport dict:'), self._rawMomentumTransportEdit)
        self._rawModelCoeffsEdit = _QLE()
        self._rawModelCoeffsEdit.setToolTip(self.tr(
            'Raw <model>Coeffs dictionary override (expert). Empty = use Model Constants above.'))
        _expertForm.addRow(self.tr('Raw model coefficients dict:'), self._rawModelCoeffsEdit)
        self._expertGroup.setBodyWidget(_expertBody)
        if getattr(self, '_is_v13', False):
            self._ui.verticalLayout_16.insertWidget(2, self._expertGroup)
        else:
            self._ui.verticalLayout_16.addWidget(self._expertGroup)

        self._setupOUForceEditor()

        # P3-B: Add Reset button to button bar
        from PySide6.QtWidgets import QPushButton
        self._resetButton = QPushButton(self.tr("Reset to Defaults"), self)
        self._resetButton.setObjectName('resetButton')
        self._resetButton.setToolTip(self.tr(
            "Reset all turbulence model settings to their default values."))
        # Insert before OK button in the button bar layout
        button_layout = self._ui.ok.parentWidget().layout()
        ok_index = button_layout.indexOf(self._ui.ok)
        button_layout.insertWidget(ok_index, self._resetButton)

        self._connectSignalsSlots()
        if getattr(self, '_is_v13', False):
            self._buildV13ModelSelector()
        self._load()

        # --- Tab order fix ---
        # QStackedWidget reparenting of submodel panels and programmatic
        # insertWidget calls break the Designer-generated tab chain.
        # Re-establish a logical spine for model selection radios.
        self.setTabOrder(self._ui.inviscid, self._ui.laminar)
        self.setTabOrder(self._ui.laminar, self._ui.spalartAllmaras)
        self.setTabOrder(self._ui.spalartAllmaras, self._ui.kEpsilon)
        self.setTabOrder(self._ui.kEpsilon, self._ui.kOmega)
        self.setTabOrder(self._ui.kOmega, self._ui.transitionSST)
        self.setTabOrder(self._ui.transitionSST, self._ui.DES)
        self.setTabOrder(self._ui.DES, self._ui.LES)
        self.setTabOrder(self._ui.LES, self._ui.energyPrandtlNumber)
        self.setTabOrder(self._ui.energyPrandtlNumber, self._ui.wallPrandtlNumber)
        self.setTabOrder(self._resetButton, self._ui.ok)
        self._turbulenceInitComplete = True

    def resizeEvent(self, event):
        # A caller may deliberately choose a compact initial size (for
        # example a 1366x768 laptop layout). That explicit post-construction
        # choice must take precedence over geometry saved on a larger screen.
        if (getattr(self, '_turbulenceInitComplete', False)
                and not self.isVisible()
                and not self._initial_show_done):
            self._skipGeometryRestoreOnce = True
        super().resizeEvent(event)

    def _configureResponsiveShell(self):
        """Keep the catalogue and details panes stable while the dialog grows.

        The Designer form historically placed an expanding spacer between the
        two-pane content and the action row.  On a restored 1040x720 window the
        spacer consumed the extra height, leaving the catalogue clipped to its
        size hint.  The catalogue's own two-column size hint could then take
        most of the horizontal space.  Make the content row the sole vertical
        stretch owner and size both panes from the available viewport instead.
        """
        from PySide6.QtWidgets import QSizePolicy

        root = self._ui.verticalLayout_7
        for index in range(root.count() - 1, -1, -1):
            item = root.itemAt(index)
            if item.spacerItem() is not None:
                root.takeAt(index)

        root.setStretchFactor(self._ui.widget_2, 1)
        root.setStretchFactor(self._ui.widget_3, 0)

        content_policy = self._ui.widget_2.sizePolicy()
        content_policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
        self._ui.widget_2.setSizePolicy(content_policy)

        action_policy = self._ui.widget_3.sizePolicy()
        action_policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
        self._ui.widget_3.setSizePolicy(action_policy)

        # At standard width the model catalogue receives 60% and the details
        # pane 40%.  Equal 300px minimums provide a clean compact fallback.
        self._ui.horizontalLayout.setSpacing(12)
        self._ui.horizontalLayout.setStretch(0, 3)
        self._ui.horizontalLayout.setStretch(1, 2)
        for pane in (self._ui.widget, self._ui.widget_4):
            policy = pane.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
            policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
            pane.setSizePolicy(policy)
            pane.setMinimumWidth(300)

        self._ui.verticalLayout_16.setContentsMargins(0, 0, 0, 0)

    def _connectSignalsSlots(self):
        self._modelRadios.selectionChanged.connect(self._modelChanged)
        self._kEpsilonModelRadios.selectionChanged.connect(self._kEpsilonModelChanged)
        self._nearWallTreatmentRadios.selectionChanged.connect(self._nearWallTreatmentChanged)
        self._RANSModelRadios.selectionChanged.connect(self._RANSModelChanged)
        self._ui.delayedDES.stateChanged.connect(self._delayedDESChanged)
        self._shieldingFunctionsRadios.selectionChanged.connect(self._updateDESLengthScaleModelVisibility)
        self._subgridScaleModelRadios.selectionChanged.connect(self._updateLESConstantsVisibility)
        self._ui.ok.clicked.connect(self._accept)
        self._resetButton.clicked.connect(self._resetToDefaults)

        if getattr(self, '_is_v13', False):
            self._modelRadios.selectionChanged.connect(self._onModelSelectionChanged)
            self._kEpsilonModelRadios.selectionChanged.connect(self._onModelSelectionChanged)
            self._RANSModelRadios.selectionChanged.connect(self._onModelSelectionChanged)
            self._shieldingFunctionsRadios.selectionChanged.connect(self._onModelSelectionChanged)
            self._subgridScaleModelRadios.selectionChanged.connect(self._onModelSelectionChanged)
            self._ui.delayedDES.stateChanged.connect(self._onModelSelectionChanged)

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            with coredb.CoreDB() as db:
                # Expert overrides (wired 2026-06-10)
                def _eset(xp, value):
                    try:
                        db.setValue(xp, str(value))
                    except LookupError:
                        pass
                _eset(self._xpath + '/printCoeffs',
                      'true' if self._printCoeffsCb.isChecked() else 'false')
                _eset(self._xpath + '/expert/rawMomentumTransport',
                      self._rawMomentumTransportEdit.text())
                _eset(self._xpath + '/expert/rawModelCoeffs',
                      self._rawModelCoeffsEdit.text())

                if getattr(self, '_is_v13', False):
                    self._saveV13Selector(db)
                else:
                    model = self._modelRadios.checkedData()
                    TurbulenceModelsDB.updateModel(db, model)

                    if model in TurbulenceRasModels:
                        if model == TurbulenceModel.K_EPSILON:
                            kEpsilonModel = self._kEpsilonModelRadios.checkedData()
                            db.setValue(self._xpath + '/k-epsilon/model', kEpsilonModel.value,
                                        self.tr('k-epsilon Model'))

                            if kEpsilonModel == KEpsilonModel.REALIZABLE:
                                nearWallTreatment = self._nearWallTreatmentRadios.checkedData()
                                db.setValue(self._xpath + '/k-epsilon/realizable/nearWallTreatment',
                                            nearWallTreatment.value, self.tr('Near-wall Treatment'))
                                if nearWallTreatment == NearWallTreatment.ENHANCED_WALL_TREATMENT:
                                    db.setValue(self._xpath + '/k-epsilon/realizable/threshold',
                                                self._ui.threshold.text(), self.tr('Reynolds Threshold'))
                                    db.setValue(self._xpath + '/k-epsilon/realizable/blendingWidth',
                                                self._ui.blendingWidth.text(), self.tr('Reynolds Blending Width'))
                        elif model == TurbulenceModel.K_OMEGA:
                            kOmegaModel = self._kOmegaModelRadios.checkedData()
                            db.setValue(self._xpath + '/k-omega/model', kOmegaModel.value, self.tr('k-omega Model'))

                        TurbulenceModelsDB.setEnergyPrandtlNumber(
                            db, self._ui.energyPrandtlNumber.text(), self.tr('Energy Prandtl Number'))
                        TurbulenceModelsDB.setWallPrandtlNumber(
                            db, self._ui.wallPrandtlNumber.text(), self.tr('Wall Prandtl Number'))
                    elif model == TurbulenceModel.DES:
                        ransModel = self._RANSModelRadios.checkedData()
                        db.setValue(self._xpath + '/des/RANSModel', ransModel.value, self.tr('DES RANS Model'))
                        if ransModel == RANSModel.SPALART_ALLMARAS:
                            db.setValue(self._xpath + '/des/spalartAllmarasOptions/lowReDamping',
                                        'true' if self._ui.lowReDamping.isChecked() else 'false',
                                        self.tr('Low-Re Damping'))
                            db.setValue(self._xpath + '/des/modelConstants/DES', self._ui.cDES.text(),
                                        self.tr('DES Model Constants'))
                        elif ransModel == RANSModel.K_OMEGA_SST:
                            db.setValue(self._xpath + '/des/modelConstants/DESKOmega', self._ui.cDESKOmega.text(),
                                        self.tr('k-omega DES Model Constants'))
                            db.setValue(self._xpath + '/des/modelConstants/DESKEpsilon', self._ui.cDESKEpsilon.text(),
                                        self.tr('k-epsilon DES Model Constants'))

                        delayedDES = self._ui.delayedDES.isChecked()
                        db.setValue(self._xpath + '/des/DESOptions/delayedDES', 'true' if delayedDES else 'false',
                                    self.tr('Delayed DES'))
                        shieldingFunctions = None
                        if delayedDES:
                            shieldingFunctions = self._shieldingFunctionsRadios.checkedData()
                            db.setValue(self._xpath + '/des/shieldingFunctions',
                                        shieldingFunctions.value, self.tr('Shielding Functions'))
                        if shieldingFunctions != ShieldingFunctions.IDDES:
                            db.setValue(self._xpath + '/des/lengthScaleModel',
                                        self._DESLengthScaleModelRadios.checkedData().value,
                                        self.tr('DES Length Scale Model'))
                    elif model == TurbulenceModel.LES:
                        subgridScaleModel = self._subgridScaleModelRadios.checkedData()
                        db.setValue(self._xpath + '/les/subgridScaleModel', subgridScaleModel.value,
                                    self.tr('LES Subgrid Scale Model'))
                        db.setValue(self._xpath + '/les/lengthScaleModel',
                                    self._LESLengthScaleModelRadios.checkedData().value,
                                    self.tr('LES Length Scale Model'))

                        if subgridScaleModel != SubgridScaleModel.DYNAMIC_KEQN:
                            db.setValue(self._xpath + '/les/modelConstants/k', self._ui.ck.text(),
                                        self.tr('LES Model Constants k'))
                            db.setValue(self._xpath + '/les/modelConstants/e', self._ui.ce.text(),
                                        self.tr('LES Model Constants e'))
                        if subgridScaleModel == SubgridScaleModel.WALE:
                            db.setValue(self._xpath + '/les/modelConstants/w', self._ui.cw.text(),
                                        self.tr('LES Model Constants w'))

                    if ModelsDB.isSpeciesModelOn():
                        TurbulenceModelsDB.setTurbulentSchmidtNumber(
                            db, self._ui.turbulentSchmidtNumber.text(), self.tr('Turbulent Schmidt Number'))

                self._ouForceEditor.save(db)

                super().accept()
        except ConfigurationException as ex:
            await AsyncMessageBox().information(self, self.tr('Model Change Failed'), str(ex))
        except ValueException as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))

    def _load(self):
        # v13 uses the generated registry selector (built in __init__); the old
        # static-radio filtering (_filterMainModels) is no longer used.
        db = coredb.CoreDB()

        # Expert overrides (wired 2026-06-10)
        def _eget(xp, default=''):
            try:
                return db.getValue(xp) or default
            except LookupError:
                return default
        self._printCoeffsCb.setChecked(
            _eget(self._xpath + '/printCoeffs', 'false').lower() == 'true')
        self._rawMomentumTransportEdit.setText(
            _eget(self._xpath + '/expert/rawMomentumTransport'))
        self._rawModelCoeffsEdit.setText(
            _eget(self._xpath + '/expert/rawModelCoeffs'))

        # Temporarily disconnect during load to avoid warning dialogs
        self._modelRadios.selectionChanged.disconnect(self._modelChanged)

        if getattr(self, '_is_v13', False):
            # Option B: the generated selector owns model selection. Load it
            # directly from the canonical modelKey; `model` is kept only for the
            # shared tail below (coarse _currentModel bookkeeping).
            self._loadV13Selector()
            model = TurbulenceModelsDB.getModel()
        else:
            model = TurbulenceModel(db.getValue(self._xpath + '/model'))
            self._modelRadios.setCheckedData(model)
            self._kEpsilonModelRadios.setCheckedData(KEpsilonModel(db.getValue(self._xpath + '/k-epsilon/model')))
            self._kOmegaModelRadios.setCheckedData(KOmegaModel(db.getValue(self._xpath + '/k-omega/model')))
            self._nearWallTreatmentRadios.setCheckedData(
                NearWallTreatment(db.getValue(self._xpath + '/k-epsilon/realizable/nearWallTreatment')))

            self._RANSModelRadios.setCheckedData(RANSModel(db.getValue(self._xpath + '/des/RANSModel')))
            self._ui.lowReDamping.setChecked(
                db.getValue(self._xpath + '/des/spalartAllmarasOptions/lowReDamping') == 'true')
            self._ui.delayedDES.setChecked(db.getValue(self._xpath + '/des/DESOptions/delayedDES') == 'true')
            self._shieldingFunctionsRadios.setCheckedData(
                ShieldingFunctions(db.getValue(self._xpath + '/des/shieldingFunctions')))
            self._DESLengthScaleModelRadios.setCheckedData(
                LengthScaleModel(db.getValue(self._xpath + '/des/lengthScaleModel')))

            self._subgridScaleModelRadios.setCheckedData(
                SubgridScaleModel(db.getValue(self._xpath + '/les/subgridScaleModel')))
            self._LESLengthScaleModelRadios.setCheckedData(
                LengthScaleModel(db.getValue(self._xpath + '/les/lengthScaleModel')))

            self._ui.energyPrandtlNumber.setText(TurbulenceModelsDB.getEnergyPrandtlNumber())
            self._ui.wallPrandtlNumber.setText(TurbulenceModelsDB.getWallPrandtlNumber())

            self._ui.threshold.setText(db.getValue(self._xpath + '/k-epsilon/realizable/threshold'))
            self._ui.blendingWidth.setText(db.getValue(self._xpath + '/k-epsilon/realizable/blendingWidth'))

            self._ui.cDES.setText(db.getValue(self._xpath + '/des/modelConstants/DES'))
            self._ui.cDESKEpsilon.setText(db.getValue(self._xpath + '/des/modelConstants/DESKEpsilon'))
            self._ui.cDESKOmega.setText(db.getValue(self._xpath + '/des/modelConstants/DESKOmega'))

            self._ui.ck.setText(db.getValue(self._xpath + '/les/modelConstants/k'))
            self._ui.ce.setText(db.getValue(self._xpath + '/les/modelConstants/e'))
            self._ui.cw.setText(db.getValue(self._xpath + '/les/modelConstants/w'))

            self._modelChanged(model)

        if ModelsDB.isSpeciesModelOn():
            self._ui.turbulentSchmidtNumber.setText(TurbulenceModelsDB.getTurbulentSchmidtNumber())

        self._delayedDESChanged()

        # Connect modelChanged back and store initial state
        self._currentModel = model
        self._modelRadios.selectionChanged.connect(self._modelChanged)

        if getattr(self, '_is_v13', False):
            # Registry selector owns all v13 model variants.  Never expose the
            # legacy k-epsilon/k-omega/LES/DES stack beside it.
            self._submodelStack.setCurrentWidget(self._emptySubmodelWidget)
            self._syncSubmodelStackSize()
            self._onModelSelectionChanged()

    def _modelChanged(self, model):
        # Prompt confirmation when switching to Inviscid or Laminar
        if hasattr(self, '_currentModel') and self._currentModel != model:
            if model in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR):
                from PySide6.QtWidgets import QMessageBox
                reply = QMessageBox.question(
                    self,
                    self.tr("Confirm Destructive Change"),
                    self.tr("Switching to Inviscid or Laminar model will discard all "
                            "turbulence settings and variables.\n\n"
                            "Are you sure you want to continue?"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No
                )
                if reply != QMessageBox.Yes:
                    self._modelRadios.selectionChanged.disconnect(self._modelChanged)
                    self._modelRadios.setCheckedData(self._currentModel)
                    self._modelRadios.selectionChanged.connect(self._modelChanged)
                    return

        self._currentModel = model

        # Switch stacked widget views
        if model == TurbulenceModel.K_EPSILON:
            self._submodelStack.setCurrentWidget(self._ui.kEpsilonModel)
            if getattr(self, '_is_v13', False):
                self._rebuildKEpsilonSubModels()
        elif model == TurbulenceModel.K_OMEGA:
            self._submodelStack.setCurrentWidget(self._kOmegaInfoPage)
            self._ui.SST.setChecked(True)  # single variant in OF13
        elif model == TurbulenceModel.LES:
            self._submodelStack.setCurrentWidget(self._ui.LESModel)
        elif model == TurbulenceModel.DES:
            self._submodelStack.setCurrentWidget(self._ui.DESModel)
        else:
            self._submodelStack.setCurrentWidget(self._emptySubmodelWidget)

        self._ui.RASModelConstants.setVisible(model in TurbulenceRasModels)
        self._ui.DESModelConstants.setVisible(model == TurbulenceModel.DES)

        self._updateReynoldsParametersVisibility()
        self._updateLESConstantsVisibility()

        # Shrink/grow the dialog to fit the newly selected model's content.
        # By default QStackedWidget's sizeHint is the max of ALL pages, which
        # leaves large empty areas for compact models (e.g. Transition SST).
        self._syncSubmodelStackSize()
        self.fitToContentsOnce()

    def _syncSubmodelStackSize(self):
        """Make the submodel stack's size hint follow only the current page."""
        from PySide6.QtWidgets import QSizePolicy
        current = self._submodelStack.currentWidget()
        for i in range(self._submodelStack.count()):
            page = self._submodelStack.widget(i)
            if page is current:
                page.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            else:
                page.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self._submodelStack.adjustSize()

    def _kEpsilonModelChanged(self, model):
        self._ui.nearWallTreatment.setVisible(model == KEpsilonModel.REALIZABLE)
        self._updateReynoldsParametersVisibility()

    def _nearWallTreatmentChanged(self):
        self._updateReynoldsParametersVisibility()

    def _RANSModelChanged(self, model):
        self._ui.sparlartAllmarasOptions.setVisible(model == RANSModel.SPALART_ALLMARAS)
        self._ui.DESConstantsLayout.setRowVisible(self._ui.cDES, model == RANSModel.SPALART_ALLMARAS)
        self._ui.DESConstantsLayout.setRowVisible(self._ui.cDESKOmega, model == RANSModel.K_OMEGA_SST)
        self._ui.DESConstantsLayout.setRowVisible(self._ui.cDESKEpsilon, model == RANSModel.K_OMEGA_SST)

    def _delayedDESChanged(self):
        self._ui.shieldingFunctions.setVisible(self._ui.delayedDES.isChecked())
        self._updateDESLengthScaleModelVisibility()

    def _updateReynoldsParametersVisibility(self):
        isActive = self._isEnhancedWallTreatmentActive()
        self._ui.reynoldsGroup.setVisible(isActive)

    def _isEnhancedWallTreatmentActive(self) -> bool:
        if getattr(self, '_is_v13', False):
            return False
        return (self._ui.kEpsilon.isChecked()
                and self._ui.realizable.isChecked()
                and self._ui.enhancedWallTreatment.isChecked())

    def _updateDESLengthScaleModelVisibility(self):
        self._ui.DESLengthScaleModel.setVisible(
            not self._ui.delayedDES.isChecked() or not self._ui.IDDES.isChecked())

    def _updateLESConstantsVisibility(self):
        if self._modelRadios.checkedData() != TurbulenceModel.LES:
            self._ui.LESModelConstants.hide()
            return

        model = self._subgridScaleModelRadios.checkedData()
        self._ui.LESModelConstants.setVisible(model != SubgridScaleModel.DYNAMIC_KEQN)
        self._ui.LESConstantsLayout.setRowVisible(self._ui.cw, model == SubgridScaleModel.WALE)

    # ------------------------------------------------------------------
    # v13 registry-driven model selector (Option B).
    # Replaces the 8 hardcoded family radios with a family-grouped selector
    # generated from openfoam_v13_turbulence_options.yaml. The selected radio's
    # payload IS the registry key, so _getActiveModelKey() is gone — selection
    # maps directly to setModelKey(). Only model-orthogonal options (LES/DES
    # length-scale, Spalart-Allmaras low-Re damping) remain as structured
    # controls; everything else (coeffs, required fields) is already registry
    # driven.
    # ------------------------------------------------------------------
    _V13_FAMILY_ORDER = [
        ('spalart-allmaras', 'Spalart-Allmaras'),
        ('k-epsilon', 'k-epsilon'),
        ('multiphase-rans', 'Multiphase RANS'),
        ('k-omega', 'k-omega'),
        ('transition', 'Transition'),
        ('reynolds-stress', 'Reynolds-Stress (RSM)'),
        ('v2f', 'v2-f'),
        ('subgrid-scale', 'LES'),
        ('DES', 'DES'),
    ]

    def _buildV13ModelSelector(self):
        from PySide6.QtWidgets import (QGroupBox, QVBoxLayout, QRadioButton,
                                       QWidget, QFormLayout, QComboBox, QCheckBox,
                                       QLabel, QScrollArea, QSizePolicy)
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry

        # Hide the static 8-radio taxonomy; the selector is generated instead.
        self._ui.groupBox.hide()

        self._v13ModelRadios = EnumButtonGroup()
        container = QWidget(self._ui.widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)

        family = self._getActiveSolverFamily()
        registry = TurbulenceRegistry.instance()
        transient = GeneralDB.isTimeTransient()

        self._v13FamilyCaption = QLabel(
            self.tr('Showing models compatible with: <b>{0}</b>').format(family),
            container)
        self._v13FamilyCaption.setWordWrap(True)
        self._v13FamilyCaption.setObjectName('turbulenceSolverFamilyCaption')
        layout.addWidget(self._v13FamilyCaption)

        # Basic group: Inviscid (FoamFlow concept, not a registry model) + Laminar.
        basic = QGroupBox(self.tr('Basic'), container)
        bl = QVBoxLayout(basic)
        rb_inv = QRadioButton(self.tr('Inviscid'), basic)
        rb_inv.setObjectName('buildV13ModelSelectorRb_inv')
        rb_lam = QRadioButton(self.tr('Laminar'), basic)
        rb_lam.setObjectName('buildV13ModelSelectorRb_lam')
        rb_inv.setToolTip(self.tr('Inviscid flow (zero viscosity).'))
        rb_lam.setToolTip(self.tr('Laminar flow; no turbulence model.'))
        self._v13ModelRadios.addEnumButton(rb_inv, 'inviscid')
        self._v13ModelRadios.addEnumButton(rb_lam, 'laminar')
        bl.addWidget(rb_inv)
        bl.addWidget(rb_lam)
        family_grid = ResponsiveGridWidget(
            container, breakpoint=540, independent_columns=True)
        self._v13FamilyGrid = family_grid
        self._v13FamilyGroups = {'basic': basic}
        family_grid.addSection(basic)

        # Registry models grouped by family, filtered to the active solver family.
        for fam_key, title in self._V13_FAMILY_ORDER:
            models = [m for m in registry.get_models(solver_family=family)
                      if m.family == fam_key
                      and m.gui_status == 'implemented'
                      and m.key != 'laminar']
            if not models:
                continue
            box = QGroupBox(self.tr(title), container)
            self._v13FamilyGroups[fam_key] = box
            box_layout = QVBoxLayout(box)
            for m in models:
                rb = QRadioButton(m.label, box)
                rb.setObjectName(f'v13Model_{m.key}')
                if m.simulation_type == 'LES' and not transient:
                    rb.setEnabled(False)
                    rb.setToolTip(self.tr(
                        'LES/DES require transient time mode. Change Time in '
                        'General settings to enable.'))
                self._v13ModelRadios.addEnumButton(rb, m.key)
                box_layout.addWidget(rb)
            family_grid.addSection(box)

        layout.addWidget(family_grid)

        # Model-orthogonal options (length-scale for LES/DES, low-Re for SA-DES).
        self._v13OptionsGroup = QGroupBox(self.tr('Model Options'), container)
        opts = QFormLayout(self._v13OptionsGroup)
        configure_form_layout(opts, wrap=True)
        self._v13LengthScaleCombo = QComboBox()
        self._v13LengthScaleCombo.setObjectName('lesDelta')
        # v13 LESdelta TypeNames, all five that the writer can author. Each
        # needs its <type>Coeffs block emitted by _constructDeltaCoeffs, and
        # each value must also be in the lengthScaleModel XSD enumeration --
        # there are TWO copies of it (LES and DES), and a value missing from
        # either is silently rolled back on commit.
        for val, lbl in (('cubeRootVol', 'Cube Root Volume'),
                         ('vanDriest', 'van Driest'),
                         ('smooth', 'Smooth'),
                         ('maxDeltaxyz', 'Max Delta xyz'),
                         ('IDDESDelta', 'IDDES Delta'),
                         ('Prandtl', 'Prandtl')):
            self._v13LengthScaleCombo.addItem(self.tr(lbl), val)
        self._v13LengthScaleLabel = self.tr('Length-Scale Model:')
        opts.addRow(self._v13LengthScaleLabel, self._v13LengthScaleCombo)
        self._v13LowReCheck = QCheckBox(self.tr('Low-Re Damping'))
        self._v13LowReCheck.setObjectName('v13LowReCheck')
        opts.addRow(self._v13LowReCheck)
        layout.addWidget(self._v13OptionsGroup)

        # Plan T0/T1: read-only "Generated momentumTransport" preview. Every row
        # is derived (never editable) so the dialog can show exactly what the
        # OpenFOAM v13 momentumTransport dictionary will contain before the case
        # is written. simulationType in particular stays derived because an
        # editable value could create invalid RAS-type/LES-key states.
        from PySide6.QtWidgets import QLabel as _QLabel, QGroupBox as _QGroupBox, QFormLayout as _QFormLayout
        self._v13PreviewGroup = _QGroupBox(self.tr('Generated momentumTransport (OpenFOAM v13)'), container)
        self._v13PreviewGroup.setToolTip(self.tr(
            'Read-only preview of the momentumTransport dictionary that will be '
            'generated for the selected model. These values are derived and '
            'cannot be edited here.'))
        _previewForm = _QFormLayout(self._v13PreviewGroup)
        configure_form_layout(_previewForm, wrap=True)
        _muted = f'color: {status_colors.muted()}; font-style: italic;'

        self._v13SimTypeLabel = _QLabel(self._v13PreviewGroup)
        self._v13SimTypeLabel.setStyleSheet(_muted)
        self._v13SimTypeLabel.setToolTip(self.tr(
            'Read-only — the OpenFOAM simulationType (laminar/RAS/LES) is '
            'derived from the selected model and cannot be edited directly.'))
        self._v13PreviewModelKey = _QLabel(self._v13PreviewGroup)
        self._v13PreviewModelKey.setStyleSheet(_muted)
        self._v13PreviewTurbulence = _QLabel(self._v13PreviewGroup)
        self._v13PreviewTurbulence.setStyleSheet(_muted)
        self._v13PreviewPrintCoeffs = _QLabel(self._v13PreviewGroup)
        self._v13PreviewPrintCoeffs.setStyleSheet(_muted)
        self._v13PreviewCoeffBlock = _QLabel(self._v13PreviewGroup)
        self._v13PreviewCoeffBlock.setStyleSheet(_muted)
        self._v13PreviewDelta = _QLabel(self._v13PreviewGroup)
        self._v13PreviewDelta.setStyleSheet(_muted)

        _previewForm.addRow(self._v13SimTypeLabel)
        _previewForm.addRow(self.tr('model:'), self._v13PreviewModelKey)
        _previewForm.addRow(self.tr('turbulence:'), self._v13PreviewTurbulence)
        _previewForm.addRow(self.tr('printCoeffs:'), self._v13PreviewPrintCoeffs)
        self._v13PreviewCoeffBlockRow = self.tr('coeffs block:')
        _previewForm.addRow(self._v13PreviewCoeffBlockRow, self._v13PreviewCoeffBlock)
        self._v13PreviewDeltaRow = self.tr('delta:')
        _previewForm.addRow(self._v13PreviewDeltaRow, self._v13PreviewDelta)
        self._v13PreviewForm = _previewForm
        layout.addWidget(self._v13PreviewGroup)

        self._v13SelectorScroll = QScrollArea(self._ui.widget)
        self._v13SelectorScroll.setObjectName('v13TurbulenceModelScroll')
        self._v13SelectorScroll.setWidgetResizable(True)
        self._v13SelectorScroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._v13SelectorScroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Ignore the catalogue's natural two-column width.  The scroll-area
        # viewport owns its width and ResponsiveGridWidget reflows inside it.
        container_policy = container.sizePolicy()
        container_policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        container_policy.setVerticalPolicy(QSizePolicy.Policy.Preferred)
        container.setSizePolicy(container_policy)
        grid_policy = family_grid.sizePolicy()
        grid_policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        family_grid.setSizePolicy(grid_policy)
        self._v13SelectorScroll.setWidget(container)
        self._v13SelectorScroll.setMinimumWidth(0)
        self._ui.verticalLayout_8.insertWidget(0, self._v13SelectorScroll, 1)
        self._v13ModelRadios.selectionChanged.connect(self._onV13ModelSelected)

    def _currentV13Key(self) -> str:
        """Registry key for the current selection ('inviscid' -> 'laminar')."""
        try:
            key = self._v13ModelRadios.checkedData()
        except (KeyError, IndexError):
            return 'laminar'
        return 'laminar' if key == 'inviscid' else key

    def _onV13ModelSelected(self, key):
        self._updateV13OrthogonalOptions(key)
        self._onModelSelectionChanged()

    def _updateV13OrthogonalOptions(self, key):
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        entry = TurbulenceRegistry.instance().get_model(
            'laminar' if key == 'inviscid' else key)
        fam = entry.family if entry else ''
        show_ls = fam in ('subgrid-scale', 'DES')
        show_lowre = key in ('SpalartAllmarasDES', 'SpalartAllmarasDDES',
                             'SpalartAllmarasIDDES')
        self._v13LengthScaleCombo.setVisible(show_ls)
        self._v13LowReCheck.setVisible(show_lowre)
        self._v13OptionsGroup.setVisible(show_ls or show_lowre)

    def _loadV13Selector(self):
        db = coredb.CoreDB()
        model_val = db.getValue(self._xpath + '/model')
        target = 'inviscid' if model_val == 'inviscid' else TurbulenceModelsDB.getModelKey()
        if target not in self._v13ModelRadios._buttons:
            target = 'laminar'
        # Block emission storms during programmatic load.
        try:
            self._v13ModelRadios.selectionChanged.disconnect(self._onV13ModelSelected)
        except (RuntimeError, TypeError):
            pass
        self._v13ModelRadios.setCheckedData(target)
        self._v13ModelRadios.selectionChanged.connect(self._onV13ModelSelected)

        ls = TurbulenceModelsDB.getDeltaModel(db)
        idx = self._v13LengthScaleCombo.findData(ls)
        if idx >= 0:
            self._v13LengthScaleCombo.setCurrentIndex(idx)
        try:
            self._v13LowReCheck.setChecked(
                db.getValue(self._xpath + '/des/spalartAllmarasOptions/lowReDamping') == 'true')
        except LookupError:
            pass
        self._onV13ModelSelected(target)

    def _saveV13Selector(self, db):
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        selected = self._v13ModelRadios.checkedData()
        if selected == 'inviscid':
            db.setValue(self._xpath + '/model', 'inviscid')
            db.setValue(self._xpath + '/modelKey', 'laminar')
            key = 'laminar'
        else:
            key = selected
            TurbulenceModelsDB.setModelKey(db, key)

        entry = TurbulenceRegistry.instance().get_model(key)
        fam = entry.family if entry else ''
        if fam in ('subgrid-scale', 'DES'):
            TurbulenceModelsDB.setDeltaModel(db, self._v13LengthScaleCombo.currentData())
        if key in ('SpalartAllmarasDES', 'SpalartAllmarasDDES', 'SpalartAllmarasIDDES'):
            db.setValue(self._xpath + '/des/spalartAllmarasOptions/lowReDamping',
                        'true' if self._v13LowReCheck.isChecked() else 'false')

        if ModelsDB.isSpeciesModelOn():
            TurbulenceModelsDB.setTurbulentSchmidtNumber(
                db, self._ui.turbulentSchmidtNumber.text(), self.tr('Turbulent Schmidt Number'))

        if hasattr(self, '_v13_edits'):
            for name, edit in self._v13_edits.items():
                TurbulenceModelsDB.setCoeffValue(db, key, name, edit.text())

    def _updateV13Coeffs(self):
        if not hasattr(self, '_v13CoeffsLayout'):
            return
        while self._v13CoeffsLayout.count() > 0:
            item = self._v13CoeffsLayout.takeAt(0)
            if item.widget():
                # setParent(None) BEFORE deleteLater: deleteLater is deferred to
                # the next event-loop pass, so until then the widget is still a
                # child of this dialog and still carries its objectName. Anything
                # resolving by name -- including the harness's untyped
                # findChild -- reaches the stale one first and edits a widget
                # that is on its way out. Detaching now makes the removal true
                # at the moment it is asked for.
                stale = item.widget()
                stale.setParent(None)
                stale.deleteLater()
                
        self._v13_edits = {}
        model_key = self._currentV13Key()

        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        entry = TurbulenceRegistry.instance().get_model(model_key)
        if not entry or not entry.coefficients:
            self._v13CoeffsGroup.hide()
            return
            
        self._v13CoeffsGroup.show()
        db = coredb.CoreDB()
        from PySide6.QtWidgets import QLabel, QLineEdit
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        for name, info in entry.coefficients.items():
            lbl = QLabel(name, self._v13CoeffsGroup)
            edit = QLineEdit(self._v13CoeffsGroup)
            edit.setObjectName(f'v13Coeff_{model_key}_{name}')
            
            val = TurbulenceModelsDB.getCoeffValue(model_key, name)
            if val is None:
                val = str(info.get('default', ''))
            edit.setText(val)
            
            # P1-C/P2-C: Apply numeric validator with visual feedback
            apply_numeric_validator_with_feedback(edit, 'model_coefficient', tooltip_prefix=name)
            
            self._v13CoeffsLayout.addRow(lbl, edit)
            self._v13_edits[name] = edit

    def _updateRequiredFields(self):
        if not hasattr(self, '_requiredFieldsLayout'):
            return
        while self._requiredFieldsLayout.count() > 0:
            item = self._requiredFieldsLayout.takeAt(0)
            if item.widget():
                # setParent(None) BEFORE deleteLater: deleteLater is deferred to
                # the next event-loop pass, so until then the widget is still a
                # child of this dialog and still carries its objectName. Anything
                # resolving by name -- including the harness's untyped
                # findChild -- reaches the stale one first and edits a widget
                # that is on its way out. Detaching now makes the removal true
                # at the moment it is asked for.
                stale = item.widget()
                stale.setParent(None)
                stale.deleteLater()
                
        model_key = self._currentV13Key()
        energy_on = ModelsDB.isEnergyModelOn()
        species_on = ModelsDB.isSpeciesModelOn()
        
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        fields = TurbulenceRegistry.instance().get_required_fields(model_key, energy_on, species_on)
        
        if not fields:
            self._requiredFieldsGroup.hide()
            return
            
        self._requiredFieldsGroup.show()
        from PySide6.QtWidgets import QLabel
        for f in fields:
            wall_default = {
                'k': 'kqRWallFunction',
                'epsilon': 'epsilonWallFunction',
                'omega': 'omegaWallFunction',
                'nut': 'nutkWallFunction',
                'nuTilda': 'fixedValue (0)',
                'alphat': 'alphatWallFunction',
                'R': 'kqRWallFunction',
                'v2': 'v2WallFunction',
                'f': 'fWallFunction',
            }.get(f, 'calculated')
            
            lbl = QLabel(f"{f}: {wall_default}", self._requiredFieldsGroup)
            # P1-A: Read-only labels visually distinct from editable fields
            lbl.setStyleSheet(f'color: {status_colors.muted()}; font-style: italic;')
            lbl.setToolTip(self.tr('Read-only \u2014 this is a generated field, not user input'))
            self._requiredFieldsLayout.addWidget(lbl)

    def _onModelSelectionChanged(self, *args):
        self._updateV13Coeffs()
        self._updateRequiredFields()
        self._updateV13SimTypeLabel()

    def _updateV13SimTypeLabel(self):
        """Plan T0/T1: refresh the read-only generated momentumTransport preview.

        Mirrors how the momentumTransport writer resolves the dictionary from
        the *current selection*: simulationType from the model key's registry
        entry (DES carries 'LES'), the coeffs block name from coeff_path, and
        the delta model from the length-scale combo for LES/DES. Inviscid maps
        to laminar, matching _currentV13Key().
        """
        if not hasattr(self, '_v13SimTypeLabel'):
            return
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        key = self._currentV13Key()
        entry = TurbulenceRegistry.instance().get_model(key)
        sim = entry.simulation_type if entry and entry.simulation_type else 'laminar'

        self._v13SimTypeLabel.setText(
            self.tr('OpenFOAM simulationType: <b>{0}</b>').format(sim))
        self._v13PreviewModelKey.setText(key)

        is_laminar = sim == 'laminar'
        self._v13PreviewTurbulence.setText('—' if is_laminar else 'on')
        print_on = hasattr(self, '_printCoeffsCb') and self._printCoeffsCb.isChecked()
        self._v13PreviewPrintCoeffs.setText('on' if print_on else 'off')

        coeff_block = entry.coeff_path if (entry and getattr(entry, 'coeff_path', '')) else ''
        self._v13PreviewCoeffBlock.setText(coeff_block or '—')
        self._setV13PreviewRowVisible(self._v13PreviewCoeffBlock, bool(coeff_block))

        is_les = sim in ('LES', 'DES') or (entry and entry.family in ('subgrid-scale', 'DES'))
        delta = ''
        if is_les and hasattr(self, '_v13LengthScaleCombo'):
            delta = self._v13LengthScaleCombo.currentData() or ''
        self._v13PreviewDelta.setText(delta or '—')
        self._setV13PreviewRowVisible(self._v13PreviewDelta, bool(is_les))

    def _setV13PreviewRowVisible(self, field_widget, visible: bool):
        field_widget.setVisible(visible)
        label = self._v13PreviewForm.labelForField(field_widget)
        if label is not None:
            label.setVisible(visible)

    def _getActiveSolverFamily(self) -> str:
        from foamflow.openfoam.feature_availability import FeatureAvailability
        return FeatureAvailability.from_db().solver_family()

    def _setupOUForceEditor(self):
        from .fvmodel_editor import FvModelEditor, editor_specs
        self._ouForceEditor = FvModelEditor(
            self.tr('Stochastic Forcing (OU) — advanced'),
            'ou_force', 'ouForce', editor_specs()['ou_force'], self)
        self._ouForceEditor.bind(
            self, enable_attr='_ouEnable', fields={
                'sigma': '_ouSigma', 'alpha': '_ouAlpha',
                'kUpper': '_ouKUpper', 'kLower': '_ouKLower'})
        self._ui.verticalLayout_16.insertWidget(3, self._ouForceEditor)

    def _filterMainModels(self):
        family = self._getActiveSolverFamily()
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        registry = TurbulenceRegistry.instance()
        
        self._ui.inviscid.setEnabled(True)
        self._ui.laminar.setEnabled(True)
        
        sa = registry.get_model('SpalartAllmaras')
        self._ui.spalartAllmaras.setEnabled(sa is not None and family in sa.solver_families)
        
        has_keps = len([m for m in registry.get_models(solver_family=family) if m.family in ('k-epsilon', 'multiphase-rans')]) > 0
        self._ui.kEpsilon.setEnabled(has_keps)
        
        has_komega = len([m for m in registry.get_models(solver_family=family) if m.family == 'k-omega']) > 0
        self._ui.kOmega.setEnabled(has_komega)
        
        has_trans = len([m for m in registry.get_models(solver_family=family) if m.family == 'transition']) > 0
        self._ui.transitionSST.setEnabled(has_trans)
        
        has_des = len([m for m in registry.get_models(solver_family=family) if m.family == 'DES']) > 0
        self._ui.DES.setEnabled(has_des and GeneralDB.isTimeTransient())
        
        has_les_sgs = len([m for m in registry.get_models(solver_family=family) if m.family == 'subgrid-scale']) > 0
        self._ui.LES.setEnabled(has_les_sgs and GeneralDB.isTimeTransient())

    def _rebuildKEpsilonSubModels(self):
        while self._ui.verticalLayout_2.count() > 0:
            item = self._ui.verticalLayout_2.takeAt(0)
            if item.widget():
                # setParent(None) BEFORE deleteLater: deleteLater is deferred to
                # the next event-loop pass, so until then the widget is still a
                # child of this dialog and still carries its objectName. Anything
                # resolving by name -- including the harness's untyped
                # findChild -- reaches the stale one first and edits a widget
                # that is on its way out. Detaching now makes the removal true
                # at the moment it is asked for.
                stale = item.widget()
                stale.setParent(None)
                stale.deleteLater()
                
        self._kEpsilonModelRadios = EnumButtonGroup()
        
        family = self._getActiveSolverFamily()
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        models = TurbulenceRegistry.instance().get_models(solver_family=family)
        k_eps_models = [m for m in models if m.family in ('k-epsilon', 'multiphase-rans')]
        
        from PySide6.QtWidgets import QRadioButton
        db = coredb.CoreDB()
        current_model_key = db.getValue(self._xpath + '/modelKey')
        legacy_submodel = db.getValue(self._xpath + '/k-epsilon/model')
        
        first_btn = None
        checked_btn = None
        for m in k_eps_models:
            btn = QRadioButton(self._ui.groupBox_2)
            btn.setObjectName(f'kEpsilonModel_{m.key}')
            btn.setText(m.label)
            self._ui.verticalLayout_2.addWidget(btn)
            self._kEpsilonModelRadios.addEnumButton(btn, m.key)
            if m.key == current_model_key:
                checked_btn = btn
            if first_btn is None:
                first_btn = btn
                
        if checked_btn is None:
            legacy_map = {
                'standard': 'kEpsilon',
                'rng': 'RNGkEpsilon',
                'realizable': 'realizableKE',
            }
            legacy_key = legacy_map.get(legacy_submodel, 'kEpsilon')
            for button, payload in zip(self._kEpsilonModelRadios.buttons(), self._kEpsilonModelRadios._buttons):
                if payload == legacy_key:
                    checked_btn = button
                    break

        if checked_btn is None:
            checked_btn = first_btn

        if checked_btn:
            checked_btn.setChecked(True)
            
        self._kEpsilonModelRadios.selectionChanged.connect(self._kEpsilonSubModelChanged)

    def _kEpsilonSubModelChanged(self, model_key):
        self._onModelSelectionChanged()

    def _resetToDefaults(self):
        """P3-B: Reset turbulence dialog to default values."""
        from PySide6.QtWidgets import QMessageBox
        reply = QMessageBox.question(
            self,
            self.tr("Reset to Defaults?"),
            self.tr("This will reset all turbulence model settings to their "
                     "default values.\n\n"
                     "This does not affect saved project data until you press OK.\n\n"
                     "Continue?"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No)
        if reply != QMessageBox.Yes:
            return

        # Reset the actual selection owner used by the active backend.
        if getattr(self, '_is_v13', False):
            self._v13ModelRadios.setCheckedData('laminar')
        else:
            self._modelRadios.setCheckedData(TurbulenceModel.LAMINAR)

        # k-epsilon defaults
        self._kEpsilonModelRadios.setCheckedData(KEpsilonModel.STANDARD)
        self._nearWallTreatmentRadios.setCheckedData(NearWallTreatment.STANDARD_WALL_FUNCTIONS)

        # DES defaults
        self._RANSModelRadios.setCheckedData(RANSModel.SPALART_ALLMARAS)
        self._ui.delayedDES.setChecked(False)
        self._shieldingFunctionsRadios.setCheckedData(ShieldingFunctions.DDES)
        self._DESLengthScaleModelRadios.setCheckedData(LengthScaleModel.CUBE_ROOT_VOLUME)

        # LES defaults
        self._subgridScaleModelRadios.setCheckedData(SubgridScaleModel.SMAGORINSKY)
        self._LESLengthScaleModelRadios.setCheckedData(LengthScaleModel.CUBE_ROOT_VOLUME)

        # RAS constants defaults (non-v13)
        if not getattr(self, '_is_v13', False):
            self._ui.energyPrandtlNumber.setText('0.85')
            self._ui.wallPrandtlNumber.setText('0.85')
            self._ui.threshold.setText('200')
            self._ui.blendingWidth.setText('50')
            self._ui.cDES.setText('0.65')
            self._ui.cDESKEpsilon.setText('0.61')
            self._ui.cDESKOmega.setText('0.78')
            self._ui.ck.setText('0.094')
            self._ui.ce.setText('1.048')
            self._ui.cw.setText('0.325')

        # Update model visibility
        self._modelChanged(TurbulenceModel.LAMINAR)
        self._delayedDESChanged()

        # Update v13 fields if active
        if getattr(self, '_is_v13', False):
            self._onModelSelectionChanged()

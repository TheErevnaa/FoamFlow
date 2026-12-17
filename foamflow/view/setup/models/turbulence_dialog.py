#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt, QSize
from widgets.async_message_box import AsyncMessageBox
from widgets.enum_button_group import EnumButtonGroup

from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel  # D-TURB2: RANSModel, ShieldingFunctions unused
from foamflow.coredb.turbulence_model_db import TurbulenceRasModels, KEpsilonModel  # D-TURB2: 2 unused dropped
from foamflow.coredb.turbulence_model_db import SubgridScaleModel, TurbulenceModelsDB  # D-TURB2: LengthScaleModel
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .turbulence_dialog_ui import Ui_TurbulenceDialog
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.setup.models.wrap_radio_button import WrapRadioButton
from foamflow.view.setup.models import turbulence_switch as _turbulence_switch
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
        # D-TURB2 (uncalled after G2-G4): this group was bound but never read; removed, line kept so later lines do not move.
        self._nearWallTreatmentRadios = EnumButtonGroup()

        self._RANSModelRadios = EnumButtonGroup()
        self._shieldingFunctionsRadios = EnumButtonGroup()
        # D-TURB2 (uncalled after G2-G4): this group was bound but never read; removed, line kept so later lines do not move.

        self._subgridScaleModelRadios = EnumButtonGroup()
        # D-TURB2 (uncalled after G2-G4): this group was bound but never read; removed, line kept so later lines do not move.

        self._xpath = TurbulenceModelsDB.TURBULENCE_MODELS_XPATH

        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #
        #
        #
        #
        #
        #

        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #
        #
        #
        #
        #
        #
        #

        # P1-C: Live validators and tooltips application
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        apply_numeric_validator_with_feedback(self._ui.wallPrandtlNumber, 'generic_positive', self.tr('Wall Prandtl Number'), xpath='/thermal/wallPrandtlNumber')
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
        #
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
        #
        #
        # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
        #
        # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #
        apply_numeric_validator_with_feedback(self._ui.turbulentSchmidtNumber, 'generic_positive', self.tr('Turbulent Schmidt Number'), xpath='/speciesAndScalars/turbulentSchmidtNumber')

        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #

        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        """D-TURB2 (FF-0488): dead stub. The register cites the two lines below (FF-0489, L219665), so they stay
        self._nearWallTreatmentRadios.addEnumButton(self._ui.standardWallFunction,  NearWallTreatment.STANDARD_WALL_FUNCTIONS)
        self._nearWallTreatmentRadios.addEnumButton(self._ui.enhancedWallTreatment, NearWallTreatment.ENHANCED_WALL_TREATMENT)
        """  # as text inside this string and never run; remove them when that citation moves.
        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #

        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #

        # D-TURB2 G3 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #

        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #
        #

        # D-TURB2 G3 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #

        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #
        #
        #
        #
        #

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

            # FA-A09-1: eddyDiffusivity reads Prt with no default
            # (eddyDiffusivity.C:65); the legacy edit above is hidden on v13.
            from PySide6.QtWidgets import QLineEdit
            self._v13PrtGroup = QGroupBox(self.tr("Turbulent Heat Transfer"), self._ui.widget_4)
            _prtForm = QFormLayout(self._v13PrtGroup)
            self._v13PrtEdit = QLineEdit(self._v13PrtGroup)
            self._v13PrtEdit.setObjectName('v13EnergyPrandtlNumber')
            _prtForm.addRow(self.tr("Energy Prandtl Number (Prt):"), self._v13PrtEdit)
            apply_numeric_validator_with_feedback(self._v13PrtEdit, 'generic_positive', self.tr('Energy Prandtl Number'), xpath='/thermal/energyPrandtlNumber')
            self._ui.verticalLayout_16.insertWidget(1, self._v13PrtGroup)
            self._v13PrtGroup.setVisible(ModelsDB.isEnergyModelOn())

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
        _expertForm.addRow(self._printCoeffsCb); self._turbulenceCb = _turbulence_switch.add_turbulence_switch(self, _expertForm)  # GG-157
        self._rawMomentumTransportEdit = _QLE()
        self._rawMomentumTransportEdit.setToolTip(self.tr(
            'Raw momentumTransport dictionary override (expert). Empty = use structured settings.'))
        _expertForm.addRow(self.tr('Raw momentumTransport dict:'), self._rawMomentumTransportEdit)
        self._rawModelCoeffsEdit = _QLE()
        self._rawModelCoeffsEdit.setToolTip(self.tr(
            'Raw <model>Coeffs dictionary override (expert). Empty = use Model Constants above.'))
        _expertForm.addRow(self.tr('Raw model coefficients dict:'), self._rawModelCoeffsEdit)
        # MOD-009 / MA-019: optional lower bound and vanDriest extras (empty = not written)
        self._optionalEdits = {}
        for _name, _label, _tip in (
                ('kMin', self.tr('Minimum k (kMin) [m²/s²]:'),
                 self.tr('RAS/LES kMin lower bound; empty = v13 default (small).')),
                ('yPlusCutOff', self.tr('vanDriest yPlusCutOff:'),
                 self.tr('vanDriest delta only; empty = v13 default 500.')),
                ('minWallFaceFraction', self.tr('vanDriest minWallFaceFraction:'),
                 self.tr('vanDriest delta only; empty = v13 default 0.1.'))):
            _e = _QLE()
            _e.setObjectName(f'optional_{_name}')
            _e.setToolTip(_tip)
            _expertForm.addRow(_label, _e)
            self._optionalEdits[_name] = _e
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
        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        #
        #
        #
        #
        #
        #
        #
        # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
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
        from foamflow.view.widgets.layout_items import isEmptySlot  # no itemAt() wrappers
        for index in range(root.count() - 1, -1, -1):
            if isEmptySlot(root, index):     # a spacer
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
        # FF-0489 (owner decision 2026-11-20): delayedDES checkbox removed; kept as a comment so later lines do not move.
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
            # FF-0489 (owner decision 2026-11-20): delayedDES checkbox removed; kept as a comment so later lines do not move.

    @qasync.asyncSlot()
    async def _accept(self):
        # S1-4: OK is models.turbulence.save, one transaction, on the plain dict
        # the controls hold (_turbulenceParams). The command writes in this
        # dialog's order: printCoeffs (always false, FA-RG-3), the GG-157
        # switch, the expert overrides, the MOD-009 optional leaves, the model
        # (Inviscid stores model inviscid + modelKey laminar), the delta model
        # for LES/DES, Sct with species, the constants (FA-RL9-5 filter check,
        # MA-015 optional constants only once changed), Prt with energy
        # (FA-A09-1), then the ouForce group.
        from foamflow.commands import CommandError, session
        try:
            session().call('models.turbulence.save', self._turbulenceParams())
        except CommandError as e:
            if isinstance(e.cause, ConfigurationException):
                await AsyncMessageBox().information(self, self.tr('Model Change Failed'), str(e.cause))
            elif isinstance(e.cause, (ValueException, DocumentInvalid)):
                await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e.cause))
            else:
                await AsyncMessageBox().information(self, self.tr('Input Error'), e.message)
            return
        super().accept()

    def _turbulenceParams(self) -> dict:
        """The dialog's controls as the plain dict models.turbulence.save takes."""
        from .fvmodel_editor import editor_values
        params = {
            'turbulence': _turbulence_switch.switch_value(self),  # GG-157
            'raw_momentum_transport': self._rawMomentumTransportEdit.text(),
            'raw_model_coeffs': self._rawModelCoeffsEdit.text(),
            'optional': {_n: _e.text() for _n, _e in self._optionalEdits.items()},
            'energy_prandtl_number': self._v13PrtEdit.text(),  # FA-A09-1
            'ou_force': editor_values(self._ouForceEditor),
        }
        params.update(self._v13SelectorParams())
        return params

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
            _eget(self._xpath + '/printCoeffs', 'false').lower() == 'true'); _turbulence_switch.load_turbulence_switch(self, _eget)  # GG-157
        self._rawMomentumTransportEdit.setText(
            _eget(self._xpath + '/expert/rawMomentumTransport'))
        self._rawModelCoeffsEdit.setText(
            _eget(self._xpath + '/expert/rawModelCoeffs'))
        for _n, _e in self._optionalEdits.items():
            _e.setText(TurbulenceModelsDB.getOptionalSetting(_n, db) or '')

        # Temporarily disconnect during load to avoid warning dialogs
        self._modelRadios.selectionChanged.disconnect(self._modelChanged)

        if getattr(self, '_is_v13', False):
            # Option B: the generated selector owns model selection. Load it
            # directly from the canonical modelKey; `model` is kept only for the
            # shared tail below (coarse _currentModel bookkeeping).
            self._loadV13Selector()
            self._v13PrtEdit.setText(TurbulenceModelsDB.getEnergyPrandtlNumber())  # FA-A09-1
            model = TurbulenceModelsDB.getModel()
        else:
            model = TurbulenceModel(db.getValue(self._xpath + '/model'))
            # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            #
            #
            # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
            #

            # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            # FA-RG-2: no stored Low-Re Damping to load (no OpenFOAM 13 keyword);
            # the checkbox stays hidden.
            # FF-0489 (owner decision 2026-11-20): delayedDES checkbox removed; kept as a comment so later lines do not move.
            # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            #
            # D-TURB2 G3 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            #

            # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            #
            # D-TURB2 G3 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            #

            # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            self._ui.wallPrandtlNumber.setText(TurbulenceModelsDB.getWallPrandtlNumber())

            # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
            #

            # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
            #

            # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            #
            #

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
        if hasattr(self, '_ouForceEditor'): from .fvmodel_editor import ou_force_active_for; self._ouForceEditor.refresh_state(active=ou_force_active_for(model))  # GG-240
        # Switch stacked widget views
        if model == TurbulenceModel.K_EPSILON:
            self._submodelStack.setCurrentWidget(self._ui.kEpsilonModel)
            # FF-0022: v13 offers each k-epsilon variant as a _v13ModelRadios
            # radio, so this group keeps its KEpsilonModel payloads.
        elif model == TurbulenceModel.K_OMEGA:
            self._submodelStack.setCurrentWidget(self._kOmegaInfoPage)
            # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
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
        self._ui.sparlartAllmarasOptions.setVisible(False)  # FA-RG-2: v13 SpalartAllmarasDES has no low-Re switch
        # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
        #

    def _delayedDESChanged(self):
        self._ui.shieldingFunctions.setVisible(False)  # FF-0489: the delayedDES checkbox that showed it is removed
        self._updateDESLengthScaleModelVisibility()

    def _updateReynoldsParametersVisibility(self):
        self._ui.reynoldsGroup.setVisible(False)  # D-TURB2 (FF-0488): no two-layer model in OpenFOAM 13
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.

    # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
    #
    #
    #
    #
    #

    def _updateDESLengthScaleModelVisibility(self):
        self._ui.DESLengthScaleModel.setVisible(True)  # D-TURB2 G2 (FF-0489): no IDDES radio, the old test was
        # always True without it (the DES page is never shown on OpenFOAM 13).

    def _updateLESConstantsVisibility(self):
        if self._modelRadios.checkedData() != TurbulenceModel.LES:
            self._ui.LESModelConstants.hide()
            return

        model = self._subgridScaleModelRadios.checkedData()
        self._ui.LESModelConstants.setVisible(model != SubgridScaleModel.DYNAMIC_KEQN)
        # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.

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
                                       QWidget, QFormLayout, QComboBox,  # D-TURB2: QCheckBox unused (G1)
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
            models = [m for m in models if _caseBuildsModel(m.key)]  # FA-RL1-13
            if not models:
                continue
            box = QGroupBox(self.tr(title), container)
            self._v13FamilyGroups[fam_key] = box
            box_layout = QVBoxLayout(box)
            for m in models:
                rb = WrapRadioButton(m.label, box)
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
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
        #
        #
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
        _muted = lambda: f'color: {status_colors.muted()}; font-style: italic;'  # noqa: E731

        self._v13SimTypeLabel = _QLabel(self._v13PreviewGroup)
        themedStyle(self._v13SimTypeLabel, _muted)
        self._v13SimTypeLabel.setToolTip(self.tr(
            'Read-only — the OpenFOAM simulationType (laminar/RAS/LES) is '
            'derived from the selected model and cannot be edited directly.'))
        self._v13PreviewModelKey = _QLabel(self._v13PreviewGroup)
        themedStyle(self._v13PreviewModelKey, _muted)
        self._v13PreviewTurbulence = _QLabel(self._v13PreviewGroup)
        themedStyle(self._v13PreviewTurbulence, _muted)
        self._v13PreviewPrintCoeffs = _QLabel(self._v13PreviewGroup)
        themedStyle(self._v13PreviewPrintCoeffs, _muted)
        self._v13PreviewCoeffBlock = _QLabel(self._v13PreviewGroup)
        themedStyle(self._v13PreviewCoeffBlock, _muted)
        self._v13PreviewDelta = _QLabel(self._v13PreviewGroup)
        themedStyle(self._v13PreviewDelta, _muted)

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
        show_lowre = False  # FA-RG-2: Low-Re Damping removed (no v13 keyword)
        #
        self._v13LengthScaleCombo.setVisible(show_ls)
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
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
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
        #
        #
        #
        #
        self._onV13ModelSelected(target)

    def _v13SelectorParams(self) -> dict:
        """The selector's part of models.turbulence.save: the selection
        ('inviscid' or a registry key), the length-scale combo (written for
        LES/DES only), the constants the selection shows, and Sct (written with
        a species model only; its group is hidden otherwise)."""
        return {
            'model': self._v13ModelRadios.checkedData(),
            'delta': self._v13LengthScaleCombo.currentData(),
            'coefficients': {n: e.text() for n, e in getattr(self, '_v13_edits', {}).items()},
            'turbulent_schmidt_number': ('' if self._ui.schmidtNumber.isHidden()
                                         else self._ui.turbulentSchmidtNumber.text()),
        }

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
            edit = _ChoiceEdit(info['choices'], self._v13CoeffsGroup) if info.get('choices') else QLineEdit(self._v13CoeffsGroup)  # GAP-V02-8/9
            edit.setObjectName(f'v13Coeff_{model_key}_{name}')
            
            val = TurbulenceModelsDB.getCoeffValue(model_key, name)
            if val is None:
                val = str(info.get('default', ''))
            edit.setText(val)
            
            # P1-C/P2-C: Apply numeric validator with visual feedback
            if info.get('type', 'float') == 'float':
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
            themedStyle(lbl, lambda: f'color: {status_colors.muted()}; font-style: italic;')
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
        self._v13PreviewTurbulence.setText(_turbulence_switch.preview_text(self, is_laminar))  # GG-157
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
        from foamflow.openfoam.feature_availability import FeatureAvailability; from .turbulence_module_family import moduleSolverFamily
        return moduleSolverFamily(FeatureAvailability.from_db().solver_family())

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

    # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): _filterMainModels removed. It had no caller (the v13
    # selector replaced it) and enabled only the removed legacy model radios. Lines kept so later lines do not move.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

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
            pass  # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.

        # k-epsilon defaults
        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.

        # DES defaults
        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        # FF-0489 (owner decision 2026-11-20): delayedDES checkbox removed; kept as a comment so later lines do not move.
        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        # D-TURB2 G3 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.

        # LES defaults
        # D-TURB2 G2 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
        # D-TURB2 G3 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.

        # RAS constants defaults (non-v13)
        if not getattr(self, '_is_v13', False):
            # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            self._ui.wallPrandtlNumber.setText('0.85')
            # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
            #
            # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            # D-TURB2 (FF-0488, the owner's yes 2026-11-18): removed; lines kept as comments so later lines do not move.
            #
            # D-TURB2 G4 (FF-0489, the owner's yes 2026-11-18): removed; kept as a comment so later lines do not move.
            #
            #

        # Update model visibility
        self._modelChanged(TurbulenceModel.LAMINAR)
        self._delayedDESChanged()

        # Update v13 fields if active
        if getattr(self, '_is_v13', False):
            # FA-A34-10: the v13 controls go back to their defaults too
            _ls = self._v13LengthScaleCombo.findData('cubeRootVol')
            if _ls >= 0:
                self._v13LengthScaleCombo.setCurrentIndex(_ls)
            self._turbulenceCb.setChecked(True)
            self._printCoeffsCb.setChecked(False)
            self._onModelSelectionChanged()


def lesFilterProblem(values: dict) -> str:
    """FA-RL9-5 (the rule lives in foamflow/commands/models/turbulence.py)."""
    from foamflow.commands.models.turbulence import les_filter_problem
    return les_filter_problem(values)


# FA-RG-2: the legacy Spalart-Allmaras options box (Low-Re Damping) is hidden from the start;
# OpenFOAM 13 SpalartAllmarasDES has no low-Re switch (SpalartAllmarasDES.C:243-254).
_buildV13ModelSelector_before_low_re = TurbulenceModelDialog._buildV13ModelSelector


def _buildV13ModelSelector_without_low_re(self, *args, **kwargs):
    result = _buildV13ModelSelector_before_low_re(self, *args, **kwargs)
    self._ui.sparlartAllmarasOptions.setVisible(False)
    return result


_buildV13ModelSelector_without_low_re.__wrapped__ = _buildV13ModelSelector_before_low_re
TurbulenceModelDialog._buildV13ModelSelector = _buildV13ModelSelector_without_low_re


# FA-RG-3: printCoeffs is read by no OpenFOAM 13 source (RASModel.C:54-56 reads turbulence,
# kMin, nutMaxCoeff), so its checkbox and preview row are hidden and it is not written.
_buildV13ModelSelector_before_print_coeffs = TurbulenceModelDialog._buildV13ModelSelector


def _buildV13ModelSelector_without_print_coeffs(self, *args, **kwargs):
    result = _buildV13ModelSelector_before_print_coeffs(self, *args, **kwargs)
    if hasattr(self, '_printCoeffsCb'):
        self._printCoeffsCb.setVisible(False)
    if hasattr(self, '_v13PreviewPrintCoeffs'):
        self._setV13PreviewRowVisible(self._v13PreviewPrintCoeffs, False)
    return result


_buildV13ModelSelector_without_print_coeffs.__wrapped__ = _buildV13ModelSelector_before_print_coeffs
TurbulenceModelDialog._buildV13ModelSelector = _buildV13ModelSelector_without_print_coeffs
def _caseBuildsModel(key):
    """FA-RL1-13: buoyantKEpsilon looks up g (buoyantKEpsilon.C:89-91), which
    the case builds only for the buoyant p_rgh formulation (or a VoF module)."""
    if key != 'buoyantKEpsilon':
        return True
    try:
        from foamflow.openfoam import solver
        return bool(solver.usePrgh())
    except Exception:  # noqa: BLE001 - no case state: keep the registry offer
        return True


from PySide6.QtWidgets import QComboBox as _QComboBox  # noqa: E402


class _ChoiceEdit(_QComboBox):
    """A choice list that answers like the coefficient line edits (text / setText)."""

    def __init__(self, choices, parent=None):
        super().__init__(parent)
        self.addItems([str(c) for c in choices])

    def text(self):
        return self.currentText()

    def setText(self, value):
        index = self.findText(str(value))
        if index >= 0:
            self.setCurrentIndex(index)


# FF-0440 (D-TURB-1): OpenFOAM 13 reads Prt on the alphat wall functions
# (alphatWallFunctionFvPatchScalarField.C:47, alphatJayatillekeWallFunctionFvPatchScalarField.C:54) and the
# writer writes the stored /thermal/wallPrandtlNumber there (alphat.py), but no shown control set it. The
# legacy wallPrandtlNumber edit (inside the hidden RAS constants group) moves into the shown "Turbulent Heat
# Transfer" group beside the energy Prt; OK hands it to models.turbulence.save (wall_prandtl_number).
_buildV13ModelSelector_before_wall_prt = TurbulenceModelDialog._buildV13ModelSelector


def _buildV13ModelSelector_with_wall_prt(self, *args, **kwargs):
    result = _buildV13ModelSelector_before_wall_prt(self, *args, **kwargs)
    form = self._v13PrtGroup.layout()
    edit = self._ui.wallPrandtlNumber
    edit.setToolTip(self.tr('Prt of the alphatWallFunction / alphatJayatillekeWallFunction wall boundary '
                            'conditions (OpenFOAM default 0.85).'))
    form.addRow(self.tr('Wall Prandtl Number (Prt, wall functions):'), edit)
    edit.show()
    return result


_buildV13ModelSelector_with_wall_prt.__wrapped__ = _buildV13ModelSelector_before_wall_prt
TurbulenceModelDialog._buildV13ModelSelector = _buildV13ModelSelector_with_wall_prt

_load_before_wall_prt = TurbulenceModelDialog._load


def _load_with_wall_prt(self, *args, **kwargs):
    result = _load_before_wall_prt(self, *args, **kwargs)
    if getattr(self, '_is_v13', False):
        self._ui.wallPrandtlNumber.setText(TurbulenceModelsDB.getWallPrandtlNumber())
    return result


_load_with_wall_prt.__wrapped__ = _load_before_wall_prt
TurbulenceModelDialog._load = _load_with_wall_prt

_turbulenceParams_before_wall_prt = TurbulenceModelDialog._turbulenceParams


def _turbulenceParams_with_wall_prt(self):
    params = _turbulenceParams_before_wall_prt(self)
    params['wall_prandtl_number'] = self._ui.wallPrandtlNumber.text()
    return params


_turbulenceParams_with_wall_prt.__wrapped__ = _turbulenceParams_before_wall_prt
TurbulenceModelDialog._turbulenceParams = _turbulenceParams_with_wall_prt


# FF-0441 (D-TURB-2) / FF-0442 (D-TURB-3): on OpenFOAM 13 (the only backend) Reset to Defaults sets the
# v13 controls only. It used to drive the hidden legacy taxonomy as well: the subgrid-scale radios reached
# _updateLESConstantsVisibility, which (with no legacy family radio checked, checkedData() answering LES)
# showed the legacy LES Model Constants group (Ck, Ce) that OK never reads; and _modelChanged(LAMINAR)
# asked a second legacy question whose No changed nothing shown and checked a hidden radio.
_resetToDefaults_before_v13_only = TurbulenceModelDialog._resetToDefaults


def _resetToDefaults_v13_only(self):
    if not getattr(self, '_is_v13', False):
        return _resetToDefaults_before_v13_only(self)
    from PySide6.QtWidgets import QMessageBox
    from foamflow.view.setup.models.fvmodel_editor import ou_force_active_for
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
    self._v13ModelRadios.setCheckedData('laminar')
    _ls = self._v13LengthScaleCombo.findData('cubeRootVol')
    if _ls >= 0:
        self._v13LengthScaleCombo.setCurrentIndex(_ls)
    self._turbulenceCb.setChecked(True)          # FA-A34-10
    self._printCoeffsCb.setChecked(False)
    self._currentModel = TurbulenceModel.LAMINAR
    if hasattr(self, '_ouForceEditor'):          # GG-240, as a laminar selection
        self._ouForceEditor.refresh_state(active=ou_force_active_for(TurbulenceModel.LAMINAR))
    self._onV13ModelSelected('laminar')
    self.fitToContentsOnce()


_resetToDefaults_v13_only.__wrapped__ = _resetToDefaults_before_v13_only
TurbulenceModelDialog._resetToDefaults = _resetToDefaults_v13_only

# FF-0441: the legacy LES constants group is never shown on OpenFOAM 13, whatever drives this slot.
_updateLESConstantsVisibility_before_v13 = TurbulenceModelDialog._updateLESConstantsVisibility


def _updateLESConstantsVisibility_v13(self, *args):
    if getattr(self, '_is_v13', False):
        self._ui.LESModelConstants.hide()
        return None
    return _updateLESConstantsVisibility_before_v13(self, *args)


_updateLESConstantsVisibility_v13.__wrapped__ = _updateLESConstantsVisibility_before_v13
TurbulenceModelDialog._updateLESConstantsVisibility = _updateLESConstantsVisibility_v13


# FF-0443 (D-TURB-5): the LES delta sub-dictionary coefficients that OpenFOAM 13 reads (deltaCoeff, the
# inner delta of vanDriest / smooth / Prandtl, Aplus, Cdelta, calcInterval, kappa, maxDeltaRatio, IDDESDelta
# Cw) are edits in the expert section; only the rows of the chosen length-scale model show, and only for an
# LES / DES model. Empty = not stored, the writer writes its default (the placeholder says which).
# OK hands them to models.turbulence.save (delta_coefficients).
_buildV13ModelSelector_before_delta_coeffs = TurbulenceModelDialog._buildV13ModelSelector


def _buildV13ModelSelector_with_delta_coeffs(self, *args, **kwargs):
    result = _buildV13ModelSelector_before_delta_coeffs(self, *args, **kwargs)
    from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit, QComboBox
    from foamflow.coredb import turbulence_delta_db
    group = QGroupBox(self.tr('LES Length-Scale (delta) Coefficients'))
    group.setObjectName('turbulenceDeltaCoeffs')
    form = QFormLayout(group)
    configure_form_layout(form, wrap=True)
    self._deltaCoeffForm = form
    self._deltaCoeffGroup = group
    self._deltaCoeffEdits = {}
    for delta, spec in turbulence_delta_db.info().items():
        for name, meta in spec.items():
            if meta['type'] == 'choice':
                edit = QComboBox(group)
                edit.addItem(self.tr('default ({0})').format(meta['written']), '')
                for choice in meta['choices']:
                    edit.addItem(choice, choice)
            else:
                edit = QLineEdit(group)
                edit.setPlaceholderText(
                    self.tr('empty = {0}').format(meta['written']) if meta['written'] is not None
                    else self.tr('empty = not written (v13 default {0})').format(meta['default']))
            edit.setObjectName(f'deltaCoeff_{delta}_{name}')
            edit.setToolTip(self.tr('{0}Coeffs: {1}').format(delta, name) if name != 'kappa'
                            else self.tr('LES dictionary kappa, read by the {0} delta').format(delta))
            form.addRow(f'{delta} {name}:', edit)
            self._deltaCoeffEdits[(delta, name)] = edit
    self._expertGroup.setBodyWidget(group)
    self._v13LengthScaleCombo.currentIndexChanged.connect(lambda *_a: _updateDeltaCoeffRows(self))
    self._v13ModelRadios.selectionChanged.connect(lambda *_a: _updateDeltaCoeffRows(self))
    return result


def _deltaCoeffText(edit):
    return edit.currentData() if hasattr(edit, 'currentData') else edit.text()


def _updateDeltaCoeffRows(self):
    if not hasattr(self, '_deltaCoeffEdits'):
        return
    from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
    entry = TurbulenceRegistry.instance().get_model(self._currentV13Key())
    uses = bool(entry and entry.family in ('subgrid-scale', 'DES'))
    current = self._v13LengthScaleCombo.currentData()
    for (delta, _name), edit in self._deltaCoeffEdits.items():
        self._deltaCoeffForm.setRowVisible(edit, uses and delta == current)
    self._deltaCoeffGroup.setVisible(uses)


_buildV13ModelSelector_with_delta_coeffs.__wrapped__ = _buildV13ModelSelector_before_delta_coeffs
TurbulenceModelDialog._buildV13ModelSelector = _buildV13ModelSelector_with_delta_coeffs

_load_before_delta_coeffs = TurbulenceModelDialog._load


def _load_with_delta_coeffs(self, *args, **kwargs):
    result = _load_before_delta_coeffs(self, *args, **kwargs)
    if hasattr(self, '_deltaCoeffEdits'):
        from foamflow.coredb import turbulence_delta_db
        stored = turbulence_delta_db.get()
        for (delta, name), edit in self._deltaCoeffEdits.items():
            text = stored[delta][name]
            if hasattr(edit, 'findData'):
                edit.setCurrentIndex(max(0, edit.findData(text)))
            else:
                edit.setText(text)
        _updateDeltaCoeffRows(self)
    return result


_load_with_delta_coeffs.__wrapped__ = _load_before_delta_coeffs
TurbulenceModelDialog._load = _load_with_delta_coeffs

_turbulenceParams_before_delta_coeffs = TurbulenceModelDialog._turbulenceParams


def _turbulenceParams_with_delta_coeffs(self):
    params = _turbulenceParams_before_delta_coeffs(self)
    if hasattr(self, '_deltaCoeffEdits'):
        out = {}
        for (delta, name), edit in self._deltaCoeffEdits.items():
            out.setdefault(delta, {})[name] = _deltaCoeffText(edit)
        params['delta_coefficients'] = out
    return params


_turbulenceParams_with_delta_coeffs.__wrapped__ = _turbulenceParams_before_delta_coeffs
TurbulenceModelDialog._turbulenceParams = _turbulenceParams_with_delta_coeffs


# FF-0770 (2026-11-30): the wall Prandtl number divides (the rule in commands/models/turbulence.py refuses 0), so its
# box takes the strictly positive kind; the box set up in __init__ above keeps its line.
_init_before_ff0770 = TurbulenceModelDialog.__init__


def _init_ff0770(self, *args, **kwargs):
    _init_before_ff0770(self, *args, **kwargs)
    from foamflow.view.widgets.numeric_validators import apply_numeric_validator
    apply_numeric_validator(self._ui.wallPrandtlNumber, 'generic_strictly_positive', self.tr('Wall Prandtl Number'),
                            xpath='/thermal/wallPrandtlNumber')


import functools  # noqa: E402  AB1.U3 2026-12-05: update_wrapper keeps __init__'s annotations for the fixture census
functools.update_wrapper(_init_ff0770, _init_before_ff0770)
TurbulenceModelDialog.__init__ = _init_ff0770


# ---------------------------------------------------------------------------------------------
# GW.6 models/02_turbulence (owner-approved widget decision, 2026-12-07; hybrid, base gemini):
# left column = one 'Model' box holding the family sub-headings (Basic, k-epsilon, ...) in two
# radio columns; right column = 'Settings for <model>' with Model Options at its top, Turbulent
# Heat Transfer, Model Constants (collapsed; opens by itself when a constant differs from the v13
# default), the OU forcing editor, Expert / Raw Overrides (collapsed) and, last, one collapsed
# read-only 'What will be written' (fields written + generated momentumTransport). LES / DES
# radios stay visible but disabled in steady time mode with a visible note. OK is the default.
# Every widget keeps its object and objectName; nothing is removed; the save path is unchanged.
_init_before_gw6 = TurbulenceModelDialog.__init__
_updateV13Coeffs_before_gw6 = TurbulenceModelDialog._updateV13Coeffs
_updateRequiredFields_before_gw6 = TurbulenceModelDialog._updateRequiredFields
_onV13ModelSelected_before_gw6 = TurbulenceModelDialog._onV13ModelSelected
_updateV13OrthogonalOptions_before_gw6 = TurbulenceModelDialog._updateV13OrthogonalOptions
_GW6_FLAT_FAMILY_STYLE = ('QGroupBox { border: none; margin-top: 16px; font-weight: bold; } '
                          'QGroupBox::title { subcontrol-origin: margin; left: 0px; padding: 0px; }')


def _gw6ModelLabel(self) -> str:
    key = self._currentV13Key()
    if key in ('inviscid', 'laminar'):
        return self.tr(key.capitalize())
    from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
    entry = TurbulenceRegistry.instance().get_model(key)
    return entry.label if entry is not None else key


def _gw6ConstantsSet(self) -> bool:
    from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
    key = self._currentV13Key()
    entry = TurbulenceRegistry.instance().get_model(key)
    if not entry or not entry.coefficients:
        return False
    for name, info in entry.coefficients.items():
        stored = TurbulenceModelsDB.getCoeffValue(key, name)
        if stored is not None and str(stored) != str(info.get('default', '')):
            return True
    return False


def _gw6Refresh(self):
    if not hasattr(self, '_gw6Constants'):
        return
    self._gw6SettingsHeading.setText(self.tr('Settings for {0}').format(_gw6ModelLabel(self)))
    self._gw6Constants.setVisible(not self._v13CoeffsGroup.isHidden())
    if _gw6ConstantsSet(self) and not self._gw6Constants._toggle.isChecked():
        self._gw6Constants._toggle.setChecked(True)
    written = not (self._requiredFieldsGroup.isHidden() and self._v13PreviewGroup.isHidden())
    self._gw6Written.setVisible(written)


def _gw6BuildLayout(self):
    from PySide6.QtWidgets import QGroupBox, QLabel, QRadioButton, QVBoxLayout, QWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    # Left: one 'Model' box; the family boxes become flat sub-headings inside it.
    grid = self._v13FamilyGrid
    container = grid.parentWidget()
    container_layout = container.layout()
    at = container_layout.indexOf(grid)
    model_box = QGroupBox(self.tr('Model'), container)
    model_box.setObjectName('turbulenceModelBox')
    box_layout = QVBoxLayout(model_box)
    box_layout.setContentsMargins(8, 4, 8, 8)
    container_layout.removeWidget(grid)
    box_layout.addWidget(grid)
    for box in self._v13FamilyGroups.values():
        box.setStyleSheet(_GW6_FLAT_FAMILY_STYLE)
    disabled = [rb for rb in model_box.findChildren(QRadioButton) if not rb.isEnabled()]
    self._gw6SteadyNote = QLabel(self.tr('LES and DES need transient time mode'), model_box)
    self._gw6SteadyNote.setObjectName('turbulenceLesNeedsTransientNote')
    themedStyle(self._gw6SteadyNote, lambda: f'color: {status_colors.warning()}; font-style: italic;')
    self._gw6SteadyNote.setVisible(bool(disabled))
    box_layout.addWidget(self._gw6SteadyNote)
    container_layout.insertWidget(max(at, 0), model_box)
    # The read-only preview and the Model Options leave the left column.
    container_layout.removeWidget(self._v13PreviewGroup)
    container_layout.removeWidget(self._v13OptionsGroup)
    container_layout.addStretch(1)
    # Right: 'Settings for <model>'.
    right = self._ui.verticalLayout_16
    managed = [self._v13CoeffsGroup, self._requiredFieldsGroup, self._v13PrtGroup,
               self._expertGroup, self._ouForceEditor]
    for widget in managed:
        right.removeWidget(widget)
    heading = QLabel(self._ui.widget_4)
    heading.setObjectName('turbulenceSettingsHeading')
    font = heading.font()
    font.setBold(True)
    font.setPointSizeF(font.pointSizeF() * 1.15)
    heading.setFont(font)
    self._gw6SettingsHeading = heading
    constants = CollapsibleGroup(self.tr('Model Constants'), 'turbulenceModelConstants', self._ui.widget_4)
    self._v13CoeffsGroup.setTitle('')
    constants.setBodyWidget(self._v13CoeffsGroup)
    self._gw6Constants = constants
    written = CollapsibleGroup(self.tr('What will be written'), 'turbulenceWhatWillBeWritten', self._ui.widget_4)
    body = QWidget(written)
    body_layout = QVBoxLayout(body)
    body_layout.setContentsMargins(0, 0, 0, 0)
    self._requiredFieldsGroup.setTitle(self.tr('Fields written'))
    self._v13PreviewGroup.setTitle(self.tr('Generated momentumTransport'))
    body_layout.addWidget(self._requiredFieldsGroup)
    body_layout.addWidget(self._v13PreviewGroup)
    written.setBodyWidget(body)
    self._gw6Written = written
    self._v13OptionsGroup.setParent(self._ui.widget_4)
    order = [heading, self._v13OptionsGroup, self._v13PrtGroup, constants, self._ouForceEditor,
             self._expertGroup, written]
    for index, widget in enumerate(order):
        right.insertWidget(index, widget)
    # Wall Prt: the full caption, wrapped instead of cut.
    form = self._v13PrtGroup.layout()
    label = form.labelForField(self._ui.wallPrandtlNumber)
    if label is not None:
        label.setText(self.tr('Wall Prandtl number (Prt, wall functions):'))
        label.setWordWrap(True)
    self._ui.ok.setDefault(True)
    self._ui.ok.setAutoDefault(True)


def _init_gw6(self, *args, **kwargs):
    _init_before_gw6(self, *args, **kwargs)
    if getattr(self, '_is_v13', False) and hasattr(self, '_v13FamilyGrid'):
        _gw6BuildLayout(self)
        _gw6Refresh(self)


def _updateV13Coeffs_gw6(self, *args, **kwargs):
    result = _updateV13Coeffs_before_gw6(self, *args, **kwargs)
    _gw6Refresh(self)
    return result


def _updateRequiredFields_gw6(self, *args, **kwargs):
    result = _updateRequiredFields_before_gw6(self, *args, **kwargs)
    _gw6Refresh(self)
    return result


def _onV13ModelSelected_gw6(self, *args, **kwargs):
    result = _onV13ModelSelected_before_gw6(self, *args, **kwargs)
    _gw6Refresh(self)
    return result


functools.update_wrapper(_init_gw6, _init_before_gw6)
TurbulenceModelDialog.__init__ = _init_gw6
TurbulenceModelDialog._updateV13Coeffs = _updateV13Coeffs_gw6
TurbulenceModelDialog._updateRequiredFields = _updateRequiredFields_gw6
TurbulenceModelDialog._onV13ModelSelected = _onV13ModelSelected_gw6


# R11.17 v2, FF-1119d (owner yes 2026-12-16): "Laminar Heat Transfer". A laminar single-component region gets no
# constant/thermophysicalTransport by default, and OpenFOAM v13 then selects unityLewisFourier
# (laminarThermophysicalTransportModel.C:105-116). Fourier stays a choice and is then written (Fourier.C:100-146).
# Shown with the energy model on and a laminar (not inviscid) selection; OK hands it to models.turbulence.save
# (laminar_thermophysical_transport). Appended so that no line the register cites moves.
_init_before_ff1119d = TurbulenceModelDialog.__init__


def _init_ff1119d(self, *args, **kwargs):
    _init_before_ff1119d(self, *args, **kwargs)
    if not getattr(self, '_is_v13', False):
        return
    from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox
    from foamflow.openfoam.validation.species_transport_rules import LAMINAR_DEFAULT, LAMINAR_FOURIER
    group = QGroupBox(self.tr('Laminar Heat Transfer'), self._ui.widget_4)
    group.setObjectName('laminarHeatTransferGroup')
    form = QFormLayout(group)
    configure_form_layout(form, wrap=True)
    combo = QComboBox(group)
    combo.setObjectName('laminarThermophysicalTransport')
    combo.addItem(self.tr('OpenFOAM default (unityLewisFourier, no file written)'), LAMINAR_DEFAULT)
    combo.addItem(self.tr('Fourier (written to constant/thermophysicalTransport)'), LAMINAR_FOURIER)
    combo.setToolTip(self.tr(
        'Heat flux model of a laminar, single-component fluid region.\n'
        'OpenFOAM default: no constant/thermophysicalTransport is written and OpenFOAM v13 selects '
        'unityLewisFourier, q = -(kappa/Cv) grad(e).\n'
        'Fourier: q = -kappa grad(T); it differs from the default where Cv varies with temperature '
        '(e.g. a JANAF gas with a large wall temperature difference).\n'
        'A mixture region uses the Species / Combustion setting instead.'))
    form.addRow(self.tr('Heat flux model:'), combo)
    self._laminarTtmGroup = group
    self._laminarTtmCombo = combo
    right = self._ui.verticalLayout_16
    at = right.indexOf(self._v13PrtGroup)
    right.insertWidget(at + 1 if at >= 0 else 1, group)
    _ff1119dLoadCombo(self)


def _ff1119dLoadCombo(self):
    from foamflow.openfoam.validation.species_transport_rules import laminar_model
    try:
        value = laminar_model(coredb.CoreDB())
    except (LookupError, AttributeError, TypeError):
        value = None
    index = self._laminarTtmCombo.findData(value) if value else 0
    self._laminarTtmCombo.setCurrentIndex(max(index, 0))
    _ff1119dRefresh(self)


def _ff1119dRefresh(self):
    group = getattr(self, '_laminarTtmGroup', None)
    if group is None:
        return
    from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
    try:
        checked = self._v13ModelRadios.checkedData()
    except (KeyError, IndexError):
        checked = 'laminar'
    entry = TurbulenceRegistry.instance().get_model(self._currentV13Key())
    laminar = (getattr(entry, 'simulation_type', '') or 'laminar') == 'laminar'
    group.setVisible(ModelsDB.isEnergyModelOn() and laminar and checked != 'inviscid')


def _load_ff1119d(self, *args, **kwargs):
    result = _load_before_ff1119d(self, *args, **kwargs)
    if getattr(self, '_laminarTtmCombo', None) is not None:
        _ff1119dLoadCombo(self)
    return result


def _onV13ModelSelected_ff1119d(self, *args, **kwargs):
    result = _onV13ModelSelected_before_ff1119d(self, *args, **kwargs)
    _ff1119dRefresh(self)
    return result


def _v13SelectorParams_ff1119d(self):
    params = _v13SelectorParams_before_ff1119d(self)
    if getattr(self, '_laminarTtmCombo', None) is not None:
        params['laminar_thermophysical_transport'] = self._laminarTtmCombo.currentData()
    return params


_load_before_ff1119d = TurbulenceModelDialog._load
_onV13ModelSelected_before_ff1119d = TurbulenceModelDialog._onV13ModelSelected
_v13SelectorParams_before_ff1119d = TurbulenceModelDialog._v13SelectorParams
functools.update_wrapper(_init_ff1119d, _init_before_ff1119d)
TurbulenceModelDialog.__init__ = _init_ff1119d
TurbulenceModelDialog._load = _load_ff1119d
TurbulenceModelDialog._onV13ModelSelected = _onV13ModelSelected_ff1119d
TurbulenceModelDialog._v13SelectorParams = _v13SelectorParams_ff1119d  # merged into _turbulenceParams (params.update)

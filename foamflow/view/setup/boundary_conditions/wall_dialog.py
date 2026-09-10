#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QGridLayout, QLabel, QVBoxLayout, QRadioButton

from widgets.async_message_box import AsyncMessageBox
from widgets.enum_button_group import EnumButtonGroup

from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import boolToDBText
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb.boundary_db import BoundaryDB, ContactAngleModel, ContactAngleLimit
from foamflow.coredb.boundary_db import WallMotion, ShearCondition, MovingWallMotion
from foamflow.coredb.structural_db import StructuralDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .wall_dialog_ui import Ui_WallDialog
from .patch_interaction_widget import PatchInteractionWidget
from .wall_heat_transfer_content import WallHeatTransferContent


class ContactAnglesWidget(QWidget):
    def __init__(self, parent, labels, names):
        super().__init__()
        self._rows = []

        self._names = names

        self._layout = QGridLayout()
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self._layout)
        parent.layout().addWidget(self)

        column = 2
        for label in labels:
            self._layout.addWidget(QLabel(label), 0, column)
            column += 1

    def addRow(self, mid1, mid2, name1, name2, values):
        row = self._layout.count()

        self._layout.addWidget(QLabel(name1), row, 0)
        self._layout.addWidget(QLabel(name2), row, 1)

        editors = []
        column = 2
        for v in values:
            e = BatchableFloatEdit(v)
            editors.append(e)
            self._layout.addWidget(e, row, column)
            column += 1

        self._rows.append((mid1, mid2, name1, name2, editors))

    def count(self):
        return len(self._rows)

    def row(self, index):
        mid1, mid2, name1, name2, editors = self._rows[index]
        return mid1, mid2, name1, name2, [e.text() for e in editors]

    def validate(self):
        for i in range(self.count()):
            _, _, _, _, editors = self._rows[i]
            for j in range(len(editors)):
                editors[j].validate(self._names[j])

class WallDialog(ResizableDialog):
    RELATIVE_XPATH = '/wall'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_WallDialog()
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

        self._phases = 1

        self._wallMotionRadios = EnumButtonGroup()
        self._shearConditionRadios = EnumButtonGroup()

        self._constantContactAngles = None
        self._dynamicContactAngles = None

        self._heatTransferContent = None
        self._patchInteractionWidget = None

        self._xpath = BoundaryDB.getXPath(bcid)

        self._wallMotionRadios.addEnumButton(self._ui.stationaryWall,   WallMotion.STATIONARY_WALL)
        self._wallMotionRadios.addEnumButton(self._ui.movingWall,       WallMotion.MOVING_WALL)

        self._ui.atmosphericWall.setEnabled(not GeneralDB.isCompressible() and not ModelsDB.isMultiphaseModelOn())

        self._ui.movingWallMotion.addItem(self.tr('Translational Motion'),  MovingWallMotion.TRANSLATIONAL_MOTION)
        self._ui.movingWallMotion.addItem(self.tr('Rotational Motion'),     MovingWallMotion.ROTATIONAL_MOTION)
        self._ui.movingWallMotion.addItem(self.tr('Mesh Motion'),           MovingWallMotion.MESH_MOTION)
        # Both of these had a writer branch, a MovingWallMotion member and an XSD
        # enumeration value, and no combo item -- so the only way to reach them
        # was to hand-edit the project file (Appendix-A F-2). Each emits a patch
        # field v13 registers: MRFnoSlip, and fixedNormalInletOutletVelocity.
        self._ui.movingWallMotion.addItem(
            self.tr('Stationary in MRF Frame'), MovingWallMotion.MRF_NO_SLIP)
        self._ui.movingWallMotion.addItem(
            self.tr('Prescribed Normal Velocity'), MovingWallMotion.PRESCRIBED_NORMAL_VELOCITY)
        self._ui.movingWallMotion.setItemData(
            self._ui.movingWallMotion.count() - 2,
            self.tr('The wall is stationary in a rotating cell zone\'s own frame, so '
                    'it rotates with the zone in the absolute frame (MRFnoSlip). '
                    'Requires an MRF cell zone.'), Qt.ToolTipRole)
        self._ui.movingWallMotion.setItemData(
            self._ui.movingWallMotion.count() - 1,
            self.tr('The wall oscillates along its own normal with a ramped sine '
                    '(fixedNormalInletOutletVelocity), for a floating body at a free '
                    'surface.'), Qt.ToolTipRole)

        self._shearConditionRadios.addEnumButton(self._ui.noSlip,   ShearCondition.NO_SLIP)
        self._shearConditionRadios.addEnumButton(self._ui.slip,     ShearCondition.SLIP)

        # Rarefied-gas Maxwell velocity slip. The writer (u.py
        # _constructMaxwellSlipU) and the schema have always supported it, but
        # the shear-condition group offered no way to select it, so a slip-flow
        # wall could not be authored through the GUI at all.
        self._maxwellSlipRadio = QRadioButton(
            self.tr('Maxwell slip (rarefied gas)'), self._ui.noSlip.parentWidget())
        self._maxwellSlipRadio.setObjectName('maxwellSlip')
        self._maxwellSlipRadio.setToolTip(self.tr(
            'Velocity slip at a wall in the rarefied/transitional regime '
            '(maxwellSlipU). Pair with the Smoluchowski temperature jump.'))
        _shear_layout = self._ui.slip.parentWidget().layout()
        if _shear_layout is not None:
            _shear_layout.addWidget(self._maxwellSlipRadio)
        self._shearConditionRadios.addEnumButton(self._maxwellSlipRadio,
                                                 ShearCondition.MAXWELL_SLIP)

        if ModelsDB.isEnergyModelOn():
            self._ui.heatTransfer.setLayout(QVBoxLayout())
            self._heatTransferContent = WallHeatTransferContent(self._ui.heatTransfer)
        else:
            self._ui.heatTransfer.hide()

        # Create a QStackedWidget for wall motion options to prevent empty space
        from PySide6.QtWidgets import QStackedWidget
        self._motionStackedWidget = QStackedWidget(self)
        self._ui.verticalLayout_10.removeWidget(self._ui.widget_8)
        self._ui.verticalLayout_10.removeWidget(self._ui.widget_9)
        self._motionStackedWidget.addWidget(self._ui.widget_8)
        self._motionStackedWidget.addWidget(self._ui.widget_9)
        self._ui.verticalLayout_10.addWidget(self._motionStackedWidget)
        # Velocity condition for a translating wall. Sits inside the
        # translational-motion block it qualifies, so it appears with the
        # velocity it applies to and is hidden with it.
        from PySide6.QtWidgets import QComboBox as _QComboBox
        self._translatingWallCondition = _QComboBox(self)
        self._translatingWallCondition.setObjectName('translationalVelocityCondition')
        self._translatingWallCondition.addItem(
            self.tr('Fixed value (as stated)'), 'fixedValue')
        self._translatingWallCondition.addItem(
            self.tr('Tangential only (translatingWallVelocity)'), 'translatingWall')
        self._translatingWallCondition.setToolTip(self.tr(
            'Tangential only imposes just the in-plane part of the velocity, '
            'removing any component normal to the wall, so a wall that is not '
            'exactly parallel to its motion cannot drive flow through itself.'))
        _tw_layout = self._ui.translationalMovingWall.layout()
        if _tw_layout is not None:
            _tw_layout.addWidget(self._translatingWallCondition)

        # Prescribed normal velocity: the sine amplitude/frequency and the ramp.
        # The leaves have existed under wall/velocity/prescribedNormalVelocity
        # since the writer was added; only the editor was missing.
        from PySide6.QtWidgets import QGroupBox as _QGroupBox, QFormLayout as _QFormLayout, QCheckBox as _QCheckBox
        from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit as _Float
        from foamflow.view.widgets.vector_widget import VectorWidget as _Vector
        self._prescribedNormalGroup = _QGroupBox(
            self.tr('Prescribed Normal Velocity'), self)
        self._prescribedNormalGroup.setObjectName('prescribedNormalVelocityGroup')
        _pn = _QFormLayout()
        self._prescribedNormalGroup.setLayout(_pn)
        self._pnAmplitude = _Vector(self)
        self._pnAmplitude.setObjectName('prescribedNormalAmplitude')
        self._pnFrequency = _Float(self)
        self._pnFrequency.setObjectName('prescribedNormalFrequency')
        self._pnRampDuration = _Float(self)
        self._pnRampDuration.setObjectName('prescribedNormalRampDuration')
        self._pnFixTangential = _QCheckBox(
            self.tr('Fix tangential inflow velocity'), self)
        self._pnFixTangential.setObjectName('prescribedNormalFixTangentialInflow')
        _pn.addRow(self.tr('Amplitude (m/s):'), self._pnAmplitude)
        _pn.addRow(self.tr('Frequency (Hz):'), self._pnFrequency)
        _pn.addRow(self.tr('Ramp Duration (s):'), self._pnRampDuration)
        _pn.addRow(self._pnFixTangential)
        self._motionStackedWidget.parentWidget().layout().addWidget(
            self._prescribedNormalGroup)
        self._prescribedNormalGroup.setVisible(False)

        # Create a QGroupBox for turbulence settings
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox
        from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit

        self._turbulenceGroup = QGroupBox(self.tr('Turbulence Wall Functions'), self)
        t_layout = QFormLayout()
        self._turbulenceGroup.setLayout(t_layout)

        self._wallFunctionCombo = QComboBox(self)
        self._wallFunctionCombo.setObjectName('wallFunction')
        self._wallFunctionCombo.addItem(self.tr('Auto (Spalding, all y+)'), 'auto')
        # The plain log-law form. Added because it is what a large part of the
        # v13 corpus writes (buoyantCavity, externalCoupledCavity, the hotRoom
        # family) and the GUI could previously only produce Spalding's blended
        # profile, which gives a different wall nu_t -- and so a different wall
        # shear stress -- in the buffer layer.
        self._wallFunctionCombo.addItem(self.tr('Log-law (nutUWallFunction)'), 'logLaw')
        # The k-based form. nut.py has honoured `nutk` for every RAS model for
        # some time (it is what v13 pairs with omegaWallFunction), but the value
        # was reachable only by editing the project file — the combo offered
        # Spalding and Low-Re and nothing else.
        self._wallFunctionCombo.addItem(self.tr('k-based (nutkWallFunction)'), 'nutk')
        self._wallFunctionCombo.addItem(self.tr('Low-Re / Resolved (Low-Re BC)'), 'resolved')
        # No wall model at all: every turbulence field extrapolates. This is a
        # per-wall choice the corpus really does split on — among the LES kEqn
        # tutorials, pitzDailyLES/pitzDailyLESDevelopedInlet/nozzleFlow2D fix k
        # at the wall while smallPoolFire 2D/3D extrapolate it (0/k base
        # zeroGradient, and likewise nut and alphat). No derivation can tell the
        # two apart, so it is offered as a choice.
        self._wallFunctionCombo.addItem(
            self.tr('None / Extrapolated (zeroGradient)'), 'extrapolated')
        self._wallFunctionCombo.setToolTip(self.tr(
            "Spalding blends across the buffer layer and works at any y+; the "
            "log-law form assumes the first cell sits in the log layer; "
            "Low-Re resolves the boundary layer instead of modelling it; "
            "Extrapolated applies no wall model and lets every turbulence "
            "field zero-gradient out of the domain."))
        t_layout.addRow(self.tr('Wall Function Option'), self._wallFunctionCombo)

        # The THERMAL wall function, next to the momentum one it belongs with
        # but chosen separately: v13 registers both forms and the corpus pairs
        # either of them with any nut form, so a single combo cannot express
        # the choice. `Auto` preserves the existing derivation from the
        # heat-transfer mode, so no existing case changes.
        self._thermalWallFunctionCombo = QComboBox(self)
        self._thermalWallFunctionCombo.setObjectName('thermalWallFunction')
        self._thermalWallFunctionCombo.addItem(
            self.tr('Auto (from heat transfer)'), 'auto')
        self._thermalWallFunctionCombo.addItem(
            self.tr('Standard (alphatWallFunction)'), 'standard')
        self._thermalWallFunctionCombo.addItem(
            self.tr('Jayatilleke (alphatJayatillekeWallFunction)'), 'jayatilleke')
        self._thermalWallFunctionCombo.setToolTip(self.tr(
            "Turbulent thermal diffusivity at the wall. The standard form uses "
            "alpha_t = mu_t/Pr_t; the Jayatilleke form adds the P-function "
            "correction for the thermal sublayer and predicts different wall "
            "heat transfer at the same y+."))
        t_layout.addRow(self.tr('Thermal Wall Function'),
                        self._thermalWallFunctionCombo)

        # Only reachable once the wall is frictionless, which is why it lives
        # with the turbulence settings rather than with the shear condition:
        # it decides what the TURBULENCE fields say there, not what the
        # momentum condition is.
        self._slipTurbulenceCombo = QComboBox(self)
        self._slipTurbulenceCombo.setObjectName('slipTurbulence')
        self._slipTurbulenceCombo.addItem(
            self.tr('Calculated / extrapolated'), 'calculated')
        self._slipTurbulenceCombo.addItem(self.tr('Mirrored (slip)'), 'slip')
        self._slipTurbulenceCombo.setToolTip(self.tr(
            "How the turbulence fields are written on a frictionless wall. "
            "Both extrapolate — for a scalar, `slip` is the mirror condition "
            "and equals a zero gradient — so this is how the case reads, not "
            "what it computes. Applies only when the shear condition is Slip."))
        t_layout.addRow(self.tr('Slip-Wall Turbulence'),
                        self._slipTurbulenceCombo)

        self._cmuEdit = BatchableFloatEdit('0.09')
        self._cmuEdit.setObjectName('cmuEdit')
        self._cmuEdit.setToolTip(self.tr("Turbulence model constant Cμ (default is 0.09)."))
        t_layout.addRow(self.tr('Cμ'), self._cmuEdit)

        self._kappaEdit = BatchableFloatEdit('0.41')
        self._kappaEdit.setObjectName('kappaEdit')
        self._kappaEdit.setToolTip(self.tr("Von Karman constant kappa (default is 0.41)."))
        t_layout.addRow(self.tr('kappa (Von Karman)'), self._kappaEdit)

        self._eEdit = BatchableFloatEdit('9.8')
        self._eEdit.setObjectName('eEdit')
        self._eEdit.setToolTip(self.tr("Wall roughness parameter E (default is 9.8)."))
        t_layout.addRow(self.tr('E (Wall roughness parameter)'), self._eEdit)

        self._roughnessFactorEdit = BatchableFloatEdit('1.0')
        self._roughnessFactorEdit.setObjectName('roughnessFactorEdit')
        self._roughnessFactorEdit.setToolTip(self.tr("Scaling factor for wall roughness (default is 1.0)."))
        t_layout.addRow(self.tr('Roughness Factor'), self._roughnessFactorEdit)

        self._ui.dialogContents.layout().addWidget(self._turbulenceGroup)

        is_laminar = TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR
        self._turbulenceGroup.setVisible(not is_laminar)

        # Rarefied-gas slip/jump coefficients. Grouped together because the two
        # OpenFOAM BCs (maxwellSlipU on U, smoluchowskiJumpT on T) are a
        # physical pair — a slip-flow wall normally uses both — and each shares
        # the same accommodation coefficient concept.
        from PySide6.QtWidgets import QCheckBox
        self._rarefiedGroup = QGroupBox(self.tr('Rarefied Gas (Slip / Jump)'), self)
        r_layout = QFormLayout()
        self._rarefiedGroup.setLayout(r_layout)

        self._slipAccommodationCoeff = BatchableFloatEdit('0.85')
        self._slipAccommodationCoeff.setObjectName('slipAccommodationCoeff')
        self._slipAccommodationCoeff.setToolTip(self.tr(
            'Tangential momentum accommodation coefficient for maxwellSlipU '
            '(1 = fully diffuse reflection, 0 = fully specular).'))
        r_layout.addRow(self.tr('Accommodation Coefficient'), self._slipAccommodationCoeff)

        self._slipThermalCreep = QCheckBox(self.tr('Include thermal creep'), self)
        self._slipThermalCreep.setObjectName('slipThermalCreep')
        self._slipThermalCreep.setChecked(True)
        r_layout.addRow('', self._slipThermalCreep)

        self._slipCurvature = QCheckBox(self.tr('Include surface curvature'), self)
        self._slipCurvature.setObjectName('slipCurvature')
        self._slipCurvature.setChecked(True)
        r_layout.addRow('', self._slipCurvature)

        self._jumpAccommodationCoeff = BatchableFloatEdit('0.85')
        self._jumpAccommodationCoeff.setObjectName('jumpAccommodationCoeff')
        self._jumpAccommodationCoeff.setToolTip(self.tr(
            'Thermal accommodation coefficient for smoluchowskiJumpT. Used when '
            'the wall heat transfer type is the Smoluchowski temperature jump.'))
        r_layout.addRow(self.tr('Jump Accommodation Coefficient'),
                        self._jumpAccommodationCoeff)

        self._jumpGamma = BatchableFloatEdit('1.4')
        self._jumpGamma.setObjectName('jumpGamma')
        self._jumpGamma.setToolTip(self.tr(
            'Ratio of specific heats used by the Smoluchowski temperature jump.'))
        r_layout.addRow(self.tr('gamma (Cp/Cv)'), self._jumpGamma)

        self._ui.dialogContents.layout().addWidget(self._rarefiedGroup)
        # Only meaningful for a compressible gas; hidden otherwise so the form
        # does not grow for the ordinary incompressible wall.
        self._rarefiedGroup.setVisible(GeneralDB.isCompressible())

        # Structural constraint (solid displacement analysis). Writes to the
        # boundaryCondition-root <bc>/structural element the d_displacement writer
        # reads. Only shown when the solid analysis type is structural.
        from PySide6.QtWidgets import QLineEdit
        self._structuralGroup = QGroupBox(self.tr('Structural Constraint'), self)
        st_layout = QFormLayout()
        self._structuralGroup.setLayout(st_layout)
        self._structuralConstraint = QComboBox(self)
        self._structuralConstraint.setObjectName('structuralConstraint')
        self._structuralConstraint.addItem(self.tr('Clamped (fixed)'), 'clamped')
        self._structuralConstraint.addItem(self.tr('Traction / pressure'), 'traction')
        self._structuralConstraint.setToolTip(self.tr('Clamped fixes displacement to zero; traction applies a surface force/pressure.'))
        self._structuralTraction = QLineEdit('0 0 0')
        self._structuralTraction.setObjectName('structuralTraction')
        self._structuralTraction.setToolTip(self.tr('Traction vector "x y z" (Pa).'))
        self._structuralPressure = BatchableFloatEdit('0')
        self._structuralPressure.setObjectName('structuralPressure')
        self._structuralPressure.setToolTip(self.tr('Normal pressure load (Pa).'))
        st_layout.addRow(self.tr('Constraint'), self._structuralConstraint)
        st_layout.addRow(self.tr('Traction (x y z)'), self._structuralTraction)
        st_layout.addRow(self.tr('Pressure'), self._structuralPressure)
        self._ui.dialogContents.layout().addWidget(self._structuralGroup)
        self._structuralGroup.setVisible(StructuralDB.isStructuralAnalysis())
        self._structuralConstraint.currentIndexChanged.connect(self._updateStructuralRows)
        self._updateStructuralRows()

        # Wall Pressure.
        #
        # Its own group, next to the other per-wall physics groups, because it
        # is a property of the wall rather than of the velocity or the heat
        # transfer. One choice replaces what was heading towards a row of
        # independent booleans: `fixedFluxExtrapolatedPressure` already existed
        # in the schema and in the p writer but had NO control anywhere, so it
        # was reachable only by hand-editing the project file, and there was no
        # way at all to ask for the plain zeroGradient wall that most of the v13
        # tutorials write.
        # The velocity a derived wall STARTS from (movingWallVelocity). Blank
        # keeps the writer's zero, which is the corpus majority; rotor2D and the
        # other 19 patches that state $internalField set it here.
        from .patch_velocity_seed_widget import PatchVelocitySeedWidget
        self._velocitySeedWidget = PatchVelocitySeedWidget(self._xpath, '/wall')
        self.layout().insertWidget(
            max(0, self.layout().count() - 1), self._velocitySeedWidget)

        self._wallPressureGroup = QGroupBox(self.tr('Wall Pressure'), self)
        self._wallPressureGroup.setObjectName('wallPressureGroup')
        wp_layout = QFormLayout()
        self._wallPressureGroup.setLayout(wp_layout)
        self._wallPressureTreatment = QComboBox(self)
        self._wallPressureTreatment.setObjectName('pressureTreatment')
        self._wallPressureTreatment.addItem(
            self.tr('Flux-consistent (fixedFluxPressure)'), 'fluxConsistent')
        self._wallPressureTreatment.addItem(
            self.tr('Extrapolated (fixedFluxExtrapolatedPressure)'), 'extrapolated')
        self._wallPressureTreatment.addItem(
            self.tr('Zero gradient'), 'zeroGradient')
        self._wallPressureTreatment.setToolTip(self.tr(
            'Flux-consistent sets the wall pressure gradient from the flux, '
            'which matters when gravity, MRF or porosity acts at the boundary. '
            'With no body force at the wall it reduces to zero gradient.'))
        wp_layout.addRow(self.tr('Treatment'), self._wallPressureTreatment)
        self._ui.dialogContents.layout().addWidget(self._wallPressureGroup)
        # Meaningless for a solid region, which solves no pressure equation.
        self._wallPressureGroup.setVisible(not StructuralDB.isStructuralAnalysis())

        if DPMModelManager.isModelOn():
            self._patchInteractionWidget = PatchInteractionWidget(self._bcid)
            self._ui.dialogContents.layout().addWidget(self._patchInteractionWidget)


        self._connectSignalsSlots()

        # --- Tab order fix ---
        # The QStackedWidget reparenting and programmatic turbulence group
        # break the Designer-generated tab chain.  Re-establish a logical
        # order for the new widgets so keyboard navigation works correctly.
        self.setTabOrder(self._wallFunctionCombo, self._cmuEdit)
        self.setTabOrder(self._cmuEdit, self._kappaEdit)
        self.setTabOrder(self._kappaEdit, self._eEdit)
        self.setTabOrder(self._eEdit, self._roughnessFactorEdit)
        if self._patchInteractionWidget is not None:
            self.setTabOrder(self._roughnessFactorEdit, self._patchInteractionWidget)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        
        # Velocity components
        apply_numeric_validator_with_feedback(self._ui.xVelocity, 'velocity', self.tr('X-Velocity'), xpath=self._xpath + '/velocity/x')
        apply_numeric_validator_with_feedback(self._ui.yVelocity, 'velocity', self.tr('Y-Velocity'), xpath=self._xpath + '/velocity/y')
        apply_numeric_validator_with_feedback(self._ui.zVelocity, 'velocity', self.tr('Z-Velocity'), xpath=self._xpath + '/velocity/z')
        
        # Speed
        apply_numeric_validator_with_feedback(self._ui.speed, 'generic', self.tr('Speed'))
        
        # Rotation axis origin
        apply_numeric_validator_with_feedback(self._ui.rotationAxisOriginX, 'length', self.tr('Rotation-Axis Origin X'), xpath=self._xpath + '/velocity/moving/rotational/origin/x')
        apply_numeric_validator_with_feedback(self._ui.rotationAxisOriginY, 'length', self.tr('Rotation-Axis Origin Y'), xpath=self._xpath + '/velocity/moving/rotational/origin/y')
        apply_numeric_validator_with_feedback(self._ui.rotationAxisOriginZ, 'length', self.tr('Rotation-Axis Origin Z'), xpath=self._xpath + '/velocity/moving/rotational/origin/z')
        
        # Rotation axis direction
        apply_numeric_validator_with_feedback(self._ui.rotationDirectionX, 'direction', self.tr('Rotation-Axis Direction X'))
        apply_numeric_validator_with_feedback(self._ui.rotationDirectionY, 'direction', self.tr('Rotation-Axis Direction Y'))
        apply_numeric_validator_with_feedback(self._ui.rotationDirectionZ, 'direction', self.tr('Rotation-Axis Direction Z'))
        
        # Roughness
        apply_numeric_validator_with_feedback(self._ui.roughnessHeight, 'length', self.tr('Wall Roughness Height'), xpath=self._xpath + '/velocity/wallRoughness/height')
        apply_numeric_validator_with_feedback(self._ui.roughnessConstant, 'ratio', self.tr('Wall Roughness Constant'), xpath=self._xpath + '/velocity/wallRoughness/constant')
        
        # Emissivity
        apply_numeric_validator_with_feedback(self._ui.wallEmissivity, 'ratio', self.tr('Wall Emissivity'), xpath=self._xpath + '/radiation/wallEmissivity')

        # Turbulence Functions
        apply_numeric_validator_with_feedback(self._cmuEdit, 'model_coefficient', self.tr('Cμ'))
        apply_numeric_validator_with_feedback(self._kappaEdit, 'model_coefficient', self.tr('kappa'))
        apply_numeric_validator_with_feedback(self._eEdit, 'model_coefficient', self.tr('E'))
        apply_numeric_validator_with_feedback(self._roughnessFactorEdit, 'model_coefficient', self.tr('Roughness Factor'))

        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
        wallMotion = self._wallMotionRadios.checkedData()
        movingMotion = self._ui.movingWallMotion.currentData()
        wallRoughnessEnabled = (not (self._ui.stationaryWall.isChecked() and self._ui.atmosphericWall.isChecked())
                                and self._ui.noSlip.isChecked())
        contactAngleModel = self._ui.contactAngleModel.currentData()

        try:
            if wallMotion == WallMotion.MOVING_WALL:
                if movingMotion == MovingWallMotion.TRANSLATIONAL_MOTION:
                    self._ui.xVelocity.validate(self.tr('X-Velocity'))
                    self._ui.yVelocity.validate(self.tr('Y-Velocity'))
                    self._ui.zVelocity.validate(self.tr('Z-Velocity'))
                elif movingMotion == MovingWallMotion.ROTATIONAL_MOTION:
                    self._ui.speed.validate(self.tr('Speed'))
                    self._ui.rotationAxisOriginX.validate(self.tr('Rotation-Axis X'))
                    self._ui.rotationAxisOriginY.validate(self.tr('Rotation-Axis Y'))
                    self._ui.rotationAxisOriginZ.validate(self.tr('Rotation-Axis Z'))
                    self._ui.rotationDirectionX.validate(self.tr('Rotation-Axis X'))
                    self._ui.rotationDirectionY.validate(self.tr('Rotation-Axis Y'))
                    self._ui.rotationDirectionZ.validate(self.tr('Rotation-Axis Z'))

            if wallRoughnessEnabled:
                self._ui.roughnessHeight.validate(self.tr('Wall Roughness Height'), low=0)
                self._ui.roughnessConstant.validate(self.tr('Wall Roughness Constant'), low=0.5, high=1)

            if ModelsDB.isEnergyModelOn() and self._heatTransferContent is not None:
                self._heatTransferContent.validate()

            if self._ui.contactAngleGroup.isVisible():
                if contactAngleModel == ContactAngleModel.CONSTANT:
                    self._constantContactAngles.validate()
                elif contactAngleModel == ContactAngleModel.DYNAMIC:
                    self._dynamicContactAngles.validate()

            if ModelsDB.isRadiationModelOn():
                self._ui.wallEmissivity.validate(self.tr('Wall Emissivity'), low=0, high=1)

            if self._turbulenceGroup.isVisible():
                self._cmuEdit.validate(self.tr('Cμ'), low=0.0)
                self._kappaEdit.validate(self.tr('kappa'), low=0.0)
                self._eEdit.validate(self.tr('E'), low=0.0)
                self._roughnessFactorEdit.validate(self.tr('Roughness Factor'), low=0.0)

            if self._patchInteractionWidget is not None:
                self._patchInteractionWidget.validate()
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        xpath = self._xpath + self.RELATIVE_XPATH
        try:
            with coredb.CoreDB() as db:
                db.setValue(xpath + '/velocity/wallMotion/type', wallMotion.value)
                if wallMotion == WallMotion.STATIONARY_WALL:
                    db.setValue(xpath + '/velocity/wallMotion/stationaryWall/atmosphericWall',
                                boolToDBText(self._ui.atmosphericWall.isChecked()))
                else:
                    db.setValue(xpath + '/velocity/wallMotion/movingWall/motion', movingMotion.value)

                    if movingMotion == MovingWallMotion.TRANSLATIONAL_MOTION:
                        db.setValue(xpath + '/velocity/translationalMovingWall/velocity/x', self._ui.xVelocity.text())
                        db.setValue(xpath + '/velocity/translationalMovingWall/velocity/y', self._ui.yVelocity.text())
                        db.setValue(xpath + '/velocity/translationalMovingWall/velocity/z', self._ui.zVelocity.text())
                        _vc = xpath + '/velocity/translationalMovingWall/velocityCondition'
                        if db.exists(_vc):
                            db.setValue(_vc, self._translatingWallCondition.currentData(),
                                        self.tr('Velocity Condition'))
                        elif self._translatingWallCondition.currentData() != 'fixedValue':
                            db.addElementFromString(
                                xpath + '/velocity/translationalMovingWall',
                                '<velocityCondition xmlns="https://foamflow.org">'
                                f'{self._translatingWallCondition.currentData()}'
                                '</velocityCondition>')
                    elif movingMotion == MovingWallMotion.ROTATIONAL_MOTION:
                        db.setValue(xpath + '/velocity/rotationalMovingWall/speed', self._ui.speed.text())
                        db.setValue(xpath + '/velocity/rotationalMovingWall/rotationAxisOrigin/x',
                                    self._ui.rotationAxisOriginX.text())
                        db.setValue(xpath + '/velocity/rotationalMovingWall/rotationAxisOrigin/y',
                                    self._ui.rotationAxisOriginY.text())
                        db.setValue(xpath + '/velocity/rotationalMovingWall/rotationAxisOrigin/z',
                                    self._ui.rotationAxisOriginZ.text())
                        db.setValue(xpath + '/velocity/rotationalMovingWall/rotationAxisDirection/x',
                                    self._ui.rotationDirectionX.text())
                        db.setValue(xpath + '/velocity/rotationalMovingWall/rotationAxisDirection/y',
                                    self._ui.rotationDirectionY.text())
                        db.setValue(xpath + '/velocity/rotationalMovingWall/rotationAxisDirection/z',
                                    self._ui.rotationDirectionZ.text())
                    elif movingMotion == MovingWallMotion.PRESCRIBED_NORMAL_VELOCITY:
                        _pnx = xpath + '/velocity/prescribedNormalVelocity'
                        # The block is minOccurs=0, so a project that predates the
                        # editor has no element to write into.
                        if not db.exists(_pnx):
                            db.addElementFromString(
                                xpath + '/velocity',
                                '<prescribedNormalVelocity xmlns="https://foamflow.org">'
                                '<amplitude><x>0</x><y>0</y><z>0</z></amplitude>'
                                '<frequency>1</frequency><rampDuration>0</rampDuration>'
                                '<fixTangentialInflow>false</fixTangentialInflow>'
                                '</prescribedNormalVelocity>')
                        _amp = self._pnAmplitude.vector(self.tr('Amplitude'))
                        # VectorEdit validates into PFloat components; CoreDB
                        # persists lexical XML values and therefore requires
                        # their parameter-preserving string form.
                        db.setValue(_pnx + '/amplitude/x', str(_amp.x))
                        db.setValue(_pnx + '/amplitude/y', str(_amp.y))
                        db.setValue(_pnx + '/amplitude/z', str(_amp.z))
                        db.setValue(_pnx + '/frequency', self._pnFrequency.text())
                        db.setValue(_pnx + '/rampDuration', self._pnRampDuration.text())
                        db.setValue(_pnx + '/fixTangentialInflow',
                                    boolToDBText(self._pnFixTangential.isChecked()))
                    # MESH_MOTION and MRF_NO_SLIP carry no parameters of their own:
                    # the mover supplies pointMotionU, and MRFnoSlip takes the frame
                    # from the MRF cell zone.

                db.setValue(xpath + '/velocity/shearCondition', self._shearConditionRadios.checkedData().value)

                if wallRoughnessEnabled:
                    db.setValue(xpath + '/velocity/wallRoughness/height', self._ui.roughnessHeight.text())
                    db.setValue(xpath + '/velocity/wallRoughness/constant', self._ui.roughnessConstant.text())

                if self._rarefiedGroup.isVisible():
                    # maxwellSlip/smoluchowskiJump are minOccurs="0" in the
                    # schema, so create them on demand rather than assuming a
                    # pre-existing project already carries the elements.
                    mpath = xpath + '/velocity/maxwellSlip'
                    if not db.exists(mpath):
                        db.addElementFromString(
                            xpath + '/velocity',
                            '<maxwellSlip xmlns="https://foamflow.org">'
                            '<accommodationCoeff/><thermalCreep/><curvature/></maxwellSlip>')
                    db.setValue(mpath + '/accommodationCoeff',
                                self._slipAccommodationCoeff.text())
                    db.setValue(mpath + '/thermalCreep',
                                'true' if self._slipThermalCreep.isChecked() else 'false')
                    db.setValue(mpath + '/curvature',
                                'true' if self._slipCurvature.isChecked() else 'false')

                    spath = xpath + '/heatTransfer/smoluchowskiJump'
                    if not db.exists(spath):
                        db.addElementFromString(
                            xpath + '/heatTransfer',
                            '<smoluchowskiJump xmlns="https://foamflow.org">'
                            '<accommodationCoeff/><gamma/></smoluchowskiJump>')
                    db.setValue(spath + '/accommodationCoeff',
                                self._jumpAccommodationCoeff.text())
                    db.setValue(spath + '/gamma', self._jumpGamma.text())

                if ModelsDB.isEnergyModelOn():
                    BoundaryService.updateWallHeatTransferInDB(db, self._bcid, self._heatTransferContent.data())

                if self._ui.contactAngleGroup.isVisible():
                    contactAngleModel = self._ui.contactAngleModel.currentData()
                    db.setValue(xpath + '/wallAdhesions/model', contactAngleModel.value)
                    if self._ui.contactAngleFormLayout.isRowVisible(self._ui.contactAngleLimit):
                        contactAngleLimit = self._ui.contactAngleLimit.currentData()
                        db.setValue(xpath + '/wallAdhesions/limit', contactAngleLimit.value)

                    if contactAngleModel == ContactAngleModel.CONSTANT:
                        for i in range(self._constantContactAngles.count()):
                            mid1, mid2, name1, name2, [ca] = self._constantContactAngles.row(i)
                            caxpath = f'{xpath}/wallAdhesions/wallAdhesion[mid="{mid1}"][mid="{mid2}"]'
                            db.setValue(caxpath + '/contactAngle', ca)
                    elif contactAngleModel == ContactAngleModel.DYNAMIC:
                        for i in range(self._dynamicContactAngles.count()):
                            mid1, mid2, name1, name2, [ca1, ca2, ca3, scale] = self._dynamicContactAngles.row(i)
                            caxpath = f'{xpath}/wallAdhesions/wallAdhesion[mid="{mid1}"][mid="{mid2}"]'
                            db.setValue(caxpath + '/contactAngle', ca1)
                            db.setValue(caxpath + '/advancingContactAngle', ca2)
                            db.setValue(caxpath + '/recedingContactAngle', ca3)
                            db.setValue(caxpath + '/characteristicVelocityScale', scale)

                if ModelsDB.isRadiationModelOn():
                    db.setValue(xpath + '/radiation/wallEmissivity', self._ui.wallEmissivity.text())

                if self._turbulenceGroup.isVisible():
                    db.setValue(xpath + '/turbulence/wallFunction', self._wallFunctionCombo.currentData())
                    # minOccurs=0 with default="auto": a project written before this
                    # leaf existed has no element, and setValue on a missing xpath
                    # raises LookupError -- which neither except arm below catches,
                    # so the whole wall save was rolled back with no message. The
                    # load side at _load() already tolerates the absence; this is
                    # the write side agreeing with it.
                    _twf = xpath + '/turbulence/thermalWallFunction'
                    _twfv = self._thermalWallFunctionCombo.currentData()
                    if db.exists(_twf):
                        db.setValue(_twf, _twfv, self.tr('Thermal Wall Function'))
                    elif _twfv != 'auto':
                        db.addElementFromString(
                            xpath + '/turbulence',
                            '<thermalWallFunction xmlns="https://foamflow.org">'
                            f'{_twfv}</thermalWallFunction>')
                    db.setValue(xpath + '/turbulence/Cmu', self._cmuEdit.text())
                    db.setValue(xpath + '/turbulence/kappa', self._kappaEdit.text())
                    db.setValue(xpath + '/turbulence/E', self._eEdit.text())
                    db.setValue(xpath + '/turbulence/roughnessFactor', self._roughnessFactorEdit.text())
                    # minOccurs=0 leaf: seed it before writing, like the other
                    # optional wall blocks.
                    _st = xpath + '/velocity/slipTurbulence'
                    if db.exists(_st):
                        db.setValue(_st, self._slipTurbulenceCombo.currentData(),
                                    self.tr('Slip-Wall Turbulence'))
                    elif self._slipTurbulenceCombo.currentData() != 'calculated':
                        db.addElementFromString(
                            xpath + '/velocity',
                            '<slipTurbulence xmlns="https://foamflow.org">'
                            f'{self._slipTurbulenceCombo.currentData()}'
                            '</slipTurbulence>')

                if self._structuralGroup.isVisible():
                    sx = self._xpath + '/structural'
                    if not db.exists(sx):
                        db.addElementFromString(
                            self._xpath,
                            '<structural xmlns="https://foamflow.org">'
                            '<constraint>clamped</constraint>'
                            '<traction>0 0 0</traction><pressure>0</pressure></structural>')
                    constraint = self._structuralConstraint.currentData()
                    db.setValue(sx + '/constraint', constraint)
                    if constraint == 'traction':
                        db.setValue(sx + '/traction', self._structuralTraction.text().strip() or '0 0 0')
                        db.setValue(sx + '/pressure', self._structuralPressure.text().strip() or '0')

                self._velocitySeedWidget.appendToWriter(db)

                if self._wallPressureGroup.isVisible():
                    wx = self._xpath + '/wall/pressureTreatment'
                    _treatment = (self._wallPressureTreatment.currentData()
                                  or 'fluxConsistent')
                    if not db.exists(wx):
                        # Created carrying its value: addElementFromString
                        # validates, and an empty element fails the enumeration
                        # facet, rolling the transaction back.
                        db.addElementFromString(
                            self._xpath + '/wall',
                            f'<pressureTreatment xmlns="https://foamflow.org">'
                            f'{_treatment}</pressureTreatment>')
                    else:
                        db.setValue(wx, _treatment)

                if self._patchInteractionWidget is not None:
                    BoundaryService.updatePatchInteractionInDB(db, self._bcid, self._patchInteractionWidget.updateData())

                self.accept()
        except ValueException as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))

    def _updateStructuralRows(self):
        is_traction = self._structuralConstraint.currentData() == 'traction'
        layout = self._structuralGroup.layout()
        layout.setRowVisible(self._structuralTraction, is_traction)
        layout.setRowVisible(self._structuralPressure, is_traction)

    def _connectSignalsSlots(self):
        self._wallMotionRadios.selectionChanged.connect(self._wallMotionChanged)
        self._ui.atmosphericWall.stateChanged.connect(self._atomospericWallToggled)
        self._ui.movingWallMotion.currentIndexChanged.connect(self._updateMovingWallParameters)
        self._shearConditionRadios.selectionChanged.connect(self._updateRoughnessEnabled)
        self._ui.contactAngleModel.currentIndexChanged.connect(self._contactAngleTypeChanged)
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        db = coredb.CoreDB()
        xpath = self._xpath + self.RELATIVE_XPATH

        self._wallMotionRadios.setCheckedData(WallMotion(db.getValue(xpath + '/velocity/wallMotion/type')))
        self._ui.atmosphericWall.setChecked(db.getBool(xpath + '/velocity/wallMotion/stationaryWall/atmosphericWall'))
        self._ui.movingWallMotion.setCurrentIndex(
            self._ui.movingWallMotion.findData(
                MovingWallMotion(db.getValue(xpath + '/velocity/wallMotion/movingWall/motion'))))
        self._shearConditionRadios.setCheckedData(ShearCondition(db.getValue(xpath + '/velocity/shearCondition')))
        self._ui.roughnessHeight.setText(db.getValue(xpath + '/velocity/wallRoughness/height'))
        self._ui.roughnessConstant.setText(db.getValue(xpath + '/velocity/wallRoughness/constant'))

        if self._rarefiedGroup.isVisible():
            mpath = xpath + '/velocity/maxwellSlip'
            if db.exists(mpath):
                self._slipAccommodationCoeff.setText(db.getValue(mpath + '/accommodationCoeff'))
                self._slipThermalCreep.setChecked(db.getBool(mpath + '/thermalCreep'))
                self._slipCurvature.setChecked(db.getBool(mpath + '/curvature'))
            spath = xpath + '/heatTransfer/smoluchowskiJump'
            if db.exists(spath):
                self._jumpAccommodationCoeff.setText(db.getValue(spath + '/accommodationCoeff'))
                self._jumpGamma.setText(db.getValue(spath + '/gamma'))

        if self._structuralGroup.isVisible():
            sx = self._xpath + '/structural'
            if db.exists(sx + '/constraint'):
                idx = self._structuralConstraint.findData(db.getValue(sx + '/constraint'))
                if idx >= 0:
                    self._structuralConstraint.setCurrentIndex(idx)
            if db.exists(sx + '/traction'):
                self._structuralTraction.setText(db.getValue(sx + '/traction'))
            if db.exists(sx + '/pressure'):
                self._structuralPressure.setText(db.getValue(sx + '/pressure'))
            self._updateStructuralRows()

        if self._wallPressureGroup.isVisible():
            treatment = ''
            if db.exists(xpath + '/wall/pressureTreatment'):
                treatment = db.getValue(xpath + '/wall/pressureTreatment') or ''
            if not treatment:
                # Fall back to the legacy boolean so a project saved before the
                # enum existed opens showing what it will actually write.
                try:
                    if db.exists(xpath + '/wall/fixedFluxExtrapolatedPressure') and \
                            db.getBool(xpath + '/wall/fixedFluxExtrapolatedPressure'):
                        treatment = 'extrapolated'
                except Exception:
                    treatment = ''
            idx = self._wallPressureTreatment.findData(treatment or 'fluxConsistent')
            if idx >= 0:
                self._wallPressureTreatment.setCurrentIndex(idx)

        self._ui.xVelocity.setText(db.getValue(xpath + '/velocity/translationalMovingWall/velocity/x'))
        self._ui.yVelocity.setText(db.getValue(xpath + '/velocity/translationalMovingWall/velocity/y'))
        self._ui.zVelocity.setText(db.getValue(xpath + '/velocity/translationalMovingWall/velocity/z'))
        _vc = xpath + '/velocity/translationalMovingWall/velocityCondition'
        _vcv = (db.getValue(_vc) or 'fixedValue') if db.exists(_vc) else 'fixedValue'
        self._translatingWallCondition.setCurrentIndex(
            max(0, self._translatingWallCondition.findData(_vcv)))
        self._ui.speed.setText(db.getValue(xpath + '/velocity/rotationalMovingWall/speed'))
        self._ui.rotationAxisOriginX.setText(db.getValue(xpath + '/velocity/rotationalMovingWall/rotationAxisOrigin/x'))
        self._ui.rotationAxisOriginY.setText(db.getValue(xpath + '/velocity/rotationalMovingWall/rotationAxisOrigin/y'))
        self._ui.rotationAxisOriginZ.setText(db.getValue(xpath + '/velocity/rotationalMovingWall/rotationAxisOrigin/z'))
        self._ui.rotationDirectionX.setText(
            db.getValue(xpath + '/velocity/rotationalMovingWall/rotationAxisDirection/x'))
        self._ui.rotationDirectionY.setText(
            db.getValue(xpath + '/velocity/rotationalMovingWall/rotationAxisDirection/y'))
        self._ui.rotationDirectionZ.setText(
            db.getValue(xpath + '/velocity/rotationalMovingWall/rotationAxisDirection/z'))

        _pnx = xpath + '/velocity/prescribedNormalVelocity'
        if db.exists(_pnx):
            from foamflow.base.xml_helper import Vector as _Vec
            self._pnAmplitude.setVector(_Vec(db.getValue(_pnx + '/amplitude/x'),
                                             db.getValue(_pnx + '/amplitude/y'),
                                             db.getValue(_pnx + '/amplitude/z')))
            self._pnFrequency.setText(db.getValue(_pnx + '/frequency'))
            self._pnRampDuration.setText(db.getValue(_pnx + '/rampDuration'))
            self._pnFixTangential.setChecked(db.getBool(_pnx + '/fixTangentialInflow'))

        if ModelsDB.isEnergyModelOn():
            self._heatTransferContent.load(xpath + '/heatTransfer')

        rname = BoundaryDB.getBoundaryRegion(self._bcid)
        secondaryMaterials = RegionDB.getSecondaryMaterials(rname) if ModelsDB.isMultiphaseModelOn() else None
        if secondaryMaterials:
            self._phases = len(secondaryMaterials) + 1
            self._loadContactAngles(rname, secondaryMaterials)
            self._setupContactAngleModelCombo()
            self._ui.contactAngleModel.setCurrentIndex(
                self._ui.contactAngleModel.findData(ContactAngleModel(db.getValue(xpath + '/wallAdhesions/model'))))

            if self._phases == 2:
                self._setupContactAngleLimitCombo()
                self._ui.contactAngleLimit.setCurrentIndex(
                    self._ui.contactAngleLimit.findData(ContactAngleLimit(db.getValue(xpath + '/wallAdhesions/limit'))))
        else:
            self._ui.contactAngleGroup.hide()

        if ModelsDB.isRadiationModelOn():
            self._ui.wallEmissivity.setText(db.getValue(xpath + '/radiation/wallEmissivity'))
            self._ui.radiativeFluxRelaxation.hide()
            self._ui.label_18.hide()
        else:
            self._ui.radiation.hide()

        if self._turbulenceGroup.isVisible():
            wf = db.getValue(xpath + '/turbulence/wallFunction') if db.exists(xpath + '/turbulence/wallFunction') else 'auto'
            cmu = db.getValue(xpath + '/turbulence/Cmu') if db.exists(xpath + '/turbulence/Cmu') else '0.09'
            kappa = db.getValue(xpath + '/turbulence/kappa') if db.exists(xpath + '/turbulence/kappa') else '0.41'
            E = db.getValue(xpath + '/turbulence/E') if db.exists(xpath + '/turbulence/E') else '9.8'
            rf = db.getValue(xpath + '/turbulence/roughnessFactor') if db.exists(xpath + '/turbulence/roughnessFactor') else '1.0'

            self._wallFunctionCombo.setCurrentIndex(self._wallFunctionCombo.findData(wf) if self._wallFunctionCombo.findData(wf) != -1 else 0)
            try:
                _twf = db.getValue(xpath + '/turbulence/thermalWallFunction')
            except LookupError:
                _twf = 'auto'
            _ti = self._thermalWallFunctionCombo.findData(_twf or 'auto')
            self._thermalWallFunctionCombo.setCurrentIndex(max(0, _ti))
            _st = xpath + '/velocity/slipTurbulence'
            _stv = (db.getValue(_st) or 'calculated') if db.exists(_st) else 'calculated'
            self._slipTurbulenceCombo.setCurrentIndex(
                max(0, self._slipTurbulenceCombo.findData(_stv)))
            self._cmuEdit.setText(cmu)
            self._kappaEdit.setText(kappa)
            self._eEdit.setText(E)
            self._roughnessFactorEdit.setText(rf)

        if self._patchInteractionWidget is not None:
            self._patchInteractionWidget.setData(BoundaryService.patchInteraction(self._bcid))

    def _loadContactAngles(self, rname, secondaryMaterials):
        def addAdhesionRows(mid1, mid2):
            db = coredb.CoreDB()
            xpath = f'{self._xpath}{self.RELATIVE_XPATH}/wallAdhesions/wallAdhesion[mid="{mid1}"][mid="{mid2}"]'
            self._constantContactAngles.addRow(mid1, mid2, materials[mid1], materials[mid2],
                                               [db.getValue(xpath + '/contactAngle')])
            self._dynamicContactAngles.addRow(mid1, mid2, materials[mid1], materials[mid2],
                                              [db.getValue(xpath + '/contactAngle'),
                                               db.getValue(xpath + '/advancingContactAngle'),
                                               db.getValue(xpath + '/recedingContactAngle'),
                                               db.getValue(xpath + '/characteristicVelocityScale')])

        self._constantContactAngles = ContactAnglesWidget(
            self._ui.contactAngleGroup, [self.tr('Constant Angle (degree)')], [self.tr('Constant Angle')])
        self._dynamicContactAngles = ContactAnglesWidget(self._ui.contactAngleGroup,
                                                         [self.tr('Equilibrium CA\n (deg)'),
                                                          self.tr('Advancing CA\n (deg)'),
                                                          self.tr('Receding CA\n (deg)'),
                                                          self.tr('Characteristic Velocity Scale\n (m/s)')],
                                                         [self.tr('Equilibrium CA'),
                                                          self.tr('Advancing CA'),
                                                          self.tr('Receding CA'),
                                                          self.tr('Characteristic Velocity Scale')])

        mid = RegionDB.getMaterial(rname)
        materials = {mid: MaterialDB.getName(mid)}

        count = len(secondaryMaterials)
        for i in range(count):
            materials[secondaryMaterials[i]] = MaterialDB.getName(secondaryMaterials[i])
            addAdhesionRows(mid, secondaryMaterials[i])

        for i in range(count):
            for j in range(i + 1, count):
                addAdhesionRows(secondaryMaterials[i], secondaryMaterials[j])

    def _setupContactAngleModelCombo(self):
        self._ui.contactAngleModel.addItem(self.tr('Disable'), ContactAngleModel.DISABLE)
        self._ui.contactAngleModel.addItem(self.tr('Constant'), ContactAngleModel.CONSTANT)
        self._ui.contactAngleModel.addItem(self.tr('Dynamic'), ContactAngleModel.DYNAMIC)

    def _setupContactAngleLimitCombo(self):
        self._ui.contactAngleLimit.addItem(self.tr('None'), ContactAngleLimit.NONE)
        self._ui.contactAngleLimit.addItem(self.tr('Gradient'), ContactAngleLimit.GRADIENT)
        self._ui.contactAngleLimit.addItem(self.tr('Zero Gradient'), ContactAngleLimit.ZERO_GRADIENT)
        self._ui.contactAngleLimit.addItem(self.tr('Alpha'), ContactAngleLimit.ALPHA)

    def _wallMotionChanged(self, motion):
        if motion == WallMotion.STATIONARY_WALL:
            self._ui.atmosphericWall.setEnabled(not GeneralDB.isCompressible() and not ModelsDB.isMultiphaseModelOn())
            self._ui.movingWallMotion.setEnabled(False)
            self._motionStackedWidget.setCurrentWidget(self._ui.widget_8)
        elif motion == WallMotion.MOVING_WALL:
            self._ui.noSlip.setChecked(True)
            self._ui.atmosphericWall.setEnabled(False)
            self._ui.movingWallMotion.setEnabled(True)
            self._motionStackedWidget.setCurrentWidget(self._ui.widget_9)

        self._updateShearConditionEnabled()
        self._updateRoughnessEnabled()

        self._updateMovingWallParameters()

    def _atomospericWallToggled(self, state):
        if state:
            self._ui.noSlip.setChecked(True)

        self._updateShearConditionEnabled()
        self._updateRoughnessEnabled()

    def _updateMovingWallParameters(self):
        if self._wallMotionRadios.checkedData() == WallMotion.MOVING_WALL:
            movingMotion = self._ui.movingWallMotion.currentData()
            self._ui.translationalMovingWall.setVisible(movingMotion == MovingWallMotion.TRANSLATIONAL_MOTION)
            self._ui.rotationalMovingWall.setVisible(movingMotion == MovingWallMotion.ROTATIONAL_MOTION)
            # Mesh motion and MRF-frame no-slip take no parameters of their own.
            self._prescribedNormalGroup.setVisible(
                movingMotion == MovingWallMotion.PRESCRIBED_NORMAL_VELOCITY)
        else:
            self._ui.translationalMovingWall.setVisible(False)
            self._ui.rotationalMovingWall.setVisible(False)
            self._prescribedNormalGroup.setVisible(False)

    def _updateShearConditionEnabled(self):
        self._ui.shearCondition.setEnabled(
            self._ui.stationaryWall.isChecked() and not self._ui.atmosphericWall.isChecked())

    def _updateRoughnessEnabled(self):
        self._ui.wallRoughness.setEnabled(
            not (self._ui.stationaryWall.isChecked() and self._ui.atmosphericWall.isChecked())
            and self._ui.noSlip.isChecked())

    def _contactAngleTypeChanged(self):
        contactAngleModel = self._ui.contactAngleModel.currentData()

        self._ui.contactAngleFormLayout.setRowVisible(
            self._ui.contactAngleLimit, contactAngleModel != ContactAngleModel.DISABLE and self._phases == 2)
        self._constantContactAngles.setVisible(contactAngleModel == ContactAngleModel.CONSTANT)
        self._dynamicContactAngles.setVisible(contactAngleModel == ContactAngleModel.DYNAMIC)

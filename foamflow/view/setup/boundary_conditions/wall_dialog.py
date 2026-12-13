#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QGridLayout, QLabel, QVBoxLayout, QRadioButton

from widgets.async_message_box import AsyncMessageBox
from widgets.enum_button_group import EnumButtonGroup

from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import boolToDBText  # noqa: F401 - kept for importers
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.boundary_db import BoundaryDB, ContactAngleModel, ContactAngleLimit
from foamflow.coredb.boundary_db import WallMotion, ShearCondition, MovingWallMotion
from foamflow.coredb.structural_db import StructuralDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.services.boundary.boundary_service import BoundaryService
# R2-fix5 GBCS: QCheckBox is imported locally inside __init__ (as _QCheckBox)
from foamflow.view.setup.boundary_conditions.thermal_extras_widget import ThermalExtrasWidget, WALL_LEAVES; from foamflow.openfoam.boundary_conditions import gbcs_thermal  # noqa: E702
from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .wall_dialog_ui import Ui_WallDialog
from .patch_interaction_widget import PatchInteractionWidget; from foamflow.commands.boundary import _bsteps, patch_interaction as _pi  # noqa: E702
from .wall_heat_transfer_content import WallHeatTransferContent


class ContactAnglesWidget(QWidget):
    def __init__(self, parent, labels, names, textColumns=()):
        super().__init__()
        self._rows = []
        self._textColumns = tuple(textColumns)  # MA-038: Function1 text instead of a number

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
        for index, v in enumerate(values):
            if index in self._textColumns:
                from PySide6.QtWidgets import QLineEdit
                e = QLineEdit(v)
            else:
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
                if j in self._textColumns:
                    if not editors[j].text().strip():
                        raise ValueError(f'{self._names[j]} must not be empty')
                    continue
                editors[j].validate(self._names[j])

def _setWallAdhesionLeaf(db, caxpath, name, value, default):
    """MA-038: optional wallAdhesion leaf; absent == default, created only for a non-default value
    (the rule's optional-leaf step, boundary.fields table ``wall``, in the caller's transaction)."""
    from foamflow.commands.boundary import wall as _wall
    _bsteps.apply_to_db(db, _wall.optional_leaf_steps(db, caxpath + '/' + name, value, default, name,
                                                      skip=()))



class WallDialog(ResizableDialog):
    # R2-fix5 GBCS MA-032 / MA-043: widgets for the wall-function coefficients
    _GBCS_WALL_CONTROLS = ('_omegaBlendedCheck', '_omegaBeta1Edit', '_kLowReCeps2Edit')

    RELATIVE_XPATH = '/wall'

    def preferredSize(self):
        from .bc_dialog_base import scrollPreferredSize
        return scrollPreferredSize(self, self._bodyScroll)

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
        self._bodyScroll = scroll

        self._bcid = bcid

        self._phases = 1

        self._wallMotionRadios = EnumButtonGroup()
        self._shearConditionRadios = EnumButtonGroup()

        self._constantContactAngles = None
        self._dynamicContactAngles = None
        self._gravitationalContactAngles = None  # MA-038
        self._temperatureContactAngles = None    # MA-038

        self._heatTransferContent = None
        self._patchInteractionWidget = None

        self._xpath = BoundaryDB.getXPath(bcid)

        self._wallMotionRadios.addEnumButton(self._ui.stationaryWall,   WallMotion.STATIONARY_WALL)
        self._wallMotionRadios.addEnumButton(self._ui.movingWall,       WallMotion.MOVING_WALL)

        self._gateAtmosphericWall()  # GG-647: v13 fluid/stackPlume; FF-0801: says why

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
        self._buildStepEShear()  # GAP-JOIN-1, GAP-V03-23

        # FF-P006 b9-9: both options are only accepted by v13 in some case
        # states, so they stay listed (disabled, with the reason as tooltip)
        # instead of writing a case foamRun aborts on.
        from foamflow.openfoam.v13.wall_bc_availability import (
            maxwellSlipAvailable, mrfNoSlipAvailable)
        self._maxwellSlipAvailable, _maxwellReason = maxwellSlipAvailable()
        if not self._maxwellSlipAvailable:
            self._maxwellSlipRadio.setToolTip(_maxwellReason)
        # GG-357 (approved): MRF no-slip stays selectable before any cell zone is
        # MRF, so the setup order does not matter. The dialog warns (inline, not
        # modal) and the case generator re-checks (mrfNoSlipFrameError).
        self._mrfNoSlipAvailable, self._mrfNoSlipReason = mrfNoSlipAvailable(
            BoundaryDB.getBoundaryRegion(bcid))

        if ModelsDB.isEnergyModelOn():
            self._ui.heatTransfer.setLayout(QVBoxLayout())
            self._heatTransferContent = WallHeatTransferContent(self._ui.heatTransfer)
            # R2-fix5 GBCS: BFS-004 / MA-035 / BFS-010 / BFS-011 optional v13 options
            self._thermalExtras = ThermalExtrasWidget(self._ui.heatTransfer, leaves=WALL_LEAVES)  # FA-RF3-4: no coupled/radiation/freestream extras on a wall
            self._ui.heatTransfer.layout().addWidget(self._thermalExtras)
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

        # MRF no-slip: the MRF cell zone whose frame the wall is stationary in.
        # v13 MRFPatchField needs it as MRFZoneName once the region has two or
        # more MRF zones ("MRFZoneName not specified"); with one zone it is
        # shown for information only (schema v63, FF-P006 b10-8).
        from PySide6.QtWidgets import QComboBox as _QComboBox
        from foamflow.openfoam.v13.wall_bc_availability import cellZoneNames, mrfZoneNames
        self._mrfZoneGroup = _QGroupBox(self.tr('MRF Frame'), self)
        self._mrfZoneGroup.setObjectName('mrfZoneGroup')
        _mz = _QFormLayout()
        self._mrfZoneGroup.setLayout(_mz)
        self._mrfZoneCombo = _QComboBox(self)
        self._mrfZoneCombo.setObjectName('mrfZone')
        self._mrfZoneNames = mrfZoneNames(BoundaryDB.getBoundaryRegion(bcid))
        # GG-357: every cell zone is listed (MRF ones first), so the wall can name
        # its rotor zone before that zone is made MRF.
        # The region-wide zone is listed only once it is MRF itself.
        from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
        _allZones = [z for z in cellZoneNames(BoundaryDB.getBoundaryRegion(bcid))
                     if z != CELL_ZONE_NAME_FOR_REGION]
        for _zone in self._mrfZoneNames:
            self._mrfZoneCombo.addItem(_zone, _zone)
        for _zone in _allZones:
            if _zone not in self._mrfZoneNames:
                self._mrfZoneCombo.addItem(self.tr('{0} (not MRF yet)').format(_zone), _zone)
        self._mrfZoneCombo.setEnabled(self._mrfZoneCombo.count() > 1)
        self._mrfZoneCombo.setToolTip(self.tr(
            'The rotating (MRF) cell zone this wall is stationary in. Needed when the '
            'region has more than one MRF cell zone; the zone must be MRF by the time '
            'the case is generated.'))
        _mz.addRow(self.tr('MRF Cell Zone:'), self._mrfZoneCombo)
        self._mrfFrameWarning = QLabel(self)
        self._mrfFrameWarning.setObjectName('mrfFrameWarning')
        self._mrfFrameWarning.setWordWrap(True)
        _mz.addRow(self._mrfFrameWarning)
        self._mrfZoneCombo.currentIndexChanged.connect(self._updateMrfFrameWarning)
        self._updateMrfFrameWarning()
        self._motionStackedWidget.parentWidget().layout().addWidget(self._mrfZoneGroup)
        self._mrfZoneGroup.setVisible(False)

        # Create a QGroupBox for turbulence settings
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox
        from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit

        self._turbulenceGroup = QGroupBox(self.tr('Turbulence Wall Functions'), self)
        t_layout = QFormLayout()
        self._turbulenceGroup.setLayout(t_layout)

        self._wallFunctionCombo = QComboBox(self)
        self._wallFunctionCombo.setObjectName('wallFunction')
        # FF-P006 b9-3 W2: this item used to read "Auto (Spalding, all y+)",
        # but auto is the MODEL's default (nut.py _constructWallFunctionByModel):
        # nutkWallFunction under k-epsilon, nutLowReWallFunction under kkLOmega,
        # extrapolated under single-phase LES, and Spalding only for the other
        # RAS models. Spalding itself is now its own item, so choosing it no
        # longer depends on the model.
        self._wallFunctionCombo.addItem(self.tr('Auto (turbulence model default)'), 'auto')
        self._wallFunctionCombo.setItemData(0, self.tr(
            'k-epsilon: nutkWallFunction (Spalding for realizable with enhanced '
            'wall treatment); kkLOmega: Low-Re; single-phase LES: extrapolated; '
            'other RAS models: Spalding.'), Qt.ToolTipRole)
        self._wallFunctionCombo.addItem(
            self.tr('Spalding, all y+ (nutUSpaldingWallFunction)'), 'spalding')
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
            self.tr('None / Extrapolated (zeroGradient)'), 'extrapolated'); _addRemnantItem(self)  # GG-456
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
        if gbcs_thermal.multiphase_euler(BoundaryDB.getBoundaryRegion(bcid)): self._thermalWallFunctionCombo.addItem(  # FA-RF3-3: multiphaseEuler only
            self.tr('Boiling (alphatBoilingWallFunction)'), 'boiling')
        self._thermalWallFunctionCombo.setToolTip(self.tr(
            "Turbulent thermal diffusivity at the wall. The standard form uses "
            "alpha_t = mu_t/Pr_t; the Jayatilleke form adds the P-function "
            "correction for the thermal sublayer and predicts different wall "
            "heat transfer at the same y+."))
        t_layout.addRow(self.tr('Thermal Wall Function'),
                        self._thermalWallFunctionCombo)

        # R2-fix5 GBCS MA-032 / MA-043: wall-function coefficients v13 reads and
        # the dialog did not offer. The defaults are v13's, and a default is not
        # written to the field file.
        self._omegaBlendedCheck = _QCheckBox(self)
        self._omegaBlendedCheck.setObjectName('omegaBlended')
        self._omegaBlendedCheck.setToolTip(self.tr(
            "omegaWallFunction `blended`: blend the viscous and log-layer omega "
            "instead of switching (v13 default: off; roomHeating, hydrofoil use on)."))
        t_layout.addRow(self.tr('Blended omega wall function'), self._omegaBlendedCheck)
        self._omegaBeta1Edit = BatchableFloatEdit('0.075')
        self._omegaBeta1Edit.setObjectName('omegaBeta1')
        self._omegaBeta1Edit.setToolTip(self.tr("omegaWallFunction beta1 (v13 default 0.075)."))
        t_layout.addRow(self.tr('omega beta1'), self._omegaBeta1Edit)
        self._kLowReCeps2Edit = BatchableFloatEdit('1.9')
        self._kLowReCeps2Edit.setObjectName('kLowReCeps2')
        self._kLowReCeps2Edit.setToolTip(self.tr("kLowReWallFunction Ceps2 (v13 default 1.9)."))
        t_layout.addRow(self.tr('kLowRe Ceps2'), self._kLowReCeps2Edit)

        # Only reachable once the wall is frictionless, which is why it lives
        # with the turbulence settings rather than with the shear condition:
        # it decides what the TURBULENCE fields say there, not what the
        # momentum condition is.
        self._slipTurbulenceCombo = QComboBox(self)
        self._slipTurbulenceCombo.setObjectName('slipTurbulence')
        self._slipTurbulenceCombo.addItem(
            self.tr('Calculated / extrapolated'), 'calculated')
        self._slipTurbulenceCombo.addItem(self.tr('Mirrored (slip)'), 'slip')
        # GG-185/GG-220: angledDuct's porosityWall is slip for U but keeps
        # kqR/epsilon/nutk wall functions (wall/applyTurbulenceWallFunctionOnSlip).
        self._slipTurbulenceCombo.addItem(self.tr('Wall functions (porous-zone wall)'), 'wallFunction')
        self._slipTurbulenceCombo.setToolTip(self.tr(
            "How the turbulence fields are written on a frictionless wall. "
            "Both extrapolate — for a scalar, `slip` is the mirror condition "
            "and equals a zero gradient — so this is how the case reads, not "
            "what it computes. Applies only when the shear condition is Slip."))
        t_layout.addRow(self.tr('Slip-Wall Turbulence'),
                        self._slipTurbulenceCombo)
        self._turbulenceFormLayout = t_layout  # FA-A05-7: row shown only for Slip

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
        # FA-RF-002: v13 has no roughnessFactor (nutURoughWallFunctionFvPatchScalarField.C:220-221)
        t_layout.labelForField(self._roughnessFactorEdit).hide(); self._roughnessFactorEdit.hide()  # noqa: E702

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
        # Inviscid gas: the curvature term is zero and v13 cannot evaluate it
        # (no momentum transport model -> no devTauCorrFlux), so the writer
        # writes it off; the saved choice is kept for a viscous model (b9-11).
        from foamflow.openfoam.v13.wall_bc_availability import regionIsInviscid
        if regionIsInviscid(BoundaryDB.getBoundaryRegion(bcid)):  # b10-8: mu 0 too
            self._slipCurvature.setEnabled(False)
            self._slipCurvature.setToolTip(self.tr(
                'Not applied for an inviscid gas: the curvature term is zero '
                'and the solver builds no viscous stress for it to read.'))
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
        # FA-A05-7: maxwellSlipU / smoluchowskiJumpT are compiled into
        # libshockFluid only (applications/modules/shockFluid/Make/files:11-12).
        self._rarefiedGroup.setVisible(GeneralDB.isCompressible()
                                       and self._maxwellSlipAvailable)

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
        # On a wall a blank seed writes (0 0 0), not the region velocity (u.py _constructMovingWallVelocity).
        from PySide6.QtWidgets import QLineEdit
        _seedEdit = self._velocitySeedWidget.findChild(QLineEdit, 'velocitySeed')
        _seedEdit.setPlaceholderText(self.tr('0 0 0'))
        _seedEdit.setToolTip(self.tr(
            'The velocity this wall starts from, as three components, for example '
            '"0 0 0". The condition recomputes the patch every step; this is only '
            'the starting value. Leave blank for "0 0 0".'))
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

        # D9 GAP-V03-2: adsorbing wall, one coefficient per specie, beside heat transfer.
        from .adsorption_widget import AdsorptionWidget
        self._adsorptionWidget = AdsorptionWidget(self._bcid, self._ui.dialogContents)
        if self._adsorptionWidget.on():
            _l = self._ui.verticalLayout_3
            _l.insertWidget(_l.indexOf(self._ui.heatTransfer) + 1, self._adsorptionWidget)
        else:
            self._adsorptionWidget.hide()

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
        """OK: one save through the rule ``boundary.fields`` table ``wall``
        (foamflow/commands/boundary/wall.py): the refusals in the dialog's order,
        then the table's steps with the embedded groups' (heat transfer, thermal
        extras, adsorption), the velocity seed's and the particle interaction's,
        applied in one transaction."""
        from foamflow.commands.boundary import wall as _wall
        values, labels = self._values(), self._labels()
        try:
            refused = (_wall.check_motion(values, labels) or _wall.check_roughness(values, labels)
                       or _wall.check_shear(values, labels))
            if refused is None:
                self._adsorptionWidget.validate()  # D9 GAP-V03-2
                if ModelsDB.isEnergyModelOn() and self._heatTransferContent is not None:
                    self._heatTransferContent.validate()
                refused = (_wall.check_contact(values, labels) or _wall.check_emissivity(values, labels)
                           or _wall.check_turbulence(values, labels))
            if refused is None and self._patchInteractionWidget is not None:
                self._patchInteractionWidget.validate()
            # GG-357: an MRF no-slip wall whose zone is not MRF yet is saved; the
            # inline warning says so and the case generator re-checks.
            refused = refused or _wall.check_prescribed(values, labels) or _wall.check_structural(values, labels)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return
        if refused is not None:
            await AsyncMessageBox().information(self, self.tr('Input Error'), refused[2])
            return

        try:
            db = coredb.CoreDB()
            after = (_pi.steps(self._bcid, self._patchInteractionWidget.updateData())
                     if self._patchInteractionWidget is not None else [])
            _bsteps.apply_now(_wall.dialog_steps(db, self._bcid, values, labels,
                                                 middle=[_bsteps.writer(self._embeddedGroups())],
                                                 seed=self._seedSteps(db), after=after))
        except (ValueException, DocumentInvalid) as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))
            return
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return
        self.accept()

    def _values(self) -> dict:
        """The wall table's values from the form: the parts the dialog shows
        (FF-0341: a group is asked ``not isHidden()``, the load's test, shown on screen or not)."""
        ui = self._ui
        motion = self._wallMotionRadios.checkedData()
        moving = ui.movingWallMotion.currentData()
        amplitude = [e.text() for e in (self._pnAmplitude._x, self._pnAmplitude._y, self._pnAmplitude._z)]
        values = {
            'wall_motion': motion.value, 'atmospheric_wall': ui.atmosphericWall.isChecked(),
            'moving_motion': getattr(moving, 'value', moving),
            'velocity_x': ui.xVelocity.text(), 'velocity_y': ui.yVelocity.text(), 'velocity_z': ui.zVelocity.text(),
            'velocity_condition': self._translatingWallCondition.currentData(), 'speed': ui.speed.text(),
            'origin_x': ui.rotationAxisOriginX.text(), 'origin_y': ui.rotationAxisOriginY.text(),
            'origin_z': ui.rotationAxisOriginZ.text(), 'direction_x': ui.rotationDirectionX.text(),
            'direction_y': ui.rotationDirectionY.text(), 'direction_z': ui.rotationDirectionZ.text(),
            'pn_amplitude_x': amplitude[0], 'pn_amplitude_y': amplitude[1], 'pn_amplitude_z': amplitude[2],
            'pn_frequency': self._pnFrequency.text(), 'pn_ramp_duration': self._pnRampDuration.text(),
            'pn_fix_tangential': self._pnFixTangential.isChecked(),
            'mrf_zone': self._mrfZoneValue(),  # FF-0421: an unlisted stored zone is kept
            'shear_condition': self._shearConditionRadios.checkedData().value,
            'normal_slip_value': self._normalSlipValue.text(), 'shear_stress_tau': self._shearStressTau.text(),
            'roughness_height': ui.roughnessHeight.text(), 'roughness_constant': ui.roughnessConstant.text(),
            'wall_emissivity': ui.wallEmissivity.text()}
        if not self._rarefiedGroup.isHidden():
            values.update({'slip_accommodation_coeff': self._slipAccommodationCoeff.text(),
                           'slip_thermal_creep': self._slipThermalCreep.isChecked(),
                           'slip_curvature': self._slipCurvature.isChecked(),
                           'jump_accommodation_coeff': self._jumpAccommodationCoeff.text(),
                           'jump_gamma': self._jumpGamma.text()})
        if not self._ui.contactAngleGroup.isHidden():
            values.update(self._contactValues())
        if not self._turbulenceGroup.isHidden():
            values.update({'wall_function': self._wallFunctionCombo.currentData(),
                           'thermal_wall_function': self._thermalWallFunctionCombo.currentData(),
                           'omega_blended': self._omegaBlendedCheck.isChecked(),
                           'omega_beta1': self._omegaBeta1Edit.text(), 'klowre_ceps2': self._kLowReCeps2Edit.text(),
                           'cmu': self._cmuEdit.text(), 'kappa': self._kappaEdit.text(), 'e': self._eEdit.text(),
                           'slip_turbulence': self._slipTurbulenceCombo.currentData()})
        if not self._structuralGroup.isHidden():
            values.update({'structural_constraint': self._structuralConstraint.currentData(),
                           'structural_traction': self._structuralTraction.text(),
                           'structural_pressure': self._structuralPressure.text()})
        if not self._wallPressureGroup.isHidden():
            values['pressure_treatment'] = self._wallPressureTreatment.currentData() or 'fluxConsistent'
        return values

    def _contactValues(self) -> dict:
        """The contact-angle model, its limit (when its row shows) and the chosen model's
        columns per material pair ``"mid1-mid2"``."""
        from foamflow.commands.boundary import wall as _wall
        model = self._ui.contactAngleModel.currentData()
        out = {'contact_angle_model': model.value}
        if self._ui.contactAngleFormLayout.isRowVisible(self._ui.contactAngleLimit):
            out['contact_angle_limit'] = self._ui.contactAngleLimit.currentData().value
        widget = {ContactAngleModel.CONSTANT: self._constantContactAngles,
                  ContactAngleModel.DYNAMIC: self._dynamicContactAngles,
                  ContactAngleModel.GRAVITATIONAL: self._gravitationalContactAngles,
                  ContactAngleModel.TEMPERATURE_DEPENDENT: self._temperatureContactAngles}.get(model)
        columns = _wall.CONTACT_COLUMNS.get(model.value, ())
        for field, _col, _default in columns:
            out[field] = {}
        for i in range(widget.count() if widget is not None else 0):
            mid1, mid2, _n1, _n2, texts = widget.row(i)
            for (field, _col, _default), text in zip(columns, texts):
                out[field][_wall.pair_key(mid1, mid2)] = text
        return out

    def _labels(self) -> dict:
        """The dialog's translated names for the rule's refusals and store notes."""
        tr = self.tr
        return {'velocity_x': tr('X-Velocity'), 'velocity_y': tr('Y-Velocity'), 'velocity_z': tr('Z-Velocity'),
                'speed': tr('Speed'), 'axis_x': tr('Rotation-Axis X'), 'axis_y': tr('Rotation-Axis Y'),
                'axis_z': tr('Rotation-Axis Z'), 'velocity_condition': tr('Velocity Condition'),
                'amplitude': tr('Amplitude'),
                'pn_frequency': tr('Prescribed Normal Velocity: Frequency (Hz)'),
                'pn_ramp_duration': tr('Prescribed Normal Velocity: Ramp Duration (s)'),
                'three_numbers': tr('Three numbers are needed: {0}'),
                'roughness_height': tr('Wall Roughness Height'), 'roughness_constant': tr('Wall Roughness Constant'),
                'low_re': tr('A Low-Re / Resolved wall has no roughness. Set the Wall Roughness '
                             'Height to 0 or choose a wall function.'),
                'constant_angle': tr('Constant Angle'), 'equilibrium': tr('Equilibrium CA'),
                'advancing': tr('Advancing CA'), 'receding': tr('Receding CA'),
                'velocity_scale': tr('Characteristic Velocity Scale'), 'g_theta': tr('gTheta'),
                'theta0': tr('theta0(T) Function1'), 'wall_emissivity': tr('Wall Emissivity'),
                'cmu': tr('Cμ'), 'kappa': tr('kappa'), 'e': tr('E'),
                'thermal_wall_function': tr('Thermal Wall Function'), 'slip_turbulence': tr('Slip-Wall Turbulence')}

    def _seedSteps(self, db) -> list:
        """The velocity seed's write, at its place in the save (after the structural part)."""
        return self._velocitySeedWidget.steps(db)

    def _setupContactAngleLimitCombo(self):
        self._ui.contactAngleLimit.addItem(self.tr('None'), ContactAngleLimit.NONE)
        self._ui.contactAngleLimit.addItem(self.tr('Gradient'), ContactAngleLimit.GRADIENT)
        self._ui.contactAngleLimit.addItem(self.tr('Zero Gradient'), ContactAngleLimit.ZERO_GRADIENT)
        self._ui.contactAngleLimit.addItem(self.tr('Alpha'), ContactAngleLimit.ALPHA)

    # The save, in the order of the rule's ``dialog_steps`` (wall.py):
    #   1. motion, shear condition (with the step-E vector), roughness;
    #   2. the rarefied-gas pair, when its group shows (``rarefied_steps``):
                    # maxwellSlip/smoluchowskiJump are minOccurs="0" in the
                    # schema, so create them on demand rather than assuming a
                    # pre-existing project already carries the elements.
    #   3. the embedded groups (``_embeddedGroups``, a dialog writer step):
    #      heat transfer, its thermal-baffle pair, thermal extras, adsorption;
    #   4. contact angles, wall emissivity, turbulence wall functions,
    #      structural constraint;
    #   5. the velocity seed (``_seedSteps``);
    #   6. the wall pressure treatment;
    #   7. the particle interaction (patch_interaction.steps).
    # A part the dialog does not show is not in ``_values`` and is not written
    # (FF-0341: ``not isHidden()``, as the load: the group's own state, on screen or not).

    def _atomospericWallToggled(self, state):
        if state:
            self._ui.noSlip.setChecked(True)

        self._updateShearConditionEnabled()
        self._updateRoughnessEnabled()

    def _embeddedGroups(self):
        """The groups the dialog embeds, saved between the wall table's parts (a dialog
        writer step of the save's transaction): heat transfer, thermal extras, adsorption."""

        class _Groups:
            def updateInDB(_groups, db):  # noqa: N805 - the writer step's protocol
                if ModelsDB.isEnergyModelOn():
                    _ht = self._heatTransferContent.data()
                    from .wall_heat_transfer_content import pairThermalBaffle, saveHeatTransfer  # FA-RF3-1
                    saveHeatTransfer(db, self._bcid, _ht)  # boundary.fields group wall_heat_transfer
                    pairThermalBaffle(db, self._bcid, _ht)
                    self._thermalExtras.save(db, BoundaryDB.getXPath(self._bcid))
                self._adsorptionWidget.save(db)  # D9 GAP-V03-2

        return _Groups()

    def _updateShearConditionEnabled(self):
        # A stationary wall chooses its shear; a mesh-moving wall may also be
        # slip (movingWallSlipVelocity, libfiniteVolume -- every solver has it);
        # every other moving wall is no-slip. Maxwell slip is a stationary-wall,
        # shockFluid-only condition (FF-P006 b9-9).
        stationary = self._ui.stationaryWall.isChecked()
        meshMotion = (not stationary
                      and self._ui.movingWallMotion.currentData() in (
                          MovingWallMotion.MESH_MOTION, MovingWallMotion.MRF_NO_SLIP))
        self._ui.shearCondition.setEnabled(
            (stationary and not self._ui.atmosphericWall.isChecked()) or meshMotion)
        self._maxwellSlipRadio.setEnabled(stationary and self._maxwellSlipAvailable)
        for _r in (self._fixedNormalSlipRadio, self._fixedShearStressRadio):
            _r.setEnabled(stationary)
        self._maxwellSlipRadio.setVisible(self._maxwellSlipAvailable)  # FA-A05-9: hide, not grey out
        if not stationary and not meshMotion:
            self._ui.noSlip.setChecked(True)
        elif any(r.isChecked() and not r.isEnabled() for r in (
                self._maxwellSlipRadio, self._fixedNormalSlipRadio, self._fixedShearStressRadio)):
            self._ui.noSlip.setChecked(True)

    def _wallMotionChanged(self, motion):
        if motion == WallMotion.STATIONARY_WALL:
            self._gateAtmosphericWall()  # GG-647: v13 fluid/stackPlume; FF-0801: says why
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
        self._updateVelocitySeedVisible()

    def _updateMovingWallParameters(self):
        if self._wallMotionRadios.checkedData() == WallMotion.MOVING_WALL:
            movingMotion = self._ui.movingWallMotion.currentData()
            self._ui.translationalMovingWall.setVisible(movingMotion == MovingWallMotion.TRANSLATIONAL_MOTION)
            self._ui.rotationalMovingWall.setVisible(movingMotion == MovingWallMotion.ROTATIONAL_MOTION)
            # Mesh motion and MRF-frame no-slip take no parameters of their own.
            self._prescribedNormalGroup.setVisible(
                movingMotion == MovingWallMotion.PRESCRIBED_NORMAL_VELOCITY)
            self._mrfZoneGroup.setVisible(movingMotion == MovingWallMotion.MRF_NO_SLIP)
            self._updateShearConditionEnabled()
            self._updateRoughnessEnabled()
        else:
            self._ui.translationalMovingWall.setVisible(False)
            self._ui.rotationalMovingWall.setVisible(False)
            self._prescribedNormalGroup.setVisible(False)
            self._mrfZoneGroup.setVisible(False)

    def _contactAngleTypeChanged(self):
        contactAngleModel = self._ui.contactAngleModel.currentData()

        # multiphaseEuler writes alphaContactAngle, which has no 'limit' key
        # (FF-P006 b9-9), so the limit row is a 2-phase VoF control only.
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        self._ui.contactAngleFormLayout.setRowVisible(
            self._ui.contactAngleLimit,
            contactAngleModel not in (ContactAngleModel.DISABLE, ContactAngleModel.INTERFACE_COMPRESSION) and self._phases == 2
            and not is_multiphase_euler(rname=BoundaryDB.getBoundaryRegion(self._bcid)))
        self._constantContactAngles.setVisible(contactAngleModel == ContactAngleModel.CONSTANT)
        self._dynamicContactAngles.setVisible(contactAngleModel == ContactAngleModel.DYNAMIC)
        self._gravitationalContactAngles.setVisible(contactAngleModel == ContactAngleModel.GRAVITATIONAL)
        self._temperatureContactAngles.setVisible(contactAngleModel == ContactAngleModel.TEMPERATURE_DEPENDENT)

    def _updateMrfFrameWarning(self):
        """GG-357: the non-blocking warning shown while the wall's MRF frame
        cannot be resolved yet; '' (hidden) once it can."""
        from foamflow.openfoam.v13.wall_bc_availability import mrfNoSlipFrameError
        reason = mrfNoSlipFrameError(BoundaryDB.getBoundaryRegion(self._bcid),
                                     self._mrfZoneCombo.currentData() or '')
        self._mrfFrameWarning.setText(
            self.tr('Warning: {0} The setting is saved; the case cannot be generated '
                    'until this is resolved.').format(reason[:1].upper() + reason[1:]) if reason else '')
        self._mrfFrameWarning.setVisible(bool(reason))

    def _updateVelocitySeedVisible(self, *_args):
        # Only the mesh-motion wall reads the seed value: movingWallVelocity
        # (movingWallVelocityFvPatchVectorField.C:42) or, with slip, movingWallSlipVelocity
        # (movingWallSlipVelocityFvPatchVectorField.C:61-64); the other wall types
        # write no starting value of their own.
        seed = getattr(self, '_velocitySeedWidget', None)
        if seed is not None:
            seed.setVisible(
                not self._ui.stationaryWall.isChecked()
                and self._ui.movingWallMotion.currentData() == MovingWallMotion.MESH_MOTION)

    def _setupContactAngleModelCombo(self):
        self._ui.contactAngleModel.addItem(self.tr('Disable'), ContactAngleModel.DISABLE)
        self._ui.contactAngleModel.addItem(self.tr('Constant'), ContactAngleModel.CONSTANT)
        self._ui.contactAngleModel.addItem(self.tr('Dynamic'), ContactAngleModel.DYNAMIC)
        if _vof2(self): self._ui.contactAngleModel.addItem(self.tr('Gravitational'), ContactAngleModel.GRAVITATIONAL)  # MA-038; FA-RF3-7
        if _vof2(self) and GeneralDB.isCompressible(): self._ui.contactAngleModel.addItem(self.tr('Temperature dependent'), ContactAngleModel.TEMPERATURE_DEPENDENT)  # MA-038; FA-RF3-7: T only on compressibleVoF
        _addInterfaceCompressionItem(self)  # GG-671

    def _updateSlipTurbulenceRow(self, *_):
        # FA-A05-7: the writer reads slipTurbulence only for a Slip wall
        # (boundary_condition.py), so the row is hidden for any other shear.
        self._turbulenceFormLayout.setRowVisible(
            self._slipTurbulenceCombo, self._ui.slip.isChecked())

    def _updateRoughnessEnabled(self):
        self._ui.wallRoughness.setEnabled(
            not (self._ui.stationaryWall.isChecked() and self._ui.atmosphericWall.isChecked())
            and self._ui.noSlip.isChecked())

    # The form's controls by the wall table's value (boundary.fields, table ``wall``):
    #   stationaryWall / movingWall -> wall_motion; atmosphericWall -> atmospheric_wall;
    #   movingWallMotion -> moving_motion; x/y/zVelocity -> velocity_x/y/z;
    #   translationalVelocityCondition -> velocity_condition; speed -> speed;
    #   rotationAxisOriginX/Y/Z, rotationDirectionX/Y/Z -> origin_*, direction_*;
    #   prescribedNormalAmplitude_x/y/z, Frequency, RampDuration, FixTangentialInflow
    #     -> pn_amplitude_*, pn_frequency, pn_ramp_duration, pn_fix_tangential;
    #   mrfZone -> mrf_zone; the shear radios -> shear_condition (+ the step-E vectors);
    #   roughnessHeight / roughnessConstant -> roughness_height / roughness_constant;
    #   wallFunction, thermalWallFunction, omegaBlended, omegaBeta1, kLowReCeps2,
    #     cmuEdit, kappaEdit, eEdit, slipTurbulence -> their snake_case names;
    #   slip/jump accommodation, thermal creep, curvature, gamma -> slip_* / jump_*;
    #   wallEmissivity -> wall_emissivity; pressureTreatment -> pressure_treatment;
    #   contactAngleModel / contactAngleLimit -> contact_angle_model / _limit, the
    #     angle editors -> the maps contact_angle, advancing_angle, ... by pair;
    #   structuralConstraint / Traction / Pressure -> structural_*. The rest: their groups.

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
        self._shearConditionRadios.selectionChanged.connect(self._updateVelocitySeedVisible)
        self._wallMotionRadios.selectionChanged.connect(self._updateVelocitySeedVisible)
        self._ui.movingWallMotion.currentIndexChanged.connect(self._updateVelocitySeedVisible)
        self._shearConditionRadios.selectionChanged.connect(self._updateSlipTurbulenceRow)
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
        _mrfZoneLeaf = xpath + '/velocity/wallMotion/movingWall/mrfZone'
        if db.exists(_mrfZoneLeaf):
            _zi = self._mrfZoneCombo.findData(db.getValue(_mrfZoneLeaf) or '')
            if _zi >= 0:
                self._mrfZoneCombo.setCurrentIndex(_zi)
        self._shearConditionRadios.setCheckedData(ShearCondition(db.getValue(xpath + '/velocity/shearCondition')))
        self._loadStepEShear(db, xpath)
        self._updateShearConditionEnabled()
        self._updateSlipTurbulenceRow()
        self._ui.roughnessHeight.setText(db.getValue(xpath + '/velocity/wallRoughness/height'))
        self._ui.roughnessConstant.setText(db.getValue(xpath + '/velocity/wallRoughness/constant'))

        if not self._rarefiedGroup.isHidden():  # FF-0151: not isVisible()
            mpath = xpath + '/velocity/maxwellSlip'
            if db.exists(mpath):
                self._slipAccommodationCoeff.setText(db.getValue(mpath + '/accommodationCoeff'))
                self._slipThermalCreep.setChecked(db.getBool(mpath + '/thermalCreep'))
                self._slipCurvature.setChecked(db.getBool(mpath + '/curvature'))
            spath = xpath + '/heatTransfer/smoluchowskiJump'
            if db.exists(spath):
                self._jumpAccommodationCoeff.setText(db.getValue(spath + '/accommodationCoeff'))
                self._jumpGamma.setText(db.getValue(spath + '/gamma'))

        if not self._structuralGroup.isHidden():  # FF-0151: not isVisible()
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

        if not self._wallPressureGroup.isHidden():  # FF-0011: not isVisible()
            treatment = ''  # FF-0011: `xpath` already ends in /wall
            if db.exists(xpath + '/pressureTreatment'):
                treatment = db.getValue(xpath + '/pressureTreatment') or ''
            if not treatment:
                # Fall back to the legacy boolean so a project saved before the
                # enum existed opens showing what it will actually write.
                try:
                    if db.exists(xpath + '/fixedFluxExtrapolatedPressure') and \
                            db.getBool(xpath + '/fixedFluxExtrapolatedPressure'):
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
        if db.exists(_pnx):  # literal reads keep the stored block's read-back addresses derivable (p7w2-tests)
            from foamflow.base.xml_helper import Vector as _Vec
            self._pnAmplitude.setVector(_Vec(db.getValue(_pnx + '/amplitude/x'), db.getValue(_pnx + '/amplitude/y'), db.getValue(_pnx + '/amplitude/z')))
            self._pnFrequency.setText(db.getValue(_pnx + '/frequency'))
            self._pnRampDuration.setText(db.getValue(_pnx + '/rampDuration'))
            self._pnFixTangential.setChecked(db.getBool(_pnx + '/fixTangentialInflow'))
        else:  # absent block: _accept's seed (P7w2-A3)
            _showPrescribedNormalSeed(self)

        if ModelsDB.isEnergyModelOn():
            self._heatTransferContent.load(xpath + '/heatTransfer')
            self._thermalExtras.load(db, BoundaryDB.getXPath(self._bcid))
        self._adsorptionWidget.load(db)  # D9 GAP-V03-2

        rname = BoundaryDB.getBoundaryRegion(self._bcid)
        secondaryMaterials = RegionDB.getSecondaryMaterials(rname) if ModelsDB.anyMultiphaseRegion() else None
        if secondaryMaterials:
            self._phases = len(secondaryMaterials) + 1
            self._loadContactAngles(rname, secondaryMaterials)
            self._setupContactAngleModelCombo()
            _cam = self._ui.contactAngleModel.findData(ContactAngleModel(db.getValue(xpath + '/wallAdhesions/model')))
            self._ui.contactAngleModel.setCurrentIndex(_cam if _cam >= 0 else self._ui.contactAngleModel.findData(ContactAngleModel.CONSTANT))  # FA-RF3-7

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

        if not self._turbulenceGroup.isHidden():  # FF-0151: not isVisible()
            wf = db.getValue(xpath + '/turbulence/wallFunction') if db.exists(xpath + '/turbulence/wallFunction') else 'auto'
            cmu = db.getValue(xpath + '/turbulence/Cmu') if db.exists(xpath + '/turbulence/Cmu') else '0.09'
            kappa = db.getValue(xpath + '/turbulence/kappa') if db.exists(xpath + '/turbulence/kappa') else '0.41'
            E = db.getValue(xpath + '/turbulence/E') if db.exists(xpath + '/turbulence/E') else '9.8'
            rf = db.getValue(xpath + '/turbulence/roughnessFactor') if db.exists(xpath + '/turbulence/roughnessFactor') else '1.0'

            self._wallFunctionCombo.setCurrentIndex(self._wallFunctionCombo.findData(wf) if self._wallFunctionCombo.findData(wf) != -1 else 0); _loadRemnant(self, db, xpath)  # GG-456
            try:
                _twf = db.getValue(xpath + '/turbulence/thermalWallFunction')
            except LookupError:
                _twf = 'auto'
            def _opt(leaf, default):
                _p = xpath + '/turbulence/' + leaf
                return (db.getValue(_p) or default) if db.exists(_p) else default
            self._omegaBlendedCheck.setChecked(_opt('omegaBlended', 'false') == 'true')
            self._omegaBeta1Edit.setText(_opt('omegaBeta1', '0.075')); _omegaRows(self)  # noqa: E702; FA-A37-5
            self._kLowReCeps2Edit.setText(_opt('kLowReCeps2', '1.9'))
            _ti = self._thermalWallFunctionCombo.findData(_twf or 'auto')
            self._thermalWallFunctionCombo.setCurrentIndex(max(0, _ti))
            _st = xpath + '/velocity/slipTurbulence'
            _stv = (db.getValue(_st) or 'calculated') if db.exists(_st) else 'calculated'
            if db.exists(xpath + '/applyTurbulenceWallFunctionOnSlip') and                     db.getBool(xpath + '/applyTurbulenceWallFunctionOnSlip'):
                _stv = 'wallFunction'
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
            # MA-038: gravitational (gTheta) and temperatureDependent (theta0 Function1) rows
            self._gravitationalContactAngles.addRow(
                mid1, mid2, materials[mid1], materials[mid2],
                [db.getValue(xpath + '/contactAngle'), db.getValue(xpath + '/advancingContactAngle'),
                 db.getValue(xpath + '/recedingContactAngle'),
                 db.getValue(xpath + '/gravitationalTheta') if db.exists(xpath + '/gravitationalTheta') else '0.1'])
            self._temperatureContactAngles.addRow(
                mid1, mid2, materials[mid1], materials[mid2],
                [db.getValue(xpath + '/temperatureTheta0') if db.exists(xpath + '/temperatureTheta0')
                 else 'constant 90'])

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

        self._gravitationalContactAngles = ContactAnglesWidget(
            self._ui.contactAngleGroup,
            [self.tr('Equilibrium CA (deg)'), self.tr('Advancing CA (deg)'),
             self.tr('Receding CA (deg)'), self.tr('gTheta (m/s2)')],
            [self.tr('Equilibrium CA'), self.tr('Advancing CA'), self.tr('Receding CA'), self.tr('gTheta')])
        self._temperatureContactAngles = ContactAnglesWidget(
            self._ui.contactAngleGroup, [self.tr('theta0(T) Function1 (deg)')],
            [self.tr('theta0(T) Function1')], textColumns=(0,))

        mid = RegionDB.getMaterial(rname)
        materials = {mid: MaterialDB.getName(mid)}

        count = len(secondaryMaterials)
        for i in range(count):
            materials[secondaryMaterials[i]] = MaterialDB.getName(secondaryMaterials[i])
            addAdhesionRows(mid, secondaryMaterials[i])

        for i in range(count):
            for j in range(i + 1, count):
                addAdhesionRows(secondaryMaterials[i], secondaryMaterials[j])


# P7w2-A3 (2026-10-23). prescribedNormalVelocity on a wall that has no block.
#
# The block is minOccurs=0 and no carrier holds it. `load` filled the editor
# only `if db.exists(...)`, so on every such wall Frequency and Ramp Duration
# stayed BLANK. `_accept` then created the block with its seed and overwrote
# the seed's frequency with the blank text, so the save refused
# "<xpath>/frequency must be a float". That message names an XML path, not a
# field the user can see. v13 cannot supply the value either:
# Function1s::Sine reads `frequency` with `dict.lookup` (Sine.C:41, no
# default), and the emitter (u.py, _constructPrescribedNormalVelocity) always
# writes it.
#
# Fix:
# - The loader shows the values `_accept` already seeds an absent block with
#   (this table must stay equal to the literal seed XML in `_accept`).
# - The writer validates each scalar under the field's own on-screen name
#   before writing it, so a cleared field is refused as that field.
PRESCRIBED_NORMAL_SEED = {
    'amplitude/x': '0', 'amplitude/y': '0', 'amplitude/z': '0',
    'frequency': '1', 'rampDuration': '0', 'fixTangentialInflow': 'false',
}


def _prescribedNormalValues(db, pnx: str) -> dict:
    """The block's stored leaves, or `_accept`'s seed when the block is absent."""
    if not db.exists(pnx):
        return dict(PRESCRIBED_NORMAL_SEED)
    return {k: db.getValue(pnx + '/' + k) for k in PRESCRIBED_NORMAL_SEED}


def _prescribedNormalText(edit, name: str) -> str:
    """`edit`'s text, refused under its on-screen `name` if it is not a number."""
    edit.validate(name)     # raises ValueError naming the field; _accept shows it
    return edit.text()


def _showPrescribedNormalSeed(dialog) -> None:
    """Show `_accept`'s seed for an absent block (P7w2-A3).

    `load` reads a STORED block through literal `db.getValue(_pnx + '/<leaf>')`
    calls, as it did before A3: routing those reads through
    `_prescribedNormalValues` hid the five read sites (amplitude x/y/z,
    frequency, rampDuration) from the static loader census, and three widgets
    lost their read-back address (p7w2-tests, 2026-10-24).
    """
    from foamflow.base.xml_helper import Vector as _Vec
    seed = PRESCRIBED_NORMAL_SEED
    dialog._pnAmplitude.setVector(_Vec(seed['amplitude/x'], seed['amplitude/y'], seed['amplitude/z']))
    dialog._pnFrequency.setText(seed['frequency'])
    dialog._pnRampDuration.setText(seed['rampDuration'])
    dialog._pnFixTangential.setChecked(seed['fixTangentialInflow'] == 'true')


def _addInterfaceCompressionItem(dialog):
    """GG-671: interfaceCompression (v13 src/finiteVolume/fields/fvPatchFields/
    derived/interfaceCompression; planingHullW3 hull) sets the wall alpha to
    pos0(internal - 0.5). A 2-phase VoF choice only: multiphaseEuler and
    N-phase VoF write alphaContactAngle and never read this model."""
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    if dialog._phases == 2 and not is_multiphase_euler(rname=_dialogRegion(dialog)):
        dialog._ui.contactAngleModel.addItem(
            dialog.tr('Interface compression (interfaceCompression)'),
            ContactAngleModel.INTERFACE_COMPRESSION)


# GG-456..459: v13 incompressibleFluid/impeller writes its nonCouple remnant
# walls with k/epsilon zeroGradient and nut `calculated`; the writers honour
# wall/forceZeroGradientTurbulence for that (boundary_condition.py
# _wallForcesZeroGradientTurbulence) but nothing set it. It is offered as a
# Wall Function choice that saves wallFunction auto + the switch.
_REMNANT = 'nonConformalRemnant'
_AFTER_REMNANT_LEAF = ('pressureTreatment', 'velocitySeed')  # XSD wall sequence order


def _addRemnantItem(dialog):
    dialog._wallFunctionCombo.addItem(
        dialog.tr('Non-conformal remnant (k/epsilon zeroGradient, nut calculated)'), _REMNANT)


def _saveWallFunction(dialog, db, xpath):
    """The wall function (the rule's ``wall_function_steps``): the remnant saves auto +
    forceZeroGradientTurbulence, created before the XSD's later wall leaves."""
    from foamflow.commands.boundary import wall as _wall
    _bsteps.apply_to_db(db, _wall.wall_function_steps(db, xpath, dialog._wallFunctionCombo.currentData()))


def _loadRemnant(dialog, db, xpath):
    leaf = xpath + '/forceZeroGradientTurbulence'
    if db.exists(leaf) and db.getBool(leaf):
        dialog._wallFunctionCombo.setCurrentIndex(dialog._wallFunctionCombo.findData(_REMNANT))


def _vof2(dialog):
    """FA-RF3-7: gravitational/temperatureDependent contact angles are alphaContactAngle-free
    2-phase VoF types (src/twoPhaseModels/twoPhaseMixture/VoF/gravitationalContactAngle,
    temperatureDependentContactAngle.C:54,79); N-phase VoF and multiphaseEuler read only
    theta0 and the dynamic keys of alphaContactAngle."""
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    return dialog._phases == 2 and not is_multiphase_euler(rname=_dialogRegion(dialog))


def _omegaRows(dialog):
    """FA-A37-5: blended and beta1 are omegaWallFunction keys
    (omegaWallFunctionFvPatchScalarField.C:215); omega.py writes the omega field only
    for k-omega SST and transitionSST, so the rows show only there."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModel
    on = TurbulenceModelsDB.getRASModel() in (TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST)
    lay = dialog._turbulenceGroup.layout()
    for w in (dialog._omegaBlendedCheck, dialog._omegaBeta1Edit):
        lay.setRowVisible(w, on)


# Step E (GAP-JOIN-1, GAP-V03-23): two further stationary-wall shear conditions beside
# Maxwell slip, each with its one vector. fixedNormalSlip (libfiniteVolume,
# fixedNormalSlipFvPatchField.C:53) and fixedShearStress (libmomentumTransportModels,
# fixedShearStressFvPatchVectorField.C:43) run under every fluid module.
def _buildStepEShear(self):
    from PySide6.QtWidgets import QFormLayout, QLineEdit
    parent = self._ui.noSlip.parentWidget()
    self._fixedNormalSlipRadio = QRadioButton(self.tr('Slip with a fixed normal velocity'), parent)
    self._fixedNormalSlipRadio.setObjectName('fixedNormalSlip')
    self._fixedNormalSlipRadio.setToolTip(self.tr(
        'The tangential velocity slips; the normal component is that of the given vector '
        '(fixedNormalSlip).'))
    self._fixedShearStressRadio = QRadioButton(self.tr('Fixed shear stress'), parent)
    self._fixedShearStressRadio.setObjectName('fixedShearStress')
    self._fixedShearStressRadio.setToolTip(self.tr(
        'The wall velocity follows from a given kinematic shear stress tau (fixedShearStress).'))
    layout = parent.layout()
    if layout is not None:
        layout.addWidget(self._fixedNormalSlipRadio)
        layout.addWidget(self._fixedShearStressRadio)
    self._shearConditionRadios.addEnumButton(self._fixedNormalSlipRadio, ShearCondition.FIXED_NORMAL_SLIP)
    self._shearConditionRadios.addEnumButton(self._fixedShearStressRadio, ShearCondition.FIXED_SHEAR_STRESS)
    # The vector rows sit in the Shear Condition group under the radios they belong to.
    self._shearCoeffsGroup = QWidget(parent)
    form = QFormLayout(self._shearCoeffsGroup)
    form.setContentsMargins(0, 0, 0, 0)
    self._normalSlipValue = QLineEdit('0 0 0')
    self._normalSlipValue.setObjectName('normalSlipValue')
    self._shearStressTau = QLineEdit('0 0 0')
    self._shearStressTau.setObjectName('shearStressTau')
    form.addRow(self.tr('Normal velocity vector (x y z) [m/s]'), self._normalSlipValue)
    form.addRow(self.tr('Kinematic shear stress tau (x y z) [m2/s2]'), self._shearStressTau)
    self._shearCoeffsForm = form
    if layout is not None:
        layout.addWidget(self._shearCoeffsGroup)
    self._shearConditionRadios.selectionChanged.connect(self._syncStepEShear)
    self._syncStepEShear()


def _syncStepEShear(self, *_):
    normal = self._fixedNormalSlipRadio.isChecked()
    tau = self._fixedShearStressRadio.isChecked()
    self._shearCoeffsForm.setRowVisible(self._normalSlipValue, normal)
    self._shearCoeffsForm.setRowVisible(self._shearStressTau, tau)
    self._shearCoeffsGroup.setVisible(normal or tau)


def _stepEShearVector(self, edit):
    try:
        vec = [float(c) for c in edit.text().split()]
    except ValueError:
        vec = []
    if len(vec) != 3:
        raise ValueError(self.tr('Three numbers are needed: {0}').format(edit.text()))
    return ' '.join(edit.text().split())


def _validateStepEShear(self):
    if self._fixedNormalSlipRadio.isChecked():
        self._stepEShearVector(self._normalSlipValue)
    elif self._fixedShearStressRadio.isChecked():
        self._stepEShearVector(self._shearStressTau)


def _saveStepEShear(self, db, xpath):
    """The step-E vector of the chosen shear (the rule's ``shear_coeff_steps``)."""
    from foamflow.commands.boundary import wall as _wall
    values = {'shear_condition': self._shearConditionRadios.checkedData().value,
              'normal_slip_value': self._normalSlipValue.text(), 'shear_stress_tau': self._shearStressTau.text()}
    _bsteps.apply_to_db(db, _wall.shear_coeff_steps(db, xpath, values, {'three_numbers': self.tr(
        'Three numbers are needed: {0}')}))


def _loadStepEShear(self, db, xpath):
    base = xpath + '/velocity/shearCoeffs/'
    for leaf, edit in (('normalSlipValue', self._normalSlipValue), ('tau', self._shearStressTau)):
        if db.exists(base + leaf):
            edit.setText(db.getValue(base + leaf) or '0 0 0')
    self._syncStepEShear()


WallDialog._buildStepEShear = _buildStepEShear
WallDialog._syncStepEShear = _syncStepEShear
WallDialog._stepEShearVector = _stepEShearVector
WallDialog._validateStepEShear = _validateStepEShear
WallDialog._saveStepEShear = _saveStepEShear
WallDialog._loadStepEShear = _loadStepEShear


# FF-0421: a stored MRF zone the combo does not list (a zone renamed or gone
# from the mesh, or the combo empty) is kept on OK unless the user picks
# another entry; before, the combo's first entry (or '') replaced it.
_load_listed_zone_only = WallDialog._load


def _loadKeepingUnlistedZone(self):
    _load_listed_zone_only(self)
    db = coredb.CoreDB()
    leaf = self._xpath + self.RELATIVE_XPATH + '/velocity/wallMotion/movingWall/mrfZone'
    stored = (db.getValue(leaf) or '') if db.exists(leaf) else ''
    unlisted = bool(stored) and self._mrfZoneCombo.findData(stored) < 0
    self._mrfUnlisted = (stored, self._mrfZoneCombo.currentIndex()) if unlisted else None


def _mrfZoneValue(self):
    kept = getattr(self, '_mrfUnlisted', None)
    if kept is not None and self._mrfZoneCombo.currentIndex() == kept[1]:
        return kept[0]
    return self._mrfZoneCombo.currentData() or ''


WallDialog._load = _loadKeepingUnlistedZone
WallDialog._mrfZoneValue = _mrfZoneValue


# FF-0424: the wall pressure treatment is stored only when the person chose it.
# The load records what the combo shows (the stored value, the legacy boolean's
# 'extrapolated', or the default 'fluxConsistent'); an OK that leaves it there
# gives the command no pressure_treatment, so nothing is written and the case
# writer's own default (identical output) or the stored value stands.
_load_without_shown_treatment = WallDialog._load
_values_with_untouched_treatment = WallDialog._values


def _loadRecordingTreatment(self):
    _load_without_shown_treatment(self)
    self._shownPressureTreatment = self._wallPressureTreatment.currentData()


def _valuesChosenTreatmentOnly(self) -> dict:
    values = _values_with_untouched_treatment(self)
    shown = getattr(self, '_shownPressureTreatment', None)
    if shown is not None and values.get('pressure_treatment') == shown:
        del values['pressure_treatment']
    return values


WallDialog._load = _loadRecordingTreatment
WallDialog._values = _valuesChosenTreatmentOnly


# FF-0459 (owner's yes 2026-11-19): one code path. The OK runs the dialog's own
# checks and texts (as before), then calls boundary.wall.set, the operation an
# API client calls, with the wall table's values and the embedded groups'
# values: one command transaction, everything or nothing
# (commands/boundary/wall_whole.py). The OK before this stays as
# ``_acceptByWindowSave`` (the drafts proof replays both).
_acceptByWindowSave = WallDialog._accept


def _heatTransferValues(content, data) -> dict:
    """The heat transfer group's values (fields group wall_heat_transfer) of the
    content's ``data()`` (the WallHeatTransfer it saved before)."""
    from foamflow.coredb.boundary_db import WallHeatTransferMode as M
    mode = data.mode
    out = {'mode': mode.value}
    if mode in (M.CONSTANT_TEMPERATURE, M.SMOLUCHOWSKI_JUMP):
        out['temperature'] = data.temperature
    elif mode == M.TEMPERATURE_DISTRIBUTION:
        df = data.temperatureDistribution
        out['temperature_distribution'] = None if df is None else df.values.tolist()
        out['temperature_distribution_name'] = str(content._temperatureDistributionName)
    elif mode == M.CONSTANT_HEAT_FLUX:
        out['heat_flux'] = data.heatFlux
    elif mode == M.CONVECTION:
        out.update({'heat_transfer_coefficient': data.heatTransferCoefficient,
                    'free_stream_temperature': data.freeStreamTemperature,
                    'external_emissivity': data.externalEmissivity,
                    'wall_layers_on': not data.wallLayers.disabled,
                    'wall_layers': [[layer.thickness, layer.thermalConductivity]
                                    for layer in (data.wallLayers.layers or [])]})  # FF-0832
    elif mode == M.EXTERNAL_COUPLED:
        out.update({'comms_dir': data.commsDir, 'coupling_file': data.couplingFile,
                    'init_by_external': data.initByExternal, 'temperature': data.temperature})
    elif mode == M.THERMAL_BAFFLE_1D:
        baffle = dict(data._baffle)
        out.update({'temperature': data.temperature, 'baffle_role': baffle.pop('role', 'master'),
                    'baffle_pair': data._bafflePair or 0, **{'baffle_' + k: v for k, v in baffle.items()}})
    elif mode == M.TEMPERATURE_PROFILE:
        p = data._profile
        flat = p['values'].split()
        out.update({'profile_origin': p['origin'], 'profile_direction': p['direction'].split(),
                    'profile_rows': [[flat[i], flat[i + 1]] for i in range(0, len(flat) - 1, 2)]})
    return out


def _wallGroups(self) -> dict:
    """The embedded groups' values, for the parts the dialog saved before: heat
    transfer and thermal extras with the energy model, the adsorption where it is
    offered, the velocity seed, the particle interaction where its widget shows.
    The content's ``data()`` refusal (ValueError, its own text) raises here."""
    groups = {}
    if ModelsDB.isEnergyModelOn() and self._heatTransferContent is not None:
        groups['wall_heat_transfer'] = _heatTransferValues(self._heatTransferContent, self._heatTransferContent.data())
        groups['thermal_extras'] = self._thermalExtras.values()
    ads = self._adsorptionWidget
    if ads._on:
        on = ads.isChecked()
        groups['adsorption'] = {'on': on, 'property': ads._property.currentData(),
                                'coefficients': {mid: e.text() for mid, e in ads._edits.items()} if on else {}}
    groups['velocity_seed'] = {'velocity_seed': self._velocitySeedWidget._seed.text()}
    if self._patchInteractionWidget is not None:
        from foamflow.base.boundary.boundary import PatchInteractionType
        w = self._patchInteractionWidget
        kind = w._typeRadios.checkedData()
        groups['patch_interaction'] = {'type': kind.value}
        if kind == PatchInteractionType.REFLECT:
            groups['patch_interaction'].update({'normal': w._ui.normal.text(), 'tangential': w._ui.tangential.text()})
    return groups


@qasync.asyncSlot()
async def _acceptByOperation(self):
    from foamflow.commands.boundary import wall as _wall
    from . import one_path
    values, labels = self._values(), self._labels()
    try:
        refused = (_wall.check_motion(values, labels) or _wall.check_roughness(values, labels)
                   or _wall.check_shear(values, labels))
        if refused is None:
            self._adsorptionWidget.validate()  # D9 GAP-V03-2
            if ModelsDB.isEnergyModelOn() and self._heatTransferContent is not None:
                self._heatTransferContent.validate()
            refused = (_wall.check_contact(values, labels) or _wall.check_emissivity(values, labels)
                       or _wall.check_turbulence(values, labels))
        if refused is None and self._patchInteractionWidget is not None:
            self._patchInteractionWidget.validate()
        refused = refused or _wall.check_prescribed(values, labels) or _wall.check_structural(values, labels)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return
    if refused is not None:
        await AsyncMessageBox().information(self, self.tr('Input Error'), refused[2])
        return

    try:
        groups = _wallGroups(self)
        one_path.call('boundary.wall.set', {'bcid': int(self._bcid), 'values': values, 'groups': groups})
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return
    self.accept()


WallDialog._accept = WallDialog._acceptByOperation = _acceptByOperation


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: what OpenFOAM 13 reads with no default starts blank. old -> new:
# - the accommodation coefficients' first text 0.85 -> blank (maxwellSlipU C:47,
#   smoluchowskiJumpT C:47; the load shows the stored value);
# - the prescribed normal velocity's seed amplitude (0 0 0) and frequency 1 -> blank (Sine.C:39,41;
#   rampDuration 0 = no ramp, kept);
# - a contact-angle row whose gTheta / temperature-dependent theta0 is not stored shows blank, not
#   0.1 / constant 90 (gravitationalContactAngle.C:47, temperatureDependentContactAngle.C:55).
# The OK shows the warnings the operation answers (boundary.wall.set ``warnings``).
PRESCRIBED_NORMAL_SEED.update({'amplitude/x': '', 'amplitude/y': '', 'amplitude/z': '', 'frequency': ''})
_WallDialog_init_before_v13 = WallDialog.__init__


def _WallDialog_init_v13(self, *args, **kwargs):
    _WallDialog_init_before_v13(self, *args, **kwargs)
    for edit in (getattr(self, '_slipAccommodationCoeff', None), getattr(self, '_jumpAccommodationCoeff', None)):
        if edit is not None and edit.text() == '0.85' and not _rarefiedStored(self):
            edit.setText('')


def _rarefiedStored(dialog) -> bool:
    db = coredb.CoreDB()
    x = dialog._xpath + dialog.RELATIVE_XPATH
    return db.exists(x + '/velocity/maxwellSlip') or db.exists(x + '/heatTransfer/smoluchowskiJump')


_WallDialog_init_v13.__wrapped__ = _WallDialog_init_before_v13
WallDialog.__init__ = _WallDialog_init_v13
_loadContactAngles_before_v13 = WallDialog._loadContactAngles


def _loadContactAnglesBlankUnstored(self, rname, secondaryMaterials):
    _loadContactAngles_before_v13(self, rname, secondaryMaterials)
    db = coredb.CoreDB()
    base = f'{self._xpath}{self.RELATIVE_XPATH}/wallAdhesions/wallAdhesion'
    for widget, column, leaf in ((getattr(self, '_gravitationalContactAngles', None), 3, 'gravitationalTheta'),
                                 (getattr(self, '_temperatureContactAngles', None), 0, 'temperatureTheta0')):
        for mid1, mid2, _n1, _n2, editors in (widget._rows if widget is not None else ()):
            if not db.exists(f'{base}[mid="{mid1}"][mid="{mid2}"]/{leaf}'):
                editors[column].setText('')


_loadContactAnglesBlankUnstored.__wrapped__ = _loadContactAngles_before_v13
WallDialog._loadContactAngles = _loadContactAnglesBlankUnstored
from foamflow.view.setup.boundary_conditions import one_operation as _one_op  # noqa: E402
WallDialog._accept = _one_op.with_warnings(WallDialog._accept)


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The OK's own checks (wall.check_*, the embedded widgets' validate) show their texts in the one form
# of a number refusal, as boundary.wall.set answers them (one_operation.RewordingMessageBox).
AsyncMessageBox = _one_op.RewordingMessageBox


def _gateAtmosphericWall(self):
    """FF-0801: a greyed-out Atmospheric Wall says why and what enables it."""
    multiphase = ModelsDB.anyMultiphaseRegion()
    self._ui.atmosphericWall.setEnabled(not multiphase)
    self._ui.atmosphericWall.setToolTip(self.tr(
        'The atmospheric wall is offered on single-phase cases only (as in the OpenFOAM-13 '
        'fluid/stackPlume tutorial). Turn the multiphase model off (Setup > Models) to use it.')
        if multiphase else '')


WallDialog._gateAtmosphericWall = _gateAtmosphericWall

# MRMP lane C: the region of the dialog's boundary (None: the case command, for a dialog without a boundary)
def _dialogRegion(dialog):
    bcid = getattr(dialog, '_bcid', None)
    return BoundaryDB.getBoundaryRegion(bcid) if bcid is not None else None


# MRMP lane C: the Atmospheric Wall gate asks the boundary's region (v13 reads atmBoundaryLayer per region:
# a single-phase region of a case whose other region runs a multiphase model is offered it). A dialog without
# a boundary falls back to "any region" (the FF-0801 gate above, kept for its citation).
def _gateAtmosphericWallRegion(self):
    rname = _dialogRegion(self)
    if rname is None:
        return _gateAtmosphericWall(self)
    multiphase = RegionDB.isMultiphaseRegion(rname)
    self._ui.atmosphericWall.setEnabled(not multiphase)
    self._ui.atmosphericWall.setToolTip(self.tr(
        'The atmospheric wall is offered on single-phase regions only (as in the OpenFOAM-13 '
        'fluid/stackPlume tutorial). Turn the multiphase model of region "{}" off (Setup > Models) to use it.'
    ).format(rname) if multiphase else '')


WallDialog._gateAtmosphericWall = _gateAtmosphericWallRegion


# ---- FF-0769 (lane B): the Structural Constraint group asks the wall's region ------------------------------------
# In a multi-region case a solid region runs solid or solidDisplacement per region (regionSolvers.C:118,155), so
# the group is shown when the wall's region is structural (StructuralDB.isStructuralRegion; a single region asks the
# case as before) and the Wall Pressure group hides there. The constraint items are the ones boundary.wall.set
# takes (commands/boundary/wall.STRUCTURAL); a plain wall defaults to Clamped, a thermo-coupled wall or region
# interface to Free (structural_constraint_group.DEFAULTS_NOTE, shown under the combo). Appended so no cited line
# moves.
_load_before_ff0769 = WallDialog._load


def _ff0769_structural_wall(self):
    """boundary.wall.set's rule (commands/boundary/wall.structural_on, asked for the wall's region)."""
    from foamflow.commands.boundary import wall as _wallcmd
    return bool(_wallcmd.structural_on(_dialogRegion(self)))


def _ff0769_offer_wall_constraints(self):
    from foamflow.commands.boundary import wall as _wallcmd
    from .structural_constraint_group import _LABELS
    combo = self._structuralConstraint
    for value in getattr(_wallcmd, 'STRUCTURAL', ()):
        if value in _LABELS and combo.findData(value) < 0:
            combo.addItem(self.tr(_LABELS[value]), value)
    if getattr(self, '_structuralNote', None) is None:
        from PySide6.QtWidgets import QLabel
        from .structural_constraint_group import DEFAULTS_NOTE
        self._structuralNote = QLabel(self.tr(DEFAULTS_NOTE), self._structuralGroup)
        self._structuralNote.setObjectName('structuralConstraintNote')
        self._structuralNote.setWordWrap(True)
        self._structuralGroup.layout().addRow(self._structuralNote)
    if 'hydrostatic' in getattr(_wallcmd, 'STRUCTURAL', ()) and getattr(self, '_structuralHydrostatic', None) is None:
        from .structural_constraint_group import add_hydrostatic_rows
        self._structuralHydrostatic, self._structuralHydrostaticNote = add_hydrostatic_rows(
            self._structuralGroup, self._structuralGroup.layout())
        self._structuralConstraint.currentIndexChanged.connect(lambda *_: self._ff0769HydrostaticRows())
        self._ff0769HydrostaticRows()


def _ff0769_load(self):
    try:
        structural = self._structuralWall()
        self._offerWallConstraints()
        self._structuralGroup.setVisible(structural)
        self._wallPressureGroup.setVisible(not structural)
    except Exception:                                    # noqa: BLE001 - no case: the groups as built
        import logging; logging.getLogger(__name__).debug("FF-0769 structural wall gate skipped", exc_info=True)
    result = _load_before_ff0769(self)
    try:
        _ff0769_load_hydrostatic(self)
    except Exception:                                    # noqa: BLE001 - no case: the rows as built
        import logging; logging.getLogger(__name__).debug("FF-0769 hydrostatic load skipped", exc_info=True)
    return result


def _ff0769_hydrostatic_rows(self):
    rows = getattr(self, '_structuralHydrostatic', None)
    if rows is None:
        return
    from .structural_constraint_group import show_hydrostatic_rows
    show_hydrostatic_rows(self._structuralGroup.layout(), rows, self._structuralHydrostaticNote,
                          self._structuralConstraint.currentData() == 'hydrostatic')


_values_before_ff0769 = WallDialog._values


def _ff0769_values(self) -> dict:
    """boundary.wall.set's structural_* fields, plus the three hydrostaticDisplacement values when chosen."""
    values = _values_before_ff0769(self)
    rows = getattr(self, '_structuralHydrostatic', None)
    if rows is not None and not self._structuralGroup.isHidden()             and self._structuralConstraint.currentData() == 'hydrostatic':
        values.update({f'structural_{key}': edit.text() for key, edit in rows.items()})
    return values


def _ff0769_load_hydrostatic(self):
    rows = getattr(self, '_structuralHydrostatic', None)
    if rows is None or self._structuralGroup.isHidden():
        return
    from foamflow.coredb import coredb
    from .structural_constraint_group import point_text
    db = coredb.CoreDB()
    sx = self._xpath + '/structural'
    for key, leaf in (('rho_liquid', 'rhoLiquid'), ('liquid_surface_pressure', 'liquidSurfacePressure'),
                      ('liquid_surface_point', 'liquidSurfacePoint')):   # the point is a text "x y z"
        if db.exists(f'{sx}/{leaf}'):
            rows[key].setText(point_text(db.getValue(f'{sx}/{leaf}')))
    self._ff0769HydrostaticRows()


WallDialog._ff0769HydrostaticRows = _ff0769_hydrostatic_rows
WallDialog._values = _ff0769_values
WallDialog._structuralWall = _ff0769_structural_wall
WallDialog._offerWallConstraints = _ff0769_offer_wall_constraints
WallDialog._load = _ff0769_load


# ------------------------------------------------- HO3 wave 2 (plan part 3, G6; module tail)
# A rotating wall that touches an MRF or rotating moving zone is offered "use the zone's axis and
# speed": a row at the top of the rotating-wall group with the zones and a button. The button fills
# the origin, direction and (when the zone has one constant speed) the speed fields; the person
# saves them through the dialog's own Save. Nothing is written by the offer itself.
import logging as _logging  # noqa: E402 - module tail

logger = _logging.getLogger(__name__)
_WallDialog_init_noZoneOffer = WallDialog.__init__


def _WallDialog_init(self, parent, bcid):
    _WallDialog_init_noZoneOffer(self, parent, bcid)
    try:
        _addZoneOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        logger.warning('rotating-zone offer not built', exc_info=True)


def _addZoneOffer(self):
    from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton
    from foamflow.base.boundary import zone_links
    offers = zone_links.wallZoneOffers(self._bcid)
    self._zoneOffers = offers
    if not offers:
        return
    row = QWidget(self._ui.rotationalMovingWall)
    row.setObjectName('zoneOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(QLabel(self.tr('Rotating zone'), row))
    combo = QComboBox(row)
    combo.setObjectName('zoneOfferZone')
    for o in offers:
        text = o['label'] if o['touch'] else self.tr('{0} (touch not checked)').format(o['label'])
        combo.addItem(text)
    button = QPushButton(self.tr("Use zone's axis and speed"), row)
    button.setObjectName('applyZoneOffer')
    button.setToolTip(self.tr("Fill the axis origin, direction and speed from the zone. Save stores them; "
                              "a time-varying zone speed is not copied."))
    button.clicked.connect(lambda: _applyZoneOffer(self, combo.currentIndex()))
    layout.addWidget(combo, 1)
    layout.addWidget(button)
    self._ui.verticalLayout_2.insertWidget(0, row)
    self._ui.zoneOfferZone = combo
    self._ui.applyZoneOffer = button


def _applyZoneOffer(self, index):
    offers = getattr(self, '_zoneOffers', None) or []
    if not 0 <= index < len(offers):
        return
    o = offers[index]
    ui = self._ui
    for w, v in zip((ui.rotationAxisOriginX, ui.rotationAxisOriginY, ui.rotationAxisOriginZ), o['origin']):
        w.setText(v)
    for w, v in zip((ui.rotationDirectionX, ui.rotationDirectionY, ui.rotationDirectionZ), o['axis']):
        w.setText(v)
    if o['speed'] is not None:
        ui.speed.setText(o['speed'])


_WallDialog_init.__wrapped__ = _WallDialog_init_noZoneOffer
WallDialog.__init__ = _WallDialog_init


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# A wall that is a cylindrical surface whose axis FoamMesh measured (patch geometry: not planar, with an
# axis) is offered that axis in the rotating-wall group: a button fills the axis origin (the surface's
# centre, which lies on the axis) and direction. The speed is the person's. Save stores them through
# the dialog's own operation; the offer writes nothing.
_WallDialog_init_noCylinderOffer = WallDialog.__init__


def _WallDialog_init_w3a(self, parent, bcid):
    _WallDialog_init_noCylinderOffer(self, parent, bcid)
    try:
        _addCylinderOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        logger.warning('cylinder-axis offer not built', exc_info=True)


def _addCylinderOffer(self):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton
    from foamflow.base.boundary import handoff_setup
    from foamflow.coredb.boundary_db import BoundaryDB
    offer = handoff_setup.cylinderAxisOffer(BoundaryDB.getBoundaryRegion(self._bcid),
                                            BoundaryDB.getBoundaryName(self._bcid))
    self._cylinderOffer = offer
    if offer is None:
        return
    row = QWidget(self._ui.rotationalMovingWall)
    row.setObjectName('cylinderOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(QLabel(self.tr('Cylinder axis (FoamMesh file): origin ({0}), direction ({1})').format(
        ' '.join(offer['origin']), ' '.join(offer['axis'])), row), 1)
    button = QPushButton(self.tr("Use the surface's axis"), row)
    button.setObjectName('applyCylinderOffer')
    button.setToolTip(self.tr('Fill the axis origin and direction from the cylindrical surface. Enter the '
                              'speed yourself. Save stores them.'))
    button.clicked.connect(lambda: _applyCylinderOffer(self))
    layout.addWidget(button)
    self._ui.verticalLayout_2.insertWidget(0, row)
    self._ui.applyCylinderOffer = button


def _applyCylinderOffer(self):
    offer = getattr(self, '_cylinderOffer', None)
    if offer is None:
        return
    ui = self._ui
    for w, v in zip((ui.rotationAxisOriginX, ui.rotationAxisOriginY, ui.rotationAxisOriginZ), offer['origin']):
        w.setText(v)
    for w, v in zip((ui.rotationDirectionX, ui.rotationDirectionY, ui.rotationDirectionZ), offer['axis']):
        w.setText(v)


_WallDialog_init_w3a.__wrapped__ = _WallDialog_init_noCylinderOffer
WallDialog.__init__ = _WallDialog_init_w3a


# ------------------------------------------------- HO3 wave 4 lane W4A (DECISIONS.md HO3; module tail)
# A wall the .foammesh file names as a rotor wall of a rotating part follows the person's choice for the
# part (base/boundary/handoff_rotor.py): MRF gives "Stationary in MRF Frame" (v13 MRFnoSlip), a sliding mesh
# gives "Mesh Motion" (v13 movingWallVelocity). A row at the top of the Wall Motion group names the part; the
# reset arrow beside it shows when the dialog holds another motion than the one FoamFlow set, and puts that
# motion back in the dialog. OK stores it through the dialog's own operation; the arrow writes nothing.
def _w4aMotionOfDialog(self):
    from foamflow.base.boundary import handoff_rotor
    if self._ui.stationaryWall.isChecked():
        return handoff_rotor.STATIONARY
    moving = self._ui.movingWallMotion.currentData()
    return getattr(moving, 'value', moving)


def _w4aMotionText(motion):
    from foamflow.base.boundary import handoff_rotor
    return {handoff_rotor.STATIONARY: 'Stationary Wall', handoff_rotor.MRF_NO_SLIP: 'Stationary in MRF Frame',
            handoff_rotor.MESH_MOTION: 'Mesh Motion'}.get(motion, str(motion))


def _w4aShowRotorArrow(self):
    arrow = getattr(self, '_rotorWallResetArrow', None)
    motion = (getattr(self, '_rotorWall', None) or {}).get('motion')
    if arrow is None:
        return
    arrow.setChanged(motion is not None and _w4aMotionOfDialog(self) != motion, _w4aMotionText(motion))


def _w4aRestoreRotorMotion(self):
    from foamflow.base.boundary import handoff_rotor
    motion = (getattr(self, '_rotorWall', None) or {}).get('motion')
    if motion is None:
        return
    if motion == handoff_rotor.STATIONARY:
        self._ui.stationaryWall.setChecked(True)
    else:
        self._ui.movingWall.setChecked(True)
        index = next((i for i in range(self._ui.movingWallMotion.count())
                      if getattr(self._ui.movingWallMotion.itemData(i), 'value', None) == motion), -1)
        if index >= 0:
            self._ui.movingWallMotion.setCurrentIndex(index)
    _w4aShowRotorArrow(self)


def _w4aAddRotorRow(self):
    from PySide6.QtWidgets import QHBoxLayout
    from foamflow.base.boundary import handoff_rotor
    from foamflow.view.widgets.reset_arrow import ResetArrowButton
    rotor = handoff_rotor.rotorWallOf(BoundaryDB.getBoundaryRegion(self._bcid), BoundaryDB.getBoundaryName(self._bcid))
    self._rotorWall = rotor
    if rotor is None:
        return
    row = QWidget(self._ui.groupBox)
    row.setObjectName('rotorWallRow')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    label = QLabel(self.tr('Rotor wall of "{0}" (FoamMesh file): MRF sets it stationary in the MRF frame, a '
                           'sliding mesh sets it to mesh motion').format(rotor['part']['name']), row)
    label.setObjectName('rotorWallNote')
    label.setWordWrap(True)
    layout.addWidget(label, 1)
    arrow = ResetArrowButton(row, 'rotorWallResetArrow')
    layout.addWidget(arrow)
    self._ui.verticalLayout_10.insertWidget(0, row)
    self._rotorWallResetArrow = arrow
    arrow.clicked.connect(lambda: _w4aRestoreRotorMotion(self))
    for radio in (self._ui.stationaryWall, self._ui.movingWall):
        radio.toggled.connect(lambda _c: _w4aShowRotorArrow(self))
    self._ui.movingWallMotion.currentIndexChanged.connect(lambda _i: _w4aShowRotorArrow(self))
    _w4aShowRotorArrow(self)


def _w4aInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(WallDialog, _w4aAddRotorRow, 'rotor-wall row')


_w4aInstall()


# ------------------------------------------------- GW.6 B3 (widget audit out_D2 bc/19_wall, owner approved
# 2026-12-07; module tail). The 1460 px scroll becomes tabs: [Structural] | Momentum | Thermal | Turbulence |
# [Multiphase] | [Species] | [Particles]; a bracketed tab shows only when its model is on (the same group state the
# load and _values read: ``not group.isHidden()``; tab visibility is presentation only). Structural is first and
# current in a structural region. Momentum: wall motion (Atmospheric directly under Stationary, the Motion combo
# and its sub-panel directly under Moving wall, hidden until Moving), shear, roughness, wall pressure, rarefied gas.
# Thermal: Heat transfer (the mode's fields directly under Mode), Radiation, then the closed 'Advanced thermal
# options'. Turbulence: wall function, thermal wall function, slip-wall rows, then the closed 'Wall-function
# coefficients'. Controls move; none is renamed, removed or reset.
_WALL_FN_DEFAULTS = (('_cmuEdit', 0.09), ('_kappaEdit', 0.41), ('_eEdit', 9.8), ('_kLowReCeps2Edit', 1.9),
                     ('_roughnessFactorEdit', 1.0), ('_omegaBeta1Edit', 0.075))


def _gw6Differs(text, default) -> bool:
    try:
        return abs(float(str(text).strip()) - default) > 1e-12 * max(1.0, abs(default))
    except (TypeError, ValueError):
        return bool(str(text or '').strip())


def _gw6Page(tabs, objectName, title, widgets):
    page = QWidget()
    page.setObjectName(objectName)
    lay = QVBoxLayout(page)
    lay.setContentsMargins(6, 6, 6, 6)
    for w in widgets:
        if w is not None:
            lay.addWidget(w)
    lay.addStretch(1)
    return tabs.addTab(page, title)


def _gw6MotionLayout(self):
    """Atmospheric directly under Stationary; the Motion combo and its sub-panel directly under Moving wall;
    the rotating axis as two x y z rows under Speed; the translating velocity as one x y z row."""
    from .bc_layout import xyzRow, takeFromLayout
    ui = self._ui
    vl = ui.verticalLayout_10
    row = QWidget(ui.groupBox)
    row.setObjectName('atmosphericWallRow')
    rl = QVBoxLayout(row)
    rl.setContentsMargins(20, 0, 0, 0)
    ui.verticalLayout_11.removeWidget(ui.atmosphericWall)
    rl.addWidget(ui.atmosphericWall)
    vl.insertWidget(vl.indexOf(ui.stationaryWall) + 1, row)
    self._gw6AtmosphericRow = row
    vl.removeWidget(self._motionStackedWidget)
    vl.insertWidget(vl.indexOf(ui.movingWall) + 1, self._motionStackedWidget)
    # translating wall: X / Y / Z velocity on one row
    form = ui.formLayout
    for f in (ui.xVelocity, ui.yVelocity, ui.zVelocity):
        lab = takeFromLayout(form, f)
        if lab is not None:
            lab.hide()
    form.insertRow(0, self.tr('Velocity (m/s)'), xyzRow(ui.xVelocity, ui.yVelocity, ui.zVelocity,
                                                        parent=ui.translationalMovingWall))
    # rotating wall: axis origin and direction as two x y z rows under Speed
    f2 = ui.formLayout_2
    for f in (ui.rotationAxisOriginX, ui.rotationAxisOriginY, ui.rotationAxisOriginZ,
              ui.rotationDirectionX, ui.rotationDirectionY, ui.rotationDirectionZ):
        lab = takeFromLayout(f.parentWidget().layout(), f)
        if lab is not None:
            lab.hide()
    f2.addRow(self.tr('Axis origin'), xyzRow(ui.rotationAxisOriginX, ui.rotationAxisOriginY,
                                             ui.rotationAxisOriginZ, parent=ui.widget_2, unit='m'))
    f2.addRow(self.tr('Axis direction'), xyzRow(ui.rotationDirectionX, ui.rotationDirectionY,
                                                ui.rotationDirectionZ, parent=ui.widget_2))
    ui.widget_6.hide()
    self._gw6ShowMotion()


def _gw6ShowMotion(self):
    row = getattr(self, '_gw6AtmosphericRow', None)
    if row is None:
        return
    moving = self._wallMotionRadios.checkedData() == WallMotion.MOVING_WALL
    row.setVisible(not moving)
    self._motionStackedWidget.setVisible(moving)


_wallMotionChanged_before_gw6 = WallDialog._wallMotionChanged


def _wallMotionChanged_gw6(self, motion):
    _wallMotionChanged_before_gw6(self, motion)
    self._gw6ShowMotion()


def _gw6StructuralLayout(self):
    from .structural_constraint_group import lay_out_structural
    lay_out_structural(self._structuralGroup, self._structuralGroup.layout(), self._structuralConstraint,
                       self._structuralTraction, self._structuralPressure,
                       getattr(self, '_structuralHydrostatic', None), getattr(self, '_structuralHydrostaticNote', None),
                       getattr(self, '_structuralNote', None))
    self._updateStructuralRows()


_updateStructuralRows_before_gw6 = WallDialog._updateStructuralRows


def _updateStructuralRows_gw6(self):
    if getattr(self._structuralGroup, '_gw6Form', None) is None:
        return _updateStructuralRows_before_gw6(self)
    from .structural_constraint_group import show_structural_rows
    show_structural_rows(self._structuralGroup, self._structuralConstraint.currentData())


def _gw6FormsOf(dialog):
    forms = [dialog._turbulenceGroup.layout()]
    section = getattr(dialog, '_gw6WallFunctionSection', None)
    if section is not None:
        forms.append(section.form())
    return forms


def _omegaRows(dialog):                                   # noqa: F811 - the rows may sit in the coefficients section
    """FA-A37-5: blended and beta1 are omegaWallFunction keys
    (omegaWallFunctionFvPatchScalarField.C:215); the rows show only for k-omega SST and transitionSST."""
    on = TurbulenceModelsDB.getRASModel() in (TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST)
    for w in (dialog._omegaBlendedCheck, dialog._omegaBeta1Edit):
        for lay in _gw6FormsOf(dialog):
            if lay.getWidgetPosition(w)[0] >= 0:
                lay.setRowVisible(w, on)


def _gw6Tabs(self):
    from PySide6.QtWidgets import QTabWidget
    from .bc_layout import AdvancedSection, takeFromLayout
    from foamflow.commands.boundary import thermal_extras as _te
    ui = self._ui
    _gw6MotionLayout(self)
    _gw6StructuralLayout(self)
    ui.velocityGroup.setTitle('')
    ui.velocityGroup.setFlat(True)
    ui.label_18.setText(self.tr('Radiative flux relaxation (radiation model, 0-1)'))
    tabs = QTabWidget(ui.dialogContents)
    tabs.setObjectName('wallTabs')
    self._gw6Tabs = tabs
    # Thermal: the extras leave the Heat Transfer group for the closed 'Advanced thermal options'
    thermalSection = None
    extras = getattr(self, '_thermalExtras', None)
    if extras is not None:
        ui.heatTransfer.layout().removeWidget(extras)
        thermalSection = AdvancedSection(objectName='advancedThermalOptions', title=self.tr('Advanced thermal options'))
        extras.setTitle('')
        extras.setFlat(True)
        thermalSection.addWidget(extras)
        thermalSection.openIf(any(v != _te.default_of(k) for k, v in extras.values().items()))
        self._gw6ThermalSection = thermalSection
    # Turbulence: the coefficients leave the group for the closed 'Wall-function coefficients'
    wfSection = AdvancedSection(objectName='wallFunctionCoefficients', title=self.tr('Wall-function coefficients'))
    tform = self._turbulenceGroup.layout()
    for w in (self._omegaBlendedCheck, self._omegaBeta1Edit, self._kLowReCeps2Edit, self._cmuEdit, self._kappaEdit,
              self._eEdit, self._roughnessFactorEdit):
        hidden = w.isHidden()
        lab = takeFromLayout(tform, w)
        wfSection.addRow(lab, w)
        if hidden:
            w.hide()
            if lab is not None:
                lab.hide()
    self._gw6WallFunctionSection = wfSection
    _omegaRows(self)
    wfSection.openIf(self._omegaBlendedCheck.isChecked() or any(
        _gw6Differs(getattr(self, name).text(), default) for name, default in _WALL_FN_DEFAULTS
        if not (name == '_roughnessFactorEdit' and self._roughnessFactorEdit.isHidden())))
    self._turbulenceGroup.setTitle(self.tr('Turbulence wall functions'))
    # pages (the groups move; their own hidden state, which _values reads, is untouched)
    seed = getattr(self, '_velocitySeedWidget', None)
    if seed is not None:
        self.layout().removeWidget(seed)
    adsorption = getattr(self, '_adsorptionWidget', None)
    particles = getattr(self, '_patchInteractionWidget', None)
    pages = (
        ('structural', 'wallTabStructural', self.tr('Structural'), (self._structuralGroup,),
         not self._structuralGroup.isHidden()),
        ('momentum', 'wallTabMomentum', self.tr('Momentum'),
         (ui.velocityGroup, seed, self._wallPressureGroup, self._rarefiedGroup), True),
        ('thermal', 'wallTabThermal', self.tr('Thermal'), (ui.heatTransfer, ui.radiation, thermalSection),
         not ui.heatTransfer.isHidden() or not ui.radiation.isHidden()),
        ('turbulence', 'wallTabTurbulence', self.tr('Turbulence'), (self._turbulenceGroup, wfSection),
         not self._turbulenceGroup.isHidden()),
        ('multiphase', 'wallTabMultiphase', self.tr('Multiphase'), (ui.contactAngleGroup,),
         not ui.contactAngleGroup.isHidden()),
        ('species', 'wallTabSpecies', self.tr('Species'), (adsorption,),
         adsorption is not None and not adsorption.isHidden()),
        ('particles', 'wallTabParticles', self.tr('Particles'), (particles,), particles is not None),
    )
    self._gw6TabIndex = {}
    for key, name, title, widgets, shown in pages:
        for w in widgets:
            if w is not None and w.parentWidget() is not None and w.parentWidget().layout() is not None:
                w.parentWidget().layout().removeWidget(w)
        index = _gw6Page(tabs, name, title, widgets)
        tabs.setTabVisible(index, shown)
        self._gw6TabIndex[key] = index
    ui.verticalLayout_3.insertWidget(0, tabs)
    tabs.setCurrentIndex(self._gw6TabIndex['structural' if pages[0][4] else 'momentum'])


_WallDialog_init_before_gw6 = WallDialog.__init__


def _WallDialog_init_gw6(self, parent, bcid):
    _WallDialog_init_before_gw6(self, parent, bcid)
    _gw6Tabs(self)
    self.adjustSize()


_WallDialog_init_gw6.__wrapped__ = _WallDialog_init_before_gw6
WallDialog.__init__ = _WallDialog_init_gw6
WallDialog._gw6ShowMotion = _gw6ShowMotion
WallDialog._wallMotionChanged = _wallMotionChanged_gw6
WallDialog._updateStructuralRows = _updateStructuralRows_gw6

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (
    QVBoxLayout, QGroupBox, QLabel, QRadioButton, QButtonGroup,
    QDialogButtonBox, QFormLayout, QLineEdit, QComboBox, QMessageBox,
    QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QWidget,
    QCheckBox, QScrollArea, QHBoxLayout, QPushButton
)

from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB, RadiationModel
from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.theming import status_colors
from foamflow.view.widgets.layout_sizing import (
    ResponsiveGridWidget, VScrollArea, configure_form_layout,
    configure_responsive_tabs,
)

logger = logging.getLogger(__name__)


class RadiationDialog(ResizableDialog):
    """Radiation model configuration dialog with tabs.

    Supports P1, fvDOM, viewFactor, and opaqueSolid models from OpenFOAM Foundation v13.
    """

    LAYOUT_VERSION = 3

    def preferredSize(self):
        return QSize(820, 720)

    def contentSafeMinimumSize(self):
        return QSize(720, 620)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Radiation Model'))
        self.resize(self.preferredSize())

        # Tab widget (test checks dialog.tabs)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName('tabs')

        # Radio button group
        self._radioGroup = QButtonGroup(self)

        # Widgets
        self._offRadio = None
        self._p1Radio = None
        self._fvdomRadio = None
        self._viewFactorRadio = None
        self._opaqueSolidRadio = None
        self._infoLabel = None

        # fvDOM
        self._nPhiEdit = None
        self._nThetaEdit = None
        self._maxIterEdit = None
        self._toleranceEdit = None
        self._raysPreviewLabel = None

        # Absorption
        self._absModelCombo = None
        self._absorptivityEdit = None
        self._emissivityEdit = None

        # Solar load widgets
        self._solarEnabledCb = None
        self._solarModelCombo = None
        self._solarLatitude = None
        self._solarLongitude = None
        self._solarTimezone = None
        self._solarDate = None
        self._solarTime = None
        self._solarSunVector = None
        self._solarDNI = None
        self._solarDHI = None
        self._solarGHI = None
        self._solarAlbedo = None
        self._solarSelfShadowing = None
        self._solarShadowingMethod = None

        # View Factor widgets
        self._vfEnabledPatches = None
        self._vfSmoothing = None
        self._vfConstantEmissivity = None
        self._vfDictMode = None
        self._vfRunFaceAgglomerate = None
        self._vfRunViewFactorsGen = None
        self._vfReuseExisting = None
        self._vfPreprocessLabel = None

        # Boundaries table (test checks dialog._boundariesTable)
        self._boundariesTable = None

        self._setupUi()
        self._connectSignals()
        self._load()
        # Relax the dense child size hints before the first native show so Qt
        # never presents an oversized intermediate frame.
        self._allowCompactTopLevelResize()

    def _setupUi(self):
        mainLayout = QVBoxLayout(self)

        # 1. Model & Submodels Tab
        modelTab = QWidget()
        modelTabLayout = QVBoxLayout(modelTab)

        # --- Model Selection ---
        modelGroup = QGroupBox(self.tr('Radiation Model'))
        modelLayout = QVBoxLayout(modelGroup)
        self._modelDescriptionLabels = []

        self._offRadio = QRadioButton(self.tr('Off — No radiation'))
        self._offRadio.setObjectName('offRadio')
        self._radioGroup.addButton(self._offRadio, 0)
        modelLayout.addWidget(self._offRadio)

        modelLayout.addSpacing(4)

        self._p1Radio = QRadioButton(self.tr('P1 — Diffusion approximation'))
        self._p1Radio.setObjectName('p1Radio')
        self._radioGroup.addButton(self._p1Radio, 1)
        modelLayout.addWidget(self._p1Radio)
        p1Desc = QLabel(self.tr(
            '   Best for optically thick media (τ > 3).\n'
            '   Cheapest option. Diffuse surfaces only.'))
        p1Desc.setWordWrap(True)
        p1Desc.setStyleSheet(f'color: {status_colors.muted()}; margin-left: 20px;')
        self._modelDescriptionLabels.append(p1Desc)
        modelLayout.addWidget(p1Desc)

        self._fvdomRadio = QRadioButton(self.tr('fvDOM — Discrete Ordinates Method'))
        self._fvdomRadio.setObjectName('fvdomRadio')
        self._radioGroup.addButton(self._fvdomRadio, 2)
        modelLayout.addWidget(self._fvdomRadio)
        fvdomDesc = QLabel(self.tr(
            '   Solves RTE in 4·nPhi·nTheta directions.\n'
            '   Best for directional radiation and shadows.'))
        fvdomDesc.setWordWrap(True)
        fvdomDesc.setStyleSheet(f'color: {status_colors.muted()}; margin-left: 20px;')
        self._modelDescriptionLabels.append(fvdomDesc)
        modelLayout.addWidget(fvdomDesc)

        self._viewFactorRadio = QRadioButton(self.tr('viewFactor — Surface-to-Surface'))
        self._viewFactorRadio.setObjectName('viewFactorRadio')
        self._radioGroup.addButton(self._viewFactorRadio, 3)
        modelLayout.addWidget(self._viewFactorRadio)
        vfDesc = QLabel(self.tr(
            '   Grey-diffuse surface-to-surface radiosity.\n'
            '   Requires viewFactorsGen preprocessing.'))
        vfDesc.setWordWrap(True)
        vfDesc.setStyleSheet(f'color: {status_colors.muted()}; margin-left: 20px;')
        self._modelDescriptionLabels.append(vfDesc)
        modelLayout.addWidget(vfDesc)

        self._opaqueSolidRadio = QRadioButton(self.tr('Opaque Solid (for solid regions in CHT)'))
        self._opaqueSolidRadio.setObjectName('opaqueSolidRadio')
        self._radioGroup.addButton(self._opaqueSolidRadio, 4)
        modelLayout.addWidget(self._opaqueSolidRadio)
        opaqueDesc = QLabel(self.tr(
            '   For solid regions in conjugate heat transfer.\n'
            '   No absorption, scatter, or soot sub-models needed.'))
        opaqueDesc.setWordWrap(True)
        opaqueDesc.setStyleSheet(f'color: {status_colors.muted()}; margin-left: 20px;')
        self._modelDescriptionLabels.append(opaqueDesc)
        modelLayout.addWidget(opaqueDesc)


        # --- Absorption / Emission Panel ---
        self._absorptionPanel = QGroupBox(self.tr('Absorption / Emission'))
        absLayout = QFormLayout(self._absorptionPanel)
        configure_form_layout(absLayout, wrap=True)

        self._absModelCombo = QComboBox()
        self._absModelCombo.setObjectName('absorptionEmissionModel')
        self._absModelCombo.addItem('None', 'none')
        self._absModelCombo.addItem('Constant', 'constant')
        self._absModelCombo.addItem('Grey Mean', 'greyMean')
        self._absModelCombo.addItem('Grey Mean (Combustion)', 'greyMeanCombustion')
        self._absModelCombo.addItem('Wide Band', 'wideBand')
        self._absModelCombo.addItem('Wide Band (Combustion)', 'wideBandCombustion')
        # constant gas + Lagrangian cloud sub-models; the absorptivity/emissivity
        # fields feed the constant sub-model, cloud names derive from DPM clouds
        self._absModelCombo.addItem('Binary (Constant + Cloud)', 'binary')
        # cloud is registered by liblagrangianParcel.so and linkedByDefault only
        # in incompressibleDenseParticleFluid, so it needs an active Lagrangian
        # cloud. Disabled rather than hidden when DPM is off: a missing option
        # reads as "v13 cannot do this", a greyed one as "not for this setup".
        self._absModelCombo.addItem('Cloud (Lagrangian)', 'cloud')
        self._cloudOnlyAbsIndex = self._absModelCombo.count() - 1
        # The raw-dictionary escape hatch below had an editor but no way to
        # select it, so the field could be filled in and never took effect.
        self._absModelCombo.addItem('Expert (raw dictionary)', 'expertRaw')
        absLayout.addRow(self.tr('Model:'), self._absModelCombo)

        self._absorptivityEdit = QLineEdit('0.5')
        self._absorptivityEdit.setObjectName('absorptivityEdit')
        self._emissivityEdit = QLineEdit('0.5')
        self._emissivityEdit.setObjectName('emissivityEdit')
        self._constantEEdit = QLineEdit('0')
        self._constantEEdit.setObjectName('constantEEdit')
        self._constantEEdit.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → constantCoeffs/E '
            '(emission contribution coefficient).'))
        absLayout.addRow(self.tr('Absorptivity:'), self._absorptivityEdit)
        absLayout.addRow(self.tr('Emissivity:'), self._emissivityEdit)
        absLayout.addRow(self.tr('E Coefficient:'), self._constantEEdit)

        # greyMean sub-model parameters (visible when model == greyMean)
        # xpaths: …/absorptionEmission/greyMean/{lookUpTableFileName,rawCoeffs}
        self._absGreyMeanLookUpTable = QLineEdit()
        self._absGreyMeanLookUpTable.setObjectName('absGreyMeanLookUpTable')
        self._absGreyMeanLookUpTable.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → greyMeanCoeffs/lookUpTableFileName'))
        self._absGreyMeanRawCoeffs = QLineEdit()
        self._absGreyMeanRawCoeffs.setObjectName('absGreyMeanRawCoeffs')
        self._absGreyMeanRawCoeffs.setToolTip(self.tr(
            'Raw species coefficient dictionary for greyMean (expert).'))
        self._absGreyMeanEhrrCoeff = QLineEdit('0.5')
        self._absGreyMeanEhrrCoeff.setObjectName('absGreyMeanEhrrCoeff')
        self._absGreyMeanEhrrCoeff.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → greyMeanCoeffs/EhrrCoeff '
            '(heat-release-rate emission contribution coefficient).'))
        absLayout.addRow(self.tr('Look-up Table File (greyMean):'), self._absGreyMeanLookUpTable)
        absLayout.addRow(self.tr('Raw Coefficients (greyMean):'), self._absGreyMeanRawCoeffs)
        absLayout.addRow(self.tr('Ehrr Coefficient (greyMean):'), self._absGreyMeanEhrrCoeff)

        # wideBand sub-model parameters (visible when model == wideBand)
        # xpath: …/absorptionEmission/wideBand/rawCoeffs
        self._absWideBandRawCoeffs = QLineEdit()
        self._absWideBandRawCoeffs.setObjectName('absWideBandRawCoeffs')
        self._absWideBandRawCoeffs.setToolTip(self.tr(
            'Raw band coefficient dictionary for wideBand (expert).'))
        absLayout.addRow(self.tr('Raw Coefficients (wideBand):'), self._absWideBandRawCoeffs)


        # --- Scattering & Soot Panel ---
        # xpaths: …/scatter/{model,constant/sigma,expertRaw}, …/soot/{model,mixtureFraction/sootCoeffs}
        self._scatterSootPanel = QGroupBox(self.tr('Scattering && Soot'))
        scatterForm = QFormLayout(self._scatterSootPanel)
        configure_form_layout(scatterForm, wrap=True)

        self._scatterModelCombo = QComboBox()
        self._scatterModelCombo.setObjectName('scatterModel')
        for value, text in (('none', 'None'), ('constant', 'Constant'),
                            ('cloud', 'Cloud'),
                            ('expertRaw', 'Expert (raw dictionary)')):
            self._scatterModelCombo.addItem(text, value)
        scatterForm.addRow(self.tr('Scatter Model:'), self._scatterModelCombo)

        self._scatterSigmaEdit = QLineEdit('0.0')
        self._scatterSigmaEdit.setObjectName('scatterSigmaEdit')
        self._scatterSigmaEdit.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → constantCoeffs/sigma'))
        scatterForm.addRow(self.tr('Scatter Coefficient σ:'), self._scatterSigmaEdit)

        # v13 constantScatter reads BOTH sigma and C as mandatory keywords
        # (constantScatter.C:52-53); the effective coefficient is
        # sigma*(3 - C), so C is the linear-anisotropy factor and 0 is
        # isotropic scattering.
        self._scatterCEdit = QLineEdit('0.0')
        self._scatterCEdit.setObjectName('scatterC')
        self._scatterCEdit.setToolTip(self.tr(
            'Linear-anisotropy factor. sigmaEff = sigma*(3 - C); 0 is isotropic.\n'
            'OpenFOAM: radiationProperties → constantCoeffs/C'))
        scatterForm.addRow(self.tr('Scatter Anisotropy C:'), self._scatterCEdit)

        self._sootModelCombo = QComboBox()
        self._sootModelCombo.setObjectName('sootModel')
        for value, text in (('none', 'None'), ('mixtureFraction', 'Mixture Fraction')):
            self._sootModelCombo.addItem(text, value)
        scatterForm.addRow(self.tr('Soot Model:'), self._sootModelCombo)

        self._sootNuSootEdit = QLineEdit('0.055')
        self._sootNuSootEdit.setObjectName('sootNuSootEdit')
        self._sootNuSootEdit.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → mixtureFractionCoeffs/nuSoot.'))
        scatterForm.addRow(self.tr('Soot nuSoot:'), self._sootNuSootEdit)
        self._sootWsootEdit = QLineEdit('12')
        self._sootWsootEdit.setObjectName('sootWsootEdit')
        self._sootWsootEdit.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → mixtureFractionCoeffs/Wsoot [kg/kmol].'))
        scatterForm.addRow(self.tr('Soot Wsoot [kg/kmol]:'), self._sootWsootEdit)
        self._sootCoeffsEdit = QLineEdit()
        self._sootCoeffsEdit.setObjectName('sootCoeffsEdit')
        self._sootCoeffsEdit.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → mixtureFractionSootCoeffs (raw, expert)'))
        scatterForm.addRow(self.tr('Soot Coefficients (raw):'), self._sootCoeffsEdit)


        # --- Expert Raw Overrides (collapsed by default, Fluent "Expert" style) ---
        # xpaths: …/absorptionEmission/expertRaw, …/scatter/expertRaw
        self._expertGroup = CollapsibleGroup(
            self.tr('Expert Raw Dictionary Overrides'), 'radiationExpertOverrides', self)
        self._expertPanel = QWidget()
        expertForm = QFormLayout(self._expertPanel)
        self._absExpertRaw = QLineEdit()
        self._absExpertRaw.setObjectName('absorptionEmissionExpertRaw')
        self._absExpertRaw.setToolTip(self.tr(
            'Raw absorptionEmission dictionary. Written only when the '
            'Absorption / Emission model is "Expert (raw dictionary)".'))
        self._scatterExpertRaw = QLineEdit()
        self._scatterExpertRaw.setObjectName('scatterExpertRaw')
        self._scatterExpertRaw.setToolTip(self.tr(
            'Raw scatter dictionary. Written only when the Scatter model is '
            '"Expert (raw dictionary)".'))
        expertForm.addRow(self.tr('Absorption/Emission raw dict:'), self._absExpertRaw)
        expertForm.addRow(self.tr('Scatter raw dict:'), self._scatterExpertRaw)
        self._expertGroup.setBodyWidget(self._expertPanel)

        self._infoLabel = QLabel()
        self._infoLabel.setWordWrap(True)
        self._infoLabel.setTextFormat(Qt.RichText)
        self._infoLabel.setStyleSheet(f'color: {status_colors.muted()}; padding: 4px;')

        modelColumns = ResponsiveGridWidget(breakpoint=700)
        modelLeft = QWidget()
        modelLeftLayout = QVBoxLayout(modelLeft)
        modelLeftLayout.setContentsMargins(0, 0, 0, 0)
        modelLeftLayout.addWidget(modelGroup)
        modelLeftLayout.addWidget(self._infoLabel)
        modelLeftLayout.addStretch()
        modelRight = QWidget()
        modelRightLayout = QVBoxLayout(modelRight)
        modelRightLayout.setContentsMargins(0, 0, 0, 0)
        modelRightLayout.addWidget(self._absorptionPanel)
        modelRightLayout.addWidget(self._scatterSootPanel)
        modelRightLayout.addWidget(self._expertGroup)
        modelRightLayout.addStretch()
        modelColumns.addSection(modelLeft)
        modelColumns.addSection(modelRight)

        modelScroll = VScrollArea(modelTab, contentMaxWidth=1400)
        modelScroll.setWidget(modelColumns)
        modelTabLayout.addWidget(modelScroll)

        self.tabs.addTab(modelTab, self.tr("Model & Submodels"))
        self.tabs.setTabToolTip(0, self.tr("Radiation models and submodels"))

        # 2. Boundaries Tab
        boundariesTab = QWidget()
        boundariesLayout = QVBoxLayout(boundariesTab)
        self._boundariesTable = QTableWidget()
        boundariesLayout.addWidget(self._boundariesTable)
        self.tabs.addTab(boundariesTab, self.tr("Boundaries"))

        # 3. Solar Load Tab
        solarTab = QWidget()
        solarScroll = QScrollArea(solarTab)
        solarScroll.setWidgetResizable(True)
        solarScrollContent = QWidget()
        solarScrollLayout = QVBoxLayout(solarScrollContent)

        solarGroup = QGroupBox(self.tr("Solar Load"))
        solarForm = QFormLayout(solarGroup)

        self._solarEnabledCb = QCheckBox(self.tr("Enable Solar Load"))
        self._solarEnabledCb.setObjectName('solarEnabledCb')
        solarForm.addRow(self._solarEnabledCb)

        self._solarModelCombo = QComboBox()
        self._solarModelCombo.setObjectName('solarLoadSunMode')
        self._solarModelCombo.addItem("Constant Vector", "constantVector")
        self._solarModelCombo.addItem("Time, Date and Location", "dateTimeLocation")
        solarForm.addRow(self.tr("Sun Position Mode:"), self._solarModelCombo)

        self._solarLatitude = QLineEdit("0.0")
        self._solarLatitude.setObjectName('solarLatitude')
        self._solarLongitude = QLineEdit("0.0")
        self._solarLongitude.setObjectName('solarLongitude')
        self._solarTimezone = QLineEdit("0.0")
        self._solarTimezone.setObjectName('solarTimezone')
        solarForm.addRow(self.tr("Latitude:"), self._solarLatitude)
        solarForm.addRow(self.tr("Longitude:"), self._solarLongitude)
        solarForm.addRow(self.tr("Timezone:"), self._solarTimezone)

        self._solarDate = QLineEdit("2026-06-01")
        self._solarDate.setObjectName('solarDate')
        self._solarTime = QLineEdit("12:00:00")
        self._solarTime.setObjectName('solarTime')
        self._solarSunVector = QLineEdit("(0 0 -1)")
        self._solarSunVector.setObjectName('solarSunVector')
        solarForm.addRow(self.tr("Date (YYYY-MM-DD):"), self._solarDate)
        solarForm.addRow(self.tr("Time (HH:MM:SS):"), self._solarTime)
        solarForm.addRow(self.tr("Sun Vector:"), self._solarSunVector)

        self._solarDNI = QLineEdit("800.0")
        self._solarDNI.setObjectName('solarDNI')
        self._solarDHI = QLineEdit("100.0")
        self._solarDHI.setObjectName('solarDHI')
        self._solarGHI = QLineEdit("0.0")
        self._solarGHI.setObjectName('solarGHI')
        self._solarAlbedo = QLineEdit("0.2")
        self._solarAlbedo.setObjectName('solarAlbedo')
        solarForm.addRow(self.tr("Direct Normal Irradiance (DNI):"), self._solarDNI)
        solarForm.addRow(self.tr("Diffuse Horizontal Irradiance (DHI):"), self._solarDHI)
        solarForm.addRow(self.tr("Ground Horizontal Irradiance (GHI):"), self._solarGHI)
        solarForm.addRow(self.tr("Ground Albedo:"), self._solarAlbedo)

        self._solarSelfShadowing = QCheckBox(self.tr("Enable Self Shadowing"))
        self._solarSelfShadowing.setObjectName('solarSelfShadowing')
        solarForm.addRow(self._solarSelfShadowing)

        self._solarShadowingMethod = QComboBox()
        self._solarShadowingMethod.setObjectName('solarLoadShadowingMethod')
        # 'off' -- not 'none'. The stored token is what
        # solarLoad/shadowingMethod permits (foamflow.cfg.xsd) and what the rest
        # of the product writes (migrate.py, models_db.py defaults); 'none'
        # failed document validation, so saving it silently rolled the whole
        # transaction back.
        self._solarShadowingMethod.addItem("None", "off")
        self._solarShadowingMethod.addItem("Fast Projected", "fastProjected")
        self._solarShadowingMethod.addItem("Mesh Ray Tracing", "meshRayTracing")
        solarForm.addRow(self.tr("Shadowing Method:"), self._solarShadowingMethod)

        # Target / occluder patch selection
        # xpaths: …/solarLoad/{targetMode,targetPatches,occluderPatches}
        self._solarTargetMode = QComboBox()
        self._solarTargetMode.setObjectName('solarLoadTargetMode')
        for value, text in (('auto', 'Auto'), ('viewFactor', 'View Factor'),
                            ('fvDOM', 'fvDOM'), ('P1', 'P1')):
            self._solarTargetMode.addItem(text, value)
        self._solarTargetMode.setToolTip(self.tr(
            'Which radiation model receives the solar load source terms.'))
        solarForm.addRow(self.tr("Target Mode:"), self._solarTargetMode)

        self._solarTargetPatches = QLineEdit()
        self._solarTargetPatches.setObjectName('solarTargetPatches')
        self._solarTargetPatches.setToolTip(self.tr(
            'Patches receiving solar flux (space separated, empty = all walls).'))
        solarTargetBtn = QPushButton(self.tr("Select…"))
        solarTargetBtn.setObjectName('setupUiSolarTargetBtn')
        solarTargetBtn.clicked.connect(
            lambda: self._pickPatches(self._solarTargetPatches, self.tr("Solar Target Patches")))
        solarTargetRow = QHBoxLayout()
        solarTargetRow.addWidget(self._solarTargetPatches)
        solarTargetRow.addWidget(solarTargetBtn)
        solarForm.addRow(self.tr("Target Patches:"), solarTargetRow)

        self._solarOccluderPatches = QLineEdit()
        self._solarOccluderPatches.setObjectName('solarOccluderPatches')
        self._solarOccluderPatches.setToolTip(self.tr(
            'Patches casting shadows (space separated, empty = all).'))
        solarOccluderBtn = QPushButton(self.tr("Select…"))
        solarOccluderBtn.setObjectName('setupUiSolarOccluderBtn')
        solarOccluderBtn.clicked.connect(
            lambda: self._pickPatches(self._solarOccluderPatches, self.tr("Solar Occluder Patches")))
        solarOccluderRow = QHBoxLayout()
        solarOccluderRow.addWidget(self._solarOccluderPatches)
        solarOccluderRow.addWidget(solarOccluderBtn)
        solarForm.addRow(self.tr("Occluder Patches:"), solarOccluderRow)

        solarScrollLayout.addWidget(solarGroup)
        solarScrollLayout.addStretch()
        solarScroll.setWidget(solarScrollContent)

        solarTabLayout = QVBoxLayout(solarTab)
        solarTabLayout.addWidget(solarScroll)
        self.tabs.addTab(solarTab, self.tr("Solar Load"))

        # 4. Numerics & View Factor Tab
        numericsTab = QWidget()
        numericsScroll = QScrollArea(numericsTab)
        numericsScroll.setWidgetResizable(True)
        numericsScrollContent = QWidget()
        numericsScrollLayout = QVBoxLayout(numericsScrollContent)

        # fvDOM advanced settings (test checks _raysPreviewLabel, _nPhiEdit, _nThetaEdit)
        self._fvdomAdvancedGroup = QGroupBox(self.tr("fvDOM Advanced Ray Settings"))
        fvdomForm = QFormLayout(self._fvdomAdvancedGroup)

        self._nPhiEdit = QLineEdit('2')
        self._nPhiEdit.setObjectName('nPhiEdit')
        self._nThetaEdit = QLineEdit('2')
        self._nThetaEdit.setObjectName('nThetaEdit')
        self._maxIterEdit = QLineEdit('10')
        self._maxIterEdit.setObjectName('maxIterEdit')
        self._toleranceEdit = QLineEdit('1e-3')
        self._toleranceEdit.setObjectName('toleranceEdit')
        self._raysPreviewLabel = QLabel()
        self._raysPreviewLabel.setStyleSheet(f'color: {status_colors.muted()}; font-weight: bold;')

        fvdomForm.addRow(self.tr('nPhi (azimuthal divisions):'), self._nPhiEdit)
        fvdomForm.addRow(self.tr('nTheta (polar divisions):'), self._nThetaEdit)
        fvdomForm.addRow(self.tr('Max Iterations:'), self._maxIterEdit)
        fvdomForm.addRow(self.tr('Convergence Tolerance:'), self._toleranceEdit)
        fvdomForm.addRow(self.tr('Total Rays (3D):'), self._raysPreviewLabel)

        numericsScrollLayout.addWidget(self._fvdomAdvancedGroup)

        # Global radiation solver control — xpath: …/solverFreq
        solverControlGroup = QGroupBox(self.tr('Solver Control'))
        solverControlForm = QFormLayout(solverControlGroup)
        self._solverFreqEdit = QLineEdit('1')
        self._solverFreqEdit.setObjectName('solverFreqEdit')
        self._solverFreqEdit.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → solverFreq.\n'
            'Solve radiation every N flow iterations (1 = every iteration).'))
        solverControlForm.addRow(self.tr('Solver Frequency (iterations):'), self._solverFreqEdit)
        numericsScrollLayout.addWidget(solverControlGroup)

        # View Factor settings
        self._viewFactorGroup = QGroupBox(self.tr("View Factor Settings"))
        vfForm = QFormLayout(self._viewFactorGroup)

        self._vfEnabledPatches = QLineEdit()
        self._vfEnabledPatches.setObjectName('vfEnabledPatches')
        self._vfPatchesPickBtn = QPushButton(self.tr("Select…"))
        self._vfPatchesPickBtn.setObjectName('vfPatchesPickBtn')
        self._vfPatchesPickBtn.clicked.connect(
            lambda: self._pickPatches(self._vfEnabledPatches, self.tr("Participating Patches")))
        vfPatchesRow = QHBoxLayout()
        vfPatchesRow.addWidget(self._vfEnabledPatches)
        vfPatchesRow.addWidget(self._vfPatchesPickBtn)
        self._vfDictMode = QComboBox()
        self._vfDictMode.setObjectName('vfDictMode')
        self._vfDictMode.addItem("Auto", "auto")
        self._vfDictMode.addItem("Manual", "manual")
        self._vfRunFaceAgglomerate = QCheckBox(self.tr("Run Face Agglomerate Preprocessing"))
        self._vfRunFaceAgglomerate.setObjectName('vfRunFaceAgglomerate')
        self._vfRunViewFactorsGen = QCheckBox(self.tr("Run View Factors Gen Preprocessing"))
        self._vfRunViewFactorsGen.setObjectName('vfRunViewFactorsGen')
        self._vfReuseExisting = QCheckBox(self.tr("Reuse Existing Agglomeration Files"))
        self._vfReuseExisting.setObjectName('vfReuseExisting')
        # xpaths: …/viewFactor/{smoothing,constantEmissivity}
        # viewFactor::initialise() reads both with readBool(coeffs_.lookup(...))
        # and NO default, and both constructors call initialise(), so the
        # emitted viewFactorCoeffs block must always carry them.
        self._vfSmoothing = QCheckBox(self.tr("Smooth the View-Factor Matrix"))
        self._vfSmoothing.setObjectName('vfSmoothing')
        self._vfSmoothing.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → viewFactorCoeffs/smoothing.\n'
            'Rescales each row of the view-factor matrix so it sums to one.'))
        self._vfConstantEmissivity = QCheckBox(self.tr("Constant Wall Emissivity"))
        self._vfConstantEmissivity.setObjectName('vfConstantEmissivity')
        self._vfConstantEmissivity.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → viewFactorCoeffs/constantEmissivity.\n'
            'Factorises the radiation matrix once instead of every iteration; '
            'valid only while every participating wall emissivity is fixed.'))

        vfForm.addRow(self.tr("Participating Patches (Space Separated):"), vfPatchesRow)
        vfForm.addRow(self.tr("Agglomeration Dict Mode:"), self._vfDictMode)
        vfForm.addRow(self._vfRunFaceAgglomerate)
        vfForm.addRow(self._vfRunViewFactorsGen)
        vfForm.addRow(self._vfReuseExisting)
        vfForm.addRow(self._vfSmoothing)
        vfForm.addRow(self._vfConstantEmissivity)

        self._vfPreprocessLabel = QLabel()
        self._vfPreprocessLabel.setWordWrap(True)
        self._vfPreprocessLabel.setTextFormat(Qt.RichText)
        self._vfPreprocessLabel.setStyleSheet(
            f'color: {status_colors.muted()}; padding: 4px;')
        vfForm.addRow(self._vfPreprocessLabel)

        numericsScrollLayout.addWidget(self._viewFactorGroup)
        numericsScrollLayout.addStretch()
        numericsScroll.setWidget(numericsScrollContent)

        numericsTabLayout = QVBoxLayout(numericsTab)
        numericsTabLayout.addWidget(numericsScroll)
        self.tabs.addTab(numericsTab, self.tr("Numerics & View Factor"))
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                self.tr("Numerics and view-factor preprocessing"))

        # 5. Diagnostics Tab
        self._diagnosticsPanel = ModelDiagnosticsPanel(self)
        self._previewTargetCombo = self._diagnosticsPanel.target_combo
        self._previewTargetCombo.addItem("constant/radiationProperties", "constant/radiationProperties")
        self._previewText = self._diagnosticsPanel.preview_text
        self.tabs.addTab(self._diagnosticsPanel, self.tr("Diagnostics"))

        self.tabs.tabBar().setUsesScrollButtons(False)
        self.tabs.tabBar().setExpanding(False)
        for scroll in self.tabs.findChildren(QScrollArea):
            scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        configure_responsive_tabs(
            self.tabs,
            [self.tr('M'), self.tr('BC'), self.tr('Solar'),
             self.tr('Num.'), self.tr('Diag.')],
        )

        mainLayout.addWidget(self.tabs)

        # Buttons
        buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttonBox.accepted.connect(self.accept)
        buttonBox.rejected.connect(self.reject)
        mainLayout.addWidget(buttonBox)

    def _connectSignals(self):
        self._radioGroup.buttonToggled.connect(self._modelChanged)
        self._nPhiEdit.textChanged.connect(self._updateRaysPreview)
        self._nThetaEdit.textChanged.connect(self._updateRaysPreview)
        self._previewTargetCombo.currentTextChanged.connect(self._updatePreview)
        self.tabs.currentChanged.connect(self._tabChanged)
        self._absModelCombo.currentIndexChanged.connect(self._updateSubModelVisibility)
        self._scatterModelCombo.currentIndexChanged.connect(self._updateSubModelVisibility)
        self._sootModelCombo.currentIndexChanged.connect(self._updateSubModelVisibility)
        if self._vfEnabledPatches is not None:
            self._vfEnabledPatches.textChanged.connect(
                lambda _=None: self._infoLabel.setText(self._guidedCardHtml()))
            self._vfEnabledPatches.textChanged.connect(
                lambda _=None: self._updatePreprocessingPreview())
        for w in (self._vfRunFaceAgglomerate, self._vfRunViewFactorsGen, self._vfReuseExisting):
            w.toggled.connect(lambda _=None: self._updatePreprocessingPreview())
        self._vfDictMode.currentIndexChanged.connect(
            lambda _=None: self._updatePreprocessingPreview())

    def _updateSubModelVisibility(self):
        """Selection-then-detail: only the chosen sub-model's parameters are shown."""
        def _setRowVisible(formPanel, widget, visible):
            widget.setVisible(visible)
            label = formPanel.layout().labelForField(widget)
            if label is not None:
                label.setVisible(visible)

        self._updateCloudAbsorptionEnabled()
        absModel = self._absModelCombo.currentData()
        _setRowVisible(self._absorptionPanel, self._absGreyMeanLookUpTable, absModel == 'greyMean')
        _setRowVisible(self._absorptionPanel, self._absGreyMeanRawCoeffs, absModel == 'greyMean')
        _setRowVisible(self._absorptionPanel, self._absGreyMeanEhrrCoeff, absModel == 'greyMean')
        _setRowVisible(self._absorptionPanel, self._absWideBandRawCoeffs,
                       absModel in ('wideBand', 'wideBandCombustion'))

        _setRowVisible(self._scatterSootPanel, self._scatterSigmaEdit,
                       self._scatterModelCombo.currentData() == 'constant')
        _setRowVisible(self._scatterSootPanel, self._scatterCEdit,
                       self._scatterModelCombo.currentData() == 'constant')
        # The raw-dictionary fields only do anything when their model selects
        # them; showing them otherwise is what let a filled-in field look
        # effective while the writer ignored it.
        _setRowVisible(self._expertPanel, self._absExpertRaw, absModel == 'expertRaw')
        _setRowVisible(self._expertPanel, self._scatterExpertRaw,
                       self._scatterModelCombo.currentData() == 'expertRaw')
        _setRowVisible(self._scatterSootPanel, self._sootNuSootEdit,
                       self._sootModelCombo.currentData() == 'mixtureFraction')
        _setRowVisible(self._scatterSootPanel, self._sootWsootEdit,
                       self._sootModelCombo.currentData() == 'mixtureFraction')
        _setRowVisible(self._scatterSootPanel, self._sootCoeffsEdit,
                       self._sootModelCombo.currentData() == 'mixtureFraction')

    def _updateCloudAbsorptionEnabled(self):
        """Enable the cloud absorptionEmission item only when DPM is active.

        cloudAbsorptionEmission reads cloudNames from the active Lagrangian
        clouds; with DPM off there are none, so the case would abort with
        "keyword cloudNames is undefined" (or emit an empty list). Same gate the
        cloud SCATTER model needs.
        """
        try:
            from foamflow.base.model.DPM_model import DPMModelManager
            enabled = bool(DPMModelManager.properties().enabled)
        except (ImportError, LookupError, AttributeError, ValueError, TypeError):
            enabled = False
        model = self._absModelCombo.model()
        item = model.item(self._cloudOnlyAbsIndex) if hasattr(model, 'item') else None
        if item is not None:
            item.setEnabled(enabled)
        self._absModelCombo.setItemData(
            self._cloudOnlyAbsIndex,
            '' if enabled else self.tr(
                'Requires an active Lagrangian (DPM) cloud: the cloud names are '
                'derived from it.'),
            Qt.ToolTipRole)
        if not enabled and self._absModelCombo.currentData() == 'cloud':
            self._absModelCombo.setCurrentIndex(
                max(0, self._absModelCombo.findData('constant')))

    @staticmethod
    def _dbGet(db, xpath, default=''):
        try:
            return db.getValue(xpath) or default
        except LookupError:
            return default

    def _load(self):
        model = ModelsDB.getRadiationModel()
        if model == RadiationModel.P1:
            self._p1Radio.setChecked(True)
        elif model == RadiationModel.FVDOM:
            self._fvdomRadio.setChecked(True)
        elif model == RadiationModel.VIEW_FACTOR:
            self._viewFactorRadio.setChecked(True)
        elif model == RadiationModel.OPAQUE_SOLID:
            self._opaqueSolidRadio.setChecked(True)
        else:
            self._offRadio.setChecked(True)

        # fvDOM
        params = ModelsDB.getFvDOMParams()
        self._nPhiEdit.setText(str(params.get('nPhi', 2)))
        self._nThetaEdit.setText(str(params.get('nTheta', 2)))
        self._maxIterEdit.setText(str(params.get('maxIter', 10)))
        self._toleranceEdit.setText(str(params.get('tolerance', 1e-3)))

        # Absorption
        absParams = ModelsDB.getAbsorptionParams()
        idx = self._absModelCombo.findData(absParams.get('model', 'constant'))
        if idx >= 0:
            self._absModelCombo.setCurrentIndex(idx)
        self._absorptivityEdit.setText(str(absParams.get('absorptivity', 0.5)))
        self._emissivityEdit.setText(str(absParams.get('emissivity', 0.5)))

        # Solar Load
        solar_enabled = ModelsDB.getSolarLoadEnabled()
        self._solarEnabledCb.setChecked(solar_enabled)
        solar_params = ModelsDB.getSolarLoadParams()
        self._solarLatitude.setText(str(solar_params.get('latitude', 0.0)))
        self._solarLongitude.setText(str(solar_params.get('longitude', 0.0)))
        self._solarTimezone.setText(str(solar_params.get('timezone', 0.0)))
        self._solarDate.setText(solar_params.get('date', '2026-06-01'))
        self._solarTime.setText(solar_params.get('time', '12:00:00'))
        self._solarSunVector.setText(solar_params.get('sunVector', '(0 0 -1)'))
        self._solarDNI.setText(str(solar_params.get('DNI', 800.0)))
        self._solarDHI.setText(str(solar_params.get('DHI', 100.0)))
        self._solarGHI.setText(str(solar_params.get('GHI', 0.0)))
        self._solarAlbedo.setText(str(solar_params.get('albedo', 0.2)))
        self._solarSelfShadowing.setChecked(solar_params.get('selfShadowing', False))

        idx = self._solarModelCombo.findData(solar_params.get('sunMode', 'constantVector'))
        if idx >= 0:
            self._solarModelCombo.setCurrentIndex(idx)
        idx = self._solarShadowingMethod.findData(solar_params.get('shadowingMethod', 'fastProjected'))
        if idx >= 0:
            self._solarShadowingMethod.setCurrentIndex(idx)

        # View Factor
        vf_params = ModelsDB.getViewFactorParams()
        self._vfEnabledPatches.setText(vf_params.get('enabledPatches', ''))
        idx = self._vfDictMode.findData(vf_params.get('dictMode', 'auto'))
        if idx >= 0:
            self._vfDictMode.setCurrentIndex(idx)
        self._vfRunFaceAgglomerate.setChecked(vf_params.get('runFaceAgglomerate', False))
        self._vfRunViewFactorsGen.setChecked(vf_params.get('runViewFactorsGen', False))
        self._vfReuseExisting.setChecked(vf_params.get('reuseExisting', False))
        self._vfSmoothing.setChecked(vf_params.get('smoothing', False))
        self._vfConstantEmissivity.setChecked(vf_params.get('constantEmissivity', True))

        # Previously-unexposed fields (wired 2026-06-10): direct CoreDB reads
        db = coredb.CoreDB()
        RAD = ModelsDB.RADIATION_MODELS_XPATH
        self._solverFreqEdit.setText(self._dbGet(db, f'{RAD}/solverFreq', '1'))
        self._absGreyMeanLookUpTable.setText(
            self._dbGet(db, f'{RAD}/absorptionEmission/greyMean/lookUpTableFileName'))
        self._absGreyMeanRawCoeffs.setText(
            self._dbGet(db, f'{RAD}/absorptionEmission/greyMean/rawCoeffs'))
        self._absGreyMeanEhrrCoeff.setText(
            self._dbGet(db, f'{RAD}/absorptionEmission/greyMean/EhrrCoeff', '0.5'))
        self._constantEEdit.setText(
            self._dbGet(db, f'{RAD}/absorptionEmission/constant/E', '0'))
        self._absWideBandRawCoeffs.setText(
            self._dbGet(db, f'{RAD}/absorptionEmission/wideBand/rawCoeffs'))
        self._absExpertRaw.setText(self._dbGet(db, f'{RAD}/absorptionEmission/expertRaw'))
        self._scatterExpertRaw.setText(self._dbGet(db, f'{RAD}/scatter/expertRaw'))
        idx = self._scatterModelCombo.findData(self._dbGet(db, f'{RAD}/scatter/model', 'none'))
        if idx >= 0:
            self._scatterModelCombo.setCurrentIndex(idx)
        self._scatterSigmaEdit.setText(self._dbGet(db, f'{RAD}/scatter/constant/sigma', '0.0'))
        self._scatterCEdit.setText(self._dbGet(db, f'{RAD}/scatter/constant/C', '0.0'))
        idx = self._sootModelCombo.findData(self._dbGet(db, f'{RAD}/soot/model', 'none'))
        if idx >= 0:
            self._sootModelCombo.setCurrentIndex(idx)
        self._sootCoeffsEdit.setText(
            self._dbGet(db, f'{RAD}/soot/mixtureFraction/sootCoeffs'))
        self._sootNuSootEdit.setText(
            self._dbGet(db, f'{RAD}/soot/mixtureFraction/nuSoot', '0.055'))
        self._sootWsootEdit.setText(
            self._dbGet(db, f'{RAD}/soot/mixtureFraction/Wsoot', '12'))
        idx = self._solarTargetMode.findData(
            self._dbGet(db, f'{RAD}/solarLoad/targetMode', 'auto'))
        if idx >= 0:
            self._solarTargetMode.setCurrentIndex(idx)
        self._solarTargetPatches.setText(self._dbGet(db, f'{RAD}/solarLoad/targetPatches'))
        self._solarOccluderPatches.setText(self._dbGet(db, f'{RAD}/solarLoad/occluderPatches'))

        self._loadBoundariesTable()
        self._updateTabStates()
        self._updateRaysPreview()
        self._updateSubModelVisibility()
        self._updatePreprocessingPreview()

    def _loadBoundariesTable(self):
        self._boundariesTable.blockSignals(True)
        self._boundariesTable.setRowCount(0)
        self._boundariesTable.setColumnCount(0)

        headers = [self.tr("Boundary Patch"), self.tr("Type"), self.tr("Radiation BC"), self.tr("Emissivity")]
        self._boundariesTable.setColumnCount(len(headers))
        self._boundariesTable.setHorizontalHeaderLabels(headers)
        self._boundariesTable.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        db = coredb.CoreDB()
        regions = db.getRegions()
        row = 0
        for rname in regions:
            boundaries = db.getBoundaryConditions(rname)
            for bcid, name, ptype in boundaries:
                if ptype in [BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value, BoundaryType.WEDGE.value, BoundaryType.INTERFACE.value]:
                    continue

                self._boundariesTable.insertRow(row)

                name_item = QTableWidgetItem(name)
                name_item.setData(Qt.UserRole, str(bcid))
                name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._boundariesTable.setItem(row, 0, name_item)

                type_item = QTableWidgetItem(ptype)
                type_item.setFlags(type_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._boundariesTable.setItem(row, 1, type_item)

                xpath = BoundaryDB.getXPath(bcid)
                try:
                    rad_type = db.getValue(xpath + f'/{ptype}/radiation/type') or 'greyDiffusive'
                except LookupError:
                    rad_type = 'greyDiffusive'
                rad_type_item = QTableWidgetItem(rad_type)
                rad_type_item.setFlags(rad_type_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                rad_type_item.setToolTip(self.tr(
                    'Radiation BC type is determined automatically by the writer.'))
                rad_type_item.setForeground(Qt.GlobalColor.gray)
                self._boundariesTable.setItem(row, 2, rad_type_item)

                try:
                    emiss = db.getValue(xpath + f'/{ptype}/radiation/wallEmissivity') or '1'
                except LookupError:
                    emiss = '1'
                self._boundariesTable.setItem(row, 3, QTableWidgetItem(str(emiss)))

                row += 1

        self._boundariesTable.blockSignals(False)

    def _modelChanged(self, button, checked):
        if checked:
            self._updateTabStates()

    def _updateTabStates(self):
        isOff = self._offRadio.isChecked()
        isFvdom = self._fvdomRadio.isChecked()
        isVf = self._viewFactorRadio.isChecked()
        isOpaque = self._opaqueSolidRadio.isChecked()

        self.tabs.setTabEnabled(1, not isOff)
        self.tabs.setTabEnabled(2, not isOff)
        self.tabs.setTabEnabled(3, not isOff)
        self.tabs.setTabEnabled(4, not isOff)

        self._fvdomAdvancedGroup.setVisible(isFvdom)
        self._viewFactorGroup.setVisible(isVf)
        self._absorptionPanel.setVisible(not isOff and not isOpaque)
        self._scatterSootPanel.setVisible(not isOff and not isOpaque)
        self._expertGroup.setVisible(not isOff and not isOpaque)

        self._infoLabel.setText(self._guidedCardHtml())

    def _selectedModelKey(self):
        """Return the canonical radiation model key for the checked radio."""
        if self._p1Radio.isChecked():
            return 'P1'
        if self._fvdomRadio.isChecked():
            return 'fvDOM'
        if self._viewFactorRadio.isChecked():
            return 'viewFactor'
        if self._opaqueSolidRadio.isChecked():
            return 'opaqueSolid'
        return 'off'

    def _participatingPatchCount(self):
        text = self._vfEnabledPatches.text() if self._vfEnabledPatches else ''
        return len([p for p in text.replace(',', ' ').split() if p.strip()])

    def _guidedCardHtml(self):
        from foamflow.view.setup.models.radiation_model_info import render_radiation_model_html
        return render_radiation_model_html(
            self._selectedModelKey(),
            energy_on=ModelsDB.isEnergyModelOn(),
            participating_patches=self._participatingPatchCount(),
        )

    def _pickPatches(self, lineEdit, title):
        """Open the wall-patch picker and write the selection back into lineEdit."""
        from foamflow.view.widgets.patch_picker_dialog import PatchPickerDialog
        from foamflow.coredb.boundary_db import BoundaryType
        dlg = PatchPickerDialog(title, lineEdit.text(), parent=self,
                                types=[BoundaryType.WALL], separator=' ')
        if dlg.exec():
            lineEdit.setText(dlg.selected_patches())

    def _viewFactorSettings(self) -> dict:
        return {
            'enabledPatches': self._vfEnabledPatches.text(),
            'smoothing': self._vfSmoothing.isChecked(),
            'constantEmissivity': self._vfConstantEmissivity.isChecked(),
            'dictMode': self._vfDictMode.currentData(),
            'runFaceAgglomerate': self._vfRunFaceAgglomerate.isChecked(),
            'runViewFactorsGen': self._vfRunViewFactorsGen.isChecked(),
            'reuseExisting': self._vfReuseExisting.isChecked(),
        }

    def _updatePreprocessingPreview(self):
        from foamflow.view.setup.models.radiation_preprocessing import render_preprocessing_html
        if self._vfPreprocessLabel is not None:
            self._vfPreprocessLabel.setText(render_preprocessing_html(self._viewFactorSettings()))

    def _updateRaysPreview(self):
        try:
            nPhi = int(self._nPhiEdit.text())
            nTheta = int(self._nThetaEdit.text())
            total = 4 * nPhi * nTheta
            self._raysPreviewLabel.setText(f'{total} rays')
        except (ValueError, TypeError):
            self._raysPreviewLabel.setText('\u2014')

    def _tabChanged(self, index):
        if index == self.tabs.indexOf(self._diagnosticsPanel):
            self._updatePreview()
            self._updateValidation()

    def _persistCurrentSettings(self):
        # Temp persist helper for preview/validation
        with coredb.CoreDB() as db:
            if self._p1Radio.isChecked():
                ModelsDB.setRadiationModel(RadiationModel.P1, db=db)
            elif self._fvdomRadio.isChecked():
                ModelsDB.setRadiationModel(RadiationModel.FVDOM, db=db)
            elif self._viewFactorRadio.isChecked():
                ModelsDB.setRadiationModel(RadiationModel.VIEW_FACTOR, db=db)
            elif self._opaqueSolidRadio.isChecked():
                ModelsDB.setRadiationModel(RadiationModel.OPAQUE_SOLID, db=db)
            else:
                ModelsDB.setRadiationModel(RadiationModel.OFF, db=db)

    def _updatePreview(self):
        target = self._previewTargetCombo.currentData()
        self._previewText.clear()
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        try:
            content = ""
            with coredb.temp_snapshot():
                self._persistCurrentSettings()
                if target == "constant/radiationProperties":
                    from foamflow.openfoam.constant.radiation_properties import RadiationProperties
                    writer = RadiationProperties("region0")
                    writer.build()
                    content = str(FoamFileGenerator(writer._data, header=writer._header))
            self._previewText.setPlainText(content)
        except Exception as e:
            self._previewText.setPlainText(f"<Preview Generation Error: {e}>")

    def _updateValidation(self):
        self._diagnosticsPanel.clearValidation()

        isOff = self._offRadio.isChecked()
        if isOff:
            self._diagnosticsPanel.addValidationSuccess(
                self.tr("Success: Radiation model is off.")
            )
            return

        errors = []
        warnings = []

        if not ModelsDB.isEnergyModelOn():
            errors.append(self.tr("Error: Radiation is active but Energy model is disabled."))

        for err in errors:
            self._diagnosticsPanel.addValidationError(err)
        for warn in warnings:
            self._diagnosticsPanel.addValidationWarning(warn)

        if not errors and not warnings:
            self._diagnosticsPanel.addValidationSuccess(
                self.tr("Success: Radiation configuration is valid.")
            )

    def accept(self):
        try:
            nPhi = int(self._nPhiEdit.text())
            nTheta = int(self._nThetaEdit.text())
            maxIter = int(self._maxIterEdit.text())
            tolerance = float(self._toleranceEdit.text())
            absorptivity = float(self._absorptivityEdit.text())
            emissivity = float(self._emissivityEdit.text())
            latitude = float(self._solarLatitude.text())
            longitude = float(self._solarLongitude.text())
            timezone = float(self._solarTimezone.text())
            dni = float(self._solarDNI.text())
            dhi = float(self._solarDHI.text())
            ghi = float(self._solarGHI.text())
            albedo = float(self._solarAlbedo.text())
            solverFreq = max(1, int(self._solverFreqEdit.text() or 1))
            float(self._scatterSigmaEdit.text() or 0.0)
            float(self._scatterCEdit.text() or 0.0)
        except (ValueError, TypeError) as ex:
            logger.warning('Invalid parameter value: %s', ex)
            QMessageBox.warning(
                self, self.tr('Radiation'),
                self.tr('Invalid parameter value. Please enter valid integers/floats.'))
            return

        # 'expertRaw' means "the dictionary below IS the model". Saved empty,
        # the writer has nothing to emit and falls back to `none` -- radiation
        # silently switched off, with the dialog still showing Expert. Refuse
        # the save instead of producing a case the user did not ask for.
        for combo, field, what in (
                (self._absModelCombo, self._absExpertRaw, self.tr('Absorption / Emission')),
                (self._scatterModelCombo, self._scatterExpertRaw, self.tr('Scatter'))):
            if combo.currentData() == 'expertRaw' and not field.text().strip():
                QMessageBox.warning(
                    self, self.tr('Radiation'),
                    self.tr('%s is set to Expert (raw dictionary) but the raw '
                            'dictionary is empty. Enter the dictionary, or '
                            'choose a different model.') % what)
                return

        if self._p1Radio.isChecked():
            model = RadiationModel.P1
        elif self._fvdomRadio.isChecked():
            model = RadiationModel.FVDOM
        elif self._viewFactorRadio.isChecked():
            model = RadiationModel.VIEW_FACTOR
        elif self._opaqueSolidRadio.isChecked():
            model = RadiationModel.OPAQUE_SOLID
        else:
            model = RadiationModel.OFF

        # RADIATION NEEDS THE ENERGY EQUATION, and the guard used to exist only
        # in the other direction: the energy dialog refuses "Not include" while
        # radiation is on, but nothing stopped radiation being switched on while
        # energy was off.
        #
        # With energy off the case resolves to a solver module that constructs no
        # basicThermo -- incompressibleFluid -- and constant/fvModels still gets
        # a `radiation` entry, because the writer keys off isRadiationModelOn()
        # alone. v13 then aborts at solver construction:
        #
        #     Foam::fv::radiation::radiation(...)
        #       -> objectRegistry::lookupObject<basicThermo>  FOAM aborting
        #
        # Nothing warned at any point: the case generated cleanly, every
        # dictionary parsed, and the contract gate passed. Refuse the save here
        # instead, the same way the expertRaw check above does.
        if model != RadiationModel.OFF and not ModelsDB.isEnergyModelOn():
            QMessageBox.warning(
                self, self.tr('Radiation'),
                self.tr('Radiation is solved from the temperature field, so the '
                        'Energy Model must be included. With energy off the case '
                        'runs on a solver that carries no thermodynamics and '
                        'OpenFOAM aborts while constructing the radiation model.'
                        '\n\nInclude the Energy Model first, or set Radiation '
                        'to Off.'))
            return

        with coredb.CoreDB() as db:
            ModelsDB.setRadiationModel(model, db=db)

            if model != RadiationModel.OFF:
                ModelsDB.setAbsorptionParams(
                    model=self._absModelCombo.currentData(),
                    absorptivity=absorptivity,
                    emissivity=emissivity,
                    db=db
                )

            if model == RadiationModel.FVDOM:
                ModelsDB.setFvDOMParams(
                    nPhi=nPhi,
                    nTheta=nTheta,
                    maxIter=maxIter,
                    tolerance=tolerance,
                    db=db
                )

            # Solar Load
            ModelsDB.setSolarLoadEnabled(self._solarEnabledCb.isChecked(), db=db)
            ModelsDB.setSolarLoadParams({
                'sunMode': self._solarModelCombo.currentData(),
                'latitude': latitude,
                'longitude': longitude,
                'timezone': timezone,
                'date': self._solarDate.text(),
                'time': self._solarTime.text(),
                'sunVector': self._solarSunVector.text(),
                'DNI': dni,
                'DHI': dhi,
                'GHI': ghi,
                'albedo': albedo,
                'selfShadowing': self._solarSelfShadowing.isChecked(),
                'shadowingMethod': self._solarShadowingMethod.currentData()
            }, db=db)

            # Previously-unexposed fields (wired 2026-06-10): direct CoreDB writes
            RAD = ModelsDB.RADIATION_MODELS_XPATH

            def _dbSet(xpath, value):
                try:
                    db.setValue(xpath, str(value))
                except LookupError:
                    logger.warning('xpath missing in project config, skipped: %s', xpath)

            _dbSet(f'{RAD}/solverFreq', solverFreq)
            _dbSet(f'{RAD}/absorptionEmission/greyMean/lookUpTableFileName',
                   self._absGreyMeanLookUpTable.text())
            _dbSet(f'{RAD}/absorptionEmission/greyMean/rawCoeffs',
                   self._absGreyMeanRawCoeffs.text())
            _dbSet(f'{RAD}/absorptionEmission/greyMean/EhrrCoeff',
                   self._absGreyMeanEhrrCoeff.text())
            _dbSet(f'{RAD}/absorptionEmission/constant/E', self._constantEEdit.text())
            _dbSet(f'{RAD}/absorptionEmission/wideBand/rawCoeffs',
                   self._absWideBandRawCoeffs.text())
            _dbSet(f'{RAD}/absorptionEmission/expertRaw', self._absExpertRaw.text())
            _dbSet(f'{RAD}/scatter/model', self._scatterModelCombo.currentData())
            _dbSet(f'{RAD}/scatter/constant/sigma', self._scatterSigmaEdit.text() or '0.0')
            _dbSet(f'{RAD}/scatter/constant/C', self._scatterCEdit.text() or '0.0')
            _dbSet(f'{RAD}/scatter/expertRaw', self._scatterExpertRaw.text())
            _dbSet(f'{RAD}/soot/model', self._sootModelCombo.currentData())
            _dbSet(f'{RAD}/soot/mixtureFraction/sootCoeffs', self._sootCoeffsEdit.text())
            _dbSet(f'{RAD}/soot/mixtureFraction/nuSoot', self._sootNuSootEdit.text())
            _dbSet(f'{RAD}/soot/mixtureFraction/Wsoot', self._sootWsootEdit.text())
            _dbSet(f'{RAD}/solarLoad/targetMode', self._solarTargetMode.currentData())
            _dbSet(f'{RAD}/solarLoad/targetPatches', self._solarTargetPatches.text())
            _dbSet(f'{RAD}/solarLoad/occluderPatches', self._solarOccluderPatches.text())

            # View Factor
            ModelsDB.setViewFactorParams({
                'enabledPatches': self._vfEnabledPatches.text(),
            'smoothing': self._vfSmoothing.isChecked(),
            'constantEmissivity': self._vfConstantEmissivity.isChecked(),
                'dictMode': self._vfDictMode.currentData(),
                'runFaceAgglomerate': self._vfRunFaceAgglomerate.isChecked(),
                'runViewFactorsGen': self._vfRunViewFactorsGen.isChecked(),
                'reuseExisting': self._vfReuseExisting.isChecked()
            }, db=db)

            # Save boundaries
            for row in range(self._boundariesTable.rowCount()):
                bcid_item = self._boundariesTable.item(row, 0)
                if not bcid_item:
                    continue
                bcid = bcid_item.data(Qt.UserRole)
                ptype = self._boundariesTable.item(row, 1).text()
                emiss_val = self._boundariesTable.item(row, 3).text()

                # Only save emissivity for wall boundary conditions
                if ptype == 'wall':
                    xpath = BoundaryDB.getXPath(bcid)
                    # Ensure path element exists
                    if not db.exists(f'{xpath}/wall/radiation'):
                        db.addElementFromString(f'{xpath}/wall', '<radiation xmlns="https://foamflow.org"/>')
                    if not db.exists(f'{xpath}/wall/radiation/wallEmissivity'):
                        db.addElementFromString(f'{xpath}/wall/radiation', '<wallEmissivity xmlns="https://foamflow.org"/>')
                    db.setValue(f'{xpath}/wall/radiation/wallEmissivity', emiss_val)

        super().accept()

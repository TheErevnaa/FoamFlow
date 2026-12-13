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

from foamflow.coredb import coredb, libdb
from foamflow.coredb.models_db import ModelsDB, RadiationModel
from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.setup.models.literal_tab_widget import LiteralAmpersandTabWidget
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
        self.tabs = LiteralAmpersandTabWidget(self)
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
        modelTab = QWidget(objectName='modelTab')
        modelTabLayout = QVBoxLayout(modelTab)

        # --- Model Selection ---
        modelGroup = QGroupBox(self.tr('Radiation Model'), objectName='radiationModelGroup')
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
        themedStyle(p1Desc, lambda: f'color: {status_colors.muted()}; margin-left: 20px;')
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
        themedStyle(fvdomDesc, lambda: f'color: {status_colors.muted()}; margin-left: 20px;')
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
        themedStyle(vfDesc, lambda: f'color: {status_colors.muted()}; margin-left: 20px;')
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
        themedStyle(opaqueDesc, lambda: f'color: {status_colors.muted()}; margin-left: 20px;')
        self._modelDescriptionLabels.append(opaqueDesc)
        modelLayout.addWidget(opaqueDesc)


        # --- Absorption / Emission Panel ---
        self._absorptionPanel = QGroupBox(self.tr('Absorption / Emission'), objectName='absorptionPanel')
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

        # greyMean / greyMeanCombustion sub-model parameters.
        # xpaths: …/absorptionEmission/greyMean/{lookUpTableFileName,
        # rawCoeffs,EhrrCoeff}. FF-0121: both writer branches read the table
        # and the species; only greyMeanCombustion reads EhrrCoeff (as v13
        # does).
        self._absGreyMeanLookUpTable = QLineEdit()
        self._absGreyMeanLookUpTable.setObjectName('absGreyMeanLookUpTable')
        self._absGreyMeanLookUpTable.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → greyMeanCoeffs or '
            'greyMeanCombustionCoeffs/lookUpTableFileName'))
        self._absGreyMeanRawCoeffs = QLineEdit()
        self._absGreyMeanRawCoeffs.setObjectName('absGreyMeanRawCoeffs')
        self._absGreyMeanRawCoeffs.setToolTip(self.tr(
            'Raw species coefficient sub-dictionaries, merged into '
            'greyMeanCoeffs or greyMeanCombustionCoeffs (expert).'))
        self._absGreyMeanEhrrCoeff = QLineEdit('0.5')
        self._absGreyMeanEhrrCoeff.setObjectName('absGreyMeanEhrrCoeff')
        self._absGreyMeanEhrrCoeff.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → '
            'greyMeanCombustionCoeffs/EhrrCoeff (heat-release-rate '
            'emission contribution coefficient).'))
        absLayout.addRow(self.tr('Look-up Table File (greyMean, greyMeanCombustion):'), self._absGreyMeanLookUpTable)
        absLayout.addRow(self.tr('Raw Coefficients (greyMean, greyMeanCombustion):'), self._absGreyMeanRawCoeffs)
        absLayout.addRow(self.tr('Ehrr Coefficient (greyMeanCombustion):'), self._absGreyMeanEhrrCoeff)

        # wideBand sub-model parameters (visible when model == wideBand)
        # xpath: …/absorptionEmission/wideBand/rawCoeffs
        self._absWideBandRawCoeffs = QLineEdit()
        self._absWideBandRawCoeffs.setObjectName('absWideBandRawCoeffs')
        self._absWideBandRawCoeffs.setToolTip(self.tr(
            'Raw band coefficient dictionary for wideBand (expert).'))
        absLayout.addRow(self.tr('Raw Coefficients (wideBand):'), self._absWideBandRawCoeffs)


        # --- Scattering & Soot Panel ---
        # xpaths: …/scatter/{model,constant/sigma,expertRaw}, …/soot/{model,mixtureFraction/nuSoot,Wsoot}
        self._scatterSootPanel = QGroupBox(self.tr('Scattering && Soot'), objectName='scatterSootPanel')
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


        # --- Expert Raw Overrides (collapsed by default, Fluent "Expert" style) ---
        # xpaths: …/absorptionEmission/expertRaw, …/scatter/expertRaw
        self._expertGroup = CollapsibleGroup(
            self.tr('Expert Raw Dictionary Overrides'), 'radiationExpertOverrides', self)
        self._expertPanel = QWidget(objectName='expertPanel')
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
        themedStyle(self._infoLabel, lambda: f'color: {status_colors.muted()}; padding: 4px;')

        modelColumns = ResponsiveGridWidget(breakpoint=700)
        modelLeft = QWidget(objectName='modelLeftColumn')
        modelLeftLayout = QVBoxLayout(modelLeft)
        modelLeftLayout.setContentsMargins(0, 0, 0, 0)
        modelLeftLayout.addWidget(modelGroup)
        modelLeftLayout.addWidget(self._infoLabel)
        modelLeftLayout.addStretch()
        modelRight = QWidget(objectName='modelRightColumn')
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
        boundariesTab = QWidget(objectName='boundariesTab')
        boundariesLayout = QVBoxLayout(boundariesTab)
        self._boundariesTable = QTableWidget()
        boundariesLayout.addWidget(self._boundariesTable)
        self.tabs.addTab(boundariesTab, self.tr("Boundaries"))

        # 3. Solar Load Tab
        solarTab = QWidget(objectName='solarTab')
        solarScroll = QScrollArea(solarTab)
        solarScroll.setWidgetResizable(True)
        solarScrollContent = QWidget(objectName='solarScrollContent')
        solarScrollLayout = QVBoxLayout(solarScrollContent)

        solarGroup = QGroupBox(self.tr("Solar Load"), objectName='solarGroup')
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
        solarForm.addRow(self.tr("Latitude [deg, north +]:"), self._solarLatitude)
        solarForm.addRow(self.tr("Longitude [deg, east +]:"), self._solarLongitude)
        solarForm.addRow(self.tr("UTC Offset [h, east +]:"), self._solarTimezone)

        self._solarDate = QLineEdit("2026-06-01")
        self._solarDate.setObjectName('solarDate')
        self._solarTime = QLineEdit("12:00:00")
        self._solarTime.setObjectName('solarTime')
        self._solarSunVector = QLineEdit("(0 0 -1)")
        self._solarSunVector.setObjectName('solarSunVector')
        solarForm.addRow(self.tr("Local Date (YYYY-MM-DD):"), self._solarDate)
        solarForm.addRow(self.tr("Local Clock Time at the UTC Offset (HH:MM:SS):"), self._solarTime)
        solarForm.addRow(self.tr("Sun Vector (sun to surface, mesh coordinates):"), self._solarSunVector)

        # FA-A75-4: the mesh orientation. The date/time sun direction is turned
        # into mesh coordinates with North and Up; Up also splits the diffuse
        # sky from the ground-reflected part.
        self._solarNorth = QLineEdit("(0 1 0)")
        self._solarNorth.setObjectName('solarNorthVector')
        self._solarNorth.setToolTip(self.tr(
            'The mesh direction that points geographic north (used in the '
            'Time, Date and Location mode).'))
        self._solarUp = QLineEdit("(0 0 1)")
        self._solarUp.setObjectName('solarUpVector')
        self._solarUp.setToolTip(self.tr('The mesh direction that points up (away from the ground).'))
        solarForm.addRow(self.tr("North Direction (mesh):"), self._solarNorth)
        solarForm.addRow(self.tr("Up Direction (mesh):"), self._solarUp)

        self._solarDNI = QLineEdit("800.0")
        self._solarDNI.setObjectName('solarDNI')
        self._solarDHI = QLineEdit("100.0")
        self._solarDHI.setObjectName('solarDHI')
        # FA-A75-7: the Global Horizontal Irradiance is computed,
        # GHI = DNI cos(zenith) + DHI, so the three values describe one sky.
        self._solarGHI = QLabel()
        self._solarGHI.setObjectName('solarGHI')
        self._solarAlbedo = QLineEdit("0.2")
        self._solarAlbedo.setObjectName('solarAlbedo')
        solarForm.addRow(self.tr("Direct Normal Irradiance (DNI):"), self._solarDNI)
        solarForm.addRow(self.tr("Diffuse Horizontal Irradiance (DHI):"), self._solarDHI)
        solarForm.addRow(self.tr("Global Horizontal Irradiance (computed):"), self._solarGHI)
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
        # Only the methods the solar writer computes are listed (ModelsDB.SOLAR_SHADOWING_METHODS).
        solarForm.addRow(self.tr("Shadowing Method:"), self._solarShadowingMethod)

        # Target / occluder patch selection
        # xpaths: …/solarLoad/{targetMode,targetPatches,occluderPatches}
        self._solarTargetMode = QComboBox()
        self._solarTargetMode.setObjectName('solarLoadTargetMode')
        for value, text in (('auto', 'Auto'), ('viewFactor', 'View Factor'),
                            ('P1', 'P1')):  # the two models that carry solar load
            self._solarTargetMode.addItem(text, value)
        self._solarTargetMode.setToolTip(self.tr(
            'A check, not a switch: the solar load always goes to the radiation model '
            'selected above. Auto accepts it; naming the other model refuses the save.'))
        solarForm.addRow(self.tr("Target Mode:"), self._solarTargetMode)

        self._solarTargetPatches = QLineEdit()
        self._solarTargetPatches.setObjectName('solarTargetPatches')
        self._solarTargetPatches.setToolTip(self.tr(
            'Walls receiving solar flux (space separated). Empty: every wall whose '
            'thermal condition can take it.'))
        solarTargetBtn = QPushButton(self.tr("Select…"))
        solarTargetBtn.setObjectName('setupUiSolarTargetBtn')
        solarTargetBtn.clicked.connect(
            lambda: self._pickPatches(self._solarTargetPatches, self.tr("Solar Target Patches"), solar=True))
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
            lambda: self._pickPatches(self._solarOccluderPatches, self.tr("Solar Occluder Patches"), solar=True))
        solarOccluderRow = QHBoxLayout()
        solarOccluderRow.addWidget(self._solarOccluderPatches)
        solarOccluderRow.addWidget(solarOccluderBtn)
        solarForm.addRow(self.tr("Occluder Patches:"), solarOccluderRow)

        # FA-A75-4: which side of a target wall the sun reaches.
        self._solarFluidSidePatches = QLineEdit()
        self._solarFluidSidePatches.setObjectName('solarFluidSidePatches')
        self._solarFluidSidePatches.setToolTip(self.tr(
            'Target walls lit from the fluid side (an outdoor domain: ground, '
            'building surfaces in the air). Any other target is lit from the '
            'side outside the fluid (a room envelope whose other side is outdoors).'))
        solarFluidSideBtn = QPushButton(self.tr("Select…"))
        solarFluidSideBtn.setObjectName('setupUiSolarFluidSideBtn')
        solarFluidSideBtn.clicked.connect(
            lambda: self._pickPatches(self._solarFluidSidePatches, self.tr("Lit From the Fluid Side"),
                                      solar='plain'))  # SOLAR-D7: plain walls only
        solarFluidSideRow = QHBoxLayout()
        solarFluidSideRow.addWidget(self._solarFluidSidePatches)
        solarFluidSideRow.addWidget(solarFluidSideBtn)
        solarForm.addRow(self.tr("Lit From the Fluid Side:"), solarFluidSideRow)

        # FA-A75-1/-2/-3: how the solar heat reaches OpenFOAM (the user's choice).
        self._solarHeatRoute = QComboBox()
        self._solarHeatRoute.setObjectName('solarHeatRoute')
        self._solarHeatRoute.setToolTip(self.tr(
            'Wall heat source: the absorbed flux is added to the wall temperature '
            'condition (any radiation model or none). Through viewFactor: the '
            'incident flux is given to the viewFactor model, which absorbs it with '
            'the wall emissivity and reflects the rest to the other surfaces.'))
        solarForm.addRow(self.tr("Heat Route:"), self._solarHeatRoute)

        # FA-A75-9: a moving sun over a transient run.
        self._solarFollowSun = QCheckBox(self.tr("Follow the sun over a transient run"))
        self._solarFollowSun.setObjectName('solarFollowSun')
        solarForm.addRow(self._solarFollowSun)
        self._solarSunInterval = QLineEdit("900")
        self._solarSunInterval.setObjectName('solarSunUpdateInterval')
        solarForm.addRow(self.tr("Sun Update Interval [s]:"), self._solarSunInterval)

        # FA-A75-6: the solar absorptivity of each wall (not its long-wave emissivity).
        self._solarAbsorptivityTable = QTableWidget()
        self._solarAbsorptivityTable.setObjectName('solarAbsorptivityTable')
        # FA-A75-8: a wall with a solar transmissivity above 0 is glazing.
        self._solarAbsorptivityTable.setToolTip(self.tr(
            'Solar Transmissivity: 0 = opaque. Above 0 the wall is glazing: that share '
            'of the direct sun passes it to the surfaces behind (Fast Projected '
            'shadowing), the absorptivity share heats the glazing, the rest is reflected.'))
        solarForm.addRow(QLabel(self.tr("Solar Absorptivity and Transmissivity per Wall:")))
        solarForm.addRow(self._solarAbsorptivityTable)

        self._solarNote = QLabel()
        self._solarNote.setObjectName('solarAssumptions')
        self._solarNote.setWordWrap(True)
        themedStyle(self._solarNote, lambda: f'color: {status_colors.muted()}; padding: 4px;')
        solarForm.addRow(self._solarNote)

        solarScrollLayout.addWidget(solarGroup)
        solarScrollLayout.addStretch()
        solarScroll.setWidget(solarScrollContent)

        solarTabLayout = QVBoxLayout(solarTab)
        solarTabLayout.addWidget(solarScroll)
        self.tabs.addTab(solarTab, self.tr("Solar Load"))

        # 4. Numerics & View Factor Tab
        numericsTab = QWidget(objectName='numericsTab')
        numericsScroll = QScrollArea(numericsTab)
        numericsScroll.setWidgetResizable(True)
        numericsScrollContent = QWidget(objectName='numericsScrollContent')
        numericsScrollLayout = QVBoxLayout(numericsScrollContent)

        # fvDOM advanced settings (test checks _raysPreviewLabel, _nPhiEdit, _nThetaEdit)
        self._fvdomAdvancedGroup = QGroupBox(self.tr("fvDOM Advanced Ray Settings"), objectName='fvdomAdvancedGroup')
        fvdomForm = QFormLayout(self._fvdomAdvancedGroup)

        self._nPhiEdit = QLineEdit('2')
        self._nPhiEdit.setObjectName('nPhiEdit')
        self._nThetaEdit = QLineEdit('2')
        self._nThetaEdit.setObjectName('nThetaEdit')
        self._maxIterEdit = QLineEdit('50')
        self._maxIterEdit.setObjectName('maxIterEdit')
        self._toleranceEdit = QLineEdit('0')
        self._toleranceEdit.setObjectName('toleranceEdit')
        self._raysPreviewLabel = QLabel()
        themedStyle(self._raysPreviewLabel, lambda: f'color: {status_colors.muted()}; font-weight: bold;')

        fvdomForm.addRow(self.tr('nPhi (azimuthal divisions):'), self._nPhiEdit)
        fvdomForm.addRow(self.tr('nTheta (polar divisions):'), self._nThetaEdit)
        fvdomForm.addRow(self.tr('Max Iterations:'), self._maxIterEdit)
        fvdomForm.addRow(self.tr('Convergence Tolerance:'), self._toleranceEdit)
        fvdomForm.addRow(self.tr('Total Rays (3D):'), self._raysPreviewLabel)

        numericsScrollLayout.addWidget(self._fvdomAdvancedGroup)

        # Global radiation solver control — xpath: …/solverFreq
        solverControlGroup = QGroupBox(self.tr('Solver Control'), objectName='solverControlGroup')
        solverControlForm = QFormLayout(solverControlGroup)
        self._solverFreqEdit = QLineEdit('1')
        self._solverFreqEdit.setObjectName('solverFreqEdit')
        self._solverFreqEdit.setToolTip(self.tr(
            'OpenFOAM: radiationProperties → solverFreq.\n'
            'Solve radiation every N flow iterations (1 = every iteration).'))
        solverControlForm.addRow(self.tr('Solver Frequency (iterations):'), self._solverFreqEdit)
        numericsScrollLayout.addWidget(solverControlGroup)
        self._solverControlGroup = solverControlGroup

        # View Factor settings
        self._viewFactorGroup = QGroupBox(self.tr("View Factor Settings"), objectName='viewFactorGroup')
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
        themedStyle(self._vfPreprocessLabel, lambda: f'color: {status_colors.muted()}; padding: 4px;')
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
        self._diagnosticsPanel = ModelDiagnosticsPanel(self, objectName='radiationDiagnosticsPanel')
        self._previewTargetCombo = self._diagnosticsPanel.target_combo
        for rname in (coredb.CoreDB().getRegions() or ['']):  # FA-RC2-17: the case's own regions
            self._previewTargetCombo.addItem(
                f"constant/{rname}/radiationProperties" if rname else "constant/radiationProperties", rname)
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
        self._showUnits()

        # Buttons
        buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttonBox.accepted.connect(self.accept)
        buttonBox.rejected.connect(self.reject)
        mainLayout.addWidget(buttonBox)

    # FA-RL9-3: the unit of each numeric entry, from view/field_units.py,
    # appended to its tooltip (the dialog never asked for them before).
    _UNIT_WIDGETS = (
        ('_absorptivityEdit', '/absorptionEmission/constant/absorptivity'),
        ('_emissivityEdit', '/absorptionEmission/constant/emissivity'),
        ('_constantEEdit', '/absorptionEmission/constant/E'),
        ('_scatterSigmaEdit', '/scatter/constant/sigma'),
        ('_nPhiEdit', '/fvDOM/nPhi'),
        ('_nThetaEdit', '/fvDOM/nTheta'),
        ('_maxIterEdit', '/fvDOM/maxIter'),
        ('_toleranceEdit', '/fvDOM/tolerance'),
        ('_solarDNI', '/solarLoad/DNI'),
        ('_solarDHI', '/solarLoad/DHI'),
        ('_solarAlbedo', '/solarLoad/albedo'),
        ('_solarLatitude', '/solarLoad/latitude'),
        ('_solarLongitude', '/solarLoad/longitude'),
        ('_solarTimezone', '/solarLoad/timezone'),
    )

    def _showUnits(self):
        from foamflow.view.field_units import get_unit_for_xpath
        for name, xpath in self._UNIT_WIDGETS:
            widget = getattr(self, name, None)
            unit = get_unit_for_xpath(xpath)
            if widget is None or not unit:
                continue
            tip = widget.toolTip()
            widget.setToolTip(f'{tip}\n[{unit}]' if tip else f'[{unit}]')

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
        for w in (self._solarDNI, self._solarDHI, self._solarSunVector, self._solarUp,
                  self._solarNorth, self._solarLatitude, self._solarLongitude,
                  self._solarTimezone, self._solarDate, self._solarTime):
            w.textChanged.connect(lambda _=None: self._updateSolarState())
        for w in (self._solarModelCombo, self._solarHeatRoute):
            w.currentIndexChanged.connect(lambda _=None: self._updateSolarState())
        self._solarFollowSun.toggled.connect(lambda _=None: self._updateSolarState())

    def _updateSubModelVisibility(self):
        """Selection-then-detail: only the chosen sub-model's parameters are shown."""
        def _setRowVisible(formPanel, widget, visible):
            widget.setVisible(visible)
            label = formPanel.layout().labelForField(widget)
            if label is not None:
                label.setVisible(visible)

        self._updateCloudAbsorptionEnabled()
        absModel = self._absModelCombo.currentData()
        # FF-0121: a row is shown exactly when the chosen model's writer
        # reads its leaf.
        greyMeanFamily = absModel in ('greyMean', 'greyMeanCombustion')
        _setRowVisible(self._absorptionPanel, self._absGreyMeanLookUpTable, greyMeanFamily)
        _setRowVisible(self._absorptionPanel, self._absGreyMeanRawCoeffs, greyMeanFamily)
        _setRowVisible(self._absorptionPanel, self._absGreyMeanEhrrCoeff, absModel == 'greyMeanCombustion')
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
        # FA-RA-7: cloud scatter reads the active clouds too (cloudScatter.C:60,88).
        _gateComboItem(self._scatterModelCombo, 'cloud', enabled, '' if enabled else self.tr(
            'Requires an active Lagrangian (DPM) cloud: the cloud names are derived from it.'), 'none')
        # FA-RA-14: the combustion sub-models only with multicomponentFluid and
        # the combustion model they read.
        from foamflow.services.radiation_validation_service import combustion_radiation_problem
        for combo, value, fallback in ((self._absModelCombo, 'greyMeanCombustion', 'greyMean'),
                                       (self._absModelCombo, 'wideBandCombustion', 'wideBand'),
                                       (self._sootModelCombo, 'mixtureFraction', 'none')):
            problem = combustion_radiation_problem(value)
            _gateComboItem(combo, value, not problem, self.tr(problem) if problem else '', fallback)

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
        self._maxIterEdit.setText(str(params.get('maxIter', 50)))
        self._toleranceEdit.setText(str(params.get('tolerance', 0)))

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
        self._solarNorth.setText(solar_params.get('northVector', '(0 1 0)'))
        self._solarUp.setText(solar_params.get('upVector', '(0 0 1)'))
        self._solarFluidSidePatches.setText(solar_params.get('fluidSidePatches', ''))
        self._solarFollowSun.setChecked(bool(solar_params.get('followSun', False)))
        self._solarSunInterval.setText(f"{float(solar_params.get('sunUpdateInterval', 900.0)):g}")
        self._savedHeatRoute = solar_params.get('heatRoute', 'wallHeatSource')
        self._solarHeatRoute.clear()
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
        self._loadSolarAbsorptivityTable()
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
                if ptype in [BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value, BoundaryType.WEDGE.value, BoundaryType.INTERFACE.value] and not _writesEmissivity(db, bcid, ptype):  # RV-RAD-2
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

                # FA-RA-8: the writers read an emissivity only for walls and
                # coupled walls (/wall/radiation/wallEmissivity, radiation_g/qr/
                # idefault); every other patch is written with emissivity 1.
                if _writesEmissivity(db, bcid, ptype):  # RV-RAD-2: a region interface too
                    try:
                        emiss = db.getValue(xpath + '/wall/radiation/wallEmissivity') or '1'
                    except LookupError:
                        emiss = '1'
                    self._boundariesTable.setItem(row, 3, QTableWidgetItem(str(emiss)))
                else:
                    emiss_item = QTableWidgetItem('1')
                    emiss_item.setFlags(emiss_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    emiss_item.setForeground(Qt.GlobalColor.gray)
                    emiss_item.setToolTip(self.tr('An open boundary is written with emissivity 1.'))
                    self._boundariesTable.setItem(row, 3, emiss_item)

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
        # FA-A75: the wall heat source carries solar load with any radiation
        # model or none, so the Solar Load tab is always shown; the viewFactor
        # route is offered only with the viewFactor model.
        self.tabs.setTabVisible(2, True)
        self._updateSolarRoutes(isVf)
        self.tabs.setTabEnabled(3, not isOff)
        self.tabs.setTabEnabled(4, not isOff)

        self._fvdomAdvancedGroup.setVisible(isFvdom)
        self._solverControlGroup.setVisible(not isOff)   # FA-A40-1: solverFreq lives on a tab off disables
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

    def _pickPatches(self, lineEdit, title, solar=False):
        """Open the wall-patch picker and write the selection back into lineEdit."""
        from foamflow.view.widgets.patch_picker_dialog import PatchPickerDialog
        from foamflow.coredb.boundary_db import BoundaryType
        types = ([BoundaryType.WALL] if solar == 'plain' else [BoundaryType.WALL, BoundaryType.THERMO_COUPLED_WALL, BoundaryType.INTERFACE]
                 if solar else view_factor_patch_types())
        dlg = PatchPickerDialog(title, lineEdit.text(), parent=self,
                                types=types, separator=' ')
        if dlg.exec():
            lineEdit.setText(dlg.selected_patches())

    def _updateSolarRoutes(self, isVf):
        """Offer "Through viewFactor" only with the viewFactor model."""
        combo = self._solarHeatRoute
        current = combo.currentData() if combo.count() else getattr(
            self, '_savedHeatRoute', 'wallHeatSource')
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(self.tr('Wall heat source'), 'wallHeatSource')
        if isVf:
            combo.addItem(self.tr('Through viewFactor'), 'viewFactor')
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)
        self._updateSolarState()

    def _solarParamsFromWidgets(self) -> dict:
        return {
            'sunMode': self._solarModelCombo.currentData(),
            'latitude': self._solarLatitude.text(),
            'longitude': self._solarLongitude.text(),
            'timezone': self._solarTimezone.text(),
            'date': self._solarDate.text(),
            'time': self._solarTime.text(),
            'sunVector': self._solarSunVector.text(),
            'northVector': self._solarNorth.text(),
            'upVector': self._solarUp.text(),
            'DNI': self._solarDNI.text(),
            'DHI': self._solarDHI.text(),
            'albedo': self._solarAlbedo.text(),
            'selfShadowing': self._solarSelfShadowing.isChecked(),
            'shadowingMethod': self._solarShadowingMethod.currentData(),
            'targetMode': self._solarTargetMode.currentData(),
            'targetPatches': self._solarTargetPatches.text(),
            'occluderPatches': self._solarOccluderPatches.text(),
            'fluidSidePatches': _plainSolarWalls(self._solarFluidSidePatches.text()),  # SOLAR-D7
            'heatRoute': self._solarHeatRoute.currentData() or 'wallHeatSource',
            'followSun': self._solarFollowSun.isChecked(),
            'sunUpdateInterval': self._solarSunInterval.text(),
        }

    def _updateSolarState(self):
        """Computed GHI, the follow-sun controls and the stated assumptions."""
        from foamflow.services.solar_load_service import SolarLoadService as S
        if self._solarHeatRoute is None or self._solarNote is None:
            return
        params = self._solarParamsFromWidgets()
        try:
            sun = S.resolve_sun_vector(params)
            _, _, up = S.mesh_frame(params)
            ghi = S.global_horizontal(sun, up, float(params['DNI']), float(params['DHI']))
            self._solarGHI.setText(f'{ghi:.1f} W/m²')
        except (ValueError, TypeError):
            self._solarGHI.setText('—')
        dateTime = params['sunMode'] == 'dateTimeLocation'
        wallRoute = params['heatRoute'] == 'wallHeatSource'
        self._solarFollowSun.setEnabled(dateTime and wallRoute)
        if not (dateTime and wallRoute) and self._solarFollowSun.isChecked():
            self._solarFollowSun.blockSignals(True)
            self._solarFollowSun.setChecked(False)
            self._solarFollowSun.blockSignals(False)
        self._solarSunInterval.setEnabled(self._solarFollowSun.isChecked())
        notes = [self.tr(
            'Each target wall gets one uniform value, the area-weighted mean of its face '
            'values (the total power in W is kept, its distribution over the wall is not: '
            'a half-shaded wall is heated evenly). Shadows are tested at each face centre '
            'only. The sky and ground parts are isotropic; each face gets the part of its sky and ground it sees, '
            'found with %d shadow rays (unshaded error below 0.1 %%), times the transmissivity of any glazing a ray crosses (shadowing None: not tested).') % S.DIFFUSE_RAYS]
        if wallRoute:
            notes.append(self.tr(
                'Wall heat source: the absorbed flux (solar absorptivity x incident) is '
                'added to the wall temperature condition. Reflected sunlight is not '
                'passed to other surfaces. For a wall lit from outside the fluid, the '
                'part that crosses the wall layers follows the steady sol-air balance; '
                'the heat capacity of the wall is not modelled. Fixed-temperature walls '
                'cannot take the flux.'))
        else:
            notes.append(self.tr(
                'Through viewFactor: the incident flux is written as qro = -incident. '
                'OpenFOAM absorbs it with the long-wave wall emissivity and reflects the '
                'rest to the other surfaces; the wall temperature conditions read qr.'))
        if self._solarFollowSun.isChecked():
            notes.append(self.tr(
                'Follow the sun: the sun position is updated every interval from the '
                'entered date and time; DNI and DHI keep their entered values while the '
                'sun is above the horizon and are 0 below it.'))
        else:
            notes.append(self.tr('The sun is fixed at the entered date and time for the whole run.'))
        self._solarNote.setText('\n\n'.join(notes))

    def _loadSolarAbsorptivityTable(self):
        from foamflow.services.solar_load_service import SolarLoadService
        table = self._solarAbsorptivityTable
        table.setRowCount(0)
        table.setColumnCount(4)
        table.setHorizontalHeaderLabels(
            [self.tr('Wall'), self.tr('Region'), self.tr('Solar Absorptivity'),
             self.tr('Solar Transmissivity')])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        db = coredb.CoreDB()
        try:
            walls = SolarLoadService.solar_walls(db)
        except LookupError:
            walls = {}
        for name in sorted(walls):
            for rname, bcid, _ in walls[name]:
                row = table.rowCount()
                table.insertRow(row)
                item = QTableWidgetItem(name)
                item.setData(Qt.UserRole, str(bcid))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, 0, item)
                region = QTableWidgetItem(rname or self.tr('(default)'))
                region.setFlags(region.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, 1, region)
                xpath = BoundaryDB.getXPath(bcid) + '/wall/radiation/solarAbsorptivity'
                value = self._dbGet(db, xpath, '0.7') if db.exists(xpath) else '0.7'
                table.setItem(row, 2, QTableWidgetItem(str(value)))
                xpath = BoundaryDB.getXPath(bcid) + '/wall/radiation/solarTransmissivity'
                value = self._dbGet(db, xpath, '0') if db.exists(xpath) else '0'
                table.setItem(row, 3, QTableWidgetItem(str(value)))

    def _solarAbsorptivities(self) -> dict:
        """{bcid: absorptivity} from the table, else ValueError."""
        out = {}
        table = self._solarAbsorptivityTable
        for row in range(table.rowCount()):
            name = table.item(row, 0).text()
            text = table.item(row, 2).text() if table.item(row, 2) else ''
            out[table.item(row, 0).data(Qt.UserRole)] = _finite(
                float(text), f'Solar absorptivity of {name}', low=0.0, high=1.0)
        return out

    def _solarTransmissivities(self) -> dict:
        """{bcid: transmissivity} from the table, else ValueError (FA-A75-8).

        Absorptivity + transmissivity of a wall is at most 1 (the rest is reflected).
        """
        out = {}
        absorbed = self._solarAbsorptivities()
        table = self._solarAbsorptivityTable
        for row in range(table.rowCount()):
            name = table.item(row, 0).text()
            bcid = table.item(row, 0).data(Qt.UserRole)
            text = table.item(row, 3).text() if table.item(row, 3) else ''
            tau = _finite(float(text or 0.0), f'Solar transmissivity of {name}', low=0.0, high=1.0)
            if absorbed[bcid] + tau > 1.0:
                raise ValueError(f'Solar absorptivity + transmissivity of {name} is '
                                 f'{absorbed[bcid] + tau:g}; it must be at most 1.')
            out[bcid] = tau
        return out

    def _solarGlazingNames(self) -> set:
        """Walls the table marks as glazing (transmissivity above 0); unparsable cells skipped."""
        names = set()
        table = self._solarAbsorptivityTable
        for row in range(table.rowCount()):
            try:
                if table.item(row, 3) and float(table.item(row, 3).text() or 0.0) > 0.0:
                    names.add(table.item(row, 0).text())
            except ValueError:
                pass
        return names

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

    def _selectedModelValue(self):
        """The RadiationModel value of the checked radio."""
        return ('p1' if self._p1Radio.isChecked() else 'fvdom' if self._fvdomRadio.isChecked()
                else 'viewfactor' if self._viewFactorRadio.isChecked()
                else 'opaqueSolid' if self._opaqueSolidRadio.isChecked() else 'off')

    def _updatePreview(self):
        target = self._previewTargetCombo.currentData()
        self._previewText.clear()
        from foamflow.commands import CommandError, session
        try:
            content = ""
            if target is not None:  # FA-RC2-17: the region of the chosen entry ("" single-region)
                content = session().call('models.radiation.preview',
                                         {'model': self._selectedModelValue(), 'region': target})['text']
            self._previewText.setPlainText(content)
        except CommandError as e:
            self._previewText.setPlainText(f"<Preview Generation Error: {e.cause or e}>")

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

        # FA-RA-12: the checks the save makes, shown before it.
        if self._fvdomRadio.isChecked():
            from foamflow.services.radiation_validation_service import fvdom_ray_divisions
            try:
                fvdom_ray_divisions(self._nPhiEdit.text(), self._nThetaEdit.text())
            except ValueError as ex:
                errors.append(self.tr("Error: ") + str(ex))
            try:
                _finite(float(self._toleranceEdit.text()), 'fvDOM tolerance', low=0.0)
            except (ValueError, TypeError) as ex:
                errors.append(self.tr("Error: ") + str(ex))
        if self._viewFactorRadio.isChecked():
            from foamflow.view.setup.models.radiation_preprocessing import validate_viewfactor_settings
            for issue in validate_viewfactor_settings(self._viewFactorSettings()):
                warnings.append(self.tr("Warning: ") + issue)
        if self._absModelCombo.currentData() == 'constant':
            for label, edit in ((self.tr('Absorptivity'), self._absorptivityEdit),
                                (self.tr('Emissivity'), self._emissivityEdit)):
                try:
                    _finite(float(edit.text()), label, low=0.0)
                except (ValueError, TypeError) as ex:
                    errors.append(self.tr("Error: ") + str(ex))
        model = (RadiationModel.P1 if self._p1Radio.isChecked()
                 else RadiationModel.FVDOM if self._fvdomRadio.isChecked()
                 else RadiationModel.VIEW_FACTOR if self._viewFactorRadio.isChecked()
                 else RadiationModel.OPAQUE_SOLID)
        errors += [self.tr("Error: ") + p for p in _solarProblems(self, model)]

        for err in errors:
            self._diagnosticsPanel.addValidationError(err)
        for warn in warnings:
            self._diagnosticsPanel.addValidationWarning(warn)

        if not errors and not warnings:
            self._diagnosticsPanel.addValidationSuccess(
                self.tr("Success: Radiation configuration is valid.")
            )

    def _commandValues(self) -> dict:
        """Every value of the dialog, as the plain dict models.radiation.save takes."""
        values = {
            'model': self._selectedModelValue(),
            'absorption_model': self._absModelCombo.currentData(),
            'absorptivity': self._absorptivityEdit.text(), 'emissivity': self._emissivityEdit.text(),
            'constant_e': self._constantEEdit.text(),
            'grey_mean_lookup_table': self._absGreyMeanLookUpTable.text(),
            'grey_mean_raw_coeffs': self._absGreyMeanRawCoeffs.text(),
            'grey_mean_ehrr_coeff': self._absGreyMeanEhrrCoeff.text(),
            'wide_band_raw_coeffs': self._absWideBandRawCoeffs.text(),
            'absorption_expert_raw': self._absExpertRaw.text(),
            'scatter_model': self._scatterModelCombo.currentData(),
            'scatter_sigma': self._scatterSigmaEdit.text(), 'scatter_c': self._scatterCEdit.text(),
            'scatter_expert_raw': self._scatterExpertRaw.text(),
            'soot_model': self._sootModelCombo.currentData(),
            'soot_nu_soot': self._sootNuSootEdit.text(), 'soot_w_soot': self._sootWsootEdit.text(),
            'n_phi': self._nPhiEdit.text(), 'n_theta': self._nThetaEdit.text(),
            'max_iter': self._maxIterEdit.text(), 'tolerance': self._toleranceEdit.text(),
            'solver_freq': self._solverFreqEdit.text(),
            'solar_enabled': self._solarEnabledCb.isChecked(),
            'solar_fluid_side_patches': self._solarFluidSidePatches.text(),  # SOLAR-D7: the command drops coupled walls
            'view_factor_enabled_patches': self._vfEnabledPatches.text(),
            'view_factor_smoothing': self._vfSmoothing.isChecked(),
            'view_factor_constant_emissivity': self._vfConstantEmissivity.isChecked(),
            'view_factor_dict_mode': self._vfDictMode.currentData(),
            'view_factor_run_face_agglomerate': self._vfRunFaceAgglomerate.isChecked(),
            'view_factor_run_view_factors_gen': self._vfRunViewFactorsGen.isChecked(),
            'view_factor_reuse_existing': self._vfReuseExisting.isChecked(),
        }
        sp = self._solarParamsFromWidgets()
        for key, name in (('solar_sun_mode', 'sunMode'), ('solar_latitude', 'latitude'),
                          ('solar_longitude', 'longitude'), ('solar_timezone', 'timezone'),
                          ('solar_date', 'date'), ('solar_time', 'time'), ('solar_sun_vector', 'sunVector'),
                          ('solar_north_vector', 'northVector'), ('solar_up_vector', 'upVector'),
                          ('solar_dni', 'DNI'), ('solar_dhi', 'DHI'), ('solar_albedo', 'albedo'),
                          ('solar_self_shadowing', 'selfShadowing'), ('solar_shadowing_method', 'shadowingMethod'),
                          ('solar_target_mode', 'targetMode'), ('solar_target_patches', 'targetPatches'),
                          ('solar_occluder_patches', 'occluderPatches'), ('solar_heat_route', 'heatRoute'),
                          ('solar_follow_sun', 'followSun'), ('solar_sun_update_interval', 'sunUpdateInterval')):
            values[key] = sp[name]
        table = self._solarAbsorptivityTable
        values['solar_absorptivity'], values['solar_transmissivity'] = {}, {}
        for row in range(table.rowCount()):
            bcid = table.item(row, 0).data(Qt.UserRole)
            values['solar_absorptivity'][bcid] = table.item(row, 2).text() if table.item(row, 2) else ''
            values['solar_transmissivity'][bcid] = table.item(row, 3).text() if table.item(row, 3) else ''
        values['wall_emissivity'] = {}
        db = coredb.CoreDB()
        for row in range(self._boundariesTable.rowCount()):
            item = self._boundariesTable.item(row, 0)
            if item and _writesEmissivity(db, item.data(Qt.UserRole), self._boundariesTable.item(row, 1).text()):
                values['wall_emissivity'][item.data(Qt.UserRole)] = self._boundariesTable.item(row, 3).text()
        return values

    def accept(self):
        # The checks and the save are models.radiation.save (foamflow/commands/models_radiation);
        # the dialog words each refusal as it always has.
        from foamflow.commands import CommandError, session
        try:
            session().call('models.radiation.save', self._commandValues())
        except CommandError as ex:
            self._showRefusal(ex)
            return
        super().accept()

    def _showRefusal(self, ex):
        reason = ex.details.get('reason', '')
        if reason == 'invalid_number':
            logger.warning('Invalid parameter value: %s', ex.message)
            text = self.tr('Invalid parameter value. Please enter valid integers/floats.') + f'\n\n{ex.message}'
        elif reason == 'expert_raw_empty':
            # 'expertRaw' means "the dictionary below IS the model": saved empty, the writer
            # would fall back to `none`, so the command refuses the save.
            what = self.tr('Absorption / Emission') if ex.details.get('part') == 'absorption' else self.tr('Scatter')
            text = self.tr('%s is set to Expert (raw dictionary) but the raw '
                           'dictionary is empty. Enter the dictionary, or '
                           'choose a different model.') % what
        elif reason == 'energy_off':
            # With energy off the case resolves to incompressibleFluid and v13 aborts while
            # constructing fv::radiation (lookupObject<basicThermo>).
            text = self.tr('Radiation is solved from the temperature field, so the '
                           'Energy Model must be included. With energy off the case '
                           'runs on a solver that carries no thermodynamics and '
                           'OpenFOAM aborts while constructing the radiation model.'
                           '\n\nInclude the Energy Model first, or set Radiation '
                           'to Off.')
        elif reason == 'multiphase':
            # wave-2 A4: v13 fv::radiation needs a single basicThermo (radiation.C:64).
            text = self.tr('Radiation is not available with a multiphase model. '
                           'OpenFOAM v13 builds the radiation model from a single '
                           'mixture thermophysical model, and the multiphase solvers '
                           '(VoF, drift flux, Euler) carry one per phase or none, so '
                           'the case would abort when the solver starts.'
                           '\n\nSet Radiation to Off, or set the Multiphase Model '
                           'to Off first.')
        elif reason == 'unwritable':
            text = '\n\n'.join(self._problemText(p) for p in ex.details.get('problems', []))
        else:
            # FF-0014: a value the store refuses; the sitting is rolled back and the dialog stays open.
            logger.warning('Radiation save refused: %s', ex.cause or ex)
            text = libdb.validationErrorToMessage(ex.cause) if ex.cause is not None else ex.message
        QMessageBox.warning(self, self.tr('Radiation'), text)

    def _problemText(self, problem):
        if problem.get('code') == 'binary_needs_cloud':
            return self.tr('Binary (Constant + Cloud) needs an active Lagrangian (DPM) '
                           'cloud: without one the cloud list is empty and the cloud '
                           'contributes nothing. Enable a DPM cloud, or choose another '
                           'absorption/emission model.')
        if problem.get('code') == 'solar_needs_energy':
            return self.tr('Solar load heats the walls through the energy equation; '
                           'include the Energy Model first.')
        return problem.get('message', '')


_EMISSIVE_PATCH_TYPES = ('wall', 'thermoCoupledWall')


def _writesEmissivity(db, bcid, ptype):
    """True where the G/qr/IDefault writers read /wall/radiation/wallEmissivity (RV-RAD-2).

    A region interface is written through the wall path; any other interface
    mode is a cyclicAMI with no emissivity. The rule is the command's
    (foamflow/commands/models_radiation/radiation.py writes_emissivity).
    """
    from foamflow.commands.models_radiation.radiation import writes_emissivity
    return writes_emissivity(db, bcid, ptype)


def _finite(value, name='', low=None, high=None, lowInclusive=True):
    """`value` (a float), refusing NaN, +/-inf and a bound it breaks with ValueError.

    float() accepts 'NaN', 'inf' and '-inf' (FF-0014, NaN row); `low`/`high` are
    the physical bounds a leaf has in OpenFOAM v13 (FF-H1039). The save's checks
    are the command's (radiation.py finite); the Diagnostics tab uses this one.
    """
    from foamflow.commands.models_radiation.radiation import finite
    return finite(value, name, low, high, lowInclusive)


def _gateComboItem(combo, value, enabled, tip, fallback):
    """Enable or grey one combo item, with the reason as its tooltip; a greyed
    current choice falls back to `fallback`."""
    index = combo.findData(value)
    item = combo.model().item(index) if index >= 0 and hasattr(combo.model(), 'item') else None
    if item is None:
        return
    item.setEnabled(enabled)
    combo.setItemData(index, tip, Qt.ToolTipRole)
    if not enabled and combo.currentIndex() == index:
        combo.setCurrentIndex(max(0, combo.findData(fallback)))


# R5 (2026-10-24) view-factor participating patch types. S-MOVE (Wave 4 SETUP):
# the rule now lives in foamflow/services/setup_api/radiation.py, where
# setup_options().fields.view_factor_patch_types (SET-06) serves it; this
# re-export keeps _pickPatches and every importer of this name unchanged.
from foamflow.services.setup_api.radiation import view_factor_patch_types  # noqa: E402,F401  (S-MOVE shim)


def _solarProblems(dialog, model):
    """FA-A75: an enabled solar load is checked with the rules the writers apply
    (shown on the Diagnostics tab; the save refuses through models.radiation.save)."""
    if not dialog._solarEnabledCb.isChecked():
        return []
    from foamflow.services.solar_load_service import SolarLoadService
    problems = []
    if not ModelsDB.isEnergyModelOn():
        problems.append(dialog.tr('Solar load heats the walls through the energy equation; '
                                  'include the Energy Model first.'))
    return problems + SolarLoadService.solar_setup_errors(
        dialog._solarParamsFromWidgets(), model.value, glazing=dialog._solarGlazingNames())


def _plainSolarWalls(text):
    """SOLAR-D7 (user decision, 15 Nov 2026): the fluid-side choice keeps plain walls only.

    A coupled wall is always lit from its fluid region, so such a name is
    dropped without a message; unknown names stay. The rule is the command's
    (radiation.py plain_solar_walls).
    """
    from foamflow.commands.models_radiation.radiation import plain_solar_walls
    return plain_solar_walls(text)


# R-RES C2 (owner yes 2026-11-19): the Diagnostics tab lists exactly what
# models.radiation.check returns for the dialog's values: every refusal the
# save would make, then the view-factor warnings. The checks and their v13
# rules live in foamflow/commands/models_radiation/radiation.py (tail); the
# tab's own checks above are no longer run.
def _updateValidationFromCheck(self):
    from foamflow.commands import CommandError, session
    panel = self._diagnosticsPanel
    panel.clearValidation()
    try:
        result = session().call('models.radiation.check', self._commandValues())
    except CommandError as ex:
        panel.addValidationError(self.tr("Error: ") + ex.message)
        return
    for error in result['errors']:
        panel.addValidationError(self.tr("Error: ") + error['message'])
    for warning in result['warnings']:
        panel.addValidationWarning(self.tr("Warning: ") + warning['message'])
    if not result['errors'] and not result['warnings']:
        panel.addValidationSuccess(self.tr("Success: Radiation model is off.") if self._offRadio.isChecked()
                                   else self.tr("Success: Radiation configuration is valid."))


_updateValidationFromCheck.__name__ = '_updateValidation'
_updateValidationFromCheck.__qualname__ = 'RadiationDialog._updateValidation'
_updateValidationFromCheck.__wrapped__ = RadiationDialog._updateValidation
RadiationDialog._updateValidation = _updateValidationFromCheck


# FF-0733 (owner decision 2026-11-24): models.radiation.save accepts greyMeanCombustion / wideBandCombustion
# with the combustion model off and returns the note that they then behave like plain greyMean / wideBand
# (commands/models_radiation/radiation.py tail, combustion_off_warnings). OK shows it in a non-modal box
# (it never blocks the window or a test driving it); the box is kept as ``_radiationNotice``.
def _acceptWithNotes(self):
    from foamflow.commands import CommandError, session
    try:
        result = session().call('models.radiation.save', self._commandValues())
    except CommandError as ex:
        self._showRefusal(ex)
        return
    notes = [w['message'] for w in (result or {}).get('warnings') or [] if w.get('rule') == 'combustion_off']
    if notes:
        from PySide6.QtWidgets import QMessageBox
        owner = self.parentWidget()
        box = QMessageBox(QMessageBox.Icon.Information, self.tr('Radiation'), '\n\n'.join(notes),
                          QMessageBox.StandardButton.Ok, owner)
        box.setModal(False)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.show()
        self._radiationNotice = box
    ResizableDialog.accept(self)


_acceptWithNotes.__name__ = 'accept'
_acceptWithNotes.__qualname__ = 'RadiationDialog.accept'
_acceptWithNotes.__wrapped__ = RadiationDialog.accept
RadiationDialog.accept = _acceptWithNotes


# NEW-L9-2 (AB1.C2-FIX L12): the ray count follows the mesh's solution dimensions as v13 fvDOM counts rays
# (4*nPhi*nTheta in 3D, 4*nPhi in 2D where nTheta is read but not used, 2 in 1D: fvDOM.C:73-171); the
# label says when nTheta is not used, so nTheta 0 of a 2D tutorial does not read as "0 rays".
def _updateRaysPreviewByDimensions(self):
    from foamflow.services.radiation_validation_service import (
        FVDOM_DIMENSION_WORDS, fvdom_ray_count, fvdom_solution_dimensions)
    try:
        nPhi = int(self._nPhiEdit.text())
        nTheta = int(self._nThetaEdit.text())
    except (ValueError, TypeError):
        self._raysPreviewLabel.setText('\u2014')
        return
    dims = fvdom_solution_dimensions()
    total = fvdom_ray_count(nPhi, nTheta, dims)
    if dims >= 3:
        self._raysPreviewLabel.setText(f'{total} rays')
    elif dims == 2:
        self._raysPreviewLabel.setText(self.tr('%s rays (2D mesh: 4·nPhi; nTheta is not used)') % total)
    else:
        self._raysPreviewLabel.setText(self.tr('%s rays (%s mesh: nPhi and nTheta are not used)')
                                       % (total, FVDOM_DIMENSION_WORDS.get(dims, '1D')))


_updateRaysPreviewByDimensions.__name__ = '_updateRaysPreview'
_updateRaysPreviewByDimensions.__qualname__ = 'RadiationDialog._updateRaysPreview'
_updateRaysPreviewByDimensions.__wrapped__ = RadiationDialog._updateRaysPreview
RadiationDialog._updateRaysPreview = _updateRaysPreviewByDimensions


# GW.6 models/05_radiation (owner yes 2026-12-07; decision adopt codex): while Radiation Model =
# Off the Boundaries, Numerics & View Factor and Diagnostics tabs are hidden (they were only greyed;
# they stay disabled too, so nothing reads them while hidden). Solar Load stays visible for every
# model (FA-A75). Visibility follows the model radios, the same state the save reads.
RADIATION_MODEL_TABS = (1, 3, 4)


def _updateTabStatesHidingOffTabs(self):
    _updateTabStates_before_gw6(self)
    isOff = self._offRadio.isChecked()
    for index in RADIATION_MODEL_TABS:
        self.tabs.setTabVisible(index, not isOff)


_updateTabStates_before_gw6 = RadiationDialog._updateTabStates
_updateTabStatesHidingOffTabs.__name__ = '_updateTabStates'
_updateTabStatesHidingOffTabs.__qualname__ = 'RadiationDialog._updateTabStates'
_updateTabStatesHidingOffTabs.__wrapped__ = RadiationDialog._updateTabStates
RadiationDialog._updateTabStates = _updateTabStatesHidingOffTabs


# DF-02 / DF-03 (owner yes 2026-12-07): fvDOM maxIter 50 and tolerance 0 are the v13 defaults
# (src/radiationModels/radiationModels/fvDOM/fvDOM.C:297-305); the ray loop stops only when
# maxResidual <= tolerance or radIter >= maxIter (fvDOM.C:445-465), so tolerance 0 runs all maxIter
# sweeps every solve. Gemini guardrail: the cost is stated next to the fields.
FVDOM_COST_NOTE = ('0 = no early stop: every radiation solve runs all maxIter sweeps (v13 default '
                   '50 / 0). The v13 tutorials use fewer sweeps for speed, e.g. hotRadiationRoomFvDOM '
                   'maxIter 10, tolerance 1e-3.')


def _initFvdomCostNote(self):
    from PySide6.QtWidgets import QLabel
    note = QLabel(self.tr(FVDOM_COST_NOTE), self._fvdomAdvancedGroup)
    note.setObjectName('fvdomCostNote')
    note.setWordWrap(True)
    themedStyle(note, lambda: f'color: {status_colors.muted()};')
    self._fvdomAdvancedGroup.layout().addRow(note)
    for edit in (self._maxIterEdit, self._toleranceEdit):
        edit.setToolTip((edit.toolTip() + chr(10) if edit.toolTip() else '') + self.tr(FVDOM_COST_NOTE))  # keep the unit tip
    self._fvdomCostNote = note


_init_before_df02 = RadiationDialog.__init__


def _initWithFvdomCostNote(self, *args, **kwargs):
    _init_before_df02(self, *args, **kwargs)
    _initFvdomCostNote(self)
    self._updateTabStates()


_initWithFvdomCostNote.__wrapped__ = _init_before_df02
RadiationDialog.__init__ = _initWithFvdomCostNote

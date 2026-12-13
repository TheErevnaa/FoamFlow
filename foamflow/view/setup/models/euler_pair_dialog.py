# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QDialog, QTabWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QComboBox, QLineEdit, QDialogButtonBox, QLabel, QWidget, QGroupBox,
    QCheckBox, QScrollArea,
)
from PySide6.QtGui import QGuiApplication

from foamflow.coredb import coredb
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
from foamflow.openfoam.v13.multiphase_options import MultiphaseOptionsRegistry
from foamflow.openfoam.constant.granular_phase import applyGranular, removeGranular  # noqa: F401  (the save is models.euler_pair.save)
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.setup.models.nested_model_form import NestedModelForm

# The nested (wrapper) drag/lift specs live in a Qt-free module so the
# GUI-option reconciler can read them without a QApplication. It reads the flat
# options YAML, which cannot describe a wrapper, and so used to report these
# models as unreachable when they were fully implemented.
from foamflow.view.setup.models.euler_nested_specs import (  # noqa: F401
    LIFT_WALLDAMPED_SPEC, DRAG_TIMESCALEFILTERED_SPEC,
    DRAG_TOMIYAMA_ANALYTIC_SPEC, NESTED_MODELS, nested_spec,
)

# set_db_value (set the option, or append it) is the command module's
# set_option, re-exported under its old name for its importers. S1-1: no
# window code calls it any more (multiphase_dialog.py's OK is
# models.multiphase.save), so the view defines no store write of its own.
from foamflow.commands.models.euler_pair import set_option as set_db_value  # noqa: E402,F401


class MultiphaseCoefficientForm(QWidget):
    """Dynamic layout generator for model coefficients."""
    def __init__(self, parent=None, object_name=''):
        super().__init__(parent, objectName=object_name)
        self.layout = QFormLayout(self)
        self.layout.setContentsMargins(10, 10, 10, 10)
        self.widgets = {}

    def setFields(self, fields_info: dict, values: dict):
        # Clear layout
        while self.layout.count() > 0:
            child = self.layout.takeAt(0)
            if child.widget():
                # setParent(None) BEFORE deleteLater: deleteLater is deferred to
                # the next event-loop pass, so until then the widget is still a
                # child of this dialog and still carries its objectName. Anything
                # resolving by name -- including the harness's untyped
                # findChild -- reaches the stale one first and edits a widget
                # that is on its way out. Detaching now makes the removal true
                # at the moment it is asked for.
                stale = child.widget()
                stale.setParent(None)
                stale.deleteLater()
        self.widgets.clear()

        if not fields_info:
            lbl = QLabel(self.tr("No adjustable coefficients for this model."), self)
            themedStyle(lbl, lambda: f"font-style: italic; color: {status_colors.muted()};")
            self.layout.addRow(lbl)
            return

        for name, info in fields_info.items():
            default_val = info
            val = values.get(name, default_val)
            line_edit = QLineEdit(str(val), self)
            line_edit.setObjectName(f"{self.objectName() or 'eulerPairCoeff'}_{name}")
            self.widgets[name] = line_edit
            self.layout.addRow(name, line_edit)

    def getValues(self) -> dict:
        return {name: edit.text() for name, edit in self.widgets.items()}


class EulerPairDialog(QDialog):
    """Pairwise interfacial model configuration dialog."""
    def __init__(self, rname: str, continuous_mid: str, dispersed_mid: str, parent=None):
        super().__init__(parent)
        self.rname = rname
        self.continuous_mid = continuous_mid
        self.dispersed_mid = dispersed_mid
        self.db = coredb.CoreDB()
        self.registry = OpenFoamRuntimeModelRegistry.instance()

        continuous_name = MaterialDB.getName(continuous_mid)
        dispersed_name = MaterialDB.getName(dispersed_mid)
        self.setWindowTitle(self.tr("Interfacial Models: {0} in {1}").format(dispersed_name, continuous_name))
        self.resize(550, 420)

        self._setup_ui()
        self._load()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        
        # Info header
        header = QLabel(self)
        header.setText(self.tr(
            "<b>Continuous Phase:</b> {0}<br>"
            "<b>Dispersed Phase:</b> {1}"
        ).format(MaterialDB.getName(self.continuous_mid), MaterialDB.getName(self.dispersed_mid)))
        layout.addWidget(header)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName('tabs')
        layout.addWidget(self.tabs)

        self.concepts = {
            "drag": ("dragModels", "dragModel", "SchillerNaumann"),
            "virtual_mass": ("virtualMassModels", "virtualMassModel", "none"),
            "lift": ("liftModels", "liftModel", "none"),
            "wall_lubrication": ("wallLubricationModels", "wallLubricationModel", "none"),
            "turbulent_dispersion": ("turbulentDispersionModels", "turbulentDispersionModel", "none")
        }

        self.tab_widgets = {}
        self._coeff_groups = {}
        self._nested_forms = {}
        for concept, (reg_key, db_model_key, default_model) in self.concepts.items():
            tab_widget = QWidget(self)
            tab_layout = QVBoxLayout(tab_widget)

            # Model selector
            sel_layout = QHBoxLayout()
            sel_layout.addWidget(QLabel(self.tr("Model:"), tab_widget))
            combo = QComboBox(tab_widget)
            # Named after the DB key it writes, so the GUI-option reconciler can
            # address it stably. Unnamed, it was '<unnamed QComboBox #N>' --
            # positional, so adding any combo to this dialog silently re-pointed
            # every axis that referenced one.
            combo.setObjectName(f'eulerPair_{db_model_key}')

            models_info = self.registry.get_models(concept)
            for k, v in models_info.items():
                combo.addItem(v.get("label", k), k)
            sel_layout.addWidget(combo)
            tab_layout.addLayout(sel_layout)

            # Coefficient Form
            group = QGroupBox(self.tr("Coefficients"), tab_widget)
            group_layout = QVBoxLayout(group)
            form = MultiphaseCoefficientForm(group, object_name=f'eulerPairCoeff_{db_model_key}')  # noqa: E501
            group_layout.addWidget(form)
            tab_layout.addWidget(group)
            if concept in NESTED_MODELS:
                for label, nested_model, _spec in NESTED_MODELS[concept]:
                    if combo.findData(nested_model) < 0:
                        combo.addItem(self.tr(label), nested_model)
                nested_form = NestedModelForm(
                    parent=tab_widget,
                    object_name=f'eulerPairNested_{db_model_key}')
                nested_form.setVisible(False)
                tab_layout.addWidget(nested_form)
                self._coeff_groups[concept] = group
                self._nested_forms[concept] = nested_form
                if concept == 'lift':  # backward-compatible aliases (used by the driver)
                    self._lift_group = group
                    self._lift_nested_form = nested_form
            if concept in self._REVERSE_KEYS:
                self._reverseRow(tab_layout, concept, tab_widget, models_info)
            if concept == 'drag':
                self._swarmRow(tab_layout, tab_widget)
            tab_layout.addStretch()

            # Connect combo box change to rebuild form
            combo.currentIndexChanged.connect(
                lambda _index, c=concept, cb=combo, f=form: self._on_model_changed(c, cb.currentData(), f)
            )

            self.tab_widgets[concept] = (combo, form, models_info)
            tab_label = concept.replace("_", " ").title()
            self.tabs.addTab(tab_widget, tab_label)

        self._setup_granular_tab()
        self._setup_iate_tab()
        self._setup_diameter_tab()
        self._setup_phase_transport_tab()  # MA-027, MA-029
        self._hideTabsOfNonPrimaryPair()
        self._fitToTabBar()

        self.buttons =QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    # GG-813 / LWB-093 (t026 bubbleColumnLaminar): drag and virtual mass act in
    # BOTH directions there (air_dispersedIn_water AND water_dispersedIn_air).
    # momentum_transfer.py already writes `<continuous>_dispersedIn_<dispersed>`
    # from the pair option `<concept>ReverseModel`; nothing authored it.
    # '' = no reverse entry; 'none' = an explicit `type none` entry.
    _REVERSE_KEYS = {'drag': 'dragReverseModel',
                     'virtual_mass': 'virtualMassReverseModel'}

    def _reverseRow(self, host, concept, parent, models_info):
        row = QHBoxLayout(); host.addLayout(row)   # joins while empty, then fills (layout_items.py)
        label = QLabel(self.tr(
            "Reverse direction ({0} "
            "dispersed in {1}):").format(MaterialDB.getName(self.continuous_mid), MaterialDB.getName(self.dispersed_mid)), parent)
        row.addWidget(label)
        combo = QComboBox(parent)
        combo.setObjectName(f'eulerPair_{self._REVERSE_KEYS[concept]}')
        combo.addItem(self.tr('(not written)'), '')
        if 'none' not in models_info:
            combo.addItem(self.tr('None (explicit)'), 'none')
        for k, v in models_info.items():
            combo.addItem(v.get('label', k), k)
        combo.setToolTip(self.tr(
            'Model for the continuous phase dispersed in this phase, written '
            'with its default coefficients.'))
        row.addWidget(combo)
        if not hasattr(self, '_reverse_combos'):
            self._reverse_combos = {}
        self._reverse_combos[concept] = combo
        if not hasattr(self, '_reverse_labels'):
            self._reverse_labels = {}
        self._reverse_labels[concept] = label
        # 'row' joined 'host' above, while still empty

    def _reverseAllowed(self):
        """FA-A28-14: v13 reads `<continuous>_dispersedIn_<dispersed>` only
        when the blending lets the dispersed phase be continuous
        (blendingMethod::canBeContinuous); the generator asks the same scope."""
        try:
            from foamflow.openfoam.constant.momentum_transfer import MomentumTransfer
            mt = MomentumTransfer(self.rname)
            primary = RegionDB.getMaterial(self.rname)
            mt._phase_names = [MaterialDB.getOpenfoamName(m) for m in
                               [primary] + list(RegionDB.getSecondaryMaterials(self.rname))]
            mt._pair_options = mt._load_pair_options()
            return mt._blendingScope().canBeContinuous(
                MaterialDB.getOpenfoamName(self.dispersed_mid))
        except Exception:
            return True

    # MOD-020: drag swarmCorrection (dispersedDragModel.C:41-45;
    # TomiyamaSwarm.C:48-58). '' = not written (v13 then uses noSwarm).
    _SWARM_TYPES = (('', '(not written)'), ('noSwarm', 'none'),
                    ('Tomiyama', 'Tomiyama'))

    def _swarmRow(self, host, parent):
        row = QHBoxLayout(); host.addLayout(row)   # joins while empty, then fills (layout_items.py)
        row.addWidget(QLabel(self.tr('Swarm correction:'), parent))
        self._swarmType = QComboBox(parent)
        self._swarmType.setObjectName('eulerPairSwarm_type')
        for data, label in self._SWARM_TYPES:
            self._swarmType.addItem(self.tr(label), data)
        row.addWidget(self._swarmType)
        row.addWidget(QLabel(self.tr('l:'), parent))
        self._swarmL = QLineEdit(parent)
        self._swarmL.setObjectName('eulerPairSwarm_l')
        self._swarmL.setPlaceholderText('1')
        row.addWidget(self._swarmL)
        row.addWidget(QLabel(self.tr('residualAlpha:'), parent))
        self._swarmResidual = QLineEdit(parent)
        self._swarmResidual.setObjectName('eulerPairSwarm_residualAlpha')
        self._swarmResidual.setPlaceholderText(self.tr('(phase residualAlpha)'))
        row.addWidget(self._swarmResidual)
        self._swarmType.setToolTip(self.tr(
            'Only drag models derived from dispersedDragModel read this '
            '(not segregated or AttouFerschneider). Tomiyama needs l.'))

        def _sync(*_):
            tom = self._swarmType.currentData() == 'Tomiyama'
            self._swarmL.setEnabled(tom)
            self._swarmResidual.setEnabled(tom)
        self._swarmType.currentIndexChanged.connect(_sync)
        _sync()
        return row

    _SWARM_KEYS = (('dragSwarmL', '_swarmL'), ('dragSwarmResidualAlpha', '_swarmResidual'))

    # MOD-023: diameter-model parameters that have no column in the phase table.
    # Blank = not written (the v13 default applies). Keys are the pair options
    # phase_properties_euler.py reads.
    _DIAMETER_FIELDS = (
        ('avbyAlpha', 'fixedInterfacialArea: AvbyAlpha (1/m)', 'required for fixedInterfacialArea'),
        ('linearTsubLiquidPhase', 'linearTsub: liquid phase', '(primary phase)'),
        ('linearTsubD1', 'linearTsub: d1 (m)', '0.00015'),
        ('linearTsubTsub1', 'linearTsub: Tsub1 (K)', '13.5'),
        ('linearTsubD2', 'linearTsub: d2 (m)', '0.0015'),
        ('linearTsubTsub2', 'linearTsub: Tsub2 (K)', '0'),
        ('linearTsubSaturationTemperature', 'linearTsub: saturation temperature (K)', '373.15'),
    )

    def _fitToTabBar(self):
        """Open wide enough for every tab title: a tab bar wider than the dialog
        grows scroll arrows and hides the tabs behind them (UI-A-021)."""
        tabBar = self.tabs.tabBar()
        need = tabBar.sizeHint().width() + 2 * 12
        screen = QGuiApplication.primaryScreen()
        limit = int(screen.availableGeometry().width() * 0.9) if screen else need
        self.resize(max(self.width(), min(need, limit)), self.height())

    def _hideTabsOfNonPrimaryPair(self):
        """AUD-127: the writer reads the Diameter and Phase Transport options only from
        the primary-first pair of a dispersed phase, so on a pair whose continuous phase is
        not the primary phase they could never reach the case. The tabs stay built, loaded
        and saved (existing values are kept); they are only not offered."""
        if str(RegionDB.getMaterial(self.rname)) == str(self.continuous_mid):
            return
        for title in (self.tr('Diameter'), self.tr('Phase Transport')):
            for i in range(self.tabs.count()):
                if self.tabs.tabText(i) == title:
                    self.tabs.setTabVisible(i, False)

    def _setup_phase_transport_tab(self):
        """MA-027 / MA-029: optional transport coefficients of the dispersed phase."""
        from foamflow.openfoam.constant.phase_transport_options import PHASE_TRANSPORT_OPTIONS
        tab = QWidget(self)
        form = QFormLayout(tab)
        hint = QLabel(self.tr(
            'Optional per-phase transport settings. Blank keeps the v13 default '
            '(nothing is written). Cmub / alphaInversion apply to the LES models '
            'that read them; the thermo transport models apply to the phase thermophysicalTransport '
            'file in constant.'), tab)
        hint.setWordWrap(True)
        form.addRow(hint)
        self._ptWidgets = {}
        for key, (label, kind, choices) in PHASE_TRANSPORT_OPTIONS.items():
            if kind == 'choice':
                w = QComboBox(tab)
                w.addItem(self.tr('(default)'), '')
                for c in choices:
                    w.addItem(c, c)
            else:
                w = QLineEdit(tab)
            w.setObjectName(f'eulerPairTransport_{key}')
            self._ptWidgets[key] = w
            form.addRow(self.tr(label), w)
        self.tabs.addTab(tab, self.tr('Phase Transport'))

    def _setup_diameter_tab(self):
        tab = QWidget(self)
        form = QFormLayout(tab)
        hint = QLabel(self.tr(
            'Parameters of the fixedInterfacialArea and linearTsub diameter '
            'models (choose the model in the phase table of the Multiphase '
            'dialog). Blank keeps the v13 default shown.'), tab)
        hint.setWordWrap(True)
        form.addRow(hint)
        self._diamEdits = {}
        areaBox = QGroupBox(self.tr('Fixed interfacial area'), tab)
        areaBox.setObjectName('diamAreaGroup')
        areaForm = QFormLayout(areaBox)
        tsubBox = QGroupBox(self.tr('Linear subcooling (linearTsub)'), tab)
        tsubBox.setObjectName('diamLinearTsubGroup')
        tsubForm = QFormLayout(tsubBox)
        for key, label, default in self._DIAMETER_FIELDS:
            inArea = key == 'avbyAlpha'
            edit = QLineEdit(areaBox if inArea else tsubBox)
            edit.setObjectName(f'eulerPairDiam_{key}')
            edit.setPlaceholderText(default)
            self._diamEdits[key] = edit
            (areaForm if inArea else tsubForm).addRow(self.tr(label), edit)
        form.addRow(areaBox)
        self._addLinearTsubSaturation(form, tsubBox, tsubForm)
        self.tabs.addTab(tab, self.tr('Diameter'))

    # GG-995 (t191 wallBoilingIATE IATECoeffs residualAlpha 1e-4): the IATE
    # coefficients are read by phase_properties_euler.py from the pair options
    # iate<Name>, and no widget wrote any of them. Blank = the writer default
    # (residualAlpha: the phase residualAlpha).
    _IATE_FIELDS = (('iateDMax', 'dMax', '1e-2'), ('iateDMin', 'dMin', '1e-4'),
                    ('iateResidualAlpha', 'residualAlpha', '(phase residualAlpha)'),
                    ('iateCwe', 'Cwe', '0.002'), ('iateCrc', 'Crc', '0.04'),
                    ('iateC', 'C', '3'), ('iateAlphaMax', 'alphaMax', '0.75'),
                    ('iateCti', 'Cti', '0.085'), ('iateWeCr', 'WeCr', '6'))

    _IATE_LIMIT_KEYS = ('iateDMax', 'iateDMin', 'iateResidualAlpha', 'iateAlphaMax')

    def _setup_iate_tab(self):
        tab = QWidget(self)
        form = QFormLayout(tab)
        hint = QLabel(self.tr(
            'Used when this phase has the IATE diameter model (IATECoeffs in '
            'constant/phaseProperties). Blank keeps the default shown.'), tab)
        hint.setWordWrap(True)
        form.addRow(hint)
        self._iateEdits = {}
        limits = QGroupBox(self.tr('Diameter limits'), tab)
        limits.setObjectName('iateLimitsGroup')
        limitsForm = QFormLayout(limits)
        sources = QGroupBox(self.tr('Source-term coefficients'), tab)
        sources.setObjectName('iateSourcesGroup')
        sourcesForm = QFormLayout(sources)
        for key, label, default in self._IATE_FIELDS:
            inLimits = key in self._IATE_LIMIT_KEYS
            edit = QLineEdit(limits if inLimits else sources)
            edit.setObjectName(f'eulerPairIATE_{label}')
            edit.setPlaceholderText(default)
            self._iateEdits[key] = edit
            (limitsForm if inLimits else sourcesForm).addRow(label, edit)
        form.addRow(limits)
        form.addRow(sources)
        self.tabs.addTab(tab, self.tr('IATE'))

    def _granular_options(self) -> dict:
        return MultiphaseOptionsRegistry.instance().euler_options().get('granular', {}) or {}

    def _setup_granular_tab(self):
        """Kinetic-theory granular phase editor (for a dispersed solid phase)."""
        opts = self._granular_options()
        tab = QWidget(self)
        outer = QVBoxLayout(tab)

        self._granEnable = QCheckBox(
            self.tr("This dispersed phase is granular (kinetic theory of granular flow)"), tab)
        self._granEnable.setObjectName('granEnable')
        outer.addWidget(self._granEnable)

        hint = QLabel(self.tr(
            "Enable for a solid/particle phase in a gas-solid fluidised bed. Drives "
            "constant/momentumTransport.<phase> (model kineticTheory) plus alphaMax / "
            "referencePhase / continuous blending in constant/phaseProperties."), tab)
        hint.setWordWrap(True)
        themedStyle(hint, lambda: f"color: {status_colors.muted()}; font-size: 11px;")
        outer.addWidget(hint)

        # One container that the enable check box switches; the 16+ inputs
        # inside sit in named sections instead of one long list.
        self._granBox = QWidget(tab)
        self._granBox.setObjectName('granSettings')
        granLayout = QVBoxLayout(self._granBox)
        granLayout.setContentsMargins(0, 0, 0, 0)
        coeff_defaults = opts.get('coefficients', {})

        def _section(title, name):
            box = QGroupBox(title, self._granBox)
            box.setObjectName(name)
            sectionForm = QFormLayout(box)
            sectionForm.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            granLayout.addWidget(box)
            return box, sectionForm

        # FA-A19-3: the granular model, kinetic theory or phasePressure (v13 multiphaseEuler:
        # kineticTheoryModel, phasePressureModel.C:54-60).
        granModelBox, form = _section(self.tr("Granular model"), 'granModelChoiceGroup')
        self._granModel = QComboBox(granModelBox)
        self._granModel.setObjectName('granModel')
        self._granModel.addItem(self.tr('Kinetic theory'), 'kineticTheory')
        self._granModel.addItem(self.tr('Phase pressure'), 'phasePressure')
        form.addRow(self.tr('Model'), self._granModel)

        packBox, form = _section(self.tr("Packing and wall"), 'granPackingGroup')
        self._granPackingForm = form
        self._granScalars = {}
        for key, label in (
            ('alphaMax', self.tr('Max packing fraction (alphaMax)')),
            ('e', self.tr('Restitution coefficient (e)')),
            ('alphaMinFriction', self.tr('Min frictional fraction (alphaMinFriction)')),
            ('residualAlpha', self.tr('Residual alpha')),
            ('specularityCoefficient', self.tr('Wall specularity coefficient')),
            ('continuousPhase', self.tr('Continuous phase name (blank = automatic)')),  # MA-026
            ('L', self.tr('Hrenya-Sinclair length L, m (blank = 1e-3)')),  # AUD-115
        ):
            edit = QLineEdit(str(coeff_defaults.get(key, '')), packBox)
            edit.setObjectName(f'eulerPairGranScalar_{key}')
            self._granScalars[key] = edit
            form.addRow(label, edit)

        modelBox, form = _section(self.tr("Kinetic theory models"), 'granModelsGroup')
        self._granEquilibrium = QComboBox(modelBox)
        self._granEquilibrium.setObjectName('granEquilibrium')
        self._granEquilibrium.addItems(['off', 'on'])
        form.addRow(self.tr('Equilibrium'), self._granEquilibrium)

        self._granModelCombos = {}
        for key, label in (
            ('granularViscosityModel', self.tr('Granular viscosity model')),
            ('granularConductivityModel', self.tr('Granular conductivity model')),
            ('granularPressureModel', self.tr('Granular pressure model')),
            ('radialModel', self.tr('Radial distribution model')),
        ):
            combo = QComboBox(modelBox)
            combo.setObjectName(f'eulerPairGranModel_{key}')
            for mk, mv in (opts.get(key + 's', {}) or {}).items():
                combo.addItem(mv.get('label', mk) if isinstance(mv, dict) else mk, mk)
            self._granModelCombos[key] = combo
            form.addRow(label, combo)

        # Frictional stress model + dynamic coefficients
        fricBox, form = _section(self.tr("Frictional stress"), 'granFrictionGroup')
        self._granFrictionalModel = QComboBox(fricBox)
        self._granFrictionalModel.setObjectName('granFrictionalModel')
        for mk, mv in (opts.get('frictionalStressModels', {}) or {}).items():
            self._granFrictionalModel.addItem(mv.get('label', mk) if isinstance(mv, dict) else mk, mk)
        form.addRow(self.tr('Frictional stress model'), self._granFrictionalModel)
        self._granFrictionalForm = MultiphaseCoefficientForm(fricBox, object_name='eulerPairGranFrictionalCoeff')  # noqa: E501
        form.addRow(self._granFrictionalForm)
        self._granFrictionalModel.currentIndexChanged.connect(
            lambda _i: self._on_frictional_changed(self._granFrictionalModel.currentData()))
        self._granKineticBoxes = [modelBox, fricBox]

        # Phase pressure coefficients
        self._granPhasePressure = {}
        pp_defaults = opts.get('phasePressureCoeffs', {})
        ppBox, form = _section(self.tr("Phase pressure"), 'granPhasePressureGroup')
        self._granPhasePressureBox = ppBox
        for key in pp_defaults:
            edit = QLineEdit(str(pp_defaults.get(key, '')), ppBox)
            edit.setObjectName(f'eulerPairPhasePressure_{key}')
            self._granPhasePressure[key] = edit
            form.addRow(self.tr('phasePressure: {0}').format(key), edit)

        outer.addWidget(self._granBox)
        outer.addStretch()
        # The tab holds more than a small dialog shows; scroll instead of squeezing.
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(tab)

        self._granEnable.toggled.connect(self._granBox.setEnabled)
        self._granModel.currentIndexChanged.connect(lambda _i: self._sync_granular_model())
        self._sync_granular_model()
        self.tabs.addTab(scroll, self.tr('Granular'))

    # Packing rows only kinetic theory reads (kineticTheoryCoeffs, the JohnsonJackson wall laws);
    # alphaMax goes to phaseProperties for both models.
    _KINETIC_ONLY_SCALARS = ('e', 'alphaMinFriction', 'residualAlpha', 'specularityCoefficient',
                             'continuousPhase', 'L')

    def _sync_granular_model(self):
        """FA-A19-3: show the coefficients of the chosen granular model only."""
        kinetic = self._granModel.currentData() != 'phasePressure'
        for box in self._granKineticBoxes:
            box.setVisible(kinetic)
        self._granPhasePressureBox.setVisible(not kinetic and bool(self._granPhasePressure))
        for key in self._KINETIC_ONLY_SCALARS:
            if key in self._granScalars:
                self._granPackingForm.setRowVisible(self._granScalars[key], kinetic)

    def _on_frictional_changed(self, model: str, values: dict | None = None):
        spec = self._granular_options().get('frictionalStressModels', {}).get(model, {})
        fields = spec.get('coefficients', {}) if isinstance(spec, dict) else {}
        self._granFrictionalForm.setFields(fields, values or {})

    def _load_granular(self):
        pair_xpath = self._pair_xpath()
        base = pair_xpath + '/granular'
        enabled = self.db.exists(base + '/enabled') and self.db.getValue(base + '/enabled') == 'true'
        self._granEnable.setChecked(enabled)
        self._granBox.setEnabled(enabled)

        def gv(key, default=''):
            return self.db.getValue(f'{base}/{key}') if self.db.exists(f'{base}/{key}') else default

        for key, edit in self._granScalars.items():
            v = gv(key)
            if v != '':
                edit.setText(v)
        eq = gv('equilibrium', 'off')
        self._granEquilibrium.setCurrentText(eq if eq in ('on', 'off') else 'off')
        for key, combo in self._granModelCombos.items():
            v = gv(key)
            idx = combo.findData(v)
            if idx >= 0:
                combo.setCurrentIndex(idx)

        fmodel = gv('frictionalStressModel')
        idx = self._granFrictionalModel.findData(fmodel)
        if idx >= 0:
            self._granFrictionalModel.setCurrentIndex(idx)
        # Load frictional coeff values
        fvals = {}
        spec = self._granular_options().get('frictionalStressModels', {}).get(
            self._granFrictionalModel.currentData(), {})
        for name in (spec.get('coefficients', {}) if isinstance(spec, dict) else {}):
            if self.db.exists(f'{base}/frictional/{name}'):
                fvals[name] = self.db.getValue(f'{base}/frictional/{name}')
        self._on_frictional_changed(self._granFrictionalModel.currentData(), fvals)

        for key, edit in self._granPhasePressure.items():
            if self.db.exists(f'{base}/phasePressure/{key}'):
                edit.setText(self.db.getValue(f'{base}/phasePressure/{key}'))
        self._granModel.setCurrentIndex(max(0, self._granModel.findData(gv('model', 'kineticTheory'))))
        self._sync_granular_model()

    def _granularParams(self) -> dict:
        """The Granular tab as the ``granular`` dict of models.euler_pair.save."""
        return {'enabled': self._granEnable.isChecked(),
                'model': self._granModel.currentData() or 'kineticTheory',
                'equilibrium': self._granEquilibrium.currentText(),
                'scalars': {key: edit.text().strip() for key, edit in self._granScalars.items()},
                'models': {key: combo.currentData() for key, combo in self._granModelCombos.items()},
                'frictional_model': self._granFrictionalModel.currentData(),
                'frictional': dict(self._granFrictionalForm.getValues()),
                'phase_pressure': {k: e.text().strip() for k, e in self._granPhasePressure.items()}}

    def _on_model_changed(self, concept: str, model: str, form: MultiphaseCoefficientForm):
        if concept in NESTED_MODELS:
            # A concept can carry more than one wrapper (drag has two), so the
            # spec is resolved from the selected model, not from the concept.
            spec = nested_spec(concept, model)
            is_nested = spec is not None
            self._coeff_groups[concept].setVisible(not is_nested)
            self._nested_forms[concept].setVisible(is_nested)
            if is_nested:
                import yaml
                tree_xp = f'{self._pair_xpath()}/{concept}Tree'
                values = {}
                if self.db.exists(tree_xp):
                    raw = self.db.getValue(tree_xp)
                    if raw and raw.strip():
                        parsed = yaml.safe_load(raw)
                        if isinstance(parsed, dict):
                            values = parsed
                self._nested_forms[concept].setSpec(spec, values)
                return

        models_info = self.registry.get_models(concept)
        model_data = models_info.get(model, {})
        fields = model_data.get("coefficients", {})
        
        # Load current values from DB for this model if any exist
        values = {}
        pair_xpath = self._pair_xpath()
        for name in fields:
            db_key = f"{concept}_{name}"
            # Legacy fallbacks
            if concept == "drag" and name == "residualRe":
                db_val = self.db.getValue(f"{pair_xpath}/dragResidualRe") if self.db.exists(f"{pair_xpath}/dragResidualRe") else None
            elif concept == "virtual_mass" and name == "Cvm":
                db_val = self.db.getValue(f"{pair_xpath}/virtualMassCoefficient") if self.db.exists(f"{pair_xpath}/virtualMassCoefficient") else None
            elif concept == "lift" and name == "Cl":
                db_val = self.db.getValue(f"{pair_xpath}/liftCoefficient") if self.db.exists(f"{pair_xpath}/liftCoefficient") else None
            else:
                db_val = self.db.getValue(f"{pair_xpath}/{db_key}") if self.db.exists(f"{pair_xpath}/{db_key}") else None
            
            if db_val is not None:
                values[name] = db_val

        form.setFields(fields, values)

    def _pair_xpath(self) -> str:
        base = RegionDB.getXPath(self.rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        return f'{base}/pair[continuous="{self.continuous_mid}"][dispersed="{self.dispersed_mid}"]'

    def _load(self):
        pair_xpath = self._pair_xpath()
        for concept, (reg_key, db_model_key, default_model) in self.concepts.items():
            combo, form, models_info = self.tab_widgets[concept]
            
            # Read selected model
            db_model_path = f"{pair_xpath}/{db_model_key}"
            current_model = self.db.getValue(db_model_path) if self.db.exists(db_model_path) else default_model
            
            idx = combo.findData(current_model)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            else:
                combo.setCurrentIndex(combo.findData(default_model) if combo.findData(default_model) >= 0 else 0)

            # Trigger change to load fields
            self._on_model_changed(concept, combo.currentData(), form)

        self._load_granular()
        for concept, combo in getattr(self, '_reverse_combos', {}).items():
            xp = f'{pair_xpath}/{self._REVERSE_KEYS[concept]}'
            stored = (self.db.getValue(xp) or '').strip() if self.db.exists(xp) else ''
            combo.setCurrentIndex(max(0, combo.findData(stored)))
        if getattr(self, '_reverse_combos', None) and not self._reverseAllowed():
            for concept, combo in self._reverse_combos.items():
                combo.setCurrentIndex(0)
                combo.setVisible(False)
                self._reverse_labels[concept].setVisible(False)
        for key, edit in getattr(self, '_iateEdits', {}).items():
            xp = f'{pair_xpath}/{key}'
            edit.setText((self.db.getValue(xp) or '').strip() if self.db.exists(xp) else '')
        for key, edit in getattr(self, '_diamEdits', {}).items():
            xp = f'{pair_xpath}/{key}'
            edit.setText((self.db.getValue(xp) or '').strip() if self.db.exists(xp) else '')
        from foamflow.openfoam.constant.phase_transport_options import phaseIsMulticomponent, refreshChoiceCombo
        from foamflow.openfoam.constant.phase_transport_options import phaseRunsLES  # FA-A20-2
        _multi = phaseIsMulticomponent(self.rname, self.dispersed_mid)
        _les = phaseRunsLES(self.db.getValue(pair_xpath + '/momentumTransportModel')
                            if self.db.exists(pair_xpath + '/momentumTransportModel') else '')
        for key, w in getattr(self, '_ptWidgets', {}).items():
            xp = f'{pair_xpath}/{key}'
            stored = (self.db.getValue(xp) or '').strip() if self.db.exists(xp) else ''
            if isinstance(w, QComboBox):
                refreshChoiceCombo(w, key, _multi, stored, _les)   # AUD-020b
                w.setCurrentIndex(max(0, w.findData(stored)))
            else:
                w.setText(stored)
        # FA-RC2-5: only FickianEddyDiffusivity / nonUnityLewisEddyDiffusivity read Sct
        # (FickianEddyDiffusivity.C:52), and v13 builds them for multicomponent phases only.
        _sctW = getattr(self, '_ptWidgets', {}).get('thermoTransportSct')
        if _sctW is not None:
            _sctW.setVisible(_multi)
            _sctLbl = _sctW.parentWidget().layout().labelForField(_sctW) if _sctW.parentWidget() and _sctW.parentWidget().layout() else None
            if _sctLbl is not None:
                _sctLbl.setVisible(_multi)
        if hasattr(self, '_swarmType'):
            def _stored(key):
                xp = f'{pair_xpath}/{key}'
                return (self.db.getValue(xp) or '').strip() if self.db.exists(xp) else ''
            # GAP-V05-29: v13 TypeName is 'Tomiyama' (TomiyamaSwarm.H:76);
            # projects saved with the old 'TomiyamaSwarm' value load as it.
            _sw = _stored('dragSwarmCorrection')
            _sw = 'Tomiyama' if _sw == 'TomiyamaSwarm' else _sw
            self._swarmType.setCurrentIndex(
                max(0, self._swarmType.findData(_sw)))
            for key, attr in self._SWARM_KEYS:
                getattr(self, attr).setText(_stored(key))

    def _pairParams(self) -> dict:
        """Every value of the dialog as the plain dict of models.euler_pair.save."""
        nested, coefficients = {}, {}
        for concept, (combo, form, _) in self.tab_widgets.items():
            model = combo.currentData()
            if concept in NESTED_MODELS and nested_spec(concept, model) is not None:
                nested[concept] = self._nested_forms[concept].getValues()
            else:
                coefficients[concept] = form.getValues()
        return {
            'region': self.rname, 'continuous': str(self.continuous_mid), 'dispersed': str(self.dispersed_mid),
            'models': {c: combo.currentData() for c, (combo, _f, _i) in self.tab_widgets.items()},
            'coefficients': coefficients, 'nested': nested,
            'reverse': {c: combo.currentData() or '' for c, combo in getattr(self, '_reverse_combos', {}).items()},
            'swarm': {'type': self._swarmType.currentData() or '', 'l': self._swarmL.text().strip(),
                      'residual_alpha': self._swarmResidual.text().strip()},
            'iate': {key: edit.text().strip() for key, edit in self._iateEdits.items()},
            'diameter': {key: edit.text().strip() for key, edit in self._diamEdits.items()},
            'transport': {key: ((w.currentData() if isinstance(w, QComboBox) else w.text().strip()) or '')
                          for key, w in self._ptWidgets.items()},
            'granular': self._granularParams(),
        }

    def _pairCheck(self, reason: str) -> str:
        """The message of one of the OK's checks (models.euler_pair.check), '' when it passes."""
        from foamflow.commands import session
        found = session().call('models.euler_pair.check', self._pairParams())
        return found['message'] if not found['ok'] and found['reason'] in reason.split('|') else ''

    def _diameterInputMissing(self) -> str:
        """AUD-012: fixedInterfacialArea needs AvbyAlpha (fixedInterfacialAreaDiameter.C:100-125)."""
        return self._pairCheck('avby_alpha')

    def _coefficientInputMissing(self) -> str:
        """AUD-113: coefficients v13 reads with no default may not be blank."""
        return self._pairCheck('required_coefficients')

    def accept(self):
        """The OK: models.euler_pair.save runs the three checks (a refusal shows the
        dialog's warning, titled by the check) and every write in one transaction."""
        from foamflow.commands import CommandError, session
        try:
            session().call('models.euler_pair.save', self._pairParams())
        except CommandError as error:
            title = error.details.get('title') if error.code == 'validation_failed' else None
            if not title and error.code == 'validation_failed' and error.details.get('reason') == 'save_rule':
                title = 'Phase pair'    # T9-O2: a save rule's refusal (the writer's text) is shown, not raised
            if not title:
                if error.cause is not None:
                    raise error.cause
                raise
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr(title), error.message)
            return
        super().accept()

    # ml-wsat (06_INTEGRATION_PLAN 6.5): the linearTsub saturation temperature
    # may be a v13 Antoine (A B C) or polynomial (C<8>) saturationTemperatureModel
    # as well as the constant. Pair options as phase_properties_euler.
    # LINEAR_TSUB_SATURATION_OPTIONS; blank type = constant.
    _LINEAR_TSUB_SATURATION_FIELDS = (
        ('linearTsubSaturationA', 'linearTsub: Antoine A (-)', 'Antoine'),
        ('linearTsubSaturationB', 'linearTsub: Antoine B (K)', 'Antoine'),
        ('linearTsubSaturationC', 'linearTsub: Antoine C (K)', 'Antoine'),
        ('linearTsubSaturationCoefficients', 'linearTsub: polynomial C0 .. C7 (p in Pa)', 'polynomial'),
    )

    def _addLinearTsubSaturation(self, form, tsubBox, tsubForm):
        # Its own group, so no group holds more than eight inputs (UI2-A8); the
        # constant value edit built by the tsub loop moves in with the models.
        form.addRow(tsubBox)
        satBox = QGroupBox(self.tr('linearTsub saturation temperature'), tsubBox.parent())
        satBox.setObjectName('diamLinearTsubSaturationGroup')
        satForm = QFormLayout(satBox)
        combo = _SaturationTypeCombo(satBox)
        combo.setObjectName('eulerPairDiam_linearTsubSaturationType')
        combo.setToolTip(self.tr(
            'Tsat(p): constant, Antoine Tsat = B/(ln p - A) - C, or polynomial '
            'Tsat = sum C_i p^i (at most 8 coefficients), p in Pa.'))
        satForm.addRow(self.tr('Model'), combo)
        self._diamEdits['linearTsubSaturationType'] = combo
        value = self._diamEdits['linearTsubSaturationTemperature']
        row = tsubForm.takeRow(value)
        if row.labelItem is not None and row.labelItem.widget() is not None:
            row.labelItem.widget().deleteLater()
        value.setParent(satBox)
        satForm.addRow(self.tr('linearTsub: saturation temperature (K)'), value)
        self._linearTsubSaturationRows = {'constant': [value]}
        for key, label, model in self._LINEAR_TSUB_SATURATION_FIELDS:
            edit = QLineEdit(satBox)
            edit.setObjectName(f'eulerPairDiam_{key}')
            self._diamEdits[key] = edit
            self._linearTsubSaturationRows.setdefault(model, []).append(edit)
            satForm.addRow(self.tr(label), edit)
        self._linearTsubForm = satForm
        combo.currentIndexChanged.connect(self._refreshLinearTsubSaturation)
        self._refreshLinearTsubSaturation()
        form.addRow(satBox)

    def _refreshLinearTsubSaturation(self, *_):
        model = self._diamEdits['linearTsubSaturationType'].currentData() or 'constant'
        for kind, edits in self._linearTsubSaturationRows.items():
            for edit in edits:
                self._linearTsubForm.setRowVisible(edit, kind == model)

    def _saturationInputMissing(self) -> str:
        """A non-constant linearTsub saturation model needs its coefficients."""
        return self._pairCheck('saturation')


class _SaturationTypeCombo(QComboBox):
    """A saturation-model choice that reads and writes like the QLineEdits of
    the Diameter tab (text() / setText()), so the tab's load and save loops
    carry it: '' (nothing stored) is the constant model."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from foamflow.base.saturation_models import TEMPERATURE_CHOICES
        for label, value in TEMPERATURE_CHOICES:
            self.addItem(self.tr(label), value)

    def text(self):
        value = self.currentData() or 'constant'
        return '' if value == 'constant' else value

    def setText(self, text):
        index = self.findData((text or '').strip() or 'constant')
        if index < 0:  # a stored type this build does not know: keep it visible
            self.addItem(text, text)
            index = self.findData(text)
        self.setCurrentIndex(index)


# Owner 2026-11-18: the swarm correction combo holds the v13 TypeNames (noSwarm.H:60
# TypeName("none")); the same list as models.euler_pair SWARM_TYPES.
EulerPairDialog._SWARM_TYPES = (('', '(not written)'), ('none', 'none'), ('Tomiyama', 'Tomiyama'))


# Owner 2026-11-18: the reverse direction offers the forward list, nested
# wrappers included (drag TomiyamaAnalytic / timeScaleFiltered, virtual mass
# Lamb), with the same NestedModelForm below its combo. The values go to
# models.euler_pair.save as `reverse_nested` (one code path with the API).
_reverseRow_before_nested = EulerPairDialog._reverseRow


def _reverseRow(self, host, concept, parent, models_info):
    from PySide6.QtWidgets import QVBoxLayout as _QVBoxLayout
    box = _QVBoxLayout()
    host.addLayout(box)   # joins while empty, then fills (layout_items.py)
    _reverseRow_before_nested(self, box, concept, parent, models_info)
    combo = self._reverse_combos[concept]
    for label, name, _spec in NESTED_MODELS.get(concept, ()):
        if combo.findData(name) < 0:
            combo.addItem(self.tr(label), name)
    form = NestedModelForm(parent=parent, object_name=f'eulerPairNested_{self._REVERSE_KEYS[concept]}')
    form.setVisible(False)
    if not hasattr(self, '_reverse_nested_forms'):
        self._reverse_nested_forms = {}
    self._reverse_nested_forms[concept] = form
    combo.currentIndexChanged.connect(lambda _i, c=concept: self._reverseModelChanged(c))
    # 'box' joined 'host' above, while still empty, and the first row joined 'box'
    box.addWidget(form)


def _reverseModelChanged(self, concept):
    import yaml
    model = self._reverse_combos[concept].currentData() or ''
    spec = nested_spec(concept, model) if model and concept in NESTED_MODELS else None
    form = self._reverse_nested_forms[concept]
    form.setVisible(spec is not None)
    if spec is None:
        return
    from foamflow.commands.models.euler_pair import REVERSE_TREE
    xp = f'{self._pair_xpath()}/{REVERSE_TREE[concept]}'
    values = {}
    raw = self.db.getValue(xp) if self.db.exists(xp) else ''
    if raw and raw.strip():
        parsed = yaml.safe_load(raw)
        if isinstance(parsed, dict) and parsed.get('_model') == model:
            values = parsed
    form.setSpec(spec, values)


_pairParams_before_reverse_nested = EulerPairDialog._pairParams


def _pairParams(self) -> dict:
    out = _pairParams_before_reverse_nested(self)
    nested = {}
    for concept, combo in getattr(self, '_reverse_combos', {}).items():
        model = combo.currentData() or ''
        if model and concept in NESTED_MODELS and nested_spec(concept, model) is not None:
            nested[concept] = self._reverse_nested_forms[concept].getValues()
    if nested:
        out['reverse_nested'] = nested
    return out


_reverseRow.__wrapped__ = _reverseRow_before_nested
_pairParams.__wrapped__ = _pairParams_before_reverse_nested
EulerPairDialog._reverseRow = _reverseRow
EulerPairDialog._reverseModelChanged = _reverseModelChanged
EulerPairDialog._pairParams = _pairParams


# ----------------------------------------------------------------------------- FF-0433
# A stored drag model the list does not offer is shown as stored (added to the combo),
# flagged with the reason, and OK (models.euler_pair.save) refuses it until another
# model is chosen; it was replaced silently by the default. OpenFOAM 13 stops on it
# (dragModelNew.C:42-57). Same rule as the linear solvers' stored names (LS-3).
_load_replacing_unknown_drag = EulerPairDialog._load


def _load_keeping_unknown_drag(self):
    _load_replacing_unknown_drag(self)
    from foamflow.commands.models import euler_pair as rules
    unknown = rules.stored_unknown_drag(self.db, self._pair_xpath())
    if unknown is None:
        return
    from foamflow.view.results.workspace.input_feedback import markInvalid
    combo, form, _info = self.tab_widgets['drag']
    if combo.findData(unknown) < 0:
        combo.addItem(self.tr('{0} (not an OpenFOAM 13 model)').format(unknown), unknown)
    combo.setCurrentIndex(combo.findData(unknown))
    markInvalid(combo, rules.UNKNOWN_DRAG_TEXT.format(unknown))

    def _clear_when_changed(_index, combo=combo, unknown=unknown):
        from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid as mark
        if combo.currentData() == unknown:
            mark(combo, rules.UNKNOWN_DRAG_TEXT.format(unknown))
        else:
            clearInvalid(combo)
    combo.currentIndexChanged.connect(_clear_when_changed)


_load_keeping_unknown_drag.__wrapped__ = _load_replacing_unknown_drag
EulerPairDialog._load = _load_keeping_unknown_drag


# ----------------------------------------------------------------------------- FF-0433, the other pair models
# The same as drag above for virtual mass, lift, wall lubrication and turbulent dispersion
# (owner's standing v13 rule 2026-11-20; v13 New() citations in commands/models/euler_pair.py).
_load_replacing_unknown_models = EulerPairDialog._load


def _load_keeping_unknown_models(self):
    _load_replacing_unknown_models(self)
    from foamflow.commands.models import euler_pair as rules
    from foamflow.view.results.workspace.input_feedback import markInvalid
    for concept in rules.UNKNOWN_MODEL_CONCEPTS:
        unknown = rules.stored_unknown_model(self.db, self._pair_xpath(), concept)
        if unknown is None or concept not in self.tab_widgets:
            continue
        combo, _form, _info = self.tab_widgets[concept]
        if combo.findData(unknown) < 0:
            combo.addItem(self.tr('{0} (not an OpenFOAM 13 model)').format(unknown), unknown)
        combo.setCurrentIndex(combo.findData(unknown))
        text = rules.unknown_model_text(concept, unknown)
        markInvalid(combo, text)

        def _clear_when_changed(_index, combo=combo, unknown=unknown, text=text):
            from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid as mark
            if combo.currentData() == unknown:
                mark(combo, text)
            else:
                clearInvalid(combo)
        combo.currentIndexChanged.connect(_clear_when_changed)


_load_keeping_unknown_models.__wrapped__ = _load_replacing_unknown_models
EulerPairDialog._load = _load_keeping_unknown_models



# ---- GW.6 (widget decision models/16_euler_pair, owner-approved 2026-12-07) ------------------------------------
# The Drag tab gets three groups: 'Drag model' (Model + the coefficient rows of the chosen model), 'Swarm
# correction' (Type, then 'Exponent l' and 'Residual alpha (residualAlpha)' on full rows, shown only when the
# Tomiyama correction, the one that reads them, is chosen; TomiyamaSwarm.C:48-58) and 'Reverse direction
# (<continuous> dispersed in <dispersed>)' with its Model combo. The widgets are moved, never renamed.
# Appended so no cited line moves (FF-H712).
def _gw6EulerDragGroups(self):
    from PySide6.QtWidgets import QFormLayout as _QFL, QLayout as _QL
    if 'drag' not in self.tab_widgets:
        return
    combo = self.tab_widgets['drag'][0]
    tab = combo.parentWidget()
    tl = tab.layout()
    items = []
    while tl.count():
        items.append(tl.takeAt(0))
    sel_layout = items[0].layout()
    coeff_group = items[1].widget()
    rest = items[2:]

    model_group = QGroupBox(self.tr('Drag model'), tab)
    model_group.setObjectName('eulerPairDragModelGroup')
    mg = QVBoxLayout(model_group)
    mg.addLayout(sel_layout)
    mg.addWidget(coeff_group)
    tl.addWidget(model_group)
    for item in rest:                                   # a nested form (none for drag today) stays in place
        if item.widget() is not None:
            mg.addWidget(item.widget())

    swarm_group = QGroupBox(self.tr('Swarm correction'), tab)
    swarm_group.setObjectName('eulerPairSwarmGroup')
    sf = _QFL(swarm_group)
    old_rows = [item.layout() for item in rest if isinstance(item.layout(), _QL)]
    for row in old_rows:
        for i in reversed(range(row.count())):
            from foamflow.view.widgets.layout_items import widgetAt; w = widgetAt(row, i)  # noqa: E702 (layout_items, no bare itemAt)
            row.takeAt(i)
            if isinstance(w, QLabel):
                if w is getattr(self, '_reverse_labels', {}).get('drag'):
                    w.hide()                            # its text becomes the group title below
                    continue
                w.hide()
                w.deleteLater()
    sf.addRow(self.tr('Type:'), self._swarmType)
    sf.addRow(self.tr('Exponent l:'), self._swarmL)
    sf.addRow(self.tr('Residual alpha (residualAlpha):'), self._swarmResidual)
    self._swarmForm = sf
    tl.addWidget(swarm_group)

    reverse = getattr(self, '_reverse_combos', {}).get('drag')
    if reverse is not None:
        label = self._reverse_labels['drag']
        self._reverseDragGroup = QGroupBox(label.text().rstrip(':'), tab)
        self._reverseDragGroup.setObjectName('eulerPairReverseDragGroup')
        rf = _QFL(self._reverseDragGroup)
        rf.addRow(self.tr('Model:'), reverse)
        tl.addWidget(self._reverseDragGroup)
    tl.addStretch()

    def _show(*_):
        tom = self._swarmType.currentData() == 'Tomiyama'
        sf.setRowVisible(self._swarmL, tom)
        sf.setRowVisible(self._swarmResidual, tom)
    self._swarmType.currentIndexChanged.connect(_show)
    _show()


_gw6_euler_init_before = EulerPairDialog.__init__


def _gw6_euler_init(self, *args, **kwargs):
    _gw6_euler_init_before(self, *args, **kwargs)
    self._gw6EulerDragGroups()
    group = getattr(self, '_reverseDragGroup', None)
    combo = getattr(self, '_reverse_combos', {}).get('drag')
    if group is not None and combo is not None:
        group.setVisible(not combo.isHidden())          # FA-A28-14: hidden where v13 reads no reverse entry


from functools import update_wrapper as _gw6Wrap; _gw6Wrap(_gw6_euler_init, _gw6_euler_init_before)  # noqa: E702 (keeps the annotations the fixture recipe reads, FF-0770)
EulerPairDialog.__init__ = _gw6_euler_init
EulerPairDialog._gw6EulerDragGroups = _gw6EulerDragGroups

# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QDialog, QTabWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QComboBox, QLineEdit, QDialogButtonBox, QLabel, QWidget, QGroupBox,
    QCheckBox,
)

from foamflow.coredb import coredb
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
from foamflow.openfoam.v13.multiphase_options import MultiphaseOptionsRegistry
from foamflow.openfoam.constant.granular_phase import applyGranular, removeGranular
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.nested_model_form import NestedModelForm

# The nested (wrapper) drag/lift specs live in a Qt-free module so the
# GUI-option reconciler can read them without a QApplication. It reads the flat
# options YAML, which cannot describe a wrapper, and so used to report these
# models as unreachable when they were fully implemented.
from foamflow.view.setup.models.euler_nested_specs import (  # noqa: F401
    LIFT_WALLDAMPED_SPEC, DRAG_TIMESCALEFILTERED_SPEC,
    DRAG_TOMIYAMA_ANALYTIC_SPEC, NESTED_MODELS, nested_spec,
)

def set_db_value(db, parent_xpath, tag_name, value):
    target = f"{parent_xpath}/{tag_name}"
    if db.exists(target):
        db.setValue(target, str(value))
    else:
        db.addElementFromString(parent_xpath, f'<{tag_name} xmlns="https://foamflow.org">{value}</{tag_name}>')

class MultiphaseCoefficientForm(QWidget):
    """Dynamic layout generator for model coefficients."""
    def __init__(self, parent=None):
        super().__init__(parent)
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
            lbl.setStyleSheet(f"font-style: italic; color: {status_colors.muted()};")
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
        self.setWindowTitle(self.tr(f"Interfacial Models: {dispersed_name} in {continuous_name}"))
        self.resize(550, 420)

        self._setup_ui()
        self._load()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        
        # Info header
        header = QLabel(self)
        header.setText(self.tr(
            f"<b>Continuous Phase:</b> {MaterialDB.getName(self.continuous_mid)}<br>"
            f"<b>Dispersed Phase:</b> {MaterialDB.getName(self.dispersed_mid)}"
        ))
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
            form = MultiphaseCoefficientForm(group)
            group_layout.addWidget(form)
            tab_layout.addWidget(group)
            if concept in NESTED_MODELS:
                for label, nested_model, _spec in NESTED_MODELS[concept]:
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
            tab_layout.addStretch()

            # Connect combo box change to rebuild form
            combo.currentIndexChanged.connect(
                lambda _index, c=concept, cb=combo, f=form: self._on_model_changed(c, cb.currentData(), f)
            )

            self.tab_widgets[concept] = (combo, form, models_info)
            tab_label = concept.replace("_", " ").title()
            self.tabs.addTab(tab_widget, tab_label)

        self._setup_granular_tab()

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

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
        hint.setStyleSheet(f"color: {status_colors.muted()}; font-size: 11px;")
        outer.addWidget(hint)

        self._granBox = QGroupBox(self.tr("Kinetic Theory Settings"), tab)
        form = QFormLayout(self._granBox)
        coeff_defaults = opts.get('coefficients', {})

        self._granScalars = {}
        for key, label in (
            ('alphaMax', self.tr('Max packing fraction (alphaMax)')),
            ('e', self.tr('Restitution coefficient (e)')),
            ('alphaMinFriction', self.tr('Min frictional fraction (alphaMinFriction)')),
            ('residualAlpha', self.tr('Residual alpha')),
            ('specularityCoefficient', self.tr('Wall specularity coefficient')),
        ):
            edit = QLineEdit(str(coeff_defaults.get(key, '')), self._granBox)
            edit.setObjectName(f'eulerPairGranScalar_{key}')
            self._granScalars[key] = edit
            form.addRow(label, edit)

        self._granEquilibrium = QComboBox(self._granBox)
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
            combo = QComboBox(self._granBox)
            combo.setObjectName(f'eulerPairGranModel_{key}')
            for mk, mv in (opts.get(key + 's', {}) or {}).items():
                combo.addItem(mv.get('label', mk) if isinstance(mv, dict) else mk, mk)
            self._granModelCombos[key] = combo
            form.addRow(label, combo)

        # Frictional stress model + dynamic coefficients
        self._granFrictionalModel = QComboBox(self._granBox)
        self._granFrictionalModel.setObjectName('granFrictionalModel')
        for mk, mv in (opts.get('frictionalStressModels', {}) or {}).items():
            self._granFrictionalModel.addItem(mv.get('label', mk) if isinstance(mv, dict) else mk, mk)
        form.addRow(self.tr('Frictional stress model'), self._granFrictionalModel)
        self._granFrictionalForm = MultiphaseCoefficientForm(self._granBox)
        form.addRow(self._granFrictionalForm)
        self._granFrictionalModel.currentIndexChanged.connect(
            lambda _i: self._on_frictional_changed(self._granFrictionalModel.currentData()))

        # Phase pressure coefficients
        self._granPhasePressure = {}
        pp_defaults = opts.get('phasePressureCoeffs', {})
        for key in pp_defaults:
            edit = QLineEdit(str(pp_defaults.get(key, '')), self._granBox)
            edit.setObjectName(f'eulerPairPhasePressure_{key}')
            self._granPhasePressure[key] = edit
            form.addRow(self.tr(f'phasePressure: {key}'), edit)

        outer.addWidget(self._granBox)
        outer.addStretch()

        self._granEnable.toggled.connect(self._granBox.setEnabled)
        self.tabs.addTab(tab, self.tr('Granular'))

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

    def _save_granular(self):
        pair_xpath = self._pair_xpath()
        if not self._granEnable.isChecked():
            removeGranular(self.db, pair_xpath)
            return
        values = {'enabled': 'true', 'equilibrium': self._granEquilibrium.currentText()}
        for key, edit in self._granScalars.items():
            values[key] = edit.text().strip()
        for key, combo in self._granModelCombos.items():
            values[key] = combo.currentData()
        values['frictionalStressModel'] = self._granFrictionalModel.currentData()
        values['frictional'] = {k: v for k, v in self._granFrictionalForm.getValues().items()}
        values['phasePressure'] = {k: e.text().strip() for k, e in self._granPhasePressure.items()}
        applyGranular(self.db, pair_xpath, values)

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

    def accept(self):
        pair_xpath = self._pair_xpath()

        self._save_granular()

        # Save model selection and coefficients
        for concept, (reg_key, db_model_key, default_model) in self.concepts.items():
            combo, form, _ = self.tab_widgets[concept]
            selected_model = combo.currentData()
            set_db_value(self.db, pair_xpath, db_model_key, selected_model)

            if concept in NESTED_MODELS:
                if nested_spec(concept, selected_model) is not None:
                    import yaml
                    tree = {'_model': selected_model,
                            **self._nested_forms[concept].getValues()}
                    set_db_value(self.db, pair_xpath, f'{concept}Tree', yaml.safe_dump(tree))
                    continue
                # Non-nested selection: clear any prior tree so the flat path is used.
                set_db_value(self.db, pair_xpath, f'{concept}Tree', '')

            # Save coefficients
            coeffs = form.getValues()
            for name, val in coeffs.items():
                db_key = f"{concept}_{name}"
                # Save both standard tag and legacy tags to maintain full compatibility
                set_db_value(self.db, pair_xpath, db_key, val)
                if concept == "drag" and name == "residualRe":
                    set_db_value(self.db, pair_xpath, "dragResidualRe", val)
                elif concept == "virtual_mass" and name == "Cvm":
                    set_db_value(self.db, pair_xpath, "virtualMassCoefficient", val)
                elif concept == "lift" and name == "Cl":
                    set_db_value(self.db, pair_xpath, "liftCoefficient", val)

        super().accept()

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from typing import cast
import qasync

from PySide6.QtWidgets import QDialog, QFormLayout

from foamflow.view.setup.materials.thermos_dialog import ThermosDialog
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.material.material import MaterialType, Phase, SpecificHeatSpecification, DensitySpecification, TransportSpecification
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.view.setup.materials.thermos_dialog import thermosAdmitted
from foamflow.coredb import coredb
from foamflow.commands import session
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from .mixture_dialog_ui import Ui_MixtureDialog


class MixtureDialog(QDialog):
    def __init__(self, parent, mid):
        super().__init__(parent)
        self._ui = Ui_MixtureDialog()
        self._ui.setupUi(self)

        self._mid = mid
        self._xpath = MaterialDB.getXPath(mid)
        self._name = None
        db = coredb.CoreDB()
        self._phase = Phase(db.getValue(self._xpath + '/phase'))

        energyOn = ModelsDB.isEnergyModelOn()

        layout = cast(QFormLayout, self._ui.properties.layout())

        layout.setRowVisible(self._ui.specificHeatSpec, energyOn)

        if (self._phase == Phase.SOLID and not energyOn) \
            or (self._phase != Phase.SOLID and TurbulenceModelsDB.getModel() == TurbulenceModel.INVISCID):
            layout.setRowVisible(self._ui.transportSpec, False)

        # GG-135: the multicomponent mixing model (thermoType.mixture), stored
        # at <mixture>/mixture/transportModel (schema enumeration).
        # GG-021 / GG-212: the thermo package (thermoType.type), stored at
        # <mixture>/thermoType/type; "(derived)" leaves it to the writer.
        from PySide6.QtWidgets import QComboBox
        self._mixingModelCombo = QComboBox(self)
        self._mixingModelCombo.setObjectName('mixingModelCombo')
        self._mixingModelCombo.addItem('multicomponentMixture', 'multicomponentMixture')
        self._mixingModelCombo.addItem('coefficientWilkeMulticomponentMixture',
                                       'coefficientWilkeMulticomponentMixture')
        self._mixingModelCombo.setToolTip(self.tr(
            'How species transport properties are mixed (thermoType mixture).'))
        self._thermoTypeCombo = QComboBox(self)
        self._thermoTypeCombo.setObjectName('mixtureThermoTypeCombo')
        self._thermoTypeCombo.addItem(self.tr('(derived)'), '')
        self._thermoTypeCombo.addItem('heRhoThermo', 'heRhoThermo')
        self._thermoTypeCombo.addItem('hePsiThermo', 'hePsiThermo')
        self._thermoTypeCombo.setToolTip(self.tr(
            'thermoType type. (derived) lets the generator choose from gravity '
            'and the equation of state.'))
        layout.addRow(self.tr('Mixing Model'), self._mixingModelCombo)
        layout.addRow(self.tr('Thermo Package'), self._thermoTypeCombo)
        layout.setRowVisible(self._mixingModelCombo, self._phase != Phase.SOLID)
        layout.setRowVisible(self._thermoTypeCombo, self._phase != Phase.SOLID and energyOn)

        self._connectSignalsSlots(); _installRunHostHint(self)  # T9-R2 C: incompressiblePerfectGas needs a compiler

        self._updateEnabled()

        self._load()

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        db = coredb.CoreDB()
        self._name = MaterialDB.getName(self._mid)
        self._ui.name.setText(self._name)

        energyModelOn = ModelsDB.isEnergyModelOn()

        if energyModelOn:
            densitySpec = DensitySpecification(db.getValue(self._xpath + '/density/specification'))
        else:
            densitySpec = DensitySpecification.CONSTANT

        self._setupDensitySpec(densitySpec)

        if energyModelOn:
            # GG-330: the combo's items are enum members; a raw string missed
            # findData and showed (then saved) Constant over an imported JANAF.
            specificHeatSpec = SpecificHeatSpecification(
                db.getValue(self._xpath + '/specificHeat/specification'))
        else:
            specificHeatSpec = SpecificHeatSpecification.CONSTANT

        self._setupSpecificHeatSpec(specificHeatSpec)

        if energyModelOn or TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR:
            transportSpec = TransportSpecification(db.getValue(self._xpath + '/transport/specification'))
        else:
            transportSpec = TransportSpecification.CONSTANT

        self._setupTransportSpec(transportSpec)

        self._ui.massDiffusivity.setText(db.getValue(self._xpath + '/mixture/massDiffusivity'))

        primarySpecie = db.getValue(self._xpath + '/mixture/primarySpecie')
        species = MaterialDB.getSpecies(self._mid)
        for mid, name in species.items():
            self._ui.primarySpecie.addItem(name, mid)
            if mid == primarySpecie:
                self._ui.primarySpecie.setCurrentText(name)

        # GG-135 / GG-021 / GG-212
        modelXpath = self._xpath + '/mixture/transportModel'
        model = (db.getValue(modelXpath) if db.exists(modelXpath) else '') or 'multicomponentMixture'
        index = self._mixingModelCombo.findData(model)
        self._mixingModelCombo.setCurrentIndex(max(index, 0))
        typeXpath = self._xpath + '/thermoType/type'
        thermoType = (db.getValue(typeXpath) if db.exists(typeXpath) else '') or ''
        index = self._thermoTypeCombo.findData(thermoType)
        self._thermoTypeCombo.setCurrentIndex(max(index, 0))

    def _updateEnabled(self):
        facade = WorkflowAPIFacade.instance()
        self._ui.dialogContents.setEnabled(not facade.is_solver_active())
        self._ui.ok.setEnabled(not facade.is_solver_active())

    @qasync.asyncSlot()
    async def _accept(self):
        name = self._ui.name.text().strip()
        if name != self._name and MaterialDB.isMaterialExists(name):
            await AsyncMessageBox().information(self, self.tr("Input Error"),
                                                self.tr('Material name "{0}" is already exists.').format(name))
            return

        energyOn = ModelsDB.isEnergyModelOn()

        densitySpec = self._ui.densitySpec.currentData()

        if energyOn:  # specific heat is hidden if energer is turned off
            specificHeatSpec = self._ui.specificHeatSpec.currentData()
        else:
            specificHeatSpec = SpecificHeatSpecification.CONSTANT

        transportSpec = self._ui.transportSpec.currentData()

        # FF-0089. The multicomponent transport-averaging model is part of
        # the composed thermo type, and the two the schema offers are
        # instantiated over different equations of state. Ask about the model
        # this dialog will store (GG-135: it is now selected here).
        mixtureModel = self._mixingModelCombo.currentData() or None

        # FF-0128's premixed-table verdict (thermosAdmitted) now carries it.
        if  not await thermosAdmitted(self, MaterialType.MIXTURE, self._phase, densitySpec, specificHeatSpec, transportSpec,
                                      mixtureModel=mixtureModel):
            highlights = (densitySpec, specificHeatSpec, transportSpec)
            dialog = ThermosDialog(MaterialType.MIXTURE, self._phase, highlights, self)

            try:
                densitySpec, specificHeatSpec, transportSpec = await dialog.show()
            except asyncio.exceptions.CancelledError:
                return

            self._ui.densitySpec.setCurrentIndex(self._ui.densitySpec.findData(densitySpec))
            self._ui.specificHeatSpec.setCurrentIndex(self._ui.specificHeatSpec.findData(specificHeatSpec))
            self._ui.transportSpec.setCurrentIndex(self._ui.transportSpec.findData(transportSpec))

            return

        # S3-2: materials.mixture.set writes what the dialog shows in one transaction: the name, the
        # density / specific heat / transport specification of the mixture and of every specie, the mass
        # diffusivity, the primary specie, the mixing model and the thermo package ('' stores nothing).
        # The command repeats the checks above (the wrappers appended below run first in the window), so
        # a refusal here is a value the store rejects; its message is shown as the window showed it.
        # A refusal of another kind (a wrong type, an unknown mixture) is a defect and is raised.
        from foamflow.commands.errors import Conflict, ValidationFailed
        value = (lambda combo: getattr(combo.currentData(), 'value', combo.currentData()))

        # The settings below are read from the widgets as the former in-window write block read
        # them (a specification combo holds an enum; the command takes its value).
        # Where each setting lands (the mixture at self._xpath; specifications also on every specie):
        #   name              -> /name
        #   density           -> /density/specification
        #   specific_heat     -> /specificHeat/specification (energy on only)
        #   transport         -> /transport/specification (energy on, or a viscous turbulence model)
        #   mass_diffusivity  -> /mixture/massDiffusivity
        #   primary_specie    -> /mixture/primarySpecie
        #   mixing_model      -> /mixture/transportModel (GG-135; added when the case has none)
        #   thermo_type       -> /thermoType/type (GG-021 / GG-212; '' removes it: "(derived)")
        # A ValueException or DocumentInvalid from the store becomes a refusal with the message
        # dbErrorToMessage gives, and the transaction keeps nothing.

        settings = {
            'name': name,
            'density': value(self._ui.densitySpec),
            'specific_heat': value(self._ui.specificHeatSpec),
            'transport': value(self._ui.transportSpec),
            'mass_diffusivity': self._ui.massDiffusivity.text(),
            'primary_specie': self._ui.primarySpecie.currentData(),
            'mixing_model': self._mixingModelCombo.currentData(),
            'thermo_type': self._thermoTypeCombo.currentData() or '',
        }
        try:
            session().call('materials.mixture.set',
                           {'mid': self._mid, 'settings': {k: v for k, v in settings.items() if v is not None}})
        except (ValidationFailed, Conflict) as refusal:   # a taken name is conflict
            if refusal.details.get('reason') not in ('refused', 'thermos_not_admitted', 'duplicate_name'):
                raise
            await AsyncMessageBox().information(self, self.tr('Input Error'), refusal.message)
            return False















        self.accept()

    def _setupDensitySpec(self, spec):
        self._ui.densitySpec.clear()

        densitySpecs = MaterialDB.availableDensitySpec(MaterialType.MIXTURE, self._phase)

        texts = [MaterialDB.densitySpecToText(s) for s in densitySpecs]
        self._ui.densitySpec.setup(texts, densitySpecs, spec)

    def _setupSpecificHeatSpec(self, spec):

        self._ui.specificHeatSpec.clear()

        specificHeatSpecs = MaterialDB.availableSpecificHeatSpecs(MaterialType.MIXTURE, self._phase)

        texts = [MaterialDB.specificHeatSpecToText(s) for s in specificHeatSpecs]
        self._ui.specificHeatSpec.setup(texts, specificHeatSpecs, spec)

    def _setupTransportSpec(self, spec):
        self._ui.transportSpec.clear()

        transportSpecs = MaterialDB.availableTransportSpecs(MaterialType.MIXTURE, self._phase)

        texts = [MaterialDB.transportSpecToText(s) for s in transportSpecs]
        self._ui.transportSpec.setup(texts, transportSpecs, spec)


# triage17 round 3 (2026-10-17). A mixture whose density is rPolynomial is
# written from each specie's coefficients C, and an all-zero C makes the
# density infinite (generation refuses it: thermophysical_properties.
# _r_polynomial_c). Refuse it here, naming the species whose C must be
# entered. Appended so no cited line moves (FF-H712).
_acceptBeforeRPolynomial = MixtureDialog._accept.__wrapped__


def _speciesWithZeroRPolynomialC(mid) -> list:
    db = coredb.CoreDB()
    names = []
    for specie in MaterialDB.getSpecies(mid):
        xpath = MaterialDB.getXPath(specie) + '/density/rPolynomial/C'
        try:
            coeffs = [float(n) for n in db.getValue(xpath).split()] if db.exists(xpath) else []
        except ValueError:
            continue
        if not any(coeffs):
            names.append(MaterialDB.getName(specie))
    return names


@qasync.asyncSlot()
async def _acceptRefusingZeroRPolynomial(self):
    if self._ui.densitySpec.currentData() == DensitySpecification.R_POLYNOMIAL:
        missing = _speciesWithZeroRPolynomialC(self._mid)
        if missing:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(
                'rPolynomial density needs the coefficients C of every specie; '
                'all zero makes the density infinite. Enter C for: ') + ', '.join(missing))
            return
    await _acceptBeforeRPolynomial(self)


MixtureDialog._accept = _acceptRefusingZeroRPolynomial


# W3-P1 (2026-10-24). A mixture whose density is `polynomial` is written from
# each specie's icoPolynomial rhoCoeffs<8>, and a specie's schema default is
# `0`: rho = 0, and the thermo stops on SIGFPE in
# hConstThermo<icoPolynomial>::he (W3-P1 L5 smoke b4da90e1033ecf2f). Refuse it
# here, naming the species whose coefficients must be entered. Appended
# (FF-H712).
_acceptBeforeZeroPolynomial = MixtureDialog._accept.__wrapped__


def _speciesWithZeroPolynomial(mid) -> list:
    db = coredb.CoreDB()
    names = []
    for specie in MaterialDB.getSpecies(mid):
        xpath = MaterialDB.getXPath(specie) + '/density/polynomial'
        try:
            coeffs = [float(n) for n in db.getValue(xpath).split()] if db.exists(xpath) else []
        except ValueError:
            continue
        if not any(coeffs):
            names.append(MaterialDB.getName(specie))
    return names


def _chemistryIsOn(db=None) -> bool:
    """FF-0179: whether the case builds a chemistryModel -- chemistry switched
    on, or the effective combustion model integrates finite-rate chemistry."""
    from foamflow.coredb.combustion_model_db import CombustionModelDB
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    from foamflow.openfoam.v13.combustion_registry import CombustionRegistry, effective_combustion_model
    db = db or coredb.CoreDB()
    if SpeciesCombustionModelDB.getChemistryParams(db).get('enabled'):
        return True
    try:
        key = CombustionModelDB.getCombustionModel().value
        return CombustionRegistry.instance().uses_chemistry(effective_combustion_model(key, db))
    except Exception:
        return False


@qasync.asyncSlot()
async def _acceptRefusingZeroPolynomial(self):
    # FF-0179: reactions sum the specie thermo coefficients, and
    # noCoefficientMixing(icoPolynomial) refuses that at wmake time.
    if self._ui.densitySpec.currentData() == DensitySpecification.POLYNOMIAL and _chemistryIsOn():
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(
            'Polynomial density cannot be used with chemistry: reactions sum the '
            'specie thermo coefficients, which OpenFOAM v13 refuses for icoPolynomial. '
            'Choose another density model or switch chemistry off.'))
        return
    if self._ui.densitySpec.currentData() == DensitySpecification.POLYNOMIAL:
        missing = _speciesWithZeroPolynomial(self._mid)
        if missing:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(
                'Polynomial density needs the coefficients of every specie; '
                'all zero makes the density zero. Enter them for: ') + ', '.join(missing))
            return
    await _acceptBeforeZeroPolynomial(self)


MixtureDialog._accept = _acceptRefusingZeroPolynomial


# FF-0302: every refusal of materials.mixture.set is shown and the dialog stays
# open; before, a refusal with a reason other than refused / thermos_not_admitted
# / duplicate_name (a value outside the choices, a wrong type) left the slot
# with no message.
_acceptRaisingOtherRefusals = MixtureDialog._accept.__wrapped__


@qasync.asyncSlot()
async def _acceptShowingEveryRefusal(self):
    from foamflow.commands.errors import CommandError
    try:
        await _acceptRaisingOtherRefusals(self)
    except CommandError as refusal:
        await AsyncMessageBox().information(self, self.tr('Input Error'), refusal.message)


MixtureDialog._accept = MixtureDialog._acceptShowingEveryRefusal = _acceptShowingEveryRefusal


# T9-R2 job C (appended so no cited line moves, FF-H712): incompressiblePerfectGas stays offered; OpenFOAM 13
# ships no pre-built combination with it, so the run host needs a C++ compiler. The note shows under the
# density selector while that option is selected (one text: foamflow/base/material/run_host_compiler.py).
def _installRunHostHint(self):
    from foamflow.base.material.run_host_compiler import installDensityRunHostHint, placeUnder
    self._densityRunHostHint = installDensityRunHostHint(self._ui.densitySpec, placeUnder(self._ui.densitySpec))


# GW.6 lane A, materials/05_mixture (owner yes 2026-12-07, Fable layout): Name, then Composition (Primary specie,
# Mixing model), Property models (Density, Specific heat, Transport, Mass diffusivity D with m2/s after the field),
# and Thermo package in a closed Advanced section with its note. The rows are moved, not rebuilt: every widget and
# objectName stays, each keeps the visibility rule __init__ gave it, and the save reads the same widgets.
# DF-21: Mass Diffusivity may be empty (no v13 default); the case that reads it refuses it empty.
# Appended so no cited line moves (FF-H712).
MASS_DIFFUSIVITY_TIP = ('Fed to Fickian diffusion (mixtureDiffusionCoefficients yes, v13 Fickian.C:172-193) for every '
                        'specie without a per-specie value, and to the droplet liquid D. No v13 default: a case that '
                        'reads it refuses it empty.')
THERMO_PACKAGE_NOTE = '(derived) leaves the choice to FoamFlow; heRhoThermo / hePsiThermo force it.'

_initBeforeGrouping = MixtureDialog.__init__


def _takeRow(form, field):
    """Take ``field``'s row out of ``form``; its label widget (or None) and whether the row was visible."""
    visible = form.isRowVisible(field)
    taken = form.takeRow(field)
    label = taken.labelItem.widget() if taken.labelItem is not None else None
    return label, visible


def _groupMixtureDialog(self):
    from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    ui = self._ui
    form = cast(QFormLayout, ui.properties.layout())
    hint = getattr(self, '_densityRunHostHint', None)
    rows = {}
    for field in (ui.densitySpec, ui.specificHeatSpec, ui.transportSpec, ui.massDiffusivity, ui.primarySpecie,
                  self._mixingModelCombo, self._thermoTypeCombo):
        rows[field] = _takeRow(form, field)
    if hint is not None and form.indexOf(hint) >= 0:
        form.takeRow(hint)

    def labelled(field, text):
        label, _visible = rows[field]
        if label is None:
            label = QLabel(self)
        label.setText(text)
        return label

    composition = QGroupBox(self.tr('Composition'), ui.properties)
    composition.setObjectName('mixtureCompositionGroup')
    cform = QFormLayout(composition)
    cform.addRow(labelled(ui.primarySpecie, self.tr('Primary specie')), ui.primarySpecie)
    cform.addRow(labelled(self._mixingModelCombo, self.tr('Mixing model')), self._mixingModelCombo)

    models = QGroupBox(self.tr('Property models'), ui.properties)
    models.setObjectName('mixturePropertyModelsGroup')
    mform = QFormLayout(models)
    mform.addRow(labelled(ui.densitySpec, self.tr('Density')), ui.densitySpec)
    if hint is not None:
        mform.addRow(hint)
    mform.addRow(labelled(ui.specificHeatSpec, self.tr('Specific heat')), ui.specificHeatSpec)
    mform.addRow(labelled(ui.transportSpec, self.tr('Transport')), ui.transportSpec)
    dRow = QWidget(models)
    dRow.setObjectName('massDiffusivityRow')
    dLay = QHBoxLayout(dRow)
    dLay.setContentsMargins(0, 0, 0, 0)
    dLay.addWidget(ui.massDiffusivity, 1)
    unit = QLabel('m²/s', dRow)
    unit.setObjectName('massDiffusivityUnit')
    dLay.addWidget(unit)
    ui.massDiffusivity.setPlaceholderText(self.tr('no default; e.g. 2e-05'))
    ui.massDiffusivity.setToolTip(self.tr(MASS_DIFFUSIVITY_TIP))
    mform.addRow(labelled(ui.massDiffusivity, self.tr('Mass diffusivity, D')), dRow)

    advanced = CollapsibleGroup(self.tr('Advanced'), 'mixtureAdvanced', ui.properties)
    body = QWidget(advanced.body())
    aform = QFormLayout(body)
    aform.setContentsMargins(0, 0, 0, 0)
    aform.addRow(labelled(self._thermoTypeCombo, self.tr('Thermo package')), self._thermoTypeCombo)
    note = QLabel(self.tr(THERMO_PACKAGE_NOTE), body)
    note.setObjectName('thermoPackageNote')
    note.setWordWrap(True)
    aform.addRow(note)
    advanced.setBodyWidget(body)

    form.addRow(composition)
    form.addRow(models)
    form.addRow(advanced)

    # the visibility each row had (energy, phase, inviscid rules of __init__), unchanged
    for field, (_label, visible) in rows.items():
        if field is ui.massDiffusivity:
            mform.setRowVisible(dRow, visible)
        elif field in (ui.primarySpecie, self._mixingModelCombo):
            cform.setRowVisible(field, visible)
        elif field is self._thermoTypeCombo:
            advanced.setVisible(visible)
        else:
            mform.setRowVisible(field, visible)


def _initGrouped(self, parent, mid):
    _initBeforeGrouping(self, parent, mid)
    _groupMixtureDialog(self)


MixtureDialog.__init__ = _initGrouped

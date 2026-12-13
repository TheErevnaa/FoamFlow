#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Material library actions inside ``MaterialDialog`` (06_INTEGRATION_PLAN sections 4 and 5).

``installLibraryActions(dialog)`` is called once from ``MaterialDialog.__init__`` and adds:

* "Save to My Library..." in the button bar: the case material as stored in CoreDB
  (constants, models, tables, references of its library origin, the data points and fit
  metadata of this session's fits; ``materials.user_library.case_spec``) -> :class:`SaveToLibraryDialog`;
* a "Fit..." button next to density, specific heat, viscosity and thermal conductivity
  -> :class:`PropertyFitDialog`. "Use in case" there writes CoreDB (``materials.material.apply_fit``);
  this module then mirrors the written values into the open dialog so its OK keeps them, and
  Cancel puts the material back (``materials.material.snapshot`` / ``restore``; S3-1).

Kept in its own module so no line of material_dialog.py moves (FF-H712).
"""
from __future__ import annotations

import logging

from PySide6.QtWidgets import QPushButton

from foamflow.base.material import case_library
from foamflow.base.material.material import (
    DensitySpecification, MaterialType, Phase, SpecificHeatSpecification, TransportSpecification)
from foamflow.commands import session
from foamflow.commands.errors import CommandError
from foamflow.commands.materials import specdata
from foamflow.coredb import coredb
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_schema import JanafSpecificHeat

FIT_BUTTON_NAMES = {'rho': 'densityFit', 'Cp': 'specificHeatFit', 'mu': 'viscosityFit',
                    'kappa': 'thermalConductivityFit'}


def _catalog():
    from foamflow.base.material.library import default_catalog
    return default_catalog()


def _comboSpecs(combo) -> list:
    return [combo.itemData(i) for i in range(combo.count())]


logger = logging.getLogger(__name__)


class MaterialLibraryActions:
    def __init__(self, dialog):
        self._d = dialog
        self.fits: dict = {}            # model key -> model (fits used in the case this session)
        self.dataPoints: list = []      # DataPoints of those fits
        self.fitDialog = None
        self.saveDialog = None
        # A2-06: "Use in case" writes the project at once; Cancel on the
        # material dialog puts the material back as it was before the first fit.
        self.caseSnapshot = None
        dialog.rejected.connect(self.restoreCase)
        dialog.accepted.connect(self._forgetSnapshot)
        ui = dialog._ui
        tr = dialog.tr

        self.saveButton = QPushButton(tr('Save to My Library...'), dialog)
        self.saveButton.setObjectName('saveToLibraryButton')
        self.saveButton.setToolTip(tr('Save this material, as stored in the case, as a new entry of your '
                                      'material library. Press OK first to include unsaved edits.'))
        bar = ui.ok.parentWidget().layout()
        bar.insertWidget(1, self.saveButton)     # after the stretch, left of Reset / OK / Cancel
        self.saveButton.clicked.connect(lambda: self.openSaveDialog())

        self.fitButtons = {}
        placements = (('rho', ui.densityEdit), ('Cp', ui.specificHeatEdit), ('mu', ui.transportSpec),
                      ('kappa', ui.transportSpec))
        for prop, anchor in placements:
            label = {'rho': tr('Fit...'), 'Cp': tr('Fit...'), 'mu': tr('Fit μ...'), 'kappa': tr('Fit κ...')}[prop]
            button = QPushButton(label, anchor.parentWidget())
            button.setObjectName(FIT_BUTTON_NAMES[prop])
            button.setToolTip(tr('Fit {0} to library or measured data').format(case_library.PROPERTY_LABELS[prop][0]))
            anchor.parentWidget().layout().addWidget(button)
            button.clicked.connect(lambda _c=False, p=prop: self.openFitDialog(p))
            self.fitButtons[prop] = button
        solid = dialog._phase == Phase.SOLID
        self.fitButtons['mu'].setVisible(not solid)
        # The specification combos are filled by MaterialDialog._load (after this runs) and
        # refilled on Reset: follow them.
        for combo in (ui.densitySpec, ui.specificHeatSpec, ui.transportSpec):
            combo.currentIndexChanged.connect(lambda _i: self.refreshFitButtons())
        self.refreshFitButtons()

    def refreshFitButtons(self):
        tr = self._d.tr
        for prop in case_library.PROPERTIES:
            ok = bool(self.writableForms(prop))
            self.fitButtons[prop].setEnabled(ok)
            self.fitButtons[prop].setToolTip(
                tr('Fit {0} to library or measured data').format(case_library.PROPERTY_LABELS[prop][0]) if ok
                else tr('No fitted form of this property can be written with the models offered here.'))

    # ------------------------------------------------------------------ context
    def availableSpecs(self, prop) -> list:
        ui = self._d._ui
        combo = {'rho': ui.densitySpec, 'Cp': ui.specificHeatSpec, 'mu': ui.transportSpec,
                 'kappa': ui.transportSpec}[prop]
        return _comboSpecs(combo)

    def writableForms(self, prop) -> list:
        return case_library.writableForms(prop, self.availableSpecs(prop))

    def admitted(self, prop, spec):
        """None when switching ``prop`` to ``spec`` keeps an admitted thermo combination."""
        d = self._d
        if d._type == MaterialType.SPECIE:
            return None
        ui = d._ui
        density, cp, transport = ui.densitySpec.currentData(), ui.specificHeatSpec.currentData(), ui.transportSpec.currentData()
        if prop == 'rho':
            density = spec
        elif prop == 'Cp':
            cp = spec
        else:
            transport = spec
        from foamflow.base.material.database import materialsBase
        try:
            if materialsBase.validateThermos(d._type, d._phase, density, cp, transport):
                return None
        except Exception:
            return None     # the dialog's OK checks again with its own messages
        return d.tr('OpenFOAM v13 has no thermo for {0} + {1} + {2} here. Change the other models first, '
                    'or pick another form.').format(getattr(density, 'value', density),
                                                    getattr(cp, 'value', cp), getattr(transport, 'value', transport))

    def context(self, prop):
        from foamflow.base.material import tabulated
        from foamflow.coredb.general_db import GeneralDB
        from .property_fit_dialog import FitContext
        d = self._d
        db = coredb.CoreDB()
        catalog = _catalog()
        origin = case_library.readLibraryOrigin(db, d._xpath)
        caseTable = None
        try:
            tab = d._tabulated.data() if not d._tabulated.isHidden() else tabulated.load(db, d._xpath)
            caseTable = tab.tables.get(case_library.TABLE_FIELD[prop])
        except Exception:
            caseTable = None
        try:
            W = float(d._ui.molecularWeight.text())
        except ValueError:
            W = None
        try:
            hf = float(d._ui.standardStateEnthalpy.text() or 0)
        except ValueError:
            hf = 0.0
        try:
            p = float(CoreDBReader().getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        except (LookupError, ValueError, AttributeError):
            p = 101325.0
        return FitContext(prop=prop, phase=d._phase, xpath=d._xpath, materialName=d._ui.name.text(),
                          availableSpecs=self.availableSpecs(prop), catalog=catalog,
                          originId=(origin or {}).get('id'), caseTable=caseTable, molecularWeight=W, hf=hf,
                          pressure=p or 101325.0, admitted=self.admitted, selections=self.selections)

    def selections(self) -> dict:
        """The specifications the dialog shows (unsaved), for the command's admission check."""
        ui = self._d._ui
        return {'density': getattr(ui.densitySpec.currentData(), 'value', None),
                'specific_heat': getattr(ui.specificHeatSpec.currentData(), 'value', None),
                'transport': getattr(ui.transportSpec.currentData(), 'value', None)}

    # ------------------------------------------------------------------ fit
    def openFitDialog(self, prop):
        from .property_fit_dialog import PropertyFitDialog
        self._takeSnapshot()
        self.fitDialog = PropertyFitDialog(self._d, self.context(prop))
        self.fitDialog.usedInCase.connect(self.fitUsed)
        self.fitDialog.saveRequested.connect(self.fitSaveRequested)
        self.fitDialog.open()
        return self.fitDialog

    def _takeSnapshot(self):
        if self.caseSnapshot is not None:
            return
        try:
            self.caseSnapshot = session().call('materials.material.snapshot', {'mid': self._d._mid})['xml']
        except CommandError:
            logger.warning('No material element to snapshot at %s', self._d._xpath, exc_info=True)

    def _forgetSnapshot(self):
        self.caseSnapshot = None

    def restoreCase(self):
        """Undo what "Use in case" wrote, when the material dialog is cancelled (A2-06)."""
        snapshot, self.caseSnapshot = self.caseSnapshot, None
        if snapshot is None or not self.fits:
            return
        try:
            session().call('materials.material.restore', {'mid': self._d._mid, 'xml': snapshot})
        except Exception:
            logger.error('Could not restore the material after Cancel', exc_info=True)

    def fitUsed(self, prop, result, outcome):
        """Mirror what "Use in case" wrote into the open MaterialDialog so its OK keeps it."""
        d = self._d
        ui = d._ui
        key, model = case_library.libraryModelFromFit(prop, d._phase.value, result,
                                                      source=getattr(self.fitDialog, '_dataSourceDesc', None))
        case_library.mergeModel(self.fits, key, model)
        if self.fitDialog is not None:
            for dp in self.fitDialog.dataPoints():
                self.dataPoints = [p for p in self.dataPoints if p.name != dp.name] + [dp]
        leaves = outcome.leaves
        form = result.form
        if prop == 'rho':
            if form == 'const':
                ui.constantDensity.setText(leaves['/density/constant'])
            elif form == 'polynomial':
                d._polynomialDensity = leaves['/density/polynomial']
            elif form == 'rPolynomial':
                d._rPolynomialCEdit.setText(leaves['/density/rPolynomial/C'])
            elif form == 'Boussinesq':
                ui.boussinesqRho0.setText(leaves['/density/boussinesq/rho0'])
                ui.boussinesqT0.setText(leaves['/density/boussinesq/T0'])
                ui.boussinesqBeta.setText(leaves['/density/boussinesq/beta'])
            combo = ui.densitySpec
        elif prop == 'Cp':
            if form == 'const':
                ui.constantSpecificHeat.setText(leaves['/specificHeat/constant'])
            elif form == 'polynomial':
                d._specificHeats[SpecificHeatSpecification.POLYNOMIAL] = leaves['/specificHeat/polynomial']
            elif form == 'janaf':
                j = '/specificHeat/janaf/'
                d._specificHeats[SpecificHeatSpecification.JANAF] = JanafSpecificHeat(
                    lowTemperature=leaves[j + 'lowTemperature'], commonTemperature=leaves[j + 'commonTemperature'],
                    highTemperature=leaves[j + 'highTemperature'], lowCoefficients=leaves[j + 'lowCoefficients'],
                    highCoefficients=leaves[j + 'highCoefficients'])
            combo = ui.specificHeatSpec
        else:
            if form == 'const':
                if prop == 'mu':
                    ui.viscosityConstant.setText(leaves['/transport/viscosity'])
                else:
                    ui.thermalConductivityConstant.setText(leaves['/transport/thermalConductivity'])
            elif form == 'polynomial':
                if prop == 'mu':
                    d._viscosities[TransportSpecification.POLYNOMIAL] = leaves['/transport/polynomial/viscosity']
                else:
                    d._polynomialThermalConductivity = leaves['/transport/polynomial/thermalConductivity']
            elif form == 'sutherland':
                ui.sutherlandCoefficient.setText(leaves['/transport/sutherland/coefficient'])
                ui.sutherlandTemperature.setText(leaves['/transport/sutherland/temperature'])
            combo = ui.transportSpec
        if outcome.specification is not None:
            i = combo.findData(outcome.specification)
            if i >= 0:
                combo.setCurrentIndex(i)

    def fitSaveRequested(self, prop, model, dataPoints):
        key, m = model
        fits = dict(self.fits)
        case_library.mergeModel(fits, key, m)
        dps = [p for p in self.dataPoints if p.name not in {dp.name for dp in dataPoints}] + list(dataPoints)
        return self.openSaveDialog(extra=fits, dataPoints=dps, forceExtra={key})

    # ------------------------------------------------------------------ save
    def buildSpec(self, extra=None, dataPoints=None, forceExtra=()):
        # session fits only where the case still uses that model (or the caller asks for it)
        points = self.dataPoints if dataPoints is None else dataPoints
        data = session().call('materials.user_library.case_spec', {
            'mid': self._d._mid, 'fits': self.fits if extra is None else extra,
            'data_points': [specdata.data_point_to_data(dp) for dp in points], 'force_fits': sorted(forceExtra)})
        return specdata.spec_from_data(data['spec'])

    def openSaveDialog(self, extra=None, dataPoints=None, forceExtra=()):
        from .user_library_dialog import SaveToLibraryDialog
        spec = self.buildSpec(extra, dataPoints, forceExtra)
        self.saveDialog = SaveToLibraryDialog(self._d, spec, _catalog())
        self.saveDialog.open()
        return self.saveDialog


def installLibraryActions(dialog) -> MaterialLibraryActions:
    dialog._libraryActions = MaterialLibraryActions(dialog)
    return dialog._libraryActions

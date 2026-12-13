#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Optional thermo entries on the Material dialog (wave 5, GTHM).

One group of rows, each bound to an optional leaf under ``<material>/thermoType``
whose absence means "v13's default, write nothing". A row is shown only for the
phases it applies to. Switch rows store ``false`` when unticked and remove the
leaf when ticked (the v13 default), combo rows remove the leaf on the first
(default) item and text rows remove it when blank, so an untouched material keeps
writing byte-identical output.

Scan ids: MA-002 (dpdt), MOD-014 / MOD-015 / MA-007 (solid thermo model, Kappa,
uniform | zonal | file property types), MA-008 (liquidProperties overrides).
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QLineEdit

from foamflow.base.material.material import MaterialType, Phase
from foamflow.openfoam.constant.material_extras import (EOS_VARIANTS, POWER_THERMO_VARIANTS, TRANSPORT_VARIANTS, PROPERTY_TYPES, SOLID_MODELS, SOLID_THERMO_VARIANTS,
                                                        SOLID_TRANSPORT_VARIANTS, BUILTIN_SOLID_CLASSES)

NS = 'xmlns="https://foamflow.org"'


@dataclass(frozen=True)
class _Row:
    key: str            # leaf name under thermoType
    kind: str           # 'switch' | 'combo' | 'text'
    label: str
    tip: str
    phases: tuple       # phases the row applies to
    items: tuple = ()   # combo items; the first one is the default (leaf removed)
    needsEnergy: bool = False
    nonMixtureOnly: bool = False
    atMaterial: bool = False   # leaf sits directly under <material>, not under thermoType


_PROPERTY_TIP = ('uniform: one value; zonal: a value per cell zone (list the zones below); '
                 'file: read the field from constant/<region>/<property>.')

ROWS = (
    _Row('dpdt', 'switch', 'Include dp/dt Term',
         'Include the dp/dt term in the energy equation (v13 basicThermo "dpdt", default on). '
         'Unticking writes dpdt false.',
         (Phase.GAS, Phase.LIQUID), needsEnergy=True), _Row('pressureWorkAlphaLimit', 'text', 'Pressure Work Alpha Limit', 'Multiphase Euler: up to this phase volume fraction the pressure work is left out of the phase energy equation; from twice the value it is in full (v13 ThermalPhaseModel.C:44-53). Blank is the default, 0: no limit.', (Phase.GAS, Phase.LIQUID, Phase.SOLID), needsEnergy=True),
    _Row('solidModel', 'combo', 'Solid Thermo Model',
         'heSolidThermo (default), constSolidThermo (constant rho, Cv, kappa; used by the CHT '
         'tutorials) or constAnisoSolidThermo (anisotropic conductivity Kappa).',
         (Phase.SOLID,), SOLID_MODELS),
    _Row('Kappa', 'text', 'Anisotropic Kappa [kx ky kz]',
         'Thermal conductivity components kx ky kz, e.g. 380 190 95. Read by constAnisoSolidThermo '
         '(as Kappa) and by the constAnisoSolid transport (as kappa); the scalar conductivity of the '
         'Transport section is not used for those.',
         (Phase.SOLID,)),
    _Row('rhoType', 'combo', 'Density Type', _PROPERTY_TIP, (Phase.SOLID,), PROPERTY_TYPES),
    _Row('rhoZones', 'text', 'Density Zones', 'zoneName value; zoneName value (zonal only).',
         (Phase.SOLID,)),
    _Row('CvType', 'combo', 'Specific Heat Type', _PROPERTY_TIP, (Phase.SOLID,), PROPERTY_TYPES),
    _Row('CvZones', 'text', 'Specific Heat Zones', 'zoneName value; zoneName value (zonal only).',
         (Phase.SOLID,)),
    _Row('kappaType', 'combo', 'Conductivity Type', _PROPERTY_TIP, (Phase.SOLID,), PROPERTY_TYPES),
    _Row('kappaZones', 'text', 'Conductivity Zones', 'zoneName value; zoneName value (zonal only).',
         (Phase.SOLID,)),
    _Row('liquidOverrides', 'text', 'Liquid Property Overrides',
         'Override coefficients of the built-in liquid class as "name value" pairs, e.g. '
         'Tc 650 omega 0.34 (MA-008; v13 liquidProperties::readIfPresent).',
         (Phase.LIQUID,)),
    _Row('solidPropertiesClass', 'combo', 'Cloud Solid Properties',
         'How a particle cloud takes this solid: typed coefficients (rho, Cp, kappa, ... from this '
         'material) or an OpenFOAM 13 built-in class (C graphite, CaCO3, ash), written as the bare '
         'keyword in solids and naming the cloud solid component (GAP-V02-17..19; '
         'solidMixtureProperties.C:40-53).',
         (Phase.SOLID,), ('typed coefficients',) + BUILTIN_SOLID_CLASSES),
    _Row('solidTransport', 'combo', 'Solid Transport Model',
         'Default (constIsoSolid / polynomialSolid / tabulatedSolid by the conductivity type) or '
         'a v13 solid transport: constAnisoSolid, exponentialSolid (MOD-016).',
         (Phase.SOLID,), ('default',) + SOLID_TRANSPORT_VARIANTS),
    _Row('solidTransportCoeffs', 'text', 'Solid Transport Coefficients',
         '"name value" pairs for exponentialSolid, e.g. kappa0 380 n0 0.1 Tref 300. '
         'constAnisoSolid takes its kx ky kz from the Kappa field above.', (Phase.SOLID,)),
    _Row('solidThermoModel', 'combo', 'Solid Thermo Variant',
         'Default (eConst / ePolynomial / eTabulated) or ePower, eIcoTabulated (MOD-016).',
         (Phase.SOLID,), ('default',) + SOLID_THERMO_VARIANTS),
    _Row('solidThermoCoeffs', 'text', 'Solid Thermo Coefficients',
         'ePower: "name value" pairs C0 230 n0 3 Tref 470 (hf is taken from the material). '
         'eIcoTabulated: a "T value" Cv table.',
         (Phase.SOLID,)),
    _Row('eosVariant', 'combo', 'Extra Equation of State',
         'Default (the density specification above), adiabaticPerfectFluid (p0 rho0 gamma B; constant '
         'viscosity and specific heat only, MOD-017) or icoTabulated (temperature tables, MOD-018).',
         (Phase.LIQUID, Phase.GAS), ('default',) + EOS_VARIANTS, nonMixtureOnly=True),
    _Row('eosCoeffs', 'text', 'Equation of State Coefficients',
         'adiabaticPerfectFluid: p0 1e5 rho0 1000 gamma 7 B 3e8; linear: psi 1e-5 rho0 1000 (rho = rho0 + psi p).', (Phase.LIQUID, Phase.GAS),
         nonMixtureOnly=True),
    _Row('tabRho', 'text', 'icoTabulated Density Table',
         '"T value T value ..." (K, kg/m3); icoTabulated only.', (Phase.LIQUID, Phase.GAS),
         nonMixtureOnly=True),
    _Row('tabCp', 'text', 'icoTabulated Cp / Cv Table',
         '"T value ..." (J/kg/K): Cp for sensible enthalpy, Cv for internal energy.',
         (Phase.LIQUID, Phase.GAS), nonMixtureOnly=True),
    _Row('tabMu', 'text', 'icoTabulated Viscosity Table',
         '"T value ..." (Pa s). Not used with an Extra Transport Model (FF-0887).',
         (Phase.LIQUID, Phase.GAS), nonMixtureOnly=True),
    _Row('tabKappa', 'text', 'icoTabulated Conductivity Table',
         '"T value ..." (W/m/K). Not used with an Extra Transport Model (FF-0887).',
         (Phase.LIQUID, Phase.GAS), nonMixtureOnly=True),
    _Row('fluidThermoModel', 'combo', 'Extra Thermo Model',
         'Default (constant specific heat) or power: hPower / ePower follow the energy form '
         '(OpenFOAM 13 hPowerThermo.C:30-47). Pure fluids with constant specific heat only.',
         (Phase.LIQUID, Phase.GAS), ('default',) + POWER_THERMO_VARIANTS, nonMixtureOnly=True),
    _Row('fluidThermoCoeffs', 'text', 'Extra Thermo Coefficients',
         'power: C0 230 n0 3 Tref 470 (hf is taken from the material).', (Phase.LIQUID, Phase.GAS),
         nonMixtureOnly=True),
    _Row('constKappa', 'text', 'Constant Conductivity kappa [W/m/K]',
         'Constant transport: write kappa instead of Pr (constTransport.C:40-56 reads exactly one of '
         'them). Blank keeps the Prandtl number.', (Phase.LIQUID, Phase.GAS), nonMixtureOnly=True),
    _Row('transportModel', 'combo', 'Extra Transport Model',
         'Default or Andrade, WLF, logPolynomial (MA-010). v13 has no prebuilt version of these, '
         'so the solver compiles the combination on first use.',
         (Phase.LIQUID, Phase.GAS), ('default',) + TRANSPORT_VARIANTS, nonMixtureOnly=True),
    _Row('transportCoeffs', 'text', 'Extra Transport Coefficients',
         'Andrade: muCoeffs (a b c d e) kappaCoeffs (a b c d e); WLF: mu0 .. Tr .. C1 .. C2 .. Pr ..; '
         'logPolynomial: muLogCoeffs<8> (8 values) kappaLogCoeffs<8> (8 values).',
         (Phase.LIQUID, Phase.GAS), nonMixtureOnly=True),
    _Row('standardStateEntropy', 'text', 'Standard-State Entropy Sf [J/kg/K]',
         'Sf of the polynomial thermo models; blank writes 0 (MA-009).',
         (Phase.GAS, Phase.LIQUID, Phase.SOLID), atMaterial=True),
)


SOLID_VARIANT_ROWS = ('solidTransport', 'solidTransportCoeffs',
                      'solidThermoModel', 'solidThermoCoeffs')


class ThermoExtrasWidget(QGroupBox):
    @classmethod
    def attach(cls, dialog, layout, phase, materialType, energyOn):
        widget = cls(dialog, phase, materialType, energyOn)
        layout.addWidget(widget)
        return widget

    def __init__(self, parent, phase, materialType, energyOn):
        super().__init__(parent)
        self.setObjectName('thermoExtrasGroup')
        self.setTitle(self.tr('Additional Thermo Options'))
        self._editors = {}
        form = QFormLayout(self)
        for row in ROWS:
            if phase not in row.phases or (row.needsEnergy and not energyOn) or not _rowInThisCase(row):  # PF-9
                continue
            if row.nonMixtureOnly and materialType != MaterialType.NONMIXTURE:
                continue
            if row.kind == 'switch':
                editor = QCheckBox(self)
                editor.setChecked(True)
            elif row.kind == 'combo':
                editor = QComboBox(self)
                editor.addItems(list(row.items))
            else:
                editor = QLineEdit(self)
            editor.setObjectName(f'thermoExtra_{row.key}')
            editor.setToolTip(self.tr(row.tip))
            self._editors[row.key] = (row, editor)
            form.addRow(self.tr(row.label), editor)
        self.setVisible(bool(self._editors))
        self._form = form
        if 'solidModel' in self._editors:
            self._editors['solidModel'][1].currentIndexChanged.connect(self._updateSolidVariants)
        self._updateSolidVariants()

    def _solidVariantsOffered(self) -> bool:
        """FA-A03-4: constSolidThermo / constAnisoSolidThermo read only their
        rho, Cv and kappa sub-dictionaries (constSolidThermo), so the transport
        and thermo variants apply under heSolidThermo only."""
        entry = self._editors.get('solidModel')
        return entry is None or entry[1].currentIndex() <= 0

    def _updateSolidVariants(self, *_):
        offered = self._solidVariantsOffered()
        for key in SOLID_VARIANT_ROWS:
            if key in self._editors:
                self._form.setRowVisible(self._editors[key][1], offered)

    def _xp(self, xpath, key):
        row = self._editors[key][0]
        return f'{xpath}/{key}' if row.atMaterial else f'{xpath}/thermoType/{key}'

    def _read(self, db, xpath, key):
        xp = self._xp(xpath, key)
        try:
            return (db.getValue(xp) or '').strip() if db.exists(xp) else ''
        except (LookupError, TypeError, ValueError):
            return ''

    def load(self, db, xpath):
        for key, (row, editor) in self._editors.items():
            stored = self._read(db, xpath, key)
            if row.kind == 'switch':
                editor.setChecked(stored.lower() not in ('false', 'no', 'off', '0'))
            elif row.kind == 'combo':
                editor.setCurrentIndex(max(editor.findText(stored), 0))
            else:
                editor.setText(stored)
        self._updateSolidVariants()

    def _value(self, row, editor):
        """The text to store, or '' when the leaf should be absent."""
        if row.kind == 'switch':
            return '' if editor.isChecked() else 'false'
        if row.kind == 'combo':
            return '' if editor.currentIndex() <= 0 else editor.currentText()
        return ' '.join(editor.text().split())

    def storeLocal(self, db, xpath):
        """Write each shown row; blank / default removes its leaf. Call inside a transaction.
        S3-1 part b: the Material dialog's OK sends these values to
        materials.material.set; the rule both use is the command's (write_extras)."""
        from foamflow.commands.materials.properties import write_extras
        values = []
        for key, (row, editor) in self._editors.items():
            value = self._value(row, editor)
            if key in SOLID_VARIANT_ROWS and not self._solidVariantsOffered():
                value = ''  # FA-A03-4
            values.append((key, row.atMaterial, value))
        write_extras(db, xpath, values)
# R-SOL (one code path, 2026-11-18): the group's store is storeLocal, an old write path: the
# Material dialog's OK sends this group with the whole dialog to 'materials.material.set' (the
# group's write depends on the dialog's specification choices, so it is not sent alone).
ThermoExtrasWidget.store = ThermoExtrasWidget.storeLocal


def _rowInThisCase(row) -> bool:
    """PF-9: a row only the multiphaseEuler module reads needs a region that runs it."""
    from foamflow.commands.materials.properties import EULER_PHASE_ROWS
    from foamflow.coredb.models_db import ModelsDB
    return row.key not in EULER_PHASE_ROWS or (_ff_caseOpen() and ModelsDB.anyEulerEulerRegion())  # no open case: no Euler region


def _ff_caseOpen() -> bool:
    """GW.7 pf: PF-9's _rowInThisCase asked the store with no case open (a widget built on its own) and
    coredb.CoreDB() asserted; with no case there is no region that runs multiphaseEuler."""
    from foamflow.coredb import coredb
    try:
        coredb.CoreDB()
    except AssertionError:
        return False
    return True

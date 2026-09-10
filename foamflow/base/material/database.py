#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path
import re
import yaml

import pandas as pd

from PySide6.QtCore import QCoreApplication

from foamflow_core.simple_db.simple_schema import TextType, FloatType, EnumType, SimpleArray
from foamflow_core.simple_db.simple_schema import validateData

from .material import DensitySpecification, MaterialType, Phase, SpecificHeatSpecification, TransportSpecification


commonSchema = {
    'name': TextType(),
    'aliases': SimpleArray(TextType()),
    'chemicalFormula': TextType(),

    # Constants
    'molecularWeight': FloatType(),
    'tripleTemperature': FloatType(),
    'triplePressure': FloatType(),
    'criticalTemperature': FloatType(),
    'criticalPressure': FloatType(),
    'criticalSpecificVolume': FloatType(),
    'normalBoilingTemperature': FloatType(),
    'acentricFactor': FloatType(),

    'sutherlandTemperature': FloatType(),
    'sutherlandCoefficient': FloatType(),

    'janafOld': {
        'lowTemperature': FloatType(),
        'commonTemperature': FloatType(),
        'highTemperature': FloatType(),
        'lowCoefficients': SimpleArray(FloatType().setDefault(0), 7),
        'highCoefficients': SimpleArray(FloatType().setDefault(0), 7)
    },

    'dipoleMoment': FloatType(),
    'solubilityParameter': FloatType(),

    # Temperature dependents
    # 101325Pa 298.15K
    'phase': EnumType(Phase),

    'saturationPressure': FloatType(),
    'enthalpyOfVaporization': FloatType(),

    'dropletSurfaceTension': FloatType(),
    'absorptionCoefficient': FloatType(),
    'emissivity': FloatType(),
}


liquidSchema = {
    'name': TextType(),
    'density': FloatType(),
    'specificHeat': FloatType(),
    'viscosity': FloatType(),
    'thermalConductivity': FloatType(),
    'standardStateEnthalpy': FloatType(),
    'referenceTemperature': FloatType(),
}


gasSchema = {
    'name': TextType(),
    'density': FloatType(),
    'specificHeat': FloatType(),
    'viscosity': FloatType(),
    'thermalConductivity': FloatType(),
    'standardStateEnthalpy': FloatType(),
    'referenceTemperature': FloatType(),
}


solidSchema = {
    'name': TextType(),
    'density': FloatType(),
    'specificHeat': FloatType(),
    'viscosity': FloatType(),
    'thermalConductivity': FloatType(),
}


def loadDatabase(path):
    with open(path) as file:
        data = yaml.load(file, Loader=yaml.FullLoader)

    for name, values in data.items():
        if re.search(r'\s', name):
            raise ValueError(
                QCoreApplication.translate('MaterialBase', 'Material Name cannot include spaces - {}').format(name))

        validateData(values, commonSchema, name)

        if liquid := values.get('liquid'):
            validateData(liquid, liquidSchema, f'{name}/liquid')

        if gas := values.get('gas'):
            validateData(gas, gasSchema, f'{name}/gas')

        if solid := values.get('solid'):
            validateData(solid, solidSchema, f'{name}/solid')

    return data


def saveDatabase(path, data):
    with open(path, 'w') as file:
        yaml.dump(data, file, indent=4, sort_keys=False)


class Database:
    def __init__(self):
        self._path = None
        self._materials = None
        self._mixture = {
            'CoolPropName': 'Mixture',
            'chemicalFormula': None,
            'phase': None,
            'molecularWeight': None,
            'density': 0,
            'viscosity': 1,
            'thermalConductivity': 0,
            'specificHeat': 0,
            'emissivity': None,
            'absorptionCoefficient': None,
            'sutherlandTemperature': 0,
            'sutherlandCoefficient': 0,
            'criticalTemperature': 298.15,
            'criticalPressure': 101325,
            'criticalSpecificVolume': 1,
            'tripleTemperature': 298.15,
            'triplePressure': 101325,
            'normalBoilingTemperature': 298.15,
            'standardStateEnthalpy': 0,
            'referenceTemperature': 298.15,
            'acentricFactor': 0,
            'saturationPressure': 101325,
            'enthalpyOfVaporization': 0,
            'dropletSurfaceTension': 0.00001,
        }

        self._thermos: list[tuple[str, MaterialType, DensitySpecification, SpecificHeatSpecification, TransportSpecification]] = []

    def setPath(self, path):
        self._path = path

    def getMaterial(self, name):
        return self._materials[name]

    def getMixture(self):
        return self._mixture

    def getMaterials(self):
        return self._materials

    def getRawData(self):
        assert self._path is not None
        return loadDatabase(self._path)

    def getThermos(self):
        return self._thermos

    def load(self, path):
        self._path = path
        self._parse(loadDatabase(self._path))

    def update(self, rawData):
        saveDatabase(self._path, rawData)
        self.load(self._path)

    def validateThermos(
        self,
        materialType: MaterialType,
        phase: Phase,
        density: DensitySpecification,
        specificHeat: SpecificHeatSpecification,
        transport: TransportSpecification,
        thermoType: str = None
    ) -> bool:
        """Is this combination of specifications in the vocabulary of `thermoType`?

        `thermoType` defaults to the pair this gate has always asked about --
        heSolidThermo for a solid, heRhoThermo for everything else.  Passing it
        explicitly is how a caller asks about a DIFFERENT v13 table: a
        combination found in the heRhoThermo vocabulary is evidence about
        heRhoThermo, and about another table only if the two agree (FF-0088).
        """
        if thermoType is None:
            thermoType = 'heSolidThermo' if phase == Phase.SOLID else 'heRhoThermo'

        return (thermoType, materialType, density, specificHeat, transport) in self._thermos

    def getSupportedSpecifications(self, thermoType: str):
        """The density / specific-heat / transport specifications `thermoType`
        admits, as three sets, read off the loaded vocabulary.

        Per-column unions are weaker than whole-row membership, so they are used
        only to NAME which selector is at fault; the caller still has to ask
        `validateThermos` for the verdict.
        """
        rows = [t for t in self._thermos if t[0] == thermoType]

        return {r[2] for r in rows}, {r[3] for r in rows}, {r[4] for r in rows}

    def describeUnsupportedSpecifications(
        self,
        thermoType: str,
        materialType: MaterialType,
        density: DensitySpecification,
        specificHeat: SpecificHeatSpecification,
        transport: TransportSpecification
    ) -> list[str]:
        """Why `thermoType` cannot express this combination -- one sentence per
        reason, empty when it can.

        This is the half a boolean gate cannot give a writer: the caller has to
        REFUSE and say which selection it is refusing, because substituting a
        specification the table does happen to hold would generate a case that
        runs the wrong physics, and nothing downstream can detect that.
        """
        densities, specificHeats, transports = self.getSupportedSpecifications(thermoType)

        if not densities and not specificHeats and not transports:
            return [f"The material table carries no {thermoType} rows at all, so no "
                    f"combination can be checked against it. resources/thermos.csv "
                    f"is out of date with the OpenFOAM version this build targets."]

        def _names(specs):
            return ', '.join(sorted(s.value for s in specs))

        reasons = []
        if density not in densities:
            reasons.append(f"{thermoType} has no entry for the density specification "
                           f"'{density.value}'; it accepts only: {_names(densities)}.")
        if specificHeat not in specificHeats:
            reasons.append(f"{thermoType} has no entry for the specific-heat specification "
                           f"'{specificHeat.value}'; it accepts only: {_names(specificHeats)}.")
        if transport not in transports:
            reasons.append(f"{thermoType} has no entry for the transport specification "
                           f"'{transport.value}'; it accepts only: {_names(transports)}.")

        if reasons:
            return reasons

        if not self.validateThermos(materialType, None, density, specificHeat, transport, thermoType):
            return [f"{thermoType} has no entry combining density '{density.value}', "
                    f"specific heat '{specificHeat.value}' and transport "
                    f"'{transport.value}' for a {materialType.value} material, even "
                    f"though each is used on its own by some other entry."]

        return []

    def loadThermos(self, path: Path):
        # Read CSV without headers
        df = pd.read_csv(path, comment='#', header=None, names=['thermoType', 'mixture', 'equationOfState', 'thermo', 'transport'])

        # CoreDB/AppSettings may initialise the shared material database more
        # than once in one process.  Reloading the same vocabulary must replace
        # it, not append another copy: exhaustive GUI campaigns construct many
        # CoreDB instances and duplicate accumulation otherwise turns the
        # membership check in validateThermos() into an ever-growing scan.
        thermos = []
        for _, row in df.iterrows():
            try:
                mtype = MaterialType(row['mixture'])
                density = DensitySpecification(row['equationOfState'])
                specificHeat = SpecificHeatSpecification(row['thermo'])
                transport = TransportSpecification(row['transport'])

                thermos.append((row['thermoType'], mtype, density, specificHeat, transport))

            except ValueError as e:
                print(f"Warning: Skipping invalid row {row.to_dict()}: {e}")
        self._thermos = thermos

    def _parse(self, rawData):
        materials = {}
        for key, m in rawData.items():
            m.pop('name')
            liquid = m.pop('liquid', None)
            gas = m.pop('gas', None)
            solid = m.pop('solid', None)

            # validateData(m, commonSchema)

            if liquid:
                # validateData(liquid, liquidSchema)
                liquid.update(m)
                liquid['phase'] = 'liquid'
                materials[liquid['name']] = liquid

            if gas:
                # validateData(gas, gasSchema)
                gas.update(m)
                gas['phase'] = 'gas'
                materials[gas['name']] = gas

            if solid:
                # validateData(solid, solidSchema)
                solid.update(m)
                solid['phase'] = 'solid'
                materials[solid['name']] = solid

        self._materials = materials


materialsBase = Database()

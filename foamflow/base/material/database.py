#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path
import re
import yaml

import pandas as pd

from PySide6.QtCore import QCoreApplication

from foamflow_core.simple_db.simple_schema import TextType, FloatType, EnumType, SimpleArray
from foamflow_core.simple_db.simple_schema import validateData

from .material import DensitySpecification, MaterialType, Phase, SpecificHeatSpecification, TransportSpecification, effectiveMixtureModel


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


# FF-0070. `standardStateEnthalpySource` records WHERE a number came from, so
# that a zero which is right (an element in its reference state) and a zero
# nobody filled in stop being the same byte on disk. It is optional: a materials
# file a user wrote before the convention existed must keep loading.
liquidSchema = {
    'name': TextType(),
    'density': FloatType(),
    'specificHeat': FloatType(),
    'viscosity': FloatType(),
    'thermalConductivity': FloatType(),
    'standardStateEnthalpy': FloatType(),
    'standardStateEnthalpySource': TextType().setOptional(),
    'referenceTemperature': FloatType(),
}


gasSchema = {
    'name': TextType(),
    'density': FloatType(),
    'specificHeat': FloatType(),
    'viscosity': FloatType(),
    'thermalConductivity': FloatType(),
    'standardStateEnthalpy': FloatType(),
    'standardStateEnthalpySource': TextType().setOptional(),
    'referenceTemperature': FloatType(),
}


# FF-0070. The enthalpy entry is NEW here, and its absence was not a tidy
# omission: every shipped solid block already carried the key, so the validator
# has never once looked at one of them. A solid's enthalpy is inert downstream
# (the solid branch of the thermophysical writer hard-codes
# sensibleInternalEnergy), but an unvalidated field is how a placeholder
# survives, which is the shape of this whole defect.
solidSchema = {
    'name': TextType(),
    'density': FloatType(),
    'specificHeat': FloatType(),
    'viscosity': FloatType(),
    'thermalConductivity': FloatType(),
    'standardStateEnthalpy': FloatType(),
    'standardStateEnthalpySource': TextType().setOptional(),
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
    # FA-A57-2: dump first, then replace the file atomically; a failed dump
    # or a crash leaves the previous database in place.
    from foamflow.core_utils.atomic_io import atomic_write_text
    atomic_write_text(path, yaml.dump(data, indent=4, sort_keys=False))


# FF-0089. The multicomponent transport-averaging model the writer applies
# when a case does not name one (thermophysical_properties.py:242-246). The
# gate has to use the same default, or it would answer about a model the
# generated case will not carry.
DEFAULT_MIXTURE_MODEL = 'multicomponentMixture'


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

        self._thermos: list[tuple[str, MaterialType, DensitySpecification, SpecificHeatSpecification, TransportSpecification, str]] = []

    def setPath(self, path):
        self._path = path

    def getMaterial(self, name):
        return self._materials[name]

    def getMixture(self):
        return {**self._mixture, **_NO_INVENTED_LIQUID_POINTS}  # DF-10 (GW.6 lane A): see the note at the end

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
        thermoType: str = None,
        mixtureModel: str = None
    ) -> bool:
        """Is this combination of specifications in the vocabulary of `thermoType`?

        `thermoType` defaults to the pair this gate has always asked about --
        heSolidThermo for a solid, heRhoThermo for everything else.  Passing it
        explicitly is how a caller asks about a DIFFERENT v13 table: a
        combination found in the heRhoThermo vocabulary is evidence about
        heRhoThermo, and about another table only if the two agree (FF-0088).

        FF-0089. `mixtureModel` is the multicomponent transport-averaging
        model (thermoType.mixture). It is part of the composed template name,
        and v13 instantiates the two models the schema offers over DIFFERENT
        equations of state -- multicomponentMixture over perfectGas, rhoConst
        and rPolynomial, coefficientWilkeMulticomponentMixture over perfectGas
        ALONE -- so the same three specifications are constructible under one
        and not the other. Before this column existed the vocabulary had no way
        to say which, and admitted every mixture row under both. A caller that
        names no model is asking about the one the writer would default to.
        """
        if thermoType is None:
            thermoType = 'heSolidThermo' if phase == Phase.SOLID else 'heRhoThermo'

        if mixtureModel is None or materialType == MaterialType.MIXTURE:  # W3-P1: EoS-dependent default
            mixtureModel = effectiveMixtureModel(mixtureModel or DEFAULT_MIXTURE_MODEL, density)

        key = (thermoType, materialType, density, specificHeat, transport)
        return any(row[:5] == key and row[5] in ('*', mixtureModel)
                   for row in self._thermos)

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
        transport: TransportSpecification,
        mixtureModel: str = None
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

        if not self.validateThermos(materialType, None, density, specificHeat,
                                    transport, thermoType, mixtureModel):
            return [f"{thermoType} has no entry combining density '{density.value}', "
                    f"specific heat '{specificHeat.value}' and transport "
                    f"'{transport.value}' for a {materialType.value} material, even "
                    f"though each is used on its own by some other entry."]

        return []

    def loadThermos(self, path: Path):
        # Read CSV without headers. FF-0089 added a sixth column, the mixture
        # model; a five-column file predates it, and every row in one applies
        # under any model, which is what `*` means.
        df = pd.read_csv(path, comment='#', header=None,
                         names=['thermoType', 'mixture', 'equationOfState',
                                'thermo', 'transport', 'mixtureModel'])
        if 'mixtureModel' not in df.columns:
            df['mixtureModel'] = '*'
        df['mixtureModel'] = df['mixtureModel'].fillna('*')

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

                thermos.append((row['thermoType'], mtype, density, specificHeat,
                                transport, str(row['mixtureModel']).strip()))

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


# NEW-G3-1 (AB1.C2-FIX round 3 G5, owner 2026-12-07): the classic solids that carry a cited room-temperature
# Young's modulus and Poisson's ratio (materials.yaml aluminum, copper, steel) state them, with the citation, in the
# solid block; any other solid has none (no invented value). Appended so no cited line moves.
solidSchema.update({
    'youngsModulus': FloatType().setOptional(),
    'poissonsRatio': FloatType().setOptional(),
    'youngsModulusSource': TextType().setOptional(),
})


# GW.6 lane A, DF-10 (owner yes 2026-12-07). A new mixture had the triple point and normal boiling point of water
# at 25 C invented for it (298.15 K, 101325 Pa, 298.15 K). v13 has no default for any of them: liquidProperties
# reads Tt, Pt and Tb with dict.lookup (src/thermophysicalModels/thermophysicalProperties/liquidProperties/
# liquidProperties/liquidProperties.C:78-80). They start empty; the liquid writer refuses an empty one where a
# droplet / liquid model reads it (foamflow/openfoam/constant/liquid_properties.py, slgLiquidBlock / genericLiquidDict).
# Applied in getMixture so the cited lines of __init__ keep their place.
_NO_INVENTED_LIQUID_POINTS = {'tripleTemperature': '', 'triplePressure': '', 'normalBoilingTemperature': ''}

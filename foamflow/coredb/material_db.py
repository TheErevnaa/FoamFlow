#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import QCoreApplication, QObject

from foamflow.base.material.material import NON_NEWTONIAN_VISCOSITY_SPECIFICATIONS
from foamflow.coredb.general_db import GeneralDB
import foamflow.coredb.libdb as xml
from foamflow.base.material.material import Phase, MaterialType, SpecificHeatSpecification, DensitySpecification, TransportSpecification
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from .configurations import ConfigurationException
from .material_schema import MaterialSchema
from .turbulence_model_db import TurbulenceModelsDB, TurbulenceModel

MATERIAL_XPATH = '/materials/material'

class IMaterialObserver(QObject):
    def materialRemoving(self, db, mid: str):
        pass
    #
    # def mixtureAdded(self, db, mid: str, species, primary):
    #     pass
    #
    # def mixtureRemoving(self, db, mid: str):
    #     pass

    def specieAdded(self, db, mid: str, mixtureID):
        pass

    def specieRemoving(self, db, mid: str, primarySpecie: str):
        pass

    def _removeSpecieInComposition(self, primarySpecie, specieElement):
        mixture = specieElement.getparent()
        mixture.remove(specieElement)

        allZero = True
        for specie in xml.getElements(mixture, 'specie'):
            allZero = allZero and (float(xml.getText(specie, 'value')) == 0)

        if allZero:
            element = xml.getElement(mixture, f'specie[mid="{primarySpecie}"]')
            xml.setText(element, 'value', '1')


def _rootElement():
    return coredb.CoreDB().getElement(MaterialDB.MATERIALS_XPATH)


def _newID(db):
    return db.availableID(MATERIAL_XPATH, 'mid')


def _newName(db, name):
    return db.toUniqueText(MATERIAL_XPATH, 'name', name)


class MaterialDB(object):
    MATERIALS_XPATH = 'materials'

    _observers = []

    @classmethod
    def registerObserver(cls, observer):
        cls._observers.append(observer)

    @classmethod
    def getXPath(cls, mid: str) -> str:
        return f'{MATERIAL_XPATH}[@mid="{mid}"]'

    @classmethod
    def getXPathByName(cls, name: str) -> str:
        return f'{MATERIAL_XPATH}[name="{name}"]'

    @classmethod
    def getName(cls, mid: str):
        return coredb.CoreDB().getValue(cls.getXPath(mid) + '/name')

    @staticmethod
    def deriveOpenfoamName(name: str) -> str:
        """Derive a valid OpenFOAM phase/field token from a display name."""
        return name.replace(' ', '').replace('-', '_')

    @classmethod
    def getOpenfoamName(cls, mid: str) -> str:
        """Explicit OpenFOAM phase/field identity for a material.

        Returns the user-set ``<material>/openfoamName`` override when present,
        otherwise the token derived from the material display name. This is the
        single source of truth for phase-qualified field names (alpha.<p>, U.<p>,
        …) and the phaseProperties ``phases`` list across every multiphase solver.
        """
        db = coredb.CoreDB()
        xpath = cls.getXPath(mid) + '/openfoamName'
        if db.exists(xpath):
            override = db.getValue(xpath)
            if override and override.strip():
                return override.strip()
        return cls.deriveOpenfoamName(cls.getName(mid))

    @classmethod
    def getPhase(cls, mid: str) -> Phase:
        return Phase(coredb.CoreDB().getValue(cls.getXPath(mid) + '/phase'))

    @classmethod
    def getType(cls, mid: str):
        return MaterialType(coredb.CoreDB().getValue(cls.getXPath(mid) + '/type'))

    @classmethod
    def getChemicalFormula(cls, mid: str):
        return str(coredb.CoreDB().getValue(cls.getXPath(mid) + '/chemicalFormula'))

    @classmethod
    def dbTextToPhase(cls, DBText) -> Phase:
        if DBText == 'gas':
            return Phase.GAS
        elif DBText == 'liquid':
            return Phase.LIQUID
        elif DBText == 'solid':
            return Phase.SOLID

    @classmethod
    def getPhaseText(cls, phase) -> str:
        return {
            Phase.GAS:      QCoreApplication.translate('MaterialDB', 'Gas'),
            Phase.LIQUID:   QCoreApplication.translate('MaterialDB', 'Liquid'),
            Phase.SOLID:    QCoreApplication.translate('MaterialDB', 'Solid')
        }.get(phase)

    @classmethod
    def densitySpecToText(cls, spec) -> str:
        texts = {
            DensitySpecification.CONSTANT:                   QCoreApplication.translate('MaterialDB', 'Constant'),
            DensitySpecification.PERFECT_GAS:                QCoreApplication.translate('MaterialDB', 'Perfect Gas'),
            DensitySpecification.POLYNOMIAL:                 QCoreApplication.translate('MaterialDB', 'Polynomial'),
            DensitySpecification.R_POLYNOMIAL:               QCoreApplication.translate('MaterialDB', 'rPolynomial'),
            DensitySpecification.INCOMPRESSIBLE_PERFECT_GAS: QCoreApplication.translate('MaterialDB',
                                                                                        'Incompressible-perfect-gas'),
            DensitySpecification.REAL_GAS_PENG_ROBINSON:     QCoreApplication.translate('MaterialDB',
                                                                                        'Real-gas-peng-robinson'),
            DensitySpecification.BOUSSINESQ:                 QCoreApplication.translate('MaterialDB', 'Boussinesq'),
            DensitySpecification.PERFECT_FLUID:              QCoreApplication.translate('MaterialDB', 'Perfect Fluid'),
            DensitySpecification.TABLE:                      QCoreApplication.translate('MaterialDB', 'Table'),
        }

        if spec in texts:
            return texts[spec]
        else:
            return 'Unknown Spec.'

    @classmethod
    def specificHeatSpecToText(cls, spec) -> str:
        texts = {
            SpecificHeatSpecification.CONSTANT:   QCoreApplication.translate('MaterialDB', 'Constant'),
            SpecificHeatSpecification.POLYNOMIAL: QCoreApplication.translate('MaterialDB', 'Polynomial'),
            SpecificHeatSpecification.JANAF:      QCoreApplication.translate('MaterialDB', 'JANAF'),
            SpecificHeatSpecification.TABLE:      QCoreApplication.translate('MaterialDB', 'Table'),
        }

        if spec in texts:
            return texts[spec]
        else:
            return 'Unknown Spec.'

    @classmethod
    def transportSpecToText(cls, spec) -> str:
        texts = {
            TransportSpecification.CONSTANT:         QCoreApplication.translate('MaterialDB', 'Constant'),
            TransportSpecification.SUTHERLAND:       QCoreApplication.translate('MaterialDB', 'Sutherland'),
            TransportSpecification.POLYNOMIAL:       QCoreApplication.translate('MaterialDB', 'Polynomial'),
            TransportSpecification.CROSS_POWER_LAW:  QCoreApplication.translate('MaterialDB', 'Cross'),
            TransportSpecification.HERSCHEL_BULKLEY: QCoreApplication.translate('MaterialDB', 'Herschel-bulkley'),
            TransportSpecification.BIRD_CARREAU:     QCoreApplication.translate('MaterialDB', 'Bird-Carreau'),
            TransportSpecification.POWER_LAW:        QCoreApplication.translate('MaterialDB', 'Non-newtonian-power-law'),
            TransportSpecification.CASSON:           QCoreApplication.translate('MaterialDB', 'Casson'),
            TransportSpecification.STRAIN_RATE_FUNCTION:
                QCoreApplication.translate('MaterialDB', 'Strain-rate function'),
            TransportSpecification.TABLE:            QCoreApplication.translate('MaterialDB', 'Table'),
        }

        if spec in texts:
            return texts[spec]
        else:
            return 'Unknown Spec.'

    @classmethod
    def isMaterialExists(cls, name) -> bool:
        return coredb.CoreDB().exists(f'{cls.MATERIALS_XPATH}/material[name="{name}"]')

    @classmethod
    def isFluid(cls, mid):
        return cls.getPhase(mid) != Phase.SOLID

    @classmethod
    def isNonNewtonianSpecification(cls, specification):
        return specification in NON_NEWTONIAN_VISCOSITY_SPECIFICATIONS

    @classmethod
    def getMaterialComposition(cls, xpath, mid: str):
        if MaterialDB.getType(mid) == MaterialType.MIXTURE:
            return [(xml.getText(e, 'mid'), float(xml.getText(e, 'value')))
                    for e in coredb.CoreDB().getElements(f'{xpath}/mixture[mid="{mid}"]/specie')]

        return [(mid, 1)]

    @classmethod
    def getPrimarySpecie(cls, mid: str) -> str:
        return xml.getText(_rootElement(), f'material[@mid="{mid}"]/mixture/primarySpecie')

    @classmethod
    def getSpecies(cls, mid: str):
        return {xml.getAttribute(e.getparent(), 'mid'): xml.getText(e.getparent(), 'name')
                for e in xml.getElements(_rootElement(), f'material/specie[mixture="{mid}"]')}

    @classmethod
    def getMixture(cls, mid: str):
        return xml.getText(coredb.CoreDB().getElement(MaterialDB.getXPath(mid) + '/specie'), 'mixture')

    @classmethod
    def getMaterials(cls, type_=None) -> list[(str, str, str, str)]:
        """Returns configured materials

        Returns configured materials with name, chemicalFormula and phase

        Args:
            type_: Material type (nonmixture, mixture, specie, or None)

        Returns:
            List of materials in tuple, '(id, name, chemicalFormula, phase)'
        """
        elements = coredb.CoreDB().getElements('/materials/material')

        if type_ is None:
            return [(xml.getAttribute(e, 'mid'),
                     xml.getText(e, 'name'),
                     xml.getText(e, 'type'),
                     xml.getText(e, 'phase'))
                    for e in elements if xml.getText(e, 'type') != 'specie']
        else:
            return [(xml.getAttribute(e, 'mid'),
                     xml.getText(e, 'name'),
                     xml.getText(e, 'type'),
                     xml.getText(e, 'phase'))
                    for e in elements if xml.getText(e, 'type') == type_]

    @classmethod
    def addNonMixture(cls, db, base: str) -> str:
        mid = _newID(db)
        name = _newName(db, base)
        _rootElement().append(MaterialSchema.newNonMixture(mid, name, base))
        db.setValue(MaterialDB.getXPath(mid) + '/name', name)   # For increase configuCount of CoreDB

        return mid

    @classmethod
    def addMixture(cls, db, name: str, specieBases: list) -> str:
        materials = _rootElement()

        mid = _newID(db)
        mixture = MaterialSchema.newMixture(mid,_newName(db, name), specieBases[0])
        materials.append(mixture)

        primary = None
        for base in specieBases:
            sid = _newID(db)
            materials.append(
                MaterialSchema.newSpecie(sid, _newName(db, base), base, MaterialSchema.defaultsToInherit(mixture), mid))
            if primary is None:
                primary = sid

        db.setValue(MaterialDB.getXPath(mid) + '/mixture/primarySpecie', primary)
        db.increaseConfigCount()

        return mid

    @classmethod
    def addSpecie(cls, db, base: str, mixtureID: str):
        mid = _newID(db)
        name = _newName(db, base)

        _rootElement().append(
            MaterialSchema.newSpecie(mid, name, base,
                                     MaterialSchema.defaultsToInherit(db.getElement(MaterialDB.getXPath(mixtureID))),
                                     mixtureID))

        for observer in cls._observers:
            observer.specieAdded(db, mid, mixtureID)

        db.increaseConfigCount()

        return mid

    @classmethod
    def removeMaterial(cls, db, mid: str):
        materials = _rootElement()

        material = xml.getElement(materials, f'material[@mid="{mid}"]')
        materialType = MaterialType(xml.getText(material, 'type'))
        if material is None or materialType == MaterialType.SPECIE:
            raise LookupError

        if len(xml.getElements(materials, 'material')) == 1:  # this is the last material in the list
            raise ConfigurationException(
                QCoreApplication.translate('MaterialDB',
                                           "Material cannot be removed. At least one material is required."))

        for observer in cls._observers:
            observer.materialRemoving(db, mid)

        if materialType == MaterialType.MIXTURE:
            for sid in MaterialDB.getSpecies(mid):
                xml.removeElement(materials, f'material[@mid="{sid}"]')

        materials.remove(material)

    @classmethod
    def removeSpecie(cls, db, mid: str):
        materials = _rootElement()

        specie = xml.getElement(materials, f'material[@mid="{mid}"]')
        if specie is None or xml.getText(specie, 'type') != 'specie':
            raise LookupError

        primarySpecie = None
        mixtureMid = xml.getText(specie, 'specie/mixture')
        mixture = xml.getElement(materials, f'material[@mid="{mixtureMid}"]')
        if xml.getText(mixture, 'mixture/primarySpecie') == mid:
            species = xml.getElements(materials, f'material/specie[mixture="{mixtureMid}"]')
            mid1 = xml.getAttribute(species[0].getparent(), 'mid')
            mid2 = xml.getAttribute(species[1].getparent(), 'mid')
            primarySpecie = mid2 if mid1 == mid else mid1

        for observer in cls._observers:
            observer.specieRemoving(db, mid, primarySpecie)

        if primarySpecie is not None:
            db.setValue(MaterialDB.getXPath(mixtureMid) + '/mixture/primarySpecie', primarySpecie)

        materials.remove(specie)

    @classmethod
    def availableDensitySpec(cls, mtype: MaterialType, phase: Phase) -> list[DensitySpecification]:
        densitySpecs = [
            DensitySpecification.CONSTANT,
        ]

        # Compressible flow forces the energy equation on; offer the
        # temperature/pressure-dependent density laws as soon as the flow type
        # is compressible so the material dialog is not order-dependent on the
        # energy toggle (obliqueShock: material step precedes the models step).
        from foamflow.coredb.general_db import GeneralDB
        if ModelsDB.isEnergyModelOn() or GeneralDB.isCompressible():
            if phase == Phase.GAS:
                densitySpecs.extend([
                    DensitySpecification.PERFECT_GAS,
                    DensitySpecification.POLYNOMIAL,
                    DensitySpecification.R_POLYNOMIAL,
                    DensitySpecification.INCOMPRESSIBLE_PERFECT_GAS,
                ])

                if GeneralDB.isPressureBased() \
                    and not ModelsDB.anyMultiphaseRegion() \
                    and mtype == MaterialType.NONMIXTURE:
                    # FA-A45-4: thermos.csv has PengRobinsonGas only in heheuPsiThermo mixture rows,
                    # so no non-mixture combination is admitted: not offered
                    densitySpecs.extend([
                        DensitySpecification.BOUSSINESQ,
                    ])

            elif phase == Phase.LIQUID:
                # Compressible-liquid density laws are valid for multiphase
                # phases too — each VoF phase carries its own
                # physicalProperties.<phase> (compressibleVoF depthCharge3D
                # water is rPolynomial). Previously hidden when a multiphase
                # model was on.
                densitySpecs.extend([
                    DensitySpecification.POLYNOMIAL,
                    DensitySpecification.R_POLYNOMIAL,
                ])

                if GeneralDB.isPressureBased() \
                    and not ModelsDB.anyMultiphaseRegion() \
                    and mtype == MaterialType.NONMIXTURE:
                    densitySpecs.append(DensitySpecification.PERFECT_FLUID)

            else:  #phase == Phase.SOLID
                densitySpecs.extend([
                    # v13 heSolidThermo is rhoConst only: no polynomial density (ml-addcase)
                ])

        if _offersTable(mtype, phase):  # v70: Table, the whole forTabulated set (_offersTable)
            densitySpecs.append(DensitySpecification.TABLE)
        return densitySpecs


    @classmethod
    def availableSpecificHeatSpecs(cls, mtype: MaterialType, phase: Phase) -> list[SpecificHeatSpecification]:
        specificHeatSpecs = [
                SpecificHeatSpecification.CONSTANT,
        ]

        if ModelsDB.isEnergyModelOn():
            specificHeatSpecs.extend([
                    SpecificHeatSpecification.POLYNOMIAL,
            ])
            if phase == Phase.GAS:  # v13 has no solid janaf (forSolids.H, solidThermo template)
                specificHeatSpecs.append(SpecificHeatSpecification.JANAF)
            elif phase == Phase.SOLID:  # ml-wsolid 6.4: Cv(T) table -> eIcoTabulated
                specificHeatSpecs.append(SpecificHeatSpecification.TABLE)

        if _offersTable(mtype, phase):  # v70: Table, the whole forTabulated set (_offersTable)
            specificHeatSpecs.append(SpecificHeatSpecification.TABLE)
        return specificHeatSpecs


    @classmethod
    def availableTransportSpecs(cls, mtype: MaterialType, phase: Phase) -> list[TransportSpecification]:
        transportSpecs = [
            TransportSpecification.CONSTANT,
        ]

        if phase == Phase.GAS:
            if ModelsDB.isEnergyModelOn():
                transportSpecs.extend([
                    TransportSpecification.SUTHERLAND,
                    TransportSpecification.POLYNOMIAL,
                ])

        elif phase == Phase.LIQUID:
            if ModelsDB.isEnergyModelOn():
                transportSpecs.extend([
                    TransportSpecification.POLYNOMIAL,
                ])

            if TurbulenceModelsDB.getModel() != TurbulenceModel.INVISCID:
                transportSpecs.extend([
                    TransportSpecification.CROSS_POWER_LAW,
                    TransportSpecification.HERSCHEL_BULKLEY,
                    TransportSpecification.BIRD_CARREAU,
                    TransportSpecification.POWER_LAW,
                    # The last two entries of v13's generalisedNewtonianViscosityModel
                    # table. FF-0834: laminar writes them as laminar generalisedNewtonian;
                    # under RAS / LES v13 reads them from the model's coeffDict
                    # viscosityModel (RASModel.C:58-75, LESModel.C:58-75), written by
                    # MomentumTransport._constructTurbulentViscosity.
                    TransportSpecification.CASSON,
                    TransportSpecification.STRAIN_RATE_FUNCTION,
                ])

        else:  #phase == Phase.SOLID
            if ModelsDB.isEnergyModelOn():
                transportSpecs.extend([
                    TransportSpecification.POLYNOMIAL, TransportSpecification.TABLE,  # ml-wsolid 6.3: tabulatedSolid
                ])


        if _offersTable(mtype, phase):  # v70: Table, the whole forTabulated set (_offersTable)
            transportSpecs.append(TransportSpecification.TABLE)
        return transportSpecs


# --------------------------------------------------------------------------- #
# v70 (material library integration, 06_INTEGRATION_PLAN.md section 6 item 7).
# The `table` specification -- rhoTabulated / hTabulated / tabulated transport,
# one set (forTabulated.H:47-65) -- is offered (MaterialDB.available*) for a
# fluid NON-mixture with energy on: the tables are entered in the Material
# dialog's Tabulated Properties group, which exists for exactly those
# materials. A mixture's species have no table editor, so a mixture is not
# offered it (the writer still writes one whose species hold tables, e.g. from
# the material library).
# --------------------------------------------------------------------------- #
def _offersTable(mtype: MaterialType, phase: Phase) -> bool:
    return (mtype == MaterialType.NONMIXTURE and phase in (Phase.GAS, Phase.LIQUID)
            and ModelsDB.isEnergyModelOn())


# FA-RG5-2: a VoF or drift-flux phase's viscosity is a physicalProperties
# viscosityModel, whose OpenFOAM 13 table holds only `constant`
# (viscosityModelNew.C:52-61, constantViscosityModel.C:37); the
# generalised-Newtonian laws live in the laminar momentumTransport table that
# these modules apply to the whole mixture. They are not offered there.
_availableTransportSpecs_before_phase_viscosity = MaterialDB.availableTransportSpecs.__func__
_CONSTANT_VISCOSITY_MULTIPHASE = ('volumeOfFluid', 'compressibleVoF', 'driftFlux')


def _availableTransportSpecs_phase_viscosity(cls, mtype, phase):
    specs = _availableTransportSpecs_before_phase_viscosity(cls, mtype, phase)
    try: from foamflow.coredb.region_db import RegionDB; _r = (RegionDB.multiphaseRegions() or [''])[0]
    except Exception: _r = ''  # MRMP lane Z: no store open: the region-level read below still answers
    try: model = RegionDB.getMultiphaseModel(_r).value
    except Exception: model = None
    if model in _CONSTANT_VISCOSITY_MULTIPHASE and not _twoPhaseTransportModule():
        specs = [s for s in specs if s not in NON_NEWTONIAN_VISCOSITY_SPECIFICATIONS]
    return specs


def _twoPhaseTransportModule() -> bool:
    # RV-MAT-6: incompressibleVoF and compressibleVoF take the law per phase as
    # momentumTransport.<phase> laminar generalisedNewtonian under twoPhaseTransport
    # (incompressibleInterPhaseTransportModel.C:61-97); drift flux and multiphase VoF do not.
    from foamflow.coredb.stress_model_db import StressModelDB
    return StressModelDB.twoPhaseTransportModule()


MaterialDB.availableTransportSpecs = classmethod(_availableTransportSpecs_phase_viscosity)


# FF-0792 (appended so no cited line moves, FF-H712): in a premixed (XiFluid) case every fluid
# material is written under heheuPsiThermo (thermophysical_properties.premixedSelectorThermoType),
# whose v13 template (etc/codeTemplates/dynamicCode/psiuMulticomponentThermo) builds the equations
# of state PengRobinsonGas / perfectGas and the transports const / polynomial / sutherland only
# (resources/thermos.csv mirrors it). The offer lists hold only the leaves that occur in some row
# of that table after the writer's coercions (premixedEmittedSpecifications): a constant gas
# density stays, because it is written as perfectGas. Outside a premixed case nothing changes; a
# phase the table holds no row for (a liquid) keeps its list, and the OK refusal says why.
def _premixedColumns(mtype, phase):
    """(thermoType, densities, specific heats, transports) of the premixed table, or None."""
    from foamflow.base.material.database import materialsBase
    from foamflow.openfoam.constant.thermophysical_properties import premixedSelectorThermoType
    try:
        thermoType = premixedSelectorThermoType(phase)
    except Exception:  # noqa: BLE001 - no case: the default table
        return None
    if thermoType is None:
        return None
    rows = [r for r in materialsBase.getThermos() if r[0] == thermoType and r[1] == mtype]
    return thermoType, {r[2] for r in rows}, {r[3] for r in rows}, {r[4] for r in rows}


def _premixedEmitted(phase, density=None, transport=None):
    from foamflow.openfoam.constant.thermophysical_properties import premixedEmittedSpecifications
    return premixedEmittedSpecifications(
        phase, density if density is not None else DensitySpecification.CONSTANT,
        transport if transport is not None else TransportSpecification.CONSTANT)


_availableDensitySpec_before_ff0792 = MaterialDB.availableDensitySpec.__func__
_availableSpecificHeatSpecs_before_ff0792 = MaterialDB.availableSpecificHeatSpecs.__func__
_availableTransportSpecs_before_ff0792 = MaterialDB.availableTransportSpecs.__func__


def _availableDensitySpec_premixed(cls, mtype, phase):
    specs = _availableDensitySpec_before_ff0792(cls, mtype, phase)
    columns = _premixedColumns(mtype, phase)
    if columns is None:
        return specs
    return [s for s in specs if _premixedEmitted(phase, density=s)[0] in columns[1]] or specs


def _availableSpecificHeatSpecs_premixed(cls, mtype, phase):
    specs = _availableSpecificHeatSpecs_before_ff0792(cls, mtype, phase)
    columns = _premixedColumns(mtype, phase)
    if columns is None:
        return specs
    return [s for s in specs if s in columns[2]] or specs


def _availableTransportSpecs_premixed(cls, mtype, phase):
    specs = _availableTransportSpecs_before_ff0792(cls, mtype, phase)
    columns = _premixedColumns(mtype, phase)
    if columns is None:
        return specs
    return [s for s in specs if _premixedEmitted(phase, transport=s)[1] in columns[3]] or specs


MaterialDB.availableDensitySpec = classmethod(_availableDensitySpec_premixed)
MaterialDB.availableSpecificHeatSpecs = classmethod(_availableSpecificHeatSpecs_premixed)
MaterialDB.availableTransportSpecs = classmethod(_availableTransportSpecs_premixed)

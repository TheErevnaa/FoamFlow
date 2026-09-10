#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from PySide6.QtCore import QObject

import foamflow.coredb.libdb as xml
from foamflow.base.material.material import MaterialType
from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.material_db import MaterialDB, IMaterialObserver
from foamflow.coredb.specie_model_db import ISpecieModelObserver

REGION_XPATH = '/regions/region'
DEFAULT_REGION_NAME = 'region0'
CELL_ZONE_NAME_FOR_REGION = 'All'


class CavitationModel(Enum):
    # OpenFOAM Foundation v13's cavitationModel table is
    # (Kunz Merkle Saito SchnerrSauer). Zwart-Gerber-Belamri does not exist in
    # v13 in any form -- there is no source file, no TypeName and no table
    # entry -- so a case built with it aborted at model construction.
    NONE= 'none'
    SCHNERR_SAUER = 'schnerrSauer'
    KUNZ = 'kunz'
    MERKLE = 'merkle'
    # Saito is the odd one out: the three above are registered by
    # libincompressibleCavitationModels.so, Saito by
    # libcompressibleCavitationModels.so, so it is only constructible under a
    # COMPRESSIBLE VoF solver. Offering it elsewhere is "Unknown cavitationModel
    # type Saito" at construction, so the dialog gates it -- see
    # SAITO_REQUIRES_COMPRESSIBLE.
    # lowerCamel GUI key like its siblings; the emitted TypeName is 'Saito'.
    SAITO = 'saito'


# Cavitation models that only exist in the compressible library. Kept beside the
# enum so the dialog, the writer and the conformance gate agree on one list.
SAITO_REQUIRES_COMPRESSIBLE = (CavitationModel.SAITO,)


class IRegionMaterialObserver(QObject):
    def materialsUpdating(self, db, rname, primary, secondaries, species):
        pass

    def _specieRatiosXML(self, species):
        text = ''
        for mid, isPrimary in species.items():
            text += f'<specie><mid>{mid}</mid><value>{1 if isPrimary else 0}</value></specie>'

        return text


class RegionDB:
    _materialObservers = []

    @classmethod
    def registerMaterialObserver(cls, observer):
        cls._materialObservers.append(observer)

    @classmethod
    def getXPath(cls, rname):
        return f'{REGION_XPATH}[name="{rname}"]'

    @classmethod
    def getPhase(cls, rname):
        return MaterialDB.getPhase(cls.getMaterial(rname))

    @classmethod
    def getMaterial(cls, rname):
        return coredb.CoreDB().getValue(cls.getXPath(rname) + '/material')

    @classmethod
    def getSecondaryMaterials(cls, rname):
        return coredb.CoreDB().getValue(cls.getXPath(rname) + '/secondaryMaterials').split()

    @classmethod
    def getRegionProperties(cls, rname):
        from foamflow.coredb.coredb_reader import CoreDBReader
        return CoreDBReader().getRegionProperties(rname)

    @classmethod
    def isMultiRegion(cls):
        return len(coredb.CoreDB().getRegions()) > 1

    # ---------------------------------------------------- mesh interfaces ---
    @classmethod
    def getBaffleWorkflow(cls, rname):
        """Return the region's createBaffles workflow, or None if unset.

        The element is minOccurs="0", so an older project simply has no
        <baffleWorkflow> node and no createBafflesDict is written.
        """
        from foamflow.base.mesh_interfaces.baffle_interface import BaffleWorkflow
        try:
            e = coredb.CoreDB().getElement(cls.getXPath(rname) + '/baffleWorkflow')
        except LookupError:
            return None
        return BaffleWorkflow.fromElement(e)

    @classmethod
    def setBaffleWorkflow(cls, db, rname, workflow):
        """Replace the region's createBaffles workflow element."""
        region = db.getElement(cls.getXPath(rname))
        existing = region.find('baffleWorkflow', namespaces=xml.nsmap)
        if existing is not None:
            region.remove(existing)
        region.append(workflow.toElement())

    @classmethod
    def getMixturesInRegions(cls):
        mixtures = {mid: name for mid, name, _, _ in MaterialDB.getMaterials('mixture')}
        materialsInRegions = (set(xml.getText(region, 'material')
                                  for region in coredb.CoreDB().getElements(f'{REGION_XPATH}')))

        return [(mid, name) for mid, name in mixtures.items() if mid in materialsInRegions]

    @classmethod
    def updateMaterials(cls, rname, primary: str, secondaries: list[str]):
        # Imported/OpenFOAM-native cases can have a complete thermo package
        # without a FoamFlow material-library id.  A dialog save must preserve
        # that carrier instead of asking MaterialDB for the type of None.
        if not primary:
            return

        def addSurfaceTension(parent, mid1, mid2):
            if xml.getElement(parent, f'surfaceTension[mid="{mid1}"][mid="{mid2}"]') is None:
                parent.append(xml.createElement(f'<surfaceTension xmlns="https://foamflow.org">'
                                                f'  <mid>{mid1}</mid><mid>{mid2}</mid><value>0</value>'
                                                f'  <model>constant</model><liquidPhase>{mid1}</liquidPhase>'
                                                f'  <temperatureDependent><type>constant</type><constant>0</constant><table/></temperatureDependent>'
                                                f'</surfaceTension>'))

        db = coredb.CoreDB()

        currentPrimary = RegionDB.getMaterial(rname)
        currentSecondaries = RegionDB.getSecondaryMaterials(rname)

        if primary == currentPrimary and set(secondaries) == set(currentSecondaries):
            return

        if currentPrimary != primary and MaterialDB.getType(primary) == MaterialType.MIXTURE:
            primarySpecie = MaterialDB.getPrimarySpecie(primary)
            species = {mid: mid == primarySpecie for mid, _ in MaterialDB.getSpecies(primary).items()}
        else:
            species = {}

        for observer in cls._materialObservers:
            observer.materialsUpdating(db, rname, primary, secondaries, species)

        xpath = cls.getXPath(rname)
        db.setValue(xpath + '/material', primary)
        db.setValue(xpath + '/secondaryMaterials', ' '.join(secondaries))

        region = getRegionElement(rname)
        phaseInteractions = cls.ensurePhaseInteractions(region)
        surfaceTensions = xml.getElement(phaseInteractions, 'surfaceTensions')
        surfaceTensions.clear()
        all_mids = [primary] + list(secondaries)
        for i in range(len(all_mids)):
            for j in range(i + 1, len(all_mids)):
                addSurfaceTension(surfaceTensions, all_mids[i], all_mids[j])

        cls.ensurePhaseInteractionModels(db, rname, primary, secondaries)

    @classmethod
    def ensurePhaseInteractions(cls, region):
        phaseInteractions = xml.getElement(region, 'phaseInteractions')
        if phaseInteractions is None:
            region.append(xml.createElement('''
                <phaseInteractions xmlns="https://foamflow.org">
                    <surfaceTensions/>
                    <massTransfers/>
                </phaseInteractions>
            '''))
            phaseInteractions = xml.getElement(region, 'phaseInteractions')
        return phaseInteractions

    @classmethod
    def _ensureCavitationMassTransfer(cls, phaseInteractions, primary, secondaries):
        """Seed a default (inert) liquid->vapour cavitation massTransfer for a
        multiphase region so the Cavitation widget (multiphase dialog / cell-zone
        cavitation form) can author model + vaporizationPressure without a raw
        add_element. It is emitted with model='none', which getCavitationFvModel
        skips, so a seeded-but-unused entry never changes generated output. The
        from/to phases default to the region's primary and first secondary
        material mids (the standard liquid->vapour cavitation pairing)."""
        if not secondaries:
            return
        massTransfers = xml.getElement(phaseInteractions, 'massTransfers')
        if massTransfers is None or xml.getElement(massTransfers, 'massTransfer') is not None:
            return
        liquid = str(primary)
        vapour = str(secondaries[0])
        massTransfers.append(xml.createElement(f'''
            <massTransfer xmlns="https://foamflow.org">
                <from>{liquid}</from>
                <to>{vapour}</to>
                <mechanism>cavitation</mechanism>
                <cavitation>
                    <model>none</model>
                    <vaporizationPressure>2300</vaporizationPressure>
                    <schnerrSauer>
                        <evaporationCoefficient>1</evaporationCoefficient>
                        <condensationCoefficient>1</condensationCoefficient>
                        <bubbleDiameter>2.0e-06</bubbleDiameter>
                        <bubbleNumberDensity>1.6e+13</bubbleNumberDensity>
                    </schnerrSauer>
                    <kunz>
                        <evaporationCoefficient>1000</evaporationCoefficient>
                        <condensationCoefficient>1000</condensationCoefficient>
                        <meanFlowTimeScale>0.005</meanFlowTimeScale>
                        <freeStreamVelocity>20.0</freeStreamVelocity>
                    </kunz>
                    <merkle>
                        <evaporationCoefficient>1e-03</evaporationCoefficient>
                        <condensationCoefficient>80</condensationCoefficient>
                        <meanFlowTimeScale>0.005</meanFlowTimeScale>
                        <freeStreamVelocity>20.0</freeStreamVelocity>
                    </merkle>
                    <saito>
                        <Ca>0.1</Ca>
                        <Cv>1</Cv>
                        <Cc>1</Cc>
                        <alphaNuc>1e-3</alphaNuc>
                    </saito>
                </cavitation>
            </massTransfer>
        '''))

    @classmethod
    def ensurePhaseInteractionModels(cls, db, rname: str, primary: str | None = None,
                                     secondaries: list[str] | None = None):
        primary = primary or cls.getMaterial(rname)
        secondaries = secondaries if secondaries is not None else cls.getSecondaryMaterials(rname)
        region = getRegionElement(rname)
        phaseInteractions = cls.ensurePhaseInteractions(region)
        cls._ensureCavitationMassTransfer(phaseInteractions, primary, secondaries)

        if xml.getElement(phaseInteractions, 'interactionModels') is None:
            phaseInteractions.append(xml.createElement('''
                <interactionModels xmlns="https://foamflow.org">
                    <driftFlux>
                        <relativeVelocityModel>simple</relativeVelocityModel>
                        <V0><x>0</x><y>0</y><z>0</z></V0>
                        <a>0</a>
                        <residualAlpha>1e-6</residualAlpha>
                    </driftFlux>
                    <eulerEuler>
                        <blending>
                            <model>linear</model>
                            <minFullyContinuousAlpha>0.7</minFullyContinuousAlpha>
                            <minPartlyContinuousAlpha>0.3</minPartlyContinuousAlpha>
                        </blending>
                        <pairs/>
                        <rawPhaseProperties></rawPhaseProperties>
                        <rawMomentumTransfer></rawMomentumTransfer>
                        <rawHeatTransfer></rawHeatTransfer>
                        <populationBalance>
                            <name>bubbles</name>
                            <nGroups>5</nGroups>
                            <sizingType>uniform</sizingType>
                            <minDiameter>1e-3</minDiameter>
                            <maxDiameter>12e-3</maxDiameter>
                            <continuousPhase></continuousPhase>
                            <shapeModel>spherical</shapeModel>
                            <coalescenceModel>none</coalescenceModel>
                            <breakupModel>none</breakupModel>
                            <initDefaultPhaseDistribution>0.0</initDefaultPhaseDistribution>
                            <addSizeDistribution>false</addSizeDistribution>
                            <addMoments>false</addMoments>
                        </populationBalance>
                    </eulerEuler>
                </interactionModels>
            '''))

        eulerEuler = xml.getElement(phaseInteractions, 'interactionModels/eulerEuler')
        if eulerEuler is not None:
            # Backfill raw expert-override elements on configs created before
            # they were added to the template above.
            for raw_tag in ('rawPhaseProperties', 'rawMomentumTransfer', 'rawHeatTransfer'):
                if xml.getElement(eulerEuler, raw_tag) is None:
                    eulerEuler.append(xml.createElement(
                        f'<{raw_tag} xmlns="https://foamflow.org"></{raw_tag}>'))
        if eulerEuler is not None and xml.getElement(eulerEuler, 'populationBalance') is None:
            eulerEuler.append(xml.createElement('''
                <populationBalance xmlns="https://foamflow.org">
                    <name>bubbles</name>
                    <nGroups>5</nGroups>
                    <sizingType>uniform</sizingType>
                    <minDiameter>1e-3</minDiameter>
                    <maxDiameter>12e-3</maxDiameter>
                    <continuousPhase></continuousPhase>
                    <shapeModel>spherical</shapeModel>
                    <coalescenceModel>none</coalescenceModel>
                    <breakupModel>none</breakupModel>
                    <initDefaultPhaseDistribution>0.0</initDefaultPhaseDistribution>
                    <addSizeDistribution>false</addSizeDistribution>
                    <addMoments>false</addMoments>
                </populationBalance>
            '''))

        pairs = xml.getElement(phaseInteractions, 'interactionModels/eulerEuler/pairs')
        if pairs is None:
            return

        # Prune pairs that reference materials no longer in the region. Any
        # ordered pair of CURRENT materials is kept: an N-phase all-pairs matrix
        # (mixerVessel2D water/oil, oil/mercury, ...) authors pairs whose
        # continuous phase is not the region primary.
        mids = {str(primary)} | {str(mid) for mid in secondaries}
        for pair in list(xml.getElements(pairs, 'pair')):
            cont = xml.getText(pair, 'continuous')
            disp = xml.getText(pair, 'dispersed')
            if cont not in mids or disp not in mids or cont == disp:
                pair.getparent().remove(pair)

        for dispersed in secondaries:
            xpath = f'pair[continuous="{primary}"][dispersed="{dispersed}"]'
            existing = xml.getElement(pairs, xpath)
            if existing is None:
                pairs.append(xml.createElement(f'''
                    <pair xmlns="https://foamflow.org">
                        <continuous>{primary}</continuous>
                        <dispersed>{dispersed}</dispersed>
                        <diameterModel>constant</diameterModel>
                        <diameter>1e-3</diameter>
                        <residualAlpha>1e-6</residualAlpha>
                        <dragModel>SchillerNaumann</dragModel>
                        <dragResidualRe>1e-3</dragResidualRe>
                        <liftModel>constantCoefficient</liftModel>
                        <liftCoefficient>0.5</liftCoefficient>
                        <virtualMassModel>constantCoefficient</virtualMassModel>
                        <virtualMassCoefficient>0.5</virtualMassCoefficient>
                        <heatTransferModel>RanzMarshall</heatTransferModel>
                        <heatTransferResidualAlpha>1e-4</heatTransferResidualAlpha>
                    </pair>
                '''))

        # A pair authored outside the derived dispersed-in-primary set (N-phase
        # all-pairs matrix) is seeded with only continuous/dispersed. Backfill
        # the structural fields generic readers expect (diameter for
        # phaseProperties/IATE scans, heat for the transfer tab); interfacial
        # model selectors stay owned by the pair dialog.
        structural_defaults = (
            ('diameterModel', 'constant'), ('diameter', '1e-3'),
            ('residualAlpha', '1e-6'),
            ('heatTransferModel', 'RanzMarshall'),
            ('heatTransferResidualAlpha', '1e-4'),
        )
        for pair in xml.getElements(pairs, 'pair'):
            for tag, default in structural_defaults:
                if xml.getElement(pair, tag) is None:
                    pair.append(xml.createElement(
                        f'<{tag} xmlns="https://foamflow.org">{default}</{tag}>'))

    @classmethod
    def eulerIATEPhases(cls, rname, db=None) -> list:
        """OpenFOAM names of dispersed phases whose Euler pair uses the IATE
        diameter model (drives kappai.<phase> fields and IATECoeffs)."""
        if db is None:
            db = coredb.CoreDB()
        base = cls.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        names = []
        try:
            if not db.exists(base):
                return names
            for pair in db.getElements(base + '/pair'):
                if (xml.getText(pair, 'diameterModel') or '').strip() == 'IATE':
                    names.append(MaterialDB.getOpenfoamName(xml.getText(pair, 'dispersed')))
        except (LookupError, ValueError, TypeError):
            return names
        return names

    @classmethod
    def getCavitationFvModel(cls, rname, db=None):
        if db is None:
            db = coredb.CoreDB()
        base = cls.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]'
        try:
            transfers = db.getElements(base)
        except (LookupError, ValueError, TypeError):
            return None

        def child_text(parent, xpath, default=''):
            element = xml.getElement(parent, xpath)
            return element.text if element is not None and element.text else default

        for transfer in transfers:
            cav = xml.getElement(transfer, 'cavitation')
            if cav is None:
                continue
            model = child_text(cav, 'model', 'none')
            if model == 'none':
                continue
            # mid '0' is the schema's "no material selected" default — treat it
            # as unset, falling back to the region's primary material (the VoF
            # liquid). Passing '0' through emits `liquid 0;` in fvModels and
            # the solver aborts reading a word (throttle/ballValve cavitation).
            liquid_mid = child_text(transfer, 'from')
            if liquid_mid in ('', '0'):
                liquid_mid = cls.getMaterial(rname)
            vapour_mid = child_text(transfer, 'to')
            if vapour_mid == '0':
                vapour_mid = ''
            try:
                liquid = MaterialDB.getOpenfoamName(liquid_mid)
            except Exception:
                liquid = liquid_mid
            try:
                vapour = MaterialDB.getOpenfoamName(vapour_mid) if vapour_mid else ''
            except Exception:
                vapour = vapour_mid
            return {
                'model': {
                    'schnerrSauer': 'SchnerrSauer',
                    'kunz': 'Kunz',
                    'merkle': 'Merkle',
                    'saito': 'Saito',
                }.get(model, model),
                'liquid': liquid,
                'vapour': vapour,
                'phases': f'({liquid} {vapour})' if vapour else f'({liquid})',
                'pSat': child_text(cav, 'vaporizationPressure', '2300'),
                'schnerrSauer': {
                    'evaporationCoefficient': child_text(cav, 'schnerrSauer/evaporationCoefficient', '1'),
                    'condensationCoefficient': child_text(cav, 'schnerrSauer/condensationCoefficient', '1'),
                    'bubbleDiameter': child_text(cav, 'schnerrSauer/bubbleDiameter', '2.0e-06'),
                    'bubbleNumberDensity': child_text(cav, 'schnerrSauer/bubbleNumberDensity', '1.6e+13'),
                },
                'kunz': {
                    'evaporationCoefficient': child_text(cav, 'kunz/evaporationCoefficient', '1000'),
                    'condensationCoefficient': child_text(cav, 'kunz/condensationCoefficient', '1000'),
                    'meanFlowTimeScale': child_text(cav, 'kunz/meanFlowTimeScale', '0.005'),
                    'freeStreamVelocity': child_text(cav, 'kunz/freeStreamVelocity', '20.0'),
                },
                'merkle': {
                    'evaporationCoefficient': child_text(cav, 'merkle/evaporationCoefficient', '1e-03'),
                    'condensationCoefficient': child_text(cav, 'merkle/condensationCoefficient', '80'),
                    'meanFlowTimeScale': child_text(cav, 'merkle/meanFlowTimeScale', '0.005'),
                    'freeStreamVelocity': child_text(cav, 'merkle/freeStreamVelocity', '20.0'),
                },
                # Saito.C:44-47 reads all four unconditionally. Ca carries
                # dimensions 1/length (an interfacial area density coefficient);
                # Cv/Cc/alphaNuc are dimensionless.
                'saito': {
                    'Ca': child_text(cav, 'saito/Ca', '0.1'),
                    'Cv': child_text(cav, 'saito/Cv', '1'),
                    'Cc': child_text(cav, 'saito/Cc', '1'),
                    'alphaNuc': child_text(cav, 'saito/alphaNuc', '1e-3'),
                },
            }
        return None


def getRegionElement(rname):
    return coredb.CoreDB().getElement(RegionDB.getXPath(rname))


class MaterialObserver(IMaterialObserver):
    def materialRemoving(self, db, mid: str):
        for region in db.getElements(REGION_XPATH):
            if xml.getText(region, 'material') == mid or f' {mid} ' in f" {xml.getText(region, 'secondaryMaterials')} ":
                raise ConfigurationException(self.tr('{} is set as material of region {}').format(
                    MaterialDB.getName(mid), xml.getText(region, 'name')))
        #
        # surfaceTensions = db.getElement(f'{REGION_XPATH}/phaseInteractions/surfaceTensions')
        # for element in xml.getElement(surfaceTensions, f'surfaceTension[mid="{mid}"]'):
        #     surfaceTensions.remove(element)


class SpecieModelObserver(ISpecieModelObserver):
    def turningOff(self, db, mixtures):
        for region in db.getElements(REGION_XPATH):
            if (mid := xml.getText(region, 'material')) in mixtures:
                raise ConfigurationException(
                    self.tr('Cannot turn off specie model, Mixture {} is material of region {}.').format(
                        MaterialDB.getName(mid), xml.getText(region, 'name')))

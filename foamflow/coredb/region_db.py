#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from lxml import etree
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
        """Replace the region's createBaffles workflow element.

        T3-07. The element goes in at its schema position (before <numerics>
        and <solidTransport>) and the document is validated: an invalid
        workflow raises ValueError and the document is left as it was. A
        region with no element and an untouched (default) workflow gets none,
        and an unchanged workflow is not rewritten, so saving an untouched
        page changes nothing.
        """
        from foamflow.base.mesh_interfaces.baffle_interface import BaffleWorkflow
        xpath = cls.getXPath(rname)
        region = db.getElement(xpath)
        existing = region.find('baffleWorkflow', namespaces=xml.nsmap)
        if existing is None and workflow == BaffleWorkflow():
            return
        if existing is not None and BaffleWorkflow.fromElement(existing) == workflow:
            return
        try:
            if existing is None:
                db.addElement(xpath, workflow.toElement())
            else:
                db.replaceElement(xpath + '/baffleWorkflow', workflow.toElement())
        except etree.DocumentInvalid as ex:
            raise ValueError(f'The baffle workflow of region "{rname}" is not valid: {ex}') from ex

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

        # A phase may appear once: drop repeats (and the primary) from the
        # requested secondaries, keeping the user's order.
        seen = {primary}
        secondaries = [mid for mid in secondaries if not (mid in seen or seen.add(mid))]

        currentPrimary = RegionDB.getMaterial(rname)
        currentSecondaries = RegionDB.getSecondaryMaterials(rname)

        # Compare as lists, not sets: a stored list carrying the same id twice
        # (t185) or in another order compared equal as a set, so re-saving could
        # never repair it (LWB-065).
        if primary == currentPrimary and list(secondaries) == list(currentSecondaries):
            return

        if MaterialDB.getType(primary) == MaterialType.MIXTURE:  # FF-0006: observers keep an unchanged mixture
            primarySpecie = MaterialDB.getPrimarySpecie(primary)
            species = {mid: mid == primarySpecie for mid, _ in MaterialDB.getSpecies(primary).items()}
            if species and not any(species.values()):
                # FA-A40-5: a mixture with no primary specie set (an import)
                # was seeded all zero; mass fractions must sum to 1.
                species[_seedSpecie(primary, species)] = True  # F5610 F6: the inert, not the first (end of module)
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
        # Keep the entered sigma (and model) of every pair that survives the
        # change; clearing them all reset a configured pair to 0 whenever a
        # phase was added or reordered (LWB-097).
        kept = {}
        for element in list(surfaceTensions):
            mids = frozenset(m.text for m in element.findall('mid', namespaces=xml.nsmap))
            kept.setdefault(mids, element)
        surfaceTensions.clear()
        all_mids = [primary] + list(secondaries)
        for i in range(len(all_mids)):
            for j in range(i + 1, len(all_mids)):
                element = kept.get(frozenset((all_mids[i], all_mids[j])))
                if element is not None:
                    surfaceTensions.append(element)
                else:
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
                        <liftModel>none</liftModel>
                        <liftCoefficient>0.5</liftCoefficient>
                        <virtualMassModel>none</virtualMassModel>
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


# FF-0348: the region of a single-region case has an empty name, which the two
# refusals above formatted as "None"; it is named "Default Region", the label
# the pages give it (commands/dynamic_mesh/page_rules.py:57).
def _regionLabel(observer, region) -> str:
    return xml.getText(region, 'name') or observer.tr('Default Region')


def _materialRemoving(self, db, mid: str):
    for region in db.getElements(REGION_XPATH):
        if xml.getText(region, 'material') == mid or f' {mid} ' in f" {xml.getText(region, 'secondaryMaterials')} ":
            raise ConfigurationException(self.tr('{} is set as material of region {}').format(
                MaterialDB.getName(mid), _regionLabel(self, region)))


def _turningOff(self, db, mixtures):
    for region in db.getElements(REGION_XPATH):
        if (mid := xml.getText(region, 'material')) in mixtures:
            raise ConfigurationException(
                self.tr('Cannot turn off specie model, Mixture {} is material of region {}.').format(
                    MaterialDB.getName(mid), _regionLabel(self, region)))


_materialRemoving.__wrapped__ = MaterialObserver.materialRemoving
_turningOff.__wrapped__ = SpecieModelObserver.turningOff
MaterialObserver.materialRemoving = _materialRemoving
SpecieModelObserver.turningOff = _turningOff


# ---- MRMP / FF-0841: the multiphase model is stored per region ---------------------------------------
# foamMultiRun builds every region from the module named for it in regionSolvers and reads that region's
# constant/<region>/phaseProperties and system/<region>/fvSolution (OpenFOAM-13 applications/solvers/
# foamMultiRun/regionSolvers/regionSolvers.C:122-158): nothing ties the modules of two regions together.
# So the model, its solver family, its population-balance switch, the per-phase momentum transport flag,
# the wave conditions and the alpha/MULES numerics live in regions/region/multiphase (one element per
# region, required by the schema). In a single-region case the one region ('') carries the case's model.
# These are the only accessors of the element; ModelsDB.anyMultiphaseRegion and friends answer the
# case-level ("any region") questions from them. Appended so no register-cited line moves.
from foamflow.coredb.models_db import MultiphaseModel  # noqa: E402

MULTIPHASE_REQUESTED_XPATH = '/models/multiphaseRequested'

#: Solver families the multiphase dialog stores whose module is a compressible VoF (a4 of the design).
COMPRESSIBLE_VOF_FAMILIES = ('compressibleVoF', 'compressibleMultiphaseVoF')

# The numerics a new region starts with: the values /numericalConditions/multiphase carried in
# foamflow.cfg.xml before the move (nAlphaSubCycles 1, FF-0103; the spread/sweep counts empty = not
# written).
_DEFAULT_NUMERICS = (('maxIterationsPerTimeStep', '1'), ('numberOfCorrectors', '1'),
                     ('useSemiImplicitMules', 'true'), ('phaseInterfaceCompressionFactor', '1'),
                     ('numberOfMulesIterations', '3'), ('numberOfAlphaSpreadIterations', None),
                     ('numberOfAlphaSweepIterations', None))


def newRegionMultiphaseElement(model: str = 'off', family: str = 'off'):
    """A ``<multiphase>`` element for a new region (model, family, numerics at their defaults)."""
    from foamflow.coredb.libdb import E
    numerics = E('numerics')
    for tag, text in _DEFAULT_NUMERICS:
        numerics.append(E(tag, text) if text is not None else E(tag))
    return E('multiphase', E('model', model), E('solverFamily', family),
             E('populationBalanceEnabled', 'false'), numerics)


def requestedMultiphaseModel(root) -> str:
    """The New Project wizard's recorded choice (``/models/multiphaseRequested``), 'off' when absent.

    ``root`` is the configuration element. A new region is seeded with it (the wizard runs before any
    mesh, so before any region exists)."""
    e = root.find('models/multiphaseRequested', namespaces=xml.nsmap)
    text = (e.text or '').strip() if e is not None else ''
    return text if text in ('off', 'volumeOfFluid') else 'off'


def insertRegionMultiphase(region, model: str = 'off', family: str = 'off'):
    """Put a new ``<multiphase>`` into the region element at its schema place (after phaseInteractions,
    before cellZones), unless the region has one. Returns the region's multiphase element."""
    existing = region.find('multiphase', namespaces=xml.nsmap)
    if existing is not None:
        return existing
    element = newRegionMultiphaseElement(model, family)
    anchor = region.find('cellZones', namespaces=xml.nsmap)
    if anchor is not None:
        anchor.addprevious(element)
    else:
        region.append(element)
    return element


def _mpDB(db):
    return db if db is not None else coredb.CoreDB()


def _multiphaseXPath(rname):
    return RegionDB.getXPath(rname) + '/multiphase'


def _getMultiphaseModel(rname, db=None) -> MultiphaseModel:
    """The region's multiphase model; OFF for a region that does not exist (no region, no multiphase)."""
    db = _mpDB(db)
    xpath = _multiphaseXPath(rname) + '/model'
    if not db.exists(xpath):
        return MultiphaseModel.OFF
    return MultiphaseModel(db.getValue(xpath))


def _getSolverFamily(rname, db=None) -> str:
    db = _mpDB(db)
    xpath = _multiphaseXPath(rname) + '/solverFamily'
    return (db.getValue(xpath) or 'off') if db.exists(xpath) else 'off'


def _isMultiphaseRegion(rname, db=None) -> bool:
    return _getMultiphaseModel(rname, db) != MultiphaseModel.OFF


def _isEulerEulerRegion(rname, db=None) -> bool:
    return _getMultiphaseModel(rname, db) == MultiphaseModel.EULER_EULER


def _isDriftFluxRegion(rname, db=None) -> bool:
    return _getMultiphaseModel(rname, db) == MultiphaseModel.DRIFT_FLUX


def _isCompressibleVoFRegion(rname, db=None) -> bool:
    """The region runs a compressible VoF module (compressibleVoF / compressibleMultiphaseVoF).

    The stored model 'compressibleVoF' always does. The model 'volumeOfFluid' does, in a single-region
    case, when the case flow type is compressible (the rule ModelsDB.isCompressibleVoF had: the dropdown
    stays 'volumeOfFluid' and the general flow type routes the solver, CapabilityRegistry.resolve), and in
    a multi-region case when the region's stored solver family is a compressible VoF one: every
    multi-region case runs with energy on (commands/mesh/window_steps_vf4.py:185-198) and the flow type is
    not a per-region setting."""
    model = _getMultiphaseModel(rname, db)
    if model == MultiphaseModel.COMPRESSIBLE_VOF:
        return True
    if model != MultiphaseModel.VOLUME_OF_FLUID:
        return False
    if len(_mpDB(db).getRegions()) > 1:
        return _getSolverFamily(rname, db) in COMPRESSIBLE_VOF_FAMILIES
    from foamflow.coredb.general_db import GeneralDB
    try:
        return GeneralDB.isCompressible()
    except (LookupError, ValueError, TypeError):
        return False


def _isPopulationBalanceOn(rname, db=None) -> bool:
    db = _mpDB(db)
    xpath = _multiphaseXPath(rname) + '/populationBalanceEnabled'
    return db.exists(xpath) and db.getValue(xpath) == 'true'


def _setMultiphase(db, rname, model, family=None):
    """Write the region's model (and family when given); call inside a CoreDB transaction."""
    value = model.value if isinstance(model, MultiphaseModel) else str(model)
    db.setValue(_multiphaseXPath(rname) + '/model', value)
    if family is not None:
        db.setValue(_multiphaseXPath(rname) + '/solverFamily', str(family))


def _multiphaseRegions(db=None) -> list:
    """The regions whose multiphase model is not off, in region order."""
    db = _mpDB(db)
    return [r for r in db.getRegions() if _isMultiphaseRegion(r, db)]


RegionDB.multiphaseXPath = classmethod(lambda cls, rname: _multiphaseXPath(rname))
RegionDB.multiphaseNumericsXPath = classmethod(lambda cls, rname: _multiphaseXPath(rname) + '/numerics')
RegionDB.waveConditionsXPath = classmethod(lambda cls, rname: _multiphaseXPath(rname) + '/waveConditions')
RegionDB.getMultiphaseModel = classmethod(lambda cls, rname, db=None: _getMultiphaseModel(rname, db))
RegionDB.getSolverFamily = classmethod(lambda cls, rname, db=None: _getSolverFamily(rname, db))
RegionDB.isMultiphaseRegion = classmethod(lambda cls, rname, db=None: _isMultiphaseRegion(rname, db))
RegionDB.isEulerEulerRegion = classmethod(lambda cls, rname, db=None: _isEulerEulerRegion(rname, db))
RegionDB.isDriftFluxRegion = classmethod(lambda cls, rname, db=None: _isDriftFluxRegion(rname, db))
RegionDB.isCompressibleVoFRegion = classmethod(lambda cls, rname, db=None: _isCompressibleVoFRegion(rname, db))
RegionDB.isPopulationBalanceOn = classmethod(lambda cls, rname, db=None: _isPopulationBalanceOn(rname, db))
RegionDB.setMultiphase = classmethod(lambda cls, db, rname, model, family=None:
                                     _setMultiphase(db, rname, model, family))
RegionDB.multiphaseRegions = classmethod(lambda cls, db=None: _multiphaseRegions(db))


class _SolidRegionMultiphaseReset(IRegionMaterialObserver):
    """A region whose material turns solid runs the solid module (region_solver_rule.region_role), which
    has no phases: its multiphase element is reset to off (model and family)."""

    def materialsUpdating(self, db, rname, primary, secondaries, species):
        if not primary or MaterialDB.isFluid(primary):
            return
        xpath = _multiphaseXPath(rname)
        if db.exists(xpath + '/model') and db.getValue(xpath + '/model') != MultiphaseModel.OFF.value:
            db.setValue(xpath + '/model', MultiphaseModel.OFF.value)
            db.setValue(xpath + '/solverFamily', 'off')


RegionDB.registerMaterialObserver(_SolidRegionMultiphaseReset())


# MRMP lane Z: the delegates ModelsDB.getMultiphaseModel / isMultiphaseModelOn / isEulerEulerModel / isDriftFlux /
# isCompressibleVoF / setMultiphaseModel are deleted. The CASE command (solver.findSolver() with no region, the
# case-level CaseSpec fields) still needs one model: this query names it explicitly.
def _caseMultiphaseModel(db=None) -> MultiphaseModel:
    """The multiphase model the case command is resolved with: the sole region's model in a single-region case;
    in a multi-region case (case command foamMultiRun, every region judged by findSolver(rname)) the model of the
    first multiphase region, else off. Off when the store has no region yet."""
    db = _mpDB(db)
    regions = db.getRegions()
    if len(regions) == 1:
        return _getMultiphaseModel(regions[0], db)
    for rname in regions:
        if _isMultiphaseRegion(rname, db):
            return _getMultiphaseModel(rname, db)
    return MultiphaseModel.OFF


RegionDB.caseMultiphaseModel = classmethod(lambda cls, db=None: _caseMultiphaseModel(db))


class _FluidRegionStructuralReset(IRegionMaterialObserver):
    """FF-0769: a region whose material turns fluid cannot run solidDisplacement (it builds a solid thermo,
    solidDisplacement.C:71-75): its structural element is deleted, as the multiphase reset above does for solids."""

    def materialsUpdating(self, db, rname, primary, secondaries, species):
        if not primary or not MaterialDB.isFluid(primary):
            return
        xpath = RegionDB.getXPath(rname) + '/structural'
        if db.exists(xpath):
            db.removeElement(xpath)


RegionDB.registerMaterialObserver(_FluidRegionStructuralReset())


# -- R11.19 r1119-g F6 (F5610), appended so that no cited line moves.
def _seedSpecie(mixture: str, species: dict) -> str:
    """The specie seeded with Y = 1 in a mixture without a primary specie: the inert one the v13 tutorials
    balance with (defaultSpecie N2 / Ar / air), else the first; generation warns when the entered composition
    then sums far from 1 (case_generator.speciesSumWarnings)."""
    from foamflow.coredb.species_thermo_importer import balancingSpecie
    return balancingSpecie(MaterialDB.getSpecies(mixture)) or next(iter(species))

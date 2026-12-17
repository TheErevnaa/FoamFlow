# -*- coding: utf-8 -*-

import copy
from enum import Enum

import foamflow.coredb.libdb as xml
from foamflow.coredb import coredb
from foamflow.coredb.material_db import IMaterialObserver
from foamflow.coredb.region_db import IRegionMaterialObserver, RegionDB, REGION_XPATH, CELL_ZONE_NAME_FOR_REGION
from foamflow.coredb.scalar_model_db import IUserDefinedScalarObserver
from foamflow.base.selector_item import SelectorItem


CELL_ZONE_CONDITION_XPATH = REGION_XPATH + '/cellZones/cellZone'


class ZoneType(Enum):
    NONE = 'none'
    MRF = 'mrf'
    POROUS = 'porous'
    ACTUATOR_DISK = 'actuatorDisk'


class PorousZoneModel(Enum):
    DARCY_FORCHHEIMER = 'darcyForchheimer'
    FIXED_COEFF = 'fixedCoeff'
    POWER_LAW = 'powerLaw'
    SOLIDIFICATION = 'solidification'


class SpecificationMethod(Enum):
    VALUE_PER_UNIT_VOLUME = 'valuePerUnitVolume'
    VALUE_FOR_ENTIRE_CELL_ZONE = 'valueForEntireCellZone'


class TemporalProfileType(Enum):
    CONSTANT = 'constant'
    PIECEWISE_LINEAR = 'piecewiseLinear'
    POLYNOMIAL = 'polynomial'


class CellZoneDB:
    CELL_ZONE_CONDITIONS_XPATH = '/regions/region/cellZones'

    @classmethod
    def getXPath(cls, czid):
        return f'{CELL_ZONE_CONDITION_XPATH}[@czid="{czid}"]'

    @classmethod
    def getCellZoneName(cls, czid):
        return coredb.CoreDB().getValue(cls.getXPath(czid) + '/name')

    @classmethod
    def getCellZoneRegion(cls, czid):
        return coredb.CoreDB().getValue(cls.getXPath(czid) + '/../../name')

    @classmethod
    def getCellZoneText(cls, czid):
        rname = cls.getCellZoneRegion(czid)
        r = '' if rname == '' else rname + ':'
        return f'{r}{cls.getCellZoneName(czid)}' if czid else ''

    @classmethod
    def resolveCellZone(cls, value) -> tuple[str | None, str]:
        """FF-1114f: ``(czid, '')`` for a czid, a zone name or a ``region:name`` text (names match
        case-insensitively); ``(None, why)`` otherwise, where ``why`` lists the offered zones.

        A bare name that several regions hold (``All`` of a multi-region case) is refused with the
        ``region:name`` texts that tell them apart."""
        text = '' if value is None else str(value).strip()
        db = coredb.CoreDB()
        zones = [(str(czid), rname, czname or '') for rname in db.getRegions()
                 for czid, czname in db.getCellZones(rname)]
        offered = [f'{czid} ({r + ":" if r else ""}{n})' for czid, r, n in zones]
        if any(czid == text for czid, _r, _n in zones):
            return text, ''
        low = text.lower()
        named = [czid for czid, r, n in zones if n.lower() == low or (r and f'{r}:{n}'.lower() == low)]
        if len(named) == 1:
            return named[0], ''
        if len(named) > 1:
            return None, (f'cell zone {text!r} is in several regions; name it as region:name or give its czid '
                          f'(offered: {", ".join(offered)})')
        return None, f'no cell zone {text!r}; give a czid or a zone name (offered: {", ".join(offered) or "none"})'

    @classmethod
    def getCellZoneType(cls, czid):
        return ZoneType(coredb.CoreDB().getValue(cls.getXPath(czid) + '/zoneType'))

    @classmethod
    def isRegion(cls, czname):
        return czname == CELL_ZONE_NAME_FOR_REGION

    @classmethod
    def getCellZoneSelectorItems(cls):
        db = coredb.CoreDB()

        items = []

        for rname in db.getRegions():
            r = '' if rname == '' else rname + ':'
            for czid, czname in db.getCellZones(rname):
                # if czname != cls.NAME_FOR_ALL:
                items.append(SelectorItem(f'{r}{czname}', czname, str(czid)))

        return items

    @classmethod
    def getCellZoneOnlySelectorItems(cls):
        db = coredb.CoreDB()

        items = []
        for rname in db.getRegions():
            r = '' if rname == '' else rname + ':'
            for czid, czname in db.getCellZones(rname):
                if cls.isRegion(czname):
                    continue
                items.append(SelectorItem(f'{r}{czname}', czname, str(czid)))

        return items

    @classmethod
    def getConstantFvModels(cls, czid, db=None):
        if db is None:
            db = coredb.CoreDB()
        xpath = cls.getXPath(czid) + '/fvModels'

        def text(relpath, default=''):
            try:
                return db.getValue(xpath + '/' + relpath) or default
            except (LookupError, ValueError, TypeError):
                return default

        def enabled(relpath):
            try:
                return db.getAttribute(xpath + '/' + relpath, 'disabled') == 'false'
            except (LookupError, ValueError, TypeError):
                return False

        blockages = []
        try:
            elements = db.getElements(xpath + '/volumeBlockages/volumeBlockage')
        except (LookupError, ValueError, TypeError):
            elements = []
        for element in elements:
            if element.get('disabled') != 'false':
                continue
            entry = xml.getElement(element, 'entryName')
            phase = xml.getElement(element, 'volumePhase')
            fraction = xml.getElement(element, 'volumeFraction')  # GG-235
            blockages.append({
                'entryName': entry.text if entry is not None and entry.text else 'volumeBlockage',
                'volumePhase': phase.text if phase is not None and phase.text else 'volume',
                'volumeFraction': fraction.text if fraction is not None and fraction.text else '0',
            })

        def field_sources(model):  # GG-427 / BFS-014: injected-fluid values per field
            out = []
            try:
                found = db.getElements(xpath + '/' + model + '/fieldSource')
            except (LookupError, ValueError, TypeError):
                found = []
            for element in found or []:
                if element.get('field'):
                    out.append({'field': element.get('field'),
                                'type': element.get('type') or 'uniformInletOutlet',
                                'value': (element.text or '').strip()})
            return out

        mass_field_sources = field_sources('massSource')
        volume_field_sources = field_sources('volumeSource')

        return {
            # GAP-V04-1: acceleration.C:52-66 (velocity "x y z"; rampType constant = no ramp)
            'acceleration': {
                'enabled': enabled('acceleration'),
                'velocity': text('acceleration/velocity', '0 0 0'),
                'rampType': text('acceleration/rampType', 'constant'),
                'rampStart': text('acceleration/rampStart', '0'),
                'rampDuration': text('acceleration/rampDuration', '0'),
                'UName': text('acceleration/UName', ''),
            },
            'volumeBlockages': blockages,
            'solidThermalEquilibrium': {
                'enabled': enabled('solidThermalEquilibrium'),
                'solidPhase': text('solidThermalEquilibrium/solidPhase', 'solid'),
            },
            'volumeSource': {
                'enabled': enabled('volumeSource'),
                'cellZone': text('volumeSource/cellZone', 'all'),
                'volumetricFlowRate': text('volumeSource/volumetricFlowRate', '0'),
                'fieldSources': volume_field_sources,
                'fieldNames': text('volumeSource/fieldNames', ''),
            },
            'massSource': {
                'enabled': enabled('massSource'),
                'phase': text('massSource/phase', ''),
                'fieldNames': text('massSource/fieldNames', ''),
                'fieldSources': mass_field_sources,
                'cellZoneType': text('massSource/cellZoneType', 'named'),
                'point': {
                    'x': text('massSource/point/x', '0'),
                    'y': text('massSource/point/y', '0'),
                    'z': text('massSource/point/z', '0'),
                },
                'massFlowRate': {
                    'type': text('massSource/massFlowRate/type', 'constant'),
                    'constant': text('massSource/massFlowRate/constant', '0'),
                    'square': {
                        'amplitude': text('massSource/massFlowRate/square/amplitude', '0'),
                        'frequency': text('massSource/massFlowRate/square/frequency', '0'),
                        'level': text('massSource/massFlowRate/square/level', '0'),
                        'markSpace': text('massSource/massFlowRate/square/markSpace', '1'),
                    },
                    'scale': {
                        'start': text('massSource/massFlowRate/scale/start', '0'),
                        'duration': text('massSource/massFlowRate/scale/duration', '0'),
                        'value': text('massSource/massFlowRate/scale/value', '0'),
                    },
                },
            },
        }

def getCellZoneElements(rname=None):
    return coredb.CoreDB().getElements(f'{RegionDB.getXPath(rname)}/cellZones/cellZone')


def copyCellZoneConditions(sourceID, targetID):
    db = coredb.CoreDB()
    old = db.getElement(CellZoneDB.getXPath(targetID))
    parent = old.getparent()
    name = old.find('name', namespaces=xml.nsmap).text

    new = copy.deepcopy(db.getElement(CellZoneDB.getXPath(sourceID)))
    new.set('czid', str(targetID))
    new.find('name', namespaces=xml.nsmap).text = name
    parent.replace(old, new); db.increaseConfigCount()  # FA-A04-4: seen by the close prompt and autosave

    if CellZoneDB.isRegion(name):
        sourceRegion = db.getElement(RegionDB.getXPath(CellZoneDB.getCellZoneRegion(sourceID)))
        targetRegion = parent.getparent()

        for item in ['material', 'secondaryMaterials', 'phaseInteractions', 'solidTransport']:  # FA-A04-4
            old = targetRegion.find(item, namespaces=xml.nsmap)
            new = copy.deepcopy(sourceRegion.find(item, namespaces=xml.nsmap))
            _replaceRegionItem(targetRegion, sourceRegion, item, old, new)


def _addMaterialSourceTerm(parent, mid):
    if xml.getElement(parent, f'materialSource[material="{mid}"]') is None:
        parent.append(
            xml.createElement('<materialSource xmlns="https://foamflow.org" disabled="true">'
                              f'  <material>{mid}</material>'
                              '   <unit>valueForEntireCellZone</unit>'
                              '    <specification>constant</specification>'
                              '    <constant>0</constant>'
                              '    <piecewiseLinear>'
                              '        <t>0</t>'
                              '        <v>0</v>'
                              '    </piecewiseLinear>'
                              '    <polynomial></polynomial>'
                              '</materialSource>')
        )


class MaterialObserver(IMaterialObserver):
    def specieAdded(self, db, mid, mixtureID):
        for cellZone in db.getElements(f'{REGION_XPATH}[material="{mixtureID}"]/cellZones/cellZone'):
            for sourceTerms in xml.getElements(cellZone, 'sourceTerms/materials'):
                _addMaterialSourceTerm(sourceTerms, mid)

            for mixture in xml.getElements(cellZone, f'fixedValues/species/mixture[mid="{mixtureID}"]'):
                mixture.append(xml.createElement('<specie xmlns="https://foamflow.org">'
                                                 f' <mid>{mid}</mid><value disabled="true">0</value>'
                                                 '</specie>'))

    def specieRemoving(self, db, mid, primarySpecie):
        for cellZone in db.getElements(CELL_ZONE_CONDITION_XPATH):
            for sourceTerm in xml.getElements(cellZone, f'sourceTerms/materials/materialSource[material="{mid}"]'):
                sourceTerm.getparent().remove(sourceTerm)

            for specie in xml.getElements(cellZone, f'fixedValues/species/mixture/specie[mid="{mid}"]'):
                specie.getparent().remove(specie)


class RegionMaterialObserver(IRegionMaterialObserver):
    def materialsUpdating(self, db, rname, primary, secondaries, species):
        fixedValuesSpeciesXML = ''
        for mid in species:
            fixedValuesSpeciesXML += f'<specie><mid>{mid}</mid><value disabled="true">0</value></specie>'

        fixedValuesSpeciesXML = f'''<mixture xmlns="https://foamflow.org">
                                        <mid>{primary}</mid>{fixedValuesSpeciesXML}
                                    </mixture>'''

        for cellZone in getCellZoneElements(rname):
            materialSourceTerms = xml.getElement(cellZone, 'sourceTerms/materials')
            for sourceTerm in xml.getElements(materialSourceTerms, 'materialSource'):
                sourceTermMaterial = xml.getText(sourceTerm, 'material')
                if sourceTermMaterial not in secondaries and sourceTermMaterial not in species:
                    sourceTerm.getparent().remove(sourceTerm)

            for mid in secondaries:
                _addMaterialSourceTerm(materialSourceTerms, mid)

            for mid in species:
                _addMaterialSourceTerm(materialSourceTerms, mid)

            fixedValuesSpecies = xml.getElement(cellZone, 'fixedValues/species')
            fixedValuesSpecies.clear()

            if species:
                fixedValuesSpecies.append(xml.createElement(fixedValuesSpeciesXML))


class ScalarObserver(IUserDefinedScalarObserver):
    def scalarAdded(self, db, scalarID):
        sourceTermXML = f'''<scalarSource disabled="true" xmlns="https://foamflow.org">
                                <scalarID>{scalarID}</scalarID>
                                <unit>valueForEntireCellZone</unit>
                                <specification>constant</specification>
                                <constant>0</constant>
                                <piecewiseLinear><t>0</t><v>0</v></piecewiseLinear>
                                <polynomial></polynomial>
                             </scalarSource>'''
        fixedValueXML = f'''<scalar xmlns="https://foamflow.org">
                                <scalarID>{scalarID}</scalarID>
                                <value disabled="true">0</value>
                            </scalar>'''

        for cellZone in db.getElements(CELL_ZONE_CONDITION_XPATH):
            scalarSourceTerms = xml.getElement(cellZone, 'sourceTerms/userDefinedScalars')
            scalarSourceTerms.append(xml.createElement(sourceTermXML))

            scalarFixedValues = xml.getElement(cellZone, 'fixedValues/userDefinedScalars')
            scalarFixedValues.append(xml.createElement(fixedValueXML))

    def scalarRemoving(self, db, scalarID):
        for cellZone in db.getElements(CELL_ZONE_CONDITION_XPATH):
            xml.removeElement(xml.getElement(cellZone, 'sourceTerms/userDefinedScalars'),
                              f'scalarSource[scalarID="{scalarID}"]')
            xml.removeElement(xml.getElement(cellZone, 'fixedValues/userDefinedScalars'),
                              f'scalar[scalarID="{scalarID}"]')


def _replaceRegionItem(targetRegion, sourceRegion, item, old, new):
    """FA-A04-4: copy one region child; solidTransport is optional (minOccurs=0), so it
    may be absent on either side: absent in the source removes it from the target,
    absent in the target inserts it after the sibling that precedes it in the source."""
    if old is not None and new is not None:
        targetRegion.replace(old, new)
    elif old is not None:
        targetRegion.remove(old)
    elif new is not None:
        prev = sourceRegion.find(item, namespaces=xml.nsmap).getprevious()
        anchor = targetRegion.find(prev.tag) if prev is not None else None
        if anchor is not None:
            anchor.addnext(new)
        else:
            targetRegion.append(new)

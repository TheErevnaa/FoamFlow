#!/usr/bin/env python
# -*- coding: utf-8 -*-

import foamflow.coredb.libdb as xml
from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.material_db import IMaterialObserver, MaterialDB
from foamflow.coredb.region_db import IRegionMaterialObserver, RegionDB, REGION_XPATH
from foamflow.coredb.scalar_model_db import IUserDefinedScalarObserver

INITIALIZATION_XPATH = REGION_XPATH + '/initialization'


class InitializationDB:
    @classmethod
    def getXPath(cls, rname):
        return f'{RegionDB.getXPath(rname)}/initialization'

    @classmethod
    def getSectionXPath(cls, rname, sectionName):
        return f'{cls.getXPath(rname)}/advanced/sections/section[name="{sectionName}"]'

    @classmethod
    def uniqueSectionName(cls, db, rname, taken=()):
        """GG-155: the first free sectionN (a name nextButtonClicked accepts)."""
        names = set(db.getList(f'{cls.getXPath(rname)}/advanced/sections/section/name')) | set(taken)
        n = 1
        while f'section{n}' in names:
            n += 1
        return f'section{n}'

    @classmethod
    def nameNamelessSections(cls, db, rname):
        """GG-155: give a section saved with an empty name (or the 'None' a
        dialog accepted before its name was set wrote) a unique default name.
        Needs a transaction."""
        path = f'{cls.getXPath(rname)}/advanced/sections/section'
        names = db.getList(path + '/name')
        for i, name in enumerate(names, start=1):
            if not (name or '').strip() or name == 'None':
                names[i - 1] = cls.uniqueSectionName(db, rname, taken=names)
                db.setValue(f'{path}[{i}]/name', names[i - 1])

    @classmethod
    def buildSectionUserDefinedScalar(cls, scalarId, value):
        return ('<scalar xmlns="https://foamflow.org">'
                f'  <scalarID>{scalarId}</scalarID>'
                f'  <value disabled="{"false" if value else "true"}">{value if value else 0}</value>'
                '</scalar>')

    # ── Generic solver active-scalar init values (v45) ───────────────────────
    # Lets an init section (or the default initialValues) set values for any
    # active solver scalar field — e.g. the XiFluid regress variable ``b`` or the
    # mixture-fraction fields ``ft``/``fu``/``egr``. The container is a
    # skip-validation wildcard so no field names live in the schema; the writer
    # (set_fields_dict) emits whatever enabled entries are present.
    @classmethod
    def _scalarFieldsParent(cls, rname, sectionName=None):
        if sectionName:
            return cls.getSectionXPath(rname, sectionName)
        return cls.getXPath(rname) + '/initialValues'

    @classmethod
    def getScalarFields(cls, rname, sectionName=None, db=None) -> dict:
        """Return {fieldName: value} for the enabled active-scalar init values.

        ``sectionName=None`` reads the default ``initialValues`` block.
        """
        if db is None:
            db = coredb.CoreDB()
        xp = cls._scalarFieldsParent(rname, sectionName) + '/scalarFields'
        result = {}
        try:
            elements = db.getElements(xp + '/field')
        except (LookupError, TypeError):
            return result
        for el in elements:
            name = el.get('name')
            if name and el.get('disabled', 'false') == 'false':
                result[name] = el.text
        return result

    @classmethod
    def setScalarFields(cls, rname, sectionName, fields: dict, db=None):
        """Persist {fieldName: value}. Rebuilds the scalarFields container.

        ``sectionName=None`` writes the default ``initialValues`` block.
        """
        if db is None:
            db = coredb.CoreDB()
        parent = cls._scalarFieldsParent(rname, sectionName)
        xp = parent + '/scalarFields'
        if db.exists(xp):
            db.clearElement(xp)
        else:
            db.addElementFromString(parent, '<scalarFields xmlns="https://foamflow.org"/>')
        for name, value in fields.items():
            db.addElementFromString(
                xp,
                f'<field name="{name}" disabled="false" '
                f'xmlns="https://foamflow.org">{value}</field>')

    # ── Generic phase-qualified vector init overrides (v3, 2026-07-02) ───────
    # Per-phase vector-field initial values (e.g. Euler-Euler U.<phase>). Same
    # skip-validation wildcard container as scalarFields, but each field carries
    # x/y/z children. DEFAULT initialValues only (sectionName is unsupported —
    # section overrides need set_fields_dict volVectorFieldValue emission, out of
    # v3 scope). Returned shape matches CoreDB.getVector(): {name: [x, y, z]}.
    @classmethod
    def getVectorFields(cls, rname, sectionName=None, db=None) -> dict:
        """Return {fieldName: [x, y, z]} for the enabled vector init overrides."""
        if sectionName is not None:
            raise ValueError("getVectorFields: section-level vectorFields are not supported in v3")
        if db is None:
            db = coredb.CoreDB()
        xp = cls._scalarFieldsParent(rname, None) + '/vectorFields'
        result = {}
        try:
            elements = db.getElements(xp + '/field')
        except (LookupError, TypeError):
            return result
        for el in elements:
            name = el.get('name')
            if not name or el.get('disabled', 'false') != 'false':
                continue
            try:
                vec = [float(xml.getText(el, axis)) for axis in ('x', 'y', 'z')]
            except (TypeError, ValueError, AttributeError):
                # Never silently drop a malformed override — surface it (I1/§0.4).
                raise ValueError(
                    f"vectorFields '{name}' must have numeric x/y/z children")
            result[name] = vec
        return result

    @classmethod
    def setVectorFields(cls, rname, fields: dict, db=None):
        """Persist {fieldName: [x, y, z]} into the DEFAULT initialValues block."""
        if db is None:
            db = coredb.CoreDB()
        parent = cls._scalarFieldsParent(rname, None)
        xp = parent + '/vectorFields'
        if db.exists(xp):
            db.clearElement(xp)
        else:
            # addElementFromString inserts in schema order + assertValid (§0.3),
            # so vectorFields lands after scalarFields regardless of call order.
            db.addElementFromString(parent, '<vectorFields xmlns="https://foamflow.org"/>')
        for name, vec in fields.items():
            x, y, z = (float(c) for c in vec)
            db.addElementFromString(
                xp,
                f'<field name="{name}" disabled="false" xmlns="https://foamflow.org">'
                f'<x>{x}</x><y>{y}</y><z>{z}</z></field>')


def getInitializationElement(rname):
    return coredb.CoreDB().getElement(InitializationDB.getXPath(rname))


class MaterialObserver(IMaterialObserver):
    def materialRemoving(self, db, mid: str):
        for volumeFraction in db.getElements(
                f'{INITIALIZATION_XPATH}/initialValues/volumeFractions/volumeFraction[material="{mid}"]'):
            volumeFraction.getparent().remove(volumeFraction)

        for volumeFraction in db.getElements(
                f'{INITIALIZATION_XPATH}/advanced/sections/section/volumeFractions/volumeFraction[material="{mid}"]'):
            volumeFraction.getparent().remove(volumeFraction)

    def specieAdded(self, db, mid: str, mixtureID):
        for mixture in db.getElements(f'{INITIALIZATION_XPATH}/initialValues/species/mixture[mid="{mixtureID}"]'):
            mixture.append(xml.createElement('<specie xmlns="https://foamflow.org">'
                                             f' <mid>{mid}</mid><value>0</value>'
                                             '</specie>'))

        for mixture in db.getElements(
                f'{INITIALIZATION_XPATH}/advanced/sections/section/species/mixture[mid="{mixtureID}"]'):
            mixture.append(xml.createElement('<specie xmlns="https://foamflow.org">'
                                             f' <mid>{mid}</mid><value>0</value>'
                                             '</specie>'))

    def specieRemoving(self, db, mid: str, primarySpecie: str):
        for specie in db.getElements(f'{INITIALIZATION_XPATH}/initialValues/species/mixture/specie[mid="{mid}"]'):
            self._removeSpecieInComposition(primarySpecie, specie)

        for specie in db.getElements(
                f'{INITIALIZATION_XPATH}/advanced/sections/section/species/mixture/specie[mid="{mid}"]'):
            self._removeSpecieInComposition(primarySpecie, specie)


class RegionMaterialObserver(IRegionMaterialObserver):
    def materialsUpdating(self, db, rname, primary, secondaries, species):
        ratiosXML = self._specieRatiosXML(species)
        initialValuesSpeciesXML = f'''<mixture xmlns="https://foamflow.org">
                                        <mid>{primary}</mid>{ratiosXML}
                                      </mixture>'''
        sectionSpeicesXML = f'''<mixture disabled="true" xmlns="https://foamflow.org">
                                    <mid>{primary}</mid>{ratiosXML}
                                </mixture>'''

        initialization = getInitializationElement(rname)

        volumeFractions = xml.getElement(initialization, 'initialValues/volumeFractions')
        # volumeFractions.clear()
        self._addVolumeFractions(volumeFractions, secondaries)

        initialSpecies = xml.getElement(initialization, 'initialValues/species')
        _keepOrRebuildSpecies(  # FF-0006: an unchanged primary keeps its
            initialSpecies, primary, species, initialValuesSpeciesXML)
        # composition (was clear() + append; helper at the end of the module).

        for section in xml.getElements(initialization, 'advanced/sections/section'):
            volumeFractions = xml.getElement(section, 'volumeFractions')
            # volumeFractions.clear()
            self._addVolumeFractions(volumeFractions, secondaries)

            old = RegionDB.getMaterial(rname)
            on = '[@disabled="false"]'  # FF-0009: refuse a real change only
            settings = (xml.getElements(section, '*' + on)
                        + xml.getElements(section, 'userDefinedScalars/scalar/value' + on)
                        + xml.getElements(section, 'scalarFields/field' + on))
            mids = {xml.getText(m, 'mid')
                    for m in xml.getElements(section, 'species/mixture' + on)}
            if old != primary and not settings and mids == {old}:
                raise ConfigurationException(
                    self.tr('Material {0} has the only initialization setting in section {1}, '
                            'so it cannot be changed to a different material.').format(
                        MaterialDB.getName(old), xml.getText(section, 'name')))

            speciesElement = xml.getElement(section, 'species')
            _keepOrRebuildSpecies(  # FF-0006: as for initialValues above
                speciesElement, primary, species, sectionSpeicesXML)
            # (was clear() + append).

    def _addVolumeFractions(self, parent, mids: list[str]):
        for mid in mids:
            if xml.getElement(parent, f'volumeFraction[material="{mid}"]') is None:
                parent.append(xml.createElement('<volumeFraction xmlns="https://foamflow.org">'
                                                f'  <material>{mid}</material><fraction>0</fraction>'
                                                '</volumeFraction>'))


class ScalarObserver(IUserDefinedScalarObserver):
    def scalarAdded(self, db, scalarID):
        scalarXML = f'''<scalar xmlns="https://foamflow.org">
                            <scalarID>{scalarID}</scalarID>
                            <value disabled="true">0</value>
                        </scalar>'''

        for scalars in db.getElements(f'{INITIALIZATION_XPATH}/initialValues/userDefinedScalars'):
            scalars.append(xml.createElement(scalarXML))

        for scalars in db.getElements(f'{INITIALIZATION_XPATH}/advanced/sections/section/userDefinedScalars'):
            scalars.append(xml.createElement(scalarXML))

    def scalarRemoving(self, db, scalarID):
        for scalars in db.getElements(f'{INITIALIZATION_XPATH}/initialValues/userDefinedScalars'):
            xml.removeElement(scalars, f'scalar[scalarID="{scalarID}"]')

        for scalars in db.getElements(f'{INITIALIZATION_XPATH}/advanced/sections/section/userDefinedScalars'):
            xml.removeElement(scalars, f'scalar[scalarID="{scalarID}"]')


def _keepOrRebuildSpecies(speciesElement, primary, species, mixtureXML):
    """Refresh a `<species>` container, keeping an authored composition.

    FF-0006. Both call sites used to `clear()` unconditionally, so a call that
    changed only the region's SECONDARY materials wiped the initial mass
    fractions. When the primary mixture is unchanged its composition is still
    the right one: keep it, drop the blocks of other materials, and add at 0
    any specie the mixture has gained since.
    """
    kept = (xml.getElement(speciesElement, f'mixture[mid="{primary}"]')
            if species else None)
    if kept is None:
        # FA-A40-5: other mixtures' blocks stay (every reader selects the
        # block by mixture mid), so switching back restores what was entered.
        if species:
            speciesElement.append(xml.createElement(mixtureXML))
        return

    for mid in species:
        if xml.getElement(kept, f'specie[mid="{mid}"]') is None:
            kept.append(xml.createElement(
                '<specie xmlns="https://foamflow.org">'
                f'<mid>{mid}</mid><value>0</value></specie>'))


# FF-0305 (2026-11-19): a scalar added to the model got <value disabled="true"> in the initial
# values as well as in the sections.  ``disabled`` means "this section does not set the field";
# the initial values always set every field, so their row is created enabled and the sections'
# rows stay disabled until a section sets them.  Re-bound here so the register-cited lines above
# stay where they are (FF-H712); the former method is scalarAdded.__wrapped__.
def _ScalarObserver_scalarAdded(self, db, scalarID):
    def row(disabled):
        return xml.createElement(f'''<scalar xmlns="https://foamflow.org">
                                         <scalarID>{scalarID}</scalarID>
                                         <value disabled="{disabled}">0</value>
                                     </scalar>''')

    for scalars in db.getElements(f'{INITIALIZATION_XPATH}/initialValues/userDefinedScalars'):
        scalars.append(row('false'))

    for scalars in db.getElements(f'{INITIALIZATION_XPATH}/advanced/sections/section/userDefinedScalars'):
        scalars.append(row('true'))


_ScalarObserver_scalarAdded.__wrapped__ = ScalarObserver.scalarAdded
ScalarObserver.scalarAdded = _ScalarObserver_scalarAdded


# FF-0368 (2026-11-19): per-section vector initial values.  A section stores its own
# <vectorFields> (same shape as the initial values' one, schema: section/vectorFields after
# scalarFields), which set_fields_dict writes as volVectorFieldValue in the section's zone
# (OpenFOAM 13 setFields.C:232-276: zones { <name> { values { <field> (x y z); } } }).
# getVectorFields(rname, sectionName) reads it (a section that does not exist still raises
# ValueError, never a silent empty answer); setSectionVectorFields writes it.  Re-bound here so
# the register-cited lines above stay where they are (FF-H712); the former reader is
# getVectorFields.__wrapped__.
def _read_vector_fields(db, xp) -> dict:
    result = {}
    try:
        elements = db.getElements(xp + '/field')
    except (LookupError, TypeError):
        return result
    for el in elements:
        name = el.get('name')
        if not name or el.get('disabled', 'false') != 'false':
            continue
        try:
            vec = [float(xml.getText(el, axis)) for axis in ('x', 'y', 'z')]
        except (TypeError, ValueError, AttributeError):
            raise ValueError(f"vectorFields '{name}' must have numeric x/y/z children")
        result[name] = vec
    return result


def _InitializationDB_getVectorFields(cls, rname, sectionName=None, db=None) -> dict:
    """Return {fieldName: [x, y, z]} for the enabled vector init overrides of the initial values
    (``sectionName`` None) or of one section."""
    if sectionName is None:
        return _InitializationDB_getVectorFields.__wrapped__.__func__(cls, rname, None, db)
    if db is None:
        db = coredb.CoreDB()
    path = cls.getSectionXPath(rname, sectionName)
    if not db.exists(path):
        raise ValueError(f'getVectorFields: no section {sectionName!r} in region {rname!r}')
    return _read_vector_fields(db, path + '/vectorFields')


def _InitializationDB_setSectionVectorFields(cls, rname, sectionName, fields: dict, db=None):
    """Persist {fieldName: [x, y, z]} into one section; no rows removes the container."""
    if db is None:
        db = coredb.CoreDB()
    parent = cls.getSectionXPath(rname, sectionName)
    xp = parent + '/vectorFields'
    if not fields:
        if db.exists(xp):
            db.removeElement(xp)
        return
    if db.exists(xp):
        db.clearElement(xp)
    else:
        db.addElementFromString(parent, '<vectorFields xmlns="https://foamflow.org"/>')
    for name, vec in fields.items():
        x, y, z = (float(c) for c in vec)
        db.addElementFromString(
            xp,
            f'<field name="{name}" disabled="false" xmlns="https://foamflow.org">'
            f'<x>{x}</x><y>{y}</y><z>{z}</z></field>')


_InitializationDB_getVectorFields.__wrapped__ = InitializationDB.__dict__['getVectorFields']
InitializationDB.getVectorFields = classmethod(_InitializationDB_getVectorFields)
InitializationDB.setSectionVectorFields = classmethod(_InitializationDB_setSectionVectorFields)

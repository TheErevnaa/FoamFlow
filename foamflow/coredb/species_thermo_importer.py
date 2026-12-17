# -*- coding: utf-8 -*-
"""Importer for OpenFOAM species thermophysical data files.

Parses an OpenFOAM thermo dictionary (e.g. ``constant/thermo.compressibleGas``)
into the material database as a mixture of species, populating each species'
JANAF/constant specific-heat, Sutherland/constant transport, molecular weight
and formation enthalpy. The existing :class:`SpeciesThermo` writer can then
regenerate the file from the DB, so no raw-file substitution is required.

The parser is format-driven (detects ``janaf`` vs ``hConst`` thermo and
``sutherland`` vs ``const`` transport), so importing a new mechanism is data,
not code.
"""

import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class SpecieThermoData:
    """Parsed thermophysical data for a single specie."""
    name: str
    molWeight: Optional[float] = None
    # Specific heat: 'janaf', 'constant', or 'polynomial'
    cpSpecification: str = 'janaf'
    # JANAF
    Tlow: Optional[float] = None
    Tcommon: Optional[float] = None
    Thigh: Optional[float] = None
    lowCpCoeffs: list = field(default_factory=list)
    highCpCoeffs: list = field(default_factory=list)
    # Constant Cp
    Cp: Optional[float] = None
    Hf: Optional[float] = None
    # Polynomial Cp
    polynomialCoeffs: list = field(default_factory=list)
    Sf: Optional[float] = None  # FF-0835: hPolynomial sf
    # Transport: 'sutherland' or 'constant'
    transportSpecification: str = 'sutherland'
    As: Optional[float] = None
    Ts: Optional[float] = None
    mu: Optional[float] = None
    Pr: Optional[float] = None
    # GG-173/GG-329: per-specie element counts (v13 multicomponentMixture.C:79-94
    # reads an optional `elements {}` sub-dictionary; TDAC uses it).
    elements: dict = field(default_factory=dict)


class SpeciesThermoImportError(Exception):
    pass


class SpeciesThermoImporter:
    """Parses an OpenFOAM thermo dictionary and imports it into the material DB."""

    #: Top-level keys that an OpenFOAM thermo / reacting ``physicalProperties``
    #: file may carry alongside the per-specie blocks. These are dictionary
    #: directives, not species, and must never be imported as a phantom specie
    #: (e.g. a specie literally named ``thermoType``).
    _NON_SPECIE_KEYS = frozenset({
        'thermoType', 'species', 'inertSpecie', 'defaultSpecie',
        'liquids', 'solids', 'chemistryReader', 'foamChemistryFile',
        'foamChemistryThermoFile', 'newFormat',
    })

    @classmethod
    def parse(cls, path: str, skipped: Optional[list] = None) -> list:
        """Parse the thermo file and return a list of :class:`SpecieThermoData`.

        Raises :class:`SpeciesThermoImportError` on unreadable / empty files.
        """
        from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile

        try:
            # Thermo include files generally carry no FoamFile header.
            try:
                pf = ParsedParameterFile(str(path), noHeader=True, debug=None)
            except Exception:
                pf = ParsedParameterFile(str(path), debug=None)
            content = pf.content
        except Exception as e:
            raise SpeciesThermoImportError(f"Could not parse '{path}': {e}")

        if not isinstance(content, dict) or not content:
            raise SpeciesThermoImportError(f"No species entries found in '{path}'.")

        content = _expandMacros(content)  # GW.7 PF-40: `$name` as v13 reads it
        # An explicit `species N ( ... )` list is the CANONICAL species table —
        # a mechanism's reaction data (e.g. thirdBodyEfficiencies rows) is sized
        # to it. Thermo dicts outside the list (nc7h16 ships an unused AR block)
        # must be skipped or the solver aborts "number of efficiencies = N is
        # not equal to the number of species N+1".
        declared = None
        decl_raw = content.get('species')
        if isinstance(decl_raw, (list, tuple)) and decl_raw:
            declared = {str(s) for s in decl_raw}

        species = []
        for name, body in content.items():
            if str(name) in cls._NON_SPECIE_KEYS:
                continue
            if declared is not None and str(name) not in declared:
                logger.info(f"Skipping thermo entry '{name}' — not in the declared species list")
                continue
            if not isinstance(body, dict):
                continue
            # A genuine specie block carries at least one of these as a
            # *sub-dictionary*. The thermoType selector block also has a
            # 'specie'/'transport' key, but their values are words
            # (e.g. ``transport const;``), not dictionaries — so this both
            # name- and structure-filters non-specie entries.
            if _UNRESOLVED not in body and not any(isinstance(body.get(k), dict)
                       for k in ('specie', 'thermodynamics', 'transport')):
                continue
            try:
                _refuseUnresolved(body)
                data = cls._parseSpecie(str(name), _withEquationOfState(body, content))
                if data is not None:
                    species.append(data)
            except Exception as e:
                logger.warning(f"Skipping specie '{name}': parse error: {e}")
                if skipped is not None:  # FA-A56-15: the caller shows the dropped names
                    skipped.append(str(name))
                continue

        if skipped is not None and declared is not None:  # FA-A56-15
            got = {s.name for s in species} | set(skipped)
            skipped.extend(str(s) for s in decl_raw if str(s) not in got)

        if not species:
            raise SpeciesThermoImportError(
                f"No valid species thermo blocks found in '{path}'.")
        return species

    @classmethod
    def _parseSpecie(cls, name: str, body: dict) -> Optional[SpecieThermoData]:
        data = SpecieThermoData(name=name)

        specie = body.get('specie', {})
        if isinstance(specie, dict):
            mw = specie.get('molWeight', specie.get('molecularWeight'))
            if mw is not None:
                data.molWeight = cls._toFloat(mw)

        thermo = body.get('thermodynamics', {})
        if isinstance(thermo, dict):
            if 'lowCpCoeffs' in thermo or 'highCpCoeffs' in thermo:
                data.cpSpecification = 'janaf'
                data.Tlow = cls._toFloat(thermo.get('Tlow'))
                data.Tcommon = cls._toFloat(thermo.get('Tcommon'))
                data.Thigh = cls._toFloat(thermo.get('Thigh'))
                data.lowCpCoeffs = cls._toFloatList(thermo.get('lowCpCoeffs'))
                data.highCpCoeffs = cls._toFloatList(thermo.get('highCpCoeffs'))
            elif any(str(k).startswith('CpCoeffs') for k in thermo) or 'polynomialCoeffs' in thermo:
                # FF-0835: v13 hPolynomialThermo.C:55-58 reads "CpCoeffs<" + PolySize + '>'
                # and hf / sf backwards-compatibly with Hf / Sf (:40-50)
                data.cpSpecification = 'polynomial'
                key = next((k for k in thermo if str(k).startswith('CpCoeffs')), 'polynomialCoeffs')
                data.polynomialCoeffs = cls._toFloatList(thermo.get(key))
                data.Hf = cls._toFloat(thermo.get('hf', thermo.get('Hf')))
                data.Sf = cls._toFloat(thermo.get('sf', thermo.get('Sf')))
            elif 'Cp' in thermo or 'Cv' in thermo:
                data.cpSpecification = 'constant'
                data.Cp = cls._toFloat(thermo.get('Cp')) if 'Cp' in thermo else _cpFromCv(cls, thermo, body, data.molWeight)
                data.Hf = cls._toFloat(thermo.get('hf', thermo.get('Hf')))  # FF-0835: hConst.C reads hf | Hf
            else:
                logger.debug(f"Specie '{name}': unrecognized thermodynamics block; skipping thermo.")

        elements = body.get('elements')
        if isinstance(elements, dict):
            for el, n in elements.items():
                n = cls._toFloat(n)
                if n is not None:
                    data.elements[str(el)] = n

        transport = body.get('transport', {})
        if isinstance(transport, dict):
            if 'As' in transport or 'Ts' in transport:
                data.transportSpecification = 'sutherland'
                data.As = cls._toFloat(transport.get('As'))
                data.Ts = cls._toFloat(transport.get('Ts'))
            elif 'mu' in transport:
                data.transportSpecification = 'constant'
                data.mu = cls._toFloat(transport.get('mu'))
                data.Pr = cls._toFloat(transport.get('Pr'))
            else:
                logger.debug(f"Specie '{name}': unrecognized transport block; defaulting.")

        return data

    @classmethod
    def importIntoNewMixture(cls, db, path: str, mixtureName: str) -> str:
        """Parse ``path`` and create a new mixture material with all parsed species.

        Returns the new mixture's mid. Must be called inside a CoreDB write
        transaction (``with coredb.CoreDB() as db:``).
        """
        from foamflow.coredb.material_db import MaterialDB

        species = cls.parse(path)

        base = cls._fallbackGasBase()
        mid = MaterialDB.addMixture(db, mixtureName, [base])
        # addMixture already created one specie; add the rest.
        for _ in range(len(species) - 1):
            MaterialDB.addSpecie(db, base, mid)

        specie_mids = list(MaterialDB.getSpecies(mid).keys())
        for specie_data, sid in zip(species, specie_mids):
            cls._applyToSpecie(db, sid, specie_data)

        # The SpeciesThermo / physicalProperties writers select the thermo
        # branch from the *mixture's* specification, then read coefficients from
        # each specie. Mirror the imported species' model onto the mixture so the
        # JANAF/Sutherland blocks are actually emitted. Gas thermo files imply a
        # perfectGas equation of state (molWeight-driven, no per-specie rho).
        ref = species[0]
        mix_xpath = MaterialDB.getXPath(mid)
        db.setValue(mix_xpath + '/specificHeat/specification', ref.cpSpecification)
        db.setValue(mix_xpath + '/transport/specification', ref.transportSpecification)
        db.setValue(mix_xpath + '/density/specification', 'perfectGas')

        return _takeDeclaredPrimary(db, path, mid)  # LWB-044

    @classmethod
    def _applyToSpecie(cls, db, sid: str, data: SpecieThermoData):
        from foamflow.coredb.material_db import MaterialDB
        xpath = MaterialDB.getXPath(sid)

        db.setValue(xpath + '/name', data.name)
        # Chemkin/OpenFOAM mechanism species are named by chemical formula
        # (C7H16, O2, N2…). Mirror the name into chemicalFormula so the SLG
        # parcel-thermo liquids lookup (droplet material formula -> mixture
        # specie) can match imported mixtures (aachenBomb C7H16 spray).
        try:
            db.setValue(xpath + '/chemicalFormula', data.name)
        except (LookupError, ValueError, TypeError):
            pass  # template without a chemicalFormula element — nothing to mirror

        if data.molWeight is not None:
            cls._ensure(db, xpath, 'molecularWeight')
            db.setValue(xpath + '/molecularWeight', cls._fmt(data.molWeight))

        # Specific heat
        if data.cpSpecification == 'janaf':
            db.setValue(xpath + '/specificHeat/specification', 'janaf')
            jp = xpath + '/specificHeat/janaf'
            if data.Tlow is not None:
                db.setValue(jp + '/lowTemperature', cls._fmt(data.Tlow))
            if data.Tcommon is not None:
                db.setValue(jp + '/commonTemperature', cls._fmt(data.Tcommon))
            if data.Thigh is not None:
                db.setValue(jp + '/highTemperature', cls._fmt(data.Thigh))
            if data.lowCpCoeffs:
                db.setValue(jp + '/lowCoefficients', cls._fmtList(data.lowCpCoeffs))
            if data.highCpCoeffs:
                db.setValue(jp + '/highCoefficients', cls._fmtList(data.highCpCoeffs))
        elif data.cpSpecification == 'constant' and data.Cp is not None:
            db.setValue(xpath + '/specificHeat/specification', 'constant')
            db.setValue(xpath + '/specificHeat/constant', cls._fmt(data.Cp))
        elif data.cpSpecification == 'polynomial' and data.polynomialCoeffs:  # FF-0835
            db.setValue(xpath + '/specificHeat/specification', 'polynomial')
            db.setValue(xpath + '/specificHeat/polynomial', cls._fmtList(data.polynomialCoeffs))
            if data.Sf is not None:
                if not db.exists(xpath + '/standardStateEntropy'):  # optional in the schema
                    cls._ensure(db, xpath, 'standardStateEntropy')
                db.setValue(xpath + '/standardStateEntropy', cls._fmt(data.Sf))

        if data.Hf is not None:
            cls._ensure(db, xpath, 'standardStateEnthalpy')
            db.setValue(xpath + '/standardStateEnthalpy', cls._fmt(data.Hf))

        if data.elements:  # GG-173/GG-329
            _elements = ' '.join(
                f'{el} {cls._fmtCount(n)}' for el, n in data.elements.items())
            if db.exists(xpath + '/elements'):
                db.setValue(xpath + '/elements', _elements)
            else:
                db.addElementFromString(
                    xpath, f'<elements xmlns="https://foamflow.org">{_elements}</elements>')

        # Transport
        if data.transportSpecification == 'sutherland':
            db.setValue(xpath + '/transport/specification', 'sutherland')
            if not db.exists(xpath + '/transport/sutherland'):
                db.addElementFromString(
                    xpath + '/transport',
                    '<sutherland xmlns="https://foamflow.org">'
                    '<coefficient>0</coefficient><temperature>0</temperature></sutherland>')
            if data.As is not None:
                db.setValue(xpath + '/transport/sutherland/coefficient', cls._fmt(data.As))
            if data.Ts is not None:
                db.setValue(xpath + '/transport/sutherland/temperature', cls._fmt(data.Ts))
        elif data.transportSpecification == 'constant' and data.mu is not None:
            db.setValue(xpath + '/transport/specification', 'constant')
            db.setValue(xpath + '/transport/viscosity', cls._fmt(data.mu))
            if data.Pr and data.Pr > 0:  # GG-177: keep the file's own Pr
                if not db.exists(xpath + '/transport/prandtlNumber'):
                    db.addElementFromString(
                        xpath + '/transport',
                        '<prandtlNumber xmlns="https://foamflow.org">0</prandtlNumber>')
                db.setValue(xpath + '/transport/prandtlNumber', cls._fmt(data.Pr))
            # Recover thermal conductivity from Pr so the writer reproduces it:
            # k = Cp*mu/Pr. Only possible with a constant Cp; otherwise leave default.
            if data.Pr and data.Pr > 0 and data.Cp:
                k = data.Cp * data.mu / data.Pr
                db.setValue(xpath + '/transport/thermalConductivity', cls._fmt(k))

    # ---- helpers ----

    @staticmethod
    def _ensure(db, xpath: str, tag: str):
        if not db.exists(xpath + '/' + tag):
            db.addElementFromString(xpath, f'<{tag} xmlns="https://foamflow.org">0</{tag}>')

    @staticmethod
    def _fallbackGasBase() -> str:
        from foamflow.base.material.database import materialsBase
        materials = materialsBase.getMaterials()
        if 'air' in materials:
            return 'air'
        for name, m in materials.items():
            if m.get('phase') == 'gas':
                return name
        # Last resort: any material (caller is creating a gas mixture though).
        return next(iter(materials))

    @staticmethod
    def _toFloat(v) -> Optional[float]:
        if v is None:
            return None
        try:
            return float(v)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _toFloatList(v) -> list:
        if v is None:
            return []
        try:
            return [float(x) for x in v]
        except (ValueError, TypeError):
            return []

    @staticmethod
    def _fmt(v) -> str:
        return repr(float(v))

    @staticmethod
    def _fmtCount(n) -> str:
        return str(int(n)) if float(n) == int(n) else repr(float(n))

    @staticmethod
    def _fmtList(vals) -> str:
        return ' '.join(repr(float(x)) for x in vals)


def _takeDeclaredPrimary(db, path: str, mid: str) -> str:
    """LWB-044 (t162/t163 membrane): a v13 physicalProperties names its
    balancing specie `defaultSpecie` (older files: `inertSpecie`). That is the
    mixture's primary specie (FF-0098, the writer's `defaultSpecie`); the
    importer made the FIRST listed specie primary and the case wrote O2 where
    the source said N2. A file without the keyword keeps the first specie."""
    import re
    from foamflow.coredb.material_db import MaterialDB
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            text = f.read()
    except OSError:
        return mid
    m = (re.search(r'(?m)^\s*defaultSpecie\s+([^\s;]+)\s*;', text)
         or re.search(r'(?m)^\s*inertSpecie\s+([^\s;]+)\s*;', text))
    if not (want := m.group(1) if m else _inertName(MaterialDB.getSpecies(mid))):  # F5610 F6: no keyword -> the inert
        return mid
    for sid, name in MaterialDB.getSpecies(mid).items():
        if name == want:
            db.setValue(MaterialDB.getXPath(mid) + '/mixture/primarySpecie', sid)
            break
    return mid


# ---- GW.7 PF-8 (2026-12-11): an imported Cv becomes the Cp the material stores -------------------------
# The inverse of the writer (thermophysical_properties._cpMinusCv): Cp = Cv + CpMCv, with CpMCv = R/M for the
# perfect-gas laws and 0 for the others (v13 equationOfState/*/*I.H). The law is the file's thermoType when it
# has one; a bare species file has none, and there a specie without an equationOfState block is a perfect gas
# (perfectGas.C reads no coefficients), one with a block is not
# (unless it holds pRef or Pc, the coefficients of the other two gas laws).
_EOS_KEY = '__equationOfState'


def _withEquationOfState(body: dict, content: dict) -> dict:
    thermoType = content.get('thermoType')
    word = thermoType.get('equationOfState') if isinstance(thermoType, dict) else None
    return {**body, _EOS_KEY: str(word)} if word else body


def _cpFromCv(cls, thermo: dict, body: dict, molWeight) -> Optional[float]:
    from foamflow.openfoam.constant.thermophysical_properties import GAS_CONSTANT_EQUATIONS_OF_STATE
    cv = cls._toFloat(thermo.get('Cv'))
    block = body.get('equationOfState') or {}
    law = body.get(_EOS_KEY) or ('other' if block and not {'pRef', 'Pc'} & set(block) else 'perfectGas')
    if cv is None or not molWeight or law not in GAS_CONSTANT_EQUATIONS_OF_STATE:
        return cv
    return cv + 8314.46261815324 / molWeight


# ---- GW.7 PF-40 (2026-12-11): `$name;` and `$name` values of a thermo file ------------------------------
# v13 reads a dictionary from the top. `$name;` inserts the entries of the dictionary `name` (entryIO.C, the
# substitution entry: an entry already there is kept, a later one replaces it, a later sub-dictionary is merged
# into it); `$name` in a value becomes that entry's value (primitiveEntry::expandVariable). The name is looked up
# in the current dictionary and then in each one around it, among the entries read so far. A macro that cannot be
# resolved here (a path such as `$!a/b`, an environment variable, a missing name) is fatal or foreign to this
# reader: its specie is reported, not imported in part.
_UNRESOLVED = '__unresolvedMacros'


def _lookupMacro(macro: str, scopes: list):
    name = macro[1:]
    name = name[1:-1] if name.startswith('{') and name.endswith('}') else name
    return next((scope[name] for scope in reversed(scopes) if name in scope), None)


def _expandValue(value, scopes: list, missing: list):
    if isinstance(value, (list, tuple)):
        return [_expandValue(v, scopes, missing) for v in value]
    if not isinstance(value, str) or '$' not in value:
        return value
    found = _lookupMacro(value.strip(), scopes) if value.strip().startswith('$') else None
    if found is None or isinstance(found, dict):
        missing.append(value.strip())
        return value
    return found


def _mergeInto(target: dict, entries: dict):
    for key, value in entries.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _mergeInto(target[key], value)
        else:
            target[key] = value


def _expandMacros(content, scopes=()) -> dict:
    """``content`` with its macros expanded; a dictionary holding one that has no answer lists it under
    ``_UNRESOLVED``."""
    from copy import deepcopy
    out: dict = {}
    missing: list = []
    inner = [*scopes, out]
    for key, value in content.items():
        if str(key).startswith('$'):
            found = _lookupMacro(str(key), inner)
            if isinstance(found, dict) and not isinstance(value, dict):
                for name, entry in found.items():
                    out.setdefault(name, deepcopy(entry))
            else:
                missing.append(str(key))
        elif isinstance(value, dict):
            _mergeInto(out, {key: _expandMacros(value, inner)})
        else:
            out[key] = _expandValue(value, inner, missing)
    if missing:
        out[_UNRESOLVED] = missing
    return out


def _refuseUnresolved(body: dict):
    names = list(body.get(_UNRESOLVED, ()))
    for value in body.values():
        if isinstance(value, dict):
            names += value.get(_UNRESOLVED, ())
    if names:
        raise ValueError('no entry for ' + ', '.join(names))


# F5610 F6 (R11.19 r1119-g): the defaultSpecie of the v13 tutorials is the inert carrier: N2 (19 tutorials),
# air (7), Ar (2); water / H2O only in their own liquid cases. v13 solves every specie but that one and
# sets it to 1 - sum(others) (multicomponentThermoI.H:59-62 solveSpecie), so it is the one seeded with Y = 1.
INERT_BALANCING_SPECIES = ('N2', 'Ar', 'AR', 'air')


def balancingSpecie(species: dict):
    """The id of the inert specie of `species` ({id: name}) v13 tutorials balance with, or None."""
    by_name = {name: sid for sid, name in (species or {}).items()}
    return next((by_name[n] for n in INERT_BALANCING_SPECIES if n in by_name), None)


def _inertName(species: dict) -> str:
    """A file without defaultSpecie / inertSpecie: the name of the inert specie the v13 tutorials balance with
    (nc7h16: the first listed, C3KET12, was primary and seeded with Y = 1 next to the full air/fuel mixture);
    '' (the first stays primary) when the mixture has none."""
    sid = balancingSpecie(species)
    return species[sid] if sid else ''

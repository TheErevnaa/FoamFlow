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
    # Transport: 'sutherland' or 'constant'
    transportSpecification: str = 'sutherland'
    As: Optional[float] = None
    Ts: Optional[float] = None
    mu: Optional[float] = None
    Pr: Optional[float] = None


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
    def parse(cls, path: str) -> list:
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
            if not any(isinstance(body.get(k), dict)
                       for k in ('specie', 'thermodynamics', 'transport')):
                continue
            try:
                data = cls._parseSpecie(str(name), body)
                if data is not None:
                    species.append(data)
            except Exception as e:
                logger.warning(f"Skipping specie '{name}': parse error: {e}")
                continue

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
            elif 'CpCoeffs' in thermo or 'polynomialCoeffs' in thermo:
                data.cpSpecification = 'polynomial'
                coeffs = thermo.get('CpCoeffs', thermo.get('polynomialCoeffs'))
                data.polynomialCoeffs = cls._toFloatList(coeffs)
                data.Hf = cls._toFloat(thermo.get('Hf'))
            elif 'Cp' in thermo or 'Cv' in thermo:
                data.cpSpecification = 'constant'
                data.Cp = cls._toFloat(thermo.get('Cp', thermo.get('Cv')))
                data.Hf = cls._toFloat(thermo.get('Hf'))
            else:
                logger.debug(f"Specie '{name}': unrecognized thermodynamics block; skipping thermo.")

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

        return mid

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

        if data.Hf is not None:
            cls._ensure(db, xpath, 'standardStateEnthalpy')
            db.setValue(xpath + '/standardStateEnthalpy', cls._fmt(data.Hf))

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
    def _fmtList(vals) -> str:
        return ' '.join(repr(float(x)) for x in vals)

# -*- coding: utf-8 -*-
"""Store a ``CaseMaterialSpec`` (foamflow.base.material.library.addcase) in CoreDB.

Every function expects the caller to hold the transaction (``with coredb.CoreDB() as db:``).

    mid = addLibraryMaterial(db, spec)                    # nonmixture (fluid or solid)
    mid = addLibrarySpecies(db, [spec1, spec2], 'Mix')    # new mixture with these species
    mid = addLibraryMaterial(db, spec, mixtureID=mid0)    # one more specie of a mixture
    readOrigin(db, mid); markModified(db, mid)
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from foamflow.base.material import case_library
from foamflow.base.material.database import materialsBase
from foamflow.base.material.material import (
    DensitySpecification, MaterialType, Phase, SpecificHeatSpecification)
from foamflow.coredb import material_schema
from foamflow.coredb.material_db import MaterialDB, _newID, _newName, _rootElement

NS = 'https://foamflow.org'
ORIGIN_KEYS = ('id', 'source', 'version', 'sha256', 'grade', 'fraction', 'window', 'models', 'references')


def _first(choice, default):
    """A positive constant for a leaf: the fitted constant, else the default."""
    try:
        if choice is not None and choice.result is not None and choice.form == 'const':
            v = float(choice.result.coeffs[0])
            return v if v > 0 else default
    except (TypeError, ValueError, IndexError, KeyError):
        pass
    return default


def _base(spec) -> dict:
    base = dict(materialsBase.getMixture())
    base.update(spec.base)
    base['phase'] = spec.phase
    if spec.W:
        base['molecularWeight'] = spec.W
    base['density'] = _first(spec.density, 1.0)
    base['specificHeat'] = _first(spec.Cp, 1000.0)
    base['viscosity'] = _first(spec.mu, 1e-5)
    base['thermalConductivity'] = _first(spec.kappa, 0.03)
    base['sutherlandCoefficient'] = 0
    base['sutherlandTemperature'] = 0
    if getattr(spec, 'tables', None) is not None:      # a Table set: the stand-in constants are the window-centre values
        base.update({k: spec.base[k] for k in ('density', 'specificHeat', 'viscosity', 'thermalConductivity') if k in spec.base})
    return base


def _store(db, xpath, spec):
    phase = Phase(spec.phase)
    if getattr(spec, 'tables', None) is not None:
        _storeTables(db, xpath, spec)
        return
    if spec.density is not None:
        if spec.density.form == 'perfectGas':
            db.setValue(xpath + '/density/specification', DensitySpecification.PERFECT_GAS.value)
        elif spec.density.result is not None:
            case_library.applyFit(db, xpath, 'rho', spec.density.result, phase=phase)
    if spec.Cp is not None and spec.Cp.result is not None:
        case_library.applyFit(db, xpath, 'Cp', spec.Cp.result, phase=phase)
    # kappa before mu so that a polynomial transport has both coefficient sets when mu is applied
    if spec.kappa is not None and spec.kappa.result is not None:
        case_library.applyFit(db, xpath, 'kappa', spec.kappa.result, phase=phase)
    if spec.mu is not None and spec.mu.result is not None:
        case_library.applyFit(db, xpath, 'mu', spec.mu.result, phase=phase)
    if spec.Pr and spec.mu is not None and spec.mu.form == 'sutherland':
        db.setValue(xpath + '/transport/sutherland/prandtlNumber', f'{spec.Pr:.6g}')


def originXML(origin: dict, modified: bool = False) -> str:
    kids = ''.join(f'<{k}>{escape(str(origin[k]))}</{k}>' for k in ORIGIN_KEYS if origin.get(k) not in (None, ''))
    kids += f'<modified>{"true" if modified else "false"}</modified>'
    return f'<libraryOrigin xmlns="{NS}">{kids}</libraryOrigin>'


def _finish(db, xpath, spec):
    if spec.elements:
        if db.exists(xpath + '/elements'):
            db.setValue(xpath + '/elements', spec.elements)
        else:
            db.addElementFromString(xpath, f'<elements xmlns="{NS}">{escape(spec.elements)}</elements>')
    if spec.origin:
        db.addElementFromString(xpath, originXML(spec.origin))
    if getattr(spec, 'liquid', None):
        _storeLiquid(db, xpath, spec)
    if getattr(spec, 'phase_change', None) is not None:
        _storePhaseChange(db, xpath, spec)


def _storePhaseChange(db, xpath, spec):
    """The entry's solid/liquid block (PCM plan 5.3) as the material's <phaseChange>; a block the schema
    rejects is left out and reported."""
    from foamflow.base.material.library import phase_change as PC
    from foamflow.coredb import material_phase_change as mpc
    try:
        mpc.writeSolidLiquidAt(db, xpath, spec.phase_change)
    except PC.PhaseChangeError as exc:
        spec.warnings.append(f'The solid/liquid phase-change block was not stored: {exc}')


def _storeLiquid(db, xpath, spec):
    """<liquidProperties> from the library's liquidProperties model (ml-wliq). Functions marked
    invalid are refused (the add goes on without the element and says so in the warnings)."""
    from foamflow.openfoam.constant import liquid_properties as lp
    raw, load = spec.liquid
    try:
        res = lp.libraryLiquidSpecs(raw, load)
        element = lp.liquidPropertiesElement(res['specs'], Zc=res['Zc'], dipm=res['dipm'], delta=res['delta'])
    except (ValueError, KeyError) as exc:
        spec.warnings.append(f'The library liquid-properties set was not stored: {exc}')
        return
    if db.exists(xpath + '/liquidProperties'):
        db.replaceElement(xpath + '/liquidProperties', element)
    else:
        db.addElement(xpath, element)


def _storeSpecie(db, xpath, spec):
    case_library.applyFit(db, xpath, 'Cp', spec.Cp.result, phase=Phase.GAS)
    db.setValue(xpath + '/specificHeat/specification', SpecificHeatSpecification.JANAF.value)
    hf = spec.base.get('standardStateEnthalpy')
    if hf:
        db.setValue(xpath + '/standardStateEnthalpy', f'{float(hf):.9g}')


def addLibraryMaterial(db, spec, mixtureID: str | None = None) -> str:
    """Add ``spec`` (a nonmixture, or a specie of ``mixtureID`` for a species spec). Returns the id."""
    mid = _newID(db)
    name = _newName(db, spec.name)
    if spec.mtype == 'specie':
        if mixtureID is None:
            raise ValueError('a specie needs a mixture: use addLibrarySpecies')
        mixture = db.getElement(MaterialDB.getXPath(mixtureID))
        base = _base(spec)
        base['janafOld'] = {}
        element = material_schema.newLibraryElement(
            mid, name, base, MaterialType.SPECIE, mixtureID,
            material_schema.MaterialSchema.defaultsToInherit(mixture))
    else:
        element = material_schema.newLibraryElement(mid, name, _base(spec), MaterialType.NONMIXTURE)
    _rootElement().append(element)
    xpath = MaterialDB.getXPath(mid)
    db.setValue(xpath + '/name', name)
    if spec.mtype == 'specie':
        _storeSpecie(db, xpath, spec)
        for observer in MaterialDB._observers:
            observer.specieAdded(db, mid, mixtureID)
        db.increaseConfigCount()
    else:
        _store(db, xpath, spec)
    _finish(db, xpath, spec)
    return mid


def addLibrarySpecies(db, specs: list, mixtureName: str = 'Mixture') -> str:
    """A new gas mixture holding ``specs`` (species specs, first is primary). Returns the mixture id."""
    if not specs:
        raise ValueError('no species')
    mixture_base = dict(materialsBase.getMixture())
    mixture_base['phase'] = 'gas'
    mid = _newID(db)
    _rootElement().append(
        material_schema.newLibraryElement(mid, _newName(db, mixtureName), mixture_base, MaterialType.MIXTURE))
    primary = None
    for s in specs:
        sid = addLibraryMaterial(db, s, mixtureID=mid)
        primary = primary or sid
    db.setValue(MaterialDB.getXPath(mid) + '/mixture/primarySpecie', primary)
    db.increaseConfigCount()
    return mid


# ------------------------------------------------------------------------- origin read / modified

def readOrigin(db, mid: str) -> dict | None:
    return case_library.readLibraryOrigin(db, MaterialDB.getXPath(mid))


def markModified(db, mid: str) -> bool:
    """Set ``libraryOrigin/modified`` to true; True if the material has an origin and it changed.
    The caller holds ``with coredb.CoreDB() as db:``."""
    xpath = MaterialDB.getXPath(mid) + '/libraryOrigin'
    try:
        if not db.exists(xpath):
            return False
        if db.exists(xpath + '/modified'):
            if db.getValue(xpath + '/modified').strip().lower() == 'true':
                return False
            db.setValue(xpath + '/modified', 'true')
        else:
            db.addElementFromString(xpath, f'<modified xmlns="{NS}">true</modified>')
        return True
    except LookupError:
        return False


def _storeTables(db, xpath, spec):
    """The Table set (ml-forms): density, specific heat and transport are all `table`, the tables go into
    the material's <tabulated> element (v13 builds rhoTabulated, hTabulated and tabulated only together)."""
    from foamflow.base.material import tabulated
    from foamflow.base.material.material import TransportSpecification
    db.setValue(xpath + '/density/specification', DensitySpecification.TABLE.value)
    db.setValue(xpath + '/specificHeat/specification', SpecificHeatSpecification.TABLE.value)
    db.setValue(xpath + '/transport/specification', TransportSpecification.TABLE.value)
    tabulated.store(db, xpath, spec.tables)

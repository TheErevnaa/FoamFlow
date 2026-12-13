#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D9 GAP-V03-2: an adsorbing wall (v13 adsorptionMassFraction).

src/specieTransfer/derivedFvPatchFields/adsorptionMassFraction/
adsorptionMassFractionFvPatchScalarField.H:27-60: each specie gets its own
transfer coefficient c (0 = not adsorbed) and the driving property, and the wall
must also carry specieTransferVelocity on U and specieTransferTemperature on T.
c defaults to 0 and `property` is read only when c is non-zero
(specieTransferMassFractionFvPatchScalarField.C:79-85). The conditions look up
the single-phase fluid thermophysical transport model (C:195), so a
multiphase region never gets them.

Stored under ``<boundary>/adsorption``: ``property`` and one
``specie[mid]/c`` row per specie. The element present = the wall adsorbs.
"""
from __future__ import annotations

PROPERTIES = ('massFraction', 'moleFraction', 'molarConcentration', 'partialPressure')
ELEMENT = '/adsorption'


def offered(bcid) -> bool:
    """Single-phase multicomponent region only."""
    from foamflow.openfoam.boundary_conditions import gbcs_thermal
    try:
        from foamflow.coredb.boundary_db import BoundaryDB; from foamflow.coredb.region_db import RegionDB  # noqa: E702
        if RegionDB.isMultiphaseRegion(BoundaryDB.getBoundaryRegion(bcid)):
            return False
    except Exception:
        return False
    return gbcs_thermal.region_has_species(bcid)


def _bcid(db, xpath):
    from foamflow.openfoam.boundary_conditions import gbcs_thermal
    return gbcs_thermal._bcid(xpath, db)


def is_on(db, xpath) -> bool:
    try:
        if not db.exists(xpath + ELEMENT):
            return False
    except (LookupError, ValueError):
        return False
    from foamflow.openfoam.boundary_conditions import gbcs_thermal
    if gbcs_thermal.membrane(db, xpath) is not None:  # a membrane wall stays a membrane
        return False
    bcid = _bcid(db, xpath)
    return bcid is not None and offered(bcid)


def property_of(db, xpath) -> str:
    p = xpath + ELEMENT + '/property'
    try:
        v = db.getValue(p) if db.exists(p) else ''
    except (LookupError, ValueError):
        v = ''
    return v if v in PROPERTIES else 'massFraction'


def coefficient(db, xpath, specie_mid) -> str:
    p = f'{xpath}{ELEMENT}/specie[mid="{specie_mid}"]/c'
    try:
        return db.getValue(p) if db.exists(p) else '0'
    except (LookupError, ValueError):
        return '0'


def specie_bc(db, xpath, specie_mid, value='$internalField'):
    """The adsorptionMassFraction entry of one specie, or None."""
    if not is_on(db, xpath):
        return None
    c = coefficient(db, xpath, specie_mid)
    data = {'type': 'adsorptionMassFraction'}
    if float(c) != 0.0:
        data['property'] = property_of(db, xpath)
        data['c'] = c
    data['value'] = value
    return data


def velocity_bc(db, xpath):
    if not is_on(db, xpath):
        return None
    return {'type': 'specieTransferVelocity', 'value': '$internalField'}


def temperature_bc(db, xpath):
    if not is_on(db, xpath):
        return None
    return {'type': 'specieTransferTemperature', 'value': '$internalField'}


def write(db, xpath, on: bool, prop: str, coefficients: dict):
    """Save the block. ``db`` is an open CoreDB transaction."""
    path = xpath + ELEMENT
    if not on:
        if db.exists(path):
            db.removeElement(path)
        return
    rows = ''.join(f'<specie><mid>{mid}</mid><c>{c}</c></specie>' for mid, c in coefficients.items())
    text = f'<adsorption xmlns="https://foamflow.org"><property>{prop}</property>{rows}</adsorption>'
    if db.exists(path):
        db.removeElement(path)
    db.addElementFromString(xpath, text)


# ------------------------------------------------------- RX1-002 (T8-S9; module tail)
# v13 specieTransferMassFraction::updateCoeffs
# (src/specieTransfer/derivedFvPatchFields/specieTransferMassFraction/
# specieTransferMassFractionFvPatchScalarField.C:217)
#     refGrad() = phip*(*this - phiYp/uPhip)/ADEffp;
# uPhip is specieTransferVelocity::phip(), the sum of every specie's phiYp on the
# face (specieTransferVelocityFvPatchVectorField.C:85-97). adsorptionMassFraction
# gives phiYp = magSf/(1/c + k/(D delta))*k*Yc (adsorptionMassFraction C:142):
# zero for a specie with c = 0 and for a specie whose cell value Yc is zero. When
# no specie with c != 0 is present at a wall face, uPhip = 0 and the division is
# 0/0: sigFpe in the first steps (RX1 rx1_species_bc-0007/0012/0024/0031/0032).
# The same happens a few steps in when the adsorbed specie is in the initial
# field but no inflow brings any (measured: RX1 directed case ADS_y02, O2 0.2
# internal and 0 at the inlet, sigFpe at step 3; 0.2 at both runs).
# One decision, read by the wall operation at save (commands/boundary/
# adsorption.py) and by generation as its backstop (case_generator.py).

# The boundary types whose specie entry carries the stored inflow value
# (boundary_conditions/specie.py: fixedValue, inletOutlet or freeStream).
_INFLOW_TYPES = ('velocityInlet', 'flowRateInlet', 'pressureInlet', 'plenum', 'intakeFan', 'ablInlet',
                 'openChannelInlet', 'supersonicInflow', 'wave',
                 'freeStream', 'supersonicFreestream')


def _number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None          # an expression or a name: not provably zero


def _present(values) -> bool:
    """Some value is not provably zero."""
    return any(_number(v) is None or _number(v) != 0.0 for v in values)


def absent_refusal(db, xpath, coefficients=None):
    """The reason this adsorbing wall would divide 0/0 in v13, or None.

    ``coefficients`` -- ``{specie mid: c text}`` about to be saved; None reads
    the stored ones. Only a wall that is (or is being saved) on is judged."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    bcid = _bcid(db, xpath)
    if bcid is None:
        return None
    try:
        rname = BoundaryDB.getBoundaryRegion(str(bcid))
        mixture = RegionDB.getMaterial(rname)
        species = {str(m): n for m, n in MaterialDB.getSpecies(mixture).items()}
    except (LookupError, ValueError, TypeError, AttributeError):
        return None
    if coefficients is None:
        coefficients = {mid: coefficient(db, xpath, mid) for mid in species}
    adsorbing = [mid for mid, c in coefficients.items() if mid in species and _number(c) != 0.0]
    wall = db.getValue(xpath + '/name') if db.exists(xpath + '/name') else str(bcid)
    if not adsorbing:
        return (f'The adsorbing wall "{wall}" gives every specie c = 0, so nothing is transferred and v13 '
                f'divides by the zero total transfer flux (specieTransferMassFractionFvPatchScalarField.C:217): '
                f'the run stops with a floating-point exception. Give c > 0 to the specie the wall adsorbs, '
                f'or switch the adsorbing wall off.')
    names = ', '.join(species[m] for m in adsorbing)
    region = f'/regions/region[name="{rname}"]'
    init = region + '/initialization'

    def initial(mid):
        tail = f'/species/mixture[mid="{mixture}"]/specie[mid="{mid}"]/value'
        return (db.getList(init + '/initialValues' + tail)
                + db.getList(init + '/advanced/sections/section' + tail))

    if not any(_present(initial(mid)) for mid in adsorbing):
        return (f'The adsorbing wall "{wall}" adsorbs {names}, and its mass fraction is zero in the whole initial '
                f'field. With nothing to adsorb the total transfer flux is zero and v13 divides by it '
                f'(specieTransferMassFractionFvPatchScalarField.C:217): the run stops with a floating-point '
                f'exception. Give {names} a non-zero initial mass fraction (Initialization), or give c > 0 to a '
                f'specie that is present, or switch the adsorbing wall off.')
    inflow = [(bc, name) for bc, name, type_ in db.getBoundaryConditions(rname) if type_ in _INFLOW_TYPES]
    if inflow and not any(
            _present([db.getValue(BoundaryDB.getXPath(bc) + f'/species/mixture[mid="{mixture}"]/specie[mid="{mid}"]/value')
                      for bc, _n in inflow
                      if db.exists(BoundaryDB.getXPath(bc) + f'/species/mixture[mid="{mixture}"]/specie[mid="{mid}"]/value')])
            for mid in adsorbing):
        return (f'The adsorbing wall "{wall}" adsorbs {names}, and no inflow boundary '
                f'({", ".join(n for _b, n in inflow)}) brings any. The wall cells are emptied within a few steps, '
                f'the total transfer flux becomes zero and v13 divides by it '
                f'(specieTransferMassFractionFvPatchScalarField.C:217): the run stops with a floating-point '
                f'exception. Give {names} a non-zero mass fraction at an inflow boundary, or switch the adsorbing '
                f'wall off.')
    return None

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""R2-fix5 GBCS: optional per-boundary thermal options v13 reads and FoamFlow did not write.

All options live in the optional `<boundary>/thermalExtras` group (XSD `thermalExtrasType`).
Every leaf is absent by default and an absent leaf (or a leaf at the v13 default)
writes nothing, so default output is byte-identical.

v13 sources (relative to /opt/openfoam13):
  externalTemperature  src/ThermophysicalTransportModels/coupledThermophysicalTransportModels/
                       externalTemperature/externalTemperatureFvPatchScalarField.C:105-177
                       (Q, q, h+Ta, relaxation default 1, qr, qrRelaxation default 1)
  coupledTemperature   .../coupledTemperature/coupledTemperatureFvPatchScalarField.C:172-185 (qs, Qs)
  multiphaseExternalTemperature  applications/modules/multiphaseEuler/thermophysicalTransportModels/
                       derivedFvPatchFields/multiphaseExternalTemperature/...FvPatchScalarField.H:81
  multiphaseCoupledTemperature   .../multiphaseCoupledTemperature/...FvPatchScalarField.H:97
  specieTransferTemperature      src/specieTransfer/derivedFvPatchFields/specieTransferTemperature/
                       specieTransferTemperatureFvPatchScalarField.H:93
  semiPermeableBaffleMassFraction  tutorials multicomponentFluid/membrane/0/{O2,N2,...}
"""

import logging

_log = logging.getLogger(__name__)

EXTRAS = '/thermalExtras/'


def opt(db, xpath, leaf, default=None):
    """Value of an optional thermalExtras leaf, or `default` when absent/empty."""
    if not xpath:
        return default
    p = xpath + EXTRAS + leaf
    try:
        if db.exists(p):
            v = db.getValue(p)
            if v is not None and str(v).strip() != '':
                return v
    except (LookupError, ValueError):
        pass
    return default


def flag(db, xpath, leaf):
    return str(opt(db, xpath, leaf, 'false')).lower() == 'true'


def _num(v):
    return float(v)


def apply_external(data, db, xpath):
    """MA-035 / BFS-004: extra externalTemperature entries, in place; returns the
    (possibly renamed) type via data['type']."""
    relax = opt(db, xpath, 'externalRelaxation')
    if relax is not None and _num(relax) != 1.0:
        data['relaxation'] = _num(relax)
    power = opt(db, xpath, 'heatPower')
    if power is not None:
        # Q is the total power [W]; v13 accepts Q and q together and sums them
        # (externalTemperatureFvPatchScalarField.C:105-118, haveQ_/haveq_), so a q
        # the user already set is kept.
        data['Q'] = ('constant', _num(power))
    dur = opt(db, xpath, 'heatFluxRampDuration')
    if dur is not None and _num(dur) > 0 and 'q' in data and isinstance(data['q'], tuple):
        # wallBoilingIATE T.liquid: q { type scale; value ..; scale { type linearRamp; start; duration } }
        data['q'] = {
            'type': 'scale',
            'value': data['q'][1],
            'scale': {'type': 'linearRamp',
                      'start': _num(opt(db, xpath, 'heatFluxRampStart', '0')),
                      'duration': _num(dur)},
        }
    qr = opt(db, xpath, 'externalQr')
    if qr is not None:
        _requireQrField(db, xpath, qr)  # FA-RC2-9
        data['qr'] = qr
        qrr = opt(db, xpath, 'externalQrRelaxation')
        if qrr is not None and _num(qrr) != 1.0:
            data['qrRelaxation'] = _num(qrr)
    if flag(db, xpath, 'multiphaseTemperature') and multiphase_euler(_region_of(db, xpath)):  # FA-RF3-2
        data['type'] = 'multiphaseExternalTemperature'
    return data


def _requireQrField(db, xpath, name):
    """FA-RC2-9: externalTemperature looks the named field up on the patch
    (externalTemperatureFvPatchScalarField.C:364, lookupPatchField), fatal when
    nothing registers it. Only P1, fvDOM and viewFactor register qr in a fluid
    region (P1.C:69, fvDOM.C:242, viewFactor.C:272)."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    try:
        rname = db.getValue(xpath + '/../../name')
        solid = RegionDB.getRegionProperties(rname).isSolid()
    except (LookupError, ValueError, AttributeError):
        rname, solid = '', False
    if name == 'qr' and not solid and ModelsDB.getRadiationModel().value in ('p1', 'fvdom', 'viewfactor'):
        return
    try:
        bname = db.getValue(xpath + '/name')
    except (LookupError, ValueError):
        bname = xpath
    raise ValueError(
        f'Boundary "{bname}": the radiative flux field "{name}" in its advanced thermal options '
        f'is not created in this case; only the P1, fvDOM and viewFactor radiation models create '
        f'"qr" in a fluid region. Clear the field or choose one of those models.')


def apply_coupled(data, db, xpath):
    """MA-042 / BFS-003: extra coupledTemperature entries, in place."""
    qs = opt(db, xpath, 'coupledQs')
    Qs = opt(db, xpath, 'coupledQ')
    # v13 coupledTemperatureFvPatchScalarField.C:172-185: qs is a scalarField read
    # with uniform/nonuniform, Qs a bare scalar (lookup<scalar>); giving both is
    # fatal, so qs wins and Qs is dropped with a warning.
    if qs is not None:
        data['qs'] = ('uniform', _num(qs))
    if Qs is not None:
        if qs is not None:
            _log.warning('coupledTemperature: qs and Qs both set; v13 rejects both, '
                         'writing qs only')
        else:
            data['Qs'] = _num(Qs)
    if flag(db, xpath, 'multiphaseTemperature') and multiphase_euler(_region_of(db, xpath)):  # FA-RF3-2
        data['type'] = 'multiphaseCoupledTemperature'
    return data


def membrane(db, xpath):
    """BFS-010 / BFS-011: the semi-permeable membrane group, or None."""
    if membrane_partner(db, xpath) is None:  # FA-RF3-5: multicomponent region + a paired wall
        # RV-BC-4: the partner wall of a membrane carries the same transfer BCs (c, property)
        # (tutorials/multicomponentFluid/membrane/0/{U,T,CH4.orig}: both membraneSleeve/Pipe)
        owner = membrane_owner(db, xpath)
        if owner is None:
            return None
        from foamflow.coredb.boundary_db import BoundaryDB
        xpath = BoundaryDB.getXPath(owner)
    return {
        # FA-RF-004: semiPermeableBaffleMassFraction reads c and property only
        'c': _num(opt(db, xpath, 'membraneC', '1')),
        'property': opt(db, xpath, 'membraneProperty', 'massFraction'),
    }


def membrane_temperature(db, xpath, value):
    m = membrane(db, xpath)
    if m is None:
        return None
    return {'type': 'specieTransferTemperature', 'value': value}


def membrane_specie(db, xpath, value):
    m = membrane(db, xpath)
    if m is None:
        return None
    return {
        'type': 'semiPermeableBaffleMassFraction',
        # FA-RF-004: no neighbourPatch (the patch's mappedPatchBase supplies the other side)
        'c': m['c'],
        'property': m['property'],
        'value': value,
    }


def apply_solid_radiation(data, db, xpath):
    """MA-004 / MA-039: emissivityMode solidRadiation on a coupled radiation wall.

    radiationCoupledBase.C:43-49,88: the emissivity then comes from the
    neighbouring solid's radiation model, so no `emissivity` entry is written.
    FA-RC2-8: only on a coupled wall; radiationCoupledBase.C:120-124 resolves the
    neighbour through the patch's mapper, fatal on any other patch."""
    if flag(db, xpath, 'solidRadiationEmissivity') and _isCoupledWall(db, xpath):
        data['emissivityMode'] = 'solidRadiation'
        data.pop('emissivity', None)
    return data


def _isCoupledWall(db, xpath):
    try:
        ptype = db.getValue(xpath + '/physicalType')
    except (LookupError, ValueError):
        return False
    if ptype == 'thermoCoupledWall':
        return True
    if ptype == 'interface':
        try:
            return db.getValue(xpath + '/interface/mode') == 'regionInterface'
        except (LookupError, ValueError):
            return False
    return False


def apply_freestream_pressure(data, db, xpath):
    """MA-044: freestreamPressure `supersonic` Switch (freestreamPressureFvPatchScalarField.C:44)."""
    if flag(db, xpath, 'freestreamSupersonic'):
        data['supersonic'] = 'true'
    return data


def multiphase_euler(rname=None) -> bool:
    """FA-RF3-2 / FA-RF3-3: multiphaseExternal/CoupledTemperature and
    alphatBoilingWallFunction live in the multiphaseEuler module's libraries only
    (applications/modules/multiphaseEuler/thermophysicalTransportModels/derivedFvPatchFields)."""
    try:
        from foamflow.coredb.models_db import ModelsDB; from foamflow.coredb.region_db import RegionDB
        return ModelsDB.anyEulerEulerRegion() if rname is None else RegionDB.isEulerEulerRegion(rname)
    except Exception:
        return False


def region_has_species(bcid) -> bool:
    """FA-RF3-5: specieTransfer* and semiPermeableBaffleMassFraction need multicomponent
    thermo (src/specieTransfer); a single-specie region has no Yi to transfer."""
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        return bool(MaterialDB.getSpecies(RegionDB.getMaterial(BoundaryDB.getBoundaryRegion(bcid))))
    except Exception:
        return False


def _bcid(xpath, db=None):
    import re
    m = re.search(r'@bcid="(\d+)"', xpath or '')
    if m:
        return int(m.group(1))
    try:  # a [name=...] address (polyMesh/boundary writer)
        return int(db.getAttribute(xpath, 'bcid')) if db is not None else None
    except Exception:
        return None


def membrane_partner(db, xpath):
    """FA-RF3-5: bcid of the wall a membrane patch is paired with, or None.

    v13 semiPermeableBaffleMassFraction / specieTransfer* map to the other side of
    the baffle (semiPermeableBaffleMassFractionFvPatchScalarField.C, mappedPatchBase);
    multicomponentFluid/membrane/system/createBafflesDict writes two mappedWall
    patches naming each other. Without a multicomponent region or a named wall of
    the same region the membrane is not written."""
    if not flag(db, xpath, 'membraneEnabled'):
        return None
    bcid = _bcid(xpath, db)
    if bcid is None or not region_has_species(bcid):
        return None
    name = str(opt(db, xpath, 'membraneNeighbourPatch', '')).strip()
    if not name:
        return None
    from foamflow.coredb.boundary_db import BoundaryDB
    region = BoundaryDB.getBoundaryRegion(bcid)
    for other, bname, _type in db.getBoundaryConditions(region):
        if bname == name and int(other) != bcid:
            return int(other)
    return None


def membrane_velocity(db, xpath):
    """FA-RF3-5: U on a membrane patch (multicomponentFluid/membrane/0/U).
    specieTransferVelocity carries the transferred mass flux."""
    if membrane(db, xpath) is None:
        return None
    return {'type': 'specieTransferVelocity', 'value': '$internalField'}


def membrane_owner(db, xpath):
    """RV-BC-4: bcid of the membrane wall that names this wall as its partner, or None.
    multicomponentFluid/membrane/0/{U,T,CH4.orig} put specieTransferVelocity,
    specieTransferTemperature and semiPermeableBaffleMassFraction on both patches of the pair;
    the transfer leaving one side enters the other (semiPermeableBaffleMassFraction
    FvPatchScalarField.C:94-110 maps the neighbour cells through mappedFvPatchBaseBase)."""
    me = _bcid(xpath, db)
    if me is None:
        return None
    from foamflow.coredb.boundary_db import BoundaryDB
    try:
        region = BoundaryDB.getBoundaryRegion(me)
    except Exception:
        return None
    for other, _name, _type in db.getBoundaryConditions(region):
        if int(other) != me and membrane_partner(db, BoundaryDB.getXPath(other)) == me:
            return int(other)
    return None



def _region_of(db, xpath):
    """MRMP: the region a boundary xpath belongs to (`<region>/boundaryConditions/<bc>`), None if unknown."""
    try:
        return db.getValue(xpath + '/../../name')
    except Exception:  # noqa: BLE001 - not a region boundary: judge the case
        return None

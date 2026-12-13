"""Case-state predicates for wall velocity conditions v13 only accepts conditionally.

One source for the wall dialog (which disables the option and says why), the
U writer (which refuses to emit it) and CaseGenerator._validate (which reports
it before any file is written). FF-P006 b9-9.

Each predicate returns ``(available, reason)``; ``reason`` is '' when available.
"""

from PySide6.QtCore import QCoreApplication

SHOCK_FLUID_MODULE = 'shockFluid'


def _tr(text: str) -> str:
    return QCoreApplication.translate('WallBcAvailability', text)


def maxwellSlipAvailable(rname=None) -> tuple[bool, str]:
    """maxwellSlipU (and smoluchowskiJumpT) are compiled into libshockFluid only
    (applications/modules/shockFluid/Make/files); any other solver module aborts
    with "Unknown patchField type maxwellSlipU"."""
    from foamflow.openfoam.solver import findSolver
    try:
        module = findSolver(rname).solver_module
    except Exception:
        module = None
    if module == SHOCK_FLUID_MODULE:
        return True, ''
    return False, _tr(
        'Maxwell slip (maxwellSlipU) exists only in the shockFluid solver library; '
        'the current case selects {0}. Enable a density-based compressible solver '
        'to use it.').format(module or 'no solver')


def regionIsInviscid(rname: str, db=None) -> bool:
    """True when v13 shockFluid runs the region inviscid.

    shockFluid.C sets ``inviscid = !(max(thermo.mu()) > 0)`` and then builds
    no momentum or thermophysical transport model -- whatever the momentum
    transport dictionary says. The Inviscid model writes mu 0
    (thermophysical_properties._mixtureTransport), and so does a laminar or
    turbulent case whose material viscosity is 0: constant mu 0, Sutherland
    As 0, or an all-zero mu polynomial (FF-P006 b10-8)."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    from foamflow.base.material.material import TransportSpecification
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    if db is None:
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = CoreDBReader()
    if TurbulenceModelsDB.getModel(db) == TurbulenceModel.INVISCID:
        return True
    try:
        path = MaterialDB.getXPath(db.getValue(RegionDB.getXPath(rname) + '/material'))
        spec = db.getValue(path + '/transport/specification')
        if spec == TransportSpecification.CONSTANT.value:
            return float(db.getValue(path + '/transport/viscosity')) == 0.0
        if spec == TransportSpecification.SUTHERLAND.value:
            return float(db.getValue(path + '/transport/sutherland/coefficient')) == 0.0
        if spec == TransportSpecification.POLYNOMIAL.value:
            return all(float(c) == 0.0
                       for c in db.getValue(path + '/transport/polynomial/viscosity').split())
    except (LookupError, TypeError, ValueError, AttributeError):
        pass
    return False


def mrfZoneCount(rname: str, db=None) -> int:
    from foamflow.coredb.cell_zone_db import ZoneType
    if db is None:
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = CoreDBReader()
    return len(db.getCellZonesByType(rname, ZoneType.MRF.value))


def mrfZoneNames(rname: str, db=None) -> list[str]:
    """Names of the region's MRF cell zones, in database order."""
    from foamflow.coredb.cell_zone_db import CellZoneDB, ZoneType
    if db is None:
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = CoreDBReader()
    return [db.getValue(CellZoneDB.getXPath(czid) + '/name')
            for czid in db.getCellZonesByType(rname, ZoneType.MRF.value)]


def mrfZoneKeyword(zoneName: str) -> str:
    """The MRFProperties entry name MRF_properties.py writes for a zone, which
    is the MRFZone's name() that v13 MRFPatchField::MRFzone matches
    MRFZoneName against (MRFZoneList.C: new MRFZone(iter().keyword(), ...))."""
    from foamflow.coredb.region_db import CELL_ZONE_NAME_FOR_REGION
    return 'MRFCellZone_' + ('all' if zoneName == CELL_ZONE_NAME_FOR_REGION else zoneName)


def mrfNoSlipAvailable(rname: str, db=None) -> tuple[bool, str]:
    """MRFnoSlip needs an MRF zone in the region; v13 MRFPatchField::MRFzone
    stops with "There are no MRF zones" otherwise. With two or more zones the
    wall must also name one (mrfNoSlipZoneName)."""
    count = mrfZoneCount(rname, db)
    if count >= 1:
        return True, ''
    return False, _tr(
        'MRF no-slip needs an MRF cell zone in this region; none is defined '
        '(OpenFOAM stops with "There are no MRF zones").')


def wallMrfZone(db, bcXpath: str) -> str:
    """The wall's saved MRF zone (schema v63 movingWall/mrfZone); '' when the
    leaf is empty or absent (a project not yet migrated)."""
    try:
        return (db.getValue(bcXpath + '/wall/velocity/wallMotion/movingWall/mrfZone') or '').strip()
    except Exception:  # absent leaf: lxml/KeyError/LookupError depending on the reader
        return ''


def mrfNoSlipZoneName(rname: str, zoneName: str, db=None) -> tuple[str | None, str]:
    """(MRFZoneName to write or None, reason). None with an empty reason means
    write no MRFZoneName (one zone: v13 takes it); None with a reason means the
    wall cannot be written. With two or more zones v13 needs MRFZoneName
    ("MRFZoneName not specified"), and it must be an existing zone ("Cannot
    find MRF zone")."""
    count = mrfZoneCount(rname, db)
    if count == 0:
        return None, mrfNoSlipAvailable(rname, db)[1]
    if count == 1:
        return None, ''
    zoneName = (zoneName or '').strip()
    if not zoneName:
        return None, _tr(
            'This region has {0} MRF cell zones; choose the one this MRF no-slip wall '
            'belongs to (OpenFOAM stops with "MRFZoneName not specified").').format(count)
    if zoneName in mrfZoneNames(rname, db):
        return mrfZoneKeyword(zoneName), ''
    return None, _tr(
        'MRF no-slip wall names MRF cell zone "{0}", which is not an MRF zone of this '
        'region (OpenFOAM stops with "Cannot find MRF zone").').format(zoneName)


def cellZoneNames(rname: str, db=None) -> list[str]:
    """Names of every cell zone of the region (MRF or not), in database order;
    [] when the reader cannot list them."""
    if db is None:
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = CoreDBReader()
    try:
        return [name for _czid, name in db.getCellZones(rname)]
    except (AttributeError, LookupError, TypeError):
        return []


def mrfNoSlipFrameError(rname: str, zoneName: str, db=None) -> str:
    """Generate-time check of an MRF no-slip wall (GG-357).

    The wall dialog saves "Stationary in MRF Frame" with a warning whatever the
    cell zones are, so the setup order does not matter; the case generator and
    the U writer re-check here. '' when v13 can resolve the wall's MRF zone
    (MRFPatchField::MRFzone); otherwise the reason, naming the zone."""
    zoneName = (zoneName or '').strip()
    count = mrfZoneCount(rname, db)
    if zoneName and zoneName in cellZoneNames(rname, db) and (
            count == 0 or zoneName not in mrfZoneNames(rname, db)):
        return _tr(
            'it is stationary in the frame of cell zone "{0}", which is not an MRF zone. '
            'Set cell zone "{0}" to MRF on the Cell Zone Conditions page (OpenFOAM stops with '
            '"{1}").').format(
                zoneName, 'There are no MRF zones' if count == 0 else 'Cannot find MRF zone')
    if count == 0:
        return _tr(
            'it is stationary in an MRF frame{0}, but no cell zone of the region is MRF '
            '(OpenFOAM stops with "There are no MRF zones"). Set the rotating cell zone to MRF '
            'on the Cell Zone Conditions page.').format(
                ' (cell zone "{0}")'.format(zoneName) if zoneName else '')
    return mrfNoSlipZoneName(rname, zoneName if count > 1 else '', db)[1]


# T8-S7 RX1-004 (2026-11-23), at the tail (FF-H712). OpenFOAM 13 MRFZone::checkMRFBCs
# (MRFZone.C:137-158) stops a transient case (U.nOldTimes() > 0) whose U field has no MRF patch
# condition (MRFnoSlip / MRFslip, both MRFPatchField) while an MRF zone exists: "Field U does not
# provide any MRF specific boundary conditions for MRF region". A steady case is not checked. One
# rule for the generation (CellZoneConditionsValidator.validate_config, its tail) and any caller.
MRF_TRANSIENT_NEEDS_MRF_WALL = (
    'Region "{0}": a transient case with an MRF cell zone needs at least one wall whose velocity is MRF '
    'no-slip (or MRF slip): OpenFOAM 13 stops with "Field U does not provide any MRF specific boundary '
    'conditions" otherwise (MRFZone.C:137-158; a steady case is not checked). Set the walls that rotate '
    'with the zone to Moving Wall, MRF no-slip in the Wall dialog, or run the case steady.')


def mrfWallRequiredError(rname: str, db=None) -> str:
    """The refusal for a transient region with an MRF zone and no MRF wall velocity ('' = fine)."""
    if db is None:
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = CoreDBReader()
    if mrfZoneCount(rname, db) == 0:
        return ''
    from foamflow.coredb.general_db import GeneralDB
    if not GeneralDB.isTimeTransient():
        return ''
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    for bcid, _name in BoundaryDB.getBoundaryConditionsByType(BoundaryType.WALL, rname or None):
        xpath = BoundaryDB.getXPath(bcid)
        try:
            if (db.getValue(xpath + '/wall/velocity/wallMotion/type') != 'stationaryWall'
                    and db.getValue(xpath + '/wall/velocity/wallMotion/movingWall/motion') == 'mrfNoSlip'):
                return ''
        except Exception:
            continue
    # GW.7 gc (2026-12-10): v13 checkMRFBCs passes as soon as ANY patch of U is an MRFPatchField
    # (MRFZone.C:144-149 `if (isA<MRFPatchField>(Ubf[patchi]))`), on any patch type: MRFnoSlip, MRFslip and
    # MRFFreestreamVelocity all derive from it (MRFnoSlipFvPatchVectorField.H:82, MRFslipFvPatchVectorField.H:81,
    # MRFFreestreamVelocityFvPatchVectorField.H:80). The tutorial incompressibleFluid/rotor2DSRF (transient) has
    # `rotor { type MRFnoSlip; }` and `freestream { type MRFFreestreamVelocity; }`; its carrier keeps them as
    # per-field U overrides (phaseFieldBC, written verbatim by _apply_phase_field_bc_overrides).
    if any(t in MRF_PATCH_FIELD_TYPES for t in _uOverrideTypes(rname, db)):
        return ''
    return _tr(MRF_TRANSIENT_NEEDS_MRF_WALL).format(rname or 'region0')


MRF_PATCH_FIELD_TYPES = ('MRFnoSlip', 'MRFslip', 'MRFFreestreamVelocity')


def _uOverrideTypes(rname: str, db) -> list:
    """The `type` of every per-field U override (phaseFieldBC field="U") on any boundary of the region."""
    import yaml
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    out = []
    for btype in BoundaryType:
        for bcid, _name in BoundaryDB.getBoundaryConditionsByType(btype, rname or None):
            xp = BoundaryDB.getXPath(bcid) + '/phaseFieldBC[@field="U"]'
            try:
                if not db.exists(xp):
                    continue
                data = yaml.safe_load(db.getValue(xp) or '')
            except Exception:  # noqa: BLE001 -- an unreadable override is not an MRF patch field
                continue
            if isinstance(data, dict) and data.get('type'):
                out.append(str(data['type']))
    return out

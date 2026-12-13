#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.models_db import ModelsDB


def _enabled(db, xpath):
    try:
        return db.getAttribute(xpath, 'disabled') == 'false'
    except (LookupError, ValueError, TypeError):
        return False


def _number(db, xpath, label, errors, *, positive=False, non_negative=False):
    try:
        value = float(db.getValue(xpath))
    except (LookupError, ValueError, TypeError):
        errors.append(f'{label} must be a number.')
        return None
    if positive and value <= 0:
        errors.append(f'{label} must be greater than zero.')
    if non_negative and value < 0:
        errors.append(f'{label} must be zero or greater.')
    return value


def _vector(db, xpath, label, errors, *, require_non_zero=False):
    try:
        vector = db.getVector(xpath)
    except (LookupError, ValueError, TypeError):
        errors.append(f'{label} must be a numeric vector.')
        return None
    if require_non_zero and all(abs(float(v)) == 0 for v in vector):
        errors.append(f'{label} must not be the zero vector.')
    return vector


class CellZoneConditionsValidator:
    @classmethod
    def validate_config(cls, db=None):
        if db is None:
            db = CoreDBReader()

        errors = []
        cls._validate_limits(db, errors)

        for rname in db.getRegions():
            for czid, czname in db.getCellZones(rname):
                xpath = CellZoneDB.getXPath(czid)
                cls._validate_zone(db, rname, czname, xpath, errors)

        return errors

    @classmethod
    def validate_zone(cls, czid, db=None):
        if db is None:
            db = CoreDBReader()
        errors = []
        xpath = CellZoneDB.getXPath(czid)
        rname = CellZoneDB.getCellZoneRegion(czid)
        czname = CellZoneDB.getCellZoneName(czid)
        cls._validate_zone(db, rname, czname, xpath, errors)
        return errors

    @classmethod
    def _validate_limits(cls, db, errors):
        min_p = _number(
            db,
            '/numericalConditions/advanced/limits/minimumPressureFactor',
            'Minimum pressure factor',
            errors,
            positive=True)
        max_p = _number(
            db,
            '/numericalConditions/advanced/limits/maximumPressureFactor',
            'Maximum pressure factor',
            errors,
            positive=True)
        if min_p is not None and max_p is not None and min_p >= max_p:
            errors.append('Minimum pressure factor must be less than maximum pressure factor.')

        if ModelsDB.isEnergyModelOn():
            min_t = _number(
                db,
                '/numericalConditions/advanced/limits/minimumStaticTemperature',
                'Minimum static temperature',
                errors,
                positive=True)
            max_t = _number(
                db,
                '/numericalConditions/advanced/limits/maximumStaticTemperature',
                'Maximum static temperature',
                errors,
                positive=True)
            if min_t is not None and max_t is not None and min_t >= max_t:
                errors.append('Minimum static temperature must be less than maximum static temperature.')

    @classmethod
    def _validate_zone(cls, db, rname, czname, xpath, errors):
        try:
            zone_type = db.getValue(xpath + '/zoneType')
        except (LookupError, ValueError, TypeError):
            return

        label = f'Cell zone "{czname}"'
        if zone_type == 'mrf':
            _vector(db, xpath + '/mrf/rotationAxisDirection', f'{label} MRF axis', errors, require_non_zero=True)
            _number(db, xpath + '/mrf/rotatingSpeed', f'{label} MRF speed', errors)
        elif zone_type == 'porous':
            cls._validate_porous(db, label, xpath + '/porous', errors)
        elif zone_type == 'actuatorDisk':
            _vector(db, xpath + '/actuatorDisk/diskDirection', f'{label} disk direction', errors, require_non_zero=True)
            _vector(db, xpath + '/actuatorDisk/upstreamPoint', f'{label} upstream point', errors)
            _number(db, xpath + '/actuatorDisk/diskArea', f'{label} disk area', errors, positive=True)
            _number(db, xpath + '/actuatorDisk/powerCoefficient', f'{label} power coefficient', errors, non_negative=True)
            _number(db, xpath + '/actuatorDisk/thrustCoefficient', f'{label} thrust coefficient', errors, non_negative=True)
            cls._validate_radial_coeffs(db, label, xpath + '/actuatorDisk', errors)  # FF-H1317

        if _enabled(db, xpath + '/fixedValues/velocity'):
            _vector(db, xpath + '/fixedValues/velocity/velocity', f'{label} fixed velocity', errors)
        if ModelsDB.isEnergyModelOn() and _enabled(db, xpath + '/fixedValues/temperature'):
            _number(db, xpath + '/fixedValues/temperature', f'{label} fixed temperature', errors, positive=True)
        # FA-A04-8: massSourceBase.C:45-49 targets rho.<phase>; with no phase the source
        # applies to `rho`, which no phase equation uses.
        if _RegionDB.isMultiphaseRegion(rname, db) and _enabled(db, xpath + '/fvModels/massSource'):  # MRMP
            try:
                phase = (db.getValue(xpath + '/fvModels/massSource/phase') or '').strip()
            except (LookupError, ValueError, TypeError):
                phase = ''
            if not phase:
                errors.append(f'{label} Mass Source: choose the phase the mass is added to.')

    @classmethod
    def _validate_radial_coeffs(cls, db, label, xpath, errors):
        """radialActuationDisk.C:55 reads ``coeffs`` as a FixedList<scalar, 3>."""
        from foamflow.commands.cell_zones.condition import radial_coeffs
        try:
            if (db.getValue(xpath + '/diskModel') or '').strip() != 'radialActuationDisk':
                return
            text = db.getValue(xpath + '/radialCoeffs')
        except (LookupError, ValueError, TypeError, AttributeError):
            return
        if radial_coeffs(text) is None:
            errors.append(f'{label} radial coefficients need exactly three numbers (c0 c1 c2).')

    @classmethod
    def _validate_porous(cls, db, label, xpath, errors):
        try:
            model = db.getValue(xpath + '/model')
        except (LookupError, ValueError, TypeError):
            errors.append(f'{label} porous model is missing.')
            return

        if model in ('darcyForchheimer', 'fixedCoeff'): _checkNamedCoordinateSystem(db, xpath, label, errors)  # FA-A04-11
        if model == 'darcyForchheimer':
            base = xpath + '/darcyForchheimer'
            _vector(db, base + '/direction1Vector', f'{label} porous direction 1', errors, require_non_zero=True)
            _vector(db, base + '/direction2Vector', f'{label} porous direction 2', errors, require_non_zero=True)
            _vector(db, base + '/viscousResistanceCoefficient', f'{label} viscous resistance', errors)
            _vector(db, base + '/inertialResistanceCoefficient', f'{label} inertial resistance', errors)
        elif model == 'fixedCoeff':
            base = xpath + '/fixedCoeff'
            _vector(db, base + '/alpha', f'{label} fixedCoeff alpha', errors)
            _vector(db, base + '/beta', f'{label} fixedCoeff beta', errors)
            _number(db, base + '/rhoRef', f'{label} fixedCoeff rhoRef', errors, positive=True)
            _vector(db, base + '/direction1Vector', f'{label} fixedCoeff direction 1', errors, require_non_zero=True)
            _vector(db, base + '/direction2Vector', f'{label} fixedCoeff direction 2', errors, require_non_zero=True)
        elif model in ('powerLaw', 'solidification'):
            # FA-RB2-1: the writer branch exists (fv_models_constant); powerLaw.C:55-57
            # looks up C0 and C1, solidification.C:55-59 the D Function1, and
            # porosityModel.C:107 needs a coordinate system for both.
            base = f'{xpath}/{model}'
            if model == 'powerLaw':
                _number(db, base + '/C0', f'{label} powerLaw C0', errors)
                _number(db, base + '/C1', f'{label} powerLaw C1', errors)
            else:
                try:
                    d = (db.getValue(base + '/D') or '').strip()
                except (LookupError, ValueError, TypeError, AttributeError):
                    d = ''
                if not d:
                    errors.append(f'{label} solidification D is missing.')
            try:
                named = (db.getValue(xpath + '/coordinateSystemName') or '').strip()
            except (LookupError, ValueError, TypeError, AttributeError):
                named = ''
            if named: _namedCoordinateSystemError(named, label, errors)  # FA-A04-11
            if not named:
                for src in (model, 'darcyForchheimer'):
                    found = []
                    for tag in ('direction1Vector', 'direction2Vector'):
                        try:
                            found.append(db.getVector(f'{xpath}/{src}/{tag}'))
                        except (LookupError, ValueError, TypeError, AttributeError):
                            break
                    if len(found) == 2:
                        if any(all(abs(float(v)) == 0 for v in vec) for vec in found):
                            errors.append(f'{label} porous directions must not be the zero vector.')
                        break
                else:
                    errors.append(f'{label} porous {model} needs a coordinate system (directions 1 and 2).')
        else:
            errors.append(f'{label} porous model "{model}" is not supported by the OpenFOAM v13 writer.')


def _namedCoordinateSystemError(name, label, errors):
    """FA-A04-11: a named porosity coordinate system is a lookup into the global coordinateSystems
    (coordinateSystemNew.C:36-60, FatalIOError 'could not find coordinate system'), read from
    constant/coordinateSystems (coordinateSystems.C:54-60, MUST_READ). FoamFlow does not write that
    file, so the name must be defined in one the case already has."""
    import glob
    import os
    import re
    try:
        from foamflow.openfoam.file_system import FileSystem
        root = str(FileSystem.caseRoot())
    except Exception:
        return
    if not root:
        return
    pattern = re.compile(r'(^|\s)' + re.escape(name) + r'\s*\{', re.M)
    for path in [os.path.join(root, 'constant', 'coordinateSystems')] + glob.glob(
            os.path.join(root, 'constant', '*', 'coordinateSystems')):
        try:
            with open(path, encoding='utf-8', errors='replace') as fh:
                if pattern.search(fh.read()):
                    return
        except OSError:
            continue
    errors.append(f'{label} porous coordinate system "{name}" is not defined in constant/coordinateSystems; '
                  'define it there or clear the name and use directions 1 and 2.')


def _checkNamedCoordinateSystem(db, xpath, label, errors):
    """FA-A04-11: the same named-coordinate-system check for Darcy-Forchheimer and fixedCoeff."""
    try:
        named = (db.getValue(xpath + '/coordinateSystemName') or '').strip()
    except (LookupError, ValueError, TypeError, AttributeError):
        named = ''
    if named:
        _namedCoordinateSystemError(named, label, errors)


# T8-S7 RX1-004 (2026-11-23), at the tail (FF-H712): a transient region with an MRF cell zone and
# no MRF wall velocity is refused before any file is written (wall_bc_availability,
# mrfWallRequiredError: MRFZone.C:137-158), with the reason and what makes it accepted.
_validate_config_no_mrf_wall = CellZoneConditionsValidator.validate_config.__func__


def _validate_config(cls, db=None):
    if db is None:
        db = CoreDBReader()
    errors = _validate_config_no_mrf_wall(cls, db)
    from foamflow.openfoam.v13.wall_bc_availability import mrfWallRequiredError
    for rname in db.getRegions():
        if text := mrfWallRequiredError(rname, db):
            errors.append(text)
    return errors


_validate_config.__wrapped__ = _validate_config_no_mrf_wall
CellZoneConditionsValidator.validate_config = classmethod(_validate_config)


from foamflow.coredb.region_db import RegionDB as _RegionDB  # noqa: E402  MRMP / FF-0841: the zone's region

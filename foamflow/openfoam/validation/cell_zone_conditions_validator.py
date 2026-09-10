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

        if _enabled(db, xpath + '/fixedValues/velocity'):
            _vector(db, xpath + '/fixedValues/velocity/velocity', f'{label} fixed velocity', errors)
        if ModelsDB.isEnergyModelOn() and _enabled(db, xpath + '/fixedValues/temperature'):
            _number(db, xpath + '/fixedValues/temperature', f'{label} fixed temperature', errors, positive=True)

    @classmethod
    def _validate_porous(cls, db, label, xpath, errors):
        try:
            model = db.getValue(xpath + '/model')
        except (LookupError, ValueError, TypeError):
            errors.append(f'{label} porous model is missing.')
            return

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
        else:
            errors.append(f'{label} porous model "{model}" is not supported by the OpenFOAM v13 writer.')

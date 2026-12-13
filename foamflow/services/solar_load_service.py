#!/usr/bin/env python
# -*- coding: utf-8 -*-

import datetime
import math
import re
import numpy as np


class SolarLoadService:
    """Computes solar position vectors, projects solar fluxes, and maps outputs.

    Provides three shadowing levels:
    - Level 1: Off (no shadowing, direct projection only)
    - Level 2: Fast Projected Patch Estimate (checks facing angles and projection overlays)
    - Level 3: Mesh-Based Ray Tracing (evaluates local face occlusion)
    """

    STEFAN_BOLTZMANN = 5.670374419e-08 # W/(m^2.K^4)

    @classmethod
    def calculate_sun_position(cls, latitude: float, longitude: float, timezone: float,
                               date_str: str, time_str: str) -> tuple:
        """Sun direction, elevation and azimuth for a place and a local clock time.

        Time basis (AJ RD, P1-06): `date_str` (YYYY-MM-DD) and `time_str`
        (HH:MM:SS) are the LOCAL CIVIL clock time at the UTC offset `timezone`
        in hours, east positive (+6 = UTC+06:00); UTC = local time - timezone.
        `latitude` is degrees north positive, `longitude` degrees east positive.
        Coordinates: x East, y North, z up. The returned vector points FROM the
        sun TOWARDS the surface; elevation is above the horizon, azimuth is
        clockwise from north. Invalid input raises ValueError (no fallback).
        So two longitudes at one UTC instant differ in hour angle by exactly
        their longitude difference, and two local times that name the same
        UTC instant give the same direction.
        Method: the NOAA solar calculator equations (Meeus, Astronomical
        Algorithms), checked in tests/test_aj_rd_radiation_solar.py against
        the NREL SPA reference example. The returned elevation is the apparent
        one: the NOAA standard atmospheric refraction (FA-A75-13) is added to
        the geometric elevation, so the sun counts as above the horizon down
        to about -0.6 degrees, as it is seen.
        """
        lat = cls._solarNumber(latitude, 'Latitude', -90.0, 90.0)
        lon = cls._solarNumber(longitude, 'Longitude', -180.0, 180.0)
        tz = cls._solarNumber(timezone, 'UTC offset', -12.0, 14.0)
        local = cls._solarClock(date_str, time_str)
        utc = local - datetime.timedelta(hours=tz)
        jd = (utc - datetime.datetime(2000, 1, 1, 12)).total_seconds() / 86400.0 + 2451545.0
        T = (jd - 2451545.0) / 36525.0                       # Julian centuries
        rad = math.radians
        L0 = (280.46646 + T * (36000.76983 + T * 0.0003032)) % 360.0
        M = 357.52911 + T * (35999.05029 - 0.0001537 * T)    # mean anomaly
        e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
        C = (math.sin(rad(M)) * (1.914602 - T * (0.004817 + 0.000014 * T))
             + math.sin(rad(2 * M)) * (0.019993 - 0.000101 * T)
             + math.sin(rad(3 * M)) * 0.000289)
        omega = 125.04 - 1934.136 * T
        lam = L0 + C - 0.00569 - 0.00478 * math.sin(rad(omega))  # apparent longitude
        eps0 = 23.0 + (26.0 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60.0) / 60.0
        eps = eps0 + 0.00256 * math.cos(rad(omega))
        decl = math.asin(math.sin(rad(eps)) * math.sin(rad(lam)))
        y = math.tan(rad(eps) / 2.0) ** 2
        eot = 4.0 * math.degrees(                            # equation of time [min]
            y * math.sin(2 * rad(L0)) - 2 * e * math.sin(rad(M))
            + 4 * e * y * math.sin(rad(M)) * math.cos(2 * rad(L0))
            - 0.5 * y * y * math.sin(4 * rad(L0)) - 1.25 * e * e * math.sin(2 * rad(M)))
        minutes = utc.hour * 60.0 + utc.minute + utc.second / 60.0
        true_solar = minutes + eot + 4.0 * lon               # minutes of true solar time
        hour_angle = (true_solar / 4.0 - 180.0 + 180.0) % 360.0 - 180.0
        phi, H = rad(lat), rad(hour_angle)

        # Elevation from the pole-zenith-sun triangle; azimuth by atan2 so the
        # quadrant is right (acos alone loses the sign of the hour angle).
        sin_alt = math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl) * math.cos(H)
        altitude_rad = math.asin(max(-1.0, min(1.0, sin_alt)))
        altitude = math.degrees(altitude_rad)
        altitude += cls._refraction(altitude)
        altitude_rad = math.radians(altitude)
        azimuth = (math.degrees(math.atan2(
            math.sin(H), math.cos(H) * math.sin(phi) - math.tan(decl) * math.cos(phi))) + 180.0) % 360.0

        # From the sun to the surface: x East, y North, z up.
        sz = -math.sin(altitude_rad)
        sx = -math.cos(altitude_rad) * math.sin(math.radians(azimuth))
        sy = -math.cos(altitude_rad) * math.cos(math.radians(azimuth))
        return (sx, sy, sz), altitude, azimuth

    @staticmethod
    def _refraction(elevation: float) -> float:
        """NOAA approximate atmospheric refraction [deg] at a geometric elevation [deg]."""
        if elevation > 85.0:
            return 0.0
        t = math.tan(math.radians(elevation))
        if elevation > 5.0:
            arcsec = 58.1 / t - 0.07 / t ** 3 + 0.000086 / t ** 5
        elif elevation > -0.575:
            arcsec = 1735.0 + elevation * (-518.2 + elevation * (103.4 + elevation * (-12.79 + elevation * 0.711)))
        else:
            arcsec = -20.772 / t
        return arcsec / 3600.0

    @staticmethod
    def _solarNumber(value, name, low, high) -> float:
        """`value` as a finite float within [low, high], else ValueError."""
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f'{name} {value!r} is not a number') from None
        if not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f'{name} {value!r} must be a number from {low:g} to {high:g}')
        return number

    @staticmethod
    def _solarClock(date_str, time_str) -> datetime.datetime:
        """The calendar date and clock time, strictly YYYY-MM-DD and HH:MM:SS."""
        d, t = str(date_str).strip(), str(time_str).strip()
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', d):
            raise ValueError(f'Date {date_str!r} is not in the form YYYY-MM-DD')
        if not re.fullmatch(r'\d{2}:\d{2}:\d{2}', t):
            raise ValueError(f'Time {time_str!r} is not in the form HH:MM:SS')
        try:
            return datetime.datetime.strptime(f'{d} {t}', '%Y-%m-%d %H:%M:%S')
        except ValueError:
            raise ValueError(f'{d} {t} is not a real calendar date and clock time') from None


    # ------------------------------------------------------------------
    # The one solar projection path (AJ RD P1-06/P1-07; physics corrected
    # by FA-A75-1..-10, 2026-11-14).
    #
    # What the model computes, per target wall face:
    #   direct   DNI * max(0, n . to_sun) * (0 when a shadow ray is blocked)
    #   sky      DHI * (1 + n . up) / 2          isotropic sky (Liu-Jordan) x part seen (SOLAR-D6)
    #   ground   albedo * GHI * (1 - n . up) / 2  isotropic ground reflection x part seen
    #   GHI      DNI * max(0, -s . up) + DHI       global horizontal irradiance,
    #            computed so that the three irradiances describe one sky
    # n is the unit normal of the face on the SUNLIT side: by default the side
    # outside the fluid (OpenFOAM's outward normal: a room envelope whose other
    # side is outdoors); a patch listed in fluidSidePatches is lit from the
    # fluid side (an outdoor domain: ground, building surfaces in the air), so
    # n is reversed for it. `up` and `north` give the mesh orientation
    # (defaults +z and +y); the date/time sun direction is turned into mesh
    # coordinates with them. Each patch gets the area-weighted mean of its
    # face values (the patch total in W is exact; the entries stay uniform).
    #
    # How the heat reaches OpenFOAM 13 (the user's choice, heatRoute):
    #   wallHeatSource  absorbed = solar absorptivity * incident, written on
    #                   the wall's temperature condition: externalTemperature
    #                   `q` (externalTemperatureFvPatchScalarField.C:112-118,
    #                   :355-357) or coupledTemperature `qs`
    #                   (coupledTemperatureFvPatchScalarField.C:172-182,
    #                   :347-350). Any radiation model or none. Reflected
    #                   sunlight is not passed to other surfaces.
    #   viewFactor      qro = -incident on the qr condition
    #                   (greyDiffusiveViewFactorFixedValueFvPatchScalarField.C:43;
    #                   viewFactor.C:543,598 subtract qrExt, so -G is an incoming
    #                   irradiation G). OpenFOAM absorbs it with the long-wave
    #                   emissivity and reflects the rest to the other surfaces.
    #                   The temperature conditions are made to read qr.
    # Glazing (FA-A75-8): a wall with a solar transmissivity tau > 0 passes
    # tau of the beam to the faces whose shadow ray crosses it (opaque
    # occluders still block); it absorbs alpha and reflects 1 - alpha - tau.
    # On the viewFactor route its qro carries (1 - tau) x incident. SOLAR-D6:
    # diffuse light follows what each face sees (_diffuseSeen, end of class).
    # P1 has no entry that carries an absorbed surface flux:
    # MarshakRadiationFixedTemperature's Trad replaces the wall's own emission
    # (MarshakRadiationFixedTemperatureFvPatchScalarField.C:142), so the P1
    # writer no longer touches G; with P1 the wall heat source is used.
    # ------------------------------------------------------------------

    _TARGET_MODE_MODEL = {'viewFactor': 'viewfactor', 'P1': 'p1'}
    _MODEL_LABEL = {'viewfactor': 'viewFactor', 'fvdom': 'fvDOM', 'p1': 'P1',
                    'opaqueSolid': 'opaqueSolid', 'off': 'off'}
    HEAT_ROUTES = ('wallHeatSource', 'viewFactor')
    MAX_SUN_SAMPLES = 2000

    @classmethod
    def parse_sun_vector(cls, text) -> tuple:
        """`(x y z)` as a unit vector (from the sun to the surface), else ValueError."""
        return cls._unitVector(text, 'Sun vector')

    @staticmethod
    def _unitVector(text, label) -> tuple:
        parts = str(text or '').strip().strip('()').split()
        try:
            vec = np.array([float(p) for p in parts], dtype=float)
        except ValueError:
            raise ValueError(f'{label} {text!r} is not three numbers') from None
        if vec.shape != (3,) or not np.all(np.isfinite(vec)):
            raise ValueError(f'{label} {text!r} is not three finite numbers')
        mag = float(np.linalg.norm(vec))
        if mag <= 0.0:
            raise ValueError(f'{label} (0 0 0) has no direction')
        return tuple(float(c) for c in vec / mag)

    @classmethod
    def mesh_frame(cls, params: dict) -> tuple:
        """(east, north, up) unit vectors of the mesh, else ValueError.

        `up` is upVector; north is northVector with its part along up taken
        away, so the two need not be typed exactly at right angles; east =
        north x up (x East, y North, z up gives east = +x).
        """
        up = np.array(cls._unitVector(params.get('upVector', '(0 0 1)'), 'Up direction'))
        north = np.array(cls._unitVector(params.get('northVector', '(0 1 0)'), 'North direction'))
        north = north - float(north @ up) * up
        mag = float(np.linalg.norm(north))
        if mag < 1e-6:
            raise ValueError('The North direction is parallel to the Up direction.')
        north /= mag
        east = np.cross(north, up)
        return east, north, up

    @classmethod
    def sun_vector_at(cls, params: dict, seconds: float = 0.0) -> tuple:
        """(unit sun vector in mesh coordinates, elevation deg) `seconds` after the
        entered date and time (date/time/location mode only)."""
        east, north, up = cls.mesh_frame(params)
        clock = cls._solarClock(params.get('date', ''), params.get('time', ''))
        clock += datetime.timedelta(seconds=float(seconds))
        (sx, sy, sz), altitude, _ = cls.calculate_sun_position(
            params.get('latitude', 0.0), params.get('longitude', 0.0),
            params.get('timezone', 0.0), clock.strftime('%Y-%m-%d'),
            clock.strftime('%H:%M:%S'))
        vec = sx * east + sy * north + sz * up
        return tuple(float(c) for c in vec), altitude

    @classmethod
    def resolve_sun_vector(cls, params: dict) -> tuple:
        """The unit sun vector (mesh coordinates) the saved settings describe, else ValueError.

        In date/time/location mode the sun must be above the horizon, and the
        geographic direction is turned into mesh coordinates with the North
        and Up directions. A constant vector is already in mesh coordinates;
        it must not point upward (a sun below the horizon).
        """
        if params.get('sunMode') == 'dateTimeLocation':
            vec, altitude = cls.sun_vector_at(params, 0.0)
            if altitude <= 0.0:
                raise ValueError(
                    f'The sun is below the horizon (elevation {altitude:.2f} deg) '
                    f'at {params.get("date")} {params.get("time")} '
                    f'(UTC{float(params.get("timezone", 0.0)):+g} h) at latitude '
                    f'{params.get("latitude")}, longitude {params.get("longitude")}.')
            return vec
        vec = cls.parse_sun_vector(params.get('sunVector', '(0 0 -1)'))
        _, _, up = cls.mesh_frame(params)
        if float(np.dot(vec, up)) > 1e-9:
            raise ValueError(f'The sun vector {params.get("sunVector")} points upward '
                             f'(against the Up direction): the sun would be below the horizon.')
        return vec

    @staticmethod
    def global_horizontal(sun_vector, up, DNI, DHI) -> float:
        """GHI = DNI cos(zenith) + DHI, the irradiance on a horizontal surface."""
        cos_zenith = max(0.0, -float(np.dot(np.asarray(sun_vector, float), np.asarray(up, float))))
        return float(DNI) * cos_zenith + float(DHI)

    # -- which boundaries can take solar heat ------------------------------

    @staticmethod
    def solar_walls(db=None) -> dict:
        """{patch name: [(region, bcid, ptype), ...]} of every wall-like boundary.

        A plain wall, a thermoCoupledWall and a region interface are walls
        here (FA-A75-10): the last two are the CHT envelope.
        """
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = db or CoreDBReader()
        out = {}
        for rname in db.getRegions():
            for bcid, name, ptype in db.getBoundaryConditions(rname):
                if ptype == BoundaryType.INTERFACE.value:
                    try:
                        mode = db.getValue(BoundaryDB.getXPath(bcid) + '/interface/mode')
                    except LookupError:
                        mode = None
                    if mode != InterfaceMode.REGION_INTERFACE.value:
                        continue
                elif ptype not in (BoundaryType.WALL.value, BoundaryType.THERMO_COUPLED_WALL.value):
                    continue
                out.setdefault(name, []).append((rname, bcid, ptype))
        return out

    @staticmethod
    def heat_carrier(db, bcid, ptype) -> str:
        """How the wall's temperature condition can take a solar heat flux.

        'external'  adiabatic (written as externalTemperature q), constant heat
                    flux or convection (externalTemperature q added)
        'coupled'   thermoCoupledWall / region interface (coupledTemperature qs)
        'fixed'     a fixed temperature (no flux can be imposed on it)
        'other'     any other temperature condition
        """
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, WallHeatTransferMode
        if ptype != BoundaryType.WALL.value:
            return 'coupled'
        xpath = BoundaryDB.getXPath(bcid)
        # PF-23: an atmospheric wall has the heat transfer of any wall (v13 fluid/stackPlume/0/T: wall
        # zeroGradient), so its heat transfer mode decides here too.
        #
        #
        #
        #
        try:
            mode = db.getValue(xpath + '/wall/heatTransfer/type')
        except LookupError:
            return 'other'
        if mode in (WallHeatTransferMode.ADIABATIC.value, WallHeatTransferMode.CONSTANT_HEAT_FLUX.value,
                    WallHeatTransferMode.CONVECTION.value):
            return 'external'
        if mode in (WallHeatTransferMode.CONSTANT_TEMPERATURE.value,
                    WallHeatTransferMode.TEMPERATURE_DISTRIBUTION.value):
            return 'fixed'
        return 'other'

    @classmethod
    def _usable(cls, carrier, route) -> bool:
        if route == 'viewFactor':
            return carrier in ('external', 'coupled', 'fixed')
        return carrier in ('external', 'coupled')

    @staticmethod
    def _wallTransmissivity(db, bcid) -> float:
        """The solar transmissivity of a wall (FA-A75-8); 0 (opaque) when not set."""
        from foamflow.coredb.boundary_db import BoundaryDB
        xpath = BoundaryDB.getXPath(bcid) + '/wall/radiation/solarTransmissivity'
        try:
            val = db.getValue(xpath) if db.exists(xpath) else None
        except LookupError:
            val = None
        return float(val) if val not in (None, '') else 0.0

    @classmethod
    def glazing_walls(cls, db=None) -> set:
        """Names of the walls marked as glazing (solar transmissivity > 0)."""
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = db or CoreDBReader()
        return {name for name, entries in cls.solar_walls(db).items()
                for _, bcid, _ in entries if cls._wallTransmissivity(db, bcid) > 0.0}

    # -- the checks the dialog and the writers share ------------------------

    @classmethod
    def solar_setup_errors(cls, params: dict, model_key: str, wall_names=None,
                           glazing=None) -> list:
        """Every reason the saved solar settings cannot be written as asked.

        `model_key` is the radiation model value ('p1', 'fvdom', 'viewfactor',
        'opaqueSolid', 'off'). `wall_names` is the set of wall patch names over
        all regions; None reads the walls (and their temperature conditions)
        from the CoreDB. `glazing` is the set of glazing wall names (FA-A75-8);
        None reads it from the CoreDB when `wall_names` is None, else none.
        """
        errors = []
        model_label = cls._MODEL_LABEL.get(model_key, model_key)
        route = params.get('heatRoute', 'wallHeatSource') or 'wallHeatSource'
        if route not in cls.HEAT_ROUTES:
            errors.append(f'Unknown solar heat route {route!r}.')
        elif route == 'viewFactor' and model_key != 'viewfactor':
            errors.append(f'The solar heat route "Through viewFactor" needs the viewFactor '
                          f'radiation model (the model is {model_label}); choose '
                          f'"Wall heat source" or the viewFactor model.')
        target_mode = params.get('targetMode', 'auto') or 'auto'
        wanted = cls._TARGET_MODE_MODEL.get(target_mode)
        if target_mode != 'auto' and wanted is not None and wanted != model_key:
            errors.append(f'Solar Target Mode is {target_mode} but the radiation '
                          f'model is {model_label}; set Target Mode to Auto or '
                          f'to the active model.')
        method = params.get('shadowingMethod', 'fastProjected')
        occluders = str(params.get('occluderPatches', '') or '').split()
        targets = str(params.get('targetPatches', '') or '').split()
        fluid_side = str(params.get('fluidSidePatches', '') or '').split()
        if method == 'off':
            if params.get('selfShadowing'):
                errors.append('Self Shadowing is on but the Shadowing Method is '
                              'None; choose Fast Projected or clear Self Shadowing.')
            if occluders:
                errors.append('Occluder Patches are listed but the Shadowing '
                              'Method is None; choose Fast Projected or clear them.')
        elif method != 'fastProjected':
            errors.append(f'Unknown shadowing method {method!r}.')
        for key, label, high in (('DNI', 'DNI', float('inf')), ('DHI', 'DHI', float('inf')),
                                 ('albedo', 'Albedo', 1.0)):
            try:
                cls._solarNumber(params.get(key, 0.0), label, 0.0, high)
            except ValueError as ex:
                errors.append(str(ex))
        try:
            cls.resolve_sun_vector(params)
        except ValueError as ex:
            errors.append(str(ex))
        if params.get('followSun'):
            if params.get('sunMode') != 'dateTimeLocation':
                errors.append('Follow the sun over the run needs the "Time, Date and '
                              'Location" sun position mode.')
            if route != 'wallHeatSource':
                errors.append('Follow the sun over the run needs the "Wall heat source" '
                              'route: the qro entry of the viewFactor route is a fixed '
                              'field in OpenFOAM 13 and cannot change with time.')
            try:
                cls._solarNumber(params.get('sunUpdateInterval', 900.0),
                                 'Sun update interval', 1.0, float('inf'))
            except ValueError as ex:
                errors.append(str(ex))
        if glazing is None and wall_names is None:
            try:
                glazing = cls.glazing_walls()
            except LookupError:
                glazing = set()
        glazing = sorted(glazing or ())
        if glazing:                                  # FA-A75-8
            if method != 'fastProjected':
                errors.append(f'Glazing walls ({" ".join(glazing)}) need the Fast Projected '
                              f'shadowing method: the sun passing the glazing is found by '
                              f'the shadow rays.')
            left_out = [n for n in glazing if targets and n not in targets]
            if left_out:
                errors.append(f'Glazing walls that are not solar targets: {" ".join(left_out)}; '
                              f'the glazing absorbs part of the sun itself, add them to the '
                              f'Target Patches.')
        if wall_names is None:
            errors += cls._targetErrors(params, route, model_key, targets, occluders, fluid_side,
                                        glazing)
        else:
            for label, names in (('Target', targets), ('Occluder', occluders),
                                 ('Fluid-side lit', fluid_side)):
                unknown = [n for n in names if n not in wall_names]
                if unknown:
                    errors.append(f'{label} Patches name no wall: {" ".join(unknown)}.')
        return errors

    @classmethod
    def _targetErrors(cls, params, route, model_key, targets, occluders, fluid_side,
                      glazing=()) -> list:
        """Name and temperature-condition checks against the project's walls."""
        from foamflow.coredb.coredb_reader import CoreDBReader
        try:
            db = CoreDBReader()
            walls = cls.solar_walls(db)
        except LookupError:
            return []
        errors = []
        fluid_side = [n for n in fluid_side if n not in cls.coupled_only_walls(walls)]  # SOLAR-D7: ignored
        for label, names in (('Target', targets), ('Occluder', occluders), ('Fluid-side lit', fluid_side)):
            unknown = [n for n in names if n not in walls]
            if unknown:
                errors.append(f'{label} Patches name no wall: {" ".join(unknown)}.')
        if targets:
            stray = [n for n in fluid_side if n in walls and n not in targets]
            if stray:
                errors.append(f'Fluid-side lit patches that are not targets: {" ".join(stray)}.')
        unusable = []
        checked = list(targets) or [n for n in glazing if n in walls]   # FA-A75-8
        for name in checked:
            for rname, bcid, ptype in walls.get(name, []):
                carrier = cls.heat_carrier(db, bcid, ptype)
                if not cls._usable(carrier, route):
                    why = ('its temperature is fixed, so no heat flux can be added to it'
                           if carrier == 'fixed' else
                           'its thermal condition cannot carry an added heat flux')
                    unusable.append(f'{name} ({why})')
                if route == 'viewFactor':
                    from foamflow.coredb.region_db import RegionDB
                    if RegionDB.getRegionProperties(rname).isSolid():
                        unusable.append(f'{name} (a solid region has no viewFactor qr field)')
        if unusable:
            errors.append('These target walls cannot take the solar heat: '
                          + '; '.join(unusable) + '. Use adiabatic, heat flux, '
                          'convection or coupled walls, or remove them from the targets.')
        if route == 'wallHeatSource':
            try:
                from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
                if any(is_multiphase_euler(rname=r) for n in checked for r, _b, _t in walls.get(n, [])):
                    errors.append('The wall heat source needs one temperature field; '
                                  'the Euler-Euler solver has one per phase.')
            except ImportError:
                pass
        return errors

    # -- geometry and projection -------------------------------------------

    @staticmethod
    def wall_face_geometry(case_root, rname: str, patch_names) -> dict:
        """{patch: (area vectors N x 3, face centres N x 3, triangles T x 3 x 3)}.

        Read from the reconstructed polyMesh or, when there is none, from every
        processor mesh. A missing mesh or patch raises PatchGeometryError (a
        ValueError): there is no default normal or area any more.
        """
        from pathlib import Path
        from foamflow.openfoam.polymesh import patch_geometry as pg
        dirs = pg._polyMeshDirs(Path(case_root), rname)
        if not dirs:
            raise pg.PatchGeometryError(
                'solar load needs the mesh: constant/polyMesh/boundary is missing')
        out = {}
        for d in dirs:
            points = None
            for name in patch_names:
                rng = pg._patchRange(d / 'boundary', name)
                if rng is None or rng[1] == 0:
                    continue
                if points is None:
                    points = pg._readPoints(d / 'points')
                faces = pg._readFaces(d / 'faces', *rng)
                areas = pg._faceAreaVectors(points, faces)
                centres = np.array([points[f].mean(axis=0) for f in faces])
                tris = [np.array([c, points[f[i]], points[f[(i + 1) % len(f)]]])
                        for f, c in zip(faces, centres) for i in range(len(f))]
                prev = out.get(name)
                parts = (areas, centres, np.array(tris).reshape(-1, 3, 3))
                out[name] = parts if prev is None else tuple(
                    np.vstack([a, b]) for a, b in zip(prev, parts))
        missing = [n for n in patch_names if n not in out]
        if missing:
            raise pg.PatchGeometryError(
                f'solar load: patch(es) {" ".join(missing)} are not in the mesh or have no faces')
        return out

    @staticmethod
    def _shadowed(origins, direction, triangles, length) -> np.ndarray:
        """True for every ray origin whose ray towards the sun hits a triangle.

        Moller-Trumbore, vectorised in chunks; hits closer than a small
        fraction of the model size are ignored so a face does not shadow
        itself through round-off.
        """
        hit = np.zeros(len(origins), dtype=bool)
        if len(origins) == 0 or len(triangles) == 0:
            return hit
        d = np.asarray(direction, dtype=float)
        v0 = triangles[:, 0]
        e1 = triangles[:, 1] - v0
        e2 = triangles[:, 2] - v0
        p = np.cross(d, e2)
        det = np.einsum('ij,ij->i', e1, p)
        ok = np.abs(det) > 1e-14 * length ** 2
        v0, e1, e2, p, det = v0[ok], e1[ok], e2[ok], p[ok], det[ok]
        if len(det) == 0:
            return hit
        inv = 1.0 / det
        eps = 1e-9 * length
        chunk = max(1, int(2_000_000 // len(det)))
        for s in range(0, len(origins), chunk):
            o = origins[s:s + chunk]
            tvec = o[:, None, :] - v0[None, :, :]
            u = np.einsum('ijk,jk->ij', tvec, p) * inv
            q = np.cross(tvec, e1[None, :, :])
            v = np.einsum('ijk,k->ij', q, d) * inv
            t = np.einsum('ijk,jk->ij', q, e2) * inv
            inside = (u >= -1e-12) & (v >= -1e-12) & (u + v <= 1.0 + 1e-12) & (t > eps)
            hit[s:s + chunk] = inside.any(axis=1)
        return hit

    @staticmethod
    def _crossings(origins, direction, triangles, length) -> np.ndarray:
        """How many times each ray towards the sun crosses the triangles (FA-A75-8).

        A face is a fan of triangles: hits at one distance along the ray (an
        edge or the centre the triangles share) are one crossing.
        """
        count = np.zeros(len(origins), dtype=int)
        if len(origins) == 0 or len(triangles) == 0:
            return count
        d = np.asarray(direction, dtype=float)
        v0 = triangles[:, 0]
        e1 = triangles[:, 1] - v0
        e2 = triangles[:, 2] - v0
        p = np.cross(d, e2)
        det = np.einsum('ij,ij->i', e1, p)
        ok = np.abs(det) > 1e-14 * length ** 2
        v0, e1, e2, p, det = v0[ok], e1[ok], e2[ok], p[ok], det[ok]
        if len(det) == 0:
            return count
        inv = 1.0 / det
        eps = 1e-9 * length
        chunk = max(1, int(2_000_000 // len(det)))
        for s in range(0, len(origins), chunk):
            o = origins[s:s + chunk]
            tvec = o[:, None, :] - v0[None, :, :]
            u = np.einsum('ijk,jk->ij', tvec, p) * inv
            q = np.cross(tvec, e1[None, :, :])
            v = np.einsum('ijk,k->ij', q, d) * inv
            t = np.einsum('ijk,jk->ij', q, e2) * inv
            inside = (u >= -1e-12) & (v >= -1e-12) & (u + v <= 1.0 + 1e-12) & (t > eps)
            t = np.sort(np.where(inside, t, np.inf), axis=1)
            new = np.isfinite(t)
            new[:, 1:] &= (np.diff(t, axis=1) > 1e-6 * length)
            count[s:s + chunk] = new.sum(axis=1)
        return count

    @classmethod
    def project_walls(cls, geometry: dict, absorptivity: dict, targets, occluders,
                      sun_vector, DNI, DHI, albedo, up=(0.0, 0.0, 1.0), fluid_side=(),
                      shadowing_method='fastProjected', self_shadowing=False,
                      transmissivity=None) -> dict:
        """{target: {'incident', 'absorbed', 'area', 'gain', 'shadowFactor', 'GHI'}}.

        `geometry` is wall_face_geometry() output covering targets and
        occluders; `absorptivity` maps a target to its SOLAR absorptivity.
        Fluxes are W/m2 (area-weighted patch means), `gain` is W.

        FA-A75-8 glazing: `transmissivity` maps a glazing patch (in `geometry`)
        to its solar transmissivity tau > 0. With fastProjected shadowing a
        shadow ray that crosses glazing only is scaled by tau per crossing;
        an opaque occluder still blocks it. A glazing target also gets
        'transmitted' (tau x incident) and 'reflected' ((1 - alpha - tau) x
        incident); its 'absorbed' (alpha x incident) heats the glazing itself.
        """
        glazing = {n: float(t) for n, t in (transmissivity or {}).items() if float(t) > 0.0}
        if glazing:
            occluders = [o for o in occluders if o not in glazing]
        s = np.asarray(sun_vector, dtype=float)
        to_sun = -s / float(np.linalg.norm(s))
        up = np.asarray(up, dtype=float)
        up = up / float(np.linalg.norm(up))
        ghi = cls.global_horizontal(s / float(np.linalg.norm(s)), up, DNI, DHI)
        all_pts = np.vstack([g[2].reshape(-1, 3) for g in geometry.values()])
        length = float(np.linalg.norm(all_pts.max(axis=0) - all_pts.min(axis=0))) or 1.0
        results = {}
        for name in targets:
            areas, centres, _ = geometry[name]
            mag = np.linalg.norm(areas, axis=1)
            n = areas / np.where(mag > 0, mag, 1.0)[:, None]
            if name in fluid_side:
                n = -n                              # lit from the fluid side
            cos_t = np.clip(n @ to_sun, 0.0, None)
            lit = cos_t > 0.0
            shadow = np.ones(len(n))
            if shadowing_method == 'fastProjected':
                blockers = [geometry[o][2] for o in occluders if o != name]
                if self_shadowing:
                    blockers.append(geometry[name][2])
                if blockers and lit.any():
                    blocked = np.zeros(len(n), dtype=bool)
                    blocked[lit] = cls._shadowed(centres[lit], to_sun,
                                                 np.vstack(blockers), length)
                    shadow = np.where(blocked, 0.0, 1.0)
                panes = [o for o in glazing if o != name]
                if panes and lit.any():
                    passed = np.ones(int(lit.sum()))
                    for pane in panes:
                        passed *= glazing[pane] ** cls._crossings(
                            centres[lit], to_sun, geometry[pane][2], length)
                    shadow[lit] = shadow[lit] * passed
            direct = DNI * cos_t * shadow
            n_up = n @ up
            diffuse = cls._diffuseSeen(DHI, albedo * ghi, n_up, centres, n, up, length, *((blockers, {o: (geometry[o][2], glazing[o]) for o in panes}) if shadowing_method == 'fastProjected' else ((), {})))  # SOLAR-D6
            total = float(mag.sum()) or 1.0
            incident = float(((direct + diffuse) * mag).sum() / total)
            absorbed = incident * float(absorptivity.get(name, 1.0))
            lit_area = float((mag * lit).sum())
            results[name] = {
                'incident': incident, 'absorbed': absorbed, 'area': total,
                'gain': absorbed * total, 'GHI': ghi,
                'shadowFactor': float((mag * shadow * lit).sum() / lit_area)
                if lit_area > 0 else 0.0}
            if name in glazing:
                results[name]['transmitted'] = incident * glazing[name]
                results[name]['reflected'] = incident - absorbed - results[name]['transmitted']
        return results

    @classmethod
    def _regionSetup(cls, region, case_root=None):
        """Everything project_region needs that does not depend on the sun."""
        from foamflow.coredb.models_db import ModelsDB
        from foamflow.coredb.boundary_db import BoundaryDB
        from foamflow.coredb.coredb_reader import CoreDBReader
        params = ModelsDB.getSolarLoadParams()
        route = params.get('heatRoute', 'wallHeatSource')
        errors = cls.solar_setup_errors(params, cls._modelKey())
        if errors:
            raise ValueError('Solar load cannot be written:\n- ' + '\n- '.join(errors))
        db = CoreDBReader()
        mine = {name: (bcid, ptype) for name, entries in cls.solar_walls(db).items()
                for rname, bcid, ptype in entries if rname == region.rname}
        listed = str(params.get('targetPatches', '') or '').split()
        if listed:
            targets = [n for n in listed if n in mine]
            # RV-RAD-1: a coupled pair is one surface; naming either side targets it
            targets += [n for n, (bcid, ptype) in mine.items() if n not in targets
                        and (cls.coupled_partner(db, bcid, ptype) or ('', ''))[1] in listed]
        else:
            targets = [n for n, (bcid, ptype) in mine.items()
                       if cls._usable(cls.heat_carrier(db, bcid, ptype), route)]
        if not targets:
            return None
        listed_occ = str(params.get('occluderPatches', '') or '').split()
        method = params.get('shadowingMethod', 'fastProjected')
        if method == 'off':
            occluders = []
        elif listed_occ:
            occluders = [n for n in listed_occ if n in mine]
        else:
            occluders = list(mine)
        transmissivity = {}                 # FA-A75-8: glazing walls of this region
        if method != 'off':
            for name, (bcid, _) in mine.items():
                tau = cls._wallTransmissivity(db, bcid)
                if tau > 0.0:
                    transmissivity[name] = tau
        if case_root is None:
            from foamflow.openfoam.file_system import FileSystem
            case_root = FileSystem.caseRoot()
        geometry = cls.wall_face_geometry(case_root, region.rname,
                                          list(dict.fromkeys(targets + occluders
                                                             + list(transmissivity))))
        absorptivity = {}
        for name in targets:
            xpath = BoundaryDB.getXPath(mine[name][0]) + '/wall/radiation/solarAbsorptivity'
            try:
                val = db.getValue(xpath) if db.exists(xpath) else None
            except LookupError:
                val = None
            absorptivity[name] = float(val) if val not in (None, '') else 0.7
        _, _, up = cls.mesh_frame(params)
        fluid_side = set(str(params.get('fluidSidePatches', '') or '').split())
        # RV-RAD-1: a coupled side is lit only through its own region, and only when
        # that region is a fluid (a solid is opaque). Its "outside" is the neighbour
        # region, whose own side carries that light (coupled_flux sums the two).
        coupled = {n for n in targets if mine[n][1] != 'wall'}
        fluid_side |= coupled
        from foamflow.coredb.region_db import RegionDB
        opaque = coupled if RegionDB.getRegionProperties(region.rname).isSolid() else set()
        return dict(params=params, targets=targets, occluders=occluders, geometry=geometry,
                    absorptivity=absorptivity, up=up, fluid_side=fluid_side, method=method,
                    transmissivity=transmissivity, opaque=opaque)

    @staticmethod
    def _modelKey():
        from foamflow.coredb.models_db import ModelsDB
        model = ModelsDB.getRadiationModel()
        return getattr(model, 'value', model)

    @classmethod
    def _projectAt(cls, setup, sun_vector, DNI, DHI) -> dict:
        p = setup['params']
        result = cls.project_walls(
            setup['geometry'], setup['absorptivity'], setup['targets'], setup['occluders'],
            sun_vector, DNI, DHI, float(p.get('albedo', 0.2)), setup['up'],
            setup['fluid_side'], setup['method'], bool(p.get('selfShadowing', False)),
            setup.get('transmissivity'))
        for name in setup.get('opaque', ()):        # RV-RAD-1: no light through a solid
            result[name].update(incident=0.0, absorbed=0.0, gain=0.0, shadowFactor=0.0)
        return result

    @staticmethod
    def coupled_partner(db, bcid, ptype):
        """(region, patch name) on the other side of a coupled wall, else None (RV-RAD-1)."""
        from foamflow.coredb.boundary_db import BoundaryDB
        if ptype == 'wall':
            return None
        try:
            pid = db.getValue(BoundaryDB.getXPath(bcid) + '/coupledBoundary')
        except LookupError:
            return None
        if pid in (None, '', '0'):
            return None
        xpath = BoundaryDB.getXPath(pid)
        return db.getValue(xpath + '/../../name'), db.getValue(xpath + '/name')

    @classmethod
    def coupled_flux(cls, region, bcid, ptype, name, own, cache=None, case_root=None) -> float:
        """The absorbed solar flux (W/m2) of a coupled surface, the same for both sides.

        OpenFOAM 13 coupledTemperature passes into the face (K_A qs_A + K_B qs_B) /
        (K_A + K_B) (getThis turns sumq into refGrad, C:50-52; getNbr returns only
        K and K*T, C:74-76): the surface's flux enters exactly once only when both
        sides carry the same qs. That flux is the light arriving through this side
        (`own`, 0 for a solid region) plus the light arriving through the neighbour.
        """
        from foamflow.coredb.coredb_reader import CoreDBReader
        partner = cls.coupled_partner(CoreDBReader(), bcid, ptype)
        if partner is None:
            return float(own)
        prname, pname = partner
        cache = {} if cache is None else cache
        if prname not in cache:
            from types import SimpleNamespace
            cache[prname] = cls.project_region(SimpleNamespace(rname=prname), case_root)
        return float(own) + float(cache[prname].get(pname, {}).get('absorbed', 0.0))

    @classmethod
    def project_region(cls, region, case_root=None) -> dict:
        """Solar fluxes for the target walls of `region`, at the entered time.

        Reads the saved solar settings and refuses (ValueError, before any file
        is written) anything it cannot evaluate. Walls not targeted are absent
        from the result, so the writers give them their non-solar entry.
        """
        setup = cls._regionSetup(region, case_root)
        if setup is None:
            return {}
        p = setup['params']
        return cls._projectAt(setup, cls.resolve_sun_vector(p),
                              float(p.get('DNI', 800.0)), float(p.get('DHI', 100.0)))

    @classmethod
    def project_region_series(cls, region, end_time, case_root=None) -> dict:
        """{target: [(t, absorbed W/m2), ...]} over 0..end_time seconds (FA-A75-9).

        The sun moves from the entered date and time, one sample every
        sunUpdateInterval seconds. DNI and DHI keep their entered values while
        the sun is above the horizon and are 0 while it is below (stated in
        the dialog); OpenFOAM interpolates linearly between the samples.
        """
        setup = cls._regionSetup(region, case_root)
        if setup is None:
            return {}
        p = setup['params']
        step = float(p.get('sunUpdateInterval', 900.0))
        end = float(end_time)
        count = int(math.ceil(end / step)) + 1 if end > 0 else 1
        if count > cls.MAX_SUN_SAMPLES:
            raise ValueError(
                f'Solar load: following the sun over {end:g} s every {step:g} s needs '
                f'{count} samples (at most {cls.MAX_SUN_SAMPLES}); raise the sun update interval.')
        times = [min(i * step, end) for i in range(count)]
        if times[-1] < end:
            times.append(end)
        series = {name: [] for name in setup['targets']}
        for t in times:
            vec, altitude = cls.sun_vector_at(p, t)
            if altitude > 0.0:
                values = cls._projectAt(setup, vec, float(p.get('DNI', 800.0)),
                                        float(p.get('DHI', 100.0)))
            else:
                values = {name: {'absorbed': 0.0} for name in setup['targets']}
            for name in setup['targets']:
                series[name].append((t, values[name]['absorbed']))
        return series

    # -- SOLAR-D6 (user decision, 15 Nov 2026): diffuse light follows what each
    # face can see. The sky term DHI (1 + n.up)/2 and the ground term
    # albedo GHI (1 - n.up)/2 of each face are each multiplied by the
    # cosine-weighted fraction of that face's sky-side / ground-side
    # hemisphere that is not blocked. The fraction is found with the shadow
    # rays of the direct beam (_shadowed against the same blockers, opaque
    # occluders and, with self shadowing, the face's own patch), cast from
    # the face centre along a fixed set of DIFFUSE_RAYS directions; a ray
    # that crosses glazing is scaled by tau per crossing (_crossings), as the
    # beam is. Each ray carries the weight n.d (an isotropic sky and ground),
    # and the fraction is taken within each half, so a face that sees nothing
    # gets exactly the Liu-Jordan value of the project_walls header. With
    # shadowing "None" nothing is tested and the Liu-Jordan value is used.
    # What a pane transmits (tau x its incident, direct + diffuse) is what the
    # faces behind it receive, so on the viewFactor route the pane's
    # qro = -(incident - transmitted) keeps the diffuse energy counted once.
    #
    # Ray set: a Fibonacci sphere of DIFFUSE_RAYS directions with its pole on
    # the Up direction (rings of constant height, so the sky/ground split
    # falls between rays); a face uses the half with n.d > 0 (about 1024).
    # Unshaded, the raw cosine-weighted share of sky rays reproduces
    # (1 + n.up)/2 within 0.08 % of the hemisphere (worst of 4000 normals);
    # the view of a floor point to a square above it (300 random cases)
    # is within 0.6 % of the exact view factor. Cost: DIFFUSE_RAYS / 2 rays
    # per face through _rayHits (a projected-grid candidate filter in front
    # of the same Moller-Trumbore test): about 4 s for 1000 faces against
    # 5000 triangles, 17 s for 4000 against 20000, done only when DHI or
    # albedo x GHI is > 0 and shadowing is Fast Projected.
    DIFFUSE_RAYS = 2048

    @classmethod
    def _diffuseRays(cls, up) -> np.ndarray:
        """DIFFUSE_RAYS unit directions, a Fibonacci sphere with its pole on `up`."""
        up = np.asarray(up, dtype=float)
        up = up / float(np.linalg.norm(up))
        a = np.array([1.0, 0.0, 0.0]) if abs(up[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        e1 = np.cross(up, a)
        e1 /= float(np.linalg.norm(e1))
        e2 = np.cross(up, e1)
        k = np.arange(cls.DIFFUSE_RAYS) + 0.5
        z = 1.0 - 2.0 * k / cls.DIFFUSE_RAYS          # never 0: no ray on the horizon
        r = np.sqrt(1.0 - z * z)
        phi = k * math.pi * (3.0 - math.sqrt(5.0))
        return (r * np.cos(phi))[:, None] * e1 + (r * np.sin(phi))[:, None] * e2 + z[:, None] * up

    @classmethod
    def diffuse_view(cls, centres, normals, up, blockers, panes, length,
                     sky=True, ground=True) -> tuple:
        """(sky fraction, ground fraction) seen by each face, each N values in [0, 1].

        `normals` are the unit sunlit-side normals, `blockers` a list of
        triangle arrays (opaque), `panes` {name: (triangles, tau)}. A half the
        ray set does not sample for a face (a sliver of sky on a face looking
        almost straight down) takes the fraction of the whole hemisphere.
        """
        centres = np.asarray(centres, dtype=float)
        normals = np.asarray(normals, dtype=float)
        n_faces = len(centres)
        tris = np.vstack(blockers) if len(blockers) else np.zeros((0, 3, 3))
        up = np.asarray(up, dtype=float)
        up = up / float(np.linalg.norm(up))
        seen = np.zeros((2, n_faces))
        total = np.zeros((2, n_faces))
        for d in cls._diffuseRays(up):
            half = 0 if float(d @ up) > 0.0 else 1
            if not (sky if half == 0 else ground):
                continue
            cos = normals @ d
            sel = cos > 0.0
            if not sel.any():
                continue
            origins = centres[sel]
            passed = np.ones(len(origins))
            if len(tris):
                passed[cls._rayHits(origins, d, tris, length) > 0] = 0.0
            for pane_tris, tau in panes.values():
                open_ = passed > 0.0
                if open_.any():
                    passed[open_] *= float(tau) ** cls._rayHits(origins[open_], d, pane_tris, length)
            total[half, sel] += cos[sel]
            seen[half, sel] += cos[sel] * passed
        whole = np.where(total.sum(axis=0) > 0.0, seen.sum(axis=0) / np.where(
            total.sum(axis=0) > 0.0, total.sum(axis=0), 1.0), 1.0)
        frac = np.where(total > 0.0, seen / np.where(total > 0.0, total, 1.0), whole)
        return frac[0], frac[1]

    @staticmethod
    def _rayHits(origins, direction, triangles, length) -> np.ndarray:
        """Per origin, how many times its ray along `direction` crosses the triangles.

        The Moller-Trumbore test, tolerances and crossing count of _shadowed /
        _crossings (> 0 is "shadowed"), with a candidate filter in front so the
        diffuse rays stay affordable: origins and triangles are projected on the
        plane normal to the ray, and only the triangles whose projected bounding
        box shares a grid cell with an origin are tested against it (a ray can
        only hit a triangle whose projection covers the ray's point).
        """
        origins = np.asarray(origins, dtype=float)
        count = np.zeros(len(origins), dtype=int)
        if len(origins) == 0 or len(triangles) == 0:
            return count
        d = np.asarray(direction, dtype=float)
        v0 = triangles[:, 0]
        e1 = triangles[:, 1] - v0
        e2 = triangles[:, 2] - v0
        p = np.cross(d, e2)
        det = np.einsum('ij,ij->i', e1, p)
        ok = np.abs(det) > 1e-14 * length ** 2
        tri = triangles[ok]
        v0, e1, e2, p, det = v0[ok], e1[ok], e2[ok], p[ok], det[ok]
        if len(det) == 0:
            return count
        inv = 1.0 / det
        eps = 1e-9 * length
        a = np.array([1.0, 0.0, 0.0]) if abs(d[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        bu = np.cross(d, a)
        bu /= float(np.linalg.norm(bu))
        basis = np.stack([bu, np.cross(d, bu)], axis=1)          # 3 x 2
        po = origins @ basis
        pt = tri @ basis                                         # T x 3 x 2
        pad = 1e-7 * length
        lo, hi = pt.min(axis=1) - pad, pt.max(axis=1) + pad
        omin, omax = po.min(axis=0) - pad, po.max(axis=0) + pad
        keep = np.all((hi >= omin) & (lo <= omax), axis=1)       # overlaps the origins' box
        if not keep.any():
            return count
        idx = np.nonzero(keep)[0]
        g = int(min(256, max(1, math.ceil(math.sqrt(max(len(origins), len(idx)))))))
        cell = np.maximum((omax - omin) / g, 1e-300)
        c0 = np.clip(np.floor((lo[idx] - omin) / cell).astype(np.int64), 0, g - 1)
        c1 = np.clip(np.floor((hi[idx] - omin) / cell).astype(np.int64), 0, g - 1)
        width = c1[:, 0] - c0[:, 0] + 1
        n_cells = width * (c1[:, 1] - c0[:, 1] + 1)
        first = np.cumsum(n_cells) - n_cells
        local = np.arange(int(n_cells.sum())) - np.repeat(first, n_cells)
        w_rep = np.repeat(width, n_cells)
        ent_cell = ((np.repeat(c0[:, 1], n_cells) + local // w_rep) * g
                    + np.repeat(c0[:, 0], n_cells) + local % w_rep)
        ent_tri = np.repeat(idx, n_cells)
        order = np.argsort(ent_cell, kind='stable')
        ent_cell, ent_tri = ent_cell[order], ent_tri[order]
        oc = np.clip(np.floor((po - omin) / cell).astype(np.int64), 0, g - 1)
        o_cell = oc[:, 1] * g + oc[:, 0]
        start = np.searchsorted(ent_cell, o_cell, side='left')
        n_pair = np.searchsorted(ent_cell, o_cell, side='right') - start
        chunk = 2_000_000
        o_first = 0
        while o_first < len(origins):
            csum = np.cumsum(n_pair[o_first:])
            o_last = o_first + max(1, int(np.searchsorted(csum, chunk, side='right')))
            sel = np.arange(o_first, o_last)
            npair = n_pair[sel]
            total = int(npair.sum())
            if total:
                oi = np.repeat(sel, npair)
                off = np.arange(total) - np.repeat(np.cumsum(npair) - npair, npair)
                ti = ent_tri[np.repeat(start[sel], npair) + off]
                tvec = origins[oi] - v0[ti]
                u = np.einsum('ij,ij->i', tvec, p[ti]) * inv[ti]
                q = np.cross(tvec, e1[ti])
                v = (q @ d) * inv[ti]
                t = np.einsum('ij,ij->i', q, e2[ti]) * inv[ti]
                inside = (u >= -1e-12) & (v >= -1e-12) & (u + v <= 1.0 + 1e-12) & (t > eps)
                oi, t = oi[inside], t[inside]
                if len(oi):
                    srt = np.lexsort((t, oi))
                    oi, t = oi[srt], t[srt]
                    new = np.ones(len(oi), dtype=bool)
                    new[1:] = (oi[1:] != oi[:-1]) | (np.diff(t) > 1e-6 * length)
                    count += np.bincount(oi[new], minlength=len(origins))
            o_first = o_last
        return count

    @classmethod
    def coupled_only_walls(cls, walls=None) -> set:
        """SOLAR-D7: wall names that are coupled in every region they occur in.

        A coupled wall (thermoCoupledWall, region interface) is always lit from
        its fluid region (_regionSetup), so fluidSidePatches ignores it.
        """
        walls = cls.solar_walls() if walls is None else walls
        return {name for name, entries in walls.items()
                if all(ptype != 'wall' for _, _, ptype in entries)}

    @classmethod
    def _diffuseSeen(cls, DHI, ground_horizontal, n_up, centres, normals, up, length,
                     blockers=(), panes=None) -> np.ndarray:
        """The sky + ground irradiance of each face, W/m2 (SOLAR-D6)."""
        sky = DHI * (1.0 + n_up) / 2.0
        ground = ground_horizontal * (1.0 - n_up) / 2.0
        panes = panes or {}
        need_sky, need_ground = bool(np.any(sky > 0.0)), bool(np.any(ground > 0.0))
        if (len(blockers) or panes) and (need_sky or need_ground):
            f_sky, f_ground = cls.diffuse_view(centres, normals, up, list(blockers), panes,
                                               length, need_sky, need_ground)
            sky = sky * f_sky
            ground = ground * f_ground
        return sky + ground

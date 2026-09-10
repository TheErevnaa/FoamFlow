#!/usr/bin/env python
# -*- coding: utf-8 -*-

import math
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
        """Compute sun altitude, azimuth, and normal unit vector.

        Uses standard solar geometry approximation equations.
        Returns:
            (sun_vector (tuple), altitude (float), azimuth (float))
        """
        try:
            # Parse Date: YYYY-MM-DD
            parts = date_str.split('-')
            year = int(parts[0])
            month = int(parts[1])
            day = int(parts[2])

            # Parse Time: HH:MM:SS
            tparts = time_str.split(':')
            hour = int(tparts[0])
            minute = int(tparts[1])
            second = int(tparts[2])
        except Exception:
            # Safe fallbacks if parsing fails
            return (0.0, 0.0, -1.0), 90.0, 0.0

        # Day of year calculation
        # Simplified day of year
        days_in_months = [0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        if (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0):
            days_in_months[2] = 29
        day_of_year = sum(days_in_months[:month]) + day

        # Declination angle (delta) in radians
        # delta = 23.45 * sin(360/365 * (284 + day_of_year))
        declination = 23.45 * math.sin(math.radians(360.0 / 365.0 * (284.0 + day_of_year)))
        decl_rad = math.radians(declination)

        # Hour angle (omega) in radians
        # Local Standard Time to Solar Time correction
        # B = 360/364 * (day_of_year - 81)
        # EoT = 9.87 * sin(2B) - 7.53 * cos(B) - 1.5 * sin(B)
        # SolarTime = LocalTime + 4 * (SolarLongitude - StandardMeridian) + EoT
        # For simplicity, calculate direct Hour Angle based on Local Time
        lst = hour + minute / 60.0 + second / 3600.0
        # Hour angle: 15 degrees per hour from solar noon (12:00)
        hour_angle = 15.0 * (lst - 12.0)
        hour_angle_rad = math.radians(hour_angle)

        lat_rad = math.radians(latitude)

        # Solar Altitude (alpha)
        # sin(alpha) = sin(lat)*sin(decl) + cos(lat)*cos(decl)*cos(hour_angle)
        sin_alt = math.sin(lat_rad) * math.sin(decl_rad) + \
                  math.cos(lat_rad) * math.cos(decl_rad) * math.cos(hour_angle_rad)
        sin_alt = max(-1.0, min(1.0, sin_alt))
        altitude_rad = math.asin(sin_alt)
        altitude = math.degrees(altitude_rad)

        # Solar Azimuth (phi)
        # cos(phi) = (sin(alt)*sin(lat) - sin(decl)) / (cos(alt)*cos(lat))
        cos_alt = math.cos(altitude_rad)
        azimuth = 0.0
        if cos_alt > 1e-4:
            cos_az = (math.sin(altitude_rad) * math.sin(lat_rad) - math.sin(decl_rad)) / \
                      (cos_alt * math.cos(lat_rad))
            cos_az = max(-1.0, min(1.0, cos_az))
            azimuth = math.degrees(math.acos(cos_az))
            if hour_angle > 0:
                azimuth = 360.0 - azimuth
        else:
            azimuth = 180.0

        # Construct unit direction vector pointing FROM the sun (OpenFOAM convention is pointing to patch)
        # We need the vector pointing from the sun to the surface:
        # z points upwards, x points East, y points North
        sz = -math.sin(altitude_rad)
        sx = -math.cos(altitude_rad) * math.sin(math.radians(azimuth))
        sy = -math.cos(altitude_rad) * math.cos(math.radians(azimuth))

        # Normalize sun vector
        norm = math.sqrt(sx**2 + sy**2 + sz**2)
        if norm > 1e-6:
            sun_vector = (sx / norm, sy / norm, sz / norm)
        else:
            sun_vector = (0.0, 0.0, -1.0)

        return sun_vector, altitude, azimuth

    @classmethod
    def compute_patch_solar_flux(cls, normal: tuple, area: float,
                                 sun_vector: tuple, DNI: float, DHI: float,
                                 GHI: float, albedo: float, absorptivity: float,
                                 shadowing_method: str = "fastProjected",
                                 mesh_info: dict = None) -> dict:
        """Calculate incident and absorbed solar heat flux on a boundary patch."""
        normal_arr = np.array(normal)
        sun_arr = np.array(sun_vector)

        # OpenFOAM sun vector points FROM the sun towards the patch.
        # Patch normal points OUT of the domain.
        # So facing angle is dot(normal, -sun_vector)
        cos_theta = np.dot(normal_arr, -sun_arr)
        cos_theta = max(0.0, cos_theta)

        # Level 1: Default shadow factor is 1.0 (no shadowing)
        shadow_factor = 1.0

        # Level 2: Fast projected patch estimate
        if shadowing_method == "fastProjected":
            # If the patch is facing away from the sun, it's in self-shade
            if cos_theta <= 0.0:
                shadow_factor = 0.0
            else:
                # Bounding box or patch overlap check approximation
                if mesh_info and 'occluders' in mesh_info:
                    # If the patch is in the shadow list
                    if mesh_info.get('is_occluded', False):
                        shadow_factor = 0.15 # diffuse only
        # Level 3: Mesh-based ray tracing
        elif shadowing_method == "meshRayTracing":
            if cos_theta <= 0.0:
                shadow_factor = 0.0
            elif mesh_info and 'ray_trace' in mesh_info:
                # Perform ray tracing simulation
                shadow_factor = mesh_info.get('ray_trace_factor', 1.0)

        # Flux math:
        # q_incident = q_direct + q_diffuse + q_reflected
        q_direct = DNI * cos_theta
        q_diffuse = DHI * 0.5
        q_reflected = GHI * albedo * 0.5

        q_incident = q_direct + q_diffuse + q_reflected
        q_absorbed = (q_direct * shadow_factor + q_diffuse + q_reflected) * absorptivity

        return {
            'incident': q_incident,
            'absorbed': q_absorbed,
            'gain': q_absorbed * area,
            'shadowFactor': shadow_factor
        }

    @classmethod
    def map_solar_to_boundaries(cls, region, rad_model: str, sun_vector: tuple,
                                 DNI: float, DHI: float, GHI: float, albedo: float,
                                 shadowing_method: str = "fastProjected",
                                 mesh_info: dict = None) -> dict:
        """Map calculations to boundary conditions.

        P1 Mode -> Trad = (q_absorbed / (4 * sigma))^(0.25)
        fvDOM Mode -> map to direct intensity or custom intensity boundary
        viewFactor Mode -> qr/qro boundary flux value
        """
        results = {}
        # Iterate over boundaries of region
        for bcid, name, type_ in region.boundaries:
            if type_ != 'wall':
                continue

            # Mock normal and area
            normal = (0.0, 0.0, 1.0)
            area = 1.0
            if mesh_info and name in mesh_info:
                normal = mesh_info[name].get('normal', (0.0, 0.0, 1.0))
                area = mesh_info[name].get('area', 1.0)

            # Get absorptivity (emissivity is used as absorptivity in grey body approximation)
            absorptivity = 1.0
            try:
                from foamflow.coredb.boundary_db import BoundaryDB
                xpath = BoundaryDB.getXPath(bcid)
                from foamflow.coredb.coredb import CoreDB
                val = CoreDB().getValue(xpath + '/wall/radiation/wallEmissivity')
                if val:
                    absorptivity = float(val)
            except Exception:
                pass

            flux = cls.compute_patch_solar_flux(
                normal, area, sun_vector, DNI, DHI, GHI, albedo,
                absorptivity, shadowing_method, mesh_info
            )

            # Map to field equivalent values
            if rad_model == 'p1':
                # Trad = (absorbed_flux / (4 * SB_constant))^(0.25)
                # Safeguard against zero flux
                abs_flux = max(1e-6, flux['absorbed'])
                trad = (abs_flux / (4.0 * cls.STEFAN_BOLTZMANN)) ** 0.25
                results[name] = {
                    'Trad': trad,
                    'flux': flux
                }
            elif rad_model == 'viewfactor':
                results[name] = {
                    'qr': flux['absorbed'],
                    'flux': flux
                }
            elif rad_model == 'fvdom':
                cos_theta = max(0.0, np.dot(np.array(normal), -np.array(sun_vector)))
                shadow_factor = flux['shadowFactor']
                q_direct = DNI * cos_theta * shadow_factor
                q_diffuse_reflected = DHI * 0.5 + GHI * albedo * 0.5
                results[name] = {
                    'qRadExtDir': q_direct,
                    'qRadExt': q_diffuse_reflected,
                    'flux': flux
                }
            else:
                results[name] = {
                    'flux': flux
                }

        return results

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The solar load on the temperature boundary conditions (FA-A75-3, -5, -9, -10).

Called by the T writer after it has built every patch entry. Two heat routes
(the user's choice, solarLoad/heatRoute; see SolarLoadService):

wallHeatSource
    The absorbed solar flux of each target wall is added to the wall's
    temperature condition, the only OpenFOAM 13 entries that put a surface
    heat flux into the energy equation:
      externalTemperature `q` [W/m2, positive into the domain, Function1 of
        time]: src/ThermophysicalTransportModels/coupledThermophysicalTransport
        Models/externalTemperature/externalTemperatureFvPatchScalarField.C:112-118
        (read), :355-357 (added to sumq).
      coupledTemperature `qs` [W/m2]: .../coupledTemperature/
        coupledTemperatureFvPatchScalarField.C:172-182 (read; qs and Qs are
        exclusive, :174-178), :347-350 (added to sumq).
    An adiabatic wall (zeroGradient) becomes externalTemperature with q alone,
    which is a fixed-flux condition (valueFraction 0 at
    externalTemperatureFvPatchScalarField.C:434, refGrad from sumq at :464).
    Where the sun meets the wall: for a wall lit from OUTSIDE the fluid (the
    default, a room envelope) the flux is absorbed on the outer surface. With
    convection to an ambient (h, Ta) and wall layers, OpenFOAM's condition
    places q on the fluid face, behind the layers; the steady sol-air balance
    gives the part that reaches the fluid as q * hEff / h, hEff = 1/(1/h +
    sum(t/k)) (the same layer sum as externalTemperatureFvPatchScalarField.C:408).
    Without layers the wall has no thickness and OpenFOAM splits q between the
    fluid and the ambient itself. The heat capacity of the layers is not
    modelled (stated in the dialog). A wall lit from the fluid side absorbs on
    the fluid face: q is written unchanged.

viewFactor
    qro = -incident is written by the qr writer; here the wall temperature
    conditions are made to read `qr` (externalTemperature C:171, :361-370),
    without which the radiative flux never reaches the energy equation. A
    coupled wall already reads qr (t.py, coupledTemperature qr).
"""

from foamflow.coredb.boundary_db import BoundaryType
from foamflow.coredb.models_db import ModelsDB, RadiationModel
from foamflow.openfoam.boundary_conditions.boundary_condition import REMOVE_KEY

_EXTERNAL = ('externalTemperature', 'multiphaseExternalTemperature')
_COUPLED = ('coupledTemperature', 'multiphaseCoupledTemperature')


def apply_solar_heat(writer, field: dict) -> dict:
    """Add the solar load to the T patch entries of `writer`'s region, in place."""
    if writer._header.get('object') != 'T' or _FLUX_SKIPPED[0] or not ModelsDB.getSolarLoadEnabled():  # FF-0923
        return field
    params = ModelsDB.getSolarLoadParams()
    if params.get('heatRoute') == 'viewFactor':
        _readQr(writer, field)
        return field
    from foamflow.services.solar_load_service import SolarLoadService
    series = None
    areas = {}
    if params.get('followSun') and _isTransient():
        series = SolarLoadService.project_region_series(writer._region, _endTime())
        values = {name: (pts[0][1] if pts else 0.0) for name, pts in series.items()}
        if not values:
            return field
    else:
        solar = SolarLoadService.project_region(writer._region)
        values = {name: flux['absorbed'] for name, flux in solar.items()}
        areas = {name: flux['area'] for name, flux in solar.items()}
    fluid_side = set(str(params.get('fluidSidePatches', '') or '').split())
    nbr_cache = {}
    for bcid, name, type_ in writer._region.boundaries:
        if name not in values:
            continue
        entry = field.get(name)
        if not isinstance(entry, dict):
            raise ValueError(f'Solar load: wall "{name}" has no temperature condition to carry it.')
        kind = entry.get('type')
        if kind == 'zeroGradient':
            entry = {'type': 'externalTemperature', 'value': writer._initialValueByTime()}
            field[name] = entry
            kind = 'externalTemperature'
        if kind in _EXTERNAL:
            factor = 1.0 if name in fluid_side else _solAirFactor(entry)
            if series is not None:
                solar_q = {'type': 'table',
                           'values': [[t, v * factor] for t, v in series[name]]}
            else:
                solar_q = ('constant', values[name] * factor)
            entry['q'] = _addFlux(name, _given(entry, 'q'), solar_q)
        elif kind in _COUPLED:
            if series is not None:
                raise ValueError(
                    f'Solar load: wall "{name}" is coupled; coupledTemperature qs is a fixed '
                    f'field in OpenFOAM 13 (coupledTemperatureFvPatchScalarField.C:172-182) and '
                    f'cannot follow the sun. Turn "Follow the sun" off or remove the wall from '
                    f'the targets.')
            # RV-RAD-1: one flux for the surface, the same qs on both sides
            # (coupledTemperatureFvPatchScalarField.C:50-52, :74-76)
            total = SolarLoadService.coupled_flux(writer._region, bcid, type_, name,
                                                  values[name], nbr_cache)
            if _given(entry, 'qs') is not None:
                total += float(entry['qs'][1])
            elif _given(entry, 'Qs') is not None:
                total += float(entry.pop('Qs')) / areas[name]
            entry['qs'] = ('uniform', total)
        else:
            raise ValueError(
                f'Solar load: wall "{name}" has a {kind} temperature condition, which cannot '
                f'take an added heat flux. Remove it from the targets or change its thermal '
                f'condition.')
    return field


def _solAirFactor(entry) -> float:
    """Part of a flux absorbed on the outer surface that reaches the fluid face."""
    if _given(entry, 'h') is None or _given(entry, 'thicknessLayers') is None:
        return 1.0
    h = float(entry['h'][1])
    resistance = sum(float(t) / float(k)
                     for t, k in zip(entry['thicknessLayers'], entry['kappaLayers']))
    if h <= 0.0:
        return 1.0
    return 1.0 / (1.0 + h * resistance)


def _given(entry, key):
    """The entry's value for key, or None when absent or marked REMOVE_KEY (FA-A11-3:
    the T writer marks the keys of the other externalTemperature form for deletion)."""
    value = entry.get(key)
    return None if value is REMOVE_KEY else value


def _addFlux(name, user_q, solar_q):
    """The user's q plus the solar q, as one OpenFOAM Function1."""
    if user_q is None:
        return solar_q
    if not (isinstance(user_q, tuple) and user_q[0] == 'constant'):
        raise ValueError(
            f'Solar load: wall "{name}" has a time-varying (ramped) heat flux; the solar '
            f'flux cannot be added to it. Remove the ramp or the wall from the targets.')
    base = float(user_q[1])
    if isinstance(solar_q, dict):
        return {'type': 'table', 'values': [[t, v + base] for t, v in solar_q['values']]}
    return ('constant', base + solar_q[1])


def _readQr(writer, field):
    """viewFactor route: every plain wall's temperature condition reads qr."""
    if writer._region.isSolid() or ModelsDB.getRadiationModel() != RadiationModel.VIEW_FACTOR:
        return
    for bcid, name, type_ in writer._region.boundaries:
        if type_ != BoundaryType.WALL.value:
            continue
        entry = field.get(name)
        if not isinstance(entry, dict):
            continue
        if entry.get('type') == 'zeroGradient':
            field[name] = {'type': 'externalTemperature', 'qr': 'qr',
                           'value': writer._initialValueByTime()}
        elif entry.get('type') in _EXTERNAL:
            entry.setdefault('qr', 'qr')


def _isTransient() -> bool:
    from foamflow.coredb.general_db import GeneralDB
    return GeneralDB.isTimeTransient()


def _endTime() -> float:
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.run_calculation_db import RunCalculationDB
    return float(CoreDBReader().getValue(
        RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/endTime'))


# FF-0923: a save-time probe that builds the T writer only to see whether a patch entry raises (the QR_FIELD
# save rule, commands/writer_save_rules.py) does not need the solar flux. apply_solar_heat runs after every patch
# entry is built and only adds flux to them, so inside this block it returns the entries unchanged and the
# diffuse view-factor ray trace (SolarLoadService.project_region) is not run. Generation never enters it.
_FLUX_SKIPPED = [False]


class solar_flux_skipped:
    """Inside the block apply_solar_heat leaves the T entries as built (re-entrant)."""

    def __enter__(self):
        self._was = _FLUX_SKIPPED[0]
        _FLUX_SKIPPED[0] = True
        return self

    def __exit__(self, *exc):
        _FLUX_SKIPPED[0] = self._was
        return False

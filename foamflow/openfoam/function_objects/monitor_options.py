# -*- coding: utf-8 -*-
"""Optional v13 keywords of the dedicated monitors (R2-fix5 GFOS).

A monitor's `options` dict (stored as the optional <options> JSON leaf) holds only what the user
changed; an empty dict writes exactly what the monitor wrote before.

  forces / forceCoeffs   MA-048  forcesBase.C:62-65,644-653,690,700-752
      binData {nBin, direction, cumulative}, porosity, directForceDensity (+ fD)
  surfaceFieldValue      MA-041, BFS-082, MA-047  surfaceFieldValue.C:59-66,550-551,619-632,665-672
      faceZone <name> | patches (..) in place of patch; writeNumberOfFaces, writeArea; weightFields
  volFieldValue          BFS-082, MA-047  volFieldValue.C:209-210,251-262
      writeNumberOfCells, writeVolume; scaleFactor; weightFields
"""
from __future__ import annotations

FORCES_KEYS = ('binData', 'porosity', 'directForceDensity', 'fD', 'log')
SURFACE_KEYS = ('faceZone', 'patches', 'writeNumberOfFaces', 'writeArea', 'weightFields', 'log')
VOLUME_KEYS = ('writeNumberOfCells', 'writeVolume', 'scaleFactor', 'weightFields', 'log')


def _yes(options: dict, key: str) -> bool:
    return bool(options.get(key))


def applyForcesOptions(data: dict, options: dict | None) -> dict:
    """Add binData / porosity / directForceDensity / fD to a forces or forceCoeffs entry."""
    options = options or {}
    bins = options.get('binData')
    if bins:
        nBin = int(bins.get('nBin', 0))
        if nBin < 0:
            raise ValueError('binData nBin must be zero or greater')  # forcesBase.C:707
        direction = [float(v) for v in bins.get('direction', [1, 0, 0])]
        if nBin > 1 and not any(direction):
            raise ValueError('binData direction must not be the zero vector')  # divided by its magnitude
        data['binData'] = {'nBin': nBin, 'direction': direction,
                           'cumulative': 'true' if bins.get('cumulative') else 'false'}
    if _yes(options, 'porosity'):
        data['porosity'] = 'true'
    if _yes(options, 'directForceDensity'):
        data['directForceDensity'] = 'true'
        if options.get('fD') and options['fD'] != 'fD':
            data['fD'] = str(options['fD'])
    _log(data, options)
    return data


def applySurfaceOptions(data: dict, options: dict | None) -> dict:
    """Face-zone / multi-patch selection, optional columns and several weight fields of a surfaceFieldValue."""
    options = options or {}
    if (zone := str(options.get('faceZone') or '').strip()) and 'patch' in data:
        del data['patch']  # one selection key only (selectionTypeNames.select)
        data['faceZone'] = zone
    elif (patches := [str(p) for p in options.get('patches') or [] if str(p)]) and 'patch' in data:
        del data['patch']
        data['patches'] = patches
    for key in ('writeNumberOfFaces', 'writeArea'):
        if _yes(options, key):
            data[key] = 'true'
    _weights(data, options)
    _log(data, options)
    return data


def applyVolumeOptions(data: dict, options: dict | None) -> dict:
    options = options or {}
    for key in ('writeNumberOfCells', 'writeVolume'):
        if _yes(options, key):
            data[key] = 'true'
    if (scale := options.get('scaleFactor')) not in (None, '', 1, 1.0):
        data['scaleFactor'] = float(data.get('scaleFactor', 1.0)) * float(scale)   # RV-MON-3: x rhoInf, not over it
    _weights(data, options)
    _log(data, options)
    return data


def _weights(data: dict, options: dict) -> None:
    """`weightFields (a b ..)` replaces the single weightField (surfaceFieldValue.C:665-672)."""
    if weights := [str(w) for w in options.get('weightFields') or [] if str(w)]:
        data.pop('weightField', None)
        data['weightFields'] = weights


def _log(data: dict, options: dict) -> None:
    """`log true` writes the monitor's values to the solver log (functionObject.C:149, default false here)."""
    if _yes(options, 'log'):
        data['log'] = 'true'


# -*- coding: utf-8 -*-
"""The v13 function-object templates the Custom function object monitor starts from (GW.7 n2).

``custom.STARTERS`` had 13 templates; this module adds the other ones of v13
``etc/caseDicts/functions``, each with its ``.cfg`` resolved, minus the ``type``
and ``libs`` lines, and with a usable value (a patch ``inlet``, the fields ``U p``)
in place of each ``<placeholder>``. ``wallsSurface`` is the case file of the ballValve
tutorials (incompressibleFluid/ballValve/system/wallsSurface).

Templates left out, because a run cannot use them:
  massFractions                            massFractions.C:78-84 stops when the thermo holds the mass fractions
  populationBalanceSet[Phase]SizeDistribution  ...SetSizeDistribution.C:98-105: not executed at run time
  dsmcFields                               v13 foamRun has no DSMC solver module
  particles                                parcelCloudList 'clouds' is already built by the case's own clouds fvModel
  scalarTransport, phaseScalarTransport    written, with the 0/ field they read, by User-Defined Scalars
  wallBoilingProperties                    no v13 source registers the type
Every other template without a starter has a typed monitor with the same entries.
"""
from __future__ import annotations

_FIELD = 'writeControl    timeStep;\nwriteInterval   1;\nwriteFields     false;\n'      # surfaceValue.cfg / volValue.cfg
_WRITE = 'executeControl  writeTime;\nwriteControl    writeTime;\n'
_STREAM = (_WRITE + 'setFormat       vtk;\nlifeTime        10000;\nnSubCycle       5;\n'     # streamlines.cfg
           'cloudName       particleTracks;\ndirection       both;\nfields          (U p);\n')
_SURFACE = 'writeControl    writeTime;\nsurfaceFormat   vtk;\n'                               # surface.cfg
_LAYER = 'writeControl    writeTime;\nwriteInterval   1;\nsetFormat       raw;\nfields          (U);\n'
_TRI = ('sampledSurface\n{\n    type        triSurface;\n    surface     surface.stl;\n    source      cells;\n'
        '    interpolate true;\n}\n')


def _graph(kind: str) -> str:
    return ('writeControl    writeTime;\ninterpolationScheme cellPoint;\nsetFormat       raw;\nfields          (U);\n'
            f'sets\n{{\n    line\n    {{\n        type    {kind};\n        axis    distance;\n'
            '        start   (0 0 0);\n        end     (1 0 0);\n    }\n}\n')


def _probes(body: str) -> str:
    return (_WRITE + 'interpolationScheme cellPoint;\nsetFormat       raw;\nfields          (U p);\n'
            f'sets\n{{\n    points\n    {{\n{body}    }}\n}}\n')


def _cell(operation: str) -> tuple:
    return 'volFieldValue', f'{_FIELD}cellZone        all;\noperation       {operation};\nfields          (p);\n'


def _patch(operation: str) -> tuple:
    return 'surfaceFieldValue', f'{_FIELD}patch           inlet;\nfields          (p);\noperation       {operation};\n'


def _delta(one: str, two: str) -> tuple:
    def region(name, body):
        inner = ''.join(f'    {line}\n' for line in (
            'type            surfaceFieldValue;\n' + _FIELD + 'operation       areaAverage;\nfields          (p);\n'
            + body).splitlines())
        return f'{name}\n{{\n{inner}}}\n'
    return 'fieldValueDelta', ('writeControl    timeStep;\nwriteInterval   1;\noperation       subtract;\n'
                               + region('region1', one) + region('region2', two))


# group title -> the starters of it, those of custom.STARTERS included (the groups are v13's folders)
GROUPS: dict[str, tuple] = {
    'Volume values': ('cellMax', 'cellMaxMag', 'cellMin', 'cellMinMag', 'volAverage', 'volIntegrate'),
    'Surface values': ('faceZoneAverage', 'faceZoneFlowRate', 'patchAverage', 'patchDifference', 'patchFlowRate',
                       'patchIntegrate', 'triSurfaceAverage', 'triSurfaceDifference', 'triSurfaceVolumetricFlowRate'),
    'Surfaces': ('cutPlaneSurface', 'isoSurface', 'patchSurface', 'wallsSurface'),
    'Streamlines': ('streamlinesLine', 'streamlinesPatch', 'streamlinesPoints', 'streamlinesSphere'),
    'Graphs': ('graphCell', 'graphCellFace', 'graphCutLayerAverage', 'graphFace', 'graphLayerAverage',
               'graphPatchCutLayerAverage', 'graphUniform'),
    'Probes': ('boundaryProbes', 'internalProbes'),
    'Forces': ('forceCoeffsCompressible', 'forceCoeffsIncompressible', 'forcesCompressible', 'forcesIncompressible'),
    'Pressure': ('staticPressureIncompressible', 'totalPressureCompressible', 'totalPressureIncompressible'),
    'Fields': ('components', 'cylindrical', 'enstrophy', 'mag', 'tr', 'uniform'),
    'Motion state': ('rigidBodyState', 'sixDoFRigidBodyState'),
    'Multiphase': ('phaseMap',),
    'Control and code': ('coded', 'writeObjects'),
}

_COEFFS = ('writeControl    timeStep;\nwriteInterval   1;\npatches         (walls);\n{rho}magUInf         1;\n'
           'lRef            1;\nAref            1;\nCofR            (0 0 0);\nliftDir         (0 1 0);\n'
           'dragDir         (1 0 0);\npitchAxis       (0 0 1);\n')
_FORCES = ('writeControl    timeStep;\nwriteInterval   1;\npatches         (walls);\n{rho}CofR            (0 0 0);\n')

TEMPLATES: dict[str, tuple[str, str]] = {
    # volFieldValue/*.cfg + volValue.cfg
    'cellMax': _cell('max'),
    'cellMaxMag': _cell('maxMag'),
    'cellMin': _cell('min'),
    'cellMinMag': _cell('minMag'),
    'volAverage': _cell('volAverage'),
    'volIntegrate': _cell('volIntegrate'),
    # surfaceFieldValue/* + patchValue.cfg, faceZoneValue.cfg, triSurfaceValue.cfg, surfaceDifference.cfg
    'faceZoneAverage': ('surfaceFieldValue', (
        f'{_FIELD}faceZone        faceZone1;\nfields          (p);\noperation       areaAverage;\n')),
    'faceZoneFlowRate': ('surfaceFieldValue', (
        f'{_FIELD}faceZone        faceZone1;\nfields          (phi);\noperation       orientedSum;\n')),
    'patchAverage': _patch('areaAverage'),
    'patchIntegrate': _patch('areaIntegrate'),
    'patchDifference': _delta('patch           inlet;\n', 'patch           outlet;\n'),
    'triSurfaceAverage': ('surfaceFieldValue', f'{_FIELD}fields          (p);\noperation       areaAverage;\n{_TRI}'),
    'triSurfaceDifference': _delta(_TRI, _TRI.replace('surface.stl', 'surface2.stl')),
    'triSurfaceVolumetricFlowRate': ('surfaceFieldValue', (
        f'{_FIELD}fields          (U);\noperation       areaNormalIntegrate;\n{_TRI}')),
    # surface/* + surface.cfg
    'isoSurface': ('surfaces', (
        f'{_SURFACE}interpolationScheme cellPoint;\nfields          (U p);\nsurfaces\n{{\n    isoSurface\n    {{\n'
        '        type        isoSurface;\n        interpolate true;\n        isoField    p;\n'
        '        isoValue    0;\n    }\n}\n')),
    'patchSurface': ('surfaces', (
        f'{_SURFACE}interpolationScheme cellPoint;\nfields          (U p);\nsurfaces\n{{\n    patch\n    {{\n'
        '        type        patch;\n        interpolate true;\n        patches     (inlet);\n    }\n}\n')),
    # the case's own file; no fields: the geometry of the walls at each write time
    'wallsSurface': ('surfaces', (
        f'{_SURFACE}interpolationScheme cell;\nfields          ();\nsurfaces\n{{\n    walls\n    {{\n'
        '        type        patch;\n        interpolate false;\n        patches     (walls);\n    }\n}\n')),
    # streamlines/* + streamlines.cfg
    'streamlinesPatch': ('streamlines', (
        f'{_STREAM}seedSampleSet\n{{\n    type        boundaryRandom;\n    patches     (inlet);\n'
        '    nPoints     10;\n}\n')),
    'streamlinesPoints': ('streamlines', (
        f'{_STREAM}seedSampleSet\n{{\n    type        points;\n    points      ((0 0 0));\n    ordered     yes;\n}}\n')),
    'streamlinesSphere': ('streamlines', (
        f'{_STREAM}seedSampleSet\n{{\n    type        sphereRandom;\n    centre      (0 0 0);\n'
        '    radius      0.1;\n    nPoints     10;\n}\n')),
    # graphs/* + graph.cfg
    'graphCellFace': ('sets', _graph('lineCellFace')),
    'graphFace': ('sets', _graph('lineFace')),
    'graphCutLayerAverage': ('cutLayerAverage', (
        f'{_LAYER}cellZone        all;\ndirection       (1 0 0);\nnPoints         100;\ninterpolate     no;\n'
        'axis            default;\n')),
    'graphLayerAverage': ('layerAverage', (
        f'{_LAYER}patches         (inlet);\nzones           ();\naxis            distance;\nsymmetric       false;\n')),
    'graphPatchCutLayerAverage': ('patchCutLayerAverage', (
        f'{_LAYER}patch           inlet;\ndirection       (0 1 0);\nnPoints         100;\ninterpolate     no;\n'
        'axis            default;\n')),
    # probes/*
    'boundaryProbes': ('sets', _probes(
        '        type        boundaryPoints;\n        axis        xyz;\n        points      ((0 0 0));\n'
        '        maxDistance 0.01;\n        patches     (".*");\n')),
    'internalProbes': ('sets', _probes(
        '        type        points;\n        axis        xyz;\n        points      ((0 0 0));\n        ordered     no;\n')),
    # forces/* + forces.cfg, forceCoeffs.cfg
    'forcesCompressible': ('forces', _FORCES.format(rho='')),
    'forcesIncompressible': ('forces', _FORCES.format(rho='rho             rhoInf;\nrhoInf          1;\n')),
    'forceCoeffsCompressible': ('forceCoeffs', _COEFFS.format(rho='rhoInf          1;\n')),
    'forceCoeffsIncompressible': ('forceCoeffs', _COEFFS.format(rho='rho             rhoInf;\nrhoInf          1;\n')),
    # pressure/* + pressure.cfg
    'staticPressureIncompressible': ('pressure', (
        f'{_WRITE}calcTotal       no;\ncalcCoeff       no;\nrho             rhoInf;\nrhoInf          1;\n')),
    'totalPressureCompressible': ('pressure', f'{_WRITE}calcTotal       yes;\ncalcCoeff       no;\npRef            0;\n'),
    'totalPressureIncompressible': ('pressure', (
        f'{_WRITE}calcTotal       yes;\ncalcCoeff       no;\nrho             rhoInf;\nrhoInf          1;\n'
        'pRef            0;\n')),
    # fields/*, fieldsOperations/uniform
    'components': ('components', f'field           U;\n{_WRITE}'),
    'mag': ('mag', f'field           U;\n{_WRITE}'),
    'uniform': ('uniform', (
        'fieldType       volScalarField;\nfield           uniformField;\ndimensions      [0 0 0 0 0 0 0];\n'
        f'value           0;\n{_WRITE}')),
}


# v13 ships one template per pressure kind: the Incompressible ones name a constant density (rho rhoInf) for a
# kinematic p, the Compressible ones read the rho field, which the kinematic modules do not register.
KINEMATIC_ONLY = ('forceCoeffsIncompressible', 'forcesIncompressible', 'staticPressureIncompressible',
                  'totalPressureIncompressible')
DENSITY_ONLY = ('forceCoeffsCompressible', 'forcesCompressible', 'totalPressureCompressible')


def groupOf(name: str) -> str:
    """The group title of a starter."""
    return next((title for title, names in GROUPS.items() if name in names), '')

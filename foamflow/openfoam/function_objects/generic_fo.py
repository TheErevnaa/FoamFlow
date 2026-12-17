# -*- coding: utf-8 -*-
"""Typed function objects of OpenFOAM v13 (R2-fix5 KFOS, BFS-083 / BFS-084).

Every v13 function-object type that was reachable only through the Custom raw body now has a
dedicated Function Objects entry whose form is generated from the table below.  A ``Key`` is one
keyword the v13 constructor / ``read()`` of the type looks up; the citation of each type names the
source file.  Nothing else is offered: a keyword the v13 source does not read is not in the form.

The same table drives the two sampling objects ``sets`` and ``surfaces`` (BFS-083): the variant
picks one of the v13 ``sampledSet`` / ``sampledSurface`` types (src/sampling/sampledSet/*,
src/sampling/sampledSurface/*) and the form shows the keys that variant reads.

Options of a monitor: ``{'params': {keyword: value}, 'variant': <type>, 'itemName': <set name>}``.
Texts stay texts until ``genericEntries`` converts them, so the dialog round-trips what was typed.
A keyword equal to its v13 default and not required is left out (the v13 default applies).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_WORD = re.compile(r'^[A-Za-z_][A-Za-z0-9_.:+-]*$')
_INT = re.compile(r'^[+-]?\d+$')
_NUM = re.compile(r'^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$')

# v13 writers: sampling/sampledSet/writers (none writes nothing), sampling/sampledSurface/writers
SET_FORMATS = ('raw', 'gnuplot', 'csv', 'vtk', 'ensight', 'none')      # none: noSetWriter.H:56 writes nothing
# the proxy writers (surfaceWriter.C:86-90) write the surface geometry only, through MeshedSurfaceProxy
# (src/surfMesh/surfaceFormats/*/*RunTime.C): ac inp obj off ofs smesh stl stlb tri wrl x3d
SURFACE_FORMATS = ('vtk', 'raw', 'ensight', 'foam', 'ac', 'inp', 'obj', 'off', 'ofs', 'smesh', 'stl', 'stlb', 'tri', 'wrl', 'x3d')
FIELD_SURFACE_FORMATS = ('vtk', 'raw', 'ensight', 'foam')      # the writers that write field values
# coordSet::axisTypeNames_ (src/sampling/coordSet/coordSet.C:32-40)
AXES = ('', 'xyz', 'x', 'y', 'z', 'distance')
STOP_ACTIONS = ('', 'noWriteNow', 'writeNow', 'nextWrite')
_NL = chr(10)
_NEWLINES = chr(13) + chr(10)


class GenericFoError(ValueError):
    pass


@dataclass(frozen=True)
class Key:
    name: str
    kind: str = 'word'        # word words scalar int vector ivector box bool choice raw strings pairs merge
    default: object = None    # the v13 default (shown, not written unless required)
    required: bool = False
    choices: tuple = ()
    label: str = ''
    help: str = ''

    @property
    def text(self) -> str:
        return self.label or self.name


def K(name, kind='word', default=None, required=False, choices=(), label='', help=''):
    return Key(name, kind, default, required, tuple(choices), label, help)


@dataclass(frozen=True)
class GenericSpec:
    key: str
    type: str
    display: str
    description: str
    keys: tuple = ()
    cite: str = ''
    variants: dict = field(default_factory=dict)   # variant -> keys   (sets / surfaces)
    variantLabel: str = ''
    itemLabel: str = ''
    library: str = ''


_RESULT = K('result', help='Name of the field written (default: the v13 name of the object).')
_PHASE = K('phase', help='Phase of a multiphase case (empty: single phase).')


def _expr(name, desc, cite, field_default=None, extra=(), field_required=None):
    required = field_default is None if field_required is None else field_required
    return GenericSpec(
        name, name, name, desc,
        (K('field', default=field_default, required=required, label='Field'), _RESULT) + tuple(extra), cite)


def _fields_expr(name, desc):
    return GenericSpec(name, name, name, desc,
                       (K('fields', 'words', required=True, label='Fields (two or more)'), _RESULT),
                       'src/functionObjects/field/fieldsExpression/fieldsExpression.C:112-119')


_FE = 'src/functionObjects/field/fieldExpression/fieldExpression.C:52-56'

_SPECS: list[GenericSpec] = [
    # ---- field expressions (fieldExpression: field [+ result]) ---------------------------------
    _expr('Lambda2', 'Second eigenvalue of S^2 + Omega^2 (vortex identification).',
          'src/functionObjects/field/Lambda2/Lambda2.C:90 (default field U)', 'U'),
    _expr('PecletNo', 'Cell Peclet number from the flux.',
          'src/functionObjects/field/PecletNo/PecletNo.C:94 (default field phi)', 'phi'),
    _expr('blendingFactor', 'Blending factor of a convection scheme for a field.',
          'src/functionObjects/field/blendingFactor/blendingFactor.C:68,84', None,
          (K('phi', default='phi', help='Name of the flux field.'),)),
    _expr('ddt', 'Time derivative of a field.', 'src/functionObjects/field/ddt/ddtTemplates.C:38'),
    _expr('div', 'Divergence of a field.', 'src/functionObjects/field/div/divTemplates.C:38'),
    _expr('grad', 'Gradient of a field.', 'src/functionObjects/field/grad/gradTemplates.C:38'),
    _expr('magSqr', 'Square of the magnitude of a field.', 'src/functionObjects/field/magSqr/magSqrTemplates.C:39'),
    _expr('reconstruct', 'Reconstruct a cell field from a face flux field.',
          'src/functionObjects/field/reconstruct/reconstructTemplates.C:52'),
    _expr('surfaceInterpolate', 'Linear interpolation of a field to the faces.',
          'src/functionObjects/field/surfaceInterpolate/surfaceInterpolateTemplates.C:39'),
    _expr('volField', 'Convert a volume-internal field to a volume field.',
          'src/functionObjects/field/volField/volFieldTemplates.C:43'),
    _expr('enstrophy', 'Enstrophy of a velocity field.', 'src/functionObjects/field/enstrophy/enstrophy.C:82 (default U)', 'U'),
    _expr('flowType', 'Flow type indicator (-1 rotational, 0 simple shear, 1 extensional).',
          'src/functionObjects/field/flowType/flowType.C:94 (default U)', 'U'),
    _expr('streamFunction', 'Stream function from the flux field.',
          'src/functionObjects/field/streamFunction/streamFunction.C:441 (default phi)', 'phi'),
    _expr('tr', 'Trace of a tensor field.', 'src/functionObjects/field/tr/tr.C:105'),
    _expr('log', 'Natural logarithm of a scalar field.', 'src/functionObjects/field/log/log.C:99,118-124', None,
          (K('clip', 'scalar', help='Values below this are clipped before the logarithm.'),
           K('checkDimensions', 'bool', True, help='Refuse a dimensioned field.'))),
    _expr('randomise', 'Add a random perturbation to a field.',
          'src/functionObjects/field/randomise/randomise.C:69,85', None,
          (K('magPerturbation', 'scalar', required=True, label='Perturbation magnitude'),)),
    _expr('cylindrical', 'Transform a vector field to (or from) cylindrical components.',
          'src/functionObjects/field/cylindrical/cylindricalFunctionObject.C:121-140', None,
          (K('origin', 'vector', required=True), K('axis', 'vector', required=True),
           K('toCartesian', 'bool', False, label='To Cartesian'))),
    _expr('specieFlux', 'Total flux of a species.', 'src/functionObjects/field/specieFlux/specieFlux.C:168', None,
          (K('schemesField', default='Yi', help='Field whose schemes discretise the flux.'),)),
    _expr('specieAdvectiveFlux', 'Advective flux of a species.', 'src/functionObjects/field/specieFlux/specieFlux.C:168', None,
          (K('schemesField', default='Yi', help='Field whose schemes discretise the flux.'),)),
    _expr('specieDiffusiveFlux', 'Diffusive flux of a species.', 'src/functionObjects/field/specieFlux/specieFlux.C:168', None,
          (K('schemesField', default='Yi', help='Field whose schemes discretise the flux.'),)),
    _fields_expr('add', 'Sum of fields.'),
    _fields_expr('subtract', 'Difference of fields (first minus the others).'),
    _fields_expr('multiply', 'Product of fields.'),
    _fields_expr('divide', 'Quotient of fields (first divided by the others).'),
    GenericSpec('fieldCoordinateSystemTransform', 'fieldCoordinateSystemTransform', 'fieldCoordinateSystemTransform',
                'Transform fields to another coordinate system.',
                (K('fields', 'words', required=True),
                 K('coordinateSystem', 'raw', required=True, label='Coordinate system',
                   help='A dictionary, for example { type cartesian; origin (0 0 0); coordinateRotation { type axesRotation; e1 (1 0 0); e3 (0 0 1); } }')),
                'src/functionObjects/field/fieldCoordinateSystemTransform/fieldCoordinateSystemTransform.C:59,95'),
    GenericSpec('comfort', 'comfort', 'comfort', 'Thermal comfort: PMV, PPD and draught rate (DIN ISO EN 7730).',
                (K('clothing', 'scalar', 0), K('metabolicRate', 'scalar', 0.8), K('extWork', 'scalar', 0),
                 K('Trad', 'scalar', help='Radiation temperature (default: the air temperature).'),
                 K('relHumidity', 'scalar', 50, help='Relative humidity in percent (comfort.C:273-277 divides by 100; the unset default is 0.5 as a fraction = 50 %).'),
                 K('pSat', 'scalar', 0, help='Saturation pressure of water [Pa]; 0 (the comfort.C:243 default) means it is calculated from the temperature (comfort.C:116).'),
                 K('tolerance', 'scalar', 1e-4),
                 K('maxClothIter', 'int', 100), K('meanVelocity', 'bool', False)),
                'src/functionObjects/field/comfort/comfort.C:264-282'),
    GenericSpec('histogram', 'histogram', 'histogram', 'Histogram of a field.',
                (K('field', required=True), K('max', 'scalar', required=True), K('min', 'scalar', 0),
                 K('nBins', 'int', required=True), K('setFormat', 'choice', 'raw', True, SET_FORMATS)),
                'src/functionObjects/field/histogram/histogram.C:69-74'),
    GenericSpec('interfaceHeight', 'interfaceHeight', 'interfaceHeight',
                'Height of the interface above a set of locations.',
                (K('alpha', default='alpha', help='Name of the alpha field.'), K('liquid', 'bool', True),
                 K('locations', 'raw', required=True, help='List of points, for example ((0 0 0) (10 0 0))'),
                 K('interpolationScheme', help='Interpolation scheme (v13 default: cellPoint).')),
                'src/functionObjects/field/interfaceHeight/interfaceHeight.C:244-247'),
    GenericSpec('layerAverage', 'layerAverage', 'layerAverage', 'Average of fields over mesh layers.',
                (K('patches', 'words', help='Patches the layers start from.'), K('zones', 'words', help='Face zones the layers start from.'),
                 K('symmetric', 'bool', False), K('axis', 'choice', '', False, AXES), K('fields', 'words', required=True),
                 K('weightFields', 'words'), K('setFormat', 'choice', 'raw', True, SET_FORMATS)),
                'src/functionObjects/field/layerAverage/layerAverage.C:240-279'),
    GenericSpec('patchCutLayerAverage', 'patchCutLayerAverage', 'patchCutLayerAverage',
                'Average of fields over layers cut from a patch (a direction or a distance field).',
                (K('patch', required=True), K('direction', 'vector', help='Layer direction (give this or a distance field).'),
                 K('distance', help='Name of a distance field (give this or a direction).'),
                 K('nPoints', 'int', required=True, label='Number of layers'), K('interpolate', 'bool', False),
                 K('fields', 'words', required=True), K('axis', 'choice', '', False, AXES),
                 K('setFormat', 'choice', 'raw', True, SET_FORMATS), K('nOptimiseIter', 'int', 2)),
                'src/functionObjects/field/patchCutLayerAverage/patchCutLayerAverage.C:745-786'),
    GenericSpec('nearWallFields', 'nearWallFields', 'nearWallFields', 'Sample fields at a distance from walls.',
                (K('fields', 'pairs', required=True, help='Pairs "field sampledName", one per line, for example U UNear'),
                 K('patches', 'words', required=True), K('distance', 'scalar', required=True)),
                'src/functionObjects/field/nearWallFields/nearWallFields.C:219-221'),
    GenericSpec('processorField', 'processorField', 'processorField', 'Write the processor id as a field.', (),
                'src/functionObjects/field/processorField/processorField.C:95'),
    GenericSpec('regionSizeDistribution', 'regionSizeDistribution', 'regionSizeDistribution',
                'Size distribution of the regions of a phase (droplets, bubbles).',
                (K('alpha', required=True, label='Phase fraction field'), K('patches', 'words', required=True),
                 K('threshold', 'scalar', required=True), K('maxDiameter', 'scalar', required=True),
                 K('minDiameter', 'scalar'), K('nBins', 'int', required=True), K('fields', 'words', required=True),
                 K('setFormat', 'choice', 'raw', True, SET_FORMATS)),
                'src/functionObjects/field/regionSizeDistribution/regionSizeDistribution.C:365-374'),
    GenericSpec('shearStress', 'shearStress', 'shearStress', 'Shear stress field.', (_PHASE,),
                'src/functionObjects/field/shearStress/shearStress.C:79'),
    GenericSpec('totalEnthalpy', 'totalEnthalpy', 'totalEnthalpy', 'Total enthalpy field.', (_PHASE,),
                'src/functionObjects/field/totalEnthalpy/totalEnthalpy.C:76'),
    GenericSpec('turbulenceIntensity', 'turbulenceIntensity', 'turbulenceIntensity',
                'Turbulence intensity field I.', (), 'src/functionObjects/field/turbulenceIntensity/turbulenceIntensity.C:101-129'),
    GenericSpec('writeCellCentres', 'writeCellCentres', 'writeCellCentres', 'Write the cell centres as fields.', (),
                'src/functionObjects/field/writeCellCentres/writeCellCentres.C'),
    GenericSpec('writeCellVolumes', 'writeCellVolumes', 'writeCellVolumes', 'Write the cell volumes as a field.', (),
                'src/functionObjects/field/writeCellVolumes/writeCellVolumes.C'),
    GenericSpec('XiReactionRate', 'XiReactionRate', 'XiReactionRate', 'Reaction rate of the Xi combustion model.', (),
                'src/functionObjects/field/XiReactionRate/XiReactionRate.C:81-87 (reads b, Su, Xi)'),
    GenericSpec('bXiProgress', 'bXiProgress', 'bXiProgress', 'Progress variable of the Xi combustion model.', (),
                'src/functionObjects/field/bXiProgress/bXiProgress.C:108'),
    GenericSpec('fieldValueDelta', 'fieldValueDelta', 'fieldValueDelta',
                'Difference (or sum, min, max, average) of two field-value objects.',
                (K('operation', 'choice', 'add', True, ('add', 'subtract', 'min', 'max', 'average')),
                 K('region1', 'raw', required=True, label='Source 1',
                   help='A fieldValue dictionary, for example { type surfaceFieldValue; patch inlet; operation areaAverage; fields (p); }'),
                 K('region2', 'raw', required=True, label='Source 2', help='As Source 1.')),
                'src/functionObjects/field/fieldValues/fieldValueDelta/fieldValueDelta.C:127-148'),
    # ---- utilities --------------------------------------------------------------------------------
    GenericSpec('checkMesh', 'checkMesh', 'checkMesh', 'Check the mesh quality while the case runs.',
                (K('noTopology', 'bool', False), K('allGeometry', 'bool', False), K('allTopology', 'bool', False),
                 K('writeSurfaces', 'bool', False), K('surfaceFormat', 'choice', 'vtk', False, SURFACE_FORMATS),
                 K('writeSets', 'bool', False), K('setFormat', 'choice', 'vtk', False, SET_FORMATS),
                 K('nonOrthThreshold', 'scalar', 70, help='Degrees.'), K('skewThreshold', 'scalar', 4),
                 K('stopAt', 'choice', 'endTime', False, ('endTime', 'noWriteNow', 'writeNow', 'nextWrite'))),
                'src/functionObjects/utilities/checkMesh/checkMesh.C:71-101'),
    GenericSpec('removeObjects', 'removeObjects', 'removeObjects', 'Remove objects from the registry.',
                (K('objects', 'words', required=True), K('region')),
                'src/functionObjects/utilities/removeObjects/removeObjects.C:56-77'),
    GenericSpec('setTimeStep', 'setTimeStep', 'setTimeStep', 'Set the time step as a function of time (when adjustTimeStep is off).',
                (K('deltaT', 'raw', required=True, label='Time step (Function1)',
                   help='A Function1 value, for example 0.001 or table ((0 0.001) (1 0.01))'),),
                'src/functionObjects/utilities/setTimeStep/setTimeStepFunctionObject.C:70-96'),
    GenericSpec('setWriteInterval', 'setWriteInterval', 'setWriteInterval', 'Set the write interval as a function of time.',
                (K('writeInterval', 'raw', required=True, label='Write interval (Function1)',
                   help='A Function1 value, for example table ((0 0.005) (0.1 0.01))'),),
                'src/functionObjects/utilities/setWriteInterval/setWriteIntervalFunctionObject.H:40-52'),
    GenericSpec('stopAtClockTime', 'stopAtClockTime', 'stopAtClockTime', 'Stop the run after a wall-clock time.',
                (K('stopTime', 'scalar', required=True, label='Clock time (s)'), K('action', 'choice', '', False, STOP_ACTIONS)),
                'src/functionObjects/utilities/stopAt/stopAtClockTime/stopAtClockTime.C:83; stopAt.C:78-80'),
    GenericSpec('stopAtFile', 'stopAtFile', 'stopAtFile', 'Stop the run when a file appears.',
                (K('file', help='Path of the file (default: $FOAM_CASE/stop).'), K('action', 'choice', '', False, STOP_ACTIONS)),
                'src/functionObjects/utilities/stopAt/stopAtFile/stopAtFile.C:103; stopAt.C:78-80'),
    GenericSpec('stopAtTimeStep', 'stopAtTimeStep', 'stopAtTimeStep', 'Stop the run when the time step falls below a limit.',
                (K('minDeltaT', 'scalar', required=True, label='Minimum time step'), K('action', 'choice', '', False, STOP_ACTIONS)),
                'src/functionObjects/utilities/stopAt/stopAtTimeStep/stopAtTimeStep.C:84; stopAt.C:78-80'),
    GenericSpec('systemCall', 'systemCall', 'systemCall', 'Run shell commands while the case runs.',
                (K('parallel', 'bool', False), K('executeCalls', 'strings', help='One command per line.'),
                 K('endCalls', 'strings', help='One command per line.'), K('writeCalls', 'strings', help='One command per line.')),
                'src/functionObjects/utilities/systemCall/systemCall.C:79-83 (needs allowSystemOperations in the v13 etc/controlDict)'),
    GenericSpec('timeActivatedFileUpdate', 'timeActivatedFileUpdate', 'timeActivatedFileUpdate',
                'Copy a file over another at given times.',
                (K('fileToUpdate', required=True, label='File to update'),
                 K('fileVsTime', 'raw', required=True, label='Files by time',
                   help='List of (time "file") pairs, for example ((0 "system/fvSolution.0") (0.5 "system/fvSolution.1"))')),
                'src/functionObjects/utilities/timeActivatedFileUpdate/timeActivatedFileUpdate.C:107-108'),
    GenericSpec('writeDictionary', 'writeDictionary', 'writeDictionary', 'Write dictionaries to the log.',
                (K('dictNames', 'words', required=True), K('region')),
                'src/functionObjects/utilities/writeDictionary/writeDictionary.C:110-133'),
    GenericSpec('writeObjects', 'writeObjects', 'writeObjects', 'Write registered objects.',
                (K('objects', 'words', required=True),
                 K('writeOption', 'choice', 'anyWrite', False, ('anyWrite', 'autoWrite', 'noWrite')),
                 K('executeAtStart', 'bool', False), K('region')),
                'src/functionObjects/utilities/writeObjects/writeObjects.C:132-177'),
    # ---- reacting / multiphase / solver ------------------------------------------------------------
    GenericSpec('reactionRates', 'reactionRates', 'reactionRates', 'Reaction rates of the chemistry model.',
                (_PHASE, K('writeFields', 'bool', False)),
                'src/thermophysicalModels/chemistryModel/functionObjects/reactionRates/reactionRates.C:85,111'),
    GenericSpec('specieReactionRates', 'specieReactionRates', 'specieReactionRates', 'Specie reaction rates of the chemistry model.',
                (_PHASE, K('writeFields', 'bool', False)),
                'src/thermophysicalModels/chemistryModel/functionObjects/specieReactionRates/specieReactionRates.C:89,115'),
    GenericSpec('adjustTimeStepToChemistry', 'adjustTimeStepToChemistry', 'adjustTimeStepToChemistry',
                'Limit the time step to the chemistry time scale.', (_PHASE,),
                'src/thermophysicalModels/chemistryModel/functionObjects/adjustTimeStepToChemistry/adjustTimeStepToChemistry.C:78'),
    GenericSpec('Qdot', 'Qdot', 'Qdot', 'Heat release rate of the combustion model.', (_PHASE,),
                'src/combustionModels/functionObjects/Qdot/Qdot.C:83'),
    GenericSpec('adjustTimeStepToCombustion', 'adjustTimeStepToCombustion', 'adjustTimeStepToCombustion',
                'Limit the time step to the combustion time scale.',
                (_PHASE, K('maxCo', 'scalar', 1), K('extrapolate', 'bool', False)),
                'src/combustionModels/functionObjects/adjustTimeStepToCombustion/adjustTimeStepToCombustion.C:103-105'),
    GenericSpec('adjustTimeStepToNucleation', 'adjustTimeStepToNucleation', 'adjustTimeStepToNucleation',
                'Limit the time step to the nucleation rate.', (K('model'), K('maxCo', 'scalar', 1)),
                'applications/modules/multiphaseEuler/functionObjects/adjustTimeStepToNucleation/adjustTimeStepToNucleation.C:79-80'),
    GenericSpec('phaseForces', 'phaseForces', 'phaseForces', 'Interfacial forces on a phase.',
                (K('phase', required=True),),
                'applications/modules/multiphaseEuler/functionObjects/phaseForces/phaseForces.C:59-61'),
    GenericSpec('phaseMap', 'phaseMap', 'phaseMap', 'Map of the phases (phase index field).', (),
                'applications/modules/multiphaseEuler/functionObjects/phaseMap/phaseMap.C:53'),
    GenericSpec('wallBoilingProperty', 'wallBoilingProperty', 'wallBoilingProperty',
                'A wall-boiling model quantity as a field.', (K('model'), K('field', required=True)),
                'applications/modules/multiphaseEuler/functionObjects/wallBoilingProperty/wallBoilingProperty.C:114-116'),
    GenericSpec('fluidMaxDeltaT', 'fluidMaxDeltaT', 'fluidMaxDeltaT',
                'Maximum time step as a function of the Courant number and time.',
                (K('maxCo', 'raw', required=True, label='Maximum Courant number (Function1)'),
                 K('maxDeltaT', 'raw', required=True, label='Maximum time step (Function1)',
                   help='A Function1 value, for example 0.01 or table ((0 0.001) (1 0.01))')),
                'applications/modules/fluidSolver/functionObjects/fluidMaxDeltaT/fluidMaxDeltaT.C:60-80'),
    GenericSpec('movingForces', 'movingForces', 'movingForces', 'Forces and moments with a moving centre of rotation.',
                (K('patches', 'words', required=True), K('CofR', 'raw', required=True, label='Centre of rotation (Function1)',
                                                           help='A Function1<vector>, for example (0 0 0)'),
                 K('rho', default='rho', help='Density field, or rhoInf.'), K('rhoInf', 'scalar', help='Needed when rho is rhoInf.'),
                 K('p'), K('U'), K('pRef', 'scalar', 0), K('phase'), K('directForceDensity', 'bool', False),
                 K('fD', default='fD'), K('porosity', 'bool', False)),
                'src/functionObjects/forces/forcesBase/forcesBase.C:644-690; movingForces.C (CofR)'),
]

# sampledSets / sampledSurfaces (BFS-083)
_AXIS = K('axis', 'choice', '', False, AXES, help='Distance axis of the written set.')
_SET_VARIANTS: dict[str, tuple] = {
    'lineUniform': (K('start', 'vector', required=True), K('end', 'vector', required=True),
                    K('nPoints', 'int', required=True), _AXIS),
    'lineCell': (K('start', 'vector', required=True), K('end', 'vector', required=True), _AXIS),
    'lineFace': (K('start', 'vector', required=True), K('end', 'vector', required=True), _AXIS),
    'lineCellFace': (K('start', 'vector', required=True), K('end', 'vector', required=True), _AXIS),
    'points': (K('points', 'raw', required=True, help='List of points, for example ((0 0 0) (1 0 0))'),
               K('ordered', 'bool', False, True), _AXIS),
    'boxUniform': (K('box', 'box', required=True, help='Lowest and highest corner, for example (0 0 0) (1 1 1)'),
                   K('nPoints', 'ivector', required=True, label='nPoints (x y z)'), _AXIS),
    'arcUniform': (K('centre', 'vector', required=True), K('normal', 'vector', required=True),
                   K('radial', 'vector', required=True), K('startAngle', 'scalar', required=True),
                   K('endAngle', 'scalar', required=True), K('nPoints', 'int', required=True), _AXIS),
    'circleRandom': (K('centre', 'vector', required=True), K('normal', 'vector', required=True),
                     K('radius', 'scalar', required=True), K('nPoints', 'int', required=True), _AXIS),
    'sphereRandom': (K('centre', 'vector', required=True), K('radius', 'scalar', required=True),
                     K('nPoints', 'int', required=True), _AXIS),
    'boundaryPoints': (K('points', 'raw', required=True, help='List of points, for example ((0 0 0) (1 0 0))'),
                       K('patches', 'words', required=True), K('maxDistance', 'scalar', required=True), _AXIS),
    'boundaryRandom': (K('patches', 'words', required=True), K('nPoints', 'int', required=True), _AXIS),
    'cellSet': (K('set', required=True, label='Cell set'), _AXIS),
    'faceSet': (K('set', required=True, label='Face set'), _AXIS),
    'triSurface': (K('surface', required=True, label='Surface name'), _AXIS),
}
_INTERP = K('interpolate', 'bool', False)
_ZONE = K('zone', help='Restrict to a cell zone.')
_SURFACE_VARIANTS: dict[str, tuple] = {
    'cutPlane': (K('planeType', 'choice', 'pointAndNormal', True, ('pointAndNormal',)), K('point', 'vector', required=True),
                 K('normal', 'vector', required=True), _ZONE, _INTERP),
    'isoSurface': (K('isoField', required=True, label='Iso field'), K('isoValue', 'scalar', required=True), _ZONE, _INTERP),
    'distanceSurface': (K('surfaceType', required=True, label='Surface type'), K('surfaceName', help='Default: the surface name.'),
                        K('distance', 'scalar', required=True), K('signed', 'bool', False, True), _ZONE, _INTERP,
                        K('extra', 'merge', label='Further entries of the surface type',
                          help='Entries such as <surfaceType>Coeffs { ... } the surface type reads')),
    'patch': (K('patches', 'words', required=True), K('triangulate', 'bool', False), _INTERP),
    'patchInternalField': (K('patches', 'words', required=True), K('distance', 'scalar', required=True),
                           K('triangulate', 'bool', False), _INTERP),
    'thresholdCellFaces': (K('field', required=True), K('lowerLimit', 'scalar'), K('upperLimit', 'scalar'),
                           K('triangulate', 'bool', False), _INTERP),
    'triSurface': (K('surface', required=True, label='Surface name'),
                   K('source', 'choice', 'cells', True, ('cells', 'insideCells', 'boundaryFaces')), _INTERP),
}

_SPECS.append(GenericSpec(
    'sampledSets', 'sets', 'Sampled sets (sets)', 'Sample fields along lines, arcs, points, boxes and other sets (v13 sampledSet types).',
    (K('fields', 'words', required=True), K('interpolationScheme', 'word', 'cellPoint', True),
     K('setFormat', 'choice', 'raw', True, SET_FORMATS)),
    'src/sampling/sampledSet/sampledSets/sampledSets.C:120-126; one file per type in src/sampling/sampledSet/',
    _SET_VARIANTS, 'Set type', 'Set name'))
_SPECS.append(GenericSpec(
    'sampledSurfaces', 'surfaces', 'Sampled surfaces (surfaces)', 'Sample fields on planes, iso-surfaces, patches and other surfaces (v13 sampledSurface types).',
    (K('fields', 'words', help='Empty: only the surface geometry is written, without field values.'), K('interpolationScheme', 'word', 'cellPoint', True),
     K('surfaceFormat', 'choice', 'vtk', True, SURFACE_FORMATS,
       help='ac, inp, obj, off, ofs, smesh, stl, stlb, tri, wrl and x3d write the surface geometry only, without field values.'),
     K('writeEmpty', 'bool', False)),
    'src/sampling/sampledSurface/sampledSurfaces/sampledSurfaces.C:195-205; one file per type in src/sampling/sampledSurface/',
    _SURFACE_VARIANTS, 'Surface type', 'Surface name'))

# ---- step E, function objects and sampling (GAP-V06-*) --------------------------------------------
# unit tags of the motion-state objects (etc/controlDict units: rad, deg, rpm)
_ANGLE_UNITS = K('angleUnits', 'choice', '[rad]', False, ('[rad]', '[deg]'), label='Angle units')
_ANGULAR_VELOCITY_UNITS = K('angularVelocityUnits', 'choice', '[rad/s]', False, ('[rad/s]', '[deg/s]', '[rpm]'),
                            label='Angular velocity units')
_PBE_WEIGHT_CHOICES = ('numberConcentration', 'volumeConcentration', 'areaConcentration')
_SPECS += [
    GenericSpec('time', 'time', 'Run time (time)', 'Write the run time, CPU time and clock time.',
                (K('perTimeStep', 'bool', False, label='Per time step',
                   help='Also write the CPU and clock time of each time step.'),),
                'src/functionObjects/utilities/time/timeFunctionObject.C:75-83'),
    GenericSpec('timeStep', 'timeStep', 'Time step (timeStep)', 'Write the time step to a file.', (),
                'src/functionObjects/utilities/timeStep/timeStepFunctionObject.C (no keys)'),
    GenericSpec('multiValveEngineState', 'multiValveEngineState', 'Multi-valve engine state (multiValveEngineState)',
                'Write the piston and valve positions and speeds of the multi-valve engine mover.', (),
                'src/fvMeshMovers/multiValveEngine/multiValveEngineState/multiValveEngineState.H:96 (no keys)'),
    GenericSpec('rigidBodyState', 'rigidBodyState', 'Rigid body state (rigidBodyState)',
                'Write the position, orientation and velocities of each moving rigid body.',
                (_ANGLE_UNITS, _ANGULAR_VELOCITY_UNITS),
                'src/rigidBodyMotion/rigidBodyState/rigidBodyState/rigidBodyState.C:71-72,90-95'),
    GenericSpec('rigidBodyPoints', 'rigidBodyPoints', 'Rigid body points (rigidBodyPoints)',
                'Write the position, velocity and acceleration of points fixed to a rigid body.',
                (K('body', required=True, label='Body'),
                 K('points', 'raw', required=True, label='Points',
                   help='Named points on the body, a list of names and points, for example ( tip (0.5 0.45 0.35) )'),
                 _ANGULAR_VELOCITY_UNITS,
                 K('angularAccelerationUnits', 'choice', '[rad/s^2]', False, ('[rad/s^2]', '[deg/s^2]'),
                   label='Angular acceleration units')),
                'src/rigidBodyMotion/rigidBodyState/rigidBodyPoints/rigidBodyPoints.C:72-73,87-96'),
    GenericSpec('sixDoFRigidBodyState', 'sixDoFRigidBodyState', 'Six-DoF body state (sixDoFRigidBodyState)',
                'Write the position, orientation and velocities of the six-DoF body.',
                (_ANGLE_UNITS, _ANGULAR_VELOCITY_UNITS),
                'src/rigidBodyMotion/sixDoFRigidBodyState/sixDoFRigidBodyState/sixDoFRigidBodyState.C:62-63,81-82'),
    GenericSpec('sixDoFRigidBodyControl', 'sixDoFRigidBodyControl', 'Six-DoF convergence stop (sixDoFRigidBodyControl)',
                'Stop the run when the six-DoF body velocities, averaged over a window, fall below the given values.',
                (_ANGLE_UNITS, _ANGULAR_VELOCITY_UNITS,
                 K('window', 'scalar', required=True, label='Averaging window [s]'),
                 K('convergedVelocity', 'vector', required=True, label='Converged velocity [m/s]'),
                 K('convergedAngularVelocity', 'vector', required=True, label='Converged angular velocity',
                   help='In the angular velocity units.')),
                'src/rigidBodyMotion/sixDoFRigidBodyState/sixDoFRigidBodyControl/sixDoFRigidBodyControl.C:76-83'),
    GenericSpec('populationBalanceSizeDistribution', 'populationBalanceSizeDistribution',
                'Population balance size distribution (populationBalanceSizeDistribution)',
                'Write the size distribution of a population balance in a cell zone.',
                (K('populationBalance', required=True, label='Population balance'),
                 K('functionType', 'choice', None, True, ('numberConcentration', 'numberDensity', 'volumeConcentration',
                                                          'volumeDensity', 'areaConcentration', 'areaDensity'),
                   label='Function type'),
                 K('coordinateType', 'choice', None, True, ('volume', 'area', 'diameter', 'projectedAreaDiameter'),
                   label='Coordinate type'),
                 K('allCoordinates', 'bool', False, label='All coordinates'),
                 K('normalise', 'bool', False, label='Normalise'),
                 K('logTransform', 'bool', False, label='Log transform'),
                 K('weightType', 'choice', 'numberConcentration', False, _PBE_WEIGHT_CHOICES + ('cellVolume',),
                   label='Weight type'),
                 K('cellZone', default='all', required=True, label='Cell zone', help='A cell zone, or all.'),
                 K('setFormat', 'choice', 'raw', True, SET_FORMATS)),
                'applications/modules/multiphaseEuler/functionObjects/populationBalanceSizeDistribution/'
                'populationBalanceSizeDistribution.C:48-86,334-357,381; generatedCellZone.C:96-160'),
    GenericSpec('populationBalanceMoments', 'populationBalanceMoments', 'Population balance moments (populationBalanceMoments)',
                'Write a moment, mean, variance or standard deviation of a population balance as a field.',
                (K('populationBalance', required=True, label='Population balance'),
                 K('momentType', 'choice', None, True, ('integerMoment', 'mean', 'variance', 'stdDev'), label='Moment type'),
                 K('coordinateType', 'choice', None, True, ('volume', 'area', 'diameter'), label='Coordinate type'),
                 K('weightType', 'choice', 'numberConcentration', False, _PBE_WEIGHT_CHOICES, label='Weight type'),
                 K('order', 'int', label='Order', help='Order of the integer moment (integerMoment only).'),
                 K('meanType', 'choice', 'arithmetic', False, ('arithmetic', 'geometric'), label='Mean type',
                   help='mean, variance and stdDev only.')),
                'applications/modules/multiphaseEuler/functionObjects/populationBalanceMoments/'
                'populationBalanceMoments.C:45-75,704-746'),
    GenericSpec('moleFractions', 'moleFractions', 'Mole fractions (moleFractions)',
                'Write the mole fraction field of each species.', (_PHASE,),
                'src/thermophysicalModels/multicomponentThermo/functionObjects/moleFractions/moleFractions.C:52,76-85'),
    GenericSpec('cloudInfo', 'cloudInfo', 'Cloud information (cloudInfo)',
                'Write the number of parcels and the mass of each particle cloud.',
                (K('clouds', 'words', required=True, label='Clouds'),),
                'src/lagrangian/functionObjects/cloudInfo/cloudInfo.C:105,120-126'),
    _expr('pressure', 'Static or total pressure, or the pressure coefficient, from the pressure field '
                      '(also scales a kinematic pressure by a density).',
          'src/functionObjects/field/pressure/pressure.C:187-203,224-259; etc/caseDicts/functions/pressure/', 'p',
          (K('U', default='U', help='Velocity field (total pressure).'),
           K('rho', default='rho', help='Density field, or rhoInf to scale a kinematic pressure by a fixed density.'),
           K('rhoInf', 'scalar', label='rhoInf [kg/m^3]', help='When rho is rhoInf, and for the coefficient.'),
           K('calcTotal', 'bool', False, True, label='Total pressure'),
           K('pRef', 'scalar', label='pRef [Pa]', help='Reference pressure added to the total pressure.'),
           K('calcCoeff', 'bool', False, True, label='Pressure coefficient'),
           K('pInf', 'scalar', label='pInf [Pa]', help='Free-stream pressure (coefficient).'),
           K('UInf', 'vector', label='UInf [m/s]', help='Free-stream velocity (coefficient).'))),
]

# ---- step E, P3 function objects (GAP-V06-3, -13, -16, -20, -21) -----------------------------------
_SPECS += [
    _expr('scale', 'Multiply a field by a scale factor.',
          'src/functionObjects/field/scale/scale.C:84-88 (scale); fieldExpression.C:52-56 (field, result)', None,
          (K('scale', 'scalar', required=True, label='Scale factor'),)),
    GenericSpec('userTimeStep', 'userTimeStep', 'User time step (userTimeStep)',
                'Write the time step in the user time unit to a file.', (),
                'src/functionObjects/utilities/userTimeStep/userTimeStepFunctionObject.C:60-76 (no keys)'),
    GenericSpec('writeVTK', 'writeVTK', 'Write VTK (writeVTK)',
                'Write the named fields of the registry as a legacy VTK file in the case VTK directory.',
                (K('objects', 'words', required=True, label='Fields'),),
                'applications/utilities/postProcessing/dataConversion/foamToVTK/foamToVTK/writeVTK/writeVTK.C:62-66 '
                '(reads objects, not objectNames)'),
    GenericSpec('stopAtEmptyClouds', 'stopAtEmptyClouds', 'Stop when clouds are empty (stopAtEmptyClouds)',
                'Stop the run when every particle cloud has no parcels left.',
                (K('action', 'choice', '', False, STOP_ACTIONS),),
                'src/lagrangian/functionObjects/stopAtEmptyClouds/stopAtEmptyClouds.C:31-100; stopAt.C:78-80'),
    GenericSpec('meshToMeshAdjustTimeStep', 'meshToMeshAdjustTimeStep', 'Time step to the next mesh (meshToMeshAdjustTimeStep)',
                'Shorten the time step so the run lands on the next time of the meshToMesh topology changer.', (),
                'src/fvMeshTopoChangers/meshToMesh/meshToMeshAdjustTimeStep/meshToMeshAdjustTimeStep.C:58-95 (no keys)'),
]

# ---- step E, P3: the user-code function object (GAP-V06-24, -25, -27, -28; verbatim blocks GAP-V06-69) --
_SPECS += [
    GenericSpec('coded', 'coded', 'User code (coded)',
                'Compile and run C++ of your own at run time (execute, write, end and data blocks).',
                (K('codeInclude', 'code', label='Includes (codeInclude)', help='C++ #include lines.'),
                 K('codeOptions', 'code', label='Compile options (codeOptions)',
                   help='Make options, for example -I$(LIB_SRC)/finiteVolume/lnInclude'),
                 K('codeLibs', 'code', label='Link libraries (codeLibs)', help='Libraries to link, for example -lfiniteVolume'),
                 K('localCode', 'code', label='Local functions (localCode)', help='Static helper functions.'),
                 K('codeData', 'code', label='Data (codeData)', help='Members of the compiled object, set up once.'),
                 K('codeRead', 'code', label='Read (codeRead)', help='C++ run when the dictionary is read; dict is the entry.'),
                 K('codeExecute', 'code', label='Execute (codeExecute)', help='C++ run at every execute.'),
                 K('codeWrite', 'code', label='Write (codeWrite)', help='C++ run at every write.'),
                 K('codeEnd', 'code', label='End (codeEnd)', help='C++ run once at the end of the run.'),
                 K('codeFields', 'code', label='Fields (codeFields)', help='C++ returning the names of the fields used.')),
                'src/functionObjects/utilities/codedFunctionObject/codedFunctionObject.C:46-61; '
                'src/OpenFOAM/db/dynamicLibrary/dynamicCode/dynamicCodeContext.C:46-102'),
]

# ---- step E, P3: the none operation of the two field-value objects (GAP-V06-42, -43) ----------------
# operation none computes no value; with writeFields true the object writes the field values it selects
# (surface: a surface file in surfaceFormat; cells: one <field>_<zone> file per field in the time directory).
_SPECS += [
    GenericSpec('surfaceFieldWrite', 'surfaceFieldValue', 'Surface field export (surfaceFieldValue, operation none)',
                'Write the values of fields on boundary patches as a surface file; no value is computed.',
                (K('patches', 'words', required=True, label='Patches'),
                 K('fields', 'words', required=True, label='Fields'),
                 K('surfaceFormat', 'choice', 'vtk', True, FIELD_SURFACE_FORMATS, label='Surface format')),
                'src/functionObjects/field/fieldValues/surfaceFieldValue/surfaceFieldValue.C:59-65,73,676-682,852-875 '
                '(operation none writes nothing to the .dat file; writeFields writes the surface); fieldValue/fieldValue.C:90-91'),
    GenericSpec('volFieldWrite', 'volFieldValue', 'Cell field export (volFieldValue, operation none)',
                'Write the values of fields in a cell zone as one file per field in the time directory; no value is computed.',
                (K('cellZone', default='all', required=True, label='Cell zone', help='A cell zone, or all.'),
                 K('fields', 'words', required=True, label='Fields'),
                 K('weightFields', 'words', label='Weight fields', help='The written values are multiplied by these fields.')),
                'src/functionObjects/field/fieldValues/volFieldValue/volFieldValue.C:56,251-256; '
                'volFieldValueTemplates.C:264-266,294-309 (the raw values are written before the operation); fieldValue/fieldValue.C:90-91'),
]

GENERIC_SPECS: dict[str, GenericSpec] = {s.key: s for s in _SPECS}
GENERIC_KEYS = tuple(GENERIC_SPECS)
GENERIC_GROUP = 'Typed'


def isGenericKey(key) -> bool:
    return key in GENERIC_SPECS


def defaultVariant(key: str) -> str:
    spec = GENERIC_SPECS[key]
    return next(iter(spec.variants), '')


def defaultOptions(key: str) -> dict:
    spec = GENERIC_SPECS[key]
    options: dict = {'params': {}}
    if spec.variants:
        options['variant'] = defaultVariant(key)
        options['itemName'] = 'set1' if spec.type == 'sets' else 'surface1'
    return options


def _tokens(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        value = ' '.join(str(v) for v in value)
    return [t for t in re.split(r'[\s,()]+', str(value or '')) if t]


def _isBlank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _activeKeys(spec: GenericSpec, options: dict) -> tuple:
    keys = tuple(spec.keys)
    if spec.variants:
        variant = options.get('variant') or defaultVariant(spec.key)
        if variant not in spec.variants:
            raise GenericFoError(f'"{variant}" is not a v13 {spec.variantLabel.lower()} ({", ".join(spec.variants)}).')
        keys = keys + tuple(spec.variants[variant])
    return keys


def _convert(key: Key, value):
    """The value written for `key`, from what the dialog holds; raises GenericFoError."""
    text = value if isinstance(value, str) else None
    kind = key.kind
    try:
        if kind == 'word':
            word = str(value).strip()
            if ' ' in word or not word:
                raise ValueError
            return word
        if kind == 'words':
            return _wordList(value)  # FA-RL9-2: refuses '(p,,U)' / '(p U' (defined at the end of the file)
        if kind == 'scalar':
            s = str(value).strip()
            if _INT.match(s):
                return int(s)
            if not _NUM.match(s):
                raise ValueError
            return float(s)
        if kind == 'int':
            s = str(value).strip()
            if not _INT.match(s):
                raise ValueError
            return int(s)
        if kind in ('vector', 'ivector'):
            from PyFoam.Basics.DataStructures import Vector
            parts = _tokens(value)
            if len(parts) != 3:
                raise ValueError
            if kind == 'ivector':
                if not all(_INT.match(p) for p in parts):
                    raise ValueError
                return Vector(*[int(p) for p in parts])
            if not all(_NUM.match(p) for p in parts):
                raise ValueError
            return Vector(*[float(p) for p in parts])
        if kind == 'box':       # boundBox is read as two points, no outer brackets (tutorials fvModels box)
            parts = _tokens(value)
            if len(parts) != 6 or not all(_NUM.match(p) for p in parts):
                raise ValueError
            return f'({parts[0]} {parts[1]} {parts[2]}) ({parts[3]} {parts[4]} {parts[5]})'
        if kind == 'choice':
            if str(value) not in key.choices:
                raise ValueError
            if str(value).startswith('['):     # a unit tag is written bare: angleUnits [deg];
                from PyFoam.Basics.DataStructures import Unparsed
                return Unparsed(str(value))
            return str(value)
        if kind == 'bool':
            return 'true' if bool(value) else 'false'
        if kind == 'strings':
            lines = [ln.strip() for ln in str(value).splitlines() if ln.strip()]
            return ['"' + ln.replace('"', '\\"') + '"' for ln in lines]
        if kind == 'pairs':
            pairs = []
            for ln in str(value).splitlines():
                parts = _tokens(ln)
                if not parts:
                    continue
                if len(parts) != 2:
                    raise ValueError
                pairs.append(f'({parts[0]} {parts[1]})')
            return pairs
        if kind == 'code':      # a verbatim block: codedBase reads it as a verbatimString (dynamicCodeContext.C:46-70)
            from foamflow.openfoam.function_objects.custom import CustomFunctionObjectError, parseEntries
            body = str(value).strip(_NEWLINES)
            if '#}' in body:
                raise ValueError
            try:
                return parseEntries(f'{key.name}{_NL}#{{{_NL}{body}{_NL}#}};')[key.name]
            except (CustomFunctionObjectError, KeyError) as e:
                raise GenericFoError(f'{key.text}: not a valid code block ({e}).') from e
        if kind in ('raw', 'merge'):
            from foamflow.openfoam.function_objects.custom import CustomFunctionObjectError, parseEntries
            body = str(value).strip()
            try:
                if kind == 'merge':
                    return parseEntries(body)
                return parseEntries(f'{key.name} {body}' + ('' if body.endswith(('}', ';')) else ';'))[key.name]
            except (CustomFunctionObjectError, KeyError) as e:
                raise GenericFoError(f'{key.text}: not valid OpenFOAM syntax ({e}).') from e
    except ValueError:
        pass
    hint = {'word': 'a single word', 'words': 'a list of names', 'scalar': 'a number', 'int': 'a whole number',
            'vector': 'three numbers', 'box': 'six numbers (the lowest and highest corner)', 'ivector': 'three whole numbers', 'pairs': 'pairs of names, two per line',
            'choice': 'one of ' + ', '.join(key.choices),
            'code': 'C++ that does not contain "#}" (it closes the block)'}.get(kind, 'a valid value')
    raise GenericFoError(f'{key.text} must be {hint}.')


def genericRefusal(key: str, options: dict | None) -> str:
    """Why these settings do not make a v13 `key` function object, or ''."""
    if key not in GENERIC_SPECS:
        return f'"{key}" is not a typed function object.'
    spec = GENERIC_SPECS[key]
    options = dict(options or {})
    params = dict(options.get('params') or {})
    try:
        keys = _activeKeys(spec, options)
        if spec.variants and not _WORD.match(str(options.get('itemName') or '').strip()):
            return f'{spec.itemLabel} must be a name (letters, digits, underscore).'
        for k in keys:
            value = params.get(k.name)
            if _isBlank(value) or (k.kind == 'bool' and value is None):
                if k.required and k.kind != 'bool' and k.default is None:
                    return f'Enter {k.text}.'
                continue
            _convert(k, value)
        if key == 'patchCutLayerAverage':
            have = [n for n in ('direction', 'distance') if not _isBlank(params.get(n))]
            if len(have) != 1:
                return 'Give either a direction or a distance field, not both and not neither (patchCutLayerAverage).'
        if key == 'sampledSurfaces' and options.get('variant') == 'thresholdCellFaces':
            if _isBlank(params.get('lowerLimit')) and _isBlank(params.get('upperLimit')):
                return 'Give a lower limit, an upper limit or both (thresholdCellFaces).'
        if key == 'sampledSurfaces' and options.get('variant') == 'isoSurface':
            pass
        if key == 'movingForces' and str(params.get('rho') or '') == 'rhoInf' and _isBlank(params.get('rhoInf')):
            return 'Enter rhoInf when the density is rhoInf.'
        if key in ('moleFractions', 'cloudInfo'):
            from foamflow.openfoam.function_objects import module_offer
            if key == 'moleFractions' and _isBlank(params.get('phase')) and module_offer._module() == 'multiphaseEuler':
                return 'Enter the phase whose mole fractions are written (moleFractions).'
            known = module_offer._parcelClouds() if key == 'cloudInfo' else []
            unknown = [c for c in _wordList(params.get('clouds')) if known and c not in known]
            if unknown:
                return f'{", ".join(unknown)}: not a particle cloud of this case ({", ".join(known)}).'
        if key == 'pressure':                      # pressure.C:229-246
            missing = (['rhoInf'] if (str(params.get('rho') or '') == 'rhoInf' or params.get('calcCoeff'))
                       and _isBlank(params.get('rhoInf')) else [])
            missing += ['pRef'] if params.get('calcTotal') and _isBlank(params.get('pRef')) else []
            missing += [n for n in ('pInf', 'UInf') if params.get('calcCoeff') and _isBlank(params.get(n))]
            if missing:
                return f'Enter {", ".join(missing)} (pressure).'
        if key == 'rigidBodyPoints' and not _isBlank(params.get('points')):   # rigidBodyPoints.C:96; HashTableIO.C:170-177
            pts = _convert(next(k for k in keys if k.name == 'points'), params.get('points'))
            if not (isinstance(pts, list) and pts and len(pts) % 2 == 0
                    and all(isinstance(n, str) and _WORD.match(n) for n in pts[::2])
                    and all(_isPoint(v) for v in pts[1::2])):
                return 'Points must be a list of names and points, for example ( tip (0.5 0.45 0.35) base (0 0 0) ).'
        if key == 'coded' and all(_isBlank(params.get(k.name)) for k in keys):
            return 'Enter at least one code block (coded).'
        if key == 'populationBalanceMoments':      # populationBalanceMoments.C:733-748
            if params.get('momentType') == 'integerMoment':
                if _isBlank(params.get('order')):
                    return 'Enter the order of the integer moment.'
                if str(params.get('meanType') or 'arithmetic') != 'arithmetic':
                    return 'The mean type applies to mean, variance and stdDev, not to an integer moment.'
    except GenericFoError as e:
        return str(e)
    return ''


def _isPoint(value) -> bool:
    """RV-MON-2: three numbers in brackets, as the parser leaves a point of a list."""
    text = str(value).strip()
    if not (text.startswith('(') and text.endswith(')')):
        return False
    try:
        return len([float(t) for t in text[1:-1].split()]) == 3
    except ValueError:
        return False


def _fillKeys(keys, params: dict) -> dict:
    """Keyword -> written value for the keys of one dictionary, in table order."""
    out: dict = {}
    for k in keys:
        value = params.get(k.name)
        if _isBlank(value) and not (k.kind == 'bool' and value is not None):
            if k.required and k.default is not None:
                value = k.default
            else:
                continue
        if k.kind == 'bool':
            value = bool(value)
            if not k.required and value == bool(k.default):
                continue                      # the v13 default applies
        elif not k.required and k.default is not None and k.kind in ('scalar', 'int', 'choice', 'word'):
            if str(value).strip() == str(k.default):
                continue
        converted = _convert(k, value)
        if k.kind == 'merge':
            out.update(converted)
        elif k.kind in ('words', 'strings', 'pairs') and not converted:
            continue
        else:
            out[k.name] = converted
    return out


def genericEntries(key: str, options: dict | None, rname: str = '') -> dict:
    """The ``functions`` entry of a typed function-object monitor."""
    if refusal := genericRefusal(key, options):
        raise GenericFoError(refusal)
    spec = GENERIC_SPECS[key]
    options = dict(options or {})
    params = dict(options.get('params') or {})
    data: dict = {'type': spec.type}
    data.update(_fillKeys(spec.keys, params))
    if key in ('surfaceFieldWrite', 'volFieldWrite'):   # the none operation and the write that gives it a result
        data.update({'operation': 'none', 'writeFields': 'true'})
    if key == 'populationBalanceMoments':          # v13 reads order or meanType, by the moment type
        data.pop('meanType' if params.get('momentType') == 'integerMoment' else 'order', None)
    if key == 'pressure':                          # only the reference values v13 reads (pressure.C:229-246)
        unread = ([] if params.get('calcTotal') else ['pRef']) + ([] if params.get('calcCoeff') else ['pInf', 'UInf'])
        if not params.get('calcCoeff') and str(params.get('rho') or '') != 'rhoInf':
            unread.append('rhoInf')
        for name in unread:
            data.pop(name, None)
    if spec.variants:
        variant = options.get('variant') or defaultVariant(key)
        item = {'type': variant}
        item.update(_fillKeys(spec.variants[variant], params))
        data[spec.type] = {str(options['itemName']).strip(): item}
    if key == 'sampledSurfaces':      # GW.7 n2: sampledSurfaces.C looks `fields` up with no default; () is valid
        data.setdefault('fields', [])  # (incompressibleFluid/ballValve/system/wallsSurface writes the walls that way)
    if rname and 'region' not in data:
        data['region'] = rname
    return data


# --- registry plumbing ------------------------------------------------------------------------------
def foGeneric(functionObjectKey: str, options: dict, rname: str = '') -> dict:
    """Registry ``monitor`` writer of every typed function object (control_dict hands over the key)."""
    return genericEntries(functionObjectKey, options, rname)


def registryEntries() -> dict:
    """The registry records of the typed function objects (merged into the YAML registry)."""
    entries = {}
    for spec in GENERIC_SPECS.values():
        entries[spec.key] = {
            'type': spec.type,
            'category': 'typed',
            'display_name': spec.display,
            'description': spec.description + f' Keys from the v13 source: {spec.cite}.',
            'scope': 'field',
            'workflows': ['monitor'],
            'gui': {'monitor_group': GENERIC_GROUP, 'monitor_action': None, 'report_button': None},
            'writer_functions': {'monitor': 'foamflow.openfoam.function_objects.generic_fo.foGeneric'},
            'required_inputs': [],
            'optional_inputs': ['region'],
            'output_path': 'postProcessing/<name>/<time>/',
            'validation_status': 'implemented',
        }
    return entries


def _wordList(value) -> list[str]:
    """`_tokens`, but a text list with an empty element or unbalanced brackets is not a list of names."""
    if isinstance(value, str):
        inner = value.strip()
        if inner.count('(') != inner.count(')'):
            raise ValueError
        inner = inner[1:-1] if inner.startswith('(') and inner.endswith(')') else inner
        if ',' in inner and any(not piece.strip() for piece in inner.split(',')):
            raise ValueError
    return _tokens(value)


# --- FF-1117l (R11.15, owner yes 2026-12-16): field-writing typed function objects write at write times ------------
# v13 etc/caseDicts/functions/fields/* (Lambda2, PecletNo, ddt, div, grad, enstrophy, ..., yPlus) all write
# `writeControl writeTime`; a typed function object without a chosen cadence fell back to timeControl's bare default
# timeStep/1 (timeControl.C:109-116) and wrote its volume field at every time step. The field is still computed every
# step (executeControl timeStep), so a monitor reading it samples each step. A cadence the user chose (options
# 'cadence', applied after the writer by cadence.applyCadence) replaces both entries. Text-output types are not here.
FIELD_WRITING_TYPED_KEYS = frozenset((
    # etc/caseDicts/functions/fields/* with writeControl writeTime
    'Lambda2', 'PecletNo', 'ddt', 'div', 'grad', 'magSqr', 'reconstruct', 'surfaceInterpolate', 'enstrophy',
    'flowType', 'streamFunction', 'tr', 'log', 'randomise', 'cylindrical', 'specieFlux', 'specieAdvectiveFlux',
    'specieDiffusiveFlux', 'shearStress', 'totalEnthalpy', 'turbulenceIntensity', 'writeCellCentres',
    'writeCellVolumes', 'moleFractions', 'scale',
    # the same fieldExpression / fieldsExpression family (fieldExpression.C:80-102 store, write at write())
    'blendingFactor', 'pressure', 'add', 'subtract', 'multiply', 'divide',
    # fvMeshFunctionObjects whose write() writes volume fields only
    'fieldCoordinateSystemTransform', 'nearWallFields', 'processorField', 'comfort', 'XiReactionRate', 'Qdot',
    'phaseMap', 'wallBoilingProperty',
    # D-WOBJ: etc/caseDicts/functions/control/writeObjects:18 writeControl writeTime (tutorials/XiFluid/engine2Valve2D/system/
    # functions:20 #includeFunc writeObjects(Su, Xi)); writeObjects.C:132-177 write() writes the named objects
    'writeObjects',
))
_foGenericBefore1117l = foGeneric


def foGeneric(functionObjectKey: str, options: dict, rname: str = '') -> dict:  # noqa: F811
    data = _foGenericBefore1117l(functionObjectKey, options, rname)
    if functionObjectKey in FIELD_WRITING_TYPED_KEYS and not (options or {}).get('cadence'):
        data.update({'executeControl': 'timeStep', 'writeControl': 'writeTime'})
    return data


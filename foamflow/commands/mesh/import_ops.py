# -*- coding: utf-8 -*-
"""Operations of the mesh import (family ``mesh``, work package S5-4 part B).

File > Import offers the formats of ``importing.FORMATS``; the window runs the
import (``foamflow/view/main_window/mesh_import_host.py``, attached as the
``mesh_import`` part of ``commands.shell.host``). Without a window the run,
status and cancel answer ``precondition_failed`` (``no_window``)."""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from ..shell import host
from . import importing

FAMILY = 'mesh'

_FORMAT = Param('format', 'string', choices=tuple(importing.FORMATS),
                description='foammesh (a FoamMesh hand-over file, .foammesh), openfoam (a case or constant folder), '
                'polymeshes (two or more polyMesh folders, one region each), fluent, starccm, gmsh, ideas, plot3d (a mesh file)')
_PATH = Param('path', 'string', required=False, default='', kind='path',
              description='the folder (openfoam), the .foammesh file (foammesh) or the mesh file (the converters); not for polymeshes')
_MESHES = Param('meshes', 'array', required=False, default=None, kind='path',
                schema={'type': 'array', 'items': {'type': 'string', 'x-kind': 'path'}},
                description='polymeshes: the polyMesh folders, two or more, one region each')
_NAMES = Param('region_names', 'array', required=False, default=None,
               schema={'type': 'array', 'items': {'type': 'string'}},
               description='polymeshes: the region name of each folder of meshes, in the same order')
_FLUENT = Param('fluent_regions', 'array', required=False, default=None,
                schema={'type': 'array', 'items': {'type': 'object', 'properties': {
                    'name': {'type': 'string'}, 'phase': {'type': 'string', 'enum': list(importing.PHASES)},
                    'cell_zones': {'type': 'array', 'items': {'type': 'string'}}},
                    'required': ['name', 'cell_zones']}},
                description='fluent: the regions of the Fluent regions dialog, in column order; needed when the '
                'file has more than one cell zone or a solid zone (mesh.import.status lists them)')
_HANDOFF = Param('accept_handoff_failures', 'boolean', required=False, default=False,
                 description="import a FoamMesh hand-off whose checks failed (the window's 'Import this mesh "
                 "anyway?')")
_REQUEST = (_FORMAT, _PATH, _MESHES, _NAMES, _FLUENT, _HANDOFF)


def _refuse(ex: importing.ImportInputError):
    raise ValidationFailed(str(ex), errors=[FieldError(ex.field, ex.code, str(ex), cause=ex)],
                           field=ex.field, cause=ex) from ex


def _request(format, path='', meshes=None, region_names=None, fluent_regions=None,
             accept_handoff_failures=False):
    if meshes is not None:
        names = list(region_names or [])
        if len(names) != len(meshes):
            raise ValidationFailed('give one region name per polyMesh folder', field='region_names',
                                   errors=[FieldError('region_names', 'missing',
                                                      'give one region name per polyMesh folder')])
        meshes = [{'name': n, 'path': p} for n, p in zip(names, meshes)]
    try:
        return importing.import_request({'format': format, 'path': path, 'meshes': meshes,
                                         'fluent_regions': fluent_regions,
                                         'accept_handoff_failures': accept_handoff_failures})
    except importing.ImportInputError as ex:
        _refuse(ex)


def formats() -> dict:
    from foamflow_core.run import hasUtility
    from foamflow.mesh.mesh_manager import MeshManager, MeshType
    out = []
    for key, spec in importing.FORMATS.items():
        available = True
        if key == 'starccm':      # the menu shows 'Converter not found' without ccmToFoam
            available = bool(hasUtility(MeshManager.convertUtility(MeshType.STAR_CCM)))
        out.append({'format': key, 'label': spec['label'], 'input': spec['input'],
                    'suffixes': list(spec['suffixes']), 'available': available})
    return {'formats': out}


def check(**kwargs) -> dict:
    return {'request': _request(**kwargs)}


def plan(**kwargs) -> dict:
    from foamflow.coredb import coredb
    request = _request(**kwargs)
    regions = [r for r in coredb.CoreDB().getRegions()]
    return {'request': request, 'replaces_mesh': bool(regions), 'regions': regions,
            'message': ('This action will overwrite current mesh, related configurations, and calculation '
                        'data.\nIt cannot be recovered, and changed configurations will be saved automatically.')
            if regions else 'No mesh is loaded: nothing is replaced.'}


def run(**kwargs) -> dict:
    request = _request(**kwargs)
    return host.call('mesh_import', 'start', request=request)


def status() -> dict:
    return host.call('mesh_import', 'status')


def cancel() -> dict:
    return host.call('mesh_import', 'cancel')


def fluent_regions_check(cell_zones, regions) -> dict:
    try:
        zones, out = importing.fluent_regions(cell_zones, regions)
    except importing.ImportInputError as ex:
        _refuse(ex)
    return {'cell_zones': zones, 'regions': out}


_STATUS = ('the state of the last import a command started: idle, running, waiting, imported, refused, failed, '
           'cancelled; reason (multiphase, case_in_use, handoff_failures, import_failed, fluent_regions_needed, '
           "fluent_regions_refused), messages, cell_zones (Fluent: the file's zones and phases); "
           "waiting_for (state waiting: fluent_regions, the Fluent regions dialog's answer) and dialog_open "
           '(that dialog is open now; false: the import stalled, nobody is asked); window_import_running (an '
           'import the window started itself, not a command, is running)')


def operations() -> list:
    return [
        Operation('mesh.import.formats', FAMILY, formats, (), errors=('validation_failed',), result='object', needs_case=False,
                  description="File > Import's mesh formats: what each takes (folder, file suffixes, polyMesh "
                  "list) and whether its converter is installed"),
        Operation('mesh.import.check', FAMILY, check, _REQUEST, result='object', needs_case=False,
                  errors=('validation_failed',),
                  description='check an import request (folder or file, polyMesh list, region names) and return '
                  'it normalised; nothing runs'),
        Operation('mesh.import.plan', FAMILY, plan, _REQUEST, result='object', reads=True,
                  errors=('validation_failed', 'no_case'),
                  description='plan of mesh.import.run: whether a loaded mesh, its configuration and the '
                  'calculation data are replaced'),
        Operation('mesh.import.run', FAMILY, run, _REQUEST, result='object', reads=True, writes=True,
                  errors=('validation_failed', 'precondition_failed', 'busy', 'confirm_required', 'no_case'), destructive=True,
                  plan_op='mesh.import.plan', refused_while_solver_runs=True, transaction='layer',
                  description='import the mesh in the window: the old case is moved aside, the mesh copied or '
                  'converted and loaded; anything failing puts the old case back. Returns {started}; the '
                  'outcome is in mesh.import.status',
                  source='view.main_window.main_window.MainWindow._runMeshImport'),
        Operation('mesh.import.status', FAMILY, status, (), result='object',
                  errors=('precondition_failed', 'no_case', 'validation_failed'), description=_STATUS,
                  source='view.main_window.mesh_import_host.MeshImportHost.status'),
        Operation('mesh.import.cancel', FAMILY, cancel, (), result='object',
                  errors=('precondition_failed', 'no_case', 'validation_failed'),
                  description='cancel the running converter of an import a command started (the old case comes '
                  'back); a folder copy cannot be cancelled'),
        Operation('mesh.import.fluent_regions.check', FAMILY, fluent_regions_check,
                  (Param('cell_zones', 'array', schema={'type': 'array', 'items': {'type': 'string'}},
                         description="the Fluent file's cell zones, in its order"),
                   Param('regions', 'array', schema=_FLUENT.schema,
                         description='the regions, as fluent_regions of mesh.import.run')),
                  result='object', needs_case=False, errors=('validation_failed',),
                  description="the Fluent regions dialog's OK: every zone's phase and the regions with at least "
                  "one zone, as constant/cellZonesToRegions stores them, or the dialog's refusal",
                  source='commands.mesh.importing.fluent_regions'),
    ]


# ---- R-MW Q4 (owner decision 2026-11-19): continue a waiting Fluent import ----------------------
# The window's Fluent import stops at 'waiting' while its regions dialog is open (mesh.import.status:
# waiting_for fluent_regions). mesh.import.continue gives the import the dialog's answer: the regions
# are checked by the dialog's rule, constant/cellZonesToRegions is written and the conversion runs, as
# the dialog's OK does (the dialog's OK calls this operation). Appended so no register-cited line moves.
def continue_(fluent_regions) -> dict:
    return host.call('mesh_import', 'continue_import', fluent_regions=fluent_regions)


_operations_local = operations


def operations() -> list:
    return _operations_local() + [
        Operation('mesh.import.continue', FAMILY, continue_,
                  (Param('fluent_regions', 'array', schema=_FLUENT.schema,
                         description='the regions of the Fluent regions dialog, in column order (as '
                         'fluent_regions of mesh.import.run)'),),
                  result='object', reads=True, writes=True,
                  errors=('validation_failed', 'precondition_failed', 'no_case', 'busy'),
                  refused_while_solver_runs=True, transaction='layer',
                  description="finish the window's Fluent import that waits for its regions dialog "
                  "(mesh.import.status: waiting, waiting_for fluent_regions): the dialog's OK with these "
                  'regions -- constant/cellZonesToRegions is written and the mesh is split and loaded; '
                  'returns {started}; the outcome is in mesh.import.status',
                  source='view.main_window.fluent_regions_dialog.FluentRegionsDialog._accept'),
    ]


# ---- HO3 G7: re-import of a newer .foammesh keeps the person's work --------------------------------
# mesh.import.run (format foammesh) takes ``reimport``: the API's answer to the window's question "Keep
# my settings / Replace everything" (G8: FoamFlow offers no re-import by itself until FoamMesh writes a
# case id). Rebound at the tail so no register-cited line moves (FF-H712); operations() and run() read
# _REQUEST and _request when they are called.
_REIMPORT = Param('reimport', 'boolean', required=False, default=False,
                  description='foammesh only: re-import a newer .foammesh into this project and keep your work by '
                  "FoamMesh's ids (boundaries by patchUuid, interfaces by relation id, zones by region, kind and "
                  'name): changed fields keep your value, untouched ones take the value of the new file, new ones are '
                  'filled, removed ones listed in mesh.import.summary. false: replace everything (the window '
                  "'Replace everything'). Ignored when the open mesh did not come with a FoamMesh manifest")
_requestWithoutReimport = _request


def _request(format, path='', meshes=None, region_names=None, fluent_regions=None,
             accept_handoff_failures=False, reimport=False):
    if reimport and format != 'foammesh':
        raise ValidationFailed('reimport is for a FoamMesh file (format foammesh) only', field='reimport',
                               errors=[FieldError('reimport', 'not_applicable', 'reimport is for format foammesh only')])
    out = _requestWithoutReimport(format, path, meshes, region_names, fluent_regions, accept_handoff_failures)
    if reimport:
        out['reimport'] = True
    return out


_REQUEST = _REQUEST + (_REIMPORT,)

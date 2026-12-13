# -*- coding: utf-8 -*-
"""Operations of the FoamMesh file (.foammesh) import (HO3 G2, G9).

One code path for the person and the API: File > Load Mesh > FoamMesh file, a drop
on the window, ``FoamFlow.exe <file>.foammesh`` and ``mesh.import.run`` with format
``foammesh`` all run ``MainWindow._importFoamMeshFile``, whose steps are these
operations:

* ``mesh.import.foammesh.check``  -- open and check a .foammesh without unpacking it
  (no case needed; refused with the reader's reason, or the SU2 sentence);
* ``mesh.import.foammesh.stage``  -- step: check it and unpack its mesh into a staging
  folder outside the project (refused before the project is touched);
* ``mesh.import.foammesh.copy``   -- step: the staged mesh and manifest into the case
  (the folder import), and the unchanged .foammesh kept in the case;
* ``mesh.import.foammesh.summary_write`` -- step: build and keep the import summary;
* ``mesh.import.summary``         -- the kept import summary of the open case (G9).

The steps answer ``precondition_failed`` (``window_import_step``) outside the window's
import, as the other steps of window_steps_vf4.
"""
from __future__ import annotations

from pathlib import Path

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from .window_steps_vf4 import _STEP_ERRORS, _failed, _guard

FAMILY = 'mesh'


def _refusedField(exc):
    return ValidationFailed(exc.reason, errors=[FieldError('path', 'schema_refused', exc.reason, cause=exc)],
                            field='path', cause=exc)


def check(path) -> dict:
    """Open and check the file (the reader's checks and the mesh kind); nothing is unpacked."""
    from foamflow.mesh import foammesh_import
    if not foammesh_import.isFoamMeshPath(path) or not Path(path).is_file():
        raise ValidationFailed(f'{path} is not a .foammesh file',
                               errors=[FieldError('path', 'schema_refused', 'give a .foammesh file')], field='path')
    try:
        return foammesh_import.inspectFile(path)
    except foammesh_import.FoamMeshImportRefused as exc:
        raise _refusedField(exc) from exc


async def stage(path) -> dict:
    """Step: check the file and unpack its mesh into a staging folder outside the project.
    Result ``{staged}`` (in-process: the StagedFoamMesh)."""
    _guard()
    import asyncio
    from foamflow.mesh import foammesh_import
    try:
        staged = await asyncio.to_thread(foammesh_import.stage, path)
    except Exception as exc:
        raise _failed(exc) from exc
    return {'staged': staged, 'regions': staged.regionCount}


def _isStaged(value) -> bool:
    return value is not None and hasattr(value, 'constantPath') and hasattr(value, 'source')


async def copy(staged) -> dict:
    """Step: ``MeshManager().importFoamMesh(staged)``. Result ``{check}``: the hand-off check."""
    _guard()
    if not _isStaged(staged):
        raise ValidationFailed('staged is the staged .foammesh (in-process only)',
                               errors=[FieldError('staged', 'wrong_type', 'in-process only')])
    from foamflow.mesh.mesh_manager import MeshManager
    try:
        check = await MeshManager().importFoamMesh(staged)
    except Exception as exc:
        raise _failed(exc) from exc
    return {'check': check}


def _caseConstant() -> Path:
    from foamflow.openfoam.file_system import FileSystem
    return Path(FileSystem.caseRoot()) / 'constant'


def _record():
    """Lane B's record of filled values for the open case, or None (guarded import)."""
    try:
        from foamflow.base.boundary import handoff_values
    except ImportError:
        return None
    try:
        from foamflow.openfoam.file_system import FileSystem
        return handoff_values.load_record(Path(FileSystem.caseRoot()))
    except Exception:  # noqa: BLE001 - no record: nothing listed as filled
        return None


def summary_write(staged, notes=None) -> dict:
    """Step: build the import summary from the staged file (and the record of filled values,
    when there is one) and keep it in case/constant. Result ``{summary}``."""
    _guard()
    if not _isStaged(staged):
        raise ValidationFailed('staged is the staged .foammesh (in-process only)',
                               errors=[FieldError('staged', 'wrong_type', 'in-process only')])
    from foamflow.mesh import foammesh_import
    try:
        summary = foammesh_import.buildSummary(staged.manifest, staged.provenance, sourceName=staged.source.name,
                                               record=_record(), notes=list(notes or []))
        from foamflow.mesh import foammesh_reimport
        report = foammesh_reimport.takeReport()     # HO3 G7: what a re-import kept, changed, added, removed
        if report is not None:
            summary['reimport'] = report
        foammesh_import.writeSummary(_caseConstant(), summary)
    except Exception as exc:
        raise _failed(exc) from exc
    return {'summary': summary}


def summary() -> dict:
    """The import summary kept for the open case (null when its mesh came from no .foammesh)."""
    from foamflow.mesh import foammesh_import
    kept = foammesh_import.loadSummary(_caseConstant())
    return {'summary': kept, 'lines': foammesh_import.summaryLines(kept) if kept else []}


_SRC = 'view.main_window.main_window.MainWindow._importFoamMeshFile'
_PATH = Param('path', 'string', kind='path', description='the .foammesh file')
_STAGED = Param('staged', 'any', schema={'description': 'in-process only: the staged .foammesh', 'x-in-process': True},
                description='in-process only: the result of mesh.import.foammesh.stage')


def operations() -> list:
    step = dict(family=FAMILY, result='object', reads=True, writes=True, transaction='layer', errors=_STEP_ERRORS,
                source=_SRC)
    return [
        Operation('mesh.import.foammesh.check', FAMILY, check, (_PATH,), result='object', needs_case=False,
                  errors=('validation_failed',),
                  description='open and check a FoamMesh file (.foammesh) without unpacking it: the mesh kind, '
                  'producer, route and regions, or the refusal (a damaged or changed file, an unknown version, '
                  'an SU2 mesh: "Open it in SU2Flow")', source='foamflow.mesh.foammesh_import.inspectFile'),
        Operation('mesh.import.foammesh.stage', fn=stage, long_running=True, params=(_PATH,),
                  description="step of the window's import (mesh.import.run, format foammesh): check the file and "
                  'unpack its OpenFOAM mesh into a staging folder outside the project; refused before the project '
                  'is touched. Result {staged, regions}', **step),
        Operation('mesh.import.foammesh.copy', fn=copy, long_running=True, params=(_STAGED,),
                  description="step of the window's import (mesh.import.run, format foammesh): copy the staged mesh "
                  'and its manifest into the case as the folder import does, and keep the unchanged .foammesh in '
                  'the case. Result {check}: the FoamMesh hand-off check', **step),
        Operation('mesh.import.foammesh.summary_write', fn=summary_write,
                  params=(_STAGED, Param('notes', 'array', required=False, default=None,
                                         schema={'type': 'array', 'items': {'type': 'string'}},
                                         description='notes of the import and the mesh load')),
                  description="step of the window's import (mesh.import.run, format foammesh): build the import "
                  'summary and keep it in case/constant. Result {summary}', **step),
        Operation('mesh.import.summary', FAMILY, summary, (), result='object', reads=True,
                  errors=('no_case', 'validation_failed'),
                  description='the import summary of the open case\'s FoamMesh file: producer, route, mesh counts, '
                  'regions (fluid or solid), what was filled by page, what is left for the person, what FoamMesh '
                  'marked failed or unresolved with its reasons, the FoamCAD provenance, and after a re-import '
                  '(reimport) what kept your value, what changed in the new file, what was added, renamed or '
                  'removed; null when the mesh came from no .foammesh. Result {summary, lines}',
                  source='view.main_window.foammesh_summary_dialog.FoamMeshSummaryDialog'),
    ]


OPERATION_IDS = ('mesh.import.foammesh.check', 'mesh.import.foammesh.stage', 'mesh.import.foammesh.copy',
                 'mesh.import.foammesh.summary_write', 'mesh.import.summary')

# -*- coding: utf-8 -*-
"""Operations of the workspace graphic editor's custom kinds (S6-3 part 2).

* ``results.graphic_edit.surface_iso_set`` -- the vortex kind's iso-value
  (``ResultsObjectsService.update_scaffold`` of the vortex iso-surface with
  the new ``isoValues``);
* ``results.graphic_edit.quality_fields_write`` -- "Generate Mesh-Quality
  Fields" / "Write the fields now": ``checkMesh -allGeometry`` with OpenFOAM
  13, then the chosen fields written into the time folder
  (``mesh_quality_fields.generate``), then the Results field list is told
  (``ResultsService.fields_written``);
* ``results.graphic_edit.copy_settings`` -- "Copy settings to...": the
  graphic's settings copied onto other graphics of its kind, each saved and
  redrawn (``copy_settings.copyTo``).

* ``results.graphic_edit.wall_shear_stress_write`` -- the oil-flow trace's
  ``wallShearStress`` at exactly the graphic's time and region: reused when
  it is the newest field there, else a standalone ``wallShearStress``
  function object run (``foamPostProcess -time <dir>``), its temporary log
  removed, then announced (``ResultsService.fields_written``);
* ``results.graphic_edit.wall_shear_stress_announce`` -- that announcement
  alone. While it runs ``own_wall_shear_stress_write()`` is true, so the
  graphic view does not re-trace for the write its own trace made.

Re-reading the graphic's mesh after the write stays in the window (the
loaded mesh is the window's).
"""
from __future__ import annotations

import dataclasses
from uuid import UUID

from ..errors import ExecutionFailed, FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'results.graphic_edit'


def _bad(field, code, message, **extra):
    return ValidationFailed(message, errors=[FieldError(field, code, message, **extra)])


def _scaffold(scaffold):
    if hasattr(scaffold, 'uuid') and dataclasses.is_dataclass(scaffold):
        return scaffold
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    try:
        uid = UUID(str(scaffold))
    except ValueError:
        raise _bad('scaffold', 'wrong_type', 'scaffold must be a surface uuid') from None
    found = ScaffoldsDB().findScaffold(uid)
    if found is None:
        raise NotFound(f'no surface {uid}', field='scaffold', reason='unknown_surface', id=str(uid))
    return found


async def surface_iso_set(scaffold, iso_values: str) -> dict:
    """Store the iso-values of an iso-surface (the vortex kind's iso-value)."""
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    stored = _scaffold(scaffold)
    if not hasattr(stored, 'isoValues'):
        raise _bad('scaffold', 'not_a_choice', f'surface {stored.name!r} is not an iso-surface', rule='wrong_kind')
    text = str(iso_values)
    try:
        await ResultsObjectsService.update_scaffold(stored, dataclasses.replace(stored, isoValues=text))
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='store_refused') from exc
    return {'scaffold': str(stored.uuid), 'iso_values': text}


async def quality_fields_write(time: str, fields: list) -> dict:
    """checkMesh, then the chosen mesh-quality fields written at ``time``."""
    from foamflow.services.results import mesh_quality_fields, result_files
    from foamflow.services.results.results_service import ResultsService
    names = list(dict.fromkeys(str(f) for f in (fields or [])))
    unknown = [n for n in names if n not in mesh_quality_fields.FIELDS]
    if not names or unknown:      # the service's own rule, before checkMesh runs
        text = f'choose fields from {mesh_quality_fields.FIELDS} (got {names})'
        raise ValidationFailed(text, errors=[FieldError('fields', 'not_a_choice', text, rule='not_in_choices')],
                               cause=mesh_quality_fields.MeshQualityError(text))
    try:
        result = await mesh_quality_fields.generate(result_files.case_root(), str(time), names)
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='not_written') from exc
    ResultsService.instance().fields_written([str(time)], mesh_quality_fields.SOURCE)
    return {'time': str(time), 'fields': names,
            'args': list(result.get('args') or ()) if isinstance(result, dict) else []}


async def copy_settings(graphic, targets: list) -> dict:
    """Copy the graphic's settings onto ``targets`` (each saved + redrawn)."""
    from foamflow.base.graphic import copy_settings as CS
    from .ops import resolve_graphic
    source = resolve_graphic(graphic)
    if not isinstance(targets, (list, tuple)) or not targets:
        raise _bad('targets', 'wrong_type', 'targets must be a non-empty list of graphics')
    live = [resolve_graphic(t, f'targets[{i}]') for i, t in enumerate(targets)]
    for i, t in enumerate(live):
        if t is source:
            raise _bad(f'targets[{i}]', 'not_a_choice', 'a graphic cannot copy onto itself', rule='same_graphic')
        if not CS.compatible(source, t):
            text = 'settings copy needs two graphics of the same kind'     # copyGraphic's own refusal
            raise ValidationFailed(text, errors=[FieldError(f'targets[{i}]', 'not_a_choice', text, rule='wrong_kind')],
                                   cause=ValueError(text))
    done = await CS.copyTo(source, live)
    return {str(k): list(v) for k, v in done.items()}


async def _scales_changed(graphics) -> dict:
    from foamflow.commands.results_graphics.ops import _persist
    for g in graphics:
        _persist(g)
    for g in graphics:                      # redraw once every member is stored
        await g.instanceUpdated.emit(g.uuid)
    return {'graphics': [str(g.uuid) for g in graphics]}


async def colour_scale_share(graphics: list) -> dict:
    """Give ``graphics`` one colour scale (``colour_sharing.share``)."""
    from foamflow.base.graphic import colour_sharing
    from foamflow.base.graphic.graphics_db import GraphicsDB
    from .ops import resolve_graphic
    if not isinstance(graphics, (list, tuple)):
        raise _bad('graphics', 'wrong_type', 'graphics must be a list of graphics')
    live = [resolve_graphic(g, f'graphics[{i}]') for i, g in enumerate(graphics)]
    try:
        changed = colour_sharing.share(live, list(GraphicsDB().getVisualReports().values()))
    except colour_sharing.CannotShare as exc:
        raise ValidationFailed(str(exc), errors=[FieldError('graphics', 'not_a_choice', str(exc))],
                               cause=exc) from exc
    return await _scales_changed(changed)


async def colour_scale_separate(graphic, all: bool = False) -> dict:     # noqa: A002 - the parameter's public name
    """Take ``graphic`` out of its shared colour scale (``colour_sharing.separate``)."""
    from foamflow.base.graphic import colour_sharing
    from foamflow.base.graphic.graphics_db import GraphicsDB
    from .ops import resolve_graphic
    live = resolve_graphic(graphic)
    changed = colour_sharing.separate(live, list(GraphicsDB().getVisualReports().values()), bool(all))
    if not changed:
        raise _bad('graphic', 'not_a_choice', f'{live.name} does not share its colour scale', rule='not_shared')
    return await _scales_changed(changed)


WSS_FIELD = 'wallShearStress'
_OWN_WSS = [0]


class WallShearStressError(RuntimeError):
    """A wallShearStress run that failed or wrote nothing (the oil-flow
    dialog shows it as its OilFlowError)."""


def own_wall_shear_stress_write() -> bool:
    """True while the oil-flow path announces its own wallShearStress write."""
    return _OWN_WSS[0] > 0


def wall_shear_stress_announce(time: str) -> dict:
    """``ResultsService.fields_written([time], 'wallShearStress written')``."""
    from foamflow.services.results.results_service import ResultsService
    _OWN_WSS[0] += 1
    try:
        ResultsService.instance().fields_written([str(time)], 'wallShearStress written')
    finally:
        _OWN_WSS[0] -= 1
    return {'time': str(time)}


def fields_announce(times: list, source: str) -> dict:
    """``ResultsService.instance().fields_written(times, source)``: tell the
    Results views that fields were written at these times (the vortex presets'
    Lambda2 / swirl fields, written by foamPostProcess with OpenFOAM 13)."""
    from foamflow.services.results.results_service import ResultsService
    if not isinstance(times, (list, tuple)):
        raise _bad('times', 'wrong_type', 'times must be a list of time folders')
    names = list(times)
    ResultsService.instance().fields_written(names, str(source))
    return {'times': [str(t) for t in names], 'source': str(source)}


# Q17 (owner decision 2026-12-02): v13 wallShearStress reads the flow's momentumTransportModel and stops with
# "Unable to find turbulence model" without one (wallShearStress.C:182-208); a solid region has none. Oil flow is
# refused on a case with no fluid region, and only fluid-region walls are listed.
OIL_FLOW_FLUID_REFUSAL = ("Oil flow needs a fluid region: wallShearStress reads the flow's momentum-transport "
                          "model. Accepted on a case or region with a fluid.")


def oil_flow_fluid_regions() -> list:
    """The regions of the open case whose material is a fluid (oil flow runs only there)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    return [r for r in coredb.CoreDB().getRegions() if RegionDB.getRegionProperties(r).isFluid()]


def oil_flow_wall_items() -> list:
    """The wall patches the Oil-flow dialog lists: walls of fluid regions only."""
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    return BoundaryDB.getBoundarySelectorItems(types=[BoundaryType.WALL, BoundaryType.THERMO_COUPLED_WALL],
                                               regions=oil_flow_fluid_regions())


def oil_flow_refusal(patch=None) -> str:
    """Why oil flow cannot run on this case (or on ``patch``, a boundary id); '' when it can."""
    fluids = oil_flow_fluid_regions()
    if not fluids:
        return OIL_FLOW_FLUID_REFUSAL
    if patch is not None and str(patch) not in {str(item.data) for item in oil_flow_wall_items()}:
        from foamflow.coredb.boundary_db import BoundaryDB
        try:
            region = BoundaryDB.getBoundaryRegion(str(patch))
        except (LookupError, ValueError, TypeError):
            return ''                  # an unknown patch: the trace names it
        if region not in fluids:
            return OIL_FLOW_FLUID_REFUSAL
    return ''


def _wss_environment(case_root, source: str):
    """Serial run for the serial source; the decomposition's width for processor dirs."""
    from foamflow_core.mpi import ParallelEnvironment, ParallelType
    from foamflow.openfoam import parallel
    from foamflow.services.results import result_files
    from foamflow.services.results.results_context import DECOMPOSED
    if source != DECOMPOSED:
        return ParallelEnvironment(1, ParallelType.LOCAL_MACHINE, '')
    env = parallel.getEnvironment()
    if env.isParallelOn():
        return env
    width = result_files.processor_dir_count(case_root)
    return ParallelEnvironment(max(width, 1), ParallelType.LOCAL_MACHINE, '')


async def wall_shear_stress_write(time, region: str = '', case_root=None) -> dict:
    """``wallShearStress`` at exactly ``time`` / ``region`` (the oil-flow trace's field)."""
    import uuid as uuidlib
    from pathlib import Path
    from foamflow_core.natural_name_uuid import uuidToNnstr
    from foamflow.openfoam.function_objects.collateral_fields import foWallShearStressReport
    from foamflow.openfoam.post_processing.standalone import runStandalone
    from foamflow.services.results import result_files
    from foamflow.services.results.results_service import ResultsService
    root = Path(case_root) if case_root else Path(result_files.case_root())
    region = region or ''
    resolution = ResultsService.instance().context(root).resolve(time, region or None)
    phase = foWallShearStressReport(region).get('phase')
    field = f'{WSS_FIELD}.{phase}' if phase else WSS_FIELD
    field_dir = Path(resolution.path) / region if region else Path(resolution.path)
    out = {'time': resolution.dir_name, 'region': region, 'field': field}
    if result_files.field_is_newest(field_dir, field):
        return out | {'written': False}
    name = f'delete_me_{uuidToNnstr(uuidlib.uuid4())}_wss'
    # Q16 / FF-H1462 (owner decision 2026-12-02): foamPostProcess builds its own mesh, region0 unless
    # -region is given (foamPostProcess.C:286-300); a multi-region case has no region0 polyMesh, so a named
    # region is passed as -region. A single-region case runs as before (no -region).
    fo = foWallShearStressReport(region)
    result = None
    try:
        result = await runStandalone(root, name, {f'{name}_fo': fo},
                                     parallel=_wss_environment(root, resolution.source),
                                     time=[resolution.dir_name], region=region or None)
    finally:
        (root / f'log.{name}').unlink(missing_ok=True)
    if not result.ok:
        text = (f'wallShearStress at t={resolution.dir_name} failed (rc {result.rc})'
                + (f': {result.error}' if result.error else ''))
        raise ExecutionFailed(text, cause=WallShearStressError(text), reason='run_failed')
    if not (field_dir / field).is_file():
        text = f'{field} was not written into {resolution.dir_name}'
        raise ExecutionFailed(text, cause=WallShearStressError(text), reason='not_written')
    wall_shear_stress_announce(resolution.dir_name)
    return out | {'written': True}


def operations() -> list:
    return [
        Operation('results.graphic_edit.wall_shear_stress_write', FAMILY, wall_shear_stress_write,
                  (Param('time', 'any', description='the time, a string or number (resolved through the '
                                                    'results context, no snapping)',
                         schema={'type': ['string', 'number'], 'description': 'the time, a string or number (resolved through the '
                                 'results context, no snapping)'}),
                   Param('region', 'string', required=False, default='',
                         description='the region (empty: the default region)'),
                   Param('case_root', 'string', kind='path', required=False, default=None, nullable=True,
                         description='the case folder (null: the open case)')),
                  result='object', errors=('validation_failed', 'execution_failed'), writes=True,
                  needs_case=False, transaction='layer', long_running=True, paths_declared=True,
                  description='action: wallShearStress at exactly this time and region (OpenFOAM 13 '
                              'wallShearStress function object, foamPostProcess), reused when it is the newest '
                              'field there. Result {time, region, field, written}',
                  source='openfoam.post_processing.standalone.runStandalone'),
        Operation('results.graphic_edit.wall_shear_stress_announce', FAMILY, wall_shear_stress_announce,
                  (Param('time', 'string', description='the time folder written'),),
                  result='object', errors=('validation_failed',), writes=False, needs_case=False,
                  description='action: tell the Results views that wallShearStress was written at this time '
                              '(the oil-flow path writes it itself: no re-trace for it). Result {time}',
                  source='services.results.results_service.ResultsService.fields_written'),
        Operation('results.graphic_edit.fields_announce', FAMILY, fields_announce,
                  (Param('times', 'array', description='the time folders the fields were written into',
                         schema={'type': 'array', 'items': {'type': 'string'}}),
                   Param('source', 'string', description='what wrote them (shown with the field list)')),
                  result='object', errors=('validation_failed',), writes=False, needs_case=False,
                  description='action: tell the Results views that fields were written at these times '
                              '(the Lambda2 / swirl fields of the vortex presets). Result {times, source}',
                  source='services.results.results_service.ResultsService.fields_written'),
        Operation('results.graphic_edit.surface_iso_set', FAMILY, surface_iso_set,
                  (Param('scaffold', 'any', description='the iso-surface uuid; in-process: the live scaffold',
                         schema={'type': 'string', 'description': 'the iso-surface uuid',
                                 'x-also-in-process': 'the live scaffold'}),
                   Param('iso_values', 'string', description='the iso-value text stored on the surface')),
                  result='object', errors=('no_case', 'validation_failed', 'not_found', 'execution_failed'),
                  writes=True, transaction='layer', long_running=True,
                  description='edit: the iso-value of an iso-surface (the vortex graphic\'s Iso-value). '
                              'Result {scaffold, iso_values}',
                  source='services.results.results_objects_service.ResultsObjectsService.update_scaffold'),
        Operation('results.graphic_edit.quality_fields_write', FAMILY, quality_fields_write,
                  (Param('time', 'string', description='the time folder the fields are written into'),
                   Param('fields', 'array', description='mesh-quality field keywords (nonOrthoAngle, '
                                                        'skewness, aspectRatio, cellVolume, cellDeterminant)',
                         schema={'type': 'array', 'items': {'type': 'string'}})),
                  result='object', errors=('validation_failed', 'execution_failed'), writes=True,
                  needs_case=False,      # the case folder is the service's judge (as the window did)
                  transaction='layer', long_running=True,
                  description='action: run checkMesh (OpenFOAM 13) and write the mesh-quality fields into '
                              'the time folder. Result {time, fields, args}',
                  source='services.results.mesh_quality_fields.generate'),
        Operation('results.graphic_edit.copy_settings', FAMILY, copy_settings,
                  (Param('graphic', 'any', description='the source graphic uuid; in-process: the live Graphic',
                         schema={'type': 'string', 'description': 'the source graphic uuid',
                                 'x-also-in-process': 'a live Graphic'}),
                   Param('targets', 'array', description='graphic uuids of the same kind (in-process: live '
                                                         'Graphics)', schema={'type': 'array', 'minItems': 1,
                                                                           'x-also-in-process': 'live Graphics'})),  # FF-0524
                  result='object', errors=('validation_failed', 'not_found', 'no_case'), writes=True,
                  needs_case=True, transaction='layer', long_running=True,
                  description='edit: copy the settings of a graphic onto other graphics of its kind, each saved and '
                              'redrawn. Result {target uuid: [changed names]}',
                  source='base.graphic.copy_settings.copyTo'),
        Operation('results.graphic_edit.colour_scale_share', FAMILY, colour_scale_share,
                  (Param('graphics', 'array', description='uuids of two or more graphics that show the same quantity; '
                                                          'the first one gives the colours', schema={
                      'type': 'array', 'minItems': 2, 'x-also-in-process': 'live Graphics'}),),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'), writes=True,
                  needs_case=True, transaction='layer', long_running=True,
                  description='edit: give graphics of the same quantity one colour scale and one legend; the range '
                              'covers the ones that are shown. Result {graphics: [every member]}',
                  source='base.graphic.colour_sharing.share'),
        Operation('results.graphic_edit.colour_scale_separate', FAMILY, colour_scale_separate,
                  (Param('graphic', 'any', description='a graphic that shares its colour scale (uuid)',
                         schema={'type': 'string', 'x-also-in-process': 'a live Graphic'}),
                   Param('all', 'boolean', required=False, default=False, description='true: every graphic of that scale')),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'), writes=True,
                  needs_case=True, transaction='layer', long_running=True,
                  description='edit: take a graphic out of a shared colour scale (all: end the sharing); each gets '
                              'its own scale and range back. Result {graphics: [the ones that left]}',
                  source='base.graphic.colour_sharing.separate'),
    ]


# ---------------------------------------------------------------------------- defect stage (tail, cited lines keep their place)
async def quality_fields_write(time: str, fields: list) -> dict:     # noqa: F811
    """checkMesh, then the chosen mesh-quality fields written at ``time``.
    FF-0287: a checkMesh run that fails (cannot start, or exits non-zero)
    answers reason run_failed; not_written stays for a run that went through
    but whose fields were not written (as wall_shear_stress_write)."""
    from foamflow.services.results import mesh_quality_fields, result_files
    from foamflow.services.results.results_service import ResultsService
    names = list(dict.fromkeys(str(f) for f in (fields or [])))
    unknown = [n for n in names if n not in mesh_quality_fields.FIELDS]
    if not names or unknown:      # the service's own rule, before checkMesh runs
        text = f'choose fields from {mesh_quality_fields.FIELDS} (got {names})'
        raise ValidationFailed(text, errors=[FieldError('fields', 'not_a_choice', text, rule='not_in_choices')],
                               cause=mesh_quality_fields.MeshQualityError(text))
    run = {'started': False, 'failed': False, 'proc': None}

    async def watched_run(*args, **kwargs):
        from foamflow_core.run import runUtility
        run['started'] = True
        try:
            run['proc'] = await runUtility(*args, **kwargs)
        except Exception:
            run['failed'] = True
            raise
        return run['proc']
    try:
        result = await mesh_quality_fields.generate(result_files.case_root(), str(time), names,
                                                    run_utility=watched_run)
    except Exception as exc:
        proc = run['proc']
        failed = run['failed'] or (proc is not None and getattr(proc, 'returncode', None) not in (0, None))
        raise ExecutionFailed(str(exc), cause=exc, reason='run_failed' if failed else 'not_written') from exc
    ResultsService.instance().fields_written([str(time)], mesh_quality_fields.SOURCE)
    return {'time': str(time), 'fields': names,
            'args': list(result.get('args') or ()) if isinstance(result, dict) else []}

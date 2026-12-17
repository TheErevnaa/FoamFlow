"""``results().context`` -- case/region/time/field discovery and selection
(API_CONTRACTS §4, owner API, 11 ops CTX-01..CTX-11).

Every op is a read (D/G) over the existing stores -- ``ResultsService`` /
``ResultsContext`` for times, CoreDB for regions/patches/zones, the field
files for headers, ``particle_io`` for clouds and ``ResultsViewportService`` /
``GraphicsDB`` for the selection -- except CTX-11 ``refresh``, an A op that
rescans the disk through ``ResultsService``.  No second store, no cache.

Region rule (G6 / W4-FAIL-01): a region is checked against CoreDB *before*
``ResultsContext.resolve`` is called, and ``resolve`` itself now refuses a
region with no directory at the resolved time (``RegionUnavailable``) instead
of falling back to the region-less directory.
"""
from __future__ import annotations

import logging
import sys
from decimal import Decimal
from pathlib import Path
from typing import Optional

from . import _units
from ._base import SubAPI
from ._jobs import Job, start_job
from .errors import (AmbiguousTimeError, FieldUnavailableError, NotFoundError, PersistenceError,
                     RegionUnavailableError, StaleResultError, TimeUnavailableError, ValidationError)
from .types import (ApiContext, CloudInfo, ContextSnapshot, FieldInfo, FieldRef, PatchInfo, RegionInfo,
                    Resolution, Selection, TimeInfo, ZoneInfo)

logger = logging.getLogger(__name__)

# FieldCategory value -> FieldRef.source (§1.3); 'geometry' (coordinates) is not a field.
CATEGORY_SOURCE = {'basic': 'solver', 'collateral': 'collateral', 'phase': 'phase',
                   'specie': 'species', 'userScalar': 'uds'}
FIELD_ASSOCIATIONS = ('cell',)


def _service():
    from foamflow.services.results.results_service import ResultsService
    return ResultsService.instance()


def _decimal_text(value: Decimal) -> str:
    text = format(value.normalize(), 'f')
    return '0' if text in ('-0', '') else text


def _map_lookup(exc: LookupError, time, available) -> Exception:
    from foamflow.services.results.results_context import AmbiguousTime, RegionUnavailable
    if isinstance(exc, RegionUnavailable):
        return RegionUnavailableError(str(exc), time=str(time))
    if isinstance(exc, AmbiguousTime):
        return AmbiguousTimeError(str(exc), time=str(time))
    return TimeUnavailableError(str(exc), time=str(time), available=list(available))


class ContextAPI(SubAPI):
    NAME = 'context'

    # ------------------------------------------------------------------ helpers
    def _results_context(self):
        ctx = self._require_case()
        return ctx, _service().context(ctx.case_root)

    def _regions(self) -> list:
        from foamflow.coredb import coredb
        if not coredb.loaded():
            return []
        return list(coredb.CoreDB().getRegions())

    def _check_region(self, region: str) -> str:
        """Guard step 5: the region must be a region of the open project.

        Returns the region's directory name ('' for a single-region case)."""
        if not isinstance(region, str):
            raise ValidationError(errors=[{'path': 'region', 'code': 'type',
                                           'message': f'region must be a string, got {type(region).__name__}'}])
        regions = self._regions()
        if region == '':
            if len(regions) > 1:
                raise RegionUnavailableError(
                    'this case has several regions; name one', region='', available=regions)
            return ''
        if region not in regions:
            raise RegionUnavailableError(f'region {region!r} is not a region of this case',
                                         region=region, available=regions)
        # a single-region case has no region directory level: its one region is ''
        return '' if len(regions) == 1 else region

    def _store_region(self, region: str) -> str:
        """The CoreDB name of ``region`` ('' of a single-region case is its one region)."""
        if region == '':
            regions = self._regions()
            return regions[0] if len(regions) == 1 else ''
        return region

    def _resolve(self, rc, time, region: str) -> Resolution:
        if time == 'all':
            raise ValidationError(errors=[{'path': 'time', 'code': 'not_single',
                                           'message': "'all' selects several times; resolve one time"}])
        if time is None or time == 'latest':
            value = rc.latest_value()
            if value is None:
                raise TimeUnavailableError(f'no time is available in {rc.case_root}',
                                           time=str(time), available=[])
            time = value
        try:
            return rc.resolve(time, region or None)
        except LookupError as exc:
            raise _map_lookup(exc, time, rc.times()) from exc

    # ------------------------------------------------------------------ CTX-01
    def bind(self) -> ApiContext:
        """A fresh :class:`ApiContext` of the case open now (``NoCaseError`` if none)."""
        return ApiContext.bind()

    def rebind(self):
        """A new aggregator bound to the case open now; this one keeps its context."""
        return self.api.rebind()

    # ------------------------------------------------------------------ CTX-02
    def snapshot(self) -> ContextSnapshot:
        ctx, rc = self._results_context()
        return self._snapshot_of(ctx, rc)

    @staticmethod
    def _snapshot_of(ctx: ApiContext, rc) -> ContextSnapshot:
        return ContextSnapshot(case_root=Path(rc.case_root), case_id=ctx.case_id,
                               generation=_service().generation, layout=rc.source_layout,
                               has_solved_result=bool(rc.has_solved_result()),
                               has_post_processing=bool(rc.has_post_processing),
                               serial_mesh=bool(rc.serial_mesh), decomposed_mesh=bool(rc.decomposed_mesh),
                               times=tuple(rc.times()))

    # ------------------------------------------------------------------ CTX-03
    def times(self, include_generated: bool = False) -> tuple:
        from foamflow.services.results.results_context import DECOMPOSED, SERIAL, to_decimal
        _ctx, rc = self._results_context()
        out = []
        for name in rc.times(bool(include_generated)):
            value = rc._match(to_decimal(name))
            sources = tuple(s for s, m in ((SERIAL, rc.serial), (DECOMPOSED, rc.decomposed)) if value in m)
            out.append(TimeInfo(name=name, value=_decimal_text(value), sources=sources,
                                generated=bool(value != 0 and rc._is_generated(value))))
        return tuple(out)

    # ------------------------------------------------------------------ CTX-04
    def resolve_time(self, time='latest', region: str = '') -> Resolution:
        region = self._check_region(region)
        _ctx, rc = self._results_context()
        return self._resolve(rc, time, region)

    def _resolve_case_time(self, time='latest') -> Resolution:
        """FF-1114j: the time of the whole case (a graphic's time), with no region.

        The time directories hold every region, so a multi-region case needs no region to name a time
        (``resolve_time`` with region '' asks for one, because there a region selects the data)."""
        _ctx, rc = self._results_context()
        return self._resolve(rc, time, '')

    # ------------------------------------------------------------------ CTX-05
    def regions(self) -> tuple:
        self._require_case()
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        out = []
        for name in self._regions():
            try:
                mid = RegionDB.getMaterial(name)
                kind = 'fluid' if MaterialDB.isFluid(mid) else 'solid'
                material = MaterialDB.getName(mid) or ''
            except Exception as exc:
                raise PersistenceError(f'region {name!r} has no readable material: {exc}',
                                       code='unparseable_store_value', region=name) from exc
            out.append(RegionInfo(name=name, type=kind, material=material))
        return tuple(out)

    # ------------------------------------------------------------------ CTX-06
    def fields(self, region: str = '', time='latest', *, association: str = 'cell') -> tuple:
        if association not in FIELD_ASSOCIATIONS:
            raise ValidationError(errors=[{'path': 'association', 'code': 'unsupported',
                                           'message': f'association must be one of {FIELD_ASSOCIATIONS}'}])
        region = self._check_region(region)
        _ctx, rc = self._results_context()
        resolution = None
        note = ''
        if time == 'latest' and rc.latest_value() is None:
            note = 'no time is written yet'
        else:
            resolution = self._resolve(rc, time, region)
        directory = (resolution.path / region if region else resolution.path) if resolution else None

        out, seen = [], set()
        for f, name in self._model_fields():
            source = CATEGORY_SOURCE.get(f.category.value)
            if source is None or name in seen:
                continue
            seen.add(name)
            out.append(self._field_info(FieldRef(name, region=region, source=source), directory,
                                        model_type=f.type.value, active=True, note=note))
        if directory is not None and directory.is_dir():
            for path in sorted(directory.iterdir()):
                name = path.name[:-3] if path.name.endswith('.gz') else path.name
                if name in seen or not path.is_file():
                    continue
                info = self._field_info(FieldRef(name, region=region, source='solver'), directory,
                                        model_type=None, active=False,
                                        note='written at this time; not a field of the current model')
                if info.cls and 'Field' in info.cls:
                    seen.add(name)
                    out.append(info)
        return tuple(out)

    @staticmethod
    def _model_fields() -> list:
        """Model fields of the open project as ``(Field, file name)``."""
        from foamflow.coredb import coredb
        if not coredb.loaded():
            return []
        from foamflow.openfoam.solver_field import getAvailableFields, getSolverFieldName
        # (Field, OpenFOAM file name): the API names a field by its file name
        # ('U', 'p', 'alpha.water'), never by its GUI code name ('Velocity').
        return [(f, str(getSolverFieldName(f))) for f in getAvailableFields()]

    @staticmethod
    def _field_info(ref: FieldRef, directory: Optional[Path], *, model_type, active: bool,
                    note: str) -> FieldInfo:
        path = _units.field_file(directory, ref.name) if directory is not None else None
        cls = dims = None
        if path is not None:
            try:
                header = _units.read_field_header(path)
            except OSError as exc:
                raise FieldUnavailableError(f'{path} is not readable: {exc}', field=ref.name) from exc
            cls, dims = header['class'], header['dimensions']
            if dims is None:
                note = (note + '; ' if note else '') + 'no dimensions entry in the field header'
        elif directory is not None:
            note = note or 'not written at this time'
        ftype = _units.class_ftype(cls) or model_type or ''
        unit = _units.field_unit_text(ref.name, dims)
        if dims is not None:
            # GH U-2: the unit values of this field are shown in (Pa for kinematic
            # pressure on an incompressible case); ``dimensions`` stay the file's
            from foamflow.base.units import field_units
            try:
                shown = field_units.displayFor(ref.name, dims)
                unit = shown.unit or unit
                if shown.converted:
                    note = (note + '; ' if note else '') + shown.tooltip
            except Exception:   # noqa: BLE001 - a unit problem never fails the listing
                logger.warning('unit of %s not resolved', ref.name, exc_info=True)
        return FieldInfo(ref=ref, cls=cls or '', ftype=ftype, dimensions=dims, unit=unit,
                         active=active, written_at_time=path is not None, source=ref.source, note=note)

    # ------------------------------------------------------------------ CTX-07
    def patches(self, region: str = '') -> tuple:
        self._require_case()
        region = self._check_region(region)
        from foamflow.coredb import coredb
        return tuple(PatchInfo(bcid=int(bcid), name=name or '', type=ptype or '', region=region)
                     for bcid, name, ptype in coredb.CoreDB().getBoundaryConditions(self._store_region(region)))

    # ------------------------------------------------------------------ CTX-08
    def cell_zones(self, region: str = '') -> tuple:
        self._require_case()
        region = self._check_region(region)
        from foamflow.coredb import coredb
        return tuple(ZoneInfo(czid=int(czid), name=name or '', region=region)
                     for czid, name in coredb.CoreDB().getCellZones(self._store_region(region)))

    # ------------------------------------------------------------------ CTX-09
    def clouds(self, time=None) -> tuple:
        from foamflow.base.render import particle_io
        ctx, rc = self._results_context()
        root = Path(ctx.case_root)
        wanted = None
        if time is not None:
            wanted = self._resolve(rc, time, '').value
        out = []
        for name in particle_io.caseClouds(root):
            times = particle_io.caseCloudTimes(root, name)
            if wanted is not None and not any(Decimal(repr(float(t))) == wanted or _same_time(d, wanted)
                                              for t, d in times):
                continue
            layout, fmt, decomposed = self._cloud_layout(root, name, times)
            out.append(CloudInfo(name=name, layout=layout, times=tuple(d for _t, d in times),
                                 format=fmt, decomposed=decomposed))
        return tuple(out)

    @staticmethod
    def _cloud_layout(root: Path, name: str, times) -> tuple:
        from foamflow.base.render import particle_io
        bases = [root] + particle_io.processorDirs(root)
        layout = fmt = ''
        decomposed = False
        for base in bases:
            for _t, dname in times:
                kind, directory = particle_io.cloudDirIn(base / dname, name)
                if kind is None:
                    continue
                if base != root:
                    decomposed = True
                if not layout:
                    layout = particle_io.LEGACY_DIR if kind == 'legacy' else particle_io.V13_DIR
                    marker = 'positions' if kind == 'legacy' else 'coordinates'
                    path = particle_io.findFoamFile(directory, marker)
                    try:
                        fmt = _units.read_field_header(path)['format'] or 'ascii'
                    except OSError as exc:
                        raise FieldUnavailableError(f'{path} is not readable: {exc}', cloud=name) from exc
                break
        return layout, fmt, decomposed

    # ------------------------------------------------------------------ CTX-10
    def selection(self) -> Selection:
        """The shown graphic and its time; headless (no canvas service): nothing shown."""
        _ctx, rc = self._results_context()
        vmod = sys.modules.get('foamflow.services.results.viewport_service')
        service = getattr(getattr(vmod, 'ResultsViewportService', None), '_instance', None) if vmod else None
        uid = getattr(service, 'graphic_uid', None) if service is not None else None
        if uid is None:
            return Selection(shown_graphic_id=None, time=None, region='')
        gmod = sys.modules.get('foamflow.base.graphic.graphics_db')
        graphics = getattr(getattr(gmod, 'GraphicsDB', None), '_instance', None) if gmod else None
        graphic = graphics.getVisualReport(uid) if graphics is not None else None
        if graphic is None:
            raise NotFoundError(f'the shown graphic {uid} is not in the graphics store', id=str(uid))
        return Selection(shown_graphic_id=str(uid), time=self._resolve(rc, graphic.time, ''), region='')

    # ------------------------------------------------------------------ CTX-11
    def refresh(self, hard: bool = False) -> Job:
        """Rescan the case (A op).  ``hard`` also invalidates every cached block
        (scope ALL) before the rescan; the reader applies the flags when next
        entered.  The job delivers the snapshot it produced."""
        ctx = self._guard_job('CTX-11', post_process=False)
        hard = bool(hard)

        async def run(job: Job) -> ContextSnapshot:
            service = _service()
            if hard:
                service.invalidate('results API refresh', 'ALL')
            rc = await service.refresh_context(ctx.case_root)
            job.started_generation = service.generation   # its own invalidation is not staleness
            if not ctx.is_current():
                raise StaleResultError('the case changed during the refresh', scope='CASE',
                                       started_generation=ctx.generation,
                                       current_generation=service.generation)
            return self._snapshot_of(ctx, rc)

        return start_job('CTX-11', ctx, run, key=('context.refresh', ctx.case_id))


def _same_time(dir_name: str, wanted: Decimal) -> bool:
    try:
        return Decimal(dir_name) == wanted
    except ArithmeticError:
        return False


SUBAPI = ContextAPI

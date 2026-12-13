# -*- coding: utf-8 -*-
"""``results().media`` -- screenshots, videos and image recipes
(API_CONTRACTS §8, MED-01..13; owner GFX).

A media file is named by ``ref`` = its case-relative POSIX path
(``results/media/<name>``) and identified by the sha256 of its bytes (a
PNG-sequence folder: the sha256 of its sorted ``name:sha256`` lines).  Every
ref must resolve INSIDE ``<case>/results/media``.

File work goes through the existing writers -- ``exporters.saveScreenshot``
via ``export_overlays.exportScreenshot``, ``VideoJob``/``VideoRecorder``
(cancel -> ``abort``: no partial file, D7), ``MediaService.rename/delete``,
``ProjectImageStore`` (temp + replace).  ``MediaService.announce`` runs only
after a successful export.  No QtGui/QtWidgets import here.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Optional
from uuid import UUID

from ._base import SubAPI
from ._jobs import Job, start_job
from .errors import (ConflictError, NotFoundError, PersistenceError, ReferencedError,
                     RenderContextRequired, ResultsApiError, RuntimeExecutionError,
                     TimeUnavailableError, UnsupportedError, ValidationError)
from .types import Reference, ValidationReport, _ApiValue

logger = logging.getLogger(__name__)

MEDIA_DIR = ('results', 'media')
SCREENSHOT_KEYS = ('path', 'scale', 'transparent', 'whitePaper', 'quality', 'dpi', 'samples',
                   'includeLegend', 'includeAnnotations', 'overwrite')
VIDEO_KEYS = ('path', 'fps', 'scale', 'quality', 'bitrate', 'loop', 'offscreen', 'includeLegend',
              'includeAnnotations', 'graphic', 'times', 'frames', 'overwrite')
# ScreenshotDialog / VideoRecordingDialog spin-box ranges (scene_tools.py:553-567, :789-806)
SCREENSHOT_RANGES = {'scale': (1, 8), 'quality': (1, 100), 'dpi': (0, 2400), 'samples': (0, 64)}
VIDEO_RANGES = {'fps': (1, 120), 'scale': (1, 4), 'quality': (1, 100), 'bitrate': (0, 200000)}
# the dialogs' initial values (A2 parity, W4-GFX-D12: ScreenshotDialog starts at
# 300 dpi and 8 anti-alias samples, so an omitted key means what OK means there)
SCREENSHOT_DEFAULTS = {'scale': 1, 'transparent': False, 'whitePaper': False, 'quality': 95,
                       'dpi': 300, 'samples': 8, 'includeLegend': True, 'includeAnnotations': True,
                       'overwrite': False}
VIDEO_DEFAULTS = {'fps': 15, 'scale': 1, 'quality': 85, 'bitrate': 0, 'loop': True,
                  'offscreen': False, 'includeLegend': True, 'includeAnnotations': True,
                  'overwrite': False}
BOOL_KEYS = ('transparent', 'whitePaper', 'includeLegend', 'includeAnnotations', 'overwrite',
             'loop', 'offscreen')
ALPHA_FORMATS = ('png', 'tiff')
REMOVE_POLICIES = ('refuse',)
RECIPE_KEYS = ('file', 'graphicUid', 'graphicName', 'field', 'fieldText', 'component', 'plane',
               'off', 't', 'cmap', 'view', 'camera', 'cameraView', 'res', 'created')


# --------------------------------------------------------------------- records
@dataclass(frozen=True)
class MediaFormatInfo(_ApiValue):
    id: str
    label: str
    suffix: str
    aliases: tuple
    kind: str                         # image | video
    alpha: bool
    max_frames: int
    available: bool
    reason: str = ''


@dataclass(frozen=True)
class MediaRecord(_ApiValue):
    ref: str                          # case-relative POSIX path
    sha256: str
    name: str
    uid: str
    kind: str
    size: int
    mtime: float
    valid: bool
    dims: Optional[tuple]
    properties: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MediaProperties(_ApiValue):
    ref: str
    kind: str                         # image | video
    format: str
    dims: Optional[tuple]
    alpha: Optional[bool]
    frames: Optional[int]
    fps: Optional[float]
    codec: str
    duration: Optional[float]
    frame_sha256: dict                # {'first'|'middle'|'last': sha256 of the decoded RGB(A)}
    sha256: str


@dataclass(frozen=True)
class RecipeRecord(_ApiValue):
    key: str
    ref: str
    recipe: dict


# --------------------------------------------------------------------- helpers
def _err(path: str, code: str, message: str) -> dict:
    return {'path': path, 'code': code, 'message': message}


def _service():
    from foamflow.services.results.media_service import MediaService
    return MediaService()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256(path: Path) -> str:
    if path.is_dir():
        lines = [f'{p.name}:{_sha256_file(p)}' for p in sorted(path.iterdir()) if p.is_file()]
        return hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()
    return _sha256_file(path)


def _store(root: Path):
    from foamflow.base.render.image_recipes_store import ProjectImageStore
    return ProjectImageStore(root)


def _bool_errors(spec: dict, errors: list) -> None:
    for key in BOOL_KEYS:
        if key in spec and not isinstance(spec[key], bool):
            errors.append(_err(key, 'type', f'expected true/false, got {spec[key]!r}'))


def _range_errors(spec: dict, ranges: dict, errors: list) -> None:
    for key, (lo, hi) in ranges.items():
        if key not in spec:
            continue
        value = spec[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            errors.append(_err(key, 'type', f'expected a number, got {value!r}'))
        elif not lo <= value <= hi:
            errors.append(_err(key, 'out_of_range', f'{value} is outside [{lo}, {hi}]'))


def _unknown(spec: dict, allowed, errors: list) -> None:
    for key in spec:
        if key not in allowed:
            errors.append(_err(str(key), 'unknown_key',
                               f'{key!r} is not an option (allowed: {", ".join(allowed)})'))


def _frame_digest(array) -> str:
    import numpy
    data = numpy.ascontiguousarray(array)
    return hashlib.sha256(str(data.shape).encode() + data.tobytes()).hexdigest()


def _image_props(path: Path) -> dict:
    from PIL import Image
    import numpy
    with Image.open(path) as image:
        fmt = (image.format or '').lower()
        alpha = 'A' in image.getbands()
        dims = tuple(image.size)
        digest = _frame_digest(numpy.asarray(image.convert('RGBA' if alpha else 'RGB')))
    return {'kind': 'image', 'format': {'jpeg': 'jpeg', 'tiff': 'tiff'}.get(fmt, fmt), 'dims': dims,
            'alpha': alpha, 'frames': 1, 'fps': None, 'codec': fmt, 'duration': None,
            'frame_sha256': {'first': digest, 'middle': digest, 'last': digest}}


def _video_props(path: Path) -> dict:
    """``readRecording`` (animations_render.py) plus the first/middle/last
    decoded frames' digests and the codec."""
    from foamflow.base.render.animations_render import readRecording
    import numpy
    info = readRecording(path)
    fmt = info.get('fmt') or ''
    frames, codec, digests, alpha = info.get('frames'), '', {}, None
    if path.is_dir():                                 # PNG sequence
        files = sorted(p for p in path.iterdir() if p.suffix.lower() == '.png')
        frames, codec, fmt = len(files), 'png', 'png-sequence'
        if files:
            from PIL import Image
            picks = {'first': files[0], 'middle': files[len(files) // 2], 'last': files[-1]}
            for key, f in picks.items():
                with Image.open(f) as image:
                    digests[key] = _frame_digest(numpy.asarray(image.convert('RGB')))
                    info['size'] = info.get('size') or tuple(image.size)
            alpha = False
    elif fmt == 'gif':
        from PIL import Image
        codec, alpha = 'gif', False
        with Image.open(path) as image:
            n = int(getattr(image, 'n_frames', 1))
            for key, index in (('first', 0), ('middle', n // 2), ('last', n - 1)):
                image.seek(index)
                digests[key] = _frame_digest(numpy.asarray(image.convert('RGB')))
    else:
        import imageio
        reader = imageio.get_reader(str(path))
        try:
            meta = reader.get_meta_data()
            codec = str(meta.get('codec') or '')
            count = 0
            try:
                count = reader.count_frames()
            except Exception:
                count = frames or 0
            frames = count or frames
            if frames:
                for key, index in (('first', 0), ('middle', frames // 2), ('last', frames - 1)):
                    digests[key] = _frame_digest(reader.get_data(index))
        finally:
            reader.close()
        alpha = False
    fps = info.get('fps')
    duration = (frames / fps) if frames and fps else None
    return {'kind': 'video', 'format': fmt, 'dims': tuple(info['size']) if info.get('size') else None,
            'alpha': alpha, 'frames': frames, 'fps': fps, 'codec': codec, 'duration': duration,
            'frame_sha256': digests}


STILL_KINDS = ('image/png', 'image/jpeg', 'image/tiff')     # MediaEntry.kind (MIME)


def _props(path: Path, kind: str) -> dict:
    """A still image (png/jpeg/tiff file) or a recording (gif, mp4/webm/avi,
    a PNG-sequence folder)."""
    if kind in STILL_KINDS and not path.is_dir():
        return _image_props(path)
    return _video_props(path)


class _RctxViewport:
    """The viewport face ``RecipeBackend`` asks for, over a RenderContext."""

    def __init__(self, rctx, bind):
        self._rctx = rctx
        self._bind = bind
        view = getattr(rctx, 'view', None)
        for name in ('serializeCamera', 'restoreCamera'):
            method = getattr(view, name, None)
            if callable(method):
                setattr(self, name, method)

    def currentView(self):
        return getattr(self._rctx, 'view', None)

    def showGraphic(self, graphic):
        return self._bind(graphic)


# --------------------------------------------------------------------- the sub-API
class MediaAPI(SubAPI):
    NAME = 'media'

    # ------------------------------------------------------------------ internals
    def _root(self) -> Path:
        ctx = self._require_case()
        return Path(ctx.case_root).joinpath(*MEDIA_DIR)

    def _ref_of(self, path: Path) -> str:
        return path.relative_to(Path(self.ctx.case_root)).as_posix()

    def _path(self, ref, *, must_exist: bool = True) -> Path:
        """The media path a ref names; refuses anything outside the media root."""
        root = self._root()
        if isinstance(ref, MediaRecord):
            ref = ref.ref
        if isinstance(ref, dict):
            ref = ref.get('ref', '')
        if not isinstance(ref, str) or not ref.strip():
            raise ValidationError(errors=[_err('ref', 'required', 'name a media file')])
        text = ref.strip().replace('\\', '/')
        candidate = Path(text)
        if not candidate.is_absolute():
            prefix = '/'.join(MEDIA_DIR) + '/'
            candidate = (Path(self.ctx.case_root) / text) if text.startswith(prefix) else root / text
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root.resolve())
        except (OSError, ValueError):
            raise ValidationError(errors=[_err('ref', 'outside_media', f'{ref!r} is not in {root}')])
        if resolved == root.resolve():
            raise ValidationError(errors=[_err('ref', 'outside_media', 'the media folder itself')])
        if must_exist and not resolved.exists():
            raise NotFoundError(f'no media file {ref!r}', kind='media', id=str(ref))
        return resolved

    def _entry(self, path: Path):
        for entry in _service().entries(self.ctx.case_root):
            if entry.path.resolve() == path.resolve():
                return entry
        raise NotFoundError(f'no media file {path.name!r}', kind='media', id=path.name)

    def _record(self, entry, properties: Optional[dict] = None) -> MediaRecord:
        return MediaRecord(ref=self._ref_of(entry.path.resolve()), sha256=_sha256(entry.path),
                           name=entry.path.name, uid=str(entry.uid), kind=entry.kind,
                           size=int(entry.size), mtime=float(entry.modified), valid=bool(entry.valid),
                           dims=tuple(entry.dimensions) if entry.dimensions else None,
                           properties=dict(properties or {}))

    def _check_if_match(self, path: Path, if_match: Optional[str]) -> str:
        current = _sha256(path)
        if if_match is not None and if_match != current:
            raise ConflictError('the media file changed since it was read', code='etag_mismatch',
                                expected=if_match, current=current)
        return current

    def _target(self, spec: dict, errors: list, *, video: bool):
        """(path, format id) of a screenshot / recording target."""
        from foamflow.services.results import capability_inventory as inv
        raw = spec.get('path')
        if not isinstance(raw, (str, Path)) or not str(raw).strip():
            errors.append(_err('path', 'required', 'name the file to write'))
            return None, None
        try:
            path = self._path(str(raw), must_exist=False)
        except ValidationError as exc:
            errors.extend([dict(e, path='path') for e in exc.errors])
            return None, None
        fmt = inv.videoFormatForSuffix(path.suffix) if video else inv.imageFormatForSuffix(path.suffix)
        if fmt is None:
            kinds = inv.videoExportFormats() if video else inv.imageExportFormats()
            errors.append(_err('path', 'format', f'{path.suffix or "(no suffix)"} is not one of '
                                                 f'{[s for f in kinds for s in f.suffixes]}'))
            return path, None
        fmt_id = fmt.id
        existing = path.with_suffix('') if fmt_id == 'png-sequence' else path
        if existing.exists() and not spec.get('overwrite', False):
            errors.append(_err('path', 'exists', f'{existing.name} exists (pass overwrite=true)'))
        return path, fmt_id

    # ------------------------------------------------------------------ MED-01
    def formats(self) -> dict:
        from foamflow.base.render.exporters import videoFormatUnavailableReason
        from foamflow.services.results import capability_inventory as inv
        images = tuple(MediaFormatInfo(id=f.id, label=f.label, suffix=f.suffix, aliases=tuple(f.aliases),
                                       kind='image', alpha=f.id in ALPHA_FORMATS, max_frames=1,
                                       available=True) for f in inv.imageExportFormats())
        videos = []
        for f in inv.videoExportFormats():
            reason = videoFormatUnavailableReason(f.id)
            videos.append(MediaFormatInfo(id=f.id, label=f.label, suffix=f.suffix, aliases=tuple(f.aliases),
                                          kind='video', alpha=False, max_frames=int(f.maxFrames),
                                          available=not reason, reason=reason))
        return {'images': images, 'videos': tuple(videos)}

    # ------------------------------------------------------------------ MED-02 / 03
    def list(self) -> tuple:
        self._require_case()
        return tuple(self._record(e) for e in _service().entries(self.ctx.case_root))

    def get(self, ref) -> MediaRecord:
        path = self._path(ref)
        entry = self._entry(path)
        props = {}
        if entry.valid:
            try:
                props = _props(path, entry.kind)
            except Exception as exc:
                props = {'error': f'{type(exc).__name__}: {exc}'}
        return self._record(entry, props)

    # ------------------------------------------------------------------ MED-04 / 05
    def _screenshot_errors(self, spec, rctx=None) -> tuple:
        errors: list = []
        if not isinstance(spec, dict):
            return [_err('', 'type', 'spec must be an object')], None, None
        _unknown(spec, SCREENSHOT_KEYS, errors)
        _bool_errors(spec, errors)
        _range_errors(spec, SCREENSHOT_RANGES, errors)
        path, fmt = self._target(spec, errors, video=False)
        if fmt is not None and spec.get('transparent') and fmt not in ALPHA_FORMATS:
            errors.append(_err('transparent', 'no_alpha',
                               f'{fmt.upper()} has no alpha channel; use PNG or TIFF'))
        if rctx is not None and spec.get('whitePaper') and getattr(rctx, 'scene_manager', None) is None:
            errors.append(_err('whitePaper', 'needs_scene', 'the white-paper background needs the '
                                                           'scene manager in the RenderContext'))
        return errors, path, fmt

    def validate_screenshot(self, spec: dict) -> ValidationReport:
        self._require_case()
        errors, path, fmt = self._screenshot_errors(spec)
        return ValidationReport(ok=not errors, errors=tuple(errors),
                                extra={'path': str(path) if path else None, 'format': fmt})

    def _video_errors(self, spec) -> tuple:
        from foamflow.base.render.animations_render import estimateMB
        from foamflow.base.render.exporters import videoFormatUnavailableReason
        from foamflow.services.results import capability_inventory as inv
        errors: list = []
        if not isinstance(spec, dict):
            return [_err('', 'type', 'spec must be an object')], None, None, (), {}
        _unknown(spec, VIDEO_KEYS, errors)
        _bool_errors(spec, errors)
        _range_errors(spec, VIDEO_RANGES, errors)
        path, fmt = self._target(spec, errors, video=True)
        if fmt is not None:
            reason = videoFormatUnavailableReason(fmt)
            if reason:
                errors.append(_err('path', 'format_unavailable', reason))
        times = ()
        if spec.get('times') is not None:
            times = self._video_times(spec, errors)
            frames = len(times)
        else:
            frames = spec.get('frames', 1)
            if isinstance(frames, bool) or not isinstance(frames, int) or frames < 1:
                errors.append(_err('frames', 'out_of_range', 'record at least one frame'))
                frames = 0
        if fmt is not None and frames:
            limit = inv.MEDIA_FORMATS[fmt].maxFrames
            if limit and frames > limit:
                errors.append(_err('frames', 'too_many', f'{frames} frames exceed the {fmt} limit {limit}'))
        merged = dict(VIDEO_DEFAULTS, **{k: v for k, v in spec.items() if k in VIDEO_DEFAULTS})
        extra = {'path': str(path) if path else None, 'format': fmt, 'frames': frames,
                 'times': tuple(r.dir_name for r in times)}
        try:
            extra['estimate_mb'] = round(estimateMB(frames, {'png-sequence': 'png'}.get(fmt, fmt or 'mp4'),
                                                    int(merged['quality']), int(merged['bitrate']),
                                                    float(merged['fps']), 2.07), 3)
        except (TypeError, ValueError):
            pass
        return errors, path, fmt, times, extra

    def _video_times(self, spec, errors) -> tuple:
        times = spec['times']
        if not isinstance(times, (list, tuple)) or not times:
            errors.append(_err('times', 'required', 'a time series needs at least one time'))
            return ()
        if not spec.get('graphic'):
            errors.append(_err('graphic', 'required', 'stepping through times needs the graphic'))
        out = []
        for i, t in enumerate(times):
            try:
                out.append(self.api.context.resolve_time(t))
            except ResultsApiError as exc:
                errors.append(_err(f'times[{i}]', exc.code, exc.message))
        values = [r.value for r in out]
        if any(b <= a for a, b in zip(values, values[1:])):
            errors.append(_err('times', 'order', 'times must be strictly increasing'))
        return tuple(out)

    def validate_video(self, spec: dict) -> ValidationReport:
        self._require_case()
        errors, _path, _fmt, _times, extra = self._video_errors(spec)
        return ValidationReport(ok=not errors, errors=tuple(errors), extra=extra)

    # ------------------------------------------------------------------ MED-06
    @staticmethod
    def _need_window(rctx, op: str) -> None:
        if rctx is None or getattr(rctx, 'render_window', None) is None:
            raise RenderContextRequired(f'{op} needs a RenderContext with a render window')

    def screenshot(self, rctx, spec: dict) -> Job:
        self._need_window(rctx, 'screenshot')
        ctx = self._guard_job('MED-06', post_process=False)
        errors, path, fmt = self._screenshot_errors(spec, rctx)
        if errors:
            raise ValidationError(errors=errors)
        options = dict(SCREENSHOT_DEFAULTS, **{k: v for k, v in spec.items() if k in SCREENSHOT_DEFAULTS})
        options['path'] = path
        options.pop('overwrite', None)

        async def run(job):
            from foamflow.base.render import capture_settle
            await capture_settle.settled()          # GH S11: overlays in place
            saved = _export(rctx, options)
            return self._announced(Path(saved))

        return start_job('MED-06', ctx, run, key=('media.write', str(path)))

    def _announced(self, path: Path) -> MediaRecord:
        _service().announce(path)
        entry = self._entry(path)
        return self._record(entry, _props(path, entry.kind) if entry.valid else {})

    # ------------------------------------------------------------------ MED-07
    def record_video(self, rctx, spec: dict) -> Job:
        """Record ``spec['frames']`` renders of the current view, or one frame
        per time of ``spec['times']`` with ``spec['graphic']`` stepped live
        (D-2: its time is put back afterwards).  Cancel -> ``abort``: no
        partial file (D7)."""
        self._need_window(rctx, 'record_video')
        ctx = self._guard_job('MED-07', post_process=False)
        errors, path, fmt, times, _extra = self._video_errors(spec)
        if errors:
            raise ValidationError(errors=errors)
        live = None
        if times:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            try:
                uid = UUID(str(spec['graphic']))
            except ValueError:
                raise ValidationError(errors=[_err('graphic', 'not_a_uuid', 'not a graphic id')])
            live = GraphicsDB().getVisualReports().get(uid)
            if live is None:
                raise UnsupportedError('the graphic is not loaded in this session', reason='not_loaded',
                                       id=str(uid))
        settings = dict(VIDEO_DEFAULTS, **{k: v for k, v in spec.items() if k in VIDEO_DEFAULTS})
        settings['path'] = path
        frames = len(times) if times else int(spec.get('frames', 1))

        async def run(job):
            from foamflow.base.render import capture_settle, exporters
            from foamflow.base.render.export_overlays import temporarilyApplyExportOverlays
            from foamflow.base.render.video_job import VideoJob
            refresh = rctx.refresh or (lambda: None)
            restore = temporarilyApplyExportOverlays(rctx.scene_manager,
                                                     includeLegend=settings['includeLegend'],
                                                     includeAnnotations=settings['includeAnnotations'])
            video = VideoJob(rctx.render_window, settings, exporters.VideoRecorder,
                             restoreOverlays=restore, refresh=refresh)
            liveTime = live.time if live is not None else None
            finished = False
            _media_dir(path)
            video.start()
            try:
                for i in range(frames):
                    if live is not None:
                        live.time = times[i].dir_name
                        await live.updatePolyMesh()
                    await capture_settle.settled()  # GH S11: overlays in place
                    refresh()
                    rctx.render_window.Render()
                    if not video.capture():
                        raise RuntimeExecutionError(f'frame {i + 1} of {frames} was not recorded')
                    job.set_progress((i + 1) / frames)
                    await asyncio.sleep(0)
                saved, truncated, max_frames = video.finish()
                finished = True
            finally:
                if not finished:
                    video.abort()
                if live is not None and live.time != liveTime:
                    live.time = liveTime
                    try:
                        await live.updatePolyMesh()
                    except Exception:
                        logger.exception('media: the graphic time was not restored')
            record = self._announced(Path(saved))
            if truncated:
                record.properties['truncated_at'] = max_frames
            return record

        return start_job('MED-07', ctx, run, times=[r.value for r in times] or None,
                         key=('media.write', str(path)))

    # ------------------------------------------------------------------ MED-08 / 09
    def _recipe_refs(self, path: Path) -> list:
        store = _store(self._root())
        key = store.keyFor(path)
        return [Reference('image_recipe', key, key, 'file')] if key in store.recipeKeys() else []

    def rename(self, ref, name: str, *, if_match: Optional[str] = None) -> MediaRecord:
        """``MediaService.rename`` (keeps the file type) and the recipe key in
        the same op: a store that cannot be written renames the file back."""
        self._guard_mutation('MED-08')
        path = self._path(ref)
        self._check_if_match(path, if_match)
        if not isinstance(name, str) or not Path(name).name.strip() or Path(name).name != name.strip():
            raise ValidationError(errors=[_err('name', 'invalid', 'a plain file name is required')])
        entry = self._entry(path)
        try:
            target = _service().rename(entry, name)
        except FileExistsError as exc:
            raise ConflictError(f'{Path(str(exc)).name} exists', code='duplicate_name', name=name)
        except (OSError, ValueError) as exc:
            raise PersistenceError(f'rename failed: {exc}', code='store_refused')
        store = _store(self._root())
        if not store.moveRecipe(path, target):
            back = self._entry(target)
            _service().rename(back, path.name)
            raise PersistenceError('the image recipe store could not be written; the rename was undone',
                                   code='store_refused')
        return self._record(self._entry(target))

    def remove(self, ref, *, policy: str = 'refuse', if_match: Optional[str] = None) -> Reference:
        self._guard_mutation('MED-09')
        if policy not in REMOVE_POLICIES:
            raise UnsupportedError('a media file is only removed when nothing refers to it',
                                   reason='policy', policy=policy)
        path = self._path(ref)
        self._check_if_match(path, if_match)
        refs = self._recipe_refs(path)
        if refs:
            raise ReferencedError(f'{path.name} has an image recipe', references=refs)
        entry = self._entry(path)
        try:
            _service().delete(entry)
        except (OSError, ValueError) as exc:
            raise PersistenceError(f'remove failed: {exc}', code='store_refused')
        return Reference('media', self._ref_of(path), path.name, 'removed')

    # ------------------------------------------------------------------ MED-10 / 11
    def recipes(self) -> tuple:
        root = self._root()
        store = _store(root)
        return tuple(self._recipe_record(store, key) for key in store.recipeKeys())

    def _recipe_record(self, store, key: str) -> RecipeRecord:
        root = self._root()
        recipe = store.recipe(root / key)
        path = Path(key) if Path(key).is_absolute() else root / key
        try:
            ref = path.resolve().relative_to(Path(self.ctx.case_root).resolve()).as_posix()
        except ValueError:
            ref = str(path)
        return RecipeRecord(key=key, ref=ref, recipe=recipe.toDict())

    def recipe(self, name: str) -> RecipeRecord:
        store = _store(self._root())
        for key in store.recipeKeys():
            if name in (key, Path(key).name, Path(key).stem):
                return self._recipe_record(store, key)
        raise NotFoundError(f'no image recipe {name!r}', kind='image_recipe', id=str(name))

    def save_recipe(self, recipe: dict) -> RecipeRecord:
        from foamflow.base.render.image_recipes_store import CAMERAS, PLANES, ImageRecipe
        self._guard_mutation('MED-11')
        if not isinstance(recipe, dict):
            raise ValidationError(errors=[_err('', 'type', 'recipe must be an object')])
        errors: list = []
        _unknown(recipe, RECIPE_KEYS, errors)
        try:
            path = self._path(recipe.get('file', ''), must_exist=False)
        except ValidationError as exc:
            errors.extend([dict(e, path='file') for e in exc.errors])
            path = None
        uid = recipe.get('graphicUid', '')
        try:
            self.api.graphics.get(uid)
        except ResultsApiError as exc:
            errors.append(_err('graphicUid', exc.code, exc.message))
        if recipe.get('view', 'Iso') not in CAMERAS:
            errors.append(_err('view', 'enum', f'one of {CAMERAS}'))
        if recipe.get('plane', '') not in ('',) + tuple(PLANES):
            errors.append(_err('plane', 'enum', f'one of {tuple(PLANES)}'))
        if 't' in recipe:
            try:
                resolution = self.api.context.resolve_time(recipe['t'])
                if resolution.value != Decimal(str(recipe['t'])):
                    raise TimeUnavailableError(f't={recipe["t"]} is not a written time')
            except ResultsApiError as exc:
                errors.append(_err('t', exc.code, exc.message))
        if recipe.get('cmap'):
            from foamflow.base.graphic.color_scheme import ColormapScheme
            if recipe['cmap'] not in ColormapScheme.__members__:
                errors.append(_err('cmap', 'enum', f'one of {list(ColormapScheme.__members__)}'))
        if errors:
            raise ValidationError(errors=errors)
        store = _store(self._root())
        data = ImageRecipe.fromDict(recipe)
        store.setRecipe(path, data, save=False)
        if not store.save():
            raise PersistenceError('the image recipe store could not be written', code='store_refused')
        return self._recipe_record(_store(self._root()), store.keyFor(path))

    # ------------------------------------------------------------------ MED-12
    def apply_recipe(self, rctx, name: str, *, path=None, overwrite: bool = True) -> Job:
        """Re-render a recipe through ``RecipeBackend`` (apply -> screenshot ->
        restore).  Writes the recipe's own file unless ``path`` names another;
        the recipe time must be a written time (no nearest-time snap)."""
        from foamflow.base.render.image_recipes_store import ImageRecipe, RecipeBackend
        self._need_window(rctx, 'apply_recipe')
        ctx = self._guard_job('MED-12', post_process=False)
        record = self.recipe(name)
        recipe = ImageRecipe.fromDict(record.recipe)
        resolution = self.api.context.resolve_time(recipe.t)
        if resolution.value != Decimal(repr(float(recipe.t))) and \
                float(resolution.value) != float(recipe.t):
            raise TimeUnavailableError(f'the recipe time t={recipe.t} is not written any more',
                                       time=str(recipe.t))
        target = path if path is not None else record.ref
        errors, out, _fmt = self._screenshot_errors({'path': str(target), 'overwrite': bool(overwrite)}, rctx)
        if errors:
            raise ValidationError(errors=errors)
        bind = rctx.bind
        if bind is None:
            from foamflow.services.results.viewport_service import ResultsViewportService
            bind = ResultsViewportService().bindGraphic
        options = dict(SCREENSHOT_DEFAULTS, path=out)
        options.pop('overwrite', None)

        async def run(job):
            backend = RecipeBackend(viewportFn=lambda: _RctxViewport(rctx, bind),
                                    timeDirFn=lambda value: resolution.dir_name)
            token = await backend.apply(recipe)
            try:
                saved = await _settledExport(rctx, options)     # FF-0759: overlays in place, as MED-1
            finally:
                await backend.restore(token)
            return self._announced(Path(saved))

        return start_job('MED-12', ctx, run, times=[resolution.value], key=('media.write', str(out)))

    # ------------------------------------------------------------------ MED-13
    def decode(self, ref) -> Job:
        ctx = self._require_case()
        path = self._path(ref)
        entry = self._entry(path)
        if not entry.valid:
            raise UnsupportedError(f'{path.name} is not a readable image or video', reason='invalid',
                                   ref=self._ref_of(path))
        ref_text = self._ref_of(path)

        async def run(job):
            props = await asyncio.get_running_loop().run_in_executor(None, _props, path, entry.kind)
            return MediaProperties(ref=ref_text, sha256=_sha256(path), **props)

        return start_job('MED-13', ctx, run, key=('media.decode', ref_text))


SUBAPI = MediaAPI


def _media_dir(path: Path) -> None:
    """Create ``<case>/results/media`` the way the dialogs do
    (``exporters.defaultMediaDir``)."""
    from foamflow.base.render.exporters import defaultMediaDir; path = _underMediaRoot(path)   # FF-0759
    defaultMediaDir(Path(path).parent.parent.parent)


# FF-0759: a media file may sit in a subfolder of <case>/results/media.  The
# media root is found by name (results/media) instead of a fixed depth, so a
# subfolder no longer creates a stray <case>/results/results/media, and the
# file's own folder is created too.  Returns a path whose third parent is the
# case root, which _media_dir hands to defaultMediaDir.
def _underMediaRoot(path) -> Path:
    path = Path(path)
    for folder in path.parents:
        if folder.name == 'media' and folder.parent.name == 'results':
            path.parent.mkdir(parents=True, exist_ok=True)
            return folder / path.name
    return path


def _export(rctx, options: dict):
    """``exportScreenshot`` with the RenderContext's scene manager (no-op
    background/overlay handling without one)."""
    from foamflow.base.render.export_overlays import exportScreenshot
    _media_dir(options['path'])
    refresh = rctx.refresh or (lambda: None)
    if rctx.scene_manager is None:
        return exportScreenshot(rctx.render_window, None, refresh, options,
                                snapshot=lambda _sm: [], restore=lambda _state: None,
                                overlays=lambda _sm, **_kw: (lambda: None))
    return exportScreenshot(rctx.render_window, rctx.scene_manager, refresh, options)


__all__ = ['MediaAPI', 'MediaRecord', 'MediaFormatInfo', 'MediaProperties', 'RecipeRecord', 'SUBAPI']


# ---------------------------------------------------------------------------
# FF-0281 (step 4 S4, 2026-11-20): screenshot, record_video and apply_recipe take
# the RenderContext by value too: ``{"viewport": "current"}`` is the app's open
# Results viewport (graphics.render_context_of).  An in-process RenderContext
# is taken as before.  Appended: the lines above are register-cited (FF-H712).
def _taking_render_context_json(method, op: str):
    import functools

    @functools.wraps(method)
    def wrapped(self, rctx, *args, **kwargs):
        from .graphics import render_context_of
        return method(self, render_context_of(rctx, op), *args, **kwargs)
    return wrapped


MediaAPI.screenshot = _taking_render_context_json(MediaAPI.screenshot, 'screenshot')
MediaAPI.record_video = _taking_render_context_json(MediaAPI.record_video, 'record_video')
MediaAPI.apply_recipe = _taking_render_context_json(MediaAPI.apply_recipe, 'apply_recipe')


async def _settledExport(rctx, options):
    """FF-0759: await the capture settle (off-thread overlays in place, GH S11), then export.
    MED-12 apply_recipe captures through here after ``backend.apply``, as MED-1 screenshot does."""
    from foamflow.base.render import capture_settle
    await capture_settle.settled()
    return _export(rctx, options)

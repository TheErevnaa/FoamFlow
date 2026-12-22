#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Image export backend (WP-27b, N-30). No Qt imports.

Captures through the existing `exporters.saveScreenshot`, then post-processes
with `image_post` (Pillow). Vector output: matplotlib for plots,
`vtkGL2PSExporter` for 3D, with a raster-embedded fallback that is flagged in
`ExportResult.rasterFallback`. After-export actions are DATA
(`afterAction` / `afterTarget`); the UI performs them.

`exporters.exportImage` / `exporters.export` delegate here.
"""
from __future__ import annotations

import base64
import dataclasses
import io
import logging
import os
import re
import tempfile
import zipfile
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from foamflow.base.render import image_post as ip
from foamflow.base.render.exporters import saveScreenshot
from foamflow.base.render.capture_settle import settleBeforeCapture
from foamflow.core_utils.atomic_io import atomic_path

logger = logging.getLogger(__name__)

VECTOR_FORMATS = ('svg', 'pdf', 'eps', 'ps')
RASTER_FORMATS = ('png', 'jpg', 'jpeg', 'bmp', 'tif', 'tiff')


@dataclass
class ExportResult:
    paths: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    rasterFallback: bool = False      # vector requested, raster embedded
    backend: str = ''                 # raster | matplotlib | gl2ps | raster-fallback
    zipPath: str = ''
    afterAction: str = 'none'         # none | open | folder | copy
    afterTarget: str = ''             # file or folder the UI acts on


def gl2psAvailable() -> bool:
    try:
        from vtkmodules.vtkIOExportGL2PS import vtkGL2PSExporter  # noqa: F401
    except ImportError:
        return False
    return True


def exportImage(renderWindow, path, spec, framing=None) -> ExportResult:
    """`export` for one render window, writing to ``path`` (overrides spec.path)."""
    return export(dataclasses.replace(spec, path=str(path)), renderWindow, framing)


def _unwrap(source):
    inner = getattr(source, 'renderWindow', None)
    return inner if inner is not None and not hasattr(source, 'savefig') else source


def _isWindow(src) -> bool:
    return hasattr(src, 'GetRenderers') and hasattr(src, 'Render')


def _isFigure(src) -> bool:
    return hasattr(src, 'savefig')


def _firstRenderer(window):
    renderers = window.GetRenderers()
    renderers.InitTraversal()
    return renderers.GetNextItem()


def _defaultFraming():
    """WP-34 service when importable (it needs no Qt to import), else None."""
    try:
        from foamflow.view.results.graphics.viewport_framing import framing
        return framing()
    except Exception:
        return None


def _contextFor(framing, window, spec):
    """Reset the camera window centre for export unless the user wants the view as seen."""
    if spec.asSeen:
        return nullcontext()
    if framing is None:
        framing = _defaultFraming()
    if framing is None:
        return nullcontext()
    return framing.resetForExport(_firstRenderer(window))


def _captureWindow(window, spec, framing, wantAlpha: bool, scene=None):
    from PIL import Image
    width = max(1, int(window.GetSize()[0]))
    mag = _magnification(spec, width)
    fd, tmp = tempfile.mkstemp(suffix='.png', prefix='ffexport_')
    os.close(fd)
    worldPerPx = None
    try:
        with _contextFor(framing, window, spec), _exportScene(window, spec, scene):
            saveScreenshot(window, Path(tmp), magnification=mag,
                           transparentBackground=wantAlpha, whole=True)
            worldPerPx = _worldPerPixel(window, mag)
        with Image.open(tmp) as handle:
            img = handle.convert('RGBA')
            img.load()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    img.info['ffCaptured'] = True
    if worldPerPx:
        img.info['ffWorldPerPx'] = worldPerPx
    return img, mag


def _magnification(spec, windowWidth: int) -> int:
    """Window x factor captures at that factor; otherwise enough to reach the width."""
    if spec.extra.get('sizeMode') == 'window':
        return max(1, min(8, int(spec.extra.get('mult', 1) or 1)))
    return max(1, min(8, -(-int(spec.widthPx) // max(1, windowWidth))))


def _worldPerPixel(window, mag: int):
    """Model length per captured pixel at the focal point (for the scale ruler)."""
    import math
    try:
        renderer = _firstRenderer(window)
        camera = renderer.GetActiveCamera()
        height = max(1, int(window.GetSize()[1])) * max(1, int(mag))
        if camera.GetParallelProjection():
            world = 2.0 * camera.GetParallelScale()
        else:
            world = 2.0 * camera.GetDistance() * math.tan(math.radians(camera.GetViewAngle()) / 2.0)
        return world / height if world > 0 else None
    except Exception:
        return None


def _exportBackground(spec):
    """The plain background colour to render a 3D view on, as 0..1 floats, or
    None to leave the canvas as it is (screen, or transparent: alpha 0)."""
    if spec.transparent:
        return None
    colour = spec.background or ('#ffffff' if spec.extra.get('whitePaper') else None)
    if not colour:
        return None
    try:
        return tuple(c / 255.0 for c in ip.parse_color(colour))
    except ip.ImagePostError:
        return None


@contextmanager
def _exportScene(window, spec, scene=None):
    """Background (SCN-09) and Include options (SCN-10) on the 3D view for the
    capture only; everything is put back afterwards."""
    from foamflow.base.render import export_overlays as eo
    undo = []
    try:
        rgb = _exportBackground(spec)
        if rgb is not None:
            undo.append(eo.setWindowBackground(window, rgb))
        undo.append(eo.hideWindowOverlays(
            window, legend=bool(spec.legend), axes=bool(spec.extra.get('axes', True)),
            stamp=bool(spec.extra.get('stamp', True)), annotations=bool(spec.annotations),
            sceneManager=scene))
        undo.append(_antiAlias(window, spec))
        yield
    finally:
        for fn in reversed(undo):
            try:
                fn()
            except Exception:
                logger.debug('export: restore failed', exc_info=True)


def _antiAlias(window, spec):
    """Anti-aliasing (multisamples) for the capture (SCN-15)."""
    if 'antiAlias' not in spec.extra or not hasattr(window, 'SetMultiSamples'):
        return lambda: None
    from foamflow.base.render.quality import keepsOwnSamples
    try:
        if keepsOwnSamples(window):
            return lambda: None
        old, new = window.GetMultiSamples(), max(0, int(spec.extra['antiAlias']))
        if old == new:
            return lambda: None
        window.SetMultiSamples(new)
    except Exception:
        return lambda: None
    return lambda: window.SetMultiSamples(old)


def _sceneOf(source):
    """The SceneManager that came with a view source (time stamp, annotations)."""
    scene = getattr(source, 'sceneManager', None)
    if callable(scene) and not hasattr(scene, '_renderer'):
        try:
            scene = scene()
        except Exception:
            scene = None
    return scene


def _figureToImage(fig, dpi: int):
    from PIL import Image
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=max(1, int(dpi)))
    buf.seek(0)
    img = Image.open(buf).convert('RGBA')
    img.load()
    return img


def _rasterise(src, spec, framing, warnings, scene=None):
    from PIL import Image
    if isinstance(src, Image.Image):
        return src.convert('RGBA'), 1
    if isinstance(src, (str, Path)):
        with Image.open(src) as handle:
            img = handle.convert('RGBA')
            img.load()
        return img, 1
    if _isFigure(src):
        return _figureToImage(src, spec.dpi), 1
    if _isWindow(src):
        fmt = (spec.fmt or 'png').lower()
        alpha = bool(spec.transparent) and fmt in ('png', 'tif', 'tiff')
        if spec.transparent and not alpha:
            warnings.append(f'{fmt.upper()} cannot store transparency; '
                            f'exporting with an opaque background')
        return _captureWindow(src, spec, framing, alpha, scene)
    raise TypeError(f'Cannot export a {type(src).__name__}: expected a render '
                    f'window, matplotlib figure, PIL image or image path')


def targetSize(spec):
    """Output size in pixels: print mm at DPI, or the pixel fields."""
    if spec.sizeByPrint:
        return ip.print_size_px(spec.printWidthMm, spec.printHeightMm, spec.dpi)
    return max(1, int(spec.widthPx)), max(1, int(spec.heightPx))


def processImage(img, spec, mag: int = 1, warnings: Optional[list] = None):
    """crop -> remove white -> background -> colouring -> size -> title -> ruler."""
    warnings = warnings if warnings is not None else []
    tw, th = targetSize(spec)
    worldPerPx = img.info.get('ffWorldPerPx')
    captured = bool(img.info.get('ffCaptured'))
    try:
        if spec.crop == 'tight':
            img = ip.crop_tight(img, margin=int(spec.extra.get('cropMargin', 0)),
                                tol=int(spec.extra.get('cropTol', 0)))
        elif spec.crop == 'aspect':
            img = ip.crop_aspect_around(img, float(spec.extra.get('aspectRatio') or tw / th),
                                        margin=int(spec.extra.get('cropMargin', 0)),
                                        tol=int(spec.extra.get('cropTol', 0)))
        elif spec.crop == 'region':
            if spec.cropRegion is None:
                raise ip.ImagePostError('Region crop selected but no region given')
            img = ip.crop_region(img, tuple(int(v) * mag for v in spec.cropRegion))
    except ip.ImagePostError as exc:
        warnings.append(f'Crop skipped: {exc}')
    if spec.removeWhite:
        img = ip.remove_white(img, tol=int(spec.extra.get('whiteTol', 0)),
                              soft=int(spec.extra.get('whiteSoft', 0)),
                              border_connected=bool(spec.extra.get('whiteBorderOnly', False)))
    if spec.background and not spec.transparent and not spec.removeWhite:
        img = ip.set_background(img, spec.background)   # Remove white keeps its alpha
    img = ip.apply_colouring(img, spec.colouring)
    croppedWidth = img.width
    img = _fitSize(img, spec, tw, th, warnings, captured)
    if worldPerPx:
        worldPerPx *= croppedWidth / float(img.width)
    if spec.title:
        img = ip.add_title(img, spec.title)
    if spec.ruler:
        img = _drawRuler(img, spec, worldPerPx, warnings)
    return img


def _fitSize(img, spec, tw: int, th: int, warnings: list, captured: bool):
    """SCN-12: the written size is the size the form shows.  Window x factor
    keeps the captured pixels; 'width fixed, height follows the crop' scales
    to the width; otherwise the exact box, letterboxed when the aspect differs."""
    if spec.extra.get('sizeMode') == 'window' and captured:
        return img
    if spec.extra.get('heightFollows'):
        return ip.resize_to(img, tw, max(1, int(round(tw * img.height / float(img.width)))))
    if abs(img.width / img.height - tw / th) > 0.01 * (tw / th):
        warnings.append(f'Aspect {img.width}x{img.height} differs from the requested '
                        f'{tw}x{th}; the image was fitted inside it and padded, not stretched')
        fill = None
        if spec.background and not spec.transparent and not spec.removeWhite:
            fill = ip.parse_color(spec.background) + (255,)
        return ip.pad_to(ip.fit_within(img, tw, th), tw, th, fill)
    return ip.resize_to(img, tw, th)


def _drawRuler(img, spec, worldPerPx, warnings: list):
    """SCN-11: a bar that shows on its background, with a length label."""
    length = int(spec.extra.get('rulerLengthPx', img.width // 5))
    length = max(1, min(length, int(img.width * 0.6)))
    label = str(spec.extra.get('rulerLabel', '') or '')
    if not label and worldPerPx:
        nice = ip.nice_length(length * worldPerPx)
        length = max(1, int(round(nice / worldPerPx)))
        label = f'{nice:g} m'
    elif not label:
        label = f'{length} px'
    margin = max(6, img.width // 50)
    ink = ip.ink_for(img, (0, img.height - margin - max(24, img.height // 8),
                           length + 2 * margin, img.height))
    try:
        return ip.add_ruler(img, length, label, color=ink)
    except ip.ImagePostError as exc:
        warnings.append(f'Scale ruler skipped: {exc}')
        return img


def _compression(spec, fmt: str):
    """The form's PNG level / TIFF mode (SCN-15); None keeps the writer default."""
    if fmt == 'png' and spec.extra.get('pngCompression') is not None:
        return int(spec.extra['pngCompression'])
    if fmt in ('tif', 'tiff') and spec.extra.get('tiffCompression'):
        return str(spec.extra['tiffCompression'])
    return None


def _suffixed(path: Path, fmt: str) -> Path:
    return path.with_suffix('.' + {'jpeg': 'jpg', 'tif': 'tiff'}.get(fmt, fmt))


def _embedAsVector(img, path: Path, fmt: str, dpi: int):
    """Raster inside a vector container (the flagged fallback)."""
    flat = img.convert('RGB') if fmt != 'svg' else img
    if fmt == 'pdf':
        flat.save(str(path), format='PDF', resolution=float(dpi))
    elif fmt in ('eps', 'ps'):
        buf = io.BytesIO()
        flat.save(buf, format='EPS')
        text = _scalePostScript(buf.getvalue().decode('latin-1'), 72.0 / max(1, int(dpi)))
        path.write_bytes((_epsToPs(text) if fmt == 'ps' else text).encode('latin-1'))
    else:
        buf = io.BytesIO()
        flat.save(buf, format='PNG')
        data = base64.b64encode(buf.getvalue()).decode('ascii')
        path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{img.width}" height="{img.height}" '
            f'viewBox="0 0 {img.width} {img.height}">'
            f'<image width="{img.width}" height="{img.height}" '
            f'xlink:href="data:image/png;base64,{data}"/></svg>\n', encoding='utf-8')


_BBOX = re.compile(r'^(%%(?:HiRes)?BoundingBox:)\s*(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$', re.M)
_MEDIA = re.compile(r'^(%%DocumentMedia:\s*\S+)\s+(\S+)\s+(\S+)(.*)$', re.M)
_SCALE = re.compile(r'^(\S+)\s+(\S+)\s+scale\s*$', re.M)


def _scalePostScript(text: str, factor: float) -> str:
    """Scale an EPS/PS page by ``factor``: the bounding box, the media and the
    first ``sx sy scale`` (gl2ps writes '1.0 1.0 scale', Pillow 'W H scale')."""
    if abs(factor - 1.0) < 1e-9:
        return text
    num = lambda v: f'{float(v) * factor:.4f}'.rstrip('0').rstrip('.')   # noqa: E731

    def box(m):
        conv = num if 'HiRes' in m.group(1) else (lambda v: str(int(round(float(v) * factor))))
        return m.group(1) + ' ' + ' '.join(conv(m.group(i)) for i in range(2, 6))
    text = _BBOX.sub(box, text)
    text = _MEDIA.sub(lambda m: f'{m.group(1)} {num(m.group(2))} {num(m.group(3))}{m.group(4)}', text)
    return _SCALE.sub(lambda m: f'{num(m.group(1))} {num(m.group(2))} scale', text, count=1)


def _epsToPs(text: str) -> str:
    """SCN-04: a real one-page PostScript document from an EPS body (Pillow
    has only an EPS writer): no EPSF header, a page size and a showpage."""
    lines = text.split('\n')
    lines[0] = '%!PS-Adobe-3.0'
    body = '\n'.join(lines)
    box = _BBOX.search(body)
    if box and '%%DocumentMedia' not in body:
        media = f'%%DocumentMedia: Custom {box.group(4)} {box.group(5)} 0 () ()'
        body = body.replace('%%EndComments', media + '\n%%EndComments', 1)
    if 'showpage' not in body:
        body = body.rstrip('\n') + '\nshowpage\n%%Trailer\n%%EOF\n'
    return body


_SVG_SIZE = re.compile(r'(<svg\b[^>]*?\bwidth=")([\d.]+)(\w*)("[^>]*?\bheight=")([\d.]+)(\w*)(")', re.S)


def _vectorScale(spec, width: float, height: float) -> float:
    """SCN-14: the factor that takes a gl2ps page (window pixels = points) to
    the requested size: print width in points, else the pixel fields."""
    if width <= 0 or height <= 0:
        return 1.0
    if spec.extra.get('sizeMode') == 'window':
        return float(max(1, int(spec.extra.get('mult', 1) or 1)))
    if spec.sizeByPrint and spec.printWidthMm:
        return spec.printWidthMm / 25.4 * 72.0 / width
    tw, th = max(1, int(spec.widthPx)), max(1, int(spec.heightPx))
    if spec.extra.get('heightFollows'):
        return tw / width
    return min(tw / width, th / height)


def _resizeVector(path: Path, fmt: str, spec, warnings: list) -> None:
    """Scale a gl2ps file (written at the window size) to the requested size."""
    if fmt == 'svg':
        text = path.read_text(encoding='utf-8')
        m = _SVG_SIZE.search(text)
        if not m:
            return
        k = _vectorScale(spec, float(m.group(2)), float(m.group(5)))
        if abs(k - 1.0) > 1e-6:
            text = _SVG_SIZE.sub(lambda g: f'{g.group(1)}{float(g.group(2)) * k:.2f}{g.group(3)}'
                                           f'{g.group(4)}{float(g.group(5)) * k:.2f}{g.group(6)}'
                                           f'{g.group(7)}', text, count=1)
            path.write_text(text, encoding='utf-8')
    elif fmt in ('eps', 'ps'):
        text = path.read_bytes().decode('latin-1')
        box = _BBOX.search(text)
        if not box:
            return
        k = _vectorScale(spec, float(box.group(4)) - float(box.group(2)),
                         float(box.group(5)) - float(box.group(3)))
        path.write_bytes(_scalePostScript(text, k).encode('latin-1'))
    elif fmt == 'pdf':
        try:
            from pypdf import PdfWriter
        except ImportError:
            warnings.append('PDF page size: pypdf is not installed, so the page '
                            'keeps the window size')
            return
        writer = PdfWriter(clone_from=str(path))
        for page in writer.pages:
            box = page.mediabox
            k = _vectorScale(spec, float(box.width), float(box.height))
            if abs(k - 1.0) > 1e-6:
                page.scale_by(k)
        tmp = path.with_name(path.name + '.part')
        with open(tmp, 'wb') as handle:
            writer.write(handle)
        os.replace(tmp, path)


def _gl2ps(window, path: Path, fmt: str, spec, framing, scene=None) -> bool:
    """3D vector file via vtkGL2PSExporter. True when a non-empty file exists."""
    try:
        from vtkmodules.vtkIOExportGL2PS import vtkGL2PSExporter
    except ImportError:
        return False
    ex = vtkGL2PSExporter()
    ex.SetRenderWindow(window)
    prefix = str(path.with_suffix(''))
    ex.SetFilePrefix(prefix)
    {'svg': ex.SetFileFormatToSVG, 'pdf': ex.SetFileFormatToPDF,
     'eps': ex.SetFileFormatToEPS, 'ps': ex.SetFileFormatToPS}[fmt]()
    ex.CompressOff()
    ex.TextAsPathOn()
    if spec.extra.get('gl2psRaster'):
        ex.Write3DPropsAsRasterImageOn()
    produced = Path(prefix + '.' + fmt)
    try:
        if produced.exists():
            produced.unlink()
        with _contextFor(framing, window, spec), _exportScene(window, spec, scene):
            settleBeforeCapture()      # GH S11: off-thread overlays in place
            window.Render()
            ex.Write()
    except Exception as exc:
        logger.warning('vtkGL2PSExporter failed: %s', exc)
        return False
    if not produced.exists() or produced.stat().st_size <= 0:
        return False
    if produced != path:
        os.replace(produced, path)
    return True


def _writeVector(src, spec, path: Path, fmt: str, framing, result: ExportResult, imgFn,
                 scene=None):
    if _isFigure(src):
        src.savefig(str(path), format=fmt, dpi=max(1, int(spec.dpi)),
                    transparent=bool(spec.transparent))
        result.backend = 'matplotlib'
        return
    if _isWindow(src) and _gl2ps(src, path, fmt, spec, framing, scene):
        result.backend = 'gl2ps'
        try:
            _resizeVector(path, fmt, spec, result.warnings)
        except Exception as exc:                                  # noqa: BLE001
            logger.warning('vector page resize failed: %s', exc)
            result.warnings.append(f'The {fmt.upper()} page keeps the window size: {exc}')
        return
    why = ('vtkGL2PSExporter is not available in this VTK build' if not gl2psAvailable()
           else 'the 3D vector export produced no file' if _isWindow(src)
           else 'the source is already a raster image')
    result.warnings.append(f'{fmt.upper()} is a raster image inside a vector container: {why}')
    result.rasterFallback = True
    result.backend = 'raster-fallback'
    _embedAsVector(imgFn(), path, fmt, spec.dpi)


def export(spec, source, framing=None) -> ExportResult:
    """Write ``source`` according to ``spec`` (an `ExportSpec`).

    ``source``: render window, matplotlib Figure, PIL image, image path, or a
    list of those (pages when ``spec.multiPagePdf``). ``framing``: WP-34
    FramingService; ``resetForExport`` wraps 3D capture unless ``spec.asSeen``
    (default: the shared `viewport_framing.framing()`).
    Raises ValueError for unusable specs, OSError when nothing was written."""
    result = ExportResult()
    if not spec.path:
        raise ValueError('ExportSpec.path is empty')
    given = list(source if isinstance(source, (list, tuple)) else [source])
    sources = [_unwrap(s) for s in given]
    scenes = {id(_unwrap(s)): _sceneOf(s) for s in given}
    if not sources:
        raise ValueError('Nothing to export')
    fmt = (spec.fmt or 'png').lower().lstrip('.')
    fmt = {'jpeg': 'jpg', 'tif': 'tiff'}.get(fmt, fmt)
    isVector = fmt in VECTOR_FORMATS
    if not isVector and fmt not in RASTER_FORMATS:
        raise ValueError(f'Unsupported export format: {spec.fmt!r}')
    if spec.vector and not isVector:
        result.warnings.append(f'Vector output needs svg, pdf, eps or ps; {fmt.upper()} '
                               f'is raster, so a raster file was written')
    out = _suffixed(Path(spec.path), fmt)
    out.parent.mkdir(parents=True, exist_ok=True)
    written = []

    def raster(src):
        img, mag = _rasterise(src, spec, framing, result.warnings, scenes.get(id(src)))
        return processImage(img, spec, mag, result.warnings)

    if spec.multiPagePdf:
        if fmt != 'pdf':
            raise ValueError('Multi-page output is PDF only')
        if all(_isFigure(s) for s in sources):
            from matplotlib.backends.backend_pdf import PdfPages
            with atomic_path(out) as _tmp, PdfPages(_tmp) as pdf:
                for fig in sources:
                    pdf.savefig(fig, dpi=max(1, int(spec.dpi)))
            result.backend = 'matplotlib'
        else:
            pages = [raster(s).convert('RGB') for s in sources]
            with atomic_path(out) as _tmp:
                pages[0].save(_tmp, format='PDF', resolution=float(spec.dpi),
                              save_all=True, append_images=pages[1:])
            result.backend = 'raster'
        written.append(out)
    else:
        for index, src in enumerate(sources):
            target = out if len(sources) == 1 else out.with_name(
                f'{out.stem}_{index + 1}{out.suffix}')
            if isVector:
                with atomic_path(target) as _tmp:
                    _writeVector(src, spec, Path(_tmp), fmt, framing, result,
                                 lambda s=src: raster(s), scenes.get(id(src)))
            else:
                img = raster(src)
                result.backend = 'raster'
                result.warnings.extend(ip.save_raster(
                    img, target, fmt, quality=spec.jpegQuality, dpi=spec.dpi,
                    compression=_compression(spec, fmt),
                    flatten_color=spec.background or (255, 255, 255)))
            written.append(target)

    for item in written:
        if not item.exists() or item.stat().st_size <= 0:
            raise OSError(f'Could not write {item}')

    if spec.zip:
        zpath = out.with_suffix('.zip')
        with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as zf:
            for item in written:
                zf.write(item, arcname=item.name)
        for item in written:
            item.unlink()
        result.zipPath = str(zpath)
        result.paths = [str(zpath)]
    else:
        result.paths = [str(p) for p in written]

    action = (spec.afterExport or 'none').lower()
    if action not in ('none', 'open', 'folder', 'copy'):
        action = 'none'
    result.afterAction = action
    if action != 'none':
        first = Path(result.paths[0])
        result.afterTarget = str(first.parent if action == 'folder' else first)
    return result

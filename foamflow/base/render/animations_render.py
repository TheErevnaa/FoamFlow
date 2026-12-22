#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-I: the frame/encode half of the Animations page (no widgets).

* ``RecipeRecorder`` is the existing ``VideoRecorder`` with three additions an
  animation recipe needs: an exact output resolution (the window is grabbed
  magnified, then centre-cropped to the aspect and resampled), RGBA capture for
  a transparent PNG frame sequence, and WebM / AVI containers through the same
  imageio-ffmpeg writer the recorder already uses for MP4.
* ``orbitAboutZ`` / ``followBounds`` move a VTK camera for one frame.
* ``estimateMB`` and ``readRecording`` feed the page's size estimate and the
  settings shown for a video found in the case.

Moved here from ``view/results/workspace/animations_render.py`` (Wave 4 GFX,
S-MOVE; the old module re-exports it).
"""
from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Optional

from foamflow.base.render import camera_lens
from foamflow.base.render.capture_settle import settleBeforeCapture
from foamflow.base.render.exporters import (
    UnsupportedVideoFormatError, VideoRecorder, _clearBackgroundAlpha,
    videoFormatUnavailableReason, webmCodec)
logger = logging.getLogger(__name__)

# recipe format id -> (label, suffix, ffmpeg codec or None)
FORMATS = (
    ('mp4', 'MP4 (MPEG-4)', '.mp4', None),   # Q11: mpeg4 encoder (exporters.mp4Codec)
    ('webm', 'WebM', '.webm', 'libvpx-vp9'),
    ('avi', 'AVI', '.avi', 'mpeg4'),
    ('gif', 'Animated GIF', '.gif', None),
    ('png', 'PNG frame sequence', '.png', None),
)
FFMPEG_FORMATS = ('mp4', 'webm', 'avi')
CONTAINER_CODECS = {suffix: codec for _k, _l, suffix, codec in FORMATS if codec}
RESOLUTIONS = (
    ('view', 'As on screen', None),
    ('1280', '1280 × 720', (1280, 720)),
    ('1920', '1920 × 1080', (1920, 1080)),
    ('3840', '3840 × 2160 (4K)', (3840, 2160)),
)
RESOLUTION_SHORT = {'view': 'view', '1280': '720p', '1920': '1080p', '3840': '4K'}
MAX_MAGNIFICATION = 8


def suffixFor(fmt: str) -> str:
    for key, _label, suffix, _codec in FORMATS:
        if key == fmt:
            return suffix
    return '.' + fmt


def formatForSuffix(suffix: str) -> Optional[str]:
    suffix = (suffix or '').lower()
    for key, _label, sfx, _codec in FORMATS:
        if sfx == suffix:
            return key
    return None


def unavailableReason(fmt: str) -> str:
    """Empty when ``fmt`` can be written in this installation."""
    if fmt in FFMPEG_FORMATS:
        reason = videoFormatUnavailableReason('mp4')
        if reason and fmt != 'mp4':
            reason = reason.replace('MP4', dict(
                (k, l) for k, l, _s, _c in FORMATS)[fmt])
        return reason
    return ''


def resolutionSize(key: str) -> Optional[tuple[int, int]]:
    return dict((k, size) for k, _l, size in RESOLUTIONS).get(str(key))


# ---------------------------------------------------------------------- #
# recorder
# ---------------------------------------------------------------------- #
class RecipeRecorder(VideoRecorder):
    """``VideoRecorder`` plus exact resolution, transparency, WebM / AVI.

    ``size`` is the final frame size in pixels (already multiplied by the
    size multiplier) or None for "as on screen" times ``scale``."""

    def __init__(self, path, *, size=None, transparent: bool = False,
                 **settings):
        self._size = (int(size[0]), int(size[1])) if size else None
        self._transparent = bool(transparent)
        self._codec = webmCodec() if Path(path).suffix.lower() == '.webm' else CONTAINER_CODECS.get(Path(path).suffix.lower())
        super().__init__(path, **settings)

    def _selectMode(self) -> str:
        suffix = self.path.suffix.lower()
        if suffix in CONTAINER_CODECS:
            reason = unavailableReason(formatForSuffix(suffix))
            if reason:
                raise UnsupportedVideoFormatError(reason)
            self._formatId = 'mp4'           # same frame cap as MP4
            return 'ffmpeg'
        return super()._selectMode()

    def magnification(self, windowSize) -> int:
        if self._size is None:
            return self.scale
        w, h = max(1, int(windowSize[0])), max(1, int(windowSize[1]))
        from foamflow.base.render import capture_area
        part = getattr(self, '_part', None) or capture_area.shownPart((w, h), self._size[0] / self._size[1])
        if part is not None:        # only a part of the window becomes the film
            w, h = w * (part[2] - part[0]), h * (part[3] - part[1])
        need = max(self._size[0] / w, self._size[1] / h)
        return max(1, min(MAX_MAGNIFICATION, int(math.ceil(need - 1e-9))))

    def _grabFrame(self, renderWindow):
        import numpy
        from vtkmodules.util.numpy_support import vtk_to_numpy
        from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
        w2i = vtkWindowToImageFilter()
        w2i.SetInput(renderWindow)
        w2i.SetScale(self.magnification(renderWindow.GetSize()))
        restore = None
        if self._transparent:
            restore = _clearBackgroundAlpha(renderWindow)
            w2i.SetInputBufferTypeToRGBA()
        else:
            w2i.SetInputBufferTypeToRGB()
        w2i.ReadFrontBufferOff()
        try:
            settleBeforeCapture()      # GH S11: off-thread overlays in place
            renderWindow.Render()
            w2i.Update()
        finally:
            if restore is not None:
                restore()
        img = w2i.GetOutput()
        w, h, _ = img.GetDimensions()
        arr = vtk_to_numpy(img.GetPointData().GetScalars())
        frame = self._shown(numpy.flipud(arr.reshape(h, w, -1)), renderWindow,
                            self._size[0] / self._size[1] if self._size else None)
        if self._size is not None and (frame.shape[1], frame.shape[0]) != self._size:
            from PIL import Image
            from foamflow.base.render import image_post as ip
            picture = Image.fromarray(numpy.ascontiguousarray(frame))
            picture = ip.crop_aspect(picture, self._size[0] / self._size[1])
            picture = ip.resize_to(picture, *self._size)
            frame = numpy.asarray(picture)
        return frame

    def addFrame(self, renderWindow) -> bool:
        if (self._mode == 'ffmpeg' and self._writer is None and self._codec
                and not (self.maxFrames and self.frameCount >= self.maxFrames)):
            import imageio
            kwargs = {'fps': self.fps, 'codec': self._codec, 'macro_block_size': 1,
                      'quality': max(1, min(10, round(self.quality / 10)))}
            if self.bitrate:
                kwargs['bitrate'] = f'{self.bitrate}k'
            self._writer = imageio.get_writer(str(self._videoTarget()), **kwargs)   # T3-16: staged
        return super().addFrame(renderWindow)


class NullRecorder:
    """Preview: renders every frame in the viewport and keeps nothing."""

    def __init__(self, *_a, **_k):
        self.frameCount = 0

    def addFrame(self, renderWindow) -> bool:
        if renderWindow is not None:
            renderWindow.Render()
        self.frameCount += 1
        return True

    def finish(self):
        return None

    def abort(self) -> None:
        return None


# ---------------------------------------------------------------------- #
# camera moves (one frame each)
# ---------------------------------------------------------------------- #
def cameraState(camera) -> tuple:
    return (tuple(camera_lens.userPosition(camera)), tuple(camera.GetFocalPoint()),
            tuple(camera.GetViewUp()))


def applyCameraState(camera, state) -> None:
    position, focal, up = state; camera_lens.releaseWideLens(camera)
    camera.SetPosition(*position)
    camera.SetFocalPoint(*focal)
    camera.SetViewUp(*up)


def _rotateZ(vector, angle):
    c, s = math.cos(angle), math.sin(angle)
    x, y, z = vector
    return (x * c - y * s, x * s + y * c, z)


def orbitAboutZ(camera, start, degrees: float) -> None:
    """Place the camera ``degrees`` about the Z axis through the focal point,
    measured from the ``start`` state (so frames never accumulate error)."""
    position, focal, up = start
    angle = math.radians(degrees)
    offset = tuple(p - f for p, f in zip(position, focal))
    rotated = _rotateZ(offset, angle)
    camera.SetFocalPoint(*focal)
    camera.SetPosition(*(f + r for f, r in zip(focal, rotated)))
    camera.SetViewUp(*_rotateZ(up, angle))


def followBounds(camera, bounds) -> bool:
    """Translate the camera so the focal point sits at the centre of
    ``bounds`` (xmin, xmax, ymin, ymax, zmin, zmax); False when empty."""
    if not bounds or bounds[0] > bounds[1]:
        return False
    centre = ((bounds[0] + bounds[1]) / 2, (bounds[2] + bounds[3]) / 2,
              (bounds[4] + bounds[5]) / 2)
    focal = camera.GetFocalPoint()
    delta = tuple(c - f for c, f in zip(centre, focal))
    camera.SetFocalPoint(*centre)
    camera.SetPosition(*(p + d for p, d in zip(camera.GetPosition(), delta)))
    return True


# ---------------------------------------------------------------------- #
# estimate / recordings
# ---------------------------------------------------------------------- #
def estimateMB(frames: int, fmt: str, quality: int, bitrateKbit: int,
               fps: float, megapixels: float) -> float:
    """Approximate file size (the mockup's aMB): per-frame cost by format,
    or exactly bitrate x length when a bitrate is set."""
    frames = max(0, int(frames))
    if fmt in FFMPEG_FORMATS and bitrateKbit:
        return max(0.1, bitrateKbit * frames / max(1.0, fps) / 8000.0)
    if fmt == 'gif':
        perFrame = 0.35
    elif fmt == 'png':
        perFrame = 1.4
    else:
        perFrame = 0.012 * (max(1, int(quality)) / 40.0)
    return max(0.1, frames * max(0.01, megapixels) * perFrame)


def readRecording(path) -> dict:
    """Settings of a finished video, read from the file (what can be read)."""
    path = Path(path)
    info = {'fmt': 'png' if path.is_dir() else formatForSuffix(path.suffix),
            'fps': None, 'frames': None, 'size': None}
    try:
        if info['fmt'] == 'gif':
            from PIL import Image
            with Image.open(path) as image:
                info['size'] = image.size
                info['frames'] = int(getattr(image, 'n_frames', 1))
                duration = image.info.get('duration') or 0
                if duration:
                    info['fps'] = round(1000.0 / duration, 2)
        elif info['fmt'] in FFMPEG_FORMATS and not unavailableReason('mp4'):
            import imageio
            reader = imageio.get_reader(str(path))
            try:
                meta = reader.get_meta_data()
            finally:
                reader.close()
            info['fps'] = meta.get('fps')
            info['size'] = tuple(meta.get('size') or ()) or None
            if meta.get('fps') and meta.get('duration'):
                info['frames'] = int(round(meta['fps'] * meta['duration']))
    except Exception:
        logger.debug('animations: could not read %s', path, exc_info=True)
    return info


def nearestResolution(size) -> str:
    if not size:
        return 'view'
    for key, _label, target in RESOLUTIONS:
        if target and tuple(size) == target:
            return key
    return 'view'

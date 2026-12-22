# -*- coding: utf-8 -*-
"""Exporters: screenshot, video, CSV/VTP writers. No Qt imports."""
from __future__ import annotations

import csv
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

from vtkmodules.vtkCommonDataModel import vtkPolyData
from vtkmodules.vtkIOImage import vtkJPEGWriter, vtkPNGWriter, vtkTIFFWriter
from vtkmodules.vtkIOXML import vtkXMLPolyDataWriter
from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
from foamflow.base.render import quality as quality_rules
from foamflow.base.render.capture_settle import settleBeforeCapture

from foamflow.services.results import capability_inventory as inventory

logger = logging.getLogger(__name__)


class UnsupportedVideoFormatError(ValueError):
    """The chosen video format cannot be written in this installation."""


def mp4Available() -> bool:
    """MP4 needs imageio + imageio-ffmpeg (GFX-E-16)."""
    try:
        import imageio  # noqa: F401
        import imageio_ffmpeg  # noqa: F401
    except ImportError:
        return False
    return True


def videoFormatUnavailableReason(formatId: str) -> str:
    """Empty when ``formatId`` can be written here, else a user-facing reason."""
    if formatId == 'mp4' and not mp4Available():
        return ('MP4 export needs the imageio-ffmpeg package, which is not '
                'installed. Choose GIF or PNG Sequence, or install '
                'imageio-ffmpeg.')
    return ''


# ====================================================================== #
# Output location (save media into the project folder by default)
# ====================================================================== #
def defaultMediaDir(caseRoot) -> Optional[Path]:
    """`<caseRoot>/results/media`, created on demand. None if no case is open."""
    if caseRoot is None:
        return None
    path = Path(caseRoot) / 'results' / 'media'
    path.mkdir(parents=True, exist_ok=True)
    return path


def suggestedFileName(prefix: str, ext: str) -> str:
    """Timestamped, ASCII-safe default name, e.g. ``view_20260622_181530.png``."""
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'{prefix}_{stamp}.{ext.lstrip(".")}'


# ====================================================================== #
# Screenshot (A-7)
# ====================================================================== #
def saveScreenshot(renderWindow, path: Path, magnification: int = 1,
                   transparentBackground: bool = False, quality: int = 95,
                   samples: int = 0, dpi: int = 0, whole: bool = False) -> Path:
    """``whole``: the picture is of the whole window, not of the part between the panels (RG-164)."""
    path = Path(path)
    spec = inventory.imageFormatForSuffix(path.suffix)
    if spec is None:
        raise ValueError(f'Unsupported image format: {path.suffix or "(none)"}')
    isJpeg = spec.id == 'jpeg'
    isTiff = spec.id == 'tiff'

    oldSamples = None
    if samples and hasattr(renderWindow, 'GetMultiSamples') and not quality_rules.keepsOwnSamples(renderWindow):
        try:
            oldSamples = renderWindow.GetMultiSamples()
            renderWindow.SetMultiSamples(max(0, int(samples)))
        except Exception:
            oldSamples = None

    # JPEG has no alpha channel, so never request RGBA for it.
    transparent = bool(transparentBackground) and not isJpeg
    restoreBackground = _clearBackgroundAlpha(renderWindow) if transparent else (lambda: None)

    w2i = vtkWindowToImageFilter()
    w2i.SetInput(renderWindow)
    w2i.SetScale(max(1, int(magnification)))
    if transparent:
        w2i.SetInputBufferTypeToRGBA()
    else:
        w2i.SetInputBufferTypeToRGB()
    w2i.ReadFrontBufferOff()
    try:
        settleBeforeCapture()          # GH S11: off-thread overlays in place
        renderWindow.Render()
        w2i.Update()
        image = w2i.GetOutput()
        if not whole:
            from foamflow.base.render.capture_area import cutImage
            image = cutImage(image, renderWindow.GetSize())

        started = time.time()
        if dpi and int(dpi) > 0:
            # W4-GFX-D13: no VTK image writer stores a resolution (VTK 9.5 has
            # no SetDPI), so the dialog's "DPI metadata" was dropped silently.
            # The same pixels are written by PIL, which stores it.
            failed = not _writeWithDpi(image, path, spec.id, quality, int(dpi))
        else:
            if isJpeg:
                writer = vtkJPEGWriter()
                writer.SetQuality(max(1, min(100, int(quality))))
            elif isTiff:
                writer = vtkTIFFWriter()
            else:
                writer = vtkPNGWriter()
            writer.SetFileName(str(path))
            writer.SetInputData(image)
            # GFX-E-23: VTK writers log an unwritable path and return normally.
            writer.Write()
            failed = bool(writer.GetErrorCode())
        try:
            failed = failed or path.stat().st_size <= 0 or (
                path.stat().st_mtime < started - 2.0)
        except OSError:
            failed = True
        if failed:
            raise OSError(f'Could not write screenshot to {path}')
    finally:
        restoreBackground()
        if oldSamples is not None:
            try:
                renderWindow.SetMultiSamples(oldSamples)
            except Exception:
                pass
    logger.info('Screenshot saved: %s', path)
    return path


def _writeWithDpi(image, path: Path, formatId: str, quality: int, dpi: int) -> bool:
    """Write a vtkImageData capture (origin bottom-left) with PIL and a
    ``dpi`` x ``dpi`` resolution; False when the file could not be written."""
    import numpy as np
    from PIL import Image
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from foamflow.base.render.image_post import save_raster
    w, h, _ = image.GetDimensions()
    scalars = image.GetPointData().GetScalars()
    channels = scalars.GetNumberOfComponents()
    pixels = np.flipud(vtk_to_numpy(scalars).reshape(h, w, channels)).astype(np.uint8)
    picture = Image.fromarray(np.ascontiguousarray(pixels), 'RGBA' if channels == 4 else 'RGB')
    try:
        save_raster(picture, path, formatId, quality=quality, dpi=dpi)
    except (OSError, ValueError):
        return False
    return True


def _clearBackgroundAlpha(renderWindow):
    """Make every renderer's background read back with alpha 0; returns the undo.

    A gradient or textured background is drawn as opaque geometry, so with the
    default themed gradient an RGBA capture came back alpha 255 everywhere.
    """
    saved = []
    try:
        oldPlanes = renderWindow.GetAlphaBitPlanes()
        renderWindow.SetAlphaBitPlanes(1)
    except Exception:
        oldPlanes = None
    renderers = renderWindow.GetRenderers()
    renderers.InitTraversal()
    renderer = renderers.GetNextItem()
    while renderer is not None:
        saved.append((renderer, renderer.GetGradientBackground(),
                      renderer.GetTexturedBackground(), renderer.GetBackgroundAlpha()))
        renderer.GradientBackgroundOff()
        renderer.TexturedBackgroundOff()
        renderer.SetBackgroundAlpha(0.0)
        renderer = renderers.GetNextItem()

    def restore():
        for renderer, gradient, textured, alpha in saved:
            renderer.SetGradientBackground(gradient)
            renderer.SetTexturedBackground(textured)
            renderer.SetBackgroundAlpha(alpha)
        if oldPlanes is not None:
            try:
                renderWindow.SetAlphaBitPlanes(oldPlanes)
            except Exception:
                logger.debug('restore: ignored', exc_info=True)
    return restore


# ====================================================================== #
# Video (A-6) — ffmpeg via imageio-ffmpeg when available, GIF fallback
# ====================================================================== #
def evenFrame(frame):
    """``frame`` (h, w, c) with even width and height (SCN-18).

    H.264 / VP9 / MPEG-4 in yuv420p need even sizes.  imageio-ffmpeg would
    otherwise RESIZE every frame up to a multiple of 16 (1920x1080 ->
    1920x1088); an odd edge is padded with one replicated pixel instead.
    """
    import numpy
    h, w = frame.shape[:2]
    if h % 2 == 0 and w % 2 == 0:
        return frame
    return numpy.pad(frame, ((0, h % 2), (0, w % 2), (0, 0)), mode='edge')


class VideoRecorder:
    """Frame-by-frame recorder. Usage:
        rec = VideoRecorder(path, fps=15)
        for each frame: rec.addFrame(renderWindow)
        rec.finish()
    Chooses MP4 (imageio-ffmpeg) or animated GIF (Pillow) by extension
    and availability.
    """

    def __init__(self, path: Path, fps: float = 15.0, scale: int = 1,
                 quality: int = 85, bitrate: int = 0, loop: bool = True,
                 offscreen: bool = False, maxFrames: int = 0):
        self.path = Path(path)
        self.fps = max(1.0, float(fps))
        self.scale = max(1, int(scale))  # frame size multiplier (resolution)
        self.quality = max(1, min(100, int(quality)))
        self.bitrate = max(0, int(bitrate))
        self.loop = bool(loop)
        self.offscreen = bool(offscreen)
        self.frameIndex = 0
        self._framePaths = []      # disk-backed GIF staging; never retain RGB frames
        self._sequenceFrames = []  # PNG-sequence frames THIS recorder staged (abort removes them)
        self._tempDir = None       # T3-16: frames / the video are staged here, swapped in on finish
        self._stagedVideo = None
        self._sequenceDir = None
        self._ownsSequenceDir = False   # GFX-FU-024: only remove what we made
        self._writer = None
        self.truncated = False
        self.frameSize = None          # (w, h) actually written (SCN-18)
        self._formatId = None
        self._mode = self._selectMode()
        spec = inventory.MEDIA_FORMATS.get(self._formatId)
        cap = spec.maxFrames if spec is not None else 0
        # bounded buffering: a recorder never holds more than maxFrames
        self.maxFrames = max(0, int(maxFrames)) or cap
        self.frameCount = 0

    def _selectMode(self) -> str:
        # GFX-E-10/E-16: the inventory decides; an unsupported choice is
        # refused here instead of being silently written as another format.
        spec = inventory.videoFormatForSuffix(self.path.suffix)
        if spec is None:
            raise UnsupportedVideoFormatError(
                f'Unsupported video format: {self.path.suffix or "(none)"}')
        reason = videoFormatUnavailableReason(spec.id)
        if reason:
            raise UnsupportedVideoFormatError(reason)
        self._formatId = spec.id
        if spec.id == 'png-sequence':
            self._sequenceDir = self.path.with_suffix('')
            self._ownsSequenceDir = _makeDir(self._sequenceDir)
            return 'png-sequence'
        if spec.id == 'mp4':
            return 'ffmpeg'
        return 'gif'

    def _grabFrame(self, renderWindow):
        import numpy
        from vtkmodules.util.numpy_support import vtk_to_numpy
        w2i = vtkWindowToImageFilter()
        w2i.SetInput(renderWindow)
        w2i.SetScale(self.scale)
        w2i.SetInputBufferTypeToRGB()
        w2i.ReadFrontBufferOff()
        settleBeforeCapture()          # GH S11: off-thread overlays in place
        renderWindow.Render()
        w2i.Update()
        img = w2i.GetOutput()
        w, h, _ = img.GetDimensions()
        arr = vtk_to_numpy(img.GetPointData().GetScalars())
        return self._shown(numpy.flipud(arr.reshape(h, w, -1)), renderWindow)

    def _shown(self, frame, renderWindow, aspect=None):
        """RG-164: the part between the panels, the same for the whole film (a panel may open meanwhile)."""
        from foamflow.base.render import capture_area
        if not hasattr(self, '_part'):
            self._part = capture_area.shownPart(renderWindow.GetSize(), aspect)
        return capture_area.cut(frame, self._part)

    def addFrame(self, renderWindow) -> bool:
        """Append one frame. False (and ``truncated``) once maxFrames is hit."""
        if self.maxFrames and self.frameCount >= self.maxFrames:
            if not self.truncated:
                logger.warning('Recording reached %d frames; later frames '
                               'are dropped', self.maxFrames)
            self.truncated = True
            return False
        oldOffscreen = None
        if self.offscreen and hasattr(renderWindow, 'GetOffScreenRendering'):
            try:
                oldOffscreen = renderWindow.GetOffScreenRendering()
                renderWindow.SetOffScreenRendering(1)
            except Exception:
                oldOffscreen = None
        try:
            frame = self._grabFrame(renderWindow)     # T3-20: inside the try, so the state is restored
            if self._mode == 'ffmpeg':
                frame = evenFrame(frame)
                if self._writer is None:
                    _useShippedFfmpeg()   # FF-H1434: the environment's LGPL ffmpeg
                    import imageio
                    kwargs = {
                        'fps': self.fps,
                        'quality': max(1, min(10, round(self.quality / 10))),
                        'macro_block_size': 1,   # SCN-18: no resize to 16
                        'codec': mp4Codec(),     # FF-H1434: an encoder the ffmpeg in use has
                    }
                    if self.bitrate:
                        kwargs['bitrate'] = f'{self.bitrate}k'
                    self._writer = imageio.get_writer(str(self._videoTarget()), **kwargs)
                self._writer.append_data(frame)
            elif self._mode == 'png-sequence':
                from PIL import Image
                self.frameIndex += 1
                stem = self.path.stem
                out = self._stageDir() / f'{stem}_{self.frameIndex:06d}.png'
                Image.fromarray(frame).save(str(out))
                self._sequenceFrames.append(out)
            else:
                from PIL import Image
                out = self._stageDir() / f'frame_{len(self._framePaths):06d}.png'
                Image.fromarray(frame).save(str(out))
                self._framePaths.append(out)
            self.frameCount += 1
            if self.frameSize is None:
                self.frameSize = (int(frame.shape[1]), int(frame.shape[0]))
        finally:
            if oldOffscreen is not None:
                try:
                    renderWindow.SetOffScreenRendering(oldOffscreen)
                except Exception:
                    logger.debug('Could not restore VTK off-screen state',
                                 exc_info=True)
        return True

    def _stageDir(self) -> Path:
        """The private folder this recording is written into (T3-16): a hidden
        folder next to the output, so the swap on finish is a rename on one
        disk.  Nothing at the output path is touched before finish."""
        import tempfile
        if self._tempDir is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            prefix = {'png-sequence': '.foamflow-seq-', 'ffmpeg': '.foamflow-video-'}.get(
                self._mode, '.foamflow-gif-')
            self._tempDir = Path(tempfile.mkdtemp(prefix=prefix, dir=self.path.parent))
        return self._tempDir

    def _videoTarget(self) -> Path:
        """Where the video writer writes: a staged file, moved onto
        ``path`` by finish (T3-16).  A subclass opening its own writer
        should write here too."""
        if self._stagedVideo is None:
            self._stagedVideo = self._stageDir() / self.path.name
        return self._stagedVideo

    def _swapSequenceIn(self) -> None:
        """Move the staged frames into the sequence folder.  A frame of an
        earlier recording with the same name is set aside first and put back
        if any move fails, so the folder holds either the old frames or the
        complete new recording (T3-16)."""
        import os
        import tempfile
        self._ownsSequenceDir = _makeDir(self._sequenceDir) or self._ownsSequenceDir
        backup = Path(tempfile.mkdtemp(prefix='.foamflow-seq-old-', dir=self._sequenceDir.parent))
        setAside, movedIn = [], []
        try:
            for staged in self._sequenceFrames:
                target = self._sequenceDir / staged.name
                if target.exists():
                    os.replace(target, backup / staged.name)
                    setAside.append(staged.name)
            for staged in self._sequenceFrames:
                target = self._sequenceDir / staged.name
                os.replace(staged, target)
                movedIn.append(target)
        except OSError:
            logger.error('Could not move the new frames into %s; the previous frames are kept',
                         self._sequenceDir, exc_info=True)
            for target in movedIn:
                try:
                    os.replace(target, self._tempDir / target.name)
                except OSError:
                    logger.warning('Could not take back the new frame %s', target, exc_info=True)
            for name in setAside:
                try:
                    os.replace(backup / name, self._sequenceDir / name)
                except OSError:
                    logger.error('Could not restore the previous frame %s (it is in %s)',
                                 name, backup, exc_info=True)
                    raise
            backup.rmdir()
            raise
        for name in setAside:
            (backup / name).unlink()
        backup.rmdir()
        self._sequenceFrames = []      # finished: a later abort must not remove the result

    def abort(self) -> None:
        """Discard the recording: close the writer and drop everything this
        recorder staged -- the partial video, the GIF frames and the
        PNG-sequence frames (Wave 4 GFX: a cancelled recording leaves no
        partial file).  The output path itself is never written before
        finish, so an earlier recording there is left as it was (T3-16)."""
        import shutil
        writer, self._writer = self._writer, None
        if writer is not None:
            try:
                writer.close()
            except Exception:
                logger.debug('Could not close video writer', exc_info=True)
            if self._stagedVideo is None:
                # a writer opened on the output path itself (not staged): drop the partial file
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    logger.warning('Could not remove the partial video %s', self.path, exc_info=True)
        self._stagedVideo = None
        for frame in self._sequenceFrames:
            try:
                frame.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning('Could not remove the partial frame %s', frame, exc_info=True)
        self._sequenceFrames.clear()
        if self._tempDir is not None:
            shutil.rmtree(self._tempDir, ignore_errors=True)
        self._tempDir = None
        self._framePaths.clear()
        self._dropEmptySequenceDir()

    def _dropEmptySequenceDir(self) -> None:
        """GFX-FU-024: a PNG sequence that captured nothing leaves no empty
        folder -- but only a folder this recorder created, and only if it is
        still empty."""
        if self._sequenceDir is None or not self._ownsSequenceDir:
            return
        try:
            if self._sequenceDir.is_dir() and not any(self._sequenceDir.iterdir()):
                self._sequenceDir.rmdir()
        except OSError:
            logger.debug('Could not remove empty sequence folder %s',
                         self._sequenceDir, exc_info=True)

    def finish(self) -> Path:
        import os
        import shutil
        if self._mode == 'ffmpeg':
            writer, self._writer = self._writer, None
            if writer is not None:
                writer.close()
                if self._stagedVideo is not None:
                    os.replace(self._stagedVideo, self.path)     # T3-16: swap in only when complete
                    self._stagedVideo = None
            if self._tempDir is not None:
                shutil.rmtree(self._tempDir, ignore_errors=True)
                self._tempDir = None
        elif self._mode == 'png-sequence':
            if self._sequenceFrames:
                self._swapSequenceIn()
            if self._tempDir is not None:
                shutil.rmtree(self._tempDir, ignore_errors=True)
                self._tempDir = None
        elif self._mode == 'gif':
            from PIL import Image
            images = []
            try:
                images = [Image.open(frame) for frame in self._framePaths]
                if images:
                    staged = self._tempDir / self.path.name
                    images[0].save(
                        str(staged), save_all=True,
                        append_images=images[1:],
                        duration=int(1000 / self.fps),
                        **({'loop': 0} if self.loop else {}))  # no key = play once
                    for image in images:
                        image.close()
                    images = []
                    os.replace(staged, self.path)
            finally:
                for image in images:
                    image.close()
                if self._tempDir is not None:
                    shutil.rmtree(self._tempDir, ignore_errors=True)
                self._tempDir = None
                self._framePaths.clear()
        result = self._sequenceDir if self._mode == 'png-sequence' else self.path
        if not self.frameCount or (self._mode != 'png-sequence'
                                   and not Path(result).is_file()):
            self._dropEmptySequenceDir()
            raise OSError(f'No video frames were written to {result}')
        logger.info('Video saved: %s', result)
        return result


# ====================================================================== #
# Data exports (G-P10, P-1 CSV)
# ====================================================================== #
def savePolyDataVtp(polyData: vtkPolyData, path: Path) -> Path:
    path = Path(path)
    writer = vtkXMLPolyDataWriter()
    writer.SetFileName(str(path))
    writer.SetInputData(polyData)
    writer.Write()
    return path


def savePolyDataCsv(polyData: vtkPolyData, path: Path,
                    arrays: Optional[Sequence[str]] = None) -> Path:
    """Write points + selected point-data arrays to CSV."""
    path = Path(path)
    pd = polyData.GetPointData()
    if arrays is None:
        arrays = [pd.GetArrayName(i) for i in range(pd.GetNumberOfArrays())]
    cols = []
    for name in arrays:
        arr = pd.GetArray(name)
        if arr is None:
            continue
        comps = arr.GetNumberOfComponents()
        cols.append((name, arr, comps))

    with open(path, 'w', newline='') as f:
        writer = csv.writer(f)
        header = ['x', 'y', 'z']
        for name, _, comps in cols:
            if comps == 1:
                header.append(name)
            else:
                header.extend(f'{name}_{c}' for c in range(comps))
        writer.writerow(header)

        for i in range(polyData.GetNumberOfPoints()):
            row = list(polyData.GetPoint(i))
            for _, arr, comps in cols:
                t = arr.GetTuple(i)
                row.extend(t[:comps])
            writer.writerow(row)
    return path


def saveSeriesCsv(path: Path, columns: dict) -> Path:
    """Write {'name': [values...]} columns to CSV (plots export)."""
    path = Path(path)
    names = list(columns.keys())
    length = max((len(v) for v in columns.values()), default=0)
    with open(path, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(names)
        for i in range(length):
            writer.writerow([columns[n][i] if i < len(columns[n]) else '' for n in names])
    return path


def _makeDir(path: Path) -> bool:
    """Create ``path`` (and its parents); True only if THIS call created the
    leaf folder.  An existing folder is reused and reported as not ours
    (GFX-FU-024)."""
    path = Path(path)
    try:
        path.mkdir(parents=True)
    except FileExistsError:
        if not path.is_dir():
            raise
        return False
    return True


# WP-27b: image export backend lives in image_export.py (imports saveScreenshot from here);
# these lazy wrappers keep the card's `exporters.exportImage` entry point.
def exportImage(renderWindow, path, spec, framing=None):
    from foamflow.base.render import image_export
    return image_export.exportImage(renderWindow, path, spec, framing)


def export(spec, source, framing=None):
    from foamflow.base.render import image_export
    return image_export.export(spec, source, framing)


# ==== step 4 S5 tail block (FF-0395) ======================================================================
# Appended so no register-cited line above moves. The writer makes the file before the capture is
# known to work; a failed capture (a hidden window reads back nothing) left an empty or broken file.
# A failure now takes away what this save wrote: a file that was not there before, or one it emptied
# or rewrote. A file the writer did not touch (an older picture under the same name) stays.
def _fileStamp(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def _saveScreenshotLeavingNothing(renderWindow, path: Path, *args, **kwargs) -> Path:
    path = Path(path)
    before = _fileStamp(path)
    try:
        return _saveScreenshotKeepingFile(renderWindow, path, *args, **kwargs)
    except Exception:
        after = _fileStamp(path)
        if after is not None and (before is None or after[0] <= 0 or after != before):
            try:
                path.unlink()
            except OSError:
                logger.debug('saveScreenshot: could not remove %s after a failed capture', path,
                             exc_info=True)
        raise


_saveScreenshotKeepingFile = saveScreenshot
_saveScreenshotLeavingNothing.__name__ = 'saveScreenshot'
_saveScreenshotLeavingNothing.__qualname__ = 'saveScreenshot'
_saveScreenshotLeavingNothing.__wrapped__ = _saveScreenshotKeepingFile
saveScreenshot = _saveScreenshotLeavingNothing
# ==== end of the step 4 S5 tail block ====================================================================


# ==== FF-H1434 (tail): the shipped ffmpeg and an encoder it has ============================
# Owner decision 2026-11-30: mp4 is written by the LGPL conda-forge ffmpeg pinned in pixi.toml
# (build "lgpl_*"). That build has no libx264 (GPL); imageio-ffmpeg asks for libx264 by default,
# so the codec is chosen from the encoders of the ffmpeg in use.
# Owner decision 2026-12-02 (Q11): mp4 is written with the native mpeg4 encoder by default, in
# every ffmpeg build (licence-quiet, honours quality and bitrate). libx264 is not chosen even where a
# user-supplied ffmpeg has it; libopenh264 waits for a patent and licence check.
_MP4_CODECS = ('mpeg4',)
_encoderCache: dict = {}


def shippedFfmpegExe() -> Optional[str]:
    """The ffmpeg of this environment (conda-forge layout), or None when it is not there."""
    import os
    import sys
    exe = Path(sys.prefix) / ('Library/bin/ffmpeg.exe' if os.name == 'nt' else 'bin/ffmpeg')
    return str(exe) if exe.is_file() else None


def _useShippedFfmpeg() -> None:
    """imageio-ffmpeg uses the environment's ffmpeg unless IMAGEIO_FFMPEG_EXE names another."""
    import os
    exe = shippedFfmpegExe()
    if exe and not os.environ.get('IMAGEIO_FFMPEG_EXE'):
        os.environ['IMAGEIO_FFMPEG_EXE'] = exe


def _ffmpegExe() -> Optional[str]:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:          # not installed, or no binary found: imageio reports it on write
        return None


def ffmpegEncoders(exe: Optional[str]) -> frozenset:
    """Video encoder names of ``exe`` (``ffmpeg -encoders``); empty when it cannot be asked."""
    if not exe:
        return frozenset()
    if exe not in _encoderCache:
        import subprocess
        names = set()
        try:
            out = subprocess.run([exe, '-hide_banner', '-encoders'], capture_output=True,
                                 text=True, timeout=20, **no_window_kwargs()).stdout
        except (OSError, subprocess.SubprocessError):
            out = ''
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].startswith('V') and len(parts[0]) == 6 and parts[1] != '=':   # not the legend line
                names.add(parts[1])
        _encoderCache[exe] = frozenset(names)
    return _encoderCache[exe]


def mp4Codec(exe: Optional[str] = None) -> str:
    """The native mpeg4 encoder (Q11, owner 2026-12-02): in every ffmpeg build, LGPL included;
    it honours both the quality and the bitrate setting. ``exe`` is kept for callers."""
    encoders = ffmpegEncoders(exe if exe is not None else _ffmpegExe())
    for codec in _MP4_CODECS:
        if codec in encoders:
            return codec
    return 'mpeg4'
# ==== end of the FF-H1434 tail block ======================================================

# WebM: VP9 when the build has libvpx, else AV1 (also a WebM codec). The LGPL conda-forge ffmpeg pinned in
# 69937f84 (owner order 2026-12-03) has no libvpx, only libsvtav1/libaom-av1 (AB1.U4, 2026-12-06).
_WEBM_CODECS = ('libvpx-vp9', 'libsvtav1', 'libaom-av1')


def webmCodec(exe: Optional[str] = None) -> str:
    """The first WebM encoder this ffmpeg has (``_WEBM_CODECS`` order); libvpx-vp9 when it cannot be asked."""
    encoders = ffmpegEncoders(exe if exe is not None else _ffmpegExe())
    for codec in _WEBM_CODECS:
        if codec in encoders:
            return codec
    return 'libvpx-vp9'

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402

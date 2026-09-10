# -*- coding: utf-8 -*-
"""Exporters: screenshot, video, CSV/VTP writers. No Qt imports."""
from __future__ import annotations

import csv
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

from vtkmodules.vtkCommonDataModel import vtkPolyData
from vtkmodules.vtkIOImage import vtkJPEGWriter, vtkPNGWriter, vtkTIFFWriter
from vtkmodules.vtkIOXML import vtkXMLPolyDataWriter
from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter

logger = logging.getLogger(__name__)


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
                   samples: int = 0, dpi: int = 0) -> Path:
    path = Path(path)
    isJpeg = path.suffix.lower() in ('.jpg', '.jpeg')
    isTiff = path.suffix.lower() in ('.tif', '.tiff')

    oldSamples = None
    if samples and hasattr(renderWindow, 'GetMultiSamples'):
        try:
            oldSamples = renderWindow.GetMultiSamples()
            renderWindow.SetMultiSamples(max(0, int(samples)))
        except Exception:
            oldSamples = None

    w2i = vtkWindowToImageFilter()
    w2i.SetInput(renderWindow)
    w2i.SetScale(max(1, int(magnification)))
    # JPEG has no alpha channel, so never request RGBA for it.
    if transparentBackground and not isJpeg:
        w2i.SetInputBufferTypeToRGBA()
    else:
        w2i.SetInputBufferTypeToRGB()
    w2i.ReadFrontBufferOff()
    try:
        renderWindow.Render()
        w2i.Update()

        if isJpeg:
            writer = vtkJPEGWriter()
            writer.SetQuality(max(1, min(100, int(quality))))
        elif isTiff:
            writer = vtkTIFFWriter()
        else:
            writer = vtkPNGWriter()
        if dpi and hasattr(writer, 'SetDPI'):
            try:
                writer.SetDPI(int(dpi), int(dpi))
            except Exception:
                pass
        writer.SetFileName(str(path))
        writer.SetInputConnection(w2i.GetOutputPort())
        writer.Write()
    finally:
        if oldSamples is not None:
            try:
                renderWindow.SetMultiSamples(oldSamples)
            except Exception:
                pass
    logger.info('Screenshot saved: %s', path)
    return path


# ====================================================================== #
# Video (A-6) — ffmpeg via imageio-ffmpeg when available, GIF fallback
# ====================================================================== #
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
                 offscreen: bool = False):
        self.path = Path(path)
        self.fps = max(1.0, float(fps))
        self.scale = max(1, int(scale))  # frame size multiplier (resolution)
        self.quality = max(1, min(100, int(quality)))
        self.bitrate = max(0, int(bitrate))
        self.loop = bool(loop)
        self.offscreen = bool(offscreen)
        self.frameIndex = 0
        self._framePaths = []      # disk-backed GIF staging; never retain RGB frames
        self._tempDir = None
        self._sequenceDir = None
        self._writer = None
        self._mode = self._selectMode()

    def _selectMode(self) -> str:
        suffix = self.path.suffix.lower()
        if suffix == '.png':
            self._sequenceDir = self.path.with_suffix('')
            self._sequenceDir.mkdir(parents=True, exist_ok=True)
            return 'png-sequence'
        if suffix in ('.mp4', '.avi', '.mkv'):
            try:
                import imageio  # noqa: F401
                import imageio_ffmpeg  # noqa: F401
                return 'ffmpeg'
            except ImportError:
                logger.warning('imageio-ffmpeg not available; falling back to GIF')
                self.path = self.path.with_suffix('.gif')
                return 'gif'
        return 'gif'

    def _grabFrame(self, renderWindow):
        import numpy
        from vtkmodules.util.numpy_support import vtk_to_numpy
        w2i = vtkWindowToImageFilter()
        w2i.SetInput(renderWindow)
        w2i.SetScale(self.scale)
        w2i.SetInputBufferTypeToRGB()
        w2i.ReadFrontBufferOff()
        renderWindow.Render()
        w2i.Update()
        img = w2i.GetOutput()
        w, h, _ = img.GetDimensions()
        arr = vtk_to_numpy(img.GetPointData().GetScalars())
        return numpy.flipud(arr.reshape(h, w, -1))

    def addFrame(self, renderWindow):
        oldOffscreen = None
        if self.offscreen and hasattr(renderWindow, 'GetOffScreenRendering'):
            try:
                oldOffscreen = renderWindow.GetOffScreenRendering()
                renderWindow.SetOffScreenRendering(1)
            except Exception:
                oldOffscreen = None
        frame = self._grabFrame(renderWindow)
        try:
            if self._mode == 'ffmpeg':
                if self._writer is None:
                    import imageio
                    kwargs = {
                        'fps': self.fps,
                        'quality': max(1, min(10, round(self.quality / 10))),
                    }
                    if self.bitrate:
                        kwargs['bitrate'] = f'{self.bitrate}k'
                    self._writer = imageio.get_writer(str(self.path), **kwargs)
                self._writer.append_data(frame)
            elif self._mode == 'png-sequence':
                from PIL import Image
                self.frameIndex += 1
                stem = self.path.stem
                out = self._sequenceDir / f'{stem}_{self.frameIndex:06d}.png'
                Image.fromarray(frame).save(str(out))
            else:
                from PIL import Image
                import tempfile
                if self._tempDir is None:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self._tempDir = Path(tempfile.mkdtemp(
                        prefix='.foamflow-gif-', dir=self.path.parent))
                out = self._tempDir / f'frame_{len(self._framePaths):06d}.png'
                Image.fromarray(frame).save(str(out))
                self._framePaths.append(out)
        finally:
            if oldOffscreen is not None:
                try:
                    renderWindow.SetOffScreenRendering(oldOffscreen)
                except Exception:
                    logger.debug('Could not restore VTK off-screen state',
                                 exc_info=True)

    def finish(self) -> Path:
        if self._mode == 'ffmpeg':
            if self._writer is not None:
                self._writer.close()
        elif self._mode == 'gif':
            from PIL import Image
            import shutil
            images = []
            try:
                images = [Image.open(frame) for frame in self._framePaths]
                if images:
                    images[0].save(
                        str(self.path), save_all=True,
                        append_images=images[1:],
                        duration=int(1000 / self.fps),
                        loop=0 if self.loop else 1)
            finally:
                for image in images:
                    image.close()
                if self._tempDir is not None:
                    shutil.rmtree(self._tempDir, ignore_errors=True)
                self._tempDir = None
                self._framePaths.clear()
        result = self._sequenceDir if self._mode == 'png-sequence' else self.path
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

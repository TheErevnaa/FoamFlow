"""Real picture thumbnails for saved images, scenes and animations (UI2 PKG-12).

Saved pictures are decoded scaled (never the full frame). A scene or an
animation gets a first-frame thumbnail stored beside the case results
(`<case>/results/.thumbs/<key>.png`) when it is saved; the generic placeholder
is used only when no picture can be read.
"""
import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QImageReader

logger = logging.getLogger(__name__)

GALLERY_SIZE = QSize(168, 100)
TREE_ICON_PX = 48


def decodeScaled(path, size: QSize = GALLERY_SIZE) -> Optional[QImage]:
    """Decode a picture file (first frame) scaled to fit `size`; None if unreadable."""
    try:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        src = reader.size()
        if src.isValid() and src.width() > 0 and src.height() > 0:
            scale = min(size.width() / src.width(), size.height() / src.height(), 1.0)
            reader.setScaledSize(QSize(max(1, round(src.width() * scale)),
                                       max(1, round(src.height() * scale))))
        img = reader.read()
        return None if img.isNull() else img
    except Exception:
        logger.debug('thumbs: decode failed for %s', path, exc_info=True)
        return None


def thumbDir(create: bool = False) -> Optional[Path]:
    try:
        from foamflow.services.results.media_service import MediaService
        root = MediaService.mediaRoot()
    except Exception:
        return None
    if root is None:
        return None
    folder = Path(root).parent / '.thumbs'
    if create:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
    return folder


def _safe(key: str) -> str:
    return ''.join(c if c.isalnum() or c in '-_.' else '_' for c in str(key))


def thumbPath(key: str, create: bool = False) -> Optional[Path]:
    folder = thumbDir(create)
    return None if folder is None else folder / (_safe(key) + '.png')


def storeThumb(key: str, image: QImage, size: QSize = GALLERY_SIZE) -> bool:
    """Scale `image` to fit `size` and store it under `key`."""
    path = thumbPath(key, create=True)
    if path is None or image is None or image.isNull():
        return False
    scaled = image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
    return bool(scaled.save(str(path), 'PNG'))


def loadThumb(key: str) -> Optional[QImage]:
    path = thumbPath(key)
    if path is None or not path.is_file():
        return None
    return decodeScaled(path)


def dropThumb(key: str) -> None:
    path = thumbPath(key)
    try:
        if path is not None:
            path.unlink(missing_ok=True)
    except OSError:
        logger.debug('thumbs: could not remove %s', path, exc_info=True)


def grabRenderWindow(renderWindow) -> Optional[QImage]:
    """The current frame of a vtkRenderWindow as a QImage (None if unavailable)."""
    if renderWindow is None:
        return None
    try:
        from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
        from vtkmodules.util.numpy_support import vtk_to_numpy
        from foamflow.base.render.capture_settle import settleBeforeCapture
        settleBeforeCapture()          # GH S11: off-thread overlays in place
        grab = vtkWindowToImageFilter()
        grab.SetInput(renderWindow)
        grab.SetInputBufferTypeToRGB()
        grab.ReadFrontBufferOff()
        grab.Update()
        data = grab.GetOutput()
        w, h, _ = data.GetDimensions()
        if w < 2 or h < 2:
            return None
        arr = vtk_to_numpy(data.GetPointData().GetScalars()).reshape(h, w, -1)
        from foamflow.base.render import capture_area
        arr = capture_area.cut(arr[::-1, :, :3], capture_area.shownPart((w, h))).copy()      # RG-164
        h, w = arr.shape[:2]
        return QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
    except Exception:
        logger.debug('thumbs: render window grab failed', exc_info=True)
        return None


def storeFromRenderWindow(key: str, renderWindow) -> bool:
    img = grabRenderWindow(renderWindow)
    return img is not None and storeThumb(key, img)


def animationKey(path) -> str:
    return 'anim-' + Path(path).stem


def sceneKey(uuid) -> str:
    return 'scene-' + str(uuid)

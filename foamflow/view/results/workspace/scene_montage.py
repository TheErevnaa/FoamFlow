#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 SCN-14: several views composed into one image (a montage).

The Screenshot tab gains a "Compose views into one image" group.  Set up a
view (any graphic, scene, time or camera), press "Add current view": the
view as drawn is kept as a tile with a caption (graphic name and time).
"Save composed image" lays the tiles out in a grid of the chosen number of
columns, each tile scaled to the same cell, captions under each, and writes
one PNG into the screenshot folder.  The tile tray lives for the session;
the column count and the captions switch are kept on the page.
"""
from __future__ import annotations

import logging
import math
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

logger = logging.getLogger(__name__)

GAP = 8
CAPTION_H = 28


# ---------------------------------------------------------------------- #
# grab + compose (Qt only)
def grabRenderWindow(renderWindow) -> QImage | None:
    """The render window's pixels as a QImage (the screenshot path's read)."""
    import numpy as np
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
    from foamflow.base.render.capture_settle import settleBeforeCapture
    settleBeforeCapture()              # GH S11: off-thread overlays in place
    renderWindow.Render()
    w2i = vtkWindowToImageFilter()
    w2i.SetInput(renderWindow)
    w2i.SetInputBufferTypeToRGB()
    w2i.ReadFrontBufferOff()
    w2i.Update()
    image = w2i.GetOutput()
    width, height, _d = image.GetDimensions()
    scalars = image.GetPointData().GetScalars()
    if width <= 0 or height <= 0 or scalars is None:
        return None
    arr = np.ascontiguousarray(np.flipud(vtk_to_numpy(scalars).reshape(height, width, 3)))
    return QImage(arr.data, width, height, width * 3, QImage.Format.Format_RGB888).copy()


def compose(tiles, columns: int = 2, captions: bool = True,
            background: QColor = QColor('white')) -> QImage:
    """``tiles`` = [(QImage, caption)]; one image, row-major grid."""
    tiles = [(img, cap) for img, cap in tiles if img is not None and not img.isNull()]
    if not tiles:
        raise ValueError('no views to compose')
    columns = max(1, min(int(columns), len(tiles)))
    rows = math.ceil(len(tiles) / columns)
    cellW = max(img.width() for img, _c in tiles)
    cellH = max(img.height() for img, _c in tiles)
    capH = CAPTION_H if captions else 0
    width = columns * cellW + (columns + 1) * GAP
    height = rows * (cellH + capH) + (rows + 1) * GAP
    out = QImage(width, height, QImage.Format.Format_RGB32)
    out.fill(background)
    p = QPainter(out)
    try:
        font = QFont()
        font.setPixelSize(int(CAPTION_H * 0.55))
        p.setFont(font)
        p.setPen(QColor('black'))
        for i, (img, caption) in enumerate(tiles):
            r, c = divmod(i, columns)
            x = GAP + c * (cellW + GAP)
            y = GAP + r * (cellH + capH + GAP)
            scaled = img.scaled(cellW, cellH, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
            p.drawImage(x + (cellW - scaled.width()) // 2,
                        y + (cellH - scaled.height()) // 2, scaled)
            if captions and caption:
                p.drawText(QRect(x, y + cellH, cellW, capH),
                           int(Qt.AlignmentFlag.AlignCenter), str(caption))
    finally:
        p.end()
    return out


def captionFor(view) -> str:
    graphic = getattr(view, '_graphic', None)
    if graphic is None:
        return ''
    name = getattr(graphic, 'name', '') or ''
    time = getattr(graphic, 'time', '')
    return f'{name}  t = {time}' if time not in (None, '') else name


# ---------------------------------------------------------------------- #
# Screenshot tab group
def install(page, outer) -> None:
    from foamflow.view.widgets.narrow_widgets import wrapRow
    from PySide6.QtWidgets import (QCheckBox, QFormLayout, QGroupBox, QHBoxLayout,
                                   QLabel, QSpinBox)
    page._montageTiles = []
    box = QGroupBox(page.tr('Compose views into one image'))
    box.setObjectName('results.montage.group')
    box.setToolTip(page.tr('Add the view several times (other graphics, scenes, times or '
                           'cameras), then save them as one image'))
    form = QFormLayout(box)
    page._montageCount = QLabel()
    page._montageCount.setObjectName('results.montage.count')
    form.addRow(page.tr('Views'), page._montageCount)
    page._montageColumns = QSpinBox(minimum=1, maximum=6)
    page._montageColumns.setObjectName('results.montage.columns')
    page._montageColumns.setValue(2)
    form.addRow(page.tr('Columns'), page._montageColumns)
    page._montageCaptions = QCheckBox(page.tr('Caption each view'))
    page._montageCaptions.setObjectName('results.montage.captions')
    page._montageCaptions.setChecked(True)
    form.addRow(page.tr('Captions'), page._montageCaptions)
    addButton = page._button('results.montage.add', page.tr('＋ Add current view'),
                             lambda: addCurrentView(page))
    page._montageClear = page._button('results.montage.clear', page.tr('Clear'),
                                      lambda: clearTiles(page))
    page._montageSave = page._button('results.montage.save', page.tr('Save composed image'),
                                     lambda: saveMontage(page))
    form.addRow(wrapRow([addButton, page._montageClear, page._montageSave]))   # wraps at 420 px
    outer.insertWidget(max(0, outer.count() - 1), box)    # above the stretch
    page._montageBox = box
    _sync(page)


def _sync(page) -> None:
    n = len(page._montageTiles)
    page._montageCount.setText(page.tr('{0} view(s) added').format(n))
    page._montageSave.setEnabled(n > 0)
    page._montageClear.setEnabled(n > 0)


def addCurrentView(page) -> bool:
    view = page._view()
    if view is None:
        return False
    try:
        image = grabRenderWindow(view._view.renderer().GetRenderWindow())
    except Exception:                                   # noqa: BLE001
        logger.exception('montage: the view could not be grabbed')
        image = None
    if image is None:
        return False
    page._montageTiles.append((image, captionFor(view)))
    _sync(page)
    return True


def clearTiles(page) -> None:
    page._montageTiles.clear()
    _sync(page)


def saveMontage(page):
    from PySide6.QtWidgets import QMessageBox
    from foamflow.view.results.graphics import scene_tools as st
    folder = page._shotFolder.text().strip()
    if not page._montageTiles or not folder:
        return None
    path = st.nextScreenshotPath(folder, '.png', stem='montage')
    try:
        image = compose(page._montageTiles, page._montageColumns.value(),
                        page._montageCaptions.isChecked())
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        if not image.save(str(path)):
            raise OSError(f'could not write {path}')
    except Exception as exc:                            # noqa: BLE001
        logger.exception('montage save failed')
        QMessageBox.warning(page, page.tr('Compose views'),
                            page.tr('Could not save the composed image:\n{}').format(exc))
        return None
    try:
        from foamflow.services.results.media_service import MediaService
        MediaService().announce(path)
    except Exception:                                   # noqa: BLE001
        logger.debug('montage not announced', exc_info=True)
    page._montageCount.setText(page.tr('Saved {0}').format(Path(path).as_posix()))
    return path



# ---------------------------------------------------------------------------
# One code path (D-PLOT2, 2026-11-19): with a project open, Save composed image
# runs results.scenes.montage (action save) when this page is the one the
# results_scenes provider serves; the operation runs the body above
# (saveMontageLocal) inside the session, so the file, the count text and the
# media announcement are the same. Nothing to save (no tiles, no folder) stays
# silent, as before; a failed save shows the page's own text.
saveMontageLocal = saveMontage


def _montageRouted(page) -> bool:
    from foamflow.commands import session
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    try:
        if not coredb.loaded() or session().depth:
            return False
        provider = host.attached('results_scenes')
        return provider is not None and provider.page() is page
    except Exception:       # noqa: BLE001 - no page the provider serves: the body runs as before
        return False


def _saveMontageRouted(page):
    if not _montageRouted(page):
        return saveMontageLocal(page)
    if not page._montageTiles or not page._shotFolder.text().strip():
        return None
    from foamflow.commands import execute
    res = execute('results.scenes.montage', {'action': 'save'})
    if res['ok']:
        path = res['result'].get('path')
        return Path(path) if path else None
    logger.debug('results.scenes.montage refused: %s', res['error'])
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.warning(page, res['error'].get('details', {}).get('title') or page.tr('Compose views'),
                        res['error'].get('message', ''))
    return None


_saveMontageRouted.__name__ = 'saveMontage'
_saveMontageRouted.__wrapped__ = saveMontageLocal
saveMontage = _saveMontageRouted

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 SCN-15: export the current view as an interactive 3D scene.

The Screenshot tab gains an "Interactive 3D export" group: a format
(glTF, X3D, VRML) and "Export 3D scene", which writes the view's renderers
(the surfaces, colours and camera as drawn) through VTK's own exporters into
the screenshot folder as the next numbered file.  glTF opens in any browser
viewer (three.js / Babylon / Windows 3D Viewer), X3D in X3DOM pages.
"""
from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# (key, label, suffix)
FORMATS = (('gltf', 'glTF 2.0 (.gltf, web / 3D viewers)', '.gltf'),
           ('x3d', 'X3D (.x3d, X3DOM web pages)', '.x3d'),
           ('vrml', 'VRML 2.0 (.wrl)', '.wrl'))
SUFFIX = {k: s for k, _l, s in FORMATS}


def _exporter(fmt: str):
    from vtkmodules import vtkIOExport as io
    if fmt == 'gltf':
        e = io.vtkGLTFExporter()
        e.InlineDataOn()                 # one self-contained file
        return e
    if fmt == 'x3d':
        return io.vtkX3DExporter()
    if fmt == 'vrml':
        return io.vtkVRMLExporter()
    raise ValueError(f'unknown 3D format {fmt!r}')


def export3d(renderWindow, path, fmt: str = 'gltf') -> Path:
    """Write ``renderWindow``'s scene to ``path``; returns the path."""
    path = Path(path)
    if path.suffix.lower() != SUFFIX[fmt]:
        path = path.with_suffix(SUFFIX[fmt])
    path.parent.mkdir(parents=True, exist_ok=True)
    from foamflow.base.render.capture_settle import settleBeforeCapture
    settleBeforeCapture()              # GH S11: off-thread overlays in place
    exporter = _exporter(fmt)
    exporter.SetRenderWindow(renderWindow)
    exporter.SetFileName(str(path))
    exporter.Write()
    if not path.exists() or path.stat().st_size == 0:
        raise OSError(f'nothing was written to {path}')
    return path


# ---------------------------------------------------------------------- #
# Screenshot tab group
def install(page, outer) -> None:
    from foamflow.view.widgets.narrow_widgets import wrapRow
    from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel
    box = QGroupBox(page.tr('Interactive 3D export'))
    box.setObjectName('results.export3d.group')
    form = QFormLayout(box)
    page._export3dFormat = QComboBox()
    page._export3dFormat.setObjectName('results.export3d.format')
    for key, label, _s in FORMATS:
        page._export3dFormat.addItem(page.tr(label), key)
    form.addRow(page.tr('Format'), page._export3dFormat)
    page._export3dResult = QLabel(page.tr('Written to the screenshot folder'))
    page._export3dResult.setObjectName('results.export3d.file')
    page._export3dResult.setProperty('muted', True)
    page._export3dResult.setWordWrap(True)
    form.addRow(page.tr('File'), page._export3dResult)
    form.addRow(wrapRow([page._button('results.export3d.save', page.tr('Export 3D scene'),
                                      lambda: exportFromPage(page))]))
    outer.insertWidget(max(0, outer.count() - 1), box)    # above the stretch
    page._export3dBox = box


def exportFromPage(page):
    """Export the displayed view; returns the written path or None."""
    from PySide6.QtWidgets import QMessageBox
    from foamflow.view.results.graphics import scene_tools as st
    view = page._view()
    if view is None:
        return None
    folder = page._shotFolder.text().strip()
    if not folder:
        page._export3dResult.setText(page.tr('Choose a folder'))
        return None
    fmt = page._export3dFormat.currentData()
    path = st.nextScreenshotPath(folder, SUFFIX[fmt], stem='scene3d')
    try:
        written = export3d(view._view.renderer().GetRenderWindow(), path, fmt)
    except Exception as exc:                            # noqa: BLE001
        logger.exception('3D export failed: %s', path)
        QMessageBox.warning(page, page.tr('3D export'),
                            page.tr('Could not export the 3D scene:\n{}').format(exc))
        return None
    page._export3dResult.setText(written.as_posix())
    try:
        from foamflow.services.results.media_service import MediaService
        MediaService().announce(written)
    except Exception:                                   # noqa: BLE001
        logger.debug('3D export not announced', exc_info=True)
    return written

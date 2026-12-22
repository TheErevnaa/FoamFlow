# -*- coding: utf-8 -*-
"""The Plots editor's file exports, one code path for the window and the API
(D-PLOT, 2026-11-18).

* FF-0448 -- the plotted data as CSV or tab-separated text (.txt): the Export
  CSV button's save dialog offers both file types; the writer is the API's
  (``_plot_frames.write_frame``, the old Export Plot dialog's csv / txt branch).
* FF-0449 -- the plot image to a path the user picks (``Export image...``), in
  the format, size and style of the "8 · Image export" block
  (``PlotEditor.exportImage``, the writer Save image to Images uses).
* FF-0474 -- every write catches OSError and says the reason on the status line.
* FF-0476 -- the OpenFOAM profile save dialog proposes ``<plot name>`` and a
  labelled filter.

The window's slots run the ``workspace.plot_editor.export_data`` /
``.export_profile`` / ``.export_image`` operations when the editor is the
attached one (``plots_page._editorCommands``); every operation and every slot
ends in ``exportData`` / ``exportImageTo`` below.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QPushButton

logger = logging.getLogger(__name__)

#: data format -> the file suffixes it takes ('' = any)
DATA_SUFFIXES = {'csv': ('.csv',), 'txt': ('.txt',), 'profile': ()}
#: save-dialog filter -> data format (Export CSV)
DATA_FILTERS = (('CSV (*.csv)', 'csv'), ('Text, tab-separated (*.txt)', 'txt'))
PROFILE_FILTER = 'OpenFOAM table (*)'
IMAGE_FILTERS = {'png': 'PNG image (*.png)', 'svg': 'SVG image (*.svg)', 'pdf': 'PDF document (*.pdf)'}
EXPORT_IMAGE_BUTTON = 'results.plots.exportImage'


class NothingPlotted(ValueError):
    """The editor holds no plotted data (the status line says "Plot first.")."""


def _frame(editor):
    frame = editor.currentData()
    if frame is None or frame.empty:
        editor._status.setText(editor.tr('Plot first.'))
        raise NothingPlotted(editor.tr('Plot first.'))
    return frame


def _notWritten(editor, path, exc) -> None:
    editor._status.setText(editor.tr('Not written: {0} ({1})').format(
        str(path), getattr(exc, 'strerror', None) or str(exc)))


def exportData(editor, path, fmt: str = 'csv') -> str:
    """Write the plotted data to ``path``: ``csv``, ``txt`` (tab-separated) or
    ``profile`` (OpenFOAM table of the first column). Sets the status line.
    Raises NothingPlotted, ValueError (unknown format) or OSError (not written;
    the status line says why)."""
    from foamflow.base.plot import plot_builder
    from foamflow.services.results_api import _plot_frames
    if fmt not in DATA_SUFFIXES:
        raise ValueError(f'unknown data format {fmt!r}')
    frame = _frame(editor)
    path = str(path)
    note = ''
    try:
        if fmt == 'profile':
            # R6 PLOT: OpenFOAM cannot read a nan / inf table entry; A4-04: stored solver values
            from foamflow.view.results.plots import plots_page
            x, y, comment, left = plot_builder.profileTable(frame)
            plots_page.writeOpenFoamTable(path, x, y, comment=comment)
            note = (editor.tr(' {0} of {1} rows are not finite and were left out.').format(left, len(frame))
                    if left else '')
            if 'kinematic' in comment:
                note += editor.tr(' Values are written as the solver stores them (kinematic), not in Pa.')
        else:
            _plot_frames.write_frame(frame, path, fmt)
    except OSError as exc:
        logger.warning('plot data not written to %s: %s', path, exc)
        _notWritten(editor, path, exc)
        raise
    editor._status.setText(editor.tr('Wrote {0}').format(path) + note)
    return path


def exportImageTo(editor, path) -> str:
    """Write the plot image to ``path`` in the export block's format (the
    writer of Save image to Images). Sets the status line; returns the path
    written. Raises NothingPlotted or OSError (status line says why)."""
    _frame(editor)
    try:
        result = editor.exportImage(path)
    except OSError as exc:
        logger.warning('plot image not written to %s: %s', path, exc)
        _notWritten(editor, path, exc)
        raise
    written = str(result.paths[0]) if result.paths else str(path)
    editor._status.setText(editor.tr('Wrote {0}').format(written)
                           + ''.join(' ' + w for w in (result.warnings or [])))
    return written


# ----------------------------------------------------------------------------- the window
def _routed(editor) -> bool:
    from foamflow.view.results.plots import plots_page
    return plots_page._editorCommands(editor)


def _run(opId, params):
    from foamflow.view.results.plots import plots_page
    return plots_page._runPlotEditor(opId, params)


def _local(editor, fn, *args):
    try:
        return fn(editor, *args)
    except (NothingPlotted, OSError):
        return None            # the status line says why
    except Exception as exc:   # noqa: BLE001 - a refusal reaches the status line, not the event loop
        logger.warning('plot export failed', exc_info=True)
        editor._status.setText(str(exc))
        return None


def _baseName(editor) -> str:
    from foamflow.base.plot import plot_builder
    return plot_builder.foName(editor._plotTitle())


def exportCsvClicked(editor) -> None:
    """Export CSV: the save dialog offers CSV and tab-separated text."""
    try:
        _frame(editor)
    except NothingPlotted:
        return
    filters = ';;'.join(f for f, _ in DATA_FILTERS)
    path, chosen = QFileDialog.getSaveFileName(editor, editor.tr('Export data'),
                                               _startAt(editor, '.csv'), filters)
    if not path:
        return
    suffix = Path(path).suffix.lower()
    fmt = next((v for f, v in DATA_FILTERS if f == chosen), 'csv')
    if suffix in ('.csv', '.txt'):
        fmt = suffix[1:]
    else:
        path = str(Path(path).with_suffix('.' + fmt)) if not suffix else path
        if Path(path).suffix.lower() != '.' + fmt:
            editor._status.setText(editor.tr('Name the file .csv or .txt.'))
            return
    if _routed(editor):
        _run('workspace.plot_editor.export_data', {'path': str(Path(path).resolve()), 'fmt': fmt})
    else:
        _local(editor, exportData, path, fmt)


def exportProfileClicked(editor) -> None:
    """OpenFOAM profile: proposes ``<plot name>`` under a labelled filter (FF-0476)."""
    try:
        _frame(editor)
    except NothingPlotted:
        return
    path, _ = QFileDialog.getSaveFileName(editor, editor.tr('OpenFOAM profile'), _startAt(editor),
                                          editor.tr(PROFILE_FILTER))
    if not path:
        return
    if _routed(editor):
        _run('workspace.plot_editor.export_profile', {'path': str(Path(path).resolve())})
    else:
        _local(editor, exportData, path, 'profile')


def exportImageClicked(editor) -> None:
    """Export image...: the plot image to a path the user picks (FF-0449)."""
    try:
        _frame(editor)
    except NothingPlotted:
        return
    fmt = editor._format.currentData() or 'png'
    path, _ = QFileDialog.getSaveFileName(editor, editor.tr('Export image'), _startAt(editor, f'.{fmt}'),
                                          IMAGE_FILTERS.get(fmt, f'(*.{fmt})'))
    if not path:
        return
    path = str(Path(path).with_suffix('.' + fmt))
    if _routed(editor):
        _run('workspace.plot_editor.export_image', {'path': str(Path(path).resolve())})
    else:
        _local(editor, exportImageTo, path)


def installExportImageButton(editor) -> QPushButton:
    """Add "Export image..." beside "Save image to Images" (FF-0449)."""
    from PySide6.QtWidgets import QWidget
    button = QPushButton(editor.tr('Export image...'))
    button.setObjectName(EXPORT_IMAGE_BUTTON)
    button.setToolTip(editor.tr('Write the plot image to a file you choose, in the format, size and '
                                'style of 8 · Image export'))
    button.clicked.connect(lambda *_: exportImageClicked(editor))
    actions = editor.findChild(QWidget, 'results.plots.actions')
    save = editor.findChild(QPushButton, 'results.plots.saveImage')
    layout = actions.layout() if actions is not None else None
    if layout is None:
        return button
    index = layout.indexOf(save) if save is not None else -1
    layout.addWidget(button)
    items = getattr(layout, '_items', None)          # WrapRowLayout: put it right after Save image
    if index >= 0 and isinstance(items, list) and items:
        items.insert(index + 1, items.pop())
        layout.invalidate()
    return button


def _startAt(editor, suffix: str = '') -> str:
    """RG-79: the save window opens in the case folder with the plot's name."""
    from foamflow.view.results.plots.plot_editor_layout import caseFolder
    folder, name = caseFolder(), _baseName(editor) + suffix
    return str(Path(folder) / name) if folder else name

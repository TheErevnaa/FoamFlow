#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Open a project whose configuration.h5 is missing or damaged (GH F1, STB-03).

FileDB keeps the previous saved version (.bak) and the file of an interrupted
save (.tmp) next to configuration.h5. A folder that has local.cfg and either a
configuration.h5 or a usable recovery file is a project. Before it is opened
the user is asked whether to restore it from the newest recovery file.
"""

import asyncio
import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from foamflow.coredb.filedb import FileDB

logger = logging.getLogger(__name__)

_notices = set()   # keeps the non-modal notices alive until they close


def _tr(text):
    return QCoreApplication.translate('ProjectRecovery', text)


def isProjectDirectory(directory: Path) -> bool:
    """local.cfg plus configuration.h5, or plus a recovery file for it."""
    if not (directory / 'local.cfg').is_file():
        return False
    return FileDB.exists(directory) or bool(FileDB.findRecoveryCandidates(directory))


def resolveProjectDirectory(directory: Path):
    """The project folder that holds *directory* (itself or a parent), or None."""
    for candidate in [directory, *directory.parents]:
        if isProjectDirectory(candidate):
            return candidate
    return None


async def _ask(parent, title, text, rejectText=None) -> bool:
    """Restore / Cancel without a nested event loop. True for Restore."""
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, parent=parent)
    box.addButton(QMessageBox.StandardButton.Yes)
    box.button(QMessageBox.StandardButton.Yes).setText(_tr('Restore'))
    box.addButton(QMessageBox.StandardButton.Cancel)
    if rejectText:
        box.button(QMessageBox.StandardButton.Cancel).setText(rejectText)
    box.setDefaultButton(QMessageBox.StandardButton.Yes)
    box.setWindowModality(Qt.WindowModality.ApplicationModal)
    future = asyncio.get_running_loop().create_future()

    def finished(_result):
        if not future.done():
            clicked = box.clickedButton()
            future.set_result(clicked is not None
                              and box.standardButton(clicked) == QMessageBox.StandardButton.Yes)

    box.finished.connect(finished)
    box.open()
    return await future


async def _askUnsaved(parent, title, text) -> bool:
    """Restore / Open saved version. True for Restore."""
    return await _ask(parent, title, text, rejectText=_tr('Open saved version'))


async def offerRestore(parent, directory: Path, ask=_ask, askUnsaved=_askUnsaved) -> bool:
    """If configuration.h5 in *directory* is missing or damaged and a
    recovery file exists, ask to restore it and do so on Restore.

    STB-04: if configuration.h5 is fine but an autosaved recovery copy of
    unsaved changes is newer, ask whether to restore those changes; declining
    opens the saved version.

    Returns True when the project can be opened (nothing to restore, or
    restored, or the saved version chosen), False when the user cancelled or
    the restore failed.
    """
    candidates = await asyncio.to_thread(FileDB.findRecoveryCandidates, directory)
    if not candidates:
        return True

    candidate = candidates[0]
    saved = datetime.fromtimestamp(candidate.mtime).strftime('%Y-%m-%d %H:%M')
    mainIsFine = await asyncio.to_thread(FileDB.isReadable, Path(directory) / FileDB.FILE_NAME)
    if candidate.kind == 'recovery' and mainIsFine:
        text = _tr('This project has changes from {0} that were not saved. Restore them?').format(saved)
        if not await askUnsaved(parent, _tr('Open project'), text):
            return True   # open the saved version; the copy goes on the next save or close
    else:
        text = _tr('configuration.h5 is missing or damaged. Restore from {0} (saved {1})?').format(
            candidate.path.name, saved)
        if not await ask(parent, _tr('Open project'), text):
            return False

    try:
        await asyncio.to_thread(FileDB.restoreFromCandidate, directory, candidate.path)
    except OSError as e:
        logger.warning('Restoring %s from %s failed', directory, candidate.path, exc_info=True)
        box = QMessageBox(QMessageBox.Icon.Warning, _tr('Open project'),
                          _tr('The project could not be restored.\n\n{0}').format(str(e)),
                          parent=parent)
        _showNonModal(box)
        return False
    return True


def showRecoveredNotice(parent, recoveredFrom):
    """Non-modal notice after an open that restored the previous saved version."""
    if recoveredFrom is None:
        return None
    box = QMessageBox(
        QMessageBox.Icon.Information, _tr('Project restored'),
        _tr('configuration.h5 could not be read. The previous saved version ({0}) was restored; '
            'changes made after that save may be missing.').format(Path(recoveredFrom).name),
        parent=parent)
    _showNonModal(box)
    return box


def showNotice(parent, title, text):
    """A non-modal warning that does not stop the user's work."""
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, parent=parent)
    _showNonModal(box)
    return box


def _showNonModal(box: QMessageBox):
    box.setWindowModality(Qt.WindowModality.NonModal)
    box.setModal(False)
    _notices.add(box)
    box.finished.connect(lambda _r: _notices.discard(box))
    box.show()

# -*- coding: utf-8 -*-
"""The window's FoamMesh file (.foammesh) import (HO3 G2, G8, G9).

Installed on ``MainWindow`` from main_window.py's tail (``install``), so no line of
main_window.py moves (FF-H712):

* File > Load Mesh > "FoamMesh file (.foammesh)", the first entry of the menu;
* a .foammesh dropped on the window;
* ``FoamFlow.exe <file>.foammesh`` (``importFoamMeshFromPath``, called once the
  project opened; see foamflow/view/main_window/foammesh_open.py);
* Mesh > FoamMesh Import Summary..., the kept summary (G9).

All of them run ``mesh.import.run`` with format ``foammesh`` (the window's own answers),
which reaches ``MainWindow._runMeshImport`` -> ``_importFoamMeshFile``. Its steps are the
operations of foamflow/commands/mesh/foammesh_ops.py: one code path for person and API.
The folder import and the converters are not changed: ``_runMeshImport`` hands every
other format to its old body.
"""
from __future__ import annotations

import inspect
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

FORMAT = 'foammesh'


def _mw():
    from foamflow.view.main_window import main_window
    return main_window


def _stepFunctions():
    from foamflow.commands.mesh import foammesh_ops
    return {'mesh.import.foammesh.stage': foammesh_ops.stage,
            'mesh.import.foammesh.copy': foammesh_ops.copy,
            'mesh.import.foammesh.summary_write': foammesh_ops.summary_write}


async def _step(window, opId, params):
    """One step operation: through the session when the window's provider is attached and a
    project is open (as every other import step), else the same function called in place."""
    mw = _mw()
    if mw._meshCommandsVF4(window):
        return await mw._meshStepAsyncVF4(opId, params)
    from foamflow.commands import CommandError
    from foamflow.commands.mesh import window_steps_vf4 as steps
    with steps.window_step():
        try:
            out = _stepFunctions()[opId](**params)
            if inspect.isawaitable(out):
                out = await out
            return out
        except CommandError as err:
            raise mw._unwrapVF4(err) from None


# --------------------------------------------------------------------------- the import
async def _refuse(window, answers, text):
    refuse = getattr(answers, 'refuseFoamMesh', None)
    if callable(refuse):
        return await refuse(text)
    if hasattr(answers, '_refuse'):
        answers._refuse('foammesh_refused', text)
    return 'refused'


async def _tellImported(answers, summary):
    told = getattr(answers, 'foamMeshImported', None)
    if callable(told):
        await told(summary)


async def importFoamMeshFile(self, path, answers):
    """Check, unpack, copy into the case, keep the file, load, then the summary.

    Refused before the project is touched: a file the reader refuses, an SU2 mesh."""
    from foamflow_core.openfoam.polymesh import removeVoidBoundaries
    from widgets.progress_dialog import ProgressDialog
    from foamflow.mesh import foammesh_import
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade

    try:
        staged = (await _step(self, 'mesh.import.foammesh.stage', {'path': str(path)}))['staged']
    except foammesh_import.FoamMeshImportRefused as exc:
        return await _refuse(self, answers, exc.reason)
    except Exception as exc:  # noqa: BLE001 - nothing was touched; say why
        logger.warning('The .foammesh could not be staged', exc_info=True)
        return await _refuse(self, answers, self.tr('The .foammesh could not be opened:\n{0}').format(exc))

    from foamflow.mesh import foammesh_reimport
    try:
        if staged.regionCount > 1 and not await answers.multiRegionAllowed():
            return 'refused'
        # HO3 G7/G8: the person chooses re-import (no case id yet); it keeps their work by stable id.
        prior = None
        previous = foammesh_reimport.previousImport(WorkflowAPIFacade.caseRoot())
        if previous is not None:
            choice = await _askReimport(answers, previous)
            if choice is None:
                return 'refused'
            if choice:
                prior = foammesh_reimport.capture(WorkflowAPIFacade.caseRoot())
        if not await (_clearForReimport(answers) if prior is not None else answers.confirmAndClear()):
            return 'refused'
        foammesh_reimport.arm(prior)

        progressDialog = ProgressDialog(self, self.tr('Mesh Importing'))
        try:
            progressDialog.open()
            progressDialog.setLabelText(self.tr('Copying files.'))
            handoffCheck = (await _step(self, 'mesh.import.foammesh.copy', {'staged': staged}))['check']
            handoff = handoffCheck.handoff if handoffCheck is not None else None

            # FoamMesh's zero-face coupling patches ARE the coupling; keep them (as the folder import).
            removeVoidBoundaries(WorkflowAPIFacade.caseRoot(),
                                 keep=(lambda r, b, t: handoff.keepsPatch(r, b, t)) if handoff else None)
            progressDialog.close()

            notes = []
            if handoffCheck is not None and handoffCheck.messages:
                if handoffCheck.failures:
                    if not await answers.acceptHandoffFailures('\n\n'.join(handoffCheck.messages)):
                        await self._restoreReplacedCase()
                        return 'refused'
                else:
                    notes.extend(handoffCheck.messages)

            if not await self._loadMesh():
                await self._restoreReplacedCase()
                return answers.failed(self.tr('The mesh did not load.'))
            await self._discardReplacedCase()

            loader = getattr(self, '_lastMeshLoader', None)
            if loader is not None and hasattr(loader, 'handoffNotices'):
                notes.extend(loader.handoffNotices())
            if prior is not None and foammesh_reimport.peekReport() is None:
                notes.append(self.tr('Re-import: the new file came without an accepted FoamMesh manifest, so '
                                     'nothing could be followed by its ids; the mesh was loaded with defaults.'))
            try:
                summary = (await _step(self, 'mesh.import.foammesh.summary_write',
                                       {'staged': staged, 'notes': [str(n) for n in notes]}))['summary']
            except Exception:  # noqa: BLE001 - the mesh is in; a summary that could not be kept is logged
                logger.warning('The import summary could not be kept', exc_info=True)
                summary = foammesh_import.buildSummary(staged.manifest, staged.provenance,
                                                       sourceName=staged.source.name, notes=notes)
            await _tellImported(answers, summary)
            return 'imported'
        except Exception as ex:  # noqa: BLE001
            await self._restoreReplacedCase()
            progressDialog.finish(self.tr('Mesh import failed:\n' + str(ex)))
            return answers.failed(self.tr('Mesh import failed:\n' + str(ex)))
    finally:
        foammesh_reimport.disarm()
        staged.cleanup()


async def _askReimport(answers, previous):
    """True: re-import keeping the person's work; False: replace everything (today's import);
    None: cancelled. The window asks; an operation's request says (``reimport``)."""
    ask = getattr(answers, 'reimportFoamMesh', None)
    if not callable(ask):
        return False
    return await ask(previous)


async def _clearForReimport(answers):
    """Set the old case aside for a re-import (the person answered the re-import question already)."""
    clear = getattr(answers, 'confirmAndClearForReimport', None)
    if callable(clear):
        return await clear()
    return await answers.confirmAndClear()


def _runMeshImportWithFoamMesh(old):
    async def _runMeshImport(self, request, answers):
        if request.get('format') != FORMAT:
            return await old(self, request, answers)
        self._meshImportBusy = True
        try:
            return await self._importFoamMeshFile(Path(request['path']), answers)
        finally:
            self._meshImportBusy = False
    _runMeshImport.__wrapped__ = old
    return _runMeshImport


# --------------------------------------------------------------------------- the answers
async def _windowRefuseFoamMesh(self, text):
    """WindowImportAnswers: the refusal in a box; nothing was changed."""
    from widgets.async_message_box import AsyncMessageBox
    w = self._window
    await AsyncMessageBox().warning(w, w.tr('FoamMesh file'), text)
    return 'refused'


REIMPORT_TITLE = 'FoamMesh file'
REIMPORT_TEXT = ('The mesh of this project came from a FoamMesh file ({producer}, {route} route).\n\n'
                 "Keep my settings: boundaries, zones and regions follow FoamMesh's ids, everything you set "
                 'stays, and what the new file changes is listed in the import summary.\n'
                 'Replace everything: the new mesh is imported as a new mesh, with defaults.')


async def _windowReimportFoamMesh(self, previous):
    """WindowImportAnswers: Keep my settings (re-import), Replace everything, or Cancel."""
    from PySide6.QtWidgets import QMessageBox
    from widgets.async_message_box import AsyncMessageBox
    w = self._window
    box = AsyncMessageBox()
    buttons = (QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
               | QMessageBox.StandardButton.Cancel)
    future = box.question(w, w.tr(REIMPORT_TITLE),
                          w.tr(REIMPORT_TEXT).format(producer=previous.get('producer') or 'FoamMesh',
                                                     route=previous.get('route') or '?'),
                          buttons=buttons, defaultButton=QMessageBox.StandardButton.Yes)
    mbox = box._mbox
    if mbox is not None:
        mbox.setObjectName('foamMeshReimportQuestion')
        mbox.button(QMessageBox.StandardButton.Yes).setText(w.tr('Keep my settings'))
        mbox.button(QMessageBox.StandardButton.No).setText(w.tr('Replace everything'))
    answer = await future
    if answer == QMessageBox.StandardButton.Yes:
        return True
    if answer == QMessageBox.StandardButton.No:
        return False
    return None


async def _windowConfirmAndClearForReimport(self):
    """WindowImportAnswers: the re-import question was the confirmation; set the old case aside."""
    return await self._window._confirmAndClearMeshFiles(confirmed=True)


async def _givenReimportFoamMesh(self, previous):
    """GivenImportAnswers: the request's ``reimport`` (default false: replace everything)."""
    return bool(self.request.get('reimport'))


async def _windowFoamMeshImported(self, summary):
    self._window.showFoamMeshSummary(summary)


async def _givenRefuseFoamMesh(self, text):
    """GivenImportAnswers: the refusal in the status (reason foammesh_refused); nothing was changed."""
    self._refuse('foammesh_refused', text)
    return 'refused'


async def _givenFoamMeshImported(self, summary):
    from foamflow.mesh import foammesh_import
    self.messages.append('Imported from a FoamMesh file (.foammesh). Summary:\n'
                         + '\n'.join(foammesh_import.summaryLines(summary)))


# --------------------------------------------------------------------------- menu, drop, command line
def _importFoamMesh(self):
    from PySide6.QtWidgets import QFileDialog
    from foamflow.coredb.app_settings import AppSettings
    self._dialog = QFileDialog(self, self.tr('Select FoamMesh File'), AppSettings.getRecentMeshDirectory(),
                               self.tr('FoamMesh file (*.foammesh)'))
    self._dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    self._dialog.fileSelected.connect(self._foamMeshFileSelected)
    self._dialog.finished.connect(self._ui.menubar.repaint)
    self._dialog.open()


async def _foamMeshFileSelected(self, file):
    mw = _mw()
    mw._recentMeshDirectorySetFF0462(str(file))
    return await mw._runMeshImportRoutedVF4(self, {'format': FORMAT, 'path': str(file)},
                                            mw._RoutedWindowAnswersVF4(self))


def _importAllowed(self) -> bool:
    menu = getattr(self._ui, 'menuLoadMesh', None)
    if menu is not None and not menu.isEnabled():      # a solver runs (main_window: menuLoadMesh disabled)
        return False
    return not getattr(self, '_meshImportBusy', False)


def importFoamMeshFromPath(self, path):
    """A dropped file, or the command line's: the same import as the menu's.
    Returns the task, or None when an import cannot start now (the person is told)."""
    from PySide6.QtWidgets import QMessageBox
    from foamflow.core_utils import tasks
    if not _importAllowed(self):
        QMessageBox.information(self, self.tr('FoamMesh file'),
                                self.tr('A mesh cannot be imported now (a calculation or an import is running).'))
        return None
    return tasks.spawn(_foamMeshFileSelected(self, Path(path)), owner=self, name='import a .foammesh')


def _droppedFoamMesh(event):
    mime = event.mimeData()
    if mime is None or not mime.hasUrls():
        return None
    from foamflow.mesh import foammesh_import
    for url in mime.urls():
        if url.isLocalFile() and foammesh_import.isFoamMeshPath(url.toLocalFile()):
            return Path(url.toLocalFile())
    return None


def _withDrops(old, name):
    def handler(self, event):
        if _droppedFoamMesh(event) is not None:
            if name == 'dropEvent':
                event.acceptProposedAction()
                self.importFoamMeshFromPath(_droppedFoamMesh(event))
            else:
                event.acceptProposedAction()
            return None
        return old(self, event)
    handler.__name__ = name
    handler.__wrapped__ = old
    return handler


# --------------------------------------------------------------------------- the summary page
def showFoamMeshSummary(self, summary=None):
    """The import summary (G9); ``summary`` None: the kept one of the open case."""
    from PySide6.QtWidgets import QMessageBox
    from foamflow.view.main_window.foammesh_summary_dialog import FoamMeshSummaryDialog
    if summary is None:
        summary = _keptSummary()
        if summary is None:
            QMessageBox.information(self, self.tr('FoamMesh Import Summary'),
                                    self.tr('The mesh of this project did not come from a FoamMesh file.'))
            return None
    old = getattr(self, '_foamMeshSummaryDialog', None)
    if old is not None:
        try:
            old.close()
        except RuntimeError:
            pass
    dialog = FoamMeshSummaryDialog(self, summary)
    self._foamMeshSummaryDialog = dialog
    dialog.show()
    return dialog


def _keptSummary():
    from foamflow.commands import CommandError, session
    try:
        return session().call('mesh.import.summary', {}, raw=True).get('summary')
    except CommandError:
        return None
    except Exception:  # noqa: BLE001
        logger.debug('mesh.import.summary failed', exc_info=True)
        return None


def _updateSummaryAction(self):
    action = getattr(self, '_actionFoamMeshSummary', None)
    if action is not None:
        action.setEnabled(_keptSummary() is not None)


def _withFoamMeshActions(old):
    def _connectSignalsSlots(self, *args, **kwargs):
        from PySide6.QtGui import QAction
        out = old(self, *args, **kwargs)
        ui = self._ui
        action = QAction(self.tr('FoamMesh file (.foammesh)'), self)
        action.setObjectName('actionFoamMesh')
        action.triggered.connect(self._importFoamMesh)
        ui.menuLoadMesh.insertAction(ui.actionOpenFoam, action)
        ui.actionFoamMesh = action
        summaryAction = QAction(self.tr('FoamMesh Import Summary...'), self)
        summaryAction.setObjectName('actionFoamMeshSummary')
        summaryAction.triggered.connect(lambda _checked=False: self.showFoamMeshSummary())
        ui.menuMesh.insertAction(ui.actionMeshScale, summaryAction)
        self._actionFoamMeshSummary = summaryAction
        ui.menuMesh.aboutToShow.connect(lambda: _updateSummaryAction(self))
        self.setAcceptDrops(True)
        return out
    _connectSignalsSlots.__wrapped__ = old
    return _connectSignalsSlots


def _takePendingImport(window):
    from foamflow.mesh import foammesh_cli
    path = foammesh_cli.takePending()
    if path is not None:
        window.importFoamMeshFromPath(path)


def _withPendingImport(old):
    """G8: the .foammesh of the command line is imported once the opened project has loaded."""
    def _projectOpened(self, *args, **kwargs):
        import asyncio
        from PySide6.QtCore import QTimer
        from foamflow.mesh import foammesh_cli
        out = old(self, *args, **kwargs)
        if foammesh_cli.pending() is not None:
            def later(*_):
                QTimer.singleShot(0, self, lambda: _takePendingImport(self))
            if isinstance(out, asyncio.Future):
                out.add_done_callback(later)
            else:
                later()
        return out
    _projectOpened.__wrapped__ = old
    return _projectOpened


def install(MainWindow, WindowImportAnswers):
    """Called once from main_window.py's tail."""
    import qasync
    MainWindow._importFoamMeshFile = importFoamMeshFile
    MainWindow._runMeshImport = _runMeshImportWithFoamMesh(MainWindow._runMeshImport)
    MainWindow._importFoamMesh = _importFoamMesh
    MainWindow._foamMeshFileSelected = qasync.asyncSlot(str)(_foamMeshFileSelected)
    MainWindow.importFoamMeshFromPath = importFoamMeshFromPath
    MainWindow.showFoamMeshSummary = showFoamMeshSummary
    MainWindow.dragEnterEvent = _withDrops(MainWindow.dragEnterEvent, 'dragEnterEvent')
    MainWindow.dragMoveEvent = _withDrops(MainWindow.dragMoveEvent, 'dragMoveEvent')
    MainWindow.dropEvent = _withDrops(MainWindow.dropEvent, 'dropEvent')
    MainWindow._connectSignalsSlots = _withFoamMeshActions(MainWindow._connectSignalsSlots)
    MainWindow._projectOpened = _withPendingImport(MainWindow._projectOpened)
    WindowImportAnswers.refuseFoamMesh = _windowRefuseFoamMesh
    WindowImportAnswers.foamMeshImported = _windowFoamMeshImported
    WindowImportAnswers.reimportFoamMesh = _windowReimportFoamMesh
    WindowImportAnswers.confirmAndClearForReimport = _windowConfirmAndClearForReimport


def installGivenAnswers(GivenImportAnswers):
    """Called once from mesh_import_host.py's tail: an operation's answers."""
    GivenImportAnswers.refuseFoamMesh = _givenRefuseFoamMesh
    GivenImportAnswers.foamMeshImported = _givenFoamMeshImported
    GivenImportAnswers.reimportFoamMesh = _givenReimportFoamMesh

# -*- coding: utf-8 -*-
"""The window's mesh import, as the operations mesh.import.* reach it (S5-4 part B).

The import runs on the window: it moves the live case aside
(``mesh_replacement.CaseBackup``), converts or copies the mesh, loads it into
the window and the store, and puts the old case back when anything fails. The
menu and the operations share one path, ``MainWindow._runMeshImport``; only
the answers to its questions differ. The menu's are the window's boxes and
dialogs (``main_window.WindowImportAnswers``); an operation's are the values
it was given (``GivenImportAnswers`` below):

* replace the current mesh: the operation's ``confirm`` (mesh.import.plan);
* a multi-region mesh while the multiphase model is on: refused, as the box says;
* FoamMesh hand-off failures: ``accept_handoff_failures``;
* the Fluent regions dialog: ``fluent_regions`` (the dialog's values; when the
  file needs them and none are given, the import stops, the old case comes
  back and the status lists the cell zones).

The main window attaches ``MeshImportHost`` as the ``mesh_import`` part of
``foamflow.commands.shell.host``.
"""
from __future__ import annotations

import asyncio
import logging
import weakref

from foamflow.commands.errors import Busy, PreconditionFailed
from foamflow.commands.mesh import importing

logger = logging.getLogger(__name__)

MULTIPHASE_SENTENCE = ('Multi-region cases cannot be computed under multi-phase conditions.\n'
                       'Turn the multiphase model off to import this multi-region mesh.')
FLUENT_REGIONS_NEEDED = ('The Fluent mesh has more than one cell zone or a solid zone: give fluent_regions '
                         '(one entry per region: name, phase, cell_zones).')


class GivenImportAnswers:
    """An operation's import: each question is answered by the request."""

    def __init__(self, window, request: dict):
        self._window = window
        self.request = request
        self.meshManager = None
        self.messages: list = []
        self.reason = ''
        self.cellZones = None

    def _refuse(self, reason, text):
        self.reason = reason
        self.messages.append(text)

    async def multiRegionAllowed(self):
        # MRMP lane Z (FF-0841) lifted FF-H1335: a multi-region mesh is
        # accepted under a multiphase model; each region keeps its own
        # model and module (region_solver_rule.region_solver_module).
        #
        return True

    async def confirmAndClear(self):
        async def tell(title, text):
            self._refuse('case_in_use', text)
        return await self._window._confirmAndClearMeshFiles(confirmed=True, tell=tell)

    async def acceptHandoffFailures(self, text):
        self.messages.append(text)
        if self.request.get('accept_handoff_failures'):
            return True
        self.reason = 'handoff_failures'
        return False

    async def tell(self, title, text):
        self.messages.append(text)

    async def handoffImported(self, handoff):
        self.messages.append('The mesh came with a FoamMesh {} hand-off file ({} route).'.format(
            getattr(handoff, 'producerVersion', '?'), getattr(handoff, 'route', '?')))

    async def fluentRegions(self, meshManager, cellZones):
        self.cellZones = dict(cellZones)
        given = self.request.get('fluent_regions')
        problem = None
        if given is None:
            problem = ('fluent_regions_needed', FLUENT_REGIONS_NEEDED)
        else:
            try:
                zones, regions = importing.fluent_regions(list(cellZones), given)
            except importing.ImportInputError as ex:
                problem = ('fluent_regions_refused', str(ex))
        if problem is not None:
            # as the dialog's Cancel: the converted mesh goes, the old case comes back
            meshManager.cancel()
            await self._window._restoreReplacedCase()
            self._refuse(*problem)
            return 'refused'
        importing.write_fluent_regions(zones, regions)
        return await self._window._convertCellZones(meshManager, self)

    def failed(self, text):
        self.messages.append(text)
        return 'failed'


IDLE = {'state': 'idle', 'format': None, 'reason': '', 'messages': [], 'cell_zones': None}


class MeshImportHost:
    """The ``mesh_import`` part: start one import, its status, cancel it."""

    def __init__(self, window):
        self._ref = weakref.ref(window)
        self._state = dict(IDLE)
        self._answers = None
        self._task = None

    def _window(self):
        w = self._ref()
        if w is None:
            raise PreconditionFailed('no FoamFlow window is open', reason='no_window')
        return w

    def alive(self) -> bool:
        w = self._ref()
        if w is None:
            return False
        try:
            import shiboken6
            return shiboken6.isValid(w)
        except Exception:
            return True

    def owns(self, obj) -> bool:
        return obj is self._ref()

    def busy(self) -> bool:
        w = self._ref()
        return self._state['state'] == 'running' or bool(getattr(w, '_meshImportBusy', False))

    def status(self) -> dict:
        out = dict(self._state)
        out['messages'] = list(out['messages'])
        out['window_import_running'] = bool(getattr(self._ref(), '_meshImportBusy', False)) and \
            self._state['state'] != 'running'
        return out

    def start(self, request: dict) -> dict:
        w = self._window()
        if self.busy():
            raise Busy('a mesh import is running', reason='mesh_import')
        answers = GivenImportAnswers(w, request)
        self._answers = answers
        self._state = {'state': 'running', 'format': request['format'], 'reason': '', 'messages': [],
                       'cell_zones': None}
        w._meshImportBusy = True        # until the coroutine runs: no second start in between
        self._task = _spawn(self.run(w, request, answers), name='mesh import (command)')
        return {'started': True, 'format': request['format']}

    async def run(self, w, request, answers) -> str:
        try:
            outcome = await w._runMeshImport(request, answers)
        except Exception as ex:      # the path catches its own; this is a last guard
            logger.exception('mesh import failed')
            outcome = answers.failed(str(ex))
        if outcome not in ('imported', 'refused', 'failed', 'cancelled'):
            outcome = 'failed'
        self._state = {'state': outcome, 'format': request['format'], 'reason': answers.reason,
                       'messages': list(answers.messages), 'cell_zones': answers.cellZones}
        self._answers = None
        return outcome

    def cancel(self) -> dict:
        self._window()
        if self._state['state'] != 'running' or self._answers is None:
            raise PreconditionFailed('no mesh import started by a command is running', reason='not_running')
        mm = self._answers.meshManager
        if mm is None:
            raise PreconditionFailed('this import copies files and cannot be cancelled', reason='not_cancellable')
        mm.cancel()
        return {'cancelling': True}


def attach(window):
    """Called once the main window exists (main_window.py's module tail)."""
    from foamflow.commands.shell import host
    window._meshImportHost = MeshImportHost(window)
    host.attach('mesh_import', window._meshImportHost)
    return window._meshImportHost


# ==== VF4 (F6) tail block: File > Load Mesh runs mesh.import.run with the window's own answers ===========
# The menu's import is the same operation as a command's; only the answers differ. The window sets
# WINDOW_ANSWERS (its boxes and dialogs, main_window.WindowImportAnswers) around its call of
# mesh.import.run; MeshImportHost.start then takes them in place of the request's values (it builds its
# answers with GivenImportAnswers(window, request), the name rebound below).
import contextvars  # noqa: E402

WINDOW_ANSWERS = contextvars.ContextVar('foamflow_mesh_import_window_answers', default=None)

_GivenImportAnswersLocal = GivenImportAnswers


def _answersVF4(window, request):
    """The window's own answers when it set them, else the request's (GivenImportAnswers)."""
    return WINDOW_ANSWERS.get() or _GivenImportAnswersLocal(window, request)


GivenImportAnswers = _answersVF4
# ==== end of the VF4 (F6) tail block ==================================================================


def _spawn(coro, name):
    """The import task, held by the task registry until done (GH S8 task hygiene; it was a
    bare ensure_future). ``run`` records its own failures in the status, so the registry
    reports nothing (report=False), as before."""
    from foamflow.core_utils import tasks
    return tasks.spawn(coro, name=name, report=False)


# ==== FF-0268: 'waiting' is a state of its own ==========================================================
# The window's import that opened the Fluent regions dialog reads 'waiting' with what it waits for
# (waiting_for: fluent_regions) and whether that dialog is open now (dialog_open). The dialog's OK
# moves it to running (step: converting) until the conversion's outcome; its Cancel ends it as
# cancelled. A 'waiting' whose dialog is no longer open (dialog_open false) is a stalled import, not
# one the user has yet to answer.
WAITING_FOR_REGIONS = 'fluent_regions'


def _dialogOpen(self) -> bool:
    ref = getattr(self, '_waitingDialog', None)
    dialog = ref() if ref is not None else None
    if dialog is None:
        return False
    try:
        import shiboken6
        if not shiboken6.isValid(dialog):
            return False
    except Exception:  # noqa: BLE001 - not a Qt object: open while referenced
        pass
    return bool(dialog.isVisible())


def markWaitingForRegions(window, self) -> None:  # self: the MeshImportHost
    """The import waits for the Fluent regions dialog the window opened (``window._dialog``)."""
    state = dict(self._state)
    state.update(state='waiting', waiting_for=WAITING_FOR_REGIONS)
    state.pop('step', None)
    self._state = state
    dialog = getattr(window, '_dialog', None)
    self._waitingDialog = weakref.ref(dialog) if dialog is not None else None
    if dialog is None:
        return

    def finished(result):
        if self._state.get('waiting_for') != WAITING_FOR_REGIONS:
            return
        out = {k: v for k, v in self._state.items() if k != 'waiting_for'}
        if result == 1:                       # QDialog.Accepted: the conversion runs
            out.update(state='running', step='converting')
        else:
            out.update(state='cancelled')
        self._state = out
        self._waitingDialog = None

    dialog.finished.connect(finished)


def conversionEnded(window, self, outcome) -> None:  # self: the MeshImportHost
    """The conversion started by the regions dialog's OK ended with ``outcome``."""
    if self._state.get('state') != 'running' or self._state.get('step') != 'converting':
        return                                # a command's own import: MeshImportHost.run records it
    if outcome not in ('imported', 'refused', 'failed', 'cancelled'):
        outcome = 'failed'
    out = {k: v for k, v in self._state.items() if k != 'step'}
    out['state'] = outcome
    self._state = out


import functools  # noqa: E402

_statusLocalFF0268 = MeshImportHost.status


def _statusFF0268(self) -> dict:
    out = _statusLocalFF0268(self)
    if out.get('state') == 'waiting':
        out['waiting_for'] = out.get('waiting_for') or WAITING_FOR_REGIONS
        out['dialog_open'] = _dialogOpen(self)
    return out


def _installFF0268(cls) -> None:
    # the host's own status gains the waiting fields (a method rebind, not a store write)
    cls.status = functools.wraps(_statusLocalFF0268)(_statusFF0268)


_installFF0268(MeshImportHost)


# ==== R-MW Q4 (owner decision 2026-11-19): mesh.import.continue ==========================================
# The window's import that waits for the Fluent regions dialog keeps what the conversion needs
# (``_waitingImport``: the mesh manager and the file's cell zones, set by the window's answers when
# they open the dialog). continue_import checks the regions with the dialog's rule, writes
# constant/cellZonesToRegions, closes the dialog if it is still open (its OK no longer runs the
# conversion: the dialog is marked continued) and runs the window's conversion, whose outcome ends the
# status (conversionEnded). Appended so no register-cited line moves.
def _continueImport(self, fluent_regions) -> dict:
    from foamflow.commands.errors import FieldError, ValidationFailed
    w = self._window()
    waiting = getattr(self, '_waitingImport', None)
    if self._state.get('state') != 'waiting' or self._state.get('waiting_for') != WAITING_FOR_REGIONS \
            or waiting is None:
        raise PreconditionFailed('no mesh import is waiting for the Fluent regions', reason='not_waiting')
    meshManager, cellZones = waiting
    try:
        zones, regions = importing.fluent_regions(list(cellZones), fluent_regions)
    except importing.ImportInputError as ex:
        raise ValidationFailed(str(ex), field='fluent_regions',
                               errors=[FieldError('fluent_regions' + str(ex.field or 'regions')[len('regions'):],
                                                  ex.code, str(ex))]) from None
    importing.write_fluent_regions(zones, regions)
    out = {k: v for k, v in self._state.items() if k != 'waiting_for'}
    out.update(state='running', step='converting')
    self._state = out
    self._waitingImport = None
    ref = getattr(self, '_waitingDialog', None)
    dialog = ref() if ref is not None else None
    self._waitingDialog = None
    if dialog is not None:
        dialog._continuedByOperation = True
        if _dialogOpen_of(dialog):
            from PySide6.QtWidgets import QDialog
            dialog.done(QDialog.DialogCode.Accepted)
    from foamflow.view.main_window.main_window import WindowImportAnswers
    self._task = _spawn(w._convertCellZones(meshManager, WindowImportAnswers(w)), name='mesh import (continue)')
    return {'started': True, 'regions': [str(r) for r in regions]}


def _dialogOpen_of(dialog) -> bool:
    try:
        import shiboken6
        if not shiboken6.isValid(dialog):
            return False
    except Exception:  # noqa: BLE001 - not a Qt object
        pass
    return bool(dialog.isVisible())


def waitingFor(window, dialog) -> bool:
    """True when the import the window's host marked waiting is the one of ``dialog``."""
    part = getattr(window, '_meshImportHost', None)
    if part is None or part._state.get('state') != 'waiting' or getattr(part, '_waitingImport', None) is None:
        return False
    ref = getattr(part, '_waitingDialog', None)
    return ref is not None and ref() is dialog


def _installRMWQ4(cls) -> None:
    cls.continue_import = _continueImport      # a method of the part, not a store write


_installRMWQ4(MeshImportHost)


# HO3 G2 (2026-12-06; module tail, FF-H712): an operation's answers to the .foammesh import (a refusal
# goes to the status with reason foammesh_refused; the summary to its messages).
from foamflow.view.main_window import foammesh_import_window as _foammeshImportWindow  # noqa: E402

_foammeshImportWindow.installGivenAnswers(_GivenImportAnswersLocal)


# ==== R11.8 F2 (MCP pass on 1.1.0, 2026-12-13): a command's import leaves no modal behind ==============
# The import steps show their progress in a window-modal ProgressDialog ('Mesh Importing', 'Mesh Loading',
# 'Mesh Converting'); on a failure the dialog stays open with the message and a Close button
# (ProgressDialog.finish). For a person's import (the window's answers) that is the message. For an
# import a command started (GivenImportAnswers) nobody is there to close it, and an open modal makes the
# local API refuse every later call (busy, modal_dialog). Such an import closes the import dialogs it
# left open when it ends; its outcome and message are the answer of mesh.import.status, and a failure is
# also shown in the window's status bar (the visible-GUI rule: the change is shown, nothing waits).
# Appended so no register-cited line moves (FF-H712).
IMPORT_DIALOG_TITLES = ('Mesh Importing', 'Mesh Loading', 'Mesh Converting')
STATUS_BAR_MS = 15000


def _commandStarted(answers) -> bool:
    return isinstance(answers, _GivenImportAnswersLocal)


def closeImportDialogs(window) -> int:
    """Close the import progress dialogs of ``window`` still shown; how many were closed."""
    try:
        from widgets.progress_dialog import ProgressDialog
        dialogs = window.findChildren(ProgressDialog)
    except Exception:  # noqa: BLE001 - no Qt window (a test double): nothing to close
        return 0
    titles = set(IMPORT_DIALOG_TITLES) | {window.tr(t) for t in IMPORT_DIALOG_TITLES}
    closed = 0
    for dialog in dialogs:
        if dialog.isVisible() and dialog.windowTitle() in titles:
            dialog.close()
            closed += 1
    return closed


def _tellInStatusBar(window, state) -> None:
    if state.get('state') != 'failed':
        return
    text = ' '.join(' '.join(str(m) for m in state.get('messages') or ()).split()) or 'Mesh import failed.'
    try:
        window.statusBar().showMessage(text, STATUS_BAR_MS)
    except Exception:  # noqa: BLE001 - no status bar (a test double): the status holds the message
        logger.debug('mesh import: no status bar to show the failure on', exc_info=True)


_runLocalR118 = MeshImportHost.run


IMPORT_FAILED = 'import_failed'


def _namedFailure(self) -> None:
    """A failed import with no reason of its own answers reason ``import_failed`` (the catalogue's
    reason list), so a caller can test a code; ``messages`` keeps the text."""
    state = self._state
    if state.get('state') == 'failed' and not state.get('reason'):
        self._state = {**state, 'reason': IMPORT_FAILED}


async def _runCommandImportR118(self, w, request, answers) -> str:
    try:
        return await _runLocalR118(self, w, request, answers)
    finally:
        _namedFailure(self)
        if _commandStarted(answers):
            closeImportDialogs(w)
            _tellInStatusBar(w, self._state)


_runCommandImportR118.__wrapped__ = _runLocalR118
MeshImportHost.run = _runCommandImportR118
# ==== end of the R11.8 F2 block ===========================================================================

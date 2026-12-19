# -*- coding: utf-8 -*-
"""The main window's own menu actions, as the operations window.* reach them
(stream S5, work package S5-6 part B3).

The File menu, the Outline, View > Terminal and Settings > Theme act on the
window itself: a project switch closes the open project in place and reopens
(``MainWindow._asyncClose`` -> ``app.restart``), a page change runs the
Outline's own selection (``NavigatorView.setCurrentMenu``). Each operation runs
the window's own path; only the answers to its questions differ:

* the folder and name pickers: the operation's path and name;
* "Save changes?" / "Unsaved project": ``discard_unsaved`` (Discard), otherwise
  the operation is refused before anything starts (``unsaved_changes``);
* the recovery question of Open: ``restore``;
* the boxes that refuse a folder: the same sentences, as refusals, before the
  switch starts.

A switch or a save runs on the window's event loop: the operation starts it and
returns ``{started}``; ``window.project.status`` gives its outcome.

The main window attaches ``WindowCommandHost`` as the ``project_window`` part of
``foamflow.commands.shell.host``.
"""
from __future__ import annotations

import asyncio
import logging
import weakref
from pathlib import Path

from foamflow.commands.errors import Busy, FieldError, NotFound, PreconditionFailed, ValidationFailed

logger = logging.getLogger(__name__)

IDLE = {'state': 'idle', 'action': None, 'reason': '', 'path': None}
PAGES = (
    'MENU_SETUP_GENERAL', 'MENU_SETUP_MODELS', 'MENU_SETUP_MATERIALS', 'MENU_SETUP_CELL_ZONE_CONDITIONS',
    'MENU_SETUP_BOUNDARY_CONDITIONS', 'MENU_SETUP_MULTI_REGION_COUPLING', 'MENU_SETUP_DYNAMIC_MESH',
    'MENU_SETUP_REFERENCE_VALUES',
    'MENU_SOLUTION_NUMERICAL_CONDITIONS', 'MENU_SOLUTION_MONITORS', 'MENU_SOLUTION_FUNCTION_OBJECTS',
    'MENU_SOLUTION_EXPRESSIONS', 'MENU_SOLUTION_INITIALIZATION', 'MENU_SOLUTION_RUN_CONDITIONS',
    'MENU_SOLUTION_RUN',
    'MENU_RESULTS_SCAFFOLDS', 'MENU_RESULTS_GRAPHICS', 'MENU_RESULTS_SCENES', 'MENU_RESULTS_IMAGES',
    'MENU_RESULTS_REPORTS', 'MENU_RESULTS_PLOTS', 'MENU_RESULTS_DISPLAY_STATES', 'MENU_RESULTS_VIEW_SETTINGS',
    'MENU_RESULTS_ANIMATIONS',
)
THEMES = ('system', 'light', 'dark')


def InvalidValue(text, field):
    return ValidationFailed(text, errors=[FieldError(field, 'schema_refused', text, reason='invalid_value')])


def _mw():
    from foamflow.view.main_window import main_window
    return main_window


def projectFolder(path) -> Path:
    """File > Open's folder checks (the window's two boxes), as refusals."""
    mw = _mw()
    projectPath = mw.resolveProjectDirectory(Path(path))
    if projectPath is None:
        raise PreconditionFailed('Select a FoamFlow project folder containing local.cfg and configuration.h5.',
                                 reason='not_a_project')
    if (problem := mw.projectPathError(projectPath)) is not None:
        raise PreconditionFailed(problem, reason='bad_project_path')
    return projectPath


def saveAsTarget(window, location, name) -> Path:
    """File > Save Project As's checks (the window's boxes), as refusals."""
    mw = _mw()
    if not str(name or '').strip():
        raise InvalidValue('the project name is empty', field='name')
    if not Path(location).is_dir():
        raise NotFound(f'{location} is not a folder', reason='no_such_folder')
    target = Path(location) / f'{name}{mw.flowAppProperties.projectSuffix}'
    if (problem := mw.projectPathError(target)) is not None:
        raise PreconditionFailed(problem, reason='bad_project_path')
    if (problem := mw.saveAsTargetError(window._project.path, target)) is not None:
        raise PreconditionFailed(problem, reason='inside_project')
    if target.exists() and any(target.iterdir()):
        raise PreconditionFailed(
            f'The directory "{target.name}" already exists and is not empty.\n\n'
            f'Please choose a different name or location.', reason='not_empty')
    return target


class WindowCommandHost:
    """The ``project_window`` part: project switch and save, pages, outline
    filter, terminal, theme."""

    def __init__(self, window):
        self._ref = weakref.ref(window)
        self._state = dict(IDLE)
        self._task = None

    # ---- the part protocol ---------------------------------------------------------------------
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

    # ---- checks shared by the project actions --------------------------------------------------
    def _idle(self, w):
        if self._state['state'] == 'running':
            raise Busy(f'{self._state["action"]} is running', reason='project_action')
        if getattr(w, '_fileActionsDisabled', None):
            raise Busy('a project switch is running', reason='project_switch')

    def _noBatch(self):
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        if WorkflowAPIFacade.instance().is_batch_running():
            raise Busy('a batch is running: the window offers this only when it stops', reason='batch_running')

    def _noSolver(self, w):
        if w._solverRunning() or self._batchRunning():
            raise Busy('a solver or batch is running: the window offers this only when it stops',
                       reason='solver_running')

    @staticmethod
    def _batchRunning():
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        return WorkflowAPIFacade.instance().is_batch_running()

    def _savedOrDiscarded(self, w, discard_unsaved):
        if not discard_unsaved and w._unsavedForCommands():
            raise PreconditionFailed('the project has unsaved changes: save first, or call again with '
                                     'discard_unsaved=true', reason='unsaved_changes')

    # ---- running a window coroutine ------------------------------------------------------------
    def status(self) -> dict:
        return dict(self._state)

    def _start(self, action, coro, path=None) -> dict:
        self._state = {'state': 'running', 'action': action, 'reason': '', 'path': path}
        self._task = _spawn(self._run(action, coro, path), name=f'window command {action}')
        return {'started': True, 'action': action}

    async def _run(self, action, coro, path):
        try:
            state, reason = await coro
        except Exception as ex:          # the window's paths catch their own; a last guard
            logger.exception('%s failed', action)
            state, reason = 'failed', str(ex)
        self._state = {'state': state, 'action': action, 'reason': reason, 'path': path}
        return state

    async def _closing(self, w, discard_unsaved, closeType, beforeClose=None):
        """The window's close path with the save question answered (Discard when
        ``discard_unsaved``; nothing to ask otherwise: refused before)."""
        w._commandQuit = bool(discard_unsaved)
        try:
            return bool(await w._asyncClose(closeType, beforeClose))
        finally:
            w._commandQuit = None

    # ---- File menu -----------------------------------------------------------------------------
    def project_open(self, path, discard_unsaved=False, restore=False) -> dict:
        """File > Open Project / Open Recent with the folder given."""
        w = self._window()
        self._idle(w)
        self._noBatch()
        projectPath = projectFolder(path)
        self._savedOrDiscarded(w, discard_unsaved)
        mw = _mw()

        async def answer(*args, **kwargs):
            return bool(restore)

        async def run():
            reason = {'text': ''}

            async def select():
                if not await mw.offerRestore(w, projectPath, ask=answer, askUnsaved=answer):
                    reason['text'] = 'restore_declined'
                    return False
                mw.app.pending_project_path = projectPath
                mw.app.pending_new_project = False
                return True
            if not await self._closing(w, discard_unsaved, mw.CloseType.CLOSE_PROJECT, select):
                mw.app.clearPendingProjectAction()
                return 'stopped', reason['text'] or 'close_stopped'
            return 'switching', ''
        return self._start('open', run(), str(projectPath))

    def project_close(self, discard_unsaved=False) -> dict:
        """File > Close Project."""
        w = self._window()
        self._idle(w)
        self._noBatch()
        self._savedOrDiscarded(w, discard_unsaved)
        mw = _mw()

        async def run():
            if not await self._closing(w, discard_unsaved, mw.CloseType.CLOSE_PROJECT):
                return 'stopped', 'close_stopped'
            return 'switching', ''
        return self._start('close', run())

    def project_new(self, path, choices=None, discard_unsaved=False) -> dict:
        """File > New Project: the case wizard's folder and choices given."""
        w = self._window()
        self._idle(w)
        self._noBatch()
        mw = _mw()
        target = Path(path)
        if target.exists():
            raise PreconditionFailed(f'{target} already exists.', reason='exists')
        if not target.parent.is_dir():
            raise NotFound(f'{target.parent} is not a folder', reason='no_such_folder')
        if (problem := mw.projectPathError(target)) is not None:
            raise PreconditionFailed(problem, reason='bad_project_path')
        from foamflow.commands.case_wizard import ops as wizardOps
        wizardOps.plan(choices or {})     # the wizard's own refusals (invalid_value)
        self._savedOrDiscarded(w, discard_unsaved)

        def buildCoreDB():
            from foamflow.commands import session
            from foamflow.coredb import coredb
            db = coredb.createDB()
            session().call('case_wizard.choices.apply', {'choices': dict(choices or {}), 'confirm': True})
            return db

        async def run():
            from foamflow.coredb.project import ProjectOpenType
            from foamflow.view.case_wizard.case_wizard import NewProjectRequest
            request = NewProjectRequest(target, ProjectOpenType.NEW, buildCoreDB)
            try:
                request.createFolder()
            except OSError as e:
                return 'failed', 'The project folder could not be created.\n\n{0}'.format(mw._errorText(e))
            mw.app.pending_new_project, mw.app.pending_project_path = request, None
            w._commandQuit = bool(discard_unsaved)
            try:
                await w._closeForNewProject(request)
            finally:
                w._commandQuit = None
            if mw.app.pending_new_project is request or getattr(w, '_fileActionsDisabled', None):
                return 'switching', ''
            return 'stopped', 'close_stopped'
        return self._start('new', run(), str(target))

    def project_save(self) -> dict:
        """File > Save (the current page first, then the project)."""
        w = self._window()
        self._idle(w)
        if getattr(w._project, 'isTempProject', False):
            raise PreconditionFailed('this project has not been saved yet: give it a folder with '
                                     'window.project.save_as', reason='temp_project')

        async def run():
            saved = await w._saveCurrentPage() and await w._saveProject()
            return ('saved', '') if saved else ('failed', 'save_failed')
        return self._start('save', run(), str(w._project.path))

    def project_save_as(self, location, name) -> dict:
        """File > Save Project As: the folder picker's location and the name box's text."""
        w = self._window()
        self._idle(w)
        target = saveAsTarget(w, location, name)

        async def run():
            if not await w._saveCurrentPage():
                return 'failed', 'page_not_saved'
            given = {'_askSaveProjectLocation': str(location), '_askProjectName': str(name)}
            for attr, value in given.items():
                setattr(w, attr, _answer(value))
            try:
                saved = await w._saveProjectAs()
            finally:
                for attr in given:
                    w.__dict__.pop(attr, None)
            return ('saved', '') if saved else ('failed', 'save_failed')
        return self._start('save_as', run(), str(target))

    def project_save_copy(self, path) -> dict:
        """File > Save As: configuration and mesh copied to ``path`` (no results)."""
        w = self._window()
        self._idle(w)
        self._noSolver(w)
        mw = _mw()
        if (problem := mw.saveAsTargetError(w._project.path, Path(path))) is not None:
            raise PreconditionFailed(problem, reason='inside_project')

        async def run():
            slot = mw.MainWindow._saveAsDirectorySelected
            w._lastCopySaved = None
            await getattr(slot, '__wrapped__', slot)(w, str(path))
            saved = bool(getattr(w, '_lastCopySaved', False))
            return ('saved', '') if saved else ('failed', 'save_failed')
        return self._start('save_copy', run(), str(path))

    # ---- Outline -------------------------------------------------------------------------------
    def _item(self, page):
        from foamflow.view.main_window.navigator_view import MenuItem
        if page not in PAGES:
            raise InvalidValue(f'{page} is not a page of the Outline', field='page')
        return MenuItem[page]

    def pages(self) -> dict:
        w = self._window()
        nav = w._navigatorView
        out = []
        for name in PAGES:
            item = nav._menu.get(self._item(name).value)
            out.append({'page': name, 'text': item.text(0) if item is not None else '',
                        'enabled': item is None or not item.isDisabled(),
                        'visible': item is None or not item.isHidden()})
        return {'pages': out, 'current': self.page_current()['page']}

    def page_current(self) -> dict:
        from foamflow.view.main_window.navigator_view import MenuItem
        w = self._window()
        value = w._navigatorView.currentMenu()
        try:
            name = MenuItem(value).name
        except ValueError:
            name = None
        return {'page': name if name in PAGES else None}

    def page_open(self, page) -> dict:
        """The Outline's click on ``page`` (a disabled row cannot be clicked)."""
        w = self._window()
        item = self._item(page)
        row = w._navigatorView._menu.get(item.value)
        if row is not None and row.isDisabled():
            raise PreconditionFailed(f'{page} is not available now (it needs a mesh)', reason='page_disabled')
        w._navigatorView.setCurrentMenu(item.value)
        return {'page': page, 'requested': True}

    def outline_filter(self, text=None) -> dict:      # R11.8 F5: omitted text clears the filter
        w = self._window()
        w._navigatorFilter.setText(str(text or ''))     # textChanged runs the Outline's filter
        visible = [name for name in PAGES
                   if (row := w._navigatorView._menu.get(self._item(name).value)) is not None
                   and not row.isHidden()]
        return {'text': w._navigatorFilter.text(), 'visible_pages': visible}

    # ---- View > Terminal, Settings > Theme -----------------------------------------------------
    def terminal_open(self) -> dict:
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        self._window()
        path = WorkflowAPIFacade.caseRoot()
        if path is None or not path.is_dir():
            raise PreconditionFailed('No case loaded.', reason='no_case_folder')
        mw = _mw()
        _spawn(mw.openTerminal(path), name='terminal (command)')
        return {'path': str(path), 'started': True}

    def theme_get(self) -> dict:
        from foamflow.view.theming import themeManager
        self._window()
        return {'theme': themeManager.configured().value, 'resolved': themeManager.resolved(), 'host': themeManager.host()}

    def theme_set(self, theme) -> dict:
        from foamflow.view.theming import Theme, themeManager
        w = self._window()
        if theme not in THEMES:
            raise InvalidValue(f'{theme} is not one of {", ".join(THEMES)}', field='theme')
        themeManager.setTheme(Theme(theme))
        menu = getattr(w, '_themeMenu', None)
        if menu is not None:     # the menu's radio follows, as a click on it would
            labels = {'system': w.tr('Follow System'), 'light': w.tr('Light'), 'dark': w.tr('Dark')}
            for action in menu.actions():
                if action.text() == labels[theme]:
                    action.setChecked(True)
        return self.theme_get()


def _answer(value):
    async def ask(*args, **kwargs):
        return value
    return ask


def attach(window):
    """Called once the main window exists (main_window.py's module tail)."""
    from foamflow.commands.shell import host
    window._windowCommandHost = WindowCommandHost(window)
    host.attach('project_window', window._windowCommandHost)
    return window._windowCommandHost


def _spawn(coro, name):
    """A window coroutine, held by the task registry until done (GH S8 task hygiene; these
    were bare ensure_future calls). ``_run`` records its own failures in the status, so the
    registry reports nothing (report=False), as before."""
    from foamflow.core_utils import tasks
    return tasks.spawn(coro, name=name, report=False)


# FF-0468 (owner's yes 2026-11-20): the main window also attaches the one refusal
# notice every routed control uses (view/shell/refusal_notice.py).  Appended:
# main_window.py calls ``window_host.attach`` by name, so it gets this one.
_attachWithoutRefusalNotice = attach


def attach(window):      # noqa: F811
    hostObject = _attachWithoutRefusalNotice(window)
    from foamflow.view.shell import refusal_notice
    refusal_notice.attach()
    return hostObject


attach.__wrapped__ = _attachWithoutRefusalNotice


# ==== R11.8 FF-0984 (2026-12-13; module tail, FF-H712) ===================================================
# A project switch a command started ended at 'switching' for good: 1.1.0 keeps its window and reloads
# the new project into it (StartWindow._restart -> openMainWindow -> MainWindow._projectOpened), and
# nothing told this host, which was built for a window that is replaced.  The window now calls
# ``switchEnded`` when it hides its loading overlay (the end of every switch, failed ones included:
# a failed open falls back to a temporary project and loads that).
SWITCH_END = {'open': 'opened', 'new': 'created', 'close': 'closed'}
NOT_OPENED = 'not_opened'


def _samePath(a, b) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except (OSError, TypeError, ValueError):
        return False


def _switchEnded(self) -> None:
    """The window finished loading after a switch: 'switching' becomes the action's end state, or
    'failed' (reason not_opened) when the window holds another project (its fallback)."""
    state = self._state
    if state.get('state') != 'switching':
        return
    end = SWITCH_END.get(state.get('action'))
    if end is None:
        return
    from foamflow.coredb.project import Project
    project = Project.instance() if Project.loaded() else None
    if project is None:
        reached = False
    elif state['action'] == 'close':
        reached = bool(getattr(project, 'isTempProject', False))
    else:
        reached = state.get('path') is not None and _samePath(project.path, state['path'])
    self._state = {**state, 'state': end, 'reason': ''} if reached else {**state, 'state': 'failed',
                                                                        'reason': NOT_OPENED}


WindowCommandHost.switchEnded = _switchEnded
# ==== end of the R11.8 FF-0984 block ======================================================================


# ==== R11.8 FF-0985 (2026-12-13; module tail, FF-H712) ===================================================
# The error boxes of a project action a command started opened modal ("Project Open Error ... is not a
# FoamFlow project.", "Save Failed", "Cannot save here"): every later API call waited until a person pressed
# OK, and only then did window.project.status read its outcome.  As for a command import (FF-0979) and a
# command run (FF-0981): while such an action runs (or its switch reloads the window), a warning or critical
# box shows no modal; its text goes to the window's status bar and to the status's ``message``.  The
# boxes that ask a question are left alone.  StartWindow's and MainWindow's modules take their message box
# from ``commandErrorBox`` (their module tails).
COMMAND_ACTIONS = frozenset({'open', 'new', 'close', 'save', 'save_as', 'save_copy'})
ERROR_MESSAGE_MS = 15000


def _takesError(self, title, text) -> bool:
    """True when the box belongs to a project action a command started: the text is kept for the
    status and shown in the status bar."""
    state = self._state
    if state.get('state') not in ('running', 'switching') or state.get('action') not in COMMAND_ACTIONS:
        return False
    errors = self.__dict__.setdefault('_commandErrors', [])
    errors.append(str(text))
    w = self._ref()
    if w is not None and hasattr(w, 'statusBar'):
        line = ' '.join(f'{title}: {text}'.split())
        try:
            w.statusBar().showMessage(line, ERROR_MESSAGE_MS)
        except RuntimeError:          # the window is going; the status still has the text
            logger.debug('no status bar for %s', title, exc_info=True)
    return True


_startWithoutErrors = WindowCommandHost._start
_statusWithoutMessage = WindowCommandHost.status


def _start(self, action, coro, path=None) -> dict:
    self._commandErrors = []
    return _startWithoutErrors(self, action, coro, path)


def _status(self) -> dict:
    answer = _statusWithoutMessage(self)
    errors = getattr(self, '_commandErrors', None)
    if errors:
        answer['message'] = '\n'.join(errors)
    return answer


_start.__wrapped__ = _startWithoutErrors
_status.__wrapped__ = _statusWithoutMessage
WindowCommandHost.takesError = _takesError
WindowCommandHost._start = _start
WindowCommandHost.status = _status


def _commandHost():
    from foamflow.app import app
    return getattr(app.window, '_windowCommandHost', None)


def commandErrorBox(base):
    """``base`` (a message-box class) whose warning and critical boxes of a command's project action
    go to the status bar and the action's status instead of a modal."""
    from PySide6.QtWidgets import QMessageBox

    class CommandErrorBox(base):
        def _answered(self, title, text):
            hostObject = _commandHost()
            if hostObject is None or not hostObject.takesError(title, text):
                return None
            answered = asyncio.get_running_loop().create_future()
            answered.set_result(QMessageBox.StandardButton.Ok)
            return answered

        def warning(self, parent, title, text, *args, **kwargs):
            answered = self._answered(title, text)
            return answered if answered is not None else super().warning(parent, title, text, *args, **kwargs)

        def critical(self, parent, title, text, *args, **kwargs):
            answered = self._answered(title, text)
            return answered if answered is not None else super().critical(parent, title, text, *args, **kwargs)

    CommandErrorBox.__qualname__ = f'CommandErrorBox({base.__name__})'
    return CommandErrorBox
# ==== end of the R11.8 FF-0985 block ======================================================================


# ==== R11.9 FF-0986 (2026-12-13; module tail, FF-H712) ===================================================
# The one question a command's open still left to a person: an existing project that fails to open but
# holds a mesh on disk asks "Load the mesh only?" (StartWindow._offerMeshRecovery).  No parameter answered
# it, so every later API call waited on the modal.  window.project.open now takes ``load_mesh_only``:
# true answers Yes (the mesh is loaded into a new temporary project, the original is left untouched; the
# status reads opened, reason mesh_only); false, the default, answers No (the window falls back to a
# temporary project; the status reads failed, reason mesh_only_declined, and its message says what
# load_mesh_only=true would do).  A person's open still asks.
MESH_ONLY = 'mesh_only'
MESH_ONLY_DECLINED = 'mesh_only_declined'

_projectOpenWithoutMeshAnswer = WindowCommandHost.project_open


def _projectOpen(self, path, discard_unsaved=False, restore=False, load_mesh_only=False) -> dict:
    """File > Open Project, with the mesh-recovery question answered by ``load_mesh_only``."""
    self._meshOnlyAnswer = bool(load_mesh_only)
    self._meshOnlyOutcome = None
    return _projectOpenWithoutMeshAnswer(self, path, discard_unsaved=discard_unsaved, restore=restore)


def _meshOnlyAnswerFor(self):
    """The command's answer to "Load the mesh only?" (True / False), or None when no command's open is
    running (a person's open: the box asks)."""
    state = self._state
    if state.get('state') not in ('running', 'switching') or state.get('action') != 'open':
        return None
    return bool(getattr(self, '_meshOnlyAnswer', False))


def _meshOnlyAnswered(self, answer, recovered, path) -> None:
    """Keep the outcome of the answered question for ``switchEnded`` and the status message."""
    if answer and recovered:
        self._meshOnlyOutcome = MESH_ONLY
        note = (f'{Path(path).name} could not be opened; its mesh was loaded into a new temporary project '
                '(the physics setup is reset to defaults, the original project is untouched).')
    elif answer:
        self._meshOnlyOutcome = None     # the recovery failed; its own error is in the message
        return
    else:
        self._meshOnlyOutcome = MESH_ONLY_DECLINED
        note = (f'{Path(path).name} could not be opened (saved by an older, incompatible FoamFlow); its mesh '
                'can be loaded into a new project: open it again with load_mesh_only=true.')
    self.__dict__.setdefault('_commandErrors', []).append(note)


_switchEndedWithoutMeshOnly = WindowCommandHost.switchEnded


def _switchEndedMeshOnly(self) -> None:
    outcome = getattr(self, '_meshOnlyOutcome', None)
    was = self._state.get('state')
    _switchEndedWithoutMeshOnly(self)
    if was != 'switching' or outcome is None or self._state.get('action') != 'open':
        return
    if outcome == MESH_ONLY:
        self._state = {**self._state, 'state': 'opened', 'reason': MESH_ONLY}
    elif self._state.get('state') == 'failed':
        self._state = {**self._state, 'reason': MESH_ONLY_DECLINED}


def _answerNextQuestion(self, button) -> None:
    """The answer a command gives the next question box (None: a question asks a person again)."""
    self._questionAnswer = button


_commandErrorBoxWithoutAnswers = commandErrorBox


def commandErrorBox(base):
    """``commandErrorBox(base)`` whose question box takes the command's answer when it has one."""
    errorBox = _commandErrorBoxWithoutAnswers(base)

    class CommandAnswerBox(errorBox):
        def question(self, parent, title, text, *args, **kwargs):
            hostObject = _commandHost()
            button = getattr(hostObject, '_questionAnswer', None) if hostObject is not None else None
            if button is None:
                return super().question(parent, title, text, *args, **kwargs)
            hostObject._questionAnswer = None
            answered = asyncio.get_running_loop().create_future()
            answered.set_result(button)
            return answered

    CommandAnswerBox.__qualname__ = f'CommandAnswerBox({base.__name__})'
    return CommandAnswerBox


_projectOpen.__wrapped__ = _projectOpenWithoutMeshAnswer
_switchEndedMeshOnly.__wrapped__ = _switchEndedWithoutMeshOnly
WindowCommandHost.project_open = _projectOpen
WindowCommandHost.meshOnlyAnswer = _meshOnlyAnswerFor
WindowCommandHost.meshOnlyAnswered = _meshOnlyAnswered
WindowCommandHost.answerNextQuestion = _answerNextQuestion
WindowCommandHost.switchEnded = _switchEndedMeshOnly
# ==== end of the R11.9 FF-0986 block ======================================================================


# The CPU and RAM meters (2026-12-19; module tail, FF-H712): window.resource_usage reads the title-bar
# meters and ticks View > Show resource usage (view/main_window/resource_meters.py).
from foamflow.view.main_window.resource_meters import ResourceMetersMixin as _ResourceMetersMixin  # noqa: E402

WindowCommandHost.resource_usage = _ResourceMetersMixin.resource_usage

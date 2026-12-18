# -*- coding: utf-8 -*-
"""Switching the local API on, from ``foamflow/main.py``.

Two calls in ``main.py``:

* ``takeLaunchFlags(sys.argv)`` -- removes the ``--api*`` options from the
  argument list in place, so ``sys.argv[1]`` stays the project path exactly
  as before, wherever the options were written;
* ``startAfterWindow()`` -- in ``main.py``'s start coroutine, after the
  window has finished starting: starts the API when the launch asked for it
  or the setting is on. Before the window has started nothing is served
  (requests made before the catalogue is ready answer ``not_ready``).
  When the API is on it also forwards the workflow facade's case and run
  signals to the command layer's event publisher, once per process
  (``bridgeWorkflowEvents``), so ``case.*`` and ``run.*`` events reach the
  events socket. ``switch(True)`` does the same for an API switched on later.

Options::

    FoamFlow [project] [--api | --api-attach] [--api-port N]
             [--api-allow-root DIR]... [--api-discovery FILE]
             [--api-trust-pipe NAME] [--project-folder DIR]

``--api-port``, ``--api-allow-root`` and ``--api-discovery`` mean nothing
unless the API is on (by option or by setting). A malformed option is
logged and switches the API off for the launch; it never stops the window.

``--project-folder DIR`` names the project the window was opened for (a host
such as Erevnaa.AI passes it): new projects, Open and Save As start there,
the API may touch it, and ``/v1/health`` reports it as ``project_folder``
(``foamflow/coredb/project_folder.py``). It does not switch the API on.

``--api-trust-pipe NAME`` switches the API on for the launch, takes one
per-launch public key from the launching program over that pipe and trusts
that key alone; the endpoint and the pairing token go back over the pipe and
no discovery file is written (``trust_pipe.py``).

Who may hold a session: ``client_trust.py``. With the shipped (empty) list of
trusted keys and no per-launch key, every route but ``/v1/health`` is refused.

This module imports neither fastapi nor uvicorn. They are imported by
``LocalApi.start()`` only; when they are not installed the API reports why
and the window carries on.
"""
from __future__ import annotations

import asyncio
import atexit
import logging
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

logger = logging.getLogger(__name__)

ON_FLAGS = ('--api', '--api-attach')
PORT_FLAG = '--api-port'
ALLOW_ROOT_FLAG = '--api-allow-root'
DISCOVERY_FLAG = '--api-discovery'
TRUST_PIPE_FLAG = '--api-trust-pipe'
PROJECT_FOLDER_FLAG = '--project-folder'
_VALUE_FLAGS = (PORT_FLAG, ALLOW_ROOT_FLAG, DISCOVERY_FLAG, TRUST_PIPE_FLAG, PROJECT_FOLDER_FLAG)


@dataclass(frozen=True)
class LaunchRequest:
    """What the command line asked for."""
    on: bool = False
    port: int = 0
    allow_roots: tuple = ()
    discovery_file: Optional[Path] = None
    problem: str = ''
    trust_pipe: Optional[str] = None
    project_folder: Optional[Path] = None


def parse_flags(arguments: Sequence[str]) -> tuple:
    """``(LaunchRequest, rest)``: the ``--api*`` options taken out of
    ``arguments``; ``rest`` keeps every other argument in order."""
    rest, on, port, roots, discovery, problems, pipe, project = [], False, 0, [], None, [], None, None
    items = list(arguments)
    index = 0
    while index < len(items):
        item = items[index]
        name, equals, inline = item.partition('=')
        if item in ON_FLAGS:
            on = True
        elif name in _VALUE_FLAGS:
            if equals:
                value = inline
            elif index + 1 < len(items):
                index += 1
                value = items[index]
            else:
                value = ''
            if not value:
                problems.append(f'{name} needs a value')
            elif name == PORT_FLAG:
                if value.isdigit() and 0 <= int(value) <= 65535:
                    port = int(value)
                else:
                    problems.append(f'{name} {value!r} is not a port number')
            elif name == ALLOW_ROOT_FLAG:
                roots.append(Path(value).expanduser())
            elif name == TRUST_PIPE_FLAG:
                pipe = value
                on = True
            elif name == PROJECT_FOLDER_FLAG:
                project = Path(value).expanduser()
            else:
                discovery = Path(value).expanduser()
        else:
            rest.append(item)
        index += 1
    problem = '; '.join(problems)
    return LaunchRequest(on and not problem, port, tuple(roots), discovery, problem, pipe,
                         project_folder=project), rest


_request = LaunchRequest()
_current: Optional['LocalApi'] = None
_trust_pipe = None            # trust_pipe.TrustPipe, connected as soon as the options are read


def takeLaunchFlags(argv: list) -> LaunchRequest:
    """Take the ``--api*`` options out of ``argv`` (in place, the program name
    kept first) and remember them for ``startAfterWindow``. Never raises."""
    global _request
    try:
        request, rest = parse_flags(argv[1:])
        argv[1:] = rest
    except Exception:                                        # noqa: BLE001 - the window must start
        logger.warning('Local API options could not be read; the API stays off', exc_info=True)
        request = LaunchRequest(problem='unreadable options')
    if request.problem:
        logger.warning('Local API stays off: %s', request.problem)
    if request.project_folder is not None:
        from foamflow.coredb import project_folder
        project_folder.take(request.project_folder)
    _request = request
    if request.trust_pipe and not request.problem:
        _begin_trust_pipe(request.trust_pipe)
    return request


def _begin_trust_pipe(name: str):
    """Connect to the launching program's pipe now, while the window is built,
    so the key is there when the API starts."""
    global _trust_pipe
    try:
        from .trust_pipe import TrustPipe
        _trust_pipe = TrustPipe(name).begin()
    except Exception:                                        # noqa: BLE001 - the window must start
        logger.warning('Local API: the trust pipe could not be opened', exc_info=True)
        _trust_pipe = None
    return _trust_pipe


def launchRequest() -> LaunchRequest:
    return _request


def settingEnabled() -> bool:
    try:
        from foamflow.coredb.app_settings import AppSettings
        return AppSettings.getLocalApiEnabled()
    except Exception:                                        # noqa: BLE001
        return False


def wanted(request: Optional[LaunchRequest] = None) -> bool:
    request = request or _request
    if request.problem:
        return False
    return request.on or settingEnabled()


class LocalApi:
    """The window's local API: start, stop, state. Lives on the GUI thread."""

    def __init__(self, request: LaunchRequest, loop: Optional[asyncio.AbstractEventLoop] = None, *,
                 discovery_folder: Optional[Path] = None, extensions: tuple = (), session=None,
                 trust_pipe=None, idle_timeout: Optional[float] = None):
        self.request = request
        self.loop = loop
        self.discovery_folder = discovery_folder
        self.extensions = tuple(extensions)
        self.problem = ''
        self.ctx = None
        self._server = None
        self._discovery = None
        self._session = session                  # a callable answering the command session (tests, self-test)
        self._pipe = trust_pipe                  # trust_pipe.TrustPipe in --api-trust-pipe mode
        self.idle_timeout = idle_timeout         # session idle timeout, seconds (None: the default)
        self._listeners: list = []
        self._quit_connected = False
        self.stop_record: Optional[dict] = None

    # -- state for the window (status light, settings switch)
    @property
    def active(self) -> bool:
        return self._server is not None

    @property
    def ready(self) -> bool:
        return self.ctx is not None and self.ctx.ready.is_set()

    @property
    def endpoint(self) -> Optional[str]:
        return None if self._server is None else self._server.endpoint

    @property
    def port(self) -> Optional[int]:
        return None if self._server is None else self._server.port

    @property
    def pipe_mode(self) -> bool:
        """Started with ``--api-trust-pipe``: no discovery file."""
        return bool(self.request.trust_pipe)

    def client_counts(self) -> dict:
        """``{'sessions', 'sockets'}``: trusted sessions held, event sockets open."""
        ctx = self.ctx
        if ctx is None or self._server is None:
            return {'sessions': 0, 'sockets': 0}
        sessions = ctx.trust.session_count() if ctx.trust is not None else 0
        sockets = ctx.events.socket_count() if ctx.events is not None else 0
        return {'sessions': sessions, 'sockets': sockets}

    def disconnect_clients(self) -> int:
        """End every trusted session and close every event socket; the API
        keeps listening and a client must do the handshake again. Returns the
        number of sessions ended."""
        ctx = self.ctx
        if ctx is None:
            return 0
        ended = ctx.trust.drop_all() if ctx.trust is not None else 0
        if ctx.events is not None:
            ctx.events.close_all(reason='disconnected from the window')
        logger.info('Local API: %d client session(s) ended from the window', ended)
        self._changed()
        return ended

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """``listener()`` runs on the GUI thread whenever the API starts, gets
        ready or stops, and when the window disconnects its clients. Returns
        the unsubscribe function."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    def _changed(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:                                # noqa: BLE001
                logger.debug('local API listener failed', exc_info=True)

    # -- start / stop
    def start(self) -> bool:
        """On the GUI thread, after the window has started. False (and
        ``problem`` says why) when the API cannot start."""
        if self._server is not None:
            return True
        try:
            from . import server as server_module
            from .routes_v1 import ApiContext
        except ImportError as error:
            self.problem = f'the local API libraries are not installed ({error.name or error})'
            logger.warning('Local API not started: %s', self.problem); self._tell_pipe(self.problem)
            self._changed()
            return False
        from foamflow import build_info
        from .allow_roots import AllowRoots
        from .bridge import CommandRunner, GuiBridge
        from .discovery import Discovery

        trust = self._make_trust()
        if trust is None:
            self._changed()
            return False
        loop = self.loop or asyncio.get_event_loop()
        self.loop = loop
        from foamflow.coredb import project_folder
        info = {'version': build_info.version, 'build': build_info.build, 'commit': build_info.commit,
                'catalogue_hash': None, 'served_catalogue_hash': None, 'project_folder': project_folder.text(),
                'hosted': project_folder.hosted()}
        self.ctx = ApiContext(token=secrets.token_urlsafe(32), bridge=GuiBridge(loop),
                              runner=CommandRunner(AllowRoots(self.request.allow_roots + project_folder.roots()),
                                                   session=self._session),
                              info=info, trust=trust)
        try:
            srv = server_module.LocalApiServer(self.ctx, port=self.request.port,
                                               extensions=default_extensions() + self.extensions)
            srv.start()
        except Exception as error:                           # noqa: BLE001
            self.problem = str(error) or type(error).__name__
            logger.warning('Local API not started: %s', self.problem)
            self.ctx = None
            if self._pipe is not None:
                self._pipe.send_error(self.problem)
            self._changed()
            return False
        self._server = srv
        self.problem = ''
        if self.pipe_mode:
            self._discovery = None               # the endpoint and token go back over the pipe only
        else:
            self._discovery = Discovery(self.discovery_folder, explicit_file=self.request.discovery_file)
            self._discovery.clean_stale()
        self._connect_quit()
        logger.info('Local API listening on %s', srv.endpoint)
        loop.call_soon(self._become_ready)
        self._changed()
        return True

    def _make_trust(self):
        """The ``ClientTrust`` of this start: the per-launch key alone in
        trust-pipe mode, else the keys this build ships. None (and ``problem``)
        when the trust pipe gave no key or ``cryptography`` is missing."""
        try:
            import cryptography  # noqa: F401 - the handshake cannot verify without it
        except ImportError:
            self.problem = 'the local API libraries are not installed (cryptography)'
            logger.warning('Local API not started: %s', self.problem); self._tell_pipe(self.problem)
            return None
        from .client_trust import ClientTrust
        kw = {} if self.idle_timeout is None else {'idle_timeout': self.idle_timeout}
        if not self.pipe_mode:
            return ClientTrust.shipped(**kw)
        if self._pipe is None:
            early = _trust_pipe
            self._pipe = early if early is not None and early.name == self.request.trust_pipe \
                else _begin_trust_pipe(self.request.trust_pipe)
        key = self._pipe.public_key() if self._pipe is not None else None
        if key is None:
            self.problem = (self._pipe.problem if self._pipe is not None else '') or 'the trust pipe gave no key'
            logger.warning('Local API not started: %s', self.problem)
            if self._pipe is not None:
                self._pipe.send_error(self.problem)
            return None
        return ClientTrust.per_launch(key, **kw)

    def _become_ready(self) -> None:
        """Next turn of the GUI loop: compute the catalogue hash (builds the
        command registry), publish the discovery file, then accept commands."""
        if self._server is None or self.ctx is None:
            return
        try:
            self.ctx.info.update(self.ctx.runner.catalogue_hashes())     # T6-K4: + served_catalogue_hash
        except Exception:                                    # noqa: BLE001
            logger.warning('Local API: the command catalogue could not be built', exc_info=True)
        self.ctx.ready.set()
        if self._pipe is not None:
            self._pipe.announce_endpoint(port=self._server.port, token=self.ctx.token, info=self.ctx.info)
        elif self._discovery is not None:
            try:
                self._discovery.write(self._discovery.payload(port=self._server.port, token=self.ctx.token,
                                                              info=self.ctx.info))
            except OSError as error:
                logger.warning('Local API: the discovery file could not be written (%s)', type(error).__name__)
        logger.info('Local API ready')
        self._changed()

    def stop(self) -> Optional[dict]:
        """Stop serving, remove the discovery file. Safe to call twice."""
        srv, self._server = self._server, None
        if srv is None:
            return self.stop_record
        if self.ctx is not None:
            self.ctx.ready.clear()
            if self.ctx.events is not None:
                self.ctx.events.shutdown('the window is closing')   # sockets close before the server stops
            if self.ctx.trust is not None:
                self.ctx.trust.drop_all()          # sessions end with the API; a new start needs a new handshake
        if self._discovery is not None:
            self._discovery.remove()
        if self._pipe is not None and not self._pipe.answered:
            self._pipe.send_error('the local API stopped')
        self.stop_record = srv.stop()
        logger.info('Local API stopped in %s ms (graceful: %s)', self.stop_record.get('stop_ms'),
                    self.stop_record.get('graceful'))
        self._changed()
        return self.stop_record

    def _connect_quit(self) -> None:
        if self._quit_connected:
            return
        self._quit_connected = True
        atexit.register(self._at_exit)
        try:
            from PySide6.QtCore import QCoreApplication
            app = QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self.stop)
        except Exception:                                    # noqa: BLE001
            logger.debug('aboutToQuit not connected', exc_info=True)

    def _at_exit(self) -> None:
        """When the process ends without aboutToQuit: at least the files go."""
        if self._discovery is not None and self._server is not None:
            self._discovery.remove()


def default_extensions() -> tuple:
    """The routes every start adds to ``/v1``: the signed handshake, and the
    events socket and text reads when that module is present. Imported here,
    after the web libraries."""
    from . import handshake
    extensions = [handshake.extend]
    try:
        from . import events_ws
    except ImportError:
        events_ws = None
    if events_ws is not None:
        extensions.append(events_ws.extend)
    return tuple(extensions)


_event_links: Optional[list] = None       # [(signal, slot)] once the facade's signals are forwarded


def _window_facade():
    """The workflow facade the window made (``MainWindow.__init__`` makes it,
    before ``startAfterWindow`` runs); never made here, so a process without
    a window gets None."""
    from foamflow.commands import run_state
    return run_state.facade()


#: Answers the facade whose signals are forwarded (a test gives a stand-in).
facadeProvider: Callable[[], object] = _window_facade


def bridgeWorkflowEvents() -> bool:
    """Forward the workflow facade's ``case_loaded``, ``case_cleared``,
    ``run_state_changed`` and ``progress`` signals to the command layer's
    publisher (``commands.events.bridge_workflow_signals``). Once per process;
    on the GUI thread. True when the signals are (now or already) forwarded;
    False, without an error, when there is no facade yet. The facade does not
    depend on an open project (it exists from the window's start, with or
    without a case), so no project-open hook is needed; the next start path
    (``switch(True)``) tries again."""
    global _event_links
    if _event_links is not None:
        return True
    try:
        facade = facadeProvider()
        if facade is None:
            return False
        from foamflow.commands.events import bridge_workflow_signals
        _event_links = bridge_workflow_signals(facade)
    except Exception:                                        # noqa: BLE001 - the window carries on
        logger.warning('Local API: case and run events could not be forwarded', exc_info=True)
        return False
    return True


def current() -> Optional[LocalApi]:
    """The window's local API object, once ``startAfterWindow`` or ``switch``
    made one (None otherwise)."""
    return _current


def startAfterWindow() -> Optional[LocalApi]:
    """Called once from main.py's start coroutine after ``FoamFlowApp.start()``.
    Starts the API when the launch asked for it or the setting is on."""
    global _current
    if not wanted():
        return None
    try:
        _current = LocalApi(_request, asyncio.get_running_loop(), trust_pipe=_trust_pipe)
        _current.start()
    except Exception:                                        # noqa: BLE001 - the window carries on
        logger.warning('Local API could not start', exc_info=True)
    bridgeWorkflowEvents()
    return _current


def switch(on: bool) -> Optional[LocalApi]:
    """Start or stop the API in the running window (the Settings switch).
    Call on the GUI thread, with its event loop running."""
    global _current
    if on:
        if _current is None:
            _current = LocalApi(_request if not _request.problem else LaunchRequest(),
                                asyncio.get_event_loop())
        _current.start()
        bridgeWorkflowEvents()
    elif _current is not None:
        _current.stop()
    return _current


__all__ = ['LaunchRequest', 'LocalApi', 'parse_flags', 'takeLaunchFlags', 'launchRequest', 'settingEnabled',
           'wanted', 'startAfterWindow', 'switch', 'current', 'ON_FLAGS', 'PORT_FLAG', 'ALLOW_ROOT_FLAG',
           'DISCOVERY_FLAG', 'TRUST_PIPE_FLAG', 'PROJECT_FOLDER_FLAG', 'default_extensions', 'bridgeWorkflowEvents', 'facadeProvider']


def _tell_pipe(self, why: str) -> None:
    """In --api-trust-pipe mode, send the reason the API cannot start back over
    the pipe, so the launching client gets it at once instead of waiting for its
    timeout (local API review G-0 finding 2). At the module tail so register citations above
    keep their lines (FF-H712)."""
    if not self.pipe_mode:
        return
    pipe = self._pipe if self._pipe is not None else _trust_pipe
    if pipe is not None and getattr(pipe, 'name', None) == self.request.trust_pipe:
        try:
            pipe.send_error(why)
        except Exception:                                    # noqa: BLE001
            logger.debug('trust pipe error report failed', exc_info=True)


LocalApi._tell_pipe = _tell_pipe

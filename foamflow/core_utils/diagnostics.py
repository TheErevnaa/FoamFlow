#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Crash safety for the desktop app (GH S1: STB-05, STB-07, STB-22).

`install()` is the first thing `foamflow.main.main()` does. It sets up:

* `faulthandler` writing to `<settings dir>/logs/crash.log`, so a native
  VTK / OpenGL / Qt crash leaves a stack dump;
* an app-level rotating log `<settings dir>/logs/foamflow.log`, independent of
  any project;
* one handler behind `sys.excepthook`, `threading.excepthook`, the asyncio loop
  exception handler (`attach_loop`) and `qInstallMessageHandler`;
* VTK output routed into logging instead of an unread buffer.

Public API for other code: `report_exception(exc, context)` and `log_dir()`.
"""

import faulthandler
import logging
import platform
import re
import sys
import threading
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

LOG_FILE_NAME = 'foamflow.log'
CRASH_FILE_NAME = 'crash.log'
NOTICE_REPEAT_SECONDS = 30.0
MESSAGE_REPEAT_SECONDS = 60.0
_LOG_MAX_BYTES = 5 * 1024 * 1024
_LOG_BACKUPS = 5
_CRASH_MAX_BYTES = 1024 * 1024

_lock = threading.RLock()
_state = {
    'installed': False,
    'logDir': None,
    'crashFile': None,
    'fileHandler': None,
    'prevExcepthook': None,
    'prevThreadingExcepthook': None,
    'prevQtHandler': None,
    'qtHandlerInstalled': False,
    'faulthandlerWasEnabled': False,
    'vtkWindow': None,
    'bridge': None,
}
_lastNoticeAt = {}          # normalised exception text -> time.monotonic() of the last notice
_messageThrottle = {}       # (source, text) -> [first-seen monotonic time, suppressed count]


def log_dir() -> Path:
    """The folder holding foamflow.log and crash.log."""
    d = _state['logDir']
    if d is None:
        d = _defaultLogDir()
    return Path(d)


def install(logDir: Optional[Path] = None) -> Path:
    """Install the crash log, the app log and the exception hooks. Idempotent."""
    with _lock:
        if _state['installed']:
            return log_dir()

        d = Path(logDir) if logDir is not None else _defaultLogDir()
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning('Cannot create the log folder %s', d, exc_info=True)
        _state['logDir'] = d

        _installFaulthandler(d)
        _installFileLog(d)

        _state['prevExcepthook'] = sys.excepthook
        sys.excepthook = _excepthook
        _state['prevThreadingExcepthook'] = threading.excepthook
        threading.excepthook = _threadingExcepthook

        _installQtMessageHandler()
        _installVtkOutput()

        _state['installed'] = True

    logger.info('FoamFlow session start: pid %s, %s, Python %s; logs in %s',
                _pid(), platform.platform(), platform.python_version(), d)
    return d


def attach_loop(loop) -> None:
    """Route the asyncio loop's unhandled errors to the common handler. The loop keeps running."""
    loop.set_exception_handler(_loopExceptionHandler)


def report_exception(exc: BaseException, context: str = '') -> None:
    """Log `exc` with its traceback, send it to analytics off the GUI thread and show a notice.

    Safe to call from any thread. Never raises.
    """
    try:
        _handle(exc, context)
    except Exception:
        _lastResort('report_exception failed: ' + traceback.format_exc())


# ---------------------------------------------------------------- the handler

def _handle(exc: BaseException, context: str, analyticsProps: Optional[dict] = None) -> None:
    tbText = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    where = f' ({context})' if context else ''
    logger.critical('Unhandled exception%s', where, exc_info=(type(exc), exc, exc.__traceback__))

    props = {'source': context} if context else {}
    if analyticsProps:
        props.update(analyticsProps)
    _sendAnalytics(exc, props)

    summary = f'{type(exc).__name__}: {exc}'.strip()
    if not _noticeAllowed(summary):
        return
    _requestNotice(summary, _buildReport(summary, context, tbText))


def _excepthook(eType, eValue, eTraceback):
    if issubclass(eType, KeyboardInterrupt):
        sys.__excepthook__(eType, eValue, eTraceback)
        return
    if eValue is None:
        eValue = eType()
    if eValue.__traceback__ is None and eTraceback is not None:
        eValue = eValue.with_traceback(eTraceback)
    report_exception(eValue, 'unhandled')


def _threadingExcepthook(args):
    if args.exc_type is SystemExit:
        return
    exc = args.exc_value if args.exc_value is not None else args.exc_type()
    if exc.__traceback__ is None and args.exc_traceback is not None:
        exc = exc.with_traceback(args.exc_traceback)
    name = args.thread.name if args.thread is not None else '?'
    report_exception(exc, f'thread {name}')


def _loopExceptionHandler(loop, context):
    exc = context.get('exception')
    message = context.get('message', '')
    if exc is not None:
        report_exception(exc, f'event loop: {message}' if message else 'event loop')
        return
    details = ', '.join(f'{k}={v!r}' for k, v in context.items() if k != 'message')
    logger.error('Event loop error: %s %s', message, details)
    _sendAnalyticsEvent(message)


def _qtMessageHandler(mode, context, message):
    try:
        from PySide6.QtCore import QtMsgType
        level = {
            QtMsgType.QtDebugMsg: logging.DEBUG,
            QtMsgType.QtInfoMsg: logging.INFO,
            QtMsgType.QtWarningMsg: logging.WARNING,
            QtMsgType.QtCriticalMsg: logging.ERROR,
            QtMsgType.QtFatalMsg: logging.CRITICAL,
        }.get(mode, logging.WARNING)
        _logThrottled(logging.getLogger('qt'), level, 'qt', str(message))
    except Exception:
        # a Qt message handler must never raise back into Qt
        _lastResort('Qt message handler failed: ' + traceback.format_exc())


def _vtkObserver(level):
    def observer(obj, event, text):
        try:
            _logThrottled(logging.getLogger('vtk'), level, 'vtk', str(text).strip())
        except Exception:
            # never raise back into VTK's C++ caller
            _lastResort('VTK output observer failed: ' + traceback.format_exc())
    return observer


def _lastResort(text: str) -> None:
    """Write to the original stderr when logging itself cannot be used."""
    stream = sys.__stderr__
    if stream is None:
        return
    try:
        print(text, file=stream)
    except (OSError, ValueError):
        return


# ---------------------------------------------------------------- rate limits

def _normalise(text: str) -> str:
    return re.sub(r'0x[0-9a-fA-F]+', '0x?', text)


def _noticeAllowed(summary: str) -> bool:
    key = _normalise(summary)
    now = time.monotonic()
    with _lock:
        last = _lastNoticeAt.get(key)
        if last is not None and now - last < NOTICE_REPEAT_SECONDS:
            return False
        _lastNoticeAt[key] = now
    return True


def _logThrottled(log: logging.Logger, level: int, source: str, text: str) -> None:
    """Log `text` once per MESSAGE_REPEAT_SECONDS; repeats are counted, not written."""
    if not text or not log.isEnabledFor(level):
        return
    key = (source, _normalise(text))
    now = time.monotonic()
    with _lock:
        entry = _messageThrottle.get(key)
        if entry is not None and now - entry[0] < MESSAGE_REPEAT_SECONDS:
            entry[1] += 1
            return
        suppressed = entry[1] if entry is not None else 0
        _messageThrottle[key] = [now, 0]
        if len(_messageThrottle) > 2000:
            _messageThrottle.clear()
    if suppressed:
        log.log(level, '%s (repeated %d more times)', text, suppressed)
    else:
        log.log(level, '%s', text)


# ---------------------------------------------------------------- notice

def _buildReport(summary: str, context: str, tbText: str) -> str:
    version = '?'
    try:
        from app_properties import flowAppProperties
        version = flowAppProperties.version
    except Exception:
        logger.debug('app version unavailable for the report', exc_info=True)
    qtVersion = '?'
    try:
        import PySide6
        qtVersion = PySide6.__version__
    except Exception:
        logger.debug('PySide6 version unavailable for the report', exc_info=True)
    return (f'FoamFlow {version}\n'
            f'OS: {platform.platform()}\n'
            f'Python: {platform.python_version()}, PySide6: {qtVersion}\n'
            f'Time: {time.strftime("%Y-%m-%d %H:%M:%S")}\n'
            f'Context: {context or "-"}\n'
            f'Error: {summary}\n\n'
            f'{tbText}')


def _requestNotice(summary: str, report: str) -> None:
    """Show the notice on the GUI thread. Without a QApplication there is nothing to show."""
    try:
        from PySide6.QtCore import QCoreApplication
    except Exception:
        return
    qapp = QCoreApplication.instance()
    if qapp is None:
        return
    if threading.current_thread() is threading.main_thread():
        _showNotice(summary, report)
        return
    bridge = _state['bridge']
    if bridge is not None:
        bridge.request.emit(summary, report)


def _showNotice(summary: str, report: str) -> None:
    try:
        from foamflow.view.widgets.error_notice import showErrorNotice
        showErrorNotice(summary, report, log_dir())
    except Exception:
        logger.error('Cannot show the error notice', exc_info=True)


def _makeBridge():
    """A QObject on the main thread, so other threads can queue a notice onto it."""
    try:
        from PySide6.QtCore import QObject, Signal

        class _NoticeBridge(QObject):
            request = Signal(str, str)

        bridge = _NoticeBridge()
        bridge.request.connect(lambda s, r: _showNotice(s, r))
        return bridge
    except Exception:
        logger.warning('Error notices from worker threads are disabled', exc_info=True)
        return None


# ---------------------------------------------------------------- analytics

def _sendAnalytics(exc: BaseException, props: dict) -> None:
    """Analytics flushes synchronously; never let it block or raise on the caller."""
    def run():
        try:
            from analytics import Analytics
            Analytics().captureException(exc, props)
        except Exception:
            logger.debug('analytics exception capture failed', exc_info=True)

    _startDaemon(run)


def _sendAnalyticsEvent(message: str) -> None:
    def run():
        try:
            from analytics import Analytics
            from analytics.events import EVENT_LOOP_ERROR
            Analytics().capture(EVENT_LOOP_ERROR, {'message': message})
        except Exception:
            logger.debug('analytics event capture failed', exc_info=True)

    _startDaemon(run)


def _startDaemon(target) -> None:
    try:
        threading.Thread(target=target, name='foamflow-crash-report', daemon=True).start()
    except Exception:
        logger.debug('cannot start the crash-report thread', exc_info=True)


# ---------------------------------------------------------------- installers

def _defaultLogDir() -> Path:
    """`<settings dir>/logs`, the per-user folder AppSettings already uses (~/.FoamFlow)."""
    try:
        from foamflow.coredb.app_settings import AppSettings
        if AppSettings._settingsPath is None:
            from app_properties import flowAppProperties
            # setup() also runs the legacy-folder migration, which must happen before
            # anything creates the settings folder.
            AppSettings.setup(flowAppProperties.name)
        return AppSettings.settingsPath() / 'logs'
    except Exception:
        logger.warning('Settings folder unavailable; logging to the default folder', exc_info=True)
        return Path.home() / '.FoamFlow' / 'logs'


def _installFaulthandler(d: Path) -> None:
    _state['faulthandlerWasEnabled'] = faulthandler.is_enabled()
    path = d / CRASH_FILE_NAME
    try:
        if path.exists() and path.stat().st_size > _CRASH_MAX_BYTES:
            path.replace(path.with_name(CRASH_FILE_NAME + '.1'))
        f = open(path, 'a', encoding='utf-8')
        faulthandler.enable(file=f, all_threads=True)
        _state['crashFile'] = f
    except Exception:
        logger.warning('Cannot write %s; native crashes will not be recorded', path, exc_info=True)


def _installFileLog(d: Path) -> None:
    try:
        handler = RotatingFileHandler(d / LOG_FILE_NAME, maxBytes=_LOG_MAX_BYTES,
                                      backupCount=_LOG_BACKUPS, encoding='utf-8', delay=True)
        handler.setFormatter(logging.Formatter(
            '%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s'))
        handler.setLevel(logging.INFO)
        logging.getLogger().addHandler(handler)
        _state['fileHandler'] = handler
    except Exception:
        logger.warning('Cannot open the app log in %s', d, exc_info=True)


def _installQtMessageHandler() -> None:
    try:
        from PySide6.QtCore import qInstallMessageHandler
        _state['prevQtHandler'] = qInstallMessageHandler(_qtMessageHandler)
        _state['qtHandlerInstalled'] = True
        _state['bridge'] = _makeBridge()
    except Exception:
        logger.warning('Qt messages are not routed to the log', exc_info=True)


def _installVtkOutput() -> None:
    """Replace VTK's output window with one that writes nothing itself and forwards to logging."""
    try:
        from vtkmodules.util.misc import calldata_type
        from vtkmodules.vtkCommonCore import VTK_STRING, vtkCommand, vtkOutputWindow

        window = vtkOutputWindow()
        window.SetDisplayModeToNever()
        for event, level in ((vtkCommand.ErrorEvent, logging.ERROR),
                             (vtkCommand.WarningEvent, logging.WARNING),
                             (vtkCommand.TextEvent, logging.INFO)):
            window.AddObserver(event, calldata_type(VTK_STRING)(_vtkObserver(level)))
        vtkOutputWindow.SetInstance(window)
        _state['vtkWindow'] = window
    except Exception:
        logger.warning('VTK messages are not routed to the log', exc_info=True)


def _pid() -> int:
    import os
    return os.getpid()


def _uninstall() -> None:
    """Undo install(). For tests only."""
    with _lock:
        if not _state['installed']:
            return
        sys.excepthook = _state['prevExcepthook'] or sys.__excepthook__
        threading.excepthook = _state['prevThreadingExcepthook'] or threading.__excepthook__
        if _state['qtHandlerInstalled']:
            try:
                from PySide6.QtCore import qInstallMessageHandler
                qInstallMessageHandler(_state['prevQtHandler'])
            except Exception:
                logger.debug('cannot restore the Qt message handler', exc_info=True)
        handler = _state['fileHandler']
        if handler is not None:
            logging.getLogger().removeHandler(handler)
            handler.close()
        faulthandler.disable()
        f = _state['crashFile']
        if f is not None:
            f.close()
        if _state['faulthandlerWasEnabled'] and sys.__stderr__ is not None:
            faulthandler.enable(file=sys.__stderr__, all_threads=True)
        _state.update(installed=False, logDir=None, crashFile=None, fileHandler=None,
                      prevExcepthook=None, prevThreadingExcepthook=None, prevQtHandler=None,
                      qtHandlerInstalled=False, vtkWindow=None, bridge=None)
        _lastNoticeAt.clear()
        _messageThrottle.clear()

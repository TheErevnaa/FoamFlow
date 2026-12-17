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
* VTK output routed into logging instead of an unread buffer: VTK writes it,
  from any thread, to a C++ sink that runs no Python (FF-1114A); the GUI thread
  drains the sink into the 'vtk' logger (`drain_vtk_output`).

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
    """Route the asyncio loop's unhandled errors to the common handler. The loop keeps running.

    Also starts the GUI-thread drain of VTK's output (FF-1114A)."""
    loop.set_exception_handler(_loopExceptionHandler)
    _startVtkDrainTimer(loop)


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


# FF-1114A (linked to FF-0988): no Python code may run on a VTK SMP pool thread.
# main.py runs vtkSMPTools on the STDThread backend.  The VTK Python wrappers keep the GIL
# across a call such as Update(), and the caller then waits for the pool in
# vtkSMPThreadPool::Proxy::Join.  A pool thread that reaches Python (a vtkPythonCommand:
# a Python observer) waits for that GIL forever, and so does the GUI thread.  The output
# window used to be such a Python observer (Error/Warning/Text events): vtkPolyhedron::Contour
# under vtkPlaneCutter (a plane contour on a snappyHexMesh mesh) warned from every pool thread.
#
# VTK's output now goes only to C++:
# * the output window is a plain vtkOutputWindow, display mode never, with no observers;
# * every vtkErrorMacro / vtkWarningMacro / vtkGenericWarningMacro / text also goes through
#   vtkLogger::Log (vtkOutputWindow.cxx), and vtkLogger writes it to a file sink.  vtkLogger
#   (loguru) serialises its sinks with a mutex and flushes each message, so concurrent pool
#   threads are safe.  (vtkStringOutputWindow is not: it appends to an ostringstream without a
#   lock, and vtkOutputWindow::DisplayText takes no lock either.)
# * `drain_vtk_output()` reads what was appended since the last drain and logs it to the
#   'vtk' logger, with the old text ("ERROR: In <file>, line <n>\n<message>") and levels
#   (error -> ERROR, warning -> WARNING, text -> INFO).  It runs on the GUI thread: from a
#   timer (VTK_DRAIN_MS, started by attach_loop) and at the end of every vtk_run_in_thread job.
VTK_DRAIN_MS = 500
_VTK_SINK_ROTATE_BYTES = 32 * 1024 * 1024
_VTK_SINK_PREFIX = 'vtk_output.'
_VTK_SINK_MAX_AGE_S = 7 * 24 * 3600
_vtkDrainLock = threading.Lock()
_vtkSink = {'path': None, 'offset': 0, 'lastLevel': logging.INFO, 'timer': None}
_VTK_RECORD = re.compile(
    # loguru preamble; a long file name is cut and then touches the thread field (no space)
    r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \(\s*[\d.]+s\) \[[^\]]*\]\s*'
    r'(?P<file>\S+):(?P<line>\d+)\s+(?P<v>[A-Z]+|\d+)\|\s?(?P<msg>.*)$')
_VTK_LEVELS = {'FATL': (logging.ERROR, 'ERROR'), 'ERR': (logging.ERROR, 'ERROR'),
               'WARN': (logging.WARNING, 'Warning')}


def _installVtkOutput() -> None:
    """VTK's output window writes nothing and calls no Python; vtkLogger keeps the text (FF-1114A)."""
    try:
        from vtkmodules.vtkCommonCore import vtkOutputWindow

        window = vtkOutputWindow()
        window.SetDisplayModeToNever()
        vtkOutputWindow.SetInstance(window)
        _state['vtkWindow'] = window
        _openVtkSink()
    except Exception:
        logger.warning('VTK messages are not routed to the log', exc_info=True)
    try:
        from foamflow_core import vtk_threads
        vtk_threads.addJobEndHook(drain_vtk_output)
    except Exception:
        logger.debug('VTK jobs do not drain the VTK output', exc_info=True)


def _vtkSinkDir() -> Path:
    d = _state['logDir']
    if d is None or not Path(d).is_dir():
        import tempfile
        d = tempfile.gettempdir()
    return Path(d)


def _nativePath(path: Path) -> str:
    """loguru opens the sink with fopen (the ANSI code page on Windows): use the short name
    of a folder whose path is not ASCII."""
    text = str(path)
    if sys.platform != 'win32' or text.isascii():
        return text
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(str(path.parent), buf, len(buf)):
            return str(Path(buf.value) / path.name)
    except Exception:
        logger.debug('no short path for %s', path, exc_info=True)
    return text


def _removeStaleVtkSinks(d: Path) -> None:
    now = time.time()
    for old in d.glob(_VTK_SINK_PREFIX + '*.log'):
        try:
            if now - old.stat().st_mtime > _VTK_SINK_MAX_AGE_S:
                old.unlink()
        except OSError:
            pass        # another FoamFlow still writes it


def _openVtkSink() -> None:
    import os
    from vtkmodules.vtkCommonCore import vtkLogger

    d = _vtkSinkDir()
    _removeStaleVtkSinks(d)
    path = d / f'{_VTK_SINK_PREFIX}{os.getpid()}.log'
    native = _nativePath(path)
    vtkLogger.LogToFile(native, vtkLogger.TRUNCATE, vtkLogger.VERBOSITY_INFO)
    if not path.exists():
        raise OSError(f'vtkLogger could not open {native}')
    with _vtkDrainLock:
        _vtkSink.update(path=path, native=native, offset=0, lastLevel=logging.INFO)
    if not _vtkSink.get('atexit'):
        import atexit
        atexit.register(_closeVtkSink)      # last drain, then the per-process file goes
        _vtkSink['atexit'] = True


def _closeVtkSink() -> None:
    drain_vtk_output()
    with _vtkDrainLock:
        path, native = _vtkSink['path'], _vtkSink.get('native')
        _vtkSink.update(path=None, offset=0)
    if path is None:
        return
    try:
        from vtkmodules.vtkCommonCore import vtkLogger
        vtkLogger.EndLogToFile(native)
        path.unlink()
    except Exception:
        logger.debug('cannot close the VTK output sink %s', path, exc_info=True)


def _parseVtkRecords(text: str) -> list:
    """loguru file lines -> [(level, message)]; a line without a preamble continues the record."""
    records = []
    for line in text.splitlines():
        m = _VTK_RECORD.match(line)
        if m is None:
            if records:
                records[-1][1].append(line)
            elif line.strip() and not line.startswith(('File verbosity level', 'date ')):
                records.append([_vtkSink['lastLevel'], [line], None])
            continue
        if m.group('file').startswith('loguru.'):
            records.append(None)        # loguru's own lines; continuation lines stay with them
            continue
        level, label = _VTK_LEVELS.get(m.group('v'), (logging.INFO, None))
        head = f"{label}: In {m.group('file')}, line {m.group('line')}" if label else None
        records.append([level, [m.group('msg')], head])
    out = []
    for rec in records:
        if rec is None:
            continue
        level, lines, head = rec
        body = '\n'.join(lines).strip()
        if body:
            out.append((level, f'{head}\n{body}' if head else body))
            _vtkSink['lastLevel'] = level
    return out


def drain_vtk_output() -> int:
    """Log what VTK wrote since the last drain to the 'vtk' logger; returns the record count.

    Call from Python threads only (the GUI thread in the app): never from a VTK SMP pool
    thread, where no Python runs (FF-1114A). Never raises."""
    try:
        with _vtkDrainLock:
            path = _vtkSink['path']
            if path is None:
                return 0
            try:
                with open(path, 'rb') as f:
                    f.seek(_vtkSink['offset'])
                    data = f.read()
            except OSError:
                return 0
            cut = data.rfind(b'\n')
            if cut < 0:
                return 0                # nothing complete yet
            _vtkSink['offset'] += cut + 1
            records = _parseVtkRecords(data[:cut + 1].decode('utf-8', 'replace'))
            rotate = _vtkSink['offset'] > _VTK_SINK_ROTATE_BYTES
        vtkLog = logging.getLogger('vtk')
        for level, text in records:
            _logThrottled(vtkLog, level, 'vtk', text)
        if rotate:
            _rotateVtkSink()
        return len(records)
    except Exception:
        _lastResort('VTK output drain failed: ' + traceback.format_exc())
        return 0


def _rotateVtkSink() -> None:
    """Start the sink again when it has grown, only while no VTK job runs."""
    try:
        from foamflow_core import vtk_threads
        if vtk_threads.isRenderingHold():
            return
        _closeVtkSink()
        _openVtkSink()
    except Exception:
        logger.warning('cannot restart the VTK output sink', exc_info=True)


def _startVtkDrainTimer(loop=None) -> None:
    """Drain the VTK sink every VTK_DRAIN_MS on the GUI thread (a QTimer; the loop otherwise)."""
    if _vtkSink.get('timer') is not None:
        return
    try:
        from PySide6.QtCore import QCoreApplication, QTimer
        app = QCoreApplication.instance()
        if app is not None and app.thread().isCurrentThread():
            timer = QTimer(app)
            timer.setObjectName('foamflow-vtk-output-drain')
            timer.setInterval(VTK_DRAIN_MS)
            timer.timeout.connect(drain_vtk_output)
            timer.start()
            _vtkSink['timer'] = timer
            return
    except Exception:
        logger.debug('no Qt timer for the VTK output drain', exc_info=True)
    if loop is None:
        return

    def tick():
        drain_vtk_output()
        _vtkSink['timer'] = loop.call_later(VTK_DRAIN_MS / 1000.0, tick)
    _vtkSink['timer'] = loop.call_later(VTK_DRAIN_MS / 1000.0, tick)


def _stopVtkDrainTimer() -> None:
    timer, _vtkSink['timer'] = _vtkSink.get('timer'), None
    if timer is None:
        return
    try:
        if hasattr(timer, 'cancel'):
            timer.cancel()
        else:
            timer.stop()
            timer.deleteLater()
    except Exception:
        logger.debug('cannot stop the VTK output drain timer', exc_info=True)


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
        _stopVtkDrainTimer()
        _closeVtkSink()
        try:
            from foamflow_core import vtk_threads
            vtk_threads.removeJobEndHook(drain_vtk_output)
        except Exception:
            logger.debug('cannot remove the VTK job-end drain', exc_info=True)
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

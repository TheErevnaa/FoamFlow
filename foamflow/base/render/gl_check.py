# -*- coding: utf-8 -*-
"""OpenGL capability check and software-rendering switch (GH S12, STB-21).

Qt-free.  The Qt layer (``widgets/rendering/rendering_widget.py``) shows the
message; this module probes, classifies and logs.

The 3D view (VTK 9.5) needs OpenGL 3.2 or newer.  Remote desktop sessions and
virtual machines often offer only the Windows "GDI Generic" OpenGL 1.1 or the
"Microsoft Basic Render Driver", and the view then stays blank or crashes.

Software rendering (verified on Windows with VTK 9.5.2 and PySide6 6.9.2):
set the environment variable ``FOAMFLOW_SOFTWARE_OPENGL=1`` before starting
FoamFlow.  :func:`applySoftwareOpenGLIfRequested` then loads the Mesa llvmpipe
OpenGL library that ships with Qt (``PySide6/opengl32sw.dll``) as
``opengl32.dll`` before VTK loads the system one; the 3D view reports
"llvmpipe", OpenGL 3.3.  It must run before anything imports
``vtkmodules.vtkRenderingOpenGL2`` (the first lines of ``foamflow/main.py``);
called later it logs that it was too late and does nothing.

VTK's own alternative, ``VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow``,
needs an ``osmesa.dll`` on PATH (not shipped; VTK names mesa-dist-win); without
it the process crashes, so FoamFlow does not use it.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

MIN_GL_VERSION = (3, 2)
SOFTWARE_GL_ENV = 'FOAMFLOW_SOFTWARE_OPENGL'

STATUS_OK = 'ok'
STATUS_SOFTWARE = 'software'      # works, but drawn by the CPU: slow
STATUS_TOO_OLD = 'too_old'        # below MIN_GL_VERSION: VTK cannot draw
STATUS_UNUSABLE = 'unusable'      # no OpenGL context at all

_SOFTWARE_MARKERS = ('gdi generic', 'microsoft basic render', 'llvmpipe', 'softpipe',
                     'swrast', 'software rasterizer', 'swiftshader', 'lavapipe')
_VIRTUAL_MARKERS = ('svga3d', 'vmware svga', 'virtualbox', 'virgl', 'parallels',
                    'microsoft remote', 'citrix')

_state = {'result': None, 'softwareDll': None, 'softwareHandle': None}


@dataclass(frozen=True)
class GLInfo:
    status: str
    vendor: str = ''
    renderer: str = ''
    version: str = ''
    versionTuple: Optional[Tuple[int, int]] = None
    virtual: bool = False
    detail: str = ''

    @property
    def usable(self) -> bool:
        return self.status in (STATUS_OK, STATUS_SOFTWARE)

    @property
    def software(self) -> bool:
        return self.status == STATUS_SOFTWARE

    def summary(self) -> str:
        return (f'OpenGL {self.version or "unknown"}; renderer {self.renderer or "unknown"}; '
                f'vendor {self.vendor or "unknown"}; status {self.status}'
                + (' (virtual machine or remote session)' if self.virtual else '')
                + (f'; {self.detail}' if self.detail else ''))

    def userMessage(self) -> str:
        """Plain-language text for the user, or '' when nothing needs saying."""
        if self.usable:
            return ''
        if self.status == STATUS_TOO_OLD:
            first = (f'The 3D view needs OpenGL {MIN_GL_VERSION[0]}.{MIN_GL_VERSION[1]} or newer. '
                     f'This computer offers OpenGL {self.version or "unknown"}'
                     f' ({self.renderer or "unknown renderer"}).')
        else:
            first = 'FoamFlow could not start OpenGL, so the 3D view cannot be drawn.'
        return (first + '\n\nWhat to do:\n'
                '- Install the latest graphics driver for this computer.\n'
                '- On remote desktop or a virtual machine, enable 3D acceleration if you can.\n'
                f'- Or start FoamFlow with the environment variable {SOFTWARE_GL_ENV}=1 to draw '
                'the 3D view in software. This works everywhere but is slower.\n\n'
                'Setup, solver runs and reports still work without the 3D view.')


# ---------------------------------------------------------------------- #
# classification (pure)
# ---------------------------------------------------------------------- #
def parseVersion(text: str) -> Optional[Tuple[int, int]]:
    m = re.search(r'(\d+)\.(\d+)', text or '')
    return (int(m.group(1)), int(m.group(2))) if m else None


def parseCapabilities(text: str) -> Tuple[str, str, str]:
    """(vendor, renderer, version) from ``vtkRenderWindow.ReportCapabilities()``."""
    found = {}
    for line in (text or '').splitlines():
        m = re.match(r'\s*OpenGL (vendor|renderer|version) string:\s*(.*)$', line)
        if m:
            found[m.group(1)] = m.group(2).strip()
    return found.get('vendor', ''), found.get('renderer', ''), found.get('version', '')


def classify(vendor: str, renderer: str, version: str, platform: str = sys.platform) -> GLInfo:
    vendor, renderer, version = (vendor or '').strip(), (renderer or '').strip(), (version or '').strip()
    low = f'{vendor} {renderer} {version}'.lower()
    virtual = any(m in low for m in _VIRTUAL_MARKERS)
    versionTuple = parseVersion(version)
    if not renderer and not version:
        return GLInfo(STATUS_UNUSABLE, vendor, renderer, version, None, virtual,
                      'no OpenGL context')
    if versionTuple is None or versionTuple < MIN_GL_VERSION or 'opengl es' in low:
        return GLInfo(STATUS_TOO_OLD, vendor, renderer, version, versionTuple, virtual)
    software = any(m in low for m in _SOFTWARE_MARKERS)
    # On Windows a Mesa OpenGL is a software build (llvmpipe and friends).
    if not software and platform == 'win32' and 'mesa' in low and 'd3d12' not in low:
        software = True
    status = STATUS_SOFTWARE if software else STATUS_OK
    return GLInfo(status, vendor, renderer, version, versionTuple, virtual)


def classifyCapabilities(text: str, platform: str = sys.platform) -> GLInfo:
    return classify(*parseCapabilities(text), platform=platform)


# ---------------------------------------------------------------------- #
# probes (need VTK)
# ---------------------------------------------------------------------- #
def lastResult() -> Optional[GLInfo]:
    return _state['result']


def checkRenderWindow(renderWindow) -> GLInfo:
    """Classify the context of an initialised render window and log it once."""
    if _state['result'] is not None:
        return _state['result']
    try:
        text = renderWindow.ReportCapabilities() or ''
    except Exception:
        logger.warning('OpenGL capability report failed', exc_info=True)
        text = ''
    return _record(classifyCapabilities(text))


def probeOpenGL() -> GLInfo:
    """Start-up check on a small off-screen window.  Logs the result once."""
    if _state['result'] is not None:
        return _state['result']
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401  (registers the OpenGL window)
    from vtkmodules.vtkRenderingCore import vtkRenderWindow

    window = vtkRenderWindow()
    try:
        window.SetOffScreenRendering(1)
        window.SetSize(8, 8)
        supports = getattr(window, 'SupportsOpenGL', None)
        if supports is not None and not supports():
            return _record(GLInfo(STATUS_UNUSABLE, detail=f'VTK found no OpenGL '
                                  f'{MIN_GL_VERSION[0]}.{MIN_GL_VERSION[1]} context'))
        window.Render()
        return _record(classifyCapabilities(window.ReportCapabilities() or ''))
    except Exception as exc:
        logger.warning('OpenGL start-up probe failed', exc_info=True)
        return _record(GLInfo(STATUS_UNUSABLE, detail=f'probe failed: {exc}'))
    finally:
        try:
            window.Finalize()
        except Exception:
            logger.debug('probe window finalize failed', exc_info=True)


def _record(info: GLInfo) -> GLInfo:
    _state['result'] = info
    if info.status == STATUS_OK:
        logger.info('OpenGL check: %s', info.summary())
    elif info.status == STATUS_SOFTWARE:
        logger.warning('OpenGL check: %s. The 3D view is drawn in software and will be slow.',
                       info.summary())
    else:
        logger.error('OpenGL check: %s. The 3D view cannot be drawn.', info.summary())
    return info


def _resetForTests() -> None:
    _state['result'] = None


# ---------------------------------------------------------------------- #
# software rendering switch
# ---------------------------------------------------------------------- #
def softwareOpenGLRequested(environ=None) -> bool:
    value = (environ if environ is not None else os.environ).get(SOFTWARE_GL_ENV, '')
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def _loadedOpenGLPath() -> Optional[str]:
    import ctypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetModuleHandleW.restype = ctypes.c_void_p
    handle = kernel.GetModuleHandleW('opengl32.dll')
    if not handle:
        return None
    buf = ctypes.create_unicode_buffer(1024)
    kernel.GetModuleFileNameW(ctypes.c_void_p(handle), buf, 1024)
    return buf.value


def _qtSoftwareOpenGL() -> Optional[Path]:
    try:
        import importlib.util
        spec = importlib.util.find_spec('PySide6')
    except (ImportError, ValueError):
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    candidate = Path(list(spec.submodule_search_locations)[0]) / 'opengl32sw.dll'
    return candidate if candidate.is_file() else None


def _softwareDir() -> Path:
    base = os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()
    return Path(base) / 'FoamFlow' / 'software_opengl'


def applySoftwareOpenGLIfRequested(environ=None) -> Optional[str]:
    """Switch the 3D view to software OpenGL when ``FOAMFLOW_SOFTWARE_OPENGL`` is set.

    Returns the OpenGL library now in use, or None when nothing was changed.
    """
    if not softwareOpenGLRequested(environ):
        return None
    if _state['softwareDll'] is not None:
        return _state['softwareDll']
    if sys.platform != 'win32':
        # Mesa's documented switch on Linux.
        os.environ.setdefault('LIBGL_ALWAYS_SOFTWARE', '1')
        logger.info('Software OpenGL requested: LIBGL_ALWAYS_SOFTWARE=1')
        _state['softwareDll'] = 'LIBGL_ALWAYS_SOFTWARE'
        return _state['softwareDll']

    loaded = _loadedOpenGLPath()
    if loaded is not None:
        logger.warning('Software OpenGL requested, but %s is already loaded; call '
                       'applySoftwareOpenGLIfRequested() before VTK is imported.', loaded)
        return None
    source = _qtSoftwareOpenGL()
    if source is None:
        logger.warning('Software OpenGL requested, but PySide6/opengl32sw.dll was not found.')
        return None
    target = _softwareDir() / 'opengl32.dll'
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.stat().st_size != source.stat().st_size:
            shutil.copy2(source, target)
        import ctypes
        # Loaded by full path, the module is registered as opengl32.dll, so VTK's
        # later import of opengl32.dll binds to it instead of the system one.
        _state['softwareHandle'] = ctypes.WinDLL(str(target))
        _state['softwareDll'] = str(target)
    except OSError:
        logger.warning('Software OpenGL could not be enabled from %s', source, exc_info=True)
        return None
    logger.info('Software OpenGL enabled: %s (from %s)', target, source)
    return _state['softwareDll']


# ---------------------------------------------------------------------- #
# A5-06: start-up gate, a viewport probe in a CHILD process
# ---------------------------------------------------------------------- #
# With no usable OpenGL pixel format VTK can die with a native access violation
# while the first viewport is built (reproduced under QT_QPA_PLATFORM=offscreen:
# "failed to get valid pixel format", then exit 0xC0000005). Python cannot catch
# that, so the in-process probe above never gets to explain it. The gate runs a
# representative viewport build in a child process (the child script belongs to
# the Qt layer, foamflow/main.py; this module stays Qt-free), so a crash or a
# hang costs the child, not FoamFlow, and the launcher can explain it and exit.
#
# Cost: the child is started before QApplication and collected just before the
# main window is built, so it runs while settings, materials and the theme load.
# A passing result is cached for the login session (same boot, Windows session,
# remote state, interpreter, platform and software-OpenGL switch) and the next
# start reads one small file instead. FOAMFLOW_SKIP_GL_GATE=1 skips the gate.
# A probe that cannot run at all (no interpreter, an import error, a Python
# exception) never blocks: the start-up carries on to the in-process check.
GATE_SKIP_ENV = 'FOAMFLOW_SKIP_GL_GATE'
GATE_TIMEOUT_ENV = 'FOAMFLOW_GL_GATE_TIMEOUT'
GATE_DEFAULT_TIMEOUT = 30.0
GATE_MARK = 'FOAMFLOW_GL_PROBE '
GATE_CACHE_VERSION = 1

GATE_PASS = 'pass'                  # the child built the viewport and reported
GATE_CACHED = 'cached'              # an earlier pass in this session
GATE_CRASHED = 'crashed'            # the child died natively: FoamFlow would too
GATE_HUNG = 'hung'                  # the child did not finish within the timeout
GATE_INCONCLUSIVE = 'inconclusive'  # the probe could not run: do not block
GATE_SKIPPED = 'skipped'

_gateState = {'gate': None, 'atexit': False}


@dataclass(frozen=True)
class GateResult:
    outcome: str
    info: Optional[GLInfo] = None
    detail: str = ''
    seconds: float = 0.0
    stage: str = ''
    returncode: Optional[int] = None

    @property
    def blocking(self) -> bool:
        return self.outcome in (GATE_CRASHED, GATE_HUNG)

    def summary(self) -> str:
        parts = [f'viewport gate {self.outcome}']
        if self.info is not None:
            parts.append(self.info.summary())
        if self.stage:
            parts.append(f'last stage {self.stage}')
        if self.returncode is not None:
            parts.append(f'exit {_exitText(self.returncode)}')
        if self.detail:
            parts.append(self.detail)
        parts.append(f'{self.seconds:.2f} s')
        return '; '.join(parts)

    def userMessage(self) -> str:
        """Plain-language text for a blocking outcome, or ''."""
        if self.outcome == GATE_CRASHED:
            where = ('while creating the OpenGL context' if self.stage in ('', 'context')
                     else 'while drawing the first frame')
            first = (f'FoamFlow tested its 3D view in a separate process, and that process crashed '
                     f'{where} ({_exitText(self.returncode)}). FoamFlow would crash the same way, '
                     'so it stops here.')
        elif self.outcome == GATE_HUNG:
            first = (f'FoamFlow tested its 3D view in a separate process, and that process did not '
                     f'finish within {self.seconds:.0f} seconds. The graphics driver may be hanging.')
        else:
            return ''
        return (first + '\n\nWhat to do:\n'
                '- Install the latest graphics driver for this computer.\n'
                '- On remote desktop or a virtual machine, enable 3D acceleration if you can.\n'
                f'- Or start FoamFlow with the environment variable {SOFTWARE_GL_ENV}=1 to draw '
                'the 3D view in software. This works everywhere but is slower.\n'
                f'- To skip this test, set {GATE_SKIP_ENV}=1.')


def _exitText(code) -> str:
    if code is None:
        return 'no exit code'
    if code < 0:
        return f'signal {-code}'
    if code >= 0x80000000:
        return f'0x{code:08X}'
    return str(code)


def nativeCrashCode(code, platform: str = sys.platform) -> bool:
    """A process death Python did not choose: an NTSTATUS error on Windows
    (0xC0000005 access violation, ...) or a signal elsewhere."""
    if code is None:
        return False
    if platform == 'win32':
        return (code & 0xFFFFFFFF) >= 0xC0000000
    return code < 0 or code >= 128


def gateSkipReason(environ=None) -> Optional[str]:
    env = os.environ if environ is None else environ
    if env.get(GATE_SKIP_ENV, '').strip().lower() in ('1', 'true', 'yes', 'on'):
        return GATE_SKIP_ENV
    if env.get('PYTEST_CURRENT_TEST') or (environ is None and 'pytest' in sys.modules):
        return 'test run'
    return None


def gateTimeout(environ=None) -> float:
    env = os.environ if environ is None else environ
    try:
        value = float(env.get(GATE_TIMEOUT_ENV, '') or GATE_DEFAULT_TIMEOUT)
    except ValueError:
        value = GATE_DEFAULT_TIMEOUT
    return max(1.0, value)


def parseProbeOutput(text: str) -> dict:
    """The child's reports (``GATE_MARK`` + JSON), later ones winning."""
    import json
    found = {}
    for line in (text or '').splitlines():
        if not line.startswith(GATE_MARK):
            continue
        try:
            data = json.loads(line[len(GATE_MARK):])
        except ValueError:
            continue
        if isinstance(data, dict):
            found.update(data)
    return found


def classifyProbeExit(returncode, output: str, seconds: float = 0.0,
                      platform: str = sys.platform) -> GateResult:
    data = parseProbeOutput(output)
    stage = str(data.get('stage', ''))
    if returncode == 0 and stage == 'done':
        return GateResult(GATE_PASS, classifyCapabilities(data.get('caps', ''), platform),
                          seconds=seconds, stage=stage, returncode=returncode)
    if nativeCrashCode(returncode, platform) and stage:
        # it got as far as Qt and VTK and then died natively: that is the crash
        return GateResult(GATE_CRASHED, GLInfo(STATUS_UNUSABLE, detail='viewport probe crashed'),
                          seconds=seconds, stage=stage, returncode=returncode)
    tail = ' | '.join((output or '').strip().splitlines()[-3:])[-300:]
    return GateResult(GATE_INCONCLUSIVE, detail=f'probe did not report ({tail or "no output"})',
                      seconds=seconds, stage=stage, returncode=returncode)


# ---- session cache ----------------------------------------------------- #
def gateCachePath() -> Path:
    return _softwareDir().parent / 'gl_gate.json'


def _bootTime() -> float:
    import time
    return time.time() - time.monotonic()


def _windowsSession() -> Tuple[int, int]:
    """(session id, 1 when this is a remote desktop session)."""
    try:
        import ctypes
        sid = ctypes.c_ulong(0)
        ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
        return int(sid.value), int(bool(ctypes.windll.user32.GetSystemMetrics(0x1000)))
    except Exception:
        return -1, -1


def gateSessionKey(environ=None, platform: str = sys.platform) -> dict:
    env = os.environ if environ is None else environ
    try:
        import vtkmodules
        vtkVersion = getattr(vtkmodules, '__version__', '')
    except ImportError:
        vtkVersion = ''
    session, remote = _windowsSession() if platform == 'win32' else (-1, -1)
    return {'v': GATE_CACHE_VERSION, 'exe': os.path.normcase(sys.executable or ''),
            'qpa': env.get('QT_QPA_PLATFORM', '').lower(),
            'software': softwareOpenGLRequested(env), 'session': session, 'remote': remote,
            'display': env.get('DISPLAY', '') if platform != 'win32' else '',
            'vtk': vtkVersion}


def readGateCache(key: dict, path: Optional[Path] = None, bootTime: Optional[float] = None,
                  tolerance: float = 120.0) -> Optional[GLInfo]:
    import json
    path = gateCachePath() if path is None else Path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('key') != key:
        return None
    boot = _bootTime() if bootTime is None else bootTime
    try:
        if abs(float(data.get('boot', 0.0)) - boot) > tolerance:
            return None
        fields = dict(data['info'])
        if fields.get('versionTuple') is not None:
            fields['versionTuple'] = tuple(fields['versionTuple'])
        info = GLInfo(**fields)
    except (TypeError, ValueError, KeyError):
        return None
    return info if info.usable else None


def writeGateCache(key: dict, info: Optional[GLInfo], path: Optional[Path] = None,
                   bootTime: Optional[float] = None) -> bool:
    """Remember a PASSING probe for this session. Failures are never cached."""
    import json
    from dataclasses import asdict
    if info is None or not info.usable:
        return False
    path = gateCachePath() if path is None else Path(path)
    boot = _bootTime() if bootTime is None else bootTime
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'key': key, 'boot': boot, 'info': asdict(info)}),
                       encoding='utf-8')
        os.replace(tmp, path)
        return True
    except OSError:
        logger.debug('viewport gate cache not written', exc_info=True)
        return False


# ---- the gate ------------------------------------------------------------ #
class ViewportGate:
    """One child probe: ``start`` spawns it, ``finish`` collects it and kills
    it on timeout. Never raises; never leaves the child running."""

    def __init__(self, command, environ=None, cachePath=None, spawn=None, timeout=None,
                 useCache=True):
        self.command = list(command) if command else []
        self.environ = dict(os.environ if environ is None else environ)
        self._environArg = environ
        self.cachePath = cachePath
        self.spawn = spawn
        self.timeout = gateTimeout(self.environ) if timeout is None else timeout
        self.useCache = useCache
        self.proc = None
        self.result: Optional[GateResult] = None
        self.startSeconds = 0.0
        self._out = None
        self._t0 = 0.0
        self._key = None

    def start(self) -> 'ViewportGate':
        import subprocess
        import time
        t0 = time.perf_counter()
        try:
            reason = gateSkipReason(self._environArg)
            if reason:
                self.result = GateResult(GATE_SKIPPED, detail=reason)
                return self
            if self.useCache:
                self._key = gateSessionKey(self.environ)
                cached = readGateCache(self._key, self.cachePath)
                if cached is not None:
                    self.result = GateResult(GATE_CACHED, cached, detail='session cache')
                    return self
            self._out = tempfile.TemporaryFile()
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
            spawn = self.spawn or subprocess.Popen
            self._t0 = time.perf_counter()
            self.proc = spawn(self.command, stdin=subprocess.DEVNULL, stdout=self._out,
                              stderr=subprocess.STDOUT, env=self.environ, creationflags=no_window_flags(flags))
            _registerGateCleanup(self)
        except Exception as exc:
            logger.warning('Viewport gate could not start its probe; continuing', exc_info=True)
            self.result = GateResult(GATE_INCONCLUSIVE, detail=f'probe not started: {exc}')
            self._closeOut()
        finally:
            self.startSeconds = time.perf_counter() - t0
        return self

    def finish(self, pump=None) -> GateResult:
        import time
        if self.result is not None:
            return self.result
        if self.proc is None:
            self.result = GateResult(GATE_INCONCLUSIVE, detail='probe not started')
            return self.result
        deadline = self._t0 + self.timeout
        try:
            while self.proc.poll() is None:
                if time.perf_counter() >= deadline:
                    self.kill()
                    stage = str(parseProbeOutput(self._read()).get('stage', ''))
                    self.result = GateResult(
                        GATE_HUNG, GLInfo(STATUS_UNUSABLE, detail='viewport probe hung'),
                        detail='killed after the timeout', seconds=self.timeout, stage=stage)
                    return self.result
                if pump is not None:
                    try:
                        pump()
                    except Exception:
                        logger.debug('viewport gate pump failed', exc_info=True)
                time.sleep(0.02)
            seconds = time.perf_counter() - self._t0
            self.result = classifyProbeExit(self.proc.returncode, self._read(), seconds)
            if self.result.outcome == GATE_PASS and self.useCache and self._key is not None:
                writeGateCache(self._key, self.result.info, self.cachePath)
            return self.result
        except Exception as exc:
            logger.warning('Viewport gate failed; continuing', exc_info=True)
            self.kill()
            self.result = GateResult(GATE_INCONCLUSIVE, detail=f'gate failed: {exc}')
            return self.result
        finally:
            self._closeOut()

    def kill(self) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.kill()
            proc.wait(10)
        except Exception:
            logger.warning('Viewport probe (pid %s) could not be stopped', proc.pid, exc_info=True)

    def _read(self) -> str:
        if self._out is None:
            return ''
        try:
            self._out.seek(0)
            return self._out.read().decode('utf-8', 'replace')
        except (OSError, ValueError):
            return ''

    def _closeOut(self) -> None:
        if self._out is not None:
            try:
                self._out.close()
            except OSError:
                pass
            self._out = None


def _registerGateCleanup(gate: ViewportGate) -> None:
    """Kill a still-running probe if FoamFlow leaves before collecting it."""
    _gateState['gate'] = gate
    if not _gateState['atexit']:
        import atexit
        atexit.register(_killPendingGate)
        _gateState['atexit'] = True


def _killPendingGate() -> None:
    gate = _gateState.get('gate')
    if gate is not None:
        gate.kill()


def startViewportGate(command, environ=None, **kw) -> ViewportGate:
    """Start the child probe (or read the session cache). Never raises."""
    return ViewportGate(command, environ, **kw).start()


def recordGateResult(result: Optional[GateResult]) -> Optional[GLInfo]:
    """Log the outcome. A pass seeds :func:`lastResult`, so the in-process probe
    does not build a second OpenGL window."""
    if result is None:
        return None
    if result.blocking:
        logger.critical('OpenGL start-up gate: %s', result.summary())
    else:
        logger.info('OpenGL start-up gate: %s', result.summary())
        if (result.outcome in (GATE_PASS, GATE_CACHED) and result.info is not None
                and _state['result'] is None):
            return _record(result.info)
    return result.info


# ---------------------------------------------------------------------- #
# Windowless Qt platforms: no native window handle for VTK
# ---------------------------------------------------------------------- #
# Under QT_QPA_PLATFORM=offscreen (or minimal) a QWidget's winId() is a
# counter, not a Win32 window. QVTKRenderWindowInteractor hands it to VTK as the
# window to draw into; GetDC on it fails ("failed to get valid pixel format"),
# and the process then aborts (exit 3), dies (0xC0000005) or hangs, on any PC
# and with hardware or software OpenGL alike. On those platforms the viewport
# renders off screen in VTK's own hidden window instead.
WINDOWLESS_PLATFORMS = ('offscreen', 'minimal')


def detachFromWindowlessPlatform(renderWindow, platformName: str) -> bool:
    """True when ``renderWindow`` was switched to off-screen rendering because
    the Qt platform ``platformName`` has no native windows. Never raises."""
    if (platformName or '').lower() not in WINDOWLESS_PLATFORMS or renderWindow is None:
        return False
    try:
        renderWindow.SetWindowInfo('0')  # drop the fake handle: VTK makes its own window
        renderWindow.SetOffScreenRendering(1)  # ... and keeps it hidden
    except Exception:
        logger.warning('Could not switch the viewport to off-screen rendering', exc_info=True)
        return False
    return True

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_flags  # noqa: E402

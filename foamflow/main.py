#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
import os
import sys
from pathlib import Path

# Windows Taskbar Icon Fix
if sys.platform == 'win32':
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("foamflow.app")
        if os.environ.get("FOAMFLOW_HIDE_CONSOLE") == "1":
            console = ctypes.windll.kernel32.GetConsoleWindow()
            if console:
                ctypes.windll.user32.ShowWindow(console, 0)
    except Exception:
        pass

# STB-21: FOAMFLOW_SOFTWARE_OPENGL=1 swaps in software OpenGL. It must run
# before VTK loads OpenGL, so it comes before the qasync and vtkmodules imports.
try:
    from foamflow.base.render import gl_check
    gl_check.applySoftwareOpenGLIfRequested()
except Exception:
    logging.getLogger(__name__).warning('Software OpenGL switch failed', exc_info=True)

import qasync
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

# To render SVG files.
# noinspection PyUnresolvedReferences
from vtkmodules.vtkCommonCore import vtkSMPTools
from vtkmodules.vtkParallelCore import vtkDummyController, vtkMultiProcessController

# To use ".qrc" QT Resource files
# noinspection PyUnresolvedReferences

from app_properties import flowAppProperties
from foamflow_core.mpi import checkMPI, MPIStatus, MPI_PREFIX
from foamflow_core.process import getAvailablePhysicalCores
from foamflow.local_api import launch as localApiLaunch
from analytics import Analytics
from foamflow import build_info as buildInfo
from foamflow.app import app
from foamflow.app_plug_in import AppPlugIn
from foamflow.base.graphic.color_scheme import initializeFoamFlowPresetColorSchemes
from foamflow.view.main_window.start_window import FoamFlowApp
from foamflow.coredb.app_settings import AppSettings
from foamflow.core_utils import diagnostics
from foamflow.view.splash import createSplash

logger = logging.getLogger()
formatter = logging.Formatter("[%(asctime)s][%(name)s] ==> %(message)s")
handler = logging.StreamHandler()
handler.setFormatter(formatter)
logger.addHandler(handler)
logger.setLevel(logging.INFO)

# LOOK-15: the start-up splash, or None (offscreen, tests, closed).
_splash = None


def _splashStep(text: str) -> None:
    if _splash is not None:
        _splash.step(QApplication.translate('main', text))


def _closeSplash() -> None:
    if _splash is not None:
        _splash.close()


def _warnStaleArtifacts():
    """B0-08: warn (never block) when compiled Qt artifacts are older than sources.

    Stale `_ui.py` / `resource_rc.py` are the classic reason GUI changes
    'don't show up'. Fix: python convertUi.py -f
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
        from check_compiled_artifacts import check_stale_ui_files, check_stale_resource_rc
        problems = check_stale_ui_files() + check_stale_resource_rc()
        for p in problems:
            logger.warning('STALE BUILD ARTIFACT: %s', p)
        if problems:
            logger.warning('>>> GUI may not reflect latest changes. Run:  python convertUi.py -f')
        return problems
    except Exception as e:          # diagnostics must never break startup
        logger.debug('artifact staleness check skipped: %s', e)
        return []


def _startupFailed(error: BaseException) -> int:
    """STB-06: tell the user why FoamFlow stopped and where the log is."""
    logger.critical('FoamFlow stopped because of an error', exc_info=error)
    logFile = diagnostics.log_dir() / diagnostics.LOG_FILE_NAME
    try:
        if QApplication.instance() is not None:
            message = '{0}\n\n{1}\n\n{2}\n{3}'.format(
                QApplication.translate('main', 'FoamFlow stopped because of an error:'), error,
                QApplication.translate('main', 'The details are in the log:'), logFile)
            QMessageBox.critical(None, QApplication.translate('main', 'FoamFlow'), message)
    except Exception:
        logger.error('Cannot show the start-up error', exc_info=True)
    return 1


def _earlyGpuCheck() -> None:
    """S12-GPU: put the 3D view on the dedicated graphics processor (may relaunch once),
    then start the A5-06 viewport gate. Never blocks the start: failures are logged.
    """
    try:
        from foamflow.tools.gpu_preference import earlyCheck
        earlyCheck()
    except Exception:
        logger.warning('Graphics processor check could not run; continuing', exc_info=True)
    _startViewportGate()  # A5-06 (end of module): the child probe runs during start-up


def _checkOpenGL() -> bool:
    """STB-21: probe OpenGL once at start-up; False when the A5-06 gate stopped the start."""
    try:
        from widgets.rendering.rendering_widget import checkOpenGLAtStartup
        return _viewportGateThenCheck(checkOpenGLAtStartup)  # A5-06, end of module
    except Exception:
        logger.warning('OpenGL start-up check could not run; continuing', exc_info=True)


def main() -> int:
    diagnostics.install()

    _earlyGpuCheck()
    localApiLaunch.takeLaunchFlags(sys.argv)  # --api, --api-port...: taken out so sys.argv[1] stays the project
    # LOOK-03: keep fractional Windows scaling (125 %, 150 %) instead of rounding it.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)

    try:
        return _main()
    except Exception as e:
        _closeSplash()
        return _startupFailed(e)
    finally:
        _closeSplash()


def _main() -> int:
    application = QApplication(sys.argv)

    global _splash
    _splash = createSplash(
        application, flowAppProperties.name,
        QApplication.translate('main', 'Version {0} (build {1})').format(buildInfo.version, buildInfo.build),
        flowAppProperties.icon())

    _warnStaleArtifacts()

    _splashStep('Checking MPI')

    if (mpiStatus := asyncio.run(checkMPI())) and not _mpiOfTheSession():
        if mpiStatus == MPIStatus.NOT_FOUND:
            message = QApplication.translate('main', 'MPI package NOT available in the system.')
        elif mpiStatus == MPIStatus.LOW_VERSION:
            message = QApplication.translate('main', 'MPI package version low. Recent version required.')
        elif mpiStatus == MPIStatus.INVALID_PREFIX:
            message = QApplication.translate(
                'main', f'Incorrect "$FOAMFLOW_MPI_PREFIX" environment variable.<br/>'
                        f'"{MPI_PREFIX}/mpirun" does NOT exist.')

        QMessageBox.information(None, QApplication.translate('main', 'Check MPI'), message)
        return 0

    _splashStep('Loading settings and materials')
    app.setupApplication(flowAppProperties)
    app.setPlug(AppPlugIn())

    Analytics().configure(
        app_name=flowAppProperties.name,
        app_version=flowAppProperties.version,
        config_dir=AppSettings.settingsPath())

    os.environ['LC_NUMERIC'] = 'C'

    # Leave 1 core for users
    numCores = getAvailablePhysicalCores() - 1

    smp = vtkSMPTools()
    smp.Initialize(numCores)
    smp.SetBackend('STDThread')

    # "vtkProbeLineFilter" runs only on parallel
    controller = vtkDummyController()
    vtkMultiProcessController.SetGlobalController(controller)

    application.setQuitOnLastWindowClosed(False)

    from foamflow.view.widgets import wheel_guard   # RG-204: the wheel scrolls forms
    wheel_guard.install(application)

    app.qApplication = application

    _splashStep('Loading the theme')
    from foamflow.view.theming import themeManager
    themeManager.initialize(application)

    initializeFoamFlowPresetColorSchemes()

    app.setLanguage('en')

    if _checkOpenGL() is False:
        # A5-06: the viewport probe crashed or hung in its child process; the
        # reason is shown and logged, and FoamFlow stops before building the window.
        return 3

    _splashStep('Opening the main window')

    if Analytics().ensureConsent():
        Analytics().init()

    async def _start():
        diagnostics.attach_loop(asyncio.get_running_loop())
        _startDataServer()  # FF-1115a: reads run in the data server; it warms up while the window starts
        app_instance = FoamFlowApp()
        from foamflow.mesh.foammesh_cli import startArguments  # HO3 G8: [<project>] [<file>.foammesh]
        await app_instance.start(*startArguments(sys.argv))
        localApiLaunch.startAfterWindow()  # off unless switched on; then keep running until the application quits
        while True:
            await asyncio.sleep(3600)

    try:
        qasync.run(_start())
    except RuntimeError as re:
        if "Event loop stopped" not in str(re):
            raise
    finally:
        _stopDataServer()
        Analytics().shutdown(final=True)

    return 0


def _startDataServer():
    """FF-1115a (R11.14 A2.3): mesh and result reads leave the window process (README in
    foamflow/services/data_server).  ``FOAMFLOW_DATA_SERVER=0`` keeps them in the window, as before."""
    if os.environ.get('FOAMFLOW_DATA_SERVER', '1') == '0':
        return
    try:
        from foamflow.services.data_server.client import DataServerClient
        DataServerClient.instance().start(asyncio.get_running_loop())
    except Exception:  # noqa: BLE001 - reads then stay in the window
        logging.getLogger(__name__).exception('The data server did not start; reads stay in the window.')
        return
    try:    # R11.14 A2 switch: volumes are held in the data server; the loop bound for worker requests
        from foamflow.volume_ops import client as volumeClient
        volumeClient.serverStarted(asyncio.get_running_loop())
    except Exception:  # noqa: BLE001 - volume_ops stays in local mode
        logging.getLogger(__name__).exception('volume_ops server mode not switched on')


def _stopDataServer():
    try:
        from foamflow.services.data_server.client import DataServerClient
        if DataServerClient.active() is not None:
            DataServerClient.instance().stop()
        from foamflow.volume_ops import client as volumeClient
        volumeClient.serverStopped()
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# A5-06: the start-up viewport gate (logic and cache in base/render/gl_check)
# --------------------------------------------------------------------------- #
# The child builds what RenderingWidget builds first: a QApplication on the same
# platform, a QVTKRenderWindowInteractor with a renderer, Initialize, Start and
# one Render (the window is never shown). It prints a stage marker before the
# OpenGL context is made, so a native death there is told apart from a probe
# that could not import. Windows' crash dialog is switched off so a crash ends
# the child at once instead of waiting for a click.
_VIEWPORT_PROBE_CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
if sys.platform == 'win32':
    import ctypes
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
from foamflow.base.render import gl_check
def report(**kw):
    print(gl_check.GATE_MARK + json.dumps(kw), flush=True)
gl_check.applySoftwareOpenGLIfRequested()
from PySide6.QtWidgets import QApplication
import vtkmodules.vtkRenderingOpenGL2
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.vtkRenderingCore import vtkRenderer
application = QApplication(sys.argv[:1])
report(stage='context')
widget = QVTKRenderWindowInteractor()
widget.resize(64, 64)
window = widget.GetRenderWindow()
window.AddRenderer(vtkRenderer())
widget.Initialize()
widget.Start()
report(stage='render')
window.Render()
report(stage='done', caps=window.ReportCapabilities() or '')
widget.Finalize()
'''

_viewportGate = None


def _viewportProbeCommand() -> list:
    return [sys.executable, '-c', _VIEWPORT_PROBE_CHILD,
            str(Path(__file__).resolve().parents[1])]


def _startViewportGate() -> None:
    """Start the child probe (or read this session's cached pass). Never raises."""
    global _viewportGate
    try:
        from foamflow.base.render import gl_check
        _viewportGate = gl_check.startViewportGate(_viewportProbeCommand())
        logger.info('OpenGL start-up gate started in %.3f s', _viewportGate.startSeconds)
    except Exception:
        logger.warning('Viewport gate could not start; continuing', exc_info=True)
        _viewportGate = None


def _viewportGateThenCheck(check) -> bool:
    """Collect the gate, then run the in-process check (``check``).

    False when the probe crashed or hung (and the user did not choose to start
    anyway): the reason has been shown and logged and the start must stop.
    """
    from foamflow.base.render import gl_check
    gate, result = _viewportGate, None
    if gate is not None:
        _splashStep('Checking the 3D view')
        result = gate.finish(pump=QApplication.processEvents)
        gl_check.recordGateResult(result)
    if result is not None and result.blocking and not _showViewportGateFailure(result):
        return False
    check()
    return True


def _showViewportGateFailure(result) -> bool:
    """Explain a blocking gate result. True only when the probe hung and the
    user chose 'Start anyway'; a crash always stops (FoamFlow would crash too)."""
    from foamflow.base.render import gl_check
    text = result.userMessage()
    logger.critical('%s', text)
    try:
        platform = (QGuiApplication.platformName() or '').lower()
        if QApplication.instance() is None or platform in ('offscreen', 'minimal', 'vnc'):
            return False
        _closeSplash()
        box = QMessageBox(QMessageBox.Icon.Critical, QApplication.translate('main', 'FoamFlow'),
                          text)
        startAnyway = None
        if result.outcome == gl_check.GATE_HUNG:
            quitButton = box.addButton(QApplication.translate('main', 'Quit'),
                                       QMessageBox.ButtonRole.RejectRole)
            startAnyway = box.addButton(QApplication.translate('main', 'Start anyway'),
                                        QMessageBox.ButtonRole.AcceptRole)
            box.setDefaultButton(quitButton)
        else:
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()
        return startAnyway is not None and box.clickedButton() is startAnyway
    except Exception:
        logger.error('Cannot show the viewport gate message', exc_info=True)
        return False


def _mpiOfTheSession() -> bool:
    """Does MPI live in an environment another program set or looks after?

    The start-up check asks for MPI on this computer. An environment set with the FOAMFLOW_...
    variables, or the WSL machine another program looks after, has its own; there a missing MPI is a
    result of the readiness checks, not a reason not to start."""
    from foamflow.coredb import host_environment
    if host_environment.environmentFixed():
        return True
    from foamflow.services import host_marker
    return asyncio.run(host_marker.ensure(say=False)) is not None


# FF-1116u (R11.14 A2 boot): case-independent start-up work (command registry, v13
# option tables, the local API's libraries) is built in a worker thread while the
# splash is up, from the first splash step after the application is set up (the
# plug-in is set, so the launch flags and settings can be read). See
# foamflow/services/startup_warm.py.
_splashStepBeforeWarm = _splashStep


def _splashStep(text: str) -> None:  # noqa: F811
    if getattr(app, '_plug', None) is not None:
        try:
            from foamflow.services import startup_warm
            startup_warm.start()
        except Exception:  # noqa: BLE001 - the GUI thread builds them on first use, as before
            logger.debug('start-up warm-up not started', exc_info=True)
    _splashStepBeforeWarm(text)


if __name__ == '__main__':
    sys.exit(main())


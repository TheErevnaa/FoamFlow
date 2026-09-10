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
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("foamflow.baram.app")
        if os.environ.get("FOAMFLOW_HIDE_CONSOLE") == "1":
            console = ctypes.windll.kernel32.GetConsoleWindow()
            if console:
                ctypes.windll.user32.ShowWindow(console, 0)
    except Exception:
        pass

import qasync
from PySide6.QtWidgets import QApplication, QMessageBox

# To render SVG files.
# noinspection PyUnresolvedReferences
from vtkmodules.vtkCommonCore import vtkOutputWindow, vtkSMPTools, vtkStringOutputWindow
from vtkmodules.vtkParallelCore import vtkDummyController, vtkMultiProcessController

# To use ".qrc" QT Resource files
# noinspection PyUnresolvedReferences

from app_properties import flowAppProperties
from foamflow_core.mpi import checkMPI, MPIStatus, MPI_PREFIX
from foamflow_core.process import getAvailablePhysicalCores

from analytics import Analytics
from analytics.events import EVENT_LOOP_ERROR

from foamflow.app import app
from foamflow.app_plug_in import AppPlugIn
from foamflow.base.graphic.color_scheme import initializeFoamFlowPresetColorSchemes
from foamflow.view.main_window.start_window import FoamFlowApp
from foamflow.coredb.app_settings import AppSettings

logger = logging.getLogger()
formatter = logging.Formatter("[%(asctime)s][%(name)s] ==> %(message)s")
handler = logging.StreamHandler()
handler.setFormatter(formatter)
logger.addHandler(handler)
logger.setLevel(logging.INFO)


def handle_exception(eType, eValue, eTraceback):
    if issubclass(eType, KeyboardInterrupt):
        sys.__excepthook__(eType, eValue, eTraceback)
        return

    logger.critical("Uncaught exception", exc_info=(eType, eValue, eTraceback))
    Analytics().captureException(eValue)


sys.excepthook = handle_exception


def loop_exception(loop, context):
    exception = context.get('exception')
    print("exception handling: ", exception if exception is not None else context.get('message', ''))
    if exception is not None:
        Analytics().captureException(exception, {'source': 'event_loop'})
    else:
        Analytics().capture(EVENT_LOOP_ERROR, {'message': context.get('message', '')})
    loop.stop()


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


def main():
    application = QApplication(sys.argv)

    _warnStaleArtifacts()

    if mpiStatus := asyncio.run(checkMPI()):
        if mpiStatus == MPIStatus.NOT_FOUND:
            message = QApplication.translate('main', 'MPI package NOT available in the system.')
        elif mpiStatus == MPIStatus.LOW_VERSION:
            message = QApplication.translate('main', 'MPI package version low. Recent version required.')
        elif mpiStatus == MPIStatus.INVALID_PREFIX:
            message = QApplication.translate(
                'main', f'Incorrect "$FOAMFLOW_MPI_PREFIX" environment variable.<br/>'
                        f'"{MPI_PREFIX}/mpirun" does NOT exist.')

        QMessageBox.information(None, QApplication.translate('main', 'Check MPI'), message)
        return

    app.setupApplication(flowAppProperties)
    app.setPlug(AppPlugIn())

    Analytics().configure(
        app_name=flowAppProperties.name,
        app_version=flowAppProperties.version,
        config_dir=AppSettings.settingsPath())

    os.environ['LC_NUMERIC'] = 'C'

    errOut = vtkStringOutputWindow()
    vtkOutputWindow.SetInstance(errOut)

    # Leave 1 core for users
    numCores = getAvailablePhysicalCores() - 1

    smp = vtkSMPTools()
    smp.Initialize(numCores)
    smp.SetBackend('STDThread')

    # "vtkProbeLineFilter" runs only on parallel
    controller = vtkDummyController()
    vtkMultiProcessController.SetGlobalController(controller)

    application.setQuitOnLastWindowClosed(False)

    app.qApplication = application

    from foamflow.view.theming import themeManager
    themeManager.initialize(application)

    initializeFoamFlowPresetColorSchemes()

    app.setLanguage('en')

    if Analytics().ensureConsent():
        Analytics().init()

    async def _start():
        app_instance = FoamFlowApp()
        await app_instance.start(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
        # Keep running until the application quits
        while True:
            await asyncio.sleep(3600)

    try:
        qasync.run(_start())
    except RuntimeError as re:
        if "Event loop stopped" not in str(re):
            raise
    finally:
        Analytics().shutdown(final=True)


if __name__ == '__main__':
    main()


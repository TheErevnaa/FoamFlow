# -*- coding: utf-8 -*-
"""Being opened with a FoamMesh file (HO3 G8): ``FoamFlow.exe "<file>.foammesh"``.

* With a project argument too, the project opens as before and the file is imported
  into it once it has loaded (the import asks, as File > Load Mesh does, before it
  replaces a mesh).
* With no project, FoamFlow asks where to create the project (a folder and a name, the
  questions of Save Project As), creates it there and imports the file into it. A
  cancelled question opens the usual unsaved project and imports nothing.

FoamMesh's "Open in FoamFlow" button runs this command line. Re-import of a newer file
for the same FoamMesh case is not offered by itself: provenance.json has no case id yet
(FoamMesh DP-6667/DP-6668), so the person chooses File > Load Mesh > FoamMesh file.

Installed on ``FoamFlowApp`` from start_window.py's tail (FF-H712: no cited line moves).
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


async def _awaitDialog(dialog, resultOf):
    """Open *dialog* without a nested event loop; resultOf(accepted) once it closes."""
    from PySide6.QtWidgets import QDialog
    future = asyncio.get_running_loop().create_future()

    def finished(result):
        if not future.done():
            future.set_result(resultOf(result == QDialog.DialogCode.Accepted))

    dialog.finished.connect(finished)
    dialog.open()
    return await future


async def askNewProjectPath(foammesh: Path) -> Optional[Path]:
    """Where to create the project for *foammesh*: ``<folder>/<name>.foamflow``, or None (cancelled)."""
    from PySide6.QtWidgets import QFileDialog, QInputDialog
    from app_properties import flowAppProperties
    from widgets.async_message_box import AsyncMessageBox
    from foamflow.core_utils.project_path_check import projectPathError
    from foamflow.coredb.app_settings import AppSettings

    while True:
        dialog = QFileDialog(None, f'Where should the project for {foammesh.name} be created?',
                             AppSettings.getRecentLocation() or str(Path.home()))
        dialog.setFileMode(QFileDialog.FileMode.Directory)
        dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        files = await _awaitDialog(dialog, lambda accepted: dialog.selectedFiles() if accepted else [])
        if not files:
            return None
        nameDialog = QInputDialog(None)
        nameDialog.setWindowTitle('Project Name')
        nameDialog.setLabelText('Enter project name:')
        nameDialog.setTextValue(foammesh.stem)
        name = await _awaitDialog(nameDialog, lambda accepted: nameDialog.textValue().strip() if accepted else '')
        if not name:
            return None
        path = Path(files[0]) / f'{name}{flowAppProperties.projectSuffix}'
        problem = (f'{path} exists already. Choose another folder or name.' if path.exists()
                   else projectPathError(path))
        if problem is None:
            return path
        await AsyncMessageBox().warning(None, 'Cannot create the project here', problem)


async def createProjectAt(app_, path: Path) -> bool:
    """A new, saved project at *path*, opened in the main window (as a temp project is made,
    but in the chosen folder and not marked temp). False when it could not be made."""
    from filelock import Timeout
    from widgets.async_message_box import AsyncMessageBox
    from foamflow.app import app
    from foamflow.coredb import coredb
    from foamflow.coredb.app_settings import AppSettings
    from foamflow.coredb.project import Project, ProjectOpenType

    if app_._applicationLock is None:
        try:
            app_._applicationLock = AppSettings.acquireLock(5)
        except Timeout:
            await app_._reportAlreadyRunning()
            return True       # handled: the application quits
    try:
        path.mkdir(parents=True, exist_ok=False)
        coredb.createDB()
        await Project.open(path.resolve(), ProjectOpenType.NEW)
    except Exception as ex:  # noqa: BLE001
        logger.exception('Creating the project %s failed', path)
        await AsyncMessageBox().warning(None, 'Project Create Error',
                                        f'The project could not be created in {path}.\n\n{ex}')
        return False
    await app.openMainWindowStaged()  # R11.24 S: app.openMainWindow() in its own loop turn (foamflow/app.py)
    return True


def installStart(FoamFlowApp):
    """``FoamFlowApp.start(path=None, foammesh=None)``."""
    old = FoamFlowApp.start

    async def start(self, path=None, foammesh=None):
        from foamflow.mesh import foammesh_cli
        if foammesh is None:
            return await old(self, path)
        foammesh = Path(foammesh)
        if path is not None:
            foammesh_cli.setPending(foammesh)          # imported once the project has loaded
            return await old(self, path)
        from foamflow_core import vtk_threads
        vtk_threads.vtkThreadLock = asyncio.Lock()
        await self._scanTempProjects()                 # stale temp folders are still swept
        projectPath = await askNewProjectPath(foammesh)
        if projectPath is None:
            return await self._createTempProject()     # cancelled: nothing imported
        foammesh_cli.setPending(foammesh)
        if not await createProjectAt(self, projectPath):
            foammesh_cli.setPending(None)
            return await self._createTempProject()
        return None

    start.__wrapped__ = old
    FoamFlowApp.start = start

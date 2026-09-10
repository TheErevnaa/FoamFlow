#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from PySide6.QtWidgets import QWidget

from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
from foamflow.base.scaffold.disk_scaffold import DiskScaffold
from foamflow.base.scaffold.iso_surface import IsoSurface
from foamflow.base.scaffold.line_scaffold import LineScaffold
from foamflow.base.scaffold.parallelogram import Parallelogram
from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
from foamflow.base.scaffold.rake_scaffold import RakeScaffold
from foamflow.base.scaffold.scaffolds_db import Scaffold, ScaffoldsDB
from foamflow.base.scaffold.sphere_scaffold import SphereScaffold
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.view.results.scaffolds.boundary_scaffold_dialog import BoundaryScaffoldDialog
from foamflow.view.results.scaffolds.disk_scaffold_dialog import DiskScaffoldDialog
from foamflow.view.results.scaffolds.iso_surface_dialog import IsoSurfaceDialog
from foamflow.view.results.scaffolds.line_scaffold_dialog import LineScaffoldDialog
from foamflow.view.results.scaffolds.parallelogram_dialog import ParallelogramDialog
from foamflow.view.results.scaffolds.plane_scaffold_dialog import PlaneScaffoldDialog
from foamflow.view.results.scaffolds.rake_scaffold_dialog import RakeScaffoldDialog
from foamflow.view.results.scaffolds.sphere_scaffold_dialog import SphereScaffoldDialog
from widgets.progress_dialog import ProgressDialog

from .scaffold_widget_ui import Ui_ScaffoldWidget


class ScaffoldWidget(QWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__()

        self._ui = Ui_ScaffoldWidget()
        self._ui.setupUi(self)

        self._scaffold = scaffold
        self._dialog = None

        self.load()

    @property
    def name(self):
        return self._scaffold.name

    @property
    def scaffold(self):
        return self._scaffold

    @qasync.asyncSlot()
    async def _editAccepted(self):
        progressDialog = ProgressDialog(self, self.tr('Scaffold Parameters'), openDelay=500)
        progressDialog.setLabelText(self.tr('Applying Scaffold parameters...'))
        progressDialog.open()

        await self._scaffold.markUpdated()
        self.load()

        progressDialog.close()

    async def delete(self):
        await ScaffoldsDB().removeScaffold(self._scaffold)

    def load(self):
        raise NotImplementedError

    def edit(self):
        raise NotImplementedError


class BoundaryScaffoldWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: BoundaryScaffold = self._scaffold

        self._ui.name.setText(scaffold.name)

        #
        # Cannot find a way to update this information when boundary names are changed by importing mesh
        #
        # bcNamesList = [BoundaryDB.getBoundaryText(bcid) for bcid in scaffold.boundaries]
        # bcNames = ', '.join(bcNamesList)
        # metrics = QFontMetrics(self._ui.type.font())
        # elidedText = metrics.elidedText(bcNames, Qt.TextElideMode.ElideRight, 100)

        # self._ui.type.setText(f'boundary scaffold for <b>{elidedText}</b>')
        self._ui.type.setText('boundary scaffold')

    def edit(self):
        self._dialog = BoundaryScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class DiskScaffoldWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: DiskScaffold = self._scaffold
        self._ui.name.setText(scaffold.name)

        self._ui.type.setText(f'Disk of Outer Radius <b>{scaffold.outerRadius}</b> at({scaffold.centerX}, {scaffold.centerY}, {scaffold.centerZ})')

    def edit(self):
        self._dialog = DiskScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class IsoSurfaceWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: IsoSurface = self._scaffold
        self._ui.name.setText(scaffold.name)

        self._ui.type.setText(f'iso surface for field <b>{scaffold.field.text}</b>')

    def edit(self):
        self._dialog = IsoSurfaceDialog(self, self._scaffold, WorkflowAPIFacade.instance().get_times())
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class LineScaffoldWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: LineScaffold = self._scaffold
        self._ui.name.setText(scaffold.name)

        self._ui.type.setText(f'Line between ({scaffold.point1X}, {scaffold.point1Y}, {scaffold.point1Z}) and ({scaffold.point2X}, {scaffold.point2Y}, {scaffold.point2Z})')

    def edit(self):
        self._dialog = LineScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class RakeScaffoldWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: RakeScaffold = self._scaffold
        self._ui.name.setText(scaffold.name)
        self._ui.type.setText(
            f'Rake with {scaffold.numberOfSamples} samples between '
            f'({scaffold.point1X}, {scaffold.point1Y}, {scaffold.point1Z}) and '
            f'({scaffold.point2X}, {scaffold.point2Y}, {scaffold.point2Z})')

    def edit(self):
        self._dialog = RakeScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class PointScaffoldWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        from foamflow.base.scaffold.point_scaffold import PointScaffold
        scaffold: PointScaffold = self._scaffold
        self._ui.name.setText(scaffold.name)
        self._ui.type.setText(
            f'Point at ({scaffold.pointX}, {scaffold.pointY}, {scaffold.pointZ})')

    def edit(self):
        from foamflow.view.results.scaffolds.point_scaffold_dialog import PointScaffoldDialog
        self._dialog = PointScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class IsoClipWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        from foamflow.base.scaffold.iso_clip import IsoClipScaffold
        scaffold: IsoClipScaffold = self._scaffold
        self._ui.name.setText(scaffold.name)
        self._ui.type.setText(
            f'Iso-clip of {scaffold.field.text}: [{scaffold.minValue}, {scaffold.maxValue}]')

    def edit(self):
        from foamflow.view.results.scaffolds.iso_clip_dialog import IsoClipDialog
        self._dialog = IsoClipDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class ParallelogramWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: Parallelogram = self._scaffold
        self._ui.name.setText(scaffold.name)

        self._ui.type.setText(f'Parallelogram at origin ({scaffold.originX}, {scaffold.originY}, {scaffold.originZ})')

    def edit(self):
        self._dialog = ParallelogramDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class PlaneScaffoldWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: PlaneScaffold = self._scaffold
        self._ui.name.setText(scaffold.name)

        self._ui.type.setText(f'Plane at ({scaffold.originX}, {scaffold.originY}, {scaffold.originZ}) with Normal of ({scaffold.normalX}, {scaffold.normalY}, {scaffold.normalZ})')

    def edit(self):
        self._dialog = PlaneScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()


class SphereScaffoldWidget(ScaffoldWidget):
    def __init__(self, scaffold: Scaffold):
        super().__init__(scaffold)

    def load(self):
        scaffold: SphereScaffold = self._scaffold
        self._ui.name.setText(scaffold.name)

        self._ui.type.setText(f'Sphere at ({scaffold.centerX}, {scaffold.centerY}, {scaffold.centerZ}) with R={str(scaffold.radius)}')

    def edit(self):
        self._dialog = SphereScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._editAccepted)
        self._dialog.open()

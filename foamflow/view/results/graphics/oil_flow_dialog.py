#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Oil-flow (surface-restricted) pathlines dialog (G1-T5, R2-T6 UI, G-P7).

Generates `wallShearStress` on demand (FO registry, like collateral fields),
extracts the chosen wall patch surface, then traces with the surface-
restricted tracer (`buildOilFlowTracer`). Persisted in renderOptions
('oilflow.*'). Limitation (by design): uses the steady wall field at the
current time.
"""
import logging
import os
import uuid as uuidlib
from pathlib import Path

import qasync
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QSpinBox, QVBoxLayout)

from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow_core.run import runPostProcessUtility
from widgets.progress_dialog import ProgressDialog

from foamflow.base.graphic import props_xml as P
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.openfoam import parallel
from foamflow.services.workflow_api_facade import WorkflowAPIFacade

logger = logging.getLogger(__name__)

OILFLOW_KEY = 'oilflow'


class OilFlowDialog(QDialog):
    def __init__(self, parent, graphic, sceneManager):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Oil-flow (Wall) Pathlines'))
        self._graphic = graphic
        self._scene = sceneManager
        props = graphic.renderOptions

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr(
            'Traces wall-limited streamlines along the wall shear-stress\n'
            'direction (steady field at the current time).')))
        form = QFormLayout()
        self._patch = QComboBox()
        self._patch.setObjectName('patch')
        try:
            wallTypes = [BoundaryType.WALL, BoundaryType.THERMO_COUPLED_WALL]
        except AttributeError:
            wallTypes = None
        for item in BoundaryDB.getBoundarySelectorItems(types=wallTypes):
            self._patch.addItem(item.label, item.data)
        current = P.getStr(props, 'oilflow.patch', '')
        for i in range(self._patch.count()):
            if str(self._patch.itemData(i)) == current:
                self._patch.setCurrentIndex(i)
        form.addRow(self.tr('Wall patch'), self._patch)
        self._seeds = QSpinBox(minimum=10, maximum=10000)
        self._seeds.setObjectName('seeds')
        self._seeds.setValue(P.getInt(props, 'oilflow.seeds', 200))
        form.addRow(self.tr('Seed points'), self._seeds)
        self._maxSteps = QSpinBox(minimum=100, maximum=100000)
        self._maxSteps.setObjectName('maxSteps')
        self._maxSteps.setValue(P.getInt(props, 'oilflow.maxSteps', 2000))
        form.addRow(self.tr('Max steps'), self._maxSteps)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------ #
    async def _ensureWallShearStress(self) -> bool:
        """Run a wallShearStress FO at the latest time if the field is absent."""
        seed = uuidToNnstr(uuidlib.uuid4())
        foName = f'delete_me_{seed}_wss'
        functions = {foName: {
            'type': 'wallShearStress',
            'libs': ['"libfieldFunctionObjects.so"'],
            'executeControl': 'onEnd',
            'writeControl': 'onEnd',
        }}
        from foamflow.openfoam.function_objects import FoDict
        foDict = FoDict(f'delete_me_{seed}').build({'functions': functions})
        foDict.write()
        caseRoot = WorkflowAPIFacade.caseRoot()
        rel = Path(os.path.relpath(foDict.fullPath(), caseRoot)).as_posix()
        proc = await runPostProcessUtility('-latestTime', '-dict', rel,
                                           parallel=parallel.getEnvironment(),
                                           cwd=caseRoot)
        rc = await proc.wait()
        foDict.fullPath().unlink()
        return rc == 0

    @qasync.asyncSlot()
    async def _apply(self):
        from foamflow.base.render.sources import (SeedConfig, SeedType, TracerConfig,
                                                  buildOilFlowTracer, makeSeedPoints)
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader

        props = self._graphic.renderOptions
        props['oilflow.patch'] = str(self._patch.currentData())
        props['oilflow.seeds'] = str(self._seeds.value())
        props['oilflow.maxSteps'] = str(self._maxSteps.value())
        self._graphic.saveToCoreDB()

        progressDialog = ProgressDialog(self, self.tr('Oil-flow'), openDelay=500)
        progressDialog.setLabelText(self.tr('Generating wallShearStress...'))
        progressDialog.open()
        try:
            ok = await self._ensureWallShearStress()
            if not ok:
                progressDialog.abort(self.tr('wallShearStress generation failed'))
                return

            progressDialog.setLabelText(self.tr('Reading patch surface...'))
            async with OpenFOAMReader() as reader:
                await reader.refresh()
                await reader.update()
                mBlock = reader.getOutput()

            patchName = BoundaryDB.getBoundaryName(self._patch.currentData())
            surface = _findPatchSurface(mBlock, patchName)
            if surface is None:
                progressDialog.abort(self.tr('Patch "{}" not found in reader output')
                                     .format(patchName))
                return
            if surface.GetPointData().GetArray('wallShearStress') is None:
                progressDialog.abort(self.tr(
                    'wallShearStress missing on patch — check the solver log'))
                return

            progressDialog.setLabelText(self.tr('Tracing oil-flow lines...'))
            seeds = makeSeedPoints(SeedConfig(
                seedType=SeedType.POLYDATA, polyData=surface,
                maxPolyDataPoints=self._seeds.value()))
            tracer = buildOilFlowTracer(
                surface, seeds,
                TracerConfig(maxSteps=self._maxSteps.value(), maxLength=1e9),
                shearArray='wallShearStress')
            tracer.Update()

            item = _OilFlowItem(tracer.GetOutput())
            self._scene.removeItem(OILFLOW_KEY)
            self._scene.addItem(OILFLOW_KEY, item)
            progressDialog.finish(self.tr('Oil-flow lines drawn'))
        except Exception as exc:
            logger.exception('oil-flow failed')
            progressDialog.abort(str(exc))


def _findPatchSurface(mBlock, patchName):
    """Locate a patch polydata by block name in the reader output."""
    from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkMultiBlockDataSet
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter

    result = []

    def walk(mb):
        if not isinstance(mb, vtkMultiBlockDataSet):
            return
        for i in range(mb.GetNumberOfBlocks()):
            child = mb.GetBlock(i)
            name = ''
            if mb.HasMetaData(i) and mb.GetMetaData(i).Has(vtkDataObject.DATA_NAME()):
                name = mb.GetMetaData(i).Get(vtkDataObject.DATA_NAME())
            if isinstance(child, vtkMultiBlockDataSet):
                walk(child)
            elif child is not None and name == patchName:
                result.append(child)

    walk(mBlock)
    if not result:
        return None
    geo = vtkGeometryFilter()
    geo.SetInputDataObject(result[0])
    geo.Update()
    return geo.GetOutput()


from foamflow.base.render.pipeline_item import DisplayItemBase  # noqa: E402


class _OilFlowItem(DisplayItemBase):
    """Static display item for traced oil-flow polydata."""

    ITEM_TYPE = 'oilflow'

    def __init__(self, polyData, name='oilflow'):
        super().__init__(name)
        self._polyData = polyData

    def _buildSource(self):
        from vtkmodules.vtkFiltersCore import vtkPassThrough
        self._pass = vtkPassThrough()
        self._pass.SetInputDataObject(self._polyData)
        return self._pass.GetOutputPort()

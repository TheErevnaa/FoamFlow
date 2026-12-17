#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Graphic-independent, permanent Results rendering canvas."""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from foamflow.base.render.interaction.interaction_lod import InteractionDetail
from foamflow.mesh.mesh_model import isMeshPart, markMeshPart
from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
from foamflow.services.results.active_pick_service import ActivePickService
from foamflow.services.results.viewport_service import ResultsViewportService
from foamflow.view.results.graphics.graphic_view import VisualReportView

logger = logging.getLogger(__name__)


class ResultsCanvas(VisualReportView):
    """One VTK context for mesh, graphics, previews, picking and export."""

    def __init__(self, parent=None):
        # VisualReportView creates DisplayControls later when a Graphic binds;
        # this marker makes every such actor use the canonical owner registry.
        self._canonicalLayerRegistry = ResultsViewportService().layers
        super().__init__(parent, graphic=None)
        self.setObjectName('resultsCanvas')
        self._meshGeneration = -1
        self._fittedMeshGeneration = -1
        self._setupMeshManaged = False

        self._pickHint = QLabel(self)
        self._pickHint.setObjectName('resultsPickHint')
        self._pickHint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pickHint.setWordWrap(True)
        self._pickHint.hide()
        if self.layout() is not None:
            self.layout().insertWidget(0, self._pickHint)

        provider = MeshDatasetProvider()
        provider.meshReplaced.connect(self._onMeshReplaced)
        provider.meshCleared.connect(self._onMeshCleared)
        ActivePickService().hintChanged.connect(self._setPickHint)
        ResultsViewportService().attachCanvas(self)
        # GH WB (S10c): while the camera moves, large mesh patches (Setup and the Results
        # base mesh) are drawn as reduced stand-ins built in the VTK worker; the full
        # patches come back at release.  Other actors (graphics, previews) are left alone.
        self.interactionDetail = InteractionDetail(
            self._view.renderer(), min_part_cells=2_000, exclude=lambda actor: not isMeshPart(actor))
        # R11.14 A2.5 (FF-1115i): stand-ins only where full detail rotates slowly
        # (10 M triangles with edges, 20 M without, or slow frames), built after the
        # first frame rather than at the first drag.
        self.interactionDetail.by_triangles = True
        self.interactionDetail.build_when_drawn = True
        self.interactionDetail.attach(self._view.interactor())
        self._applyMeshSnapshot(provider.snapshot())

    def _setPickHint(self, text: str) -> None:
        self._pickHint.setText(text)
        self._pickHint.setVisible(bool(text))

    def _onMeshReplaced(self, generation: int) -> None:
        snapshot = MeshDatasetProvider().snapshot()
        if snapshot.generation != generation:
            return
        self._applyMeshSnapshot(snapshot)

    def _onMeshCleared(self, generation: int) -> None:
        if generation < self._meshGeneration:
            return
        self._meshGeneration = generation
        self.clearBaseMesh()

    def _applyMeshSnapshot(self, snapshot) -> None:
        if snapshot.generation < self._meshGeneration:
            return
        first_fit = (not snapshot.empty
                     and self._fittedMeshGeneration < 0)
        self._meshGeneration = snapshot.generation
        if self._setupMeshManaged:
            return
        self.setBaseMeshDatasets(snapshot.display_datasets(), fit=first_fit)
        if first_fit:
            self._fittedMeshGeneration = snapshot.generation

    def setSetupMeshManaged(self, managed: bool) -> None:
        """Avoid duplicate base actors when the Setup MeshModel is active.

        Results layers and previews continue to use this same renderer; only
        the provider's fallback mesh actors are suppressed.
        """
        managed = bool(managed)
        if managed == self._setupMeshManaged:
            return
        self._setupMeshManaged = managed
        if managed:
            self.clearBaseMesh()
        else:
            self._applyMeshSnapshot(MeshDatasetProvider().snapshot())

    def bindGraphic(self, graphic) -> bool:
        try:
            shown = super().bindGraphic(graphic)
            self._cullSetupMesh(True)
            return shown
        except Exception:
            logger.exception('failed to bind Graphic to canonical Results canvas')
            raise

    def setBaseMeshDatasets(self, datasets, *, fit=False) -> None:
        """Own the base mesh through the canonical layer registry.

        FRZ-12: the provider's patches are the reader polydata the Setup mesh already
        shows; getActor wraps them as they are (no per-patch filter, plain vtkActor)."""
        from foamflow.mesh.mesh_model import getActor
        actors = []
        for index, dataset in enumerate(datasets or ()):
            if dataset is None:
                continue
            actor = markMeshPart(getActor(dataset))
            actor.SetObjectName(f'results-base-mesh:{index}')
            prop = actor.GetProperty()
            prop.SetColor(.78, .80, .84)
            prop.SetEdgeColor(.25, .27, .32)
            prop.SetRepresentationToSurface()
            prop.EdgeVisibilityOn()
            prop.SetOpacity(.38)
            actors.append(actor)
        self._baseMeshActors = actors
        ResultsViewportService().layers.replace(
            'base:mesh', actors, render=not (actors and fit))
        if actors and fit:
            self.fitCamera()

    def clearBaseMesh(self, *, refresh=True) -> None:
        self._baseMeshActors.clear()
        ResultsViewportService().layers.remove(
            'base:mesh', render=refresh)

    def _cullSetupMesh(self, on: bool) -> None:
        """R6-GFX-01/07: the Setup mesh is drawn 0.38-translucent on Results pages; its
        camera-facing faces veiled every graphic inside the domain (washed colours,
        faint pathlines).  Culling them leaves the far side as a backdrop."""
        try:
            for actor in ResultsViewportService().setupMeshActors():
                prop = actor.GetProperty()
                prop.SetFrontfaceCulling(bool(on))
        except Exception:
            logger.debug('could not cull the Setup mesh actors', exc_info=True)

    def unbindGraphic(self) -> None:
        super().unbindGraphic()
        self._cullSetupMesh(False)

    def closeEvent(self, event):
        self.interactionDetail.detach()
        self.interactionDetail.clear()
        provider = MeshDatasetProvider()
        try:
            provider.meshReplaced.disconnect(self._onMeshReplaced)
            provider.meshCleared.disconnect(self._onMeshCleared)
            ActivePickService().hintChanged.disconnect(self._setPickHint)
        except (RuntimeError, TypeError):
            pass
        ResultsViewportService().detachCanvas()
        super().closeEvent(event)

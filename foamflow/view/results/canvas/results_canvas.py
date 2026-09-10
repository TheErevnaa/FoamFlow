#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Graphic-independent, permanent Results rendering canvas."""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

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
            return super().bindGraphic(graphic)
        except Exception:
            logger.exception('failed to bind Graphic to canonical Results canvas')
            raise

    def setBaseMeshDatasets(self, datasets, *, fit=False) -> None:
        """Own the base mesh through the canonical layer registry."""
        from foamflow.mesh.mesh_model import getActor
        actors = []
        for index, dataset in enumerate(datasets or ()):
            if dataset is None:
                continue
            actor = getActor(dataset)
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

    def closeEvent(self, event):
        provider = MeshDatasetProvider()
        try:
            provider.meshReplaced.disconnect(self._onMeshReplaced)
            provider.meshCleared.disconnect(self._onMeshCleared)
            ActivePickService().hintChanged.disconnect(self._setPickHint)
        except (RuntimeError, TypeError):
            pass
        ResultsViewportService().detachCanvas()
        super().closeEvent(event)

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Single source of truth for the live Results canvas and layer registry."""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

from .active_pick_service import ActivePickService
from .render_layer_registry import RenderLayerRegistry, assert_gui_thread


class ResultsViewportService(QObject):
    canvasChanged = Signal(object)
    graphicChanged = Signal(object)
    renderRequested = Signal(str)
    selectionChanged = Signal(object)   # ResultsObjectRef | None, fed from ResultsTree.objectSelected

    _instance: 'ResultsViewportService | None' = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        super().__init__()
        self._initialized = True
        self._canvas = None
        self._graphic_uid = None
        self._generation = 0
        self._pending_reasons: set[str] = set()
        self._render_pending = False
        self.layers = RenderLayerRegistry(render_callback=self.requestRender)
        self.layers.changed_callback = self.refreshDomainContext
        self._framing = False

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def canvas(self):
        return self._canvas

    @property
    def graphic_uid(self):
        return self._graphic_uid

    def attachCanvas(self, canvas) -> None:
        assert_gui_thread()
        if canvas is self._canvas:
            return
        self.detachCanvas()
        self._canvas = canvas
        rendering = canvas.view()
        self.layers.bind(rendering.renderer(), self.requestRender)
        ActivePickService().bindCanvas(canvas)
        self._generation += 1
        self.canvasChanged.emit(canvas)

    def detachCanvas(self) -> None:
        assert_gui_thread()
        if self._canvas is None:
            return
        ActivePickService().unbindCanvas(self._canvas)
        self.layers.unbind()
        self._canvas = None
        self._graphic_uid = None
        self._generation += 1
        self.canvasChanged.emit(None)

    def bindGraphic(self, graphic) -> bool:
        assert_gui_thread()
        if self._canvas is None:
            return False
        ok = bool(self._canvas.bindGraphic(graphic))
        if ok:
            self._graphic_uid = getattr(graphic, 'uuid', None)
            self.graphicChanged.emit(self._graphic_uid)
            self.requestRender('graphic-bind')
        return ok

    def unbindGraphic(self) -> None:
        assert_gui_thread()
        if self._canvas is not None and hasattr(self._canvas, 'unbindGraphic'):
            self._canvas.unbindGraphic()
        self._graphic_uid = None
        self.graphicChanged.emit(None)
        self.requestRender('graphic-unbind')

    def setupMeshActors(self) -> list:
        """Actors of the Setup mesh drawn in the shared viewport ([] with no mesh).

        The Results views reach the Setup mesh through this facade method instead of
        importing the shell module (facade guard, GFX-E-21)."""
        from foamflow.view.shell.setup_display import setupMeshActors
        return setupMeshActors()

    def refreshDomainContext(self, again: bool = False) -> None:
        """R11.26: outline and faint walls while the domain frames a graphic, a surface or a
        surface being placed; the case mesh when it does not. Called on every layer change;
        acts only when the answer changed, or ``again`` (something else redrew the walls)."""
        from foamflow.view.shell import domain_outline, setup_display
        frames = domain_outline.isDomainContext()
        if frames == self._framing and not again:
            return
        self._framing = frames
        setup_display.refreshDomainContext(tuple(getattr(self._canvas, '_baseMeshActors', None) or ()))
        self.requestRender('domain')

    def requestRender(self, reason='update') -> None:
        assert_gui_thread()
        self._pending_reasons.add(str(reason))
        if self._render_pending:
            return
        self._render_pending = True
        QTimer.singleShot(0, self._flushRender)

    def _flushRender(self) -> None:
        self._render_pending = False
        reasons = ','.join(sorted(self._pending_reasons))
        self._pending_reasons.clear()
        if self._canvas is not None:
            self._canvas.refresh()
        self.renderRequested.emit(reasons)

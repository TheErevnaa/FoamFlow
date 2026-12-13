# -*- coding: utf-8 -*-
"""The Display list on Setup pages (mockup `renderDisp`, `isRes()` false).

On Setup pages the DISP pill lists the boundary patches of the mesh on the
canvas, one eye each, coloured by kind as the mockup's PATCHES are. The eyes
drive the same mesh actors the Boundary Conditions page's eye column does
(`MeshModel.showActor` / `hideActor`); nothing here holds configuration.

`RoutedVisibility` lets one DisplayList serve both page families: a boundary
id goes to the mesh model, any other ref to the Results tree's model.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

#: mockup PATCHES colours: inlet, outlet, wall, everything else
INLET = '#4a90e2'
OUTLET = '#3fb27f'
WALL = '#e8a24a'
OTHER = '#a3acb7'


def patchColour(bctype: Any) -> str:
    name = str(getattr(bctype, 'name', bctype) or '').upper()
    if 'INLET' in name:
        return INLET
    if 'OUTLET' in name or 'OUTFLOW' in name:
        return OUTLET
    if 'WALL' in name:
        return WALL
    return OTHER


@dataclass(frozen=True)
class BoundaryRef:
    """A boundary id, typed so the router can tell it from a Results ref."""
    bcid: Any


@dataclass(frozen=True)
class ViewRef:
    """All of the mesh edges ('mesh') or all of the surfaces ('model'), not one patch."""
    what: str


class SetupVisibility(QObject):
    """VisibilityModel over the mesh model's boundary actors and the RenderingView's
    two whole-view switches."""

    changed = Signal(object)

    def __init__(self, parent: Optional[QObject] = None,
                 view: Optional[Callable[[], Any]] = None):
        super().__init__(parent)
        self._view = view

    def _switches(self, ref: 'ViewRef') -> Optional[tuple]:
        """(getter, setter) of the RenderingView, None while it has no such switch."""
        view = self._view() if self._view is not None else None
        name = 'MeshVisible' if ref.what == 'mesh' else 'ModelVisible'
        get, put = getattr(view, f'is{name}', None), getattr(view, f'set{name}', None)
        return (get, put) if callable(get) and callable(put) else None

    def _mesh(self):
        try:
            from foamflow.app import app
            if not app.meshModelLoaded():
                return None
            return app.meshModel()
        except Exception:
            return None

    def isVisible(self, ref: Any) -> bool:
        if isinstance(ref, ViewRef):
            switches = self._switches(ref)
            return bool(switches is not None and switches[0]())
        mesh = self._mesh()
        info = mesh.actorInfo(ref.bcid) if mesh is not None else None
        return bool(info is not None and info.visibility)

    def setVisible(self, ref: Any, on: bool) -> None:
        if isinstance(ref, ViewRef):
            switches = self._switches(ref)
            if switches is not None:
                switches[1](on)
                self.changed.emit(ref)
            return
        mesh = self._mesh()
        if mesh is None or mesh.actorInfo(ref.bcid) is None:
            return
        try:
            (mesh.showActor if on else mesh.hideActor)(ref.bcid)
        except Exception:
            logger.debug('boundary actor not toggled', exc_info=True)
            return
        self.changed.emit(ref)

    def isolate(self, ref: Any) -> None:
        if isinstance(ref, ViewRef):
            self.setVisible(ref, True)
            return
        for item in self.items():
            self.setVisible(item, item == ref)

    def items(self) -> list:
        return [BoundaryRef(bcid) for bcid, _n, _t in _boundaries()]


def _boundaries() -> list:
    """(bcid, name, BoundaryType) for every region's patches, as the BC page lists them."""
    try:
        from foamflow.coredb import coredb
        from foamflow.coredb.boundary_db import BoundaryType
        db = coredb.CoreDB()
        out = []
        for rname in db.getRegions():
            for bcid, bcname, bctype in db.getBoundaryConditions(rname):
                try:
                    t = BoundaryType(bctype)
                except Exception:
                    t = bctype
                out.append((bcid, bcname, t))
        return out
    except Exception:
        logger.debug('no boundaries yet', exc_info=True)
        return []


def setupGroups() -> list:
    from foamflow.view.results.workspace.display_list import DispGroup, DispItem
    group = DispGroup('Boundaries', 'Surfaces', boundary=True)
    group.items = [DispItem(ref=BoundaryRef(bcid), name=name, colour=patchColour(t))
                   for bcid, name, t in _boundaries()]
    return [group] if group.items else []


def viewGroup():
    """The two whole-view rows above the patches on Setup pages."""
    from foamflow.view.results.workspace.display_list import DispGroup, DispItem
    group = DispGroup('View', 'Surfaces', boundary=True)
    group.items = [DispItem(ref=ViewRef('mesh'), name='Mesh edges'),
                   DispItem(ref=ViewRef('model'), name='Model')]
    return group


class RoutedVisibility(QObject):
    """One model for the DisplayList: boundary ids to the mesh, the rest to
    the Results model (built lazily, with the Results page)."""

    changed = Signal(object)

    def __init__(self, setup: SetupVisibility, resultsModel: Callable[[], Optional[Any]]):
        super().__init__()
        self._setup = setup
        self._resultsModel = resultsModel
        self._bound = None
        setup.changed.connect(self.changed)

    def _results(self):
        m = self._resultsModel()
        if m is not None and m is not self._bound:
            self._bound = m
            try:
                m.changed.connect(self.changed)
            except Exception:
                logger.debug('_results: ignored', exc_info=True)
        return m

    def _route(self, ref):
        return self._setup if isinstance(ref, (BoundaryRef, ViewRef)) else self._results()

    def isVisible(self, ref: Any) -> bool:
        m = self._route(ref)
        return bool(m is not None and m.isVisible(ref))

    def setVisible(self, ref: Any, on: bool) -> None:
        m = self._route(ref)
        if m is not None:
            m.setVisible(ref, on)

    def isolate(self, ref: Any) -> None:
        m = self._route(ref)
        if m is not None:
            m.isolate(ref)


#: opacity of the Setup mesh on Results pages: the Results base-mesh context
#: opacity (ResultsCanvas.setBaseMeshDatasets / VisualReportView, 0.38)
RESULTS_CONTEXT_OPACITY = 0.38


def setupMeshActors() -> list:
    """Every face/feature actor of the Setup MeshModel ([] with no mesh)."""
    try:
        from foamflow.app import app
        if not app.meshModelLoaded():
            return []
        infos = getattr(app.meshModel(), '_actorInfos', None) or {}
    except Exception:
        return []
    return [a for info in infos.values() for a in (info.face, info.feature) if a is not None]


def setSetupMeshContext(onResults: bool) -> None:
    """A5A-P2: on Results pages the Setup mesh is translucent context, as the
    Results canvas draws its own base mesh, so it no longer hides the graphics
    inside the domain; Setup pages get the opaque mesh back.  MeshModel never
    sets opacity itself (its display modes change colour/representation only)."""
    opacity = RESULTS_CONTEXT_OPACITY if onResults else 1.0
    for actor in setupMeshActors():
        actor.GetProperty().SetOpacity(opacity)

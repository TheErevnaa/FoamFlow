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


@dataclass(frozen=True)
class ContextRef:
    """R11.19 r1119-g: the Setup mesh drawn as context on Results pages: 'mesh' (all of
    it) or 'edges' (its cell edges).  Results pages only; the Setup view is not touched."""
    what: str


class ContextVisibility(QObject):
    """VisibilityModel of the Results pages' context-mesh rows.  The state lives in
    this module (resultsMeshContext); a click goes through ``setter(visible, edges)``,
    which is the viewport.mesh_context.set operation in the live window."""

    changed = Signal(object)

    def __init__(self, parent: Optional[QObject] = None,
                 setter: Optional[Callable[..., Any]] = None):
        super().__init__(parent)
        self._setter = setter

    def isVisible(self, ref: Any) -> bool:
        state = resultsMeshContext()
        return bool(state['edges'] if ref.what == 'edges' else state['visible'])

    def setVisible(self, ref: Any, on: bool) -> None:
        state = resultsMeshContext()
        key = 'edges' if ref.what == 'edges' else 'visible'
        state[key] = bool(on)
        if self._setter is not None:
            self._setter(visible=state['visible'], edges=state['edges'])
        else:
            setResultsMeshContext(**state)
        self.changed.emit(ref)

    def isolate(self, ref: Any) -> None:
        self.setVisible(ref, True)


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


def contextGroup():
    """R11.19 r1119-g: the two context-mesh rows above the Results rows: the Setup
    mesh drawn behind every graphic, and its cell edges (Results pages only)."""
    from foamflow.view.results.workspace.display_list import DispGroup, DispItem
    group = DispGroup('Setup mesh', 'Surfaces')
    group.items = [DispItem(ref=ContextRef('mesh'), name='Mesh'),
                   DispItem(ref=ContextRef('edges'), name='Mesh edges')]
    return group


class RoutedVisibility(QObject):
    """One model for the DisplayList: boundary ids to the mesh, the rest to
    the Results model (built lazily, with the Results page)."""

    changed = Signal(object)

    def __init__(self, setup: SetupVisibility, resultsModel: Callable[[], Optional[Any]],
                 context: Optional[ContextVisibility] = None):
        super().__init__()
        self._setup = setup
        self._resultsModel = resultsModel
        self._context = context
        self._bound = None
        setup.changed.connect(self.changed)
        if context is not None:
            context.changed.connect(self.changed)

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
        if isinstance(ref, ContextRef):
            return self._context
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


#: R11.19 r1119-g: the context mesh switches of the Results pages (session only).
#: visible False: the Setup mesh (or the Results canvas's own base mesh) is not
#: drawn on Results pages; edges False: drawn without its cell edges.
_CONTEXT = {'visible': True, 'edges': None}   # edges None: no lines behind a graphic (R11.26)
#: what setSetupMeshContext last applied, so a Setup page undoes only that
_APPLIED = {'hidden': False, 'edgesOff': False, 'opacity': 1.0, 'onResults': False}


def resultsMeshContext() -> dict:
    """The Results pages' context-mesh switches: {'visible': bool, 'edges': bool}."""
    return {'visible': _CONTEXT['visible'], 'edges': _contextEdges()}


def setResultsMeshContext(visible: Optional[bool] = None, edges: Optional[bool] = None) -> dict:
    """Set the switches (None keeps one); the next setSetupMeshContext applies them."""
    if visible is not None:
        _CONTEXT['visible'] = bool(visible)
    if edges is not None and bool(edges) != _contextEdges():    # the shown state is no choice
        _CONTEXT['edges'] = bool(edges)
    return resultsMeshContext()


def _restoreSetupEdges(actors) -> None:
    """Give the Setup mesh actors back the edges their display mode draws."""
    try:
        from foamflow.app import app
        mesh = app.meshModel() if app.meshModelLoaded() else None
    except Exception:
        mesh = None
    apply = getattr(mesh, '_applyDisplayMode', None)
    for actor in actors:
        try:
            if apply is not None:
                apply(actor)
            else:
                actor.GetProperty().EdgeVisibilityOn()
        except Exception:
            logger.debug('setup mesh edges not restored', exc_info=True)


def setSetupMeshContext(onResults: bool, baseActors=()) -> bool:
    """A5A-P2: on Results pages the Setup mesh is translucent context, as the
    Results canvas draws its own base mesh, so it no longer hides the graphics
    inside the domain; Setup pages get the opaque mesh back.  MeshModel never
    sets opacity itself (its display modes change colour/representation only).

    R11.19 r1119-g: on Results pages the context switches (resultsMeshContext)
    hide the mesh (actor visibility off; MeshModel adds/removes actors and never
    sets the flag) or its edges.  ``baseActors`` are the Results canvas's own base
    mesh actors, drawn when no Setup mesh model is loaded; the same switches apply.
    Setup pages get back what was hidden here, nothing else.  True when the
    hidden/edges state changed (the caller renders)."""
    frames = bool(onResults and _framesSomething())        # R11.26: outline and faint walls
    hide = bool(onResults and not _CONTEXT['visible'])
    edgesOff = bool(onResults and not _contextEdges())
    opacity = 1.0 if not onResults else (WALL_OPACITY if frames and edgesOff else RESULTS_CONTEXT_OPACITY)
    actors = setupMeshActors()
    for actor in actors:
        actor.GetProperty().SetOpacity(opacity); _behindGraphics(actor, onResults)
        if hide:
            actor.VisibilityOff()
        elif _APPLIED['hidden']:
            actor.VisibilityOn()
        if edgesOff:
            actor.GetProperty().EdgeVisibilityOff()
    if _APPLIED['edgesOff'] and not edgesOff:
        _restoreSetupEdges(actors)
    for actor in baseActors or ():
        actor.SetVisibility(not hide)
        actor.GetProperty().SetEdgeVisibility(not edgesOff)   # the base mesh draws its edges
        actor.GetProperty().SetOpacity(min(opacity, RESULTS_CONTEXT_OPACITY)); _behindGraphics(actor, onResults)
    domain_outline.outline().sync(frames and not hide, [*actors, *(baseActors or ())])
    changed = (hide, edgesOff, opacity) != (_APPLIED['hidden'], _APPLIED['edgesOff'], _APPLIED.get('opacity'))
    _APPLIED.update(hidden=hide, edgesOff=edgesOff, opacity=opacity, onResults=bool(onResults))
    return changed


# ==== R11.26 view: the domain behind a graphic ===============================
# Appended so no register-cited line above moves (FF-H712).
from foamflow.view.shell import domain_outline  # noqa: E402
from foamflow.view.shell.domain_outline import WALL_OPACITY  # noqa: E402


def _framesSomething() -> bool:
    try:
        return domain_outline.isDomainContext()
    except Exception:  # noqa: BLE001 - no Results canvas yet
        logger.debug('the Results canvas could not be asked', exc_info=True)
        return False


def _contextEdges() -> bool:
    """The mesh lines on Results pages: as switched, else shown only while nothing is drawn in the domain."""
    return not _framesSomething() if _CONTEXT['edges'] is None else bool(_CONTEXT['edges'])


def refreshDomainContext(baseActors=()) -> None:
    """A graphic, a surface or a preview came or went: draw the domain for it now, not at the next poll."""
    if _APPLIED.get('onResults'):
        setSetupMeshContext(True, baseActors)


def _behindGraphics(actor, on: bool) -> None:
    """A contour on a wall lies exactly on the mesh wall, and the see-through wall was drawn over it: pale colours,
    and white specks where a warped face turned a triangle the other way. The mesh wall is drawn just behind."""
    mapper = actor.GetMapper()
    if mapper is None or not hasattr(mapper, 'SetRelativeCoincidentTopologyPolygonOffsetParameters'):
        return
    if on:
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
    shift = 4.0 if on else 0.0
    mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(shift, shift)

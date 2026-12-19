#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Viewport interaction tools of the Results 3D view (P4 vpa).

One ``ViewportTools`` per canvas (``install(view)``) owns:

  VIEW-02  zoom to box               (B)
  VIEW-05  numeric camera dialog     (C)
  VIEW-12  table of all fields at a probe click (Q enters probe)
  VIEW-13  find a cell / node by id  (Ctrl+G)
  VIEW-14  rectangle / polygon cell selection, statistics, extract to .vtu (R / L)
  VIEW-21  stereo display (anaglyph, side by side, interlaced, checkerboard, crystal-eyes)
  VIEW-24  always-on cursor coordinate readout
  VIEW-25  distance (D) / angle (A) measurement
  VIEW-30  view cube (V) and the keyboard shortcuts (?)

They are reached from the scene context menu (right-click on empty space:
Views / Measure and Pick) -- the Classic path -- and from the shortcuts.
Measurements, stereo, the view cube and the view angle are saved in the
graphic's renderOptions like the other scene options and come back when the
graphic is bound again; the cursor readout is an application preference
(like the mouse mapping).
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt, Signal
from vtkmodules.vtkRenderingCore import vtkCellPicker

from foamflow.base.graphic import props_xml as P
from foamflow.view.results.graphics import viewport_geometry as geo
from foamflow.view.results.graphics import viewport_layers as layers
from foamflow.view.results.graphics.viewport_tool_styles import (AreaSelectStyle,
                                                                 MeasureStyle,
                                                                 ZoomBoxStyle)

logger = logging.getLogger(__name__)

TOOL_ZOOM_BOX = 'zoomBox'
TOOL_DISTANCE = 'distance'
TOOL_ANGLE = 'angle'
TOOL_SELECT_RECT = 'selectRect'
TOOL_SELECT_POLYGON = 'selectPolygon'

#: (key sequence, description, ViewportTools method, args)
SHORTCUTS = (
    ('X', 'Look along +X', 'standardView', ('+x',)),
    ('Shift+X', 'Look along −X', 'standardView', ('-x',)),
    ('Y', 'Look along +Y', 'standardView', ('+y',)),
    ('Shift+Y', 'Look along −Y', 'standardView', ('-y',)),
    ('Z', 'Look along +Z', 'standardView', ('+z',)),
    ('Shift+Z', 'Look along −Z', 'standardView', ('-z',)),
    ('I', 'Isometric view', 'standardView', ('iso',)),
    ('F', 'Fit the view', 'fit', ()),
    ('P', 'Parallel / perspective projection', 'toggleParallel', ()),
    ('B', 'Zoom to box (drag a rectangle)', 'startZoomBox', ()),
    ('C', 'Camera (numeric position, focal point, view-up, angle)', 'openCameraDialog', ()),
    ('V', 'Show / hide the view cube', 'toggleViewCube', ()),
    ('D', 'Measure a distance (two clicks)', 'startMeasure', ('distance',)),
    ('A', 'Measure an angle (three clicks, vertex second)', 'startMeasure', ('angle',)),
    ('Shift+D', 'Clear the measurements', 'clearMeasurements', ()),
    ('Q', 'Probe: hover reads, click lists all fields', 'startProbe', ()),
    ('Ctrl+G', 'Find a cell or node by id', 'openFindById', ()),
    ('R', 'Select cells in a rectangle', 'startSelect', ('rect',)),
    ('L', 'Select cells in a polygon (Enter / right click closes)', 'startSelect', ('polygon',)),
    ('Shift+R', 'Clear the selection and highlights', 'clearSelection', ()),
    ('?', 'This list', 'openShortcuts', ()),
    ('Esc', 'Leave the active tool', None, ()),
)


class ViewportTools(QObject):
    """``rw`` is the RenderingWidget (interactor(), renderer(), refresh());
    ``owner`` the VisualReportView (or None in tests)."""
    toolChanged = Signal(object)
    message = Signal(str)
    selectionChanged = Signal(object)

    def __init__(self, rw, owner=None, labelParent=None, parent=None):
        super().__init__(parent)
        self._rw = rw
        self._owner = owner
        renderer, iren = rw.renderer(), rw.interactor()
        self.measurements = layers.MeasurementLayer(renderer)
        self.highlight = layers.HighlightLayer(renderer)
        self.cursor = layers.CursorReadout(iren, renderer, labelParent)
        self.viewCube = layers.ViewCube(renderer, iren)
        self._picker = vtkCellPicker()
        self._picker.SetTolerance(0.0005)
        self._tool = None
        self._style = None
        self._previousStyle = None
        self._escape = None
        self.selection = None            # selected cells: a grid (surfaces) or a VolumeSelection
        self._volumes = None             # A2.4 P4: volume_refs.HeldVolumes (meshes held here)
        self.selectVisibleOnly = True
        self._selectionDialog = None
        self._findDialog = None
        self._findSeq = 0                # R11.14 win: latest find-by-id answer wins
        self._cameraDialog = None
        self._shortcuts = []
        self._stereo = 'off'

    # -- plumbing -----------------------------------------------------------
    def renderer(self):
        return self._rw.renderer()

    def renderWindow(self):
        return self._rw.interactor().GetRenderWindow()

    def graphic(self):
        return getattr(self._owner, '_graphic', None)

    def refresh(self):
        self._rw.refresh()

    def _persist(self):
        graphic = self.graphic()
        if graphic is None:
            return
        try:
            # S6A S6-3: results.graphic_edit.save
            _gfx.save(graphic)
        except Exception as exc:
            logger.exception('viewport option save failed')
            # A5-05: the user learns the option was not kept
            from foamflow.view.results.graphics import results_notice
            results_notice.notSaved(f'viewport option of {getattr(graphic, "name", "the graphic")}: {exc}')

    def _setOption(self, key, value):
        graphic = self.graphic()
        if graphic is None:
            return
        if value is None:
            graphic.renderOptions.pop(key, None)
        else:
            graphic.renderOptions[key] = value
        self._persist()

    def _tell(self, text):
        self.message.emit(text)
        window = self._rw.window() if hasattr(self._rw, 'window') else None
        if window is not None and hasattr(window, 'statusBar'):
            try:
                window.statusBar().showMessage(text, 8000)
            except Exception:
                logger.debug('status bar message failed', exc_info=True)

    def _parentWidget(self):
        from PySide6.QtWidgets import QWidget
        return self._owner if isinstance(self._owner, QWidget) else None

    # -- tool sessions ------------------------------------------------------
    def tool(self):
        return self._tool

    def style(self):
        return self._style

    def _pickController(self, create=False):
        owner = self._owner
        if owner is None:
            return None
        if create and hasattr(owner, 'pickToolController'):
            return owner.pickToolController()
        return getattr(owner, '_pickTools', None)

    def _startTool(self, name, style):
        self.cancelTool()
        controller = self._pickController()
        if controller is not None and controller.mode() is not None:
            controller.exitMode()
        controller = self._pickController(create=True)
        if controller is not None:
            controller.onEnter = self.cancelTool
        iren = self._rw.interactor()
        self._previousStyle = iren.GetInteractorStyle()
        self._style = style
        self._tool = name
        iren.SetInteractorStyle(style)
        self._setEscape(True)
        self.toolChanged.emit(name)

    def cancelTool(self):
        if self._tool is None:
            return
        style, self._style = self._style, None
        previous, self._previousStyle = self._previousStyle, None
        self._tool = None
        if style is not None and hasattr(style, 'cleanup'):
            style.cleanup()
        self.measurements.end()
        if previous is not None:
            self._rw.interactor().SetInteractorStyle(previous)
        self._setEscape(False)
        self.toolChanged.emit(None)
        self.refresh()

    def _setEscape(self, on):
        if self._escape is not None:
            self._escape.setEnabled(on)

    # -- VIEW-02 zoom to box ------------------------------------------------
    def startZoomBox(self):
        self._startTool(TOOL_ZOOM_BOX, ZoomBoxStyle(self.renderer(), self.zoomToBox,
                                                    self.cancelTool))
        self._tell(self.tr('Zoom to box: drag a rectangle over the region (Esc cancels)'))

    def zoomToBox(self, x0, y0, x1, y1) -> bool:
        done = geo.zoomToBox(self.renderer(), x0, y0, x1, y1)
        if self._tool == TOOL_ZOOM_BOX:
            self.cancelTool()
        self.refresh()
        return done

    # -- VIEW-25 measurement --------------------------------------------------
    def startMeasure(self, kind='distance'):
        kind = TOOL_ANGLE if kind == 'angle' else TOOL_DISTANCE
        self._startTool(kind, MeasureStyle(self.measureAt, self.cancelTool))
        self.measurements.begin(kind)
        self._tell(self.tr('Measure angle: click three points, the vertex second (Esc ends)')
                   if kind == TOOL_ANGLE else
                   self.tr('Measure distance: click two points on the model (Esc ends)'))

    def pickWorld(self, x, y):
        """World point of the model under display (x, y), Results first."""
        from foamflow.view.results.graphics.interactor_styles import _pickResultsFirst
        renderer = self._rw.interactor().FindPokedRenderer(int(x), int(y)) or self.renderer()
        picker = self._picker
        if not _pickResultsFirst(picker, renderer, x, y) \
                and not picker.Pick(int(x), int(y), 0, renderer):
            return None
        if picker.GetActor() is None:
            return None
        return tuple(picker.GetPickPosition())

    def measureAt(self, x, y) -> str:
        point = self.pickWorld(x, y)
        if point is None:
            self._tell(self.tr('Click on the model to place a point'))
            return ''
        return self.measurePoint(point)

    def measurePoint(self, point) -> str:
        if self.measurements.pendingKind() is None:
            self.measurements.begin(self._tool if self._tool in (TOOL_ANGLE, TOOL_DISTANCE)
                                    else TOOL_DISTANCE)
        kind = self.measurements.pendingKind()
        text = self.measurements.addPoint(point)
        if text:
            self._setOption(layers.MEASURE_KEY, self.measurements.toJson())
            self._tell((self.tr('Angle: ') if kind == TOOL_ANGLE else self.tr('Distance: ')) + text)
            self.measurements.begin(kind)       # ready for the next one
        self.refresh()
        return text

    def clearMeasurements(self):
        kind = self.measurements.pendingKind()
        self.measurements.clear()
        if kind is not None and self._tool in (TOOL_ANGLE, TOOL_DISTANCE):
            self.measurements.begin(kind)
        self._setOption(layers.MEASURE_KEY, None)
        self.refresh()

    # -- VIEW-12 probe ----------------------------------------------------------
    def startProbe(self):
        owner = self._owner
        if owner is not None and hasattr(owner, 'setPickMode'):
            owner.setPickMode('probe')
            self._tell(self.tr('Probe: hover reads the coloured field; click lists every field'))

    # -- VIEW-13 find by id -----------------------------------------------------
    def sources(self) -> list:
        """[(label, dataset)] the find-by-id dialog offers: the internal mesh
        (cell ids = OpenFOAM cell ids) and every displayed object."""
        out = []
        ref = self._volumeRef()
        if ref is not None:     # A2.4 P4: looked up where the volume is held (select.byid)
            out.append((self.tr('Internal mesh (OpenFOAM cell ids)'), ref))
        for label, actor in self._displayedActors():
            dataset = actor.GetMapper().GetDataSetInput()
            out.append((label, dataset))
        return out

    def _displayedActors(self) -> list:
        """[(label, actor)] of the visible display objects (identity matrix)."""
        out = []
        owner = self._owner
        named = {}
        for control in (getattr(owner, '_controls', {}) or {}).values():
            try:
                actor = control.actors()[0]
                named[id(actor)] = control.text(0)
            except Exception:
                continue
        ours = {id(a) for a in self.measurements.actors() + self.highlight.actors()}
        props = self.renderer().GetActors()
        props.InitTraversal()
        index = 0
        for _ in range(props.GetNumberOfItems()):
            actor = props.GetNextActor()
            if actor is None or id(actor) in ours or not actor.GetVisibility():
                continue
            mapper = actor.GetMapper()
            dataset = mapper.GetDataSetInput() if mapper is not None else None
            if dataset is None or dataset.GetNumberOfCells() == 0:
                continue
            if not actor.GetIsIdentity():
                continue
            index += 1
            label = named.get(id(actor)) or actor.GetObjectName() or f'Object {index}'
            out.append((f'{label}  ({dataset.GetNumberOfCells()} cells)', actor))
        return out

    def showById(self, dataset, kind, ident, meshIds=False, centre=True):
        """Highlight cell / node ``ident`` of ``dataset``; returns (header, rows)."""
        kind = 'point' if kind == 'point' else 'cell'
        from foamflow import volume_ops
        ref = volume_ops.refOf(dataset) if isinstance(dataset, volume_ops.VolumeRef) else None
        if ref is not None:
            return self._showVolumeById(ref, kind, ident, meshIds, centre)
        index = int(ident)
        if meshIds:
            found = geo.originalIdLookup(dataset, kind, ident)
            if found is None:
                self.highlight.clear()
                self.refresh()
                return (self.tr('Mesh id {} is not in this object').format(ident), [])
            index = found
        where = geo.idLocation(dataset, kind, index)
        if where is None:
            self.highlight.clear()
            self.refresh()
            count = dataset.GetNumberOfCells() if kind == 'cell' else dataset.GetNumberOfPoints()
            return (self.tr('No {} {} (valid ids 0 … {})').format(
                kind, index, max(0, count - 1)), [])
        if kind == 'cell':
            self.highlight.showCells(geo.extractCells(dataset, [index]))
        else:
            self.highlight.showPoint(where)
        if centre:
            self._centreOn(where)
        self.refresh()
        rows = geo.fieldsById(dataset, kind, index)
        return self._idHeader(kind, index, where), rows

    def _centreOn(self, where):
        camera = self.renderer().GetActiveCamera()
        focal = camera.GetFocalPoint()
        delta = [w - f for w, f in zip(where, focal)]
        camera.SetFocalPoint(*where)
        camera.SetPosition(*(p + d for p, d in zip(camera.GetPosition(), delta)))
        self.renderer().ResetCameraClippingRange()

    def _idHeader(self, kind, index, where) -> str:
        return '%s %d at x %.6g  y %.6g  z %.6g' % (
            self.tr('Cell') if kind == 'cell' else self.tr('Node'), index, *where)

    # -- R11.14 A2.4 P4: the volume stays where it is held ------------------------
    def _volumeRef(self):
        """The ``VolumeRef`` of the bound graphic's volume, or None."""
        graphic = self.graphic()
        if graphic is None:
            return None
        if self._volumes is None:
            from foamflow.view.results.volume_refs import HeldVolumes
            self._volumes = HeldVolumes()
        try:
            return self._volumes.refFor(graphic)
        except Exception:   # noqa: BLE001 - no volume: the tools offer the surfaces only
            logger.debug('viewport tools: no volume ref', exc_info=True)
            return None

    def _showVolumeById(self, ref, kind, ident, meshIds, centre):
        """Find by id on the volume (``select.byid``).  Local mode answers now;
        server mode answers the dialog (``showAnswer``) when the request comes back."""
        from foamflow.view.results.volume_refs import blockingOr
        params, show = self._byIdRequest(kind, ident, meshIds, centre)
        answer = blockingOr('select.byid', params, ref, show, owner=self, name='find by id')
        if answer is None:      # server mode: the answer follows
            return (self.tr('Looking up {} {}…').format(kind, ident), [])
        return answer

    def _byIdRequest(self, kind, ident, meshIds, centre):
        """``(params, show)`` of one find-by-id request on the volume.  ``show``
        draws the answer and returns ``(header, rows)``; in server mode it also
        hands them to the open dialog, unless a newer lookup was sent since
        (latest wins)."""
        params = {'kind': kind, 'ident': int(ident), 'meshIds': bool(meshIds)}
        self._findSeq = getattr(self, '_findSeq', 0) + 1
        seq = self._findSeq

        def show(result):
            if seq != self._findSeq:        # a newer lookup was sent: this answer is stale
                return None
            info = result.info
            if not info.get('found'):
                self.highlight.clear()
                self.refresh()
                if info.get('missing') == 'meshId':
                    answer = (self.tr('Mesh id {} is not in this object').format(ident), [])
                else:
                    answer = (self.tr('No {} {} (valid ids 0 … {})').format(
                        kind, info.get('index', ident), max(0, int(info.get('count', 0)) - 1)), [])
            else:
                where = tuple(info['where'])
                if kind == 'cell':
                    self.highlight.showCells(result.value)
                else:
                    self.highlight.showPoint(where)
                if centre:
                    self._centreOn(where)
                self.refresh()
                rows = [geo.FieldRow(name, where_, tuple(comps)) for name, where_, comps in info['rows']]
                answer = (self._idHeader(kind, int(info['index']), where), rows)
            dialog = self._findDialog
            if not localModeNow() and dialog is not None and hasattr(dialog, 'showAnswer'):
                try:
                    dialog.showAnswer(*answer)
                except RuntimeError:        # the dialog was closed and deleted meanwhile
                    self._findDialog = None
            return answer
        return params, show

    async def showByIdAsync(self, dataset, kind, ident, meshIds=False, centre=True):
        """``showById`` that waits for the answer (the API in server mode):
        ``(header, rows)`` of the lookup, never the 'Looking up' placeholder."""
        kind = 'point' if kind == 'point' else 'cell'
        from foamflow import volume_ops
        ref = volume_ops.refOf(dataset) if isinstance(dataset, volume_ops.VolumeRef) else None
        if ref is None:
            return self.showById(dataset, kind, ident, meshIds=meshIds, centre=centre)
        params, show = self._byIdRequest(kind, ident, meshIds, centre)
        answer = show(await volume_ops.request('select.byid', params, ref))
        if answer is None:      # a newer lookup superseded this one
            return (self.tr('Superseded by a newer lookup'), [])
        return answer

    def _frustumParams(self):
        renderer = self.renderer()
        x0, y0, w, h = geo.viewportRect(renderer)
        matrix = renderer.GetActiveCamera().GetCompositeProjectionTransformMatrix(w / h, -1.0, 1.0)
        return {'handle': f'select:{id(self):x}',
                'matrix': [matrix.GetElement(i, j) for i in range(4) for j in range(4)],
                'viewport': [x0, y0, w, h]}

    def _selectVolume(self, polygon):
        """Area selection through the depth on the volume (``select.frustum``)."""
        from foamflow.view.results.volume_refs import blockingOr
        ref = self._volumeRef()
        params = self._frustumParams()
        params['polygon'] = [[float(x), float(y)] for x, y in polygon]
        return blockingOr('select.frustum', params, ref,
                          lambda result: self._setSelection(VolumeSelection(ref, params['handle'], result)),
                          owner=self, name='select cells')

    async def selectPolygonAsync(self, polygon, visibleOnly=None):
        """``selectPolygon`` that waits for the selection (the API in server
        mode): the selection it made, as ``selection`` holds it after."""
        visibleOnly = self.selectVisibleOnly if visibleOnly is None else bool(visibleOnly)
        if visibleOnly or self._volumeRef() is None:
            return self.selectPolygon(polygon, visibleOnly)
        if self._tool in (TOOL_SELECT_RECT, TOOL_SELECT_POLYGON):
            self.cancelTool()
        from foamflow import volume_ops
        ref = self._volumeRef()
        params = self._frustumParams()
        params['polygon'] = [[float(x), float(y)] for x, y in polygon]
        result = await volume_ops.request('select.frustum', params, ref)
        return self._setSelection(VolumeSelection(ref, params['handle'], result))

    def openFindById(self):
        from foamflow.view.results.graphics.viewport_dialogs import FindByIdDialog
        sources = self.sources()
        if not sources:
            self._tell(self.tr('Nothing is displayed to search'))
            return None
        self._findDialog = FindByIdDialog(self._parentWidget(), sources, self.showById)
        self._findDialog.show()
        return self._findDialog

    # -- VIEW-14 area selection ---------------------------------------------------
    def startSelect(self, shape='rect'):
        name = TOOL_SELECT_POLYGON if shape == 'polygon' else TOOL_SELECT_RECT
        self._startTool(name, AreaSelectStyle(self.renderer(), shape, self.selectPolygon,
                                              self.cancelTool))
        self._prewarmCentres()
        self._tell(self.tr('Select: click the corners, Enter or right click closes (Esc cancels)')
                   if shape == 'polygon' else
                   self.tr('Select: drag a rectangle over the cells (Esc cancels)'))

    def selectionTargets(self, visibleOnly) -> list:
        """Datasets the selection reads: the displayed surfaces, or (through
        the depth) the internal mesh when there is one."""
        if not visibleOnly:
            mesh = getattr(self.graphic(), 'internalMesh', None)
            if mesh is not None and mesh.GetNumberOfCells():
                return [mesh]
        return [actor.GetMapper().GetDataSetInput() for _l, actor in self._displayedActors()]

    def _prewarmCentres(self):
        """FA-A57-7: compute the cell centres of the selection targets off the GUI
        thread while the user draws; the pick then reuses them.  A2.4 P4: the
        volume's centres are computed where the volume is held (``select.prepare``)."""
        volumeRef = getattr(self, '_volumeRef', None)
        ref = volumeRef() if volumeRef is not None and not self.selectVisibleOnly else None
        if ref is not None:
            from foamflow import volume_ops
            from foamflow.core_utils.tasks import spawn
            try:
                self._centresTask = spawn(volume_ops.request('select.prepare', {}, ref), owner=self,
                                          name='select-centres', report=False)
            except RuntimeError:     # no event loop (scripts): the pick computes them
                return None
            return self._centresTask
        try:
            targets = [d for d in self.selectionTargets(self.selectVisibleOnly) if d is not None]
        except Exception:   # noqa: BLE001 - nothing to warm; the pick computes them
            return None
        if not targets:
            return None
        from foamflow.core_utils.tasks import spawn
        from foamflow_core.vtk_threads import vtk_run_in_thread

        async def warm():
            for dataset in targets:
                await vtk_run_in_thread(geo.cellCentres, dataset)
        try:
            self._centresTask = spawn(warm(), owner=self, name='select-centres', report=False)
        except RuntimeError:     # no event loop (scripts): the pick computes them
            return None
        return self._centresTask

    def selectPolygon(self, polygon, visibleOnly=None):
        visibleOnly = self.selectVisibleOnly if visibleOnly is None else bool(visibleOnly)
        if self._tool in (TOOL_SELECT_RECT, TOOL_SELECT_POLYGON):
            self.cancelTool()            # gives the scene its own style back first
        if not visibleOnly and self._volumeRef() is not None:
            return self._selectVolume(polygon)      # A2.4 P4: where the volume is held
        renderer = self.renderer()
        zbuf = geo.zBuffer(renderer) if visibleOnly else None
        pieces = []
        for dataset in self.selectionTargets(visibleOnly):
            ids = geo.selectCellIds(renderer, dataset, polygon, visibleOnly, zbuf)
            if ids.size:
                pieces.append(geo.extractCells(dataset, ids))
        return self._setSelection(_append(pieces))

    def _setSelection(self, selection):
        self._releaseSelection()
        if selection is not None and selection.GetNumberOfCells() == 0:
            selection = None
        self.selection = selection
        count = self.selection.GetNumberOfCells() if self.selection is not None else 0
        if self.selection is None:
            self.highlight.clear()
        else:
            self.highlight.showCells(getattr(self.selection, 'surface', self.selection))
        self.refresh()
        self.selectionChanged.emit(self.selection)
        self._tell(self.tr('{} cells selected').format(count))
        self._showSelection()
        return self.selection

    def _releaseSelection(self):
        """A selection of the volume is kept where the volume is: let it go."""
        old = self.selection
        if isinstance(old, VolumeSelection):
            from foamflow.view.results.volume_refs import send
            send('select.release', {'handle': old.handle}, old.ref)

    def _showSelection(self):
        if self._parentWidget() is None:
            return
        from foamflow.view.results.graphics.viewport_dialogs import SelectionDialog
        if self._selectionDialog is None:
            self._selectionDialog = SelectionDialog(self._parentWidget())
            self._selectionDialog.extractRequested.connect(lambda: self.extractSelection())
            self._selectionDialog.clearRequested.connect(self.clearSelection)
        self._selectionDialog.setSummary(*self.selectionSummary())
        self._selectionDialog.show()
        self._selectionDialog.raise_()

    def selectionSummary(self):
        data = self.selection
        if data is None:
            return self.tr('Nothing selected'), []
        b = data.GetBounds()
        header = self.tr('{} cells, {} nodes; x {:.4g} … {:.4g}, y {:.4g} … {:.4g}, '
                         'z {:.4g} … {:.4g}').format(data.GetNumberOfCells(),
                                                     data.GetNumberOfPoints(), *b)
        if isinstance(data, VolumeSelection):
            return header, list(data.statistics)
        return header, geo.statistics(data)

    def extractSelection(self, path=None):
        """Write the selected cells (with every field) to a .vtu file."""
        if self.selection is None:
            return None
        if path is None:
            from PySide6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getSaveFileName(self._parentWidget(), self.tr('Extract selection'),
                                                  'selection.vtu', self.tr('VTK unstructured grid (*.vtu)'))
            if not path:
                return None
        if isinstance(self.selection, VolumeSelection):
            return self._extractVolumeSelection(path)
        from vtkmodules.vtkIOXML import vtkXMLUnstructuredGridWriter
        writer = vtkXMLUnstructuredGridWriter()
        writer.SetFileName(str(path))
        writer.SetInputData(self.selection)
        if not _wroteFile(writer, path):      # FA-A50-5: VTK only logs an unwritable path
            self._tell(self.tr('Could not write {}').format(path))
            return None
        self._tell(self.tr('Selection written to {}').format(path))
        return path

    def _extractVolumeSelection(self, path):
        """The server writes the selected cells of the volume (``select.export``)."""
        from foamflow.view.results.volume_refs import blockingOr
        selection = self.selection

        def written(result):
            if result.value is None:
                self._tell(self.tr('Could not write {}').format(path))
                return None
            self._tell(self.tr('Selection written to {}').format(path))
            return path
        return blockingOr('select.export', {'handle': selection.handle, 'path': str(path)}, selection.ref,
                          written, owner=self, name='extract selection')

    def clearSelection(self):
        self._releaseSelection()
        self.selection = None
        self.highlight.clear()
        if self._selectionDialog is not None:
            self._selectionDialog.setSummary(*self.selectionSummary())
        self.selectionChanged.emit(None)
        self.refresh()

    # -- VIEW-05 camera --------------------------------------------------------------
    def openCameraDialog(self):
        from foamflow.view.results.graphics.viewport_dialogs import CameraDialog
        saveView = None
        owner = self._owner
        if owner is not None and self.graphic() is not None and hasattr(owner, '_saveNamedView'):
            saveView = owner._saveNamedView
        setParallel = getattr(owner, '_setParallel', None) if self.graphic() is not None else None
        self._cameraDialog = CameraDialog(self._parentWidget(), self.renderer(), self.refresh,
                                          onAngle=self.setViewAngle, onSaveView=saveView,
                                          onParallel=setParallel)
        self._cameraDialog.show()
        return self._cameraDialog

    def setViewAngle(self, angle):
        angle = max(1.0, min(179.0, float(angle)))
        self.renderer().GetActiveCamera().SetViewAngle(angle)
        self._setOption(layers.VIEW_ANGLE_KEY, None if abs(angle - 30.0) < 1e-9 else repr(angle))
        self.refresh()

    # -- standard views / projection ---------------------------------------------------
    def standardView(self, key):
        owner = self._owner
        if owner is not None and hasattr(owner, '_setStandardView'):
            owner._setStandardView(key)
        else:
            from foamflow.base.render.scene import SceneManager
            SceneManager(self.renderer(), self._rw.interactor()).setStandardView(key)
            self.refresh()

    def fit(self):
        if hasattr(self._rw, 'fitCamera'):
            self._rw.fitCamera()
        else:
            self.renderer().ResetCamera()
            self.refresh()

    def toggleParallel(self):
        camera = self.renderer().GetActiveCamera()
        on = not camera.GetParallelProjection()
        owner = self._owner
        if owner is not None and self.graphic() is not None and hasattr(owner, '_setParallel'):
            owner._setParallel(on)
        else:
            camera.SetParallelProjection(1 if on else 0)
            self.refresh()
        return on

    # -- VIEW-30 view cube ---------------------------------------------------------------
    def setViewCube(self, on, persist=True):
        self.viewCube.setShown(bool(on))
        if persist:
            self._setOption(layers.VIEW_CUBE_KEY, 'true' if on else None)
        self.refresh()

    def toggleViewCube(self):
        self.setViewCube(not self.viewCube.shown())

    def openShortcuts(self):
        from foamflow.view.results.graphics.viewport_dialogs import ShortcutsDialog
        dialog = ShortcutsDialog(self._parentWidget(), [(k, t) for k, t, _m, _a in SHORTCUTS])
        dialog.show()
        return dialog

    def installShortcuts(self, widget):
        """Plain-letter shortcuts on the canvas (WidgetWithChildren, so a text
        field inside an overlay keeps its letters)."""
        from PySide6.QtGui import QKeySequence, QShortcut
        if self._shortcuts:
            return self._shortcuts
        for key, _text, method, args in SHORTCUTS:
            if method is None:
                continue
            shortcut = QShortcut(QKeySequence(key), widget)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setObjectName(f'results.viewportShortcut.{key}')
            shortcut.activated.connect(lambda m=method, a=args: getattr(self, m)(*a))
            self._shortcuts.append(shortcut)
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), widget)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.setEnabled(self._tool is not None)
        self._escape.activated.connect(self.cancelTool)
        return self._shortcuts

    def shortcut(self, key):
        for shortcut in self._shortcuts:
            if shortcut.objectName() == f'results.viewportShortcut.{key}':
                return shortcut
        return None

    # -- VIEW-21 stereo ---------------------------------------------------------------------
    def stereo(self) -> str:
        return self._stereo

    def setStereo(self, mode, persist=True) -> bool:
        try:
            self._stereo = layers.applyStereo(self.renderWindow(), mode)
        except layers.StereoUnavailable as exc:
            layers.applyStereo(self.renderWindow(), 'off')
            self._stereo = 'off'
            if persist:
                self._setOption(layers.STEREO_KEY, None)
            self._tell(str(exc))
            if self._parentWidget() is not None:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self._parentWidget(), self.tr('Stereo'), str(exc))
            self.refresh()
            return False
        if persist:
            self._setOption(layers.STEREO_KEY, None if self._stereo == 'off' else self._stereo)
        self.refresh()
        return True

    # -- VIEW-24 cursor readout ------------------------------------------------------------
    def setCursorReadout(self, on, remember=True):
        self.cursor.setEnabled(on)
        if remember:
            layers.setCursorReadoutEnabled(on)

    # -- graphic lifetime ---------------------------------------------------------------------
    def clearGraphicState(self):
        """The graphic is unbound: its measurements, highlights, stereo and
        view cube leave the shared canvas."""
        self.cancelTool()
        self.measurements.clear()
        self.highlight.clear()
        self._releaseSelection()
        self.selection = None
        if self._volumes is not None:
            self._volumes.release()
        if self._stereo != 'off':
            layers.applyStereo(self.renderWindow(), 'off')
            self._stereo = 'off'
        self.viewCube.setShown(False)

    def restoreOptions(self, graphic=None):
        """Re-apply the saved viewport options of the bound graphic."""
        graphic = graphic or self.graphic()
        if graphic is None:
            return
        options = graphic.renderOptions
        self.measurements.loadJson(options.get(layers.MEASURE_KEY, '[]'))
        stereo = options.get(layers.STEREO_KEY) or 'off'
        try:
            self._stereo = layers.applyStereo(self.renderWindow(), stereo)
        except layers.StereoUnavailable:
            self._stereo = layers.applyStereo(self.renderWindow(), 'off')
        self.viewCube.setShown(P.getBool(options, layers.VIEW_CUBE_KEY))
        angle = options.get(layers.VIEW_ANGLE_KEY)
        camera = self.renderer().GetActiveCamera()
        try:
            camera.SetViewAngle(max(1.0, min(179.0, float(angle))) if angle else 30.0)
        except (TypeError, ValueError):
            camera.SetViewAngle(30.0)

    # -- scene menu (Classic path) --------------------------------------------------------------
    def extendSceneMenu(self, menu):
        """Add the viewport tools to the view's scene context menu."""
        tr = self.tr
        views = None
        for action in menu.actions():
            sub = _liveMenu(action)
            if sub is not None and action.text() == tr('Views'):
                views = sub
        if views is None:
            views = menu.addMenu(tr('Views'))
        views.addSeparator()
        views.addAction(tr('Zoom to Box\tB'), self.startZoomBox).setObjectName('results.view.zoomBox')
        views.addAction(tr('Camera…\tC'), self.openCameraDialog).setObjectName('results.view.camera')
        cube = views.addAction(tr('View Cube\tV'))
        cube.setObjectName('results.view.viewCube')
        cube.setCheckable(True)
        cube.setChecked(self.viewCube.shown())
        cube.toggled.connect(self.setViewCube)
        stereoMenu = views.addMenu(tr('Stereo'))
        stereoMenu.setObjectName('results.view.stereo')
        for key, label in layers.STEREO_MODES:
            if key == 'crystaleyes' and not self.renderWindow().GetStereoCapableWindow():
                continue      # FA-A50-1: offered only when the window can do quad-buffer stereo
            act = stereoMenu.addAction(tr(label))
            act.setObjectName(f'results.view.stereo.{key}')
            act.setCheckable(True)
            act.setChecked(self._stereo == key)
            act.triggered.connect(lambda _c=False, k=key: self.setStereo(k))
        views.addAction(tr('Keyboard Shortcuts…\t?'), self.openShortcuts).setObjectName(
            'results.view.shortcuts')

        tools = menu.addMenu(tr('Measure and Pick'))
        tools.setObjectName('results.view.tools')
        tools.addAction(tr('Measure Distance\tD'), lambda: self.startMeasure('distance')).setObjectName(
            'results.view.measureDistance')
        tools.addAction(tr('Measure Angle\tA'), lambda: self.startMeasure('angle')).setObjectName(
            'results.view.measureAngle')
        clear = tools.addAction(tr('Clear Measurements\tShift+D'), self.clearMeasurements)
        clear.setObjectName('results.view.clearMeasurements')
        clear.setEnabled(bool(self.measurements.items()))
        tools.addSeparator()
        if self._owner is not None and hasattr(self._owner, 'setPickMode'):
            tools.addAction(tr('Field Values at a Point (probe click)\tQ'), self.startProbe).setObjectName(
                'results.view.probeTable')
        tools.addAction(tr('Find Cell / Node by ID…\tCtrl+G'), self.openFindById).setObjectName(
            'results.view.findById')
        tools.addSeparator()
        tools.addAction(tr('Select Cells in Rectangle\tR'), lambda: self.startSelect('rect')).setObjectName(
            'results.view.selectRect')
        tools.addAction(tr('Select Cells in Polygon\tL'), lambda: self.startSelect('polygon')).setObjectName(
            'results.view.selectPolygon')
        visible = tools.addAction(tr('Select Visible Surface Only'))
        visible.setObjectName('results.view.selectVisible')
        visible.setCheckable(True)
        visible.setChecked(self.selectVisibleOnly)
        visible.toggled.connect(lambda on: setattr(self, 'selectVisibleOnly', bool(on)))
        extract = tools.addAction(tr('Extract Selection…'), lambda: self.extractSelection())
        extract.setObjectName('results.view.extractSelection')
        extract.setEnabled(self.selection is not None)
        tools.addAction(tr('Clear Selection and Highlights\tShift+R'), self.clearSelection).setObjectName(
            'results.view.clearSelection')
        tools.addSeparator()
        cursor = tools.addAction(tr('Cursor Coordinates'))
        cursor.setObjectName('results.view.cursorReadout')
        cursor.setCheckable(True)
        cursor.setChecked(self.cursor.enabled())
        cursor.toggled.connect(self.setCursorReadout)
        return tools


def _append(pieces):
    from foamflow.volume_ops import _pick
    return _pick.appendCells(pieces)


def localModeNow() -> bool:
    from foamflow.view.results.volume_refs import localMode
    return localMode()


class VolumeSelection:
    """Cells selected through the depth (R11.14 A2.4 P4).  The cells stay where
    the volume is held; the window keeps their surface (the highlight), the
    counts, the bounds and the field statistics.  ``select.export`` writes them."""

    def __init__(self, ref, handle: str, result):
        import numpy as np
        info = result.info
        self.ref = ref
        self.handle = handle
        self.surface = result.value
        self.ids = np.asarray(info.get('ids', ()), dtype=np.int64)
        self._nCells = int(info.get('nCells', self.ids.size))
        self._nPoints = int(info.get('nPoints', 0))
        self._bounds = tuple(info.get('bounds') or (0.0, -1.0, 0.0, -1.0, 0.0, -1.0))
        self.statistics = list(info.get('statistics') or ())

    def GetNumberOfCells(self) -> int:
        return self._nCells

    def GetNumberOfPoints(self) -> int:
        return self._nPoints

    def GetBounds(self):
        return self._bounds


# ---------------------------------------------------------------------------
# hooks called from graphic_view.VisualReportView (one line each)
# ---------------------------------------------------------------------------
def install(view):
    """Build the canvas's ViewportTools, its shortcuts and the cursor readout."""
    try:
        rw = view._view
        tools = ViewportTools(rw, owner=view, labelParent=rw, parent=view)
        tools.installShortcuts(rw)
        tools.setCursorReadout(layers.cursorReadoutEnabled(), remember=False)
        view._viewportTools = tools
        return tools
    except Exception:
        logger.exception('viewport tools could not be installed')
        return None


def toolsOf(view):
    return getattr(view, '_viewportTools', None)


def _isAlive(obj) -> bool:
    """False for None or a Qt object whose C++ side is already deleted."""
    if obj is None:
        return False
    try:
        import shiboken6
        return bool(shiboken6.isValid(obj))
    except Exception:  # noqa: BLE001 - not a shiboken object
        return True


def _liveMenu(action):
    """``action.menu()`` when it is a live QMenu, else None (a submenu already deleted, as seen on
    2026-12-18: "(PySide6.QtWidgets.QMenu) already deleted" when the tools menu opened)."""
    try:
        if not _isAlive(action):
            return None
        sub = action.menu()
    except RuntimeError:
        return None
    return sub if _isAlive(sub) else None


def extendSceneMenu(view, menu):
    tools = toolsOf(view)
    if tools is not None and _isAlive(menu) and _isAlive(tools):
        try:
            tools.extendSceneMenu(menu)
        except RuntimeError as e:      # a Qt object of the menu went away while it was built
            logger.info('viewport tools menu not extended: %s', e)
        except Exception:
            logger.exception('viewport tools menu failed')


def restoreOptions(view):
    tools = toolsOf(view)
    if tools is not None:
        try:
            tools.restoreOptions()
        except Exception:
            logger.exception('viewport options restore failed')


def clearGraphicState(view):
    tools = toolsOf(view)
    if tools is not None:
        try:
            tools.clearGraphicState()
        except Exception:
            logger.exception('viewport options clear failed')


def _wroteFile(writer, path) -> bool:
    """FA-A50-5: True when ``writer.Write()`` really wrote ``path``: no error
    code, and a non-empty file whose time is this write's (as
    exporters.saveScreenshot checks)."""
    import time
    from pathlib import Path
    started = time.time()
    try:
        ok = bool(writer.Write()) and not writer.GetErrorCode()
        stat = Path(path).stat()
    except OSError:
        return False
    return ok and stat.st_size > 0 and stat.st_mtime >= started - 2.0


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402

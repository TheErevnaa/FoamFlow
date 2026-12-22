#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Graphics "+ New" menu and the custom ("More graphics") kinds (WP-C).

``NEW_GRAPHIC_MENU`` is the mockup's ``RNEW.Graphics`` table
(``foamflow-layout.html`` M:1044-1046) in its order and labels; each entry
dispatches to a backend that exists today:

=========================  ===============================================
entry                      backend
=========================  ===============================================
Contour / Vectors /        ``ResultsWorkspacePage._queueNewGraphic(preset)``
Pathlines / DPM / Mesh
Vortex cores (Q, λ2)       ``scene_tools.createVortexIsoSurface`` + the
                           iso value through ``update_scaffold``
Oil-flow (wall)            ``OilFlowDialog._apply`` (buildOilFlow)
Zone surfaces              ``ZonesPanel._apply`` (applyZoneOptions)
Load streamLine output     ``SetsVtkSource`` per postProcessing/sets dir
Mesh-quality fields        ``checkMesh -allGeometry -time <t>`` + ``mesh_quality_fields``
=========================  ===============================================

A custom kind opens the graphics editor on a NEW graphic (RG-94) with the
kind's Definition tab (``Definition``); Save draws it and adds it.
"""
from __future__ import annotations

import dataclasses
import logging

from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QMessageBox, QPushButton

from .graphic_editor_forms import EditorForm, combo

logger = logging.getLogger(__name__)

# (group, [(label, key)]) -- key: a workspace preset, or 'custom:<ck>'.
NEW_GRAPHIC_MENU = (
    ('On surfaces', (('Contour', 'contour'), ('Vectors', 'vectors'), ('Contour on mid-plane', 'midContour'), ('Vectors on mid-plane', 'midVectors'))),  # midX: register 591
    ('Lines and particles', (('Streamlines', 'pathlines'),
                             ('Particle tracks (DPM)', 'particleTracks'))),
    ('More graphics', (('Vortex cores (Q, λ2)', 'custom:vortex'),
                       ('Oil-flow (wall) pathlines', 'custom:oil'),
                       ('Zone surfaces', 'custom:zone'),
                       ('Load streamLine output', 'custom:loadfo'),
                       ('Mesh-quality fields', 'custom:mqf'),
                       ('Mesh display', 'mesh'))),
)
# Mockup mqf "Fields" -> the written field name (``mesh_quality_fields.FIELDS``; W4-GFX-D10:
# v13 checkMesh has no -writeFields, the fields are written by FoamFlow).
MESH_QUALITY_FIELDS = (('nonOrthoAngle', 'nonOrthoAngle'), ('skewness', 'skewness'),
                       ('cellAspectRatio', 'aspectRatio'), ('cellVolume', 'cellVolume'),
                       ('cellDeterminant', 'cellDeterminant'), ('faceWeight', 'faceWeight'))


# W4-GFX-G1: the postProcessing/sets directory names a loadfo graphic draws
# (comma-separated); absent = every directory (graphics saved before Wave 4).
SETS_VTK_DIRS = 'setsVtk.dirs'


def setsVtkDirs(renderOptions) -> list[str]:
    text = (renderOptions or {}).get(SETS_VTK_DIRS) or ''
    return [n for n in (s.strip() for s in text.split(',')) if n]


def chosenSetsDirs(setsDirs, renderOptions) -> list:
    """The discovered sets directories a graphic draws: the persisted choice,
    or all of them when none was stored."""
    names = setsVtkDirs(renderOptions)
    return [d for d in setsDirs if d.name in names] if names else list(setsDirs)


def populateNewGraphicMenu(menu, workspace) -> list:
    """Fill ``menu`` with the grouped entries; returns the actions in order."""
    actions = []
    for group, entries in NEW_GRAPHIC_MENU:
        from .scaffold_actions import addTitledSection; addTitledSection(menu, menu.tr(group))  # noqa: E702
        for label, key in entries:
            action = menu.addAction(menu.tr(label))
            action.setObjectName('results.new.graphic.' + key.split(':', 1)[-1])  # W4-GFX: <ck>
            action.setData(key)
            action.triggered.connect(lambda _c=False, k=key: runNewGraphic(workspace, k))
            actions.append(action)
    _gateMenuOnce(menu)     # FA-A47-2; RG-92: the entries are read from the menu when it opens
    syncNewGraphicEntries(actions)
    return actions


def entryHasData(key: str) -> bool:
    """False only when the open case is known to hold nothing the entry could draw."""
    if key not in DATA_GATED_KEYS:
        return True
    try:
        from foamflow.services.results import result_files
        if not result_files.has_case():
            return True
        root = result_files.case_root()
        if key == 'particleTracks':
            from foamflow.base.render import particle_io
            return bool(particle_io.caseClouds(root))
        if key == 'custom:zone':     # OLD-P3-D5: what ZonesPanel lists (cellZones / faceZones, every region)
            from foamflow.base.render.zones_core import discoverAllRegionZones
            return bool(discoverAllRegionZones(root))
        from foamflow.base.render.sources import SetsVtkSource
        return bool(list(SetsVtkSource.discover(result_files.post_processing_root())))
    except Exception:
        logger.debug('new-graphic data gate unreadable', exc_info=True)
        return True


def syncNewGraphicEntries(actions) -> None:
    """Hide the entries whose data the open case does not have."""
    for action in actions:
        key = action.data()
        if key in DATA_GATED_KEYS:
            action.setVisible(entryHasData(key))


def runNewGraphic(workspace, key: str):
    """Dispatch one menu entry (see the module docstring)."""
    if not key.startswith('custom:'):
        (workspace._quickOnMidPlane(key[3:].lower()) if key.startswith('mid') else workspace._queueNewGraphic(key))
        return None
    ck = key.split(':', 1)[1]
    graphic, times = newCustomGraphic(workspace, ck)
    if graphic is None:
        QMessageBox.warning(workspace, workspace.tr('New graphic'),
                            workspace.tr('No results to display yet.'))
        return None
    from .graphic_editor import CUSTOM_KINDS, GraphicEditor
    editor = GraphicEditor(workspace)
    editor.loadNew(graphic, times, kind='custom', customKind=ck)
    if hasattr(workspace, '_commitGraphicCreated'):
        editor.saved.connect(lambda g: workspace._startTask(workspace._commitGraphicCreated(g, 'custom', itemsReady=True)))
    if hasattr(workspace, '_showEditor'):
        dialog = workspace._showEditor(editor, workspace.tr(CUSTOM_KINDS[ck]))
        if dialog is not None and hasattr(dialog, 'finished'):
            dialog.finished.connect(lambda *_a: _dropUnsaved(workspace, editor))
    return editor


def _embedded(dialog):
    from PySide6.QtCore import Qt
    dialog.setWindowFlags(Qt.WindowType.Widget)
    dialog.setModal(False)
    dialog.setVisible(False)
    return dialog


def _shownGraphic(workspace):
    viewport = getattr(workspace, '_viewport', None)
    try:
        view = viewport.currentView() if viewport is not None else None
    except Exception:
        view = None
    return getattr(view, '_graphic', None)


async def runNow(editor, ck: str, **options):
    """Run one custom backend now (the Quality tab's Generate button)."""
    definition = Definition(editor, ck)
    if ck == 'mqf' and 'fields' in options:
        definition._chosenFields = list(options['fields'])
    problems = definition.inputProblems()
    if problems:
        editor._message.setText('; '.join(problems))
        return False
    return bool(await getattr(definition, '_apply_' + ck)())


class Definition:
    """The Definition tab of one custom kind: builds its rows, then applies."""

    def __init__(self, editor, ck: str):
        self._editor = editor
        self._ck = ck
        self._graphic = editor.graphic()
        self._panel = None
        self._chosenFields = None
        self.widgets: dict = {}
        self.ran: list = []          # what apply() did (for the caller / tests)

    # -- build ---------------------------------------------------------------
    def build(self, f: EditorForm) -> None:
        getattr(self, '_build_' + self._ck)(f)

    def _build_vortex(self, f):
        method = combo('vortexMethod', (('Q', 'Q-criterion'), ('lambda2', 'λ2')),
                       self._graphic.renderOptions.get('custom.vortex.method', 'Q'), self._editor)
        value = QLineEdit(self._graphic.renderOptions.get('custom.vortex.value', ''),
                          self._editor)
        value.setObjectName('results.graphicEditor.vortexValue')
        value.setPlaceholderText('10% of max')      # FA-RR3-4: Q scales like lambda2
        method.currentIndexChanged.connect(
            lambda *_: value.setPlaceholderText('10% of max'))
        smooth = QCheckBox(self._editor.tr('Smooth the surface'), self._editor)
        smooth.setObjectName('results.graphicEditor.vortexSmooth')
        smooth.setChecked(self._graphic.renderOptions.get('custom.vortex.smooth') == 'true')
        f.row('Method', method)
        f.row('Iso-value', value)
        f.row('Smooth', smooth)
        f.info('Field', lambda: 'Q, a collateral field' if method.currentData() == 'Q'
               else 'Lambda2 = -λ2 (OpenFOAM 13 convention: vortex cores are > 0)')
        self.widgets.update(method=method, value=value, smooth=smooth)

    def _build_oil(self, f):
        from foamflow.view.results.graphics.oil_flow_dialog import OilFlowDialog
        self._panel = _embedded(OilFlowDialog(self._editor, self._graphic,
                                              self._editor._sceneManager()))
        f.row('Walls', self._panel._patch)
        f.row('Seeds', self._panel._seeds)
        f.row('Max steps', self._panel._maxSteps)
        f.info('Follows', 'Wall shear stress (wallShearStress), along the wall')

    def _build_zone(self, f):
        from foamflow.view.results.graphics.zones_panel import ZonesPanel
        self._panel = _embedded(ZonesPanel(self._editor, self._graphic,
                                           self._editor._sceneManager()))
        if self._panel._list.count():
            f.row('Zones', self._panel._list)
        else:
            f.info('Zones', 'No cell zones in this case')
        f.info('Draws', 'The outer faces of each zone')

    def _build_loadfo(self, f):
        box = QComboBox(self._editor)
        box.setObjectName('results.graphicEditor.functionObject')
        chosen = setsVtkDirs(self._graphic.renderOptions)        # W4-GFX-G1
        for path in self._setsDirs():
            box.addItem(f'{path.name} · {path}', str(path))
            if path.name in chosen:
                box.setCurrentIndex(box.count() - 1)
        if box.count():
            f.row('Function object', box)
        else:
            f.info('Function object', 'No postProcessing/sets VTK output in this case')
        self.widgets['functionObject'] = box

    def _build_mqf(self, f):
        boxes = []
        stored = (self._graphic.renderOptions.get('custom.mqf.fields')
                  or 'nonOrthoAngle,skewness').split(',')
        for label, keyword in MESH_QUALITY_FIELDS:
            box = QCheckBox(label, self._editor)
            box.setObjectName(f'results.graphicEditor.mqf.{label}')
            box.setProperty('keyword', keyword)
            box.setChecked(keyword in stored)
            boxes.append(box)
        f.row('Fields', boxes[:3])
        f.row('', boxes[3:])
        write = QPushButton(self._editor.tr('Write the fields now'), self._editor)
        write.setObjectName('results.graphicEditor.mqfWrite')
        write.clicked.connect(lambda: self._editor._startCustom(
            'mqf', fields=self.chosenFields()))
        dialog = QPushButton(self._editor.tr('Mesh Quality…'), self._editor)
        dialog.setObjectName('results.graphicEditor.mqfDialog')
        dialog.clicked.connect(self._editor._openMeshQualityDialog)
        f.row('Generate', [write, dialog])
        self.widgets['fields'] = boxes

    def chosenFields(self) -> list[str]:
        if self._chosenFields is not None:
            return list(self._chosenFields)
        return [b.property('keyword') for b in self.widgets.get('fields', []) if b.isChecked()]

    # -- validate / apply ------------------------------------------------------
    def inputProblems(self) -> list[str]:
        tr = self._editor.tr
        if self._ck == 'vortex':
            text = self.widgets['value'].text().strip()
            if text:
                try:
                    float(text)
                except ValueError:
                    return [tr('Iso-value: "{}" is not a number').format(text)]
        if self._ck == 'mqf' and not self.chosenFields():
            return [tr('Fields: tick at least one field')]
        if self._ck == 'loadfo' and not self.widgets['functionObject'].count():
            return [tr('Function object: no streamLine output to read')]
        return []

    async def apply(self) -> bool:
        problems = self.inputProblems()
        if problems:
            self._editor._message.setText('; '.join(problems))
            return False
        self._graphic.renderOptions['custom.kind'] = self._ck
        return bool(await getattr(self, '_apply_' + self._ck)())

    async def _apply_vortex(self):
        # S6A S6-3: the iso-value is stored through results.graphic_edit.surface_iso_set
        from foamflow.view.results.graphics import scene_tools
        method = self.widgets['method'].currentData()
        text = self.widgets['value'].text().strip()
        options = self._graphic.renderOptions
        options['custom.vortex.method'] = method
        options['custom.vortex.value'] = text
        from foamflow.services.results.vortex_fields import Lambda2Error
        try:
            scaffold = await scene_tools.createVortexIsoSurface(
                self._editor, self._graphic, method, **({'value': text} if text or method != 'Q' else {}))
        except Lambda2Error as exc:   # W4-GFX-D9: a typed refusal, not an empty surface
            self._editor._message.setText(self._editor.tr('{}: {}').format('Q' if method == 'Q' else 'λ2', exc))
            return False
        if scaffold is None:
            return False
        if text and text != scaffold.isoValues:
            # S6A S6-3: update_scaffold(scaffold, replace(scaffold, isoValues=text))
            await _gfx.surface_iso_set(scaffold, text)   # S6A S6-3
        await self._addToGraphic(scaffold)
        self._applySmooth(scaffold.uuid)
        self.ran.append(('vortex', method, text or scaffold.isoValues))
        return True

    def _applySmooth(self, scaffoldUuid):
        """Vortex "Smooth": ``surface.smooth`` on the iso-surface's display
        item, which DisplayControl._smoothSurface reads (vtkWindowedSincPolyDataFilter)."""
        from .graphic_editor import _keep
        on = 'true' if self.widgets['smooth'].isChecked() else 'false'
        _keep(self._graphic.renderOptions, 'custom.vortex.smooth', on, 'false')
        item = (getattr(self._graphic, 'displayItems', None) or {}).get(scaffoldUuid)
        if item is not None:
            _keep(item.properties, 'surface.smooth', on, 'false')
        return item

    async def _addToGraphic(self, scaffold):
        """Draw the new surface in this graphic (as GraphicDialog does)."""
        from foamflow.base.graphic.display_item import DisplayItem
        graphic = self._graphic
        if graphic.hasScaffold(scaffold.uuid) or getattr(graphic, 'polyMesh', None) is None:
            return
        dataSet = await scaffold.getDataSet(graphic.polyMesh)
        await _addAndScale(graphic, DisplayItem(scaffoldUuid=scaffold.uuid, dataSet=dataSet))

    async def _apply_oil(self):
        if self._panel._scene is None:
            self._panel._scene = self._editor._sceneManager()
        if self._panel._scene is None:
            self._editor._message.setText(self._editor.tr(
                'Show the graphic in the view to draw the oil-flow lines.'))
            return False
        result = self._panel._apply()
        if hasattr(result, '__await__'):
            await result
        self.ran.append(('oil', self._panel._patch.currentData()))
        return True

    async def _apply_zone(self):
        if self._panel._scene is None:
            self._panel._scene = self._editor._sceneManager()
        if self._panel._scene is None:
            self._editor._message.setText(self._editor.tr(
                'Show the graphic in the view to draw its zones.'))
            return False
        self._panel._apply()
        self.ran.append(('zone', self._graphic.renderOptions.get('zones.visible', '')))
        return True

    async def _apply_loadfo(self):
        from pathlib import Path

        from foamflow.base.render.sources import SetsVtkSource
        from foamflow.openfoam.solver_field import getSolverFieldName
        # S6A S6-3: the graphic is saved through results.graphic_edit.save
        view = self._editor._currentView()
        scene = getattr(view, '_sceneManager', None)
        if scene is None:
            self._editor._message.setText(self._editor.tr(
                'Show the graphic in the view to draw the streamLine output.'))
            return False
        setsDir = Path(self.widgets['functionObject'].currentData())
        key = f'setsVtk:{setsDir.name}'
        item = SetsVtkSource(setsDir, name=key)
        scene.addItem(key, item)
        item.setColorField(getSolverFieldName(self._graphic.field),
                           getattr(view, '_lookupTable', None))
        from foamflow.view.results.graphics import graphic_eye
        graphic_eye.takeSceneRange(self._graphic, item)
        if hasattr(view, '_updateLookupTable'):
            view._updateLookupTable()
        self._graphic.renderOptions['setsVtk.enabled'] = 'true'
        self._graphic.renderOptions[SETS_VTK_DIRS] = setsDir.name    # W4-GFX-G1: the choice persists
        _gfx.save(self._graphic)   # S6A S6-3: results.graphic_edit.save
        refresh = getattr(getattr(view, '_view', None), 'refresh', None)
        if refresh is not None:
            refresh()
        self.ran.append(('loadfo', setsDir.name))
        return True

    async def _apply_mqf(self):
        # W4-GFX-D10: OpenFOAM 13 checkMesh rejects -writeFields; run the v13
        # command checkMesh -allGeometry and write the fields from the mesh with
        # the v13 meshCheck formulas, cross-checked against v13's printed values.
        from foamflow.services.results import mesh_quality_fields
        from foamflow.services.results import result_files
        from foamflow.services.results.results_service import ResultsService
        fields = self.chosenFields()
        self._graphic.renderOptions['custom.mqf.fields'] = ','.join(fields)
        args = mesh_quality_fields.CHECKMESH_ARGS(self._graphic.time)
        try:
            # S6A S6-3: checkMesh + the fields written + fields_written, as one operation
            await _gfx.call_async('results.graphic_edit.quality_fields_write',
                                  {'time': self._graphic.time, 'fields': list(fields)})
            del result_files, ResultsService     # (kept imports: the operation uses them)
            await self._graphic.updatePolyMesh()
        except Exception as exc:
            logger.exception('mesh-quality fields failed')
            self._editor._message.setText(self._editor.tr(
                'Mesh-quality field generation failed: {}').format(exc))
            return False
        self.ran.append(('mqf', args))
        return True

    def _setsDirs(self):
        try:
            from foamflow.base.render.sources import SetsVtkSource
            from foamflow.services.results import result_files
            return list(SetsVtkSource.discover(result_files.post_processing_root()))
        except Exception:
            logger.debug('streamLine output discovery failed', exc_info=True)
            return []


# --------------------------------------------------------------------------- #
# W4-GFX-L1 (Phase E): apply a custom kind headless, from renderOptions only.
#
# ``Definition`` (above) reads its Qt widgets; an API edit of a custom option
# (results().graphics.set(..., {'custom': {...}})) changes only renderOptions.
# ``applyCustomKind`` rebuilds the kind's scene items from renderOptions alone,
# so the Results page can re-apply after an API update (the page-side call is an
# integration item; see register_proposals W4-GFX-L1) and tests run without the
# page.  It never saves the graphic and never shows a dialog; a refusal raises
# ``CustomKindError`` (or the backend's typed error: Lambda2Error,
# OilFlowError, MeshQualityError).
#
#   vortex  the graphic's own vortex iso-surface (an IsoSurface on Q / lambda2
#           among its display items) moves to custom.vortex.value; without one
#           a new surface is created and drawn (as Definition does); lambda2
#           values are checked against the field (Lambda2Error); smooth goes to
#           the display item's surface.smooth
#   oil     oilflow.on 'false' clears the lines; otherwise traces from oilflow.*
#   zone    applyZoneOptions(graphic, scene) from zones.visible
#   loadfo  the setsVtk.dirs directories (chosenSetsDirs) as setsVtk:<dir> items
#   mqf     checkMesh -allGeometry + the custom.mqf.fields at graphic.time
# --------------------------------------------------------------------------- #
import hashlib as _hashlib  # noqa: E402

CUSTOM_OPTION_PREFIXES = ('custom.', 'oilflow.', 'zones.', 'setsVtk.')


class CustomKindError(RuntimeError):
    """A custom kind cannot be applied from its stored options; says why."""


def customOptionsDigest(graphic) -> str:
    """Digest of the options applyCustomKind reads (the page re-applies only when
    it changed; a time switch alone does not change it)."""
    opts = graphic.renderOptions
    rows = sorted((k, str(v)) for k, v in opts.items() if k.startswith(CUSTOM_OPTION_PREFIXES))
    return _hashlib.sha1(repr(rows).encode('utf-8')).hexdigest()


async def applyCustomKind(graphic, sceneManager, parent=None, *, lookupTable=None) -> bool:
    """(Re)build the scene items of ``graphic``'s custom kind from renderOptions.
    False when the graphic has no custom kind."""
    ck = graphic.renderOptions.get('custom.kind', '')
    if not ck:
        return False
    fn = _HEADLESS.get(ck)
    if fn is None:
        raise CustomKindError(f'unknown custom kind {ck!r}')
    if sceneManager is None and ck in ('oil', 'zone', 'loadfo'):
        raise CustomKindError(f'{ck}: the graphic is not shown in a view')
    return bool(await fn(graphic, sceneManager, parent, lookupTable))


_VORTEX_FIELDS = {'Q': 'Q', 'lambda2': 'lambda2'}


def vortexScaffoldOf(graphic, method: str):
    """The vortex iso-surface ``graphic`` draws for ``method`` (the last one), or None."""
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    codeName = _VORTEX_FIELDS.get(method)
    found = None
    for uuid in list(getattr(graphic, 'displayItems', {}) or {}):
        scaffold = ScaffoldsDB().findScaffold(uuid)
        if (isinstance(scaffold, IsoSurface) and str(getattr(scaffold.field, 'codeName', '')) == codeName
                and str(scaffold.name).startswith(f'{codeName}-iso')):
            found = scaffold
    return found


async def _headless_vortex(graphic, scene, parent, lookupTable):
    # S6A S6-3: the iso-value is stored through results.graphic_edit.surface_iso_set
    from foamflow.view.results.graphics import scene_tools
    from .graphic_editor import _keep
    opts = graphic.renderOptions
    method = opts.get('custom.vortex.method', 'Q')
    if method not in _VORTEX_FIELDS:
        raise CustomKindError(f'vortex: method {method!r} is not Q or lambda2')
    text = str(opts.get('custom.vortex.value', '') or '').strip()
    if text:
        try:
            float(text)
        except ValueError:
            raise CustomKindError(f'vortex: iso-value {text!r} is not a number') from None
    scaffold = vortexScaffoldOf(graphic, method)
    if scaffold is None:
        scaffold = await scene_tools.createVortexIsoSurface(
            parent, graphic, method, **({'value': text} if text or method != 'Q' else {}))
        if scaffold is None:
            raise CustomKindError(f'vortex: the {method} field is not available')
        if text and text != scaffold.isoValues:
            await _gfx.call_async('results.graphic_edit.surface_iso_set',
                                  {'scaffold': scaffold, 'iso_values': text})
        await _drawScaffold(graphic, scaffold)
    else:
        iso = (text or scaffold.isoValues) if method == 'Q' else await scene_tools._lambda2IsoValue(graphic, text or None)
        if iso != scaffold.isoValues:
            await _gfx.surface_iso_set(scaffold, iso)   # S6A S6-3
    item = (getattr(graphic, 'displayItems', None) or {}).get(scaffold.uuid)
    if item is not None:
        _keep(item.properties, 'surface.smooth',
              'true' if opts.get('custom.vortex.smooth') == 'true' else 'false', 'false')
    return True


async def _drawScaffold(graphic, scaffold):
    from foamflow.base.graphic.display_item import DisplayItem
    if graphic.hasScaffold(scaffold.uuid) or getattr(graphic, 'polyMesh', None) is None:
        return
    dataSet = await scaffold.getDataSet(graphic.polyMesh)
    await _addAndScale(graphic, DisplayItem(scaffoldUuid=scaffold.uuid, dataSet=dataSet))


async def _addAndScale(graphic, item):
    """Add the surface, and let the colours cover its values (RG-179: the scale stayed at 0 to 1)."""
    await _gfx.item_add(graphic, item)   # S6A S6-3
    if hasattr(graphic, 'getValueRange'):
        graphic.rangeMin, graphic.rangeMax = graphic.getValueRange(graphic.useNodeValues, graphic.relevantScaffoldsOnly)
        await _gfx.apply(graphic)


async def _headless_oil(graphic, scene, parent, lookupTable):
    from foamflow.view.results.graphics import oil_flow_dialog as ofd
    if graphic.renderOptions.get(ofd.OILFLOW_ON) == 'false':
        ofd.clearOilFlow(scene)
        return True
    if not graphic.renderOptions.get('oilflow.patch'):
        raise CustomKindError('oil: no wall patch chosen (oilflow.patch)')
    await ofd.drawOilFlowFromOptions(graphic, scene)
    return True


async def _headless_zone(graphic, scene, parent, lookupTable):
    from foamflow.view.results.graphics.zones_panel import applyZoneOptions
    applyZoneOptions(graphic, scene)
    return True


async def _headless_loadfo(graphic, scene, parent, lookupTable):
    from foamflow.base.render.sources import SetsVtkSource
    from foamflow.openfoam.solver_field import getSolverFieldName
    from foamflow.services.results import result_files
    dirs = chosenSetsDirs(SetsVtkSource.discover(result_files.post_processing_root()),
                          graphic.renderOptions)
    if not dirs:
        raise CustomKindError('loadfo: the chosen streamLine output is not in postProcessing')
    wanted = {f'setsVtk:{d.name}' for d in dirs}
    for key in list(scene.items()):
        if str(key).startswith('setsVtk:') and key not in wanted:
            scene.removeItem(key)
    for setsDir in dirs:
        key = f'setsVtk:{setsDir.name}'
        scene.removeItem(key)
        item = SetsVtkSource(setsDir, name=key)
        scene.addItem(key, item)
        item.setColorField(getSolverFieldName(graphic.field), lookupTable)
    return True


async def _headless_mqf(graphic, scene, parent, lookupTable):
    from foamflow.services.results import mesh_quality_fields, result_files
    from foamflow.services.results.results_service import ResultsService
    fields = [f for f in (graphic.renderOptions.get('custom.mqf.fields')
                          or 'nonOrthoAngle,skewness').split(',') if f]
    await _gfx.call_async('results.graphic_edit.quality_fields_write', {'time': graphic.time, 'fields': list(fields)})
    del result_files, ResultsService, mesh_quality_fields     # S6A S6-3 (the operation uses them)
    await graphic.updatePolyMesh()
    return True


_HEADLESS = {'vortex': _headless_vortex, 'oil': _headless_oil, 'zone': _headless_zone,
             'loadfo': _headless_loadfo, 'mqf': _headless_mqf}


# --------------------------------------------------------------------------- #
# W4-GFX-L1 (Phase E): re-apply a custom kind after an API edit.
#
# ``CustomReapplier(viewportHost, parent, report)`` listens to
# GraphicsDB.reportUpdated (the results API's commit announces every edit
# there).  When the updated graphic is the one the viewport shows and the
# digest of its custom options (customOptionsDigest) differs from the last one
# applied, it schedules applyCustomKind on the shown view's scene; a refusal goes
# to ``report(text)`` and nothing is drawn in its place.  A time switch alone
# does not change the digest, so it never re-applies (refreshOilFlow covers oil).
# The editor's Definition.apply records its digest, so a GUI edit is not applied
# twice.  The Results page creates one reapplier for its viewport and calls
# ``attach()`` (``detach()`` on close): see register_proposals W4-GFX-L1.
# --------------------------------------------------------------------------- #
_appliedDigests: dict = {}           # str(graphic uuid) -> digest last applied / seen


def noteCustomApplied(graphic) -> None:
    _appliedDigests[str(graphic.uuid)] = customOptionsDigest(graphic)


_definitionApplyUnrecorded = Definition.apply


async def _definitionApplyRecorded(self) -> bool:
    ok = await _definitionApplyUnrecorded(self)
    if ok:
        noteCustomApplied(self._graphic)
    return ok


Definition.apply = _definitionApplyRecorded


class CustomReapplier:
    def __init__(self, viewportHost, parent=None, report=None):
        self._viewport = viewportHost
        self._parent = parent
        self._report = report or (lambda text: logger.warning('custom graphic: %s', text))
        self._tasks: set = set()
        self._attached = False
        self.ran: list = []           # (uid, ok) per re-apply (callers / tests)

    @staticmethod
    def _db():
        from foamflow.base.graphic.graphics_db import GraphicsDB
        return GraphicsDB()

    def attach(self) -> None:
        if self._attached:
            return
        db = self._db()
        for graphic in db.getVisualReports().values():
            if graphic.renderOptions.get('custom.kind'):
                _appliedDigests.setdefault(str(graphic.uuid), customOptionsDigest(graphic))
        db.reportUpdated.asyncConnect(self._updated)
        db.reportAdded.asyncConnect(self._added)
        self._attached = True

    def detach(self) -> None:
        if not self._attached:
            return
        db = self._db()
        for signal, fn in ((db.reportUpdated, self._updated), (db.reportAdded, self._added)):
            try:
                signal.disconnect(fn)
            except AssertionError:
                pass
        for task in list(self._tasks):
            task.cancel()
        self._attached = False

    def pending(self) -> list:
        return [t for t in self._tasks if not t.done()]

    async def _added(self, uid) -> None:
        graphic = self._db().getVisualReports().get(uid)
        if graphic is not None:
            noteCustomApplied(graphic)

    async def _updated(self, uid) -> None:
        import asyncio
        graphic = self._db().getVisualReports().get(uid)
        if graphic is None or not graphic.renderOptions.get('custom.kind'):
            return
        key, digest = str(uid), customOptionsDigest(graphic)
        if _appliedDigests.get(key) == digest:
            return
        if getattr(self._viewport, 'currentGraphicUid', None) != uid:
            _appliedDigests[key] = digest       # not shown: the next view builds from the options
            return
        _appliedDigests[key] = digest
        task = asyncio.ensure_future(self._apply(graphic))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _apply(self, graphic) -> None:
        view = self._viewport.currentView() if hasattr(self._viewport, 'currentView') else None
        scene = getattr(view, '_sceneManager', None)
        try:
            await applyCustomKind(graphic, scene, self._parent,
                                  lookupTable=getattr(view, '_lookupTable', None))
            self.ran.append((graphic.uuid, True))
            refresh = getattr(getattr(view, '_view', None), 'refresh', None)
            if refresh is not None:
                refresh()
        except Exception as exc:  # noqa: BLE001 - reported, never drawn as an empty view
            self.ran.append((graphic.uuid, False))
            self._report(f'{graphic.name}: {exc}')


# P4 gfxb GFX-22: swirling strength (a third vortex method) and colour by
# helicity / normalised helicity -- see vortex_swirl.
from . import vortex_swirl as _vortex_swirl  # noqa: E402

import sys as _sys  # noqa: E402

_vortex_swirl.install(_sys.modules[__name__])


def gateDataEntries(menu) -> None:
    """OLD-P3-D3: give a Classic menu the FA-A47-2 data gate (entries keyed by
    ``action.data()``), synced now and each time the menu opens."""
    menu.aboutToShow.connect(lambda: syncNewGraphicEntries(menu.actions()))
    syncNewGraphicEntries(menu.actions())


def gateDataEntry(action, key: str):
    """OLD-P3-D3: key one menu entry and hide it when the case has no data for it."""
    action.setData(key)
    syncNewGraphicEntries([action])
    return action


# OLD-P3-D4: canvas slots (the Results action bar's 'view' entries) that need
# case data, keyed like the New graphic entries so syncNewGraphicEntries gates them.
VIEW_SLOT_DATA = {'_loadSetsVtk': 'custom:loadfo', '_openZonesPanel': 'custom:zone'}
# The entry keys syncNewGraphicEntries gates (FA-A47-2, OLD-P3-D5 zones).
DATA_GATED_KEYS = ('particleTracks', 'custom:loadfo', 'custom:zone')


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# --------------------------------------------------------------------------- #
# RG-92 / RG-94 (Results check 2026-12-21).  RG-92: one New menu is cleared and
# filled again for every Results page, so a list of its entries kept from the
# first fill holds deleted objects; the gate reads the menu's own entries each
# time it opens and is connected once per menu.  RG-94: a New entry of "More
# graphics" makes a graphic of its own.  The editor creates it (loadNew): Save
# reads its mesh, shows it (its lines, zones and files are items of the shown
# view) and runs the kind; a refused Save puts the earlier view back.
# --------------------------------------------------------------------------- #
#: name prefix of a new custom graphic
CUSTOM_NAME_PREFIX = {'vortex': 'vortex-cores', 'oil': 'oil-flow', 'zone': 'zones',
                      'loadfo': 'streamline-output', 'mqf': 'mesh-quality'}


def _gateMenuOnce(menu) -> None:
    if menu.property('newGraphicGate'):
        return
    menu.setProperty('newGraphicGate', True)
    menu.aboutToShow.connect(lambda: syncNewGraphicEntries(menu.actions()))


def newCustomGraphic(workspace, ck: str):
    """``(graphic, times)``: a new graphic of custom kind ``ck``, not yet in the
    project, at the time of the shown graphic (else the latest); ``(None, [])``
    when the case has no results (zones need the mesh only)."""
    from uuid import uuid4

    from foamflow.base.graphic.graphic import Graphic
    from foamflow.base.graphic.graphic_kind import stampKind
    from foamflow.base.graphic.graphics_db import GraphicsDB
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    times = list(WorkflowAPIFacade.instance().get_times() or ())
    if not times:
        if ck != 'zone':
            return None, []
        times = ['0']
    graphic = Graphic(uuid=uuid4(), name=GraphicsDB().getNewGraphicName(CUSTOM_NAME_PREFIX[ck]))
    shown = str(getattr(_shownGraphic(workspace), 'time', '') or '')
    graphic.time = shown if shown in times else times[-1]
    graphic.fieldDisplayName = graphic.getDefaultFieldDisplayName()
    stampKind(graphic, 'custom', ck)
    return graphic, times


def _viewState(workspace) -> list:
    """The uids on screen, the shown graphic first."""
    viewport = getattr(workspace, '_viewport', None)
    first = getattr(viewport, 'currentGraphicUid', None)
    uids = list(viewport.activeGraphicUids()) if hasattr(viewport, 'activeGraphicUids') else []
    return ([first] if first is not None else []) + [u for u in uids if u != first]


def _restoreView(workspace, uids) -> None:
    from foamflow.base.graphic.graphics_db import GraphicsDB
    viewport = workspace._viewport
    stored = GraphicsDB().getVisualReports()
    graphics = [stored[u] for u in uids if u in stored]
    if not graphics:
        viewport.clear()
        return
    viewport.showGraphic(graphics[0])
    for graphic in graphics[1:]:
        viewport.addGraphic(graphic)


def _dropUnsaved(workspace, editor) -> None:
    """The New window closed without a save: nothing of the graphic stays."""
    editor.discardDraft()
    graphic = editor.graphic()
    viewport = getattr(workspace, '_viewport', None)
    if (graphic is not None and not editor.createdSaved()
            and getattr(viewport, 'currentGraphicUid', None) == graphic.uuid):
        _restoreView(workspace, editor.viewBefore or [])


async def _surfaceForQuality(workspace, graphic) -> None:
    """Mesh-quality values need a surface: the chosen or shown one, else the
    mesh boundaries."""
    from foamflow.base.graphic.display_item import DisplayItem
    if graphic.displayItems:
        return
    from .quick_graphic import preselectedSurface
    scaffold = preselectedSurface(workspace)
    if scaffold is None and hasattr(workspace, '_ensureMeshDisplayScaffold'):
        scaffold = await workspace._ensureMeshDisplayScaffold()
    if scaffold is not None:
        await _gfx.item_add(graphic, DisplayItem(scaffoldUuid=scaffold.uuid, itemType='contour'))


async def colourByQuality(graphic, fields) -> bool:
    """Colour ``graphic`` by the first of ``fields`` the case now has; one that
    already shows one of them keeps it."""
    from foamflow.base.graphic.graphic_fields import graphicFields
    from foamflow.openfoam.solver_field import getSolverFieldName
    byName = {}
    try:
        offered = list(graphicFields(includeCoordinate=False))
    except Exception:           # noqa: BLE001 - no case database open: nothing to recolour
        logger.debug('mesh quality: the case fields cannot be read', exc_info=True)
        return False
    for field in offered:
        try:
            byName.setdefault(getSolverFieldName(field), field)
        except Exception:       # noqa: BLE001 - a field without a file name colours nothing here
            continue
    shown = [n for n in fields if byName.get(n) is not None and byName[n] == graphic.field]
    if shown:
        return True
    field = next((byName[n] for n in fields if n in byName), None)
    if field is None:
        return False
    graphic.field = field
    graphic.useCustomRange = False
    graphic.fieldDisplayName = graphic.getDefaultFieldDisplayName()
    return True


_definitionApplyExisting = Definition.apply


async def _definitionApplyOrCreate(self) -> bool:
    editor = self._editor
    if not getattr(editor, 'creating', lambda: False)():
        ok = await _definitionApplyExisting(self)
        if ok and self._ck == 'mqf' and await colourByQuality(self._graphic, self.chosenFields()):
            await self._graphic.updatePolyMesh()
        return ok
    problems = self.inputProblems()
    if problems:
        editor._message.setText('; '.join(problems))
        return False
    from foamflow.view.results.graphics import graphic_build
    workspace, graphic = editor.workspace(), self._graphic
    if editor.viewBefore is None:       # a second Save keeps the first view
        editor.viewBefore = _viewState(workspace)
    ok = False
    try:
        if self._ck == 'mqf':
            await _surfaceForQuality(workspace, graphic)
        await graphic_build.run(graphic.updatePolyMesh(), owner=workspace,
                                label=editor.tr('Creating {}').format(graphic.name))
        if not workspace._viewport.showGraphic(graphic):
            editor._message.setText(editor.tr('The new graphic could not be shown.'))
            return False
        if self._panel is not None:     # the zones / oil-flow panel draws in the view just bound
            self._panel._scene = editor._sceneManager()
        ok = await _definitionApplyExisting(self)
        if ok and self._ck == 'mqf' and await colourByQuality(graphic, self.chosenFields()):
            await graphic.updatePolyMesh()
        return ok
    except graphic_build.GraphicBuildCancelled:
        editor._message.setText(editor.tr('Cancelled. Nothing was created.'))
        return False
    finally:
        if not ok:
            _restoreView(workspace, editor.viewBefore)


Definition.apply = _definitionApplyOrCreate

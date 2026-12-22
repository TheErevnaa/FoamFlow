#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The inline surface editor's derived kinds, size readout and export (P4 surf).

Installed into ``surface_editor.SurfaceEditor`` by :func:`install` (called at the
end of surface_editor.py, so no line of that module moves).

* Derived kinds (``foamflow.base.scaffold.derived_scaffold``): one editor kind per
  operation -- Parallel planes (SURF-03), Cylinder / cone (SURF-11), Threshold of
  a surface (SURF-14), Slice of a surface (SURF-24), Merged surfaces (SURF-17),
  Offset from walls (SURF-21), Wall-adjacent cells (SURF-25), Streamlines
  (SURF-22) and Voxel resample (SURF-23).  Their rows use the editor's own row
  machinery; the inputs are stored in the scaffold (CoreDB) like every kind's.
* "Size and export" group, for every kind:
  - Size (SURF-18): cells, points, area / length and bounds of the surface the
    form describes, on the loaded results.
  - Export (SURF-19): CSV / VTK XML / legacy VTK / STL / EnSight Gold, the
    current time or every time (one file per time); the format and the
    every-time choice are kept in the surface's editor state.
* "Use it > Plot along it" for streamlines and surface slices (SURF-22): opens
  the Curve plot with the longest traced line as its polyline.
* Duplicate (SURF-16): :func:`duplicateScaffold`, shared with the Results tree.
"""
from __future__ import annotations

import dataclasses
import json
import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QWidget)

from foamflow.base.scaffold.derived_scaffold import (DerivedScaffold, OPERATIONS, isDerivedKind,
                                                     newDerivedScaffold)
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB

logger = logging.getLogger(__name__)

# Methods of the derived kinds (kept out of surface_editor.METHODS, which the
# results API pins as its EDITOR_METHODS table).
DERIVED_METHODS = {
    'slices': (('auto', 'Evenly through the domain'), ('range', 'From · to'),
               ('spacing', 'From + spacing')),
    'implicit': (('cylinder', 'Cylinder'), ('cone', 'Cone')),
}

# The grouped "+ New" menu section for the derived kinds (appended after
# scaffold_actions.SURFACE_NEW_MENU by the tree and the action bar).
DERIVED_NEW_MENU = (
    ('Derived', (('Parallel planes', 'slices'), ('Cylinder / cone', 'implicit'),
                 ('Threshold of a surface', 'surfaceThreshold'),
                 ('Slice of a surface (lines)', 'surfaceSlice'),
                 ('Merge surfaces', 'merge'), ('Offset from walls', 'wallOffset'),
                 ('Wall-adjacent cells', 'wallLayer'), ('Streamlines', 'streamline'),
                 ('Voxel resample', 'resample'))),
)

_LINE_KINDS = ('streamline', 'surfaceSlice')


def _fields(row):
    """Rows of the derived kinds, in the editor's row-spec format."""
    return {
        'slices': (
            row('origin', 'Origin', 'vec'),
            row('normal', 'Normal', 'vec', axes=True),
            row('count', 'Number of planes', 'int:1'),
            row('auto', '', 'info', ('auto',),
                text='Spread evenly across the domain along the normal'),
            row('from', 'From', 'num', ('range', 'spacing'), caption='m along the normal'),
            row('to', 'To', 'num', ('range',), caption='m along the normal'),
            row('step', 'Spacing', 'num', ('spacing',), caption='m'),
        ),
        'implicit': (
            row('c', 'Centre / apex', 'vec'),
            row('axis', 'Axis', 'vec', axes=True),
            row('r', 'Radius', 'num', ('cylinder',), caption='m'),
            row('ang', 'Half-angle', 'num', ('cone',), caption='°'),
        ),
        'surfaceThreshold': (
            row('src', 'Parent surface', 'combo', source='surfaces'),
            row('field', 'Field', 'field'),
            row('comp', 'Component', 'comp', when='vector'),
            row('drange', 'Data range', 'info', button='Compute range'),
            row('lo', 'Keep where from', 'nums', key2='hi', caption='min · max'),
        ),
        'surfaceSlice': (
            row('src', 'Surface', 'combo', source='surfaces'),
            row('origin', 'Origin', 'vec'),
            row('normal', 'Normal', 'vec', axes=True),
            row('count', 'Number of slices', 'int:1'),
            row('step', 'Spacing', 'num', caption='m'),
        ),
        'merge': (
            row('srcs', 'Surfaces', 'surfaces'),
        ),
        'wallOffset': (
            row('walls', 'Patches', 'walls'),
            row('dist', 'Distance from them', 'num', caption='m'),
        ),
        'wallLayer': (
            row('walls', 'Patches', 'walls'),
            row('layers', 'Cell layers', 'int:1'),
        ),
        'streamline': (
            row('src', 'Seeds from', 'combo', source='surfaces'),
            row('vfield', 'Vector field', 'field'),
            row('dirn', 'Direction', 'choice', options=(('both', 'Both ways'),
                                                       ('forward', 'Forward'),
                                                       ('backward', 'Backward'))),
            row('maxlen', 'Maximum length', 'num', caption='m (0 = automatic)'),
            row('seeds', 'Seeds at most', 'int:1'),
        ),
        'resample': (
            row('dims', 'Grid points', 'text', placeholder='nx ny nz, e.g. 20 20 20'),
            row('bound', 'Bounded', 'bool', caption='Only inside a box (else the whole domain)'),
            row('bmin', 'Box min', 'vec', None, 'bound'),
            row('bmax', 'Box max', 'vec', None, 'bound'),
        ),
    }


# --------------------------------------------------------------- pure helpers
def fieldRef(field) -> dict | None:
    if field is None:
        return None
    return {'category': field.category.value, 'codeName': field.codeName}


def curvePoints(data):
    """The longest polyline of ``data`` as [(x, y, z), ...] for the Curve plot."""
    from foamflow.base.render.surface_ops import longestLine
    return [tuple(float(c) for c in p) for p in longestLine(data)]


def duplicateName(scaffold) -> str:
    """A free name for a copy of ``scaffold``: '<name>-copy', '<name>-copy-2', ..."""
    db = ScaffoldsDB()
    base = f'{scaffold.name}-copy'
    if not db.nameDuplicates(None, base):
        return base
    for i in range(2, 1000):
        if not db.nameDuplicates(None, f'{base}-{i}'):
            return f'{base}-{i}'
    return f'{base}-{scaffold.uuid.hex[:6]}'


async def duplicateScaffold(scaffold, theStore=None):
    """Store a copy of ``scaffold`` (new uuid, '<name>-copy'); the copy's editor
    state is carried over.  Returns the stored copy (SURF-16)."""
    from uuid import uuid4

    from . import surface_editor as se
    from . import surface_function_objects as sfo
    copy = dataclasses.replace(scaffold, uuid=uuid4(), name=duplicateName(scaffold))
    if hasattr(scaffold, 'boundaries'):
        copy.boundaries = list(scaffold.boundaries)
    await _commandAsync('results.surfaces.save', {'scaffold': copy, 'mode': 'add'})
    try:
        store = theStore if theStore is not None else sfo.store()
        prefs = store.prefs(scaffold.uuid)
        if prefs:
            prefs['fp'] = se.fingerprint(copy)
            _command('results.surfaces.prefs_set', {'id': str(copy.uuid), 'prefs': prefs, 'store': store})
    except Exception:
        logger.debug('duplicate surface: editor state not copied', exc_info=True)
    return copy


# ------------------------------------------------------------------- install
def install(se):
    """Add the derived kinds, the size readout, the export and Plot along it to
    ``se.SurfaceEditor`` (``se`` = the surface_editor module)."""
    if getattr(se, '_p4SurfInstalled', False):
        return
    se._p4SurfInstalled = True
    Editor = se.SurfaceEditor
    PREFIX = se.PREFIX

    for op, (label, _prefix, _id) in OPERATIONS.items():
        se.KIND_LABELS[op] = label
        se._CLASSES[op] = DerivedScaffold
    se._FIELDS.update(_fields(se._row))

    plainKindOf = se.kindOf
    plainNew = se.newScaffold

    def kindOf(scaffold):
        if isinstance(scaffold, DerivedScaffold):
            return scaffold.operation if scaffold.operation in OPERATIONS else None
        return plainKindOf(scaffold)

    def newScaffold(kind):
        if isDerivedKind(kind):
            return newDerivedScaffold(kind)
        return plainNew(kind)

    se.kindOf = kindOf
    se.newScaffold = newScaffold

    # ---------------------------------------------------------------- init
    plainInit = Editor.__init__

    def __init__(self, parent=None):
        plainInit(self, parent)
        box = QGroupBox(self.tr('Size and export'))
        box.setObjectName(PREFIX + 'sizeExport')
        form = QFormLayout(box)
        self._statsLabel = QLabel(self.tr('Press Compute to measure it on the loaded results.'))
        self._statsLabel.setObjectName(PREFIX + 'stats')
        self._statsLabel.setWordWrap(True)
        # the result takes two lines; the window keeps its height, so they were cut at the edge (RG-198)
        self._statsLabel.setMinimumHeight(2 * self._statsLabel.fontMetrics().lineSpacing() + 6)
        self._statsButton = QPushButton(self.tr('Compute'))
        self._statsButton.setObjectName(PREFIX + 'stats.compute')
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._statsLabel, 1)
        layout.addWidget(self._statsButton)
        form.addRow(self.tr('Size'), row)
        self._exportFormat = QComboBox()
        self._exportFormat.setObjectName(PREFIX + 'export.format')
        from foamflow.base.render.surface_export import FORMATS
        for key, (label, _filter, _ext) in FORMATS.items():
            self._exportFormat.addItem(self.tr(label), key)
        self._exportAll = QCheckBox(self.tr('Every time (one file per time)'))
        self._exportAll.setObjectName(PREFIX + 'export.allTimes')
        self._exportButton = QPushButton(self.tr('Export…'))
        self._exportButton.setObjectName(PREFIX + 'export')
        self._exportStatus = QLabel()
        self._exportStatus.setObjectName(PREFIX + 'export.status')
        self._exportStatus.setWordWrap(True)
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._exportFormat, 1)
        layout.addWidget(self._exportAll)
        layout.addWidget(self._exportButton)
        form.addRow(self.tr('Export with fields'), row)
        form.addRow('', self._exportStatus)
        outer = self.layout()
        outer.insertWidget(outer.indexOf(self._error), box)
        self._sizeExport = box
        self._statsButton.clicked.connect(lambda: self._run(self.computeStatsAsync()))
        self._exportButton.clicked.connect(lambda: self._run(self.exportAsync()))
        self._exportFormat.currentIndexChanged.connect(lambda *_: self._saveExportPrefs())
        self._exportAll.toggled.connect(lambda *_: self._saveExportPrefs())

    Editor.__init__ = __init__

    # --------------------------------------------------------------- build
    plainBuild = Editor._build

    def _build(self, kind):
        plainBuild(self, kind)
        if kind in DERIVED_METHODS:
            combo = QComboBox()
            combo.setObjectName(PREFIX + 'method')
            for value, label in DERIVED_METHODS[kind]:
                combo.addItem(self.tr(label), value)
            self._bodyLayout.insertWidget(0, combo)
            self._method = combo
            combo.currentIndexChanged.connect(self._refreshRows)
            combo.currentIndexChanged.connect(self._changed)
        if kind == 'surfaceThreshold':
            self._fillComponents()
            self._edits['field'].currentIndexChanged.connect(self._refreshRows)
        if isDerivedKind(kind):
            self._refreshRows()
        if hasattr(self, '_statsLabel'):
            self._statsLabel.setText(self.tr('Press Compute to measure it on the loaded results.'))
            self._exportStatus.setText('')

    Editor._build = _build

    plainMakeInput = Editor._makeInput

    def _makeInput(self, key, wkind, extra):
        if wkind == 'surfaces':
            listing = QListWidget()
            me = self._scaffold.uuid if self._scaffold is not None else None
            for s in ScaffoldsDB().getScaffolds().values():
                if s.uuid == me:
                    continue
                item = QListWidgetItem(s.name)
                item.setData(Qt.ItemDataRole.UserRole, str(s.uuid))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                listing.addItem(item)
            return listing, listing
        if wkind == 'walls':
            listing = QListWidget()
            for name in _patchNames(se):
                _addCheckItem(listing, name)
            return listing, listing
        return plainMakeInput(self, key, wkind, extra)

    Editor._makeInput = _makeInput

    plainFillSource = Editor._fillSource

    def _fillSource(self, combo, source):
        if source == 'surfaces':
            me = self._scaffold.uuid if self._scaffold is not None else None
            for s in ScaffoldsDB().getScaffolds().values():
                if s.uuid != me:
                    combo.addItem(s.name, str(s.uuid))
            return
        plainFillSource(self, combo, source)

    Editor._fillSource = _fillSource

    # ------------------------------------------------------------ fill
    plainFill = Editor._fill

    def _fill(self, s):
        if not isinstance(s, DerivedScaffold):
            return plainFill(self, s)
        e, kind, p = self._edits, self._kind, s.param
        self._name.setText(s.name)
        vec = lambda key, value: self._setVec(key, *[float(c) for c in value])   # noqa: E731
        num = lambda key, value: e[key].setText(se._num(float(value)))          # noqa: E731
        try:
            if kind == 'slices':
                vec('origin', p('origin'))
                vec('normal', p('normal'))
                e['count'].setValue(int(p('count')))
                num('from', p('start'))
                num('to', p('end'))
                num('step', p('spacing'))
                self.setMethod(p('mode'))
            elif kind == 'implicit':
                vec('c', p('centre'))
                vec('axis', p('axis'))
                num('r', p('radius'))
                num('ang', p('angle'))
                self.setMethod(p('shape'))
            elif kind == 'surfaceThreshold':
                _selectSource(e['src'], s.sourceUuids())
                _selectField(self, 'field', p('field'))
                index = e['comp'].findData(_component(p('component')))
                if index >= 0:
                    e['comp'].setCurrentIndex(index)
                num('lo', p('lo'))
                num('hi', p('hi'))
            elif kind == 'surfaceSlice':
                _selectSource(e['src'], s.sourceUuids())
                vec('origin', p('origin'))
                vec('normal', p('normal'))
                e['count'].setValue(int(p('count')))
                num('step', p('spacing'))
            elif kind == 'merge':
                chosen = set(s.sourceUuids())
                listing = e['srcs']
                for i in range(listing.count()):
                    item = listing.item(i)
                    item.setCheckState(Qt.CheckState.Checked
                                       if item.data(Qt.ItemDataRole.UserRole) in chosen
                                       else Qt.CheckState.Unchecked)
            elif kind in ('wallOffset', 'wallLayer'):
                _checkNames(e['walls'], p('patches') or [])
                if kind == 'wallOffset':
                    num('dist', p('distance'))
                else:
                    e['layers'].setValue(int(p('layers')))
            elif kind == 'streamline':
                _selectSource(e['src'], s.sourceUuids())
                _selectField(self, 'vfield', p('field'), default='U')
                index = e['dirn'].findData(p('direction'))
                if index >= 0:
                    e['dirn'].setCurrentIndex(index)
                num('maxlen', p('maxLength'))
                e['seeds'].setValue(int(p('maxSeeds')))
            elif kind == 'resample':
                e['dims'].setText(' '.join(str(int(d)) for d in p('dims')))
                e['bound'].setChecked(bool(p('bounded')))
                vec('bmin', p('bmin'))
                vec('bmax', p('bmax'))
        except (TypeError, ValueError, KeyError):
            logger.exception('surface editor: could not show %s', s.name)
        self._refreshRows()
        return None

    Editor._fill = _fill

    # ----------------------------------------------------------- draft
    plainDraft = Editor._draft

    def _draft(self):
        if not isDerivedKind(self._kind):
            return plainDraft(self)
        kind, e = self._kind, self._edits
        v, f = self._vec, self._float
        sources = []
        if kind == 'slices':
            mode = self.method()
            params = {'origin': list(v('origin', 'Origin')), 'normal': list(v('normal', 'Normal')),
                      'count': e['count'].value(), 'mode': mode,
                      'start': _floatOr(self, 'from', 'From', mode in ('range', 'spacing')),
                      'end': _floatOr(self, 'to', 'To', mode == 'range'),
                      'spacing': _floatOr(self, 'step', 'Spacing', mode == 'spacing')}
        elif kind == 'implicit':
            shape = self.method()
            params = {'shape': shape, 'centre': list(v('c', 'Centre')),
                      'axis': list(v('axis', 'Axis')),
                      'radius': _floatOr(self, 'r', 'Radius', shape == 'cylinder', 0.1),
                      'angle': _floatOr(self, 'ang', 'Half-angle', shape == 'cone', 30.0)}
        elif kind == 'surfaceThreshold':
            sources = _sourceOf(e['src'])
            comp = e['comp'].currentData()
            params = {'field': fieldRef(e['field'].currentData()),
                      'component': int(comp.value) if comp is not None else 1,
                      'lo': f('lo', 'From'), 'hi': f('hi', 'To')}
        elif kind == 'surfaceSlice':
            sources = _sourceOf(e['src'])
            params = {'origin': list(v('origin', 'Origin')), 'normal': list(v('normal', 'Normal')),
                      'count': e['count'].value(), 'spacing': f('step', 'Spacing')}
        elif kind == 'merge':
            listing = e['srcs']
            sources = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                       if listing.item(i).checkState() == Qt.CheckState.Checked]
            params = {}
        elif kind in ('wallOffset', 'wallLayer'):
            names = _checkedNames(e['walls'])
            if not names:
                raise se.FormError('Tick at least one patch.')
            params = {'patches': names}
            if kind == 'wallOffset':
                params['distance'] = f('dist', 'Distance from them')
            else:
                params['layers'] = e['layers'].value()
        elif kind == 'streamline':
            sources = _sourceOf(e['src'])
            params = {'field': fieldRef(e['vfield'].currentData()),
                      'direction': e['dirn'].currentData(),
                      'maxLength': f('maxlen', 'Maximum length'),
                      'maxSeeds': e['seeds'].value()}
        else:   # resample
            parts = e['dims'].text().replace(',', ' ').split()
            try:
                dims = [int(x) for x in parts]
            except ValueError:
                dims = []
            if len(dims) != 3:
                raise se.FormError('Grid points must be three whole numbers nx ny nz.')
            params = {'dims': dims, 'bounded': e['bound'].isChecked(),
                      'bmin': list(v('bmin', 'Box min')) if e['bound'].isChecked()
                      else [0.0, 0.0, 0.0],
                      'bmax': list(v('bmax', 'Box max')) if e['bound'].isChecked()
                      else [1.0, 1.0, 1.0]}
        return dataclasses.replace(self._scaffold, name=self._name.text(),
                                   sources=' '.join(sources), params=json.dumps(params))

    Editor._draft = _draft

    # ----------------------------------------------------- drag handle
    plainGeometry = Editor.widgetGeometry
    plainApply = Editor.applyWidget

    def widgetGeometry(self):
        if self._kind in ('slices', 'surfaceSlice'):
            d = self.previewDraft()
            if d is None:
                return None
            try:
                return ('plane', tuple(float(c) for c in d.param('origin')),
                        tuple(float(c) for c in d.param('normal')))
            except (TypeError, ValueError):
                return None
        return plainGeometry(self)

    def applyWidget(self, kind, payload):
        if kind == 'plane' and self._kind in ('slices', 'surfaceSlice'):
            self._setVec('origin', *payload[0])
            self._setVec('normal', *payload[1])
            return
        plainApply(self, kind, payload)

    Editor.widgetGeometry = widgetGeometry
    Editor.applyWidget = applyWidget

    # ------------------------------------------------- Use it > Plot along it
    plainUseMenu = Editor._buildUseMenu
    plainPlotAlong = Editor.plotAlong

    def _buildUseMenu(self, stored):
        plainUseMenu(self, stored)
        if self._kind in _LINE_KINDS:
            for action in self._useMenu.actions():
                if action.objectName() == PREFIX + 'useIt.plot':
                    action.setEnabled(bool(stored))

    def plotAlong(self):
        if self._kind in _LINE_KINDS:
            return self._run(self.plotAlongLinesAsync())
        return plainPlotAlong(self)

    async def plotAlongLinesAsync(self, mesh=None):
        """The Curve plot (PlotEditor 'curve') along the longest line of this
        streamline / slice surface, as a polyline.  Returns the points."""
        if self._scaffold is None or self._isNew:
            return None
        mesh = mesh if mesh is not None else _meshOf(self)
        if mesh is None:
            self._setError(self.tr('No results to display yet.'))
            return None
        try:
            points = curvePoints(await self._scaffold.getDataSet(mesh))
        except Exception as exc:
            self._setError(str(exc))
            return None
        if len(points) < 2:
            self._setError(self.tr('The surface has no line to plot along at this time.'))
            return None
        ws = self._workspace()
        if ws is not None:
            ws._openPlot('curve')
            editor = getattr(ws, '_plotEditor', None)
            tab = getattr(editor, '_tabs', {}).get('curve') if editor is not None else None
            if tab is not None:
                index = tab._shape.findData('poly')
                if index >= 0:
                    tab._shape.setCurrentIndex(index)
                tab.setPoints(points)
                tab._n.setValue(max(2, len(points)))
        return points

    Editor._buildUseMenu = _buildUseMenu
    Editor.plotAlong = plotAlong
    Editor.plotAlongLinesAsync = plotAlongLinesAsync

    # ------------------------------------------------------- size readout
    async def computeStatsAsync(self, mesh=None):
        """Measure the surface the form describes on ``mesh`` (default: the loaded
        results); shows and returns surface_ops.surfaceStats (SURF-18)."""
        from foamflow.base.render.surface_ops import statsText, surfaceStats
        draft = self.previewDraft()
        if draft is None:
            try:
                self._draft()
            except Exception as exc:
                self._statsLabel.setText(str(exc))
            return None
        mesh = mesh if mesh is not None else _meshOf(self)
        if mesh is None:
            self._statsLabel.setText(self.tr('Not available: no results are loaded.'))
            return None
        self._statsCount = request = getattr(self, '_statsCount', 0) + 1
        try:
            data = await draft.getDataSet(mesh)
        except Exception as exc:
            if request == getattr(self, '_statsCount', 0):
                self._statsLabel.setText(str(exc))
            return None
        if request != getattr(self, '_statsCount', 0):   # FA-A57-8: another surface or a newer request
            return None
        stats = surfaceStats(data)
        self._statsLabel.setText(statsText(stats))
        return stats

    Editor.computeStatsAsync = computeStatsAsync

    # ------------------------------------------------------------- export
    def exportFormat(self):
        return self._exportFormat.currentData()

    def setExportFormat(self, fmt):
        index = self._exportFormat.findData(fmt)
        if index >= 0:
            self._exportFormat.setCurrentIndex(index)

    async def exportAsync(self, path=None, mesh=None, times=None):
        """Write the surface the form describes, with its fields (SURF-19).

        ``path`` None asks with a file dialog.  The current time unless
        "Every time" is ticked (``times`` overrides the case's time list)."""
        from pathlib import Path

        from foamflow.base.render import surface_export as sx
        fmt = self.exportFormat()
        try:
            draft = self._draft()
        except se.FormError as exc:
            self._exportStatus.setText(str(exc))
            return []
        if path is None:
            label, pattern, ext = sx.FORMATS[fmt]
            path, _ = QFileDialog.getSaveFileName(self, self.tr('Export surface'),
                                                  f'{draft.name}{ext}', self.tr(pattern))
            if not path:
                return []
        build = getattr(draft, 'getExportDataSet', None) or draft.getDataSet
        try:
            if self._exportAll.isChecked():
                if times is None:
                    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
                    times = WorkflowAPIFacade.instance().get_times()
                if not times:
                    raise sx.ExportError('The case has no result times.')
                written = await sx.exportSeries(draft, path, fmt, times, _readMeshAt)
            else:
                mesh = mesh if mesh is not None else _meshOf(self)
                if mesh is None:
                    raise sx.ExportError('No results are loaded.')
                graphic = self._resultsMesh()
                time = getattr(graphic, 'time', None) if graphic is not None else None
                written = sx.writeDataSet(await build(mesh), path, fmt, time)
        except Exception as exc:
            logger.info('surface export failed: %s', exc)
            self._exportStatus.setText(str(exc))
            return []
        first = Path(written[0]) if written else None
        self._exportStatus.setText(
            self.tr('Wrote {0} file(s): {1}').format(len(written), first.name if first else ''))
        return written

    def _saveExportPrefs(self):
        if self._loading or self._scaffold is None or self._isNew:
            return
        _command('results.surfaces.prefs_update', {
            'id': str(self._scaffold.uuid), 'store': self.store(),
            'patch': {'export': {'format': self.exportFormat(), 'allTimes': self._exportAll.isChecked()}}})

    Editor.exportFormat = exportFormat
    Editor.setExportFormat = setExportFormat
    Editor.exportAsync = exportAsync
    Editor._saveExportPrefs = _saveExportPrefs

    plainPrefs = Editor._prefs
    plainRestore = Editor._restorePrefs

    def _prefs(self):
        prefs = plainPrefs(self)
        prefs['export'] = {'format': self.exportFormat(), 'allTimes': self._exportAll.isChecked()}
        return prefs

    def _restorePrefs(self, scaffold):
        saved = (self.store().prefs(scaffold.uuid) or {}).get('export') or {}
        if saved.get('format'):
            self.setExportFormat(saved['format'])
        self._exportAll.setChecked(bool(saved.get('allTimes')))
        plainRestore(self, scaffold)

    Editor._prefs = _prefs
    Editor._restorePrefs = _restorePrefs

    # ---------------------------------------- Values on it: no function object
    from . import surface_function_objects as sfo
    plainSupports = sfo.supportsFunctionObject

    def supportsFunctionObject(scaffold):
        if isinstance(scaffold, DerivedScaffold):
            return False
        return plainSupports(scaffold)

    sfo.supportsFunctionObject = supportsFunctionObject


# ------------------------------------------------------------------ helpers
def _patchNames(se) -> list[str]:
    names = []
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        names = [item.text for item in BoundaryDB.getBoundarySelectorItems()]
    except Exception:
        names = []
    if not names:
        names = se.geo.patchNames()
    out = []
    for n in names:
        if n not in out:
            out.append(n)
    return out


def _addCheckItem(listing, name):
    item = QListWidgetItem(name)
    item.setData(Qt.ItemDataRole.UserRole, name)
    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
    item.setCheckState(Qt.CheckState.Unchecked)
    listing.addItem(item)
    return item


def _checkNames(listing, names):
    wanted = [str(n) for n in names]
    present = {listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())}
    for name in wanted:
        if name not in present:
            _addCheckItem(listing, name)        # kept even when the mesh lacks it
    for i in range(listing.count()):
        item = listing.item(i)
        item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in wanted
                           else Qt.CheckState.Unchecked)


def _checkedNames(listing) -> list[str]:
    return [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
            if listing.item(i).checkState() == Qt.CheckState.Checked]


def _selectSource(combo, uuids):
    if uuids:
        index = combo.findData(uuids[0])
        if index >= 0:
            combo.setCurrentIndex(index)


def _sourceOf(combo) -> list[str]:
    data = combo.currentData()
    return [str(data)] if data else []


def _component(value):
    from foamflow.base.constants import VectorComponent
    try:
        return VectorComponent(int(value))
    except (TypeError, ValueError):
        return VectorComponent.MAGNITUDE


def _selectField(editor, key, ref, default=None):
    combo = editor._edits[key]
    for i in range(combo.count()):
        candidate = combo.itemData(i)
        if candidate is None:
            continue
        if ref and candidate.codeName == ref.get('codeName') \
                and candidate.category.value == ref.get('category'):
            combo.setCurrentIndex(i)
            return
        if not ref and default and candidate.codeName == default:
            combo.setCurrentIndex(i)
            return


def _floatOr(editor, key, label, required, fallback=0.0):
    """The number in ``key``; when the row is not in use, a bad entry falls back."""
    from . import surface_editor as se
    try:
        return editor._float(key, label)
    except se.FormError:
        if required:
            raise
        return fallback


def _meshOf(editor):
    graphic = editor._resultsMesh()
    return getattr(graphic, 'polyMesh', None) if graphic is not None else None


async def _readMeshAt(time):
    """The reader multiblock at ``time``, prepared as a graphic prepares it,
    held by volume_ops and tagged (R11.14 A2.4 P2); ``exportSeries`` releases
    it once that time is written."""
    from foamflow.base.field import COORDINATE
    from foamflow.services.results import result_files
    from foamflow.openfoam.solver_field import getSolverFieldName
    from foamflow.volume_ops import scaffold_ops
    block, _ref = await scaffold_ops.holdTime(result_files.case_root(), float(time),
                                              coordinates=getSolverFieldName(COORDINATE))
    return block


# CS (cell selection): the "Volumes" section of "+ New" and the inline cell
# selection editor for the cellSelection kind.  Appended, not moved (FF-H712).
import sys as _sys  # noqa: E402

from . import cell_selection_install as _cellSelectionInstall  # noqa: E402

_cellSelectionInstall.installNewMenu(_sys.modules[__name__])
_cellSelectionInstall.wrapDerivedInstall(_sys.modules[__name__])


# S6A (S6-2): the Results-tree Duplicate goes through the command layer; a
# refusal reaches the caller as the store's own exception.
async def _commandAsync(op_id, params):
    from foamflow.commands import CommandError, session
    try:
        return await session().call_async(op_id, params)
    except CommandError as err:
        raise (err.cause or err) from None


def _command(op_id, params):
    from foamflow.commands import CommandError, session
    try:
        return session().call(op_id, params)
    except CommandError as err:
        raise (err.cause or err) from None

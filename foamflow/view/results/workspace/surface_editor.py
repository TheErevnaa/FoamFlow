#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Inline surface editor (WP-24, completed by WP-B of the Results overhaul;
mockup ``surfEditor`` / ``sspec`` / ``SM``, M:1429-1491).

A widget (not a dialog) that edits one scaffold ("surface"):

* a top bar: the validated, unique name, the kind, the eye (the shared
  visibility model), Duplicate, Delete and "Use it" (draw a contour, vectors or
  pathlines on it; plot along it; report on it);
* "How it is defined": the method and its rows.  Derived methods (plane "From a
  patch" / "Offset from a surface", line "Point + direction" / "Along an axis",
  iso "Spaced values", point "Snap to" / "On a patch face") are evaluated on the
  loaded mesh (``surface_geometry``) into the fields the scaffold stores;
* "While editing": live preview (the draft's own ``getDataSet`` shown in the
  viewport) and drag handles (VTK 3D widgets), ``surface_editor_preview``;
* "Values on it": the Sample choice and "Add as a function object", which writes
  the v13 ``surfaces`` / ``sets`` function object to the case
  (``surface_function_objects``);
* "Used by": the graphics and saved reports that refer to it.

Saving goes through ``ResultsObjectsService`` (``add_scaffold`` for a new surface,
``update_scaffold`` for an existing one) -- the same path the scaffold dialogs'
callers use, so the stored object is the one the dialog would store.  The
method choice, its raw inputs and the toggles are kept per surface in the
project's ``surface_editor.json`` so a surface reopens the way it was defined.

Public API::

    editor = SurfaceEditor(parent)  # parent: the Results workspace (optional)
    editor.load('plane')            # a new surface of that kind
    editor.load(scaffold)           # or a live scaffold, or its uuid / uuid string
    editor.save()                   # async: schedules on the running loop, else runs it
    editor.saved                    # Signal(object): the stored scaffold
    editor.cancelled                # Signal()
    editor.failed                   # Signal(str): why a save was refused

"Advanced..." opens the existing scaffold dialog (``scaffold_actions.dialogFor``) on a
staged copy; accepting it refills this editor, and Save persists.
"""
from __future__ import annotations

import asyncio
import csv
import dataclasses
import hashlib
import logging
import math
import re
from typing import Iterable
from uuid import UUID, uuid4

from PySide6.QtCore import QRegularExpression, Qt, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QSlider, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
from foamflow.base.scaffold.curve_scaffold import CurveScaffold
from foamflow.base.scaffold.disk_scaffold import DiskScaffold
from foamflow.base.scaffold.iso_clip import IsoClipScaffold
from foamflow.base.scaffold.iso_surface import IsoSurface
from foamflow.base.scaffold.line_scaffold import LineScaffold
from foamflow.base.scaffold.parallelogram import Parallelogram
from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
from foamflow.base.scaffold.point_scaffold import PointScaffold
from foamflow.base.scaffold.rake_scaffold import RakeScaffold
from foamflow.base.scaffold.region_scaffold import RegionScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.base.scaffold.sphere_scaffold import SphereScaffold
from foamflow.services.results.results_objects_service import ResultsObjectsService

from . import surface_function_objects as sfo
from . import surface_geometry as geo
from .scaffold_actions import dialogFor, newScaffold
from foamflow.view.results.not_saved import showNotSaved

logger = logging.getLogger(__name__)

from foamflow.base.scaffold.validation import NAME_PATTERN, nameRuleError  # noqa: E402 -- D-8 shared rule
_NAME_RE = re.compile(NAME_PATTERN)

PREFIX = 'results.surfaceEditor.'

KIND_LABELS = {
    'plane': 'Plane', 'disk': 'Disk', 'parallelogram': 'Parallelogram',
    'sphere': 'Sphere', 'isoSurface': 'Iso-surface', 'isoClip': 'Iso-clip',
    'line': 'Line', 'rake': 'Rake', 'point': 'Point',
    'region': 'Region', 'curve': 'Curve',          # N-24 (WP-40)
    'boundary': 'Boundary group',                  # WP-B
}

# Mockup SM, minus the entries the scaffold data model cannot store
# (point "Point cloud" / "Grid in a box").
METHODS = {
    'plane': (('pn', 'Point + normal'), ('p2', 'Two points'), ('p3', 'Three points'),
              ('XY', 'XY offset'), ('YZ', 'YZ offset'), ('ZX', 'ZX offset'),
              ('patch', 'From a patch'), ('offset', 'Offset from a surface')),
    'isoSurface': (('one', 'One value'), ('list', 'Several values'),
                   ('range', 'Spaced values')),
    'line': (('2p', 'Two points'), ('dir', 'Point + direction'), ('axis', 'Along an axis')),
    'point': (('one', 'One point'), ('face', 'On a patch face')),
    'region': (('expr', 'Expression'), ('czone', 'Cell zone'), ('set', 'Cell set (topoSet)'),
               ('box', 'Box')),
    'curve': (('spline', 'Spline'), ('poly', 'Polyline'), ('arc', 'Arc (3 points)'),
              ('edge', 'Feature edge of a patch')),
}

_AXIS = {'XY': 2, 'YZ': 0, 'ZX': 1}
_AXIS_LABEL = {'XY': 'z =', 'YZ': 'x =', 'ZX': 'y ='}

_NO_WHILE_EDITING = ('boundary',)
_NO_VALUES = ('point', 'region')


def _row(key, label, wkind, methods=None, needs=None, **extra):
    return key, label, wkind, methods, needs, extra


_PLANE_ONLY = ('pn', 'p2', 'p3', 'XY', 'YZ', 'ZX', 'patch', 'offset')

# Row spec: (key, label, widget kind, methods or None, needs-checked key or None, extra)
_FIELDS = {
    'plane': (
        _row('pt', 'Origin', 'vec', ('pn',)),
        _row('nm', 'Normal', 'vec', ('pn',), axes=True),
        _row('p1', 'Point 1', 'vec', ('p2', 'p3')),
        _row('p2', 'Point 2', 'vec', ('p2', 'p3')),
        _row('p2info', '', 'info', ('p2',), text='From P1 towards P2; the plane passes through P1'),
        _row('p3', 'Point 3', 'vec', ('p3',)),
        _row('off', 'Offset', 'offset', ('XY', 'YZ', 'ZX')),
        _row('ppatch', 'Patch', 'combo', ('patch',), source='patches'),
        _row('dist', 'Into the fluid', 'num', ('patch',), caption='m'),
        _row('base', 'From', 'combo', ('offset',), source='bases'),
        _row('odist', 'Distance', 'num', ('offset',), caption='m'),
        _row('flip', 'Flip normal', 'bool', caption='Point the normal the other way'),
        _row('bound', 'Bounded', 'bool', caption='Only the part inside a box'),
        _row('bmin', 'Box min', 'vec', None, 'bound'),
        _row('bmax', 'Box max', 'vec', None, 'bound'),
    ),
    'disk': (
        _row('c', 'Centre', 'vec'), _row('nm', 'Normal', 'vec', axes=True),
        _row('ro', 'Outer radius', 'num', caption='m'),
        _row('ri', 'Inner radius', 'num', caption='m (0 = full disk)'),
        _row('nr', 'Resolution', 'ints', key2='nc', low=(1, 3), caption='radial · around'),
    ),
    'parallelogram': (
        _row('o', 'Origin', 'vec'), _row('a', 'Point 1', 'vec'), _row('b', 'Point 2', 'vec'),
        _row('na', 'Sampling', 'ints', key2='nb', low=(2, 2), caption='to P1 · to P2'),
        _row('size', 'Size', 'info'),
    ),
    'sphere': (
        _row('c', 'Centre', 'vec'), _row('r', 'Radius', 'num', caption='m'),
        _row('lon', 'Resolution', 'ints', key2='lat', low=(4, 4), caption='longitude · latitude'),
    ),
    'line': (
        _row('p1', 'Start', 'vec'),
        _row('p2', 'End', 'vec', ('2p',)),
        _row('dir', 'Direction', 'vec', ('dir',), axes=True),
        _row('len', 'Length', 'num', ('dir',), caption='m'),
        _row('axis', 'Axis', 'choice', ('axis',),
             options=(('X', 'Along X'), ('Y', 'Along Y'), ('Z', 'Along Z'))),
        _row('clip', 'Clipped to', 'info', ('axis',), text='the domain'),
        _row('N', 'Samples', 'int:2'),
        _row('linfo', 'Length', 'info'),
    ),
    'rake': (
        _row('p1', 'Point 1', 'vec'), _row('p2', 'Point 2', 'vec'),
        _row('N', 'Samples', 'int:2'),
        _row('used', 'Used for', 'info',
             text='Seeding pathlines (Pathlines › Seeds › From Rake…)'),
    ),
    'point': (
        _row('pt', 'Point', 'vec'),
        _row('snap', 'Snap to', 'choice', ('one',),
             options=(('none', 'Nothing (exact point)'), ('cell', 'Nearest cell centre'),
                      ('face', 'Nearest boundary face'))),
        _row('fpatch', 'Patch', 'combo', ('face',), source='patches'),
        _row('which', 'Which face', 'choice', ('face',),
             options=(('nearest', 'Nearest to the point'), ('max', 'Where the field is largest'),
                      ('min', 'Where the field is smallest'))),
        _row('ffield', 'Field', 'field', ('face',), when='faceField'),
    ),
    'isoSurface': (
        _row('field', 'Field', 'field'),
        _row('comp', 'Component', 'comp', when='vector'),
        _row('drange', 'Data range', 'info', button='Compute range'),
        _row('val', 'Value', 'num', ('one',)),
        _row('list', 'Values', 'text', ('list',), placeholder='space-separated: 0.5 1 1.5'),
        _row('from', 'From · to', 'nums', ('range',), key2='to'),
        _row('count', 'Surfaces', 'int:1', ('range',)),
        _row('scale', 'Spacing', 'choice', ('range',),
             options=(('linear', 'Linear'), ('log', 'Logarithmic'))),
        _row('per', 'Surfaces per value', 'int:1', ()),     # stored, not in the mockup
        _row('spacing', 'Spacing between them', 'num', ()),
        _row('time', 'Time', 'info'),
    ),
    'isoClip': (
        _row('field', 'Field', 'field'),
        _row('comp', 'Component', 'comp', when='vector'),
        _row('drange', 'Data range', 'info', button='Compute range'),
        _row('lo', 'Keep cells from', 'nums', key2='hi', caption='min · max'),
    ),
    'region': (
        _row('expr', 'Cells where', 'text', ('expr',), placeholder='mag(U) < 0.5'),
        _row('hint', '', 'info', ('expr',),
             text='A field, an operator and a number: mag(U) < 0.5, T >= 300, U[0] > 1'),
        _row('zone', 'Cell zone', 'text', ('czone',), source='zones'),
        _row('set', 'Cell set', 'text', ('set',), source='sets'),
        _row('bmin', 'Box min', 'vec', ('box',)),
        _row('bmax', 'Box max', 'vec', ('box',)),
    ),
    'curve': (
        _row('patch', 'Patch', 'text', ('edge',), source='patches'),
        _row('fa', 'Feature angle', 'num', ('edge',), caption='°'),
        _row('pts', 'Points', 'text', ('spline', 'poly', 'arc'),
             placeholder='0 0 0; 1 0.5 0; 2 0 0'),
        _row('also', 'Also', 'curvePoints', ('spline', 'poly', 'arc')),
        _row('N', 'Points along it', 'int:2', ('spline', 'arc')),   # poly and edge keep their own points
    ),
    'boundary': (
        _row('patches', 'Patches', 'patches'),
        _row('faces', 'Faces', 'info'),
    ),
}

_CLASSES = {
    'plane': PlaneScaffold, 'disk': DiskScaffold, 'parallelogram': Parallelogram,
    'sphere': SphereScaffold, 'line': LineScaffold, 'rake': RakeScaffold,
    'point': PointScaffold, 'isoSurface': IsoSurface, 'isoClip': IsoClipScaffold,
    'region': RegionScaffold, 'curve': CurveScaffold, 'boundary': BoundaryScaffold,
}

_COMPONENT_INDEX = {'X': 0, 'Y': 1, 'Z': 2}


class FormError(ValueError):
    """An input the form cannot turn into scaffold fields; the text is shown."""


def supportedKinds() -> tuple[str, ...]:
    return tuple(KIND_LABELS)


def kindOf(scaffold) -> str | None:
    """The editor kind for a scaffold object (Rake before Line: it subclasses it)."""
    for kind in ('rake', 'line', 'plane', 'disk', 'parallelogram', 'sphere',
                 'point', 'isoSurface', 'isoClip', 'region', 'curve', 'boundary'):
        if isinstance(scaffold, _CLASSES[kind]):
            return kind
    return None


def nameError(name: str, uuid: UUID | None = None, taken: Iterable[str] | None = None) -> str | None:
    """Why ``name`` cannot name a surface, or None.

    Valid: the Results object name rule (D-8, ``validation.nameRuleError``,
    the Classic dialogs' ``^[A-Za-z_][A-Za-z0-9_-]*``, no '.').  Unique
    (case-insensitively, like ``ScaffoldsDB.nameDuplicates``) among the other
    surfaces; ``taken`` overrides the store for tests / callers that hold a list.
    """
    text = str(name or '')
    rule = nameRuleError(text)
    if rule:
        return rule
    if taken is not None:
        if text.strip().casefold() in {str(t).strip().casefold() for t in taken}:
            return 'Surface Name already exists.'
    elif ScaffoldsDB().nameDuplicates(uuid, text):
        return 'Surface Name already exists.'
    return None


def usedByText(references) -> tuple[str, str]:
    """(headline, detail) for the "Used by" group from ScaffoldReference rows."""
    refs = list(references or ())
    if not refs:
        return 'Nothing yet', 'Use it ▾ draws a graphic, a plot or a report on it'
    names = ', '.join(str(getattr(r, 'name', '')) for r in refs)
    graphics = sum(1 for r in refs if getattr(r, 'kind', '') == 'graphic')
    reports = len(refs) - graphics
    parts = []
    if graphics:
        parts.append(f'{graphics} graphic' + ('s' if graphics != 1 else ''))
    if reports:
        parts.append(f'{reports} report' + ('s' if reports != 1 else ''))
    return ' · '.join(parts), names


def fingerprint(scaffold) -> str:
    """A digest of what the scaffold stores (so saved editor inputs are only
    reapplied to the surface they were saved with)."""
    from lxml import etree
    try:
        return hashlib.sha1(etree.tostring(scaffold.toElement())).hexdigest()
    except Exception:
        return ''


def _num(value: float) -> str:
    return f'{0.0 if value == 0 else value:.12g}'


def _numText(text: str) -> str:
    """A number as the dialogs store it (``.12g``); anything else is kept raw so the
    scaffold validation reports it by name."""
    raw = str(text).strip()
    try:
        value = float(raw)
    except ValueError:
        return raw
    return _num(value) if math.isfinite(value) else raw


def _vecText(v) -> str:
    return ', '.join(_num(float(x)) for x in v)


def _isNumber(text) -> bool:
    try:
        return math.isfinite(float(str(text).strip()))
    except ValueError:
        return False


def _leaves(data):
    """Every leaf data set of a (possibly composite) VTK object."""
    if data is None:
        return
    if data.IsA('vtkMultiBlockDataSet'):
        for i in range(data.GetNumberOfBlocks()):
            yield from _leaves(data.GetBlock(i))
    elif data.IsA('vtkCompositeDataSet'):
        it = data.NewIterator()
        it.InitTraversal()
        while not it.IsDoneWithTraversal():
            yield it.GetCurrentDataObject()
            it.GoToNextItem()
    else:
        yield data


def _namedBlock(data, name):
    """The block of a multiblock whose metadata NAME is ``name`` (depth first)."""
    if data is None or not data.IsA('vtkMultiBlockDataSet'):
        return None
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
    for i in range(data.GetNumberOfBlocks()):
        meta = data.GetMetaData(i) if data.HasMetaData(i) else None
        block = data.GetBlock(i)
        if meta is not None and meta.Get(vtkCompositeDataSet.NAME()) == name and block is not None:
            return block
        found = _namedBlock(block, name)
        if found is not None:
            return found
    return None


class SurfaceEditor(QWidget):
    """Inline editor for one surface. See the module docstring."""

    saved = Signal(object)       # the stored scaffold
    cancelled = Signal()
    failed = Signal(str)         # a save was refused; the text is what the user sees
    finished = Signal(int)       # lets PointPickController disarm (dialog-like contract)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName(PREFIX + 'root')
        self._kind: str | None = None
        self._scaffold = None          # the live scaffold when editing; staged base when new
        self._isNew = True
        self._rows: dict[str, tuple] = {}     # key -> (row widget, methods, needs, when)
        self._edits: dict[str, QWidget] = {}
        self._method: QComboBox | None = None
        self._form: QFormLayout | None = None
        self._picker = None
        self._advanced = None
        self._loading = False
        self._preview = None
        self._store = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # ---- selbar: name, kind, eye, duplicate, delete, Use it
        head = QHBoxLayout()
        self._name = QLineEdit()
        self._name.setObjectName(PREFIX + 'name')
        self._name.setValidator(QRegularExpressionValidator(
            QRegularExpression('[A-Za-z0-9_.-]*')))
        self._name.setToolTip(self.tr(
            'Name: starts with a letter or _; letters, digits, _ - only (no "."); must be unique'))
        self._kindLabel = QLabel()
        self._kindLabel.setObjectName(PREFIX + 'kind')
        head.addWidget(self._name, 1)
        head.addWidget(self._kindLabel)
        self._eye = self._toolButton('eye', 'eye-outline', self.tr('Show or hide it'))
        self._eye.setCheckable(True)
        self._duplicateButton = self._toolButton('duplicate', 'duplicate-outline', self.tr('Duplicate'))
        self._deleteButton = self._toolButton('delete', 'trash-outline', self.tr('Delete'))
        self._useIt = QToolButton()
        self._useIt.setObjectName(PREFIX + 'useIt')
        self._useIt.setText(self.tr('Use it ▾'))
        self._useIt.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._useMenu = QMenu(self._useIt)
        self._useMenu.setObjectName(PREFIX + 'useIt.menu')
        self._useIt.setMenu(self._useMenu)
        self._useIt.setMinimumWidth(self._useIt.sizeHint().width() + 10)   # UI-C-008: text was near clipping
        for button in (self._eye, self._duplicateButton, self._deleteButton, self._useIt):
            head.addWidget(button)
        outer.addLayout(head)

        # ---- How it is defined
        self._defined = QGroupBox(self.tr('How it is defined'))
        self._defined.setObjectName(PREFIX + 'defined')
        self._bodyLayout = QVBoxLayout(self._defined)
        outer.addWidget(self._defined)
        self._body = self._defined

        # ---- While editing
        self._whileEditing = QGroupBox(self.tr('While editing'))
        self._whileEditing.setObjectName(PREFIX + 'whileEditing')
        form = QFormLayout(self._whileEditing)
        self._live = QCheckBox(self.tr('Update the model as I type'))
        self._live.setObjectName('results.surfaceEditor.live')
        self._live.setChecked(True)
        self._widget = QCheckBox(self.tr('Show drag handles on the model'))
        self._widget.setObjectName('results.surfaceEditor.widget')
        self._widget.setChecked(True)
        form.addRow(self.tr('Live preview'), self._live)
        form.addRow(self.tr('Widget'), self._widget)
        outer.addWidget(self._whileEditing)

        # ---- Values on it
        self._values = QGroupBox(self.tr('Values on it'))
        self._values.setObjectName(PREFIX + 'values')
        form = QFormLayout(self._values)
        self._interp = QComboBox()
        self._interp.setObjectName(PREFIX + 'interp')
        self._interp.addItem(self.tr('Cell values (as computed)'), 'cell')
        self._interp.addItem(self.tr('Interpolated to points'), 'point')
        # R2-fix3 T GG-320/GG-416: the function object's own controls
        self._foFormat = QComboBox()
        self._foFormat.setObjectName(PREFIX + 'foFormat')
        self._foControl = QComboBox()
        self._foControl.setObjectName(PREFIX + 'foControl')
        self._foControl.addItem(self.tr('At every write time'), 'writeTime')
        self._foControl.addItem(self.tr('Every N time steps'), 'timeStep')
        self._foInterval = QSpinBox()
        self._foInterval.setObjectName(PREFIX + 'foInterval')
        self._foInterval.setRange(1, 1000000)
        self._foInterval.setValue(1)
        self._foInterval.setEnabled(False)
        self._foFields = QLineEdit()
        self._foFields.setObjectName(PREFIX + 'foFields')
        self._foFields.setPlaceholderText(self.tr("The case's fields"))
        self._foButton = QPushButton(self.tr('Add as a function object'))
        self._foButton.setObjectName(PREFIX + 'fo')
        self._foStatus = QLabel()
        self._foStatus.setObjectName(PREFIX + 'fo.status')
        self._foStatus.setWordWrap(True)
        foRow = QWidget()
        foLayout = QVBoxLayout(foRow)
        foLayout.setContentsMargins(0, 0, 0, 0)
        foLayout.addWidget(self._foButton)
        foLayout.addWidget(self._foStatus)
        form.addRow(self.tr('Sample'), self._interp)
        form.addRow(self.tr('Output format'), self._foFormat)
        form.addRow(self.tr('Write'), self._foControl)
        form.addRow(self.tr('Time steps between writes'), self._foInterval)
        form.addRow(self.tr('Fields'), self._foFields)
        form.addRow(self.tr('Write during the run'), foRow)
        outer.addWidget(self._values)

        # ---- Used by
        self._usedByBox = QGroupBox(self.tr('Used by'))
        self._usedByBox.setObjectName(PREFIX + 'usedByGroup')
        usedLayout = QVBoxLayout(self._usedByBox)
        self._usedBy = QLabel()
        self._usedBy.setObjectName(PREFIX + 'usedBy')
        self._usedByDetail = QLabel()
        self._usedByDetail.setObjectName(PREFIX + 'usedBy.detail')
        self._usedByDetail.setWordWrap(True)
        usedLayout.addWidget(self._usedBy)
        usedLayout.addWidget(self._usedByDetail)
        outer.addWidget(self._usedByBox)

        self._error = QLabel()
        self._error.setObjectName(PREFIX + 'error')
        self._error.setWordWrap(True)
        self._error.setVisible(False)
        outer.addWidget(self._error)

        buttons = QHBoxLayout()
        self._advancedButton = QPushButton(self.tr('Advanced...'))
        self._advancedButton.setObjectName(PREFIX + 'advanced')
        self._saveButton = QPushButton(self.tr('Save'))
        self._saveButton.setObjectName(PREFIX + 'save')
        self._cancelButton = QPushButton(self.tr('Cancel'))
        self._cancelButton.setObjectName(PREFIX + 'cancel')
        buttons.addWidget(self._advancedButton)
        buttons.addStretch(1)
        buttons.addWidget(self._saveButton)
        buttons.addWidget(self._cancelButton)
        outer.addLayout(buttons)

        self._advancedButton.clicked.connect(self.openAdvanced)
        self._saveButton.clicked.connect(lambda: self.save())
        self._cancelButton.clicked.connect(self.cancel)
        self._name.textChanged.connect(self._nameChanged)
        self._eye.toggled.connect(self._eyeToggled)
        self._duplicateButton.clicked.connect(lambda: self._run(self.duplicateAsync()))
        self._deleteButton.clicked.connect(lambda: self._run(self.deleteAsync()))
        self._live.toggled.connect(self._liveToggled)
        self._widget.toggled.connect(self._widgetToggled)
        self._foButton.clicked.connect(self.toggleFunctionObject)
        self._interp.currentIndexChanged.connect(self._interpChanged)
        self._foControl.currentIndexChanged.connect(self._foOptionsChanged)
        self._foFormat.currentIndexChanged.connect(self._foOptionsChanged)
        self._foInterval.editingFinished.connect(self._foOptionsChanged)
        self._foFields.editingFinished.connect(self._foOptionsChanged)

    def _toolButton(self, key, icon, tip):
        button = QToolButton()
        button.setObjectName(PREFIX + key)
        button.setToolTip(tip)
        button.setAutoRaise(True)
        try:
            from foamflow.view.theming.icons import themedIcon
            button.setIcon(themedIcon(icon))
        except Exception:
            button.setText(tip)
        return button

    # ------------------------------------------------------------------ API
    def kind(self) -> str | None:
        return self._kind

    def isNew(self) -> bool:
        return self._isNew

    def scaffold(self):
        return self._scaffold

    def name(self) -> str:
        return self._name.text()

    def setName(self, text: str):
        self._name.setText(text)

    def method(self) -> str | None:
        return self._method.currentData() if self._method is not None else None

    def setMethod(self, method: str):
        if self._method is None:
            return
        index = self._method.findData(method)
        if index >= 0:
            self._method.setCurrentIndex(index)

    def edit(self, key: str) -> QWidget:
        """The input widget behind a form key (tests, WP-20 wiring)."""
        return self._edits[key]

    def errorText(self) -> str:
        return self._error.text()

    def preview(self):
        """The live preview / drag-handle controller (created on first use)."""
        if self._preview is None:
            from .surface_editor_preview import SurfaceEditorPreview
            self._preview = SurfaceEditorPreview(self)
            self._preview._live = self._live.isChecked()
            self._preview._widgetOn = self._widget.isChecked()
        return self._preview

    def setPreview(self, preview):
        """Use ``preview`` (a SurfaceEditorPreview, e.g. on another service) instead."""
        if self._preview is not None and self._preview is not preview:
            self._preview.close()
        self._preview = preview
        preview._live = self._live.isChecked()
        preview._widgetOn = self._widget.isChecked()

    def store(self):
        return self._store if self._store is not None else sfo.store()

    def setStore(self, theStore):
        self._store = theStore

    def load(self, ref) -> bool:
        """Show ``ref``: a kind name (new surface), a scaffold, or a uuid / uuid string.
        Returns False (and shows nothing) for a ref the backend does not support."""
        scaffold, isNew = None, True
        if isinstance(ref, str) and ref in _CLASSES:
            scaffold = newScaffold(ref)
            kind = ref
        else:
            scaffold = ref
            if not hasattr(ref, 'uuid') or not hasattr(ref, 'name'):
                scaffold = ScaffoldsDB().findScaffold(ref)
            kind = kindOf(scaffold) if scaffold is not None else None
            isNew = False
        if scaffold is None or kind is None:
            logger.info('surface editor: unsupported ref %r', ref)
            return False
        self._statsCount = getattr(self, '_statsCount', 0) + 1   # FA-A57-8: drop a late size readout
        self._loading = True
        try:
            self._scaffold, self._kind, self._isNew = scaffold, kind, isNew
            self._build(kind)
            self._fill(scaffold)
            if not isNew:
                self._restorePrefs(scaffold)
        finally:
            self._loading = False
        self._setError('')
        self._refreshChrome()
        self._changed()
        return True

    # ----------------------------------------------------------- validation
    def validate(self) -> list[str]:
        """Every reason the current form cannot be stored (empty = storable)."""
        if self._kind is None:
            return ['Nothing is loaded.']
        problem = nameError(self._name.text(), self._scaffold.uuid)
        if problem:
            return [problem]
        try:
            draft = self._draft()
        except FormError as exc:
            return [str(exc)]
        return list(ScaffoldsDB().scaffoldErrors(draft))

    # ------------------------------------------------------------ save path
    async def saveAsync(self) -> bool:
        errors = self.validate()
        if errors:
            self._refuse('\n'.join(errors))
            return False
        draft = self._draft()
        try:
            if self._isNew:
                await _commandAsync('results.surfaces.save', {'scaffold': draft, 'mode': 'add'})
                stored = draft
            else:
                await _commandAsync('results.surfaces.save', {'scaffold': draft, 'mode': 'update',
                                                              'id': str(self._scaffold.uuid)})
                stored = self._scaffold
                # updateScaffold notifies the per-instance listeners itself (one write,
                # one scaffoldUpdated); a second markUpdated() here doubled both.
        except CommandError as err:
            logger.exception('surface editor: save failed')
            self._refuse(str(err.cause or err))
            return False
        self._scaffold, self._isNew = stored, False
        self._savePrefs()
        self._refreshFunctionObject()
        self._setError('')
        self._refreshChrome()
        self.saved.emit(stored)
        self.finished.emit(0)
        return True

    def save(self):
        """Run the save. With an event loop running (the app) the work is scheduled
        and the Task returned (watch ``saved`` / ``failed``); with none, it is run
        to completion and the bool result returned."""
        return self._run(self.saveAsync())

    @staticmethod
    def _run(coro):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        return loop.create_task(coro)

    def cancel(self):
        self._closePreview()
        self.finished.emit(0)
        self.cancelled.emit()

    # ------------------------------------------------------------- advanced
    def openAdvanced(self):
        """Open the existing scaffold dialog (R2) on a staged copy of the current
        form. Accepting refills this editor from the copy; Save still persists."""
        if self._kind is None:
            return None
        try:
            staged = self._draft()
        except FormError:
            staged = dataclasses.replace(self._scaffold)   # unparseable inputs: start from stored
        dialog = dialogFor(self, staged, isNew=self._isNew)
        if dialog is None:
            return None
        dialog.accepted.connect(lambda s=staged: self._fill(s))
        self._advanced = dialog
        _showAdvanced(self, dialog)     # FF-0765: modeless, so the 3D view can pick
        return dialog

    # ------------------------------------------------------- the workspace
    def _workspace(self):
        """The Results workspace page this editor sits in (its parent chain), or None."""
        widget = self.parentWidget()
        while widget is not None:
            if hasattr(widget, 'visibilityModel') and hasattr(widget, '_startTask'):
                return widget
            widget = widget.parentWidget()
        return None

    def _surfaceRef(self):
        from .results_object import ResultsCategory, ResultsObjectRef
        ws = self._workspace()
        if ws is not None and self._scaffold is not None:
            try:
                for ref in ws.visibilityModel().trackedRefs():
                    if str(ref.uid) == str(self._scaffold.uuid):
                        return ref
            except Exception:
                logger.debug('_surfaceRef: ignored', exc_info=True)
        return ResultsObjectRef(category=ResultsCategory.SURFACES, title=self._name.text(),
                                kind='scaffold', uid=self._scaffold.uuid, payload=self._scaffold)

    def _refreshChrome(self):
        """Enable / fill the top bar, Values on it and Used by for the current surface."""
        stored = self._scaffold is not None and not self._isNew \
            and ScaffoldsDB().findScaffold(self._scaffold.uuid) is not None
        ws = self._workspace()
        self._duplicateButton.setEnabled(stored)
        self._deleteButton.setEnabled(stored)
        self._eye.setEnabled(stored and ws is not None)
        if stored and ws is not None:
            try:
                self._eye.blockSignals(True)
                on = ws.visibilityModel().isVisible(self._surfaceRef())
                self._eye.setChecked(on)
                self._eye.setIcon(self._icon('eye-outline' if on else 'eye-off-outline'))
            except Exception:
                logger.debug('surface editor: no visibility state', exc_info=True)
            finally:
                self._eye.blockSignals(False)
        self._buildUseMenu(stored)
        kind = self._kind
        self._whileEditing.setVisible(kind not in _NO_WHILE_EDITING)
        self._values.setVisible(kind not in _NO_VALUES)
        self._refreshFoButton()
        self._refreshUsedBy()

    @staticmethod
    def _icon(name):
        try:
            from foamflow.view.theming.icons import themedIcon
            return themedIcon(name)
        except Exception:
            from PySide6.QtGui import QIcon
            return QIcon()

    def _refreshUsedBy(self):
        refs = []
        if self._scaffold is not None and not self._isNew:
            try:
                refs = ScaffoldsDB().scaffoldReferences(self._scaffold.uuid)
            except Exception:
                logger.debug('surface editor: references unavailable', exc_info=True)
        head, detail = usedByText(refs)
        self._usedBy.setText(self.tr(head))
        self._usedByDetail.setText(detail if refs else self.tr(detail))

    def _eyeToggled(self, on):
        ws = self._workspace()
        if ws is None or self._scaffold is None:
            return
        ws.visibilityModel().setVisible(self._surfaceRef(), bool(on))
        self._eye.setIcon(self._icon('eye-outline' if on else 'eye-off-outline'))

    # ------------------------------------------------------- Use it menu
    def _buildUseMenu(self, stored: bool):
        menu = self._useMenu
        menu.clear()
        name = self._name.text() or KIND_LABELS.get(self._kind or '', '')
        header = menu.addSection(self.tr('Draw on {0}').format(name))
        header.setObjectName(PREFIX + 'useIt.section.draw')
        for key, label, preset in (('contour', 'Contour', 'contour'),
                                   ('vectors', 'Vectors', 'vectors'),
                                   ('pathlines', 'Pathlines seeded here', 'pathlines')):
            action = menu.addAction(self.tr(label))
            action.setObjectName(PREFIX + 'useIt.' + key)
            action.setEnabled(stored)
            action.triggered.connect(lambda _c=False, p=preset: self.drawOn(p))
        header = menu.addSection(self.tr('Measure on it'))
        header.setObjectName(PREFIX + 'useIt.section.measure')
        plot = menu.addAction(self.tr('Plot along it'))
        plot.setObjectName(PREFIX + 'useIt.plot')
        plot.setEnabled(stored and self._kind in ('line', 'rake'))
        plot.triggered.connect(self.plotAlong)
        report = menu.addAction(self.tr('Report on it (average, integral, flux)'))
        report.setObjectName(PREFIX + 'useIt.report')
        report.setEnabled(stored and self._reportable())
        report.triggered.connect(self.reportOn)
        self._useIt.setEnabled(stored)

    def _reportable(self) -> bool:
        s = self._scaffold
        if isinstance(s, BoundaryScaffold):
            return len(s.boundaries) == 1
        try:
            from foamflow.openfoam.function_objects.scaffold_sampled_surface import isScaffoldReportable
            return bool(isScaffoldReportable(s))
        except Exception:
            return False

    def drawOn(self, preset: str):
        """A new graphic of ``preset`` (contour / vectors / pathlines) whose one display
        item is this surface, opened in the graphic editor (Classic: the graphic
        dialog); saving or accepting stores it."""
        ws = self._workspace()
        if ws is None or self._scaffold is None or self._isNew:
            return None
        from foamflow.base.graphic.display_item import DisplayItem
        from foamflow.base.graphic.graphic import Graphic
        from foamflow.base.graphic.graphics_db import GraphicsDB
        from foamflow.services.workflow_api_facade import WorkflowAPIFacade
        from foamflow.view.results.graphics.graphic_dialog import GraphicDialog
        times = WorkflowAPIFacade.instance().get_times()
        if not times:
            self._setError(self.tr('No results to display yet.'))
            return None
        graphic = Graphic(uuid=uuid4(), name=GraphicsDB().getNewGraphicName(preset))
        graphic.time = times[-1]
        item = DisplayItem(scaffoldUuid=self._scaffold.uuid)
        graphic.displayItems[self._scaffold.uuid] = item
        item.instanceUpdated.asyncConnect(graphic._displayItemUpdated)
        if preset == 'vectors':
            graphic.includeVectors = True
        from .page_registry import isClassicShell
        if not isClassicShell() and hasattr(ws, '_createInEditor'):
            # GH R4T T9: the same tabbed editor as Edit; Classic keeps the dialog
            return ws._createInEditor(graphic, preset, times)
        dialog = GraphicDialog(ws, graphic, times)
        dialog.accepted.connect(
            lambda g=graphic, p=preset: ws._startTask(ws._commitGraphicCreated(g, p)))
        if hasattr(ws, '_showModeless'):
            ws._showModeless(dialog)
        else:
            dialog.open()
        return dialog

    def plotAlong(self):
        """The Plots editor's line plot with this line's end points filled in
        (D-PLOT2, plan 1a: one plot generator). Returns the editor's line tab."""
        ws = self._workspace()
        if ws is None or self._kind not in ('line', 'rake') or self._isNew:
            return None
        before = getattr(ws, '_plotEditor', None)
        ws._openPlot('xy')
        editor = getattr(ws, '_plotEditor', None)
        if editor is None or editor is before:   # the editor did not open
            return None
        tab = editor.tab('line')
        s = self._scaffold
        if tab is not None:
            tab._p1.setText(','.join(str(getattr(s, 'point1' + a)) for a in 'XYZ'))
            tab._p2.setText(','.join(str(getattr(s, 'point2' + a)) for a in 'XYZ'))
            tab._n.setValue(int(s.numberOfSamples))   # D-9: the line's samples = points
        return tab

    def reportOn(self):
        """A surface report dialog with this surface selected."""
        ws = self._workspace()
        if ws is None or self._isNew:
            return None
        ws._openReport('surface')
        dialog = getattr(ws, '_dialog', None)
        if dialog is None or not hasattr(dialog, '_setSurface'):
            return None
        s = self._scaffold
        if isinstance(s, BoundaryScaffold):
            dialog._setSurface(('boundary', s.boundaries[0]))
        else:
            dialog._setSurface(('scaffold', s.uuid))
        return dialog

    # ------------------------------------------------- duplicate / delete
    async def duplicateAsync(self):
        """Store a copy of the saved surface under a new name and edit the copy."""
        if self._scaffold is None or self._isNew:
            return None
        try:
            done = await _commandAsync('results.surfaces.duplicate', {'id': str(self._scaffold.uuid),
                                                                      'store': self.store()})
        except CommandError as err:
            logger.exception('surface editor: duplicate failed')
            self._refuse(str(err.cause or err))
            return None
        copy = ScaffoldsDB().findScaffold(done['id'])
        self.load(copy)
        self.saved.emit(copy)
        return copy

    async def deleteAsync(self):
        """Delete the saved surface (refused while a graphic or report uses it)."""
        if self._scaffold is None or self._isNew:
            return False
        scaffold = self._scaffold
        ws = self._workspace()
        if ws is not None and hasattr(ws, '_deleteScaffold'):
            await ws._deleteScaffold(scaffold)       # asks, and refuses a surface in use
        else:
            references = _command('results.surfaces.references', {'id': str(scaffold.uuid)})
            if references:
                self._refuse(self.tr('It is used by {0}.').format(
                    ', '.join(r['name'] for r in references)))
                return False
            try:
                await _commandAsync('results.surfaces.remove', {'id': str(scaffold.uuid), 'confirm': True})
            except CommandError as err:
                raise (err.cause or err) from None
        if ScaffoldsDB().findScaffold(scaffold.uuid) is not None:
            return False
        try:   # FA-A66-2: the workspace delete removes it; what is left is removed here
            if self.store().functionObject(scaffold.uuid) \
                    and not _command('results.surfaces.function_object_remove',
                                     {'id': str(scaffold.uuid), 'store': self.store()}):
                self._refuse(self.tr('The surface was deleted, but its function object is '
                                     'still in system/controlDict.'))
        except Exception as exc:
            logger.exception('surface editor: function object not removed')
            self._refuse(self.tr('The surface was deleted, but its function object was not '
                                 'removed: {0}').format(getattr(exc, 'cause', None) or exc))
        _command('results.surfaces.prefs_forget', {'id': str(scaffold.uuid), 'store': self.store()})
        self._closePreview()
        self._refreshChrome()
        self.finished.emit(0)
        self.cancelled.emit()
        return True

    # ---------------------------------------------------- Values on it
    def _interpolate(self) -> bool:
        return self._interp.currentData() == 'point'

    def _isSampledSet(self) -> bool:
        return isinstance(self._scaffold, (LineScaffold, CurveScaffold))

    def _loadFoFormats(self):
        from foamflow.openfoam.function_objects.surface_options import SET_FORMATS, SURFACE_FORMATS
        formats = SET_FORMATS if self._isSampledSet() else SURFACE_FORMATS
        current = self._foFormat.currentData()
        if [self._foFormat.itemData(i) for i in range(self._foFormat.count())] != list(formats):
            self._foFormat.blockSignals(True)
            self._foFormat.clear()
            for fmt in formats:
                self._foFormat.addItem(fmt, fmt)
            self._foFormat.setCurrentIndex(max(0, self._foFormat.findData(current)))
            self._foFormat.blockSignals(False)

    def _foOptions(self) -> dict:
        self._loadFoFormats()
        options = {'format': self._foFormat.currentData(), 'writeControl': self._foControl.currentData()}
        if options['writeControl'] == 'timeStep':
            options['writeInterval'] = self._foInterval.value()
        fields = [f for f in self._foFields.text().replace(',', ' ').split() if f]
        if fields:
            options['fields'] = fields
        operation = getattr(self, '_foOperation', None)      # GW.7 r3: region -> volFieldValue
        if operation is not None and self._kind == 'region' and operation.currentData():
            options['operation'] = operation.currentData()
        return options

    def _loadFoOptions(self, options):
        options = options or {}
        self._loadFoFormats()
        widgets = (self._foFormat, self._foControl, self._foInterval, self._foFields)
        for w in widgets:
            w.blockSignals(True)
        self._foFormat.setCurrentIndex(max(0, self._foFormat.findData(options.get('format'))))
        self._foControl.setCurrentIndex(max(0, self._foControl.findData(options.get('writeControl', 'writeTime'))))
        self._foInterval.setValue(int(options.get('writeInterval', 1)))
        self._foFields.setText(' '.join(options.get('fields', ())))
        operation = getattr(self, '_foOperation', None)      # GW.7 r3
        if operation is not None:
            operation.blockSignals(True)
            operation.setCurrentIndex(max(0, operation.findData(options.get('operation', ''))))
            operation.blockSignals(False)
        for w in widgets:
            w.blockSignals(False)
        self._foInterval.setEnabled(self._foControl.currentData() == 'timeStep')

    def _foOptionsChanged(self, *_):
        self._foInterval.setEnabled(self._foControl.currentData() == 'timeStep')
        if self._loading:
            return
        if self._scaffold is not None and not self._isNew:
            self._refreshFunctionObject()

    def _refreshFoButton(self):
        entry = None
        if self._scaffold is not None and not self._isNew:
            entry = self.store().functionObject(self._scaffold.uuid)
        supported = self._scaffold is not None and sfo.supportsFunctionObject(self._scaffold) \
            and not (isinstance(self._scaffold, CurveScaffold) and self._scaffold.method == 'edge')
        self._foButton.setEnabled(bool(supported and not self._isNew))
        if entry:
            self._foButton.setText(self.tr('Remove the function object'))
            options = entry.get('options') or {}
            when = (self.tr('Written every {0} time steps').format(int(options.get('writeInterval', 1)))
                    if options.get('writeControl') == 'timeStep' else self.tr('Written at every write time'))
            self._foStatus.setText(when + ': ' + ', '.join(entry.get('names', ())))
        else:
            self._foButton.setText(self.tr('Add as a function object'))
            if self._isNew:
                self._foStatus.setText(self.tr('Save the surface first.'))
            elif not supported:
                self._foStatus.setText(self.tr('This surface has no sampling function object.'))
            else:
                self._foStatus.setText('')

    def toggleFunctionObject(self):
        """Add (or remove) the v13 sampling function object of the saved surface."""
        if self._scaffold is None or self._isNew:
            return None
        if self.store().functionObject(self._scaffold.uuid):
            try:
                _command('results.surfaces.function_object_remove',
                         {'id': str(self._scaffold.uuid), 'store': self.store()})
            except CommandError as err:
                raise (err.cause or err) from None
            names = []
        else:
            try:
                names = _command('results.surfaces.function_object_set',
                                 {'id': str(self._scaffold.uuid), 'interpolate': self._interpolate(),
                                  'store': self.store(), 'options': self._foOptions()})
            except Exception as exc:
                logger.exception('surface editor: function object not written')
                self._refuse(str(getattr(exc, 'cause', None) or exc))
                return None
        self._savePrefs()
        self._refreshFoButton()
        return names

    def _refreshFunctionObject(self):
        if self._scaffold is None or not self.store().functionObject(self._scaffold.uuid):
            return
        try:
            _command('results.surfaces.function_object_set',
                     {'id': str(self._scaffold.uuid), 'interpolate': self._interpolate(),
                      'store': self.store(), 'options': self._foOptions()})
        except Exception as exc:
            logger.exception('surface editor: function object not refreshed')
            self._refuse(self.tr('The function object was not updated and still samples the '
                                 'earlier surface: {0}').format(getattr(exc, 'cause', None) or exc))   # FA-A66-2

    def _interpChanged(self, *_):
        if self._loading:
            return
        if self._scaffold is not None and not self._isNew:
            self._savePrefs()
            self._refreshFunctionObject()

    # --------------------------------------------------- While editing
    def _liveToggled(self, on):
        if self._preview is not None or (on and self.isVisible()):
            self.preview().setLive(on)
        self._savePrefsQuietly()

    def _widgetToggled(self, on):
        if self._preview is not None or (on and self.isVisible()):
            self.preview().setWidgetShown(on)
        self._savePrefsQuietly()

    def _closePreview(self):
        if self._preview is not None:
            self._preview.close()

    def previewDraft(self):
        """The scaffold the form describes now, or None while it does not parse."""
        if self._kind is None or self._kind in _NO_WHILE_EDITING:
            return None
        try:
            return self._draft()
        except Exception:
            return None

    def widgetGeometry(self):
        """The drag handle for the current draft: ('plane'|'disk', origin, normal),
        ('line', p1, p2), ('sphere', centre, radius), ('point', p) or None."""
        d = self.previewDraft()
        if d is None:
            return None
        g = lambda prefix: tuple(float(getattr(d, prefix + a)) for a in 'XYZ')   # noqa: E731
        try:
            if self._kind == 'plane':
                return 'plane', g('origin'), g('normal')
            if self._kind == 'disk':
                return 'disk', g('center'), g('normal')
            if self._kind in ('line', 'rake'):
                return 'line', g('point1'), g('point2')
            if self._kind == 'sphere':
                return 'sphere', g('center'), float(d.radius)
            if self._kind == 'point':
                return 'point', g('point')
        except (TypeError, ValueError):
            return None
        return None

    def applyWidget(self, kind: str, payload):
        """A drag handle moved: write its coordinates into the form."""
        k = self._kind
        if kind == 'plane' and k == 'plane':
            self.setMethod('pn')
            self._edits['flip'].setChecked(False)
            self._setVec('pt', *payload[0])
            self._setVec('nm', *payload[1])
        elif kind in ('plane', 'disk') and k == 'disk':
            self._setVec('c', *payload[0])
            self._setVec('nm', *payload[1])
        elif kind == 'line' and k in ('line', 'rake'):
            if k == 'line':
                self.setMethod('2p')
            self._setVec('p1', *payload[0])
            self._setVec('p2', *payload[1])
        elif kind == 'sphere' and k == 'sphere':
            self._setVec('c', *payload[0])
            self._edits['r'].setText(_num(float(payload[1])))
        elif kind == 'point' and k == 'point':
            self.setMethod('one')
            self._edits['snap'].setCurrentIndex(0)
            self._setVec('pt', *payload[0])

    def _changed(self, *_):
        """Any input changed: refresh the read-only rows and the preview."""
        if self._loading or self._kind is None:
            return
        if getattr(self, '_refusedText', None) and self.errorText() == self._refusedText:
            self._setError('')      # the reason of a refused Save belongs to the values it was refused for
        self._refreshInfo()
        if self.isVisible() and self._kind not in _NO_WHILE_EDITING:
            self.preview().schedule()

    def showEvent(self, event):
        super().showEvent(event)
        if self._kind is not None and self._kind not in _NO_WHILE_EDITING:
            self.preview().schedule()

    def hideEvent(self, event):
        self.finished.emit(0)    # disarm any pending pick
        self._closePreview()
        super().hideEvent(event)

    # --------------------------------------------------------- prefs
    _PREF_SKIP = ('field', 'comp', 'patches')   # T6-PS1: ffield is kept, like its which and fpatch

    def _prefs(self) -> dict:
        texts = {}
        for key, widget in self._edits.items():
            if key in self._PREF_SKIP:
                continue
            if isinstance(widget, QLineEdit):
                texts[key] = widget.text()
            elif isinstance(widget, QSpinBox):
                texts[key] = widget.value()
            elif isinstance(widget, QCheckBox):
                texts[key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                data = widget.currentData()
                texts[key] = data if isinstance(data, str) else widget.currentText()
        return {'method': self.method(), 'texts': texts, 'live': self._live.isChecked(),
                'widget': self._widget.isChecked(), 'interp': self._interp.currentData(),
                'fp': fingerprint(self._scaffold) if self._scaffold is not None else ''}

    def _savePrefs(self):
        if self._scaffold is None or self._isNew:
            return
        try:
            _command('results.surfaces.prefs_set', {'id': str(self._scaffold.uuid), 'prefs': self._prefs(),
                                                    'store': self.store()})
        except Exception as exc:
            logger.exception('surface editor: inputs not kept')
            showNotSaved(self, getattr(exc, 'cause', None) or exc)

    def _savePrefsQuietly(self):
        if self._loading or self._scaffold is None or self._isNew:
            return
        try:
            _command('results.surfaces.prefs_update', {
                'id': str(self._scaffold.uuid), 'store': self.store(),
                'patch': {'live': self._live.isChecked(), 'widget': self._widget.isChecked(),
                          'interp': self._interp.currentData()}})
        except CommandError as err:
            raise (err.cause or err) from None

    def _restorePrefs(self, scaffold):
        prefs = self.store().prefs(scaffold.uuid)
        entry = self.store().functionObject(scaffold.uuid)
        interp = prefs.get('interp') or (('point' if entry.get('interpolate') else 'cell')
                                         if entry else None)
        if interp:
            index = self._interp.findData(interp)
            if index >= 0:
                self._interp.setCurrentIndex(index)
        self._loadFoOptions(entry.get('options') if entry else None)  # GG-320/GG-416
        for box, key in ((self._live, 'live'), (self._widget, 'widget')):
            if key in prefs:
                box.setChecked(bool(prefs[key]))
        if not prefs or prefs.get('fp') != fingerprint(scaffold):
            return        # changed elsewhere since: the scaffold's own fields win
        if prefs.get('method'):
            self.setMethod(prefs['method'])
        for key, value in (prefs.get('texts') or {}).items():
            widget = self._edits.get(key)
            if isinstance(widget, QLineEdit):
                widget.setText(str(value))
            elif isinstance(widget, QSpinBox):
                widget.setValue(int(value))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QComboBox):
                index = widget.findData(value)
                if index < 0:
                    index = widget.findText(str(value))
                if index >= 0:
                    widget.setCurrentIndex(index)
                elif widget.isEditable():
                    widget.setEditText(str(value))
        self._refreshRows()

    # ------------------------------------------------------------- building
    def _clearBody(self):
        while self._bodyLayout.count():
            item = self._bodyLayout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._rows, self._edits, self._method, self._form = {}, {}, None, None

    def _pick(self):
        if self._picker is None:
            from foamflow.view.results.scaffolds.point_pick_helper import PointPickController
            self._picker = PointPickController(self)
            self._picker.armedChanged.connect(self._pickArmed)
        return self._picker

    def _pickArmed(self, armed: bool):
        """The drag handles leave the view while a point is picked: they lie over the model and took the click."""
        preview = self.preview()
        if armed:
            self._handlesBack = preview.isWidgetShown()
            preview.setWidgetShown(False)
        elif getattr(self, '_handlesBack', False):
            self._handlesBack = False
            preview.setWidgetShown(True)

    def _build(self, kind: str):
        self._clearBody()
        self._kindLabel.setText(self.tr(KIND_LABELS[kind]))
        if kind in METHODS:
            self._method = QComboBox()
            self._method.setObjectName(PREFIX + 'method')
            for value, label in METHODS[kind]:
                self._method.addItem(self.tr(label), value)
            self._bodyLayout.addWidget(self._method)
            self._method.currentIndexChanged.connect(self._refreshRows)
            self._method.currentIndexChanged.connect(self._changed)
        form = QFormLayout()
        self._form = form
        host = QWidget()
        host.setLayout(form)
        self._bodyLayout.addWidget(host)

        for key, label, wkind, methods, needs, extra in _FIELDS[kind]:
            widget, row = self._makeInput(key, wkind, extra)
            widget.setObjectName(PREFIX + key)
            self._edits[key] = widget
            form.addRow(self.tr(label) if label else '', row)
            self._rows[key] = (row, methods, needs, extra.get('when'))
            self._watch(widget)
            if isinstance(widget, QCheckBox):
                widget.toggled.connect(self._refreshRows)
        if 'bmin' in self._edits:
            from foamflow.view.widgets.xyz_boxes import boxesOf, limitPair
            limitPair(boxesOf(self._edits['bmin']), boxesOf(self._edits['bmax']))
        if kind in ('isoSurface', 'isoClip'):
            self._fillComponents()
            self._edits['field'].currentIndexChanged.connect(self._refreshRows)
        if kind == 'point':
            self._edits['which'].currentIndexChanged.connect(self._refreshRows)
        self._refreshRows()

    def _watch(self, widget):
        for signal in ('textChanged', 'valueChanged', 'toggled', 'currentIndexChanged',
                       'itemChanged'):
            sig = getattr(widget, signal, None)
            if sig is not None:
                try:
                    sig.connect(self._changed)
                except (TypeError, RuntimeError):
                    pass
                if signal in ('textChanged', 'valueChanged', 'toggled'):
                    break

    def _caption(self, row_layout, extra):
        if extra.get('caption'):
            caption = QLabel(self.tr(extra['caption']))
            caption.setProperty('role', 'caption')
            row_layout.addWidget(caption)

    def _makeInput(self, key: str, wkind: str, extra: dict):
        if wkind == 'vec':
            edit = QLineEdit()
            edit.setPlaceholderText('x, y, z')
            row = QWidget()
            from foamflow.view.widgets.xyz_boxes import xyzBoxes
            edit.setObjectName(PREFIX + key)
            layout = QHBoxLayout(row)
            layout.addWidget(xyzBoxes(edit, unit=None if extra.get('axes') else 'm'), 1)
            layout.setContentsMargins(0, 0, 0, 0)
            if extra.get('axes'):
                for name, vec in (('px', (1, 0, 0)), ('py', (0, 1, 0)), ('pz', (0, 0, 1))):
                    button = QToolButton()
                    button.setObjectName(f'{PREFIX}{key}.{name}')
                    button.setText('+' + name[1].upper())
                    button.clicked.connect(lambda _c=False, k=key, v=vec: self._setVec(k, *v))
                    layout.addWidget(button)
                view = QToolButton()
                view.setObjectName(f'{PREFIX}{key}.view')
                view.setText(self.tr('From the view'))
                view.setToolTip(self.tr('The direction the camera looks along'))
                view.clicked.connect(lambda _c=False, k=key: self._fromView(k))
                layout.addWidget(view)
            button = self._pick().vectorButton(edit, self.tr('Pick'))
            button.setObjectName(PREFIX + key + '.pick')
            button.setToolTip(self.tr('Pick on model: click this, then click a point on the model.'))
            layout.addWidget(button)
            return edit, row
        if wkind.startswith('int:'):
            spin = QSpinBox()
            spin.setRange(int(wkind.split(':')[1]), 1000000)
            return spin, spin
        if wkind == 'ints':
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            first = QSpinBox()
            first.setRange(extra['low'][0], 1000000)
            second = QSpinBox()
            second.setRange(extra['low'][1], 1000000)
            second.setObjectName(PREFIX + extra['key2'])
            self._edits[extra['key2']] = second
            self._watch(second)
            layout.addWidget(first)
            layout.addWidget(second)
            self._caption(layout, extra)
            return first, row
        if wkind == 'nums':
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            first, second = QLineEdit(), QLineEdit()
            second.setObjectName(PREFIX + extra['key2'])
            self._edits[extra['key2']] = second
            self._watch(second)
            layout.addWidget(first)
            layout.addWidget(second)
            self._caption(layout, extra)
            return first, row
        if wkind == 'num':
            edit = QLineEdit()
            if not extra.get('caption'):
                return edit, edit
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(edit, 1)
            self._caption(layout, extra)
            return edit, row
        if wkind == 'bool':
            box = QCheckBox(self.tr(extra['caption']) if extra.get('caption') else '')
            return box, box
        if wkind in ('field', 'comp'):
            combo = QComboBox()
            if wkind == 'field':
                try:
                    from foamflow.view.widgets.post_field_selector import loadFieldsComboBox
                    loadFieldsComboBox(combo)
                except Exception:
                    logger.exception('surface editor: field list unavailable')
            return combo, combo
        if wkind == 'choice':
            combo = QComboBox()
            for value, label in extra['options']:
                combo.addItem(self.tr(label), value)
            return combo, combo
        if wkind == 'combo':
            combo = QComboBox()
            self._fillSource(combo, extra['source'])
            return combo, combo
        if wkind == 'info':
            label = QLabel(self.tr(extra['text']) if extra.get('text') else '')
            label.setWordWrap(True)
            if not extra.get('button'):
                return label, label
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(label, 1)
            button = QPushButton(self.tr(extra['button']))
            button.setObjectName(f'{PREFIX}{key}.compute')
            button.clicked.connect(self.computeRange)
            layout.addWidget(button)
            return label, row
        if wkind == 'offset':
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            axis = QLabel()
            axis.setObjectName(f'{PREFIX}{key}.axis')
            edit = QLineEdit()
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setObjectName(f'{PREFIX}{key}.slider')
            slider.setRange(0, 1000)
            slider.valueChanged.connect(self._offsetSlid)
            edit.textEdited.connect(self._offsetTyped)
            layout.addWidget(axis)
            layout.addWidget(edit)
            layout.addWidget(slider, 1)
            self._offsetAxis, self._offsetSlider = axis, slider
            return edit, row
        if wkind == 'curvePoints':
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            sink = QLineEdit()           # the pick target: each pick is appended to Points
            sink.setVisible(False)
            sink.setObjectName(f'{PREFIX}{key}.pickSink')
            sink.textChanged.connect(self._appendPickedPoint)
            pick = self._pick().vectorButton(sink, self.tr('⌖ Pick points'))
            pick.setObjectName(f'{PREFIX}{key}.pick')
            imp = QPushButton(self.tr('Import CSV…'))
            imp.setObjectName(f'{PREFIX}{key}.csv')
            imp.clicked.connect(lambda: self.importCsv())
            layout.addWidget(pick)
            layout.addWidget(imp)
            layout.addWidget(sink)
            layout.addStretch(1)
            return row, row
        if wkind == 'patches':
            listing = QListWidget()
            try:
                from foamflow.coredb.boundary_db import BoundaryDB
                for item in BoundaryDB.getBoundarySelectorItems():
                    entry = QListWidgetItem(item.label)
                    entry.setData(Qt.ItemDataRole.UserRole, str(item.data))
                    entry.setFlags(entry.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    entry.setCheckState(Qt.CheckState.Unchecked)
                    listing.addItem(entry)
            except Exception:
                logger.exception('surface editor: boundary list unavailable')
            return listing, listing
        edit = QLineEdit()                 # 'text'
        if extra.get('placeholder'):
            edit.setPlaceholderText(extra['placeholder'])
        if extra.get('source'):
            names = self._sourceNames(extra['source'])
            if names:
                completer = QCompleter(names, edit)
                completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                completer.setFilterMode(Qt.MatchFlag.MatchContains)
                edit.setCompleter(completer)
        if key == 'pts':
            from foamflow.view.widgets.xyz_boxes import PointsTable; edit.setObjectName(f'{PREFIX}{key}'); return edit, PointsTable(edit)  # noqa: E702
        return edit, edit

    def _sourceNames(self, source) -> list[str]:
        if source == 'patches':
            return geo.patchNames()
        if source == 'zones':
            return geo.cellZoneNames()
        if source == 'sets':
            return geo.cellSetNames()
        return []

    def _fillSource(self, combo, source):
        if source == 'bases':
            me = self._scaffold.uuid if self._scaffold is not None else None
            for s in ScaffoldsDB().getScaffolds().values():
                if isinstance(s, (PlaneScaffold, DiskScaffold)) and s.uuid != me:
                    combo.addItem(s.name, str(s.uuid))
            return
        for name in self._sourceNames(source):
            combo.addItem(name, name)

    def _refreshRows(self, *_):
        if self._form is None:
            return
        method = self.method()
        for key, (row, methods, needs, when) in self._rows.items():
            visible = methods is None or method in methods
            if visible and needs is not None:
                visible = self._edits[needs].isChecked()
            if visible and when is not None:
                visible = self._when(when)
            self._form.setRowVisible(row, visible)
        if self._kind == 'plane' and method in _AXIS:
            self._offsetAxis.setText(_AXIS_LABEL[method])
            self._syncSlider()

    def _when(self, name) -> bool:
        from foamflow.base.constants import FieldType
        if name == 'vector':
            field = self._edits['field'].currentData()
            return bool(field is not None and field.type == FieldType.VECTOR)
        if name == 'faceField':
            return self._edits['which'].currentData() in ('max', 'min')
        return True

    def _fillComponents(self):
        from foamflow.base.constants import VectorComponent
        comp = self._edits['comp']
        if comp.count() == 0:
            for component in VectorComponent:
                comp.addItem(component.name.capitalize(), component)

    def _nameChanged(self, text):
        problem = nameError(text, self._scaffold.uuid) if self._scaffold is not None else None
        self._name.setProperty('invalid', bool(problem))
        self._name.setToolTip(problem or self.tr(
            'Name: starts with a letter or _; letters, digits, _ - only (no "."); must be unique'))

    def _setError(self, text: str):
        self._error.setText(text)
        self._error.setVisible(bool(text))

    def _refuse(self, text: str):
        self._refusedText = text
        self._setError(text)
        self.failed.emit(text)

    # ------------------------------------------------------- row helpers
    def _fromView(self, key):
        """Fill ``key`` with the camera's direction of projection."""
        try:
            from foamflow.services.results.viewport_service import ResultsViewportService
            canvas = ResultsViewportService().canvas
            camera = canvas.view().renderer().GetActiveCamera()
            self._setVec(key, *camera.GetDirectionOfProjection())
        except Exception:
            self._setError(self.tr('No 3D view is open to take the direction from.'))

    def _axisRange(self):
        method = self.method()
        bounds = geo.meshBounds()
        if bounds is None or method not in _AXIS:
            return None
        i = _AXIS[method]
        lo, hi = bounds[2 * i], bounds[2 * i + 1]
        return (lo, hi) if hi > lo else None

    def _syncSlider(self):
        span = self._axisRange()
        slider = self._offsetSlider
        slider.setEnabled(span is not None)
        if span is None or not _isNumber(self._edits['off'].text()):
            return
        lo, hi = span
        value = (float(self._edits['off'].text()) - lo) / (hi - lo)
        slider.blockSignals(True)
        slider.setValue(int(round(max(0.0, min(1.0, value)) * 1000)))
        slider.blockSignals(False)

    def _offsetSlid(self, position):
        span = self._axisRange()
        if span is None:
            return
        lo, hi = span
        self._edits['off'].setText(_num(lo + (hi - lo) * position / 1000.0))

    def _offsetTyped(self, _text):
        self._syncSlider()

    def _appendPickedPoint(self, text):
        if not text:
            return
        parts = [p for p in re.split(r'[,\s]+', text.strip()) if p]
        if len(parts) != 3 or not all(_isNumber(p) for p in parts):
            return
        pts = self._edits['pts']
        current = pts.text().strip()
        point = ' '.join(_numText(p) for p in parts)
        pts.setText(f'{current}; {point}' if current else point)

    def importCsv(self, path: str | None = None) -> int:
        """Read curve points (x, y, z per row; a header row is skipped) into Points."""
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, self.tr('Import points'), '',
                                                  self.tr('CSV files (*.csv *.txt);;All files (*)'))
            if not path:
                return 0
        points = []
        try:
            with open(path, newline='', encoding='utf-8-sig') as handle:
                sample = handle.read(4096)
                handle.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=',; \t')
                except csv.Error:
                    dialect = csv.excel
                for row in csv.reader(handle, dialect):
                    cells = [c.strip() for c in row if c.strip()]
                    if len(cells) >= 3 and all(_isNumber(c) for c in cells[:3]):
                        points.append(' '.join(_numText(c) for c in cells[:3]))
        except OSError as exc:
            self._setError(str(exc))
            return 0
        if not points:
            self._setError(self.tr('No rows of three numbers were found in {0}.').format(path))
            return 0
        self._edits['pts'].setText('; '.join(points))
        return len(points)

    def _resultsMesh(self):
        try:
            from foamflow.services.results.viewport_service import ResultsViewportService
            graphic = getattr(ResultsViewportService().canvas, '_graphic', None)
            return graphic
        except Exception:
            return None

    def computeRange(self):
        """Show the min and max of the chosen field on the loaded results."""
        from foamflow.base.constants import FieldType, VectorComponent
        from foamflow.openfoam.solver_field import getSolverFieldName
        label = self._edits.get('drange')
        field = self._edits['field'].currentData() if 'field' in self._edits else None
        if label is None or field is None:
            return None
        component = None
        if field.type == FieldType.VECTOR:
            comp = self._edits['comp'].currentData()
            if comp is not None and comp != VectorComponent.MAGNITUDE:
                component = _COMPONENT_INDEX.get(comp.name)
        graphic = self._resultsMesh()
        mesh = getattr(graphic, 'polyMesh', None) if graphic is not None else None
        lo, hi = math.inf, -math.inf
        for data in _leaves(mesh):
            try:
                a, b = geo.fieldRange(data, getSolverFieldName(field), component)
            except geo.GeometryError:
                continue
            lo, hi = min(lo, a), max(hi, b)
        if not math.isfinite(lo):
            label.setText(self.tr('Not available: no results are loaded for this field.'))
            return None
        label.setText(f'{_num(lo)} … {_num(hi)}')
        if self._kind == 'isoSurface':
            if not self._edits['from'].text().strip():
                self._edits['from'].setText(_num(lo))
            if not self._edits['to'].text().strip():
                self._edits['to'].setText(_num(hi))
        return lo, hi

    def _refreshInfo(self):
        """The read-only rows: sizes, lengths, face counts, time."""
        e, kind = self._edits, self._kind
        try:
            if kind == 'parallelogram':
                o, a, b = (self._vec(k, k) for k in ('o', 'a', 'b'))
                e['size'].setText(f'{_num(geo.distance(o, a))} × {_num(geo.distance(o, b))} m')
            elif kind == 'line':
                d = self._draft()
                p1 = tuple(float(getattr(d, 'point1' + x)) for x in 'XYZ')
                p2 = tuple(float(getattr(d, 'point2' + x)) for x in 'XYZ')
                e['linfo'].setText(f'{_num(geo.distance(p1, p2))} m')
        except (FormError, geo.GeometryError, ValueError, TypeError):
            if kind == 'parallelogram':
                e['size'].setText('')
            elif kind == 'line':
                e['linfo'].setText('')
        if kind == 'boundary':
            faces = 0
            for bcid in self._checkedPatches():
                try:
                    from foamflow.coredb.boundary_db import BoundaryDB
                    data = geo.patchDataset(BoundaryDB.getBoundaryName(bcid))
                    faces += int(data.GetNumberOfCells()) if data is not None else 0
                except Exception:
                    continue
            e['faces'].setText(f'{faces:,}' if faces else self.tr('Not loaded'))
        if kind == 'isoSurface':
            graphic = self._resultsMesh()
            t = getattr(graphic, 'time', None) if graphic is not None else None
            e['time'].setText(self.tr('Follows the time bar · t = {0}').format(t if t else '…'))

    def _checkedPatches(self) -> list[str]:
        listing = self._edits.get('patches')
        if listing is None:
            return []
        return [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                if listing.item(i).checkState() == Qt.CheckState.Checked]

    # ----------------------------------------------------------- form <-> scaffold
    def _setVec(self, key, x, y, z):
        self._edits[key].setText(_vecText((float(x), float(y), float(z))))

    def _fill(self, s):
        """Put scaffold ``s`` into the form."""
        e, kind = self._edits, self._kind
        self._name.setText(s.name)
        f = lambda *names: [float(getattr(s, n)) for n in names]   # noqa: E731
        try:
            if kind == 'plane':
                origin = f('originX', 'originY', 'originZ')
                self._setVec('pt', *origin)
                self._setVec('p1', *origin)
                self._setVec('p2', origin[0] + 1, origin[1], origin[2])
                self._setVec('p3', origin[0], origin[1] + 1, origin[2])
                self._setVec('nm', *f('normalX', 'normalY', 'normalZ'))
                e['off'].setText('0')
                e['dist'].setText('0')
                e['odist'].setText('0')
                e['flip'].setChecked(False)
                e['bound'].setChecked(bool(s.bounded))
                self._setVec('bmin', *f('boundsMinX', 'boundsMinY', 'boundsMinZ'))
                self._setVec('bmax', *f('boundsMaxX', 'boundsMaxY', 'boundsMaxZ'))
                self.setMethod('pn')
            elif kind == 'disk':
                self._setVec('c', *f('centerX', 'centerY', 'centerZ'))
                self._setVec('nm', *f('normalX', 'normalY', 'normalZ'))
                e['ro'].setText(str(s.outerRadius))
                e['ri'].setText(str(s.innerRadius))
                e['nr'].setValue(int(s.radialSamples))
                e['nc'].setValue(int(s.circumferentialSamples))
            elif kind == 'parallelogram':
                self._setVec('o', *f('originX', 'originY', 'originZ'))
                self._setVec('a', *f('point1X', 'point1Y', 'point1Z'))
                self._setVec('b', *f('point2X', 'point2Y', 'point2Z'))
                e['na'].setValue(int(s.point1Samples))
                e['nb'].setValue(int(s.point2Samples))
            elif kind == 'sphere':
                self._setVec('c', *f('centerX', 'centerY', 'centerZ'))
                e['r'].setText(str(s.radius))
                e['lon'].setValue(int(s.longitudeSamples))
                e['lat'].setValue(int(s.latitudeSamples))
            elif kind in ('line', 'rake'):
                p1 = f('point1X', 'point1Y', 'point1Z')
                p2 = f('point2X', 'point2Y', 'point2Z')
                self._setVec('p1', *p1)
                self._setVec('p2', *p2)
                e['N'].setValue(int(s.numberOfSamples))
                if kind == 'line':
                    span = geo.distance(p1, p2)
                    d = geo._sub(p2, p1)
                    self._setVec('dir', *(d if span > 0 else (1, 0, 0)))
                    e['len'].setText(_num(span if span > 0 else 1.0))
                    self.setMethod('2p')
            elif kind == 'point':
                self._setVec('pt', *f('pointX', 'pointY', 'pointZ'))
                self.setMethod('one')
            elif kind == 'isoSurface':
                self._fillFieldCombos(s)
                values = str(s.isoValues).split()
                e['val'].setText(values[0] if values else '0')
                e['list'].setText(' '.join(values))
                e['from'].setText(values[0] if values else '')
                e['to'].setText(values[-1] if values else '')
                e['count'].setValue(max(1, len(values)))
                e['per'].setValue(int(s.surfacePerValue))
                e['spacing'].setText(str(s.spacing))
                self.setMethod('one' if len(values) <= 1 else 'list')
            elif kind == 'region':
                self.setMethod(s.method)
                e['expr'].setText(str(s.expression))
                e['zone'].setText(str(s.zoneName))
                e['set'].setText(str(s.setName))
                self._setVec('bmin', *f('boxMinX', 'boxMinY', 'boxMinZ'))
                self._setVec('bmax', *f('boxMaxX', 'boxMaxY', 'boxMaxZ'))
            elif kind == 'curve':
                self.setMethod(s.method)
                e['pts'].setText(str(s.points))
                e['N'].setValue(int(s.numberOfSamples))
                e['patch'].setText(str(s.patch))
                e['fa'].setText(str(s.featureAngle))
            elif kind == 'isoClip':
                self._fillFieldCombos(s)
                e['lo'].setText(str(s.minValue))
                e['hi'].setText(str(s.maxValue))
            elif kind == 'boundary':
                chosen = {str(b) for b in s.boundaries}
                listing = e['patches']
                for i in range(listing.count()):
                    item = listing.item(i)
                    item.setCheckState(Qt.CheckState.Checked
                                       if item.data(Qt.ItemDataRole.UserRole) in chosen
                                       else Qt.CheckState.Unchecked)
        except (TypeError, ValueError):
            logger.exception('surface editor: could not show %s', s.name)
        self._refreshRows()

    def _fillFieldCombos(self, s):
        self._fillComponents()
        field, comp = self._edits['field'], self._edits['comp']
        for i in range(field.count()):
            candidate = field.itemData(i)
            if (candidate is not None and candidate.codeName == s.field.codeName
                    and candidate.category == s.field.category):
                field.setCurrentIndex(i)
                break
        index = comp.findData(s.fieldComponent)
        if index >= 0:
            comp.setCurrentIndex(index)

    def _vec(self, key: str, label: str) -> tuple[float, float, float]:
        parts = [p for p in re.split(r'[,\s;]+', self._edits[key].text().strip()) if p]
        try:
            values = [float(p) for p in parts]
        except ValueError:
            values = []
        if len(values) != 3 or not all(math.isfinite(v) for v in values):
            raise FormError(f'{label} must be three finite numbers x, y, z.')
        return values[0], values[1], values[2]

    def _float(self, key: str, label: str) -> float:
        text = self._edits[key].text()
        if not _isNumber(text):
            raise FormError(f'{label} must be a finite number.')
        return float(text)

    def _planeGeometry(self):
        """(origin, normal) the plane rows describe, before Flip."""
        e, method, base = self._edits, self.method(), self._scaffold
        v = self._vec
        if method == 'pn':
            return v('pt', 'Origin'), v('nm', 'Normal')
        if method in ('p2', 'p3'):
            origin, p2 = v('p1', 'Point 1'), v('p2', 'Point 2')
            if method == 'p2':
                normal = tuple(p2[i] - origin[i] for i in range(3))
                if all(abs(c) < 1e-30 for c in normal):
                    raise FormError('The two points must be different to define a normal.')
                return origin, normal
            p3 = v('p3', 'Point 3')
            a = [p2[i] - origin[i] for i in range(3)]
            b = [p3[i] - origin[i] for i in range(3)]
            normal = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
                      a[0] * b[1] - a[1] * b[0])
            if all(abs(c) < 1e-30 for c in normal):
                raise FormError('The three points are collinear, so they do not define a plane.')
            return origin, normal
        if method in _AXIS:
            axis = _AXIS[method]
            if not _isNumber(e['off'].text()):
                raise FormError('Offset must be a finite number.')
            origin = [float(base.originX), float(base.originY), float(base.originZ)]
            origin[axis] = float(e['off'].text())
            normal = [0.0, 0.0, 0.0]
            normal[axis] = 1.0
            return origin, normal
        if method == 'patch':
            name = e['ppatch'].currentText()
            if not name:
                raise FormError('Choose the patch (load the mesh first).')
            data = geo.patchDataset(name)
            if data is None:
                raise FormError(f'The patch {name} is not in the loaded mesh.')
            try:
                return geo.planeFromPatch(data, self._float('dist', 'Into the fluid'))
            except geo.GeometryError as exc:
                raise FormError(str(exc)) from exc
        # offset from a surface
        uid = e['base'].currentData()
        other = ScaffoldsDB().findScaffold(uid) if uid else None
        if other is None:
            raise FormError('Choose the plane or disk to offset from.')
        prefix = 'origin' if isinstance(other, PlaneScaffold) else 'center'
        o = tuple(float(getattr(other, prefix + a)) for a in 'XYZ')
        n = tuple(float(getattr(other, 'normal' + a)) for a in 'XYZ')
        try:
            return geo.planeOffset(o, n, self._float('odist', 'Distance'))
        except geo.GeometryError as exc:
            raise FormError(str(exc)) from exc

    def _linePoints(self):
        e, method, v = self._edits, self.method(), self._vec
        start = v('p1', 'Start')
        try:
            if method == 'dir':
                return geo.lineFromDirection(start, v('dir', 'Direction'),
                                             self._float('len', 'Length'))
            if method == 'axis':
                return geo.lineAlongAxis(start, e['axis'].currentData(), geo.meshBounds())
        except geo.GeometryError as exc:
            raise FormError(str(exc)) from exc
        return start, v('p2', 'End')

    def _pointLocation(self):
        e, v = self._edits, self._vec
        point = v('pt', 'Point')
        try:
            if self.method() == 'face':
                name = e['fpatch'].currentText()
                if not name:
                    raise FormError('Choose the patch (load the mesh first).')
                which = e['which'].currentData()
                if which == 'nearest':
                    return geo.nearestFaceCentre(point, [geo.patchDataset(name)])
                field = e['ffield'].currentData()
                if field is None:
                    raise FormError('Choose the field.')
                from foamflow.openfoam.solver_field import getSolverFieldName
                graphic = self._resultsMesh()
                block = _namedBlock(getattr(graphic, 'polyMesh', None), name)
                if block is None:
                    raise FormError(f'No results are loaded on the patch {name}.')
                return geo.faceWhereField(block, getSolverFieldName(field), which)
            snap = e['snap'].currentData()
            if snap == 'cell':
                return geo.nearestCellCentre(point, geo.internalMesh())
            if snap == 'face':
                snapshot = geo.meshSnapshot()
                return geo.nearestFaceCentre(point, snapshot.boundaries.values() if snapshot else ())
        except geo.GeometryError as exc:
            raise FormError(str(exc)) from exc
        return point

    def _isoValues(self) -> str:
        e, method = self._edits, self.method()
        if method == 'range':
            try:
                values = geo.spacedValues(self._float('from', 'From'), self._float('to', 'To'),
                                          e['count'].value(), e['scale'].currentData())
            except geo.GeometryError as exc:
                raise FormError(str(exc)) from exc
            return ' '.join(_num(x) for x in values)
        text = e['val'].text() if method == 'one' else e['list'].text()
        return ' '.join(_numText(t) for t in text.split())

    def _draft(self):
        """The scaffold the form describes (a copy; the live object is untouched).
        Raises FormError for inputs that cannot be turned into fields."""
        kind, e = self._kind, self._edits
        v = lambda key, label: self._vec(key, label)   # noqa: E731
        xyz = lambda prefix, t: {f'{prefix}{a}': _num(c) for a, c in zip('XYZ', t)}   # noqa: E731
        name = self._name.text()
        if kind == 'plane':
            origin, normal = self._planeGeometry()
            if e['flip'].isChecked():
                normal = tuple(-c for c in normal)
            fields = {**xyz('origin', origin), **xyz('normal', normal)}
            if e['bound'].isChecked():
                bmin, bmax = v('bmin', 'Box min'), v('bmax', 'Box max')
                fields.update(bounded=True, boundsMinX=_num(bmin[0]), boundsMinY=_num(bmin[1]),
                              boundsMinZ=_num(bmin[2]), boundsMaxX=_num(bmax[0]),
                              boundsMaxY=_num(bmax[1]), boundsMaxZ=_num(bmax[2]))
            else:
                fields['bounded'] = False
        elif kind == 'disk':
            fields = {**xyz('center', v('c', 'Centre')), **xyz('normal', v('nm', 'Normal')),
                      'outerRadius': _numText(e['ro'].text()),
                      'innerRadius': _numText(e['ri'].text()),
                      'radialSamples': e['nr'].value(),
                      'circumferentialSamples': e['nc'].value()}
        elif kind == 'parallelogram':
            fields = {**xyz('origin', v('o', 'Origin')), **xyz('point1', v('a', 'Point 1')),
                      **xyz('point2', v('b', 'Point 2')),
                      'point1Samples': e['na'].value(), 'point2Samples': e['nb'].value()}
        elif kind == 'sphere':
            fields = {**xyz('center', v('c', 'Centre')), 'radius': _numText(e['r'].text()),
                      'longitudeSamples': e['lon'].value(), 'latitudeSamples': e['lat'].value()}
        elif kind == 'line':
            p1, p2 = self._linePoints()
            fields = {**xyz('point1', p1), **xyz('point2', p2), 'numberOfSamples': e['N'].value()}
        elif kind == 'rake':
            fields = {**xyz('point1', v('p1', 'Point 1')), **xyz('point2', v('p2', 'Point 2')),
                      'numberOfSamples': e['N'].value()}
        elif kind == 'point':
            fields = xyz('point', self._pointLocation())
        elif kind == 'isoSurface':
            fields = {'isoValues': self._isoValues(),
                      'surfacePerValue': e['per'].value(),
                      'spacing': _numText(e['spacing'].text())}
            fields.update(self._fieldFields())
        elif kind == 'region':
            method = self.method()
            fields = {'method': method}
            if method == 'expr':
                fields['expression'] = e['expr'].text().strip()
            elif method == 'czone':
                fields['zoneName'] = e['zone'].text().strip()
            elif method == 'set':
                fields['setName'] = e['set'].text().strip()
            else:
                fields.update(xyz('boxMin', v('bmin', 'Box min')),
                              **xyz('boxMax', v('bmax', 'Box max')))
        elif kind == 'curve':
            method = self.method()
            fields = {'method': method, 'numberOfSamples': e['N'].value()}
            if method == 'edge':
                fields.update(patch=e['patch'].text().strip(),
                              featureAngle=_numText(e['fa'].text()))
            else:
                fields['points'] = e['pts'].text().strip()
        elif kind == 'boundary':
            chosen = self._checkedPatches()
            if not chosen:
                raise FormError('Tick at least one patch.')
            fields = {'boundaries': chosen}
        else:   # isoClip
            fields = {'minValue': _numText(e['lo'].text()), 'maxValue': _numText(e['hi'].text())}
            fields.update(self._fieldFields())
        return dataclasses.replace(self._scaffold, name=name, **fields)

    def _fieldFields(self) -> dict:
        out = {}
        field = self._edits['field'].currentData()
        comp = self._edits['comp'].currentData()
        if field is not None:
            out['field'] = field
        if comp is not None:
            out['fieldComponent'] = comp
        return out


# FF-0765: Surface editor > Advanced... opens the scaffold dialog modeless,
# the way the classic route does (ResultsWorkspacePage._showModeless): its
# "Pick from 3D view" buttons need the main window, which a window-modal
# dialog.open() blocked.  The editor keeps the dialog (self._advanced), so it
# is not deleted on close.
def _showAdvanced(editor, dialog) -> None:
    from PySide6.QtCore import Qt
    dialog.setWindowModality(Qt.WindowModality.NonModal)
    dialog.setModal(False)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


# --------------------------------------------------------------------------- #
# P3 G-19: the count boxes (samples, resolution, sampling, surfaces) are
# QSpinBoxes that drop a refused keystroke and fix up an empty or out-of-range
# entry on leaving without a word.  Each now shows its range (red frame +
# tooltip while the entry is not a whole number in range, and a tooltip on a
# refused keystroke or on leaving a bad entry).  Appended so no register-cited
# line moves.
# --------------------------------------------------------------------------- #
_buildNoNumberChecks = SurfaceEditor._build


def _buildWithNumberChecks(self, kind: str):
    _buildNoNumberChecks(self, kind)
    from foamflow.view.widgets.inline_number_check import installNumberCheck
    for widget in self._edits.values():
        if isinstance(widget, QSpinBox):
            lo, hi = widget.minimum(), widget.maximum()
            message = self.tr('Enter a whole number from {0} to {1}.').format(lo, f'{hi:,}')
            installNumberCheck(widget, message, int, lo, False, hi)
            _countErrorLine(self, widget, message)  # R6 SURF-06: say it in the editor, not only in a tooltip


def _countErrorLine(editor, spin, message: str):
    """Put the rule in the editor's error line when a count box is left with (or
    refuses) a bad entry, and clear it when the next entry is good (R6 SURF-06).
    ``textEdited`` is the user's typing only, so the spin box's own fix-up
    (which reverts the text) cannot hide the entry that was refused."""
    from foamflow.view.widgets.inline_number_check import numberProblem
    edit = spin.lineEdit()
    lo, hi = spin.minimum(), spin.maximum()
    state = {'typed': None, 'refused': False}

    def typed(text):
        state['typed'] = text

    def refused():
        state['refused'] = True
        editor._setError(message)

    def finished():
        text, dropped = state['typed'], state['refused']
        state['typed'], state['refused'] = None, False
        if text is None:
            return
        if dropped or numberProblem(text, int, lo, False, hi):
            editor._setError(message)
        elif editor.errorText() == message:
            editor._setError('')

    edit.textEdited.connect(typed)
    edit.inputRejected.connect(refused)
    spin.editingFinished.connect(finished)


SurfaceEditor._build = _buildWithNumberChecks


# --------------------------------------------------------------------------- #
# P4 surf: the derived kinds (parallel planes, cylinder / cone, threshold /
# slice / merge of saved surfaces, wall offset, wall-adjacent cells,
# streamlines, voxel resample), the size readout, the export and "Plot along
# it" for traced lines (surface_editor_derived).  Appended so no
# register-cited line moves.
# --------------------------------------------------------------------------- #
from . import surface_editor_derived as _derived  # noqa: E402

import sys as _sys  # noqa: E402

# S6A (S6-2): Save, Duplicate, Delete, the function object and the kept inputs go
# through the command layer (foamflow/commands/results_pages/surfaces.py).
from foamflow.commands import CommandError  # noqa: E402


def _command(op_id, params, raw=False):
    from foamflow.commands import session
    return session().call(op_id, params, raw=raw)


async def _commandAsync(op_id, params):
    from foamflow.commands import session
    return await session().call_async(op_id, params)



_derived.install(_sys.modules[__name__])


# --------------------------------------------------------------------------- #
# S6Bc: the eye and Export... of every kind through results.surfaces.editor.*
# (foamflow/commands/results_pages/surface_editor_ops.py). The editor's own
# slots run the operation when this editor is the attached provider and a
# project is open; otherwise (an editor built alone by a test, a second
# editor) the kept bodies run as before. Appended so no register-cited line
# moves.
# --------------------------------------------------------------------------- #
def _s6bcStored(editor) -> bool:
    return editor._scaffold is not None and not editor._isNew \
        and ScaffoldsDB().findScaffold(editor._scaffold.uuid) is not None


class SurfaceEditorCommandHost:
    """The provider of results.surfaces.editor.* (one per editor; the last
    built is attached as ``surface_editor``)."""

    def __init__(self, editor):
        self._ed = editor

    def alive(self) -> bool:
        try:
            import shiboken6
            return shiboken6.isValid(self._ed)
        except Exception:  # noqa: BLE001 - not a Qt object: alive while referenced
            return True

    def owns(self, obj) -> bool:
        return obj is self._ed

    def editorState(self) -> dict:
        ed = self._ed
        stored = _s6bcStored(ed)
        ws = ed._workspace()
        shown = None
        if stored and ws is not None:
            try:
                shown = bool(ws.visibilityModel().isVisible(ed._surfaceRef()))
            except Exception:  # noqa: BLE001 - as _refreshChrome: no visibility state
                logger.debug('editorState: no visibility state', exc_info=True)
        return {'kind': ed._kind, 'name': ed._name.text(), 'saved': stored,
                'eye': {'enabled': bool(ed._eye.isEnabled()), 'shown': shown},
                'export': {'format': ed.exportFormat(), 'all_times': bool(ed._exportAll.isChecked()),
                           'status': ed._exportStatus.text()}}

    def eyeSet(self, shown) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        ed = self._ed
        if not _s6bcStored(ed):
            raise PreconditionFailed('the surface is not saved yet: the eye shows saved surfaces',
                                     reason='not_saved')
        if ed._workspace() is None:
            raise PreconditionFailed('the editor is not in the Results workspace', reason='no_workspace')
        on = bool(shown)
        ed._eye.blockSignals(True)
        try:
            ed._eye.setChecked(on)
        finally:
            ed._eye.blockSignals(False)
        SurfaceEditor._eyeToggledLocal(ed, on)
        return {'shown': on}

    async def export(self, path) -> dict:
        from foamflow.commands.errors import ExecutionFailed
        ed = self._ed
        written = await SurfaceEditor.exportAsyncLocal(ed, path)
        status = ed._exportStatus.text()
        if not written:
            raise ExecutionFailed(status or 'nothing was written')
        return {'written': [str(p) for p in written], 'status': status}


def _s6bcRouted(editor) -> bool:
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    prov = host.attached('surface_editor')
    return prov is not None and prov.owns(editor) and coredb.loaded()


def _eyeToggledCommand(self, on):
    if not _s6bcRouted(self):
        return SurfaceEditor._eyeToggledLocal(self, on)
    try:
        _command('results.surfaces.editor.eye.set', {'shown': bool(on)})
    except CommandError as exc:
        logger.debug('results.surfaces.editor.eye.set refused: %s', exc)
    return None


async def _exportAsyncCommand(self, path=None, mesh=None, times=None):
    if mesh is not None or times is not None or not _s6bcRouted(self):
        return await SurfaceEditor.exportAsyncLocal(self, path, mesh=mesh, times=times)
    if path is None:            # the file dialog stays in the window: the path is the operation's value
        from foamflow.base.render import surface_export as sx
        try:
            draft = self._draft()
        except FormError as exc:
            self._exportStatus.setText(str(exc))
            return []
        _label, pattern, ext = sx.FORMATS[self.exportFormat()]
        path, _ = QFileDialog.getSaveFileName(self, self.tr('Export surface'), f'{draft.name}{ext}',
                                              self.tr(pattern))
        if not path:
            return []
    from pathlib import Path
    try:
        res = await _commandAsync('results.surfaces.editor.export', {'path': str(path)})
    except CommandError as exc:
        if getattr(exc, 'code', '') != 'execution_failed':     # the export's own status line is shown
            self._exportStatus.setText(str(exc))
        return []
    return [Path(p) for p in res['written']]


_SurfaceEditorInitNoS6bc = SurfaceEditor.__init__


def _surfaceEditorInitS6bc(self, *args, **kwargs):
    _SurfaceEditorInitNoS6bc(self, *args, **kwargs)
    from foamflow.commands.shell import host
    self._s6bcHost = SurfaceEditorCommandHost(self)
    host.attach('surface_editor', self._s6bcHost)


for _name, _fn in (('_eyeToggled', _eyeToggledCommand), ('exportAsync', _exportAsyncCommand)):
    setattr(SurfaceEditor, _name + 'Local', getattr(SurfaceEditor, _name))
    _fn.__name__ = _name
    _fn.__qualname__ = 'SurfaceEditor.' + _name
    _fn.__wrapped__ = getattr(SurfaceEditor, _name + 'Local')
    setattr(SurfaceEditor, _name, _fn)
_surfaceEditorInitS6bc.__name__ = '__init__'
_surfaceEditorInitS6bc.__qualname__ = 'SurfaceEditor.__init__'
_surfaceEditorInitS6bc.__wrapped__ = _SurfaceEditorInitNoS6bc
SurfaceEditor.__init__ = _surfaceEditorInitS6bc
del _name, _fn


# GW.6 lane E (widget audit 2026-12-07, results_ws/22..42): the shared surface frame
# (one While editing row, Values and export, the closed run-time section, one-line Used by)
# and the per-kind labels.  Appended, not moved (FF-H712).
from . import surface_editor_frame as _gw6Frame  # noqa: E402

_gw6Frame.install(_sys.modules[__name__])


# ==== R11.14 win tail block: "Snap to cell centre" answers on the first Apply ======================
# Appended, not moved (FF-H712).  Server mode: the nearest cell centre is asked for and awaited before
# the form is read, so the first Apply stores the snapped point (no "apply again").
async def _prepareSnap(self):
    try:
        if self._kind != 'point' or self.method() == 'face':
            return
        snap = self._edits.get('snap')
        if snap is None or snap.currentData() != 'cell':
            return
        point = self._vec('pt', 'Point')
        await geo.prepareNearestCellCentre(point, geo.internalMesh())
    except (FormError, geo.GeometryError, LookupError):
        return      # the form reports it as before
    except Exception:   # noqa: BLE001 - the form's own path reports a failure
        logger.debug('surface editor: snap prepare failed', exc_info=True)


_saveAsyncNoSnapPrepare = SurfaceEditor.saveAsync


async def _saveAsyncPreparingSnap(self):
    await self._prepareSnap()
    return await _saveAsyncNoSnapPrepare(self)


_saveAsyncPreparingSnap.__name__ = 'saveAsync'
_saveAsyncPreparingSnap.__qualname__ = 'SurfaceEditor.saveAsync'
_saveAsyncPreparingSnap.__wrapped__ = _saveAsyncNoSnapPrepare
SurfaceEditor._prepareSnap = _prepareSnap
SurfaceEditor.saveAsync = _saveAsyncPreparingSnap
# ==== end of the R11.14 win tail block ==============================================================


# R11.26: the box follows its plane, start values from the case, Compute without a graphic (surface_editor_start).
from . import surface_editor_start as _start  # noqa: E402

_start.install(_sys.modules[__name__], _derived)

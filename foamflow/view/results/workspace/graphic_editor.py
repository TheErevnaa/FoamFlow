#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Inline graphics editor (WP-25, M3; per-tab split by WP-C of the Results overhaul).

One editor tab per mockup tab (``GT``), each a form in the mockup's field
order (``gspec`` / ``COLSPEC`` / ``DISPSPEC`` / ``FILTSPEC``,
``foamflow-layout.html`` M:1492-1644).

Every row drives the real backend:

=========================  ===============================================
row source                 written by / read by
=========================  ===============================================
re-housed panel widget     the panel's OWN save path (``GraphicDialog``
                           Update, ``ColormapDialog`` OK, ``VectorsPanel`` /
                           ``PathlinesPanel`` / ``FiltersPanel.applyToItem``,
                           ``ParticlesPanel`` options + ``applyParticleOptions``)
new row, item field        ``DisplayItem`` attribute (opacity, solidColor,
                           color, edges/faces, frontFaceCulling,
                           maxNumberOfSamplePoints, integrate fwd/back)
new row, item property     the ``DisplayItem.properties`` key DisplayControl
                           reads (``contour.levels``, ``stream.linePattern``,
                           ``stream.arrows``, ``stream.arrowSpacing``)
new row, graphic option    ``Graphic.renderOptions`` key the view reads
                           (``viewports.matrix``)
=========================  ===============================================

then ``Graphic.notifyReportUpdated`` (persist + rebuild every DisplayControl
pipeline) exactly as the workspace does after the dialog is accepted.
Options the mockup lists that have NO backend in the product are left out
(rule 2 of the overhaul brief); the final WP-C report names them.

"Advanced Settings..." opens the original ``GraphicDialog`` (R2).
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QSpinBox, QTabWidget,
                               QVBoxLayout, QWidget)

from foamflow.base.constants import FieldType
from foamflow.base.graphic import props_xml as P
from foamflow.base.graphic import stream_scale
from foamflow.view.results.graphics.colormap_dialog import ColormapDialog
from foamflow.view.results.graphics.filters_panel import FiltersPanel
from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos
from foamflow.view.widgets.layout_items import widgetAt
from foamflow.view.results.graphics.graphic_dialog import GraphicDialog
from foamflow.view.results.graphics.pathlines_panel import PathlinesPanel
from foamflow.view.results.graphics.vectors_panel import VectorsPanel

from foamflow.view.results.graphics import colormap_legend_presets as _legend_presets
from foamflow.view.results.graphics import colormap_range_modes as _range_modes

from .graphic_editor_forms import (ColorButton, EditorForm, combo, container,
                                   relabel, setComboData, vecText)
from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)

# The kind tables moved to the Qt-free foamflow.base.graphic.graphic_kind
# (Wave 4 GFX, S-MOVE); re-exported here.
from foamflow.base.graphic import graphic_kind as _gk  # noqa: E402
from foamflow.base.graphic import validation as _gv  # noqa: E402
from foamflow.view.results.workspace import display_tab_extras as _dte  # noqa: E402  P4 gfxa
from foamflow.base.graphic.graphic_kind import (  # noqa: E402,F401
    CUSTOM_KINDS, GRAPHIC_TABS, KIND_LABELS)
_KIND_ALIASES = _gk.KIND_ALIASES

# COLSPEC "Scheme": the ten maps (mockup order CMORD, except the rainbow, listed last as
# legacy like every other colour-map list since GH S16), as the product's schemes.
COLOUR_SCHEMES = (
    ('CoolToWarm', 'Cool to Warm'), ('Gray', 'Gray'), ('Inferno', 'Inferno'), ('Jet', 'Jet'),
    ('Plasma', 'Plasma'), ('RainbowBlendedWhite', 'Rainbow Blended White'), ('Reds', 'Reds'),
    ('Turbo', 'Turbo'), ('Viridis', 'Viridis'),
    ('BlueToRedRainbow', 'Blue to Red Rainbow (legacy)'))
# Legend "Position" presets -> (x, y) of the legend's lower-left corner (view fraction).
LEGEND_POSITIONS = {'right': (0.88, 0.15), 'left': (0.02, 0.15),
                    'top': (0.35, 0.88), 'bottom': (0.35, 0.03)}
# Levels "Mode" -> the FiltersPanel contour mode the DisplayControl reads.
LEVEL_MODES = (('filled', 'Filled', ''), ('lines', 'Lines', 'lines'),
               ('banded', 'Banded', 'banded'), ('fl', 'Filled + lines', 'both'))
# Mesh display "Colour" -> item colour ('theme' = the mesh-display default).
MESH_COLOURS = {'theme': '#d8dde3', 'black': '#000000', 'white': '#ffffff'}
# Mesh "Quality" colouring (mockup MQC) -> the cell field checkMesh -writeFields writes.
MESH_QUALITY_COLOURING = (
    ('none', 'None', None), ('nonOrth', 'Non-orthogonality [°]', 'nonOrthoAngle'),
    ('skew', 'Skewness', 'skewness'), ('ar', 'Aspect ratio', 'aspectRatio'),
    ('vol', 'Cell volume [m³]', 'cellVolume'),     # FA-A47-3: a mesh_quality_fields.FIELDS name
    ('det', 'Cell determinant', 'cellDeterminant'))


def tabLayout(kind: str) -> list[tuple[str, str]]:
    """[(editor tab title, builder key)] for ``kind``: one tab per mockup tab."""
    kind = _KIND_ALIASES.get(kind, kind)
    return [(t, t) for t in GRAPHIC_TABS.get(kind, GRAPHIC_TABS['custom'])]


def _embed(dialog: QDialog) -> QDialog:
    """Turn a dialog into an ordinary child widget (no window frame)."""
    dialog.setWindowFlags(Qt.WindowType.Widget)
    dialog.setModal(False)
    return dialog


def _hide(widget) -> None:
    if widget is not None:
        widget.setVisible(False)


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setWidget(widget)
    return area


def _keep(store: dict, key: str, value: str, default: str) -> None:
    """Write ``key`` unless it is absent and ``value`` is the default, so an
    untouched row leaves a saved graphic byte-identical to the dialog path."""
    if key in store or value != default:
        store[key] = value


def _text(widget, text):
    if widget is not None:
        widget.setText(widget.tr(text))
    return widget


class GraphicEditor(QWidget):
    """Inline editor for one graphic.  ``load(ref)`` then ``save()``."""

    saved = Signal(object)      # the Graphic that was saved
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.graphicEditor')
        self._workspace = parent
        self._graphic = None
        self._ref = None
        self._kind = ''
        self._customKind = ''
        self._times: list[str] = ['0']
        self._item = None
        self._saving = False
        self._saveTask = None
        self._advanced = None
        self._panels: dict[str, QWidget] = {}
        self._forms: dict[str, EditorForm] = {}
        self._pre: list = []          # before the panels' save paths (adjust their widgets)
        self._apply: list = []        # after them (write the model fields they do not own)
        self._post: list = []         # after notifyReportUpdated (live-only effects)
        self._checks: list = []       # validation of the new rows
        self._custom = None           # graphic_custom.Definition for kind 'custom'
        self._seedHandles = None      # GH R4S: pathline seed drag handles
        # GH R4T T9: creating a graphic (loadNew); the panels edit a draft item
        self._creating = False
        self._createdSaved = False
        self._prepareItem = None
        self._draft = None
        self._draftBaseline = None
        self._particlesBaseline = None
        self.cancelled.connect(self._closeSeedHandles)
        self.cancelled.connect(self.discardDraft)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        head = QHBoxLayout()
        self._nameHost = QHBoxLayout()
        head.addLayout(self._nameHost)
        self._title = QLabel(self)
        self._title.setObjectName('results.graphicEditor.title')
        head.addWidget(self._title, 1)
        self._itemCombo = QComboBox(self)
        self._itemCombo.setObjectName('results.graphicEditor.item')
        self._itemCombo.currentIndexChanged.connect(self._itemChanged)
        head.addWidget(self._itemCombo)
        outer.addLayout(head)

        self._tabs = QTabWidget(self)
        self._tabs.setObjectName('results.graphicEditor.tabs')
        outer.addWidget(self._tabs, 1)

        self._message = QLabel(self)
        self._message.setObjectName('results.graphicEditor.message')
        self._message.setWordWrap(True)
        outer.addWidget(self._message)

        foot = QHBoxLayout(); outer.addLayout(foot)
        self._advancedButton = QPushButton(self.tr('Advanced Settings...'), self)
        self._advancedButton.setObjectName('results.graphicEditor.advanced')
        self._advancedButton.clicked.connect(self.openAdvanced)
        foot.addWidget(self._advancedButton)
        foot.addStretch(1)
        self._cancelButton = QPushButton(self.tr('Cancel'), self)
        self._cancelButton.setObjectName('results.graphicEditor.cancel')
        self._cancelButton.clicked.connect(self.cancelled.emit)
        foot.addWidget(self._cancelButton)
        self._saveButton = QPushButton(self.tr('Save'), self)
        self._saveButton.setObjectName('results.graphicEditor.save')
        self._saveButton.clicked.connect(lambda: self.save())
        foot.addWidget(self._saveButton)
        # 'foot' joined its layout above, while still empty (layout_items.py)
        from .property_tools import installPropertyTools
        installPropertyTools(self)   # P4 VIEW-32/33/23: search, collapse, advanced, undo, reset

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    def load(self, ref, times=None, kind=None, customKind=None) -> None:
        """Bind the editor to ``ref`` (a Graphic, or a ResultsObjectRef).

        ``kind`` overrides the kind read from ``ref``; ``customKind`` (one of
        ``CUSTOM_KINDS``) selects the Definition of a custom graphic."""
        graphic = self._resolveGraphic(ref)
        self._graphic = graphic
        self._ref = ref
        self._kind = _KIND_ALIASES.get(kind, kind) if kind else self._kindOf(ref, graphic)
        options = getattr(graphic, 'renderOptions', {}) if graphic is not None else {}
        self._customKind = (customKind or options.get('custom.kind', '')) \
            if self._kind == 'custom' else ''
        self._times = list(times or self._defaultTimes() or ['0'])
        self._message.setText('')
        label = KIND_LABELS.get(self._kind, '')
        if self._kind == 'custom' and self._customKind in CUSTOM_KINDS:
            label = CUSTOM_KINDS[self._customKind]
        self._title.setText(self.tr(label))

        self._itemCombo.blockSignals(True)
        self._itemCombo.clear()
        items = list(getattr(graphic, 'displayItems', {}).values()) if graphic is not None else []
        for it in items:
            try:
                text = it.name
            except Exception:
                text = str(getattr(it, 'scaffoldUuid', ''))
            self._itemCombo.addItem(text, it)
        self._itemCombo.setVisible(len(items) > 1)
        self._itemCombo.blockSignals(False)
        self._item = items[0] if items else None
        self._draft = self._draftBaseline = None
        if self._creating and self._item is None and self._kind in self._DRAFT_KINDS:
            self._item = self._newDraftItem()
        self._build()

    #: GH R4T T9: kinds drawn on surfaces; while one is created its tabs edit a draft item
    _DRAFT_KINDS = ('contour', 'vectors', 'pathlines')

    def loadNew(self, graphic, times=None, kind=None, prepareItem=None, customKind=None) -> None:
        """GH R4T T9: open the editor on a graphic being created.

        ``graphic`` is new and not yet in the project.  The tabs are the
        Edit tabs of ``kind``.  Until Save, the tabs edit a draft display
        item.  Save adds the surfaces picked on the Data or Seeds tab through
        the graphic dialog's own Update (the cancellable build) and gives
        every added item the draft's edits.  ``prepareItem(item)`` sets a new
        item up the way the New entry does; it runs on the draft and on each
        added item, before the edits are copied.  The caller adds the graphic
        to the project on ``saved``; Cancel leaves nothing stored."""
        self._creating = True
        self._createdSaved = False
        self._prepareItem = prepareItem
        if prepareItem is not None:     # a surface the caller put in already
            for item in list(getattr(graphic, 'displayItems', {}).values()):
                prepareItem(item)
        self.load(graphic, times, kind=kind, customKind=customKind)

    def creating(self) -> bool:
        return self._creating

    def kind(self) -> str:
        return self._kind

    def customKind(self) -> str:
        return self._customKind

    def graphic(self):
        return self._graphic

    def tabTitles(self) -> list[str]:
        return [self._tabs.tabText(i) for i in range(self._tabs.count())]

    def form(self, title: str):
        return self._forms.get(title)

    def colourDialog(self):
        return self._panels.get('colour')

    def dataDialog(self):
        return self._panels.get('graphic')

    def filtersPanel(self):
        return self._panels.get('filters')

    def panel(self, key: str):
        return self._panels.get(key)

    def customDefinition(self):
        return self._custom

    def save(self):
        """Run every bound panel's own save path, write the new rows, then
        notify the graphic.

        Returns the scheduled task (await it in tests); ``saved`` fires only
        when every stage accepted.  A stage that refuses (validation message)
        stops the sequence and leaves the editor as it was.
        """
        if self._graphic is None or self._saving:
            return self._saveTask
        self._saving = True
        self._saveButton.setEnabled(False)
        self._saveTask = _busyUntilDone(asyncio.ensure_future(self._saveAsync()))   # G-14
        return self._saveTask

    def openAdvanced(self):
        """R2: open the ORIGINAL dialog for the loaded graphic."""
        if self._graphic is None or self._creating:   # GH R4T T9: not while creating
            return None
        dialog = GraphicDialog(self, self._graphic, list(self._times))
        dialog.accepted.connect(self._advancedAccepted)
        self._advanced = dialog
        dialog.setModal(False)
        dialog.show()
        return dialog

    # ------------------------------------------------------------------ #
    # building
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        self._closeSeedHandles()
        for panel in self._panels.values():
            panel.setParent(None)
            panel.deleteLater()
        self._panels = {}
        self._forms = {}
        self._pre, self._apply, self._post, self._checks = [], [], [], []
        self._custom = None
        # GH RS: the streamline unit widgets belong to the tabs being rebuilt
        self._streamUnits = self._streamIntegrationForm = self._streamWidthRow = None
        while self._nameHost.count():
            w = self._nameHost.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
        while self._tabs.count():
            w = self._tabs.widget(0)
            self._tabs.removeTab(0)
            w.setParent(None); w.deleteLater()  # C2F3 G1: detach now, else _dedupeObjectNames renames the live control <name>~2
        if self._graphic is None:
            return

        graphic = self._graphic
        kind = self._kind
        panels: dict[str, QWidget] = {}
        problems: list[str] = []

        def make(key, factory):
            try:
                panels[key] = factory()
            except Exception as exc:    # keep the other tabs usable
                logger.exception('graphic editor: could not build %s panel', key)
                problems.append(f'{key}: {exc}')

        make('graphic', lambda: _embed(GraphicDialog(self, graphic, list(self._times))))
        if self._creating and 'graphic' in panels:
            panels['graphic'].creating = True   # GH RT T2: Save with no surface is refused
        make('colour', lambda: _embed(ColormapDialog(self, graphic)))
        if self._item is not None:
            if kind == 'vectors':
                make('vectors', lambda: _embed(VectorsPanel(self, self._item)))
            if kind == 'pathlines':
                make('pathlines', lambda: _embed(PathlinesPanel(self, self._item,
                                                                bounds=self._modelBounds(),
                                                                graphic=self._graphic)))
            make('filters', lambda: _embed(FiltersPanel(self, self._item)))
        if kind == 'dpm':
            from foamflow.view.results.graphics.particles_panel import ParticlesPanel
            make('particles', lambda: _embed(ParticlesPanel(self, graphic, self._sceneManager())))

        self._stripButtons(panels)
        for panel in panels.values():
            panel.setVisible(False)
        self._panels = panels

        data = panels.get('graphic')
        if data is not None:
            self._nameHost.addWidget(data._ui.name)
            data._ui.name.setObjectName('name')
            data._ui.name.setVisible(True)

        for title, key in tabLayout(kind):
            form = EditorForm(key.lower(), self)
            self._forms[title] = form
            try:
                self._builderFor(kind, key)(form)
            except Exception as exc:
                logger.exception('graphic editor: could not build tab %s', title)
                problems.append(f'{title}: {exc}')
            form.changed.connect(self._refreshForms)
            fitFormsAndCombos(form)      # PKG-01: a row too long for 420 px wraps, combos shrink
            self._tabs.addTab(_scroll(form), self.tr(title))
        self._refreshForms()
        self._dedupeObjectNames()
        self._advancedButton.setVisible(not self._creating)
        if self._creating:
            self._takeCreateBaseline()
        if problems:
            self._message.setText(self.tr('Some panels could not be opened: ') + '; '.join(problems))

    #: the panel whose widgets keep their bare objectName when two collide
    _NAME_OWNER_ORDER = ('graphic', 'colour', 'vectors', 'pathlines', 'filters', 'particles')

    def _dedupeObjectNames(self) -> None:
        """W4-GFX: one objectName, one control.  The embedded dialogs share
        names (GraphicDialog + ColormapDialog both have ``select``/``cancel``;
        the oil Definition and GraphicDialog both have ``maxSteps``).  The
        first owner in ``_NAME_OWNER_ORDER`` keeps the bare name; every other
        holder becomes ``results.graphicEditor.<panel-or-tab>.<name>``."""
        from PySide6.QtGui import QAction
        holders: dict[str, list] = {}
        for obj in self.findChildren(QWidget) + self.findChildren(QAction):
            name = obj.objectName()
            if name and not name.startswith('qt_'):
                holders.setdefault(name, []).append(obj)

        owned: dict[int, str] = {}
        for key, panel in self._panels.items():
            # the panel's own widgets, also once re-housed into a tab form
            ui = getattr(panel, '_ui', None)
            members = list(vars(ui).values()) if hasattr(ui, '__dict__') else []
            members += list(vars(panel).values())
            members += panel.findChildren(QWidget) + panel.findChildren(QAction)
            for member in members:
                if isinstance(member, (QWidget, QAction)):
                    owned.setdefault(id(member), key)

        def ownerOf(obj):
            if id(obj) in owned:
                return owned[id(obj)]
            for form in self._forms.values():
                if isinstance(obj, QWidget) and form.isAncestorOf(obj):
                    return form.objectName().split('.')[-1].lower()
            return 'editor'

        def rank(obj):
            owner = ownerOf(obj)
            order = self._NAME_OWNER_ORDER
            return (order.index(owner) if owner in order else len(order)), owner

        used = set(holders)
        for name, objs in holders.items():
            if len(objs) < 2:
                continue
            for n, obj in enumerate(sorted(objs, key=rank)[1:], start=2):
                if name.startswith('results.'):
                    new = f'{name}~{n}'
                else:
                    new = f'results.graphicEditor.{rank(obj)[1]}.{name}'
                k = n
                while new in used:
                    new = f'{new.rsplit("~", 1)[0]}~{k}'
                    k += 1
                used.add(new)
                obj.setObjectName(new)

    def _builderFor(self, kind, tab):
        name = {
            ('contour', 'Data'): '_tabContourData', ('contour', 'Levels'): '_tabLevels',
            ('vectors', 'Data'): '_tabVectorsData', ('vectors', 'Glyphs'): '_tabGlyphs',
            ('vectors', 'Sampling'): '_tabSampling', ('vectors', 'Colour'): '_tabVectorsColour',
            ('pathlines', 'Seeds'): '_tabSeeds', ('pathlines', 'Integration'): '_tabIntegration',
            ('pathlines', 'Style'): '_tabStyle', ('pathlines', 'Colour'): '_tabPathlinesColour',
            ('pathlines', 'Pulse'): '_tabPulse',
            ('dpm', 'Cloud'): '_tabCloud', ('dpm', 'Particles'): '_tabParticles',
            ('dpm', 'Tracks'): '_tabTracks', ('dpm', 'Colour'): '_tabDpmColour',
            ('dpm', 'Filter'): '_tabDpmFilter',
            ('mesh', 'Display'): '_tabMeshDisplay', ('mesh', 'Quality'): '_tabQuality',
            ('custom', 'Definition'): '_tabDefinition',
        }.get((kind, tab)) or {'Colour': '_tabColour', 'Display': '_tabDisplay',
                               'Filters': '_tabFilters'}.get(tab, '_tabEmpty')
        return getattr(self, name)

    def _refreshForms(self) -> None:
        for form in self._forms.values():
            form.refresh()

    @staticmethod
    def _stripButtons(panels: dict) -> None:
        colour = panels.get('colour')
        if colour is not None:
            _hide(getattr(colour._ui, 'widget_3', None))
        data = panels.get('graphic')
        if data is not None:
            for name in ('update', 'cancel'):
                _hide(getattr(data._ui, name, None))
        for key in ('vectors', 'pathlines', 'filters', 'particles'):
            panel = panels.get(key)
            if panel is None:
                continue
            layout = panel.layout()
            last = widgetAt(layout, layout.count() - 1) if layout and layout.count() else None
            if last is not None and type(last).__name__ == 'QDialogButtonBox':
                last.setVisible(False)       # the OK / Cancel button box

    def _note(self, form: EditorForm, text: str) -> None:
        form.info('', text)

    # -- shared accessors ----------------------------------------------------
    def _ui(self, key):
        panel = self._panels.get(key)
        return getattr(panel, '_ui', None) if panel is not None else None

    def _surfaces(self):
        gu = self._ui('graphic')
        if gu is None:
            return None
        return container(gu.scaffolds, _text(gu.select, 'Select...'), parent=self)

    def _timeBox(self):
        gu = self._ui('graphic')
        if gu is None:
            return None
        gu.groupBox.setTitle('')
        return gu.groupBox

    def _fieldIsVector(self) -> bool:
        gu = self._ui('graphic')
        field = gu.field.currentData() if gu is not None else None
        return getattr(field, 'type', None) == FieldType.VECTOR

    def _tabEmpty(self, form):
        self._note(form, self.tr('Nothing to set here.'))

    # ------------------------------------------------------------------ #
    # Data (contour, vectors)
    # ------------------------------------------------------------------ #
    def _tabContourData(self, f: EditorForm):
        gu, cu = self._ui('graphic'), self._ui('colour')
        if gu is not None:
            f.row('Field', gu.field)
            f.row('Component', gu.fieldComponent, when=self._fieldIsVector)
        f.row('On surfaces', self._surfaces())
        if cu is not None:
            values = combo('values', (('node', 'Node values (smooth)'),
                                      ('cell', 'Cell values (as computed)')),
                           'node' if cu.useNodeValues.isChecked() else 'cell', self)
            values.currentIndexChanged.connect(
                lambda *_: cu.useNodeValues.setChecked(values.currentData() == 'node'))
            f.row('Values', values)
        f.row('Time', self._timeBox())

    def _tabVectorsData(self, f: EditorForm):
        gu = self._ui('graphic')
        if gu is not None:
            f.row('Vectors of', gu.vectorField)
        f.row('On surfaces', self._surfaces())
        f.row('Time', self._timeBox())

    # ------------------------------------------------------------------ #
    # Levels (contour)
    # ------------------------------------------------------------------ #
    def _tabLevels(self, f: EditorForm):
        cu = self._ui('colour')
        fp = self._panels.get('filters')
        if cu is not None:
            f.row('Levels', cu.numberOfLevels)
        if fp is not None:
            current = fp._contourMode.currentData() or ''
            mode = combo('levelsMode', [(k, t) for k, t, _ in LEVEL_MODES],
                         next((k for k, _t, v in LEVEL_MODES if v == current), 'filled'), self)
            toFilters = {k: v for k, _t, v in LEVEL_MODES}
            fromFilters = {v: k for k, _t, v in LEVEL_MODES}
            mode.currentIndexChanged.connect(
                lambda *_: setComboData(fp._contourMode, toFilters[mode.currentData()]))
            fp._contourMode.currentIndexChanged.connect(
                lambda *_: setComboData(mode, fromFilters.get(fp._contourMode.currentData() or '',
                                                              'filled')))
            f.row('Mode', mode)
        if self._item is not None:
            props = self._item.properties
            stored = P.getStr(props, 'contour.levels', '')
            explicit = QCheckBox(self.tr('Type the level values'), self)
            explicit.setObjectName('results.graphicEditor.explicitLevels')
            explicit.setChecked(bool(stored))
            values = QLineEdit(stored or '0.2 0.4 0.6 0.8 1.0 1.2', self)
            values.setObjectName('results.graphicEditor.levelValues')
            f.row('Explicit levels', explicit)
            f.row('Values', values, when=explicit.isChecked)
            item = self._item

            def check(problems):
                problems.extend(self._problemText(
                    _gv.explicitLevelsProblems(explicit.isChecked(), values.text())))

            def write():
                item.properties['contour.levels'] = \
                    _gv.explicitLevelsValue(explicit.isChecked(), values.text())
            self._checks.append(check)
            self._apply.append(write)
            self._contourLineRows(f, item, fp)

    def _contourLineRows(self, f: EditorForm, item, fp) -> None:
        """Levels "Line width" / "Line colour" (mockup ``lw`` / ``lc``): the
        contour-line actor DisplayControl._styleContourLines draws."""
        props = item.properties
        hasLines = (lambda: (fp._contourMode.currentData() or '') in ('lines', 'both')) \
            if fp is not None else (lambda: True)
        width = QDoubleSpinBox(self, minimum=0.5, maximum=20.0, singleStep=0.5, decimals=1,
                               suffix=' px')
        width.setObjectName('results.graphicEditor.contourLineWidth')
        width.setValue(P.getFloat(props, 'contour.lineWidth', 1.5))
        colour = combo('contourLineColour', (('field', 'By value'), ('black', 'Black'),
                                             ('white', 'White')),
                       P.getStr(props, 'contour.lineColor', 'black'), self)
        f.row('Line width', width, when=hasLines)
        f.row('Line colour', colour, when=hasLines)

        def write():
            _keep(props, 'contour.lineWidth', f'{width.value():g}', '1.5')
            _keep(props, 'contour.lineColor', colour.currentData(), 'black')
        self._apply.append(write)

    # ------------------------------------------------------------------ #
    # Colour (COLSPEC)
    # ------------------------------------------------------------------ #
    def _tabColour(self, f: EditorForm, gate=None):
        c = self._panels.get('colour')
        if c is None:
            self._note(f, self.tr('This panel is not available.'))
            return
        cu = c._ui
        g = gate or (lambda: True)

        def when(extra=None):
            return (lambda: g() and extra()) if extra is not None else g

        from foamflow.base.graphic.color_scheme import ColormapScheme
        # UI-C-005: four groups - map and range, levels, out-of-range colours,
        # legend.  Rows only move; every widget keeps its name and wiring.  The
        # groups are the editor's section headings (click to collapse), so the
        # search box and "Show advanced" keep working on every row.
        f.section('Map and range', when=when())
        custom = QCheckBox(self.tr('Two colours of my own'), self)
        custom.setObjectName('results.graphicEditor.customScheme')
        custom.setChecked(cu.useCustomColorScheme.isChecked())

        def setCustom(on):
            if on:
                cu.useCustomColorScheme.setChecked(True)
            else:
                cu.usePresetColorScheme.setChecked(True)
        custom.toggled.connect(setCustom)
        schemes = [(getattr(ColormapScheme, name), text) for name, text in COLOUR_SCHEMES]
        scheme = combo('scheme', schemes, c._presetColorScheme, self)
        scheme.currentIndexChanged.connect(
            lambda *_: c._setPresetColorScheme(scheme.currentData()))
        cu.presetColorBar.setMinimumWidth(60)      # the preview bar gives way, the combo does not
        f.row('Scheme', [scheme, cu.presetColorBar], when=when(lambda: not custom.isChecked()))
        f.row('Custom', custom, when=when())
        f.row('Min · max colour', [cu.customMinColor, cu.customColorBar, cu.customMaxColor],
              when=when(custom.isChecked))
        f.row('Log scale', _text(c._logScale, 'Logarithmic'), when=when())

        options = self._graphic.renderOptions
        current = 'custom' if cu.useCustomRange.isChecked() else \
            'scaff' if cu.relevantScaffoldsOnly.isChecked() else \
            'global' if P.getStr(options, 'colormap.range', '') == 'global' else 'auto'
        # PKG-10: the words the legend pop-up and the colour-map dialog use
        rng = combo('range', tuple(_range_modes.modeLabels()), current, self)

        def writeRange():
            # 'global': display_control._applyAllTimesRange (all time directories)
            _keep(options, 'colormap.range',
                  'global' if rng.currentData() == 'global' else 'time', 'time')
        self._apply.append(writeRange)

        def setRange(*_):
            data = rng.currentData()
            cu.useCustomRange.setChecked(data == 'custom')
            if data != 'custom':
                cu.relevantScaffoldsOnly.setChecked(data == 'scaff')
        rng.currentIndexChanged.connect(setRange)

        def typedMinMax(*_):
            # PKG-10: typing Min or Max is a custom range, no need to pick it first
            if rng.currentData() != 'custom':
                rng.setCurrentIndex(rng.findData('custom'))
        for edit in (cu.customRangeMin, cu.customRangeMax):
            edit.textEdited.connect(typedMinMax)
        f.row('Range', rng, when=when())
        f.row('Min · max', [cu.customRangeMin, cu.customRangeMax], when=when())
        f.row('Now', [cu.rangeMin, cu.rangeMax, _text(cu.computeRange, 'Compute')], when=when())
        clip = _text(cu.clipToRange, 'Blank outside the range')
        clip.setToolTip(self.tr('Leave values outside the range blank'))
        f.row('Clip to range', clip, when=when())

        f.section('Levels', when=when())
        if self._kind != 'contour':
            f.row('Levels', cu.numberOfLevels, when=when())
        banded = _text(c._banded, 'Discrete bands')
        banded.setToolTip(self.tr('Discrete bands, not a smooth ramp'))
        f.row('Banded', banded, when=when())

        f.section('Out-of-range colours', when=when())
        f.row('Below range', [_text(c._useRangeColors, 'Own colour'), c._belowColor], when=when())
        f.row('Above range', [_text(c._useAboveRangeColor, 'Own colour'), c._aboveColor],
              when=when())

        f.section('Legend', when=when())
        self._legendShowRow(f, when())
        c._title.setPlaceholderText(self.tr('automatic: field [unit]'))
        f.row('Title', c._title, when=when())
        f.row('Labels', c._labelCount, when=when())
        f.row('Number format', c._labelFormatRow, when=when())
        relabel(c._orientation, {'vertical': 'Vertical', 'horizontal': 'Horizontal'})
        f.row('Orientation', c._orientation, when=when())
        # PKG-11: a preset sets orientation, place and size together; the numbers stay.
        here = _legend_presets.nearestPreset(c._legendX.value(), c._legendY.value(),
                                             c._legendW.value(), c._legendH.value())
        position = combo('legendPosition', tuple(
            (name, _legend_presets.PRESETS[name][0]) for name in _legend_presets.ORDER
        ) + (('free', 'Where I drag it'),), here or 'free', self)
        def place(*_):
            if _legend_presets.applyPreset(position.currentData(), c._orientation, c._legendX, c._legendY, c._legendW, c._legendH):
                c._autoPosition.setChecked(False)   # FF-0749: a chosen preset is a placement
        position.currentIndexChanged.connect(place)
        f.row('Auto position', _text(c._autoPosition, 'Automatic layout'), when=when())   # FF-0749
        f.row('Position', position, when=when())
        f.row('Place · x, y', [c._legendX, c._legendY], when=when())
        f.row('Width · height', [c._legendW, c._legendH], when=when())
        f.row('Presets', _text(c._importPreset, 'Import ParaView .json…'), when=when())

    def _legendShowRow(self, f: EditorForm, when) -> None:
        """Legend "Show" (renderOptions ``colormap.show``): the graphic's
        scalar bar, switched by display_control.applyLegendVisibility."""
        graphic = self._graphic
        show = QCheckBox(self.tr('Show the colour legend'), self)
        show.setObjectName('results.graphicEditor.legendShow')
        show.setChecked(P.getBool(graphic.renderOptions, 'colormap.show', True))
        f.row('Show', show, when=when)

        def write():
            _keep(graphic.renderOptions, 'colormap.show',
                  'true' if show.isChecked() else 'false', 'true')
            self._post.append(self._applyLegend)
        self._apply.append(write)

    def _applyLegend(self):
        from foamflow.view.results.graphics.display_control import applyLegendVisibility
        view = self._currentView()
        if view is None:
            return False
        changed = applyLegendVisibility(view, self._graphic)
        refresh = getattr(getattr(view, '_view', None), 'refresh', None)
        if changed and refresh is not None:
            refresh()
        return changed

    # ------------------------------------------------------------------ #
    # Display (DISPSPEC)
    # ------------------------------------------------------------------ #
    def _tabDisplay(self, f: EditorForm):
        item = self._item
        fp = self._panels.get('filters')
        if item is None:
            self._note(f, self.tr('No display item to edit.'))
            return
        f.section('Appearance')
        opacity = QSpinBox(self, minimum=0, maximum=100, suffix=' %')
        opacity.setObjectName('results.graphicEditor.opacity')
        opacity.setValue(int(round(float(item.opacity) * 100)))
        f.row('Opacity', opacity)
        mode = combo('colourMode', (('field', 'By field'), ('solid', 'Solid')),
                     'solid' if item.solidColor else 'field', self)
        f.row('Colour mode', mode)
        solid = self._itemColourButton()
        f.row('Solid colour', [solid, solid.hexField()], when=lambda: mode.currentData() == 'solid')
        current = _dte.currentMode(item) or ('Surface with Edges' if item.edges and item.faces else
                                             'Wireframe' if item.edges else 'Surface')
        display = combo('displayMode', [(t, t) for t in ('Surface', 'Wireframe',
                                                         'Surface with Edges') + _dte.MODES], current, self)
        f.row('Display mode', display)
        if fp is not None:
            f.row('Edge colour', [fp._edgeColor, fp._edgeColorHex], when=lambda: display.currentData() != 'Surface')
        cull = QCheckBox(self.tr('Cull front faces'), self)
        cull.setObjectName('results.graphicEditor.cull')
        cull.setChecked(bool(item.frontFaceCulling))
        f.row('Cull', cull)
        if fp is not None:
            f.section('Lighting')
            f.row('Ambient', fp._ambient)
            f.row('Diffuse', fp._diffuse)
            _dte.addLightingRows(f, fp)                                  # P4 GFX-31
        _dte.addRenderingRows(self, f, fp, display)                      # P4 gfxa
        f.section('Detail')
        if fp is not None:
            f.row('Level of detail', _text(fp._lodDisabled,
                                           'Full detail while rotating (disable LOD)'))
        samples = QSpinBox(self, minimum=1, maximum=10_000_000, singleStep=10)
        samples.setObjectName('results.graphicEditor.maxSamplingPoints')
        samples.setValue(int(item.maxNumberOfSamplePoints))
        f.row('Max sampling points', samples)
        data = self._panels.get('graphic')
        if self._kind == 'vectors' and data is not None:
            # one backend value (the mask's point budget): Sampling "Max vectors" is the same
            data._vectorNumMax.setValue(samples.value())
            data._vectorNumMaxBaseline = samples.value()   # GH RV V-P5: a change applies to all
            data._vectorNumMax.valueChanged.connect(
                lambda v: samples.value() != v and samples.setValue(v))
            samples.valueChanged.connect(
                lambda v: data._vectorNumMax.value() != v and data._vectorNumMax.setValue(v))
        if fp is not None and self._processorRowApplies():   # G-06: no array -> no dead box
            fp._processorColor.show()
            f.row('Processors', _text(fp._processorColor, 'Colour by processor (decomposition)'))

        f.section('Viewports')
        key = str(item.scaffoldUuid)
        flags = self._viewportFlags(key)
        boxes = []
        for i in range(4):
            box = QCheckBox(self.tr('Viewport {}').format(i + 1), self)
            box.setObjectName(f'results.graphicEditor.viewport{i + 1}')
            box.setChecked(flags[i])
            boxes.append(box)
        f.row('Shown in', boxes)
        add = QPushButton(self.tr('Add To Active Window'), self)
        add.setObjectName('results.graphicEditor.addToWindow')
        add.clicked.connect(self._addToActiveWindow)
        f.row('Window', add)

        graphic = self._graphic

        def write():
            item.opacity = opacity.value() / 100.0
            item.solidColor = mode.currentData() == 'solid'
            item.color = solid.color()
            text = display.currentData()
            item.edges = text in ('Wireframe', 'Surface with Edges')
            item.faces = _dte.writeMode(item, text) or text in ('Surface', 'Surface with Edges')
            item.maxNumberOfSamplePoints = samples.value()
            wanted = [b.isChecked() for b in boxes]
            if wanted != flags:
                matrix = self._viewportMatrix()
                matrix[key] = wanted
                graphic.renderOptions['viewports.matrix'] = json.dumps(matrix)
                self._post.append(self._applyViewports)
            if bool(item.frontFaceCulling) != cull.isChecked():
                item.frontFaceCulling = cull.isChecked()
                self._post.append(lambda: self._liveCull(item))
        self._apply.append(write)

    def _itemColourButton(self) -> ColorButton:
        """One colour swatch per editor for the item colour (Display "Solid
        colour", Vectors "Colour"): both rows edit ``DisplayItem.color``."""
        from shiboken6 import isValid
        # FA-RL5-1: a rebuild deletes the old swatches; linking to one aborted the tab
        self._colourButtons = buttons = [(o, b) for o, b in (getattr(self, '_colourButtons', None) or []) if isValid(b)]
        if not buttons or buttons[0][0] is not self._item:
            self._colourButtons = buttons = []
        button = ColorButton(f'solidColour{len(buttons)}', self._item.color, self)
        for _owner, other in buttons:
            other.colorChanged.connect(button.setColor)
            button.colorChanged.connect(other.setColor)
        buttons.append((self._item, button))
        return button

    def _viewportMatrix(self) -> dict:
        try:
            data = json.loads(self._graphic.renderOptions.get('viewports.matrix', '{}'))
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _viewportFlags(self, key) -> list[bool]:
        flags = list(self._viewportMatrix().get(key) or [True])
        return [bool(flags[i]) if i < len(flags) else False for i in range(4)]

    # ------------------------------------------------------------------ #
    # Filters (FILTSPEC)
    # ------------------------------------------------------------------ #
    def _tabFilters(self, f: EditorForm):
        fp = self._panels.get('filters')
        if fp is None:
            self._note(f, self.tr('Select a surface the graphic is drawn on.'))
            return
        f.section('Clip')
        relabel(fp._clipShape, {'': 'Off', 'plane': 'Plane', 'box': 'Box', 'sphere': 'Sphere'})
        shape = fp._clipShape.currentData
        f.row('Clip', fp._clipShape)
        f.row('Origin', fp._clipOrigin, when=lambda: shape() in ('plane', 'sphere'))
        f.row('Normal', fp._clipNormal, when=lambda: shape() == 'plane')
        bounds = P.getFloats({'b': fp._clipBounds.text()}, 'b', (0, 1, 0, 1, 0, 1))
        if len(bounds) != 6:
            bounds = (0, 1, 0, 1, 0, 1)
        bmin = QLineEdit(vecText(bounds[0::2]), self)
        bmin.setObjectName('results.graphicEditor.boundsMin')
        bmax = QLineEdit(vecText(bounds[1::2]), self)
        bmax.setObjectName('results.graphicEditor.boundsMax')
        from foamflow.view.widgets.xyz_boxes import limitPair, xyzBoxes; limitPair(xyzBoxes(bmin), xyzBoxes(bmax))  # noqa: E702
        f.row('Bounds min', bmin, when=lambda: shape() == 'box')
        f.row('Bounds max', bmax, when=lambda: shape() == 'box')
        f.row('Radius', fp._clipRadius, when=lambda: shape() == 'sphere')
        f.row('Options', [fp._clipInvert, fp._clipCrinkle, _text(fp._show3dWidget, '3D widget')],
              when=lambda: shape() not in ('', None))
        if getattr(fp, '_clipCap', None) is not None:   # P4 VIEW-16
            f.row('Cap', [fp._clipCap, fp._clipCapColour], when=lambda: shape() == 'plane')

        def boundsCheck(problems):
            lines, bounds = _gv.clipBoundsProblems(self.tr('Bounds min'), bmin.text(),
                                                   self.tr('Bounds max'), bmax.text())
            problems.extend(lines)
            if bounds is not None:
                fp._clipBounds.setText(vecText(bounds))
        self._checks.append(boundsCheck)

        f.section('Threshold')
        threshOn = QCheckBox(self.tr('Only cells with values in a range'), self)
        threshOn.setObjectName('results.graphicEditor.threshold')
        threshOn.setChecked(bool(fp._threshField.text().strip()))
        f.row('Threshold', threshOn)
        f.row('Field', fp._threshField, when=threshOn.isChecked)
        f.row('Min · max', [fp._threshMin, fp._threshMax], when=threshOn.isChecked)
        f.row('Distribution', fp._hist, when=threshOn.isChecked)
        self._threshOn = threshOn

        def threshCheck(problems):
            problems.extend(self._problemText(
                _gv.thresholdProblems(threshOn.isChecked(), fp._threshField.text())))
        self._checks.append(threshCheck)
        self._pre.append(lambda: threshOn.isChecked() or fp._threshField.setText(''))

        f.section('Warp')
        relabel(fp._warpMode, {'': 'Off', 'scalar': 'By scalar', 'vector': 'By vector'})
        f.row('Warp', fp._warpMode)
        f.row('Field', fp._warpField, when=lambda: bool(fp._warpMode.currentData()))
        f.row('Scale', fp._warpFactor, when=lambda: bool(fp._warpMode.currentData()))

        f.section('Contour lines')
        relabel(fp._contourMode, {'': 'Smooth', 'banded': 'Banded', 'lines': 'Lines',
                                  'both': 'Banded + lines'})
        f.row('Style', fp._contourMode)
        f.row('Bands', fp._contourBands, when=lambda: bool(fp._contourMode.currentData()))
        f.row('Labels', _text(fp._contourLabels, 'Inline value labels'),
              when=lambda: fp._contourMode.currentData() in ('lines', 'both'))

    # ------------------------------------------------------------------ #
    # Vectors: Glyphs / Sampling / Colour
    # ------------------------------------------------------------------ #
    def _tabGlyphs(self, f: EditorForm):
        vp, gu = self._panels.get('vectors'), self._ui('graphic')
        if vp is None:
            self._note(f, self.tr('Select a surface the graphic is drawn on.'))
            return
        f.row('Glyph', vp._style)
        if gu is not None:
            f.row('Scale factor', gu.scaleFactor)
            f.row('Fixed length', _text(gu.vectorFixedLength,
                                        'All the same length (direction only)'))
        if self._item is not None:
            scaleProps = self._item.properties
            scaleBy = combo('scaleBy', (('mag', 'Vector magnitude'), ('none', 'Nothing')),
                            P.getStr(scaleProps, 'vector.scaleBy', 'mag'), self)
            notFixed = (lambda: not gu.vectorFixedLength.isChecked()) if gu is not None \
                else (lambda: True)
            f.row('Scale by', scaleBy, when=notFixed)
            self._apply.append(lambda: _keep(scaleProps, 'vector.scaleBy',
                                             scaleBy.currentData(), 'mag'))
        if self._item is not None:
            from vtkmodules.vtkFiltersSources import vtkArrowSource
            props, arrow = self._item.properties, vtkArrowSource()
            tip = QDoubleSpinBox(self, minimum=0.0, maximum=1.0, singleStep=0.05, decimals=3)
            tip.setObjectName('results.graphicEditor.tipLength')
            tip.setToolTip(self.tr('tip length'))
            tip.setValue(P.getFloat(props, 'vector.tipLength', arrow.GetTipLength()))
            shaft = QDoubleSpinBox(self, minimum=0.0, maximum=0.5, singleStep=0.01, decimals=3)
            shaft.setObjectName('results.graphicEditor.shaftRadius')
            shaft.setToolTip(self.tr('shaft radius'))
            shaft.setValue(P.getFloat(props, 'vector.shaftRadius', arrow.GetShaftRadius()))
            f.row('Tip · shaft', [tip, shaft], when=lambda: vp._style.currentData() == 'arrow')

            def write():
                _keep(props, 'vector.tipLength', f'{tip.value():g}',
                      f'{arrow.GetTipLength():g}')
                _keep(props, 'vector.shaftRadius', f'{shaft.value():g}',
                      f'{arrow.GetShaftRadius():g}')
            self._apply.append(write)

    def _tabSampling(self, f: EditorForm):
        vp, data = self._panels.get('vectors'), self._panels.get('graphic')
        if vp is None:
            self._note(f, self.tr('Select a surface the graphic is drawn on.'))
            return
        if data is not None:
            f.row('Max vectors', data._vectorNumMax)
        if self._item is not None:
            drawn = QLabel(self._drawnArrowsText(self._item), self)   # GH RV V-P5
            drawn.setObjectName('results.graphicEditor.vectorsDrawn')
            f.row('Drawn', drawn)
            # the draw after a save ends later (maybe in the VTK worker): the
            # label follows the item's last draw while the tab exists
            from PySide6.QtCore import QTimer
            item, timer = self._item, QTimer(drawn)
            timer.setInterval(500)
            timer.timeout.connect(lambda: drawn.setText(self._drawnArrowsText(item)))
            timer.start()
        f.row('Sampling', vp._sampling)
        f.row('Every Nth', vp._stride, when=lambda: vp._sampling.currentData() == 'stride')
        # GH R4T (R4V B1, V-P10): the box of the volume grid (empty = model bounds)
        f.row('Box (min, max)', vp._volumeBox, when=lambda: vp._sampling.currentData() == 'volume')
        if self._item is not None:
            props = self._item.properties
            seed = QSpinBox(self, minimum=0, maximum=2_147_483_647)
            # 0: uniform keeps its fixed default sample; random draws a new one each time
            seed.setSpecialValueText(self.tr('Default'))
            seed.setToolTip(self.tr('Default: uniform keeps the same arrows; '
                                    'random draws new ones each time.'))
            seed.setObjectName('results.graphicEditor.randomSeed')
            seed.setValue(max(0, P.getInt(props, 'vector.randomSeed', 0)))
            f.row('Random seed', seed,
                  when=lambda: vp._sampling.currentData() in ('random', 'uniform'))

            def write():
                _keep(props, 'vector.randomSeed', str(seed.value()), '0')
            self._apply.append(write)
        f.row('Projection', _text(vp._inPlane, 'In-plane only (drop the normal part)'))
        f.row('', _text(vp._tangential, 'Tangential to the surface'))   # GH R4T (R4V B1, V-P11)
        f.row('Plane normal', vp._planeNormal, when=vp._inPlane.isChecked)

    def _drawnArrowsText(self, item) -> str:
        """GH RV V-P5: "N of M" arrows the last draw of ``item`` showed."""
        from foamflow.base.render.safe_mask import HARD_CAP
        sample = getattr(item, 'lastVectorSample', None)
        if not sample:
            return self.tr('Not drawn yet')
        drawn, requested = sample
        text = self.tr('{} of {}').format(f'{drawn:,}', f'{requested:,}')
        if requested > HARD_CAP:
            text += ' ' + self.tr('(limit {})').format(f'{HARD_CAP:,}')
        return text

    def _tabVectorsColour(self, f: EditorForm):
        vp, data = self._panels.get('vectors'), self._panels.get('graphic')
        if vp is None:
            self._note(f, self.tr('Select a surface the graphic is drawn on.'))
            return
        f.section('Colour by')
        options = [('', 'The vector field (magnitude)'), ('fixed', 'Fixed (one colour)')]
        from foamflow.view.results.graphics import vector_colour    # R5-GFX-05: only arrays drawn
        options += vector_colour.carried(self._scalarFieldOptions(data),
                                         getattr(self._item, 'dataSet', None))
        current = vp._colorField.text().strip()
        if current and current not in [d for d, _ in options]:
            options.append((current, current))
        colourBy = combo('vectorColourBy', options, current, self)
        colourBy.currentIndexChanged.connect(
            lambda *_: vp._colorField.setText(colourBy.currentData() or ''))
        f.row('Colour by', colourBy)
        isFixed = lambda: colourBy.currentData() == 'fixed'      # noqa: E731
        fixedColour = self._itemColourButton()
        f.row('Colour', [fixedColour, fixedColour.hexField()], when=isFixed)
        clamp = QCheckBox(self.tr('Clamp to a min · max'), self)
        clamp.setObjectName('results.graphicEditor.clamp')
        clamp.setChecked(vp._clampMax.value() > 0)
        f.row('Clamp', clamp, when=lambda: not isFixed())
        f.row('Min · max', [vp._clampMin, vp._clampMax],
              when=lambda: clamp.isChecked() and not isFixed())
        self._pre.append(lambda: clamp.isChecked() or vp._clampMax.setValue(0.0))
        self._tabColour(f, gate=lambda: not isFixed())

    @staticmethod
    def _scalarFieldOptions(data) -> list:
        if data is None:
            return []
        try:
            from foamflow.openfoam.solver_field import getSolverFieldName
        except Exception:
            return []
        out = []
        for field in getattr(data, '_fields', []):
            if getattr(field, 'type', None) == FieldType.VECTOR:
                continue
            try:
                out.append((getSolverFieldName(field), field.text))
            except Exception:
                continue
        return out

    # ------------------------------------------------------------------ #
    # Pathlines: Seeds / Integration / Style / Colour / Pulse
    # ------------------------------------------------------------------ #
    def _tabSeeds(self, f: EditorForm):
        pp = self._panels.get('pathlines')
        if pp is None:
            self._note(f, self.tr('Select a surface the graphic is drawn on.'))
            return
        relabel(pp._seedType, {'scaffold': 'Surface', 'point': 'Point', 'line': 'Line / rake',
                               'circle': 'Circle', 'planeGrid': 'Plane grid',
                               'sphereCloud': 'Sphere cloud'})
        seed = pp._seedType.currentData
        isSeed = lambda *kinds: (lambda: seed() in kinds)      # noqa: E731
        f.row('Seed type', pp._seedType)
        # GH R4T T9: a new graphic needs a surface whatever the seed type
        surfaces = self._surfaces()
        f.row('Release from', surfaces, when=None if self._creating else isSeed('scaffold'))
        f.row('Point', pp._p1, when=isSeed('point', 'circle', 'sphereCloud', 'line', 'planeGrid'))
        # GH RS (S-D9): only the rows the seed type reads (a plane grid has no
        # second point but a half size; a point seed is one seed)
        f.row('Point 2', pp._p2, when=isSeed('line'))
        f.row('Normal', pp._normal, when=isSeed('circle', 'planeGrid'))
        f.row('Radius', pp._radius, when=isSeed('circle', 'sphereCloud', 'planeGrid'))
        f.row('Seeds', pp._count, when=lambda: seed() not in ('planeGrid', 'point'))
        f.row('Grid', [pp._nx, pp._ny], when=isSeed('planeGrid'))
        f.row('From a rake', _text(pp._fromRake, 'From Rake…'), when=isSeed('line'))
        f.row('Show seeds', _text(pp._preview, 'Mark the seed points on the model'))
        f.info('Total', lambda: self.tr('{} pathlines').format(
            pp._nx.value() * pp._ny.value() if seed() == 'planeGrid'
            else 1 if seed() == 'point' else pp._count.value()))
        self._seedHandleRow(f, pp, seed)

        def labelPoint():
            f.setLabel(pp._p1, {'point': 'Point', 'circle': 'Centre', 'planeGrid': 'Centre',
                                'sphereCloud': 'Centre'}.get(seed(), 'Point 1'))
            f.setLabel(pp._radius, 'Half size' if seed() == 'planeGrid' else 'Radius')
            if self._creating and surfaces is not None:
                f.setLabel(surfaces, 'Release from' if seed() == 'scaffold' else 'On surfaces')
        pp._seedType.currentIndexChanged.connect(lambda *_: labelPoint())
        labelPoint()

    def _seedHandleRow(self, f: EditorForm, pp, seed):
        """GH R4S (S-P5): drag the point, line, plane and sphere seeds on the
        model; the lines are traced once per release (not stored until Save)."""
        from .seed_handles import HANDLE_KINDS, SeedHandles
        item = self._item
        handles = SeedHandles(pp, lambda: self._liveControl(item), parent=self)
        self._seedHandles = handles
        shown = QCheckBox(self.tr('Show drag handles on the model'), self)
        shown.setObjectName('results.graphicEditor.seedHandles')
        shown.setToolTip(self.tr('Drag the seeds in the view. The lines are traced '
                                 'again when you let go.'))
        shown.setChecked(True)
        shown.toggled.connect(handles.setShown)
        f.row('Drag handles', shown, when=lambda: seed() in HANDLE_KINDS)
        self._apply.append(handles.commit)

    def _modelBounds(self):
        """GH R4S: the box new pathline seeds are placed in (the model's)."""
        from foamflow.base.render.seed_defaults import boundsOf
        graphic = self._graphic
        return boundsOf(getattr(graphic, 'internalMesh', None)) or \
            boundsOf(getattr(graphic, 'polyMesh', None))

    def _closeSeedHandles(self, *unused):
        """GH R4S: take the seed handles off the model; seeds traced but not
        saved are traced from the stored values again."""
        handles, self._seedHandles = self._seedHandles, None
        if handles is not None:
            handles.revert()
            handles.close()
            handles.deleteLater()

    def hideEvent(self, event):
        # GH R4S: the editor window closed (not minimised): no handles left behind
        if not event.spontaneous():
            self._closeSeedHandles()
        super().hideEvent(event)

    def _tabIntegration(self, f: EditorForm):
        pp, gu = self._panels.get('pathlines'), self._ui('graphic')
        item = self._item
        if gu is not None:
            self._tabStreamUnits(f, gu)
            f.row('Step size', gu.stepSize)
            f.row('Max steps', gu.maxSteps)
            f.row('Max length', gu.maxLength)
            self._streamIntegrationForm = f
            self._relabelStreamUnits()
        if item is not None:
            current = 'both' if item.streamlinesIntegrateForward and \
                item.streamlinesIntegrateBackward else \
                'back' if item.streamlinesIntegrateBackward else 'fwd'
            direction = combo('direction', (('fwd', 'Forward'), ('back', 'Backward'),
                                            ('both', 'Both')), current, self)
            f.row('Direction', direction)

            def write():
                d = direction.currentData()
                item.streamlinesIntegrateForward = d in ('fwd', 'both')
                item.streamlinesIntegrateBackward = d in ('back', 'both')
            self._apply.append(write)
        if pp is not None:
            f.row('Terminal speed', pp._terminalSpeed)
        method = None
        if item is not None:
            props = item.properties
            legacy = stream_scale.defaultIntegrator(self._graphic)
            method = combo('integrator', (('rk45', 'Runge-Kutta 4-5 (adaptive)'),
                                          ('rk4', 'Runge-Kutta 4'), ('rk2', 'Runge-Kutta 2')),
                           P.getStr(props, 'stream.integrator', '') or legacy, self)
            f.row('Method', method)

            def writeMethod():
                _keep(props, 'stream.integrator', method.currentData(), legacy)
                if gu is not None:    # GH RS (S-D7): one control: the method
                    gu.accuracyControl.setChecked(method.currentData() == 'rk45')
            self._apply.append(writeMethod)
        if gu is not None:
            # GH RS (S-D7): the tolerance is a relative error and only the adaptive
            # method reads it; the separate accuracy check box duplicated Method
            gu.tolerance.setEnabled(True)
            f.row('Tolerance', gu.tolerance,
                  when=(lambda: method.currentData() == 'rk45') if method is not None
                  else gu.accuracyControl.isChecked)
            f.setLabel(gu.tolerance, 'Tolerance (relative)')
        if item is not None:
            f.info('Last trace', lambda: self._streamStatusText(item))

    def _tabStyle(self, f: EditorForm):
        pp, gu = self._panels.get('pathlines'), self._ui('graphic')
        item = self._item
        if pp is None or item is None:
            self._note(f, self.tr('Select a surface the graphic is drawn on.'))
            return
        if (pp._style.currentData() or '') == '':
            legacy = getattr(getattr(self._graphic, 'streamlineType', None), 'value', 'line')
            setComboData(pp._style, legacy)
        legacyIndex = pp._style.findData('')
        if legacyIndex >= 0 and pp._style.currentIndex() != legacyIndex:
            pp._style.removeItem(legacyIndex)
        relabel(pp._style, {'line': 'Line', 'ribbon': 'Ribbon', 'tube': 'Tube'})
        style = pp._style.currentData
        f.row('Style', pp._style)
        modelUnits = lambda: self._streamUnitsNow() == stream_scale.UNITS_MODEL   # noqa: E731
        if gu is not None:
            # GH RS (S-D6): one Width with its unit shown; model units size
            # ribbons and tubes from it as well
            f.row('Width', gu.lineWidth, when=lambda: style() != 'tube' or modelUnits())
            self._streamWidthRow = (f, gu.lineWidth, style)
            pp._style.currentIndexChanged.connect(lambda *_: self._relabelStreamUnits())
            self._relabelStreamUnits()
        props = item.properties
        pattern = combo('linePattern', (('solid', 'Solid'), ('dashed', 'Dashed'),
                                        ('dotted', 'Dotted')),
                        P.getStr(props, 'stream.linePattern', 'solid'), self)
        f.row('Line pattern', pattern, when=lambda: style() == 'line')
        f.row('Twist', _text(pp._ribbonTwist, 'Twist the ribbon by vorticity'),
              when=lambda: style() == 'ribbon')
        f.row('Tube radius', pp._tubeRadius,
              when=lambda: style() == 'tube' and not modelUnits())
        f.row('Tube sides', pp._tubeSides, when=lambda: style() == 'tube')
        byField = QCheckBox(self.tr('Vary the radius with a field'), self)
        byField.setObjectName('results.graphicEditor.radiusByField')
        byField.setChecked(bool(pp._tubeRadiusBy.text().strip()))
        f.row('Radius × field', byField, when=lambda: style() == 'tube')
        f.row('Field', pp._tubeRadiusBy, when=lambda: style() == 'tube' and byField.isChecked())
        self._pre.append(lambda: byField.isChecked() or pp._tubeRadiusBy.setText(''))
        arrows = QCheckBox(self.tr('Arrow heads along each line'), self)
        arrows.setObjectName('results.graphicEditor.arrows')
        arrows.setChecked(P.getBool(props, 'stream.arrows', False))
        f.row('Direction arrows', arrows)
        spacing = QSpinBox(self, minimum=1, maximum=100000, singleStep=5, suffix=' points')
        spacing.setObjectName('results.graphicEditor.arrowSpacing')
        spacing.setValue(P.getInt(props, 'stream.arrowSpacing', 20))
        f.row('Arrow spacing', spacing, when=arrows.isChecked)

        def write():
            props['stream.linePattern'] = pattern.currentData()
            props['stream.arrows'] = 'true' if arrows.isChecked() else 'false'
            props['stream.arrowSpacing'] = str(spacing.value())
        self._apply.append(write)

    def _tabPathlinesColour(self, f: EditorForm):
        pp, gu = self._panels.get('pathlines'), self._ui('graphic')
        f.section('Colour by')
        if pp is not None:
            relabel(pp._colorMode, {'field': 'Field', 'tof': 'Time of flight',
                                    'seedId': 'Seed ID'})
            f.row('Colour by', pp._colorMode)
        isField = (lambda: pp._colorMode.currentData() == 'field') if pp is not None else None
        if gu is not None:
            f.row('Field', [gu.field, gu.fieldComponent], when=isField)
        self._tabColour(f)

    def _tabPulse(self, f: EditorForm):
        pp = self._panels.get('pathlines')
        if pp is None:
            self._note(f, self.tr('Select a surface the graphic is drawn on.'))
            return
        relabel(pp._pulseMode, {'off': 'Off', 'continuous': 'Continuous', 'single': 'Single'})
        on = lambda: pp._pulseMode.currentData() != 'off'      # noqa: E731
        f.row('Pulse', pp._pulseMode)
        f.row('Speed', pp._pulseSpeed, when=on)
        f.row('Width', pp._pulseWidth, when=on)
        f.section('Export')
        vtp = QPushButton(self.tr('Export VTP…'), self)
        vtp.setObjectName('results.graphicEditor.exportVtp')
        vtp.clicked.connect(lambda: self.exportPathlines('vtp'))
        csv = QPushButton(self.tr('Export CSV…'), self)
        csv.setObjectName('results.graphicEditor.exportCsv')
        csv.clicked.connect(lambda: self.exportPathlines('csv'))
        f.row('Pathlines', [vtp, csv])

    def exportPathlines(self, fmt: str, path=None):
        """Write the live tracer output of the edited item (R2-T8 exporters)."""
        from pathlib import Path
        from foamflow.base.render import exporters as rexporters
        from foamflow.base.render import stream_export
        control = self._liveControl(self._item)
        tracer = getattr(control, '_streamTracer', None) if control is not None else None
        # GH RS (S-D10): the settled trace, not the live tracer a job may re-run
        output = control._traceOutput() if tracer is not None else None
        if output is None or not output.GetNumberOfPoints():
            QMessageBox.information(self, self.tr('Export streamlines'),
                                    self.tr('No pathline data to export. Show the graphic '
                                            'in the view first.'))
            return None
        if path is None:
            name, _ = QFileDialog.getSaveFileName(
                self, self.tr('Export streamlines'), '',
                'VTK PolyData (*.vtp)' if fmt == 'vtp' else 'CSV (*.csv)')
            if not name:
                return None
            path = name
        path = Path(path).with_suffix('.' + fmt)
        if fmt == 'csv':
            stream_export.saveStreamlinesCsv(output, path)
        else:
            rexporters.savePolyDataVtp(output, path)
        return path

    # ---- GH RS (S-P1, S-P3): streamline units and the last trace status ---- #
    STREAM_UNIT_CHOICES = ((stream_scale.UNITS_MODEL, 'Scaled to the model'),
                           (stream_scale.UNITS_METRES, 'Metres'))
    _streamUnits = None
    _streamIntegrationForm = None
    _streamWidthRow = None

    def _tabStreamUnits(self, f: EditorForm, gu):
        units = combo('streamUnits', self.STREAM_UNIT_CHOICES,
                      stream_scale.units(self._graphic), self)
        units.setToolTip(self.tr('Scaled to the model: step in cell lengths, maximum length '
                                 'in model sizes, width in pixels. Metres: as typed.'))
        self._streamUnits = units
        f.row('Lengths', units)

        def switched(*_):
            for attr, value in stream_scale.defaultsFor(units.currentData()).items():
                widget = getattr(gu, attr, None)
                if widget is not None:
                    widget.setText(str(value))
            self._relabelStreamUnits()
        units.currentIndexChanged.connect(switched)

        def write():
            self._graphic.renderOptions[stream_scale.UNITS_KEY] = units.currentData()
        self._apply.append(write)

    def _streamUnitsNow(self) -> str:
        if self._streamUnits is not None:
            return self._streamUnits.currentData()
        return stream_scale.units(self._graphic)

    def _relabelStreamUnits(self):
        from types import SimpleNamespace
        now = SimpleNamespace(renderOptions={stream_scale.UNITS_KEY: self._streamUnitsNow()})
        gu = self._ui('graphic')
        if gu is None:
            return
        if self._streamIntegrationForm is not None:
            self._streamIntegrationForm.setLabel(gu.stepSize, stream_scale.stepLabel(now))
            self._streamIntegrationForm.setLabel(gu.maxLength, stream_scale.maxLengthLabel(now))
        if self._streamWidthRow is not None:
            form, widget, style = self._streamWidthRow
            form.setLabel(widget, stream_scale.widthLabel(now, style() or 'line'))
            widget.setToolTip(self.tr(stream_scale.widthTip(now)))

    def _streamStatusText(self, item) -> str:
        control = self._liveControl(item)
        status = getattr(control, 'streamStatus', None) if control is not None else None
        if status is None:
            return self.tr('Not traced yet.')
        return status.text

    # ------------------------------------------------------------------ #
    # Particle tracks (DPM)
    # ------------------------------------------------------------------ #
    def _tabCloud(self, f: EditorForm):
        pa = self._panels.get('particles')
        if pa is None:
            self._note(f, self.tr('The particle panel is not available.'))
            return
        f.row('Cloud', pa._cloud)
        f.row('At this time', pa._statsLabel)
        read = QPushButton(self.tr('Re-read the cloud'), self)
        read.setObjectName('results.graphicEditor.dpmRead')
        read.clicked.connect(self._rereadCloud)
        report = QPushButton(self.tr('DPM summary report'), self)
        report.setObjectName('results.graphicEditor.dpmReport')
        report.clicked.connect(self._openDpmSummary)
        f.row('Data', [read, report])

    def _tabParticles(self, f: EditorForm):
        pa = self._panels.get('particles')
        if pa is None:
            self._note(f, self.tr('The particle panel is not available.'))
            return
        show = pa._showParticles.isChecked
        f.row('Show particles', _text(pa._showParticles, 'Draw each particle'))
        f.row('As spheres', _text(pa._asSpheres, 'Shaded spheres (else points)'), when=show)
        f.row('Scale by diameter', _text(pa._sizeByD, 'Size follows d'), when=show)
        f.row('Size scale', pa._sizeScale, when=lambda: show() and pa._sizeByD.isChecked())
        f.row('Fixed size', pa._fixedSize, when=lambda: show() and not pa._sizeByD.isChecked())

    def _tabTracks(self, f: EditorForm):
        pa = self._panels.get('particles')
        if pa is None:
            self._note(f, self.tr('The particle panel is not available.'))
            return
        show = pa._showTracks.isChecked
        f.row('Show tracks', _text(pa._showTracks, 'Draw each particle’s path'))
        relabel(pa._trackStyle, {'line': 'Line', 'tube': 'Tube'})
        f.row('Track style', pa._trackStyle, when=show)
        f.row('Tube radius', pa._tubeRadius,
              when=lambda: show() and pa._trackStyle.currentData() == 'tube')
        pa._historyLen.setSuffix(self.tr(' steps (0 = whole history)'))
        f.row('History length', pa._historyLen, when=show)
        f.info('Source', self.tr('Positions from every written time of the cloud; tracks '
                                 'need the cloud written at each step'), when=show)

    def _tabDpmColour(self, f: EditorForm):
        pa = self._panels.get('particles')
        if pa is None:
            self._note(f, self.tr('The particle panel is not available.'))
            return
        f.section('Colour by')
        options = [('d', 'Diameter d'), ('U', 'Speed mag(U)'), ('T', 'Temperature T'),
                   ('age', 'Age'), ('origId', 'Origin ID'), ('', 'One colour')]
        current = pa._colorBy.text().strip()
        try:        # FA-A47-1: offer only the fields this cloud has (all of them until it is read)
            from foamflow.view.results.graphics.particles_panel import ITEM_KEY
            item = pa._scene.item(ITEM_KEY)
            have = set(item.availableArrays()) if item is not None else set()
        except Exception:
            have = set()
        if have:
            options = [(d, t) for d, t in options if d == '' or d == current or d in have]
        if current not in [d for d, _ in options]:
            options.insert(0, (current, current))
        colourBy = combo('dpmColourBy', options, current, self)
        colourBy.currentIndexChanged.connect(
            lambda *_: pa._colorBy.setText(colourBy.currentData() or ''))
        f.row('Colour by', colourBy)
        f.info('Tracks', self.tr('Fall back to residenceTime where a track lacks the field'))

    def _tabDpmFilter(self, f: EditorForm):
        pa = self._panels.get('particles')
        if pa is None:
            self._note(f, self.tr('The particle panel is not available.'))
            return
        f.row('Field', pa._filterField)
        f.row('Min · max', [pa._filterMin, pa._filterMax])
        f.row('Every Nth', pa._everyNth)
        f.row('Max count', pa._maxCount)

    def _rereadCloud(self):
        pa = self._panels.get('particles')
        if pa is None:
            return
        if self._sceneManager() is None:
            QMessageBox.information(self, self.tr('Particles'),
                                    self.tr('Show the graphic in the view to read the cloud.'))
            return
        pa._scene = self._sceneManager()
        pa._apply()

    def _openDpmSummary(self):
        from foamflow.view.results.reports.dpm_summary_dialog import DPMSummaryDialog
        self._dpmSummary = DPMSummaryDialog(self)
        self._dpmSummary.show()

    # ------------------------------------------------------------------ #
    # Mesh display
    # ------------------------------------------------------------------ #
    def _tabMeshDisplay(self, f: EditorForm):
        item = self._item
        if item is not None:
            name = item.color.name().lower()
            current = next((k for k, v in MESH_COLOURS.items() if v == name), 'theme')
            colour = combo('meshColour', (('theme', 'Theme'), ('black', 'Black'),
                                          ('white', 'White')), current, self)
            f.row('Colour', colour)
            self._tabDisplay(f)
            buttons = getattr(self, '_colourButtons', [])
            colour.currentIndexChanged.connect(
                lambda *_: [b.setColor(QColor(MESH_COLOURS[colour.currentData()]))
                            for _o, b in buttons])
        else:
            self._tabDisplay(f)

    def _tabQuality(self, f: EditorForm):
        from foamflow.view.main_window.menu.mesh import check_mesh_parser as cmp
        gu, fp = self._ui('graphic'), self._panels.get('filters')
        colourBy = combo('meshQualityColour', [(k, t) for k, t, _f in MESH_QUALITY_COLOURING],
                         self._currentQualityKey(gu), self)
        f.row('Colour cells by', colourBy)
        bad = QCheckBox(self.tr('Only cells over a limit'), self)
        bad.setObjectName('results.graphicEditor.onlyBadCells')
        f.row('Only bad cells', bad)
        limits = {'nonOrthoAngle': cmp.DEFAULT_NON_ORTH, 'skewness': cmp.DEFAULT_SKEW,
                  'aspectRatio': cmp.DEFAULT_ASPECT}
        stored = self._storedBadCells(fp, limits)
        bad.setChecked(stored)
        f.info('Limits', self.tr('non-orthogonality {:g}°, skewness {:g}, aspect ratio {:g} '
                                 '(mesh_quality.py)').format(cmp.DEFAULT_NON_ORTH,
                                                             cmp.DEFAULT_SKEW,
                                                             cmp.DEFAULT_ASPECT))
        generate = QPushButton(self.tr('Generate Mesh-Quality Fields'), self)
        generate.setObjectName('results.graphicEditor.mqGenerate')
        generate.clicked.connect(lambda: self._startCustom(
            'mqf', fields=('nonOrthoAngle', 'skewness', 'aspectRatio',
                           'cellVolume', 'cellDeterminant')))   # FA-A47-3
        dialog = QPushButton(self.tr('Mesh Quality…'), self)
        dialog.setObjectName('results.graphicEditor.mqDialog')
        dialog.clicked.connect(self._openMeshQualityDialog)
        f.row('Fields', [generate, dialog])
        self._qualityCombo = colourBy

        def fieldName():
            return dict((k, n) for k, _t, n in MESH_QUALITY_COLOURING).get(colourBy.currentData())

        def check(problems):
            name = fieldName()
            written = not name or gu is None or self._fieldIndex(gu, name) >= 0
            problems.extend(self._problemText(_gv.meshQualityProblems(
                name, written, bad.isChecked(), fp is not None)))

        def pre():
            name = fieldName()
            if name and gu is not None:
                gu.field.setCurrentIndex(self._fieldIndex(gu, name))
            if bad.isChecked() and fp is not None and name in limits:
                fp._threshField.setText(name)
                fp._threshMin.setValue(float(limits[name]))
                fp._threshMax.setValue(1e12)
                threshOn = getattr(self, '_threshOn', None)
                if threshOn is not None:
                    threshOn.setChecked(True)
            elif stored and not bad.isChecked() and fp is not None:
                fp._threshField.setText('')            # unticked: the limit this box wrote is removed
        self._checks.append(check)
        # before the Filters "Threshold" pre-step, so a checked "Only bad cells" survives it
        self._pre.insert(0, pre)

    @staticmethod
    def _storedBadCells(fp, limits) -> bool:
        """True when the stored threshold is the one "Only cells over a limit" writes."""
        if fp is None:
            return False
        name = fp._threshField.text().strip()
        return (name in limits and abs(fp._threshMin.value() - float(limits[name])) < 1e-9
                and fp._threshMax.value() >= 1e12)

    @staticmethod
    def _fieldIndex(gu, name: str) -> int:
        from foamflow.openfoam.solver_field import getSolverFieldName
        for i in range(gu.field.count()):
            field = gu.field.itemData(i)
            try:
                if getSolverFieldName(field) == name or getattr(field, 'text', '') == name:
                    return i
            except Exception:
                continue
        return -1

    def _currentQualityKey(self, gu) -> str:
        if gu is None:
            return 'none'
        try:
            from foamflow.openfoam.solver_field import getSolverFieldName
            name = getSolverFieldName(gu.field.currentData())
        except Exception:
            return 'none'
        return next((k for k, _t, n in MESH_QUALITY_COLOURING if n and n == name), 'none')

    def _openMeshQualityDialog(self):
        from foamflow.view.main_window.menu.mesh.mesh_quality_dialog import MeshQualityDialog
        self._meshQuality = MeshQualityDialog(self)
        self._meshQuality.show()

    # ------------------------------------------------------------------ #
    # Custom: Definition
    # ------------------------------------------------------------------ #
    def _tabDefinition(self, f: EditorForm):
        from . import graphic_custom
        ck = self._customKind
        if ck in CUSTOM_KINDS:
            self._custom = graphic_custom.Definition(self, ck)
            self._custom.build(f)
            return
        gu = self._ui('graphic')       # a plain custom graphic: today's data dialog fields
        if gu is not None:
            f.row('Field', gu.field)
            f.row('Component', gu.fieldComponent, when=self._fieldIsVector)
        f.row('On surfaces', self._surfaces())
        f.row('Time', self._timeBox())

    def _startCustom(self, ck: str, **options):
        from . import graphic_custom
        return asyncio.ensure_future(graphic_custom.runNow(self, ck, **options))

    # ------------------------------------------------------------------ #
    # live view helpers
    # ------------------------------------------------------------------ #
    def _currentView(self):
        viewport = getattr(self._workspace, '_viewport', None)
        try:
            return viewport.currentView() if viewport is not None else None
        except Exception:
            return None

    def _sceneManager(self):
        return getattr(self._currentView(), '_sceneManager', None)

    def _liveControl(self, item):
        view = self._currentView()
        for control in getattr(view, '_controls', {}).values():
            if getattr(control, 'displayItem', None) is item:
                return control
        return None

    async def _liveCull(self, item):
        control = self._liveControl(item)
        if control is None:
            return
        if item.frontFaceCulling:
            await control.cullFrontFace()
        else:
            await control.revealFrontFace()

    def _applyViewports(self):
        view = self._currentView()
        if view is None or getattr(view, '_graphic', None) is not self._graphic:
            return
        options = self._graphic.renderOptions
        view.applyViewportState(options.get('viewports.layout', '1'),
                                P.getBool(options, 'viewports.linked', True),
                                self._viewportMatrix())

    def _addToActiveWindow(self):
        viewport = getattr(self._workspace, '_viewport', None)
        if viewport is not None and self._graphic is not None:
            viewport.addGraphic(self._graphic)

    def _itemChanged(self, index: int) -> None:
        self._item = self._itemCombo.itemData(index)
        self._build()

    # ------------------------------------------------------------------ #
    # saving
    # ------------------------------------------------------------------ #
    async def _stageDialog(self, dialog, runner) -> bool:
        """Run a dialog's own async save slot; True when it accepted."""
        state = {'ok': False}

        def _accepted():
            state['ok'] = True

        dialog.accepted.connect(_accepted)
        try:
            await runner()
        finally:
            try:
                dialog.accepted.disconnect(_accepted)
            except (RuntimeError, TypeError):
                pass
            dialog.setVisible(False)       # an embedded panel is never shown itself
        return state['ok']

    async def _stagePanel(self, panel, item) -> bool:
        """VectorsPanel / PathlinesPanel / FiltersPanel: validate, apply, mark."""
        problems = panel.inputProblems() if hasattr(panel, 'inputProblems') else []
        if problems:
            self._message.setText('; '.join(problems))
            return False
        panel.applyToItem()
        await _gfx.item_apply(item)   # S6A S6-3: results.graphic_edit.item_apply
        if hasattr(panel, 'show3dWidget'):   # FA-RR3-1: the Filters tab's Show 3D widget
            show = panel.show3dWidget()
            self._post.append(lambda: self._liveClipWidget(item, show))
        return True

    def _liveClipWidget(self, item, show: bool) -> None:
        """FA-RR3-1: after a save, the shown view puts the clip widget of the
        edited item on (Show 3D widget ticked) or takes it off."""
        control = self._liveControl(item)
        view = self._currentView()
        if control is not None and hasattr(view, 'syncClipWidget'):
            view.syncClipWidget(control, show)

    def showInputMessage(self, text: str) -> None:
        """R6-GFX (G-18): a refused numeric entry says why on the message line."""
        self._message.setText(text)

    def errorText(self) -> str:
        return self._message.text()

    def clearInputMessage(self, text: str) -> None:
        if self._message.text() == text:
            self._message.setText('')

    def inputProblems(self) -> list[str]:
        # Wave 4 GFX S-MOVE: the rules live in foamflow.base.graphic.validation
        return _gv.collectProblems(self._checks, self._custom)

    def _problemText(self, problems) -> list[str]:
        """Translated display lines for validation ``Problem`` records."""
        return [self.tr(p.template).format(*p.args) for p in problems]

    async def _saveAsync(self) -> bool:
        graphic = self._graphic
        ok = False
        self._post = []
        try:
            problems = self.inputProblems()
            if problems:
                self._message.setText('; '.join(problems))
                return False
            before = copy.deepcopy(graphic.toElement())   # GH R3T T11: what a Cancel restores
            for fn in self._pre:
                fn()
            panels = self._panels
            # Colour first: GraphicDialog resets fieldDisplayName when the field
            # changes, so it must run after the colormap OK.
            colour = panels.get('colour')
            if colour is not None and not await self._stageDialog(colour, colour._okGuarded):
                return False
            for key in ('vectors', 'pathlines', 'filters'):
                panel = panels.get(key)
                if panel is not None and self._item is not None:
                    if not await self._stagePanel(panel, self._item):
                        return False
            for fn in self._apply:
                fn()
            particles = panels.get('particles')
            if particles is not None:
                if particles.inputProblems():
                    self._message.setText('; '.join(particles.inputProblems()))
                    return False
                # GH R4T T9: a new graphic keeps untouched particle options
                # unwritten (the view seeds its defaults), and is not drawn
                # into the shown view before it exists
                if not (self._creating and particles.optionValues() == self._particlesBaseline):
                    particles._saveOptions()
                scene = None if self._creating else self._sceneManager()
                if scene is not None:
                    from foamflow.view.results.graphics.particles_panel import \
                        applyParticleOptions
                    applyParticleOptions(graphic, scene, particles._caseDir)
            data = panels.get('graphic')
            if data is not None and not await self._stageDialog(data, data._updateGuarded):
                if getattr(data, 'buildCancelled', False):
                    return await self._restoreCancelled(graphic, before)
                return self._dialogRefused(data)   # G-11: say why the save stopped
            # W4-GFX-D6: GraphicDialog resets fieldDisplayName when the field
            # changes; keep the Colour tab's edit in step, or the next save
            # writes the stale name back.
            if colour is not None and data is not None:
                colour._ui.fieldDisplayName.setText(graphic.fieldDisplayName)
                if 'colormap.title' not in (graphic.renderOptions or {}):   # A5A-P3: auto title
                    colour._title.setText(graphic.fieldDisplayName)
                    colour._titleShown = graphic.fieldDisplayName
            if self._creating:
                self._giveDraftToItems()   # GH R4T T9: the surfaces just added
            if self._custom is not None and not await self._custom.apply():
                return False
            _syncColourName(colour, graphic)   # FF-0756 (vortex renames); W4-GFX: persist the kind edited as (G9)
            _gk.stampKind(graphic, self._kind, self._customKind)
            if self._item is not None:
                await _gfx.item_apply(self._item)   # S6A S6-3
            await _gfx.apply(graphic)   # S6A S6-3: results.graphic_edit.apply
            for fn in self._post:
                result = fn()
                if asyncio.iscoroutine(result):
                    await result
            ok = True
        except Exception as exc:
            logger.exception('graphic editor: save failed')
            self._message.setText(self.tr('Saving failed: {}').format(exc))
        finally:
            self._saving = False
            self._saveButton.setEnabled(True)
        if ok:
            self._message.setText('')
            if self._creating:
                self._createdSaved = True
            self.saved.emit(graphic)
        return ok

    def _advancedAccepted(self) -> None:
        tasks.spawn(self._afterAdvanced(), owner=self, name='graphic editor advanced settings')

    async def _afterAdvanced(self) -> None:
        graphic = self._graphic
        if graphic is None:
            return
        await _gfx.apply(graphic)   # S6A S6-3
        self.load(self._ref, self._times)
        self.saved.emit(graphic)

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _resolveGraphic(ref):
        if ref is None:
            return None
        if hasattr(ref, 'displayItems'):
            return ref
        payload = getattr(ref, 'payload', None)
        if hasattr(payload, 'displayItems'):
            return payload
        uid = getattr(ref, 'owner_uid', None)
        if uid is not None:
            try:
                from foamflow.base.graphic.graphics_db import GraphicsDB
                return GraphicsDB().getVisualReport(uid)
            except Exception:
                logger.debug('graphic editor: could not resolve graphic', exc_info=True)
        return None

    @staticmethod
    def _kindOf(ref, graphic) -> str:
        # W4-GFX: the persisted kind first, then the tree's hint, then inference
        return _gk.kindOf(graphic, getattr(ref, 'kind', '') or '')

    @staticmethod
    def _defaultTimes():
        try:
            from foamflow.services.workflow_api_facade import WorkflowAPIFacade
            return WorkflowAPIFacade.instance().get_times()
        except Exception:
            return None

    def _processorRowApplies(self) -> bool:
        """G-06: 'Colour by processor' recolours the host surface from a
        processor-id array; nothing in FoamFlow writes one, and a dpm graphic's
        particles never use it.  Offer the box only when the data has one."""
        if self._kind == 'dpm':
            return False
        from foamflow.view.results.graphics.display_control import hasProcessorArray
        item = self._item
        return hasProcessorArray(getattr(item, 'dataSet', None)) or             hasProcessorArray(getattr(self._graphic, 'internalMesh', None))

    async def _restoreCancelled(self, graphic, before) -> bool:
        """GH R3T T11: the graphic's build was cancelled.  The tabs staged
        before it (colour, vectors, streamlines, filters) already changed the
        graphic; put back what it was when Save was pressed."""
        from foamflow.base.graphic.graphic import restoreGraphicFromElement
        restoreGraphicFromElement(graphic, before)
        if self._creating:      # GH R4T T9: a graphic being created is not stored
            self.discardDraft()
            self._message.setText(self.tr('Cancelled. Nothing was created.'))
            return False
        from foamflow.services.results.results_objects_service import ResultsObjectsService
        _gfx.save(graphic)   # S6A S6-3: results.graphic_edit.save
        if self._item is not None:
            await _gfx.item_apply(self._item)   # S6A S6-3
        await _gfx.apply(graphic)   # S6A S6-3
        self._message.setText(self.tr('Cancelled. The graphic was not changed.'))
        return False

    def _dialogRefused(self, dialog) -> bool:
        """G-11: the Data dialog refused the save without a word in the editor
        (a collateral field calculation failed; its abort text went to a
        progress box parented to the hidden embedded dialog).  Name the reason
        in the editor's message line; a reason already shown is kept."""
        if not self._message.text():
            from foamflow.base.field import CollateralField
            field = dialog._ui.field.currentData()
            if isinstance(field, CollateralField):
                self._message.setText(self.tr(
                    'Not saved: calculating the field "{}" ({}) failed; see the log.')
                    .format(field.text, field.codeName))
            else:
                self._message.setText(self.tr('Not saved: the graphic settings were refused.'))
        return False


    # ------------------------------------------------------------------ #
    # GH R4T T9: creating a graphic in this editor
    # ------------------------------------------------------------------ #
    #: the DisplayItem fields a tab can change (the stored ones but the surface)
    _ITEM_FIELDS = ('visibility', 'opacity', 'solidColor', 'color', 'edges', 'faces',
                    'frontFaceCulling', 'vectorsOn', 'streamlinesOn',
                    'maxNumberOfSamplePoints', 'streamlinesIntegrateForward',
                    'streamlinesIntegrateBackward', 'itemType')

    def _newDraftItem(self):
        from foamflow.base.graphic.display_item import DisplayItem
        item = DisplayItem()
        if self._prepareItem is not None:
            self._prepareItem(item)
        self._draft = item
        return item

    @classmethod
    def _itemState(cls, item) -> tuple[dict, dict]:
        state = {name: getattr(item, name) for name in cls._ITEM_FIELDS}
        state['color'] = QColor(item.color).name()
        return state, dict(item.properties)

    def _takeCreateBaseline(self) -> None:
        """What an untouched editor writes: the draft after the save's item
        writers (each panel's own save path and the tabs' own rows) ran on it
        once.  Save copies to the new items only what differs from it, so a
        graphic created with untouched tabs stores the same items as the New
        dialog made."""
        particles = self._panels.get('particles')
        self._particlesBaseline = particles.optionValues() if particles is not None else None
        draft = self._draft
        if draft is None or self._item is not draft:
            self._draftBaseline = None
            return
        writers = list(self._pre)
        writers += [self._panels[key].applyToItem for key in ('vectors', 'pathlines', 'filters')
                    if key in self._panels]
        writers += list(self._apply)
        for write in writers:
            try:
                write()
            except Exception:   # an untouched row with no clean default: no baseline for it
                logger.debug('graphic editor: create baseline writer failed', exc_info=True)
        self._draftBaseline = self._itemState(draft)

    def _giveDraftToItems(self) -> None:
        """Set up every item of the new graphic as the New entry does, then
        copy the edits made on the draft (what differs from the baseline)."""
        graphic, draft = self._graphic, self._draft
        edits = None
        if draft is not None and self._draftBaseline is not None:
            (attrs, props), (baseAttrs, baseProps) = self._itemState(draft), self._draftBaseline
            edits = ({n: v for n, v in attrs.items() if v != baseAttrs.get(n)},
                     {k: v for k, v in props.items() if k not in baseProps or baseProps[k] != v})
        for item in list(getattr(graphic, 'displayItems', {}).values()):
            if self._prepareItem is not None:
                self._prepareItem(item)
            if edits is None:
                continue
            for name, value in edits[0].items():
                setattr(item, name, QColor.fromString(value) if name == 'color' else value)
            item.properties.update(edits[1])

    def discardDraft(self, *unused) -> None:
        """Cancel (or closing the window) while creating leaves nothing of the
        graphic in the project.  A refused or cancelled Save may already have
        stored it (the graphic dialog stores the graphic as it adds the
        surfaces); that copy is removed.  Nothing happens once it was saved."""
        graphic = self._graphic
        if not self._creating or self._createdSaved or graphic is None:
            return
        # S6A S6-3: graphic_draft.discardUnadded through results.graphic_edit.discard_draft
        try:
            _gfx.discard_draft(graphic)     # nothing once added: it is the project's then
        except Exception:
            logger.exception('graphic editor: could not discard the new graphic')


# The grouped "+ New" menu of the Graphics page (mockup RNEW.Graphics).
from .graphic_custom import NEW_GRAPHIC_MENU, populateNewGraphicMenu, runNewGraphic  # noqa: E402,F401


# --------------------------------------------------------------------------- #
# P3 G-17: the Region row (``results.graphicEditor.region``), as the plot
# editor's (plot_editor_builder._installRegionRow): every region of a
# multi-region case, offered only there, on the Data tab of a contour or
# vectors graphic and the Seeds tab of pathlines.  It writes the render option
# ``region`` (Graphic.region; '' = every region), which the save's
# updatePolyMesh reads.  A stored region the case no longer has stays
# selected, marked, so the save keeps it and the redraw says why it fails.
# --------------------------------------------------------------------------- #
def _graphicRegionRow(self, f: EditorForm) -> None:
    from foamflow.base.graphic.graphic import GRAPHIC_REGION_OPTION
    from foamflow.services.results_api.plots import case_regions
    graphic = self._graphic
    if graphic is None:
        return
    stored = graphic.region
    regions = [r for r in case_regions() if r]
    if len(regions) < 2 and not stored:
        return
    box = QComboBox(self)
    box.setObjectName('results.graphicEditor.region')
    box.setToolTip(self.tr('The region whose mesh the graphic is drawn on.'))
    box.addItem(self.tr('Every region'), '')
    for region in regions:
        box.addItem(region, region)
    index = box.findData(stored)
    if index < 0:
        box.addItem(self.tr('{0} (not a region of this case)').format(stored), stored)
        index = box.count() - 1
    box.setCurrentIndex(index)
    f.row('Region', box)

    def write():
        _keep(graphic.renderOptions, GRAPHIC_REGION_OPTION, str(box.currentData() or ''), '')
    self._apply.append(write)


def _withRegionRow(build):
    def tab(self, f: EditorForm):
        build(self, f)
        _graphicRegionRow(self, f)
    tab.__name__ = build.__name__
    return tab


for _name in ('_tabContourData', '_tabVectorsData', '_tabSeeds'):
    setattr(GraphicEditor, _name, _withRegionRow(getattr(GraphicEditor, _name)))


def _busyUntilDone(task):
    """G-14: a save rebuilds the graphic's pipelines on the GUI thread (VTK
    objects owned by the live renderer cannot move to a worker), which takes
    seconds on a large mesh.  Show the busy cursor until the save task ends."""
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        return task
    QApplication.setOverrideCursor(Qt.BusyCursor)
    task.add_done_callback(lambda _t: QApplication.restoreOverrideCursor())
    return task


# P4 cmap: the Colour tab re-houses the ColormapDialog's new controls
# (colormap_extras.addEditorRows) after its own rows.
_tabColourBeforeP4 = GraphicEditor._tabColour


def _tabColourP4(self, f: EditorForm, gate=None):
    _tabColourBeforeP4(self, f, gate=gate)
    from foamflow.view.results.graphics.colormap_extras import addEditorRows
    addEditorRows(self, f, gate)


GraphicEditor._tabColour = _tabColourP4

# P4 gfxb (GFX-09/03/12/22/39/44): rows added by graphic_editor_gfxb (wraps tab builders).
from . import graphic_editor_gfxb as _gfxb  # noqa: E402
_gfxb.install(GraphicEditor)


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# T7-DM (owner decision 2026-11-23): the dpm and mesh kinds offer the colour
# legend's font family (cmapFontFamily) and orientation, as the kinds with a
# Colour tab do (_tabColour 'Orientation', colormap_extras.addEditorRows
# 'Font').  Every graphic's view draws a colour legend (graphic_view.py: the
# ScalarBarWidget made in __init__ for any graphic; mesh "Colour cells by" a
# quality field colours by a scalar).  The widgets are the embedded
# ColormapDialog's own, so the store (renderOptions colormap.orientation,
# colormap.fontFamily) and the save (the colour panel staged by _saveAsync,
# then results.graphic_edit.apply) are the other kinds'.
def _legendTextRows(self, f) -> None:
    c = self._panels.get('colour') if hasattr(self, '_panels') else None
    x = getattr(c, '_p4Extras', None)
    if c is None:
        return
    f.section('Legend')
    relabel(c._orientation, {'vertical': 'Vertical', 'horizontal': 'Horizontal'})
    f.row('Orientation', c._orientation)
    if x is not None:
        f.row('Font', x.fontFamily)


def _withLegendTextRows(build):
    def tab(self, f):
        build(self, f)
        _legendTextRows(self, f)
    tab.__name__ = build.__name__
    return tab


for _name in ('_tabDpmColour', '_tabQuality'):
    setattr(GraphicEditor, _name, _withLegendTextRows(getattr(GraphicEditor, _name)))


# FF-0805 (owner decision 2026-11-30): the mesh and dpm editors offer the
# colour-map block while a scalar colours the object (mesh: "Colour cells by" a
# quality field; dpm: "Colour by" a particle field).  The widgets are the
# embedded ColormapDialog's and GraphicDialog's own, so the store and the save
# (results.graphic_edit.apply) are the other kinds'.  The mesh colours its
# cells through the surface path (graphic_view._updateLookupTable and
# colormap_view_hooks); the dpm particles and tracks through
# colormap_scalar_rules.dressParticleItem, the same rules.  This replaces the
# T7-DM limit (legend font and orientation only); those two rows stay.
_legendTextRowsT7 = _legendTextRows


def _scalarColourGate(self):
    """(gate, a signal that changes it) for the mesh / dpm colour-map block."""
    if self._kind == 'mesh':
        box = getattr(self, '_qualityCombo', None)
        if box is None:
            return None, None
        return (lambda: box.currentData() not in (None, 'none')), box.currentIndexChanged
    if self._kind == 'dpm':
        pa = self._panels.get('particles') if hasattr(self, '_panels') else None
        if pa is None:
            return None, None
        return (lambda: bool(pa._colorBy.text().strip())), pa._colorBy.textChanged
    return None, None


def _scalarColourRows(self, f) -> None:
    c = self._panels.get('colour') if hasattr(self, '_panels') else None
    x = getattr(c, '_p4Extras', None)
    gate, changed = _scalarColourGate(self)
    if c is None or x is None or gate is None:
        return
    cu = c._ui
    f.section('Colour map', when=gate)
    f.row('Log scale', _text(c._logScale, 'Logarithmic'), when=gate)
    f.row('Reverse', x.reverse, when=gate)
    f.row('Control points', x.usePoints, when=gate)
    f.row('', x.points, when=lambda: gate() and x.usePoints.isChecked())
    f.row('', x.pointButtons, when=lambda: gate() and x.usePoints.isChecked())
    f.row('Levels', cu.numberOfLevels, when=gate)
    banded = _text(c._banded, 'Discrete bands')
    banded.setToolTip(self.tr('Discrete bands, not a smooth ramp'))
    f.row('Banded', banded, when=gate)
    f.section('Range options', when=gate)
    f.row('Lock', x.lockRange, when=gate)
    if self._kind != 'mesh':        # a mesh shares its scale from its menu (R11.26 D2)
        from foamflow.view.results.graphics.colormap_scalar_rules import particleRange
        from foamflow.view.results.graphics.particles_panel import ITEM_KEY, TRACKS_KEY
        x.rangeSource = lambda: particleRange(self._sceneManager(), (ITEM_KEY, TRACKS_KEY))
    clip = _text(cu.clipToRange, 'Blank outside the range')
    clip.setToolTip(self.tr('Leave values outside the range blank'))
    f.row('Clip to range', clip, when=gate)
    f.row('Below range', [_text(c._useRangeColors, 'Own colour'), c._belowColor], when=gate)
    f.row('Above range', [_text(c._useAboveRangeColor, 'Own colour'), c._aboveColor], when=gate)
    f.section('Legend box', when=gate)
    f.row('Range labels', x.rangeLabels, when=gate)
    f.row('Background', [x.background, x.backgroundColor], when=gate)
    f.row('Border', [x.frame, x.frameColor], when=gate)
    x.usePoints.toggled.connect(lambda *_: f.refresh())
    changed.connect(lambda *_: f.refresh())
    f.refresh()


def _legendTextRows(self, f) -> None:  # noqa: F811  (FF-0805: looked up by _withLegendTextRows)
    _scalarColourRows(self, f)
    _legendTextRowsT7(self, f)


# FF-0756: the custom apply (the vortex override, vortex_swirl.applyColourBy)
# may change the field and its display name after the Colour tab sync above;
# keep the tab's name and auto title in step, or a second save while the
# editor is open writes the stale name back (same class as W4-GFX-D6).
# Appended so no cited line moves (FF-H712).
def _syncColourName(colour, graphic) -> None:
    if colour is None:
        return
    name = graphic.fieldDisplayName
    if colour._ui.fieldDisplayName.text() != name:
        colour._ui.fieldDisplayName.setText(name)
    if 'colormap.title' not in (graphic.renderOptions or {}):   # A5A-P3: auto title
        colour._title.setText(name)
        colour._titleShown = name


# AB1.C2-FIX2 F3 (owner decision 3, 2026-12-06): the Field and Vector lists follow
# the Region row.  A solidDisplacement region offers Displacement, Equivalent
# Stress (and Temperature with thermal stress), not the fluid fields; changing
# the Region rebuilds the lists (GraphicDialog.setFieldRegion).  Appended so no
# register-cited line moves.
_graphicRegionRowNoFieldFollow = _graphicRegionRow


def _graphicRegionRow(self, f: EditorForm) -> None:  # noqa: F811
    _graphicRegionRowNoFieldFollow(self, f)
    box = f.findChild(QComboBox, 'results.graphicEditor.region')
    if box is None or getattr(box, '_ffFieldFollow', False):
        return
    box._ffFieldFollow = True

    def follow(*_a):
        panel = self._panels.get('graphic')
        if panel is not None and hasattr(panel, 'setFieldRegion'):
            panel.setFieldRegion(str(box.currentData() or ''))
            self._refreshForms()
    box.currentIndexChanged.connect(follow)


# GW.6 lane E (E1, widget audit 2026-12-07, owner approved): regroup the editor tabs
# (results_ws/01..21) and the two-row footer. Appended so no register-cited line moves (FF-H712).
from . import graphic_editor_regroup as _gw6  # noqa: E402
_gw6.install(GraphicEditor)


# RG-94: the custom kinds create their own graphic (graphic_custom.runNewGraphic).
def _editorWorkspace(self):
    return self._workspace


def _editorCreatedSaved(self) -> bool:
    return self._createdSaved


GraphicEditor.workspace = _editorWorkspace
GraphicEditor.createdSaved = _editorCreatedSaved
GraphicEditor.viewBefore = None      # the graphics on screen before a custom kind's Save

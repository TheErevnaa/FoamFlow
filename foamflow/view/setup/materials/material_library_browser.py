#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Material library browser (planning/material_library/06_INTEGRATION_PLAN.md section 2).

A widget, embedded in ``MaterialAddDialog``:
- left: search box (debounced), filters (phase, grade, precompiled only, suitable for the
  active solver family) and a category tree, one node per browser group
  (``entry.GROUPS``) plus "My library"; leaves are created when a group is expanded;
- right: a "Details" tab (identity, constants, every property with its usable models and the
  model chosen for it, quality badges, cautions, references with clickable DOIs) and a "Plot"
  tab (property vs T from the shipped reference curves, the selected model overlaid with its
  error).

Entries are loaded only when they become current (``MaterialCatalog.load_entry``, LRU cached).
Invalid models are never listed (``MaterialEntry.models()`` leaves them out).

The browser ends in ``entryChosen(LibrarySelection)``: emitted by ``chooseCurrent()`` (the
dialog's Add button, or a double click on a library leaf) for a shipped or user entry. The
Add-to-case code (06 section 3) connects to it.
"""

from __future__ import annotations

import html
import inspect
import logging
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QItemSelectionModel, Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QFrame,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QPushButton, QScrollArea, QSplitter, QTabWidget,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from foamflow.base.material.library import (CatalogItem, LibraryDataError, LibraryModel,
                                            MaterialEntry, default_catalog)
from foamflow.base.material.library.entry import (GROUP_CLASSIC, GROUP_LAYERS, GROUPS, LAYER_LABEL,
                                                  SOURCE_CLASSIC, SOURCE_USER)
from foamflow.base.material.library.evaluate import (PROPERTY_LABELS, curve_error, model_curves,
                                                     model_properties, reference_datasets)
from foamflow.view.theming import chart_style, status_colors
from foamflow.view.theming.live import onThemeChanged

log = logging.getLogger(__name__)

GROUP_MY_LIBRARY = 'My library'
SEARCH_DEBOUNCE_MS = 250
AUTO_EXPAND_LIMIT = 80          # expand every group when the filtered result is this small

KEY_ROLE = Qt.ItemDataRole.UserRole
GROUP_ROLE = Qt.ItemDataRole.UserRole + 1
MODEL_ROLE = Qt.ItemDataRole.UserRole + 2

PHASES = ('liquid', 'gas', 'supercritical', 'solid')
GRADE_FILTERS = (('Any grade', None), ('Reference', 'reference'), ('Good or better', 'good'),
                 ('Estimated or better', 'estimated'), ('Generic or better', 'generic'))
CATEGORY_LABELS = {'eos': 'density (equation of state)', 'thermo': 'heat capacity / enthalpy (thermo)',
                   'transport': 'viscosity and conductivity (transport)',
                   'liquid': 'liquidProperties (all properties)', 'saturation': 'saturation pressure',
                   'surfaceTension': 'surface tension', 'mechanical': 'mechanical (solidDisplacement)'}
CATEGORY_ORDER = ('eos', 'thermo', 'transport', 'liquid', 'saturation', 'surfaceTension', 'mechanical')
# Which property grades speak for a model category.
CATEGORY_GRADE_KEYS = {'eos': ('eos', 'rho'), 'thermo': ('thermo', 'cp'), 'transport': ('mu', 'kappa'),
                       'liquid': ('eos', 'mu', 'kappa', 'psat'), 'saturation': ('psat',),
                       'surfaceTension': ('sigma',), 'mechanical': ('E', 'mechanical')}
CONSTANT_LABELS = {'molWeight': 'Molar mass [kg/kmol]', 'Tc': 'Critical temperature [K]',
                   'pc': 'Critical pressure [Pa]', 'Tb': 'Normal boiling point [K]',
                   'Ttriple': 'Triple-point temperature [K]', 'ptriple': 'Triple-point pressure [Pa]',
                   'Tmin': 'Lowest temperature [K]', 'Tmax': 'Highest temperature [K]',
                   'rho': 'Density [kg/m³]', 'cp': 'Specific heat [J/(kg K)]',
                   'kappa': 'Thermal conductivity [W/(m K)]', 'omega': 'Acentric factor',
                   'Vc': 'Critical volume [m³/kmol]', 'Zc': 'Critical compressibility',
                   'hf298': 'Formation enthalpy at 298 K [J/kg]', 'emissivity': 'Emissivity',
                   'E': "Young's modulus [Pa]", 'nu': "Poisson's ratio", 'alphav': 'Thermal expansion [1/K]',
                   'Tmelt': 'Melting temperature [K]',
                   # FA-A30-5: the keys that showed as raw names without a unit
                   'pmax': 'Highest pressure [Pa]', 'pmin': 'Lowest pressure [Pa]',
                   'rhoc': 'Critical density [kg/m³]', 'kappa_Tref': 'Conductivity reference temperature [K]',
                   'TminPsat': 'Lowest saturation-pressure temperature [K]',
                   'xmin': 'Lowest composition fraction [-]', 'xmax': 'Highest composition fraction [-]',
                   'fractionBasis': 'Composition basis', 'referenceState': 'Reference state'}


def _grade_tone(grade: str | None) -> str:
    return {'reference': 'status.success.text', 'good': 'status.success.text',
            'estimated': 'status.warning.text', 'generic': 'status.warning.text',
            'low': 'status.danger.text'}.get(grade or '', 'status.muted.text')


def _fmt(v) -> str:
    if isinstance(v, bool):
        return 'yes' if v else 'no'
    if isinstance(v, float):
        return f'{v:.6g}'
    if isinstance(v, dict):
        return ', '.join(f'{k}: {_fmt(x)}' for k, x in v.items())
    if isinstance(v, (list, tuple)):
        if len(v) > 6:
            return f'[{len(v)} values]'
        return ', '.join(_fmt(x) for x in v)
    return str(v)


def _fmt_range(r) -> str:
    if not r:
        return '—'
    lo, hi = r
    return f'{lo:.6g}' if lo == hi else f'{lo:.6g} – {hi:.6g}'


def _fmt_p(p) -> str:
    if p is None:
        return '—'
    if isinstance(p, str):
        return p
    if isinstance(p, (tuple, list)):
        return f'{p[0]:.4g} – {p[1]:.4g} Pa'
    return f'{p:.6g} Pa'


def _fmt_err(e) -> str:
    return '—' if e is None else f'{e * 100:.3g} %'


def classic_key(item: CatalogItem) -> str:
    """The materials.yaml key of a classic catalog item (``classic:<key>``)."""
    return item.id.split(':', 1)[1] if item.id.startswith('classic:') else item.id


@dataclass(frozen=True)
class LibrarySelection:
    """What the browser hands to Add to case: one entry and the model chosen per property.

    ``models`` maps ``(phase, category)`` (phase None for saturation / surface tension) to a
    usable ``LibraryModel`` of ``entry``; ``fraction`` is the concentration for solutions.
    """
    item: CatalogItem
    entry: MaterialEntry
    models: dict = field(default_factory=dict)
    fraction: float | None = None

    @property
    def needs_compiler(self) -> bool:
        return any(m.needs_compiler for m in self.models.values())

    @property
    def model_keys(self) -> dict:
        return {k: m.key for k, m in self.models.items()}

    def model(self, category: str, phase: str | None = None) -> LibraryModel | None:
        return self.models.get((phase, category))


class MaterialLibraryBrowser(QWidget):
    """Category tree + search + filters on the left, details and plot on the right."""

    entryChosen = Signal(object)            # LibrarySelection (shipped / user entries)
    currentItemChanged = Signal(object)     # CatalogItem or None
    selectionChanged = Signal()             # tree selection changed (any leaf)
    modelsChanged = Signal()                # the model chosen for a property changed

    def __init__(self, parent=None, *, catalog=None, searchEdit: QLineEdit | None = None,
                 lockPhase: str | None = None, extraLeftWidget: QWidget | None = None,
                 classicNames=None):
        super().__init__(parent)
        self._catalog = catalog
        self._lockPhase = lockPhase
        self._classicNames = None if classicNames is None else set(classicNames)
        self._solverFamily: str | None = None
        self._solverFamilyResolved = False
        self._items: dict[tuple, CatalogItem] = {}          # key -> item, the filtered pool
        self._groupPools: dict[str, list[CatalogItem]] = {}
        self._groupNodes: dict[str, QTreeWidgetItem] = {}
        self._leafNodes: dict[tuple, QTreeWidgetItem] = {}
        self._current: CatalogItem | None = None
        self._entry: MaterialEntry | None = None
        self._fraction: float | None = None
        self._selected: dict[tuple, LibraryModel] = {}      # (phase, category) -> model
        self._userPicks: dict[tuple, str] = {}              # FA-A30-4: (phase, category) -> key the user checked
        self._refData = []
        self._updatingModels = False

        self._searchTimer = QTimer(self)
        self._searchTimer.setSingleShot(True)
        self._searchTimer.setInterval(SEARCH_DEBOUNCE_MS)
        self._searchTimer.timeout.connect(self.applyFiltersNow)

        self._buildUi(searchEdit, extraLeftWidget)
        self._connect()
        onThemeChanged(self, self._applyTheme)
        self.applyFiltersNow()
        self._showNothing()

    # ------------------------------------------------------------------ public API
    def catalog(self):
        if self._catalog is None:
            self._catalog = default_catalog()
        return self._catalog

    def searchEdit(self) -> QLineEdit:
        return self._search

    def tree(self) -> QTreeWidget:
        return self._tree

    def currentItem(self) -> CatalogItem | None:
        return self._current

    def currentEntry(self) -> MaterialEntry | None:
        return self._entry

    def selectedItems(self) -> list[CatalogItem]:
        out = []
        for node in self._tree.selectedItems():
            key = node.data(0, KEY_ROLE)
            if key is not None and tuple(key) in self._items:
                out.append(self._items[tuple(key)])
        return out

    def visibleItems(self) -> list[CatalogItem]:
        """The filtered pool (every item the tree offers, collapsed groups included)."""
        return list(self._items.values())

    def groupCounts(self) -> dict[str, int]:
        return {g: len(v) for g, v in self._groupPools.items()}

    def selection(self) -> LibrarySelection | None:
        """The current shipped/user entry with the chosen models, or None."""
        if self._current is None or self._entry is None or self._current.source == SOURCE_CLASSIC:
            return None
        return LibrarySelection(item=self._current, entry=self._entry, models=dict(self._selected),
                                fraction=self._fraction)

    def chooseCurrent(self) -> bool:
        """Emit ``entryChosen`` for the current library entry. False for classic/no entry."""
        sel = self.selection()
        if sel is None:
            return False
        self.entryChosen.emit(sel)
        return True

    def setSolverFamily(self, family: str | None):
        """Override the active solver family (tests, or a caller that knows it)."""
        self._solverFamily = family
        self._solverFamilyResolved = True
        self._updateSuitableLabel()
        if self._suitable.isChecked():
            self.applyFiltersNow()

    def solverFamily(self) -> str | None:
        if not self._solverFamilyResolved:
            self._solverFamilyResolved = True
            try:
                from foamflow.openfoam.feature_availability import solver_family
                self._solverFamily = solver_family()
            except Exception:                           # noqa: BLE001 - no case open
                log.debug('solver family unavailable', exc_info=True)
                self._solverFamily = None
        return self._solverFamily

    def setFilters(self, *, text: str | None = None, phase: str | None = '', minGrade: str | None = '',
                   precompiledOnly: bool | None = None, suitable: bool | None = None, pcm: bool | None = None):
        """Set several filters and apply them at once (no debounce)."""
        widgets = (self._search, self._phase, self._grade, self._precompiled, self._suitable, self._pcm)
        for w in widgets:
            w.blockSignals(True)
        try:
            if text is not None:
                self._search.setText(text)
            if phase != '':
                self._phase.setCurrentIndex(max(0, self._phase.findData(phase)))
            if minGrade != '':
                self._grade.setCurrentIndex(max(0, self._grade.findData(minGrade)))
            if precompiledOnly is not None:
                self._precompiled.setChecked(precompiledOnly)
            if suitable is not None:
                self._suitable.setChecked(suitable)
            if pcm is not None:
                self._pcm.setChecked(pcm)
        finally:
            for w in widgets:
                w.blockSignals(False)
        self.applyFiltersNow()

    def setClassicNames(self, names):
        """Offer only these classic materials (yaml keys), None for all; re-applies the filters."""
        self._classicNames = None if names is None else set(names)
        self.applyFiltersNow()

    def refresh(self):
        """Re-read the user library and the classic yaml, keep the filters and the current item."""
        current = self._current.key if self._current else None
        self.catalog().refresh()
        self.applyFiltersNow()
        if current is not None:
            self.selectKeys([current])

    def selectKeys(self, keys, *, makeCurrent: bool = True) -> int:
        """Select the leaves of these item keys (expanding their groups). Returns how many."""
        keys = [tuple(k) for k in keys]
        self._tree.blockSignals(True)
        try:
            self._tree.clearSelection()
            first = None
            n = 0
            for key in keys:
                node = self._leafFor(key)
                if node is None:
                    continue
                node.setSelected(True)
                first = first or node
                n += 1
            if first is not None and makeCurrent:
                self._tree.setCurrentItem(first, 0, QItemSelectionModel.SelectionFlag.NoUpdate)
                self._tree.scrollToItem(first)
        finally:
            self._tree.blockSignals(False)
        self._onCurrentChanged(self._tree.currentItem())
        self.selectionChanged.emit()
        return n

    def selectId(self, item_id: str, source: str | None = None) -> bool:
        item = self.catalog().get(item_id, source)
        return bool(item and self.selectKeys([item.key]))

    def openUserLibraryManager(self):
        """Open the "My library" manager (ml-uisave's ``UserLibraryDialog``) if it exists."""
        dialogClass = self._userLibraryDialogClass()
        if dialogClass is None:
            return None
        opener = inspect.getattr_static(dialogClass, 'openUserLibraryManager', None)
        if isinstance(opener, (staticmethod, classmethod)):
            dialog = dialogClass.openUserLibraryManager(self)
        else:
            dialog = dialogClass(self)
            result = dialog.openUserLibraryManager()
            dialog = result if result is not None and hasattr(result, 'finished') else dialog
        if dialog is not None and hasattr(dialog, 'finished'):
            dialog.finished.connect(lambda *_: self.refresh())
        else:
            self.refresh()
        self._userDialog = dialog
        return dialog

    # ------------------------------------------------------------------ UI
    def _buildUi(self, searchEdit, extraLeftWidget):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._splitter = QSplitter(Qt.Orientation.Horizontal, self)
        outer.addWidget(self._splitter)

        # left column -------------------------------------------------------------
        left = QWidget(self._splitter)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 4, 0)
        self._search = searchEdit or QLineEdit()
        self._search.setParent(left)
        self._search.setPlaceholderText(self.tr('Search name, alias, formula or CAS'))
        self._search.setClearButtonEnabled(True)
        lv.addWidget(self._search)

        filters = QGroupBox(self.tr('Filters'), left)
        filters.setObjectName('libraryFilters')
        ff = QFormLayout(filters)
        self._phase = QComboBox(filters)
        self._phase.setObjectName('libraryPhaseFilter')
        self._phase.addItem(self.tr('Any phase'), None)
        for ph in PHASES:
            self._phase.addItem(ph.capitalize(), ph)
        if self._lockPhase:
            self._phase.setCurrentIndex(max(0, self._phase.findData(self._lockPhase)))
            self._phase.setEnabled(False)
            self._phase.setToolTip(self.tr('Species of a mixture must share its phase.'))
        ff.addRow(self.tr('Phase'), self._phase)
        self._grade = QComboBox(filters)
        self._grade.setObjectName('libraryGradeFilter')
        for text, value in GRADE_FILTERS:
            self._grade.addItem(self.tr(text), value)
        ff.addRow(self.tr('Quality'), self._grade)
        self._precompiled = QCheckBox(self.tr('Precompiled models only'), filters)
        self._precompiled.setObjectName('libraryPrecompiledFilter')
        self._precompiled.setToolTip(self.tr('Hide entries that need a compiled thermophysical '
                                             'combination (foamCompile) to be used.'))
        ff.addRow(self._precompiled)
        self._suitable = QCheckBox(self.tr('Suitable for the active solver'), filters)
        self._suitable.setObjectName('librarySuitableFilter')
        ff.addRow(self._suitable)
        self._pcm = QCheckBox(self.tr('Phase-change materials (solidification / melting)'), filters)
        self._pcm.setObjectName('libraryPcmFilter')
        self._pcm.setToolTip(self.tr('Only entries with a cited melting temperature and heat of fusion and '
                                     'a liquid phase, usable in a solidification / melting region.'))
        ff.addRow(self._pcm)
        lv.addWidget(filters)

        self._tree = QTreeWidget(left)
        self._tree.setObjectName('libraryTree')
        self._tree.setHeaderLabels([self.tr('Material'), self.tr('Quality')])
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._tree.setUniformRowHeights(True)
        self._tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._tree.header().setStretchLastSection(False)
        self._tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        lv.addWidget(self._tree, 1)

        row = QHBoxLayout()
        self._count = QLabel(left)
        self._count.setObjectName('libraryCount')
        row.addWidget(self._count, 1)
        self._manageUser = QPushButton(self.tr('Manage My library…'), left)
        self._manageUser.setObjectName('manageUserLibrary')
        self._manageUser.setEnabled(self._userLibraryDialogClass() is not None)
        if not self._manageUser.isEnabled():
            self._manageUser.setToolTip(self.tr('The My library manager is not available in this build.'))
        row.addWidget(self._manageUser)
        lv.addLayout(row)
        if extraLeftWidget is not None:
            lv.addWidget(extraLeftWidget)

        # right column ------------------------------------------------------------
        self._tabs = QTabWidget(self._splitter)
        self._tabs.setObjectName('libraryTabs')
        self._buildDetails()
        self._buildPlot()
        self._splitter.setStretchFactor(0, 2)
        self._splitter.setStretchFactor(1, 3)
        self._splitter.setSizes([340, 520])

    def _buildDetails(self):
        scroll = QScrollArea(self._tabs)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        v = QVBoxLayout(page)

        self._title = QLabel(page)
        self._title.setObjectName('libraryTitle')
        self._title.setWordWrap(True)
        self._title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self._title)
        self._subtitle = QLabel(page)
        self._subtitle.setObjectName('librarySubtitle')
        self._subtitle.setWordWrap(True)
        v.addWidget(self._subtitle)

        self._constantsBox = QGroupBox(self.tr('Constants'), page)
        cl = QVBoxLayout(self._constantsBox)
        self._constants = QTableWidget(0, 2, self._constantsBox)
        self._constants.setObjectName('libraryConstants')
        self._constants.setHorizontalHeaderLabels([self.tr('Constant'), self.tr('Value')])
        self._constants.verticalHeader().setVisible(False)
        self._constants.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._constants.horizontalHeader().setStretchLastSection(True)
        self._constants.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._constants.setSizeAdjustPolicy(QTableWidget.SizeAdjustPolicy.AdjustToContents)
        cl.addWidget(self._constants)
        v.addWidget(self._constantsBox)

        self._pcmBox = QGroupBox(self.tr('Solid-liquid phase change'), page)
        pv = QVBoxLayout(self._pcmBox)
        self._pcmLabel = QLabel(self._pcmBox)
        self._pcmLabel.setObjectName('libraryPhaseChange')
        self._pcmLabel.setWordWrap(True)
        self._pcmLabel.setTextFormat(Qt.TextFormat.RichText)
        self._pcmLabel.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pv.addWidget(self._pcmLabel)
        v.addWidget(self._pcmBox)

        self._modelsBox = QGroupBox(self.tr('Properties and models'), page)
        ml = QVBoxLayout(self._modelsBox)
        frow = QHBoxLayout()
        self._fractionLabel = QLabel(self.tr('Concentration'), self._modelsBox)
        self._fractionCombo = QComboBox(self._modelsBox)
        self._fractionCombo.setObjectName('libraryFraction')
        frow.addWidget(self._fractionLabel)
        frow.addWidget(self._fractionCombo, 1)
        ml.addLayout(frow)
        self._modelsHint = QLabel(self.tr('The checked model of each property is the one Add to case '
                                          'uses; it defaults to the most accurate precompiled model '
                                          'within the 0.5 % tolerance.'), self._modelsBox)
        self._modelsHint.setWordWrap(True)
        ml.addWidget(self._modelsHint)
        self._models = QTreeWidget(self._modelsBox)
        self._models.setObjectName('libraryModels')
        self._models.setHeaderLabels([self.tr('Property / model'), self.tr('T range [K]'), self.tr('p'),
                                      self.tr('Max error'), self.tr('Build'), self.tr('Quality')])
        self._models.setRootIsDecorated(True)
        self._models.setUniformRowHeights(True)
        self._models.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._models.setMinimumHeight(220)
        ml.addWidget(self._models)
        v.addWidget(self._modelsBox)

        self._cautionsBox = QGroupBox(self.tr('Cautions'), page)
        cv = QVBoxLayout(self._cautionsBox)
        self._cautions = QLabel(self._cautionsBox)
        self._cautions.setObjectName('libraryCautions')
        self._cautions.setWordWrap(True)
        cv.addWidget(self._cautions)
        v.addWidget(self._cautionsBox)

        self._refsBox = QGroupBox(self.tr('References'), page)
        rv = QVBoxLayout(self._refsBox)
        self._refs = QLabel(self._refsBox)
        self._refs.setObjectName('libraryReferences')
        self._refs.setWordWrap(True)
        self._refs.setTextFormat(Qt.TextFormat.RichText)
        self._refs.setOpenExternalLinks(True)
        self._refs.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        rv.addWidget(self._refs)
        v.addWidget(self._refsBox)
        v.addStretch(1)

        scroll.setWidget(page)
        self._tabs.addTab(scroll, self.tr('Details'))

    def _buildPlot(self):
        page = QWidget(self._tabs)
        v = QVBoxLayout(page)
        controls = QGroupBox(self.tr('Curve'), page)
        form = QFormLayout(controls)
        self._plotData = QComboBox(controls)
        self._plotData.setObjectName('libraryPlotData')
        form.addRow(self.tr('Reference data'), self._plotData)
        self._plotProp = QComboBox(controls)
        self._plotProp.setObjectName('libraryPlotProperty')
        form.addRow(self.tr('Property'), self._plotProp)
        self._plotModel = QComboBox(controls)
        self._plotModel.setObjectName('libraryPlotModel')
        form.addRow(self.tr('Model'), self._plotModel)
        v.addWidget(controls)

        self._plot = None
        try:
            import pyqtgraph as pg
            self._plot = pg.PlotWidget(page)
            self._plot.setObjectName('libraryPlot')
            self._plot.showGrid(x=True, y=True, alpha=0.3)
            self._plot.addLegend(offset=(10, 10))
            self._plot.setLabel('bottom', 'T', units='K')
            self._plot.setMinimumHeight(260)
            v.addWidget(self._plot, 1)
        except Exception:                               # noqa: BLE001
            log.warning('pyqtgraph unavailable: the library plot is disabled', exc_info=True)
            v.addWidget(QLabel(self.tr('Plotting is unavailable (pyqtgraph missing).'), page), 1)
        self._plotError = QLabel(page)
        self._plotError.setObjectName('libraryPlotError')
        self._plotError.setWordWrap(True)
        v.addWidget(self._plotError)
        self._tabs.addTab(page, self.tr('Plot'))

    def _connect(self):
        self._search.textChanged.connect(lambda *_: self._searchTimer.start())
        self._phase.currentIndexChanged.connect(lambda *_: self.applyFiltersNow())
        self._grade.currentIndexChanged.connect(lambda *_: self.applyFiltersNow())
        self._precompiled.toggled.connect(lambda *_: self.applyFiltersNow())
        self._suitable.toggled.connect(self._suitableToggled)
        self._pcm.toggled.connect(lambda *_: self.applyFiltersNow())
        self._tree.itemExpanded.connect(self._populateGroup)
        self._tree.currentItemChanged.connect(lambda cur, _prev: self._onCurrentChanged(cur))
        self._tree.itemSelectionChanged.connect(self.selectionChanged.emit)
        self._tree.itemDoubleClicked.connect(self._onDoubleClicked)
        self._tree.customContextMenuRequested.connect(self._treeMenu)
        self._manageUser.clicked.connect(self.openUserLibraryManager)
        self._fractionCombo.currentIndexChanged.connect(self._fractionChanged)
        self._models.itemChanged.connect(self._modelItemChanged)
        self._plotData.currentIndexChanged.connect(lambda *_: self._fillPlotProperties())
        self._plotProp.currentIndexChanged.connect(lambda *_: self._fillPlotModels())
        self._plotModel.currentIndexChanged.connect(lambda *_: self._drawPlot())
        self._tabs.currentChanged.connect(lambda *_: self._drawPlot())

    def _applyTheme(self):
        self._title.setStyleSheet(f'font-size: 14pt; font-weight: 600; color: {status_colors.primary()};')
        self._subtitle.setStyleSheet(f'color: {status_colors.muted()};')
        self._cautions.setStyleSheet(f'color: {status_colors.warning()};')
        if self._plot is not None:
            chart_style.stylePlotWidget(self._plot, gridAlpha=0.3)   # LOOK-18
            self._drawPlot()                                         # series colours of the new theme
        if self._current is not None and self._entry is not None:
            # re-colour the badges; keep the concentration and the models the user chose
            fraction, chosen = self._fraction, [m.key for m in self._selected.values()]
            self._showItem(self._current)
            if fraction is not None and self._fractionCombo.findData(fraction) >= 0:
                self._fractionCombo.setCurrentIndex(self._fractionCombo.findData(fraction))
            for key in chosen:
                self.selectModel(key)

    def _suitableToggled(self, checked):
        self._updateSuitableLabel()
        self.applyFiltersNow()

    def _updateSuitableLabel(self):
        fam = self.solverFamily() if self._suitable.isChecked() or self._solverFamilyResolved else None
        if fam:
            self._suitable.setText(self.tr('Suitable for the active solver ({0})').format(fam))
            self._suitable.setToolTip('')
        else:
            self._suitable.setText(self.tr('Suitable for the active solver'))
            self._suitable.setToolTip(self.tr('No case solver family is known yet.'))

    # ------------------------------------------------------------------ filtering + tree
    def applyFiltersNow(self):
        self._searchTimer.stop()
        cat = self.catalog()
        text = self._search.text().strip()
        phase = self._lockPhase or self._phase.currentData()
        grade = self._grade.currentData()
        pc = self._precompiled.isChecked()
        suitable = self._suitable.isChecked()
        family = self.solverFamily() if suitable else None
        try:
            items = cat.filter(text=text or None, phase=phase or None, min_grade=grade or None,
                               precompiled_only=pc and not family,
                               pcm=True if self._pcm.isChecked() else None)
            if family:
                items = [i for i in items if self._isSuitable(i, family, pc)]
            if self._classicNames is not None:
                items = [i for i in items if i.source != SOURCE_CLASSIC
                         or classic_key(i) in self._classicNames]
        except Exception:                               # noqa: BLE001 - never break the dialog
            log.warning('library filter failed', exc_info=True)
            items = []
        self._rebuildTree(items, expandAll=bool(text) or len(items) <= AUTO_EXPAND_LIMIT)

    def _isSuitable(self, item: CatalogItem, family: str, pc: bool) -> bool:
        cat = self.catalog()
        if cat.suitable(item, family, precompiled_only=pc):
            return True
        # A solid region goes with any fluid solver (conjugate heat transfer).
        return 'solid' in item.phases and cat.suitable(item, 'solid', precompiled_only=pc)

    @staticmethod
    def _groupOf(item: CatalogItem) -> str:
        return GROUP_MY_LIBRARY if item.source == SOURCE_USER else item.group

    def _rebuildTree(self, items: list[CatalogItem], expandAll: bool):
        previous = self._current.key if self._current else None
        selected = [i.key for i in self.selectedItems()]
        self._items = {i.key: i for i in items}
        pools: dict[str, list[CatalogItem]] = {}
        for it in items:
            pools.setdefault(self._groupOf(it), []).append(it)
        order = [g for g in GROUPS if g in pools] + [g for g in pools if g not in GROUPS
                                                      and g != GROUP_MY_LIBRARY]
        order.append(GROUP_MY_LIBRARY)        # always shown: it leads to the My library manager
        self._groupPools = {g: pools.get(g, []) for g in order}

        self._tree.blockSignals(True)
        try:
            self._tree.clear()
            self._groupNodes.clear()
            self._leafNodes.clear()
            for g in order:
                pool = self._groupPools[g]
                node = QTreeWidgetItem(self._tree, [f'{g} ({len(pool)})', ''])
                node.setData(0, GROUP_ROLE, g)
                node.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                font = node.font(0)
                font.setBold(True)
                node.setFont(0, font)
                if pool:
                    node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                self._groupNodes[g] = node
            if expandAll:
                for g, node in self._groupNodes.items():
                    if self._groupPools[g]:
                        self._populateGroup(node)
                        node.setExpanded(True)
        finally:
            self._tree.blockSignals(False)
        total = len(items)
        self._count.setText(self.tr('{0} of {1} materials').format(total, len(self.catalog())))
        keep = [k for k in selected if k in self._items]
        if keep:
            self.selectKeys(keep)
        elif previous is not None and previous in self._items:
            self.selectKeys([previous])
        elif self._current is not None:
            self._onCurrentChanged(None)

    def _populateGroup(self, node: QTreeWidgetItem):
        g = node.data(0, GROUP_ROLE)
        if g is None or node.childCount() or not self._groupPools.get(g):
            return
        wasBlocked = self._tree.signalsBlocked()
        self._tree.blockSignals(True)
        try:
            leaves = []
            for it in self._groupPools[g]:
                label = it.name if it.name == it.id or it.source == SOURCE_CLASSIC else f'{it.name}  ·  {it.id}'
                leaf = QTreeWidgetItem([label, it.grade or ''])
                leaf.setData(0, KEY_ROLE, list(it.key))
                leaf.setToolTip(0, self._tooltip(it))
                leaf.setForeground(1, self._brush(_grade_tone(it.grade)))
                leaves.append(leaf)
                self._leafNodes[it.key] = leaf
            node.addChildren(leaves)
        finally:
            self._tree.blockSignals(wasBlocked)

    @staticmethod
    def _brush(token: str):
        from PySide6.QtGui import QBrush, QColor
        return QBrush(QColor(status_colors.token(token)))

    @staticmethod
    def _tooltip(it: CatalogItem) -> str:
        parts = [f'{it.name} ({it.id})', it.source_label, ', '.join(it.phases)]
        if it.T_range:
            parts.append(f'T {_fmt_range(it.T_range)} K')
        parts += list(it.labels)
        return '\n'.join(p for p in parts if p)

    def _leafFor(self, key: tuple) -> QTreeWidgetItem | None:
        if key in self._leafNodes:
            return self._leafNodes[key]
        item = self._items.get(key)
        if item is None:
            return None
        node = self._groupNodes.get(self._groupOf(item))
        if node is None:
            return None
        self._populateGroup(node)
        node.setExpanded(True)
        return self._leafNodes.get(key)

    def _onDoubleClicked(self, node, _col):
        key = node.data(0, KEY_ROLE)
        if key is None:
            if node.data(0, GROUP_ROLE) == GROUP_MY_LIBRARY and self._manageUser.isEnabled():
                self.openUserLibraryManager()
            return
        item = self._items.get(tuple(key))
        if item is not None and item.source != SOURCE_CLASSIC:
            self.chooseCurrent()

    def _treeMenu(self, pos):
        node = self._tree.itemAt(pos)
        if node is None or node.data(0, GROUP_ROLE) != GROUP_MY_LIBRARY:
            return
        menu = QMenu(self)
        act = menu.addAction(self.tr('Manage My library…'))
        act.setEnabled(self._manageUser.isEnabled())
        act.triggered.connect(self.openUserLibraryManager)
        menu.exec(self._tree.viewport().mapToGlobal(pos))

    @staticmethod
    def _userLibraryDialogClass():
        try:
            from foamflow.view.setup.materials.user_library_dialog import UserLibraryDialog
        except Exception:                               # noqa: BLE001 - ml-uisave not merged yet
            return None
        return UserLibraryDialog if hasattr(UserLibraryDialog, 'openUserLibraryManager') else None

    # ------------------------------------------------------------------ details
    def _onCurrentChanged(self, node):
        key = node.data(0, KEY_ROLE) if node is not None else None
        if key is None:
            group = node.data(0, GROUP_ROLE) if node is not None else None
            self._current = None
            self._entry = None
            self._selected = {}
            if group:
                self._showGroup(group)
            else:
                self._showNothing()
            self.currentItemChanged.emit(None)
            return
        item = self._items.get(tuple(key))
        if item is None or (self._current is not None and item.key == self._current.key
                            and self._entry is not None):
            return
        self._current = item
        self._showItem(item)
        self.currentItemChanged.emit(item)

    def _showNothing(self):
        self._title.setText(self.tr('Material library'))
        self._subtitle.setText(self.tr('Pick a material on the left. The search matches names, aliases, '
                                       'chemical formulas and CAS numbers.'))
        self._setDetailBoxesVisible(False)
        self._clearPlot()

    def _showGroup(self, group: str):
        n = len(self._groupPools.get(group, []))
        self._title.setText(group)
        extra = ''
        if group == GROUP_LAYERS:
            extra = self.tr(' These are ASHRAE layers and assemblies: kappa = thickness / R-value is a '
                            'layer-effective conductivity, not a bulk-solid property.')
        elif group == GROUP_MY_LIBRARY:
            extra = self.tr(' Materials you saved. Double-click this node to manage them.')
        elif group == GROUP_CLASSIC:
            extra = self.tr(' The FoamFlow classic database (single constant values).')
        self._subtitle.setText(self.tr('{0} materials match the filters.').format(n) + extra)
        self._setDetailBoxesVisible(False)
        self._clearPlot()

    def _setDetailBoxesVisible(self, on: bool):
        for w in (self._constantsBox, self._modelsBox, self._cautionsBox, self._refsBox):
            w.setVisible(on)
        if not on:
            self._pcmBox.setVisible(False)

    def _showItem(self, item: CatalogItem):
        try:
            entry = self.catalog().load_entry(item)
        except (LibraryDataError, KeyError, OSError, ValueError) as e:
            self._entry = None
            self._selected = {}
            self._title.setText(item.name)
            self._subtitle.setText(self.tr('This entry cannot be read: {0}').format(e))
            self._setDetailBoxesVisible(False)
            self._clearPlot()
            return
        if getattr(self, '_entry', None) is not entry:
            self._userPicks = {}
        self._entry = entry
        self._title.setText(html.escape(entry.name))
        bits = [entry.id, entry.source_label, entry.group, ', '.join(entry.phases)]
        if entry.formula_plain:
            bits.append(entry.formula_plain)
        if entry.cas:
            bits.append(f'CAS {entry.cas}')
        grade = entry.grade
        self._subtitle.setTextFormat(Qt.TextFormat.RichText)
        self._subtitle.setText(
            f'{html.escape("  ·  ".join(b for b in bits if b))}<br>'
            f'{self.tr("Overall quality")}: <b style="color:{status_colors.token(_grade_tone(grade))}">'
            f'{html.escape(grade)}</b>')
        self._setDetailBoxesVisible(True)
        self._fillConstants(entry)
        self._fillPhaseChange(entry)
        self._fillFractions(entry)
        self._fillModels()
        self._fillCautions(entry)
        self._fillReferences(entry)
        self._fillPlotData()

    def _fillConstants(self, entry: MaterialEntry):
        rows = []
        for k, v in entry.constants.items():
            if v is None or k in ('Tfreeze',) or (isinstance(v, (dict, list)) and not v):
                continue
            rows.append((CONSTANT_LABELS.get(k, k), _fmt(v)))
        self._constants.setRowCount(len(rows))
        for r, (k, v) in enumerate(rows):
            self._constants.setItem(r, 0, QTableWidgetItem(k))
            self._constants.setItem(r, 1, QTableWidgetItem(v))
        self._constantsBox.setVisible(bool(rows))
        self._constants.resizeRowsToContents()

    def _fillPhaseChange(self, entry: MaterialEntry):
        """The entry's solid/liquid block (PCM plan 5.3): the three values with unit, grade and references."""
        from foamflow.base.material.library import phase_change as PC
        sl = PC.solid_liquid(entry)
        if sl is None:
            self._pcmBox.setVisible(False)
            return
        esc = html.escape
        rows = []
        for prop, label, unit in (('Tsolidus', self.tr('Solidus temperature'), 'K'),
                                  ('Tliquidus', self.tr('Liquidus temperature'), 'K'),
                                  ('latentHeatFusion', self.tr('Latent heat of fusion'), 'J/kg')):
            v = getattr(sl, prop)
            if v is None:
                continue
            refs = ', '.join(sl.references.get(prop) or []) or self.tr('no citation')
            rows.append(f'<tr><td>{esc(label)}</td><td align="right"><b>{_fmt(v)}</b> {unit}</td>'
                        f'<td>&nbsp;{esc(str(sl.quality.get(prop, "")))}</td><td>&nbsp;{esc(refs)}</td></tr>')
        lines = [f'<table cellspacing="4">{"".join(rows)}</table>']
        if sl.isothermal:
            lines.append(esc(self.tr('Isothermal melting: the solidus and liquidus coincide.')))
        if not sl.complete:
            lines.append(esc(self.tr('The block is incomplete: it cannot be used in a solidification / melting region.')))
        lines += [esc(c) for c in sl.cautions]
        self._pcmLabel.setText('<br>'.join(lines))
        self._pcmBox.setVisible(True)

    def _fillFractions(self, entry: MaterialEntry):
        fractions = entry.fractions
        self._fractionCombo.blockSignals(True)
        self._fractionCombo.clear()
        for x in fractions:
            basis = entry.fraction_basis or ''
            self._fractionCombo.addItem(f'x = {x:g} {basis}'.strip(), x)
        self._fractionCombo.blockSignals(False)
        self._fraction = fractions[0] if fractions else None
        self._fractionLabel.setVisible(bool(fractions))
        self._fractionCombo.setVisible(bool(fractions))

    def _fractionChanged(self, *_):
        self._fraction = self._fractionCombo.currentData()
        self._fillModels()
        self._fillPlotData()

    def _modelGroups(self) -> dict[tuple, list[LibraryModel]]:
        groups: dict[tuple, list[LibraryModel]] = {}
        if self._entry is None:
            return groups
        for m in self._entry.models(fraction=self._fraction):     # usable only (never invalid ones)
            if self._fraction is not None and m.fraction not in (None, self._fraction):
                continue
            groups.setdefault((m.phase, m.category), []).append(m)
        phase_rank = {p: i for i, p in enumerate(('liquid', 'gas', 'supercritical', 'solid', None))}
        cat_rank = {c: i for i, c in enumerate(CATEGORY_ORDER)}
        return dict(sorted(groups.items(), key=lambda kv: (phase_rank.get(kv[0][0], 9),
                                                           cat_rank.get(kv[0][1], 9))))

    def _fillModels(self):
        entry = self._entry
        self._updatingModels = True
        self._models.clear()
        self._selected = {}
        try:
            groups = self._modelGroups()
            pgrades = entry.property_grades if entry else {}
            for (phase, category), models in groups.items():
                choice = None
                try:
                    choice = entry.best_model(category, phase, fraction=self._fraction, T_window=getattr(self, '_window', None))
                except Exception:                       # noqa: BLE001
                    log.debug('best_model failed', exc_info=True)
                chosen = choice.model if choice is not None else models[0]
                if chosen.form in ('rhoTabulated', 'hTabulated', 'tabulated'):
                    # ml-forms: Add to case stores a Table set only when the user ticks one of its models
                    alt = [m for m in models if m.form not in ('rhoTabulated', 'hTabulated', 'tabulated')]
                    if alt:
                        chosen = min(alt, key=lambda m: (not m.precompiled, m.meets_tolerance is not True,
                                                         m.max_rel_err if m.max_rel_err is not None else 9e9))
                _pick = next((m for m in models if m.key == self._userPicks.get((phase, category))
                              and m.usable and (getattr(self, '_window', None) is None
                                                or m.covers(*self._window))), None)
                if _pick is not None:           # FA-A30-4: a model the user checked stays while it is usable
                    chosen = _pick
                self._selected[(phase, category)] = chosen
                head = f'{(phase or "").capitalize()} · {CATEGORY_LABELS.get(category, category)}'.lstrip(' ·')
                grades = [f'{k}: {pgrades[k]}' for k in CATEGORY_GRADE_KEYS.get(category, ()) if pgrades.get(k)]
                parent = QTreeWidgetItem(self._models, [head, '', '', '', '', ', '.join(grades) or entry.grade])
                parent.setFirstColumnSpanned(False)
                font = parent.font(0)
                font.setBold(True)
                parent.setFont(0, font)
                parent.setFlags(Qt.ItemFlag.ItemIsEnabled)
                tone = (pgrades.get(CATEGORY_GRADE_KEYS.get(category, ('',))[0]) or entry.grade)
                parent.setForeground(5, self._brush(_grade_tone(tone)))
                models = sorted(models, key=lambda m: (m.key != chosen.key, not m.precompiled,
                                                       m.max_rel_err if m.max_rel_err is not None else 9e9))
                for m in models:
                    err = _fmt_err(m.max_rel_err)
                    pe = m.property_errors()
                    if pe and len(pe) > 1:
                        err = ', '.join(f'{k} {_fmt_err(v)}' for k, v in pe.items())
                    build = self.tr('precompiled') if m.precompiled else self.tr('needs compiler')
                    if m.not_in_v13:
                        build = self.tr('not in v13')
                    tol = '' if m.meets_tolerance is None else (
                        self.tr('within 0.5 %') if m.meets_tolerance else self.tr('outside 0.5 %'))
                    leaf = QTreeWidgetItem(parent, [m.form, _fmt_range(m.T_range), _fmt_p(m.p), err,
                                                    build, tol])
                    leaf.setData(0, MODEL_ROLE, m.key)
                    leaf.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                                  | Qt.ItemFlag.ItemIsSelectable)
                    leaf.setCheckState(0, Qt.CheckState.Checked if m.key == chosen.key
                                       else Qt.CheckState.Unchecked)
                    if not m.precompiled:
                        leaf.setForeground(4, self._brush('status.warning.text'))
                    if m.meets_tolerance is False:
                        leaf.setForeground(5, self._brush('status.warning.text'))
                    from foamflow.base.material.library import addcase as _ac
                    use = _ac.form_use(m.form)
                    why = _ac.NOT_OFFERED_WHY.get(m.form, '')
                    tip = [f'{m.key} (v13: {m.v13_name})', self.tr('Add to case: {0}').format(use)
                           + (f' ({why})' if use == _ac.NOT_OFFERED_USE and why else '')] + m.notes
                    leaf.setToolTip(0, '\n'.join(tip))
                parent.setExpanded(len(groups) <= 4)
            if not groups:
                QTreeWidgetItem(self._models, [self._noModelsText(), '', '', '', '', ''])
        finally:
            self._updatingModels = False
        self._models.header().resizeSections(QHeaderView.ResizeMode.ResizeToContents)
        self.modelsChanged.emit()

    def _noModelsText(self) -> str:
        e = self._entry
        if e is not None and e.category == 'fluid/humid-air':
            return self.tr('No fitted models: humid air is built at add time from its (p, T, RH) grid.')
        if e is not None and e.category == 'fluid/generic':
            return self.tr('No models: generic handbook constants only (rho, cp, kappa).')
        return self.tr('No usable models.')

    def _modelItemChanged(self, leaf: QTreeWidgetItem, column: int):
        if self._updatingModels or column != 0 or self._entry is None:
            return
        key = leaf.data(0, MODEL_ROLE)
        if key is None:
            return
        parent = leaf.parent()
        self._updatingModels = True
        try:
            if leaf.checkState(0) == Qt.CheckState.Checked:
                for i in range(parent.childCount()):
                    sib = parent.child(i)
                    if sib is not leaf:
                        sib.setCheckState(0, Qt.CheckState.Unchecked)
                model = self._entry.model(key)
                if model is not None and model.usable:
                    self._selected[(model.phase, model.category)] = model
                    self._userPicks[(model.phase, model.category)] = key
            else:
                leaf.setCheckState(0, Qt.CheckState.Checked)     # one model per property, always
        finally:
            self._updatingModels = False
        self._fillPlotModels()
        self._fillCautions(self._entry)  # FF-0853 (3): the compiler caution follows the pick
        self.modelsChanged.emit()

    def selectModel(self, key: str) -> bool:
        """Make the model with this key the chosen one of its property (invalid keys refused)."""
        if self._entry is None:
            return False
        model = self._entry.model(key)
        if model is None or not model.usable:
            return False
        for i in range(self._models.topLevelItemCount()):
            parent = self._models.topLevelItem(i)
            for j in range(parent.childCount()):
                leaf = parent.child(j)
                if leaf.data(0, MODEL_ROLE) == key:
                    leaf.setCheckState(0, Qt.CheckState.Checked)
                    return True
        return False

    def listedModelKeys(self) -> list[str]:
        out = []
        for i in range(self._models.topLevelItemCount()):
            parent = self._models.topLevelItem(i)
            for j in range(parent.childCount()):
                key = parent.child(j).data(0, MODEL_ROLE)
                if key:
                    out.append(key)
        return out

    def _fillCautions(self, entry: MaterialEntry):
        cautions = list(entry.cautions)
        if entry.category == 'solid/layer' and not any(LAYER_LABEL in c for c in cautions):
            cautions.append(LAYER_LABEL)
        if self._selected and any(m.needs_compiler for m in self._selected.values()):
            cautions.append(self.tr('a chosen model needs a compiled thermophysical combination '
                                    '(foamCompile) before the solver can use it'))
        self._cautions.setText('\n'.join(f'• {c}' for c in cautions))
        self._cautionsBox.setVisible(bool(cautions))
        self._cautionsBox.setTitle(self.tr('Cautions ({0})').format(len(cautions)))

    def _fillReferences(self, entry: MaterialEntry):
        rows = []
        for ref in entry.references:
            text = html.escape(ref.citation)
            if ref.doi:
                doi = html.escape(ref.doi)
                text += f' <a href="https://doi.org/{doi}">doi:{doi}</a>'
            rows.append(f'<li><i>{html.escape(ref.role)}</i>: {text}</li>')
        for role, note in entry.reference_notes.items():
            rows.append(f'<li><i>{html.escape(role)}</i>: {html.escape(note)}</li>')
        src = entry.source_info or {}
        if not rows and src.get('tool'):
            rows.append(f'<li>{html.escape(str(src.get("tool")))}</li>')
        self._refs.setText(f'<ul style="margin-left:-20px">{"".join(rows)}</ul>' if rows
                           else self.tr('No references recorded.'))
        self._refsBox.setVisible(True)

    # ------------------------------------------------------------------ plot
    def _clearPlot(self):
        self._refData = []
        for combo in (self._plotData, self._plotProp, self._plotModel):
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
        if self._plot is not None:
            self._plot.clear()
        self._plotError.setText('')

    def _fillPlotData(self):
        entry = self._entry
        self._clearPlot()
        if entry is None:
            return
        self._refData = reference_datasets(entry)
        self._plotData.blockSignals(True)
        for i, ds in enumerate(self._refData):
            if self._fraction is not None and ds.fraction is not None and abs(ds.fraction - self._fraction) > 1e-9:
                continue
            self._plotData.addItem(ds.label, i)
        if not self._plotData.count():
            self._plotData.addItem(self.tr('none shipped (models only)'), None)
        self._plotData.blockSignals(False)
        self._fillPlotProperties()

    def _dataset(self):
        i = self._plotData.currentData()
        return self._refData[i] if i is not None and 0 <= i < len(self._refData) else None

    def _fillPlotProperties(self):
        ds = self._dataset()
        props = []
        if ds is not None:
            props = [p for p in PROPERTY_LABELS if p in ds.fields]
        for m in self._plotCandidates(ds):
            for p in model_properties(m):
                if p not in props and p in PROPERTY_LABELS:
                    props.append(p)
        props.sort(key=list(PROPERTY_LABELS).index)
        current = self._plotProp.currentData()
        self._plotProp.blockSignals(True)
        self._plotProp.clear()
        for p in props:
            self._plotProp.addItem(PROPERTY_LABELS[p][0], p)
        if current is not None and self._plotProp.findData(current) >= 0:
            self._plotProp.setCurrentIndex(self._plotProp.findData(current))
        self._plotProp.blockSignals(False)
        self._fillPlotModels()

    def _plotCandidates(self, ds) -> list[LibraryModel]:
        if self._entry is None:
            return []
        out = []
        for (phase, _cat), models in self._modelGroups().items():
            if ds is not None and ds.phase and phase not in (None, ds.phase):
                continue
            out.extend(models)
        return out

    def _fillPlotModels(self):
        ds = self._dataset()
        prop = self._plotProp.currentData()
        self._plotModel.blockSignals(True)
        self._plotModel.clear()
        self._plotModel.addItem(self.tr('(no model)'), None)
        chosenIndex = 0
        for m in self._plotCandidates(ds):
            if prop not in model_properties(m):
                continue
            chosen = self._selected.get((m.phase, m.category))
            label = f'{m.phase + "." if m.phase else ""}{m.form}'
            if chosen is not None and chosen.key == m.key:
                label += self.tr('  (chosen)')
            self._plotModel.addItem(label, m.key)
            if chosen is not None and chosen.key == m.key and not chosenIndex:
                chosenIndex = self._plotModel.count() - 1
        self._plotModel.setCurrentIndex(chosenIndex)
        self._plotModel.blockSignals(False)
        self._drawPlot()

    def plotState(self) -> dict:
        """What the plot shows (for tests): data label, property, model key, curves drawn."""
        items = self._plot.getPlotItem().listDataItems() if self._plot is not None else []
        return {'data': self._plotData.currentText(), 'property': self._plotProp.currentData(),
                'model': self._plotModel.currentData(), 'curves': [i.name() for i in items],
                'error': self._plotError.text()}

    def _drawPlot(self):
        if self._plot is None:
            return
        self._plot.clear()
        self._plotError.setText('')
        prop = self._plotProp.currentData()
        if self._entry is None or prop is None:
            return
        ds = self._dataset()
        name, unit = PROPERTY_LABELS.get(prop, (prop, ''))
        self._plot.setLabel('left', name, units=unit)
        dataColor = chart_style.referenceColor()
        T_plot = None
        if ds is not None and prop in ds.fields:
            y = ds.fields[prop]
            ok = np.isfinite(y) & np.isfinite(ds.T)
            if ok.any():
                self._plot.plot(ds.T[ok], y[ok], pen=None, symbol='o', symbolSize=4,
                                symbolBrush=dataColor, symbolPen=None, name=self.tr('library data'))
                T_plot = ds.T[ok]
        key = self._plotModel.currentData()
        model = self._entry.model(key) if key else None
        if model is None or not model.usable:
            if T_plot is None:
                self._plotError.setText(self.tr('No data to plot.'))
            return
        p = ds.p if ds is not None else None
        if model.T_range and model.T_range[1] > model.T_range[0]:
            lo, hi = model.T_range
        elif T_plot is not None:
            lo, hi = float(T_plot.min()), float(T_plot.max())
        else:
            lo, hi = 200.0, 400.0
        T = np.linspace(lo, hi, 300)
        y = model_curves(model, T, p=p, constants=self._entry.constants).get(prop)
        if y is not None and np.isfinite(y).any():
            self._plot.plot(T, y, pen=chart_style.seriesPen(0), name=f'{model.form}')
        texts = []
        if model.max_rel_err is not None:
            texts.append(self.tr('library max error {0}').format(_fmt_err(model.max_rel_err)))
        if ds is not None and prop in ds.fields:
            err = curve_error(model, prop, ds.T, ds.fields[prop], p=p, constants=self._entry.constants)
            if err is not None:
                texts.append(self.tr('against this curve: max {0}, rms {1} over {2} points')
                             .format(_fmt_err(err[0]), _fmt_err(err[1]), err[2]))
        if model.form == 'janaf' and ds is not None:
            texts.append(self.tr('janaf is the ideal-gas cp0; the data are the real fluid at this pressure'))
        if model.needs_compiler:
            texts.append(self.tr('needs a compiled combination'))
        self._plotError.setText(' · '.join(texts))


def setOperatingWindow(browser, window):
    """Add to case (06 section 3, D3): the (Tmin, Tmax) window the default model is chosen over, or None."""
    browser._window = None if window is None else (float(window[0]), float(window[1]))
    if getattr(browser, "_entry", None) is not None:
        browser._fillModels()

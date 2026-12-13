#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QDialog, QListWidgetItem

from foamflow.base.material.database import materialsBase
from foamflow.base.material.material import Phase, MaterialType
from foamflow.commands import session
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from widgets.async_message_box import AsyncMessageBox
from .material_add_dialog_ui import Ui_MaterialAddDialog
from .material_database_dialog import MaterialDatabaseDialog
from .new_material_controls import NewMaterialControls

class MaterialItem(QListWidgetItem):
    def __init__(self, listWidget, name: str, phase):
        super().__init__(f'{name} ({MaterialDB.getPhaseText(phase)})', listWidget)

        self._name = name
        self._textForFilter = name.lower()
        self._phase = phase

    def name(self):
        return self._name

    def phase(self):
        return self._phase

    def filter(self, text):
        self.setHidden(text not in self._textForFilter and not self.isSelected())


class MaterialAddDialog(QDialog):
    def __init__(self, parent, mixture=None):
        super().__init__(parent)
        self._ui = Ui_MaterialAddDialog()
        self._ui.setupUi(self)

        self._type = MaterialType.NONMIXTURE if mixture is None else MaterialType.SPECIE
        self._mixture = mixture
        self._added = None

        self._ui.createMixture.setVisible(ModelsDB.isSpeciesModelOn() and self._type != MaterialType.SPECIE)
        self._newMaterial = NewMaterialControls.attach(self, self._ui.horizontalLayout_2, self._type == MaterialType.NONMIXTURE, self._blankMaterialCreated)  # GG-228
        self._connectSignalsSlots()
        self._setUpLibraryBrowser()  # runs _load(), then embeds the library browser (06 section 2)

    def result(self):
        return self._type, self._added

    def _connectSignalsSlots(self):
        self._ui.manageDatabase.clicked.connect(self._openMaterialDatabaseDialog)
        self._ui.filter.textChanged.connect(self._filterChanged)
        self._ui.list.itemSelectionChanged.connect(self._selectionChanged)
        self._ui.createMixture.clicked.connect(self._createMixture)
        self._ui.addMaterials.clicked.connect(self._addMaterials)

    def _load(self):
        phase = None if self._mixture is None else MaterialDB.getPhase(self._mixture).value

        self._ui.list.clear()
        for name, values in materialsBase.getMaterials().items():
            if phase is None or values['phase'] == phase:
                MaterialItem(self._ui.list, name, Phase(values['phase']))

    def _selectionChanged(self):
        if self._ui.list.selectedItems():
            self._ui.createMixture.setEnabled(True)
            self._ui.addMaterials.setEnabled(True)
        else:
            self._ui.createMixture.setEnabled(False)
            self._ui.addMaterials.setEnabled(False)

    def _openMaterialDatabaseDialog(self):
        self._dialog = MaterialDatabaseDialog(self)
        self._dialog.accepted.connect(self._load)
        self._dialog.open()

    def _filterChanged(self):
        filterText = self._ui.filter.text().lower()
        for i in range(self._ui.list.count()):
            self._ui.list.item(i).filter(filterText)

    @qasync.asyncSlot()
    async def _createMixture(self):
        materials = self._ui.list.selectedItems()
        if len(materials) == 0:
            return

        species = []
        for item in materials:
            if item.phase() == Phase.SOLID:
                await AsyncMessageBox().information(self, self.tr('Selection Error'),
                                                    self.tr('Only fluid materials can be mixed.'))
                return

            if item.phase() != materials[0].phase():
                await AsyncMessageBox().information(self, self.tr('Selection Error'),
                                                    self.tr('Only materials of the same phase can be mixed.'))
                return

            species.append(item.name())

        # S3-2: materials.mixture.create writes the mixture; the first name is its primary specie
        self._added = session().call('materials.mixture.create', {'names': species})['mids']

        self._type = MaterialType.MIXTURE

        self.accept()

    def _addMaterials(self):
        materials = self._ui.list.selectedItems()
        if len(materials) == 0:
            return

        self._added = []

        # S3-2: materials.add writes every chosen material (or specie of the mixture) in one transaction
        if self._type in (MaterialType.NONMIXTURE, MaterialType.SPECIE):
            params = {'names': [item.name() for item in materials]}
            if self._type == MaterialType.SPECIE:
                params['mixture'] = self._mixture

            self._added = session().call('materials.add', params)['mids']

        self.accept()

    def _blankMaterialCreated(self, mid: str):
        """GG-228: a blank material made by New Material, reported like an add."""
        self._type = MaterialType.NONMIXTURE
        self._added = [mid]
        self.accept()

    # ------------------------------------------------------------------ library browser
    # planning/material_library/06_INTEGRATION_PLAN.md section 2. The classic list
    # (`list`) and its add path stay as they were (decision D2): the list moves into
    # the browser's left column as "FoamFlow classic (quick add)" and its selection is
    # kept in step with the classic leaves of the tree. Shipped and user entries end
    # in `libraryBrowser().entryChosen(LibrarySelection)`; Add to case (06 section 3)
    # connects to it, adds the material and calls `acceptLibraryAdd(mids)`.
    def _setUpLibraryBrowser(self):
        from PySide6.QtWidgets import QGroupBox, QVBoxLayout
        from .material_library_browser import MaterialLibraryBrowser

        self._load()
        self._syncingLibrary = False
        self._classicNames = self._classicNameMap()
        phase = None if self._mixture is None else MaterialDB.getPhase(self._mixture).value

        classicBox = QGroupBox(self.tr('FoamFlow classic (quick add)'), self)
        classicBox.setObjectName('classicQuickAdd')
        box = QVBoxLayout(classicBox)
        box.setContentsMargins(6, 6, 6, 6)
        self._ui.verticalLayout.removeWidget(self._ui.filter)
        self._ui.verticalLayout.removeWidget(self._ui.list)
        box.addWidget(self._ui.list)
        self._ui.list.setMaximumHeight(140)

        self._browser = MaterialLibraryBrowser(self, searchEdit=self._ui.filter, lockPhase=phase,
                                               extraLeftWidget=classicBox,
                                               classicNames=set(self._classicNames))
        self._browser.setObjectName('materialLibraryBrowser')
        self._ui.verticalLayout.insertWidget(1, self._browser, 1)
        self._ui.label.setText(self.tr('Select a material from the library'))
        self.setWindowTitle(self.tr('Add Material'))
        self.resize(1120, 760)

        self._browser.selectionChanged.connect(self._librarySelectionChanged)
        self._browser.currentItemChanged.connect(lambda *_: self._updateLibraryButtons())
        self._ui.list.itemSelectionChanged.connect(self._classicListSelectionChanged)
        self._ui.addMaterials.clicked.connect(self._addLibraryEntry)
        self._ui.manageDatabase.clicked.connect(self._watchMaterialDatabaseDialog); self._addToCase = _addToCaseController(self)  # Add to case (06 section 3)

    def libraryBrowser(self):
        """The embedded `MaterialLibraryBrowser` (connect to its `entryChosen`)."""
        return self._browser

    def acceptLibraryAdd(self, mids, materialType=None):
        """Called by Add to case once it has written the library material(s): report like an add."""
        if materialType is None:
            materialType = MaterialType.SPECIE if self._mixture is not None else MaterialType.NONMIXTURE
        self._type = materialType
        self._added = list(mids)
        self.accept()

    def libraryAddAvailable(self) -> bool:
        """True once something (Add to case) is connected to `entryChosen`."""
        from PySide6.QtCore import QMetaMethod
        return self._browser.isSignalConnected(QMetaMethod.fromSignal(self._browser.entryChosen))

    def _classicListNames(self):
        return {self._ui.list.item(i).name() for i in range(self._ui.list.count())}

    def _classicNameMap(self) -> dict:
        """materials.yaml key (the catalog's ``classic:<key>``) -> the list names of its phases.

        The list holds one row per phase, named by the phase's ``name`` (``water`` is
        ``waterLiquid`` and ``waterVapor``, ``calcite`` is ``CaCO3``). Keys with no row in
        this list (another phase than the mixture's) are left out.
        """
        listed = self._classicListNames()
        try:
            raw = materialsBase.getRawData()
        except Exception:                # noqa: BLE001 - no database path: names are the keys
            raw = {}
        out = {}
        for key, values in (raw or {}).items():
            if not isinstance(values, dict):
                continue
            names = [values[ph].get('name', key) for ph in ('liquid', 'gas', 'solid')
                     if isinstance(values.get(ph), dict)]
            names = [n for n in names if n in listed]
            if names:
                out[str(key)] = names
        for name in listed:
            if not any(name in names for names in out.values()):
                out.setdefault(name, [name])
        return out

    def _listNamesFor(self, keys) -> set:
        """The list names of these classic keys; one phase only when the browser filters a phase."""
        phase = self._browser._lockPhase or self._browser._phase.currentData()
        out = set()
        for key in keys:
            names = self._classicNames.get(key, [])
            if phase and len(names) > 1:
                names = [n for n in names if materialsBase.getMaterials().get(n, {}).get('phase') == phase] or names
            out.update(names)
        return out

    def _librarySelectionChanged(self):
        if self._syncingLibrary:
            return
        from .material_library_browser import classic_key
        names = self._listNamesFor(classic_key(it) for it in self._browser.selectedItems()
                                   if it.source == 'classic')
        self._syncingLibrary = True
        try:
            for i in range(self._ui.list.count()):
                item = self._ui.list.item(i)
                if item.isSelected() != (item.name() in names):
                    item.setSelected(item.name() in names)
        finally:
            self._syncingLibrary = False
        self._updateLibraryButtons()

    def _classicListSelectionChanged(self):
        if self._syncingLibrary:
            return
        selected = {item.name() for item in self._ui.list.selectedItems()}
        keys = [('classic', f'classic:{key}') for key, names in self._classicNames.items()
                if selected.intersection(names)]
        self._syncingLibrary = True
        try:
            if keys or any(it.source == 'classic' for it in self._browser.selectedItems()):
                self._browser.selectKeys(keys)
        finally:
            self._syncingLibrary = False
        self._updateLibraryButtons()

    def _updateLibraryButtons(self):
        if self._ui.list.selectedItems():
            self._ui.addMaterials.setToolTip('')
            return                       # the classic path: `_selectionChanged` owns the buttons
        libraryEntry = self._browser.selection() is not None
        available = libraryEntry and self.libraryAddAvailable()
        self._ui.addMaterials.setEnabled(available)
        self._ui.createMixture.setEnabled(False)
        if libraryEntry and not available:
            self._ui.addMaterials.setToolTip(self.tr('Adding library entries to the case is not available '
                                                     'yet; FoamFlow classic materials can be added.'))
        else:
            self._ui.addMaterials.setToolTip('')

    def _addLibraryEntry(self):
        if self._ui.list.selectedItems() or self._added is not None:
            return                       # handled by `_addMaterials` (classic)
        self._browser.chooseCurrent()

    def _watchMaterialDatabaseDialog(self):
        dialog = getattr(self, '_dialog', None)
        if dialog is not None:
            dialog.accepted.connect(self._refreshLibraryBrowser)

    def _refreshLibraryBrowser(self):
        self._browser.catalog().refresh()
        self._classicNames = self._classicNameMap()
        self._browser.setClassicNames(set(self._classicNames))


def _addToCaseController(dialog):
    from .material_add_case import AddToCaseController
    return AddToCaseController(dialog)


# ---------------------------------------------------------------------- GW.6 (materials/02_material_add)
# Widget decision out_D1 materials/02_material_add (adopt, Fable; owner approved 2026-12-07):
# - Phase and Quality on one row; the three check-box filters in a collapsed "More filters";
# - the tree takes the remaining height of the left column; "FoamFlow classic (quick add)"
#   is a collapsed section under it (its list and the tree stay in step as before);
# - the Operating window sits in the right pane under Details / Plot;
# - Manage Database joins the bottom button row without the default highlight, Add Material(s)
#   is the default button; the blank-material phase combo is labelled "Blank material:".
# Every widget is moved, not rebuilt: object names, signals and the add / create paths are unchanged.
# Added after the last cited line of this file (FF-H712).
def _regroupMaterialAddDialog(self):
    from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup

    browser = self._browser

    # filters: Phase + Quality on one row, the check boxes under "More filters"
    filters = browser.findChild(QGroupBox, 'libraryFilters')
    ff = filters.layout()
    phaseRow = ff.takeRow(browser._phase)
    gradeRow = ff.takeRow(browser._grade)
    checks = [browser._precompiled, browser._suitable, browser._pcm]
    for box in checks:
        ff.takeRow(box)
    row = QWidget(filters)
    row.setObjectName('libraryPhaseQualityRow')
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 0)
    for taken, combo in ((phaseRow, browser._phase), (gradeRow, browser._grade)):
        label = taken.labelItem.widget() if taken.labelItem is not None else None
        if label is not None:
            h.addWidget(label)
        h.addWidget(combo, 1)
    ff.addRow(row)
    more = CollapsibleGroup(self.tr('More filters'), 'libraryMoreFilters', filters)
    body = QWidget()
    v = QVBoxLayout(body)
    v.setContentsMargins(0, 0, 0, 0)
    for box in checks:
        v.addWidget(box)
    more.setBodyWidget(body)
    ff.addRow(more)

    # classic quick-add list: a collapsed section under the tree
    classicBox = self.findChild(QGroupBox, 'classicQuickAdd')
    left = browser._tree.parentWidget()
    lv = left.layout()
    lv.removeWidget(classicBox)
    classic = CollapsibleGroup(self.tr('FoamFlow classic (quick add)'), 'classicQuickAddSection', left)
    classicBox.setTitle('')
    classicBox.setFlat(True)
    classicBox.setStyleSheet('QGroupBox#classicQuickAdd { border: 0; margin-top: 0; padding: 0; }')
    classic.setBodyWidget(classicBox)
    lv.addWidget(classic)

    # operating window: right pane, under Details / Plot
    window = self.findChild(QGroupBox, 'operatingWindowBox')
    if window is not None:
        splitter = browser._splitter
        index = splitter.indexOf(browser._tabs)
        right = QWidget()
        right.setObjectName('libraryRightPane')
        rv = QVBoxLayout(right)
        rv.setContentsMargins(4, 0, 0, 0)
        splitter.insertWidget(index, right)
        self._ui.verticalLayout.removeWidget(window)
        rv.addWidget(browser._tabs, 1)
        rv.addWidget(window)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([400, 680])

    # bottom row: Manage Database first, then Blank material + New Material
    bottom = self._ui.horizontalLayout_2
    self._ui.horizontalLayout.removeWidget(self._ui.manageDatabase)
    self._ui.manageDatabase.setParent(self._ui.widget)
    bottom.insertWidget(0, self._ui.manageDatabase)
    self._ui.manageDatabase.setAutoDefault(False)
    self._ui.manageDatabase.setDefault(False)
    self._ui.cancel.setAutoDefault(False)
    self._ui.addMaterials.setDefault(True)
    blank = QLabel(self.tr('Blank material:'), self._newMaterial)
    blank.setObjectName('newMaterialLabel')
    blank.setBuddy(self._newMaterial.phase)
    self._newMaterial.layout().insertWidget(0, blank)


_initBeforeRegroup = MaterialAddDialog.__init__


def _initRegrouped(self, parent, mixture=None):
    _initBeforeRegroup(self, parent, mixture)
    _regroupMaterialAddDialog(self)


MaterialAddDialog.__init__ = _initRegrouped

# -*- coding: utf-8 -*-
"""Setup page for volumetric inter-region fvModels coupling."""
import qasync
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from foamflow.coredb import coredb
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.setup.models.fvmodel_editor import FvModelEditor, editor_specs
from foamflow.view.setup.mesh_interfaces.baffle_editor import BaffleEditor
from foamflow.coredb.region_db import RegionDB
from foamflow.view.theming import status_colors


class MultiRegionCouplingPage(ContentPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        title = QLabel(self.tr('Multi-Region Coupling'), self)
        title.setStyleSheet('font-size: 14px; font-weight: bold;')
        layout.addWidget(title)
        note = QLabel(self.tr(
            'Volumetric coupling is emitted from each owning region. Coupled '
            'temperature wall patches remain under Boundary Conditions.'), self)
        note.setWordWrap(True)
        note.setStyleSheet(f'color: {status_colors.muted()};')
        layout.addWidget(note)

        self._ownershipTable = QTableWidget(0, 3, self)
        self._ownershipTable.setHorizontalHeaderLabels([
            self.tr('Owning Region'), self.tr('Neighbour'), self.tr('fvModels Output')])
        self._ownershipTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self._ownershipTable.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self._ownershipTable)

        specs = editor_specs()
        self._interRegionHeatEditor = FvModelEditor(
            self.tr('Inter-Region Heat Transfer'),
            'inter_region_heat_transfer', 'interRegionHeatTransfer',
            specs['inter_region_heat'], self)
        self._interRegionHeatEditor.bind(
            self, enable_attr='_irhtEnable', fields={
                'nbrRegion': '_irhtNbr', 'master': '_irhtMaster',
                'interpolationMethod': '_irhtInterp', 'semiImplicit': '_irhtSemi'})
        layout.addWidget(self._interRegionHeatEditor)

        self._interRegionPorosityEditor = FvModelEditor(
            self.tr('Inter-Region Porosity Force'),
            'inter_region_porosity_force', 'interRegionPorosityForce',
            specs['inter_region_porosity'], self)
        self._interRegionPorosityEditor.bind(
            self, enable_attr='_irpfEnable', fields={
                'nbrRegion': '_irpfNbr', 'interpolationMethod': '_irpfInterp',
                'd': '_irpfD', 'f': '_irpfF', 'origin': '_irpfOrigin',
                'e1': '_irpfE1', 'e2': '_irpfE2'})
        layout.addWidget(self._interRegionPorosityEditor)

        # Mesh Interfaces: createBaffles cuts internal faces into a patch pair.
        # It sits with the inter-region editors because it is the other way one
        # part of the mesh is made to interface with another.
        self._baffleRegionShown = None   # region currently loaded in the editor
        self._regionSelector = QComboBox(self)
        self._regionSelector.setObjectName('baffleRegionSelector')
        self._baffleEditor = BaffleEditor(self)
        selectorRow = QWidget(self)
        selectorLayout = QHBoxLayout(selectorRow)
        selectorLayout.setContentsMargins(0, 0, 0, 0)
        selectorLayout.addWidget(QLabel(self.tr('Region'), selectorRow))
        selectorLayout.addWidget(self._regionSelector)
        selectorLayout.addStretch()
        self._baffleEditor.layout().insertWidget(1, selectorRow)
        layout.addWidget(self._baffleEditor)

        # Inter-region coupling is meaningless with a single region; the baffle
        # editor below still applies, so hide only the parts that don't.
        singleRegion = len(list(coredb.CoreDB().getRegions())) <= 1
        self._singleRegion = singleRegion
        for w in (self._ownershipTable, self._interRegionHeatEditor,
                  self._interRegionPorosityEditor):
            w.setVisible(not singleRegion)
        if singleRegion:
            note.setText(self.tr(
                'Single-region case: only mesh interfaces apply. Baffles split '
                'internal faces into a facing pair of patches before the solver runs.'))

        layout.addStretch()
        self._loadOwnership()
        self._loadBaffleRegions()
        self._regionSelector.currentIndexChanged.connect(self._onBaffleRegionChanged)

    def _loadOwnership(self):
        db = coredb.CoreDB()
        regions = list(db.getRegions())
        self._ownershipTable.setRowCount(len(regions))
        settings = None
        try:
            from foamflow.coredb.models_db import ModelsDB
            settings = ModelsDB.getConstantFvModels(db)
        except Exception:
            settings = {}
        neighbours = []
        for key in ('interRegionHeatTransfer', 'interRegionPorosityForce'):
            neighbour = settings.get(key, {}).get('nbrRegion', '')
            if neighbour and neighbour not in neighbours:
                neighbours.append(neighbour)
        for row, region in enumerate(regions):
            owner = region or self.tr('default region')
            location = f'constant/{region}/fvModels' if region else 'constant/fvModels'
            self._ownershipTable.setItem(row, 0, QTableWidgetItem(owner))
            self._ownershipTable.setItem(row, 1, QTableWidgetItem(', '.join(neighbours) or '—'))
            self._ownershipTable.setItem(row, 2, QTableWidgetItem(location))

    def _loadBaffleRegions(self):
        self._regionSelector.blockSignals(True)
        self._regionSelector.clear()
        for region in coredb.CoreDB().getRegions():
            self._regionSelector.addItem(region or self.tr('default region'), region)
        self._regionSelector.blockSignals(False)
        self._loadBaffleWorkflow()

    def _loadBaffleWorkflow(self):
        rname = self._regionSelector.currentData()
        if rname is None:
            return
        self._baffleEditor.setWorkflow(RegionDB.getBaffleWorkflow(rname))
        self._baffleRegionShown = rname

    def _onBaffleRegionChanged(self):
        # Keep the region the user just left, then show the new one.
        self._saveBaffleWorkflow(self._baffleRegionShown)
        self._loadBaffleWorkflow()

    def _saveBaffleWorkflow(self, rname):
        if rname is None:
            return
        workflow = self._baffleEditor.workflow()
        with coredb.CoreDB() as db:
            RegionDB.setBaffleWorkflow(db, rname, workflow)

    @qasync.asyncSlot()
    async def save(self):
        with coredb.CoreDB() as db:
            if not self._singleRegion:
                self._interRegionHeatEditor.save(db)
                self._interRegionPorosityEditor.save(db)
            rname = self._regionSelector.currentData()
            if rname is not None:
                RegionDB.setBaffleWorkflow(db, rname, self._baffleEditor.workflow())
        self._loadOwnership()
        return True

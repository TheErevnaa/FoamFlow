#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget, QVBoxLayout, QGridLayout, QLabel, QLineEdit
from PySide6.QtCore import Signal

from foamflow.base.material import phase_order
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.surface_tension_db import SurfaceTensionDB
from .materials_widget_ui import Ui_MaterialsWidget
from .material_selector_dialog import MaterialSectorDialog


class SurfaceTensionRow:
    def __init__(self, parent, material1, material2, value):
        self._label1 = QLabel(material1, parent)
        self._label2 = QLabel('- ' + material2, parent)
        self._valueEdit = QLineEdit(parent)
        self._valueEdit.setObjectName('valueEdit')

        layout = parent.layout()
        row = layout.rowCount()
        layout.addWidget(self._label1, row, 0)
        layout.addWidget(self._label2, row, 1)
        layout.addWidget(self._valueEdit, row, 2)

        self._valueEdit.setText(value)
        self._valueEdit.setFixedWidth(60)

    def value(self):
        return self._valueEdit.text()


class SurfaceTensionWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        layout = QGridLayout(self)
        layout.setColumnMinimumWidth(0, 50)
        layout.setColumnMinimumWidth(1, 120)
        layout.setColumnMinimumWidth(2, 60)
        layout.setColumnStretch(0, 0)
        layout.setColumnStretch(1, 0)
        layout.setColumnStretch(2, 1)

        self._rows = {}

    def addRow(self, key, material1, material2, value):
        self._rows[key] = SurfaceTensionRow(self, material1, material2, value)

    def rows(self):
        return [[key[0], key[1], self._rows[key]] for key in self._rows]

    def values(self):
        return [[key[0], key[1], self._rows[key].value()] for key in self._rows]


class MaterialsWidget(QWidget):
    materialsChanged = Signal(str, list)

    def __init__(self, rname):
        super().__init__()
        self._ui = Ui_MaterialsWidget()
        self._ui.setupUi(self)

        self._rname = rname
        self._db = coredb.CoreDB()
        self._xpath = RegionDB.getXPath(self._rname)

        self._materialsMap = {}
        self._surfaceTensionsMap = {}

        self._material = None
        self._secondaryMaterials = None

        self._surfaceTensionWidget = None

        self._dialog = None

        if ModelsDB.anyMultiphaseRegion():
            self._ui.singlephase.hide()

            layout = QVBoxLayout(self._ui.surfaceTension)
            layout.setContentsMargins(0, 0, 0, 0)
        else:
            self._ui.multiphase.hide()

            materials = (MaterialDB.getMaterials() if ModelsDB.isSpeciesModelOn()
                         else MaterialDB.getMaterials('nonmixture'))
            for mid, name, _, _ in _sameStateMaterials(self._rname, materials):  # FA-A44-3
                self._ui.material.addItem(name, mid)

        self._connectSignalsSlots()

    def load(self):
        db = coredb.CoreDB()
        self._material = db.getValue(self._xpath + '/material')

        if ModelsDB.anyMultiphaseRegion():
            surfaceTensions = db.getSurfaceTensions(self._rname)
            for mid1, mid2, value in surfaceTensions:
                self._addSurfaceTensionToMap(mid1, mid2, value)

            self._ui.primaryMaterial.setText(self._addMaterialToMap(self._material))
            self._setSecondaryMaterials(RegionDB.getSecondaryMaterials(self._rname))
        else:
            self._ui.material.setCurrentText(MaterialDB.getName(self._material))

    def values(self):
        """The surface_tensions of cell_zones.condition.set: [[mid1, mid2, value]]
        per pair shown (multiphase); the command writes them (LWB-097)."""
        if ModelsDB.anyMultiphaseRegion() and self._surfaceTensionWidget:
            return self._surfaceTensionWidget.values()
        return []
    def _connectSignalsSlots(self):
        self._ui.material.currentTextChanged.connect(self._materialChanged)
        self._ui.materialsSelect.clicked.connect(self._selectMaterials)

    def _addMaterialToMap(self, mid):
        name = MaterialDB.getName(mid)
        self._materialsMap[mid] = name
        return name

    def _addSurfaceTensionToMap(self, mid1: str, mid2: str, value):
        self._surfaceTensionsMap[(mid1, mid2)] = value
        self._surfaceTensionsMap[(mid2, mid1)] = value

    def _setMaterial(self, mid: str):
        self._material = mid
        self._ui.primaryMaterial.setText(self._addMaterialToMap(self._material))

    def _setSecondaryMaterials(self, materials):
        self._secondaryMaterials = materials

        self._ui.secondaryMaterials.clear()
        if self._surfaceTensionWidget:
            item = self._ui.surfaceTension.layout().takeAt(0)
            item.widget().deleteLater()

        self._surfaceTensionWidget = SurfaceTensionWidget(self)
        layout = self._ui.surfaceTension.layout()
        if layout is None:
            # The layout is only built when Multiphase was on at construction;
            # a secondary selection without it raised AttributeError (LWB-113).
            layout = QVBoxLayout(self._ui.surfaceTension)
            layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._surfaceTensionWidget)

        if self._material and self._material not in self._materialsMap:
            self._addMaterialToMap(self._material)   # single-phase load() never maps it
        for mid in materials:
            self._addMaterialToMap(mid)
        # GG-266: shown in phaseProperties order, as the selector shows them.
        shown = phase_order.writtenOrder(self._material, materials, phase_order.currentFamily(rname=self._rname))
        if shown:
            self._ui.primaryMaterial.setText(self._materialsMap[shown[0]])
        for mid in shown[1:]:
            self._ui.secondaryMaterials.addItem(self._materialsMap[mid])

        self._addSurfaceTensionRows(self._material, 0)
        for i in range(len(self._secondaryMaterials)):
            self._addSurfaceTensionRows(self._secondaryMaterials[i], i + 1)

    def _isCavitationConfigured(self) -> bool:
        """Whether a cavitation mass transfer is set up for this region.

        Cavitation is configured in the Multiphase dialog, not here, but the
        material selector still needs to know: changing to more than two phases,
        or to a non gas/liquid pair, invalidates it and the user is warned.
        """
        xpath = (self._xpath + '/phaseInteractions/massTransfers'
                 '/massTransfer[mechanism="cavitation"]/cavitation/model')
        try:
            return (self._db.getValue(xpath) or 'none') != 'none'
        except LookupError:
            return False

    def _materialChanged(self):
        self._material = self._ui.material.currentData()
        self.materialsChanged.emit(self._material, [])

    def _selectMaterials(self):
        if self._surfaceTensionWidget:
            for mid1, mid2, row in self._surfaceTensionWidget.rows():
                self._addSurfaceTensionToMap(mid1, mid2, row.value())

        self._dialog = MaterialSectorDialog(
            self, self._material, self._secondaryMaterials, self._isCavitationConfigured(), rname=self._rname)
        self._dialog.open()
        self._dialog.accepted.connect(self._materialsSelected)

    def _materialsSelected(self):
        secondaryMaterials = self._dialog.getSecondaries()
        self._setMaterial(self._dialog.getPrimaryMaterial())
        self._setSecondaryMaterials(secondaryMaterials)
        self.materialsChanged.emit(self._material, secondaryMaterials)

    def _addSurfaceTensionRows(self, mid: str, offset):
        for i in range(offset, len(self._secondaryMaterials)):
            key = (mid, self._secondaryMaterials[i])
            self._surfaceTensionWidget.addRow(
                key, self._materialsMap[mid], self._materialsMap[self._secondaryMaterials[i]],
                self._surfaceTensionsMap[key] if key in self._surfaceTensionsMap else '0')


def _sameStateMaterials(rname, materials):
    """FA-A44-3, RV-MESH-3: list what the region can hold, never filtered by the material it holds now
    (that kept a wrong-state material uncorrectable). In a multi-region case the material IS the region
    type (regionProperties is built from it, region_properties.py build), so every state is listed. A
    single region is solved by a fluid solver unless the structural (solidDisplacement) solver is
    selected: fluid -> gas and liquid only (a solid record was generated as a fluid with the solid's rho
    and nu, constantViscosityModel.C:59), structural -> solids only."""
    from foamflow.base.material.material import Phase
    try:
        if RegionDB.isMultiRegion():
            return list(materials)
        from foamflow.openfoam.solver import is_structural_solid
        solid = is_structural_solid()
    except Exception:
        return list(materials)
    return [m for m in materials if (m[3] == Phase.SOLID.value) == solid]


# ---- FF-0769 (lane B): the region type of a solid region in a multi-region case ---------------------------------
# A solid region of a multi-region case runs `solid` or `solidDisplacement` (foamMultiRun loads a module per region,
# regionSolvers.C:118,155). The Region Type group (region_structural_widget.py) sits under the Materials group and is
# shown only while the selected material is a solid and the region is not the film region; a fluid or film region
# never shows it. It reads and writes through models.structural_region.get / .save (one code path); the dialog
# calls structuralSave() after cell_zones.condition.set, so a material just changed to a solid is already stored.
# Appended so no cited line moves.
_init_before_ff0769 = MaterialsWidget.__init__
_load_before_ff0769 = MaterialsWidget.load
_materialChanged_before_ff0769 = MaterialsWidget._materialChanged


def _ff0769_init(self, rname):
    _init_before_ff0769(self, rname)
    self._regionStructural = None
    try:
        multi = RegionDB.isMultiRegion()
    except Exception:                                    # noqa: BLE001 - no case open: no region type
        multi = False
    if multi and not _ff0769_is_film_region(rname):
        from .region_structural_widget import RegionStructuralWidget
        self._regionStructural = RegionStructuralWidget(rname, self)
        self.layout().addWidget(self._regionStructural)
        self._regionStructural.setVisible(False)


def _ff0769_is_film_region(rname) -> bool:
    try:
        from foamflow.coredb.region_solver_rule import film_region_name
        return film_region_name() == rname
    except Exception:                                    # noqa: BLE001 - the film probe failed: not the film
        return False


def _ff0769_selected_is_solid(self) -> bool:
    from foamflow.base.material.material import Phase
    mid = self._ui.material.currentData() or self._material
    if not mid:
        return False
    try:
        return MaterialDB.getPhase(mid) == Phase.SOLID
    except Exception:                                    # noqa: BLE001 - an unknown material: not a solid
        return False


def _ff0769_sync_region_type(self):
    rs = getattr(self, '_regionStructural', None)   # the material box fires while __init__ fills it
    if rs is not None:
        rs.setVisible(self._selectedIsSolid())


def _ff0769_load(self):
    _load_before_ff0769(self)
    if self._regionStructural is not None:
        from foamflow.commands import CommandError
        try:
            self._regionStructural.load()
        except CommandError:                             # the operation refused the region: no region type
            import logging
            logging.getLogger(__name__).debug('models.structural_region.get refused', exc_info=True)
            self._regionStructural.setParent(None)
            self._regionStructural = None
            return
        self._syncRegionType()


def _ff0769_materialChanged(self):
    _materialChanged_before_ff0769(self)
    self._syncRegionType()


def _ff0769_structural_save(self):
    """models.structural_region.save for the region when the Region Type group is shown; returns its notices."""
    rs = getattr(self, '_regionStructural', None)
    if rs is None or rs.isHidden():
        return []
    return rs.save()


MaterialsWidget.__init__ = _ff0769_init
MaterialsWidget.load = _ff0769_load
MaterialsWidget._materialChanged = _ff0769_materialChanged
MaterialsWidget._selectedIsSolid = _ff0769_selected_is_solid
MaterialsWidget._syncRegionType = _ff0769_sync_region_type
MaterialsWidget.structuralSave = _ff0769_structural_save


# ---- AB1.C2-FIX L1 (FF-0769, B-FF0769-CZ-MULTIPHASE): the Region Type in a multiphase CHT case -------------------
# The group is now built in a multiphase multi-region case too (the solid region of a VoF/compressibleVoF CHT case
# runs solidDisplacement under foamMultiRun, regionSolvers.C). Such a case shows the primary/secondary material
# selector instead of the single-phase combo, so a material picked there must also re-sync the group.
_materialsSelected_before_c2f = MaterialsWidget._materialsSelected


def _c2f_materials_selected(self):
    _materialsSelected_before_c2f(self)
    self._syncRegionType()


MaterialsWidget._materialsSelected = _c2f_materials_selected


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 regions, Q-F4): a single-phase region whose material was selected
# from the .foammesh file's material name gets the reset arrow beside the material box (shown when
# the box holds another material; clicking selects the file's again, and the cell zone's Save
# stores it through its operation). A carried name FoamFlow has no material of is shown as a note;
# nothing is created from it.
def _w3bShowMaterialArrow(self):
    arrow = getattr(self, '_materialResetArrow', None)
    if arrow is None:
        return
    mid = self._materialFileValue
    arrow.setChanged(mid is not None and self._ui.material.currentData() != mid, MaterialDB.getName(mid))


def _w3bResetMaterial(self):
    i = self._ui.material.findData(self._materialFileValue)
    if i >= 0:
        self._ui.material.setCurrentIndex(i)


def _w3bAddMaterialOffer(self):
    if ModelsDB.anyMultiphaseRegion():
        return
    from foamflow.base.boundary import handoff_regions
    from foamflow.view.widgets.datum_picker import holdBeside
    from foamflow.view.widgets.reset_arrow import ResetArrowButton
    mid = handoff_regions.fileMaterial(self._rname)
    self._materialFileValue = mid
    if mid is not None and self._ui.material.findData(mid) >= 0:
        arrow = ResetArrowButton(self, 'materialResetArrow')
        if holdBeside(self._ui.formLayout, self._ui.material, arrow):
            self._materialResetArrow = arrow
            arrow.clicked.connect(lambda: _w3bResetMaterial(self))
            self._ui.material.currentIndexChanged.connect(lambda _i: _w3bShowMaterialArrow(self))
            _w3bShowMaterialArrow(self)
        else:
            arrow.deleteLater()
    carried = handoff_regions.unmatchedMaterial(self._rname)
    if carried:
        note = QLabel(self.tr('The FoamMesh file names the material "{0}"; FoamFlow has no material of that name, '
                              'so none was selected. Pick one here.').format(carried), self)
        note.setObjectName('materialFileNote')
        note.setWordWrap(True)
        self._ui.formLayout.addRow(note)
        self._materialFileNote = note


_load_noW3B = MaterialsWidget.load


def _load_W3B(self):
    _load_noW3B(self)
    _w3bShowMaterialArrow(self)


_load_W3B.__wrapped__ = _load_noW3B
MaterialsWidget.load = _load_W3B


def _w3bInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(MaterialsWidget, _w3bAddMaterialOffer, 'material reset arrow')


_w3bInstall()

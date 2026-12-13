#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, IntEnum, auto
from typing import Optional

import qasync
from PySide6.QtWidgets import QSizePolicy, QRadioButton, QGridLayout, QLabel, QCheckBox, QLineEdit, QGroupBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.material_db import MaterialDB
from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.initialization import section_rules

from foamflow.coredb import coredb
from foamflow.coredb.initialization_db import InitializationDB
from foamflow.coredb.region_db import RegionDB
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.species_widget import SpeciesWidget
from foamflow.view.widgets.volume_fraction_widget import VolumeFractionWidget
from foamflow_core.pfloat import PFloat
from .section_dialog_ui import Ui_sectionDialog


class SectionType(Enum):
    # value comes from "index" in sectionStack
    HEX = 0
    CYLINDER = 1
    SPHERE = 2
    CELL_ZONE = 3


class PageType(Enum):
    # value comes from "index" in stackedWidget
    CREATE = 0
    EDIT = 1


class UserDefinedScalarList(QGroupBox):
    class Column(IntEnum):
        CHECK_BOX = 0
        LABEL = auto()
        VALUE = auto()

    def __init__(self, scalars):
        super().__init__(self.tr('User-defined Scalars'))

        self._layout = QGridLayout(self)
        self._scalars = {}

        for scalarID, fieldName in scalars:
            checkBox = QCheckBox()
            checkBox.setObjectName(f'scalarEnabled_{fieldName}')
            edit = QLineEdit()
            edit.setObjectName(f'scalarValue_{fieldName}')
            edit.setEnabled(False)
            checkBox.toggled.connect(edit.setEnabled)

            row = self._layout.rowCount()
            self._layout.addWidget(checkBox, row, self.Column.CHECK_BOX)
            self._layout.addWidget(QLabel(fieldName), row, self.Column.LABEL)
            self._layout.addWidget(edit, row, self.Column.VALUE)
            self._scalars[scalarID] = row

    def ids(self):
        return self._scalars.keys()

    def value(self, scalarID):
        return (self._layout.itemAtPosition(self._scalars[scalarID], self.Column.VALUE).widget().text()
                if self._layout.itemAtPosition(self._scalars[scalarID], self.Column.CHECK_BOX).widget().isChecked()
                else None)

    def fieldName(self, scalarID):
        return self._layout.itemAtPosition(self._scalars[scalarID], self.Column.LABEL).widget().text()

    def setData(self, scalarID, enabled, value):
        self._layout.itemAtPosition(self._scalars[scalarID], self.Column.CHECK_BOX).widget().setChecked(enabled)
        self._layout.itemAtPosition(self._scalars[scalarID], self.Column.VALUE).widget().setText(value)

    def validate(self):
        try:
            for scalarID in self.ids():
                value = self.value(scalarID)
                if value is not None:
                    PFloat(value, self.fieldName(scalarID))
        except ValueError as e:
            return False, str(e)

        return True, ''


class SectionDialog(ResizableDialog):
    def __init__(self, parent=None, rname='', name=None):
        super().__init__(parent)
        self._ui = Ui_sectionDialog()
        self._ui.setupUi(self)

        self._rname = rname
        self._sectionName = name
        self._sectionType: Optional[SectionType] = None
        self._cellZoneRadio = {}
        self._scalars = {}

        self._pageType = None
        self._volumeFractionWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None
        self._additionalFieldsWidget = None

        if WorkflowAPIFacade.instance().is_solver_active():
            self._ui.editForm.setEnabled(False)
            self._ui.ok.setEnabled(False)

        self._connectSignalsToSlots()

        sectionPath = InitializationDB.getSectionXPath(rname, name)

        mid = RegionDB.getMaterial(self._rname)
        if MaterialDB.isFluid(mid):
            volumeFractionWidget = VolumeFractionWidget(self._rname)
            if volumeFractionWidget.on():
                self._volumeFractionWidget = volumeFractionWidget
                self._volumeFractionWidget.setCheckable(True)
                self._volumeFractionWidget.setChecked(False)
                self._ui.initialValuesLayout.addWidget(self._volumeFractionWidget)

            if scalars := section_rules.user_scalars(self._rname):
                self._scalarsWidget = UserDefinedScalarList(scalars)
                self._ui.initialValuesLayout.addWidget(self._scalarsWidget)

            speciesWidget = SpeciesWidget(mid, True)
            if speciesWidget.on():
                self._speciesWidget = speciesWidget
                self._ui.initialValuesLayout.addWidget(self._speciesWidget)

            # Per-section wildcard scalar fields (e.g. XiFluid ft/fu/egr seeded on a
            # stratified-charge box). Lazy import breaks the initialization_widget <->
            # section_dialog import cycle.
            from foamflow.view.solution.initialization.initialization_widget import AdditionalFieldsWidget
            self._additionalFieldsWidget = AdditionalFieldsWidget(self._rname, section=name)
            self._ui.initialValuesLayout.addWidget(self._additionalFieldsWidget)
            if name is not None:
                self._additionalFieldsWidget.load()
            # FA-A07-10: with no energy equation there is no T field; setFields would only warn
            if not section_rules.temperature_shown(self._rname):
                self._ui.properties.layout().setRowVisible(self._ui.temperature, False)
        else:
            self._ui.velocityGroup.hide()
            self._ui.properties.layout().setRowVisible(self._ui.pressure, False)

        if name is not None:  # Open Edit page with the parameters from coreDB
            self._pageType = PageType.EDIT
            self._load(sectionPath)
            self._showEditPage()
        else:
            self._pageType = PageType.CREATE
            self._showCreatePage()

    def _connectSignalsToSlots(self):
        self._ui.nextButton.clicked.connect(self.nextButtonClicked)
        self._ui.cancelButton.clicked.connect(self.cancelButtonClicked)
        self._ui.ok.clicked.connect(self._accept)

    @property
    def sectionName(self):
        return self._sectionName

    #: the type radio buttons of the create page, in section_rules.TYPES order
    _TYPE_RADIOS = (('hexType', SectionType.HEX), ('cylinderType', SectionType.CYLINDER),
                    ('sphereType', SectionType.SPHERE), ('cellZoneType', SectionType.CELL_ZONE))

    @qasync.asyncSlot()
    async def nextButtonClicked(self):
        # the name and zone checks are section_rules' (the texts too)
        if refusal := section_rules.name_refusal(self._ui.sectionNameInput.text()):
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr(refusal))
            return

        self._sectionName = self._ui.sectionNameInput.text()

        # Check if the name already exists
        if section_rules.name_taken(self._rname, self._sectionName):
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr(section_rules.NAME_TAKEN))
            return

        self._ui.sectionName.setText(self._sectionName)

        for radio, sectionType in self._TYPE_RADIOS:
            if getattr(self._ui, radio).isChecked():
                self._sectionType = sectionType
                break
        else:
            raise AssertionError

        if self._sectionType == SectionType.CELL_ZONE:
            cellZones = section_rules.cell_zones(self._rname)
            if not cellZones:  # 'All' only
                await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr(section_rules.NO_CELL_ZONE))
                return

            self._addCellZoneRadios(cellZones, None)

            from foamflow.view.widgets.layout_items import widgetAt  # set default Cell Zone
            widgetAt(self._ui.cellZoneGroupLayout, 0).setChecked(True)

        self._showEditPage()

    def _addCellZoneRadios(self, cellZones, savedId):
        for czid, czname in cellZones:
            radio = QRadioButton(czname)
            radio.setObjectName(f'cellZoneRadio_{czname}')
            if czid == savedId:
                radio.setChecked(True)
            self._ui.cellZoneGroupLayout.addWidget(radio)
            self._cellZoneRadio[czid] = radio

    @qasync.asyncSlot()
    async def cancelButtonClicked(self):
        self.close()

    def _ensureSectionName(self):
        # GG-155: accepted without nextButtonClicked naming it -> a default name
        if not self._sectionName:
            self._sectionName = section_rules.unique_name(self._rname)

    #: section type -> its name in the store (section_rules.TYPES)
    _TYPE_NAMES = {SectionType.HEX: 'hex', SectionType.CYLINDER: 'cylinder', SectionType.SPHERE: 'sphere',
                   SectionType.CELL_ZONE: 'cellZone'}

    def _geometryTexts(self):
        """The edit page's geometry boxes of the section's type, as
        section_rules.geometry_steps reads them."""
        ui = self._ui
        texts = lambda *boxes: [getattr(ui, b).text() for b in boxes]  # noqa: E731
        if self._sectionType == SectionType.HEX:
            return {'point1': texts('minPointX', 'minPointY', 'minPointZ'),
                    'point2': texts('maxPointX', 'maxPointY', 'maxPointZ')}
        if self._sectionType == SectionType.CYLINDER:
            return {'point1': texts('p1x', 'p1y', 'p1z'), 'point2': texts('p2x', 'p2y', 'p2z'),
                    'radius': ui.cylinderRadius.text()}
        if self._sectionType == SectionType.SPHERE:
            return {'point1': texts('cx', 'cy', 'cz'), 'radius': ui.sphereRadius.text()}
        return {}

    def _checkedCellZone(self):
        for czid, radio in self._cellZoneRadio.items():
            if radio.isChecked():
                return czid
        return None

    @qasync.asyncSlot()
    async def _accept(self) -> None:
        self._ensureSectionName()
        #
        # Validation check for parameters
        #
        if self._volumeFractionWidget and self._volumeFractionWidget.isChecked():
            valid, msg = self._volumeFractionWidget.validate()
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return

        if self._scalarsWidget:
            valid, msg = self._scalarsWidget.validate()
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return

        if self._speciesWidget:
            valid, msg = self._speciesWidget.validate()
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return

        # The section's own values: section_rules.head_steps (a new section's
        # element, the type and its geometry, the two flags, velocity, pressure,
        # temperature), checked in the dialog's order with its texts.
        writer = section_rules.new_writer()
        create = self._pageType == PageType.CREATE
        ui = self._ui
        try:
            steps, parameterConfigured = section_rules.head_steps(
                self._rname, self._sectionName, create, self._TYPE_NAMES.get(self._sectionType),
                self._geometryTexts(), self._checkedCellZone(),
                ui.overrideBoundaryValue.isChecked(), ui.faceOnly.isChecked(),
                [ui.ux.text(), ui.uy.text(), ui.uz.text()] if ui.velocityGroup.isChecked() else None,
                ui.pressure.text() if ui.pressureCheckBox.isChecked() else None,
                ui.temperature.text() if ui.temperatureCheckBox.isChecked() else None,
                self._speciesWidget.mid() if self._speciesWidget else None,
                list(self._speciesWidget.species()) if self._speciesWidget else ())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr(str(e)))
            return
        section_rules.apply_to_writer(writer, steps)

        sectionPath = section_rules.section_xpath(self._rname, self._sectionName)

        if self._volumeFractionWidget:
            checked = self._volumeFractionWidget.isChecked()
            section_rules.apply_to_writer(writer, [section_rules.enabled_step(sectionPath + '/volumeFractions',
                                                                              checked)])
            if checked:
                if not await self._volumeFractionWidget.appendToWriter(writer, sectionPath + '/volumeFractions'):
                    return
                parameterConfigured = True

        if self._scalarsWidget:
            ids = list(self._scalarsWidget.ids())
            steps, configured = section_rules.scalar_steps(
                sectionPath, create, {i: self._scalarsWidget.value(i) for i in ids},
                {i: self._scalarsWidget.fieldName(i) for i in ids})
            section_rules.apply_to_writer(writer, steps)
            parameterConfigured = parameterConfigured or configured

        if self._speciesWidget:
            if not await self._speciesWidget.appendToWriter(writer, f'{sectionPath}/species'):
                return
            parameterConfigured = parameterConfigured or self._speciesWidget.isChecked()

        if self._additionalFieldsWidget is not None:
            valid, msg = self._additionalFieldsWidget.validate()
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return
            self._additionalFieldsWidget.appendToWriter(writer, section=self._sectionName)
            if self._additionalFieldsWidget.scalarFields():
                parameterConfigured = True

        if not parameterConfigured:
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr(section_rules.nothing_text(unconfiguredParameterNames(self, [g for g in (self._ui.velocityGroup, self._volumeFractionWidget, self._scalarsWidget, self._speciesWidget) if isinstance(g, QGroupBox) and g.isCheckable()], [self._ui.pressureCheckBox, self._ui.temperatureCheckBox]))))  # GG-154
            return

        errorCount = writer.write()
        if errorCount > 0:
            await AsyncMessageBox().critical(self, self.tr("Input Error"), writer.firstError().toMessage())
        else:
            self.accept()

    def _showCreatePage(self):
        self._ui.editPage.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self._ui.creatPage.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self._ui.stackedWidget.setCurrentIndex(PageType.CREATE.value)  # set the index to Create page

    def _showEditPage(self):
        self._ui.page_0.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self._ui.page_1.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self._ui.page_2.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self._ui.page_3.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)

        if self._sectionType == SectionType.HEX:
            self._ui.page_0.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        elif self._sectionType == SectionType.CYLINDER:
            self._ui.page_1.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        elif self._sectionType == SectionType.SPHERE:
            self._ui.page_2.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        elif self._sectionType == SectionType.CELL_ZONE:
            self._ui.page_3.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        else:
            raise AssertionError

        self._ui.sectionStack.setCurrentIndex(self._sectionType.value)

        self._ui.creatPage.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self._ui.editPage.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        self._ui.stackedWidget.setCurrentIndex(PageType.EDIT.value)  # set the index to Edit page

    def _load(self, sectionPath):
        self._pageType = PageType.EDIT

        self._ui.sectionName.setText(self._sectionName)

        db = coredb.CoreDB()
        # what the edit page shows: section_rules.read
        stored = section_rules.read(self._rname, self._sectionName,
                                    list(self._scalarsWidget.ids()) if self._scalarsWidget else (), db=db)
        ui = self._ui

        def setTexts(boxes, texts):
            for box, text in zip(boxes, texts):
                getattr(ui, box).setText(text)

        typeString = stored['type']
        if typeString == 'hex':
            self._sectionType = SectionType.HEX
            setTexts(('minPointX', 'minPointY', 'minPointZ'), stored['point1'])
            setTexts(('maxPointX', 'maxPointY', 'maxPointZ'), stored['point2'])
        elif typeString == 'cylinder':
            self._sectionType = SectionType.CYLINDER
            setTexts(('p1x', 'p1y', 'p1z'), stored['point1'])
            setTexts(('p2x', 'p2y', 'p2z'), stored['point2'])
            ui.cylinderRadius.setText(stored['radius'])
        elif typeString == 'sphere':
            self._sectionType = SectionType.SPHERE
            setTexts(('cx', 'cy', 'cz'), stored['point1'])
            ui.sphereRadius.setText(stored['radius'])
        else:
            self._sectionType = SectionType.CELL_ZONE
            self._addCellZoneRadios(section_rules.cell_zones(self._rname, db=db), stored['cell_zone'])

        on, texts = stored['velocity']
        setTexts(('ux', 'uy', 'uz'), texts)
        if on:
            ui.velocityGroup.setChecked(True)

        on, text = stored['pressure']
        ui.pressure.setText(text)
        if on:
            ui.pressureCheckBox.setChecked(True)

        on, text = stored['temperature']
        ui.temperature.setText(text)
        if on:
            ui.temperatureCheckBox.setChecked(True)

        if self._volumeFractionWidget:
            self._volumeFractionWidget.load(sectionPath + '/volumeFractions')
            if stored['volume_fractions']:
                self._volumeFractionWidget.setChecked(True)

        if self._scalarsWidget:
            for scalarID, (enabled, value) in stored['scalars'].items():
                self._scalarsWidget.setData(scalarID, enabled, value)

        if self._speciesWidget:
            self._speciesWidget.load(f'{sectionPath}/species')

        ui.overrideBoundaryValue.setChecked(stored['override_boundary_value'])

        ui.faceOnly.setChecked(stored['face_only'])


def unconfiguredParameterNames(dialog, groups, checkBoxes) -> list:
    """Titles of the parameter groups and checkboxes the section offers (shown
    on *dialog*) that are not checked, in display order -- what the 'at least
    one parameter' refusal names (GG-154: an unchecked Volume Fractions group
    on damBreak4phase was the missing tick, and the refusal did not say so)."""
    names = [g.title() for g in groups
             if g is not None and g.isVisibleTo(dialog) and not g.isChecked()]
    names += [c.text() for c in checkBoxes
              if c is not None and c.isVisibleTo(dialog) and not c.isChecked()]
    return names


# VF3: OK goes through initialization.section.create / .edit (section_dialog_routes.py);
# the body above is kept as SectionDialog._acceptLocal (no project open only).
from foamflow.view.solution.initialization import section_dialog_routes as _routes  # noqa: E402
SectionDialog._acceptLocal = SectionDialog._accept
SectionDialog._accept = _routes.accept_routed


@qasync.asyncSlot()
async def _SectionDialog_accept_routed(self):
    """OK: 'initialization.section.create' (create page) or 'initialization.section.edit' (edit
    page), called here through the session; the routes module reads the dialog (R-SOL). It
    replaces the binding above, which FF-H1198 cites."""
    from foamflow.commands import session
    await _routes.accept_with(self, lambda op, values: session().call(op, values))


SectionDialog._accept = _SectionDialog_accept_routed


# FF-0368 / FF-0369 (2026-11-19): OK sends what the operation now accepts and the routes module
# (section_dialog_routes.params, outside this stream's files) does not read yet: the section's
# additional vector rows (offered with multiphaseEuler) and Boundary Faces Only on a section
# stored without the leaf (older than schema v65).  A section configured only by vector rows
# counts as configured in the routes' check, as initialization.section.create / .edit count it.
# Re-bound at the tail: the lines above are register-cited (FF-H712).
def _sectionDialogValues(dlg, values: dict) -> dict:
    from foamflow.commands.initialization import page_rules
    out = dict(values)
    w = dlg._additionalFieldsWidget
    if w is not None and page_rules.vector_fields_shown(dlg._sectionName, rname=getattr(dlg, '_rname', None)):
        out['vector_fields'] = {k: list(v) for k, v in w.vectorFields().items()}
    if dlg._sectionType is not None:
        out.setdefault('face_only', dlg._ui.faceOnly.isChecked())
    return out


@qasync.asyncSlot()
async def _SectionDialog_accept_vectors(self):
    """OK through 'initialization.section.create' / 'initialization.section.edit' (one path, as
    before), with the vector rows and Boundary Faces Only added to what the routes module reads."""
    from foamflow.commands import session
    from foamflow.commands.initialization import page_rules
    w = self._additionalFieldsWidget
    shim = False
    if (w is not None and page_rules.vector_fields_shown(self._sectionName, rname=getattr(self, '_rname', None))
            and w.vectorFields() and not w.scalarFields()):
        # the routes' "at least one parameter" check reads scalarFields() only; offered vector
        # rows configure the section too (section_ops counts them). A truthy mapping with no
        # rows: the name check and the scalar_fields param see no scalar row.
        w.scalarFields = _VectorRowsConfigured
        shim = True
    try:
        await _routes.accept_with(self, lambda op, values: session().call(op, _sectionDialogValues(self, values)))
    finally:
        if shim:
            del w.scalarFields


class _ConfiguredByVectors(dict):
    def __bool__(self):
        return True


def _VectorRowsConfigured():
    return _ConfiguredByVectors()


# the routed slot it extends; not __wrapped__, which inspect.unwrap would follow past this slot
_SectionDialog_accept_vectors.routed = _SectionDialog_accept_routed
SectionDialog._accept = SectionDialog._SectionDialog_accept_vectors = _SectionDialog_accept_vectors


# ------------------------------------------------- HO3 wave 2 (plan part 3, G5; module tail)
# 1. The box of a hex section can be filled from what the FoamMesh file measured: the region's or a
#    cell zone's bounding box, picked in a row under the two corner points and applied by the person
#    ("Fill"). The row is shown only when the file has a box for this region and the mesh is the one
#    FoamMesh measured. Nothing is filled until the person clicks; OK saves as always.
# 2. The cell zone radios show the zone's measured volume and box as their tooltip.
_SectionDialog_init_noBoxOffer = SectionDialog.__init__


def _SectionDialog_init(self, parent=None, rname='', name=None):
    _SectionDialog_init_noBoxOffer(self, parent, rname, name)
    try:
        _addBoxOfferRow(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        import logging
        logging.getLogger(__name__).warning('initial-field box offer not built', exc_info=True)


def _addBoxOfferRow(self):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox, QLabel, QPushButton
    from foamflow.base.boundary import handoff_offers
    offers = handoff_offers.box_offers(self._rname)
    self._boxOffers = offers
    if not offers:
        return
    grid = self._ui.hexGroup.layout()
    row = grid.rowCount()
    label = QLabel(self.tr('Box from the mesh file'), self._ui.hexGroup)
    combo = QComboBox(self._ui.hexGroup)
    combo.setObjectName('boxOffer')
    for offer in offers:
        combo.addItem(offer['label'])
        combo.setItemData(combo.count() - 1, self.tr('({0}) to ({1})').format(' '.join(offer['min']),
                                                                              ' '.join(offer['max'])),
                          Qt.ItemDataRole.ToolTipRole)
    button = QPushButton(self.tr('Fill'), self._ui.hexGroup)
    button.setObjectName('applyBoxOffer')
    button.setToolTip(self.tr('Fill the two corner points with the bounding box the FoamMesh file measured'))
    button.clicked.connect(lambda: _applyBoxOffer(self, combo.currentIndex()))
    grid.addWidget(label, row, 0)
    grid.addWidget(combo, row, 1)
    grid.addWidget(button, row, 2)
    self._ui.boxOffer, self._ui.applyBoxOffer = combo, button


def _applyBoxOffer(self, index: int):
    offers = getattr(self, '_boxOffers', None) or []
    if not 0 <= index < len(offers):
        return
    offer = offers[index]
    for box, texts in (('minPoint', offer['min']), ('maxPoint', offer['max'])):
        for c, text in zip('XYZ', texts):
            getattr(self._ui, box + c).setText(text)


_SectionDialog_addCellZoneRadios_noTooltip = SectionDialog._addCellZoneRadios


def _SectionDialog_addCellZoneRadios(self, cellZones, savedId):
    _SectionDialog_addCellZoneRadios_noTooltip(self, cellZones, savedId)
    try:
        from foamflow.base.boundary import handoff_offers
        tips = handoff_offers.picker_tooltips()
    except Exception:  # noqa: BLE001 - no tooltip when the file cannot be read
        return
    for czid, czname in cellZones:
        radio = self._cellZoneRadio.get(czid)
        text = tips.get((self._rname, czname)) or (tips.get((self._rname, None)) if CellZoneDB_isRegion(czname)
                                                  else None)
        if radio is not None and text:
            radio.setToolTip(text)


def CellZoneDB_isRegion(czname) -> bool:
    from foamflow.coredb.cell_zone_db import CellZoneDB
    return CellZoneDB.isRegion(czname)


_SectionDialog_init.__wrapped__ = _SectionDialog_init_noBoxOffer
_SectionDialog_addCellZoneRadios.__wrapped__ = _SectionDialog_addCellZoneRadios_noTooltip
SectionDialog.__init__ = _SectionDialog_init
SectionDialog._addCellZoneRadios = _SectionDialog_addCellZoneRadios


# ---- GW.6 (widget decision solution/11, 2026-12-07) ------------------------------------------------
# The 'Box from the mesh file' row (combo + Fill) is the first row of the Hex Geometry group, above
# the Min / Max corners it fills: pick a box, or type the corners. It is still shown only when the
# .foammesh offers boxes, and still fills nothing until Fill is clicked. Code added at the module
# tail so no line the register cites moves.
_addBoxOfferRow_underCorners = _addBoxOfferRow


def _addBoxOfferRow(self):
    _addBoxOfferRow_underCorners(self)
    combo = getattr(self._ui, 'boxOffer', None)
    button = getattr(self._ui, 'applyBoxOffer', None)
    if combo is None or button is None:
        return
    from PySide6.QtWidgets import QLabel
    grid = self._ui.hexGroup.layout()
    label = next((w for w in self._ui.hexGroup.findChildren(QLabel)
                  if w.text() == self.tr('Box from the mesh file')), None)
    for column, widget in ((0, label), (1, combo), (2, button)):
        if widget is not None:
            grid.removeWidget(widget)
            grid.addWidget(widget, 0, column)


_addBoxOfferRow.__wrapped__ = _addBoxOfferRow_underCorners

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import qasync
from PySide6.QtWidgets import QCheckBox, QMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import DBWriterError
from foamflow.coredb.project import Project
from foamflow.coredb.reference_values_db import ReferenceValuesDB
from foamflow.view.widgets.content_page import ContentPage
from .reference_values_page_ui import Ui_ReferenceValuesPage

logger = logging.getLogger(__name__)


class ReferenceValuesPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_ReferenceValuesPage()
        self._ui.setupUi(self)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH
        apply_numeric_validator_with_feedback(self._ui.area, 'area', self.tr("Area"), xpath=xpath + '/area')
        apply_numeric_validator_with_feedback(self._ui.density, 'density', self.tr("Density"), xpath=xpath + '/density')
        apply_numeric_validator_with_feedback(self._ui.length, 'length', self.tr("Length"), xpath=xpath + '/length')
        apply_numeric_validator_with_feedback(self._ui.velocity, 'velocity', self.tr("Velocity"), xpath=xpath + '/velocity')
        apply_numeric_validator_with_feedback(self._ui.pressure, 'pressure', self.tr("Pressure"), xpath=xpath + '/pressure')

        # GH U-2: on kinematic (incompressible) cases results show pressure in Pa,
        # the stored p/rho times this reference density; the switch keeps p/rho.
        self._ui.density.setToolTip(self.tr(
            'Also used to show kinematic pressure results (p/rho) in Pa on incompressible cases.'))
        self._showKinematic = QCheckBox(self.tr('Show kinematic pressure (m²/s²)'), self)
        self._showKinematic.setObjectName('showKinematicPressure')
        self._showKinematic.setToolTip(self.tr(
            'Results on incompressible cases: show pressure, total pressure, wall shear stress and '
            'their integrals as stored by the solver (p/rho, m²/s²) instead of Pa. '
            'Display only; the case and its results are not changed.'))
        self._ui.formLayout_3.addRow(self._showKinematic)

        self._connectSignalsSlots()
        self._updateEnabled()
        self._load()

    @qasync.asyncSlot()
    async def save(self):
        from foamflow.commands import session
        from foamflow.commands.errors import CommandError
        ui = self._ui
        values = {'reference.area': ui.area.text(), 'reference.density': ui.density.text(),
                  'reference.length': ui.length.text(), 'reference.velocity': ui.velocity.text(),
                  'reference.pressure': ui.pressure.text()}
        labels = {'reference.area': self.tr("Area"), 'reference.density': self.tr("Density"),
                  'reference.length': self.tr("Length"), 'reference.velocity': self.tr("Velocity"),
                  'reference.pressure': self.tr("Pressure")}
        try:
            session().call('fields.set', {'values': values, 'labels': labels})
        except CommandError as exc:
            QMessageBox.critical(self, self.tr("Input Error"), refusalText(exc, labels))
            return False

        return True

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)
        self._showKinematic.toggled.connect(self._showKinematicToggled)

    @qasync.asyncSlot(bool)
    async def _showKinematicToggled(self, on: bool):
        from foamflow.base.units import field_units
        if on == field_units.showKinematicPressure():
            return
        from foamflow.commands import session
        session().call('fields.set', {'values': {'reference.show_kinematic_pressure': bool(on)}})
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            db = GraphicsDB()
            for uuid in db.convertSavedRanges():
                report = db.getVisualReport(uuid)
                if report is not None:
                    await report.instanceUpdated.emit(uuid)
        except Exception:   # noqa: BLE001 - the switch is stored; graphics redraw on next open
            logger.warning('graphics not redrawn after the kinematic pressure switch', exc_info=True)

    def _load(self):
        db = coredb.CoreDB()

        xpath = ReferenceValuesDB.REFERENCE_VALUES_XPATH
        self._ui.area.setText(db.getValue(xpath + '/area'))
        self._ui.density.setText(db.getValue(xpath + '/density'))
        self._ui.length.setText(db.getValue(xpath + '/length'))
        self._ui.velocity.setText(db.getValue(xpath + '/velocity'))
        self._ui.pressure.setText(db.getValue(xpath + '/pressure'))

        from foamflow.base.units import field_units
        blocked = self._showKinematic.blockSignals(True)
        self._showKinematic.setChecked(field_units.showKinematicPressure())
        self._showKinematic.blockSignals(blocked)

    def _updateEnabled(self):
        self.setEnabled(not WorkflowAPIFacade.instance().is_solver_active())


def refusalText(exc, labels: dict) -> str:
    """What the page shows for a refused ``fields.set``: the first refused
    value in the words of the window's writer (its label, the store's reason),
    else the command's own message."""
    errors = getattr(exc, 'errors', None) or []
    cause = errors[0].cause if errors else None
    args = getattr(cause, 'args', ())
    from foamflow.coredb.libdb import ValueException
    if isinstance(cause, ValueException) and len(args) == 2:
        return DBWriterError(labels.get(errors[0]['field'], errors[0]['field']), args[0], args[1]).toMessage()
    return exc.message


# ------------------------------------------------- HO3 wave 2 (plan part 3, G5; module tail)
# A 2D mesh from a FoamMesh file carries its thickness: the reference depth. The page offers
# Area = Length x depth in a row under the values; the person applies it, and Save stores the area as
# always (fields.set). The area so filled is recorded (the record of filled values, by the file's
# export id) on Save, and a reset arrow beside Area restores it once the person has changed it.
import inspect as _inspect  # noqa: E402 - module tail

_ReferenceValuesPage_init_noDepth = ReferenceValuesPage.__init__
_ReferenceValuesPage_save_noRecord = _inspect.unwrap(ReferenceValuesPage.save)


def _ReferenceValuesPage_init(self, parent):
    _ReferenceValuesPage_init_noDepth(self, parent)
    self._offeredArea = None
    try:
        _addDepthOffer(self)
        _addAreaResetArrow(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the page works without it
        logger.warning('2D reference depth offer not built', exc_info=True)


def _addDepthOffer(self):
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget
    from foamflow.base.boundary import handoff_offers
    depth = handoff_offers.reference_depth()
    self._referenceDepth = depth
    if depth is None:
        return
    row = QWidget(self)
    row.setObjectName('referenceDepthOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    text = QLabel(self.tr('{0:.6g} m (2D mesh, FoamMesh file)').format(depth), row)
    text.setObjectName('referenceDepth')
    button = QPushButton(self.tr('Area = Length × depth'), row)
    button.setObjectName('applyReferenceDepth')
    button.setToolTip(self.tr('Fill Area with Length times the 2D mesh depth. Save stores it.'))
    button.clicked.connect(lambda: _applyDepthOffer(self))
    layout.addWidget(text, 1)
    layout.addWidget(button)
    self._ui.formLayout_3.addRow(self.tr('2D Reference Depth'), row)
    self._ui.applyReferenceDepth = button


def _applyDepthOffer(self):
    from foamflow.base.boundary import handoff_offers
    area = handoff_offers.reference_area_from_depth(self._ui.length.text(), getattr(self, '_referenceDepth', None))
    if area is None:
        QMessageBox.information(self, self.tr('2D Reference Depth'),
                                self.tr('Enter a positive Length first: Area is Length times the depth.'))
        return
    self._ui.area.setText(area)
    self._offeredArea = area


def _areaRecordEntry():
    from foamflow.base.boundary import handoff_values
    from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
    record = handoff_values.for_case()
    if record is None or not record.has(hmd.EXPORT_STABLE_ID, handoff_values.FIELD_REFERENCE_AREA):
        return None
    return record.file_value(hmd.EXPORT_STABLE_ID, handoff_values.FIELD_REFERENCE_AREA)


def _addAreaResetArrow(self):
    from PySide6.QtWidgets import QHBoxLayout, QWidget
    from foamflow.view.widgets.reset_arrow import ResetArrowButton
    form = self._ui.formLayout_3
    row, role = form.getWidgetPosition(self._ui.area)
    if row < 0:
        return
    holder = QWidget(self)
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    form.removeWidget(self._ui.area)
    self._ui.area.setParent(holder)
    layout.addWidget(self._ui.area, 1)
    arrow = ResetArrowButton(holder, 'areaResetArrow')
    layout.addWidget(arrow)
    form.setWidget(row, role, holder)
    self._areaResetArrow = arrow
    self._areaFileValue = _areaRecordEntry()
    arrow.clicked.connect(lambda: self._ui.area.setText(self._areaFileValue or self._ui.area.text()))
    self._ui.area.textChanged.connect(lambda _t: _showAreaArrow(self))
    _showAreaArrow(self)


def _showAreaArrow(self):
    arrow = getattr(self, '_areaResetArrow', None)
    if arrow is None:
        return
    value = getattr(self, '_areaFileValue', None)
    arrow.setChanged(value is not None and self._ui.area.text() != value, value)


async def _ReferenceValuesPage_save(self):
    ok = await _ReferenceValuesPage_save_noRecord(self)
    if not ok:
        return ok
    try:
        from foamflow.base.boundary import handoff_values
        from foamflow.openfoam.polymesh import handoff_mesh_details as hmd
        area = self._ui.area.text()
        offered = getattr(self, '_offeredArea', None)
        if offered is not None and area == offered:
            handoff_values.fill_from_offer(hmd.EXPORT_STABLE_ID, handoff_values.FIELD_REFERENCE_AREA, area,
                                           target={'kind': 'export', 'region': '', 'name': 'export'},
                                           page=handoff_values.PAGE_REFERENCE_VALUES)
            self._offeredArea = None
        else:
            handoff_values.note_field(hmd.EXPORT_STABLE_ID, handoff_values.FIELD_REFERENCE_AREA, area)
        self._areaFileValue = _areaRecordEntry()
        _showAreaArrow(self)
    except Exception:  # noqa: BLE001 - the area is saved; only its record note failed
        logger.warning('reference area not noted in the hand-off record', exc_info=True)
    return ok


_ReferenceValuesPage_init.__wrapped__ = _ReferenceValuesPage_init_noDepth
ReferenceValuesPage.__init__ = _ReferenceValuesPage_init
ReferenceValuesPage.save = ReferenceValuesPage._ReferenceValuesPage_save = qasync.asyncSlot()(_ReferenceValuesPage_save)


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# The .foammesh's domain (setup.domain.body) fills the reference length (extent along the flow) and area
# (projected area) at import. A reset arrow beside Length, and the Area arrow, restore the file's value
# once the person has changed it; each rotating part's diameter is offered as the reference length
# (a row with the parts and a button). Save stores them as always (fields.set); the record is noted
# after Save. v13 forceCoeffs takes them as lRef and Aref.
_ReferenceValuesPage_init_noW3A = ReferenceValuesPage.__init__
_ReferenceValuesPage_save_noW3A = _inspect.unwrap(ReferenceValuesPage.save)
_areaRecordEntry_noDomain = _areaRecordEntry


def _domainRecordValue(field):
    from foamflow.base.boundary import handoff_setup, handoff_values
    record = handoff_values.for_case()
    if record is None or not record.has(handoff_setup.DOMAIN_STABLE_ID, field):
        return None
    return record.file_value(handoff_setup.DOMAIN_STABLE_ID, field)


def _areaRecordEntry_domainFirst():
    """The Area arrow's value: the domain's projected area when the file gave one, else the 2D offer's."""
    from foamflow.base.boundary import handoff_setup
    value = _domainRecordValue(handoff_setup.FIELD_REFERENCE_AREA)
    return value if value is not None else _areaRecordEntry_noDomain()


_areaRecordEntry = _areaRecordEntry_domainFirst


def _ReferenceValuesPage_init_w3a(self, parent):
    _ReferenceValuesPage_init_noW3A(self, parent)
    try:
        _addLengthResetArrow(self)
        _addDiameterOffer(self)
        self._areaFileValue = _areaRecordEntry()
        _showAreaArrow(self)
    except Exception:  # noqa: BLE001 - the arrow and offer are optional; the page works without them
        logger.warning('FoamMesh file reference-length controls not built', exc_info=True)


def _addLengthResetArrow(self):
    from PySide6.QtWidgets import QHBoxLayout, QWidget
    from foamflow.base.boundary import handoff_setup
    from foamflow.view.widgets.reset_arrow import ResetArrowButton
    form = self._ui.formLayout_3
    row, role = form.getWidgetPosition(self._ui.length)
    if row < 0:
        return
    holder = QWidget(self)
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    form.removeWidget(self._ui.length)
    self._ui.length.setParent(holder)
    layout.addWidget(self._ui.length, 1)
    arrow = ResetArrowButton(holder, 'lengthResetArrow')
    layout.addWidget(arrow)
    form.setWidget(row, role, holder)
    self._lengthResetArrow = arrow
    self._ui.lengthResetArrow = arrow
    self._lengthFileValue = _domainRecordValue(handoff_setup.FIELD_REFERENCE_LENGTH)
    arrow.clicked.connect(lambda: self._ui.length.setText(self._lengthFileValue or self._ui.length.text()))
    self._ui.length.textChanged.connect(lambda _t: _showLengthArrow(self))
    _showLengthArrow(self)


def _showLengthArrow(self):
    from foamflow.base.boundary import handoff_setup
    arrow = getattr(self, '_lengthResetArrow', None)
    if arrow is None:
        return
    value = getattr(self, '_lengthFileValue', None)
    arrow.setChanged(value is not None and handoff_setup.normalText(self._ui.length.text()) != value, value)


def _addDiameterOffer(self):
    from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QWidget
    from foamflow.base.boundary import handoff_setup
    offers = handoff_setup.referenceLengthOffers()
    self._diameterOffers = offers
    if not offers:
        return
    row = QWidget(self)
    row.setObjectName('diameterOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    combo = QComboBox(row)
    combo.setObjectName('diameterOfferPart')
    for o in offers:
        combo.addItem(o['label'])
    button = QPushButton(self.tr('Length = diameter'), row)
    button.setObjectName('applyDiameterOffer')
    button.setToolTip(self.tr('Use the rotating part\'s diameter as the reference length (the part is the '
                              'body of interest). Save stores it.'))
    button.clicked.connect(lambda: _applyDiameterOffer(self, combo.currentIndex()))
    layout.addWidget(combo, 1)
    layout.addWidget(button)
    self._ui.formLayout_3.addRow(self.tr('Rotating Part Diameter'), row)
    self._ui.diameterOfferPart = combo
    self._ui.applyDiameterOffer = button


def _applyDiameterOffer(self, index):
    offers = getattr(self, '_diameterOffers', None) or []
    if 0 <= index < len(offers):
        self._ui.length.setText(offers[index]['length'])


async def _ReferenceValuesPage_save_w3a(self):
    ok = await _ReferenceValuesPage_save_noW3A(self)
    if not ok:
        return ok
    try:
        from foamflow.base.boundary import handoff_setup, handoff_values
        sid = handoff_setup.DOMAIN_STABLE_ID
        handoff_values.note_field(sid, handoff_setup.FIELD_REFERENCE_LENGTH,
                                  handoff_setup.normalText(self._ui.length.text()))
        handoff_values.note_field(sid, handoff_setup.FIELD_REFERENCE_AREA,
                                  handoff_setup.normalText(self._ui.area.text()))
        self._areaFileValue = _areaRecordEntry()
        _showAreaArrow(self)
        _showLengthArrow(self)
    except Exception:  # noqa: BLE001 - the values are saved; only their record note failed
        logger.warning('reference length/area not noted in the hand-off record', exc_info=True)
    return ok


_ReferenceValuesPage_init_w3a.__wrapped__ = _ReferenceValuesPage_init_noW3A
ReferenceValuesPage.__init__ = _ReferenceValuesPage_init_w3a
ReferenceValuesPage.save = ReferenceValuesPage._ReferenceValuesPage_save_w3a = qasync.asyncSlot()(_ReferenceValuesPage_save_w3a)


# ------------------------------------------------- GW.6 lane A, pages_setup/08_reference_values (module tail)
# Owner decision 2026-12-07 (widget audit, base fable): a caption saying what the values are for, then
# Geometry (Length, the rotating-part diameter offer, the 2-D depth offer, Area with its reset arrow: the inputs
# before the result) and Flow (Density, Velocity, Pressure, the kinematic-pressure switch under Pressure).
# The rows are moved, not rebuilt: every control keeps its objectName, loader and saver (fields.set).
_ReferenceValuesPage_init_noGroups = ReferenceValuesPage.__init__


def _ReferenceValuesPage_init_gw6(self, parent):
    _ReferenceValuesPage_init_noGroups(self, parent)
    try:
        _regroupReferenceValues(self)
    except Exception:  # noqa: BLE001 - the flat form still works
        logger.warning('reference values not regrouped', exc_info=True)


def _regroupReferenceValues(self):
    from foamflow.view.setup import gw6_regroup as rg
    ui = self._ui
    form = ui.formLayout_3
    taken = {name: rg.take_row(form, w) for name, w in (
        ('length', ui.length), ('diameter', self.findChild(QWidget, 'diameterOffer')),
        ('depth', self.findChild(QWidget, 'referenceDepthOffer')), ('area', ui.area),
        ('density', ui.density), ('velocity', ui.velocity), ('pressure', ui.pressure),
        ('kinematic', self._showKinematic))}
    host = ui.widget_2
    # the emptied form keeps its place and holds the caption and the two groups as full-width rows
    form.addRow(rg.caption(host, self.tr('Used for the force and pressure coefficients of monitors and '
                                         'reports.'), 'referenceValuesCaption'))
    geometry, gform = rg.group(host, self.tr('Geometry'), 'referenceGeometryGroup')
    for key in ('length', 'diameter', 'depth', 'area'):
        rg.add_row(gform, taken[key])
    # the offer rows (a part combo / a depth note and a button) wrap under their label in 420 px
    gform.setRowWrapPolicy(gform.RowWrapPolicy.WrapLongRows)
    combo = self.findChild(QWidget, 'diameterOfferPart')
    if combo is not None:
        combo.setSizeAdjustPolicy(combo.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
    depth = self.findChild(QWidget, 'referenceDepth')
    if depth is not None:
        depth.setWordWrap(True)
    flow, fform = rg.group(host, self.tr('Flow'), 'referenceFlowGroup')
    for key in ('density', 'velocity', 'pressure', 'kinematic'):
        rg.add_row(fform, taken[key])
    form.addRow(geometry)
    form.addRow(flow)


from PySide6.QtWidgets import QWidget  # noqa: E402 - module tail

_ReferenceValuesPage_init_gw6.__wrapped__ = _ReferenceValuesPage_init_noGroups
ReferenceValuesPage.__init__ = _ReferenceValuesPage_init_gw6
